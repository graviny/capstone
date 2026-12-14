"""Table of tools/webots_supply.py runs: each mode against base of the same physics, baseline and fleet.

    python tools/webots_supply_report.py [--manifest results/webots_supply_manifest.json] [--lite results/<bundle>.json.gz]

Sums processed units over days and error sets (only (day, set) pairs where both runs finished without problems),
gain in % and days won (a day counts both error sets). With --lite, the same cells from a bound_study bundle
(rows with variant names val3_* mapped to wb_*) for a side-by-side check of the direction.
"""
import argparse
import gzip
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def cells(rows):
    """rows: dicts with phys, baseline, robots, mode, set, day, processed -> {(phys, bl, n, mode): (gain%, won, days, pairs)}"""
    by = {}
    for r in rows:
        by[(r["phys"], r["baseline"], r["robots"], r["mode"], r["set"], r["day"])] = r["processed"]
    out = {}
    for (ph, bl, n, mode, st, day), x in by.items():
        if mode == "base":
            continue
        b = by.get((ph, bl, n, "base", st, day))
        if b is None:
            continue
        c = out.setdefault((ph, bl, n, mode), {"x": 0, "b": 0, "days": {}, "pairs": 0})
        c["x"] += x
        c["b"] += b
        c["pairs"] += 1
        c["days"][day] = c["days"].get(day, 0) + x - b
    return {k: ((c["x"] / c["b"] - 1) * 100 if c["b"] else float("nan"), sum(v > 0 for v in c["days"].values()),
                len(c["days"]), c["pairs"]) for k, c in out.items()}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest", default="results/webots_supply_manifest.json")
    ap.add_argument("--lite")
    a = ap.parse_args()
    m = json.loads((ROOT / a.manifest).read_text(encoding="utf-8"))
    rows = [r for r in m["runs"].values() if not r.get("problems") and r.get("processed") is not None
            and r.get("seconds", 3600) == 3600]
    wb = cells(rows)
    lite = {}
    if a.lite:
        with gzip.open(ROOT / a.lite, "rt", encoding="utf-8") as f:
            b = json.load(f)
        lrows = []
        for r in b.get("rows", []):
            v = r.get("variant", "")
            parts = v.split("_")
            if not v.startswith("val3_") or r.get("error") or r.get("processed") is None:
                continue
            # val3_<phys>_r<n>_<set>_<bl>_<mode...>
            lrows.append({"phys": parts[1], "robots": int(parts[2][1:]), "set": parts[3], "baseline": parts[4],
                          "mode": "_".join(parts[5:]), "day": r["date"], "processed": r["processed"]})
        lite = cells(lrows)
    print("Webots: gain vs base of the same physics / baseline / fleet (sum over days x error sets)")
    print(f"{'phys':5s} {'bl':2s} {'mode':12s} {'robots':>6s} {'Webots':>9s} {'days won':>9s} {'pairs':>5s}"
          + (f" {'LiteSim':>9s}" if lite else ""))
    for k in sorted(wb):
        g, won, nd, pairs = wb[k]
        ph, bl, n, mode = k
        lt = lite.get(k)
        print(f"{ph:5s} {bl:2s} {mode:12s} {n:6d} {g:+8.2f}% {won:4d}/{nd:<4d} {pairs:5d}"
              + (f" {lt[0]:+8.2f}%" if lt else ("" if not lite else "        -")))
    probs = [(k, r["problems"]) for k, r in m["runs"].items() if r.get("problems")]
    bad = {k: (r.get("mis_shipped"), r.get("mis_processed"), r.get("rejected"), (r.get("crossdock_stats") or {}).get("stale"))
           for k, r in m["runs"].items() if any(x for x in (r.get("mis_shipped"), r.get("mis_processed"), r.get("rejected"),
                                                          (r.get("crossdock_stats") or {}).get("stale")))}
    print(f"\nruns {len(m['runs'])}, with problems {len(probs)}, with mis-shipped/mis-processed/rejected/stale {len(bad)}")
    for k, p in probs[:10]:
        print("  problem", k, p)
    for k, v in list(bad.items())[:10]:
        print("  wrong", k, v)


if __name__ == "__main__":
    main()
