import sys
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'lib'),str(ROOT/'tests')]
from test_wms import small_cfg,Feed
from wms import MockWMS
from demand_inbound import next_index


class DemandInboundTest(unittest.TestCase):
    def case(self):
        w,ev=MockWMS(small_cfg()),Feed()
        w.apply_event(ev('ORDER_RELEASED',t=1,wave='W',lines=[dict(order='O',region='R1',sku='C',qty=1)]))
        w.apply_event(ev('TRUCK_ARRIVED',t=2,truck='T',asn=[
            dict(lpn='I1',item='A'),dict(lpn='I2',item='C'),dict(lpn='I3',item='C')]))
        return w,ev

    def test_selects_shortage_from_arrived_asn(self):
        w,ev=self.case()
        self.assertEqual(next_index(w.view,['I1','I2','I3']),1)

    def test_already_unloaded_and_buffer_stock_prevent_redundant_selection(self):
        w,ev=self.case()
        w.apply_event(ev('INBOUND_UNLOADED',t=3,lpn='I2',reordered=True))
        self.assertEqual(w.asn['I2']['status'],'BELT')
        self.assertEqual(next_index(w.view,['I1','I3']),0)
        w.apply_event(ev('INBOUND_STAGED',t=4,slot='B0',lpn='I2',item='C'))
        self.assertEqual(next_index(w.view,['I1','I3']),0)

    def test_unknown_manifest_and_no_released_demand_fall_back_to_fifo(self):
        w,ev=self.case()
        self.assertEqual(next_index(w.view,['NOT_DECLARED']),0)
        for task in list(w.view.pending_tasks()):w.set_status(task,'CANCELLED','TEST')
        self.assertEqual(next_index(w.view,['I1','I2','I3']),0)

    def test_reordering_preserves_manifest_quantity_and_identity(self):
        w,ev=self.case()
        queue=['I1','I2','I3']
        removed=[]
        while queue:
            i=next_index(w.view,queue)
            lpn=queue.pop(i)
            removed.append(lpn)
            w.apply_event(ev('INBOUND_UNLOADED',t=3,lpn=lpn,reordered=i!=0))
        self.assertEqual(sorted(removed),['I1','I2','I3'])
        self.assertEqual(w.counts['demand_inbound_unloaded'],3)

    def test_lane_ready_variant_prefers_goods_with_an_available_outbound_region(self):
        cfg=small_cfg()
        cfg['outbound']['lanes']={'R1':{'slots':['LR1-0']},'R2':{'slots':['LR1-1']}}
        w,ev=MockWMS(cfg),Feed()
        w.set_slot('LR1-0','A','TEST')
        w.apply_event(ev('ORDER_RELEASED',t=1,wave='W',lines=[
            dict(order='O1',region='R1',sku='C',qty=10),dict(order='O2',region='R2',sku='B',qty=2)]))
        w.apply_event(ev('TRUCK_ARRIVED',t=2,truck='T',asn=[dict(lpn='C',item='C'),dict(lpn='B',item='B')]))
        self.assertEqual(next_index(w.view,['C','B']),0)
        w.demand_inbound_ready=True
        self.assertEqual(next_index(w.view,['C','B']),1)


if __name__=='__main__':unittest.main()
