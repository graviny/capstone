"""The two supply baselines of tools/bound_study.py for Webots (WES_SCHEDULER=sched_supply_webots).

    SUPPLY_POLICY=A  the paper's CEM score, greedy (sched_supply.LearnedFlow, weights from ASSIGN_WEIGHTS)
    SUPPLY_POLICY=B  Hungarian (sched_supply.Scheduler); passive reads come from the scenario (passive_reads)
    SUPPLY_POLICY=T  team default WES (sched_verify.Scheduler), bound_study's "team" policy

Both wrapped in the enforced 600 s verify deadline, as bound_study does for a variant with verify_deadline_s.
VERIFY_POLICY=event as in bound_study.
"""
import os

import sched_learned
import sched_supply
import sched_verify
from verify_deadline import Deadline


class Scheduler(Deadline):
    def __init__(self, cfg):
        policy = os.environ.get("SUPPLY_POLICY", "")
        if policy == "A":
            w, trained = sched_learned.load_weights()
            if not trained:
                raise RuntimeError("SUPPLY_POLICY=A needs ASSIGN_WEIGHTS")
            inner = sched_supply.LearnedFlow(cfg, w)
        elif policy == "B":
            inner = sched_supply.Scheduler(cfg)
        elif policy == "T":
            inner = sched_verify.Scheduler(cfg)
        else:
            raise RuntimeError(f"SUPPLY_POLICY: {policy!r} (A, B or T)")
        super().__init__(inner, float(os.environ.get("VERIFY_DEADLINE_S", 600)), enforce=True)
        self.name = f"supply{policy}"
