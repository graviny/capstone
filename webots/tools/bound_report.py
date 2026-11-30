"""Tables from a bound study result file (results/bound_study_<profile>_<time>.json.gz).

    python tools/bound_report.py results/bound_study_quick_20261201-010203.json.gz

1. Bounds: processed units of each variant vs base, for the team WES and for the best policy of each
   episode, paired by (scenario, environment seed).
2. Policy spread inside each variant: every policy vs the team WES (processed and processing backlog).
3. Bottlenecks per variant (team WES): robot use, inbound buffer, outbound lanes, why pending PICKs wait.
4. Hungarian vs greedy decisions (hcem): steps with idle robots and how often the decision differs.
"""
import gzip
import json
import statistics as st
import sys
from collections import defaultdict


def load(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def report(b):
    rows = b["rows"]
    variants = [v["name"] for v in b["design"]["variants"] if any(r["variant"] == v["name"] for r in rows)]
    policies = [p for p in b["design"]["policies"] if any(r["policy"] == p for r in rows)]
    R = {(r["variant"], r["policy"], r["date"], r["env_seed"]): r for r in rows}
    eps = sorted({(r["date"], r["env_seed"]) for r in rows})
    m = b["manifest"]
    print(f"\nbound study '{b['design']['name']}', profile {b['profile_name']}: {b['episodes_ok']}/{b['episodes_planned']} "
          f"episodes ok, {len(b['failures'])} failed, {len(b['missing_inputs'])} inputs missing; "
          f"commit {str(m.get('git_commit'))[:8]}, {m.get('cpu_count')} cpus, {b['wall_s'] / 60:.0f} min")

    def tot(v, p, key="processed", pairs=None):
        xs = [R[(v, p, d, s)][key] for d, s in (pairs or eps) if (v, p, d, s) in R and R[(v, p, d, s)].get(key) is not None]
        return sum(xs), len(xs)

    def best(v, d, s):
        xs = [R[(v, p, d, s)]["processed"] for p in policies if (v, p, d, s) in R]
        return max(xs) if xs else None

    print("\n1) bounds: processed units, variant vs base (paired episodes)")
    print(f"{'variant':20s} {'team':>8s} {'vs base':>8s} {'best':>8s} {'vs base':>8s} {'released':>9s}  what")
    for v in variants:
        pairs = [(d, s) for d, s in eps if (v, "team", d, s) in R and ("base", "team", d, s) in R]
        t, _ = tot(v, "team", pairs=pairs)
        tb, _ = tot("base", "team", pairs=pairs)
        bv = sum(best(v, d, s) or 0 for d, s in pairs)
        bb = sum(best("base", d, s) or 0 for d, s in pairs)
        rel = sum(R[(v, "team", d, s)]["released"] for d, s in pairs)
        what = next(x.get("what", "") for x in b["design"]["variants"] if x["name"] == v)
        if pairs:
            print(f"{v:20s} {t:8d} {100 * (t / tb - 1):+7.1f}% {bv:8d} {100 * (bv / bb - 1):+7.1f}% {rel:9d}  {what}")

    print("\n2) policy spread: processed vs team WES in the same variant (sum over paired episodes; backlog = processing backlog area, lower is better)")
    print(f"{'variant':20s} " + " ".join(f"{p:>14s}" for p in policies) + f" {'oracle':>8s}")
    for v in variants:
        pairs = [(d, s) for d, s in eps if all((v, p, d, s) in R for p in policies)]
        if not pairs:
            continue
        t, _ = tot(v, "team", pairs=pairs)
        tbl, _ = tot(v, "team", "processing_backlog_auc_s", pairs)
        cells = []
        for p in policies:
            x, _ = tot(v, p, pairs=pairs)
            bl, _ = tot(v, p, "processing_backlog_auc_s", pairs)
            cells.append(f"{100 * (x / t - 1):+5.1f}%/{100 * (bl / tbl - 1):+5.1f}%" if t and tbl else "-")
        orc = sum(best(v, d, s) for d, s in pairs)
        print(f"{v:20s} " + " ".join(f"{c:>14s}" for c in cells) + f" {100 * (orc / t - 1):+7.1f}%  (n={len(pairs)})")

    print("\n3) bottlenecks under the team WES (means over episodes)")
    print(f"{'variant':20s} {'busy':>5s} {'idle+work':>9s} {'buf full':>8s} {'lane full':>9s} {'pick wait s: stock / lane / robot':>36s} {'SHORT_PICK':>10s}")
    for v in variants:
        xs = [r for r in rows if r["variant"] == v and r["policy"] == "team"]
        if not xs:
            continue
        mean = lambda k: st.mean(r[k] for r in xs if r.get(k) is not None)  # noqa: E731
        w = defaultdict(float)
        for r in xs:
            for k, val in r["pick_wait_s"].items():
                w[k] += val
        picks = sum(r["released"] for r in xs) or 1
        print(f"{v:20s} {mean('busy_share'):5.2f} {mean('idle_with_work_share'):9.2f} {mean('buffer_full_share'):8.2f} "
              f"{mean('any_lane_full_share'):9.2f} {w['stock'] / picks:12.0f} / {w['lane_full'] / picks:6.0f} / {w['robot'] / picks:6.0f} "
              f"{st.mean(r['events']['SHORT_PICK'] for r in xs):10.1f}")

    hx = [r for r in rows if r["policy"] == "hcem" and "match_all_steps" in r]
    if hx:
        print("\n4) Hungarian vs greedy (hcem), sums per variant")
        print(f"{'variant':20s} {'steps':>9s} {'>=2 idle':>9s} {'differs':>8s} {'>=1 idle':>9s} {'differs':>8s} {'1 idle':>8s} {'differs':>8s}")
        for v in variants:
            xs = [r for r in hx if r["variant"] == v]
            if not xs:
                continue
            s = lambda d, k: sum(r[d][k] for r in xs)  # noqa: E731
            print(f"{v:20s} {s('match_stats', 'steps'):9d} {s('match_stats', 'multi_steps'):9d} "
                  f"{s('match_stats', 'differs_from_greedy'):8d} {s('match_all_steps', 'steps_with_idle'):9d} "
                  f"{s('match_all_steps', 'differs'):8d} {s('match_all_steps', 'single_idle_steps'):8d} "
                  f"{s('match_all_steps', 'differs_single_idle'):8d}")
    if b["failures"]:
        print(f"\nfailures ({len(b['failures'])}), first: {b['failures'][0].get('error')}")


if __name__ == "__main__":
    report(load(sys.argv[1]))
