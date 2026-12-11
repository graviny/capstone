"""Tables of a probe v6 result file (batched wave release), with the rules of docs/probe6_design.md.

    python tools/probe6_report.py results/probe6_study_<profile>_<time>.json.gz

Gains are over days (the samples): sum over days of the change / sum of the base, with a 95% day-bootstrap interval,
and the days won / lost. "pass" = gain > 0, interval low end > 0, at least 2/3 of the decided days won.
"""
import argparse
import gzip
import json
import statistics

import numpy as np

BOOT = 2000
CONDS = [("std_base", 8), ("lrg_rlx", 8), ("lrg_rlx", 12)]
ERRS = ("mixed", "hidden")
RELS = ("s", "b5", "b15")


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
    ev = b["design"].get("eval_days") or []
    print(f"probe v6: {len(rows)} episodes ok, {len(bad)} failed, {len(days)} days")

    def val(v, p, d, key):
        r = R.get((v, p, d))
        if not r:
            return None
        return r["processed"] if key == "processed" else (r.get("record_quality") or {}).get("settled_mismatch_mean")

    def pairs(va, pa, vb, pb, key="processed", only=None):
        out = []
        for d in only or days:
            x, y = val(va, pa, d, key), val(vb, pb, d, key)
            if x is not None and y is not None:
                out.append((x, y))
        return out

    def mean_of(v, p, key, only=None):
        xs = [val(v, p, d, key) for d in only or days if val(v, p, d, key) is not None]
        return statistics.mean(xs) if xs else None

    def multi_idle(v, p):
        tot = {}
        for d in days:
            r = R.get((v, p, d))
            for k, n in ((r or {}).get("k_assign_hist") or {}).items():
                tot[int(k)] = tot.get(int(k), 0) + n
        s = sum(tot.values())
        return (1 - tot.get(1, 0) / s) if s else None

    print("\n1) the regime: assignments made with >= 2 idle robots, robot busy share, processed (team)")
    for c, n in CONDS:
        for e in ERRS:
            parts = []
            for rel in RELS:
                v = f"W_{c}_r{n}_{e}_{rel}_r"
                mi = multi_idle(v, "team")
                bs = [R[(v, "team", d)]["busy_share"] for d in days if (v, "team", d) in R]
                pr = mean_of(v, "team", "processed")
                if mi is not None:
                    parts.append(f"{rel} {mi:4.0%} busy {statistics.mean(bs):.2f} proc {pr:5.0f}")
            print(f"   {c}{n:<2d} {e:6s}: " + " | ".join(parts))

    print("\n2) pairing: the same learned score, optimal matching vs best-first (hlearned vs learned), processed")
    r2 = {}
    for rel in RELS:
        r2[rel] = []
        for c, n in CONDS:
            for e in ERRS:
                v = f"W_{c}_r{n}_{e}_{rel}_r"
                g = gain(pairs(v, "learned_info_mu20", v, "hlearned_info_mu20"))
                gh = gain(pairs(v, "team", v, "H"))
                if not g:
                    continue
                r2[rel].append(passes(g))
                print(f"   {rel:3s} {c}{n:<2d} {e:6s}: matching {fg(g):>31s} {'pass' if passes(g) else '    '}"
                      f"   (H vs team {fg(gh)})")
    k = r2.get("b15", [])
    if k:
        print(f"   rule 2: 15-min release {sum(k)}/{len(k)} -> "
              f"{'pairing matters under wave release' if sum(k) >= 4 else 'not shown'}"
              f"; streaming {sum(r2['s'])}/{len(r2['s'])}")

    print("\n3) learned dispatch (optimal matching) vs H under 15-min release")
    r3 = []
    for c, n in CONDS:
        for e in ERRS:
            v = f"W_{c}_r{n}_{e}_b15_r"
            g = gain(pairs(v, "H", v, "hlearned_info_mu20"))
            gt = gain(pairs(v, "team", v, "hlearned_info_mu20"))
            wh, wl = mean_of(v, "H", "wrong"), mean_of(v, "hlearned_info_mu20", "wrong")
            if not g or wh is None or wl is None:
                continue
            ok = passes(g) or (g[0] >= -0.5 and wl <= 0.8 * wh)
            r3.append(ok)
            print(f"   {c}{n:<2d} {e:6s}: vs H {fg(g)}, vs team {fg(gt)}, wrong H {wh:5.2f} -> {wl:5.2f}  "
                  f"{'yes' if ok else ''}")
    if r3:
        print(f"   rule 3: {sum(r3)}/{len(r3)} -> "
              f"{'learned dispatch beats the baselines under wave release' if sum(r3) >= 4 else 'not shown'}")

    print("\n4) passive reads under 15-min release (reads counted only -> reported), mixed errors")
    r4 = []
    for c, n in CONDS:
        for p in ("team", "H", "learned_info_mu20", "hlearned_info_mu20"):
            vm, vr = f"R_{c}_r{n}_mixed_b15_m", f"W_{c}_r{n}_mixed_b15_r"
            g = gain(pairs(vm, p, vr, p))
            if not g:
                continue
            if p in ("team", "H"):
                r4.append(passes(g))
            print(f"   {c}{n:<2d} {p:18s}: {fg(g)}  wrong {mean_of(vm, p, 'wrong') or 0:5.2f} -> "
                  f"{mean_of(vr, p, 'wrong') or 0:5.2f}  {'pass' if passes(g) else ''}")
    if r4:
        print(f"   rule 4: {sum(r4)}/{len(r4)} -> {'main effect holds under wave release' if all(r4) else 'not shown'}")

    print(f"\n5) score retrained under 15-min release vs the probe v4 score, {len(ev)} evaluation days")
    info = (b.get("extras") or {}).get("training_info.json") or {}
    if "probe6_b15_mu20" in info:
        t = info["probe6_b15_mu20"]
        print(f"   probe6_b15_mu20: lam {t['lam']:.2f}, dist {t['weights'].get('dist', 0):+.2f}, "
              f"busy {t['weights'].get('busy', 0):+.2f}, {t.get('minutes')} min")
    r5 = []
    for rel in ("b15", "s"):
        for c, n in CONDS:
            for e in ERRS:
                ve, vw = f"E_{c}_r{n}_{e}_{rel}_r", f"W_{c}_r{n}_{e}_{rel}_r"
                g = gain(pairs(vw, "hlearned_info_mu20", ve, "hlearned_info_b15", only=ev))
                wa, wb = mean_of(vw, "hlearned_info_mu20", "wrong", ev), mean_of(ve, "hlearned_info_b15", "wrong", ev)
                gg = gain(pairs(vw, "learned_info_mu20", ve, "learned_info_b15", only=ev))
                if not g or wa is None or wb is None:
                    continue
                ok = g[0] >= 0 and wb <= wa
                if rel == "b15":
                    r5.append(ok)
                print(f"   {rel:3s} {c}{n:<2d} {e:6s}: matching {fg(g)}, wrong {wa:5.2f} -> {wb:5.2f} "
                      f"{'yes' if ok else '   '}  (best-first {fg(gg)})")
    if r5:
        print(f"   rule 5: {sum(r5)}/{len(r5)} -> "
              f"{'retraining for wave release helps' if sum(r5) >= 2 * len(r5) / 3 else 'not shown'}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    a = ap.parse_args()
    report(json.load(gzip.open(a.file, "rt", encoding="utf-8")))


if __name__ == "__main__":
    main()
