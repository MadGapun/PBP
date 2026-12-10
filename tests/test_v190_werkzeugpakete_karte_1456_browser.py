"""#1456 (G167) und #1457 (H51) im Browser: die Karte „Wie viel Claude sehen soll“ im Reiter Claude (Cloud).

Gegen das GEBAUTE Bundle. Den Endpunkt `/api/werkzeugpakete` baut das Paket „kern“ (Vertrag Beta 2); dieser Test
bildet die Antwort per Playwright-`route` nach und zaehlt jeden Schreibaufruf. Er wartet auf Zustaende (Attribute,
Dialog, Anfragen), nicht auf Zeit.

Geprueft: Reihenfolge und Trennung der beiden Karten, Anteile aus der Antwort (auch „nicht gemessen“), Grundpaket
nicht abschaltbar, barrierefreie Namen der Schalter (G44), Dialog beim Wechsel auf „Alles“, Wirkungssatz nach dem
Umschalten, der Link aus dem Chat (hebt hervor, fragt, schaltet NIE selbst), der Hinweis nach dem Update und die
Erfolgsmeldung der KI-Schalter mit Bezeichnung statt Rohwert — in hellem und dunklem Modus.
"""
from __future__ import annotations

import copy
import json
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

PAKETE = [
    ("grund", "Immer dabei"), ("einrichten", "Profil einrichten"), ("suchen", "Stellen suchen und sichten"),
    ("bewerben", "Bewerbungen und Unterlagen"), ("dokumente", "Dokumente und Mails"),
    ("nachfassen", "Kontakte, Termine, Aufgaben"), ("auswerten", "Auswerten und Training"),
    ("system", "Einstellungen und Technik"),
]
# Bewusst krumme Zahlen: die Karte darf keine eigene kennen.
ANTEILE = {"grund": 13, "einrichten": 7, "suchen": 17, "bewerben": 19, "dokumente": 9, "nachfassen": 8,
           "auswerten": 14, "system": 13}
WIRKUNG = "Wirkt im nächsten Gespräch mit Claude."


def _antwort(an: list[str], gemessen: bool = True, hinweis: bool = False) -> dict:
    an = ["grund"] + [p for p, _ in PAKETE if p in an and p != "grund"]
    alle = [p for p, _ in PAKETE]
    voreinstellung = "sparsam" if an == ["grund"] else "alles" if an == alle else "eigene"
    return {
        "pakete": [
            {"id": pid, "name": name, "beschreibung": f"Werkzeuge für {name}.", "an": pid in an,
             "abschaltbar": pid != "grund", "werkzeuge": 5,
             "zeichen": 1000 if gemessen else None, "anteil": ANTEILE[pid] if gemessen else None}
            for pid, name in PAKETE
        ],
        "voreinstellung": voreinstellung,
        "voreinstellungen": [
            {"id": "sparsam", "name": "Sparsam", "waehlbar": True, "anteil": ANTEILE["grund"] if gemessen else None},
            {"id": "schritt", "name": "Passend zum Schritt", "waehlbar": False,
             "grund_nicht_waehlbar": "Kommt mit einer späteren Version."},
            {"id": "alles", "name": "Alles", "waehlbar": True, "anteil": 100 if gemessen else None},
            {"id": "eigene", "name": "Eigene Auswahl", "waehlbar": True},
        ],
        "grundlast": {"zeichen_an": 1, "zeichen_alle": 1, "anteil_an": sum(ANTEILE[p] for p in an) if gemessen else None,
                      "gemessen": gemessen},
        "wirkung": WIRKUNG,
        "hinweis_nach_update": hinweis,
    }


class FalscherServer:
    """Die Antwort des Kern-Endpunkts, mit Zaehler fuer jeden Schreibaufruf."""

    def __init__(self, an, gemessen=True, hinweis=False):
        self.an = list(an)
        self.gemessen = gemessen
        self.hinweis = hinweis
        self.puts: list[dict] = []
        self.hinweis_puts: list[dict] = []

    def stand(self):
        return _antwort(self.an, self.gemessen, self.hinweis)

    def bedienen(self, route, request):
        url = request.url
        if request.method == "PUT" and url.endswith("/api/werkzeugpakete/hinweis"):
            self.hinweis_puts.append(json.loads(request.post_data or "{}"))
            self.hinweis = False
            return route.fulfill(status=200, content_type="application/json", body=json.dumps({"hinweis_nach_update": False}))
        if request.method == "PUT":
            body = json.loads(request.post_data or "{}")
            self.puts.append(body)
            if body.get("voreinstellung") == "sparsam":
                self.an = ["grund"]
            elif body.get("voreinstellung") == "alles":
                self.an = [p for p, _ in PAKETE]
            elif "pakete" in body:
                self.an = list(body["pakete"])
            antwort = copy.deepcopy(self.stand())
            antwort["gemeldet"] = 1
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(antwort))
        return route.fulfill(status=200, content_type="application/json", body=json.dumps(self.stand()))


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
    for k in ("started", "completed", "dismissed"):
        db.set_user_preference(f"profile_onboarding_{k}_{pid}", True)
    db.set_profile_setting("active_sources", ["bundesagentur"])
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


