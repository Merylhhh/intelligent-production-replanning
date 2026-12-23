"""Planning, comparaison et validation : appels aux contrats backend existants."""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from dashboard.components.client import api
from dashboard.components.charts import gantt,kpi_cards,style_figure,utilization_chart
from dashboard.components.design import page_header,panel,empty_state,label,flash,COLORS,MACHINE_COLORS,workflow_link,workflow_next,metric_card,section_title
from dashboard.components.presentation import version_name,change_rows,mean_utilization


def recommendation_card(event, twin, advice, mode):
    agent = advice.get('dqn')
    payload = event['payload']
    affected = set(event['analysis'].get('affected_operations', []))
    orders = sorted({op['order_id'] for op in twin['operations'] if op['id'] in affected})
    st.markdown('**Double DQN · aide à la décision**')
    st.write(f"{label(payload['type'])} · {payload.get('resource_id') or 'Commande'} · "
             f"minute {payload['time']} · durée estimée {payload.get('duration', 0)} min")
    st.write(f"Commandes touchées ({len(orders)}) · {', '.join(orders) or 'Aucune'}")
    if agent:
        st.info('Méthode recommandée · ' + agent['method'])
        st.caption(f"{agent['version']} · meilleur score estimé de la décision · " +
                   ' / '.join(f'{k} {v:.2f}' for k,v in agent['scores'].items()))
        st.caption('Scores appris en simulation. Le gain réel reste à vérifier.')
    elif mode == 'ASSISTED':
        st.warning('Double DQN indisponible ou hors périmètre. Repli sur CP-SAT.')
    else:
        st.caption('Double DQN indisponible ou hors périmètre. Choix manuel.')
    st.caption('Aperçu avant calcul · aucune modification du planning appliqué.')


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


def request_from_session(prefix: str) -> dict:
    method = st.session_state.get(prefix + 'method', st.session_state.get('pref_method', 'EDD'))
    seconds = st.session_state.get(prefix + 'seconds', st.session_state.get('pref_seconds', 10.0))
    defaults = {'tardiness': 100, 'makespan': 1, 'movement': 2, 'reassignment': 50}
    weights = {name: st.session_state.get(prefix + name, st.session_state.get('pref_' + name, value))
               for name, value in defaults.items()}
    return dict(method=method, seconds=seconds, weights=weights)


