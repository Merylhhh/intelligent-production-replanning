"""Offline feature experiment. Reconstruct only data available at decision time."""
from statistics import mean
from app.schemas.domain import Factory, EventInput, Plan
from app.services.event_service import apply_event
from app.simulation.plan_sensor_replay import replay, PULSE_MS_PER_SECOND

EXTRA = ('temperature_delta', 'vibration_delta', 'current_a', 'cycle_s', 'cycle_known',
         'remaining_units', 'recovery_minute', 'available_molds', 'prior_stops_per_hour')


def context(before, previous, event, profile, seed, history):
    t = event.time
    if t - 2 < before.now:
        raise ValueError('Need two minutes before incident')
    points = replay(before, previous, t-2, 2, profile['temperatures'], seed=seed)
    # Use the affected press, or fleet averages for non-machine incidents.
    relevant = [p for p in points if p.machine_id == event.resource_id] or points
    def delta(field):
        return (mean(getattr(p, field) for p in relevant if p.minute == t-1)
                - mean(getattr(p, field) for p in relevant if p.minute == t-2))
    pulses = [v for p in relevant for v in p.cycle_pulses_ms]
    updated, _ = apply_event(before, event, previous)
    remaining = {o.id: o.quantity for o in updated.orders}
    for task in previous.tasks:
        # Planned units remaining, accounting for pauses. No future completion records.
        def work(end):
            return max(0, end-task.start) - sum(max(0, min(end,w.end)-w.start) for w in task.pauses)
        remaining[task.order_id] *= 1 - work(min(t,task.end))/max(1,work(task.end))
    blocked = {b.resource_id for b in updated.blocks if b.resource_type == 'mold' and b.start <= t < b.end}
    stops = sum(e.time < t and e.type.value == 'MACHINE_DOWN' and
                (event.resource_id not in {m.id for m in before.machines} or e.resource_id == event.resource_id)
                for e in history)
    return dict(temperature_delta=delta('temperature_c'), vibration_delta=delta('vibration_mm_s'),
                current_a=mean(p.current_a for p in relevant if p.minute == t-1),
                cycle_s=mean(pulses)/PULSE_MS_PER_SECOND if pulses else 0., cycle_known=int(bool(pulses)),
                remaining_units=sum(remaining.values()), recovery_minute=t+event.duration
                if event.type.value in ('MACHINE_DOWN','MACHINE_DELAY') else 0,
                available_molds=len(updated.molds)-len(blocked), prior_stops_per_hour=60*stops/t)


def enrich(day, profile):
    factory = Factory.model_validate(day['factory'])
    ref = Plan.model_validate(day['initial'])
    first, second = map(EventInput.model_validate, day['events'])
    updated, _ = apply_event(factory, first, ref)
    features = {None: context(factory, ref, first, profile, day['seed'], [])}
    for method, branch in day['branches'].items():
        plan = Plan.model_validate(branch['plan'])
        features[method] = context(updated, plan, second, profile, day['seed'], [first])
    for row in day['transitions']:
        row['state'] = {**row['state'], **features[row['parent']]}
        if not row['done']:
            row['next_state'] = {**row['next_state'], **features[row['action']]}
    return {key: day[key] for key in ('seed','split','stress','transitions')}
