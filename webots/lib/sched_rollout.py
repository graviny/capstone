"""Lookahead dispatch (rollout): before a robot is sent, try the base policy's choice and the next nearest tasks for
that robot, simulate each a short while ahead with the lite simulator, and keep the one that ends best.

    sched = Rollout(base_scheduler, cfg, mode="belief", k=3, horizon_s=120)     # set sched.sim = the LiteSim

Each step where the base policy sends an idle robot to a task, the options are: the base decision, and the same step
with that robot sent instead to one of the k-1 nearest other startable tasks (lib/sched_distil.options). Every option
is applied to a copy of the run (LiteSim.fork), which then runs horizon_s seconds with the base policy deciding
everything else. Score of an option:

    PICK units processed + w_put x PUTAWAY / RELOCATE tasks completed, within the horizon   - w_wrong x wrong rack records at its end

mode "belief": the copy's shelves are made to match the WMS records first (LiteSim.believe): the lookahead uses only
    what the WES knows, as a real system could. w_wrong is not used (the copy has no wrong records).
mode "oracle": the copy keeps the true shelves: an upper bound of what looking ahead could gain with a perfect model of
    the warehouse, record errors included. Not a method a real WES can run.

log=True keeps, for every step it looked ahead, the options' features (lib/sched_distil.DFEATURES) and values in
self.records: the training data of the distilled score (tools/distil_rollout.py).
A step's other decisions, and the verify deadline's, are the base policy's. Ties keep the base decision.
"""
import time

import sched_distil


class Rollout:
    def __init__(self, base, cfg, mode="belief", k=3, horizon_s=120.0, w_put=0.5, w_wrong=0.0, log=False):
        if mode not in ("belief", "oracle"):
            raise ValueError(f"mode: {mode}")
        self.base, self.mode, self.k, self.horizon_s = base, mode, int(k), float(horizon_s)
        self.w_put, self.w_wrong, self.log = float(w_put), float(w_wrong), bool(log)
        self.sim, self.inside = None, False
        self.name = f"rollout-{mode}-{base.name}"
        self.stats = {"steps": 0, "rolled": 0, "changed": 0, "rollouts": 0, "wall_s": 0.0}
        self.records = []

    def __getattr__(self, name):
        if name.startswith("__") or name == "base":     # copy.deepcopy probes dunders on an empty object
            raise AttributeError(name)
        return getattr(self.base, name)

    def on_event(self, ev, s):
        react = getattr(self.base, "on_event", None)
        return react(ev, s) if react else None

    def plan(self, s):
        out = self.base.plan(s)
        if self.inside or self.sim is None:
            return out
        got = sched_distil.options(self.base, s, out, self.k)
        if got is None:
            return out
        self.stats["steps"] += 1
        _, robot, opts = got
        if len(opts) == 1:
            return out
        t0 = time.time()
        vals = [self.value(o[0]) for o in opts]
        self.stats["rolled"] += 1
        self.stats["rollouts"] += len(opts)
        self.stats["wall_s"] += time.time() - t0
        if self.log:
            self.records.append({"t": round(s.t, 1), "v": vals,
                                 "x": sched_distil.option_features(self.base, self.sim, s, robot, opts)})
        best = 0
        for i, v in enumerate(vals):
            if v > vals[best] + 1e-9:
                best = i
        if best:
            self.stats["changed"] += 1
        return opts[best][0]

    def value(self, decisions):
        keep, self.records = self.records, []         # not copied into every lookahead
        try:
            c, memo = self.sim.fork()
        finally:
            self.records = keep
        twin = memo.get(id(self))
        if twin is not None:
            twin.inside = True                        # the copy's decisions are the base policy's
            twin.records = []
        if self.mode == "belief":
            c.believe()
        got = {"pick": 0, "put": 0}

        def sink(ev):
            if ev.get("type") != "TASK_COMPLETED":
                return
            if ev.get("task_type") == "PICK":
                got["pick"] += ev.get("expected_item_id") == ev.get("item_id")
            elif ev.get("task_type") in ("PUTAWAY", "RELOCATE"):
                got["put"] += 1

        c.event_sink = sink
        t = c.t
        c.wes._accept(decisions)
        ds, c.wes.out = c.wes.out, []
        c.apply_decisions(ds, t)
        end = t + self.horizon_s
        while c.t + 1e-9 < end:
            c.step()
        v = got["pick"] + self.w_put * got["put"]
        if self.mode == "oracle" and self.w_wrong:
            v -= self.w_wrong * c.wrong_now()
        return v
