"""Offline Wokwi DQN experiment. Never overwrite served weights."""
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import json

from app.rl.workshop import EXTRA, features, DQN
from app.rl.dataset import decision_tree, solve
from app.rl.multi_event import four_events
from app.rl.selector import METHODS
from app.rl.training import evaluate
from app.schemas.domain import EventInput, Factory, Plan
from app.services.event_service import apply_event

ROOT = Path('app/rl')
OUT = Path('outputs/rl/workshop')


def sample(job):
    seed, split, offset = job
    profile = json.loads((ROOT/'multi/profile.json').read_text())
    factory, ref, events = four_events(seed, profile, split=='test' and seed%5==0)
    for i in range(offset):
        factory, _ = apply_event(factory, events[i], ref)
        ref, _ = solve(factory, ref, METHODS[(seed//(3**i))%3])
    first, second = events[offset:offset+2]
    day = decision_tree(factory, ref, first, second, seed, split, profile, False)
    updated, _ = apply_event(factory, first, ref)
    obs = {None:features(updated, ref, first)}
    for method, branch in day['branches'].items():
        plan = Plan.model_validate(branch['plan'])
        end, _ = apply_event(updated, second, plan)
        obs[method] = features(end, plan, second)
    for row in day['transitions']:
        row['state'].update(obs[row['parent']])
        if not row['done']:
            row['next_state'].update(obs[row['action']])
    return {key:day[key] for key in ('seed','split','transitions')}


def main():
    OUT.mkdir(exist_ok=True, parents=True)
    with ProcessPoolExecutor(max_workers=4) as pool:
        def build(split, start, size):
            rows = list(pool.map(sample, [(start+i,split,2*(i%2)) for i in range(size)]))
            print(split, len(rows), flush=True)
            return rows
        train_days = build('train', 1100000, 1000)
        validation = build('validation', 1200000, 200)
        test = build('test', 1300000, 200)
    from app.rl.dqn_training import train
    from scripts.train_dqn import paired
    model, best, _ = train(train_days, validation, extra=EXTRA)
    report = dict(version=model['version'], validation=best, train=1000, validation_size=200)
    for idx, root in enumerate((ROOT, ROOT/'multi')):
        days = test[idx::2]
        old, a = evaluate(DQN(json.loads((root/'dqn.json').read_text())), days)
        new, b = evaluate(DQN(model, EXTRA), days)
        report[str(idx)] = dict(test=len(days), baseline=old['RL']['score'],
            candidate=new['RL']['score'], paired=paired(b['RL'], a['RL']))
    (OUT/'workshop.json').write_text(json.dumps(model, allow_nan=False)+'\n')
    (OUT/'results.json').write_text(json.dumps(report, indent=2)+'\n')
    print(report)


if __name__ == '__main__':
    main()
