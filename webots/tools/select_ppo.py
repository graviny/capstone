"""Multi-seed check of the leading checkpoints of a PPO run (validation only, lite_sim, exploratory).

Rule (fixed before looking at the results):
  1. Candidates = the --top checkpoints by the training-time validation score (greedy, env seed 0,
     processed - 10000 * mis_processed), plus every --extra network (e.g. the BC start, another run's pick).
  2. Each candidate runs greedy on every validation scenario with env seeds --seeds.
  3. Pick = the run's candidate with the highest mean processed over all (scenario, seed) with no
     mis_processed / mis_shipped; ties go to the earlier iteration. Extras are compared, never picked.
Writes <out>.json/.md and copies the pick to <out>_frozen.npz. Never overwrites, never reads test data.

  python tools/select_ppo.py --run models/ppo_marapr33_r1 --extra bc=models/ppo_marapr33_r1/bc_start.npz \\
      --val "logs/marapr33_*/validation/*.json" --out models/ppo_marapr33_r1/selection
"""
import argparse
import glob
import hashlib
import json
import shutil
import sys
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from train_ppo_group import rollout  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", type=Path, required=True)
    ap.add_argument("--val", nargs="+", required=True)
    ap.add_argument("--top", type=int, default=3)
    ap.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2, 3, 4])
    ap.add_argument("--extra", nargs="*", default=[], help="name=path.npz, compared but not picked")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    val = sorted({p for pat in args.val for p in glob.glob(pat)})
    if not val or any("/test/" in p for p in val):
        ap.error("validation scenarios only")
    for suf in (".json", ".md", "_frozen.npz"):
        if Path(str(args.out) + suf).exists():
            ap.error(f"{args.out}{suf} exists: never overwritten")
    hist = json.loads((args.run / "history.json").read_text())
    evals = [e for e in hist["evals"] if e["tag"] != "bc"]
    evals.sort(key=lambda e: (-(e["processed"] - 10000 * e["mis_processed"]), e["iteration"]))
    cands = {e["tag"]: (args.run / f"{e['tag']}.npz", e["iteration"]) for e in evals[:args.top]}
    extras = dict(x.split("=", 1) for x in args.extra)
    nets = {}
    for name, path in [(k, v[0]) for k, v in cands.items()] + [(k, Path(v)) for k, v in extras.items()]:
        with np.load(path) as z:
            nets[name] = ({k: z[k] for k in z.files}, str(path), hashlib.sha256(path.read_bytes()).hexdigest())
    jobs, keys = [], []
    for name, (params, _, _) in nets.items():
        for p in val:
            for s in args.seeds:
                jobs.append((p, s, 8, "greedy", params, 0))
                keys.append((name, p, s))
    t0 = time.time()
    with Pool(args.workers, maxtasksperchild=8) as pool:
        rows = pool.map(rollout, jobs, chunksize=1)
    res = {}
    for (name, p, s), r in zip(keys, rows):
        res.setdefault(name, []).append({"scenario": Path(p).parent.parent.name + "/" + Path(p).stem, "seed": s,
                                         "processed": r["processed"], "mis_processed": r["mis_processed"],
                                         "mis_shipped": r["mis_shipped"]})
    summ = {}
    for name, rs in res.items():
        summ[name] = {"mean_processed": float(np.mean([r["processed"] for r in rs])),
                      "sum_processed": int(sum(r["processed"] for r in rs)),
                      "seed0_sum": int(sum(r["processed"] for r in rs if r["seed"] == 0)),
                      "mis_processed": int(sum(r["mis_processed"] for r in rs)),
                      "mis_shipped": int(sum(r["mis_shipped"] for r in rs)),
                      "per_seed_sum": {s: int(sum(r["processed"] for r in rs if r["seed"] == s)) for s in args.seeds},
                      "iteration": cands[name][1] if name in cands else None, "path": nets[name][1], "sha256": nets[name][2]}
    ok = [n for n in cands if summ[n]["mis_processed"] == 0 and summ[n]["mis_shipped"] == 0]
    pick = max(ok, key=lambda n: (summ[n]["mean_processed"], -summ[n]["iteration"])) if ok else None
    out = {"status": "EXPLORATORY (lite_sim validation, not Webots, not test)", "run": str(args.run),
           "rule": __doc__.split("Rule")[1].split("Writes")[0].strip(), "seeds": args.seeds, "scenarios": val,
           "candidates": list(cands), "extras": list(extras), "summary": summ, "pick": pick, "rows": res,
           "wall_s": round(time.time() - t0, 1)}
    Path(str(args.out) + ".json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    if pick:
        shutil.copy2(cands[pick][0], str(args.out) + "_frozen.npz")
    lines = [f"# {args.run.name} multi-seed validation", "", "**예비 실험(탐색적). lite_sim 검증 날짜, Webots·시험 아님.**", "",
             f"검증 시나리오 {len(val)}개 × env seed {args.seeds}, greedy.", "",
             "| 후보 | 반복 | seed0 합계 | 전체 합계 | 평균/에피소드 | 오처리 | 오출고 |", "|---|---:|---:|---:|---:|---:|---:|"]
    for n, v in sorted(summ.items(), key=lambda kv: -kv[1]["mean_processed"]):
        lines.append(f"| {n}{' **(선택)**' if n == pick else ''} | {v['iteration'] if v['iteration'] is not None else '-'} | "
                     f"{v['seed0_sum']} | {v['sum_processed']} | {v['mean_processed']:.2f} | {v['mis_processed']} | {v['mis_shipped']} |")
    Path(str(args.out) + ".md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
