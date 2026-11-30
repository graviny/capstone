"""Check that Webots runs headless on this machine: one short episode (120 simulated s) of the team WES.

    python tools/remote_webots_smoke.py [--webots PATH] [--seconds 120] [--timeout-s 900]

Writes results/webots_smoke.json (status, time, Webots version, log tail on failure). The tracked
scenario.json, worlds/warehouse.wbt and textures/gen are restored with git at the end.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPLIT = "experiments/split_marapr33_rl.json"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--webots", default=os.environ.get("WEBOTS", "webots"))
    ap.add_argument("--seconds", type=float, default=120.0)
    ap.add_argument("--timeout-s", type=int, default=900)
    a = ap.parse_args()
    out = {"webots": a.webots, "seconds": a.seconds}
    t0 = time.time()
    try:
        out["version"] = subprocess.run([a.webots, "--version"], capture_output=True, text=True, timeout=120).stdout.strip()
        subprocess.run([sys.executable, "tools/gen_world.py", "--config", SPLIT, "--plain", "--date", "2023-04-21",
                        "--seed", "43", "--duration", f"{a.seconds:g}"], cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
        env = {**os.environ, "WES_MODULE": "wes_runner", "WES_SCHEDULER": "sched_verify", "VERIFY_POLICY": "event",
               "QUIT_AT_END": "1", "WEBOTS_PYTHON_COMMAND": sys.executable}
        env.pop("ASSIGN_WEIGHTS", None)
        attempts = [("default", env)]
        if sys.platform.startswith("linux"):
            off = {**env, "QT_QPA_PLATFORM": "offscreen"}          # no display needed (as on the lab server)
            attempts = [("offscreen", off)]
            if Path("/tmp/.X11-unix/X0").exists():                   # a desktop session (e.g. RustDesk) is running
                disp = {**env, "DISPLAY": env.get("DISPLAY") or ":0"}
                disp.pop("QT_QPA_PLATFORM", None)
                attempts.append(("display", disp))
        (ROOT / "results").mkdir(exist_ok=True)
        log = ROOT / "results" / "webots_smoke_stdout.txt"
        out["attempts"] = []
        for name, e in attempts:
            started = time.time()
            with log.open("w") as stream:
                proc = subprocess.run([a.webots, "--batch", "--mode=fast", "--minimize", "--no-rendering", "--stdout",
                                       "--stderr", "worlds/warehouse.wbt"], cwd=ROOT, env=e, stdout=stream,
                                      stderr=subprocess.STDOUT, timeout=a.timeout_s)
            runs = [p for p in (ROOT / "logs").glob("2023-04-21_*_batch") if p.stat().st_mtime >= started - 1]
            summ = [p / "summary.json" for p in runs if (p / "summary.json").is_file()]
            tail = log.read_text(errors="replace")[-3000:]
            out["attempts"].append({"mode": name, "exit_code": proc.returncode, "ok": bool(summ),
                                    "wall_s": round(time.time() - started, 1), "stdout_tail": None if summ else tail})
            out["exit_code"] = proc.returncode
            if summ:
                s = json.loads(summ[0].read_text(encoding="utf-8"))
                out.pop("stdout_tail", None)
                out.update(status="ok", mode=name, log_dir=str(summ[0].parent.relative_to(ROOT)),
                           duration_s=s.get("duration_s"),
                           units_processed=s.get("research_metrics", {}).get("units_processed"))
                break
            out.update(status="failed: no summary.json", stdout_tail=tail)
    except subprocess.TimeoutExpired:
        out["status"] = f"timeout after {a.timeout_s} s"
    except Exception as e:  # noqa: BLE001
        out["status"] = f"failed: {e!r}"
    finally:
        subprocess.run(["git", "restore", "--", "scenario.json", "worlds/warehouse.wbt", "worlds/.warehouse.wbproj",
                        "textures/gen"], cwd=ROOT, check=False)
    out["wall_s"] = round(time.time() - t0, 1)
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "webots_smoke.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print("webots smoke:", out["status"], f"({out['wall_s']} s)")
    return 0 if out["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
