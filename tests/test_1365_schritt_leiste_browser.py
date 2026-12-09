"""#1365 im Browser: die Schritt-Leiste auf Start- und Stellenseite zeigt in jeder Lage denselben aktuellen Schritt wie
profil_status, einen Hauptknopf (erster Weg der Fuehrung) und ein Ziel je Punkt. Gegen das GEBAUTE Bundle; der Test
wartet auf Zustaende (Attribute der Leiste, Seite sichtbar), nicht auf Zeit."""
from __future__ import annotations

import socket
import threading
import time
import urllib.request
from pathlib import Path

import pytest
import uvicorn

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import Error as PlaywrightError  # noqa: E402
from playwright.sync_api import expect  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

from _fuehrung_lage import Umgebung  # noqa: E402

WURZEL = Path(__file__).resolve().parent.parent
FRONTEND = WURZEL / "frontend" / "src"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def live():
    u = Umgebung()
    import bewerbungs_assistent.dashboard as dash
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
    u.url = f"http://127.0.0.1:{port}"
    yield u
    srv.should_exit = True
    t.join(timeout=10)
    dash._db = None
    u.schliessen()


@pytest.fixture(scope="module")
def browser():
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch(headless=True)
            yield b
            b.close()
    except PlaywrightError as exc:
        pytest.skip(f"Playwright/Chromium nicht verfuegbar: {exc}")


def _einrichtung_zu(u):
    """Der Einrichtungsdialog soll die Leiste nicht verdecken (er ist nicht Gegenstand dieses Tests)."""
    pid = u.db.get_profile()["id"]
    for k, v in (("started", True), ("completed", True), ("dismissed", True)):
        u.db.set_user_preference(f"profile_onboarding_{k}_{pid}", v)


def _claude_stufe(u):
    """profil_status in einem eigenen Faden: Playwright (sync) haelt in diesem eine Ereignisschleife offen."""
    erg = {}
    t = threading.Thread(target=lambda: erg.update(s=u.werkzeug("profil_status").get("naechste_stufe")))
    t.start()
    t.join(timeout=60)
    return erg.get("s")


def _leiste(page, ort, stufe):
    leiste = page.locator(f'[data-schritt-leiste="{ort}"]')
    expect(leiste).to_have_attribute("data-stufe", stufe, timeout=15000)
    return leiste


def _pruefen(page, u, ort, erwartet):
    f = u.fuehrung()
    assert f["stage"] == erwartet
    leiste = _leiste(page, ort, erwartet)
    aktuell = [k for k in f["kette"] if k["zustand"] == "aktuell"][0]
    punkt = leiste.locator('[data-schritt-punkt][aria-current="step"]')
    expect(punkt).to_have_count(1)
    expect(punkt).to_have_attribute("data-schritt-punkt", aktuell["id"])
    # Zustand nicht nur ueber Farbe: Zeichen im Text und Wort im Etikett
    assert "jetzt dran" in punkt.get_attribute("aria-label")
    for k in f["kette"]:
        if k["zustand"] == "erledigt":
            expect(leiste.locator(f'[data-schritt-punkt="{k["id"]}"]')).to_contain_text("✓")
    haupt = leiste.locator('[data-schritt-weg="haupt"]')
    expect(haupt).to_have_text(f["wege"][0]["label"])
    return f, leiste


def test_jede_lage_auf_start_und_stellenseite(live, browser):
    u = live
    u.profil_voll()
    u.quellen("bundesagentur")
    _einrichtung_zu(u)
    status = u.client.get("/api/status").json()
    claude_aus = (status.get("mcp_connection") or {}).get("status") == "disconnected"
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    try:
        lagen = []

        # 1. Suchbegriffe fehlen -> Einrichten ist dran; der Knopf fuehrt zu den Suchbegriffen
        page.goto(u.url + "/#dashboard", wait_until="domcontentloaded")
        f, leiste = _pruefen(page, u, "start", "suchbegriffe")
        lagen.append(f["stage"])
        assert _claude_stufe(u) == "suchbegriffe"
        leiste.locator('[data-schritt-weg="haupt"]').click()
        page.wait_for_function("() => location.hash.startsWith('#suche')", timeout=15000)
        page.locator("#page-profil").wait_for(state="visible", timeout=15000)

        # 2. Nie gesucht -> Suchen ist dran (der Knopf startete einen echten Lauf: nur Etikett pruefen)
        u.suchbegriffe()
        page.goto(u.url + "/#dashboard", wait_until="domcontentloaded")
        page.reload(wait_until="domcontentloaded")
        f, leiste = _pruefen(page, u, "start", "jobsuche_erneuern")
        lagen.append(f["stage"])
        if not claude_aus:
            expect(leiste.locator('[data-schritt-weg="neben"]')).to_have_text("Jobsuche mit Claude")

        # 3. Stellen ohne Entscheidung -> Sichten, auf beiden Seiten; der Punkt fuehrt in die Liste
        u.gesucht_vor(0)
        u.stellen(3)
        page.reload(wait_until="domcontentloaded")
        f, leiste = _pruefen(page, u, "start", "sichten")
        lagen.append(f["stage"])
        assert _claude_stufe(u) == "sichten"
        if claude_aus:
            expect(leiste.locator('[data-schritt-weg="neben"]')).to_have_count(0)
        else:
            expect(leiste.locator('[data-schritt-weg="neben"]')).to_have_text("Mit Claude sichten")
        # bedienbar mit der Tastatur: Fokus auf den Punkt, Enter
        leiste.locator('[data-schritt-punkt="sichten"]').focus()
        page.keyboard.press("Enter")
        page.locator("#page-stellen").wait_for(state="visible", timeout=15000)
        _pruefen(page, u, "stellen", "sichten")

        # 4. Ueberfaellige Nachfassung -> Nachfassen, auf beiden Seiten
        u.nachfassung(-1)
        page.reload(wait_until="domcontentloaded")
        page.locator("#page-stellen").wait_for(state="visible", timeout=15000)
        f, _ = _pruefen(page, u, "stellen", "nachfassen")
        lagen.append(f["stage"])
        page.goto(u.url + "/#dashboard", wait_until="domcontentloaded")
        page.reload(wait_until="domcontentloaded")
        _pruefen(page, u, "start", "nachfassen")
        assert lagen == ["suchbegriffe", "jobsuche_erneuern", "sichten", "nachfassen"]
    finally:
        page.close()


