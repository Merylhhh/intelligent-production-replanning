"""Planning, comparaison et validation : appels aux contrats backend existants."""
from datetime import datetime, timedelta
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
        for col,(name,title,default_value) in zip(columns,[('tardiness','Retard pondéré',100),('makespan','Fin de production',1),
                                            ('movement','Déplacement temporel',2),('reassignment','Réaffectation',50)]):
            weights[name] = col.number_input(title,min_value=0,max_value=1000000,
                value=st.session_state.get('pref_'+name,default_value),key=key+name)
    return dict(method=method,seconds=seconds,weights=weights)


def remember_proposal(result: dict) -> None:
    if not result:
        st.error("Le calcul a dépassé le délai. Réessayez avec une autre méthode.")
        return
    st.session_state['proposal'] = result['id']
    if result['state']=='FAILED':
        st.error(f"Aucun planning applicable : {label(result['plan']['status'])}. La référence précédente est conservée.")
    else:
        st.success('Proposition calculée. Examinez les écarts avant de l’accepter ou de la rejeter.',icon=':material/check_circle:')
    for explanation in result['plan'].get('explanation',[]):
        st.caption(explanation)


def planning_request():
    defaults = {"tardiness": 100, "makespan": 1, "movement": 2, "reassignment": 50}
    return dict(method=st.session_state.get("pref_method", "CP-SAT"),
                seconds=st.session_state.get("pref_seconds", 5.0),
                weights={k: st.session_state.get("pref_"+k, v) for k, v in defaults.items()})


def generate_plan(path):
    request = planning_request()
    result = api("POST", path, json=request)
    if request["method"] == "CP-SAT" and (not result or result["state"] == "FAILED"
            or result["plan"]["status"] not in ("FEASIBLE", "OPTIMAL")):
        result = api("POST", path, json={**request, "method": "EDD"})
        if result:
            result["used_fallback"] = True
    return result


def indicators(version, twin):
    tasks = version["plan"]["tasks"]
    deadlines = {order["id"]: order["deadline"] for order in twin["orders"]}
    delays = [max(0, t["end"] - deadlines[t["order_id"]]) for t in tasks]
    return {"Retard total (min)": sum(delays), "Ordres en retard": sum(d > 0 for d in delays),
            "Fin de production (min)": max((t["end"] for t in tasks), default=0),
            "Opérations": len(tasks)}


def planning_result(version, twin, *, applied=False):
    plan = version["plan"]
    st.subheader("Planning appliqué actuellement" if applied else "Planning proposé")
    if applied and twin.get("applied_plan_stale"):
        st.caption(f"{plan['method']} · À vérifier après la perturbation")
    else:
        st.caption(f"{plan['method']} · Réalisable" + (" · Solution optimale" if plan["status"] == "OPTIMAL" else ""))
    gantt(version, twin["origin"], now=twin["now"], blocks=twin["blocks"],
          key="applied-gantt" if applied else "initial-gantt", show_table=False)
    for col, (name, value) in zip(st.columns(4), indicators(version, twin).items()):
        with col:
            metric_card(name, value)


