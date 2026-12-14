import random
import sys
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'lib'),str(ROOT/'tests')]
from test_wms import small_cfg,Feed
from wms import MockWMS


def legacy_source(s,t,exclude=()):
    item=t['item_id']
    racks=[sid for sid,r in s.records.items() if r['item']==item and r['reserved_by'] is None
           and s.slots[sid]['kind']=='rack' and sid not in exclude]
    if racks:return min(racks,key=lambda sid:s.dist(s.pos(sid),s.out_xy))
    if any(r['item']==item and s.slots[sid]['kind']=='rack' for sid,r in s.records.items()):return None
    waiting=[x for x in s.tasks.values() if x['task_type']=='PICK' and x['item_id']==item and x['status']=='PENDING']
    key=lambda x:(x['deadline'] if x['deadline'] is not None else float('inf'),x['created_t'],x['queue_seq'])
    if not waiting or min(waiting,key=key)['task_id']!=t['task_id']:return None
    if s.lane_free_slot(t['region'],exclude) is None:return None
    cartons=[x for x in s.tasks.values() if x['task_type']=='PUTAWAY' and x['status']=='PENDING'
             and x['item_id']==item and x['source'] not in exclude and s.slots[x['source']]['kind']=='buffer'
             and s.records[x['source']]['item']==item and s.records[x['source']]['reserved_by'] is None]
    return min(cartons,key=lambda x:(x['created_t'],x['queue_seq']))['source'] if cartons else None


class QueryIndexTest(unittest.TestCase):
    def test_index_matches_scans_after_record_reservation_and_task_changes(self):
        w=MockWMS({**small_cfg(),'cross_dock':True})
        ev=Feed()
        for i,item in enumerate(('A','B','C')):
            w.apply_event(ev('ORDER_RELEASED',t=i,wave=str(i),lines=[
                dict(order=str(i),region='R1',sku=item,qty=3)]))
        for i,item in enumerate(('A','C')):
            w.apply_event(ev('INBOUND_STAGED',t=4,slot=f'B{i}',lpn=f'I{i}',item=item))
        rng=random.Random(20261213)
        slots=list(w.slots)
        for step in range(120):
            sid=rng.choice(slots)
            action=rng.randrange(4)
            if action==0:w.set_slot(sid,rng.choice((None,'A','B','C')),'TEST')
            elif action==1:w.reserve('OWNER',sid)
            elif action==2:w.release('OWNER',sid)
            else:
                task=rng.choice([t for t in w.tasks.values() if t['task_type']=='PICK'])
                w.set_status(task,'PENDING' if task['status']!='PENDING' else 'CANCELLED','TEST')
            excluded={rng.choice(slots)}
            for item in ('A','B','C',None):
                expected=[x for x,r in w.rec.items() if r['item']==item and r['reserved_by'] is None
                          and w.slots[x]['kind']=='rack' and x not in excluded]
                self.assertEqual(w.view.slots_with(item,exclude=excluded),expected)
                self.assertEqual(w.view.stock(item),sum(r['item']==item and w.slots[x]['kind']=='rack' for x,r in w.rec.items()))
            for t in w.view.pending_tasks():
                if t['task_type']=='PICK':
                    self.assertEqual(w.view.pick_source(t,excluded),legacy_source(w.view,t,excluded))

    def test_reservation_invalidates_without_changing_public_version(self):
        w=MockWMS(small_cfg())
        self.assertEqual(w.view.slots_with('A'),['r0s00'])
        version=w.version
        w.reserve('OWNER','r0s00')
        self.assertEqual(w.version,version)
        self.assertEqual(w.view.slots_with('A'),[])
        w.release('OWNER')
        self.assertEqual(w.view.slots_with('A'),['r0s00'])


if __name__=='__main__':unittest.main()
