"""Replay a snapshot of the accepted plan through Wokwi's virtual sensors."""
import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from uuid import uuid4

from dotenv import dotenv_values
import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.schemas.domain import Factory, Plan
from app.simulation.plan_sensor_replay import (
    CURRENT_FULL_SCALE_A, MACHINES, PROFILES, PULSE_MS_PER_SECOND, VIBRATION_HZ,
    Fault, replay, replay_diagram, scenario_yaml, validate_faults,
)
from scripts.wokwi_mqtt_bridge import next_minute

SOURCE = ROOT / 'wokwi' / 'four_machines'
CLI = ROOT / 'outputs' / 'wokwi-tools' / 'wokwi-cli.exe'
BRIDGES = ROOT / 'scripts' / 'wokwi_four_bridges.py'
SESSION_MINUTES = 2


def add_replay_arguments(parser, default_minutes):
    parser.add_argument('--minutes', type=int, default=default_minutes, choices=range(1, 13),
                        metavar='1-12', help='Nombre de minutes simulees')
    parser.add_argument('--seed', type=int, default=42, help='Graine du bruit des capteurs (42 par defaut)')
    parser.add_argument('--policy-mode', choices=('AUTO_STOP', 'REVIEW'), default='AUTO_STOP',
                        help='Politique de création des événements ; aucun planning ne s’applique automatiquement')
    for flag, label in (('--overheat', 'Surchauffe'), ('--failure', 'Arret machine')):
        parser.add_argument(flag, action='append', default=[], metavar='MACHINE[:DEBUT[:DUREE]]',
                            help=label + ' en activite, des la minute 1 par defaut. Ex. M2 ou M2:2:3')


def parse_faults(parser, args):
    faults = []
    for kind, specs in (('OVERHEAT', args.overheat), ('FAILURE', args.failure)):
        for spec in specs:
            parts = spec.upper().split(':')
            if (len(parts) > 3 or parts[0] not in MACHINES or
                    any(not item.isdecimal() or len(item) > 2 for item in parts[1:])):
                parser.error(f'Defaut invalide {spec!r}. Exemple : M2 ou M2:2:3.')
            offset = int(parts[1]) - 1 if len(parts) >= 2 else 0
            duration = int(parts[2]) if len(parts) == 3 else None
            faults.append(Fault(parts[0], kind, offset, duration))
    try:
        validate_faults(tuple(faults), args.minutes)
    except ValueError as error:
        parser.error(str(error))
    return tuple(faults)


def get_json(api, path):
    response = api.get(path)
    response.raise_for_status()
    return response.json()


def snapshot_key(twin):
    return (twin['revision'], twin.get('applied_version_id'), twin['now'], twin['origin'], twin['horizon'])


def capture(api, count, *, faults=(), seed=42):
    twin = get_json(api, 'twin')
    current = get_json(api, 'schedules/current')
    status = get_json(api, 'telemetry/status')
    again = get_json(api, 'twin')
    if snapshot_key(twin) != snapshot_key(again):
        raise ValueError('La fabrique a change pendant la lecture ; recommencer.')
    if not twin.get('synthetic'):
        raise ValueError('Le broker public est reserve aux donnees synthetiques.')
    if not twin.get('applied_version_id') or current['id'] != twin['applied_version_id'] or current['state'] != 'ACCEPTED':
        raise ValueError('Un planning accepte est requis avant le replay.')
    if twin.get('applied_plan_stale') or current.get('stale') or current['basis_revision'] != twin['revision']:
        raise ValueError('Le planning applique est obsolete. Faire recalculer et accepter une reference a jour par le planificateur.')
    factory = Factory.model_validate({key: twin[key] for key in Factory.model_fields if key in twin})
    plan = Plan.model_validate(current['plan'])
    start = max(next_minute(twin, status, machine) for machine in MACHINES)
    configs = {s['machine_id']: s['config'] for s in status['streams']
               if s['source'] == 'IMPORTED' and s['machine_id'] in MACHINES}
    baselines = {m: c['target_temperature'] for m, c in configs.items()}
    limits = {m: c['temperature_limit'] for m, c in configs.items()}
    points = replay(factory, plan, start, count, baselines, limits=limits, faults=faults, seed=seed)
    return twin, current, start, points


def check_api_version(api, *, require_stop_review=False):
    response = api.get(str(api.base_url.copy_with(path='/openapi.json')))
    response.raise_for_status()
    spec = response.json()
    schemas = spec.get('components', {}).get('schemas', {})
    properties = schemas.get('IngestRequest', {}).get('properties', {})
    readings = schemas.get('Reading', {}).get('properties', {})
    if ((require_stop_review and '/api/telemetry/alerts/{alert_id}/review' not in spec.get('paths', {}))
            or not {'expected_revision', 'expected_plan_id'} <= properties.keys()
            or not {'cycle_time_s', 'produced_quantity'} <= readings.keys()):
        raise ValueError('API ancienne : redemarrer le backend ou utiliser scripts/start_wokwi.py.')


