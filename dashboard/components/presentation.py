"""Transformations d'affichage uniquement : aucun KPI metier ni etat persiste modifie."""
import pandas as pd
from dashboard.components.design import COLORS, label

HIGH_PRIORITY_THRESHOLD = 8


def priority_display(value: int) -> str:
    level = "Élevée" if value >= HIGH_PRIORITY_THRESHOLD else "Standard"
    return f"{level} · {value}/10"


def version_name(version: dict) -> str:
    return f"{version['id'][:8]} · {version['plan']['method']} · {label(version['state'])}"


def machine_state(machine: dict, tasks: list[dict], now: int) -> tuple[str, str]:
    current = next((t for t in tasks if t['machine_id'] == machine['id'] and t['start'] < now < t['end']),None)
    state = machine.get('state','AVAILABLE')
    if state == 'AVAILABLE' and current:
        state = 'BUSY'
    return state, current['operation_id'] if current else '—'


def event_rows(events: list[dict]) -> list[dict]:
    return [dict(Heure=e.get("instant",e.get("created_at")), Archivé=bool(e.get("archived_at")), Événement=label(e['payload']['type']),Ressource=e['payload'].get('resource_id') or 'Ordre client',
                 Instant=e['payload']['time'],Durée=e['payload'].get('duration',0),
                 Statut=label(e['status']),Retour=e.get('closed_at') or '—',Identifiant=e['id'],
                 Origine={'SENSOR_POLICY':'Détection de mesures','SENSOR_RETURN':'Retour confirmé'}.get(e.get('analysis',{}).get('origin'),'Déclaration manuelle'),
                 Source=e.get('analysis',{}).get('source','Saisie utilisateur')) for e in reversed(events)]


def change_rows(changes: list[dict]) -> list[dict]:
    rows = []
    for change in changes:
        before,after = change.get('before') or {}, change.get('after') or {}
        rows.append({'Opération':change['operation_id'],'Ordre':after.get('order_id',before.get('order_id','—')),
                     'Machine avant':before.get('machine_id','—'),'Machine après':after.get('machine_id','—'),
                     'Début avant':before.get('start'),'Début après':after.get('start'),
                     'Fin avant':before.get('end'),'Fin après':after.get('end')})
    return rows


def order_rows(orders: list[dict], current: dict | None) -> list[dict]:
    tasks = {t['order_id']: t for t in current['plan']['tasks']} if current else {}
    rows = []
    for order in orders:
        task = tasks.get(order['id'])
        rows.append({
            'Ordre': order['id'], 'Produit': order['product_id'],
            'Quantit\u00e9': order['quantity'], 'Priorit\u00e9': order['priority'],
            'R\u00e9ception (min)': order['received'], '\u00c9ch\u00e9ance (min)': order['deadline'],
            'Statut': label(order['status']), 'Machine': task['machine_id'] if task else '\u2014',
            'Retard pr\u00e9vu (min)': max(0, task['end'] - order['deadline']) if task else None,
        })
    return rows


def filter_rows(rows: list[dict], search: str) -> pd.DataFrame:
    needle = search.strip().casefold()
    return pd.DataFrame([row for row in rows if not needle or any(needle in str(v).casefold() for v in row.values())])


def task_segments(tasks: list[dict], now: int) -> list[dict]:
    """Decouper setup, travail et pauses en conservant la chronologie du backend."""
    rows: list[dict] = []
    for task in tasks:
        pauses = sorted(task.get('pauses',[]), key=lambda p:p['start'])
        working, cursor = [], task['start']
        for pause in pauses:
            if cursor < pause['start']:
                working.append((cursor,pause['start']))
            cursor = pause['end']
        if cursor < task['end']:
            working.append((cursor,task['end']))
        state = 'COMPLETED' if task['end'] <= now else 'IN_PROGRESS' if task['start'] < now < task['end'] else 'PENDING'
        base = {**task,'status':state}
        setup_left = task.get('setup',0)
        for start,end in working:
            setup = min(setup_left,end-start)
            if setup:
                rows.append({**base,'segment_start':start,'segment_end':start+setup,'phase':'Configuration'})
                setup_left -= setup
            if start+setup < end:
                rows.append({**base,'segment_start':start+setup,'segment_end':end,'phase':'Production'})
        for pause in pauses:
            rows.append({**base,'segment_start':pause['start'],'segment_end':pause['end'],'phase':'Pause'})
    return rows


def mean_utilization(kpis: dict) -> float | None:
    values = list(kpis.get('utilization',{}).values())
    return sum(values)/len(values) if values else None


def styled_statuses(frame: pd.DataFrame, *columns: str):
    """Couleurs semantiques des statuts, sans HTML issu des donnees utilisateur."""
    def style(value: str) -> str:
        if value in {'En panne','Indisponible','Critique','Échec du calcul','Irréalisable','Modèle invalide'}:
            return f"color:{COLORS['red']};background-color:{COLORS['error_bg']};font-weight:700"
        if value in {'Disponible','Terminée','Acceptée','Traité','Réalisable','Optimalité prouvée'}:
            return f"color:{COLORS['green']};background-color:{COLORS['success_bg']};font-weight:700"
        if value in {'En cours','À examiner','Analysé','Attention'}:
            return f"color:{COLORS['orange']};background-color:{COLORS['warning_bg']};font-weight:700"
        if isinstance(value, str) and value.startswith("Élevée"):
            return f"color:{COLORS['purple']};background-color:{COLORS['priority_bg']};font-weight:750"
        if isinstance(value, str) and value.startswith("Standard"):
            return f"color:{COLORS['muted']};background-color:{COLORS['neutral_bg']};font-weight:650"
        return f"color:{COLORS['muted']};background-color:{COLORS['neutral_bg']};font-weight:650"
    subset = [column for column in columns if column in frame]
    return frame.style.map(style,subset=subset) if subset else frame
