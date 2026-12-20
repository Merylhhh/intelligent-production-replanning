from datetime import datetime
import json
import pytest

from app.monitoring.ewma import evaluate
from app.schemas.telemetry import MonitorConfig, Reading
from scripts.wokwi_mqtt_bridge import next_minute, reading_payload


TWIN = {'origin': '2026-01-05T08:00:00+01:00', 'now': 10, 'horizon': 2880}


def test_temperature_only_is_ingested_without_fabricated_values():
    payload = reading_payload(b'{"temperature_c":85}', 'M2', TWIN, 50, 'test-50')
    reading = Reading.model_validate(payload['readings'][0])
    assert reading.timestamp == datetime.fromisoformat('2026-01-05T08:50:00+01:00')
    assert reading.current_a is None and reading.vibration_mm_s is None and reading.running is None
    result = evaluate(reading, MonitorConfig())
    assert [a['type'] for a in result.alerts] == ['SENSOR_TEMPERATURE']
    assert payload['policy_mode'] == 'AUTO_STOP'


def test_unknown_running_does_not_rearm_stop_detection():
    values = reading_payload(b'{"temperature_c":60}', 'M2', TWIN, 50, 'test-50')['readings'][0]
    stopped = Reading.model_validate({**values, 'running': False})
    state = evaluate(stopped, MonitorConfig()).state
    state = evaluate(Reading.model_validate(values), MonitorConfig(), state).state
    assert state['stopped'] is True
    assert not any(a['type'] == 'SENSOR_STOP' for a in evaluate(stopped, MonitorConfig(), state).alerts)


@pytest.mark.parametrize('raw', [b'{"temperature_c":true}', b'{"temperature_c":126}',
                                   b'{"temperature_c":NaN}', b'{"temperature_c":60,"running":1}',
                                   b'{"temperature_c":60,"current_a":-1}', b'{"temperature_c":60,"other":1}', b'{}'])
def test_reject_invalid_or_unexpected_messages(raw):
    with pytest.raises((ValueError, json.JSONDecodeError)):
        reading_payload(raw, 'M2', TWIN, 50, 'test-50')


def test_resume_uses_last_import_and_current_factory_clock():
    status = {'streams': [{'machine_id': 'M2', 'source': 'IMPORTED',
                           'last_timestamp': '2026-01-05T08:50:00+01:00'}]}
    assert next_minute(TWIN, status, 'M2') == 51
    assert next_minute({**TWIN, 'now': 60}, status, 'M2') == 60
    with pytest.raises(ValueError):
        reading_payload(b'{"temperature_c":60}', 'M2', TWIN, 2881, 'test')


def test_optional_simulated_metrics_reach_sensor_contract():
    payload = reading_payload(b'{"temperature_c":61,"vibration_mm_s":2.5,"current_a":8,"running":true}',
                              'M2', TWIN, 50, 'test-50')
    reading = Reading.model_validate(payload['readings'][0])
    assert reading.vibration_mm_s == 2.5 and reading.current_a == 8 and reading.running is True
    assert payload['policy_mode'] == 'AUTO_STOP'


@pytest.mark.parametrize('qty,cycle', [(0, None), (2, 45.04)])
def test_cycle_metrics_round_trip(qty, cycle):
    raw = json.dumps(dict(temperature_c=60, produced_quantity=qty, cycle_time_s=cycle)).encode()
    payload = reading_payload(raw, 'M1', TWIN, 12, 'cycle')
    reading = Reading.model_validate(payload['readings'][0])
    assert (reading.produced_quantity, reading.cycle_time_s) == (qty, cycle)


@pytest.mark.parametrize('qty,cycle,running', [
    (-1, None, True), (True, 1, True), (1.2, 4, True), (0, 12, True),
    (1, 0, True), (1, float('nan'), True), (1, 12, False), (1, True, True)])
def test_invalid_cycle_metrics_rejected_by_both_layers(qty, cycle, running):
    values = dict(temperature_c=60, produced_quantity=qty, cycle_time_s=cycle, running=running)
    with pytest.raises(ValueError):
        reading_payload(json.dumps(values).encode(), 'M2', TWIN, 12, 'bad-cycle')
    with pytest.raises(ValueError):
        Reading(machine_id='M2', source='IMPORTED', timestamp=TWIN['origin'], time=0, **values)


def test_sensor_acceleration_and_state_are_preserved():
    payload = reading_payload(b'{"temperature_c":60,"acceleration_x_m_s2":1.2,"acceleration_y_m_s2":0,"acceleration_z_m_s2":9.81,"running":false}',
                              'M2', TWIN, 12, 'test-12')
    reading = Reading.model_validate(payload['readings'][0])
    assert reading.acceleration_x_m_s2 == 1.2 and reading.acceleration_z_m_s2 == 9.81
    assert reading.vibration_mm_s is None and reading.current_a is None
    assert any(a['type'] == 'SENSOR_STOP' for a in evaluate(reading, MonitorConfig()).alerts)
    with pytest.raises(ValueError):
        reading_payload(b'{"temperature_c":60,"acceleration_x_m_s2":201}', 'M2', TWIN, 13, 'test-13')
