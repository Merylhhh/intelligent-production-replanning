"""Ressources et ordres : recherche, filtres et formulaires sur les API existantes."""
import csv
import io
import pandas as pd
import streamlit as st
from dashboard.components.client import api
from dashboard.components.design import page_header,panel,resource_heading,empty_state,label,flash
from dashboard.components.presentation import machine_state,order_rows,filter_rows,styled_statuses


def machines() -> None:
    page_header('Machines','Disponibilité, activité et utilisation de chaque ressource de production.')
    twin = api('GET','/twin')
    current = api('GET','/schedules/current',optional=True)
    tasks = current['plan']['tasks'] if current else []
    kpis = current.get('kpis',{}) if current else {}
    a,b = st.columns([3,1])
    search = a.text_input('Rechercher une machine',placeholder='Identifiant ou nom',key='machine-search')
    state_filter = b.selectbox('État',['Tous','Disponible','Occupée','En panne','Maintenance'])
    filtered = []
    for machine in twin['machines']:
        state,operation = machine_state(machine,tasks,twin['now'])
        if search.casefold() not in f"{machine['id']} {machine['name']}".casefold():
            continue
        if state_filter != 'Tous' and label(state) != state_filter:
            continue
        filtered.append((machine,state,operation))
    if not filtered:
        empty_state('Aucune machine ne correspond aux filtres.')
    for offset in range(0,len(filtered),2):
        columns = st.columns(2)
        for column,(machine,state,operation) in zip(columns,filtered[offset:offset+2]):
            with column, panel():
                resource_heading(machine['id'],machine['name'],state)
                utilization = kpis.get('utilization',{}).get(machine['id'])
                if utilization is not None:
                    st.progress(min(1.,max(0.,utilization)),text=f'{utilization:.0%} d’utilisation')
                else:
                    st.caption('Utilisation disponible après acceptation d’un planning.')
                st.write(f'**Opération en cours**  {operation}')
                stop = kpis.get('downtime',{}).get(machine['id'])
                st.caption(f"Arrêt cumulé de la référence : {stop if stop is not None else '—'} min · Capacité : {machine['capacity']} unités")
                with st.expander('Calendrier et caractéristiques'):
                    st.caption(f"Coefficient de vitesse : {machine['speed']}")
                    st.dataframe(pd.DataFrame([{'Début (min)':w['start'],'Fin (min)':w['end']} for w in machine['calendar']]),hide_index=True,width='stretch')
    st.caption('Le backend distingue actuellement disponible et en panne. L’état occupée est déduit des opérations en cours ; aucun état de maintenance n’est inventé.')


def molds() -> None:
    page_header('Moules','Compatibilités, exemplaires disponibles et affectations du planning appliqué.')
    molds = api('GET','/molds')
    current = api('GET','/schedules/current',optional=True)
    a,b = st.columns([3,1])
    search = a.text_input('Rechercher un moule',placeholder='Moule, produit ou machine')
    state = b.selectbox('Disponibilité',['Toutes','Disponible','Indisponible'])
    rows = [{'Moule':m['id'],'Nom':m['name'],'État':label(m['state']),'Exemplaires':m['quantity'],
             'Machines compatibles':', '.join(m['machines']),'Produits compatibles':', '.join(m['products'])}
            for m in molds if state=='Toutes' or label(m['state'])==state]
    frame = filter_rows(rows,search)
    if frame.empty:
        empty_state('Aucun moule ne correspond aux filtres.')
    else:
        st.dataframe(styled_statuses(frame,'État'),hide_index=True,width='stretch')
    with panel():
        st.subheader('Affectations machine / moule')
        if current:
            st.dataframe(pd.DataFrame([{'Ordre':t['order_id'],'Moule':t['mold_id'],'Machine':t['machine_id'],
                'Début (min)':t['start'],'Fin (min)':t['end']} for t in current['plan']['tasks']]),hide_index=True,width='stretch')
        else:
            empty_state('Aucune affectation appliquée.')


