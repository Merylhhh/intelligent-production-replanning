from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.entities import EventRow, VersionRow
from app.optimizer.portfolio import compete, fingerprint
from app.schemas.domain import Plan, SolveRequest
from app.schemas.telemetry import IngestRequest, Reading
from app.services.automation import claim, publish, live, overview
from app.services.telemetry_service import TelemetryService
from app.services.workflow import ConflictError, Workflow
from app.validation.plans import validate_plan


@pytest.fixture
def factory(db):
    flow = Workflow(db)
    flow.seed()
    initial = flow.propose(SolveRequest(method='EDD'))
    flow.decide(initial['id'], True, 'Initial')
    return flow


def signal(db, machine, running=False, temp=65, offset=0, count=3):
    start = datetime.now(timezone.utc)+timedelta(seconds=offset)
    readings = [Reading(machine_id=machine, source='WOKWI', time=0,
        timestamp=start+timedelta(milliseconds=i), temperature_c=temp,
        vibration_mm_s=2, running=running) for i in range(count)]
    return TelemetryService(db).ingest(IngestRequest(readings=readings, policy_mode='AUTO_STOP'))


def solve(db):
    task = claim(db)
    assert task and not claim(db)
    outcome = compete(task['factory'], task['previous'], task['advice'], task['excluded'], task['attempt'])
    publish(db, task, outcome)
    return task, outcome


def test_warning_is_not_downtime(db, factory):
    before = factory.repo.load()
    signal(db, 'M2', True, 90)
    assert factory.repo.load() == before
    assert live(db)['machines'][1]['status']=='WARNING'
    assert not claim(db)
    signal(db, 'M2', True, 65, offset=5)
    assert not live(db)['alerts']


def test_portfolio_rejection_acceptance_and_no_duplicate(db, factory):
    original = factory.repo.current()
    signal(db, 'M2', count=2)
    assert not claim(db)
    signal(db, 'M2', offset=1, count=5)
    assert len(list(db.scalars(select(EventRow))))==1
    assert live(db)['machines'][1]['status']=='DOWN'
    task, outcome = solve(db)
    assert task['advice']['dqn']['version']
    assert task['advice']['workshop']['down_M2']==1
    attempts = outcome[2]['attempts']
    assert {a['method'] for a in attempts}=={'CP-SAT','ATC','EDD','GA'}
    assert all(a['kpis'] for a in attempts)
    assert max(x['score'] for x in attempts)==outcome[1]['score']
    first = overview(db)['version']
    assert first['state']=='PROPOSED' and not claim(db)
    assert factory.repo.current().id == original.id
    factory.decide(first['id'], False, 'Alternative')
    assert factory.repo.current().id==original.id
    task2, alternative = solve(db)
    assert task2['attempt']==2 and alternative[0]
    assert fingerprint(outcome[0])!=fingerprint(alternative[0])
    second = overview(db)['version']
    factory.decide(second['id'], True, 'OK')
    assert factory.repo.current().id == second['id']
    assert overview(db)['version'] is None and not claim(db)
    assert not validate_plan(task2['factory'], alternative[0], Plan.model_validate(original.plan))
    with pytest.raises(ConflictError):
        factory.decide(first['id'], True, '')


def test_new_fault_supersedes_active_calculation(db, factory):
    signal(db, 'M1')
    task = claim(db)
    signal(db, 'M3')
    publish(db, task, (None,None,{}))
    assert overview(db)['status']=='QUEUED'
    latest, outcome = solve(db)
    assert len(latest['incidents'])==2
    assert latest['advice']['dqn']
    assert not validate_plan(latest['factory'], outcome[0], latest['previous'])
    assert len(list(db.scalars(select(VersionRow).where(VersionRow.state=='PROPOSED'))))==1


def test_exhaustion_is_terminal(db, factory):
    signal(db, 'M4')
    task = claim(db)
    task['excluded'] = {'old'}
    publish(db, task, (None,None,{'attempts':[]}))
    assert overview(db)['status']=='EXHAUSTED'
    assert not claim(db) and factory.repo.current().state=='ACCEPTED'

