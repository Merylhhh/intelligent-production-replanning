from app.rl.hybrid import compare, select_method
from app.schemas.domain import Plan, SolveRequest
from app.services.data_service import synthetic_factory
from app.services.scheduling_service import generate


def test_single_call_and_unavailable_reference():
    factory = synthetic_factory()
    calls = []
    def solve(f, req, previous):
        calls.append(req.method)
        if req.method == 'CP-SAT':
            return Plan(method='CP-SAT',status='UNKNOWN')
        return generate(f, req, previous)
    plan, _, audit = compare(factory, SolveRequest(method='EDD'), None, solve)
    assert plan.method == audit['winner'] == 'EDD'
    assert audit['attempts'][1]['score'] is None
    calls.clear()
    plan, _, audit = compare(factory, SolveRequest(method='CP-SAT'), None, solve)
    assert calls == ['CP-SAT'] and audit['winner'] is None and plan.status=='UNKNOWN'


def test_score_and_tie_order():
    k = dict(weighted_tardiness=15, makespan=300, stability=.8, on_time_delivery=.9)
    assert select_method({'ATC':k, 'CP-SAT':k}) == 'ATC'
    assert select_method({'ATC':k, 'CP-SAT':dict(k,weighted_tardiness=14)}) == 'CP-SAT'
