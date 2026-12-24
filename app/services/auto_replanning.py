"""One transaction per confirmed incident, under FactoryRepository.lock()."""
from datetime import datetime, timezone
import json
import logging
import tomllib

from sqlalchemy import select

from app.config import PROJECT_ROOT
from app.kpis.metrics import calculate
from app.models.entities import EventRow, VersionRow, ValidationRow
from app.rl.hybrid import compare
from app.schemas.domain import Plan, SolveRequest
from app.services.scheduling_service import generate
from app.validation.plans import validate_plan

LOG = logging.getLogger(__name__)
CONFIG = PROJECT_ROOT / "config/validation.toml"
FIELDS = ("total_delay", "late_orders", "makespan", "changed_operations")
LABELS = ("retard total", "ordres en retard", "fin de production", "opérations modifiées")


def mode():
    try:
        with CONFIG.open("rb") as stream:
            value = tomllib.load(stream).get("mode")
    except (OSError, ValueError):
        LOG.warning("Configuration de validation indisponible. Validation humaine requise.")
        value = None
    return "automatique" if value == "automatique" else "proposition"


def stamp():
    return datetime.now(timezone.utc).isoformat()


def indicators(factory, plan, previous):
    deadlines = {o.id: o.deadline for o in factory.orders}
    kpis = calculate(factory, plan, previous)
    kpis["total_delay"] = sum(max(0, t.end - deadlines[t.order_id]) for t in plan.tasks)
    return kpis


def rank(row):
    return tuple(row.kpis[k] for k in FIELDS)


def explain(rows):
    if len(rows) == 1:
        return "Seule proposition réalisable après vérification des contraintes."
    for label, a, b in zip(LABELS, rank(rows[0]), rank(rows[1])):
        if a != b:
            return f"Avantage sur le critère « {label} » ({a} contre {b})."
    return f"Les quatre indicateurs sont identiques. Méthode retenue · {rows[0].plan['method']}."


def solve(flow, factory, current, previous, event, recovery):
    request = SolveRequest(mode="ASSISTED", seconds=5)
    advice = {}
    reason = None
    if recovery:
        reason = "Retour de machine, calcul de référence uniquement."
    else:
        try:
            advice = flow._observe_rl(factory, current, previous, event)
            json.dumps(advice, allow_nan=False)
        except Exception:
            advice = {}
            LOG.exception("Assistance indisponible pour %s", event.id)
            reason = "Erreur pendant la consultation du modèle."
    if not isinstance(advice, dict):
        advice = {}
    agent = advice.get("dqn")
    if not isinstance(agent, dict):
        agent = {}
    method = agent.get("method")
    if method not in ("EDD", "ATC", "CP-SAT") or agent.get("fallback"):
        method = None
        reason = reason or "Double DQN absent ou hors périmètre."
    cache = {}

    def checked(f, req, ref):
        if req.method not in cache:
            try:
                result = generate(f, req, ref)
                if result.status in ("OPTIMAL", "FEASIBLE"):
                    errors = validate_plan(f, result, ref)
                    if errors:
                        result = Plan(method=req.method, status="MODEL_INVALID", explanation=errors)
            except Exception:
                LOG.exception("Échec de %s pour %s", req.method, event.id)
                result = Plan(method=req.method, status="UNKNOWN", explanation=["Erreur de calcul"])
            cache[req.method] = result
        return cache[req.method]

    def valid(plan):
        return plan.status in ("OPTIMAL", "FEASIBLE")

    # Preserve the existing assisted winner and reuse its CP-SAT reference.
    comparison = None
    if method:
        try:
            assisted, _, comparison = compare(factory, request.model_copy(update={"method": method}), previous, checked)
        except Exception:
            LOG.exception("Comparaison assistée impossible pour %s", event.id)
            method = None
            reason = "Erreur pendant la comparaison assistée."
    cp = checked(factory, request, previous)
    from app.services.capabilities import record_solver_result
    record_solver_result(cp)
    candidates = []
    if method and method in cache and valid(cache[method]) and valid(assisted):
        candidates.append(("ASSISTED", assisted))
    elif method:
        reason = "La méthode choisie par le Double DQN n’a fourni aucun planning valide."
    if valid(cp):
        candidates.append(("REFERENCE", cp))
    else:
        reason = ((reason or "") + " CP-SAT sans solution valide. Tentative de secours avec EDD.").strip()
        edd = checked(factory, SolveRequest(method="EDD", seconds=5), previous)
        if valid(edd) and not any(p.method == "EDD" for _, p in candidates):
            candidates.append(("FALLBACK", edd))
    audit = dict(dqn_method=agent.get("method"), model_version=agent.get("version"),
                 fallback=reason, attempts={k: v.status for k, v in cache.items()})
    return candidates, audit, {**advice, "mode": "ASSISTED", "comparison": comparison,
                                "fallback": reason, "selected_method": comparison["winner"] if comparison else None}


