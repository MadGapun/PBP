"""#1368 E1 und #1266 B4 im Browser, gegen das GEBAUTE Bundle. Wartet auf Zustaende, nicht auf Zeit.

E1: nach "Passt nicht" rueckt die Auswahl auf die naechste Stelle; "Rueckgaengig" setzt die Stelle an ihren
alten Platz zurueck. B4: die Karte traegt EINEN Satz (kein zweites Daumen-Abzeichen) und EINE Hauptaktion;
"Passt nicht" ist kein roter Knopf.
"""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import expect  # noqa: E402

from test_1365_schritt_leiste_browser import _einrichtung_zu, browser, live  # noqa: E402,F401


def _stellen(page, u):
    page.goto(u.url + "/#stellen", wait_until="domcontentloaded")
    page.locator("#page-stellen").wait_for(state="visible")
    page.locator("[data-stellenkarte]").first.wait_for(timeout=15000)


def _titel(karte):
    return karte.locator("h2").inner_text()


def test_e1_auswahl_rueckt_weiter_und_rueckgaengig_setzt_an_den_alten_platz(live, browser):
    u = live
    u.profil_voll(); u.suchbegriffe(); u.quellen("bundesagentur"); u.gesucht_vor(0)
    u.stellen(3)
    _einrichtung_zu(u)
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    try:
        _stellen(page, u)
        karten = page.locator("[data-stellenkarte]")
        expect(karten).to_have_count(3, timeout=15000)
        reihenfolge = [_titel(karten.nth(i)) for i in range(3)]
        karten.nth(0).locator("[data-passt-nicht]").click()
        page.get_by_role("button", name="Sonstiges", exact=True).click()
        page.get_by_role("button", name="Aussortieren", exact=True).click()
        expect(karten).to_have_count(2, timeout=15000)
        # die Auswahl steht auf der Stelle, die darunter lag
        markiert = page.locator("[data-stellenkarte].job-card-highlight")
        expect(markiert).to_have_count(1, timeout=15000)
        assert _titel(markiert) == reihenfolge[1]
        # Rueckgaengig: wieder oben, an ihrem Platz
        page.locator("[data-toast-bereich]").get_by_role("button", name="Rückgängig").click()
        expect(karten).to_have_count(3, timeout=15000)
        assert [_titel(karten.nth(i)) for i in range(3)] == reihenfolge
    finally:
        page.close()


def test_b4_ein_satz_und_eine_hauptaktion(live, browser):
    u = live
    u.profil_voll(); u.suchbegriffe(); u.quellen("bundesagentur"); u.gesucht_vor(0)
    u.stellen(1)
    _einrichtung_zu(u)
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    try:
        _stellen(page, u)
        karte = page.locator("[data-stellenkarte]").first
        expect(karte.locator("[data-kernaussage]")).to_have_count(1)
        expect(karte.locator("[data-kernaussage]")).not_to_contain_text("ungeprüft:")
        expect(karte.locator('[data-hauptaktion="ja"]')).to_have_count(1)
        passt_nicht = karte.locator("[data-passt-nicht]")
        expect(passt_nicht).to_have_count(1)
        assert "bg-coral" not in (passt_nicht.get_attribute("class") or "")
    finally:
        page.close()
