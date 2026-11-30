"""PPO robot assignment: a small neural policy picks one task (or wait) per idle robot.

Same as sched_learned (sched_verify's VERIFY policy, sched_standin's source/destination
rules); only the assignment differs. Each planning step, idle robots decide one at a time
(by robot id). For a robot the candidates are the startable pending tasks of its role; each
candidate is scored by an MLP over [sched_learned task features for this robot | global
state], plus a "wait" option scored from the global state. A task taken by an earlier robot
of the same step is no longer a candidate. Busy-robot reservations are not used.

    WES_MODULE=wes_runner WES_SCHEDULER=sched_ppo PPO_POLICY=models/ppo_xxx.npz

Inference is numpy only (no torch needed in Webots). Training: tools/train_ppo.py.
Modes (attribute `mode`): "greedy" (argmax, default for evaluation), "sample" (training
rollouts), "teacher" (executes the linear sched_learned greedy choice with `teacher_w` and
records it as the label, for behaviour cloning).
"""
import math
import os
from pathlib import Path

import numpy as np

import sched_learned
import sched_verify

ROOT = Path(__file__).resolve().parents[1]
FEATURES = sched_learned.FEATURES
GLOBAL = ("time", "pend_pick", "pend_putaway", "pend_verify", "pend_other", "idle_share",
          "buffer_fill", "to_cutoff", "n_cand", "exceptions")
F_TASK, F_GLOBAL = len(FEATURES), len(GLOBAL)
F_IN = F_TASK + F_GLOBAL


def init_params(hidden=64, seed=0):
    rng = np.random.default_rng(seed)

    def lin(n_in, n_out, scale=1.0):
        return (rng.standard_normal((n_in, n_out)) * scale / math.sqrt(n_in)).astype(np.float32), \
            np.zeros(n_out, np.float32)
    p = {}
    p["pi_w1"], p["pi_b1"] = lin(F_IN, hidden)
    p["pi_w2"], p["pi_b2"] = lin(hidden, hidden)
    p["pi_w3"], p["pi_b3"] = lin(hidden, 1, 0.01)
    p["wait_w1"], p["wait_b1"] = lin(F_GLOBAL, hidden)
    p["wait_w2"], p["wait_b2"] = lin(hidden, 1, 0.01)
    p["v_w1"], p["v_b1"] = lin(F_GLOBAL + 2 * hidden, hidden)
    p["v_w2"], p["v_b2"] = lin(hidden, 1, 1.0)
    return p


def forward_np(p, x, g):
    """x: [K, F_IN] candidates, g: [F_GLOBAL]. Returns logits [K+1] (last = wait), value."""
    h = np.tanh(x @ p["pi_w1"] + p["pi_b1"])
    e = np.tanh(h @ p["pi_w2"] + p["pi_b2"])
    logit = (e @ p["pi_w3"] + p["pi_b3"])[:, 0]
    hw = np.tanh(g @ p["wait_w1"] + p["wait_b1"])
    wait = (hw @ p["wait_w2"] + p["wait_b2"])[0]
    pooled = np.concatenate([g, e.mean(0), e.max(0)])
    v = (np.tanh(pooled @ p["v_w1"] + p["v_b1"]) @ p["v_w2"] + p["v_b2"])[0]
    return np.append(logit, wait), float(v)


def load_params(path=None):
    path = Path(path or os.environ.get("PPO_POLICY", ""))
    if not path.is_file():
        raise FileNotFoundError(f"PPO policy not found: {path} (set PPO_POLICY)")
    with np.load(path) as z:
        return {k: z[k] for k in z.files if not k.startswith("meta_")}


