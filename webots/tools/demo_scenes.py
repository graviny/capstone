"""Demo videos of the WES in Webots (presentation only; no experiment uses this).

    python tools/demo_scenes.py --work DIR prep                 copy of this project for the demo runs (once)
    python tools/demo_scenes.py --work DIR probe  SCENE         headless run, prints what happens when
    python tools/demo_scenes.py --work DIR record SCENE         rendered run with frames (WES_MODULE=demo_wes)
    python tools/demo_scenes.py --work DIR video  SCENE --out FILE.mp4

All runs happen in the copy (DIR/webots): building worlds there never touches this project's tracked files.
The scenes live in SCENES below; a scene's plan (errors, camera, windows) comes from its probe run.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEBOTS = os.environ.get("WEBOTS") or next(
    (str(p) for p in (ROOT.parents[1] / ".runtime/webots/webots", ROOT.parents[2] / ".runtime/webots/webots")
     if p.exists()), "webots")     # this project, or its copy two folders deeper (DIR/webots)
PY = sys.executable
# The final method (experiments/supply_test_study.json B_dyn_look_cl): Hungarian + passive reads + dynamic
# cross-dock (incl. in transit) + look_skip confirmed_lane.
BEST = {"cross_dock": False, "cooperative_replan": False, "recovery_cross_dock": False, "demand_putaway": False,
        "dynamic_cross_dock": True, "dynamic_cross_dock_transit": True, "demand_slotting": False,
        "demand_inbound": False, "demand_inbound_ready": False, "passive_skip_reserved": True,
        "dynamic_cross_dock_buffer": True, "dynamic_risk_cost": True, "dynamic_putaway_credit": True,
        "passive_reads": True, "passive_occlusion": True, "look_skip": "confirmed_lane"}


def work_root(work):
    return Path(work) / "webots"


def prep(work):
    dst = work_root(work)
    if not dst.exists():
        subprocess.run(["rsync", "-a", "--exclude", "logs", "--exclude", "results", "--exclude", "__pycache__",
                        f"{ROOT}/", f"{dst}/"], check=True)
    for f in ("lib/demo_wes.py", "tools/demo_scenes.py", "tools/demo_video.py", "controllers/agent/agent.py"):
        if (ROOT / f).exists():
            shutil.copy2(ROOT / f, dst / f)
    (dst / "logs" / "src").mkdir(parents=True, exist_ok=True)
    return dst


def build_world(w, src, n):
    """worlds/_demo_<src stem>_r<n>.wbt in the copy; the scenario gen_world made (checked against src)."""
    world = w / "worlds" / f"_demo_{src.stem}_r{n}.wbt"
    made_path = w / "logs" / "src" / f"_made_{src.stem}_r{n}.json"
    if not world.exists():
        # with decoration (lights, rack structure, belt rollers, signs): the same behavior, nicer to look at
        deco = json.loads(src.read_text(encoding="utf-8"))
        deco["generator"]["plain"] = False
        deco_path = w / "logs" / "src" / f"_deco_{src.stem}.json"
        deco_path.write_text(json.dumps(deco), encoding="utf-8")
        subprocess.run([PY, "tools/gen_world.py", "--config", str(deco_path), "--transports", str(n)], cwd=w,
                       check=True, stdout=subprocess.DEVNULL)
        shutil.copy2(w / "worlds" / "warehouse.wbt", world)
        shutil.copy2(w / "scenario.json", made_path)
    made = json.loads(made_path.read_text(encoding="utf-8"))
    cfg = json.loads(src.read_text(encoding="utf-8"))
    if made["initial_stock"] != cfg["initial_stock"] or made["slots"] != cfg["slots"]:
        raise SystemExit(f"{src}: world differs from the scenario")
    return world


def run(w, world, cfg, name, render, timeout_s=7200, port=1600):
    scen = w / "logs" / "src" / f"{name}.json"
    scen.write_text(json.dumps(cfg), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("VERIFY_", "ASSIGN_", "WES_", "SUPPLY_"))}
    env.update(QUIT_AT_END="1", WES_MODULE="demo_wes", VERIFY_POLICY="event", WES_SCHEDULER="sched_supply_webots",
               SUPPLY_POLICY=cfg.get("_policy", "B"), SCENARIO_JSON=str(scen), WEBOTS_PYTHON_COMMAND=PY,
               PATH=f"{Path(PY).parent}{os.pathsep}{os.environ.get('PATH', '')}")
    opts = ["--batch", f"--mode={os.environ.get('DEMO_MODE', 'fast')}", "--stdout", "--stderr", f"--port={port}"]
    if render:
        # rendering on, no window: Qt offscreen (--no-rendering freezes the camera images after a few seconds)
        env["QT_QPA_PLATFORM"] = os.environ.get("DEMO_QT", "offscreen")
        # the NVIDIA GPU: with the default (Mesa) renderer the camera images stop updating after the first frames
        env.update(__NV_PRIME_RENDER_OFFLOAD="1", __GLX_VENDOR_LIBRARY_NAME="nvidia",
                   __EGL_VENDOR_LIBRARY_FILENAMES="/usr/share/glvnd/egl_vendor.d/10_nvidia.json")
        if os.environ.get("DEMO_MINIMIZE"):
            opts += ["--minimize"]
    else:
        opts += ["--minimize", "--no-rendering"]
        env["QT_QPA_PLATFORM"] = "offscreen"
    sys.path.insert(0, str(w / "lib"))
    from wes_runner import log_dir_for
    os.environ["QUIT_AT_END"] = "1"
    log = log_dir_for(cfg, f"wms-supply{cfg.get('_policy', 'B')}")
    log = w / "logs" / log.name
    if log.exists():
        shutil.rmtree(log)
    t0 = time.time()
    with open(w / "logs" / f"{name}_webots.txt", "w") as out:
        p = subprocess.run([WEBOTS, *opts, str(world.relative_to(w))], cwd=w, env=env, stdout=out,
                           stderr=subprocess.STDOUT, timeout=timeout_s)
    print(f"{name}: exit {p.returncode}, {time.time() - t0:.0f} s, log {log}")
    return log


def events(log):
    return [json.loads(l) for l in open(log / "events.jsonl", encoding="utf-8") if l.strip()]


# ---------------------------------------------------------------------------------------------------- scenes
SRC = "logs/src/base.json"         # a tuning day (2023-03-06, large layout); not one of the reserved test days


def base(w, n, seconds, name, passive=True, keep_errors=False):
    c = json.loads((w / SRC).read_text(encoding="utf-8"))
    cfg = {**c, "robots": [dict(r) for r in c["robots"][:n]], "seed": 0, "run_name": name,
           "episode": {**c["episode"], "duration_s": float(seconds)}, **BEST, "demo": {}}
    if not keep_errors:
        cfg["initial_record_errors"] = []
        cfg.pop("initial_record_errors_meta", None)
        cfg["record_slip_p"] = 0.0
    if not passive:
        cfg["passive_reads"] = False
        cfg["look_skip"] = None
    return cfg


def light_orders(cfg, units=9, region="R1", extra=()):
    """Demo load: only the first order lines of one region, up to `units` units (4 robots then also have time for
    inbound putaways), plus extra waves [{"wave", "release_t", "lines"}]."""
    kept, n = [], 0
    for wv in sorted(cfg["outbound"]["waves"], key=lambda x: x["release_t"]):
        lines = []
        for ln in wv["lines"]:
            if ln["region"] == region and n < units:
                q = min(ln["qty"], units - n)
                lines.append({**ln, "qty": q})
                n += q
        if lines:
            kept.append({**wv, "lines": lines})
    cfg["outbound"] = {**cfg["outbound"], "waves": kept + list(extra)}
    return cfg


def load_log(log):
    ev, dec = [], []
    for l in open(log / "events.jsonl", encoding="utf-8"):
        if l.strip():
            x = json.loads(l)
            (dec if x.get("kind") == "DECISION" else ev).append(x)
    return ev, dec



def slots_of(cfg):
    return {s["id"]: s for s in cfg["slots"]}


def spare_carton(cfg, not_sku=None):
    """A carton of the last inbound truck (it arrives after the demo ends): taken off the truck, free to be put
    anywhere at t=0. Returns (lpn, sku)."""
    tr = max(cfg["inbound"]["trucks"], key=lambda x: x["arrive_t"])
    if tr["arrive_t"] <= cfg["episode"]["duration_s"]:
        raise SystemExit("the last truck arrives within the demo")
    c = next(c for c in tr["cartons"] if c["sku"] != not_sku)
    tr["cartons"] = [x for x in tr["cartons"] if x["lpn"] != c["lpn"]]
    return c["lpn"], c["sku"]


def ghost(cfg, slot):
    """Record: the slot's carton; real: empty (its carton model goes out of sight)."""
    st = next(s for s in cfg["initial_stock"] if s["slot"] == slot)
    cfg["initial_stock"] = [s for s in cfg["initial_stock"] if s["slot"] != slot]
    cfg["initial_record_errors"].append({"slot": slot, "type": "ghost", "record_sku": st["sku"]})
    cfg["demo"].setdefault("moves", []).append({"lpn": st["lpn"], "hide": True})
    return st