def csv_import() -> None:
    st.caption('Format UTF-8, colonnes exactes, 2 Mo maximum. L’import est validé et enregistré par le backend.')
    example = 'id,product_id,quantity,received,deadline,priority\nCSV-03,P1,40,120,450,5\n'
    st.download_button('Télécharger le modèle CSV',example.encode('utf-8-sig'),'modele-ordres.csv','text/csv')
    uploaded = st.file_uploader('Fichier de commandes',type=['csv'])
    if st.button('Importer les commandes',type='primary',disabled=uploaded is None,icon=':material/upload_file:'):
        result = api('POST','/orders/import',files={'file':(uploaded.name,uploaded.getvalue(),'text/csv')})
        flash(f"Import terminé : {result['orders']} ordres en base. Générez une proposition à jour.")
        st.rerun()


def orders() -> None:
    page_header('Ordres de production','Suivez les engagements clients et préparez les prochains lots de production.')
    orders = api('GET','/orders')
    products = api('GET','/products')
    twin = api('GET','/twin')
    current = api('GET','/schedules/current',optional=True)
    tabs = st.tabs(['Tous les ordres','Ajouter un ordre','Import CSV','Produits'])
    with tabs[0]:
        a,b,c = st.columns([2,1,1])
        search = a.text_input('Rechercher',placeholder='Ordre, produit ou machine')
        state = b.selectbox('Statut',['Tous','À planifier','En cours','Terminée'])
        priority = c.selectbox('Priorité',['Toutes']+sorted({o['priority'] for o in orders},reverse=True))
        rows = order_rows(orders,current)
        rows = [r for r in rows if (state=='Tous' or r['Statut']==state) and (priority=='Toutes' or r['Priorité']==priority)]
        frame = filter_rows(rows,search)
        st.caption(f'{len(frame)} ordre(s) affiché(s) · échéances et retards en minutes depuis l’origine')
        if frame.empty:
            empty_state('Aucun ordre ne correspond aux filtres.')
        else:
            st.dataframe(styled_statuses(frame,'Statut'),hide_index=True,width='stretch',column_config={
                'Priorité':st.column_config.NumberColumn(format='%d / 10'),
                'Retard prévu (min)':st.column_config.NumberColumn(format='%d min')})
        with st.expander('Modifier un ordre existant'):
            st.info('L’API actuelle ne propose pas de modification d’ordre. Les données existantes restent en lecture seule.')
            st.button('Enregistrer une modification',disabled=True,help='Nécessite un endpoint de modification, non livré dans cette refonte.')
    with tabs[1]:
        st.caption('Ce formulaire utilise le même import validé que le CSV, avec un seul nouvel ordre.')
        with st.form('add-order'):
            a,b = st.columns(2)
            identifier = a.text_input('Identifiant unique',placeholder='OP-CLIENT-013')
            product = b.selectbox('Produit',[p['id'] for p in products])
            quantity = a.number_input('Quantité',min_value=1,value=40)
            priority = b.number_input('Priorité',min_value=1,max_value=10,value=5)
            received = a.number_input('Réception (min)',min_value=twin['now'],max_value=twin['horizon'],value=twin['now'])
            deadline = b.number_input('Échéance (min)',min_value=1,value=max(1,twin['now']+240))
            submitted = st.form_submit_button('Ajouter l’ordre',type='primary')
        if submitted:
            if not identifier.strip() or deadline < received:
                st.error('Renseignez un identifiant et une échéance au moins égale à la réception.')
            else:
                buffer = io.StringIO(newline='')
                writer = csv.writer(buffer)
                writer.writerow(['id','product_id','quantity','received','deadline','priority'])
                writer.writerow([identifier.strip(),product,quantity,received,deadline,priority])
                api('POST','/orders/import',files={'file':('ordre.csv',buffer.getvalue().encode('utf-8'),'text/csv')})
                flash('Ordre enregistré. Le planning doit être recalculé pour intégrer ce nouveau lot.')
                st.rerun()
    with tabs[2]:
        csv_import()
    with tabs[3]:
        st.dataframe(pd.DataFrame([{'Produit':p['id'],'Nom':p['name'],'Moule':p['mold_id'],
            'Machines':', '.join(p['machines']),'Cycle (min/unité)':p['minutes_per_unit'],'Setup (min)':p['setup']} for p in products]),hide_index=True,width='stretch')
