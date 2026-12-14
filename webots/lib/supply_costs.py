"""Explicit cost heuristics from visible records; no future orders or simulator state."""
import math
from pick_recovery import buffer_source


def confidence(s, sid):
    rec = s.records[sid]
    if rec['observed_t'] is None or rec['observed_t'] < rec['updated_t']:
        return .65
    return max(.5, 1 - max(0., s.t-rec['observed_t']) / 1200.)


def lane_for(s, task, exclude=()):
    dst = task.get('destination')
    if dst and dst not in exclude and s.records[dst]['item'] is None and s.records[dst]['reserved_by'] == task['task_id']:
        return dst
    return s.lane_free_slot(task['region'], exclude)


def choose_source(s, task, exclude=()):
    lane = lane_for(s, task, exclude)
    if lane is None:
        return None
    racks = s.slots_with(task['item_id'], exclude=exclude)
    # Keep the baseline shelf choice; this ablation decides shelf versus buffer only.
    if racks:
        racks = [min(racks, key=lambda sid:s.dist(s.pos(sid),s.out_xy))]
    if not s._w.dynamic_cross_dock_buffer:
        return racks[0] if racks else None
    buffers = s._w.buffer_slots if hasattr(s._w,'buffer_slots') else (
        sid for sid,slot in s.slots.items() if slot['kind']=='buffer')
    possible = any(s.records[sid]['item']==task['item_id'] and s.records[sid]['reserved_by'] is None
                   and sid not in exclude for sid in buffers)
    buffer = buffer_source(s, task, exclude) if possible else None
    if buffer is None:
        return racks[0] if racks else None
    robots = [s.robots[task['robot_id']]] if task.get('robot_id') is not None else s.idle_robots('transport')
    robots = robots or [r for r in s.robots.values() if r['role']=='transport']
    speed, handling = s._w.supply_speed, s._w.supply_handling
    def cost(sid):
        to_src = min((s.dist(r['pos'], s.pos(sid)) for r in robots), default=0.)
        travel = (to_src + s.dist(s.pos(sid), s.pos(lane))) / speed
        return travel + handling
    scores = [(cost(sid) + ((1-confidence(s, sid)) * (60 + s.dist(s.pos(sid), s.pos(lane))/speed)
                            if s._w.dynamic_risk_cost else 0.), sid)
              for sid in racks]
    if buffer:
        pa = next(t for t in s.tasks.values() if t['task_type']=='PUTAWAY' and t['status']=='PENDING'
                  and t['source']==buffer and t['item_id']==task['item_id'])
        avoided = (s.dist(s.pos(buffer), s.pos(pa['destination'])) / speed + handling
                   if pa['destination'] else 0.)
        if not s._w.dynamic_putaway_credit:
            avoided=0.
        wait_credit = 15 * min(1., max(0., s.t-task['created_t'])/600.)
        scores.append((cost(buffer)-avoided-wait_credit, buffer))
    return min(scores)[1] if scores else None


def conversion_decisions(s):
    """Only a confirmed carton in transit, not an unpicked or handling PUTAWAY."""
    if not s._w.dynamic_cross_dock or not s._w.dynamic_cross_dock_transit:
        return []
    for rb in s.robots.values():
        pa = s.task(rb['task'])
        if (not pa or pa['task_type']!='PUTAWAY' or pa['status'] not in ('ASSIGNED','IN_PROGRESS')
                or not pa['picked'] or rb['holding']!=pa['item_id'] or rb['phase']!='go_dst'
                or rb.get('trip') or s.slots[pa['source']]['kind']!='buffer'):
            continue
        pending = [t for t in s.pending_tasks() if t['task_type']=='PICK' and t['item_id']==pa['item_id']]
        pending.sort(key=lambda t:(t['deadline'] if t['deadline'] is not None else math.inf,t['created_t'],t['queue_seq']))
        for pick in pending:
            lane = s.lane_free_slot(pick['region'])
            if lane is None:
                continue
            direct = s.dist(rb['pos'], s.pos(lane))
            store_then_pick = s.dist(rb['pos'], s.pos(pa['destination'])) + s.dist(s.pos(pa['destination']),s.pos(lane))
            if direct < store_then_pick + s._w.supply_speed*s._w.supply_handling:
                return [dict(action='CROSSDOCK',robot_id=rb['id'],task_id=pa['task_id'],
                             pick_task_id=pick['task_id'],destination=lane)]
    return []
