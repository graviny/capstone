"""Idle patrol: an idle transport robot drives past rack slots whose records have not been confirmed for long.

With passive label reads, a slot's record is checked whenever a robot drives past it. Slots on rarely used
aisles can go 8-16 minutes without a read, and wrong records wait there. This wrapper sends an idle robot
(no task for `after_s`) on a short drive (MOVE, at most `max_m` of path) whose route passes the most stale
slots per metre. A task takes the robot over at once (the simulator drops the MOVE), so the cost is only
where the robot is when the next task comes.

    value of a route = sum over the rack slots visible along it of min(1, age / tau)
    age              = time since the WMS last had the slot confirmed (observed_t; never: since t = 0)
    score            = value / (path m + 2);   a MOVE is sent only if value >= min_value

Slots another robot is already patrolling past, and slots of active tasks, are not counted. Routes and
visibility come from the lite simulator (sim.leg_cells, sim.visible, sim.path_m): set .sim before the run.

    sched = Patrol(inner_scheduler, cfg, after_s=5, max_m=8)
"""
import math


class Patrol:
    def __init__(self, sched, cfg, after_s=5.0, max_m=8.0, tau=600.0, min_value=2.0, recheck_s=5.0):
        self.sched, self.sim = sched, None
        self.after_s, self.max_m, self.tau = float(after_s), float(max_m), float(tau)
        self.min_value, self.recheck_s = float(min_value), float(recheck_s)
        base = cfg["nav"]["speed_mps"]
        self.speed = {r["id"]: float(r.get("speed_mps", base)) for r in cfg["robots"]}
        self.transport = {r["id"] for r in cfg["robots"] if r["role"] == "transport"}
        self.points = None
        self.going = {}           # robot -> (target, give up at, slots its route passes)
        self.idle_from, self.next_try = {}, {}
        self.stats = {"moves": 0, "planned_m": 0.0, "planned_value": 0.0, "no_route": 0}

    def __getattr__(self, name):
        if name.startswith("__") or name == "sched":   # copy.deepcopy probes dunders on an empty object
            raise AttributeError(name)
        return getattr(self.sched, name)

    def _points(self):
        if self.points is None:
            seen, pts = set(), []
            for sid in self.sim.rack_ids:
                p = tuple(self.sim.slots[sid]["approach"])
                key = (round(p[0], 1), round(p[1], 1))
                if key not in seen:
                    seen.add(key)
                    pts.append(p)
            self.points = pts
        return self.points

    def route_value(self, s, a, b, skip):
        seen, val = set(), 0.0
        for c in self.sim.leg_cells({"from": tuple(a), "to": tuple(b)}):
            for sid in self.sim.visible(c):
                if sid in seen or sid in skip:
                    continue
                seen.add(sid)
                rec = s.records[sid]
                if rec["reserved_by"] is not None:
                    continue
                ot = rec.get("observed_t")
                val += min(1.0, (s.t - (ot if ot is not None else 0.0)) / self.tau)
        return val, seen

    def best(self, s, pos, claimed):
        best = None
        for p in self._points():
            d = math.dist(pos, p)
            if d < 1.0 or d > self.max_m:
                continue
            m = self.sim.path_m(pos, p)
            if m > self.max_m:
                continue
            val, seen = self.route_value(s, pos, p, claimed)
            if val < self.min_value:
                continue
            score = val / (m + 2.0)
            if best is None or score > best[0]:
                best = (score, p, m, val, seen)
        return best

    def plan(self, s):
        out = self.sched.plan(s)
        if self.sim is None:
            return out
        t = s.t
        used = {d.get("robot_id") for d in out}
        idle = [r for r in s.idle_robots() if r["id"] in self.transport and r["id"] not in used]
        ids = {r["id"] for r in idle}
        for d in (self.going, self.idle_from):
            for rid in [k for k in d if k not in ids]:
                del d[rid]
        for r in sorted(idle, key=lambda r: r["id"]):
            rid, pos = r["id"], tuple(r["pos"])
            self.idle_from.setdefault(rid, t)
            g = self.going.get(rid)
            if g is not None:
                if t < g[1] and math.dist(pos, g[0]) > 0.3:
                    continue                                   # still on its way
                del self.going[rid]
            if t - self.idle_from[rid] < self.after_s or t < self.next_try.get(rid, 0.0):
                continue
            claimed = set().union(*(g[2] for g in self.going.values())) if self.going else set()
            b = self.best(s, pos, claimed)
            if b is None:
                self.stats["no_route"] += 1
                self.next_try[rid] = t + self.recheck_s
                continue
            _, target, m, val, seen = b
            out.append({"robot_id": rid, "task_id": None, "action": "MOVE", "target": [target[0], target[1]]})
            self.going[rid] = (target, t + 2.0 * m / self.speed[rid] + 15.0, seen)
            self.stats["moves"] += 1
            self.stats["planned_m"] += m
            self.stats["planned_value"] += val
        return out
