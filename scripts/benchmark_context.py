"""Paired offline DQN ablation. Never overwrite the deployed policy."""
import json
import sys
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.rl.context import EXTRA, enrich
from app.rl.dqn import DQN, MODEL
from app.rl.training import evaluate
from scripts.train_dqn import paired


def load(args):
    path, profile, split = args
    day = json.loads(path.read_text())
    if day['split'] != split or str(day['seed']) != path.stem:
        raise ValueError('Unexpected split or seed')
    return enrich(day, profile)


def main():
    from app.rl.dqn_training import train
    days = ROOT/'outputs/rl/v1/days'
    out = ROOT/'outputs/rl/context'
    out.mkdir(exist_ok=True, parents=True)
    manifest = json.loads((days/'manifest.json').read_text())
    with ProcessPoolExecutor(max_workers=4) as pool:
        def group(name, offset):
            jobs = [(days/f'{offset+i}.json', manifest['calibration'], name)
                    for i in range(manifest['sizes'][name])]
            result = list(pool.map(load, jobs, chunksize=10))
            print(name, len(result), flush=True)
            return result
        training = group('train', 100000)
        validation = group('validation', 200000)
        model, best, _ = train(training, validation, extra=EXTRA)
        test = group('test', 300000)
    baseline, old = evaluate(DQN(json.loads(MODEL.read_bytes())), test)
    candidate, new = evaluate(DQN(model, EXTRA), test)
    report = dict(features=EXTRA, sizes=manifest['sizes'], validation=best, baseline=baseline['RL'],
                  candidate=candidate['RL'], cp_sat=candidate['CP-SAT'], paired=paired(new['RL'], old['RL']))
    (out/'candidate.json').write_text(json.dumps(model, allow_nan=False))
    (out/'results.json').write_text(json.dumps(report, allow_nan=False, indent=2))
    print(report)


if __name__ == '__main__':
    main()