def initial_planning() -> None:
    history = api('GET', '/schedules/history')
    twin = api('GET', '/twin')
    generated = page_header('Planning de production', 'Construisez une proposition r\u00e9alisable, puis choisissez la version \u00e0 appliquer.',
                            action_label='G\u00e9n\u00e9rer une proposition', action_icon=':material/calendar_month:',
                            action_key='header-generate-planning')
    if generated:
        with st.spinner('Calcul du planning et v\u00e9rification des contraintes\u2026'):
            remember_proposal(api('POST', '/schedules/generate', json=request_from_session('initial-')))
        history = api('GET', '/schedules/history')

    proposals = sum(version['state'] == 'PROPOSED' for version in history)
    accepted = sum(version['state'] == 'ACCEPTED' for version in history)
    summary = [('Versions', len(history), '\u25c8', 'Historique des calculs'),
               ('\u00c0 examiner', proposals, '\u25c8', 'Propositions en attente'),
               ('Accept\u00e9es', accepted, '\u25c8', 'D\u00e9cisions enregistr\u00e9es'),
               ('M\u00e9thode par d\u00e9faut', st.session_state.get('pref_method', 'EDD'), '\u25c8', 'Pr\u00e9f\u00e9rence de session')]
    columns = st.columns(4)
    for col, args in zip(columns, summary):
        with col:
            metric_card(*args)
    with panel():
        st.subheader('R\u00e9glages du calcul')
        solver_controls('initial-')
    if not history:
        empty_state('Aucun planning pour le moment.', 'G\u00e9n\u00e9rez votre premi\u00e8re proposition avec le bouton en haut de page.')
        return
    default = st.session_state.get('proposal', history[-1]['id'])
    index = next((i for i, version in enumerate(history) if version['id'] == default), len(history) - 1)
    selected = st.selectbox('Version \u00e0 visualiser', history, index=index, format_func=version_name, key='planning-version')
    st.caption(f"Calcul : {label(selected['plan']['status'])} \u00b7 version {selected['id']} \u00b7 {label(selected['state'])}")
    kpi_cards(selected.get('kpis', {}))
    with panel():
        gantt(selected, twin['origin'], now=twin['now'], blocks=twin.get('blocks'), key='planning-gantt')
    if selected['state'] == 'PROPOSED':
        st.info('Cette version reste une proposition. Examinez-la dans Validation et KPI.')
    workflow_next('Planning de production')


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
    rl = selected.get('configuration', {}).get('rl')
    if selected.get("configuration", {}).get("role"):
        cfg = selected["configuration"]
        st.info(("Recommandée · " if cfg["recommended"] else "Autre solution · ") + cfg["method"])
        st.caption(cfg["justification"])
        if cfg.get("fallback"):
            st.warning(cfg["fallback"])
    elif rl:
        comparison = rl.get('comparison')
        if comparison:
            st.subheader('Comparaison automatique sur la même référence')
            rows = []
            for attempt in comparison['attempts']:
                k = attempt['kpis'] or {}
                rows.append({'Méthode':attempt['method'], 'Statut':attempt['status'],
                             'Retard pondéré':k.get('weighted_tardiness'), 'Fin (min)':k.get('makespan'),
                             'Stabilité (%)':round(100*k['stability'],1) if k else None,
                             'À l’heure (%)':round(100*k['on_time_delivery'],1) if k else None,
                             'Score':attempt['score']})
            st.dataframe(rows, hide_index=True, width='stretch')
            winner = comparison['winner'] or 'Aucune solution valide'
            st.write(f"**Sélection · {winner}** · {comparison['total_solver_seconds']:.2f} s de calcul")
            st.caption('Score maximal parmi les plans valides. Coût = retard pondéré + 0,1 × fin + 10 × (1 − stabilité). Score = −coût.')
        with st.expander('RL expérimental · décision après calcul'):
            st.write('Décision · ' + label(selected['state']))
            dqn = rl.get('dqn')
            ppo = rl.get('ppo')
            manual, tabular, neural, actor = st.columns(4)
            manual.metric('Méthode exécutée', rl['selected_method'])
            tabular.metric('RL tabulaire', rl['method'] or 'Indisponible')
            neural.metric('Double DQN', dqn['method'] if dqn else 'Indisponible')
            actor.metric('PPO', ppo['method'] if ppo else 'Indisponible')
            if rl.get('mode') == 'ASSISTED':
                if rl.get('fallback'):
                    st.warning('Repli sur CP-SAT · ' + rl['fallback'])
                else:
                    st.caption('Avis initial du DQN comparé à CP-SAT. FQI et PPO en observation.')
            else:
                st.caption('Méthode choisie par le planificateur. Les agents restent en observation.')
            if rl.get('window') == 2:
                st.caption(f"Décision {rl['stage']} sur 4 · Modèles entraînés après deux perturbations.")
            st.write('RL tabulaire · ' + rl['reason'])
            if rl.get('scores'):
                st.caption(f"Décision {rl['stage']} · {rl['support']} observations par méthode · {rl['version']}")
            if dqn:
                st.caption('Double DQN · ' + dqn['version'])
            if dqn or rl.get('scores'):
                methods = ('EDD', 'ATC', 'CP-SAT')
                scores = [{'Méthode': name} for name in methods]
                for model, column in [(rl, 'Q tabulaire'), (dqn, 'Q Double DQN')]:
                    if model and model.get('scores'):
                        for row in scores:
                            row[column] = round(model['scores'][row['Méthode']], 2)
                st.dataframe(scores, hide_index=True, width='stretch')
                st.caption('Comparer les méthodes dans chaque colonne. Un score plus élevé est préférable. Ces estimations proviennent de journées synthétiques.')
            if ppo:
                st.caption('PPO · ' + ppo['version'] + ' · Probabilités de sélection, sans garantie de succès.')
                st.write(' · '.join(f'{m} {p:.1%}' for m, p in ppo['probabilities'].items()))
    with st.expander('Explications du calcul et configuration'):
        for text in selected['plan'].get('explanation',[]):
            st.write(text)
        if selected.get('configuration'):
            st.json(selected['configuration'])
    with panel():
        st.subheader('Décision du planificateur')
        st.caption('Une acceptation revalide les contraintes côté serveur. Un rejet ne remplace jamais la référence.')
        comment = st.text_area('Commentaire de décision',key=key+'-comment',height=80,max_chars=2000)
        proposed = (selected['state']=='PROPOSED' and selected['plan']['status'] in ('OPTIMAL', 'FEASIBLE')
                    and selected['basis_revision'] == twin['revision']
                    and selected.get('parent_id') == (current['id'] if current else None))
        decision = st.radio('Décision', ['Accepter et appliquer', 'Rejeter la proposition'], horizontal=True,
                            key=key+'-decision', disabled=not proposed)
        confirmed = st.checkbox(f"Je confirme : {decision.lower()} cette version", key=key+'-decision-confirm', disabled=not proposed)
        a,b = st.columns(2)
        if a.button('Confirmer la décision',type='primary',icon=':material/check_circle:',disabled=not proposed or not confirmed,key=key+'-accept',width='stretch'):
            if decision == 'Accepter et appliquer':
                api('POST',f"/schedules/{selected['id']}/accept",json={'comment':comment})
                flash('Planning accepté et appliqué. La décision est enregistrée dans l’historique.')
            else:
                api('POST',f"/schedules/{selected['id']}/reject",json={'comment':comment})
                flash('Proposition rejetée. La référence appliquée est conservée.')
            st.rerun()
        b.caption('La confirmation explicite est requise avant toute décision serveur.')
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
    history = api('GET', '/schedules/history')
    current = api('GET', '/schedules/current', optional=True)
    twin = api('GET', '/twin')
    refresh = page_header('Validation et KPI', 'Comparez la r\u00e9f\u00e9rence et les propositions avant d\u2019engager la production.',
                          action_label='Actualiser', action_icon=':material/refresh:', action_key='refresh-validation')
    if refresh:
        st.rerun()
    summary = [('Versions', len(history), '\u25c8', 'Calculs enregistr\u00e9s'),
               ('\u00c0 examiner', sum(v['state'] == 'PROPOSED' for v in history), '\u25c8', 'D\u00e9cision requise'),
               ('Accept\u00e9es', sum(v['state'] == 'ACCEPTED' for v in history), '\u25c8', 'Historique'),
               ('R\u00e9f\u00e9rence', 'Oui' if current else 'Non', '\u25c8', 'Planning appliqu\u00e9')]
    columns = st.columns(4)
    for col, args in zip(columns, summary):
        with col:
            metric_card(*args)
    if not history:
        empty_state('Aucune proposition \u00c0 examiner.', 'Commencez par g\u00e9n\u00e9rer un planning.')
        workflow_link('planning', 'Aller au planning de production', icon=':material/calendar_month:')
        return
    default = st.session_state.get('proposal', history[-1]['id'])
    index = next((i for i, version in enumerate(history) if version['id'] == default), len(history) - 1)
    selected = st.selectbox('Version \u00c0 examiner', history, index=index, format_func=version_name, key='validation-version')
    decision_panel(selected, current, twin, 'validation')
    if selected['state'] in {'ACCEPTED', 'REJECTED'}:
        workflow_next('Validation et KPI')


