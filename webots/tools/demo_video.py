"""Compose a demo video from a demo_wes capture: the Webots camera on the left, a smaller WMS / WES panel on the right.
(WMS = the warehouse records; WES = the system that commands the robots.)

    python tools/demo_video.py --capture DIR --spec SPEC.json --out FILE.mp4

SPEC: {"title": "...", "fps": 25,
       "segments": [[t0, t1, speed], ...]        sim seconds shown, and how much faster than real time
       "captions": [[t0, t1, "text"], ...]       bottom caption on the camera picture
       "ticker": ["SHORT_PICK", ...]             event / decision kinds listed in the panel (default: all below)
       "show_wrong_count": true}                 the panel's count of rack slots whose record is wrong
On the camera picture: robot labels, and a ring on every focus slot (red while the WMS record and the real
content differ, green once they agree again). The panel: the focus slots' WMS record next to the real content,
and the latest events. Needs ffmpeg (imageio-ffmpeg) and a Korean font (Noto Sans CJK).
"""
import argparse
import json
import math
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

PANEL_W = 440
FONT = "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc"
FONT_B = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
KR = 1                                       # index of the Korean face in the Noto CJK collections
RED, GREEN, AMBER, GRAY = (226, 61, 61), (46, 170, 90), (240, 170, 40), (150, 150, 150)
ROBOT_COLORS = [(52, 120, 246), (240, 140, 30), (150, 80, 220), (30, 170, 160), (220, 60, 140), (110, 160, 40),
                (90, 90, 200), (200, 120, 60)]


PHASE = {"go_src": "꺼낼 칸으로 이동", "look_src": "칸 확인", "pick": "꺼내는 중", "go_dst": "놓을 곳으로 이동",
         "look_dst": "놓을 칸 확인", "place": "놓는 중", "go_verify": "확인하러 이동", "look_verify": "칸 확인",
         "scan": "주변 칸 읽기"}


def font(size, bold=False):
    return ImageFont.truetype(FONT_B if bold else FONT, size, index=KR)


def look_at_matrix(eye, target):
    f = [t - e for t, e in zip(target, eye)]
    n = math.sqrt(sum(x * x for x in f))
    f = [x / n for x in f]
    left = [-f[1], f[0], 0.0]
    n = math.hypot(left[0], left[1])
    left = [left[0] / n, left[1] / n, 0.0]
    up = [-f[2] * left[1], f[2] * left[0], f[0] * left[1] - f[1] * left[0]]
    return f, left, up


def project(cam, p):
    """Pixel of world point p in the capture camera (x forward, y left, z up), or None behind the camera."""
    f, left, up = cam["_axes"]
    d = [p[i] - cam["eye"][i] for i in range(3)]
    x = sum(d[i] * f[i] for i in range(3))
    if x < 0.1:
        return None
    y = sum(d[i] * left[i] for i in range(3))
    z = sum(d[i] * up[i] for i in range(3))
    k = (cam["w"] / 2) / math.tan(cam["fov"] / 2)
    return cam["w"] / 2 - k * y / x, cam["h"] / 2 - k * z / x, k / x


def short(item):
    if item is None:
        return "없음"
    if item == "UNKNOWN":
        return "확인 필요"
    return str(item)


