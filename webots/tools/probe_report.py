"""Tables of a direction-probe result file (tools/bound_study.py with experiments/probe_study.json).

    python tools/probe_report.py results/probe_study_<profile>_<time>.json.gz

S1  decision structure by fleet and floor: how often two or more robots are idle at once (k) and how often
    two or more tasks are assigned in the same step (m); only then can the pairing method matter
S2  processed units per policy against team WES, and one-step chaining (heur_commit) against heur
A   robot time: loaded travel, empty travel to the next task, parking
B1  passive reads: how often transport traffic passes each rack slot
B2  errors: how long wrong records stay wrong now, how soon passive reads would see them, and what
    reporting the reads changes (processed, exceptions, picks waiting for stock that is hidden on a shelf)
R   the decision rules of docs/probe_design.md, computed
Days are the samples (one environment seed per day): wins and losses are counted per day.
"""
import gzip
import json
import statistics
import sys
from collections import defaultdict

POLICIES = ["team", "H", "heur", "heur_commit"]


def load(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def share_ge2(hist):
    tot = sum(hist.values())
    return sum(v for k, v in hist.items() if int(k) >= 2) / tot if tot else None


def mean_k(hist):
    tot = sum(hist.values())
    return sum(int(k) * v for k, v in hist.items()) / tot if tot else None


def merge(hists):
    out = defaultdict(int)
    for h in hists:
        for k, v in (h or {}).items():
            out[k] += v
    return out


def pct(a, b):
    return (a / b - 1) * 100 if b else float("nan")


def fmt(x, nd=1, w=6):
    return f"{'-':>{w}}" if x is None else f"{x:{w}.{nd}f}"


def wins(by, variant, a, b, key="processed"):
    d = [ps[a][key] - ps[b][key] for (v, _), ps in by.items() if v == variant and a in ps and b in ps]
    return sum(x > 0 for x in d), sum(x < 0 for x in d), len(d)


def report(b):
    rows = b["rows"]
    design = b["design"]
    dur = b["profile"].get("duration_s") or 3600.0
    by = defaultdict(dict)
    for r in rows:
        by[(r["variant"], r["date"])][r["policy"]] = r
    names = [v["name"] for v in design["variants"] if any(k[0] == v["name"] for k in by)]
    rv = lambda v, p: [ps[p] for (vv, _), ps in by.items() if vv == v and p in ps]  # noqa: E731
    tot = lambda v, p, key="processed": sum(r[key] for r in rv(v, p))  # noqa: E731
    print(f"probe study '{design['name']}', profile {b['profile_name']}: {b['episodes_ok']}/{b['episodes_planned']} episodes "
          f"ok, {len(b['failures'])} failed, {len(b['missing_inputs'])} inputs missing, {b['wall_s'] / 60:.0f} min, "
          f"{len({k[1] for k in by})} days")

    S = [v for v in names if v.startswith("S_")]
    print("\nS1) decision structure (H policy; [team])  k = idle robots on steps that assigned something, "
          "m = tasks assigned in one step")
    print(f"{'variant':15s} {'robots':>6s} {'slots':>5s} {'busy':>5s} {'P(k>=2)':>8s} {'[team]':>7s} {'mean k':>6s} "
          f"{'P(m>=2)':>8s} {'[team]':>7s} {'units/robot-h':>13s}")
    for v in S:
        h, t = rv(v, "H"), rv(v, "team")
        if not h:
            continue
        n = h[0]["n_robots"]
        print(f"{v:15s} {n:6d} {h[0]['rack_slots']:5d} {statistics.mean(r['busy_share'] for r in h):5.2f} "
              f"{fmt(share_ge2(merge(r['k_assign_hist'] for r in h)), 3, 8)} "
              f"{fmt(share_ge2(merge(r['k_assign_hist'] for r in t)), 3, 7)} "
              f"{fmt(mean_k(merge(r['k_assign_hist'] for r in h)), 2)} "
              f"{fmt(share_ge2(merge(r['assign_hist'] for r in h)), 3, 8)} {fmt(share_ge2(merge(r['assign_hist'] for r in t)), 3, 7)} "
              f"{tot(v, 'H') / len(h) / n / (dur / 3600):13.1f}")

    print("\nS2) processed vs team WES (sum over days; days won/lost)   optimal = H vs heur (greedy), "
          "chain = heur_commit vs heur")
    print(f"{'variant':17s} {'team':>7s} {'H':>15s} {'heur':>15s} {'heur_commit':>15s} {'optimal':>15s} {'chain':>15s}")
    for v in S:
        if not rv(v, "team"):
            continue
        cells = []
        for p in ("H", "heur", "heur_commit"):
            if rv(v, p):
                w, lo, _ = wins(by, v, p, "team")
                cells.append(f"{pct(tot(v, p), tot(v, 'team')):+5.1f}% {w:2d}/{lo:<2d}")
            else:
                cells.append("-")
        for a, c in (("H", "heur"), ("heur_commit", "heur")):
            if rv(v, a) and rv(v, c):
                w, lo, _ = wins(by, v, a, c)
                cells.append(f"{pct(tot(v, a), tot(v, c)):+5.1f}% {w:2d}/{lo:<2d}")
            else:
                cells.append("-")
        print(f"{v:17s} {tot(v, 'team'):7d} " + " ".join(f"{c:>15s}" for c in cells))

    print("\nA) robot time (share of robots x episode): loaded travel / empty travel to a task / parking; "
          "empty share of travel distance")
    print(f"{'variant':15s} {'policy':12s} {'loaded':>7s} {'to task':>8s} {'park':>6s} {'empty m share':>13s}")
    for v in S:
        for p in POLICIES:
            rs = rv(v, p)
            if not rs or not rs[0].get("robot_travel"):
                continue
            n = rs[0]["n_robots"]
            sh = lambda k: statistics.mean(r["robot_travel"][k]["s"] / (n * dur) for r in rs)  # noqa: E731
            em = statistics.mean(r["robot_travel"]["to_task"]["m"] / max(1e-9, r["robot_travel"]["to_task"]["m"]
                                                                       + r["robot_travel"]["loaded"]["m"]) for r in rs)
            print(f"{v:15s} {p:12s} {sh('loaded'):7.2f} {sh('to_task'):8.2f} {sh('park'):6.2f} {em:13.2f}")

    print("\nB1) passive reads (H policy): how often traffic passes each rack slot")
    print(f"{'variant':20s} {'robots':>6s} {'slots':>5s} {'robots/100 slots':>16s} {'reads/slot-h':>12s} "
          f"{'revisit p50 s':>13s} {'max gap mean s':>14s} {'slots seen':>10s}")
    for v in names:
        h = [r for r in rv(v, "H") if r.get("passive")]
        if not h or (v.startswith("B_") and not v.endswith("_m")):
            continue
        ps = [r["passive"] for r in h]
        n, sl = h[0]["n_robots"], h[0]["rack_slots"]
        print(f"{v:20s} {n:6d} {sl:5d} {100 * n / sl:16.1f} {statistics.mean(p['reads_per_slot_h'] for p in ps):12.1f} "
              f"{fmt(statistics.median([p['revisit_p50_s'] for p in ps if p['revisit_p50_s'] is not None] or [0]), 1, 13)} "
              f"{statistics.mean(p['max_gap_mean_s'] for p in ps):14.0f} "
              f"{statistics.mean(p['slots_seen'] / p['rack_slots'] for p in ps):10.2f}")

    print("\nB2) errors: measure (reads only counted) -> report (reads sent to the WMS), sums or means over days")
    print(f"{'pair':16s} {'policy':6s} {'processed':>16s} {'SHORT_PICK':>11s} {'DEST_OCC':>9s} {'hidden wait h':>14s} "
          f"{'fix delay s':>12s} {'open at end':>11s} {'seen after s':>12s}")
    pairs = sorted({v[:-2] for v in names if v.startswith("B_") and v.endswith(("_m", "_r"))})
    for base in pairs:
        m, r_ = base + "_m", base + "_r"
        for p in ("team", "H"):
            a, c = rv(m, p), rv(r_, p)
            if not a or not c:
                continue
            w, lo, _ = wins_pair(by, m, r_, p)
            ev = lambda rs, k: sum(x["events"].get(k, 0) for x in rs)  # noqa: E731
            hw = lambda rs: sum(x["pick_wait_s"].get("stock_hidden", 0) for x in rs) / 3600  # noqa: E731
            fd = lambda rs: statistics.mean([x["record_fix"]["fix_delay_mean_s"] for x in rs  # noqa: E731
                                             if x["record_fix"]["fix_delay_mean_s"] is not None] or [0])
            oe = lambda rs: sum(x["record_fix"]["open_at_end"] for x in rs)  # noqa: E731
            seen = statistics.median([x["passive"]["detect_delay_p50_s"] for x in a
                                      if x.get("passive") and x["passive"]["detect_delay_p50_s"] is not None] or [0])
            print(f"{base:16s} {p:6s} {pct(sum(x['processed'] for x in c), sum(x['processed'] for x in a)):+6.1f}% {w:2d}/{lo:<2d}     "
                  f"{ev(a, 'SHORT_PICK'):4d}->{ev(c, 'SHORT_PICK'):<4d} {ev(a, 'DESTINATION_OCCUPIED'):3d}->{ev(c, 'DESTINATION_OCCUPIED'):<3d}  "
                  f"{hw(a):5.1f}->{hw(c):<6.1f} {fd(a):5.0f}->{fd(c):<5.0f} {oe(a):4d}->{oe(c):<4d}  {seen:10.0f}")
    print("   fix delay: how long a wrong rack record stayed wrong until fixed (mean per day, then mean); "
          "seen after: median delay until a passive read passes a wrong record (measure runs)")

    rules(b, by, rv, tot, S, pairs, dur)


def wins_pair(by, m, r_, p):
    d = []
    for (v, day), ps in by.items():
        if v == m and p in ps and (r_, day) in by and p in by[(r_, day)]:
            d.append(by[(r_, day)][p]["processed"] - ps[p]["processed"])
    return sum(x > 0 for x in d), sum(x < 0 for x in d), len(d)


def rules(b, by, rv, tot, S, pairs, dur):
    print("\nR) decision rules fixed before the run (docs/probe_design.md)")
    # Scale framing
    batched = {v["name"] for v in b["design"]["variants"] if v.get("batch_s")}
    for lay in ("std_rlx", "lrg_rlx"):
        pts = sorted((rv(v, "H")[0]["n_robots"], v, share_ge2(merge(r["k_assign_hist"] for r in rv(v, "H"))),
                      share_ge2(merge(r["assign_hist"] for r in rv(v, "H"))))
                     for v in S if lay in v and v not in batched and rv(v, "H"))
        if pts:
            big = pts[-1][2]
            print(f"   S  {lay}: P(k>=2 | assigning step) by robots "
                  + ", ".join(f"{n}: {x:.2f} (m>=2 {m:.2f})" for n, _, x, m in pts if x is not None and m is not None)
                  + (f" -> largest fleet {'>= 0.3: frame pairing by k' if big >= 0.3 else '< 0.3'}" if big is not None else ""))
    for v in [v for v in S if v in batched and rv(v, "H") and rv(v, "heur")]:
        m = share_ge2(merge(r["assign_hist"] for r in rv(v, "H")))
        w, lo, k = wins(by, v, "H", "heur")
        g = pct(tot(v, "H"), tot(v, "heur"))
        ok = m is not None and m >= 0.3 and g >= 1.0 and w >= 11 * k / 16
        print(f"   S  {v}: batched, P(m>=2) {m:.2f}, optimal vs greedy {g:+.1f}% ({w}/{lo} days) -> "
              f"{'optimal pairing matters under batching' if ok else 'no'}")
    # A
    best = None
    for v in S:
        if "rlx" not in v or not rv(v, "heur") or not rv(v, "heur_commit"):
            continue
        n = rv(v, "heur")[0]["n_robots"]
        to_task = statistics.mean(r["robot_travel"]["to_task"]["s"] / (n * dur) for r in rv(v, "heur"))
        w, lo, k = wins(by, v, "heur_commit", "heur")
        gain = pct(tot(v, "heur_commit"), tot(v, "heur"))
        ok = to_task >= 0.25 and gain >= 1.0 and w >= 11 * k / 16
        print(f"   A  {v}: empty travel {to_task:.2f} of robot time, chaining {gain:+.1f}% ({w}/{lo} days) -> "
              f"{'GO' if ok else ('room, no gain yet' if to_task >= 0.25 else ('small room' if to_task >= 0.15 else 'drop'))}")
        best = best or ok
    # B
    for base in pairs:
        res = []
        for p in ("team", "H"):
            a, c = rv(base + "_m", p), rv(base + "_r", p)
            if not a or not c:
                continue
            w, lo, k = wins_pair(by, base + "_m", base + "_r", p)
            g = pct(sum(x["processed"] for x in c), sum(x["processed"] for x in a))
            fa = statistics.mean([x["record_fix"]["fix_delay_mean_s"] for x in a if x["record_fix"]["fix_delay_mean_s"]] or [0])
            fc = statistics.mean([x["record_fix"]["fix_delay_mean_s"] for x in c if x["record_fix"]["fix_delay_mean_s"]] or [0])
            res.append((p, g, w, lo, k, fa, fc))
        if not res:
            continue
        thr = all(g >= 3.0 and w >= 11 * k / 16 for _, g, w, lo, k, _, _ in res)
        acc = all(fc <= 0.5 * fa and g >= -0.5 for _, g, _, _, _, fa, fc in res if fa)
        print(f"   B  {base}: " + "; ".join(f"{p} {g:+.1f}% ({w}/{lo}), fix {fa:.0f}->{fc:.0f}s" for p, g, w, lo, k, fa, fc in res)
              + f" -> {'GO (throughput)' if thr else ('GO (record accuracy)' if acc else 'no')}")


if __name__ == "__main__":
    report(load(sys.argv[1]))
