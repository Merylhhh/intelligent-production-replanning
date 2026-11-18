"""Tableau de bord a partir des seuls etats et historiques retournes par l'API."""
from collections import Counter
from html import escape
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from dashboard.components.client import api
from dashboard.components.design import (page_header,panel,section_title,resource_heading,badge,label,
                                         empty_state,COLORS,MACHINE_COLORS)
from dashboard.components.charts import gantt,style_figure
from dashboard.components.presentation import machine_state,mean_utilization
from dashboard.components.telemetry import source_summary


def overview() -> None:
    twin = api('GET','/twin')
    current = api('GET','/schedules/current',optional=True)
    orders = api('GET','/orders')
    events = api('GET','/events')
    history = api('GET','/schedules/history')
    telemetry = api('GET','/telemetry/status')
    page_header('Tableau de bord','Une vue partagée des ressources, des engagements et du planning appliqué.')
    left,right = st.columns([5,1])
    source = 'Données synthétiques' if twin.get('synthetic') else 'Données de l’usine'
    left.caption(f"{source}  ·  Instant simulé : {twin['now']} min  ·  Révision {twin['revision']}")
    st.caption(source_summary(telemetry))
    if right.button('Actualiser',icon=':material/refresh:',width='stretch'):
        st.rerun()
    if twin.get('applied_plan_stale'):
        st.warning('La référence est conservée, mais les dernières perturbations nécessitent une replanification et une nouvelle validation.',icon=':material/warning:')
    kpis = current.get('kpis',{}) if current else {}
    utilization = mean_utilization(kpis)
    columns = st.columns(6)
    values = [('Machines',len(twin['machines'])),('Disponibles',sum(m['state']=='AVAILABLE' for m in twin['machines'])),
              ('En panne',sum(m['state']=='DOWN' for m in twin['machines'])),
              ('Ordres en cours',sum(o['status']=='IN_PROGRESS' for o in orders)),
              ('Ordres en retard',kpis.get('late_orders','—')),
              ('Utilisation',f'{utilization:.0%}' if utilization is not None else '—')]
    for col,(title,value) in zip(columns,values):
        col.metric(title,value)
    st.write('')
    with panel():
        section_title('Planning de production','Référence actuellement appliquée · temps exprimés depuis l’origine de la simulation')
        if current:
            gantt(current,twin['origin'],now=twin['now'],blocks=twin.get('blocks'),key='overview-gantt',show_table=False)
        else:
            empty_state('Votre premier planning reste à créer.','Ouvrez Planning de production, générez une proposition, puis acceptez-la dans Replanification intelligente ou Validation et KPI.')
    st.write('')
    columns = st.columns([1.2,1])
    with columns[0], panel():
        section_title('État des machines','État observé à l’instant simulé ; utilisation issue de la référence appliquée.')
        tasks = current['plan']['tasks'] if current else []
        for machine in twin['machines']:
            state,operation = machine_state(machine,tasks,twin['now'])
            resource_heading(machine['id'],machine['name'],state)
            value = kpis.get('utilization',{}).get(machine['id'])
            if value is not None:
                st.progress(min(1.,max(0.,value)),text=f'{value:.0%} d’utilisation · opération : {operation}')
            else:
                st.caption(f'Opération en cours : {operation} · utilisation non calculée')
    with columns[1], panel():
        section_title('Répartition des ordres','Statuts retournés par le backend, sans estimation locale.')
        counts = Counter(label(o['status']) for o in orders)
        if counts:
            figure = go.Figure(go.Pie(labels=list(counts),values=list(counts.values()),hole=.72,
                marker_colors=[COLORS['blue'],COLORS['green'],COLORS['orange']],sort=False,
                textinfo='value',hovertemplate='%{label} · %{value}<extra></extra>'))
            figure.add_annotation(text=f'<b>{len(orders)}</b><br>ordres',x=.5,y=.5,showarrow=False,font_size=17)
            st.plotly_chart(style_figure(figure,290),width='stretch',key='orders-distribution')
        else:
            empty_state('Aucun ordre enregistré.')
    st.write('')
    columns = st.columns([1.2,1])
    with columns[0], panel():
        section_title('Évolution des performances','Historique des versions acceptées ; chaque point représente son propre périmètre de commandes.')
        accepted = [v for v in history if v['state']=='ACCEPTED' and v.get('kpis')]
        if accepted:
            figure = go.Figure()
            for key,title,color in [('makespan','Makespan',COLORS['blue']),('weighted_tardiness','Retard pondéré',COLORS['orange'])]:
                figure.add_trace(go.Scatter(x=[v['id'][:8] for v in accepted],y=[v['kpis'].get(key) for v in accepted],
                    mode='lines+markers',name=title,line=dict(color=color,width=2),marker_size=7))
            figure.update_yaxes(title='Minutes')
            st.plotly_chart(style_figure(figure),width='stretch',key='history-trend')
        else:
            empty_state('Pas encore de version acceptée.','La courbe se construit à partir de vos décisions ; aucune évolution fictive n’est affichée.')
    with columns[1], panel():
        section_title('Derniers événements','Perturbations enregistrées et analysées dans l’usine.')
        if not events:
            empty_state('Aucun événement enregistré.','La simulation d’une panne est disponible dans Surveillance et événements.')
        for event in list(reversed(events))[:5]:
            payload = event['payload']
            st.markdown(f'<div class="ipr-event"><div><div class="ipr-event-title">{escape(label(payload["type"]))}</div>'
                f'<div class="ipr-event-meta">{escape(payload.get("resource_id") or "Ordre client")} · t = {payload["time"]} min</div></div>'
                f'{badge(event["status"])}</div>',unsafe_allow_html=True)
