"""Lightweight simulator: the Webots warehouse without physics, for fast runs (RL training,
parameter sweeps). It reads the same scenario.json, drives the same WES interface
(on_event / decide / record_snapshot / stats) with the same events and decisions, and writes
the same summary.json fields. So a scheduler trained or tuned here runs unchanged in Webots
(WES_MODULE=wes_runner WES_SCHEDULER=<module>), which is where results are checked.

What is the same as Webots (controllers/supervisor + agent): orders, inbound trucks and belt,
outbound docks and cutoffs, the robot's task phases (go, look, pick, go, look, place) and its
reports. Record errors include those written into the scenario at t=0
(initial_record_errors, tools/add_record_errors.py) and optional WMS-only record slips
after placement (record_slip_p). A robot physically placing a carton in a different
slot from its assigned destination is not modelled.

What is simpler:
  robots   no wheels, no collision avoidance: a leg takes path length / speed * slowdown
           + leg_s + yield_s per robot on the move that has the right of way over this one
           (nav.traffic_priority: by task or by id, as agent.py). leg_s stands for turning,
           yield_s for giving way; calibrated against 47 Webots runs: slowdown 1.0, leg_s 2,
           yield_s 1 (docs/lite_sim.md). Mixed fleets: a robot's own "speed_mps" and "size" in
           scenario robots[] (default nav.speed_mps, 1); giving way to a robot costs yield_s * its size.
  MOVE     a decision without a task (lib/patrol.py): an idle robot drives to a point and stays;
           a task takes it over at once
  time     fixed steps of dt (0.5 s); a robot's phase still ends at its exact time
  looking  a robot always reads the label (no UNREADABLE)
  shortcut: the patrol idle sweep is not modelled (off by default).

Optional measurements (off by default, results unchanged when off):
  passive="measure"  every robot's camera reads the rack labels it drives past (within read_m, same
                     aisle side, as agent.visible), along the grid path of each leg; only counted
                     (coverage, and how soon a wrong record would have been seen), nothing reported.
  passive="report"   the same reads are reported to the WES as OBSERVATION_RESULT (source "passive"),
                     so the WMS corrects the records (slots of active tasks are skipped).
  passive_side="left" reads only the side the camera faces (left of the driving direction, as agent.py's
                     camera yaw); read_fail_p: share of reads that fail (nothing reported, not counted).
  Always: travel split into loaded / to a task / parking (m and s), and how long wrong rack records
  stay wrong until fixed (sampled every STATS_PERIOD_S).

Usage (from webots/):
  python lib/lite_sim.py [--scheduler sched_verify --policy event] [--duration 3600]
                         [--seeds 0 1 2] [--slowdown 1.0 --leg-s 2 --yield-s 1]
In code (e.g. an RL scheduler):
  from lite_sim import LiteSim
  summary = LiteSim(cfg, wes).run()        # wes: wes_runner.WES(cfg, scheduler, log_dir)
"""
import argparse
import copy
from array import array
import heapq
import importlib
import json
import math
import os
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
from nav import NEIGHBORS, GridMap  # noqa: E402
import look_rule  # noqa: E402
from record_quality import RecordQuality
from research_metrics import FlowMetrics, order_metrics, task_metrics

STATS_PERIOD_S = 10.0
IDLE_PARK_S = 20.0                 # agent.py: an idle robot drives home after this long
TRAVEL_KINDS = ("loaded", "to_task", "park", "patrol")   # patrol: MOVE legs (lib/patrol.py)
NO_TASK = [2, 9, 1e9]              # agent.py: right-of-way key of a robot without a task


def distance_field(grid, goal):
    """Grid steps from every reachable cell to goal (Dijkstra; same moves as GridMap.plan)."""
    occ, nx, ny = grid.occ, grid.nx, grid.ny

    def free(i, j):
        return 0 <= i < nx and 0 <= j < ny and not occ[i][j]

    dist, heap = {goal: 0.0}, [(0.0, goal)]
    while heap:
        d, (i, j) = heapq.heappop(heap)
        if d > dist[(i, j)]:
            continue
        for di, dj, w in NEIGHBORS:
            n = (i + di, j + dj)
            if not free(*n) or (di and dj and not (free(i + di, j) and free(i, j + dj))):
                continue
            if d + w < dist.get(n, math.inf):
                dist[n] = d + w
                heapq.heappush(heap, (d + w, n))
    return dist


