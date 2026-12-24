"""Scénario utilisateur sur deux processus redémarrables."""

import csv
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from playwright.sync_api import expect, sync_playwright


def test_browser(services):
    browser_name = os.getenv("BROWSER", "chromium")
    with sync_playwright() as pw, httpx.Client(base_url=services.api, timeout=60, trust_env=False) as client:
        browser = getattr(pw, browser_name).launch(headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 1000}, locale="fr-FR")
        page.set_default_timeout(60000)
        expect.set_options(timeout=60000)

        def button(name):
            return page.get_by_role("button", name=name, exact=True)

        def go(name):
            page.get_by_role("link", name=name, exact=True).first.click()
            expect(page.get_by_role("heading", name=name, exact=True).first).to_be_visible()

        def active():
            return client.get("/schedules/current").json()["id"]

        def confirm(text):
            page.get_by_text(text, exact=True).click()

        try:
            page.goto(services.ui)
            go("Planning")
            button("Générer le planning").click()
            expect(button("Accepter ce planning")).to_be_disabled()
            confirm("Je confirme l’application de ce planning.")
            button("Accepter ce planning").click()
            expect(button("Générer un nouveau planning")).to_be_visible()
            initial = active()
            go("Replanification")
            button("Simuler une panne").click()
            expect(button("Rejeter")).to_have_count(1)
            assert active() == initial
            expect(page.get_by_text("Détails techniques", exact=True)).to_be_visible()
            page.get_by_test_id("stStatusWidget").wait_for(state="hidden")
            old = page.get_by_test_id("stCheckbox").element_handle()
            button("Rejeter").press("Enter")
            expect(page.get_by_text("Proposition rejetée.", exact=False)).to_be_visible()
            assert active() == initial
            page.wait_for_function("node => !node.isConnected", arg=old)
            expect(page.get_by_text("Détails techniques", exact=True)).to_be_visible()
            confirm("Je confirme le remplacement du planning actif.")
            expect(button("Accepter le nouveau planning")).to_be_enabled()
            button("Accepter le nouveau planning").press("Enter")
            expect(page.get_by_text("Aucune panne à traiter.", exact=False)).to_be_visible()
            chosen = active()
            assert chosen != initial
            go("Paramètres")
            page.get_by_role("combobox").first.click()
            page.get_by_text("Capteurs, simulation et import JSON", exact=True).last.click()
            page.get_by_role("tab", name="Acquisition et simulation").click()
            for run in range(2):
                button("Simuler et ingérer les mesures").click()
                expect(page.get_by_text("mesures stockées", exact=False)).to_be_visible()
                if run == 1:
                    break
                page.goto("about:blank")
                page.goto(services.ui)
                go("Paramètres")
                page.get_by_role("combobox").first.click()
                page.get_by_text("Capteurs, simulation et import JSON", exact=True).last.click()
                page.get_by_role("tab", name="Acquisition et simulation").click()
            go("Historique")
            picker = page.get_by_test_id("stDateInput")
            expect(picker).to_be_visible()
            # Commit the day in the calendar. Filling the hidden ISO field
            # alone changes the displayed text without notifying Streamlit.
            picker.get_by_role("button").click()
            grid = page.get_by_role("grid")
            day = grid.get_by_role("gridcell", selected=True).inner_text().strip()
            other = "2" if day == "1" else "1"
            grid.get_by_role("gridcell", disabled=False).filter(has_text=re.compile(f"^{other}$")).click()
            empty = page.get_by_text("Aucune donnée pour cette journée.", exact=False)
            expect(empty).to_be_visible()
            expect(button("Exporter CSV")).to_have_count(0)
            picker.get_by_role("button").click()
            grid.get_by_role("gridcell", disabled=False).filter(has_text=re.compile(f"^{day}$")).click()
            expect(empty).to_have_count(0)
            expect(page.get_by_text("54 mesures", exact=False)).to_be_visible()
            with page.expect_download() as download:
                button("Exporter CSV").click()
            target = Path(f"reports/{browser_name}.csv")
            download.value.save_as(target)
            with target.open(encoding="utf-8-sig") as stream:
                rows = list(csv.DictReader(stream, delimiter=";"))
            readings = [r["Identifiant"] for r in rows if r["Section"] == "Mesure"]
            assert len(set(readings)) == len(readings) == 54
            assert {"ACCEPT", "REJECT"} <= {r["Type ou état"] for r in rows if r["Section"] == "Décision"}
            page.goto("about:blank")
            services.stop()
            services.launch()
            page.goto(services.ui)
            expect(page.get_by_text("Planning actif", exact=True).first).to_be_visible()
            assert active() == chosen
            go("Historique")
            expect(button("Exporter CSV")).to_be_visible()
            expect(page.get_by_text("54 mesures", exact=False)).to_be_visible()
            with page.expect_download() as after:
                button("Exporter CSV").click()
            with after.value.path().open(encoding="utf-8-sig") as stream:
                assert list(csv.DictReader(stream, delimiter=";")) == rows
        except Exception:
            Path(f"reports/{browser_name}-aria.txt").write_text(
                page.locator("body").aria_snapshot(), encoding="utf8"
            )
            page.screenshot(path=f"reports/{browser_name}.png")
            Path(f"reports/{browser_name}.txt").write_text(page.locator("body").inner_text(), encoding="utf8")
            raise
        finally:
            browser.close()


