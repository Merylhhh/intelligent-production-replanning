"""Automatic portfolio. All actions share the same factory, reference and scoring."""
from hashlib import sha256
import json
import random
from time import perf_counter

from app.kpis.metrics import calculate, future_reward
from app.optimizer.heuristics import solve_heuristic
from app.schemas.domain import SolveRequest
from app.services.scheduling_service import generate
from app.validation.plans import validate_plan


def fingerprint(plan):
    # Ignore method, task order, solver timing, status and diagnostic metadata.
    rows = sorted((t.operation_id, t.machine_id, t.mold_id, t.start, t.end) for t in plan.tasks)
    return sha256(json.dumps(rows).encode()).hexdigest()


def evaluate(factory, previous, plan):
    k = calculate(factory, plan, previous)
    ends = {}
    for task in plan.tasks:
        ends[task.order_id] = max(ends.get(task.order_id, 0), task.end)
    margins = {o.id:o.deadline-ends[o.id] for o in factory.orders}
    k['total_tardiness'] = sum(max(0, -v) for v in margins.values())
    k['late_ids'] = sorted(i for i,v in margins.items() if v < 0)
    # Exposure to an extra 5 minutes at order completion (sensitivity proxy).
    k['risk'] = sum(max(0, 5-max(0,v)) for v in margins.values())
    use = [k['utilization'][m.id] for m in factory.machines if m.state != 'DOWN']
    k['available_utilization'] = sum(use)/len(use) if use else 0.
    return k


def score(k):
    return (future_reward(k) - .25*k['total_tardiness'] - .2*k['risk']
            + 10*k['on_time_delivery'] + 2*k['available_utilization'])


def genetic(factory, previous, excluded, attempt, budget=2.0):
    """Permutation GA with order crossover and swap mutation, decoded via first_slot."""
    start = perf_counter()
    rng = random.Random(factory.revision*1009 + attempt)
    ids = sorted(op.id for op in factory.operations)
    parents = [tuple(rng.sample(ids, len(ids))) for _ in range(10)]
    seen, best = {}, None
    request = SolveRequest(method='EDD')
    for generation in range(6):
        for genes in parents:
            if genes in seen:
                continue
            if perf_counter()-start > budget:
                break
            rank = dict(zip(genes, range(len(genes))))
            plan = solve_heuristic(factory, request, previous, priority=rank)
            seen[genes] = float('-inf')
            if plan.status != 'FEASIBLE' or validate_plan(factory, plan, previous):
                continue
            value = score(evaluate(factory, previous, plan))
            seen[genes] = value
            if fingerprint(plan) not in excluded and (best is None or value > best[0]):
                best = value, plan
        if len(ids) < 2 or not seen or perf_counter()-start > budget:
            break
        elite = sorted(seen, key=seen.get, reverse=True)[:4]
        parents = []
        for _ in range(10):
            a, b = rng.choices(elite, k=2)
            first = a[:rng.randrange(1, len(ids))]
            child = list(first) + [gene for gene in b if gene not in first]
            i, j = rng.sample(range(len(ids)), 2)
            child[i], child[j] = child[j], child[i]
            parents.append(tuple(child))
    if best:
        return best[1].model_copy(update=dict(method='GA', computation_seconds=perf_counter()-start,
            explanation=[f'Algorithme génétique, {len(seen)} permutations évaluées.']))


def compete(factory, previous, advice, excluded, attempt):
    agent = advice.get('dqn') or {}
    first = agent.get('method') or 'CP-SAT'
    results, candidates = [], []
    for method in dict.fromkeys([first, 'CP-SAT', 'EDD', 'ATC', 'GA']):
        start = perf_counter()
        row = dict(method=method, status='UNKNOWN', kpis=None, score=None)
        results.append(row)
        try:
            if method == 'GA':
                plan = genetic(factory, previous, excluded, attempt)
            else:
                plan = generate(factory, SolveRequest(method=method, seconds=2), previous)
            if plan is None:
                row['status'] = 'NO_ALTERNATIVE'
                continue
            row['status'] = plan.status
            if plan.status not in ('FEASIBLE', 'OPTIMAL'):
                continue
            if validate_plan(factory, plan, previous):
                row['status'] = 'MODEL_INVALID'
                continue
            signature = fingerprint(plan)
            metrics = evaluate(factory, previous, plan)
            row.update(kpis=metrics, score=score(metrics), fingerprint=signature)
            if signature in excluded:
                row['status'] = 'REJECTED_BEFORE'
                continue
            candidates.append((row, plan))
        except Exception as exc:
            import logging
            logging.getLogger(__name__).exception("Échec du calcul %s", method)
            row.update(status='ERROR', error=type(exc).__name__)
        finally:
            row['seconds'] = round(perf_counter()-start, 4)
    winner, plan = max(candidates, default=(None, None),
                       key=lambda pair:(pair[0]['score'], pair[0]['method']==first))
    comparison = dict(attempts=results, winner=plan.method if plan else None,
                      total_solver_seconds=sum(x['seconds'] for x in results))
    return plan, winner, comparison
