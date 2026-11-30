"""Is there room for a better assignment policy? Exploratory lite_sim study on the validation days.

Same scenarios, same environment seed (default 0), policies:
  verify          team WES (sched_verify)
  linear          linear HEURISTIC (CEM/ES/BC start)
  bc_greedy       frozen BC network, argmax
  bc_sample_aK    frozen BC network, sampled actions, action seed K (environment seed unchanged)
  inbound_first   linear HEURISTIC + strong PUTAWAY bonus
  outbound_first  linear HEURISTIC + strong PICK bonus
  verify_first    linear HEURISTIC + strong VERIFY bonus

Besides units processed it samples, every --sample-s simulated seconds: idle transport robots, feasible
pending tasks (a task with valid endpoints now), inbound buffer and outbound lane occupancy (ground truth),
belt length. Also robot busy share, SHORT_PICK / failures, first-assignment waits per task type, leads.
Never reads test scenarios.

    python tools/headroom_lite.py --scenarios "logs/marapr33_*/validation/*.json" \\
        --bc models/ppo_marapr33_r0/frozen_bc.npz --samples 8 --out experiments/headroom_validation
"""
import argparse
import glob
import json
import os
import sys
import tempfile
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
os.environ.setdefault("VERIFY_POLICY", "event")
import sched_learned  # noqa: E402
import sched_ppo  # noqa: E402
import sched_verify  # noqa: E402
from lite_sim import LiteSim  # noqa: E402
from nav import GridMap  # noqa: E402
from wes_runner import WES  # noqa: E402

BONUS = 10.0          # >> any distance term (dist / 10 m): a strict priority for that task type
HEUR = dict(sched_learned.HEURISTIC)
PRIORITY = {"inbound_first": {**HEUR, "putaway": HEUR.get("putaway", 0.0) + BONUS},
            "outbound_first": {**HEUR, "pick": HEUR.get("pick", 0.0) + BONUS},
            "verify_first": {**HEUR, "verify": HEUR.get("verify", 0.0) + BONUS}}
_cache, BC = {}, {}


def vec(w):
    return [float(w.get(f, 0.0)) for f in sched_learned.FEATURES]


def init(bc):
    BC.update(bc)


class Probe:
    """Wraps a scheduler's plan(view): every sample_s it records what the robots and the floor look like."""

    def __init__(self, sched, cfg, sample_s):
        self.sched, self.sample_s, self.next_t = sched, sample_s, 0.0
        self.helper = sched_learned.Scheduler(cfg)          # only its candidate_tasks / endpoints
        self.sim, self.rows = None, []
        self.transport = {r["id"] for r in cfg["robots"] if r["role"] == "transport"}

    def plan(self, s):
        if s.t + 1e-9 >= self.next_t and self.sim is not None:
            self.next_t = s.t + self.sample_s
            idle = [r for r in s.idle_robots() if r["id"] in self.transport]
            try:
                feas = sum(1 for task in self.helper.candidate_tasks(s, set())
                           if self.helper.endpoints(s, task, set()) is not None)
            except Exception:                                # a probe failure must not change the run
                feas = -1
            sim = self.sim
            kind = lambda k: [sid for sid, sl in sim.slots.items() if sl["kind"] == k]  # noqa: E731
            buf, lane = kind("buffer"), kind("outbound")
            self.rows.append({"t": s.t, "idle": len(idle), "feasible": feas,
                              "buffer_occ": sum(sim.occupant[x] is not None for x in buf) / max(1, len(buf)),
                              "lane_occ": sum(sim.occupant[x] is not None for x in lane) / max(1, len(lane)),
                              "belt": len(sim.belt)})
        return self.sched.plan(s)

    def __getattr__(self, name):
        return getattr(self.sched, name)


def make_sched(name, cfg, action_seed):
    if name == "verify":
        return sched_verify.Scheduler(cfg)
    if name == "linear":
        return sched_learned.Scheduler(cfg, weights=vec(HEUR))
    if name in PRIORITY:
        return sched_learned.Scheduler(cfg, weights=vec(PRIORITY[name]))
    if name == "bc_greedy":
        return sched_ppo.Scheduler(cfg, params=BC, mode="greedy")
    if name.startswith("bc_sample"):
        return sched_ppo.Scheduler(cfg, params=BC, mode="sample", seed=action_seed)
    raise ValueError(name)


