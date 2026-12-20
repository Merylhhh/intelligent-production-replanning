"""Train PPO then compare seven frozen strategies on identical synthetic days."""
from concurrent.futures import ProcessPoolExecutor
import argparse
import csv
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import PROJECT_ROOT
from app.rl.dataset import episode
from app.rl.dqn import DQN, MODEL as DQN_PATH
from app.rl.ppo import PPO
from app.rl.selector import Policy, MODEL
from app.rl.training import evaluate
from scripts.train_dqn import load_days, paired


def compare(models, days):
    summary, outcomes = {}, {}
    for name, model in models.items():
        metrics, paths = evaluate(model, days)
        if name == 'FQI':
            for baseline in ('CP-SAT','EDD','ATC','duration'):
                summary[baseline], outcomes[baseline] = metrics[baseline], paths[baseline]
        summary[name], outcomes[name] = metrics['RL'], paths['RL']
    ranking = sorted(summary, key=lambda m: -summary[m]['score'])
    return dict(days=len(days), ranking=ranking, summary=summary, outcomes=outcomes,
                paired={a:{b:paired(outcomes[a], outcomes[b]) for b in summary if a != b}
                        for a in dict.fromkeys(['PPO',ranking[0]])})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--days', type=Path, default=PROJECT_ROOT/'outputs/rl/v1/days')
    parser.add_argument('--out', type=Path, default=PROJECT_ROOT/'outputs/rl/ppo')
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--fresh', type=int, default=500)
    args = parser.parse_args()
    if not 1<=args.workers<=16 or not 1<=args.fresh<=10000:
        parser.error('Invalid workers or fresh day count')
    manifest = json.loads((args.days/'manifest.json').read_text())
    sizes = manifest['sizes']
    if manifest['schema']!=1 or any(not 1<=n<100000 for n in sizes.values()):
        parser.error('Invalid split manifest')
    args.out.mkdir(parents=True, exist_ok=True)
    from app.rl.ppo_training import train, torch
    checkpoint, best, history = train(load_days(args.days,'train',sizes['train'],100000),
                                      load_days(args.days,'validation',sizes['validation'],200000))
    frozen = json.dumps(checkpoint,allow_nan=False)
    (args.out/'ppo.json').write_text(frozen)
    print('Selected on validation',best,flush=True)
    models = dict(PPO=PPO(json.loads(frozen)), FQI=Policy.model_validate_json(MODEL.read_bytes()),
                  DQN=DQN(json.loads(DQN_PATH.read_bytes())))
    result = dict(versions={k:m.version for k,m in models.items()}, torch=torch.__version__,
                  sizes=sizes, best=best, history=history)
    test = load_days(args.days,'test',sizes['test'],300000)
    result['test'] = compare(models, test)
    jobs = [(500000+i,'fresh',manifest['calibration'],i%5==0) for i in range(args.fresh)]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        fresh = [{k:d[k] for k in ('seed','split','stress','transitions')} for d in pool.map(episode,jobs)]
    (args.out/'fresh.json').write_text(json.dumps(fresh))
    result['fresh'] = compare(models, fresh)
    result['stress'] = compare(models, [d for d in fresh if d['stress']])
    (args.out/'report.json').write_text(json.dumps(result, indent=2, allow_nan=False))
    with (args.out/'comparison.csv').open('w', newline='') as stream:
        writer = None
        for cohort in ('fresh','stress','test'):
            bench = result[cohort]
            print(cohort,bench['ranking'])
            for method in bench['ranking']:
                row = dict(cohort=cohort, method=method, days=bench['days'], **bench['summary'][method])
                row.update(row.pop('choices'))
                if writer is None:
                    writer = csv.DictWriter(stream,fieldnames=list(row))
                    writer.writeheader()
                writer.writerow(row)


if __name__ == '__main__':
    main()
