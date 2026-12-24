"""Routes minces : contrats HTTP, orchestration et exports."""
from datetime import date
import csv
import io
from typing import Annotated
from fastapi import APIRouter, Depends, UploadFile, File, Query
from fastapi.responses import Response, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from app.database.database import get_session, session_factory
from app.models.entities import VersionRow, EventRow, AlertRow, ValidationRow, MachineHistoryRow
from app.schemas.domain import EventInput, SolveRequest, Plan, Factory, ProductionOutcome
from app.services.workflow import Workflow, version_dict
from app.monitoring.rules import Thresholds

router = APIRouter()
DB = Annotated[Session,Depends(get_session)]


class Decision(BaseModel):
    comment: str = Field(default="",max_length=2000)


class MonitoringRequest(BaseModel):
    long_stop: int = Field(default=60,gt=0)
    deadline_margin: int = Field(default=30,ge=0)


class SimulationRequest(BaseModel):
    version_id: str
    until: int = Field(default=2880,gt=0,le=1000000)


@router.get("/automation/live")
def automation_live(db: DB):
    from app.services.automation import live
    return live(db)


@router.get("/automation")
def automation(db: DB):
    from app.services.automation import overview
    return overview(db)


@router.get("/health")
def health():
    try:
        with session_factory()() as session:
            session.execute(text("SELECT 1"))
            revision = session.execute(text('SELECT version_num FROM alembic_version')).scalar()
            from app.services.capabilities import SCHEMA_REVISION
            if revision!=SCHEMA_REVISION:
                return JSONResponse(status_code=503,content={'status':'migration_required','database':'PostgreSQL',
                    'schema_revision':revision,'expected_revision':SCHEMA_REVISION,
                    'detail':'Executer python -m alembic upgrade head avant de lancer les fonctions metier.'})
        return {"status":"ok","database":"PostgreSQL","schema_revision":revision,"hardware_connected":False}
    except Exception:
        return JSONResponse(status_code=503,content={"status":"degraded","database":"unavailable",
                            "detail":"Configurer PostgreSQL puis executer Alembic et le seed."})


@router.get("/twin")
def twin(db: DB):
    return Workflow(db).twin()


@router.get("/machines")
def machines(db: DB):
    return Workflow(db).twin()["machines"]


@router.get("/molds")
def molds(db: DB):
    return Workflow(db).repo.load().molds


@router.get("/products")
def products(db: DB):
    return Workflow(db).repo.load().products


@router.get("/orders")
def orders(db: DB):
    flow = Workflow(db)
    data = flow.twin()
    factory = flow.repo.load()
    completed = set(data["completed_operations"])
    running = set(data["running_operations"])
    ops = {op.order_id:op.id for op in factory.operations}
    return [dict(o.model_dump(),status="COMPLETED" if ops[o.id] in completed else
                 "IN_PROGRESS" if ops[o.id] in running else "PENDING") for o in factory.orders]


@router.post("/orders/import",status_code=201)
def import_csv(db: DB, file: UploadFile = File(...)):
    data = file.file.read(2_000_001)
    if len(data) > 2_000_000:
        raise ValueError("CSV limite a 2 Mo")
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("Le CSV doit etre encode en UTF-8") from exc
    factory = Workflow(db).import_csv(content)
    return {"orders":len(factory.orders),"revision":factory.revision}


@router.post("/schedules/generate",status_code=201)
def generate(request: SolveRequest,db: DB):
    return Workflow(db).propose(request)


@router.get("/schedules/current")
def current(db: DB):
    flow = Workflow(db)
    row = flow.repo.current()
    if row is None:
        raise LookupError("Aucun planning applique ; generer puis accepter une proposition")
    return dict(version_dict(row),stale=row.basis_revision != flow.repo.load().revision)


@router.get("/schedules/history")
def history(db: DB):
    return [version_dict(row) for row in db.scalars(select(VersionRow).order_by(VersionRow.created_at))]


@router.get("/schedules/compare")
def compare(db: DB,before_id: str,after_id: str):
    return Workflow(db).compare(before_id,after_id)


@router.get("/schedules/{version_id}")
def version(version_id: str,db: DB):
    return version_dict(Workflow(db).repo.version(version_id))


@router.post("/schedules/{version_id}/undo")
def undo_automatic(version_id: str, db: DB):
    from app.services.auto_replanning import undo
    return undo(Workflow(db), version_id)


@router.post("/events/{event_id}/return")
def machine_return(event_id: str, db: DB):
    from app.services.auto_replanning import request_return
    return request_return(Workflow(db), event_id)


@router.post("/schedules/{version_id}/accept")
def accept(version_id: str,decision: Decision,db: DB):
    return Workflow(db).decide(version_id,True,decision.comment)


@router.post("/schedules/{version_id}/reject")
def reject(version_id: str,decision: Decision,db: DB):
    return Workflow(db).decide(version_id,False,decision.comment)


@router.post("/schedules/{version_id}/reject-and-replan")
def reject_and_replan(version_id: str, decision: Decision, db: DB):
    from app.services.auto_replanning import retry
    return retry(Workflow(db), version_id, decision.comment)


