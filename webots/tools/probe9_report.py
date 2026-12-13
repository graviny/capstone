"""Tables of a probe v9 screening file, with the rule of docs/probe9_design.md.

    python tools/probe9_report.py results/probe9_study_<profile>_<time>.json.gz

Each candidate against batch_fcfs (batch picking, FCFS, 3 cartons) in 6 cells (large 14, XL 16, XL 32 x current /
hidden errors). Gains are over days: sum over days of the change / sum of the base, with a 95% day-bootstrap interval
and the days won / lost. A candidate goes on to the confirmation run if, in at least 4 of the 6 cells, either
    throughput +3% or more with the interval's low end > 0 and 2/3 of the decided days won, or
    throughput no worse than -0.5% and mean wrong slots at least 20% fewer.
"""
import argparse
import gzip
import json
import statistics

import numpy as np

BOOT = 2000
CELLS = [(c, e) for c in ("lrg14", "xl16", "xl32") for e in ("mixed", "hidden")]
CANDS = ("bx_late3", "bx_late5", "bx_dual", "bx_stay", "bx_stage")
BASE = "batch_fcfs"


def gain(pairs, seed=0):
    if not pairs:
        return None
    a, c = np.array([x for x, _ in pairs], float), np.array([y for _, y in pairs], float)
    g = (c.sum() / a.sum() - 1) * 100
    idx = np.random.default_rng(seed).integers(0, len(a), size=(BOOT, len(a)))
    bs = (c[idx].sum(1) / a[idx].sum(1) - 1) * 100
    lo, hi = np.percentile(bs, [2.5, 97.5])
    return g, lo, hi, int((c > a).sum()), int((c < a).sum()), len(a)


def fg(x):
    return "-" if not x else f"{x[0]:+5.1f}% [{x[1]:+4.1f},{x[2]:+4.1f}] {x[3]:2d}/{x[4]:<2d}"


def report(b):
    rows = [r for r in b["rows"] if "error" not in r]
    bad = [r for r in b["rows"] if "error" in r]
    R = {(r["variant"], r["policy"], r["date"]): r for r in rows}
    days = sorted({r["date"] for r in rows})
    print(f"probe v9 screening: {len(rows)} episodes ok, {len(bad)} failed, {len(days)} days")
    if bad:
        print("   failed:", sorted({(r['variant'], r['policy']) for r in bad})[:6])
        print("   first error:", bad[0].get("error"), (bad[0].get("traceback") or "")[-600:])

    def val(v, p, d, key):
        r = R.get((v, p, d))
        if not r:
            return None
        if key == "wrong":
            return (r.get("record_quality") or {}).get("settled_mismatch_mean")
        if key == "empty_m":
            return (r.get("robot_travel") or {}).get("to_task", {}).get("m")
        return r.get(key)

    def mean(v, p, key):
        xs = [val(v, p, d, key) for d in days if val(v, p, d, key) is not None]
        return statistics.mean(xs) if xs else None

    print("\n0) mean processed / wrong slots / empty travel m / busy share, and what each candidate did")
    for c, e in CELLS:
        v = f"S_{c}_{e}"
        cells = []
        for p in (BASE,) + CANDS:
            if mean(v, p, "processed") is not None:
                cells.append(f"{p.replace('bx_', '').replace('batch_', '')} {mean(v, p, 'processed'):5.0f}/"
                             f"{mean(v, p, 'wrong'):4.2f}/{mean(v, p, 'empty_m'):5.0f}/{mean(v, p, 'busy_share'):.2f}")
        print(f"   {c:5s} {e:6s}: " + " | ".join(cells))
    for p in CANDS:
        st = [R[k].get("batch") or {} for k in R if k[1] == p]
        if st:
            keys = sorted({k for x in st for k in x})
            print(f"   {p}: " + ", ".join(f"{k} {statistics.mean(x.get(k, 0) for x in st):.0f}" for k in keys) + " (per run)")

    print(f"\n1) each candidate vs {BASE}: processed gain; wrong slots base -> candidate")
    advance = []
    for p in CANDS:
        ok = 0
        for c, e in CELLS:
            v = f"S_{c}_{e}"
            pairs = [(val(v, BASE, d, "processed"), val(v, p, d, "processed")) for d in days]
            g = gain([x for x in pairs if None not in x])
            wb, wc = mean(v, BASE, "wrong"), mean(v, p, "wrong")
            if not g or wb is None or wc is None:
                continue
            decided = g[3] + g[4]
            thr = g[0] >= 3.0 and g[1] > 0 and decided > 0 and g[3] >= 2 * decided / 3
            acc = g[0] >= -0.5 and wb > 0 and wc <= 0.8 * wb
            ok += thr or acc
            print(f"   {p:9s} {c:5s} {e:6s}: {fg(g)}  wrong {wb:4.2f} -> {wc:4.2f}  "
                  f"{'throughput' if thr else ''}{'accuracy' if acc else ''}")
        if ok >= 4:
            advance.append(p)
        print(f"   {p}: {ok}/6 cells -> {'ADVANCES to confirmation' if ok >= 4 else 'stops here'}\n")
    print("candidates for the confirmation run:", advance or "none")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    a = ap.parse_args()
    report(json.load(gzip.open(a.file, "rt", encoding="utf-8")))


if __name__ == "__main__":
    main()
