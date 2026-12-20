"""Accueil du cockpit : indicateurs, alertes, planning appliqué et détails."""
from collections import Counter
from html import escape

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard.components.charts import gantt, style_figure
from dashboard.components.client import api
from dashboard.components.design import (
    COLORS, badge, empty_state, label, metric_card, page_header, panel,
    resource_heading, section_title, workflow_link, workflow_next,
)
from dashboard.components.presentation import machine_state, mean_utilization
from dashboard.components.telemetry import source_summary


def overview() -> None:
    twin = api('GET', '/twin')
    current = api('GET', '/schedules/current', optional=True)
    orders = api('GET', '/orders')
    events = api('GET', '/events')
    history = api('GET', '/schedules/history')
    alerts = api('GET', '/alerts')
    telemetry = api('GET', '/telemetry/status')

    refresh = page_header('Tableau de bord', 'Pilotage de la production, des engagements et des perturbations.',
                          'Accueil · Supervision', action_label='Actualiser',
                          action_icon=':material/refresh:', action_key='refresh-dashboard')
    if refresh:
        st.rerun()
    left = st.container()
    source = 'Données synthétiques' if twin.get('synthetic') else 'Données de l’usine'
    left.caption(f"{source}  ·  Instant simulé : {twin['now']} min  ·  Révision {twin['revision']}")
    left.caption(source_summary(telemetry))
    if twin.get('applied_plan_stale'):
        st.warning('La référence est conservée, mais les dernières perturbations nécessitent une replanification et une nouvelle validation.', icon=':material/warning:')

    kpis = current.get('kpis', {}) if current else {}
    utilization = mean_utilization(kpis)
    values = [
        ('Machines', len(twin['machines']), '▦', 'Ressources de production'),
        ('Disponibles', sum(m['state'] == 'AVAILABLE' for m in twin['machines']), '✓', 'État retourné par le backend'),
        ('En panne', sum(m['state'] == 'DOWN' for m in twin['machines']), '!', 'À prendre en compte'),
        ('Ordres en cours', sum(o['status'] == 'IN_PROGRESS' for o in orders), '↻', 'Commandes actives'),
        ('Ordres en retard', kpis.get('late_orders', '—'), '⌛', 'Selon le plan appliqué'),
        ('Utilisation', f'{utilization:.0%}' if utilization is not None else '—', '◴', 'Moyenne des machines'),
    ]
    columns = st.columns(6)
    for col, (title, value, icon, note) in zip(columns, values):
        with col:
            metric_card(title, value, icon, note)

    pending_events = [event for event in events if event['status'] == 'ANALYZED']
    with st.container():
        left, right = st.columns([1.55, 1], gap='large')
        with left, panel():
            section_title('Alertes et points de vigilance', f'{len(alerts)} alerte(s) enregistrée(s) · dernières alertes en premier')
            if alerts:
                for alert in list(reversed(alerts))[:4]:
                    critical = alert.get('severity') == 'HIGH'
                    classes = 'ipr-alert ipr-alert-critical' if critical else 'ipr-alert'
                    icon = '!' if critical else '◈'
                    st.markdown(
                        f'<div class="{classes}"><span class="ipr-alert-mark">{icon}</span><div>'
                        f'<strong>{escape(label(alert["type"]))} · {escape(alert.get("resource_id") or "Usine")}</strong>'
                        f'<div class="ipr-event-meta">{escape(alert["description"])}<br>'
                        f'Action recommandée : {escape(alert.get("recommended_action", "Consulter la surveillance"))}</div>'
                        f'</div>{badge(alert["severity"])}</div>',
                        unsafe_allow_html=True,
                    )
                workflow_link('monitoring', 'Consulter la surveillance', icon=':material/monitor_heart:')
            else:
                empty_state('Aucune alerte enregistrée.', 'Les règles et les observations apparaîtront ici après analyse.')
        with right, panel():
            section_title('À faire ensuite', 'Action proposée selon les données de production actuelles.')
            if not current:
                st.info('Aucun planning appliqué. Créez une proposition et faites-la valider.')
                workflow_link('planning', 'Créer une proposition', icon=':material/calendar_month:')
            elif pending_events:
                st.warning(f'{len(pending_events)} événement(s) analysé(s) en attente de replanification.')
                st.session_state['event'] = st.session_state.get('event') or pending_events[-1]['id']
                workflow_link('reoptimization', 'Traiter la perturbation', icon=':material/autorenew:')
            else:
                st.info('Vérifiez les capteurs ou déclarez une perturbation si nécessaire.')
                workflow_link('sensors', 'Ouvrir les capteurs', icon=':material/sensors:')

    with panel():
        section_title('Planning appliqué', 'Référence de production · horaires exprimés depuis l’origine de la simulation.')
        if current:
            gantt(current, twin['origin'], now=twin['now'], blocks=twin.get('blocks'), key='overview-gantt', show_table=False)
        else:
            empty_state('Aucun planning appliqué.', 'Générez une proposition puis examinez-la dans Validation et KPI.')
            workflow_link('planning', 'Aller au planning de production', icon=':material/calendar_month:')

    columns = st.columns([1.15, 1], gap='large')
    with columns[0], panel():
        section_title('État et charge des machines', 'État observé à l’instant simulé · utilisation issue du plan appliqué.')
        tasks = current['plan']['tasks'] if current else []
        for machine in twin['machines']:
            state, operation = machine_state(machine, tasks, twin['now'])
            resource_heading(machine['id'], machine['name'], state)
            value = kpis.get('utilization', {}).get(machine['id'])
            if value is not None:
                st.progress(min(1., max(0., value)), text=f'{value:.0%} d’utilisation · opération : {operation}')
            else:
                st.caption(f'Opération en cours : {operation} · utilisation non calculée')
    with columns[1], panel():
        section_title('Ordres de production', 'Répartition des statuts retournés par le backend.')
        counts = Counter(label(o['status']) for o in orders)
        if counts:
            figure = go.Figure(go.Pie(
                labels=list(counts), values=list(counts.values()), hole=.7,
                marker_colors=[COLORS['purple'], COLORS['teal'], COLORS['orange'], COLORS['green']],
                sort=False, textinfo='value', hovertemplate='%{label} · %{value}<extra></extra>',
            ))
            figure.add_annotation(text=f'<b>{len(orders)}</b><br>ordres', x=.5, y=.5, showarrow=False, font_size=17, font_color=COLORS['text'])
            st.plotly_chart(style_figure(figure, 280), width='stretch', key='orders-distribution')
        else:
            empty_state('Aucun ordre enregistré.')

    columns = st.columns([1.15, 1], gap='large')
    with columns[0], panel():
        section_title('Évolution des performances', 'Versions acceptées · chaque point garde le périmètre de son propre planning.')
        accepted = [version for version in history if version['state'] == 'ACCEPTED' and version.get('kpis')]
        if accepted:
            figure = go.Figure()
            for key, title, color in [('makespan', 'Makespan', COLORS['purple']), ('weighted_tardiness', 'Retard pondéré', COLORS['teal'])]:
                figure.add_trace(go.Scatter(
                    x=[version['id'][:8] for version in accepted],
                    y=[version['kpis'].get(key) for version in accepted],
                    mode='lines+markers', name=title, line=dict(color=color, width=3), marker_size=8,
                ))
            figure.update_yaxes(title='Minutes')
            st.plotly_chart(style_figure(figure), width='stretch', key='history-trend')
        else:
            empty_state('Pas encore de version acceptée.', 'Cette tendance s’appuiera sur les décisions réellement enregistrées.')
    with columns[1], panel():
        section_title('Derniers événements', 'Perturbations enregistrées et analysées dans l’usine.')
        if not events:
            empty_state('Aucun événement enregistré.')
        for event in list(reversed(events))[:5]:
            payload = event['payload']
            st.markdown(
                f'<div class="ipr-event"><div><div class="ipr-event-title">{escape(label(payload["type"]))}</div>'
                f'<div class="ipr-event-meta">{escape(payload.get("resource_id") or "Ordre client")} · t = {payload["time"]} min</div></div>'
                f'{badge(event["status"])}</div>',
                unsafe_allow_html=True,
            )
    workflow_next('Tableau de bord')
