"""Start the local application and plan-driven Wokwi replay with one command."""
import argparse
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import webbrowser

import httpx
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.run_plan_driven_wokwi import add_replay_arguments, check_api_version, parse_faults, run_replay

LOGS = ROOT / 'outputs' / 'wokwi-launch'


def available_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def compatible_api(url):
    try:
        with httpx.Client(base_url=url + '/api/', timeout=3, trust_env=False) as client:
            check_api_version(client, require_stop_review=True)
            response = client.get('health')
            response.raise_for_status()
            return response.json().get('status') == 'ok'
    except (httpx.HTTPError, ValueError, KeyError):
        return False


def start_detached(command, name, env=None):
    LOGS.mkdir(parents=True, exist_ok=True)
    flags = (subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW) if os.name == 'nt' else 0
    with (LOGS / (name + '.log')).open('a', encoding='utf-8') as log:
        return subprocess.Popen(command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT, creationflags=flags,
                                start_new_session=os.name != 'nt')


def wait_for(check, process, seconds=30):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return False
        if check():
            return True
        time.sleep(.5)
    return False


def dashboard_ready(port):
    try:
        return httpx.get(f'http://127.0.0.1:{port}/_stcore/health', timeout=2, trust_env=False).status_code == 200
    except httpx.HTTPError:
        return False


def start_existing_database():
    # Only start the known project container, if it already exists. Never create,
    # reset or seed a database here; an independently managed DB also works.
    from sqlalchemy import create_engine, text
    from app.config import load_settings

    def database_ready():
        try:
            engine = create_engine(load_settings().database_url, hide_parameters=True,
                                   connect_args={'connect_timeout': 2})
            try:
                with engine.connect() as connection:
                    connection.execute(text('SELECT 1'))
                return True
            finally:
                engine.dispose()
        except Exception:
            return False

    if database_ready():
        return True
    try:
        if os.name == 'nt':
            ready = subprocess.run(['docker', 'info', '--format', '{{.ServerVersion}}'],
                                   capture_output=True, timeout=5).returncode == 0
            desktop = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Docker/Docker/Docker Desktop.exe'
            if not ready and desktop.is_file():
                print('Demarrage de Docker Desktop ; patienter...', flush=True)
                subprocess.Popen([str(desktop)], creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                deadline = time.monotonic() + 90
                while time.monotonic() < deadline:
                    if subprocess.run(['docker', 'info', '--format', '{{.ServerVersion}}'],
                                      capture_output=True, timeout=5).returncode == 0:
                        break
                    time.sleep(2)
        result = subprocess.run(['docker', 'inspect', '--format', '{{.State.Running}}', 'production-replanning-db'],
                                capture_output=True, text=True, timeout=10)
        if result.returncode == 0 and result.stdout.strip() == 'false':
            subprocess.run(['docker', 'start', 'production-replanning-db'], check=True, timeout=30,
                           stdout=subprocess.DEVNULL)
            print('Conteneur PostgreSQL demarre.', flush=True)
    except (OSError, subprocess.SubprocessError):
        pass
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if database_ready():
            return True
        time.sleep(1)
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_replay_arguments(parser, default_minutes=4)
    parser.add_argument('--no-browser', action='store_true')
    direct = parser.add_mutually_exclusive_group()
    direct.add_argument('--direct', action='store_true', help='Pilotage automatique par MQTT et Wokwi CLI')
    direct.add_argument('--listen-only', action='store_true', help='MQTT avec Wokwi dans le navigateur')
    args = parser.parse_args()
    automatic = args.direct or args.listen_only
    faults = parse_faults(parser, args)
    if not args.listen_only and not (os.environ.get('WOKWI_CLI_TOKEN') or dotenv_values(ROOT / '.env').get('WOKWI_CLI_TOKEN')):
        print('WOKWI_CLI_TOKEN manquant dans .env ou dans l environnement.', file=sys.stderr)
        return 2
    if not args.listen_only and not (ROOT / 'outputs/wokwi-tools/wokwi-cli.exe').is_file():
        print('Wokwi CLI manquant dans outputs/wokwi-tools.', file=sys.stderr)
        return 2
    if not start_existing_database():
        print('PostgreSQL indisponible. Verifier Docker Desktop et le conteneur production-replanning-db.', file=sys.stderr)
        return 2
    def ready(url):
        if not compatible_api(url):
            return False
        if not automatic:
            return True
        return httpx.get(url+'/api/automation/live', timeout=5, trust_env=False).is_success

    api = 'http://127.0.0.1:8000'
    if not ready(api):
        api = 'http://127.0.0.1:18080'
    if not ready(api):
        port = 18080
        with socket.socket() as sock:
            try:
                sock.bind(('127.0.0.1', port))
            except OSError:
                port = available_port()
        api = f'http://127.0.0.1:{port}'
        print('Demarrage d une API compatible sur un port local disponible...', flush=True)
        proc = start_detached([sys.executable, '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', str(port)], 'api')
        if not wait_for(lambda: ready(api), proc):
            proc.terminate()
            print('API ou base indisponible. Voir outputs/wokwi-launch/api.log.', file=sys.stderr)
            return 2
    print(f'API compatible : {api}', flush=True)
    dashboard_port = 8501
    # An existing dashboard can use an older API, so start a separate instance
    # whenever this launcher had to select another API port.
    if api != 'http://127.0.0.1:8000' or not dashboard_ready(dashboard_port):
        dashboard_port = available_port()
        env = dict(os.environ, API_URL=api)
        proc = start_detached([sys.executable, '-m', 'streamlit', 'run', 'dashboard/app.py',
            '--server.address', '127.0.0.1', '--server.port', str(dashboard_port), '--server.headless', 'true'], 'dashboard', env)
        if not wait_for(lambda: dashboard_ready(dashboard_port), proc):
            proc.terminate()
            print('Dashboard indisponible. Voir outputs/wokwi-launch/dashboard.log.', file=sys.stderr)
            return 2
    dashboard = f'http://127.0.0.1:{dashboard_port}'
    if automatic:
        dashboard += '/?pilotage=1'
    print(f'Dashboard : {dashboard}', flush=True)
    if not args.no_browser:
        webbrowser.open(dashboard)
    if args.listen_only:
        print('Écoute MQTT active. Lancer le projet direct_mqtt dans Wokwi.')
        return 0
    if args.direct:
        return subprocess.call([sys.executable, str(ROOT/'scripts/run_wokwi_four_demo.py'),
                                '--api', api+'/api'], cwd=ROOT)
    code = run_replay(api + '/api', args.minutes, faults=faults, seed=args.seed,
                      policy_mode=args.policy_mode)
    if code:
        print('Simulation interrompue. Verifier les messages ci-dessus avant de relancer.', file=sys.stderr)
        return code
    print('Simulation terminee. Consultez les mesures dans le dashboard.', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
