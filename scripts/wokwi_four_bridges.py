"""Run a dedicated local MQTT bridge for each machine on PREFIX/M1 ... PREFIX/M4."""
import argparse
from pathlib import Path
import subprocess
import sys
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.wokwi_mqtt_bridge import next_minute

BRIDGE = Path(__file__).resolve().with_name('wokwi_mqtt_bridge.py')
MACHINES = ('M1', 'M2', 'M3', 'M4')


def topics(prefix):
    prefix = prefix.strip().rstrip('/')
    if not prefix or '+' in prefix or '#' in prefix:
        raise ValueError('Use a nonempty exact MQTT prefix without wildcards.')
    return {machine: f'{prefix}/{machine}' for machine in MACHINES}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--topic-prefix', required=True)
    parser.add_argument('--api', default='http://127.0.0.1:8000/api')
    parser.add_argument('--broker', default='broker.hivemq.com')
    parser.add_argument('--port', type=int, default=1883)
    parser.add_argument('--policy-mode', choices=('AUTO_STOP', 'REVIEW'), default='AUTO_STOP',
                        help='Politique de création des événements pour les quatre flux')
    parser.add_argument('--start-minute', type=int)
    parser.add_argument('--expected-revision', type=int)
    parser.add_argument('--expected-plan-id')
    args = parser.parse_args()
    try:
        mapping = topics(args.topic_prefix)
    except ValueError as error:
        parser.error(str(error))
    processes = []
    try:
        with httpx.Client(base_url=args.api.rstrip('/')+'/', timeout=10, trust_env=False) as api:
            twin_response = api.get('twin'); twin_response.raise_for_status()
            status_response = api.get('telemetry/status'); status_response.raise_for_status()
            twin, status = twin_response.json(), status_response.json()
        minimum = max(next_minute(twin, status, machine) for machine in MACHINES)
        start = minimum if args.start_minute is None else args.start_minute
        if start < minimum:
            raise ValueError('Replay start is older than the current factory or imported sensor streams.')
        if (args.expected_revision is not None and twin['revision'] != args.expected_revision) or (args.expected_plan_id is not None and twin.get('applied_version_id') != args.expected_plan_id):
            raise ValueError('The factory or applied plan changed before the replay started.')
        print(f'Synchronized starting minute: {start}', flush=True)
        for machine, topic in mapping.items():
            command = [sys.executable, str(BRIDGE), '--topic', topic,
                '--machine', machine, '--api', args.api, '--broker', args.broker, '--port', str(args.port),
                '--indexed-start-minute', str(start), '--policy-mode', args.policy_mode]
            if args.expected_revision is not None:
                command += ['--expected-revision', str(args.expected_revision)]
            if args.expected_plan_id is not None:
                command += ['--expected-plan-id', args.expected_plan_id]
            processes.append(subprocess.Popen(command))
        print('Four connectors started. Press Ctrl+C to stop.', flush=True)
        while all(p.poll() is None for p in processes):
            try:
                processes[0].wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
        print('A connector stopped; stopping the group.', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    except (httpx.HTTPError, ValueError, KeyError) as error:
        print(f'Unable to initialize synchronized streams: {error}', file=sys.stderr)
        return 1
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            process.wait()


if __name__ == '__main__':
    raise SystemExit(main())
