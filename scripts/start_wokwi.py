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
from scripts.run_plan_driven_wokwi import check_api_version

LOGS = ROOT / 'outputs' / 'wokwi-launch'


def available_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def compatible_api(url):
    try:
        with httpx.Client(base_url=url + '/api/', timeout=3, trust_env=False) as client:
            check_api_version(client)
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
    try:
        result = subprocess.run(['docker', 'inspect', '--format', '{{.State.Running}}', 'production-replanning-db'],
                                capture_output=True, text=True, timeout=10)
        if result.returncode == 0 and result.stdout.strip() == 'false':
            subprocess.run(['docker', 'start', 'production-replanning-db'], check=True, timeout=30,
                           stdout=subprocess.DEVNULL)
            print('Conteneur PostgreSQL demarre.', flush=True)
    except (OSError, subprocess.SubprocessError):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--minutes', type=int, default=4, help='Minutes simulees, de 1 a 12')
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    if not 1 <= args.minutes <= 12:
        parser.error('Choisir entre 1 et 12 minutes simulees.')
    if not (os.environ.get('WOKWI_CLI_TOKEN') or dotenv_values(ROOT / '.env').get('WOKWI_CLI_TOKEN')):
        print('WOKWI_CLI_TOKEN manquant dans .env ou dans l environnement.', file=sys.stderr)
        return 2
    if not (ROOT / 'outputs/wokwi-tools/wokwi-cli.exe').is_file():
        print('Wokwi CLI manquant dans outputs/wokwi-tools.', file=sys.stderr)
        return 2
    start_existing_database()
    api = 'http://127.0.0.1:8000'
    if not compatible_api(api):
        api = 'http://127.0.0.1:18080'
    if not compatible_api(api):
        port = 18080
        with socket.socket() as sock:
            try:
                sock.bind(('127.0.0.1', port))
            except OSError:
                port = available_port()
        api = f'http://127.0.0.1:{port}'
        print('Demarrage d une API compatible sur un port local disponible...', flush=True)
        proc = start_detached([sys.executable, '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', str(port)], 'api')
        if not wait_for(lambda: compatible_api(api), proc):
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
    print(f'Dashboard : {dashboard}', flush=True)
    if not args.no_browser:
        webbrowser.open(dashboard)
    remaining = args.minutes
    while remaining:
        batch = min(2, remaining)
        print(f'Session Wokwi : {batch} minute(s) simulee(s), {remaining} restante(s).', flush=True)
        result = subprocess.run([sys.executable, str(ROOT / 'scripts/run_plan_driven_wokwi.py'),
                                 '--api', api + '/api', '--minutes', str(batch)], cwd=ROOT)
        if result.returncode:
            print('Simulation interrompue. Verifier les messages ci-dessus avant de relancer.', file=sys.stderr)
            return result.returncode
        remaining -= batch
    print('Simulation terminee. Consultez les mesures dans le dashboard.', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
