"""Tables of a probe v8 result file (batch picking, XL layout, big fleets), with the rules of docs/probe8_design.md.

    python tools/probe8_report.py results/probe8_study_<profile>_<time>.json.gz

Gains are over days (the samples): sum over days of the change / sum of the base, with a 95% day-bootstrap interval,
and the days won / lost. "pass" = gain > 0, interval low end > 0, at least 2/3 of the decided days won.
"""
import argparse
import gzip
import json
import statistics

import numpy as np

BOOT = 2000
CONDS = ("lrg8", "lrg14", "xl16", "xl32")
ERRS = ("mixed", "hidden")
BATCH = ("batch_fcfs", "batch_seed", "batch_region", "batch_acc")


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
    R = {(r["variant"], r["policy"], r["date"]): r for r in rows}
    days = sorted({r["date"] for r in rows})
    print(f"probe v8: {len(rows)} episodes ok, {len(bad)} failed, {len(days)} days")
    if bad:
        print("   failed:", sorted({(r['variant'], r['policy']) for r in bad})[:6])

    def val(v, p, d, key):
        r = R.get((v, p, d))
        if not r:
            return None
        if key == "processed":
            return r["processed"]
        if key == "wrong":
            return (r.get("record_quality") or {}).get("settled_mismatch_mean")
        if key == "exc":
            ev = r.get("events") or {}
            return ev.get("SHORT_PICK", 0) + ev.get("ITEM_MISMATCH", 0) + ev.get("DESTINATION_OCCUPIED", 0)
        if key == "empty_m":
            return (r.get("robot_travel") or {}).get("to_task", {}).get("m")
        return r.get(key)

    def pairs(va, pa, vb, pb, key="processed"):
        out = []
        for d in days:
            x, y = val(va, pa, d, key), val(vb, pb, d, key)
            if x is not None and y is not None:
                out.append((x, y))
        return out

    def mean(v, p, key):
        xs = [val(v, p, d, key) for d in days if val(v, p, d, key) is not None]
        return statistics.mean(xs) if xs else None

    print("\n0) every policy, reads reported: processed / wrong slots / exceptions / empty travel m / busy share")
    for c in CONDS:
        for e in ERRS:
            v = f"W_{c}_{e}_r"
            cells = []
            for p in ("team", "H") + BATCH:
                if mean(v, p, "processed") is not None:
                    cells.append(f"{p.replace('batch_', 'b_')} {mean(v, p, 'processed'):5.0f}/{mean(v, p, 'wrong'):4.2f}/"
                                 f"{mean(v, p, 'exc'):4.1f}/{mean(v, p, 'empty_m'):5.0f}/{mean(v, p, 'busy_share'):.2f}")
            if cells:
                print(f"   {c:5s} {e:6s}: " + " | ".join(cells))

    print("\n1) batch picking (seed rule, 3 cartons) vs single cartons (H)")
    r1 = []
    for c in CONDS:
        for e in ERRS:
            v = f"W_{c}_{e}_r"
            g = gain(pairs(v, "H", v, "batch_seed"))
            if g:
                r1.append(passes(g))
                print(f"   {c:5s} {e:6s}: {fg(g)}  {'pass' if passes(g) else ''}")
    if r1:
        print(f"   rule 1: {sum(r1)}/{len(r1)} -> {'batch picking raises throughput' if sum(r1) >= 6 else 'not shown'}")

    print("\n2) how cartons are grouped: each rule vs first come first served (batch_fcfs)")
    r2 = []
    for c in CONDS:
        for e in ERRS:
            v = f"W_{c}_{e}_r"
            parts, best = [], None
            for p in ("batch_seed", "batch_region", "batch_acc"):
                g = gain(pairs(v, "batch_fcfs", v, p))
                if g:
                    parts.append(f"{p[6:]} {fg(g)}")
                    best = g if best is None or g[0] > best[0] else best
            if best:
                r2.append(best[0] >= 2.0 and passes(best))
                print(f"   {c:5s} {e:6s}: " + " | ".join(parts))
    if r2:
        print(f"   rule 2: {sum(r2)}/{len(r2)} cells where the best rule beats FCFS by >= 2% -> "
              f"{'grouping matters' if sum(r2) >= len(r2) / 2 else 'grouping matters little'}")

    print("\n3) passive reads (counted only -> reported): single cartons (H) vs batch picking (seed)")
    r3 = []
    for c in CONDS:
        for e in ERRS:
            vm, vr = f"R_{c}_{e}_m", f"W_{c}_{e}_r"
            gs, gb = gain(pairs(vm, "H", vr, "H")), gain(pairs(vm, "batch_seed", vr, "batch_seed"))
            if gs and gb:
                r3.append(gb[0] > gs[0])
                print(f"   {c:5s} {e:6s}: single {fg(gs)} | batch {fg(gb)}  "
                      f"exceptions single {mean(vm, 'H', 'exc') or 0:4.1f}->{mean(vr, 'H', 'exc') or 0:4.1f}, "
                      f"batch {mean(vm, 'batch_seed', 'exc') or 0:4.1f}->{mean(vr, 'batch_seed', 'exc') or 0:4.1f}")
    if r3:
        print(f"   rule 3: {sum(r3)}/{len(r3)} -> "
              f"{'record errors cost more with batch picking (passive reads gain more)' if sum(r3) >= 6 else 'not shown'}")

    print("\n4) accuracy-aware grouping (batch_acc) vs seed rule")
    r4 = []
    for c in CONDS:
        for e in ERRS:
            v = f"W_{c}_{e}_r"
            g = gain(pairs(v, "batch_seed", v, "batch_acc"))
            xs, xa = mean(v, "batch_seed", "exc"), mean(v, "batch_acc", "exc")
            ws, wa = mean(v, "batch_seed", "wrong"), mean(v, "batch_acc", "wrong")
            if g and xs is not None:
                ok = g[0] >= -0.5 and (xa < xs or wa < ws)
                r4.append(ok)
                print(f"   {c:5s} {e:6s}: processed {fg(g)}, exceptions {xs:4.1f} -> {xa:4.1f}, wrong {ws:4.2f} -> {wa:4.2f}"
                      f"  {'yes' if ok else ''}")
    if r4:
        print(f"   rule 4: {sum(r4)}/{len(r4)} -> "
              f"{'grouping around unconfirmed shelves keeps throughput and cuts errors' if sum(r4) >= 6 else 'not shown'}")

    print("\n5) 5 cartons a trip vs 3")
    for c in ("lrg14", "xl32"):
        for e in ERRS:
            for p in ("batch_seed", "batch_acc"):
                g = gain(pairs(f"W_{c}_{e}_r", p, f"C_{c}_{e}_r", p))
                if g:
                    print(f"   {c:5s} {e:6s} {p:10s}: {fg(g)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    a = ap.parse_args()
    report(json.load(gzip.open(a.file, "rt", encoding="utf-8")))


if __name__ == "__main__":
    main()
