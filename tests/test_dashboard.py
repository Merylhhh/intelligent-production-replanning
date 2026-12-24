"""UI testee contre un double HTTP isole. Aucune ecriture dans l'usine du client."""
from copy import deepcopy
import csv
import io
import importlib
from pathlib import Path
import pytest
pytest.importorskip('streamlit')
from streamlit.testing.v1 import AppTest
from dashboard.components.presentation import task_segments,change_rows,machine_state,filter_rows
from dashboard.components.charts import build_gantt
from dashboard.components.design import badge
from app.services.data_service import synthetic_factory
from app.services.event_service import apply_event
from app.services.scheduling_service import generate
from app.schemas.domain import SolveRequest,EventInput
from app.kpis.metrics import calculate,compare_tasks
from app.monitoring.rules import detect
from app.services.capabilities import capabilities


class UIBackend:
    """Reponses uniquement pour les tests de rendu et de cablage HTTP."""
    def __init__(self):
        initial = synthetic_factory()
        a = generate(initial,SolveRequest(method='EDD'))
        event = EventInput(type='MACHINE_DOWN',resource_id='M2',time=50,duration=120)
        self.factory,affected = apply_event(initial,event,a)
        b = generate(self.factory,SolveRequest(method='ATC'),a)
        def version(key,plan,state,parent,event_id=None):
            return dict(id=key,parent_id=parent,event_id=event_id,state=state,basis_revision=self.factory.revision,
                        created_at='2026-11-12T10:00:00+01:00',plan=plan.model_dump(mode='json'),
                        kpis=calculate(self.factory,plan,a),configuration={'method':plan.method,'seconds':10})
        self.current = version('initial-001',a,'ACCEPTED',None)
        self.current['stale'] = True
        self.history = [self.current,version('proposal-002',b,'PROPOSED','initial-001','event-001')]
        self.events = [dict(id='event-001',status='ANALYZED',payload=event.model_dump(mode='json'),
                            analysis={'affected_operations':affected,'reason':'Panne de M2 : ressources à réorganiser.'})]
        self.calls = []
        self.alerts = [dict(id=f'alert-{i}',**a) for i,a in enumerate(detect(self.factory,a))]

    def api(self,method,path,**kwargs):
        self.calls.append((method,path,kwargs))
        if method=='GET':
            twin = self.factory.model_dump(mode='json')
            twin.update(applied_plan_stale=bool(self.current and self.current.get("stale")),completed_operations=[],running_operations=[],pending_operations=[],
                        applied_version_id=self.current['id'] if self.current else None)
            responses = {'/twin':twin,'/schedules/current':self.current,'/orders':twin['orders'],
                '/machines':twin['machines'],'/molds':twin['molds'],'/products':twin['products'],
                '/events':self.events,'/schedules/history':self.history,'/alerts':self.alerts,
                '/validations':[],'/machine-history':[], '/health':{'status':'ok','database':'PostgreSQL'},
                '/capabilities':capabilities(),
                '/telemetry/status':{'source_counts':{},'streams':[],'hardware_connected':False},
                '/health/mqtt':{'connected':False,'messages_received':0,'messages_recorded':0,
                    'messages_ignored':0,'ignored_reasons':{},'last_ignored_reason':None},
                '/telemetry/live':{'connected':True, 'stale':5, 'alerts':[], 'readings':[],
                    'machines':[dict(machine_id=m['id'],status='NO_DATA',age=None,sample={}) for m in twin['machines']]},
                '/telemetry/readings':[],'/telemetry/alerts':[]}
            if path == "/history/day":
                return dict(versions=self.history,events=self.events,decisions=[],machines=[],orders=[],runs=[],trace=[],
                            readings=[],alerts=[],counts=dict(alerts=0,readings=0,trace=0),page_size=200)
            if path.endswith('/recommendation'):
                return dict(dqn=dict(method='ATC', version='dqn-preview', scores={'EDD':-4.,'ATC':-1.,'CP-SAT':-2.}))
            if path=='/schedules/compare':
                from app.schemas.domain import Plan
                return {'changes':compare_tasks(Plan.model_validate(self.history[0]['plan']),Plan.model_validate(self.history[1]['plan']))}
            return deepcopy(responses[path])
        if path=='/orders/import':
            return {'orders':13,'revision':2}
        if path=='/monitoring/run':
            return deepcopy(self.alerts)
        if path=='/telemetry/simulate':
            return {'created':18,'duplicates':0,'alerts':[],'applied_plan_changed':False}
        if path.startswith('/telemetry/alerts/') and path.endswith('/event'):
            return {'event_id':'sensor-event','already_created':False}
        if path=='/events':
            return {'id':'event-new','affected_operations':['OP-C01']}
        if path.endswith('/accept') or path.endswith('/reject'):
            self.history[1]['state'] = 'ACCEPTED' if path.endswith('/accept') else 'REJECTED'
            return deepcopy(self.history[1])
        if path=='/simulation':
            return {'unfinished':0,'mean_delay':0.,'trace':[{'time':0,'type':'START'}]}
        if path=='/schedules/generate' or path.endswith('/replan'):
            result = deepcopy(self.history[1])
            result['parent_id'] = self.current['id'] if self.current else None
            result['plan']['method'] = kwargs['json']['method']
            return result
        raise AssertionError((method,path,kwargs))


