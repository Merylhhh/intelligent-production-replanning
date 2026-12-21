"""Recorded Wokwi integration test against an isolated PostgreSQL transaction."""
import csv
from pathlib import Path

from fastapi.testclient import TestClient
from app.database.database import get_session
from app.main import app
from app.schemas.domain import SolveRequest
from app.schemas.telemetry import Reading
from app.services.workflow import Workflow
from scripts.validate_rl_wokwi import check, compare


def test_saved_wokwi_replay(db, monkeypatch):
    flow = Workflow(db)
    flow.seed()
    monkeypatch.setitem(app.dependency_overrides, get_session, lambda:db)
    api = TestClient(app, base_url='http://testserver/api/')
    initial = check(api.post('schedules/generate', json=SolveRequest(method='EDD').model_dump()))
    check(api.post(f"schedules/{initial['id']}/accept", json={'comment':'Test fixture'}))
    with (Path(__file__).parent/'fixtures/rl_m2_wokwi.csv').open(encoding='utf-8-sig') as f:
        readings = [Reading.model_validate({k:v for k,v in r.items() if k in Reading.model_fields})
                    for r in csv.DictReader(f)]

    def capture(minute):
        batch = [r.model_dump(mode='json') for r in readings if r.time == minute]
        assert {r['machine_id'] for r in batch} == {'M1','M2','M3','M4'}
        result = check(api.post('telemetry/ingest', json={'readings':batch, 'policy_mode':'REVIEW'}))
        saved = {r['id']:r for r in check(api.get('telemetry/readings'))}
        for row in batch:
            for field in ('time','machine_id','running','temperature_c','acceleration_x_m_s2'):
                assert saved[row['id']][field] == row[field]
        return result['alerts']

    capture(10)
    alert, = [a for a in capture(11) if a['type']=='SENSOR_STOP']
    assert alert['resource_id']=='M2' and alert['time']==11
    path = f"telemetry/alerts/{alert['id']}"
    review = check(api.get(path+'/review'))['policy']['stop_review']
    assert review['duration_minutes'] == 120
    event = check(api.post(path+'/event', json={k:review[k] for k in ('duration_minutes','review_id')}))
    proposal, reference = compare(api, event['event_id'])
    decision = proposal['configuration']['rl']
    assert decision['comparison']['winner'] == proposal['plan']['method']
    assert decision['dqn']['method'] == decision['comparison']['attempts'][0]['method']
    print('Minute 11', decision['dqn'], proposal['kpis'], 'CP-SAT', reference['kpis'])
    capture(12)
    assert next(r.running for r in readings if r.machine_id=='M2' and r.time==12)
    check(api.post(f"schedules/{reference['id']}/reject", json={'comment':'Baseline'}))
    check(api.post(f"schedules/{proposal['id']}/reject", json={'comment':'M2 restarted at minute 12'}))
    db.expire_all()
    assert flow.repo.current().id == initial['id']
    assert flow.repo.version(proposal['id']).state == 'REJECTED'
    assert flow.repo.version(proposal['id']).configuration['rl'] == decision
    api.close()
