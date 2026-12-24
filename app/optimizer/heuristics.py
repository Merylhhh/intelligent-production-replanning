"""Heuristiques EDD et ATC avec insertion dans les vrais calendriers."""
from math import exp
from time import perf_counter
from app.schemas.domain import Factory, Plan, SolveRequest, Task, production_duration
from app.optimizer.resources import blocked, eligible, frozen_tasks, make_task


def first_slot(factory: Factory, task: Task, assigned: list[Task], earliest: int) -> int | None:
    stops = blocked(factory, "machine", task.machine_id) + blocked(factory, "mold", task.mold_id)
    stops += [(t.start, t.end) for t in assigned if t.machine_id == task.machine_id]
    capacity = next(m.quantity for m in factory.molds if m.id == task.mold_id)
    # Les frontieres des reservations suffisent pour chercher un placement au plus tot.
    candidates = sorted({earliest} | {end for _, end in stops if end >= earliest}
                        | {t.end for t in assigned if t.mold_id == task.mold_id and t.end >= earliest})
    for start in candidates:
        end = start + task.duration
        if end > factory.horizon or any(start < b and a < end for a, b in stops):
            continue
        same_mold = [t for t in assigned if t.mold_id == task.mold_id and start < t.end and t.start < end]
        points = {start} | {t.start for t in same_mold if start <= t.start < end}
        if all(sum(t.start <= point < t.end for t in same_mold) < capacity for point in points):
            return start
    return None


def solve_heuristic(factory: Factory, request: SolveRequest, previous: Plan | None = None, *,
                    priority: dict[str, int] | None = None) -> Plan:
    started = perf_counter()
    tasks = frozen_tasks(factory, previous)
    done = {t.operation_id for t in tasks}
    remaining = [op for op in factory.operations if op.id not in done]
    orders = {o.id: o for o in factory.orders}
    while remaining:
        ready = [op for op in remaining if set(op.predecessors) <= done]
        candidates = []
        for op in ready:
            release = max(factory.now, orders[op.order_id].received,
                          max((t.end for t in tasks if t.operation_id in op.predecessors), default=0))
            for machine in eligible(factory, op, request.excluded_machines):
                task = make_task(factory, op, machine, 0)
                start = first_slot(factory, task, tasks, release)
                if start is not None:
                    candidates.append((op, machine, start, task.duration))
        if not candidates:
            return Plan(status="UNKNOWN", method=request.method, computation_seconds=perf_counter()-started,
                        explanation=["Heuristique bloquee ; cela ne prouve pas l'irrealisabilite."])
        # ATC dispatches at a common epoch. Scoring each pair at its own future
        # start would incorrectly reward a machine for being unavailable longer.
        if request.method == "ATC":
            epoch = min(x[2] for x in candidates)
            candidates = [x for x in candidates if x[2] == epoch]
        avg = sum(x[3] for x in candidates) / len(candidates)
        def rank(item):
            op, machine, start, duration = item
            order = orders[op.order_id]
            if priority is not None:
                return (priority[op.id], start + duration, machine)
            if request.method == "EDD":
                return (order.deadline, start + duration, -order.priority, op.id, machine)
            score = order.priority / duration * exp(-max(order.deadline-duration-start, 0)/(2*avg))
            return (-score, start + duration, order.deadline, op.id, machine)
        op, machine, start, _ = min(candidates, key=rank)
        tasks.append(make_task(factory, op, machine, start))
        done.add(op.id)
        remaining.remove(op)
    return Plan(status="FEASIBLE", method=request.method, tasks=sorted(tasks, key=lambda t: (t.start,t.operation_id)),
                computation_seconds=perf_counter()-started,
                explanation=["Construction heuristique avec calendriers, moules, setup et precedences.",
                             "ATC : k=2 ; EDD : deadline croissante. Aucune preuve d'optimalite."])
