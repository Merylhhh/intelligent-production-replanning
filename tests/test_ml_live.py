"""Prédiction automatique : logique pure, sans base ni réseau ; unittest ou pytest."""
import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier

from app.ml.live import (FOUR_MACHINES_DIRECT_ABSENT, LivePredictor, ModelCache, PredictionHistory,
                         RAW_FEATURES, diagnose)
from app.ml.preprocessing import FEATURES, feature_frame

T0 = datetime(2026, 1, 5, 8, 0, 0, tzinfo=timezone.utc)
MACHINES = ["M1", "M2", "M3", "M4"]


def complete(**changes) -> dict:
    values = dict(temperature_c=65.0, vibration_mm_s=2.0, current_a=12.0, acceleration_x_m_s2=0.1,
                  acceleration_y_m_s2=0.1, acceleration_z_m_s2=9.81, cycle_time_s=30.0,
                  pieces_per_min=2.0, running=True)
    values.update(changes)
    return values


def small_model():
    """Modèle d'essai sur 4 profils construits à la main : aucune performance n'en est déduite."""
    profiles = {"normal": complete(), "thermique": complete(temperature_c=90.0),
                "vibration": complete(vibration_mm_s=8.0, current_a=17.0),
                "arret": complete(temperature_c=40.0, vibration_mm_s=0.0, current_a=0.0, cycle_time_s=0.0,
                                  pieces_per_min=0.0, running=False)}
    rows, labels = [], []
    rng = np.random.default_rng(0)
    for label, base in profiles.items():
        for _ in range(30):
            row = {k: (v + rng.normal(0, .05) if isinstance(v, float) and v else v) for k, v in base.items()}
            rows.append(row)
            labels.append(label)
    return RandomForestClassifier(n_estimators=10, random_state=0).fit(feature_frame(pd.DataFrame(rows)), labels)


class CountingModel:
    def __init__(self, model):
        self.model, self.calls = model, 0
        self.classes_ = model.classes_

    def predict_proba(self, x):
        self.calls += 1
        return self.model.predict_proba(x)


class Clock:
    def __init__(self):
        self.now, self.tick = T0, 0.0

    def __call__(self):
        return self.now

    def monotonic(self):
        return self.tick


class Fixture:
    """Prédicteur, fausse horloge et source de lectures contrôlées."""

    def __init__(self, directory, **history):
        self.clock, self.model = Clock(), CountingModel(small_model())
        self.version, self.fetches, self.data = "v1", 0, {}
        self.history = PredictionHistory(directory, **history)
        self.predictor = LivePredictor(lambda: (self.model, self.version), self.history, stale_after=5.0,
                                       clock=self.clock, monotonic=self.clock.monotonic)

    def put(self, source, machine, reading_id, age=1.0, **payload):
        stamp = self.clock.now - timedelta(seconds=age)
        self.data.setdefault(source, {})[machine] = dict(reading_id=reading_id, observed_at=stamp,
                                                         recorded_at=stamp, payload=payload or complete())

    def fetch(self, source, machines):
        self.fetches += 1
        return {m: r for m, r in self.data.get(source, {}).items() if m in machines}

    def snapshot(self, source="WOKWI"):
        return self.predictor.snapshot(source, MACHINES, self.fetch)

    def lines(self):
        path = self.history.path
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


