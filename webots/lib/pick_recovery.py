"""Recovery decisions from WMS reports only; no simulator truth or future orders."""


def before_pick(s, task):
    rb = s.robots.get(task.get("robot_id"))
    return bool(rb and task["status"] in ("ASSIGNED", "IN_PROGRESS")
                and not task["picked"] and not rb["holding"] and not rb.get("trip")
                and rb["task"] == task["task_id"] and rb["phase"] == "go_src")


def buffer_source(s, task, exclude=()):
    """An identified, unreserved carton whose PUTAWAY has not been assigned."""
    if s.lane_free_slot(task["region"], exclude) is None and not (
            task.get("destination") and task["destination"] not in exclude
            and s.records[task["destination"]]["item"] is None
            and s.records[task["destination"]]["reserved_by"] == task["task_id"]):
        return None
    waiting = [t for t in s.tasks.values() if t["task_type"] == "PICK"
               and t["item_id"] == task["item_id"] and t["status"] == "PENDING"] + [task]
    def priority(t):
        return (not bool(t.get("source_errors")),
                t["deadline"] if t["deadline"] is not None else float("inf"),
                t["created_t"], t["queue_seq"])
    if min(waiting, key=priority)["task_id"] != task["task_id"]:
        return None
    cartons = [t for t in s.tasks.values() if t["task_type"] == "PUTAWAY" and t["status"] == "PENDING"
               and t["item_id"] == task["item_id"] and t["source"] not in exclude
               and s.slots[t["source"]]["kind"] == "buffer"
               and s.records[t["source"]]["item"] == task["item_id"]
               and s.records[t["source"]]["reserved_by"] is None]
    return min(cartons, key=lambda t: (t["created_t"], t["queue_seq"]))["source"] if cartons else None


def decisions(s):
    """Replan only after the runner has refreshed robot reports for this step."""
    if not s._w.cooperative_replan:
        return []
    for task in s.tasks.values():
        if not task.get("source_invalidated") or not before_pick(s, task):
            continue
        old = task["source"]
        if s.item_at(old) == task["item_id"]:
            continue
        src = s.pick_source(task, exclude={old})
        base = {"robot_id": task["robot_id"], "task_id": task["task_id"]}
        if src:
            return [{**base, "action": "REROUTE", "source": src,
                     "destination": task["destination"], "recovery": "cooperative"}]
        return [{**base, "action": "REASSIGN", "recovery": "cooperative"}]
    return []
