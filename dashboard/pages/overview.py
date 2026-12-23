"""État de la production et accès à la prochaine décision."""
import streamlit as st
from dashboard.components.charts import gantt
from dashboard.components.client import api
from dashboard.components.design import empty_state, metric_card, page_header, workflow_switch
from dashboard.pages.monitoring import active_alerts


def overview():
    page_header("Tableau de bord", "Suivez la production et les décisions en attente.")
    production()


@st.fragment(run_every=12)
def production():
    twin = api("GET", "/twin")
    current = api("GET", "/schedules/current", optional=True)
    now = twin["now"]
    stopped = {b["resource_id"] for b in twin["blocks"] if b["resource_type"] == "machine"
               and b["start"] <= now < b["end"]}
    available = sum(m["state"] == "AVAILABLE" and m["id"] not in stopped
                    and any(w["start"] <= now < w["end"] for w in m["calendar"])
                    for m in twin["machines"])
    events = api("GET", "/events") if not current or twin.get("applied_plan_stale") else []
    cards = [
        ("Machines disponibles", f"{available} / {len(twin['machines'])}", "✓"),
        ("Ordres en cours", sum(o["status"] == "IN_PROGRESS" for o in twin["orders"]), "↻"),
        ("Ordres en retard", current["kpis"]["late_orders"] if current else "—", "⌛"),
        ("Alertes actives", len(active_alerts()), "!"),
    ]
    for col, args in zip(st.columns(4), cards):
        with col:
            metric_card(*args)
    pending = [e for e in events if e["status"] == "ANALYZED"]
    if pending:
        proposals = [v for v in api("GET", "/schedules/history") if v["state"] == "PROPOSED"
                     and v["basis_revision"] == twin["revision"]
                     and v.get("parent_id") == (current["id"] if current else None)
                     and v.get("event_id") in {e["id"] for e in pending}]
        if proposals:
            st.warning("Le nouveau planning attend votre décision.", icon="⚠️")
            if st.button("Voir le nouveau planning", type="primary"):
                workflow_switch("reoptimization")
        else:
            st.warning("Une perturbation reste à traiter.")
            if st.button("Ouvrir la replanification", type="primary"):
                workflow_switch("reoptimization")
    if current:
        st.subheader("Planning appliqué")
        st.caption("Les bandes indiquent les opérations prévues sur chaque machine.")
        gantt(current, twin["origin"], now=now, blocks=twin["blocks"], key="home-plan", show_table=False)
    else:
        empty_state("Aucun planning appliqué.", "Générez votre premier planning.")
        if not pending and st.button("Ouvrir le planning", type="primary"):
            workflow_switch("planning")
