"""Export telemetry rows from PostgreSQL to a CSV, preserving missing values."""
from __future__ import annotations

import argparse
import csv
import math
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from app.config import load_settings
from app.models.entities import SensorReadingRow


FIELDS = [
    "id", "machine_id", "source", "timestamp", "time", "temperature_c",
    "acceleration_x_m_s2", "acceleration_y_m_s2", "acceleration_z_m_s2",
    "accel_x", "accel_y", "accel_z", "accel_amplitude", "vibration_mm_s",
    "current_a", "current", "cycle_time_s", "pieces_per_min", "running",
    "fault_label", "fault_id", "ewma",
]


def export_record(row: SensorReadingRow) -> dict[str, Any]:
    payload = row.payload or {}
    ax = payload.get("acceleration_x_m_s2", payload.get("accel_x"))
    ay = payload.get("acceleration_y_m_s2", payload.get("accel_y"))
    az = payload.get("acceleration_z_m_s2", payload.get("accel_z"))
    amplitude = payload.get("accel_amplitude")
    if amplitude is None and ax is not None and ay is not None and az is not None:
        amplitude = math.sqrt(ax ** 2 + ay ** 2 + (az - 9.81) ** 2)
    current = payload.get("current_a", payload.get("current"))
    analysis = row.analysis or {}
    return {
        "id": row.id, "machine_id": row.machine_id, "source": row.source,
        "timestamp": row.observed_at.isoformat(), "time": row.planning_time,
        "temperature_c": payload.get("temperature_c"),
        "acceleration_x_m_s2": ax, "acceleration_y_m_s2": ay, "acceleration_z_m_s2": az,
        "accel_x": ax, "accel_y": ay, "accel_z": az, "accel_amplitude": amplitude,
        "vibration_mm_s": payload.get("vibration_mm_s"), "current_a": current, "current": current,
        "cycle_time_s": payload.get("cycle_time_s"), "pieces_per_min": payload.get("pieces_per_min"),
        "running": payload.get("running"), "fault_label": row.fault_label, "fault_id": row.fault_id,
        "ewma": analysis.get("ewma"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Exporte les mesures de capteurs PostgreSQL en CSV.")
    parser.add_argument("--output", type=Path, default=ROOT / "data" / "exports" / "sensor_readings.csv",
                        help="Fichier CSV de sortie (défaut : data/exports/sensor_readings.csv).")
    args = parser.parse_args()
    engine = create_engine(load_settings().database_url, hide_parameters=True)
    try:
        with Session(engine) as session:
            rows = list(session.scalars(select(SensorReadingRow).order_by(
                SensorReadingRow.observed_at, SensorReadingRow.machine_id, SensorReadingRow.id)))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(export_record(row) for row in rows)
        print(f"{len(rows)} mesures exportées vers {args.output}")
        print("Les valeurs absentes restent vides; aucune donnée PostgreSQL n’a été modifiée.")
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
