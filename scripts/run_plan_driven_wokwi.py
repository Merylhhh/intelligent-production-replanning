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
import time
from uuid import uuid4

from dotenv import dotenv_values
import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.schemas.domain import Factory, Plan
from app.simulation.plan_sensor_replay import MACHINES, replay, replay_diagram, scenario_yaml
from scripts.wokwi_mqtt_bridge import next_minute

SOURCE = ROOT / 'wokwi' / 'four_machines'
CLI = ROOT / 'outputs' / 'wokwi-tools' / 'wokwi-cli.exe'
BRIDGES = ROOT / 'scripts' / 'wokwi_four_bridges.py'


def get_json(api, path):
    response = api.get(path)
    response.raise_for_status()
    return response.json()


def snapshot_key(twin):
    return (twin['revision'], twin.get('applied_version_id'), twin['now'], twin['origin'], twin['horizon'])


def capture(api, count):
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
    baselines = {s['machine_id']: s['config']['target_temperature'] for s in status['streams']
                 if s['source'] == 'IMPORTED' and s['machine_id'] in MACHINES}
    points = replay(factory, plan, start, count, baselines)
    return twin, current, start, points


def check_api_version(api):
    response = api.get(str(api.base_url.copy_with(path='/openapi.json')))
    response.raise_for_status()
    properties = response.json().get('components', {}).get('schemas', {}).get('IngestRequest', {}).get('properties', {})
    if not {'expected_revision', 'expected_plan_id'} <= properties.keys():
        raise ValueError('API ancienne : redemarrer le backend ou utiliser scripts/start_wokwi.py.')


def prepare(twin, current, start, points, interval_ms):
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
    (project / 'platformio.ini').write_text(config + f'\nbuild_flags = -DPLAN_DRIVEN -DSAMPLE_INTERVAL_MS={interval_ms}\n', encoding='utf-8')
    diagram = replay_diagram(json.loads((SOURCE / 'diagram.json').read_text(encoding='utf-8')))
    (project / 'diagram.json').write_text(json.dumps(diagram, indent=2), encoding='utf-8')
    (project / 'plan.scenario.yaml').write_text(scenario_yaml(points), encoding='utf-8')
    manifest = {'revision': twin['revision'], 'applied_plan_id': current['id'], 'start_minute': start,
                'interval_ms_per_simulated_minute': interval_ms,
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


def missing_samples(api, start, count):
    missing = {}
    expected = set(range(start, start + count))
    for machine in MACHINES:
        response = api.get('telemetry/readings', params={'machine_id': machine, 'limit': 1000})
        response.raise_for_status()
        received = {row['time'] for row in response.json() if row['source'] == 'IMPORTED'}
        absent = sorted(expected - received)
        if absent:
            missing[machine] = absent
    return missing


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--api', default='http://127.0.0.1:8000/api')
    parser.add_argument('--minutes', type=int, default=8, help='Nombre de minutes simulees, entre 1 et 12')
    parser.add_argument('--seconds-per-minute', type=int, default=10, help='Duree en secondes Wokwi par minute simulee, 10 a 20')
    parser.add_argument('--policy-mode', choices=('AUTO_STOP', 'REVIEW'), default='AUTO_STOP',
                        help='AUTO_STOP crée les arrêts capteur admissibles ; REVIEW conserve la confirmation manuelle')
    parser.add_argument('--prepare-only', action='store_true', help='Generer un replay sans compilation ni simulation')
    args = parser.parse_args()
    if not 1 <= args.minutes <= 12 or not 10 <= args.seconds_per_minute <= 20:
        parser.error('Utiliser 1–12 minutes simulees et 10–20 secondes Wokwi par minute.')
    token = os.environ.get('WOKWI_CLI_TOKEN') or dotenv_values(ROOT / '.env').get('WOKWI_CLI_TOKEN')
    if not args.prepare_only and (not token or not CLI.is_file()):
        print('Wokwi CLI ou WOKWI_CLI_TOKEN manquant.', file=sys.stderr)
        return 2
    bridges = simulation = None
    try:
        with httpx.Client(base_url=args.api.rstrip('/') + '/', timeout=10, trust_env=False) as api:
            if not args.prepare_only:
                check_api_version(api)
            twin, current, start, points = capture(api, args.minutes)
            project, prefix = prepare(twin, current, start, points, args.seconds_per_minute * 1000)
            print(f"Replay prepare : revision {twin['revision']}, planning {current['id']}, minutes {start}–{start + args.minutes - 1}.", flush=True)
            print(f'Fichiers et hypotheses : {project}', flush=True)
            if args.prepare_only:
                return 0
            env = dict(os.environ)
            env.setdefault('PLATFORMIO_CORE_DIR', str(Path(tempfile.gettempdir()) / 'ipr-pio'))
            build = subprocess.run([sys.executable, '-m', 'platformio', 'run', '-d', str(project)], cwd=ROOT, env=env)
            if build.returncode:
                return build.returncode
            if snapshot_key(get_json(api, 'twin')) != snapshot_key(twin):
                raise ValueError('Etat ou planning modifie pendant la compilation ; relancer le replay.')
            bridges = subprocess.Popen([sys.executable, str(BRIDGES), '--topic-prefix', prefix, '--api', args.api,
                '--start-minute', str(start), '--policy-mode', args.policy_mode,
                '--expected-revision', str(twin['revision']), '--expected-plan-id', current['id']], cwd=ROOT)
            time.sleep(5)
            if bridges.poll() is not None:
                raise ValueError('Demarrage des connecteurs impossible.')
            env['WOKWI_CLI_TOKEN'] = token
            timeout_ms = min(250000, (args.minutes * args.seconds_per_minute + 60) * 1000)
            simulation = subprocess.Popen([str(CLI), str(project), '--scenario', 'plan.scenario.yaml',
                                           '--timeout', str(timeout_ms)], cwd=ROOT, env=env)
            while simulation.poll() is None:
                if bridges.poll() is not None:
                    raise ValueError('Un connecteur est arrete ; replay interrompu.')
                if snapshot_key(get_json(api, 'twin')) != snapshot_key(twin):
                    raise ValueError('Etat ou planning modifie ; replay arrete. Generer un nouveau snapshot.')
                time.sleep(2)
            if simulation.returncode:
                return simulation.returncode
            for attempt in range(6):
                if snapshot_key(get_json(api, 'twin')) != snapshot_key(twin):
                    raise ValueError('Etat ou planning modifie pendant le replay.')
                missing = missing_samples(api, start, args.minutes)
                if not missing:
                    print('Mesures des quatre machines confirmees dans la base.', flush=True)
                    return 0
                if attempt < 5:
                    time.sleep(2)
            raise ValueError(f'Mesures manquantes dans la base : {missing}')
    except (httpx.HTTPError, ValueError, KeyError, OSError) as error:
        print(f'Replay impossible : {error}', file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print('Replay arrete.', flush=True)
        return 130
    finally:
        stop_tree(simulation)
        stop_tree(bridges)


if __name__ == '__main__':
    raise SystemExit(main())
