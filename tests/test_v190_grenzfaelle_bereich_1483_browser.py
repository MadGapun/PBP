"""#1483: der Bereich „Grenzfälle“ im Browser, gegen das gebaute Bundle.

Abnahme aus dem Issue, je ein Schritt:

* „Grenzfälle“ steht als eigener Bereich auf dem Dashboard (nicht mehr in der Karte „Stellen zu prüfen“) und in
  „Dashboard anpassen“ als eigener Eintrag mit Häkchen (abschaltbar) und Pfeilen.
* Einklappen: der Kopf zeigt nur die Zahl („3 Grenzfälle“); nach dem Neuladen bleibt er eingeklappt.
* „Stimmt so“ nimmt eine Zeile weg, „Alle bestätigen“ den Rest; die Stellen bleiben aussortiert, Herkunft „ich“.

Gebaut wird mit `cd frontend && pnpm exec vite build`. Wartet auf Zustände, nicht auf Zeit. Alle Firmen sind erfunden.
"""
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
from playwright.sync_api import expect  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

FIRMEN = ["Musterfirma GmbH", "Systemhaus Nord GmbH", "Anlagenbau Sued GmbH"]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def umgebung(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("grenzfaelle1483")
    os.environ["BA_DATA_DIR"] = str(tmp)
    from bewerbungs_assistent.database import Database
    import bewerbungs_assistent.dashboard as dash

    db = Database(db_path=tmp / "test.db")
    db.initialize()
    assert str(tmp) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    db.save_profile({"name": "Erika Musterfrau"})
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
    yield {"url": f"http://127.0.0.1:{port}", "db": db}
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


def _warte(bedingung, sekunden=15):
    ende = time.time() + sekunden
    while time.time() < ende:
        if bedingung():
            return True
        time.sleep(0.2)
    return False


def _grenzfall(db, i, grund="zeitarbeit"):
    h = f"gb{i:04d}"
    db.save_jobs([{"hash": h, "title": f"PLM Berater {i} (m/w/d)", "company": FIRMEN[i % len(FIRMEN)],
                   "location": "Musterstadt", "url": f"https://karriere.beispiel-{i}.example/jobs/{i}",
                   "source": "stepstone", "description": "Engineering-Systeme betreuen. " * 6, "score": 10}])
    assert db.set_job_analysis(h, "BEDINGT", "Fachlich passend.")
    assert db.dismiss_job(h, grund, herkunft="claude", notiz=f"Grenze {i}: Vertragsform nicht in deinen Typen.")
    return h


def _herkunft(db, h):
    return db.connect().execute("SELECT is_active, dismissed_by FROM jobs WHERE hash=?",
                                (db.resolve_job_hash(h),)).fetchone()


def test_eigener_bereich_einklappbar_bestaetigen(browser, umgebung):
    db = umgebung["db"]
    hashes = [_grenzfall(db, i) for i in range(3)]
    # Ein fachlicher Grund ist kein Grenzfall (#1483): diese Stelle steht in der Karte "Stellen zu pruefen".
    _grenzfall(db, 9, grund="falsches_system")

    ctx = browser.new_context(viewport={"width": 1440, "height": 1100})
    page = ctx.new_page()
    try:
        page.goto(f"{umgebung['url']}/#dashboard", wait_until="load", timeout=30000)
        bereich = page.locator("[data-grenzfaelle]")
        bereich.wait_for(timeout=20000)
        expect(bereich.locator("[data-grenzfall]")).to_have_count(3)
        assert "3 Grenzfälle" in bereich.locator("[data-grenzfaelle-kopf]").inner_text()
        karte = page.locator("[data-stellen-zu-pruefen]")
        expect(karte.locator("[data-grenzfall]"), "nicht mehr Teil der Karte").to_have_count(0)
        expect(karte.locator("[data-zu-pruefen-claude]")).to_contain_text("1")

        # Dashboard anpassen: eigener Eintrag, abschaltbar
        page.get_by_role("button", name="Dashboard anpassen — Bereiche an- und abschalten, sortieren").click()
        zeile = page.locator("li", has_text="Grenzfälle").filter(has=page.locator("input[type=checkbox]")).first
        zeile.wait_for(timeout=10000)
        expect(zeile.locator("input[type=checkbox]")).to_be_enabled()
        expect(zeile.locator("input[type=checkbox]")).to_be_checked()
        expect(zeile.get_by_role("button", name="Nach oben")).to_be_enabled()
        page.get_by_role("button", name="Fertig", exact=True).click()

        # Einklappen: nur die Zahl im Kopf, bleibt nach dem Neuladen
        page.get_by_role("button", name="3 Grenzfälle einklappen").click()
        kopf = page.get_by_role("button", name="3 Grenzfälle", exact=True)
        kopf.wait_for(timeout=10000)
        expect(page.locator("[data-grenzfaelle]")).to_have_count(0)
        page.reload(wait_until="load")
        page.get_by_role("button", name="3 Grenzfälle", exact=True).wait_for(timeout=20000)
        expect(page.locator("[data-grenzfaelle]")).to_have_count(0)
        page.get_by_role("button", name="3 Grenzfälle", exact=True).click()
        bereich = page.locator("[data-grenzfaelle]")
        bereich.wait_for(timeout=10000)

        # Stimmt so: eine Zeile weniger, die Stelle bleibt aussortiert und ist jetzt die Entscheidung des Menschen
        erste = bereich.locator("[data-grenzfall]").first
        titel = erste.locator("strong").inner_text()
        erste.locator("[data-grenzfall-stimmt]").click()
        expect(bereich.locator("[data-grenzfall]")).to_have_count(2)
        bestaetigt = next(h for i, h in enumerate(hashes) if f"PLM Berater {i} " in titel + " ")
        z = _herkunft(db, bestaetigt)
        assert (z["is_active"], z["dismissed_by"]) == (0, "ich")

        # Alle bestaetigen: der Bereich ist leer und verschwindet
        bereich.locator("[data-grenzfaelle-alle]").click()
        expect(page.locator("[data-grenzfaelle]")).to_have_count(0)
        assert _warte(lambda: all(_herkunft(db, h)["dismissed_by"] == "ich" for h in hashes))
        assert all(_herkunft(db, h)["is_active"] == 0 for h in hashes), "bleiben aussortiert"
    finally:
        ctx.close()
