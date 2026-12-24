"""Changement de journée dans tous les onglets, sans appel réseau."""

from datetime import date

from streamlit.testing.v1 import AppTest


def test_day_change_updates_every_section(monkeypatch):
    def api(method, path, **kwargs):
        if path == "/machines":
            return [{"id": "M1"}]
        if path == "/schedules/current":
            return None
        assert path == "/history/day"
        day = kwargs["params"]["day"]
        stamp = day + ("T10:00:00" if day == "2025-01-01" else "T15:00:00")
        return {
            "counts": {"readings": 1, "alerts": 0},
            "page_size": 200,
            "readings": [{"instant": stamp, "machine_id": "M1", "running": True}],
            "events": [
                {
                    "instant": stamp,
                    "payload": {"type": "MACHINE_DOWN", "resource_id": "M1"},
                    "status": "RESOLVED",
                }
            ],
            "orders": [{"id": day}],
            "alerts": [],
            "decisions": [{"instant": stamp, "decision": "ACCEPT"}],
            "versions": [{"instant": stamp, "plan": {"tasks": []}, "state": "ACCEPTED"}],
        }

    monkeypatch.setattr("dashboard.pages.history.api", api)
    page = AppTest.from_string(
        "from dashboard.pages.history import history_exports\nhistory_exports()", default_timeout=30
    ).run()
    for day, hour in [(date(2025, 1, 1), "10:00:00"), (date(2025, 1, 2), "15:00:00")]:
        page.date_input[0].set_value(day).run()
        assert not page.exception
        frames = [node.value for node in page.dataframe]
        assert len(frames) == 5
        assert frames[3]["Ordre"][0] == day.isoformat()
        assert all(frames[i]["Heure"][0] == hour for i in (0, 1, 2, 4))
        assert page.get("download_button")[0].label == "Exporter CSV"
