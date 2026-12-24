from datetime import timedelta
from copy import deepcopy
import pytest
from sqlalchemy import select,func
from app.models.entities import AlertRow,SensorReadingRow,DetectorStateRow,EventRow,VersionRow,ValidationRow
from app.schemas.telemetry import SensorSimulation,IngestRequest
from app.schemas.domain import SolveRequest,EventInput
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
    proposals = list(db.scalars(select(VersionRow).where(VersionRow.event_id == sensor["event_id"])))
    assert len(proposals) == 2
    assert all(p.state == "PROPOSED" and p.parent_id == initial["id"] for p in proposals)
    assert sum(p.configuration["recommended"] for p in proposals) == 1


def test_generator_source_persists_ground_truth_and_detects_from_measurements(db):
    flow, factory, initial = initialize(db)
    from datetime import datetime, timedelta, timezone
    from app.schemas.telemetry import Reading, MonitorConfig
    start = datetime.now(timezone.utc)
    readings = [Reading(id=f'generator-stop-{index}', machine_id='M2', source='GENERATOR',
        timestamp=start + timedelta(seconds=index), time=factory.now, temperature_c=40,
        vibration_mm_s=0, cycle_time_s=0, running=False,
        fault_label='normal', fault_id='ground-truth-does-not-drive-detection') for index in range(3)]
    result = TelemetryService(db).ingest(IngestRequest(readings=readings,
        config=MonitorConfig(target_temperature=65, baseline_sigma=2, warmup=3, consecutive=3,
                            temperature_limit=85), policy_mode='AUTO_STOP'))
    stored = list(db.scalars(select(SensorReadingRow).where(SensorReadingRow.source=='GENERATOR')))
    alert = next(alert for alert in result['alerts'] if alert['type']=='SENSOR_STOP')
    assert result['created']==3 and len(stored)==3
    assert {row.fault_label for row in stored}=={'normal'}
    assert {row.fault_id for row in stored}=={'ground-truth-does-not-drive-detection'}
    assert alert['source']=='GENERATOR' and alert['policy']['status']=='EVENT_CREATED'
    event=flow.repo.event(alert['event_id'])
    assert event.analysis['source']=='GENERATOR'
    assert flow.repo.current().id==initial['id']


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
    flow,factory,initial=initialize(db)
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


@pytest.mark.parametrize(('samples','kind','metric'),[
    ([(65.2,2.0,30.1,True)]*3,None,None),
    ([(88.0,2.0,30.1,True)]*3,'SENSOR_TEMPERATURE','temperature'),
    ([(65.0,8.0,38.0,True)]*3,'SENSOR_VIBRATION','vibration'),
    ([(65.0,0.0,0.0,False)]*3,'SENSOR_STOP','running'),
])
def test_wokwi_json_metrics_detection_confirms_three_samples(db,samples,kind,metric):
    from datetime import datetime,timedelta,timezone
    from app.schemas.telemetry import Reading,MonitorConfig
    flow,factory,initial=initialize(db)
    service=TelemetryService(db)
    config=MonitorConfig(alpha=.3,target_temperature=65,baseline_sigma=2,limit_sigma=3,
                         warmup=3,consecutive=3,temperature_limit=85)
    result=None
    for index,(temperature,vibration,cycle,running) in enumerate(samples):
        stamp=datetime.now(timezone.utc)+timedelta(seconds=index)
        reading=Reading(id=f'wokwi-test-{kind or "normal"}-{index}',machine_id='M1',source='WOKWI',
            timestamp=stamp,time=factory.now,temperature_c=temperature,vibration_mm_s=vibration,
            cycle_time_s=cycle,running=running)
        result=service.ingest(IngestRequest(readings=[reading],config=config,policy_mode='AUTO_STOP'))
    assert result is not None
    if kind is None:
        assert not result['alerts']
        assert db.scalar(select(func.count()).select_from(EventRow))==0
    else:
        assert len(result['alerts'])==1
        alert=result['alerts'][0]
        assert alert['type']==kind and alert['metric']==metric
        assert alert['value'] is not None and alert['threshold'] is not None
        assert alert['event_id']
        event=flow.repo.event(alert['event_id'])
        assert event.analysis['metric']==metric and event.analysis['severity'] in {'HIGH','CRITICAL'}
        # Sensor detection creates a perturbation event only; the plan is never applied.
        assert flow.repo.current().id==initial['id']


