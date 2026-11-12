"""Huit vues operationnelles, toutes reliees au backend PostgreSQL."""
import pandas as pd
import streamlit as st
from dashboard.components.client import api, download
from dashboard.components.charts import gantt, kpi_cards


def overview():
    st.title("Vue generale de l'usine")
    st.caption("USINE SYNTHETIQUE · REPLANIFICATION INDUSTRIELLE")
    twin = api("GET","/twin")
    cols = st.columns(4)
    cols[0].metric("Machines disponibles",sum(m["state"] == "AVAILABLE" for m in twin["machines"]))
    cols[1].metric("Machines en panne",sum(m["state"] == "DOWN" for m in twin["machines"]))
    cols[2].metric("Commandes",len(twin["orders"]))
    cols[3].metric("Horloge (minutes)",twin["now"])
    if twin["applied_plan_stale"]:
        st.warning("Un evenement ou un import a modifie l'usine. Le planning applique est conserve dans l'historique mais doit etre revalide.")
    current = api("GET","/schedules/current",optional=True)
    if current:
        kpi_cards(current["kpis"])
        gantt(current,twin["origin"])
    else:
        st.info("Generer un planning initial, puis l'accepter dans Validation et KPI.")
    alerts = api("GET","/alerts")
    st.subheader("Dernieres alertes")
    st.dataframe(pd.DataFrame(alerts[-8:]),use_container_width=True,hide_index=True)


def industrial_data():
    st.title("Donnees industrielles")
    st.caption("Donnees fictives reproductibles ; aucun automate ni capteur connecte.")
    tabs = st.tabs(["Machines","Moules","Produits","Commandes","Import CSV"])
    for tab,resource in zip(tabs[:4],["machines","molds","products","orders"]):
        with tab:
            st.dataframe(pd.DataFrame(api("GET","/"+resource)),use_container_width=True,hide_index=True)
    with tabs[4]:
        st.code("id,product_id,quantity,received,deadline,priority\nCSV-03,P1,40,120,450,5",language="csv")
        uploaded = st.file_uploader("Commandes CSV UTF-8 (2 Mo maximum)",type=["csv"])
        if st.button("Importer les commandes",disabled=uploaded is None):
            result = api("POST","/orders/import",files={"file":(uploaded.name,uploaded.getvalue(),"text/csv")})
            st.success(f"Import valide. {result['orders']} commandes en base. Generer un planning a jour.")


def monitoring():
    st.title("Surveillance et alertes")
    with st.form("monitor"):
        long_stop = st.number_input("Seuil d'arret long (min)",min_value=1,value=60)
        margin = st.number_input("Marge de risque deadline (min)",min_value=0,value=30)
        if st.form_submit_button("Executer les regles de surveillance"):
            result = api("POST","/monitoring/run",json=dict(long_stop=long_stop,deadline_margin=margin))
            st.success(f"{len(result)} alertes enregistrees.")
    st.dataframe(pd.DataFrame(api("GET","/alerts")),use_container_width=True,hide_index=True)
    st.subheader("Evenements")
    st.dataframe(pd.DataFrame(api("GET","/events")),use_container_width=True,hide_index=True)


def solver_form(key: str):
    method = st.selectbox("Methode",["CP-SAT","EDD","ATC"],key=key+"method")
    seconds = st.number_input("Budget de calcul (secondes)",min_value=0.1,max_value=300.0,value=10.0,key=key+"seconds")
    with st.expander("Poids de l'objectif CP-SAT"):
        weights = {}
        for name,label,value in [("tardiness","Retard pondere",100),("makespan","Makespan",1),
                                 ("movement","Deplacement temporel",2),("reassignment","Reaffectation machine",50)]:
            weights[name] = st.number_input(label,min_value=0,max_value=1000000,value=value,key=key+name)
    return dict(method=method,seconds=seconds,weights=weights)


def show_proposal(result: dict):
    st.session_state["proposal"] = result["id"]
    if result["state"] == "FAILED":
        st.error(f"Calcul sans planning valide : {result['plan']['status']}. La reference est conservee.")
    else:
        st.success("Proposition creee. Examiner puis accepter ou rejeter dans Validation et KPI.")
    st.write(result["plan"]["explanation"])


def initial_planning():
    st.title("Planning initial et methodes de comparaison")
    request = solver_form("initial")
    if st.button("Generer une proposition",type="primary"):
        with st.spinner("Calcul et validation des contraintes..."):
            show_proposal(api("POST","/schedules/generate",json=request))
    if st.button("Comparer EDD, ATC et CP-SAT sur le meme etat"):
        results = []
        for method in ["EDD","ATC","CP-SAT"]:
            result = api("POST","/schedules/generate",json=dict(request,method=method))
            results.append(dict(method=method,version_id=result["id"],status=result["plan"]["status"],**result["kpis"]))
        st.dataframe(pd.DataFrame(results),hide_index=True,use_container_width=True)
        st.caption("Ces trois propositions n'ont pas ete appliquees automatiquement.")
    history = api("GET","/schedules/history")
    if history:
        selected = st.selectbox("Version a visualiser",history,format_func=lambda v:f"{v['plan']['method']} · {v['state']} · {v['id'][:8]}")
        st.write("Statut solveur :",selected["plan"]["status"])
        gantt(selected,api("GET","/twin")["origin"])


