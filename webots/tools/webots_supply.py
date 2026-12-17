"""Webots runs of the supply study variants (tools/bound_study.py designs) on the same scenarios.

    python tools/webots_supply.py --design experiments/webots_supply_study.json [--profile P] [--parallel 6]
                                  [--only NAME_SUBSTRING ...] [--seconds 3600] [--port-base 1491]

Every variant of the design (keys: set, robots, baseline A/B, sim, wms, belt, outbound) becomes one Webots run per
day: the scenario of the set (<folder>/train/<day>_s42_l<level>.json) with
  robots[:robots], seed 0 (bound_study's env seed), the wms keys, belt / outbound overrides (physics),
  sim.passive "report" -> passive_reads, sim.look_skip / look_skip_s / onsite_scan / passive_occlusion / passive_empty_max_slant_deg / dst_recheck (Webots only:
  a passive read hidden by another carton is not reported as EMPTY) -> the same scenario keys,
  run_name = the variant name, fleet (robot i gets fleet[i % len], e.g. its speed_mps) as in bound_study.
Its world is rebuilt with gen_world.py --config <scenario> --transports <robots> into worlds/_sup_<key>.wbt (robots
and initial stock checked against the scenario). Scheduler: WES_SCHEDULER=sched_supply_webots, SUPPLY_POLICY=A|B
(A: ASSIGN_WEIGHTS = the design's supply_cem model; T: team default WES), VERIFY_POLICY=event, enforced 600 s verify deadline.
A run whose folder already has summary.json is skipped (resume). Ledger: results/webots_supply_manifest.json.
Overwrites the tracked scenario.json and worlds/warehouse.wbt while building worlds and restores them.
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

WEBOTS = os.environ.get("WEBOTS", str(ROOT.parents[1] / ".runtime" / "webots" / "webots"))
OPTS = ["--batch", "--mode=fast", "--minimize", "--no-rendering", "--stdout", "--stderr"]
TRACKED = ("scenario.json", "worlds/warehouse.wbt")
CODE = ("lib/wms.py", "lib/wes_runner.py", "lib/sched_supply.py", "lib/sched_supply_webots.py", "lib/look_rule.py",
        "lib/supply_costs.py", "lib/crossdock_transfer.py", "controllers/agent/agent.py",
        "controllers/supervisor/supervisor.py", "tools/gen_world.py", "lib/sched_standin.py", "lib/sched_verify.py",
        "protos/SimpleBot.proto")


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


def scenario(src_cfg, v, seconds):
    sim = v.get("sim", {})
    robots = [dict(r) for r in src_cfg["robots"][:v["robots"]]]
    for i, r in enumerate(robots):           # mixed fleet, as bound_study: robot i gets fleet[i % len(fleet)]
        if v.get("fleet"):
            r.update(v["fleet"][i % len(v["fleet"])])
    cfg = {**src_cfg, "robots": robots, "seed": 0,
           "run_name": v["name"] + ("" if seconds == 3600 else f"_t{seconds:g}"),
           "episode": {**src_cfg["episode"], "duration_s": seconds}}
    if "belt" in v:
        cfg["belt"] = {**src_cfg["belt"], **v["belt"]}
    if "outbound" in v:
        cfg["outbound"] = {**src_cfg["outbound"], **v["outbound"]}
    cfg.update(v.get("wms", {}))
    unknown = set(sim) - {"passive", "look_skip", "look_skip_s", "onsite_scan", "passive_occlusion",
                        "passive_empty_max_slant_deg", "dst_recheck"}
    if unknown or sim.get("passive") not in (None, "report"):
        raise SystemExit(f"{v['name']}: sim options {sim} not supported in Webots")
    cfg["passive_reads"] = sim.get("passive") == "report"
    for k in ("look_skip", "look_skip_s", "onsite_scan", "passive_occlusion", "passive_empty_max_slant_deg", "dst_recheck"):
        if k in sim:
            cfg[k] = sim[k]
    return cfg


def check(run, cfg):
    bad = [f"missing {f}" for f in ("summary.json", "events.jsonl", "run_env.json") if not (run / f).exists()]
    if bad:
        return bad, {}
    s = json.loads((run / "summary.json").read_text(encoding="utf-8"))
    rm = s.get("research_metrics", {})
    if round(s["duration_s"]) != round(cfg["episode"]["duration_s"]):
        bad.append(f"duration_s {s['duration_s']}")
    ws = s.get("wes_stats") or {}
    counts = ws.get("counts", {}) if isinstance(ws.get("counts"), dict) else {}
    rejected = counts.get("decisions_rejected", ws.get("decisions_rejected"))
    nums = {"processed": rm.get("units_processed"), "mis_processed": rm.get("mis_processed"),
            "mis_shipped": s.get("mis_shipped"), "units_shipped": s.get("units_shipped"),
            "events": s.get("events"), "diagnostics": s.get("diagnostics"), "rejected": rejected,
            "look_stats": s.get("look_stats"), "onsite_stats": s.get("onsite_stats"),
            "crossdock_stats": s.get("crossdock_stats"),
            "supply_controls": {k: counts.get(k, 0) for k in (
                "dynamic_cross_dock_assigned", "dynamic_cross_dock_converted", "onsite_reads_skipped_reserved",
                "passive_reads_skipped_reserved")},
            "busy_share_mean": (sum(s["robot_busy_share"].values()) / len(s["robot_busy_share"])
                                if s.get("robot_busy_share") else None),
            "record_mismatch_at_end": s.get("record_mismatch_at_end")}
    if (s.get("diagnostics") or {}).get("INVARIANT_VIOLATION"):
        bad.append("invariant violation")
    return bad, nums


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--design", required=True, type=Path)
    ap.add_argument("--profile", default="validation")
    ap.add_argument("--parallel", type=int, default=6)
    ap.add_argument("--only", nargs="*", default=[])
    ap.add_argument("--days", nargs="*", default=[], help="only these days of the profile")
    ap.add_argument("--seconds", type=float, default=3600.0)
    ap.add_argument("--port-base", type=int, default=1491)
    ap.add_argument("--timeout-s", type=int, default=14400)
    ap.add_argument("--manifest", default="results/webots_supply_manifest.json")
    a = ap.parse_args()
    design = json.loads((ROOT / a.design).read_text(encoding="utf-8"))
    prof = design["profiles"][a.profile]
    days = prof["days"]["train"] if isinstance(prof["days"], dict) else prof["days"]
    days = [d for d in days if not a.days or d in a.days]
    model = ROOT / design["models"]["supply_cem"]
    os.environ["QUIT_AT_END"] = "1"
    mpath = ROOT / a.manifest
    mpath.parent.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(mpath.read_text(encoding="utf-8")) if mpath.exists() else {"runs": {}, "batches": []}
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    version = subprocess.run([WEBOTS, "--version"], capture_output=True, text=True).stdout.strip()
    batch = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "command": " ".join(sys.argv), "git_commit": head,
             "webots": version, "design": str(a.design), "profile": a.profile, "days": days,
             "code_sha256": {f: sha(ROOT / f) for f in CODE}, "model_sha256": sha(model)}
    manifest["batches"].append(batch)
    variants = [v for v in design["variants"] if not a.only or any(o in v["name"] for o in a.only)]
    groups = {}
    for v in variants:
        sset = design["scenario_sets"][v["set"]]
        for day in days:
            src = ROOT / sset["folder"] / "train" / f"{day}_s42_l{sset['level']:g}.json"
            if not src.exists():
                raise SystemExit(f"{src} missing")
            groups.setdefault((v["set"], day, v["robots"], src), []).append(v)
    saved = {f: ((ROOT / f).read_bytes(), stat.S_IMODE((ROOT / f).stat().st_mode)) for f in TRACKED}
    tmp = ROOT / "logs" / "webots_supply" / "_scen"
    tmp.mkdir(parents=True, exist_ok=True)
    jobs, worlds = [], []
    try:
        for (sname, day, n, src), vs in sorted(groups.items(), key=lambda g: (g[0][1], g[0][0], g[0][2])):
            src_cfg = json.loads(src.read_text(encoding="utf-8"))
            todo = []
            for v in vs:
                cfg = scenario(src_cfg, v, a.seconds)
                run = log_dir_for(cfg, f"wms-supply{v['baseline']}")
                if not (run / "summary.json").exists():
                    todo.append((v, cfg, run))
            if not todo:
                continue
            for f in TRACKED:
                os.chmod(ROOT / f, 0o666)
            subprocess.run([sys.executable, "tools/gen_world.py", "--config", str(src), "--transports", str(n)],
                           cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
            made = json.loads((ROOT / "scenario.json").read_text(encoding="utf-8"))
            if [(r["id"], tuple(r["home"])) for r in made["robots"]] != \
                    [(r["id"], tuple(r["home"])) for r in src_cfg["robots"][:n]]:
                raise SystemExit(f"{src.name}: the rebuilt world's robots differ from the scenario's first {n}")
            if made["initial_stock"] != src_cfg["initial_stock"] or made["slots"] != src_cfg["slots"]:
                raise SystemExit(f"{src.name}: the rebuilt world's stock or slots differ from the scenario's")
            key = f"{sname}_{day}_r{n}"
            world = ROOT / "worlds" / f"_sup_{key}.wbt"     # same folder: PROTO and texture paths stay valid
            world.write_bytes((ROOT / "worlds" / "warehouse.wbt").read_bytes())
            worlds.append(world)
            for v, cfg, run in todo:
                scen = tmp / f"{key}_{v['name']}.json"
                scen.write_text(json.dumps(cfg), encoding="utf-8")
                jobs.append((v, day, src, cfg, world, scen, run))
    finally:
        restore(saved)
    jobs.sort(key=lambda j: -j[0]["robots"])                  # the long (big fleet) runs first
    print(f"{time.strftime('%H:%M')} {len(jobs)} runs, {a.parallel} at once", flush=True)
    running, ports, done = [], list(range(a.port_base, a.port_base + a.parallel)), 0
    try:
        while jobs or running:
            while jobs and len(running) < a.parallel:
                v, day, src, cfg, world, scen, run = jobs.pop(0)
                env = {k: v_ for k, v_ in os.environ.items() if not k.startswith(("VERIFY_", "ASSIGN_", "WES_", "SUPPLY_"))}
                env.update(QUIT_AT_END="1", WES_MODULE="wes_runner", VERIFY_POLICY="event",
                           WES_SCHEDULER="sched_supply_webots", SUPPLY_POLICY=v["baseline"], SCENARIO_JSON=str(scen),
                           WEBOTS_PYTHON_COMMAND=sys.executable, QT_QPA_PLATFORM="offscreen",
                           PATH=f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}")
                if v["baseline"] == "A":
                    env["ASSIGN_WEIGHTS"] = str(model)
                port = ports.pop(0)
                run.mkdir(parents=True, exist_ok=True)
                out = open(run / "webots_stdout.txt", "w")
                proc = subprocess.Popen([WEBOTS, *OPTS, f"--port={port}", str(world.relative_to(ROOT))], cwd=ROOT,
                                        env=env, stdout=out, stderr=subprocess.STDOUT)
                running.append((v, day, src, cfg, run, port, time.time(), proc, out))
            time.sleep(5)
            for item in list(running):
                v, day, src, cfg, run, port, t0, proc, out = item
                if proc.poll() is None and time.time() - t0 > a.timeout_s:
                    proc.kill()
                if proc.poll() is None:
                    continue
                out.close()
                running.remove(item)
                ports.append(port)
                bad, nums = check(run, cfg)
                done += 1
                manifest["runs"][run.name] = {"variant": v["name"], "day": day, "set": v["set"], "robots": v["robots"],
                                              "baseline": v["baseline"], "mode": v.get("mode"), "phys": v.get("phys"),
                                              "seconds": a.seconds, "source": str(src.relative_to(ROOT)),
                                              "source_sha256": sha(src), "exit": proc.returncode,
                                              "wall_s": round(time.time() - t0), "problems": bad, **nums,
                                              "finished": time.strftime("%Y-%m-%d %H:%M:%S")}
                print(f"{time.strftime('%H:%M')} {done} done ({len(jobs)} queued, {len(running)} running): {v['name']} "
                      f"{day} {round(time.time() - t0)} s processed {nums.get('processed')}"
                      f"{' PROBLEM ' + str(bad) if bad else ''}", flush=True)
                mpath.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    finally:
        for _, _, _, _, _, _, _, proc, _ in running:
            proc.kill()
        for w in worlds:
            w.unlink(missing_ok=True)
        batch["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
        mpath.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
    out = ROOT / "results" / f"webots_supply_{a.design.stem}_{stamp}.json.gz"
    with gzip.open(out, "wt", encoding="utf-8") as f:
        json.dump({"format": "webots_supply/1", "args": {k: str(x) for k, x in vars(a).items()},
                   "design": design, "manifest": manifest}, f)
    print(f"\nRESULT FILE: {out}")


if __name__ == "__main__":
    main()
