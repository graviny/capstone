"""PPO for the robot assignment policy of lib/sched_ppo.py, in the lightweight simulator.

Stages
  0. Baselines on the validation scenarios (seed 0): team WES (sched_verify) and the linear
     teacher (sched_learned HEURISTIC, the same start point as the ES/CEM runs).
  1. Behaviour cloning: teacher rollouts on every training scenario; the policy learns the
     teacher's per-robot choice (cross-entropy) and the value head its discounted return.
  2. PPO: sampled rollouts on random training scenarios / episode seeds; clipped surrogate,
     GAE over event times (semi-MDP discount gamma_s ** dt), entropy bonus, KL early stop.
     Every --eval-every iterations the greedy policy is run on validation (seed 0) and the
     checkpoint is saved; the best validation checkpoint is kept as best.npz.

Reward of decision k = events between decision k and k+1: +1 per correctly processed unit
(PICK completed with the expected item), -MIS_W per mis-processed unit; -SHIP_W per
mis-shipped unit at the end. Test scenarios are refused.

Usage (from webots/):
  python tools/train_ppo.py --train "logs/marapr33_*/train/*.json" \\
      --val "logs/marapr33_*/validation/*.json" --out models/ppo_marapr33_r0 --workers 16
"""
import argparse
import glob
import hashlib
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
sys.path.insert(0, str(ROOT / "lib"))
os.environ.setdefault("VERIFY_POLICY", "event")

import sched_learned  # noqa: E402
import sched_ppo  # noqa: E402
import sched_verify  # noqa: E402
from lite_sim import LiteSim  # noqa: E402
from nav import GridMap  # noqa: E402
from wes_runner import WES  # noqa: E402

MIS_W, SHIP_W = 50.0, 100.0
KMAX = sched_learned.MAX_TASKS
_cfgs, _layouts = {}, {}


def rollout(job):
    """job = (path, seed, robots, kind, params) with kind in verify|linear|teacher|greedy|sample."""
    path, seed, robots, kind, params = job
    if path not in _cfgs:
        _cfgs[path] = json.loads(Path(path).read_text(encoding="utf-8"))
    base = _cfgs[path]
    cfg = {**base, "seed": seed, "robots": base["robots"][:robots]}
    key = json.dumps([base["world"], base["racks"], base.get("obstacles")])
    if key not in _layouts:
        _layouts[key] = (GridMap(base), {})
    grid, fields = _layouts[key]
    rec = [] if kind in ("teacher", "sample") else None
    if kind == "verify":
        sched = sched_verify.Scheduler(cfg)
    elif kind == "linear":
        sched = sched_learned.Scheduler(cfg, weights=[sched_learned.HEURISTIC.get(f, 0.0) for f in sched_learned.FEATURES])
    else:
        sched = sched_ppo.Scheduler(cfg, params=params, mode=kind, seed=seed, record=rec)
    t0 = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        wes = WES(cfg, scheduler=sched, log_dir=tmp)
        sim = LiteSim(cfg, wes, grid=grid, fields=fields)
        s = sim.run()
    rm = s["research_metrics"]
    out = {"path": path, "seed": seed, "kind": kind, "wall_s": round(time.time() - t0, 1),
           "processed": rm["units_processed"], "mis_processed": rm["mis_processed"],
           "mis_shipped": s["mis_shipped"], "released": s["units_released"]}
    if rec is not None:
        out["n_dec"] = len(rec)
        if rec:
            times = np.array([d["t"] for d in rec])
            r = np.zeros(len(rec), np.float32)
            for ev in sim.flow_metrics.events:
                if ev["type"] == "TASK_COMPLETED":
                    k = int(np.searchsorted(times, ev["t"], side="left")) - 1
                    if k >= 0:
                        r[k] += 1.0 if ev.get("expected_item_id") == ev.get("item_id") else -MIS_W
            r[-1] -= SHIP_W * s["mis_shipped"]
            out.update(t=times, r=r, a=np.array([d["a"] for d in rec]), logp=np.array([d["logp"] for d in rec], np.float32),
                       v=np.array([d["v"] for d in rec], np.float32), g=np.stack([d["g"] for d in rec]),
                       x=[d["x"] for d in rec])
    return out


