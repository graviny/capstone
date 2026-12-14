"""Supply controls using released demand and WMS records only."""
from collections import Counter


def shortage(s):
    demand = Counter(t['item_id'] for t in s.pending_tasks() if t['task_type'] == 'PICK')
    stock = Counter(r['item'] for sid, r in s.records.items()
                    if s.slots[sid]['kind'] == 'rack' and r['item'] not in (None, 'UNKNOWN')
                    and r['reserved_by'] is None)
    inbound = Counter(t['item_id'] for t in s.tasks.values() if t['task_type'] == 'PUTAWAY'
                      and t['status'] in ('ASSIGNED', 'IN_PROGRESS')
                      and t.get('destination') is not None)
    return Counter({item: max(0, n-stock[item]-inbound[item]) for item, n in demand.items()})


def urgent_putaways(s, tasks):
    remaining = shortage(s)
    out = {}
    for task in sorted(tasks, key=lambda t: (t['created_t'], t['queue_seq'])):
        if task['task_type'] == 'PUTAWAY' and remaining[task['item_id']] > 0:
            out[task['task_id']] = remaining[task['item_id']]
            remaining[task['item_id']] -= 1
    return out