def swap(cfg, slot):
    """Record: the slot's SKU; real: a carton of another SKU."""
    st = next(s for s in cfg["initial_stock"] if s["slot"] == slot)
    lpn, sku = spare_carton(cfg, not_sku=st["sku"])
    cfg["initial_stock"] = [s for s in cfg["initial_stock"] if s["slot"] != slot] + [
        {"slot": slot, "sku": sku, "lpn": lpn}]
    cfg["initial_record_errors"].append({"slot": slot, "type": "swap", "record_sku": st["sku"]})
    cfg["demo"].setdefault("moves", []).extend([{"lpn": st["lpn"], "hide": True}, {"lpn": lpn, "slot": slot}])
    return st, sku


def hidden(cfg, slot):
    """Record: empty; real: a carton on the shelf."""
    lpn, sku = spare_carton(cfg)
    cfg["initial_stock"].append({"slot": slot, "sku": sku, "lpn": lpn})
    cfg["initial_record_errors"].append({"slot": slot, "type": "hidden", "record_sku": None})
    cfg["demo"].setdefault("moves", []).append({"lpn": lpn, "slot": slot})
    return sku


def slot_view(cfg, slot, back=0.9, along=3.2, up=3.0):
    """Camera keyframe looking at a rack slot from above its aisle, a few metres along the aisle (the racks on
    either side do not block the view)."""
    s = slots_of(cfg)[slot]
    ax, ay = s["approach"][0] - s["pos"][0], s["approach"][1] - s["pos"][1]
    n = (ax * ax + ay * ay) ** 0.5 or 1.0
    ax, ay = ax / n, ay / n
    eye = [s["pos"][0] + ax * back - ay * along, s["pos"][1] + ay * back + ax * along, up]
    return {"eye": eye, "target": [s["pos"][0], s["pos"][1], s["z"]]}


