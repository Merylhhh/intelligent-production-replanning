"""Read-only outage assessment and comparison of two validated replans."""
from dataclasses import dataclass
from hashlib import sha256
import json
from statistics import median_high

from app.kpis.metrics import calculate
from app.monitoring.policy import assess, proposed_event
from app.schemas.domain import Factory, Plan, SolveRequest
from app.schemas.telemetry import MonitorConfig
from app.services.event_service import apply_event
from app.services.scheduling_service import generate


@dataclass(frozen=True)
class StopWindow:
    start: int
    last_stopped: int
    first_restart: int | None
    historical: tuple[int, ...] = ()

    def resolve(self, configured: int, horizon: int, requested: int | None) -> dict:
        # Minutes are half-open. A negative signal at t covers at least [t,t+1).
        minimum = self.last_stopped - self.start + 1
        maximum = (self.first_restart if self.first_restart is not None else horizon) - self.start
        if requested is not None and not minimum <= requested <= maximum:
            raise ValueError("Durée incompatible avec les mesures ou l’horizon de production.")
        comparable = [d for d in self.historical if d >= minimum]
        if self.first_restart is not None:
            suggested = maximum
            basis = 'RESTART'
        elif len(comparable) >= 3:
            suggested = median_high(comparable)
            basis = 'HISTORY'
        else:
            suggested = max(configured, minimum)
            basis = 'ESTIMATE'
        duration = requested if requested is not None else suggested
        if duration != suggested:
            basis = 'PLANNER'
        return dict(start=self.start, last_stopped=self.last_stopped, first_restart=self.first_restart,
                    minimum_minutes=minimum, maximum_minutes=maximum, configured_minutes=configured,
                    history_count=len(comparable), suggested_minutes=suggested,
                    duration_minutes=duration, end=self.start + duration, basis=basis)


def review_policy(alert_id: str, alert: dict, window: StopWindow, factory: Factory,
                  plan: Plan | None, plan_id: str | None, stale: bool, requested: int | None) -> dict:
    config = MonitorConfig.model_validate(alert['monitor_config'])
    evidence = window.resolve(config.stop_minutes, factory.horizon, requested)
    policy = assess(alert, factory, plan, config, reference_stale=stale,
                    stop_duration=evidence['duration_minutes'])
    # Bind the confirmation to the exact evidence, plan, revision and duration displayed.
    evidence.update(revision=factory.revision, plan_id=plan_id)
    snapshot = json.dumps([alert_id, evidence], sort_keys=True).encode()
    evidence['review_id'] = sha256(snapshot).hexdigest()
    assumption = {
        'RESTART': 'Durée entre le signal d’arrêt et le premier signal de reprise.',
        'HISTORY': 'Médiane supérieure des arrêts confirmés comparables avec reprise observée.',
        'ESTIMATE': 'Durée estimée en l’absence de reprise observée.',
        'PLANNER': 'Durée saisie par le planificateur dans les limites des mesures disponibles.',
    }[evidence['basis']]
    return {**policy, 'stop_review': evidence, 'assumption': assumption,
            'requires_confirmation': True, 'automatic_allowed': False}


def compare_impact(factory: Factory, plan: Plan | None, policy: dict) -> list[dict]:
    if plan is None or policy['status'] != 'READY':
        return []
    updated, _ = apply_event(factory, proposed_event(policy), plan)
    comparisons = []
    for method in ('EDD', 'ATC'):
        candidate = generate(updated, SolveRequest(method=method), plan)
        valid = candidate.status in ('FEASIBLE', 'OPTIMAL')
        comparisons.append(dict(method=method, status=candidate.status,
                                kpis=calculate(updated, candidate, plan) if valid else None))
    return comparisons
