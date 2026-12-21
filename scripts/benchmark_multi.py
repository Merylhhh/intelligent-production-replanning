"""Paired four-event benchmark on held-out days, using the actual solver paths."""
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
import json
from statistics import mean

from app.kpis.metrics import future_reward
from app.rl.dataset import solve
from app.rl.dqn import DQN
from app.rl.hybrid import select_method
from app.rl.multi_event import four_events
from app.rl.ppo import PPO
from app.rl.selector import METHODS, Policy, observe
from app.services.event_service import apply_event
from app.simulation.factory import simulate_plan
from scripts.train_multi import MODELS, OUT


@lru_cache(maxsize=2)
def models(directory):
    return {name: loader(json.loads((directory/f'{file}.json').read_text()))
            for name, file, loader in [('FQI','policy',Policy.model_validate),
                                       ('DQN','dqn',DQN), ('PPO','ppo',PPO)]}


def benchmark(seed):
    stress = seed % 5 == 0
    base, initial, events = four_events(seed, json.loads((MODELS/'profile.json').read_text()), stress)
    cache = {}
    outcomes = {}
    for name in (*METHODS, 'Previous', 'FQI', 'DQN', 'PPO', 'Hybrid'):
        factory, ref = base, initial
        path, stability = [], []
        overrides = 0
        for i, event in enumerate(events):
            factory, _ = apply_event(factory, event, ref)
            if name in METHODS:
                action = name
            elif name == 'Previous' and i >= 2:
                action = 'CP-SAT'
            else:
                agent = 'DQN' if name in ('Previous', 'Hybrid') else name
                model = models(MODELS.parent if i < 2 else OUT)[agent]
                action = model.advise(i % 2, observe(factory, ref, event))['method']
            choices = {}
            for method in dict.fromkeys([action, 'CP-SAT'] if name == 'Hybrid' else [action]):
                key = (*path, method)
                if key not in cache:
                    cache[key] = solve(factory, ref, method)
                choices[method] = cache[key]
            winner = select_method({m:k for m, (_, k) in choices.items()})
            overrides += int(winner != action)
            ref, k = choices[winner]
            path.append(winner)
            stability.append(k['stability'])
        trace = simulate_plan(factory, ref)
        if trace['unfinished'] or trace['mean_delay']:
            raise RuntimeError((seed, name, 'SimPy execution mismatch'))
        outcomes[name] = dict(seed=seed, stress=stress, actions=path, overrides=overrides,
                              score=future_reward(k)-10*sum(1-s for s in stability[:-1]),
                              tardiness=k['weighted_tardiness'], makespan=k['makespan'],
                              on_time=k['on_time_delivery'], stability=mean(stability))
    return outcomes


def main():
    with ProcessPoolExecutor(max_workers=4) as pool:
        days = list(pool.map(benchmark, range(900000, 900200)))
    from scripts.train_dqn import paired
    rows = {name:[d[name] for d in days] for name in days[0]}
    summary = {}
    for name, results in rows.items():
        entry = {k:round(mean(r[k] for r in results), 6)
                 for k in ('score','tardiness','makespan','on_time','stability')}
        entry['overrides'] = sum(r['overrides'] for r in results)
        entry['vs_cp_sat'] = paired(results, rows['CP-SAT'])
        entry['vs_previous'] = paired(results, rows['Previous'])
        summary[name] = entry
        print(name, entry['score'], flush=True)
    report = dict(train=600, validation=150, test=len(days), stress_days=40,
                  selection=json.loads((OUT/'selection.json').read_text()),
                  versions=[{name:m.version for name,m in models(folder).items()}
                            for folder in (MODELS.parent, OUT)], results=summary)
    (OUT/'outcomes.json').write_text(json.dumps(rows))
    (OUT/'benchmark.json').write_text(json.dumps(report, indent=2, allow_nan=False)+'\n')


if __name__ == '__main__':
    main()