@st.fragment(run_every=4)
def watch_replanning(revision, applied_id, offers):
    twin = api("GET", "/twin")
    if (revision, applied_id) != (twin["revision"], twin.get("applied_version_id")):
        st.rerun()
    if twin.get("return_offers", []) != offers:
        st.rerun()


def incident_review(event, versions, current, twin):
    report = event["analysis"]["replanning"]
    payload = event["payload"]
    st.subheader(f"{label(payload['type'])} · {payload['resource_id']}")
    st.caption(f"Minute {payload['time']} · Opérations touchées · " + (", ".join(report["affected"]) or "Aucune"))
    if report["fallback"]:
        st.warning(report["fallback"])
    if report.get("dqn_method"):
        st.caption(f"Double DQN · choix {report['dqn_method']} · modèle {report['model_version']}")
    st.caption("Calculs · " + " / ".join(f"{k} · {label(v)}" for k, v in report["attempts"].items()))
    choices = [versions[k] for k in report["proposals"] if k in versions]
    if not choices:
        st.error(report["justification"])
        return
    names = {"ASSISTED": "Mode assisté", "REFERENCE": "Référence", "FALLBACK": "Secours"}
    def title(v):
        cfg = v["configuration"]
        star = " · Recommandée" if cfg["recommended"] else ""
        return f"{names[cfg['role']]} · {v['plan']['method']} · {label(v['state'])}{star}"

    def metrics(name, k):
        return {"Planning": name, "Retard total (min)": k["total_delay"],
                "Ordres en retard": k["late_orders"], "Fin (min)": k["makespan"],
                "Changements": k["changed_operations"]}

    st.info(f"Recommandation · {report['recommended_method']}. {report['justification']}")
    st.dataframe([metrics("Avant la panne", report["before"])] +
                 [metrics(title(v), v["kpis"]) for v in choices], hide_index=True, width="stretch")
    if len(choices) == 2 and choices[0]["plan"]["method"] == choices[1]["plan"]["method"]:
        st.caption("Le mode assisté a retenu CP-SAT. Le calcul de référence est réutilisé.")
    choices.sort(key=lambda v: v["state"] not in ("PROPOSED", "ACCEPTED"))
    selected = st.radio("Planning à examiner", choices, format_func=title,
                        key="incident-choice-"+event["id"])
    parent = versions[report["parent_id"]]
    for col, plan, heading in zip(st.columns(2), (parent, selected), ("Ancien planning", "Nouveau planning")):
        with col, panel():
            st.subheader(heading)
            gantt(plan, twin["origin"], now=twin["now"], blocks=twin.get("blocks"),
                  key="incident-"+plan["id"], show_table=False)
    changes = api("GET", "/schedules/compare", params={"before_id": parent["id"], "after_id": selected["id"]})
    if changes["changes"]:
        with st.expander("Opérations modifiées"):
            st.dataframe(change_rows(changes["changes"]), hide_index=True, width="stretch")
    cfg = selected["configuration"]
    if (current and current["id"] == selected["id"] and cfg.get("automatic_accept")
            and not cfg.get("outcome") and not current.get("stale")):
        if st.button("Annuler", key="undo-"+selected["id"]):
            api("POST", f"/schedules/{selected['id']}/undo")
            flash("Application annulée. La panne reste enregistrée.")
            st.rerun()
    if selected["state"] != "PROPOSED":
        return
    if (not current or current["id"] != parent["id"] or selected["basis_revision"] != twin["revision"]
            or selected["plan"]["status"] not in ("FEASIBLE", "OPTIMAL")):
        st.warning("Cette proposition ne peut plus être appliquée.")
        return
    for col, action, text in zip(st.columns(2), ("accept", "reject"), ("Accepter ce planning", "Rejeter cette proposition")):
        if col.button(text, key=action+selected["id"], type="primary" if action == "accept" else "secondary"):
            api("POST", f"/schedules/{selected['id']}/{action}", json={"comment": text})
            flash("Planning appliqué." if action == "accept" else "Proposition rejetée.")
            st.rerun()


