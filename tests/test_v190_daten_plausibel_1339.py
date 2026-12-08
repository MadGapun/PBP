"""#1339: unplausible Daten, Kennzahlen ungenau — je Punkt ein Test.

1. Datum ohne Prüfung: Zukunft oder mehr als zwei Jahre zurück führt zu einer Rückfrage (Chat und Dashboard).
2. Interview-Merker: eine Rücknahme im Chat senkt die Interview-Quote wieder (eine Regel mit dem Dashboard).
3. Reaktionsquote: Rückzug und Ablauf zählen nicht als Reaktion.
4. Zeitraum-Zweig von `statistiken_abrufen` rechnet wie der Gesamtweg.
5. Kleinere Punkte: Ende vor Beginn, ICS-Ende, vergangene Termine, Pipeline.
Wegwerf-Datenbank, erfundene Firmen.
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import date, datetime, timedelta

import pytest


@pytest.fixture
def db(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent.database import Database
    d = Database(db_path=tmp_path / "test.db")
    d.initialize()
    assert str(tmp_path) in str(d.db_path), f"DB nicht isoliert: {d.db_path}"
    d.save_profile({"name": "Daten Probe"})
    import bewerbungs_assistent.dashboard as dash
    dash._db = d
    yield d
    d.close()
    os.environ.pop("BA_DATA_DIR", None)


def _client():
    import bewerbungs_assistent.dashboard as dash
    from fastapi.testclient import TestClient
    return TestClient(dash.app)


def _werkzeug(db, name, **args):
    from fastmcp import FastMCP
    from bewerbungs_assistent.tools import register_all
    mcp = FastMCP("t")
    register_all(mcp, db, logging.getLogger("t"))

    async def _run():
        tool = await mcp.get_tool(name)
        res = await tool.run(args)
        return res.structured_content if hasattr(res, "structured_content") else res
    erg = asyncio.run(_run())
    return erg["result"] if isinstance(erg, dict) and set(erg) == {"result"} else erg


ZUKUNFT = (date.today() + timedelta(days=400)).isoformat()
ALT = (date.today() - timedelta(days=365 * 3)).isoformat()
NEULICH = (date.today() - timedelta(days=10)).isoformat()


# ── 1. Datum ─────────────────────────────────────────────────────────

def test_1_chat_fragt_bei_datum_in_der_zukunft_nach(db):
    r = _werkzeug(db, "bewerbung_erstellen", title="Sachbearbeitung", company="Beispiel GmbH", applied_at=ZUKUNFT)
    assert r["status"] == "rueckfrage" and "Zukunft" in r["rueckfrage_datum"]
    assert db.get_applications() == [], "nichts gespeichert"
    r = _werkzeug(db, "bewerbung_erstellen", title="Sachbearbeitung", company="Beispiel GmbH", applied_at=ZUKUNFT,
                  datum_bestaetigt=True)
    assert r["status"] == "erstellt"


def test_1_chat_bearbeiten_fragt_bei_altem_datum_nach(db):
    aid = _werkzeug(db, "bewerbung_erstellen", title="Lager", company="Beispiel AG", applied_at=NEULICH)["bewerbung_id_voll"]
    r = _werkzeug(db, "bewerbung_bearbeiten", bewerbung_id=aid, applied_at=ALT)
    assert r["status"] == "rueckfrage" and "Jahre" in r["rueckfrage_datum"]
    assert db.get_application(aid)["applied_at"][:10] == NEULICH


def test_1_dashboard_fragt_nach_und_speichert_mit_bestaetigung(db):
    c = _client()
    r = c.post("/api/applications", json={"title": "Lager", "company": "Beispiel AG", "applied_at": ZUKUNFT})
    assert r.status_code == 409 and r.json()["datum_rueckfrage"]
    r = c.post("/api/applications", json={"title": "Lager", "company": "Beispiel AG", "applied_at": ZUKUNFT,
                                          "datum_bestaetigt": True})
    assert r.status_code == 200
    aid = r.json()["id"]
    r = c.put(f"/api/applications/{aid}", json={"applied_at": ALT})
    assert r.status_code == 409
    assert c.put(f"/api/applications/{aid}", json={"applied_at": NEULICH}).status_code == 200


# ── 2. Interview-Merker ──────────────────────────────────────────────

def test_2_ruecknahme_im_chat_senkt_die_interview_quote(db):
    aid = _werkzeug(db, "bewerbung_erstellen", title="Lager", company="Beispiel AG", applied_at=NEULICH)["bewerbung_id_voll"]
    _werkzeug(db, "bewerbung_status_aendern", bewerbung_id=aid, neuer_status="interview")
    assert db.get_statistics()["interview_rate"] == 100.0
    _werkzeug(db, "bewerbung_status_aendern", bewerbung_id=aid, neuer_status="beworben")
    assert db.get_application(aid)["has_reached_interview"] == 0
    assert db.get_statistics()["interview_rate"] == 0.0


def test_2_absage_nach_dem_gespraech_laesst_das_gespraech_stehen(db):
    aid = _werkzeug(db, "bewerbung_erstellen", title="Lager", company="Beispiel AG", applied_at=NEULICH)["bewerbung_id_voll"]
    _werkzeug(db, "bewerbung_status_aendern", bewerbung_id=aid, neuer_status="interview")
    _werkzeug(db, "bewerbung_status_aendern", bewerbung_id=aid, neuer_status="abgelehnt")
    assert db.get_application(aid)["has_reached_interview"] == 1


def test_2_chat_und_dashboard_nutzen_dieselbe_regel():
    import inspect
    from bewerbungs_assistent.services import status_rueckweg
    assert "interview_markierung_neu_rechnen" in inspect.getsource(status_rueckweg.zuruecknehmen)
    from bewerbungs_assistent import database
    assert "interview_markierung_neu_rechnen" in inspect.getsource(database.Database._apply_status_lifecycle)


# ── 3. Reaktionsquote ────────────────────────────────────────────────

def test_3_rueckzug_und_ablauf_sind_keine_reaktion(db):
    from bewerbungs_assistent.services import statistik_erweitert as se
    for status in ("zurueckgezogen", "abgelaufen"):
        aid = db.add_application({"title": f"Stelle {status}", "company": "Beispiel AG", "status": "beworben",
                                  "applied_at": NEULICH})
        db.update_application_status(aid, status)
    erg = se.nachfass_wirksamkeit(db)
    assert erg["ohne_nachfassen"]["anzahl"] == 2 and erg["ohne_nachfassen"]["reaktion"] == 0
    aid = db.add_application({"title": "Stelle Absage", "company": "Beispiel AG", "status": "beworben",
                              "applied_at": NEULICH})
    db.update_application_status(aid, "abgelehnt")
    assert se.nachfass_wirksamkeit(db)["ohne_nachfassen"]["reaktion"] == 1


# ── 4. Zeitraum-Zweig ────────────────────────────────────────────────

def test_4_zeitraum_rechnet_wie_der_gesamtweg(db):
    a1 = db.add_application({"title": "A", "company": "Beispiel AG", "status": "beworben", "applied_at": NEULICH})
    db.update_application_status(a1, "interview")
    db.update_application_status(a1, "abgelehnt")  # Gespraech erreicht, aktuell abgelehnt
    db.add_application({"title": "B", "company": "Beispiel GmbH", "status": "abgelaufen", "applied_at": NEULICH})
    gesamt = _werkzeug(db, "statistiken_abrufen")
    von = (date.today() - timedelta(days=30)).isoformat()
    zeitraum = _werkzeug(db, "statistiken_abrufen", zeitraum_von=von, zeitraum_bis=date.today().isoformat())
    for k in ("interview_rate", "rejection_rate", "expired_rate", "offer_rate", "withdrawal_rate"):
        assert zeitraum[k] == gesamt[k], k
    assert zeitraum["interview_rate"] == 50.0, "das Gespraech zaehlt, obwohl der Status heute 'abgelehnt' ist"


def test_4_leerer_zeitraum_ohne_scheinnull(db):
    db.add_application({"title": "A", "company": "Beispiel AG", "status": "beworben", "applied_at": NEULICH})
    r = _werkzeug(db, "statistiken_abrufen", zeitraum_von="2001-01-01", zeitraum_bis="2001-12-31")
    assert r["total_applications"] == 0 and r["interview_rate"] is None


# ── 5. Kleinere Punkte ───────────────────────────────────────────────

def test_5_ende_vor_beginn_wird_abgewiesen(db):
    r = _werkzeug(db, "position_hinzufuegen", company="Beispiel AG", title="Lager", start_date="2020-05",
                  end_date="2019-12")
    assert "fehler" in r and "vor dem Beginn" in r["fehler"]
    assert db.get_profile()["positions"] == []
    c = _client()
    assert c.post("/api/position", json={"company": "Beispiel AG", "title": "Lager", "start_date": "2020-05",
                                         "end_date": "2019-01"}).status_code == 400
    pid = c.post("/api/position", json={"company": "Beispiel AG", "title": "Lager", "start_date": "2020-05"}).json()["id"]
    assert c.put(f"/api/position/{pid}", json={"end_date": "2020-01"}).status_code == 400
    assert c.put(f"/api/position/{pid}", json={"end_date": "2021-01"}).status_code == 200


def test_5_ics_ende_ist_nie_gleich_dem_beginn():
    from bewerbungs_assistent.services import ics_service
    zeilen = ics_service._zeitzeilen("2026-12-20T14:00", None)
    assert zeilen == ["DTSTART:20261220T140000", "DTEND:20261220T150000"]
    assert ics_service._zeitzeilen("2026-12-20T14:00", None, 30)[1] == "DTEND:20261220T143000"
    assert ics_service._zeitzeilen("2026-12-20T14:00", "2026-12-20T16:00")[1] == "DTEND:20261220T160000"


def test_5_dashboard_ics_ende_ist_nie_gleich_dem_beginn():
    import bewerbungs_assistent.dashboard as dash
    text = dash._render_termine_ics({"id": "app1", "title": "T", "company": "F"},
                                    [{"meeting_date": "2026-12-20T14:00", "title": "Gespräch"}])
    assert "DTSTART:20261220T140000" in text and "DTEND:20261220T150000" in text


def test_5_vergangener_termin_zeigt_offenen_ausgang(db):
    aid = db.add_application({"title": "A", "company": "Beispiel AG", "status": "interview", "applied_at": NEULICH})
    gestern = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    morgen = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    db.add_meeting({"application_id": aid, "title": "Vorbei", "meeting_date": gestern})
    db.add_meeting({"application_id": aid, "title": "Kommt", "meeting_date": morgen})
    termine = {m["title"]: m for m in db.get_meetings_for_application(aid)}
    assert termine["Vorbei"].get("ausgang_offen") is True
    assert termine["Vorbei"]["status"] == "geplant", "PBP setzt den Ausgang nicht selbst"
    assert not termine["Kommt"].get("ausgang_offen")


def test_5_pipeline_kennt_interview_abgeschlossen(db):
    aid = db.add_application({"title": "A", "company": "Beispiel AG", "status": "beworben", "applied_at": NEULICH})
    db.update_application_status(aid, "interview_abgeschlossen")
    r = _werkzeug(db, "statistiken_abrufen")
    assert r["pipeline"]["im_prozess"] == 1
