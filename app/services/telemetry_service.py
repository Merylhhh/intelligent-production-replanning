"""Ingestion atomique -> stockage -> detection -> politique -> Event Manager."""
from datetime import datetime,timedelta
from sqlalchemy import select,func
from sqlalchemy.orm import Session
from app.models.entities import SensorReadingRow,DetectorStateRow,AlertRow
from app.schemas.domain import Plan
from app.schemas.telemetry import Reading,IngestRequest,SensorSimulation,MonitorConfig,StopConfirmation
from app.monitoring.ewma import evaluate
from app.monitoring.policy import assess,proposed_event
from app.services.sensor_simulation import generate_readings
from app.services.stop_review import StopWindow, review_policy, compare_impact
from app.services.workflow import Workflow,ConflictError


def alert_dict(row: AlertRow) -> dict:
    return {**row.payload,'id':row.id,'event_id':row.event_id,'reading_id':row.reading_id,
            'policy':row.policy or {}}


class TelemetryService:
    def __init__(self, session: Session):
        self.session = session
        self.flow = Workflow(session)

    def _policy(self, payload: dict, config: MonitorConfig) -> dict:
        factory,current = self.flow.repo.load(),self.flow.repo.current()
        return assess(payload,factory,Plan.model_validate(current.plan) if current else None,config,
                      reference_stale=bool(current and current.basis_revision!=factory.revision))

    def ingest(self, request: IngestRequest) -> dict:
        self.flow.repo.lock()
        factory = self.flow.repo.load()
        if request.expected_revision is not None and factory.revision != request.expected_revision:
            raise ConflictError('Etat de production modifie : mesure du replay refusee')
        if request.expected_plan_id is not None:
            current = self.flow.repo.current()
            if not current or current.id != request.expected_plan_id or current.basis_revision != factory.revision:
                raise ConflictError('Planning applique modifie ou obsolete : mesure du replay refusee')
        origin = datetime.fromisoformat(factory.origin)
        ids = set()
        for reading in request.readings:
            if reading.id in ids:
                raise ValueError('Identifiant de mesure duplique dans le lot')
            ids.add(reading.id)
            if reading.machine_id not in {m.id for m in factory.machines}:
                raise ValueError('Mesure pour une machine inconnue')
            expected = origin+timedelta(minutes=reading.time)
            if reading.time>factory.horizon or abs((reading.timestamp-expected).total_seconds())>.001:
                raise ValueError('Horodatage incoherent : timestamp doit correspondre a origine + time minutes')
        created,duplicates,alerts = 0,0,[]
        config = request.config.model_dump(mode='json')
        for reading in sorted(request.readings,key=lambda r:(r.timestamp,r.machine_id,r.source)):
            payload = reading.model_dump(mode='json')
            existing = self.session.get(SensorReadingRow,reading.id)
            if existing:
                # Compare parsed timestamps rather than timezone spelling in JSON.
                if Reading.model_validate(existing.payload)!=reading:
                    raise ConflictError('Identifiant de mesure deja utilise avec un contenu different')
                duplicates += 1
                continue
            state_id = reading.machine_id+':'+reading.source
            state = self.session.get(DetectorStateRow,state_id)
            if state and state.config!=config:
                raise ConflictError('Configuration du flux EWMA differente. Conserver les parametres du flux existant.')
            if state and reading.timestamp<=state.last_timestamp:
                raise ConflictError('Mesures hors ordre ou horodatage deja utilise ; ingestion chronologique requise par flux')
            result = evaluate(reading,request.config,state.state if state else None)
            row = SensorReadingRow(id=reading.id,machine_id=reading.machine_id,source=reading.source,
                observed_at=reading.timestamp,planning_time=reading.time,payload=payload,analysis=result.analysis)
            self.session.add(row)
            self.session.flush()
            if state is None:
                state = DetectorStateRow(id=state_id,machine_id=reading.machine_id,source=reading.source,
                    last_reading_id=reading.id,last_timestamp=reading.timestamp,config=config,state=result.state)
                self.session.add(state)
            else:
                state.last_reading_id,state.last_timestamp,state.state = reading.id,reading.timestamp,result.state
            for observation in result.alerts:
                policy = self._policy(observation,request.config)
                alert = AlertRow(reading_id=reading.id,dedup_key=f'{reading.id}:{observation["type"]}',
                                 payload={**observation,'monitor_config':config},policy=policy)
                self.session.add(alert)
                self.session.flush()
                if request.policy_mode=='AUTO_STOP' and policy['automatic_allowed']:
                    self._create_event(alert,policy)
                alerts.append(alert)
            created += 1
            self.session.flush()
        return dict(created=created,duplicates=duplicates,alerts=[alert_dict(a) for a in alerts],
                    policy_mode=request.policy_mode,applied_plan_changed=False)

    def simulate(self, request: SensorSimulation) -> dict:
        self.flow.repo.lock()
        factory = self.flow.repo.load()
        latest = self.session.scalar(select(func.max(SensorReadingRow.planning_time)).where(
            SensorReadingRow.machine_id==request.machine_id,SensorReadingRow.source=='SIMULATED'))
        start = request.start_time if request.start_time is not None else max(factory.now,latest+request.interval_minutes if latest is not None else factory.now)
        readings = generate_readings(factory,request,start)
        return self.ingest(IngestRequest(readings=readings,config=request.config,policy_mode=request.policy_mode))

    def _create_event(self, alert: AlertRow, policy: dict) -> dict:
        result = self.flow.receive_event(proposed_event(policy))
        event = self.flow.repo.event(result['id'])
        event.analysis = {**event.analysis,'origin':'SENSOR_POLICY','alert_id':alert.id,
                          'reading_id':alert.reading_id,'source':alert.payload['source'],
                          'policy_reason':policy['reason'],'assumption':policy['assumption']}
        if 'stop_review' in policy:
            event.analysis = {**event.analysis, 'stop_review': policy['stop_review']}
        alert.event_id = result['id']
        alert.policy = {**policy,'status':'EVENT_CREATED','event_id':result['id'],
                        'requires_replanning':result['replanning_required']}
        self.session.flush()
        return result

    def _alert(self, alert_id: str) -> AlertRow:
        row = self.session.get(AlertRow,alert_id)
        if row is None or row.reading_id is None:
            raise LookupError('Alerte de mesure introuvable')
        return row

    def _stop_window(self, alert: dict) -> StopWindow:
        # The history table in the dashboard is paginated. Use the full stream here.
        minute = SensorReadingRow.planning_time
        running = SensorReadingRow.payload['running'].as_boolean()
        stream = (SensorReadingRow.machine_id == alert['resource_id'],
                  SensorReadingRow.source == alert['source'], minute >= alert['time'])
        restart = self.session.scalar(select(func.min(minute)).where(*stream, running.is_(True)))
        stopped = select(func.max(minute)).where(*stream, running.is_(False))
        if restart is not None:
            stopped = stopped.where(minute < restart)
        return StopWindow(alert['time'], self.session.scalar(stopped), restart)

    def _stop_policy(self, row: AlertRow, duration_minutes: int | None):
        factory, current = self.flow.repo.load(), self.flow.repo.current()
        plan = Plan.model_validate(current.plan) if current else None
        policy = review_policy(row.id, row.payload, self._stop_window(row.payload), factory, plan,
                               current.id if current else None,
                               bool(current and current.basis_revision != factory.revision), duration_minutes)
        return factory, plan, policy

    def review_stop(self, alert_id: str, duration_minutes: int | None = None) -> dict:
        self.flow.repo.lock()
        row = self._alert(alert_id)
        if row.payload['type'] != 'SENSOR_STOP':
            raise ValueError('Cet aperçu concerne uniquement les alertes d’arrêt.')
        if row.event_id:
            raise ConflictError('Un événement est déjà lié à cette alerte.')
        factory, plan, policy = self._stop_policy(row, duration_minutes)
        return dict(policy=policy, comparisons=compare_impact(factory, plan, policy))

    def confirm_event(self, alert_id: str, confirmation: StopConfirmation | None = None) -> dict:
        self.flow.repo.lock()
        row = self._alert(alert_id)
        if row.event_id:
            return dict(alert=alert_dict(row),event_id=row.event_id,already_created=True)
        if row.payload['type'] == 'SENSOR_STOP':
            if confirmation is None:
                raise ConflictError('Examinez la durée de l’arrêt avant de confirmer.')
            try:
                _, _, policy = self._stop_policy(row, confirmation.duration_minutes)
            except ValueError as exc:
                raise ConflictError('Durée périmée. Actualisez l’aperçu de l’arrêt.') from exc
            if confirmation.review_id != policy['stop_review']['review_id']:
                raise ConflictError('Mesures ou planning modifiés. Actualisez l’aperçu de l’arrêt.')
        else:
            if confirmation is not None:
                raise ValueError('La durée ne peut être choisie que pour un arrêt.')
            policy = self._policy(row.payload, MonitorConfig.model_validate(row.payload['monitor_config']))
        if policy['status'] not in {'READY','REVIEW_REQUIRED','NO_IMPACT'}:
            raise ConflictError(policy['reason'])
        result = self._create_event(row,{**policy,'human_confirmed':True})
        return dict(alert=alert_dict(row),event_id=result['id'],already_created=False)

    def readings(self, machine_id: str | None = None, limit: int = 200) -> list[dict]:
        query = select(SensorReadingRow)
        if machine_id:
            query = query.where(SensorReadingRow.machine_id==machine_id)
        rows = list(self.session.scalars(query.order_by(SensorReadingRow.observed_at.desc(),SensorReadingRow.id).limit(limit)))
        return [{**r.payload,'analysis':r.analysis,'recorded_at':r.recorded_at.isoformat()} for r in reversed(rows)]

    def alerts(self) -> list[dict]:
        rows = self.session.scalars(select(AlertRow).join(SensorReadingRow,AlertRow.reading_id==SensorReadingRow.id)
                                    .order_by(SensorReadingRow.observed_at.desc(),AlertRow.id))
        return [alert_dict(row) for row in rows]

    def status(self) -> dict:
        counts = self.session.execute(select(SensorReadingRow.source,func.count()).group_by(SensorReadingRow.source)).all()
        states = list(self.session.scalars(select(DetectorStateRow).order_by(DetectorStateRow.id)))
        return dict(hardware_connected=False,automatic_plan_application=False,
            source_counts={source:count for source,count in counts},
            streams=[dict(machine_id=s.machine_id,source=s.source,last_timestamp=s.last_timestamp.isoformat(),
                          config=s.config,samples=s.state.get('n',0),ewma=s.state.get('ewma')) for s in states])
