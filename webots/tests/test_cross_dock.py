"""Direct buffer-to-lane PICK invariants, without Webots."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "lib"), str(ROOT / "tests")]

from test_wms import Feed, small_cfg  # noqa: E402
from wms import MockWMS  # noqa: E402
from sched_standin import Scheduler  # noqa: E402
import sched_learned  # noqa: E402
import sched_hungarian  # noqa: E402


class CrossDockTest(unittest.TestCase):
    def setup_wms(self, enabled=True):
        cfg = small_cfg()
        if enabled is not None:
            cfg["cross_dock"] = enabled
        w, ev = MockWMS(cfg), Feed()
        w.apply_event(ev("ORDER_RELEASED", t=1, wave="W1",
                         lines=[{"order": "O1", "sku": "C", "qty": 1, "region": "R1"}]))
        w.apply_event(ev("TRUCK_ARRIVED", t=2, truck="T1", asn=[{"lpn": "IN1", "item": "C"}]))
        w.apply_event(ev("INBOUND_STAGED", t=2, slot="B0", lpn="IN1", item="C"))
        return w, ev

    def execute_pick(self, w):
        src = w.view.pick_source(w.tasks["PK-O1-C"])
        return w.apply_decision({"robot_id": 1, "task_id": "PK-O1-C", "action": "EXECUTE",
                                 "source": src, "destination": "LR1-0"})

    def test_off_matches_missing_key(self):
        a, _ = self.setup_wms(False)
        b, _ = self.setup_wms(None)
        self.assertEqual(a.final_snapshot(), b.final_snapshot())
        self.assertEqual(a.stats(), b.stats())
        self.assertIsNone(a.view.pick_source(a.tasks["PK-O1-C"]))
        self.assertEqual(Scheduler({**small_cfg(), "cross_dock": False}).plan(a.view),
                         Scheduler(small_cfg()).plan(b.view))

    def test_conversion_releases_rack_and_counts_once(self):
        w, ev = self.setup_wms()
        rack = w.tasks["PA-IN1"]["destination"]
        self.assertEqual(w.view.pick_source(w.tasks["PK-O1-C"]), "B0")
        sent = self.execute_pick(w)
        self.assertEqual(sent["task"]["source"], "B0")
        self.assertEqual(w.tasks["PA-IN1"]["status"], "CANCELLED")
        self.assertIsNone(w.rec[rack]["reserved_by"])
        self.assertEqual(w.rec["B0"]["reserved_by"], "PK-O1-C")
        w.apply_event(ev("TASK_COMPLETED", t=10, task_id="PK-O1-C", task_type="PICK",
                         item_id="C", expected_item_id="C", slot="LR1-0"))
        self.assertEqual(w.counts["cross_dock_completed"], 1)
        self.assertEqual(w.orders["O1"]["picked"], 1)
        self.assertEqual(w.asn["IN1"]["status"], "DIRECT_PICKED")

    def test_full_lane_keeps_putaway(self):
        w, _ = self.setup_wms()
        for sid in w.lanes["R1"]:
            w.set_slot(sid, "A", "TEST")
        self.assertIsNone(w.view.pick_source(w.tasks["PK-O1-C"]))
        self.assertEqual(w.tasks["PA-IN1"]["status"], "PENDING")
        self.assertIsNotNone(w.apply_decision({"robot_id": 2, "task_id": "PA-IN1", "action": "EXECUTE"}))

    def test_only_one_pick_can_take_carton(self):
        w, ev = self.setup_wms()
        w.apply_event(ev("ORDER_RELEASED", t=3, wave="W2",
                         lines=[{"order": "O2", "sku": "C", "qty": 1, "region": "R1"}]))
        self.assertIsNone(w.view.pick_source(w.tasks["PK-O2-C"]))
        self.execute_pick(w)
        self.assertIsNone(w.view.pick_source(w.tasks["PK-O2-C"]))
        self.assertEqual(w.tasks["PA-IN1"]["status"], "CANCELLED")

    def test_earliest_deadline_wins(self):
        w, ev = self.setup_wms()
        w.apply_event(ev("ORDER_RELEASED", t=3, wave="W2",
                         lines=[{"order": "O2", "sku": "C", "qty": 1, "region": "R1"}]))
        w.tasks["PK-O1-C"]["deadline"] = 1000
        w.tasks["PK-O2-C"]["deadline"] = 500
        self.assertIsNone(w.view.pick_source(w.tasks["PK-O1-C"]))
        self.assertEqual(w.view.pick_source(w.tasks["PK-O2-C"]), "B0")

    def test_assigned_putaway_stays_assigned(self):
        cfg = small_cfg()
        cfg["cross_dock"] = True
        w, ev = MockWMS(cfg), Feed()
        w.apply_event(ev("TRUCK_ARRIVED", t=1, truck="T1", asn=[{"lpn": "IN1", "item": "C"}]))
        w.apply_event(ev("INBOUND_STAGED", t=1, slot="B0", lpn="IN1", item="C"))
        w.apply_decision({"robot_id": 2, "task_id": "PA-IN1", "action": "EXECUTE"})
        w.apply_event(ev("ORDER_RELEASED", t=2, wave="W1",
                         lines=[{"order": "O1", "sku": "C", "qty": 1, "region": "R1"}]))
        self.assertIsNone(w.view.pick_source(w.tasks["PK-O1-C"]))
        self.assertEqual(w.tasks["PA-IN1"]["status"], "ASSIGNED")

    def test_same_plan_does_not_assign_pick_and_putaway_for_one_carton(self):
        w, _ = self.setup_wms()
        cfg = small_cfg()
        cfg.update(nav={"speed_mps": 0.8, "act_s": 1.0}, perception={"look_s": 1.0})
        schedulers = (Scheduler(cfg), sched_learned.Scheduler(cfg), sched_hungarian.Scheduler(cfg))
        for scheduler in schedulers:
            plan = scheduler.plan(w.view)
            self.assertEqual([d["task_id"] for d in plan], ["PK-O1-C"])

    def test_new_carton_in_same_buffer_survives_old_pick(self):
        w, ev = self.setup_wms()
        self.execute_pick(w)
        w.apply_event(ev("TRUCK_ARRIVED", t=4, truck="T2", asn=[{"lpn": "IN2", "item": "B"}]))
        w.apply_event(ev("INBOUND_STAGED", t=4, slot="B0", lpn="IN2", item="B"))
        w.apply_event(ev("TASK_COMPLETED", t=10, task_id="PK-O1-C", task_type="PICK",
                         item_id="C", expected_item_id="C", slot="LR1-0"))
        self.assertEqual(w.rec["B0"]["item"], "B")
        self.assertEqual(w.rec["B0"]["lpn"], "IN2")
        self.assertEqual(w.tasks["PA-IN2"]["status"], "PENDING")

    def test_label_mismatch_restores_inbound_work(self):
        w, ev = self.setup_wms()
        self.execute_pick(w)
        w.apply_event(ev("ITEM_MISMATCH", t=5, task_id="PK-O1-C", slot="B0",
                         item_id="C", observed="B"))
        self.assertEqual(w.tasks["PK-O1-C"]["status"], "ON_HOLD")
        self.assertEqual(w.rec["B0"]["item"], "B")
        self.assertTrue(any(t["task_type"] == "PUTAWAY" and t["source"] == "B0"
                            and t["status"] == "PENDING" for t in w.tasks.values()))
        self.assertEqual(w.counts.get("cross_dock_completed", 0), 0)


if __name__ == "__main__":
    unittest.main()
