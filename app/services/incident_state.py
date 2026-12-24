"""Physical incidents have a lifetime independent of schedule approval."""
from datetime import datetime, timedelta, timezone
from sqlalchemy import select
from app.models.entities import AlertRow, EventRow


def expired(data, minute):
    return data.get("end") is not None and (minute >= data["end"] or
        datetime.now(timezone.utc) >= datetime.fromisoformat(data["expires"]))


def open_incidents(session, minute, *, reconcile=False):
    rows = session.scalars(select(AlertRow).where(
        AlertRow.archived_at.is_(None),
        AlertRow.payload["active"].as_boolean().is_not(False),
        (AlertRow.reading_id.is_not(None) | (AlertRow.payload["type"].as_string().in_(["MACHINE_DOWN", "MACHINE_DELAY"])))
    ))
    result = {}
    for row in rows:
        data = row.payload
        if expired(data, minute):
            if reconcile:
                close(session, row)
            continue
        result[data["resource_id"]] = row
    return result


def close(session, row):
    now = datetime.now(timezone.utc)
    row.payload = {**row.payload, "active": False, "closed_at": now.isoformat(),
                   "close_reason": "Retour à la normale confirmé"}
    if row.event_id:
        event = session.get(EventRow, row.event_id)
        event.closed_at = now
    if row.payload.get("previous_event_id"):
        previous = session.get(EventRow, row.payload["previous_event_id"])
        if previous and previous.closed_at is None:
            previous.closed_at = now


def manual_alert(session, event):
    payload = event.payload
    now = event.created_at
    expires = now + timedelta(minutes=payload["duration"])
    session.add(AlertRow(event_id=event.id, payload={
        **payload, "active": True, "source": "MANUAL", "severity": "HIGH",
        "date": now.isoformat(), "end": payload["time"] + payload["duration"],
        "expires": expires.isoformat(), "description": "Arrêt déclaré par l’opérateur.",
        "recommended_action": "Examiner le nouveau planning."}))


def is_down(row):
    return bool(row and row.policy.get("status") != "WARNING" and (row.event_id or row.payload["type"] in ("MACHINE_DOWN", "SENSOR_STOP")))
