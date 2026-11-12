"""Validation du socle sans d?pendance au futur moteur m?tier."""
import pytest
from app.config import PROJECT_ROOT, load_settings


def test_default_settings(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.delenv("REPLANNING_SYNTHETIC_DATA_PATH", raising=False)
    settings = load_settings()
    assert settings.database_url == ""
    assert settings.synthetic_data_path == PROJECT_ROOT / "data/synthetic"


def test_custom_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://localhost/production_replanning")
    monkeypatch.setenv("REPLANNING_SYNTHETIC_DATA_PATH", "data/example")
    assert load_settings().database_url.startswith("postgresql+psycopg://")
    assert load_settings().synthetic_data_path == PROJECT_ROOT / "data/example"


def test_empty_path_is_rejected(monkeypatch):
    monkeypatch.setenv("REPLANNING_SYNTHETIC_DATA_PATH", "  ")
    with pytest.raises(ValueError):
        load_settings()


def test_sqlite_is_rejected(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///test.db")
    with pytest.raises(ValueError):
        load_settings()
