"""Pipeline reel de simulation, ingestion, stockage, detection et politique d'evenement."""
import json
from html import escape
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from dashboard.components.client import api
from dashboard.components.design import page_header,panel,empty_state,flash,COLORS,MACHINE_COLORS,workflow_next,workflow_switch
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
SOURCE_LINES = {'SIMULATED':'dash', 'IMPORTED':'dot', 'WOKWI':'solid', 'GENERATOR':'dashdot'}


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
    samples = {m['id']:latest.get(m['id'], {}) for m in twin['machines']}
    states = {m:{True:'Marche',False:'Arrêt',None:'—'}[r.get('running')] for m,r in samples.items()}
    st.subheader('Dernière mesure Wokwi par machine')
    _comparison(samples, states)
    for m, sample in samples.items():
        if sample:
            limit = limits.get(m)
            threshold = f' · seuil {limit:g} °C' if limit is not None else ''
            st.caption(f"{m} · {_local_time(sample)} · {sample['source']}{threshold}")


METRICS = {
    'Température': ('temperature_c', '°C', TEMP_LIMIT, None),
    'Vibration': ('vibration_mm_s', 'mm/s', VIBRATION_LIMIT, None),
    'Accélération dynamique': ('accel_amplitude', 'm/s²', ACCELERATION_LIMIT, None),
    'Courant électrique': ('current_a', 'A', CURRENT_HIGH, CURRENT_LOW),
    'Temps de cycle': ('cycle_time_s', 's', None, None),
    'Production': ('pieces_per_min', 'pièces/min', None, PRODUCTION_LOW),
}


def _plot_metric(rows, machine_ids):
    metric = st.selectbox('Indicateur', list(METRICS), key='sensor-metric')
    field, unit, high, low = METRICS[metric]
    ewma_key = {'current_a':'current_high', 'pieces_per_min':'production_low',
                'accel_amplitude':'accel_amplitude'}.get(field)
    figure = go.Figure()
    for index, machine in enumerate(machine_ids):
        color = MACHINE_COLORS[index % len(MACHINE_COLORS)]
        for source, dash in SOURCE_LINES.items():
            series = [r for r in reversed(rows) if r['machine_id']==machine and r['source']==source]
            values = [r.get(field) for r in series]
            if not any(v is not None for v in values):
                continue
            markers, averages = [], []
            for row, value in zip(series, values):
                above = high is not None and value is not None and (
                    value >= high if field == 'temperature_c' else value > high)
                below = low is not None and row.get('running') and value is not None and value < low
                markers.append(COLORS['red'] if above or below else color)
                analysis = row.get('analysis') or {}
                averages.append(analysis.get('ewma') if field=='temperature_c'
                                else (analysis.get('metric_ewma') or {}).get(ewma_key))
            times = [_observed_at(r).astimezone().replace(tzinfo=None) for r in series]
            name = f'{machine} · {source}'
            figure.add_trace(go.Scatter(x=times, y=values, name=name, mode='lines+markers',
                line=dict(color=color, dash=dash), marker=dict(color=markers, size=6)))
            if any(v is not None for v in averages):
                figure.add_trace(go.Scatter(x=times, y=averages, name=name+' · moyenne pondérée', mode='lines',
                    line=dict(color=color, width=1, dash='dot'), visible='legendonly'))
    if not figure.data:
        st.info('Aucune valeur pour cet indicateur. Changez d’indicateur ou de filtre.')
        return
    for limit in (high, low):
        if limit is not None:
            figure.add_hline(y=limit, line_dash='dash', line_color=COLORS['red'],
                             annotation_text=f'Seuil {limit:g} {unit}', annotation_position='top left')
    figure.update_yaxes(title=f'{metric} ({unit})')
    st.plotly_chart(style_figure(figure, 380), width='stretch', key='sensor-'+field)
    if any(t.visible == 'legendonly' for t in figure.data):
        st.caption('Cliquez sur une moyenne pondérée dans la légende pour afficher sa moyenne mobile pondérée.')


def _snapshot() -> tuple[dict, dict]:
    return api('GET', '/telemetry/status'), api('GET', '/health/mqtt')


