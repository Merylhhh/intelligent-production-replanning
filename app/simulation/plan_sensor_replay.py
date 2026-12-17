"""Synthetic, bounded sensor-input replay from an accepted factory-plan snapshot.

The model is illustrative and must not be interpreted as physical measurement.
It does not mutate the factory, advance its clock, or apply a plan.
"""
import json
import random
from dataclasses import dataclass
from math import pi, sqrt
from typing import Literal

from app.optimizer.resources import blocked
from app.schemas.domain import Factory, Plan
from app.schemas.telemetry import MonitorConfig

MACHINES = ('M1', 'M2', 'M3', 'M4')
DEFAULT_MONITOR = MonitorConfig()
PULSE_MS_PER_SECOND = 25  # contact time scale, independent of replay speed
CURRENT_FULL_SCALE_A = 16
VIBRATION_HZ = 12  # synthetic single-frequency vibration, peak acceleration


@dataclass(frozen=True)
class PressProfile:
    offset_c: float
    heating: float  # fraction of the remaining temperature gap per minute
    cooling: float
    acceleration_g: float

    def next_temperature(self, temperature: float, base: float, load: float,
                         phase: str, overheat_limit: float | None) -> float:
        if overheat_limit is not None:
            # Accelerated loss of cooling for short demos. The monitor decides
            # whether the actual quantized reading crosses its threshold.
            target = min(125., overheat_limit + 6.)
            rate = .65
        else:
            target = base + self.offset_c
            if load:
                target += 1.25 * (load - .45)
            else:
                # Temperature regulation remains on in standby.
                target -= 3.0 if phase == 'DOWN' else .50
            rate = self.heating if target >= temperature else self.cooling
        return temperature + rate * (target - temperature)


# Synthetic warm presses. Offsets are relative to each stream's EWMA reference.
PROFILES = {
    'M1': PressProfile(-.72, .18, .11, .021),
    'M2': PressProfile(.24, .24, .14, .032),
    'M3': PressProfile(-.24, .15, .09, .026),
    'M4': PressProfile(.72, .21, .12, .037),
}


@dataclass(frozen=True)
class Fault:
    machine_id: str
    kind: Literal['OVERHEAT', 'FAILURE']
    offset: int = 0  # zero-based, relative to the start of this replay
    duration: int | None = None

    def end_offset(self, count: int) -> int:
        return count if self.duration is None else self.offset + self.duration


def validate_faults(faults: tuple[Fault, ...], count: int):
    windows = {m: [] for m in MACHINES}
    for fault in faults:
        if fault.machine_id not in windows or fault.kind not in ('OVERHEAT', 'FAILURE'):
            raise ValueError('Machine ou type de defaut inconnu.')
        end = fault.end_offset(count)
        if not 0 <= fault.offset < end <= count:
            raise ValueError(f'{fault.machine_id} : defaut hors de la duree du replay.')
        if any(fault.offset < b and end > a for a, b in windows[fault.machine_id]):
            raise ValueError(f'{fault.machine_id} : deux defauts se chevauchent.')
        windows[fault.machine_id].append((fault.offset, end))


@dataclass(frozen=True)
class InputPoint:
    minute: int
    machine_id: str
    activity: str
    operation_id: str | None
    temperature_c: float
    acceleration_x_g: float
    running: bool | None
    phase: str
    product_id: str | None
    load: float
    fault: str | None
    acceleration_y_g: float
    acceleration_z_g: float
    current_a: float
    cycle_pulses_ms: tuple[int, ...]

    @property
    def vibration_mm_s(self):
        peak = sqrt(self.acceleration_x_g**2 + self.acceleration_y_g**2 + (self.acceleration_z_g - 1)**2)
        return peak * 9806.65 / (2 * pi * VIBRATION_HZ * sqrt(2))


