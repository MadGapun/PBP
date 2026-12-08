"""1.9.0 — #1324: Sammel-Uebernahme der alten '---'-Notizen und Uebernahme beim Verknuepfen.

Abnahme aus dem Issue:
- drei Stellen mit '---'-Notiz: ein Durchgang verschiebt alle drei, die Beschreibungen sind danach ohne Notizteil;
- Verknuepfen einer Bewerbung mit einer Stelle mit zwei Notizen: beide stehen im Verlauf, ein zweites Verknuepfen
  legt sie nicht noch einmal an.
Alle Firmen sind erfunden.
"""
import asyncio
import importlib
import logging
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

ANZEIGE = "Wir suchen eine Fachkraft für Konstruktion mit Erfahrung in der Fertigung. " * 4


@pytest.fixture
def db(tmp_path):
    alt = os.environ.get("BA_DATA_DIR")
    os.environ["BA_DATA_DIR"] = str(tmp_path / "daten")
    from bewerbungs_assistent import database as _database
    importlib.reload(_database)
    datenbank = _database.Database()
    datenbank.initialize()
    assert str(tmp_path) in str(datenbank.db_path), f"DB nicht isoliert: {datenbank.db_path}"
    datenbank.save_profile({"name": "Muster Person"})
    try:
        yield datenbank
    finally:
        if alt is None:
            os.environ.pop("BA_DATA_DIR", None)
        else:
            os.environ["BA_DATA_DIR"] = alt


def _werkzeuge(db):
    from bewerbungs_assistent.tools import jobs as job_tools
    gesammelt = {}

    class _S:
        def tool(self, *a, **kw):
            def deko(fn):
                gesammelt[fn.__name__] = fn
                return fn
            return deko

        def prompt(self, *a, **kw):
            return lambda fn: fn

        def resource(self, *a, **kw):
            return lambda fn: fn

    job_tools.register(_S(), db, logging.getLogger("test"))
    return gesammelt


def _drei_stellen_mit_notizteil(db):
    db.save_jobs([
        {"hash": f"altn{i:04d}", "title": f"Konstrukteur Variante {i} (m/w/d)", "company": "Musterwerk GmbH",
         "location": "Musterstadt", "score": 5, "url": f"https://jobs.example.org/a/{i}",
         "description": ANZEIGE + f"\n---\nMeine Notiz {i}: Gehalt nachfragen."}
        for i in range(3)])
    db.save_jobs([{"hash": "ohnen001", "title": "Monteur (m/w/d)", "company": "Beispiel AG",
                   "location": "Musterstadt", "score": 5, "url": "https://jobs.example.org/a/x",
                   "description": ANZEIGE}])


def test_vorschau_und_ein_durchgang_verschiebt_alle_drei(db):
    from bewerbungs_assistent.services import stellen_notizen as sn
    _drei_stellen_mit_notizteil(db)
    vorschau = sn.sammel_vorschau(db)
    assert sorted(v["hash"] for v in vorschau) == ["altn0000", "altn0001", "altn0002"]
    assert all("Gehalt nachfragen" in v["notiz_auszug"] for v in vorschau)
    # Die Vorschau aendert nichts
    assert "---" in db.get_job("altn0000")["description"]

    erg = sn.sammel_uebernehmen(db)
    assert erg["anzahl"] == 3 and not erg["fehler"]
    for i in range(3):
        job = db.get_job(f"altn{i:04d}")
        assert "---" not in job["description"] and "Gehalt nachfragen" not in job["description"]
        assert [n["text"] for n in sn.liste(db, f"altn{i:04d}")] == [f"Meine Notiz {i}: Gehalt nachfragen."]
    assert sn.sammel_vorschau(db) == []
    # Ein zweiter Durchgang findet nichts mehr
    assert sn.sammel_uebernehmen(db)["anzahl"] == 0


