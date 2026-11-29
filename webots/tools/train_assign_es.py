"""Episode-reward policy search with antithetic evolution-strategy gradients.

The policy is sched_learned's 11-feature assignment scorer. Gaussian perturbations
of its weights are evaluated on paired scenarios; a centered finite-difference
gradient and Adam update maximize episode return. No test data is read here.
"""
import argparse
import glob
import hashlib
import json
import random
import sys
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT / "tools"))
import sched_learned  # noqa: E402
from train_assign import COSTS, episode  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--train", nargs="+", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--cost", choices=("throughput", "backlog_auc"), default="throughput")
    ap.add_argument("--iters", type=int, default=4)
    ap.add_argument("--pop", type=int, default=8, help="even number of perturbed policies")
    ap.add_argument("--batch", type=int, default=4, help="episodes per candidate; 0 uses every training scenario")
    ap.add_argument("--robots", type=int, default=8)
    ap.add_argument("--sigma", type=float, default=0.5)
    ap.add_argument("--lr", type=float, default=0.1)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--rng", type=int, default=0)
    args = ap.parse_args()
    if args.pop < 2 or args.pop % 2 or min(args.iters, args.workers) < 1 or args.batch < 0:
        ap.error("pop must be positive and even; iters and workers positive; batch nonnegative")
    paths = sorted({p for pat in args.train for p in glob.glob(pat)})
    if not paths:
        ap.error("no training scenarios")
    if any("/validation/" in p or "/test/" in p for p in paths):
        ap.error("training input contains validation or test paths")
    rng = np.random.default_rng(args.rng)
    pick = random.Random(args.rng)
    features = sched_learned.FEATURES
    weights = np.array([sched_learned.HEURISTIC.get(f, 0.0) for f in features], dtype=float)
    mom = np.zeros_like(weights)
    second = np.zeros_like(weights)
    history = []
    args.out.parent.mkdir(parents=True, exist_ok=True)
    started = time.time()
    with Pool(args.workers) as pool:
        for it in range(1, args.iters + 1):
            batch = ([(p, 0) for p in paths] if args.batch == 0 else
                     [(pick.choice(paths), pick.randrange(1000)) for _ in range(args.batch)])
            noise = rng.standard_normal((args.pop // 2, len(weights)))
            candidates = [weights + sign * args.sigma * z for z in noise for sign in (1, -1)]
            jobs = [(p, s, args.robots, list(w)) for w in candidates for p, s in batch]
            metrics = pool.map(episode, jobs)
            size = len(batch)
            costs = np.array([np.mean([COSTS[args.cost](m) for m in metrics[k * size:(k + 1) * size]])
                              for k in range(args.pop)])
            # Use a per-iteration reward scale to keep the learning rate meaningful
            # across light and heavy days, while preserving the paired direction.
            diffs = costs[1::2] - costs[0::2]
            scale = max(float(np.std(costs)), 1.0)
            gradient = (diffs[:, None] * noise).mean(axis=0) / (args.sigma * scale)
            mom = 0.9 * mom + 0.1 * gradient
            second = 0.999 * second + 0.001 * gradient ** 2
            weights += args.lr * (mom / (1 - 0.9 ** it)) / (np.sqrt(second / (1 - 0.999 ** it)) + 1e-8)
            row = {"iteration": it, "batch": batch, "candidate_costs": costs.tolist(),
                   "mean_cost": float(costs.mean()), "best_cost": float(costs.min()),
                   "weights": weights.tolist(), "elapsed_s": round(time.time() - started, 1)}
            history.append(row)
            payload = {"algorithm": "antithetic_es_adam", "cost": args.cost, "robots": args.robots,
                       "features": list(features), "weights": dict(zip(features, map(float, weights))),
                       "train": paths, "train_sha256": {p: hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in paths},
                       "parameters": {k: getattr(args, k) for k in ("iters", "pop", "batch", "sigma", "lr", "workers", "rng")},
                       "history": history}
            args.out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            print(f"iteration {it}/{args.iters}: mean cost {costs.mean():.1f}, best {costs.min():.1f}, elapsed {row['elapsed_s']}s", flush=True)


if __name__ == "__main__":
    main()
