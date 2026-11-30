"""Hungarian-CEM: the learned pair scores of sched_learned, paired by an optimal matching instead of
greedily. sched_learned scores every task-robot pair (w . features, idle and busy robots); here, per
role (transport / patrol), the score table robots x candidate tasks is solved with
scipy linear_sum_assignment(maximize=True). Only tasks matched to idle robots are sent (EXECUTE); a
task matched to a busy robot waits, as when a busy robot wins in sched_learned. Candidate window,
endpoints, rerouting, VERIFY policy and exceptions are sched_learned's, so only the pairing differs.

    WES_MODULE=wes_runner WES_SCHEDULER=sched_learned_hungarian ASSIGN_WEIGHTS=models/... VERIFY_POLICY=event

ASSIGN_MATCH_ROWS=all (default): rows are idle + busy robots; idle: idle robots only (the rows of
sched_hungarian). Weights must be trained with train_assign.py --assign hungarian. ASSIGN_COMMIT and
load-adaptive weights (w_high / w_low) are not supported.

match_stats (in summary.json wes_stats): steps, steps with >= 2 idle robots and >= 2 candidate tasks,
and how many of those the greedy decision (computed with the same scores, not run) would differ.
"""
import os

from scipy.optimize import linear_sum_assignment

import sched_learned

NO_PAIR = -1e9   # table entry for a robot-task pair that has no score (never chosen)


class Scheduler(sched_learned.Scheduler):

    def __init__(self, cfg, weights=None):
        super().__init__(cfg, weights=weights)
        if self.commit:
            raise SystemExit("sched_learned_hungarian: ASSIGN_COMMIT is not supported")
        self.rows = os.environ.get("ASSIGN_MATCH_ROWS", "all")
        if self.rows not in ("all", "idle"):
            raise SystemExit(f"ASSIGN_MATCH_ROWS={self.rows}: use all or idle")
        self.name = "learned-hungarian" + self.name[len("learned"):] if self.name.startswith("learned") \
            else f"learned-hungarian-{self.policy}"
        if self.rows == "idle":
            self.name += "-idlerows"
        self.match_stats = {"steps": 0, "multi_steps": 0, "differs_from_greedy": 0}

    def plan(self, s):
        if self.w_high is not None:
            raise SystemExit("sched_learned_hungarian: load-adaptive weights are not supported")
        return super().plan(s)

    def match(self, s, cands, role_of, idle, taken, out, res):
        if self.rows == "idle":
            cands = [c for c in cands if not c[3]]
        greedy = []
        sched_learned.Assign.match(self, s, cands, role_of, idle, set(taken), greedy, {})   # count only
        start = len(out)
        pairs = []
        for role in set(role_of.values()):
            cs = [c for c in cands if role_of[c[1]["task_id"]] == role]
            rids = list(dict.fromkeys(c[2] for c in cs))
            tids = list(dict.fromkeys(c[1]["task_id"] for c in cs))
            if not rids or not tids:
                continue
            table = [[NO_PAIR] * len(tids) for _ in rids]
            at = {}
            for c in cs:
                i, j = rids.index(c[2]), tids.index(c[1]["task_id"])
                table[i][j] = c[0]
                at[i, j] = c
            for i, j in zip(*linear_sum_assignment(table, maximize=True)):
                if (i, j) in at:
                    pairs.append(at[i, j])
        for _, task, rid, is_busy in sorted(pairs, key=lambda c: -c[0]):
            if is_busy:
                continue                               # the task waits for that busy robot
            ep = self.endpoints(s, task, taken)        # two picks may want the same lane slot or source
            if ep is None:
                continue
            taken.update(x for x in ep if x)
            out.append({"robot_id": rid, "task_id": task["task_id"], "action": "EXECUTE",
                        "source": ep[0], "destination": ep[1]})
        st = self.match_stats
        st["steps"] += 1
        if len({c[2] for c in cands if not c[3]}) >= 2 and len({c[1]["task_id"] for c in cands}) >= 2:
            st["multi_steps"] += 1
            key = lambda ds: {(d["robot_id"], d["task_id"]) for d in ds}  # noqa: E731
            st["differs_from_greedy"] += key(out[start:]) != key(greedy)
