"""#1334 (Rest) im Browser: "Zeitraum erweitern" in der Seitenleiste.

Der letzte Lauf brachte nichts, weil alles aelter als 21 Tage war. Die
Seitenleiste zeigt den Satz mit der Wirkung (42 statt 21 Tage) und den Knopf;
ein Klick speichert ueber den Setzer der Suchkriterien, danach steht
"Jetzt neu suchen" da. Der neue Lauf selbst wird NICHT gestartet (kein Netz).
Der Test wartet auf Zustaende, nicht auf Zeit.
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
from playwright.sync_api import sync_playwright  # noqa: E402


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
    db.set_user_preference(f"profile_onboarding_completed_{pid}", True)
    jid = db.create_background_job("jobsuche", {})
    db.update_background_job(jid, "fertig", 100, "0 Stellen gefunden", result={
        "total": 0, "alter_grenze_tage": 21, "alles_zu_alt": True,
        "bilanz": {"geliefert": 3, "uebergeben": 0, "verluste": {"zu_alt": 3}, "offen": 0}})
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
    yield f"http://127.0.0.1:{port}", db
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


def test_knopf_zeigt_die_wirkung_und_speichert(browser, server):
    url, db = server
    from bewerbungs_assistent.services import suchzeitraum
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    try:
        page.goto(url, wait_until="domcontentloaded")
        box = page.locator("[data-zeitraum-erweitern='angebot']")
        box.wait_for(state="visible", timeout=10000)
        text = box.inner_text()
        assert "42 Tage" in text and "21" in text, text
        box.locator("button", has_text="Zeitraum erweitern").click()
        page.locator("[data-zeitraum-erweitern='erweitert'] button", has_text="Jetzt neu suchen").wait_for(
            state="visible", timeout=10000)
        assert suchzeitraum.gespeichert(db) == 42
        # Neuladen: schon erweitert, der Knopf kommt fuer diesen Lauf nicht wieder.
        page.reload(wait_until="domcontentloaded")
        page.get_by_text("Erika Musterfrau").first.wait_for(state="visible", timeout=10000)
        page.wait_for_function(
            "async () => (await (await fetch('/api/jobsuche/last')).json()).zeitraum_erweitern === null",
            timeout=10000)
        assert page.locator("[data-zeitraum-erweitern]").count() == 0
    finally:
        page.close()
