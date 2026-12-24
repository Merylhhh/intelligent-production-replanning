"""Présentation ML : fonctions pures (pandas uniquement), exécutables sans Streamlit."""
from datetime import timezone

from dashboard.components import ml_view


def machine(**changes):
    base = dict(machine_id="M1", source="WOKWI", status="OK", freshness="FRESH", predicted_class="thermique",
                vote_share=0.974, age_seconds=1.234, observed_at="2026-01-05T08:00:00+00:00",
                reading_id="wokwi:M1:0123456789abcdef0123456789", missing_features=[], invalid_features=[],
                diagnosis="Prédiction consultative : elle ne confirme aucune panne.")
    return {**base, **changes}


def test_row_shows_source_reading_timestamp_age_and_freshness():
    table = ml_view.machine_table([machine()], zone=timezone.utc)
    row = table.iloc[0]
    assert (row["Source"], row["État"], row["Classe prédite"], row["Fraîcheur"]) == (
        "Wokwi", "Prédiction", "Anomalie thermique", "Fraîche")
    assert (row["Part des votes"], row["Âge (s)"]) == ("97 %", "1,2")
    assert row["Dernière lecture"] == "05/01/2026 08:00:00"
    assert row["Identifiant de lecture"].endswith("…") and row["Identifiant de lecture"].startswith("wokwi:M1:")


def test_insufficient_lists_absent_variables_and_has_no_class():
    item = machine(status="INSUFFICIENT", predicted_class=None, vote_share=None, freshness="FRESH",
                   missing_features=["current_a", "pieces_per_min"], invalid_features=["vibration_mm_s"],
                   diagnosis="INSUFFICIENT — variables absentes : current_a, pieces_per_min.")
    row = ml_view.machine_table([item]).iloc[0]
    assert (row["État"], row["Classe prédite"], row["Part des votes"]) == ("INSUFFICIENT", "—", "—")
    assert row["Variables absentes ou invalides"] == "current_a, pieces_per_min, vibration_mm_s"
    assert ml_view.issues([item]) == [("INSUFFICIENT", f"M1 · {item['diagnosis']}")]


def test_stale_no_data_and_generator_are_labelled_distinctly():
    stale = machine(machine_id="M3", status="STALE", freshness="STALE", predicted_class=None, vote_share=None)
    empty = machine(machine_id="M4", status="NO_DATA", freshness="NO_DATA", predicted_class=None, vote_share=None,
                    age_seconds=None, observed_at=None, reading_id=None)
    generator = machine(source="GENERATOR")
    table = ml_view.machine_table([stale, empty, generator])
    assert list(table["État"]) == ["STALE", "NO_DATA", "Prédiction"]
    assert list(table["Fraîcheur"]) == ["Périmée", "Aucune lecture", "Fraîche"]
    assert table.iloc[1]["Dernière lecture"] == "—" and table.iloc[1]["Âge (s)"] == "—"
    assert table.iloc[2]["Source"] == "Générateur local (secours)"
    assert ml_view.no_signal([stale, empty]) and not ml_view.no_signal([stale, generator])


def test_local_time_and_history_table_tolerate_bad_values():
    assert ml_view.local_time(None) == "—" and ml_view.local_time("pas une date") == "—"
    assert ml_view.local_time("2026-01-05T08:00:00Z", timezone.utc) == "05/01/2026 08:00:00"
    record = dict(logged_at="2026-01-05T08:00:00+00:00", machine_id="M2", source="GENERATOR", status="OK",
                  predicted_class="vibration", vote_share=0.5, observed_at=None, reading_id=None,
                  missing_features=None, invalid_features=None, model_version="v1")
    table = ml_view.history_table([record], zone=timezone.utc)
    assert table.iloc[0]["Classe prédite"] == "Vibration anormale" and table.iloc[0]["Lecture"] == "—"
    assert ml_view.history_table([]).empty
