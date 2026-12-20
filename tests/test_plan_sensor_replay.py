import argparse
import json
from dataclasses import replace
from datetime import datetime, timedelta
from io import StringIO
from unittest.mock import Mock

import httpx
import pytest

from app.monitoring.ewma import evaluate
from app.monitoring.policy import assess
from app.schemas.domain import Block, Plan, Task, Window
from app.schemas.telemetry import MonitorConfig, Reading
from app.services.data_service import synthetic_factory
from app.simulation.plan_sensor_replay import (
    MACHINES, PROFILES, Fault, activity_at, replay, replay_diagram, scenario_yaml,
)
from scripts.run_plan_driven_wokwi import (
    add_replay_arguments, capture, check_api_version, parse_faults, verify_samples,
)


def test_api_preflight_checks_schema_at_root_and_rejects_old_backend():
    def api_with(fields, metrics=True):
        def handler(request):
            assert request.url.path == '/openapi.json'
            reading = {'cycle_time_s': {}, 'produced_quantity': {}} if metrics else {}
            return httpx.Response(200, json={'components': {'schemas': {
                'IngestRequest': {'properties': fields}, 'Reading': {'properties': reading}}}})
        return httpx.Client(base_url='http://local/api/', transport=httpx.MockTransport(handler))
    with api_with({'expected_revision': {}, 'expected_plan_id': {}}) as api:
        check_api_version(api)
        with pytest.raises(ValueError, match='API ancienne'):
            check_api_version(api, require_stop_review=True)
    with api_with({'readings': {}}) as api:
        with pytest.raises(ValueError, match='API ancienne'):
            check_api_version(api)
    with api_with({'expected_revision': {}, 'expected_plan_id': {}}, metrics=False) as api:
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


@pytest.fixture
def presses():
    factory = synthetic_factory()
    tasks = []
    for machine, order in zip(MACHINES, factory.orders):
        product = next(p for p in factory.products if p.id == order.product_id)
        tasks.append(Task(operation_id='OP-' + order.id, order_id=order.id, machine_id=machine,
                          mold_id=product.mold_id, start=0, end=60, duration=60, setup=product.setup))
    return factory, Plan(status='FEASIBLE', method='EDD', tasks=tasks)


def test_normal_press_profiles_and_reproducible_noise(presses):
    factory, plan = presses
    points = replay(factory, plan, 0, 50)
    assert points == replay(factory, plan, 0, 50)
    assert points[4*23:] == replay(factory, plan, 23, 27)
    assert len({p.heating for p in PROFILES.values()}) == 4
    assert len({p.cooling for p in PROFILES.values()}) == 4
    assert len({round(p.temperature_c * 16) for p in points[-4:]}) == 4
    assert len({round(p.acceleration_x_g * 9.807, 3) for p in points[-4:]}) == 4
    assert all(p.running and p.fault is None and 58 < p.temperature_c < 62 for p in points)
    changed = replay(factory, plan, 0, 50, seed=99)
    assert changed != points
    for a, b in zip(points, changed):
        assert a.load == b.load and a.phase == b.phase
        assert abs(a.temperature_c - b.temperature_c) <= .141
        assert .89 < a.acceleration_x_g / b.acceleration_x_g < 1.12


def test_load_depends_on_setup_batch_cycle_and_machine_speed(presses):
    factory, plan = presses
    def snapshot():
        return replay(factory, plan, 35, 1)[0]
    first = replay(factory, plan, 0, 1)[0]
    normal = snapshot()
    assert first.phase == 'SETUP' and normal.phase == 'PRODUCING'
    assert first.load < normal.load and first.acceleration_x_g < normal.acceleration_x_g
    factory.orders[0].quantity = 750
    larger = snapshot()
    factory.orders[0].product_id = 'P4'
    longer_cycle = snapshot()
    factory.machines[0].speed = 1.25
    faster = snapshot()
    assert longer_cycle.product_id == 'P4'
    for lower, higher in zip([normal, larger, longer_cycle], [larger, longer_cycle, faster]):
        assert lower.load < higher.load
        assert lower.temperature_c < higher.temperature_c
        assert lower.acceleration_x_g < higher.acceleration_x_g


