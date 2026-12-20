"""Historique, traces de decision et exports existants."""
import pandas as pd
import streamlit as st
from dashboard.components.client import api,download
from dashboard.components.design import page_header,panel,label,empty_state,workflow_next,metric_card
from dashboard.components.presentation import version_name,event_rows,filter_rows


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
        a,b = st.columns([3,1])
        search = a.text_input('Rechercher une version',placeholder='Identifiant ou méthode')
        state = b.selectbox('État',['Tous','PROPOSED','ACCEPTED','REJECTED','FAILED'],format_func=lambda x:'Tous' if x=='Tous' else label(x))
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
            st.dataframe(pd.DataFrame([{'Version':d['version_id'],'Décision':'Acceptation' if d['decision']=='ACCEPT' else 'Rejet',
                'Commentaire':d['comment'],'Date':d['created_at']} for d in reversed(decisions)]),width='stretch',hide_index=True)
        else:
            empty_state('Aucune décision enregistrée.')
    with tabs[2]:
        st.subheader('Événements industriels')
        st.dataframe(pd.DataFrame(event_rows(events)),width='stretch',hide_index=True)
        st.subheader('Historique des machines')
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
            for col,kind,title in [(cols[0],'schedule','Télécharger le planning CSV'),(cols[1],'kpis','Télécharger les KPI CSV')]:
                with col, panel():
                    st.subheader('Planning' if kind=='schedule' else 'Indicateurs de performance')
                    st.caption('Fichier UTF-8 compatible avec les tableurs.')
                    content = download(f"/exports/{selected['id']}/{kind}")
                    if content is not None:
                        st.download_button(title,content,file_name=f"{kind}-{selected['id'][:8]}.csv",mime='text/csv',width='stretch')
    workflow_next('Historique')
