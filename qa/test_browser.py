"""Scénario utilisateur sur deux processus redémarrables."""
import csv
import os
from pathlib import Path

import httpx
from playwright.sync_api import expect, sync_playwright


def test_browser(services):
    browser_name = os.getenv("BROWSER", "chromium")
    with sync_playwright() as pw, httpx.Client(base_url=services.api, timeout=60, trust_env=False) as client:
        browser = getattr(pw, browser_name).launch(headless=True)
        page = browser.new_page(viewport={"width":1600,"height":1000},locale="fr-FR")
        page.set_default_timeout(60000)
        expect.set_options(timeout=60000)

        def button(name):
            return page.get_by_role("button", name=name, exact=True)

        def go(name):
            page.get_by_role("link",name=name,exact=True).first.click()
            expect(page.get_by_role("heading",name=name,exact=True).first).to_be_visible()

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
            expect(page.get_by_text("Détails techniques",exact=True)).to_be_visible()
            page.get_by_test_id("stStatusWidget").wait_for(state="hidden")
            old = page.get_by_test_id("stCheckbox").element_handle()
            button("Rejeter").press("Enter")
            expect(page.get_by_text("Proposition rejetée.",exact=False)).to_be_visible()
            assert active() == initial
            page.wait_for_function("node => !node.isConnected",arg=old)
            expect(page.get_by_text("Détails techniques",exact=True)).to_be_visible()
            confirm("Je confirme le remplacement du planning actif.")
            expect(button("Accepter le nouveau planning")).to_be_enabled()
            button("Accepter le nouveau planning").press("Enter")
            expect(page.get_by_text("Aucune panne à traiter.",exact=False)).to_be_visible()
            chosen = active()
            assert chosen != initial
            go("Paramètres")
            page.get_by_role("combobox").first.click()
            page.get_by_text("Capteurs, simulation et import JSON",exact=True).last.click()
            page.get_by_role("tab", name="Acquisition et simulation").click()
            for run in range(2):
                button("Simuler et ingérer les mesures").click()
                expect(page.get_by_text("mesures stockées",exact=False)).to_be_visible()
                if run == 1:
                    break
                page.goto("about:blank")
                page.goto(services.ui)
                go("Paramètres")
                page.get_by_role("combobox").first.click()
                page.get_by_text("Capteurs, simulation et import JSON",exact=True).last.click()
                page.get_by_role("tab", name="Acquisition et simulation").click()
            go("Historique")
            date = page.get_by_test_id("stDateInput").locator("input")
            expect(date).to_be_visible()
            day = date.input_value()
            for value in ("2001-01-01",day):
                date.fill(value)
                date.press("Tab")
                if value != day:
                    expect(page.get_by_text("Aucune donnée pour cette journée.",exact=False)).to_be_visible()
            with page.expect_download() as download:
                button("Exporter CSV").click()
            target = Path(f"reports/{browser_name}.csv")
            download.value.save_as(target)
            with target.open(encoding="utf-8-sig") as stream:
                rows = list(csv.DictReader(stream,delimiter=";"))
            assert sum(r["Section"]=="Mesure" for r in rows) >= 54
            assert {"ACCEPT","REJECT"} <= {r["Type ou état"] for r in rows if r["Section"]=="Décision"}
            page.goto("about:blank")
            services.stop()
            services.launch()
            page.goto(services.ui)
            expect(page.get_by_text("Planning actif",exact=True).first).to_be_visible()
            assert active() == chosen
            go("Historique")
            expect(button("Exporter CSV")).to_be_visible()
        except Exception:
            page.screenshot(path=f"reports/{browser_name}.png")
            Path(f"reports/{browser_name}.txt").write_text(page.locator("body").inner_text(),encoding="utf8")
            raise
        finally:
            browser.close()
