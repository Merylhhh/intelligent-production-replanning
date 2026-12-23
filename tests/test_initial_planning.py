from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from streamlit.testing.v1 import AppTest

from app.database.database import get_session
from app.main import app
from app.models.entities import ValidationRow, VersionRow
from app.schemas.domain import EventInput, SolveRequest
from app.schemas.telemetry import SensorSimulation
from app.services.telemetry_service import TelemetryService
from app.services.workflow import Workflow
from dashboard.pages import overview, planning


@pytest.mark.parametrize("method", ["EDD", "CP-SAT", "ATC"])
def test_initial_avoids_open_breakdown_for_all_new_tasks(db, method):
    flow = Workflow(db)
    flow.seed()
    flow.receive_event(EventInput(type="MACHINE_DOWN", resource_id="M2", time=0, duration=5))
    proposal = flow.propose(SolveRequest(method=method, seconds=2))
    assert proposal["state"] == "PROPOSED"
    assert len(proposal["plan"]["tasks"]) == 12
    assert not any(t["machine_id"] == "M2" for t in proposal["plan"]["tasks"])
    assert flow.repo.current() is None


def test_initial_then_automatic_replanning_and_replacement(db, monkeypatch):
    flow = Workflow(db)
    flow.seed()
    monkeypatch.setitem(app.dependency_overrides, get_session, lambda:db)
    client = TestClient(app)

    def api(method, path, optional=False, **kwargs):
        response = client.request(method, "/api"+path, **kwargs)
        if optional and response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()

    monkeypatch.setattr(planning, "api", api)
    monkeypatch.setattr(overview, "api", api)
    monkeypatch.setattr("dashboard.pages.monitoring.api", api)

    def render(module, name):
        page = AppTest.from_string(f"from dashboard.pages.{module} import {name}\n{name}()",
                                   default_timeout=60).run()
        assert not page.exception
        return page

    def button(page, name):
        return next(b for b in page.button if b.label == name)

    page = render("planning", "initial_planning")
    button(page, "Générer le planning").click().run()
    assert not page.exception
    assert flow.repo.current() is None and button(page,"Accepter ce planning").disabled
    first = page.session_state["initial_result"]
    assert first["configuration"]["seconds"] == 5
    page.checkbox(key="initial-confirm-"+first["id"]).check().run()
    button(page,"Accepter ce planning").click().run()
    assert not page.exception and flow.repo.current().id == first["id"]
    assert any(item.value == "Planning appliqué actuellement" for item in page.subheader)
    assert button(page, "Générer un nouveau planning")

    machine = first["plan"]["tasks"][0]["machine_id"]
    result = TelemetryService(db).simulate(SensorSimulation(machine_id=machine, scenario="STOP", policy_mode="AUTO_STOP"))
    event = flow.repo.event(result["alerts"][0]["event_id"])
    assert event.analysis["replanning"]["proposals"]
    assert button(render("overview","overview"), "Voir le nouveau planning")
    assert button(render("planning","reoptimization"), "Accepter le nouveau planning")
    page.run()
    assert button(page, "Aller à Replanification")
    assert any(machine + " est indisponible" in info.value for info in page.info)
    button(page, "Générer un nouveau planning").click().run()
    assert not page.exception
    new = page.session_state["initial_result"]
    assert len(page.get("plotly_chart")) == 2
    assert any(item.value == "Cette action remplace le planning de référence." for item in page.warning)
    assert flow.repo.current().id == first["id"]
    assert all(t["machine_id"] != machine or t["start"] < flow.repo.load().now for t in new["plan"]["tasks"])
    page.checkbox(key="initial-confirm-"+new["id"]).check().run()
    button(page, "Accepter ce planning").click().run()
    assert not page.exception and flow.repo.current().id == new["id"]
    assert db.scalar(select(ValidationRow.decision).where(ValidationRow.version_id==new["id"])) == "ACCEPT"
    assert all(v.state == "SUPERSEDED" for v in db.scalars(select(VersionRow).where(VersionRow.event_id==event.id)))
