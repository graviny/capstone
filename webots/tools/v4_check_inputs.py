"""Rulebook v4 checks on the generated inputs (docs/cem_v4_experiment_rulebook.md sections 1 and 3), and the
input manifest.

    python tools/v4_check_inputs.py [--parts train]     (from webots/; after make_day_split.py for both conditions)
Checks: split days disjoint; every condition has the split's day count per requested part; full load (all orders,
target_units 0, order_sample 1, max_line_qty 0, nothing capped); day_random stock and rotated regions; full-lane
departures only (cutoff_period_s 0, dispatch_cartons = lane size); level 0 has no initial errors and record_slip_p 0,
the error condition 0.065 mixed / 0.01; file date = scenario date. Records per file the order load and time
compression and the section 3.3 supply numbers. Writes logs/v4/manifest_inputs.json.
"""
import argparse
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPLIT = ROOT / "experiments" / "split_v4.json"
CONDITIONS = {"nominal": (ROOT / "logs" / "v4_nominal", 0.0, 0.0),
              "errors": (ROOT / "logs" / "v4_errors", 0.065, 0.01)}


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def problems_of(c, p, level, slip):
    o, bad = c["outbound"], []
    meta = c.get("initial_record_errors_meta") or {}
    k = len(c.get("initial_record_errors") or [])
    if o["date"] != p.name[:10]:
        bad.append(f"date {o['date']}")
    if (o["target_units"], o["order_sample"], o["max_line_qty"], o["units_capped"]) != (0, 1.0, 0, 0) \
            or o["order_selection"] != "all-orders-v1":
        bad.append(f"not the full load: target_units {o['target_units']} order_sample {o['order_sample']} "
                   f"max_line_qty {o['max_line_qty']} capped {o['units_capped']} {o['order_selection']}")
    if c.get("initial_stock_layout") != "day_random" or "region_map" not in o:
        bad.append(f"stock_layout {c.get('initial_stock_layout')}, region_map {'region_map' in o}")
    lane = len(next(iter(o["lanes"].values()))["slots"])
    if o["cutoff_period_s"] != 0 or o["dispatch_cartons"] != lane:
        bad.append(f"cutoff_period_s {o['cutoff_period_s']}, dispatch_cartons {o['dispatch_cartons']} lane {lane}")
    if float(meta.get("level", 0)) != level or float(c.get("record_slip_p", 0)) != slip:
        bad.append(f"level {meta.get('level')} slip {c.get('record_slip_p')}")
    if level == 0 and k:
        bad.append(f"{k} initial errors at level 0")
    if level and meta.get("mix") not in (None, "mixed"):
        bad.append(f"mix {meta.get('mix')}")
    return bad


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--parts", nargs="+", choices=("train", "validation", "test"),
                    default=["train", "validation", "test"], help="the parts generated so far (rulebook 3.2: train first)")
    ap.add_argument("--split", type=Path, default=SPLIT)
    ap.add_argument("--cond", nargs="+", choices=tuple(CONDITIONS), default=list(CONDITIONS))
    a = ap.parse_args()
    SPLIT_USED = a.split.resolve()
    split = json.loads(SPLIT_USED.read_text(encoding="utf-8"))
    parts = {k: set(split[k]) for k in ("train", "validation", "test")}
    bad = []
    if parts["train"] & parts["validation"] or parts["train"] & parts["test"] or parts["validation"] & parts["test"]:
        bad.append("split days overlap")
    files = {}
    for cond, (folder, level, slip) in CONDITIONS.items():
        if cond not in a.cond:
            continue
        for part in a.parts:
            got = sorted((folder / part).glob("*.json"))
            if {p.name[:10] for p in got} != parts[part] or len(got) != len(parts[part]):
                bad.append(f"{cond}/{part}: {len(got)} files for {len(parts[part])} days")
            for p in got:
                c = json.loads(p.read_text(encoding="utf-8"))
                bad += [f"{p.name} ({cond}): {b}" for b in problems_of(c, p, level, slip)]
                w, o = c["workload_audit"], c["outbound"]
                files[str(p.relative_to(ROOT)).replace("\\", "/")] = {
                    "sha256": sha(p), "initial_errors": len(c.get("initial_record_errors") or []),
                    "record_slip_p": c.get("record_slip_p"), "released_units": w["released_units"],
                    "orders": w["released_waves"], "time_scale": o["time_scale"],
                    "initial_stock_units": w["initial_stock_units"],
                    "inbound_cartons_within_horizon": w["inbound_cartons_within_horizon"],
                    "unservable_units_lower_bound": w["unservable_units_lower_bound"]}
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    manifest = {"created": time.strftime("%Y-%m-%d %H:%M:%S"), "git_commit": head, "parts": a.parts,
                "split": str(SPLIT_USED.relative_to(ROOT)), "split_sha256": sha(SPLIT_USED), "generator": split["generator"],
                "cond": a.cond, "commands": [f"python tools/make_day_split.py {SPLIT_USED.relative_to(ROOT).as_posix()} --parts "
                             f"{' '.join(a.parts)} --levels 0 --slip-p 0 --out logs/v4_nominal",
                             f"python tools/make_day_split.py {SPLIT_USED.relative_to(ROOT).as_posix()} --parts "
                             f"{' '.join(a.parts)} --levels 0.065 --mix mixed --slip-p 0.01 --out logs/v4_errors"],
                "problems": bad, "files": files}
    out = ROOT / "logs" / "v4" / "manifest_inputs.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    units = sorted(v["released_units"] for v in files.values())
    err = [v for k, v in files.items() if "v4_errors" in k]
    if units:
        print(f"{len(files)} files; released units min {units[0]} median {units[len(units) // 2]} max {units[-1]}; "
              f"unservable > 0: {sum(1 for v in files.values() if v['unservable_units_lower_bound'])}; "
              f"error condition initial errors total {sum(v['initial_errors'] for v in err)}")
    print("problems:", bad or "none")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
