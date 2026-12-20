"""Restore an archive only into a brand-new PostgreSQL database."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys

import psycopg
from psycopg import sql
from dotenv import load_dotenv
from sqlalchemy.engine import URL, make_url

from backup_database import postgres_tool


ROOT = Path(__file__).resolve().parents[1]
DATABASE_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,62}$")


def environment(url: URL) -> dict[str, str]:
    result = os.environ.copy()
    if url.password:
        result["PGPASSWORD"] = url.password
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", type=Path, help="Archive .dump à restaurer")
    parser.add_argument("--database", required=True, help="Nom d'une nouvelle base cible")
    args = parser.parse_args()
    if not DATABASE_NAME.fullmatch(args.database):
        parser.error("Nom invalide : utiliser 1 à 63 caractères alphanumériques ou _ (commencer par une lettre)")
    archive = args.backup.resolve()
    if not archive.is_file():
        parser.error(f"Archive introuvable : {archive}")
    load_dotenv(ROOT / ".env")
    raw_url = os.getenv("DATABASE_URL", "").strip()
    if not raw_url:
        parser.error("DATABASE_URL est absente de .env")
    source_url = make_url(raw_url)
    if not source_url.drivername.startswith("postgresql"):
        parser.error("DATABASE_URL doit désigner un serveur PostgreSQL")
    if args.database == source_url.database:
        parser.error("La base cible est la base configurée : restauration refusée pour la protéger")

    admin_url = source_url.set(database="postgres", drivername="postgresql")
    created = False
    try:
        with psycopg.connect(admin_url.render_as_string(hide_password=False), autocommit=True) as connection:
            exists = connection.execute(
                "SELECT 1 FROM pg_database WHERE datname = %s", (args.database,)
            ).fetchone()
            if exists:
                parser.error(f"La base {args.database} existe déjà. Aucune donnée n'a été écrasée.")
            connection.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(args.database)))
            created = True

        target = source_url.set(database=args.database, drivername="postgresql")
        command = [
            postgres_tool("pg_restore"),
            "--exit-on-error",
            "--no-owner",
            "--no-privileges",
            "--no-password",
            "--host",
            source_url.host or "localhost",
            "--port",
            str(source_url.port or 5432),
            "--username",
            source_url.username or os.getenv("PGUSER", "postgres"),
            "--dbname",
            args.database,
            str(archive),
        ]
        subprocess.run(command, check=True, env=environment(source_url))
        with psycopg.connect(target.render_as_string(hide_password=False)) as connection:
            table_count = connection.execute(
                "SELECT count(*) FROM information_schema.tables WHERE table_schema='public'"
            ).fetchone()[0]
            reading_count = connection.execute(
                "SELECT count(*) FROM public.sensor_readings"
            ).fetchone()[0]
        print(f"Restauration vérifiée dans la nouvelle base {args.database}.")
        print(f"Tables publiques : {table_count} ; mesures capteurs : {reading_count}.")
        return 0
    except argparse.ArgumentError:
        return 2
    except Exception as error:
        # Only the database created above by this invocation is eligible for cleanup.
        if created:
            try:
                with psycopg.connect(admin_url.render_as_string(hide_password=False), autocommit=True) as connection:
                    connection.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(args.database)))
            except Exception:
                pass
        print(f"Restauration échouée ; la base créée par ce script a été nettoyée si possible : {type(error).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
