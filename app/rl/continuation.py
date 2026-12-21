"""Serve the second two-decision window independently of first-window checkpoints."""
import json
from pathlib import Path

from app.rl.dqn import DQN
from app.rl.ppo import PPO
from app.rl.selector import Policy

DIRECTORY = Path(__file__).with_name('multi')


def advise(stage, observation):
    if stage not in (2, 3):
        return dict(method=None, dqn=None, ppo=None, reason='Limite de quatre décisions par journée atteinte.')

    def predict(name, loader):
        try:
            raw = json.loads((DIRECTORY/f'{name}.json').read_bytes())
            return loader(raw).advise(stage-2, observation)
        except (OSError, ValueError, TypeError, ArithmeticError, KeyError):
            return None

    policy = predict('policy', Policy.model_validate)
    return {**(policy or dict(method=None, reason='Modèle tabulaire indisponible.')),
            'stage':stage+1, 'observation':observation, 'window':2,
            'dqn':predict('dqn', DQN), 'ppo':predict('ppo', PPO)}
