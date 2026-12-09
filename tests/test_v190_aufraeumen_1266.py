"""#1266 B5/B6/B7: Doppeltes und Leeres auf dem Dashboard, interne Kennungen in der Bewerbungsliste, Fachsprache in Hinweisen.

Im Browser gegen das gebaute Bundle (B5, B6) und am Hinweis-Katalog (B7). B3 („Suche & Bewertung“ entschlacken) steckt ganz in
`ProfilePage.jsx` und ist nicht Teil dieses Pakets. Alle Firmen und Personen sind erfunden.
"""
from __future__ import annotations

import os
import re
import socket
import threading
import time
import urllib.request
from datetime import date, timedelta

import pytest
import uvicorn

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import Error as PlaywrightError  # noqa: E402
from playwright.sync_api import expect  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

TITEL = "Disponent Logistik (m/w/d)"
FIRMA = "Beispielwerk GmbH"
KLEIN = {"width": 1366, "height": 768}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def umgebung(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("aufraeumen1266")
    os.environ["BA_DATA_DIR"] = str(tmp)
    from bewerbungs_assistent.database import Database
    import bewerbungs_assistent.dashboard as dash

    db = Database(db_path=tmp / "test.db")
    db.initialize()
    assert str(tmp) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    db.save_profile({"name": "Erika Musterfrau"})
    db.save_jobs([{"hash": "rf001", "title": TITEL, "company": FIRMA, "location": "Musterstadt",
                   "url": "https://karriere.beispielwerk.example/jobs/1", "source": "manuell",
                   "description": "Touren planen. " * 10, "score": 9}])
    aid = db.add_application({"title": TITEL, "company": FIRMA, "status": "beworben", "job_hash": "rf001"})
    db.add_follow_up(aid, (date.today() - timedelta(days=2)).isoformat(), "nachfass")
    dash._db = db
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(dash.app, host="127.0.0.1", port=port, log_level="warning"))
    srv.install_signal_handlers = lambda: None
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(f"{url}/api/status", timeout=1)
            break
        except Exception:
            time.sleep(0.1)
    yield {"url": url, "db": db, "aid": aid}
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


def _seite(browser, url):
    ctx = browser.new_context(viewport=KLEIN)
    page = ctx.new_page()
    page.goto(url, wait_until="load", timeout=30000)
    return ctx, page


def _seite(browser, url, tab):
    ctx = browser.new_context(viewport=KLEIN)
    page = ctx.new_page()
    page.goto(f"{url}/#{tab}", wait_until="load", timeout=30000)
    return ctx, page


def test_b5_dashboard_ohne_doppeltes_und_leeres(browser, umgebung):
    ctx, page = _seite(browser, umgebung["url"], "dashboard")
    try:
        expect(page.locator("[data-kennzahlen]")).to_be_visible(timeout=15000)
        # Kopfleiste: Name und Zahlen, nicht noch einmal der Satz der Schritt-Leiste
        streifen = page.locator("#workspace-strip")
        expect(streifen).to_contain_text("Erika Musterfrau")
        assert streifen.locator(".workspace-headline").count() == 0
        # ohne Gehaltsangabe EINE Kachel statt zwei leerer
        kennzahlen = page.locator("[data-kennzahlen]").inner_text()
        assert "Gehaltsdurchschnitt" not in kennzahlen and "Gehaltsbandbreite" not in kennzahlen
        assert "Gehalt" in kennzahlen
        # eine Stelle ist da (von Hand angelegt): nicht "Noch nie gesucht"
        stand = page.locator("[data-suchstand]")
        expect(stand).to_have_text("Noch kein Suchlauf in PBP")
        # Einklapp-Griffe stehen nicht in einer eigenen Zeile über dem Bereich
        griff = page.locator("[data-bereich-griff]").first
        box_griff = griff.bounding_box()
        box_inhalt = griff.locator("xpath=following-sibling::*[1]").bounding_box()
        assert box_griff["y"] + box_griff["height"] <= box_inhalt["y"] + 1
        assert box_inhalt["y"] - (box_griff["y"] + box_griff["height"]) < 12
        # Offen: die Firma steht in der Nachfass-Zeile nur einmal
        offen = page.get_by_text(re.compile(r"Nachfassen:")).first
        zeile = offen.locator("xpath=ancestor::*[self::li or self::div][1]").inner_text()
        assert zeile.count(FIRMA) == 1, zeile
    finally:
        ctx.close()


def test_b6_bewerbungsliste_ohne_kennungen(browser, umgebung):
    ctx, page = _seite(browser, umgebung["url"], "bewerbungen")
    try:
        expect(page.locator("[data-kennung-kopieren]").first).to_be_attached(timeout=15000)
        text = page.locator("main").inner_text()
        assert umgebung["aid"][:8] not in text, "achtstellige Kennung sichtbar"
        assert "rf001" not in text
        # die Kennung bleibt kopierbar (Symbol mit Namen)
        knopf = page.locator("[data-kennung-kopieren]").first
        assert "Kennung" in (knopf.get_attribute("aria-label") or "")
        # die offene Aktion sagt, was zu tun ist
        expect(page.locator("[data-offene-aktion-art]").first).to_contain_text("Nachfassen:")
        # der allgemeine Lebenslauf heißt so, nicht "CV als DOCX"
        assert "CV als DOCX" not in text
        expect(page.locator("[data-lebenslauf-allgemein]")).to_have_text("Allgemeiner Lebenslauf (Word)")
    finally:
        ctx.close()


FACHSPRACHE = ("Score", "Keyword", "Health-Check", "Backtest", "FACHWERT", "Rahmenwert", "Rahmenbegriff",
               "Tracking", "Reflexionen zahlen", "Gefühlskram", "Routing")


def test_b7_hinweise_ohne_fachsprache():
    from bewerbungs_assistent.services.onboarding_hints import HINT_DEFINITIONS
    for hint in HINT_DEFINITIONS:
        sichtbar = " ".join(str(hint.get(k, "")) for k in ("title", "body", "cta_label"))
        for wort in FACHSPRACHE:
            assert wort not in sichtbar, (hint.get("id"), wort)
