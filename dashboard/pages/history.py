"""Historique, traces de decision et exports existants."""
import pandas as pd
import streamlit as st
from dashboard.components.client import api,download
from dashboard.components.design import page_header,panel,label,empty_state,workflow_next,metric_card
from dashboard.components.presentation import version_name,event_rows,filter_rows


def performance(history):
    rows = []
    for version in history:
        if not version.get('event_id'):
            continue
        cfg = version['configuration']
        advice = cfg.get('rl', {})
        agent = advice.get('dqn') or {}
        outcome = cfg.get('outcome', {})
        rows.append({'Version':version['id'][:8], 'Date':version['created_at'],
                     'Mode':cfg.get('mode', advice.get('mode', 'MANUAL')),
                     'Modèle':agent.get('version'), 'Conseil':agent.get('method'),
                     'Exécution':version['plan']['method'], 'Décision':label(version['state']),
                     'Repli':advice.get('fallback') if advice.get('mode')=='ASSISTED' else None,
                     'Retard prévu':version['kpis'].get('weighted_tardiness'),
                     'Retard constaté':outcome.get('weighted_tardiness'), 'Source':outcome.get('source')})
    if not rows:
        st.caption('Aucune replanification enregistrée.')
        return
    st.dataframe(rows, hide_index=True, width='stretch')
    st.caption('Retard pondéré en minutes. Un bilan absent reste vide. Les simulations sont identifiées.')
    twin = api('GET','/twin')
    current = next((v for v in history if v['id']==twin.get('applied_version_id')), None)
    if (not current or not current.get('event_id') or twin.get('applied_plan_stale')
            or current['configuration'].get('outcome')):
        return
    st.write('Bilan de la référence appliquée · ' + current['id'][:8])
    st.caption('Saisir les minutes de fin après exécution de toutes les commandes. Enregistrement unique.')
    with st.form('outcome-' + current['id']):
        values = {o['id']: st.number_input(o['id'], min_value=o['received'], max_value=1000000,
                  value=None, step=1, key=current['id']+'-end-'+o['id']) for o in twin['orders']}
        sources = ['SIMULATION'] if twin['synthetic'] else ['SIMULATION','PRODUCTION']
        source = st.selectbox('Origine du bilan', sources)
        if st.form_submit_button('Enregistrer le bilan'):
            if None in values.values():
                st.warning('Renseigner toutes les minutes de fin.')
            else:
                api('POST', f"/schedules/{current['id']}/outcome",
                    json={'source':source,'completion_minutes':values})
                st.rerun()


