"""Systeme visuel local : aucune police distante, aucun service externe."""
from html import escape
import streamlit as st

COLORS = {"navy":"#162D4D", "blue":"#3979D6", "green":"#188568",
          "orange":"#BD7B23", "red":"#C34B56", "muted":"#748299",
          "background":"#F4F6FA", "border":"#E4E9F1"}
MACHINE_COLORS = ["#3979D6", "#188568", "#8272B6", "#BD7B23"]
LABELS = {"AVAILABLE":"Disponible", "DOWN":"En panne", "BUSY":"Occupée",
          "MAINTENANCE":"Maintenance", "UNAVAILABLE":"Indisponible",
          "PENDING":"À planifier", "IN_PROGRESS":"En cours", "COMPLETED":"Terminée",
          "PROPOSED":"À examiner", "ACCEPTED":"Acceptée", "REJECTED":"Rejetée",
          "FAILED":"Échec du calcul", "NEW":"Nouveau", "ANALYZED":"Analysé",
          "RESOLVED":"Traité", "FEASIBLE":"Réalisable", "OPTIMAL":"Optimalité prouvée",
          "UNKNOWN":"Sans solution trouvée", "INFEASIBLE":"Irréalisable",
          "MODEL_INVALID":"Modèle invalide", "HIGH":"Critique", "MEDIUM":"Attention",
          "LOW":"Information", "MACHINE_DOWN":"Panne machine", "MACHINE_DELAY":"Retard machine",
          "URGENT_ORDER":"Ordre urgent", "MOLD_UNAVAILABLE":"Moule indisponible",
          "LONG_STOP":"Arrêt prolongé", "DELAY":"Retard prévisionnel",
          "DEADLINE_RISK":"Risque de retard", "DATA_ANOMALY":"Anomalie de données",
          'EWMA_TEMPERATURE':'Dérive thermique EWMA','SENSOR_STOP':'Arrêt signalé par une mesure',
          'SENSOR_TEMPERATURE':'Seuil thermique dépassé'}


def label(value: str) -> str:
    return LABELS.get(value, value)


def install_design() -> None:
    st.session_state['_ipr_panel_counter'] = 0
    st.markdown("""<style>
    :root { --ipr-navy:#162D4D; --ipr-border:#E4E9F1; }
    html,body,[class*="css"],.stApp {font-family:'Segoe UI',Arial,sans-serif;}
    .stApp {background:#F4F6FA;color:#162D4D;}
    .block-container {padding-top:2rem;padding-bottom:3rem;max-width:1560px;}
    h1 {font-size:2rem!important;letter-spacing:-.055rem;font-weight:700!important;color:#162D4D;}
    h2 {font-size:1.25rem!important;letter-spacing:-.02rem;color:#162D4D;}
    h3 {font-size:1.06rem!important;color:#162D4D;}
    [data-testid="stSidebar"] {background:#fff;border-right:1px solid var(--ipr-border);}
    [data-testid="stSidebarLogo"] {height:52px!important;width:242px!important;max-width:100%;object-fit:contain;}
    [data-testid="stSidebar"] .block-container {padding-top:1rem;}
    [data-testid="stSidebarNavLink"] {border-radius:8px;margin:3px 0;font-size:.87rem;}
    [data-testid="stSidebarNavLink"][aria-current="page"] {background:#EBF2FD;color:#245DA5;font-weight:600;}
    [data-testid="stMetric"] {background:white;border:1px solid var(--ipr-border);border-radius:12px;
       padding:18px 20px;box-shadow:0 2px 5px #162d4d03;height:100%;}
    [data-testid="stMetricLabel"] {color:#63728B;font-size:.82rem;}
    [data-testid="stMetricValue"] {color:#162D4D;font-size:1.8rem;font-weight:650;}
    [data-testid="stVerticalBlockBorderWrapper"]>div {border-color:var(--ipr-border);border-radius:12px;}
    [class*="st-key-ipr-panel-"] {background:white;border-color:var(--ipr-border)!important;border-radius:12px!important;box-shadow:0 2px 5px #162d4d03;}
    [data-testid="stDataFrame"], [data-testid="stPlotlyChart"] {border-radius:10px;overflow:hidden;}
    [data-testid="stExpander"] {background:white;border-color:var(--ipr-border);border-radius:10px;}
    .stButton>button,.stDownloadButton>button,.stFormSubmitButton>button {border-radius:8px;font-weight:600;min-height:40px;}
    [data-testid="stTabs"] button {font-weight:600;}
    .ipr-brand {display:flex;gap:12px;align-items:center;padding:8px 0 18px;}
    .ipr-brand-mark {background:#162D4D;border-radius:10px;width:42px;height:42px;display:grid;place-items:center;flex-shrink:0;}
    .ipr-brand strong {font-size:.93rem;line-height:1.35;display:block;}
    .ipr-brand small {color:#748299;font-size:.72rem;}
    .ipr-eyebrow {font-size:.69rem;text-transform:uppercase;letter-spacing:.15em;color:#748299;font-weight:650;margin-bottom:8px;}
    .ipr-subtitle {color:#687891;font-size:.92rem;margin-top:-8px;margin-bottom:22px;max-width:850px;}
    .ipr-badge {display:inline-flex;align-items:center;gap:6px;border-radius:6px;padding:4px 9px;
       font-size:.73rem;font-weight:600;border:1px solid currentColor;line-height:1.2;}
    .ipr-resource {display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:18px;}
    .ipr-resource strong {font-size:1.05rem;}.ipr-resource small {color:#748299;display:block;font-size:.75rem;margin-top:4px;}
    .ipr-event {display:flex;justify-content:space-between;align-items:center;gap:12px;padding:13px 0;border-bottom:1px solid #EDF0F5;}
    .ipr-event-title {font-size:.87rem;font-weight:600;}.ipr-event-meta {font-size:.75rem;color:#748299;margin-top:4px;}
    .ipr-footnote {font-size:.73rem;color:#748299;padding:16px 0;line-height:1.6;}
    @media(max-width:768px) {.block-container{padding:1.2rem .9rem;}h1{font-size:1.65rem!important;}
      [data-testid="stMetric"]{padding:12px;}[data-testid="stMetricValue"]{font-size:1.45rem;}}
    </style>""", unsafe_allow_html=True)


