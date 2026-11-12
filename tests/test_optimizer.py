import pytest
pytest.importorskip('ortools',reason='OR-Tools absent : test CP-SAT impossible')
from app.services.data_service import synthetic_factory
from app.schemas.domain import SolveRequest, EventInput, Factory
from app.services.scheduling_service import generate
from app.services.event_service import apply_event
from app.validation.plans import validate_plan


def test_cp_sat_real_solution():
    factory = synthetic_factory()
    result = generate(factory,SolveRequest(seconds=2))
    assert result.status in ('OPTIMAL','FEASIBLE'),result.explanation
    assert result.bound <= result.objective
    assert not validate_plan(factory,result)


def test_cp_sat_proves_infeasibility():
    data = synthetic_factory().model_dump()
    for machine in data['machines']:
        machine['calendar'] = [{'start':0,'end':1}]
    result = generate(Factory.model_validate(data),SolveRequest(seconds=2))
    assert result.status == 'INFEASIBLE'
    assert not result.tasks


@pytest.mark.parametrize('kind,resource',[('MACHINE_DOWN','M2'),('MOLD_UNAVAILABLE','MO1')])
def test_cp_sat_replanning(kind,resource):
    factory = synthetic_factory()
    first = generate(factory,SolveRequest(method='EDD'))
    updated,_ = apply_event(factory,EventInput(type=kind,resource_id=resource,time=50,duration=120),first)
    second = generate(updated,SolveRequest(seconds=2),first)
    assert second.status in ('OPTIMAL','FEASIBLE'),second.explanation
    assert not validate_plan(updated,second,first)
