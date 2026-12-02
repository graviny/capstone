"""PPO r1: grouped rollouts with a same-input group baseline (separate experiment from train_ppo.py / r0).

Changes against r0 (tools/train_ppo.py), everything else is the same code and settings:
  A. Each iteration runs G scenarios x N runs (default 4 x 4 = 16 episodes, as r0). Inside a group the
     scenario and the environment seed (record-slip draws) are the same; only the action-sampling seed
     differs. r0 drew 16 random scenarios with one seed for both.
  B. Advantage = leave-one-out, time-indexed group baseline (input-dependent baseline, Mao et al. ICLR 2019;
     shared baseline, POMO):  A_i(t) = G_i(t) - mean_{j != i} G_j(t), where G_j(t) is the discounted
     return-to-go of run j from simulated time t (same gamma per second as r0). The baseline comes from
     runs with the same input, independent of run i's actions, so it adds no bias. Advantages are then
     normalised over the batch as in r0. The value head is still fitted (it shares the encoder) but is
     not used for the advantage.
  C. Entropy coefficient 0.001 (r0: 0.01), same linear decay.
Start point: r0's BC network (copied as bc_start.npz, not retrained). Validation during training is
r0's rule (greedy, env seed 0, every --eval-every iterations); the multi-seed check of the leading
checkpoints is tools/select_ppo.py. Test scenarios are refused.

  python tools/train_ppo_group.py --train "logs/marapr33_*/train/*.json" --val "logs/marapr33_*/validation/*.json" \\
      --init models/ppo_marapr33_r0/frozen_bc.npz --out models/ppo_marapr33_r1 --workers 8 --iters 80
"""
import argparse
import glob
import hashlib
import json
import random
import shutil
import sys
import tempfile
import time
from datetime import datetime
from multiprocessing import Pool
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import train_ppo as base  # noqa: E402  (same lib path, env, reward weights, network)
from train_ppo import KMAX, MIS_W, SHIP_W, build_torch, pad, summarize, to_numpy  # noqa: E402

sched_ppo, LiteSim, WES, GridMap = base.sched_ppo, base.LiteSim, base.WES, base.GridMap


def rollout(job):
    """job = (path, env_seed, robots, mode, params, action_seed); mode greedy|sample."""
    path, env_seed, robots, mode, params, action_seed = job
    if path not in base._cfgs:
        base._cfgs[path] = json.loads(Path(path).read_text(encoding="utf-8"))
    b = base._cfgs[path]
    cfg = {**b, "seed": env_seed, "robots": b["robots"][:robots]}
    key = json.dumps([b["world"], b["racks"], b.get("obstacles")])
    if key not in base._layouts:
        base._layouts[key] = (GridMap(b), {})
    grid, fields = base._layouts[key]
    rec = [] if mode == "sample" else None
    sched = sched_ppo.Scheduler(cfg, params=params, mode=mode, seed=action_seed, record=rec)
    t0 = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        sim = LiteSim(cfg, WES(cfg, scheduler=sched, log_dir=tmp), grid=grid, fields=fields)
        s = sim.run()
    rm = s["research_metrics"]
    out = {"path": path, "seed": env_seed, "action_seed": action_seed, "kind": mode, "wall_s": round(time.time() - t0, 1),
           "processed": rm["units_processed"], "mis_processed": rm["mis_processed"],
           "mis_shipped": s["mis_shipped"], "released": s["units_released"]}
    if rec:
        times = np.array([d["t"] for d in rec])
        # reward events with their times (for the group baseline) and per decision (same as r0)
        ev_t, ev_r = [], []
        for ev in sim.flow_metrics.events:
            if ev["type"] == "TASK_COMPLETED":
                ev_t.append(ev["t"])
                ev_r.append(1.0 if ev.get("expected_item_id") == ev.get("item_id") else -MIS_W)
        if s["mis_shipped"]:
            ev_t.append(sim.t)
            ev_r.append(-SHIP_W * s["mis_shipped"])
        r = np.zeros(len(rec), np.float32)
        for t_e, r_e in zip(ev_t, ev_r):
            k = int(np.searchsorted(times, t_e, side="left")) - 1
            if k >= 0:
                r[k] += r_e
        out.update(n_dec=len(rec), t=times, r=r, ev_t=np.array(ev_t, np.float64), ev_r=np.array(ev_r, np.float64),
                   a=np.array([d["a"] for d in rec]), logp=np.array([d["logp"] for d in rec], np.float32),
                   v=np.array([d["v"] for d in rec], np.float32), g=np.stack([d["g"] for d in rec]),
                   x=[d["x"] for d in rec])
    else:
        out["n_dec"] = 0
    return out


