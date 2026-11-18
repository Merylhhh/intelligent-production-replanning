from datetime import datetime,timedelta,timezone
import math
import pytest
from app.schemas.telemetry import Reading,MonitorConfig,SensorSimulation
from app.schemas.domain import SolveRequest
from app.services.data_service import synthetic_factory
from app.services.sensor_simulation import generate_readings
from app.services.scheduling_service import generate
from app.monitoring.ewma import evaluate
from app.monitoring.policy import assess


def reading(value=60.,minute=0,**kwargs):
    return Reading(machine_id='M2',source='SIMULATED',timestamp=datetime(2026,1,5,7,tzinfo=timezone.utc)+timedelta(minutes=minute),
                   time=minute,temperature_c=value,vibration_mm_s=2,current_a=8,running=True,**kwargs)


def test_ewma_first_value_and_transient_limit():
    result = evaluate(reading(62),MonitorConfig())
    assert result.analysis['ewma']==pytest.approx(60.6)
    assert result.analysis['upper']==pytest.approx(60.9)
    assert result.analysis['lower']==pytest.approx(59.1)
    assert result.analysis['warmup']
    assert not result.alerts


def test_ewma_drift_alert_once_then_rearm():
    state,alerts = None,[]
    config = MonitorConfig()
    for i,value in enumerate([60.]*6+[67.]*10):
        result = evaluate(reading(value,i),config,state)
        state = result.state
        alerts += result.alerts
    ewma = [a for a in alerts if a['type']=='EWMA_TEMPERATURE']
    assert len(ewma)==1
    assert ewma[0]['evidence']['consecutive']==2
    assert ewma[0]['evidence']['ewma']>ewma[0]['evidence']['upper']
    for i in range(16,40):
        state = evaluate(reading(60,i),config,state).state
    assert not state['ewma_active']
    raised = []
    for i in range(40,50):
        result = evaluate(reading(67,i),config,state)
        state = result.state
        raised += result.alerts
    assert len([a for a in raised if a['type']=='EWMA_TEMPERATURE'])==1


def test_stop_rule_is_edge_triggered():
    first = reading().model_copy(update={'running':False,'current_a':0.})
    result = evaluate(first,MonitorConfig())
    assert [a['type'] for a in result.alerts]==['SENSOR_STOP']
    assert not evaluate(first,MonitorConfig(),result.state).alerts


def test_all_warmup_samples_are_excluded_from_statistical_alerts():
    config=MonitorConfig(warmup=5,consecutive=1)
    state=None
    for i in range(5):
        result=evaluate(reading(70,i),config,state)
        state=result.state
        assert result.analysis['warmup'] and not result.alerts
    result=evaluate(reading(70,5),config,state)
    assert not result.analysis['warmup']
    assert any(a['type']=='EWMA_TEMPERATURE' for a in result.alerts)


@pytest.mark.parametrize('value',[float('nan'),float('inf'),501,-51])
def test_bad_sensor_values_rejected(value):
    with pytest.raises(ValueError):
        reading(value)


def test_timestamp_requires_timezone():
    data = reading().model_dump()
    data['timestamp'] = '2026-01-05T08:00:00'
    with pytest.raises(ValueError):
        Reading.model_validate(data)


def test_live_source_is_not_claimed():
    data = reading().model_dump()
    data['source'] = 'LIVE'
    with pytest.raises(ValueError):
        Reading.model_validate(data)


def test_incoherent_monitoring_reference_is_rejected():
    with pytest.raises(ValueError):
        MonitorConfig(target_temperature=90,temperature_limit=80)


def test_generator_reproducible_and_drift_detected():
    factory = synthetic_factory()
    request = SensorSimulation(machine_id='M2')
    rows = generate_readings(factory,request,0)
    assert rows==generate_readings(factory,request,0)
    state,alerts = None,[]
    for row in rows:
        result = evaluate(row,request.config,state)
        state=result.state
        alerts.extend(result.alerts)
    assert any(a['type']=='EWMA_TEMPERATURE' for a in alerts)
    assert all(r.source=='SIMULATED' for r in rows)


def test_normal_generator_has_no_false_alerts():
    factory = synthetic_factory()
    request = SensorSimulation(machine_id='M2',scenario='NORMAL',count=100)
    state = None
    for row in generate_readings(factory,request,0):
        result = evaluate(row,request.config,state)
        assert not result.alerts
        state = result.state


def test_short_stop_sequence_still_contains_an_actual_stop():
    request=SensorSimulation(machine_id='M2',scenario='STOP',count=5)
    rows=generate_readings(synthetic_factory(),request,0)
    assert rows[-1].running is False and rows[-1].current_a==0
    result=evaluate(rows[-1],request.config)
    assert any(a['type']=='SENSOR_STOP' for a in result.alerts)


@pytest.mark.parametrize('kind,automatic',[('SENSOR_STOP',True),('EWMA_TEMPERATURE',False),('SENSOR_TEMPERATURE',False)])
def test_policy_preserves_human_control_for_drift(kind,automatic):
    factory=synthetic_factory()
    plan=generate(factory,SolveRequest(method='EDD'))
    task=next(t for t in plan.tasks if t.machine_id=='M2')
    alert={'type':kind,'resource_id':'M2','time':task.start+1}
    decision=assess(alert,factory,plan,MonitorConfig(),reference_stale=False)
    assert decision['requires_replanning']
    assert decision['automatic_allowed'] is automatic
    assert decision['event_type']==('MACHINE_DOWN' if automatic else 'MACHINE_DELAY')


def test_policy_defers_stale_and_historical_alerts():
    factory=synthetic_factory()
    alert={'type':'SENSOR_STOP','resource_id':'M2','time':50}
    assert assess(alert,factory,None,MonitorConfig(),reference_stale=True)['status']=='DEFERRED'
    factory.now=60
    assert assess(alert,factory,None,MonitorConfig(),reference_stale=False)['status']=='HISTORICAL'


def test_policy_does_not_automatically_replan_without_overlap():
    factory=synthetic_factory()
    plan=generate(factory,SolveRequest(method='EDD'))
    decision=assess({'type':'SENSOR_STOP','resource_id':'M2','time':1000},factory,plan,MonitorConfig(),reference_stale=False)
    assert decision['status']=='NO_IMPACT'
    assert not decision['requires_replanning'] and not decision['automatic_allowed']