@dataclass
class CycleCounter:
    """One virtual contact closure per finished part, timed in active seconds."""
    unit_seconds: float
    quantity: int
    variation: float
    completed: int = 0
    progress: float = 0.

    def advance(self) -> tuple[int, ...]:
        self.progress += 60
        pulses = []
        while self.completed < self.quantity:
            # Paired variation preserves the nominal total duration of the lot.
            sign = 1 if self.completed % 2 == 0 else -1
            if self.completed == self.quantity - 1 and self.quantity % 2:
                sign = 0
            seconds = self.unit_seconds * (1 + sign * self.variation)
            if self.progress + 1e-8 < seconds:
                break
            width = round(seconds * PULSE_MS_PER_SECOND)
            if width < 50 or width > 5000:
                raise ValueError('Cycle hors plage du contact Wokwi (2 a 200 secondes).')
            pulses.append(width)
            self.completed += 1
            self.progress -= seconds
        return tuple(pulses)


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


def operation_loads(factory: Factory, plan: Plan, seed: int):
    """Estimate relative demand from batch size, product cycle and press speed."""
    machines = {m.id: m for m in factory.machines}
    orders = {o.id: o for o in factory.orders}
    products = {p.id: p for p in factory.products}
    loads = {}
    for task in plan.tasks:
        machine = machines[task.machine_id]
        order = orders[task.order_id]
        product = products[order.product_id]
        # A longer nominal cycle is a proxy for a more demanding plastic part.
        # The square root keeps small batches distinguishable on large presses.
        load = (.45 * sqrt(min(1., order.quantity / machine.capacity))
                + .35 * min(1., product.minutes_per_unit / 1.5)
                + .20 * min(1., machine.speed / 1.5))
        cycles = CycleCounter(60 * product.minutes_per_unit / machine.speed, order.quantity,
                              random.Random(f'{seed}:{task.operation_id}:cycle').uniform(.01, .03))
        loads[task.operation_id] = (product.id, task.setup, load, cycles)
    return loads


def replay(factory: Factory, plan: Plan, start: int, count: int, baselines: dict[str, float] | None = None,
           *, limits: dict[str, float] | None = None, faults: tuple[Fault, ...] = (),
           seed: int = 42) -> list[InputPoint]:
    if not factory.synthetic:
        raise ValueError('Le replay Wokwi public accepte uniquement une usine synthetique.')
    if plan.status not in ('FEASIBLE', 'OPTIMAL'):
        raise ValueError('Un planning exploitable est requis.')
    if not set(MACHINES) <= {m.id for m in factory.machines}:
        raise ValueError('Le circuit Wokwi requiert les machines M1, M2, M3 et M4.')
    if start < factory.now or count < 1 or start + count - 1 > factory.horizon:
        raise ValueError('Plage de replay invalide ou hors horizon.')
    validate_faults(faults, count)
    base = {m: float((baselines or {}).get(m, DEFAULT_MONITOR.target_temperature)) for m in MACHINES}
    thresholds = {m: float((limits or {}).get(m, DEFAULT_MONITOR.temperature_limit)) for m in MACHINES}
    for m in MACHINES:
        if not -50 <= base[m] <= 125:
            raise ValueError(f'{m} : cible thermique hors plage Wokwi (-50 a 125 C).')
    injections = {}
    for fault in faults:
        threshold = thresholds[fault.machine_id]
        if fault.kind == 'OVERHEAT' and not base[fault.machine_id] < threshold <= 125:
            raise ValueError(f'{fault.machine_id} : seuil de surchauffe incompatible avec le capteur Wokwi.')
        for t in range(start + fault.offset, start + fault.end_offset(count)):
            injections[t, fault.machine_id] = fault
    applied = set()
    loads = operation_loads(factory, plan, seed)
    elapsed = {operation: 0 for operation in loads}
    temperatures = {m: base[m] + PROFILES[m].offset_c - .5 for m in MACHINES}
    noise = {m: random.Random(f'{seed}:{m}') for m in MACHINES}
    result = []
    # Reconstruct the illustrative thermal trend from the planning origin, so an
    # operation already running at factory.now retains its prior operating time.
    for minute in range(start + count):
        for machine in MACHINES:
            activity, operation = activity_at(factory, plan, machine, minute)
            profile = PROFILES[machine]
            phase = activity
            product_id = loads[operation][0] if operation is not None else None
            load = 0.
            fault = None
            pulses = ()
            if activity == 'PRODUCING':
                product_id, setup, load, counter = loads[operation]
                if elapsed[operation] < setup:
                    phase = 'SETUP'
                    load *= .55
                # Faults affect virtual sensors only. The accepted plan stays intact.
                fault = injections.get((minute, machine))
                if fault:
                    applied.add(fault)
                    if fault.kind == 'FAILURE':
                        phase, load = 'DOWN', 0.
                if phase != 'DOWN':
                    elapsed[operation] += 1
                if phase == 'PRODUCING':
                    pulses = counter.advance()
            running = True if load else False if phase == 'DOWN' else None
            overheat = thresholds[machine] if fault and fault.kind == 'OVERHEAT' else None
            temperatures[machine] = profile.next_temperature(
                temperatures[machine], base[machine], load, phase, overheat)
            # Measurement noise never feeds back into the thermal state. Draw
            # both channels even at rest to keep time and machine streams stable.
            amplitude = .07 if running else .025
            measured = temperatures[machine] + noise[machine].uniform(-amplitude, amplitude)
            jitter = noise[machine].uniform(.95, 1.05)
            acceleration = profile.acceleration_g * (.35 + load) * jitter if running else 0.
            if minute >= start:
                current = (2.5 + 10 * load) * jitter if running else 0.
                result.append(InputPoint(
                    minute, machine, activity, operation, round(max(-50., min(125., measured)), 3),
                    round(acceleration, 5), running, phase, product_id, round(load, 4),
                    fault.kind if fault else None, round(acceleration * .35, 5),
                    round(1 + acceleration * .18, 5), round(current, 3), pulses))
    for fault in faults:
        if fault not in applied:
            raise ValueError(f'{fault.machine_id} : aucune activite planifiee pendant le defaut {fault.kind}.')
    return result


