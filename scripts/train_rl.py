"""Generate, fit, evaluate and export a local policy without touching the running application."""
import argparse
import csv
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import PROJECT_ROOT
from app.rl.dataset import build
from app.rl.scenarios import calibration
from app.rl.training import fit, evaluate


def sensor_rows(day):
    """The second decision has one distinct snapshot per first-stage action."""
    for parent, snap in [('initial', day), *day['branches'].items()]:
        event = day['events'][int(parent != 'initial')]
        for p in snap['sensors']:
            x, y, z = p['acceleration_m_s2']
            yield [day['split'], day['seed'], parent, day['source'], event['time'],
                   event['type'], event['resource_id'], event['duration'], p['machine_id'],
                   p['phase'], p['temperature_c'], p['running'], x, y, z, p['current_a'],
                   p['vibration_mm_s'], p['cycle_time_s'], p['produced_quantity']]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=PROJECT_ROOT/'outputs/rl/v1')
    parser.add_argument('--from-days', action='store_true',
                        help='Refit from existing days and their manifest without regenerating data')
    for split, n in [('train',1000), ('validation',200), ('test',200), ('workers',5)]:
        parser.add_argument('--'+split, type=int, default=n)
    args = parser.parse_args()
    sizes = {k:getattr(args,k) for k in ('train','validation','test')}
    if not 1 <= args.workers <= 16 or not all(1 <= n < 100000 for n in sizes.values()):
        parser.error('Use 1-16 workers and 1-99999 days per split.')
    out = args.output
    days = out/'days'
    if args.from_days:
        manifest = json.loads((days/'manifest.json').read_text())
        if manifest['schema'] != 1 or set(manifest['sizes']) != set(sizes):
            parser.error('Incompatible day manifest')
        sizes = manifest['sizes']
    else:
        build(days, calibration(), sizes, args.workers)
    splits = {k:[] for k in sizes}
    with ((out/'transitions.csv').open('w', newline='', encoding='utf-8') as stream,
          (out/'sensors.csv').open('w', newline='', encoding='utf-8') as sensors):
        readings = csv.writer(sensors)
        readings.writerow(['split','seed','parent','source','minute','event','resource','duration',
                           'machine_id','phase','temperature_c','running','ax_m_s2','ay_m_s2','az_m_s2',
                           'current_a','vibration_mm_s','cycle_time_s','produced_quantity'])
        writer = csv.writer(stream)
        writer.writerow(['split','seed','stress','parent','state','action','reward','next_state','done','kpis'])
        for j, (split, size) in enumerate(sizes.items(),1):
            for i in range(size):
                seed = j*100000+i
                day = json.loads((days/f'{seed}.json').read_text())
                if (day['seed'], day['split']) != (seed, split):
                    raise ValueError('Day/split mismatch')
                readings.writerows(sensor_rows(day))
                for t in day['transitions']:
                    writer.writerow([split,seed,day['stress'],t['parent'],json.dumps(t['state']),t['action'],
                                     t['reward'],json.dumps(t['next_state']),t['done'],json.dumps(t['kpis'])])
                splits[split].append({k:day[k] for k in ('split','seed','transitions','stress')})
    candidates = [fit(splits['train'], detailed) for detailed in (False, True)]
    validation = [evaluate(m, splits['validation'])[0] for m in candidates]
    best = max(range(2), key=lambda i:validation[i]['RL']['score'])
    policy = candidates[best]
    test, results = evaluate(policy, splits['test'])
    report = dict(version=policy.version, sizes=sizes, validation=validation, detailed=policy.detailed,
                  test=test, stress=evaluate(policy,[d for d in splits['test'] if d['stress']])[0],
                  outcomes=results)
    (out/'policy.json').write_text(policy.model_dump_json(indent=2))
    (out/'report.json').write_text(json.dumps(report, indent=2))
    print(policy.version, policy.detailed, json.dumps(test, indent=2))


if __name__ == '__main__':
    main()