def _comparison(samples, states):
    """Display one column per press, without mixing sources or imputing counts."""
    metrics = [
        ('Température · °C','temperature_c',2), ('Vibration · mm/s','vibration_mm_s',2),
        ('Courant · A','current_a',2), ('Cycle · s','cycle_time_s',2),
        ('Cadence · p/min','pieces_per_min',2), ('Pièces finies','produced_quantity',0),
        ('Accél. X · m/s²','acceleration_x_m_s2',3), ('Accél. Y · m/s²','acceleration_y_m_s2',3),
        ('Accél. Z · m/s²','acceleration_z_m_s2',3), ('Accél. dyn. · m/s²','accel_amplitude',3)]
    ids = list(samples)
    def row(title, values):
        return ('<tr><th scope="row">'+escape(title)+'</th>' +
                ''.join('<td>'+escape(v)+'</td>' for v in values)+'</tr>')
    body = row('État', [states[m] for m in ids])
    for title, key, digits in metrics:
        values = [samples[m].get(key) for m in ids]
        body += row(title, ['—' if v is None else f'{v:.{digits}f}'.replace('.', ',') for v in values])
    heading = ''.join(f'<th scope="col">{escape(m)}</th>' for m in ids)
    st.html("""<style>
    .press-readings {overflow-x:auto;border:1px solid #dce2ec;border-radius:12px;background:white}
    .press-readings table {width:100%;border-collapse:collapse;font:14px "Segoe UI",sans-serif;
        font-variant-numeric:tabular-nums;color:#18233c;white-space:nowrap}
    .press-readings :is(td,th) {padding:6px clamp(4px,1vw,16px);border:0;text-align:right}
    .press-readings th:first-child {text-align:left}
    .press-readings thead {background:#272043;color:white}
    .press-readings tbody tr:nth-child(even) {background:#f5f6fc}
    .press-readings tbody tr:hover {background:#ede9fe}
    .press-readings tbody tr:first-child {font-weight:600;color:#514090}
    @media(max-width:900px){.press-readings table{font-size:12px}.press-readings :is(td,th){padding:6px 4px}}
    </style><div class="press-readings"><table><thead><tr><th>Indicateur</th>""" +
        heading + '</tr></thead><tbody>' + body + '</tbody></table></div>')


def _machine_panel(status, mqtt, *, simple=False):
    machines = status.get('wokwi_machines', [])
    fallback = mqtt.get('fallback_active', False)
    source = 'Générateur local' if fallback else 'Wokwi direct'
    samples, states = {}, {}
    recent = {}
    if fallback:
        for record in api('GET','/telemetry/readings',params={'limit':32}):
            if record['source'] == 'GENERATOR':
                recent[record['machine_id']] = record
    for item in machines:
        machine = item['alias']
        if fallback:
            sample = recent.get(item.get('machine_id', machine), {})
            stamp = sample.get('recorded_at')
            if not stamp or (datetime.now(timezone.utc)-datetime.fromisoformat(stamp.replace('Z','+00:00'))).total_seconds() > WOKWI_CONFIG['stream']['stale_after_seconds']:
                sample = {}
        else:
            sample = (item.get('latest') or {}) if item['status'] != 'NO_DATA' else {}
        samples[machine] = sample
        state = {True:'Marche', False:'Arrêt', None:'—'}[sample.get('running')]
        if not fallback and item['status'] in ('ATTENTION','DOWN'):
            state = 'Alerte' if item['status']=='ATTENTION' else 'Panne'
        states[machine] = state
    connection = 'connecté' if mqtt.get('connected') else 'déconnecté'
    if not simple:
        st.markdown(f"**{source}** · MQTT {connection} · relevé à {datetime.now():%H:%M:%S}")
    if fallback:
        st.caption('Wokwi en attente. Les valeurs ci-dessous sont simulées localement.')
    if any(samples.values()):
        _comparison(samples, states)
        st.caption('— Donnée non fournie ou signal périmé. La cadence est distincte du nombre de pièces finies.')
    else:
        st.info('Aucun signal récent. Vérifiez la connexion dans Paramètres.')
    error = mqtt.get('last_ignored_reason') or mqtt.get('last_rejection_reason') or mqtt.get('last_error')
    if error and not simple:
        st.caption(f'Dernier diagnostic MQTT · {error}')


