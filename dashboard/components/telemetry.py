"""Presentation de la preuve de detection et de sa politique de replanification."""
import streamlit as st
from dashboard.components.client import api
from dashboard.components.design import flash

POLICY_LABELS = {'READY':'Événement justifié','REVIEW_REQUIRED':'Examen humain requis',
    'ALREADY_COVERED':'Arrêt déjà enregistré',
    'NO_IMPACT':'Aucun impact direct','DEFERRED':'Décision différée','HISTORICAL':'Mesure historique',
    'OUTSIDE_HORIZON':'Hors horizon','EVENT_CREATED':'Événement créé'}


def _stop_review(alert: dict, key: str) -> dict | None:
    machine, minute = alert['resource_id'], alert['time']
    if not st.toggle(f'Examiner l’arrêt de {machine} à la minute {minute}', key=key+'-review'):
        st.caption('Vérifiez la reprise et comparez les plannings avant de déclarer une panne.')
        return None
    path = f"/telemetry/alerts/{alert['id']}/review"
    preview = api('GET', path)
    st.caption('Une presse inactive peut être en attente de production. Vérifiez la cause avant de confirmer une panne.')
    evidence = preview['policy']['stop_review']
    lower, upper = evidence['minimum_minutes'], evidence['maximum_minutes']
    if lower <= upper:
        duration = min(evidence['duration_minutes'], upper)
        if lower < upper:
            duration = st.number_input('Durée proposée (min)', min_value=lower, max_value=upper,
                                       value=duration, key=key+'-duration-'+evidence['review_id'])
        if duration != evidence['duration_minutes']:
            preview = api('GET', path, params={'duration_minutes': duration})
            evidence = preview['policy']['stop_review']
    restart = evidence['first_restart']
    a, b, c = st.columns(3)
    a.metric('Dernier signal d’arrêt', f"Min {evidence['last_stopped']}")
    b.metric('Première reprise', f'Min {restart}' if restart is not None else 'Non observée')
    c.metric('Durée retenue', f"{evidence['duration_minutes']} min")
    st.caption(f"Reprise retenue à la minute {evidence['end']} · {evidence['history_count']} arrêts comparables. "
               f"Proposition initiale de {evidence['suggested_minutes']} min. {preview['policy']['assumption']}")
    if restart is not None and evidence['minimum_minutes'] < evidence['maximum_minutes']:
        st.warning(f"Mesures espacées. La durée est comprise entre {evidence['minimum_minutes']} "
                   f"et {evidence['maximum_minutes']} min, en supposant un seul arrêt continu.")
    if preview['comparisons']:
        st.write('**Comparaison avant décision**')
        rows = []
        for candidate in preview['comparisons']:
            kpis = candidate['kpis']
            if kpis is None:
                st.warning(f"{candidate['method']} · Aucun planning valide obtenu ({candidate['status']}).")
                continue
            rows.append({'Méthode': candidate['method'], 'Retard pondéré': kpis['weighted_tardiness'],
                         'Commandes en retard': kpis['late_orders'], 'Fin (min)': kpis['makespan'],
                         'Stabilité': f"{kpis['stability']:.1%}", 'Livraison à temps': f"{kpis['on_time_delivery']:.1%}"})
        if rows:
            st.dataframe(rows, hide_index=True, width='stretch')
        st.caption('Cet aperçu ne crée aucun événement et ne modifie pas le planning appliqué.')
    return preview['policy']


def alert_policy(alert: dict, key: str) -> None:
    policy = alert.get('policy') or {}
    if not policy:
        return
    source = {'SIMULATED':'Simulée','IMPORTED':'Importée','WOKWI':'Wokwi'}.get(
        alert.get('source'),'Importée / simulateur externe')
    st.caption(f"Source : {source} · Détecteur : {alert.get('detector','Règle')} · Mesure : {alert.get('reading_id','—')}")
    if alert.get('type') == 'SENSOR_STOP' and not alert.get('event_id'):
        policy = _stop_review(alert, key)
        if policy is None:
            return
    review = policy.get('stop_review')
    st.write('**Décision :** '+POLICY_LABELS.get(policy.get('status'),policy.get('status','À examiner')))
    st.write(policy.get('reason',''))
    st.caption('Opérations concernées : '+(', '.join(policy.get('affected_operations',[])) or 'aucune'))
    if alert.get('event_id'):
        st.success('Événement lié : '+alert['event_id'])
        if review:
            st.caption(f"Arrêt confirmé de la minute {review['start']} à {review['end']} "
                       f"({review['duration_minutes']} min). {policy['assumption']}")
        st.caption('Consultez Replanification intelligente. Le nouveau planning attend toujours votre acceptation.')
        return
    permitted = policy.get('status') in {'READY','REVIEW_REQUIRED','NO_IMPACT'}
    request = {}
    if review:
        key += '-' + review['review_id']
        request['json'] = {name: review[name] for name in ('duration_minutes', 'review_id')}
        message = f"Je confirme l’arrêt de {alert['resource_id']} pendant {review['duration_minutes']} min"
    else:
        st.caption(policy.get('assumption','')+' La politique est réévaluée par le serveur à la confirmation.')
        message = 'Je confirme cette indisponibilité estimée'
    confirmation = st.checkbox(message,key=key+'-confirm',disabled=not permitted)
    if st.button('Créer l’événement depuis cette alerte',key=key+'-event',disabled=not permitted or not confirmation):
        result = api('POST',f"/telemetry/alerts/{alert['id']}/event", **request)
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
