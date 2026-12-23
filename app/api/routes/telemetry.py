"""API de collecte simulee et importee ; aucun endpoint ne pretend connecter du materiel."""
from typing import Annotated
from fastapi import APIRouter,Depends,Query
from sqlalchemy.orm import Session
from app.database.database import get_session
from app.schemas.telemetry import IngestRequest,SensorSimulation,StopConfirmation
from app.services.telemetry_service import TelemetryService
from app.services.capabilities import capabilities,verify_solver

router = APIRouter()
DB = Annotated[Session,Depends(get_session)]


@router.get('/capabilities')
def get_capabilities():
    return capabilities()


@router.post('/diagnostics/cp-sat')
def verify_cp_sat():
    return verify_solver()


@router.get('/telemetry/status')
def status(db: DB):
    return TelemetryService(db).status()


@router.get('/health/mqtt')
def mqtt_health():
    from app.services.wokwi import listener
    return listener.health()


@router.get('/telemetry/readings')
def readings(db: DB,machine_id: str | None=None,limit: int=Query(default=200,ge=1,le=10000),
             source: str | None=None, minutes: int | None=Query(None, ge=1, le=1440), offset: int=Query(0,ge=0)):
    return TelemetryService(db).readings(machine_id,limit,source,minutes,offset)


@router.get('/telemetry/live')
def live(db: DB, machine_id: str):
    return TelemetryService(db).live(machine_id)


@router.get('/telemetry/alerts')
def alerts(db: DB):
    return TelemetryService(db).alerts()


@router.post('/telemetry/ingest',status_code=201)
def ingest(request: IngestRequest,db: DB):
    return TelemetryService(db).ingest(request)


@router.post('/telemetry/simulate',status_code=201)
def simulate(request: SensorSimulation,db: DB):
    return TelemetryService(db).simulate(request)


@router.get('/telemetry/alerts/{alert_id}/review')
def review_stop(alert_id: str, db: DB, duration_minutes: int | None = Query(default=None, ge=1, le=1000000)):
    return TelemetryService(db).review_stop(alert_id, duration_minutes)


@router.post('/telemetry/alerts/{alert_id}/event',status_code=201)
def confirm_event(alert_id: str, db: DB, confirmation: StopConfirmation | None = None):
    return TelemetryService(db).confirm_event(alert_id, confirmation)
