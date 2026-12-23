"""Préparation : machines, moules et ordres."""
import csv
import io

import pandas as pd
import streamlit as st

from dashboard.components.client import api
from dashboard.components.design import (
    empty_state, label, metric_card, page_header, panel, resource_heading, section_title,
    workflow_next,
)
from dashboard.components.presentation import (
    HIGH_PRIORITY_THRESHOLD, filter_rows, machine_state, order_rows, priority_display,
    styled_statuses,
)


def machines(*, embedded=False) -> None:
    twin = api('GET', '/twin')
    current = api('GET', '/schedules/current', optional=True)
    tasks = current['plan']['tasks'] if current else []
    kpis = current.get('kpis', {}) if current else {}
    if not embedded and page_header('Machines', 'Disponibilité et charge des ressources de production.',
                   action_label='Actualiser', action_icon=':material/refresh:', action_key='refresh-machines'):
        st.rerun()

    values = [
        ('Total', len(twin['machines']), '▦', 'Machines déclarées'),
        ('Disponibles', sum(m['state'] == 'AVAILABLE' for m in twin['machines']), '✓', 'État actuel'),
        ('En panne', sum(m['state'] == 'DOWN' for m in twin['machines']), '!', 'État actuel'),
        ('Utilisation moyenne', f"{sum(kpis.get('utilization', {}).values()) / len(kpis['utilization']):.0%}" if kpis.get('utilization') else '—', '◴', 'Planning actif'),
    ]
    columns = st.columns(4)
    for col, args in zip(columns, values):
        with col:
            metric_card(*args)
    a, b = st.columns([3, 1])
    search = a.text_input('Rechercher une machine', placeholder='Identifiant ou nom', key='machine-search')
    state_filter = b.selectbox('État', ['Tous', 'Disponible', 'Occupée', 'En panne', 'Maintenance'])
    filtered = []
    for machine in twin['machines']:
        state, operation = machine_state(machine, tasks, twin['now'])
        if search.casefold() not in f"{machine['id']} {machine['name']}".casefold():
            continue
        if state_filter != 'Tous' and label(state) != state_filter:
            continue
        filtered.append((machine, state, operation))
    if not filtered:
        empty_state('Aucune machine ne correspond aux filtres.')
    for offset in range(0, len(filtered), 2):
        columns = st.columns(2)
        for column, (machine, state, operation) in zip(columns, filtered[offset:offset + 2]):
            with column, panel():
                resource_heading(machine['id'], machine['name'], state)
                utilization = kpis.get('utilization', {}).get(machine['id'])
                if utilization is not None:
                    st.progress(min(1., max(0., utilization)), text=f'{utilization:.0%} d’utilisation')
                else:
                    st.caption('Utilisation disponible après acceptation d’un planning.')
                st.write(f'**Opération en cours**  {operation}')
                stop = kpis.get('downtime', {}).get(machine['id'])
                st.caption(f"Arrêt cumulé du planning actif : {stop if stop is not None else '—'} min · Capacité : {machine['capacity']} unités")
                with st.expander('Calendrier et caractéristiques'):
                    st.caption(f"Coefficient de vitesse : {machine['speed']}")
                    st.dataframe(pd.DataFrame([{'Début (min)': w['start'], 'Fin (min)': w['end']} for w in machine['calendar']]),
                                 hide_index=True, width='stretch')
    st.caption('L’état occupé est déduit du planning. ')
    workflow_next('Machines')


