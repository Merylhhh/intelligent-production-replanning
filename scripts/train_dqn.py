"""Train and compare DQN against frozen FQI and CP-SAT on paired days."""
from concurrent.futures import ProcessPoolExecutor
import argparse
import csv
import json
import sys
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import PROJECT_ROOT
from app.rl.dataset import episode
from app.rl.selector import Policy, MODEL
from app.rl.dqn import DQN
from app.rl.training import evaluate


def load_days(directory, split, count, offset):
    result = []
    for seed in range(offset, offset+count):
        day = json.loads((directory/f'{seed}.json').read_text())
        if day['seed'] != seed or day['split'] != split:
            raise ValueError('Invalid split or seed')
        result.append({k:day[k] for k in ('seed','split','stress','transitions')})
    return result


def paired(rows, reference):
    if [r['seed'] for r in rows] != [r['seed'] for r in reference]:
        raise ValueError('Unpaired days')
    diffs = np.array([a['score']-b['score'] for a,b in zip(rows,reference)])
    draws = np.random.default_rng(42).choice(diffs, (10000,len(diffs))).mean(1)
    return dict(wins=int((diffs>0).sum()), ties=int((diffs==0).sum()), losses=int((diffs<0).sum()),
                delta=float(diffs.mean()), ci95=np.quantile(draws,[.025,.975]).tolist())


def compare(dqn, table, days):
    fixed, raw = evaluate(table, days)
    neural, neural_raw = evaluate(dqn, days)
    summary = {'DQN':neural['RL'], 'FQI':fixed['RL'], 'CP-SAT':fixed['CP-SAT']}
    rows = {'DQN':neural_raw['RL'], 'FQI':raw['RL'], 'CP-SAT':raw['CP-SAT']}
    return dict(days=len(days), summary=summary, outcomes=rows,
                paired={k:paired(rows['DQN'],rows[k]) for k in ('FQI','CP-SAT')})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--days', type=Path, default=PROJECT_ROOT/'outputs/rl/v1/days')
    parser.add_argument('--out', type=Path, default=PROJECT_ROOT/'outputs/rl/dqn')
    parser.add_argument('--fresh', type=int, default=200)
    parser.add_argument('--workers', type=int, default=4)
    args = parser.parse_args()
    if not 0<=args.fresh<100000 or not 1<=args.workers<=16:
        parser.error('Invalid fresh day or worker count')
    manifest = json.loads((args.days/'manifest.json').read_text())
    sizes = manifest['sizes']
    if manifest['schema'] != 1 or any(not 1<=v<100000 for v in sizes.values()):
        parser.error('Invalid manifest')
    args.out.mkdir(parents=True, exist_ok=True)
    table = Policy.model_validate_json(MODEL.read_bytes())
    from app.rl.dqn_training import train, torch
    checkpoint, best, history = train(load_days(args.days,'train',sizes['train'],100000),
                                      load_days(args.days,'validation',sizes['validation'],200000))
    raw = json.dumps(checkpoint, allow_nan=False)
    (args.out/'dqn.json').write_text(raw)
    model = DQN(json.loads(raw))
    print('Frozen checkpoint', checkpoint['version'], best, flush=True)
    test = load_days(args.days,'test',sizes['test'],300000)
    report = dict(version=model.version, baseline=table.version, torch=torch.__version__,
                  sizes=sizes, best=best, history=history, test=compare(model,table,test))
    stress = [d for d in test if d['stress']]
    if stress:
        report['stress'] = compare(model,table,stress)
    if args.fresh:
        jobs = [(400000+i,'fresh',manifest['calibration'],i%5==0) for i in range(args.fresh)]
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            fresh = [{k:d[k] for k in ('seed','split','stress','transitions')} for d in pool.map(episode,jobs)]
        (args.out/'fresh.json').write_text(json.dumps(fresh))
        report['fresh'] = compare(model,table,fresh)
    (args.out/'report.json').write_text(json.dumps(report, indent=2, allow_nan=False))
    with (args.out/'comparison.csv').open('w', newline='') as stream:
        writer = None
        for cohort in ('test','stress','fresh'):
            if cohort not in report:
                continue
            print(cohort,report[cohort]['paired'])
            for method, metrics in report[cohort]['summary'].items():
                entry = dict(cohort=cohort, method=method, days=report[cohort]['days'], **metrics)
                for action, count in entry.pop('choices').items():
                    entry[action] = count
                if writer is None:
                    writer = csv.DictWriter(stream,fieldnames=list(entry))
                    writer.writeheader()
                writer.writerow(entry)


if __name__ == '__main__':
    main()
