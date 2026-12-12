"""Webots runs of the v4 protocol (docs/cem_v4_experiment_rulebook.md) on validation or test scenarios.

    python tools/webots_v4.py validation --methods S H cem_v4_existing_r0 hcem_v4_r0 [--cond nominal errors] [--parallel 8]
Methods: S team WES (sched_verify), H Hungarian (sched_hungarian), hcem_* sched_learned_hungarian and any other
name sched_learned, with ASSIGN_WEIGHTS=models/<method>.json. All runs: WES_MODULE=wes_runner,
VERIFY_POLICY=event, QUIT_AT_END=1, other VERIFY_* unset.

Per scenario (logs/v4_<cond>/<part>/*.json): gen_world.py --config experiments/split_v4.json --plain --date --seed
rebuilds the world (same call as make_day_split.py) into a per-scenario copy worlds/_v4_<key>.wbt; the
error-injected scenario goes to logs/v4/_scen/<key>.json and reaches the controllers through SCENARIO_JSON, so the
scenarios run in parallel. A method whose run folder already has summary.json is skipped (resume). After each run
the rulebook section 3.6 checks are made; the result, failures included, goes to logs/v4/manifest_webots_<part>.json.
Overwrites the tracked scenario.json and worlds/warehouse.wbt while building the worlds and restores them.
Do not open Webots or run gen_world.py meanwhile.
"""
import argparse
import hashlib
import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
from wes_runner import log_dir_for  # noqa: E402

WEBOTS = os.environ.get("WEBOTS", r"D:\Webots\msys64\mingw64\bin\webots.exe")
OPTS = ["--batch", "--mode=fast", "--minimize", "--no-rendering", "--stdout", "--stderr"]
SPLIT = "experiments/split_v4.json"
RUN_NAME = {"validation": "v4val", "test": "v4test"}
TRACKED = ("scenario.json", "worlds/warehouse.wbt")
SAME_AS_SOURCE = ("initial_record_errors", "initial_record_errors_meta", "record_slip_p", "seed", "initial_stock")


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def method_env(m):
    """-> (scheduler module, weights path or None, wes name used in the log folder)."""
    if m == "S":
        return "sched_verify", None, "wms-verify-event"
    if m == "H":
        return "sched_hungarian", None, "wms-hungarian-event"
    w = ROOT / "models" / f"{m}.json"
    if not w.exists():
        raise SystemExit(f"{w} missing")
    if m.startswith("hcem"):
        return "sched_learned_hungarian", w, f"wms-learned-hungarian-{m}-event"
    return "sched_learned", w, f"wms-learned-{m}-event"


