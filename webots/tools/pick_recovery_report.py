"""Paired recovery ablations; exploratory effects, no claim from incomplete jobs."""
import gzip
import json
import sys
from collections import defaultdict


def report(bundle):
    variants = {v["name"]: v for v in bundle["design"]["variants"]}
    groups = defaultdict(dict)
    for row in bundle["rows"]:
        v = variants[row["variant"]]
        groups[(row["robots"], v["error"], row["date"], row["policy"], row["env_seed"])][v["mode"]] = row
    cells = defaultdict(list)
    for (robots, error, day, policy, seed), modes in groups.items():
        if set(modes) == {"baseline", "cooperative", "recovery", "both"}:
            cells[robots, error].append(modes)
    results = []
    print("robots error mode dates processed gain% order_s travel_m wrong reroute recovery rejected")
    for (robots, error), pairs in sorted(cells.items()):
        base = sum(p["baseline"]["processed"] for p in pairs)
        for mode in ("baseline", "cooperative", "recovery", "both"):
            rows = [p[mode] for p in pairs]
            processed = sum(r["processed"] for r in rows)
            lead = [r["order_lead_all_s"] for r in rows if r["order_lead_all_s"] is not None]
            travel = sum(sum(v["m"] for v in r["robot_travel"].values()) for r in rows)
            wrong = sum(r["mis_processed"] + r["mis_shipped"] for r in rows)
            reroute = sum(r["pick_recovery"]["cooperative_rerouted"] for r in rows)
            recovery = sum(r["pick_recovery"]["recovery_cross_dock_assigned"] for r in rows)
            rejected = sum(r["wms_rejected"] for r in rows)
            gain = 100 * (processed - base) / base if base else None
            rec = dict(robots=robots, error=error, mode=mode, pairs=len(pairs), processed=processed,
                       gain_pct=gain, order_lead_all_s=sum(lead)/len(lead) if lead else None,
                       travel_m=travel, wrong=wrong, rerouted=reroute, recovery_assigned=recovery,
                       rejected=rejected)
            results.append(rec)
            print(robots, error, mode, len(pairs), processed, round(gain, 3) if gain is not None else None,
                  round(rec['order_lead_all_s'], 1) if lead else None, round(travel), wrong, reroute, recovery, rejected)
    print('episodes', bundle['episodes_ok'], '/', bundle['episodes_planned'], 'failures', len(bundle['failures']))
    return results


if __name__ == '__main__':
    with gzip.open(sys.argv[1], 'rt') as fh:
        report(json.load(fh))
