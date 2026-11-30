"""Generate the scenario sets of the bound study (train and validation days only; test days never).

    python tools/bound_inputs.py [--design experiments/bound_study.json] [--force]

For each scenario set in the design it calls tools/make_day_split.py with the set's error level, mix and
record slip rate. A set with "generator" overrides gets its own copy of the split file with those
generator values (e.g. twice the inbound cartons), so the days and seeds stay the same and episodes pair.
A set that already has all its files is skipped (--force regenerates). The generator rewrites tracked
files (scenario.json, worlds/warehouse.wbt, textures/gen); they are restored with git at the end.
The errors and nominal sets are checked against experiments/marapr33_input_manifest.json (same files as
the March-April runs). The check goes to results/inputs_check.json and into the result bundle.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "experiments/marapr33_input_manifest.json"
TRACKED = ["scenario.json", "worlds/warehouse.wbt", "textures/gen", "data"]


def sha(path):
    """Line endings normalised, so a Windows checkout compares equal to the Linux-made manifest."""
    return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def expected(design, split, sset):
    return [ROOT / sset["folder"] / part / f"{day}_s{design['scenario_seeds'][part]}_l{sset['level']:g}.json"
            for part in design["parts"] for day in split[part]]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--design", type=Path, default=ROOT / "experiments/bound_study.json")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--sets", nargs="*", help="only these scenario sets")
    a = ap.parse_args()
    design = json.loads(a.design.read_text(encoding="utf-8"))
    split_path = ROOT / design["split"]
    split = json.loads(split_path.read_text(encoding="utf-8"))
    if "test" in design["parts"]:
        raise SystemExit("the bound study must not generate test scenarios")
    env = {**os.environ, "PYTHONHASHSEED": "0"}
    report = {"sets": {}, "manifest_check": {}}
    try:
        for name, sset in design["scenario_sets"].items():
            if a.sets and name not in a.sets:
                continue
            files = expected(design, split, sset)
            if not a.force and all(p.is_file() for p in files):
                print(f"{name}: {len(files)} files already there, skipped", flush=True)
                report["sets"][name] = {"files": len(files), "generated": False}
                continue
            sp = split_path
            if sset.get("generator"):
                sp = ROOT / "logs" / "bound_splits" / f"{name}.json"
                sp.parent.mkdir(parents=True, exist_ok=True)
                sp.write_text(json.dumps({**split, "name": f"{split['name']}_{name}",
                                          "generator": {**split["generator"], **sset["generator"]}}, indent=2),
                              encoding="utf-8")
            cmd = [sys.executable, "tools/make_day_split.py", str(sp.relative_to(ROOT)), "--parts", *design["parts"],
                   "--train-seeds", str(design["scenario_seeds"]["train"]),
                   "--validation-seeds", str(design["scenario_seeds"]["validation"]),
                   "--levels", f"{sset['level']:g}", "--mix", sset["mix"], "--slip-p", f"{sset['slip_p']:g}",
                   "--out", sset["folder"]]
            print(f"{name}: generating ({' '.join(cmd[1:])})", flush=True)
            subprocess.run(cmd, cwd=ROOT, check=True, env=env)
            missing = [str(p.relative_to(ROOT)) for p in files if not p.is_file()]
            report["sets"][name] = {"files": len(files) - len(missing), "generated": True, "missing": missing}
    finally:
        subprocess.run(["git", "restore", "--", *TRACKED], cwd=ROOT, check=False)
    if MANIFEST.exists():
        rows = json.loads(MANIFEST.read_text(encoding="utf-8"))["scenarios"]
        same = diff = absent = 0
        diffs = []
        for r in rows:
            if r["part"] not in design["parts"]:
                continue
            p = ROOT / r["path"]
            if not p.is_file():
                absent += 1
            elif sha(p) == r["sha256"]:
                same += 1
            else:
                diff += 1
                diffs.append(r["path"])
        report["manifest_check"] = {"same": same, "different": diff, "absent": absent, "different_paths": diffs[:20]}
        print(f"check against {MANIFEST.name}: {same} identical, {diff} different, {absent} absent", flush=True)
    dirty = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout.splitlines()
    report["git_dirty_after"] = dirty
    out = ROOT / "results" / "inputs_check.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
