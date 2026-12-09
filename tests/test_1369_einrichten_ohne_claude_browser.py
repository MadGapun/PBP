"""#1369 im Browser: Einrichten ohne Claude, nur ueber die Knoepfe der Fuehrung.

Profil (die Profilseite nennt, was fehlt) -> Suchbegriffe (Vorschlag aus dem Profil, uebernommen erst nach
Bestaetigung) -> Quellen -> die erste Suche ist dran. Gegen das GEBAUTE Bundle; der Test wartet auf Zustaende
(Attribute der Leiste, sichtbare Bloecke, die Stufe der Fuehrung), nicht auf Zeit. Isoliert ueber
`_fuehrung_lage.Umgebung` (BA_DATA_DIR, Assert auf den DB-Pfad), eigener Port, die lokale KI ist abgeschaltet.

Die Formulare des Profils fuellt der Test ueber die Datenbank (wie ein Lebenslauf-Import): Gegenstand ist der Weg
zwischen den Schritten, nicht jedes Eingabefeld.
"""
from __future__ import annotations

import re

import pytest

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import expect  # noqa: E402
from playwright.sync_api import TimeoutError as PlaywrightTimeout  # noqa: E402

from test_1365_schritt_leiste_browser import _einrichtung_zu, _leiste, browser, live  # noqa: E402,F401


def _stufe(page):
    return page.evaluate("async () => (await (await fetch('/api/workspace-summary')).json()).readiness.stage")


def _warte_auf_stufe(page, u, stufe, versuche=60):
    """Die Fuehrung (Server) hat die Stufe erreicht — der Zustand wird abgefragt, bis er da ist (hoechstens ~15 s).

    `wait_for_function` wartet nicht auf ein Versprechen (async): es nimmt das Promise-Objekt als "wahr"."""
    zuletzt = None
    for _ in range(versuche):
        zuletzt = _stufe(page)
        if zuletzt == stufe:
            return
        page.wait_for_timeout(250)
    raise AssertionError(f"Fuehrung blieb bei {zuletzt!r}, erwartet {stufe!r}")


def _kriterien(page):
    """Die Suchkriterien, wie der Server sie liest (die Verbindung dieses Fadens koennte einen alten Stand sehen)."""
    return page.evaluate("async () => (await fetch('/api/search-criteria')).json()")


