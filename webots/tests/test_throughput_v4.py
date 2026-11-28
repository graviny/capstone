import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
from research_metrics import FlowMetrics


class ThroughputMetricTest(unittest.TestCase):
    def test_outbound_placement_counts_without_truck_departure(self):
        metrics = FlowMetrics()
        metrics.observe({'type': 'ORDER_RELEASED', 't': 0, 'lines': [{'qty': 2}]})
        metrics.observe({'type': 'TASK_COMPLETED', 'task_type': 'PICK', 't': 10,
                         'item_id': 'shoe-a', 'expected_item_id': 'shoe-a'})
        metrics.observe({'type': 'TASK_COMPLETED', 'task_type': 'PICK', 't': 20,
                         'item_id': 'shoe-b', 'expected_item_id': 'shoe-a'})
        result = metrics.summary(3600)
        self.assertEqual(result['units_processed'], 1)
        self.assertEqual(result['mis_processed'], 1)
        self.assertEqual(result['unit_processing_backlog_at_end'], 1)
        self.assertEqual(result['tagged_shipped'], 0)


if __name__ == '__main__':
    unittest.main()