@router.post("/events",status_code=201)
def event(request: EventInput,db: DB):
    return Workflow(db).receive_event(request)


@router.post("/schedules/{version_id}/outcome", status_code=201)
def record_outcome(version_id: str, request: ProductionOutcome, db: DB):
    return Workflow(db).record_outcome(version_id, request)


@router.get("/events")
def events(db: DB, archived: bool=False):
    return [dict(id=r.id,status=r.status,payload=r.payload,analysis=r.analysis,
                 created_at=r.created_at.isoformat(), closed_at=r.closed_at, archived_at=r.archived_at)
            for r in db.scalars(select(EventRow).where(EventRow.archived_at.is_not(None) if archived
                else EventRow.archived_at.is_(None)).order_by(EventRow.created_at))]


@router.get("/events/{event_id}/recommendation")
def recommendation(event_id: str, db: DB):
    """Read-only experimental selector. Never submits a plan."""
    return Workflow(db).recommendation(event_id)


@router.post("/events/{event_id}/replan",status_code=201)
def replan(event_id: str,request: SolveRequest,db: DB):
    return Workflow(db).propose(request,event_id)


@router.post("/monitoring/run")
def monitor(request: MonitoringRequest,db: DB):
    return Workflow(db).monitor(Thresholds(**request.model_dump()))


@router.get("/alerts")
def alerts(db: DB, archived: bool=False, active: bool=False, offset: int=0, limit: int=500):
    from app.services.incident_state import open_incidents
    from app.services.telemetry_service import alert_dict
    if active:
        return [alert_dict(row) for row in open_incidents(db, Workflow(db).repo.root().metadata_payload["now"]).values()]
    query = select(AlertRow).where(AlertRow.archived_at.is_not(None) if archived else AlertRow.archived_at.is_(None))
    query = query.order_by(AlertRow.payload["date"].as_string().desc(), AlertRow.id)
    return [dict(alert_dict(r), archived_at=r.archived_at) for r in db.scalars(
        query.limit(max(1, min(1000, limit))).offset(max(0, offset)))]


@router.get("/validations")
def validations(db: DB):
    return [dict(id=r.id,version_id=r.version_id,decision=r.decision,comment=r.comment,
                 created_at=r.created_at.isoformat()) for r in db.scalars(select(ValidationRow).order_by(ValidationRow.created_at))]


@router.get("/machine-history")
def machine_history(db: DB):
    return [dict(id=r.id,machine_id=r.machine_id,event_id=r.event_id,payload=r.payload)
            for r in db.scalars(select(MachineHistoryRow).join(EventRow).where(EventRow.archived_at.is_(None)))]


@router.get("/kpis")
def kpis(db: DB,version_id: str | None = None):
    flow = Workflow(db)
    row = flow.repo.version(version_id) if version_id else flow.repo.current()
    if row is None:
        raise LookupError("Aucun planning applique")
    return {"version_id":row.id,**row.kpis}


@router.post("/simulation")
def simulate(request: SimulationRequest,db: DB):
    from app.simulation.factory import simulate_plan
    row = Workflow(db).repo.version(request.version_id)
    from app.services.daily_history import record_simpy
    result = simulate_plan(Factory.model_validate(row.data_snapshot),Plan.model_validate(row.plan),request.until)
    record_simpy(db, row, result)
    return result


@router.get("/history/day")
def history_day(db: DB, day: date, simulated: bool = False, page: int = Query(1, ge=1),
                machine_id: str | None = None, newest: bool = False, alert_page: int | None = Query(None, ge=1)):
    from app.services.daily_history import daily
    return daily(db, day, simulated, page, machine_id, newest, alert_page)


@router.get("/history/day.csv")
def history_csv(db: DB, day: date, simulated: bool = False, machine_id: str | None = None):
    from app.services.daily_history import csv_day
    return Response(content=csv_day(db, day, simulated, machine_id), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="historique-{day}.csv"'})


@router.get("/exports/{version_id}/{kind}")
def export(version_id: str,kind: str,db: DB):
    row = Workflow(db).repo.version(version_id)
    if kind == "schedule":
        rows = row.plan["tasks"]
        if not rows:
            raise ValueError("Planning sans operation")
    elif kind == "kpis":
        rows = [{k:v for k,v in row.kpis.items() if not isinstance(v,dict)}]
        rows[0].update({f"utilization_{k}":v for k,v in row.kpis.get("utilization",{}).items()})
        rows[0].update({f"downtime_{k}":v for k,v in row.kpis.get("downtime",{}).items()})
    else:
        raise LookupError("Export inconnu : schedule ou kpis")
    if not rows or not rows[0]:
        raise ValueError("Aucune donnee exportable pour cette version")
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output,fieldnames=list(rows[0]))
    writer.writeheader()
    # Prevent formulas when user-supplied identifiers are opened in Excel.
    writer.writerows({k:("'"+v if isinstance(v,str) and v.startswith(('=','+','-','@')) else v)
                     for k,v in item.items()} for item in rows)
    return Response(content=output.getvalue().encode("utf-8-sig"),media_type="text/csv",
                    headers={"Content-Disposition":f'attachment; filename="{kind}.csv"'})
