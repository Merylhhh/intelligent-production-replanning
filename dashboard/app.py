"""Point d'entree du cockpit industriel Streamlit."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import streamlit as st
from dashboard.pages import automation, history, ml, monitoring, overview, planning, resources, settings
from dashboard.components.design import install_design, set_workflow_pages, show_flash

st.set_page_config(page_title="Intelligent Production Replanning", page_icon=":material/precision_manufacturing:", layout="wide")
install_design()
assets = Path(__file__).resolve().parent / "assets"
st.logo(str(assets / "brand.svg"), icon_image=str(assets / "mark.svg"), size="large")

pages = {
    "automation": st.Page(automation.automation, title="Pilotage automatique", icon=":material/auto_mode:"),
    "overview": st.Page(overview.overview, title="Tableau de bord", icon=":material/dashboard:", default=True),
    "resources": st.Page(resources.catalog, title="Ordres et ressources", icon=":material/inventory_2:"),
    "planning": st.Page(planning.initial_planning, title="Planning", icon=":material/calendar_month:"),
    "monitoring": st.Page(monitoring.live, title="Surveillance", icon=":material/monitor_heart:"),
    "ml": st.Page(ml.ml_page, title="Machine Learning", icon=":material/psychology:"),
    "reoptimization": st.Page(planning.reoptimization, title="Replanification", icon=":material/autorenew:"),
    "history": st.Page(history.history_exports, title="Historique", icon=":material/history:"),
    "settings": st.Page(settings.settings, title="Paramètres", icon=":material/settings:"),
}
set_workflow_pages(pages)
navigation = st.navigation({"Production": list(pages.values())[:-1], "Configuration": [pages["settings"]]})
with st.sidebar:
    st.markdown('<div class="ipr-footnote">Espace local · PostgreSQL<br>Décisions soumises à validation humaine</div>', unsafe_allow_html=True)
if st.query_params.get('pilotage') == '1':
    del st.query_params['pilotage']
    st.switch_page(pages['automation'])
show_flash()
navigation.run()