def _seite(browser, url, falsch: FalscherServer, modus="light"):
    page = browser.new_page(viewport={"width": 1440, "height": 960}, color_scheme=modus)
    page.add_init_script(f"try {{ localStorage.setItem('pbp-theme-mode', '{modus}'); }} catch (e) {{}}")
    page.route("**/api/werkzeugpakete**", falsch.bedienen)
    return page


def _zur_karte(page, url, hash_="#einstellungen/claude"):
    page.goto(f"{url}/{hash_}", wait_until="domcontentloaded")
    page.locator("[data-werkzeugpakete-karte] [data-paketliste]").wait_for(state="visible", timeout=15000)


DIALOG = "[role=dialog]"


def _ist_hinweis_put(request) -> bool:
    return request.method == "PUT" and request.url.endswith("/api/werkzeugpakete/hinweis")


@pytest.mark.parametrize("modus", ["light", "dark"])
def test_karte_steht_vor_dem_datenschutz_und_zeigt_die_antwort(browser, server, modus):
    url, _db = server
    falsch = FalscherServer(an=["grund", "suchen"])
    page = _seite(browser, url, falsch, modus)
    try:
        _zur_karte(page, url)
        reiter = page.locator("[data-reiter-claude]")
        # Auf beide Ueberschriften warten, nicht auf Zeit: unter Last stand der Datenschutz-Block noch nicht da.
        expect(reiter.locator("h2, h3", has_text="Wie viel Claude sehen soll").first).to_be_visible(timeout=15000)
        expect(reiter.locator("h2, h3", has_text="Was Claude bearbeiten darf").first).to_be_visible(timeout=15000)
        # Reihenfolge im DOM lesen, bis beide Ueberschriften in derselben Lesung stehen:
        # die Karte kann zwischen Sichtbarkeitspruefung und Lesen neu zeichnen (CI-Fund 10.12.2026).
        ueberschriften = page.wait_for_function(
            """() => {
                const t = [...document.querySelectorAll('[data-reiter-claude] h2, [data-reiter-claude] h3')]
                    .map(e => e.textContent || '');
                const da = t.some(x => x.includes('Wie viel Claude sehen soll'))
                    && t.some(x => x.includes('Was Claude bearbeiten darf'));
                return da ? t : null;
            }""",
            timeout=15000,
        ).json_value()
        i_umfang = next(i for i, t in enumerate(ueberschriften) if "Wie viel Claude sehen soll" in t)
        i_schutz = next(i for i, t in enumerate(ueberschriften) if "Was Claude bearbeiten darf" in t)
        assert i_umfang < i_schutz
        # acht Pakete, Anteile aus der Antwort
        for pid, name in PAKETE:
            zeile = page.locator(f"[data-paket='{pid}']")
            expect(zeile).to_contain_text(f"Anteil: {ANTEILE[pid]} %")
            schalter = page.get_by_role("switch", name=name, exact=True)
            expect(schalter).to_have_count(1)
        # Grundpaket: sichtbar, an, nicht abschaltbar, mit Begruendung
        grund = page.get_by_role("switch", name="Immer dabei", exact=True)
        expect(grund).to_be_checked()
        expect(grund).to_be_disabled()
        expect(page.locator("[data-paket='grund'] [data-grund-begruendung]")).to_be_visible()
        expect(page.get_by_role("switch", name="Stellen suchen und sichten", exact=True)).to_be_checked()
        expect(page.get_by_role("switch", name="Bewerbungen und Unterlagen", exact=True)).not_to_be_checked()
        # vier Voreinstellungen, „Passend zum Schritt“ ausgegraut mit Satz, aktiv ist „Eigene Auswahl“
        expect(page.locator("[data-voreinstellung]")).to_have_count(4)
        expect(page.locator("[data-voreinstellung='schritt']")).to_be_disabled()
        expect(page.locator("[data-nicht-waehlbar='schritt']")).to_contain_text("Kommt mit einer späteren Version.")
        expect(page.locator("[data-voreinstellung='eigene']")).to_have_attribute("aria-pressed", "true")
        # Kostenhinweis ohne Betraege
        hinweis = page.locator("[data-kosten-hinweis]").inner_text()
        assert "kostenloser Tarif" in hinweis
        assert "€" not in hinweis and "Token" not in hinweis
        # der Text der neuen Karte vermischt nichts mit Datenschutz
        karte = page.locator("[data-werkzeugpakete-karte]").inner_text()
        assert "Anthropic" not in karte and "Datenschutz" not in karte
        # lesbar im jeweiligen Modus: Ueberschrift hat eine andere Farbe als der Hintergrund der Seite
        farben = page.evaluate("""() => {
            const h = [...document.querySelectorAll('[data-werkzeugpakete-karte] h2, [data-werkzeugpakete-karte] h3')][0];
            return [getComputedStyle(h).color, getComputedStyle(document.body).backgroundColor,
                    document.documentElement.dataset.theme || document.documentElement.className];
        }""")
        assert farben[0] != farben[1], farben
        assert falsch.puts == []
    finally:
        page.close()


