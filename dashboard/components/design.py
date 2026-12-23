"""Thème commun, navigation de parcours et composants visuels Streamlit."""
from html import escape
from pathlib import Path

import streamlit as st

COLORS = {
    "navy": "#1F2937", "text": "#1F2937", "blue": "#6D28D9", "purple": "#6D28D9",
    "teal": "#0D9488", "violet_alt": "#8B5CF6", "teal_alt": "#14B8A6",
    "green": "#15803D", "orange": "#B45309", "red": "#B91C1C",
    "muted": "#64748B", "background": "#F5F7FB", "card": "#FFFFFF", "border": "#E5E7EB",
    "grid": "#E5E7EB", "machine_config": "#CBD5E1", "machine_pause": "#64748B",
    "machine_block": "#FEE2E2", "priority_bg": "#F3E8FF",
    "error_bg": "#FEE2E2", "success_bg": "#DCFCE7",
    "warning_bg": "#FEF3C7", "neutral_bg": "#F1F5F9",
}
MACHINE_COLORS = [COLORS["purple"], COLORS["teal"], COLORS["violet_alt"], COLORS["teal_alt"]]
WORKFLOW_PAGES = {}
WORKFLOW_LABELS = {
    "orders": "Ordres", "machines": "Machines", "molds": "Moules", "planning": "Planning",
    "algorithms": "Comparaison", "validation": "Validation", "sensors": "Sources et capteurs",
    "monitoring": "Surveillance", "reoptimization": "Replanification", "settings": "Paramètres",
}
WORKFLOW_PATHS = {
    "Ordres de production": ("orders", "machines", "molds", "planning"),
    "Machines": ("orders", "machines", "molds", "planning"),
    "Moules": ("orders", "machines", "molds", "planning"),
    "Planning de production": ("planning", "algorithms", "validation"),
    "Comparaison des algorithmes": ("planning", "algorithms", "validation"),
    "Validation et KPI": ("planning", "algorithms", "validation"),
    "Sources et capteurs simulés": ("sensors", "monitoring"),
    "Sources et capteurs": ("sensors", "monitoring"),
    "Surveillance et événements": ("sensors", "monitoring"),
    "Replanification intelligente": ("monitoring", "reoptimization", "validation"),
}
CURRENT_STEP = {
    "Ordres de production": "orders", "Machines": "machines", "Moules": "molds",
    "Planning de production": "planning", "Comparaison des algorithmes": "algorithms",
    "Validation et KPI": "validation", "Sources et capteurs simulés": "sensors",
    "Sources et capteurs": "sensors", "Surveillance et événements": "monitoring",
    "Replanification intelligente": "reoptimization",
}
NEXT_STEPS = {
    "Tableau de bord": "orders", "Ordres de production": "machines", "Machines": "molds",
    "Moules": "planning", "Planning de production": "algorithms",
    "Comparaison des algorithmes": "validation", "Validation et KPI": "sensors",
    "Sources et capteurs simulés": "monitoring", "Sources et capteurs": "monitoring",
    "Surveillance et événements": "reoptimization",
    "Replanification intelligente": "validation", "Historique": "settings",
}
LABELS = {
    "AVAILABLE": "Disponible", "DOWN": "En panne", "BUSY": "Occupée",
    "MAINTENANCE": "Maintenance", "UNAVAILABLE": "Indisponible",
    "PENDING": "À planifier", "IN_PROGRESS": "En cours", "COMPLETED": "Terminée",
    "SUPERSEDED": "Remplacée", "MACHINE_RETURN": "Retour en service",
    "PROPOSED": "À examiner", "ACCEPTED": "Acceptée", "REJECTED": "Rejetée",
    "FAILED": "Échec du calcul", "NEW": "Nouveau", "ANALYZED": "Analysé",
    "RESOLVED": "Traité", "FEASIBLE": "Réalisable", "OPTIMAL": "Optimalité prouvée",
    "UNKNOWN": "Sans solution trouvée", "INFEASIBLE": "Irréalisable",
    "MODEL_INVALID": "Modèle invalide", "HIGH": "Critique", "MEDIUM": "Attention",
    "LOW": "Information", "MACHINE_DOWN": "Panne machine", "MACHINE_DELAY": "Retard machine",
    "URGENT_ORDER": "Ordre urgent", "MOLD_UNAVAILABLE": "Moule indisponible",
    "LONG_STOP": "Arrêt prolongé", "DELAY": "Retard prévisionnel",
    "DEADLINE_RISK": "Risque de retard", "DATA_ANOMALY": "Anomalie de données",
    "EWMA_TEMPERATURE": "Dérive thermique EWMA", "SENSOR_STOP": "Arrêt signalé par une mesure",
    "SENSOR_TEMPERATURE": "Seuil thermique dépassé",
    "SENSOR_VIBRATION": "Vibration excessive",
    "SENSOR_CURRENT_HIGH": "Courant élevé",
    "SENSOR_CURRENT_LOW": "Courant faible",
    "SENSOR_ACCELERATION": "Accélération dynamique élevée",
    "SENSOR_LOW_PRODUCTION": "Production faible",
}


