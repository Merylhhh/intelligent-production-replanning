"""Page Streamlit ML : statut, évaluation et prédiction consultative.

Tous les appels passent par l'API FastAPI. Aucun événement, machine ou
planning n'est modifié depuis cette page. Les prédictions proviennent
uniquement de données simulées (GENERATOR) et ne sont pas des mesures
industrielles validées.
"""
from __future__ import annotations

from html import escape
import pandas as pd
import streamlit as st

from dashboard.components import ml_view
from dashboard.components.client import api
from dashboard.components.design import page_header, panel, empty_state, metric_card, badge
from dashboard.pages.sensors import UI_REFRESH_SECONDS


FEATURE_FIELDS = [
    ("temperature_c", "Température (°C)"),
    ("vibration_mm_s", "Vibration (mm/s)"),
    ("current_a", "Courant (A)"),
    ("acceleration_x_m_s2", "Accélération X (m/s²)"),
    ("acceleration_y_m_s2", "Accélération Y (m/s²)"),
    ("acceleration_z_m_s2", "Accélération Z (m/s²)"),
    ("accel_amplitude", "Accélération dynamique (m/s²)"),
    ("cycle_time_s", "Cycle (s)"),
    ("pieces_per_min", "Cadence (pièces/min)"),
    ("running", "Marche/Arrêt"),
]


def _form_reading(index: int) -> dict:
    key_prefix = f"ml-reading-{index}"
    fields = {}
    a, b = st.columns(2)
    with a:
        fields["id"] = st.text_input("Identifiant", value=f"ml-{index}", key=f"{key_prefix}-id",
                                     help="Identifiant de la lecture (non envoyé au modèle).")
        fields["machine_id"] = st.text_input("Machine", value="M1", key=f"{key_prefix}-machine")
        fields["timestamp"] = st.text_input("Horodatage", value="2026-01-05T00:00:00Z", key=f"{key_prefix}-ts")
        fields["time"] = st.number_input("Instant (min)", min_value=0, value=0, key=f"{key_prefix}-time")
    with b:
        fields["temperature_c"] = _numeric_input(f"{key_prefix}-temp", "Température (°C)")
        fields["vibration_mm_s"] = _numeric_input(f"{key_prefix}-vib", "Vibration (mm/s)")
        fields["current_a"] = _numeric_input(f"{key_prefix}-current", "Courant (A)")
        fields["acceleration_x_m_s2"] = _numeric_input(f"{key_prefix}-ax", "Accélération X (m/s²)")
    fields["acceleration_y_m_s2"] = _numeric_input(f"{key_prefix}-ay", "Accélération Y (m/s²)")
    fields["acceleration_z_m_s2"] = _numeric_input(f"{key_prefix}-az", "Accélération Z (m/s²)")
    fields["accel_amplitude"] = _numeric_input(f"{key_prefix}-aa", "Accélération dynamique (m/s²)")
    fields["cycle_time_s"] = _numeric_input(f"{key_prefix}-ct", "Cycle (s)")
    fields["pieces_per_min"] = _numeric_input(f"{key_prefix}-ppm", "Cadence (pièces/min)")
    fields["running"] = st.selectbox("Marche", ["Oui", "Non"], index=0, key=f"{key_prefix}-running") == "Oui"
    fields["source"] = "GENERATOR"
    return fields


def _numeric_input(key: str, label: str) -> float | None:
    value = st.text_input(label, value="", key=key, placeholder="vide = donnée manquante (abstention)")
    if value == "" or value is None:
        return None
    try:
        return float(value.replace(",", "."))
    except ValueError:
        st.error(f"{label} : valeur numérique invalide.")
        return None


def _render_status() -> dict:
    return api("GET", "/ml/status")


def _render_evaluation() -> dict:
    return api("GET", "/ml/evaluation")


def _render_predict(readings: list[dict]) -> dict:
    return api("POST", "/ml/predict", json={"readings": readings})


