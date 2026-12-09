"""#1376 im Browser: der Einrichtungsdialog merkt den erreichten Schritt je
Profil; ein Neuladen beginnt nicht wieder bei Schritt 1. Der Test wartet auf
Zustaende (Datenbank, aktive Schaltflaeche), nicht auf Zeit."""
from __future__ import annotations

import os
import socket
import threading
import time
import urllib.request

import pytest
import uvicorn

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import Error as PlaywrightError  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

AKTIV = "button.glass-tab-active"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def server(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent.database import Database
    import bewerbungs_assistent.dashboard as dash

    db = Database(db_path=tmp_path / "test.db")
    db.initialize()
    assert str(tmp_path) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    pid = db.create_profile("Erika Musterfrau", "erika@example.com")
    db.set_user_preference(f"profile_onboarding_started_{pid}", True)
    db.set_user_preference(f"profile_onboarding_completed_{pid}", False)
    db.set_user_preference(f"profile_onboarding_dismissed_{pid}", False)
    dash._db = db
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(dash.app, host="127.0.0.1", port=port, log_level="warning"))
    srv.install_signal_handlers = lambda: None
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(100):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=1)
            break
        except Exception:
            time.sleep(0.1)
    yield f"http://127.0.0.1:{port}", db, pid
    srv.should_exit = True
    t.join(timeout=10)
    dash._db = None
    db.close()
    os.environ.pop("BA_DATA_DIR", None)


@pytest.fixture(scope="module")
def browser():
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch(headless=True)
            yield b
            b.close()
    except PlaywrightError as exc:
        pytest.skip(f"Playwright/Chromium nicht verfuegbar: {exc}")


def _geladen(page):
    """Zustand abwarten: der Dialog hat seine Daten (auch den gemerkten Schritt) gelesen."""
    page.locator("#profile-onboarding-overlay").wait_for(state="visible", timeout=10000)
    page.locator("#profile-onboarding-overlay", has_text="Onboarding wird vorbereitet").wait_for(
        state="detached", timeout=10000)


def _oeffnen(page, url):
    page.goto(url, wait_until="domcontentloaded")
    _geladen(page)


def _gemerkt(page, schluessel, wert_js):
    page.wait_for_function(
        "async ([k, w]) => (await (await fetch('/api/user-preferences/' + k)).json()).value === w",
        arg=[schluessel, wert_js], timeout=10000)


def _aktiver_schritt(page, text):
    page.locator(f"#profile-onboarding-overlay {AKTIV}", has_text=text).wait_for(state="visible", timeout=10000)


def test_der_erreichte_schritt_ueberlebt_das_neuladen(browser, server):
    url, db, pid = server
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    try:
        _oeffnen(page, url)
        _aktiver_schritt(page, "1. Unterlagen")
        page.locator("#profile-onboarding-overlay button", has_text="3. Quellen").click()
        _aktiver_schritt(page, "3. Quellen")
        # Zustand abwarten: der Schritt steht in der Datenbank
        _gemerkt(page, f"profile_onboarding_step_{pid}", "sources")
        assert db.get_user_preference(f"profile_onboarding_step_{pid}") == "sources"
        page.reload(wait_until="domcontentloaded")
        _geladen(page)
        _aktiver_schritt(page, "3. Quellen")
    finally:
        page.close()


@pytest.mark.parametrize("wert", ["unsinn", "", 7])
def test_ungueltiger_wert_faellt_auf_den_ersten_schritt_zurueck(browser, server, wert):
    url, db, pid = server
    db.set_user_preference(f"profile_onboarding_step_{pid}", wert)
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    try:
        _oeffnen(page, url)
        _aktiver_schritt(page, "1. Unterlagen")
    finally:
        page.close()


def test_fremder_schritt_eines_anderen_profils_zaehlt_nicht(browser, server):
    url, db, pid = server
    db.set_user_preference(f"profile_onboarding_step_fremdes-profil", "jobs")
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    try:
        _oeffnen(page, url)
        _aktiver_schritt(page, "1. Unterlagen")
    finally:
        page.close()


def test_escape_schliesst_den_einrichtungsdialog_wie_der_knopf(browser, server):
    """#1376: Escape schliesst den Dialog und merkt das wie "Schliessen" (dieselbe Funktion onDismiss)."""
    url, db, pid = server
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    try:
        _oeffnen(page, url)
        _aktiver_schritt(page, "1. Unterlagen")
        page.keyboard.press("Escape")
        page.locator("#profile-onboarding-overlay").wait_for(state="detached", timeout=10000)
        page.wait_for_function(
            "async (k) => (await (await fetch('/api/user-preferences/' + k)).json()).value === true",
            arg=f"profile_onboarding_dismissed_{pid}", timeout=10000)
    finally:
        page.close()


