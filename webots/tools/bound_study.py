"""Bound study: how much does relaxing each bottleneck raise the processed units, and how far apart are
the assignment policies under each condition? Lite simulator only; test dates are never read.

    python tools/bound_study.py --profile smoke|quick|full [--workers N] [--design experiments/bound_study.json]
    python tools/bound_study.py --design experiments/assign_study.json --profile smoke|stage1|all

Design (variants, policies, profiles): experiments/bound_study.json. Inputs: tools/bound_inputs.py.
Every finished episode is appended to results/partial/<design>_<profile>.jsonl, so a stopped run resumes
where it left off. At the end everything (design, machine and code manifest, input check, every episode)
goes into ONE file: results/bound_study_<profile>_<time>.json.gz. That file is the result to bring back;
tools/bound_report.py reads it.

Per episode it records the processed units and the processing backlog, robot use, inbound buffer and
outbound lane occupancy, and why the pending PICKs wait (no stock on the shelf / region lane full /
startable but no robot yet), sampled every sample_s simulated seconds. For hcem it also counts, over every
step with at least one idle robot, how often the Hungarian decision differs from the greedy one with the
same scores (the stock match_stats only look at steps with two or more idle robots).
"""
import argparse
import datetime as dt
import glob
import gzip
import hashlib
import json
import math
import os
import platform
import socket
import subprocess
import sys
import tempfile
import time
import traceback
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
os.environ["VERIFY_POLICY"] = "event"
for k in ("ASSIGN_WEIGHTS", "ASSIGN_COMMIT", "ASSIGN_MATCH_ROWS"):
    os.environ.pop(k, None)

import sched_hungarian  # noqa: E402
import sched_learned  # noqa: E402
import sched_learned_hungarian  # noqa: E402
import sched_verify  # noqa: E402
from lite_sim import LiteSim  # noqa: E402
from nav import GridMap  # noqa: E402
import sched_info  # noqa: E402
from chain_bound import ChainLog, chain_bound  # noqa: E402
from patrol import Patrol  # noqa: E402
import sched_batch  # noqa: E402
import sched_prio  # noqa: E402
import sched_distil  # noqa: E402
import sched_rollout  # noqa: E402
from verify_deadline import Deadline  # noqa: E402
from wes_runner import WES  # noqa: E402

MODELS = {"cem": "models/cem_v4_existing_r0.json", "hcem": "models/hcem_v4_r0.json"}
# lookahead over H (lib/sched_rollout.py): belief = only what the WMS records say; oracle = true shelves (upper bound)
ROLLOUT = {"roll_b": {"mode": "belief", "k": 3, "horizon_s": 120.0, "w_put": 0.5, "log": True},
           "roll_b5": {"mode": "belief", "k": 3, "horizon_s": 300.0, "w_put": 0.5},
           "roll_o": {"mode": "oracle", "k": 3, "horizon_s": 120.0, "w_put": 0.5, "w_wrong": 1.0}}
ROLLOUT_DATA = ROOT / "results" / "rollout_data"   # roll_b's options and values per step, for tools/distil_rollout.py
# probe v9 candidates on top of batch picking (lib/sched_batch.py): late lane binding, dual command, idle placement
BX = {"bx_late3": {"rule": "fcfs", "cap": 3, "late": True}, "bx_late5": {"rule": "fcfs", "cap": 5, "late": True},
      "bx_dual": {"rule": "fcfs", "cap": 3, "dual": True}, "bx_stay": {"rule": "fcfs", "cap": 3, "stage": "stay"},
      "bx_stage": {"rule": "fcfs", "cap": 3, "stage": "aisle"},
      # probe v10: zone picking (2 / 4 bands of rack rows) and order-first batching
      "bx_zone2": {"rule": "fcfs", "cap": 3, "zones": 2}, "bx_zone4": {"rule": "fcfs", "cap": 3, "zones": 4},
      "bx_order": {"rule": "order", "cap": 3},
      # probe v11: the inbound flow. prio: H that does not starve putaways (lib/sched_prio.py); xdock: cross-docking;
      # learned: prio weights from a model file (tools/cem_prio.py), with cross-docking
      # win: putaways added to the candidate window only (no bonus); prio: window + bonuses
      "bx_win": {"rule": "fcfs", "cap": 3, "base": "win"}, "bx_prio": {"rule": "fcfs", "cap": 3, "base": "prio"},
      "bx_xdock": {"rule": "fcfs", "cap": 3, "xdock": True},
      "bx_win_xdock": {"rule": "fcfs", "cap": 3, "base": "win", "xdock": True},
      "bx_learned": {"rule": "fcfs", "cap": 3, "base": "prio_model", "xdock": True}}
