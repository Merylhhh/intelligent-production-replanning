import json
import pytest
from app.rl.feedback import eligible, reweight
from scripts import refresh_dqn as refresh


def test_sampling_keeps_all_branches_and_excludes_test():
    state = dict(kind='MACHINE_DOWN', duration=120, impact=2)
    days = [dict(seed=i, split='train', transitions=[{'state':state}]) for i in range(8)]
    case = dict(version='v', state=state, excess=4)
    assert reweight(days,[case,case]) == days + days[:2]
    assert reweight(days,[dict(case, excess=0)]) == days + days[:1]
    assert reweight(days,[dict(case, state=dict(state, kind='URGENT_ORDER'))]) == days
    with pytest.raises(ValueError):
        reweight([dict(days[0], split='test')],[case])


def test_release_gate_and_explicit_version(tmp_path, monkeypatch):
    metrics = dict(stability=.7, tardiness=30, on_time=.8, fallbacks=0)
    raw = refresh.MODEL.read_bytes()
    local = tmp_path/'active.json'
    local.write_bytes(raw)
    monkeypatch.setattr(refresh,'MODEL',local)
    model = json.loads(raw)
    model['version'] = 'dqn-test'
    candidate = json.dumps(model).encode()
    (tmp_path/'candidate.json').write_bytes(candidate)
    report = dict(baseline=metrics, candidate=metrics, paired=dict(ci95=[1,2]), stress_delta=0,
                  baseline_hash=refresh.digest(raw), candidate_hash=refresh.digest(candidate))
    assert eligible(report)
    assert not eligible(dict(report, stress_delta=-1))
    assert not eligible(dict(report, candidate=dict(metrics, on_time=.7)))
    path = tmp_path/'report.json'
    path.write_text(json.dumps(dict(report, paired=dict(ci95=[-1,2]))))
    with pytest.raises(ValueError):
        refresh.promote(tmp_path,'dqn-test')
    path.write_text(json.dumps(report))
    with pytest.raises(ValueError):
        refresh.promote(tmp_path,'dqn-wrong')
    assert local.read_bytes()==raw
    refresh.promote(tmp_path,'dqn-test')
    assert local.read_bytes()==candidate and (tmp_path/'previous.json').read_bytes()==raw
    with pytest.raises(ValueError):
        refresh.promote(tmp_path,'dqn-test')


def test_weekly_job_is_opt_in(monkeypatch, tmp_path):
    import time
    calls = []
    def stop(seconds):
        assert seconds == 7 * 86400
        raise KeyboardInterrupt
    monkeypatch.setattr(refresh, 'OUTPUT', tmp_path)
    monkeypatch.setattr(refresh, 'refresh', lambda folder,source: calls.append((folder,source)))
    monkeypatch.setattr(refresh.sys, 'argv', ['refresh_dqn.py','--source','SIMULATION'])
    monkeypatch.setattr(time, 'sleep', stop)
    refresh.main()
    refresh.sys.argv.append('--weekly')
    with pytest.raises(KeyboardInterrupt):
        refresh.main()
    assert calls == [(tmp_path/'SIMULATION','SIMULATION')]*2
