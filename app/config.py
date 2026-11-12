"""Configuration locale PostgreSQL, sans secret dans le code."""
from dataclasses import dataclass
from pathlib import Path
import os

PROJECT_ROOT = Path(__file__).resolve().parents[1]

@dataclass(frozen=True)
class Settings:
    database_url: str
    test_database_url: str | None
    synthetic_data_path: Path
    solver_seconds: float
    api_url: str


def load_settings() -> Settings:
    """Lire .env si python-dotenv est disponible, puis les variables du processus."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        pass
    else:
        load_dotenv(PROJECT_ROOT / ".env", override=False)
    def resolve_path(name: str, default: str) -> Path:
        raw = os.environ.get(name, default).strip()
        if not raw:
            raise ValueError(f"{name} ne doit pas ?tre vide")
        path = Path(raw).expanduser()
        return path if path.is_absolute() else PROJECT_ROOT / path

    url = os.getenv("DATABASE_URL", "").strip()
    if url and not url.startswith("postgresql+psycopg://"):
        raise ValueError("DATABASE_URL doit utiliser postgresql+psycopg://")
    seconds = float(os.getenv("SOLVER_SECONDS", "10"))
    if not 0 < seconds <= 300:
        raise ValueError("SOLVER_SECONDS doit etre dans ]0,300]")
    return Settings(
        database_url=url,
        test_database_url=os.getenv("TEST_DATABASE_URL"),
        synthetic_data_path=resolve_path("REPLANNING_SYNTHETIC_DATA_PATH", "data/synthetic"),
        solver_seconds=seconds,
        api_url=os.getenv("API_URL", "http://127.0.0.1:8000"),
    )
