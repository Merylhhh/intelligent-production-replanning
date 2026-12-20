"""Small deterministic checks for the standalone learning experiment."""
from copy import deepcopy

import pytest

from scripts.experiment_rl import Transition, episode, evaluate, fit, scenarios, select


def test_decision_uses_future_return_without_observing_future_events():
    # EDD has the better immediate reward. ATC leads to a better next state.
    paths = {}
    for a, immediate, nxt in [('EDD', 0, 'late'), ('ATC', -1, 'on-time')]:
        for b in ('EDD', 'ATC'):
            final = -20 if nxt == 'late' else (-3 if b == 'EDD' else -5)
            paths[a, b] = (Transition('start', a, immediate, nxt, 0, 0, 1, 0),
                           Transition(nxt, b, final, None, 0, 0, 1, 0))
    tables = fit([paths])
    assert tables[0]['start'] == {'EDD': -20, 'ATC': -4}
    assert select(tables, 0, 'start') == 'ATC'
    assert select(tables, 1, 'on-time') == 'EDD'
    assert select(tables, 1, 'unseen') == 'EDD'
    frozen = deepcopy(tables)
    summary, _ = evaluate(tables, [paths], ('EDD', 'ATC'))
    assert summary['RL']['score'] == -4
    assert tables == frozen


def test_event_coverage_and_no_future_information():
    events = [scenarios(i) for i in range(8)]
    assert {e.duration for e, _ in events} == {1, 120}
    assert {e.type.value for _, e in events} == {
        'MACHINE_DOWN', 'URGENT_ORDER', 'MOLD_UNAVAILABLE', 'MACHINE_DELAY'}
    assert all(e.resource_id == 'M2' and e.time == 11 and f.time > e.time for e, f in events)
    assert scenarios(0)[0] == scenarios(4)[0]


def test_real_plans_and_reward_accounting():
    pytest.importorskip('simpy')
    pytest.importorskip('numpy')
    paths = episode(42, 4, ('EDD', 'ATC'))
    assert len(paths) == 4
    assert len({p[0].state for p in paths.values()}) == 1
    for (a, b), (first, last) in paths.items():
        assert first.next_state == last.state and last.next_state is None
        assert (first.action, last.action) == (a, b)
        cost = last.tardiness + .1 * last.makespan + 10 * (2 - first.stability - last.stability)
        assert first.reward + last.reward == pytest.approx(-cost)
