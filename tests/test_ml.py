"""Tests du pipeline ML, sans base ; exécutables avec unittest ou pytest."""
import importlib
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from app.ml import baselines, evaluation, model_manager, preprocessing
from app.ml.predict import predict
from app.ml.train import fit, noise_robustness, train


def has(module):
    try:
        importlib.import_module(module)
        return True
    except ImportError:
        return False


def sample(n=80):
    """Données de test minimales, construites à la main (pas de performance mesurée dessus)."""
    rows = []
    for i in range(n):
        label = preprocessing.CLASSES[i % 4]
        stop = label == "arret"
        rows.append(dict(
            id=str(i), source="GENERATOR", machine_id="M1", timestamp=i, fault_label=label,
            fault_id=None, run_id=i // 20, temperature_c=90 if label == "thermique" else 65,
            vibration_mm_s=8 if label == "vibration" else 2, current_a=0 if stop else 12,
            acceleration_x_m_s2=0.0, acceleration_y_m_s2=0.0, acceleration_z_m_s2=9.81,
            accel_amplitude=0.0, cycle_time_s=0 if stop else 30,
            pieces_per_min=0 if stop else 2, running=not stop))
    return pd.DataFrame(rows)


class PreprocessingTests(unittest.TestCase):
    def test_labels_never_become_features(self):
        x, _, _, _ = preprocessing.prepare_training(sample())
        self.assertEqual(list(x.columns), preprocessing.FEATURES)
        self.assertFalse({"fault_label", "fault_id", "machine_id", "ewma"} & set(x.columns))

    def test_missing_stays_unknown(self):
        x = preprocessing.feature_frame(pd.DataFrame([{"temperature_c": None, "current_a": "",
                                                       "vibration_mm_s": -1, "running": "False"}]))
        for name in ("temperature_c", "current_a", "vibration_mm_s", "accel_amplitude"):
            self.assertTrue(np.isnan(x[name][0]), name)
        self.assertEqual(x["running"][0], 0)

    def test_runs_sharing_timestamps_are_all_kept(self):
        rows = sample(8)
        rows["run_id"], rows["timestamp"] = [1] * 4 + [2] * 4, [0, 1, 2, 3] * 2
        _, y, _, _ = preprocessing.prepare_training(rows)
        self.assertEqual(len(y), 8)

    def test_cleaning_counts(self):
        rows = sample()
        rows.loc[0, "source"] = "WOKWI"
        rows.loc[1, "fault_label"] = None
        rows.loc[2, "temperature_c"] = None
        rows.loc[3, "pieces_per_min"] = 2  # arrêt avec production
        rows = pd.concat([rows, rows.iloc[[4]]])
        _, y, _, report = preprocessing.prepare_training(rows)
        self.assertEqual(len(y), 76)
        for key in ("not_generator", "unlabelled", "duplicate_id", "incomplete_or_invalid",
                    "incoherent_stop_with_production"):
            self.assertEqual(report[key], 1, key)


class ModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        x, y, meta, _ = preprocessing.prepare_training(sample())
        cls.x = x
        cls.model, _ = fit(x, y, meta["run_id"], grid={"max_depth": [4]}, trees=10)

    def test_predict_and_abstain(self):
        full = sample().iloc[1].to_dict()
        ok, abstain = predict(self.model, [full, {**full, "current_a": None}])
        self.assertEqual(ok["predicted_class"], "thermique")
        self.assertAlmostEqual(sum(ok["probabilities"].values()), 1)
        self.assertEqual(abstain["status"], "INSUFFICIENT_DATA")
        self.assertIsNone(abstain["predicted_class"])
        self.assertEqual(abstain["missing_features"], ["current_a"])

    def test_save_load_and_integrity(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with self.assertRaises(model_manager.ModelUnavailable):
                model_manager.load(root)
            version = model_manager.save(self.model, {}, {}, root)
            loaded, metadata, _ = model_manager.load(root)
            np.testing.assert_array_equal(loaded.predict(self.x), self.model.predict(self.x))
            self.assertIn("simulées", metadata["warning"])
            (root / version / "model.joblib").write_bytes(b"corrompu")
            with self.assertRaises(model_manager.ModelUnavailable):
                model_manager.load(root)


class NoiseTests(unittest.TestCase):
    def test_noisy_data_respects_sensor_bounds(self):
        from app.ml.train import NOISE_SCALES, add_noise

        x, _, _, _ = preprocessing.prepare_training(sample(4000))
        x.loc[:99, "vibration_mm_s"] = 0.0  # cas limite : machine arrêtée
        noisy = add_noise(x, 4, seed=4)
        for name, (low, high) in preprocessing.BOUNDS.items():
            self.assertTrue(noisy[name].between(low, high).all(), name)
        for name in NOISE_SCALES:
            self.assertFalse((noisy[name] == x[name]).all(), name)
        # Pas d'accumulation artificielle sur la borne.
        self.assertFalse((noisy["vibration_mm_s"] == 0).any())
        self.assertFalse((noisy["current_a"] == 0).any())


@unittest.skipUnless(has("pydantic") and has("sqlalchemy"), "dépendances du backend absentes")
class NoiseDetectorTests(unittest.TestCase):
    def test_negative_vibration_case_reaches_existing_detector(self):
        rows = sample(400)
        rows["run_id"], rows["tick"] = 1, range(len(rows))
        rows["timestamp"] = pd.date_range("2026-01-05", periods=len(rows), freq="s", tz="UTC")
        rows["vibration_mm_s"] = 0.0  # tout bruit négatif franchit la borne
        x, y, meta, _ = preprocessing.prepare_training(rows)
        model, _ = fit(x, y, pd.Series(np.arange(len(y)) // 100), grid={"max_depth": [4]}, trees=5)
        # Le bruit non borné du facteur 1 (graine 1) produit bien des négatifs.
        rng = np.random.default_rng(1)
        rng.normal(0, 2.0, len(x))  # tirage de la température, effectué en premier
        self.assertLess((x["vibration_mm_s"] + rng.normal(0, 0.5, len(x))).min(), 0)

        # Chemin réel : noise_robustness -> existing_detector -> Reading.
        results = noise_robustness(model, x, y, meta)

        self.assertEqual([r["noise_factor"] for r in results], [1, 2, 4])
        from app.ml.train import add_noise
        noisy = add_noise(x, 1, seed=1)
        self.assertGreaterEqual(noisy["vibration_mm_s"].min(), 0)
        combined, _ = baselines.existing_detector(noisy.join(meta))
        self.assertEqual(len(combined), len(x))


class EvaluationTests(unittest.TestCase):
    def test_episode_delay_and_false_alarms(self):
        meta = pd.DataFrame({"run_id": 1, "machine_id": "M1", "tick": range(6),
                             "fault_id": [None, "a", "a", "a", None, None]})
        truth = ["normal", "thermique", "thermique", "thermique", "normal", "normal"]
        pred = ["vibration", "normal", "thermique", "thermique", "thermique", "normal"]
        result = evaluation.episode_metrics(meta, truth, pred)
        self.assertEqual(result["per_class"]["thermique"]["mean_delay_samples"], 1)
        self.assertEqual(result["false_alarms"], 1)


@unittest.skipUnless(has("pydantic") and has("sqlalchemy"), "dépendances du backend absentes")
class PipelineTests(unittest.TestCase):
    def test_generator_to_artifact(self):
        with tempfile.TemporaryDirectory() as folder:
            train((1, 2), (3,), 120, root=Path(folder), grid={"max_depth": [4]}, trees=5)
            _, metadata, result = model_manager.load(Path(folder))
            self.assertEqual(metadata["train_rows"], 960)
            self.assertIn("existing_rules_ewma", result["models"])

    def test_seeds_must_differ(self):
        with self.assertRaises(ValueError):
            train((1,), (1,), 60)


if __name__ == "__main__":
    unittest.main()
