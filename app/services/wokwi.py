"""Configuration et abonnement MQTT aux mesures du simulateur Wokwi."""
from __future__ import annotations

import json
import logging
import threading
import time
import tomllib
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, ValidationError

from app.config import PROJECT_ROOT

logger = logging.getLogger("uvicorn.error")
CONFIG_PATH = PROJECT_ROOT / "config" / "wokwi.toml"


def load_wokwi_config() -> dict[str, Any]:
    with CONFIG_PATH.open("rb") as stream:
        return tomllib.load(stream)


class WokwiMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")
    machine: str = Field(min_length=1, max_length=30)
    temperature: float = Field(ge=-50, le=500, allow_inf_nan=False)
    vibration: float = Field(ge=0, le=100, allow_inf_nan=False)
    cycle_time: float = Field(ge=0, le=86400, allow_inf_nan=False)
    running: StrictBool
    accel_x: StrictFloat | None = Field(default=None, ge=-200, le=200, allow_inf_nan=False)
    accel_y: StrictFloat | None = Field(default=None, ge=-200, le=200, allow_inf_nan=False)
    accel_z: StrictFloat | None = Field(default=None, ge=-200, le=200, allow_inf_nan=False)
    current: StrictFloat | None = Field(default=None, ge=0, le=1000, allow_inf_nan=False)
    pieces_per_min: StrictFloat | None = Field(default=None, ge=0, le=100000, allow_inf_nan=False)


def reading_from_metrics(metrics: WokwiMetrics, machine_id: str, timestamp: datetime,
                         planning_time: int, reading_id: str | None = None):
    """Map wire names to the existing telemetry contract without filling missing values."""
    from app.schemas.telemetry import Reading, with_acceleration_amplitude
    return with_acceleration_amplitude(Reading(
        id=reading_id or f"wokwi:{metrics.machine}:{uuid4().hex}", machine_id=machine_id,
        source="WOKWI", timestamp=timestamp, time=planning_time,
        temperature_c=metrics.temperature, vibration_mm_s=metrics.vibration,
        running=metrics.running, cycle_time_s=metrics.cycle_time,
        acceleration_x_m_s2=metrics.accel_x, acceleration_y_m_s2=metrics.accel_y,
        acceleration_z_m_s2=metrics.accel_z, current_a=metrics.current,
        pieces_per_min=metrics.pieces_per_min))