def test_wokwi_alert_closes_after_three_normal_samples(db):
    from datetime import datetime,timedelta,timezone
    from app.schemas.telemetry import Reading,MonitorConfig
    _,factory,_=initialize(db)
    service=TelemetryService(db)
    config=MonitorConfig(target_temperature=65,baseline_sigma=2,warmup=3,consecutive=3,temperature_limit=85)
    values=[(90,2,30,True)]*3+[(65,2,30,True)]*3
    for index,(temperature,vibration,cycle,running) in enumerate(values):
        reading=Reading(id=f'wokwi-recovery-{index}',machine_id='M1',source='WOKWI',
            timestamp=datetime.now(timezone.utc)+timedelta(seconds=index),
            time=factory.now,temperature_c=temperature,vibration_mm_s=vibration,cycle_time_s=cycle,running=running)
        TelemetryService(db).ingest(IngestRequest(readings=[reading],config=config,policy_mode='AUTO_STOP'))
    alerts=list(db.scalars(select(AlertRow).join(SensorReadingRow,AlertRow.reading_id==SensorReadingRow.id)))
    thermal=[a for a in alerts if a.payload['type']=='SENSOR_TEMPERATURE']
    assert len(thermal)==1 and thermal[0].payload['active'] is False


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


def test_new_sensor_event_replaces_the_open_proposals(db):
    flow,_,_=initialize(db)
    service=TelemetryService(db)
    first=service.simulate(SensorSimulation(machine_id='M2',scenario='STOP',policy_mode='AUTO_STOP'))
    second=service.simulate(SensorSimulation(machine_id='M1',scenario='STOP',policy_mode='AUTO_STOP'))
    alert=next(a for a in second['alerts'] if a['type']=='SENSOR_STOP')
    assert alert['policy']['status']=='EVENT_CREATED'
    assert db.scalar(select(func.count()).select_from(EventRow))==2
    previous = next(a["event_id"] for a in first["alerts"] if a["type"] == "SENSOR_STOP")
    for row in db.scalars(select(VersionRow).where(VersionRow.event_id == previous)):
        assert row.state == "SUPERSEDED"
        with pytest.raises(ConflictError):
            flow.decide(row.id, True, "Obsolète")
    report = flow.repo.event(alert["event_id"]).analysis["replanning"]
    assert report["proposals"]
    for key in report["proposals"]:
        row = flow.repo.version(key)
        assert row.state == "PROPOSED"
        assert {b["resource_id"] for b in row.data_snapshot["blocks"]} == {"M1", "M2"}


def test_direct_wokwi_ingests_and_opens_fault_events_with_a_stale_plan(db,monkeypatch):
    from types import SimpleNamespace
    from sqlalchemy.orm import Session
    from app.database import database
    from app.models.entities import SensorReadingRow
    from app.services.wokwi import WokwiListener

    flow=Workflow(db)
    factory=flow.seed()
    initial=flow.propose(SolveRequest(method='EDD'))
    flow.decide(initial['id'],True,'Plan valide pour le test MQTT')
    flow.receive_event(EventInput(type='MACHINE_DOWN',resource_id='M1',time=factory.now,duration=20))
    assert flow.twin()['applied_plan_stale']

    connection=db.connection()
    monkeypatch.setattr(database,'session_factory',lambda:lambda:Session(bind=connection,
        join_transaction_mode='create_savepoint',expire_on_commit=False))
    listener=WokwiListener()
    samples=[
        ('M1',{'temperature':65.0,'vibration':2.0,'cycle_time':30.0,'running':True}),
        ('M2',{'temperature':90.0,'vibration':2.0,'cycle_time':30.0,'running':True}),
        ('M3',{'temperature':65.0,'vibration':8.0,'cycle_time':38.0,'running':True}),
        ('M4',{'temperature':65.0,'vibration':0.0,'cycle_time':0.0,'running':False}),
    ]
    for machine,metrics in samples:
        for _ in range(3):
            payload={'machine':machine,**metrics}
            message=SimpleNamespace(topic=f'ipr-mounim-7391/machines/{machine}/metrics',
                                    payload=__import__('json').dumps(payload).encode())
            listener._on_message(None,None,message)

    assert db.scalar(select(func.count()).select_from(SensorReadingRow))==12
    health=listener.health()
    assert health['messages_received']==12 and health['messages_recorded']==12
    assert health['messages_ignored']==0
    assert db.scalar(select(func.count()).select_from(EventRow))==4
    assert flow.repo.current().id==initial['id']
    assert flow.twin()['applied_plan_stale']


def test_direct_wokwi_records_normal_measurement_without_any_applied_plan(db,monkeypatch):
    from types import SimpleNamespace
    from sqlalchemy.orm import Session
    from app.database import database
    from app.models.entities import SensorReadingRow
    from app.services.wokwi import WokwiListener
    flow=Workflow(db)
    flow.seed()
    connection=db.connection()
    monkeypatch.setattr(database,'session_factory',lambda:lambda:Session(bind=connection,
        join_transaction_mode='create_savepoint',expire_on_commit=False))
    listener=WokwiListener()
    payload={'machine':'M1','temperature':65.3,'vibration':2.0,'cycle_time':30.1,'running':True}
    message=SimpleNamespace(topic='ipr-mounim-7391/machines/M1/metrics',
                            payload=__import__('json').dumps(payload).encode())
    listener._on_message(None,None,message)
    assert db.scalar(select(func.count()).select_from(SensorReadingRow))==1
    assert listener.health()['messages_recorded']==1
    assert flow.repo.current() is None


