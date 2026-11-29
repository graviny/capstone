"""Summarize complete paired Webots cells; resample dates, never episodes."""
import argparse
import json
import random
import statistics
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def interval(values, seed=20261129, n=10000):
    if not values:
        return None
    rng = random.Random(seed)
    sims = sorted(statistics.mean(rng.choices(values, k=len(values))) for _ in range(n))
    return [sims[int(0.025 * n)], sims[int(0.975 * n)]]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ledger", type=Path, default=ROOT / "logs/marapr33_webots_ledger.json")
    ap.add_argument("--out", type=Path, default=ROOT / "experiments/marapr33_webots_report.json")
    args = ap.parse_args()
    ledger = json.loads(args.ledger.read_text())
    split = json.loads((ROOT / "experiments/split_marapr33_rl.json").read_text())
    cells = defaultdict(dict)
    failures = []
    for run in ledger["runs"]:
        key = (run["part"], run["date"], run["condition"])
        if run["status"] == "complete":
            cells[key][run["policy"]] = run["metrics"]
        else:
            failures.append({k: run[k] for k in ("part", "date", "condition", "policy", "status", "started_utc")})
    comparisons = {}
    for part in ("validation", "test"):
        for condition in ("errors", "nominal"):
            rows = []
            for date in split[part]:
                policy = cells.get((part, date, condition), {})
                rows.append({"date": date, "policies": policy,
                             "es_minus_cem": (policy["es"]["units_processed"] - policy["cem"]["units_processed"])
                             if "es" in policy and "cem" in policy else None})
            diffs = [r["es_minus_cem"] for r in rows if r["es_minus_cem"] is not None]
            comparisons[f"{part}_{condition}"] = {
                "status": "complete" if len(diffs) == len(rows) else "partial",
                "paired_dates": len(diffs), "expected_dates": len(rows), "rows": rows,
                "mean_es_minus_cem_units_processed": statistics.mean(diffs) if diffs else None,
                "bootstrap_95_date_cluster": interval(diffs),
                "accuracy_violations": {p: sum(v.get("mis_processed", 0) + v.get("mis_shipped", 0)
                                                 for row in rows for q, v in row["policies"].items() if q == p)
                                        for p in ("verify", "cem", "es")}}
    result = {"metric": "units_processed", "direction": "higher_is_better", "comparison": "ES minus CEM",
              "reference_engine": "Webots", "bootstrap_resamples": 10000, "bootstrap_seed": 20261129,
              "failure_or_timeout_runs": failures, "comparisons": comparisons}
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: {"status": v["status"], "paired_dates": v["paired_dates"],
                          "mean_difference": v["mean_es_minus_cem_units_processed"],
                          "interval": v["bootstrap_95_date_cluster"]}
                      for k, v in comparisons.items()}, indent=2))


if __name__ == "__main__":
    main()
