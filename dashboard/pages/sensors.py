"""Pipeline reel de simulation, ingestion, stockage, detection et politique d'evenement."""
import json
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from dashboard.components.client import api
from dashboard.components.design import page_header,panel,empty_state,flash,COLORS,workflow_next,metric_card,workflow_switch
from dashboard.components.charts import style_figure
from dashboard.components.telemetry import alert_policy,source_summary


CONFIG_PATH = Path(__file__).resolve().parents[2] / 'config' / 'wokwi.toml'
with CONFIG_PATH.open('rb') as stream:
    WOKWI_CONFIG = tomllib.load(stream)
UI_REFRESH_SECONDS = WOKWI_CONFIG['stream']['ui_refresh_seconds']
TEMP_LIMIT = WOKWI_CONFIG['thresholds']['temperature_high_c']
VIBRATION_LIMIT = WOKWI_CONFIG['thresholds']['vibration_high_mm_s']
CURRENT_HIGH = WOKWI_CONFIG['thresholds']['current_high_a']
CURRENT_LOW = WOKWI_CONFIG['thresholds']['current_low_a']
ACCELERATION_LIMIT = WOKWI_CONFIG['thresholds']['accel_amplitude_high_m_s2']
PRODUCTION_LOW = WOKWI_CONFIG['thresholds']['production_low_pieces_per_min']
SOURCE_COLORS = {'SIMULATED':COLORS['blue'],'IMPORTED':COLORS['green'],
                 'WOKWI':COLORS['teal'],'GENERATOR':COLORS['purple']}


def _observed_at(reading: dict) -> datetime:
    value = reading.get('timestamp') or reading.get('observed_at')
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00')) if isinstance(value, str) else value
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp


def _reading_status(reading: dict) -> tuple[str, str]:
    reasons = []
    temp = reading.get('temperature_c')
    vibration = reading.get('vibration_mm_s')
    if temp is not None and temp >= TEMP_LIMIT:
        reasons.append(f"température {temp:.1f}".replace('.', ',') + f" > seuil {TEMP_LIMIT:g}")
    if vibration is not None and vibration > VIBRATION_LIMIT:
        reasons.append(f"vibration {vibration:.1f}".replace('.', ',') + f" > seuil {VIBRATION_LIMIT:g}")
    current = reading.get('current_a')
    if current is not None and current > CURRENT_HIGH:
        reasons.append(f"courant {current:.1f}".replace('.', ',') + f" > seuil {CURRENT_HIGH:g} A")
    if current is not None and reading.get('running') is True and current < CURRENT_LOW:
        reasons.append(f"courant {current:.2f}".replace('.', ',') + f" < seuil {CURRENT_LOW:g} A")
    acceleration = reading.get('accel_amplitude')
    if acceleration is not None and acceleration > ACCELERATION_LIMIT:
        reasons.append(f"accélération {acceleration:.2f}".replace('.', ',') +
                       f" > seuil {ACCELERATION_LIMIT:g} m/s²")
    production = reading.get('pieces_per_min')
    if production is not None and reading.get('running') is True and production < PRODUCTION_LOW:
        reasons.append(f"production {production:.2f}".replace('.', ',') +
                       f" < seuil {PRODUCTION_LOW:g} pièce/min")
    if reading.get('running') is False:
        reasons.append('machine à l’arrêt')
    if reasons:
        return '🔴 Anomalie', ' · '.join(reasons)
    ewma = (reading.get('analysis') or {}).get('ewma')
    if (temp is not None and temp >= TEMP_LIMIT - 5) or (ewma is not None and ewma >= TEMP_LIMIT - 5):
        return '🟠 Attention', 'température proche du seuil'
    return '🟢 Normal', 'aucune anomalie détectée'


def _local_time(reading: dict) -> str:
    return _observed_at(reading).astimezone().strftime('%d/%m/%Y %H:%M:%S')


def is_wokwi(reading: dict) -> bool:
    source, reading_id = reading.get('source'), str(reading.get('id', ''))
    return source == 'WOKWI' or (source == 'IMPORTED' and reading_id.startswith('wokwi-'))


