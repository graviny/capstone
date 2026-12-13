"""Independent and combined recovery options, including reservation ownership races."""
import sys
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "lib"), str(ROOT / "tests")]
from test_wms import Feed, small_cfg, robots_report
from wms import MockWMS
from wes_runner import WES
from sched_standin import Scheduler
from pick_recovery import decisions


class RecoveryTest(unittest.TestCase):
    def make(self, **options):
        cfg = {**small_cfg(), **options}
        w, ev = MockWMS(cfg), Feed()
        w.apply_event(ev("ORDER_RELEASED", t=1, wave="W", lines=[
            {"order": "O", "region": "R1", "sku": "A", "qty": 1}]))
        w.apply_decision({"action": "EXECUTE", "robot_id": 1, "task_id": "PK-O-A",
                          "source": "r0s00", "destination": "LR1-0"})
        self.moving(w)
        return cfg, w, ev

    def moving(self, w, phase="go_src", holding=None):
        w.update_robots(w.t, robots_report(w, r1={"task": "PK-O-A", "phase": phase, "holding": holding}))

    def stage(self, w, ev, item="A"):
        w.apply_event(ev("TRUCK_ARRIVED", t=2, truck="T", asn=[{"lpn": "IN1", "item": item}]))
        w.apply_event(ev("INBOUND_STAGED", t=2, slot="B0", item=item, lpn="IN1"))

    def observe(self, w, ev, seen="EMPTY", observer=2):
        w.apply_event(ev("OBSERVATION_RESULT", t=3, robot_id=observer,
                         slot="r0s00", observed=seen, source="passive"))

    def test_cooperative_reroutes_before_arrival_and_releases_old_source(self):
        _, w, ev = self.make(cooperative_replan=True, passive_skip_reserved=True)
        w.set_slot("r0s02", "A", "TEST", lpn="ALT")
        self.observe(w, ev)
        out = decisions(w.view)
        self.assertEqual(out[0]["source"], "r0s02")
        self.assertIsNotNone(w.apply_decision(out[0]))
        self.assertIsNone(w.rec["r0s00"]["reserved_by"])
        self.assertEqual(w.rec["r0s02"]["reserved_by"], "PK-O-A")
        self.assertEqual(w.rec["LR1-0"]["reserved_by"], "PK-O-A")
        self.assertEqual(w.counts["cooperative_rerouted"], 1)

    def test_no_alternative_requeues_and_releases_lane(self):
        _, w, ev = self.make(cooperative_replan=True)
        self.observe(w, ev)
        out = decisions(w.view)
        self.assertEqual(out[0]["action"], "REASSIGN")
        w.apply_decision(out[0])
        self.assertEqual(w.tasks["PK-O-A"]["status"], "PENDING")
        self.assertIsNone(w.rec["LR1-0"]["reserved_by"])

    def test_disabled_option_preserves_skip(self):
        _, w, ev = self.make(passive_skip_reserved=True)
        self.observe(w, ev)
        self.assertEqual(w.rec["r0s00"]["item"], "A")
        self.assertEqual(decisions(w.view), [])

    def test_self_unreadable_same_item_do_not_replan(self):
        for seen, observer in [("EMPTY", 1), ("UNREADABLE", 2), ("A", 2)]:
            with self.subTest(seen=seen, observer=observer):
                _, w, ev = self.make(cooperative_replan=True, passive_skip_reserved=True)
                self.observe(w, ev, seen, observer)
                self.assertEqual(decisions(w.view), [])

    def test_picked_and_handling_and_trip_are_excluded(self):
        for phase, holding, trip in [("pick", None, None), ("go_dst", "A", None),
                                      ("go_src", None, ["PK-O-A"])]:
            _, w, ev = self.make(cooperative_replan=True, passive_skip_reserved=True)
            self.moving(w, phase, holding)
            if trip:
                w.robots[1]["trip"] = trip
            self.observe(w, ev)
            self.assertEqual(w.rec["r0s00"]["item"], "A")
            self.assertEqual(decisions(w.view), [])

    def test_decision_rejected_when_robot_phase_changes(self):
        _, w, ev = self.make(cooperative_replan=True)
        self.observe(w, ev)
        out = decisions(w.view)
        self.moving(w, "pick")
        self.assertIsNone(w.apply_decision(out[0]))
        self.assertEqual(w.rec["LR1-0"]["reserved_by"], "PK-O-A")

    def test_error_can_use_buffer_even_with_other_recorded_rack_stock(self):
        cfg, w, ev = self.make(recovery_cross_dock=True)
        w.set_slot("r0s02", "A", "TEST")
        self.stage(w, ev)
        reserved = w.tasks["PA-IN1"]["destination"]
        error = ev("SHORT_PICK", t=4, task_id="PK-O-A", robot_id=1,
                   slot="r0s00", item_id="A", observed="EMPTY")
        w.apply_event(error)
        out = Scheduler(cfg).on_event(error, w.view)
        self.assertEqual(out[0]["action"], "REROUTE")
        self.assertEqual(out[0]["source"], "B0")
        self.assertIsNotNone(w.apply_decision(out[0]))
        self.assertEqual(w.tasks["PA-IN1"]["status"], "CANCELLED")
        self.assertIsNone(w.rec[reserved]["reserved_by"])
        self.assertEqual(w.rec["B0"]["reserved_by"], "PK-O-A")

    def test_cooperative_and_error_crossdock_together(self):
        _, w, ev = self.make(cooperative_replan=True, recovery_cross_dock=True)
        self.stage(w, ev)
        self.observe(w, ev)
        out = decisions(w.view)
        self.assertEqual(out[0]["source"], "B0")
        w.apply_decision(out[0])
        self.assertEqual(w.tasks["PA-IN1"]["status"], "CANCELLED")

    def test_error_option_off_keeps_rack_recovery(self):
        cfg, w, ev = self.make()
        w.set_slot("r0s02", "A", "TEST")
        self.stage(w, ev)
        error = ev("ITEM_MISMATCH", t=4, task_id="PK-O-A", robot_id=1,
                   slot="r0s00", item_id="A", observed="B")
        w.apply_event(error)
        out = Scheduler(cfg).on_event(error, w.view)
        self.assertEqual(out[0]["source"], "r0s02")
        self.assertEqual(w.tasks["PA-IN1"]["status"], "PENDING")

    def test_delayed_stale_stock_prefers_buffer_but_fresh_stock_does_not(self):
        for fresh in (False, True):
            _, w, ev = self.make(recovery_cross_dock=True)
            w.set_status(w.tasks["PK-O-A"], "PENDING", "TEST")
            self.stage(w, ev)
            w.t = 400
            if fresh:
                w.set_slot("r0s00", "A", "TEST", observed=True)
            self.assertEqual(w.view.pick_source(w.tasks["PK-O-A"]), "r0s00" if fresh else "B0")

    def test_runner_refreshes_reports_before_replanning(self):
        cfg, w, ev = self.make(cooperative_replan=True)
        with tempfile.TemporaryDirectory() as tmp:
            wes = WES(cfg, scheduler=Scheduler(cfg), log_dir=tmp)
            wes.wms.close()
            wes.wms = w
            self.observe(w, ev)
            out = wes.decide(4, robots_report(w, r1={"task": "PK-O-A", "phase": "pick"}))
            self.assertFalse(any(d.get("recovery") == "cooperative" for d in out))

    def test_lite_robot_changes_route_from_current_position(self):
        from lite_sim import LiteSim
        cfg = json.loads((ROOT / 'scenario.json').read_text())
        cfg['cooperative_replan'] = True
        cfg['passive_skip_reserved'] = True
        cfg['outbound']['waves'] = []
        cfg['inbound']['trucks'] = []
        with tempfile.TemporaryDirectory() as tmp:
            wes = WES(cfg, scheduler=Scheduler(cfg), log_dir=tmp)
            sim = LiteSim(cfg, wes)
            sim.next_stats = float('inf')
            w = wes.wms
            item = cfg['skus'][0]['sku']
            racks = [sid for sid, slot in w.slots.items() if slot['kind'] == 'rack']
            src, alt = racks[0], racks[-1]
            for sid in racks:
                if w.rec[sid]['item'] == item:
                    w.set_slot(sid, None, 'TEST')
            w.set_slot(src, item, 'TEST')
            w.set_slot(alt, item, 'TEST')
            ev = Feed()
            region = next(iter(w.lanes))
            w.apply_event(ev('ORDER_RELEASED', t=0, wave='TEST', lines=[
                {'order': 'O', 'sku': item, 'region': region, 'qty': 1}]))
            tid = next(iter(w.tasks))
            rid = next(r['id'] for r in cfg['robots'] if r['role'] == 'transport')
            sent = w.apply_decision({'action': 'EXECUTE', 'robot_id': rid,
                                     'task_id': tid, 'source': src, 'destination': w.lanes[region][0]})
            sim.apply_decisions([sent], 0)
            reports = [{'id': r['id'], 'pos': list(sim.where(r, 0)), 'role': r['role'],
                        'task': tid if r['id'] == rid else None, 'holding': None,
                        'phase': 'go_src' if r['id'] == rid else None} for r in sim.robots.values()]
            w.update_robots(0, reports)
            observer = next(r for r in sim.robots if r != rid)
            w.apply_event(ev('OBSERVATION_RESULT', t=0, robot_id=observer,
                             slot=src, observed='EMPTY', source='passive'))
            sim.step()
            self.assertEqual(sim.robots[rid]['task']['source'], alt)
            self.assertEqual(sim.task_src[tid], alt)
            self.assertEqual(sim.robots[rid]['leg']['to'], tuple(sim.slots[alt]['approach']))
            self.assertGreater(sim.robots[rid]['dist'], 0)
            self.assertEqual(w.counts['cooperative_rerouted'], 1)
            w.close()


if __name__ == "__main__":
    unittest.main()
