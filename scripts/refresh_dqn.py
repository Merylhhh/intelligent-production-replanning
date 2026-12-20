"""Weekly offline job. Evaluate a candidate and require separate explicit approval."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import date
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.database.database import session_factory
from app.rl.dataset import episode
from app.rl.dqn import DQN, MODEL
from app.rl.feedback import cases, eligible, reweight
from app.rl.training import evaluate
from scripts.train_dqn import load_days, paired

OUTPUT = ROOT/'outputs/rl/refresh'


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def benchmark(active, candidate, days):
    before, a = evaluate(active, days)
    after, b = evaluate(candidate, days)
    stress = [y['score']-x['score'] for day,x,y in zip(days,a['RL'],b['RL']) if day['stress']]
    return dict(baseline=before['RL'], candidate=after['RL'], cp_sat=after['CP-SAT'],
                paired=paired(b['RL'], a['RL']), stress_delta=sum(stress)/len(stress))


def promote(folder, version):
    report = json.loads((folder/'report.json').read_bytes())
    raw = (folder/'candidate.json').read_bytes()
    candidate = DQN(json.loads(raw))
    current = MODEL.read_bytes()
    if (version != candidate.version or digest(raw) != report['candidate_hash']
            or digest(current) != report['baseline_hash'] or not eligible(report)):
        raise ValueError('Version, référence ou critères de promotion invalides.')
    (folder/'previous.json').write_bytes(current)
    staged = MODEL.with_suffix('.json.new')
    staged.write_bytes(raw)
    staged.replace(MODEL)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', choices=['SIMULATION','PRODUCTION'], required=True)
    schedule = parser.add_mutually_exclusive_group()
    schedule.add_argument('--approve', metavar='VERSION')
    schedule.add_argument('--weekly', action='store_true', help='Run now and every seven days until stopped')
    args = parser.parse_args()
    folder = OUTPUT/args.source
    if args.approve:
        promote(folder, args.approve)
        print('Promoted', args.approve)
        return
    if args.weekly:
        from time import sleep
        while True:
            refresh(folder, args.source)
            sleep(7 * 86400)
    else:
        refresh(folder, args.source)


def refresh(folder, source):
    with session_factory()() as db:
        records = list(cases(db, source))
    if not records:
        print('No completed decisions. No model change.')
        return
    raw = MODEL.read_bytes()
    fingerprint = digest(json.dumps(records, sort_keys=True).encode())
    report_file = folder/'report.json'
    if report_file.exists():
        last = json.loads(report_file.read_bytes())
        if fingerprint == last['history_hash'] and digest(raw) == last['baseline_hash']:
            print('No new outcomes.')
            return
    from app.rl.dqn_training import train
    data = ROOT/'outputs/rl/v1/days'
    manifest = json.loads((data/'manifest.json').read_bytes())
    sizes = manifest['sizes']
    training = load_days(data, 'train', sizes['train'], 100000)
    validation = load_days(data, 'validation', sizes['validation'], 200000)
    weighted = reweight(training, records)
    if len(weighted) == len(training):
        print('No matching training scenarios.')
        return
    model, best, _ = train(weighted, validation)
    candidate = json.dumps(model, allow_nan=False).encode()
    offset = 1000000 + (date.today().toordinal() // 7)*200
    jobs = [(offset+i, 'test', manifest['calibration'], i%5 == 0) for i in range(200)]
    with ProcessPoolExecutor(max_workers=4) as pool:
        days = list(pool.map(episode, jobs))
    result = benchmark(DQN(json.loads(raw)), DQN(model), days)
    result.update(validation=best, eligible=eligible(result), source=source, cases=len(records),
                  extra_days=len(weighted)-len(training), first_seed=offset, version=model['version'],
                  candidate_hash=digest(candidate), baseline_hash=digest(raw), history_hash=fingerprint)
    folder.mkdir(exist_ok=True, parents=True)
    (folder/'candidate.json').write_bytes(candidate)
    report_file.write_text(json.dumps(result, indent=2, allow_nan=False))
    print(result)


if __name__ == '__main__':
    main()
