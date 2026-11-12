"""Scenario bout en bout via l'API ; ne supprime aucune donnee existante."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import httpx
from app.config import load_settings


def main():
    with httpx.Client(base_url=load_settings().api_url+'/api/',timeout=330) as client:
        def call(method,path,**kwargs):
            response = client.request(method,path,**kwargs)
            if response.is_error:
                raise RuntimeError(f"Echec API {response.status_code} : {response.text}")
            return response.json()
        twin = call('GET','twin')
        if twin['now'] != 0 or twin['applied_version_id']:
            raise RuntimeError('Ce scenario exige une usine initialisee sans planning applique ; utiliser une base de demonstration distincte.')
        initial = call('POST','schedules/generate',json={'method':'CP-SAT','seconds':10})
        if initial['state'] != 'PROPOSED':
            raise RuntimeError(initial['plan']['explanation'])
        call('POST',f"schedules/{initial['id']}/accept",json={'comment':'Demonstration initiale'})
        m2 = [t for t in initial['plan']['tasks'] if t['machine_id']=='M2']
        instant = m2[0]['start']+1 if m2 else 50
        event = call('POST','events',json=dict(type='MACHINE_DOWN',resource_id='M2',time=instant,duration=120))
        proposed = call('POST',f"events/{event['id']}/replan",json={'method':'CP-SAT','seconds':10})
        if proposed['state'] != 'PROPOSED':
            raise RuntimeError(proposed['plan']['explanation'])
        comparison = call('GET','schedules/compare',params=dict(before_id=initial['id'],after_id=proposed['id']))
        print('KPI avant :',initial['kpis'])
        print('KPI apres :',proposed['kpis'])
        print('Operations modifiees :',len(comparison['changes']))
        call('POST',f"schedules/{proposed['id']}/accept",json={'comment':'Scenario panne M2 valide'})
        print('Scenario termine ; deux versions acceptees, panne et decisions conservees en PostgreSQL.')


if __name__ == '__main__':
    main()