def test_independent_faults_cross_sessions_and_recover(presses):
    factory, plan = presses
    original = factory.model_dump_json(), plan.model_dump_json()
    normal = replay(factory, plan, 20, 6)
    points = replay(factory, plan, 20, 6, limits={'M2': 92.},
                    faults=(Fault('M2', 'OVERHEAT', 1, 3), Fault('M3', 'FAILURE', 2, 1)))
    assert original == (factory.model_dump_json(), plan.model_dump_json())
    assert all(a == b for a, b in zip(normal, points) if a.machine_id in ('M1', 'M4'))
    m2, m3 = points[1::4], points[2::4]
    assert m2[0] == normal[1] and all(p.running for p in m2)
    assert m2[0].temperature_c < m2[1].temperature_c < 92 <= m2[2].temperature_c
    assert m2[3].temperature_c > m2[4].temperature_c > m2[5].temperature_c
    assert m3[2].running is False and m3[2].acceleration_x_g == 0 and m3[2].load == 0
    assert m3[2].activity == 'PRODUCING' and m3[2].phase == 'DOWN'
    assert m3[1].running and m3[3].running and m3[3].fault is None
    assert m3[2].temperature_c < m3[1].temperature_c
    second = scenario_yaml(points[8:16])
    assert 'part-id: stop3, name: pressed, value: 1' in second
    assert 'part-id: stop3, name: pressed, value: 0' in second
    assert 'SAMPLE_END:0' in second and 'SAMPLE_END:2' not in second


def test_faults_respect_recorded_downtime_and_ranges(context):
    factory, plan = context
    points = replay(factory, plan, 10, 6, faults=(Fault('M1', 'OVERHEAT'),))
    assert [p.fault for p in points[::4]] == ['OVERHEAT', 'OVERHEAT', None, None, None, None]
    assert points[8].running is False and points[16].running is None
    with pytest.raises(ValueError, match='aucune activite'):
        replay(factory, plan, 12, 2, faults=(Fault('M1', 'FAILURE'),))
    with pytest.raises(ValueError, match='seuil'):
        replay(factory, plan, 10, 2, limits={'M1': 160}, faults=(Fault('M1', 'OVERHEAT'),))
    with pytest.raises(ValueError, match='hors plage'):
        replay(factory, plan, 10, 2, baselines={'M1': 140})


def test_fault_cli_and_validation():
    parser = argparse.ArgumentParser()
    add_replay_arguments(parser, default_minutes=4)
    assert parse_faults(parser, parser.parse_args([])) == ()
    args = parser.parse_args(['--overheat', 'm2', '--failure', 'M4:2:1', '--failure', 'M1:3'])
    assert parse_faults(parser, args) == (Fault('M2', 'OVERHEAT'), Fault('M4', 'FAILURE', 1, 1),
                                         Fault('M1', 'FAILURE', 2))
    for spec in ['M0', 'M2:0', 'M3:5', 'M3:1:0', 'M4:2:4', 'M2:bad', 'M1:1:1:1', 'M3:1']:
        with pytest.raises(SystemExit):
            parse_faults(parser, parser.parse_args(['--failure', spec, '--overheat', 'M3:3:2']))


def test_verification_checks_wokwi_values_not_only_row_count(presses):
    points = replay(*presses, 0, 1)
    rows = {p.machine_id: dict(id='wokwi-test', source='IMPORTED', time=p.minute, running=p.running,
                               temperature_c=round(p.temperature_c * 16) / 16,
                               acceleration_x_m_s2=round(p.acceleration_x_g * 9.807, 3),
                               acceleration_y_m_s2=round(p.acceleration_y_g * 9.807, 3),
                               acceleration_z_m_s2=round(p.acceleration_z_g * 9.807, 3),
                               current_a=p.current_a, vibration_mm_s=p.vibration_mm_s,
                               cycle_time_s=None, produced_quantity=0) for p in points}
    def handler(request):
        return httpx.Response(200, json=[rows[request.url.params['machine_id']]])
    with httpx.Client(base_url='http://local/', transport=httpx.MockTransport(handler)) as api:
        assert verify_samples(api, points) == []
        rows['M4']['produced_quantity'] = 1
        with pytest.raises(ValueError, match='produced_quantity'):
            verify_samples(api, points)
        rows['M4']['produced_quantity'] = 0
        rows['M1']['id'] = 'manual'
        assert verify_samples(api, points) == [('M1', 0)]
        rows['M3']['running'] = False
        with pytest.raises(ValueError, match='M3'):
            verify_samples(api, points)


def test_cycle_counter_handles_setup_partial_cycles_and_stops(presses):
    factory, plan = presses
    plan.tasks[0].setup = 1
    factory.products[0].minutes_per_unit = 1.5
    factory.orders[0].quantity = 2
    points = replay(factory, plan, 0, 7, faults=(Fault('M1', 'FAILURE', 2, 1),))
    m1 = points[::4]
    assert [len(p.cycle_pulses_ms) for p in m1] == [0, 0, 0, 1, 1, 0, 0]
    assert sum(sum(p.cycle_pulses_ms) for p in m1) == 180 * 25
    assert m1[2].current_a == m1[2].vibration_mm_s == 0
    assert m1[0].current_a > 0 and m1[3].current_a > m1[0].current_a
    assert m1[3].vibration_mm_s > 0 and m1[3].acceleration_y_g and m1[3].acceleration_z_g > 1
    yaml = scenario_yaml(points)
    assert yaml.count('part-id: cycle1, name: pressed, value: 1') == 2
    assert yaml.count('part-id: current1, name: position') == 7


