"""Robot controller: executes WES decisions and reports what its camera sees.

Roles
  transport  PUTAWAY / PICK / RELOCATE: drive to the source, check the carton's label
             with the camera, pick, drive to the destination, check that it is free, place.
  patrol     VERIFY: drive to a slot and report what is there. With "patrol.idle_sweep"
             (gen_world --patrol-sweep) an idle patrol also sweeps the rack faces and
             reports every slot it passes (OBSERVATION_RESULT); otherwise it waits.
  Passive reads (scenario key "passive_reads": true): a transport also reports the rack labels
  its camera passes while it works (OBSERVATION_RESULT, source "passive"), at most once per slot
  every PASSIVE_REPEAT_S, with the patrol's reading rule (near the camera axis, within read_m).
  With "passive_occlusion": true, a passive read that sees no carton at the slot but another carton in front of
  it on the line of sight (seen at a slant, e.g. from the end aisle) is not reported: the label is hidden, so
  the slot cannot be called empty.
  With "passive_empty_max_slant_deg": A, a passive read is not reported as EMPTY when the line of sight is more
  than A degrees off the slot's facing direction (approach side), e.g. from the end aisle: too oblique to tell.
  With "dst_recheck": true, a destination that looks taken is looked at once more after a look_s pause (standing
  still, facing it) before DESTINATION_OCCUPIED is reported; with look_skip the first read is taken right as the
  robot stops turning and can place a neighboring carton on the slot.
  look_skip (scenario keys "look_skip", "look_skip_s"; lib/look_rule.py): on arriving at a source /
  destination the robot asks the supervisor (LOOK_ASK) whether the WMS had that slot confirmed just
  now; if so it reads the label as soon as it faces the slot, without the look_s pause.
  onsite_scan (scenario key "onsite_scan": N): when the source label does not match, the robot turns in
  place to each slot of the same rack face up to N either side that is within read_m of it, reads its
  label once facing it (one camera frame) and reports it (OBSERVATION_RESULT, source "onsite"), then
  turns back and reads the source again (the carton may have been put back meanwhile).
  CROSSDOCK (dynamic_cross_dock_transit): the carton this robot carries to a shelf goes to an
  outbound lane instead, under the PICK task in the decision.

A robot only knows what its camera shows (labels within read_m); the supervisor
checks that a pick / place is physically possible. A robot does not notice a
placement error: it reports TASK_COMPLETED for the slot it was told.

Decisions (from the WES via the supervisor): EXECUTE, REROUTE, WAIT, CANCEL, REASSIGN.
Events (to the WES): TASK_COMPLETED, TASK_FAILED, ITEM_MISMATCH, SHORT_PICK,
DESTINATION_OCCUPIED, OBSERVATION_RESULT. Messages are delivered instantly.
"""
import json
import os
import math
import sys
from pathlib import Path

from controller import Robot

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))
from nav import GridMap, in_way_of, step_aside  # noqa: E402

CAM_Z = 0.24
CAM_YAW = math.pi / 2      # camera looks left
NEAR_GOAL_M = 0.7          # this close to the goal only the hard stop distance applies
ALONGSIDE_M = 0.4          # a yielding robot waits for a moving robot this close beside / ahead of it
ALONGSIDE_RAD = 0.8        # ... going in about the same direction
PASS_M = 0.4               # robots this close beside the way are passed slowly, steering away
PASS_TURN = 1.5
MOVING_M = 0.01            # a robot that moved this far between two pose broadcasts is moving
SWEEP_ANGLE = 0.3          # patrol reports a slot when it is this close to the camera axis
PASSIVE_PERIOD_S = 0.25    # passive reads: how often a transport looks for readable rack labels
PASSIVE_REPEAT_S = 10.0    # ... and the shortest time between two reports of the same slot
IDLE_PARK_S = 20.0
ARRIVE_M = 0.35            # a path that ends farther than this from the goal is replanned
MAX_RETRIES = 3
NO_TASK = [2, 9, 1e9]      # right-of-way key of a robot without a task (see prio_key)
ASIDE_CONE = 0.8           # a robot stands in another's way when this close to its heading (rad)
ASIDE_MAX_S = 6.0          # give up stepping aside after this long
ASIDE_COOLDOWN_S = 5.0     # and do not step aside again sooner than this


