"""Integration exclusivement sur une base PostgreSQL de test explicitement configuree."""
import os
import pytest
pytest.importorskip('sqlalchemy',reason='SQLAlchemy absent')
pytest.importorskip('psycopg',reason='Psycopg absent')
pytest.importorskip('alembic.command',reason='Alembic absent')
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from alembic import command
from alembic.config import Config
from app.config import load_settings, PROJECT_ROOT
from app.models.entities import Base, VersionRow, EventRow, ValidationRow, OrderRow
from app.services.workflow import Workflow, ConflictError
from app.schemas.domain import SolveRequest, EventInput


@pytest.fixture
def db(monkeypatch):
    settings = load_settings()
    url = settings.test_database_url
    if not url or '<' in url:
        pytest.skip('TEST_DATABASE_URL absent ou non configure ; aucune base de remplacement')
    parsed = make_url(url)
    if parsed.drivername != 'postgresql+psycopg' or not (parsed.database or '').endswith('_test'):
        pytest.fail('La base de test doit etre PostgreSQL et son nom doit finir par _test')
    if settings.database_url and parsed.database == make_url(settings.database_url).database:
        pytest.fail('La base de test doit etre distincte de la base principale')
    monkeypatch.setenv('DATABASE_URL',url)
    config = Config(str(PROJECT_ROOT/'alembic.ini'))
    command.upgrade(config,'head')
    engine = create_engine(url,hide_parameters=True,connect_args={'connect_timeout':5})
    # Every test rolls back, without DROP DATABASE or TRUNCATE.
    with engine.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection,join_transaction_mode='create_savepoint',expire_on_commit=False)
        try:
            yield session
        finally:
            session.close()
            transaction.rollback()
    engine.dispose()


def test_migration_tables_and_relations(db):
    tables = set(inspect(db.connection()).get_table_names())
    assert set(Base.metadata.tables) <= tables
    assert inspect(db.connection()).get_foreign_keys('production_operations')
    flow = Workflow(db)
    assert len(flow.seed().orders) == 12
    assert len(flow.seed().orders) == 12


def test_accept_reject_and_replanning(db):
    flow = Workflow(db)
    flow.seed()
    initial = flow.propose(SolveRequest(method='EDD'))
    assert flow.repo.current() is None
    flow.decide(initial['id'],True,'Initial accepte')
    event = flow.receive_event(EventInput(type='MACHINE_DOWN',resource_id='M2',time=50,duration=120))
    proposed = flow.propose(SolveRequest(method='ATC'),event['id'])
    flow.decide(proposed['id'],False,'Essayer une autre methode')
    assert flow.repo.current().id == initial['id']
    accepted = flow.propose(SolveRequest(method='EDD'),event['id'])
    flow.decide(accepted['id'],True,'Reprise validee')
    assert flow.repo.current().id == accepted['id']
    assert flow.repo.event(event['id']).status == 'RESOLVED'
    assert flow.twin()['applied_plan_stale'] is False
    assert len(list(db.scalars(select(ValidationRow)))) >= 3


def test_stale_proposal_rejected(db):
    flow = Workflow(db)
    flow.seed()
    a = flow.propose(SolveRequest(method='EDD'))
    b = flow.propose(SolveRequest(method='ATC'))
    flow.decide(a['id'],True,'A')
    with pytest.raises(ConflictError):
        flow.decide(b['id'],True,'B obsolete')


def test_failure_does_not_replace_reference(db):
    flow = Workflow(db)
    flow.seed()
    a = flow.propose(SolveRequest(method='EDD'))
    flow.decide(a['id'],True,'Initial')
    event = flow.receive_event(EventInput(type='MACHINE_DOWN',resource_id='M2',time=50,duration=120))
    data = flow.repo.load().model_dump()
    for machine in data['machines']:
        machine['calendar'] = [{'start':0,'end':1}]
    from app.schemas.domain import Factory
    flow.repo.save(Factory.model_validate(data))
    result = flow.propose(SolveRequest(method='EDD'),event['id'])
    assert result['state'] == 'FAILED'
    assert flow.repo.current().id == a['id']


def test_api_cycle(db):
    pytest.importorskip('fastapi')
    pytest.importorskip('httpx')
    pytest.importorskip('multipart')
    from fastapi.testclient import TestClient
    from app.main import app
    from app.database.database import get_session
    Workflow(db).seed()
    app.dependency_overrides[get_session] = lambda: db
    try:
        with TestClient(app) as client:
            assert len(client.get('/api/machines').json()) == 4
            assert client.post('/api/events',json={'type':'MACHINE_DOWN','time':0}).status_code == 422
            response = client.post('/api/schedules/generate',json={'method':'EDD'})
            assert response.status_code == 201,response.text
            version = response.json()['id']
            assert client.post(f'/api/schedules/{version}/accept',json={'comment':'test'}).status_code == 200
            assert client.get('/api/schedules/current').json()['id'] == version
            event = client.post('/api/events',json=dict(type='MACHINE_DOWN',resource_id='M2',time=50,duration=120))
            assert event.status_code == 201,event.text
            proposal = client.post(f"/api/events/{event.json()['id']}/replan",json={'method':'ATC'})
            assert proposal.status_code == 201,proposal.text
            assert client.get(f'/api/exports/{version}/schedule').status_code == 200
            assert client.get('/api/twin').json()['applied_plan_stale']
    finally:
        app.dependency_overrides.clear()