def status_panel() -> None:
    with panel():
        st.subheader("Statut du modèle")
        status = _render_status()
        available = status.get("available", False)
        col1, col2, col3 = st.columns(3)
        with col1:
            metric_card("Disponible", badge("Oui" if available else "Non"))
        with col2:
            metric_card("Version", status.get("version") or "—")
        with col3:
            metric_card("Classes", ", ".join(status.get("classes", []) or []))
        st.info(status.get("warning", "Aucun avertissement."))
        if status.get("features"):
            with st.expander("Contrat d'entrée (features attendues)"):
                st.write(", ".join(status["features"]))
        st.caption("Lecture seule : aucune donnée n'est écrite en base depuis cette page.")


def evaluation_panel() -> None:
    with panel():
        st.subheader("Évaluation du modèle (données simulées)")
        evaluation = _render_evaluation()
        rf = (evaluation.get("models") or {}).get("random_forest", {})
        col1, col2, col3, col4 = st.columns(4)
        with col1:
            metric_card("Exactitude", f"{rf.get('accuracy', 0):.4f}")
        with col2:
            metric_card("Précision macro", f"{rf.get('macro_precision', 0):.4f}")
        with col3:
            metric_card("Rappel macro", f"{rf.get('macro_recall', 0):.4f}")
        with col4:
            metric_card("F1 macro", f"{rf.get('macro_f1', 0):.4f}")
        st.warning(evaluation.get("warning", "Performance sur données simulées uniquement."))
        per_class = rf.get("per_class", {})
        if per_class:
            st.subheader("Métriques par classe")
            rows = []
            for cls, metrics in per_class.items():
                rows.append({
                    "Classe": cls,
                    "Précision": f"{metrics.get('precision', 0):.4f}",
                    "Rappel": f"{metrics.get('recall', 0):.4f}",
                    "F1": f"{metrics.get('f1-score', 0):.4f}",
                    "Support": metrics.get("support", 0),
                })
            st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)


def predict_panel() -> None:
    with panel():
        st.subheader("Prédiction consultative de l'état machine")
        st.caption("Renseignez une lecture complète. Toute variable manquante ou invalide entraîne une abstention explicite (pas d'imputation par zéro).")
        count = st.number_input("Nombre de lectures", min_value=1, max_value=50, value=1, key="ml-reading-count")
        readings = []
        for index in range(int(count)):
            with st.expander(f"Lecture {index + 1}", expanded=(index == 0)):
                readings.append(_form_reading(index))
        if st.button("Prédire (consultation uniquement)", type="primary", key="ml-predict-button"):
            try:
                result = _render_predict(readings)
                st.success("Prédiction retournée par le modèle (données simulées).")
                st.warning(result.get("warning", "Performance sur données simulées uniquement."))
                for position, res in enumerate(result.get("results", [])):
                    with st.expander(f"Résultat {position + 1}", expanded=True):
                        if res.get("status") == "OK":
                            st.metric("Classe prédite", res.get("predicted_class", "—"))
                            st.metric("Statut", "OK")
                            probs = res.get("probabilities") or {}
                            if probs:
                                st.subheader("Probabilités")
                                prob_df = pd.DataFrame(
                                    [{"Classe": cls, "Probabilité": p} for cls, p in probs.items()]
                                ).sort_values("Probabilité", ascending=False)
                                st.bar_chart(prob_df.set_index("Classe"))
                        else:
                            st.metric("Statut", "INSUFFISANT")
                            st.error("Abstention : données manquantes ou invalides.")
                            missing = res.get("missing_features") or []
                            if missing:
                                st.write("Features manquantes : " + ", ".join(missing))
                        st.caption(res.get("warning", ""))
            except Exception as exc:  # httpx.HTTPError géré par api()
                st.error(f"Impossible d'obtenir une prédiction : {escape(str(exc))}")


SECTIONS = ("Statut", "Évaluation", "Prédiction manuelle", "Prédiction automatique")
SOURCE_CHOICES = {"Wokwi (source principale)": "WOKWI", "Générateur local (mode secours)": "GENERATOR"}


