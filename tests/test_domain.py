import pytest
from app.services.data_service import synthetic_factory, import_orders_csv
from app.schemas.domain import Factory, EventInput, Order, SolveRequest, Window
from app.services.scheduling_service import generate
from app.services.event_service import apply_event
from app.validation.plans import validate_plan
from app.kpis.metrics import calculate
from app.monitoring.rules import detect


def test_reproducible_dataset():
    a,b = synthetic_factory(),synthetic_factory()
    assert a == b
    assert [len(a.machines),len(a.molds),len(a.products),len(a.orders)] == [4,6,6,12]
    assert a != synthetic_factory(8)


def test_csv_atomic():
    factory = synthetic_factory()
    csv = 'id,product_id,quantity,received,deadline,priority\nNEW,P1,10,0,100,10\n'
    updated = import_orders_csv(factory,csv)
    assert len(updated.orders) == 13
    assert len(factory.orders) == 12
    with pytest.raises(ValueError):
        import_orders_csv(updated,csv)
    with pytest.raises(ValueError):
        import_orders_csv(factory,csv.replace('P1','UNKNOWN'))


@pytest.mark.parametrize('method',['EDD','ATC'])
def test_heuristic_valid(method):
    factory = synthetic_factory()
    result = generate(factory,SolveRequest(method=method))
    assert result.status == 'FEASIBLE', result.explanation
    assert not validate_plan(factory,result)
    assert len(result.tasks) == 12


@pytest.mark.parametrize('kind,resource', [('MACHINE_DOWN','M2'),('MACHINE_DELAY','M1'),('MOLD_UNAVAILABLE','MO1')])
def test_event_replan(kind,resource):
    factory = synthetic_factory()
    initial = generate(factory,SolveRequest(method='EDD'))
    updated,affected = apply_event(factory,EventInput(type=kind,resource_id=resource,time=50,duration=120),initial)
    result = generate(updated,SolveRequest(method='EDD'),initial)
    assert result.status == 'FEASIBLE', result.explanation
    assert not validate_plan(updated,result,initial)
    for task in initial.tasks:
        new = next(t for t in result.tasks if t.operation_id == task.operation_id)
        if task.end <= updated.now:
            assert task == new
        elif task.start < updated.now:
            assert (new.start,new.machine_id,new.mold_id) == (task.start,task.machine_id,task.mold_id)
    assert detect(updated,initial)


def test_urgent_order():
    factory = synthetic_factory()
    initial = generate(factory,SolveRequest(method='ATC'))
    event = EventInput(type='URGENT_ORDER',time=50,order=Order(id='URG',product_id='P2',quantity=20,received=50,deadline=140,priority=10))
    updated,affected = apply_event(factory,event,initial)
    result = generate(updated,SolveRequest(method='ATC'),initial)
    assert affected == ['OP-URG']
    assert len(result.tasks) == 13
    assert not validate_plan(updated,result,initial)


def test_invalid_plan_detected():
    factory = synthetic_factory()
    plan = generate(factory,SolveRequest(method='EDD'))
    plan.tasks[1].machine_id = plan.tasks[0].machine_id
    plan.tasks[1].start = plan.tasks[0].start
    assert validate_plan(factory,plan)


def test_kpis_exact():
    factory = synthetic_factory()
    plan = generate(factory,SolveRequest(method='EDD'))
    metrics = calculate(factory,plan,plan)
    orders = {o.id:o for o in factory.orders}
    assert metrics['weighted_tardiness'] == sum(orders[t.order_id].priority*max(0,t.end-orders[t.order_id].deadline) for t in plan.tasks)
    assert metrics['stability'] == 1
    assert metrics['changed_operations'] == 0
    assert all(0 <= x <= 1 for x in metrics['utilization'].values())


def test_bad_references_and_precedence_cycle():
    data = synthetic_factory().model_dump()
    data['operations'][0]['predecessors'] = [data['operations'][0]['id']]
    with pytest.raises(ValueError):
        Factory.model_validate(data)


def test_event_cannot_go_back_in_time():
    factory = synthetic_factory().model_copy(update={'now':100})
    with pytest.raises(ValueError):
        apply_event(factory,EventInput(type='MACHINE_DOWN',resource_id='M2',time=10,duration=120),None)
