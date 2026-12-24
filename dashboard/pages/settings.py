"""Outils avancés, chargés à la demande."""
from pathlib import Path
import pandas as pd
import streamlit as st
from dashboard.components.client import api
from dashboard.components.design import EXPERT_TOOL, page_header, panel


def preferences(*, planning_only=False):
    with panel():
        st.subheader('Préférences de planification')
        st.caption('Ces choix concernent le planning initial et les pannes déclarées pendant cette session.')
        with st.form('session-preferences'):
            a,b = st.columns(2)
            methods = ['EDD','ATC','CP-SAT']
            method = a.selectbox('Méthode par défaut',methods,index=methods.index(st.session_state.get('pref_method','CP-SAT')), help='CP-SAT optimise sous contraintes. EDD suit les échéances. ATC tient compte des urgences et des priorités.')
            seconds = b.number_input('Budget de calcul par défaut (s)',min_value=.1,max_value=300.,value=st.session_state.get('pref_seconds',5.))
            weights = {}
            cols = st.columns(4)
            for col,(name,title,default) in zip(cols,[('tardiness','Retard pondéré',100),('makespan','Fin de production',1),('movement','Déplacement',2),('reassignment','Réaffectation',50)]):
                weights[name] = col.number_input(title,min_value=0,max_value=1000000,value=st.session_state.get('pref_'+name,default))
            if not planning_only:
                a,b = st.columns(2)
                long_stop = a.number_input('Seuil d’arrêt prolongé (min)',min_value=1,value=st.session_state.get('pref_long_stop',60))
                margin = b.number_input('Marge de risque (min)',min_value=0,value=st.session_state.get('pref_margin',30))
            submitted = st.form_submit_button('Enregistrer les préférences',type='secondary' if planning_only else 'primary')
        if submitted:
            st.session_state.update(pref_method=method,pref_seconds=seconds)
            if not planning_only:
                st.session_state.update(pref_long_stop=long_stop,pref_margin=margin)
            for name,value in weights.items():
                st.session_state['pref_'+name] = value
            st.success('Préférences enregistrées pour cette session.')


def diagnostics():
    st.subheader("Connexions et diagnostic")
    st.caption("Vérifiez le serveur, les capteurs et le moteur de calcul.")
    health = api("GET", "/health")
    mqtt = api("GET", "/health/mqtt")
    solver = api("GET", "/capabilities")["cp_sat"]
    st.metric("Serveur", "Connecté" if health["status"] == "ok" else "Indisponible")
    st.metric("Capteurs MQTT", "Connectés" if mqtt.get("connected") else "Déconnectés",
              help="MQTT est le protocole utilisé pour recevoir les mesures.")
    if mqtt.get("last_error"):
        st.warning(mqtt["last_error"])
    if st.button("Tester CP-SAT", help="Teste le moteur de planification sans enregistrer de planning."):
        solver = api("POST", "/diagnostics/cp-sat")
    st.write(solver.get("reason") or solver["state"])


ROOT = Path(__file__).resolve().parents[2]


def validation_mode():
    from dashboard.components.client import api_url
    from urllib.parse import urlparse
    from tempfile import NamedTemporaryFile
    st.subheader("Mode de validation")
    st.caption("Ce choix concerne les prochaines pannes détectées pour tous les utilisateurs de cette usine.")
    automatic = api("GET", "/capabilities")["automatic_plan_application"]
    modes = ["proposition", "automatique"]
    st.info("Mode actuel · " + modes[int(automatic)])
    if urlparse(api_url()).hostname not in {"localhost", "127.0.0.1", "::1"}:
        st.caption("Pour un serveur distant, changez config/validation.toml sur le serveur.")
        return
    mode = st.radio("Après une panne", modes, index=int(automatic), format_func=lambda v:
                    "Demander une validation humaine" if v == "proposition" else "Appliquer la recommandation automatiquement")
    if st.button("Enregistrer le mode", disabled=mode == modes[int(automatic)]):
        path = ROOT / "config/validation.toml"
        try:
            with NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf8") as temp:
                temp.write(f'mode = "{mode}"\n')
            Path(temp.name).replace(path)
        except OSError:
            st.error("Impossible de mettre à jour le fichier de validation.")
        else:
            st.rerun()


def benchmark():
    import json
    st.subheader("Comparaison des méthodes", help="Double DQN et PPO sont des agents entraînés par apprentissage par renforcement.")
    path = ROOT / "app/rl/multi/benchmark.json"
    if not path.is_file():
        st.info("Aucune évaluation enregistrée.")
        return
    data = json.loads(path.read_text(encoding="utf8"))
    st.caption(f"Résultats enregistrés sur {data['test']} journées de test à quatre incidents.")
    names = {"DQN": "Double DQN", "Hybrid": "Mode assisté", "Previous": "Modèle précédent"}
    rows = [{"Méthode": names.get(name, name), "Score": row["score"],
             "Retard pondéré (min)": row["tardiness"], "Fin (min)": row["makespan"],
             "À l’heure (%)": 100 * row["on_time"], "Stabilité (%)": 100 * row["stability"]}
            for name, row in data["results"].items()]
    table = pd.DataFrame(rows).round(2)
    st.dataframe(table, hide_index=True, width="stretch")
    st.download_button("Télécharger les résultats", table.to_csv(index=False), "evaluation.csv", "text/csv")
    with st.expander("PPO et réglages RL · lecture seule"):
        st.caption("Les agents choisissent une méthode de calcul. PPO donne un avis consultatif.")
        st.json({key: data[key] for key in ("versions", "selection", "train", "validation")})


def settings():
    from dashboard.pages import monitoring, sensors, planning, history
    page_header("Paramètres", "Choisissez les réglages et les outils à utiliser pour cette session.")
    tools = {
        "Planification": preferences,
        "Mesures complètes": lambda: history.history_exports(expert=True),
        "Mode de validation": validation_mode,
        "Règles et seuils": monitoring.monitoring,
        "Capteurs, simulation et import JSON": sensors.sensors,
        "Comparaison des méthodes et modèles RL": benchmark,
        "Comparer sur les ordres actuels": planning.algorithms,
        "Calcul après incident": planning.expert_replanning,
        "Validation détaillée": planning.validation,
        "Suivi du modèle": lambda: history.performance(api("GET", "/schedules/history")),
        "Connexions et diagnostic": diagnostics,
    }
    choice = st.selectbox("Mode expert", list(tools), help="JSON est le format des fichiers de mesures. Les seuils de détection sont dans Capteurs et simulation.")
    token = EXPERT_TOOL.set(True)
    try:
        tools[choice]()
    finally:
        EXPERT_TOOL.reset(token)
