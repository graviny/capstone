"""Freeze one candidate on tuning dates, then prepare a separate validation design."""
import argparse
import contextlib
import datetime
import gzip
import hashlib
import io
import json
from pathlib import Path
from supply_choices_report import report

ROOT=Path(__file__).resolve().parents[1]


def main():
 ap=argparse.ArgumentParser(description=__doc__)
 ap.add_argument('bundle',type=Path)
 ap.add_argument('--version',type=int,default=1,help='v1 keeps the original file names; v>=2 writes *_v<N> files and validates against the previous frozen policy')
 a=ap.parse_args()
 with gzip.open(a.bundle,'rt') as fh:b=json.load(fh)
 if b['episodes_ok']!=b['episodes_planned'] or b['failures'] or b['missing_inputs']:
  raise SystemExit('refuse selection from incomplete or failed comparisons')
 with contextlib.redirect_stdout(io.StringIO()):cells=report(b)
 modes=list(dict.fromkeys(r['mode'] for r in cells))
 scores=[]
 for mode in modes:
  group=[r for r in cells if r['mode']==mode]
  if len(group)!=4 or any(r['pairs']!=4 for r in group):continue
  admissible=all(r['wrong']<=r['baseline_wrong'] and r['rejected']==0 and r['gain_pct']>=-1 for r in group)
  scores.append(dict(mode=mode,mean_fleet_gain_pct=sum(r['gain_pct'] for r in group)/4,
                     worst_fleet_gain_pct=min(r['gain_pct'] for r in group),admissible=admissible))
 candidates=[s for s in scores if s['admissible']]
 if not candidates:raise SystemExit('no safe complete candidate')
 best=max(candidates,key=lambda s:(s['mean_fleet_gain_pct'],s['worst_fleet_gain_pct'],s['mode']))
 variants=b['design']['variants']
 template=next(v for v in variants if v['mode']==best['mode'])
 source_files=list((ROOT/'lib').glob('*.py'))+[ROOT/'tools/bound_study.py',a.bundle,ROOT/'tools/select_supply_policy.py']
 hashes={str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in source_files}
 v=a.version
 sfx='' if v==1 else f'_v{v}'
 prev=json.loads((ROOT/'experiments/supply_selected_policy.json').read_text()) if v>1 else None
 selected=dict(name=f'supply_selected_v{v}',selected_mode=best['mode'],selection=best,scores=scores,
  wms=template['wms'],policy='supply_H',frozen_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
  tuning_dates=['2023-03-06','2023-04-21'],validation_dates=b['design']['validation_dates'],
  tuning_bundle=str(a.bundle),source_sha256=hashes,
  benchmark_controls={k:template[k] for k in ('outbound','belt','verify_deadline_s','sim')},
  limitations=['Selected on two tuning dates only; validation has not yet run.',
   'Performance refers to LiteSim. In-transit conversion is not supported in Webots.',
   'Demand-based unloading, if enabled, assumes arbitrary access inside an arrived truck.',
   'Yard selection (demand_yard), if enabled, chooses among arrived trucks only and is not supported in Webots.'])
 (ROOT/f'experiments/supply_selected_policy{sfx}.json').write_text(json.dumps(selected,indent=2)+'\n')
 validation=[]
 for n in (4,8,14,32):
  for error in ('mixed','hidden'):
   base=next(v for v in variants if v['robots']==n and v['error']==error and v['mode']=='baseline')
   for mode in (('baseline','static_direct','selected') if v==1 else ('baseline','previous','selected')):
    flags=dict(base['wms']) if mode=='baseline' or mode=='static_direct' else dict(template['wms']) if mode=='selected' else dict(prev['wms'])
    if mode=='static_direct':flags['cross_dock']=True
    validation.append({**base,'name':f'r{n}_{error}_{mode}','mode':mode,'wms':flags})
 design={**b['design'],'name':f'supply_validation_v{v}','partial':f'supply_validation_v{v}','bundle':f'supply_validation{sfx}',
  'variants':validation,'profiles':{'validation':{'days':{'train':b['design']['validation_dates']},'env_seeds':[0]}},
  'selected_policy':str(ROOT/f'experiments/supply_selected_policy{sfx}.json'),
  'notes':['Fresh comparisons on four predefined dates not used to select these parameters.',
   'Dates were used by older project experiments; no claim of first-ever unseen project data.',
   'No retuning on validation. All planned incoming quantity and arrival times remain fixed.']}
 (ROOT/f'experiments/supply_validation_study{sfx}.json').write_text(json.dumps(design,indent=2)+'\n')
 (ROOT/f'experiments/supply_refinement_results{sfx}.json').write_text(json.dumps(dict(cells=cells,scores=scores,
  selected=best,episodes_ok=b['episodes_ok'],wall_s=b['wall_s'],bundle=str(a.bundle)),indent=2)+'\n')
 print(json.dumps(best,indent=2))
 print('validation episodes:',len(validation)*len(b['design']['validation_dates']))


if __name__=='__main__':main()