def test_escape_in_einem_feld_des_dialogs_bricht_nur_das_feld_ab():
    """Ein Feld, das Escape selbst verbraucht (Skill bearbeiten), schliesst den Dialog nicht mit."""
    from pathlib import Path
    ui = (Path(__file__).resolve().parent.parent / "frontend" / "src" / "components" / "ui.jsx").read_text(encoding="utf-8")
    teil = ui[ui.index("export function useDialogFokus"):]
    teil = teil[:teil.index("escapeRef.current?.()")]
    assert "event.defaultPrevented" in teil


def _app_bereit(page):
    """Zustand abwarten: Profil und Einrichtungs-Merker sind gelesen. Beides setzt dieselbe Aktualisierung
    (refreshChrome); steht der Profilname im Kopf, stuende auch ein Dialog schon da."""
    page.locator("button[aria-label='Hilfe & Support']").first.wait_for(state="visible", timeout=10000)
    page.get_by_text("Erika Musterfrau").first.wait_for(state="visible", timeout=10000)


@pytest.mark.parametrize("abschluss", ["Schließen", "Escape"])
def test_nach_dem_durchlauf_bleibt_der_dialog_zu_und_die_hilfe_oeffnet_ihn(browser, server, abschluss):
    """#1376 (Entscheidung 09.12.2026): nach einem kompletten Durchlauf bleibt der Dialog zu, auch nach dem
    Neuladen und auch, wenn Claude danach Fortschritt meldet; die Hilfe öffnet ihn wieder."""
    url, db, pid = server
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    try:
        _oeffnen(page, url)
        page.locator("#profile-onboarding-overlay button", has_text="4. Jobsuche").click()
        _aktiver_schritt(page, "4. Jobsuche")
        if abschluss == "Escape":
            page.keyboard.press("Escape")
        else:
            page.locator("#profile-onboarding-overlay button", has_text="Schließen").click()
        page.locator("#profile-onboarding-overlay").wait_for(state="detached", timeout=10000)
        _gemerkt(page, f"profile_onboarding_dismissed_{pid}", True)

        # Claude meldet Fortschritt aus dem Gespraech (bis 1.9.0-beta.1 oeffnete das den Dialog wieder).
        import asyncio
        import logging
        from fastmcp import FastMCP
        from bewerbungs_assistent.tools import register_all
        mcp = FastMCP("PBP #1376 Browser")
        register_all(mcp, db, logging.getLogger("test.1376b"))

        async def lauf():
            t = await mcp.get_tool("kennlerngespraech_abschliessen")
            return await t.run({})
        # Playwright (sync) haelt im Testfaden eine Ereignisschleife; das Werkzeug laeuft deshalb in einem eigenen Faden.
        faden = threading.Thread(target=lambda: asyncio.run(lauf()))
        faden.start()
        faden.join(timeout=30)
        assert db.get_user_preference(f"profile_onboarding_conversation_{pid}") == "complete"

        page.reload(wait_until="domcontentloaded")
        _app_bereit(page)
        # Der Zustand "Profil und Merker gelesen" steht am Schritt-Leisten-Punkt; der Dialog darf nicht kommen.
        page.wait_for_function(
            "async (k) => (await (await fetch('/api/user-preferences/' + k)).json()).value === true",
            arg=f"profile_onboarding_dismissed_{pid}", timeout=10000)
        assert page.locator("#profile-onboarding-overlay").count() == 0

        page.locator("button[aria-label='Hilfe & Support']").first.click()
        page.locator("[data-hilfe-einrichtung] button", has_text="Einrichtung öffnen").click()
        _geladen(page)
        _aktiver_schritt(page, "4. Jobsuche")
    finally:
        page.close()


def test_nach_dem_abschluss_oeffnet_die_hilfe_den_dialog(browser, server):
    """Auch eine abgeschlossene Einrichtung laesst sich ueber die Hilfe noch einmal ansehen."""
    url, db, pid = server
    db.set_user_preference(f"profile_onboarding_completed_{pid}", True)
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    try:
        page.goto(url, wait_until="domcontentloaded")
        _app_bereit(page)
        assert page.locator("#profile-onboarding-overlay").count() == 0
        page.locator("button[aria-label='Hilfe & Support']").first.click()
        page.locator("[data-hilfe-einrichtung] button", has_text="Einrichtung öffnen").click()
        _geladen(page)
    finally:
        page.close()
