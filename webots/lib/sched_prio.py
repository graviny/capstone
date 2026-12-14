"""Stock-wait-aware pairing (probe v11): H (distance Hungarian), but putaways are not starved.

The WMS queues PICKs (priority 1) before PUTAWAYs (priority 2), and the schedulers pair from the oldest 30 startable
tasks (sched_learned.MAX_TASKS). With many startable PICKs the window holds no putaway at all, the inbound buffer
stays full, the belt stops and the PICKs then wait for stock (probe v10: 66-84% of the PICK waiting time). Here:

    window      the usual 30, plus up to extra_put startable putaways (those whose item has PICKs waiting first,
                then the oldest)
    cost        distance (m) - bonus;  bonus of a PUTAWAY = w_put + w_buf x (share of buffer slots in use)
                                                           + w_demand if PICKs of its item are waiting

Weights in metres. Defaults are set by hand; tools/cem_prio.py learns them (model file {"w_put", "w_demand",
"w_buf"}).

    sched = Scheduler(cfg, w_put=3, w_demand=10, w_buf=10, extra_put=10)
"""
import sched_hungarian


class Scheduler(sched_hungarian.Scheduler):
    def __init__(self, cfg, w_put=3.0, w_demand=10.0, w_buf=10.0, extra_put=10):
        super().__init__(cfg)
        self.w_put, self.w_demand, self.w_buf, self.extra_put = float(w_put), float(w_demand), float(w_buf), int(extra_put)
        self.name = f"prio-{self.name}"
        self._t, self._demand, self._fill = None, {}, 0.0
        self.buffer = [sl["id"] for sl in cfg["slots"] if sl["kind"] == "buffer"]

    def refresh(self, s):
        if self._t == s.t:
            return
        self._t = s.t
        self._demand = {}
        for t in s.pending_tasks():
            if t["task_type"] == "PICK":
                self._demand[t["item_id"]] = self._demand.get(t["item_id"], 0) + 1
        self._fill = (sum(1 for x in self.buffer if s.records[x]["item"]) / len(self.buffer)) if self.buffer else 0.0

    def candidate_tasks(self, s, taken=()):
        self.refresh(s)
        base = super().candidate_tasks(s, taken)
        if self.extra_put <= 0:
            return base
        have = {t["task_id"] for t in base}
        puts = [t for t in s.pending_tasks() if t["task_type"] == "PUTAWAY" and t["task_id"] not in have]
        puts.sort(key=lambda t: (0 if self._demand.get(t["item_id"]) else 1, t["created_t"]))
        add = []
        for t in puts:
            if self.endpoints(s, t, taken) is not None:
                add.append(t)
                if len(add) >= self.extra_put:
                    break
        return base + add

    def task_bonus(self, s, task):
        if task["task_type"] != "PUTAWAY":
            return 0.0
        self.refresh(s)
        return self.w_put + self.w_buf * self._fill + (self.w_demand if self._demand.get(task["item_id"]) else 0.0)
