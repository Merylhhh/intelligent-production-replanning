"""Synthetic, bounded sensor-input replay from an accepted factory-plan snapshot.

The model is illustrative and must not be interpreted as physical measurement.
It does not mutate the factory, advance its clock, or apply a plan.
"""
import json
from dataclasses import dataclass

from app.optimizer.resources import blocked
from app.schemas.domain import Factory, Plan

MACHINES = ('M1', 'M2', 'M3', 'M4')


@dataclass(frozen=True)
class InputPoint:
    minute: int
    machine_id: str
    activity: str
    operation_id: str | None
    temperature_c: float
    acceleration_x_g: float
    running: bool | None


def contains(windows, minute):
    return any(start <= minute < end for start, end in windows)


def activity_at(factory: Factory, plan: Plan, machine_id: str, minute: int):
    """Determine activity from the snapshot, not the real machine or wall clock."""
    machine = next(m for m in factory.machines if m.id == machine_id)
    machine_blocks = [(b.start, b.end) for b in factory.blocks
                      if b.resource_type == 'machine' and b.resource_id == machine_id]
    if contains(machine_blocks, minute) or (machine.state == 'DOWN' and not machine_blocks and minute >= factory.now):
        return 'DOWN', None
    if not contains([(w.start, w.end) for w in machine.calendar], minute):
        return 'CLOSED', None
    task = next((t for t in plan.tasks if t.machine_id == machine_id and t.start <= minute < t.end), None)
    if task is None:
        return 'IDLE', None
    if contains([(w.start, w.end) for w in task.pauses], minute) or contains(blocked(factory, 'mold', task.mold_id), minute):
        return 'PAUSED', task.operation_id
    return 'PRODUCING', task.operation_id


def replay(factory: Factory, plan: Plan, start: int, count: int, baselines: dict[str, float] | None = None):
    if not factory.synthetic:
        raise ValueError('Le replay Wokwi public accepte uniquement une usine synthetique.')
    if plan.status not in ('FEASIBLE', 'OPTIMAL'):
        raise ValueError('Un planning exploitable est requis.')
    if not set(MACHINES) <= {m.id for m in factory.machines}:
        raise ValueError('Le circuit Wokwi requiert les machines M1, M2, M3 et M4.')
    if start < factory.now or count < 1 or start + count - 1 > factory.horizon:
        raise ValueError('Plage de replay invalide ou hors horizon.')
    baselines = baselines or {}
    temperatures = {machine: float(baselines.get(machine, 60.0)) for machine in MACHINES}
    previous = {machine: None for machine in MACHINES}
    consecutive = {machine: 0 for machine in MACHINES}
    result = []
    # Reconstruct the illustrative thermal trend from the planning origin, so an
    # operation already running at factory.now retains its prior operating time.
    for minute in range(0, start + count):
        for machine in MACHINES:
            activity, operation = activity_at(factory, plan, machine, minute)
            key = (activity, operation)
            consecutive[machine] = consecutive[machine] + 1 if key == previous[machine] and activity == 'PRODUCING' else (1 if activity == 'PRODUCING' else 0)
            base = float(baselines.get(machine, 60.0))
            target = (base + 1.0 + min(consecutive[machine] * .02, 2.0) if activity == 'PRODUCING'
                      else base - (2.0 if activity == 'DOWN' else 1.0))
            # Slow, deterministic approach to a target; values are hypotheses only.
            delta = max(-.4, min(.4, target - temperatures[machine]))
            temperatures[machine] += delta
            previous[machine] = key
            if minute >= start:
                result.append(InputPoint(minute, machine, activity, operation,
                    round(temperatures[machine], 2), .02 if activity == 'PRODUCING' else 0.0,
                    True if activity == 'PRODUCING' else False if activity == 'DOWN' else None))
    return result


def scenario_yaml(points: list[InputPoint]):
    if not points or len(points) % len(MACHINES):
        raise ValueError('Un lot complet par minute est requis.')
    grouped = [points[i:i + len(MACHINES)] for i in range(0, len(points), len(MACHINES))]
    lines = ['name: Plan-dependent synthetic sensor replay', 'version: 1',
             'author: Intelligent Production Replanning', 'steps:', "  - wait-serial: 'MQTT connected'"]
    for index, group in enumerate(grouped):
        if tuple(p.machine_id for p in group) != MACHINES or len({p.minute for p in group}) != 1:
            raise ValueError('Ordre ou synchronisation des machines invalide.')
        for i, point in enumerate(group, 1):
            controls = [(f'temp{i}', 'temperature', point.temperature_c),
                        (f'imu{i}', 'accelX', point.acceleration_x_g),
                        (f'known{i}', 'pressed', int(point.running is not None)),
                        (f'stop{i}', 'pressed', int(point.running is False))]
            for part, name, value in controls:
                lines.append(f'  - set-control: {{part-id: {part}, name: {name}, value: {json.dumps(value)}}}')
        if index == 0:
            lines.append('  - write-serial: [83]')  # Start only after initial inputs are applied.
        lines.append(f"  - wait-serial: 'SAMPLE_END:{index}'")
    lines.append('  - delay: 5s')  # Allow the MQTT bridges to receive the last sample.
    return '\n'.join(lines) + '\n'


def replay_diagram(original: dict):
    """Use automatable buttons for known state and stop signal in replay only."""
    diagram = json.loads(json.dumps(original))
    for i, pin in enumerate((32, 33, 26, 4), 1):
        part = next(p for p in diagram['parts'] if p['id'] == f'switch{i}')
        part.update(type='wokwi-pushbutton', id=f'stop{i}', attrs={'color': 'red', 'bounce': '0'})
        for connection in diagram['connections']:
            connection[:] = [str(value).replace(f'switch{i}:2', f'stop{i}:1.l').replace(f'switch{i}:1', f'stop{i}:2.l') if isinstance(value, str) else value for value in connection]
        diagram['parts'].append({'type': 'wokwi-pushbutton', 'id': f'known{i}', 'top': 175,
                                 'left': 250 + 120 * (i-1), 'attrs': {'color': 'blue', 'bounce': '0'}})
        diagram['connections'].extend([[f'known{i}:1.l', f'esp:{pin}', 'blue', []],
                                        [f'known{i}:2.l', 'esp:GND.1', 'black', []]])
    return diagram
