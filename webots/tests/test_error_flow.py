"""LiteSim look_skip and onsite_scan (docs/supply_optimization_worklog.md, stage 4). No Webots needed."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT / "tools"))

from add_record_errors import add_record_errors  # noqa: E402
from lite_sim import LiteSim  # noqa: E402
from nav import GridMap  # noqa: E402
from wes_runner import WES  # noqa: E402
import sched_verify  # noqa: E402

CFG = json.loads((ROOT / "scenario.json").read_text(encoding="utf-8"))
GRID, FIELDS = GridMap(CFG), {}


def run(cfg, duration=900, **sim):
    tmp = tempfile.mkdtemp()
    try:
        with mock.patch.dict(os.environ, {"VERIFY_POLICY": "event"}):
            wes = WES(cfg, scheduler=sched_verify.Scheduler(cfg), log_dir=tmp)
        return LiteSim(cfg, wes, grid=GRID, fields=FIELDS, **sim).run(duration)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class ErrorFlowTest(unittest.TestCase):
    def test_options_off_change_nothing(self):
        a, b = run(CFG), run(CFG, look_skip=None, onsite_scan=0)
        for k in ("units_shipped", "events", "order_lead_all_s"):
            self.assertEqual(a[k], b[k])
        self.assertEqual(b["look_stats"]["skipped"], 0)

    def test_look_skip_needs_passive_and_known_mode(self):
        with self.assertRaises(ValueError):
            run(CFG, duration=1, look_skip="confirmed")
        with self.assertRaises(ValueError):
            run(CFG, duration=1, passive="report", look_skip="always")

    def test_look_skip_keeps_checks_and_skips_some_looks(self):
        cfg = add_record_errors(CFG, 0.1, "mixed", 7)
        s = run(cfg, passive="report", look_skip="confirmed_lane")
        self.assertGreater(s["look_stats"]["skipped"], 0)
        self.assertLessEqual(s["look_stats"]["skipped"], s["look_stats"]["looks"])
        self.assertEqual(s["mis_shipped"], 0)

    def test_onsite_scan_reports_neighbours_instead_of_verify_trips(self):
        cfg = add_record_errors(CFG, 0.2, "mixed", 7)
        base, scan = run(cfg, duration=1800), run(cfg, duration=1800, onsite_scan=3)
        if not base["events"].get("SHORT_PICK") and not base["events"].get("ITEM_MISMATCH"):
            self.skipTest("no source exception in this short run")
        self.assertGreater(scan["onsite_stats"]["scans"], 0)
        self.assertGreater(scan["onsite_stats"]["observed"], 0)
        self.assertEqual(scan["mis_shipped"], 0)


if __name__ == "__main__":
    unittest.main()
