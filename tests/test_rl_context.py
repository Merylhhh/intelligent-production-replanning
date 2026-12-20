import json
import pytest
from app.rl.context import EXTRA, enrich
from app.rl.dataset import episode
from app.rl.scenarios import calibration
from app.rl.dqn import DQN, MODEL, FEATURES, encode


def test_extra_inputs_use_only_the_decision_history(tmp_path):
    profile = calibration(tmp_path)
    sample = episode((100000, 'train', profile, False))
    original = json.loads(json.dumps(sample))
    result = enrich(sample, profile)
    first = result['transitions'][0]['state']
    assert first['prior_stops_per_hour'] == 0
    assert first['recovery_minute'] == 11 + original['events'][0]['duration']
    assert len(encode(0, first, EXTRA)) == len(FEATURES) + len(EXTRA)
    original['events'][1]['time'] += 1
    original['branches']['EDD']['sensors'] = []
    assert enrich(original, profile)['transitions'][0]['state'] == first
    with pytest.raises(ValueError):
        DQN(json.loads(MODEL.read_bytes()), EXTRA)
