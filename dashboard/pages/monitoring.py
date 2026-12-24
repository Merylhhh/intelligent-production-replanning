"""Surveillance et creation explicite des quatre perturbations existantes."""
import pandas as pd
import streamlit as st
from dashboard.components.client import api
from dashboard.components.design import page_header,panel,label,badge,empty_state,flash,workflow_next,metric_card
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
        flash(f"Événement enregistré. {len(result.get('affected_operations',[]))} opération(s) impactée(s). Ouvrez Replanification.")
        st.rerun()


def monitoring() -> None:
    analyze = page_header('Surveillance et événements', 'Alertes, seuils et perturbations à traiter.',
                            action_label='Analyser la surveillance', action_icon=':material/monitor_heart:',
                            action_key='header-run-monitoring')
    twin = api('GET','/twin')
    alerts = [a for a in api('GET','/alerts') if a.get('active', True)]
    events = api('GET','/events')
    if analyze:
        result = api('POST', '/monitoring/run', json=dict(
            long_stop=st.session_state.get('pref_long_stop', 60),
            deadline_margin=st.session_state.get('pref_margin', 30)))
        flash(f"{len(result)} alerte(s) ajout\u00e9e(s) apr\u00e8s analyse.")
        st.rerun()
    summary = [('Alertes', len(alerts), '\u0021', 'Surveillance enregistr\u00e9e'),
               ('\u00c9v\u00e9nements \u00e0 traiter', sum(e['status'] == 'ANALYZED' for e in events), '\u25c8', 'Statut analys\u00e9'),
               ('Machines en panne', sum(m['state'] == 'DOWN' for m in twin['machines']), '\u00d7', '\u00c9tat du jumeau'),
               ('\u00c9v\u00e9nements totaux', len(events), '\u25a4', 'Journal industriel')]
    columns = st.columns(4)
    for col, args in zip(columns, summary):
        with col:
            metric_card(*args)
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
    workflow_next('Surveillance et événements')


def active_alerts():
    return api("GET", "/alerts", params={"active": True})


def reason(alert):
    messages = {"MACHINE_DOWN": "Arrêt déclaré par l’opérateur.", "SENSOR_STOP": "La machine est à l’arrêt.",
                "SENSOR_VIBRATION": "Les vibrations dépassent le seuil.",
                "SENSOR_CURRENT_HIGH": "Le courant est trop élevé.", "SENSOR_CURRENT_LOW": "Le courant est trop faible.",
                "SENSOR_ACCELERATION": "L’accélération dépasse le seuil.",
                "SENSOR_LOW_PRODUCTION": "La cadence est trop faible.",
                "EWMA_TEMPERATURE": "La température s’écarte de la normale.",
                "SENSOR_TEMPERATURE": "La température dépasse le seuil."}
    return messages.get(alert["type"], "Une anomalie a été détectée.")


def machine_card(item, alert):
    from dashboard.pages.sensors import _reading_status
    sample = item["sample"]
    status = item["status"]
    detail = reason(alert) if alert else ""
    if sample and not alert:
        level, message = _reading_status(sample)
        if level != "🟢 Normal":
            status, detail = "ATTENTION", message.capitalize() + "."
    color, title = {"NORMAL": ("green", "Normal"), "ATTENTION": ("orange", "Attention"),
                    "DOWN": ("red", "En panne"), "NO_DATA": ("gray", "Pas de données")}[status]
    with panel():
        st.markdown(f"**{item['machine_id']}**  :{color}-badge[{title}]")
        for name, key, unit in (("Température", "temperature_c", "°C"),
                                ("Vibration", "vibration_mm_s", "mm/s"), ("Courant", "current_a", "A")):
            value = sample.get(key)
            number = f"{value:.1f} {unit}".replace(".", ",") if value is not None else "—"
            st.markdown(f"{name}  **{number}**")
        if detail:
            st.caption(detail)