def panel():
    """Carte native avec classe CSS stable fournie par la cle Streamlit."""
    index = st.session_state.get('_ipr_panel_counter',0)
    st.session_state['_ipr_panel_counter'] = index+1
    return st.container(border=True,key=f'ipr-panel-{index}')


def brand() -> None:
    st.markdown('''<div class="ipr-brand"><div class="ipr-brand-mark">
    <svg width="25" height="25" viewBox="0 0 25 25" aria-hidden="true">
    <rect x="3" y="13" width="4" height="9" rx="1" fill="#9ABEF2"/>
    <rect x="10" y="8" width="4" height="14" rx="1" fill="#D0E0F8"/>
    <rect x="17" y="3" width="4" height="19" rx="1" fill="white"/></svg></div>
    <div><strong>Intelligent Production<br>Replanning</strong><small>PILOTAGE INDUSTRIEL</small></div></div>''',unsafe_allow_html=True)


def page_header(title: str, subtitle: str, section: str = "Espace de production") -> None:
    st.markdown(f'<div class="ipr-eyebrow">{escape(section)}</div>',unsafe_allow_html=True)
    st.title(title)
    st.markdown(f'<div class="ipr-subtitle">{escape(subtitle)}</div>',unsafe_allow_html=True)


def badge(value: str) -> str:
    tone = ("red" if value in {"DOWN","UNAVAILABLE","HIGH","FAILED","INFEASIBLE","MODEL_INVALID"}
            else "green" if value in {"AVAILABLE","COMPLETED","ACCEPTED","RESOLVED","OPTIMAL","FEASIBLE"}
            else "orange" if value in {"MEDIUM","PROPOSED","ANALYZED","IN_PROGRESS","BUSY"} else "muted")
    return f'<span class="ipr-badge" style="color:{COLORS[tone]}">{escape(label(value))}</span>'


def resource_heading(identifier: str, name: str, state: str) -> None:
    st.markdown(f'<div class="ipr-resource"><div><strong>{escape(identifier)}</strong>'
                f'<small>{escape(name)}</small></div>{badge(state)}</div>',unsafe_allow_html=True)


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
    """Confirmation conservee lors de la navigation ou apres un st.rerun()."""
    st.session_state["ipr_flash"] = message


def show_flash() -> None:
    message = st.session_state.pop("ipr_flash", None)
    if message:
        st.success(message,icon=":material/check_circle:")
