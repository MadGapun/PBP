"""#1262 (Rest aus #1171): die Weg-Leiste auch für Dokument, Termin, Aufgabe und Mail — im Browser, gegen das gebaute Bundle.

Der Auftrag (Nutzerwort 06.10.2026): jeder Schritt höchstens einen Klick vom nächsten entfernt, die Wege vor und zurück überall am
selben Ort. Mit 1.8.0 hatten Stelle, Bewerbung, Kontakt und Firma die Leiste; Dokument, Termin, Aufgabe und Mail nicht, und der
Rückweg merkte nur einen Schritt (Wegetabelle §5).

Geprüft wird:
* jede der vier Ansichten trägt die Leiste (`data-weg-leiste`), mit Bewerbung, Stelle und Firma als Fällen;
* Dokument → Stelle und Aufgabe → Stelle sind EIN Klick (vorher: erst zur Bewerbung, dann zur Stelle);
* der Rückweg trägt mehrere Schritte: Stelle → Bewerbung → Dokument, dann zweimal „Zurück“ — und man steht wieder bei der Stelle.

Alle Firmen, Personen und Adressen sind erfunden.
"""
from __future__ import annotations

import os
import socket
import threading
import time
import urllib.request
from datetime import date, datetime, timedelta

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
    tmp = tmp_path_factory.mktemp("wege1262")
    os.environ["BA_DATA_DIR"] = str(tmp)
    from bewerbungs_assistent.database import Database
    import bewerbungs_assistent.dashboard as dash

    db = Database(db_path=tmp / "test.db")
    db.initialize()
    assert str(tmp) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    db.save_profile({"name": "Erika Musterfrau"})
    db.save_jobs([{"hash": "wg001", "title": TITEL, "company": FIRMA, "location": "Musterstadt",
                   "url": "https://karriere.beispielwerk.example/jobs/1", "source": "stepstone",
                   "description": "Ihre Aufgaben: Touren planen, Lager steuern. " * 6, "score": 9}])
    aid = db.add_application({"title": TITEL, "company": FIRMA, "status": "interview", "job_hash": "wg001"})
    did = db.add_document({"filename": "Einladung_Gespraech.pdf", "doc_type": "einladung", "extracted_text": "Wir laden Sie ein.",
                           "linked_application_id": aid})
    tid = db.add_task({"titel": "Zeugnis nachreichen", "beschreibung": "an die Personalabteilung", "application_id": aid,
                       "faellig_am": (date.today() + timedelta(days=2)).isoformat()})
    mid = db.add_meeting({"title": "Vorstellungsgespraech", "application_id": aid, "meeting_type": "interview",
                          "meeting_date": (datetime.now() + timedelta(days=4)).strftime("%Y-%m-%dT10:00")})
    db.add_email({"subject": "Eingangsbestaetigung Disponent", "sender": "personal@beispielwerk.example",
                  "recipients": "erika@example.com", "sent_date": datetime.now().isoformat(), "direction": "eingang",
                  "body_text": "Vielen Dank.", "application_id": aid, "detected_status": "eingangsbestaetigung",
                  "detected_status_confidence": 0.9})
    db.add_email({"subject": "Rueckfrage ohne Bezug", "sender": "info@muster.example", "recipients": "erika@example.com",
                  "sent_date": datetime.now().isoformat(), "direction": "eingang", "body_text": "Bitte melden."})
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
    yield {"url": url, "db": db, "aid": aid, "did": did, "tid": tid, "mid": mid}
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


def _faelle(leiste):
    return [x.get_attribute("data-weg-fall") for x in leiste.locator("[data-weg-fall]").all()]


def _zur_stelle_mit_einem_klick(page, leiste):
    leiste.locator("[data-weg-fall='stelle'] button").click()                     # EIN Klick
    stelle = page.locator("[data-weg-leiste='stelle']")
    stelle.wait_for(timeout=15000)
    assert TITEL in page.locator("[role=dialog]").last.inner_text()
    return stelle


def test_dokument_traegt_die_leiste_und_fuehrt_mit_einem_klick_zur_stelle(browser, umgebung):
    ctx, page = _seite(browser, f"{umgebung['url']}/#dokumente/{umgebung['did']}")
    try:
        leiste = page.locator("[data-weg-leiste='dokument']")
        leiste.wait_for(timeout=20000)
        assert _faelle(leiste) == ["bewerbung", "stelle", "firma"]
        assert "Zurück zu Dokumente" in leiste.locator("[data-weg-zurueck]").inner_text()
        stelle = _zur_stelle_mit_einem_klick(page, leiste)
        assert "Zurück zu Dokument: Einladung_Gespraech.pdf" in stelle.locator("[data-weg-zurueck]").inner_text()
    finally:
        ctx.close()


