"""Lecture SQL des dernières mesures : PostgreSQL de test requis (ignoré sinon)."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from app.ml.live_db import fetch_latest
from app.models.entities import SensorReadingRow
from app.schemas.telemetry import IngestRequest, Reading
from app.services.telemetry_service import TelemetryService
from app.services.workflow import Workflow


def reading(reading_id, machine, source, stamp, temperature, **extra):
    return Reading(id=reading_id, machine_id=machine, source=source, timestamp=stamp, time=0,
                   temperature_c=temperature, vibration_mm_s=2.0, running=True, cycle_time_s=30.0, **extra)


def test_latest_reading_per_machine_and_source_is_read_only(db):
    Workflow(db).seed()
    now = datetime.now(timezone.utc)
    batch = [reading("w-old", "M1", "WOKWI", now - timedelta(seconds=5), 60.0),
             reading("w-new", "M1", "WOKWI", now - timedelta(seconds=1), 61.0),
             reading("g-new", "M1", "GENERATOR", now, 65.0, fault_label="thermique", fault_id="f1"),
             reading("w-m2", "M2", "WOKWI", now - timedelta(seconds=2), 62.0)]
    TelemetryService(db).ingest(IngestRequest(readings=batch, policy_mode="REVIEW"))
    before = db.scalar(select(func.count()).select_from(SensorReadingRow))
    wokwi = fetch_latest(db, "WOKWI", ["M1", "M2", "M3"])
    generator = fetch_latest(db, "GENERATOR", ["M1", "M2"])
    assert set(wokwi) == {"M1", "M2"}  # M3 : aucune lecture
    assert wokwi["M1"]["reading_id"] == "w-new" and wokwi["M1"]["payload"]["temperature_c"] == 61.0
    assert set(generator) == {"M1"} and generator["M1"]["reading_id"] == "g-new"
    assert set(wokwi["M1"]) == {"reading_id", "observed_at", "recorded_at", "payload"}
    assert "fault_label" not in str(generator) and "fault_id" not in str(generator)
    assert db.scalar(select(func.count()).select_from(SensorReadingRow)) == before
