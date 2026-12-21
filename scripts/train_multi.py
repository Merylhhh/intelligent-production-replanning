"""Train continuation agents offline. Run python -m scripts.train_multi."""
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path

from app.rl.multi_event import continuation

MODELS = Path(__file__).resolve().parents[1]/'app/rl/multi'
OUT = Path('outputs/rl/multi')


def build(pool, profile, split, start, size):
    days = []
    jobs = [(i, split, profile) for i in range(start, start+size)]
    for i, row in enumerate(pool.map(continuation, jobs), 1):
        days.append(row)
        if i % 50 == 0:
            print(split, i, flush=True)
    return days


def train():
    OUT.mkdir(parents=True, exist_ok=True)
    profile = json.loads((MODELS/'profile.json').read_text())
    with ProcessPoolExecutor(max_workers=4) as pool:
        days = build(pool, profile, 'train', 700000, 600)
        val = build(pool, profile, 'validation', 800000, 150)

    from app.rl.training import fit, evaluate
    from app.rl.dqn_training import train as double_dqn
    from app.rl.ppo_training import train as ppo

    candidates = [fit(days, detailed) for detailed in (False, True)]
    policy = max(candidates, key=lambda m: evaluate(m, val)[0]['RL']['score'])
    models = {'policy':policy.model_dump()}
    selection = {'policy':dict(detailed=policy.detailed, score=evaluate(policy, val)[0]['RL']['score'])}
    for name, trainer in [('dqn', double_dqn), ('ppo', ppo)]:
        models[name], selection[name], history = trainer(days, val)
        (OUT/f'{name}-history.json').write_text(json.dumps(history))
        print(name, selection[name], flush=True)
    for name, model in models.items():
        (OUT/f'{name}.json').write_text(json.dumps(model, allow_nan=False)+'\n')
    (OUT/'selection.json').write_text(json.dumps(selection, indent=2)+'\n')


if __name__ == '__main__':
    train()
