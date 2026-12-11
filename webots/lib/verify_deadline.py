"""A verify deadline shared by every assignment policy.

A VERIFY task that has been pending for `deadline_s` or longer goes, before the policy plans, to the nearest
idle robot of its role (oldest task first). The policy then plans as usual without that robot and that task.
So a policy cannot gain throughput by leaving record checks undone, and every policy is held to the same rule.

With enforce=False it only measures: how many VERIFY tasks were pending past the deadline (late) and the
oldest pending age seen. The same counts are kept when it enforces (a task is late only while no robot is
free to take it).

    sched = Deadline(inner_scheduler, deadline_s=600)          # wraps any scheduler with plan / on_event
"""


class _View:
    """The scheduler's view without the robots, tasks and slots the deadline step already used."""

    def __init__(self, s, robots, tasks, slots):
        self._s, self._robots, self._tasks, self._slots = s, robots, tasks, slots

    def idle_robots(self):
        return [r for r in self._s.idle_robots() if r["id"] not in self._robots]

    def pending_tasks(self):
        return [t for t in self._s.pending_tasks() if t["task_id"] not in self._tasks]

    def slots_with(self, item, exclude=()):
        return self._s.slots_with(item, exclude=set(exclude) | self._slots)

    def __getattr__(self, name):
        if name.startswith("__") or name == "_s":   # copy.deepcopy probes dunders on an empty object
            raise AttributeError(name)
        return getattr(self._s, name)


class Deadline:
    def __init__(self, sched, deadline_s=600.0, enforce=True):
        self.sched, self.deadline_s, self.enforce = sched, float(deadline_s), enforce
        self.late_ids, self.forced, self.max_age = set(), 0, 0.0

    def plan(self, s):
        verify = [t for t in s.pending_tasks() if t["task_type"] == "VERIFY"]
        due = []
        for t in verify:
            age = s.t - t["created_t"]
            self.max_age = max(self.max_age, age)
            if age >= self.deadline_s:
                self.late_ids.add(t["task_id"])
                due.append(t)
        if not (self.enforce and due):
            return self.sched.plan(s)
        has_patrol = getattr(self.sched, "has_patrol", False)
        idle = list(s.idle_robots())
        out, robots, tasks, slots = [], set(), set(), set()
        for t in sorted(due, key=lambda t: t["created_t"]):
            dst = t["destination"]
            if dst in slots or s.records[dst]["reserved_by"] not in (None, t["task_id"]):
                continue
            role = "patrol" if has_patrol else "transport"
            cands = [r for r in idle if r["role"] == role and r["id"] not in robots]
            if not cands:
                continue
            robot = min(cands, key=lambda r: s.dist(r["pos"], s.pos(dst)))
            robots.add(robot["id"])
            tasks.add(t["task_id"])
            slots.add(dst)
            out.append({"robot_id": robot["id"], "task_id": t["task_id"], "action": "EXECUTE",
                        "source": None, "destination": dst})
        self.forced += len(out)
        rest = self.sched.plan(_View(s, robots, tasks, slots)) if out else self.sched.plan(s)
        return out + [d for d in rest if d.get("task_id") not in tasks or d.get("action") != "EXECUTE"]

    def stats(self):
        return {"deadline_s": self.deadline_s, "enforce": self.enforce, "late": len(self.late_ids),
                "forced": self.forced, "max_pending_age_s": round(self.max_age, 1)}

    def __getattr__(self, name):
        if name.startswith("__") or name == "sched":   # copy.deepcopy probes dunders on an empty object
            raise AttributeError(name)
        return getattr(self.sched, name)
