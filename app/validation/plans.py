"""Validation independante du solveur, obligatoire avant toute application."""
from app.schemas.domain import Factory, Plan, production_duration


def validate_plan(factory: Factory, plan: Plan, previous: Plan | None = None) -> list[str]:
    errors: list[str] = []
    operations = {o.id: o for o in factory.operations}
    orders = {o.id: o for o in factory.orders}
    machines = {m.id: m for m in factory.machines}
    molds = {m.id: m for m in factory.molds}
    products = {p.id: p for p in factory.products}
    tasks = {t.operation_id: t for t in plan.tasks}
    if plan.status not in ("OPTIMAL", "FEASIBLE"):
        errors.append("Statut non exploitable")
    if set(tasks) != set(operations) or len(tasks) != len(plan.tasks):
        errors.append("Operations manquantes, inconnues ou dupliquees")
    old = {t.operation_id: t for t in previous.tasks} if previous else {}
    for task in plan.tasks:
        op = operations.get(task.operation_id)
        if op is None or task.machine_id not in machines or task.mold_id not in molds:
            errors.append(f"Reference inconnue : {task.operation_id}")
            continue
        order = orders[op.order_id]
        product = products[order.product_id]
        machine, mold = machines[task.machine_id], molds[task.mold_id]
        if (task.order_id != op.order_id or task.mold_id != product.mold_id
            or machine.id not in product.machines or machine.id not in mold.machines
            or product.id not in mold.products or order.quantity > machine.capacity):
            errors.append(f"Compatibilite invalide : {op.id}")
        if task.start < order.received or task.end <= task.start or task.end > factory.horizon:
            errors.append(f"Horaires invalides : {op.id}")
        expected = production_duration(factory, op, machine.id)
        pauses = sorted(task.pauses, key=lambda w: w.start)
        if (task.duration != expected or task.setup != product.setup
            or task.end-task.start-sum(w.end-w.start for w in pauses) != expected
            or any(w.start < task.start or w.end > task.end for w in pauses)
            or any(a.end > b.start for a,b in zip(pauses, pauses[1:]))):
            errors.append(f"Duree ou pauses invalides : {op.id}")
        prior = old.get(op.id)
        if prior and prior.end <= factory.now:
            if task != prior:
                errors.append(f"Operation terminee modifiee : {op.id}")
        elif prior and prior.start < factory.now:
            if (task.start,task.machine_id,task.mold_id,task.duration) != (prior.start,prior.machine_id,prior.mold_id,prior.duration):
                errors.append(f"Operation en cours deplacee : {op.id}")
            # Only the unelapsed portion of an estimated stop can be reclaimed.
            for pause in prior.pauses:
                elapsed_end = min(pause.end, factory.now)
                if pause.start < elapsed_end and not any(
                        w.start <= pause.start and w.end >= elapsed_end for w in pauses):
                    errors.append(f"Pause passée modifiée : {op.id}")
            if task.end < prior.end:
                # Only a released future pause can bring completion forward.
                from app.optimizer.resources import frozen_tasks
                revised = next(t for t in frozen_tasks(factory, previous) if t.operation_id == op.id)
                def past(task):
                    return [(p.start, min(factory.now, p.end)) for p in task.pauses if p.start < factory.now]
                if not prior.pauses or task != revised or past(task) != past(prior):
                    errors.append(f"Operation en cours raccourcie : {op.id}")
        else:
            if task.start < factory.now or pauses:
                errors.append(f"Operation future antidatee ou interrompue : {op.id}")
        for pred in op.predecessors:
            if pred in tasks and tasks[pred].end > task.start:
                errors.append(f"Precedence invalide : {op.id}")
        # Verifier les segments effectivement travailles, sans reutiliser le moteur.
        cursor = task.start
        segments = []
        for pause in pauses:
            if cursor < pause.start:
                segments.append((cursor,pause.start))
            cursor = pause.end
        if cursor < task.end:
            segments.append((cursor,task.end))
        blocks = [b for b in factory.blocks if
                  (b.resource_type == "machine" and b.resource_id == machine.id)
                  or (b.resource_type == "mold" and b.resource_id == mold.id)]
        for a,b in segments:
            covered = a
            for window in sorted(machine.calendar,key=lambda w:w.start):
                if window.start <= covered < window.end:
                    covered = window.end
            if covered < b:
                errors.append(f"Travail hors calendrier : {op.id}")
            if any(a < block.end and block.start < b for block in blocks):
                errors.append(f"Travail pendant indisponibilite : {op.id}")
        if machine.state == "DOWN" and not any(b.resource_type == "machine" and b.resource_id == machine.id for b in factory.blocks):
            if task.end > factory.now:
                errors.append(f"Machine arretee sans date de reprise : {op.id}")
        if mold.state == "UNAVAILABLE" and not any(b.resource_type == "mold" and b.resource_id == mold.id for b in factory.blocks):
            if task.end > factory.now:
                errors.append(f"Moule indisponible sans date de reprise : {op.id}")
    for mid in machines:
        spans = sorted((t.start,t.end) for t in plan.tasks if t.machine_id == mid)
        if any(a[1] > b[0] for a,b in zip(spans,spans[1:])):
            errors.append(f"Chevauchement machine {mid}")
    for mid, mold in molds.items():
        spans = [t for t in plan.tasks if t.mold_id == mid]
        for point in {t.start for t in spans}:
            if sum(t.start <= point < t.end for t in spans) > mold.quantity:
                errors.append(f"Capacite moule depassee {mid}")
                break
    return errors