@pytest.fixture
def ui_backend(monkeypatch):
    backend = UIBackend()
    for name in ('overview','resources','monitoring','planning','history','settings','sensors'):
        module = importlib.import_module('dashboard.pages.'+name)
        monkeypatch.setattr(module,'api',backend.api)
    monkeypatch.setattr('dashboard.components.telemetry.api',backend.api)
    monkeypatch.setattr('dashboard.pages.history.download',lambda path:b'id,value\n1,2\n')
    return backend


def page_test(module,function):
    source = f'''from dashboard.components.design import install_design,show_flash
from dashboard.pages.{module} import {function}
install_design()
show_flash()
{function}()
'''
    return AppTest.from_string(source,default_timeout=20).run()


@pytest.mark.parametrize('module,function',[
    ('resources','catalog'),('monitoring','live'),('overview','overview'),('resources','machines'),('resources','molds'),('resources','orders'),
    ('monitoring','monitoring'),('planning','initial_planning'),('planning','reoptimization'),
    ('planning','validation'),('planning','algorithms'),('history','history_exports'),('settings','settings'),('sensors','sensors')])
def test_all_pages_render(ui_backend,module,function):
    page = page_test(module,function)
    assert not page.exception,[e.message for e in page.exception]
    assert page.title
    assert any('ipr-page-head' in item.value for item in page.markdown)
    assert any('--ipr-primary: #6D28D9' in item.value for item in page.markdown)
    assert all('ipr-hero' not in item.value and 'sur 12' not in item.value for item in page.markdown)


def test_orders_page_summary_and_priority_threshold(ui_backend):
    page = page_test('resources', 'orders')
    markup = '\n'.join(item.value for item in page.markdown)
    assert markup.count('class="ipr-kpi"') == 4
    assert 'Seuil : ≥ 8/10' in markup
    table = page.dataframe[0].value
    assert table['Priorité'].astype(str).str.contains('/10').all()


def test_entrypoint_navigation_renders(ui_backend):
    page = AppTest.from_file(Path('dashboard/app.py').resolve(),default_timeout=20).run()
    assert not page.exception,[e.message for e in page.exception]
    assert page.title[0].value=='Tableau de bord'


def test_order_search_filters_results(ui_backend):
    page = page_test('resources','orders')
    search = next(e for e in page.text_input if e.label=='Rechercher')
    search.set_value('C01').run()
    assert not page.exception
    assert len(page.dataframe[0].value)==1
    assert page.dataframe[0].value.iloc[0]['Ordre']=='C01'


def test_add_order_uses_existing_csv_endpoint(ui_backend):
    page = page_test('resources','orders')
    page = next(x for x in page.radio if x.label=='Vue des ordres').set_value('Ajouter un ordre').run()
    next(x for x in page.text_input if x.label=='Identifiant unique').set_value('NEW-013')
    next(x for x in page.checkbox if x.label=="Je confirme l’ajout de cet ordre").check()
    next(x for x in page.button if x.label=='Ajouter l’ordre').click().run()
    assert not page.exception,[e.message for e in page.exception]
    call = next(c for c in ui_backend.calls if c[:2]==('POST','/orders/import'))
    content = call[2]['files']['file'][1].decode('utf-8')
    assert list(csv.DictReader(io.StringIO(content)))[0]['id']=='NEW-013'


