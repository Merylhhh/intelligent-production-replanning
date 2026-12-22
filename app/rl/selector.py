"""Policy inputs are restricted to the confirmed event and pre-decision schedule."""
import json
from pathlib import Path
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

METHODS = ('EDD', 'ATC', 'CP-SAT')
MODEL = Path(__file__).with_name('policy.json')


def observe(factory, plan, event):
    deadlines = {o.id: o.deadline for o in factory.orders}
    live = [t for t in plan.tasks if t.end > event.time]
    impacted = [t for t in live if event.resource_id in (t.machine_id, t.mold_id)
                and t.start < event.time + event.duration]
    return dict(kind=event.type.value, duration=event.duration, minute=event.time,
                late=sum(t.end > deadlines[t.order_id] for t in plan.tasks),
                pending=sum(t.start >= event.time for t in live),
                running=sum(t.start < event.time for t in live),
                impact=len(impacted), urgent_priority=event.order.priority if event.order else 0,
                workload={m.id: sum(t.end-max(t.start, event.time) for t in live
                                    if t.machine_id == m.id) for m in factory.machines})


def key(obs, detailed):
    base = f"{obs['kind']}|long={int(obs['duration'] >= 60)}|late={int(obs['late'] > 0)}"
    return base + f"|impact={min(2, obs['impact'])}" if detailed else base


class Policy(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra='forbid')
    version: str
    actions: tuple[str, ...] = METHODS
    detailed: bool
    tables: list[dict[str, dict[str, float]]] = Field(min_length=2, max_length=2)
    support: list[dict[str, int]] = Field(min_length=2, max_length=2)

    @model_validator(mode='after')
    def compatible(self):
        if self.actions not in (METHODS, (*METHODS, 'GA')):
            raise ValueError('Unsupported actions')
        if not self.version.startswith('ipr-q1-'):
            raise ValueError('Unknown model schema')
        for table, counts in zip(self.tables, self.support):
            if not table or table.keys() != counts.keys():
                raise ValueError('Incomplete state coverage')
            if any(set(q) != set(self.actions) or counts[k] < 1 for k, q in table.items()):
                raise ValueError('Invalid action table')
        return self

    def advise(self, stage, obs):
        if stage not in (0, 1):
            return dict(method=None, reason='Hors des deux décisions entraînées.')
        state = key(obs, self.detailed)
        q = self.tables[stage].get(state)
        return dict(version=self.version, stage=stage+1, state=state, observation=obs,
                    method=max(self.actions, key=q.get) if q else 'EDD', fallback=not q,
                    support=self.support[stage].get(state, 0), scores=q or {},
                    reason='Meilleur score attendu' if q else 'État inconnu, repli EDD')


def recommend(stage, factory, plan, event):
    try:
        model = Policy.model_validate_json(MODEL.read_bytes())
    except (OSError, ValidationError):
        return dict(method=None, reason='Modèle absent ou incompatible. Choix manuel.')
    return model.advise(stage, observe(factory, plan, event))
