"""Tables of a probe v3 result file (tools/bound_study.py with experiments/probe3_study.json).

    python tools/probe3_report.py results/probe3_study_<profile>_<time>.json.gz

M1  gain of reporting passive reads (processed, reads reported vs only counted) by condition and error type,
    with the 95% day-bootstrap interval and days won/lost
M2  the same gain against fleet density (robots per 100 rack slots), relaxed conditions
M3  record accuracy in the main condition: how long wrong records stay wrong, mean number of wrong slots
R   one-sided camera + 20% failed reads: share of the full gain kept
F   pairing frontier: processed and wrong slots against H, for pairing that values what the empty leg reads
X   the decision rules of docs/probe3_design.md, computed
"""
import gzip
import json
import statistics
import sys
from collections import defaultdict

import numpy as np

BOOT = 2000


def load(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


class Rows:
    def __init__(self, b):
        self.by = defaultdict(dict)
        for r in b["rows"]:
            self.by[(r["variant"], r["date"])][r["policy"]] = r
        self.days = sorted({d for _, d in self.by})

    def get(self, v, p):
        return [self.by[(v, d)][p] for d in self.days if p in self.by.get((v, d), {})]

    def pairs(self, va, vb, p, key=lambda r: r["processed"]):
        out = []
        for d in self.days:
            a, c = self.by.get((va, d), {}).get(p), self.by.get((vb, d), {}).get(p)
            if a and c:
                out.append((key(a), key(c)))
        return out


def gain(pr, seed=0):
    """(% on sums, ci low, ci high, won, lost, n) for b vs a over days."""
    if not pr:
        return None
    a, c = np.array([x for x, _ in pr], float), np.array([y for _, y in pr], float)
    g = (c.sum() / a.sum() - 1) * 100 if a.sum() else float("nan")
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(a), size=(BOOT, len(a)))
    sa, sc = a[idx].sum(axis=1), c[idx].sum(axis=1)
    bs = np.where(sa > 0, (sc / np.where(sa > 0, sa, 1) - 1) * 100, np.nan)
    lo, hi = np.nanpercentile(bs, [2.5, 97.5])
    return g, lo, hi, int((c > a).sum()), int((c < a).sum()), len(a)


def fg(x):
    return "-" if x is None else f"{x[0]:+5.1f}% [{x[1]:+4.1f},{x[2]:+4.1f}] {x[3]:2d}/{x[4]:<2d}"


def mism(r):
    return (r.get("record_quality") or {}).get("settled_mismatch_mean")


def fixd(r):
    return (r.get("record_fix") or {}).get("fix_delay_mean_s")


def mean_of(rs, f):
    xs = [f(r) for r in rs if f(r) is not None]
    return statistics.mean(xs) if xs else None


def report(b):
    rows, design = Rows(b), b["design"]
    V = {v["name"]: v for v in design["variants"]}
    have = {v for v, _ in rows.by}
    print(f"probe v3 '{design['name']}', profile {b['profile_name']}: {b['episodes_ok']}/{b['episodes_planned']} episodes ok, "
          f"{len(b['failures'])} failed, {len(b['missing_inputs'])} inputs missing, {b['wall_s'] / 60:.0f} min, "
          f"{len(rows.days)} days")
    pairs = sorted({V[v]["pair"] for v in V if V[v].get("group") == "M" and v in have})
    G = {}
    for base in pairs:
        for p in ("team", "H"):
            G[(base, p)] = gain(rows.pairs(base + "_m", base + "_r", p))

    print("\nM1) processed gain from reporting passive reads: % on day sums [95% day-bootstrap], days won/lost")
    print(f"{'condition':18s} {'density':>7s} {'error':7s} {'team':>32s} {'H':>32s}")
    for base in pairs:
        v = V[base + "_m"]
        print(f"{v['cond'] + '_r' + str(v['robots']):18s} {v['density']:7.1f} {v['err']:7s} "
              f"{fg(G[(base, 'team')]):>32s} {fg(G[(base, 'H')]):>32s}")

    print("\nM2) gain by fleet density, relaxed conditions (H; [team])")
    rel = sorted({(V[b + '_m']['density'], V[b + '_m']['cond'], V[b + '_m']['robots']) for b in pairs
                  if V[b + "_m"]["cond"] != "std_base"})
    print(f"{'density':>7s} {'condition':14s} " + " ".join(f"{e:>16s}" for e in ("mixed", "hidden", "ghost")))
    for dens, cond, n in rel:
        cells = []
        for e in ("mixed", "hidden", "ghost"):
            base = f"M_{cond}_r{n}_{e}"
            h, t = G.get((base, "H")), G.get((base, "team"))
            cells.append(f"{h[0]:+5.1f}% [{t[0]:+5.1f}%]" if h and t else "-")
        print(f"{dens:7.1f} {cond + '_r' + str(n):14s} " + " ".join(f"{c:>16s}" for c in cells))

    print("\nM3) record accuracy, standard layout, current constraints (H; reads counted -> reported)")
    for base in [b for b in pairs if b.startswith("M_std_base")]:
        a, c = rows.get(base + "_m", "H"), rows.get(base + "_r", "H")
        print(f"   {base:24s} fix delay {mean_of(a, fixd) or 0:6.0f} -> {mean_of(c, fixd) or 0:5.0f} s, "
              f"wrong slots {mean_of(a, mism) or 0:5.2f} -> {mean_of(c, mism) or 0:5.2f}, "
              f"SHORT_PICK {sum(r['events'].get('SHORT_PICK', 0) for r in a)} -> {sum(r['events'].get('SHORT_PICK', 0) for r in c)}, "
              f"DEST_OCC {sum(r['events'].get('DESTINATION_OCCUPIED', 0) for r in a)} -> "
              f"{sum(r['events'].get('DESTINATION_OCCUPIED', 0) for r in c)}")

    print("\nR) one-sided camera + 20% failed reads: gain kept (processed)")
    R = {}
    for v in [v for v in V if V[v].get("group") == "R" and v in have]:
        base = V[v]["pair"]
        for p in ("team", "H"):
            full, this = G.get((base, p)), gain(rows.pairs(base + "_m", v, p))
            if not full or not this:
                continue
            kept = this[0] / full[0] if full[0] >= 1.0 else None
            R[(v, p)] = (kept, full[0])
            print(f"   {v:22s} {p:5s} full {full[0]:+5.1f}%  this {fg(this)}  kept "
                  f"{'n/a (full gain < 1%)' if kept is None else f'{kept:.2f}'}")

    print("\nF) pairing frontier (reads reported): vs H, processed % [95%], wrong slots %, days with fewer wrong slots")
    F = {}
    for v in [v for v in V if V[v].get("group") == "F" and v in have]:
        hm = mean_of(rows.get(v, "H"), mism)
        for p in V[v]["policies"]:
            if p == "H" or not rows.get(v, p):
                continue
            g = gain([(a, c) for a, c in rows_pairs_policy(rows, v, "H", p)])
            mm = mean_of(rows.get(v, p), mism)
            dm = [(c, a) for a, c in rows_pairs_policy(rows, v, "H", p, mism) if a is not None and c is not None]
            fewer = sum(1 for c, a in dm if c < a)
            F[(v, p)] = (g, (mm / hm - 1) * 100 if hm else None, fewer, len(dm))
            print(f"   {v:24s} {p:9s} {fg(g):>32s}  wrong slots {(mm / hm - 1) * 100 if hm else 0:+6.1f}%  fewer {fewer:2d}/{len(dm)}")

    rules(V, G, R, F, pairs)


