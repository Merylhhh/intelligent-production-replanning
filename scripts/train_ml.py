"""Entraîne une nouvelle version du Random Forest. N'accède pas à PostgreSQL.

Exemple : python scripts/train_ml.py
          python scripts/train_ml.py --external-csv sensor_readings.csv
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.ml import model_manager
from app.ml.data_loader import load_export
from app.ml.train import train


def main() -> int:
    parser = argparse.ArgumentParser(description="Entraîne le modèle sur données simulées.")
    parser.add_argument("--seconds", type=int, default=1200, help="Durée de chaque exécution simulée.")
    parser.add_argument("--external-csv", type=Path,
                        help="Export PostgreSQL utilisé comme évaluation supplémentaire, jamais pour entraîner.")
    args = parser.parse_args()
    if args.seconds < 60:
        parser.error("--seconds doit être supérieur ou égal à 60")
    external = load_export(args.external_csv) if args.external_csv else None
    version = train(seconds=args.seconds, external=external)
    _, metadata, result = model_manager.load()
    print(metadata["warning"])
    print(f"Version {version} : {metadata['train_rows']} lignes d'entraînement, {metadata['test_rows']} de test")
    for name, scores in result["models"].items():
        print(f"{name}: accuracy={scores['accuracy']:.4f} macro_f1={scores['macro_f1']:.4f} "
              f"fausses_alarmes={scores['episodes']['false_alarms']}")
    print(json.dumps(result["errors"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
