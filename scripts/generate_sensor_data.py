r"""Génère hors ligne de la télémétrie reproductible dans PostgreSQL.

Exemple : .\.venv\Scripts\python.exe scripts/generate_sensor_data.py --minutes 60 --speed 60
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services.sensor_generator import SensorGenerator, ingest_generated
from app.services.wokwi import load_wokwi_config


def parse_args() -> argparse.Namespace:
    config = load_wokwi_config()
    parser = argparse.ArgumentParser(description="Insère de la télémétrie de secours sans MQTT ni réseau.")
    parser.add_argument("--minutes", type=int, default=60, help="Durée simulée (défaut : 60 minutes).")
    parser.add_argument("--machines", default=",".join(config["machines"]),
                        help="Alias séparés par des virgules, par exemple M1,M2.")
    parser.add_argument("--seed", type=int, default=42, help="Graine reproductible (défaut : 42).")
    parser.add_argument("--speed", type=float, default=60,
                        help="Secondes simulées par seconde réelle (défaut : 60).")
    parser.add_argument("--dry-run", action="store_true", help="Simule les valeurs sans connexion ni écriture en base.")
    args = parser.parse_args()
    aliases = [alias.strip() for alias in args.machines.split(",") if alias.strip()]
    if args.minutes < 1:
        parser.error("--minutes doit être supérieur ou égal à 1")
    if args.speed <= 0:
        parser.error("--speed doit être strictement positif")
    if not aliases or len(set(aliases)) != len(aliases):
        parser.error("--machines doit contenir au moins un alias unique")
    unknown = sorted(set(aliases) - set(config["machines"]))
    if unknown:
        parser.error("Machines inconnues : " + ", ".join(unknown))
    args.aliases = aliases
    return args


def main() -> int:
    args = parse_args()
    config = load_wokwi_config()
    machine_ids = [config["machines"][alias] for alias in args.aliases]
    generator = SensorGenerator(args.aliases, args.seed)
    ticks = args.minutes * 60
    counts = {"normal": 0, **{fault: 0 for fault in ("thermique", "vibration", "arret")}}
    batches = []

    if args.dry_run:
        start = datetime.now(timezone.utc)
        for tick in range(ticks):
            readings = generator.readings(start + timedelta(seconds=tick), 0)
            for reading in readings:
                counts[reading.fault_label or "normal"] += 1
        print(f"Simulation à blanc : {ticks * len(machine_ids)} mesures, machines={','.join(args.aliases)}, seed={args.seed}.")
        print("Vérités terrain : " + ", ".join(f"{label}={count}" for label, count in counts.items()))
        print("Aucune connexion à PostgreSQL et aucune donnée modifiée.")
        return 0

    from sqlalchemy import func, select
    from app.database.database import session_factory
    from app.models.entities import SensorReadingRow
    with session_factory()() as session:
        latest = session.scalar(select(func.max(SensorReadingRow.observed_at))
                                .where(SensorReadingRow.source == "GENERATOR"))
    start = max(datetime.now(timezone.utc), latest + timedelta(seconds=1) if latest else datetime.now(timezone.utc))
    print(f"Génération de {ticks * len(machine_ids)} mesures dans PostgreSQL (source=GENERATOR). Ctrl+C pour arrêter.")
    wall_interval = 1.0 / args.speed
    for tick in range(ticks):
        readings = generator.readings(start + timedelta(seconds=tick), 0)
        batches.extend(readings)
        for reading in readings:
            counts[reading.fault_label or "normal"] += 1
        if (tick + 1) % 60 == 0 or tick + 1 == ticks:
            result = ingest_generated(batches)
            print(f"{tick + 1}/{ticks} s simulées · {result['created']} mesures ajoutées · {len(result['alerts'])} alerte(s)")
            batches.clear()
        if wall_interval > 0:
            time.sleep(wall_interval)
    print("Terminé. Vérités terrain : " + ", ".join(f"{label}={count}" for label, count in counts.items()))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("Arrêt demandé; les lots déjà validés restent en base.")
        raise SystemExit(130)
