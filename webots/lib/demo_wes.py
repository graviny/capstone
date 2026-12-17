"""Demo video capture (WES_MODULE=demo_wes): the team WES (wes_runner.WES) plus what the demo videos need.

Not used by any experiment. The decisions are wes_runner's; this only adds, from the scenario's "demo" block:

  moves    [{"lpn", "slot"} | {"lpn", "hide": true}]  move carton models at t=0 so the 3D scene matches the
           scenario's ground truth (the demo scenario edits initial_stock after the world was built)
  scatter  {"<robot id>": [x, y]}  robots start here instead of at home (they drive home when idle)
  forced_slips [{"after_t": T}]  the first rack put completed at or after T is recorded in a nearby free slot
           (MockWMS._slip with probability 1 once; the other puts keep record_slip_p)
  focus    [slot ids]  slots whose WMS record and real content every frame reports
  capture  {"dir", "windows": [[t0, t1, every_steps], ...], "camera": [keyframe, ...]}
           keyframe: {"t", "eye": [x,y,z], "target": [x,y,z]} or {"t", "follow": rid, "offset": [dx,dy,dz]}
           (camera position blends between keyframes). Frames: <dir>/frames/<n>.jpg, one line each in
           <dir>/meta.jsonl: time, camera, robots, focus slots (WMS record / real), all mismatched rack slots,
           and the events / decisions / record slips since the previous frame.

The real content of a slot is read from the carton models (the supervisor keeps the truth to itself; it moves a
carton's model to the slot whenever it puts one there).
"""
import json
import math
from pathlib import Path

import wes_runner

CAM = "overview_persp"


def look_at(eye, target):
    """Axis-angle rotation of a camera at eye looking at target (x forward, z up); as the supervisor's."""
    fx, fy, fz = (t - e for t, e in zip(target, eye))
    n = math.sqrt(fx * fx + fy * fy + fz * fz)
    fx, fy, fz = fx / n, fy / n, fz / n
    lx, ly = -fy, fx
    n = math.hypot(lx, ly)
    lx, ly = lx / n, ly / n
    ux, uy, uz = -fz * ly, fz * lx, fx * ly - fy * lx
    r = [[fx, lx, ux], [fy, ly, uy], [fz, 0.0, uz]]
    angle = math.acos(max(-1.0, min(1.0, (r[0][0] + r[1][1] + r[2][2] - 1) / 2)))
    s = 2 * math.sin(angle)
    return [(r[2][1] - r[1][2]) / s, (r[0][2] - r[2][0]) / s, (r[1][0] - r[0][1]) / s, angle]


def to_matrix(axis_angle):
    x, y, z, a = axis_angle
    n = math.sqrt(x * x + y * y + z * z) or 1.0
    x, y, z = x / n, y / n, z / n
    c, s, k = math.cos(a), math.sin(a), 1 - math.cos(a)
    return [[c + x * x * k, x * y * k - z * s, x * z * k + y * s],
            [y * x * k + z * s, c + y * y * k, y * z * k - x * s],
            [z * x * k - y * s, z * y * k + x * s, c + z * z * k]]


def to_axis_angle(r):
    a = math.acos(max(-1.0, min(1.0, (r[0][0] + r[1][1] + r[2][2] - 1) / 2)))
    if a < 1e-9:
        return [0.0, 0.0, 1.0, 0.0]
    if math.pi - a < 1e-6:                    # 180 degrees: axis from the diagonal
        x = math.sqrt(max(0.0, (r[0][0] + 1) / 2))
        y = math.sqrt(max(0.0, (r[1][1] + 1) / 2)) * (1 if r[0][1] >= 0 else -1)
        z = math.sqrt(max(0.0, (r[2][2] + 1) / 2)) * (1 if r[0][2] >= 0 else -1)
        return [x, y, z, a]
    s = 2 * math.sin(a)
    return [(r[2][1] - r[1][2]) / s, (r[0][2] - r[2][0]) / s, (r[1][0] - r[0][1]) / s, a]


def mat_mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def transpose(a):
    return [[a[j][i] for j in range(3)] for i in range(3)]


