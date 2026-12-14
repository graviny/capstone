"""Same Hungarian dispatch, with an independent released-demand PUTAWAY priority."""
from scipy.optimize import linear_sum_assignment
import sched_hungarian
from supply_policies import urgent_putaways
import flow_costs
import sched_learned


class Scheduler(sched_hungarian.Scheduler):
    def __init__(self, cfg):
        super().__init__(cfg)
        self.demand_putaway = bool(cfg.get('demand_putaway', False))
        self.demand_putaway_mode = cfg.get('demand_putaway_mode', 'within_putaway')
        self.name = 'supply-' + self.name
        self.cfg_flow = {k: cfg.get(k, 0.) for k in ('flow_cycle_w', 'flow_lane_m')}

    def plan_flow(self, s):
        """sched_hungarian.Hungarian.plan with flow_costs added to each robot-task distance."""
        cw, lm = float(self.cfg_flow['flow_cycle_w'] or 0.), float(self.cfg_flow['flow_lane_m'] or 0.)
        out, taken = self.reroute_waiting(s)
        idle = s.idle_robots()
        tasks = [(t, ep) for t in self.candidate_tasks(s, taken) for ep in [self.endpoints(s, t, taken)] if ep]
        pairs = []
        for role in {r['role'] for r in idle}:
            rs = [r for r in idle if r['role'] == role]
            ts = [(t, ep) for t, ep in tasks
                  if ('patrol' if t['task_type'] == 'VERIFY' and self.has_patrol else 'transport') == role]
            if not rs or not ts:
                continue
            extra = [flow_costs.adjust(s, t, ep, cw, lm) for t, ep in ts]
            cost = [[self.rdist(s, r, r['pos'], s.pos(ep[0] or ep[1])) + extra[j] for j, (_, ep) in enumerate(ts)]
                    for r in rs]
            for i, j in zip(*linear_sum_assignment(cost)):
                pairs.append((cost[i][j], rs[i]['id'], ts[j][0]))
        for _, rid, task in sorted(pairs, key=lambda p: p[0]):
            ep = self.endpoints(s, task, taken)
            if ep is None:
                continue
            taken.update(x for x in ep if x)
            out.append({'robot_id': rid, 'task_id': task['task_id'], 'action': 'EXECUTE',
                        'source': ep[0], 'destination': ep[1]})
        return out

    def candidate_tasks(self, s, taken=()):
        if not self.demand_putaway:
            return super().candidate_tasks(s, taken)
        tasks = s.pending_tasks()
        urgent = urgent_putaways(s, tasks)
        tasks.sort(key=lambda t: (-urgent.get(t['task_id'], 0), t['priority'], t['created_t'], t['queue_seq']))
        limit = getattr(self, 'candidate_limit', 30)
        feasible = []
        for task in tasks:
            if self.endpoints(s, task, taken) is not None:
                feasible.append(task)
                if limit is not None and len(feasible) >= limit:
                    break
        return feasible

    def plan(self, s):
        if flow_costs.enabled(self.cfg_flow) and not self.demand_putaway:
            return self.plan_flow(s)
        if not self.demand_putaway:
            return super().plan(s)
        if self.demand_putaway_mode == 'within_putaway':
            return self.plan_within_putaway(s)
        out, taken = self.reroute_waiting(s)
        idle = s.idle_robots()
        tasks = [(t, ep) for t in self.candidate_tasks(s, taken)
                 for ep in [self.endpoints(s, t, taken)] if ep]
        urgent = urgent_putaways(s, [t for t, ep in tasks])
        pairs = []
        for role in {r['role'] for r in idle}:
            rs = [r for r in idle if r['role'] == role]
            ts = [(t, ep) for t, ep in tasks
                  if ('patrol' if t['task_type'] == 'VERIFY' and self.has_patrol else 'transport') == role]
            if not rs or not ts:
                continue
            dist = [[self.rdist(s, r, r['pos'], s.pos(ep[0] or ep[1])) for t, ep in ts] for r in rs]
            scale = (max(max(row) for row in dist) + 1) * (len(rs) + 1)
            cost = [[dist[i][j] - scale * urgent.get(t['task_id'], 0)
                     for j, (t, ep) in enumerate(ts)] for i in range(len(rs))]
            for i, j in zip(*linear_sum_assignment(cost)):
                pairs.append((cost[i][j], rs[i]['id'], ts[j][0]))
        for _, rid, task in sorted(pairs, key=lambda p: p[0]):
            ep = self.endpoints(s, task, taken)
            if ep:
                taken.update(x for x in ep if x)
                out.append(dict(robot_id=rid, task_id=task['task_id'], action='EXECUTE',
                                source=ep[0], destination=ep[1]))
        return out

    def plan_within_putaway(self, s):
        # Preserve the original dispatch budget and every non-PUTAWAY decision.
        enabled, self.demand_putaway = self.demand_putaway, False
        try:
            original = super().plan(s)
        finally:
            self.demand_putaway = enabled
        assigned = [d for d in original if d['action']=='EXECUTE' and s.task(d['task_id'])['task_type']=='PUTAWAY']
        if not assigned:
            return original
        fixed = [d for d in original if d not in assigned]
        taken = {d.get(k) for d in fixed for k in ('source','destination')} - {None}
        candidates = [t for t in s.pending_tasks() if t['task_type']=='PUTAWAY'
                      and self.endpoints(s,t,taken) is not None]
        urgent = urgent_putaways(s,candidates)
        if not urgent:
            return original
        old_ids = {d['task_id'] for d in assigned}
        candidates.sort(key=lambda t:(-urgent.get(t['task_id'],0),t['task_id'] not in old_ids,
                                      t['created_t'],t['queue_seq']))
        chosen = candidates[:len(assigned)]
        if len(chosen)!=len(assigned):
            return original
        robots = [s.robots[d['robot_id']] for d in assigned]
        cost = [[self.rdist(s,r,r['pos'],s.pos(t['source'])) for t in chosen] for r in robots]
        replacements = {}
        for i,j in zip(*linear_sum_assignment(cost)):
            t = chosen[j]
            replacements[robots[i]['id']] = dict(robot_id=robots[i]['id'],task_id=t['task_id'],
                action='EXECUTE',source=t['source'],destination=t['destination'])
        return [replacements[d['robot_id']] if d in assigned else d for d in original]


class LearnedFlow(sched_learned.Scheduler):
    """The paper's learned score (greedy, busy robots included) plus flow_costs, in score units:
    metres times the learned dist weight (the score counts distance per 10 m)."""

    def __init__(self, cfg, weights):
        super().__init__(cfg, weights=weights)
        self.cw = float(cfg.get('flow_cycle_w', 0.) or 0.)
        self.lm = float(cfg.get('flow_lane_m', 0.) or 0.)
        self.name = 'flow-' + self.name

    def score_pairs(self, s, taken, skip, idle, busy):
        cands, role_of = super().score_pairs(s, taken, skip, idle, busy)
        if not (self.cw or self.lm):
            return cands, role_of
        wd, extra, out = self.w[0], {}, []
        for score, task, rid, is_busy in cands:
            tid = task['task_id']
            if tid not in extra:
                ep = self.endpoints(s, task, taken)
                extra[tid] = flow_costs.adjust(s, task, ep, self.cw, self.lm) if ep else 0.
            out.append((score + wd * extra[tid] / 10.0, task, rid, is_busy))
        return out, role_of
