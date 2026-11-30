"""Exploratory lite_sim comparison: team WES, linear HEURISTIC, CEM, ES, BC, PPO on the same
scenarios and episode seeds (paired). Not a Webots result.

    python tools/compare_lite.py --scenarios "logs/marapr33_*/validation/*.json" --seeds 0 1 2 \\
        --bc models/ppo_marapr33_r0/frozen_bc.npz --ppo models/ppo_marapr33_r0/frozen_ppo.npz \\
        --out experiments/ppo_lite_validation
"""
import argparse
import glob
import hashlib
import json
import os
import random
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

ORDER = ("verify", "linear", "cem", "es", "bc", "ppo")
LABEL = {"verify": "Team WES (sched_verify)", "linear": "Linear HEURISTIC (ES/CEM/BC start)",
         "cem": "CEM (27 days, 2 iters)", "es": "ES (27 days, 2 iters)", "bc": "BC (imitates linear)",
         "ppo": "PPO (BC + PPO)"}
_cfgs, _layouts, POL = {}, {}, {}


def init(policies):
    POL.update(policies)


def run(job):
    path, seed, name = job
    if path not in _cfgs:
        _cfgs[path] = json.loads(Path(path).read_text(encoding="utf-8"))
    base = _cfgs[path]
    cfg = {**base, "seed": seed, "robots": base["robots"][:8]}
    key = json.dumps([base["world"], base["racks"], base.get("obstacles")])
    if key not in _layouts:
        _layouts[key] = (GridMap(base), {})
    grid, fields = _layouts[key]
    kind, val = POL[name]
    if kind == "verify":
        sched = sched_verify.Scheduler(cfg)
    elif kind == "linear":
        sched = sched_learned.Scheduler(cfg, weights=val)
    else:
        sched = sched_ppo.Scheduler(cfg, params=val, mode="greedy")
    t0 = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        s = LiteSim(cfg, WES(cfg, scheduler=sched, log_dir=tmp), grid=grid, fields=fields).run()
    rm = s["research_metrics"]
    return {"scenario": Path(path).parent.parent.name.replace("marapr33_", "") + "/" + Path(path).stem.split("_")[0],
            "path": path, "seed": seed, "policy": name, "processed": rm["units_processed"],
            "mis_processed": rm["mis_processed"], "mis_shipped": s["mis_shipped"], "released": s["units_released"],
            "wall_s": round(time.time() - t0, 1)}


def weights_of(path):
    w = json.loads(Path(path).read_text())["weights"]
    return [float(w.get(f, 0.0)) for f in sched_learned.FEATURES]