def stage(w, W, cfg, n, scene, name, render, windows, camera=(), every=None, port=1600, inset=()):
    """One run of a scene. render False: meta only (planning); True: frames for the video."""
    world = build_world(w, w / SRC, n)
    cfg = json.loads(json.dumps(cfg))
    cfg["run_name"] = f"{scene}_{name}"
    cap = Path(W) / "cap" / scene / name
    if cap.exists():
        shutil.rmtree(cap)
    cfg["demo"]["capture"] = {"dir": str(cap), "frames": render, "camera": list(camera),
                              "windows": [list(x) for x in windows] if render else
                              [[0, cfg["episode"]["duration_s"], every or 31]], "inset": list(inset)}
    run(w, world, cfg, cfg["run_name"], render=render, port=port)
    (cap / "scenario.json").write_text(json.dumps(cfg), encoding="utf-8")
    return cap


def meta(cap):
    return [json.loads(l) for l in open(Path(cap) / "meta.jsonl", encoding="utf-8") if l.strip()]


# ---------------------------------------------------------------------------------------------------- probe facts
def probe_facts(w, tag):
    """Who does what when in a probe run (no errors): rack picks / putaways with their completion, cross-docks."""
    log = next((w / "logs").glob(f"*_{tag}_batch"))
    ev, dec = load_log(log)
    sl = slots_of(json.loads((log / "scenario.json").read_text(encoding="utf-8")))
    done = {}
    for e in ev:
        if e["type"] == "TASK_COMPLETED":
            done.setdefault(e["task_id"], e)
    picks, puts, xdock = [], [], []
    for d in dec:
        tk = d.get("task") or {}
        if d["action"] == "EXECUTE" and tk.get("task_type") == "PICK" and sl.get(tk.get("source"), {}).get("kind") == "rack":
            picks.append({"t": d["t"], "robot": d["robot_id"], "slot": tk["source"], "item": tk["item_id"],
                          "lpn": tk.get("lpn"), "task": d["task_id"], "dst": tk.get("destination"),
                          "done": done.get(d["task_id"], {}).get("t")})
        if d["action"] == "EXECUTE" and tk.get("task_type") == "PUTAWAY" and sl.get(tk.get("destination"), {}).get("kind") == "rack":
            puts.append({"t": d["t"], "robot": d["robot_id"], "slot": tk["destination"], "src": tk.get("source"),
                         "item": tk["item_id"], "task": d["task_id"], "done": done.get(d["task_id"], {}).get("t")})
        if d["action"] == "CROSSDOCK":
            xdock.append({"t": d["t"], "robot": d["robot_id"], "dst": d.get("destination"), "task": d.get("task_id"),
                          "item": tk.get("item_id"), "src": tk.get("source")})
    # arrival at the slot: the robot's first look there (poses.csv phase look_src / look_dst, every 2 s)
    import csv
    rows = [r for r in csv.DictReader(open(log / "poses.csv", encoding="utf-8"))]

    def arrive(x, phase):
        return next((float(r["t"]) for r in rows if int(r["robot"]) == x["robot"] and r["phase"] == phase
                     and float(r["t"]) >= x["t"]), None)
    for x in picks:
        x["arrive"] = arrive(x, "look_src")
    for x in puts:
        x["arrive"] = arrive(x, "look_dst")
    first = {k: next((e["t"] for e in ev if e["type"] == k), None)
             for k in ("TRUCK_ARRIVED", "INBOUND_STAGED", "OUTBOUND_DEPARTED")}
    return {"picks": picks, "puts": puts, "xdock": xdock, "first": first, "events": ev}


def follow(t, rid, offset=(-1.2, -2.2, 6.5), blend=2.0):
    return {"t": t, "follow": rid, "offset": list(offset), "blend_s": blend}


def at(t, view, blend=2.5):
    return {"t": t, **view, "blend_s": blend}


# ---------------------------------------------------------------------------------------------------- the scenes
# Each returns (cfg, robots, windows, camera); spec(meta, cfg) then gives the video's segments and captions from
# what the recorded run actually did.
def ev_time(m, kind, **match):
    for x in m:
        for e in x["events"] + x["decisions"]:
            k = e.get("type") or e.get("action")
            if k == kind and all(e.get(a) == b or e.get("robot_id") == b and a == "robot" for a, b in match.items()):
                return e.get("t", x["t"])
    return None


def pick_choice(facts, skip=0, min_travel=12.0):
    ok = [p for p in facts["picks"] if p["arrive"] and p["arrive"] - p["t"] >= min_travel]
    return ok[skip]


def s01_home(w):
    cfg = base(w, 4, 70, "home")
    cfg["outbound"] = {**cfg["outbound"], "waves": []}
    cfg["inbound"] = {**cfg["inbound"], "trucks": []}
    cfg["demo"]["scatter"] = {"0": [-9.0, -2.0], "1": [-11.5, 0.5], "2": [-13.0, -4.5], "3": [-8.5, -5.5]}
    cam = [{"t": 0, "eye": [-6.5, 1.5, 7.0], "target": [-12.0, -5.0, 0.0]}]
    return cfg, 4, [[0.3, 70, 3]], cam


