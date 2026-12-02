"""Resumable Webots validation/test runs of the frozen BC/PPO policies (sched_ppo_webots).
Copied from run_marapr33_webots.py; own ledger, own worktree. Original docstring:
Resumable, paired Webots validation/test runs for the 33-day pilot.

Run only after both training models exist. Saves a ledger after every episode.
The exact generated fault scenario is copied over gen_world's nominal scenario.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEBOTS = Path("/home/misys/capstone/.runtime/webots/webots")
PYTHON = Path("/home/misys/capstone/.runtime/ppo-venv/bin/python")
SPLIT = ROOT / "experiments/split_marapr33_rl.json"
LEDGER = ROOT / "logs/ppo_webots_ledger.json"
RUN_NAME = "marapr33rl"
MODEL = {"bc": ROOT / "models/ppo_marapr33_r0/frozen_bc.json",
         "ppo": ROOT / "models/ppo_marapr33_r0/frozen_ppo.json",
         # multi-seed picks (tools/select_ppo.py): r0 = original PPO, r1 = grouped rollouts + group baseline
         "ppo_r0": ROOT / "models/ppo_marapr33_r0/selection_frozen.json",
         "ppo_r1": ROOT / "models/ppo_marapr33_r1/selection_frozen.json",
         # r2: PPO outputs the linear weights every 300 s (tools/train_ppo_weights.py --select)
         "ppo_r2": ROOT / "models/ppo_marapr33_r2_cont/selection_0300_frozen.json",
         # r1 variants (tools/train_ppo_group.py): r3 gamma = 1, r4 BC auxiliary loss, r5 lr 1e-3
         "ppo_r3": ROOT / "models/ppo_marapr33_r3/selection_frozen.json",
         "ppo_r4": ROOT / "models/ppo_marapr33_r4/selection_frozen.json",
         "ppo_r5": ROOT / "models/ppo_marapr33_r5/selection_frozen.json"}
POLICIES = {"bc": "sched_ppo_webots", "ppo": "sched_ppo_webots", "ppo_r0": "sched_ppo_webots",
            "ppo_r1": "sched_ppo_webots", "ppo_r2": "sched_ppo_weights_webots",
            "ppo_r3": "sched_ppo_webots", "ppo_r4": "sched_ppo_webots", "ppo_r5": "sched_ppo_webots"}
# r2 replications (training seeds 1-3) and decision-period variants; same trainer and inference as ppo_r2
for _r in ("r2_s1", "r2_s2", "r2_s3", "r2_p150", "r2_p600"):
    MODEL[f"ppo_{_r}"] = ROOT / f"models/ppo_marapr33_{_r}/selection_frozen.json"
    POLICIES[f"ppo_{_r}"] = "sched_ppo_weights_webots"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(ledger):
    LEDGER.write_text(json.dumps(ledger, indent=2) + "\n", encoding="utf-8")


def log_folder(cfg, policy):
    sys.path.insert(0, str(ROOT / "lib"))
    from wes_runner import log_dir_for
    if POLICIES[policy] == "sched_ppo_weights_webots":
        import sched_ppo_weights_webots
        os.environ["PPO_WEIGHTS_JSON"] = str(MODEL[policy])
        scheduler = sched_ppo_weights_webots.Scheduler(cfg)
    else:
        import sched_ppo_webots
        os.environ["PPO_POLICY_JSON"] = str(MODEL[policy])
        scheduler = sched_ppo_webots.Scheduler(cfg)
    os.environ["QUIT_AT_END"] = "1"
    return log_dir_for(cfg, "wms-" + scheduler.name)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--parts", nargs="+", choices=("validation", "test"), default=["validation", "test"])
    ap.add_argument("--policies", nargs="+", choices=POLICIES, default=["bc", "ppo"])
    ap.add_argument("--conditions", nargs="+", choices=("nominal", "errors"), default=["nominal", "errors"])
    ap.add_argument("--timeout-s", type=int, default=7200)
    ap.add_argument("--deadline-kst", default="2026-11-30T11:00:00")
    args = ap.parse_args()
    for p in args.policies:
        if p in MODEL and not MODEL[p].is_file():
            ap.error(f"missing trained model: {MODEL[p]}")
    deadline = dt.datetime.fromisoformat(args.deadline_kst).replace(tzinfo=dt.timezone(dt.timedelta(hours=9)))
    split = json.loads(SPLIT.read_text())
    ledger = json.loads(LEDGER.read_text()) if LEDGER.exists() else {"split_sha256": digest(SPLIT), "runs": []}
    assert ledger["split_sha256"] == digest(SPLIT)
    completed = {(r["part"], r["date"], r["condition"], r["policy"]) for r in ledger["runs"] if r["status"] == "complete"}
    original = {p: (ROOT / p).read_bytes() for p in ("scenario.json", "worlds/warehouse.wbt")}
    try:
        for part in args.parts:
            for day in split[part]:
                seed = 43 if part == "validation" else 54
                with (ROOT / "logs/ppo_webots_generate.txt").open("a") as gen_log:
                    subprocess.run([str(PYTHON), "tools/gen_world.py", "--config", str(SPLIT), "--date", day,
                                    "--seed", str(seed), "--plain"], cwd=ROOT, check=True, stdout=gen_log)
                for condition in args.conditions:
                    level = 0 if condition == "nominal" else 0.065
                    source = ROOT / f"logs/marapr33_{condition}/{part}/{day}_s{seed}_l{level:g}.json"
                    cfg = json.loads(source.read_text())
                    cfg["run_name"] = RUN_NAME
                    (ROOT / "scenario.json").write_text(json.dumps(cfg), encoding="utf-8")
                    for policy in args.policies:
                        key = (part, day, condition, policy)
                        if key in completed:
                            continue
                        if dt.datetime.now(deadline.tzinfo) >= deadline:
                            print("deadline reached; stopping before next run", flush=True)
                            return
                        output = log_folder(cfg, policy)
                        if output.exists():
                            # Preserve partial logs for diagnosis before a retry.
                            backup = output.with_name(output.name + ".partial-" + dt.datetime.now().strftime("%Y%m%d%H%M%S"))
                            output.rename(backup)
                        env = os.environ.copy()
                        env.update(WEBOTS_HOME=str(WEBOTS.parent), WEBOTS_PYTHON_COMMAND="/usr/bin/python3",
                                   QT_QPA_PLATFORM="offscreen", WES_MODULE="wes_runner",
                                   WES_SCHEDULER=POLICIES[policy], VERIFY_POLICY="event", QUIT_AT_END="1")
                        env.pop("ASSIGN_WEIGHTS", None)
                        env["PPO_WEIGHTS_JSON" if POLICIES[policy] == "sched_ppo_weights_webots" else "PPO_POLICY_JSON"] = str(MODEL[policy])
                        started = dt.datetime.now(dt.timezone.utc).isoformat()
                        print(f"START {key} {started}", flush=True)
                        stdout_path = ROOT / f"logs/ppo_webots_{part}_{day}_{condition}_{policy}.txt"
                        result = {"part": part, "date": day, "condition": condition, "policy": policy,
                                  "source_scenario": str(source.relative_to(ROOT)), "source_sha256": digest(source),
                                  "run_scenario_sha256": digest(ROOT / "scenario.json"),
                                  "model_sha256": digest(MODEL[policy]) if policy in MODEL else None,
                                  "env": {k: env.get(k) for k in ("WES_MODULE", "WES_SCHEDULER", "VERIFY_POLICY", "PPO_POLICY_JSON", "PPO_WEIGHTS_JSON", "QUIT_AT_END")},
                                  "command": [str(WEBOTS), "--batch", "--mode=fast", "--no-rendering", "--stdout", "--stderr", "worlds/warehouse.wbt"],
                                  "started_utc": started, "log_dir": str(output.relative_to(ROOT)),
                                  "stdout": str(stdout_path.relative_to(ROOT))}
                        try:
                            with stdout_path.open("w") as stream:
                                proc = subprocess.run(result["command"], cwd=ROOT, env=env, stdout=stream,
                                                      stderr=subprocess.STDOUT, timeout=args.timeout_s)
                            result["exit_code"] = proc.returncode
                            result["status"] = "complete" if proc.returncode == 0 and (output / "summary.json").exists() and (output / "events.jsonl").exists() else "failed"
                        except subprocess.TimeoutExpired:
                            result["exit_code"] = None
                            result["status"] = "timeout"
                        result["ended_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
                        if result["status"] == "complete":
                            summary = json.loads((output / "summary.json").read_text())
                            assert summary["duration_s"] == 3600, result
                            assert json.loads((output / "scenario.json").read_text()) == cfg, result
                            run_env = json.loads((output / "run_env.json").read_text())
                            assert all(run_env.get(k) == env.get(k) for k in ("WES_MODULE", "WES_SCHEDULER", "VERIFY_POLICY", "ASSIGN_WEIGHTS")), result
                            result["metrics"] = {"units_processed": summary["research_metrics"]["units_processed"],
                                                 "mis_processed": summary["research_metrics"]["mis_processed"],
                                                 "mis_shipped": summary["mis_shipped"],
                                                 "units_released": summary["units_released"]}
                            assert result["metrics"]["units_released"] == cfg["workload_audit"]["released_units"]
                        ledger["runs"].append(result)
                        save(ledger)
                        print(f"END {key}: {result['status']} {result.get('metrics', '')}", flush=True)
    finally:
        for path, contents in original.items():
            target = ROOT / path
            target.chmod(0o644)
            target.write_bytes(contents)


if __name__ == "__main__":
    main()
