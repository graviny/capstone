"""Tables of a probe v7 result file (lookahead dispatch and its distillation), with the rules of docs/probe7_design.md.

    python tools/probe7_report.py results/probe7_study_<profile>_<time>.json.gz

Gains are over days (the samples): sum over days of the change / sum of the base, with a 95% day-bootstrap interval,
and the days won / lost. "pass" = gain > 0, interval low end > 0, at least 2/3 of the decided days won.
"""
import argparse
import gzip
import json
import statistics

import numpy as np

BOOT = 2000
CONDS = ("std8", "in2x8", "lrg4", "lrg8")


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


def passes(g):
    if not g:
        return False
    decided = g[3] + g[4]
    return g[0] > 0 and g[1] > 0 and decided > 0 and g[3] >= 2 * decided / 3


def report(b):
    rows = [r for r in b["rows"] if "error" not in r]
    bad = [r for r in b["rows"] if "error" in r]
    R = {}
    for r in rows:                                # one key per (condition, policy, day), whatever the group
        R[(r["variant"].split("_", 1)[1].rsplit("_", 1)[0], r["policy"], r["date"])] = r
    days = sorted({r["date"] for r in rows})
    ev = b["design"].get("eval_days") or []
    print(f"probe v7: {len(rows)} episodes ok, {len(bad)} failed, {len(days)} days")
    if bad:
        print("   failed:", sorted({(r['variant'], r['policy']) for r in bad})[:6])

    def val(c, p, d, key):
        r = R.get((c, p, d))
        if not r:
            return None
        return r["processed"] if key == "processed" else (r.get("record_quality") or {}).get("settled_mismatch_mean")

    def pairs(c, pa, pb, key="processed", only=None):
        out = []
        for d in only or days:
            x, y = val(c, pa, d, key), val(c, pb, d, key)
            if x is not None and y is not None:
                out.append((x, y))
        return out

    def mw(c, p, only=None):
        xs = [val(c, p, d, "wrong") for d in only or days if val(c, p, d, "wrong") is not None]
        return statistics.mean(xs) if xs else None

    def mp(c, p, only=None):
        xs = [val(c, p, d, "processed") for d in only or days if val(c, p, d, "processed") is not None]
        return statistics.mean(xs) if xs else None

    print("\n0) every policy: mean processed / mean wrong slots (all days; dist_* on the evaluation days)")
    pols = ["team", "H", "info_g2", "learned_info_mu20", "roll_b", "roll_o", "roll_b5"]
    for c in CONDS:
        cells = []
        for p in pols + [f"dist_{c}", "dist_all"]:
            only = ev if p.startswith("dist_") or p == "roll_b5" else None
            if mp(c, p, only) is not None:
                cells.append(f"{p} {mp(c, p, only):5.1f}/{mw(c, p, only):5.2f}")
        if cells:
            print(f"   {c:6s}: " + " | ".join(cells))

    print("\n1) practical lookahead (roll_b, WMS records only) vs H")
    r1 = []
    for c in CONDS:
        g = gain(pairs(c, "H", "roll_b"))
        if not g:
            continue
        r1.append(passes(g))
        rs = [R[(c, "roll_b", d)].get("rollout") or {} for d in days if (c, "roll_b", d) in R]
        ch = sum(x.get("changed", 0) for x in rs) / max(1, sum(x.get("rolled", 0) for x in rs))
        print(f"   {c:6s}: {fg(g)}  wrong {mw(c, 'H') or 0:5.2f} -> {mw(c, 'roll_b') or 0:5.2f}  "
              f"(changed H's choice in {ch:.0%} of looked-ahead steps)  {'pass' if passes(g) else ''}")
    if r1:
        print(f"   rule 1: {sum(r1)}/{len(r1)} -> {'looking ahead raises throughput' if sum(r1) >= 3 else 'not shown'}")

    print("\n2) upper bound (roll_o: true shelves, -1 per wrong record) vs H, and vs the most accurate rule (team)")
    small = []
    for c in CONDS:
        g = gain(pairs(c, "H", "roll_o"))
        if not g:
            continue
        wh, wo, wt = mw(c, "H"), mw(c, "roll_o"), mw(c, "team")
        small.append(g[0] < 1.0 and (wh is None or wo is None or wo > 0.8 * wh))
        print(f"   {c:6s}: processed {fg(g)}, wrong H {wh:5.2f} -> {wo:5.2f} (team {wt:5.2f})")
        gb = gain(pairs(c, "H", "roll_b"))
        if gb and g[0] > 0:
            print(f"           roll_b reaches {gb[0] / g[0] * 100:4.0f}% of the bound's throughput gain")
    if small:
        print(f"   rule 2: {'little headroom: < 1% throughput and < 20% fewer wrong slots everywhere' if all(small) else 'headroom exists somewhere'}")

    print(f"\n3) distilled scores vs H on the {len(ev)} evaluation days (fitted on the other 16)")
    info = (b.get("extras") or {}).get("distil_info.json") or {}
    for c, m in (info.get("models") or {}).items():
        print(f"   fit {c:6s}: {m['steps']} steps, R2 {m['r2']:.3f}, picks the lookahead's best in {m['agree']:.0%} "
              f"(lookahead changed {m['lookahead_changes']:.0%})")
    r3 = []
    for c in CONDS:
        for p in (f"dist_{c}", "dist_all"):
            g = gain(pairs(c, "H", p, only=ev))
            gb = gain(pairs(c, "H", "roll_b", only=ev))
            if not g:
                continue
            if p == f"dist_{c}":
                r3.append(passes(g))
            keep = f", keeps {g[0] / gb[0] * 100:4.0f}% of roll_b's gain" if gb and gb[0] > 0 else ""
            print(f"   {c:6s} {p:10s}: {fg(g)}  wrong {mw(c, 'H', ev) or 0:5.2f} -> {mw(c, p, ev) or 0:5.2f}{keep}  "
                  f"{'pass' if passes(g) else ''}")
    if r3:
        print(f"   rule 3: {sum(r3)}/{len(r3)} -> "
              f"{'a fast learned score keeps the lookahead gain' if sum(r3) >= 3 else 'not shown'}")

    print(f"\n4) hand rule (info_g2) vs the CEM learned score, {len(ev)} evaluation days")
    r4 = []
    for c in CONDS:
        g = gain(pairs(c, "learned_info_mu20", "info_g2", only=ev))
        wl, wi = mw(c, "learned_info_mu20", ev), mw(c, "info_g2", ev)
        if not g or wl is None or wi is None:
            continue
        ok = g[0] >= -0.5 and wi <= 1.1 * wl
        r4.append(ok)
        print(f"   {c:6s}: processed {fg(g)}, wrong learned {wl:5.2f} vs hand {wi:5.2f}  {'yes' if ok else ''}")
    if r4:
        print(f"   rule 4: {sum(r4)}/{len(r4)} -> {'a hand rule does as well as CEM' if sum(r4) >= 3 else 'not shown'}")

    k8 = ev[::2]
    print(f"\n5) looking 300 s vs 120 s ahead, {len(k8)} days")
    for c in CONDS:
        g = gain(pairs(c, "roll_b", "roll_b5", only=k8))
        if g:
            print(f"   {c:6s}: {fg(g)}  wrong {mw(c, 'roll_b', k8) or 0:5.2f} -> {mw(c, 'roll_b5', k8) or 0:5.2f}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    a = ap.parse_args()
    report(json.load(gzip.open(a.file, "rt", encoding="utf-8")))


if __name__ == "__main__":
    main()
