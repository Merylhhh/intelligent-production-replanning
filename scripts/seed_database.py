"""Initialisation non destructive, apres alembic upgrade head."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.database.database import session_factory
from app.services.workflow import Workflow
from app.config import load_settings


def main():
    with session_factory()() as session, session.begin():
        factory = Workflow(session).seed()
    target = load_settings().synthetic_data_path
    target.mkdir(parents=True,exist_ok=True)
    path = target / "factory.json"
    if not path.exists():
        path.write_text(factory.model_dump_json(indent=2),encoding="utf-8")
    print(f"Usine initialisee ou preservee : {len(factory.machines)} machines, {len(factory.orders)} commandes.")


if __name__ == "__main__":
    main()
