"""Construction de l'etat fige et des fenetres de disponibilite."""
from app.schemas.domain import Factory, Plan, Task, Window, Operation, production_duration


def merge(windows: list[tuple[int, int]]) -> list[tuple[int, int]]:
    result: list[tuple[int, int]] = []
    for start, end in sorted(windows):
        if start >= end:
            continue
        if result and start <= result[-1][1]:
            result[-1] = (result[-1][0], max(end, result[-1][1]))
        else:
            result.append((start, end))
    return result


def blocked(factory: Factory, kind: str, key: str) -> list[tuple[int, int]]:
    windows = [(b.start, b.end) for b in factory.blocks
               if b.resource_type == kind and b.resource_id == key]
    if kind == "machine":
        machine = next(m for m in factory.machines if m.id == key)
        cursor = 0
        for w in sorted(machine.calendar, key=lambda w: w.start):
            windows.append((cursor, w.start))
            cursor = w.end
        windows.append((cursor, factory.horizon))
        if machine.state == "DOWN" and not any(b.resource_type == kind and b.resource_id == key
                                                for b in factory.blocks):
            windows.append((factory.now, factory.horizon))
    else:
        mold = next(m for m in factory.molds if m.id == key)
        if mold.state == "UNAVAILABLE" and not windows:
            windows.append((factory.now, factory.horizon))
    return merge(windows)


def eligible(factory: Factory, op: Operation, excluded=()) -> list[str]:
    order = next(o for o in factory.orders if o.id == op.order_id)
    product = next(p for p in factory.products if p.id == order.product_id)
    mold = next(m for m in factory.molds if m.id == product.mold_id)
    return sorted(m.id for m in factory.machines if m.id not in excluded and m.id in product.machines
                  and m.id in mold.machines and order.quantity <= m.capacity)


def frozen_tasks(factory: Factory, previous: Plan | None) -> list[Task]:
    """Terminees inchangees ; en cours : meme debut/ressources, pause puis reprise.

    La machine et le moule restent reserves pendant toute l'interruption.
    Le travail deja effectue n'est pas recommence. Setup inclus dans le travail.
    """
    frozen: list[Task] = []
    for task in previous.tasks if previous else []:
        if task.end <= factory.now:
            frozen.append(task.model_copy(deep=True))
        elif task.start < factory.now:
            elapsed = [(w.start, min(w.end, factory.now)) for w in task.pauses if w.start < factory.now]
            stops = merge(elapsed + blocked(factory, "machine", task.machine_id)
                          + blocked(factory, "mold", task.mold_id))
            cursor = task.start
            remaining = task.duration
            pauses: list[Window] = []
            for a, b in stops:
                if b <= cursor:
                    continue
                a = max(a, cursor)
                work = a - cursor
                if work >= remaining:
                    break
                remaining -= work
                pauses.append(Window(start=a, end=b))
                cursor = b
            frozen.append(task.model_copy(update={"end": cursor + remaining, "pauses": pauses}, deep=True))
    return frozen


def make_task(factory: Factory, op: Operation, machine: str, start: int) -> Task:
    order = next(o for o in factory.orders if o.id == op.order_id)
    product = next(p for p in factory.products if p.id == order.product_id)
    duration = production_duration(factory, op, machine)
    return Task(operation_id=op.id, order_id=op.order_id, machine_id=machine,
                mold_id=product.mold_id, start=start, end=start+duration,
                duration=duration, setup=product.setup)
