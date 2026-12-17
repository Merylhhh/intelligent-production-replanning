from datetime import timedelta
from copy import deepcopy
import pytest
from sqlalchemy import select,func
from app.models.entities import AlertRow,SensorReadingRow,DetectorStateRow,EventRow,VersionRow,ValidationRow
from app.schemas.telemetry import SensorSimulation,IngestRequest
from app.schemas.domain import SolveRequest
from app.services.workflow import Workflow,ConflictError
from app.services.telemetry_service import TelemetryService
from app.services.sensor_simulation import generate_readings


def initialize(db):
    flow=Workflow(db)
    factory=flow.seed()
    initial=flow.propose(SolveRequest(method='EDD'))
    flow.decide(initial['id'],True,'Reference initiale')
    return flow,factory,initial


def test_wokwi_cycle_and_drive_measurements_survive_jsonb(db):
    from scripts.wokwi_mqtt_bridge import reading_payload
    flow, _, initial = initialize(db)
    service = TelemetryService(db)
    raw = (b'{"temperature_c":60,"running":true,"current_a":7.92,'
           b'"vibration_mm_s":2.834,"produced_quantity":1,"cycle_time_s":44.32}')
    batch = IngestRequest.model_validate(reading_payload(raw, 'M2', flow.twin(), 17, 'wokwi-cycle'))
    assert service.ingest(batch)['created'] == 1
    assert service.ingest(batch)['duplicates'] == 1
    db.expire_all()
    row, = service.readings('M2')
    assert (row['current_a'], row['vibration_mm_s'], row['produced_quantity'], row['cycle_time_s']) == (
        7.92, 2.834, 1, 44.32)
    assert flow.repo.current().id == initial['id']


def test_ingestion_storage_ewma_review_and_confirmation(db):
    flow,factory,initial=initialize(db)
    service=TelemetryService(db)
    result=service.simulate(SensorSimulation(machine_id='M2'))
    assert result['created']==18 and not result['applied_plan_changed']
    assert db.scalar(select(func.count()).select_from(SensorReadingRow))==18
    assert db.scalar(select(func.count()).select_from(DetectorStateRow))==1
    ewma=next(a for a in result['alerts'] if a['type']=='EWMA_TEMPERATURE')
    assert ewma['event_id'] is None and ewma['policy']['requires_confirmation']
    assert flow.repo.current().id==initial['id']
    confirmation=service.confirm_event(ewma['id'])
    assert confirmation['event_id']
    event=flow.repo.event(confirmation['event_id'])
    assert event.type=='MACHINE_DELAY' and event.analysis['origin']=='SENSOR_POLICY'
    assert event.analysis['reading_id']==ewma['reading_id']
    assert service.confirm_event(ewma['id'])['already_created']
    assert db.scalar(select(func.count()).select_from(EventRow))==1


def test_auto_stop_creates_one_event_but_never_applies_plan(db):
    flow,_,initial=initialize(db)
    service=TelemetryService(db)
    result=service.simulate(SensorSimulation(machine_id='M2',scenario='STOP',policy_mode='AUTO_STOP'))
    sensor=next(a for a in result['alerts'] if a['type']=='SENSOR_STOP')
    assert sensor['policy']['status']=='EVENT_CREATED'
    assert flow.repo.current().id==initial['id']
    assert flow.twin()['applied_plan_stale']
    assert db.scalar(select(func.count()).select_from(EventRow))==1
    assert db.scalar(select(func.count()).select_from(VersionRow))==1


def test_rejected_sensor_proposal_keeps_applied_reference(db):
    flow,_,initial=initialize(db)
    result=TelemetryService(db).simulate(SensorSimulation(machine_id='M2',scenario='STOP',policy_mode='AUTO_STOP'))
    event_id=next(a['event_id'] for a in result['alerts'] if a['type']=='SENSOR_STOP')
    proposed=flow.propose(SolveRequest(method='EDD'),event_id)
    flow.decide(proposed['id'],False,'Decision humaine : proposition rejetee')
    assert flow.repo.current().id==initial['id']
    assert flow.repo.event(event_id).status=='ANALYZED'


