"""Durable, revision-scoped Wokwi optimisation. No solver holds a factory lock."""
import logging
import threading
import time
from uuid import uuid4

from sqlalchemy import select
from app.database.database import session_factory
from app.models.entities import EventRow, VersionRow, AlertRow
from app.optimizer.portfolio import compete, fingerprint
from app.schemas.domain import Plan
from app.services.workflow import Workflow, version_dict
from app.validation.plans import validate_plan

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 12


def latest(session, revision):
    return session.scalar(select(EventRow).where(
        EventRow.status == 'ANALYZED',
        EventRow.analysis['revision'].as_integer() == revision,
        EventRow.analysis['automation'].is_not(None)))


def update(event, **values):
    event.analysis = {**event.analysis, 'automation':{**event.analysis['automation'], **values}}


def claim(session):
    flow = Workflow(session)
    # Poll only the durable queue. Do not load the factory while idle.
    pending = select(EventRow.id).where(EventRow.status == 'ANALYZED',
        EventRow.analysis['automation']['status'].as_string().in_(['QUEUED','RUNNING']))
    if not session.scalar(pending.limit(1)):
        return
    flow.repo.lock()
    factory = flow.repo.load()
    event = latest(session, factory.revision)
    if not event:
        return
    job = event.analysis['automation']
    if job['status'] == 'RUNNING' and job['lease'] > time.time():
        return
    if job['status'] not in ('RUNNING','QUEUED'):
        return
    if job['attempt'] > MAX_ATTEMPTS:
        update(event, status='LIMIT')
        return
    current = flow.repo.current()
    previous = Plan.model_validate(current.plan) if current else None
    incident_ids = list(session.scalars(select(EventRow.id).where(EventRow.status=='ANALYZED')))
    adjustment = event.analysis.get("adjustment")
    if adjustment:
        # Condition on the corrected duration, without rewriting the original evidence.
        event = EventRow(id=event.id, payload={**event.payload,
                         "duration":adjustment["new_end"]-event.payload["time"]})
    advice = flow._observe_rl(factory, current, previous, event, cumulative=True)
    if adjustment:
        advice["adjustment"] = adjustment
    from app.rl.workshop import advise
    from app.schemas.domain import EventInput
    advise(factory, previous, EventInput.model_validate(event.payload), advice)
    excluded = {fingerprint(Plan.model_validate(row.plan)) for row in session.scalars(
        select(VersionRow).where(VersionRow.basis_revision==factory.revision,
                                 VersionRow.state=='REJECTED'))}
    token = uuid4().hex
    event = flow.repo.event(event.id)
    update(event, status='RUNNING', token=token, lease=time.time()+120)
    return dict(event_id=event.id, token=token, factory=factory, previous=previous,
                parent=current.id if current else None, advice=advice, excluded=excluded,
                attempt=job['attempt'], incidents=incident_ids)


def publish(session, task, result):
    flow = Workflow(session)
    flow.repo.lock()
    event = flow.repo.event(task['event_id'])
    if event.status != 'ANALYZED' or event.analysis['automation'].get('token') != task['token']:
        return
    if event.analysis['automation']['status'] != 'RUNNING':
        return
    factory = flow.repo.load()
    if factory.revision != task['factory'].revision or flow.repo.root().applied_id != task['parent']:
        update(event, status='SUPERSEDED')
        return
    plan, winner, comparison = result
    if not plan:
        status = 'EXHAUSTED' if task['excluded'] else 'NO_SOLUTION'
        update(event, status=status, comparison=comparison)
        return
    if validate_plan(factory, plan, task['previous']) or fingerprint(plan) in task['excluded']:
        raise ValueError("Proposition invalide ou déjà rejetée")
    advice = task['advice']
    agent = advice.get('dqn')
    reason = (f"{plan.method} obtient le meilleur score admissible ({winner['score']:.2f}). "
              f"{winner['kpis']['total_tardiness']} min de retard cumulé, "
              f"{winner['kpis']['stability']:.1%} de stabilité.")
    plan.explanation.append(reason)
    advice.update(mode='ASSISTED', selected_method=plan.method, comparison=comparison,
                  fallback=None if agent else 'DQN indisponible, comparaison complète.')
    row = VersionRow(parent_id=task['parent'], event_id=event.id, basis_revision=factory.revision,
        state='PROPOSED', plan=plan.model_dump(mode='json'), kpis=winner['kpis'],
        data_snapshot=factory.model_dump(mode='json'),
        configuration=dict(automatic=True, method=plan.method, mode='ASSISTED', rl=advice,
            incidents=task['incidents'], attempt=task['attempt'], fingerprint=winner['fingerprint']))
    session.add(row)
    session.flush()
    update(event, status='PROPOSED', version=row.id)


def tick():
    with session_factory().begin() as session:
        task = claim(session)
    if task is None:
        return
    try:
        result = compete(task['factory'], task['previous'], task['advice'],
                         task['excluded'], task['attempt'])
        with session_factory().begin() as session:
            publish(session, task, result)
    except Exception:
        logger.exception("Optimisation interrompue")
        with session_factory().begin() as session:
            flow = Workflow(session)
            flow.repo.lock()
            event = flow.repo.event(task['event_id'])
            job = event.analysis['automation']
            if job.get('token') == task['token'] and job['status'] == 'RUNNING':
                errors = job.get('errors', 0)+1
                update(event, status='QUEUED' if errors < 3 else 'ERROR', errors=errors)


