from copy import deepcopy

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.database.database import get_session
from app.main import app
from app.models.entities import VersionRow
from app.rl import selector
from app.rl.dataset import episode
from app.rl.scenarios import calibration, day
from app.rl.training import evaluate, fit
from app.schemas.domain import SolveRequest
from app.services.workflow import Workflow


def test_small_day_end_to_end(tmp_path):
    profile = calibration(tmp_path)
    first = episode((100001, 'train', profile, False))
    assert len(first['transitions']) == 12
    assert len(first['sensors']) == 4
    assert len(first['branches']) == 3
    for row in first['transitions']:
        assert row['done'] == (row['next_state'] is None)
        assert 'reward' not in row['state'] and 'fault_label' not in row['state']
    policy = fit([first], True)
    assert sum(policy.support[0].values()) == 1
    assert sum(policy.support[1].values()) == 3
    before = deepcopy(policy)
    test = episode((300003, 'test', profile, True))
    summary, _ = evaluate(policy, [test])
    assert set(summary) == {'RL','duration', *selector.METHODS}
    assert policy == before
    with pytest.raises(ValueError):
        fit([test])


def test_policy_boundaries(tmp_path, monkeypatch):
    f, ref, event, _ = day(100000, calibration(tmp_path))
    policy = selector.Policy.model_validate_json(selector.MODEL.read_bytes())
    state = selector.observe(f, ref, event)
    assert policy.advise(2, state)['method'] is None
    unknown = policy.advise(0, dict(state, kind='UNKNOWN'))
    assert unknown['fallback'] and unknown['method']=='EDD'
    path = tmp_path/'unknown.json'
    monkeypatch.setattr(selector, 'MODEL', path)
    assert selector.recommend(0, f, ref, event)['method'] is None
    path.write_text('{}')
    assert selector.recommend(0, f, ref, event)['method'] is None


def test_shadow_selection_never_changes_requested_method(db, monkeypatch):
    flow = Workflow(db)
    flow.seed()
    ref = flow.propose(SolveRequest(method='EDD'))
    flow.decide(ref['id'], True, 'Initial')
    monkeypatch.setitem(app.dependency_overrides, get_session, lambda: db)
    client = TestClient(app)
    for index, (minute, machine, duration) in enumerate([(11,'M2',1),(150,'M3',30),(201,'M4',10),(230,'M1',5),(260,'M2',5)]):
        event = client.post('/api/events', json=dict(type='MACHINE_DOWN', time=minute,
                                                    resource_id=machine, duration=duration)).json()
        path = f"/api/events/{event['id']}"
        advice = client.get(path+'/recommendation').json()
        assert db.scalar(select(func.count()).select_from(VersionRow)) == index+1
        assert advice['parent_id']==ref['id']
        if index < 4:
            assert advice['dqn']['method'] in selector.METHODS
            assert advice['ppo']['method'] in selector.METHODS
            assert sum(advice['ppo']['probabilities'].values()) == pytest.approx(1.)
            assert set(advice['dqn']['scores']) == set(selector.METHODS)
            assert advice['stage']==index+1
            assert advice['method'] in selector.METHODS
        else:
            assert advice['method'] is None
            assert advice['dqn'] is None
            assert advice['ppo'] is None
        manual = 'ATC' if advice['method']!='ATC' else 'EDD'
        proposal = client.post(path+'/replan', json={'method':manual}).json()
        assert proposal['plan']['method']==manual
        assert proposal['configuration']['rl']==dict(advice, selected_method=manual)
        assert flow.repo.current().id==ref['id']
        ref = flow.decide(proposal['id'], True, 'Checked')
        assert client.get(path+'/recommendation').status_code==409


def test_assisted_decision_requires_approval(db, monkeypatch):
    flow = Workflow(db)
    flow.seed()
    with pytest.raises(ValueError):
        flow.propose(SolveRequest(mode='ASSISTED'))
    ref = flow.propose(SolveRequest(method='EDD'))
    flow.decide(ref['id'], True, 'Initial')
    from app.schemas.domain import EventInput, Plan
    event = flow.receive_event(EventInput(type='MACHINE_DOWN', resource_id='M2', time=11, duration=120))
    req = SolveRequest(mode='ASSISTED')
    import app.services.workflow as workflow
    monkeypatch.setattr(workflow, 'shadow', lambda *_: {'method':'ATC'})
    result = flow.propose(req, event['id'])
    assert result['state'] == 'PROPOSED'
    comparison = result['configuration']['rl']['comparison']
    assert [a['method'] for a in comparison['attempts']] == ['ATC','CP-SAT']
    assert result['plan']['method'] == max(comparison['attempts'], key=lambda a:a['score'])['method']
    assert flow.repo.current().id == ref['id']
    original = workflow.generate
    def fail_atc(factory, request, previous):
        if request.method == 'ATC':
            return Plan(method='ATC', status='MODEL_INVALID')
        return original(factory, request, previous)
    monkeypatch.setattr(workflow, 'generate', fail_atc)
    retry = flow.propose(req, event['id'])
    assert retry['configuration']['rl']['fallback'] == 'ATC : MODEL_INVALID'
    assert retry['plan']['method'] == 'CP-SAT'
    monkeypatch.setattr(workflow, 'shadow', lambda *_: None)
    fallback = flow.propose(req, event['id'])
    assert fallback['configuration']['rl']['fallback']
    assert fallback['plan']['method'] == 'CP-SAT'
    monkeypatch.setattr(flow, '_observe_rl', lambda *_: pytest.fail('Unexpected inference'))
    manual = flow.propose(SolveRequest(mode='MANUAL', method='EDD'), event['id'])
    assert 'rl' not in manual['configuration']
    assert flow.repo.current().id == ref['id']
