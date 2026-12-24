"""Endpoints ML consultatifs : aucune ecriture, aucun declenchement automatique de replanning.

Les resultats proviennent exclusivement de donnees simulees (GENERATOR) et ne constituent
pas des mesures industrielles validees.
"""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.database.database import get_session
from app.ml import model_manager
from app.ml.live import configured_machines, get_predictor
from app.ml.live_db import fetch_latest
from app.ml.model_manager import ModelUnavailable, WARNING
from app.ml.predict import predict
from app.ml.preprocessing import FEATURES

router = APIRouter()
DB = Annotated[Session, Depends(get_session)]


class ReadingInput(BaseModel):
    """Sous-ensemble des colonnes du contrat Reading necessaires au modele ML.

    Aucune valeur manquante n'est remplacee par zero : une lecture avec une variable
    invalide ou absente fait l'objet d'une abstention explicite.
    """
    id: str = Field(min_length=1, max_length=100)
    machine_id: str = Field(min_length=1, max_length=100)
    source: str = Field(default="GENERATOR", max_length=20)
    timestamp: str = Field(min_length=1)
    time: int = Field(ge=0, le=1000000)
    temperature_c: float | None = None
    acceleration_x_m_s2: float | None = None
    acceleration_y_m_s2: float | None = None
    acceleration_z_m_s2: float | None = None
    accel_amplitude: float | None = None
    vibration_mm_s: float | None = None
    cycle_time_s: float | None = None
    current_a: float | None = None
    pieces_per_min: float | None = None
    running: bool | None = None


class PredictRequest(BaseModel):
    readings: list[ReadingInput] = Field(min_length=1, max_length=500)


class ModelInfo(BaseModel):
    available: bool
    version: str | None = None
    warning: str
    classes: list[str] | None = None
    features: list[str] | None = None


@router.get("/ml/status", response_model=ModelInfo)
def ml_status():
    """Statut du modele actif : version, avertissement donnees simulees, contrat d'entree.

    Cet endpoint est en lecture seule : il ne cree ni n'ecrit aucune donnee en base.
    """
    try:
        _, metadata, evaluation = model_manager.load()
        return ModelInfo(
            available=True,
            version=metadata.get("version"),
            warning=WARNING,
            classes=metadata.get("classes"),
            features=metadata.get("features"),
        )
    except ModelUnavailable:
        return ModelInfo(
            available=False,
            warning=WARNING,
        )


@router.get("/ml/evaluation")
def ml_evaluation():
    """Metriques d'evaluation du modele actif (extraites de evaluation.json).

    Ces performances sont mesurees sur des donnees simulees, non validees en production.
    """
    try:
        _, _, evaluation = model_manager.load()
        return evaluation
    except ModelUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Aucun modele entraine disponible.",
        ) from exc


@router.post("/ml/predict")
def ml_predict(request: PredictRequest):
    """Prediction consultative de l'etat machine (normal / thermique / vibration / arret).

    - Aucune modification automatique : ni evenement, ni machine, ni planning n'est altere.
    - Aucune valeur manquante n'est remplacee par zero : lecture invalide => abstention.
    - Resultats issus de donnees simulees uniquement.
    """
    try:
        model, _, _ = model_manager.load()
    except ModelUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Aucun modele entraine disponible.",
        ) from exc

    readings = [r.model_dump(mode="python") for r in request.readings]
    results = predict(model, readings)
    return {"results": results, "advisory_only": True, "warning": WARNING}


class LatestRequest(BaseModel):
    """Source des mesures. WOKWI par defaut ; GENERATOR est un mode de secours explicite."""
    model_config = ConfigDict(extra="forbid")
    source: Literal["WOKWI", "GENERATOR"] = "WOKWI"


def _fallback_active() -> bool | None:
    try:
        from app.services.wokwi import listener
        return bool(listener.health().get("fallback_active"))
    except Exception:  # information d'affichage uniquement
        return None


@router.post("/ml/predict/latest")
def ml_predict_latest(request: LatestRequest, session: DB):
    """Prediction consultative sur la derniere mesure de chaque machine d'une source.

    - Lecture seule en base ; aucun evenement, alerte ou planning n'est cree ou modifie.
    - Jamais d'imputation : variable absente ou invalide => statut INSUFFICIENT.
    - Lecture perimee (> stale_after_seconds) => STALE, sans prediction.
    - Une lecture n'est calculee qu'une fois (cache partage entre sessions) ; seul l'historique
      JSONL consultatif est alimente.
    - La source n'est jamais remplacee automatiquement : GENERATOR ne se substitue pas a WOKWI.
    """
    try:
        snapshot = get_predictor().snapshot(
            request.source, configured_machines(), lambda source, machines: fetch_latest(session, source, machines))
    except ModelUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Aucun modele entraine disponible.",
        ) from exc
    snapshot["fallback_active"] = _fallback_active()
    return snapshot


@router.get("/ml/history")
def ml_history(
    limit: int = Query(100, ge=1, le=500),
    source: Literal["WOKWI", "GENERATOR"] | None = None,
    machine_id: str | None = Query(None, min_length=1, max_length=100),
):
    """Historique consultatif des predictions automatiques, plus recentes d'abord."""
    history = get_predictor().history
    records, skipped = history.read(limit, source, machine_id)
    return {"records": records, "skipped_lines": skipped, "advisory_only": True,
            "warning": WARNING, "storage": history.health()}
