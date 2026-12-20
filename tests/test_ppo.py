import json
import numpy as np
import pytest
from app.rl import ppo
from app.rl.selector import METHODS


def test_portable_actor_and_scope(tmp_path, monkeypatch):
    obs = dict(kind='MACHINE_DOWN', duration=120, minute=11, late=0, pending=8,
               running=4, impact=2, urgent_priority=0, workload={f'M{i}':200 for i in range(1,5)})
    advice = ppo.shadow(0, obs)
    assert set(advice['probabilities']) == set(METHODS)
    assert sum(advice['probabilities'].values()) == pytest.approx(1)
    assert advice['method'] == max(METHODS, key=advice['probabilities'].get)
    assert advice == ppo.shadow(0, dict(obs, reward=42, fault_label='future'))
    assert ppo.shadow(2, obs) is None
    assert ppo.shadow(0, dict(obs, kind='URGENT_ORDER')) is None
    data = json.loads(ppo.MODEL.read_text())
    monkeypatch.setattr(ppo,'MODEL',tmp_path/'missing.json')
    assert ppo.shadow(0, obs) is None
    data['params']['std'][0] = 0
    ppo.MODEL.write_text(json.dumps(data))
    assert ppo.shadow(0, obs) is None


def test_clipped_objective_and_split_guard():
    torch = pytest.importorskip('torch')
    from app.rl.ppo_training import clipped_loss, train
    assert clipped_loss(torch.tensor([1.5,.5]),torch.tensor([1.,-1.])).item() == pytest.approx(-.2)
    with pytest.raises(ValueError):
        train([dict(seed=7)], [dict(seed=7)])


def test_rollout_follows_sampled_branch_and_correct_returns():
    torch = pytest.importorskip('torch')
    from app.rl.ppo_training import Agent, rollout
    x = torch.randn(30,4,len(ppo.FEATURES))
    r = torch.arange(30*4*3).reshape(30,4,3).float()
    agent = Agent(x.flatten(0,1))
    states, actions, _, _, ret = rollout(agent,x,r)
    a,b = actions.chunk(2)
    i = torch.arange(len(x))
    assert torch.equal(states[30:], x[i,a+1])
    assert torch.equal(ret[30:], r[i,a+1,b])
    assert torch.equal(ret[:30], r[i,0,a]+ret[30:])
    np.testing.assert_allclose(ppo.PPO(agent.export()).probabilities(x.numpy()),
                               agent(x)[0].probs.detach().numpy(), atol=1e-6)
