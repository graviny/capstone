import sys
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'lib'),str(ROOT/'tests')]
from test_wms import small_cfg,Feed
from wms import MockWMS
from demand_inbound import yard_index


class DemandYardTest(unittest.TestCase):
    def case(self):
        w,ev=MockWMS(small_cfg()),Feed()
        w.apply_event(ev('ORDER_RELEASED',t=1,wave='W',lines=[dict(order='O',region='R1',sku='C',qty=2)]))
        return w,ev

    def test_prefers_arrived_truck_covering_shortage(self):
        w,ev=self.case()
        self.assertEqual(yard_index(w.view,[['A','A'],['A','C'],['C','C']]),2)

    def test_coverage_is_capped_by_shortage_and_ties_keep_fifo(self):
        w,ev=self.case()
        # Both cover the 2-unit shortage; the extra C in the second is not worth more.
        self.assertEqual(yard_index(w.view,[['C','C'],['C','C','C']]),0)

    def test_no_demand_or_announced_supply_falls_back_to_fifo(self):
        w,ev=self.case()
        w.apply_event(ev('TRUCK_ARRIVED',t=2,truck='T0',asn=[dict(lpn='X1',item='C'),dict(lpn='X2',item='C')]))
        self.assertEqual(yard_index(w.view,[['A'],['C']]),0)
        w2,_=MockWMS(small_cfg()),None
        self.assertEqual(yard_index(w2.view,[['A'],['C']]),0)


if __name__=='__main__':unittest.main()
