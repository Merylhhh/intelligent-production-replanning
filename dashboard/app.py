"""Point d'entree du cockpit industriel Streamlit."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import streamlit as st
from dashboard.pages import automation, history, monitoring, overview, planning, resources, sensors, settings
from dashboard.components.design import install_design, set_workflow_pages, show_flash

st.set_page_config(page_title="Intelligent Production Replanning", page_icon=":material/precision_manufacturing:", layout="wide")
install_design()
assets = Path(__file__).resolve().parent / "assets"
st.logo(str(assets / "brand.svg"), icon_image=str(assets / "mark.svg"), size="large")

pages = {
    "automation": st.Page(automation.automation, title="Pilotage automatique", icon=":material/auto_mode:"),
    "overview": st.Page(overview.overview, title="Tableau de bord", icon=":material/dashboard:", default=True),
    "orders": st.Page(resources.orders, title="Ordres de production", icon=":material/assignment:"),
    "machines": st.Page(resources.machines, title="Machines", icon=":material/precision_manufacturing:"),
    "molds": st.Page(resources.molds, title="Moules", icon=":material/view_in_ar:"),
    "planning": st.Page(planning.initial_planning, title="Planning de production", icon=":material/calendar_month:"),
    "algorithms": st.Page(planning.algorithms, title="Comparaison des algorithmes", icon=":material/compare_arrows:"),
    "validation": st.Page(planning.validation, title="Validation et KPI", icon=":material/fact_check:"),
    "sensors": st.Page(sensors.sensors, title="Sources et capteurs", icon=":material/sensors:"),
    "monitoring": st.Page(monitoring.monitoring, title="Surveillance et événements", icon=":material/monitor_heart:"),
    "reoptimization": st.Page(planning.reoptimization, title="Replanification intelligente", icon=":material/autorenew:"),
    "history": st.Page(history.history_exports, title="Historique", icon=":material/history:"),
    "settings": st.Page(settings.settings, title="Paramètres", icon=":material/settings:"),
}
set_workflow_pages(pages)
navigation = st.navigation({
    "ACCUEIL": [pages["overview"], pages["automation"]],
    "PRÉPARER": [pages["orders"], pages["machines"], pages["molds"]],
    "PLANIFIER": [pages["planning"], pages["algorithms"], pages["validation"]],
    "SURVEILLER": [pages["sensors"], pages["monitoring"]],
    "RÉAGIR": [pages["reoptimization"]],
    "ESPACE DE TRAVAIL": [pages["history"], pages["settings"]],
})
with st.sidebar:
    st.markdown('<div class="ipr-footnote">Espace local · PostgreSQL<br>Décisions soumises à validation humaine</div>', unsafe_allow_html=True)
if st.query_params.get('pilotage') == '1':
    del st.query_params['pilotage']
    st.switch_page(pages['automation'])
show_flash()
navigation.run()
