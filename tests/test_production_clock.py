from datetime import datetime, timedelta, timezone

from app.schemas.domain import SolveRequest
from app.services.production_clock import advance
from app.services.workflow import Workflow
from app.services.wokwi import load_wokwi_config
from app.models.entities import DetectorStateRow
from app.schemas.telemetry import IngestRequest, Reading
from app.services.telemetry_service import TelemetryService


def test_clock_shared_watermark_and_pause(db):
    flow = Workflow(db)
    flow.seed()
    initial = flow.propose(SolveRequest(method="EDD"))
    flow.decide(initial["id"], True, "")
    config = load_wokwi_config()
    config["stream"]["seconds_per_planning_minute"] = 2
    start = datetime.now(timezone.utc)

    def frame(second, missing=None):
        stamp = start + timedelta(seconds=second)
        for m in config["machines"]:
            if m == missing:
                continue
            reading = Reading(machine_id=m, source="WOKWI", timestamp=stamp,
                              time=flow.repo.load().now, temperature_c=65, running=True)
            TelemetryService(db).ingest(IngestRequest(readings=[reading]))
            db.flush()
            advance(flow.repo, stamp, config)
    frame(0)
    frame(1)
    frame(2, missing="M4")
    assert flow.twin()["now"] == 0
    frame(3)
    assert flow.twin()["now"] == 1
    frame(50)
    assert flow.twin()["now"] == 1
    frame(52)
    assert flow.twin()["now"] == 2
    assert not flow.twin()["applied_plan_stale"]
    assert db.get(DetectorStateRow, "M1:WOKWI").state["clock"]["credit"] == 0
    data = flow.repo.load()
    data.now = max(t["end"] for t in initial["plan"]["tasks"])
    flow.repo.save(data)
    assert all(v["remaining"] == 0 for v in flow.twin()["estimated_units"].values())