class WES(wes_runner.WES):
    def __init__(self, cfg):
        super().__init__(cfg)
        self.demo = cfg.get("demo") or {}
        self.cfg = cfg
        self.sku_of = {c["lpn"]: c["sku"] for c in cfg["cartons"]}
        self.slots = {s["id"]: s for s in cfg["slots"]}
        self.half_h = cfg["box_size"][2] / 2
        self.at = {(round(s["pos"][0], 2), round(s["pos"][1], 2), round(s["z"] + self.half_h, 2)): sid
                   for sid, s in self.slots.items()}
        self.focus = list(self.demo.get("focus", ()))
        cap = self.demo.get("capture") or {}
        self.windows = [tuple(w) for w in cap.get("windows", ())]
        self.keys = sorted(cap.get("camera", ()), key=lambda k: k["t"])
        # inset close-ups: [{"t0", "t1", "eye", "target" | "follow", "offset", "slot"}]. One camera shoots both:
        # on a capture step the main view is saved and the camera turns to the inset view, on the next step the
        # inset view is saved (frames/i_*.jpg, insets.jsonl) and the camera turns back (an image shows the pose
        # set one step earlier).
        self.insets = sorted(cap.get("inset", ()), key=lambda k: k["t0"])
        self.inset_due = None
        self.bounds = cap.get("bounds", (-16.4, 16.4, -9.4, 9.4))
        self.out_dir = Path(cap["dir"]) if cap.get("dir") else None
        self.frames_on = cap.get("frames", True)        # False: meta.jsonl only (planning runs, no rendering)
        if self.out_dir:
            (self.out_dir / "frames").mkdir(parents=True, exist_ok=True)
            self.meta = open(self.out_dir / "meta.jsonl", "w", encoding="utf-8")
        self.forced = [dict(f) for f in self.demo.get("forced_slips", ())]
        if self.forced:
            orig = self.wms._slip

            def slip(task, dst):
                f = next((f for f in self.forced if not f.get("used") and self.wms.t >= f["after_t"]), None)
                if f is None or task["task_type"] == "PICK" or self.wms.slots[dst]["kind"] != "rack":
                    return orig(task, dst)
                f["used"] = True
                keep, self.wms.slip_p = self.wms.slip_p, 1.0
                try:
                    return orig(task, dst)
                finally:
                    self.wms.slip_p = keep
            self.wms._slip = slip
        self.sup = None
        self.step = 0
        self.frame = 0
        self.pending_ev, self.pending_dec = [], []
        self.slips_seen = 0
        self.smooth = {}

    # ---------------------------------------------------------------- hooks
    def on_event(self, ev):
        super().on_event(ev)
        if ev.get("type") != "OBSERVATION_RESULT" or ev.get("slot") in self.focus or not self.frames_on:
            self.pending_ev.append(ev)

    def decide(self, t, robots):
        out = super().decide(t, robots)
        if self.sup is None:
            self._start(t)
        self.step += 1
        for d in out:
            task = d.get("task") or {}
            self.pending_dec.append({"t": round(t, 2), "action": d.get("action"), "robot": d.get("robot_id"),
                                     "task_id": d.get("task_id") or task.get("task_id"),
                                     "type": task.get("task_type"), "item": task.get("item_id"),
                                     "src": d.get("source") or task.get("source"),
                                     "dst": d.get("destination") or task.get("destination"),
                                     "reason": d.get("reason")})
        win = next((w for w in self.windows if w[0] <= t <= w[1]), None)
        if not win:
            self.pending_ev, self.pending_dec = [], []
        if self.out_dir and win:
            self._camera(t, robots)
            if self.inset_due is not None:
                self._capture_inset(t, self.inset_due)
                self.inset_due = None
            if self.step % int(win[2]) == 0:
                self._capture(t, robots)
                ins = next((k for k in self.insets if k["t0"] <= t <= k["t1"]), None)
                if ins is not None and self.frames_on and not self.use_view:
                    pose = self._resolve(ins, {r["id"]: r["pos"] for r in robots})
                    if pose is not None:
                        self._aim(*pose)
                        self.inset_due = (ins, pose)
        return out

    # ---------------------------------------------------------------- set-up
    def _start(self, t):
        from controller import Robot
        self.sup = Robot.created
        dt = int(self.sup.getBasicTimeStep())
        for m in self.demo.get("moves", ()):
            node = self.sup.getFromDef(f"BOX_{m['lpn']}")
            if m.get("hide"):
                node.getField("translation").setSFVec3f([300.0, 300.0 + self.frame, self.half_h])
                self.frame += 1
            else:
                s = self.slots[m["slot"]]
                node.getField("translation").setSFVec3f([s["pos"][0], s["pos"][1], s["z"] + self.half_h])
        self.frame = 0
        for rid, xy in (self.demo.get("scatter") or {}).items():
            r = self.cfg["robots"][int(rid)]
            node = self.sup.getFromDef(r["def"])
            z = node.getField("translation").getSFVec3f()[2]
            node.getField("translation").setSFVec3f([xy[0], xy[1], z])
            node.resetPhysics()
        self.cam_node = None
        children = self.sup.getSelf().getField("children")
        for k in range(children.getCount()):
            node = children.getMFNode(k)
            if node.getTypeName() == "Camera" and node.getField("name").getSFString() == CAM:
                self.cam_node = node
        # Moving the camera inside the supervisor robot does not reach the renderer: the whole supervisor robot
        # (cameras, emitter, receiver; range -1, so its place does not matter) moves instead.
        self.self_node = self.sup.getSelf()
        if self.cam_node is not None:
            self.cam_local = (self.cam_node.getField("translation").getSFVec3f(),
                              to_matrix(self.cam_node.getField("rotation").getSFRotation()))
        self.cam = self.sup.getDevice(CAM)
        self.view_node = None
        root = self.sup.getRoot().getField("children")
        for k in range(root.getCount()):
            if root.getMFNode(k).getTypeName() == "Viewpoint":
                self.view_node = root.getMFNode(k)
        self.use_view = (self.demo.get("capture") or {}).get("source", "camera") == "view"
        if self.out_dir and not self.use_view and self.frames_on:
            self.cam.enable(dt)
            self.cam_info = {"w": self.cam.getWidth(), "h": self.cam.getHeight(), "fov": self.cam.getFov()}
        if self.out_dir and not self.frames_on:
            self.cam_info = {"w": None, "h": None, "fov": None}
        elif self.out_dir and self.use_view:
            self.cam_info = {"w": None, "h": None, "fov": self.view_node.getField("fieldOfView").getSFFloat()}
        self.cam_pose = ([0.0, 0.0, 0.0], [1.0, 0.0, 0.0])
        self.boxes = {lpn: self.sup.getFromDef(f"BOX_{lpn}") for lpn in self.sku_of}

    # ---------------------------------------------------------------- camera
    def _resolve(self, k, pos):
        if "follow" in k:
            p = pos.get(k["follow"])
            if p is None:
                return None
            sm = self.smooth.get(k["follow"])
            sm = p if sm is None else (sm[0] + 0.15 * (p[0] - sm[0]), sm[1] + 0.15 * (p[1] - sm[1]))
            self.smooth[k["follow"]] = sm
            o = k.get("offset", (-3.0, -3.0, 3.5))
            x0, x1, y0, y1 = self.bounds      # keep the camera inside the walls
            return ([min(max(sm[0] + o[0], x0), x1), min(max(sm[1] + o[1], y0), y1), o[2]],
                    [sm[0], sm[1], 0.3])
        return list(k["eye"]), list(k["target"])

    def _camera(self, t, robots):
        if not self.keys or self.cam_node is None:
            return
        pos = {r["id"]: r["pos"] for r in robots}
        k0 = max((k for k in self.keys if k["t"] <= t), key=lambda k: k["t"], default=self.keys[0])
        k1 = min((k for k in self.keys if k["t"] > t), key=lambda k: k["t"], default=None)
        a = self._resolve(k0, pos)
        if a is None:
            return
        eye, tgt = a
        if k1 is not None and k1.get("blend_s"):
            start = k1["t"] - k1["blend_s"]
            if t > start:
                b = self._resolve(k1, pos)
                if b is not None:
                    u = (t - start) / k1["blend_s"]
                    u = u * u * (3 - 2 * u)
                    eye = [x + u * (y - x) for x, y in zip(eye, b[0])]
                    tgt = [x + u * (y - x) for x, y in zip(tgt, b[1])]
        self.cam_pose = (eye, tgt)
        if self.use_view:
            self.view_node.getField("position").setSFVec3f(eye)
            self.view_node.getField("orientation").setSFRotation(look_at(eye, tgt))
            return
        self._aim(eye, tgt)
        self.cam_pose = (eye, tgt)

    def _aim(self, eye, tgt):
        tc, rc = self.cam_local
        rr = mat_mul(to_matrix(look_at(eye, tgt)), transpose(rc))
        pos = [eye[i] - sum(rr[i][k] * tc[k] for k in range(3)) for i in range(3)]
        self.self_node.getField("translation").setSFVec3f(pos)
        self.self_node.getField("rotation").setSFRotation(to_axis_angle(rr))

    def _capture_inset(self, t, due):
        ins, (eye, tgt) = due
        self.inset_n = getattr(self, "inset_n", 0) + 1
        name = f"i_{self.inset_n:06d}.jpg"
        self.cam.saveImage(str(self.out_dir / "frames" / name), 88)
        if not hasattr(self, "inset_meta"):
            self.inset_meta = open(self.out_dir / "insets.jsonl", "w", encoding="utf-8")
        real = self._real()
        s = ins.get("slot")
        line = {"t": round(t, 3), "frame": name, "cam": {**self.cam_info, "eye": eye, "target": tgt},
                "id": ins.get("id"), "slot": s,
                "pos": self.slots[s]["pos"] if s else None, "z": self.slots[s]["z"] if s else None,
                "wms": self.wms.rec[s]["item"] if s else None, "real": real.get(s) if s else None}
        self.inset_meta.write(json.dumps(line) + "\n")
        self.inset_meta.flush()

    # ---------------------------------------------------------------- frames
    def _real(self):
        real = {}
        for lpn, node in self.boxes.items():
            x, y, z = node.getField("translation").getSFVec3f()
            sid = self.at.get((round(x, 2), round(y, 2), round(z, 2)))
            if sid:
                real[sid] = self.sku_of[lpn]
        return real

    def _capture(self, t, robots):
        self.frame += 1
        name = f"{self.frame:06d}.jpg"
        if not self.frames_on:
            name = None
        elif self.use_view:
            self.sup.exportImage(str(self.out_dir / "frames" / name), 88)
        else:
            self.cam.saveImage(str(self.out_dir / "frames" / name), 88)
        if self.demo.get("debug") and not self.use_view and self.frames_on:
            import hashlib
            img = self.cam.getImage()
            self.debug = {"sp": self.cam.getSamplingPeriod(), "hash": hashlib.md5(img).hexdigest()[:8] if img else None}
        real = self._real()
        rec = self.record_snapshot()
        wrong = sorted(s for s, v in rec.items() if self.slots[s]["kind"] == "rack" and v != real.get(s))
        slips = self.wms.record_slips[self.slips_seen:]
        self.slips_seen = len(self.wms.record_slips)
        busy = {r["id"]: r for r in robots}
        line = {"t": round(t, 3), "frame": name, "cam": {**self.cam_info, "eye": self.cam_pose[0],
                                                          "target": self.cam_pose[1],
},
                "robots": [{"id": r["id"], "pos": [round(r["pos"][0], 3), round(r["pos"][1], 3)],
                            "task": r.get("task"), "phase": r.get("phase"), "holding": r.get("holding")}
                           for r in busy.values()],
                "focus": [{"slot": s, "pos": self.slots[s]["pos"], "z": self.slots[s]["z"], "wms": self.wms.rec[s]["item"],
                           "real": real.get(s)} for s in self.focus],
                "debug": getattr(self, "debug", None), "wrong": wrong, "events": self.pending_ev, "decisions": self.pending_dec, "slips": slips}
        self.meta.write(json.dumps(line) + "\n")
        self.meta.flush()
        self.pending_ev, self.pending_dec = [], []
