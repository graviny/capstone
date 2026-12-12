"""Evaluation only. No truth or future orders are supplied to a scheduler."""
from collections import defaultdict


class FlowMetrics:
    def __init__(self):
        self.events = []
        self.moves = []                    # for move_times()

    def observe(self, event):
        if event['type'] in ('ORDER_RELEASED', 'OUTBOUND_DEPARTED') or (
                event['type'] == 'TASK_COMPLETED' and event.get('task_type') == 'PICK'):
            self.events.append(event.copy())
        if event['type'] in ('ORDER_RELEASED', 'INBOUND_ENTERED') or (
                event['type'] == 'TASK_COMPLETED' and event.get('task_type') in ('PICK', 'PUTAWAY')):
            self.moves.append(event.copy())

    def move_times(self, horizon):
        """How long each carton / unit waits from the moment its move is called for until the move is done.
        Inbound: carton enters the belt (INBOUND_ENTERED) -> its PUTAWAY (PA-<lpn>) completes.
        Outbound: order line unit released -> a correct PICK of that order and SKU completes (first released,
        first matched). Moves not done by the horizon are left out of the means and counted as unfinished."""
        entered, inbound, rel, outbound = {}, [], {}, []
        for ev in sorted(self.moves, key=lambda e: (e['t'], e.get('event_id', ''))):
            if ev['t'] > horizon:
                break
            if ev['type'] == 'INBOUND_ENTERED':
                entered[ev['lpn']] = ev['t']
            elif ev['type'] == 'ORDER_RELEASED':
                for line in ev['lines']:
                    if 'order' in line and 'sku' in line:
                        rel.setdefault((line['order'], line['sku']), []).extend([ev['t']] * line['qty'])
            elif ev['task_type'] == 'PUTAWAY':
                t0 = entered.pop(ev['task_id'][3:], None)
                if t0 is not None:
                    inbound.append(ev['t'] - t0)
            elif ev.get('expected_item_id') == ev.get('item_id') and ev.get('task_id', '').count('-') >= 2:
                waiting = rel.get((ev['task_id'].split('-')[1], ev['expected_item_id']))
                if waiting:
                    outbound.append(ev['t'] - waiting.pop(0))
        mean = lambda xs: sum(xs) / len(xs) if xs else None  # noqa: E731
        return {'move_time_mean_s': mean(inbound + outbound), 'inbound_move_mean_s': mean(inbound),
                'outbound_move_mean_s': mean(outbound), 'inbound_moves_done': len(inbound),
                'inbound_moves_unfinished': len(entered), 'outbound_moves_done': len(outbound),
                'outbound_moves_unfinished': sum(len(w) for w in rel.values())}

    def summary(self, horizon):
        outstanding, area, last = 0, 0., 0.
        work_outstanding, work_area = 0, 0.
        released, shipped, processed, mis_processed = 0, 0, 0, 0
        for ev in sorted(self.events, key=lambda e: (e['t'], e.get('event_id', ''))):
            t = min(horizon, ev['t'])
            area += outstanding * max(0, t - last)
            work_area += work_outstanding * max(0, t - last)
            last = t
            if ev['type'] == 'ORDER_RELEASED':
                qty = sum(line['qty'] for line in ev['lines'])
                released += qty
                outstanding += qty
                work_outstanding += qty
            elif ev['type'] == 'TASK_COMPLETED':
                if ev.get('expected_item_id') == ev.get('item_id'):
                    processed += 1
                    work_outstanding -= 1
                else:
                    mis_processed += 1
            else:
                # Shipment count here is physical tagged shipments, not a replacement
                # for simulator mis_shipped correctness checks.
                qty = sum(c.get('order') is not None for c in ev['cartons'])
                shipped += qty
                outstanding -= qty
            if outstanding < 0:
                raise ValueError('shipments exceed released demand')
            if work_outstanding < 0:
                raise ValueError('processed units exceed released demand')
        area += outstanding * max(0, horizon - last)
        work_area += work_outstanding * max(0, horizon - last)
        return {'unit_backlog_auc_s': area, 'unit_backlog_mean': area / horizon if horizon else 0.,
                'unit_backlog_at_end': outstanding, 'tagged_shipped': shipped, 'released': released,
                'units_processed': processed, 'mis_processed': mis_processed,
                'unit_processing_backlog_auc_s': work_area,
                'unit_processing_backlog_at_end': work_outstanding, **self.move_times(horizon)}


def order_metrics(orders, horizon):
    selected = [o for o in orders.values() if o['released_t'] <= horizon]
    if not selected:
        return {'orders_unfinished': 0, 'restricted_order_flow_mean_s': None, 'max_unfinished_order_age_s': None}
    unfinished = [o for o in selected if o['done_t'] is None]
    return {'orders_unfinished': len(unfinished),
            'restricted_order_flow_mean_s': sum((o['done_t'] if o['done_t'] is not None else horizon)
                                                - o['released_t'] for o in selected) / len(selected),
            'max_unfinished_order_age_s': max((horizon - o['released_t'] for o in unfinished), default=None)}


def task_metrics(tasks, horizon):
    groups = defaultdict(list)
    for task in tasks.values():
        groups[task['task_type']].append(task)
    out = {}
    for kind, rows in groups.items():
        never = [t for t in rows if t.get('first_assigned_t') is None and t['status'] != 'CANCELLED']
        served = [t['first_assigned_t'] - t['created_t'] for t in rows if t.get('first_assigned_t') is not None]
        out[kind] = {'created': len(rows), 'never_assigned_non_cancelled': len(never),
                     'max_never_assigned_age_s': max((horizon - t['created_t'] for t in never), default=None),
                     'max_first_assignment_wait_s': max(served, default=None),
                     'mean_first_assignment_wait_s': sum(served) / len(served) if served else None}
    return out
