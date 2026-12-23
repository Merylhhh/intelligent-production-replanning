"""Controller scenarios with PostgreSQL rollback. No training or checkpoint writes."""
from datetime import datetime, timedelta, timezone
from sqlalchemy import select
import pytest

from app.models.entities import EventRow, ValidationRow, VersionRow
from app.schemas.domain import Plan, SolveRequest
from app.schemas.telemetry import IngestRequest, Reading, SensorSimulation
from app.services import auto_replanning as auto
from app.services.telemetry_service import TelemetryService
from app.services.workflow import Workflow, ConflictError


def start(db):
    flow = Workflow(db)
    flow.seed()
    version = flow.propose(SolveRequest(method="EDD"))
    flow.decide(version["id"], True, "Initial")
    return flow, version["id"]


def failure(db):
    result = TelemetryService(db).simulate(SensorSimulation(
        machine_id="M2", scenario="STOP", policy_mode="AUTO_STOP"))
    return next(a["event_id"] for a in result["alerts"] if a["type"] == "SENSOR_STOP")


@pytest.mark.parametrize("case", ["missing", "error", "invalid", "same", "both", "none"])
def test_dispatch_and_fallback(db, monkeypatch, case):
    flow, original = start(db)
    calls = []
    real = auto.generate

    def observation(*args):
        if case == "error":
            raise RuntimeError("Unavailable")
        if case in ("missing", "both", "none"):
            return {}
        return {"dqn": {"method": "CP-SAT" if case == "same" else "ATC", "version": "test"}}

    def solve(factory, req, previous):
        calls.append(req.method)
        assert req.seconds == 5
        if case == "none" or case == "both" and req.method == "CP-SAT":
            raise RuntimeError("Unavailable")
        if case == "invalid" and req.method == "ATC":
            return Plan(method="ATC", status="FEASIBLE", tasks=[])
        return real(factory, req, previous)

    monkeypatch.setattr(Workflow, "_observe_rl", observation)
    monkeypatch.setattr(auto, "generate", solve)
    event_id = failure(db)
    report = auto.trigger(flow, event_id)
    assert len(calls) == len(set(calls))
    assert flow.repo.current().id == original
    if case == "none":
        assert not report["proposals"] and not report["recommended_id"]
        return
    assert report["recommended_method"] == ("EDD" if case == "both" else "CP-SAT")
    assert len(report["proposals"]) == (2 if case == "same" else 1)
    assert all(flow.repo.version(key).plan["tasks"] for key in report["proposals"])
    flow.propose(SolveRequest(mode="ASSISTED"), event_id)
    assert len(calls) == len(set(calls))


def test_automatic_and_undo(db, monkeypatch):
    monkeypatch.setattr(auto, "mode", lambda: "automatique")
    flow, original = start(db)
    event_id = failure(db)
    chosen = flow.repo.current()
    assert chosen.id != original
    assert chosen.configuration["automatic_accept"]
    assert chosen.configuration["recommended"]
    assert auto.undo(flow, chosen.id)["state"] == "PROPOSED"
    assert flow.repo.current().id == original
    assert flow.repo.event(event_id).status == "ANALYZED"
    assert flow.twin()["applied_plan_stale"]
    with pytest.raises(ConflictError):
        auto.undo(flow, chosen.id)
    assert set(db.scalars(select(ValidationRow.decision).where(
        ValidationRow.version_id == chosen.id))) == {"ACCEPT", "UNDO"}


