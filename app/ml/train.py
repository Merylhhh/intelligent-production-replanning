"""Entraînement : graines disjointes, validation croisée groupée par exécution."""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.inspection import permutation_importance
from sklearn.model_selection import GridSearchCV, GroupKFold

from app.ml import baselines, evaluation, model_manager
from app.ml.data_loader import generate_runs
from app.ml.preprocessing import BOUNDS, FEATURES, prepare_training

TRAIN_SEEDS = tuple(range(101, 109))
TEST_SEEDS = (301, 302, 303)
GRID = {"max_depth": [8, None], "min_samples_leaf": [1, 5]}
# Écart-type du bruit de robustesse (facteur 1), dans l'unité de chaque capteur.
NOISE_SCALES = {"temperature_c": 2.0, "vibration_mm_s": 0.5, "current_a": 0.8,
                "acceleration_x_m_s2": 0.3, "acceleration_y_m_s2": 0.3, "acceleration_z_m_s2": 0.2}


def fit(x: pd.DataFrame, y: pd.Series, groups: pd.Series, *, grid=GRID, trees=100, folds=4):
    search = GridSearchCV(
        RandomForestClassifier(n_estimators=trees, class_weight="balanced", random_state=42),
        grid, scoring="f1_macro", cv=GroupKFold(n_splits=folds))
    search.fit(x, y, groups=groups)
    summary = {
        "best_params": search.best_params_, "cv_macro_f1": float(search.best_score_), "folds": folds,
        "candidates": [{"params": p, "mean": float(m), "std": float(s)} for p, m, s in zip(
            search.cv_results_["params"], search.cv_results_["mean_test_score"],
            search.cv_results_["std_test_score"])],
    }
    return search.best_estimator_, summary


def add_noise(x: pd.DataFrame, factor: float, seed: int) -> pd.DataFrame:
    """Bruit gaussien additif qui respecte les bornes du contrat Reading.

    Une valeur qui franchit une borne est réfléchie vers l'intérieur
    (-0,6 mm/s devient 0,6) : un écrêtage produirait à la place une masse de
    zéros exacts. L'écrêtage final ne sert que de garde-fou si l'excursion
    dépasse toute la plage. Les axes d'accélération peuvent être négatifs.
    L'amplitude est recalculée depuis les axes bruités. cycle_time_s,
    pieces_per_min et running ne sont pas bruités.
    """
    rng = np.random.default_rng(seed)
    noisy = x.copy()
    for name, scale in NOISE_SCALES.items():
        low, high = BOUNDS[name]
        values = noisy[name] + rng.normal(0, scale * factor, len(noisy))
        values = values.where(~(values < low), 2 * low - values)
        values = values.where(~(values > high), 2 * high - values)
        noisy[name] = values.clip(low, high)
    noisy["accel_amplitude"] = np.sqrt(
        noisy["acceleration_x_m_s2"] ** 2 + noisy["acceleration_y_m_s2"] ** 2
        + (noisy["acceleration_z_m_s2"] - 9.81) ** 2).clip(*BOUNDS["accel_amplitude"])
    return noisy


def noise_robustness(model, x, y, meta) -> list[dict]:
    """Compare les trois détecteurs sur le même test bruité."""
    results = []
    for factor in (1, 2, 4):
        noisy = add_noise(x, factor, seed=factor)
        predictions = {"random_forest": pd.Series(model.predict(noisy)),
                       "existing_rules_ewma": baselines.existing_detector(noisy.join(meta))[0],
                       "simple_rule": baselines.simple_rule(noisy)}
        results.append({"noise_factor": factor, "models": {name: {
            "macro_f1": evaluation.row_metrics(y, p)["macro_f1"],
            "false_positive_rate_normal": float((p[y == "normal"] != "normal").mean()),
        } for name, p in predictions.items()}})
    return results


def train(train_seeds=TRAIN_SEEDS, test_seeds=TEST_SEEDS, seconds: int = 1200,
          *, root=None, external: pd.DataFrame | None = None, grid=GRID, trees=100) -> str:
    if set(train_seeds) & set(test_seeds):
        raise ValueError("Les graines d'entraînement et de test doivent être disjointes.")
    x, y, meta, cleaning = prepare_training(generate_runs(train_seeds, seconds))
    raw_test = generate_runs(test_seeds, seconds)
    x_test, y_test, meta_test, cleaning_test = prepare_training(raw_test)
    model, search = fit(x, y, meta["run_id"], grid=grid, trees=trees,
                        folds=min(4, len(train_seeds)))

    # Le test n'intervient qu'après le choix des hyperparamètres.
    replay = x_test.join(meta_test)
    combined, ewma_alarm = baselines.existing_detector(replay)
    predictions = {"random_forest": pd.Series(model.predict(x_test)),
                   "existing_rules_ewma": combined,
                   "simple_rule": baselines.simple_rule(x_test)}
    models = {name: {**evaluation.row_metrics(y_test, p),
                     "episodes": evaluation.episode_metrics(meta_test, y_test, p)}
              for name, p in predictions.items()}
    ewma_labels = pd.Series(np.where(ewma_alarm, "thermique", "normal"))
    thermal = (y_test == "thermique")
    ewma = {
        "thermal_row_recall": float(ewma_alarm[thermal].mean()),
        "normal_rows_in_alarm": float(ewma_alarm[y_test == "normal"].mean()),
        "thermal_episodes": evaluation.episode_metrics(meta_test, y_test, ewma_labels)["per_class"]["thermique"],
    }
    permutation = permutation_importance(model, x_test, y_test, scoring="f1_macro",
                                         n_repeats=3, random_state=42)
    result = {
        "models": models, "ewma_temperature_only": ewma,
        "errors": evaluation.error_analysis(x_test, meta_test, y_test, predictions["random_forest"]),
        "feature_importance": {"impurity": dict(zip(FEATURES, map(float, model.feature_importances_))),
                               "permutation_test": dict(zip(FEATURES, map(float, permutation.importances_mean)))},
        "noise_robustness": noise_robustness(model, x_test, y_test, meta_test),
    }
    if external is not None:
        x_ext, y_ext, _, cleaning_ext = prepare_training(external)
        if len(y_ext) == 0:
            raise ValueError("L'export ne contient aucune ligne GENERATOR exploitable.")
        result["external_generator_export"] = {
            "cleaning": cleaning_ext, **evaluation.row_metrics(y_ext, model.predict(x_ext))}
    counts = lambda values: {k: int(v) for k, v in values.value_counts().items()}
    metadata = {
        "data_origin": "SIMULATED_BY_SensorGenerator_OFFLINE", "source": "GENERATOR",
        "train_seeds": list(train_seeds), "test_seeds": list(test_seeds), "seconds_per_run": seconds,
        "train_rows": len(y), "test_rows": len(y_test),
        "train_class_counts": counts(y), "test_class_counts": counts(y_test),
        "cleaning": {"train": cleaning, "test": cleaning_test},
        "search": search, "n_estimators": trees,
    }
    return model_manager.save(model, metadata, result, root)