def initial_planning() -> None:
    from dashboard.components.design import workflow_switch
    from dashboard.pages.settings import preferences

    page_header("Planning", "Générez le planning de départ de la production, vérifiez-le, puis acceptez-le.")
    twin = api("GET", "/twin")
    current = api("GET", "/schedules/current", optional=True)
    if not current or twin.get("applied_plan_stale"):
        if any(e["status"] == "ANALYZED" for e in api("GET", "/events")):
            left, right = st.columns([3, 1], vertical_alignment="center")
            left.info("Une perturbation est en attente. Vous pouvez générer un planning ici.")
            if right.button("Aller à Replanification", width="stretch"):
                workflow_switch("reoptimization")
    if current:
        planning_result(current, twin, applied=True)

    unavailable = {m["id"] for m in twin["machines"] if m["state"] == "DOWN"}
    for machine in sorted(unavailable):
        st.info(f"{machine} est indisponible : ce planning l'évite pour les nouvelles opérations.")
    if current and any(t["machine_id"] in unavailable and t["start"] < twin["now"] < t["end"]
                       for t in current["plan"]["tasks"]):
        st.caption("Les opérations déjà commencées restent en pause jusqu’à la reprise prévue.")
    available = any(m["state"] == "AVAILABLE" and any(w["end"] > twin["now"] for w in m["calendar"])
                    for m in twin["machines"])
    if not twin["orders"] or not available:
        if not twin["orders"]:
            st.warning("Aucun ordre à planifier. Ajoutez ou importez des ordres de production.")
        if not available:
            st.warning("Aucune machine disponible. Vérifiez les pannes et les horaires de production.")
        if st.button("Ordres et ressources"):
            workflow_switch("resources")
        return

    selected = st.session_state.get("initial_result")
    if selected and selected.get("state") != "FAILED" and not is_open(selected, current, twin):
        st.session_state.pop("initial_result", None)
        selected = None
        st.warning("La situation a changé. Relancez le calcul pour obtenir un planning à jour.")
    ready = selected and selected.get("state") == "PROPOSED"
    def calculate():
        with st.spinner("Calcul et vérification du planning…"):
            result = generate_plan("/schedules/generate")
            st.session_state["initial_result"] = result or {"state": "FAILED"}
        st.rerun()

    if not ready:
        title = "Générer un nouveau planning" if current else "Générer le planning"
        if st.button(title, type="primary", width="stretch"):
            calculate()
    with st.expander("Réglages avancés"):
        preferences(planning_only=True)
    if not selected:
        return
    if not ready:
        plan = selected.get("plan", {})
        cause = {"INFEASIBLE": "Les contraintes ne permettent pas de terminer les ordres.",
                 "MODEL_INVALID": "La vérification des contraintes a échoué.",
                 "UNKNOWN": "Aucune solution trouvée dans le délai ou les créneaux disponibles."}
        st.error(cause.get(plan.get("status"), "Le moteur de calcul n’a pas répondu.") +
                 " Vérifiez les compatibilités et les horaires ou changez de méthode dans Réglages avancés.")
        if plan.get("explanation"):
            with st.expander("Détail du calcul"):
                st.write(plan["explanation"])
        return
    if selected.get("used_fallback"):
        st.info("CP-SAT n’a pas abouti dans le délai ou n’a pas trouvé de solution. EDD a pris le relais.")
    planning_result(selected, twin)
    if current:
        st.warning("Cette action remplace le planning de référence.")
    confirmed = st.checkbox("Je confirme l’application de ce planning.", key="initial-confirm-"+selected["id"])
    accept, retry = st.columns(2)
    if accept.button("Accepter ce planning", type="primary", disabled=not confirmed,
                     key="accept-"+selected["id"], width="stretch"):
        api("POST", f"/schedules/{selected['id']}/accept", json={"comment": "Planning de référence accepté"})
        st.session_state.pop("initial_result", None)
        flash("Planning accepté et enregistré dans l’historique.")
        st.rerun()
    if retry.button("Régénérer", width="stretch"):
        calculate()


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
    simulation(selected, twin, key)


def simulation(selected, twin, key):
    with st.expander("Vérifier par simulation"):
        st.caption("SimPy rejoue les opérations sans modifier le planning.")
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
    refresh = page_header('Validation détaillée', 'Comparez la r\u00e9f\u00e9rence et les propositions avant d\u2019engager la production.',
                          action_label='Actualiser', action_icon=':material/refresh:', action_key='refresh-validation')
    if refresh:
        st.rerun()
    history = [v for v in history if is_open(v, current, twin)]
    if not history:
        empty_state('Aucune proposition \u00c0 examiner.', 'Commencez par g\u00e9n\u00e9rer un planning.')
        workflow_link('planning', 'Aller au planning de production', icon=':material/calendar_month:')
        return
    default = st.session_state.get('proposal', history[-1]['id'])
    index = next((i for i, version in enumerate(history) if version['id'] == default), len(history) - 1)
    selected = st.selectbox('Version \u00c0 examiner', history, index=index, format_func=version_name, key='validation-version')
    decision_panel(selected, current, twin, 'validation')
    if selected['state'] in {'ACCEPTED', 'REJECTED'}:
        workflow_next('Validation détaillée')


