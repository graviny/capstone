"""Webots check of the mixed-speed, fast-truck scenario (gen_world --slow-speed / --truck-turnaround).

    python tools/gen_world.py --date 2023-04-26 --seed 54 --stock-layout day_random --rotate-regions-by-day \
        --plain --slow-speed 0.4 --truck-turnaround 90
    python tools/webots_mixed.py [--methods H cem_v4_existing_r0 hcem_v4_r0]

Takes the current scenario.json and worlds/warehouse.wbt, adds the v4 record errors (level 0.065, mixed,
err_seed = seed + 1000, record_slip_p 0.01), and runs each method once in Webots in parallel (run name "mixed",
so log folders do not collide with v4). Prints units processed per method.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "lib"))
from add_record_errors import add_record_errors  # noqa: E402
from webots_v4 import WEBOTS, OPTS, method_env  # noqa: E402
from wes_runner import log_dir_for  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--methods", nargs="+", default=["H", "cem_v4_existing_r0", "hcem_v4_r0"])
    ap.add_argument("--port-base", type=int, default=1471)
    a = ap.parse_args()
    base = json.loads((ROOT / "scenario.json").read_text(encoding="utf-8"))
    cfg = {**add_record_errors(base, 0.065, "mixed", base["seed"] + 1000), "record_slip_p": 0.01, "run_name": "mixed"}
    tmp = ROOT / "logs" / "mixed" / "_scen"
    tmp.mkdir(parents=True, exist_ok=True)
    scen = tmp / f"{base['outbound']['date']}_s{base['seed']}.json"
    scen.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
    world = ROOT / "worlds" / "_mixed.wbt"           # same folder: PROTO and texture paths stay valid
    world.write_bytes((ROOT / "worlds" / "warehouse.wbt").read_bytes())
    os.environ["QUIT_AT_END"] = "1"
    procs = []
    for i, m in enumerate(a.methods):
        mod, w, name = method_env(m)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("VERIFY_", "ASSIGN_", "WES_"))}
        env.update(QUIT_AT_END="1", WES_MODULE="wes_runner", VERIFY_POLICY="event", WES_SCHEDULER=mod,
                   SCENARIO_JSON=str(scen))
        if w:
            env["ASSIGN_WEIGHTS"] = str(w)
        run = log_dir_for(cfg, name)
        p = subprocess.Popen([WEBOTS, *OPTS, f"--port={a.port_base + i}", str(world.relative_to(ROOT))], cwd=ROOT,
                             env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        procs.append((m, run, p, time.time()))
    print(f"{time.strftime('%H:%M')} {len(procs)} Webots runs started: {scen.name}", flush=True)
    try:
        for m, run, p, t0 in procs:
            p.wait()
            s = run / "summary.json"
            if not s.exists():
                print(f"{m}: no summary.json in {run} (exit {p.returncode})", flush=True)
                continue
            r = json.loads(s.read_text(encoding="utf-8"))["research_metrics"]
            print(f"{time.strftime('%H:%M')} {m}: processed {r['units_processed']}, mis_processed "
                  f"{r.get('mis_processed')}, {round(time.time() - t0)} s -> {run.name}", flush=True)
    finally:
        world.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