_cache = {}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def model_of(design, policy, robots):
    """Weights file of a learned policy (relative to webots/), or None for a fixed rule. A design's
    "models" entry is a path or {robot count: path} (weights trained for that many robots)."""
    m = {**MODELS, **design.get("models", {})}.get(policy)
    if isinstance(m, dict):
        return m.get(str(robots), False)      # False: this policy is not part of the design at that robot count
    return m


def weights(model):
    w = json.loads((ROOT / model).read_text(encoding="utf-8"))["weights"]
    return [float(w.get(f, 0.0)) for f in sched_learned.FEATURES]


class HungarianCounted(sched_learned_hungarian.Scheduler):
    """Hungarian-CEM, plus how often it differs from greedy on every step with >= 1 idle robot."""

    def __init__(self, cfg, weights=None):
        super().__init__(cfg, weights=weights)
        self.all_steps = {"steps_with_idle": 0, "differs": 0, "single_idle_steps": 0, "differs_single_idle": 0}

    def match(self, s, cands, role_of, idle, taken, out, res):
        start = len(out)
        greedy = []
        sched_learned.Assign.match(self, s, cands, role_of, idle, set(taken), greedy, {})
        super().match(s, cands, role_of, idle, taken, out, res)
        n_idle = len({c[2] for c in cands if not c[3]})
        if n_idle >= 1:
            key = lambda ds: {(d["robot_id"], d["task_id"]) for d in ds}  # noqa: E731
            differs = key(out[start:]) != key(greedy)
            st = self.all_steps
            st["steps_with_idle"] += 1
            st["differs"] += differs
            if n_idle == 1:
                st["single_idle_steps"] += 1
                st["differs_single_idle"] += differs


class Batch:
    """Plans only every period_s (a batching window, as large systems match in periodic batches): robots and
    tasks that become free in between wait for the next batch. Events are still handled at once."""

    def __init__(self, sched, period_s):
        self.sched, self.period, self.next_t = sched, float(period_s), 0.0

    def plan(self, s):
        if s.t + 1e-9 < self.next_t:
            return []
        self.next_t = s.t + self.period
        return self.sched.plan(s)

    def __getattr__(self, name):
        if name.startswith("__") or name == "sched":   # copy.deepcopy probes dunders on an empty object
            raise AttributeError(name)
        return getattr(self.sched, name)


