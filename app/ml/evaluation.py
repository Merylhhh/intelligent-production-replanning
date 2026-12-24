"""Métriques par mesure et par épisode, plus analyse des erreurs."""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix

from app.ml.preprocessing import CLASSES


def row_metrics(y_true, y_pred) -> dict:
    report = classification_report(y_true, y_pred, labels=CLASSES, output_dict=True, zero_division=0)
    return {
        "rows": len(y_true),
        "accuracy": float(accuracy_score(y_true, y_pred)),
        "macro_precision": report["macro avg"]["precision"],
        "macro_recall": report["macro avg"]["recall"],
        "macro_f1": report["macro avg"]["f1-score"],
        "per_class": {c: report[c] for c in CLASSES},
        "confusion_matrix": {"labels": CLASSES,
                             "values": confusion_matrix(y_true, y_pred, labels=CLASSES).tolist()},
    }


def episode_metrics(meta: pd.DataFrame, y_true, y_pred) -> dict:
    """Épisode = (run, machine, fault_id). Délai = mesures avant la bonne classe.

    Fausse alarme = série de prédictions anormales qui débute sur une mesure normale.
    """
    frame = meta[["run_id", "machine_id", "tick", "fault_id"]].copy()
    frame["true"], frame["pred"] = list(y_true), list(y_pred)
    delays = {c: [] for c in CLASSES[1:]}
    totals = dict.fromkeys(CLASSES[1:], 0)
    anomalies = frame[frame["true"] != "normal"]
    for _, episode in anomalies.groupby(["run_id", "machine_id", "fault_id"], sort=False):
        episode = episode.sort_values("tick")
        label = episode["true"].iloc[0]
        totals[label] += 1
        hits = np.flatnonzero((episode["pred"] == label).to_numpy())
        if len(hits):
            delays[label].append(int(hits[0]))
    ordered = frame.sort_values(["run_id", "machine_id", "tick"])
    alarm = ordered["pred"] != "normal"
    previous = alarm.groupby([ordered["run_id"], ordered["machine_id"]]).shift(fill_value=False)
    false_alarms = int((alarm & ~previous & (ordered["true"] == "normal")).sum())
    return {
        "false_alarms": false_alarms,
        "per_class": {c: {
            "episodes": totals[c], "detected": len(delays[c]),
            "mean_delay_samples": float(np.mean(delays[c])) if delays[c] else None,
        } for c in CLASSES[1:]},
    }


def error_analysis(x: pd.DataFrame, meta: pd.DataFrame, y_true, y_pred) -> dict:
    """Confusions, position dans l'épisode et valeurs médianes des mesures mal classées."""
    frame = meta[["run_id", "machine_id", "tick", "fault_id"]].copy()
    frame["true"], frame["pred"] = list(y_true), list(y_pred)
    frame = frame.sort_values(["run_id", "machine_id", "tick"])
    frame["position"] = frame.groupby(["run_id", "machine_id", "fault_id"]).cumcount()
    wrong = frame[frame["true"] != frame["pred"]]
    groups = []
    for (true, pred), group in wrong.groupby(["true", "pred"]):
        values = x.loc[group.index]
        groups.append({
            "true": true, "predicted": pred, "count": len(group),
            "median_position_in_episode": None if true == "normal" else float(group["position"].median()),
            "median_temperature_c": float(values["temperature_c"].median()),
            "median_vibration_mm_s": float(values["vibration_mm_s"].median()),
        })
    return {"errors": len(wrong), "groups": sorted(groups, key=lambda g: -g["count"])}
