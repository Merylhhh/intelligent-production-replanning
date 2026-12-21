"""Rank independently validated proposals on the same immutable factory revision."""
from app.kpis.metrics import calculate, future_reward


def select_method(kpis):
    # Stable ties keep the first candidate (the recommended method).
    return max(kpis, key=lambda m: (future_reward(kpis[m]), kpis[m]['on_time_delivery'],
                                    kpis[m]['stability']))


def compare(factory, request, previous, solve):
    attempts, plans, valid = [], {}, {}
    for method in dict.fromkeys((request.method, 'CP-SAT')):
        plan = solve(factory, request.model_copy(update={'method':method}), previous)
        plans[method] = plan
        metrics = None
        if plan.status in ('FEASIBLE', 'OPTIMAL'):
            metrics = valid[method] = calculate(factory, plan, previous)
        attempts.append(dict(method=method, status=plan.status, kpis=metrics,
                             score=future_reward(metrics) if metrics else None,
                             seconds=plan.computation_seconds))
    winner = select_method(valid) if valid else 'CP-SAT'
    comparison = dict(attempts=attempts, winner=winner if valid else None,
                      total_solver_seconds=sum(a['seconds'] for a in attempts))
    return plans[winner], plans['CP-SAT'], comparison
