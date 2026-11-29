"""PostgreSQL de test uniquement : migrations une fois, donnees annulees par test."""
import os
from unittest.mock import patch
import pytest


@pytest.fixture(scope='session')
def test_engine():
    pytest.importorskip('sqlalchemy')
    pytest.importorskip('psycopg')
    from sqlalchemy import create_engine
    from sqlalchemy.engine import make_url
    from alembic import command
    from alembic.config import Config
    from app.config import load_settings,PROJECT_ROOT
    settings = load_settings()
    url = settings.test_database_url
    if not url or '<' in url:
        pytest.skip('TEST_DATABASE_URL absent ou non configure ; aucune base de remplacement')
    parsed = make_url(url)
    if parsed.drivername!='postgresql+psycopg' or not (parsed.database or '').endswith('_test'):
        pytest.fail('La base de test doit etre PostgreSQL et finir par _test')
    if settings.database_url and parsed.database==make_url(settings.database_url).database:
        pytest.fail('Les bases de test et principale doivent etre distinctes')
    with patch.dict(os.environ,{'DATABASE_URL':url}):
        command.upgrade(Config(str(PROJECT_ROOT/'alembic.ini')),'head')
    engine = create_engine(url,hide_parameters=True,connect_args={'connect_timeout':5})
    yield engine
    engine.dispose()


@pytest.fixture
def db(test_engine):
    from sqlalchemy.orm import Session
    with test_engine.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection,join_transaction_mode='create_savepoint',expire_on_commit=False)
        try:
            yield session
        finally:
            session.close()
            transaction.rollback()