def test_einrichten_ohne_claude_vom_profil_bis_zur_ersten_suche(live, browser, monkeypatch):
    u = live
    monkeypatch.setattr(type(u.db), "is_ki_feature_enabled", lambda self, *a, **k: False)
    u.db.save_profile({"name": "Erika Musterfrau", "email": "test@example.com"})
    u.db.set_profile_setting("active_sources", [])
    _einrichtung_zu(u)
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    try:
        # 1. Profil: die Leiste fuehrt zur Profilseite, die nennt, was fehlt
        page.goto(u.url + "/#dashboard", wait_until="domcontentloaded")
        leiste = _leiste(page, "start", "profil_aufbauen")
        leiste.locator('[data-schritt-weg="haupt"]').click()
        page.wait_for_function("() => location.hash.startsWith('#profil')", timeout=15000)
        expect(page.locator("[data-profil-luecken]")).to_be_visible(timeout=15000)

        # ... der Mensch fuellt sein Profil (hier ueber die Datenbank, wie nach einem Lebenslauf-Import)
        u.profil_voll()
        u.db.add_skill({"name": "FEM", "category": "fachlich", "level": 4})
        u.db.add_job_title("Konstrukteurin", source="manuell", confidence=1.0)

        # 2. Suchbegriffe: die Leiste fuehrt zur Suche, der Vorschlag aus dem Profil steht offen da
        page.goto(u.url + "/#dashboard", wait_until="domcontentloaded")
        page.reload(wait_until="domcontentloaded")
        leiste = _leiste(page, "start", "suchbegriffe")
        leiste.locator('[data-schritt-weg="haupt"]').click()
        page.wait_for_function("() => location.hash.startsWith('#suche')", timeout=15000)
        karte = page.locator('[data-suchbegriff-vorschlag="offen"]')
        expect(karte).to_be_visible(timeout=15000)
        expect(karte.locator('[data-vorschlag-begriff="Konstrukteurin"] [data-vorschlag-wahl="muss"]')).to_have_attribute(
            "aria-checked", "true")
        expect(karte.locator('[data-vorschlag-begriff="FEM"]')).to_have_count(1)
        # Nichts ist gesetzt, solange der Mensch nicht bestaetigt hat
        assert not _kriterien(page).get("keywords_muss")
        # Er laesst einen Begriff weg und macht einen anderen zur Pflicht
        karte.locator('[data-vorschlag-begriff="CAD"] [data-vorschlag-wahl="weg"]').click()
        karte.locator('[data-vorschlag-begriff="FEM"] [data-vorschlag-wahl="muss"]').click()
        expect(karte.locator("[data-vorschlag-hinweis]")).to_contain_text("2 Begriffe ausgewählt")
        assert not _kriterien(page).get("keywords_muss")
        karte.locator("[data-vorschlag-uebernehmen]").click()

        # Gespeichert ueber das Autospeichern der Seite; danach nennt die Karte den naechsten Schritt
        _warte_auf_stufe(page, u, "quellen_aktivieren")
        kriterien = _kriterien(page)
        assert sorted(kriterien["keywords_muss"]) == ["FEM", "Konstrukteurin"]
        assert "CAD" not in (kriterien.get("keywords_plus") or []), "weggelassen heisst weggelassen"
        fertig = page.locator('[data-suchbegriff-vorschlag="uebernommen"]')
        expect(fertig).to_contain_text("2 Begriffe übernommen.", timeout=15000)
        expect(fertig).to_contain_text("Nächster Schritt:", timeout=15000)

        # 3. Quellen: der Knopf der Karte fuehrt in die Einstellungen; eine Quelle waehlen
        fertig.locator("[data-suchbegriff-weiter]").click()
        page.wait_for_function("() => location.hash.startsWith('#einstellungen')", timeout=15000)
        empfehlung = page.locator('[data-quellen-empfehlung]')
        expect(empfehlung).to_be_visible(timeout=15000)
        # „leer“ steht kurz da, bis die Empfehlungen geladen sind; erst auf die Liste warten, nicht auf Zeit
        # (CI 09.12.2026: der Knopf von „leer“ verschwand beim Umschalten unter dem Klick)
        try:
            page.locator('[data-quellen-empfehlung="liste"]').wait_for(state="visible", timeout=10000)
        except PlaywrightTimeout:
            pass
        if empfehlung.get_attribute("data-quellen-empfehlung") == "liste":
            # gesteuertes Kaestchen: der Haken folgt erst der Antwort des Servers, deshalb click statt check
            page.locator("[data-empfehlung-liste] input[data-quelle]").first.click()
        else:
            empfehlung.get_by_role("button", name="Alle Quellen ansehen").click()
            page.locator('[data-source-key="bundesagentur"] input[type="checkbox"]').first.click()
        _warte_auf_stufe(page, u, "jobsuche_erneuern")

        # 4. Die erste Suche ist dran: die Leiste bietet sie in PBP an (der Klick starte einen echten Lauf)
        page.goto(u.url + "/#dashboard", wait_until="domcontentloaded")
        page.reload(wait_until="domcontentloaded")
        leiste = _leiste(page, "start", "jobsuche_erneuern")
        expect(leiste.locator('[data-schritt-weg="haupt"]')).to_have_text(re.compile("Jobsuche in PBP starten"))
    finally:
        page.close()


def test_mit_pflichtbegriffen_ist_der_vorschlag_zugeklappt(live, browser, monkeypatch):
    u = live
    monkeypatch.setattr(type(u.db), "is_ki_feature_enabled", lambda self, *a, **k: False)
    u.profil_voll()
    u.suchbegriffe()
    _einrichtung_zu(u)
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    try:
        page.goto(u.url + "/#suche", wait_until="domcontentloaded")
        zu = page.locator('[data-suchbegriff-vorschlag="zu"]')
        expect(zu).to_be_visible(timeout=15000)
        expect(page.locator('[data-suchbegriff-vorschlag="offen"]')).to_have_count(0)
        zu.click()
        expect(page.locator('[data-suchbegriff-vorschlag="offen"]')).to_be_visible()
    finally:
        page.close()
