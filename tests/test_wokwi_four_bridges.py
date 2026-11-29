import pytest
from scripts.wokwi_four_bridges import topics
from scripts.wokwi_mqtt_bridge import indexed_sample, reading_payload


def test_four_exact_topics_map_to_distinct_machines():
    assert topics('ipr-demo/test/') == {
        'M1': 'ipr-demo/test/M1', 'M2': 'ipr-demo/test/M2',
        'M3': 'ipr-demo/test/M3', 'M4': 'ipr-demo/test/M4'}


@pytest.mark.parametrize('prefix', ['', '/', 'demo/+', 'demo/#'])
def test_reject_invalid_prefix(prefix):
    with pytest.raises(ValueError):
        topics(prefix)


def test_machine_samples_share_an_indexed_simulated_minute():
    twin = {'origin': '2026-01-05T08:00:00+01:00', 'horizon': 2880}
    for machine in ('M1', 'M2', 'M3', 'M4'):
        minute, raw = indexed_sample(b'{"sample_index":2,"temperature_c":60}', 50)
        reading = reading_payload(raw, machine, twin, minute, machine)['readings'][0]
        assert reading['time'] == 52 and reading['timestamp'] == '2026-01-05T08:52:00+01:00'


@pytest.mark.parametrize('raw', [b'{}', b'{"sample_index":true}', b'{"sample_index":-1}'])
def test_reject_invalid_sample_index(raw):
    with pytest.raises(ValueError):
        indexed_sample(raw, 0)
