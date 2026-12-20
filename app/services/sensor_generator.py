"""Générateur autonome de télémétrie de secours, sans dépendance au broker."""
from __future__ import annotations

import random
import threading
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.schemas.telemetry import IngestRequest, MonitorConfig, Reading, with_acceleration_amplitude
from app.services.wokwi import load_wokwi_config


FAULTS = ("thermique", "vibration", "arret")


class SensorGenerator:
    """Reproduit les amplitudes du sketch et conserve l'étiquette de vérité terrain séparée."""

    def __init__(self, machines: list[str], seed: int = 42):
        if not machines:
            raise ValueError("La liste de machines ne peut pas être vide.")
        self.machines = machines
        self.random = random.Random(seed)
        self.tick = 0
        self.states = {machine: {"fault": "normal", "fault_id": None, "drift": 0.0}
                       for machine in machines}
        self.active: dict[str, str] = {}
        self.remaining = self.random.randint(5, 10)
        self.next_fault_id: str | None = None

    def _noise(self, amplitude: float) -> float:
        return self.random.uniform(-amplitude, amplitude)

    def _advance_fault_schedule(self) -> None:
        self.remaining -= 1
        if self.remaining > 0:
            return
        if self.active:
            for machine in self.active:
                self.states[machine] = {"fault": "normal", "fault_id": None, "drift": 0.0}
            self.active = {}
            self.remaining = self.random.randint(5, 10)
            return
        count = self.random.randint(1, min(2, len(self.machines)))
        fault_id = str(uuid4())
        for machine in self.random.sample(self.machines, count):
            fault = self.random.choice(FAULTS)
            self.active[machine] = fault
            self.states[machine] = {"fault": fault, "fault_id": fault_id, "drift": 0.0}
        self.remaining = self.random.randint(8, 15)

    def readings(self, observed_at: datetime, planning_time: int) -> list[Reading]:
        config = load_wokwi_config()
        ids = config["machines"]
        output = []
        for machine in self.machines:
            state = self.states[machine]
            fault = state["fault"]
            temperature = 65.0 + self._noise(2.0)
            vibration = 2.0 + self._noise(0.3)
            cycle = 30.0 + self._noise(1.0)
            accel_x, accel_y = self._noise(.15), self._noise(.15)
            accel_z = 9.81 + self._noise(.10)
            current = 12.0 + self._noise(.5)
            running = True
            if fault == "thermique":
                state["drift"] = min(state["drift"] + self.random.uniform(2.0, 4.0), 35.0)
                temperature += state["drift"]
                current += min(2.0, state["drift"] * .04)
            elif fault == "vibration":
                vibration = 8.0 + self._noise(1.5)
                accel_x = 4.5 + self._noise(.6)
                accel_y = self._noise(.6)
                cycle += self.random.uniform(13.0, 17.0)
                current = 17.0 + self._noise(1.0)
            elif fault == "arret":
                temperature = 40.0 + self._noise(1.0)
                vibration = 0.0
                cycle = 0.0
                accel_x, accel_y = self._noise(.03), self._noise(.03)
                accel_z = 9.81 + self._noise(.03)
                current = max(0.0, self._noise(.03))
                running = False
            cycle = round(cycle, 1)
            pieces_per_min = 60.0 / cycle if running and cycle > 0 else 0.0
            output.append(with_acceleration_amplitude(Reading(
                id=f"generator:{machine}:{uuid4().hex}", machine_id=ids[machine], source="GENERATOR",
                timestamp=observed_at, time=planning_time,
                temperature_c=round(temperature, 1), vibration_mm_s=round(vibration, 2),
                cycle_time_s=cycle, running=running,
                acceleration_x_m_s2=round(accel_x, 3), acceleration_y_m_s2=round(accel_y, 3),
                acceleration_z_m_s2=round(accel_z, 3), current_a=round(current, 2),
                pieces_per_min=round(pieces_per_min, 3),
                fault_label=fault, fault_id=state["fault_id"],
            )))
        self._advance_fault_schedule()
        self.tick += 1
        return output


