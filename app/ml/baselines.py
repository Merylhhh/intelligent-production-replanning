"""Détecteurs de référence, rejoués sans base avec le code existant du projet."""
from __future__ import annotations

import pandas as pd


def existing_detector(rows: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """Rejoue ewma.evaluate puis TelemetryService._evaluate_wokwi par flux.

    Retourne (classe selon EWMA+règles, alarme EWMA température seule). Les états
    incluent l'hystérésis : une alarme reste active jusqu'au retour confirmé.
    """
    from app.monitoring.ewma import evaluate
    from app.schemas.telemetry import MonitorConfig, Reading
    from app.services.telemetry_service import TelemetryService
    from app.services.wokwi import load_wokwi_config

    config = MonitorConfig(**load_wokwi_config()["ewma"])
    # _evaluate_wokwi n'utilise la session que pour une alerte persistée : aucune ici.
    service = TelemetryService.__new__(TelemetryService)
    combined = pd.Series("normal", index=rows.index, dtype=object)
    ewma_only = pd.Series(False, index=rows.index)
    fields = ["machine_id", "source", "temperature_c", "vibration_mm_s", "current_a",
              "acceleration_x_m_s2", "acceleration_y_m_s2", "acceleration_z_m_s2",
              "accel_amplitude", "cycle_time_s", "pieces_per_min", "running"]
    for (run, machine), stream in rows.groupby(["run_id", "machine_id"], sort=False):
        state = None
        for index, row in stream.sort_values("tick").iterrows():
            values = {name: row[name] for name in fields}
            values["running"] = bool(values["running"])
            reading = Reading(id=row["id"], timestamp=row["timestamp"].to_pydatetime(), time=0, **values)
            result = service._evaluate_wokwi(reading, config, state, evaluate(reading, config, state))
            state = result.state
            active = {key for key, value in state.get("wokwi_faults", {}).items() if value.get("active")}
            if "running" in active:
                combined[index] = "arret"
            elif active & {"vibration", "accel_amplitude"}:
                combined[index] = "vibration"
            elif "temperature" in active or state.get("ewma_active"):
                combined[index] = "thermique"
            ewma_only[index] = bool(state.get("ewma_active"))
    return combined, ewma_only


def simple_rule(x: pd.DataFrame) -> pd.Series:
    """Trois seuils choisis en lisant le générateur : mesure la facilité de la tâche."""
    out = pd.Series("normal", index=x.index, dtype=object)
    out[x["temperature_c"] > 67] = "thermique"
    out[x["vibration_mm_s"] > 6] = "vibration"
    out[x["running"] == 0] = "arret"
    return out
