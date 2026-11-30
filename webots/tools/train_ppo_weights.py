"""PPO r2: the policy outputs the linear assignment WEIGHTS every 300 s (lib/sched_ppo_weights.py),
instead of choosing tasks (r0 / r1). Separate experiment; r0 / r1 and the CEM / ES runs are not touched.

  * Action: delta (11 weights) ~ Normal(mu(global state), std); weights = CEM weights + delta for the
    next 300 s. mu starts at 0, so iteration 0 IS the CEM policy (checked by the first eval).
  * A state-independent mu would just be ES on the weights; the point here is weights that change
    with time and load (12 decisions per 3600 s day).
  * Rollouts: G scenarios x N runs (default 4 x 4); same scenario and env seed inside a group,
    different action seeds (as r1).
  * Advantage: leave-one-out group baseline (as r1) on the UNDISCOUNTED return-to-go (gamma = 1),
    i.e. the units processed from the decision time to the end of the day = the 3600 s objective.
  * Clipped PPO surrogate, entropy 0.001, KL early stop; value head fitted only as a diagnostic.
Validation during training: greedy (delta = mu), env seed 0, all validation scenarios, every
--eval-every iterations. Selection (--select): top-3 checkpoints by that score plus the CEM base,
all validation scenarios x env seeds 0-4, pick = highest mean processed with zero mis counts.
Test scenarios are refused.

  python tools/train_ppo_weights.py --train "logs/marapr33_*/train/*.json" --val "logs/marapr33_*/validation/*.json" \\
      --out models/ppo_marapr33_r2 --workers 6 --iters 60
  python tools/train_ppo_weights.py --select models/ppo_marapr33_r2 --val "logs/marapr33_*/validation/*.json"
"""
import argparse
import glob
import json
import math
import random
import sys
import tempfile
import time
from datetime import datetime
from multiprocessing import Pool
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import train_ppo as base  # noqa: E402  (lib path, VERIFY_POLICY, reward weights, scenario cache)
from train_ppo import MIS_W, SHIP_W, summarize  # noqa: E402
from train_ppo_group import group_advantages  # noqa: E402

sys.path.insert(0, str(base.ROOT / "lib"))
import sched_ppo_weights as spw  # noqa: E402

LiteSim, WES, GridMap = base.LiteSim, base.WES, base.GridMap
PARAM_KEYS = ("w1", "b1", "w2", "b2", "log_std", "v_w1", "v_b1", "v_w2", "v_b2")


def rollout(job):
    """job = (path, env_seed, robots, mode, params, base_w, action_seed, period_s)."""
    path, env_seed, robots, mode, params, base_w, action_seed, period_s = job
    if path not in base._cfgs:
        base._cfgs[path] = json.loads(Path(path).read_text(encoding="utf-8"))
    b = base._cfgs[path]
    cfg = {**b, "seed": env_seed, "robots": b["robots"][:robots]}
    key = json.dumps([b["world"], b["racks"], b.get("obstacles")])
    if key not in base._layouts:
        base._layouts[key] = (GridMap(b), {})
    grid, fields = base._layouts[key]
    rec = [] if mode == "sample" else None
    sched = spw.Scheduler(cfg, params=params, base=base_w, mode=mode, seed=action_seed, record=rec, period_s=period_s)
    t0 = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        sim = LiteSim(cfg, WES(cfg, scheduler=sched, log_dir=tmp), grid=grid, fields=fields)
        s = sim.run()
    rm = s["research_metrics"]
    out = {"path": path, "seed": env_seed, "action_seed": action_seed, "kind": mode, "wall_s": round(time.time() - t0, 1),
           "processed": rm["units_processed"], "mis_processed": rm["mis_processed"],
           "mis_shipped": s["mis_shipped"], "released": s["units_released"], "n_dec": 0}
    if rec:
        ev_t, ev_r = [], []
        for ev in sim.flow_metrics.events:
            if ev["type"] == "TASK_COMPLETED":
                ev_t.append(ev["t"])
                ev_r.append(1.0 if ev.get("expected_item_id") == ev.get("item_id") else -MIS_W)
        if s["mis_shipped"]:
            ev_t.append(sim.t)
            ev_r.append(-SHIP_W * s["mis_shipped"])
        out.update(n_dec=len(rec), t=np.array([d["t"] for d in rec]), ev_t=np.array(ev_t, np.float64),
                   ev_r=np.array(ev_r, np.float64), g=np.stack([d["g"] for d in rec]),
                   a=np.stack([d["a"] for d in rec]), logp=np.array([d["logp"] for d in rec], np.float32),
                   v=np.array([d["v"] for d in rec], np.float32))
    return out


