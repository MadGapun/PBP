"""#1368 (kein Ende ohne Anschluss) und #1369 (Einrichten ohne Claude) im Browser, gegen das GEBAUTE Bundle.
Die Tests warten auf Zustaende (Text der Meldung, Knoepfe, Seiten), nicht auf Zeit."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import expect  # noqa: E402

from test_1365_schritt_leiste_browser import _einrichtung_zu, browser, live  # noqa: E402,F401

WURZEL = Path(__file__).resolve().parent.parent
FRONTEND = WURZEL / "frontend" / "src"


def _stellen(page, u):
    page.goto(u.url + "/#stellen", wait_until="domcontentloaded")
    page.locator("#page-stellen").wait_for(state="visible", timeout=15000)


def test_e7_aussortieren_der_letzten_stelle_nennt_den_naechsten_schritt(live, browser):
    u = live
    u.profil_voll(); u.suchbegriffe(); u.quellen("bundesagentur"); u.gesucht_vor(0)
    u.stellen(1)
    _einrichtung_zu(u)
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    try:
        _stellen(page, u)
        page.locator("[data-stellenkarte]").first.wait_for(timeout=15000)
        page.get_by_role("button", name="Passt nicht", exact=True).first.click()
        page.get_by_text("Warum passt diese Stelle nicht?").wait_for(state="visible")
        page.get_by_role("button", name="Sonstiges", exact=True).click()
        page.get_by_role("button", name="Aussortieren", exact=True).click()
        toast = page.locator("[data-toast-bereich]")
        expect(toast).to_contain_text("Alle neuen Stellen sind angesehen. Nächster Schritt:", timeout=15000)
        expect(toast).to_contain_text(u.fuehrung()["headline"])
        expect(toast.get_by_role("button", name="Rückgängig")).to_have_count(1)
    finally:
        page.close()


def test_e1_solange_stellen_warten_bleibt_die_meldung_kurz(live, browser):
    u = live
    u.profil_voll(); u.suchbegriffe(); u.quellen("bundesagentur"); u.gesucht_vor(0)
    u.stellen(2)
    _einrichtung_zu(u)
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    try:
        _stellen(page, u)
        page.locator("[data-stellenkarte]").first.wait_for(timeout=15000)
        page.get_by_role("button", name="Passt nicht", exact=True).first.click()
        page.get_by_role("button", name="Sonstiges", exact=True).click()
        page.get_by_role("button", name="Aussortieren", exact=True).click()
        toast = page.locator("[data-toast-bereich]")
        expect(toast).to_contain_text("Stelle aussortiert.", timeout=15000)
        expect(toast).not_to_contain_text("Nächster Schritt")
    finally:
        page.close()


def test_e3_e5_leere_ansichten_haben_einen_knopf(live, browser):
    u = live
    u.profil_voll(); u.suchbegriffe(); u.quellen("bundesagentur"); u.gesucht_vor(0)
    _einrichtung_zu(u)
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    try:
        _stellen(page, u)
        expect(page.locator("[data-leer-claude]")).to_have_text(re.compile("Jobsuche mit Claude"), timeout=15000)
        page.get_by_role("button", name=re.compile(r"^Aussortiert")).first.click()
        zurueck = page.locator("[data-leer-zurueck]")
        expect(zurueck).to_have_count(1, timeout=15000)
        zurueck.click()
        expect(page.locator("[data-leer-claude]")).to_have_count(1, timeout=15000)
    finally:
        page.close()


def test_1369_profilseite_nennt_was_fehlt_und_fuehrt_hin(live, browser):
    u = live
    u.db.save_profile({"name": "Erika Musterfrau", "email": "test@example.com"})
    _einrichtung_zu(u)
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    try:
        page.goto(u.url + "/#profil", wait_until="domcontentloaded")
        block = page.locator("[data-profil-luecken]")
        expect(block).to_be_visible(timeout=15000)
        knoepfe = block.locator("[data-profil-luecke]")
        # erst, was die Suche braucht
        expect(knoepfe.first).to_contain_text("nötig für die Suche")
        expect(block.locator('[data-profil-luecke="Skills"]')).to_contain_text("Skills fehlt")
        block.locator('[data-profil-luecke="Job-Praeferenzen"]').click()
        page.wait_for_function("() => location.hash.startsWith('#suche')", timeout=15000)
        # ein Anker im Profil: der Klick bringt das Formular in den Blick
        page.goto(u.url + "/#profil", wait_until="domcontentloaded")
        block.locator('[data-profil-luecke="Skills"]').click()
        expect(page.locator("#profil-skills")).to_be_in_viewport(timeout=15000)
    finally:
        page.close()


# ── Waechter ohne Browser ──

def test_e2_jobsuche_status_traegt_den_naechsten_schritt():
    quelle = (WURZEL / "src" / "bewerbungs_assistent" / "tools" / "jobs.py").read_text(encoding="utf-8")
    rumpf = quelle[quelle.index("def jobsuche_status"):]
    rumpf = rumpf[:rumpf.index("\n    @mcp.tool") if "\n    @mcp.tool" in rumpf else len(rumpf)]
    assert "naechster_schritt" in rumpf and "naechste_stufe" in rumpf


def test_1369_show_wizard_hat_keinen_toten_wert_mehr():
    app = (FRONTEND / "App.jsx").read_text(encoding="utf-8-sig")
    assert not re.search(r"const showWizard\s*=", app)


def test_node_tests_in_der_ci():
    ci = (WURZEL / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    assert "node frontend/src/lib/profilLuecken.test.mjs" in ci