def test_event_form_preserves_contract(ui_backend):
    page = page_test('monitoring','monitoring')
    next(x for x in page.button if x.label=='Enregistrer et analyser l’événement').click().run()
    assert not page.exception
    payload = next(c for c in ui_backend.calls if c[:2]==('POST','/events'))[2]['json']
    assert payload['type']=='MACHINE_DOWN'
    assert payload['time']==50 and payload['duration']==120


def test_initial_planning_calls_backend(ui_backend):
    ui_backend.events = []
    ui_backend.current = None
    page = page_test('planning','initial_planning')
    next(x for x in page.button if x.label=='Générer le planning').click().run()
    assert not page.exception
    payload = next(c for c in ui_backend.calls if c[:2]==('POST','/schedules/generate'))[2]['json']
    assert payload['method']=='CP-SAT' and payload['seconds']==5
    assert payload['weights']['tardiness']==100


@pytest.mark.parametrize('button,suffix',[('Accepter et appliquer','accept'),('Rejeter la proposition','reject')])
def test_decision_buttons_use_real_contract(ui_backend,button,suffix):
    page = page_test('planning','validation')
    page = next(x for x in page.radio if x.label=='Décision').set_value(button).run()
    page = next(x for x in page.checkbox if x.label==f"Je confirme mon choix · {button}").check().run()
    next(x for x in page.button if x.label=='Confirmer la décision').click().run()
    assert not page.exception
    assert any(c[:2]==('POST',f'/schedules/proposal-002/{suffix}') for c in ui_backend.calls)


def test_comparison_is_retained_after_rerun(ui_backend):
    page = page_test('planning','algorithms')
    next(x for x in page.button if x.label=='Lancer la comparaison').click().run()
    assert not page.exception
    assert len(page.session_state['algorithm_results'])==2
    page.run()
    assert not page.exception
    assert len(page.dataframe[0].value)==2


def test_segments_split_setup_across_pause():
    task = dict(operation_id='OP',order_id='C',machine_id='M1',mold_id='MO1',start=0,end=40,
                duration=30,setup=10,pauses=[dict(start=5,end=15)])
    segments = task_segments([task],20)
    assert [(r['segment_start'],r['segment_end'],r['phase']) for r in segments]==[
        (0,5,'Configuration'),(15,20,'Configuration'),(20,40,'Production'),(5,15,'Pause')]
    assert all(r['status']=='IN_PROGRESS' for r in segments)


def test_gantt_contains_real_setup_and_pause(ui_backend):
    figure = build_gantt(ui_backend.history[1],ui_backend.factory.origin,50,ui_backend.factory.model_dump()['blocks'])
    assert {'Configuration','Pause'} <= {trace.name for trace in figure.data}
    assert len(figure.layout.shapes)==1


def test_status_html_is_escaped():
    assert '<script>' not in badge('<script>')
    assert '&lt;script&gt;' in badge('<script>')


def test_initial_empty_state_does_not_invent_a_schedule(ui_backend):
    ui_backend.current = None
    ui_backend.history = []
    ui_backend.events = []
    ui_backend.alerts = []
    page = page_test('overview','overview')
    assert not page.exception
    assert any('Aucun planning actif' in item.value for item in page.markdown)
    assert all(method=='GET' for method,_,_ in ui_backend.calls)


