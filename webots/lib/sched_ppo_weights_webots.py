"""Pure-Python (no numpy) greedy inference of sched_ppo_weights (r2: PPO outputs the linear weights), for Webots.

Same decisions as sched_ppo_weights in "greedy" mode: every period_s seconds w = base + mu(global state),
then sched_learned assigns with w. The global state is sched_ppo_webots' pure-Python copy of
sched_ppo.global_state. JSON from tools/train_ppo_weights.py --select (<name>_frozen.json).

    WES_MODULE=wes_runner WES_SCHEDULER=sched_ppo_weights_webots PPO_WEIGHTS_JSON=models/.../selection_frozen.json
"""
import json
import os
from pathlib import Path

import sched_learned
import sched_ppo_webots
from sched_ppo_webots import _lin, _tanh


class Scheduler(sched_learned.Scheduler):
    def __init__(self, cfg, model=None):
        path = Path(model or os.environ["PPO_WEIGHTS_JSON"])
        d = json.loads(path.read_text(encoding="utf-8"))
        assert d["features"] == list(sched_learned.FEATURES), "feature order differs from training"
        self.base, self.p, self.period_s = [float(x) for x in d["base"]], d["params"], float(d["period_s"])
        super().__init__(cfg, weights=list(self.base))
        self.duration = float(cfg["episode"]["duration_s"])
        self.next_t = -1.0
        self.weight_log = []
        self.name = f"ppow-{path.parent.name}-{path.stem}-{self.policy}"

    def decide_weights(self, s):
        g = sched_ppo_webots.PPOAssignPy.global_state(self, s, len(s.idle_robots()), len(self.candidate_tasks(s, set())))
        g = [float(x) for x in g]
        mu = _lin(_tanh(_lin(g, self.p["w1"], self.p["b1"])), self.p["w2"], self.p["b2"])
        self.w = [b + m for b, m in zip(self.base, mu)]
        self.weight_log.append((round(s.t, 1), [round(x, 4) for x in self.w]))

    def plan(self, s):
        if s.t >= self.next_t:
            self.decide_weights(s)
            self.next_t = s.t + self.period_s
        return super().plan(s)
