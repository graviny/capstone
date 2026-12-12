"""Deliberately weak pairings, to measure how much room the assignment has in a scenario (headroom check).
Same frame as sched_hungarian (candidates, endpoints, VERIFY, exceptions); only the pairing cost changes:
  BAD_PAIRING=random   (default) random cost, seeded by the scenario seed
  BAD_PAIRING=farthest  idle robots are paired to maximise total robot-to-task distance

    WES_MODULE=wes_runner WES_SCHEDULER=sched_bad BAD_PAIRING=farthest VERIFY_POLICY=event
"""
import os
import random

from scipy.optimize import linear_sum_assignment

import sched_hungarian


class Scheduler(sched_hungarian.Scheduler):
    def __init__(self, cfg):
        super().__init__(cfg)
        self.mode = os.environ.get("BAD_PAIRING", "random")
        if self.mode not in ("random", "farthest"):
            raise SystemExit(f"BAD_PAIRING={self.mode}: use random or farthest")
        self.rng = random.Random(cfg.get("seed", 0))
        self.name = f"bad-{self.mode}-{self.policy}"

    def cost(self, s, r, ep):
        return self.rng.random() if self.mode == "random" else -s.dist(r["pos"], s.pos(ep[0] or ep[1]))

    def plan(self, s):   # sched_hungarian.Hungarian.plan with self.cost as the pairing cost
        out, taken = self.reroute_waiting(s)
        idle = s.idle_robots()
        tasks = [(t, ep) for t in self.candidate_tasks(s, taken) for ep in [self.endpoints(s, t, taken)] if ep]
        pairs = []
        for role in {r["role"] for r in idle}:
            rs = [r for r in idle if r["role"] == role]
            ts = [(t, ep) for t, ep in tasks
                  if ("patrol" if t["task_type"] == "VERIFY" and self.has_patrol else "transport") == role]
            if not rs or not ts:
                continue
            cost = [[self.cost(s, r, ep) for _, ep in ts] for r in rs]
            for i, j in zip(*linear_sum_assignment(cost)):
                pairs.append((cost[i][j], rs[i]["id"], ts[j][0]))
        for _, rid, task in sorted(pairs, key=lambda p: p[0]):
            ep = self.endpoints(s, task, taken)
            if ep is None:
                continue
            taken.update(x for x in ep if x)
            out.append({"robot_id": rid, "task_id": task["task_id"], "action": "EXECUTE",
                        "source": ep[0], "destination": ep[1]})
        return out
