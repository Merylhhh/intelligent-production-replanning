"""Sessions SQLAlchemy PostgreSQL uniquement ; aucun repli SQLite."""
from functools import lru_cache
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from app.config import load_settings


@lru_cache
def session_factory() -> sessionmaker[Session]:
    url = load_settings().database_url
    if not url:
        raise RuntimeError("Configurer DATABASE_URL dans .env (voir .env.example)")
    engine = create_engine(url, pool_pre_ping=True, hide_parameters=True,
                           connect_args={"connect_timeout": 5})
    return sessionmaker(engine, expire_on_commit=False)


def get_session():
    """Une transaction par requete, rollback a l'erreur."""
    with session_factory()() as session:
        with session.begin():
            yield session
