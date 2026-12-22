"""Run the direct four-machine Wokwi MQTT demonstration."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

from dotenv import dotenv_values
import httpx

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / 'outputs' / 'wokwi-four-machines'
SOURCE = ROOT / 'wokwi' / 'direct_mqtt'
CLI = ROOT / 'outputs' / 'wokwi-tools' / 'wokwi-cli.exe'


def prepare_project():
    if not PROJECT.exists():
        PROJECT.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(SOURCE, PROJECT, ignore=shutil.ignore_patterns(".pio"))
    # Refresh generated projects too; stale output projects may contain an older topic/payload.
    for name in ('sketch.ino', 'platformio.ini', 'diagram.json', 'wokwi.toml'):
        shutil.copyfile(SOURCE / name, PROJECT / name)
    (PROJECT / 'src').mkdir(exist_ok=True)
    shutil.copyfile(SOURCE / 'src' / 'main.cpp', PROJECT / 'src' / 'main.cpp')
    env = dict(os.environ)
    command = [sys.executable, '-m', 'platformio', 'run', '-j', '1']
    if os.name == 'nt':
        # PlatformIO's Windows response-file command exceeds CreateProcess limits
        # with long workspace paths. A temporary drive mapping keeps compiler args short.
        for letter in 'ZYXWVUTSRQP':
            drive = f'{letter}:'
            if not Path(drive + '\\').exists():
                mapped = subprocess.run(['subst', drive, str(ROOT)], capture_output=True, text=True)
                if mapped.returncode:
                    continue
                try:
                    mapped_root = Path(drive + '\\')
                    if (ROOT/'outputs/pio/packages/framework-arduinoespressif32').exists():
                        env['PLATFORMIO_CORE_DIR'] = str(mapped_root / 'outputs' / 'pio')
                    short_project = str(mapped_root / 'outputs' / 'wokwi-four-machines')
                    return subprocess.run(command + ['-d', short_project],
                                          cwd=str(mapped_root), env=env).returncode
                finally:
                    subprocess.run(['subst', drive, '/D'], capture_output=True, check=False)
        print('Unable to create a temporary short drive for the Windows ESP32 compiler.', file=sys.stderr)
        return 1
    if (ROOT/'outputs/pio/packages/framework-arduinoespressif32').exists():
        env.setdefault('PLATFORMIO_CORE_DIR', str(ROOT / 'outputs' / 'pio'))
    return subprocess.run(command + ['-d', str(PROJECT)], cwd=ROOT, env=env).returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--api', default='http://127.0.0.1:8000/api')
    parser.add_argument('--timeout-ms', type=int, default=280000,
                        help='Durée Wokwi CI en millisecondes (défaut : 280000)')
    args = parser.parse_args()
    token = os.environ.get('WOKWI_CLI_TOKEN') or dotenv_values(ROOT / '.env').get('WOKWI_CLI_TOKEN')
    if not token:
        print('WOKWI_CLI_TOKEN absent from the local environment and .env.', file=sys.stderr)
        return 2
    if not CLI.is_file():
        print('Wokwi CLI is missing.', file=sys.stderr)
        return 2
    build_status = prepare_project()
    if build_status:
        print('Unable to compile the four-machine Wokwi firmware.', file=sys.stderr)
        return build_status
    try:
        response = httpx.get(args.api.rstrip('/') + '/health', timeout=5, trust_env=False)
        response.raise_for_status()
    except httpx.HTTPError:
        print('Local API or database is unavailable.', file=sys.stderr)
        return 2
    try:
        env = dict(os.environ, WOKWI_CLI_TOKEN=token)
        return subprocess.run([str(CLI), str(PROJECT), '--timeout', str(args.timeout_ms),
                               '--timeout-exit-code', '0'],
                              cwd=ROOT, env=env).returncode
    except KeyboardInterrupt:
        print('Demonstration stopped.')
        return 130


if __name__ == '__main__':
    raise SystemExit(main())
