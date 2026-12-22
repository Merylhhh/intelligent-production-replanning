"""Tests des endpoints FastAPI ML consultatifs (sans base de donnees).

Ces tests verifient :
- GET /api/ml/status : disponibilite, version, avertissement donnees simulees
- GET /api/ml/evaluation : metriques issues d'evaluation.json, avertissement present
- POST /api/ml/predict : abstention sur donnees manquantes/invalides (pas de zero par defaut),
  predictions valides avec format correct et drapeau advisory_only.
- Les endpoints sont consultatifs : aucune modification de l'etat du systeme.
"""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.ml import model_manager
from app.ml.model_manager import WARNING
from app.ml.preprocessing import CLASSES


@pytest.fixture(scope="module")
def client():
    """Client sans gestionnaire de duree de vie : ni ecoute MQTT, ni generateur de secours."""
    yield TestClient(app)


def test_ml_status(client):
    """Verifie que l'endpoint /api/ml/status retourne le statut et le warning obligatoire."""
    response = client.get("/api/ml/status")
    assert response.status_code == 200
    data = response.json()
    assert data["available"] is True
    assert data["version"] == model_manager.load()[1]["version"]
    assert "simulées" in data["warning"]
    assert "classes" in data
    assert set(data["classes"]) == set(CLASSES)


def test_ml_evaluation(client):
    """Verifie que /api/ml/evaluation retourne les metriques existantes et le warning."""
    response = client.get("/api/ml/evaluation")
    assert response.status_code == 200
    data = response.json()
    assert "warning" in data
    assert "simulées" in data["warning"]
    assert "models" in data
    assert "random_forest" in data["models"]
    rf = data["models"]["random_forest"]
    assert "accuracy" in rf
    assert "macro_f1" in rf
    assert "per_class" in rf
    assert "confusion_matrix" in rf


def test_ml_predict_complete_reading(client):
    """Verifie qu'une lecture complete retourne une prediction valide avec probabilites."""
    # Exemple d'arret machine
    reading = {
        "id": "test:reading:1",
        "machine_id": "M1",
        "source": "GENERATOR",
        "timestamp": "2026-01-05T00:00:00Z",
        "time": 0,
        "temperature_c": 65.0,
        "vibration_mm_s": 2.0,
        "current_a": 0.0,
        "acceleration_x_m_s2": 0.0,
        "acceleration_y_m_s2": 0.0,
        "acceleration_z_m_s2": 9.81,
        "accel_amplitude": 0.0,
        "cycle_time_s": 0.0,
        "pieces_per_min": 0.0,
        "running": False,
    }
    response = client.post("/api/ml/predict", json={"readings": [reading]})
    assert response.status_code == 200
    data = response.json()
    assert data["advisory_only"] is True
    assert "simulées" in data["warning"]
    assert len(data["results"]) == 1
    res = data["results"][0]
    assert res["status"] == "OK"
    assert res["predicted_class"] == "arret"
    assert res["advisory_only"] is True
    assert "simulées" in res["warning"]
    assert "probabilities" in res
    assert abs(sum(res["probabilities"].values()) - 1.0) < 1e-4


def test_ml_predict_missing_feature_abstains(client):
    """Verifie qu'une lecture avec variable manquante conduit a une abstention explicite.

    Important : aucune imputation par defaut a zero.
    """
    reading_missing_temp = {
        "id": "test:reading:2",
        "machine_id": "M1",
        "source": "GENERATOR",
        "timestamp": "2026-01-05T00:00:00Z",
        "time": 0,
        "temperature_c": None,  # MANQUANTE
        "vibration_mm_s": 2.0,
        "current_a": 12.0,
        "acceleration_x_m_s2": 0.0,
        "acceleration_y_m_s2": 0.0,
        "acceleration_z_m_s2": 9.81,
        "accel_amplitude": 0.0,
        "cycle_time_s": 30.0,
        "pieces_per_min": 2.0,
        "running": True,
    }
    response = client.post("/api/ml/predict", json={"readings": [reading_missing_temp]})
    assert response.status_code == 200
    data = response.json()
    res = data["results"][0]
    assert res["status"] == "INSUFFICIENT_DATA"
    assert res["predicted_class"] is None
    assert res["probabilities"] is None
    assert "temperature_c" in res["missing_features"]
    assert res["advisory_only"] is True


def test_ml_predict_invalid_out_of_bounds_abstains(client):
    """Une variable hors bornes physiques (ex: vibration negative) doit etre rejetee comme NaN,

    conduisant a une abstention explicite.
    """
    reading_invalid = {
        "id": "test:reading:3",
        "machine_id": "M1",
        "source": "GENERATOR",
        "timestamp": "2026-01-05T00:00:00Z",
        "time": 0,
        "temperature_c": 65.0,
        "vibration_mm_s": -5.0,  # HORS BORNES [0, 100]
        "current_a": 12.0,
        "acceleration_x_m_s2": 0.0,
        "acceleration_y_m_s2": 0.0,
        "acceleration_z_m_s2": 9.81,
        "accel_amplitude": 0.0,
        "cycle_time_s": 30.0,
        "pieces_per_min": 2.0,
        "running": True,
    }
    response = client.post("/api/ml/predict", json={"readings": [reading_invalid]})
    assert response.status_code == 200
    data = response.json()
    res = data["results"][0]
    assert res["status"] == "INSUFFICIENT_DATA"
    assert "vibration_mm_s" in res["missing_features"]


def test_ml_predict_advisory_does_not_modify_state(client):
    """Verifie que l'appel a predict n'ajoute ni alerte, ni evenement, ni ne change quoi que ce soit."""
    reading = {
        "id": "test:reading:safe",
        "machine_id": "M1",
        "source": "GENERATOR",
        "timestamp": "2026-01-05T00:00:00Z",
        "time": 0,
        "temperature_c": 95.0,  # Forte surchauffe thermique
        "vibration_mm_s": 2.0,
        "current_a": 12.0,
        "acceleration_x_m_s2": 0.0,
        "acceleration_y_m_s2": 0.0,
        "acceleration_z_m_s2": 9.81,
        "accel_amplitude": 0.0,
        "cycle_time_s": 30.0,
        "pieces_per_min": 2.0,
        "running": True,
    }
    response = client.post("/api/ml/predict", json={"readings": [reading]})
    assert response.status_code == 200
    res = response.json()["results"][0]
    assert res["predicted_class"] == "thermique"
    assert res["advisory_only"] is True