def wokwi_overview(twin: dict, status: dict, readings: list[dict]) -> None:
    """Show one latest Wokwi observation per press, including direct MQTT and bridge data."""
    limits = {stream['machine_id']: stream.get('config', {}).get('temperature_limit')
              for stream in status.get('streams', []) if stream.get('source') in {'WOKWI', 'IMPORTED'}}
    latest = {}
    for reading in readings:
        if not is_wokwi(reading):
            continue
        machine = reading.get('machine_id')
        if machine and (machine not in latest or _observed_at(reading) > _observed_at(latest[machine])):
            latest[machine] = reading
    if not latest:
        return
    rows = []
    for machine in twin.get('machines', []):
        machine_id = machine['id']
        reading = latest.get(machine_id)
        if reading is None:
            rows.append({'Machine': machine_id, 'État': 'Sans mesure Wokwi'})
            continue
        limit = limits.get(machine_id)
        temperature = reading.get('temperature_c')
        rows.append({
            'Machine': machine_id,
            'Heure': _local_time(reading),
            'État': {True: 'En marche', False: 'Arrêt signalé', None: 'Indéterminé'}[reading.get('running')],
            'Température (°C)': temperature,
            'Seuil (°C)': limit,
            'Seuil atteint': '—' if limit is None or temperature is None else 'Oui' if temperature >= limit else 'Non',
            'Accélération X (m/s²)': reading.get('acceleration_x_m_s2'),
            'Vibration (mm/s)': reading.get('vibration_mm_s'),
            'Courant (A)': reading.get('current_a'),
            'Cycle (s)': reading.get('cycle_time_s'),
            'Pièces terminées': reading.get('produced_quantity'),
            'Pièces/min': reading.get('pieces_per_min'),
        })
    with panel():
        st.subheader('Dernière mesure Wokwi par machine')
        st.dataframe(pd.DataFrame(rows), width='stretch', hide_index=True)


def _plot_metric(title: str, field: str, unit: str, rows: list[dict], machine_ids: list[str],
                 thresholds: list[tuple[float, str, str, object]] | tuple = (), *, key: str,
                 ewma_key: str | None = None) -> None:
    st.subheader(title)
    figure = go.Figure()
    for machine_id in machine_ids:
        for source, color in SOURCE_COLORS.items():
            series = sorted((r for r in rows if r.get('machine_id') == machine_id and r.get('source') == source),
                            key=_observed_at)
            if not series:
                continue
            values = [item.get(field) for item in series]
            marker_colors = []
            for item, value in zip(series, values):
                abnormal = False
                if value is not None:
                    for threshold, _label, operator, condition in thresholds:
                        if condition(item, value, threshold):
                            abnormal = True
                marker_colors.append(COLORS['red'] if abnormal else color)
            figure.add_trace(go.Scatter(x=[item['timestamp'] for item in series], y=values,
                name=f"{machine_id} · {source}", mode='lines+markers', connectgaps=False,
                line_color=color, marker=dict(color=marker_colors, size=7)))
            if ewma_key:
                ewma_values=[(item.get('analysis') or {}).get('metric_ewma',{}).get(ewma_key) for item in series]
                if any(value is not None for value in ewma_values):
                    figure.add_trace(go.Scatter(x=[item['timestamp'] for item in series], y=ewma_values,
                        name=f"{machine_id} · {source} EWMA", mode='lines', connectgaps=False,
                        line=dict(color=COLORS['orange'], width=2, dash='dot')))
    for threshold, label, _operator, _condition in thresholds:
        figure.add_hline(y=threshold, line_dash='dash', line_color=COLORS['red'],
                         annotation_text=label, annotation_position='top left')
    figure.update_yaxes(title=unit)
    figure.update_xaxes(title='Heure')
    st.plotly_chart(style_figure(figure, 270), width='stretch', key=key)


