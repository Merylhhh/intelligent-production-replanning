"""Contrats HTTP et enchaînement des décisions sur PostgreSQL."""

import pytest
from fastapi.testclient import TestClient

from app.database.database import get_session
from app.main import app
from app.services.workflow import Workflow


@pytest.fixture
def client(db, monkeypatch):
    Workflow(db).seed()
    monkeypatch.setitem(app.dependency_overrides, get_session, lambda: db)
    return TestClient(app)


@pytest.mark.parametrize(
    "path",
    [
        "/history/day?day=2026-02-29",
        "/history/day?day=2026-01-01&page=0",
        "/history/day?day=2026-01-01&alert_page=0",
        "/history/day.csv?day=invalid",
    ],
)
def test_bad_history_inputs(client, path):
    response = client.get("/api" + path)
    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["detail"][0]["loc"][0] == "query"


def test_decisions_are_exclusive(client):
    base = "/api/schedules"
    assert client.get(base + "/current").status_code == 404
    for invalid in ({"method": "XYZ"}, {"seconds": -1}):
        assert client.post(base + "/generate", json=invalid).status_code == 422
    assert client.get(base + "/history").json() == []
    proposals = []
    for method in ("EDD", "ATC"):
        result = client.post(base + "/generate", json={"method": method})
        assert result.status_code == 201
        item = result.json()
        assert item["state"] == "PROPOSED" and len(item["plan"]["tasks"]) == 12
        proposals.append(base + "/" + item["id"])
    accepted = client.post(proposals[0] + "/accept", json={"comment": "Choix"})
    assert accepted.status_code == 200
    for path in (proposals[1] + "/accept", proposals[0] + "/reject"):
        conflict = client.post(path, json={"comment": "Trop tard"})
        assert conflict.status_code == 409 and isinstance(conflict.json()["detail"], str)
    assert client.get(base + "/current").json()["plan"] == accepted.json()["plan"]
    assert client.delete(base + "/current").status_code == 405


def test_invalid_order_import_is_atomic(client):
    before = client.get("/api/orders").json()
    body = b"id,product_id,quantity,received,deadline,priority\nQA1,P1,5,0,60,2\nQA2,P1,-1,0,60,2\n"
    response = client.post("/api/orders/import", files={"file": ("orders.csv", body, "text/csv")})
    assert response.status_code == 422
    assert client.get("/api/orders").json() == before
