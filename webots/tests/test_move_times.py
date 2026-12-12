"""v5 move-time metric (lib/research_metrics.FlowMetrics.move_times)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from research_metrics import FlowMetrics  # noqa: E402


class MoveTimeTest(unittest.TestCase):
    def test_inbound_outbound_and_unfinished(self):
        m = FlowMetrics()
        for ev in [
            {"t": 10, "type": "INBOUND_ENTERED", "lpn": "IN0001"},
            {"t": 12, "type": "INBOUND_ENTERED", "lpn": "IN0002"},                     # never put away
            {"t": 20, "type": "ORDER_RELEASED", "lines": [{"order": "7", "sku": "A-9", "qty": 2},
                                                          {"order": "8", "sku": "B", "qty": 1}]},
            {"t": 70, "type": "TASK_COMPLETED", "task_type": "PUTAWAY", "task_id": "PA-IN0001"},
            {"t": 100, "type": "TASK_COMPLETED", "task_type": "PICK", "task_id": "PK-7-A-9",
             "item_id": "A-9", "expected_item_id": "A-9"},
            {"t": 130, "type": "TASK_COMPLETED", "task_type": "PICK", "task_id": "PK-8-B",
             "item_id": "X", "expected_item_id": "B"},                                   # wrong item: not done
            {"t": 4000, "type": "TASK_COMPLETED", "task_type": "PICK", "task_id": "PK-7-A-9",
             "item_id": "A-9", "expected_item_id": "A-9"},                               # after the horizon
        ]:
            m.observe(ev)
        r = m.move_times(3600)
        self.assertEqual(r["inbound_move_mean_s"], 60)
        self.assertEqual((r["inbound_moves_done"], r["inbound_moves_unfinished"]), (1, 1))
        self.assertEqual(r["outbound_move_mean_s"], 80)
        self.assertEqual((r["outbound_moves_done"], r["outbound_moves_unfinished"]), (1, 2))
        self.assertEqual(r["move_time_mean_s"], 70)

    def test_empty(self):
        r = FlowMetrics().move_times(3600)
        self.assertIsNone(r["move_time_mean_s"])


if __name__ == "__main__":
    unittest.main()
