"""Advance only from the common observation watermark of all Wokwi streams."""
from sqlalchemy import select
from app.models.entities import DetectorStateRow
from app.schemas.domain import Plan


def refresh_resources(factory):
    for kind, resources, unavailable in (("machine", factory.machines, "DOWN"),
                                          ("mold", factory.molds, "UNAVAILABLE")):
        for resource in resources:
            blocks = [b for b in factory.blocks if b.resource_type == kind and b.resource_id == resource.id]
            if blocks:
                resource.state = unavailable if any(b.start <= factory.now < b.end for b in blocks) else "AVAILABLE"


def advance(repo, stamp, config):
    """Called after ingest, inside the same transaction and factory advisory lock."""
    stream = config["stream"]
    ids = set(config["machines"].values())
    rows = {r.machine_id: r for r in repo.session.scalars(
        select(DetectorStateRow).where(DetectorStateRow.source == "WOKWI"))}
    if not ids or not ids.issubset(rows):
        return
    anchor = rows[min(ids)]
    previous = anchor.state.get("clock", {})
    watermark = min(rows[m].last_timestamp.timestamp() for m in ids)
    latest = previous.get("watermark", watermark)
    if watermark <= latest and previous:
        return
    current = repo.current()
    root = repo.root()
    fresh = stream["stale_after_seconds"]
    elapsed = watermark - latest
    revision = root.revision
    parent = root.applied_id
    credit = previous.get("credit", 0)
    unconfirmed = any(rows[m].state.get("wokwi_faults", {}).get("running", {}).get("high_count")
                      and not rows[m].state["wokwi_faults"]["running"].get("active") for m in ids)
    if (not current or current.basis_revision != revision or unconfirmed
            or parent != previous.get("parent") or revision != previous.get("revision")
            or stamp.timestamp() - watermark > fresh or elapsed > fresh):
        credit = 0
    else:
        credit += elapsed
    seconds = max(1, stream.get("seconds_per_planning_minute", 60))
    if credit >= seconds:
        factory = repo.load()
        plan = Plan.model_validate(current.plan)
        finish = max((t.end for t in plan.tasks), default=factory.now)
        if factory.now < min(finish, factory.horizon):
            factory.now += 1
            refresh_resources(factory)
            repo.save(factory)
            from app.services.repair import extend_active
            extend_active(repo, rows)
        credit %= seconds
    anchor.state = {**anchor.state, "clock": dict(watermark=watermark, credit=credit,
                                                 revision=revision, parent=parent)}


def quantities(factory, plan):
    """Estimate completed units from productive minutes, excluding setup and pauses."""
    tasks = {t.order_id: t for t in plan.tasks} if plan else {}
    products = {p.id: p for p in factory.products}
    machines = {m.id: m for m in factory.machines}
    result = {}
    for order in factory.orders:
        task = tasks.get(order.id)
        units = 0
        if task and task.start < factory.now:
            elapsed = min(task.end, factory.now) - task.start
            elapsed -= sum(max(0, min(factory.now, p.end)-p.start) for p in task.pauses)
            work = max(0, elapsed-task.setup)
            rate = machines[task.machine_id].speed/products[order.product_id].minutes_per_unit
            units = order.quantity if task.end <= factory.now else min(order.quantity, int(work*rate))
        result[order.id] = dict(produced=units, remaining=order.quantity-units)
    return result
