"""Application pure des evenements au jumeau, sans effets de bord."""
from app.schemas.domain import Factory, EventInput, EventType, Block, Operation, Plan


def apply_event(factory: Factory, event: EventInput, previous: Plan | None) -> tuple[Factory, list[str]]:
    if event.time < factory.now or event.time > factory.horizon:
        raise ValueError("Evenement antidate ou hors horizon")
    data = factory.model_dump()
    data["now"] = event.time
    data["revision"] += 1
    affected: list[str] = []
    if event.type == EventType.URGENT_ORDER:
        order = event.order
        if order is None:
            raise ValueError("Commande urgente absente")
        data["orders"].append(order.model_dump())
        data["operations"].append(Operation(id=f"OP-{order.id}", order_id=order.id).model_dump())
        affected.append(f"OP-{order.id}")
    else:
        kind = "mold" if event.type == EventType.MOLD_UNAVAILABLE else "machine"
        group = factory.molds if kind == "mold" else factory.machines
        if event.resource_id not in {r.id for r in group}:
            raise ValueError("Ressource inconnue")
        block = Block(resource_type=kind, resource_id=event.resource_id,
                      start=event.time, end=event.time+event.duration)
        data["blocks"].append(block.model_dump())
        for task in previous.tasks if previous else []:
            key = task.mold_id if kind == "mold" else task.machine_id
            if key == event.resource_id and task.start < block.end and task.end > block.start:
                affected.append(task.operation_id)
    for machine in data["machines"]:
        machine["state"] = "DOWN" if any(b["resource_type"] == "machine" and b["resource_id"] == machine["id"]
            and b["start"] <= event.time < b["end"] for b in data["blocks"]) else "AVAILABLE"
    for mold in data["molds"]:
        mold["state"] = "UNAVAILABLE" if any(b["resource_type"] == "mold" and b["resource_id"] == mold["id"]
            and b["start"] <= event.time < b["end"] for b in data["blocks"]) else "AVAILABLE"
    return Factory.model_validate(data), affected
