"""In-warehouse flow terms added to a pair's cost, in metres (lower is better). WMS-visible state only.

cycle (flow_cycle_w): the loaded leg source -> destination. Distance-only pairing (Hungarian, and the
    learned score's dist feature) prices only the empty leg robot -> source, so when robots are the
    bottleneck it is blind to a pick whose shelf is far from its lane.
lane (flow_lane_m): outbound trucks leave only when their lane is full (outbound.dispatch_cartons),
    then are away turnaround_s. A PICK into the lane of a truck at the dock, the fuller the lane the
    sooner it leaves and comes back: up to flow_lane_m metres of credit. Absent trucks get none.
"""


def enabled(cfg):
    return bool(float(cfg.get('flow_cycle_w', 0.) or 0.) or float(cfg.get('flow_lane_m', 0.) or 0.))


def adjust(s, task, ep, cycle_w, lane_m):
    src, dst = ep
    cost = 0.
    if cycle_w and src and dst and task['task_type'] in ('PICK', 'PUTAWAY', 'RELOCATE'):
        cost += cycle_w * s.dist(s.pos(src), s.pos(dst))
    if lane_m and task['task_type'] == 'PICK' and s.lane_truck.get(task['region'], True):
        lane = s.lanes[task['region']]
        filled = sum(1 for x in lane if s.records[x]['item'] or s.records[x]['reserved_by'])
        cost -= lane_m * (filled + 1) / len(lane)
    return cost
