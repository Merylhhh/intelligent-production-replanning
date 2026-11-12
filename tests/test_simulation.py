import pytest
pytest.importorskip('simpy',reason='SimPy absent : simulation non executable')
pytest.importorskip('numpy')
from app.services.data_service import synthetic_factory
from app.services.scheduling_service import generate
from app.services.event_service import apply_event
from app.schemas.domain import SolveRequest, EventInput
from app.simulation.factory import simulate_plan


def test_simpy_completes_schedule():
    factory = synthetic_factory()
    result = generate(factory,SolveRequest(method='EDD'))
    trace = simulate_plan(factory,result)
    assert trace['unfinished'] == 0
    assert trace['mean_delay'] == 0
    assert sum(x['type']=='END' for x in trace['trace']) == 12


def test_simpy_stop_and_resume():
    factory = synthetic_factory()
    plan = generate(factory,SolveRequest(method='EDD'))
    task = next(t for t in plan.tasks if t.start == 0)
    updated,_ = apply_event(factory,EventInput(type='MACHINE_DOWN',resource_id=task.machine_id,time=1,duration=30),plan)
    result = simulate_plan(updated,plan)
    kinds = {x['type'] for x in result['trace']}
    assert {'RESOURCE_DOWN','RESOURCE_UP','STOP','RESUME'} <= kinds
    assert result['unfinished'] == 0
