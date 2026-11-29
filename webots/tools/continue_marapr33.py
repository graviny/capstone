"""Continue the bounded 33-day experiment after the interactive session ends.

Waits for full train models and the already-running WES error validation, then
runs paired ES/CEM error validation, error test, and optional nominal cells.
"""
import datetime as dt
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEADLINE = dt.datetime.fromisoformat("2026-11-30T10:45:00+09:00")
MODEL = (ROOT / "models/marapr33_es_full_r0.json", ROOT / "models/marapr33_cem_full_r0.json")
LEDGER = ROOT / "logs/marapr33_webots_ledger.json"
DRIVER = ROOT / "tools/run_marapr33_webots.py"
ANALYZE = ROOT / "tools/analyze_marapr33.py"
OUTPUTS = [*MODEL, ROOT / "experiments/marapr33_webots_report.json",
           ROOT / "experiments/marapr33_webots_results.md"]


def now():
    return dt.datetime.now(DEADLINE.tzinfo)


def ready():
    try:
        if not all(len(json.loads(p.read_text())["history"]) == 2 for p in MODEL):
            return False
        runs = json.loads(LEDGER.read_text())["runs"]
        days = set(json.loads((ROOT / "experiments/split_marapr33_rl.json").read_text())["validation"])
        complete = {r["date"] for r in runs if r["part"] == "validation" and r["condition"] == "errors"
                    and r["policy"] == "verify" and r["status"] == "complete"}
        if complete != days:
            return False
        proc = subprocess.run(["pgrep", "-f", "^/home/misys/capstone/.runtime/rl-venv/bin/python tools/run_marapr33_webots.py"],
                              capture_output=True)
        return proc.returncode != 0
    except (FileNotFoundError, KeyError, json.JSONDecodeError):
        return False


def complete(part, conditions, policies):
    runs = json.loads(LEDGER.read_text())["runs"]
    days = json.loads((ROOT / "experiments/split_marapr33_rl.json").read_text())[part]
    got = {(r["part"], r["date"], r["condition"], r["policy"]) for r in runs if r["status"] == "complete"}
    expected = {(part, d, c, p) for d in days for c in conditions for p in policies}
    missing = expected - got
    if missing:
        print(f"missing cells: {sorted(missing)}", flush=True)
    return not missing


def stage(part, conditions, policies):
    if now() >= DEADLINE:
        print("submission deadline reached before stage", part, conditions, policies, flush=True)
        return False
    cmd = [sys.executable, str(DRIVER), "--parts", part, "--conditions", *conditions,
           "--policies", *policies, "--timeout-s", "7200", "--deadline-kst", "2026-11-30T10:45:00"]
    print("RUN", " ".join(cmd), now().isoformat(), flush=True)
    subprocess.run(cmd, cwd=ROOT, check=False)
    subprocess.run([sys.executable, str(ANALYZE)], cwd=ROOT, check=False)
    checkpoint(f"Record {part} {','.join(conditions)} Webots pilot progress")
    return complete(part, conditions, policies)


def checkpoint(message):
    paths = [str(p.relative_to(ROOT)) for p in OUTPUTS if p.exists()]
    if not paths:
        return
    subprocess.run(["git", "add", "--", *paths], cwd=ROOT, check=True)
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=ROOT).returncode:
        subprocess.run(["git", "commit", "-m", message], cwd=ROOT, check=True)


def cleanup_generated_world():
    running = subprocess.run(["pgrep", "-f", "^/home/misys/capstone/.runtime/rl-venv/bin/python tools/run_marapr33_webots.py"],
                             capture_output=True).returncode == 0
    if not running:
        subprocess.run(["git", "restore", "--", "scenario.json", "worlds/warehouse.wbt",
                        "worlds/.warehouse.wbproj", "textures/gen"], cwd=ROOT, check=True)


def main():
    try:
        while now() < DEADLINE and not ready():
            time.sleep(60)
        if not ready():
            print("training or baseline validation incomplete at deadline", flush=True)
            return
        checkpoint("Record completed matched 27-day ES and CEM training")
        if not stage("validation", ["errors"], ["cem", "es"]):
            return
        # The models and comparison were fixed before any held-out test cell ran.
        if not stage("test", ["errors"], ["verify", "cem", "es"]):
            return
        if not stage("validation", ["nominal"], ["cem", "es"]):
            return
        stage("test", ["nominal"], ["cem", "es"])
        print("orchestrator finished", now().isoformat(), flush=True)
    finally:
        cleanup_generated_world()


if __name__ == "__main__":
    main()
