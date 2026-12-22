"""Revise only the block owned by a confirmed Wokwi stop, never an accepted plan."""
from sqlalchemy import select

from app.models.entities import EventRow, AlertRow
from app.services.production_clock import refresh_resources


def reconcile(flow, alert, *, restored):
    repo = flow.repo
    if not alert or not alert.event_id:
        return
    original = repo.event(alert.event_id)
    index = original.analysis.get("block_index")
    if original.analysis.get("source") != "WOKWI":
        return
    factory = repo.load()
    if index is None:
        # An event from before block ownership was persisted is safe to adopt
        # only if its original resource, start and estimated end match uniquely.
        start = original.payload["time"]
        matches = [i for i, b in enumerate(factory.blocks)
                   if b.resource_type == "machine" and b.resource_id == original.payload["resource_id"]
                   and b.start == start and b.end == start + original.payload["duration"]]
        if len(matches) != 1:
            return
        index = matches[0]
        original.analysis = {**original.analysis, "block_index":index}
    if index >= len(factory.blocks):
        return
    block = factory.blocks[index]
    if (block.resource_type != "machine" or block.resource_id != alert.payload["resource_id"]
            or block.start != original.payload["time"]):
        return
    old = block.end
    if restored:
        end = max(block.start + 1, factory.now)
    else:
        if old > factory.now:
            return
        end = min(factory.horizon, factory.now + alert.policy["duration"])
    if (restored and end >= old) or (not restored and end <= old):
        return
    block.end = end
    factory.revision += 1
    refresh_resources(factory)
    repo.save(factory)
    change = dict(reason="RESTART" if restored else "EXTENSION", minute=factory.now,
                  old_end=old, new_end=end, revision=factory.revision)
    original.analysis = {**original.analysis,
                         "adjustments": [*original.analysis.get("adjustments", []), change]}
    pending = list(flow.session.scalars(select(EventRow).where(EventRow.status=="ANALYZED")))
    for other in pending:
        if other.analysis.get("automation"):
            other.analysis = {**other.analysis, "automation": {**other.analysis["automation"],
                                                               "status":"SUPERSEDED"}}
    # Preserve the original event, its estimate and every previously accepted decision.
    event = original
    if event.status == "RESOLVED":
        event = EventRow(type=original.type, status="ANALYZED", payload=original.payload,
                         analysis=dict(source="WOKWI", correction_of=original.id, automatic=True))
        flow.session.add(event)
    event.analysis = {**event.analysis, "revision":factory.revision, "replanning_required":True,
                      "adjustment":change, "automation":{"status":"QUEUED", "attempt":1}}
    flow.session.flush()


def extend_active(repo, rows):
    from app.services.workflow import Workflow
    for row in rows.values():
        run = row.state.get("wokwi_faults", {}).get("running", {})
        if run.get("active") and run.get("alert_id"):
            alert = repo.session.get(AlertRow, run["alert_id"])
            if not alert:
                continue
            if alert.event_id:
                reconcile(Workflow(repo.session), alert, restored=False)
            elif alert.policy.get("status") == "ALREADY_COVERED":
                # The original downtime belonged to maintenance. If the signal
                # persists beyond it, open a sensor-owned interval at the boundary.
                factory = repo.load()
                if any(b.resource_type == "machine" and b.resource_id == row.machine_id
                       and b.start <= factory.now < b.end for b in factory.blocks):
                    continue
                from app.schemas.telemetry import MonitorConfig
                from app.services.telemetry_service import TelemetryService
                service = TelemetryService(repo.session)
                config = MonitorConfig.model_validate(alert.payload["monitor_config"])
                policy = service._policy({**alert.payload, "time":factory.now}, config,
                                         allow_sensor_stop_chain=True)
                if policy["status"] in {"READY", "REVIEW_REQUIRED", "NO_IMPACT"}:
                    service._create_event(alert, policy, automatic=True)