def wrap(a):
    return (a + math.pi) % (2 * math.pi) - math.pi


def main():
    rid = int(sys.argv[sys.argv.index("--id") + 1])
    # SCENARIO_JSON: another scenario file (tools/webots_v4.py runs several scenarios at once)
    cfg = json.loads(Path(os.environ.get("SCENARIO_JSON") or ROOT / "scenario.json").read_text(encoding="utf-8"))
    me = cfg["robots"][rid]
    nav, per = cfg["nav"], cfg["perception"]
    slots = {s["id"]: s for s in cfg["slots"]}
    skus = {s["sku"] for s in cfg["skus"]}
    racks = cfg["racks"]
    grid = GridMap(cfg)
    patrol_ids = [r["id"] for r in cfg["robots"] if r["role"] == "patrol"]

    robot = Robot()
    dt = int(robot.getBasicTimeStep())
    gps = robot.getDevice("gps")
    imu = robot.getDevice("imu")
    emitter = robot.getDevice("emitter")
    receiver = robot.getDevice("receiver")
    for dev in (gps, imu, receiver):
        dev.enable(dt)
    cam = robot.getDevice("camera")
    cam.enable(4 * dt)
    cam.recognitionEnable(4 * dt)
    fov = cam.getFov()
    left = robot.getDevice("left wheel motor")
    right = robot.getDevice("right wheel motor")
    for m in (left, right):
        m.setPosition(float("inf"))
        m.setVelocity(0.0)
    # mixed fleets: a robot's own speed_mps (scenario robots[]) overrides nav.speed_mps
    v_max = float(me.get("speed_mps", nav["speed_mps"])) / nav["wheel_radius"]

    def drive(fwd, turn):
        left.setVelocity(max(-v_max, min(v_max, v_max * (fwd - turn))))
        right.setVelocity(max(-v_max, min(v_max, v_max * (fwd + turn))))

    def send(kind, **kw):
        emitter.send(json.dumps({"kind": kind, "src": rid, **kw}))

    def event(etype, **kw):
        send("EVENT", type=etype, robot_id=rid, **kw)

    def perceive(x, y, yaw):
        out = []
        for obj in cam.getRecognitionObjects():
            model = obj.getModel()
            if model not in skus:
                continue
            # Camera frame (x fwd, y left, z up) -> robot frame (camera yawed left) -> world.
            px, py, pz = obj.getPosition()
            rx, ry = -py, px
            wx = x + math.cos(yaw) * rx - math.sin(yaw) * ry
            wy = y + math.sin(yaw) * rx + math.cos(yaw) * ry
            out.append({"item": model, "pos": (wx, wy), "z": CAM_Z + pz, "dist": math.hypot(wx - x, wy - y)})
        return out

    def view_angle(s, x, y, yaw):
        return wrap(math.atan2(s["pos"][1] - y, s["pos"][0] - x) - yaw - CAM_YAW)

    def visible(s, x, y, yaw, max_angle):
        if math.hypot(s["pos"][0] - x, s["pos"][1] - y) > per["read_m"] or abs(view_angle(s, x, y, yaw)) > max_angle:
            return False
        if s["kind"] == "rack":
            # Labels face the aisle: readable only from the same side of the rack.
            ry = min(racks, key=lambda r: abs(r["y"] - s["pos"][1]))["y"]
            return (y - ry) * (s["pos"][1] - ry) > 0 and abs(y - ry) < 1.6
        return True

    def observe(s, objs):
        hits = [o for o in objs if o["z"] < per["carried_z"]
                and math.hypot(o["pos"][0] - s["pos"][0], o["pos"][1] - s["pos"][1]) <= per["slot_match_m"]]
        return min(hits, key=lambda o: o["dist"])["item"] if hits else "EMPTY"

    box_half = max(cfg["box_size"][0], cfg["box_size"][1]) / 2

    def hidden_by_carton(s, objs, x, y):
        """Another shelved carton lies between the camera and the slot (within a box half-width of the line)."""
        dx, dy = s["pos"][0] - x, s["pos"][1] - y
        d = math.hypot(dx, dy)
        if d < 1e-6:
            return False
        ux, uy = dx / d, dy / d
        for o in objs:
            if o["z"] >= per["carried_z"]:
                continue
            ox, oy = o["pos"][0] - x, o["pos"][1] - y
            along = ox * ux + oy * uy
            if 0.0 < along < d - per["slot_match_m"] and abs(ox * uy - oy * ux) < box_half:
                return True
        return False

    def slant_deg(s, x, y):
        """Angle between the slot's facing direction (towards its approach point) and the slot->camera line."""
        a = s.get("approach")
        if not a:
            return 0.0
        nx, ny = a[0] - s["pos"][0], a[1] - s["pos"][1]
        vx, vy = x - s["pos"][0], y - s["pos"][1]
        dn, dv = math.hypot(nx, ny), math.hypot(vx, vy)
        if dn < 1e-6 or dv < 1e-6:
            return 0.0
        return math.degrees(math.acos(max(-1.0, min(1.0, (nx * vx + ny * vy) / (dn * dv)))))

    poses, moving, prio = {}, set(), {}
    # docs: "task" = right of way by task (default for new worlds); "id" = lower id first (older scenarios).
    by_task = nav.get("traffic_priority", "id") == "task"
    path, goal = [], None
    blocked_since = None
    task, phase, holding = None, None, None
    face_point, timer, waiting_act = None, 0.0, False
    # Patrols start spread out over the faces.
    n_faces = len(cfg["faces"])
    k0 = patrol_ids.index(rid) * n_faces // len(patrol_ids) if rid in patrol_ids else 0
    sweep = {"face": None, "mode": None, "seen": set(), "k": k0 - 1}
    passive = me["role"] == "transport" and bool(cfg.get("passive_reads"))
    passive_occl = bool(cfg.get("passive_occlusion"))
    max_slant = cfg.get("passive_empty_max_slant_deg")
    dst_recheck, rechecked = bool(cfg.get("dst_recheck")), False
    rack_slots = [s for s in slots.values() if s["kind"] == "rack"]
    last_read, next_read = {}, 0.0
    parked, idle_since = False, None
    plan_retries, act_retries = 0, 0
    aside, aside_until, aside_ready, aside_replan = None, 0.0, 0.0, False
    look_skip = bool(cfg.get("look_skip"))
    look_fast = False                  # the supervisor said this look may skip the look_s pause
    frame_s = 4 * dt / 1000.0          # one camera frame (recognition period)
    scan_queue, scan_t0 = [], 0.0
    onsite_n = int(cfg.get("onsite_scan", 0))
    face_ids = {}
    for s in sorted(rack_slots, key=lambda s: s["id"]):
        face_ids.setdefault(s["face"], []).append(s["id"])
    # dynamic_cross_dock_transit: the WMS converts a carried carton only while the robot is driving to the shelf,
    # so the robot also reports when it gets there
    report_looks = bool(cfg.get("dynamic_cross_dock_transit"))

    def set_goal(x, y, target):
        nonlocal goal, blocked_since
        goal, blocked_since = target, None
        p = grid.plan((x, y), target)
        path.clear()
        if p:
            path.extend(p)
        return bool(p)

    def replan_around_others(x, y):
        others = [(p[0], p[1]) for j, p in poses.items() if j != rid and math.hypot(p[0] - x, p[1] - y) < 1.5]
        p = grid.plan((x, y), goal, obstacles=others)
        if p:
            path.clear()
            path.extend(p)

    def prio_key():
        """Right of way (lower wins), as fleet managers rank vehicles: loaded first, then the
        task's priority and deadline; robots without a task or on hold last. Ties: robot id."""
        if task is None or phase == "wait":
            return NO_TASK
        dl = task.get("deadline")
        return [0 if holding else 1, task.get("priority") or 9, dl if dl is not None else 1e9]

    def state():
        send("STATE", task=task["task_id"] if task else None, holding=holding, phase=phase,
             prio=prio_key() if by_task else None)

    def yields_to(j):
        # Keys from the same broadcast for both robots, so every pair agrees on who goes first.
        # A robot that has not reported yet (or "id" mode: none report) counts as without a task.
        return tuple(prio.get(j) or NO_TASK) + (j,) < tuple(prio.get(rid) or NO_TASK) + (rid,)

    def go_slot(x, y, sid, new_phase):
        nonlocal phase, face_point, plan_retries
        phase, face_point, plan_retries = new_phase, slots[sid]["pos"], 0
        set_goal(x, y, slots[sid]["approach"])
        state()

    def finish():
        nonlocal task, phase, parked
        task, phase, parked = None, None, False
        sweep["face"] = None
        state()

    def start(d, x, y):
        nonlocal task, act_retries
        task, act_retries = dict(d["task"]), 0
        if task["task_type"] == "VERIFY":
            go_slot(x, y, task["destination"], "go_verify")
        else:
            go_slot(x, y, task["source"], "go_src")
        print(f"[robot_{rid}] {task['task_id']} {task['task_type']} {task['item_id']} "
              f"{task['source']} -> {task['destination']}")

    while robot.step(dt) != -1:
        t = robot.getTime()
        x, y, _ = gps.getValues()
        if math.isnan(x):
            continue
        yaw = imu.getRollPitchYaw()[2]
        objs = perceive(x, y, yaw)

        while receiver.getQueueLength() > 0:
            msg = json.loads(receiver.getString())
            receiver.nextPacket()
            kind = msg["kind"]
            if kind == "POSES":
                new_poses = {int(k): v for k, v in msg["poses"].items()}
                moving = {j for j, p in new_poses.items()
                          if j in poses and math.hypot(p[0] - poses[j][0], p[1] - poses[j][1]) > MOVING_M}
                poses = new_poses
                prio = {int(k): v for k, v in msg.get("prio", {}).items()}
            elif kind == "LOOK_REPLY":
                if (msg["ok"] and task is not None and msg["task_id"] == task["task_id"] and phase == msg["phase"]
                        and msg["slot"] == (task["source"] if phase == "look_src" else task["destination"])):
                    look_fast = True       # the look ends as soon as the robot faces the slot (motion, below)
            elif kind == "DECISION":
                action = msg["action"]
                if action == "CROSSDOCK":
                    new = msg["task"]
                    if (task is not None and msg["task_id"] == task["task_id"] and holding == new["item_id"]
                            and phase in ("go_dst", "look_dst", "place") and not waiting_act):
                        task = dict(new)
                        go_slot(x, y, task["destination"], "go_dst")
                        print(f"[robot_{rid}] crossdock -> {task['task_id']} {task['destination']}")
                    else:
                        event("TASK_FAILED", task_id=new["task_id"], reason="CROSSDOCK_STALE")
                    continue
                if action == "EXECUTE":
                    if task is None:
                        start(msg, x, y)
                    else:
                        event("TASK_FAILED", task_id=msg["task_id"], reason="BUSY")
                elif task is None or msg["task_id"] != task["task_id"]:
                    continue
                elif action == "REROUTE":
                    task["source"] = msg.get("source", task["source"])
                    task["destination"] = msg.get("destination", task["destination"])
                    task["state_version"] = task.get("state_version", 1) + 1
                    if holding:
                        go_slot(x, y, task["destination"], "go_dst")
                    else:
                        go_slot(x, y, task["source"], "go_src")
                elif action == "WAIT":
                    phase = "wait"
                    path.clear()
                    state()
                elif action in ("CANCEL", "REASSIGN"):
                    if holding:
                        event("TASK_FAILED", task_id=task["task_id"], reason="HOLDING_CARTON", item_id=holding)
                    else:
                        finish()
            elif kind == "ACT_RESULT" and task is not None:
                waiting_act = False
                reason = msg.get("reason")
                if not msg["ok"] and reason == "too_far" and act_retries < MAX_RETRIES:
                    # Stopped short of the slot (e.g. after yielding): drive up again.
                    act_retries += 1
                    go_slot(x, y, msg["slot"], "go_src" if msg["op"] == "pick" else "go_dst")
                elif msg["op"] == "pick":
                    if msg["ok"]:
                        holding = msg["item"]
                        go_slot(x, y, task["destination"], "go_dst")
                    elif reason == "empty":
                        # Taken in the moment between looking and picking.
                        event("SHORT_PICK", task_id=task["task_id"], slot=msg["slot"], item_id=task["item_id"],
                              observed="EMPTY")
                        phase = "wait"
                        state()
                    else:
                        event("TASK_FAILED", task_id=task["task_id"], reason=f"PICK_{reason}",
                              slot=msg["slot"], item_id=task["item_id"])
                        finish()
                elif msg["op"] == "place":
                    if msg["ok"]:
                        event("TASK_COMPLETED", task_id=task["task_id"], task_type=task["task_type"],
                              item_id=holding, expected_item_id=task["item_id"], slot=task["destination"])
                        holding = None
                        finish()
                    else:
                        # Still holding the carton, so the WES has to send it somewhere else.
                        event("DESTINATION_OCCUPIED", task_id=task["task_id"], slot=msg["slot"], item_id=holding,
                              observed="UNKNOWN" if reason == "occupied" else "UNREACHABLE")
                        phase = "wait"
                        state()

        # ---- task phases ----
        if phase in ("go_src", "go_dst", "go_verify") and not path:
            if goal is not None and math.hypot(goal[0] - x, goal[1] - y) > ARRIVE_M and plan_retries < MAX_RETRIES:
                # No path (or it ran out short of the goal): plan again around the others.
                plan_retries += 1
                replan_around_others(x, y)
                continue
            phase = {"go_src": "look_src", "go_dst": "look_dst", "go_verify": "look_verify"}[phase]
            timer = t + per["look_s"]
            look_fast = False
            rechecked = False
            if look_skip and phase in ("look_src", "look_dst"):
                send("LOOK_ASK", task_id=task["task_id"], phase=phase, item=task["item_id"],
                     slot=task["source"] if phase == "look_src" else task["destination"])
            if report_looks:
                state()
        elif phase == "scan" and t >= timer:
            # onsite scan: facing the current target for one camera frame -> read it, then the next one
            if scan_queue:
                o = slots[scan_queue.pop(0)]
                if visible(o, x, y, yaw, fov / 2):
                    event("OBSERVATION_RESULT", slot=o["id"], observed=observe(o, objs), source="onsite")
                    scan_stats[0] += 1
                else:
                    scan_stats[1] += 1
                face_point = slots[scan_queue[0]]["pos"] if scan_queue else slots[task["source"]]["pos"]
                timer = t + frame_s
            else:
                send("SCAN", observed=scan_stats[0], not_visible=scan_stats[1], seconds=round(t - scan_t0, 2))
                s = slots[task["source"]]
                seen = observe(s, objs) if visible(s, x, y, yaw, fov / 2) else "UNREADABLE"
                if seen == task["item_id"]:            # put back meanwhile: pick it after all
                    phase, timer = "pick", t + nav["act_s"]
                else:
                    event("SHORT_PICK" if seen == "EMPTY" else "ITEM_MISMATCH", task_id=task["task_id"],
                          slot=s["id"], item_id=task["item_id"], observed=seen)
                    phase = "wait"
                    state()
        elif phase in ("look_src", "look_dst", "look_verify") and t >= timer:
            sid = {"look_src": task["source"], "look_dst": task["destination"],
                   "look_verify": task["destination"]}[phase]
            s = slots[sid]
            seen = observe(s, objs) if visible(s, x, y, yaw, fov / 2) else "UNREADABLE"
            if phase == "look_verify":
                event("OBSERVATION_RESULT", task_id=task["task_id"], slot=sid, observed=seen, source="verify")
                event("TASK_COMPLETED", task_id=task["task_id"], task_type="VERIFY", slot=sid, item_id=seen)
                finish()
            elif phase == "look_src":
                if seen == task["item_id"]:
                    phase, timer = "pick", t + nav["act_s"]
                elif onsite_n and s["kind"] == "rack" and seen != "UNREADABLE":
                    ids = face_ids[s["face"]]
                    k = ids.index(sid)
                    scan_queue = [o for o in ids[max(0, k - onsite_n):k + onsite_n + 1] if o != sid
                                  and math.hypot(slots[o]["pos"][0] - x, slots[o]["pos"][1] - y) <= per["read_m"]]
                    scan_queue.sort(key=lambda o: abs(slots[o]["pos"][0] - s["pos"][0]))
                    scan_stats, scan_t0 = [0, 0], t
                    phase, timer = "scan", t + frame_s
                    if scan_queue:
                        face_point = slots[scan_queue[0]]["pos"]
                else:
                    event("SHORT_PICK" if seen == "EMPTY" else "ITEM_MISMATCH", task_id=task["task_id"],
                          slot=sid, item_id=task["item_id"], observed=seen)
                    phase = "wait"
                    state()
            else:
                # Cannot see the slot: try anyway, the place itself fails if it is taken.
                if seen in ("EMPTY", "UNREADABLE"):
                    phase, timer = "place", t + nav["act_s"]
                elif dst_recheck and not rechecked:
                    # Looks taken: stand still for a full look and read it again before reporting.
                    rechecked, look_fast = True, False
                    timer = t + per["look_s"]
                else:
                    event("DESTINATION_OCCUPIED", task_id=task["task_id"], slot=sid, item_id=holding,
                          observed=seen)
                    phase = "wait"
                    state()
        elif phase in ("pick", "place") and t >= timer and not waiting_act:
            sid = task["source"] if phase == "pick" else task["destination"]
            send("ACT", op=phase, slot=sid, task_id=task["task_id"], item=task["item_id"], order=task.get("order"))
            waiting_act = True

        # ---- idle behavior ----
        # Transports wait where they finished (the next task is often close by) and park
        # only after IDLE_PARK_S without work.
        if task is not None:
            idle_since = None
        elif idle_since is None:
            idle_since = t
        sweeping = me["role"] == "patrol" and cfg.get("patrol", {}).get("idle_sweep", False)
        if task is None and not sweeping and not parked and t - idle_since >= IDLE_PARK_S:
            set_goal(x, y, me["home"])
            parked = True
        if task is None and sweeping:
            faces = cfg["faces"]
            if sweep["face"] is None or (sweep["mode"] == "pass" and not path):
                sweep["k"] = (sweep["k"] + 1) % len(faces)
                sweep.update(face=faces[sweep["k"]], mode="to_start", seen=set())
                set_goal(x, y, sweep["face"]["start"])
            elif sweep["mode"] == "to_start" and not path:
                goal = sweep["face"]["end"]
                path.append(tuple(sweep["face"]["end"]))
                sweep["mode"] = "pass"
            if sweep["mode"] == "pass":
                fid = sweep["face"]["id"]
                for s in slots.values():
                    if s.get("face") == fid and s["id"] not in sweep["seen"] and visible(s, x, y, yaw, SWEEP_ANGLE):
                        sweep["seen"].add(s["id"])
                        event("OBSERVATION_RESULT", slot=s["id"], observed=observe(s, objs), source="patrol")
        # ---- passive reads: the rack labels this transport's camera passes, while it works ----
        if passive and t >= next_read:
            next_read = t + PASSIVE_PERIOD_S
            for s in rack_slots:
                if t - last_read.get(s["id"], -1e9) >= PASSIVE_REPEAT_S and visible(s, x, y, yaw, SWEEP_ANGLE):
                    seen = observe(s, objs)
                    if seen == "EMPTY" and ((passive_occl and hidden_by_carton(s, objs, x, y))
                                            or (max_slant is not None and slant_deg(s, x, y) > max_slant)):
                        continue
                    last_read[s["id"]] = t
                    event("OBSERVATION_RESULT", slot=s["id"], observed=seen, source="passive")

        # ---- motion ----
        # Stepping aside: yielding by stopping alone can lock robots in a cycle (A waits for B,
        # B for C, ..., back to A). So a robot standing in the way of a stopped robot that has
        # the right of way (and a task) moves out to a free spot nearby, then carries on.
        if phase in (None, "wait", "go_src", "go_dst", "go_verify") and aside is None and t >= aside_ready:
            ahead = [p for j, p in poses.items() if j != rid and j not in moving and yields_to(j)
                     and prio.get(j) not in (None, NO_TASK) and in_way_of((x, y), p, nav["avoid_dist_m"], ASIDE_CONE)]
            if ahead:
                aside = step_aside(grid, (x, y), [p for j, p in poses.items() if j != rid], ahead)
                aside_until, aside_ready, aside_replan = t + ASIDE_MAX_S, t + ASIDE_COOLDOWN_S, bool(path)
        if aside is not None:
            ax, ay = aside
            if math.hypot(ax - x, ay - y) < nav["reach_m"] or t > aside_until:
                aside = None
                if aside_replan and goal is not None:
                    set_goal(x, y, goal)       # back on the way from here
            else:
                err = wrap(math.atan2(ay - y, ax - x) - yaw)
                close = any(math.hypot(p[0] - x, p[1] - y) < nav["stop_dist_m"] and in_way_of(p, (x, y, yaw), 1.0, 0.8)
                            for j, p in poses.items() if j != rid)
                if abs(err) > 0.4:
                    drive(0.0, math.copysign(0.5, err))
                else:
                    drive(0.0 if close else 0.5, 1.5 * err)
                continue
        if phase in ("look_src", "look_dst", "look_verify", "pick", "place", "scan"):
            # Turn so the slot is on the camera side (left).
            fx, fy = face_point
            err = wrap(math.atan2(fy - y, fx - x) - CAM_YAW - yaw)
            drive(0.0, 0.0 if abs(err) < 0.08 else math.copysign(0.3, err))
            if phase == "scan" and abs(err) >= 0.08:
                timer = t + frame_s            # read once facing the target for a camera frame
            if phase.startswith("look") and abs(err) >= 0.08:
                timer = t + per["look_s"]      # look only once facing the slot
            elif phase.startswith("look") and look_fast:
                timer = min(timer, t)          # look_skip: read the label now, without the look_s pause
            continue
        if phase == "wait" or not path:
            drive(0.0, 0.0)
            continue

        tx, ty = path[0]
        reach = nav["goal_reach_m"] if len(path) == 1 else nav["reach_m"]
        if math.hypot(tx - x, ty - y) < reach:
            path.pop(0)
            continue

        heading_to_wp = math.atan2(ty - y, tx - x)
        err = wrap(heading_to_wp - yaw)
        if abs(err) > 0.4:
            # Turning in place cannot hit anyone.
            drive(0.0, math.copysign(0.5, err))
            continue

        # Collision avoidance: yield to robots in the way that have the right of way
        # (yields_to: by task, or by lower id). Side by side in the same direction the
        # yielding robot also waits, so the one with priority pulls ahead instead of the
        # two rubbing along together.
        near_goal = goal is not None and math.hypot(goal[0] - x, goal[1] - y) < NEAR_GOAL_M
        must_stop, back_off, steer, slow = False, False, 0.0, False
        for j, (px, py, pyaw) in poses.items():
            if j == rid:
                continue
            d = math.hypot(px - x, py - y)
            bearing = abs(wrap(math.atan2(py - y, px - x) - heading_to_wp))
            in_way = bearing < 0.8
            give_way = yields_to(j)
            if in_way and (d < nav["stop_dist_m"] or (d < nav["avoid_dist_m"] and give_way and not near_goal)):
                must_stop = True
                back_off |= d < nav["stop_dist_m"] and give_way
            elif (give_way and j in moving and d < ALONGSIDE_M and bearing < math.pi / 2
                  and abs(wrap(pyaw - heading_to_wp)) < ALONGSIDE_RAD):
                must_stop = True
            elif d < PASS_M and bearing < math.pi / 2:
                # Passing close by (the path ignores other robots): slow down and keep away.
                rel = wrap(math.atan2(py - y, px - x) - heading_to_wp)
                steer -= math.copysign(PASS_TURN * (PASS_M - d) / PASS_M, rel)
                slow = True
        if must_stop:
            # Too close: the yielding robot backs up to open a gap.
            drive(-0.4 if back_off else 0.0, 0.0)
            blocked_since = blocked_since if blocked_since is not None else t
            if t - blocked_since > nav["replan_after_s"]:
                replan_around_others(x, y)
                blocked_since = None
            continue
        blocked_since = None
        drive(0.5 if slow else 1.0, 1.5 * err + steer)


if __name__ == "__main__":
    main()