def test_screen_and_api_reject_then_accept(db, factory, monkeypatch):
    from fastapi.testclient import TestClient
    from streamlit.testing.v1 import AppTest
    from app.database.database import get_session
    from app.main import app

    monkeypatch.setitem(app.dependency_overrides, get_session, lambda: db)
    client = TestClient(app)
    def api(method, path, **kwargs):
        response = client.request(method, '/api'+path, **kwargs)
        assert response.is_success, response.text
        return response.json()
    monkeypatch.setattr('dashboard.pages.automation.api', api)
    signal(db, 'M2')
    solve(db)
    page = AppTest.from_string("from dashboard.pages.automation import automation\nautomation()", default_timeout=30)
    page.run()
    assert not page.exception
    assert [b.label for b in page.button] == ['Accepter et appliquer','Rejeter et recalculer']
    page.text_input[0].set_value('Changement excessif')
    page.button[1].click().run()
    assert not page.exception and overview(db)['status']=='QUEUED'
    solve(db)
    page.run()
    page.button[0].click().run()
    assert not page.exception and not page.button
    assert overview(db)['status']=='MONITORING'
    assert {r['state'] for r in overview(db)['history']} == {'ACCEPTED','REJECTED'}


def test_short_block_does_not_hide_confirmed_stop(db, factory):
    from app.schemas.domain import EventInput
    factory.receive_event(EventInput(type='MACHINE_DELAY', time=0, resource_id='M2', duration=15))
    signal(db, 'M2')
    task = claim(db)
    assert task and max(b.end for b in task['factory'].blocks)==120
    signal(db, 'M2', True, offset=10)
    signal(db, 'M2', False, offset=20)
    # Independent second failure after confirmed recovery, manual delay stays intact.
    assert [b.end for b in factory.repo.load().blocks] == [15, 1, 120]


def test_restart_invalidates_pending_version_only(db, factory):
    signal(db, "M2")
    solve(db)
    first = overview(db)["version"]
    signal(db, "M2", True, offset=2, count=2)
    assert overview(db)["version"]["id"] == first["id"]
    signal(db, "M2", True, offset=4, count=1)
    assert overview(db)["status"] == "QUEUED"
    with pytest.raises(ConflictError):
        factory.decide(first["id"], True, "")
    task, result = solve(db)
    assert task["advice"]["adjustment"]["new_end"] == 1
    assert result[0] and task["factory"].blocks[-1].end == 1


def test_extension_and_repair_keep_past_and_require_approval(db, factory):
    from app.models.entities import DetectorStateRow
    from app.services.repair import extend_active
    data = factory.repo.load()
    data.now = 11
    factory.repo.save(data)
    def send(minute, running):
        rows = [Reading(machine_id="M2", source="WOKWI", time=minute,
                        timestamp=datetime.now(timezone.utc)+timedelta(seconds=minute+i),
                        running=running, temperature_c=65) for i in range(3)]
        TelemetryService(db).ingest(IngestRequest(readings=rows))
    send(11, False)
    solve(db)
    accepted = overview(db)["version"]["id"]
    factory.decide(accepted, True, "")
    data = factory.repo.load()
    data.now = 131
    factory.repo.save(data)
    extend_active(factory.repo, {"M2":db.get(DetectorStateRow, "M2:WOKWI")})
    assert factory.repo.load().blocks[-1].end == 251
    solve(db)
    factory.decide(overview(db)["version"]["id"], True, "")
    ref = factory.repo.current().id
    data = factory.repo.load()
    data.now = 136
    factory.repo.save(data)
    send(136, True)
    assert factory.repo.current().id == ref
    assert factory.repo.load().blocks[-1].end == 136
    task, result = solve(db)
    assert result[0] and not validate_plan(task["factory"], result[0], task["previous"])
    assert task["advice"]["adjustment"]["reason"] == "RESTART"


def test_stop_outlasting_manual_maintenance_owns_only_the_extension(db, factory):
    from app.models.entities import DetectorStateRow
    from app.schemas.domain import EventInput
    from app.services.repair import extend_active
    factory.receive_event(EventInput(type="MACHINE_DOWN", time=0, duration=120, resource_id="M2"))
    signal(db, "M2")
    state = db.get(DetectorStateRow, "M2:WOKWI")
    extend_active(factory.repo, {"M2":state})
    assert len(factory.repo.load().blocks) == 1
    data = factory.repo.load()
    data.now = 120
    factory.repo.save(data)
    extend_active(factory.repo, {"M2":state})
    extend_active(factory.repo, {"M2":state})
    assert [(b.start,b.end) for b in factory.repo.load().blocks] == [(0,120),(120,240)]
    assert overview(db)["status"] == "QUEUED"


def test_unique_pre_upgrade_sensor_block_can_recover(db, factory):
    signal(db, "M2")
    event = db.scalar(select(EventRow))
    event.analysis = {k:v for k,v in event.analysis.items() if k != "block_index"}
    signal(db, "M2", True, offset=10)
    assert factory.repo.load().blocks[0].end == 1