def gae(ep, gamma_s, lam, rscale):
    t, r, v = ep["t"], ep["r"] * rscale, ep["v"]
    n = len(r)
    adv, ret = np.zeros(n, np.float32), np.zeros(n, np.float32)
    nxt_v, nxt_adv = 0.0, 0.0
    for k in range(n - 1, -1, -1):
        disc = gamma_s ** (t[k + 1] - t[k]) if k + 1 < n else 0.0
        delta = r[k] + disc * nxt_v - v[k]
        nxt_adv = delta + disc * lam * nxt_adv
        adv[k] = nxt_adv
        ret[k] = adv[k] + v[k]
        nxt_v = v[k]
    return adv, ret


def disc_returns(ep, gamma_s, rscale):
    t, r = ep["t"], ep["r"] * rscale
    ret, nxt = np.zeros(len(r), np.float32), 0.0
    for k in range(len(r) - 1, -1, -1):
        disc = gamma_s ** (t[k + 1] - t[k]) if k + 1 < len(r) else 0.0
        nxt = r[k] + disc * nxt
        ret[k] = nxt
    return ret


def pad(eps):
    xs = [x for ep in eps for x in ep["x"]]
    n = len(xs)
    X = np.zeros((n, KMAX, sched_ppo.F_IN), np.float32)
    M = np.zeros((n, KMAX + 1), bool)
    M[:, KMAX] = True                            # wait is always allowed
    A = np.concatenate([ep["a"] for ep in eps])
    for i, x in enumerate(xs):
        k = min(len(x), KMAX)
        X[i, :k] = x[:k]
        M[i, :k] = True
        if A[i] == len(x):                      # wait index -> KMAX
            A[i] = KMAX
    G = np.concatenate([ep["g"] for ep in eps])
    return X, M, G, A


def build_torch(hidden):
    import torch
    import torch.nn as nn

    class Net(nn.Module):
        def __init__(self):
            super().__init__()
            self.pi = nn.Sequential(nn.Linear(sched_ppo.F_IN, hidden), nn.Tanh(), nn.Linear(hidden, hidden), nn.Tanh())
            self.pi_out = nn.Linear(hidden, 1)
            self.wait = nn.Sequential(nn.Linear(sched_ppo.F_GLOBAL, hidden), nn.Tanh(), nn.Linear(hidden, 1))
            self.v = nn.Sequential(nn.Linear(sched_ppo.F_GLOBAL + 2 * hidden, hidden), nn.Tanh(), nn.Linear(hidden, 1))

        def forward(self, X, M, G):
            e = self.pi(X)                                   # [N, K, H]
            logit = self.pi_out(e).squeeze(-1)               # [N, K]
            logits = torch.cat([logit, self.wait(G)], 1)     # [N, K+1]
            logits = logits.masked_fill(~M, -1e9)
            m = M[:, :KMAX].unsqueeze(-1).float()
            mean = (e * m).sum(1) / m.sum(1).clamp(min=1)
            mx = e.masked_fill(m == 0, -1e9).max(1).values
            mx = torch.where(m.sum(1) > 0, mx, torch.zeros_like(mx))
            v = self.v(torch.cat([G, mean, mx], 1)).squeeze(-1)
            return logits, v

    return Net()


def to_numpy(net):
    sd = {k: v.detach().cpu().numpy().astype(np.float32) for k, v in net.state_dict().items()}
    return {"pi_w1": sd["pi.0.weight"].T, "pi_b1": sd["pi.0.bias"], "pi_w2": sd["pi.2.weight"].T, "pi_b2": sd["pi.2.bias"],
            "pi_w3": sd["pi_out.weight"].T, "pi_b3": sd["pi_out.bias"],
            "wait_w1": sd["wait.0.weight"].T, "wait_b1": sd["wait.0.bias"], "wait_w2": sd["wait.2.weight"].T,
            "wait_b2": sd["wait.2.bias"], "v_w1": sd["v.0.weight"].T, "v_b1": sd["v.0.bias"],
            "v_w2": sd["v.2.weight"].T, "v_b2": sd["v.2.bias"]}


