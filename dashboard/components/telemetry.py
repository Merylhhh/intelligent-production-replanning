"""Presentation de la preuve de detection et de sa politique de replanification."""
import streamlit as st
from dashboard.components.client import api
from dashboard.components.design import label,badge,flash

POLICY_LABELS = {'READY':'Événement justifié','REVIEW_REQUIRED':'Examen humain requis',
    'ALREADY_COVERED':'Arrêt déjà enregistré',
    'NO_IMPACT':'Aucun impact direct','DEFERRED':'Décision différée','HISTORICAL':'Mesure historique',
    'OUTSIDE_HORIZON':'Hors horizon','EVENT_CREATED':'Événement créé'}


def alert_policy(alert: dict, key: str) -> None:
    policy = alert.get('policy') or {}
    if not policy:
        return
    source = {'SIMULATED':'Simulée','IMPORTED':'Importée','WOKWI':'Wokwi'}.get(
        alert.get('source'),'Importée / simulateur externe')
    st.caption(f"Source : {source} · Détecteur : {alert.get('detector','Règle')} · Mesure : {alert.get('reading_id','—')}")
    st.write('**Décision :** '+POLICY_LABELS.get(policy.get('status'),policy.get('status','À examiner')))
    st.write(policy.get('reason',''))
    st.caption('Opérations concernées : '+(', '.join(policy.get('affected_operations',[])) or 'aucune'))
    if alert.get('event_id'):
        st.success('Événement lié : '+alert['event_id'])
        st.caption('Consultez Replanification intelligente. Le nouveau planning attend toujours votre acceptation.')
        return
    permitted = policy.get('status') in {'READY','REVIEW_REQUIRED','NO_IMPACT'}
    st.caption(policy.get('assumption','')+' La politique est réévaluée par le serveur à la confirmation.')
    confirmation = st.checkbox('Je confirme cette indisponibilité estimée',key=key+'-confirm',disabled=not permitted)
    if st.button('Créer l’événement depuis cette alerte',key=key+'-event',disabled=not permitted or not confirmation):
        result = api('POST',f"/telemetry/alerts/{alert['id']}/event")
        st.session_state['event'] = result['event_id']
        flash('Événement enregistré et jumeau actualisé. Calculez puis examinez une nouvelle proposition.')
        st.rerun()


def source_summary(status: dict) -> str:
    counts = status.get('source_counts',{})
    return (f"{counts.get('SIMULATED',0)} mesures synthétiques · {counts.get('WOKWI',0)} mesures Wokwi · "
            f"{counts.get('GENERATOR',0)} mesures du générateur de secours · "
            f"{counts.get('IMPORTED',0)} mesures importées · aucune connexion de capteur physique")
    return (f"{counts.get('SIMULATED',0)} mesures synthétiques · {counts.get('WOKWI',0)} mesures Wokwi · "
            f"{counts.get('IMPORTED',0)} mesures importées · aucune connexion de capteur physique")
