"""Pick within the currently arrived truck's declared manifest; never inspect future trucks."""
from collections import Counter
from supply_policies import shortage


def next_index(s, available_lpns):
    needed=shortage(s)
    committed=Counter(r['item'] for sid,r in s.records.items()
                      if s.slots[sid]['kind']=='buffer' and r['item'] not in (None,'UNKNOWN')
                      and r['reserved_by'] is None)
    committed.update(a['item'] for a in s.asn.values() if a['status']=='BELT')
    ready=set()
    if s._w.demand_inbound_ready:
        lanes={region:s.lane_free_slot(region) is not None for region in s.lanes}
        ready={t['item_id'] for t in s.pending_tasks() if t['task_type']=='PICK' and lanes[t['region']]}
    best,index=(0,0),0
    for i,lpn in enumerate(available_lpns):
        declared=s.asn.get(lpn)
        if not declared or declared['status']!='EXPECTED':
            continue
        value=max(0,needed[declared['item']]-committed[declared['item']])
        score=(int(value>0 and declared['item'] in ready),value)
        if score>best:
            best,index=score,i
    return index


def yard_index(s, manifests, ready_weight=0.):
    """Which arrived, not yet docked truck to dock next.

    manifests: one declared manifest per waiting truck, in arrival order, each a list of
    item ids. Only trucks that have already arrived are passed in; future trucks are never
    seen. Value of a truck = released PICK shortage it covers after cartons already announced
    (docked trucks' ASN still on the belt/dock) or idle in the buffer. Ties keep FIFO.
    ready_weight: extra value per covered unit whose region has a free outbound lane now.
    """
    needed = shortage(s)
    committed = Counter(r['item'] for sid, r in s.records.items()
                        if s.slots[sid]['kind'] == 'buffer' and r['item'] not in (None, 'UNKNOWN')
                        and r['reserved_by'] is None)
    committed.update(a['item'] for a in s.asn.values() if a['status'] in ('EXPECTED', 'BELT'))
    need = Counter({k: v - committed[k] for k, v in needed.items() if v > committed[k]})
    ready = Counter()
    if ready_weight:
        lanes = {region: s.lane_free_slot(region) is not None for region in s.lanes}
        ready = Counter(t['item_id'] for t in s.pending_tasks()
                        if t['task_type'] == 'PICK' and lanes[t['region']])
    best, index = 0., 0
    for i, items in enumerate(manifests):
        value = 0.
        for item, n in Counter(items).items():
            covered = min(n, need[item])
            value += covered * (1 + (ready_weight if ready[item] else 0.))
        if value > best + 1e-9:
            best, index = value, i
    return index
