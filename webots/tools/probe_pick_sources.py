"""Diagnostic only: record-visible alternative source route lengths for dispatched PICKs."""
import json
import sys
import tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'lib'),str(ROOT/'tools')]
from bound_study import build_cfg,make_sched
from lite_sim import LiteSim
from verify_deadline import Deadline
from wes_runner import WES

base=json.loads((ROOT/'logs/crossdock_lrg_mixed_base/train/2023-03-06_s42_l0.065.json').read_text())
cfg=build_cfg(base,{'robots':4,'wms':{'passive_skip_reserved':True},'outbound':{'load_s':0.0,'turnaround_s':0.0},'belt':{'speed_mps':1.0,'unload_s':0.5}},0)
rows=[]
with tempfile.TemporaryDirectory() as tmp:
 wes=WES(cfg,scheduler=Deadline(make_sched('H',cfg),600,enforce=True),log_dir=tmp)
 sim=LiteSim(cfg,wes,passive='report')
 def sink(ev):
  if ev.get('kind')!='DECISION' or ev.get('action')!='EXECUTE' or ev['task']['task_type']!='PICK':return
  t=wes.wms.tasks[ev['task_id']]
  if sim.slots[t['source']]['kind']!='rack':return
  candidates=[sid for sid,r in wes.wms.rec.items() if sim.slots[sid]['kind']=='rack'
    and r['item']==t['item_id'] and r['reserved_by'] in (None,t['task_id'])]
  start=sim.where(sim.robots[ev['robot_id']],ev['t'])
  lane=sim.slots[t['destination']]['approach']
  costs={sid:sim.path_m(start,sim.slots[sid]['approach'])+sim.path_m(sim.slots[sid]['approach'],lane) for sid in candidates}
  if t['source'] in costs:
   best=min(costs,key=costs.get)
   rows.append(dict(t=ev['t'],task=t['task_id'],source=t['source'],best=best,n=len(costs),
    chosen_m=costs[t['source']],best_m=costs[best]))
 sim.event_sink=sink
 summary=sim.run()
out=dict(date='2023-03-06',robots=4,policy='H',processed=summary['research_metrics']['units_processed'],
 dispatches=len(rows),multiple_sources=sum(r['n']>1 for r in rows),
 better_source=sum(r['chosen_m']>r['best_m']+1e-6 for r in rows),
 chosen_route_m=sum(r['chosen_m'] for r in rows),best_route_m=sum(r['best_m'] for r in rows),
 limitation='Static known-map, record-visible route counterfactual for the same task at dispatch; not a throughput bound or policy evaluation.',rows=rows)
p=ROOT/'experiments/pick_source_opportunity.json';p.write_text(json.dumps(out,indent=2)+'\n')
print(json.dumps({k:v for k,v in out.items() if k!='rows'},indent=2),flush=True)
