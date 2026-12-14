"""Storage location from current/recent released SKU demand and recorded empty slots."""
from collections import Counter
from supply_policies import shortage


def choose(w, item, free, source=None, near=None):
    s = w.view
    pending = Counter(t['region'] for t in s.pending_tasks()
                      if t['task_type']=='PICK' and t['item_id']==item)
    recent = Counter(t['region'] for t in s.tasks.values() if t['task_type']=='PICK'
                     and t['item_id']==item and s.t-t['created_t']<=600)
    demand = pending or recent
    deficit = shortage(s)[item] if pending else 0
    weight = 1 + min(deficit,4)/4 if pending else .5 if recent else 0.
    weight *= w.slot_outbound_weight
    if source or near:
        origin = s.pos(source or near)
    else:
        points = [slot['pos'] for slot in s.slots.values() if slot['kind']=='buffer']
        origin = tuple(sum(p[i] for p in points)/len(points) for i in (0,1)) if points else s.out_xy
    lane_xy = {region: tuple(sum(s.pos(sid)[i] for sid in slots)/len(slots) for i in (0,1))
               for region,slots in s.lanes.items()}
    def score(sid):
        r = s.records[sid]
        fresh = r['observed_t'] is not None and r['observed_t']>=r['updated_t'] and s.t-r['observed_t']<=120
        outbound = sum(n*s.dist(s.pos(sid),lane_xy[region]) for region,n in demand.items())/sum(demand.values()) if demand else 0.
        return s.dist(origin,s.pos(sid)) + weight*outbound + (0. if fresh else w.slot_stale_penalty_m)
    return min(free,key=score) if free else None
