"""A fast dispatch score learned from the lookahead (lib/sched_rollout.py): the lookahead is slow (it simulates every
option ahead); this scores the same options with a linear function of features, fitted to the lookahead's values
(tools/distil_rollout.py), plus a constant for leaving the base choice (alt_bias). Not CEM: an ordinary ridge regression on what the lookahead found.

    sched = Distilled(base_scheduler, cfg, model)       # model: {"features", "w", "scale"}; set sched.sim = the LiteSim

Options, as the lookahead's: the base policy's decision for the first robot it sends, and that robot sent instead to one
of the k-1 nearest other startable tasks. An option replaces the base decision only if its score is higher by more than
the model's margin (chosen on the training days); the best such option is kept.

Features of an option (robot, task, source, destination), all known to the WES:
    dist        robot to the task's first stop, m / 10
    leg         first stop to destination (moves), m / 10
    pick, putaway, verify, age, slack, truck_here, lane_fill, buffer_fill    as lib/sched_learned.task_features
    info        rack slots the empty leg's camera passes, sum of min(1, age / 600 s) since last confirmed, / 10
    next_near   other startable tasks starting within 6 m of where this task ends, / 5
    risk_end    rack slots readable at the destination whose record was never confirmed or changed since, / 5
"""
import math

DFEATURES = ("dist", "leg", "pick", "putaway", "verify", "age", "slack", "truck_here", "lane_fill", "buffer_fill",
             "info", "next_near", "risk_end")
TASK_KEYS = ("pick", "putaway", "verify", "age", "slack", "truck_here", "lane_fill", "buffer_fill")
TAU = 600.0


def options(base, s, out, k):
    """The step's options: (index of the decision that can change, robot, [(decisions, task, (src, dst)), ...]).
    The first option is the base policy's own; None if nothing can change this step."""
    ex = [i for i, d in enumerate(out) if d.get("action") == "EXECUTE" and d.get("robot_id") is not None]
    if not ex:
        return None
    i0 = ex[0]
    d0 = out[i0]
    robot = next((r for r in s.idle_robots() if r["id"] == d0["robot_id"]), None)
    task0 = s.task(d0["task_id"])
    if robot is None or task0 is None:
        return None
    mine = {d0.get("source"), d0.get("destination")} - {None}
    taken = {x for d in out for x in (d.get("source"), d.get("destination")) if x} - mine
    busy_tasks = {d.get("task_id") for d in out}
    alts = []
    for task in base.candidate_tasks(s, taken):
        if task["task_id"] in busy_tasks:
            continue
        ep = base.endpoints(s, task, taken)
        if ep is None:
            continue
        alts.append((s.dist(robot["pos"], s.pos(ep[0] or ep[1])), task["task_id"], task, ep))
    alts.sort(key=lambda a: (a[0], a[1]))
    opts = [(out, task0, (d0.get("source"), d0.get("destination")))]
    for _, tid, task, ep in alts[:k - 1]:
        alt = list(out)
        alt[i0] = {"robot_id": d0["robot_id"], "task_id": tid, "action": "EXECUTE", "source": ep[0], "destination": ep[1]}
        opts.append((alt, task, ep))
    return i0, robot, opts


def features(base, sim, s, robot, task, ep, starts):
    """Feature dict of sending `robot` to `task` with endpoints ep; starts: first-stop positions of the step's
    startable tasks (for next_near)."""
    src, dst = ep
    first = s.pos(src or dst)
    end = s.pos(dst) if dst else first
    f = dict.fromkeys(DFEATURES, 0.0)
    f["dist"] = s.dist(robot["pos"], first) / 10.0
    f["leg"] = s.dist(first, end) / 10.0 if src and dst else 0.0
    tf = base.task_features(s, task)
    for key in TASK_KEYS:
        f[key] = float(tf.get(key, 0.0))
    rec = s.records
    if sim is not None:
        seen, val = set(), 0.0
        for c in sim.leg_cells({"from": tuple(robot["pos"]), "to": tuple(first)}):
            for sid in sim.visible(c):
                if sid in seen:
                    continue
                seen.add(sid)
                ot = rec[sid].get("observed_t")
                val += min(1.0, (s.t - (ot if ot is not None else 0.0)) / TAU)
        f["info"] = val / 10.0
        cell = sim.grid.nearest_free(sim.grid.to_cell(end), set())
        risky = 0
        for sid in sim.visible(cell):
            r = rec[sid]
            if r.get("observed_t") is None or r.get("updated_t", 0.0) > r["observed_t"]:
                risky += 1
        f["risk_end"] = risky / 5.0
    f["next_near"] = sum(1 for p in starts if p != first and math.dist(p, end) <= 6.0) / 5.0
    return f


def option_features(base, sim, s, robot, opts):
    """Feature vectors (lists in DFEATURES order) of every option of a step."""
    starts = [s.pos(ep[0] or ep[1]) for _, _, ep in opts]
    for task in base.candidate_tasks(s, set()):
        ep = base.endpoints(s, task, set())
        if ep:
            starts.append(s.pos(ep[0] or ep[1]))
    out = []
    for _, task, ep in opts:
        f = features(base, sim, s, robot, task, ep, starts)
        out.append([round(f[k], 4) for k in DFEATURES])
    return out


class Distilled:
    def __init__(self, base, cfg, model, k=3):
        self.base, self.k, self.sim = base, int(k), None
        if list(model["features"]) != list(DFEATURES):
            raise SystemExit("distilled model: feature list differs from lib/sched_distil.DFEATURES")
        self.w = [float(model["w"][f]) / float(model["scale"][f]) for f in DFEATURES]
        self.alt_bias = float(model.get("alt_bias", 0.0))     # any option other than the base one
        m = model.get("margin", 0.0)                          # an option must beat the base one by more (None: never)
        self.margin = float("inf") if m is None else float(m)
        self.name = f"distilled-{base.name}"
        self.stats = {"steps": 0, "scored": 0, "changed": 0}

    def __getattr__(self, name):
        if name.startswith("__") or name == "base":     # copy.deepcopy probes dunders on an empty object
            raise AttributeError(name)
        return getattr(self.base, name)

    def on_event(self, ev, s):
        react = getattr(self.base, "on_event", None)
        return react(ev, s) if react else None

    def plan(self, s):
        out = self.base.plan(s)
        got = options(self.base, s, out, self.k)
        if got is None:
            return out
        self.stats["steps"] += 1
        _, robot, opts = got
        if len(opts) == 1:
            return out
        xs = option_features(self.base, self.sim, s, robot, opts)
        sc = [sum(w * x for w, x in zip(self.w, row)) + (self.alt_bias if i else 0.0) for i, row in enumerate(xs)]
        self.stats["scored"] += 1
        best, bv = 0, self.margin
        for i in range(1, len(sc)):
            if sc[i] - sc[0] > bv + 1e-9:
                best, bv = i, sc[i] - sc[0]
        if best:
            self.stats["changed"] += 1
        return opts[best][0]
