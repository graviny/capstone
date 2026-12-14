"""Batch picking: a robot sent to a PICK takes up to `cap` PICKs in one trip (TRIP decision: it picks them all, then
drops each at its lane, nearest first; lib/lite_sim.py, lib/wms.py). Which PICKs go together:

    fcfs    the oldest startable PICKs (first come, first served)
    seed    the PICK the base policy chose is the seed; add the startable PICKs whose shelf is nearest to the shelves
            already in the trip (the seed algorithm of the order-batching literature)
    region  as seed, but PICKs for the seed's outbound region first (one lane area to drop at)
    acc     as seed, but a shelf whose record is unconfirmed (never confirmed, or changed since) counts risk_m metres
            farther: risky sources are left to single trips, so a wrong record breaks fewer trips
    order   PICKs of the seed's order first (an order leaves in one trip), then its outbound region, then the oldest

Options (probe v9):
    late=True   late lane binding: a trip's PICKs get no lane slot when the trip is sent (so a full lane does not
                stop a PICK from joining a trip, and lane slots are not held while the robot is still picking); when
                the robot reaches the drop stage it asks (DESTINATION_NEEDED) and gets one REROUTE per carton with a
                free lane slot of the carton's region, retried every step while the lanes are full.
    dual=True   putaway then pick (dual command): when a robot is sent on a PUTAWAY, the startable PICK whose shelf is
                nearest the putaway's destination is kept for it (hidden from the other robots); when the robot is free
                it starts its next trip from that PICK.
    xdock=True  cross-docking (probe v11): before the base policy plans, each carton waiting in the inbound buffer
                whose item has a PICK waiting goes straight to that PICK's lane with the nearest idle robot (EXECUTE of
                the PICK from the buffer slot) and its PUTAWAY is cancelled: one trip instead of two, and the buffer
                empties sooner. The trip can take more PICKs from the racks on the way.
    zones=Z     zone picking (probe v10): the rack rows are split into Z bands and robot i works band i % Z. A trip's
                PICKs come from shelves of the robot's band: the base policy's first PICK is moved to an in-band shelf
                of the same item, or swapped for the oldest PICK that has one; if none, the robot takes the base
                choice anyway (overflow), so a robot never waits for its band.

The base policy (H by default) decides everything else (which robot, putaways, checks). Picks are visited nearest
first from the robot. Lite simulator only (the Webots robots carry one carton).

    sched = Batch(base_scheduler, cfg, rule="seed", cap=3)

Stage (wrapper): where an idle robot waits. mode "stay": where it is (instead of driving home after 20 s); mode
"aisle": at the rack approach point with the most task starts within 4 m in the last 10 minutes, robots spread out.
"""
import math

from verify_deadline import _View

RULES = ("fcfs", "seed", "region", "acc", "order")


class _BView(_View):
    """_View that also keeps the hidden slots out of the lane slots the base policy is offered."""

    def lane_free_slot(self, region, exclude=()):
        return self._s.lane_free_slot(region, exclude=set(exclude) | self._slots)
ACTIVE = ("ASSIGNED", "IN_PROGRESS", "ON_HOLD")


