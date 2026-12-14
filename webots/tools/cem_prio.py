"""Learn the putaway priority weights of lib/sched_prio.py (with batch picking and cross-docking) by CEM.

    python tools/cem_prio.py --design experiments/probe11_study.json [--workers N]

Parameters (metres off a PUTAWAY's pairing cost): w_put (always), w_demand (when PICKs of its item wait), w_buf
(times the share of inbound buffer slots in use). Episode cost: -units processed. Episodes run through
tools/bound_study.run with policy design["training"]["policy"] (bx_learned) on the design's training variants and days.
Settings come from the design's "training" block. A stopped run resumes from <out>.tmp; the result goes to <out>
and to results/training_info.json (which the study's result file includes).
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

KEYS = ["w_put", "w_demand", "w_buf"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--design", type=Path, default=ROOT / "experiments/probe11_study.json")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    a = ap.parse_args()
    design = json.loads(a.design.read_text(encoding="utf-8"))
    tr = design["training"]
    V = {v["name"]: v for v in design["variants"]}
    split = json.loads((ROOT / design["split"]).read_text(encoding="utf-8"))
    days = [d for d in tr["days"] if d in split["train"]]
    scen = []
    for vn in tr["variants"]:
        sset = design["scenario_sets"][V[vn]["set"]]
        for day in days:
            rel = f"{sset['folder']}/train/{day}_s{design['scenario_seeds']['train']}_l{sset['level']:g}.json"
            if not (ROOT / rel).exists():
                raise SystemExit(f"{rel} missing: run tools/bound_inputs.py --design {a.design} first")
            scen.append((vn, rel))
    out, tmp = ROOT / tr["out"], ROOT / (tr["out"] + ".tmp")
    name = out.stem
    if out.exists():
        print(f"{name}: done already", flush=True)
        return
    out.parent.mkdir(parents=True, exist_ok=True)
    lo, hi = tr.get("bounds", [-20.0, 60.0])
    mean = np.array([float(tr["start"][k]) for k in KEYS])
    sd = np.array([float(x) for x in tr["sigma"]])
    hist, it0 = [], 1
    if tmp.exists():
        st = json.loads(tmp.read_text(encoding="utf-8"))
        mean, sd, hist, it0 = np.array(st["mean"]), np.array(st["sd"]), st["history"], st["iter"] + 1
        print(f"{name}: resuming at iteration {it0}", flush=True)
    t0 = time.time()
    cand_dir = Path(tempfile.mkdtemp(prefix=f"cem_{name}_", dir=ROOT / "results"))
    with Pool(a.workers) as pool:
        for it in range(it0, tr["iters"] + 1):
            rng = np.random.default_rng(tr["rng"] + 1000 * it)
            pick = random.Random(tr["rng"] * 7919 + it)
            batch = [scen[pick.randrange(len(scen))] for _ in range(tr["batch"])]
            pop = [mean] + [np.clip(mean + sd * rng.standard_normal(len(KEYS)), lo, hi) for _ in range(tr["pop"] - 1)]
            jobs = []
            for k, p in enumerate(pop):
                f = cand_dir / f"it{it}_c{k}.json"
                f.write_text(json.dumps(dict(zip(KEYS, map(float, p)))), encoding="utf-8")
                for vn, rel in batch:
                    jobs.append((vn, V[vn], tr["policy"], rel, 0, design.get("sample_s", 10.0), tr.get("duration_s"),
                                 str(f), None))
            rows = pool.map(bs.run, jobs)
            nb = len(batch)
            costs, procs = [], []
            for k in range(len(pop)):
                rs = rows[k * nb:(k + 1) * nb]
                c = [1e6 if "error" in r else -r["processed"] for r in rs]
                costs.append(float(np.mean(c)))
                procs.append(float(np.mean([r.get("processed", 0) for r in rs])))
            order = np.argsort(costs)
            elite = np.array([pop[k] for k in order[:tr["elite"]]])
            mean, sd = elite.mean(axis=0), np.maximum(elite.std(axis=0), 0.5)
            hist.append({"iter": it, "best": costs[order[0]], "current_mean": costs[0], "current_processed": procs[0],
                         "mean": [round(float(x), 3) for x in mean], "sd": [round(float(x), 3) for x in sd]})
            tmp.write_text(json.dumps({"mean": mean.tolist(), "sd": sd.tolist(), "history": hist, "iter": it}, indent=1),
                           encoding="utf-8")
            print(f"{name} iter {it}/{tr['iters']}: best {-costs[order[0]]:.1f} processed, current {procs[0]:.1f}; "
                  f"weights {dict(zip(KEYS, np.round(mean, 2)))} | {(time.time() - t0) / 60:.0f} min", flush=True)
    model = {**dict(zip(KEYS, map(float, mean))), "history": hist, "train_days": days, "train_variants": tr["variants"]}
    out.write_text(json.dumps(model, indent=2), encoding="utf-8")
    tmp.unlink(missing_ok=True)
    for f in cand_dir.glob("*.json"):
        f.unlink()
    cand_dir.rmdir()
    summary_path = ROOT / "results" / "training_info.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.exists() else {}
    summary[name] = {"out": tr["out"], "weights": dict(zip(KEYS, map(float, mean))), "history": hist,
                     "minutes": round((time.time() - t0) / 60, 1)}
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"{name}: finished, weights {dict(zip(KEYS, np.round(mean, 2)))}", flush=True)


if __name__ == "__main__":
    main()
