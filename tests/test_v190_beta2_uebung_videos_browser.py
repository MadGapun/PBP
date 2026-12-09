"""#1419 B1.2 und #1418 Stufe 2 im Browser, gegen das GEBAUTE Bundle.

Der Knopf „Übungsgespräch mit Claude“ steht im Bewerbungs-Detail bei Status interview und kopiert den Auftrag mit der
Kennung der Bewerbung; das Hilfe-Menü hat einen Eintrag „Videos“. Gewartet wird auf Zustände, nicht auf Zeit."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import expect  # noqa: E402

from test_1365_schritt_leiste_browser import _einrichtung_zu, browser, live  # noqa: E402,F401

KOPIEREN = """
(() => {
  window.__kopiert = "";
  Object.defineProperty(navigator, "clipboard", {
    value: { writeText: async (text) => { window.__kopiert = text; } },
    configurable: true,
  });
})();
"""


def test_uebungsgespraech_mit_claude_im_bewerbungs_detail(live, browser):
    u = live
    u.profil_voll()
    aid = u.bewerbung("Sachbearbeitung Einkauf", status="interview")
    _einrichtung_zu(u)
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    page.add_init_script(KOPIEREN)
    try:
        page.goto(f"{u.url}/#bewerbungen/{aid}", wait_until="domcontentloaded")
        knopf = page.get_by_role("button", name="Übungsgespräch mit Claude").last
        knopf.wait_for(state="visible", timeout=15000)
        knopf.click()
        page.wait_for_function("window.__kopiert && window.__kopiert.length > 0", timeout=15000)
        text = page.evaluate("window.__kopiert")
        assert "Übungsgespräch" in text
        assert "Stelle: Sachbearbeitung Einkauf" in text
        assert f"bewerbung_details(bewerbung_id='{aid}')" in text
        assert "ZUERST KLÄREN" not in text
    finally:
        page.close()


def test_kein_uebungsgespraech_vor_dem_gespraech(live, browser):
    u = live
    u.profil_voll()
    aid = u.bewerbung("Sachbearbeitung Einkauf", status="beworben")
    _einrichtung_zu(u)
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    try:
        page.goto(f"{u.url}/#bewerbungen/{aid}", wait_until="domcontentloaded")
        page.get_by_role("button", name="Protokoll drucken").or_(
            page.get_by_role("link", name="Protokoll drucken")).first.wait_for(state="visible", timeout=15000)
        expect(page.get_by_role("button", name="Übungsgespräch mit Claude")).to_have_count(0)
    finally:
        page.close()


def test_hilfe_menue_hat_den_eintrag_videos(live, browser):
    u = live
    u.profil_voll()
    _einrichtung_zu(u)
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    try:
        page.goto(u.url + "/#dashboard", wait_until="domcontentloaded")
        page.get_by_role("button", name="Hilfe & Support").first.click()
        eintrag = page.locator("[data-hilfe-videos]")
        expect(eintrag).to_be_visible(timeout=15000)
        expect(eintrag).to_have_text("Videos")
        expect(eintrag).to_have_attribute("href", "https://www.youtube.com/playlist?list=PLVHo3hIz-Rj4")
        expect(eintrag).to_have_attribute("target", "_blank")
    finally:
        page.close()