def make_sched(policy, cfg, model=None):
    """Learned policies (a weights file): names starting with "hcem" pair with Hungarian, others greedily."""
    if policy == "team":
        return sched_verify.Scheduler(cfg)
    if policy in ("heuristic", "heur"):
        return sched_learned.Scheduler(cfg, weights=[sched_learned.HEURISTIC.get(f, 0.0) for f in sched_learned.FEATURES])
    if policy == "H":
        return sched_hungarian.Scheduler(cfg)
    if policy in ROLLOUT:                 # lookahead over H (lib/sched_rollout.py)
        return sched_rollout.Rollout(sched_hungarian.Scheduler(cfg), cfg, **ROLLOUT[policy])
    if policy in BX:
        o = dict(BX[policy])
        stage, kind = o.pop("stage", None), o.pop("base", "H")
        if kind == "prio":
            base = sched_prio.Scheduler(cfg)
        elif kind == "win":
            base = sched_prio.Scheduler(cfg, w_put=0.0, w_demand=0.0, w_buf=0.0)
        elif kind == "prio_model":
            w = json.loads((ROOT / model).read_text(encoding="utf-8"))
            base = sched_prio.Scheduler(cfg, **{k: w[k] for k in ("w_put", "w_demand", "w_buf") if k in w})
        else:
            base = sched_hungarian.Scheduler(cfg)
        sc = sched_batch.Batch(base, cfg, **o)
        return sched_batch.Stage(sc, cfg, mode=stage) if stage else sc
    if policy.startswith("batch_"):       # batch picking over H: batch_fcfs / _seed / _region / _acc (lib/sched_batch.py)
        return sched_batch.Batch(sched_hungarian.Scheduler(cfg), cfg, rule=policy[len("batch_"):],
                                 cap=int(cfg.get("trip_cap", 3)))
    if policy.startswith("dist_"):        # the lookahead distilled into a linear score (lib/sched_distil.py)
        return sched_distil.Distilled(sched_hungarian.Scheduler(cfg), cfg,
                                      json.loads((ROOT / model).read_text(encoding="utf-8")))
    if policy.startswith(("learned_info", "hlearned_info")):
        # learned weights + info weight (tools/cem_info.py): {"weights", "lam"}; "h...": the same score, but the idle
        # robots and tasks of a step are paired by an optimal matching (Hungarian) instead of best-first
        d = json.loads((ROOT / model).read_text(encoding="utf-8"))
        cls = sched_info.HungarianScheduler if policy.startswith("h") else sched_info.GreedyScheduler
        sc = cls(cfg, lam=d["lam"], weights=[float(d["weights"].get(f, 0.0)) for f in sched_learned.FEATURES])
        sc.w_fleet = {f: float(d["weights"].get(f, 0.0)) for f in sched_learned.FLEET_FEATURES}
        return sc
    if policy.startswith("info_"):      # info_g05 / info_g1 / info_h1: lam 0.5 / 1 / 1, greedy (g) or Hungarian (h)
        kind, digits = policy[5], policy[6:]
        lam = float(digits) / 10 if digits.startswith("0") else float(digits)
        cls = sched_info.GreedyScheduler if kind == "g" else sched_info.HungarianScheduler
        return cls(cfg, lam=lam)
    if policy == "heur_commit":         # heuristic score; a busy robot that wins a task keeps it (one-step chaining)
        sc = sched_learned.Scheduler(cfg, weights=[sched_learned.HEURISTIC.get(f, 0.0) for f in sched_learned.FEATURES])
        sc.commit = True
        return sc
    if model is None:
        raise ValueError(f"{policy}: no weights file")
    if policy.startswith("hcem"):
        return HungarianCounted(cfg, weights=weights(model))
    return sched_learned.Scheduler(cfg, weights=weights(model))


