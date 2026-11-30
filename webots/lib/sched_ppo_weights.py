"""PPO-chosen weights for the linear assignment (sched_learned): the policy outputs WEIGHTS, not tasks.

Every `period_s` simulated seconds (default 300 s, 12 decisions per 3600 s day) a small MLP reads the
global state (the 10 sched_ppo features: time, pending tasks per type, idle share, buffer fill,
time to cut-off, startable candidates, exceptions) and outputs a correction to a base weight vector
(default: the marapr33 CEM weights). Until the next decision sched_learned assigns with
w = base + delta, exactly as CEM / ES policies do. Everything else (VERIFY policy, source /
destination rules, busy-robot pairing) is sched_learned unchanged.

  delta ~ Normal(mu(g), exp(log_std))   in "sample" mode (training), delta = mu(g) in "greedy" mode.

With mu = 0 it is the base (CEM) policy itself, which is the start point of training (zero output layer).
Numpy only (no torch in Webots):
    WES_MODULE=wes_runner WES_SCHEDULER=sched_ppo_weights PPO_WEIGHTS_POLICY=models/xxx.npz
Training: tools/train_ppo_weights.py.
"""
import json
import math
import os
from pathlib import Path

import numpy as np

import sched_learned
import sched_ppo

ROOT = Path(__file__).resolve().parents[1]
FEATURES = sched_learned.FEATURES
N_W, F_G = len(FEATURES), sched_ppo.F_GLOBAL
DEFAULT_BASE = ROOT / "models" / "marapr33_cem_full_r0.json"


def base_weights(path=None):
    w = json.loads(Path(path or DEFAULT_BASE).read_text(encoding="utf-8"))["weights"]
    return np.array([float(w.get(f, 0.0)) for f in FEATURES], np.float64)


def init_params(hidden=32, seed=0, log_std=math.log(0.15)):
    rng = np.random.default_rng(seed)
    p = {"w1": (rng.standard_normal((F_G, hidden)) / math.sqrt(F_G)).astype(np.float32), "b1": np.zeros(hidden, np.float32),
         "w2": np.zeros((hidden, N_W), np.float32), "b2": np.zeros(N_W, np.float32),   # mu = 0 -> base policy
         "log_std": np.full(N_W, log_std, np.float32),
         "v_w1": (rng.standard_normal((F_G, hidden)) / math.sqrt(F_G)).astype(np.float32), "v_b1": np.zeros(hidden, np.float32),
         "v_w2": np.zeros((hidden, 1), np.float32), "v_b2": np.zeros(1, np.float32)}
    return p


def forward_np(p, g):
    mu = np.tanh(g @ p["w1"] + p["b1"]) @ p["w2"] + p["b2"]
    v = (np.tanh(g @ p["v_w1"] + p["v_b1"]) @ p["v_w2"] + p["v_b2"])[0]
    return mu.astype(np.float64), float(v)


def load_params(path=None):
    path = Path(path or os.environ.get("PPO_WEIGHTS_POLICY", ""))
    if path.suffix == ".json":
        d = json.loads(path.read_text(encoding="utf-8"))
        return {k: np.asarray(v, np.float32) for k, v in d["params"].items()}, d.get("base")
    with np.load(path) as z:
        return {k: z[k] for k in z.files if not k.startswith("meta_")}, None


class Scheduler(sched_learned.Scheduler):
    def __init__(self, cfg, params=None, base=None, mode="greedy", seed=0, record=None, period_s=300.0):
        if params is None:
            params, base_from_file = load_params()
            base = base if base is not None else base_from_file
        self.base = np.asarray(base, np.float64) if base is not None else base_weights()
        super().__init__(cfg, weights=list(self.base))
        self.params, self.mode, self.record, self.period_s = params, mode, record, float(period_s)
        self.rng = np.random.default_rng(seed)
        self.duration = float(cfg["episode"]["duration_s"])
        self.next_t = -1.0
        self.name = f"ppow-{Path(os.environ.get('PPO_WEIGHTS_POLICY', 'policy')).stem}-{self.policy}"

    def decide_weights(self, s):
        g = sched_ppo.PPOAssign.global_state(self, s, len(s.idle_robots()), len(self.candidate_tasks(s, set())))
        mu, v = forward_np(self.params, g)
        std = np.exp(self.params["log_std"].astype(np.float64))
        delta = mu if self.mode == "greedy" else mu + std * self.rng.standard_normal(N_W)
        if self.record is not None:
            logp = float(-0.5 * (((delta - mu) / std) ** 2).sum() - np.log(std).sum() - 0.5 * N_W * math.log(2 * math.pi))
            self.record.append({"t": s.t, "g": g.copy(), "a": delta.astype(np.float32), "logp": logp, "v": v})
        self.w = list(self.base + delta)

    def plan(self, s):
        if s.t >= self.next_t:
            self.decide_weights(s)
            self.next_t = s.t + self.period_s
        return super().plan(s)
