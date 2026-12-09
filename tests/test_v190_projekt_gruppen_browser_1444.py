"""#1444 Wunsch 3 im Browser, gegen das GEBAUTE Bundle: das Abzeichen an der Karte oeffnet die Details,
dort stehen die anderen Fassungen als Sprung. Drei Fassungen eines Projekts bei drei erfundenen Vermittlern
(`tests/projekt_texte_1444.py`)."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import expect  # noqa: E402

from test_1365_schritt_leiste_browser import _einrichtung_zu, browser, live  # noqa: E402,F401
from projekt_texte_1444 import PROJEKT_KOPIEN  # noqa: E402


def test_abzeichen_oeffnet_details_mit_spruengen(live, browser):
    u = live
    u.profil_voll(); u.suchbegriffe(); u.quellen("bundesagentur"); u.gesucht_vor(0)
    u.db.save_jobs([{"hash": f"pg{i:010d}", "title": f"SAP PLM Berater {i}", "company": f"Vermittler {name}",
                     "location": "Hamburg", "url": f"https://example.com/pg{i}", "source": "bundesagentur",
                     "description": text, "score": 5}
                    for i, (name, text) in enumerate(list(PROJEKT_KOPIEN.items())[:3])])
    _einrichtung_zu(u)
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    try:
        page.goto(u.url + "/#stellen", wait_until="domcontentloaded")
        karte = page.locator("[data-stellenkarte]").first
        marke = karte.locator("[data-projekt-gruppe-marke]")
        expect(marke).to_have_text("Dasselbe Projekt: 2 weitere", timeout=15000)
        marke.click()
        hinweis = page.locator("[data-projekt-gruppe]")
        expect(hinweis).to_have_count(1, timeout=15000)
        expect(hinweis.locator("[data-projekt-gruppe-stelle]")).to_have_count(2)
    finally:
        page.close()
