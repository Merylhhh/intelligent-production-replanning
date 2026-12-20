"""Create a timestamped custom-format PostgreSQL backup from DATABASE_URL."""
from __future__ import annotations

import argparse
import os
from datetime import datetime
from pathlib import Path
import shutil
import subprocess
import sys

from dotenv import load_dotenv
from sqlalchemy.engine import URL, make_url


ROOT = Path(__file__).resolve().parents[1]


def postgres_tool(name: str) -> str:
    configured = os.getenv("PG_BIN")
    candidates = [Path(configured) / f"{name}.exe"] if configured else []
    candidates.extend(
        [
            Path(r"C:\Program Files\PostgreSQL\18\bin") / f"{name}.exe",
            Path(r"C:\Program Files\PostgreSQL\17\bin") / f"{name}.exe",
        ]
    )
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    found = shutil.which(name) or shutil.which(f"{name}.exe")
    if found:
        return found
    raise FileNotFoundError(
        f"Outil {name} introuvable. Ajouter PostgreSQL\bin au PATH ou définir PG_BIN."
    )


def pg_environment(url: URL) -> dict[str, str]:
    environment = os.environ.copy()
    if url.password:
        environment["PGPASSWORD"] = url.password
    return environment


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Chemin .dump ; par défaut backups/<base>-<date>.dump")
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    raw_url = os.getenv("DATABASE_URL", "").strip()
    if not raw_url:
        parser.error("DATABASE_URL est absente de .env")
    url = make_url(raw_url)
    if not url.drivername.startswith("postgresql") or not url.database:
        parser.error("DATABASE_URL doit désigner une base PostgreSQL")

    output = args.output or (
        ROOT
        / "backups"
        / f"{url.database}-{datetime.now().astimezone():%Y%m%d-%H%M%S}.dump"
    )
    output = output.resolve()
    if output.exists():
        parser.error(f"Le fichier existe déjà, aucune écriture effectuée : {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    command = [
        postgres_tool("pg_dump"),
        "--no-password",
        "--format=custom",
        "--file",
        str(output),
        "--host",
        url.host or "localhost",
        "--port",
        str(url.port or 5432),
        "--username",
        url.username or os.getenv("PGUSER", "postgres"),
        url.database,
    ]
    try:
        subprocess.run(command, check=True, env=pg_environment(url))
        if not output.is_file() or output.stat().st_size == 0:
            raise RuntimeError("pg_dump n'a pas créé une archive non vide")
        listing = subprocess.run(
            [postgres_tool("pg_restore"), "--list", str(output)],
            check=True,
            capture_output=True,
            text=True,
            env=pg_environment(url),
        )
        if "DATABASE" not in listing.stdout and "TABLE" not in listing.stdout:
            raise RuntimeError("Le catalogue de l'archive ne contient pas de tables")
    except (OSError, subprocess.CalledProcessError, RuntimeError) as error:
        print(f"Sauvegarde échouée : {error}", file=sys.stderr)
        return 1

    print(f"Sauvegarde PostgreSQL vérifiée : {output}")
    print(f"Taille : {output.stat().st_size:,} octets ; format PostgreSQL custom.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