def bootstrap(diffs, n=10000, seed=0):
    rng = random.Random(seed)
    means = sorted(sum(rng.choice(diffs) for _ in diffs) / len(diffs) for _ in range(n))
    return means[int(0.025 * n)], means[int(0.975 * n) - 1]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenarios", nargs="+", required=True)
    ap.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2])
    ap.add_argument("--cem", default="models/marapr33_cem_full_r0.json")
    ap.add_argument("--es", default="models/marapr33_es_full_r0.json")
    ap.add_argument("--bc")
    ap.add_argument("--ppo")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out", type=Path, required=True, help="output prefix (.json and .md)")
    ap.add_argument("--title", default="lite_sim exploratory comparison")
    args = ap.parse_args()
    paths = sorted({p for pat in args.scenarios for p in glob.glob(pat)})
    if not paths:
        ap.error("no scenarios")
    pol = {"verify": ("verify", None),
           "linear": ("linear", [sched_learned.HEURISTIC.get(f, 0.0) for f in sched_learned.FEATURES]),
           "cem": ("linear", weights_of(args.cem)), "es": ("linear", weights_of(args.es))}
    files = {"cem": args.cem, "es": args.es}
    for name in ("bc", "ppo"):
        p = getattr(args, name)
        if p:
            with np.load(p) as z:
                pol[name] = ("ppo", {k: z[k] for k in z.files})
            files[name] = p
    names = [n for n in ORDER if n in pol]
    jobs = [(p, s, n) for p in paths for s in args.seeds for n in names]
    t0 = time.time()
    with Pool(args.workers, initializer=init, initargs=(pol,)) as pool:
        rows = pool.map(run, jobs, chunksize=1)
    by = {(r["path"], r["seed"], r["policy"]): r for r in rows}
    total = {n: sum(by[(p, s, n)]["processed"] for p in paths for s in args.seeds) for n in names}
    mis = {n: sum(by[(p, s, n)]["mis_processed"] for p in paths for s in args.seeds) for n in names}
    mship = {n: sum(by[(p, s, n)]["mis_shipped"] for p in paths for s in args.seeds) for n in names}
    # paired difference vs team WES, per scenario (mean over seeds); bootstrap over scenarios
    scen_mean = {n: [np.mean([by[(p, s, n)]["processed"] for s in args.seeds]) for p in paths] for n in names}
    paired = {}
    for n in names:
        if n == "verify":
            continue
        d = [a - b for a, b in zip(scen_mean[n], scen_mean["verify"])]
        lo, hi = bootstrap(d)
        paired[n] = {"mean_diff_per_scenario": float(np.mean(d)), "ci95": [lo, hi],
                     "wins": int(sum(x > 0 for x in d)), "ties": int(sum(x == 0 for x in d)), "losses": int(sum(x < 0 for x in d))}
    total = {k: int(v) for k, v in total.items()}; mis = {k: int(v) for k, v in mis.items()}; mship = {k: int(v) for k, v in mship.items()}
    out = {"title": args.title, "simulator": "lite", "status": "EXPLORATORY (not Webots, not final)",
           "scenarios": paths, "seeds": args.seeds, "policies": {n: LABEL[n] for n in names},
           "model_files": {n: {"path": f, "sha256": hashlib.sha256(Path(f).read_bytes()).hexdigest()} for n, f in files.items()},
           "total_processed": total, "total_mis_processed": mis, "total_mis_shipped": mship,
           "paired_vs_verify": paired, "rows": rows, "wall_s": round(time.time() - t0, 1)}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.with_suffix(".json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    scen = sorted({(r["scenario"], r["path"]) for r in rows})
    lines = [f"# {args.title}", "", "**예비 실험(탐색적). lite_sim 결과이며 Webots 최종 성능이 아니다.**", "",
             f"시나리오 {len(paths)}개 × episode seed {args.seeds}. 값 = seed 평균 `units_processed`.", "",
             "| 시나리오 | " + " | ".join(names) + " |", "|---|" + "---:|" * len(names)]
    for label, p in scen:
        lines.append(f"| {label} | " + " | ".join(f"{np.mean([by[(p, s, n)]['processed'] for s in args.seeds]):.1f}" for n in names) + " |")
    lines.append("| **합계 (모든 seed)** | " + " | ".join(f"**{total[n]}**" for n in names) + " |")
    lines.append("| mis_processed 합계 | " + " | ".join(str(mis[n]) for n in names) + " |")
    lines.append("| mis_shipped 합계 | " + " | ".join(str(mship[n]) for n in names) + " |")
    lines += ["", "팀 WES 대비 시나리오당 평균 차이 (시나리오 단위 bootstrap 95% 구간, 10,000회):", "",
              "| 정책 | 평균 차이 | 95% 구간 | 승/무/패 |", "|---|---:|---|---|"]
    for n, v in paired.items():
        lines.append(f"| {n} | {v['mean_diff_per_scenario']:+.1f} | [{v['ci95'][0]:+.1f}, {v['ci95'][1]:+.1f}] | "
                     f"{v['wins']}/{v['ties']}/{v['losses']} |")
    lines += ["", "정책: " + "; ".join(f"`{n}` = {LABEL[n]}" for n in names), ""]
    args.out.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
