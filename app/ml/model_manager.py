"""Versions de modèles : jamais écrasées, intégrité et version scikit-learn vérifiées.

joblib exécute du code au chargement : ne charger que des artefacts produits localement.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import joblib
import sklearn

from app.ml.preprocessing import CLASSES, FEATURES

DEFAULT_ROOT = Path(__file__).resolve().parent / "artifacts"
WARNING = ("Modèle entraîné et évalué uniquement sur des données simulées (GENERATOR). "
           "Ces performances ne sont pas validées sur une usine réelle.")


class ModelUnavailable(RuntimeError):
    pass


def artifact_root() -> Path:
    return Path(os.getenv("ML_ARTIFACT_DIR") or DEFAULT_ROOT)


def _write(path: Path, content: dict) -> None:
    path.write_text(json.dumps(content, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")


def save(model, metadata: dict, evaluation: dict, root: Path | None = None) -> str:
    root = Path(root or artifact_root())
    version = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    folder = root / version
    folder.mkdir(parents=True, exist_ok=False)
    joblib.dump(model, folder / "model.joblib", compress=3)
    _write(folder / "metadata.json", {
        **metadata, "version": version, "warning": WARNING, "classes": CLASSES,
        "features": FEATURES, "sklearn_version": sklearn.__version__,
        "sha256": hashlib.sha256((folder / "model.joblib").read_bytes()).hexdigest()})
    _write(folder / "evaluation.json", {"warning": WARNING, **evaluation})
    # Publication atomique, après écriture complète de la version.
    temporary = root / "active.json.tmp"
    _write(temporary, {"version": version})
    temporary.replace(root / "active.json")
    return version


def load(root: Path | None = None) -> tuple[object, dict, dict]:
    """Retourne (modèle, métadonnées, évaluation) de la version active."""
    root = Path(root or artifact_root())
    try:
        folder = root / json.loads((root / "active.json").read_text(encoding="utf-8"))["version"]
        metadata = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
        evaluation = json.loads((folder / "evaluation.json").read_text(encoding="utf-8"))
        content = (folder / "model.joblib").read_bytes()
    except (OSError, ValueError, KeyError) as exc:
        raise ModelUnavailable("Aucun modèle entraîné disponible.") from exc
    if hashlib.sha256(content).hexdigest() != metadata["sha256"]:
        raise ModelUnavailable("Artefact modifié ou corrompu : réentraîner le modèle.")
    if metadata["sklearn_version"] != sklearn.__version__:
        raise ModelUnavailable("Version scikit-learn différente : réentraîner le modèle.")
    if metadata["features"] != FEATURES:
        raise ModelUnavailable("Liste de variables différente : réentraîner le modèle.")
    return joblib.load(folder / "model.joblib"), metadata, evaluation