def supersede(session, replacement, except_id=None):
    for old in session.scalars(select(VersionRow).where(VersionRow.state == "PROPOSED",
                                                        VersionRow.event_id.is_not(None))):
        if old.id != except_id:
            old.state = "SUPERSEDED"
            old.configuration = {**old.configuration, "superseded_by": replacement, "superseded_at": stamp()}


def trigger(flow, event_id, *, recovery=False):
    repo, session = flow.repo, flow.session
    repo.lock()
    event = repo.event(event_id)
    if "replanning" in event.analysis:
        return event.analysis["replanning"]
    factory, current = repo.load(), repo.current()
    if not current or event.status != "ANALYZED" or event.analysis["revision"] != factory.revision:
        return None
    existing = session.scalar(select(VersionRow).where(VersionRow.event_id == event.id,
                                                       VersionRow.state == "PROPOSED"))
    if existing:
        return None
    previous = Plan.model_validate(current.plan)
    supersede(session, event.id)
    candidates, audit, advice = solve(flow, factory, current, previous, event, recovery)
    validation = "proposition" if recovery else mode()
    before = indicators(factory, previous, previous)
    impacted = set(event.analysis["affected_operations"])
    for prior in session.scalars(select(EventRow).where(EventRow.status == "ANALYZED")):
        impacted.update(prior.analysis.get("affected_operations", []))
    rows = []
    snapshot = factory.model_dump(mode="json")
    for role, plan in candidates:
        config = dict(role=role, mode="ASSISTED" if role == "ASSISTED" else "MANUAL",
                      method=plan.method, seconds=5, validation=validation, before=before, **audit)
        if role == "ASSISTED":
            config["rl"] = advice
        row = VersionRow(event_id=event.id, parent_id=current.id, basis_revision=factory.revision,
                         state="PROPOSED", data_snapshot=snapshot, configuration=config,
                         plan=plan.model_dump(mode="json"), kpis=indicators(factory, plan, previous))
        rows.append(row)
        session.add(row)
    session.flush()
    rows.sort(key=lambda r: (rank(r), r.configuration["role"] != "REFERENCE"))
    why = explain(rows) if rows else "Aucune méthode n’a fourni de planning réalisable."
    for row in rows:
        row.configuration = {**row.configuration, "recommended": row is rows[0], "justification": why}
    report = dict(**audit, created_at=stamp(), mode=validation, parent_id=current.id,
                  before=before, affected=sorted(impacted), justification=why,
                  recommended_id=rows[0].id if rows else None,
                  recommended_method=rows[0].plan["method"] if rows else None,
                  proposals=[r.id for r in rows])
    event.analysis = {**event.analysis, "replanning": report}
    session.flush()
    if rows and validation == "automatique":
        flow.decide(rows[0].id, True, "Application automatique après panne", automatic=True)
    return report


