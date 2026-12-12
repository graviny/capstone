"""Paired, date-clustered cross-docking gate. Run via bound_study.py or on a saved bundle."""
import argparse
import gzip
import json
import random
from collections import defaultdict
from pathlib import Path


def report(bundle):
    design = bundle["design"]
    variants = {v["name"]: v for v in design["variants"]}
    days = set(json.loads((Path(__file__).resolve().parents[1] / design["split"]).read_text())["train"])
    wanted = set(bundle["profile"].get("variants", variants))
    rows = defaultdict(dict)
    for row in bundle["rows"]:
        if row["variant"] not in wanted:
            continue
        v = variants[row["variant"]]
        key = (v["cell"], row["policy"], row["date"], row["env_seed"])
        rows[key][v["cross_dock"]] = row
    groups = defaultdict(list)
    for (cell, policy, day, seed), pair in rows.items():
        if len(pair) == 2:
            groups[cell].append((policy, day, seed, pair[False], pair[True]))
    expected = len(days) * len(design["policies"]) * len(bundle["profile"]["env_seeds"])
    gate = design["gate"]
    rng = random.Random(gate["bootstrap_seed"])
    results = {}
    print("cell | pairs | off -> on | gain % [95% date CI] | wins | wrong | direct | verdict")
    for cell in sorted({variants[n]["cell"] for n in wanted}):
        pairs = groups[cell]
        by_day = defaultdict(list)
        for row in pairs:
            by_day[row[1]].append(row)
        off = sum(r[3]["processed"] for r in pairs)
        on = sum(r[4]["processed"] for r in pairs)
        effect = 100 * (on - off) / off if off else 0.0
        wins = sum(r[4]["processed"] > r[3]["processed"] for r in pairs)
        non_ties = sum(r[4]["processed"] != r[3]["processed"] for r in pairs)
        win_rate = wins / non_ties if non_ties else 0.0
        dates = sorted(by_day)
        boots = []
        if dates:
            for _ in range(gate["bootstrap_draws"]):
                picked = [row for day in rng.choices(dates, k=len(dates)) for row in by_day[day]]
                b0 = sum(r[3]["processed"] for r in picked)
                boots.append(100 * sum(r[4]["processed"] - r[3]["processed"] for r in picked) / b0 if b0 else 0.0)
            boots.sort()
        ci = (boots[int(0.025 * len(boots))], boots[int(0.975 * len(boots))]) if boots else (None, None)
        wrong_ok = all(sum(r[4][metric] for r in pairs if r[0] == p) <=
                       sum(r[3][metric] for r in pairs if r[0] == p)
                       for p in design["policies"] for metric in ("mis_processed", "mis_shipped"))
        complete = len(pairs) == expected and len(by_day) == len(days)
        passed = bool(complete and effect >= 5 and ci[0] > 0 and win_rate >= 2 / 3 and wrong_ok)
        direct = sum(r[4].get("cross_dock", {}).get("completed", 0) for r in pairs)
        secondary = {}
        for metric in ("order_lead_all_s", "missed_cutoffs", "mis_processed", "mis_shipped",
                       "buffer_occ_mean"):
            values = ([r[3].get(metric) for r in pairs], [r[4].get(metric) for r in pairs])
            secondary[metric] = [sum(x for x in side if x is not None) / max(1, sum(x is not None for x in side))
                                 for side in values]
        secondary["robot_travel_m"] = [sum(sum(k.get("m", 0) for k in r[i].get("robot_travel", {}).values())
                                           for r in pairs) / len(pairs) if pairs else None for i in (3, 4)]
        results[cell] = {"complete": complete, "pairs": len(pairs), "expected_pairs": expected,
                         "off_processed": off, "on_processed": on, "gain_pct": effect,
                         "ci95_pct": ci, "wins": wins, "non_ties": non_ties, "win_rate": win_rate,
                         "wrong_ok": wrong_ok, "direct_completed": direct,
                         "secondary_off_on_mean": secondary, "pass": passed}
        print(f"{cell} | {len(pairs)}/{expected} | {off} -> {on} | {effect:.2f} [{ci[0]}, {ci[1]}] | "
              f"{wins}/{non_ties} | {'ok' if wrong_ok else 'increase'} | {direct} | "
              f"{'PASS' if passed else 'FAIL' if complete else 'INCOMPLETE'}")
    base = [r for cell, r in results.items() if cell.endswith("_base")]
    overall = "PASS" if len(base) == 6 and all(r["complete"] for r in base) and sum(r["pass"] for r in base) >= 4 else "FAIL" if len(base) == 6 and all(r["complete"] for r in base) else "INCOMPLETE"
    print(f"gate: {sum(r['pass'] for r in base)}/6 cells, {overall}")
    return {"cells": results, "gate": overall}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("bundle", type=Path)
    args = ap.parse_args()
    with gzip.open(args.bundle, "rt", encoding="utf-8") as fh:
        report(json.load(fh))