class Probe:
    """Wraps plan(view): every sample_s records robots, buffer, lanes and why pending PICKs wait."""

    def __init__(self, sched, cfg, sample_s):
        self.sched, self.sample_s, self.next_t, self.last_t = sched, sample_s, 0.0, None
        self.helper = sched_learned.Scheduler(cfg, weights=[0.0] * len(sched_learned.FEATURES))
        self.sim = None
        self.transport = {r["id"] for r in cfg["robots"] if r["role"] == "transport"}
        self.lanes = {reg: v["slots"] for reg, v in cfg["outbound"]["lanes"].items()}
        self.acc = {"samples": 0, "idle": 0, "idle_with_work": 0, "no_work": 0, "feasible": 0,
                    "buffer_occ": 0.0, "buffer_full": 0, "lane_occ": 0.0, "any_lane_full": 0, "lanes_full": 0,
                    "belt": 0, "pick_wait_s": {"stock": 0.0, "stock_hidden": 0.0, "lane_full": 0.0, "robot": 0.0},
                    "pending_picks": 0}
        # Every decision step: idle transport robots (k) and new assignments made together (m), as histograms
        # {k: steps}; k_assign: idle robots on the steps that assigned something (the size of the matching
        # problem actually solved). Pairing can only matter where two or more robots are matched at once.
        self.idle_hist, self.assign_hist, self.k_assign_hist = {}, {}, {}

    def plan(self, s):
        if self.sim is not None and s.t + 1e-9 >= self.next_t:
            self.sample(s)
        k = sum(1 for r in s.idle_robots() if r["id"] in self.transport)
        if k:
            self.idle_hist[k] = self.idle_hist.get(k, 0) + 1
        out = self.sched.plan(s)
        m = sum(1 for d in out if d.get("action") == "EXECUTE")
        if m:
            self.assign_hist[m] = self.assign_hist.get(m, 0) + 1
            self.k_assign_hist[k] = self.k_assign_hist.get(k, 0) + 1
        return out

    def sample(self, s):
        dt_ = 0.0 if self.last_t is None else s.t - self.last_t
        self.last_t, self.next_t = s.t, s.t + self.sample_s
        a, sim = self.acc, self.sim
        try:
            idle = [r for r in s.idle_robots() if r["id"] in self.transport]
            w = s._w                                         # read only: one pass over the records per sample
            stocked = {r["item"] for sid, r in w.rec.items()
                       if r["item"] is not None and r["reserved_by"] is None and w.slots[sid]["kind"] == "rack"}
            lane_ok = {reg: s.lane_free_slot(reg, exclude=()) is not None for reg in self.lanes}
            pending = s.pending_tasks()
            physical = {sim.sku_of[lpn] for sid, lpn in sim.occupant.items()
                        if lpn is not None and sim.slots[sid]["kind"] == "rack"}
            feas = 0
            for t in pending:
                if t["task_type"] == "PICK":
                    feas += t["item_id"] in stocked and lane_ok.get(t["region"], False)
                else:
                    feas += self.helper.endpoints(s, t, set()) is not None
            buf = [x for x, sl in sim.slots.items() if sl["kind"] == "buffer"]
            occ = {reg: sum(sim.occupant[x] is not None for x in sl) for reg, sl in self.lanes.items()}
            full = sum(occ[reg] >= len(sl) for reg, sl in self.lanes.items())
            a["samples"] += 1
            a["idle"] += len(idle)
            a["feasible"] += feas
            a["idle_with_work"] += bool(idle) and feas > 0
            a["no_work"] += feas == 0
            b = sum(sim.occupant[x] is not None for x in buf) / max(1, len(buf))
            a["buffer_occ"] += b
            a["buffer_full"] += b >= 1
            a["lane_occ"] += sum(occ.values()) / max(1, sum(len(v) for v in self.lanes.values()))
            a["any_lane_full"] += full > 0
            a["lanes_full"] += full
            a["belt"] += len(sim.belt)
            for t in pending:
                if t["task_type"] != "PICK":
                    continue
                a["pending_picks"] += 1
                if dt_ <= 0:
                    continue
                why = ("stock" if t["item_id"] not in stocked else
                       "lane_full" if not lane_ok.get(t["region"], False) else "robot")
                a["pick_wait_s"][why] += dt_
                if why == "stock" and t["item_id"] in physical:      # on a shelf, but not in the record
                    a["pick_wait_s"]["stock_hidden"] += dt_
        except Exception:                                    # a probe failure must not change the run
            a["probe_errors"] = a.get("probe_errors", 0) + 1

    def __getattr__(self, name):
        if name.startswith("__") or name == "sched":   # copy.deepcopy probes dunders on an empty object
            raise AttributeError(name)
        return getattr(self.sched, name)


