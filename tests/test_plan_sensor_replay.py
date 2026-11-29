import json
from dataclasses import replace

import httpx
import pytest

from app.monitoring.policy import assess
from app.schemas.domain import Block, Plan, Task, Window
from app.schemas.telemetry import MonitorConfig
from app.services.data_service import synthetic_factory
from app.simulation.plan_sensor_replay import MACHINES, activity_at, replay, replay_diagram, scenario_yaml
from scripts.run_plan_driven_wokwi import capture, check_api_version


def test_api_preflight_checks_schema_at_root_and_rejects_old_backend():
    def api_with(fields):
        def handler(request):
            assert request.url.path == '/openapi.json'
            return httpx.Response(200, json={'components': {'schemas': {'IngestRequest': {'properties': fields}}}})
        return httpx.Client(base_url='http://local/api/', transport=httpx.MockTransport(handler))
    with api_with({'expected_revision': {}, 'expected_plan_id': {}}) as api:
        check_api_version(api)
    with api_with({'readings': {}}) as api:
        with pytest.raises(ValueError, match='API ancienne'):
            check_api_version(api)


@pytest.fixture
def context():
    factory = synthetic_factory()
    mold = factory.molds[0].id
    task = Task(operation_id='OP-DEMO', order_id=factory.orders[0].id, machine_id='M1', mold_id=mold,
                start=10, end=20, duration=8, setup=0, pauses=[Window(start=14, end=16)])
    factory.blocks.extend([Block(resource_type='machine', resource_id='M1', start=12, end=14),
                           Block(resource_type='mold', resource_id=mold, start=16, end=17)])
    return factory, Plan(status='FEASIBLE', method='EDD', tasks=[task])


def test_activity_respects_task_outage_pause_mold_and_calendar(context):
    factory, plan = context
    assert activity_at(factory, plan, 'M1', 9)[0] == 'IDLE'
    assert activity_at(factory, plan, 'M1', 10) == ('PRODUCING', 'OP-DEMO')
    assert activity_at(factory, plan, 'M1', 12)[0] == 'DOWN'
    assert activity_at(factory, plan, 'M1', 14)[0] == 'PAUSED'
    assert activity_at(factory, plan, 'M1', 16)[0] == 'PAUSED'
    assert activity_at(factory, plan, 'M1', 17)[0] == 'PRODUCING'
    assert activity_at(factory, plan, 'M1', 20)[0] == 'IDLE'
    assert activity_at(factory, plan, 'M1', 720)[0] == 'CLOSED'


def test_replay_is_synthetic_bounded_and_does_not_mutate(context):
    factory, plan = context
    original = factory.model_dump_json()
    points = replay(factory, plan, 9, 10)
    assert factory.model_dump_json() == original
    assert len(points) == 40
    m1 = {p.minute: p for p in points if p.machine_id == 'M1'}
    assert m1[9].running is None and m1[10].running is True
    assert m1[12].running is False and m1[14].running is None
    assert m1[10].temperature_c > m1[9].temperature_c
    assert m1[12].temperature_c < m1[11].temperature_c
    with pytest.raises(ValueError):
        replay(factory, plan, factory.horizon, 2)
    with pytest.raises(ValueError):
        replay(factory.model_copy(update={'synthetic': False}), plan, 9, 1)


def test_replay_keeps_operating_time_from_before_the_factory_clock(context):
    factory, plan = context
    uninterrupted = factory.model_copy(update={'now': 12, 'blocks': []}, deep=True)
    uninterrupted_plan = plan.model_copy(update={'tasks': [plan.tasks[0].model_copy(update={'pauses': []})]}, deep=True)
    at_clock = next(p for p in replay(uninterrupted, uninterrupted_plan, 12, 1) if p.machine_id == 'M1')
    earlier = next(p for p in replay(uninterrupted.model_copy(update={'now': 10}), uninterrupted_plan, 10, 1) if p.machine_id == 'M1')
    assert at_clock.temperature_c > earlier.temperature_c


def test_scenario_holds_inputs_until_each_sample(context):
    factory, plan = context
    points = replay(factory, plan, 10, 3)
    yaml = scenario_yaml(points)
    assert yaml.count('  - write-serial: [83]') == 1
    assert yaml.index('part-id: temp1') < yaml.index('write-serial') < yaml.index('SAMPLE_END:0')
    assert yaml.index('SAMPLE_END:0') < yaml.index('SAMPLE_END:1') < yaml.index('SAMPLE_END:2')
    assert 'part-id: stop1, name: pressed, value: 1' in yaml
    assert 'part-id: known2, name: pressed, value: 0' in yaml
    with pytest.raises(ValueError):
        scenario_yaml([replace(points[0], machine_id='M2'), *points[1:4]])


def test_replay_diagram_keeps_original_and_adds_automatable_status_buttons():
    from pathlib import Path
    original = json.loads((Path(__file__).parents[1] / 'wokwi/four_machines/diagram.json').read_text(encoding='utf-8'))
    derived = replay_diagram(original)
    assert any(p['id'] == 'switch1' for p in original['parts'])
    assert all(any(p['id'] == f'known{i}' and p['type'] == 'wokwi-pushbutton' for p in derived['parts']) for i in range(1, 5))
    assert all(any(p['id'] == f'stop{i}' and p['type'] == 'wokwi-pushbutton' for p in derived['parts']) for i in range(1, 5))


def test_existing_outage_cannot_generate_duplicate_stop_event(context):
    factory, plan = context
    alert = {'type': 'SENSOR_STOP', 'resource_id': 'M1', 'time': 12}
    result = assess(alert, factory, plan, MonitorConfig(), reference_stale=False)
    assert result['status'] == 'ALREADY_COVERED' and not result['automatic_allowed']


def test_capture_rejects_stale_or_changed_plan(context):
    factory, plan = context
    twin = {**factory.model_dump(mode='json'), 'applied_version_id': 'version-1', 'applied_plan_stale': False}
    current = {'id': 'version-1', 'state': 'ACCEPTED', 'basis_revision': factory.revision,
               'stale': False, 'plan': plan.model_dump(mode='json')}
    def make_api(twin_data, current_data):
        def handler(request):
            values = {'/twin': twin_data, '/schedules/current': current_data, '/telemetry/status': {'streams': []}}
            return httpx.Response(200, json=values[request.url.path])
        return httpx.Client(transport=httpx.MockTransport(handler), base_url='http://local/')
    with make_api(twin, current) as api:
        _, _, start, points = capture(api, 2)
        assert start == factory.now and len(points) == len(MACHINES) * 2
    with make_api({**twin, 'applied_plan_stale': True}, current) as api:
        with pytest.raises(ValueError, match='obsolete'):
            capture(api, 2)
    with make_api(twin, {**current, 'id': 'other'}) as api:
        with pytest.raises(ValueError, match='planning accepte'):
            capture(api, 2)