@st.fragment(run_every=4)
def watch_replanning(revision, applied_id, offers):
    twin = api("GET", "/twin")
    if (revision, applied_id) != (twin["revision"], twin.get("applied_version_id")):
        st.rerun()
    if twin.get("return_offers", []) != offers:
        st.rerun()


def is_open(version, current, twin):
    return (version["state"] == "PROPOSED"
            and version["plan"]["status"] in ("FEASIBLE", "OPTIMAL")
            and version["basis_revision"] == twin["revision"]
            and version.get("parent_id") == (current["id"] if current else None))


def compare_version(current, selected, twin):
    key = selected["id"]
    changes = api("GET", "/schedules/compare",
                  params={"before_id": current["id"], "after_id": key})["changes"]
    moved = {c["operation_id"] for c in changes}
    method = selected["plan"]["method"]
    st.caption(f"Méthode retenue · {method}. Les opérations déplacées sont entourées de violet.")
    for col, version, heading in zip(st.columns(2), (current, selected), ("Avant", "Après")):
        with col, panel():
            st.subheader(heading)
            st.caption("Planning appliqué" if version is current else "Nouveau planning proposé")
            gantt(version, twin["origin"], now=twin["now"], blocks=twin["blocks"],
                  key=key+heading, show_table=False, moved=moved)
    if changes:
        with st.expander("Opérations déplacées"):
            st.dataframe(change_rows(changes), hide_index=True, width="stretch")
    before, after = indicators(current, twin), indicators(selected, twin)
    before.pop("Opérations")
    before["Changements"] = 0
    after["Changements"] = len(changes)
    for col, (name, value) in zip(st.columns(4), before.items()):
        diff = after[name] - value
        col.metric(name, f"{value} → {after[name]}", delta=f"{diff:+d}" if diff else "Identique",
                   delta_color="inverse" if diff else "off")
    simulation(selected, twin, key)
    confirmed = st.checkbox("Je confirme le remplacement du planning appliqué.", key="confirm-"+key)
    left, right = st.columns(2)
    if left.button("Accepter le nouveau planning", type="primary", disabled=not confirmed,
                   key="accept-"+key, width="stretch"):
        api("POST", f"/schedules/{key}/accept", json={"comment": "Proposition acceptée"})
        flash("Nouveau planning appliqué.")
        st.rerun()
    if right.button("Rejeter", key="reject-"+key, width="stretch"):
        with st.spinner("Recherche d’une autre solution réalisable…"):
            result = api("POST", f"/schedules/{key}/reject-and-replan", json={"comment": "Proposition rejetée"})
        if result["proposal"]:
            st.session_state["retry-focus"] = result["proposal"]["id"]
            flash(result["message"])
        st.rerun()