def test_replanning_button_keeps_event_endpoint(ui_backend):
    ui_backend.history[1]['configuration']['rl'] = dict(
        method='EDD', selected_method='ATC', stage=1, reason='Test', support=42, version='test',
        dqn=dict(method='CP-SAT', version='dqn-test', scores={'EDD':-19.,'ATC':-16.,'CP-SAT':-12.}),
        ppo=dict(method='ATC', version='ppo-test', probabilities={'EDD':.1,'ATC':.7,'CP-SAT':.2}),
        scores={'EDD':-14.,'ATC':-16.,'CP-SAT':-15.})
    page = page_test('planning','expert_replanning')
    assert any('RL expérimental' in item.label for item in page.expander)
    assert any(item.label == 'Double DQN' and item.value == 'CP-SAT' for item in page.metric)
    assert any(item.label == 'PPO' and item.value == 'ATC' for item in page.metric)
    next(x for x in page.button if x.label=='Calculer le nouveau planning').click().run()
    assert not page.exception
    assert any(c[:2]==('POST','/events/event-001/replan') for c in ui_backend.calls)


def test_monitoring_thresholds_are_sent(ui_backend):
    page = page_test('monitoring','monitoring')
    next(x for x in page.number_input if x.label=='Seuil d’arrêt prolongé (min)').set_value(90)
    next(x for x in page.button if x.label=='Exécuter les règles de surveillance').click().run()
    assert not page.exception
    payload = next(c for c in ui_backend.calls if c[:2]==('POST','/monitoring/run'))[2]['json']
    assert payload['long_stop']==90


def test_urgent_order_form_keeps_event_payload(ui_backend):
    page = page_test('monitoring','monitoring')
    next(x for x in page.selectbox if x.label=='Type d’événement').set_value('URGENT_ORDER').run()
    next(x for x in page.text_input if x.label=='Identifiant unique de l’ordre').set_value('URG-TEST')
    next(x for x in page.button if x.label=='Enregistrer et analyser l’événement').click().run()
    assert not page.exception
    payload = next(c for c in ui_backend.calls if c[:2]==('POST','/events'))[2]['json']
    assert payload['type']=='URGENT_ORDER' and payload['order']['id']=='URG-TEST'
    assert payload['order']['received']==payload['time']


def test_session_settings_only_change_frontend_defaults(ui_backend):
    page = page_test('settings','settings')
    next(x for x in page.selectbox if x.label=='Méthode par défaut').set_value('ATC')
    next(x for x in page.button if x.label=='Enregistrer les préférences').click().run()
    assert not page.exception
    assert page.session_state['pref_method']=='ATC'
    assert all(method=='GET' for method,_,_ in ui_backend.calls)


def test_order_edit_is_explicitly_unavailable(ui_backend):
    page = page_test('resources','orders')
    assert any('modification reste indisponible' in item.value for item in page.info)
    assert all(method=='GET' for method,_,_ in ui_backend.calls)


def test_sensor_simulation_uses_ingestion_route_and_review_default(ui_backend):
    page = page_test('sensors','sensors')
    next(x for x in page.button if x.label=='Simuler et ingérer les mesures').click().run()
    assert not page.exception,[e.message for e in page.exception]
    payload = next(c for c in ui_backend.calls if c[:2]==('POST','/telemetry/simulate'))[2]['json']
    assert payload['policy_mode']=='REVIEW'
    assert payload['scenario']=='TEMPERATURE_DRIFT'
    assert payload['config']['alpha']==.3


def test_sensor_alert_requires_confirmation_before_event(ui_backend):
    from dashboard.components.telemetry import alert_policy
    import dashboard.pages.sensors as module
    alert = dict(id='sensor-alert',resource_id='M2',reading_id='reading-1',source='SIMULATED',detector='EWMA',
        description='Derive',event_id=None,evidence={'ewma':63.},
        policy={'status':'REVIEW_REQUIRED','reason':'Derive, pas panne certaine','affected_operations':['OP-C01']})
    original=module.api
    module.api=lambda method,path,**kwargs:[alert] if path=='/telemetry/alerts' else original(method,path,**kwargs)
    page=page_test('sensors','sensors')
    next(x for x in page.selectbox if x.label=='Machine à simuler').set_value('M2').run()
    button=next(x for x in page.button if x.label=='Créer l’événement depuis cette alerte')
    assert button.disabled
    next(x for x in page.checkbox if x.label=='Je confirme cette indisponibilité estimée').check().run()
    next(x for x in page.button if x.label=='Créer l’événement depuis cette alerte').click().run()
    assert not page.exception
    assert any(c[:2]==('POST','/telemetry/alerts/sensor-alert/event') for c in ui_backend.calls)