@st.fragment(run_every=f'{UI_REFRESH_SECONDS:g}s')
def sensors() -> None:
    refresh = page_header('Sources et capteurs simul\u00e9s', 'Mesures, d\u00e9tection et revue des alertes.',
                          action_label='Actualiser', action_icon=':material/refresh:', action_key='refresh-sensors')
    if refresh:
        st.rerun()
    twin = api('GET','/twin')
    status = api('GET','/telemetry/status')
    mqtt = api('GET','/health/mqtt')
    fallback_active = bool(mqtt.get('fallback_active'))
    previous_fallback = bool(st.session_state.get('_sensor_fallback_was_active', False))
    if fallback_active and not previous_fallback:
        if st.session_state.get('telemetry-source-filter', 'WOKWI') == 'WOKWI':
            st.session_state['telemetry-source-filter'] = 'GENERATOR'
            st.session_state['_sensor_source_auto_switched'] = True
    elif not fallback_active and previous_fallback:
        if (st.session_state.get('_sensor_source_auto_switched') and
                st.session_state.get('telemetry-source-filter') == 'GENERATOR'):
            st.session_state['telemetry-source-filter'] = 'WOKWI'
            st.session_state['_sensor_source_auto_switched'] = False
    st.session_state['_sensor_fallback_was_active'] = fallback_active
    last_message = mqtt.get('last_message_at')
    reference = last_message or mqtt.get('started_at')
    age_seconds = None
    if reference:
        try:
            age_seconds = max(0, (datetime.now(timezone.utc) -
                                  datetime.fromisoformat(reference.replace('Z', '+00:00'))).total_seconds())
        except (TypeError, ValueError):
            age_seconds = None
    live = bool(mqtt.get('connected') and age_seconds is not None and age_seconds <= 30)
    if live:
        age_label = f"il y a {int(age_seconds)} s" if last_message else "en attente du premier message"
        st.success(f"Wokwi connecté · dernier message {age_label}", icon=':material/cloud_done:')
    else:
        duration = f"{age_seconds / 60:.1f} min" if age_seconds is not None else "depuis le démarrage"
        causes = mqtt.get('last_error') or status.get('wokwi_error') or (
            "causes possibles : simulateur Wokwi arrêté, topic incorrect, broker inaccessible ou réseau interrompu")
        st.error(f"Wokwi déconnecté depuis {duration} : aucune nouvelle mesure. {causes}",
                 icon=':material/cloud_off:')
    if fallback_active:
        st.warning('Générateur de secours actif : les mesures locales sont enregistrées sous la source GENERATOR.',
                   icon=':material/settings_backup_restore:')
    today_counts = status.get('source_counts_today', {})
    st.caption('Mesures enregistrées aujourd’hui · ' + ' · '.join(
        f"{source} : {today_counts.get(source, 0)}" for source in ('WOKWI','GENERATOR','IMPORTED','SIMULATED')))
    st.info(source_summary(status),icon=':material/info:')
    st.caption(f"Données simulées via Wokwi · mesures toutes les {WOKWI_CONFIG['mqtt']['message_interval_seconds']:g} s · "
               f"actualisation automatique toutes les {UI_REFRESH_SECONDS:g} s · "
               f"confirmation sur {WOKWI_CONFIG['thresholds']['confirm_samples']} mesures · "
               f"« Pas de données » après {WOKWI_CONFIG['stream']['stale_after_seconds']} s.")
    st.subheader('État des machines Wokwi')
    cards = st.columns(4)
    states = {'NORMAL':('Normal',COLORS['green']),'ATTENTION':('Attention',COLORS['orange']),
              'DOWN':('En panne',COLORS['red']),'NO_DATA':('Pas de données',COLORS['muted'])}
    for col, item in zip(cards, status.get('wokwi_machines', [])):
        label, color = states[item['status']]
        latest = item.get('latest') or {}
        seen = f"Dernier message : {int(item['age_seconds'])} s" if item.get('age_seconds') is not None else 'Aucun message reçu'
        with col, st.container(border=True):
            st.markdown(f"**{item['alias']}** · <span style='color:{color};font-weight:700'>{label}</span>",unsafe_allow_html=True)
            st.caption(seen)
            if latest:
                current = latest.get('current_a')
                production = latest.get('pieces_per_min')
                current_text = f"{current:.1f} A" if current is not None else 'Courant : N/A'
                production_text = f"{production:.2f} pièce/min" if production is not None else 'Production : N/A'
                st.caption(f"{latest.get('temperature_c', '—')} °C · {latest.get('vibration_mm_s', '—')} mm/s · cycle {latest.get('cycle_time_s', '—')} s")
                st.caption(f"{current_text} · {production_text}")
    if not status.get('wokwi_connected'):
        st.warning('Le consommateur MQTT est déconnecté. Il réessaiera automatiquement.' +
                   (f" Détail : {status['wokwi_error']}" if status.get('wokwi_error') else ''))
    received_at = mqtt.get('last_message_at') or 'Aucun message reçu'
    st.caption(f"MQTT · {'Connecté' if mqtt.get('connected') else 'Déconnecté'} · dernier message : {received_at} · "
               f"reçus : {mqtt.get('messages_received', 0)} · enregistrés : {mqtt.get('messages_recorded', 0)} · "
               f"ignorés : {mqtt.get('messages_ignored', mqtt.get('messages_rejected', 0))}")
    if mqtt.get('last_ignored_reason') or mqtt.get('last_rejection_reason'):
        st.warning(f"Dernier message Wokwi ignoré : {mqtt.get('last_ignored_reason') or mqtt.get('last_rejection_reason')}")
    all_readings = api('GET','/telemetry/readings',params={'limit':10000})
    readings = all_readings
    alerts = api('GET','/telemetry/alerts')
    linked_events = sum(bool(alert.get('event_id')) for alert in alerts)
    summary = [('Mesures', len(readings), '\u25c9', 'Toutes machines et sources'),
               ('Alertes', len(alerts), '\u0021', 'Toutes machines'),
               ('\u00c9v\u00e9nements li\u00e9s', linked_events, '\u2197', 'Alertes confirm\u00e9es'),
               ('Flux actifs', len(status['streams']), '\u2301', 'Toutes machines et sources')]
    columns = st.columns(4)
    for col, args in zip(columns, summary):
        with col:
            metric_card(*args)
    wokwi_overview(twin, status, all_readings)
    tabs = st.tabs(['Acquisition et simulation','Mesures et EWMA','Alertes et politique','Import JSON'])
    with tabs[0],panel():
        machine = st.selectbox('Machine à simuler',[m['id'] for m in twin['machines']],key='sensor-machine')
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
        if not readings:
            empty_state('Aucune mesure enregistrée.','Wokwi, les séquences simulées et les imports apparaîtront ici pour les quatre machines.')
        else:
            st.subheader('Filtres des mesures et graphiques')
            f_source, f_machine, f_window = st.columns([1, 1, 1.2])
            source_options = ['WOKWI', 'GENERATOR', 'IMPORTED', 'SIMULATED', 'Toutes']
            selected_source = f_source.selectbox('Source', source_options, index=0, key='telemetry-source-filter')
            machine_options = ['Toutes'] + [m['id'] for m in twin['machines']]
            selected_machine = f_machine.selectbox('Machine', machine_options, index=0, key='telemetry-machine-filter')
            window_options = {'3 minutes': 3, '1 minute': 1, '10 minutes': 10, '1 heure': 60, 'Tout': None}
            selected_window = f_window.selectbox('Fenêtre de temps', list(window_options), index=0,
                                                 key='telemetry-window-filter')
            filtered = list(readings)
            if selected_source != 'Toutes':
                filtered = [r for r in filtered if r.get('source') == selected_source]
            if selected_machine != 'Toutes':
                filtered = [r for r in filtered if r.get('machine_id') == selected_machine]
            minutes = window_options[selected_window]
            if minutes is not None:
                cutoff = datetime.now().astimezone() - timedelta(minutes=minutes)
                filtered = [r for r in filtered if _observed_at(r).astimezone() >= cutoff]
            filtered.sort(key=_observed_at, reverse=True)
            st.caption(f"{len(filtered)} mesure(s) correspondent aux filtres sélectionnés.")
            latest_columns = st.columns(4)
            for col, machine_id in zip(latest_columns, [m['id'] for m in twin['machines']]):
                machine_rows = [r for r in readings if r.get('machine_id') == machine_id
                                and (selected_source == 'Toutes' or r.get('source') == selected_source)]
                machine_rows.sort(key=_observed_at, reverse=True)
                with col, st.container(border=True):
                    st.markdown(f'**{machine_id}**')
                    if machine_rows:
                        last = machine_rows[0]
                        state, _ = _reading_status(last)
                        st.markdown(state)
                        st.caption(_local_time(last))
                    else:
                        st.markdown('⚪ Pas de mesure')
                        st.caption('Aucune mesure dans cette fenêtre')
            with panel():
                st.subheader('Température et détection EWMA')
                figure = go.Figure()
                source_colors=SOURCE_COLORS
                for machine_id in [m['id'] for m in twin['machines']]:
                    for source,color in source_colors.items():
                        rows = sorted((r for r in filtered if r['source']==source and r['machine_id']==machine_id),
                                      key=lambda r:r['timestamp'])
                        if not rows:
                            continue
                        title = {'SIMULATED':'Simulées','IMPORTED':'Importées','WOKWI':'Wokwi',
                                 'GENERATOR':'Générateur'}[source]
                        times = [r['timestamp'] for r in rows]
                        marker_colors=[COLORS['red'] if r['temperature_c'] >= TEMP_LIMIT else color for r in rows]
                        figure.add_trace(go.Scatter(x=times,y=[r['temperature_c'] for r in rows],name=f'{machine_id} · {title}',mode='lines+markers',line_color=color,marker=dict(color=marker_colors,size=7)))
                        figure.add_trace(go.Scatter(x=times,y=[(r.get('analysis') or {}).get('ewma') for r in rows],name=f'{machine_id} · {title} EWMA',line=dict(color=COLORS['orange'],width=2),showlegend=False,connectgaps=False))
                if filtered:
                    x=[r['timestamp'] for r in filtered]
                    figure.add_trace(go.Scatter(x=x,y=[TEMP_LIMIT]*len(x),name=f'Seuil thermique {TEMP_LIMIT:g} °C',line=dict(color=COLORS['red'],dash='dash',width=1)))
                figure.update_yaxes(title='Température (°C)')
                st.plotly_chart(style_figure(figure,350),width='stretch',key='sensor-ewma')
                st.caption('EWMAₜ = λ × mesureₜ + (1 − λ) × EWMAₜ₋₁. Une alerte statistique signale une dérive, pas une panne certaine.')
                machine_ids=[m['id'] for m in twin['machines']]
                high = lambda item, value, threshold: value > threshold
                low_running = lambda item, value, threshold: value < threshold and item.get('running') is True
                _plot_metric('Vibration', 'vibration_mm_s', 'Vibration (mm/s)', filtered, machine_ids,
                    [(VIBRATION_LIMIT, f'Seuil {VIBRATION_LIMIT:g} mm/s', '>', high)], key='wokwi-vibration')
                _plot_metric('Accélération dynamique', 'accel_amplitude', 'Accélération dynamique (m/s²)',
                    filtered, machine_ids,
                    [(ACCELERATION_LIMIT, f'Seuil {ACCELERATION_LIMIT:g} m/s²', '>', high)],
                    key='wokwi-acceleration', ewma_key='accel_amplitude')
                _plot_metric('Courant électrique', 'current_a', 'Courant (A)', filtered, machine_ids,
                    [(CURRENT_HIGH, f'Courant haut {CURRENT_HIGH:g} A', '>', high),
                     (CURRENT_LOW, f'Courant bas {CURRENT_LOW:g} A', '<', low_running)],
                    key='wokwi-current', ewma_key='current_high')
                _plot_metric('Temps de cycle', 'cycle_time_s', 'Cycle (s)', filtered, machine_ids,
                             key='wokwi-cycle')
                _plot_metric('Production', 'pieces_per_min', 'Production (pièces/min)', filtered, machine_ids,
                    [(PRODUCTION_LOW, f'Production basse {PRODUCTION_LOW:g} pièce/min', '<', low_running)],
                    key='wokwi-production', ewma_key='production_low')
            st.caption('Les champs vides indiquent une mesure non fournie ; ils ne représentent ni zéro ni un arrêt.')
            st.subheader('Mesures récentes')
            page_size = 50
            total_pages = max(1, (len(filtered) + page_size - 1) // page_size)
            if st.session_state.get('telemetry-page', 1) > total_pages:
                st.session_state['telemetry-page'] = total_pages
            controls_left, controls_right = st.columns([1, 4], vertical_alignment='center')
            page = controls_left.number_input('Page', min_value=1, max_value=total_pages, step=1,
                                               key='telemetry-page', help=f'{total_pages} page(s) de 50 mesures maximum')
            start = (int(page) - 1) * page_size
            table_rows = []
            row_colors = []
            for item in filtered:
                state, reason = _reading_status(item)
                def value_or_na(key, decimals=2):
                    value = item.get(key)
                    return f"{value:.{decimals}f}".replace('.', ',') if value is not None else 'N/A'
                table_rows.append({
                    'Heure': _local_time(item), 'Machine': item.get('machine_id', '—'),
                    'Source': item.get('source', '—'),
                    'Température (°C)': value_or_na('temperature_c', 1),
                    'Vibration (mm/s)': value_or_na('vibration_mm_s'), 'Cycle (s)': value_or_na('cycle_time_s', 1),
                    'Accélération X (m/s²)': value_or_na('acceleration_x_m_s2', 3),
                    'Accélération Y (m/s²)': value_or_na('acceleration_y_m_s2', 3),
                    'Accélération Z (m/s²)': value_or_na('acceleration_z_m_s2', 3),
                    'Accélération dynamique (m/s²)': value_or_na('accel_amplitude', 3),
                    'Courant (A)': value_or_na('current_a'),
                    'Pièces terminées': value_or_na('produced_quantity', 0),
                    'Pièces/min': value_or_na('pieces_per_min', 3),
                    'En marche': 'Oui' if item.get('running') is True else 'Non' if item.get('running') is False else '—',
                    'Statut': f'{state} · {reason}' if state != '🟢 Normal' else state,
                })
                row_colors.append('#FEE2E2' if state == '🔴 Anomalie' else '#FEF3C7' if state == '🟠 Attention' else '#FFFFFF')
            export_frame = pd.DataFrame(table_rows)
            frame = export_frame.iloc[start:start + page_size].reset_index(drop=True)
            page_colors = row_colors[start:start + page_size]
            if not frame.empty:
                styler = frame.style.apply(lambda row: [f'background-color: {page_colors[row.name]}; color: #1F2937'] * len(row), axis=1)
                st.dataframe(styler, width='stretch', hide_index=True, height=460)
            else:
                empty_state('Aucune mesure pour ces filtres.', 'Essayez une fenêtre plus large ou une autre source.')
            shown = min(page_size, max(0, len(filtered) - start))
            controls_right.markdown(f'**{shown} mesures affichées sur {len(filtered)}**')
            csv_data = export_frame.to_csv(index=False).encode('utf-8-sig')
            st.download_button('Exporter en CSV', data=csv_data, file_name='mesures_capteurs.csv',
                               mime='text/csv', key='telemetry-export-csv', disabled=export_frame.empty)
    with tabs[2]:
        if not alerts:
            empty_state('Aucune alerte de mesure.','Une séquence normale ne doit pas produire artificiellement une anomalie.')
        for alert in alerts:
            with panel():
                st.subheader(f"{alert['resource_id']} · {alert['description']}")
                if alert.get('source') in {'WOKWI','GENERATOR'} and alert.get('metric'):
                    st.caption(f"{alert.get('metric')} · valeur {alert.get('value')} · seuil {alert.get('threshold')} · {'Alerte active' if alert.get('active',True) else 'Alerte clôturée'}")
                alert_policy(alert,'sensor-'+alert['id'])
                if alert.get('source') in {'WOKWI','GENERATOR'} and alert.get('active',True) and alert.get('event_id'):
                    if st.button('Replanifier',key='wokwi-replan-'+alert['id'],icon=':material/autorenew:'):
                        st.session_state['event']=alert['event_id']
                        workflow_switch('reoptimization')
                with st.expander('Preuve et paramètres de détection'):
                    st.json(alert.get('evidence',{}))
    with tabs[3],panel():
        st.subheader('Importer des mesures horodatées')
        st.caption('Import manuel uniquement, sans connexion matérielle. Fournissez un objet JSON avec readings, config et policy_mode ; la source doit être IMPORTED.')
        upload = st.file_uploader('Mesures JSON · 500 observations maximum',type=['json'],key='sensor-json')
        confirmed = st.checkbox('Je confirme l’import des mesures de ce fichier',key='confirm-sensor-json',disabled=upload is None)
        if st.button('Confirmer et ingérer le fichier',type='primary',disabled=upload is None or not confirmed):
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
    workflow_next('Sources et capteurs')