def ingest_generated(readings: list[Reading]) -> dict:
    """Passe par TelemetryService : sauvegarde, EWMA, alertes et événements natifs."""
    from app.database.database import session_factory
    from app.services.telemetry_service import TelemetryService
    from app.services.workflow import Workflow

    with session_factory()() as session, session.begin():
        factory = Workflow(session).repo.load()
        stamped = [reading.model_copy(update={"time": factory.now}) for reading in readings]
        config = load_wokwi_config()["ewma"]
        return TelemetryService(session).ingest(IngestRequest(
            readings=stamped, config=MonitorConfig(**config), policy_mode="AUTO_STOP"))


def run_fallback(stop_event: threading.Event) -> None:
    """Publie une seconde simulée par seconde jusqu'au retour de Wokwi ou arrêt demandé."""
    cfg = load_wokwi_config()
    machines = list(cfg["machines"])
    generator = SensorGenerator(machines, seed=random.randrange(1, 2**31))
    from sqlalchemy import func, select
    from app.database.database import session_factory
    from app.models.entities import SensorReadingRow
    with session_factory()() as session:
        latest = session.scalar(select(func.max(SensorReadingRow.observed_at))
                                .where(SensorReadingRow.source == "GENERATOR"))
    started = max(datetime.now(timezone.utc), latest + timedelta(seconds=1) if latest else datetime.now(timezone.utc))
    logger = __import__("logging").getLogger("uvicorn.error")
    logger.warning("[GENERATOR] Secours activé : génération locale en base pour %s", ",".join(machines))
    while not stop_event.is_set():
        stamp = started + timedelta(seconds=generator.tick)
        try:
            result = ingest_generated(generator.readings(stamp, 0))
            logger.info("[GENERATOR] Mesures=%s alertes=%s", result["created"], len(result["alerts"]))
        except Exception:
            logger.exception("[GENERATOR] Échec d'ingestion du lot de secours")
        if stop_event.wait(1.0):
            break
    logger.info("[GENERATOR] Secours arrêté")


class FallbackManager:
    def __init__(self):
        self._lock = threading.Lock()
        self._monitor_thread: threading.Thread | None = None
        self._generator_thread: threading.Thread | None = None
        self._stop_monitor = threading.Event()
        self._stop_generator = threading.Event()
        self.active = False
        self.started_at: str | None = None

    def start(self) -> None:
        cfg = load_wokwi_config().get("fallback", {})
        if not cfg.get("fallback_generator", False) or self._monitor_thread and self._monitor_thread.is_alive():
            return
        self._stop_monitor.clear()
        self._monitor_thread = threading.Thread(target=self._monitor, name="sensor-fallback-monitor", daemon=True)
        self._monitor_thread.start()

    def stop(self) -> None:
        self._stop_monitor.set()
        self.stop_generator()

    def stop_generator(self) -> None:
        with self._lock:
            if self.active:
                self._stop_generator.set()

    def _monitor(self) -> None:
        from app.services.wokwi import listener
        cfg = load_wokwi_config().get("fallback", {})
        threshold = float(cfg.get("after_seconds", 30))
        while not self._stop_monitor.wait(.5):
            age = listener.seconds_since_message()
            stale = age is not None and age >= threshold
            if stale and not self.active:
                with self._lock:
                    if not self.active:
                        self._stop_generator.clear()
                        self.started_at = datetime.now(timezone.utc).isoformat()
                        self.active = True
                        self._generator_thread = threading.Thread(target=run_fallback,
                            args=(self._stop_generator,), name="sensor-fallback-generator", daemon=True)
                        self._generator_thread.start()
            elif not stale and self.active:
                self.stop_generator()
                thread = self._generator_thread
                if thread and thread is not threading.current_thread():
                    thread.join(timeout=3)
                with self._lock:
                    self.active = False
                    self.started_at = None

    def health(self) -> dict:
        with self._lock:
            return {"fallback_enabled": bool(load_wokwi_config().get("fallback", {}).get("fallback_generator", False)),
                    "fallback_active": self.active, "fallback_started_at": self.started_at}


fallback_manager = FallbackManager()