def label(value: str) -> str:
    return LABELS.get(value, value)


def install_design() -> None:
    st.session_state["_ipr_panel_counter"] = 0
    css_path = Path(__file__).resolve().parents[1] / "assets" / "theme.css"
    st.markdown(f"<style>{css_path.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)


def panel():
    index = st.session_state.get("_ipr_panel_counter", 0)
    st.session_state["_ipr_panel_counter"] = index + 1
    return st.container(border=True, key=f"ipr-panel-{index}")


def brand() -> None:
    st.markdown(
        '<div class="ipr-brand"><div class="ipr-brand-mark">◆</div>'
        '<div><strong>Intelligent Production<br>Replanning</strong><small>PILOTAGE INDUSTRIEL</small></div></div>',
        unsafe_allow_html=True,
    )


def page_header(title: str, subtitle: str, section: str = "Espace de production",
                action_label: str | None = None, action_icon: str | None = None,
                action_key: str | None = None) -> bool:
    left, right = st.columns([7, 2], vertical_alignment="center")
    with left:
        with st.container(key="ipr-page-title"):
            st.title(title)
        st.markdown(
            f'<header class="ipr-page-head"><div class="ipr-eyebrow">{escape(section)}</div>'
            f'<div class="ipr-page-title-text">{escape(title)}</div>'
            f'<div class="ipr-subtitle">{escape(subtitle)}</div></header>',
            unsafe_allow_html=True,
        )
    pressed = False
    if action_label:
        with right:
            pressed = st.button(action_label, type="primary", icon=action_icon,
                                key=action_key or f"page-action-{title}", width="stretch")
    workflow_step(title)
    return pressed


def set_workflow_pages(pages: dict) -> None:
    WORKFLOW_PAGES.clear()
    WORKFLOW_PAGES.update(pages)


def workflow_link(key: str, label: str, *, icon: str = ":material/arrow_forward:") -> None:
    target = WORKFLOW_PAGES.get(key)
    if target is not None:
        st.page_link(target, label=label, icon=icon)


def workflow_switch(key: str) -> None:
    """Navigate to a registered page immediately after a contextual action."""
    target = WORKFLOW_PAGES.get(key)
    if target is not None:
        st.switch_page(target)


def workflow_step(title: str) -> None:
    path = WORKFLOW_PATHS.get(title)
    if not path:
        return
    current = CURRENT_STEP[title]
    pieces = []
    for index, key in enumerate(path):
        if index:
            pieces.append('<span class="ipr-journey-arrow" aria-hidden="true">›</span>')
        active = " ipr-journey-active" if key == current else ""
        pieces.append(f'<span class="ipr-journey-step{active}">{escape(WORKFLOW_LABELS[key])}</span>')
    st.markdown(f'<div class="ipr-journey" aria-label="Parcours courant">{"".join(pieces)}</div>',
                unsafe_allow_html=True)


def workflow_next(title: str) -> None:
    key = NEXT_STEPS.get(title)
    if key is None:
        return
    st.caption(f"Étape suivante : {WORKFLOW_LABELS[key]}")
    workflow_link(key, "Étape suivante", icon=":material/arrow_forward:")


def metric_card(title: str, value, icon: str = "◈", note: str = "") -> None:
    st.markdown(
        f'<div class="ipr-kpi"><div class="ipr-kpi-top"><span class="ipr-kpi-label">{escape(str(title))}</span>'
        f'<span class="ipr-kpi-icon" aria-hidden="true">{escape(icon)}</span></div>'
        f'<div class="ipr-kpi-value">{escape(str(value))}</div>'
        f'<div class="ipr-kpi-note">{escape(str(note))}</div></div>',
        unsafe_allow_html=True,
    )


def badge(value: str) -> str:
    tone = ("red" if value in {"DOWN", "UNAVAILABLE", "HIGH", "FAILED", "INFEASIBLE", "MODEL_INVALID"}
            else "green" if value in {"AVAILABLE", "COMPLETED", "ACCEPTED", "RESOLVED", "OPTIMAL", "FEASIBLE"}
            else "orange" if value in {"MEDIUM", "PROPOSED", "ANALYZED", "IN_PROGRESS", "BUSY"}
            else "muted")
    return f'<span class="ipr-badge" style="color:{COLORS[tone]}">{escape(label(value))}</span>'


def resource_heading(identifier: str, name: str, state: str) -> None:
    st.markdown(
        f'<div class="ipr-resource"><div><strong>{escape(identifier)}</strong>'
        f'<small>{escape(name)}</small></div>{badge(state)}</div>',
        unsafe_allow_html=True,
    )


def section_title(title: str, caption: str | None = None) -> None:
    st.subheader(title)
    if caption:
        st.caption(caption)


def empty_state(message: str, instruction: str = "") -> None:
    with st.container(border=True):
        st.markdown(f"**{message}**")
        if instruction:
            st.caption(instruction)


def flash(message: str) -> None:
    st.session_state["ipr_flash"] = message


def show_flash() -> None:
    message = st.session_state.pop("ipr_flash", None)
    if message:
        st.success(message, icon=":material/check_circle:")