def s01_spec(m, cfg):
    home = {r["id"]: r["home"] for r in cfg["robots"]}
    t_home = next((x["t"] for x in m if x["t"] > 21 and all(
        abs(r["pos"][0] - home[r["id"]][0]) + abs(r["pos"][1] - home[r["id"]][1]) < 0.3 for r in x["robots"])), m[-1]["t"])
    return {"title": "1. 자기 집 찾아가기", "segments": [[0.5, 3, 1], [3, 20, 5], [20, t_home + 3, 1.5]],
            "captions": [[0, 19.9, "할 일이 없는 로봇 4대가 창고 곳곳에 흩어져 있음"],
                         [20, t_home + 5, "일이 없으면 각자 자기 집(대기 위치)으로 돌아감\n다른 로봇과 마주치면 길을 양보하며 이동"]],
            "ticker": []}


def s02_normal(w, facts):
    cfg = light_orders(base(w, 4, 175, "normal"))
    p = pick_choice(facts)
    u = facts["puts"][0]
    t_in = facts["first"]["TRUCK_ARRIVED"]
    t_out = facts["first"]["OUTBOUND_DEPARTED"]
    lane = slots_of(cfg)[p["dst"]]
    cam = [{"t": 0, "eye": [-12.0, -16.5, 19.0], "target": [1.0, 0.5, 0.0]},
           follow(30.0, p["robot"], blend=2.0),
           at(57.0, {"eye": [-8.5, -2.5, 5.0], "target": [-13.5, 2.8, 0.0]}, 2.0),
           follow(105.0, u["robot"], blend=1.0),
           at(t_out - 4.5, {"eye": [8.0, lane["pos"][1] - 6.0, 5.5], "target": [14.5, lane["pos"][1] + 1.5, 0.0]}, 1.0)]
    info = {"pick": p, "put": u, "t_in": t_in, "t_out": t_out}
    return cfg, 4, [[0.3, t_out + 12, 3]], cam, info


def s02_spec(m, cfg, info):
    p, u, t_in, t_out = info["pick"], info["put"], info["t_in"], info["t_out"]
    return {"title": "2. 정상 입출고",
            "segments": [[0.5, 30, 4], [30, 57, 2], [57, 85, 2.5], [105, t_out - 4, 3], [t_out - 4, t_out + 10, 1.5]],
            "captions": [[0, 29.9, "주문이 들어오면 WES가 로봇마다 가장 가까운 작업을 배정 (헝가리안)"],
                         [30, 56.9, f"로봇 {p['robot']}: 랙 {p['slot']}에서 상품을 꺼내 출고 라인으로"],
                         [57, 85, "입고 트럭 도착 → 컨베이어 → 스캐너가 라벨을 읽고 대기 칸으로"],
                         [105, t_out - 4.1, f"로봇 {u['robot']}: 입고 상자를 랙 {u['slot']}에 넣음\n가는 길에 지나치는 칸의 라벨도 읽어 기록을 확인 (지나가며 읽기)"],
                         [t_out - 4, t_out + 12, "출고 라인에 상자 8개가 모이면 출고 트럭이 싣고 출발"]],
            "ticker": ["EXECUTE", "TASK_COMPLETED", "TRUCK_ARRIVED", "INBOUND_STAGED", "OUTBOUND_DEPARTED"]}


def error_cam(cfg, rid, t0, slot, t_arrive, after=25):
    v = slot_view(cfg, slot)
    return [follow(t0, rid, blend=0.1), at(t_arrive - 5, v, 3.0), follow(t_arrive + 12, rid, blend=3.0)]


def s03_ghost(w, facts):
    cfg = light_orders(base(w, 4, 240, "ghost"))
    p = pick_choice(facts)
    ghost(cfg, p["slot"])
    cfg["demo"]["focus"] = [p["slot"]]
    t_end = min(p["arrive"] + 60, 240)
    return cfg, 4, [[max(0.3, p["t"] - 3), t_end, 3]], error_cam(cfg, p["robot"], p["t"] - 3, p["slot"], p["arrive"]), p


def s04_swap(w, facts):
    cfg = light_orders(base(w, 4, 240, "swap"))
    p0 = pick_choice(facts)
    p = next(x for x in facts["picks"] if x["arrive"] and x["arrive"] - x["t"] >= 8 and x["robot"] != p0["robot"]
             and x["slot"] != p0["slot"])
    st, real = swap(cfg, p["slot"])
    p = {**p, "real": real}
    cfg["demo"]["focus"] = [p["slot"]]
    t_end = min(p["arrive"] + 60, 240)
    return cfg, 4, [[max(0.3, p["t"] - 3), t_end, 3]], error_cam(cfg, p["robot"], p["t"] - 3, p["slot"], p["arrive"]), p


def s05_hidden(w, facts):
    cfg = light_orders(base(w, 4, 300, "hidden"))
    u = facts["puts"][0]
    real = hidden(cfg, u["slot"])
    u = {**u, "real": real}
    cfg["demo"]["focus"] = [u["slot"]]
    t_end = min(u["arrive"] + 60, 300)
    return cfg, 4, [[max(0.3, u["t"] - 3), t_end, 3]], error_cam(cfg, u["robot"], u["t"] - 3, u["slot"], u["arrive"]), u


