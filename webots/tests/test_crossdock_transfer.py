import sys
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'lib'),str(ROOT/'tests')]
import test_supply_controls as fixtures
from wms import MockWMS
from crossdock_transfer import check,apply


class CrossdockTransferTest(unittest.TestCase):
    def case(self):
        cfg=fixtures.small_cfg()
        cfg.update(dynamic_cross_dock=True,dynamic_cross_dock_transit=True)
        w,ev=MockWMS(cfg),fixtures.Feed()
        w.apply_event(ev('INBOUND_STAGED',t=1,slot='B1',lpn='IN1',item='C'))
        pa=w.tasks['PA-IN1']
        w.apply_decision(dict(action='EXECUTE',robot_id=1,task_id=pa['task_id']))
        w.apply_event(ev('ORDER_RELEASED',t=2,wave='W',lines=[
            dict(order='O',region='R1',sku='C',qty=2)]))
        pa['picked']=True
        w.robots[1].update(task=pa['task_id'],holding='C',phase='go_dst')
        d=dict(action='CROSSDOCK',robot_id=1,task_id=pa['task_id'],pick_task_id='PK-O-C',destination='LR1-0')
        return w,ev,pa,d

    def test_transfer_consumes_existing_pick_releases_rack_and_keeps_carton_identity(self):
        w,ev,pa,d=self.case()
        rack=pa['destination']
        self.assertIsNone(check(w,d,pa))
        msg=apply(w,d,pa)
        pick=w.tasks['PK-O-C']
        self.assertEqual(msg['task']['task_id'],'PK-O-C')
        self.assertEqual(pick['lpn'],'IN1')
        self.assertTrue(pick['picked'])
        self.assertEqual(pa['status'],'CANCELLED')
        self.assertIsNone(w.rec[rack]['reserved_by'])
        self.assertEqual(w.rec['LR1-0']['reserved_by'],'PK-O-C')
        self.assertEqual(w.orders['O']['units'],2)
        self.assertEqual(len([t for t in w.tasks.values() if t['task_type']=='PICK']),2)

    def test_full_lane_wrong_item_and_place_phase_are_rejected(self):
        for mutation in ('lane','item','phase'):
            w,ev,pa,d=self.case()
            if mutation=='lane':w.set_slot('LR1-0','A','TEST')
            elif mutation=='item':w.robots[1]['holding']='B'
            else:w.robots[1]['phase']='place'
            self.assertIsNotNone(check(w,d,pa))
            self.assertNotEqual(pa['status'],'CANCELLED')

    def test_duplicate_conversion_is_rejected(self):
        w,ev,pa,d=self.case()
        apply(w,d,pa)
        self.assertIsNotNone(check(w,d,pa))

    def test_wms_transfer_completion_preserves_new_buffer_carton(self):
        w,ev,pa,d=self.case()
        msg=w.apply_decision(d)
        self.assertIsNotNone(msg)
        w.apply_event(ev('INBOUND_STAGED',t=4,slot='B1',lpn='NEW',item='B'))
        w.apply_event(ev('TASK_COMPLETED',t=10,task_id='PK-O-C',task_type='PICK',robot_id=1,
                         item_id='C',expected_item_id='C',slot='LR1-0'))
        self.assertEqual(w.orders['O']['picked'],1)
        self.assertEqual(w.rec['B1']['lpn'],'NEW')
        self.assertEqual(w.counts['cross_dock_completed'],1)


if __name__=='__main__':unittest.main()