def test_aufgabe_oeffnet_per_adresse_und_fuehrt_mit_einem_klick_zur_stelle(browser, umgebung):
    ctx, page = _seite(browser, f"{umgebung['url']}/#aufgaben/{umgebung['tid']}")
    try:
        leiste = page.locator("[data-weg-leiste='aufgabe']")
        leiste.wait_for(timeout=20000)
        assert _faelle(leiste) == ["bewerbung", "stelle", "firma"]
        assert "Als erledigt markieren" in leiste.locator("[data-weg-haupt]").inner_text()
        stelle = _zur_stelle_mit_einem_klick(page, leiste)
        assert "Zurück zu Aufgabe: Zeugnis nachreichen" in stelle.locator("[data-weg-zurueck]").inner_text()
        # ... und der Rückweg öffnet die Aufgabe wieder
        stelle.locator("[data-weg-zurueck]").click()
        page.locator("[data-weg-leiste='aufgabe']").wait_for(timeout=15000)
    finally:
        ctx.close()


def test_termin_traegt_die_leiste(browser, umgebung):
    ctx, page = _seite(browser, f"{umgebung['url']}/#kalender/{umgebung['mid']}")
    try:
        leiste = page.locator("[data-weg-leiste='termin']")
        leiste.wait_for(timeout=20000)
        assert _faelle(leiste) == ["bewerbung", "stelle", "firma"]
        expect(leiste.locator("[data-weg-haupt]")).to_have_count(0)     # ein Termin erfindet keinen Schritt
        leiste.locator("[data-weg-fall='bewerbung'] button").click()
        bew = page.locator("[data-weg-leiste='bewerbung']")
        bew.wait_for(timeout=15000)
        assert "Zurück zu Termin: Vorstellungsgespraech" in bew.locator("[data-weg-zurueck]").inner_text()
    finally:
        ctx.close()


def test_mail_traegt_die_leiste_mit_zuordnen_oder_den_faellen(browser, umgebung):
    ctx, page = _seite(browser, f"{umgebung['url']}/#dokumente")
    try:
        page.get_by_role("button", name="Rueckfrage ohne Bezug").first.click(timeout=20000)
        leiste = page.locator("[data-weg-leiste='mail']")
        leiste.wait_for(timeout=15000)
        assert _faelle(leiste) == []
        haupt = leiste.locator("[data-weg-haupt]")
        assert "Bewerbung zuordnen" in haupt.inner_text()
        haupt.click()
        assert _warte(lambda: page.evaluate("document.activeElement?.closest('[data-mail-zuordnen]') !== null")), \
            "„Bewerbung zuordnen“ führt zur Auswahl"
        leiste.locator("[data-weg-zurueck]").click()
        expect(page.locator("[data-weg-leiste='mail']")).to_have_count(0)
        page.get_by_role("button", name="Eingangsbestaetigung Disponent").first.click()
        leiste = page.locator("[data-weg-leiste='mail']")
        leiste.wait_for(timeout=15000)
        assert _warte(lambda: _faelle(leiste) == ["bewerbung", "stelle", "firma"]), _faelle(leiste)
        assert "Erkannten Stand übernehmen" in leiste.locator("[data-weg-haupt]").inner_text()
        _zur_stelle_mit_einem_klick(page, leiste)
    finally:
        ctx.close()


def test_der_rueckweg_traegt_mehrere_schritte(browser, umgebung):
    """Stelle → Bewerbung → Dokument, dann zweimal „Zurück“: man steht wieder bei der Stelle (bis 1.9.0-beta.1: in der Liste)."""
    ctx, page = _seite(browser, f"{umgebung['url']}/#stellen/wg001")
    try:
        stelle = page.locator("[data-weg-leiste='stelle']")
        stelle.wait_for(timeout=20000)
        assert _warte(lambda: stelle.locator("[data-weg-fall='bewerbung']").count() == 1)
        stelle.locator("[data-weg-haupt]").click()                                   # Zur Bewerbung
        bew = page.locator("[data-weg-leiste='bewerbung']")
        bew.wait_for(timeout=15000)
        assert _warte(lambda: bew.locator("[data-weg-fall='dokumente']").count() == 1)
        bew.locator("[data-weg-fall='dokumente'] button").click()                    # zum Dokument (ein Dokument: ein Klick)
        dok = page.locator("[data-weg-leiste='dokument']")
        dok.wait_for(timeout=15000)
        assert f"Zurück zu Bewerbung: {TITEL}" in dok.locator("[data-weg-zurueck]").inner_text()
        dok.locator("[data-weg-zurueck]").click()                                    # Zurück 1
        bew = page.locator("[data-weg-leiste='bewerbung']")
        bew.wait_for(timeout=15000)
        assert _warte(lambda: f"Zurück zu Stelle: {TITEL}" in bew.locator("[data-weg-zurueck]").inner_text()), \
            bew.locator("[data-weg-zurueck]").inner_text()
        bew.locator("[data-weg-zurueck]").click()                                    # Zurück 2
        page.locator("[data-weg-leiste='stelle']").wait_for(timeout=15000)
        assert TITEL in page.locator("[role=dialog]").last.inner_text()
    finally:
        ctx.close()


def _warte(bedingung, sekunden=10):
    ende = time.time() + sekunden
    while time.time() < ende:
        try:
            if bedingung():
                return True
        except Exception:
            pass
        time.sleep(0.1)
    return False
