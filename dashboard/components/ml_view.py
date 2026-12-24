"""Présentation de la prédiction ML automatique ; aucune dépendance Streamlit."""
from __future__ import annotations

from datetime import datetime, tzinfo

import pandas as pd

MACHINES = ("M1", "M2", "M3", "M4")
SOURCE_LABELS = {"WOKWI": "Wokwi", "GENERATOR": "Générateur local (secours)"}
CLASS_LABELS = {"normal": "Normal", "thermique": "Anomalie thermique",
                "vibration": "Vibration anormale", "arret": "Arrêt machine"}
FRESHNESS_LABELS = {"FRESH": "Fraîche", "STALE": "Périmée", "NO_DATA": "Aucune lecture"}
STATE_LABELS = {"OK": "Prédiction", "INSUFFICIENT": "INSUFFICIENT", "STALE": "STALE", "NO_DATA": "NO_DATA"}


def local_time(value: str | None, zone: tzinfo | None = None) -> str:
    """Date et heure locales d'un horodatage ISO ; « — » si absent ou illisible."""
    if not value:
        return "—"
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(zone).strftime("%d/%m/%Y %H:%M:%S")
    except ValueError:
        return "—"


def short_id(reading_id: str | None, size: int = 24) -> str:
    if not reading_id:
        return "—"
    return reading_id if len(reading_id) <= size else reading_id[:size - 1] + "…"


def _share(value) -> str:
    return "—" if value is None else f"{value * 100:.0f} %"


def machine_table(machines: list[dict], zone: tzinfo | None = None) -> pd.DataFrame:
    rows = []
    for item in machines:
        problems = [*item.get("missing_features", []), *item.get("invalid_features", [])]
        rows.append({
            "Machine": item["machine_id"],
            "Source": SOURCE_LABELS.get(item["source"], item["source"]),
            "État": STATE_LABELS.get(item["status"], item["status"]),
            "Classe prédite": CLASS_LABELS.get(item["predicted_class"], item["predicted_class"] or "—"),
            "Part des votes": _share(item.get("vote_share")),
            "Fraîcheur": FRESHNESS_LABELS.get(item["freshness"], item["freshness"]),
            "Âge (s)": "—" if item.get("age_seconds") is None else f"{item['age_seconds']:.1f}".replace(".", ","),
            "Dernière lecture": local_time(item.get("observed_at"), zone),
            "Identifiant de lecture": short_id(item.get("reading_id")),
            "Variables absentes ou invalides": ", ".join(problems) or "—",
        })
    return pd.DataFrame(rows)


def issues(machines: list[dict]) -> list[tuple[str, str]]:
    """(état, message) pour chaque machine sans prédiction, dans l'ordre des machines."""
    return [(m["status"], f"{m['machine_id']} · {m['diagnosis']}") for m in machines if m["status"] != "OK"]


def no_signal(machines: list[dict]) -> bool:
    return all(m["status"] in {"STALE", "NO_DATA"} for m in machines)


def history_table(records: list[dict], zone: tzinfo | None = None) -> pd.DataFrame:
    return pd.DataFrame([{
        "Enregistré": local_time(r.get("logged_at"), zone),
        "Machine": r.get("machine_id"),
        "Source": SOURCE_LABELS.get(r.get("source"), r.get("source")),
        "État": STATE_LABELS.get(r.get("status"), r.get("status")),
        "Classe prédite": CLASS_LABELS.get(r.get("predicted_class"), r.get("predicted_class") or "—"),
        "Part des votes": _share(r.get("vote_share")),
        "Lecture": local_time(r.get("observed_at"), zone),
        "Identifiant de lecture": short_id(r.get("reading_id")),
        "Variables absentes ou invalides": ", ".join([*(r.get("missing_features") or []),
                                                      *(r.get("invalid_features") or [])]) or "—",
        "Modèle": r.get("model_version"),
    } for r in records])
