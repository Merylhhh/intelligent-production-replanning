"""Finite horizon fitted Q iteration and paired evaluation on complete days."""
from collections import defaultdict
from hashlib import sha256
import json
from statistics import mean, quantiles
from app.rl.selector import Policy, METHODS, key


def fit(days, detailed=False, *, actions=METHODS):
    tables, support = [{}, {}], [{}, {}]
    for stage in (1, 0):
        samples = defaultdict(lambda: defaultdict(list))
        for day in days:
            if day['split'] != 'train':
                raise ValueError('Training split required')
            for row in day['transitions']:
                if row['done'] != bool(stage):
                    continue
                q = row['reward']
                if stage == 0:
                    q += max(tables[1][key(row['next_state'], detailed)].values())
                samples[key(row['state'], detailed)][row['action']].append(q)
        for state, grouped in samples.items():
            tables[stage][state] = {a: mean(values) for a, values in grouped.items()}
            support[stage][state] = len(grouped['EDD'])
    digest = sha256(json.dumps([tables, support], sort_keys=True).encode()).hexdigest()[:12]
    return Policy(actions=actions, version='ipr-q1-'+digest, detailed=detailed, tables=tables, support=support)


def evaluate(model, days, *, actions=METHODS):
    outcomes = defaultdict(list)
    for day in days:
        paths = {(t['parent'], t['action']): t for t in day['transitions']}
        for strategy in (*actions, 'duration', 'RL'):
            state = paths[None, 'EDD']['state']
            parent = None
            path = []
            fallbacks = 0
            for stage in range(2):
                action = strategy
                if strategy == 'RL':
                    choice = model.advise(stage, state)
                    action = choice['method']
                    fallbacks += int(choice['fallback'])
                elif strategy == 'duration':
                    action = 'CP-SAT' if state['duration'] >= 60 else 'EDD'
                row = paths[parent, action]
                path.append(row)
                parent, state = action, row['next_state']
            k = path[-1]['kpis']
            outcomes[strategy].append(dict(seed=day['seed'], actions=[t['action'] for t in path],
                fallback=fallbacks, score=sum(t['reward'] for t in path),
                stability=mean(t['kpis']['stability'] for t in path),
                seconds=sum(t['kpis']['computation_seconds'] for t in path),
                tardiness=k['weighted_tardiness'], makespan=k['makespan'],
                on_time=k['on_time_delivery'], utilization=mean(k['utilization'].values())))
    summary = {}
    for name, rows in outcomes.items():
        values = {field: round(mean(r[field] for r in rows), 6) for field in
                  ('score','stability','seconds','tardiness','makespan','on_time','utilization')}
        times = [r['seconds'] for r in rows]
        values['p95_seconds'] = round(quantiles(times,n=100,method='inclusive')[94] if len(times)>1 else times[0], 6)
        values['fallbacks'] = sum(r['fallback'] for r in rows)
        values['choices'] = {a: sum(r['actions'].count(a) for r in rows) for a in actions}
        summary[name] = values
    return summary, outcomes
