"""Migrations PostgreSQL ; l'URL n'est jamais ecrite dans alembic.ini."""
from alembic import context
from sqlalchemy import create_engine
from app.config import load_settings
from app.models.entities import Base

url = load_settings().database_url
if not url:
    raise RuntimeError("DATABASE_URL absent")

if context.is_offline_mode():
    context.configure(url=url,target_metadata=Base.metadata,literal_binds=True,
                      dialect_opts={"paramstyle":"named"})
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(url,hide_parameters=True,connect_args={"connect_timeout":5})
    with engine.connect() as connection:
        context.configure(connection=connection,target_metadata=Base.metadata,compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