def test_nicht_gemessen_statt_einer_zahl(browser, server):
    url, _db = server
    falsch = FalscherServer(an=["grund"], gemessen=False)
    page = _seite(browser, url, falsch)
    try:
        _zur_karte(page, url)
        for pid, _ in PAKETE:
            expect(page.locator(f"[data-paket='{pid}']")).to_contain_text("Anteil: nicht gemessen")
            expect(page.locator(f"[data-paket='{pid}'] [data-anteil]")).to_have_attribute("data-anteil", "nicht_gemessen")
    finally:
        page.close()


def test_ein_paket_schalten_ohne_dialog_mit_wirkungssatz(browser, server):
    url, _db = server
    falsch = FalscherServer(an=["grund", "suchen"])
    page = _seite(browser, url, falsch)
    try:
        _zur_karte(page, url)
        page.get_by_role("switch", name="Bewerbungen und Unterlagen", exact=True).click()
        expect(page.locator("[data-wirkung]")).to_have_text(WIRKUNG)
        assert falsch.puts == [{"pakete": ["grund", "suchen", "bewerben"]}]
        expect(page.locator(DIALOG)).to_have_count(0)
        expect(page.get_by_role("switch", name="Bewerbungen und Unterlagen", exact=True)).to_be_checked()
    finally:
        page.close()


def test_alles_fragt_vorher_und_abbrechen_schreibt_nichts(browser, server):
    url, _db = server
    falsch = FalscherServer(an=["grund"])
    page = _seite(browser, url, falsch)
    try:
        _zur_karte(page, url)
        page.locator("[data-voreinstellung='alles']").click()
        dialog = page.locator(DIALOG)
        expect(dialog).to_be_visible()
        expect(dialog).to_contain_text("kostenloser Tarif")
        expect(dialog).to_contain_text(WIRKUNG)
        dialog.get_by_role("button", name="Abbrechen").click()
        expect(dialog).to_have_count(0)
        assert falsch.puts == []
        page.locator("[data-voreinstellung='alles']").click()
        page.locator(DIALOG).get_by_role("button", name="Alles einstellen").click()
        expect(page.locator("[data-voreinstellung='alles']")).to_have_attribute("aria-pressed", "true")
        assert falsch.puts == [{"voreinstellung": "alles"}]
        # zurueck auf Sparsam: kein Dialog
        page.locator("[data-voreinstellung='sparsam']").click()
        expect(page.locator("[data-voreinstellung='sparsam']")).to_have_attribute("aria-pressed", "true")
        assert falsch.puts[-1] == {"voreinstellung": "sparsam"}
    finally:
        page.close()


def test_link_aus_dem_chat_hebt_hervor_fragt_und_schaltet_nie_selbst(browser, server):
    url, _db = server
    falsch = FalscherServer(an=["grund", "suchen"])
    page = _seite(browser, url, falsch)
    try:
        _zur_karte(page, url, "#einstellungen/claude?paket=bewerben")
        expect(page.locator("[data-paket='bewerben']")).to_have_attribute("data-hervorgehoben", "ja")
        dialog = page.locator(DIALOG)
        expect(dialog).to_be_visible()
        expect(dialog).to_contain_text("Bewerbungen und Unterlagen")
        expect(dialog).to_contain_text("kostenloser Tarif")
        # offen, aber nichts geschrieben: der Link allein schaltet nicht
        assert falsch.puts == []
        dialog.get_by_role("button", name="Abbrechen").click()
        expect(dialog).to_have_count(0)
        expect(page.get_by_role("switch", name="Bewerbungen und Unterlagen", exact=True)).not_to_be_checked()
        assert falsch.puts == []
        # nach dem Link fragt auch ein einzelner Schalter
        page.get_by_role("switch", name="Bewerbungen und Unterlagen", exact=True).click()
        expect(page.locator(DIALOG)).to_be_visible()
        page.locator(DIALOG).get_by_role("button", name="Einschalten").click()
        expect(page.get_by_role("switch", name="Bewerbungen und Unterlagen", exact=True)).to_be_checked()
        assert falsch.puts == [{"pakete": ["grund", "suchen", "bewerben"]}]
    finally:
        page.close()


