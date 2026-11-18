"""Point d'entree du cockpit industriel Streamlit."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import streamlit as st
from dashboard.pages import overview, resources, monitoring, planning, history, settings, sensors
from dashboard.components.design import install_design, show_flash

st.set_page_config(page_title="Intelligent Production Replanning",page_icon=":material/precision_manufacturing:",layout="wide")
install_design()
assets = Path(__file__).resolve().parent / 'assets'
st.logo(str(assets/'brand.svg'),icon_image=str(assets/'mark.svg'),size='large')
navigation = st.navigation({
    "SUPERVISION":[
        st.Page(overview.overview,title="Tableau de bord",icon=":material/dashboard:",default=True),
        st.Page(resources.machines,title="Machines",icon=":material/precision_manufacturing:"),
        st.Page(resources.molds,title="Moules",icon=":material/view_in_ar:"),
        st.Page(resources.orders,title="Ordres de production",icon=":material/assignment:")],
    "PLANIFICATION":[
        st.Page(planning.initial_planning,title="Planning de production",icon=":material/calendar_month:"),
        st.Page(monitoring.monitoring,title="Surveillance et événements",icon=":material/monitor_heart:"),
        st.Page(sensors.sensors,title="Sources et capteurs simulés",icon=":material/sensors:"),
        st.Page(planning.reoptimization,title="Replanification intelligente",icon=":material/autorenew:"),
        st.Page(planning.algorithms,title="Comparaison des algorithmes",icon=":material/compare_arrows:"),
        st.Page(planning.validation,title="Validation et KPI",icon=":material/fact_check:")],
    "ESPACE DE TRAVAIL":[
        st.Page(history.history_exports,title="Historique",icon=":material/history:"),
        st.Page(settings.settings,title="Paramètres",icon=":material/settings:")],
})
with st.sidebar:
    st.markdown('<div class="ipr-footnote">Espace local · PostgreSQL<br>Décisions soumises à validation humaine</div>',unsafe_allow_html=True)
show_flash()
navigation.run()