class Batch:
    def __init__(self, base, cfg, rule="seed", cap=3, risk_m=5.0, late=False, dual=False, zones=0, xdock=False):
        if rule not in RULES:
            raise ValueError(f"rule: {rule}")
        self.base, self.rule, self.cap, self.risk_m = base, rule, int(cap), float(risk_m)
        self.late, self.dual, self.zones, self.xdock = bool(late), bool(dual), int(zones), bool(xdock)
        self.name = (f"batch-{rule}{self.cap}{'-late' if late else ''}{'-dual' if dual else ''}"
                     f"{f'-zone{self.zones}' if self.zones else ''}{'-xdock' if xdock else ''}-{base.name}")
        self.stats = {"trips": 0, "trip_picks": 0, "single_picks": 0, "lane_reroutes": 0, "chains": 0, "chain_used": 0,
                      "zone_moved": 0, "zone_swapped": 0, "zone_overflow": 0, "xdock": 0}
        self.zone_of_slot, self.zone_of_robot = {}, {}
        if self.zones:
            racks = [sl for sl in cfg["slots"] if sl["kind"] == "rack"]
            rows = sorted({round(sl["pos"][1], 2) for sl in racks})
            band = {y: min(self.zones - 1, k * self.zones // len(rows)) for k, y in enumerate(rows)}
            self.zone_of_slot = {sl["id"]: band[round(sl["pos"][1], 2)] for sl in racks}
            self.zone_of_robot = {r["id"]: i % self.zones for i, r in enumerate(
                [r for r in cfg["robots"] if r["role"] == "transport"])}
        self.need = {}            # task id -> robot id: trip cartons waiting for a lane slot (late)
        self.chain = {}           # robot id -> PICK task id kept for it (dual)

    def __getattr__(self, name):
        if name.startswith("__") or name == "base":     # copy.deepcopy probes dunders on an empty object
            raise AttributeError(name)
        return getattr(self.base, name)

    def on_event(self, ev, s):
        react = getattr(self.base, "on_event", None)
        out = list(react(ev, s) or []) if react else []
        if ev.get("type") == "DESTINATION_NEEDED":
            for tid in ev.get("task_ids") or []:
                self.need[tid] = ev.get("robot_id")
            out += self.assign_lanes(s, set())
        return out

    def assign_lanes(self, s, taken):
        out = []
        for tid, rid in list(self.need.items()):
            task = s.task(tid)
            if task is None or task["status"] not in ACTIVE or task.get("destination"):
                del self.need[tid]
                continue
            slot = s.lane_free_slot(task["region"], exclude=taken)
            if slot is None:
                continue                                  # lanes full: tried again next step
            taken.add(slot)
            out.append({"robot_id": rid, "task_id": tid, "action": "REROUTE", "destination": slot})
            self.stats["lane_reroutes"] += 1
        return out

    def risky(self, s, sid):
        r = s.records[sid]
        return r.get("observed_t") is None or r.get("updated_t", 0.0) > r["observed_t"]

    def plan(self, s):
        idle = {r["id"]: r for r in s.idle_robots()}
        kept = {pid for pid in self.chain.values()}
        pre, pre_r, pre_t, pre_s = self.cross_dock(s, idle) if self.xdock else ([], set(), set(), set())
        hide_r, hide_t = set(self.chain) | pre_r, kept | pre_t
        view = _BView(s, hide_r, hide_t, pre_s) if (hide_r or hide_t or pre_s) else s
        out = pre + list(self.base.plan(view))
        taken = {x for d in out for x in (d.get("source"), d.get("destination")) if x} | pre_s
        used = {d.get("task_id") for d in out}
        # dual: a robot back from its putaway starts from the PICK kept for it
        for rid, pid in list(self.chain.items()):
            if rid not in idle:
                continue
            del self.chain[rid]
            task = s.task(pid)
            if task is None or task["status"] not in ("PENDING", "FAILED") or pid in used:
                continue
            ep = self.base.endpoints(s, task, taken)      # with a lane slot, as H would send it
            if ep is None or not ep[0]:
                continue
            out.append({"robot_id": rid, "task_id": pid, "action": "EXECUTE", "source": ep[0], "destination": ep[1]})
            taken.update(x for x in ep if x)
            used.add(pid)
            self.stats["chain_used"] += 1
        if self.cap > 1:
            out = self.make_trips(s, out, idle, taken, used)
        if self.dual:
            self.keep_picks(s, out, taken, used)
        if self.late and self.need:
            out += self.assign_lanes(s, set(taken))
        return out

    def zone_source(self, s, item, zone, taken):
        """The item's recorded shelf in the zone nearest the outbound side, or None."""
        cands = [sid for sid in s.slots_with(item, exclude=taken) if self.zone_of_slot.get(sid) == zone]
        return min(cands, key=lambda sid: s.dist(s.pos(sid), s.out_xy)) if cands else None

    def cross_dock(self, s, idle):
        """Before the base policy: for each carton waiting in the inbound buffer (its PUTAWAY not started) whose item
        has a PICK waiting, send the nearest idle robot to take it straight to that PICK's lane (EXECUTE of the PICK
        from the buffer slot) and cancel the PUTAWAY. Such PICKs are not startable for the base policy (it takes
        stock from the racks only), so they would otherwise wait for the putaway. Returns the decisions and the
        robots, tasks and slots they use."""
        puts = {t["source"]: t for t in s.pending_tasks()
                if t["task_type"] == "PUTAWAY" and t.get("source") and s.slots[t["source"]]["kind"] == "buffer"}
        if not puts:
            return [], set(), set(), set()
        waiting = {}
        for t in s.pending_tasks():
            if t["task_type"] == "PICK":
                waiting.setdefault(t["item_id"], []).append(t)
        free = dict(idle)
        out, robots, tasks, slots = [], set(), set(), set()
        for sid, put in sorted(puts.items(), key=lambda kv: kv[1]["created_t"]):
            item = s.records[sid]["item"]
            if not free or item != put["item_id"] or not waiting.get(item) or s.records[sid]["reserved_by"]:
                continue
            pick = waiting[item][0]
            lane = s.lane_free_slot(pick["region"], exclude=slots)
            if lane is None:
                continue
            waiting[item].pop(0)
            rid = min(free, key=lambda r: (s.dist(free[r]["pos"], s.pos(sid)), r))
            del free[rid]
            out.append({"robot_id": rid, "task_id": pick["task_id"], "action": "EXECUTE", "source": sid,
                        "destination": lane})
            out.append({"robot_id": None, "task_id": put["task_id"], "action": "CANCEL"})
            robots.add(rid)
            tasks.update((pick["task_id"], put["task_id"]))
            slots.update((sid, lane))
            if put.get("destination"):
                slots.add(put["destination"])
            self.stats["xdock"] += 1
        return out, robots, tasks, slots

    def endpoints_of(self, s, task, taken, zone=None):
        """(source, lane slot) of a PICK; with late lane binding the lane slot may be None; with a zone, the source is
        a shelf of that zone (None if the item has none there)."""
        if zone is not None:
            src = self.zone_source(s, task["item_id"], zone, taken)
            if src is None:
                return None
            if self.late:
                return (src, None)
            dst = s.lane_free_slot(task["region"], exclude=taken)
            return (src, dst) if dst else None
        if self.late:
            src = self.base.source_of(s, task["item_id"], exclude=taken)
            return (src, None) if src else None
        ep = self.base.endpoints(s, task, taken)
        return ep if ep and ep[0] else None

    def make_trips(self, s, out, idle, taken, used):
        pool = None
        for i, d in enumerate(list(out)):
            if d.get("action") != "EXECUTE" or d.get("robot_id") not in idle:
                continue
            seed = s.task(d["task_id"])
            if seed is None or seed["task_type"] != "PICK" or not d.get("source"):
                continue
            zone = self.zone_of_robot.get(d["robot_id"]) if self.zones else None
            if zone is not None and self.zone_of_slot.get(d["source"]) != zone:
                d, seed = self.zone_seed(s, d, seed, zone, taken, used, out, i)
                if self.zone_of_slot.get(d["source"]) != zone:
                    zone = None                           # overflow: this trip works where the base choice is
            if pool is None:
                if self.late:
                    # PICKs whose carton is on a shelf now (lane slots do not matter yet), oldest first, 30 at most
                    pool = []
                    for t in s.pending_tasks():
                        if t["task_type"] == "PICK" and t["task_id"] not in used and \
                                self.base.source_of(s, t["item_id"], exclude=taken):
                            pool.append(t)
                            if len(pool) >= 30:
                                break
                else:
                    pool = [t for t in self.base.candidate_tasks(s, taken) if t["task_type"] == "PICK"]
            dst0 = None if self.late else d["destination"]
            if self.late and d.get("destination"):
                taken.discard(d["destination"])           # the seed's lane slot is chosen at the lanes too
            legs = [(seed, d["source"], dst0)]
            while len(legs) < self.cap:
                best = None
                for t in pool:
                    if t["task_id"] in used or any(t["task_id"] == x[0]["task_id"] for x in legs):
                        continue
                    ep = self.endpoints_of(s, t, taken, zone)
                    if ep is None:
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
                if self.late and d.get("destination"):
                    taken.add(d["destination"])          # stays a single EXECUTE with its lane slot
                self.stats["single_picks"] += 1
                continue
            here, order, rest = tuple(idle[d["robot_id"]]["pos"]), [], list(legs)
            while rest:
                k = min(range(len(rest)), key=lambda j: math.dist(here, s.pos(rest[j][1])))
                order.append(rest.pop(k))
                here = s.pos(order[-1][1])
            out[i] = {"robot_id": d["robot_id"], "task_id": seed["task_id"], "action": "TRIP",
                      "tasks": [{"task_id": t["task_id"], "source": src, "destination": dst} for t, src, dst in order]}
            if self.late:
                out[i]["late_lane"] = True
            self.stats["trips"] += 1
            self.stats["trip_picks"] += len(order)
        return out

    def zone_seed(self, s, d, seed, zone, taken, used, out, i):
        """Move the base policy's first PICK into the robot's zone: the same item from an in-zone shelf, or else the
        oldest startable PICK with an in-zone shelf. Returns the (possibly new) decision and its task."""
        own = {d.get("source"), d.get("destination")} - {None}
        free = taken - own
        ep = self.endpoints_of(s, seed, free, zone)
        if ep is not None:
            nd = {**d, "source": ep[0], "destination": ep[1] if ep[1] else d.get("destination")}
            self.stats["zone_moved"] += 1
        else:
            nd = None
            for t in self.base.candidate_tasks(s, free):
                if t["task_type"] != "PICK" or t["task_id"] in used:
                    continue
                ep = self.endpoints_of(s, t, free, zone)
                if ep is not None:
                    used.add(t["task_id"])
                    nd = {"robot_id": d["robot_id"], "task_id": t["task_id"], "action": "EXECUTE", "source": ep[0],
                          "destination": ep[1] if ep[1] else d.get("destination")}
                    seed = t
                    self.stats["zone_swapped"] += 1
                    break
            if nd is None:
                self.stats["zone_overflow"] += 1
                return d, seed
        taken.difference_update(own)
        taken.update(x for x in (nd["source"], nd["destination"]) if x)
        out[i] = nd
        return nd, seed

    def keep_picks(self, s, out, taken, used):
        """dual: for each robot sent on a PUTAWAY now, keep the startable PICK nearest the putaway's destination."""
        for d in out:
            if d.get("action") != "EXECUTE" or d.get("robot_id") in self.chain or not d.get("destination"):
                continue
            task = s.task(d["task_id"])
            if task is None or task["task_type"] != "PUTAWAY":
                continue
            at, best = s.pos(d["destination"]), None
            kept = set(self.chain.values())
            for t in s.pending_tasks():
                if t["task_type"] != "PICK" or t["task_id"] in used or t["task_id"] in kept:
                    continue
                src = self.base.source_of(s, t["item_id"], exclude=taken)
                if src is None:
                    continue
                dist = s.dist(at, s.pos(src))
                if best is None or dist < best[0]:
                    best = (dist, t["task_id"])
            if best is not None:
                self.chain[d["robot_id"]] = best[1]
                self.stats["chains"] += 1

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
        if self.rule == "order":
            same = 0 if t.get("order") is not None and t.get("order") == seed.get("order") else \
                1 if t.get("region") == seed.get("region") else 2
            return (same, t["created_t"], near)
        return (near,)


class Stage:
    """Where an idle transport robot waits (MOVE decisions; lib/lite_sim.py keeps it there instead of parking)."""

    def __init__(self, sched, cfg, mode="stay", after_s=3.0, window_s=600.0, near_m=4.0):
        if mode not in ("stay", "aisle"):
            raise ValueError(f"mode: {mode}")
        self.sched, self.mode, self.after_s, self.window_s, self.near_m = sched, mode, after_s, window_s, near_m
        self.transport = {r["id"] for r in cfg["robots"] if r["role"] == "transport"}
        self.points = []
        seen = set()
        for sl in cfg["slots"]:
            if sl["kind"] == "rack":
                p = (round(sl["approach"][0] / 2.0) * 2.0, round(sl["approach"][1], 1))   # one point every ~2 m
                if p not in seen:
                    seen.add(p)
                    self.points.append(tuple(sl["approach"]))
        self.idle_from, self.sent, self.starts = {}, {}, []
        self.name = f"stage-{mode}-{sched.name}"
        self.stats = {"moves": 0}

    def __getattr__(self, name):
        if name.startswith("__") or name == "sched":
            raise AttributeError(name)
        return getattr(self.sched, name)

    def on_event(self, ev, s):
        react = getattr(self.sched, "on_event", None)
        return react(ev, s) if react else None

    def plan(self, s):
        out = list(self.sched.plan(s))
        t = s.t
        for d in out:
            legs = d.get("tasks") or ([d] if d.get("action") == "EXECUTE" else [])
            for leg in legs:
                sid = leg.get("source") or leg.get("destination")
                if sid:
                    self.starts.append((t, tuple(s.pos(sid))))
        self.starts = [x for x in self.starts if t - x[0] <= self.window_s]
        used = {d.get("robot_id") for d in out}
        idle = [r for r in s.idle_robots() if r["id"] in self.transport and r["id"] not in used]
        ids = {r["id"] for r in idle}
        for dct in (self.idle_from, self.sent):
            for rid in [k for k in dct if k not in ids]:
                del dct[rid]
        for r in sorted(idle, key=lambda r: r["id"]):
            rid = r["id"]
            self.idle_from.setdefault(rid, t)
            if rid in self.sent or t - self.idle_from[rid] < self.after_s:
                continue
            target = tuple(r["pos"]) if self.mode == "stay" else self.busiest(set(self.sent.values()))
            if target is None:
                continue
            out.append({"robot_id": rid, "task_id": None, "action": "MOVE", "target": [target[0], target[1]]})
            self.sent[rid] = target
            self.stats["moves"] += 1
        return out

    def busiest(self, taken):
        best = None
        for p in self.points:
            demand = sum(1 for _, q in self.starts if math.dist(p, q) <= self.near_m)
            crowd = sum(1 for q in taken if math.dist(p, q) <= self.near_m)
            score = demand - 3.0 * crowd
            if best is None or score > best[0]:
                best = (score, p)
        return best[1] if best else None
