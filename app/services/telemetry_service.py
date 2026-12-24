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
from app.services import auto_replanning, incident_state


def alert_dict(row: AlertRow) -> dict:
    return {'active': row.archived_at is None, **row.payload,'id':row.id,'event_id':row.event_id,'reading_id':row.reading_id,
            'policy':row.policy or {}}


class TelemetryService:
    def __init__(self, session: Session):
        self.session = session
        self.flow = Workflow(session)

    def _policy(self, payload: dict, config: MonitorConfig) -> dict:
        factory,current = self.flow.repo.load(),self.flow.repo.current()
        stale=bool(current and current.basis_revision!=factory.revision)
        sensor_chain=payload['source'] in {'WOKWI','GENERATOR'}
        # Direct Wokwi readings are observational and remain ingestible while the
        # applied plan is stale. Confirmed sensor events still enter the workflow;
        # this flag only permits that event to be appended to a stale reference.
        sensor_stop_chain = sensor_chain or self._pending_sensor_event(stale)
        estimate = None
        if payload['type'] == 'SENSOR_STOP':
            auto_replanning.release_returned_blocks(self.flow, factory, payload["resource_id"], payload["time"])
            start = payload['time']
            window = StopWindow(start, start, None, self._history(payload))
            estimate = window.resolve(config.stop_minutes, factory.horizon, None)
        policy=assess(payload,factory,Plan.model_validate(current.plan) if current else None,config,
                      reference_stale=stale and not sensor_stop_chain,
                      stop_duration=estimate['duration_minutes'] if estimate else None)
        if estimate and estimate['basis'] == 'HISTORY':
            policy['assumption'] = f"Médiane supérieure de {estimate['history_count']} arrêts confirmés comparables."
            policy['recovery_estimate'] = estimate
        if sensor_stop_chain and policy['status'] in {'READY','REVIEW_REQUIRED','NO_IMPACT'}:
            policy['sensor_stop_chain']=True
        return policy

    def _pending_sensor_event(self, stale):
        if not stale:
            return False
        from app.models.entities import EventRow
        return self.session.scalar(select(EventRow.id).where(
            EventRow.status == "ANALYZED",
            EventRow.analysis["origin"].as_string() == "SENSOR_POLICY",
            EventRow.analysis["revision"].as_integer() == self.flow.repo.root().revision,
        ).limit(1)) is not None

    def ingest(self, request: IngestRequest) -> dict:
        self.flow.repo.lock()
        factory = self.flow.repo.load()
        initial_id = self.flow.repo.root().applied_id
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
        opened = incident_state.open_incidents(self.session, factory.now, reconcile=True)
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
            if previous_state and reading.machine_id not in opened and previous_state.get("wokwi_faults"):
                # A legacy archived episode must not suppress the first new fault.
                if any(ep.get("active") for ep in previous_state["wokwi_faults"].values()):
                    previous_state = {**previous_state, "wokwi_faults": {}, "incident_id": None}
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
            pilot = reading.source == "WOKWI" and request.policy_mode == "AUTO_STOP"
            direct = reading.source in {"WOKWI", "GENERATOR"}
            alert = opened.get(reading.machine_id)
            observations = sorted(result.alerts, key=lambda item: item["type"] != "SENSOR_STOP")
            # A stop owns only its own block. Keep the earlier event in history,
            # but never let a short operator delay hide a longer measured outage.
            stop = bool(observations and observations[0]["type"] == "SENSOR_STOP")
            manual = alert is not None and alert.payload.get("source") == "MANUAL"
            escalation = (alert is not None and observations and
                          (not alert.event_id or alert.policy.get("status") == "WARNING"
                           or (manual and pilot and stop)) and
                          ((direct and not pilot) or stop) and alert.payload["type"] != "SENSOR_STOP")
            if observations and (alert is None or escalation):
                observation = observations[0]
                policy = self._policy(observation, request.config)
                if alert is None:
                    alert = AlertRow(dedup_key=f'{reading.id}:{observation["type"]}', payload={})
                    self.session.add(alert)
                previous_event = alert.event_id
                if escalation:
                    alert.event_id = None
                alert.reading_id = reading.id
                alert.policy = policy
                alert.payload = {**observation, "active": True, "monitor_config": config,
                                 "signals": alert.payload.get("signals", []),
                                 "previous_event_id": previous_event}
                self.session.flush()
                opened[reading.machine_id] = alert
                if alert not in alerts:
                    alerts.append(alert)
                eligible = direct and policy["status"] in {"READY", "REVIEW_REQUIRED", "NO_IMPACT"}
                if pilot and observation["type"] != "SENSOR_STOP":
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
                elif eligible or (request.policy_mode == "AUTO_STOP" and policy["automatic_allowed"]):
                    self._create_event(alert, policy, automatic=True)
            if alert is not None:
                if direct and observations:
                    faults = dict(state.state["wokwi_faults"])
                    for item in observations:
                        key = item.get("episode_key", item["metric"])
                        faults[key] = {**faults[key], "alert_id": alert.id}
                    state.state = {**state.state, "wokwi_faults": faults}
                signals = set(alert.payload.get("signals", [alert.payload["type"]]))
                signals.update(item["type"] for item in observations)
                if observations:
                    alert.payload = {**alert.payload, "signals": sorted(signals)}
                same_stream = alert.payload["source"] == reading.source
                if same_stream or direct:
                    active = self._episode_active(state.state, reading, direct, same_stream, alert)
                    job = (self.flow.repo.event(alert.event_id).analysis.get("automation")
                           if alert.event_id else None)
                    if job and reading.source == "WOKWI":
                        running = state.state["wokwi_faults"].get("running", {})
                        prior = (previous_state or {}).get("wokwi_faults", {}).get("running", {})
                        if prior.get("active") and not running.get("active"):
                            from app.services.repair import reconcile
                            reconcile(self.flow, alert, restored=True)
                            active = False
                    if not active:
                        incident_state.close(self.session, alert)
                        if alert.event_id and not job and alert.policy.get("status") != "WARNING":
                            auto_replanning.offer_return(self.flow, alert.event_id, reading.time)
                        del opened[reading.machine_id]
                    state.state = {**state.state, "incident_id": alert.event_id if active else None}
            created += 1
            self.session.flush()
        return dict(created=created,duplicates=duplicates,alerts=[alert_dict(a) for a in alerts],
                    policy_mode=request.policy_mode,applied_plan_changed=self.flow.repo.root().applied_id != initial_id)

    @staticmethod
    def _episode_active(state, reading, direct, same_stream, alert):
        if not direct:
            return any(state.get(key) for key in ("stopped", "hot", "ewma_active"))
        faults = state.get("wokwi_faults", {})
        active = any(ep.get("active") for ep in faults.values())
        if same_stream:
            return active
        # A new live source may replace the simulator. Never infer recovery
        # from the absence of an alarm on its first sample.
        from app.services.wokwi import load_wokwi_config
        rules = load_wokwi_config()["thresholds"]
        clean = (not active and reading.running is True and
                 not any(ep.get("high_count") for ep in faults.values()) and
                 reading.temperature_c < rules["temperature_clear_c"] and
                 reading.vibration_mm_s is not None and reading.vibration_mm_s < rules["vibration_clear_mm_s"])
        previous = alert.payload.get("recovery_source")
        count = alert.payload.get("recovery_count", 0) if previous == reading.source else 0
        count = count + 1 if clean else 0
        alert.payload = {**alert.payload, "recovery_source": reading.source, "recovery_count": count}
        return count < rules["clear_samples"]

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
        rising = (ewma_result.analysis['confirmed'] and reading.temperature_c > config.target_temperature
                  and ewma_result.analysis['ewma'] > ewma_result.analysis['upper'])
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
        result = self.ingest(IngestRequest(readings=readings,config=request.config,policy_mode=request.policy_mode))
        if result["created"]:
            from app.services.daily_history import record_run
            record_run(self.session, readings[0].timestamp, "Capteurs",
                       dict(**request.model_dump(mode="json"), created=result["created"],
                            version_id=self.flow.repo.root().applied_id,
                            first_id=readings[0].id, last_id=readings[-1].id))
        return result

    def _create_event(self, alert: AlertRow, policy: dict, *, automatic: bool = False) -> dict:
        factory = self.flow.repo.load()
        returned = auto_replanning.release_returned_blocks(
            self.flow, factory, policy["resource_id"], policy["time"])
        if returned:
            self.flow.repo.save(factory)
        result = self.flow.receive_event(proposed_event(policy),
                                         sensor=True, allow_sensor_stop_chain=policy.get('sensor_stop_chain',False))
        event = self.flow.repo.event(result['id'])
        for prior in returned:
            offer = {**prior.analysis["return_offer"], "event_id": event.id, "superseded": True}
            prior.analysis = {**prior.analysis, "return_offer": offer}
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
        if alert.payload.get("closed_at"):
            event.closed_at = datetime.fromisoformat(alert.payload["closed_at"])
        alert.policy = {**policy,'status':'EVENT_CREATED','event_id':result['id'],
                        'requires_replanning':result['replanning_required']}
        self.session.flush()
        if "automation" not in event.analysis:
            auto_replanning.trigger(self.flow, event.id)
        if not automatic and alert.payload["type"] == "SENSOR_STOP":
            stream = self.session.get(DetectorStateRow, alert.payload["resource_id"]+":"+alert.payload["source"])
            if stream and stream.state.get("stopped"):
                stream.state = {**stream.state, "incident_id": event.id}
            elif stream:
                restart = policy.get("stop_review", {}).get("first_restart")
                auto_replanning.offer_return(self.flow, event.id, restart or self.flow.repo.load().now)
        return result

    def _alert(self, alert_id: str) -> AlertRow:
        row = self.session.get(AlertRow,alert_id)
        if row is None or row.reading_id is None or row.archived_at is not None:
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
            AlertRow.archived_at.is_(None), AlertRow.event_id.is_not(None), AlertRow.payload['type'].as_string() == 'SENSOR_STOP',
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
        auto_replanning.release_returned_blocks(self.flow, factory, row.payload["resource_id"], row.payload["time"])
        stale = bool(current and current.basis_revision != factory.revision)
        chain = self._pending_sensor_event(stale)
        policy = review_policy(row.id, row.payload, self._stop_window(row.payload), factory, plan,
                               current.id if current else None,
                               stale and not chain, duration_minutes)
        if chain:
            policy["sensor_stop_chain"] = True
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

    def live(self, machine_id):
        from app.services.wokwi import listener, load_wokwi_config
        from app.models.entities import MachineRow
        cfg = load_wokwi_config()
        now = datetime.now(timezone.utc)
        opened = incident_state.open_incidents(self.session, self.flow.repo.root().metadata_payload["now"])
        cards = []
        for key in self.session.scalars(select(MachineRow.id).order_by(MachineRow.id)):
            row = self.session.scalar(select(SensorReadingRow).where(SensorReadingRow.machine_id == key)
                .order_by(SensorReadingRow.recorded_at.desc()).limit(1))
            age = max(0, int((now-row.recorded_at).total_seconds())) if row else None
            fresh = age is not None and age <= cfg["stream"]["stale_after_seconds"]
            alert = opened.get(key)
            status = ("DOWN" if incident_state.is_down(alert) else "ATTENTION" if alert else
                      "NO_DATA" if not fresh else "ATTENTION" if row.payload.get("running") is False else "NORMAL")
            cards.append(dict(machine_id=key, age=age, status=status, sample=row.payload if fresh else {}))
        data = self.session.scalars(select(SensorReadingRow).where(
            SensorReadingRow.machine_id == machine_id, SensorReadingRow.recorded_at >= now-timedelta(minutes=3)
            ).order_by(SensorReadingRow.recorded_at))
        fields = ("temperature_c", "vibration_mm_s", "current_a")
        return dict(machines=cards, now=now.isoformat(), connected=listener.connected, stale=cfg["stream"]["stale_after_seconds"],
                    alerts=[alert_dict(r) for r in opened.values()],
                    readings=[dict(at=r.recorded_at.isoformat(), **{k:r.payload.get(k) for k in fields}) for r in data])

    def readings(self, machine_id: str | None = None, limit: int = 200, source=None, minutes=None, offset=0) -> list[dict]:
        query = select(SensorReadingRow)
        if machine_id:
            query = query.where(SensorReadingRow.machine_id==machine_id)
        if source:
            match = SensorReadingRow.source == source
            if source == "WOKWI":
                match |= ((SensorReadingRow.source == "IMPORTED") & SensorReadingRow.id.startswith("wokwi-"))
            query = query.where(match)
        if minutes:
            latest = query.with_only_columns(func.max(SensorReadingRow.observed_at)).scalar_subquery()
            query = query.where(SensorReadingRow.observed_at >= latest-timedelta(minutes=minutes))
        rows = list(self.session.scalars(query.order_by(SensorReadingRow.observed_at.desc(),SensorReadingRow.id)
                                        .offset(offset).limit(limit)))
        return [{**r.payload,'analysis':r.analysis,'recorded_at':r.recorded_at.isoformat()} for r in reversed(rows)]

    def alerts(self) -> list[dict]:
        rows = self.session.scalars(select(AlertRow).where(AlertRow.archived_at.is_(None)).join(SensorReadingRow,AlertRow.reading_id==SensorReadingRow.id)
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
            wokwi_error=listener.last_error,wokwi_machines=machines,automatic_plan_application=auto_replanning.mode() == "automatique",
            wokwi_stale_after_seconds=stale_after,
            wokwi_confirmation_samples=wokwi_config['thresholds']['confirm_samples'],
            wokwi_clear_samples=wokwi_config['thresholds']['clear_samples'],
            source_counts={source:count for source,count in counts},
            source_counts_today={source:count for source,count in today_counts},
            fallback_generator_enabled=wokwi_config.get('fallback',{}).get('fallback_generator',False),
            fallback_generator_active=listener.health().get('fallback_active',False),
            streams=[dict(machine_id=s.machine_id,source=s.source,last_timestamp=s.last_timestamp.isoformat(),
                          config=s.config,samples=s.state.get('n',0),ewma=s.state.get('ewma')) for s in states])