class PPOAssign(sched_learned.Assign):
    """Replaces Assign.plan; sched_verify.plan's super().plan(s) lands here."""

    def global_state(self, s, n_idle, n_cand):
        counts = {"PICK": 0, "PUTAWAY": 0, "VERIFY": 0}
        other = 0
        for t in s.pending_tasks():
            if t["task_type"] in counts:
                counts[t["task_type"]] += 1
            else:
                other += 1
        buf = [x for x, v in s.slots.items() if v["kind"] == "buffer"]
        cut = s.next_cutoff()
        return np.array([
            s.t / self.duration, counts["PICK"] / 50.0, counts["PUTAWAY"] / 50.0, counts["VERIFY"] / 20.0,
            other / 20.0, n_idle / max(len(s.robots), 1),
            sum(1 for x in buf if s.records[x]["item"]) / max(len(buf), 1),
            min(max((cut - s.t) / 900.0, 0.0), 2.0) if cut is not None else 2.0,
            n_cand / 30.0, min(len(s.exceptions) / 10.0, 2.0)], np.float32)

    def teacher_choice(self, s, idle, cands_of):
        """sched_learned's greedy pairing (idle + busy robots, commit off) with teacher_w:
        robot id -> task id for the idle robots it would start now."""
        w = self.teacher_w
        wd, wb = w[0], w[1]
        we = w[FEATURES.index("eta")]
        busy = [(r, *fa) for r in s.robots.values() if r not in idle for fa in [self.free_at(s, r)] if fa]
        pairs = []
        for task, ep, tf, role in cands_of:
            at = s.pos(ep[0] or ep[1])
            base = sum(wi * tf[k] for wi, k in zip(w, FEATURES))
            pairs += [(base + wd * s.dist(r["pos"], at) / 10.0 + we * self.leg_s(s.dist(r["pos"], at)) / 60.0,
                       task["task_id"], r["id"], False) for r in idle if r["role"] == role]
            pairs += [(base + wd * (left + s.dist(end, at)) / 10.0 + wb
                       + we * (self.leg_s(left, stops) + self.leg_s(s.dist(end, at))) / 60.0,
                       task["task_id"], r["id"], True) for r, end, left, stops in busy if r["role"] == role]
        pairs.sort(key=lambda c: -c[0])
        used_r, used_t, out = set(), set(), {}
        for _, tid, rid, is_busy in pairs:
            if rid in used_r or tid in used_t:
                continue
            used_r.add(rid)
            used_t.add(tid)
            if not is_busy:
                out[rid] = tid
        return out

    def plan(self, s):
        out, taken = self.reroute_waiting(s)
        idle = sorted(s.idle_robots(), key=lambda r: r["id"])
        if not idle:
            return out
        cands_of = []
        for task in self.candidate_tasks(s, taken):
            if any(o["task_id"] == task["task_id"] for o in out):
                continue
            ep = self.endpoints(s, task, taken)
            if ep is None:
                continue
            role = "patrol" if task["task_type"] == "VERIFY" and self.has_patrol else "transport"
            cands_of.append((task, ep, self.task_features(s, task), role))
        if not cands_of:
            return out
        teacher = self.teacher_choice(s, idle, cands_of) if self.mode == "teacher" else None
        g = self.global_state(s, len(idle), len(cands_of))
        used = set()
        for r in idle:
            rows, opts = [], []
            for task, _, tf, role in cands_of:
                if role != r["role"] or task["task_id"] in used:
                    continue
                ep = self.endpoints(s, task, taken)
                if ep is None:
                    continue
                d = s.dist(r["pos"], s.pos(ep[0] or ep[1]))
                f = dict(tf, dist=d / 10.0, busy=0.0, eta=self.leg_s(d) / 60.0)
                rows.append([f[k] for k in FEATURES])
                opts.append((task, ep))
            if not opts:
                continue
            x = np.concatenate([np.asarray(rows, np.float32), np.repeat(g[None], len(rows), 0)], 1)
            if self.mode == "teacher":
                tid = teacher.get(r["id"])
                ids = [t["task_id"] for t, _ in opts]
                a = ids.index(tid) if tid in ids else (len(opts) if tid is None else None)
                if a is None:          # teacher's task not startable in this order: skip the label
                    continue
                logp = v = 0.0
            else:
                logits, v = forward_np(self.params, x, g)
                z = logits - logits.max()
                prob = np.exp(z) / np.exp(z).sum()
                a = int(np.argmax(prob)) if self.mode == "greedy" else int(self.rng.choice(len(prob), p=prob))
                logp = float(np.log(prob[a] + 1e-12))
            if self.record is not None:
                self.record.append({"t": s.t, "x": x, "g": g.copy(), "a": a, "logp": logp, "v": v})
            if a == len(opts):         # wait
                continue
            task, ep = opts[a]
            used.add(task["task_id"])
            taken.update(p for p in ep if p)
            out.append({"robot_id": r["id"], "task_id": task["task_id"], "action": "EXECUTE",
                        "source": ep[0], "destination": ep[1]})
        return out


class Scheduler(sched_verify.Scheduler, PPOAssign):
    """MRO: Scheduler -> sched_verify -> PPOAssign -> Assign -> sched_standin."""

    def __init__(self, cfg, params=None, mode="greedy", seed=0, record=None, teacher_w=None):
        super().__init__(cfg)
        self.params = params if params is not None or mode == "teacher" else load_params()
        self.mode = mode
        self.rng = np.random.default_rng(seed)
        self.record = record
        tw = teacher_w if teacher_w is not None else sched_learned.HEURISTIC
        self.teacher_w = [float(tw.get(f, 0.0)) for f in FEATURES] if isinstance(tw, dict) else list(tw)
        nav, per = cfg["nav"], cfg["perception"]
        self.timing = (nav["speed_mps"], 2.0 + per["look_s"] + nav["act_s"])
        self.duration = float(cfg["episode"]["duration_s"])
        self.name = f"ppo-{Path(os.environ.get('PPO_POLICY', 'policy')).stem}-{self.policy}"
