"""Graphiques coherents ; couleurs et annotations issues des donnees de l'API."""
from html import escape
from datetime import timedelta
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from dashboard.components.design import COLORS, MACHINE_COLORS, label, empty_state
from dashboard.components.presentation import task_segments


def style_figure(figure: go.Figure, height: int = 290) -> go.Figure:
    figure.update_layout(template='plotly_white',height=height,
        font=dict(family='Segoe UI, Arial, sans-serif',color=COLORS['navy'],size=12),
        paper_bgcolor='rgba(0,0,0,0)',plot_bgcolor='rgba(0,0,0,0)',
        margin=dict(l=10,r=10,t=18,b=20),legend=dict(orientation='h',y=-0.2,x=0),
        hoverlabel=dict(bgcolor='white',font_size=12))
    figure.update_xaxes(gridcolor=COLORS['grid'],zeroline=False)
    figure.update_yaxes(gridcolor=COLORS['grid'],zeroline=False)
    return figure


def build_gantt(version: dict, origin: str, now: int = 0, blocks: list[dict] | None = None, moved=()) -> go.Figure:
    tasks = version['plan']['tasks']
    machines = sorted({t['machine_id'] for t in tasks})
    colors = {m:MACHINE_COLORS[i%len(MACHINE_COLORS)] for i,m in enumerate(machines)}
    base = pd.Timestamp(origin)
    figure = go.Figure()
    last_end = max((t['end'] for t in tasks),default=0)
    # One trace per continuous machine stop, even for overlapping incidents.
    windows = []
    for stop in sorted((b for b in blocks or [] if b["resource_type"] == "machine"),
                       key=lambda b: (b["resource_id"], b["start"])):
        if (windows and windows[-1]["resource_id"] == stop["resource_id"]
                and stop["start"] <= windows[-1]["end"]):
            windows[-1]["end"] = max(windows[-1]["end"], stop["end"])
        else:
            windows.append(stop.copy())
    for block in windows:
        if block['resource_type'] == 'machine' and block['resource_id'] in machines and block['start'] < last_end:
            figure.add_trace(go.Bar(name='Indisponibilité',showlegend=False,orientation='h',
                y=[block['resource_id']],base=[(base+timedelta(minutes=block['start'])).isoformat()],
                x=[(min(last_end,block['end'])-block['start'])*60000],width=.86,
                marker=dict(color=COLORS['machine_block'],line=dict(width=0)),
                hovertemplate=f"Indisponibilité · {block['start']}–{block['end']} min<extra></extra>"))
    segments = task_segments(tasks,now)
    seen: set[str] = set()
    for row in segments:
        phase, machine = row['phase'], row['machine_id']
        name = machine if phase == 'Production' else phase
        color = colors[machine] if phase == 'Production' else COLORS['machine_config'] if phase == 'Configuration' else COLORS['machine_pause']
        status = row['status']
        highlight = row['operation_id'] in moved
        figure.add_trace(go.Bar(name=name,legendgroup=name,showlegend=name not in seen,orientation='h',
            y=[machine],base=[(base+timedelta(minutes=row['segment_start'])).isoformat()],
            x=[(row['segment_end']-row['segment_start'])*60000],width=.55,
            marker=dict(color=color,opacity=.55 if status == 'COMPLETED' else 1,
                        pattern=dict(shape='/' if phase == 'Configuration' else 'x' if phase == 'Pause' else ''),
                        line=dict(color=COLORS['purple'] if highlight else COLORS['text'] if status == 'IN_PROGRESS' else COLORS['card'], width=3 if highlight else 1.3)),
            text=[escape(row['order_id']) if phase == 'Production' else ''],textposition='inside',
            insidetextfont=dict(color='white',size=11),
            customdata=[[escape(row['operation_id']),escape(row['order_id']),escape(row['mold_id']),
                         phase,label(status),row['segment_start'],row['segment_end'],row['duration']]],
            hovertemplate='<b>%{customdata[1]}</b> · %{customdata[0]}<br>Moule : %{customdata[2]}<br>'
                          '%{customdata[3]} · %{customdata[4]}<br>%{customdata[5]} → %{customdata[6]} min'
                          '<br>Travail total : %{customdata[7]} min<extra></extra>'))
        seen.add(name)
    figure.update_layout(barmode='overlay',bargap=.3)
    figure.update_xaxes(type='date',title=None,tickformat='%H:%M\n%d/%m')
    figure.update_yaxes(autorange='reversed',categoryorder='array',categoryarray=machines,title=None)
    if tasks and 0 < now <= max(last_end,1):
        instant = (base+timedelta(minutes=now)).isoformat()
        figure.add_shape(type='line',xref='x',yref='paper',x0=instant,x1=instant,y0=0,y1=1,
                         line=dict(color=COLORS['purple'],width=1,dash='dot'))
        figure.add_annotation(x=instant,y=1.08,xref='x',yref='paper',text='Instant simulé',showarrow=False,font_size=10)
    return style_figure(figure,max(290,95+len(machines)*65))


def gantt(version: dict, origin: str, *, now: int = 0, blocks: list[dict] | None = None,
          key: str | None = None, show_table: bool = True, moved=()) -> None:
    if not version['plan']['tasks']:
        empty_state('Aucune opération à afficher.','Cette version ne contient pas de planning exploitable.')
        return
    st.plotly_chart(build_gantt(version,origin,now,blocks,moved),width='stretch',key=key,
                    config={'displaylogo':False,'scrollZoom':False})
    st.caption('Couleur : machine · Hachures : configuration / pause · Teinte atténuée : terminée · Contour foncé : en cours')
    if show_table:
        with st.expander('Détail des opérations'):
            frame = pd.DataFrame([{'Ordre':t['order_id'],'Opération':t['operation_id'],'Machine':t['machine_id'],
                'Moule':t['mold_id'],'Début (min)':t['start'],'Fin (min)':t['end'],
                'Travail (min)':t['duration'],'Setup (min)':t['setup'],
                'Pauses (min)':sum(p['end']-p['start'] for p in t.get('pauses',[]))} for t in version['plan']['tasks']])
            st.dataframe(frame,width='stretch',hide_index=True)


def kpi_cards(kpis: dict, before: dict | None = None) -> None:
    if not kpis:
        empty_state('Indicateurs indisponibles.','Les KPI apparaissent après un calcul réalisable.')
        return
    columns = st.columns(4)
    for col,(key,title) in zip(columns,[('weighted_tardiness','Retard pondéré · min'),('late_orders','Ordres en retard'),
                                      ('makespan','Fin de production · min'),('changed_operations','Opérations modifiées')]):
        delta = kpis[key]-before[key] if before and key in before and key in kpis else None
        col.metric(title,kpis.get(key,'—'),delta=delta,delta_color='inverse')
    st.caption(f"Livraison à temps : {kpis.get('on_time_delivery',0):.0%}  ·  "
               f"Stabilité : {kpis.get('stability',1):.0%}  ·  Calcul : {kpis.get('computation_seconds',0):.3f} s")


def utilization_chart(utilization: dict) -> go.Figure:
    figure = go.Figure(go.Bar(x=[v*100 for v in utilization.values()],y=list(utilization),orientation='h',
                             marker_color=MACHINE_COLORS[:len(utilization)],text=[f'{v:.0%}' for v in utilization.values()],
                             textposition='outside',hovertemplate='%{y} · %{x:.1f} %<extra></extra>'))
    figure.update_xaxes(range=[0,max(110,max(utilization.values(),default=0)*110)],ticksuffix=' %')
    figure.update_yaxes(autorange='reversed')
    return style_figure(figure,230)
