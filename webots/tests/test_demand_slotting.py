import sys
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'lib'),str(ROOT/'tests')]
import test_supply_controls as fixtures
from demand_slotting import choose
from wms import MockWMS


class DemandSlottingTest(unittest.TestCase):
    def case(self):
        cfg,w,ev=fixtures.SupplyControlsTest().setup_case(False)
        w.release('PA-IN1')
        return w

    def test_demanded_c_item_can_be_placed_near_outbound(self):
        w=self.case()
        old=w.choose_putaway_slot('C')
        new=choose(w,'C',w.free_slots(),source='B1')
        self.assertNotEqual(new,old)
        self.assertLess(w.view.dist(w.view.pos(new),w.view.out_xy),w.view.dist(w.view.pos(old),w.view.out_xy))

    def test_reserved_and_occupied_slots_are_excluded(self):
        w=self.case()
        new=choose(w,'C',w.free_slots(),source='B1')
        self.assertIsNone(w.rec[new]['item'])
        self.assertIsNone(w.rec[new]['reserved_by'])

    def test_no_demand_uses_inbound_distance_not_unreleased_orders(self):
        w=self.case()
        free=w.free_slots()
        expected=min(free,key=lambda sid:w.view.dist(w.view.pos('B1'),w.view.pos(sid)))
        self.assertEqual(choose(w,'A',free,source='B1'),expected)

    def test_fresh_empty_slot_receives_no_risk_penalty(self):
        w=self.case()
        free=w.free_slots()
        target=free[0]
        # Equal physical costs isolate the observation term.
        for sid in free:w.slots[sid]['pos']=[4.,1.]
        w.set_slot(target,None,'TEST',observed=True)
        self.assertEqual(choose(w,'C',free,source='B1'),target)

    def test_new_released_demand_changes_only_pending_storage_reservations(self):
        for active in (False,True):
            cfg={**fixtures.small_cfg(),'demand_slotting':True}
            w,ev=MockWMS(cfg),fixtures.Feed()
            w.apply_event(ev('INBOUND_STAGED',t=1,slot='B1',lpn='IN1',item='C'))
            old=w.tasks['PA-IN1']['destination']
            if active:w.apply_decision(dict(action='EXECUTE',robot_id=1,task_id='PA-IN1'))
            w.apply_event(ev('ORDER_RELEASED',t=2,wave='W',lines=[dict(order='O',region='R1',sku='C',qty=2)]))
            new=w.tasks['PA-IN1']['destination']
            if active:
                self.assertEqual(old,new)
                self.assertEqual(w.rec[old]['reserved_by'],'PA-IN1')
            else:
                self.assertNotEqual(old,new)
                self.assertIsNone(w.rec[old]['reserved_by'])
                self.assertEqual(w.rec[new]['reserved_by'],'PA-IN1')


if __name__=='__main__':unittest.main()
