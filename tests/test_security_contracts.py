"""Limites et confidentialité des erreurs sur des entrées synthétiques."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.database.database import get_session
from app.main import app


def test_error_does_not_expose_database_details(monkeypatch):
    def unavailable():
        raise SQLAlchemyError("SENSITIVE_TEST_VALUE")

    monkeypatch.setitem(app.dependency_overrides, get_session, unavailable)
    result = TestClient(app).get("/api/machines")
    assert result.status_code == 503
    assert "SENSITIVE_TEST_VALUE" not in result.text
    assert set(result.json()) == {"detail"}


@pytest.mark.parametrize("n", [2_000_001, 2_001_000])
def test_oversized_csv_is_rejected_before_processing(monkeypatch, n):
    monkeypatch.setitem(app.dependency_overrides, get_session, lambda: None)
    response = TestClient(app).post(
        "/api/orders/import", files={"file": ("orders.csv", b"a" * n, "text/csv")}
    )
    assert response.status_code == 422 and "2 Mo" in response.json()["detail"]