def build_torch(hidden, init):
    import torch
    import torch.nn as nn

    class Net(nn.Module):
        def __init__(self):
            super().__init__()
            self.mu = nn.Sequential(nn.Linear(spw.F_G, hidden), nn.Tanh(), nn.Linear(hidden, spw.N_W))
            self.log_std = nn.Parameter(torch.tensor(init["log_std"]))
            self.v = nn.Sequential(nn.Linear(spw.F_G, hidden), nn.Tanh(), nn.Linear(hidden, 1))

        def forward(self, G):
            return self.mu(G), self.log_std.expand(G.shape[0], -1), self.v(G).squeeze(-1)

    net = Net()
    m = {"mu.0.weight": init["w1"].T, "mu.0.bias": init["b1"], "mu.2.weight": init["w2"].T, "mu.2.bias": init["b2"],
         "log_std": init["log_std"], "v.0.weight": init["v_w1"].T, "v.0.bias": init["v_b1"],
         "v.2.weight": init["v_w2"].T, "v.2.bias": init["v_b2"]}
    net.load_state_dict({k: torch.tensor(np.ascontiguousarray(v)) for k, v in m.items()})
    return net


def to_numpy(net):
    sd = {k: v.detach().cpu().numpy().astype(np.float32) for k, v in net.state_dict().items()}
    return {"w1": sd["mu.0.weight"].T, "b1": sd["mu.0.bias"], "w2": sd["mu.2.weight"].T, "b2": sd["mu.2.bias"],
            "log_std": sd["log_std"], "v_w1": sd["v.0.weight"].T, "v_b1": sd["v.0.bias"],
            "v_w2": sd["v.2.weight"].T, "v_b2": sd["v.2.bias"]}


def expand(pats):
    return sorted({p for pat in pats for p in glob.glob(pat)})


