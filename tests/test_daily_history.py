import csv
import io
from datetime import date, datetime, timedelta, timezone
from sqlalchemy import select
from app.models.entities import EventRow, VersionRow, SensorReadingRow
from app.schemas.domain import Plan, SolveRequest
from app.schemas.telemetry import SensorSimulation
from app.services.auto_replanning import retry, schedule_key
from app.services.daily_history import bounds, daily, csv_day, PARIS
from app.services.telemetry_service import TelemetryService
from app.services.workflow import Workflow
from app.validation.plans import validate_plan


def test_all_runs_and_complete_csv(db):
    factory = Workflow(db).seed()
    telemetry = TelemetryService(db)
    for _ in range(2):
        telemetry.simulate(SensorSimulation(machine_id="M1", count=120, scenario="NORMAL"))
    db.expire_all()
    day = datetime.fromisoformat(factory.origin).date()
    data = daily(db, day, True, 1)
    latest = daily(db, day, True, 1, "M1", True)["readings"]
    assert latest[0]["instant"] >= latest[-1]["instant"] >= daily(db, day, True, 2, "M1", True)["readings"][0]["instant"]
    assert not daily(db, day, True, 1, "M2", True)["readings"]
    assert len(data["runs"]) == 2 and len(data["readings"]) == 200
    assert len(daily(db, day, True, 2)["readings"]) == 40
    assert not daily(db, day+timedelta(days=1), True, 1)["readings"]
    rows = list(csv.DictReader(io.StringIO(csv_day(db,day,True).decode("utf-8-sig")), delimiter=";"))
    assert {"source", "fault_label", "fault_id", "analysis", "running"} <= rows[0].keys()
    assert len({r["Identifiant"] for r in rows if r["Section"] == "Mesure"}) == 240


def test_midnight_and_summer_time(db):
    Workflow(db).seed()
    day = date(2026, 3, 29)
    start, end = bounds(day)
    assert end.astimezone(timezone.utc)-start.astimezone(timezone.utc) == timedelta(hours=23)
    for i, instant in enumerate((start-timedelta(microseconds=1), start, end-timedelta(microseconds=1), end)):
        db.add(SensorReadingRow(id=str(i), machine_id="M1", source="WOKWI", observed_at=instant,
                                recorded_at=instant, planning_time=0, payload={}, analysis={}))
    db.flush()
    assert [r["id"] for r in daily(db,day,False,1)["readings"]] == ["1","2"]


def test_retry_twice_then_accept(db):
    flow = Workflow(db)
    flow.seed()
    initial = flow.propose(SolveRequest(method="EDD"))
    flow.decide(initial["id"], True, "Initial")
    batch = TelemetryService(db).simulate(SensorSimulation(machine_id="M2",scenario="STOP",policy_mode="AUTO_STOP"))
    event = flow.repo.event(batch["alerts"][0]["event_id"])
    key = event.analysis["replanning"]["recommended_id"]
    assert flow.repo.current().id == initial["id"]
    assert flow.repo.current().plan == initial["plan"]
    assert flow.repo.version(key).parent_id == initial["id"]
    known = {schedule_key(Plan.model_validate(v.plan)) for v in db.scalars(select(VersionRow))}
    for _ in range(2):
        result = retry(flow, key, "Autre planning")
        assert flow.repo.version(key).state == "REJECTED"
        assert flow.repo.current().id == initial["id"]
        key = result["proposal"]["id"]
        plan = Plan.model_validate(result["proposal"]["plan"])
        assert schedule_key(plan) not in known
        known.add(schedule_key(plan))
        assert not validate_plan(flow.repo.load(), plan, Plan.model_validate(initial["plan"]))
    flow.decide(key, True, "Choix")
    assert flow.repo.current().id == key
    data = daily(db,datetime.now(PARIS).date(),False,1)
    assert flow.repo.version(initial["id"]).plan == initial["plan"]
    assert initial["id"] in {v["id"] for v in data["versions"]}
    assert len(data["decisions"]) == 4
    assert len(data["events"]) == len(data["machines"]) == len(data["alerts"]) == 1
    assert data["orders"]


def test_simpy_runs_and_history_api(db, monkeypatch):
    from fastapi.testclient import TestClient
    from app.database.database import get_session
    from app.main import app
    flow = Workflow(db)
    flow.seed()
    version = flow.propose(SolveRequest(method="EDD"))
    monkeypatch.setitem(app.dependency_overrides, get_session, lambda: db)
    client = TestClient(app)
    for _ in range(2):
        assert client.post("/api/simulation",json={"version_id":version["id"]}).is_success
    db.expire_all()
    params = {"day":datetime.now(PARIS).date().isoformat()}
    day = client.get("/api/history/day",params=params).json()
    assert len(day["runs"]) == 2
    assert len({r["run_id"] for r in day["trace"]}) == 2
    assert client.get("/api/history/day.csv",params=params).content.startswith(b"\xef\xbb\xbf")


def test_no_remaining_alternative_when_everything_is_frozen(db):
    from app.schemas.domain import EventInput
    flow = Workflow(db)
    factory = flow.seed()
    original = flow.propose(SolveRequest(method="EDD"))
    flow.decide(original["id"], True, "Initial")
    event = flow.receive_event(EventInput(type="MACHINE_DOWN", resource_id="M1",
                                         time=factory.horizon-1, duration=1))
    candidate = flow.propose(SolveRequest(method="EDD"), event["id"])
    response = retry(flow,candidate["id"],"Autre")
    assert response["proposal"] is None and "Aucune" in response["message"]
    assert flow.repo.current().id == original["id"]
    assert flow.repo.version(candidate["id"]).state == "REJECTED"


def test_reject_and_replan_from_dashboard(db, monkeypatch):
    from fastapi.testclient import TestClient
    from streamlit.testing.v1 import AppTest
    from app.database.database import get_session
    from app.main import app
    from dashboard.pages import planning
    flow = Workflow(db)
    flow.seed()
    initial = flow.propose(SolveRequest(method="EDD"))
    flow.decide(initial["id"],True,"Initial")
    TelemetryService(db).simulate(SensorSimulation(machine_id="M2",scenario="STOP",policy_mode="AUTO_STOP"))
    monkeypatch.setitem(app.dependency_overrides, get_session, lambda:db)
    client = TestClient(app)

    def request(method, path, optional=False, **kwargs):
        response = client.request(method, "/api"+path, **kwargs)
        response.raise_for_status()
        return response.json()

    monkeypatch.setattr(planning,"api",request)
    page = AppTest.from_string("from dashboard.pages.planning import reoptimization\nreoptimization()",
                               default_timeout=50).run()
    next(b for b in page.button if b.label == "Rejeter").click().run()
    assert not page.exception
    assert flow.repo.current().id == initial["id"]
    choices = [b.key for b in page.button if b.label == "Accepter le nouveau planning"]
    assert len(choices) == 1
    new_id = choices[0].removeprefix("accept-")
    assert flow.repo.version(new_id).parent_id == initial["id"]
    page.checkbox(key="confirm-"+new_id).check().run()
    page.button(key="accept-"+new_id).click().run()
    assert not page.exception
    db.expire_all()
    assert flow.repo.current().id == new_id
