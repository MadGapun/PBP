"""#1416: die Suche oben im Dashboard findet Kennungen.

Claude nennt Kennungen („Bewerbung 3f2a9c1e“), Karten tragen sie, ein Klick
kopiert sie — bis 1.8.14 fand die Suche sie nicht, weil sie nur in Titeln und
Texten suchte. Geprueft wird:

* je Objektart findet die Kennung genau ihr Objekt (Bewerbung, Stelle mit
  Profil-Praefix in der Datenbank, Dokument, Aufgabe, Nachfassung, Termin,
  Kontakt, E-Mail);
* passt ein Praefix zu mehreren Objekten, kommen ALLE (PBP waehlt nie still);
* Vorsatz („APP-“, „Aufgabe …“) und Gross-/Kleinschreibung stoeren nicht;
* ein Wort, das keine Kennung ist, loest keine Kennungs-Gruppe aus;
* der Klick auf eine Aufgabe fuehrt irgendwohin (`zuSuchtreffer` kennt `task`),
  und Enter oeffnet einen eindeutigen Treffer.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
FRONTEND = REPO / "frontend" / "src"


@pytest.fixture()
def dashboard(monkeypatch, tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from fastapi.testclient import TestClient
    import bewerbungs_assistent.dashboard as dash
    from bewerbungs_assistent.database import Database
    db = Database(db_path=tmp_path / "pbp.db")
    db.initialize()
    assert str(tmp_path) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    db.save_profile({"name": "Beispiel Person"})
    monkeypatch.setattr(dash, "_db", db)
    yield TestClient(dash.app), db
    db.close()
    os.environ.pop("BA_DATA_DIR", None)


def _kennung_gruppe(tc, q):
    erg = tc.get("/api/search", params={"q": q}).json()
    gruppen = [g for g in erg["groups"] if g["kind"] == "kennung"]
    return gruppen[0] if gruppen else None


def _objekte(db):
    app = db.add_application({"title": "Produktionsplaner", "company": "Beispielwerk AG", "status": "beworben"})
    db.save_jobs([{"hash": "c0ffee1234abcd", "title": "Disponent", "company": "Musterbetrieb GmbH",
                   "url": "https://example.com/j", "source": "manuell", "description": "Disposition.", "score": 1}])
    doc = db.add_document({"filename": "lebenslauf.pdf", "filepath": "x", "doc_type": "lebenslauf"})
    task = db.add_task({"titel": "Unterlagen nachreichen", "application_id": app, "faellig_am": "2026-12-20"})
    fu = db.add_follow_up(app, "2026-12-22")
    meet = db.add_meeting({"application_id": app, "title": "Erstgespräch", "meeting_date": "2026-12-18T10:00"})
    kontakt = db.add_contact({"full_name": "Erika Beispiel", "company": "Beispielwerk AG"})
    mail = db.add_email({"application_id": app, "filename": "m.eml", "subject": "Einladung",
                         "sender": "hr@example.com", "body_text": "Hallo"})
    return {"application": app, "job": "c0ffee1234abcd", "document": doc, "task": task, "followup": fu,
            "meeting": meet, "contact": kontakt, "email": mail}


def test_jede_art_findet_genau_ihr_objekt(dashboard):
    tc, db = dashboard
    ids = _objekte(db)
    # Damit kein zufaelliges gemeinsames Praefix stoert, bekommt jedes Objekt eine eigene, sichere Kennung.
    conn = db.connect()
    neu = {"application": "a1a1a1a1", "document": "d0d0d0d0", "task": "7a5c7a5c", "followup": "f0f0f0f0",
           "meeting": "e1e1e1e1", "contact": "c1c1c1c1", "email": "e3e3e3e3"}
    tabellen = {"application": "applications", "document": "documents", "task": "tasks", "followup": "follow_ups",
                "meeting": "application_meetings", "contact": "contacts", "email": "application_emails"}
    conn.execute("PRAGMA foreign_keys=OFF")
    for art, tabelle in tabellen.items():
        conn.execute(f"UPDATE {tabelle} SET id=? WHERE id=?", (neu[art], ids[art]))
    for tabelle in ("tasks", "follow_ups", "application_meetings", "application_emails"):
        conn.execute(f"UPDATE {tabelle} SET application_id='a1a1a1a1' WHERE application_id=?", (ids["application"],))
    conn.commit()

    erwartet = {"application": "application", "document": "document", "task": "task", "followup": "task",
                "meeting": "meeting", "contact": "contact", "email": "email"}
    for art, kennung in neu.items():
        gruppe = _kennung_gruppe(tc, kennung)
        assert gruppe, f"{art}: keine Kennungs-Gruppe"
        assert [(t["kind"], t["id"]) for t in gruppe["items"]] == [(erwartet[art], kennung)], (art, gruppe["items"])
        assert gruppe["eindeutig"] is True
    # Nachfassung und Aufgabe tragen ihre Bewerbung, damit der Klick dort landet
    assert _kennung_gruppe(tc, "f0f0f0f0")["items"][0]["application_id"] == "a1a1a1a1"


def test_stelle_mit_profil_praefix(dashboard):
    tc, db = dashboard
    _objekte(db)
    gespeichert = db.connect().execute("SELECT hash FROM jobs").fetchone()["hash"]
    assert ":" in gespeichert, "Voraussetzung: die Datenbank traegt das Profil-Praefix"
    for eingabe in ("c0ffee12", "C0FFEE1234", gespeichert, "JOB-c0ffee1234abcd"):
        gruppe = _kennung_gruppe(tc, eingabe)
        assert gruppe and [(t["kind"], t["id"]) for t in gruppe["items"]] == [("job", "c0ffee1234abcd")], eingabe


def test_mehrere_treffer_kommen_alle(dashboard):
    tc, db = dashboard
    ids = _objekte(db)
    conn = db.connect()
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("UPDATE applications SET id='abcdef01' WHERE id=?", (ids["application"],))
    conn.execute("UPDATE documents SET id='abcdef02' WHERE id=?", (ids["document"],))
    conn.commit()
    gruppe = _kennung_gruppe(tc, "abcdef")
    assert gruppe is not None
    assert {(t["kind"], t["id"]) for t in gruppe["items"]} == {("application", "abcdef01"), ("document", "abcdef02")}
    assert gruppe["eindeutig"] is False
    # Die Art steht vorn, damit man die Treffer auseinanderhalten kann
    assert {t["subtitle"].split(" · ")[0] for t in gruppe["items"]} == {"Bewerbung", "Dokument"}


def test_vorsatz_und_schreibweise(dashboard):
    tc, db = dashboard
    ids = _objekte(db)
    conn = db.connect()
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("UPDATE applications SET id='a1a1a1a1' WHERE id=?", (ids["application"],))
    conn.commit()
    for eingabe in ("APP-a1a1a1a1", "A1A1A1A1", "Bewerbung a1a1a1a1", "`a1a1a1a1`"):
        gruppe = _kennung_gruppe(tc, eingabe)
        assert gruppe and gruppe["items"][0]["id"] == "a1a1a1a1", eingabe


def test_wort_ist_keine_kennung(dashboard):
    """Gegenprobe: ein Wort (oder zu kurzes Hex) loest keine Kennungs-Gruppe aus."""
    tc, db = dashboard
    _objekte(db)
    for eingabe in ("Produktionsplaner", "abc", "beef", "facade-x"):
        assert _kennung_gruppe(tc, eingabe) is None, eingabe
    from bewerbungs_assistent.services.kennung_suche import kennung_aus_eingabe
    assert kennung_aus_eingabe("decade") == "decade"   # sechs Hexzeichen sind eine moegliche Kennung
    assert kennung_aus_eingabe("Disponent") is None


def test_andere_profile_bleiben_aussen(dashboard):
    tc, db = dashboard
    ids = _objekte(db)
    conn = db.connect()
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("UPDATE applications SET id='b2b2b2b2', profile_id='anderes' WHERE id=?", (ids["application"],))
    conn.commit()
    assert _kennung_gruppe(tc, "b2b2b2b2") is None


def test_klick_und_enter_im_browser_code():
    wege = (FRONTEND / "lib" / "wege.js").read_text(encoding="utf-8-sig")
    rumpf = wege[wege.index("export function zuSuchtreffer"):]
    rumpf = rumpf[:rumpf.index("\n}")]
    assert 'art === "task"' in rumpf and "zuAufgabe(" in rumpf
    app = (FRONTEND / "App.jsx").read_text(encoding="utf-8-sig")
    assert 'g.kind === "kennung" && g.eindeutig' in app
    assert "data-kennung-mehrdeutig" in app