def test_sensor_series_and_control_limits_render(ui_backend):
    from app.schemas.telemetry import SensorSimulation
    from app.services.sensor_simulation import generate_readings
    from app.monitoring.ewma import evaluate
    import dashboard.pages.sensors as module
    request=SensorSimulation(machine_id='M2')
    rows,state=[],None
    for reading in generate_readings(ui_backend.factory,request,50):
        result=evaluate(reading,request.config,state)
        state=result.state
        rows.append({**reading.model_dump(mode='json'),'analysis':result.analysis})
    original=module.api
    module.api=lambda method,path,**kwargs:rows if path=='/telemetry/readings' else original(method,path,**kwargs)
    page=page_test('sensors','sensors')
    next(x for x in page.selectbox if x.label=='Source').set_value('Toutes').run()
    next(x for x in page.selectbox if x.label=='Fenêtre de temps').set_value('Tout').run()
    assert not page.exception,[e.message for e in page.exception]
    assert len(page.dataframe[0].value)==18
    assert len(page.dataframe[0].value.columns)==7
    page.toggle(key='sensor-details').set_value(True).run()
    assert not page.exception
    assert list(page.dataframe[0].value.columns)==[
        'Heure','Machine','Source','Température (°C)','Vibration (mm/s)','Cycle (s)',
        'Accélération X (m/s²)','Accélération Y (m/s²)','Accélération Z (m/s²)',
        'Accélération dynamique (m/s²)','Courant (A)','Pièces terminées','Pièces/min','En marche','Statut']
    assert page.dataframe[0].value['Heure'].tolist()==sorted(
        page.dataframe[0].value['Heure'].tolist(),reverse=True)


def test_sensor_page_requests_readings_for_all_machines_and_sources(ui_backend):
    import dashboard.pages.sensors as sensors
    assert sensors.UI_REFRESH_SECONDS==2
    page=page_test('sensors','sensors')
    assert not page.exception,[e.message for e in page.exception]
    request=next(call for call in ui_backend.calls if call[:2]==('GET','/telemetry/readings'))
    assert request[2]['params']=={'limit':724,'minutes':3}
    alerts=next(call for call in ui_backend.calls if call[:2]==('GET','/telemetry/alerts'))
    assert alerts[2]=={}


def test_sensor_page_selects_generator_when_fallback_activates(ui_backend,monkeypatch):
    import dashboard.pages.sensors as sensors
    original=sensors.api
    def api(method,path,**kwargs):
        result=original(method,path,**kwargs)
        if path=='/health/mqtt':
            result.update(connected=False,fallback_enabled=True,fallback_active=True,started_at='2026-12-20T14:00:00+00:00')
        if path=='/telemetry/readings':
            return [dict(machine_id='M1',source='GENERATOR',timestamp='2026-12-20T14:00:00+00:00',temperature_c=61.19)]
        return result
    monkeypatch.setattr(sensors,'api',api)
    page=page_test('sensors','sensors')
    assert not page.exception,[error.message for error in page.exception]
    assert page.session_state['telemetry-source-filter']=='GENERATOR'


def test_assisted_preview_and_manual_control(ui_backend):
    ui_backend.events[0]['analysis']['revision'] = ui_backend.factory.revision
    page = page_test('planning','expert_replanning')
    assert any('recommandée · ATC' in x.value for x in page.info)
    page.radio(key='rl-mode').set_value('Manuel').run()
    assert not any('recommandée' in x.value for x in page.info)
    page.radio(key='rl-mode').set_value('Assisté par Double DQN').run()
    assert not any(x.key == 'replan-method' for x in page.selectbox)
    next(x for x in page.button if x.label=='Calculer le nouveau planning').click().run()
    assert not page.exception
    assert any(method=='POST' and path.endswith('/replan') and params['json']['mode']=='ASSISTED'
               for method,path,params in ui_backend.calls)


