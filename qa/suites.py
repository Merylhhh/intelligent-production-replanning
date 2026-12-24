"""Partition exhaustive des tests pytest existants, sans modifier les tests RL."""

from pathlib import Path

GROUPS = {
    "api": {"api_contracts", "api_ml", "api_ml_live"},
    "security": {"security_contracts"},
    "frontend": {"dashboard", "components_history", "dashboard_ml", "ml_view"},
    "database": {"postgres", "telemetry_postgres", "ml_live_db"},
    "functional": {"daily_history", "initial_planning", "incident_workflow", "surveillance", "stop_review"},
    "integration": {
        "pilot_integration",
        "simulation",
        "export_dataset",
        "plan_sensor_replay",
        "wokwi_bridge",
        "wokwi_four_bridges",
        "wokwi_rl_replay",
        "solver_isolation",
    },
    "unit": {"ml", "ml_live", "constraints", "domain", "optimizer", "foundation", "telemetry", "wokwi_unit"},
}


def category(file):
    name = Path(file).stem.removeprefix("test_")
    return next((group for group, names in GROUPS.items() if name in names), "regression")


def pytest_addoption(parser):
    parser.addoption("--suite", choices=[*GROUPS, "regression"])


def pytest_collection_modifyitems(config, items):
    suite = config.getoption("--suite")
    if suite:
        removed = [i for i in items if category(i.path) != suite]
        config.hook.pytest_deselected(items=removed)
        items[:] = [i for i in items if category(i.path) == suite]
