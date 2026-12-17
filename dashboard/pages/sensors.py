"""Pipeline reel de simulation, ingestion, stockage, detection et politique d'evenement."""
import json
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from dashboard.components.client import api
from dashboard.components.design import page_header,panel,empty_state,flash,COLORS
from dashboard.components.charts import style_figure
from dashboard.components.telemetry import alert_policy,source_summary


def is_wokwi(row: dict) -> bool:
    return row['source'] == 'IMPORTED' and row['id'].startswith('wokwi-')


def wokwi_overview(twin, status):
    if not status.get('source_counts', {}).get('IMPORTED'):
        return
    # The API returns the most recent observations in chronological order.
    recent = api('GET', '/telemetry/readings', params={'limit': 300})
    latest = {r['machine_id']: r for r in recent if is_wokwi(r)}
    if not latest:
        return
    limits = {s['machine_id']: s['config']['temperature_limit'] for s in status['streams']
              if s['source'] == 'IMPORTED'}
    rows = []
    for machine in twin['machines']:
        mid = machine['id']
        row = latest.get(mid)
        if row is None:
            rows.append({'Presse': mid, 'État': 'Sans mesure récente'})
            continue
        limit = limits.get(mid)
        rows.append({
            'Presse': mid, 'Minute': row['time'],
            'État': {True: 'En marche', False: 'Arrêt signalé', None: 'Indéterminé'}[row['running']],
            'Température (°C)': row['temperature_c'],
            'Seuil (°C)': limit,
            'Seuil atteint': '—' if limit is None else 'Oui' if row['temperature_c'] >= limit else 'Non',
            'Accélération X (m/s²)': row.get('acceleration_x_m_s2'),
            'Vibration estimée (mm/s)': row.get('vibration_mm_s'),
            'Courant (A)': row.get('current_a'),
            'Cycle moyen (s)': row.get('cycle_time_s'),
            'Pièces / minute': row.get('produced_quantity'),
        })
    with panel():
        st.subheader('Dernières mesures Wokwi')
        st.caption('Les 300 mesures les plus récentes sont examinées. Comparez les minutes pour repérer un flux en retard.')
        st.dataframe(pd.DataFrame(rows), width='stretch', hide_index=True)
        st.caption('Le courant provient d’une entrée analogique simulée. La vibration est une estimation à 12 Hz. '
                   'Le compteur indique les pièces terminées pendant la minute. Le cycle moyen reste vide sans pièce terminée.')