def test_werkzeug_alle_zweistufig(db):
    w = _werkzeuge(db)
    _drei_stellen_mit_notizteil(db)
    vorschau = w["stelle_bearbeiten"]("alle", notiz_aus_beschreibung=True)
    assert vorschau["status"] == "vorschau" and vorschau["anzahl"] == 3
    assert "---" in db.get_job("altn0001")["description"]
    erg = w["stelle_bearbeiten"]("alle", notiz_aus_beschreibung=True, bestaetigt=True)
    assert erg["status"] == "verschoben" and erg["anzahl"] == 3
    assert "fehler" in w["stelle_bearbeiten"]("alle")


def _bewerbung_und_stelle_mit_zwei_notizen(db):
    from bewerbungs_assistent.services import stellen_notizen as sn
    db.save_jobs([{"hash": "verk0001", "title": "Entwickler (m/w/d)", "company": "Musterwerk GmbH",
                   "location": "Musterstadt", "score": 5, "url": "https://jobs.example.org/v/1",
                   "description": ANZEIGE}])
    assert sn.anlegen(db, "verk0001", "Erste Notiz: Team klein.")["ok"]
    assert sn.anlegen(db, "verk0001", "Zweite Notiz: Homeoffice fragen.", herkunft="ki")["ok"]
    app_id = db.add_application({"title": "Entwickler", "company": "Musterwerk GmbH", "status": "beworben"})
    return app_id


def _notizen_im_verlauf(db, app_id):
    conn = db.connect()
    return [z[0] for z in conn.execute(
        "SELECT notes FROM application_events WHERE application_id=? AND status='notiz'", (app_id,))]


def test_verknuepfen_uebernimmt_beide_notizen_einmal(db):
    w = _werkzeuge(db)
    app_id = _bewerbung_und_stelle_mit_zwei_notizen(db)
    erg = w["bewerbung_stelle_verknuepfen"](app_id, "verk0001")
    assert erg["status"] == "verknuepft" and erg["stellen_notizen_uebernommen"] == 2
    verlauf = _notizen_im_verlauf(db, app_id)
    assert sum("Erste Notiz: Team klein." in n for n in verlauf) == 1
    assert sum("Zweite Notiz: Homeoffice fragen." in n for n in verlauf) == 1

    nochmal = w["bewerbung_stelle_verknuepfen"](app_id, "verk0001")
    assert nochmal["stellen_notizen_uebernommen"] == 0
    assert len(_notizen_im_verlauf(db, app_id)) == len(verlauf)


def test_dashboard_verknuepfen_und_sammel_endpunkte(db):
    from fastapi.testclient import TestClient
    from bewerbungs_assistent import dashboard
    dashboard._db = db
    client = TestClient(dashboard.app)

    app_id = _bewerbung_und_stelle_mit_zwei_notizen(db)
    r = client.post(f"/api/applications/{app_id}/jobs", json={"job_hash": "verk0001"})
    assert r.status_code == 200 and r.json()["stellen_notizen_uebernommen"] == 2
    r = client.post(f"/api/applications/{app_id}/jobs", json={"job_hash": "verk0001"})
    assert r.json()["stellen_notizen_uebernommen"] == 0

    _drei_stellen_mit_notizteil(db)
    vorschau = client.get("/api/notizteile").json()
    assert vorschau["anzahl"] == 3
    r = client.post("/api/notizteile/uebernehmen", json={"hashes": ["altn0000", "altn0002"]})
    assert r.json()["anzahl"] == 2
    assert [v["hash"] for v in client.get("/api/notizteile").json()["stellen"]] == ["altn0001"]


def test_oberflaeche_hat_den_sammelhinweis():
    jobs_page = (ROOT / "frontend" / "src" / "pages" / "JobsPage.jsx").read_text(encoding="utf-8-sig")
    assert "<AlteNotizenSammel" in jobs_page
    komponente = (ROOT / "frontend" / "src" / "components" / "AlteNotizenSammel.jsx").read_text(encoding="utf-8")
    assert "/api/notizteile/uebernehmen" in komponente and "Vorschau zeigen" in komponente
