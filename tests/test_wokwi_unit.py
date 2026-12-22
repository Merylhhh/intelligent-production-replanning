"""Tests sans broker public ni base PostgreSQL pour le contrat Wokwi."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.schemas.telemetry import MonitorConfig, Reading, with_acceleration_amplitude
from app.services.telemetry_service import TelemetryService
from app.services.wokwi import WokwiMetrics, reading_from_metrics
from app.services.wokwi import WokwiListener
from app.monitoring.ewma import evaluate
from app.services.sensor_generator import SensorGenerator


class EmptySession:
    def get(self, model, key):
        return None


def feed(service, previous, config, values, start=0):
    alerts = []
    state = previous
    for index, (temperature, vibration, cycle, running) in enumerate(values, start):
        reading = Reading(id=f"wokwi-unit-{start}-{index}", machine_id="M1", source="WOKWI",
            timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc)+timedelta(minutes=index), time=index,
            temperature_c=temperature, vibration_mm_s=vibration, cycle_time_s=cycle, running=running)
        base = evaluate(reading, config, state)
        result = service._evaluate_wokwi(reading, config, state, base)
        state = result.state
        alerts.extend(result.alerts)
    return state, alerts


@pytest.mark.parametrize(("values", "expected"), [
    ([(65.3, 2.0, 30.1, True)]*3, None),
    ([(88.0, 2.0, 30.1, True)]*3, "temperature"),
    ([(65.0, 8.0, 38.0, True)]*3, "vibration"),
    ([(65.0, 0.0, 0.0, False)]*3, "running"),
])
def test_wokwi_payloads_require_three_consecutive_confirmations(values, expected):
    sample = {"machine":"M1", "temperature":values[-1][0], "vibration":values[-1][1],
              "cycle_time":values[-1][2], "running":values[-1][3]}
    metrics = WokwiMetrics.model_validate(sample)
    assert metrics.machine == "M1"
    service = object.__new__(TelemetryService)
    service.session = EmptySession()
    config = MonitorConfig(target_temperature=65, baseline_sigma=2, warmup=3, consecutive=3,
                           temperature_limit=85)
    state, alerts = feed(service, None, config, values)
    if expected is None:
        assert alerts == []
    else:
        assert len(alerts) == 1
        assert alerts[0]["metric"] == expected
        assert alerts[0]["value"] is not None and alerts[0]["threshold"] is not None
        assert alerts[0]["severity"] in {"HIGH", "CRITICAL"}
    # The first two fault samples cannot latch an alert.
    early_state, early = feed(service, None, config, values[:2])
    assert early == []


def test_wokwi_thermal_ewma_detects_a_continuous_rise():
    service = object.__new__(TelemetryService)
    service.session = EmptySession()
    config = MonitorConfig(target_temperature=65, baseline_sigma=2, warmup=3, consecutive=3,
                           temperature_limit=85)
    _, alerts = feed(service, None, config,
                     [(70,2,30,True),(74,2,30,True),(78,2,30,True),(82,2,30,True),
                      (86,2,30,True),(90,2,30,True),(95,2,30,True)])
    assert any(item["metric"] == "temperature" for item in alerts)


def test_wokwi_recovery_closes_latched_episode():
    service = object.__new__(TelemetryService)
    service.session = EmptySession()
    config = MonitorConfig(target_temperature=65, baseline_sigma=2, warmup=3, consecutive=3,
                           temperature_limit=85)
    state, alerts = feed(service, None, config, [(90,2,30,True)]*3)
    assert len(alerts) == 1 and state["wokwi_faults"]["temperature"]["active"]
    state, recovered = feed(service, state, config, [(65,2,30,True)]*3, start=3)
    assert recovered == [] and not state["wokwi_faults"]["temperature"]["active"]


def test_local_generator_uses_seeded_wokwi_ranges_and_separate_ground_truth():
    first = SensorGenerator(["M1", "M2", "M3", "M4"], seed=42)
    second = SensorGenerator(["M1", "M2", "M3", "M4"], seed=42)
    start = datetime(2026, 12, 20, tzinfo=timezone.utc)
    generated = [first.readings(start + timedelta(seconds=step), 0) for step in range(80)]
    repeated = [second.readings(start + timedelta(seconds=step), 0) for step in range(80)]
    assert [[(r.fault_label, r.temperature_c, r.vibration_mm_s, r.running) for r in tick]
            for tick in generated] == [[(r.fault_label, r.temperature_c, r.vibration_mm_s, r.running)
                                        for r in tick] for tick in repeated]
    all_rows = [reading for tick in generated for reading in tick]
    assert all(reading.source == "GENERATOR" for reading in all_rows)
    assert {reading.fault_label for reading in all_rows} == {"normal", "thermique", "vibration", "arret"}
    assert any(reading.fault_id for reading in all_rows if reading.fault_label != "normal")
    assert all(reading.fault_id is None for reading in all_rows if reading.fault_label == "normal")
    assert all(63 <= reading.temperature_c <= 67 and 1.7 <= reading.vibration_mm_s <= 2.3
               for reading in all_rows if reading.fault_label == "normal")
    assert all(11.5 <= reading.current_a <= 12.5 and 9.6 <= reading.acceleration_z_m_s2 <= 10.0
               for reading in all_rows if reading.fault_label == "normal")
    assert all(reading.pieces_per_min == pytest.approx(60 / reading.cycle_time_s, abs=.001)
               for reading in all_rows if reading.running)
    assert all(reading.pieces_per_min == 0 and reading.current_a < 1 and reading.accel_amplitude < .1
               for reading in all_rows if not reading.running)
    vibrating = [reading for reading in all_rows if reading.fault_label == 'vibration']
    assert vibrating and all(r.accel_amplitude > 3 and r.current_a > 16 and r.pieces_per_min < 1.5
                             for r in vibrating)
    assert not {"fault_label", "fault_id"} & all_rows[0].model_dump(mode="json").keys()


def test_generator_fault_detector_uses_measurements_not_ground_truth():
    service = object.__new__(TelemetryService)
    service.session = EmptySession()
    config = MonitorConfig(target_temperature=65, baseline_sigma=2, warmup=3, consecutive=3,
                           temperature_limit=85)
    state, alerts = None, []
    for index in range(3):
        reading = Reading(id=f"generator-test-{index}", machine_id="M1", source="GENERATOR",
            timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=index), time=0,
            temperature_c=65, vibration_mm_s=8, cycle_time_s=36, running=True,
            fault_label="normal", fault_id="deliberately-misleading")
        base = evaluate(reading, config, state)
        result = service._evaluate_wokwi(reading, config, state, base)
        state = result.state
        alerts.extend(result.alerts)
    assert len(alerts) == 1 and alerts[0]["metric"] == "vibration"
    assert alerts[0]["source"] == "GENERATOR"


def test_wokwi_message_validation_rejects_unknown_fields_and_non_boolean_running():
    with pytest.raises(ValueError):
        WokwiMetrics.model_validate({"machine":"M1", "temperature":65, "vibration":2,
                                     "cycle_time":30, "running":1})
    with pytest.raises(ValueError):
        WokwiMetrics.model_validate({"machine":"M1", "temperature":65, "vibration":2,
                                     "cycle_time":30, "running":True, "fault":"STOP"})


def test_wokwi_new_fields_are_optional_validated_and_mapped_without_zero_filling():
    legacy = WokwiMetrics.model_validate({"machine":"M1","temperature":65,"vibration":2,
        "cycle_time":30,"running":True})
    reading = reading_from_metrics(legacy, "M1", datetime(2026,1,1,tzinfo=timezone.utc), 0)
    assert reading.current_a is None and reading.pieces_per_min is None
    assert reading.acceleration_x_m_s2 is None and reading.accel_amplitude is None
    partial = WokwiMetrics.model_validate({"machine":"M2","temperature":65,"vibration":2,
        "cycle_time":30,"running":True,"accel_x":-0.2,"current":12})
    mapped = reading_from_metrics(partial, "M2", datetime(2026,1,1,tzinfo=timezone.utc), 0)
    assert mapped.acceleration_x_m_s2 == -.2 and mapped.current_a == 12
    assert mapped.acceleration_y_m_s2 is None and mapped.accel_amplitude is None
    full = WokwiMetrics.model_validate({"machine":"M3","temperature":65,"vibration":2,
        "cycle_time":30,"running":True,"accel_x":0.1,"accel_y":-0.2,"accel_z":9.8,
        "current":12.1,"pieces_per_min":2})
    normalized = reading_from_metrics(full, "M3", datetime(2026,1,1,tzinfo=timezone.utc), 0)
    assert normalized.accel_amplitude == pytest.approx((.1**2 + .2**2 + (9.8-9.81)**2) ** .5)
    assert normalized.current_a == 12.1 and normalized.pieces_per_min == 2
    for key, invalid in [("accel_x", "fast"), ("current", -1), ("pieces_per_min", -0.1)]:
        sample = {"machine":"M1","temperature":65,"vibration":2,"cycle_time":30,"running":True,key:invalid}
        with pytest.raises(ValueError):
            WokwiMetrics.model_validate(sample)
    for key, invalid in [("current", "12 A"), ("pieces_per_min", True), ("accel_y", "-0.2")]:
        sample = {"machine":"M1","temperature":65,"vibration":2,"cycle_time":30,"running":True,key:invalid}
        with pytest.raises(ValueError):
            WokwiMetrics.model_validate(sample)


def feed_new_metrics(samples, *, running=True, monkeypatch=None):
    service = object.__new__(TelemetryService)
    service.session = EmptySession()
    config = MonitorConfig(target_temperature=65, baseline_sigma=2, warmup=3, consecutive=3,
                           temperature_limit=85)
    state, alerts = None, []
    start = datetime(2026,1,1,tzinfo=timezone.utc)
    for index, sample in enumerate(samples):
        reading = with_acceleration_amplitude(Reading(id=f"new-metric-{index}",machine_id="M1",
            source="WOKWI",timestamp=start+timedelta(seconds=index),time=0,temperature_c=65,
            vibration_mm_s=2,cycle_time_s=30,running=running, **sample))
        base=evaluate(reading,config,state)
        result=service._evaluate_wokwi(reading,config,state,base)
        state=result.state
        alerts.extend(result.alerts)
    return state,alerts


@pytest.mark.parametrize(("samples","expected"),[
    ([{"current_a":17},{"current_a":18}],"current_high"),
    ([{"current_a":.5},{"current_a":.7}],"current_low"),
    ([{"acceleration_x_m_s2":4,"acceleration_y_m_s2":0,"acceleration_z_m_s2":9.81}]*2,
     "accel_amplitude"),
    ([{"pieces_per_min":1.2},{"pieces_per_min":1.1}],"production_low"),
])
def test_new_metric_alerts_confirm_after_two_samples(samples, expected):
    state, alerts=feed_new_metrics(samples)
    result=next(alert for alert in alerts if alert.get('episode_key')==expected)
    assert sum(alert.get('episode_key')==expected for alert in alerts)==1
    assert result['value'] is not None and result['threshold'] is not None
    assert result['active'] is True and result['source']=='WOKWI'
    assert state['wokwi_faults'][expected]['active'] is True


def test_new_metric_alerts_are_independent_missing_is_not_recovery_and_alert_closes():
    state, alerts=feed_new_metrics([{"current_a":18,"acceleration_x_m_s2":4,
        "acceleration_y_m_s2":0,"acceleration_z_m_s2":9.81}]*2)
    assert {a['episode_key'] for a in alerts}=={'current_high','accel_amplitude'}
    service=object.__new__(TelemetryService)
    service.session=EmptySession()
    config=MonitorConfig(target_temperature=65,baseline_sigma=2,warmup=3,consecutive=3,temperature_limit=85)
    missing=Reading(id='missing',machine_id='M1',source='WOKWI',
        timestamp=datetime(2026,1,1,0,0,3,tzinfo=timezone.utc),time=0,temperature_c=65,
        vibration_mm_s=2,cycle_time_s=30,running=True)
    result=service._evaluate_wokwi(missing,config,state,evaluate(missing,config,state))
    assert result.state['wokwi_faults']['current_high']['active'] is True
    assert result.state['wokwi_faults']['current_high']['clear_count']==0
    state=result.state
    for index in range(3):
        reading=Reading(id=f'clear-{index}',machine_id='M1',source='WOKWI',
            timestamp=datetime(2026,1,1,0,0,4+index,tzinfo=timezone.utc),time=0,temperature_c=65,
            vibration_mm_s=2,cycle_time_s=30,running=True,current_a=12)
        evaluated=service._evaluate_wokwi(reading,config,state,evaluate(reading,config,state))
        state=evaluated.state
    assert state['wokwi_faults']['current_high']['active'] is False


def test_stopped_machine_does_not_raise_low_current_or_low_production_alerts():
    state, alerts=feed_new_metrics([{"current_a":0,"pieces_per_min":0}]*2,running=False)
    assert not any(a.get('episode_key') in {'current_low','production_low'} for a in alerts)


def test_new_metric_threshold_uses_runtime_wokwi_configuration(monkeypatch):
    from copy import deepcopy
    import app.services.wokwi as wokwi
    config=deepcopy(wokwi.load_wokwi_config())
    config['thresholds']['current_high_a']=14.0
    monkeypatch.setattr(wokwi,'load_wokwi_config',lambda:config)
    _,alerts=feed_new_metrics([{'current_a':15.0},{'current_a':15.5}])
    alert=next(item for item in alerts if item.get('episode_key')=='current_high')
    assert alert['threshold']==14.0


def test_acceleration_amplitude_requires_all_axes():
    partial=Reading(machine_id='M1',source='WOKWI',timestamp=datetime.now(timezone.utc),time=0,
        temperature_c=65,acceleration_x_m_s2=2,acceleration_z_m_s2=9.81)
    assert with_acceleration_amplitude(partial).accel_amplitude is None


def test_mqtt_health_counts_received_and_rejected_messages_with_reason():
    listener = WokwiListener()
    listener._on_message(None, None, SimpleNamespace(topic="ipr-mounim-7391/machines/M1/metrics",
        payload=b'{"machine":"M1","temperature":"bad"}'))
    listener._on_message(None, None, SimpleNamespace(topic="ipr-mounim-7391/machines/M9/metrics",
        payload=b'{"machine":"M9","temperature":65,"vibration":2,"cycle_time":30,"running":true}'))

    health = listener.health()
    assert health["messages_received"] == 2
    assert health["messages_ignored"] == health["messages_rejected"] == 2
    assert health["last_message_topic"] == "ipr-mounim-7391/machines/M9/metrics"
    assert health["last_ignored_reason"] == "unknown_machine"
    assert any("temperature" in reason for reason in health["ignored_reasons"])
