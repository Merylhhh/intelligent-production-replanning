import json
import numpy as np
import pytest

from app.rl import dqn
from app.rl.selector import METHODS
from scripts.train_dqn import paired


def observation():
    return dict(kind='MACHINE_DOWN', duration=120, minute=11, late=0, pending=8,
                running=4, impact=2, urgent_priority=0, workload={m:200 for m in dqn.MACHINES})


def test_checkpoint_inference_and_boundaries(tmp_path, monkeypatch):
    obs = observation()
    choice = dqn.shadow(0, obs)
    assert choice['method'] == max(choice['scores'], key=choice['scores'].get)
    assert set(choice['scores']) == set(METHODS)
    assert choice == dqn.shadow(0, dict(obs, reward=99, fault_label='arret', next_state='ignored'))
    assert dqn.shadow(0, dict(obs, kind='URGENT_ORDER')) is None
    assert dqn.shadow(2, obs) is None
    assert dqn.shadow(1, dict(obs, workload={})) is None
    model = json.loads(dqn.MODEL.read_text())
    monkeypatch.setattr(dqn,'MODEL',tmp_path/'model.json')
    assert dqn.shadow(0, obs) is None
    model['params']['std'][0] = 0
    dqn.MODEL.write_text(json.dumps(model))
    assert dqn.shadow(0, obs) is None


def test_paired_days():
    a = [dict(seed=i,score=i) for i in range(3)]
    b = [dict(seed=i,score=1) for i in range(3)]
    result = paired(a,b)
    assert result['delta']==0 and result['wins']==result['ties']==result['losses']==1
    with pytest.raises(ValueError):
        paired(a, b[::-1])


def test_double_target_uses_online_choice_and_frozen_value():
    torch = pytest.importorskip('torch')
    from app.rl.dqn_training import targets
    x = torch.zeros((2,4,16))
    r = torch.full((2,4,3), -100.)
    online = lambda s: torch.tensor([1.,4.,0.]).expand(2,3,3)
    frozen = lambda s: torch.tensor([7.,2.,5.]).expand(2,3,3)
    result = targets(online, frozen, x, r)
    assert (result[:,0] == 1).all() and (result[:,1:] == -1).all()


def test_training_split_and_portable_inference():
    torch = pytest.importorskip('torch')
    from app.rl.dqn_training import train, Network
    with pytest.raises(ValueError):
        train([{'seed':3}], [{'seed':3}])
    with pytest.raises(ValueError):
        train([{'seed':1,'split':'test'}], [{'seed':2}])
    x = torch.randn(10,len(dqn.FEATURES))
    net = Network(x)
    exported = dqn.DQN(net.export())
    np.testing.assert_allclose(exported.scores(x.numpy()),net(x).detach().numpy()*100,atol=.0001)