def test_eingeklappt_bleibt_der_aktuelle_punkt_und_der_zustand_ueberlebt_das_neuladen(live, browser):
    u = live
    u.profil_voll(); u.suchbegriffe(); u.quellen("bundesagentur"); u.gesucht_vor(0); u.stellen(2)
    _einrichtung_zu(u)
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    try:
        page.goto(u.url + "/#dashboard", wait_until="domcontentloaded")
        leiste = _leiste(page, "start", "sichten")
        expect(leiste.locator("[data-schritt-punkt]")).to_have_count(6)
        leiste.locator("[data-schritt-umschalten]").click()
        expect(leiste).to_have_attribute("data-eingeklappt", "ja")
        expect(leiste.locator("[data-schritt-punkt]")).to_have_count(1)
        expect(leiste.locator('[data-schritt-punkt="sichten"]')).to_have_count(1)
        expect(leiste.locator('[data-schritt-weg="haupt"]')).to_have_count(1)
        page.reload(wait_until="domcontentloaded")
        leiste = _leiste(page, "start", "sichten")
        expect(leiste).to_have_attribute("data-eingeklappt", "ja")
    finally:
        page.close()


# ── Waechter ohne Browser ──

def test_zwei_leisten_zwei_namen():
    """Die Weg-Leiste (#1171, ein Fall) und die Schritt-Leiste (#1365, der ganze Weg) gibt es beide; jede nennt die andere."""
    weg = (FRONTEND / "components" / "WegLeiste.jsx").read_text(encoding="utf-8-sig")
    schritt = (FRONTEND / "components" / "SchrittLeiste.jsx").read_text(encoding="utf-8-sig")
    assert "WegLeiste" in schritt and "#1171" in schritt
    assert (FRONTEND / "lib" / "wegleiste.js").exists() and (FRONTEND / "lib" / "schrittLeiste.js").exists()
    assert "Weg-Leiste" in (FRONTEND / "lib" / "schrittLeiste.js").read_text(encoding="utf-8-sig")
    assert "export default function WegLeiste" in weg


def test_die_stellenseite_rechnet_keine_eigene_stufe():
    seite = (FRONTEND / "pages" / "JobsPage.jsx").read_text(encoding="utf-8-sig")
    rumpf = seite[seite.index("const jobsGuidance = (() => {"):]
    rumpf = rumpf[:rumpf.index("})();")]
    for alt in ("searchNeedsRefresh", "days_ago", "badge: \"Auf Kurs\"", "badge: \"Noch leer\""):
        assert alt not in rumpf, alt
    assert "chrome.workspace?.readiness" in rumpf
    assert "<SchrittLeiste ort=\"stellen\"" in seite
    assert "<SchrittLeiste ort=\"start\"" in (FRONTEND / "pages" / "DashboardPage.jsx").read_text(encoding="utf-8-sig")


def test_setup_fortsetzen_ist_in_der_leiste_aufgegangen():
    app = (FRONTEND / "App.jsx").read_text(encoding="utf-8-sig")
    import re
    assert re.search(r">\s*Setup fortsetzen\s*<", app) is None
    assert "openProfileOnboarding" in (FRONTEND / "components" / "SchrittLeiste.jsx").read_text(encoding="utf-8-sig")


def test_node_test_in_der_ci():
    ci = (WURZEL / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    assert "node frontend/src/lib/schrittLeiste.test.mjs" in ci
