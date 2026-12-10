"""Tables of a probe v5 result file, with the rules of docs/probe5_design.md.

    python tools/probe5_report.py results/probe5_study_<profile>_<time>.json.gz

Gains are over days (the samples): sum over days of the change / sum of the base, with a 95% day-bootstrap interval,
and the days won / lost. "pass" = gain > 0, interval low end > 0, at least 2/3 of the decided days won.
"""
import argparse
import gzip
import json
import statistics

import numpy as np

BOOT = 2000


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
    V = {v["name"]: v for v in b["design"]["variants"]}
    R = {(r["variant"], r["policy"], r["date"]): r for r in rows}
    days = sorted({r["date"] for r in rows})
    print(f"probe v5: {len(rows)} episodes ok, {len(bad)} failed, {len(days)} days")

    def proc(v, p, d):
        r = R.get((v, p, d))
        return r["processed"] if r else None

    def wrong(v, p, d):
        r = R.get((v, p, d))
        return (r.get("record_quality") or {}).get("settled_mismatch_mean") if r else None

    def pairs(va, pa, vb, pb, f=proc, only=None):
        out = []
        for d in only or days:
            x, y = f(va, pa, d), f(vb, pb, d)
            if x is not None and y is not None:
                out.append((x, y))
        return out

    def mean_wrong(v, p, only=None):
        xs = [wrong(v, p, d) for d in only or days if wrong(v, p, d) is not None]
        return statistics.mean(xs) if xs else None

    def fewer_wrong_days(va, pa, vb, pb, only=None):
        ps = pairs(va, pa, vb, pb, wrong, only)
        return sum(y < x for x, y in ps), sum(y > x for x, y in ps)

    conds = [("std_base", 4), ("std_base", 8), ("lrg_rlx", 8)]
    pols = ["team", "H", "learned_info_mu20"]

    print("\n1) passive reads, mixed fleet, speed-aware (ma -> ra): processed gain; wrong slots ma -> ra")
    r1 = []
    for c, n in conds:
        for e in ("mixed", "hidden"):
            for p in pols:
                va, vb = f"M_{c}_r{n}_{e}_ma", f"M_{c}_r{n}_{e}_ra"
                g = gain(pairs(va, p, vb, p))
                if not g:
                    continue
                if c == "std_base" and e == "mixed" and p in ("team", "H"):
                    r1.append(passes(g))
                print(f"   {c}{n:<2d} {e:6s} {p:18s} {fg(g):>32s}  wrong {mean_wrong(va, p) or 0:5.2f} -> "
                      f"{mean_wrong(vb, p) or 0:5.2f}  {'pass' if passes(g) else ''}")
    if r1:
        print(f"   rule 1: {sum(r1)}/{len(r1)} -> {'main effect holds with a mixed fleet' if all(r1) else 'not shown'}")

    print("\n2) speed-aware dispatch (rb -> ra): processed gain")
    r2 = []
    for c, n in conds:
        for e in ("mixed", "hidden"):
            for p in pols:
                g = gain(pairs(f"M_{c}_r{n}_{e}_rb", p, f"M_{c}_r{n}_{e}_ra", p))
                if not g:
                    continue
                if p in ("team", "H"):
                    r2.append(passes(g))
                print(f"   {c}{n:<2d} {e:6s} {p:18s} {fg(g):>32s}  {'pass' if passes(g) else ''}")
    if r2:
        print(f"   rule 2: {sum(r2)}/{len(r2)} team/H cells pass -> "
              f"{'speed-aware dispatch helps' if sum(r2) >= 2 * len(r2) / 3 else 'not shown'}")

    def accurate(vb, pb, va, pa, only=None):
        """pb vs pa: wrong slots at least 20% fewer, processed loss within 0.5%, fewer wrong slots on 2/3 of decided days."""
        wa, wb = mean_wrong(va, pa, only), mean_wrong(vb, pb, only)
        g = gain(pairs(va, pa, vb, pb, only=only))
        won, lost = fewer_wrong_days(va, pa, vb, pb, only)
        ok = (wa and wb is not None and g and wb <= 0.8 * wa and g[0] >= -0.5 and won + lost > 0
              and won >= 2 * (won + lost) / 3)
        return ok, wa, wb, g, won, lost

    print("\n3) probe v4 learned score vs H, mixed fleet, speed-aware, reads reported (ra)")
    r3 = []
    for c, n in conds:
        for e in ("mixed", "hidden"):
            v = f"M_{c}_r{n}_{e}_ra"
            ok, wa, wb, g, won, lost = accurate(v, "learned_info_mu20", v, "H")
            if wa is None:
                continue
            r3.append(ok)
            print(f"   {c}{n:<2d} {e:6s}: wrong {wa:5.2f} -> {wb:5.2f} ({(wb / wa - 1) * 100 if wa else 0:+5.1f}%), "
                  f"processed {fg(g)}, fewer wrong on {won}/{won + lost} days  {'yes' if ok else ''}")
    if r3:
        print(f"   rule 3: {sum(r3)}/{len(r3)} -> {'the learned score stays more accurate' if sum(r3) >= 4 else 'not shown'}")

    ev = b["design"].get("eval_days") or []
    print(f"\n4) retrained scores (robot-speed features) vs the probe v4 score, {len(ev)} evaluation days")
    info = (b.get("extras") or {}).get("training_info.json") or {}
    for k in ("probe5_het_mu20_r0", "probe5_het_mu20_r1"):
        if k in info:
            w = info[k]["weights"]
            print(f"   {k}: slow {w.get('slow', 0):+.2f}, slow_pick {w.get('slow_pick', 0):+.2f}, dist {w.get('dist', 0):+.2f}, "
                  f"lam {info[k]['lam']:.2f}, {info[k].get('minutes')} min")
    seeds = {}
    for p in ("learned_info_het_r0", "learned_info_het_r1"):
        res = []
        for c, n in conds:
            for e in ("mixed", "hidden"):
                ve, vm = f"E_{c}_r{n}_{e}_ra", f"M_{c}_r{n}_{e}_ra"
                g = gain(pairs(vm, "learned_info_mu20", ve, p, only=ev))
                wa, wb = mean_wrong(vm, "learned_info_mu20", ev), mean_wrong(ve, p, ev)
                if not g or wa is None or wb is None:
                    continue
                ok = g[0] >= 0 and wb <= wa
                res.append(ok)
                print(f"   {p} {c}{n:<2d} {e:6s}: processed {fg(g)}, wrong {wa:5.2f} -> {wb:5.2f}  {'yes' if ok else ''}")
        seeds[p] = res
    if all(seeds.values()) and seeds:
        both = all(sum(r) >= 2 * len(r) / 3 for r in seeds.values())
        print(f"   rule 4: {', '.join(f'{p} {sum(r)}/{len(r)}' for p, r in seeds.items())} -> "
              f"{'robot-speed features help, in both trainings' if both else 'not shown'}")

    print("\n5) fleet mix: 1/4 and 3/4 slow robots, mixed errors, speed-aware")
    r5a, r5b = [], []
    for c, n in conds[1:]:
        for mix in ("q1", "q3"):
            vm, vr = f"C_{c}_r{n}_mixed_{mix}_m", f"C_{c}_r{n}_mixed_{mix}_r"
            for p in ("team", "H"):
                g = gain(pairs(vm, p, vr, p))
                if g:
                    r5a.append(passes(g))
                    print(f"   {c}{n:<2d} {mix} reads {p:4s}: {fg(g)}  {'pass' if passes(g) else ''}")
            ok, wa, wb, g, won, lost = accurate(vr, "learned_info_mu20", vr, "H")
            if wa is not None:
                r5b.append(ok)
                print(f"   {c}{n:<2d} {mix} learned vs H: wrong {wa:5.2f} -> {wb:5.2f}, processed {fg(g)}  {'yes' if ok else ''}")
    if r5a:
        print(f"   rule 5: reads {sum(r5a)}/{len(r5a)}, learned {sum(r5b)}/{len(r5b)} -> "
              f"{'conclusions hold at 1/4 and 3/4 slow' if all(r5a) and sum(r5b) >= 3 else 'not shown'}")

    print("\nrobot use by type (busy share), ra, team")
    for c, n in conds:
        v = f"M_{c}_r{n}_mixed_ra"
        fl = V.get(v, {}).get("fleet") or []
        if not fl:
            continue
        by = {}
        for d in days:
            r = R.get((v, "team", d))
            if r and r.get("robot_busy"):
                for rid, x in r["robot_busy"].items():
                    by.setdefault(fl[int(rid) % len(fl)]["type"], []).append(x)
        if by:
            print(f"   {c}{n}: " + ", ".join(f"{t} {statistics.mean(x):.2f}" for t, x in sorted(by.items())))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    a = ap.parse_args()
    report(json.load(gzip.open(a.file, "rt", encoding="utf-8")))


if __name__ == "__main__":
    main()
