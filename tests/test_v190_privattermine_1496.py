"""#1496: Privattermine und Abwesenheiten ohne Bewerbung.

Abnahme: anlegen ohne Bewerbung, mehrwoechig, Warnung bei Ueberschneidung,
nicht in Aufwand/Bericht, ICS mit und ohne, Dubletten, laufende Abwesenheit
in meetings_anzeigen, Bearbeiten (verlaengern, Markierung).
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest
from fastmcp import FastMCP


def _call(mcp, name, args=None):
    async def _run():
        tool = await mcp.get_tool(name)
        assert tool is not None, name
        res = await tool.run(args or {})
        return getattr(res, "structured_content", res)
    erg = asyncio.run(_run())
    return erg["result"] if isinstance(erg, dict) and set(erg) == {"result"} else erg


@pytest.fixture
def umgebung(tmp_path, monkeypatch):
    monkeypatch.setenv("BA_DATA_DIR", str(tmp_path))
    import importlib
    from bewerbungs_assistent import database
    importlib.reload(database)
    db = database.Database()
    db.initialize()
    assert str(tmp_path) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    db.save_profile({"name": "Test Person", "email": "test@example.com"})
    import logging
    from bewerbungs_assistent.tools import register_all
    mcp = FastMCP("t1496")
    register_all(mcp, db, logging.getLogger("test.1496"))
    yield db, mcp
    db.close()


def _tag(delta: int) -> str:
    return (datetime.now() + timedelta(days=delta)).strftime("%Y-%m-%d")


def _bewerbung(db) -> str:
    return db.add_application({"title": "Testrolle", "company": "Beispiel GmbH",
                               "status": "beworben"})


# --- anlegen -----------------------------------------------------------

def test_anlegen_ohne_bewerbung_ist_privat(umgebung):
    db, mcp = umgebung
    r = _call(mcp, "privattermin_hinzufuegen", {"titel": "Arzttermin",
                                                 "datum_von": f"{_tag(3)}T09:00"})
    assert r["status"] == "angelegt" and r["privat"] is True
    zeile = db.connect().execute("SELECT * FROM application_meetings WHERE id=?",
                                 (r["meeting_id"],)).fetchone()
    assert zeile["application_id"] is None
    assert zeile["is_private"] == 1


def test_mehrwoechig_ganztaegig(umgebung):
    db, mcp = umgebung
    r = _call(mcp, "privattermin_hinzufuegen", {"titel": "Urlaub", "datum_von": _tag(5),
                                                 "datum_bis": _tag(25)})
    assert r["status"] == "angelegt"
    assert r["von"] == _tag(5) and r["bis"] == _tag(25)
    assert "21 Tage" in r["nachricht"]


def test_ganztaegig_schalter_verwirft_uhrzeit(umgebung):
    _db, mcp = umgebung
    r = _call(mcp, "privattermin_hinzufuegen", {"titel": "Umzug", "datum_von": f"{_tag(2)}T08:00",
                                                 "datum_bis": f"{_tag(3)}T18:00", "ganztaegig": True})
    assert r["von"] == _tag(2) and r["bis"] == _tag(3)


def test_ende_vor_beginn_wird_abgelehnt(umgebung):
    _db, mcp = umgebung
    r = _call(mcp, "privattermin_hinzufuegen", {"titel": "Urlaub", "datum_von": _tag(10),
                                                 "datum_bis": _tag(4)})
    assert "fehler" in r


def test_titel_pflicht_und_unlesbares_datum(umgebung):
    _db, mcp = umgebung
    assert "fehler" in _call(mcp, "privattermin_hinzufuegen", {"titel": " ", "datum_von": _tag(1)})
    assert "fehler" in _call(mcp, "privattermin_hinzufuegen", {"titel": "X", "datum_von": "irgendwann"})


# --- Dubletten ---------------------------------------------------------

def test_dublette_gleicher_titel_ueberlappend(umgebung):
    db, mcp = umgebung
    _call(mcp, "privattermin_hinzufuegen", {"titel": "Urlaub", "datum_von": _tag(5), "datum_bis": _tag(15)})
    r = _call(mcp, "privattermin_hinzufuegen", {"titel": "urlaub", "datum_von": _tag(10), "datum_bis": _tag(20)})
    assert r["status"] == "dublette_moeglich" and r["nicht_angelegt"] is True
    anzahl = db.connect().execute("SELECT COUNT(*) FROM application_meetings").fetchone()[0]
    assert anzahl == 1
    r2 = _call(mcp, "privattermin_hinzufuegen", {"titel": "Urlaub", "datum_von": _tag(10), "datum_bis": _tag(20),
                                                  "wenn_dublette": "trotzdem_neu"})
    assert r2["status"] == "angelegt" and "dublette_uebersteuert" in r2


def test_keine_dublette_bei_anderem_titel_oder_ohne_ueberlappung(umgebung):
    _db, mcp = umgebung
    _call(mcp, "privattermin_hinzufuegen", {"titel": "Urlaub", "datum_von": _tag(5), "datum_bis": _tag(15)})
    assert _call(mcp, "privattermin_hinzufuegen", {"titel": "Arzt", "datum_von": f"{_tag(7)}T10:00"})["status"] == "angelegt"
    # Grenze: ganztaegig bis Tag 15 inklusive, Tag 16 ueberlappt nicht
    assert _call(mcp, "privattermin_hinzufuegen", {"titel": "Urlaub", "datum_von": _tag(16)})["status"] == "angelegt"


# --- Warnung bei Bewerbungsterminen -------------------------------------

def test_bewerbungstermin_im_urlaub_warnt_aber_legt_an(umgebung):
    db, mcp = umgebung
    _call(mcp, "privattermin_hinzufuegen", {"titel": "Urlaub", "datum_von": _tag(5), "datum_bis": _tag(15)})
    app_id = _bewerbung(db)
    r = _call(mcp, "meeting_hinzufuegen", {"bewerbung_id": app_id, "datum": f"{_tag(8)} 10:00",
                                            "typ": "interview"})
    assert r.get("meeting_id") or r.get("status") in ("ok", "gespeichert", "angelegt")
    assert "Urlaub" in r.get("warnung_privater_zeitraum", "")


def test_bewerbungstermin_ausserhalb_ohne_warnung(umgebung):
    db, mcp = umgebung
    _call(mcp, "privattermin_hinzufuegen", {"titel": "Urlaub", "datum_von": _tag(5), "datum_bis": _tag(15)})
    app_id = _bewerbung(db)
    r = _call(mcp, "meeting_hinzufuegen", {"bewerbung_id": app_id, "datum": f"{_tag(20)} 10:00",
                                            "typ": "interview"})
    assert "warnung_privater_zeitraum" not in r


def test_abgesagter_privattermin_blockiert_nicht(umgebung):
    db, mcp = umgebung
    p = _call(mcp, "privattermin_hinzufuegen", {"titel": "Urlaub", "datum_von": _tag(5), "datum_bis": _tag(15)})
    _call(mcp, "meeting_bearbeiten", {"meeting_id": p["meeting_id"], "status": "abgesagt"})
    app_id = _bewerbung(db)
    r = _call(mcp, "meeting_hinzufuegen", {"bewerbung_id": app_id, "datum": f"{_tag(8)} 10:00",
                                            "typ": "interview"})
    assert "warnung_privater_zeitraum" not in r


# --- Anzeige -----------------------------------------------------------

def test_laufende_abwesenheit_erscheint_und_ist_markiert(umgebung):
    db, mcp = umgebung
    _call(mcp, "privattermin_hinzufuegen", {"titel": "Urlaub", "datum_von": _tag(-3), "datum_bis": _tag(4)})
    r = _call(mcp, "meetings_anzeigen", {})
    titel = {m["title"]: m for m in r["meetings"]}
    assert "Urlaub" in titel and titel["Urlaub"]["privat"] is True
    assert r["davon_privat"] == 1


def test_vergangene_abwesenheit_nicht_mehr_kommend(umgebung):
    _db, mcp = umgebung
    _call(mcp, "privattermin_hinzufuegen", {"titel": "Urlaub", "datum_von": _tag(-10), "datum_bis": _tag(-2)})
    r = _call(mcp, "meetings_anzeigen", {})
    assert all(m["title"] != "Urlaub" for m in r.get("meetings", []))


def test_privat_ausblenden(umgebung):
    db, mcp = umgebung
    _call(mcp, "privattermin_hinzufuegen", {"titel": "Arzt", "datum_von": f"{_tag(2)}T09:00"})
    app_id = _bewerbung(db)
    _call(mcp, "meeting_hinzufuegen", {"bewerbung_id": app_id, "datum": f"{_tag(3)} 10:00", "typ": "interview"})
    alle = _call(mcp, "meetings_anzeigen", {})
    ohne = _call(mcp, "meetings_anzeigen", {"privat_ausblenden": True})
    assert alle["anzahl"] == 2 and ohne["anzahl"] == 1
    assert not any(m["privat"] for m in ohne["meetings"])


def test_kalender_zeigt_laufende_abwesenheit_nur_einmal(umgebung):
    db, _mcp = umgebung
    from fastapi.testclient import TestClient
    from bewerbungs_assistent import dashboard
    dashboard._db = db
    _call(_mcp, "privattermin_hinzufuegen", {"titel": "Urlaub", "datum_von": _tag(-3), "datum_bis": _tag(4)})
    data = TestClient(dashboard.app).get("/api/meetings/calendar?days=60").json()
    eintraege = [m for m in data.get("meetings", []) if m.get("title") == "Urlaub"]
    assert len(eintraege) == 1


# --- Bearbeiten --------------------------------------------------------

def test_verlaengern_und_markierung(umgebung):
    db, mcp = umgebung
    p = _call(mcp, "privattermin_hinzufuegen", {"titel": "Urlaub", "datum_von": _tag(5), "datum_bis": _tag(10)})
    r = _call(mcp, "meeting_bearbeiten", {"meeting_id": p["meeting_id"], "ende": _tag(12)})
    assert r["status"] == "aktualisiert"
    zeile = db.connect().execute("SELECT meeting_end FROM application_meetings WHERE id=?",
                                 (p["meeting_id"],)).fetchone()
    assert zeile["meeting_end"] == _tag(12)
    # ohne Bewerbung bleibt er privat
    assert "fehler" in _call(mcp, "meeting_bearbeiten", {"meeting_id": p["meeting_id"], "privat": "nein"})
    assert "fehler" in _call(mcp, "meeting_bearbeiten", {"meeting_id": p["meeting_id"], "privat": "vielleicht"})


def test_bewerbungstermin_als_privat_markieren(umgebung):
    db, mcp = umgebung
    app_id = _bewerbung(db)
    m = _call(mcp, "meeting_hinzufuegen", {"bewerbung_id": app_id, "datum": f"{_tag(3)} 10:00", "typ": "interview"})
    _call(mcp, "meeting_bearbeiten", {"meeting_id": m["meeting_id"], "privat": "ja"})
    assert db.connect().execute("SELECT is_private FROM application_meetings WHERE id=?",
                                (m["meeting_id"],)).fetchone()[0] == 1


def test_loeschen_ohne_bewerbung(umgebung):
    db, mcp = umgebung
    p = _call(mcp, "privattermin_hinzufuegen", {"titel": "Arzt", "datum_von": f"{_tag(2)}T09:00"})
    v = _call(mcp, "meeting_loeschen", {"meeting_id": p["meeting_id"]})
    assert v["status"] == "bestaetigung_erforderlich" and v["termin"]["titel"] == "Arzt"
    assert _call(mcp, "meeting_loeschen", {"meeting_id": p["meeting_id"], "bestaetigung": True})["status"] == "geloescht"


# --- Auswertungen ------------------------------------------------------

def test_aufwand_ohne_privattermine(umgebung):
    db, mcp = umgebung
    app_id = _bewerbung(db)
    _call(mcp, "meeting_hinzufuegen", {"bewerbung_id": app_id, "datum": f"{_tag(3)} 10:00",
                                        "typ": "interview", "dauer_minuten": 60})
    _call(mcp, "privattermin_hinzufuegen", {"titel": "Arzt", "datum_von": f"{_tag(2)}T09:00"})
    db.connect().execute("UPDATE application_meetings SET duration_minutes=600 WHERE is_private=1")
    db.connect().commit()
    s = db.get_aufwand_summary()
    assert s["termine_anzahl"] == 1
    assert s["termine_dauer_min_summe"] == 60


def test_bericht_datenbestand_zaehlt_privattermine_nicht():
    import inspect
    from bewerbungs_assistent import export_report
    quelle = inspect.getsource(export_report)
    zeilen = [z for z in quelle.splitlines() if "COUNT(*) FROM application_meetings" in z]
    assert zeilen, "Zaehlung der Termine im Bericht nicht gefunden"
    i = quelle.index(zeilen[0])
    assert "is_private" in quelle[i:i + 300]


# --- ICS ---------------------------------------------------------------

def _ics(db, **kw):
    from bewerbungs_assistent.services.ics_service import build_meetings_ics
    return build_meetings_ics(db, **kw)


def test_ics_ohne_privat_als_vorgabe(umgebung):
    db, mcp = umgebung
    _call(mcp, "privattermin_hinzufuegen", {"titel": "Arzt Dr. Beispiel", "datum_von": f"{_tag(2)}T09:00",
                                             "ort": "Praxis Musterstrasse"})
    app_id = _bewerbung(db)
    _call(mcp, "meeting_hinzufuegen", {"bewerbung_id": app_id, "datum": f"{_tag(3)} 10:00", "typ": "interview"})
    inhalt, anzahl = _ics(db)
    assert anzahl == 1
    assert "Arzt" not in inhalt and "Privat" not in inhalt and "Musterstrasse" not in inhalt


def test_ics_mit_privat_neutral(umgebung):
    db, mcp = umgebung
    _call(mcp, "privattermin_hinzufuegen", {"titel": "Arzt Dr. Beispiel", "datum_von": f"{_tag(2)}T09:00",
                                             "ort": "Praxis Musterstrasse", "notizen": "Befund mitnehmen"})
    inhalt, anzahl = _ics(db, privat_einschliessen=True)
    assert anzahl == 1
    assert "SUMMARY:Privat" in inhalt
    assert "Arzt" not in inhalt and "Musterstrasse" not in inhalt and "Befund" not in inhalt


def test_ics_mit_privat_originaltitel(umgebung):
    db, mcp = umgebung
    _call(mcp, "privattermin_hinzufuegen", {"titel": "Urlaub", "datum_von": _tag(5), "datum_bis": _tag(25)})
    inhalt, _ = _ics(db, privat_einschliessen=True, privat_neutral=False)
    assert "SUMMARY:Urlaub" in inhalt
    von = _tag(5).replace("-", "")
    nach = (datetime.now() + timedelta(days=26)).strftime("%Y%m%d")
    assert f"DTSTART;VALUE=DATE:{von}" in inhalt
    assert f"DTEND;VALUE=DATE:{nach}" in inhalt  # exklusiv: Tag nach dem letzten


def test_ics_werkzeug_und_route_reichen_schalter_durch(umgebung):
    db, mcp = umgebung
    _call(mcp, "privattermin_hinzufuegen", {"titel": "Urlaub", "datum_von": _tag(5), "datum_bis": _tag(6)})
    r = _call(mcp, "termine_ics_exportieren", {})
    assert r["status"] == "leer"
    r = _call(mcp, "termine_ics_exportieren", {"privat_einschliessen": True})
    assert r["status"] == "exportiert" and r["termine"] == 1
    from fastapi.testclient import TestClient
    from bewerbungs_assistent import dashboard
    dashboard._db = db
    c = TestClient(dashboard.app)
    assert "SUMMARY:Privat" not in c.get("/api/meetings/export.ics").text
    assert "SUMMARY:Privat" in c.get("/api/meetings/export.ics?privat=1").text
    assert "SUMMARY:Urlaub" in c.get("/api/meetings/export.ics?privat=1&neutral=0").text


# --- Dashboard-Weg -----------------------------------------------------

def test_dashboard_ohne_bewerbung_wird_privat_und_meldet_dublette(umgebung):
    db, _mcp = umgebung
    from fastapi.testclient import TestClient
    from bewerbungs_assistent import dashboard
    dashboard._db = db
    c = TestClient(dashboard.app)
    r1 = c.post("/api/meetings", json={"title": "Urlaub", "meeting_date": _tag(5),
                                        "meeting_end": _tag(9)}).json()
    assert r1["status"] == "ok" and "hinweise" not in r1
    assert db.connect().execute("SELECT is_private FROM application_meetings WHERE id=?",
                                (r1["id"],)).fetchone()[0] == 1
    r2 = c.post("/api/meetings", json={"title": "Urlaub", "meeting_date": _tag(7)}).json()
    assert r2["status"] == "ok" and r2.get("hinweise")


def test_dashboard_bewerbungstermin_im_urlaub_meldet_hinweis(umgebung):
    db, mcp = umgebung
    from fastapi.testclient import TestClient
    from bewerbungs_assistent import dashboard
    dashboard._db = db
    _call(mcp, "privattermin_hinzufuegen", {"titel": "Urlaub", "datum_von": _tag(5), "datum_bis": _tag(9)})
    app_id = _bewerbung(db)
    r = TestClient(dashboard.app).post("/api/meetings", json={
        "title": "Gespräch", "meeting_date": f"{_tag(6)}T10:00", "application_id": app_id,
        "duration_minutes": 60}).json()
    assert r["status"] == "ok" and any("Urlaub" in h for h in r.get("hinweise", []))


def test_dashboard_bearbeiten_ohne_bewerbung_bleibt_privat_und_ende_loeschbar(umgebung):
    db, mcp = umgebung
    from fastapi.testclient import TestClient
    from bewerbungs_assistent import dashboard
    dashboard._db = db
    p = _call(mcp, "privattermin_hinzufuegen", {"titel": "Urlaub", "datum_von": _tag(5), "datum_bis": _tag(9)})
    c = TestClient(dashboard.app)
    assert c.put(f"/api/meetings/{p['meeting_id']}", json={"is_private": False, "application_id": None,
                                                            "meeting_end": None}).json()["status"] == "ok"
    z = db.connect().execute("SELECT is_private, meeting_end FROM application_meetings WHERE id=?",
                             (p["meeting_id"],)).fetchone()
    assert z["is_private"] == 1 and z["meeting_end"] is None


# --- Bestand -----------------------------------------------------------

def test_alter_aufruf_meeting_hinzufuegen_unveraendert(umgebung):
    db, mcp = umgebung
    app_id = _bewerbung(db)
    r = _call(mcp, "meeting_hinzufuegen", {"bewerbung_id": app_id, "datum": f"{_tag(3)} 10:00", "typ": "interview"})
    assert r.get("meeting_id")
    assert "warnung_privater_zeitraum" not in r


def test_zeitraum_grenzen():
    from bewerbungs_assistent.services.privattermine import zeitraum
    v, b = zeitraum("2027-01-01", "2027-01-03")
    assert (b - v).days == 3
    v, b = zeitraum("2027-01-01T09:00")
    assert (b - v).seconds == 3600
    v, b = zeitraum("2027-01-05", "2027-01-01")  # Ende davor: ein Tag
    assert (b - v).days == 1
