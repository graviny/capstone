"""Tables of a probe v4 result file (tools/bound_study.py with experiments/probe4_study.json).

    python tools/probe4_report.py results/probe4_study_<profile>_<time>.json.gz

X  passive reads against explicit verification (periodic sweep 60 s / 30 s, value-ranked checks 60 s) and
   passive reads + sweep: processed against event-only checks, wrong slots, VERIFY tasks done, fix delay
L  scores learned with passive reads (mu = 0: throughput only, mu = 20: also wrong records), on the 16 days
   they were not trained on, against H, team, heur and the hand-set info weight
R  the decision rules of docs/probe4_design.md, computed
The holdout result file (holdout_study) is read with tools/probe3_report.py.
"""
import gzip
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from probe3_report import Rows, fg, fixd, gain, mean_of, mism  # noqa: E402

CHECKS = ["event", "passive", "sweep60", "sweep30", "value60", "pas_sweep60"]
EXPLICIT = ["sweep60", "sweep30", "value60"]


def load(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def verify_done(rs):
    xs = [r.get("tasks_done", {}).get("VERIFY", 0) for r in rs if "tasks_done" in r]
    return statistics.mean(xs) if xs else None


def report(b):
    rows, design = Rows(b), b["design"]
    V = {v["name"]: v for v in design["variants"]}
    have = {v for v, _ in rows.by}
    print(f"probe v4 '{design['name']}', profile {b['profile_name']}: {b['episodes_ok']}/{b['episodes_planned']} episodes ok, "
          f"{len(b['failures'])} failed, {len(b['missing_inputs'])} inputs missing, {b['wall_s'] / 60:.0f} min, "
          f"{len(rows.days)} days")
    bases = sorted({V[v]["base"] for v in V if V[v].get("group") == "X" and v in have})
    X = {}
    print("\nX) verification: processed vs event-only checks [95% day-bootstrap] days won/lost; wrong slots; "
          "VERIFY tasks done per episode; fix delay s")
    for base in bases:
        for p in ("team", "H"):
            print(f"   {base} {p}")
            ev = base + "_event"
            for c in CHECKS:
                v = f"{base}_{c}"
                if v not in have:
                    continue
                rs = rows.get(v, p)
                g = gain(rows.pairs(ev, v, p)) if c != "event" else None
                X[(base, p, c)] = (g, mean_of(rs, mism), verify_done(rs), mean_of(rs, fixd))
                print(f"      {c:12s} {fg(g) if g else '':>32s}  wrong {mean_of(rs, mism) or 0:5.2f}  "
                      f"verify {verify_done(rs) or 0:5.1f}  fix {mean_of(rs, fixd) or 0:5.0f}")
            best = max((c for c in EXPLICIT if (base, p, c) in X and X[(base, p, c)][0]),
                       key=lambda c: X[(base, p, c)][0][0], default=None)
            if best and f"{base}_passive" in have:
                g = gain(rows.pairs(f"{base}_{best}", f"{base}_passive", p))
                X[(base, p, "vs_best")] = (g, best)
                print(f"      passive vs best explicit ({best}): {fg(g)}")

    print("\nL) learned scores with passive reads, on the days they were not trained on (vs H)")
    L = {}
    for v in [v for v in V if V[v].get("group") == "L" and v in have]:
        hm = mean_of(rows.get(v, "H"), mism)
        for p in V[v]["policies"]:
            if p == "H" or not rows.get(v, p):
                continue
            g = gain([(a["processed"], c["processed"]) for a, c in _pp(rows, v, "H", p)])
            mm = mean_of(rows.get(v, p), mism)
            fewer = sum(1 for a, c in _pp(rows, v, "H", p) if (mism(c) or 0) < (mism(a) or 0))
            n = len(_pp(rows, v, "H", p))
            L[(v, p)] = (g, (mm / hm - 1) * 100 if hm else None, fewer, n)
            print(f"   {v:22s} {p:18s} {fg(g):>32s}  wrong slots {(mm / hm - 1) * 100 if hm else 0:+6.1f}%  fewer {fewer:2d}/{n}")
    tr = b.get("extras", {}).get("training_info.json") or {}
    for name, t in tr.items():
        h = t.get("history") or []
        print(f"   {name}: lam {t.get('lam', 0):.2f}, weights " + ", ".join(f"{k} {w:+.2f}" for k, w in t.get("weights", {}).items())
              + f" | per iteration (processed, wrong slots): "
              + " ".join(f"({x['current_processed']:.0f},{x['current_mismatch']:.2f})" for x in h))
    rules(X, L, bases)


def _pp(rows, v, pa, pb):
    out = []
    for d in rows.days:
        ps = rows.by.get((v, d), {})
        if pa in ps and pb in ps:
            out.append((ps[pa], ps[pb]))
    return out


def rules(X, L, bases):
    print("\nR) decision rules fixed before the run (docs/probe4_design.md)")
    main = [b for b in bases if b.startswith("X_std_base") and b.endswith("_mixed")]
    oks = []
    for b in main:
        for p in ("team", "H"):
            vs = X.get((b, p, "vs_best"))
            if not vs:
                continue
            g, best = vs
            wrong_p = X.get((b, p, "passive"), (None, None))[1]
            wrong_b = X.get((b, p, best), (None, None))[1]
            decided = g[3] + g[4]
            ok = g[0] >= 0 and decided and g[3] >= 2 * decided / 3 and wrong_p is not None and wrong_b is not None \
                and wrong_p <= wrong_b
            oks.append(ok)
            print(f"   1  {b} {p}: passive vs {best}: {fg(g)}, wrong slots {wrong_p:.2f} vs {wrong_b:.2f} -> {'yes' if ok else 'no'}")
    print(f"      -> passive reads {'beat' if oks and all(oks) else 'do not beat'} the best explicit verification "
          f"(current errors, current constraints)")
    for v in sorted({k[0] for k in L}):
        m20, m0 = L.get((v, "learned_info_mu20")), L.get((v, "learned_info_mu0"))
        if m20 and m20[0]:
            ok = m20[1] is not None and m20[1] <= -20 and m20[0][0] >= -0.5 and m20[2] >= 2 * m20[3] / 3
            print(f"   2  {v}: learned mu=20 processed {m20[0][0]:+.1f}%, wrong slots {m20[1]:+.1f}% ({m20[2]}/{m20[3]} days fewer)"
                  f" -> {'learning picks a more accurate point at no throughput cost' if ok else 'not shown'}")
        if m0 and m0[0]:
            print(f"   3  {v}: learned mu=0 processed {m0[0][0]:+.1f}% [{m0[0][1]:+.1f},{m0[0][2]:+.1f}] vs H, wrong slots {m0[1]:+.1f}%")


if __name__ == "__main__":
    report(load(sys.argv[1]))