def undo(flow, version_id):
    from app.services.workflow import ConflictError, version_dict
    repo = flow.repo
    repo.lock()
    row = repo.version(version_id)
    root = repo.root()
    cfg = row.configuration
    if (root.applied_id != row.id or row.state != "ACCEPTED" or not cfg.get("automatic_accept")
            or root.revision != row.basis_revision or "outcome" in cfg or cfg.get("undone_at")):
        raise ConflictError("Seule la dernière application automatique sans bilan peut être annulée.")
    root.applied_id = row.parent_id
    for event_id in cfg["resolved_events"]:
        repo.event(event_id).status = "ANALYZED"
    row.state = "PROPOSED"
    row.configuration = {**cfg, "undone_at": stamp(), "automatic_accept": False}
    flow.session.add(ValidationRow(version_id=row.id, decision="UNDO", comment="Annulation humaine"))
    flow.session.flush()
    return version_dict(row)


def offer_return(flow, event_id, minute):
    event = flow.repo.event(event_id)
    if "return_offer" not in event.analysis and "replanning" in event.analysis:
        event.analysis = {**event.analysis, "return_offer": dict(time=minute, detected_at=stamp())}


def release_returned_blocks(flow, factory, machine, minute):
    """A fresh incident must not be masked by a previous estimated stop."""
    offers = flow.session.scalars(select(EventRow).where(
        EventRow.archived_at.is_(None),
        EventRow.payload["resource_id"].as_string() == machine,
        EventRow.analysis["return_offer"]["time"].as_integer() <= minute,
        EventRow.analysis["return_offer"]["event_id"].as_string().is_(None)))
    released = []
    for event in offers:
        start = event.payload["time"]
        end = start + event.payload["duration"]
        stop = next((b for b in reversed(factory.blocks) if b.resource_type == "machine"
                     and b.resource_id == machine and (b.start, b.end) == (start, end)), None)
        if stop is None:
            continue
        returned = event.analysis["return_offer"]["time"]
        if returned <= start:
            factory.blocks.remove(stop)
        else:
            stop.end = min(returned, end)
        released.append(event)
    return released


def request_return(flow, event_id):
    """Only shorten this sensor's stop after the operator requests a calculation."""
    from app.services.workflow import ConflictError
    repo = flow.repo
    repo.lock()
    old = repo.event(event_id)
    offer = old.analysis.get("return_offer")
    if not offer:
        raise ConflictError("Aucun retour confirmé pour cette panne.")
    if offer.get("superseded"):
        raise ConflictError("Une nouvelle panne a remplacé cette offre de reprise.")
    if offer.get("event_id"):
        return repo.event(offer["event_id"]).analysis["replanning"]
    factory = repo.load()
    if not repo.current():
        raise ConflictError("Un planning appliqué est nécessaire.")
    machine = old.payload["resource_id"]
    start = old.payload["time"]
    end = start + old.payload["duration"]
    now = max(factory.now, offer["time"])
    block = next((b for b in reversed(factory.blocks) if b.resource_type == "machine"
                  and b.resource_id == machine and (b.start, b.end) == (start, end)), None)
    if not block or any(b is not block and b.resource_type == "machine" and b.resource_id == machine
                        and b.start <= now < b.end for b in factory.blocks):
        raise ConflictError("Une autre indisponibilité concerne cette machine ou le retour est obsolète.")
    returned = offer["time"]
    if returned <= start:
        factory.blocks.remove(block)
    else:
        block.end = min(end, returned)
    factory.revision += 1
    factory.now = now
    for kind, resources in (("machine", factory.machines), ("mold", factory.molds)):
        for resource in resources:
            windows = [b for b in factory.blocks if b.resource_type == kind and b.resource_id == resource.id]
            if windows or (kind == "machine" and resource.id == machine):
                unavailable = "DOWN" if kind == "machine" else "UNAVAILABLE"
                resource.state = unavailable if any(b.start <= now < b.end for b in windows) else "AVAILABLE"
    repo.save(factory)
    event = EventRow(type="MACHINE_RETURN", status="ANALYZED",
                     payload=dict(type="MACHINE_RETURN", resource_id=machine, time=now, duration=0),
                     analysis=dict(revision=factory.revision, origin="SENSOR_RETURN", source_event=old.id,
                                   affected_operations=old.analysis["affected_operations"],
                                   replanning_required=True, reason="Retour confirmé de la machine"))
    flow.session.add(event)
    flow.session.flush()
    old.analysis = {**old.analysis, "return_offer": {**offer, "event_id": event.id}}
    return trigger(flow, event.id, recovery=True)


