from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.database.database import get_session
from app.main import app
from app.models.entities import EventRow, VersionRow
from app.schemas.domain import SolveRequest
from app.schemas.telemetry import IngestRequest, Reading
from app.services.workflow import Workflow


@pytest.fixture
def scenario(db):
    flow = Workflow(db)
    factory = flow.seed()
    initial = flow.propose(SolveRequest(method='EDD'))
    flow.decide(initial['id'], True, 'Référence initiale')

    def signal(minute, running, machine='M2', source='IMPORTED'):
        return Reading(machine_id=machine, source=source, time=minute, temperature_c=60,
                       timestamp=datetime.fromisoformat(factory.origin) + timedelta(minutes=minute),
                       running=running)

    app.dependency_overrides[get_session] = lambda: db
    try:
        with TestClient(app) as client:
            yield client, flow, signal
    finally:
        del app.dependency_overrides[get_session]


def ingest(client, *readings):
    response = client.post('/api/telemetry/ingest', json=IngestRequest(readings=readings).model_dump(mode='json'))
    assert response.status_code == 201, response.text
    return response.json()['alerts']


def confirmation(preview):
    return {key: preview['policy']['stop_review'][key] for key in ('duration_minutes', 'review_id')}


def test_stop_restart_preview_confirm_and_replan(scenario, db):
    client, flow, signal = scenario
    before = flow.twin()
    alert, = ingest(client, signal(10, True), signal(11, False))
    path = f"/api/telemetry/alerts/{alert['id']}"
    estimate = client.get(path+'/review').json()
    assert estimate['policy']['duration'] == 120
    assert 'OP-C05' in estimate['policy']['affected_operations']
    ingest(client, signal(12, True))
    assert client.post(path+'/event', json=confirmation(estimate)).status_code == 409
    assert client.post(path+'/event').status_code == 409
    assert client.get(path+'/review?duration_minutes=120').status_code == 422
    preview = client.get(path+'/review').json()
    evidence = preview['policy']['stop_review']
    assert evidence['basis'] == 'RESTART' and evidence['first_restart'] == 12
    assert evidence['duration_minutes'] == 1 and evidence['configured_minutes'] == 120
    assert preview['policy']['affected_operations'] == ['OP-C01']
    assert [c['method'] for c in preview['comparisons']] == ['EDD', 'ATC']
    assert all(c['kpis'] and c['status'] == 'FEASIBLE' for c in preview['comparisons'])
    assert db.scalar(select(func.count()).select_from(EventRow)) == 0
    assert db.scalar(select(func.count()).select_from(VersionRow)) == 1
    assert flow.twin() == before
    result = client.post(path+'/event', json=confirmation(preview)).json()
    assert result['alert']['policy']['human_confirmed']
    assert client.post(path+'/event', json=confirmation(preview)).json()['already_created']
    assert client.get(path+'/review').status_code == 409
    db.expire_all()
    event = flow.repo.event(result['event_id'])
    assert event.payload['duration'] == 1 and event.payload['time'] == 11
    assert event.analysis['stop_review'] == evidence
    assert flow.twin()['applied_plan_stale']
    proposal = client.post(f'/api/events/{event.id}/replan', json={'method': 'EDD'}).json()
    task = next(t for t in proposal['plan']['tasks'] if t['operation_id'] == 'OP-C01')
    assert task['pauses'] == [{'start': 11, 'end': 12}]
    assert proposal['kpis']['weighted_tardiness'] == preview['comparisons'][0]['kpis']['weighted_tardiness']
    assert client.post(f"/api/schedules/{proposal['id']}/accept", json={'comment': 'Validé'}).status_code == 200
    assert not flow.twin()['applied_plan_stale']
    assert db.scalar(select(func.count()).select_from(EventRow)) == 1


def test_stop_evidence_is_per_stream_and_ends_at_first_restart(scenario):
    client, _, signal = scenario
    alert, = ingest(client, signal(11, False), signal(12, True, 'M1'), signal(12, True, source='SIMULATED'),
                    signal(12, None))
    path = f"/api/telemetry/alerts/{alert['id']}"
    first = client.get(path+'/review?duration_minutes=4').json()
    assert first['policy']['stop_review']['first_restart'] is None
    ingest(client, signal(13, False), signal(16, True), signal(17, False), signal(18, True))
    # Four minutes still fits the bounds, but the evidence supporting it changed.
    assert client.post(path+'/event', json=confirmation(first)).status_code == 409
    current = client.get(path+'/review?duration_minutes=4').json()
    evidence = current['policy']['stop_review']
    assert (evidence['minimum_minutes'], evidence['maximum_minutes']) == (3, 5)
    assert evidence['basis'] == 'PLANNER'
    for invalid in (2, 6):
        assert client.get(path+f'/review?duration_minutes={invalid}').status_code == 422
    assert client.post(path+'/event', json=confirmation(current)).status_code == 201