def test_sensor_live_refresh_only_polls_machine_status(ui_backend, monkeypatch):
    import dashboard.pages.sensors as sensors
    original = sensors.api
    def api(method, path, **kwargs):
        data = original(method, path, **kwargs)
        if path == '/telemetry/status':
            data['wokwi_machines'] = [
                dict(alias=m, status='NO_DATA' if m=='M2' else 'NORMAL', age_seconds=8 if m=='M2' else 1,
                     latest=dict(temperature_c=61.19, current_a=7.8)) for m in ('M1','M2','M3','M4')]
        if path == '/health/mqtt':
            data['connected'] = True
        return data
    monkeypatch.setattr(sensors, 'api', api)
    page = page_test('sensors','sensors')
    assert not page.toggle(key='sensor-live').value
    assert len([call for call in ui_backend.calls if call[1]=='/telemetry/status']) == 1
    page.toggle(key='sensor-live').set_value(True).run()
    assert not page.exception
    assert len([call for call in ui_backend.calls if call[1]=='/telemetry/readings']) == 2
    ui_backend.calls.clear()
    fragment = page_test('sensors','_live_machines')
    assert not fragment.exception
    table = fragment.get('html')[0].proto.body
    assert '<th scope="col">M4</th>' in table
    assert '<td>61,19</td><td>—</td><td>61,19</td><td>61,19</td>' in table
    assert [call[1] for call in ui_backend.calls] == ['/telemetry/status','/health/mqtt']


def test_archived_wokwi_filter_uses_simulation_clock_and_preserves_source(ui_backend, monkeypatch):
    import dashboard.pages.sensors as sensors
    original = sensors.api
    def api(method, path, **kwargs):
        if path=='/telemetry/readings':
            return [dict(id=key,source='IMPORTED',machine_id='M1',temperature_c=61.19,
                         timestamp=f'2026-01-05T08:{minute}:00+01:00')
                    for key,minute in [('wokwi-first','01'),('wokwi-last','11'),('manual','12')]]
        return original(method,path,**kwargs)
    monkeypatch.setattr(sensors,'api',api)
    page = page_test('sensors','sensors')
    assert not page.exception
    assert page.selectbox(key='telemetry-source-filter').value == 'WOKWI'
    table = page.dataframe[-1].value
    assert table['Température (°C)'].tolist() == ['61,19']
    assert table['Source'].tolist() == ['IMPORTED']
    page.selectbox(key='telemetry-window-filter').set_value('Tout').run()
    assert len(page.dataframe[-1].value) == 2
    page.selectbox(key='sensor-metric').set_value('Vibration').run()
    assert not page.exception
    assert any('Aucune valeur' in i.value for i in page.info)


def test_generator_table_uses_fresh_samples_and_preserves_missing_counts(ui_backend, monkeypatch):
    from datetime import datetime, timezone
    import dashboard.pages.sensors as sensors
    original = sensors.api
    def api(method, path, **kwargs):
        if path == '/telemetry/readings':
            assert kwargs['params']['limit'] == 32
            return [dict(source='GENERATOR', machine_id=m, temperature_c=60+i,
                         recorded_at=datetime.now(timezone.utc).isoformat(), running=True,
                         pieces_per_min=2., produced_quantity=None)
                    for i,m in enumerate(('M1','M2','M3','M4'))]
        if path == '/telemetry/status':
            return dict(wokwi_machines=[dict(alias=m,machine_id=m) for m in ('M1','M2','M3','M4')])
        return dict(fallback_active=True)
    monkeypatch.setattr(sensors, 'api', api)
    page = page_test('sensors','_live_machines')
    assert not page.exception
    table = page.get('html')[0].proto.body
    assert '<td>60,00</td><td>61,00</td><td>62,00</td><td>63,00</td>' in table
    assert 'Pièces finies</th>' + '<td>—</td>'*4 in table


def test_review_skips_resolved_and_superseded_versions(ui_backend):
    ui_backend.history[-1]["state"] = "SUPERSEDED"
    page = page_test("planning", "validation")
    assert not page.exception
    assert not page.selectbox
    assert not any(b.label == "Confirmer la décision" for b in page.button)
    page = page_test("planning", "reoptimization")
    assert not page.exception
    assert not any(b.label == "Accepter le nouveau planning" for b in page.button)


