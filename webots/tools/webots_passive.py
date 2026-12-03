"""Paired Webots check of passive label reads: transport robots report the rack labels their camera passes.

    python tools/webots_passive.py [--days D ...] [--errors ghost hidden] [--robots 4] [--methods S H]
                                   [--parallel 2] [--seconds 3600] [--port-base 1381]

For every (day, error set): the probe v3 scenario logs/probe3_std_<error>/train/<day>_s42_l0.2.json, its world
rebuilt with gen_world.py (--config experiments/split_probe_v3.json --plain --date --seed 42 --transports N, the
same call as make_day_split.py apart from the robot count) into worlds/_pas_<key>.wbt, and two scenario copies:
reads off and reads on (scenario keys passive_reads, passive_skip_reserved), reaching the controllers through
SCENARIO_JSON. Methods: S team WES (sched_verify), H distance Hungarian (sched_hungarian); WES_MODULE=wes_runner,
VERIFY_POLICY=event, QUIT_AT_END=1. A run whose folder already has summary.json is skipped (resume).

Ledger: results/webots_passive_manifest.json. At the end: results/webots_passive_<time>.json.gz (one file to send)
and the paired table with the rule of docs/probe3_design.md (Webots section). Overwrites the tracked scenario.json
and worlds/warehouse.wbt while building the worlds and restores them: do not run gen_world.py meanwhile.
"""
import argparse
import datetime as dt
import gzip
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
SPLIT = "experiments/split_probe_v3.json"
TRACKED = ("scenario.json", "worlds/warehouse.wbt")
DAYS = ["2023-05-05", "2023-08-15", "2023-03-06"]
METHODS = {"S": ("sched_verify", "wms-verify-event"), "H": ("sched_hungarian", "wms-hungarian-event")}
KEEP = ("initial_record_errors", "initial_record_errors_meta", "record_slip_p", "seed", "initial_stock")


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def restore(saved):
    for f in TRACKED:
        os.chmod(ROOT / f, 0o666)
        (ROOT / f).write_bytes(saved[f][0])
        os.chmod(ROOT / f, saved[f][1])
    subprocess.run(["git", "restore", "--", "worlds/.warehouse.wbproj", "textures/gen"], cwd=ROOT, check=False,
                   capture_output=True)
    subprocess.run(["git", "clean", "-fq", "--", "textures/gen"], cwd=ROOT, check=False)


def check(run, cfg, src_cfg, method):
    bad = [f"missing {f}" for f in ("summary.json", "events.jsonl", "run_env.json", "scenario.json")
           if not (run / f).exists()]
    if bad:
        return bad, {}
    s = json.loads((run / "summary.json").read_text(encoding="utf-8"))
    used = json.loads((run / "scenario.json").read_text(encoding="utf-8"))
    env = json.loads((run / "run_env.json").read_text(encoding="utf-8"))
    rm = s.get("research_metrics", {})
    if round(s["duration_s"]) != round(cfg["episode"]["duration_s"]):
        bad.append(f"duration_s {s['duration_s']}")
    for k in KEEP:
        if used.get(k) != src_cfg.get(k):
            bad.append(f"supervisor scenario {k} differs from the source")
    if bool(used.get("passive_reads")) != bool(cfg.get("passive_reads")):
        bad.append("passive_reads flag not in the supervisor's scenario")
    if env.get("WES_SCHEDULER") != METHODS[method][0] or env.get("VERIFY_POLICY") != "event":
        bad.append(f"run_env {env}")
    ev = s.get("events", {})
    reads = 0
    with open(run / "events.jsonl", encoding="utf-8") as f:
        for line in f:
            if '"OBSERVATION_RESULT"' in line and '"passive"' in line:
                reads += 1
    if cfg.get("passive_reads") and reads == 0:
        bad.append("reads on, but no passive reads reported")
    if not cfg.get("passive_reads") and reads:
        bad.append(f"reads off, but {reads} passive reads reported")
    rq = s.get("record_quality") or {}
    nums = {"units_processed": rm.get("units_processed"), "units_released": s.get("units_released"),
            "units_shipped": s.get("units_shipped"), "mis_shipped": s.get("mis_shipped"),
            "SHORT_PICK": ev.get("SHORT_PICK", 0), "DESTINATION_OCCUPIED": ev.get("DESTINATION_OCCUPIED", 0),
            "ITEM_MISMATCH": ev.get("ITEM_MISMATCH", 0), "passive_reads": reads,
            "record_mismatch_at_end": s.get("record_mismatch_at_end"),
            "settled_mismatch_mean": rq.get("settled_mismatch_mean")}
    return bad, nums


