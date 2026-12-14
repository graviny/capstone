import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'lib'), str(ROOT/'tests')]
from test_wms import small_cfg, Feed
from wms import MockWMS
from supply_policies import shortage, urgent_putaways
import sched_supply
import sched_hungarian


class SupplyControlsTest(unittest.TestCase):
    def setup_case(self, enabled=True):
        cfg = small_cfg()
        cfg.update(demand_putaway=enabled, nav={'speed_mps':.8, 'act_s':1}, perception={'look_s':1})
        w, ev = MockWMS(cfg), Feed()
        for i, item in enumerate(('B','C')):
            w.apply_event(ev('INBOUND_STAGED',t=1,slot=f'B{i}',lpn=f'IN{i}',item=item))
        w.apply_event(ev('ORDER_RELEASED',t=2,wave='W',lines=[
            {'order':'O','region':'R1','sku':'C','qty':2}]))
        return cfg,w,ev

    def test_shortage_subtracts_recorded_stock_and_inflight_putaways(self):
        cfg,w,ev=self.setup_case()
        self.assertEqual(shortage(w.view)['C'],2)
        w.set_slot('r0s03','C','TEST')
        self.assertEqual(shortage(w.view)['C'],1)
        w.apply_decision(dict(action='EXECUTE',robot_id=1,task_id='PA-IN1'))
        self.assertEqual(shortage(w.view)['C'],0)

    def test_demand_putaway_selected_before_unrelated_nearer_inbound(self):
        cfg,w,ev=self.setup_case()
        w.robots[2]['assigned']='BUSY'
        plan=sched_supply.Scheduler(cfg).plan(w.view)
        self.assertEqual([d['task_id'] for d in plan],['PA-IN1'])
        w.apply_decision(plan[0])
        self.assertEqual(w.counts['demand_putaway_assigned'],1)

    def test_disabled_scheduler_is_same_as_hungarian(self):
        cfg,w,ev=self.setup_case(False)
        self.assertEqual(sched_supply.Scheduler(cfg).plan(w.view),sched_hungarian.Scheduler(cfg).plan(w.view))

    def test_only_pending_demand_is_used(self):
        cfg,w,ev=self.setup_case()
        w.tasks['PK-O-C']['status']='COMPLETED'
        w._pending.discard('PK-O-C')
        self.assertEqual(shortage(w.view)['C'],1)
        self.assertEqual(len(urgent_putaways(w.view,w.view.pending_tasks())),1)

    def test_within_putaway_preserves_non_putaway_decisions_and_robot_budget(self):
        cfg,w,ev=self.setup_case()
        w.apply_event(ev('ORDER_RELEASED',t=3,wave='W2',lines=[
            {'order':'O2','region':'R1','sku':'B','qty':1}]))
        cfg['demand_putaway_mode']='within_putaway'
        old=sched_hungarian.Scheduler(cfg).plan(w.view)
        new=sched_supply.Scheduler(cfg).plan(w.view)
        keep=lambda ds:[d for d in ds if w.tasks[d['task_id']]['task_type']!='PUTAWAY']
        self.assertEqual(keep(old),keep(new))
        self.assertEqual(len(old),len(new))
        self.assertEqual({d['robot_id'] for d in old},{d['robot_id'] for d in new})


if __name__=='__main__':unittest.main()
