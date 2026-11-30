"""Train the per-robot-count weights of an assignment study (design "training" block) with tools/train_assign.py.

    python tools/assign_train.py [--design experiments/assign_study.json] [--robots 6] [--workers N]

A run whose output file already has all its iterations is skipped, so a stopped job resumes at the next run
(a run stopped half way starts again). Each run writes to <out>.tmp and is renamed when it finishes. Logs go
to results/train_<name>.log; a summary of all runs (weights, cost per iteration, time) to
results/training.json, which the study's result file includes.
"""
import argparse
import glob
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def iters_of(args):
    return int(args[args.index("--iters") + 1]) if "--iters" in args else 15


def complete(path, iters):
    try:
        return len(json.loads(path.read_text(encoding="utf-8")).get("history", [])) >= iters
    except (OSError, ValueError):
        return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--design", type=Path, default=ROOT / "experiments/assign_study.json")
    ap.add_argument("--robots", type=int, nargs="*", help="only the runs with these robot counts")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    a = ap.parse_args()
    design = json.loads(a.design.read_text(encoding="utf-8"))
    tr = design["training"]
    train = sorted(glob.glob(str(ROOT / tr["scenarios"])))
    if not train or any("/test/" in p.replace("\\", "/") for p in train):
        raise SystemExit(f"no training scenarios, or test files among them: {tr['scenarios']}")
    iters = iters_of(tr["args"])
    summary_path = ROOT / "results" / "training.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.exists() else {}
    for run in tr["runs"]:
        if a.robots and run["robots"] not in a.robots:
            continue
        out = ROOT / run["out"]
        name = out.stem
        if complete(out, iters):
            print(f"{name}: done already", flush=True)
        else:
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = out.with_suffix(".json.tmp")
            cmd = [sys.executable, tr["script"], "--train", tr["scenarios"], "--robots", str(run["robots"]),
                   "--assign", run["assign"], *tr["args"], "--workers", str(a.workers), "--out", str(tmp)]
            print(f"{name}: training ({' '.join(cmd[1:])})", flush=True)
            t0 = time.time()
            (ROOT / "results").mkdir(exist_ok=True)
            with (ROOT / "results" / f"train_{name}.log").open("a", encoding="utf-8") as log:
                proc = subprocess.run(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
            if proc.returncode != 0 or not complete(tmp, iters):
                print(f"{name}: FAILED (exit {proc.returncode}), see results/train_{name}.log", flush=True)
                summary[name] = {"status": "failed", "exit_code": proc.returncode}
                summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
                continue
            tmp.replace(out)
            summary.setdefault(name, {})["wall_s"] = round(time.time() - t0, 1)
            print(f"{name}: finished in {(time.time() - t0) / 3600:.1f} h", flush=True)
        m = json.loads(out.read_text(encoding="utf-8"))
        summary[name] = {**summary.get(name, {}), "status": "ok", "out": run["out"], "robots": run["robots"],
                         "assign": run["assign"], "weights": m["weights"], "history": m.get("history"),
                         "train_files": len(m.get("train", []))}
        summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