def test_demo_posts_sensor_stop_without_recalculating(ui_backend):
    ui_backend.current["stale"] = False
    ui_backend.events = []
    page = page_test("planning", "reoptimization")
    assert not page.exception
    next(b for b in page.button if b.label == "Simuler une panne").click().run()
    assert not page.exception
    calls = [(path, kw["json"]) for method, path, kw in ui_backend.calls if method == "POST"]
    assert len(calls) == 1
    path, request = calls[0]
    assert path == "/telemetry/simulate"
    assert request["policy_mode"] == "AUTO_STOP" and request["scenario"] == "STOP"
    minute = request["start_time"] + request["count"] // 2
    assert not any(b.resource_id == request["machine_id"] and b.start <= minute < b.end
                   for b in ui_backend.factory.blocks)


def test_new_decision_requires_confirmation(ui_backend):
    page = page_test("planning", "reoptimization")
    assert not page.exception
    assert next(b for b in page.button if b.label == "Accepter le nouveau planning").disabled
    page.checkbox[0].check().run()
    next(b for b in page.button if b.label == "Accepter le nouveau planning").click().run()
    assert not page.exception
    assert any(path.endswith("/accept") for method, path, _ in ui_backend.calls if method == "POST")


def test_settings_tools_render(ui_backend):
    page = page_test("settings", "settings")
    for name in page.selectbox[0].options:
        page.selectbox[0].select(name).run()
        assert not page.exception, name
    assert not any(method == "POST" for method, _, _ in ui_backend.calls)


@pytest.mark.parametrize("failure", [None, {"state": "FAILED"}])
def test_initial_plan_uses_edd_after_solver_failure(ui_backend, monkeypatch, failure):
    ui_backend.events = []
    ui_backend.current = None
    def solve(method, path, **kwargs):
        if path == "/schedules/generate" and kwargs["json"]["method"] == "CP-SAT":
            return failure
        return ui_backend.api(method, path, **kwargs)
    monkeypatch.setattr("dashboard.pages.planning.api", solve)
    page = page_test("planning", "initial_planning")
    next(b for b in page.button if b.label == "Générer le planning").click().run()
    assert not page.exception
    assert page.session_state["initial_result"]["plan"]["method"] == "EDD"
    assert any(b.label == "Accepter ce planning" for b in page.button)


def test_dashboard_opens_only_current_proposals(ui_backend):
    page = page_test("overview", "overview")
    assert any(b.label == "Voir le nouveau planning" for b in page.button)
    ui_backend.history[1]["basis_revision"] -= 1
    page.run()
    assert not any(b.label == "Voir le nouveau planning" for b in page.button)


def test_live_cards_status_and_selection(ui_backend, monkeypatch):
    import dashboard.pages.monitoring as module
    original = module.api
    failed = False

    def api(method, path, **kwargs):
        data = original(method, path, **kwargs)
        if path == "/telemetry/live":
            data["machines"][0].update(age=1, status="DOWN" if failed else "NORMAL",
                                       sample={"temperature_c": 65, "vibration_mm_s": 2, "current_a": 11})
            if failed:
                data["alerts"] = [dict(id="stop", resource_id="M1", type="SENSOR_STOP", event_id="incident")]
        return data

    monkeypatch.setattr(module, "api", api)
    page = page_test("monitoring", "live")
    assert not page.exception
    assert any(":green-badge[Normal]" in item.value for item in page.markdown)
    assert len(page.success) == 1 and len(page.get("plotly_chart")) == 3
    failed = True
    page.selectbox(key="live-machine").set_value("M2").run()
    assert any(":red-badge[En panne]" in item.value for item in page.markdown)
    assert sum(b.label == "Replanifier" for b in page.button) == 1
    failed = False
    page.run()
    assert page.selectbox(key="live-machine").value == "M2"
    assert any(":green-badge[Normal]" in item.value for item in page.markdown)
    assert not any(b.label == "Replanifier" for b in page.button)
    assert not any(path == "/telemetry/readings" for _, path, _ in ui_backend.calls)


