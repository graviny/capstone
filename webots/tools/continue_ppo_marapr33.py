"""Unattended continuation of the PPO exploratory comparison until the submission cutoff.

A. When models/ppo_marapr33_r0/bc.npz exists: freeze it (frozen_bc.*), lite comparison on
   validation (WES, linear, CEM, ES, BC), Webots validation (errors condition) of BC.
B. When PPO training has finished or FREEZE_AT has passed: freeze best.npz (best validation
   checkpoint so far) as frozen_ppo.*, lite comparison on validation with all six policies,
   Webots validation (errors) of PPO.
C. Only after B froze both: copy the test scenarios, lite comparison on test, Webots test
   (errors) of BC and PPO. Nothing starts after DEADLINE.
Every result is EXPLORATORY. Log: logs/ppo_orchestrator.txt
"""
import datetime as dt
import hashlib
import json
import shutil
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KST = dt.timezone(dt.timedelta(hours=9))
FREEZE_AT = dt.datetime(2026, 11, 30, 4, 0, tzinfo=KST)
DEADLINE = dt.datetime(2026, 11, 30, 10, 45, tzinfo=KST)
PY = "/home/misys/capstone/.runtime/ppo-venv/bin/python"
M = ROOT / "models/ppo_marapr33_r0"
EXP = ROOT / "experiments"
CODEX_LOGS = Path("/home/misys/capstone/capstone-cem-rl/webots/logs")
STATE = ROOT / "logs/ppo_orchestrator_state.json"


def now():
    return dt.datetime.now(KST)


def log(msg):
    print(now().isoformat(timespec="seconds"), msg, flush=True)


def state():
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def mark(key, **kw):
    s = state()
    s[key] = {"at": now().isoformat(timespec="seconds"), **kw}
    STATE.write_text(json.dumps(s, indent=1) + "\n")


def sh(cmd):
    log("RUN " + " ".join(cmd))
    r = subprocess.run(cmd, cwd=ROOT)
    log(f"EXIT {r.returncode}")
    return r.returncode == 0


def freeze(src, name):
    dst = M / f"frozen_{name}.npz"
    shutil.copyfile(src, dst)
    sh([PY, "tools/export_ppo_json.py", str(dst)])
    return hashlib.sha256(dst.read_bytes()).hexdigest()


def training_done():
    r = subprocess.run(["pgrep", "-f", "^/home/misys/capstone/.runtime/ppo-venv/bin/python tools/train_ppo.py"], capture_output=True, text=True)
    return not r.stdout.strip()


def webots(parts, policies):
    if now() >= DEADLINE:
        log("deadline passed; skip Webots")
        return False
    return sh([PY, "tools/run_ppo_webots.py", "--parts", *parts, "--conditions", "errors", "--policies", *policies,
               "--timeout-s", "7200", "--deadline-kst", DEADLINE.strftime("%Y-%m-%dT%H:%M:%S")])


def compare(part, with_ppo, workers=4):
    cmd = [PY, "tools/compare_lite.py", "--scenarios", f"logs/marapr33_nominal/{part}/*.json",
           f"logs/marapr33_errors/{part}/*.json", "--seeds", "0", "1", "2", "--bc", str(M / "frozen_bc.npz"),
           "--workers", str(workers), "--out", str(EXP / f"ppo_lite_{part}{'' if with_ppo else '_bc_only'}"),
           "--title", f"lite_sim {part} exploratory comparison"]
    if with_ppo:
        cmd += ["--ppo", str(M / "frozen_ppo.npz")]
    return sh(cmd)


def main():
    EXP.mkdir(exist_ok=True)
    log("orchestrator start")
    # A
    while not (M / "bc.npz").exists():
        time.sleep(60)
    if "bc_frozen" not in state():
        mark("bc_frozen", sha256=freeze(M / "bc.npz", "bc"))
    if "A_compare" not in state() and compare("validation", False):
        mark("A_compare")
    if "A_webots" not in state() and webots(["validation"], ["bc"]):
        mark("A_webots")
    # B
    while not training_done() and now() < FREEZE_AT:
        time.sleep(120)
    if "ppo_frozen" not in state():
        hist = json.loads((M / "history.json").read_text())
        mark("ppo_frozen", sha256=freeze(M / "best.npz", "ppo"), best=hist.get("best"),
             training_finished=training_done(), iterations_done=len(hist["iterations"]))
    if "B_compare" not in state() and compare("validation", True, workers=8 if training_done() else 4):
        mark("B_compare")
    if "B_webots" not in state() and webots(["validation"], ["ppo"]):
        mark("B_webots")
    # C: test only after both policies are frozen
    for c in ("nominal", "errors"):
        dst = ROOT / f"logs/marapr33_{c}/test"
        if not dst.exists():
            shutil.copytree(CODEX_LOGS / f"marapr33_{c}/test", dst)
    mark("test_copied")
    if "C_compare" not in state() and compare("test", True, workers=8 if training_done() else 4):
        mark("C_compare")
    if "C_webots" not in state() and webots(["test"], ["bc", "ppo"]):
        mark("C_webots")
    log("orchestrator done")


if __name__ == "__main__":
    main()
