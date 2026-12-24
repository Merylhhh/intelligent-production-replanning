"""Nettoyage et sélection des variables. Aucune valeur inconnue n'est remplacée."""
from __future__ import annotations

import numpy as np
import pandas as pd

CLASSES = ["normal", "thermique", "vibration", "arret"]

# Bornes reprises du contrat app.schemas.telemetry.Reading.
BOUNDS = {
    "temperature_c": (-50, 500),
    "vibration_mm_s": (0, 100),
    "current_a": (0, 1000),
    "acceleration_x_m_s2": (-200, 200),
    "acceleration_y_m_s2": (-200, 200),
    "acceleration_z_m_s2": (-200, 200),
    "accel_amplitude": (0, 400),
    "cycle_time_s": (0, 86400),
    "pieces_per_min": (0, 100000),
    "running": (0, 1),
}
# Liste blanche : fault_label, fault_id, identifiants, dates, source, machine_id
# et EWMA ne peuvent pas devenir des variables explicatives.
FEATURES = list(BOUNDS)


def _number(value) -> float:
    if isinstance(value, str):
        value = {"true": 1, "false": 0, "": None}.get(value.strip().lower(), value)
    if value is None:
        return np.nan
    try:
        return float(value)
    except (TypeError, ValueError):
        return np.nan


def feature_frame(rows: pd.DataFrame) -> pd.DataFrame:
    """Variables typées ; absent, illisible, infini ou hors bornes devient NaN."""
    out = pd.DataFrame(index=rows.index)
    for name, (low, high) in BOUNDS.items():
        values = rows[name].map(_number) if name in rows else pd.Series(np.nan, index=rows.index)
        values = values.astype(float)
        out[name] = values.where(values.between(low, high))
    # Amplitude recalculée comme dans le projet, uniquement avec les trois axes.
    x, y, z = (out[f"acceleration_{a}_m_s2"] for a in "xyz")
    out["accel_amplitude"] = np.sqrt(x**2 + y**2 + (z - 9.81) ** 2)
    return out


def prepare_training(rows: pd.DataFrame) -> tuple[pd.DataFrame, pd.Series, pd.DataFrame, dict]:
    """Retourne X, y, les métadonnées (hors features) et le bilan du nettoyage."""
    missing = {"id", "source", "machine_id", "timestamp", "fault_label"} - set(rows.columns)
    if missing:
        raise ValueError(f"Colonnes obligatoires absentes : {sorted(missing)}")
    report = {"input": len(rows)}

    def keep(mask, reason):
        nonlocal rows
        report[reason] = int((~mask).sum())
        rows = rows[mask]

    keep(rows["source"] == "GENERATOR", "not_generator")
    keep(rows["fault_label"].isin(CLASSES), "unlabelled")
    keep(~rows.duplicated("id"), "duplicate_id")
    # Deux exécutions simulées distinctes peuvent partager les mêmes horodatages.
    observation = [c for c in ("run_id", "machine_id", "source", "timestamp") if c in rows]
    keep(~rows.duplicated(observation), "duplicate_observation")
    rows = rows.reset_index(drop=True)
    x = feature_frame(rows)
    complete = x.notna().all(axis=1)
    coherent = ~((x["running"] == 0) & (x["pieces_per_min"] > 0))
    report["incomplete_or_invalid"] = int((~complete).sum())
    report["incoherent_stop_with_production"] = int((complete & ~coherent).sum())
    mask = complete & coherent
    report["kept"] = int(mask.sum())
    meta = rows[mask].drop(columns=[c for c in FEATURES if c in rows]).reset_index(drop=True)
    return x[mask].reset_index(drop=True), rows.loc[mask, "fault_label"].reset_index(drop=True), meta, report
