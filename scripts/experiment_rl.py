"""Offline two-decision benchmark for the production strategy selector.

No API, database or Wokwi access. Enumerate the small action space in the
simulator, then fit tabular Q values backwards over training episodes only.
"""
import argparse
from collections import defaultdict
from dataclasses import asdict, dataclass
import json
from pathlib import Path
from statistics import mean
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.kpis.metrics import calculate, future_reward
from app.schemas.domain import EventInput, Order, SolveRequest
from app.services.data_service import synthetic_factory
from app.services.event_service import apply_event
from app.services.scheduling_service import generate
from app.simulation.factory import simulate_plan

METHODS = ('EDD', 'ATC', 'CP-SAT')


@dataclass(frozen=True)
class Transition:
    state: str
    action: str
    reward: float
    next_state: str | None
    tardiness: int
    makespan: int
    stability: float
    seconds: float


def scenarios(index):
    # Cross two M2 repair estimates with four possible follow-up events.
    first = EventInput(type='MACHINE_DOWN', resource_id='M2', time=11,
                       duration=(1, 120)[index % 2])
    second = (
        EventInput(type='MACHINE_DELAY', resource_id='M3', time=150, duration=35),
        EventInput(type='MOLD_UNAVAILABLE', resource_id='MO4', time=150, duration=55),
        EventInput(type='URGENT_ORDER', time=150, order=Order(
            id='RUSH', product_id='P1', received=150, deadline=235, priority=9, quantity=45)),
        EventInput(type='MACHINE_DOWN', resource_id='M4', time=150, duration=80),
    )[index // 2 % 4]
    return first, second


def state(event, factory, previous):
    # Only information known at decision time. No future event or sensor data.
    late = calculate(factory, previous)['late_orders'] > 0
    return f'{event.type.value}|long={int(event.duration >= 60)}|late={int(late)}'


def solve(factory, method, previous=None):
    plan = generate(factory, SolveRequest(method=method, seconds=2), previous)
    if plan.status not in ('FEASIBLE', 'OPTIMAL'):
        raise RuntimeError(f'{method} {plan.status}: {plan.explanation}')
    return plan


def episode(seed, index, methods=METHODS):
    """Each branch starts from the same plan and gets the same external events."""
    factory = synthetic_factory(seed)
    initial = solve(factory, 'EDD')
    first, second = scenarios(index)
    updated, _ = apply_event(factory, first, initial)
    start = state(first, factory, initial)
    paths = {}
    for a in methods:
        plan = solve(updated, a, initial)
        k = calculate(updated, plan, initial)
        following = state(second, updated, plan)
        # Charge plan churn at each decision, final delivery costs only once.
        step = Transition(start, a, -10 * (1 - k['stability']), following,
                          k['weighted_tardiness'], k['makespan'], k['stability'], k['computation_seconds'])
        final, _ = apply_event(updated, second, plan)
        for b in methods:
            result = solve(final, b, plan)
            trace = simulate_plan(final, result)
            if trace['unfinished'] or trace['mean_delay']:
                raise RuntimeError(f'SimPy execution mismatch for seed={seed}, actions={a},{b}')
            metrics = calculate(final, result, plan)
            end = Transition(following, b, future_reward(metrics), None,
                             metrics['weighted_tardiness'], metrics['makespan'],
                             metrics['stability'], metrics['computation_seconds'])
            paths[a, b] = (step, end)
    return paths


def fit(episodes):
    """Finite-horizon fitted Q iteration, gamma=1, separate tables by stage."""
    tables = [{}, {}]
    for stage in (1, 0):
        samples = defaultdict(lambda: defaultdict(list))
        for paths in episodes:
            # Count the first transition only once per initial action.
            for first, last in paths:
                if stage == 0 and first != last:
                    continue
                step = paths[first, last][stage]
                value = step.reward
                if step.next_state is not None:
                    value += max(tables[1][step.next_state].values())
                samples[step.state][step.action].append(value)
        tables[stage] = {s: {a: mean(values) for a, values in actions.items()}
                         for s, actions in samples.items()}
    return tables


def select(tables, stage, observation):
    values = tables[stage].get(observation)
    return max(values, key=values.get) if values else 'EDD'


def evaluate(tables, episodes, methods=METHODS):
    results = []
    for paths in episodes:
        start = paths['EDD', 'EDD'][0].state
        a = select(tables, 0, start)
        following = paths[a, a][0].next_state
        b = select(tables, 1, following)
        choices = {method: (method, method) for method in methods}
        choices['RL'] = (a, b)
        for name, pair in choices.items():
            first, last = paths[pair]
            results.append(dict(policy=name, steps=[asdict(first), asdict(last)],
                                score=first.reward + last.reward, tardiness=last.tardiness,
                                makespan=last.makespan, stability=(first.stability + last.stability) / 2,
                                seconds=first.seconds + last.seconds,
                                unseen_states=sum(t.state not in tables[i] for i, t in enumerate((first, last)))))
    summary = {name: {key: round(mean(r[key] for r in results if r['policy'] == name), 4)
                      for key in ('score', 'tardiness', 'makespan', 'stability', 'seconds')}
               for name in (*methods, 'RL')}
    return summary, results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--train', type=int, default=24)
    parser.add_argument('--test', type=int, default=8)
    parser.add_argument('--quick', action='store_true', help='Use only EDD and ATC for a fast smoke test')
    args = parser.parse_args()
    if min(args.train, args.test) < 1:
        parser.error('Training and test counts must be positive.')
    methods = METHODS[:2] if args.quick else METHODS
    first_test = 1000 + args.train

    def collect(label, start, count):
        for i in range(count):
            print(f'{label} {i+1}/{count} (seed {start+i})', flush=True)
            yield episode(start + i, i, methods)

    tables = fit(list(collect('train', 1000, args.train)))
    summary, results = evaluate(tables, collect('test', first_test, args.test), methods)
    report = dict(methods=methods, training_seeds=list(range(1000, first_test)),
                  test_seeds=list(range(first_test, first_test + args.test)),
                  q_tables=tables, summary=summary, results=results)
    directory = ROOT / 'outputs' / 'rl'
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / ('quick.json' if args.quick else 'benchmark.json')
    path.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(summary, indent=2), path)


if __name__ == '__main__':
    main()
