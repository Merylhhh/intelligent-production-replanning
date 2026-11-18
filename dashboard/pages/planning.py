"""Planning, comparaison et validation : appels aux contrats backend existants."""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from dashboard.components.client import api
from dashboard.components.charts import gantt,kpi_cards,style_figure,utilization_chart
from dashboard.components.design import page_header,panel,empty_state,label,flash,COLORS,MACHINE_COLORS
from dashboard.components.presentation import version_name,change_rows,mean_utilization


def solver_controls(key: str, *, choose_method: bool = True) -> dict:
    a,b = st.columns([2,1])
    default = st.session_state.get('pref_method','EDD')
    methods = ['EDD','ATC','CP-SAT']
    if choose_method:
        method = a.selectbox('Méthode de planification',methods,index=methods.index(default),key=key+'method',
            help='EDD : échéances proches en premier. ATC : priorité et urgence. CP-SAT : objectif pondéré sous contraintes.')
    else:
        method = default
        a.caption('EDD : échéances · ATC : urgence et priorité · CP-SAT : optimisation sous contraintes')
    seconds = b.number_input('Budget de calcul (s)',min_value=.1,max_value=300.,
                             value=st.session_state.get('pref_seconds',10.),key=key+'seconds')
    with st.expander('Poids de l’objectif CP-SAT'):
        st.caption('Ces poids concernent CP-SAT. Les heuristiques EDD et ATC conservent leurs propres règles.')
        weights = {}
        columns = st.columns(4)
        for col,(name,title,default_value) in zip(columns,[('tardiness','Retard pondéré',100),('makespan','Makespan',1),
                                            ('movement','Déplacement temporel',2),('reassignment','Réaffectation',50)]):
            weights[name] = col.number_input(title,min_value=0,max_value=1000000,
                value=st.session_state.get('pref_'+name,default_value),key=key+name)
    return dict(method=method,seconds=seconds,weights=weights)


def remember_proposal(result: dict) -> None:
    st.session_state['proposal'] = result['id']
    if result['state']=='FAILED':
        st.error(f"Aucun planning applicable : {label(result['plan']['status'])}. La référence précédente est conservée.")
    else:
        st.success('Proposition calculée. Examinez les écarts avant de l’accepter ou de la rejeter.',icon=':material/check_circle:')
    for explanation in result['plan'].get('explanation',[]):
        st.caption(explanation)


def initial_planning() -> None:
    page_header('Planning de production','Construisez une proposition réalisable, puis choisissez la version à appliquer.')
    twin = api('GET','/twin')
    with panel():
        st.subheader('Générer un planning')
        request = solver_controls('initial-')
        if st.button('Générer une proposition',type='primary',icon=':material/calendar_month:'):
            with st.spinner('Calcul du planning et vérification des contraintes…'):
                remember_proposal(api('POST','/schedules/generate',json=request))
    history = api('GET','/schedules/history')
    if not history:
        empty_state('Aucun planning pour le moment.','Générez votre première proposition à l’aide du formulaire ci-dessus.')
        return
    default = st.session_state.get('proposal',history[-1]['id'])
    index = next((i for i,v in enumerate(history) if v['id']==default),len(history)-1)
    selected = st.selectbox('Version à visualiser',history,index=index,format_func=version_name,key='planning-version')
    st.caption(f"Statut du calcul : {label(selected['plan']['status'])} · version {selected['id']} · {label(selected['state'])}")
    kpi_cards(selected.get('kpis',{}))
    with panel():
        gantt(selected,twin['origin'],now=twin['now'],blocks=twin.get('blocks'),key='planning-gantt')
    if selected['state']=='PROPOSED':
        st.info('Cette version n’est pas appliquée. Ouvrez Validation et KPI pour prendre votre décision.')