def build_cfg(base, variant, env_seed):
    n = variant.get("robots", 8)
    robots = [dict(base["robots"][i % len(base["robots"])], id=i, **{"def": f"R{i}", "name": f"robot_{i}"})
              for i in range(n)]
    # mixed fleet: robot i gets fleet[i % len(fleet)] (e.g. {"type": "L", "speed_mps": 0.5, "size": 1.5})
    fleet = variant.get("fleet") or []
    for i, r in enumerate(robots):
        if fleet:
            r.update(fleet[i % len(fleet)])
    cfg = {**base, "seed": env_seed, "robots": robots}
    if "outbound" in variant:
        cfg["outbound"] = {**base["outbound"], **variant["outbound"]}
    if "belt" in variant:
        cfg["belt"] = {**base["belt"], **variant["belt"]}
    # wave release in batches: every wave waits for the next multiple of release_every_s (never earlier than before),
    # so the orders of that period come out together, as in wave picking
    every = float(variant.get("release_every_s") or 0.0)
    if every > 0:
        out = cfg.get("outbound", base["outbound"])
        cfg["outbound"] = {**out, "waves": [dict(w, release_t=math.ceil(w["release_t"] / every - 1e-9) * every)
                                            for w in out["waves"]]}
    cfg.update(variant.get("wms", {}))            # e.g. putaway_fresh_s (lib/wms.py choose_putaway_slot)
    return cfg