def reoptimization() -> None:
    twin = api('GET', '/twin')
    current = api('GET', '/schedules/current', optional=True)
    history = api('GET', '/schedules/history')
    events = api("GET", "/events")
    pending = [e for e in events if e["status"] == "ANALYZED" and "replanning" not in e["analysis"]
               and e["analysis"].get("revision", twin["revision"]) == twin["revision"]]
    automatic = sorted((e for e in events if e["analysis"].get("replanning")),
                       key=lambda e: e["analysis"]["revision"], reverse=True)
    offers = twin.get("return_offers", [])
    watch_replanning(twin["revision"], twin.get("applied_version_id"), offers)
    calculate = page_header('Replanification intelligente', 'Analysez la perturbation et comparez les sc\u00e9narios avant d\u00e9cision.',
                            action_label='Calculer le nouveau planning' if pending else None,
                            action_icon=':material/autorenew:', action_key='header-replan')
    for e in events:
        if e["id"] in offers:
            machine = e["payload"]["resource_id"]
            st.info(f"{machine} est revenue en service. Le planning actuel reste en place.")
            if st.button(f"Recalculer avec {machine}", key="return-"+e["id"]):
                api("POST", f"/events/{e['id']}/return")
                st.rerun()
    if automatic:
        incident = st.selectbox("Panne ou reprise", automatic, key="auto-"+automatic[0]["id"],
            format_func=lambda e: f"{e['payload']['resource_id']} · {label(e['payload']['type'])} · {e['created_at'][:19]} · {e['id'][:8]}")
        incident_review(incident, {v["id"]: v for v in history}, current, twin)
        if not pending:
            return
    if not pending:
        empty_state('Aucun \u00c9v\u00e9nement en attente.', 'D\u00e9clarez ou examinez une perturbation avant de replanifier.')
        workflow_link('monitoring', 'Ouvrir la surveillance', icon=':material/monitor_heart:')
        return
    remembered = st.session_state.get('event')
    event_index = next((i for i, item in enumerate(pending) if item['id'] == remembered), 0)
    event = st.selectbox('\u00c9v\u00e9nement \u00e0 traiter', pending, index=event_index,
                         format_func=lambda e: f"{label(e['payload']['type'])} \u00b7 t={e['payload']['time']} min \u00b7 {e['id'][:8]}",
                         key='reoptimization-event')
    st.session_state['event'] = event['id']
    analysis = event.get('analysis', {})
    impacted = analysis.get('affected_operations', [])
    summary = [('Op\u00e9rations touch\u00e9es', len(impacted), '\u25c8', 'Selon l\u2019analyse de l\u2019\u00e9v\u00e9nement'),
               ('Instant', f"{event['payload']['time']} min", '\u25c8', 'Horloge de simulation'),
               ('Indisponibilit\u00e9', f"{event['payload'].get('duration', 0)} min", '!', 'Dur\u00e9e d\u00e9clar\u00e9e'),
               ('Propositions', sum(v.get('event_id') == event['id'] for v in history), '\u25c8', 'Pour cet \u00c9v\u00e9nement')]
    columns = st.columns(4)
    for col, args in zip(columns, summary):
        with col:
            metric_card(*args)
    with panel():
        section_title('Analyse de la perturbation')
        st.write(analysis.get('reason', 'Analyse en attente.'))
        if analysis.get('origin') == 'SENSOR_POLICY':
            st.info('\u00c9v\u00e9nement issu des mesures ' + analysis.get('source', '') + ' \u00b7 ' + analysis.get('policy_reason', ''))
            st.caption(analysis.get('assumption', ''))
        st.caption('Op\u00e9rations concern\u00e9es : ' + (', '.join(impacted) if impacted else 'aucune op\u00e9ration directement touch\u00e9e'))
    with panel():
        section_title('R\u00e9glages de calcul')
        modes = {'Observation': 'OBSERVATION', 'Manuel': 'MANUAL', 'Assisté par Double DQN': 'ASSISTED'}
        mode = modes[st.radio('Mode de décision', list(modes), horizontal=True, key='rl-mode')]
        if mode != 'MANUAL' and analysis.get('revision') == twin.get('revision'):
            advice = api('GET', f"/events/{event['id']}/recommendation")
            recommendation_card(event, twin, advice, mode)
        if mode == 'ASSISTED':
            st.info('Le choix du DQN est comparé à CP-SAT. Une seule proposition reste à valider.')
        request = solver_controls('replan-', choose_method=mode != 'ASSISTED')
        request['mode'] = mode
    if calculate:
        with st.spinner('Replanification avec pr\u00e9servation du pass\u00e9\u2026'):
            result = api('POST', f"/events/{event['id']}/replan", json=request)
        remember_proposal(result)
        history = api('GET', '/schedules/history')
    proposals = [version for version in history if version.get('event_id') == event['id']]
    if proposals:
        default = st.session_state.get('proposal', proposals[-1]['id'])
        index = next((i for i, version in enumerate(proposals) if version['id'] == default), len(proposals) - 1)
        selected = st.selectbox('Proposition associ\u00e9e', proposals, index=index, format_func=version_name, key='replan-version')
        decision_panel(selected, current, twin, 'replan')
        if selected['state'] in {'ACCEPTED', 'REJECTED'}:
            workflow_next('Replanification intelligente')
    elif current:
        with panel():
            section_title('R\u00e9f\u00e9rence avant replanification')
            gantt(current, twin['origin'], now=twin['now'], blocks=twin.get('blocks'), key='replan-reference')