def test_link_mit_ki_schalter_hebt_den_schalter_hervor_und_schaltet_nichts(browser, server):
    url, db = server
    falsch = FalscherServer(an=["grund"])
    page = _seite(browser, url, falsch)
    ki_puts = []
    page.on("request", lambda r: ki_puts.append(r.url) if r.method != "GET" and "ki-features" in r.url else None)
    try:
        _zur_karte(page, url, "#einstellungen/claude?ki=coaching")
        expect(page.locator("[data-ki-schalter='coaching']")).to_have_attribute("data-hervorgehoben", "ja")
        expect(page.locator(DIALOG)).to_have_count(0)
        assert ki_puts == [] and falsch.puts == []
    finally:
        page.close()


def test_ki_schalter_meldet_die_bezeichnung_statt_des_rohwerts(browser, server):
    url, _db = server
    falsch = FalscherServer(an=["grund"])
    page = _seite(browser, url, falsch)
    try:
        _zur_karte(page, url)
        zeile = page.locator("[data-ki-schalter='stellenanalyse']")
        zeile.wait_for(state="visible", timeout=10000)
        zeile.locator("input").click()
        toast = page.get_by_text("Stellenanalyse / Fit-Bewertung deaktiviert.")
        expect(toast).to_be_visible(timeout=10000)
        expect(page.get_by_text("stellenanalyse deaktiviert.", exact=True)).to_have_count(0)
    finally:
        page.close()


def _verbunden(page):
    """Die Hinweiszone zeigt sonst zuerst „Claude Desktop ist nicht verbunden“ (Vorrang, lib/hinweisZone.js)."""
    def bedienen(route, request):
        antwort = route.fetch()
        daten = antwort.json()
        daten["mcp_connection"] = {**(daten.get("mcp_connection") or {}), "status": "connected"}
        route.fulfill(response=antwort, body=json.dumps(daten), content_type="application/json")
    page.route("**/api/status", bedienen)


def test_hinweis_nach_dem_update_fuehrt_zur_karte_und_kommt_nicht_wieder(browser, server):
    url, _db = server
    falsch = FalscherServer(an=[p for p, _ in PAKETE], hinweis=True)
    page = _seite(browser, url, falsch)
    _verbunden(page)
    try:
        page.goto(f"{url}/#dashboard", wait_until="domcontentloaded")
        zone = page.locator("[data-hinweiszone='pakete_neu']")
        expect(zone).to_be_visible(timeout=15000)
        expect(zone).to_contain_text("Bei dir ist alles eingeschaltet wie bisher.")
        with page.expect_request(_ist_hinweis_put):
            zone.get_by_role("button", name="Zur Einstellung").click()
        page.locator("[data-werkzeugpakete-karte] [data-paketliste]").wait_for(state="visible", timeout=15000)
        assert falsch.hinweis_puts == [{"gesehen": True}]
        assert falsch.puts == []
        page.goto(f"{url}/#dashboard", wait_until="domcontentloaded")
        page.reload(wait_until="domcontentloaded")
        page.locator("#page-dashboard").wait_for(state="visible", timeout=15000)
        page.wait_for_load_state("networkidle")
        expect(page.locator("[data-hinweiszone='pakete_neu']")).to_have_count(0)
    finally:
        page.close()


def test_hinweis_nicht_mehr_zeigen(browser, server):
    url, _db = server
    falsch = FalscherServer(an=[p for p, _ in PAKETE], hinweis=True)
    page = _seite(browser, url, falsch)
    _verbunden(page)
    try:
        page.goto(f"{url}/#dashboard", wait_until="domcontentloaded")
        zone = page.locator("[data-hinweiszone='pakete_neu']")
        expect(zone).to_be_visible(timeout=15000)
        with page.expect_request(_ist_hinweis_put):
            zone.get_by_role("button", name="Nicht mehr zeigen").click()
        expect(page.locator("[data-hinweiszone='pakete_neu']")).to_have_count(0)
        assert falsch.hinweis_puts == [{"gesehen": True}]
    finally:
        page.close()
