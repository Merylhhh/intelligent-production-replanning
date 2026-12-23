"""Facade unique : calcul, validation independante, explication des changements."""
from app.schemas.domain import Factory, Plan, SolveRequest
from app.optimizer.heuristics import solve_heuristic
from app.validation.plans import validate_plan
from app.kpis.metrics import compare_tasks


def generate(factory: Factory, request: SolveRequest, previous: Plan | None = None) -> Plan:
    if request.method == "CP-SAT":
        from app.optimizer.cp_sat_model import solve_cp_sat
        result = solve_cp_sat(factory,request,previous)
    else:
        result = solve_heuristic(factory,request,previous)
    if result.status in ("OPTIMAL","FEASIBLE"):
        errors = validate_plan(factory,result,previous)
        if any(t.start >= factory.now and t.machine_id in request.excluded_machines for t in result.tasks):
            errors.append("Nouvelle affectation sur une machine indisponible.")
        if errors:
            return Plan(status="MODEL_INVALID",method=request.method,
                        computation_seconds=result.computation_seconds, explanation=errors)
        if previous:
            changes = compare_tasks(previous,result)
            result.explanation.append(f"{len(changes)} operations modifiees ; passe preserve, contraintes revalidees.")
    return result
