"""Check and record the frozen 33-day scenario split before policy evaluation."""
import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPLIT = ROOT / "experiments/split_marapr33_rl.json"
OUT = ROOT / "experiments/marapr33_input_manifest.json"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    split = json.loads(SPLIT.read_text())
    parts = ("train", "validation", "test")
    days = [d for p in parts for d in split[p]]
    assert len(days) == len(set(days)) == 33
    assert days == sorted(days)
    rows = []
    for part in parts:
        assert len(split[part]) == {"train": 27, "validation": 3, "test": 3}[part]
        for day in split[part]:
            base = None
            for condition, level, slip in (("nominal", 0, 0), ("errors", 0.065, 0.01)):
                path = ROOT / f"logs/marapr33_{condition}/{part}/{day}_s{42 if part == 'train' else 43 if part == 'validation' else 54}_l{level:g}.json"
                assert path.is_file(), path
                cfg = json.loads(path.read_text())
                assert cfg["outbound"]["date"] == day
                assert cfg["record_slip_p"] == slip
                assert cfg["initial_record_errors_meta"]["level"] == level
                assert len(cfg["initial_record_errors"]) == cfg["initial_record_errors_meta"]["k"]
                assert cfg["episode"]["duration_s"] == 3600
                assert len(cfg["robots"]) == 8
                source = json.loads((ROOT / f"data/orders_{day}.json").read_text())
                assert cfg["workload_audit"]["released_units"] == source["units_kept"]
                shared = {k: v for k, v in cfg.items() if k not in ("initial_record_errors", "initial_record_errors_meta", "record_slip_p")}
                if base is None:
                    base = shared
                else:
                    assert shared == base, (part, day, "scenario drift")
                audit = cfg["workload_audit"]
                rows.append({"part": part, "date": day, "condition": condition,
                             "path": str(path.relative_to(ROOT)), "sha256": sha(path),
                             "released_units": audit["released_units"],
                             "initial_stock_units": audit["initial_stock_units"],
                             "inbound_cartons_within_horizon": audit["inbound_cartons_within_horizon"],
                             "unservable_units_lower_bound": audit["unservable_units_lower_bound"],
                             "initial_record_errors": len(cfg["initial_record_errors"])})
    payload = {"git_base": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
               "split_path": str(SPLIT.relative_to(ROOT)), "split_sha256": sha(SPLIT),
               "protocol": "v4 full orders; v3 date/paired/Webots principles",
               "conditions": {"nominal": {"initial_error_level": 0, "record_slip_p": 0},
                              "errors": {"initial_error_level": 0.065, "mix": "mixed", "record_slip_p": 0.01}},
               "webots_version": "R2025a", "scenario_count": len(rows), "scenarios": rows}
    OUT.write_text(json.dumps(payload, indent=2) + "\n")
    print(f"checked {len(rows)} scenarios: 27/3/3 days x 2 conditions; wrote {OUT}")


if __name__ == "__main__":
    main()
