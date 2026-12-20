"""Reweight simulated training days using completed, accepted replanning cases."""
from collections import defaultdict
from sqlalchemy import select
from app.models.entities import EventRow, VersionRow
from app.rl.selector import observe
from app.schemas.domain import Factory, EventInput, Plan


def cases(session, source):
    versions = session.scalars(select(VersionRow).where(
        VersionRow.state == 'ACCEPTED', VersionRow.event_id.is_not(None),
        VersionRow.configuration['outcome']['source'].as_string() == source
    ).order_by(VersionRow.created_at, VersionRow.id))
    for row in versions:
        if not row.parent_id:
            continue
        parent = session.get(VersionRow, row.parent_id)
        if parent.basis_revision + 1 != row.basis_revision:
            continue
        event = EventInput.model_validate(session.get(EventRow, row.event_id).payload)
        state = observe(Factory.model_validate(row.data_snapshot), Plan.model_validate(parent.plan), event)
        outcome = row.configuration['outcome']
        yield dict(version=row.id, method=row.plan['method'], state=state,
                   excess=outcome['weighted_tardiness'] - row.kpis['weighted_tardiness'])


def reweight(days, history):
    """Retain all branches. Increase representation of similar cases by at most 25% overall."""
    def bucket(state):
        return state['kind'], state['duration'] >= 60, state['impact'] > 0

    groups = defaultdict(list)
    for day in days:
        if day['split'] != 'train':
            raise ValueError('Training data only')
        for key in {bucket(r['state']) for r in day['transitions']}:
            groups[key].append(day)
    extra = []
    seen = set()
    counts = defaultdict(int)
    for case in reversed(history):
        if case['version'] in seen:
            continue
        seen.add(case['version'])
        key = bucket(case['state'])
        pool = groups[key]
        if not pool:
            continue
        for _ in range(2 if case['excess'] > 0 else 1):
            if counts[key] >= len(pool) or len(extra) >= len(days)//4:
                break
            extra.append(pool[counts[key]])
            counts[key] += 1
    return days + extra


def eligible(report):
    old, new = report['baseline'], report['candidate']
    return (report['paired']['ci95'][0] > 0 and new['tardiness'] <= old['tardiness']
            and new['stability'] >= old['stability'] and new['on_time'] >= old['on_time']
            and report['stress_delta'] >= 0 and not new['fallbacks'])
