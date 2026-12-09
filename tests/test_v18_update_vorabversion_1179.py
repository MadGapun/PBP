"""Update-Hinweis für Vorabversionen: ein Weg statt „Aktuell“ und kein Knopf (#1179, G89).

Der Nutzer (08.10.2026, Beta 17): „Funktioniert das Auto-Update schon? Ich habe auf ‚Mit einem Klick‘ gestellt, aber ich bekomme nichts zum
Klicken. Ich erwarte, dass ich im Dashboard oder in den Einstellungen irgendwo ‚Update‘ oder ‚installieren‘ sagen kann.“ Die Seitenleiste
nannte „Neue Version verfügbar: v1.8.0-beta.18“; die Update-Seite zeigte „Aktuell“ und keinen Knopf.

Ursache: zwei Auskünfte zur selben Frage. Die allgemeine Prüfung (`GET /api/update-check`) nennt einer Beta-Installation auch neuere Betas; die
feste Quelle des Auto-Updates (`GET /api/auto-update`) kennt nie eine Vorabversion — Vorabversionen werden nie von selbst installiert, und an einer
Beta hängt kein Update-Paket. Die Seitenleiste folgte der ersten, die Update-Seite der zweiten, und die Hinweiszone des Dashboards beiden nicht.

Geprüft wird im Browser gegen das gebaute Bundle (`cd frontend && pnpm exec vite build`, wenn sich das Frontend ändert). Die beiden Auskünfte
kommen aus Attrappen: eine echte GitHub-Veröffentlichung gibt es dafür nicht, und gefragt ist ja, was die Oberfläche aus den zwei Antworten
macht. GitHub selbst wird nie erreicht (die Knöpfe öffnen Adressen dorthin, die Attrappe antwortet). Die Regeln stehen in `lib/autoUpdate.js`
(Node-Test `autoUpdate.test.mjs`); hier: dass die Oberfläche sie auch BENUTZT (DoD 8c).
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from browser_hilfen import einstellungen_reiter  # noqa: E402
import uvicorn

REPO = Path(__file__).resolve().parents[1]
FRONTEND = REPO / "frontend" / "src"

BETA = "1.8.0-beta.17"
NEUERE_BETA = "1.8.0-beta.18"
RELEASE_URL = f"https://github.com/MadGapun/PBP/releases/tag/v{NEUERE_BETA}"
ZIP_URL = f"https://github.com/MadGapun/PBP/archive/refs/tags/v{NEUERE_BETA}.zip"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def umgebung(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("vorab1179")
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
    yield {"url": f"http://127.0.0.1:{port}"}
    srv.should_exit = True
    t.join(timeout=10)
    dash._db = None
    db.close()
    os.environ.pop("BA_DATA_DIR", None)


# ── Attrappen der beiden Auskünfte ────────────────────────────────────────────────────────────────────────────

def _au(laufend=BETA, aktuell=None, neu=None, neustart=False, stufe="hinweis"):
    """So sieht `GET /api/auto-update` einer installierten Fassung aus (Felder wie `lauf.uebersicht`)."""
    aktuell = aktuell or laufend
    return {
        "verfuegbar": True, "grund": "", "laufend": laufend, "stufe": stufe,
        "stufen": ["aus", "hinweis", "auto_meldung", "auto_still"], "vorgaenger_behalten": 3, "installer_aufraeumen": "fragen",
        "gefragt": True, "verlauf": [], "signatur": {"erforderlich": True, "schluessel": ["haupt", "notfall"]},
        "pruefung": {"status": "neu" if neu else "aktuell", "zeit": "2026-10-08T03:05:00+00:00", "text": ""},
        "job": None, "aktuell": aktuell, "installiert": [laufend], "neustart_noetig": neustart, "neu": neu,
        "blockiert": None, "rueckgang": None,
        "fassungen": [{"version": laufend, "bytes": 1_500_000, "laeuft": True, "aktuell": aktuell == laufend, "vorherige": False}],
    }


def _info(neueste=None, laufend=BETA, name=""):
    """So sieht `GET /api/update-check` aus; `neueste=None` heißt: nichts Neues."""
    daten = {
        "current_version": laufend, "latest_version": neueste or laufend, "update_available": bool(neueste),
        "release_url": f"https://github.com/MadGapun/PBP/releases/tag/v{neueste}" if neueste else None,
        "linie": "1.8", "stand": "geprueft", "quelle": "github-liste", "neue_linie": None, "wieder_fragen_nach_s": 3600,
        "geprueft_am": "2026-10-08T03:05:00+00:00", "quellen_versucht": [],
    }
    if neueste:
        daten["release_name"] = name or f"v{neueste}"
    return daten


# ── Browser ──────────────────────────────────────────────────────────────────────────────────────────────────

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import Error as PlaywrightError  # noqa: E402
from playwright.sync_api import expect  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402


@pytest.fixture(scope="module")
def browser():
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch(headless=True)
            yield b
            b.close()
    except PlaywrightError as exc:
        pytest.skip(f"Playwright/Chromium nicht verfuegbar: {exc}")


def _patchen(page, muster, aender):
    """Die echte Antwort holen und nur ändern, was die Lage braucht — der Rest bleibt, wie der Server ihn liefert."""
    def handler(route):
        antwort = route.fetch()
        daten = antwort.json()
        aender(daten)
        route.fulfill(response=antwort, json=daten)
    page.route(muster, handler)


def _seite(browser, umgebung, au, info, *, hash_="dashboard", ruhiges_dashboard=False, anfragen=None, ohne_quellen=False):
    """Öffnet das Dashboard mit den beiden Auskünften aus Attrappen. Gibt (Kontext, Seite) zurück."""
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    # Nie das echte GitHub erreichen: die Knöpfe öffnen Adressen dorthin.
    ctx.route("https://github.com/**", lambda r: r.fulfill(status=200, content_type="text/html", body="<title>Attrappe</title>"))
    page = ctx.new_page()

    def auto_update(route):
        if anfragen is not None:
            anfragen.append((route.request.method, route.request.url))
        if route.request.method == "GET":
            route.fulfill(json=au)
        else:
            route.fulfill(json=au)   # POST …/pruefen und …/einstellungen: die Antwort ist wieder die Übersicht
    page.route("**/api/auto-update", auto_update)
    page.route("**/api/auto-update/**", auto_update)

    def update_check(route):
        if anfragen is not None:
            anfragen.append((route.request.method, route.request.url))
        route.fulfill(json=info)
    page.route("**/api/update-check*", update_check)

    def status(d):
        d["version"] = au["laufend"]
        d["mcp_connection"] = {**(d.get("mcp_connection") or {}), "status": "connected", "version": au["laufend"]}
    _patchen(page, "**/api/status", status)
    if ohne_quellen:
        # Die Lage "keine Quellen" selbst herstellen, statt vom Zustand frueherer Tests abzuhaengen.
        _patchen(page, "**/api/workspace-summary", lambda d: d.update(sources={**(d.get("sources") or {}), "active": 0}))
    if ruhiges_dashboard:
        # Damit vor dem Update-Hinweis nichts anderes steht: Quellen aktiv, die letzte Suche gestern.
        def workspace(d):
            d["sources"] = {**(d.get("sources") or {}), "active": 3}
        _patchen(page, "**/api/workspace-summary", workspace)

        def suche(d):
            d["last_search"] = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds")
            d["status"] = "heute"
        _patchen(page, "**/api/search-status", suche)
    page.goto(f"{umgebung['url']}/#{hash_}", wait_until="load", timeout=30000)
    page.wait_for_function("t => !document.body.innerText.includes(t)", arg="wird vorbereitet", timeout=20000)
    return ctx, page


def _zu_den_updates(page):
    """Wie ein Mensch ohne die Meldung der Seitenleiste: Einstellungen, dann „Updates“ im Reiter „Erweitert“."""
    page.locator("button[data-page=einstellungen]").click()
    einstellungen_reiter(page, "Updates")
    page.locator("[data-updates-tab]").wait_for(timeout=15000)
    return page.locator("[data-updates-tab]")


def _neue_seite_nach(ctx, knopf):
    """Klickt `knopf` und gibt die Adresse der Seite zurück, die dadurch aufgeht."""
    with ctx.expect_page(timeout=15000) as neu:
        knopf.click()
    seite = neu.value
    seite.wait_for_load_state("domcontentloaded", timeout=15000)
    adresse = seite.url
    seite.close()
    return adresse


# ── der Fall des Nutzers: Beta 17, und Beta 18 ist erschienen ────────────────────────────────────────────────

def test_seitenleiste_und_update_seite_sagen_bei_einer_neueren_beta_dasselbe(browser, umgebung):
    ctx, page = _seite(browser, umgebung, _au(), _info(NEUERE_BETA))
    try:
        notiz = page.locator('[data-update-stand="neu"]')
        notiz.wait_for(timeout=15000)
        assert notiz.inner_text().strip() == f"Neue Vorabversion verfügbar: v{NEUERE_BETA}", "die Seitenleiste nennt es eine Vorabversion"
        notiz.click()
        tab = page.locator("[data-updates-tab]")
        tab.wait_for(timeout=45000)
        expect(tab.get_by_text(f"Neue Vorabversion: v{NEUERE_BETA}", exact=True)).to_have_count(1)
        expect(tab.get_by_text("Aktuell", exact=True), "„Aktuell“ widerspricht der Meldung der Seitenleiste").to_have_count(0)
        karte = page.locator("[data-updates-vorab]")
        karte.wait_for(timeout=5000)
        text = karte.inner_text()
        assert f"Vorabversion {NEUERE_BETA}" in text
        # #1221: auf einer Vorab-Installation (BETA) gibt es den Schalter - die Karte nennt ihn, statt "nie von selbst"
        assert "Vorabversionen automatisch" in text and "einschaltest" in text, "sie sagt, warum es keinen Installieren-Knopf gibt"
        assert "nie von selbst" not in text
        assert "INSTALLIEREN.bat" in text, "und nennt den Weg"
        expect(karte.get_by_role("button", name="ZIP herunterladen")).to_have_count(1)
        expect(karte.get_by_role("button", name="Veröffentlichung ansehen")).to_have_count(1)
        expect(page.get_by_role("button", name="Jetzt installieren"), "installiert wird eine Vorabversion nie von selbst").to_have_count(0)
    finally:
        ctx.close()


def test_die_knoepfe_fuehren_zum_zip_und_zur_veroeffentlichung(browser, umgebung):
    ctx, page = _seite(browser, umgebung, _au(), _info(NEUERE_BETA))
    try:
        page.locator('[data-update-stand="neu"]').click()
        karte = page.locator("[data-updates-vorab]")
        karte.wait_for(timeout=15000)
        assert _neue_seite_nach(ctx, karte.get_by_role("button", name="ZIP herunterladen")) == ZIP_URL
        assert _neue_seite_nach(ctx, karte.get_by_role("button", name="Veröffentlichung ansehen")) == RELEASE_URL
    finally:
        ctx.close()


def test_das_dashboard_nennt_die_vorabversion_in_der_hinweiszone(browser, umgebung):
    ctx, page = _seite(browser, umgebung, _au(), _info(NEUERE_BETA), ruhiges_dashboard=True)
    try:
        zone = page.locator('[data-hinweiszone="update-vorab"]')
        zone.wait_for(timeout=15000)
        text = zone.inner_text()
        assert f"Neue Vorabversion verfügbar: v{NEUERE_BETA}" in text
        assert "Vorabversionen automatisch einbeziehen" in text and "INSTALLIEREN.bat" in text      # #1221
        assert "nie von selbst" not in text
        expect(page.locator("[data-hinweiszone]"), "höchstens EIN Hinweis").to_have_count(1)
        assert _neue_seite_nach(ctx, zone.get_by_role("button", name="ZIP herunterladen")) == ZIP_URL
        assert _neue_seite_nach(ctx, zone.get_by_role("button", name="Veröffentlichung ansehen")) == RELEASE_URL
    finally:
        ctx.close()


def test_dringenderes_steht_vor_der_vorabversion(browser, umgebung):
    """Ohne aktive Quellen steht der Hinweis zu den Quellen vorn — die Vorabversion drängt sich nicht vor."""
    ctx, page = _seite(browser, umgebung, _au(), _info(NEUERE_BETA), ruhiges_dashboard=False,
                     ohne_quellen=True)
    try:
        # Direkt nach `wait_for` war die Zone in manchen Laeufen kurz weg und kam eine Sekunde spaeter zurueck
        # (gemessen: [] direkt danach, danach eine Zone) - ein Rennen im Test, nicht in der Seite. Darum wird mit
        # `expect` gewartet, das bis zum Zeitlimit wiederholt, statt einmal zu zaehlen. Welche Zone vorn steht,
        # haengt davon ab, ob ein frueherer Test des Moduls Quellen aktiviert hat (`quellen` oder `suche`) -
        # entscheidend ist nur, dass es EINE ist und nicht die Vorabversion.
        from playwright.sync_api import expect
        expect(page.locator('[data-hinweiszone="quellen"]')).to_have_count(1, timeout=15000)
        expect(page.locator('[data-hinweiszone="update-vorab"]')).to_have_count(0)
    finally:
        ctx.close()


# ── nichts Neues, die fertige Version, schon installiert ────────────────────────────────────────────────────────

def test_1225_ohne_antwort_der_quelle_steht_stand_unbekannt_statt_aktuell(browser, umgebung):
    """Dritter Lauf auf dem Werkstatt-PC: „Aktuell“ neben „Die Verbindung zu GitHub hat nicht geklappt“."""
    au = _au()
    au["pruefung"] = {"status": "keine_antwort", "zeit": "2026-10-14T11:25:16+00:00",
                      "text": "Die Verbindung zu GitHub hat nicht geklappt. PBP versucht es später noch einmal."}
    ctx, page = _seite(browser, umgebung, au, _info(None), ruhiges_dashboard=True)
    try:
        page.locator("button[data-page=einstellungen]").wait_for(timeout=15000)
        tab = _zu_den_updates(page)
        tab.get_by_text("Stand unbekannt", exact=True).wait_for(timeout=15000)
        expect(tab.get_by_text("Aktuell", exact=True), "„Aktuell“ widerspricht der Zeile mit dem Grund").to_have_count(0)
        assert "Die Verbindung zu GitHub hat nicht geklappt" in tab.inner_text()
    finally:
        ctx.close()


def test_ohne_neuere_version_steht_aktuell_und_nirgends_eine_meldung(browser, umgebung):
    ctx, page = _seite(browser, umgebung, _au(), _info(None), ruhiges_dashboard=True)
    try:
        page.locator("button[data-page=einstellungen]").wait_for(timeout=15000)
        expect(page.locator('[data-update-stand="neu"]')).to_have_count(0)
        expect(page.locator('[data-hinweiszone="update-vorab"]')).to_have_count(0)
        tab = _zu_den_updates(page)
        expect(tab.get_by_text("Aktuell", exact=True)).to_have_count(1)
        expect(page.locator("[data-updates-vorab]")).to_have_count(0)
    finally:
        ctx.close()


def test_eine_fertige_neue_version_wird_wie_bisher_angeboten(browser, umgebung):
    neu = {"version": "1.8.1", "status": "neu", "auszug": ["Etwas wurde besser."], "groesse": 2_500_000, "frage_faellig": False,
           "zurueckgenommen": False, "zeit": "2026-10-08T03:05:00+00:00", "text": ""}
    ctx, page = _seite(browser, umgebung, _au(laufend="1.8.0", neu=neu), _info("1.8.1", laufend="1.8.0"))
    try:
        notiz = page.locator('[data-update-stand="neu"]')
        notiz.wait_for(timeout=15000)
        assert notiz.inner_text().strip() == "Neue Version verfügbar: v1.8.1", "eine fertige Version ist keine Vorabversion"
        notiz.click()
        tab = page.locator("[data-updates-tab]")
        tab.wait_for(timeout=15000)
        expect(tab.get_by_role("button", name="Jetzt installieren")).to_have_count(1)
        expect(page.locator("[data-updates-vorab]")).to_have_count(0)
    finally:
        ctx.close()


def test_eine_von_hand_installierte_vorabversion_ist_kein_neues_update_mehr(browser, umgebung):
    """beta.18 ist per INSTALLIEREN.bat da und wartet nur auf den Neustart: nichts mehr zum Holen."""
    au = _au(laufend=BETA, aktuell=NEUERE_BETA, neustart=True)
    ctx, page = _seite(browser, umgebung, au, _info(NEUERE_BETA))
    try:
        page.locator("button[data-page=einstellungen]").wait_for(timeout=15000)
        expect(page.locator('[data-update-stand="neu"]')).to_have_count(0)
        assert f"Neustart nötig für v{NEUERE_BETA}" in page.locator("[data-update-neustart]").inner_text()
        _zu_den_updates(page)
        expect(page.locator("[data-updates-vorab]")).to_have_count(0)
    finally:
        ctx.close()


# ── „Jetzt prüfen“ fragt beide Auskünfte ───────────────────────────────────────────────────────────────────────

def test_jetzt_pruefen_fragt_die_feste_quelle_und_die_allgemeine_pruefung(browser, umgebung):
    anfragen: list = []
    ctx, page = _seite(browser, umgebung, _au(), _info(NEUERE_BETA), anfragen=anfragen)
    try:
        page.locator('[data-update-stand="neu"]').click()
        page.locator("[data-updates-tab]").wait_for(timeout=15000)
        anfragen.clear()
        page.get_by_role("button", name="Jetzt prüfen").click()
        # Die Attrappen laufen als Ereignisse der Seite: warten darf nur ÜBER die Seite (page.wait_for_timeout), nie mit
        # time.sleep — sonst bleiben ihre Anfragen unbeantwortet, und die Prüfung sähe nur, dass nichts ankam.
        for _ in range(75):
            if any(m == "POST" and u.endswith("/api/auto-update/pruefen") for m, u in anfragen) \
                    and any("/api/update-check" in u and "frisch=1" in u for _, u in anfragen):
                break
            page.wait_for_timeout(200)
        assert any(m == "POST" and u.endswith("/api/auto-update/pruefen") for m, u in anfragen), anfragen
        assert any("/api/update-check" in u and "frisch=1" in u for _, u in anfragen), \
            "sonst widersprechen sich die beiden Auskünfte bis zur nächsten Abfrage"
    finally:
        ctx.close()


# ── die Verdrahtung (ein Schutz zählt erst, wenn er aufgerufen wird) ──────────────────────────────────────────────

def _lesen(*teile):
    return FRONTEND.joinpath(*teile).read_text(encoding="utf-8-sig")


def test_die_oberflaeche_benutzt_die_regeln_an_allen_drei_orten():
    seite = _lesen("components", "UpdatesTab.jsx")
    assert "vorabNeu(au, updateInfo)" in seite and "data-updates-vorab" in seite
    assert "vorabErklaerung(vorab)" in seite and "VORAB_SCHRITTE.map(" in seite, "Erklärung und Weg werden auch ausgegeben"   # #1221
    assert 'refreshUpdateInfo?.()' in seite, "„Jetzt prüfen“ fragt auch die allgemeine Prüfung"
    leiste = _lesen("components", "Sidebar.jsx")
    assert leiste.count("istVorabversion(brand.updateVersion)") == 2, "beide Fassungen der Meldung (Knopf und Link)"
    dashboard = _lesen("pages", "DashboardPage.jsx")
    assert "vorab: vorabNeu(autoUpdate, updateInfo)" in dashboard
    zone = _lesen("lib", "hinweisZone.js")
    assert "vorab: lage.vorab" in zone and "vorabHinweis(lage.vorab)" in zone
    app = _lesen("App.jsx")
    assert "refreshUpdateInfo: () => setUpdateFrageNr(" in app


def test_die_regeln_gelten_auch_im_node_test():
    """`lib/autoUpdate.js` und `lib/hinweisZone.js` haben je einen Node-Test (in der CI ein eigener Schritt); er läuft hier mit, damit
    auch die Gegenprobe ihn kennt und eine Regel nicht unbemerkt kippt, weil keine Browser-Szene sie berührt."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node nicht verfuegbar")
    for datei in ("autoUpdate.test.mjs", "hinweisZone.test.mjs"):
        r = subprocess.run([node, str(FRONTEND / "lib" / datei)], capture_output=True, text=True, timeout=120,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        assert r.returncode == 0, (datei, r.stdout[-600:], r.stderr[-600:])


def test_die_hilfe_nennt_vorabversionen():
    hilfe = _lesen("lib", "hilfe.js")
    eintrag = hilfe[hilfe.index('q: "PBP bietet kein Update an"'):]
    eintrag = eintrag[:eintrag.index("},")]
    # #1221: der Schalter (#1199) steht in der Antwort, der Weg von Hand bleibt, und "nie" gilt nur noch fuer stabile Installationen
    assert "Vorabversion" in eintrag and "Vorabversionen automatisch" in eintrag and "INSTALLIEREN.bat" in eintrag
    assert "nie auf eine Vorabversion gezogen" in eintrag
    # Gegenprobe vo16: der Satz aus #1179 selbst - eine neuere Vorabversion nennt PBP in der Seitenleiste und in den Einstellungen
    assert "Eine neuere Vorabversion (Beta) nennt PBP in der Seitenleiste und unter Einstellungen" in eintrag


def test_1221_bei_eingeschaltetem_schalter_sagt_die_karte_dass_die_linie_nie_von_selbst_wechselt(browser, umgebung):
    """Der Schalter ist an, die genannte Vorabversion gehört zu einer anderen Linie: „einschalten“ wäre falsch."""
    au = _au()
    au["vorab"] = 1
    au["pruefung"]["vorab"] = True           # #1226: die Prüfung wurde MIT dem Schalter geholt und fand nichts in der Linie
    ctx, page = _seite(browser, umgebung, au, _info("1.9.0-beta.1"))
    try:
        page.locator('[data-update-stand="neu"]').click()
        karte = page.locator("[data-updates-vorab]")
        karte.wait_for(timeout=15000)
        text = karte.inner_text()
        assert "Versionslinie" in text and "einschaltest" not in text, text
        assert "INSTALLIEREN.bat" in text
    finally:
        ctx.close()


def test_1226_nach_dem_einschalten_ohne_neue_pruefung_nennt_die_karte_nicht_die_linie(browser, umgebung):
    """Block E5 (dritter Lauf): Schalter eingeschaltet, die letzte Prüfung kennt ihn noch nicht. „Versionslinie“ wäre falsch:
    ein Klick auf „Jetzt prüfen“ zeigte danach „Jetzt installieren“."""
    au = _au()
    au["vorab"] = 1
    au["pruefung"]["vorab"] = False           # geholt, als der Schalter noch aus war
    ctx, page = _seite(browser, umgebung, au, _info(NEUERE_BETA))
    try:
        page.locator('[data-update-stand="neu"]').click()
        karte = page.locator("[data-updates-vorab]")
        karte.wait_for(timeout=15000)
        text = karte.inner_text()
        assert "Versionslinie" not in text, text
        assert "Jetzt prüfen" in text and "nächsten Prüfung" in text, text
        assert "INSTALLIEREN.bat" in text, "der Weg von Hand bleibt"
    finally:
        ctx.close()


def test_1226_umschalten_in_der_oberflaeche_zeigt_danach_jetzt_installieren(browser, umgebung):
    """Der Weg des Menschen aus Block E5: Schalter an -> die Antwort der Einstellung bringt die neue Prüfung, und die Karte
    zeigt „Jetzt installieren“ statt eines Satzes zur Linie."""
    import json
    au = _au()
    au["pruefung"]["vorab"] = False
    ctx, page = _seite(browser, umgebung, au, _info(NEUERE_BETA))
    try:
        def einstellungen(route):
            if json.loads(route.request.post_data or "{}").get("vorab"):
                au["vorab"] = 1
                au["pruefung"] = {"status": "neu", "version": NEUERE_BETA, "titel": "Probe", "vorab": True,
                                  "zeit": "2026-10-14T12:36:00+00:00", "text": "", "groesse": 2_600_000,
                                  "auszug": ["Etwas ist besser."]}
                au["neu"] = {**au["pruefung"], "frage_faellig": False, "zurueckgenommen": False}
            route.fulfill(json=au)

        page.route("**/api/auto-update/einstellungen", einstellungen)
        tab = _zu_den_updates(page)
        schalter = tab.locator("[data-updates-vorab-schalter]")
        schalter.scroll_into_view_if_needed()
        schalter.click()          # kein check(): der Haken folgt erst der Antwort (gesteuertes Feld)
        neu = tab.locator("[data-updates-neu]")
        neu.wait_for(timeout=15000)
        assert "Jetzt installieren" in neu.inner_text()
        expect(tab.locator("[data-updates-vorab]"), "die Karte „Vorabversion kommt nur von Hand“ ist weg").to_have_count(0)
    finally:
        ctx.close()


def test_1229_die_frage_zum_umschalten_nennt_die_richtung(browser, umgebung):
    """Block E5: „Beim nächsten Start nutzen“ bei einer NEUEREN installierten Fassung ist kein Rückweg."""
    au = _au()
    au["installiert"] = ["1.8.0-beta.16", BETA, NEUERE_BETA]
    au["fassungen"] = [
        {"version": "1.8.0-beta.16", "bytes": 1_500_000, "laeuft": False, "aktuell": False, "vorherige": False},
        {"version": BETA, "bytes": 1_500_000, "laeuft": True, "aktuell": True, "vorherige": False},
        {"version": NEUERE_BETA, "bytes": 1_500_000, "laeuft": False, "aktuell": False, "vorherige": False},
    ]
    ctx, page = _seite(browser, umgebung, au, _info())
    try:
        tab = _zu_den_updates(page)
        knoepfe = tab.get_by_role("button", name="Beim nächsten Start nutzen")
        expect(knoepfe, "für die laufende Fassung gibt es keinen Knopf").to_have_count(2)
        knoepfe.nth(1).click()               # die neuere (Reihenfolge der Liste)
        dialog = page.get_by_role("dialog")
        dialog.wait_for(timeout=15000)
        text = dialog.inner_text()
        assert f"läuft Version {NEUERE_BETA}" in text and "wieder" not in text and "neueren Versionen" not in text, text
        page.get_by_role("button", name="Abbrechen").click()
        knoepfe.nth(0).click()               # die ältere: der Rückweg
        dialog = page.get_by_role("dialog")
        dialog.wait_for(timeout=15000)
        text = dialog.inner_text()
        assert "läuft wieder Version 1.8.0-beta.16" in text and "neueren Versionen" in text, text
    finally:
        ctx.close()


def test_1229_der_verlauf_nennt_den_schritt_nach_vorn_umgeschaltet(browser, umgebung):
    au = _au()
    au["verlauf"] = [
        {"zeit": "2026-10-14T12:40:00+00:00", "version": NEUERE_BETA, "ergebnis": "umgeschaltet", "ausloeser": "klick",
         "grund": f"Auf Wunsch von {BETA} auf {NEUERE_BETA} umgeschaltet."},
        {"zeit": "2026-10-14T12:30:00+00:00", "version": BETA, "ergebnis": "zurueckgeschaltet", "ausloeser": "klick",
         "grund": f"Auf Wunsch zurück von {NEUERE_BETA} auf {BETA}."},
    ]
    ctx, page = _seite(browser, umgebung, au, _info())
    try:
        tab = _zu_den_updates(page)
        verlauf = tab.locator("[data-updates-verlauf]")
        verlauf.wait_for(timeout=15000)
        text = verlauf.inner_text()
        assert "Umgeschaltet" in text and "Zurückgeschaltet" in text, text
        assert "umgeschaltet." in text and f"zurück von {NEUERE_BETA}" in text
    finally:
        ctx.close()


def test_1226_ohne_antwort_der_quelle_ist_die_linie_nicht_belegt(browser, umgebung):
    au = _au()
    au["vorab"] = 1
    au["pruefung"] = {"status": "keine_antwort", "vorab": True, "zeit": "2026-10-14T12:36:00+00:00",
                      "text": "Die Verbindung zu GitHub hat nicht geklappt."}
    ctx, page = _seite(browser, umgebung, au, _info(NEUERE_BETA))
    try:
        page.locator('[data-update-stand="neu"]').click()
        karte = page.locator("[data-updates-vorab]")
        karte.wait_for(timeout=15000)
        assert "Versionslinie" not in karte.inner_text()
    finally:
        ctx.close()


def test_1221_die_erklaerung_der_sicherheit_nennt_den_schalter(browser, umgebung):
    ctx, page = _seite(browser, umgebung, _au(), _info(NEUERE_BETA))
    try:
        page.locator('[data-update-stand="neu"]').click()
        tab = page.locator("[data-updates-tab]")
        tab.wait_for(timeout=45000)
        sicher = tab.locator("text=Wie sicher ist ein Update?").first
        sicher.click()
        text = tab.inner_text()
        assert "Vorabversionen automatisch" in text and "nie eine Vorabversion von selbst" not in text
    finally:
        ctx.close()


# ── #1243: eine abgelehnte Aktion nennt den Grund des Servers statt „HTTP 400“ ────────────────────────────────

def _toasts(page):
    return page.locator("[data-toast-bereich]")


def test_1243_ein_abgelehntes_installieren_nennt_den_grund_statt_http_400(browser, umgebung):
    """Meldung aus dem Beta-Test (17.10.2026): rc.3 -> rc.4, „Jetzt installieren“ endete mit „Das hat nicht geklappt: HTTP 400“.
    Der Server nannte den Grund im Feld `text`; die Oberfläche las nur `error` und die Nachricht des Fehlers (App.jsx)."""
    grund = "Vorabversionen werden nur installiert, wenn „Vorabversionen automatisch“ eingeschaltet ist, und nur auf einer Vorabversion."
    neu = {"version": "1.8.1", "status": "neu", "auszug": ["Etwas wurde besser."], "groesse": 2_500_000, "frage_faellig": False,
           "zurueckgenommen": False, "zeit": "2026-10-08T03:05:00+00:00", "text": ""}
    au = _au(laufend="1.8.0", neu=neu)
    ctx, page = _seite(browser, umgebung, au, _info("1.8.1", laufend="1.8.0"))
    try:
        gesendet = []

        def abgelehnt(route):
            gesendet.append(route.request.post_data_json)
            route.fulfill(status=400, json={"status": "abgelehnt", "text": grund, "uebersicht": au})

        page.route("**/api/auto-update/installieren", abgelehnt)
        page.locator('[data-update-stand="neu"]').click()
        tab = page.locator("[data-updates-tab]")
        tab.wait_for(timeout=15000)
        tab.get_by_role("button", name="Jetzt installieren").click()
        toast = _toasts(page).get_by_text("Das hat nicht geklappt:")
        toast.wait_for(timeout=15000)
        assert toast.inner_text() == f"Das hat nicht geklappt: {grund}"
        assert "HTTP 400" not in _toasts(page).inner_text()
        assert gesendet == [{"version": "1.8.1"}], "es ging genau eine Anfrage mit der Version hinaus"
    finally:
        ctx.close()


def test_1243_ein_abgelehntes_umschalten_nennt_den_grund_des_servers(browser, umgebung):
    """Dieselbe Regel in den Einstellungen (UpdatesTab.senden): „Beim nächsten Start nutzen“ beantwortet der Server bei einer nicht mehr
    installierten Fassung mit 409 und einem Satz."""
    grund = "Version 1.8.0-beta.16 ist nicht (mehr) installiert."
    au = _au()
    au["installiert"] = ["1.8.0-beta.16", BETA]
    au["fassungen"] = [
        {"version": "1.8.0-beta.16", "bytes": 1_500_000, "laeuft": False, "aktuell": False, "vorherige": False},
        {"version": BETA, "bytes": 1_500_000, "laeuft": True, "aktuell": True, "vorherige": False},
    ]
    ctx, page = _seite(browser, umgebung, au, _info())
    try:
        page.route("**/api/auto-update/zurueck",
                   lambda route: route.fulfill(status=409, json={"status": "nicht_moeglich", "text": grund, "uebersicht": au}))
        tab = _zu_den_updates(page)
        tab.get_by_role("button", name="Beim nächsten Start nutzen").click()
        page.get_by_role("dialog").get_by_role("button", name="Ja", exact=True).click()
        toast = _toasts(page).get_by_text("Das hat nicht geklappt:")
        toast.wait_for(timeout=15000)
        assert toast.inner_text() == f"Das hat nicht geklappt: {grund}"
        assert "HTTP 409" not in _toasts(page).inner_text()
    finally:
        ctx.close()
