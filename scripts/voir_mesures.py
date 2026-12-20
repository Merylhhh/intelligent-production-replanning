"""Rapport PostgreSQL / Wokwi en lecture seule."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path
import sys
from typing import Any

import httpx
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Connection

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from app.config import load_settings
from app.services.wokwi import load_wokwi_config


TABLE_PURPOSES = {
    "alembic_version": "Version des migrations de la base.",
    "machines": "Machines de l’usine.",
    "molds": "Moules disponibles pour la production.",
    "products": "Produits et moules associés.",
    "orders": "Ordres de production à exécuter.",
    "production_operations": "Opérations de fabrication des ordres.",
    "schedules": "État courant et révision de l’usine.",
    "schedule_versions": "Plannings proposés, acceptés ou rejetés.",
    "events": "Perturbations et événements de production.",
    "machine_history": "Historique des indisponibilités des machines.",
    "planning_validations": "Décisions humaines sur les plannings.",
    "monitoring_alerts": "Alertes de surveillance et de télémétrie.",
    "sensor_readings": "Mesures des capteurs, dont les messages Wokwi.",
    "sensor_detector_states": "État EWMA et détection par flux de capteur.",
}


def display(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, datetime):
        return value.astimezone().isoformat(timespec="seconds") if value.tzinfo else value.isoformat(timespec="seconds")
    rendered = str(value)
    return rendered if len(rendered) <= 100 else rendered[:97] + "..."


def print_table(headers: Sequence[str], rows: Iterable[Sequence[Any]]) -> None:
    rendered = [[display(cell) for cell in row] for row in rows]
    widths = [max(len(header), *(len(row[i]) for row in rendered)) if rendered else len(header)
              for i, header in enumerate(headers)]
    print(" | ".join(header.ljust(widths[i]) for i, header in enumerate(headers)))
    print("-+-".join("-" * width for width in widths))
    for row in rendered:
        print(" | ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)))
    if not rendered:
        print("(aucune ligne)")


def query_one(connection: Connection, statement: str, **params: Any) -> Any:
    return connection.execute(text(statement), params).scalar_one()


def collect_database_report(connection: Connection, config: dict[str, Any]) -> dict[str, Any]:
    inspector = inspect(connection)
    tables = sorted(inspector.get_table_names(schema="public"))
    preparer = connection.dialect.identifier_preparer
    table_rows = []
    comments = connection.execute(text("""
        SELECT c.relname, obj_description(c.oid, 'pg_class') AS description
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind IN ('r','p')
    """)).mappings()
    descriptions = {row["relname"]: row["description"] for row in comments}
    for table in tables:
        qualified = f"public.{preparer.quote(table)}"
        count = query_one(connection, f"SELECT count(*) FROM {qualified}")
        purpose = TABLE_PURPOSES.get(table) or descriptions.get(table) or "Table de l’application."
        table_rows.append((table, count, purpose))

    if "sensor_readings" not in tables:
        return {"tables": table_rows, "telemetry_columns": [], "telemetry_total": 0}

    columns = [(column["name"], str(column["type"]))
               for column in inspector.get_columns("sensor_readings", schema="public")]
    total = query_one(connection, "SELECT count(*) FROM public.sensor_readings")
    by_machine_source = connection.execute(text("""
        SELECT machine_id, source, count(*) AS total
        FROM public.sensor_readings
        GROUP BY machine_id, source
        ORDER BY machine_id, source
    """)).all()
    first_last = connection.execute(text("""
        SELECT min(observed_at), max(observed_at)
        FROM public.sensor_readings
    """)).one()

    latest = connection.execute(text("""
        SELECT machine_id, source, observed_at,
               payload->>'temperature_c' AS temperature_c,
               payload->>'vibration_mm_s' AS vibration_mm_s,
               payload->>'cycle_time_s' AS cycle_time_s,
               payload->>'running' AS running
        FROM public.sensor_readings
        ORDER BY observed_at DESC
        LIMIT 20
    """)).all()

    thresholds = config["thresholds"]
    abnormal = connection.execute(text("""
        SELECT machine_id, observed_at,
               payload->>'temperature_c' AS temperature_c,
               payload->>'vibration_mm_s' AS vibration_mm_s,
               payload->>'running' AS running,
               concat_ws(', ',
                   CASE WHEN nullif(payload->>'temperature_c','')::double precision >= :temp
                        THEN 'température élevée' END,
                   CASE WHEN nullif(payload->>'vibration_mm_s','')::double precision > :vibration
                        THEN 'vibration forte' END,
                   CASE WHEN payload->>'running' = 'false' THEN 'machine arrêtée' END
               ) AS anomalies
        FROM public.sensor_readings
        WHERE source='WOKWI'
          AND (nullif(payload->>'temperature_c','')::double precision >= :temp
               OR nullif(payload->>'vibration_mm_s','')::double precision > :vibration
               OR payload->>'running' = 'false')
        ORDER BY observed_at DESC
        LIMIT 100
    """), {"temp": thresholds["temperature_high_c"],
           "vibration": thresholds["vibration_high_mm_s"]}).all()
    abnormal_counts = connection.execute(text("""
        SELECT
          count(*) FILTER (WHERE nullif(payload->>'temperature_c','')::double precision >= :temp) AS temperature,
          count(*) FILTER (WHERE nullif(payload->>'vibration_mm_s','')::double precision > :vibration) AS vibration,
          count(*) FILTER (WHERE payload->>'running' = 'false') AS stopped
        FROM public.sensor_readings WHERE source='WOKWI'
    """), {"temp": thresholds["temperature_high_c"],
           "vibration": thresholds["vibration_high_mm_s"]}).one()

    alerts_count = query_one(connection, "SELECT count(*) FROM public.monitoring_alerts") if "monitoring_alerts" in tables else 0
    alerts = connection.execute(text("""
        SELECT a.id, coalesce(r.recorded_at, e.created_at) AS created_at,
               r.observed_at AS observed_at,
               a.payload->>'source' AS source,
               a.payload->>'resource_id' AS machine,
               a.payload->>'type' AS type,
               a.payload->>'description' AS description,
               a.event_id
        FROM public.monitoring_alerts a
        LEFT JOIN public.sensor_readings r ON r.id=a.reading_id
        LEFT JOIN public.events e ON e.id=a.event_id
        ORDER BY coalesce(r.recorded_at, e.created_at) DESC NULLS LAST, a.id DESC
        LIMIT 10
    """)).all() if "monitoring_alerts" in tables else []
    events_count = query_one(connection, "SELECT count(*) FROM public.events") if "events" in tables else 0
    events = connection.execute(text("""
        SELECT id, created_at, type, status,
               payload->>'resource_id' AS resource_id,
               analysis->>'source' AS source,
               analysis->>'metric' AS metric
        FROM public.events
        ORDER BY created_at DESC, id DESC
        LIMIT 10
    """)).all() if "events" in tables else []
    wokwi_latest_recorded = connection.execute(text("""
        SELECT max(recorded_at) FROM public.sensor_readings WHERE source='WOKWI'
    """)).scalar_one()

    return {
        "tables": table_rows,
        "telemetry_columns": columns,
        "telemetry_total": total,
        "by_machine_source": by_machine_source,
        "first_observed": first_last[0],
        "last_observed": first_last[1],
        "latest": latest,
        "abnormal": abnormal,
        "abnormal_counts": abnormal_counts,
        "thresholds": thresholds,
        "alerts_count": alerts_count,
        "alerts": alerts,
        "events_count": events_count,
        "events": events,
        "wokwi_latest_recorded": wokwi_latest_recorded,
    }


def fetch_mqtt_health(api_url: str) -> dict[str, Any] | None:
    try:
        response = httpx.get(api_url.rstrip("/") + "/health/mqtt", timeout=3.0, trust_env=False)
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError):
        return None


def print_report(report: dict[str, Any], health: dict[str, Any] | None, database_target: str) -> None:
    print("RAPPORT POSTGRESQL / WOKWI — LECTURE SEULE")
    print(f"Base consultée : {database_target}")

    print("\n1. TABLES DU SCHÉMA public")
    print_table(("Table", "Lignes", "Rôle"), report["tables"])

    print("\n2. TÉLÉMÉTRIE")
    if not report["telemetry_columns"]:
        print("Table public.sensor_readings introuvable.")
    else:
        print("Table : public.sensor_readings")
        print_table(("Colonne", "Type"), report["telemetry_columns"])

    print("\n3. MESURES")
    print(f"Total : {report['telemetry_total']}")
    print(f"Première mesure : {display(report['first_observed'])}")
    print(f"Dernière mesure : {display(report['last_observed'])}")
    print("\nPar machine et source :")
    print_table(("Machine", "Source", "Nombre"), report["by_machine_source"])
    print("\n20 dernières mesures :")
    print_table(("Machine", "Source", "Date observée", "Temp. °C", "Vibration", "Cycle s", "Running"), report["latest"])
    counts = report["abnormal_counts"]
    print(f"\nAnomalies Wokwi (seuils : température ≥ {report['thresholds']['temperature_high_c']} °C, "
          f"vibration > {report['thresholds']['vibration_high_mm_s']} mm/s) : "
          f"température élevée={counts[0]}, vibration forte={counts[1]}, arrêt={counts[2]}.")
    print_table(("Machine", "Date", "Temp. °C", "Vibration", "Running", "Anomalie"), report["abnormal"])

    print("\n4. ALERTES ET ÉVÉNEMENTS")
    print(f"Alertes : {report['alerts_count']}")
    print_table(("ID", "Enregistrée", "Mesure observée", "Source", "Machine", "Type", "Description", "Événement"), report["alerts"])
    print(f"\nÉvénements : {report['events_count']}")
    print_table(("ID", "Date", "Type", "Statut", "Ressource", "Source", "Métrique"), report["events"])

    print("\n5. ÉTAT ACTUEL DU BACKEND MQTT")
    if health is None:
        print("API indisponible : impossible de consulter /health/mqtt.")
        return
    print(f"Connecté : {health.get('connected')}")
    print(f"Dernier message : {display(health.get('last_message_at'))} · {health.get('last_message_topic') or 'aucun topic'}")
    print(f"Reçus : {health.get('messages_received', 0)} · enregistrés : {health.get('messages_recorded', 0)} · "
          f"ignorés : {health.get('messages_ignored', health.get('messages_rejected', 0))}")
    reasons = health.get("ignored_reasons") or health.get("rejection_reasons") or {}
    if reasons:
        print("Raisons des ignorés :")
        print_table(("Raison", "Nombre"), reasons.items())
    else:
        print("Raison des ignorés : aucune.")
    print(f"Dernière mesure Wokwi en base : {display(report['wokwi_latest_recorded'])}")

    print("\n6. CONCLUSION")
    latest_db = report["wokwi_latest_recorded"]
    recorded_now = health.get("messages_recorded", 0) > 0 and latest_db is not None
    if recorded_now:
        print("OUI : des mesures Wokwi sont enregistrées dans PostgreSQL.")
    elif report["telemetry_total"] and latest_db is not None:
        print("OUI, historiquement : des mesures Wokwi sont en base; aucune nouvelle mesure n’a été enregistrée depuis le démarrage courant du backend.")
        if health.get("connected") and health.get("messages_received", 0) == 0:
            print("La coupure actuelle est avant la réception par le backend : vérifier que Wokwi publie sur le broker et le topic configurés.")
        elif health.get("messages_ignored", health.get("messages_rejected", 0)):
            print("Des messages arrivent au backend mais sont ignorés; consulter le détail des raisons ci-dessus.")
    elif health.get("messages_received", 0) and health.get("messages_ignored", health.get("messages_rejected", 0)):
        print("NON : les messages atteignent le backend, mais sont ignorés avant l’enregistrement; voir les raisons ci-dessus.")
    elif health.get("connected"):
        print("NON : le backend est abonné, mais aucune mesure n’est enregistrée; vérifier l’émission Wokwi, le broker et le topic.")
    else:
        print("NON : le backend MQTT n’est pas connecté; vérifier sa connexion réseau au broker.")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        settings = load_settings()
        engine = create_engine(settings.database_url, pool_pre_ping=True, hide_parameters=True,
                               connect_args={"connect_timeout": 5})
        target_url = engine.url
        database_target = f"{target_url.host or 'local'}:{target_url.port or 5432}/{target_url.database}"
        try:
            with engine.connect() as connection:
                with connection.begin():
                    connection.exec_driver_sql("SET TRANSACTION READ ONLY")
                    report = collect_database_report(connection, load_wokwi_config())
        finally:
            engine.dispose()
        health = fetch_mqtt_health(settings.api_url)
        print_report(report, health, database_target)
        return 0
    except Exception as exc:
        # Never print a database URL or driver error text that could contain credentials.
        print(f"Erreur de lecture ({type(exc).__name__}). Vérifiez la connexion PostgreSQL dans .env.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