def err_spec(m, cfg, x, kind, title, intro, found, fix):
    rid, slot = x["robot"], x["slot"]
    # found at the slot (kind), or earlier by a passive read of the slot (the robot itself on approach, or a passer-by)
    t_k = ev_time(m, kind)
    obs = [e for y in m for e in y["events"] if e.get("type") == "OBSERVATION_RESULT"
           and e.get("slot") == slot and e.get("source") == "passive"]
    t_p = obs[0]["t"] if obs else None
    passive_first = t_p is not None and (t_k is None or t_p < t_k)
    t_e = t_p if passive_first else (t_k or x["arrive"])
    if passive_first:
        rp = obs[0]["robot_id"]
        if rp == rid:
            found = f"로봇 {rid}가 {slot}에 다가가며 라벨을 읽음 → 기록과 다름\n→ {kind} 보고"
        elif t_k is not None and t_k - t_p < 8:
            found = (f"지나가던 로봇 {rp}가 먼저 읽어 기록과 다름을 알림 (지나가며 읽기)\n"
                     f"도착한 로봇 {rid}도 확인 → {kind} 보고")
        else:
            found = f"지나가던 로봇 {rp}가 {slot}를 읽어 기록과 다른 것을 먼저 발견 (지나가며 읽기)"
    dec = [e for y in m for e in y["decisions"] if e.get("robot") == rid and e["t"] > t_e
           and e.get("action") in ("EXECUTE", "REROUTE", "CROSSDOCK")]
    ver = [e for e in dec if e.get("type") == "VERIFY"]
    nxt = next((e for e in dec if e.get("type") != "VERIFY"), None)
    if kind == "DESTINATION_OCCUPIED" and nxt and nxt.get("action") == "REROUTE" and nxt.get("dst"):
        fix = fix.replace("다른 빈 칸", f"빈 칸 {nxt['dst']}")
    if kind in ("SHORT_PICK", "ITEM_MISMATCH"):
        # the failed pick line: retried from another slot, or waiting for stock
        tid = next((e["task_id"] for y in m for e in y["decisions"] if e.get("action") == "EXECUTE"
                    and e.get("robot") == rid and e.get("src") == slot), None)
        again = next((e for y in m for e in y["decisions"] if e.get("action") == "EXECUTE"
                      and e.get("task_id") == tid and e["t"] > t_e), None)
        if again:
            fix += f"\n주문 상품은 다른 칸 {again['src']}에서 로봇 {again['robot']}가 다시 꺼냄"
        else:
            fix += "\n재고가 없어 주문은 다음 입고까지 대기"
            if nxt and nxt.get("src"):
                fix += f" · 로봇 {rid}는 다음 작업({nxt['src']})으로"
    t_re = nxt["t"] if nxt else t_e + 8
    t_done = next((e["t"] for y in m for e in y["events"] if e.get("type") == "TASK_COMPLETED"
                   and e.get("robot_id") == rid and e["t"] > t_re), t_re + 25)
    t_end = max(min(t_done + 3, m[-1]["t"]), t_e + 20)
    t0 = m[0]["t"] + 3.5            # skip the camera's first cut
    if t_e - 7 - t0 >= 4:
        caps = [[t0, t_e - 7.1, intro],
                [t_e - 7, t_e - 0.1, f"로봇 {rid}가 {slot} 쪽으로 이동" if passive_first else f"로봇 {rid}가 {slot}에 도착해 실제 칸을 확인"]]
    else:                           # short approach: keep the intro on screen until the error is found
        caps = [[t0, t_e - 0.1, intro]]
    caps += [[t_e, t_e + 6, found]]
    if ver and ver[0]["t"] < t_re:
        near = ", ".join(e["dst"] for e in ver if e["t"] < t_re and e.get("dst"))
        caps += [[t_e + 6, t_re - 0.1, f"WMS가 기록을 고치고, WES가 로봇 {rid}에게\n같은 오류가 있는지 이웃 칸 확인을 지시 ({near})"],
                 [t_re, t_end + 1, fix]]
    else:
        t_re = t_e + 8
        caps += [[t_e + 6, t_end + 1, fix]]
    return {"title": title,
            "segments": [s for s in [[t0, t_e - 7, 1.5], [max(t0, t_e - 7), t_e + 8, 1], [t_e + 8, t_re, 1.5],
                                     [max(t_re, t_e + 8), t_end, 2.5]]
                         if s[1] > s[0]],
            "captions": caps,
            "ticker": [kind, "OBSERVATION_RESULT", "EXECUTE", "REROUTE", "TASK_COMPLETED", "RECORD_FIX", "CANCEL"]}


def s06_slip(w, facts):
    cfg = light_orders(base(w, 4, 700, "slip", passive=True))
    u = facts["puts"][0]
    cfg["demo"]["forced_slips"] = [{"after_t": u["done"] - 2.0}]
    return cfg, 4, u


XDOCK_ORDER = [{"wave": "DEMO-X", "release_t": 125.0, "lines": [
    {"order": "DEMO-X1", "customer": "C-DEMO", "region": "R2", "sku": "0LNUOV-10", "qty": 1}]}]


def s07_cfg(w, seconds):
    """Light load plus one order, released while a robot carries that SKU's only carton (inbound) to the rack."""
    return light_orders(base(w, 4, seconds, "xdock"), extra=XDOCK_ORDER)


def s07_xdock(w, facts, n):
    cfg = s07_cfg(w, 0)
    x = facts["xdock"][0]
    cfg["episode"]["duration_s"] = float(x["t"] + 60)
    cam = [follow(max(0.3, x["t"] - 30), x["robot"], blend=0.1)]
    return cfg, n, [[max(0.3, x["t"] - 30), x["t"] + 60, 3]], cam, x


S08_T = 600.0
TOP_VIEW = {"t": 0, "eye": [0.0, -4.0, 29.0], "target": [0.0, 0.3, 0.0]}


def s08_cfg(w):
    cfg = base(w, 8, S08_T, "all", passive=True, keep_errors=True)
    cfg["record_slip_p"] = 0.02
    return cfg