def test_history_uses_one_day_for_every_section(ui_backend,monkeypatch):
    from datetime import date
    import dashboard.pages.history as history
    original = history.api
    def history_api(method,path,**kwargs):
        data = original(method,path,**kwargs)
        if path == "/history/day" and kwargs["params"]["day"] == "2001-01-01":
            data.update(versions=[],events=[])
        return data
    monkeypatch.setattr(history,"api",history_api)
    page = page_test("history","history_exports")
    assert len(page.date_input) == 1 and not page.exception
    assert len(page.tabs) == 6
    page.date_input[0].set_value(date(2001,1,1)).run()
    assert not page.exception and not page.dataframe
    assert any("Aucune donnée" in i.value for i in page.info)
    assert ui_backend.calls[-1][2]["params"]["day"] == "2001-01-01"


def test_no_acceptance_after_both_solvers_fail(ui_backend, monkeypatch):
    calls = []
    def solve(method, path, **kwargs):
        if path == "/schedules/generate":
            calls.append(kwargs["json"]["method"])
            return {"state":"FAILED", "plan":{"status":"INFEASIBLE"}}
        return ui_backend.api(method,path,**kwargs)
    monkeypatch.setattr("dashboard.pages.planning.api",solve)
    page = page_test("planning","initial_planning")
    next(b for b in page.button if b.label == "Générer un nouveau planning").click().run()
    assert not page.exception and page.error
    assert calls == ["CP-SAT", "EDD"]
    assert not any(b.label == "Accepter ce planning" for b in page.button)


@pytest.mark.parametrize("empty", ["orders", "machines"])
def test_planning_guides_to_resources(ui_backend,empty,monkeypatch):
    ui_backend.current = None
    def api(method,path,**kwargs):
        data = ui_backend.api(method,path,**kwargs)
        if path == "/twin":
            data[empty] = []
        return data
    monkeypatch.setattr("dashboard.pages.planning.api",api)
    page = page_test("planning","initial_planning")
    assert not page.exception and page.warning
    assert any(b.label == "Ordres et ressources" for b in page.button)


def test_history_operator_columns(ui_backend, monkeypatch):
    original = ui_backend.api

    def with_samples(method, path, **kwargs):
        data = original(method, path, **kwargs)
        if path == "/history/day":
            assert kwargs["params"]["newest"]
            data["readings"] = [dict(instant="2026-12-24T10:00:00", machine_id="M1",
                                     running=value, source="WOKWI", fault_label="normal") for value in (True, False)]
            data["counts"]["readings"] = 2
        return data

    monkeypatch.setattr("dashboard.pages.history.api", with_samples)
    page = page_test("history", "history_exports")
    assert not page.exception
    frame = page.dataframe[0].value
    assert list(frame.columns) == ["Heure","Machine","Température (°C)","Vibration (mm/s)",
        "Accélération X (m/s²)","Accélération Y (m/s²)","Accélération Z (m/s²)",
        "Courant (A)","Temps de cycle (s)","Production (pièces/min)","En marche"]
    assert frame["En marche"].tolist() == ["Oui", "Non"]


def test_operator_vocabulary(ui_backend):
    import re
    banned = re.compile(r"\b(?:références?|versions?|révisions?|plan [AB]|Double DQN|DQN|PPO|RL|agents?|"
                        r"modèles?|EWMA|makespan|CP-SAT|EDD|ATC|MQTT|payload|faisabilité|repli|fallback|sources?)\b", re.I)
    for module, name in [("overview","overview"), ("resources","catalog"), ("planning","initial_planning"),
                         ("monitoring","live"), ("planning","reoptimization"), ("history","history_exports")]:
        page = page_test(module,name)
        assert not page.exception
        for node in page:
            if node.type == "expander" and node.label == "Détails techniques":
                continue
            if node.type == "dataframe":
                if "Méthode" in node.value.columns and name == "reoptimization":
                    continue
                text = node.value.to_string()
            elif node.type in ("title","subheader","caption","markdown","info","warning","error","success","header"):
                text = re.sub("<[^>]+>", "", node.value)
            elif node.type in ("button","checkbox","selectbox","radio","metric","tab","expander","number_input","download_button"):
                text = node.label + " " + str(getattr(node.proto,"help",""))
            else:
                continue
            assert not banned.search(text), (name,text[:150])
        if name == "reoptimization":
            assert sum(b.label == "Accepter le nouveau planning" for b in page.button) == 1