def run(job):
    vname, variant, policy, path, env_seed, sample_s, duration, model, model_sha = job
    row = {"variant": vname, "policy": policy, "path": path, "env_seed": env_seed,
           "part": Path(path).parent.name, "date": Path(path).stem.split("_")[0], "robots": variant.get("robots", 8),
           "model": model, "model_sha256": model_sha}
    t0 = time.time()
    try:
        base = _cache.get(path) or _cache.setdefault(path, json.loads(Path(path).read_text(encoding="utf-8")))
        cfg = build_cfg(base, variant, env_seed)
        end = duration or base["episode"]["duration_s"]
        units, orders = {}, set()
        for w in base["outbound"]["waves"]:
            if w["release_t"] <= end:
                for ln in w["lines"]:
                    units[ln["region"]] = units.get(ln["region"], 0) + ln["qty"]
                    orders.add(ln["order"])
        row["region_max_share"] = max(units.values()) / sum(units.values()) if units else None
        row["orders_released"] = len(orders)
        key = json.dumps([base["world"], base["racks"], base.get("obstacles")])
        grid, fields = _cache.get(key) or _cache.setdefault(key, (GridMap(base), {}))
        # explicit verification baselines: VERIFY_* for this variant only (read when the scheduler is made)
        saved_env = {k: os.environ.get(k) for k in variant.get("verify", {})}
        os.environ.update({k: str(v) for k, v in variant.get("verify", {}).items()})
        try:
            sched = raw = make_sched(policy, cfg, model)
        finally:
            for k, v in saved_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        if variant.get("batch_s"):
            sched = Batch(sched, variant["batch_s"])
        # verify deadline: enforced when the variant sets one, otherwise only measured (600 s)
        dl = Deadline(sched, variant.get("verify_deadline_s", 600.0), enforce="verify_deadline_s" in variant)
        # idle patrol past stale rack slots (lib/patrol.py), around everything else
        pat = Patrol(dl, cfg, **variant["patrol"]) if variant.get("patrol") is not None else None
        probe = Probe(pat or dl, cfg, sample_s)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            chain = ChainLog() if variant.get("chain_bound") else None
            sim = LiteSim(cfg, WES(cfg, scheduler=probe, log_dir=tmp), grid=grid, fields=fields,
                          event_sink=chain.sink if chain else None, **variant.get("sim", {}))
            probe.sim = sim
            if pat is not None:
                pat.sim = sim
            if hasattr(raw, "sim"):
                raw.sim = sim                         # sched_info: routes and visible slots
            s = sim.run(duration) if duration else sim.run()
            if chain:
                row["chain"] = chain_bound(chain, sim)
            if getattr(raw, "records", None):        # roll_b: its options and values, the distillation's data
                ROLLOUT_DATA.mkdir(parents=True, exist_ok=True)
                with gzip.open(ROLLOUT_DATA / f"{vname}__{policy}__{row['date']}.json.gz", "wt", encoding="utf-8") as fh:
                    json.dump({"variant": vname, "policy": policy, "date": row["date"],
                               "features": list(sched_distil.DFEATURES), "steps": raw.records}, fh)
            done = {}
            for tk in sim.wes.wms.tasks.values():
                if tk["status"] == "COMPLETED":
                    done[tk["task_type"]] = done.get(tk["task_type"], 0) + 1
            row["tasks_done"] = done
        rm, a = s["research_metrics"], probe.acc
        n = max(1, a["samples"])
        transport = [b for r, b in s["robot_busy_share"].items() if s["robot_roles"][r] == "transport"]
        tasks = rm.get("tasks", {})
        row.update(
            processed=rm["units_processed"], mis_processed=rm["mis_processed"], mis_shipped=s["mis_shipped"],
            released=s["units_released"], shipped=s["units_shipped"],
            processing_backlog_auc_s=rm.get("unit_processing_backlog_auc_s"),
            processing_backlog_end=rm.get("unit_processing_backlog_at_end"),
            backlog_auc_s=rm.get("unit_backlog_auc_s"),
            unit_lead_s=s.get("unit_lead_s"), order_lead_all_s=s.get("order_lead_all_s"),
            order_tardiness_s=s.get("order_tardiness_s"), orders_completed=s.get("orders_completed"),
            busy_share=sum(transport) / len(transport) if transport else None,
            idle_mean=a["idle"] / n, feasible_mean=a["feasible"] / n,
            idle_with_work_share=a["idle_with_work"] / n, no_work_share=a["no_work"] / n,
            buffer_occ_mean=a["buffer_occ"] / n, buffer_full_share=a["buffer_full"] / n,
            lane_occ_mean=a["lane_occ"] / n, any_lane_full_share=a["any_lane_full"] / n,
            lanes_full_mean=a["lanes_full"] / n, belt_mean=a["belt"] / n,
            pick_wait_s=a["pick_wait_s"], pending_picks_mean=a["pending_picks"] / n,
            probe_errors=a.get("probe_errors", 0),
            events={k: s["events"].get(k, 0) for k in ("SHORT_PICK", "ITEM_MISMATCH", "DESTINATION_OCCUPIED",
                                                        "TASK_FAILED", "OUTBOUND_DEPARTED")},
            waits={k: v.get("mean_first_assignment_wait_s") for k, v in tasks.items()},
            never_assigned={k: v.get("never_assigned_non_cancelled") for k, v in tasks.items()},
            completed={k: v.get("completed") for k, v in tasks.items()},
            verify=dl.stats(),
            idle_hist={str(k): v for k, v in sorted(probe.idle_hist.items())},
            assign_hist={str(k): v for k, v in sorted(probe.assign_hist.items())},
            k_assign_hist={str(k): v for k, v in sorted(probe.k_assign_hist.items())},
            robot_travel=s.get("robot_travel"), record_fix=s.get("record_fix"), passive=s.get("passive"),
            record_quality=s.get("record_quality"),
            n_robots=len(cfg["robots"]), rack_slots=sum(1 for sl in cfg["slots"] if sl["kind"] == "rack"),
            patrol=dict(pat.stats) if pat is not None else None, route=s.get("route"),
            rollout=dict(raw.stats) if policy in ROLLOUT or policy.startswith("dist_") else None,
            batch=(dict(raw.stats) if policy.startswith("batch_") else
                   {**getattr(getattr(raw, "sched", None), "stats", {}), **raw.stats} if policy in BX else None),
            trips={k: s["wes_stats"]["counts"].get(k, 0) for k in ("trips", "trip_tasks")}
            if isinstance((s.get("wes_stats") or {}).get("counts"), dict) else None,
            fleet=[r.get("type") for r in cfg["robots"]] if variant.get("fleet") else None,
            speed_aware=bool(cfg.get("dispatch_speed_aware", False)),
            robot_busy=s.get("robot_busy_share"),
        )
        if policy.startswith("hcem"):
            row["match_stats"] = dict(raw.match_stats)
            row["match_all_steps"] = dict(raw.all_steps)
    except Exception as e:  # noqa: BLE001 - recorded; the study goes on
        row["error"] = repr(e)
        row["traceback"] = traceback.format_exc()[-2000:]
    row["wall_s"] = round(time.time() - t0, 1)
    return row


