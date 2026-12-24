"""Page ML : double HTTP isolé, vrai modèle actif, aucune base ni réseau."""
from datetime import datetime, timedelta, timezone

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest

from app.ml import model_manager
from app.ml.live import FOUR_MACHINES_DIRECT_ABSENT, LivePredictor, ModelCache, PredictionHistory
from app.ml.predict import predict
from dashboard.pages.sensors import UI_REFRESH_SECONDS

NORMAL = dict(temperature_c=65.0, vibration_mm_s=2.0, current_a=12.0, acceleration_x_m_s2=0.1,
              acceleration_y_m_s2=0.1, acceleration_z_m_s2=9.81, cycle_time_s=30.0, pieces_per_min=2.0, running=True)
FOUR_MACHINES = dict(temperature_c=61.0, vibration_mm_s=2.0, cycle_time_s=30.1, running=True)
AUTO, GENERATOR_LABEL = "Prédiction automatique", "Générateur local (mode secours)"


def reading(reading_id, age, payload):
    stamp = datetime.now(timezone.utc) - timedelta(seconds=age)
    return dict(reading_id=reading_id, observed_at=stamp, recorded_at=stamp, payload=payload)


class FakeApi:
    def __init__(self, tmp_path, wokwi=None, fallback=False):
        self.calls, self.fallback = [], fallback
        self.rows = {"WOKWI": wokwi if wokwi is not None else {
            "M1": reading("wokwi:M1:1", 1, dict(NORMAL, temperature_c=95.0)),
            "M2": reading("wokwi:M2:1", 1, FOUR_MACHINES), "M3": reading("wokwi:M3:1", 30, NORMAL)},
            "GENERATOR": {"M1": reading("gen:M1:1", 1, NORMAL)}}
        self.predictor = LivePredictor(ModelCache().get, PredictionHistory(tmp_path), stale_after=5.0, memo_seconds=0)

    def api(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs))
        model, metadata, evaluation = model_manager.load()
        if path == "/ml/status":
            return dict(available=True, version=metadata["version"], warning=model_manager.WARNING,
                        classes=metadata["classes"], features=metadata["features"])
        if path == "/ml/evaluation":
            return evaluation
        if path == "/ml/predict":
            return dict(results=predict(model, kwargs["json"]["readings"]), advisory_only=True,
                        warning=model_manager.WARNING)
        if path == "/ml/predict/latest":
            snapshot = self.predictor.snapshot(
                kwargs["json"]["source"], ["M1", "M2", "M3", "M4"],
                lambda source, machines: {m: r for m, r in self.rows[source].items() if m in machines})
            return dict(snapshot, fallback_active=self.fallback)
        if path == "/ml/history":
            records, skipped = self.predictor.history.read(
                kwargs["params"]["limit"], kwargs["params"].get("source"), kwargs["params"].get("machine_id"))
            return dict(records=records, skipped_lines=skipped, advisory_only=True, warning=model_manager.WARNING,
                        storage=self.predictor.history.health())
        raise AssertionError((method, path, kwargs))

    def posted_sources(self):
        return [c[2]["json"]["source"] for c in self.calls if c[1] == "/ml/predict/latest"]


@pytest.fixture
def backend(monkeypatch, tmp_path):
    fake = FakeApi(tmp_path)
    monkeypatch.setattr("dashboard.pages.ml.api", fake.api)
    return fake


def open_page():
    source = ("from dashboard.components.design import install_design,show_flash\n"
              "from dashboard.pages.ml import ml_page\ninstall_design()\nshow_flash()\nml_page()\n")
    return AppTest.from_string(source, default_timeout=20).run()


def auto_page():
    page = open_page()
    page.radio(key="ml-section").set_value(AUTO).run()
    return page


def test_refresh_parameters_match_the_agreed_values():
    assert UI_REFRESH_SECONDS == 2


@pytest.mark.parametrize("section", ["Statut", "Évaluation", "Prédiction manuelle", AUTO])
def test_every_section_renders(backend, section):
    page = open_page()
    page.radio(key="ml-section").set_value(section).run()
    assert not page.exception, [e.message for e in page.exception]


