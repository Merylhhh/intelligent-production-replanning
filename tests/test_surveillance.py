from datetime import datetime, timedelta, timezone
import csv

from sqlalchemy import select, func

from app.models.entities import AlertRow, EventRow, SensorReadingRow
from app.schemas.domain import SolveRequest
from app.schemas.telemetry import IngestRequest, Reading
from app.services.telemetry_service import TelemetryService
from app.services.workflow import Workflow
from scripts.archive_old_alerts import archive


def test_single_episode_from_three_signals_and_recovery(db):
    flow = Workflow(db)
    flow.seed()
    initial = flow.propose(SolveRequest(method="EDD"))
    flow.decide(initial["id"], True, "Initial")
    service = TelemetryService(db)
    start = datetime.now(timezone.utc)

    def push(first, n, fault=False):
        return service.ingest(IngestRequest(readings=[
            Reading(id=f"r{i}", machine_id="M2", source="GENERATOR",
                    timestamp=start + timedelta(seconds=i), time=0, temperature_c=60,
                    vibration_mm_s=8 if fault else 2, current_a=18 if fault else 10,
                    running=not fault)
            for i in range(first, first+n)]))

    def card():
        return next(m for m in service.live("M2")["machines"] if m["machine_id"] == "M2")

    assert not push(0, 4)["alerts"]
    assert card()["status"] == "NORMAL"
    assert len(push(4, 6, True)["alerts"]) == 1
    assert not push(10, 5, True)["alerts"]
    assert card()["status"] == "DOWN"
    alert, = db.scalars(select(AlertRow))
    event, = db.scalars(select(EventRow))
    assert alert.event_id == event.id and alert.payload["active"]
    assert len(alert.payload["signals"]) == 3
    report = event.analysis["replanning"]
    assert report["proposals"]
    flow.decide(report["recommended_id"], True, "Appliquer")
    assert card()["status"] == "DOWN"
    push(15, 3)
    assert card()["status"] == "NORMAL"
    assert not service.live("M2")["alerts"]
    assert not alert.payload["active"] and event.closed_at is not None
    assert db.scalar(select(func.count()).select_from(AlertRow)) == 1
    assert db.scalar(select(func.count()).select_from(EventRow)) == 1
    assert next(m for m in flow.twin()["machines"] if m["id"] == "M2")["state"] == "AVAILABLE"
    assert len(service.readings("M2", source="GENERATOR", minutes=3)) == 18


def test_snapshot_before_archive_keeps_readings_and_pending_event(db, tmp_path):
    flow = Workflow(db)
    flow.seed()
    telemetry = TelemetryService(db)
    telemetry.ingest(IngestRequest(readings=[Reading(id="original", machine_id="M1", source="WOKWI",
        timestamp=datetime.now(timezone.utc), time=0, temperature_c=60, running=True)]))
    old = datetime.now(timezone.utc)-timedelta(days=2)
    event = EventRow(type="MACHINE_DOWN", payload={}, status="RESOLVED", created_at=old)
    pending = EventRow(type="MACHINE_DOWN", payload={}, status="ANALYZED", created_at=old)
    db.add_all([event, pending])
    db.flush()
    alert = AlertRow(event_id=event.id, reading_id="original", payload={"type": "SENSOR_STOP"})
    db.add(alert)
    db.flush()
    directory = tmp_path / "archive"
    archive(db.connection(), directory)
    db.expire_all()
    assert event.archived_at and alert.archived_at and not pending.archived_at
    assert db.get(SensorReadingRow, "original") is not None
    assert not telemetry.alerts()
    with (directory / "monitoring_alerts.csv").open(encoding="utf8", newline="") as source:
        row, = csv.DictReader(source)
        assert row["id"] == alert.id and not row["archived_at"]


def test_manual_alert_reconciles_on_measured_return(db):
    from app.schemas.domain import EventInput
    from app.monitoring.rules import Thresholds
    flow = Workflow(db)
    flow.seed()
    result = flow.receive_event(EventInput(type="MACHINE_DOWN", resource_id="M2", time=0, duration=120))
    for _ in range(3):
        flow.monitor(Thresholds())
    row, = db.scalars(select(AlertRow).where(AlertRow.payload["resource_id"].as_string() == "M2"))
    assert row.event_id == result["id"]
    service = TelemetryService(db)
    stamp = datetime.now(timezone.utc)
    for i in range(3):
        service.ingest(IngestRequest(readings=[Reading(id=f"resume{i}", machine_id="M2",
            source="WOKWI", timestamp=stamp+timedelta(seconds=i), time=0,
            running=True, temperature_c=60, vibration_mm_s=2, current_a=12)]))
        assert bool(service.live("M2")["alerts"]) == (i < 2)
    assert not row.payload["active"]
    assert flow.repo.event(result["id"]).closed_at is not None


def test_stop_escalates_existing_warning_without_second_alert(db):
    flow = Workflow(db)
    factory = flow.seed()
    plan = flow.propose(SolveRequest(method="EDD"))
    flow.decide(plan["id"], True, "Initial")
    service = TelemetryService(db)
    start = datetime.fromisoformat(factory.origin)
    batch = [Reading(id=f"escalate{i}", machine_id="M2", source="SIMULATED",
                     timestamp=start+timedelta(minutes=i), time=i, running=i < 1,
                     temperature_c=90, vibration_mm_s=2) for i in range(3)]
    result = service.ingest(IngestRequest(readings=batch, policy_mode="AUTO_STOP"))
    alert, = result["alerts"]
    assert alert["type"] == "SENSOR_STOP" and alert["event_id"]
    assert set(alert["signals"]) == {"SENSOR_TEMPERATURE", "SENSOR_STOP"}
    assert db.scalar(select(func.count()).select_from(AlertRow)) == 1
