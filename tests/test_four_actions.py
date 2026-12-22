import json
import pytest

from app.rl.dqn import DQN
from app.rl.ppo import PPO
from app.rl.selector import Policy
from app.rl.workshop import ACTIONS, AUTOMATIC, EXTRA


def test_automatic_agents_use_four_actions_without_changing_manual_models():
    state = dict(kind="MACHINE_DOWN", duration=120, minute=11, late=0, pending=8,
                 running=4, impact=2, urgent_priority=0, workload={m:200 for m in ("M1","M2","M3","M4")})
    state.update(dict.fromkeys(EXTRA, 0))
    for filename, loader, key in [("dqn", DQN, "scores"), ("ppo", PPO, "probabilities")]:
        weights = json.loads((AUTOMATIC / (filename+".json")).read_bytes())
        result = loader(weights, EXTRA, ACTIONS).advise(0, state)
        assert tuple(result[key]) == ACTIONS
        assert result["method"] == max(result[key], key=result[key].get)
        with pytest.raises(ValueError):
            loader(weights, EXTRA)
    table = Policy.model_validate_json((AUTOMATIC / "fqi.json").read_bytes())
    assert table.actions == ACTIONS


def test_checkpoint_can_select_ga():
    raw = json.loads((AUTOMATIC / "dqn.json").read_bytes())
    for name in ("weight", "bias"):
        key = "advantage."+name
        if name == "bias":
            raw["params"][key] = [0, 0, 0, 1]
        else:
            raw["params"][key] = [[0]*64 for _ in ACTIONS]
    model = DQN(raw, EXTRA, ACTIONS)
    state = dict.fromkeys(EXTRA, 0)
    state.update(kind="MACHINE_DOWN", duration=120, minute=11, late=0, pending=8,
                 running=4, impact=2, urgent_priority=0, workload={m:200 for m in ("M1","M2","M3","M4")})
    assert model.advise(0, state)["method"] == "GA"
