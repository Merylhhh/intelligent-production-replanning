"""Prédiction ML automatique et consultative à partir des dernières mesures d'une source.

Garanties :
- aucune écriture en base, aucun événement, aucune alerte, aucun planning ;
- jamais d'imputation : une variable absente ou invalide donne un statut INSUFFICIENT ;
- une lecture périmée (plus de ``stale_after`` secondes) n'est jamais prédite ;
- une même lecture n'est calculée qu'une fois par version de modèle, quel que soit le
  nombre de sessions du dashboard (cache partagé dans le processus de l'API) ;
- WOKWI et GENERATOR ne sont jamais mélangés ni substitués l'un à l'autre.

Le cache et l'historique sont par processus : l'API doit tourner avec un seul worker.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import threading
import time
from collections import OrderedDict, deque
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Callable

import pandas as pd

from app.ml import model_manager
from app.ml.model_manager import WARNING, ModelUnavailable
from app.ml.predict import predict
from app.ml.preprocessing import FEATURES, feature_frame

logger = logging.getLogger(__name__)

SOURCES = ("WOKWI", "GENERATOR")
STALE_AFTER_SECONDS = 5.0
MEMO_SECONDS = 1.0
MIB = 1024 * 1024
RAW_FEATURES = [name for name in FEATURES if name != "accel_amplitude"]
AXES = [f"acceleration_{axis}_m_s2" for axis in "xyz"]
# Variables que le firmware four_machines (mode direct) ne publie pas.
FOUR_MACHINES_DIRECT_ABSENT = {"current_a", *AXES, "accel_amplitude", "pieces_per_min"}


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(timezone.utc).isoformat() if value else None


def _blank(value) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def diagnose(payload: dict) -> tuple[dict, list[str], list[str], str | None]:
    """Retourne (entrées du modèle, absentes, invalides, motif). Aucune valeur inventée.

    Seules les 9 variables brutes de la liste blanche sont lues : ni fault_label,
    ni fault_id, ni identifiant, ni source ne peuvent atteindre le modèle.
    """
    frame = feature_frame(pd.DataFrame([{name: payload.get(name) for name in RAW_FEATURES}]))
    row = frame.iloc[0]
    absent, invalid = [], []
    for name in FEATURES:
        if name == "accel_amplitude":
            if pd.isna(row[name]):  # recalculée à partir des trois axes
                (absent if any(axis in absent for axis in AXES) else invalid).append(name)
        elif _blank(payload.get(name)):
            absent.append(name)
        elif pd.isna(row[name]):
            invalid.append(name)
    inputs = {name: None if pd.isna(row[name]) else float(row[name]) for name in FEATURES}
    reason = "MISSING_FEATURES" if absent else "INVALID_VALUES" if invalid else None
    if reason is None and inputs["running"] == 0 and inputs["pieces_per_min"] > 0:
        # Même règle de cohérence que l'entraînement : un arrêt ne produit pas de pièces.
        invalid, reason = ["running", "pieces_per_min"], "INCOHERENT_VALUES"
    return inputs, absent, invalid, reason


def _explain(absent: list[str], invalid: list[str], reason: str) -> str:
    parts = []
    if absent:
        parts.append("variables absentes : " + ", ".join(absent))
    if invalid:
        parts.append(("valeurs incohérentes : " if reason == "INCOHERENT_VALUES" else "valeurs invalides : ")
                     + ", ".join(invalid))
    text = "INSUFFICIENT — " + " ; ".join(parts) + ". Aucune valeur n'est estimée."
    if set(absent) == FOUR_MACHINES_DIRECT_ABSENT:
        text += " Profil compatible avec le firmware four_machines en mode direct, qui ne publie pas ces variables."
    return text


class ModelCache:
    """Garde le modèle actif en mémoire tant que active.json ne change pas."""

    def __init__(self, root: Path | None = None):
        self._root = root
        self._lock = threading.Lock()
        self._stamp = None
        self._value = None

    def get(self) -> tuple[object, str]:
        root = Path(self._root or model_manager.artifact_root())
        try:
            stamp = (str(root), (root / "active.json").stat().st_mtime_ns)
        except OSError as exc:
            with self._lock:
                self._stamp = self._value = None
            raise ModelUnavailable("Aucun modèle entraîné disponible.") from exc
        with self._lock:
            if stamp != self._stamp:
                model, metadata, _ = model_manager.load(root)
                self._value, self._stamp = (model, metadata["version"]), stamp
            return self._value


def _env_number(name: str, default, cast):
    try:
        value = cast(os.getenv(name, default))
        return value if value > 0 else default
    except (TypeError, ValueError):
        return default


class PredictionHistory:
    """Journal JSONL consultatif : ni base de données, ni migration.

    Écriture : ajout + flush + fsync (une panne perd au plus la dernière ligne).
    Rotation : ``max_bytes`` par fichier, ``keep`` archives -> plafond (keep+1) x max_bytes.
    Erreurs : une erreur d'écriture n'interrompt jamais la prédiction ; elle est comptée,
    journalisée au plus une fois par minute et exposée par ``health()``.
    Un processus unique est supposé (pas de verrou inter-processus).
    """

    def __init__(self, directory: Path | str | None = None, *, max_bytes: int = 5 * MIB, keep: int = 5,
                 heartbeat_seconds: float = 300.0, buffer_size: int = 500):
        self.directory = Path(directory or os.getenv("ML_HISTORY_DIR")
                              or model_manager.artifact_root() / "history")
        self.max_bytes, self.keep, self.heartbeat = int(max_bytes), int(keep), float(heartbeat_seconds)
        self._lock = threading.Lock()
        self._buffer: deque = deque(maxlen=buffer_size)
        self._last: dict = {}
        self.write_errors, self.last_error, self.persisted = 0, None, True
        self._warned_at = float("-inf")
        self._restore()

    @classmethod
    def from_env(cls) -> "PredictionHistory":
        return cls(max_bytes=_env_number("ML_HISTORY_MAX_BYTES", 5 * MIB, int),
                   keep=_env_number("ML_HISTORY_KEEP", 5, int),
                   heartbeat_seconds=_env_number("ML_HISTORY_HEARTBEAT_SECONDS", 300.0, float))

    @property
    def path(self) -> Path:
        return self.directory / "predictions.jsonl"

    def _archive(self, index: int) -> Path:
        return self.directory / f"predictions.{index}.jsonl"

    @staticmethod
    def state_key(record: dict) -> tuple:
        return (record.get("status"), record.get("predicted_class"), record.get("reason"),
                tuple(record.get("missing_features") or ()), tuple(record.get("invalid_features") or ()))

    def _restore(self) -> None:
        """Reprend l'état depuis la fin du fichier : pas de doublon après un redémarrage."""
        try:
            with open(self.path, "rb") as stream:
                size = stream.seek(0, os.SEEK_END)
                stream.seek(max(0, size - 256 * 1024))
                lines = stream.read().splitlines()
                if size > 256 * 1024:
                    lines = lines[1:]  # première ligne probablement tronquée
        except OSError:
            return
        for line in lines:
            try:
                record = json.loads(line)
                logged = datetime.fromisoformat(record["logged_at"])
                key = (record["source"], record["machine_id"])
            except (ValueError, KeyError, TypeError):
                continue
            self._buffer.append(record)
            self._last[key] = (self.state_key(record), logged)

    def _rotate(self) -> None:
        self._archive(self.keep).unlink(missing_ok=True)
        for index in range(self.keep, 1, -1):
            if self._archive(index - 1).exists():
                os.replace(self._archive(index - 1), self._archive(index))
        os.replace(self.path, self._archive(1))

    def _append(self, record: dict) -> None:
        self._buffer.append(record)
        try:
            line = (json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode()
            self.directory.mkdir(parents=True, exist_ok=True)
            if self.path.exists() and self.path.stat().st_size + len(line) > self.max_bytes:
                self._rotate()
            with open(self.path, "ab") as stream:
                stream.write(line)
                stream.flush()
                os.fsync(stream.fileno())
            self.persisted = True
        except (OSError, ValueError) as exc:
            self.persisted = False
            self.write_errors += 1
            self.last_error = f"{type(exc).__name__}: {exc}"[:200]
            if time.monotonic() - self._warned_at >= 60:
                self._warned_at = time.monotonic()
                logger.warning("[ML] Historique non enregistré : %s", self.last_error)

    def observe(self, record: dict, now: datetime) -> bool:
        """Enregistre si l'état change ou si le point périodique est dû. Retourne True si écrit."""
        entry = {
            "schema": 1, "logged_at": _iso(now), "model_version": record["model_version"],
            "source": record["source"], "machine_id": record["machine_id"], "status": record["status"],
            "reason": record["reason"], "predicted_class": record["predicted_class"],
            "vote_share": record["vote_share"], "probabilities": record["probabilities"],
            "missing_features": record["missing_features"], "invalid_features": record["invalid_features"],
            "reading_id": record["reading_id"], "observed_at": record["observed_at"],
            "recorded_at": record["recorded_at"], "freshness": record["freshness"],
            "age_seconds": record["age_seconds"], "inputs": record.get("inputs"), "advisory_only": True}
        key, state = (entry["source"], entry["machine_id"]), self.state_key(entry)
        with self._lock:
            previous = self._last.get(key)
            if previous and previous[0] == state and (now - previous[1]).total_seconds() < self.heartbeat:
                return False
            self._last[key] = (state, now)
            self._append(entry)
            return True

    def read(self, limit: int = 100, source: str | None = None, machine_id: str | None = None):
        """Plus récents d'abord. Lignes corrompues ignorées. Retourne (enregistrements, ignorées)."""
        found, skipped = [], 0
        with self._lock:
            try:
                files = [self.path, *(self._archive(i) for i in range(1, self.keep + 1))]
                for path in files:
                    if not path.exists():
                        continue
                    for line in reversed(path.read_text(encoding="utf-8", errors="replace").splitlines()):
                        try:
                            record = json.loads(line)
                            if not isinstance(record, dict):
                                raise ValueError
                        except ValueError:
                            skipped += 1
                            continue
                        if (source and record.get("source") != source) or (
                                machine_id and record.get("machine_id") != machine_id):
                            continue
                        found.append(record)
                        if len(found) >= limit:
                            return found, skipped
            except OSError:
                found = []
            if not found:  # fichier illisible ou absent : tampon mémoire
                found = [r for r in reversed(self._buffer) if (not source or r["source"] == source)
                         and (not machine_id or r["machine_id"] == machine_id)][:limit]
        return found, skipped

    def health(self) -> dict:
        return {"persisted": self.persisted, "write_errors": self.write_errors, "last_error": self.last_error,
                "max_bytes": self.max_bytes, "archives": self.keep, "heartbeat_seconds": self.heartbeat}


class LivePredictor:
    def __init__(self, model_source: Callable[[], tuple[object, str]], history: PredictionHistory | None = None,
                 *, stale_after: float = STALE_AFTER_SECONDS, memo_seconds: float = MEMO_SECONDS,
                 clock: Callable[[], datetime] | None = None, monotonic: Callable[[], float] = time.monotonic,
                 cache_size: int = 128):
        self.history, self.stale_after, self.memo_seconds = history, float(stale_after), float(memo_seconds)
        self._model_source, self._monotonic = model_source, monotonic
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = threading.Lock()
        self._cache: OrderedDict = OrderedDict()
        self._cache_size, self._version, self._memo = cache_size, None, {}

    def _rows(self, source, machines, fetch):
        memo = self._memo.get((source, machines))
        if memo and self._monotonic() - memo[0] < self.memo_seconds:
            return memo[1]
        rows = fetch(source, list(machines))
        self._memo[(source, machines)] = (self._monotonic(), rows)
        return rows

    def _compute(self, model, payload: dict) -> dict:
        inputs, absent, invalid, reason = diagnose(payload)
        core = {"status": "INSUFFICIENT", "reason": reason, "predicted_class": None, "vote_share": None,
                "probabilities": None, "missing_features": absent, "invalid_features": invalid, "inputs": inputs}
        if reason is None:
            result = predict(model, [{name: inputs[name] for name in RAW_FEATURES}])[0]
            if result["status"] == "OK":
                probabilities = result["probabilities"]
                core.update(status="OK", predicted_class=result["predicted_class"], probabilities=probabilities,
                            vote_share=max(probabilities.values()),
                            diagnosis="Prédiction consultative : elle ne confirme aucune panne.")
                return core
            core.update(reason="MISSING_FEATURES", missing_features=result["missing_features"])
            absent = result["missing_features"]
        core["diagnosis"] = _explain(absent, invalid, core["reason"])
        return core

    def _record(self, source: str, machine: str, row: dict | None, now: datetime, model, version: str) -> dict:
        record = {
            "machine_id": machine, "source": source, "model_version": version, "advisory_only": True,
            "stale_after_seconds": self.stale_after, "computed_at": _iso(now), "reading_id": None,
            "observed_at": None, "recorded_at": None, "age_seconds": None, "freshness": "NO_DATA",
            "status": "NO_DATA", "reason": "NO_READING", "predicted_class": None, "vote_share": None,
            "probabilities": None, "missing_features": [], "invalid_features": [], "inputs": None,
            "newly_computed": False,
            "diagnosis": f"Aucune lecture {source} enregistrée pour cette machine."}
        if row is None:
            return record
        age = max(0.0, (now - row["recorded_at"]).total_seconds())
        record.update(reading_id=row["reading_id"], observed_at=_iso(row["observed_at"]),
                      recorded_at=_iso(row["recorded_at"]), age_seconds=round(age, 2))
        if age > self.stale_after:
            record.update(freshness="STALE", status="STALE", reason="STALE_READING",
                          diagnosis=f"Dernière lecture trop ancienne ({age:.0f} s, limite {self.stale_after:g} s) : "
                                    "aucune prédiction.")
            return record
        record["freshness"] = "FRESH"
        key = (version, source, row["reading_id"])
        core = self._cache.get(key)
        if core is None:
            core = self._cache[key] = self._compute(model, row["payload"])
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
            record["newly_computed"] = True
        else:
            self._cache.move_to_end(key)
        record.update(copy.deepcopy(core))
        return record

    def snapshot(self, source: str, machines, fetch: Callable[[str, list], dict]) -> dict:
        """Une entrée par machine, dans l'ordre demandé. Lève ModelUnavailable sans modèle."""
        if source not in SOURCES:
            raise ValueError(f"Source inconnue : {source}")
        machines = tuple(machines)
        with self._lock:  # un seul calcul par lecture, même avec des requêtes simultanées
            model, version = self._model_source()
            if version != self._version:
                self._cache.clear()
                self._version = version
            now = self._clock()
            rows = self._rows(source, machines, fetch)
            records = [self._record(source, m, rows.get(m), now, model, version) for m in machines]
            if self.history is not None:
                for record in records:
                    self.history.observe(record, now)
        public = [{k: v for k, v in r.items() if k != "inputs"} for r in records]
        return {"source": source, "advisory_only": True, "warning": WARNING, "computed_at": _iso(now),
                "model_version": version, "stale_after_seconds": self.stale_after, "machines": public,
                "history": self.history.health() if self.history else None}


def configured_machines() -> list[str]:
    try:
        from app.services.wokwi import load_wokwi_config
        return list(load_wokwi_config()["machines"].values())
    except Exception:  # configuration illisible : valeurs documentées du projet
        return ["M1", "M2", "M3", "M4"]


def _configured_stale_after() -> float:
    try:
        from app.services.wokwi import load_wokwi_config
        return float(load_wokwi_config()["stream"]["stale_after_seconds"])
    except Exception:
        return STALE_AFTER_SECONDS


@lru_cache(maxsize=1)
def get_predictor() -> LivePredictor:
    return LivePredictor(ModelCache().get, PredictionHistory.from_env(), stale_after=_configured_stale_after())
