"""Read-only NumPy inference for the offline dueling Double DQN."""
from pathlib import Path
import json
from functools import lru_cache

import numpy as np

from app.rl.selector import METHODS

MODEL = Path(__file__).with_name('dqn.json')
EVENTS = ('MACHINE_DOWN', 'MACHINE_DELAY', 'MOLD_UNAVAILABLE', 'URGENT_ORDER')
MACHINES = ('M1', 'M2', 'M3', 'M4')
FIELDS = ('duration', 'minute', 'late', 'pending', 'running', 'impact', 'urgent_priority')
FEATURES = ('stage', *EVENTS, *FIELDS, *MACHINES)
HIDDEN = 64
SCALE = 100.0


def encode(stage, obs, extra=()):
    """Only information available before choosing this decision's solver."""
    if stage not in (0, 1) or obs['kind'] not in EVENTS or set(obs['workload']) != set(MACHINES):
        raise ValueError('Unsupported factory or incident')
    vector = np.asarray([stage, *(obs['kind'] == e for e in EVENTS),
                         *(obs[k] for k in FIELDS), *(obs['workload'][m] for m in MACHINES),
                         *(obs[k] for k in extra)],
                        dtype=np.float32)
    if not np.isfinite(vector).all():
        raise ValueError('Non-finite observation')
    return vector


class DQN:
    def __init__(self, data, extra=(), actions=METHODS):
        self.actions = tuple(actions)
        self.extra = tuple(extra)
        features = FEATURES + self.extra
        if (data['schema'] != 'dueling-v1' or tuple(data['features']) != features
                or tuple(data['actions']) != self.actions or data['scale'] != SCALE):
            raise ValueError('Incompatible DQN checkpoint')
        self.version = data['version']
        shapes = {'mean': (len(features),), 'std': (len(features),)}
        for name, n, m in [('first', len(features), HIDDEN), ('second', HIDDEN, HIDDEN),
                           ('value', HIDDEN, 1), ('advantage', HIDDEN, len(self.actions))]:
            shapes[name+'.weight'] = (m, n)
            shapes[name+'.bias'] = (m,)
        self.params = {}
        for k, shape in shapes.items():
            a = np.asarray(data['params'][k], dtype=np.float32)
            if a.shape != shape or not np.isfinite(a).all():
                raise ValueError('Invalid DQN parameter '+k)
            self.params[k] = a
        if (self.params['std'] <= 0).any():
            raise ValueError('Invalid DQN scaling')

    def scores(self, x):
        p = self.params

        def linear(name, a):
            return a @ p[name+'.weight'].T + p[name+'.bias']

        with np.errstate(over='raise', invalid='raise'):
            h = (x-p['mean']) / p['std']
            for layer in ('first', 'second'):
                h = np.maximum(0, linear(layer, h))
            advantage = linear('advantage', h)
            return SCALE * (linear('value', h) + advantage - advantage.mean(axis=-1, keepdims=True))

    def advise(self, stage, obs):
        q = self.scores(encode(stage, obs, self.extra))
        return dict(method=self.actions[int(q.argmax())], scores=dict(zip(self.actions, q.tolist())),
                    version=self.version, fallback=False)


@lru_cache(maxsize=1)
def _load(raw):
    return DQN(json.loads(raw))


def shadow(stage, obs):
    if stage not in (0, 1) or (stage == 0 and obs.get('kind') != 'MACHINE_DOWN'):
        return None
    try:
        return _load(MODEL.read_bytes()).advise(stage, obs)
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError):
        return None
