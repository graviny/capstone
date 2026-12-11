"""Learn the pairing score with passive reads on: heuristic weights + the info weight, by CEM, with a cost that
counts record accuracy as well as throughput.

    python tools/cem_info.py [--design experiments/probe4_study.json] [--mu 20] [--workers N]

Score (lib/sched_info.py, greedy): sum w_f * feature_f (lib/sched_learned.FEATURES) + lam * info / 10, where info is
what the empty leg's camera reads (stale slots). Parameters: the 11 weights and lam (lam kept >= 0).
Episode cost: -processed + mu * settled_mismatch_mean (mean number of wrong rack records while the episode runs).
mu = 0 is throughput only; mu > 0 also pays for wrong records.

Episodes run through tools/bound_study.run with the design's training variants (passive reads reported, the same
verify deadline as every other run) on the design's training days only. The run settings come from the design's
"training" block. Each run writes <out>.tmp after every iteration (a stopped run resumes from it) and <out> at the
end; the training history also goes to results/training_info.json, which the study's result file includes.
"""
import argparse
import json
import os
import random
import sys
import tempfile
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "lib"))
import bound_study as bs  # noqa: E402
import sched_learned  # noqa: E402

FEAT = list(sched_learned.FEATURES)      # + FLEET_FEATURES when the training block sets "fleet_features"
KEYS = FEAT + ["lam"]


def vec_to_model(v):
    return {"weights": {f: float(x) for f, x in zip(FEAT, v[:-1])}, "lam": float(max(0.0, v[-1]))}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--design", type=Path, default=ROOT / "experiments/probe4_study.json")
    ap.add_argument("--mu", type=float, nargs="*", help="only the runs with these mu")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    a = ap.parse_args()
    design = json.loads(a.design.read_text(encoding="utf-8"))
    tr = design["training"]
    if tr.get("fleet_features"):          # mixed fleets: also learn the weights of how slow the robot is
        FEAT.extend(sched_learned.FLEET_FEATURES)
        KEYS[:] = FEAT + ["lam"]
    V = {v["name"]: v for v in design["variants"]}
    scen = []
    for vn in tr["variants"]:
        sset = design["scenario_sets"][V[vn]["set"]]
        for day in tr["days"]:
            rel = f"{sset['folder']}/train/{day}_s{design['scenario_seeds']['train']}_l{sset['level']:g}.json"
            if not (ROOT / rel).exists():
                raise SystemExit(f"{rel} missing: run tools/bound_inputs.py --design {a.design} first")
            scen.append((vn, rel))
    summary_path = ROOT / "results" / "training_info.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.exists() else {}
    for run in tr["runs"]:
        if a.mu is not None and run["mu"] not in a.mu:
            continue
        # a run may set its own start point, rng and sigma (e.g. the same training with another seed)
        st0 = run.get("start", tr["start"])
        start = np.array([float(st0["weights"].get(f, 0.0)) for f in FEAT] + [st0["lam"]])
        rng0, sigma = run.get("rng", tr["rng"]), run.get("sigma", tr["sigma"])
        out, tmp = ROOT / run["out"], ROOT / (run["out"] + ".tmp")
        name = Path(run["out"]).stem
        if out.exists():
            print(f"{name}: done already", flush=True)
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        mean, sd, hist, it0 = start.copy(), np.full(len(KEYS), sigma), [], 1
        if tmp.exists():
            st = json.loads(tmp.read_text(encoding="utf-8"))
            mean, sd, hist, it0 = np.array(st["mean"]), np.array(st["sd"]), st["history"], st["iter"] + 1
            print(f"{name}: resuming at iteration {it0}", flush=True)
        rng = np.random.default_rng(rng0 + 1000 * it0)
        pick = random.Random(rng0 * 7919 + it0)
        t0 = time.time()
        cand_dir = Path(tempfile.mkdtemp(prefix=f"cem_{name}_", dir=ROOT / "results"))
        with Pool(a.workers) as pool:
            for it in range(it0, tr["iters"] + 1):
                batch = [scen[pick.randrange(len(scen))] for _ in range(tr["batch"])]
                pop = [mean] + [mean + sd * rng.standard_normal(len(KEYS)) for _ in range(tr["pop"] - 1)]
                pop = [np.concatenate([p[:-1], [max(0.0, p[-1])]]) for p in pop]
                jobs = []
                for k, p in enumerate(pop):
                    f = cand_dir / f"it{it}_c{k}.json"
                    f.write_text(json.dumps(vec_to_model(p)), encoding="utf-8")
                    for vn, rel in batch:
                        jobs.append((vn, V[vn], tr.get("policy", "learned_info"), rel, 0, design.get("sample_s", 10.0), None, str(f), None))
                rows = pool.map(bs.run, jobs)
                nb = len(batch)
                costs, procs, mism = [], [], []
                for k in range(len(pop)):
                    rs = rows[k * nb:(k + 1) * nb]
                    c = []
                    for r in rs:
                        if "error" in r:
                            c.append(1e6)
                            continue
                        m = (r.get("record_quality") or {}).get("settled_mismatch_mean") or 0.0
                        c.append(-r["processed"] + run["mu"] * m)
                    costs.append(float(np.mean(c)))
                    procs.append(float(np.mean([r.get("processed", 0) for r in rs])))
                    mism.append(float(np.mean([(r.get("record_quality") or {}).get("settled_mismatch_mean") or 0 for r in rs])))
                order = np.argsort(costs)
                elite = np.array([pop[k] for k in order[:tr["elite"]]])
                mean, sd = elite.mean(axis=0), np.maximum(elite.std(axis=0), 0.05)
                hist.append({"iter": it, "best": costs[order[0]], "current_mean": costs[0],
                             "current_processed": procs[0], "current_mismatch": mism[0],
                             "mean": [round(float(x), 4) for x in mean], "sd": [round(float(x), 4) for x in sd]})
                tmp.write_text(json.dumps({"mean": mean.tolist(), "sd": sd.tolist(), "history": hist, "iter": it,
                                           "mu": run["mu"]}, indent=1), encoding="utf-8")
                print(f"{name} iter {it}/{tr['iters']}: cost best {costs[order[0]]:.1f}, current {costs[0]:.1f} "
                      f"(processed {procs[0]:.1f}, wrong slots {mism[0]:.2f}), lam {mean[-1]:.2f} | "
                      f"{(time.time() - t0) / 60:.0f} min", flush=True)
        model = {**vec_to_model(mean), "mu": run["mu"], "keys": KEYS, "history": hist,
                 "train_days": tr["days"], "train_variants": tr["variants"]}
        out.write_text(json.dumps(model, indent=2), encoding="utf-8")
        tmp.unlink(missing_ok=True)
        for f in cand_dir.glob("*.json"):
            f.unlink()
        cand_dir.rmdir()
        summary[name] = {"mu": run["mu"], "out": run["out"], "lam": model["lam"], "weights": model["weights"],
                         "rng": rng0, "history": hist, "minutes": round((time.time() - t0) / 60, 1)}
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(f"{name}: finished, lam {model['lam']:.2f}", flush=True)


if __name__ == "__main__":
    main()