def test_stop_confirmation_tracks_applied_plan(scenario):
    client, flow, signal = scenario
    alert, = ingest(client, signal(11, False))
    path = f"/api/telemetry/alerts/{alert['id']}"
    preview = client.get(path+'/review').json()
    new = flow.propose(SolveRequest(method='ATC'))
    flow.decide(new['id'], True, 'Autre référence')
    assert client.post(path+'/event', json=confirmation(preview)).status_code == 409
    fresh = client.get(path+'/review?duration_minutes=30').json()
    assert client.post(path+'/event', json=confirmation(fresh)).status_code == 201


def test_stop_at_horizon_cannot_create_block(scenario):
    client, flow, signal = scenario
    alert, = ingest(client, signal(flow.repo.load().horizon, False))
    path = f"/api/telemetry/alerts/{alert['id']}"
    preview = client.get(path+'/review').json()
    assert preview['policy']['status'] == 'OUTSIDE_HORIZON'
    assert not preview['comparisons']
    assert client.post(path+'/event', json=confirmation(preview)).status_code == 409


def test_m2_assisted_vs_cpsat_on_same_revision(scenario, db):
    from scripts.validate_rl_wokwi import compare
    from app.schemas.domain import Plan
    from app.validation.plans import validate_plan
    client, flow, signal = scenario
    previous = flow.repo.current()
    for minute in range(1,12):
        alerts = ingest(client, *(signal(minute, (machine,minute)!=('M2',11), machine)
                                  for machine in ('M1','M2','M3','M4')))
    alert, = [a for a in alerts if a['type']=='SENSOR_STOP']
    path = f"/api/telemetry/alerts/{alert['id']}"
    review = client.get(path+'/review').json()
    event = client.post(path+'/event', json=confirmation(review)).json()
    client.base_url = 'http://testserver/api/'
    proposal, baseline = compare(client, event['event_id'])
    assert proposal['configuration']['rl']['comparison']['winner'] == proposal['plan']['method']
    assert baseline['plan']['method'] == 'CP-SAT'
    for row in (proposal, baseline):
        assert not validate_plan(flow.repo.load(), Plan.model_validate(row['plan']), Plan.model_validate(previous.plan))
    assert flow.decide(baseline['id'], False, 'Comparison only')['state'] == 'REJECTED'
    flow.decide(proposal['id'], True, 'Test planner')
    db.expire_all()
    assert flow.repo.current().id == proposal['id']
    from app.simulation.factory import simulate_plan
    plan = Plan.model_validate(proposal['plan'])
    trace = simulate_plan(flow.repo.load(), plan)
    orders = {t.operation_id:t.order_id for t in plan.tasks}
    ends = {orders[r['operation_id']]:r['actual_end'] for r in trace['completed']}
    url = f"schedules/{proposal['id']}/outcome"
    payload = dict(source='SIMULATION', completion_minutes=ends)
    assert client.post(url, json=dict(payload, source='PRODUCTION')).status_code == 422
    assert client.post(url, json=dict(payload, completion_minutes={'unknown':12})).status_code == 422
    assert client.post(f"schedules/{baseline['id']}/outcome", json=payload).status_code == 409
    response = client.post(url, json=payload)
    assert response.status_code == 201
    assert response.json()['weighted_tardiness'] == proposal['kpis']['weighted_tardiness']
    assert client.post(url, json=payload).status_code == 409
    db.expire_all()
    assert flow.repo.current().configuration['outcome']['completion_minutes'] == ends
    from app.rl.feedback import cases
    record, = cases(db, 'SIMULATION')
    assert record['version'] == proposal['id'] and record['excess'] == 0
    assert not list(cases(db, 'PRODUCTION'))


def test_history_conditions_on_elapsed_and_respects_restart_and_override():
    from app.services.stop_review import StopWindow
    window = StopWindow(150, 155, None, (1, 3, 8, 10, 20))
    estimate = window.resolve(120, 480, None)
    assert (estimate['basis'], estimate['history_count'], estimate['end']) == ('HISTORY', 3, 160)
    assert window.resolve(120, 480, 7)['basis'] == 'PLANNER'
    assert StopWindow(150, 160, None, window.historical).resolve(120, 480, None)['basis'] == 'ESTIMATE'
    assert StopWindow(150, 155, 157, window.historical).resolve(120, 480, None)['duration_minutes'] == 7


def test_recovery_history_requires_confirmation_and_prior_restart(scenario, db):
    from app.services.telemetry_service import TelemetryService
    client, flow, signal = scenario
    alert, = ingest(client, signal(10, True), signal(11, False), signal(14, True))
    path = f"/api/telemetry/alerts/{alert['id']}"
    service = TelemetryService(db)
    later = dict(alert, time=20)
    assert not service._history(later)
    preview = client.get(path+'/review').json()
    assert client.post(path+'/event', json=confirmation(preview)).status_code < 300
    assert service._history(later) == (3,)
    for other in (dict(time=14), dict(resource_id='M1'), dict(source='WOKWI')):
        assert not service._history({**later, **other})
