"""Observe eligibility at arrival and track actual physical cartons in a paired run."""
import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'lib'), str(ROOT / 'tools')]
from bound_study import build_cfg, make_sched
from lite_sim import LiteSim
from nav import GridMap
from verify_deadline import Deadline
from wes_runner import WES


def run(base, enabled, grid, fields):
    cfg = build_cfg(base, {'robots': 8, 'wms': {'cross_dock': enabled}}, 0)
    counts = dict(staged=0, matches_pending=0, matches_no_free_rack=0,
                  matches_no_recorded_stock=0, matches_no_recorded_stock_and_lane=0)
    completed, direct = {}, {}
    with tempfile.TemporaryDirectory() as tmp:
        wes = WES(cfg, scheduler=Deadline(make_sched('H', cfg), 600, enforce=True), log_dir=tmp)
        sim = LiteSim(cfg, wes, grid=grid, fields=fields, passive='report')
        def sink(ev):
            w = wes.wms
            if ev.get('type') == 'INBOUND_STAGED':
                counts['staged'] += 1
                item = ev['item']
                pending = [t for t in w.view.pending_tasks() if t['task_type']=='PICK' and t['item_id']==item]
                counts['matches_pending'] += bool(pending)
                counts['matches_no_free_rack'] += bool(pending) and not w.view.slots_with(item)
                counts['matches_no_recorded_stock'] += bool(pending) and w.view.stock(item)==0
                counts['matches_no_recorded_stock_and_lane'] += bool(pending) and w.view.stock(item)==0 and any(w.view.lane_free_slot(t['region']) for t in pending)
            if ev.get('type') == 'TASK_COMPLETED' and ev.get('task_type') == 'PICK':
                tk = w.tasks[ev['task_id']]
                lpn = sim.robots[ev['robot_id']]['holding']
                completed[lpn] = {'t': ev['t'], 'order': tk.get('order')}
                if sim.slots[tk['source']]['kind']=='buffer':
                    direct[lpn] = completed[lpn]
        sim.event_sink = sink
        s = sim.run()
        return dict(enabled=enabled, processed=s['research_metrics']['units_processed'],
                    mis_processed=s['research_metrics']['mis_processed'], mis_shipped=s['mis_shipped'],
                    counts=counts, completed=completed, direct=direct,
                    tasks=wes.wms.stats()['tasks'], distance_m=sum(s['robot_distance_m'].values()),
                    cross_dock_assigned=wes.wms.counts.get('cross_dock_assigned',0))


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--date', default='2023-04-21')
    a=ap.parse_args()
    path=ROOT/f'logs/crossdock_std_mixed_base/train/{a.date}_s42_l0.065.json'
    base=json.loads(path.read_text())
    grid,fields=GridMap(base),{}
    off=run(base,False,grid,fields)
    on=run(base,True,grid,fields)
    same=set(on['direct']) & set(off['completed'])
    result={'date':a.date, 'scenario':str(path.relative_to(ROOT)), 'policy':'H', 'robots':8,
            'off':off,'on':on,'direct_cartons_also_processed_off':len(same),
            'direct_cartons_not_processed_off':len(set(on['direct'])-same),
            'processed_difference':on['processed']-off['processed'],
            'limitation':'One date only. Carton identity comparison does not imply matching order identity or explain all policy differences.'}
    out=ROOT/f'experiments/crossdock_opportunity_audit_{a.date}.json'
    out.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k not in ('off','on')},indent=2),flush=True)
    for r in (off,on):print(r['enabled'],r['processed'],r['counts'],'direct',len(r['direct']),'distance',r['distance_m'],flush=True)

if __name__=='__main__':main()