def algorithms() -> None:
    compare = page_header('Comparaison des algorithmes', 'Comparez les m\u00e9thodes sur une m\u00eame r\u00e9vision et une m\u00eame r\u00e9f\u00e9rence.',
                          action_label='Lancer la comparaison', action_icon=':material/compare_arrows:',
                          action_key='header-compare')
    results = st.session_state.get('algorithm_results', [])
    summary = [('M\u00e9thodes', 3, '\u25c8', 'EDD \u00b7 ATC \u00b7 CP-SAT'),
               ('Compar\u00e9es', len(results), '\u25c8', 'R\u00e9sultats de session'),
               ('R\u00e9vision', results[0]['basis_revision'] if results else '\u2014', '\u25c8', 'P\u00e9rim\u00e8tre compar\u00e9'),
               ('Propositions', len(results), '\u25c8', 'Aucune application automatique')]
    columns = st.columns(4)
    for col, args in zip(columns, summary):
        with col:
            metric_card(*args)
    with panel():
        methods = st.multiselect('M\u00e9thodes \u00e0 comparer', ['EDD', 'ATC', 'CP-SAT'], default=['EDD', 'ATC'])
        request = solver_controls('comparison-', choose_method=False)
        st.caption('Les r\u00e9sultats restent des propositions. Aucun planning n\u2019est appliqu\u00e9 automatiquement.')
        if compare:
            if len(methods) < 2:
                st.warning('S\u00e9lectionnez au moins deux m\u00e9thodes pour comparer.')
            else:
                results = []
                progress = st.progress(0, text='Calcul des m\u00e9thodes s\u00e9lectionn\u00e9es\u2026')
                for i, method in enumerate(methods):
                    result = api('POST', '/schedules/generate', json={**request, 'method': method})
                    results.append(result)
                    progress.progress((i + 1) / len(methods), text=f'{method} \u00b7 {label(result["plan"]["status"])}')
                st.session_state['algorithm_results'] = results
    results = st.session_state.get('algorithm_results', [])
    if not results:
        empty_state('Votre comparaison appara\u00eetra ici.', 'Choisissez les m\u00e9thodes, puis lancez le calcul depuis le bouton en haut de page.')
        return
    if len({(result['basis_revision'], result.get('parent_id')) for result in results}) != 1:
        st.error('L\u2019\u00e9tat de l\u2019usine a chang\u00e9 entre les calculs. Relancez la comparaison pour obtenir un p\u00e9rim\u00e8tre identique.')
        return
    chosen_id = st.session_state.get('proposal')
    chosen_index = next((i for i, result in enumerate(results) if result['id'] == chosen_id), len(results) - 1)
    chosen = st.selectbox('Proposition \u00c0 examiner ensuite', results, index=chosen_index,
                          format_func=version_name, key='algorithm-selection')
    st.session_state['proposal'] = chosen['id']
    rows = []
    for result in results:
        kpis = result.get('kpis', {})
        utilization = mean_utilization(kpis)
        rows.append({'M\u00e9thode': result['plan']['method'], 'Statut': label(result['plan']['status']),
                     'Makespan (min)': kpis.get('makespan'), 'Retard pond\u00e9r\u00e9 (min)': kpis.get('weighted_tardiness'),
                     'Ordres en retard': kpis.get('late_orders'),
                     'Utilisation (%)': utilization * 100 if utilization is not None else None,
                     'Calcul (s)': result['plan'].get('computation_seconds'), 'Version': result['id'][:8]})
    frame = pd.DataFrame(rows)
    st.caption(f"R\u00e9vision compar\u00e9e : {results[0]['basis_revision']} \u00b7 Les heuristiques ne prouvent pas l\u2019optimalit\u00e9.")
    st.dataframe(frame, hide_index=True, width='stretch')
    usable = frame[frame['Makespan (min)'].notna()]
    a, b = st.columns(2)
    for col, metric in [(a, 'Makespan (min)'), (b, 'Retard pond\u00e9r\u00e9 (min)')]:
        with col, panel():
            st.subheader(metric)
            if not usable.empty:
                figure = go.Figure(go.Bar(x=usable['M\u00e9thode'], y=usable[metric], marker_color=MACHINE_COLORS,
                                          text=usable[metric], textposition='outside'))
                st.plotly_chart(style_figure(figure), width='stretch', key='algorithm-' + metric)
            else:
                empty_state('Aucune solution exploitable dans cette comparaison.')
    st.caption('Le retard affich\u00e9 est pond\u00e9r\u00e9 par les priorit\u00e9s, conform\u00e9ment au KPI renvoy\u00e9 par le backend.')
    workflow_next('Comparaison des algorithmes')
