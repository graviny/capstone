"""Tables of a probe v2 result file (tools/bound_study.py with experiments/probe2_study.json).

    python tools/probe2_report.py results/probe2_study_<profile>_<time>.json.gz

C  chaining: empty travel of the chains driven vs the least any chaining could reach (same tasks, same timing)
I  pairing that values what each empty leg's camera reads, against H and heur (passive reads reported)
R  passive reads with one camera side and/or 20% failed reads: how much of the full gain is kept
E  gain of passive reads by error type and level (standard layout, 4 and 8 robots)
P  putaway rule that prefers free slots seen within 300 s
X  the decision rules of docs/probe2_design.md, computed
Days are the samples (one environment seed per day): wins and losses are counted per day.
"""
import gzip
import json
import statistics
import sys
from collections import defaultdict


def load(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def pct(a, b):
    return (a / b - 1) * 100 if b else float("nan")


class Rows:
    def __init__(self, b):
        self.by = defaultdict(dict)
        for r in b["rows"]:
            self.by[(r["variant"], r["date"])][r["policy"]] = r
        self.days = sorted({d for _, d in self.by})

    def get(self, v, p):
        return [ps[p] for (vv, _), ps in sorted(self.by.items()) if vv == v and p in ps]

    def paired(self, va, pa, vb, pb, key="processed"):
        """Per day: (b - a) for days where both exist."""
        out = []
        for d in self.days:
            a, c = self.by.get((va, d), {}).get(pa), self.by.get((vb, d), {}).get(pb)
            if a and c:
                out.append((a[key], c[key]))
        return out


def cmp(rows, va, pa, vb, pb):
    """b vs a: % on the sum, days won/lost, n."""
    pr = rows.paired(va, pa, vb, pb)
    if not pr:
        return None
    sa, sb = sum(a for a, _ in pr), sum(c for _, c in pr)
    return pct(sb, sa), sum(c > a for a, c in pr), sum(c < a for a, c in pr), len(pr)


def fmtc(c):
    return "-" if c is None else f"{c[0]:+5.1f}% {c[1]:2d}/{c[2]:<2d}"


def mean_of(rs, f):
    xs = [f(r) for r in rs]
    xs = [x for x in xs if x is not None]
    return statistics.mean(xs) if xs else None


def mism(r):
    return (r.get("record_quality") or {}).get("settled_mismatch_mean")


def fixd(r):
    return (r.get("record_fix") or {}).get("fix_delay_mean_s")


def report(b):
    rows = Rows(b)
    design = b["design"]
    V = {v["name"]: v for v in design["variants"]}
    have = {v for v, _ in rows.by}
    dur = b["profile"].get("duration_s") or 3600.0
    print(f"probe v2 '{design['name']}', profile {b['profile_name']}: {b['episodes_ok']}/{b['episodes_planned']} episodes ok, "
          f"{len(b['failures'])} failed, {len(b['missing_inputs'])} inputs missing, {b['wall_s'] / 60:.0f} min, "
          f"{len(rows.days)} days")

    # C
    print("\nC) chaining: empty travel driven vs the least any re-chaining of the same completed tasks could reach")
    print(f"{'variant':15s} {'policy':6s} {'tasks/day':>9s} {'actual km':>9s} {'gap w30':>7s} {'gap free':>8s} "
          f"{'empty time':>10s} {'robot time freed (w30)':>22s}")
    c_res = {}
    for v in [v for v in V if V[v].get("group") == "C" and v in have]:
        for p in ("H", "heur"):
            rs = [r for r in rows.get(v, p) if r.get("chain") and r["chain"]["actual_m"]]
            if not rs:
                continue
            act = sum(r["chain"]["actual_m"] for r in rs)
            gw = 1 - sum(r["chain"]["bound_w30_m"] for r in rs) / act
            gf = 1 - sum(r["chain"]["bound_free_m"] for r in rs) / act
            n = rs[0]["n_robots"]
            empty = statistics.mean(r["robot_travel"]["to_task"]["s"] / (n * dur) for r in rs)
            c_res[(v, p)] = (gw, empty)
            print(f"{v:15s} {p:6s} {statistics.mean(r['chain']['tasks'] for r in rs):9.0f} {act / 1000:9.1f} "
                  f"{gw:7.2f} {gf:8.2f} {empty:10.2f} {gw * empty:22.2f}")
    print("   gap = share of the driven empty travel a re-chaining could at most remove (w30: a freed robot takes a "
          "task that exists or appears within 30 s; free: no timing). Last column = gap w30 x empty-travel share")

    # I
    print("\nI) pairing that values what the empty leg reads (hidden 20%, passive reads reported); vs H and vs heur")
    print(f"{'condition':14s} {'policy':9s} {'vs H':>15s} {'vs heur':>15s} {'mismatch':>8s} {'fix s':>6s} "
          f"{'hidden wait h':>13s} {'reads/slot-h':>12s}")
    i_res = {}
    for v in [v for v in V if V[v].get("group") == "I" and v in have]:
        for p in V[v]["policies"]:
            rs = rows.get(v, p)
            if not rs:
                continue
            vh, vg = cmp(rows, v, "H", v, p), cmp(rows, v, "heur", v, p)
            i_res[(v, p)] = (vh, vg, mean_of(rs, mism))
            print(f"{v:14s} {p:9s} {fmtc(vh) if p != 'H' else '':>15s} {fmtc(vg) if p != 'heur' else '':>15s} "
                  f"{mean_of(rs, mism) or 0:8.2f} {mean_of(rs, fixd) or 0:6.0f} "
                  f"{sum(r['pick_wait_s'].get('stock_hidden', 0) for r in rs) / 3600:13.1f} "
                  f"{mean_of(rs, lambda r: (r.get('passive') or {}).get('reads_per_slot_h')) or 0:12.1f}")
        m = v + "_m"
        if m in have:
            c = cmp(rows, m, "H", v, "H")
            print(f"{'':14s} (H: reads only counted -> reported {fmtc(c)})")

    # R
    print("\nR) sensing robustness: share of the full passive-read gain kept (processed), and fix delay")
    print(f"{'variant':28s} {'policy':6s} {'full gain':>10s} {'this gain':>10s} {'kept':>6s} {'fix s m/full/this':>18s}")
    r_res = {}
    for v in [v for v in V if V[v].get("group") == "R" and v in have]:
        pair = V[v]["pair"]
        for p in ("team", "H"):
            full, this = cmp(rows, pair + "_m", p, pair + "_r", p), cmp(rows, pair + "_m", p, v, p)
            if not full or not this:
                continue
            kept = this[0] / full[0] if full[0] else None
            r_res[(v, p)] = (kept, this)
            fm = mean_of(rows.get(pair + "_m", p), fixd)
            ff = mean_of(rows.get(pair + "_r", p), fixd)
            ft = mean_of(rows.get(v, p), fixd)
            print(f"{v:28s} {p:6s} {full[0]:+9.1f}% {this[0]:+9.1f}% {kept if kept is not None else float('nan'):6.2f} "
                  f"{fm or 0:6.0f}/{ff or 0:4.0f}/{ft or 0:4.0f}")

    # E
    print("\nE) passive reads: processed gain (reads reported vs only counted), standard layout, current constraints")
    print(f"{'errors':12s} {'team r4':>14s} {'H r4':>14s} {'team r8':>14s} {'H r8':>14s} {'fix s r8 H (m->r)':>18s}")
    pairs = defaultdict(dict)
    for v, d in V.items():
        if d.get("group") in ("E", "B") and d.get("err") and v in have and d.get("mode") == "m":
            pairs[(d["err"]["type"], d["err"]["level"])][d["robots"]] = d["pair"]
    for (typ, lv) in sorted(pairs, key=lambda k: (k[0], k[1])):
        cells, fx = [], ""
        for n in (4, 8):
            pr = pairs[(typ, lv)].get(n)
            for p in ("team", "H"):
                cells.append(fmtc(cmp(rows, pr + "_m", p, pr + "_r", p)) if pr else "-")
            if pr and n == 8:
                fx = f"{mean_of(rows.get(pr + '_m', 'H'), fixd) or 0:.0f}->{mean_of(rows.get(pr + '_r', 'H'), fixd) or 0:.0f}"
        print(f"{typ + ' ' + format(lv, 'g'):12s} " + " ".join(f"{c:>14s}" for c in cells) + f" {fx:>18s}")

    # P
    print("\nP) putaway rule (prefer free slots seen within 300 s) vs the same run without it")
    print(f"{'variant':20s} {'policy':6s} {'processed':>14s} {'DEST_OCC':>10s} {'SHORT_PICK':>11s}")
    p_res = {}
    for v in [v for v in V if V[v].get("group") == "P" and v in have]:
        base = V[v]["pair"] + "_" + V[v]["mode"]
        for p in ("team", "H"):
            c = cmp(rows, base, p, v, p)
            if not c:
                continue
            ev = lambda vv, k: sum(r["events"].get(k, 0) for r in rows.get(vv, p))  # noqa: E731
            p_res[(v, p)] = (c, ev(base, "DESTINATION_OCCUPIED"), ev(v, "DESTINATION_OCCUPIED"))
            print(f"{v:20s} {p:6s} {fmtc(c):>14s} {ev(base, 'DESTINATION_OCCUPIED'):4d}->{ev(v, 'DESTINATION_OCCUPIED'):<4d} "
                  f"{ev(base, 'SHORT_PICK'):4d}->{ev(v, 'SHORT_PICK'):<4d}")

    rules(rows, V, c_res, i_res, r_res, p_res)


def rules(rows, V, c_res, i_res, r_res, p_res):
    print("\nX) decision rules fixed before the run (docs/probe2_design.md)")
    # C
    bound_cond = [v for v in V if V[v].get("group") == "C" and ("rlx_r4" in v or "rlx_r8" in v)]
    gaps = {v: [c_res[(v, p)][0] for p in ("H", "heur") if (v, p) in c_res] for v in bound_cond}
    go = [v for v, g in gaps.items() if g and min(g) >= 0.20]
    drop = all(g and max(g) < 0.10 for g in gaps.values()) if gaps else False
    print("   C  gaps (H, heur): " + "; ".join(f"{v} {', '.join(f'{x:.2f}' for x in g)}" for v, g in gaps.items())
          + f" -> {'a chaining planner is worth building (' + ', '.join(go) + ')' if go else ('drop chaining' if drop else 'in between: chaining stays secondary')}")
    # I
    for v in [v for v in V if V[v].get("group") == "I"]:
        best = None
        for p in V[v]["policies"]:
            if not p.startswith("info_") or (v, p) not in i_res:
                continue
            vh, vg, mm = i_res[(v, p)]
            base = [x for x in (vh, vg) if x]
            if not base:
                continue
            worst = min(base, key=lambda c: c[0])         # against the better of H and heur
            mh = i_res.get((v, "H"), (None, None, None))[2]
            thr = worst[0] >= 1.0 and worst[1] >= 11 * worst[3] / 16
            acc = mh and mm is not None and mm <= 0.7 * mh and worst[0] >= -0.5
            tag = "GO (throughput)" if thr else ("GO (record accuracy)" if acc else "no")
            if best is None or (thr, acc, worst[0]) > best[0]:
                best = ((thr, bool(acc), worst[0]), p, worst, tag)
        if best:
            _, p, w, tag = best
            print(f"   I  {v}: best {p} {w[0]:+.1f}% vs the better of H/heur ({w[1]}/{w[2]} days) -> {tag}")
    # R
    for base in sorted({V[v]["pair"] for v in V if V[v].get("group") == "R"}):
        lf = [r_res.get((f"R_{base[2:]}_left_fail20", p)) for p in ("team", "H")]
        if not any(lf):
            print(f"   R  {base}: no data")
            continue
        ok = all(x and x[0] is not None and x[0] >= 0.5 for x in lf)
        print(f"   R  {base}: left camera + 20% failed reads keeps "
              + ", ".join(f"{p} {x[0]:.2f}" for p, x in zip(("team", "H"), lf) if x and x[0] is not None)
              + f" of the full gain -> {'robust' if ok else 'not robust'}")
    # P
    for v in [v for v in V if V[v].get("group") == "P" and V[v].get("mode") == "m"]:
        res = [p_res.get((v, p)) for p in ("team", "H")]
        if not any(res):
            print(f"   P  {v}: no data")
            continue
        ok = all(x and x[2] <= 0.7 * x[1] and x[0][0] >= 0 for x in res if x) and any(res)
        print(f"   P  {v}: " + "; ".join(f"{p} {x[0][0]:+.1f}%, DEST_OCC {x[1]}->{x[2]}" for p, x in zip(("team", "H"), res) if x)
              + f" -> {'keep the rule' if ok else 'no'}")


if __name__ == "__main__":
    report(load(sys.argv[1]))
