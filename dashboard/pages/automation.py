"""Read-only live telemetry fragment, stable planning and decision controls."""
from datetime import datetime, timedelta
import streamlit as st
from dashboard.components.client import api
from dashboard.components.charts import gantt

STATES = {'MONITORING':'Surveillance', 'QUEUED':'Calcul en attente', 'RUNNING':'Optimisation',
          'PROPOSED':'Décision attendue', 'EXHAUSTED':'Aucune autre solution trouvée',
          'NO_SOLUTION':'Aucun planning valide trouvé', 'ERROR':'Erreur de calcul',
          'LIMIT':'Limite des tentatives atteinte'}
COLORS = {'NORMAL':'🟢', 'DOWN':'🔴', 'WARNING':'🟠', 'NO_DATA':'⚪'}


def key(data):
    return (data['status'], (data['version'] or {}).get('id'), data['applied'], data['attempt'])


@st.fragment(run_every='2s')
def live(snapshot):
    report = api('GET', '/automation/live')
    if tuple(report['key']) != snapshot:
        st.rerun()
    st.caption(('MQTT connecté' if report['connected'] else 'MQTT déconnecté') +
               '  ·  Wokwi uniquement  ·  Gris après expiration des mesures')
    stale = report.get("stale_machines")
    if stale:
        st.warning("Horloge suspendue · flux absent : " + ", ".join(stale) +
                   ". Reprise automatique à réception des quatre flux.")
    if "minute" in report:
        units = report["estimated_units"].values()
        produced = sum(u["produced"] for u in units)
        remaining = sum(u["remaining"] for u in units)
        status = "En attente de validation" if report["paused"] else "Production terminée" if not remaining else "Planning appliqué"
        st.caption(f"Minute {report['minute']} · {status} · Estimation selon le planning : {produced} pièces produites, {remaining} restantes")
    for col, m in zip(st.columns(4), report['machines']):
        reading = m['latest'] or {}
        with col.container(border=True):
            state = m['status']
            st.markdown(f"**{m['machine_id']}**  {COLORS[state]} {state}")
            def metric(field, unit):
                v = reading.get(field)
                return '—' if v is None else f'{v:.2f} {unit}'
            st.metric('Température', metric('temperature_c', '°C'))
            st.write('Vibration · '+metric('vibration_mm_s', 'mm/s'))
            st.write('Courant · '+metric('current_a', 'A'))
            st.write('Cycle · '+metric('cycle_time_s', 's'))
            st.write('Cadence · '+metric('pieces_per_min', 'p/min'))
            with st.expander('Accélération XYZ'):
                for axis in 'xyz':
                    st.write(axis.upper()+' · '+metric('acceleration_'+axis+'_m_s2', 'm/s²'))
            st.caption('Dernière mesure il y a %.0f s' % m['age_seconds']
                       if reading else 'Aucune mesure reçue')
    if not any(m['status'] != 'NO_DATA' for m in report['machines']):
        st.info('Aucun relevé récent. Gardez le simulateur Wokwi visible dans une fenêtre séparée. Les valeurs affichées sont les dernières enregistrées.')
    for alert in report['alerts']:
        show = st.error if alert['severity']=='CRITICAL' else st.warning
        show(f"{alert['resource_id']} · {alert['severity']} · {alert['description']}")


