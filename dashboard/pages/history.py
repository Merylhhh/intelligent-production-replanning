"""Historique, traces de decision et exports existants."""
from datetime import datetime
from zoneinfo import ZoneInfo
import pandas as pd
import streamlit as st
from dashboard.components.client import api,download
from dashboard.components.design import page_header, label
from urllib.parse import urlencode


def performance(history):
    rows = []
    for version in history:
        if not version.get('event_id'):
            continue
        cfg = version['configuration']
        advice = cfg.get('rl', {})
        agent = advice.get('dqn') or {}
        outcome = cfg.get('outcome', {})
        rows.append({'Planning':version['id'][:8], 'Date':version['created_at'],
                     'Mode':cfg.get('mode', advice.get('mode', 'MANUAL')),
                     'Modèle':agent.get('version'), 'Conseil':agent.get('method'),
                     'Exécution':version['plan']['method'], 'Décision':label(version['state']),
                     'Repli':advice.get('fallback') if advice.get('mode')=='ASSISTED' else None,
                     'Retard prévu':version['kpis'].get('weighted_tardiness'),
                     'Retard constaté':outcome.get('weighted_tardiness'), 'Source':outcome.get('source')})
    if not rows:
        st.caption('Aucune replanification enregistrée.')
        return
    st.dataframe(rows, hide_index=True, width='stretch')
    st.caption('Retard pondéré en minutes. Un bilan absent reste vide. Les simulations sont identifiées.')
    twin = api('GET','/twin')
    current = next((v for v in history if v['id']==twin.get('applied_version_id')), None)
    if (not current or not current.get('event_id') or twin.get('applied_plan_stale')
            or current['configuration'].get('outcome')):
        return
    st.write('Bilan du planning actif · ' + current['id'][:8])
    st.caption('Saisir les minutes de fin après exécution de toutes les commandes. Enregistrement unique.')
    with st.form('outcome-' + current['id']):
        values = {o['id']: st.number_input(o['id'], min_value=o['received'], max_value=1000000,
                  value=None, step=1, key=current['id']+'-end-'+o['id']) for o in twin['orders']}
        sources = ['SIMULATION'] if twin['synthetic'] else ['SIMULATION','PRODUCTION']
        source = st.selectbox('Origine du bilan', sources)
        if st.form_submit_button('Enregistrer le bilan'):
            if None in values.values():
                st.warning('Renseigner toutes les minutes de fin.')
            else:
                api('POST', f"/schedules/{current['id']}/outcome",
                    json={'source':source,'completion_minutes':values})
                st.rerun()


MEASURE_COLUMNS = {
    "instant": "Heure", "machine_id": "Machine", "temperature_c": "Température (°C)",
    "vibration_mm_s": "Vibration (mm/s)",
    **{f"acceleration_{axis}_m_s2": f"Accélération {axis.upper()} (m/s²)" for axis in "xyz"},
    "current_a": "Courant (A)", "cycle_time_s": "Temps de cycle (s)",
    "pieces_per_min": "Production (pièces/min)", "running": "En marche",
}


def measurements(rows):
    table = pd.DataFrame(rows).reindex(columns=MEASURE_COLUMNS.keys())
    table["running"] = table["running"].map({True: "Oui", False: "Non"}).fillna("—")
    table["instant"] = table["instant"].str.slice(11, 19)
    return table.rename(columns=MEASURE_COLUMNS)


def table(rows):
    if rows:
        st.dataframe(rows, hide_index=True, width="stretch")
    else:
        st.info("Aucune donnée pour cette journée.")


