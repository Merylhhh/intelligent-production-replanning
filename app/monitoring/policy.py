"""Une anomalie statistique n'est pas une panne ; la politique explique chaque decision."""
from app.schemas.domain import Factory,Plan,EventInput
from app.schemas.telemetry import MonitorConfig


def assess(alert: dict, factory: Factory, plan: Plan | None, config: MonitorConfig,
           *, reference_stale: bool, stop_duration: int | None = None) -> dict:
    kind = alert['type']
    stopped = kind=='SENSOR_STOP'
    duration = config.stop_minutes if stopped else config.precaution_minutes
    if stopped and stop_duration is not None:
        if stop_duration < 1:
            raise ValueError('Durée d’arrêt invalide.')
        duration = stop_duration
    event_type = 'MACHINE_DOWN' if stopped else 'MACHINE_DELAY'
    start = alert['time']
    impacted = [t.operation_id for t in plan.tasks if t.machine_id==alert['resource_id']
                and t.start<start+duration and t.end>start] if plan else []
    base = dict(event_type=event_type,duration=duration,time=start,resource_id=alert['resource_id'],
                affected_operations=impacted,requires_replanning=bool(impacted),
                requires_confirmation=not stopped,automatic_allowed=False,
                assumption='Duree estimee par une politique synthetique, non mesuree par un capteur.')
    if stopped and any(b.resource_type == 'machine' and b.resource_id == alert['resource_id']
                       and b.start <= start < b.end
                       and (alert.get('source') != 'WOKWI' or b.end >= start+duration)
                       for b in factory.blocks):
        return dict(base,status='ALREADY_COVERED',requires_confirmation=False,
                    reason='Cet arret est deja couvert par une indisponibilite machine enregistree.')
    if start<factory.now:
        return dict(base,status='HISTORICAL',reason='Mesure anterieure a l horloge appliquee : evenement antidate interdit.')
    if start+duration>factory.horizon:
        return dict(base,status='OUTSIDE_HORIZON',reason='L arret estime depasserait l horizon ; reviser la duree.')
    if reference_stale:
        return dict(base,status='DEFERRED',reason='Une perturbation attend deja une reference validee ; recalculer puis accepter avant un nouvel evenement.')
    if plan is None:
        return dict(base,status='REVIEW_REQUIRED',reason='Aucune reference appliquee ; evenement possible apres confirmation, puis generation initiale.')
    if not impacted:
        return dict(base,status='NO_IMPACT',reason='Aucune operation ne croise l indisponibilite estimee ; pas de replanification automatique.')
    if not stopped:
        return dict(base,status='REVIEW_REQUIRED',reason='Derive ou seuil thermique : risque, pas preuve de panne. Confirmer humainement l arret preventif.')
    return {**base,'status':'READY','automatic_allowed':True,
            'reason':f'Arret signale et {len(impacted)} operation(s) impactee(s) ; replanification justifiee.'}


def proposed_event(policy: dict) -> EventInput:
    return EventInput(type=policy['event_type'],resource_id=policy['resource_id'],
                      time=policy['time'],duration=policy['duration'])
