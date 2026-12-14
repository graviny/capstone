"""Versioned read indexes. Preserve record/task iteration order and decision semantics."""
from collections import defaultdict, Counter


def token(w):
    return w.version, w._reservation_epoch


def records(w):
    key=token(w)
    cached=getattr(w,'_record_query_cache',None)
    if cached is None or cached[0]!=key:
        free=defaultdict(list)
        counts=Counter()
        for sid,r in w.rec.items():
            group=(w.slots[sid]['kind'],r['item'])
            counts[group]+=1
            if r['reserved_by'] is None:
                free[group].append(sid)
        cached=(key,free,counts)
        w._record_query_cache=cached
    return cached[1],cached[2]


def pending(w):
    key=token(w)
    cached=getattr(w,'_pending_query_cache',None)
    if cached is None or cached[0]!=key:
        picks=defaultdict(list)
        putaways=defaultdict(list)
        for t in w.tasks.values():
            if t['status']=='PENDING':
                if t['task_type']=='PICK':picks[t['item_id']].append(t)
                elif t['task_type']=='PUTAWAY':putaways[t['item_id']].append(t)
        cached=(key,picks,putaways)
        w._pending_query_cache=cached
    return cached[1],cached[2]