def recover_partial_stops(session):
    """Reconcile active direct stops previously masked by a shorter warning block."""
    from app.schemas.telemetry import MonitorConfig
    from app.services.telemetry_service import TelemetryService
    service = TelemetryService(session)
    service.flow.repo.lock()
    for alert in session.scalars(select(AlertRow).where(
            AlertRow.event_id.is_(None), AlertRow.payload['source'].as_string()=='WOKWI',
            AlertRow.payload['type'].as_string()=='SENSOR_STOP',
            AlertRow.payload['active'].as_boolean().is_(True),
            AlertRow.policy['status'].as_string()=='ALREADY_COVERED')):
        config = MonitorConfig.model_validate(alert.payload['monitor_config'])
        policy = service._policy(alert.payload, config)
        if policy['status'] in {'READY', 'NO_IMPACT', 'REVIEW_REQUIRED'}:
            service._create_event(alert, policy, automatic=True)


def start(*, supervise_mqtt=True):
    stop = threading.Event()

    def run():
        from app.services.wokwi import listener
        reconciled = False
        check_at = 0.
        while not stop.wait(.75):
            if supervise_mqtt and time.monotonic() >= check_at:
                check_at = time.monotonic()+5
                try:
                    listener.supervise()
                except Exception:
                    logger.exception("Supervision MQTT indisponible")
            try:
                if not reconciled:
                    with session_factory().begin() as session:
                        recover_partial_stops(session)
                    reconciled = True
                tick()
            except Exception:
                logger.exception("File automatique indisponible")
                stop.wait(5)

    worker = threading.Thread(target=run, daemon=True, name='wokwi-replanning')
    worker.start()

    def shutdown():
        stop.set()
        worker.join(timeout=10)
    return shutdown


def live(session):
    from datetime import datetime, timezone
    from app.models.entities import DetectorStateRow, SensorReadingRow
    from app.services.wokwi import listener, load_wokwi_config
    root = Workflow(session).repo.root()
    event = latest(session, root.revision)
    job = event.analysis['automation'] if event else {}
    cfg = load_wokwi_config()
    now = datetime.now(timezone.utc)
    rows = session.execute(select(DetectorStateRow, SensorReadingRow).join(
        SensorReadingRow, DetectorStateRow.last_reading_id == SensorReadingRow.id
    ).where(DetectorStateRow.source=='WOKWI'))
    latest_rows = {state.machine_id:(state, row) for state,row in rows}
    machines = []
    for machine in cfg['machines'].values():
        state, row = latest_rows.get(machine, (None, None))
        age = (now-row.recorded_at).total_seconds() if row else None
        faults = state.state.get('wokwi_faults', {}) if state else {}
        active = {key for key, value in faults.items() if value.get('active')}
        status = ('NO_DATA' if age is None or age > cfg['stream']['stale_after_seconds']
                  else 'DOWN' if 'running' in active else 'WARNING' if active else 'NORMAL')
        machines.append(dict(machine_id=machine, status=status, age_seconds=age,
                             latest=row.payload if row else None))
    alerts = session.scalars(select(AlertRow).where(AlertRow.payload['source'].as_string()=='WOKWI',
        AlertRow.payload['active'].as_boolean().is_(True)))
    from app.services.production_clock import quantities
    repo = Workflow(session).repo
    current = repo.current()
    amounts = quantities(repo.load(), Plan.model_validate(current.plan)) if current else {}
    return dict(**listener.stream_health(), minute=root.metadata_payload["now"], estimated_units=amounts,
                paused=not current or current.basis_revision != root.revision,
                key=[job.get('status','MONITORING'),job.get('version'),root.applied_id,job.get('attempt')],
                machines=machines, connected=listener.connected, alerts=[a.payload for a in alerts])


def overview(session):
    from app.kpis.metrics import compare_tasks
    flow = Workflow(session)
    factory = flow.repo.load()
    event = latest(session, factory.revision)
    job = event.analysis['automation'] if event else {}
    version = None
    changes = []
    if job.get('status') == 'PROPOSED':
        row = flow.repo.version(job['version'])
        if row.state == 'PROPOSED':
            version = version_dict(row)
            parent = flow.repo.version(row.parent_id) if row.parent_id else None
            changes = compare_tasks(Plan.model_validate(parent.plan) if parent else None,
                                    Plan.model_validate(row.plan))
    history = session.scalars(select(VersionRow).where(
        VersionRow.configuration['automatic'].as_boolean().is_(True)
        ).order_by(VersionRow.created_at.desc()).limit(25))
    return dict(status=job.get('status','MONITORING'), attempt=job.get('attempt'),
        version=version, changes=changes, origin=factory.origin, now=factory.now,
        blocks=[b.model_dump() for b in factory.blocks], applied=flow.repo.root().applied_id,
        history=[dict(id=r.id, method=r.plan['method'], state=r.state, revision=r.basis_revision,
                      attempt=r.configuration['attempt'], date=r.created_at) for r in history])