def _render_live(source: str) -> None:
    """Interroge l'API une fois ; le cache et la déduplication sont côté serveur."""
    snapshot = api("POST", "/ml/predict/latest", json={"source": source})
    machines = snapshot["machines"]
    if source == "GENERATOR":
        st.warning("MODE SECOURS · données simulées localement par le générateur, pas des mesures Wokwi. "
                   "Le modèle a été entraîné sur ce générateur : ces prédictions ne valident rien sur du matériel.")
    elif ml_view.no_signal(machines) and snapshot.get("fallback_active"):
        st.info("Wokwi ne publie plus de mesures récentes et le générateur local est actif. Aucune bascule "
                "automatique : choisissez « Générateur local (mode secours) » pour voir ses prédictions.")
    st.caption(f"Calculé à {ml_view.local_time(snapshot['computed_at'])} · modèle {snapshot['model_version']} · "
               f"lecture périmée au-delà de {snapshot['stale_after_seconds']:g} s.")
    st.dataframe(ml_view.machine_table(machines), width="stretch", hide_index=True)
    for state, message in ml_view.issues(machines):
        (st.warning if state == "INSUFFICIENT" else st.caption)(message)
    storage = snapshot.get("history") or {}
    if storage and not storage.get("persisted", True):
        st.warning("Historique non enregistré sur disque (erreur d'écriture). Les prédictions restent calculées.")
    st.caption("Consultatif uniquement : une prédiction ne confirme aucune panne et ne modifie ni événement, "
               "ni planning. La part des votes est celle des arbres du modèle, elle n'est pas calibrée. "
               + snapshot["warning"])


@st.fragment(run_every=f"{UI_REFRESH_SECONDS:g}s")
def _live_fragment(source: str) -> None:
    _render_live(source)


def _history_panel(source: str) -> None:
    with st.expander("Historique des prédictions automatiques"):
        st.caption("Un enregistrement par changement d'état, plus un point toutes les 5 minutes par machine. "
                   "Seule la source sélectionnée est affichée.")
        if not st.toggle("Charger l'historique", key="ml-history-load"):
            return
        machine = st.selectbox("Machine", ["Toutes", *ml_view.MACHINES], key="ml-history-machine")
        params = {"limit": 100, "source": source, **({} if machine == "Toutes" else {"machine_id": machine})}
        data = api("GET", "/ml/history", params=params)
        if not data["storage"]["persisted"]:
            st.warning("Écriture de l'historique en erreur : seules les entrées en mémoire sont disponibles.")
        if data["records"]:
            st.dataframe(ml_view.history_table(data["records"]), width="stretch", hide_index=True)
        else:
            empty_state("Aucune prédiction enregistrée pour cette sélection.")
        if data["skipped_lines"]:
            st.caption(f"{data['skipped_lines']} ligne(s) illisible(s) ignorée(s).")


def auto_panel() -> None:
    with panel():
        st.subheader("Prédiction automatique des quatre machines")
        st.caption("Dernière mesure disponible de chaque machine, sans saisie. Une variable absente ou invalide "
                   "donne INSUFFICIENT : rien n'est estimé ni remplacé par zéro.")
        label = st.radio("Source des mesures", list(SOURCE_CHOICES), horizontal=True, key="ml-auto-source")
        source = SOURCE_CHOICES[label]
        if st.toggle("Actualisation automatique", value=True, key="ml-auto-live",
                     help=f"Interroge l'API toutes les {UI_REFRESH_SECONDS:g} s tant que cette section est affichée."):
            _live_fragment(source)
        else:
            _render_live(source)
            st.button("Actualiser maintenant", key="ml-auto-refresh")
    _history_panel(source)


def ml_page() -> None:
    page_header(
        "Machine Learning consultatif",
        "Statut, évaluation et prédiction du modèle de replanning. Aucune modification automatique de planning.",
        section="Machine Learning",
        action_label="Actualiser",
        action_key="refresh-ml",
    )
    # Une seule section est exécutée : pas de rafraîchissement caché derrière un onglet.
    section = st.radio("Section", SECTIONS, horizontal=True, key="ml-section", label_visibility="collapsed")
    if section == SECTIONS[0]:
        status_panel()
    elif section == SECTIONS[1]:
        evaluation_panel()
    elif section == SECTIONS[2]:
        predict_panel()
    else:
        auto_panel()
