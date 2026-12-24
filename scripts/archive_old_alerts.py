"""Snapshot both tables before hiding historical alerts and resolved events."""
import argparse
import csv
from datetime import datetime, timezone
import os
from pathlib import Path
import sys

from psycopg import sql
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.config import load_settings


def archive(conn, folder, dry_run=False):
    conn.execute(text("SELECT pg_advisory_xact_lock(72419001)"))
    # An open decision and today's simulated incidents must remain actionable.
    # Legacy rule snapshots had neither an active flag nor a lifecycle.
    candidates = {
        "events": """SELECT id FROM events WHERE archived_at IS NULL AND status='RESOLVED'
                     AND created_at < CURRENT_DATE
                     AND (closed_at IS NOT NULL OR NOT EXISTS (
                         SELECT 1 FROM sensor_detector_states WHERE state->>'incident_id'=events.id))""",
        "monitoring_alerts": """SELECT a.id FROM monitoring_alerts a
            LEFT JOIN events e ON e.id=a.event_id
            LEFT JOIN sensor_readings r ON r.id=a.reading_id
            WHERE a.archived_at IS NULL AND (
                (a.reading_id IS NULL AND NOT (a.payload ? 'active'))
                OR (a.reading_id IS NULL AND a.payload->>'active'='false'
                    AND (a.payload->>'closed_at')::timestamptz < CURRENT_DATE)
                OR (a.reading_id IS NOT NULL AND
                    ((a.event_id IS NULL AND (r.recorded_at < CURRENT_DATE OR EXISTS (
                       SELECT 1 FROM events newer WHERE newer.payload->>'resource_id'=r.machine_id
                       AND newer.type IN ('MACHINE_DOWN','MACHINE_DELAY') AND newer.created_at>r.recorded_at)))
                    OR e.archived_at IS NOT NULL OR e.id IN (SELECT id FROM old_events))))"""
    }
    csv.field_size_limit(64 * 1024 * 1024)
    def statement(template, table):
        return sql.SQL(template).format(table=sql.Identifier(table),
                                        old=sql.Identifier("old_" + table)).as_string(conn.connection.driver_connection)

    for table, query in candidates.items():
        conn.execute(text(statement("CREATE TEMP TABLE {old} ON COMMIT DROP AS ", table) + query))
        count = conn.exec_driver_sql(statement("SELECT count(*) FROM {old}", table)).scalar_one()
        print(table, "à archiver", count)
    if dry_run:
        return
    folder.mkdir(parents=True, exist_ok=False)
    with conn.connection.driver_connection.cursor() as cursor:
        for table in candidates:
            path = folder / (table + ".csv")
            with path.open("xb") as output:
                with cursor.copy(statement("COPY (SELECT * FROM {table} ORDER BY id) TO STDOUT WITH (FORMAT CSV, HEADER, ENCODING 'UTF8')", table)) as data:
                    for chunk in data:
                        output.write(chunk)
                output.flush()
                os.fsync(output.fileno())
            with path.open(encoding="utf8", newline="") as stream:
                rows = sum(1 for _ in csv.reader(stream, strict=True)) - 1
            if rows != conn.exec_driver_sql(statement("SELECT count(*) FROM {table}", table)).scalar_one():
                raise RuntimeError(f"Export incomplet de {table}")
            print(path, rows)
    for table in candidates:
        conn.exec_driver_sql(statement("UPDATE {table} SET archived_at=now() WHERE id IN (SELECT id FROM {old})", table))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    target = ROOT / "data/archive" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    with create_engine(load_settings().database_url).begin() as conn:
        archive(conn, target, args.dry_run)
