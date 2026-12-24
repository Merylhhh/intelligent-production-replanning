"""Services réels sur ports locaux et schéma PostgreSQL jetable."""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.schema import CreateSchema, DropSchema

from app.config import load_settings


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Services:
    def __init__(self, env, log):
        self.env = env
        self.log = log
        self.children = []
        self.api_port = port()
        self.ui_port = port()
        self.api = f"http://127.0.0.1:{self.api_port}/api"
        self.ui = f"http://127.0.0.1:{self.ui_port}"
        env["API_URL"] = self.api.removesuffix("/api")

    def start(self, module, args, url):
        child = subprocess.Popen(
            [sys.executable, "-m", module, *args],
            env=self.env,
            stdout=self.log,
            stderr=subprocess.STDOUT,
        )
        self.children.append(child)
        deadline = time.monotonic() + 90
        with httpx.Client(trust_env=False) as client:
            while child.poll() is None and time.monotonic() < deadline:
                try:
                    if client.get(url).status_code == 200:
                        return
                except httpx.TransportError:
                    pass
                time.sleep(0.3)
        raise RuntimeError(f"Échec de {module}, consulter reports/services.log")

    def launch(self, ui=True):
        self.start(
            "uvicorn",
            ["app.main:app", "--host", "127.0.0.1", "--port", str(self.api_port), "--lifespan", "on"],
            self.api + "/health",
        )
        if ui:
            self.start(
                "streamlit",
                [
                    "run",
                    "dashboard/app.py",
                    "--server.headless=true",
                    "--server.address=127.0.0.1",
                    f"--server.port={self.ui_port}",
                    "--browser.gatherUsageStats=false",
                ],
                self.ui + "/_stcore/health",
            )

    def stop(self):
        while self.children:
            process = self.children.pop()
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


@pytest.fixture
def services(request, tmp_path):
    settings = load_settings()
    if not settings.test_database_url:
        pytest.fail("Configurer TEST_DATABASE_URL avant les tests système")
    url = make_url(settings.test_database_url)
    if (
        url.drivername != "postgresql+psycopg"
        or not (url.database or "").endswith("_test")
        or (settings.database_url and url.database == make_url(settings.database_url).database)
    ):
        pytest.fail("TEST_DATABASE_URL doit désigner une base distincte suffixée _test")
    schema = "qa_" + uuid4().hex
    env = dict(
        os.environ,
        IPR_SENSOR_INPUT="api-only",
        ML_HISTORY_DIR=str(tmp_path / "ml-history"),
        DATABASE_URL=url.update_query_dict({"options": f"-csearch_path={schema}"}).render_as_string(
            hide_password=False
        ),
    )
    engine = create_engine(url)
    Path("reports").mkdir(exist_ok=True)
    with engine.begin() as conn:
        conn.execute(CreateSchema(schema))
    try:
        with open("reports/services.log", "a", encoding="utf8") as log:
            stack = Services(env, log)
            try:
                for args in [["-m", "alembic", "upgrade", "head"], ["scripts/seed_database.py"]]:
                    subprocess.run([sys.executable, *args], env=env, check=True, stdout=log, stderr=log)
                stack.launch(ui=request.module.__name__.split(".")[-1] != "test_load")
                yield stack
            finally:
                stack.stop()
    finally:
        with engine.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        engine.dispose()
