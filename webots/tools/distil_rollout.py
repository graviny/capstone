"""Fit the distilled dispatch score (lib/sched_distil.py) to what the lookahead (roll_b) found.

    python tools/distil_rollout.py [--design experiments/probe7_study.json]

Data: results/rollout_data/<variant>__roll_b__<day>.json.gz, written by tools/bound_study.py for every roll_b episode.
Each looked-ahead step has 2-3 options with their features (lib/sched_distil.DFEATURES) and lookahead values. Only the
design's "distil" days are used (the evaluation days are never read here).

Fit: within a step only differences matter, so the model is fitted on option minus base option:
    (v_i - v_0)  ~  w . (x_i - x_0) / scale + alt_bias    (ridge, alpha = design distil.ridge; scale = feature sd;
                                                           alt_bias: what leaving the base choice is worth on its own)
One model per condition (the variants in distil.variants) and one for all of them together. Written to
models/distil/<name>_<cond>.json and <name>_all.json; a summary (fit, how often the score picks the option the
lookahead valued highest, weights) to results/distil_info.json, which the study's result file includes.
"""
import argparse
import gzip
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import sched_distil  # noqa: E402

DATA = ROOT / "results" / "rollout_data"


def load(variant, days):
    steps, missing = [], []
    for d in days:
        p = DATA / f"{variant}__roll_b__{d}.json.gz"
        if not p.exists():
            missing.append(d)
            continue
        b = json.load(gzip.open(p, "rt", encoding="utf-8"))
        if b["features"] != list(sched_distil.DFEATURES):
            raise SystemExit(f"{p}: feature list differs from lib/sched_distil.DFEATURES")
        steps += [s for s in b["steps"] if len(s["v"]) >= 2]
    return steps, missing


