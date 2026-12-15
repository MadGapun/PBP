"""#1482: Verlauf der Statistik mit Gespraechen, PBP-Start und lueckenloser Achse.

Testdaten fiktiv, Datenbank isoliert (BA_DATA_DIR + Assert).
"""
from __future__ import annotations

import os
from datetime import date, datetime

import pytest

from bewerbungs_assistent.services import zeitverlauf_achse as za
from bewerbungs_assistent.services.nachweis_daten import zaehlt_als_gespraech

START = "2026-03-12"


def _bewerbung(db, tag):
    aid = db.add_application({"title": "Planer", "company": "Musterfirma GmbH", "status": "beworben",
                              "applied_at": tag, "source": "stepstone"})
    db.connect().execute("UPDATE applications SET applied_at=? WHERE id=?", (tag, aid))
    db.connect().commit()
    return aid


def _termin(db, aid, wann, status="geplant", art="interview"):
    db.add_meeting({"application_id": aid, "title": "Gespräch", "meeting_date": wann,
                    "status": status, "meeting_type": art})


@pytest.fixture
def db(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent.database import Database

    d = Database(db_path=tmp_path / "test.db")
    d.initialize()
    assert str(tmp_path) in str(d.db_path), f"DB nicht isoliert: {d.db_path}"
    d.save_profile({"name": "Erika Musterfrau"})
    alt = _bewerbung(d, "2025-06-10")      # nachtraeglich erfasst, vor dem Start
    a = _bewerbung(d, "2026-03-20")
    b = _bewerbung(d, "2026-05-04")
    _termin(d, alt, "2025-06-20 10:00")   # vor dem Start: zaehlt nicht
    _termin(d, a, "2026-03-25 10:00")     # zaehlt im Maerz
    _termin(d, a, "2026-05-02 09:00")     # zaehlt im Mai (Monat des Termins)
    _termin(d, b, "2026-05-10 14:00", status="abgesagt")
    _termin(d, b, "2026-05-11 14:00", status="verschoben")
    _termin(d, b, "2026-05-12 14:00", art="vertrag")
    _termin(d, b, "2099-01-05 10:00")     # Zukunft: hat noch nicht stattgefunden
    d.set_pbp_first_active_at(START)
    yield d
    d.close()
    os.environ.pop("BA_DATA_DIR", None)


def test_gespraeche_nur_stattgefundene_ab_start_im_monat_des_termins(db):
    t = db.get_timeline_stats("month", time_range="alles")
    assert t["interviews"]["2026-03"] == 1
    assert t["interviews"]["2026-05"] == 1
    assert sum(v for v in t["interviews"].values() if v) == 2


def test_vor_dem_start_kein_wert_statt_einer_falschen_null(db):
    t = db.get_timeline_stats("month", time_range="alles")
    assert t["interviews"]["2025-06"] is None
    assert "2025-06" in t["vor_pbp_start"] and "2026-02" in t["vor_pbp_start"]
    # Der Monat mit dem Start gehoert schon dazu.
    assert "2026-03" not in t["vor_pbp_start"]
    assert t["pbp_start_datum"] == START and t["pbp_start_periode"] == "2026-03"


def test_leere_monate_fehlen_nicht(db):
    t = db.get_timeline_stats("month", time_range="alles")
    assert "2026-04" in t["periods"] and t["applications"]["2026-04"] == 0
    assert t["interviews"]["2026-04"] == 0
    # Lueckenlos vom ersten Eintrag bis zum laufenden Monat.
    assert t["periods"][0] == "2025-06"
    assert t["periods"][-1] == datetime.now().strftime("%Y-%m")
    assert "2025-12" in t["periods"]
    # Die echten Zahlen bleiben.
    assert sum(t["applications"].values()) == 3


def test_gewaehlter_zeitraum_bleibt_der_zeitraum(db):
    t = db.get_timeline_stats("month", von="2026-04-01", bis="2026-05-31")
    assert t["periods"] == ["2026-04", "2026-05"]
    assert t["interviews"] == {"2026-04": 0, "2026-05": 1}


def test_wochen_und_quartale(db):
    w = db.get_timeline_stats("week", von="2026-03-23", bis="2026-04-05")
    assert w["periods"] == ["2026-W13", "2026-W14"]
    assert w["interviews"]["2026-W13"] == 1
    q = db.get_timeline_stats("quarter", time_range="alles")
    assert q["interviews"]["2026-Q1"] == 1 and q["interviews"]["2026-Q2"] == 1
    assert q["interviews"]["2025-Q2"] is None


def test_ohne_start_zaehlt_alles_vergangene(db):
    db.connect().execute("DELETE FROM application_events")
    db.connect().commit()
    db.set_pbp_first_active_at(None)
    t = db.get_timeline_stats("month", time_range="alles")
    assert t["pbp_start_datum"] is None and t["vor_pbp_start"] == []
    assert t["interviews"]["2025-06"] == 1


def test_leere_datenbank_bleibt_leer(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent.database import Database
    d = Database(db_path=tmp_path / "leer.db")
    d.initialize()
    assert str(tmp_path) in str(d.db_path)
    d.save_profile({"name": "Erika Musterfrau"})
    try:
        t = d.get_timeline_stats("month", von="2026-01-01", bis="2026-06-30")
        assert t["periods"] == [] and t["interviews"] == {}
    finally:
        d.close()
        os.environ.pop("BA_DATA_DIR", None)


def test_api_liefert_die_neuen_felder(db):
    import bewerbungs_assistent.dashboard as dash
    from fastapi.testclient import TestClient
    vorher = dash._db
    dash._db = db
    try:
        r = TestClient(dash.app).get("/api/stats/timeline?interval=month&range=alles")
    finally:
        dash._db = vorher
    assert r.status_code == 200
    j = r.json()
    assert j["interviews"]["2025-06"] is None and j["interviews"]["2026-03"] == 1
    assert j["pbp_start_periode"] == "2026-03"


def test_eine_regel_fuer_gespraeche():
    assert zaehlt_als_gespraech("geplant", "interview")
    assert zaehlt_als_gespraech(None, None)
    assert not zaehlt_als_gespraech("abgesagt", "interview")
    assert not zaehlt_als_gespraech("verschoben", "video")
    assert not zaehlt_als_gespraech("geplant", "vertrag")
    assert not zaehlt_als_gespraech("geplant", "sonstiges")


@pytest.mark.parametrize("interval,schluessel,erster,letzter", [
    ("month", "2026-02", date(2026, 2, 1), date(2026, 2, 28)),
    ("month", "2026-12", date(2026, 12, 1), date(2026, 12, 31)),
    ("quarter", "2026-Q4", date(2026, 10, 1), date(2026, 12, 31)),
    ("week", "2026-W01", date(2025, 12, 29), date(2026, 1, 4)),
    ("year", "2025", date(2025, 1, 1), date(2025, 12, 31)),
    ("day", "2026-03-12", date(2026, 3, 12), date(2026, 3, 12)),
])
def test_grenzen_der_zeitraeume(interval, schluessel, erster, letzter):
    assert za.grenzen(schluessel, interval) == (erster, letzter)
    assert za.periode(erster, interval) == schluessel
    assert za.periode(letzter, interval) == schluessel


def test_achse_ueber_den_jahreswechsel():
    assert za.achse(["2025-11", "2026-02"], "month", None, None) == ["2025-11", "2025-12", "2026-01", "2026-02"]
    assert za.achse([], "month", None, None) == []
    assert za.achse(["kaputt"], "month", None, None) == ["kaputt"]


# --- Browser gegen das GEBAUTE Bundle -------------------------------------

@pytest.fixture
def server(db):
    import socket
    import threading
    import time
    import urllib.request

    uvicorn = pytest.importorskip("uvicorn")
    import bewerbungs_assistent.dashboard as dash

    vorher = dash._db
    dash._db = db
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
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
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    t.join(timeout=10)
    dash._db = vorher


@pytest.fixture(scope="module")
def browser():
    sync_api = pytest.importorskip("playwright.sync_api")
    try:
        with sync_api.sync_playwright() as pw:
            b = pw.chromium.launch(headless=True)
            yield b
            b.close()
    except sync_api.Error as exc:
        pytest.skip(f"Playwright/Chromium nicht verfuegbar: {exc}")


def test_karte_zeigt_zwei_achsen_gespraeche_und_den_start(server, browser):
    from playwright.sync_api import expect

    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE")
    page = ctx.new_page()
    try:
        page.goto(f"{server}/#statistiken", wait_until="domcontentloaded")
        kopf = page.get_by_role("heading", name="Bewerbungen, Gespräche und neue Stellen im Zeitverlauf")
        karte = kopf.locator("xpath=ancestor::*[.//details][1]")
        expect(karte).to_contain_text("PBP-Start: 12.03.2026", timeout=20000)
        diagramm = karte.locator("[data-testid=verlauf-diagramm]")
        expect(diagramm.locator(".recharts-yAxis")).to_have_count(2, timeout=20000)
        expect(diagramm.locator(".recharts-legend-wrapper")).to_contain_text("Gespräche")
        expect(diagramm.locator(".recharts-legend-wrapper")).to_contain_text("Neue Stellen (rechte Achse)")
        expect(diagramm.locator(".recharts-reference-area")).to_have_count(1)
        expect(diagramm.locator(".recharts-reference-line")).to_have_count(1)
        expect(diagramm).to_contain_text("PBP-Start")
        # Keine Glaettung mehr: Linie und Flaeche sind gerade Strecken.
        pfad = diagramm.locator(".recharts-line-curve").first.get_attribute("d") or ""
        assert pfad and "C" not in pfad, pfad
        expect(karte).to_contain_text("nachträglich erfasst")

        karte.get_by_text("Als Tabelle anzeigen").click()
        tabelle = karte.locator("table")
        expect(tabelle.locator("thead")).to_contain_text("Gespräche")
        # Vor dem Start: erfasster Monat mit echter Zahl, leerer Monat als Strich.
        expect(tabelle.locator("tr", has_text="Jun 25")).to_contain_text("1")
        zeile_dez = tabelle.locator("tr", has_text="Dez 25").inner_text().split("\t")
        assert zeile_dez[1:] == ["–", "–", "–"], zeile_dez
        # Ab dem Start: leerer Monat mit 0, Gespraeche im Monat des Termins.
        assert tabelle.locator("tr", has_text="Apr 26").inner_text().split("\t")[1:] == ["0", "0", "0"]
        assert tabelle.locator("tr", has_text="Mär 26").inner_text().split("\t")[1:] == ["1", "1", "0"]

        # Hinweisfeld ueber einem Monat vor dem Start.
        box = diagramm.locator(".recharts-cartesian-grid").bounding_box()
        page.mouse.move(box["x"] + 4, box["y"] + box["height"] / 2)
        expect(diagramm).to_contain_text("vor PBP-Start, nachträglich erfasst")
        bild = os.environ.get("PBP_1482_BILD")
        if bild:
            karte.screenshot(path=bild)
    finally:
        ctx.close()
