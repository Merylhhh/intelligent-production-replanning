"""Signaux synthetiques reproductibles ; aucune acquisition materielle."""
from datetime import datetime,timedelta
from random import Random
from uuid import uuid5,NAMESPACE_URL
from app.schemas.domain import Factory
from app.schemas.telemetry import Reading,SensorSimulation


def generate_readings(factory: Factory, request: SensorSimulation, start: int) -> list[Reading]:
    if request.machine_id not in {m.id for m in factory.machines}:
        raise ValueError('Machine inconnue')
    if start+(request.count-1)*request.interval_minutes>factory.horizon:
        raise ValueError('La sequence depasse l horizon de production')
    origin = datetime.fromisoformat(factory.origin)
    rng = Random(request.seed)
    readings = []
    onset = min(request.count-1,max(request.config.warmup+1,request.count//2))
    for i in range(request.count):
        minute = start+i*request.interval_minutes
        drift = max(0,i-onset+1)*1.5 if request.scenario=='TEMPERATURE_DRIFT' else 0
        stopped = request.scenario=='STOP' and i>=onset
        reading_id = str(uuid5(NAMESPACE_URL,f'{request.machine_id}:{minute}:{request.seed}:{request.scenario}:{request.config.model_dump_json()}'))
        readings.append(Reading(id=reading_id,machine_id=request.machine_id,source='SIMULATED',
            timestamp=origin+timedelta(minutes=minute),time=minute,
            temperature_c=request.config.target_temperature+rng.uniform(-.35,.35)+drift,
            vibration_mm_s=0 if stopped else 2+rng.uniform(-.1,.1),
            current_a=0 if stopped else 8+rng.uniform(-.2,.2),running=not stopped))
    return readings