def prepare(twin, current, start, points, interval_ms, *, faults=(), seed=42):
    project = ROOT / 'outputs' / 'wokwi-plan-driven' / uuid4().hex
    project.mkdir(parents=True)
    (project / 'src').mkdir()
    for name in ('libraries.txt', 'wokwi.toml'):
        shutil.copyfile(SOURCE / name, project / name)
    shutil.copyfile(SOURCE / 'src' / 'main.cpp', project / 'src' / 'main.cpp')
    prefix = 'ipr-demo/' + uuid4().hex
    sketch = (SOURCE / 'sketch.ino').read_text(encoding='utf-8')
    (project / 'sketch.ino').write_text(sketch.replace('ipr-demo/REMPLACER-PAR-ID-UNIQUE', prefix), encoding='utf-8')
    config = (SOURCE / 'platformio.ini').read_text(encoding='utf-8')
    flags = (f'\nbuild_flags = -DPLAN_DRIVEN -DSAMPLE_INTERVAL_MS={interval_ms}'
             f' -DPULSE_MS_PER_SECOND={PULSE_MS_PER_SECOND} -DVIBRATION_HZ={VIBRATION_HZ}'
             f' -DCURRENT_FULL_SCALE_A={CURRENT_FULL_SCALE_A}\n')
    (project / 'platformio.ini').write_text(config + flags, encoding='utf-8')
    diagram = replay_diagram(json.loads((SOURCE / 'diagram.json').read_text(encoding='utf-8')))
    (project / 'diagram.json').write_text(json.dumps(diagram, indent=2), encoding='utf-8')
    (project / 'plan.scenario.yaml').write_text(scenario_yaml(points), encoding='utf-8')
    manifest = {'revision': twin['revision'], 'applied_plan_id': current['id'], 'start_minute': start,
                'interval_ms_per_simulated_minute': interval_ms,
                'pulse_ms_per_second': PULSE_MS_PER_SECOND, 'vibration_hz': VIBRATION_HZ,
                'current_full_scale_a': CURRENT_FULL_SCALE_A,
                'seed': seed, 'press_profiles': {m: asdict(p) for m, p in PROFILES.items()},
                'faults': [asdict(f) for f in faults],
                'description': 'Illustrative synthetic sensor inputs, not calibrated factory measurements',
                'points': [asdict(point) for point in points]}
    (project / 'replay-manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    return project, prefix


def stop_tree(process):
    if process is None or process.poll() is not None:
        return
    if os.name == 'nt':
        subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    else:
        process.terminate()
    process.wait()


def verify_samples(api, points):
    """Check the four streams against the scenario, allowing for virtual sensor resolution."""
    received = {}
    for machine in MACHINES:
        response = api.get('telemetry/readings', params={'machine_id': machine, 'limit': 1000})
        response.raise_for_status()
        for row in response.json():
            if row['source'] == 'IMPORTED' and row['id'].startswith('wokwi-'):
                received[machine, row['time']] = row
    missing = []
    for point in points:
        row = received.get((point.machine_id, point.minute))
        if row is None:
            missing.append((point.machine_id, point.minute))
            continue
        # DS18B20 steps of 1/16 C, MPU6050 values in m/s², rounded by the ESP32.
        pulses = point.cycle_pulses_ms
        expected = {
            'temperature_c': (point.temperature_c, .07),
            'acceleration_x_m_s2': (point.acceleration_x_g * 9.80665, .005),
            'acceleration_y_m_s2': (point.acceleration_y_g * 9.80665, .005),
            'acceleration_z_m_s2': (point.acceleration_z_g * 9.80665, .005),
            'current_a': (point.current_a, .05),
            'vibration_mm_s': (point.vibration_mm_s, .05),
            'produced_quantity': (len(pulses), 0),
            'cycle_time_s': (sum(pulses) / len(pulses) / PULSE_MS_PER_SECOND if pulses else None, .25),
        }
        mismatches = []
        for name, (target, tolerance) in expected.items():
            value = row.get(name)
            if (value != target and (value is None or target is None or abs(value - target) > tolerance)):
                mismatches.append(f'{name}={value} (attendu {target})')
        if row['running'] is not point.running:
            mismatches.append('running')
        if mismatches:
            raise ValueError(f'{point.machine_id}, minute {point.minute} : ' + ', '.join(mismatches))
    return missing


def check_snapshot(api, twin):
    if snapshot_key(get_json(api, 'twin')) != snapshot_key(twin):
        raise ValueError('Etat ou planning modifie ; replay arrete. Generer un nouveau snapshot.')


def simulate(api, twin, bridges, command, env):
    """Retry one dropped Wokwi handshake, never a running simulation or a quota error."""
    for attempt in range(2):
        check_snapshot(api, twin)
        output = []
        simulation = subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace')

        def relay():
            for line in simulation.stdout:
                output.append(line)
                print(line, end='', flush=True)

        reader = threading.Thread(target=relay, daemon=True)
        reader.start()
        try:
            while simulation.poll() is None:
                if bridges.poll() is not None:
                    raise ValueError('Un connecteur est arrete ; replay interrompu.')
                check_snapshot(api, twin)
                time.sleep(2)
        finally:
            stop_tree(simulation)
            reader.join()
            simulation.stdout.close()
        log = ''.join(output)
        if (attempt or not simulation.returncode or 'transport closed unexpectedly: code 1006' not in log
                or 'Starting simulation' in log or 'MQTT connected' in log or 'sample_index' in log):
            return simulation.returncode
        print('Connexion Wokwi interrompue avant demarrage. Nouvelle tentative dans 5 s.', flush=True)
        time.sleep(5)


def run_session(api, twin, project, prefix, points, seconds, env, policy_mode='AUTO_STOP'):
    start = points[0].minute
    count = len(points) // len(MACHINES)
    scenario = f'session-{start}.scenario.yaml'
    (project / scenario).write_text(scenario_yaml(points), encoding='utf-8')
    print(f'Session Wokwi : minutes {start} a {start + count - 1}.', flush=True)
    check_snapshot(api, twin)
    bridges = None
    try:
        bridges = subprocess.Popen([sys.executable, str(BRIDGES), '--topic-prefix', prefix,
            '--api', str(api.base_url), '--start-minute', str(start), '--expected-revision',
            str(twin['revision']), '--expected-plan-id', twin['applied_version_id'],
            '--policy-mode', policy_mode], cwd=ROOT)
        time.sleep(5)
        if bridges.poll() is not None:
            raise ValueError('Demarrage des connecteurs impossible.')
        timeout_ms = (count * seconds + 60) * 1000
        command = [str(CLI), str(project), '--scenario', scenario, '--timeout', str(timeout_ms)]
        code = simulate(api, twin, bridges, command, env)
        if code:
            return code
        for attempt in range(6):
            check_snapshot(api, twin)
            missing = verify_samples(api, points)
            if not missing:
                print(f'{len(points)} mesures Wokwi verifiees dans la base (M1 a M4).', flush=True)
                return 0
            if attempt < 5:
                time.sleep(2)
        raise ValueError(f'Mesures manquantes dans la base : {missing}')
    finally:
        stop_tree(bridges)


def run_replay(api_url, minutes, *, seconds=10, prepare_only=False, faults=(), seed=42,
               policy_mode='AUTO_STOP'):
    token = os.environ.get('WOKWI_CLI_TOKEN') or dotenv_values(ROOT / '.env').get('WOKWI_CLI_TOKEN')
    if not prepare_only and (not token or not CLI.is_file()):
        print('Wokwi CLI ou WOKWI_CLI_TOKEN manquant.', file=sys.stderr)
        return 2
    try:
        with httpx.Client(base_url=api_url.rstrip('/') + '/', timeout=10, trust_env=False) as api:
            if not prepare_only:
                check_api_version(api)
            twin, current, start, points = capture(api, minutes, faults=faults, seed=seed)
            project, prefix = prepare(twin, current, start, points, seconds * 1000, faults=faults, seed=seed)
            print(f"Replay prepare : revision {twin['revision']}, planning {current['id']}, minutes {start} a {start + minutes - 1}.", flush=True)
            print(f'Fichiers et hypotheses : {project}', flush=True)
            for fault in faults:
                print(f'Defaut simule en activite : {fault.machine_id} {fault.kind}, '
                      f'minutes {start + fault.offset} a {start + fault.end_offset(minutes) - 1}.', flush=True)
            if prepare_only:
                return 0
            env = dict(os.environ)
            env.setdefault('PLATFORMIO_CORE_DIR', str(Path(tempfile.gettempdir()) / 'ipr-pio'))
            build = subprocess.run([sys.executable, '-m', 'platformio', 'run', '-d', str(project)], cwd=ROOT, env=env)
            if build.returncode:
                return build.returncode
            env['WOKWI_CLI_TOKEN'] = token
            # One model run and firmware build. Reset only the ESP32 sample index
            # and the bridge time origin at each short Wokwi session boundary.
            size = SESSION_MINUTES * len(MACHINES)
            for i in range(0, len(points), size):
                code = run_session(api, twin, project, prefix, points[i:i + size], seconds, env, policy_mode)
                if code:
                    return code
            return 0
    except (httpx.HTTPError, ValueError, KeyError, OSError) as error:
        print(f'Replay impossible : {error}', file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print('Replay arrete.', flush=True)
        return 130


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--api', default='http://127.0.0.1:8000/api')
    add_replay_arguments(parser, default_minutes=8)
    parser.add_argument('--seconds-per-minute', type=int, default=10, choices=range(10, 21),
                        metavar='10-20', help='Duree en secondes Wokwi par minute simulee')
    parser.add_argument('--prepare-only', action='store_true', help='Generer un replay sans compilation ni simulation')
    args = parser.parse_args()
    return run_replay(args.api, args.minutes, seconds=args.seconds_per_minute, prepare_only=args.prepare_only,
                      faults=parse_faults(parser, args), seed=args.seed, policy_mode=args.policy_mode)


if __name__ == '__main__':
    raise SystemExit(main())
