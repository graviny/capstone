"""Batch picking: a robot sent to a PICK takes up to `cap` PICKs in one trip (TRIP decision: it picks them all, then
drops each at its lane, nearest first; lib/lite_sim.py, lib/wms.py). Which PICKs go together:

    fcfs    the oldest startable PICKs (first come, first served)
    seed    the PICK the base policy chose is the seed; add the startable PICKs whose shelf is nearest to the shelves
            already in the trip (the seed algorithm of the order-batching literature)
    region  as seed, but PICKs for the seed's outbound region first (one lane area to drop at)
    acc     as seed, but a shelf whose record is unconfirmed (never confirmed, or changed since) counts risk_m metres
            farther: risky sources are left to single trips, so a wrong record breaks fewer trips

The base policy (H by default) decides everything else (which robot, putaways, checks). Picks are visited nearest
first from the robot. Lite simulator only (the Webots robots carry one carton).

    sched = Batch(base_scheduler, cfg, rule="seed", cap=3)
"""
import math

RULES = ("fcfs", "seed", "region", "acc")


class Batch:
    def __init__(self, base, cfg, rule="seed", cap=3, risk_m=5.0):
        if rule not in RULES:
            raise ValueError(f"rule: {rule}")
        self.base, self.rule, self.cap, self.risk_m = base, rule, int(cap), float(risk_m)
        self.name = f"batch-{rule}{self.cap}-{base.name}"
        self.stats = {"trips": 0, "trip_picks": 0, "single_picks": 0}

    def __getattr__(self, name):
        if name.startswith("__") or name == "base":     # copy.deepcopy probes dunders on an empty object
            raise AttributeError(name)
        return getattr(self.base, name)

    def on_event(self, ev, s):
        react = getattr(self.base, "on_event", None)
        return react(ev, s) if react else None

    def risky(self, s, sid):
        r = s.records[sid]
        return r.get("observed_t") is None or r.get("updated_t", 0.0) > r["observed_t"]

    def plan(self, s):
        out = self.base.plan(s)
        if self.cap <= 1:
            return out
        idle = {r["id"]: r for r in s.idle_robots()}
        taken = {x for d in out for x in (d.get("source"), d.get("destination")) if x}
        used = {d.get("task_id") for d in out}
        pool = None
        for i, d in enumerate(out):
            if d.get("action") != "EXECUTE" or d.get("robot_id") not in idle:
                continue
            seed = s.task(d["task_id"])
            if seed is None or seed["task_type"] != "PICK" or not d.get("source"):
                continue
            if pool is None:
                pool = [t for t in self.base.candidate_tasks(s, taken) if t["task_type"] == "PICK"]
            legs = [(seed, d["source"], d["destination"])]
            while len(legs) < self.cap:
                best = None
                for t in pool:
                    if t["task_id"] in used or any(t["task_id"] == x[0]["task_id"] for x in legs):
                        continue
                    ep = self.base.endpoints(s, t, taken)
                    if ep is None or not ep[0]:
                        continue
                    key = self.key(s, seed, legs, t, ep)
                    if key is not None and (best is None or key < best[0]):
                        best = (key, t, ep)
                if best is None:
                    break
                _, t, ep = best
                legs.append((t, ep[0], ep[1]))
                taken.update(x for x in ep if x)
                used.add(t["task_id"])
            if len(legs) == 1:
                self.stats["single_picks"] += 1
                continue
            # visit the shelves nearest first from the robot
            here, order, rest = tuple(idle[d["robot_id"]]["pos"]), [], list(legs)
            while rest:
                k = min(range(len(rest)), key=lambda j: math.dist(here, s.pos(rest[j][1])))
                order.append(rest.pop(k))
                here = s.pos(order[-1][1])
            out[i] = {"robot_id": d["robot_id"], "task_id": seed["task_id"], "action": "TRIP",
                      "tasks": [{"task_id": t["task_id"], "source": src, "destination": dst} for t, src, dst in order]}
            self.stats["trips"] += 1
            self.stats["trip_picks"] += len(order)
        return out

    def key(self, s, seed, legs, t, ep):
        """Lower is better; None: not in this trip."""
        src = ep[0]
        near = min(s.dist(s.pos(src), s.pos(x[1])) for x in legs)
        if self.rule == "fcfs":
            return (t["created_t"], near)
        if self.rule == "region":
            return (0 if t.get("region") == seed.get("region") else 1, near)
        if self.rule == "acc":
            return (near + (self.risk_m if self.risky(s, src) else 0.0),)
        return (near,)
