"""Paired Webots comparison of the v4 protocol (docs/cem_v4_experiment_rulebook.md section 2).

    python tools/v4_compare.py validation --methods S H cem_v4_existing_r0 ... hcem_v4_r2 [--ref S H]
        [--pair hcem_v4_r0=cem_v4_existing_r0 ...] [--days ...] [--out x.json]
Reads the runs in logs/v4/manifest_webots_<part>*.json. Primary metric research_metrics.units_processed (higher
is better). Per scenario (date x condition) the difference method - reference (positive: the method processed
more); mean and a 95% interval from a paired bootstrap that resamples dates (both conditions of a date together),
10,000 draws, analysis seed 0; also each condition alone. --pair adds the main v4 comparison new CEM vs existing
CEM per optimiser seed r. mis_processed and mis_shipped are totalled per method: a method with either above 0 is
not declared a winner on throughput. A scenario missing any method is listed, never dropped silently.
"""
import argparse
import json
import random
import statistics
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
B, SEED = 10_000, 0
METRIC = "units_processed"


def boot(by_date):
    """by_date: {date: [diffs]} -> (mean over scenarios, lo, hi) resampling dates."""
    dates = sorted(by_date)
    flat = [x for d in dates for x in by_date[d]]
    rnd = random.Random(SEED)
    means = []
    for _ in range(B):
        pick = [x for d in rnd.choices(dates, k=len(dates)) for x in by_date[d]]
        means.append(sum(pick) / len(pick))
    means.sort()
    return statistics.mean(flat), means[int(0.025 * B)], means[int(0.975 * B) - 1]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("part", choices=("validation", "test"))
    ap.add_argument("--methods", nargs="+", required=True)
    ap.add_argument("--ref", nargs="+", default=["S", "H"])
    ap.add_argument("--pair", nargs="*", default=[], help="new=existing, e.g. hcem_v4_r0=cem_v4_existing_r0")
    ap.add_argument("--days", nargs="*", help="only these dates")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    pairs = [tuple(p.split("=")) for p in a.pair]
    runs = {}                                       # manifest_webots_<part>.json and concurrent runners' _<tag>.json
    for p in sorted((ROOT / "logs" / "v4").glob(f"manifest_webots_{a.part}*.json")):
        runs.update(json.loads(p.read_text(encoding="utf-8"))["runs"])
    cells = defaultdict(dict)                       # (date, condition) -> method -> row
    problems = []
    for name, r in runs.items():
        if r["method"] not in a.methods or (a.days and Path(r["source"]).name[:10] not in a.days):
            continue
        if r["problems"]:
            problems.append((name, r["problems"]))
            continue
        s = json.loads((ROOT / "logs" / name / "summary.json").read_text(encoding="utf-8"))
        rm = s["research_metrics"]
        cond = "errors" if "v4_errors" in r["source"] else "nominal"
        cells[(Path(r["source"]).name[:10], cond)][r["method"]] = {
            METRIC: rm[METRIC], "mis_processed": rm["mis_processed"], "mis_shipped": s["mis_shipped"],
            "released": s["units_released"], "backlog_at_end": rm["unit_processing_backlog_at_end"],
            "backlog_auc": rm["unit_processing_backlog_auc_s"], "shipped": s["units_shipped"],
            "slips_injected": (s.get("record_slips") or {}).get("injected")}
    complete = {k: v for k, v in cells.items() if all(m in v for m in a.methods)}
    incomplete = {f"{k[0]}/{k[1]}": sorted(set(a.methods) - set(v)) for k, v in cells.items() if k not in complete}
    res = {"part": a.part, "metric": f"research_metrics.{METRIC} (higher is better)",
           "bootstrap": {"draws": B, "seed": SEED, "unit": "date (both conditions together)"},
           "complete_scenarios": len(complete), "incomplete": incomplete, "run_problems": problems,
           "mean": {}, "mis_processed_total": {}, "mis_shipped_total": {}, "diff": {}}
    for cond in ("all", "nominal", "errors"):
        ks = [k for k in complete if cond == "all" or k[1] == cond]
        if not ks:
            continue
        res["mean"][cond] = {m: statistics.mean(complete[k][m][METRIC] for k in ks) for m in a.methods}
        res["mis_processed_total"][cond] = {m: sum(complete[k][m]["mis_processed"] for k in ks) for m in a.methods}
        res["mis_shipped_total"][cond] = {m: sum(complete[k][m]["mis_shipped"] for k in ks) for m in a.methods}
        comps = [(m, ref) for ref in a.ref for m in a.methods if m != ref] + pairs
        for m, ref in comps:
            by_date = defaultdict(list)
            for k in ks:
                by_date[k[0]].append(complete[k][m][METRIC] - complete[k][ref][METRIC])
            mean, lo, hi = boot(by_date)
            res["diff"].setdefault(cond, {})[f"{m} - {ref}"] = {
                "mean": round(mean, 2), "ci95": [round(lo, 2), round(hi, 2)], "n_scenarios": len(ks),
                "n_dates": len(by_date), "method_higher": sum(1 for k in ks if complete[k][m][METRIC] > complete[k][ref][METRIC]),
                "method_lower": sum(1 for k in ks if complete[k][m][METRIC] < complete[k][ref][METRIC])}
    res["scenarios"] = {f"{k[0]}/{k[1]}": v for k, v in sorted(complete.items())}
    if a.out:
        a.out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(f"{a.part}: {len(complete)} complete scenarios, incomplete {len(incomplete)}, run problems {len(problems)}")
    for cond, d in res["diff"].items():
        print(f"\n[{cond}] mean {METRIC}: " + ", ".join(f"{m} {v:.1f}" for m, v in res["mean"][cond].items()))
        print(f"  mis_processed: {res['mis_processed_total'][cond]}  mis_shipped: {res['mis_shipped_total'][cond]}")
        for k, v in d.items():
            print(f"  {k:40s} {v['mean']:+8.2f}  [{v['ci95'][0]:+.2f}, {v['ci95'][1]:+.2f}]  "
                  f"higher in {v['method_higher']}/{v['n_scenarios']}, lower in {v['method_lower']}")


if __name__ == "__main__":
    main()
