"""Independent supply-control comparisons, paired by input and seed."""
import gzip
import json
import sys
from collections import defaultdict


def report(bundle):
    variants = {v['name']: v for v in bundle['design']['variants']}
    grouped = defaultdict(dict)
    for row in bundle['rows']:
        v = variants[row['variant']]
        grouped[row['robots'], v['error'], row['date'], row['env_seed']][v['mode']] = row
    results = []
    print('robots mode pairs baseline processed gain_pct order_s distance_m wrong rejected operations')
    modes=list(dict.fromkeys(v['mode'] for v in bundle['design']['variants'] if v['mode']!='baseline'))
    for robots in (4,8,14,32):
        for mode in modes:
            pairs = [(m['baseline'], m[mode]) for key,m in grouped.items()
                     if key[0]==robots and 'baseline' in m and mode in m]
            if not pairs:
                continue
            base = sum(a['processed'] for a,b in pairs)
            processed = sum(b['processed'] for a,b in pairs)
            operation = {'demand_order':'demand_putaway_assigned','demand_order_within':'demand_putaway_assigned',
                         'static_direct':'dynamic_cross_dock_assigned','dynamic_direct':'dynamic_cross_dock_assigned',
                         'demand_location':'demand_slot_selected'}.get(mode,'dynamic_cross_dock_assigned')
            row = dict(robots=robots,mode=mode,pairs=len(pairs),baseline=base,processed=processed,
                gain_pct=100*(processed-base)/base if base else None,
                order_s=sum(b['order_lead_all_s'] for a,b in pairs)/len(pairs),
                baseline_order_s=sum(a['order_lead_all_s'] for a,b in pairs)/len(pairs),
                distance_m=sum(sum(t['m'] for t in b['robot_travel'].values()) for a,b in pairs),
                baseline_distance_m=sum(sum(t['m'] for t in a['robot_travel'].values()) for a,b in pairs),
                wrong=sum(b['mis_processed']+b['mis_shipped'] for a,b in pairs),
                baseline_wrong=sum(a['mis_processed']+a['mis_shipped'] for a,b in pairs),
                rejected=sum(b.get('wms_rejected',0) for a,b in pairs),
                operations=sum((b.get('cross_dock',{}).get('assigned',0) if mode=='static_direct'
                                else b.get('supply_controls',{}).get(operation,0)) for a,b in pairs),
                direct_completed=sum(b.get('cross_dock',{}).get('completed',0) for a,b in pairs),
                converted=sum(b.get('supply_controls',{}).get('dynamic_cross_dock_converted',0) for a,b in pairs))
            row['inbound_reordered']=sum(b.get('supply_controls',{}).get('demand_inbound_reordered',0) for a,b in pairs)
            for field in ('inbound_staged','inbound_unloaded','inbound_trucks_arrived'):
                row[field]=sum(b[field] for a,b in pairs) if all(b.get(field) is not None for a,b in pairs) else None
                row['baseline_'+field]=sum(a[field] for a,b in pairs) if all(a.get(field) is not None for a,b in pairs) else None
            results.append(row)
            print(robots,mode,len(pairs),base,processed,round(row['gain_pct'],3),round(row['order_s'],1),
                  round(row['distance_m']),row['wrong'],row['rejected'],row['operations'])
    print('episodes',bundle['episodes_ok'],'/',bundle['episodes_planned'],'failures',len(bundle['failures']))
    return results


if __name__=='__main__':
    with gzip.open(sys.argv[1],'rt') as f:report(json.load(f))