def history_exports() -> None:
    refresh = page_header('Historique', 'Versions, d\u00e9cisions et \u00e9v\u00e9nements de production.',
                          action_label='Actualiser', action_icon=':material/refresh:', action_key='refresh-history')
    history = api('GET','/schedules/history')
    decisions = api('GET','/validations')
    events = api('GET', '/events')
    if refresh:
        st.rerun()
    summary = [('Versions', len(history), '\u25a4', 'Calculs enregistr\u00e9s'),
               ('\u00c0 examiner', sum(v['state'] == 'PROPOSED' for v in history), '\u25c8', 'Propositions ouvertes'),
               ('D\u00e9cisions', len(decisions), '\u2713', 'Acceptations et rejets'),
               ('\u00c9v\u00e9nements', len(events), '\u2197', 'Journal industriel')]
    columns = st.columns(4)
    for col, args in zip(columns, summary):
        with col:
            metric_card(*args)
    tabs = st.tabs(['Versions des plannings','Décisions','Événements et machines','Exports CSV'])
    with tabs[0]:
        reports = [e for e in reversed(events) if e["analysis"].get("replanning")]
        if reports:
            with st.expander("Journal des pannes et des retours"):
                incident = st.selectbox("Incident", reports, format_func=lambda e:
                    f"{e['created_at'][:19]} · {e['payload']['resource_id']} · {label(e['payload']['type'])} · {e['id'][:8]}")
                report = incident["analysis"]["replanning"]
                st.write(report["justification"])
                if report.get("fallback"):
                    st.caption(report["fallback"])
                rows = [dict(Planning="Avant", **report["before"])]
                for version in history:
                    if version["id"] in report["proposals"]:
                        rows.append(dict(Planning=version_name(version),
                                         Recommandée=version["id"] == report["recommended_id"], **version["kpis"]))
                st.dataframe(pd.DataFrame(rows).reindex(columns=["Planning","Recommandée","total_delay",
                             "late_orders","makespan","changed_operations"]).rename(columns={
                             "total_delay":"Retard (min)", "late_orders":"Ordres en retard",
                             "makespan":"Fin (min)", "changed_operations":"Modifications"}), hide_index=True)
                for d in decisions:
                    if d["version_id"] in report["proposals"]:
                        st.caption(f"{d['created_at']} · {d['version_id'][:8]} · {d['decision']} · {d['comment']}")
        a,b = st.columns([3,1])
        search = a.text_input('Rechercher une version',placeholder='Identifiant ou méthode')
        state = b.selectbox('État',['Tous','PROPOSED','ACCEPTED','REJECTED','FAILED','SUPERSEDED'],format_func=lambda x:'Tous' if x=='Tous' else label(x))
        rows = [{'Version':v['id'],'Méthode':v['plan']['method'],'État':label(v['state']),
                 'Calcul':label(v['plan']['status']),'Révision':v['basis_revision'],'Créée le':v['created_at'],
                 'Temps de calcul (s)':v['plan'].get('computation_seconds',0)} for v in reversed(history) if state=='Tous' or v['state']==state]
        frame = filter_rows(rows,search)
        if frame.empty:
            empty_state('Aucune version ne correspond aux filtres.')
        else:
            st.dataframe(frame,width='stretch',hide_index=True)
        st.caption('Acceptée indique une décision historique. La référence actuelle est la version affichée dans le tableau de bord.')
    with tabs[1]:
        if decisions:
            st.dataframe(pd.DataFrame([{'Version':d['version_id'],'Décision':{'ACCEPT':'Acceptation','REJECT':'Rejet','UNDO':'Annulation'}[d['decision']],
                'Commentaire':d['comment'],'Date':d['created_at']} for d in reversed(decisions)]),width='stretch',hide_index=True)
        else:
            empty_state('Aucune décision enregistrée.')
    with tabs[2]:
        if st.toggle("Consulter les archives", key="history-archive"):
            kind = st.radio("Archives", ["Alertes", "Événements"], horizontal=True)
            if kind == "Alertes":
                page = st.number_input("Page de 100 alertes", min_value=1, value=1)
                archived = api("GET", "/alerts", params={"archived": True, "offset": (page-1)*100, "limit": 100})
                st.dataframe([{"Date": a["date"], "Ressource": a["resource_id"], "Type": label(a["type"]),
                               "Description": a["description"], "Événement": a.get("event_id")} for a in archived],
                             hide_index=True, width="stretch")
            else:
                st.dataframe(event_rows(api("GET", "/events", params={"archived": True})), hide_index=True, width="stretch")

        st.subheader('Événements industriels')
        st.caption('Retrouvez les perturbations et leurs effets sur les opérations.')
        st.dataframe(pd.DataFrame(event_rows(events)),width='stretch',hide_index=True)
        st.subheader('Historique des machines')
        st.caption('Les horaires et les durées sont en minutes de production.')
        rows = api('GET','/machine-history')
        st.dataframe(pd.DataFrame([{'Machine':r['machine_id'],'Événement':r['event_id'],
            'Type':label(r['payload']['type']),'Instant (min)':r['payload']['time'],'Durée (min)':r['payload']['duration']} for r in rows]),width='stretch',hide_index=True)
    with tabs[3]:
        exportable = [v for v in history if v['plan']['tasks']]
        if not exportable:
            empty_state('Aucune version exportable.','Un planning contenant des opérations est nécessaire.')
        else:
            selected = st.selectbox('Version à exporter',exportable,format_func=version_name)
            cols = st.columns(2)
            for col,kind,title in [(cols[0],'schedule','Télécharger le planning CSV'),(cols[1],'kpis','Télécharger les indicateurs CSV')]:
                with col, panel():
                    st.subheader('Planning' if kind=='schedule' else 'Indicateurs de performance')
                    st.caption('Fichier UTF-8 compatible avec les tableurs.')
                    content = download(f"/exports/{selected['id']}/{kind}")
                    if content is not None:
                        st.download_button(title,content,file_name=f"{kind}-{selected['id'][:8]}.csv",mime='text/csv',width='stretch')
