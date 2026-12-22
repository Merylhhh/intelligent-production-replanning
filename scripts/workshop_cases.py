"""Build complete four-action trees separately from the running application."""
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path

from app.optimizer.portfolio import evaluate, genetic, score
from app.rl.dataset import solve
from app.rl.multi_event import four_events
from app.rl.selector import observe
from app.rl.workshop import ACTIONS, features
from app.services.event_service import apply_event
from app.simulation.factory import simulate_plan
from app.validation.plans import validate_plan

OUT = Path("outputs/rl/workshop4")
SPLITS = {"train": (2100000, 1000), "validation": (2200000, 200), "test": (2300000, 200)}


def candidate(factory, previous, method):
    if method == "GA":
        plan = genetic(factory, previous, set(), 1, budget=float("inf"))
    else:
        plan, _ = solve(factory, previous, method)
    if not plan or validate_plan(factory, plan, previous):
        raise ValueError(f"Invalid {method} plan")
    return plan


def sample(job):
    seed, split, offset = job
    profile = json.loads(Path("app/rl/multi/profile.json").read_text())
    stress = split == "test" and seed % 5 == 0
    factory, ref, events = four_events(seed, profile, stress)
    for i in range(offset):
        factory, _ = apply_event(factory, events[i], ref)
        ref = candidate(factory, ref, ACTIONS[((seed//2)//(4**i)) % 4])
    transitions = []

    def branch(before, previous, index, parent):
        event = events[index]
        updated, _ = apply_event(before, event, previous)
        obs = {**observe(updated, previous, event), **features(updated, previous, event)}
        for method in ACTIONS:
            plan = candidate(updated, previous, method)
            k = evaluate(updated, previous, plan)
            if parent is not None:
                trace = simulate_plan(updated, plan)
                if trace["unfinished"] or trace["mean_delay"]:
                    raise ValueError(f"SimPy mismatch {seed}")
            nxt = branch(updated, plan, index+1, method) if parent is None else None
            transitions.append(dict(parent=parent, state=obs, action=method,
                                    reward=score(k), next_state=nxt, done=nxt is None, kpis=k))
        return obs

    branch(factory, ref, offset, None)
    return dict(seed=seed, split=split, stress=stress, offset=offset, transitions=transitions)


def save(job):
    dest = OUT / f"{job[0]}.json"
    if not dest.exists():
        tmp = dest.with_suffix(".tmp")
        tmp.write_text(json.dumps(sample(job), allow_nan=False))
        tmp.replace(dest)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    jobs = [(start+i, split, 2*(i%2)) for split, (start, n) in SPLITS.items() for i in range(n)]
    with ProcessPoolExecutor(max_workers=6) as pool:
        for count, _ in enumerate(pool.map(save, jobs), 1):
            if count % 50 == 0:
                print(count, "/", len(jobs), flush=True)