def test_direct_mqtt_one_second_cycles_confirm_and_clear_each_fault_once(db,monkeypatch):
    import json
    from datetime import datetime,timezone
    from types import SimpleNamespace
    from sqlalchemy.orm import Session
    from app.database import database
    from app.services import wokwi as wokwi_module
    from app.services.wokwi import WokwiListener,load_wokwi_config

    cfg=load_wokwi_config()
    assert cfg['mqtt']['message_interval_seconds']==1
    assert cfg['stream']['ui_refresh_seconds']==2 and cfg['stream']['stale_after_seconds']==5
    assert cfg['thresholds']['confirm_samples']==3 and cfg['thresholds']['clear_samples']==3

    flow,_,initial=initialize(db)
    connection=db.connection()
    monkeypatch.setattr(database,'session_factory',lambda:lambda:Session(bind=connection,
        join_transaction_mode='create_savepoint',expire_on_commit=False))
    clock_start=datetime(2026,12,20,tzinfo=timezone.utc)
    ticks=0
    def fake_now(tz=None):
        nonlocal ticks
        value=clock_start+timedelta(milliseconds=ticks*125)
        ticks+=1
        return value if tz is None else value.astimezone(tz)
    monkeypatch.setattr(wokwi_module,'datetime',SimpleNamespace(now=fake_now))
    listener=WokwiListener()

    def publish_round(phase,index):
        for machine in ('M1','M2','M3','M4'):
            temperature,vibration,cycle,running=65.0,2.0,30.0,True
            if phase=='fault' and machine=='M1':
                temperature=65.0+3.5*(index+1)
            elif phase=='fault' and machine=='M2':
                vibration,cycle=8.0,38.0
            elif phase=='fault' and machine=='M3':
                vibration,cycle,running=0.0,0.0,False
            payload={'machine':machine,'temperature':temperature,'vibration':vibration,
                     'cycle_time':cycle,'running':running}
            listener._on_message(None,None,SimpleNamespace(
                topic=f'ipr-mounim-7391/machines/{machine}/metrics',
                payload=json.dumps(payload).encode()))

    for phase,duration in [('normal',5),('fault',10),('normal',5)]:
        for second in range(duration):
            publish_round(phase,second)

    readings=list(db.scalars(select(SensorReadingRow).where(SensorReadingRow.source=='WOKWI')))
    assert len(readings)==80
    for machine in ('M1','M2','M3','M4'):
        rows=sorted((r for r in readings if r.machine_id==machine),key=lambda r:r.observed_at)
        assert len(rows)==20
        gaps=[(right.observed_at-left.observed_at).total_seconds() for left,right in zip(rows,rows[1:])]
        assert all(abs(gap-1.0)<0.00001 for gap in gaps)

    alerts=list(db.scalars(select(AlertRow).join(SensorReadingRow,AlertRow.reading_id==SensorReadingRow.id)
        .where(SensorReadingRow.source=='WOKWI')))
    assert len(alerts)==3
    assert {row.payload['metric'] for row in alerts}=={'temperature','vibration','running'}
    assert all(row.payload['active'] is False and row.event_id for row in alerts)
    assert db.scalar(select(func.count()).select_from(EventRow))==3
    assert flow.repo.current().id==initial['id'] and flow.twin()['applied_plan_stale']
    health=listener.health()
    assert health['messages_received']==health['messages_recorded']==80
    assert health['messages_ignored']==0

    m4_rows=list(db.scalars(select(SensorReadingRow).where(SensorReadingRow.machine_id=='M4',
        SensorReadingRow.source=='WOKWI')))
    for row in m4_rows:
        row.recorded_at=datetime.now(timezone.utc)-timedelta(seconds=5.1)
    db.flush()
    stale_status=TelemetryService(db).status()
    assert next(machine for machine in stale_status['wokwi_machines'] if machine['machine_id']=='M4')['status']=='NO_DATA'
    for row in m4_rows:
        row.recorded_at=datetime.now(timezone.utc)-timedelta(seconds=4.9)
    db.flush()
    fresh_status=TelemetryService(db).status()
    assert next(machine for machine in fresh_status['wokwi_machines'] if machine['machine_id']=='M4')['status']=='NORMAL'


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


def test_wokwi_connection_is_not_physical_hardware(db, monkeypatch):
    from app.services.wokwi import listener
    monkeypatch.setattr(listener, 'connected', True)
    status = TelemetryService(db).status()
    assert status['wokwi_connected'] is True
    assert status['hardware_connected'] is False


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
