"""Tables of a probe v11 result file (screening on the training days, or confirmation on the evaluation days), with the
rules of docs/probe11_design.md; and, with --confirm-design, the confirmation design for the candidates that passed.

    python tools/probe11_report.py results/probe11_study_screen_<time>.json.gz [--confirm-design results/probe11c_study.json]
    python tools/probe11_report.py results/probe11c_study_confirm_<time>.json.gz

Each policy against batch_fcfs in 6 cells (large 14, XL 16, XL 32 x current / hidden errors), all days and without
the one-region days. Gains: sum over days of the change / sum of the base, 95% day-bootstrap interval, days won/lost.
Screening: a candidate passes if, in at least 4 of the 6 cells (all days), throughput +3% or more with the interval's
low end > 0 and 2/3 of the decided days won, or throughput no worse than -0.5% with mean wrong slots 20% fewer.
Confirmation: the same rule on the evaluation days, for throughput only (the +3% rule).
"""
import argparse
import gzip
import json
import statistics

import numpy as np

BOOT = 2000
CELLS = [(c, e) for c in ("lrg14", "xl16", "xl32") for e in ("mixed", "hidden")]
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


def judge(b, verbose=True):
    """Returns {policy: cells passed} for every candidate in the file."""
    rows = [r for r in b["rows"] if "error" not in r]
    R = {(r["variant"], r["policy"], r["date"]): r for r in rows}
    days = sorted({r["date"] for r in rows})
    skip = set(b["design"].get("one_region_days") or [])
    normal = [d for d in days if d not in skip]
    confirm = b["design"]["name"].endswith("c")
    pols = sorted({r["policy"] for r in rows} - {BASE})
    prefix = sorted({r["variant"].split("_", 1)[0] for r in rows})[0]

    def val(v, p, d, key):
        r = R.get((v, p, d))
        if not r:
            return None
        if key == "wrong":
            return (r.get("record_quality") or {}).get("settled_mismatch_mean")
        if key == "stock_share":
            w = r.get("pick_wait_s") or {}
            s = sum(w.values())
            return w.get("stock", 0.0) / s if s else None
        return r.get(key)

    def mean(v, p, key, ds):
        xs = [val(v, p, d, key) for d in ds if val(v, p, d, key) is not None]
        return statistics.mean(xs) if xs else None

    def pairs(v, p, ds):
        return [(val(v, BASE, d, "processed"), val(v, p, d, "processed")) for d in ds
                if val(v, BASE, d, "processed") is not None and val(v, p, d, "processed") is not None]

    if verbose:
        print(f"probe v11 {'confirmation (evaluation days)' if confirm else 'screening (training days)'}: "
              f"{len(rows)} episodes ok, {len(b['rows']) - len(rows)} failed, {len(days)} days, one-region days "
              f"{sorted(skip & set(days))}")
        print("\n0) processed / wrong slots / share of PICK waiting that was for stock / buffer full / busy (all days)")
        for c, e in CELLS:
            v = f"{prefix}_{c}_{e}"
            cells = []
            for p in [BASE] + pols:
                if mean(v, p, "processed", days) is not None:
                    cells.append(f"{p.replace('bx_', '').replace('batch_', '')} {mean(v, p, 'processed', days):5.0f}/"
                                 f"{mean(v, p, 'wrong', days):4.2f}/{mean(v, p, 'stock_share', days) or 0:.2f}/"
                                 f"{mean(v, p, 'buffer_full_share', days):.2f}/{mean(v, p, 'busy_share', days):.2f}")
            print(f"   {c:5s} {e:6s}: " + " | ".join(cells))
        for p in pols:
            st = [R[k].get("batch") or {} for k in R if k[1] == p]
            if st and any(x.get("xdock") for x in st):
                print(f"   {p}: cross-docked {statistics.mean(x.get('xdock', 0) for x in st):.0f} cartons per run")
        info = (b.get("extras") or {}).get("training_info.json") or {}
        if "probe11_prio" in info:
            print(f"   learned weights: {info['probe11_prio']['weights']} ({info['probe11_prio'].get('minutes')} min)")
        print(f"\n1) each policy vs {BASE} (all days | without one-region days); wrong slots")
    passed = {}
    for p in pols:
        ok = 0
        for c, e in CELLS:
            v = f"{prefix}_{c}_{e}"
            g, gn = gain(pairs(v, p, days)), gain(pairs(v, p, normal))
            wb, wc = mean(v, BASE, "wrong", days), mean(v, p, "wrong", days)
            if not g or wb is None or wc is None:
                continue
            decided = g[3] + g[4]
            thr = g[0] >= 3.0 and g[1] > 0 and decided > 0 and g[3] >= 2 * decided / 3
            acc = (not confirm) and g[0] >= -0.5 and wb > 0 and wc <= 0.8 * wb
            ok += thr or acc
            if verbose:
                print(f"   {p:12s} {c:5s} {e:6s}: {fg(g)} | {fg(gn)}  wrong {wb:4.2f} -> {wc:4.2f}  "
                      f"{'throughput' if thr else ''}{'accuracy' if acc else ''}")
        passed[p] = ok
        if verbose:
            verdict = ("CONFIRMED" if ok >= 4 else "not confirmed") if confirm else ("passes" if ok >= 4 else "stops here")
            print(f"   {p}: {ok}/6 cells -> {verdict}\n")
    return passed


def report(b):
    """Called by tools/bound_study.py at the end of a run (design "report")."""
    judge(b)


def confirm_design(b, path):
    """The confirmation design: same conditions on the evaluation days, baseline + learned + candidates that passed."""
    d = b["design"]
    passed = [p for p, k in judge(b, verbose=False).items() if k >= 4 and p != "bx_learned"]
    cf = d["confirm"]
    pols = list(dict.fromkeys(cf["always"][:1] + passed + cf["always"][1:]))
    variants = [{**v, "name": v["name"].replace("Y_", "C_"), "policies": pols, "group": "C"} for v in d["variants"]]
    names = [v["name"] for v in variants]
    out = {**d, "name": d["name"] + "c", "split": cf["split"], "scenario_sets": cf["scenario_sets"], "variants": variants,
           "profiles": {"confirm": {"days": {"train": "all"}, "env_seeds": [0], "variants": names}},
           "partial": cf["partial"], "bundle": cf["bundle"], "screen_passed": passed}
    out.pop("training", None)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1)
    print(f"confirmation design {path}: policies {pols} ({'screening passed: ' + ', '.join(passed) if passed else 'none passed screening'})")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("--confirm-design", help="write the confirmation design here (from a screening file)")
    a = ap.parse_args()
    b = json.load(gzip.open(a.file, "rt", encoding="utf-8"))
    if a.confirm_design:
        confirm_design(b, a.confirm_design)
    else:
        judge(b)


if __name__ == "__main__":
    main()
