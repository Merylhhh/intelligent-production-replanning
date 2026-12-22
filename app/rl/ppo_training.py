"""On-policy clipped PPO on precomputed, complete two-step simulator trees."""
import hashlib
import json
import numpy as np
import torch
from torch import nn
from torch.distributions import Categorical

from app.rl.dqn import FEATURES, HIDDEN, SCALE
from app.rl.dqn_training import replay
from app.rl.ppo import PPO
from app.rl.selector import METHODS


def network(outputs, width=len(FEATURES)):
    return nn.Sequential(nn.Linear(width, HIDDEN), nn.Tanh(),
                         nn.Linear(HIDDEN, HIDDEN), nn.Tanh(), nn.Linear(HIDDEN, outputs))


class Agent(nn.Module):
    def __init__(self, inputs, extra=(), actions=METHODS):
        self.extra, self.actions = extra, actions
        super().__init__()
        self.register_buffer('mean', inputs.mean(0))
        self.register_buffer('std', inputs.std(0, unbiased=False).clamp_min(.1))
        self.actor = network(len(actions), inputs.shape[-1])
        self.critic = network(1, inputs.shape[-1])
        nn.init.orthogonal_(self.actor[-1].weight, gain=.01)
        nn.init.zeros_(self.actor[-1].bias)

    def forward(self, x):
        h = (x-self.mean)/self.std
        return Categorical(logits=self.actor(h)), self.critic(h).squeeze(-1)

    def export(self):
        params = {k:v.tolist() for k,v in self.state_dict().items() if not k.startswith('critic.')}
        digest = hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()[:12]
        return dict(schema='ppo-v1', version='ppo-'+digest, params=params,
                    features=list(FEATURES+self.extra), actions=list(self.actions))


@torch.no_grad()
def rollout(agent, x, rewards, greedy=False):
    # Select a branch before revealing that branch's successor. No other
    # action outcomes enter the update. Full returns correspond to gamma=lambda=1.
    idx = torch.arange(len(x))
    parent = torch.zeros_like(idx)
    states, actions, logp, values, gains = [], [], [], [], []
    for _ in range(2):
        state = x[idx, parent]
        dist, value = agent(state)
        action = dist.probs.argmax(-1) if greedy else dist.sample()
        states.append(state)
        actions.append(action)
        logp.append(dist.log_prob(action))
        values.append(value)
        gains.append(rewards[idx, parent, action])
        parent = action+1
    returns = torch.cat((gains[0]+gains[1], gains[1]))
    return torch.cat(states), torch.cat(actions), torch.cat(logp), torch.cat(values), returns


def clipped_loss(ratio, advantage):
    return -torch.minimum(ratio*advantage, ratio.clamp(.8,1.2)*advantage).mean()


def train(train_days, validation_days, updates=250, seeds=(11,42,97), *, extra=(), actions=METHODS):
    if {d['seed'] for d in train_days} & {d['seed'] for d in validation_days}:
        raise ValueError('Overlapping splits')
    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)
    x, r = replay(train_days, 'train', extra, actions)
    val = replay(validation_days, 'validation', extra, actions)
    best, history = None, []
    for seed in seeds:
        torch.manual_seed(seed)
        agent = Agent(x.flatten(0,1), extra, actions)
        optimizer = torch.optim.Adam(agent.parameters(), lr=.0005, eps=1e-5)
        for step in range(1, updates+1):
            ids = torch.randint(len(x), (512,))
            states, sampled_actions, old_log, values, returns = rollout(agent, x[ids], r[ids])
            targets = returns/SCALE
            adv = targets-values
            adv = (adv-adv.mean())/(adv.std()+1e-8)
            for _ in range(4):
                for batch in torch.randperm(len(states)).split(256):
                    dist, value = agent(states[batch])
                    ratio = (dist.log_prob(sampled_actions[batch])-old_log[batch]).exp()
                    loss = (clipped_loss(ratio, adv[batch]) + .5*(targets[batch]-value).square().mean()
                            - .01*dist.entropy().mean())
                    optimizer.zero_grad()
                    loss.backward()
                    nn.utils.clip_grad_norm_(agent.parameters(), .5, error_if_nonfinite=True)
                    optimizer.step()
            if step%10 == 0 or step==updates:
                gains = rollout(agent, *val, greedy=True)[-1][:len(validation_days)]
                entry = dict(seed=seed, update=step, validation_score=gains.double().mean().item())
                history.append(entry)
                if best is None or entry['validation_score'] > best['validation_score']:
                    best, checkpoint = entry, agent.export()
                    with torch.no_grad():
                        np.testing.assert_allclose(PPO(checkpoint, extra, actions).probabilities(val[0].numpy()),
                            agent(val[0])[0].probs.numpy(), atol=1e-5)
    return checkpoint, best, history
