"""Prédiction consultative ; abstention si une variable manque."""
from __future__ import annotations

import pandas as pd

from app.ml.model_manager import WARNING
from app.ml.preprocessing import feature_frame


def predict(model, readings: list[dict]) -> list[dict]:
    """readings utilise les noms du contrat Reading. Aucune écriture, aucun événement.

    Les probabilités sont des parts de vote des arbres, non calibrées.
    """
    if not readings:
        return []
    x = feature_frame(pd.DataFrame(readings))
    results = []
    for position in range(len(x)):
        row = x.iloc[[position]]
        missing = [name for name in row.columns if pd.isna(row[name].iloc[0])]
        result = {"status": "INSUFFICIENT_DATA", "predicted_class": None, "probabilities": None,
                  "missing_features": missing, "advisory_only": True, "warning": WARNING}
        if not missing:
            votes = model.predict_proba(row)[0]
            probabilities = {str(c): float(p) for c, p in zip(model.classes_, votes)}
            result.update(status="OK", probabilities=probabilities,
                          predicted_class=max(probabilities, key=probabilities.get))
        results.append(result)
    return results