def describe(e):
    """Korean line for an event or a decision (None: not shown)."""
    r = e.get("robot_id", e.get("robot"))
    rn = f"로봇 {r}" if r is not None else ""
    k = e.get("type") if "event_id" in e else e.get("action")
    s = e.get("slot")
    if k == "SHORT_PICK":
        return k, f"{rn}: {s} 칸이 비어 있음 → 보고", RED
    if k == "ITEM_MISMATCH":
        return k, f"{rn}: {s} 칸에 다른 상품({short(e.get('observed'))}) → 보고", RED
    if k == "DESTINATION_OCCUPIED":
        return k, f"{rn}: 놓을 칸 {s}에 이미 상자가 있음 → 보고", RED
    if k == "OBSERVATION_RESULT":
        how = "지나가며 읽음" if e.get("source") == "passive" else "확인"
        return k, f"{rn}: {s} {how} → {short(e.get('observed'))}", AMBER
    if k == "TASK_COMPLETED":
        what = {"PICK": "꺼내 출고 라인에 놓음", "PUTAWAY": "랙에 넣음"}.get(e.get("task_type"), "작업 완료")
        return k, f"{rn}: {what} ({s})", GREEN
    if k == "TASK_FAILED":
        return k, f"{rn}: 작업 실패 ({e.get('reason')})", RED
    if k == "TRUCK_ARRIVED":
        return k, f"입고 트럭 도착 ({len(e.get('asn', []))}상자)", GRAY
    if k == "INBOUND_STAGED":
        return k, f"입고 상자 → 대기 칸 {s}", GRAY
    if k == "OUTBOUND_DEPARTED":
        return k, f"출고 트럭 {e.get('region')} 출발 ({len(e.get('cartons', []))}상자)", GREEN
    if k == "ORDER_RELEASED":
        return k, f"주문 도착 ({len(e.get('lines', []))}줄)", GRAY
    if k == "EXECUTE":
        what = {"PICK": "꺼내기", "PUTAWAY": "랙에 넣기", "VERIFY": "확인하러 가기",
                "RELOCATE": "옮기기"}.get(e.get("type"), e.get("type"))
        return k, f"WES → {rn}: {what} {e.get('src') or ''} → {e.get('dst') or ''}", (120, 170, 255)
    if k == "REROUTE":
        return k, f"WES → {rn}: 다른 칸으로 변경 → {e.get('dst')}", (120, 170, 255)
    if k == "CROSSDOCK":
        return k, f"WES → {rn}: 랙 대신 출고 라인 {e.get('dst')}로 바로 (직접 출고)", (120, 170, 255)
    if k == "CANCEL":
        return k, f"WES → {rn}: 작업 취소", (120, 170, 255)
    if k == "RECORD_FIX":
        return k, e["text"], (255, 220, 120)
    if k == "SLIP":
        return k, e["text"], RED
    return None