def select(args):
    """Fixed rule (written before results): top-3 training-time evals (score = processed - 10000 * mis) +
    the CEM base, greedy on all validation scenarios x env seeds 0-4; pick the highest mean processed with
    zero mis counts (ties: earlier iteration). The CEM base is compared, never picked."""
    runs = [Path(r) for r in args.select.split(",")]       # first = where the selection is written
    run = runs[0]
    out = run / args.sel_name
    if out.with_suffix(".json").exists():
        raise SystemExit(f"{out}.json exists: selections are never overwritten")
    val = expand(args.val)
    if not val or any("/test/" in p for p in val):
        raise SystemExit("validation scenarios only")
    hists = {r: json.loads((r / "history.json").read_text()) for r in runs}
    base_w = np.array(hists[run]["base_weights"], np.float64)
    evals = [(r, e) for r in runs for e in hists[r]["evals"] if e["tag"] != "base"]
    top = sorted(evals, key=lambda x: (-(x[1]["processed"] - 10000 * x[1]["mis_processed"]), x[1]["iteration"]))[:3]
    cands = [(f"{r.name}/{e['tag']}", e["iteration"], dict(np.load(r / f"{e['tag']}.npz"))) for r, e in top]
    cands.append(("cem_base", -1, dict(np.load(run / "base.npz"))))
    ckpt = {f"{r.name}/{e['tag']}": r / f"{e['tag']}.npz" for r, e in top}
    seeds = [0, 1, 2, 3, 4]
    rows = {}
    with Pool(args.workers, maxtasksperchild=8) as pool:
        for tag, it, p in cands:
            res = pool.map(rollout, [(v, sd, args.robots, "greedy", p, base_w, 0, args.period) for v in val for sd in seeds])
            rows[tag] = {"iteration": it, "processed_mean_per_seed": sum(r["processed"] for r in res) / len(seeds),
                         "per_seed": [sum(r["processed"] for r in res if r["seed"] == sd) for sd in seeds],
                         "mis_processed": sum(r["mis_processed"] for r in res), "mis_shipped": sum(r["mis_shipped"] for r in res)}
            print(time.strftime("%H:%M:%S"), tag, rows[tag], flush=True)
    ok = [t for t, _, _ in cands[:-1] if rows[t]["mis_processed"] == 0 and rows[t]["mis_shipped"] == 0]
    pick = max(ok, key=lambda t: (rows[t]["processed_mean_per_seed"], -rows[t]["iteration"])) if ok else None
    rep = {"label": "예비 실험 (exploratory, lite_sim validation; not Webots, not test)", "rule": select.__doc__,
           "seeds": seeds, "val": val, "candidates": rows, "pick": pick}
    out.with_suffix(".json").write_text(json.dumps(rep, indent=1, ensure_ascii=False) + "\n")
    if pick:
        p = dict(np.load(ckpt[pick]))
        np.savez(run / f"{args.sel_name}_frozen.npz", **p)
        (run / f"{args.sel_name}_frozen.json").write_text(json.dumps(
            {"base": base_w.tolist(), "features": list(spw.FEATURES), "period_s": args.period,
             "params": {k: v.tolist() for k, v in p.items()}}) + "\n")
    print("pick", pick)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--train", nargs="+")
    ap.add_argument("--val", nargs="+", required=True)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--select", help="run dir(s), comma-separated: multi-seed selection instead of training")
    ap.add_argument("--base", default=str(spw.DEFAULT_BASE), help="weights the policy corrects (CEM)")
    ap.add_argument("--robots", type=int, default=8)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--iters", type=int, default=60)
    ap.add_argument("--groups", type=int, default=4)
    ap.add_argument("--runs", type=int, default=4)
    ap.add_argument("--period", type=float, default=300.0, help="simulated seconds between weight decisions")
    ap.add_argument("--epochs", type=int, default=10)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--clip", type=float, default=0.2)
    ap.add_argument("--ent", type=float, default=0.001)
    ap.add_argument("--vf", type=float, default=0.5)
    ap.add_argument("--target-kl", type=float, default=0.03)
    ap.add_argument("--std0", type=float, default=0.15, help="initial std of the weight correction")
    ap.add_argument("--hidden", type=int, default=32)
    ap.add_argument("--rscale", type=float, default=0.1)
    ap.add_argument("--eval-every", type=int, default=5)
    ap.add_argument("--rng", type=int, default=0)
    ap.add_argument("--stop-at", help="local ISO time: finish the current iteration, evaluate, stop")
    ap.add_argument("--sel-name", default="selection", help="selection output name inside the first --select dir")
    ap.add_argument("--init", help="checkpoint .npz to start from (e.g. an earlier r2 iteration)")
    ap.add_argument("--iter0", type=int, default=0, help="iteration number of --init (for numbering / entropy decay)")
    args = ap.parse_args()
    if args.select:
        return select(args)

    train, val = expand(args.train or []), expand(args.val)
    if not train or not val or args.out is None:
        ap.error("--train, --val and --out are needed")
    if any("/test/" in p for p in train + val) or any("/validation/" in p for p in train):
        ap.error("test paths are refused; validation paths may not be used for training")
    if args.out.exists() and any(args.out.iterdir()):
        ap.error(f"{args.out} is not empty: runs are never overwritten")
    stop_at = datetime.fromisoformat(args.stop_at).timestamp() if args.stop_at else None

    import torch
    torch.manual_seed(args.rng)
    torch.set_num_threads(2)
    rng = random.Random(args.rng)
    args.out.mkdir(parents=True, exist_ok=True)
    base_w = spw.base_weights(args.base)
    init = spw.init_params(args.hidden, args.rng, math.log(args.std0))
    np.savez(args.out / "base.npz", **{**init, "w2": np.zeros_like(init["w2"]), "b2": np.zeros_like(init["b2"])})
    if args.init:                          # continue an earlier run's checkpoint (optimizer state restarts)
        init = dict(np.load(args.init))
    net = build_torch(args.hidden, init)
    opt = torch.optim.Adam(net.parameters(), lr=args.lr)
    log_path = args.out / "history.json"
    hist = {"algorithm": "ppo_weight_policy_group_baseline (r2)", "base": args.base, "base_weights": base_w.tolist(),
            "features": list(spw.FEATURES), "global_state": list(spw.sched_ppo.GLOBAL),
            "args": {k: (str(v) if isinstance(v, Path) else v) for k, v in vars(args).items()},
            "train": train, "val": val, "reward": {"processed": 1.0, "mis_processed": -MIS_W, "mis_shipped": -SHIP_W},
            "gamma": 1.0, "iterations": [], "evals": []}
    started, best = time.time(), None

    def save():
        log_path.write_text(json.dumps(hist, indent=1) + "\n", encoding="utf-8")

    def log(msg):
        print(time.strftime("%H:%M:%S"), msg, flush=True)

    def evaluate(pool, tag, it, params=None):
        nonlocal best
        params = params or to_numpy(net)
        rows = pool.map(rollout, [(p, 0, args.robots, "greedy", params, base_w, 0, args.period) for p in val])
        res = {"iteration": it, "tag": tag, **summarize(rows), "elapsed_s": round(time.time() - started, 1)}
        hist["evals"].append(res)
        if tag != "base":
            np.savez(args.out / f"{tag}.npz", **params)
            score = res["processed"] - 10000 * res["mis_processed"]
            if best is None or score > best:
                best = score
                np.savez(args.out / "best.npz", **params)
                hist["best"] = {"tag": tag, "iteration": it, "processed": res["processed"]}
        save()
        log(f"eval {tag}: val processed {res['processed']}, mis_processed {res['mis_processed']}, mis_shipped {res['mis_shipped']}")

    with Pool(args.workers, maxtasksperchild=8) as pool:
        evaluate(pool, "base", 0, dict(np.load(args.out / "base.npz")))   # = CEM weights in this simulator
        for it in range(args.iter0 + 1, args.iters + 1):
            params = to_numpy(net)
            groups = [(rng.choice(train), rng.randrange(1, 10 ** 6)) for _ in range(args.groups)]
            jobs = [(p, es, args.robots, "sample", params, base_w, rng.randrange(1, 10 ** 6), args.period)
                    for p, es in groups for _ in range(args.runs)]
            res = pool.map(rollout, jobs)
            eps, advs, rets, spread = [], [], [], []
            for gi in range(args.groups):
                grp = [e for e in res[gi * args.runs:(gi + 1) * args.runs] if e["n_dec"]]
                if len(grp) < 2:
                    continue
                spread.append(float(np.ptp([e["processed"] for e in grp])))
                advs += group_advantages(grp, 1.0, args.rscale)
                rets += [np.array([e["ev_r"][e["ev_t"] >= t].sum() for t in e["t"]]) * args.rscale for e in grp]
                eps += grp
            G = torch.tensor(np.concatenate([e["g"] for e in eps]))
            A = torch.tensor(np.concatenate([e["a"] for e in eps]))
            old = torch.tensor(np.concatenate([e["logp"] for e in eps]))
            adv = torch.tensor(np.concatenate(advs))
            adv_raw_std = float(adv.std())
            adv = (adv - adv.mean()) / (adv.std() + 1e-8)
            ret = torch.tensor(np.concatenate(rets).astype(np.float32))
            ent_c = args.ent * max(0.0, 1.0 - it / args.iters)
            kls, stop = [], False
            for _ in range(args.epochs):
                mu, ls, v = net(G)
                dist = torch.distributions.Normal(mu, ls.exp())
                logp = dist.log_prob(A).sum(1)
                ratio = torch.exp(logp - old)
                pg = -torch.min(ratio * adv, ratio.clamp(1 - args.clip, 1 + args.clip) * adv).mean()
                ent = dist.entropy().sum(1).mean()
                vl = ((v - ret) ** 2).mean()
                loss = pg + args.vf * vl - ent_c * ent
                opt.zero_grad()
                loss.backward()
                torch.nn.utils.clip_grad_norm_(net.parameters(), 0.5)
                opt.step()
                kl = (old - logp).mean().item()
                kls.append(kl)
                if kl > 1.5 * args.target_kl:
                    stop = True
                    break
            p_now = to_numpy(net)
            row = {"iteration": it, "episodes": len(eps), "decisions": int(len(A)),
                   "groups": [[Path(p).parent.parent.name + "/" + Path(p).stem, es] for p, es in groups],
                   "group_processed_spread": spread,
                   "train_processed_mean": float(np.mean([e["processed"] for e in eps])),
                   "train_mis_processed": int(sum(e["mis_processed"] for e in eps)),
                   "adv_raw_std": adv_raw_std, "kl": float(np.mean(kls)), "early_stop": stop,
                   "std_mean": float(np.exp(p_now["log_std"]).mean()), "value_loss": float(vl.item()),
                   "mu_abs_mean": float(net(G)[0].abs().mean().item()),
                   "rollout_wall_max_s": max(e["wall_s"] for e in eps), "elapsed_s": round(time.time() - started, 1)}
            hist["iterations"].append(row)
            save()
            log(f"iter {it}/{args.iters}: processed/ep {row['train_processed_mean']:.1f}, spread {np.mean(spread):.1f}, "
                f"kl {row['kl']:.4f}, std {row['std_mean']:.3f}, |mu| {row['mu_abs_mean']:.3f}, {row['elapsed_s']}s")
            late = stop_at is not None and time.time() >= stop_at
            if it % args.eval_every == 0 or it == args.iters or late:
                evaluate(pool, f"iter{it:04d}", it)
            if late:
                hist["stopped_early"] = {"at_iteration": it, "reason": f"--stop-at {args.stop_at}"}
                save()
                break
    log("done")


if __name__ == "__main__":
    main()