@st.fragment(run_every="60s")
def sensors() -> None:
    page_header('Sources et capteurs simulés','Mesures simulées ou importées → PostgreSQL → règles et EWMA → validation humaine.')
    twin = api('GET','/twin')
    status = api('GET','/telemetry/status')
    st.info(source_summary(status),icon=':material/info:')
    st.caption('Cette page est actualisée automatiquement chaque minute pendant son affichage.')
    st.button('Actualiser les mesures', key='sensor-refresh')
    wokwi_overview(twin, status)
    machine = st.selectbox('Machine observée',[m['id'] for m in twin['machines']],key='sensor-machine')
    readings = api('GET','/telemetry/readings',params={'machine_id':machine,'limit':300})
    alerts = [a for a in api('GET','/telemetry/alerts') if a['resource_id']==machine]
    a,b,c = st.columns(3)
    a.metric('Mesures affichées',len(readings))
    b.metric('Alertes du flux',len(alerts))
    c.metric('Événements liés',sum(bool(a.get('event_id')) for a in alerts))
    tabs = st.tabs(['Acquisition et simulation','Mesures et EWMA','Alertes et politique','Import JSON'])
    with tabs[0],panel():
        st.subheader('Générer une séquence de mesures')
        st.caption('Valeurs entièrement synthétiques : température, vibration, courant et état marche/arrêt. Les horodatages suivent l’origine de la simulation, pas une horloge physique.')
        existing = next((s for s in status['streams'] if s['machine_id']==machine and s['source']=='SIMULATED'),None)
        config = existing['config'] if existing else dict(alpha=.3,target_temperature=60.,baseline_sigma=1.,limit_sigma=3.,
            warmup=5,consecutive=2,temperature_limit=80.,stop_minutes=120,precaution_minutes=15)
        with st.form('sensor-simulation'):
            a,b = st.columns(2)
            scenario = a.selectbox('Scénario',['NORMAL','TEMPERATURE_DRIFT','STOP'],
                format_func=lambda x:{'NORMAL':'Production normale','TEMPERATURE_DRIFT':'Dérive progressive de température','STOP':'Arrêt simulé de la machine'}[x],index=1)
            count = b.number_input('Nombre de mesures',min_value=5,max_value=200,value=18)
            interval = a.number_input('Intervalle entre mesures (min)',min_value=1,max_value=60,value=1)
            seed = b.number_input('Graine reproductible',min_value=0,max_value=1000000,value=42)
            mode = st.radio('Politique de création des événements',['REVIEW','AUTO_STOP'],
                format_func=lambda x:'Examiner chaque alerte avant de créer un événement' if x=='REVIEW' else 'Créer les événements d’arrêt impactant le planning uniquement',
                help='Les dérives thermiques demandent toujours une confirmation. Aucun mode n’accepte automatiquement un planning.')
            with st.expander('Référence EWMA et durées estimées'):
                st.caption('Référence fictive, non calibrée sur une usine. Les paramètres sont conservés par machine/source pour ne pas réinitialiser l’historique silencieusement.')
                if existing:
                    st.caption('Flux existant : paramètres verrouillés pour préserver la continuité de détection.')
                a,b,c = st.columns(3)
                target = a.number_input('Cible température (°C)',min_value=-50.,max_value=400.,value=float(config['target_temperature']),disabled=bool(existing))
                sigma = b.number_input('Écart-type de référence',min_value=.01,max_value=100.,value=float(config['baseline_sigma']),disabled=bool(existing))
                alpha = c.number_input('Coefficient EWMA λ',min_value=.01,max_value=1.,value=float(config['alpha']),disabled=bool(existing))
                limit_sigma = a.number_input('Largeur des limites (σ)',min_value=1.,max_value=6.,value=float(config['limit_sigma']),disabled=bool(existing))
                warmup = b.number_input('Mesures de chauffe',min_value=2,max_value=100,value=config['warmup'],disabled=bool(existing))
                consecutive = c.number_input('Dépassements consécutifs',min_value=1,max_value=20,value=config['consecutive'],disabled=bool(existing))
                temperature_limit = a.number_input('Seuil thermique (°C)',min_value=-50.,max_value=500.,value=float(config['temperature_limit']),disabled=bool(existing))
                stop_minutes = b.number_input('Arrêt estimé (min)',min_value=1,max_value=1440,value=config['stop_minutes'],disabled=bool(existing))
                precaution_minutes = c.number_input('Arrêt préventif estimé (min)',min_value=1,max_value=1440,value=config['precaution_minutes'],disabled=bool(existing))
            submit = st.form_submit_button('Simuler et ingérer les mesures',type='primary')
        if submit:
            payload = dict(machine_id=machine,scenario=scenario,count=count,interval_minutes=interval,seed=seed,
                           policy_mode=mode,config={**config,'target_temperature':target,'baseline_sigma':sigma,'alpha':alpha,
                               'limit_sigma':limit_sigma,'warmup':warmup,'consecutive':consecutive,
                               'temperature_limit':temperature_limit,'stop_minutes':stop_minutes,'precaution_minutes':precaution_minutes})
            result = api('POST','/telemetry/simulate',json=payload)
            flash(f"{result['created']} mesures stockées, {len(result['alerts'])} alerte(s). Aucun planning appliqué automatiquement.")
            st.rerun()
    with tabs[1]:
        if any(is_wokwi(r) for r in readings) and st.toggle('Afficher uniquement les mesures Wokwi', key='sensor-wokwi'):
            readings = [r for r in readings if is_wokwi(r)]
        if not readings:
            empty_state('Aucune mesure pour cette machine.','Générez une séquence ou importez des observations horodatées.')
        else:
            with panel():
                st.subheader('Température et détection EWMA')
                figure = go.Figure()
                for source,color in [('SIMULATED',COLORS['blue']),('IMPORTED',COLORS['green'])]:
                    rows = [r for r in readings if r['source']==source]
                    if not rows:
                        continue
                    title = 'Simulées' if source=='SIMULATED' else 'Importées'
                    times = [r['timestamp'] for r in rows]
                    figure.add_trace(go.Scatter(x=times,y=[r['temperature_c'] for r in rows],name=f'{title} · température',mode='lines+markers',line_color=color))
                    figure.add_trace(go.Scatter(x=times,y=[r['analysis']['ewma'] for r in rows],name=f'{title} · EWMA',line=dict(color=COLORS['orange'],width=2)))
                    for name,bound in [('Limite haute','upper'),('Limite basse','lower')]:
                        figure.add_trace(go.Scatter(x=times,y=[r['analysis'][bound] for r in rows],name=f'{title} · {name}',line=dict(color=COLORS['muted'],dash='dot',width=1)))
                figure.update_yaxes(title='Température (°C)')
                st.plotly_chart(style_figure(figure,350),width='stretch',key='sensor-ewma')
                st.caption('EWMAₜ = λ × mesureₜ + (1 − λ) × EWMAₜ₋₁. Une alerte statistique signale une dérive, pas une panne certaine.')
            st.caption('Les champs vides indiquent une mesure non fournie ; ils ne représentent ni zéro ni un arrêt.')
            st.dataframe(pd.DataFrame([{'Horodatage':r['timestamp'],'Source':r['source'],'Minute simulée':r['time'],
                'Température (°C)':r['temperature_c'], 'Accélération X (m/s²)':r.get('acceleration_x_m_s2'),
                'Accélération Y (m/s²)':r.get('acceleration_y_m_s2'), 'Accélération Z (m/s²)':r.get('acceleration_z_m_s2'),
                'Vibration (mm/s)':r.get('vibration_mm_s'),'Courant (A)':r.get('current_a'),
                'Cycle moyen (s)':r.get('cycle_time_s'),'Pièces terminées':r.get('produced_quantity'),
                'En marche':r['running'],'EWMA':r['analysis']['ewma'],'Phase de chauffe':r['analysis']['warmup']} for r in reversed(readings)]),width='stretch',hide_index=True)
    with tabs[2]:
        if not alerts:
            empty_state('Aucune alerte de mesure.','Une séquence normale ne doit pas produire artificiellement une anomalie.')
        for alert in alerts:
            with panel():
                st.subheader(alert['description'])
                alert_policy(alert,'sensor-'+alert['id'])
                with st.expander('Preuve et paramètres de détection'):
                    st.json(alert.get('evidence',{}))
    with tabs[3],panel():
        st.subheader('Importer des mesures horodatées')
        st.caption('Import manuel uniquement, sans connexion matérielle. Fournissez un objet JSON avec readings, config et policy_mode ; la source doit être IMPORTED.')
        upload = st.file_uploader('Mesures JSON · 500 observations maximum',type=['json'],key='sensor-json')
        if st.button('Valider et ingérer le fichier',disabled=upload is None):
            try:
                if upload.size>2_000_000:
                    raise ValueError('Fichier limité à 2 Mo.')
                payload = json.loads(upload.getvalue())
                if not isinstance(payload,dict) or not isinstance(payload.get('readings'),list) or not payload['readings']:
                    raise ValueError('Objet attendu avec une liste readings non vide.')
                if any(not isinstance(r,dict) or r.get('source')!='IMPORTED' for r in payload['readings']):
                    raise ValueError('Un import manuel doit déclarer source=IMPORTED pour chaque mesure.')
            except (ValueError,TypeError) as error:
                st.error(str(error))
            else:
                result = api('POST','/telemetry/ingest',json=payload)
                flash(f"{result['created']} mesures importées ; {result['duplicates']} doublons déjà connus ignorés.")
                st.rerun()