def run(job):
    path, env_seed, name, action_seed, sample_s = job
    base = _cache.get(path) or _cache.setdefault(path, json.loads(Path(path).read_text(encoding="utf-8")))
    cfg = {**base, "seed": env_seed, "robots": base["robots"][:8]}
    key = json.dumps([base["world"], base["racks"], base.get("obstacles")])
    grid, fields = _cache.get(key) or _cache.setdefault(key, (GridMap(base), {}))
    probe = Probe(make_sched(name, cfg, action_seed), cfg, sample_s)
    t0 = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        sim = LiteSim(cfg, WES(cfg, scheduler=probe, log_dir=tmp), grid=grid, fields=fields)
        probe.sim = sim
        s = sim.run()
    rm, rows = s["research_metrics"], probe.rows
    transport = [b for r, b in s["robot_busy_share"].items() if s["robot_roles"][r] == "transport"]
    feas = [r["feasible"] for r in rows if r["feasible"] >= 0]
    mean = lambda k: float(np.mean([r[k] for r in rows])) if rows else None  # noqa: E731
    tasks = rm.get("tasks", {})
    return {"scenario": Path(path).parent.parent.name.replace("marapr33_", "") + "/" + Path(path).stem.split("_")[0],
            "path": path, "env_seed": env_seed, "policy": name, "action_seed": action_seed,
            "processed": rm["units_processed"], "mis_processed": rm["mis_processed"], "mis_shipped": s["mis_shipped"],
            "released": s["units_released"], "shipped": s["units_shipped"],
            "busy_share": float(np.mean(transport)) if transport else None,
            "idle_mean": mean("idle"), "feasible_mean": float(np.mean(feas)) if feas else None,
            # share of samples where a transport robot is idle although some task could start now
            "idle_with_work_share": float(np.mean([r["idle"] > 0 and r["feasible"] > 0 for r in rows])) if rows else None,
            "no_work_share": float(np.mean([r["feasible"] == 0 for r in rows])) if rows else None,
            "buffer_occ_mean": mean("buffer_occ"), "buffer_full_share": float(np.mean([r["buffer_occ"] >= 1 for r in rows])) if rows else None,
            "lane_occ_mean": mean("lane_occ"), "belt_mean": mean("belt"),
            "short_pick": s["events"].get("SHORT_PICK", 0), "task_failed": s["events"].get("TASK_FAILED", 0),
            "dest_occupied": s["events"].get("DESTINATION_OCCUPIED", 0),
            "wait_s": {k: v.get("mean_first_assignment_wait_s") for k, v in tasks.items()},
            "never_assigned": {k: v.get("never_assigned_non_cancelled") for k, v in tasks.items()},
            "unit_lead_s": s.get("unit_lead_s"), "order_lead_all_s": s.get("order_lead_all_s"),
            "backlog_end": rm.get("unit_processing_backlog_at_end"),
            "series": rows, "wall_s": round(time.time() - t0, 1)}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenarios", nargs="+", required=True)
    ap.add_argument("--bc", required=True)
    ap.add_argument("--env-seed", type=int, default=0)
    ap.add_argument("--samples", type=int, default=8, help="sampled BC runs per scenario (action seeds 0..K-1)")
    ap.add_argument("--sample-s", type=float, default=10.0)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    paths = sorted({p for pat in args.scenarios for p in glob.glob(pat)})
    if not paths or any("/test/" in p for p in paths):
        ap.error("need validation/train scenarios; test scenarios are not allowed here")
    with np.load(args.bc) as z:
        bc = {k: z[k] for k in z.files}
    names = ["verify", "linear", "bc_greedy", "inbound_first", "outbound_first", "verify_first"]
    jobs = [(p, args.env_seed, n, 0, args.sample_s) for p in paths for n in names]
    jobs += [(p, args.env_seed, f"bc_sample_a{k}", k, args.sample_s) for p in paths for k in range(args.samples)]
    t0 = time.time()
    with Pool(args.workers, initializer=init, initargs=(bc,)) as pool:
        rows = pool.map(run, jobs, chunksize=1)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.with_suffix(".json").write_text(json.dumps(
        {"status": "EXPLORATORY (lite_sim, validation, not Webots)", "env_seed": args.env_seed,
         "bc": args.bc, "priority_weights": PRIORITY, "scenarios": paths, "rows": rows,
         "wall_s": round(time.time() - t0, 1)}, indent=1) + "\n", encoding="utf-8")
    print("wrote", args.out.with_suffix(".json"), round(time.time() - t0), "s")


if __name__ == "__main__":
    main()
