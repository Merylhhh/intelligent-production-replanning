"""EWMA univarie avec limites transitoires et hysteresis d'alerte explicites.

Reference : NIST/SEMATECH, e-Handbook, section 6.3.2.4.
La cible et sigma sont configures, pas estimes sur les anomalies du lot courant.
"""
from dataclasses import dataclass
from math import sqrt
from app.schemas.telemetry import MonitorConfig,Reading


@dataclass(frozen=True)
class Evaluation:
    state: dict
    analysis: dict
    alerts: list[dict]


def evaluate(reading: Reading, config: MonitorConfig, previous: dict | None = None) -> Evaluation:
    state = dict(previous or {})
    n = state.get('n',0)+1
    value = config.alpha*reading.temperature_c+(1-config.alpha)*state.get('ewma',config.target_temperature)
    spread = config.limit_sigma*config.baseline_sigma*sqrt(
        config.alpha/(2-config.alpha)*(1-(1-config.alpha)**(2*n)))
    lower,upper = config.target_temperature-spread,config.target_temperature+spread
    outside = value<lower or value>upper
    count = state.get('outside_count',0)+1 if outside and n>config.warmup else 0
    confirmed = count>=config.consecutive
    alerts = []
    def alert(kind: str,severity: str,description: str,action: str,evidence: dict):
        alerts.append(dict(type=kind,resource_id=reading.machine_id,time=reading.time,
            date=reading.timestamp.isoformat(),severity=severity,description=description,
            recommended_action=action,detector='EWMA' if kind=='EWMA_TEMPERATURE' else 'RULE',
            source=reading.source,reading_id=reading.id,evidence=evidence))
    if confirmed and not state.get('ewma_active',False):
        alert('EWMA_TEMPERATURE','MEDIUM',
              f'Derive thermique : EWMA={value:.2f} C hors [{lower:.2f}, {upper:.2f}] pendant {count} mesures.',
              'Examiner la derive ; confirmer un arret preventif avant replanification.',
              dict(ewma=value,lower=lower,upper=upper,n=n,consecutive=count,alpha=config.alpha,
                   target=config.target_temperature,baseline_sigma=config.baseline_sigma))
    if reading.running is False and not state.get('stopped',False):
        alert('SENSOR_STOP','HIGH','Arret signale par une mesure '+reading.source.lower()+'.',
              'Verifier les operations impactees et declarer une indisponibilite estimee.',
              dict(running=False,current_a=reading.current_a,assumed_stop_minutes=config.stop_minutes))
    hot = reading.temperature_c>=config.temperature_limit
    if hot and not state.get('hot',False):
        alert('SENSOR_TEMPERATURE','HIGH',f'Temperature {reading.temperature_c:.2f} C >= seuil {config.temperature_limit:.2f} C.',
              'Inspection et confirmation humaine avant un arret preventif.',
              dict(temperature_c=reading.temperature_c,threshold=config.temperature_limit))
    # Rearm only after returning within the control limits, not on a single unconfirmed point.
    active = (state.get('ewma_active',False) or confirmed) if outside else False
    state.update(n=n,ewma=value,outside_count=count,ewma_active=active,hot=hot)
    if reading.running is not None:
        state['stopped'] = not reading.running
    analysis = dict(ewma=value,lower=lower,upper=upper,n=n,warmup=n<=config.warmup,
                    outside=outside,confirmed=confirmed,baseline='CONFIGURED_REFERENCE')
    return Evaluation(state,analysis,alerts)
