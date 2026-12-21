"""Two additional decisions conditioned on actual schedules after two incidents."""
import random

from app.rl.dataset import decision_tree, solve
from app.rl.scenarios import day
from app.rl.selector import METHODS
from app.schemas.domain import EventInput, Order
from app.services.event_service import apply_event


def four_events(seed, profile, stress=False):
    factory, ref, first, second = day(seed, profile, stress)
    events = [first, second]
    rng = random.Random(10_000_000 + seed)
    for index in (3, 4):
        t = events[-1].time + rng.randint(10, 40)
        kind = rng.choice(('MACHINE_DOWN', 'MACHINE_DELAY', 'MOLD_UNAVAILABLE', 'URGENT_ORDER'))
        if kind == 'URGENT_ORDER':
            order = Order(id=f'RUSH-{index}', product_id=rng.choice(factory.products).id,
                          quantity=rng.randint(30, 90), received=t,
                          deadline=t+rng.randint(55, 145), priority=rng.randint(8, 10))
            event = EventInput(type=kind, time=t, order=order)
        else:
            pool = factory.molds if kind == 'MOLD_UNAVAILABLE' else factory.machines
            available = [r.id for r in pool if all(r.id != e.resource_id for e in events[1:])]
            event = EventInput(type=kind, time=t, resource_id=rng.choice(available),
                               duration=rng.randint(125, 180) if stress else rng.randint(10, 120))
        events.append(event)
    return factory, ref, events


def continuation(job):
    seed, split, profile = job
    factory, ref, events = four_events(seed, profile)
    # Stratify the nine possible prefix paths without expanding 81 leaves per day.
    prefix = (METHODS[seed % 3], METHODS[(seed // 3) % 3])
    for action, event in zip(prefix, events[:2]):
        factory, _ = apply_event(factory, event, ref)
        ref, _ = solve(factory, ref, action)
    tree = decision_tree(factory, ref, *events[2:], seed, split, profile, False)
    return dict(seed=seed, split=split, prefix=prefix, transitions=tree['transitions'])
