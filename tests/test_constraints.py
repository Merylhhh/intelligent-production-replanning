"""Tests adversariaux et oracles numeriques independants du solveur."""
import pytest
from app.schemas.domain import Factory, Plan, Task, SolveRequest, EventInput
from app.services.data_service import synthetic_factory
from app.services.scheduling_service import generate
from app.services.event_service import apply_event
from app.validation.plans import validate_plan
from app.kpis.metrics import calculate, union_length, compare_tasks
from app.optimizer.resources import frozen_tasks
from app.monitoring.rules import detect, Thresholds


def tiny(quantity=1):
    return Factory.model_validate(dict(horizon=200,
        machines=[dict(id=m,name=m,calendar=[dict(start=0,end=200)]) for m in ('M1','M2')],
        molds=[dict(id='MO1',name='Moule',machines=['M1','M2'],products=['P1'],quantity=quantity)],
        products=[dict(id='P1',name='Piece',mold_id='MO1',machines=['M1','M2'],minutes_per_unit=1,setup=2)],
        orders=[dict(id=f'C{i}',product_id='P1',quantity=10,received=0,deadline=10,priority=i) for i in (1,2)],
        operations=[dict(id=f'OP{i}',order_id=f'C{i}') for i in (1,2)]))


def task(i,machine,start):
    return Task(operation_id=f'OP{i}',order_id=f'C{i}',machine_id=machine,mold_id='MO1',
                start=start,end=start+12,duration=12,setup=2)


def test_kpi_numeric_oracle():
    factory = tiny()
    plan = Plan(status='FEASIBLE',method='EDD',tasks=[task(1,'M1',0),task(2,'M1',12)])
    assert validate_plan(factory,plan) == []
    result = calculate(factory,plan)
    assert result['weighted_tardiness'] == 30
    assert result['late_orders'] == 2
    assert result['makespan'] == 24
    assert result['utilization'] == {'M1':1,'M2':0}
    assert result['on_time_delivery'] == 0


@pytest.mark.parametrize('capacity,valid',[(1,False),(2,True)])
def test_mold_capacity(capacity,valid):
    factory = tiny(capacity)
    plan = Plan(status='FEASIBLE',method='EDD',tasks=[task(1,'M1',0),task(2,'M2',0)])
    assert (not validate_plan(factory,plan)) is valid


@pytest.mark.parametrize('capacity',[1,2])
def test_shared_mold_heuristic(capacity):
    factory = tiny(capacity)
    result = generate(factory,SolveRequest(method='EDD'))
    assert result.status == 'FEASIBLE'
    assert not validate_plan(factory,result)
    assert max(t.end for t in result.tasks) == (24 if capacity == 1 else 12)


def test_machine_overlap_even_with_two_molds():
    plan = Plan(status='FEASIBLE',method='EDD',tasks=[task(1,'M1',0),task(2,'M1',0)])
    assert any('Chevauchement' in s for s in validate_plan(tiny(2),plan))


def test_completed_operation_cannot_move():
    factory = tiny().model_copy(update={'now':15})
    old = Plan(status='FEASIBLE',method='EDD',tasks=[task(1,'M1',0),task(2,'M1',20)])
    changed = old.model_copy(deep=True)
    changed.tasks[0].machine_id = 'M2'
    assert any('terminee modifiee' in e for e in validate_plan(factory,changed,old))


def test_ongoing_operation_cannot_migrate():
    factory = tiny().model_copy(update={'now':5})
    old = Plan(status='FEASIBLE',method='EDD',tasks=[task(1,'M1',0),task(2,'M1',12)])
    changed = old.model_copy(deep=True)
    changed.tasks[0].machine_id = 'M2'
    assert any('en cours deplacee' in e for e in validate_plan(factory,changed,old))


def test_pause_and_resume_exact_duration():
    factory = tiny()
    old = Plan(status='FEASIBLE',method='EDD',tasks=[task(1,'M1',0),task(2,'M1',12)])
    updated,_ = apply_event(factory,EventInput(type='MACHINE_DOWN',resource_id='M1',time=5,duration=10),old)
    result = generate(updated,SolveRequest(method='EDD'),old)
    first = next(t for t in result.tasks if t.operation_id == 'OP1')
    assert first.end == 22
    assert [(w.start,w.end) for w in first.pauses] == [(5,15)]
    assert calculate(updated,result)['downtime']['M1'] == 10
    assert not validate_plan(updated,result,old)


def test_overlapping_stops_not_double_counted():
    factory = tiny().model_copy(update={'now':5})
    data = factory.model_dump()
    data['blocks'] = [dict(resource_type='machine',resource_id='M1',start=5,end=15),
                      dict(resource_type='mold',resource_id='MO1',start=10,end=20)]
    factory = Factory.model_validate(data)
    old = Plan(status='FEASIBLE',method='EDD',tasks=[task(1,'M1',0),task(2,'M1',12)])
    first = frozen_tasks(factory,old)[0]
    assert first.end == 27
    assert len(first.pauses) == 1
    assert union_length([(5,15),(10,20)]) == 15


