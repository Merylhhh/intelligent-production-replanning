"""KPI calcules sur le snapshot propre a chaque version."""
from app.schemas.domain import Factory, Plan


def union_length(intervals: list[tuple[int,int]]) -> int:
    total, end = 0, 0
    for a,b in sorted(intervals):
        if b > max(a,end):
            total += b-max(a,end)
        end = max(end,b)
    return total


def compare_tasks(before: Plan, after: Plan) -> list[dict]:
    old = {t.operation_id:t for t in before.tasks}
    new = {t.operation_id:t for t in after.tasks}
    return [dict(operation_id=key, before=old[key].model_dump() if key in old else None,
                 after=new[key].model_dump() if key in new else None)
            for key in sorted(old.keys() | new.keys()) if old.get(key) != new.get(key)]


def calculate(factory: Factory, plan: Plan, previous: Plan | None = None) -> dict:
    orders = {o.id:o for o in factory.orders}
    completion = {t.order_id:t.end for t in plan.tasks}
    late = {key:max(0,end-orders[key].deadline) for key,end in completion.items()}
    makespan = max(completion.values(), default=0)
    utilization, downtime = {}, {}
    for machine in factory.machines:
        calendar = [(max(0,w.start),min(makespan,w.end)) for w in machine.calendar if w.start < makespan]
        stops = [(max(a,b.start),min(z,b.end)) for a,z in calendar for b in factory.blocks
                 if b.resource_type == "machine" and b.resource_id == machine.id
                 and max(a,b.start) < min(z,b.end)]
        downtime[machine.id] = union_length(stops)
        available = union_length(calendar)-downtime[machine.id]
        busy = sum(t.duration for t in plan.tasks if t.machine_id == machine.id)
        utilization[machine.id] = busy/available if available else 0.0
    changes = compare_tasks(previous,plan) if previous else []
    common = set(t.operation_id for t in previous.tasks) & set(t.operation_id for t in plan.tasks) if previous else set()
    changed_common = sum(x["operation_id"] in common for x in changes)
    return dict(weighted_tardiness=sum(orders[key].priority*delay for key,delay in late.items()),
                late_orders=sum(delay>0 for delay in late.values()), makespan=makespan,
                utilization=utilization, downtime=downtime, changed_operations=len(changes),
                stability=1-changed_common/len(common) if common else 1.0,
                on_time_delivery=sum(end<=orders[key].deadline for key,end in completion.items())/len(orders) if orders else 1.0,
                computation_seconds=plan.computation_seconds)


def future_reward(kpis: dict) -> float:
    """Score disponible pour une future integration RL, sans agent entraine."""
    return -float(kpis["weighted_tardiness"])-0.1*kpis["makespan"]-10*(1-kpis["stability"])