def pick_days(rule, days):
    if rule == "all":
        return days
    if rule == "every_4th":
        return days[::4]
    if isinstance(rule, list):
        return [d for d in days if d in rule]
    raise SystemExit(f"unknown day rule {rule}")


def plan_jobs(design, profile):
    split = json.loads((ROOT / design["split"]).read_text(encoding="utf-8"))
    variants = [v for v in design["variants"] if v["name"] in profile.get("variants", [v["name"] for v in design["variants"]])]
    policies = profile.get("policies", list(design["policies"]))
    jobs, missing, no_model = [], [], set()
    for v in variants:
        models = {}
        for policy in [p for p in policies if p in v.get("policies", policies)]:
            m = model_of(design, policy, v.get("robots", 8))
            if m is False:
                continue
            if m and not (ROOT / m).is_file():
                no_model.add(f"{policy} ({m})")
                continue
            models[policy] = (m, sha(ROOT / m) if m else None)
        sset = design["scenario_sets"][v["set"]]
        for part in design["parts"]:
            seed = design["scenario_seeds"][part]
            for day in pick_days(profile["days"].get(part, "all"), sorted(split[part])):
                if v.get("days") and day not in v["days"]:      # a variant may be limited to some days
                    continue
                path = ROOT / sset["folder"] / part / f"{day}_s{seed}_l{sset['level']:g}.json"
                if not path.is_file():
                    missing.append(str(path.relative_to(ROOT)))
                    continue
                rel = str(path.relative_to(ROOT)).replace("\\", "/")
                seeds = profile["env_seeds"]
                for policy, (m, msha) in models.items():
                    for es in (seeds.get(part, [0]) if isinstance(seeds, dict) else seeds):
                        jobs.append((v["name"], v, policy, rel, es, design.get("sample_s", 10.0), profile.get("duration_s"),
                                     m, msha))
    if no_model:
        print(f"not trained yet, skipped: {sorted(no_model)}", flush=True)
    return jobs, sorted(set(missing))


def read_partial(path):
    """Finished episodes of earlier runs; a line cut off by a killed run is skipped (it runs again)."""
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def git(*args):
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    except Exception:  # noqa: BLE001
        return None