def test_native_failure_records_failed_attempt_without_replacing_plan(db,monkeypatch):
    import subprocess
    from types import SimpleNamespace
    flow,_,initial=initialize(db)
    monkeypatch.setattr(subprocess,'run',lambda *a,**k:SimpleNamespace(returncode=-1073741819,stdout='',stderr=''))
    proposed=flow.propose(SolveRequest(method='CP-SAT',seconds=1))
    assert proposed['state']=='FAILED' and proposed['plan']['status']=='UNKNOWN'
    assert flow.repo.current().id==initial['id']


def test_idempotence_and_chronology(db):
    flow,factory,_=initialize(db)
    service=TelemetryService(db)
    rows=generate_readings(factory,SensorSimulation(machine_id='M2',scenario='NORMAL'),0)
    request=IngestRequest(readings=rows)
    assert service.ingest(request)['created']==18
    assert service.ingest(request)['duplicates']==18
    bad=rows[0].model_copy(update={'id':'other-reading'})
    with pytest.raises(ConflictError):
        service.ingest(IngestRequest(readings=[bad]))
    assert db.scalar(select(func.count()).select_from(SensorReadingRow))==18


def test_guarded_ingestion_rejects_changed_factory_or_plan(db):
    flow,factory,initial=initialize(db)
    service=TelemetryService(db)
    row=generate_readings(factory,SensorSimulation(machine_id='M2',scenario='NORMAL'),0)[0]
    for revision,plan_id in [(factory.revision+1,initial['id']),(factory.revision,'another-plan')]:
        with pytest.raises(ConflictError):
            service.ingest(IngestRequest(readings=[row],expected_revision=revision,expected_plan_id=plan_id))
    assert db.scalar(select(func.count()).select_from(SensorReadingRow))==0
    assert service.ingest(IngestRequest(readings=[row],expected_revision=factory.revision,
                                        expected_plan_id=initial['id']))['created']==1


def test_bad_timestamps_and_unknown_machines_are_rejected(db):
    flow,factory,_=initialize(db)
    service=TelemetryService(db)
    row=generate_readings(factory,SensorSimulation(machine_id='M2',scenario='NORMAL'),0)[0]
    for bad in [row.model_copy(update={'timestamp':row.timestamp+timedelta(minutes=1)}),row.model_copy(update={'machine_id':'NO_MACHINE'})]:
        with pytest.raises(ValueError):
            service.ingest(IngestRequest(readings=[bad]))
    assert db.scalar(select(func.count()).select_from(SensorReadingRow))==0


def test_manual_import_provenance_remains_distinct_from_simulation(db):
    flow,factory,_=initialize(db)
    service=TelemetryService(db)
    row=generate_readings(factory,SensorSimulation(machine_id='M2',scenario='NORMAL'),0)[0]
    service.ingest(IngestRequest(readings=[row]))
    imported=row.model_copy(update={'id':'imported-reading','source':'IMPORTED'})
    service.ingest(IngestRequest(readings=[imported]))
    status=service.status()
    assert status['source_counts']=={'IMPORTED':1,'SIMULATED':1}
    assert status['hardware_connected'] is False
    assert len(status['streams'])==2


def test_ewma_configuration_cannot_silently_reset_history(db):
    flow,_,_=initialize(db)
    service=TelemetryService(db)
    service.simulate(SensorSimulation(machine_id='M2',scenario='NORMAL'))
    changed=SensorSimulation(machine_id='M2',scenario='NORMAL')
    changed.config.alpha=.5
    with pytest.raises(ConflictError):
        service.simulate(changed)


def test_drift_never_creates_auto_event_even_in_auto_stop_mode(db):
    flow,_,initial=initialize(db)
    result=TelemetryService(db).simulate(SensorSimulation(machine_id='M2',scenario='TEMPERATURE_DRIFT',policy_mode='AUTO_STOP'))
    assert any(a['type']=='EWMA_TEMPERATURE' for a in result['alerts'])
    assert all(a['event_id'] is None for a in result['alerts'])
    assert db.scalar(select(func.count()).select_from(EventRow))==0
    assert flow.repo.current().id==initial['id']