def molds(*, embedded=False) -> None:
    molds = api('GET', '/molds')
    current = api('GET', '/schedules/current', optional=True)
    if not embedded and page_header('Moules', 'Compatibilités, quantités et affectations au planning actif.',
                   action_label='Actualiser', action_icon=':material/refresh:', action_key='refresh-molds'):
        st.rerun()
    available = sum(m['state'] == 'AVAILABLE' for m in molds)
    values = [
        ('Total', len(molds), '◇', 'Moules enregistrés'),
        ('Disponibles', available, '✓', 'État actuel'),
        ('Indisponibles', len(molds) - available, '!', 'État actuel'),
        ('Exemplaires', sum(m['quantity'] for m in molds), '▤', 'Quantité déclarée'),
    ]
    columns = st.columns(4)
    for col, args in zip(columns, values):
        with col:
            metric_card(*args)
    a, b = st.columns([3, 1])
    search = a.text_input('Rechercher un moule', placeholder='Moule, produit ou machine')
    state = b.selectbox('Disponibilité', ['Toutes', 'Disponible', 'Indisponible'])
    rows = [{'Moule': m['id'], 'Nom': m['name'], 'État': label(m['state']), 'Exemplaires': m['quantity'],
             'Machines compatibles': ', '.join(m['machines']), 'Produits compatibles': ', '.join(m['products'])}
            for m in molds if state == 'Toutes' or label(m['state']) == state]
    frame = filter_rows(rows, search)
    with panel():
        section_title('Catalogue des moules')
        if frame.empty:
            empty_state('Aucun moule ne correspond aux filtres.')
        else:
            st.dataframe(styled_statuses(frame, 'État'), hide_index=True, width='stretch')
    with panel():
        section_title('Affectations machine / moule')
        if current:
            st.dataframe(pd.DataFrame([{'Ordre': t['order_id'], 'Moule': t['mold_id'], 'Machine': t['machine_id'],
                                        'Début (min)': t['start'], 'Fin (min)': t['end']}
                                       for t in current['plan']['tasks']]), hide_index=True, width='stretch')
        else:
            empty_state('Aucune affectation appliquée.')
    workflow_next('Moules')


def csv_import() -> None:
    st.caption('CSV UTF-8, colonnes exactes, 2 Mo maximum. Les ordres sont vérifiés avant leur ajout.')
    example = 'id,product_id,quantity,received,deadline,priority\nCSV-03,P1,40,120,450,5\n'
    st.download_button('Télécharger un exemple CSV', example.encode('utf-8-sig'), 'modele-ordres.csv', 'text/csv')
    uploaded = st.file_uploader('Fichier de commandes', type=['csv'])
    confirmed = st.checkbox('Je confirme l’import des commandes de ce fichier',
                            key='confirm-orders-csv', disabled=uploaded is None)
    if st.button('Confirmer et importer les commandes', type='primary',
                  disabled=uploaded is None or not confirmed, icon=':material/upload_file:'):
        result = api('POST', '/orders/import', files={'file': (uploaded.name, uploaded.getvalue(), 'text/csv')})
        st.session_state['orders-imported'] = True
        from dashboard.components.design import flash
        flash(f"Import terminé : {result['orders']} ordres enregistrés. Générez une proposition à jour.")
        st.rerun()