def test_default_section_does_not_poll_and_other_sections_stay_silent(backend):
    for section in ("Statut", "Évaluation", "Prédiction manuelle"):
        page = open_page()
        page.radio(key="ml-section").set_value(section).run()
    assert backend.posted_sources() == []  # aucune interrogation automatique cachée derrière une autre section


def test_auto_mode_shows_four_machines_with_reading_details(backend):
    page = auto_page()
    assert not page.exception, [e.message for e in page.exception]
    assert backend.posted_sources() == ["WOKWI"]
    table = page.dataframe[0].value
    assert list(table["Machine"]) == ["M1", "M2", "M3", "M4"]
    assert set(table["Source"]) == {"Wokwi"}
    assert list(table["État"]) == ["Prédiction", "INSUFFICIENT", "STALE", "NO_DATA"]
    assert list(table["Classe prédite"])[0] == "Anomalie thermique"
    assert table.iloc[0]["Identifiant de lecture"].startswith("wokwi:M1:") and table.iloc[0]["Dernière lecture"] != "—"
    for column in ("Fraîcheur", "Âge (s)", "Dernière lecture"):
        assert column in table.columns
    assert any("INSUFFICIENT" in w.value and "current_a" in w.value for w in page.warning)
    assert any("ne confirme aucune panne" in c.value for c in page.caption)


def test_generator_is_a_manual_labelled_secours_never_automatic(backend):
    backend.rows["WOKWI"] = {}
    backend.fallback = True
    page = auto_page()
    assert backend.posted_sources() == ["WOKWI"]  # Wokwi muet : pas de bascule automatique
    assert any("Aucune bascule automatique" in i.value for i in page.info)
    assert not any("MODE SECOURS" in w.value for w in page.warning)
    page.radio(key="ml-auto-source").set_value(GENERATOR_LABEL).run()
    assert backend.posted_sources()[-1] == "GENERATOR"
    assert any("MODE SECOURS" in w.value for w in page.warning)
    assert set(page.dataframe[0].value["Source"]) == {"Générateur local (secours)"}


def test_pause_shows_manual_refresh_button(backend):
    page = auto_page()
    page.toggle(key="ml-auto-live").set_value(False).run()
    assert not page.exception
    assert page.button(key="ml-auto-refresh") is not None
    before = len(backend.posted_sources())
    page.button(key="ml-auto-refresh").click().run()
    assert len(backend.posted_sources()) == before + 1


def test_history_is_loaded_only_on_request_and_filtered_by_source(backend):
    page = auto_page()
    assert not [c for c in backend.calls if c[1] == "/ml/history"]
    page.toggle(key="ml-history-load").set_value(True).run()
    calls = [c for c in backend.calls if c[1] == "/ml/history"]
    assert calls and calls[-1][2]["params"]["source"] == "WOKWI" and "machine_id" not in calls[-1][2]["params"]
    assert not page.exception


def test_history_write_failure_is_visible(backend, monkeypatch):
    def fail_append(record):
        history = backend.predictor.history
        history.persisted = False
        history.write_errors += 1
        history.last_error = "OSError: simulated disk failure"

    monkeypatch.setattr(backend.predictor.history, "_append", fail_append)

    page = auto_page()

    assert not page.exception, [e.message for e in page.exception]
    assert any("Historique non enregistré" in w.value for w in page.warning)

def test_manual_mode_is_unchanged(backend):
    page = open_page()
    page.radio(key="ml-section").set_value("Prédiction manuelle").run()
    for key, value in {"temp": "65", "vib": "2", "current": "12", "ax": "0.1", "ay": "0.1", "az": "9.81",
                       "aa": "0", "ct": "30", "ppm": "2"}.items():
        page.text_input(key=f"ml-reading-0-{key}").set_value(value)
    page.button(key="ml-predict-button").click().run()
    assert not page.exception, [e.message for e in page.exception]
    sent = [c for c in backend.calls if c[1] == "/ml/predict"]
    assert len(sent) == 1 and sent[0][2]["json"]["readings"][0]["source"] == "GENERATOR"
    assert any("Classe prédite" in m.label for m in page.metric)
    assert backend.posted_sources() == []
