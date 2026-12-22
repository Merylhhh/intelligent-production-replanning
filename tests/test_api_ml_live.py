"""Routes ML automatiques : source simulée par un double, aucune base, aucun réseau."""
from datetime import datetime, timedelta, timezone

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from app.api.routes import ml as routes
from app.database.database import get_session
from app.main import app
from app.ml import model_manager
from app.ml.live import FOUR_MACHINES_DIRECT_ABSENT, LivePredictor, ModelCache, PredictionHistory
from app.ml.preprocessing import CLASSES

NORMAL = dict(temperature_c=65.0, vibration_mm_s=2.0, current_a=12.0, acceleration_x_m_s2=0.1,
              acceleration_y_m_s2=0.1, acceleration_z_m_s2=9.81, cycle_time_s=30.0,
              pieces_per_min=2.0, running=True)
FOUR_MACHINES = dict(temperature_c=61.0, vibration_mm_s=2.0, cycle_time_s=30.1, running=True)


def row(reading_id, age, payload):
    stamp = datetime.now(timezone.utc) - timedelta(seconds=age)
    return dict(reading_id=reading_id, observed_at=stamp, recorded_at=stamp, payload=payload)


@pytest.fixture
def client(monkeypatch, tmp_path):
    seen = {"queries": [], "session": None}
    data = {"WOKWI": {"M1": row("wokwi:M1:1", 1, dict(NORMAL, temperature_c=95.0)),
                      "M2": row("wokwi:M2:1", 1, FOUR_MACHINES),
                      "M3": row("wokwi:M3:1", 30, NORMAL)},
            "GENERATOR": {"M1": row("gen:M1:1", 1, NORMAL)}}
    sentinel = object()

    def fetch(session, source, machines):
        seen["queries"].append(source)
        seen["session"] = session
        return {m: r for m, r in data[source].items() if m in machines}

    predictor = LivePredictor(ModelCache().get, PredictionHistory(tmp_path), stale_after=5.0, memo_seconds=0)
    monkeypatch.setattr(routes, "fetch_latest", fetch)
    monkeypatch.setattr(routes, "get_predictor", lambda: predictor)
    monkeypatch.setattr(routes, "_fallback_active", lambda: True)
    app.dependency_overrides[get_session] = lambda: sentinel
    try:
        yield TestClient(app), seen, sentinel, predictor
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_default_source_is_wokwi_and_four_machines_are_returned(client):
    http, seen, sentinel, _ = client
    response = http.post("/api/ml/predict/latest", json={})
    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "WOKWI" and body["advisory_only"] is True
    assert "simulées" in body["warning"] and body["fallback_active"] is True
    assert [m["machine_id"] for m in body["machines"]] == ["M1", "M2", "M3", "M4"]
    assert seen["queries"] == ["WOKWI"] and seen["session"] is sentinel
    assert all(m["advisory_only"] is True and m["source"] == "WOKWI" for m in body["machines"])
    assert all("inputs" not in m for m in body["machines"])


def test_statuses_freshness_and_explicit_insufficient(client):
    m1, m2, m3, m4 = client[0].post("/api/ml/predict/latest", json={"source": "WOKWI"}).json()["machines"]
    assert (m1["status"], m1["freshness"], m1["predicted_class"]) == ("OK", "FRESH", "thermique")
    assert m1["predicted_class"] in CLASSES and m1["reading_id"] == "wokwi:M1:1"
    assert m1["observed_at"] and m1["recorded_at"] and 0 <= m1["age_seconds"] < 5
    assert (m2["status"], m2["predicted_class"]) == ("INSUFFICIENT", None)
    assert set(m2["missing_features"]) == FOUR_MACHINES_DIRECT_ABSENT
    assert (m3["status"], m3["freshness"], m3["predicted_class"]) == ("STALE", "STALE", None)
    assert (m4["status"], m4["freshness"]) == ("NO_DATA", "NO_DATA")


def test_generator_is_explicit_and_never_substitutes_wokwi(client):
    http, seen, _, _ = client
    wokwi = http.post("/api/ml/predict/latest", json={"source": "WOKWI"}).json()["machines"]
    generator = http.post("/api/ml/predict/latest", json={"source": "GENERATOR"}).json()
    assert generator["source"] == "GENERATOR"
    assert {m["source"] for m in generator["machines"]} == {"GENERATOR"}
    assert wokwi[2]["status"] == "STALE"  # inchangé : le secours ne comble pas Wokwi
    assert seen["queries"] == ["WOKWI", "GENERATOR"]


@pytest.mark.parametrize("payload", [{"source": "IMPORTED"}, {"source": "AUTO"}, {"readings": []},
                                     {"source": "WOKWI", "fault_label": "thermique"}])
def test_request_is_strict(client, payload):
    assert client[0].post("/api/ml/predict/latest", json=payload).status_code == 422


def test_missing_model_returns_503(client, monkeypatch, tmp_path):
    http, _, _, predictor = client
    monkeypatch.setattr(routes, "get_predictor", lambda: LivePredictor(
        ModelCache(tmp_path / "vide").get, PredictionHistory(tmp_path / "h"), stale_after=5.0))
    response = http.post("/api/ml/predict/latest", json={})
    assert response.status_code == 503 and "modele" in response.json()["detail"].lower()


def test_history_endpoint_filters_and_limits(client):
    http = client[0]
    http.post("/api/ml/predict/latest", json={"source": "WOKWI"})
    http.post("/api/ml/predict/latest", json={"source": "GENERATOR"})
    body = http.get("/api/ml/history", params={"source": "GENERATOR", "limit": 3}).json()
    assert body["advisory_only"] is True and len(body["records"]) <= 3 and body["records"]
    assert {r["source"] for r in body["records"]} == {"GENERATOR"}
    assert body["storage"]["persisted"] is True
    assert "fault" not in str(body["records"])
    only_m1 = http.get("/api/ml/history", params={"machine_id": "M1"}).json()["records"]
    assert {r["machine_id"] for r in only_m1} == {"M1"}
    assert http.get("/api/ml/history", params={"limit": 0}).status_code == 422
    assert http.get("/api/ml/history", params={"limit": 501}).status_code == 422
    assert http.get("/api/ml/history", params={"source": "IMPORTED"}).status_code == 422


def test_model_features_are_unchanged():
    from app.ml.preprocessing import FEATURES
    model, metadata, _ = model_manager.load()
    assert list(model.feature_names_in_) == FEATURES == metadata["features"]