def s08_highlights(log, cfg, n_max=8, gap=30.0):
    """Moments for the close-up inset, from the planning run: errors found at a slot (ghost, swap, hidden), records
    fixed by a passing robot, cross-docks. Varied kinds first, at least gap seconds apart."""
    ev, dec = load_log(log)
    wl = [json.loads(l) for l in open(log / "wms_log.jsonl", encoding="utf-8") if l.strip()]
    rack = {s["id"] for s in cfg["slots"] if s["kind"] == "rack"}
    c = {"SHORT_PICK": [], "ITEM_MISMATCH": [], "DESTINATION_OCCUPIED": [], "PASSIVE": [], "CROSSDOCK": []}
    for e in ev:
        if e.get("type") in ("SHORT_PICK", "ITEM_MISMATCH", "DESTINATION_OCCUPIED") and e.get("slot") in rack:
            c[e["type"]].append({"t": e["t"], "slot": e["slot"], "robot": e.get("robot_id"), "obs": e.get("observed")})
    obs = {(round(e["t"], 2), e.get("slot")): e for e in ev if e.get("type") == "OBSERVATION_RESULT"}
    for x in wl:
        if x.get("type") == "RECORD_DISCREPANCY" and not x.get("task_id") and x.get("slot") in rack:
            o = obs.get((round(x["t"], 2), x["slot"]))
            if o and o.get("source") == "passive":
                c["PASSIVE"].append({"t": x["t"], "slot": x["slot"], "robot": o["robot_id"],
                                     "exp": x.get("expected"), "obs": x.get("observed")})
    for d in dec:
        if d.get("action") == "CROSSDOCK":
            c["CROSSDOCK"].append({"t": d["t"], "robot": d.get("robot_id"), "dst": d.get("destination")})
    S = lambda v: "빈 칸" if v in (None, "EMPTY") else v
    chosen = []
    order = ["SHORT_PICK", "PASSIVE", "DESTINATION_OCCUPIED", "CROSSDOCK", "ITEM_MISMATCH"]
    ok = lambda x: 20 < x["t"] < S08_T - 70 and all(abs(x["t"] - y["t"]) >= gap for y in chosen)
    while len(chosen) < n_max:
        added = False
        for k in order:
            x = next((x for x in c[k] if ok(x)), None)
            if x and len(chosen) < n_max:
                chosen.append({**x, "kind": k})
                added = True
        if not added:
            break
    for h in chosen:
        k, s, r = h["kind"], h.get("slot"), h.get("robot")
        if k == "SHORT_PICK":
            h["label"], h["caption"] = f"Ghost · {s}", (f"{s}: WMS 기록엔 상품이 있는데 실제로는 빈 칸 (Ghost)\n"
                                                        f"로봇 {r}가 꺼내러 와서 발견 → WMS 기록 수정 · WES가 작업 다시 배정")
        elif k == "ITEM_MISMATCH":
            h["label"], h["caption"] = f"Swap · {s}", (f"{s}: 기록과 다른 상품({h['obs']})이 있음 (Swap)\n"
                                                       f"로봇 {r}가 발견 → WMS 기록 수정 · WES가 작업 다시 배정")
        elif k == "DESTINATION_OCCUPIED":
            h["label"], h["caption"] = f"Hidden · {s}", (f"{s}: 기록엔 빈 칸인데 상자({h['obs']})가 있음 (Hidden)\n"
                                                         f"로봇 {r}가 넣으러 와서 발견 → WMS 기록 수정 · WES가 다른 빈 칸으로 다시 배정")
        elif k == "PASSIVE":
            h["label"], h["caption"] = f"지나가며 읽기 · {s}", (f"{s}: 지나가던 로봇 {r}가 라벨을 읽음 → 기록({S(h['exp'])})과 실제({S(h['obs'])})가 다름\n"
                                                              f"작업 없이 발견하고 WMS 기록을 바로 고침")
        else:
            h["label"], h["caption"] = f"직접 출고 · 로봇 {r}", (f"로봇 {r}가 랙에 넣으러 가던 입고 상자를 주문이 기다림\n"
                                                                f"WES가 목적지를 출고 라인 {h['dst']}로 바꿈 (직접 출고)")
        h["view"] = slot_view(cfg, s) if s else {"follow": r, "offset": [-1.5, -2.5, 4.0]}
    return sorted(chosen, key=lambda h: h["t"])


OUT = Path(os.environ.get("DEMO_OUT", "/home/misys/capstone/demo_videos"))


