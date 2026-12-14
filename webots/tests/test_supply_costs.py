import sys
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'lib'),str(ROOT/'tests')]
import test_supply_controls as fixtures
from supply_costs import choose_source, confidence, conversion_decisions


class SupplyCostTest(unittest.TestCase):
    def case(self):
        cfg,w,ev=fixtures.SupplyControlsTest().setup_case(False)
        w.supply_speed=.8
        w.supply_handling=4.
        w.dynamic_cross_dock=True
        w.dynamic_cross_dock_transit=True
        return w,ev

    def test_buffer_can_compete_with_recorded_stock(self):
        w,ev=self.case()
        w.set_slot('r0s03','C','TEST')
        w.slots['r0s03']['pos']=[100.,100.]
        self.assertEqual(choose_source(w.view,w.tasks['PK-O-C']),'B1')

    def test_reserved_buffer_and_full_lane_cannot_be_used(self):
        w,ev=self.case()
        w.reserve('OTHER','B1')
        self.assertIsNone(choose_source(w.view,w.tasks['PK-O-C']))
        w.release('OTHER')
        for sid in w.lanes['R1']:w.set_slot(sid,'A','TEST')
        self.assertIsNone(choose_source(w.view,w.tasks['PK-O-C']))

    def test_confirmed_record_is_more_trusted_than_unobserved(self):
        w,ev=self.case()
        old=confidence(w.view,'r0s00')
        w.set_slot('r0s00','A','TEST',observed=True)
        self.assertGreater(confidence(w.view,'r0s00'),old)

    def test_transit_only_does_not_offer_unpicked_buffer_cartons(self):
        w,ev=self.case()
        w.dynamic_cross_dock_buffer=False
        self.assertIsNone(choose_source(w.view,w.tasks['PK-O-C']))
        self.assertFalse(w.view.putaway_deferred(w.tasks['PA-IN1']))

    def test_cost_terms_can_change_shelf_buffer_choice(self):
        w,ev=self.case()
        w.set_slot('r0s03','C','TEST')
        task=w.tasks['PK-O-C']
        self.assertEqual(choose_source(w.view,task),'B1')
        w.dynamic_risk_cost=False
        w.dynamic_putaway_credit=False
        self.assertEqual(choose_source(w.view,task),'r0s03')

    def test_wms_accepts_eligible_buffer_even_if_its_own_cost_now_prefers_shelf(self):
        # The WES chose B1 by cost; after other decisions the WMS cost may differ. Safety only.
        w,ev=self.case()
        w.set_slot('r0s03','C','TEST')
        w.dynamic_risk_cost=False
        w.dynamic_putaway_credit=False
        task=w.tasks['PK-O-C']
        self.assertEqual(choose_source(w.view,task),'r0s03')
        lane=w.view.lane_free_slot(task['region'])
        self.assertIsNone(w._check_execute(dict(action='EXECUTE',robot_id=1,task_id='PK-O-C',
                                                source='B1',destination=lane),task))
        w.reserve('OTHER','B1')
        self.assertEqual(w._check_execute(dict(action='EXECUTE',robot_id=1,task_id='PK-O-C',
                                               source='B1',destination=lane),task),'CROSS_DOCK_NOT_ELIGIBLE')

    def test_inflight_requires_confirmed_holding_and_travel_phase(self):
        from test_crossdock_transfer import CrossdockTransferTest
        w,ev,pa,d=CrossdockTransferTest().case()
        w.supply_speed=.8
        w.supply_handling=4.
        pa=w.tasks['PA-IN1']
        rb=w.robots[1]
        rb.update(task=pa['task_id'],holding='C',phase='go_dst')
        pa['picked']=True
        self.assertEqual(conversion_decisions(w.view)[0]['pick_task_id'],'PK-O-C')
        rb['phase']='place'
        self.assertEqual(conversion_decisions(w.view),[])
        rb.update(phase='go_dst',holding=None)
        self.assertEqual(conversion_decisions(w.view),[])


if __name__=='__main__':unittest.main()