class LiteSim:
    def __init__(self, cfg, wes, dt=0.5, slowdown=1.0, leg_s=2.0, yield_s=1.0, grid=None, fields=None, event_sink=None,
                 passive=None, passive_side="both", read_fail_p=0.0, route="short", route_tau=600.0,
                 look_skip=None, look_skip_s=120.0, onsite_scan=0, onsite_scan_s=None):
        """grid, fields: pass the same GridMap and dict to many episodes of one layout, so the
        distance fields are computed once. passive: None, "measure" or "report" (module docstring).
        route="stale": of the equally short routes of a leg, the one passing the most rack slots whose record
        the WMS has not had confirmed for long (stale_cells); same length and time as the default route."""
        if passive not in (None, "measure", "report"):
            raise ValueError(f"passive: {passive}")
        if passive_side not in ("both", "left"):
            raise ValueError(f"passive_side: {passive_side}")
        if route not in ("short", "stale", "risk"):
            raise ValueError(f"route: {route}")
        self.cfg, self.wes, self.dt = cfg, wes, dt
        if (cfg.get('demand_inbound') or cfg.get('demand_yard')) and not hasattr(wes,'wms'):
            raise ValueError('demand_inbound requires WMS records and arrived ASN')
        self.passive, self.passive_side, self.read_fail_p = passive, passive_side, float(read_fail_p)
        self.route, self.route_tau = route, float(route_tau)
        # look_skip (needs passive reads): the stop-and-look at a source/destination is skipped, the label check
        # itself still happens at that moment (so a wrong record is still caught there).
        #   "confirmed": only if the WMS had that slot confirmed by a read within look_skip_s and the record
        #                matches what the task expects (the item at a source, empty at a destination)
        #   "approach":  always (optimistic bound: the label is always read on the final approach)
        #   "confirmed_lane": "confirmed", and an outbound lane destination recorded empty also counts (lanes are
        #                robot-only: the worker errors move rack cartons, a lane slot is emptied by its truck)
        if look_skip not in look_rule.MODES:
            raise ValueError(f"look_skip: {look_skip}")
        if look_skip and passive is None:
            raise ValueError("look_skip needs passive reads")
        self.look_skip, self.look_skip_s = look_skip, float(look_skip_s)
        self.look_stats = {"looks": 0, "skipped": 0}
        # onsite_scan=N: a robot whose source label does not match looks one more time (look_s) at the N slots on
        # each side of it on the same rack face, before reporting the exception, and reports what it sees.
        # Slots reserved by other tasks are not reported (like passive_skip_reserved).
        self.onsite_scan = int(onsite_scan)
        # onsite_scan_s: how long the scan takes (default look_s). The Webots agent turns to each neighbour within
        # read_m (2 either side on the large layout) and takes about 3 s for that.
        self._onsite_scan_s = None if onsite_scan_s is None else float(onsite_scan_s)
        self.onsite_stats = {"scans": 0, "observed": 0}
        self._face_ids = None
        self.route_stats = {"legs": 0, "changed": 0}
        self._read_rng = random.Random(f"{cfg.get('seed', 0)}:passive-reads")
        self.event_sink = event_sink
        self.slowdown, self.leg_s, self.yield_s = slowdown, leg_s, yield_s
        self.by_task = cfg["nav"].get("traffic_priority", "id") == "task"
        self.grid = grid or GridMap(cfg)
        self.fields = {} if fields is None else fields   # goal cell -> distance field
        self.slots = {s["id"]: s for s in cfg["slots"]}
        self.belt_cfg, self.out_cfg = cfg["belt"], cfg["outbound"]
        self.nav, self.per = cfg["nav"], cfg["perception"]
        self.seed = cfg["seed"]
        self.flow_metrics = FlowMetrics()
        self.t = 0.0

        # Ground truth: which carton is where.
        self.sku_of = {c["lpn"]: c["sku"] for c in cfg["cartons"]}
        self.occupant = {s: None for s in self.slots}
        self.slot_of = {}
        for st in cfg["initial_stock"]:
            self.occupant[st["slot"]], self.slot_of[st["lpn"]] = st["lpn"], st["slot"]
        self.lane_tag = {}

        self.robots = {r["id"]: {"id": r["id"], "role": r["role"], "home": tuple(r["home"]), "pos": tuple(r["home"]),
                                 "task": None, "phase": None, "holding": None, "leg": None, "timer": None,
                                 "idle_since": 0.0, "parked": True, "busy_s": 0.0, "dist": 0.0,
                                 # mixed fleets: a robot's own speed and size (size 1 = the standard robot;
                                 # robots behind a larger one wait yield_s * its size)
                                 "speed": float(r.get("speed_mps", self.nav["speed_mps"])),
                                 "size": float(r.get("size", 1.0)), "moving": False,
                                 # TRIP (several PICKs at once): tasks still to pick, and what is on board
                                 "trip": None, "cargo": [],
                                 "travel": {k: [0.0, 0.0] for k in TRAVEL_KINDS}}
                       for r in cfg["robots"]}
        self.task_src, self.task_dest = {}, {}

        self.waves = sorted(self.out_cfg["waves"], key=lambda w: w["release_t"])
        self.next_wave = 0
        self.orders = {}
        for w in self.waves:
            for ln in w["lines"]:
                o = self.orders.setdefault(ln["order"], {"units": 0, "shipped": 0, "released_t": w["release_t"],
                                                         "done_t": None})
                o["units"] += ln["qty"]
        self.trucks = sorted(cfg["inbound"]["trucks"], key=lambda tr: tr["arrive_t"])
        self.next_truck, self.dock, self.unload_at = 0, None, 0.0
        self.docked, self.yard_waits = set(), []        # demand_yard: truck indices docked, s waited
        self.zones = self.belt_cfg["zones"]
        self.zone_x = {z: self.slots[z]["pos"][0] for z in self.zones}
        self.belt = []
        self.lanes = self.out_cfg["lanes"]
        self.lane_state = {r: {"present": True, "loading_until": None, "back_at": None} for r in self.lanes}
        self.quality = RecordQuality()
        self.n = {"events": 0, "released": 0, "shipped": 0, "mis_shipped": 0, "missed_cutoffs": 0,
                  "shipments": 0, "staged_in": 0, 'unloaded':0}
        self.counts = {}
        self.unit_wait = {}                # order -> release times of its units not shipped yet
        self.unit_leads = []               # release -> shipped, s, per shipped unit
        # Wrong rack records: since when (sampled), and how long the fixed ones stayed wrong.
        self.rack_ids = [sid for sid, sl in self.slots.items() if sl["kind"] == "rack"]
        self.wrong_since, self.fix_delays = {}, []
        # Passive label reads (passive="measure" / "report").
        self.p_times, self.p_first, self.p_delays = {}, {}, []
        self.p_detect, self.p_emitted = 0, 0
        self._vis_cache, self._path_cache = {}, {}
        # Rack slots by position, for visible() (passive reads, and schedulers that value what a route passes).
        rows = [rk["y"] for rk in cfg["racks"]]
        self._rack_xy = {sid: (self.slots[sid]["pos"][0], self.slots[sid]["pos"][1],
                               min(rows, key=lambda y: abs(y - self.slots[sid]["pos"][1])))
                         for sid in self.rack_ids}
        self._buckets = {}
        for sid, (x, y, _) in self._rack_xy.items():
            self._buckets.setdefault((int(math.floor(x)), int(math.floor(y))), []).append(sid)

    # ------------------------------------------------------------ helpers
    def gt_sku(self, sid):
        lpn = self.occupant[sid]
        return self.sku_of[lpn] if lpn else None

    def put(self, lpn, sid):
        self.occupant[sid], self.slot_of[lpn] = lpn, sid

    def take(self, lpn):
        sid = self.slot_of.pop(lpn, None)
        if sid:
            self.occupant[sid] = None

    def emit(self, ev, t=None):
        self.n["events"] += 1
        ev = {"event_id": f"E{self.n['events']:06d}", "t": round(self.t if t is None else t, 2), **ev}
        self.counts[ev["type"]] = self.counts.get(ev["type"], 0) + 1
        self.flow_metrics.observe(ev)
        if self.event_sink:
            self.event_sink(ev)
        self.wes.on_event(ev)

    def path_m(self, a, b):
        """Shortest grid path length from a to b (8-connected, octile: a bit longer than the
        pruned A* path the robots drive; slowdown absorbs it)."""
        g = self.grid.nearest_free(self.grid.to_cell(b), set())
        ny = self.grid.ny
        if g not in self.fields:   # flat array, not the dict: the large layout's fields overflow RAM per worker
            f = array("d", [math.inf]) * (self.grid.nx * ny)
            for (i, j), d in distance_field(self.grid, g).items():
                f[i * ny + j] = d
            self.fields[g] = f
        i, j = self.grid.nearest_free(self.grid.to_cell(a), set())
        d = self.fields[g][i * ny + j]
        return d * self.grid.res if d != math.inf else math.dist(a, b)

    # ------------------------------------------------------------- robots
    def where(self, r, t):
        """Position now; on a leg, along the straight line between its ends."""
        leg = r["leg"]
        if leg is None:
            return r["pos"]
        f = min(1.0, (t - leg["t0"]) / max(leg["t1"] - leg["t0"], 1e-9))
        return tuple(a + (b - a) * f for a, b in zip(leg["from"], leg["to"]))

    def stop(self, r, t):
        leg = r["leg"]
        if leg is not None:
            r["pos"] = self.where(r, t)
            f = min(1.0, (t - leg["t0"]) / max(leg["t1"] - leg["t0"], 1e-9))
            r["dist"] += leg["m"] * f
            tr = r["travel"][leg.get("kind", "to_task")]
            tr[0] += leg["m"] * f
            tr[1] += max(0.0, min(t, leg["t1"]) - leg["t0"])
            r["leg"] = None
            if self.passive and f > 0:
                self.passive_reads(r, leg, f, t)

    # ------------------------------------------------- passive label reads
    def leg_cells(self, leg):
        """Grid cells (every 3rd, 0.3 m apart) of the path a leg drives: down the goal's distance field."""
        g = self.grid.nearest_free(self.grid.to_cell(leg["to"]), set())
        a = self.grid.nearest_free(self.grid.to_cell(leg["from"]), set())
        key = (a, g)
        if key in self._path_cache:
            return self._path_cache[key]
        if g not in self.fields:
            self.path_m(leg["from"], leg["to"])
        f, nx, ny = self.fields[g], self.grid.nx, self.grid.ny
        cur, cells = a, [a]
        for _ in range(20000):
            i, j = cur
            here = f[i * ny + j]
            if here <= 0 or here == math.inf:
                break
            best, bv = None, here
            for di, dj, _w in NEIGHBORS:
                ni, nj = i + di, j + dj
                if 0 <= ni < nx and 0 <= nj < ny and f[ni * ny + nj] < bv:
                    best, bv = (ni, nj), f[ni * ny + nj]
            if best is None:
                break
            cur = best
            cells.append(cur)
        out = cells[::3] + ([cells[-1]] if len(cells) % 3 != 1 else [])
        if len(self._path_cache) > 20000:
            self._path_cache.clear()
        self._path_cache[key] = out
        return out

    def visible(self, cell):
        """Rack slots whose labels a robot at this cell can read (agent.visible without the camera angle)."""
        if cell in self._vis_cache:
            return self._vis_cache[cell]
        x, y = self.grid.to_world(cell)
        read = self.per["read_m"]
        bx, by = int(math.floor(x)), int(math.floor(y))
        out = []
        for i in range(bx - 2, bx + 3):
            for j in range(by - 2, by + 3):
                for sid in self._buckets.get((i, j), ()):
                    sx, sy, ry = self._rack_xy[sid]
                    if math.hypot(sx - x, sy - y) <= read and (y - ry) * (sy - ry) > 0 and abs(y - ry) < 1.6:
                        out.append(sid)
        self._vis_cache[cell] = out = tuple(out)
        return out

    def active_tasks(self, r):
        """The robot's task, and on a TRIP also what is on board and still to pick."""
        return ([r["task"]] if r["task"] else []) + [c[0] for c in r["cargo"]] + list(r["trip"] or [])

    def busy_slots(self):
        return {x for r in self.robots.values() for tk in self.active_tasks(r)
                for x in (self.task_src.get(tk["task_id"]), self.task_dest.get(tk["task_id"])) if x}

    def stale_cells(self, leg, t):
        """Like leg_cells, but among all shortest routes (cells where an equally short step exists) the one whose
        cells see the most stale rack slots: sum over its cells of min(1, age / route_tau) of the slots visible
        there, age = time since the WMS last had the slot's record confirmed (observed_t; never: since t = 0).
        Dynamic programming over the shortest-route graph of the goal's distance field."""
        g = self.grid.nearest_free(self.grid.to_cell(leg["to"]), set())
        a = self.grid.nearest_free(self.grid.to_cell(leg["from"]), set())
        if g not in self.fields:
            self.path_m(leg["from"], leg["to"])
        f, nx, ny = self.fields[g], self.grid.nx, self.grid.ny
        if f[a[0] * ny + a[1]] == math.inf:
            return self.leg_cells(leg)
        rec, tau = self.wes.wms.rec, self.route_tau
        stale = {}
        for sid in self.rack_ids:
            ot = rec[sid].get("observed_t")
            if self.route == "risk":     # never confirmed, or changed in the record since: 1; else a small age term
                stale[sid] = 1.0 if ot is None or rec[sid]["updated_t"] > ot else 0.1 * min(1.0, (t - ot) / tau)
            else:
                stale[sid] = min(1.0, (t - (ot if ot is not None else 0.0)) / tau)

        def succ(c):
            i, j = c
            here = f[i * ny + j]
            if here <= 0:
                return []
            return [(i + di, j + dj) for di, dj, w in NEIGHBORS
                    if 0 <= i + di < nx and 0 <= j + dj < ny and abs(f[(i + di) * ny + j + dj] + w - here) < 1e-6]

        best, nxt, stack = {}, {}, [(a, False)]
        while stack:
            c, ready = stack.pop()
            if c in best:
                continue
            nb = succ(c)
            if not ready:
                todo = [s for s in nb if s not in best]
                if todo:
                    stack.append((c, True))
                    stack.extend((s, False) for s in todo)
                    continue
            v = sum(stale[s] for s in self.visible(c))
            # ties go to the default route's step (the steepest one, as leg_cells), so only value changes a route
            dflt = min(nb, key=lambda s: f[s[0] * ny + s[1]]) if nb else None
            b = max(nb, key=lambda s: (round(best[s], 6), s == dflt)) if nb else None
            best[c], nxt[c] = v + (best[b] if b else 0.0), b
        cells, c = [a], a
        while nxt.get(c) is not None:
            c = nxt[c]
            cells.append(c)
        out = cells[::3] + ([cells[-1]] if len(cells) % 3 != 1 else [])
        self.route_stats["legs"] += 1
        self.route_stats["changed"] += out != self.leg_cells(leg)
        return out

    def passive_reads(self, r, leg, f, t):
        cells = leg.get("cells") or self.leg_cells(leg)
        if not cells:
            return
        k = max(1, math.ceil(f * len(cells)))
        seen = {}
        n = len(cells)
        for idx in range(k):
            vis = self.visible(cells[idx])
            if vis and self.passive_side == "left" and n > 1:
                (ai, aj), (bi, bj) = cells[max(idx - 1, 0)], cells[min(idx + 1, n - 1)]
                hx, hy = bi - ai, bj - aj                       # driving direction (cells)
                x, y = self.grid.to_world(cells[idx])
                vis = [sid for sid in vis
                       if hx * (self._rack_xy[sid][1] - y) - hy * (self._rack_xy[sid][0] - x) > 0]
            for sid in vis:
                if sid not in seen:
                    seen[sid] = leg["t0"] + (leg["t1"] - leg["t0"]) * idx / n
        if self.read_fail_p > 0:
            seen = {sid: tob for sid, tob in seen.items() if self._read_rng.random() >= self.read_fail_p}
        if not seen:
            return
        busy, rec = self.busy_slots(), self.wes.wms.rec
        for sid, tob in seen.items():
            self.p_times.setdefault(sid, []).append(tob)
            if sid in busy and not self.wes.wms.view.can_observe_reserved(sid, r["id"]):
                continue
            truth = self.gt_sku(sid)
            if rec[sid]["item"] != truth:
                since = self.wrong_since.get(sid)
                if since is not None and self.p_first.get(sid) != since:   # first read of this wrong spell
                    self.p_first[sid] = since
                    self.p_detect += 1
                    self.p_delays.append(max(0.0, tob - since))
            if self.passive == "report":
                self.p_emitted += 1
                self.emit({"type": "OBSERVATION_RESULT", "robot_id": r["id"], "slot": sid,
                           "observed": truth or "EMPTY", "source": "passive"}, t)

    def right_of_way(self, r):
        """agent.py prio_key + id (lower goes first): by task, or by id in older scenarios."""
        task = r["task"]
        if not self.by_task or task is None or r["phase"] == "wait":
            k = NO_TASK
        else:
            dl = task.get("deadline")
            k = [0 if r["holding"] or r["cargo"] else 1, task.get("priority") or 9, dl if dl is not None else 1e9]
        return tuple(k) + (r["id"],)

    def drive(self, r, target, t):
        self.stop(r, t)
        m = self.path_m(r["pos"], target)
        # Giving way: yield_s for every robot on the move that has the right of way over this one
        # (times its size: a larger robot takes longer to pass).
        mine = self.right_of_way(r)
        ahead = sum(o["size"] for o in self.robots.values()
                    if o is not r and o["leg"] and o["leg"]["t1"] > t and self.right_of_way(o) < mine)
        dur = m / r["speed"] * self.slowdown + self.leg_s + self.yield_s * ahead
        kind = ("loaded" if r["holding"] or r["cargo"] else "to_task" if r["task"] is not None
                else "patrol" if r["moving"] else "park")
        r["leg"] = {"from": r["pos"], "to": tuple(target), "t0": t, "t1": t + dur, "m": m, "kind": kind}
        if self.route != "short" and self.passive:
            r["leg"]["cells"] = self.stale_cells(r["leg"], t)      # same length, so the same time
        r["timer"] = t + dur

    def go_slot(self, r, sid, phase, t):
        r["phase"] = phase
        self.drive(r, self.slots[sid]["approach"], t)

    def finish(self, r, t):
        self.stop(r, t)
        r.update(task=None, phase=None, timer=None, parked=False, idle_since=t)

    def wait(self, r, t):
        self.stop(r, t)
        r.update(phase="wait", timer=None)

    def on_decision(self, d, t):
        r = self.robots[d["robot_id"]]
        action = d["action"]
        if action == 'CROSSDOCK':
            if (not r['task'] or r['task']['task_id']!=d['task_id'] or not r['holding']
                    or r['phase']!='go_dst' or self.sku_of[r['holding']]!=d['task']['item_id']):
                raise RuntimeError('stale dynamic crossdock transfer')
            r['task']=dict(d['task'])
            self.go_slot(r,r['task']['destination'],'go_dst',t)
            return
        if action == "TRIP":                   # several PICKs: pick them in this order, then drop at the lanes
            if r["task"] is not None or r["cargo"]:
                for leg in d["tasks"]:
                    self.emit({"type": "TASK_FAILED", "robot_id": r["id"], "task_id": leg["task_id"], "reason": "BUSY"}, t)
                return
            r["moving"] = False
            r["trip"] = [dict(x) for x in d["tasks"]]
            self.trip_next(r, t)
            return
        if action == "MOVE":                   # drive to a point without a task; it stays there (no parking)
            if r["task"] is None and r["holding"] is None:
                r.update(moving=True, parked=True, phase=None)
                self.drive(r, d["target"], t)
            return
        if action == "EXECUTE":
            if r["task"] is not None:
                self.emit({"type": "TASK_FAILED", "robot_id": r["id"], "task_id": d["task_id"], "reason": "BUSY"}, t)
                return
            r["moving"] = False
            r["task"] = task = dict(d["task"])
            if task["task_type"] == "VERIFY":
                self.go_slot(r, task["destination"], "go_verify", t)
            else:
                self.go_slot(r, task["source"], "go_src", t)
            return
        task = r["task"]
        if task is None or d["task_id"] != task["task_id"]:
            return
        if action == "REROUTE":
            task["source"] = d.get("source", task["source"])
            task["destination"] = d.get("destination", task["destination"])
            if r["holding"]:
                self.go_slot(r, task["destination"], "go_dst", t)
            else:
                self.go_slot(r, task["source"], "go_src", t)
        elif action == "WAIT":
            self.wait(r, t)
        elif action in ("CANCEL", "REASSIGN"):
            if r["holding"]:
                self.emit({"type": "TASK_FAILED", "robot_id": r["id"], "task_id": task["task_id"],
                           "reason": "HOLDING_CARTON", "item_id": self.sku_of[r["holding"]]}, t)
            else:
                self.finish(r, t)

    def onsite_report(self, r, task, t):
        """End of an onsite scan: report the neighbours, then the exception (as look_src would have)."""
        sid, rid, tid = task["source"], r["id"], task["task_id"]
        if self._face_ids is None:
            faces = {}
            for x, sl in self.slots.items():
                if sl["kind"] == "rack":
                    faces.setdefault(sl["face"], []).append(x)
            self._face_ids = {f: sorted(ids) for f, ids in faces.items()}
        ids = self._face_ids[self.slots[sid]["face"]]
        k = ids.index(sid)
        rec = self.wes.wms.rec if hasattr(self.wes, "wms") else {}
        self.onsite_stats["scans"] += 1
        for j in range(max(0, k - self.onsite_scan), min(len(ids), k + self.onsite_scan + 1)):
            other = ids[j]
            if other == sid or (other in rec and rec[other]["reserved_by"] is not None):
                continue
            self.onsite_stats["observed"] += 1
            self.emit({"type": "OBSERVATION_RESULT", "robot_id": rid, "slot": other,
                       "observed": self.gt_sku(other) or "EMPTY", "source": "onsite"}, t)
        seen = self.gt_sku(sid) or "EMPTY"
        if seen == task["item_id"]:                # put back meanwhile: pick it after all
            r.update(phase="pick", timer=t + self.nav["act_s"])
            return
        self.emit({"type": "SHORT_PICK" if seen == "EMPTY" else "ITEM_MISMATCH", "robot_id": rid,
                   "task_id": tid, "slot": sid, "item_id": task["item_id"], "observed": seen}, t)
        self.wait(r, t)

    def skip_look(self, r, t):
        if r["phase"] not in ("look_src", "look_dst"):
            return False
        self.look_stats["looks"] += 1
        if not self.look_skip:
            return False
        task = r["task"]
        sid = task["source"] if r["phase"] == "look_src" else task["destination"]
        rec = self.wes.wms.rec.get(sid) if hasattr(self.wes, "wms") else None
        if not look_rule.skip_ok(self.look_skip, self.look_skip_s, rec, self.slots[sid]["kind"], r["phase"],
                                 task["item_id"], t):
            return False
        self.look_stats["skipped"] += 1
        return True

    def phase_end(self, r, t):
        """What agent.py does when a phase is over (arrived, looked, picked, placed)."""
        task, phase, rid = r["task"], r["phase"], r["id"]
        if phase is None:                                          # parked, or at the end of a MOVE
            self.stop(r, t)
            r.update(timer=None, moving=False)
            return
        if phase.startswith("go_"):
            self.stop(r, t)
            r["phase"] = phase.replace("go_", "look_")
            r["timer"] = t + (0.0 if self.skip_look(r, t) else self.per["look_s"])
            return
        if phase == "scan":
            self.onsite_report(r, task, t)
            return
        sid = task["destination"] if phase in ("look_dst", "look_verify", "place") else task["source"]
        seen = self.gt_sku(sid) or "EMPTY"
        tid = task["task_id"]
        if phase == "look_verify":
            self.emit({"type": "OBSERVATION_RESULT", "robot_id": rid, "task_id": tid, "slot": sid, "observed": seen,
                       "source": "verify"}, t)
            self.emit({"type": "TASK_COMPLETED", "robot_id": rid, "task_id": tid, "task_type": "VERIFY", "slot": sid,
                       "item_id": seen}, t)
            self.finish(r, t)
        elif phase == "look_src":
            if seen == task["item_id"]:
                r.update(phase="pick", timer=t + self.nav["act_s"])
            elif self.onsite_scan and r["trip"] is None and self.slots[sid]["kind"] == "rack":
                r.update(phase="scan", timer=t + (self.per["look_s"] if self._onsite_scan_s is None
                                                  else self._onsite_scan_s))
            else:
                self.emit({"type": "SHORT_PICK" if seen == "EMPTY" else "ITEM_MISMATCH", "robot_id": rid,
                           "task_id": tid, "slot": sid, "item_id": task["item_id"], "observed": seen}, t)
                if r["trip"] is not None:
                    self.trip_skip(r, t)
                else:
                    self.wait(r, t)
        elif phase == "look_dst":
            if seen == "EMPTY":
                r.update(phase="place", timer=t + self.nav["act_s"])
            else:
                self.emit({"type": "DESTINATION_OCCUPIED", "robot_id": rid, "task_id": tid, "slot": sid,
                           "item_id": self.sku_of[r["holding"]], "observed": seen}, t)
                self.wait(r, t)
        elif phase == "pick":
            lpn = self.occupant[sid]
            if lpn is None:                    # taken between looking and picking
                self.emit({"type": "SHORT_PICK", "robot_id": rid, "task_id": tid, "slot": sid,
                           "item_id": task["item_id"], "observed": "EMPTY"}, t)
                if r["trip"] is not None:
                    self.trip_skip(r, t)
                else:
                    self.wait(r, t)
                return
            self.take(lpn)
            if r["trip"] is not None:          # on board; next pick, or the drops
                r["cargo"].append((task, lpn))
                self.trip_next(r, t)
                return
            r["holding"] = lpn
            self.go_slot(r, task["destination"], "go_dst", t)
        elif phase == "place":
            if self.occupant[sid] is not None:
                self.emit({"type": "DESTINATION_OCCUPIED", "robot_id": rid, "task_id": tid, "slot": sid,
                           "item_id": self.sku_of[r["holding"]], "observed": "UNKNOWN"}, t)
                self.wait(r, t)
                return
            lpn = r["holding"]
            self.put(lpn, sid)
            if self.slots[sid]["kind"] == "outbound":
                self.lane_tag[lpn] = {"order": task.get("order"), "item": task["item_id"],
                                      "region": self.slots[sid]["lane"]}
            self.emit({"type": "TASK_COMPLETED", "robot_id": rid, "task_id": tid, "task_type": task["task_type"],
                       "item_id": self.sku_of[lpn], "expected_item_id": task["item_id"], "slot": sid}, t)
            r["holding"] = None
            if r["cargo"]:                     # a TRIP: next drop
                self.trip_drop(r, t)
                return
            self.finish(r, t)

    # ------------------------------------------------------------ trips
    def trip_next(self, r, t):
        """Next pick of the trip, or (none left) the first drop."""
        if r["trip"]:
            task = r["trip"].pop(0)
            r["task"] = task
            self.go_slot(r, task["source"], "go_src", t)
            return
        r["trip"] = None
        if r["cargo"]:
            self.trip_drop(r, t)
        else:
            self.finish(r, t)

    def trip_skip(self, r, t):
        """The source was wrong: the task goes back to the WMS (TASK_FAILED), the trip goes on."""
        task = r["task"]
        self.emit({"type": "TASK_FAILED", "robot_id": r["id"], "task_id": task["task_id"], "reason": "TRIP_SKIP"}, t)
        self.stop(r, t)
        self.trip_next(r, t)

    def trip_drop(self, r, t):
        """Drop what is on board, nearest lane slot first."""
        here = self.where(r, t)
        k = min(range(len(r["cargo"])), key=lambda i: math.dist(here, self.slots[r["cargo"][i][0]["destination"]]["approach"]))
        task, lpn = r["cargo"].pop(k)
        r["task"], r["holding"] = task, lpn
        self.go_slot(r, task["destination"], "go_dst", t)

    # -------------------------------------------------------- environment
    def environment(self, t):
        """supervisor.py's loop body before the robots: orders, inbound, belt, outbound."""
        while self.next_wave < len(self.waves) and self.waves[self.next_wave]["release_t"] <= t:
            w = self.waves[self.next_wave]
            self.next_wave += 1
            self.n["released"] += sum(ln["qty"] for ln in w["lines"])
            for ln in w["lines"]:
                self.unit_wait.setdefault(ln["order"], []).extend([w["release_t"]] * ln["qty"])
            self.emit({"type": "ORDER_RELEASED", "wave": w["wave"], "lines": w["lines"]})

        bc = self.belt_cfg
        if self.dock is None and self.cfg.get('demand_yard'):
            # Yard: of the trucks already arrived and not docked, the one covering most released
            # shortage (demand_inbound.yard_index); same arrival times and cartons, FIFO on ties.
            waiting = [i for i, tr in enumerate(self.trucks) if i not in self.docked and tr["arrive_t"] <= t]
            if waiting:
                from demand_inbound import yard_index
                pick = waiting[yard_index(self.wes.wms.view, [[c["sku"] for c in self.trucks[i]["cartons"]]
                                                                for i in waiting],
                                          float(self.cfg.get('demand_yard_ready', 0.)))]
                tr = self.trucks[pick]
                self.docked.add(pick)
                self.yard_waits.append(t - tr["arrive_t"])
                self.dock = {"truck": tr["truck"], "queue": list(tr["cartons"])}
                self.next_truck += 1
                self.unload_at = t
                self.emit({"type": "TRUCK_ARRIVED", "truck": tr["truck"],
                           "asn": [{"lpn": c["lpn"], "item": c["sku"]} for c in tr["cartons"]]})
        elif self.dock is None and self.next_truck < len(self.trucks) and self.trucks[self.next_truck]["arrive_t"] <= t:
            tr = self.trucks[self.next_truck]
            self.dock = {"truck": tr["truck"], "queue": list(tr["cartons"])}
            self.next_truck += 1
            self.unload_at = t
            self.emit({"type": "TRUCK_ARRIVED", "truck": tr["truck"],
                       "asn": [{"lpn": c["lpn"], "item": c["sku"]} for c in tr["cartons"]]})
        if self.dock is not None:
            entry_clear = all(b["x"] > bc["x_entry"] + bc["gap_m"] for b in self.belt)
            if self.dock["queue"] and t >= self.unload_at and entry_clear:
                index=0
                if self.cfg.get('demand_inbound'):
                    from demand_inbound import next_index
                    index=next_index(self.wes.wms.view,[c['lpn'] for c in self.dock['queue']])
                c = self.dock["queue"].pop(index)
                self.n['unloaded']+=1
                if self.cfg.get('demand_inbound'):
                    self.emit(dict(type='INBOUND_UNLOADED',lpn=c['lpn'],reordered=index!=0))
                self.belt.append({"lpn": c["lpn"], "x": bc["x_entry"]})
                self.unload_at = t + bc["unload_s"]
            if not self.dock["queue"]:
                self.emit({"type": "TRUCK_DEPARTED", "truck": self.dock["truck"]})
                self.dock = None

        # Belt: each carton heads for the east-most free zone ahead of it (supervisor.py).
        self.belt.sort(key=lambda b: -b["x"])
        claimed, prev_x, done = set(), None, []
        for b in self.belt:
            limit = bc["x_end"] if prev_x is None else prev_x - bc["gap_m"]
            free = [z for z in self.zones if self.zone_x[z] >= b["x"] - 0.25 and not self.occupant[z]
                    and z not in claimed]
            target = max(free, key=lambda z: self.zone_x[z]) if free else None
            if target:
                claimed.add(target)
                goal = min(max(self.zone_x[target], b["x"]), limit)
            else:
                goal = limit
            if goal > b["x"]:
                b["x"] = min(goal, b["x"] + bc["speed_mps"] * self.dt)
            prev_x = b["x"]
            if target and b["x"] >= self.zone_x[target] - 1e-6:
                self.put(b["lpn"], target)
                done.append(b)
                self.n["staged_in"] += 1
                self.emit({"type": "INBOUND_STAGED", "slot": target, "lpn": b["lpn"], "item": self.sku_of[b["lpn"]]})
        for b in done:
            self.belt.remove(b)

        oc = self.out_cfg
        for region, ls in self.lane_state.items():
            staged = [s for s in self.lanes[region]["slots"] if self.occupant[s]]
            if ls["present"] and ls["loading_until"] is None and len(staged) >= oc["dispatch_cartons"]:
                ls["loading_until"] = t + oc["load_s"]
            if ls["loading_until"] is not None and t >= ls["loading_until"]:
                cartons = []
                for s in staged:
                    lpn = self.occupant[s]
                    tag = self.lane_tag.pop(lpn, {})
                    cartons.append({"slot": s, "lpn": lpn, "item": self.sku_of[lpn], "order": tag.get("order")})
                    if tag.get("item") == self.sku_of[lpn] and tag.get("region") == region and tag.get("order") in self.orders:
                        o = self.orders[tag["order"]]
                        o["shipped"] += 1
                        self.n["shipped"] += 1
                        if self.unit_wait.get(tag["order"]):
                            self.unit_leads.append(t - self.unit_wait[tag["order"]].pop(0))
                        if o["shipped"] >= o["units"]:
                            o["done_t"] = t
                    else:
                        self.n["mis_shipped"] += 1
                    self.take(lpn)
                self.n["shipments"] += 1
                ls.update(present=False, loading_until=None, back_at=t + oc["turnaround_s"])
                self.emit({"type": "OUTBOUND_DEPARTED", "region": region, "cartons": cartons})
            if not ls["present"] and t >= ls["back_at"]:
                ls["present"] = True
                self.emit({"type": "OUTBOUND_TRUCK_ARRIVED", "region": region})

    # --------------------------------------------------------------- loop
    def step(self):
        t = self.t = self.t + self.dt
        self.environment(t)
        # Robot phases that ended during this step, in time order.
        while True:
            due = [r for r in self.robots.values() if r["timer"] is not None and r["timer"] <= t]
            if not due:
                break
            r = min(due, key=lambda r: (r["timer"], r["id"]))
            at, r["timer"] = r["timer"], None
            self.phase_end(r, at)
        for r in self.robots.values():
            if r["task"] is not None:
                r["busy_s"] += self.dt
            elif not r["parked"] and r["leg"] is None and t - r["idle_since"] >= IDLE_PARK_S:
                r["parked"] = True
                self.drive(r, r["home"], t)
        info = [{"id": r["id"], "role": r["role"], "pos": list(self.where(r, t)),
                 "task": r["task"]["task_id"] if r["task"] else None,
                 "holding": self.sku_of[r["holding"]] if r["holding"] else None, "phase": r["phase"]}
                for r in self.robots.values()]
        self.apply_decisions(self.wes.decide(t, info), t)
        if t + 1e-9 >= self.next_stats:
            self.record_quality(t)
            self.next_stats = t + STATS_PERIOD_S

    def apply_decisions(self, decisions, t):
        """The WES's accepted decisions of this step, to the robots."""
        for d in decisions:
            if self.event_sink:
                self.event_sink({'t': round(t, 2), 'kind': 'DECISION', **d})
            if d.get("robot_id") is None:
                continue
            if d["action"] == "EXECUTE":
                self.task_dest[d["task_id"]] = d["task"].get("destination")
                self.task_src[d["task_id"]] = d["task"].get("source")
            elif d['action']=='CROSSDOCK':
                tk=d['task']
                self.task_dest[tk['task_id']]=tk.get('destination')
                self.task_src[tk['task_id']]=tk.get('source')
            elif d["action"] == "TRIP":
                for leg in d["tasks"]:
                    self.task_dest[leg["task_id"]] = leg.get("destination")
                    self.task_src[leg["task_id"]] = leg.get("source")
            elif d["action"] == "REROUTE":
                self.task_dest[d["task_id"]] = d.get("destination")
                self.task_src[d["task_id"]] = d.get("source", self.task_src.get(d["task_id"]))
            self.on_decision(d, t)

    # ----------------------------------------------- copies to look ahead (lib/sched_rollout.py)
    def fork(self):
        """A copy of this run, to simulate ahead from now. Shares what never changes (scenario, grid, distance fields,
        route and visibility caches, slots, waves, trucks); no log file, no event sink. Returns (copy, memo): memo
        maps id(original object) to its copy."""
        shared = [self.cfg, self.grid, self.fields, self._vis_cache, self._path_cache, self.slots, self._rack_xy,
                  self._buckets, self.waves, self.trucks, self.lanes, self.zones, self.zone_x, self.rack_ids]
        memo = {id(o): o for o in shared}
        wms = getattr(self.wes, "wms", None)
        if wms is not None and getattr(wms, "_log", None) is not None:
            memo[id(wms._log)] = None
        if self.event_sink is not None:
            memo[id(self.event_sink)] = None
        c = copy.deepcopy(self, memo)
        return c, memo

    def believe(self):
        """Make this copy's rack shelves what the WMS records say (record errors become invisible), so looking ahead
        uses only what the WES knows. Slots whose record is UNKNOWN keep what is there."""
        rec = self.wes.wms.rec
        for sid in self.rack_ids:
            item = rec[sid]["item"]
            if item == "UNKNOWN":
                continue
            lpn = self.occupant[sid]
            if (self.sku_of.get(lpn) if lpn else None) == item:
                continue
            if lpn is not None:
                self.slot_of.pop(lpn, None)
                self.occupant[sid] = None
            if item is not None:
                b = f"belief:{sid}"
                self.sku_of[b] = item
                self.occupant[sid], self.slot_of[b] = b, sid

    def wrong_now(self):
        """Rack slots whose record differs from what is there now."""
        rec = self.wes.record_snapshot()
        return sum(1 for sid in self.rack_ids if rec.get(sid) != self.gt_sku(sid))

    def record_quality(self, t):
        rec = self.wes.record_snapshot()
        wrong = {s for s, v in rec.items() if v != self.gt_sku(s)}
        busy = self.busy_slots()      # slots of active tasks (on a TRIP: every task on board or still to pick)
        self.quality.sample(t, wrong, busy)
        for sid in self.rack_ids:
            if sid in wrong:
                if sid not in self.wrong_since and sid not in busy:
                    self.wrong_since[sid] = t
            elif sid in self.wrong_since:
                self.fix_delays.append(t - self.wrong_since.pop(sid))

    def run(self, duration=None):
        duration = duration or self.cfg["episode"]["duration_s"]
        self.next_stats = 0.0
        while self.t + 1e-9 < duration:
            self.step()
        self.record_quality(self.t)
        return self.summary()

    def summary(self):
        t = self.t
        done = [o for o in self.orders.values() if o["done_t"] is not None]
        rec = self.wes.record_snapshot()
        # Censored leads: whatever is not shipped by the end counts until the end, so runs that
        # complete different orders are still compared on the same orders / units.
        released = [o for o in self.orders.values() if o["released_t"] <= t]
        lead_all = sorted((o["done_t"] if o["done_t"] is not None else t) - o["released_t"] for o in released)
        period = self.out_cfg["cutoff_period_s"]
        tard = ([max(0.0, (o["done_t"] if o["done_t"] is not None else t)
                     - (o["released_t"] // period + 1) * period) for o in released] if period else [])
        units = self.unit_leads + [t - r for rs in self.unit_wait.values() for r in rs]
        return {
            "duration_s": round(t, 1), "wes": self.wes.name, "simulator": "lite",
            "orders_released": sum(1 for o in self.orders.values() if o["released_t"] <= t),
            "orders_completed": len(done),
            "mean_order_lead_s": sum(o["done_t"] - o["released_t"] for o in done) / len(done) if done else None,
            "order_lead_all_s": sum(lead_all) / len(lead_all) if lead_all else None,
            "order_lead_p90_s": lead_all[int(0.9 * (len(lead_all) - 1))] if lead_all else None,
            "order_tardiness_s": sum(tard) / len(tard) if tard else None,
            "unit_lead_s": sum(units) / len(units) if units else None,
            "units_released": self.n["released"], "units_shipped": self.n["shipped"],
            "mis_shipped": self.n["mis_shipped"], "outbound_trucks": self.n["shipments"],
            "missed_cutoffs": self.n["missed_cutoffs"], "inbound_trucks_arrived": self.next_truck,
            "inbound_staged": self.n["staged_in"], "cartons_on_belt_at_end": len(self.belt),
            'inbound_unloaded':self.n['unloaded'], 'look_stats': dict(self.look_stats), 'onsite_stats': dict(self.onsite_stats),
            'yard_wait_mean_s': sum(self.yard_waits)/len(self.yard_waits) if self.yard_waits else None,
            'yard_wait_max_s': max(self.yard_waits) if self.yard_waits else None,
            "events": self.counts, "diagnostics": {},
            "record_mismatch_at_end": sum(1 for s, v in rec.items() if v != self.gt_sku(s)),
            "record_quality": self.quality.summary(t),
            "research_metrics": {**self.flow_metrics.summary(t), **order_metrics(self.orders, t),
                                 'tasks': task_metrics(self.wes.wms.tasks, t)},
            "robot_roles": {r["id"]: r["role"] for r in self.robots.values()},
            "robot_distance_m": {r["id"]: round(r["dist"], 1) for r in self.robots.values()},
            "robot_busy_share": {r["id"]: round(r["busy_s"] / t, 3) for r in self.robots.values()},
            "record_slips": {"injected": sum(not x["skipped"] for x in self.wes.wms.record_slips), "skipped": sum(x["skipped"] for x in self.wes.wms.record_slips)} if hasattr(self.wes, "wms") else None,
            "wes_stats": self.wes.stats(),
            "robot_travel": {k: {"m": round(sum(r["travel"][k][0] for r in self.robots.values()), 1),
                                 "s": round(sum(r["travel"][k][1] for r in self.robots.values()), 1)}
                             for k in TRAVEL_KINDS},
            "record_fix": self.record_fix_summary(t),
            "passive": self.passive_summary(t) if self.passive else None,
            "route": dict(self.route_stats, mode=self.route),
        }

    def record_fix_summary(self, t):
        fx = sorted(self.fix_delays)
        open_ages = [t - s for s in self.wrong_since.values()]
        return {"fixed": len(fx), "fix_delay_mean_s": round(sum(fx) / len(fx), 1) if fx else None,
                "fix_delay_p50_s": fx[len(fx) // 2] if fx else None,
                "open_at_end": len(open_ages),
                "open_age_mean_s": round(sum(open_ages) / len(open_ages), 1) if open_ages else None}

    def passive_summary(self, t):
        n = len(self.rack_ids)
        gaps, max_gaps = [], []
        for sid in self.rack_ids:
            ts = sorted(self.p_times.get(sid, []))
            edges = [0.0] + ts + [t]
            g = [b - a for a, b in zip(edges, edges[1:])]
            max_gaps.append(max(g))
            gaps += [b - a for a, b in zip(ts, ts[1:])]
        gaps.sort()
        dl = sorted(self.p_delays)
        total = sum(len(v) for v in self.p_times.values())
        return {"mode": self.passive, "rack_slots": n, "reads": total,
                "slots_seen": sum(1 for sid in self.rack_ids if self.p_times.get(sid)),
                "reads_per_slot_h": round(total / max(n, 1) / max(t / 3600.0, 1e-9), 2),
                "revisit_p50_s": round(gaps[len(gaps) // 2], 1) if gaps else None,
                "max_gap_mean_s": round(sum(max_gaps) / len(max_gaps), 1) if max_gaps else None,
                "detections": self.p_detect,
                "detect_delay_mean_s": round(sum(dl) / len(dl), 1) if dl else None,
                "detect_delay_p50_s": dl[len(dl) // 2] if dl else None,
                "reported": self.p_emitted}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", type=Path, default=ROOT / "scenario.json")
    ap.add_argument("--scheduler", default="sched_standin", help="scheduler module in lib/")
    ap.add_argument("--policy", help="VERIFY_POLICY for sched_verify (none, event, periodic, both)")
    ap.add_argument("--seeds", type=int, nargs="+", help="override the scenario seed")
    ap.add_argument("--duration", type=float)
    ap.add_argument("--dt", type=float, default=0.5)
    ap.add_argument("--slowdown", type=float, default=1.0, help="travel time factor (turning, waiting on others)")
    ap.add_argument("--leg-s", type=float, default=2.0, help="extra seconds per leg (turning, slowing down)")
    ap.add_argument("--yield-s", type=float, default=1.0, help="seconds per moving robot with the right of way")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if args.policy:
        os.environ["VERIFY_POLICY"] = args.policy
    from wes_runner import WES, log_dir_for

    base = json.loads(args.scenario.read_text(encoding="utf-8"))
    grid, fields = GridMap(base), {}
    for seed in args.seeds or [base["seed"]]:
        cfg = {**base, "seed": seed}
        sched = importlib.import_module(args.scheduler).Scheduler(cfg)
        name = f"wms-{sched.name}"
        log_dir = Path(str(log_dir_for(cfg, name)).rsplit("_", 1)[0] + "_lite")
        wes = WES(cfg, scheduler=sched, log_dir=log_dir)
        t0 = time.time()
        s = LiteSim(cfg, wes, dt=args.dt, slowdown=args.slowdown, leg_s=args.leg_s, yield_s=args.yield_s, grid=grid,
                      fields=fields).run(args.duration)
        s["tag"] = log_dir.name
        s["lite"] = {"dt": args.dt, "slowdown": args.slowdown, "leg_s": args.leg_s, "yield_s": args.yield_s}
        (log_dir / "summary.json").write_text(json.dumps(s, indent=2), encoding="utf-8")
        busy = [b for r, b in s["robot_busy_share"].items() if s["robot_roles"][r] == "transport"]
        lead = s["mean_order_lead_s"]
        print(f"seed {seed}: shipped {s['units_shipped']}/{s['units_released']}, lead {lead and round(lead)} s, "
              f"busy {sum(busy) / len(busy):.3f}, dist {sum(s['robot_distance_m'].values()):.0f} m, "
              f"SHORT_PICK {s['events'].get('SHORT_PICK', 0)}, DEST_OCC {s['events'].get('DESTINATION_OCCUPIED', 0)}, "
              f"missed {s['missed_cutoffs']}, mismatch {s['record_quality']['settled_mismatch_mean']} "
              f"| {time.time() - t0:.1f} s -> {log_dir.name}")


if __name__ == "__main__":
    main()