def curves(rows, now):
    import plotly.graph_objects as go
    from dashboard.pages.sensors import TEMP_LIMIT, VIBRATION_LIMIT, CURRENT_HIGH, CURRENT_LOW
    from dashboard.components.charts import style_figure
    from dashboard.components.design import COLORS
    series = [("Température (°C)", "temperature_c", [TEMP_LIMIT]),
              ("Vibration (mm/s)", "vibration_mm_s", [VIBRATION_LIMIT]),
              ("Courant (A)", "current_a", [CURRENT_LOW, CURRENT_HIGH])]
    for col, (title, field, limits) in zip(st.columns(3), series):
        with col:
            st.markdown("**" + title + "**")
            fig = go.Figure(go.Scatter(x=[r["at"] for r in rows], y=[r[field] for r in rows],
                            mode="lines+markers", marker_size=3, line_color=COLORS["purple"]))
            for limit in limits:
                fig.add_hline(y=limit, line_color=COLORS["red"], line_dash="dot", annotation_text=f"{limit:g}")
            fig.update_xaxes(type="date", tickformat="%H:%M:%S", nticks=4)
            if now:
                end = pd.Timestamp(now)
                fig.update_xaxes(range=[end-pd.Timedelta(180, unit="s"), end])
            fig.update_yaxes(rangemode="tozero")
            st.plotly_chart(style_figure(fig, 220), width="stretch", key="live-"+field)


@st.fragment(run_every=2)
def live_panel(ids):
    from dashboard.components.design import workflow_switch
    machine = st.session_state.get("live-machine", ids[0])
    data = api("GET", "/telemetry/live", params={"machine_id": machine})
    ages = [m["age"] for m in data["machines"] if m["age"] is not None]
    age = min(ages, default=None)
    if age is not None and age <= data["stale"]:
        st.success(f"Capteurs connectés, dernière mesure il y a {age} s")
    else:
        silence = "Aucune mesure reçue" if age is None else f"Aucune mesure depuis {age // 60} min {age % 60} s"
        cause = "Vérifiez que la simulation est lancée." if data["connected"] else "La connexion au serveur de mesures est interrompue."
        st.error(f"{silence}. {cause}")
    alerts = {a["resource_id"]: a for a in data["alerts"]}
    for col, item in zip(st.columns(len(ids)), data["machines"]):
        with col:
            machine_card(item, alerts.get(item["machine_id"]))
    left, right = st.columns([3, 1])
    left.subheader("Trois dernières minutes")
    left.caption("Les pointillés rouges indiquent les seuils d’alerte.")
    right.selectbox("Machine à suivre", ids, key="live-machine")
    curves(data["readings"], data.get("now"))
    st.subheader("Alertes actives")
    st.caption("Aucune alerte en cours." if not alerts else "Une seule ligne par machine concernée.")
    for machine, alert in alerts.items():
        a, b = st.columns([4, 1])
        a.warning(machine + " · " + reason(alert))
        if alert.get("event_id"):
            if b.button("Replanifier", key="review-"+alert["id"]):
                st.session_state["event"] = alert["event_id"]
                workflow_switch("reoptimization")
        elif alert.get("policy", {}).get("status") in {"READY", "REVIEW_REQUIRED", "NO_IMPACT"}:
            with st.expander("Examiner l’alerte de " + machine):
                alert_policy(alert, "live-"+alert["id"], expert=False)


def live():
    from dashboard.components.design import workflow_switch
    page_header("Surveillance", "Suivez les machines en direct ou signalez un arrêt.")
    twin = api("GET", "/twin")
    live_panel([m["id"] for m in twin["machines"]])
    disabled = not twin.get("applied_version_id") or twin.get("applied_plan_stale")
    if disabled:
        st.info("Validez un planning à jour avant de déclarer une panne manuellement.")
    with st.form("report-failure"):
        left, right = st.columns(2)
        machine = left.selectbox("Machine en panne", [m["id"] for m in twin["machines"]])
        duration = right.number_input("Durée prévue (min)", min_value=1, value=120)
        submit = st.form_submit_button("Déclarer une panne", type="primary", disabled=disabled)
    if submit:
        if twin["now"] + duration > twin["horizon"]:
            st.error("La durée dépasse la période de production.")
            return
        event = api("POST", "/events", json=dict(type="MACHINE_DOWN", resource_id=machine,
                                                time=twin["now"], duration=duration))
        st.session_state["event"] = event["id"]
        with st.spinner("Calcul du nouveau planning…"):
            from dashboard.pages.planning import generate_plan
            path = f"/events/{event['id']}/replan"
            generate_plan(path)
            api("POST", path, json={"method": "CP-SAT", "seconds": 5, "mode": "ASSISTED"})
        workflow_switch("reoptimization")
