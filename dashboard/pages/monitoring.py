"""Surveillance et creation explicite des quatre perturbations existantes."""
import pandas as pd
import streamlit as st
from dashboard.components.client import api
from dashboard.components.design import page_header,panel,label,badge,empty_state,flash
from dashboard.components.presentation import event_rows
from dashboard.components.telemetry import alert_policy


def event_form(twin: dict) -> None:
    st.subheader('Déclarer une perturbation')
    st.caption('L’événement sera enregistré, analysé et intégré à l’état de l’usine. La nouvelle planification reste soumise à votre décision.')
    kind = st.selectbox('Type d’événement',['MACHINE_DOWN','MACHINE_DELAY','URGENT_ORDER','MOLD_UNAVAILABLE'],format_func=label,key='event-type')
    with st.form('industrial-event'):
        a,b = st.columns(2)
        time = a.number_input('Instant de l’événement (min)',min_value=twin['now'],max_value=twin['horizon'],value=twin['now'])
        payload = dict(type=kind,time=time)
        if kind=='URGENT_ORDER':
            identifier = b.text_input('Identifiant unique de l’ordre',placeholder='URG-013')
            product = a.selectbox('Produit',[p['id'] for p in twin['products']])
            quantity = b.number_input('Quantité',min_value=1,value=40)
            deadline = a.number_input('Échéance (min)',min_value=1,value=max(1,twin['now']+180))
            priority = b.slider('Priorité',1,10,10)
            payload['order'] = dict(id=identifier,product_id=product,quantity=quantity,received=time,deadline=deadline,priority=priority)
        else:
            group = twin['molds'] if kind=='MOLD_UNAVAILABLE' else twin['machines']
            payload['resource_id'] = b.selectbox('Ressource concernée',[r['id'] for r in group])
            payload['duration'] = a.number_input('Durée d’indisponibilité (min)',min_value=1,value=120)
            b.caption('Exemple : instant 50 + durée 120 → arrêt de la minute 50 à la minute 170.')
        submitted = st.form_submit_button('Enregistrer et analyser l’événement',type='primary')
    if submitted:
        if kind=='URGENT_ORDER' and (not identifier.strip() or deadline < time):
            st.error('Renseignez un identifiant unique et une échéance au moins égale à l’instant de l’événement.')
            return
        if kind!='URGENT_ORDER' and time+payload['duration'] > twin['horizon']:
            st.error('L’indisponibilité dépasse l’horizon de production. Réduisez sa durée ou son instant de début.')
            return
        result = api('POST','/events',json=payload)
        st.session_state['event'] = result['id']
        flash(f"Événement enregistré. {len(result.get('affected_operations',[]))} opération(s) impactée(s). Ouvrez Replanification intelligente.")
        st.rerun()


def monitoring() -> None:
    page_header('Surveillance et événements','Détectez les situations à risque et préparez une réponse adaptée aux perturbations.')
    twin = api('GET','/twin')
    alerts = api('GET','/alerts')
    events = api('GET','/events')
    a,b,c = st.columns(3)
    a.metric('Alertes enregistrées',len(alerts))
    b.metric('Événements à traiter',sum(e['status']=='ANALYZED' for e in events))
    c.metric('Machines en panne',sum(m['state']=='DOWN' for m in twin['machines']))
    tabs = st.tabs(['Alertes et surveillance','Déclarer un événement','Journal des événements'])
    with tabs[0]:
        with st.expander('Règles et seuils de surveillance',expanded=not alerts):
            with st.form('monitoring-rules'):
                a,b = st.columns(2)
                long_stop = a.number_input('Seuil d’arrêt prolongé (min)',min_value=1,value=st.session_state.get('pref_long_stop',60))
                margin = b.number_input('Marge de risque avant échéance (min)',min_value=0,value=st.session_state.get('pref_margin',30))
                submitted = st.form_submit_button('Exécuter les règles de surveillance',type='primary')
            if submitted:
                result = api('POST','/monitoring/run',json=dict(long_stop=long_stop,deadline_margin=margin))
                flash(f'{len(result)} alerte(s) enregistrée(s) après analyse de l’état actuel.')
                st.rerun()
        severity = st.selectbox('Criticité',['Toutes','HIGH','MEDIUM','LOW'],format_func=lambda x:'Toutes' if x=='Toutes' else label(x))
        selected = [a for a in reversed(alerts) if severity=='Toutes' or a['severity']==severity]
        if not selected:
            empty_state('Aucune alerte à afficher.','Exécutez les règles de surveillance ou modifiez le filtre de criticité.')
        for alert in selected[:30]:
            with panel():
                st.markdown(badge(alert['severity']),unsafe_allow_html=True)
                st.markdown(f"**{label(alert['type'])} · {alert['resource_id']}**")
                st.write(alert['description'])
                st.caption('Action recommandée : '+alert['recommended_action'])
                st.caption(f"Instant : {alert['time']} min · {alert.get('date','')}")
                if alert.get('reading_id'):
                    alert_policy(alert,'monitor-'+alert['id'])
                else:
                    st.caption('Origine : règles sur le jumeau numérique ; aucune acquisition matérielle directe.')
        if len(selected)>30:
            st.caption('Les 30 dernières alertes sont présentées ci-dessus. L’historique complet reste disponible ci-dessous.')
        with st.expander('Toutes les alertes enregistrées'):
            st.dataframe(pd.DataFrame([{'Type':label(a['type']),'Ressource':a['resource_id'],'Criticité':label(a['severity']),
                'Instant (min)':a['time'],'Description':a['description'],'Action recommandée':a['recommended_action']} for a in selected]),hide_index=True,width='stretch')
    with tabs[1]:
        event_form(twin)
    with tabs[2]:
        rows = event_rows(events)
        for row,event in zip(rows,reversed(events)):
            row['Criticité'] = 'Critique' if event['payload']['type'] in {'MACHINE_DOWN','MOLD_UNAVAILABLE','URGENT_ORDER'} else 'Attention'
        st.caption('Criticité de présentation : panne, moule indisponible et ordre urgent = critique ; retard machine = attention.')
        if rows:
            st.dataframe(pd.DataFrame(rows),width='stretch',hide_index=True)
        else:
            empty_state('Aucun événement enregistré.')