def schedule_key(plan):
    return tuple(sorted((t.operation_id, t.machine_id, t.start) for t in plan.tasks))


def retry(flow, version_id, comment):
    """Reject and search on the same locked revision. Never apply an alternative."""
    from app.optimizer.cp_sat_model import solve_cp_sat
    from app.services.workflow import ConflictError, version_dict
    repo = flow.repo
    repo.lock()
    row = repo.version(version_id)
    current = repo.current()
    factory = repo.load()
    if (not row.event_id or not current or row.parent_id != current.id or
            row.basis_revision != factory.revision or row.state != "PROPOSED"):
        raise ConflictError("Cette proposition n’est plus ouverte sur le planning actuel.")
    event = repo.event(row.event_id)
    if event.status != "ANALYZED":
        raise ConflictError("Cet événement a déjà été traité.")
    previous = Plan.model_validate(current.plan)
    if row.configuration.get("automatic"):
        # The asynchronous portfolio already excludes all rejected fingerprints.
        flow.decide(row.id, False, comment)
        return {"proposal": None, "message": "Nouveau calcul en attente."}
    rejected = schedule_key(Plan.model_validate(row.plan))
    versions = list(flow.session.scalars(select(VersionRow).where(
        VersionRow.event_id == event.id, VersionRow.parent_id == current.id,
        VersionRow.basis_revision == factory.revision, VersionRow.state != "FAILED")))
    excluded = {schedule_key(Plan.model_validate(v.plan)) for v in versions}
    number = len(excluded) + 1
    if {t.operation_id for t in previous.tasks} == {op.id for op in factory.operations}:
        excluded.add(schedule_key(previous))
    flow.decide(row.id, False, comment)
    for other in versions:
        if other.state == "PROPOSED" and schedule_key(Plan.model_validate(other.plan)) == rejected:
            other.state = "SUPERSEDED"
            other.configuration = {**other.configuration, "superseded_by": row.id, "superseded_at": stamp()}
    plan = None
    for method in ("CP-SAT", "ATC", "EDD"):
        request = SolveRequest(method=method, seconds=5, mode="MANUAL")
        try:
            candidate = (solve_cp_sat(factory, request, previous, excluded=sorted(excluded))
                         if method == "CP-SAT" else generate(factory, request, previous))
            if (candidate.status in ("FEASIBLE", "OPTIMAL") and schedule_key(candidate) not in excluded
                    and not validate_plan(factory, candidate, previous)):
                plan = candidate
                break
        except Exception:
            LOG.exception("Échec du recalcul %s pour %s", method, event.id)
    if not plan:
        message = "Aucune autre solution réalisable trouvée dans le délai avec ces contraintes."
        event.analysis = {**event.analysis, "retry_error": message}
        return {"proposal": None, "message": message}
    new = VersionRow(event_id=event.id, parent_id=current.id, basis_revision=factory.revision,
                     state="PROPOSED", data_snapshot=factory.model_dump(mode="json"),
                     configuration=dict(method=plan.method, role="ALTERNATIVE", retry=number,
                                        rejected_id=row.id, seconds=5, validation="proposition"),
                     plan=plan.model_dump(mode="json"), kpis=indicators(factory, plan, previous))
    flow.session.add(new)
    flow.session.flush()
    active = [new] + [v for v in versions if v.state == "PROPOSED"]
    for v in active:
        if "total_delay" not in v.kpis:
            v.kpis = indicators(factory, Plan.model_validate(v.plan), previous)
    active.sort(key=rank)
    reason = explain(active)
    for v in active:
        v.configuration = {**v.configuration, "recommended": v == active[0], "justification": reason}
    report = event.analysis.get("replanning")
    analysis = {**event.analysis, "retry_error": None}
    if report:
        analysis["replanning"] = {**report, "proposals": [*report["proposals"], new.id],
            "recommended_id": active[0].id, "recommended_method": active[0].plan["method"], "justification": reason}
    event.analysis = analysis
    return {"proposal": version_dict(new), "message": f"Proposition {number} recalculée et vérifiée."}