def test_calendar_gaps_respected():
    data = tiny().model_dump()
    for machine in data['machines']:
        machine['calendar'] = [dict(start=0,end=5),dict(start=20,end=200)]
    factory = Factory.model_validate(data)
    plan = generate(factory,SolveRequest(method='EDD'))
    assert plan.status == 'FEASIBLE'
    assert min(t.start for t in plan.tasks) == 20


def test_adjacent_calendar_windows_are_continuous():
    data = tiny().model_dump()
    for machine in data['machines']:
        machine['calendar'] = [dict(start=0,end=5),dict(start=5,end=200)]
    factory = Factory.model_validate(data)
    plan = generate(factory,SolveRequest(method='EDD'))
    assert plan.status == 'FEASIBLE',plan.explanation
    assert min(t.start for t in plan.tasks) == 0


def test_precedence_respected():
    data = tiny(2).model_dump()
    data['operations'][1]['predecessors'] = ['OP1']
    factory = Factory.model_validate(data)
    plan = generate(factory,SolveRequest(method='ATC'))
    tasks = {t.operation_id:t for t in plan.tasks}
    assert tasks['OP2'].start >= tasks['OP1'].end


def test_atc_does_not_reward_a_late_machine():
    data = tiny().model_dump()
    for order in data['orders']:
        order['deadline'] = 150
    data['blocks'] = [dict(resource_type='machine',resource_id='M1',start=0,end=100)]
    factory = Factory.model_validate(data)
    plan = generate(factory,SolveRequest(method='ATC'))
    assert min(t.start for t in plan.tasks) == 0
    assert max(t.end for t in plan.tasks) == 24


@pytest.mark.parametrize('field,value',[('duration',13),('setup',0),('end',13),('order_id','C2')])
def test_invalid_task_fields_detected(field,value):
    plan = Plan(status='FEASIBLE',method='EDD',tasks=[task(1,'M1',0),task(2,'M1',12)])
    setattr(plan.tasks[0],field,value)
    assert validate_plan(tiny(),plan)


def test_lack_of_room_is_not_heuristic_infeasibility_proof():
    data = tiny().model_dump()
    for machine in data['machines']:
        machine['calendar'] = [dict(start=0,end=1)]
    result = generate(Factory.model_validate(data),SolveRequest(method='EDD'))
    assert result.status == 'UNKNOWN'
    assert not result.tasks


def test_monitor_thresholds():
    factory = tiny()
    updated,_ = apply_event(factory,EventInput(type='MACHINE_DOWN',resource_id='M1',time=5,duration=10),None)
    alerts = detect(updated,None,Thresholds(long_stop=9))
    assert {'MACHINE_DOWN','LONG_STOP'} <= {a['type'] for a in alerts}
    assert 'LONG_STOP' not in {a['type'] for a in detect(updated,None,Thresholds(long_stop=11))}
    assert all(a['recommended_action'] and a['date'] for a in alerts)


def test_invalid_references_and_event_duration():
    with pytest.raises(ValueError):
        apply_event(tiny(),EventInput(type='MACHINE_DOWN',resource_id='M99',time=0,duration=10),None)
    with pytest.raises(ValueError):
        EventInput(type='MACHINE_DOWN',resource_id='M1',time=0,duration=0)
    with pytest.raises(ValueError):
        apply_event(tiny(),EventInput(type='MACHINE_DOWN',resource_id='M1',time=190,duration=20),None)


def test_changes_track_new_and_removed_tasks():
    before = Plan(status='FEASIBLE',method='EDD',tasks=[task(1,'M1',0)])
    after = Plan(status='FEASIBLE',method='EDD',tasks=[task(2,'M1',0)])
    assert {x['operation_id'] for x in compare_tasks(before,after)} == {'OP1','OP2'}


@pytest.mark.parametrize('seed',range(10))
@pytest.mark.parametrize('method',['EDD','ATC'])
def test_heuristics_multiple_datasets(seed,method):
    factory = synthetic_factory(seed)
    plan = generate(factory,SolveRequest(method=method))
    assert plan.status == 'FEASIBLE',plan.explanation
    assert not validate_plan(factory,plan)


def test_early_restart_preserves_elapsed_pause_and_work():
    old = Plan(status="FEASIBLE", method="EDD", tasks=[task(1,"M1",0),task(2,"M1",12)])
    stopped, _ = apply_event(tiny(), EventInput(type="MACHINE_DOWN", resource_id="M1", time=5, duration=10), old)
    paused = generate(stopped, SolveRequest(method="EDD"), old)
    restored = tiny().model_copy(update={"now": 8})
    result = generate(restored, SolveRequest(method="EDD"), paused)
    assert result.status == "FEASIBLE"
    first = next(t for t in result.tasks if t.operation_id == "OP1")
    assert first.end == 15 and first.duration == 12
    assert [(w.start,w.end) for w in first.pauses] == [(5,8)]
    first.pauses = []
    first.end = 12
    assert any("Pause passée" in error for error in validate_plan(restored,result,paused))
