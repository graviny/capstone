"""Pairing that also values what a robot's camera will read on its way to the task (lite simulator).

When transport robots report the rack labels they drive past (LiteSim passive="report"), the pairing decides
which records get checked: the empty leg from a robot to its next task passes some rack slots and not others.
This scheduler adds that to the heuristic score of each idle robot-task pair:

    score = heuristic score (sched_learned.HEURISTIC) + lam * info / 10
    info  = sum over the rack slots visible along the empty leg of min(1, age / tau)

age is the time since a robot last confirmed the slot's record (WMS observed_t; never: since t = 0). Ten fully
stale slots on the way count as much as 10 m less travel at lam = 1. Only idle robots' pairs get the term, and
only each robot's top_k pairs by heuristic score (the rest cannot win at these weights; it bounds the cost).

    match="greedy":    best pairs first (sched_learned)
    match="hungarian": optimal pairing over idle robots (sched_learned_hungarian, ASSIGN_MATCH_ROWS=idle)

The route comes from the lite simulator (sim.leg_cells, sim.visible): set sched.sim before the run.
"""
import sched_learned
import sched_learned_hungarian

HEUR = [sched_learned.HEURISTIC.get(f, 0.0) for f in sched_learned.FEATURES]


class Info:
    lam, tau, top_k, sim = 1.0, 600.0, 8, None

    def info_value(self, s, a, b, rec):
        cells = self.sim.leg_cells({"from": tuple(a), "to": tuple(b)})
        seen, val = set(), 0.0
        for c in cells:
            for sid in self.sim.visible(c):
                if sid in seen:
                    continue
                seen.add(sid)
                ot = rec[sid].get("observed_t")
                val += min(1.0, (s.t - (ot if ot is not None else 0.0)) / self.tau)
        return val

    def score_pairs(self, s, taken, skip, idle, busy):
        cands, role_of = super().score_pairs(s, taken, skip, idle, busy)
        if self.sim is None or not self.lam or not idle:
            return cands, role_of
        rec, pos = s.records, {r["id"]: r["pos"] for r in idle}
        best = {}
        for k, (sc, task, rid, is_busy) in enumerate(cands):
            if not is_busy:
                best.setdefault(rid, []).append((sc, k))
        add, targets = {}, {}
        for rid, lst in best.items():
            for sc, k in sorted(lst, reverse=True)[:self.top_k]:
                task = cands[k][1]
                tid = task["task_id"]
                if tid not in targets:
                    ep = self.endpoints(s, task, taken)
                    targets[tid] = self.sim.slots[ep[0] or ep[1]]["approach"] if ep else None
                if targets[tid] is not None:
                    add[k] = self.lam * self.info_value(s, pos[rid], targets[tid], rec) / 10.0
        return [(c[0] + add.get(k, 0.0),) + tuple(c[1:]) for k, c in enumerate(cands)], role_of


class GreedyScheduler(Info, sched_learned.Scheduler):
    def __init__(self, cfg, lam=1.0, tau=600.0, weights=None):
        super().__init__(cfg, weights=weights or HEUR)
        self.lam, self.tau = lam, tau
        self.name = f"info-greedy-{lam:g}-{self.policy}"


class HungarianScheduler(Info, sched_learned_hungarian.Scheduler):
    def __init__(self, cfg, lam=1.0, tau=600.0, weights=None):
        super().__init__(cfg, weights=weights or HEUR)
        self.rows = "idle"
        self.lam, self.tau = lam, tau
        self.name = f"info-hungarian-{lam:g}-{self.policy}"
