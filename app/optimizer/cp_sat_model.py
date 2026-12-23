"""Ordonnancement flexible CP-SAT avec ressources partagees et passe fige."""
from time import perf_counter
import json
import subprocess
import sys
from app.config import PROJECT_ROOT
from app.schemas.domain import Factory, Plan, SolveRequest, production_duration
from app.optimizer.resources import blocked, eligible, frozen_tasks, make_task


def solve_cp_sat(factory: Factory, request: SolveRequest, previous: Plan | None = None, *, excluded=()) -> Plan:
    """Isoler les DLL natives : un plantage ne doit pas arreter le backend FastAPI."""
    started = perf_counter()
    payload = dict(excluded=excluded, factory=factory.model_dump(mode='json'),request=request.model_dump(mode='json'),
                   previous=previous.model_dump(mode='json') if previous else None)
    try:
        child = subprocess.run([sys.executable,'-m','app.optimizer.worker'],
            input=json.dumps(payload),capture_output=True,text=True,encoding='utf-8',
            cwd=PROJECT_ROOT,timeout=request.seconds+20,check=False)
        if child.returncode:
            explanation = f'Processus CP-SAT interrompu (code {child.returncode}). Reference conservee.'
        else:
            result = Plan.model_validate_json(child.stdout)
            result.computation_seconds = perf_counter()-started
            return result
    except subprocess.TimeoutExpired:
        explanation = 'Delai CP-SAT et demarrage depasse ; processus arrete, reference conservee.'
    except (OSError,ValueError):
        explanation = 'Processus CP-SAT indisponible ou reponse invalide ; reference conservee.'
    return Plan(status='UNKNOWN',method='CP-SAT',computation_seconds=perf_counter()-started,
                explanation=[explanation])


def _solve_native(factory: Factory, request: SolveRequest, previous: Plan | None = None,
                  *, deterministic_limit: float | None = None, excluded=()) -> Plan:
    from ortools.sat.python import cp_model
    started = perf_counter()
    model = cp_model.CpModel()
    horizon = factory.horizon
    frozen = {t.operation_id: t for t in frozen_tasks(factory, previous)}
    if any(t.end > horizon for t in frozen.values()):
        return Plan(status="INFEASIBLE", method="CP-SAT", explanation=["Reprise hors horizon."])
    orders = {o.id: o for o in factory.orders}
    products = {p.id: p for p in factory.products}
    starts, ends, choices = {}, {}, {}
    machine_intervals = {m.id: [] for m in factory.machines}
    mold_intervals = {m.id: [] for m in factory.molds}
    fresh_machines = {m.id: [] for m in factory.machines}
    fresh_molds = {m.id: [] for m in factory.molds}
    terms = []
    old = {t.operation_id: t for t in previous.tasks} if previous else {}
    for op in factory.operations:
        order = orders[op.order_id]
        product = products[order.product_id]
        s = starts[op.id] = model.new_int_var(0, horizon, f"start_{op.id}")
        e = ends[op.id] = model.new_int_var(0, horizon, f"end_{op.id}")
        if op.id in frozen:
            task = frozen[op.id]
            model.add(s == task.start)
            model.add(e == task.end)
            interval = model.new_interval_var(s, task.end-task.start, e, f"fixed_{op.id}")
            machine_intervals[task.machine_id].append(interval)
            mold_intervals[task.mold_id].append(interval)
            continue
        model.add(s >= max(factory.now, order.received))
        presences = []
        for mid in eligible(factory, op, request.excluded_machines):
            presence = model.new_bool_var(f"use_{op.id}_{mid}")
            duration = production_duration(factory, op, mid)
            interval = model.new_optional_interval_var(s, duration, e, presence, f"op_{op.id}_{mid}")
            presences.append(presence)
            choices[op.id, mid] = presence
            machine_intervals[mid].append(interval)
            fresh_machines[mid].append(interval)
            mold_intervals[product.mold_id].append(interval)
            fresh_molds[product.mold_id].append(interval)
            if op.id in old and old[op.id].machine_id != mid:
                terms.append(request.weights.reassignment * presence)
        model.add_exactly_one(presences)
        if op.id in old:
            delta = model.new_int_var(0, horizon, f"movement_{op.id}")
            model.add_abs_equality(delta, s - old[op.id].start)
            terms.append(request.weights.movement * delta)
    for op in factory.operations:
        for pred in op.predecessors:
            model.add(starts[op.id] >= ends[pred])
        late = model.new_int_var(0, horizon, f"late_{op.id}")
        model.add_max_equality(late, [0, ends[op.id]-orders[op.order_id].deadline])
        terms.append(request.weights.tardiness * orders[op.order_id].priority * late)
    for machine in factory.machines:
        model.add_no_overlap(machine_intervals[machine.id])
        unavailable = [model.new_interval_var(a, b-a, b, f"block_{machine.id}_{a}")
                       for a, b in blocked(factory, "machine", machine.id)]
        # Les operations figees reservent toute leur plage mais peuvent etre en pause.
        model.add_no_overlap(fresh_machines[machine.id] + unavailable)
    for mold in factory.molds:
        intervals = mold_intervals[mold.id]
        model.add_cumulative(intervals, [1]*len(intervals), mold.quantity)
        unavailable = [model.new_interval_var(a, b-a, b, f"block_{mold.id}_{a}")
                       for a, b in blocked(factory, "mold", mold.id)]
        fresh = fresh_molds[mold.id]
        model.add_cumulative(fresh+unavailable, [1]*len(fresh)+[mold.quantity]*len(unavailable), mold.quantity)
    # A new proposal must change a real assignment or start time.
    for index, schedule in enumerate(excluded):
        differences = []
        for op_id, machine, minute in schedule:
            if op_id in frozen:
                continue
            chosen = choices.get((op_id, machine))
            if chosen is None:
                break  # This assignment is already impossible.
            shifted = model.new_bool_var(f"shift_{index}_{op_id}")
            model.add(starts[op_id] != minute).only_enforce_if(shifted)
            differences.extend([chosen.Not(), shifted])
        else:
            model.add_bool_or(differences)  # Empty when all operations are frozen.
    makespan = model.new_int_var(0, horizon, "makespan")
    model.add_max_equality(makespan, list(ends.values()) or [0])
    model.minimize(sum(terms) + request.weights.makespan * makespan)
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = request.seconds
    if deterministic_limit is not None:
        solver.parameters.max_deterministic_time = deterministic_limit
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = 42
    status = solver.solve(model)
    label = solver.status_name(status)
    result = Plan(status=label, method="CP-SAT", computation_seconds=perf_counter()-started,
                  explanation=["Setup forfaitaire par lot ; horizon fini ; passe fige.",
                               "Objectif : retard pondere + makespan + deplacement + reaffectation."])
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        result.explanation.append("Aucun planning exploitable ; la reference precedente est conservee.")
        return result
    tasks = list(frozen.values())
    for op in factory.operations:
        if op.id not in frozen:
            mid = next(mid for mid in eligible(factory, op, request.excluded_machines) if solver.value(choices[op.id, mid]))
            tasks.append(make_task(factory, op, mid, solver.value(starts[op.id])))
    result.tasks = sorted(tasks, key=lambda t: (t.start, t.operation_id))
    result.objective = solver.objective_value
    result.bound = solver.best_objective_bound
    return result