@st.fragment(run_every=UI_REFRESH_SECONDS)
def _live_machines(simple=False):
    _machine_panel(*_snapshot(), simple=simple)


def _filter_readings(rows, source, machine, minutes):
    filtered = [row for row in rows if (machine == 'Toutes' or row['machine_id'] == machine)
                and (source == 'Toutes' or row['source'] == source or (source == 'WOKWI' and is_wokwi(row)))]
    filtered.sort(key=_observed_at, reverse=True)
    if filtered and minutes is not None:
        cutoff = _observed_at(filtered[0]) - timedelta(minutes=minutes)
        filtered = [row for row in filtered if _observed_at(row) >= cutoff]
    return filtered


def sensors() -> None:
    page_header('Sources et capteurs', 'Surveillez les presses et examinez les mesures enregistrées.',
                action_label='Actualiser', action_key='refresh-sensors')
    twin = api('GET','/twin')
    status, mqtt = _snapshot()
    live = st.toggle('Suivi en direct des machines', value=False, key='sensor-live',
                     help=f'Actualise uniquement la comparaison des machines toutes les {UI_REFRESH_SECONDS:g} s.')
    if live:
        _live_machines()
    else:
        _machine_panel(status, mqtt)
    windows = {"3 minutes": 3, "1 minute": 1, "10 minutes": 10, "1 heure": 60, "Tout": None}
    minutes = windows[st.session_state.get("telemetry-window-filter", "3 minutes")]
    params = {"limit": 1000 if minutes is None else min(10000, 4 * (minutes * 60 + 1))}
    if minutes:
        params["minutes"] = minutes
    else:
        chunk = st.number_input("Lot de 1 000 mesures", min_value=1, value=1, key="history-lot")
        params["offset"] = (chunk-1)*1000
    for option, field in (("telemetry-source-filter", "source"), ("telemetry-machine-filter", "machine_id")):
        selected = st.session_state.get(option, "Toutes")
        if selected != "Toutes":
            params[field] = selected
    readings = api("GET", "/telemetry/readings", params=params)
    for sample in readings:
        # Older captures predate the amplitude field. Derive it from all three axes for display.
        axes = [sample.get(f'acceleration_{axis}_m_s2') for axis in 'xyz']
        if sample.get('accel_amplitude') is None and None not in axes:
            x,y,z = axes
            sample['accel_amplitude'] = (x*x + y*y + (z-9.81)**2)**.5
    alerts = api('GET','/telemetry/alerts')
    linked = sum(bool(a.get('event_id')) for a in alerts)
    st.caption(f"Fenêtre chargée à {datetime.now():%H:%M:%S} · {len(readings)} mesures · "
               f"{len(alerts)} alertes · {linked} événements liés. Cliquez sur Actualiser pour le mettre à jour.")
    with st.expander('Détail des sources et dernières mesures Wokwi enregistrées'):
        st.write(source_summary(status))
        st.caption('Accélération dynamique calculée à partir des trois axes. Une cadence absente reste vide.')
        st.caption('WOKWI désigne le flux direct. Les captures Wokwi du connecteur sont stockées sous IMPORTED.')
        if any(map(is_wokwi, readings)):
            wokwi_overview(twin, status, readings)
        else:
            st.caption('Aucune mesure Wokwi dans cet historique.')
    measures, acquisition, review, upload_tab = st.tabs(
        ['Mesures et tendances', 'Acquisition et simulation', 'Alertes et politique', 'Import JSON'])
    with acquisition,panel():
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
                help='La validation des plannings dépend du mode configuré sur le serveur.')
            with st.expander('Seuils de détection et durées estimées'):
                st.caption('La moyenne mobile pondérée (EWMA) donne plus de poids aux mesures récentes.')
                st.caption('Référence fictive, non calibrée sur une usine. Les paramètres sont conservés par machine/source pour ne pas réinitialiser l’historique silencieusement.')
                if existing:
                    st.caption('Flux existant : paramètres verrouillés pour préserver la continuité de détection.')
                a,b,c = st.columns(3)
                target = a.number_input('Cible température (°C)',min_value=-50.,max_value=400.,value=float(config['target_temperature']),disabled=bool(existing))
                sigma = b.number_input('Écart-type de référence',min_value=.01,max_value=100.,value=float(config['baseline_sigma']),disabled=bool(existing))
                alpha = c.number_input('Coefficient EWMA λ',help='Poids des dernières mesures dans la moyenne mobile.',min_value=.01,max_value=1.,value=float(config['alpha']),disabled=bool(existing))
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
            decision = ("Planning appliqué automatiquement." if result.get("applied_plan_changed")
                        else "Planning appliqué inchangé.")
            flash(f"{result['created']} mesures stockées, {len(result['alerts'])} alerte(s). {decision}")
            st.rerun()
    with measures:
        if not readings:
            empty_state('Aucune mesure enregistrée.','Wokwi, les séquences simulées et les imports apparaîtront ici pour les quatre machines.')
        if readings or 'telemetry-source-filter' in st.session_state:
            st.subheader('Filtres des mesures et graphiques')
            f_source, f_machine, f_window = st.columns([1, 1, 1.2])
            source_options = ['WOKWI', 'GENERATOR', 'IMPORTED', 'SIMULATED', 'Toutes']
            if 'telemetry-source-filter' not in st.session_state:
                available = {r['source'] for r in readings}
                if mqtt.get('fallback_active') and 'GENERATOR' in available:
                    default = 'GENERATOR'
                elif any(map(is_wokwi, readings)):
                    default = 'WOKWI'
                else:
                    default = next((key for key in source_options if key in available), 'Toutes')
                st.session_state['telemetry-source-filter'] = default
            selected_source = f_source.selectbox('Source', source_options, key='telemetry-source-filter',
                help='WOKWI inclut le direct et les captures du connecteur identifiées par wokwi-.')
            machine_options = ['Toutes'] + [m['id'] for m in twin['machines']]
            selected_machine = f_machine.selectbox('Machine', machine_options, index=0, key='telemetry-machine-filter')
            window_options = windows
            selected_window = f_window.selectbox('Fenêtre de temps', list(window_options), index=0,
                                                 key='telemetry-window-filter')
            filtered = _filter_readings(readings, selected_source, selected_machine, window_options[selected_window])
            if filtered:
                st.caption(f"{len(filtered)} mesures · fenêtre terminée à la dernière mesure du filtre "
                           f"({_local_time(filtered[0])}). Les données historiques suivent l’horloge de simulation.")
            if selected_source == 'WOKWI':
                st.caption('Les lignes IMPORTED de cette sélection proviennent du connecteur Wokwi.')
            if filtered:
                with panel():
                    _plot_metric(filtered, machine_options[1:])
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
                    'Température (°C)': value_or_na('temperature_c'),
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
                if not st.toggle('Afficher toutes les colonnes', key='sensor-details'):
                    frame = frame[['Heure','Machine','Source','Température (°C)','Vibration (mm/s)','Courant (A)','Statut']]
                styler = frame.style.apply(lambda row: [f'background-color: {page_colors[row.name]}; color: #1F2937'] * len(row), axis=1)
                st.dataframe(styler, width='stretch', hide_index=True, height=460)
            else:
                empty_state('Aucune mesure pour ces filtres.', 'Essayez une fenêtre plus large ou une autre source.')
            shown = min(page_size, max(0, len(filtered) - start))
            controls_right.markdown(f'**{shown} mesures affichées sur {len(filtered)}**')
            csv_data = export_frame.to_csv(index=False).encode('utf-8-sig')
            st.download_button('Exporter en CSV', data=csv_data, file_name='mesures_capteurs.csv',
                               mime='text/csv', key='telemetry-export-csv', disabled=export_frame.empty)
    with review:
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
    with upload_tab,panel():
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
