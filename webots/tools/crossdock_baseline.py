"""Check the disabled feature against the frozen six-run pre-change baseline."""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "lib"), str(ROOT / "tools")]

from bound_study import make_sched  # noqa: E402
from lite_sim import LiteSim  # noqa: E402
from nav import GridMap  # noqa: E402
from wes_runner import WES  # noqa: E402


def main():
    baseline = json.loads((ROOT / "experiments/crossdock_baseline.json").read_text())["rows"]
    base = json.loads((ROOT / "scenario.json").read_text())
    grid, fields = GridMap(base), {}
    for expected in baseline:
        cfg = {**base, "seed": expected["seed"], "cross_dock": False}
        with tempfile.TemporaryDirectory() as tmp:
            sim = LiteSim(cfg, WES(cfg, scheduler=make_sched(expected["policy"], cfg), log_dir=tmp),
                          grid=grid, fields=fields, passive="report")
            summary = sim.run(expected["duration_s"])
            stats = sim.wes.wms.stats()
        actual = {"seed": expected["seed"], "policy": expected["policy"],
                  "duration_s": expected["duration_s"],
                  "processed": summary["research_metrics"]["units_processed"],
                  "wrong_slots": summary["record_mismatch_at_end"],
                  "tasks_done": {k: v for k, v in stats["tasks"].items() if k.endswith("_COMPLETED")},
                  "wms_counts": stats["counts"]}
        if actual != expected:
            raise AssertionError((expected["seed"], expected["policy"], actual, expected))
    print(f"{len(baseline)}/{len(baseline)} disabled runs match the pre-change baseline")


if __name__ == "__main__":
    main()