def rows_pairs_policy(rows, v, pa, pb, key=lambda r: r["processed"]):
    out = []
    for d in rows.days:
        ps = rows.by.get((v, d), {})
        if pa in ps and pb in ps:
            out.append((key(ps[pa]), key(ps[pb])))
    return out


def rules(V, G, R, F, pairs):
    print("\nX) decision rules fixed before the run (docs/probe3_design.md)")
    main = [b for b in pairs if b.startswith("M_std_base") and b.endswith("_mixed")]
    ok = []
    for b in main:
        for p in ("team", "H"):
            g = G.get((b, p))
            if g:
                decided = g[3] + g[4]
                ok.append(g[0] > 0 and g[1] > 0 and decided and g[3] >= 2 * decided / 3)
                print(f"   1  {b} {p}: {fg(g)}")
    print(f"      -> main effect (current errors, current constraints) {'HOLDS' if ok and all(ok) else 'does not hold'}")
    for p in ("team", "H"):
        for e in ("mixed", "hidden", "ghost"):
            lo, hi = G.get((f"M_lrg_rlx_r4_{e}", p)), G.get((f"M_std_rlx_r8_{e}", p))
            a, c = G.get((f"M_std_rlx_r4_{e}", p)), G.get((f"M_lrg_rlx_r12_{e}", p))
            if not all((lo, hi, a, c)):
                continue
            spread = lo[0] - hi[0]
            dens = spread > 0 and abs(a[0] - c[0]) < spread / 2
            print(f"   2  {p:4s} {e:6s}: lowest density {lo[0]:+.1f}% vs highest {hi[0]:+.1f}%; equal density std "
                  f"{a[0]:+.1f}% vs large {c[0]:+.1f}% -> {'density drives it' if dens else 'not shown'}")
    usable = [x for x in R.values() if x[0] is not None]
    if usable:
        rb = all(k >= 0.5 for k, _ in usable)
        print(f"   3  kept shares {', '.join(f'{k:.2f}' for k, _ in usable)} -> {'robust' if rb else 'not robust'}"
              f" ({len(R) - len(usable)} cases with full gain < 1% not judged)")
    for v in sorted({k[0] for k in F}):
        best = None
        for (vv, p), (g, dm, fewer, n) in F.items():
            if vv != v or not p.startswith("info_") or g is None or dm is None:
                continue
            go = dm <= -30 and g[0] >= -0.5 and fewer >= 2 * n / 3
            key = (go, -dm)
            if best is None or key > best[0]:
                best = (key, p, g, dm, fewer, n, go)
        if best:
            _, p, g, dm, fewer, n, go = best
            print(f"   4  {v}: best {p}: processed {g[0]:+.1f}%, wrong slots {dm:+.1f}% ({fewer}/{n} days fewer) -> "
                  f"{'GO (record accuracy)' if go else 'frontier only'}")


if __name__ == "__main__":
    report(load(sys.argv[1]))
