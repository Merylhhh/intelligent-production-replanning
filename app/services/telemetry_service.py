"""Ingestion atomique -> stockage -> detection -> politique -> Event Manager."""
from datetime import datetime,timedelta,timezone
from sqlalchemy import select,func
from sqlalchemy.orm import Session
from app.models.entities import EventRow,SensorReadingRow,DetectorStateRow,AlertRow
from app.schemas.domain import Plan
from app.schemas.telemetry import Reading,IngestRequest,SensorSimulation,MonitorConfig,with_acceleration_amplitude
from app.schemas.telemetry import StopConfirmation
from app.monitoring.ewma import evaluate
from app.monitoring.policy import assess,proposed_event
from app.services.sensor_simulation import generate_readings
from app.services.stop_review import StopWindow, review_policy, compare_impact
from app.services.workflow import Workflow,ConflictError


def alert_dict(row: AlertRow) -> dict:
    return {**row.payload,'id':row.id,'event_id':row.event_id,'reading_id':row.reading_id,
            'policy':row.policy or {}}


class TelemetryService:
    def __init__(self, session: Session):
        self.session = session
        self.flow = Workflow(session)

    def _policy(self, payload: dict, config: MonitorConfig, *, allow_sensor_stop_chain: bool = False) -> dict:
        factory,current = self.flow.repo.load(),self.flow.repo.current()
        stale=bool(current and current.basis_revision!=factory.revision)
        sensor_chain=payload['source'] in {'WOKWI','GENERATOR'}
        # Direct Wokwi readings are observational and remain ingestible while the
        # applied plan is stale. Confirmed sensor events still enter the workflow;
        # this flag only permits that event to be appended to a stale reference.
        sensor_stop_chain=allow_sensor_stop_chain and sensor_chain
        estimate = None
        if payload['type'] == 'SENSOR_STOP':
            start = payload['time']
            window = StopWindow(start, start, None, self._history(payload))
            estimate = window.resolve(config.stop_minutes, factory.horizon, None)
        policy=assess(payload,factory,Plan.model_validate(current.plan) if current else None,config,
                      reference_stale=stale and not sensor_chain,
                      stop_duration=estimate['duration_minutes'] if estimate else None)
        if estimate and estimate['basis'] == 'HISTORY':
            policy['assumption'] = f"Médiane supérieure de {estimate['history_count']} arrêts confirmés comparables."
            policy['recovery_estimate'] = estimate
        if sensor_stop_chain and sensor_chain and policy['status'] in {'READY','REVIEW_REQUIRED','NO_IMPACT'}:
            policy['sensor_stop_chain']=True
        return policy

    def ingest(self, request: IngestRequest) -> dict:
        self.flow.repo.lock()
        factory = self.flow.repo.load()
        readings = [with_acceleration_amplitude(reading) for reading in request.readings]
        if request.expected_revision is not None and factory.revision != request.expected_revision:
            raise ConflictError('Etat de production modifie : mesure du replay refusee')
        if request.expected_plan_id is not None:
            current = self.flow.repo.current()
            if not current or current.id != request.expected_plan_id or current.basis_revision != factory.revision:
                raise ConflictError('Planning applique modifie ou obsolete : mesure du replay refusee')
        origin = datetime.fromisoformat(factory.origin)
        ids = set()
        for reading in readings:
            if reading.id in ids:
                raise ValueError('Identifiant de mesure duplique dans le lot')
            ids.add(reading.id)
            if reading.machine_id not in {m.id for m in factory.machines}:
                raise ValueError('Mesure pour une machine inconnue')
            expected = origin+timedelta(minutes=reading.time)
            if reading.source in {'WOKWI','GENERATOR'}:
                if reading.time!=factory.now:
                    raise ValueError('Une mesure Wokwi doit référencer l’instant courant du planning')
            elif reading.time>factory.horizon or abs((reading.timestamp-expected).total_seconds())>.001:
                raise ValueError('Horodatage incoherent : timestamp doit correspondre a origine + time minutes')
        created,duplicates,alerts = 0,0,[]
        config = request.config.model_dump(mode='json')
        for reading in sorted(readings,key=lambda r:(r.timestamp,r.machine_id,r.source)):
            payload = reading.model_dump(mode='json')
            existing = self.session.get(SensorReadingRow,reading.id)
            if existing:
                # Compare parsed timestamps rather than timezone spelling in JSON.
                if (Reading.model_validate(existing.payload).model_dump(mode='json') != reading.model_dump(mode='json') or
                        existing.fault_label != reading.fault_label or existing.fault_id != reading.fault_id):
                    raise ConflictError('Identifiant de mesure deja utilise avec un contenu different')
                duplicates += 1
                continue
            state_id = reading.machine_id+':'+reading.source
            state = self.session.get(DetectorStateRow,state_id)
            if state and state.config!=config:
                raise ConflictError('Configuration du flux EWMA differente. Conserver les parametres du flux existant.')
            if state and reading.timestamp<=state.last_timestamp:
                raise ConflictError('Mesures hors ordre ou horodatage deja utilise ; ingestion chronologique requise par flux')
            previous_state = state.state if state else None
            result = evaluate(reading,request.config,previous_state)
            if reading.source in {'WOKWI', 'GENERATOR'}:
                result = self._evaluate_wokwi(reading, request.config, previous_state, result)
            row = SensorReadingRow(id=reading.id,machine_id=reading.machine_id,source=reading.source,
                observed_at=reading.timestamp,planning_time=reading.time,payload=payload,analysis=result.analysis,
                fault_label=reading.fault_label,fault_id=reading.fault_id)
            self.session.add(row)
            self.session.flush()
            if state is None:
                state = DetectorStateRow(id=state_id,machine_id=reading.machine_id,source=reading.source,
                    last_reading_id=reading.id,last_timestamp=reading.timestamp,config=config,state=result.state)
                self.session.add(state)
            else:
                if reading.source == "WOKWI" and "clock" in state.state:
                    result.state["clock"] = state.state["clock"]
                state.last_reading_id,state.last_timestamp,state.state = reading.id,reading.timestamp,result.state
            if reading.source == "WOKWI" and previous_state:
                prior = previous_state.get("wokwi_faults", {}).get("running", {})
                active = result.state.get("wokwi_faults", {}).get("running", {}).get("active")
                if prior.get("active") and prior.get("alert_id") and not active:
                    from app.services.repair import reconcile
                    reconcile(self.flow, self.session.get(AlertRow, prior["alert_id"]), restored=True)
            for observation in result.alerts:
                policy = self._policy(observation,request.config,
                                      allow_sensor_stop_chain=reading.source=='WOKWI' or request.policy_mode=='AUTO_STOP')
                alert = AlertRow(reading_id=reading.id,dedup_key=f'{reading.id}:{observation["type"]}',
                                 payload={**observation,'monitor_config':config},policy=policy)
                self.session.add(alert)
                self.session.flush()
                if reading.source in {'WOKWI','GENERATOR'} and observation.get('metric'):
                    detector_state=self.session.get(DetectorStateRow,reading.machine_id+':'+reading.source)
                    updated_state=dict(detector_state.state)
                    faults=dict(updated_state.get('wokwi_faults',{}))
                    episode_key=observation.get('episode_key',observation['metric'])
                    episode=dict(faults[episode_key]); episode['alert_id']=alert.id
                    faults[episode_key]=episode
                    detector_state.state={**updated_state,'wokwi_faults':faults}
                eligible_sensor_event = reading.source in {'WOKWI','GENERATOR'} and policy['status'] in {'READY','REVIEW_REQUIRED','NO_IMPACT'}
                if reading.source == 'WOKWI' and observation['type'] != 'SENSOR_STOP':
                    # Preserve a trace without introducing a spurious machine block.
                    warning = EventRow(type=observation['type'], status='RESOLVED',
                        payload=observation, analysis=dict(informational=True, source='WOKWI', origin='SENSOR_POLICY',
                        metric=observation['metric'], severity=observation['severity'],
                        affected_operations=[], replanning_required=False,
                        reason="Avertissement capteur sans arrêt confirmé."))
                    self.session.add(warning)
                    self.session.flush()
                    alert.event_id = warning.id
                    alert.policy = dict(policy, status='WARNING', automatic_allowed=False,
                                        requires_confirmation=False, requires_replanning=False,
                                        reason=warning.analysis['reason'])
                elif (request.policy_mode=='AUTO_STOP' and policy['automatic_allowed']) or eligible_sensor_event:
                    self._create_event(alert,policy,automatic=True)
                alerts.append(alert)
            created += 1
            self.session.flush()
        return dict(created=created,duplicates=duplicates,alerts=[alert_dict(a) for a in alerts],
                    policy_mode=request.policy_mode,applied_plan_changed=False)

    def _evaluate_wokwi(self, reading, config, previous, ewma_result):
        """Trois confirmations par métrique ; l'alerte reste ouverte jusqu'au retour confirmé."""
        from dataclasses import replace
        from app.services.wokwi import load_wokwi_config
        rules = load_wokwi_config()['thresholds']
        state = dict(ewma_result.state)
        faults = dict(state.get('wokwi_faults', {}))
        measurements = {
            'temperature': (reading.temperature_c, rules['temperature_high_c'],
                            reading.temperature_c >= rules['temperature_high_c'],
                            reading.temperature_c < rules['temperature_clear_c'], 'HIGH'),
            'vibration': (reading.vibration_mm_s or 0.0, rules['vibration_high_mm_s'],
                          (reading.vibration_mm_s or 0.0) > rules['vibration_high_mm_s'],
                          (reading.vibration_mm_s or 0.0) < rules['vibration_clear_mm_s'], 'HIGH'),
            'running': (1.0 if reading.running else 0.0, 1.0, reading.running is False,
                        reading.running is True, 'CRITICAL'),
        }
        rising = ewma_result.analysis['confirmed'] and reading.temperature_c > config.target_temperature
        if rising:
            val, threshold, high, clear, severity = measurements['temperature']
            measurements['temperature'] = (val, threshold, True, clear, severity)
        observations = []
        for metric, (value, threshold, high, clear, severity) in measurements.items():
            if ((metric == 'vibration' and reading.vibration_mm_s is None)
                    or (metric == 'running' and reading.running is None)):
                continue
            episode = dict(faults.get(metric, {}))
            episode['high_count'] = episode.get('high_count', 0) + 1 if high else 0
            episode['clear_count'] = episode.get('clear_count', 0) + 1 if clear else 0
            if high and episode['high_count'] >= rules['confirm_samples'] and not episode.get('active'):
                kind = {'temperature':'SENSOR_TEMPERATURE','vibration':'SENSOR_VIBRATION','running':'SENSOR_STOP'}[metric]
                observations.append(dict(type=kind,resource_id=reading.machine_id,time=reading.time,
                    date=reading.timestamp.isoformat(),severity=severity,source=reading.source,reading_id=reading.id,
                    metric=metric,value=value,threshold=threshold,detector='EWMA+RULES',active=True,
                    description=f"{metric.capitalize()} anormale sur {reading.machine_id} : {value:g} (seuil {threshold:g}).",
                    recommended_action='Examiner l’événement, générer un planning puis le faire valider.',
                    evidence={'consecutive_samples':episode['high_count'],'temperature_c':reading.temperature_c,
                              'vibration_mm_s':reading.vibration_mm_s,'cycle_time_s':reading.cycle_time_s,
                              'running':reading.running,'ewma':ewma_result.analysis['ewma']}))
                episode.update(active=True,high_count=0)
            elif episode.get('active') and episode['clear_count'] >= rules['clear_samples']:
                alert_id = episode.get('alert_id')
                alert_row = self.session.get(AlertRow, alert_id) if alert_id else None
                if alert_row:
                    alert_row.payload = {**alert_row.payload,'active':False,
                        'closed_at':reading.timestamp.isoformat(),'close_reason':'Retour à la normale confirmé'}
                episode.update(active=False,clear_count=0,alert_id=None)
            faults[metric] = episode
        # New metric episodes are independent, use two-sample confirmation,
        # and leave their counters untouched when a value is absent/ineligible.
        new_rules = rules
        new_metrics = [
            dict(key='current_high', metric='current', value=reading.current_a,
                 threshold=new_rules['current_high_a'], high=lambda v: v > new_rules['current_high_a'],
                 clear=lambda v: v <= new_rules['current_high_a'], kind='SENSOR_CURRENT_HIGH',
                 anomaly='HIGH', operator='>', unit='A', severity='HIGH', eligible=True),
            dict(key='current_low', metric='current', value=reading.current_a,
                 threshold=new_rules['current_low_a'], high=lambda v: v < new_rules['current_low_a'],
                 clear=lambda v: v >= new_rules['current_low_a'], kind='SENSOR_CURRENT_LOW',
                 anomaly='LOW', operator='<', unit='A', severity='HIGH', eligible=reading.running is True),
            dict(key='accel_amplitude', metric='accel_amplitude', value=reading.accel_amplitude,
                 threshold=new_rules['accel_amplitude_high_m_s2'],
                 high=lambda v: v > new_rules['accel_amplitude_high_m_s2'],
                 clear=lambda v: v <= new_rules['accel_amplitude_high_m_s2'], kind='SENSOR_ACCELERATION',
                 anomaly='HIGH', operator='>', unit='m/s²', severity='HIGH', eligible=True),
            dict(key='production_low', metric='pieces_per_min', value=reading.pieces_per_min,
                 threshold=new_rules['production_low_pieces_per_min'],
                 high=lambda v: v < new_rules['production_low_pieces_per_min'],
                 clear=lambda v: v >= new_rules['production_low_pieces_per_min'], kind='SENSOR_LOW_PRODUCTION',
                 anomaly='LOW', operator='<', unit='pièces/min', severity='MEDIUM', eligible=reading.running is True),
        ]
        metric_ewma = dict(state.get('metric_ewma', {}))
        new_ewma_values = {}
        for item in new_metrics:
            value = item['value']
            if value is None:
                continue
            smoothed = config.alpha * value + (1 - config.alpha) * metric_ewma.get(item['key'], value)
            metric_ewma[item['key']] = smoothed
            new_ewma_values[item['key']] = smoothed
            if not item['eligible']:
                continue
            episode = dict(faults.get(item['key'], {}))
            high, clear = bool(item['high'](value)), bool(item['clear'](value))
            episode['high_count'] = episode.get('high_count', 0) + 1 if high else 0
            episode['clear_count'] = episode.get('clear_count', 0) + 1 if clear else 0
            if high and episode['high_count'] >= new_rules['metric_confirm_samples'] and not episode.get('active'):
                observations.append(dict(type=item['kind'], resource_id=reading.machine_id, time=reading.time,
                    date=reading.timestamp.isoformat(), severity=item['severity'], source=reading.source,
                    reading_id=reading.id, metric=item['metric'], episode_key=item['key'],
                    anomaly=item['anomaly'], value=value, threshold=item['threshold'],
                    threshold_operator=item['operator'], unit=item['unit'], detector='EWMA+RULES', active=True,
                    description=(f"{item['metric']} {item['anomaly'].lower()} sur {reading.machine_id} : "
                                 f"{value:g} {item['unit']} ({item['operator']} {item['threshold']:g})."),
                    recommended_action='Examiner l’alerte puis générer et valider humainement un nouveau planning.',
                    evidence={'consecutive_samples':episode['high_count'],'temperature_c':reading.temperature_c,
                              'vibration_mm_s':reading.vibration_mm_s,'cycle_time_s':reading.cycle_time_s,
                              'accel_x':reading.acceleration_x_m_s2,'accel_y':reading.acceleration_y_m_s2,
                              'accel_z':reading.acceleration_z_m_s2,'accel_amplitude':reading.accel_amplitude,
                              'current_a':reading.current_a,'pieces_per_min':reading.pieces_per_min,
                              'running':reading.running,'ewma':smoothed}))
                episode.update(active=True, high_count=0)
            elif episode.get('active') and episode['clear_count'] >= new_rules['metric_clear_samples']:
                alert_id = episode.get('alert_id')
                alert_row = self.session.get(AlertRow, alert_id) if alert_id else None
                if alert_row:
                    alert_row.payload = {**alert_row.payload,'active':False,
                        'closed_at':reading.timestamp.isoformat(),'close_reason':'Retour à la normale confirmé'}
                episode.update(active=False, clear_count=0, alert_id=None)
            faults[item['key']] = episode
        state['metric_ewma'] = metric_ewma
        state['wokwi_faults'] = faults
        return replace(ewma_result,state=state,analysis={**ewma_result.analysis,'metric_ewma':new_ewma_values},
                       alerts=observations)

    def simulate(self, request: SensorSimulation) -> dict:
        self.flow.repo.lock()
        factory = self.flow.repo.load()
        latest = self.session.scalar(select(func.max(SensorReadingRow.planning_time)).where(
            SensorReadingRow.machine_id==request.machine_id,SensorReadingRow.source=='SIMULATED'))
        start = request.start_time if request.start_time is not None else max(factory.now,latest+request.interval_minutes if latest is not None else factory.now)
        readings = generate_readings(factory,request,start)
        return self.ingest(IngestRequest(readings=readings,config=request.config,policy_mode=request.policy_mode))

    def _create_event(self, alert: AlertRow, policy: dict, *, automatic: bool = False) -> dict:
        result = self.flow.receive_event(proposed_event(policy),
                                         allow_sensor_stop_chain=automatic and policy.get('sensor_stop_chain',False))
        event = self.flow.repo.event(result['id'])
        event.analysis = {**event.analysis,'origin':'SENSOR_POLICY','alert_id':alert.id,
                          'reading_id':alert.reading_id,'source':alert.payload['source'],'automatic':automatic,
                          'policy_reason':policy['reason'],'assumption':policy['assumption'],
                          'metric':alert.payload.get('metric'),'value':alert.payload.get('value'),
                          'threshold':alert.payload.get('threshold'),'severity':alert.payload.get('severity')}
        if automatic and alert.payload['source'] == 'WOKWI' and alert.payload['type'] == 'SENSOR_STOP':
            event.analysis = {**event.analysis, "block_index":len(self.flow.repo.load().blocks)-1,
                              'automation': {'status':'QUEUED','attempt':1}}
        if 'stop_review' in policy:
            event.analysis = {**event.analysis, 'stop_review': policy['stop_review']}
        alert.event_id = result['id']
        alert.policy = {**policy,'status':'EVENT_CREATED','event_id':result['id'],
                        'requires_replanning':result['replanning_required']}
        self.session.flush()
        return result

    def _alert(self, alert_id: str) -> AlertRow:
        row = self.session.get(AlertRow,alert_id)
        if row is None or row.reading_id is None:
            raise LookupError('Alerte de mesure introuvable')
        return row

    def _history(self, alert: dict) -> tuple[int, ...]:
        if alert["source"] == "WOKWI":
            # Only confirmed recoveries with a positive planning interval are training evidence.
            events = self.session.scalars(select(EventRow).where(
                EventRow.analysis["source"].as_string()=="WOKWI",
                EventRow.payload["resource_id"].as_string()==alert["resource_id"],
                EventRow.payload["time"].as_integer() < alert["time"],
                EventRow.analysis["adjustments"].is_not(None)
            ).order_by(EventRow.created_at.desc()).limit(20))
            return tuple(c["minute"]-e.payload["time"] for e in events
                         for c in e.analysis["adjustments"] if c["reason"]=="RESTART"
                         and c["minute"] > e.payload["time"])
        # Count confirmed incidents only. Idle intervals and planned durations are not repairs.
        reading = SensorReadingRow
        start = AlertRow.payload['time'].as_integer()
        restart = (select(func.min(reading.planning_time)).where(
            reading.machine_id == alert['resource_id'], reading.source == alert['source'],
            reading.planning_time > start, reading.planning_time < alert['time'],
            reading.payload['running'].as_boolean().is_(True)).correlate(AlertRow).scalar_subquery())
        query = select(start, restart).where(
            AlertRow.event_id.is_not(None), AlertRow.payload['type'].as_string() == 'SENSOR_STOP',
            AlertRow.payload['resource_id'].as_string() == alert['resource_id'],
            AlertRow.payload['source'].as_string() == alert['source'],
            start < alert['time']).order_by(start.desc()).limit(20)
        return tuple(end - begin for begin, end in self.session.execute(query) if end is not None)

    def _stop_window(self, alert: dict) -> StopWindow:
        # The history table in the dashboard is paginated. Use the full stream here.
        minute = SensorReadingRow.planning_time
        running = SensorReadingRow.payload['running'].as_boolean()
        stream = (SensorReadingRow.machine_id == alert['resource_id'],
                  SensorReadingRow.source == alert['source'], minute >= alert['time'])
        restart = self.session.scalar(select(func.min(minute)).where(*stream, running.is_(True)))
        stopped = select(func.max(minute)).where(*stream, running.is_(False))
        if restart is not None:
            stopped = stopped.where(minute < restart)
        return StopWindow(alert['time'], self.session.scalar(stopped), restart, self._history(alert))

    def _stop_policy(self, row: AlertRow, duration_minutes: int | None):
        factory, current = self.flow.repo.load(), self.flow.repo.current()
        plan = Plan.model_validate(current.plan) if current else None
        policy = review_policy(row.id, row.payload, self._stop_window(row.payload), factory, plan,
                               current.id if current else None,
                               bool(current and current.basis_revision != factory.revision), duration_minutes)
        return factory, plan, policy

    def review_stop(self, alert_id: str, duration_minutes: int | None = None) -> dict:
        self.flow.repo.lock()
        row = self._alert(alert_id)
        if row.payload['type'] != 'SENSOR_STOP':
            raise ValueError('Cet aperçu concerne uniquement les alertes d’arrêt.')
        if row.event_id:
            raise ConflictError('Un événement est déjà lié à cette alerte.')
        factory, plan, policy = self._stop_policy(row, duration_minutes)
        return dict(policy=policy, comparisons=compare_impact(factory, plan, policy))

    def confirm_event(self, alert_id: str, confirmation: StopConfirmation | None = None) -> dict:
        self.flow.repo.lock()
        row = self._alert(alert_id)
        if row.event_id:
            return dict(alert=alert_dict(row),event_id=row.event_id,already_created=True)
        if row.payload['type'] == 'SENSOR_STOP':
            if confirmation is None:
                raise ConflictError('Examinez la durée de l’arrêt avant de confirmer.')
            try:
                _, _, policy = self._stop_policy(row, confirmation.duration_minutes)
            except ValueError as exc:
                raise ConflictError('Durée périmée. Actualisez l’aperçu de l’arrêt.') from exc
            if confirmation.review_id != policy['stop_review']['review_id']:
                raise ConflictError('Mesures ou planning modifiés. Actualisez l’aperçu de l’arrêt.')
        else:
            if confirmation is not None:
                raise ValueError('La durée ne peut être choisie que pour un arrêt.')
            policy = self._policy(row.payload, MonitorConfig.model_validate(row.payload['monitor_config']))
        if policy['status'] not in {'READY','REVIEW_REQUIRED','NO_IMPACT'}:
            raise ConflictError(policy['reason'])
        result = self._create_event(row,{**policy,'human_confirmed':True})
        return dict(alert=alert_dict(row),event_id=result['id'],already_created=False)

    def readings(self, machine_id: str | None = None, limit: int = 200) -> list[dict]:
        query = select(SensorReadingRow)
        if machine_id:
            query = query.where(SensorReadingRow.machine_id==machine_id)
        rows = list(self.session.scalars(query.order_by(SensorReadingRow.observed_at.desc(),SensorReadingRow.id).limit(limit)))
        return [{**r.payload,'analysis':r.analysis,'recorded_at':r.recorded_at.isoformat()} for r in reversed(rows)]

    def alerts(self) -> list[dict]:
        rows = self.session.scalars(select(AlertRow).join(SensorReadingRow,AlertRow.reading_id==SensorReadingRow.id)
                                    .order_by(SensorReadingRow.observed_at.desc(),AlertRow.id))
        return [alert_dict(row) for row in rows]

    def status(self) -> dict:
        counts = self.session.execute(select(SensorReadingRow.source,func.count()).group_by(SensorReadingRow.source)).all()
        local_midnight = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
        today_counts = self.session.execute(select(SensorReadingRow.source,func.count())
            .where(SensorReadingRow.recorded_at >= local_midnight).group_by(SensorReadingRow.source)).all()
        states = list(self.session.scalars(select(DetectorStateRow).order_by(DetectorStateRow.id)))
        from app.services.wokwi import listener
        # Rank IDs in PostgreSQL so each refresh loads only one payload per press.
        position = func.row_number().over(partition_by=SensorReadingRow.machine_id,
            order_by=(SensorReadingRow.recorded_at.desc(), SensorReadingRow.id.desc()))
        ranked = (select(SensorReadingRow.id, position.label('position'))
                  .where(SensorReadingRow.source=='WOKWI').subquery())
        latest_query = (select(SensorReadingRow).join(ranked, ranked.c.id==SensorReadingRow.id)
                        .where(ranked.c.position==1))
        latest_wokwi = {row.machine_id:row for row in self.session.scalars(latest_query)}
        now = datetime.now(timezone.utc)
        machines = []
        active_faults={s.machine_id:s.state.get('wokwi_faults',{}) for s in states if s.source=='WOKWI'}
        from app.services.wokwi import load_wokwi_config
        wokwi_config=load_wokwi_config()
        stale_after=wokwi_config['stream']['stale_after_seconds']
        for alias, machine_id in wokwi_config['machines'].items():
            row = latest_wokwi.get(machine_id)
            age = (now-row.recorded_at).total_seconds() if row else None
            machines.append(dict(alias=alias,machine_id=machine_id,last_seen=row.recorded_at.isoformat() if row else None,
                age_seconds=age,status='NO_DATA' if age is None or age>wokwi_config['stream']['stale_after_seconds'] else
                    'DOWN' if active_faults.get(machine_id,{}).get('running',{}).get('active') else
                    'ATTENTION' if any(v.get('active') for v in active_faults.get(machine_id,{}).values()) else 'NORMAL',
                latest=row.payload if row else None))
        return dict(hardware_connected=False,wokwi_connected=listener.connected,
            wokwi_error=listener.last_error,wokwi_machines=machines,automatic_plan_application=False,
            wokwi_stale_after_seconds=stale_after,
            wokwi_confirmation_samples=wokwi_config['thresholds']['confirm_samples'],
            wokwi_clear_samples=wokwi_config['thresholds']['clear_samples'],
            source_counts={source:count for source,count in counts},
            source_counts_today={source:count for source,count in today_counts},
            fallback_generator_enabled=wokwi_config.get('fallback',{}).get('fallback_generator',False),
            fallback_generator_active=listener.health().get('fallback_active',False),
            streams=[dict(machine_id=s.machine_id,source=s.source,last_timestamp=s.last_timestamp.isoformat(),
                          config=s.config,samples=s.state.get('n',0),ewma=s.state.get('ewma')) for s in states])
