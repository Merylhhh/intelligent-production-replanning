"""Portable categorical PPO actor. No training or exploration in FastAPI."""
from functools import lru_cache
import json
from pathlib import Path

import numpy as np
from app.rl.dqn import FEATURES, HIDDEN, encode
from app.rl.selector import METHODS

MODEL = Path(__file__).with_name('ppo.json')


class PPO:
    def __init__(self, data, extra=(), actions=METHODS):
        self.actions = tuple(actions)
        self.extra = tuple(extra)
        features = FEATURES + self.extra
        if (data['schema'] != 'ppo-v1' or tuple(data['features']) != features
                or tuple(data['actions']) != self.actions):
            raise ValueError('Incompatible PPO model')
        self.version = data['version']
        shapes = {'mean': (len(features),), 'std': (len(features),)}
        widths = (len(features), HIDDEN, HIDDEN, len(self.actions))
        for i, (a, b) in enumerate(zip(widths, widths[1:])):
            shapes[f'actor.{2*i}.weight'] = (b,a)
            shapes[f'actor.{2*i}.bias'] = (b,)
        self.params = {}
        for key, shape in shapes.items():
            value = np.asarray(data['params'][key], dtype=np.float32)
            if value.shape != shape or not np.isfinite(value).all():
                raise ValueError('Invalid PPO weight')
            self.params[key] = value
        if (self.params['std'] <= 0).any():
            raise ValueError('Invalid normalization')

    def probabilities(self, x):
        p = self.params
        with np.errstate(over='raise', invalid='raise', divide='raise'):
            h = (x-p['mean'])/p['std']
            for i in (0,2,4):
                h = h @ p[f'actor.{i}.weight'].T + p[f'actor.{i}.bias']
                if i != 4:
                    h = np.tanh(h)
            weights = np.exp(h-h.max(axis=-1, keepdims=True))
            return weights/weights.sum(axis=-1, keepdims=True)

    def advise(self, stage, obs):
        p = self.probabilities(encode(stage, obs, self.extra))
        return dict(method=self.actions[int(p.argmax())], probabilities=dict(zip(self.actions, p.tolist())),
                    version=self.version, fallback=False)


@lru_cache(maxsize=1)
def _load(raw):
    return PPO(json.loads(raw))


def shadow(stage, obs):
    if stage not in (0,1) or (stage == 0 and obs.get('kind') != 'MACHINE_DOWN'):
        return None
    try:
        return _load(MODEL.read_bytes()).advise(stage, obs)
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError):
        return None
