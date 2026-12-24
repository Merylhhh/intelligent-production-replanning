"""Cross-check the daily workflow and the asynchronous Wokwi portfolio."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.models.entities import AlertRow, EventRow, VersionRow
from app.optimizer.portfolio import compete, fingerprint
from app.schemas.domain import EventInput, Plan, SolveRequest
from app.schemas.telemetry import IngestRequest, Reading
from app.services import automation
from app.services.auto_replanning import retry
from app.services.telemetry_service import TelemetryService
from app.services.workflow import ConflictError, Workflow


@pytest.fixture
def flow(db):
    flow = Workflow(db)
    flow.seed()
    row = flow.propose(SolveRequest(method="EDD"))
    flow.decide(row["id"], True, "Référence")
    return flow


def batch(machine, offset, running, temp):
    origin = datetime(2026, 1, 1, tzinfo=UTC)
    return IngestRequest(
        policy_mode="AUTO_STOP",
        readings=[
            Reading(
                id=f"{machine}-{offset + i}",
                machine_id=machine,
                time=0,
                source="WOKWI",
                timestamp=origin + timedelta(seconds=offset + i),
                running=running,
                temperature_c=temp,
            )
            for i in range(3)
        ],
    )


def solve(db):
    task = automation.claim(db)
    assert task and not automation.claim(db)
    outcome = compete(task["factory"], task["previous"], task["advice"], task["excluded"], task["attempt"])
    automation.publish(db, task, outcome)
    return automation.overview(db)["version"]


def test_warning_stop_single_job_and_dashboard_retry(db, flow):
    telemetry = TelemetryService(db)
    parent = flow.repo.current().id
    telemetry.ingest(batch("M2", 0, True, 91))
    assert not flow.unavailable_machines(flow.repo.load())
    assert not automation.claim(db)
    stop = batch("M2", 3, False, 92)
    telemetry.ingest(stop)
    assert telemetry.ingest(stop)["duplicates"] == 3
    (alert,) = db.scalars(select(AlertRow))
    assert set(alert.payload["signals"]) == {"SENSOR_TEMPERATURE", "SENSOR_STOP"}
    assert flow.unavailable_machines(flow.repo.load()) == ("M2",)
    assert not db.scalar(select(VersionRow.id).where(VersionRow.state == "PROPOSED"))
    with pytest.raises(ConflictError):
        flow.propose(SolveRequest(method="ATC"), alert.event_id)
    first = solve(db)
    assert flow.propose(SolveRequest(mode="ASSISTED"), alert.event_id)["id"] == first["id"]
    assert retry(flow, first["id"], "Alternative")["proposal"] is None
    assert automation.overview(db)["status"] == "QUEUED"
    with pytest.raises(ConflictError):
        retry(flow, first["id"], "Double clic")
    second = solve(db)
    assert second["configuration"]["attempt"] == 2
    assert fingerprint(Plan.model_validate(first["plan"])) != fingerprint(Plan.model_validate(second["plan"]))
    assert flow.repo.current().id == parent
    flow.decide(second["id"], True, "Valider")
    assert flow.repo.current().id == second["id"]
    assert not automation.claim(db)


def test_late_solver_result_cannot_replace_a_second_incident(db, flow):
    service = TelemetryService(db)
    service.ingest(batch("M1", 0, False, 64))
    first = automation.claim(db)
    service.ingest(batch("M2", 0, False, 64))
    automation.publish(db, first, (None, None, {}))
    assert flow.repo.event(first["event_id"]).analysis["automation"]["status"] == "SUPERSEDED"
    new = automation.claim(db)
    assert len(new["incidents"]) == 2
    assert set(flow.unavailable_machines(new["factory"])) == {"M1", "M2"}
    assert not db.scalar(select(VersionRow.id).where(VersionRow.state == "PROPOSED"))


def test_manual_revision_still_blocks_unrelated_simulated_stop(db, flow):
    flow.receive_event(EventInput(type="MACHINE_DELAY", resource_id="M1", duration=15, time=0))
    from app.schemas.telemetry import SensorSimulation

    result = TelemetryService(db).simulate(
        SensorSimulation(machine_id="M2", scenario="STOP", policy_mode="AUTO_STOP")
    )
    stopped = next(a for a in result["alerts"] if a["type"] == "SENSOR_STOP")
    assert stopped["policy"]["status"] == "DEFERRED" and not stopped["event_id"]
    assert len(list(db.scalars(select(EventRow)))) == 1
