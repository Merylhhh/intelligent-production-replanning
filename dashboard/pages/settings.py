"""Preferences de session uniquement ; aucun secret ni modele serveur n'est modifie."""
import streamlit as st
from dashboard.components.client import api
from dashboard.components.design import page_header,panel


def settings() -> None:
    page_header('Paramètres','Préférences de travail pour votre session et informations de connexion.')
    with panel():
        st.subheader('Préférences de planification')
        st.caption('Ces valeurs préremplissent les formulaires. Elles ne modifient pas la configuration serveur ou les plannings existants.')
        with st.form('session-preferences'):
            a,b = st.columns(2)
            methods = ['EDD','ATC','CP-SAT']
            method = a.selectbox('Méthode par défaut',methods,index=methods.index(st.session_state.get('pref_method','EDD')))
            seconds = b.number_input('Budget de calcul par défaut (s)',min_value=.1,max_value=300.,value=st.session_state.get('pref_seconds',10.))
            weights = {}
            cols = st.columns(4)
            for col,(name,title,default) in zip(cols,[('tardiness','Retard pondéré',100),('makespan','Makespan',1),('movement','Déplacement',2),('reassignment','Réaffectation',50)]):
                weights[name] = col.number_input(title,min_value=0,max_value=1000000,value=st.session_state.get('pref_'+name,default))
            a,b = st.columns(2)
            long_stop = a.number_input('Seuil d’arrêt prolongé (min)',min_value=1,value=st.session_state.get('pref_long_stop',60))
            margin = b.number_input('Marge de risque (min)',min_value=0,value=st.session_state.get('pref_margin',30))
            submitted = st.form_submit_button('Enregistrer les préférences',type='primary')
        if submitted:
            st.session_state.update(pref_method=method,pref_seconds=seconds,pref_long_stop=long_stop,pref_margin=margin)
            for name,value in weights.items():
                st.session_state['pref_'+name] = value
            st.success('Préférences enregistrées pour cette session.')
    with panel():
        st.subheader('Connexion et environnement')
        health = api('GET','/health')
        st.success('Backend accessible · '+health.get('database','PostgreSQL'))
        st.caption('L’interface communique avec le backend local par HTTP. Aucun mot de passe de base de données n’est affiché.')
        st.caption('Les connexions et identifiants restent gérés dans votre fichier .env local.')
    with st.expander('Périmètre des fonctionnalités'):
        st.write('Thème clair, navigation, préférences de session, filtres et visualisations sont disponibles dans cette version.')
        st.write('L’édition des ordres existants et la gestion de maintenance attendent des endpoints dédiés. Aucun état de maintenance n’est simulé dans l’interface.')
        st.caption('CP-SAT a provoqué un plantage natif lors des derniers essais de ce poste ; EDD et ATC restent les méthodes vérifiées.')