def summarize(rows):
    return {"processed": int(sum(r["processed"] for r in rows)), "mis_processed": int(sum(r["mis_processed"] for r in rows)),
            "mis_shipped": int(sum(r["mis_shipped"] for r in rows)),
            "per_scenario": {Path(r["path"]).parent.parent.name + "/" + Path(r["path"]).stem: r["processed"] for r in rows}}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--train", nargs="+", required=True)
    ap.add_argument("--val", nargs="+", required=True)
    ap.add_argument("--out", type=Path, required=True, help="output directory")
    ap.add_argument("--robots", type=int, default=8)
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--iters", type=int, default=200)
    ap.add_argument("--episodes", type=int, default=16, help="rollouts per PPO iteration")
    ap.add_argument("--bc-epochs", type=int, default=30)
    ap.add_argument("--epochs", type=int, default=4)
    ap.add_argument("--minibatch", type=int, default=512)
    ap.add_argument("--lr", type=float, default=3e-4)
    ap.add_argument("--clip", type=float, default=0.2)
    ap.add_argument("--ent", type=float, default=0.01)
    ap.add_argument("--vf", type=float, default=0.5)
    ap.add_argument("--target-kl", type=float, default=0.03)
    ap.add_argument("--gamma-s", type=float, default=0.99 ** 0.1, help="discount per simulated second")
    ap.add_argument("--lam", type=float, default=0.95)
    ap.add_argument("--rscale", type=float, default=0.1, help="reward scale for value/advantage")
    ap.add_argument("--hidden", type=int, default=64)
    ap.add_argument("--eval-every", type=int, default=5)
    ap.add_argument("--torch-threads", type=int, default=4)
    ap.add_argument("--rng", type=int, default=0)
    args = ap.parse_args()

    expand = lambda pats: sorted({p for pat in pats for p in glob.glob(pat)})  # noqa: E731
    train, val = expand(args.train), expand(args.val)
    if not train or not val:
        ap.error("no training or validation scenarios")
    if any("/test/" in p for p in train + val) or any("/validation/" in p for p in train):
        ap.error("test paths are refused; validation paths may not be used for training")

    import torch
    torch.manual_seed(args.rng)
    torch.set_num_threads(args.torch_threads)
    rng = random.Random(args.rng)
    args.out.mkdir(parents=True, exist_ok=True)
    log_path = args.out / "history.json"
    hist = {"algorithm": "ppo_candidate_scoring", "args": {k: (str(v) if isinstance(v, Path) else v) for k, v in vars(args).items()},
            "train": train, "val": val,
            "train_sha256": {p: hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in train},
            "reward": {"processed": 1.0, "mis_processed": -MIS_W, "mis_shipped": -SHIP_W},
            "baselines": {}, "bc": {}, "iterations": [], "evals": []}

    def save():
        log_path.write_text(json.dumps(hist, indent=1) + "\n", encoding="utf-8")

    def log(msg):
        print(time.strftime("%H:%M:%S"), msg, flush=True)

    net = build_torch(args.hidden)
    opt = torch.optim.Adam(net.parameters(), lr=args.lr)
    started = time.time()
    best = None

    def evaluate(pool, tag, it):
        nonlocal best
        params = to_numpy(net)
        rows = pool.map(rollout, [(p, 0, args.robots, "greedy", params) for p in val])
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
        # 0. baselines on validation
        for kind in ("verify", "linear"):
            rows = pool.map(rollout, [(p, 0, args.robots, kind, None) for p in val])
            hist["baselines"][kind] = summarize(rows)
            log(f"baseline {kind}: val processed {hist['baselines'][kind]['processed']}, "
                f"mis_processed {hist['baselines'][kind]['mis_processed']}")
        save()

        # 1. behaviour cloning from the linear teacher
        eps = pool.map(rollout, [(p, 0, args.robots, "teacher", None) for p in train])
        eps = [e for e in eps if e.get("n_dec")]
        teach = summarize(eps)
        X, M, G, A = pad(eps)
        R = np.concatenate([disc_returns(e, args.gamma_s, args.rscale) for e in eps])
        hist["bc"] = {"teacher_train_processed": teach["processed"], "decisions": int(len(A)),
                      "wait_share": float((A == KMAX).mean()), "epochs": []}
        log(f"bc: {len(A)} decisions from {len(eps)} teacher episodes, wait share {hist['bc']['wait_share']:.3f}")
        Xt, Mt, Gt = torch.tensor(X), torch.tensor(M), torch.tensor(G)
        At, Rt = torch.tensor(A, dtype=torch.long), torch.tensor(R)
        for ep_i in range(args.bc_epochs):
            perm, tot, acc = torch.randperm(len(At)), 0.0, 0.0
            for i in range(0, len(At), args.minibatch):
                b = perm[i:i + args.minibatch]
                logits, v = net(Xt[b], Mt[b], Gt[b])
                ce = torch.nn.functional.cross_entropy(logits, At[b])
                loss = ce + args.vf * ((v - Rt[b]) ** 2).mean()
                opt.zero_grad()
                loss.backward()
                torch.nn.utils.clip_grad_norm_(net.parameters(), 0.5)
                opt.step()
                tot += ce.item() * len(b)
                acc += (logits.argmax(1) == At[b]).float().sum().item()
            hist["bc"]["epochs"].append({"ce": tot / len(At), "acc": acc / len(At)})
            log(f"bc epoch {ep_i + 1}/{args.bc_epochs}: ce {tot / len(At):.4f}, acc {acc / len(At):.3f}")
        del Xt, Mt, Gt, At, Rt, X, M, G, A
        evaluate(pool, "bc", 0)

        # 2. PPO
        for it in range(1, args.iters + 1):
            params = to_numpy(net)
            jobs = [(rng.choice(train), rng.randrange(1, 10 ** 6), args.robots, "sample", params) for _ in range(args.episodes)]
            eps = [e for e in pool.map(rollout, jobs) if e.get("n_dec")]
            advs, rets = zip(*[gae(e, args.gamma_s, args.lam, args.rscale) for e in eps])
            X, M, G, A = pad(eps)
            Xt, Mt, Gt = torch.tensor(X), torch.tensor(M), torch.tensor(G)
            At = torch.tensor(A, dtype=torch.long)
            old = torch.tensor(np.concatenate([e["logp"] for e in eps]))
            adv = torch.tensor(np.concatenate(advs))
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
                   "train_processed_mean": float(np.mean([e["processed"] for e in eps])),
                   "train_mis_processed": int(sum(e["mis_processed"] for e in eps)),
                   "return_mean": float(np.mean([e["r"].sum() for e in eps])),
                   "kl": float(np.mean(kls)), "early_stop": stop, "entropy": float(ent.item()),
                   "value_loss": float(vl.item()), "rollout_wall_max_s": max(e["wall_s"] for e in eps),
                   "elapsed_s": round(time.time() - started, 1)}
            hist["iterations"].append(row)
            save()
            log(f"iter {it}/{args.iters}: processed/ep {row['train_processed_mean']:.1f}, return {row['return_mean']:.1f}, "
                f"kl {row['kl']:.4f}, ent {row['entropy']:.3f}, vloss {row['value_loss']:.3f}, {row['elapsed_s']}s")
            del Xt, Mt, Gt, At, X, M, G, A
            if it % args.eval_every == 0 or it == args.iters:
                evaluate(pool, f"iter{it:04d}", it)
    log("done")


if __name__ == "__main__":
    main()
