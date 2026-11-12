"""Execution SimPy a pas d'une minute ; machine et moule reserves pendant les pauses."""
from app.schemas.domain import Factory, Plan


def simulate_plan(factory: Factory, plan: Plan, until: int | None = None) -> dict:
    import simpy
    import numpy as np
    from app.optimizer.resources import blocked
    if plan.status not in ("FEASIBLE","OPTIMAL"):
        raise ValueError("Simulation reservee aux plannings exploitables")
    env = simpy.Environment()
    machines = {m.id:simpy.Resource(env,capacity=1) for m in factory.machines}
    molds = {m.id:simpy.Resource(env,capacity=m.quantity) for m in factory.molds}
    finishes = {op.id:env.event() for op in factory.operations}
    predecessors = {op.id:op.predecessors for op in factory.operations}
    trace, completed = [], []
    def log(kind,resource,operation=None):
        trace.append(dict(time=env.now,type=kind,resource_id=resource,operation_id=operation))
    def outage(block):
        yield env.timeout(block.start)
        log("RESOURCE_DOWN",block.resource_id)
        yield env.timeout(block.end-block.start)
        log("RESOURCE_UP",block.resource_id)
    def production(task):
        yield env.timeout(task.start)
        for predecessor in predecessors[task.operation_id]:
            yield finishes[predecessor]
        stops = blocked(factory,"machine",task.machine_id)+blocked(factory,"mold",task.mold_id)
        with machines[task.machine_id].request() as machine_req, molds[task.mold_id].request() as mold_req:
            yield machine_req & mold_req
            log("START",task.machine_id,task.operation_id)
            if env.now > task.start:
                log("DELAY",task.machine_id,task.operation_id)
            remaining,paused = task.duration,False
            while remaining:
                stopped = any(a <= env.now < b for a,b in stops)
                if stopped and not paused:
                    log("STOP",task.machine_id,task.operation_id)
                if paused and not stopped:
                    log("RESUME",task.machine_id,task.operation_id)
                paused = stopped
                yield env.timeout(1)
                if not stopped:
                    remaining -= 1
            log("END",task.machine_id,task.operation_id)
            completed.append(dict(operation_id=task.operation_id,actual_end=env.now,planned_end=task.end))
            finishes[task.operation_id].succeed()
    for block in factory.blocks:
        env.process(outage(block))
    for task in sorted(plan.tasks,key=lambda t:(t.start,t.operation_id)):
        env.process(production(task))
    limit = min(until or factory.horizon,factory.horizon)
    env.run(until=limit+0.5)  # Include completions exactly at the integer horizon.
    delays = [max(0,x["actual_end"]-x["planned_end"]) for x in completed]
    return dict(trace=trace,completed=completed,unfinished=len(plan.tasks)-len(completed),
                mean_delay=float(np.mean(delays)) if delays else 0.0,until=limit,
                what_if=True,description="Simulation seulement : aucune modification du planning applique")
