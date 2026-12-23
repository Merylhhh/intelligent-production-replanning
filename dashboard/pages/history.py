"""Historique, traces de decision et exports existants."""
from datetime import datetime
from zoneinfo import ZoneInfo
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
    if refresh:
        st.rerun()
    a, b, c = st.columns([2, 2, 1], vertical_alignment="bottom")
    today = datetime.now(ZoneInfo("Europe/Paris")).date()
    day = a.date_input("Journée à consulter", value=today, min_value=datetime(1900,1,1).date(),
                       max_value=datetime(2100,12,31).date(), format="DD/MM/YYYY", key="history-date")
    if not day:
        st.info("Sélectionnez une date.")
        return
    simulated = b.selectbox("Horloge", ["Enregistrement", "Simulation"],
        help="La date réelle d’enregistrement ou la date des mesures et des opérations simulées. En simulation, les décisions suivent l’heure de production du planning et conservent leur date réelle.") == "Simulation"
    path = f"/history/day.csv?day={day.isoformat()}&simulated={str(simulated).lower()}"
    page_key = f"day-page-{day}-{simulated}"
    data = api("GET", "/history/day", params={"day": day.isoformat(), "simulated": simulated,
                                             "page": st.session_state.get(page_key, 1)})
    history, decisions, events = data["versions"], data["decisions"], data["events"]
    available = any(data.get(k) for k in ("events","versions","decisions","runs","machines")) or any(data["counts"].values())
    c.download_button("Exporter CSV", lambda: download(path), file_name=f"historique-{day}.csv",
                      mime="text/csv", disabled=not available, key=f"export-{day}-{simulated}", on_click="ignore")
    if not available:
        st.info("Aucune donnée disponible pour cette journée.")
        return
    st.caption("Journée complète · heure de Paris · archives incluses. Le CSV contient toutes les pages.")
    pages = (max(data["counts"].values()) + data["page_size"] - 1) // data["page_size"]
    if pages > 1:
        st.number_input("Page des mesures, alertes et traces", min_value=1, max_value=pages, key=page_key)
    summary = [('Versions', len(history), '\u25a4', 'Calculs enregistr\u00e9s'),
               ('\u00c0 examiner', sum(v['state'] == 'PROPOSED' for v in history), '\u25c8', 'Propositions ouvertes'),
               ('D\u00e9cisions', len(decisions), '\u2713', 'Acceptations et rejets'),
               ('\u00c9v\u00e9nements', len(events), '\u2197', 'Journal industriel')]
    columns = st.columns(4)
    for col, args in zip(columns, summary):
        with col:
            metric_card(*args)
    tabs = st.tabs(['Versions des plannings','Décisions','Événements et machines','Exports CSV', 'Mesures et simulations', 'Ordres'])
    with tabs[0]:
        reports = [e for e in reversed(events) if e["analysis"].get("replanning")]
        if reports:
            with st.expander("Journal des pannes et des retours"):
                incident = st.selectbox("Incident", reports, format_func=lambda e:
                    f"{e.get('instant', e['created_at'])[:19]} · {e['payload']['resource_id']} · {label(e['payload']['type'])} · {e['id'][:8]}")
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
        rows = [{'Version':v['id'],'Méthode':v['plan']['method'],'État':'En attente' if v['state']=='PROPOSED' else label(v['state']),
                 'Calcul':label(v['plan']['status']),'Révision':v['basis_revision'],'Heure':v.get('instant',v['created_at']), 'Créée le':v['created_at'],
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
                'Commentaire':d['comment'],'Heure':d.get('instant',d['created_at']),'Date':d['created_at']} for d in reversed(decisions)]),width='stretch',hide_index=True)
        else:
            empty_state('Aucune décision enregistrée.')
    with tabs[2]:
        st.subheader("Alertes et anomalies")
        st.caption(f"{data['counts']['alerts']} alertes sur la journée.")
        if data["alerts"]:
            st.dataframe([{"Heure": a["instant"], "Ressource": a.get("resource_id"), "Type": label(a["type"]),
                           "Description": a.get("description"), "Clôture": a.get("closed_at"),
                           "Archivée": bool(a["archived_at"]), "Événement": a.get("event_id")} for a in data["alerts"]],
                         hide_index=True, width="stretch")
        st.subheader('Événements industriels')
        st.caption('Retrouvez les perturbations et leurs effets sur les opérations.')
        st.dataframe(pd.DataFrame(event_rows(events)),width='stretch',hide_index=True)
        st.subheader('Historique des machines')
        st.caption('Les horaires et les durées sont en minutes de production.')
        rows = data["machines"]
        st.dataframe(pd.DataFrame([{'Heure':r['instant'],'Machine':r['machine_id'],'Événement':r['event_id'],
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

    with tabs[4]:
        st.subheader("Simulations")
        st.caption("Chaque exécution conserve ses horaires et ses résultats.")
        if data["runs"]:
            st.dataframe(pd.json_normalize(data["runs"]), hide_index=True, width="stretch")
        if data["trace"]:
            st.caption(f"{data['counts']['trace']} étapes de simulation")
            st.dataframe(pd.json_normalize(data["trace"]), hide_index=True, width="stretch")
        st.subheader("Mesures et états des machines")
        st.caption(f"{data['counts']['readings']} mesures dans la journée.")
        if data["readings"]:
            readings = pd.json_normalize(data["readings"])
            readings.insert(0, "État", readings.get("running", pd.Series(index=readings.index, dtype=object)).map({True: "Marche", False: "Arrêt"}).fillna("Inconnu"))
            readings = readings.rename(columns={"instant":"Heure", "machine_id":"Machine",
                "temperature_c":"Température (°C)", "vibration_mm_s":"Vibration (mm/s)", "current_a":"Courant (A)"})
            first = ["Heure", "Machine", "État", "Température (°C)", "Vibration (mm/s)", "Courant (A)"]
            st.dataframe(readings.reindex(columns=first+[k for k in readings if k not in first]), hide_index=True, width="stretch")
        elif not data["runs"] and not data["trace"]:
            st.info("Aucune mesure ni simulation ce jour.")
    with tabs[5]:
        st.subheader("Ordres de production")
        st.caption("Ordres importés ou présents dans les versions de cette journée.")
        if data["orders"]:
            st.dataframe(data["orders"], hide_index=True, width="stretch")
        else:
            st.info("Aucun ordre enregistré ce jour.")