def cycle_controls(group):
    """Schedule independent contact pulses concurrently on the four GPIOs."""
    edges = []
    for i, point in enumerate(group, 1):
        cursor = 0
        for width in point.cycle_pulses_ms:
            edges.extend([(cursor, i, 1), (cursor + width, i, 0)])
            cursor += width + 50
    previous = 0
    for tick, i, pressed in sorted(edges):
        if tick > previous:
            yield f'  - delay: {tick - previous}ms'
        yield f'  - set-control: {{part-id: cycle{i}, name: pressed, value: {pressed}}}'
        previous = tick
    if edges:
        yield '  - delay: 50ms'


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
                        (f'imu{i}', 'accelY', point.acceleration_y_g),
                        (f'imu{i}', 'accelZ', point.acceleration_z_g),
                        (f'current{i}', 'position', round(point.current_a / CURRENT_FULL_SCALE_A, 6)),
                        (f'known{i}', 'pressed', int(point.running is not None)),
                        (f'stop{i}', 'pressed', int(point.running is False))]
            for part, name, value in controls:
                lines.append(f'  - set-control: {{part-id: {part}, name: {name}, value: {json.dumps(value)}}}')
        lines.extend(cycle_controls(group))
        lines.append('  - write-serial: [83]' if index == 0 else '  - write-serial: [78]')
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
        adc = ('34', '35', 'VP', 'VN')[i-1]
        contact = (2, 12, 15, 0)[i-1]
        left = 250 + 120 * (i-1)
        diagram['parts'].extend([
            {'type': 'wokwi-potentiometer', 'id': f'current{i}', 'top': 280, 'left': left,
             'attrs': {'value': '0'}},
            {'type': 'wokwi-pushbutton', 'id': f'cycle{i}', 'top': 410, 'left': left,
             'attrs': {'color': 'green', 'bounce': '0'}},
        ])
        diagram['connections'].extend([
            [f'current{i}:VCC', 'esp:3V3', 'red', []],
            [f'current{i}:GND', 'esp:GND.1', 'black', []],
            [f'current{i}:SIG', f'esp:{adc}', 'orange', []],
            [f'cycle{i}:1.l', f'esp:{contact}', 'green', []],
            [f'cycle{i}:2.l', 'esp:GND.1', 'black', []],
        ])
    return diagram
