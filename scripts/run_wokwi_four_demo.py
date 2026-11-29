"""Run four MQTT bridges and a short Wokwi CI sensor-control demonstration."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from dotenv import dotenv_values
import httpx

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / 'outputs' / 'wokwi-four-machines'
CLI = ROOT / 'outputs' / 'wokwi-tools' / 'wokwi-cli.exe'
BRIDGES = ROOT / 'scripts' / 'wokwi_four_bridges.py'
SCENARIO = ROOT / 'wokwi' / 'four_machines' / 'factory.scenario.yaml'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--api', default='http://127.0.0.1:8000/api')
    args = parser.parse_args()
    token = os.environ.get('WOKWI_CLI_TOKEN') or dotenv_values(ROOT / '.env').get('WOKWI_CLI_TOKEN')
    if not token:
        print('WOKWI_CLI_TOKEN absent from the local environment and .env.', file=sys.stderr)
        return 2
    if not CLI.is_file() or not (PROJECT / '.pio/build/esp32dev/firmware.bin').is_file():
        print('Wokwi CLI or compiled firmware is missing.', file=sys.stderr)
        return 2
    # The generated project may contain an older, longer scenario. Always use
    # the maintained version, which fits a typical free Wokwi session.
    shutil.copyfile(SCENARIO, PROJECT / 'factory.scenario.yaml')
    topic = (PROJECT / 'topic-prefix.txt').read_text(encoding='ascii').strip()
    try:
        response = httpx.get(args.api.rstrip('/') + '/health', timeout=5, trust_env=False)
        response.raise_for_status()
    except httpx.HTTPError:
        print('Local API or database is unavailable.', file=sys.stderr)
        return 2
    bridges = subprocess.Popen([sys.executable, str(BRIDGES), '--topic-prefix', topic, '--api', args.api], cwd=ROOT)
    try:
        time.sleep(5)
        if bridges.poll() is not None:
            print('Sensor connectors did not start.', file=sys.stderr)
            return 1
        env = dict(os.environ, WOKWI_CLI_TOKEN=token)
        return subprocess.run([str(CLI), str(PROJECT), '--scenario', 'factory.scenario.yaml',
                               '--timeout', '280000'], cwd=ROOT, env=env).returncode
    except KeyboardInterrupt:
        print('Demonstration stopped.')
        return 130
    finally:
        if bridges.poll() is None:
            # On Windows, terminating the group launcher does not stop its children.
            # The launcher is normally stopped by its parent console; process-tree
            # cleanup is handled below for this demo only.
            if os.name == 'nt':
                subprocess.run(['taskkill', '/PID', str(bridges.pid), '/T', '/F'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            else:
                bridges.terminate()
            bridges.wait()


if __name__ == '__main__':
    raise SystemExit(main())