def video(w, cap, spec, out):
    (Path(cap) / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf-8")
    subprocess.run([PY, str(w / "tools" / "demo_video.py"), "--capture", str(cap), "--spec", str(Path(cap) / "spec.json"),
                    "--out", str(out), "--ffmpeg", str(Path(PY).parent / "ffmpeg")], check=True)


def make(W, scene, port, respec=False):
    w = work_root(W)
    out = OUT / f"{scene}.mp4"
    if respec:                       # reuse the recorded capture: no Webots run
        global stage
        stage = lambda w_, W_, cfg, n, sc, name, *a, **k: Path(W_) / "cap" / sc / name
    if scene == "01_home":
        cfg, n, win, cam = s01_home(w)
        cap = stage(w, W, cfg, n, scene, "rec", True, win, cam, port=port)
        spec = s01_spec(meta(cap), cfg)
    elif scene == "02_normal":
        cfg, n, win, cam, info = s02_normal(w, probe_facts(w, "probe_light_on"))
        cap = stage(w, W, cfg, n, scene, "rec", True, win, cam, port=port)
        spec = s02_spec(meta(cap), cfg, info)
    elif scene in ("03_ghost", "04_swap", "05_hidden"):
        facts = probe_facts(w, "probe_light_on")
        fn = {"03_ghost": s03_ghost, "04_swap": s04_swap, "05_hidden": s05_hidden}[scene]
        cfg, n, win, cam, x = fn(w, facts)
        cap = stage(w, W, cfg, n, scene, "rec", True, win, cam, port=port)
        r, s = x["robot"], x["slot"]
        if scene == "03_ghost":
            spec = err_spec(meta(cap), cfg, x, "SHORT_PICK", "3. 오류 1 · Ghost (Short Pick)",
                            f"WMS 기록: {s}에 {x['item']} 있음  /  실제: 빈 칸\n로봇 {r}가 이 상품을 꺼내러 출발",
                            f"칸이 비어 있음 → 로봇 {r}가 SHORT_PICK 보고",
                            f"WMS가 {s} 기록을 '없음'으로 고침")
        elif scene == "04_swap":
            spec = err_spec(meta(cap), cfg, x, "ITEM_MISMATCH", "4. 오류 2 · Swap (Item Mismatch)",
                            f"WMS 기록: {s}에 {x['item']}  /  실제: {x['real']}\n로봇 {r}가 주문 상품 {x['item']} 꺼내러 출발",
                            f"다른 상품이 있음 → 로봇 {r}가 ITEM_MISMATCH 보고",
                            f"WMS가 {s} 기록을 실제 상품({x['real']})으로 고침")
        else:
            spec = err_spec(meta(cap), cfg, x, "DESTINATION_OCCUPIED", "5. 오류 3 · Hidden (Destination Occupied)",
                            f"WMS 기록: {s} 빈 칸  /  실제: 상자({x['real']})가 있음\n로봇 {r}가 입고 상자를 {s}에 넣으러 출발",
                            f"칸이 이미 차 있음 → 로봇 {r}가 DESTINATION_OCCUPIED 보고",
                            f"WMS가 {s}에 있던 상자를 기록하고\nWES가 들고 있던 상자를 다른 빈 칸으로 다시 배정 (REROUTE)")
    elif scene == "06_slip":
        cfg, n, u = s06_slip(w, probe_facts(w, "probe_light_on"))
        cfg["demo"]["focus"] = [u["slot"]]
        chk = stage(w, W, cfg, n, scene, "check", False, [], port=port)
        mm = meta(chk)
        sl = next(s for x in mm for s in x["slips"])
        a, b = sl["actual"], sl["recorded"]
        obs = [(e["t"], e["robot_id"], e["slot"]) for x in mm for e in x["events"]
               if e.get("type") == "OBSERVATION_RESULT" and e.get("slot") in (a, b) and e["t"] > sl["t"]]
        if not obs:
            raise SystemExit(f"06_slip: the slip {a} -> {b} was not found again within the run")
        t_obs, r_obs, s_obs = obs[0]
        cfg["demo"]["focus"] = [a, b]
        t_end = min(t_obs + 25, cfg["episode"]["duration_s"])
        cfg["episode"]["duration_s"] = t_end
        cam = error_cam(cfg, u["robot"], u["t"] - 3, a, u["done"])[:2] + [
            follow(t_obs - 14, r_obs, blend=2.0), at(t_obs - 3, slot_view(cfg, s_obs), 2.5)]
        win = [[max(0.3, u["t"] - 3), u["done"] + 15, 3], [t_obs - 16, t_end, 3]]
        cap = stage(w, W, cfg, n, scene, "rec", True, win, cam, port=port)
        mm = meta(cap)
        # the slip left the real slot recorded as empty: often the WMS then sends a new carton there
        do = next((e for x in mm for e in x["events"] if e.get("type") == "DESTINATION_OCCUPIED"
                   and e.get("slot") == a and e["t"] > sl["t"]), None)
        rr = do and next((d for x in mm for d in x["decisions"] if d.get("action") == "REROUTE"
                          and d.get("task_id") == do.get("task_id")), None)
        if do:
            before = f"WMS 기록에는 {a}가 빈 칸이라\nWES가 로봇 {do['robot_id']}에게 새 입고 상자를 {a}에 넣으라고 지시"
            after = (f"로봇 {do['robot_id']}가 도착해 읽어보니 이미 상자({do['observed']})가 있음 → DESTINATION_OCCUPIED\n"
                     f"WMS가 {a} 기록을 고치고, WES가 들고 온 상자를 빈 칸 {rr['dst'] if rr else '다른 칸'}로 다시 배정")
        else:
            before = f"나중에 로봇 {r_obs}가 다른 일로 이 앞을 지나감"
            after = f"지나가며 읽기로 {s_obs} 칸을 읽어 기록과 다른 것을 발견\n→ WMS가 기록을 실제대로 고침"
        spec = {"title": "6. 오류 4 · Record Slip",
                "segments": [[u["t"] - 2, u["done"] - 6, 3], [u["done"] - 6, u["done"] + 12, 1],
                             [t_obs - 15, t_obs - 4, 2], [t_obs - 4, t_end, 1]],
                "captions": [[0, u["done"] - 0.1, f"로봇 {u['robot']}가 입고 상자({u['item']})를 랙 {a}에 넣으러 감"],
                             [u["done"], u["done"] + 13, f"실제로는 {a}에 놓았는데\nWMS에는 옆 칸 {b}에 놓은 것으로 기록됨 (기록 실수)"],
                             [t_obs - 15, t_obs - 0.1, before],
                             [t_obs, t_end, after]],
                "ticker": ["SLIP", "OBSERVATION_RESULT", "RECORD_FIX", "TASK_COMPLETED"]}
    elif scene == "07_xdock":
        chk = Path(W) / "cap" / scene / "check" / "meta.jsonl"
        if not (chk.exists() and next((w / "logs").glob(f"*_{scene}_check_batch/summary.json"), None)):
            stage(w, W, s07_cfg(w, 260), 4, scene, "check", False, [], port=port)
        facts = probe_facts(w, f"{scene}_check")
        if not facts["xdock"]:
            raise SystemExit("07_xdock: no cross-dock in the check run")
        cfg, n, win, cam, x = s07_xdock(w, facts, 4)
        cap = stage(w, W, cfg, n, scene, "rec", True, win, cam, port=port)
        t = x["t"]
        spec = {"title": "7. Dynamic Cross-docking (직접 출고)",
                "segments": [[t - 28, t - 5, 2], [t - 5, t + 10, 1], [t + 10, t + 58, 2]],
                "captions": [[0, 124.9, f"로봇 {x['robot']}: 입고 상자({x['item']})를 랙에 넣는 작업을 받아 입고 대기 칸으로 가는 중"],
                             [125, t - 0.1, f"이 상품을 찾는 주문이 새로 들어옴 (랙에는 재고 없음)\n로봇 {x['robot']}는 아직 랙에 넣는 작업 중"],
                             [t, t + 12, f"상자를 집자 WES가 목적지를 바꿈 (주문이 기다리는 상품)\n랙 대신 출고 라인 {x['dst']}로 바로"],
                             [t + 12, t + 60, "랙에 넣었다가 다시 꺼내는 왕복이 사라져 주문이 더 빨리 출고됨"]],
                "ticker": ["CROSSDOCK", "EXECUTE", "TASK_COMPLETED", "OUTBOUND_DEPARTED", "ORDER_RELEASED"]}
    elif scene == "08_all":
        cfg = s08_cfg(w)
        chk = Path(W) / "cap" / scene / "check" / "meta.jsonl"
        if not (chk.exists() and next((w / "logs").glob(f"*_{scene}_check_batch/summary.json"), None)):
            stage(w, W, cfg, 8, scene, "check", False, [], port=port)
        hl = s08_highlights(next((w / "logs").glob(f"*_{scene}_check_batch")), cfg)
        ins = [{"t0": h["t"] - 6, "t1": h["t"] + 8, "id": k, **h["view"]} for k, h in enumerate(hl)]
        cap = stage(w, W, cfg, 8, scene, "rec", True, [[0.3, S08_T, 8]], [TOP_VIEW], port=port, inset=ins)
        mm = meta(cap)
        segs, t0 = [], 1.0
        for h in hl:
            if h["t"] - 7 > t0:
                segs.append([t0, h["t"] - 7, 5])
            segs.append([max(t0, h["t"] - 7), h["t"] + 9, 1.5])
            t0 = h["t"] + 9
        segs.append([t0, S08_T - 1, 5])
        caps = [[0, 60, "로봇 8대 · 처음부터 있던 기록 오류(Ghost/Swap/Hidden) + 운영 중 기록 실수\n"
                        "WES: 헝가리안 배정 + 지나가며 읽기 + 직접 출고 + 확인 생략"]]
        for h in hl:
            caps.append([h["t"] - 7, h["t"] + 9, h["caption"]])
        caps.append([S08_T - 60, S08_T, f"정상 물류 · 복합 오류 대응 · 동적 작업 변경 · 직접 출고가 함께 동작\n"
                                        "기록이 틀린 칸이 운영하는 동안 줄어듦 ({wrong_start}개 → {wrong_end}개)"])
        # general captions between the highlights
        gen = ["빨간 원: WMS 기록이 실제와 다른 칸 · 초록 원: 방금 고친 칸 · 노란 네모: 작은 화면이 보여주는 칸",
               "로봇이 지나가며 읽거나 작업 중 발견하면 WMS 기록을 바로 고침"]
        k = 0
        for a_, b_ in zip([60] + [h["t"] + 9 for h in hl], [h["t"] - 7 for h in hl] + [S08_T - 60]):
            if b_ - a_ > 8:
                caps.append([a_, b_, gen[k % len(gen)]])
                k += 1
        spec = {"title": "8. 최종 통합 시연", "segments": segs, "ring_wrong": True, "show_wrong_count": True,
                "robot_dots": True, "captions": sorted(caps),
                "record_table": {"log": str(next((w / "logs").glob(f"*_{scene}_rec_batch"))), "rows": 7, "fixed_s": 25},
                "insets": [{"t0": h["t"] - 6, "t1": h["t"] + 8, "slot": h.get("slot"), "label": h["label"]} for h in hl],
                "ticker": ["SHORT_PICK", "ITEM_MISMATCH", "DESTINATION_OCCUPIED", "CROSSDOCK", "REROUTE", "CANCEL",
                           "OUTBOUND_DEPARTED", "TRUCK_ARRIVED", "SLIP"]}
    else:
        raise SystemExit(f"unknown scene {scene}")
    video(w, cap, spec, out)
    print(out)

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", required=True)
    ap.add_argument("cmd")
    ap.add_argument("scene", nargs="?")
    ap.add_argument("--port", type=int, default=1600)
    a = ap.parse_args()
    if a.cmd == "prep":
        print(prep(a.work))
    elif a.cmd == "make":
        make(a.work, a.scene, a.port)
    elif a.cmd == "respec":            # recompose a recorded scene with the current captions/segments
        make(a.work, a.scene, a.port, respec=True)
