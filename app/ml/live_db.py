"""Lecture seule des dernières mesures par machine pour une source donnée."""
from __future__ import annotations

from sqlalchemy import select

from app.models.entities import SensorReadingRow as Row


def fetch_latest(session, source: str, machines: list[str]) -> dict[str, dict]:
    """Même tri que TelemetryService.readings() (index sur observed_at). SELECT uniquement.

    Seules les colonnes utiles sont lues : fault_label et fault_id ne sont jamais chargées.
    """
    latest = {}
    for machine in machines:
        row = session.execute(
            select(Row.id, Row.observed_at, Row.recorded_at, Row.payload)
            .where(Row.machine_id == machine, Row.source == source)
            .order_by(Row.observed_at.desc(), Row.recorded_at.desc()).limit(1)).first()
        if row:
            latest[machine] = {"reading_id": row.id, "observed_at": row.observed_at,
                               "recorded_at": row.recorded_at, "payload": row.payload}
    return latest