def return_to_go(ep, times, gamma_s):
    """Discounted return of run ep from each time in `times` (events at t_e >= t)."""
    et, er = ep["ev_t"], ep["ev_r"]
    order = np.argsort(et)
    et, er = et[order], er[order]
    w = er * gamma_s ** et                                     # gamma^t_e, float64 (gamma^3600 ~ 0.03)
    tail = np.concatenate([np.cumsum(w[::-1])[::-1], [0.0]])   # sum over events from index i on
    idx = np.searchsorted(et, times, side="left")
    return tail[idx] / gamma_s ** times


def group_advantages(group, gamma_s, rscale):
    """Leave-one-out baseline over runs of one (scenario, env seed) group."""
    out = []
    for i, ep in enumerate(group):
        own = return_to_go(ep, ep["t"], gamma_s)
        others = [return_to_go(o, ep["t"], gamma_s) for j, o in enumerate(group) if j != i]
        b = np.mean(others, 0) if others else np.zeros_like(own)
        out.append(((own - b) * rscale).astype(np.float32))
    return out


def load_into(net, params):
    import torch
    m = {"pi.0.weight": params["pi_w1"].T, "pi.0.bias": params["pi_b1"], "pi.2.weight": params["pi_w2"].T,
         "pi.2.bias": params["pi_b2"], "pi_out.weight": params["pi_w3"].T, "pi_out.bias": params["pi_b3"],
         "wait.0.weight": params["wait_w1"].T, "wait.0.bias": params["wait_b1"], "wait.2.weight": params["wait_w2"].T,
         "wait.2.bias": params["wait_b2"], "v.0.weight": params["v_w1"].T, "v.0.bias": params["v_b1"],
         "v.2.weight": params["v_w2"].T, "v.2.bias": params["v_b2"]}
    net.load_state_dict({k: torch.tensor(np.ascontiguousarray(v)) for k, v in m.items()})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--train", nargs="+", required=True)
    ap.add_argument("--val", nargs="+", required=True)
    ap.add_argument("--init", required=True, help="BC start network (.npz), e.g. r0's frozen_bc.npz")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--robots", type=int, default=8)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--iters", type=int, default=80)
    ap.add_argument("--groups", type=int, default=4)
    ap.add_argument("--runs", type=int, default=4, help="runs per group (same scenario and env seed)")
    ap.add_argument("--epochs", type=int, default=4)
    ap.add_argument("--minibatch", type=int, default=512)
    ap.add_argument("--lr", type=float, default=3e-4)
    ap.add_argument("--clip", type=float, default=0.2)
    ap.add_argument("--ent", type=float, default=0.001)
    ap.add_argument("--vf", type=float, default=0.5)
    ap.add_argument("--target-kl", type=float, default=0.03)
    ap.add_argument("--gamma-s", type=float, default=0.99 ** 0.1)
    ap.add_argument("--lam", type=float, default=0.95, help="value-target GAE only (advantage uses the group baseline)")
    ap.add_argument("--rscale", type=float, default=0.1)
    ap.add_argument("--hidden", type=int, default=64)
    ap.add_argument("--eval-every", type=int, default=5)
    ap.add_argument("--torch-threads", type=int, default=4)
    ap.add_argument("--rng", type=int, default=0)
    ap.add_argument("--stop-at", help="local ISO time: finish the current iteration, evaluate, stop")
    ap.add_argument("--bc-aux", type=float, default=0.0,
                    help="BC auxiliary loss weight (DAPG-style): cross-entropy on linear-teacher decisions, decays linearly to 0")
    ap.add_argument("--bc-aux-batch", type=int, default=512)
    ap.add_argument("--tag", default="r1", help="run label written to history.json")
    args = ap.parse_args()

    expand = lambda pats: sorted({p for pat in pats for p in glob.glob(pat)})  # noqa: E731
    train, val = expand(args.train), expand(args.val)
    if not train or not val:
        ap.error("no training or validation scenarios")
    if any("/test/" in p for p in train + val) or any("/validation/" in p for p in train):
        ap.error("test paths are refused; validation paths may not be used for training")
    if args.out.exists() and any(args.out.iterdir()):
        ap.error(f"{args.out} is not empty: runs are never overwritten")
    stop_at = datetime.fromisoformat(args.stop_at).timestamp() if args.stop_at else None

    import torch
    torch.manual_seed(args.rng)
    torch.set_num_threads(args.torch_threads)
    rng = random.Random(args.rng)
    args.out.mkdir(parents=True, exist_ok=True)
    shutil.copy2(args.init, args.out / "bc_start.npz")
    with np.load(args.init) as z:
        init = {k: z[k] for k in z.files}
    log_path = args.out / "history.json"
    hist = {"algorithm": "ppo_candidate_scoring_group_baseline", "tag": args.tag,
            "changes_vs_r0": ["4 scenarios x 4 runs per iteration (same scenario + env seed in a group, different action seeds)",
                              "advantage: leave-one-out time-indexed group baseline on discounted return-to-go",
                              "entropy coefficient 0.001 (r0 0.01)", "start from r0 BC (no BC retraining)"],
            "args": {k: (str(v) if isinstance(v, Path) else v) for k, v in vars(args).items()},
            "init_sha256": hashlib.sha256(Path(args.init).read_bytes()).hexdigest(),
            "train": train, "val": val, "reward": {"processed": 1.0, "mis_processed": -MIS_W, "mis_shipped": -SHIP_W},
            "iterations": [], "evals": []}

    def save():
        log_path.write_text(json.dumps(hist, indent=1) + "\n", encoding="utf-8")

    def log(msg):
        print(time.strftime("%H:%M:%S"), msg, flush=True)

    net = build_torch(args.hidden)
    load_into(net, init)
    opt = torch.optim.Adam(net.parameters(), lr=args.lr)
    started = time.time()
    best = None

    def evaluate(pool, tag, it):
        nonlocal best
        params = to_numpy(net)
        rows = pool.map(rollout, [(p, 0, args.robots, "greedy", params, 0) for p in val])
        res = {"iteration": it, "tag": tag, **summarize(rows), "elapsed_s": round(time.time() - started, 1)}
        hist["evals"].append(res)
        np.savez(args.out / f"{tag}.npz", **params)
        score = res["processed"] - 10000 * res["mis_processed"]
        if best is None or score > best:
            best = score
            np.savez(args.out / "best.npz", **params)
            hist["best"] = {"tag": tag, "iteration": it, "processed": res["processed"], "mis_processed": res["mis_processed"]}
        save()
        log(f"eval {tag}: val processed {res['processed']}, mis_processed {res['mis_processed']}, mis_shipped {res['mis_shipped']}")

    with Pool(args.workers, maxtasksperchild=8) as pool:
        evaluate(pool, "bc", 0)                      # must match r0's BC eval (same network, same rule)
        bcd = None
        if args.bc_aux > 0:                          # teacher decisions on every training scenario (as r0's BC data)
            teps = [e for e in pool.map(base.rollout, [(p, 0, args.robots, "teacher", None) for p in train]) if e.get("n_dec")]
            tX, tM, tG, tA = pad(teps)
            bcd = (torch.tensor(tX), torch.tensor(tM), torch.tensor(tG), torch.tensor(tA, dtype=torch.long))
            hist["bc_aux_data"] = {"episodes": len(teps), "decisions": int(len(tA))}
            log(f"bc aux data: {len(tA)} teacher decisions from {len(teps)} episodes")
        for it in range(1, args.iters + 1):
            params = to_numpy(net)
            groups = [(rng.choice(train), rng.randrange(1, 10 ** 6)) for _ in range(args.groups)]
            jobs = [(p, es, args.robots, "sample", params, rng.randrange(1, 10 ** 6)) for p, es in groups for _ in range(args.runs)]
            res = pool.map(rollout, jobs)
            eps, advs, rets, spread = [], [], [], []
            for gi in range(args.groups):
                grp = [e for e in res[gi * args.runs:(gi + 1) * args.runs] if e.get("n_dec")]
                if len(grp) < 2:
                    continue
                spread.append(float(np.ptp([e["processed"] for e in grp])))
                advs += group_advantages(grp, args.gamma_s, args.rscale)
                rets += [base.gae(e, args.gamma_s, args.lam, args.rscale)[1] for e in grp]
                eps += grp
            X, M, G, A = pad(eps)
            Xt, Mt, Gt = torch.tensor(X), torch.tensor(M), torch.tensor(G)
            At = torch.tensor(A, dtype=torch.long)
            old = torch.tensor(np.concatenate([e["logp"] for e in eps]))
            adv = torch.tensor(np.concatenate(advs))
            adv_raw_std = float(adv.std())
            adv = (adv - adv.mean()) / (adv.std() + 1e-8)
            ret = torch.tensor(np.concatenate(rets))
            ent_c = args.ent * max(0.0, 1.0 - it / args.iters)
            kls, stop = [], False
            for _ in range(args.epochs):
                perm = torch.randperm(len(At))
                for i in range(0, len(At), args.minibatch):
                    b = perm[i:i + args.minibatch]
                    logits, v = net(Xt[b], Mt[b], Gt[b])
                    logp_all = torch.log_softmax(logits, 1)
                    logp = logp_all.gather(1, At[b, None]).squeeze(1)
                    ratio = torch.exp(logp - old[b])
                    pg = -torch.min(ratio * adv[b], ratio.clamp(1 - args.clip, 1 + args.clip) * adv[b]).mean()
                    probs = logp_all.exp()
                    ent = -(probs * logp_all.masked_fill(~Mt[b], 0.0)).sum(1).mean()
                    vl = ((v - ret[b]) ** 2).mean()
                    loss = pg + args.vf * vl - ent_c * ent
                    if bcd is not None:
                        bc_c = args.bc_aux * max(0.0, 1.0 - it / args.iters)
                        tb = torch.randint(0, len(bcd[3]), (args.bc_aux_batch,))
                        tl, _ = net(bcd[0][tb], bcd[1][tb], bcd[2][tb])
                        bc_ce = torch.nn.functional.cross_entropy(tl, bcd[3][tb])
                        loss = loss + bc_c * bc_ce
                    opt.zero_grad()
                    loss.backward()
                    torch.nn.utils.clip_grad_norm_(net.parameters(), 0.5)
                    opt.step()
                    kl = (old[b] - logp).mean().item()
                    kls.append(kl)
                    if kl > 1.5 * args.target_kl:
                        stop = True
                        break
                if stop:
                    break
            row = {"iteration": it, "episodes": len(eps), "decisions": int(len(At)),
                   "groups": [[Path(p).parent.parent.name + "/" + Path(p).stem, es] for p, es in groups],
                   "group_processed_spread": spread,
                   "train_processed_mean": float(np.mean([e["processed"] for e in eps])),
                   "train_mis_processed": int(sum(e["mis_processed"] for e in eps)),
                   "adv_raw_std": adv_raw_std, "kl": float(np.mean(kls)), "early_stop": stop,
                   "entropy": float(ent.item()), "value_loss": float(vl.item()),
                   "rollout_wall_max_s": max(e["wall_s"] for e in eps), "elapsed_s": round(time.time() - started, 1)}
            hist["iterations"].append(row)
            save()
            log(f"iter {it}/{args.iters}: processed/ep {row['train_processed_mean']:.1f}, spread {np.mean(spread):.1f}, "
                f"kl {row['kl']:.4f}, ent {row['entropy']:.3f}, vloss {row['value_loss']:.3f}, {row['elapsed_s']}s")
            del Xt, Mt, Gt, At, X, M, G, A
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
