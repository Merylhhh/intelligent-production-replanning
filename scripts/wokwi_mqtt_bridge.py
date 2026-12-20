"""Receive synthetic Wokwi temperatures over MQTT and forward them to the local API."""
import argparse
from datetime import datetime, timedelta
import json
import math
import sys
import time
from uuid import uuid4

import httpx
import paho.mqtt.client as mqtt


def next_minute(twin, status, machine):
    origin = datetime.fromisoformat(twin['origin'])
    start = twin['now']
    stream = next((s for s in status['streams'] if s['machine_id'] == machine
                   and s['source'] == 'IMPORTED'), None)
    if stream:
        last = datetime.fromisoformat(stream['last_timestamp'])
        start = max(start, int((last - origin).total_seconds() // 60) + 1)
    return start


def indexed_sample(raw, start_minute):
    if len(raw) > 1024:
        raise ValueError('Message trop volumineux')
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError('Objet JSON attendu')
    index = data.pop('sample_index', None)
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index <= 1000000:
        raise ValueError('sample_index invalide')
    return start_minute + index, json.dumps(data).encode('utf-8')


def reading_payload(raw, machine, twin, minute, reading_id, policy_mode='AUTO_STOP'):
    if len(raw) > 1024:
        raise ValueError('Message trop volumineux')
    data = json.loads(raw)
    permitted = {'temperature_c', 'vibration_mm_s', 'current_a', 'running', 'cycle_time_s', 'produced_quantity',
                 'acceleration_x_m_s2', 'acceleration_y_m_s2', 'acceleration_z_m_s2'}
    if not isinstance(data, dict) or 'temperature_c' not in data or set(data) - permitted:
        raise ValueError('Temperature manquante ou champ de mesure inconnu')
    value = data['temperature_c']
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not -50 <= value <= 125:
        raise ValueError('Temperature invalide pour le capteur simule')
    for name, maximum in [('vibration_mm_s', 100), ('current_a', 1000)]:
        measurement = data.get(name)
        if measurement is not None and (isinstance(measurement, bool) or not isinstance(measurement, (int, float))
                or not math.isfinite(measurement) or not 0 <= measurement <= maximum):
            raise ValueError(f'Mesure invalide : {name}')
    for name in ('acceleration_x_m_s2', 'acceleration_y_m_s2', 'acceleration_z_m_s2'):
        measurement = data.get(name)
        if measurement is not None and (isinstance(measurement, bool) or not isinstance(measurement, (int, float))
                or not math.isfinite(measurement) or not -200 <= measurement <= 200):
            raise ValueError(f'Mesure invalide : {name}')
    if data.get('running') is not None and not isinstance(data['running'], bool):
        raise ValueError('Etat running : true, false ou null attendu')
    quantity = data.get('produced_quantity')
    cycle = data.get('cycle_time_s')
    if quantity is not None and (type(quantity) is not int or not 0 <= quantity <= 1000000):
        raise ValueError('Quantite produite invalide')
    if cycle is not None and (isinstance(cycle, bool) or not isinstance(cycle, (int, float))
                              or not 0 < cycle <= 86400 or quantity == 0):
        raise ValueError('Duree de cycle invalide')
    if data.get('running') is False and (quantity or cycle is not None):
        raise ValueError('Production impossible pendant un arret')
    if minute > twin['horizon']:
        raise ValueError('Horizon de simulation atteint')
    timestamp = datetime.fromisoformat(twin['origin']) + timedelta(minutes=minute)
    if policy_mode not in {'REVIEW', 'AUTO_STOP'}:
        raise ValueError('Politique inconnue : choisir REVIEW ou AUTO_STOP')
    return {'readings': [{'id': reading_id, 'machine_id': machine, 'source': 'IMPORTED',
            'timestamp': timestamp.isoformat(), 'time': minute, **data}],
            'policy_mode': policy_mode}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--topic', required=True, help='Topic exact, unique pour votre demonstration')
    parser.add_argument('--machine', default='M2')
    parser.add_argument('--broker', default='broker.hivemq.com')
    parser.add_argument('--port', type=int, default=1883)
    parser.add_argument('--api', default='http://127.0.0.1:8000/api')
    parser.add_argument('--min-seconds', type=float, default=5)
    parser.add_argument('--policy-mode', choices=('AUTO_STOP', 'REVIEW'), default='AUTO_STOP',
                        help='AUTO_STOP crée automatiquement un événement uniquement pour un arrêt capteur admissible ; REVIEW demande une confirmation')
    parser.add_argument('--indexed-start-minute', type=int, default=None,
                        help='Synchroniser les machines avec sample_index et cette minute de depart')
    parser.add_argument('--expected-revision', type=int, default=None)
    parser.add_argument('--expected-plan-id', default=None)
    args = parser.parse_args()
    if not args.topic.strip() or '+' in args.topic or '#' in args.topic or args.min_seconds < 1 or (args.indexed_start_minute is not None and args.indexed_start_minute < 0):
        parser.error('Utiliser un topic exact et un intervalle d au moins une seconde.')
    api = httpx.Client(base_url=args.api.rstrip('/')+'/', timeout=10, trust_env=False)
    try:
        twin_response = api.get('twin'); twin_response.raise_for_status()
        twin = twin_response.json()
        if args.machine not in {m['id'] for m in twin['machines']}:
            raise ValueError('Machine inconnue')
        response = api.get('telemetry/status'); response.raise_for_status()
        minute = next_minute(twin, response.json(), args.machine)
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        print(f'API indisponible ou mal configuree : {exc}', file=sys.stderr)
        return 1
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id='ipr-'+uuid4().hex)
    last_forward = 0.0
    fatal_error = False

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            print(f'Connexion MQTT refusee : {reason_code}', flush=True)
            return
        client.subscribe(args.topic, qos=1)
        print(f'Connecte. Topic : {args.topic} ; machine : {args.machine}.', flush=True)

    def on_message(client, userdata, msg):
        nonlocal minute, last_forward, fatal_error
        if msg.retain:
            print('Message retenu ignore.', flush=True)
            return
        now = time.monotonic()
        if now - last_forward < args.min_seconds:
            print('Mesure ignoree : intervalle minimal.', flush=True)
            return
        try:
            # Refresh the twin to respect the applied event clock and current horizon.
            response = api.get('twin'); response.raise_for_status()
            current = response.json()
            if (args.expected_revision is not None and current['revision'] != args.expected_revision) or (args.expected_plan_id is not None and current.get('applied_version_id') != args.expected_plan_id):
                raise ValueError('Etat ou planning modifie : replay obsolete, mesure refusee')
            response = api.get('telemetry/status'); response.raise_for_status()
            status = response.json()
            next_available = next_minute(current, status, args.machine)
            raw = msg.payload
            if args.indexed_start_minute is not None:
                minute, raw = indexed_sample(raw, args.indexed_start_minute)
                if minute < next_available:
                    raise ValueError('Mesure ancienne, deja recue ou anterieure a l horloge de production')
            else:
                minute = max(minute, next_available)
            payload = reading_payload(raw, args.machine, current, minute, 'wokwi-'+uuid4().hex,
                                      policy_mode=args.policy_mode)
            if args.expected_revision is not None:
                payload['expected_revision'] = args.expected_revision
            if args.expected_plan_id is not None:
                payload['expected_plan_id'] = args.expected_plan_id
            stream = next((s for s in status['streams'] if s['machine_id'] == args.machine
                           and s['source'] == 'IMPORTED'), None)
            if stream:
                payload['config'] = stream['config']
            result = api.post('telemetry/ingest', json=payload)
            result.raise_for_status()
            print(f"{args.machine} - minute simulee {minute} : {payload['readings'][0]['temperature_c']} C ; alertes : {len(result.json()['alerts'])}", flush=True)
            minute += 1
            last_forward = now
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            detail = ''
            if status == 422:
                try:
                    errors = exc.response.json().get('detail', [])
                    if isinstance(errors, list):
                        detail = '; '.join(f"{'.'.join(map(str, e.get('loc', [])))}: {e.get('msg', 'invalide')}" for e in errors if isinstance(e, dict))
                except ValueError:
                    pass
            print(f'Mesure non enregistree : erreur API {status}' + (f' ({detail})' if detail else ''), file=sys.stderr, flush=True)
            if args.expected_revision is not None and status in (409, 422):
                print('Replay arrete : corriger le conflit ou les donnees avant de relancer.', file=sys.stderr, flush=True)
                fatal_error = True
                client.disconnect()
        except (ValueError, KeyError, json.JSONDecodeError, httpx.HTTPError) as exc:
            print(f'Mesure non enregistree : {exc}', file=sys.stderr, flush=True)

    client.on_connect = on_connect
    client.on_message = on_message
    try:
        client.connect(args.broker, args.port, keepalive=60)
        client.loop_forever(retry_first_connection=True)
    except KeyboardInterrupt:
        print('\nConnecteur arrete.')
    except OSError as exc:
        print(f'Connexion MQTT impossible : {exc}', file=sys.stderr)
        return 1
    finally:
        client.disconnect()
        api.close()
    return 1 if fatal_error else 0


if __name__ == '__main__':
    raise SystemExit(main())