def manifest(design_path, jobs):
    import numpy
    import scipy
    used = sorted({j[3] for j in jobs})
    return {"git_commit": git("rev-parse", "HEAD"), "git_branch": git("rev-parse", "--abbrev-ref", "HEAD"),
            "git_dirty": (git("status", "--porcelain") or "").splitlines(),
            "python": sys.version, "numpy": numpy.__version__, "scipy": scipy.__version__,
            "platform": platform.platform(), "cpu_count": os.cpu_count(), "host": socket.gethostname(),
            "design_sha256": sha(design_path),
            "models": {m: {"sha256": sha(ROOT / m),
                           **{k: v for k, v in json.loads((ROOT / m).read_text(encoding="utf-8")).items()
                              if k in ("weights", "cost", "assign", "robots", "history")}}
                       for m in sorted({j[7] for j in jobs if j[7]})},
            "scenarios": {p: sha(ROOT / p) for p in used}}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", default="quick")
    ap.add_argument("--design", type=Path, default=ROOT / "experiments/bound_study.json")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    ap.add_argument("--out-dir", type=Path, default=ROOT / "results")
    a = ap.parse_args()
    design = json.loads(a.design.read_text(encoding="utf-8"))
    if a.profile not in design["profiles"]:
        ap.error(f"profile must be one of {list(design['profiles'])}")
    profile = design["profiles"][a.profile]
    jobs, missing = plan_jobs(design, profile)
    if any("/test/" in j[3] for j in jobs):
        raise SystemExit("test scenarios are not allowed in the bound study")
    if missing:
        print(f"WARNING: {len(missing)} scenario files missing (run tools/bound_inputs.py first), e.g. {missing[:3]}")
    if not jobs:
        raise SystemExit("no jobs: generate the inputs with tools/bound_inputs.py")
    partial = a.out_dir / "partial" / f"{design.get('partial') or design['name'] + '_' + a.profile}.jsonl"
    partial.parent.mkdir(parents=True, exist_ok=True)
    keyf = lambda r: (r["variant"], r["policy"], r["path"], r["env_seed"], r.get("model_sha256"))  # noqa: E731
    done = {}
    for r in read_partial(partial):
        if "error" not in r:
            done[keyf(r)] = r
    if partial.exists() and partial.stat().st_size and not partial.read_bytes().endswith(b"\n"):
        with partial.open("a", encoding="utf-8") as fh:      # a run killed mid-line: start the next row on a new line
            fh.write("\n")
    todo = [j for j in jobs if (j[0], j[2], j[3], j[4], j[8]) not in done]
    started = dt.datetime.now(dt.timezone.utc)
    print(f"{len(jobs)} episodes in profile '{a.profile}', {len(done)} already done, {len(todo)} to run, "
          f"{a.workers} workers", flush=True)
    t0 = time.time()
    if todo:
        with Pool(a.workers) as pool, partial.open("a", encoding="utf-8") as fh:
            for i, r in enumerate(pool.imap_unordered(run, todo, chunksize=1), 1):
                fh.write(json.dumps(r) + "\n")
                fh.flush()
                if "error" not in r:
                    done[keyf(r)] = r
                if i % 25 == 0 or i == len(todo) or "error" in r:
                    eta = (time.time() - t0) / i * (len(todo) - i)
                    print(f"{i}/{len(todo)} episodes, {time.time() - t0:.0f} s, about {eta / 60:.0f} min left"
                          + (f"  ERROR {r['variant']} {r['policy']} {r['date']}: {r['error'][:120]}" if "error" in r else ""),
                          flush=True)
    planned = {(j[0], j[2], j[3], j[4], j[8]) for j in jobs}
    rows = [done[k] for k in sorted(done) if k in planned]
    failures = []
    for r in read_partial(partial):
        if "error" in r and keyf(r) not in done:
            failures.append(r)
    extras = {}
    for name in ("setup_report.json", "inputs_check.json", "training.json", "training_info.json", "distil_info.json"):
        p = a.out_dir / name
        if p.exists():
            extras[name] = json.loads(p.read_text(encoding="utf-8"))
    stamp = started.strftime("%Y%m%d-%H%M%S")
    out = a.out_dir / f"{design.get('bundle', 'bound_study')}_{a.profile}_{stamp}.json.gz"
    bundle = {"format": "bound_study_bundle/1", "design": design, "profile_name": a.profile, "profile": profile,
              "started_utc": started.isoformat(), "finished_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
              "wall_s": round(time.time() - t0, 1), "episodes_planned": len(jobs), "episodes_ok": len(rows),
              "missing_inputs": missing, "manifest": manifest(a.design, jobs), "extras": extras,
              "rows": rows, "failures": failures}
    with gzip.open(out, "wt", encoding="utf-8") as f:
        json.dump(bundle, f)
    print(f"\nRESULT FILE: {out}  ({out.stat().st_size / 1e6:.1f} MB, {len(rows)} episodes ok, "
          f"{len(failures)} failed, {len(missing)} inputs missing)")
    try:
        sys.path.insert(0, str(ROOT / "tools"))
        import importlib
        importlib.import_module(design.get("report", "bound_report")).report(bundle)
    except Exception as e:  # noqa: BLE001
        print("report failed:", repr(e))


if __name__ == "__main__":
    main()
