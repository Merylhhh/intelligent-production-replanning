"""Journal PostgreSQL. Une même sélection pour l'écran et le fichier du jour."""
import csv
from datetime import datetime, time, timedelta, timezone
import io
import json
from zoneinfo import ZoneInfo

from sqlalchemy import DateTime, cast, func, select
from app.models.entities import (AlertRow, EventRow, MachineHistoryRow, ScheduleRow, SensorReadingRow,
                                 SimulationHistoryRow, ValidationRow, VersionRow, identifier)

PARIS = ZoneInfo("Europe/Paris")
PAGE = 200


def record_run(db, instant, kind, payload, entries=()):
    run_id = identifier()
    now = datetime.now(timezone.utc)
    def add(name, at, item):
        db.add(SimulationHistoryRow(kind=name, run_id=run_id, created_at=now, simulated_at=at, payload=item))
    add(kind, instant, payload)
    for name, minute, item in entries:
        add(name, instant + timedelta(minutes=minute), item)


def record_simpy(db, version, result):
    origin = datetime.fromisoformat(version.data_snapshot["origin"])
    summary = {k: v for k, v in result.items() if k not in ("trace", "completed")}
    summary["version_id"] = version.id
    entries = [("Trace", v["time"], v) for v in result["trace"]]
    entries.extend(("Fin", v["actual_end"], v) for v in result["completed"])
    record_run(db, origin, "SimPy", summary, entries)


def record_orders(db, factory, known):
    entries = [("Ordre", order.received, order.model_dump(mode="json"))
               for order in factory.orders if order.id not in known]
    if entries:
        record_run(db, datetime.fromisoformat(factory.origin), "Import", {"count": len(entries)}, entries)


def local(value):
    return value.astimezone(PARIS).isoformat() if value else None


def bounds(day):
    # Two local midnights also cover the 23- and 25-hour clock-change days.
    return tuple(datetime.combine(d, time.min, PARIS) for d in (day, day+timedelta(days=1)))


def queries(day, simulated, machine_id=None, newest=False):
    start, end = bounds(day)
    def during(column):
        return (column >= start) & (column < end)

    r, a, e, v, d, h = SensorReadingRow, AlertRow, EventRow, VersionRow, ValidationRow, SimulationHistoryRow
    observation = r.observed_at if simulated else r.recorded_at
    alert_time = func.coalesce(observation, cast(a.payload["date"].as_string(), DateTime(timezone=True)))
    event_time = e.created_at
    if simulated:
        origin = select(cast(ScheduleRow.metadata_payload["origin"].as_string(), DateTime(timezone=True))).where(
            ScheduleRow.id == "factory").scalar_subquery()
        event_time = func.coalesce(r.observed_at, origin + e.payload["time"].as_integer()*timedelta(minutes=1), e.created_at)
        alert_time = func.coalesce(r.observed_at, origin + a.payload["time"].as_integer()*timedelta(minutes=1), alert_time)
    journal_time = h.simulated_at if simulated else h.created_at
    events = select(e, event_time.label("instant")).outerjoin(r, r.id == e.analysis["reading_id"].as_string())
    yield "events", events.where(during(event_time)).order_by(event_time, e.id)
    machines = select(MachineHistoryRow, event_time.label("instant")).join(e, e.id == MachineHistoryRow.event_id)
    machines = machines.outerjoin(r, r.id == e.analysis["reading_id"].as_string())
    yield "machines", machines.where(during(event_time)).order_by(event_time, MachineHistoryRow.id)
    # A plan and its decisions share the factory time of their snapshot.
    snapshot_time = (cast(v.data_snapshot["origin"].as_string(), DateTime(timezone=True))
                     + v.data_snapshot["now"].as_integer() * timedelta(minutes=1))
    version_time = func.coalesce(r.observed_at, snapshot_time, v.created_at) if simulated else v.created_at
    versions = select(v.id, v.created_at, version_time.label("instant"), v.event_id, v.parent_id, v.plan, v.kpis, v.state,
        v.basis_revision, v.configuration, v.data_snapshot["orders"].label("orders"))
    decision_time = version_time if simulated else d.created_at
    decisions = select(d, decision_time.label("instant"))
    if simulated:
        versions = versions.select_from(v).outerjoin(e, e.id == v.event_id).outerjoin(
            r, r.id == e.analysis["reading_id"].as_string())
        decisions = decisions.select_from(d).join(v, v.id == d.version_id).outerjoin(
            e, e.id == v.event_id).outerjoin(r, r.id == e.analysis["reading_id"].as_string())
    yield "versions", versions.where(during(version_time)).order_by(version_time, v.id)
    yield "decisions", decisions.where(during(decision_time)).order_by(decision_time, d.id)
    yield "runs", select(h, v.data_snapshot["orders"].label("orders")).outerjoin(
        v, v.id == h.payload["version_id"].as_string()).where(
        during(journal_time), h.kind.not_in(["Trace","Fin"])).order_by(journal_time,h.id)
    yield "trace", select(h).where(during(journal_time), h.kind.in_(["Trace","Fin"])).order_by(journal_time,h.id)
    yield "alerts", select(a, alert_time.label("instant")).outerjoin(r, r.id == a.reading_id).where(
        during(alert_time)).order_by(alert_time,a.id)
    readings = select(r).where(during(observation))
    if machine_id:
        readings = readings.where(r.machine_id == machine_id)
    sort = (observation.desc(), r.id.desc()) if newest else (observation, r.id)
    yield "readings", readings.order_by(*sort)


