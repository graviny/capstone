"""When a robot may skip the stop-and-look at a slot (look_skip; LiteSim and the Webots supervisor share this rule).

The label check itself still happens at that moment, so a wrong record is caught there as before; only the
look_s pause is dropped.

  "confirmed":      the WMS had the slot confirmed by a read within window_s, the record has not changed since,
                    and it matches what the task expects (the item at a source, empty at a destination)
  "confirmed_lane": "confirmed", and an outbound lane destination recorded empty also counts (lanes are
                    robot-only: the worker errors move rack cartons, a lane slot is emptied by its truck)
  "approach":       always (optimistic bound: the label is always read on the final approach)
"""
MODES = (None, "confirmed", "confirmed_lane", "approach")


def skip_ok(mode, window_s, rec, slot_kind, phase, item, t):
    """rec: the WMS record of the slot (or None); phase: "look_src" or "look_dst"; item: the task's item."""
    if mode not in MODES:
        raise ValueError(f"look_skip: {mode}")
    if not mode or phase not in ("look_src", "look_dst"):
        return False
    if mode == "approach":
        return True
    want = item if phase == "look_src" else None
    if (mode == "confirmed_lane" and phase == "look_dst" and rec is not None and slot_kind == "outbound"
            and rec["item"] is None):
        return True
    return not (rec is None or rec["observed_t"] is None or rec["observed_t"] < rec["updated_t"]
                or t - rec["observed_t"] > window_s or rec["item"] != want)