def paired_table(manifest):
    rows = [r for r in manifest["runs"].values() if not r.get("problems") and r.get("units_processed") is not None]
    by = {}
    for r in rows:
        by[(r["error"], r["method"], r["day"], r["reads"])] = r
    print("\nWebots, reads on vs off (processed; wrong slots at the end; passive reads reported)")
    cells = []
    for err in sorted({r["error"] for r in rows}):
        for m in sorted({r["method"] for r in rows}):
            days = sorted({d for (e, mm, d, _) in by if e == err and mm == m})
            gains, so, sn = [], 0, 0
            for d in days:
                off, on = by.get((err, m, d, False)), by.get((err, m, d, True))
                if not off or not on:
                    continue
                so, sn = so + off["units_processed"], sn + on["units_processed"]
                gains.append((d, on["units_processed"] - off["units_processed"], off, on))
            if not gains:
                continue
            g = (sn / so - 1) * 100 if so else float("nan")
            pos = sum(1 for _, x, _, _ in gains if x > 0)
            ok = g > 0 and pos >= 2 * len(gains) / 3
            cells.append(ok)
            print(f"   {err:7s} {m}: {g:+5.1f}% over {len(gains)} days ({pos} days better) -> "
                  f"{'confirmed' if ok else 'not confirmed'}")
            for d, x, off, on in gains:
                print(f"      {d} {off['units_processed']:4d} -> {on['units_processed']:4d} ({x:+d}), wrong slots at end "
                      f"{off['record_mismatch_at_end']} -> {on['record_mismatch_at_end']}, reads {on['passive_reads']}")
    if cells:
        print(f"   rule: confirmed in {sum(cells)} of {len(cells)} cells -> "
              f"{'Webots confirms passive reads' if sum(cells) >= max(1, (3 * len(cells) + 3) // 4) else 'not confirmed'}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--days", nargs="+", default=DAYS)
    ap.add_argument("--errors", nargs="+", default=["ghost", "hidden"])
    ap.add_argument("--robots", type=int, default=4)
    ap.add_argument("--methods", nargs="+", default=["S", "H"], choices=sorted(METHODS))
    ap.add_argument("--parallel", type=int, default=2, help="Webots instances at once")
    ap.add_argument("--seconds", type=float, default=3600.0, help="episode length (shorter only for a check)")
    ap.add_argument("--port-base", type=int, default=1381)
    ap.add_argument("--timeout-s", type=int, default=5400, help="a run longer than this is stopped")
    a = ap.parse_args()
    os.environ["QUIT_AT_END"] = "1"
    mpath = ROOT / "results" / "webots_passive_manifest.json"
    mpath.parent.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(mpath.read_text(encoding="utf-8")) if mpath.exists() else {"runs": {}, "batches": []}
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    version = subprocess.run([WEBOTS, "--version"], capture_output=True, text=True).stdout.strip()
    batch = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "command": " ".join(sys.argv), "git_commit": head,
             "webots": version, "split_sha256": sha(ROOT / SPLIT),
             "code_sha256": {f: sha(ROOT / f) for f in ("lib/wms.py", "lib/wes_runner.py", "lib/sched_verify.py",
                                                       "lib/sched_hungarian.py", "controllers/agent/agent.py",
                                                       "controllers/supervisor/supervisor.py", "tools/gen_world.py")}}
    manifest["batches"].append(batch)
    files = []
    for err in a.errors:
        for day in a.days:
            p = ROOT / "logs" / f"probe3_std_{err}" / "train" / f"{day}_s42_l0.2.json"
            if not p.exists():
                raise SystemExit(f"{p} missing: run tools/bound_inputs.py --design experiments/probe3_study.json first")
            files.append((err, day, p))
    saved = {f: ((ROOT / f).read_bytes(), stat.S_IMODE((ROOT / f).stat().st_mode)) for f in TRACKED}
    tmp = ROOT / "logs" / "webots_passive" / "_scen"
    tmp.mkdir(parents=True, exist_ok=True)
    jobs, worlds = [], []
    try:
        for err, day, src in files:
            src_cfg = json.loads(src.read_text(encoding="utf-8"))
            variants = []
            for on in (False, True):
                cfg = {**src_cfg, "robots": src_cfg["robots"][:a.robots], "passive_reads": on,
                       "passive_skip_reserved": True,
                       "run_name": f"pas{a.robots}{'on' if on else 'off'}{'' if a.seconds == 3600 else int(a.seconds)}",
                       "episode": {**src_cfg["episode"], "duration_s": a.seconds}}
                todo = [(m, log_dir_for(cfg, METHODS[m][1])) for m in a.methods]
                variants.append((on, cfg, [(m, run) for m, run in todo if not (run / "summary.json").exists()]))
            if not any(t for _, _, t in variants):
                continue
            for f in TRACKED:
                os.chmod(ROOT / f, 0o666)
            subprocess.run([sys.executable, "tools/gen_world.py", "--config", SPLIT, "--plain", "--date", day,
                            "--seed", str(src_cfg["seed"]), "--transports", str(a.robots)],
                           cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
            made = json.loads((ROOT / "scenario.json").read_text(encoding="utf-8"))
            if [(r["id"], tuple(r["home"])) for r in made["robots"]] != \
                    [(r["id"], tuple(r["home"])) for r in src_cfg["robots"][:a.robots]]:
                raise SystemExit(f"{src.name}: the rebuilt world's robots differ from the scenario's first {a.robots}")
            if made["initial_stock"] != src_cfg["initial_stock"]:
                raise SystemExit(f"{src.name}: the rebuilt world's stock differs from the scenario's")
            key = f"{err}_{day}_r{a.robots}"
            world = ROOT / "worlds" / f"_pas_{key}.wbt"     # same folder: PROTO and texture paths stay valid
            world.write_bytes((ROOT / "worlds" / "warehouse.wbt").read_bytes())
            worlds.append(world)
            for on, cfg, todo in variants:
                scen = tmp / f"{key}_{'on' if on else 'off'}.json"
                scen.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
                jobs += [(err, day, src, src_cfg, cfg, world, scen, m, run, on) for m, run in todo]
    finally:
        restore(saved)
    jobs.sort(key=lambda j: (j[1], j[0], j[7], j[9]))       # day, error, method, off before on
    print(f"{time.strftime('%H:%M')} {len(jobs)} runs, {a.parallel} at once", flush=True)
    running, ports, done = [], list(range(a.port_base, a.port_base + a.parallel)), 0
    try:
        while jobs or running:
            while jobs and len(running) < a.parallel:
                err, day, src, src_cfg, cfg, world, scen, m, run, on = jobs.pop(0)
                env = {k: v for k, v in os.environ.items() if not k.startswith(("VERIFY_", "ASSIGN_", "WES_"))}
                env.update(QUIT_AT_END="1", WES_MODULE="wes_runner", VERIFY_POLICY="event", WES_SCHEDULER=METHODS[m][0],
                           SCENARIO_JSON=str(scen))
                port = ports.pop(0)
                proc = subprocess.Popen([WEBOTS, *OPTS, f"--port={port}", str(world.relative_to(ROOT))], cwd=ROOT,
                                        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                running.append((err, day, src, src_cfg, cfg, m, run, on, port, time.time(), proc))
            time.sleep(5)
            for item in list(running):
                err, day, src, src_cfg, cfg, m, run, on, port, t0, proc = item
                if proc.poll() is None and time.time() - t0 > a.timeout_s:
                    proc.kill()
                if proc.poll() is None:
                    continue
                running.remove(item)
                ports.append(port)
                bad, nums = check(run, cfg, src_cfg, m)
                done += 1
                manifest["runs"][run.name] = {"error": err, "day": day, "method": m, "reads": on, "robots": a.robots,
                                              "seconds": a.seconds, "source": str(src.relative_to(ROOT)).replace("\\", "/"),
                                              "source_sha256": sha(src), "exit": proc.returncode,
                                              "wall_s": round(time.time() - t0), "problems": bad, **nums,
                                              "finished": time.strftime("%Y-%m-%d %H:%M:%S")}
                print(f"{time.strftime('%H:%M')} {done} done ({len(jobs)} queued, {len(running)} running): {err} {day} {m} "
                      f"reads {'on ' if on else 'off'} {round(time.time() - t0)} s processed {nums.get('units_processed')} "
                      f"reads {nums.get('passive_reads')}{' PROBLEM ' + str(bad) if bad else ''}", flush=True)
                mpath.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    finally:
        for w in worlds:
            w.unlink(missing_ok=True)
        batch["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
        mpath.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
    out = ROOT / "results" / f"webots_passive_{stamp}.json.gz"
    extras = {}
    for name in ("setup_report.json",):
        p = ROOT / "results" / name
        if p.exists():
            extras[name] = json.loads(p.read_text(encoding="utf-8"))
    with gzip.open(out, "wt", encoding="utf-8") as f:
        json.dump({"format": "webots_passive/1", "args": vars(a), "manifest": manifest, "extras": extras}, f)
    paired_table(manifest)
    print(f"\nRESULT FILE: {out}")


if __name__ == "__main__":
    main()