class WokwiListener:
    """Paho loop reconnects in background; each valid message uses a DB transaction."""

    def __init__(self) -> None:
        self.client = None
        self.last_valid = {}
        self.next_subscription = 0.
        self.subscription_retries = 0
        self.subscribed = False
        self._started = False
        self.started_at: str | None = datetime.now(timezone.utc).isoformat()
        self._lock = threading.Lock()
        self.last_error: str | None = None
        self.connected = False
        self.last_message_at: str | None = None
        self.last_message_topic: str | None = None
        self.messages_received = 0
        self.messages_recorded = 0
        self.messages_ignored = 0
        self.messages_rejected = 0
        self.last_rejection_reason: str | None = None
        self.last_ignored_reason: str | None = None
        self.rejection_reasons: dict[str, int] = {}
        self.ignored_reasons: dict[str, int] = {}

    def _received(self, topic: str) -> None:
        with self._lock:
            self.messages_received += 1
            self.last_message_at = datetime.now(timezone.utc).isoformat()
            self.last_message_topic = topic

    def _ignore(self, reason: str, topic: str | None = None) -> None:
        with self._lock:
            self.messages_ignored += 1
            self.messages_rejected += 1
            self.last_ignored_reason = reason
            self.last_rejection_reason = reason
            self.ignored_reasons[reason] = self.ignored_reasons.get(reason, 0) + 1
            self.rejection_reasons[reason] = self.rejection_reasons.get(reason, 0) + 1
            self.last_error = reason
        logger.warning("[WOKWI] Mesure ignorée%s : %s", f" topic={topic}" if topic else "", reason)

    def _recorded(self, machine) -> None:
        with self._lock:
            self.messages_recorded += 1
            self.last_valid[machine] = time.monotonic()

    def stream_health(self):
        cfg = load_wokwi_config()
        with self._lock:
            now = time.monotonic()
            stale = sorted(m for m in cfg["machines"]
                           if now-self.last_valid.get(m, float("-inf")) > cfg["stream"]["stale_after_seconds"])
        status = ("DISCONNECTED" if not self.connected else "SILENT" if len(stale) == len(cfg["machines"])
                  else "PARTIAL" if stale else "LIVE")
        return dict(stream_status=status, stale_machines=stale, subscribed=self.subscribed,
                    subscription_retries=self.subscription_retries)

    def supervise(self):
        """Paho handles transport reconnects. Renew the subscription on a silent feed."""
        if not self._started:
            self.start()
            return
        now = time.monotonic()
        if not self.connected or now < self.next_subscription:
            return
        if not self.subscribed or self.stream_health()["stream_status"] != "LIVE":
            self.next_subscription = now + 30
            self.subscription_retries += 1
            rc, _ = self.client.subscribe(load_wokwi_config()["mqtt"]["topic"], qos=0)
            if rc:
                self.subscribed = False
                self.last_error = f"Réabonnement MQTT impossible ({rc})"

    def health(self) -> dict[str, Any]:
        with self._lock:
            health = dict(connected=self.connected, last_message_at=self.last_message_at,
                last_message_topic=self.last_message_topic, messages_received=self.messages_received,
                messages_recorded=self.messages_recorded, messages_ignored=self.messages_ignored,
                ignored_reasons=dict(self.ignored_reasons), last_ignored_reason=self.last_ignored_reason,
                messages_rejected=self.messages_rejected, last_rejection_reason=self.last_rejection_reason,
                rejection_reasons=dict(self.rejection_reasons), last_error=self.last_error,
                started_at=self.started_at)
        from app.services.sensor_generator import fallback_manager
        health.update(fallback_manager.health())
        health.update(self.stream_health())
        return health

    def seconds_since_message(self) -> float | None:
        reference = self.last_message_at or self.started_at
        if reference is None:
            return None
        stamp = datetime.fromisoformat(reference)
        return max(0.0, (datetime.now(timezone.utc) - stamp).total_seconds())

    def start(self) -> None:
        if self._started:
            return
        cfg = load_wokwi_config()["mqtt"]
        import paho.mqtt.client as mqtt
        # Concurrent subscribers on the public broker must not evict one another.
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{cfg['client_id']}-{uuid4().hex[:10]}")
        client.reconnect_delay_set(min_delay=cfg["reconnect_min_seconds"],
                                   max_delay=cfg["reconnect_max_seconds"])
        client.on_connect = self._on_connect
        client.on_connect_fail = self._on_connect_fail
        client.on_disconnect = self._on_disconnect
        client.on_subscribe = self._on_subscribe
        client.on_message = self._on_message
        self.client = client
        self.started_at = datetime.now(timezone.utc).isoformat()
        client.connect_async(cfg["host"], cfg["port"], keepalive=30)
        client.loop_start()
        self._started = True
        logger.info("[WOKWI] Démarrage MQTT vers %s:%s, topic=%s", cfg["host"], cfg["port"], cfg["topic"])

    def stop(self) -> None:
        if self.client and self._started:
            self.client.disconnect()
            self.client.loop_stop()
        self._started = False
        self.connected = False
        logger.info("[WOKWI] Client MQTT arrêté")

    def _on_connect_fail(self, client, userdata) -> None:
        self.connected = False
        self.last_error = "Échec réseau lors de la connexion au broker MQTT"
        logger.error("[WOKWI] Connexion au broker échouée ; nouvelle tentative automatique prévue")

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        self.connected = reason_code == 0
        if self.connected:
            self.last_error = None
            topic = load_wokwi_config()["mqtt"]["topic"]
            self.next_subscription = time.monotonic() + 10
            client.subscribe(topic, qos=0)
            logger.info("[WOKWI] Connexion au broker réussie ; abonnement demandé à %s", topic)
        else:
            self.last_error = f"Connexion refusée ({reason_code})"
            logger.error("[WOKWI] Connexion au broker refusée : %s", reason_code)

    def _on_subscribe(self, client, userdata, mid, reason_code_list, properties) -> None:
        self.subscribed = not any(getattr(code, "is_failure", False) for code in reason_code_list)
        if not self.subscribed:
            self.last_error = f"Abonnement MQTT refusé ({reason_code_list})"
            logger.error("[WOKWI] Abonnement refusé : %s", reason_code_list)
        else:
            logger.info("[WOKWI] Abonnement MQTT confirmé (mid=%s, qos=%s)", mid, reason_code_list)

    def _on_disconnect(self, client, userdata, disconnect_flags, reason_code, properties) -> None:
        self.connected = False
        self.subscribed = False
        if reason_code != 0:
            self.last_error = f"Déconnecté ({reason_code})"
            logger.warning("[WOKWI] Déconnexion du broker (%s) ; reconnexion automatique active", reason_code)

    def _on_message(self, client, userdata, message) -> None:
        if getattr(message, 'retain', False) or getattr(message, 'dup', False):
            self._ignore("Message MQTT ancien ou retransmis", message.topic)
            return
        self._received(message.topic)
        from app.services.sensor_generator import fallback_manager
        fallback_manager.stop_generator()
        logger.info("[WOKWI] Message reçu topic=%s payload=%s", message.topic,
                    message.payload.decode("utf-8", errors="replace"))
        try:
            data = WokwiMetrics.model_validate_json(message.payload)
            parts = message.topic.split("/")
            topic_filter = load_wokwi_config()["mqtt"]["topic"].split("/")
            if len(parts) != len(topic_filter) or any(
                    expected not in {"+", "#"} and expected != actual
                    for expected, actual in zip(topic_filter, parts)):
                raise ValueError("topic inattendu")
            machine_index = topic_filter.index("+") if "+" in topic_filter else -1
            if machine_index < 0 or parts[machine_index] != data.machine:
                raise ValueError("machine JSON différente du topic")
            result = self.process_metrics(data)
            if result.get("ignored"):
                self._ignore(result.get("reason", "mesure ignorée"), message.topic)
                return
            self._recorded(data.machine)
            self.last_error = None
            logger.info("[WOKWI] Mesure enregistrée machine=%s temp=%s°C vibration=%s mm/s cycle=%s s running=%s alertes=%s",
                data.machine, data.temperature, data.vibration, data.cycle_time, data.running,
                len(result.get("alerts", [])))
        except (ValidationError, ValueError, json.JSONDecodeError) as exc:
            self._ignore(str(exc), message.topic)
        except Exception as exc:  # Keep the MQTT loop alive on transient DB/API failures.
            self._ignore(str(exc), message.topic)
            logger.exception("[WOKWI] Erreur de traitement du message")

    def process_metrics(self, data: WokwiMetrics | dict) -> dict:
        """Injectable entry point used by tests and by the MQTT callback."""
        metrics = data if isinstance(data, WokwiMetrics) else WokwiMetrics.model_validate(data)
        cfg = load_wokwi_config()
        machine_id = cfg["machines"].get(metrics.machine)
        if machine_id is None:
            logger.warning("[WOKWI] Machine inconnue %s ; message ignoré", metrics.machine)
            return {"ignored": True, "reason": "unknown_machine"}
        from app.database.database import session_factory
        from app.services.telemetry_service import TelemetryService
        from app.schemas.telemetry import IngestRequest, MonitorConfig
        from app.services.workflow import Workflow
        with self._lock, session_factory()() as session, session.begin():
            repo = Workflow(session).repo
            repo.lock()
            factory = repo.load()
            if machine_id not in {machine.id for machine in factory.machines}:
                logger.warning("[WOKWI] Correspondance %s -> %s absente des données usine ; message ignoré",
                               metrics.machine, machine_id)
                return {"ignored": True, "reason": "machine_not_in_factory"}
            minute = factory.now
            from app.models.entities import DetectorStateRow
            previous = session.get(DetectorStateRow, machine_id + ':WOKWI')
            stamp = datetime.now(timezone.utc)
            if previous and (stamp - previous.last_timestamp).total_seconds() > cfg["stream"]["stale_after_seconds"]:
                # Do not confirm a fault or a restart with samples separated by a blackout.
                faults = {k: dict(v, high_count=0, clear_count=0)
                          for k, v in previous.state.get("wokwi_faults", {}).items()}
                previous.state = {**previous.state, "wokwi_faults": faults, "outside_count": 0}
            if previous and stamp <= previous.last_timestamp:
                stamp = previous.last_timestamp + timedelta(microseconds=1)
            reading = reading_from_metrics(metrics, machine_id, stamp, minute)
            monitor = previous.config if previous else cfg["ewma"]
            request = IngestRequest(readings=[reading], config=MonitorConfig(**monitor), policy_mode="AUTO_STOP")
            result = TelemetryService(session).ingest(request)
            from app.services.production_clock import advance
            session.flush()
            advance(repo, stamp, cfg)
            return result


listener = WokwiListener()
