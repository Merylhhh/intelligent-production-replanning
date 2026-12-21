"""Run in dedicated offline processes. No SQL, broker or production writes."""
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
from app.rl.scenarios import day, sensors
from app.rl.selector import METHODS, observe
from app.schemas.domain import SolveRequest
from app.services.event_service import apply_event
from app.services.scheduling_service import generate
from app.optimizer.cp_sat_model import _solve_native
from app.validation.plans import validate_plan
from app.simulation.factory import simulate_plan
from app.kpis.metrics import calculate, future_reward


def solve(f, prev, action):
    request = SolveRequest(method=action, seconds=2)
    if action == 'CP-SAT':
        plan = _solve_native(f, request, prev, deterministic_limit=.08)
    else:
        plan = generate(f, request, prev)
    if plan.status not in ('FEASIBLE','OPTIMAL') or validate_plan(f, plan, prev):
        raise RuntimeError(f'{action}: {plan.status}, {plan.explanation}')
    return plan, calculate(f, plan, prev)


def episode(args):
    seed, split, profile, stress = args
    f, ref, first, second = day(seed, profile, stress)
    return decision_tree(f, ref, first, second, seed, split, profile, stress)


def decision_tree(f, ref, first, second, seed, split, profile, stress):
    updated, _ = apply_event(f, first, ref)
    state = observe(updated, ref, first)
    transitions = []
    snapshots = {}
    for a in METHODS:
        p, k = solve(updated, ref, a)
        final, _ = apply_event(updated, second, p)
        nxt = observe(final, p, second)
        snapshots[a] = dict(plan=p.model_dump(), sensors=sensors(final, p, second.time, profile, seed))
        transitions.append(dict(parent=None, state=state, action=a, reward=-10*(1-k['stability']),
                                next_state=nxt, done=False, kpis=k))
        for b in METHODS:
            result, metrics = solve(final, p, b)
            trace = simulate_plan(final, result)
            if trace['unfinished'] or trace['mean_delay']:
                raise RuntimeError(f'SimPy mismatch: {seed} {a} {b}')
            transitions.append(dict(parent=a, state=nxt, action=b, reward=future_reward(metrics),
                                    next_state=None, done=True, kpis=metrics))
    return dict(seed=seed, split=split, stress=stress, source='SYNTHETIC', factory=f.model_dump(),
                initial=ref.model_dump(), events=[first.model_dump(),second.model_dump()],
                sensors=sensors(updated, ref, first.time, profile, seed), branches=snapshots,
                transitions=transitions)


def build(directory: Path, profile, sizes, workers):
    directory.mkdir(exist_ok=True, parents=True)
    config = dict(calibration=profile, sizes=sizes, schema=1)
    manifest = directory/'manifest.json'
    if manifest.exists() and json.loads(manifest.read_text()) != config:
        raise ValueError('Use a fresh output directory when changing calibration or split sizes.')
    manifest.write_text(json.dumps(config, indent=2))
    jobs = []
    for j, (split, size) in enumerate(sizes.items()):
        for i in range(size):
            seed = 100000 * (j+1) + i
            if not (directory/f'{seed}.json').exists():
                jobs.append((seed, split, profile, split=='test' and i%5==0))
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for i, row in enumerate(pool.map(episode, jobs), 1):
            target = directory/f"{row['seed']}.json"
            tmp = target.with_suffix('.tmp')
            tmp.write_text(json.dumps(row, allow_nan=False))
            tmp.replace(target)
            if i%100==0 or i==len(jobs):
                print(i, '/', len(jobs), flush=True)
