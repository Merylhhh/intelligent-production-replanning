import json

from app.rl import continuation
from app.rl.multi_event import four_events
from app.rl.selector import METHODS, observe
from app.schemas.domain import EventInput, SolveRequest
from app.services.workflow import Workflow


def test_continuation_failures_are_isolated(tmp_path, monkeypatch):
    profile = json.loads((continuation.DIRECTORY/'profile.json').read_text())
    factory, plan, events = four_events(900008, profile)
    assert len({e.time for e in events}) == 4
    obs = observe(factory, plan, events[2])
    (tmp_path/'ppo.json').write_bytes((continuation.DIRECTORY/'ppo.json').read_bytes())
    (tmp_path/'dqn.json').write_text('{}')
    monkeypatch.setattr(continuation, 'DIRECTORY', tmp_path)
    advice = continuation.advise(2, obs)
    assert advice['dqn'] is None and advice['method'] is None
    assert advice['ppo']['method'] in METHODS
    assert continuation.advise(4, obs)['ppo'] is None


def test_assisted_four_decisions_then_fallback(db):
    flow = Workflow(db)
    flow.seed()
    ref = flow.propose(SolveRequest(method='EDD'))
    flow.decide(ref['id'], True, 'Initial')
    for n, (minute, machine) in enumerate([(11,'M2'), (130,'M4'), (150,'M1'),
                                             (181,'M3'), (210,'M4')], 1):
        event = flow.receive_event(EventInput(type='MACHINE_DOWN', resource_id=machine,
                                             time=minute, duration=10))
        proposal = flow.propose(SolveRequest(mode='ASSISTED', seconds=2), event['id'])
        advice = proposal['configuration']['rl']
        assert proposal['state'] == 'PROPOSED'
        assert flow.repo.current().id == ref['id'] == advice['parent_id']
        assert advice['comparison']['winner'] == proposal['plan']['method']
        if n < 5:
            assert advice['stage'] == n and advice['dqn']['method'] in METHODS
            if n > 2:
                assert advice['window'] == 2
                assert advice['dqn']['version'] == json.loads(
                    (continuation.DIRECTORY/'dqn.json').read_text())['version']
        else:
            assert advice['fallback'] and advice['dqn'] is None
            assert proposal['plan']['method'] == 'CP-SAT'
        ref = flow.decide(proposal['id'], True, 'Checked')
