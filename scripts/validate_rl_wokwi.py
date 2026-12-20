"""Interactive Wokwi validation on a fresh local synthetic API. No automatic acceptance."""
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.run_plan_driven_wokwi import run_replay, Fault


def check(response):
    response.raise_for_status()
    return response.json()


def compare(api, event_id):
    path = f'events/{event_id}/replan'
    assisted = check(api.post(path, json={'mode':'ASSISTED'}))
    baseline = check(api.post(path, json={'mode':'MANUAL', 'method':'CP-SAT'}))
    for key in ('parent_id', 'basis_revision', 'event_id'):
        if assisted[key] != baseline[key]:
            raise ValueError('Références différentes')
    for row in (assisted, baseline):
        if row['state'] != 'PROPOSED' or not row['kpis']:
            raise ValueError('Proposition invalide : ' + row['id'])
    if check(api.get('schedules/current'))['id'] != assisted['parent_id']:
        raise ValueError('Référence modifiée')
    return assisted, baseline


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    url = f'http://127.0.0.1:{port}/api'
    with httpx.Client(base_url=url+'/', trust_env=False, timeout=330) as api:
        twin = check(api.get('twin'))
        if (not twin['synthetic'] or twin['now'] or check(api.get('events')) or
                check(api.get('telemetry/readings')) or check(api.get('schedules/history'))):
            raise ValueError('Utiliser une base de démonstration synthétique vierge, initialisée.')
        ref = check(api.post('schedules/generate', json={'method':'EDD'}))
        print(ref['id'], ref['kpis'])
        if ref['state'] != 'PROPOSED' or input('Accepter EDD et lancer Wokwi ? OUI : ') != 'OUI':
            return
        check(api.post(f"schedules/{ref['id']}/accept", json={'comment':'Démo Wokwi'}))
        if run_replay(url, 11, faults=(Fault('M2','FAILURE',10,1),), policy_mode='REVIEW'):
            raise SystemExit('Simulation interrompue avant confirmation.')
        rows = check(api.get('telemetry/readings'))
        points = {(r['machine_id'], r['time']) for r in rows if r['id'].startswith('wokwi-')}
        if points != {(m,t) for m in ('M1','M2','M3','M4') for t in range(1,12)}:
            raise ValueError('Mesures Wokwi incomplètes')
        alert, = [a for a in check(api.get('telemetry/alerts')) if a['resource_id']=='M2'
                  and a['time']==11 and a['type']=='SENSOR_STOP' and a['source']=='IMPORTED']
        path = f"telemetry/alerts/{alert['id']}"
        review = check(api.get(path+'/review'))['policy']['stop_review']
        print('M2 · minute 11 · estimation en minutes', review['duration_minutes'])
        if input('Confirmer cet arrêt ? OUI : ') != 'OUI':
            return
        event = check(api.post(path+'/event', json={k:review[k] for k in ('duration_minutes','review_id')}))
        proposal, baseline = compare(api, event['event_id'])
        print('Assistance', proposal['configuration']['rl'], proposal['kpis'])
        print('CP-SAT', baseline['id'], baseline['kpis'])
        choice = input('Proposition assistée : ACCEPTER / REJETER / Entrée pour différer : ')
        action = {'ACCEPTER':'accept', 'REJETER':'reject'}.get(choice)
        if action:
            result = check(api.post(f"schedules/{proposal['id']}/{action}", json={'comment':'Démo Wokwi'}))
            print(result['id'], result['state'])


if __name__ == '__main__':
    main()