def test_m2_portfolio_through_both_pages(services):
    """Exercise the running queue without sending synthetic messages to a public broker."""
    browser_name = os.getenv("BROWSER", "chromium")
    with sync_playwright() as pw, httpx.Client(base_url=services.api, timeout=60, trust_env=False) as client:

        def post(path, body):
            response = client.post(path, json=body)
            response.raise_for_status()
            return response.json()

        def get(path):
            return client.get(path).raise_for_status().json()

        initial = post("/schedules/generate", {"method": "EDD"})["id"]
        post(f"/schedules/{initial}/accept", {"comment": "Planning initial"})
        start = datetime.now(UTC) - timedelta(seconds=4)
        readings = [
            {
                "machine_id": machine,
                "source": "WOKWI",
                "id": f"qa-{machine}-{i}",
                "timestamp": (start + timedelta(seconds=i)).isoformat(),
                "time": 0,
                "temperature_c": 62 + index,
                "vibration_mm_s": 2.0,
                "running": machine != "M2",
            }
            for i in range(3)
            for index, machine in enumerate(("M1", "M2", "M3", "M4"))
        ]
        payload = {"readings": readings, "policy_mode": "AUTO_STOP"}
        assert post("/telemetry/ingest", payload)["created"] == 12
        assert post("/telemetry/ingest", payload)["duplicates"] == 12
        (event,) = get("/events")
        assert event["payload"]["resource_id"] == "M2"
        assert get("/automation/live")["connected"] is False
        browser = getattr(pw, browser_name).launch(headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 1000}, locale="fr-FR")
        page.set_default_timeout(60000)
        try:
            page.goto(services.ui)
            page.get_by_role("link", name="Replanification", exact=True).first.click()
            reject = page.get_by_role("button", name="Rejeter", exact=True)
            expect(reject).to_be_visible(timeout=90000)
            first = get("/automation")["version"]
            assert first["configuration"]["rl"]["dqn"]["version"]
            assert first["configuration"]["rl"]["workshop"]["down_M2"] == 1
            assert get("/schedules/current")["id"] == initial
            reject.click()
            expect(page.get_by_text("Proposition rejetée.", exact=False)).to_be_visible(timeout=30000)
            page.get_by_role("link", name="Pilotage automatique", exact=True).first.click()
            expect(page.get_by_text("Tentative 2", exact=True)).to_be_visible(timeout=90000)
            second = get("/automation")["version"]
            assert first["configuration"]["fingerprint"] != second["configuration"]["fingerprint"]
            assert get("/schedules/current")["id"] == initial
            page.get_by_role("button", name="Accepter et appliquer", exact=True).click()
            expect(page.get_by_text("Moteur RL · Surveillance", exact=True)).to_be_visible(timeout=30000)
            assert get("/schedules/current")["id"] == second["id"]
            assert {v["state"] for v in get("/automation")["history"]} == {"ACCEPTED", "REJECTED"}
            assert len(get("/events")) == 1
        except Exception:
            page.screenshot(path=f"reports/{browser_name}-m2.png")
            Path(f"reports/{browser_name}-m2.txt").write_text(
                page.locator("body").inner_text(), encoding="utf8"
            )
            raise
        finally:
            browser.close()