def check(run, src_cfg, method, weights):
    """Rulebook section 3.6 checks after a Webots run -> (problems, key numbers)."""
    bad = [f"missing {f}" for f in ("summary.json", "events.jsonl", "run_env.json", "scenario.json")
           if not (run / f).exists()]
    if bad:
        return bad, {}
    s = json.loads((run / "summary.json").read_text(encoding="utf-8"))
    used = json.loads((run / "scenario.json").read_text(encoding="utf-8"))
    env = json.loads((run / "run_env.json").read_text(encoding="utf-8"))
    rm = s.get("research_metrics", {})
    if s["duration_s"] != 3600:
        bad.append(f"duration_s {s['duration_s']}")
    if s["units_released"] != src_cfg["workload_audit"]["released_units"]:
        bad.append(f"not every order released: {s['units_released']} of {src_cfg['workload_audit']['released_units']}")
    for k in SAME_AS_SOURCE:
        if used.get(k) != src_cfg.get(k):
            bad.append(f"supervisor scenario {k} differs from the source")
    if used["outbound"]["waves"] != src_cfg["outbound"]["waves"]:
        bad.append("supervisor scenario orders differ from the source")
    if "units_processed" not in rm or "mis_shipped" not in s:
        bad.append("units_processed or mis_shipped missing")
    elif rm["units_processed"] > s["units_released"]:
        bad.append(f"units_processed {rm['units_processed']} > released {s['units_released']}")
    if s.get("missed_cutoffs"):
        bad.append(f"timed departures: missed_cutoffs {s['missed_cutoffs']}")
    lane = src_cfg["outbound"]["dispatch_cartons"]
    with open(run / "events.jsonl", encoding="utf-8") as f:
        sizes = [len(json.loads(x)["cartons"]) for x in f if '"OUTBOUND_DEPARTED"' in x]
    if any(n != lane for n in sizes):
        bad.append(f"departures not at a full lane ({lane}): sizes {sorted(set(sizes))}")
    mod, w, _ = method_env(method)
    if env.get("WES_SCHEDULER") != mod or env.get("VERIFY_POLICY") != "event" or env.get("WES_MODULE") != "wes_runner":
        bad.append(f"run_env {env}")
    if (env.get("ASSIGN_WEIGHTS") and Path(env["ASSIGN_WEIGHTS"]).resolve()) != (w and w.resolve()):
        bad.append(f"ASSIGN_WEIGHTS {env.get('ASSIGN_WEIGHTS')}")
    if (env.get("ASSIGN_DYNAMIC") == "1") != src_cfg.get("run_name", "").startswith("v5"):   # v5: dynamic on
        bad.append(f"ASSIGN_DYNAMIC {env.get('ASSIGN_DYNAMIC')} does not match the protocol")
    if any(env.get(k) for k in env if k.startswith("VERIFY_") and k != "VERIFY_POLICY"):
        bad.append("other VERIFY_* set")
    nums = {"units_processed": rm.get("units_processed"), "mis_processed": rm.get("mis_processed"),
            "mis_shipped": s.get("mis_shipped"), "units_released": s["units_released"],
            "unit_processing_backlog_at_end": rm.get("unit_processing_backlog_at_end"),
            "units_shipped": s.get("units_shipped"), "departures": len(sizes),
            "initial_errors": len(src_cfg.get("initial_record_errors") or []),
            "slips_injected": (s.get("record_slips") or {}).get("injected"),
            **{k: rm.get(k) for k in ("move_time_mean_s", "inbound_move_mean_s", "outbound_move_mean_s",
                                      "inbound_moves_done", "inbound_moves_unfinished", "outbound_moves_done",
                                      "outbound_moves_unfinished")}}
    return bad, nums


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("part", choices=("validation", "test"))
    ap.add_argument("--methods", nargs="+", required=True)
    ap.add_argument("--cond", nargs="+", choices=("nominal", "errors"), default=["nominal", "errors"])
    ap.add_argument("--parallel", type=int, default=8, help="Webots instances at once")
    ap.add_argument("--days", nargs="*", help="only these dates (diagnostic)")
    ap.add_argument("--port-base", type=int, default=1371, help="first Webots port (second runner: other range)")
    ap.add_argument("--tag", default="", help="second concurrent runner: own manifest manifest_webots_<part>_<tag>.json")
    ap.add_argument("--split", default=SPLIT, help="split file the scenarios were made from (gen_world --config)")
    ap.add_argument("--protocol", default="v4", choices=("v4", "v5"),
                    help="v5: scenarios logs/v5_<cond>/<part>, logs and manifest under logs/v5, ASSIGN_DYNAMIC=1")
    a = ap.parse_args()
    pv = a.protocol
    if a.part == "test" and os.environ.get("V4_OPEN_TEST") != "1":
        raise SystemExit("test opens once, after the policy is selected on validation: set V4_OPEN_TEST=1")
    for m in a.methods:
        method_env(m)
    os.environ["QUIT_AT_END"] = "1"                    # log_dir_for names the folder ..._batch
    if not a.tag:                                   # a concurrent runner must not drop the other one's crash file
        (ROOT / "logs" / "_supervisor_crash.txt").unlink(missing_ok=True)
    mpath = ROOT / "logs" / pv / f"manifest_webots_{a.part}{'_' + a.tag if a.tag else ''}.json"
    mpath.parent.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(mpath.read_text(encoding="utf-8")) if mpath.exists() else {"runs": {}, "batches": []}
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "lib", "controllers", "tools"], cwd=ROOT,
                           capture_output=True, text=True).stdout.splitlines()
    version = subprocess.run([WEBOTS, "--version"], capture_output=True, text=True).stdout.strip()
    batch = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "command": " ".join(sys.argv), "git_commit": head,
             "uncommitted": dirty, "webots": version, "split": a.split, "split_sha256": sha(ROOT / a.split),
             "code_sha256": {f: sha(ROOT / f) for f in ("lib/sched_learned.py", "lib/sched_learned_hungarian.py",
                                                       "lib/sched_hungarian.py", "lib/sched_verify.py", "lib/wms.py",
                                                       "lib/wes_runner.py", "lib/research_metrics.py",
                                                       "controllers/supervisor/supervisor.py",
                                                       "controllers/agent/agent.py", "tools/gen_world.py")},
             "weights_sha256": {m: sha(w) for m in a.methods for _, w, _ in [method_env(m)] if w}}
    manifest["batches"].append(batch)
    files = [p for c in a.cond for p in sorted((ROOT / "logs" / f"{pv}_{c}" / a.part).glob("*.json"))
             if not a.days or p.name[:10] in a.days]
    if not files:
        raise SystemExit(f"no scenarios in logs/{pv}_<cond>/{a.part} (make_day_split.py --parts {a.part} first)")
    saved = {f: ((ROOT / f).read_bytes(), stat.S_IMODE((ROOT / f).stat().st_mode)) for f in TRACKED}
    tmp = ROOT / "logs" / pv / "_scen"
    tmp.mkdir(parents=True, exist_ok=True)
    jobs, worlds = [], []
    try:
        for src in files:                           # 1. every scenario's world (gen_world writes warehouse.wbt)
            cfg = {**json.loads(src.read_text(encoding="utf-8")), "run_name": RUN_NAME[a.part].replace("v4", pv)}
            todo = [(m, log_dir_for(cfg, method_env(m)[2])) for m in a.methods]
            todo = [(m, run) for m, run in todo if not (run / "summary.json").exists()]
            if not todo:
                continue
            for f in TRACKED:
                os.chmod(ROOT / f, 0o666)
            subprocess.run([sys.executable, "tools/gen_world.py", "--config", a.split, "--plain",
                            "--date", cfg["outbound"]["date"], "--seed", str(cfg["seed"])],
                           cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
            key = f"{src.parent.parent.name}_{a.part}_{src.stem}"
            world = ROOT / "worlds" / f"_{pv}_{key}.wbt"   # same folder: the PROTO and texture paths stay valid
            world.write_bytes((ROOT / "worlds" / "warehouse.wbt").read_bytes())
            scen = tmp / f"{key}.json"
            scen.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
            worlds.append(world)
            jobs += [(src, cfg, world, scen, m, run) for m, run in todo]
    finally:
        for f in TRACKED:
            os.chmod(ROOT / f, 0o666)
            (ROOT / f).write_bytes(saved[f][0])
            os.chmod(ROOT / f, saved[f][1])
    print(f"{time.strftime('%H:%M')} {len(jobs)} runs, {a.parallel} at once", flush=True)
    running, ports, done = [], list(range(a.port_base, a.port_base + a.parallel)), 0
    try:
        while jobs or running:                      # 2. a pool of Webots instances
            while jobs and len(running) < a.parallel:
                src, cfg, world, scen, m, run = jobs.pop(0)
                mod, w, _ = method_env(m)
                env = {k: v for k, v in os.environ.items() if not k.startswith(("VERIFY_", "ASSIGN_", "WES_"))}
                env.update(QUIT_AT_END="1", WES_MODULE="wes_runner", VERIFY_POLICY="event", WES_SCHEDULER=mod,
                           SCENARIO_JSON=str(scen))
                if pv == "v5":
                    env["ASSIGN_DYNAMIC"] = "1"
                if w:
                    env["ASSIGN_WEIGHTS"] = str(w)
                port = ports.pop(0)
                proc = subprocess.Popen([WEBOTS, *OPTS, f"--port={port}", str(world.relative_to(ROOT))], cwd=ROOT,
                                        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                running.append((src, cfg, m, run, port, time.time(), proc))
            time.sleep(5)
            for item in [x for x in running if x[-1].poll() is not None]:
                running.remove(item)
                src, cfg, m, run, port, t0, proc = item
                ports.append(port)
                bad, nums = check(run, cfg, m, method_env(m)[1])
                crash = ROOT / "logs" / "_supervisor_crash.txt"
                if crash.exists():
                    bad.append("supervisor crash (some run): " + crash.read_text(encoding="utf-8", errors="replace")[-500:])
                    crash.unlink()
                done += 1
                manifest["runs"][run.name] = {"source": str(src.relative_to(ROOT)).replace("\\", "/"),
                                              "source_sha256": sha(src), "method": m, "exit": proc.returncode,
                                              "wall_s": round(time.time() - t0), "problems": bad, **nums,
                                              "finished": time.strftime("%Y-%m-%d %H:%M:%S")}
                print(f"{time.strftime('%H:%M')} {done} done ({len(jobs)} queued): {run.name} "
                      f"{round(time.time() - t0)} s processed {nums.get('units_processed')}/{nums.get('units_released')}"
                      f"{' PROBLEM ' + str(bad) if bad else ''}", flush=True)
                mpath.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    finally:
        for world in worlds:
            world.unlink(missing_ok=True)
        batch["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
        mpath.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    print("done")


if __name__ == "__main__":
    main()
