"""Configurer une base de test distincte, migrer et lancer pytest sans exposer d'URL."""
import os
from pathlib import Path
import subprocess
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sqlalchemy import create_engine,text
from sqlalchemy.engine import make_url
from app.config import load_settings,PROJECT_ROOT


def prepare_test_database() -> str:
    settings = load_settings()
    if not settings.database_url:
        raise ValueError('Configurer DATABASE_URL localement.')
    primary = make_url(settings.database_url)
    configured = settings.test_database_url
    target = make_url(configured) if configured and '<' not in configured else primary.set(database=primary.database+'_test')
    if target.drivername != 'postgresql+psycopg' or not target.database.endswith('_test'):
        raise ValueError('La base de test doit etre PostgreSQL et son nom finir par _test.')
    if target.database == primary.database:
        raise ValueError('Les bases principale et de test doivent etre distinctes.')
    admin = create_engine(target.set(database='postgres'),isolation_level='AUTOCOMMIT',
                          hide_parameters=True,connect_args={'connect_timeout':5})
    try:
        with admin.connect() as connection:
            exists = connection.execute(text('select 1 from pg_database where datname=:name'),{'name':target.database}).scalar()
            if not exists:
                quoted = admin.dialect.identifier_preparer.quote_identifier(target.database)
                connection.exec_driver_sql('CREATE DATABASE '+quoted)
                print('Base de test distincte creee.',flush=True)
    finally:
        admin.dispose()
    return target.render_as_string(hide_password=False)


def main() -> int:
    try:
        target = prepare_test_database()
    except Exception as error:
        print(f'Preparation PostgreSQL impossible ({type(error).__name__}). Configurer TEST_DATABASE_URL ou les droits CREATE DATABASE.',file=sys.stderr)
        return 2
    env = dict(os.environ,TEST_DATABASE_URL=target)
    # pytest applique lui-meme Alembic a TEST_DATABASE_URL, jamais a la base principale.
    return subprocess.run([sys.executable,'-m','pytest',*(sys.argv[1:] or ['-v'])],env=env,cwd=PROJECT_ROOT).returncode


if __name__ == '__main__':
    raise SystemExit(main())