def proposal(data):
    version = data['version']
    vid = version['id']
    advice = version['configuration']['rl']
    if adjustment := advice.get("adjustment"):
        label = "Reprise confirmée" if adjustment["reason"] == "RESTART" else "Arrêt prolongé"
        st.info(f"{label} · fin d’indisponibilité révisée de la minute {adjustment['old_end']} à {adjustment['new_end']}.")
    observed = advice.get('workshop', {})
    down = [machine for machine in ('M1','M2','M3','M4') if observed.get('down_'+machine)]
    if down:
        st.write('Indisponibilités du planning · '+', '.join(down))
    if advice.get('rolling'):
        st.caption('Décision au-delà des quatre incidents évalués en simulation.')
    agent = advice.get('dqn')
    if agent:
        with st.expander("Valeurs estimées par le Double DQN"):
            st.dataframe([{"Méthode": m, "Valeur Q": q} for m, q in agent["scores"].items()],
                         hide_index=True, width="stretch")
            st.caption("Ces estimations guident la recherche. Le choix final compare les plannings réalisables.")
        st.caption(f"Double DQN · {agent['version']} · recommandation initiale {agent['method']}")
    else:
        st.warning(advice.get('fallback'))
    st.success(version['plan']['explanation'][-1])
    metrics = version['kpis']
    for col, (name, value) in zip(st.columns(4), [
        ('Méthode retenue', version['plan']['method']), ('Fin (min)', metrics['makespan']),
        ('Retard total (min)', metrics['total_tardiness']), ('Stabilité', f"{metrics['stability']:.1%}")]):
        col.metric(name, value)
    with st.expander('Comparaison des méthodes'):
        rows = []
        for item in advice['comparison']['attempts']:
            k = item['kpis'] or {}
            rows.append({'Méthode':item['method'], 'Statut':item['status'], 'Score':item['score'],
                         'Fin':k.get('makespan'), 'Retard total':k.get('total_tardiness'),
                         'Retard pondéré':k.get('weighted_tardiness'), 'Stabilité':k.get('stability'),
                         'Utilisation':k.get('available_utilization'), 'Risque':k.get('risk')})
        st.dataframe(rows, hide_index=True, width='stretch')
        st.caption('Le score maximal combine retards, fin, stabilité, livraisons, utilisation et sensibilité à cinq minutes de retard.')
    gantt(version, data['origin'], now=data['now'], blocks=data['blocks'], key='auto-'+vid)
    origin = datetime.fromisoformat(data['origin'])
    def stamp(t):
        return (origin+timedelta(minutes=t)).strftime('%d/%m %H:%M')
    changed = {x['operation_id']:x['before'] for x in data['changes']}
    rows = []
    for task in version['plan']['tasks']:
        op = task['operation_id']
        late = task['order_id'] in metrics['late_ids']
        if op in changed or late:
            old = changed.get(op) or {}
            rows.append({'Commande':task['order_id'], 'Opération':op,
                         'Avant':old.get('machine_id', '—'), 'Après':task['machine_id'],
                         'Début':stamp(task['start']), 'Fin':stamp(task['end']),
                         'Modifiée':op in changed, 'En retard':late})
    if rows:
        st.dataframe(rows, hide_index=True, width='stretch')
    st.caption('Seule votre acceptation remplace la référence appliquée.')
    comment = st.text_input('Motif ou commentaire facultatif', key='note-'+vid, max_chars=2000)
    a,b = st.columns(2)
    yes = a.button('Accepter et appliquer', type='primary', key='accept-'+vid)
    no = b.button('Rejeter et recalculer', key='reject-'+vid)
    if yes or no:
        action = 'accept' if yes else 'reject'
        api('POST', f'/schedules/{vid}/{action}', json={'comment':comment})
        st.rerun()


def automation():
    st.title('Pilotage automatique')
    data = api('GET', '/automation')
    live(key(data))
    status = data['status']
    st.subheader('Moteur RL · '+STATES.get(status, status))
    st.caption(f"Référence {(data['applied'] or 'Aucune')[:8]}")
    if data['version']:
        st.caption(f"Tentative {data['attempt']}")
        proposal(data)
    elif status in ('NO_SOLUTION','EXHAUSTED','ERROR','LIMIT'):
        st.error('Aucun changement appliqué. Examiner les contraintes, les ressources et le journal avant une nouvelle révision.')
    elif status in ('QUEUED','RUNNING'):
        st.info('Comparaison en cours sur la dernière révision de l’usine.')
    if data['history']:
        with st.expander('Historique des propositions automatiques'):
            st.dataframe(data['history'], hide_index=True, width='stretch')
