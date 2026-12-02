"""How much empty travel could better task chaining save? Lower bounds from one finished episode.

ChainLog collects, through LiteSim's event_sink, which robot did which task, from where to where and when
(EXECUTE / REROUTE decisions and TASK_COMPLETED events). chain_bound() compares:

  actual       the empty travel of the chains the robots really drove: home -> start of their first task, end
               of each task -> start of their next one (grid path length, as LiteSim.path_m)
  bound_w30    the least empty travel for the same completed tasks chained differently, where task i may be
               followed by task j only if j had been created by the time i finished, or within 30 s after
               (a freed robot may take any task that exists, or wait briefly for one)
  bound_free   the same without any timing rule: a floor no chaining can go below

Both are assignments (scipy linear_sum_assignment) over homes + task ends -> task starts + one sink per
robot. Chains may form cycles among tasks, so they are lower bounds on empty travel (upper bounds on what a
chaining method could save). Keeping every task's hand-out time fixed instead leaves nothing to swap when
robots are freed one at a time (checked 2026-12-03: gap 0.000), so that variant is not reported.

gap = 1 - bound / actual: the share of the driven empty travel a better chaining could at most remove.
"""
import math

import numpy as np
from scipy.optimize import linear_sum_assignment

BIG = 1e7
TYPES = ("PICK", "PUTAWAY", "RELOCATE", "VERIFY")
WAIT_S = 30.0


class ChainLog:
    def __init__(self):
        self.started, self.source, self.done = {}, {}, []

    def sink(self, ev):
        if ev.get("kind") == "DECISION":
            act, tid = ev.get("action"), ev.get("task_id")
            if act == "EXECUTE" and ev.get("robot_id") is not None:
                task = ev.get("task") or {}
                self.started[tid] = (ev["robot_id"], ev["t"], task.get("task_type"), task.get("created_t", ev["t"]))
                self.source[tid] = task.get("source") or task.get("destination")
            elif act == "REROUTE" and ev.get("source"):
                self.source[tid] = ev["source"]
        elif ev.get("type") == "TASK_COMPLETED" and ev.get("task_id") in self.started:
            rid, t0, tt, tc = self.started.pop(ev["task_id"])
            if tt in TYPES and ev.get("slot"):
                self.done.append({"robot": rid, "t_assign": t0, "t_done": ev["t"], "t_created": tc, "type": tt,
                                  "start": self.source.get(ev["task_id"]) or ev["slot"], "end": ev["slot"]})


def chain_bound(log, sim, wait_s=WAIT_S):
    tasks = [d for d in log.done if d["start"] in sim.slots and d["end"] in sim.slots]
    if not tasks:
        return {"tasks": 0, "actual_m": 0.0, "bound_w30_m": 0.0, "bound_free_m": 0.0, "gap_w30": None, "gap_free": None}
    grid, ny = sim.grid, sim.grid.ny
    homes = {rid: r["home"] for rid, r in sim.robots.items()}
    app = lambda sid: tuple(sim.slots[sid]["approach"])  # noqa: E731

    def cell(p):
        i, j = grid.nearest_free(grid.to_cell(p), set())
        return i * ny + j

    goals = {}
    for d in tasks:
        g = app(d["start"])
        if g not in goals:
            sim.path_m(g, g)                                  # makes sure the distance field exists
            gc = grid.nearest_free(grid.to_cell(g), set())
            goals[g] = np.frombuffer(sim.fields[gc], dtype=np.float64)

    def dist(p, g):
        v = goals[g][cell(p)]
        return v * grid.res if v != math.inf else BIG

    # actual chains
    actual = 0.0
    by_robot = {}
    for d in tasks:
        by_robot.setdefault(d["robot"], []).append(d)
    for rid, ds in by_robot.items():
        prev = homes[rid]
        for d in sorted(ds, key=lambda x: x["t_assign"]):
            actual += dist(prev, app(d["start"]))
            prev = app(d["end"])

    # rows = homes + task ends, columns = task starts + one sink per robot
    n_r, n_t = len(homes), len(tasks)
    starts = [app(d["start"]) for d in tasks]
    preds = list(homes.values()) + [app(d["end"]) for d in tasks]
    pred_cells = np.array([cell(p) for p in preds])
    base = np.zeros((n_r + n_t, n_t + n_r))
    for j, g in enumerate(starts):
        col = goals[g][pred_cells] * grid.res
        base[:, j] = np.where(np.isfinite(col), col, BIG)
    t_done = np.array([d["t_done"] for d in tasks])
    t_created = np.array([d["t_created"] for d in tasks])

    def bound(mask):
        cost = base.copy()
        cost[n_r:, :n_t][mask] = BIG
        rows, cols = linear_sum_assignment(cost)
        return float(sum(cost[r, c] for r, c in zip(rows, cols) if c < n_t))

    self_loop = np.eye(n_t, dtype=bool)
    b_w = bound(self_loop | (t_created[None, :] > t_done[:, None] + wait_s))
    b_f = bound(self_loop)
    return {"tasks": n_t, "actual_m": round(actual, 1), "bound_w30_m": round(b_w, 1), "bound_free_m": round(b_f, 1),
            "gap_w30": round(1 - b_w / actual, 3) if actual > 0 else None,
            "gap_free": round(1 - b_f / actual, 3) if actual > 0 else None}
