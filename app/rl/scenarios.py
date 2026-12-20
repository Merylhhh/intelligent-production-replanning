"""Synthetic production days based on local orders and plan-driven sensor replays."""
import csv
import random
from statistics import median
from app.config import PROJECT_ROOT
from app.schemas.domain import EventInput, Order
from app.services.data_service import synthetic_factory, import_orders_csv
from app.services.scheduling_service import generate
from app.schemas.domain import SolveRequest
from app.simulation.plan_sensor_replay import MACHINES, replay, PULSE_MS_PER_SECOND


def calibration(root=PROJECT_ROOT):
    orders = []
    for path in sorted((root/'data/imports').glob('*.csv')):
        base_factory = synthetic_factory()
        combined = import_orders_csv(base_factory, path.read_text(encoding='utf-8-sig'))
        orders.extend(combined.orders[len(base_factory.orders):])
    rows = {}
    for path in sorted((root/'outputs/wokwi-plan-driven').glob('*/*.csv')):
        with path.open(encoding='utf-8-sig') as stream:
            for r in csv.DictReader(stream):
                if r.get('id', '').startswith('wokwi-') and r.get('machine_id') in MACHINES:
                    rows[r['id']] = r
    base, variation = {}, {}
    for mid in MACHINES:
        active = [r for r in rows.values() if r['machine_id']==mid and r['running'].lower()=='true']
        base[mid] = round(median(float(r['temperature_c']) for r in active), 3) if active else 60
        cycles = [float(r['cycle_time_s']) for r in active if r.get('cycle_time_s')]
        # Bounded proxy for speed variability, never infer a failure rate from short tests.
        variation[mid] = (round(min(.05, max(.01, (max(cycles)-min(cycles))/(2*median(cycles)))), 5)
                          if len(cycles)>1 and min(cycles)>0 else .02)
    return dict(readings=len(rows), temperatures=base, variation=variation,
                orders=[o.model_dump() for o in orders])


def day(seed, profile, stress=False):
    rng = random.Random(seed)
    factory = synthetic_factory(seed)
    for m in factory.machines:
        spread = profile['variation'][m.id]
        m.speed = round(m.speed * rng.uniform(1-spread, 1+spread), 5)
    for i, o in enumerate(factory.orders):
        samples = [r for r in profile['orders'] if r['product_id']==o.product_id]
        if samples and i < 6:
            sample = rng.choice(samples)
            o.quantity = round(sample['quantity'] * rng.uniform(.85, 1.25))
            o.priority = sample['priority']
            o.deadline = round(sample['deadline'] * rng.uniform(.75, 1.1))
        else:
            o.deadline += rng.randint(-25, 45)
        if stress:
            o.quantity = round(o.quantity * 1.25)
    initial = generate(factory, SolveRequest(method='EDD'))
    if initial.status != 'FEASIBLE':
        raise ValueError(f'Invalid initial schedule {seed}')
    # Keep the original M2 case. Diversify presses, timings, lengths and event types.
    t = 11 if seed % 4 == 0 else rng.randint(8, 55)
    first = EventInput(type='MACHINE_DOWN', resource_id='M2' if t==11 else rng.choice(MACHINES),
                       time=t, duration=rng.choice([1, 120, rng.randint(5, 55), rng.randint(60, 120)]))
    t = max(first.time + first.duration + 1, rng.randint(125, 195))
    kind = rng.choice(['MACHINE_DOWN', 'MACHINE_DELAY', 'MOLD_UNAVAILABLE', 'URGENT_ORDER'])
    if kind == 'URGENT_ORDER':
        second = EventInput(type=kind, time=t, order=Order(id='RUSH', product_id=rng.choice(factory.products).id,
                          received=t, deadline=t+rng.randint(55, 145), quantity=rng.randint(25, 75), priority=rng.randint(8,10)))
    else:
        resources = factory.molds if kind=='MOLD_UNAVAILABLE' else factory.machines
        second = EventInput(type=kind, time=t, resource_id=rng.choice(resources).id,
                            duration=rng.randint(125,180) if stress else rng.randint(10,100))
    return factory, initial, first, second


def sensors(factory, plan, t, profile, seed):
    points = replay(factory, plan, t, 1, profile['temperatures'], seed=seed)
    result = []
    for p in points:
        n = len(p.cycle_pulses_ms)
        result.append(dict(machine_id=p.machine_id, phase=p.phase, temperature_c=p.temperature_c,
                           running=p.running, current_a=p.current_a, vibration_mm_s=round(p.vibration_mm_s,4),
                           acceleration_m_s2=[round(v*9.80665,4) for v in
                                             (p.acceleration_x_g,p.acceleration_y_g,p.acceleration_z_g)],
                           produced_quantity=n, cycle_time_s=sum(p.cycle_pulses_ms)/PULSE_MS_PER_SECOND/n if n else None))
    return result