def test_complete_planned_lots_produce_exactly_order_quantity():
    from app.services.scheduling_service import generate
    from app.schemas.domain import SolveRequest
    factory = synthetic_factory()
    plan = generate(factory, SolveRequest(method='EDD'))
    points = replay(factory, plan, 0, max(t.end for t in plan.tasks))
    for task in plan.tasks:
        lot = [p for p in points if p.operation_id == task.operation_id]
        assert sum(len(p.cycle_pulses_ms) for p in lot) == next(
            o.quantity for o in factory.orders if o.id == task.order_id)
        assert all(not p.cycle_pulses_ms for p in lot if p.phase == 'SETUP')
    assert any(len(p.cycle_pulses_ms) > 1 for p in points)


def test_default_monitor_accepts_normal_cycles_and_detects_only_requested_faults(presses):
    factory, plan = presses
    def alerts(points):
        states, events = {}, []
        for point in points:
            mid = point.machine_id
            reading = Reading(machine_id=mid, source='IMPORTED', time=point.minute, running=point.running,
                              timestamp=datetime.fromisoformat(factory.origin) + timedelta(minutes=point.minute),
                              temperature_c=round(point.temperature_c * 16) / 16)
            evaluation = evaluate(reading, MonitorConfig(), states.get(mid))
            states[mid] = evaluation.state
            events.extend((a['resource_id'], a['type']) for a in evaluation.alerts)
        return events

    assert alerts(replay(factory, plan, 0, 180)) == []  # includes a long standby
    faults = (Fault('M2', 'OVERHEAT'), Fault('M3', 'FAILURE', 1, 1))
    assert alerts(replay(factory, plan, 0, 3, faults=faults)) == [
        ('M2', 'SENSOR_TEMPERATURE'), ('M3', 'SENSOR_STOP')]


@pytest.mark.parametrize('log,expected', [
    ('API Error: Connection to transport closed unexpectedly: code 1006', 2),
    ('Starting simulation...\ntransport closed unexpectedly: code 1006', 1),
    ('API Error: Connection timed out after 5 minutes', 1),
])
def test_only_retry_a_dropped_handshake(monkeypatch, log, expected):
    import scripts.run_plan_driven_wokwi as runner
    monkeypatch.setattr(runner, 'check_snapshot', Mock())
    monkeypatch.setattr(runner.time, 'sleep', Mock())
    first = Mock(stdout=StringIO(log), returncode=1)
    second = Mock(stdout=StringIO('Scenario completed successfully'), returncode=0)
    popen = Mock(side_effect=[first, second])
    monkeypatch.setattr(runner.subprocess, 'Popen', popen)
    result = runner.simulate(None, {}, Mock(), ['wokwi'], {})
    assert popen.call_count == expected
    assert result == (0 if expected == 2 else 1)


def test_one_capture_and_build_for_multiple_sessions(monkeypatch, presses, tmp_path):
    import scripts.run_plan_driven_wokwi as runner
    faults = (Fault('M2', 'OVERHEAT', 1, 3),)
    points = replay(*presses, 15, 5, faults=faults)
    monkeypatch.setenv('WOKWI_CLI_TOKEN', 'test-only')
    monkeypatch.setattr(runner, 'CLI', tmp_path / 'cli')
    runner.CLI.touch()
    monkeypatch.setattr(runner, 'check_api_version', Mock())
    snapshot = Mock(return_value=({'revision': 2}, {'id': 'accepted'}, 15, points))
    monkeypatch.setattr(runner, 'capture', snapshot)
    monkeypatch.setattr(runner, 'ROOT', tmp_path)
    build = Mock(return_value=Mock(returncode=0))
    monkeypatch.setattr(runner.subprocess, 'run', build)
    session = Mock(return_value=0)
    monkeypatch.setattr(runner, 'run_session', session)
    assert runner.run_replay('http://local/api', 5, faults=faults) == 0
    assert snapshot.call_count == build.call_count == 1
    assert [call.args[4] for call in session.call_args_list] == [points[:8], points[8:16], points[16:]]
    project = session.call_args.args[2]
    manifest = json.loads((project / 'replay-manifest.json').read_text(encoding='utf-8'))
    assert manifest['points'][5]['fault'] == 'OVERHEAT'
    assert manifest['points'][9]['product_id'] == 'P2'
    assert manifest['points'][17]['fault'] is None
    assert 'test-only' not in str(manifest)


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