def test_same_episode_and_optional_return(db, monkeypatch):
    flow, original = start(db)
    stamp = datetime.now(timezone.utc)
    readings = [Reading(id=f"direct-{i}", machine_id="M1", source="WOKWI",
                        timestamp=stamp+timedelta(seconds=i), time=0, running=True,
                        temperature_c=60, vibration_mm_s=8 if i < 5 else 2,
                        current_a=18 if i < 5 else 10, fault_label="normal")
                for i in range(10)]
    service = TelemetryService(db)
    batch = IngestRequest(readings=readings)
    service.ingest(batch)
    assert service.ingest(batch)["duplicates"] == len(readings)
    event, = db.scalars(select(EventRow))
    assert flow.twin()["return_offers"] == [event.id]
    assert flow.repo.current().id == original
    monkeypatch.setattr(auto, "mode", lambda: "automatique")
    report = auto.request_return(flow, event.id)
    assert report["mode"] == "proposition" and report["proposals"]
    assert auto.request_return(flow, event.id) == report
    assert not flow.twin()["return_offers"]
    assert flow.repo.current().id == original
    assert not flow.repo.load().blocks
    assert all(row.state == "SUPERSEDED" for row in db.scalars(
        select(VersionRow).where(VersionRow.event_id == event.id)))
    flow.decide(report["recommended_id"], True, "Reprise")
    assert flow.repo.current().id == report["recommended_id"]


def test_new_stop_after_unclaimed_recovery(db, monkeypatch):
    flow, initial = start(db)
    # Exercise the incident state machine without depending on solver timing.
    solve = auto.generate
    monkeypatch.setattr(auto, "generate", lambda f, req, old: solve(f, SolveRequest(method="EDD"), old))
    stamp = datetime.now(timezone.utc)
    readings = [Reading(id=f"repeat-{i}", machine_id="M2", source="GENERATOR",
                        timestamp=stamp+timedelta(seconds=i), time=0,
                        running=3 <= i < 6, temperature_c=60, vibration_mm_s=1)
                for i in range(9)]
    result = TelemetryService(db).ingest(IngestRequest(readings=readings))
    events = {a["event_id"] for a in result["alerts"] if a["type"] == "SENSOR_STOP"}
    assert len(events) == 2 and None not in events
    assert not flow.twin()["return_offers"]
    assert flow.repo.current().id == initial
    assert len(flow.repo.load().blocks) == 1


def test_recommendation_order():
    from types import SimpleNamespace
    a = SimpleNamespace(kpis=dict(zip(auto.FIELDS, (5, 2, 80, 6))))
    for changed in [(6, 1, 70, 1), (5, 3, 70, 1), (5, 2, 81, 1), (5, 2, 80, 7)]:
        b = SimpleNamespace(kpis=dict(zip(auto.FIELDS, changed)))
        assert auto.rank(a) < auto.rank(b)
        assert "Avantage" in auto.explain([a, b])


def test_review_screen_uses_saved_versions(db, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from app.services.workflow import version_dict
    from dashboard.pages import planning
    flow, original = start(db)
    event_id = failure(db)
    event = flow.repo.event(event_id)
    data = {"/twin": flow.twin(), "/schedules/current": version_dict(flow.repo.current()),
            "/schedules/history": [version_dict(v) for v in db.scalars(select(VersionRow))],
            "/events": [dict(id=event.id, payload=event.payload, analysis=event.analysis,
                             status=event.status, created_at=event.created_at.isoformat())],
            "/schedules/compare": {"changes": []}}

    def read_only(method, path, **kwargs):
        assert method == "GET"
        return data[path]

    monkeypatch.setattr(planning, "api", read_only)
    page = AppTest.from_string("from dashboard.pages.planning import reoptimization\nreoptimization()",
                               default_timeout=30).run()
    assert not page.exception
    assert not any("Recommandation" in item.value for item in page.info)
    assert {"Planning actif", "Nouveau planning proposé"} <= {item.value for item in page.subheader}
    choices = [item.key for item in page.button if item.label == "Accepter le nouveau planning"]
    assert choices == ["accept-" + event.analysis["replanning"]["recommended_id"]]
    assert len(page.get("plotly_chart")) == 2
    assert flow.repo.current().id == original


def test_manual_mode_blocks_automatic_acceptance(db, monkeypatch):
    monkeypatch.setattr(auto, "mode", lambda: "proposition")
    flow, original = start(db)
    event_id = failure(db)
    choice = flow.repo.event(event_id).analysis["replanning"]["recommended_id"]
    with pytest.raises(ConflictError):
        flow.decide(choice, True, "Automatique", automatic=True)
    assert flow.repo.current().id == original
    assert flow.repo.version(choice).state == "PROPOSED"