def fit(steps, alpha):
    allx = np.array([x for s in steps for x in s["x"]], float)
    scale = allx.std(axis=0)
    scale[scale < 1e-6] = 1.0
    dx, dv = [], []
    for s in steps:
        x = np.array(s["x"], float) / scale
        v = np.array(s["v"], float)
        for i in range(1, len(v)):
            dx.append(x[i] - x[0])
            dv.append(v[i] - v[0])
    dx, dv = np.array(dx), np.array(dv)
    dx = np.hstack([dx, np.ones((len(dv), 1))])      # last column: any option other than the base one (alt_bias)
    sol = np.linalg.solve(dx.T @ dx + alpha * len(dv) * np.eye(dx.shape[1]), dx.T @ dv)
    pred = dx @ sol
    w, bias = sol[:-1], float(sol[-1])
    ss = ((dv - dv.mean()) ** 2).sum()
    r2 = 1 - ((dv - pred) ** 2).sum() / ss if ss > 0 else 0.0
    def argbest(vals):                 # as the schedulers choose: first strictly better than the base, ties keep it
        b = 0
        for i, x in enumerate(vals):
            if x > vals[b] + 1e-9:
                b = i
        return b

    # margin: an option must beat the base one by more than this to be taken; chosen on these days to get the most
    # lookahead value (the base choice, margin = inf, is among the candidates)
    adv = []
    for s in steps:
        sc = (np.array(s["x"], float) / scale) @ w
        adv.append([x + bias - sc[0] for x in sc[1:]])
    cands = [0.0, float("inf")] + sorted({float(q) for q in np.quantile([a for row in adv for a in row if a > 0] or [0.0],
                                                                       np.linspace(0, 0.95, 20))})

    def choose(row, m):
        b, bv = 0, m
        for i, a in enumerate(row, 1):
            if a > bv + 1e-9:
                b, bv = i, a
        return b

    def gained(m):
        return sum(s["v"][choose(row, m)] for s, row in zip(steps, adv))

    margin = max(cands, key=lambda m: (gained(m), -m if m != float("inf") else -1e9))
    agree = changed_best = switched = 0
    for s, row in zip(steps, adv):
        bv = argbest(list(s["v"]))
        bs = choose(row, margin)
        agree += bv == bs
        changed_best += bv != 0
        switched += bs != 0
    n = len(steps)
    value = {"base": sum(s["v"][0] for s in steps) / n, "best": sum(max(s["v"]) for s in steps) / n,
             "score": gained(margin) / n, "switched": switched / n}
    return w, bias, margin, value, scale, float(r2), agree / n, changed_best / n, n, len(dv)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--design", type=Path, default=ROOT / "experiments/probe7_study.json")
    a = ap.parse_args()
    design = json.loads(a.design.read_text(encoding="utf-8"))
    dc = design["distil"]
    out_dir = ROOT / dc["out_dir"]
    out_dir.mkdir(parents=True, exist_ok=True)
    info, pooled = {"days": dc["days"], "ridge": dc["ridge"], "models": {}}, []
    for cond, variant in dc["variants"].items():
        steps, missing = load(variant, dc["days"])
        if missing:
            print(f"{cond}: no lookahead data for {len(missing)} days ({missing[:3]} ...)", flush=True)
        if len(steps) < dc.get("min_steps", 50):
            raise SystemExit(f"{cond}: only {len(steps)} looked-ahead steps; run the 'look' stage first")
        pooled += steps
        groups = [(cond, steps)]
        for name, st in groups:
            w, bias, margin, value, scale, r2, agree, chg, n, m = fit(st, dc["ridge"])
            model = {"features": list(sched_distil.DFEATURES), "w": dict(zip(sched_distil.DFEATURES, map(float, w))),
                     "alt_bias": bias, "margin": margin if margin != float("inf") else None, "value": value,
                     "scale": dict(zip(sched_distil.DFEATURES, map(float, scale))), "cond": name, "steps": n, "pairs": m,
                     "r2": round(r2, 4), "agree": round(agree, 4), "lookahead_changes": round(chg, 4),
                     "days": dc["days"]}
            (out_dir / f"{dc['name']}_{name}.json").write_text(json.dumps(model, indent=1), encoding="utf-8")
            info["models"][name] = {k: model[k] for k in ("steps", "pairs", "r2", "agree", "lookahead_changes", "w",
                                                          "alt_bias", "margin", "value")}
            print(f"{name}: {n} steps, R2 {r2:.3f}, picks the lookahead's best in {agree:.0%} of steps "
                  f"(lookahead changed the decision in {chg:.0%}); margin {margin:.3f}, value per step base "
                  f"{value['base']:.3f} / score {value['score']:.3f} / lookahead best {value['best']:.3f}; w " +
                  ", ".join(f"{f} {x:+.3f}" for f, x in zip(sched_distil.DFEATURES, w)), flush=True)
    w, bias, margin, value, scale, r2, agree, chg, n, m = fit(pooled, dc["ridge"])
    model = {"features": list(sched_distil.DFEATURES), "w": dict(zip(sched_distil.DFEATURES, map(float, w))),
             "alt_bias": bias, "margin": margin if margin != float("inf") else None, "value": value,
             "scale": dict(zip(sched_distil.DFEATURES, map(float, scale))), "cond": "all", "steps": n, "pairs": m,
             "r2": round(r2, 4), "agree": round(agree, 4), "lookahead_changes": round(chg, 4), "days": dc["days"]}
    (out_dir / f"{dc['name']}_all.json").write_text(json.dumps(model, indent=1), encoding="utf-8")
    info["models"]["all"] = {k: model[k] for k in ("steps", "pairs", "r2", "agree", "lookahead_changes", "w", "alt_bias",
                                                   "margin", "value")}
    print(f"all: {n} steps, R2 {r2:.3f}, picks the lookahead's best in {agree:.0%}", flush=True)
    (ROOT / "results" / "distil_info.json").write_text(json.dumps(info, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