def rebuild_records(log):
    """For a run log: rack slot ids, the WMS record and the real content at t=0, and every later change
    [(t, "rec"|"real", slot, value)], from the scenario (real stock + initial record errors), the WMS log
    (record changes, picks) and the robots' completed placements."""
    sc = json.loads((log / "scenario.json").read_text(encoding="utf-8"))
    rack = {s["id"] for s in sc["slots"] if s["kind"] == "rack"}
    real = {s: None for s in rack}
    for c in sc["initial_stock"]:
        real[c["slot"]] = c["sku"]
    rec = dict(real)
    for e in sc.get("initial_record_errors", ()):
        rec[e["slot"]] = e.get("record_sku")
    ch = []
    for l in open(log / "wms_log.jsonl", encoding="utf-8"):
        x = json.loads(l)
        if x.get("type") == "SLOT" and x.get("slot") in rack:
            ch.append((x["t"], "rec", x["slot"], x.get("new")))
        elif x.get("type") == "TASK_PICKED" and x.get("source") in rack:
            ch.append((x["t"], "pick", x["source"], None))
    for l in open(log / "events.jsonl", encoding="utf-8"):
        e = json.loads(l)
        if e.get("type") == "TASK_COMPLETED" and e.get("slot") in rack and e.get("task_type") != "VERIFY":
            ch.append((e["t"], "real", e["slot"], e.get("item_id")))
    ch.sort(key=lambda c: (c[0], c[1] == "rec"))
    return rack, rec, real, ch


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--capture", required=True, type=Path)
    ap.add_argument("--spec", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args()
    spec = json.loads(a.spec.read_text(encoding="utf-8"))
    meta = [json.loads(l) for l in open(a.capture / "meta.jsonl", encoding="utf-8") if l.strip()]
    fps = spec.get("fps", 25)
    scen = a.capture / "scenario.json"
    sc = json.loads(scen.read_text(encoding="utf-8")) if scen.exists() else {"slots": [], "robots": []}
    slot_pos = {s["id"]: s for s in sc["slots"]}
    home = {r["id"]: r["home"] for r in sc["robots"]}
    ticker_kinds = set(spec.get("ticker") or ())
    # inset close-ups (spec "insets": [{"t0", "t1", "slot", "label"}], frames from insets.jsonl)
    ins_file = a.capture / "insets.jsonl"
    ins_meta = [json.loads(l) for l in open(ins_file, encoding="utf-8") if l.strip()] if ins_file.exists() else []
    ins_times = [x["t"] for x in ins_meta]
    ins_cache = {}

    # Everything that happened up to each frame (events, decisions, record changes of focus slots, slips).
    log, prev = [], {}
    for m in meta:
        for e in m["events"] + m["decisions"]:
            d = describe(e)
            if d and (not ticker_kinds or d[0] in ticker_kinds):
                log.append((m["t"], e.get("t", m["t"]), d[1], d[2]))
        for s in m.get("slips", ()):
            d = describe({"action": "SLIP", "text": f"기록 실수: {s['actual']}에 놓았는데 WMS에는 {s['recorded']}로 기록"})
            log.append((m["t"], s["t"], d[1], d[2]))
        for f in m["focus"]:
            if f["slot"] in prev and prev[f["slot"]] != f["wms"]:
                d = describe({"action": "RECORD_FIX",
                              "text": f"WMS 기록 변경: {f['slot']} {short(prev[f['slot']])} → {short(f['wms'])}"})
                log.append((m["t"], m["t"], d[1], d[2]))
            prev[f["slot"]] = f["wms"]

    # Output frame times from the segments, each shown by the nearest captured frame.
    times = [m["t"] for m in meta]
    plan = []
    for t0, t1, speed in spec["segments"]:
        t = t0
        while t <= t1:
            plan.append((t, speed))
            t += speed / fps
    w, h = meta[0]["cam"]["w"], meta[0]["cam"]["h"]
    W = w + PANEL_W
    a.out.parent.mkdir(parents=True, exist_ok=True)
    enc = subprocess.Popen([a.ffmpeg, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                            "-s", f"{W}x{h}", "-r", str(fps), "-i", "-", "-c:v", "libx264", "-preset", "medium",
                            "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(a.out)],
                           stdin=subprocess.PIPE)
    f_title, f_cap, f_lbl = font(26, True), font(24, True), font(17, True)
    f_h, f_row, f_small = font(22, True), font(18), font(16)
    was_wrong = set()
    # a slot whose carton a robot is moving right now differs from its record until the task completes:
    # that is not a record error, so it is left out of the wrong-slot rings and count
    tasks = {}
    for m in meta:
        for d in m.get("decisions", ()):
            if d.get("task_id") and (d.get("src") or d.get("dst")):
                old_ = tasks.get(d["task_id"], (None, None))
                tasks[d["task_id"]] = (d.get("src") or old_[0], d.get("dst") or old_[1])
        busy = {s for r in m.get("robots", ()) if r.get("task") for s in tasks.get(r["task"], ()) if s}
        m["wrong"] = [s for s in m.get("wrong", ()) if s not in busy]
    # spec "record_table": {"log": run log dir, "rows": N, "fixed_s": S}: a compact table of the rack slots whose
    # WMS record differs from reality (red), the inset's slot first, and slots fixed in the last S sim seconds (green)
    rt = spec.get("record_table")
    if rt:
        _, rec, real, ch = rebuild_records(Path(rt["log"]))
        fixed_at, prev_wrong, k, carried = {}, set(), 0, set()
        for m in meta:
            changed = set()
            while k < len(ch) and ch[k][0] <= m["t"]:
                _, kind, s, v = ch[k]
                if kind == "rec":
                    old = rec[s]
                    rec[s] = v
                    changed.add((s, old))
                    carried.discard(s)
                else:
                    real[s] = v
                    if kind == "pick":     # taken off the shelf; the record follows when the task completes
                        carried.add(s)
                k += 1
            m["wrong"] = [s for s in m["wrong"] if s not in carried]
            cur = set(m["wrong"])
            olds = dict(changed)
            for s in prev_wrong - cur:
                if s in olds and rec[s] == real[s]:
                    fixed_at[s] = (m["t"], olds[s])
                    d = describe({"action": "RECORD_FIX",
                                  "text": f"WMS 기록 수정: {s} {short(olds[s])} → {short(rec[s])} (실제와 일치)"})
                    log.append((m["t"], m["t"], d[1], d[2]))
            prev_wrong = cur
            m["table"] = {"wrong": [(s, rec[s], real[s]) for s in sorted(cur)],
                          "fixed": [(s, fixed_at[s][1], rec[s]) for s in sorted(fixed_at, key=lambda x: -fixed_at[x][0])
                                    if m["t"] - fixed_at[s][0] <= rt.get("fixed_s", 25) and s not in cur]}
        log.sort(key=lambda e: e[1])
    # caption placeholders {wrong_start} / {wrong_end}: the wrong-slot count on the first / last frame
    for c in spec.get("captions", ()):
        c[2] = c[2].replace("{wrong_start}", str(len(meta[0]["wrong"]))).replace("{wrong_end}", str(len(meta[-1]["wrong"])))
    import bisect
    cache = {}
    for t, speed in plan:
        i = min(max(bisect.bisect_left(times, t), 0), len(meta) - 1)
        if i > 0 and abs(times[i - 1] - t) < abs(times[i] - t):
            i -= 1
        m = meta[i]
        if m["frame"] not in cache:
            cache.clear()
            cache[m["frame"]] = Image.open(a.capture / "frames" / m["frame"]).convert("RGB")
        img = Image.new("RGB", (W, h), (24, 27, 33))
        img.paste(cache[m["frame"]], (0, 0))
        dr = ImageDraw.Draw(img, "RGBA")
        cam = dict(m["cam"])
        cam["_axes"] = look_at_matrix(cam["eye"], cam["target"])

        # every rack slot whose record is wrong (spec ring_wrong)
        if spec.get("ring_wrong"):
            for sid in m["wrong"]:
                s = slot_pos[sid]
                p = project(cam, (s["pos"][0], s["pos"][1], s["z"] + 0.07))
                if p and 0 < p[0] < w and 0 < p[1] < h:
                    r = max(7, min(40, 0.3 * p[2]))
                    dr.ellipse([p[0] - r, p[1] - r * 0.8, p[0] + r, p[1] + r * 0.8], outline=RED + (255,), width=3)
        if rt:
            for sid, _, _ in m["table"]["fixed"]:
                s = slot_pos[sid]
                p = project(cam, (s["pos"][0], s["pos"][1], s["z"] + 0.07))
                if p and 0 < p[0] < w and 0 < p[1] < h:
                    r = max(7, min(40, 0.3 * p[2]))
                    dr.ellipse([p[0] - r, p[1] - r * 0.8, p[0] + r, p[1] + r * 0.8], outline=GREEN + (255,), width=3)
        # focus slots
        for f in m["focus"]:
            wrong = f["wms"] != f["real"]
            if wrong:
                was_wrong.add(f["slot"])
            col = RED if wrong else (GREEN if f["slot"] in was_wrong else AMBER)
            p = project(cam, (f["pos"][0], f["pos"][1], f["z"] + 0.07))
            if p and -50 < p[0] < w + 50 and -50 < p[1] < h + 50:
                r = max(10, min(60, 0.32 * p[2]))
                dr.ellipse([p[0] - r, p[1] - r * 0.8, p[0] + r, p[1] + r * 0.8], outline=col + (255,), width=4)
                tw = dr.textlength(f["slot"], font=f_lbl)
                dr.rounded_rectangle([p[0] - tw / 2 - 6, p[1] - r - 30, p[0] + tw / 2 + 6, p[1] - r - 6], 6,
                                     fill=col + (230,))
                dr.text((p[0] - tw / 2, p[1] - r - 29), f["slot"], font=f_lbl, fill=(255, 255, 255))
        # robots
        for rb in m["robots"]:
            p = project(cam, (rb["pos"][0], rb["pos"][1], 0.45))
            if p and 0 < p[0] < w and 0 < p[1] < h:
                col = ROBOT_COLORS[rb["id"] % len(ROBOT_COLORS)]
                if spec.get("robot_dots"):          # top view: robots are small, mark them
                    q = project(cam, (rb["pos"][0], rb["pos"][1], 0.1))
                    if q:
                        dr.ellipse([q[0] - 9, q[1] - 9, q[0] + 9, q[1] + 9], fill=col + (255,), outline=(255, 255, 255, 255), width=2)
                txt = f"R{rb['id']}" + (" ·운반" if rb.get("holding") else "")
                tw = dr.textlength(txt, font=f_lbl)
                dr.rounded_rectangle([p[0] - tw / 2 - 6, p[1] - 26, p[0] + tw / 2 + 6, p[1] - 2], 6,
                                     fill=col + (235,))
                dr.text((p[0] - tw / 2, p[1] - 25), txt, font=f_lbl, fill=(255, 255, 255))
        # inset close-up of the slot where an error is found or fixed
        win = next((x for x in spec.get("insets", ()) if x["t0"] <= t <= x["t1"]), None)
        if win and ins_meta:
            j = min(max(bisect.bisect_left(ins_times, t), 0), len(ins_meta) - 1)
            if j > 0 and abs(ins_times[j - 1] - t) < abs(ins_times[j] - t):
                j -= 1
            im = ins_meta[j]
            if abs(im["t"] - t) < 1.0:
                if im["frame"] not in ins_cache:
                    ins_cache.clear()
                    ins_cache[im["frame"]] = Image.open(a.capture / "frames" / im["frame"]).convert("RGB")
                iw, ih = 500, int(500 * h / w)
                sc = iw / w
                small = ins_cache[im["frame"]].resize((iw, ih))
                # the corner farthest from the slot, so the inset does not hide it
                ix, iy = w - iw - 16, 16
                s0 = slot_pos.get(win.get("slot") or "")
                q0 = s0 and project(cam, (s0["pos"][0], s0["pos"][1], s0["z"]))
                if q0:
                    corners = [(w - iw - 16, 16), (16, 70), (w - iw - 16, h - ih - 130), (16, h - ih - 130)]
                    ix, iy = max(corners, key=lambda c: (c[0] + iw / 2 - q0[0]) ** 2 + (c[1] + ih / 2 - q0[1]) ** 2)
                sd = ImageDraw.Draw(small, "RGBA")
                icam = dict(im["cam"])
                icam["_axes"] = look_at_matrix(icam["eye"], icam["target"])
                bad = im.get("slot") and im["wms"] != im["real"]
                col = RED if bad else GREEN
                if im.get("slot"):
                    q = project(icam, (im["pos"][0], im["pos"][1], im["z"] + 0.07))
                    if q:
                        r = max(10, min(60, 0.32 * q[2])) * sc
                        sd.ellipse([q[0] * sc - r, q[1] * sc - r * 0.8, q[0] * sc + r, q[1] * sc + r * 0.8],
                                   outline=col + (255,), width=3)
                    for rb in m["robots"]:
                        q = project(icam, (rb["pos"][0], rb["pos"][1], 0.45))
                        if q and 0 < q[0] < w and 0 < q[1] < h:
                            rc = ROBOT_COLORS[rb["id"] % len(ROBOT_COLORS)]
                            txt = f"R{rb['id']}"
                            tw = sd.textlength(txt, font=f_small)
                            sd.rounded_rectangle([q[0] * sc - tw / 2 - 4, q[1] * sc - 22, q[0] * sc + tw / 2 + 4, q[1] * sc - 2], 5, fill=rc + (235,))
                            sd.text((q[0] * sc - tw / 2, q[1] * sc - 21), txt, font=f_small, fill=(255, 255, 255))
                img.paste(small, (ix, iy))
                dr.rectangle([ix - 3, iy - 3, ix + iw + 2, iy + ih + 2], outline=col + (255,), width=4)
                lab = win.get("label", "")
                if im.get("slot"):
                    lab = f"{lab}   WMS: {short(im['wms'])} / 실제: {short(im['real'])}"
                tw = dr.textlength(lab, font=f_small)
                dr.rectangle([ix - 3, iy + ih + 2, ix + iw + 2, iy + ih + 30], fill=(0, 0, 0, 190))
                dr.text((ix + 8, iy + ih + 6), lab, font=f_small, fill=(255, 255, 255))
                # where it is on the main view
                s = slot_pos.get(win.get("slot") or "")
                if s:
                    q = project(cam, (s["pos"][0], s["pos"][1], s["z"] + 0.07))
                    if q and 0 < q[0] < w and 0 < q[1] < h:
                        dr.rectangle([q[0] - 16, q[1] - 16, q[0] + 16, q[1] + 16], outline=(255, 210, 60, 255), width=3)
                        cx = ix - 3 if q[0] < ix else (ix + iw + 2 if q[0] > ix + iw else q[0])
                        cy = iy - 3 if q[1] < iy else (iy + ih + 30 if q[1] > iy + ih else q[1])
                        dr.line([q[0], q[1], cx, cy], fill=(255, 210, 60, 200), width=2)
        # title and caption
        title = spec.get("title", "")
        if title:
            tw = dr.textlength(title, font=f_title)
            dr.rounded_rectangle([14, 12, 14 + tw + 24, 56], 10, fill=(0, 0, 0, 150))
            dr.text((26, 14), title, font=f_title, fill=(255, 255, 255))
        cap = next((c[2] for c in spec.get("captions", ()) if c[0] <= t <= c[1]), None)
        if cap:
            lines = cap.split("\n")
            bh = 38 * len(lines) + 14
            dr.rectangle([0, h - bh, w, h], fill=(0, 0, 0, 165))
            for k, ln in enumerate(lines):
                tw = dr.textlength(ln, font=f_cap)
                dr.text(((w - tw) / 2, h - bh + 6 + 38 * k), ln, font=f_cap, fill=(255, 255, 255))

        # panel
        x0 = w + 18
        dr.rectangle([w, 0, W, h], fill=(24, 27, 33))
        dr.text((x0, 14), "WMS · WES 화면", font=f_h, fill=(255, 255, 255))
        spd = f"×{speed:g}" if speed != 1 else "실제 속도"
        dr.text((x0, 46), f"시뮬 시간 {m['t']:6.1f} s   ({spd})", font=f_small, fill=(170, 175, 185))
        y = 84
        if m["focus"]:
            dr.text((x0, y), "칸", font=f_small, fill=(170, 175, 185))
            dr.text((x0 + 92, y), "WMS 기록", font=f_small, fill=(170, 175, 185))
            dr.text((x0 + 262, y), "실제", font=f_small, fill=(170, 175, 185))
            y += 26
            for f in m["focus"]:
                wrong = f["wms"] != f["real"]
                col = RED if wrong else (GREEN if f["slot"] in was_wrong else (60, 64, 72))
                dr.rounded_rectangle([x0 - 6, y - 2, W - 14, y + 50], 8, fill=col + (90,))
                dr.text((x0, y + 12), f["slot"], font=f_row, fill=(255, 255, 255))
                dr.text((x0 + 92, y + 2), short(f["wms"]), font=f_row, fill=(255, 255, 255))
                dr.text((x0 + 262, y + 2), short(f["real"]), font=f_row, fill=(255, 255, 255))
                state = "불일치" if wrong else ("수정됨" if f["slot"] in was_wrong else "일치")
                dr.text((x0 + 92, y + 26), state, font=f_small, fill=col if wrong or f["slot"] in was_wrong
                        else (170, 175, 185))
                y += 58
            y += 6
        if rt:
            tb = m["table"]
            dr.text((x0, y), f"WMS 기록 vs 실제 · 틀린 칸 {len(tb['wrong'])}개", font=f_row,
                    fill=RED if tb["wrong"] else GREEN)
            y += 30
            cx = (x0, x0 + 80, x0 + 212, W - 82)
            for c_, txt in zip(cx, ("칸", "WMS 기록", "실제", "종류")):
                dr.text((c_, y), txt, font=f_small, fill=(170, 175, 185))
            y += 22
            ins_slot = win.get("slot") if win else None
            rows = []
            for s, r_, a_ in tb["wrong"]:
                rows.append((0 if s == ins_slot else 2, s, r_, a_, "불일치"))
            for s, old, new in tb["fixed"]:
                rows.append((0 if s == ins_slot else 1, s, old, new, "수정됨"))
            rows.sort(key=lambda r: r[0])
            n_max = rt.get("rows", 7)
            for pri, s, r_, a_, st in rows[:n_max]:
                col = GREEN if st == "수정됨" else RED
                dr.rounded_rectangle([x0 - 6, y - 1, W - 14, y + 23], 5, fill=col + (70,),
                                     outline=(250, 210, 60) if pri == 0 else None, width=2)
                dr.text((cx[0], y + 1), s, font=f_small, fill=(255, 255, 255))
                if st == "수정됨":     # old record -> fixed record (now matches reality)
                    dr.text((cx[1], y + 1), f"{short(r_)} → {short(a_)}", font=f_small, fill=(255, 255, 255))
                    dr.text((cx[3], y + 1), "수정됨", font=f_small, fill=(160, 240, 180))
                else:
                    dr.text((cx[1], y + 1), short(r_), font=f_small, fill=(255, 255, 255))
                    dr.text((cx[2], y + 1), short(a_), font=f_small, fill=(255, 255, 255))
                    kind = "Ghost" if a_ is None else ("Hidden" if r_ is None else "Swap")
                    dr.text((cx[3], y + 1), kind, font=f_small, fill=(255, 190, 190))
                y += 26
            if len(rows) > n_max:
                dr.text((x0, y), f"… 외 {len(rows) - n_max}칸 (지도에 빨간 원)", font=f_small, fill=(170, 175, 185))
                y += 22
            y += 8
        if rt and m["robots"]:            # compact robot list: two columns
            dr.text((x0, y), "로봇 상태 (WES 명령)", font=f_small, fill=(170, 175, 185))
            y += 24
            for k_, rb in enumerate(m["robots"][:8]):
                st = (PHASE.get(rb.get("phase"), "작업 중") + ("·운반" if rb.get("holding") else "")) if rb.get("task") \
                    else "대기"
                col = ROBOT_COLORS[rb["id"] % len(ROBOT_COLORS)]
                bx, by = x0 + (k_ % 2) * 205, y + (k_ // 2) * 24
                dr.rounded_rectangle([bx, by + 3, bx + 30, by + 21], 4, fill=col)
                dr.text((bx + 4, by + 1), f"R{rb['id']}", font=f_small, fill=(255, 255, 255))
                while dr.textlength(st, font=f_small) > 165:
                    st = st[:-1]
                dr.text((bx + 36, by), st, font=f_small, fill=(225, 228, 235))
            y += 24 * ((min(8, len(m["robots"])) + 1) // 2) + 8
        elif spec.get("robot_list", True) and m["robots"]:
            dr.text((x0, y), "로봇 상태 (WES 명령)", font=f_small, fill=(170, 175, 185))
            y += 24
            for rb in m["robots"][:8]:
                hx, hy = home.get(rb["id"], (None, None))
                if rb.get("task"):
                    st = PHASE.get(rb.get("phase"), "작업 중") + (" · 상자 운반" if rb.get("holding") else "")
                elif hx is not None and abs(rb["pos"][0] - hx) + abs(rb["pos"][1] - hy) < 0.4:
                    st = "대기 (집)"
                else:
                    st = "할 일 없음 → 집으로"
                col = ROBOT_COLORS[rb["id"] % len(ROBOT_COLORS)]
                dr.rounded_rectangle([x0, y + 3, x0 + 30, y + 21], 4, fill=col)
                dr.text((x0 + 4, y + 1), f"R{rb['id']}", font=f_small, fill=(255, 255, 255))
                dr.text((x0 + 40, y), st, font=f_small, fill=(225, 228, 235))
                y += 25
            y += 8
        if spec.get("show_wrong_count") and not rt:
            dr.text((x0, y), f"기록이 틀린 랙 칸: {len(m['wrong'])}개", font=f_row,
                    fill=RED if m["wrong"] else GREEN)
            y += 34
        dr.line([x0, y, W - 18, y], fill=(70, 74, 82), width=1)
        y += 10
        dr.text((x0, y), "최근 이벤트", font=f_small, fill=(170, 175, 185))
        y += 26
        recent = [e for e in log if e[0] <= m["t"]][-max(1, (h - y - 10) // 46):]
        for _, te, text, col in reversed(recent):
            dr.text((x0, y), f"{te:6.1f}s", font=f_small, fill=(140, 145, 155))
            words, line, rows = text.split(" "), "", []
            for wd in words:
                if dr.textlength(line + " " + wd, font=f_small) > PANEL_W - 110 and line:
                    rows.append(line)
                    line = wd
                else:
                    line = (line + " " + wd).strip()
            rows.append(line)
            for k, rw in enumerate(rows[:2]):
                dr.text((x0 + 70, y + 20 * k), rw, font=f_small, fill=col)
            y += 20 * min(2, len(rows)) + 8
            if y > h - 30:
                break
        enc.stdin.write(img.tobytes())
    enc.stdin.close()
    enc.wait()
    print(f"{a.out}: {len(plan)} frames, {len(plan) / fps:.1f} s")


if __name__ == "__main__":
    main()
