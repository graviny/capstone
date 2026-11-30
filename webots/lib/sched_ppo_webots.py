"""Pure-Python (no numpy) greedy inference of the sched_ppo policy, for Webots.

Webots runs controllers with /usr/bin/python3, which has no numpy. This module makes the
same greedy decisions as sched_ppo (mode "greedy") from a JSON export of the weights
(tools/export_ppo_json.py). Parity with sched_ppo is checked by tools/check_ppo_parity.py.

    WES_MODULE=wes_runner WES_SCHEDULER=sched_ppo_webots PPO_POLICY_JSON=models/.../best.json
"""
import json
import math
import os
from pathlib import Path

import sched_learned
import sched_verify

FEATURES = sched_learned.FEATURES


def _lin(x, w, b):
    # x: list[n_in], w: list[n_in][n_out], b: list[n_out]
    out = list(b)
    for xi, row in zip(x, w):
        if xi:
            for j, wij in enumerate(row):
                out[j] += xi * wij
    return out


def _tanh(v):
    return [math.tanh(a) for a in v]


def forward_py(p, rows, g):
    logits = []
    for x in rows:
        e = _tanh(_lin(_tanh(_lin(x, p["pi_w1"], p["pi_b1"])), p["pi_w2"], p["pi_b2"]))
        logits.append(_lin(e, p["pi_w3"], p["pi_b3"])[0])
    wait = _lin(_tanh(_lin(g, p["wait_w1"], p["wait_b1"])), p["wait_w2"], p["wait_b2"])[0]
    return logits + [wait]


class PPOAssignPy(sched_learned.Assign):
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
        vals = [s.t / self.duration, counts["PICK"] / 50.0, counts["PUTAWAY"] / 50.0, counts["VERIFY"] / 20.0,
                other / 20.0, n_idle / max(len(s.robots), 1),
                sum(1 for x in buf if s.records[x]["item"]) / max(len(buf), 1),
                min(max((cut - s.t) / 900.0, 0.0), 2.0) if cut is not None else 2.0,
                n_cand / 30.0, min(len(s.exceptions) / 10.0, 2.0)]
        return [float(_f32(v)) for v in vals]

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
                rows.append([float(_f32(f[k])) for k in FEATURES] + g)
                opts.append((task, ep))
            if not opts:
                continue
            logits = forward_py(self.params, rows, g)
            a = max(range(len(logits)), key=lambda i: logits[i])     # first max, like np.argmax
            self.decisions.append((s.t, r["id"], None if a == len(opts) else opts[a][0]["task_id"]))
            if a == len(opts):
                continue
            task, ep = opts[a]
            used.add(task["task_id"])
            taken.update(p for p in ep if p)
            out.append({"robot_id": r["id"], "task_id": task["task_id"], "action": "EXECUTE",
                        "source": ep[0], "destination": ep[1]})
        return out


def _f32(v):
    """Round to float32 like sched_ppo's np.float32 arrays (struct, no numpy)."""
    import struct
    return struct.unpack("f", struct.pack("f", v))[0]


class Scheduler(sched_verify.Scheduler, PPOAssignPy):
    def __init__(self, cfg, params=None):
        super().__init__(cfg)
        path = Path(os.environ.get("PPO_POLICY_JSON", ""))
        if params is None:
            if not path.is_file():
                raise FileNotFoundError(f"PPO policy json not found: {path} (set PPO_POLICY_JSON)")
            params = json.loads(path.read_text(encoding="utf-8"))["params"]
        self.params = params
        self.decisions = []
        nav, per = cfg["nav"], cfg["perception"]
        self.timing = (nav["speed_mps"], 2.0 + per["look_s"] + nav["act_s"])
        self.duration = float(cfg["episode"]["duration_s"])
        self.name = f"ppo-{path.parent.name}-{path.stem}-{self.policy}"