def decision_panel(selected: dict, current: dict | None, twin: dict, key: str) -> None:
    """Le plan accepte est toujours determine par l'API, jamais par une copie locale."""
    st.subheader('Conséquences de la proposition')
    if selected.get('kpis'):
        kpi_cards(selected['kpis'],current['kpis'] if current else None)
        with st.expander('Utilisation par machine · plan B'):
            st.plotly_chart(utilization_chart(selected['kpis'].get('utilization',{})),width='stretch',key=key+'-utilization')
    columns = st.columns(2)
    with columns[0], panel():
        st.subheader('Plan A · référence appliquée')
        if current:
            gantt(current,twin['origin'],now=twin['now'],blocks=twin.get('blocks'),key=key+'-before',show_table=False)
            if current.get('stale'):
                st.caption('Référence historique à revalider après la perturbation.')
        else:
            empty_state('Aucune référence appliquée.','Il s’agit de la première proposition.')
    with columns[1], panel():
        st.subheader('Plan B · version examinée')
        gantt(selected,twin['origin'],now=twin['now'],blocks=twin.get('blocks'),key=key+'-after',show_table=False)
    if current:
        comparison = api('GET','/schedules/compare',params=dict(before_id=current['id'],after_id=selected['id']))
        changes = change_rows(comparison['changes'])
        with st.expander(f'Opérations modifiées · {len(changes)}',expanded=bool(changes)):
            if changes:
                st.dataframe(pd.DataFrame(changes),width='stretch',hide_index=True)
            else:
                st.caption('Aucune différence d’affectation ou d’horaire entre ces versions.')
    with st.expander('Explications du calcul et configuration'):
        for text in selected['plan'].get('explanation',[]):
            st.write(text)
        if selected.get('configuration'):
            st.json(selected['configuration'])
    with panel():
        st.subheader('Décision du planificateur')
        st.caption('Une acceptation revalide les contraintes côté serveur. Un rejet ne remplace jamais la référence.')
        comment = st.text_area('Commentaire de décision',key=key+'-comment',height=80,max_chars=2000)
        proposed = selected['state']=='PROPOSED'
        a,b = st.columns(2)
        if a.button('Accepter et appliquer',type='primary',icon=':material/check_circle:',disabled=not proposed,key=key+'-accept',width='stretch'):
            api('POST',f"/schedules/{selected['id']}/accept",json={'comment':comment})
            flash('Planning accepté et appliqué. La décision est enregistrée dans l’historique.')
            st.rerun()
        if b.button('Rejeter la proposition',icon=':material/cancel:',disabled=not proposed,key=key+'-reject',width='stretch'):
            api('POST',f"/schedules/{selected['id']}/reject",json={'comment':comment})
            flash('Proposition rejetée. La référence appliquée est conservée.')
            st.rerun()
    with st.expander('Simulation du scénario · SimPy'):
        st.caption('Exécution what-if : elle ne modifie ni les ressources ni le planning appliqué.')
        if st.button('Simuler ce scénario avec SimPy',disabled=not selected['plan']['tasks'],key=key+'-simulate'):
            with st.spinner('Simulation en cours…'):
                result = api('POST','/simulation',json={'version_id':selected['id'],'until':twin['horizon']})
            st.session_state[key+'-simulation'] = (selected['id'],result)
        saved = st.session_state.get(key+'-simulation')
        if saved and saved[0]==selected['id']:
            result = saved[1]
            st.caption(f"Opérations non terminées : {result['unfinished']} · Retard moyen : {result['mean_delay']:.1f} min")
            st.dataframe(pd.DataFrame(result['trace']),hide_index=True,width='stretch')


def validation() -> None:
    page_header('Validation et KPI','Comparez la référence et les propositions avant d’engager la production.')
    history = api('GET','/schedules/history')
    if not history:
        empty_state('Aucune proposition à examiner.','Commencez dans Planning de production.')
        return
    default = st.session_state.get('proposal',history[-1]['id'])
    index = next((i for i,v in enumerate(history) if v['id']==default),len(history)-1)
    selected = st.selectbox('Plan B · version à examiner',history,index=index,format_func=version_name,key='validation-version')
    decision_panel(selected,api('GET','/schedules/current',optional=True),api('GET','/twin'),'validation')


