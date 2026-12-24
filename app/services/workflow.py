"""Orchestration transactionnelle des sept phases et validation humaine."""
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.models.entities import (VersionRow, EventRow, MachineHistoryRow, AlertRow, ValidationRow)
from app.repositories.factory_repository import FactoryRepository
from app.schemas.domain import Factory, Plan, EventInput, SolveRequest, ProductionOutcome
from app.services.data_service import synthetic_factory, import_orders_csv
from app.services.event_service import apply_event
from app.services import auto_replanning, incident_state
from app.services.scheduling_service import generate
from app.monitoring.rules import detect, Thresholds
from app.validation.plans import validate_plan
from app.kpis.metrics import calculate, compare_tasks
from app.rl.selector import recommend, observe
from app.rl.dqn import shadow
from app.rl.ppo import shadow as ppo_shadow


class ConflictError(ValueError):
    """Une proposition obsolete ou un etat incompatible ne peut etre applique."""


def version_dict(row: VersionRow) -> dict:
    return dict(id=row.id,parent_id=row.parent_id,event_id=row.event_id,state=row.state,
                basis_revision=row.basis_revision,created_at=row.created_at.isoformat(),
                plan=row.plan,kpis=row.kpis,configuration=row.configuration)


class Workflow:
    def __init__(self, session: Session):
        self.session = session
        self.repo = FactoryRepository(session)

    def seed(self, seed: int = 42) -> Factory:
        self.repo.lock()
        from app.models.entities import ScheduleRow
        if self.session.get(ScheduleRow,"factory") is not None:
            return self.repo.load()  # Never erase existing orders or history.
        factory = synthetic_factory(seed)
        self.repo.save(factory)
        return factory

    def import_csv(self, content: str) -> Factory:
        self.repo.lock()
        existing = self.repo.load()
        current = self.repo.current()
        if current and current.basis_revision != existing.revision:
            raise ConflictError("Accepter une proposition a jour avant un nouvel import")
        factory = import_orders_csv(existing,content)
        self.repo.save(factory)
        from app.services.daily_history import record_orders
        record_orders(self.session, factory, {o.id for o in existing.orders})
        return factory

    def receive_event(self, event: EventInput, *, allow_sensor_stop_chain: bool = False, sensor=False) -> dict:
        self.repo.lock()
        factory = self.repo.load()
        current = self.repo.current()
        if allow_sensor_stop_chain and event.type.value not in ("MACHINE_DOWN", "MACHINE_DELAY"):
            raise ConflictError("La poursuite d'un incident capteur ne concerne que les perturbations machine")
        if current and current.basis_revision != factory.revision and not allow_sensor_stop_chain:
            raise ConflictError("Valider une proposition a jour avant un nouvel evenement ; la reference est obsolete")
        manual = not sensor and event.type.value in ("MACHINE_DOWN", "MACHINE_DELAY")
        if manual and event.resource_id in incident_state.open_incidents(self.session, event.time, reconcile=True):
            raise ConflictError("Cette machine a déjà une alerte ouverte.")
        previous = Plan.model_validate(current.plan) if current else None
        updated,affected = apply_event(factory,event,previous)
        if allow_sensor_stop_chain:
            for pending in self.session.scalars(select(EventRow).where(EventRow.status=='ANALYZED')):
                if pending.analysis.get('automation'):
                    job = pending.analysis['automation']
                    pending.analysis = {**pending.analysis, 'automation':dict(job, status='SUPERSEDED')}
        row = EventRow(type=event.type.value,status="NEW",payload=event.model_dump(mode="json"),analysis={})
        self.session.add(row)
        self.session.flush()
        self.repo.save(updated)
        needs = bool(affected) or current is None
        row.status = "ANALYZED"
        row.analysis = dict(affected_operations=affected,replanning_required=needs,
                            revision=updated.revision,
                            reason="Operations impactees ou absence de planning" if needs else "Aucune operation dans la plage ; revalidation du plan requise")
        if event.type.value in ("MACHINE_DOWN","MACHINE_DELAY"):
            self.session.add(MachineHistoryRow(machine_id=event.resource_id,event_id=row.id,payload=row.payload))
        if manual:
            incident_state.manual_alert(self.session, row)
        return dict(id=row.id,status=row.status,**row.analysis)

    def _observe_rl(self, factory, current, previous, event, *, cumulative=False):
        context = dict(mode='OBSERVATION', revision=factory.revision, event_id=event.id,
                       parent_id=current.id if current else None)
        if previous is None or (not cumulative and current.basis_revision != factory.revision - 1):
            return dict(**context, method=None, reason='Référence absente ou incidents cumulés.')
        incident = EventInput.model_validate(event.payload)
        # A production day starts at the planning origin and lasts 1440 minutes.
        resolved = self.session.scalars(select(EventRow.payload).where(EventRow.status=='RESOLVED',
            EventRow.analysis['informational'].as_boolean().is_not(True),
            EventRow.analysis['correction_of'].as_string().is_(None)))
        stage = sum(p['time']//1440 == incident.time//1440 for p in resolved)
        if cumulative and stage >= 4:
            # Use the experimental pooled model on rolling pairs for live stops only.
            return {**context, 'stage':stage+1, 'observation':observe(factory, previous, incident),
                    'method':None, 'reason':'Fenêtre glissante hors benchmark des quatre premiers incidents.',
                    'dqn':None, 'ppo':None, 'rolling':True}
        if stage >= 2:
            from app.rl.continuation import advise
            return {**context, **advise(stage, observe(factory, previous, incident))}
        advice = recommend(stage, factory, previous, incident)
        obs = advice.get('observation') or observe(factory, previous, incident)
        return {**context, **advice, 'dqn': shadow(stage, obs), 'ppo': ppo_shadow(stage, obs)}

    def recommendation(self, event_id: str) -> dict:
        self.repo.lock()
        event, factory = self.repo.event(event_id), self.repo.load()
        if event.type == "MACHINE_RETURN":
            return dict(method=None, reason="Retour de machine hors périmètre du modèle.")
        if event.status != 'ANALYZED' or event.analysis.get('revision') != factory.revision:
            raise ConflictError('Événement résolu ou obsolète.')
        current = self.repo.current()
        previous = Plan.model_validate(current.plan) if current else None
        return self._observe_rl(factory, current, previous, event)

    def unavailable_machines(self, factory):
        incidents = incident_state.open_incidents(self.session, factory.now)
        scheduled = {b.resource_id for b in factory.blocks if b.resource_type == "machine"}
        return tuple(m.id for m in factory.machines if incident_state.is_down(incidents.get(m.id))
                     or (m.state == "DOWN" and m.id not in scheduled))

    def propose(self, request: SolveRequest, event_id: str | None = None) -> dict:
        self.repo.lock()
        if "seconds" not in request.model_fields_set:
            from app.config import load_settings
            request = request.model_copy(update={"seconds":load_settings().solver_seconds})
        factory = self.repo.load()
        event = self.repo.event(event_id) if event_id else None
        if event and (event.status == "RESOLVED" or event.analysis.get("revision") != factory.revision):
            raise ConflictError("Evenement deja resolu ou depasse par une nouvelle revision")
        current = self.repo.current()
        previous = Plan.model_validate(current.plan) if current else None
        if event and event.analysis.get("automation"):
            job = event.analysis["automation"]
            if job.get("status") == "PROPOSED":
                return version_dict(self.repo.version(job["version"]))
            raise ConflictError("Incident géré par le pilotage automatique.")
        if event and event.analysis.get("replanning"):
            # Legacy clients may request the already generated pair again.
            batch = event.analysis["replanning"]
            stored = [self.repo.version(key) for key in batch["proposals"]]
            open_rows = [r for r in stored if r.state == "PROPOSED"]
            if not open_rows:
                raise ConflictError("Calcul terminé. Aucune proposition ouverte pour cet incident.")
            preferred = "ASSISTED" if request.mode == "ASSISTED" else "REFERENCE"
            return version_dict(next((r for r in open_rows if r.configuration["role"] == preferred), open_rows[0]))
        if not event:
            request = request.model_copy(update={"excluded_machines": self.unavailable_machines(factory)})
        configuration = request.model_dump(mode='json')
        assisted = request.mode == 'ASSISTED'
        if assisted and not event:
            raise ValueError('Assistance RL réservée à un événement confirmé.')
        if event and request.mode != 'MANUAL':
            advice = self._observe_rl(factory, current, previous, event)
            if assisted:
                agent = advice.get('dqn')
                advice.update(mode=request.mode, fallback=None if agent else 'Double DQN indisponible ou hors périmètre.')
                request = request.model_copy(update={'method': agent['method'] if agent else 'CP-SAT'})
            configuration['rl'] = advice
        if assisted:
            from app.rl.hybrid import compare
            plan, reference, comparison = compare(factory, request, previous, generate)
            advice['comparison'] = comparison
            first = comparison['attempts'][0]
            if first['kpis'] is None and request.method != 'CP-SAT':
                advice['fallback'] = f"{request.method} : {first['status']}"
            request = request.model_copy(update={'method':plan.method})
        else:
            plan = generate(factory, request, previous)
            reference = plan if request.method == 'CP-SAT' else None
        configuration['method'] = request.method
        if 'rl' in configuration:
            configuration['rl']['selected_method'] = request.method
        if reference is not None:
            from app.services.capabilities import record_solver_result
            record_solver_result(reference)
        valid = plan.status in ("FEASIBLE","OPTIMAL")
        row = VersionRow(parent_id=current.id if current else None, event_id=event_id,
                         basis_revision=factory.revision,state="PROPOSED" if valid else "FAILED",
                         plan=plan.model_dump(mode="json"),configuration=configuration,
                         data_snapshot=factory.model_dump(mode="json"),
                         kpis=calculate(factory,plan,previous) if valid else {})
        self.session.add(row)
        self.session.flush()
        return version_dict(row)

    def decide(self, version_id: str, accept: bool, comment: str, *, automatic=False) -> dict:
        self.repo.lock()
        row = self.repo.version(version_id)
        root, factory = self.repo.root(), self.repo.load()
        if row.state != "PROPOSED":
            raise ConflictError("Seule une proposition en attente peut etre acceptee ou rejetee")
        if accept:
            if automatic and (not row.event_id or auto_replanning.mode() != "automatique"):
                raise ConflictError("Une acceptation manuelle est nécessaire.")
            if row.basis_revision != factory.revision or row.parent_id != root.applied_id:
                raise ConflictError("Proposition obsolete : recalculer depuis l'etat applique")
            current = self.repo.current()
            if not row.event_id:
                unavailable = self.unavailable_machines(factory)
                if any(t["machine_id"] in unavailable and t["start"] >= factory.now for t in row.plan["tasks"]):
                    raise ConflictError("Une machine est indisponible. Régénérez le planning.")
            errors = validate_plan(factory,Plan.model_validate(row.plan),Plan.model_validate(current.plan) if current else None)
            if errors:
                raise ConflictError("Validation independante echouee : " + "; ".join(errors))
            root.applied_id = row.id
            row.state = "ACCEPTED"
            auto_replanning.supersede(self.session, row.id, except_id=row.id)
            resolved = []
            # Resolve all events represented by this accepted data revision.
            for event in self.session.scalars(select(EventRow).where(EventRow.status == "ANALYZED")):
                if event.analysis.get("revision",factory.revision+1) <= factory.revision:
                    event.status = "RESOLVED"
                    resolved.append(event.id)
            if automatic:
                row.configuration = {**row.configuration, "automatic_accept": True, "resolved_events": resolved}

        else:
            row.state = "REJECTED"
            if row.configuration.get('automatic') and row.event_id:
                event = self.repo.event(row.event_id)
                if event.status == 'ANALYZED' and row.basis_revision == factory.revision:
                    job = event.analysis['automation']
                    event.analysis = {**event.analysis, 'automation': {
                        'status':'QUEUED', 'attempt':job['attempt']+1}}
        self.session.add(ValidationRow(version_id=row.id,decision="ACCEPT" if accept else "REJECT",comment=comment))
        self.session.flush()
        return version_dict(row)

    def record_outcome(self, version_id: str, request: ProductionOutcome) -> dict:
        from datetime import datetime, timezone
        self.repo.lock()
        row = self.repo.version(version_id)
        if not row.event_id or row.state != 'ACCEPTED':
            raise ConflictError('Seule une replanification acceptée peut recevoir un bilan.')
        if 'outcome' in row.configuration:
            raise ConflictError('Bilan déjà enregistré.')
        if self.repo.root().applied_id != version_id or self.repo.load().revision != row.basis_revision:
            raise ConflictError('Le planning a été remplacé ou perturbé.')
        snapshot = Factory.model_validate(row.data_snapshot)
        if snapshot.synthetic and request.source == 'PRODUCTION':
            raise ValueError('Usine synthétique : utiliser SIMULATION.')
        completed = request.completion_minutes
        orders = {o.id:o for o in snapshot.orders}
        if set(completed) != set(orders) or any(completed[k] < o.received for k,o in orders.items()):
            raise ValueError('Fournir la minute de fin de chaque commande après réception.')
        delays = {k:max(0,completed[k]-o.deadline) for k,o in orders.items()}
        outcome = dict(**request.model_dump(), recorded_at=datetime.now(timezone.utc).isoformat(),
                       weighted_tardiness=sum(orders[k].priority*d for k,d in delays.items()),
                       makespan=max(completed.values()),
                       on_time_delivery=sum(d == 0 for d in delays.values())/len(orders))
        row.configuration = {**row.configuration, 'outcome':outcome}
        self.session.flush()
        return outcome

    def _alerts(self, factory, plan, event_id=None, thresholds=Thresholds()):
        # Reconcile explicit rule checks. Sensor incidents already own their alert.
        existing = {(row.payload["type"], row.payload["resource_id"]): row
                    for row in self.session.scalars(select(AlertRow).where(
                        AlertRow.archived_at.is_(None), AlertRow.payload["active"].as_boolean().is_(True),
                        AlertRow.payload["source"].as_string() == "RULES"))}
        rows = []
        seen = set()
        for alert in detect(factory, plan, thresholds):
            key = (alert["type"], alert["resource_id"])
            if key in seen or key[0] in {"LONG_STOP", "MACHINE_DOWN"}:
                continue
            seen.add(key)
            row = existing.pop(key, None)
            if row is None:
                row = AlertRow(event_id=event_id, payload={**alert, "active": True, "source": "RULES"})
                self.session.add(row)
            rows.append(row)
        for row in existing.values():
            incident_state.close(self.session, row)
        self.session.flush()
        return rows

    def monitor(self, thresholds: Thresholds) -> list[dict]:
        self.repo.lock()
        current = self.repo.current()
        factory = self.repo.load()
        rows = self._alerts(factory, Plan.model_validate(current.plan) if current else None, thresholds=thresholds)
        rows.extend(incident_state.open_incidents(self.session, factory.now, reconcile=True).values())
        return [dict(id=r.id, **r.payload) for r in rows]

    def twin(self) -> dict:
        factory = self.repo.load()
        current = self.repo.current()
        data = factory.model_dump(mode="json")
        unavailable = self.unavailable_machines(factory)
        for machine in data["machines"]:
            if machine["state"] in ("AVAILABLE", "DOWN"):
                machine["state"] = "DOWN" if machine["id"] in unavailable else "AVAILABLE"
        plan = Plan.model_validate(current.plan) if current else None
        tasks = plan.tasks if plan else []
        complete = {t.operation_id for t in tasks if t.end <= factory.now}
        running = {t.operation_id for t in tasks if t.start < factory.now < t.end}
        operation_by_order = {op.order_id:op.id for op in factory.operations}
        for order in data["orders"]:
            key = operation_by_order[order["id"]]
            order["status"] = "COMPLETED" if key in complete else "IN_PROGRESS" if key in running else "PENDING"
        from app.services.production_clock import quantities
        data["estimated_units"] = quantities(factory, plan)
        data["return_offers"] = list(self.session.scalars(select(EventRow.id).where(
            EventRow.archived_at.is_(None),
            EventRow.analysis["return_offer"]["detected_at"].as_string().is_not(None),
            EventRow.analysis["return_offer"]["event_id"].as_string().is_(None)
        ).order_by(EventRow.created_at)))
        data.update(applied_version_id=current.id if current else None,
                    applied_plan_stale=bool(current and current.basis_revision != factory.revision),
                    completed_operations=sorted(complete),
                    running_operations=sorted(running),
                    waiting_orders=[o["id"] for o in data["orders"] if o["status"] == "PENDING"],
                    pending_operations=[op.id for op in factory.operations if op.id not in {t.operation_id for t in tasks if t.start < factory.now}],
                    source="SYNTHETIC_SIMULATION" if factory.synthetic else "IMPORTED_FACTORY_DATA",
                    hardware_connected=False)
        return data

    def compare(self, before_id: str, after_id: str) -> dict:
        before,after = self.repo.version(before_id),self.repo.version(after_id)
        return dict(before=version_dict(before),after=version_dict(after),
                    changes=compare_tasks(Plan.model_validate(before.plan),Plan.model_validate(after.plan)),
                    warning="Snapshots differents si nouvelles commandes ; comparer aussi les operations communes")
