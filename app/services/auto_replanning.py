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