def present(section, row, simulated):
    item = row[0]
    if section == "versions":
        return {**row._mapping, "created_at": local(row.created_at), "instant": local(row.instant)}
    if section == "decisions":
        return dict(id=item.id, version_id=item.version_id, decision=item.decision, comment=item.comment,
                    created_at=local(item.created_at), instant=local(row.instant))
    if section == "events":
        return dict(id=item.id, payload=item.payload, status=item.status, analysis=item.analysis,
                    created_at=local(item.created_at), instant=local(row.instant),
                    closed_at=local(item.closed_at), archived_at=local(item.archived_at))
    if section == "machines":
        return dict(id=item.id, machine_id=item.machine_id, event_id=item.event_id,
                    payload=item.payload, instant=local(row.instant))
    if section == "alerts":
        return {**item.payload, "id": item.id, "event_id": item.event_id,
                    "instant": local(row.instant), "archived_at": local(item.archived_at), "policy": item.policy}
    if section == "readings":
        return {**item.payload, "id":item.id, "machine_id":item.machine_id, "source":item.source,
                "planning_time":item.planning_time, "analysis":item.analysis, "recorded_at":local(item.recorded_at),
                "instant":local(item.observed_at if simulated else item.recorded_at),
                "timestamp":local(item.observed_at), "fault_label":item.fault_label, "fault_id":item.fault_id}
    return dict(id=item.id, run_id=item.run_id, kind=item.kind, created_at=local(item.created_at),
                orders=row.orders if section == "runs" else [],
                instant=local(item.simulated_at if simulated else item.created_at),
                simulated_at=local(item.simulated_at), payload=item.payload)


def daily(db, day, simulated, page, machine_id=None, newest=False, alert_page=None):
    result = {"counts": {}}
    orders = {}
    for name, query in queries(day, simulated, machine_id, newest):
        if name in ("readings", "alerts", "trace"):
            count = db.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
            result["counts"][name] = count
            number = alert_page if name == "alerts" and alert_page else page
            offset = min(number-1, max(0, (count-1)//PAGE)) * PAGE
            query = query.offset(offset).limit(PAGE)
        items = result[name] = [present(name, row, simulated) for row in db.execute(query)]
        if name in ("versions", "runs", "trace"):
            for version in items:
                for order in version.pop("orders", []) or []:
                    orders[order["id"]] = order
        if name == "runs":
            for run in items:
                if run["kind"] == "Ordre":
                    orders[run["payload"]["id"]] = run["payload"]
    result["orders"] = list(orders.values())
    result["page_size"] = PAGE
    return result


READING_COLUMNS = ("source", "fault_label", "fault_id", "planning_time", "temperature_c", "vibration_mm_s",
                   "acceleration_x_m_s2", "acceleration_y_m_s2", "acceleration_z_m_s2", "accel_amplitude",
                   "current_a", "cycle_time_s", "pieces_per_min", "produced_quantity", "running", "analysis")


def csv_day(db, day, simulated, machine_id=None):
    raw = io.BytesIO()
    buffer = io.TextIOWrapper(raw, encoding="utf-8-sig", newline="")
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(["Section", "Date et heure", "Identifiant", "Machine ou ressource", "Type ou état",
                     "Température °C", "Vibration mm/s", "Courant A", "Version", "Événement",
                     "Heure simulée", "Enregistrement", *READING_COLUMNS, "Données JSON"])
    names = dict(readings="Mesure", events="Événement", machines="Machine", versions="Planning",
                 decisions="Décision", alerts="Alerte", runs="Simulation", trace="Trace")
    def safe(value):
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value
        return value

    def write(section, obj):
        payload = obj.get("payload", obj)
        state = payload.get("type") or obj.get("state") or obj.get("decision") or obj.get("kind")
        if section == "Mesure":
            state = {True:"Marche", False:"Arrêt"}.get(obj.get("running"), "")
        instant = obj.get("instant") or obj.get("created_at")
        values = [section, instant, obj["id"], payload.get("machine_id") or payload.get("resource_id"),
                  state, obj.get("temperature_c"), obj.get("vibration_mm_s"), obj.get("current_a"),
                  obj.get("version_id") or payload.get("version_id"), obj.get("event_id"),
                  obj.get("timestamp") or obj.get("simulated_at"), obj.get("created_at") or obj.get("recorded_at"),
                  *(obj.get(k) if k != "analysis" else json.dumps(obj.get(k), ensure_ascii=False)
                    for k in READING_COLUMNS),
                  json.dumps(obj, ensure_ascii=False, separators=(",", ":"))]
        writer.writerow(map(safe, values))

    seen_orders = set()
    for name, query in queries(day, simulated, machine_id):
        for row in db.execute(query.execution_options(yield_per=500)):
            item = present(name, row, simulated)
            if name in ("versions", "runs", "trace"):
                for order in item.pop("orders") or []:
                    if order["id"] not in seen_orders:
                        write("Ordre", dict(order, instant=item["instant"]))
                        seen_orders.add(order["id"])
            if name == "versions":
                plan = item["plan"] = dict(item["plan"])
                for task in plan.pop("tasks"):
                    write("Opération", dict(task, id=task["operation_id"], instant=item["instant"], version_id=item["id"]))
            write("Ordre" if item.get("kind") == "Ordre" else names[name], item)
    buffer.flush()
    return raw.getvalue()
