"""Deux origines explicites : générateur hors base, ou export CSV PostgreSQL."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

MACHINES = ("M1", "M2", "M3", "M4")
# Date fixe : les séries hors base sont identiques d'une exécution à l'autre.
EPOCH = datetime(2026, 1, 5, tzinfo=timezone.utc)


def generate_runs(seeds, seconds: int = 1200) -> pd.DataFrame:
    """Séries SIMULÉES avec le SensorGenerator du projet, sans écriture en base.

    Aucune alerte ni événement n'est créé. run_id = graine, unité de séparation.
    """
    from app.services.sensor_generator import SensorGenerator

    records = []
    for seed in seeds:
        generator = SensorGenerator(list(MACHINES), seed)
        for tick in range(seconds):
            stamp = EPOCH + timedelta(seconds=tick)
            for r in generator.readings(stamp, 0):
                records.append(dict(
                    id=f"offline:{seed}:{tick}:{r.machine_id}", run_id=seed, tick=tick,
                    machine_id=r.machine_id, source="GENERATOR", timestamp=stamp,
                    temperature_c=r.temperature_c, vibration_mm_s=r.vibration_mm_s,
                    current_a=r.current_a,
                    acceleration_x_m_s2=r.acceleration_x_m_s2,
                    acceleration_y_m_s2=r.acceleration_y_m_s2,
                    acceleration_z_m_s2=r.acceleration_z_m_s2,
                    accel_amplitude=r.accel_amplitude, cycle_time_s=r.cycle_time_s,
                    pieces_per_min=r.pieces_per_min, running=r.running,
                    fault_label=r.fault_label, fault_id=r.fault_id))
    return pd.DataFrame(records)


def load_export(path: Path) -> pd.DataFrame:
    """CSV de scripts/export_dataset.py ; les cellules vides restent inconnues."""
    return pd.read_csv(path, encoding="utf-8-sig")