def orders(*, embedded=False) -> None:
    orders = api('GET', '/orders')
    products = api('GET', '/products')
    twin = api('GET', '/twin')
    current = api('GET', '/schedules/current', optional=True)
    if not embedded and page_header('Ordres de production', 'Suivez les engagements clients et préparez les prochains lots.',
                   action_label='Ajouter un ordre', action_icon=':material/add:', action_key='header-add-order'):
        st.session_state['orders-section'] = 'Ajouter un ordre'
        st.rerun()

    rows = order_rows(orders, current)
    late_orders = sum(row['Retard prévu (min)'] is not None and row['Retard prévu (min)'] > 0 for row in rows)
    late_value = late_orders if current else '—'
    high_priority = sum(order['priority'] >= HIGH_PRIORITY_THRESHOLD for order in orders)
    summary = [
        ('Total', len(orders), '▤', 'Ordres enregistrés'),
        ('En cours', sum(order['status'] == 'IN_PROGRESS' for order in orders), '↻', 'Statut actuel'),
        ('En retard', late_value, '⌛', 'D’après le planning actif' if current else 'Aucun planning actif'),
        ('Priorité élevée', high_priority, '!', f'Seuil : ≥ {HIGH_PRIORITY_THRESHOLD}/10'),
    ]
    columns = st.columns(4)
    for col, args in zip(columns, summary):
        with col:
            metric_card(*args)

    views = ['Tous les ordres', 'Ajouter un ordre', 'Import CSV', 'Produits']
    if st.session_state.pop('orders-imported', False):
        st.session_state['orders-section'] = 'Tous les ordres'
    selected_view = st.radio('Vue des ordres', views, horizontal=True, key='orders-section',
                             label_visibility='collapsed')
    if selected_view == 'Tous les ordres':
        a, b, c = st.columns([2, 1, 1])
        search = a.text_input('Rechercher', placeholder='Ordre, produit ou machine')
        state = b.selectbox('Statut', ['Tous', 'À planifier', 'En cours', 'Terminée'])
        priority = c.selectbox('Priorité', ['Toutes'] + sorted({o['priority'] for o in orders}, reverse=True))
        filtered_rows = [row for row in rows
                         if (state == 'Tous' or row['Statut'] == state)
                         and (priority == 'Toutes' or row['Priorité'] == priority)]
        frame = filter_rows(filtered_rows, search)
        display_frame = frame.copy()
        if not display_frame.empty:
            display_frame['Priorité'] = display_frame['Priorité'].map(priority_display)
        st.caption(f'{len(frame)} ordre(s) affiché(s) · retards estimés selon le planning actif')
        if frame.empty:
            empty_state('Aucun ordre ne correspond aux filtres.')
        else:
            st.dataframe(styled_statuses(display_frame, 'Statut', 'Priorité'), hide_index=True, width='stretch',
                         column_config={'Retard prévu (min)': st.column_config.NumberColumn(format='%d min')})
        if not embedded:
            with st.expander('Modification des ordres existants'):
                st.info('La modification reste indisponible dans l’API actuelle ; les ordres existants sont en lecture seule.')
    elif selected_view == 'Ajouter un ordre':
        with panel():
            st.caption('Ajoutez un seul ordre. Vérifiez la quantité et la date de livraison.')
            with st.form('add-order'):
                a, b = st.columns(2)
                identifier = a.text_input('Identifiant unique', placeholder='OP-CLIENT-013')
                product = b.selectbox('Produit', [p['id'] for p in products])
                quantity = a.number_input('Quantité', min_value=1, value=40)
                priority = b.number_input('Priorité', min_value=1, max_value=10, value=5)
                received = a.number_input('Réception (min)', min_value=twin['now'], max_value=twin['horizon'], value=twin['now'])
                deadline = b.number_input('Échéance (min)', min_value=1, value=max(1, twin['now'] + 240))
                confirmed = st.checkbox('Je confirme l’ajout de cet ordre')
                submitted = st.form_submit_button('Ajouter l’ordre', type='primary')
            if submitted:
                if not confirmed:
                    st.warning('Confirmez l’ajout avant l’enregistrement.')
                elif not identifier.strip() or deadline < received:
                    st.error('Renseignez un identifiant et une échéance au moins égale à la réception.')
                else:
                    buffer = io.StringIO(newline='')
                    writer = csv.writer(buffer)
                    writer.writerow(['id', 'product_id', 'quantity', 'received', 'deadline', 'priority'])
                    writer.writerow([identifier.strip(), product, quantity, received, deadline, priority])
                    api('POST', '/orders/import', files={'file': ('ordre.csv', buffer.getvalue().encode('utf-8'), 'text/csv')})
                    from dashboard.components.design import flash
                    flash('Ordre enregistré. Le planning doit être recalculé pour intégrer ce nouveau lot.')
                    st.rerun()
    elif selected_view == 'Import CSV':
        with panel():
            csv_import()
    else:
        with panel():
            section_title('Catalogue produits')
            st.dataframe(pd.DataFrame([{'Produit': p['id'], 'Nom': p['name'], 'Moule': p['mold_id'],
                                        'Machines': ', '.join(p['machines']), 'Cycle (min/unité)': p['minutes_per_unit'],
                                        'Préparation (min)': p['setup']} for p in products]), hide_index=True, width='stretch')
    workflow_next('Ordres de production')


def catalog():
    page_header("Ordres et ressources", "Préparez les ordres et vérifiez les machines et les moules disponibles.")
    for tab, render in zip(st.tabs(["Ordres", "Machines", "Moules"]), (orders, machines, molds)):
        with tab:
            render(embedded=True)