def events():
    st.title("Simulation des evenements")
    twin = api("GET","/twin")
    kind = st.selectbox("Type",["MACHINE_DOWN","MACHINE_DELAY","URGENT_ORDER","MOLD_UNAVAILABLE"])
    time = st.number_input("Instant (minutes depuis l'origine)",min_value=twin["now"],max_value=twin["horizon"],value=twin["now"])
    payload = dict(type=kind,time=time)
    if kind == "URGENT_ORDER":
        identifier = st.text_input("Identifiant unique de commande",value="URG-001")
        product = st.selectbox("Produit",[p["id"] for p in twin["products"]])
        quantity = st.number_input("Quantite",min_value=1,value=40)
        deadline = st.number_input("Deadline (minutes)",min_value=max(1,time),value=max(1,time+180))
        priority = st.slider("Priorite",1,10,10)
        payload["order"] = dict(id=identifier,product_id=product,quantity=quantity,received=time,deadline=deadline,priority=priority)
    else:
        resources = twin["molds"] if kind == "MOLD_UNAVAILABLE" else twin["machines"]
        payload["resource_id"] = st.selectbox("Ressource",[r["id"] for r in resources])
        payload["duration"] = st.number_input("Duree d'indisponibilite (minutes)",min_value=1,value=120)
    if st.button("Enregistrer et analyser l'evenement",type="primary"):
        result = api("POST","/events",json=payload)
        st.session_state["event"] = result["id"]
        st.success("Evenement persiste et jumeau actualise.")
        st.json(result)
    st.caption("MACHINE_DELAY reserve la machine pendant la duree indiquee. Les operations en cours sont suspendues puis reprises.")


def reoptimization():
    st.title("Reoptimisation dynamique")
    pending = [e for e in api("GET","/events") if e["status"] == "ANALYZED"]
    if not pending:
        st.info("Enregistrer d'abord un evenement dans Simulation des evenements.")
        return
    event = st.selectbox("Evenement a traiter",pending,format_func=lambda e:f"{e['payload']['type']} · t={e['payload']['time']} · {e['id'][:8]}")
    st.json(event["analysis"])
    request = solver_form("replan")
    if st.button("Calculer le nouveau planning",type="primary"):
        with st.spinner("Replanification en preservant le passe..."):
            result = api("POST",f"/events/{event['id']}/replan",json=request)
            show_proposal(result)
            gantt(result,api("GET","/twin")["origin"])


def validation():
    st.title("Validation humaine et KPI")
    history = api("GET","/schedules/history")
    if not history:
        st.info("Aucune proposition. Generer un planning.")
        return
    default_id = st.session_state.get("proposal",history[-1]["id"])
    index = next((i for i,v in enumerate(history) if v["id"] == default_id),len(history)-1)
    selected = st.selectbox("Plan B",history,index=index,format_func=lambda v:f"{v['id'][:8]} · {v['state']} · {v['plan']['method']}")
    current = api("GET","/schedules/current",optional=True)
    if selected["kpis"]:
        kpi_cards(selected["kpis"],current["kpis"] if current else None)
        utilization = selected["kpis"].get("utilization",{})
        st.bar_chart(pd.DataFrame({"Utilisation":utilization}))
    twin = api("GET","/twin")
    cols = st.columns(2)
    with cols[0]:
        st.subheader("Plan A · reference appliquee")
        if current:
            gantt(current,twin["origin"])
        else:
            st.info("Pas encore de reference appliquee.")
    with cols[1]:
        st.subheader("Plan B · version examinee")
        gantt(selected,twin["origin"])
    if current:
        result = api("GET","/schedules/compare",params=dict(before_id=current["id"],after_id=selected["id"]))
        st.dataframe(pd.DataFrame(result["changes"]),hide_index=True,use_container_width=True)
    st.write(selected["plan"]["explanation"])
    comment = st.text_input("Commentaire de decision")
    cols = st.columns(2)
    if cols[0].button("Accepter et appliquer",type="primary",disabled=selected["state"] != "PROPOSED"):
        api("POST",f"/schedules/{selected['id']}/accept",json={"comment":comment})
        st.success("Planning accepte, applique et decision enregistree.")
        st.rerun()
    if cols[1].button("Rejeter",disabled=selected["state"] != "PROPOSED"):
        api("POST",f"/schedules/{selected['id']}/reject",json={"comment":comment})
        st.success("Proposition rejetee ; la reference est conservee.")
        st.rerun()
    if st.button("Simuler ce scenario avec SimPy",disabled=not selected["plan"]["tasks"]):
        result = api("POST","/simulation",json={"version_id":selected["id"],"until":twin["horizon"]})
        st.caption(f"Operations non terminees : {result['unfinished']} · Retard moyen : {result['mean_delay']:.1f} min")
        st.dataframe(pd.DataFrame(result["trace"]),use_container_width=True,hide_index=True)


def history_exports():
    st.title("Historique et exports")
    history = api("GET","/schedules/history")
    st.dataframe(pd.DataFrame([{k:v for k,v in row.items() if k not in ('plan','kpis')} for row in history]),hide_index=True,use_container_width=True)
    st.subheader("Decisions du planificateur")
    st.dataframe(pd.DataFrame(api("GET","/validations")),hide_index=True,use_container_width=True)
    st.subheader("Evenements et historique machines")
    st.dataframe(pd.DataFrame(api("GET","/events")),hide_index=True,use_container_width=True)
    st.dataframe(pd.DataFrame(api("GET","/machine-history")),hide_index=True,use_container_width=True)
    if history:
        selected = st.selectbox("Version a exporter",history,format_func=lambda v:f"{v['id'][:8]} · {v['state']}")
        for kind,label in [("schedule","Planning CSV"),("kpis","KPI CSV")]:
            if selected["plan"]["tasks"]:
                data = download(f"/exports/{selected['id']}/{kind}")
                if data is not None:
                    st.download_button(label,data,file_name=f"{kind}-{selected['id'][:8]}.csv",mime="text/csv")
