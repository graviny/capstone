"""Tables of an assignment-study result file (tools/bound_study.py with experiments/assign_study.json).

    python tools/assign_report.py results/assign_study_<profile>_<time>.json.gz

1) processed units per policy vs team WES and vs H, validation days (out of sample) and training days apart,
   with paired wins/losses against H
2) the same without days where one lane gets most of the demand (region_max_share > 0.6)
3) team WES bottlenecks per variant (robot use, idle robots with work, lanes full)
4) Hungarian vs greedy decisions (hcem*), and the 8-robot determinism check (cem_r = cem8, hcem_r = hcem8)
5) training: cost per iteration of the per-robot-count runs
6) verify service per policy: VERIFY tasks never assigned, pending past the deadline (late), moved first by
   the deadline rule (forced), mean wait before assignment
Wins and losses against H are counted per episode and per day (the environment seeds of one day give nearly
the same result, so days are the independent samples).
"""
import gzip
import json
import sys
from collections import defaultdict

ORDER = ["team", "heuristic", "H", "cem8", "hcem8", "cem_r", "hcem_r"]
CONC = 0.6


def load(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def table(rows, variants, policies, part, keep=lambda r: True, title=""):
    by = defaultdict(dict)
    for r in rows:
        if r["part"] == part and keep(r):
            by[(r["variant"], r["date"], r["env_seed"])][r["policy"]] = r
    print(f"\n{title}")
    if "team" not in policies or "H" not in policies:
        print("   (needs team and H rows)")
        return
    print(f"{'variant':9s} {'n':>3s} {'team':>6s}  " + "  ".join(f"{p:>23s}" for p in policies if p != "team"))
    for v in variants:
        here = [p for p in policies if any(k[0] == v and p in by[k] for k in by)]   # policies run in this variant
        keys = [k for k in by if k[0] == v and all(p in by[k] for p in here)]
        if not keys or "team" not in here or "H" not in here:
            continue
        tot = {p: sum(by[k][p]["processed"] for k in keys) for p in here}
        cells = []
        for p in policies:
            if p == "team":
                continue
            if p not in here:
                cells.append("-")
                continue
            vs_team = (tot[p] / tot["team"] - 1) * 100 if tot["team"] else 0.0
            if p == "H":
                cells.append(f"{vs_team:+5.1f}%{'':>17s}")
                continue
            d = [by[k][p]["processed"] - by[k]["H"]["processed"] for k in keys]
            days = defaultdict(int)
            for k, x in zip(keys, d):
                days[k[1]] += x
            vs_h = (tot[p] / tot["H"] - 1) * 100 if tot["H"] else 0.0
            cells.append(f"{vs_team:+5.1f}% {vs_h:+4.1f}% {sum(x > 0 for x in d):2d}/{sum(x < 0 for x in d):<2d}"
                         f" d{sum(x > 0 for x in days.values())}/{sum(x < 0 for x in days.values())}")
        print(f"{v:9s} {len(keys):3d} {tot['team']:6d}  " + "  ".join(f"{c:>23s}" for c in cells))


def report(b):
    rows = b["rows"]
    variants = [v["name"] for v in b["design"]["variants"]]
    present = {r["policy"] for r in rows}
    policies = [p for p in ORDER if p in present] + sorted(present - set(ORDER))
    print(f"assignment study '{b['design']['name']}', profile {b['profile_name']}: {b['episodes_ok']}/{b['episodes_planned']} "
          f"episodes ok, {len(b['failures'])} failed, {len(b['missing_inputs'])} inputs missing, "
          f"{b['wall_s'] / 60:.0f} min")
    print("cells: vs team WES (all summed) | vs H | episodes won/lost against H | days won/lost against H")
    for part, label in (("validation", "out of sample"), ("train", "learned weights in-sample")):
        table(rows, variants, policies, part, title=f"1) {part} days ({label})")
    for part in ("validation", "train"):
        table(rows, variants, policies, part, keep=lambda r: (r.get("region_max_share") or 0) <= CONC,
              title=f"2) {part} days without one-lane days (region_max_share <= {CONC})")
    conc = sorted({(r["date"], r["variant"].endswith("_bal"), round(r.get("region_max_share") or 0, 2), r.get("orders_released"))
                   for r in rows if (r.get("region_max_share") or 0) > CONC})
    if conc:
        print("   left out (date, balanced, share, orders):", conc)

    print("\n3) team WES bottlenecks (means)")
    print(f"{'variant':9s} {'busy':>5s} {'idle+work':>9s} {'no work':>8s} {'lane full':>9s} {'buf full':>8s}")
    for v in variants:
        rs = [r for r in rows if r["variant"] == v and r["policy"] == "team"]
        if rs:
            m = lambda k: sum(r[k] or 0 for r in rs) / len(rs)  # noqa: E731
            print(f"{v:9s} {m('busy_share'):5.2f} {m('idle_with_work_share'):9.2f} {m('no_work_share'):8.2f} "
                  f"{m('any_lane_full_share'):9.2f} {m('buffer_full_share'):8.2f}")

    print("\n4) Hungarian vs greedy decisions (steps with >=1 idle robot: differs / steps)")
    for p in [p for p in policies if p.startswith("hcem")]:
        for v in variants:
            rs = [r for r in rows if r["variant"] == v and r["policy"] == p and r.get("match_all_steps")]
            if rs:
                s = lambda k: sum(r["match_all_steps"][k] for r in rs)  # noqa: E731
                print(f"   {p:7s} {v:9s} {s('differs'):6d}/{s('steps_with_idle'):6d}   single idle {s('differs_single_idle'):6d}/{s('single_idle_steps'):6d}")
    same = diff = 0
    idx = {(r["variant"], r["path"], r["env_seed"], r["policy"]): r["processed"] for r in rows}
    for (v, path, es, p), val in idx.items():
        twin = {"cem_r": "cem8", "hcem_r": "hcem8"}.get(p)
        if twin and v in ("r8", "r8_bal") and (v, path, es, twin) in idx:
            same += idx[(v, path, es, twin)] == val
            diff += idx[(v, path, es, twin)] != val
    if same or diff:
        print(f"   determinism check at 8 robots: {same} identical, {diff} different")

    print("\n6) verify service, all days (sum over episodes; wait = mean of episode means, s)")
    print(f"{'variant':9s} " + "  ".join(f"{p:>22s}" for p in policies))
    print(f"{'':9s} " + "  ".join(f"{'never late forced wait':>22s}" for _ in policies))
    for v in variants:
        cells = []
        for p in policies:
            rs = [r for r in rows if r["variant"] == v and r["policy"] == p]
            if not rs:
                cells.append(f"{'-':>22s}")
                continue
            never = sum(r["never_assigned"].get("VERIFY") or 0 for r in rs)
            ver = [r.get("verify") for r in rs]
            late = sum(x["late"] for x in ver if x) if all(ver) else None
            forced = sum(x["forced"] for x in ver if x) if all(ver) else None
            waits = [r["waits"].get("VERIFY") for r in rs if r["waits"].get("VERIFY") is not None]
            w = sum(waits) / len(waits) if waits else None
            cells.append(f"{never:5d} {'' if late is None else late:>4} {'' if forced is None else forced:>6} "
                         f"{'' if w is None else round(w):>4}")
        print(f"{v:9s} " + "  ".join(f"{c:>22s}" for c in cells))
    print("   (late/forced empty: rows from before the deadline rule existed)")

    tr = b.get("extras", {}).get("training.json")
    if tr:
        print("\n5) training (cost = -processed per episode, mean of the batch; lower is better)")
        for name, t in tr.items():
            h = t.get("history") or []
            curve = " ".join(f"{x['current_mean']:.0f}" for x in h)
            print(f"   {name:8s} {t.get('status')}, {t.get('wall_s', 0) / 3600:.1f} h | current mean per iter: {curve}"
                  + (f" | stand-in {h[-1]['standin']:.0f}" if h else ""))


if __name__ == "__main__":
    report(load(sys.argv[1]))
