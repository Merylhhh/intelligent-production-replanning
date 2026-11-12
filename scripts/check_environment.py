"""Diagnostic sans secret ; aucun telechargement, aucune modification du venv."""
from importlib import metadata, util
import json
import shutil
import sys

PACKAGES = {'fastapi':'fastapi','uvicorn':'uvicorn','pydantic':'pydantic','sqlalchemy':'sqlalchemy',
            'psycopg':'psycopg','alembic':'alembic','python-dotenv':'dotenv','ortools':'ortools',
            'pandas':'pandas','numpy':'numpy','simpy':'simpy','streamlit':'streamlit','plotly':'plotly',
            'httpx':'httpx','python-multipart':'multipart','pytest':'pytest'}


def diagnose() -> dict:
    available,missing = {},[]
    for distribution,module in PACKAGES.items():
        try:
            version = metadata.version(distribution)
            if util.find_spec(module) is None:
                raise metadata.PackageNotFoundError(distribution)
            available[distribution] = version
        except (metadata.PackageNotFoundError,ModuleNotFoundError):
            missing.append(distribution)
    return dict(python=sys.version.split()[0],executable=sys.executable,
                installed=available,missing=missing,psql_in_path=bool(shutil.which('psql')))


if __name__ == '__main__':
    print(json.dumps(diagnose(),indent=2))
