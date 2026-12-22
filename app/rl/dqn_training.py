"""Offline Double DQN. Torch is only required for training."""
from copy import deepcopy
import hashlib
import json
import numpy as np
import torch
from torch import nn

from app.rl.dqn import DQN, encode, FEATURES, HIDDEN, SCALE
from app.rl.selector import METHODS


class Network(nn.Module):
    def __init__(self, inputs, actions=METHODS):
        self.actions = actions
        super().__init__()
        self.register_buffer('mean', inputs.mean(0))
        self.register_buffer('std', inputs.std(0, unbiased=False).clamp_min(.1))
        self.first = nn.Linear(inputs.shape[-1], HIDDEN)
        self.second = nn.Linear(HIDDEN, HIDDEN)
        self.value = nn.Linear(HIDDEN, 1)
        self.advantage = nn.Linear(HIDDEN, len(self.actions))

    def forward(self, x):
        h = self.second(self.first((x-self.mean)/self.std).relu()).relu()
        a = self.advantage(h)
        return self.value(h) + a - a.mean(-1, keepdim=True)

    def export(self, extra=()):
        params = {k:v.tolist() for k, v in self.state_dict().items()}
        identifier = hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()[:12]
        return dict(schema='dueling-v1', version='dqn-'+identifier, features=list(FEATURES + extra),
                    actions=list(self.actions), scale=SCALE, params=params)


def replay(days, split, extra=(), actions=METHODS):
    n = len(actions)
    # Each row holds all outcomes for a common state. Sample complete
    # action groups together to reduce noise from the random second incident.
    x, rewards = [], []
    for day in days:
        if day['split'] != split:
            raise ValueError('Unexpected data split')
        paths = {(r['parent'], r['action']): r for r in day['transitions']}
        if len(paths) != n*(n+1) or len(day['transitions']) != n*(n+1):
            raise ValueError('Incomplete action tree')
        for parent in (None, *actions):
            rows = [paths[parent, a] for a in actions]
            state = rows[0]['state']
            terminal = parent is not None
            if any(r['state'] != state or r['done'] != terminal for r in rows):
                raise ValueError('Inconsistent action tree')
            for r in rows:
                expected = None if terminal else paths[r['action'], actions[0]]['state']
                if r['next_state'] != expected:
                    raise ValueError('Mismatched successor')
            x.append(encode(int(terminal), state, extra))
            rewards.append([r['reward'] for r in rows])
    return (torch.from_numpy(np.stack(x)).reshape(-1,n+1,len(FEATURES + extra)),
            torch.tensor(rewards, dtype=torch.float32).reshape(-1,n+1,n))


@torch.no_grad()
def targets(online, frozen, x, rewards):
    y = rewards / SCALE
    # Gamma = 1. Each first action leads to its own second-stage state.
    successor = x[:, 1:]
    greedy = online(successor).argmax(-1, keepdim=True)
    y[:, 0] += frozen(successor).gather(-1, greedy).squeeze(-1)
    return y


@torch.no_grad()
def score(net, data):
    x, r = data
    actions = net(x).argmax(-1)
    i = torch.arange(len(r))
    a = actions[:, 0]
    b = actions[i, a+1]
    return (r[i, 0, a] + r[i, a+1, b]).double().mean().item()


def train(train_days, validation_days, steps=3000, seeds=(11, 42, 97), *, extra=(), actions=METHODS):
    if {d['seed'] for d in train_days} & {d['seed'] for d in validation_days}:
        raise ValueError('Overlapping train/validation seeds')
    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)
    x, r = replay(train_days, 'train', extra, actions)
    validation = replay(validation_days, 'validation', extra, actions)
    best, history = None, []
    for seed in seeds:
        torch.manual_seed(seed)
        online = Network(x.flatten(0,1), actions)
        frozen = deepcopy(online).requires_grad_(False)
        optimizer = torch.optim.AdamW(online.parameters(), lr=.001)
        for step in range(1, steps+1):
            idx = torch.randint(len(x), (32,))
            y = targets(online, frozen, x[idx], r[idx])
            loss = nn.functional.smooth_l1_loss(online(x[idx]), y)
            optimizer.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(online.parameters(), 5., error_if_nonfinite=True)
            optimizer.step()
            if step % 100 == 0:
                frozen.load_state_dict(online.state_dict())
            if step % 100 == 0 or step == steps:
                entry = dict(seed=seed, step=step, loss=loss.item(), score=score(online, validation))
                history.append(entry)
                if best is None or entry['score'] > best['score']:
                    best, checkpoint = entry, online.export(extra)
                    sample = validation[0].numpy()
                    np.testing.assert_allclose(DQN(checkpoint, extra, actions).scores(sample),
                        online(validation[0]).detach().numpy()*SCALE, atol=.001, rtol=1e-5)
    return checkpoint, best, history