def demo(twin, current):
    if not current:
        st.info("Acceptez d’abord un planning initial.")
        workflow_link("planning", "Ouvrir le planning")
        return
    streams = {s["machine_id"]: s for s in api("GET", "/telemetry/status").get("streams", [])
               if s["source"] == "SIMULATED"}
    tasks = []
    for task in current["plan"]["tasks"]:
        machine = task["machine_id"]
        stream = streams.get(machine, {})
        config = stream.get("config", {})
        # The STOP scenario sends a healthy first half, then an interruption.
        onset = max(9, config.get("warmup", 5) + 1)
        start = twin["now"]
        if stream.get("last_timestamp"):
            last = datetime.fromisoformat(stream["last_timestamp"]) - datetime.fromisoformat(twin["origin"])
            start = max(start, int(last.total_seconds() // 60) + 1)
        minute = max(task["start"], start + onset)
        for block in sorted((b for b in twin["blocks"] if b["resource_type"] == "machine"
                             and b["resource_id"] == machine), key=lambda b: b["start"]):
            if block["start"] <= minute < block["end"]:
                minute = block["end"]
        if minute < task["end"] and minute + onset <= twin["horizon"] + 1:
            tasks.append((minute, machine, onset))

    if not tasks:
        st.caption("Aucune opération à venir pour la démonstration.")
        return
    minute, machine, onset = min(tasks)
    when = datetime.fromisoformat(twin["origin"]) + timedelta(minutes=minute)
    st.caption(f"La démonstration enregistre un arrêt sur {machine} à {when:%H:%M} dans cette usine.")
    if st.button("Simuler une panne", type="primary", help=f"Enregistre un arrêt simulé sur {machine}."):
        with st.spinner("Détection et calcul en cours…"):
            result = api("POST", "/telemetry/simulate", json=dict(machine_id=machine, scenario="STOP",
                         policy_mode="AUTO_STOP", count=2 * onset, start_time=minute-onset,
                         config=streams.get(machine, {}).get("config", {})))
        if any(a.get("event_id") for a in result["alerts"]):
            st.rerun()
        st.warning("La simulation n’a pas créé de panne confirmée. Vérifiez les alertes dans Surveillance.")


def reoptimization():
    page_header("Replanification", "Comparez les plannings et choisissez celui à appliquer.")
    twin = api("GET", "/twin")
    current = api("GET", "/schedules/current", optional=True)
    offers = twin.get("return_offers", [])
    watch_replanning(twin["revision"], twin.get("applied_version_id"), offers)
    events = api("GET", "/events") if offers or twin.get("applied_plan_stale") else []
    for event in events:
        if event["id"] in offers:
            machine = event["payload"]["resource_id"]
            st.info(f"{machine} est revenue en service. Vous pouvez mettre le planning à jour.")
            if st.button(f"Recalculer avec {machine}", key="return-"+event["id"]):
                api("POST", f"/events/{event['id']}/return")
                st.rerun()
    if current and current["configuration"].get("automatic_accept") and not current.get("stale"):
        st.success("La proposition recommandée a été appliquée automatiquement.")
        if not current["configuration"].get("outcome") and st.button("Annuler"):
            api("POST", f"/schedules/{current['id']}/undo")
            st.rerun()
    event = next((e for e in reversed(events) if e["status"] == "ANALYZED"
                  and e["analysis"].get("revision", twin["revision"]) == twin["revision"]), None)
    if not event or not current:
        if current and not twin.get("applied_plan_stale"):
            st.success("Aucune panne à traiter. Le planning appliqué est à jour.")
        elif current:
            st.warning("Le planning doit être actualisé.")
        if not current or not twin.get("applied_plan_stale"):
            demo(twin, current)
        return
    payload, analysis = event["payload"], event["analysis"]
    report = analysis.get("replanning", {})
    when = datetime.fromisoformat(twin["origin"]) + timedelta(minutes=payload["time"])
    count = len(report.get("affected", analysis.get("affected_operations", [])))
    title = (f"Machine {payload['resource_id']} en panne depuis {when:%H:%M}"
             if payload["type"] == "MACHINE_DOWN" else f"{label(payload['type'])} · {when:%H:%M}")
    st.subheader(title + ". " + ("1 opération touchée." if count == 1 else f"{count} opérations touchées."))
    st.caption("Heure de production · " + when.strftime("%d/%m/%Y"))
    if report.get("dqn_method"):
        st.caption(f"Choix de l’IA · {report['dqn_method']}. Le mode assisté conserve la meilleure solution après comparaison avec CP-SAT.")
    if report.get("fallback"):
        st.warning(report["fallback"])
    if analysis.get("retry_error"):
        st.warning(analysis["retry_error"])
    attempts = [v for v in api("GET", "/schedules/history") if v.get("event_id") == event["id"]]
    if any(v["state"] == "REJECTED" for v in attempts):
        with st.expander("Propositions successives"):
            st.dataframe([{"Version": v["id"][:8], "Heure": v["created_at"], "Méthode": v["plan"]["method"],
                           "Statut": "En attente" if v["state"] == "PROPOSED" else label(v["state"])}
                          for v in attempts], hide_index=True)
    versions = [v for v in attempts if is_open(v, current, twin)]
    latest = {}
    for v in versions:
        cfg = v["configuration"]
        role = cfg.get("role") or ("ASSISTED" if cfg.get("mode") == "ASSISTED" and
                                   not cfg.get("rl", {}).get("fallback") else v["plan"]["method"])
        latest[v["id"] if role == "ALTERNATIVE" else role] = v
    if not report:
        for version in versions:
            reason = version["configuration"].get("rl", {}).get("fallback")
            if reason:
                st.warning(reason)
                break
    if not latest:
        if analysis.get("retry_error"):
            return
        st.warning(report.get("justification") if report and not report["proposals"]
                   else "Aucune proposition ouverte. Consultez l’historique ou le calcul en mode expert.")
        return
    choices = sorted(latest.items(), key=lambda item: item[0] != "ASSISTED")
    recommended = next((v for _, v in choices if v["configuration"].get("recommended")), None)
    if recommended:
        st.info(f"Recommandation · {recommended['plan']['method']}. {recommended['configuration']['justification']}")
    elif not report:
        def score(item):
            values = indicators(item[1], twin)
            return (*list(values.values())[:3], item[1]["kpis"]["changed_operations"])
        recommended = min(choices, key=score)[1]
        st.info(f"Recommandation · {recommended['plan']['method']}. Priorité au retard, puis à la fin de production et aux changements.")
    titles = [(f"Proposition {v['configuration']['retry']} · {v['plan']['method']}" if v["configuration"].get("role") == "ALTERNATIVE"
               else "Assisté par l'IA (Double DQN)" if role == "ASSISTED" else v["plan"]["method"])
              + (" · Recommandée" if v is recommended else "") for role, v in choices]
    default = next((name for name in titles if "Recommandée" in name), titles[0])
    focus = st.session_state.get("retry-focus")
    default = next((name for name, (_, v) in zip(titles, choices) if v["id"] == focus), default)
    for tab, (_, version) in zip(st.tabs(titles, default=default), choices):
        with tab:
            st.caption("En attente de votre décision · " + version["id"][:8])
            compare_version(current, version, twin)


def expert_replanning() -> None:
    twin = api("GET", "/twin")
    watch_replanning(twin["revision"], twin.get("applied_version_id"), twin.get("return_offers", []))
    events = api("GET", "/events")
    current = api('GET', '/schedules/current', optional=True)
    history = api('GET', '/schedules/history')
    pending = [event for event in events if event['status'] == 'ANALYZED'
               and event["analysis"].get("revision", twin["revision"]) == twin["revision"]
               and "replanning" not in event["analysis"]]
    calculate = page_header("Calcul après incident", "Choisissez une méthode pour recalculer une proposition.",
                            action_label="Calculer le nouveau planning" if pending else None,
                            action_key="header-replan")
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
    proposals = [version for version in history if version.get('event_id') == event['id'] and is_open(version, current, twin)]
    if proposals:
        default = st.session_state.get('proposal', proposals[-1]['id'])
        index = next((i for i, version in enumerate(proposals) if version['id'] == default), len(proposals) - 1)
        selected = st.selectbox('Proposition associ\u00e9e', proposals, index=index, format_func=version_name, key='replan-version')
        decision_panel(selected, current, twin, 'replan-'+selected['id'])
        if selected['state'] in {'ACCEPTED', 'REJECTED'}:
            workflow_next('Replanification')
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
                    if not result:
                        st.warning(f'{method} indisponible.')
                        continue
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
                     'Fin de production (min)': kpis.get('makespan'), 'Retard pond\u00e9r\u00e9 (min)': kpis.get('weighted_tardiness'),
                     'Ordres en retard': kpis.get('late_orders'),
                     'Utilisation (%)': utilization * 100 if utilization is not None else None,
                     'Calcul (s)': result['plan'].get('computation_seconds'), 'Version': result['id'][:8]})
    frame = pd.DataFrame(rows)
    st.caption(f"R\u00e9vision compar\u00e9e : {results[0]['basis_revision']} \u00b7 Les heuristiques ne prouvent pas l\u2019optimalit\u00e9.")
    st.dataframe(frame, hide_index=True, width='stretch')
    usable = frame[frame['Fin de production (min)'].notna()]
    a, b = st.columns(2)
    for col, metric in [(a, 'Fin de production (min)'), (b, 'Retard pond\u00e9r\u00e9 (min)')]:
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