def reoptimization() -> None:
    page_header('Replanification intelligente','Comprenez la perturbation, mesurez ses conséquences et validez le prochain planning.')
    twin = api('GET','/twin')
    current = api('GET','/schedules/current',optional=True)
    history = api('GET','/schedules/history')
    pending = [e for e in api('GET','/events') if e['status']=='ANALYZED']
    if not pending:
        empty_state('Aucun événement en attente.','Enregistrez une perturbation dans Surveillance et événements, ou consultez les propositions dans Validation et KPI.')
        return
    event = st.selectbox('Événement à traiter',pending,format_func=lambda e:f"{label(e['payload']['type'])} · t={e['payload']['time']} min · {e['id'][:8]}")
    with panel():
        st.subheader('Analyse de la perturbation')
        analysis = event.get('analysis',{})
        st.write(analysis.get('reason','Analyse en attente.'))
        if analysis.get('origin')=='SENSOR_POLICY':
            st.info('Événement issu des mesures '+analysis.get('source','')+' · '+analysis.get('policy_reason',''))
            st.caption(analysis.get('assumption',''))
        impacted = analysis.get('affected_operations',[])
        a,b,c = st.columns(3)
        a.metric('Opérations impactées',len(impacted))
        b.metric('Instant',f"{event['payload']['time']} min")
        c.metric('Indisponibilité',f"{event['payload'].get('duration',0)} min")
        st.caption('Opérations : '+(', '.join(impacted) if impacted else 'aucune opération directement touchée'))
    request = solver_controls('replan-')
    if st.button('Calculer le nouveau planning',type='primary',icon=':material/autorenew:'):
        with st.spinner('Replanification avec préservation du passé…'):
            result = api('POST',f"/events/{event['id']}/replan",json=request)
        remember_proposal(result)
        history = api('GET','/schedules/history')
    proposals = [v for v in history if v.get('event_id')==event['id']]
    if proposals:
        default = st.session_state.get('proposal',proposals[-1]['id'])
        index = next((i for i,v in enumerate(proposals) if v['id']==default),len(proposals)-1)
        selected = st.selectbox('Proposition associée',proposals,index=index,format_func=version_name)
        decision_panel(selected,current,twin,'replan')
    elif current:
        with panel():
            st.subheader('Référence avant replanification')
            gantt(current,twin['origin'],now=twin['now'],blocks=twin.get('blocks'),key='replan-reference')


def algorithms() -> None:
    page_header('Comparaison des algorithmes','Évaluez plusieurs méthodes sur la même révision et la même référence de production.')
    with panel():
        methods = st.multiselect('Méthodes à comparer',['EDD','ATC','CP-SAT'],default=['EDD','ATC'])
        request = solver_controls('comparison-',choose_method=False)
        st.caption('Les résultats restent des propositions. Aucun planning n’est appliqué automatiquement.')
        if st.button('Lancer la comparaison',type='primary',disabled=len(methods)<2,icon=':material/compare_arrows:'):
            results = []
            progress = st.progress(0,text='Calcul des méthodes sélectionnées…')
            for i,method in enumerate(methods):
                result = api('POST','/schedules/generate',json={**request,'method':method})
                results.append(result)
                progress.progress((i+1)/len(methods),text=f'{method} · {label(result["plan"]["status"])}')
            st.session_state['algorithm_results'] = results
    results = st.session_state.get('algorithm_results',[])
    if not results:
        empty_state('Votre comparaison apparaîtra ici.','Sélectionnez au moins deux méthodes, puis lancez les calculs.')
        return
    if len({(r['basis_revision'],r.get('parent_id')) for r in results}) != 1:
        st.error('L’état de l’usine a changé entre les calculs. Relancez la comparaison pour obtenir un périmètre identique.')
        return
    rows = []
    for result in results:
        kpis = result.get('kpis',{})
        utilization = mean_utilization(kpis)
        rows.append({'Méthode':result['plan']['method'],'Statut':label(result['plan']['status']),
            'Makespan (min)':kpis.get('makespan'),'Retard pondéré (min)':kpis.get('weighted_tardiness'),
            'Ordres en retard':kpis.get('late_orders'),'Utilisation (%)':utilization*100 if utilization is not None else None,
            'Calcul (s)':result['plan'].get('computation_seconds'),'Version':result['id'][:8]})
    frame = pd.DataFrame(rows)
    st.caption(f"Révision comparée : {results[0]['basis_revision']} · Les heuristiques ne prouvent pas l’optimalité.")
    st.dataframe(frame,hide_index=True,width='stretch')
    usable = frame[frame['Makespan (min)'].notna()]
    a,b = st.columns(2)
    for col,metric in [(a,'Makespan (min)'),(b,'Retard pondéré (min)')]:
        with col, panel():
            st.subheader(metric)
            if not usable.empty:
                figure = go.Figure(go.Bar(x=usable['Méthode'],y=usable[metric],marker_color=MACHINE_COLORS,
                                         text=usable[metric],textposition='outside'))
                st.plotly_chart(style_figure(figure),width='stretch',key='algorithm-'+metric)
            else:
                empty_state('Aucune solution exploitable dans cette comparaison.')
    st.caption('Le retard affiché est pondéré par les priorités, conformément au KPI renvoyé par le backend.')
