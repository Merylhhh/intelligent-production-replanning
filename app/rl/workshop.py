"""Pre-decision constraints shared by training and Wokwi inference."""
import json
from pathlib import Path

from app.optimizer.resources import eligible, blocked
from app.rl.dqn import DQN, MACHINES
from app.rl.selector import METHODS

ACTIONS = (*METHODS, "GA")
AUTOMATIC = Path(__file__).with_name("automatic")

EXTRA = tuple('down_'+m for m in MACHINES) + (
    'free_capacity', 'priority_load', 'minimum_slack', 'remaining_work',
    'dependencies', 'eligible_pairs', 'available_molds', 'affected_priority')
MODEL = Path(__file__).with_name('workshop.json')


def features(factory, plan, event):
    t = event.time
    orders = {o.id:o for o in factory.orders}
    machines = {m.id:m for m in factory.machines}
    def free(kind, key):
        return not any(a <= t < b for a,b in blocked(factory, kind, key))
    available = {m for m in machines if free('machine', m)}
    live = [task for task in plan.tasks if task.end > t]
    pending = {task.operation_id for task in live}
    ops = [op for op in factory.operations if op.id in pending]
    return dict(**{'down_'+m:int(m not in available) for m in MACHINES},
        free_capacity=sum(machines[m].capacity for m in available),
        priority_load=sum(orders[x.order_id].priority for x in live),
        minimum_slack=min((orders[x.order_id].deadline-x.end for x in live), default=0),
        remaining_work=sum(x.end-max(t,x.start) for x in live),
        dependencies=sum(len(set(op.predecessors) & pending) for op in ops),
        eligible_pairs=sum(len(set(eligible(factory, op)) & available) for op in ops),
        available_molds=sum(free('mold', m.id) for m in factory.molds),
        affected_priority=sum(orders[x.order_id].priority for x in live
                              if x.machine_id == event.resource_id and x.start < t+event.duration))


def advise(factory, plan, event, advice):
    if not advice.get('stage') or not advice.get('observation'):
        return
    try:
        model = DQN(json.loads((AUTOMATIC / "dqn.json").read_bytes()), EXTRA, ACTIONS)
        extra = features(factory, plan, event)
        advice['workshop'] = extra
        advice['baseline_dqn'] = advice['dqn']
        advice['dqn'] = model.advise((advice['stage']-1)%2, {**advice['observation'], **extra})
    except (OSError, KeyError, TypeError, ValueError, ArithmeticError):
        advice['workshop_unavailable'] = True