class DiagnoseTests(unittest.TestCase):
    def test_four_machines_direct_profile_lists_exactly_the_missing_variables(self):
        inputs, absent, invalid, reason = diagnose(
            {"temperature_c": 61.0, "vibration_mm_s": 2.0, "cycle_time_s": 30.1, "running": True})
        self.assertEqual(set(absent), FOUR_MACHINES_DIRECT_ABSENT)
        self.assertEqual((invalid, reason), ([], "MISSING_FEATURES"))
        self.assertIsNone(inputs["current_a"])  # jamais remplacé par zéro
        self.assertEqual(absent, [n for n in FEATURES if n in FOUR_MACHINES_DIRECT_ABSENT])

    def test_invalid_and_incoherent_values(self):
        self.assertEqual(diagnose(complete(vibration_mm_s=-0.6))[2:], (["vibration_mm_s"], "INVALID_VALUES"))
        self.assertEqual(diagnose(complete(acceleration_x_m_s2=500.0))[1:], ([], ["acceleration_x_m_s2", "accel_amplitude"], "INVALID_VALUES"))
        self.assertEqual(diagnose(complete(running=False, pieces_per_min=2.0))[2:],
                         (["running", "pieces_per_min"], "INCOHERENT_VALUES"))
        self.assertIsNone(diagnose(complete())[3])

    def test_only_whitelisted_features_are_read(self):
        leaky = complete(fault_label="thermique", fault_id="f1", machine_id="M1", source="WOKWI", id="x")
        self.assertEqual(diagnose(leaky)[0], diagnose(complete())[0])
        self.assertEqual(list(diagnose(leaky)[0]), FEATURES)
        self.assertEqual(RAW_FEATURES, [n for n in FEATURES if n != "accel_amplitude"])


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.f = Fixture(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_four_machines_fields_and_freshness(self):
        self.f.put("WOKWI", "M1", "wokwi:M1:a", age=1.0)
        self.f.put("WOKWI", "M2", "wokwi:M2:a", age=5.0)   # limite incluse
        self.f.put("WOKWI", "M3", "wokwi:M3:a", age=5.01)  # périmée
        out = self.f.snapshot()  # M4 : aucune lecture
        self.assertTrue(out["advisory_only"])
        self.assertEqual([m["machine_id"] for m in out["machines"]], MACHINES)
        m1, m2, m3, m4 = out["machines"]
        self.assertEqual((m1["status"], m1["freshness"], m1["predicted_class"]), ("OK", "FRESH", "normal"))
        self.assertEqual((m1["source"], m1["reading_id"], m1["age_seconds"]), ("WOKWI", "wokwi:M1:a", 1.0))
        self.assertEqual(m1["observed_at"], (T0 - timedelta(seconds=1)).isoformat())
        self.assertAlmostEqual(sum(m1["probabilities"].values()), 1.0)
        self.assertEqual(m1["vote_share"], max(m1["probabilities"].values()))
        self.assertTrue(all(m["advisory_only"] for m in out["machines"]))
        self.assertEqual(m2["freshness"], "FRESH")
        self.assertEqual((m3["status"], m3["freshness"], m3["predicted_class"]), ("STALE", "STALE", None))
        self.assertEqual((m4["status"], m4["freshness"], m4["reading_id"]), ("NO_DATA", "NO_DATA", None))
        self.assertEqual(self.f.model.calls, 2)  # ni périmée, ni absente n'est prédite
        self.assertNotIn("inputs", m1)

    def test_insufficient_lists_absent_variables_and_never_predicts(self):
        self.f.put("WOKWI", "M2", "wokwi:M2:b", temperature_c=61.0, vibration_mm_s=2.0, cycle_time_s=30.1, running=True)
        m2 = self.f.snapshot()["machines"][1]
        self.assertEqual((m2["status"], m2["reason"], m2["predicted_class"], m2["probabilities"]),
                         ("INSUFFICIENT", "MISSING_FEATURES", None, None))
        self.assertEqual(set(m2["missing_features"]), FOUR_MACHINES_DIRECT_ABSENT)
        self.assertIn("four_machines", m2["diagnosis"])
        self.assertEqual(self.f.model.calls, 0)

    def test_same_reading_is_computed_once_then_new_reading_again(self):
        self.f.put("WOKWI", "M1", "r1")
        first = self.f.snapshot()["machines"][0]
        self.f.clock.tick += 2  # hors mémoire de 1 s : nouvelle interrogation de la base
        again = self.f.snapshot()["machines"][0]
        self.assertEqual((first["newly_computed"], again["newly_computed"]), (True, False))
        self.assertEqual(self.f.model.calls, 1)
        self.f.put("WOKWI", "M1", "r2")
        self.f.clock.tick += 2
        self.assertTrue(self.f.snapshot()["machines"][0]["newly_computed"])
        self.assertEqual(self.f.model.calls, 2)

    def test_database_is_queried_at_most_once_per_second(self):
        self.f.put("WOKWI", "M1", "r1")
        for _ in range(10):
            self.f.snapshot()
        self.assertEqual(self.f.fetches, 1)
        self.f.clock.tick += 1.01
        self.f.snapshot()
        self.assertEqual(self.f.fetches, 2)

    def test_concurrent_sessions_share_one_computation_and_one_history_line(self):
        self.f.put("WOKWI", "M1", "shared")
        barrier, errors = threading.Barrier(8), []

        def session():
            try:
                barrier.wait()
                self.f.snapshot()
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=session) for _ in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(errors, [])
        self.assertEqual(self.f.model.calls, 1)
        self.assertEqual(sum('"machine_id":"M1"' in line for line in self.f.lines()), 1)

    def test_sources_are_never_mixed_or_substituted(self):
        self.f.put("GENERATOR", "M1", "same-id")
        self.f.put("WOKWI", "M1", "same-id", age=60)  # Wokwi muet : le générateur ne le remplace pas
        wokwi, generator = self.f.snapshot("WOKWI"), self.f.snapshot("GENERATOR")
        self.assertEqual((wokwi["machines"][0]["source"], wokwi["machines"][0]["status"]), ("WOKWI", "STALE"))
        self.assertEqual((generator["machines"][0]["source"], generator["machines"][0]["status"]), ("GENERATOR", "OK"))
        self.assertEqual(self.f.model.calls, 1)
        with self.assertRaises(ValueError):
            self.f.snapshot("IMPORTED")
        sources = {json.loads(line)["source"] for line in self.f.lines()}
        self.assertEqual(sources, {"WOKWI", "GENERATOR"})
        records, _ = self.f.history.read(50, source="GENERATOR")
        self.assertTrue(records and all(r["source"] == "GENERATOR" for r in records))

    def test_new_model_version_invalidates_cache(self):
        self.f.put("WOKWI", "M1", "r1")
        self.f.snapshot()
        self.f.version = "v2"
        self.f.clock.tick += 2
        self.assertEqual(self.f.snapshot()["machines"][0]["model_version"], "v2")
        self.assertEqual(self.f.model.calls, 2)

    def test_ground_truth_never_reaches_model_or_history(self):
        self.f.put("WOKWI", "M1", "leak", **complete(fault_label="thermique", fault_id="f1"))
        self.f.snapshot()
        record = json.loads(self.f.lines()[0])
        self.assertEqual(list(record["inputs"]), FEATURES)
        self.assertNotIn("fault", json.dumps(record))
        self.assertEqual(record["predicted_class"], "normal")


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_records_on_change_and_every_300_seconds_only(self):
        f = Fixture(self.dir)
        f.put("WOKWI", "M1", "r1")
        f.snapshot()
        self.assertEqual(len(f.lines()), 4)  # première observation des quatre machines
        for step in range(1, 6):  # 5 lectures nouvelles en 5 s, même état : rien d'écrit
            f.clock.now += timedelta(seconds=1)
            f.clock.tick += 2
            f.put("WOKWI", "M1", f"r{step + 1}")
            f.snapshot()
        self.assertEqual(len(f.lines()), 4)
        f.put("WOKWI", "M1", "hot", **complete(temperature_c=95.0))
        f.clock.tick += 2  # hors mémoire de 1 s
        f.snapshot()
        m1 = lambda: sum('"machine_id":"M1"' in line for line in f.lines())  # noqa: E731
        self.assertEqual(m1(), 2)  # changement de classe pour M1
        f.clock.now += timedelta(seconds=299)
        f.put("WOKWI", "M1", "hot2", **complete(temperature_c=95.0))
        f.clock.tick += 2  # hors mémoire de 1 s
        f.snapshot()
        self.assertEqual(m1(), 2)  # 299 s après le dernier enregistrement de M1 : rien
        f.clock.now += timedelta(seconds=2)
        f.put("WOKWI", "M1", "hot3", **complete(temperature_c=95.0))
        f.clock.tick += 2  # hors mémoire de 1 s
        f.snapshot()
        self.assertEqual(m1(), 3)  # 301 s : point périodique dû

    def test_no_duplicate_after_restart(self):
        f = Fixture(self.dir)
        f.put("WOKWI", "M1", "r1")
        f.snapshot()
        before = f.lines()
        g = Fixture(self.dir)  # nouveau processus, même dossier
        g.clock.now = f.clock.now + timedelta(seconds=10)
        g.put("WOKWI", "M1", "r1", age=1.0)
        g.snapshot()
        self.assertEqual(g.lines(), before)

    def test_rotation_keeps_total_size_bounded(self):
        history = PredictionHistory(self.dir, max_bytes=1500, keep=2, heartbeat_seconds=0)
        record = dict(model_version="v", source="WOKWI", machine_id="M1", status="OK", reason=None,
                      predicted_class="normal", vote_share=1.0, probabilities={"normal": 1.0},
                      missing_features=[], invalid_features=[], reading_id="r", observed_at=None,
                      recorded_at=None, freshness="FRESH", age_seconds=1.0, inputs=None)
        for i in range(200):
            history.observe(record, T0 + timedelta(seconds=i))
        files = sorted(p.name for p in self.dir.glob("predictions*.jsonl"))
        self.assertEqual(files, ["predictions.1.jsonl", "predictions.2.jsonl", "predictions.jsonl"])
        self.assertLessEqual(sum(p.stat().st_size for p in self.dir.glob("predictions*.jsonl")), 3 * 1500)
        newest = history.read(1)[0][0]
        self.assertEqual(newest["logged_at"], (T0 + timedelta(seconds=199)).isoformat())

    def test_write_error_never_blocks_prediction(self):
        blocker = self.dir / "not-a-directory"
        blocker.write_text("occupé", encoding="utf-8")
        f = Fixture(blocker)
        f.put("WOKWI", "M1", "r1")
        out = f.snapshot()
        self.assertEqual(out["machines"][0]["status"], "OK")
        self.assertFalse(out["history"]["persisted"])
        self.assertGreaterEqual(out["history"]["write_errors"], 1)
        self.assertTrue(out["history"]["last_error"])
        records, _ = f.history.read(10)  # tampon mémoire en secours
        self.assertEqual(len(records), 4)

    def test_corrupt_lines_are_skipped(self):
        f = Fixture(self.dir)
        f.put("WOKWI", "M1", "r1")
        f.snapshot()
        with open(f.history.path, "ab") as stream:
            stream.write(b'{"tronque": \n[1,2]\n')
        records, skipped = f.history.read(100)
        self.assertEqual((len(records), skipped), (4, 2))


class ModelCacheTests(unittest.TestCase):
    def test_missing_model_raises_model_unavailable(self):
        from app.ml.model_manager import ModelUnavailable
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ModelUnavailable):
                ModelCache(Path(folder)).get()

    def test_active_artifact_loads_once_and_keeps_exact_features(self):
        from app.ml import model_manager
        root = model_manager.DEFAULT_ROOT
        if not (root / "active.json").exists():
            self.skipTest("aucun artefact ML actif")
        cache = ModelCache(root)
        model, version = cache.get()
        self.assertIs(cache.get()[0], model)
        self.assertEqual(list(model.feature_names_in_), FEATURES)
        self.assertEqual(version, json.loads((root / "active.json").read_text(encoding="utf-8"))["version"])


if __name__ == "__main__":
    unittest.main()
