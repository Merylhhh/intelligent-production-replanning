"""Demonstration API/PostgreSQL reelle sur base de test, donnees annulees a la fin."""
import argparse
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sqlalchemy import create_engine,select,func
from sqlalchemy.orm import Session
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from app.config import PROJECT_ROOT
from app.database.database import get_session
from app.main import app
from app.models.entities import SensorReadingRow,EventRow,ValidationRow
from app.services.workflow import Workflow
from scripts.run_tests import prepare_test_database


def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--accept-demo-plans',action='store_true',help='Autoriser les deux decisions ACCEPT de cette demonstration isolee')
    args=parser.parse_args()
    if not args.accept_demo_plans:
        parser.error('Ajouter --accept-demo-plans pour autoriser les decisions de demonstration sur la base de test uniquement.')
    url=prepare_test_database()
    with patch.dict(os.environ,{'DATABASE_URL':url}):
        command.upgrade(Config(str(PROJECT_ROOT/'alembic.ini')),'head')
    engine=create_engine(url,hide_parameters=True,connect_args={'connect_timeout':5})
    with engine.connect() as connection:
        transaction=connection.begin()
        session=Session(bind=connection,join_transaction_mode='create_savepoint',expire_on_commit=False)
        try:
            flow=Workflow(session)
            flow.seed()
            if flow.repo.current() is not None:
                raise RuntimeError('La base de test contient deja une reference : utiliser une base de test distincte vide, sans effacer son historique.')
            app.dependency_overrides[get_session]=lambda:session
            with TestClient(app) as client:
                def call(method,path,**kwargs):
                    response=client.request(method,'/api'+path,**kwargs)
                    if response.is_error:
                        raise RuntimeError(f'Echec du parcours a {path} : HTTP {response.status_code}')
                    return response.json()
                initial=call('POST','/schedules/generate',json={'method':'CP-SAT','seconds':2})
                if initial['state']!='PROPOSED':
                    raise RuntimeError('CP-SAT initial sans solution exploitable : '+str(initial['plan']['explanation']))
                call('POST',f"/schedules/{initial['id']}/accept",json={'comment':'Decision explicite de demonstration initiale'})
                task=next(t for t in initial['plan']['tasks'] if t['machine_id']=='M2')
                ingestion=call('POST','/telemetry/simulate',json=dict(machine_id='M2',scenario='STOP',
                    start_time=task['start']+1,policy_mode='AUTO_STOP'))
                alert=next(a for a in ingestion['alerts'] if a['type']=='SENSOR_STOP')
                event_id=alert['event_id']
                if not event_id:
                    raise RuntimeError('La politique n a pas cree d evenement : '+str(alert['policy']))
                proposed=call('POST',f'/events/{event_id}/replan',json={'method':'CP-SAT','seconds':2})
                if proposed['state']!='PROPOSED':
                    raise RuntimeError('Replanification sans solution exploitable')
                comparison=call('GET','/schedules/compare',params={'before_id':initial['id'],'after_id':proposed['id']})
                assert call('GET','/schedules/current')['id']==initial['id']
                call('POST',f"/schedules/{proposed['id']}/accept",json={'comment':'Decision explicite de demonstration apres arret simule'})
                assert call('GET','/schedules/current')['id']==proposed['id']
                report=dict(database='DISTINCT_POSTGRESQL_TEST_DATABASE',source='SIMULATED',hardware_connected=False,
                    initial_status=initial['plan']['status'],replan_status=proposed['plan']['status'],
                    readings=session.scalar(select(func.count()).select_from(SensorReadingRow)),
                    events=session.scalar(select(func.count()).select_from(EventRow)),
                    human_demo_decisions=session.scalar(select(func.count()).select_from(ValidationRow)),
                    changes=len(comparison['changes']),before=initial['kpis'],after=proposed['kpis'],
                    production_database_changed=False,test_data_rolled_back=True)
                folder=PROJECT_ROOT/'outputs'/'reliability'
                folder.mkdir(parents=True,exist_ok=True)
                (folder/'demo_sensor_pipeline.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
                print(json.dumps(report,indent=2))
        finally:
            app.dependency_overrides.clear()
            session.close()
            transaction.rollback()
    engine.dispose()
    return 0


if __name__=='__main__':
    raise SystemExit(main())