def history_exports(*, expert=False):
    page_header("Mesures complètes" if expert else "Historique",
                "Consultez une journée de production. Les heures sont celles de Paris.")
    a, b, c = st.columns(3)
    day = a.date_input("Journée à consulter", value=datetime.now(ZoneInfo("Europe/Paris")).date(),
                       min_value=datetime(1900,1,1).date(), max_value=datetime(2100,12,31).date(),
                       format="DD/MM/YYYY", key="history-date")
    if not day:
        st.info("Sélectionnez une date.")
        return
    machine = b.selectbox("Machine pour les mesures", ["Toutes"] + [m["id"] for m in api("GET", "/machines")])
    simulated = c.selectbox("Période", ["Jour d’enregistrement", "Jour de production simulé"]) == "Jour de production simulé"
    params = {"day": day.isoformat(), "simulated": simulated}
    if machine != "Toutes":
        params["machine_id"] = machine
    page_key = f"measure-page-{day}-{simulated}-{machine}"
    alert_key = f"alerts-page-{day}-{simulated}"
    current = api("GET", "/schedules/current", optional=True)
    data = api("GET", "/history/day", params={**params, "newest": True,
               "alert_page": st.session_state.get(alert_key, 1), "page": st.session_state.get(page_key, 1)})
    if not any(data.get(k) for k in ("events","versions","decisions","orders","runs","machines")) and not any(data["counts"].values()):
        st.info("Aucune donnée pour cette journée. Essayez une autre date ou une autre machine.")
        return
    path = "/history/day.csv?" + urlencode(params)
    st.download_button("Exporter CSV", lambda: download(path), file_name=f"historique-{day}.csv",
                       mime="text/csv", on_click="ignore", help="Toutes les pages et toutes les colonnes des mesures sélectionnées.")
    def readings():
        count = data["counts"]["readings"]
        st.caption(f"{count} mesures · Les plus récentes en premier.")
        pages = (count + data["page_size"] - 1) // data["page_size"]
        if pages > 1:
            st.number_input("Page des mesures", min_value=1, max_value=pages, key=page_key)
        if data["readings"]:
            frame = pd.json_normalize(data["readings"]) if expert else measurements(data["readings"])
            st.dataframe(frame, hide_index=True, width="stretch")
        else:
            st.info("Aucune mesure. Essayez une autre machine ou une autre journée.")
    if expert:
        readings()
        if data["runs"]:
            with st.expander("Simulations de la journée"):
                st.dataframe(pd.json_normalize(data["runs"]), hide_index=True, width="stretch")
        return

    def hour(row):
        return (row.get("instant") or row.get("created_at") or "")[11:19]

    plans = list(reversed(data["versions"]))
    def status(v):
        if current and v["id"] == current["id"]:
            return "Planning actif"
        return {"ACCEPTED":"Ancien planning actif", "PROPOSED":"Nouveau planning proposé",
                "REJECTED":"Rejeté", "SUPERSEDED":"Remplacé", "FAILED":"Calcul impossible"}.get(v["state"], "—")

    tabs = st.tabs(["Mesures", "Décisions", "Pannes et événements", "Ordres", "Plannings", "Téléchargements"])
    with tabs[0]:
        readings()
    with tabs[1]:
        actions = {"ACCEPT":"Planning accepté", "REJECT":"Proposition rejetée", "UNDO":"Application annulée"}
        table([{"Heure": hour(d), "Décision": actions.get(d["decision"], "—")}
               for d in reversed(data["decisions"])])
    with tabs[2]:
        table([{"Heure":hour(e), "Événement":label(e["payload"]["type"]),
                "Machine ou moule": e["payload"].get("resource_id") or "—",
                "Durée (min)": e["payload"].get("duration"),
                "État": "Archivé" if e.get("archived_at") else "Terminé" if e.get("closed_at") else label(e["status"])}
               for e in reversed(data["events"])])
        if data["alerts"]:
            st.subheader("Alertes")
            pages = (data["counts"]["alerts"] + data["page_size"] - 1) // data["page_size"]
            if pages > 1:
                st.number_input("Page des alertes", min_value=1, max_value=pages, key=alert_key)
            table([{"Heure":hour(a), "Machine":a.get("resource_id"), "Alerte":label(a["type"]),
                    "État":"Archivée" if a.get("archived_at") else "Terminée" if a.get("closed_at") else "En cours"}
                   for a in data["alerts"]])
    with tabs[3]:
        table([{"Ordre":o["id"], "Produit":o.get("product_id"), "Quantité":o.get("quantity"),
                "Échéance (min)":o.get("deadline"), "Priorité":o.get("priority")} for o in data["orders"]])
    with tabs[4]:
        table([{"Heure":hour(v), "Planning":status(v), "Opérations":len(v["plan"]["tasks"]),
                "Ordres en retard":(v.get("kpis") or {}).get("late_orders")} for v in plans])
    with tabs[5]:
        choices = [v for v in plans if v["plan"]["tasks"]]
        if choices:
            index = st.selectbox("Planning à télécharger", range(len(choices)),
                format_func=lambda i: f"{i+1} · {hour(choices[i])} · {status(choices[i])}")
            for kind, title in [("schedule","Télécharger le planning CSV"), ("kpis","Télécharger les indicateurs CSV")]:
                path_export = f"/exports/{choices[index]['id']}/{kind}"
                st.download_button(title, lambda path=path_export: download(path), file_name=f"{kind}.csv",
                                   mime="text/csv", on_click="ignore")
        else:
            st.info("Aucun planning à télécharger.")
