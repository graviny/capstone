"""Atomic transfer of a confirmed carried PUTAWAY carton to an existing released PICK.

The physical command is implemented by LiteSim only. No duplicate demand or carton is created.
"""


def check(w, d, pa):
    if not w.dynamic_cross_dock or not w.dynamic_cross_dock_transit:
        return 'DYNAMIC_TRANSFER_DISABLED'
    rb=w.robots.get(d.get('robot_id'))
    if (not rb or pa['task_type']!='PUTAWAY' or pa['status'] not in ('ASSIGNED','IN_PROGRESS')
            or pa['robot_id']!=rb['id'] or rb['task']!=pa['task_id'] or not pa['picked']
            or rb['holding']!=pa['item_id'] or rb['phase']!='go_dst' or rb.get('trip')
            or w.slots[pa['source']]['kind']!='buffer'):
        return 'TRANSFER_PHASE_CHANGED'
    pick=w.tasks.get(d.get('pick_task_id'))
    if not pick or pick['task_type']!='PICK' or pick['status']!='PENDING' or pick['item_id']!=pa['item_id']:
        return 'TRANSFER_PICK_NOT_PENDING'
    dst=d.get('destination')
    if dst not in w.lanes.get(pick['region'],[]):
        return 'TRANSFER_WRONG_REGION'
    if w.rec[dst]['item'] is not None or w.rec[dst]['reserved_by'] is not None:
        return 'TRANSFER_LANE_UNAVAILABLE'
    return None


def apply(w,d,pa):
    from wms import PAYLOAD
    pick=w.tasks[d['pick_task_id']]
    rid=d['robot_id']
    w.set_status(pa,'CANCELLED','DYNAMIC_CROSS_DOCK')
    pick.setdefault('first_assigned_t',w.t)
    pick.update(source=pa['source'],destination=d['destination'],robot_id=rid,
                lpn=pa.get('lpn'),source_version=pa['source_version'],picked=True,
                picked_t=pa.get('picked_t',w.t),assigned_t=w.t,attempts=pick['attempts']+1,
                hold_reason=None,fail_reason=None)
    w.reserve(pick['task_id'],d['destination'])
    w.robots[rid]['assigned']=pick['task_id']
    w.set_status(pick,'IN_PROGRESS','DYNAMIC_CROSS_DOCK',robot_id=rid)
    for key in ('cross_dock_assigned','dynamic_cross_dock_assigned','dynamic_cross_dock_converted'):
        w.count(key)
    w.log('CROSS_DOCK_TRANSFER',putaway=pa['task_id'],pick=pick['task_id'],robot_id=rid,lpn=pick.get('lpn'))
    return {**d,'replacement_task_id':pick['task_id'],'task':{k:pick.get(k) for k in PAYLOAD}}