def test_stale_reference_blocks_a_second_sensor_event(db):
    flow,_,_=initialize(db)
    service=TelemetryService(db)
    first=service.simulate(SensorSimulation(machine_id='M2',scenario='STOP',policy_mode='AUTO_STOP'))
    second=service.simulate(SensorSimulation(machine_id='M1',scenario='STOP',policy_mode='AUTO_STOP'))
    alert=next(a for a in second['alerts'] if a['type']=='SENSOR_STOP')
    assert alert['policy']['status']=='DEFERRED'
    assert db.scalar(select(func.count()).select_from(EventRow))==1
    with pytest.raises(ConflictError):
        service.confirm_event(alert['id'])


def test_api_ingestion_rolls_back_a_partially_valid_batch(db):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.database.database import get_session
    flow,factory,_=initialize(db)
    rows=generate_readings(factory,SensorSimulation(machine_id='M2',scenario='NORMAL'),0)
    TelemetryService(db).ingest(IngestRequest(readings=[rows[0]]))
    # The first item is valid/new, the second conflicts with an existing identifier.
    batch=[rows[1],rows[2].model_copy(update={'id':rows[0].id})]
    def transaction():
        with db.begin_nested():
            yield db
    app.dependency_overrides[get_session]=transaction
    try:
        with TestClient(app) as client:
            response=client.post('/api/telemetry/ingest',json=IngestRequest(readings=batch).model_dump(mode='json'))
            assert response.status_code==409,response.text
        assert db.scalar(select(func.count()).select_from(SensorReadingRow))==1
    finally:
        app.dependency_overrides.clear()


def test_complete_api_cp_sat_sensor_event_replan_compare_accept(db):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.database.database import get_session
    Workflow(db).seed()
    app.dependency_overrides[get_session]=lambda:db
    try:
        with TestClient(app) as client:
            first=client.post('/api/schedules/generate',json={'method':'CP-SAT','seconds':2})
            assert first.status_code==201,first.text
            initial=first.json()
            assert initial['plan']['status'] in {'FEASIBLE','OPTIMAL'},initial
            assert client.post(f"/api/schedules/{initial['id']}/accept",json={'comment':'Initial CP-SAT'}).status_code==200
            m2=min((t for t in initial['plan']['tasks'] if t['machine_id']=='M2'),key=lambda t:t['start'])
            result=client.post('/api/telemetry/simulate',json=dict(machine_id='M2',scenario='STOP',start_time=m2['start']+1,
                                                               policy_mode='AUTO_STOP'))
            assert result.status_code==201,result.text
            alert=next(a for a in result.json()['alerts'] if a['type']=='SENSOR_STOP')
            event_id=alert['event_id']
            assert event_id
            proposal=client.post(f'/api/events/{event_id}/replan',json={'method':'CP-SAT','seconds':2}).json()
            assert proposal['state']=='PROPOSED',proposal
            comparison=client.get('/api/schedules/compare',params={'before_id':initial['id'],'after_id':proposal['id']})
            assert comparison.status_code==200 and comparison.json()['changes']
            assert client.get('/api/schedules/current').json()['id']==initial['id']
            assert client.post(f"/api/schedules/{proposal['id']}/accept",json={'comment':'Panne simulee acceptee'}).status_code==200
            assert client.get('/api/schedules/current').json()['id']==proposal['id']
            assert Workflow(db).repo.event(event_id).status=='RESOLVED'
            assert len(client.get('/api/telemetry/readings').json())==18
            status=client.get('/api/telemetry/status').json()
            assert status['source_counts']=={'SIMULATED':18}
            assert status['hardware_connected'] is False
            assert client.get('/api/capabilities').json()['cp_sat']['state']=='VERIFIED'
    finally:
        app.dependency_overrides.clear()
