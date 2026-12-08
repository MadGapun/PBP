"""#1459: die Ablage auf der Startseite fuehrt weiter.

* Befund 2 nachgemessen: eine `.eml` ueber den DOKUMENTENWEG landet nur als
  Dokument — keine Zeile in der Mail-Liste (`application_emails`), also auch
  kein „Bewerbung zuordnen“ an der Mail. Ueber den MAIL-WEG entsteht die Mail
  samt Zuordnungsvorschlag. Die Startseite schickt Mails deshalb ueber den
  Mail-Weg.
* Die Erkennung meldet „sonstiges“, wenn sie nichts findet; die Startseite
  macht daraus „nicht sicher“ mit Auswahl (`lib/ablage.js`, Node-Test).
  Die Auswahl stellt nur den Typ um, sie legt nichts an.
* Die Zone ist verdrahtet: Mail-Weg, Ergebnisliste, kein „N Dokumente
  hochgeladen“ ohne Anschluss.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
FRONTEND = REPO / "frontend" / "src"

EML = (
    "From: Personalabteilung <hr@example.com>\r\n"
    "To: bewerber@example.com\r\n"
    "Subject: Ihre Bewerbung als Produktionsplaner\r\n"
    "Date: Tue, 01 Dec 2026 10:00:00 +0100\r\n"
    "Message-ID: <abc123@example.com>\r\n"
    "Content-Type: text/plain; charset=utf-8\r\n"
    "\r\n"
    "Guten Tag,\r\nvielen Dank fuer Ihre Bewerbung als Produktionsplaner bei der Beispielwerk AG.\r\n"
    "Wir melden uns in Kuerze.\r\n"
).encode("utf-8")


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


def _zahl(db, tabelle):
    return db.connect().execute(f"SELECT COUNT(*) FROM {tabelle}").fetchone()[0]


def test_befund2_mail_ueber_dokumentenweg_fehlt_in_der_mail_liste(dashboard):
    tc, db = dashboard
    db.add_application({"title": "Produktionsplaner", "company": "Beispielwerk AG", "status": "beworben"})
    r = tc.post("/api/documents/upload", files={"file": ("antwort.eml", EML, "message/rfc822")})
    assert r.status_code == 200, r.text
    assert _zahl(db, "application_emails") == 0, "Dokumentenweg legt keine Mail an (Befund 2)"


def test_mail_weg_legt_die_mail_an_und_sagt_die_zuordnung(dashboard):
    tc, db = dashboard
    aid = db.add_application({"title": "Produktionsplaner", "company": "Beispielwerk AG", "status": "beworben"})
    r = tc.post("/api/emails/upload", files={"file": ("antwort.eml", EML, "message/rfc822")})
    assert r.status_code == 200, r.text
    antwort = r.json()
    assert _zahl(db, "application_emails") == 1
    # die Felder, die `lib/ablage.js` liest
    assert antwort["email_id"]
    assert {"application", "mehrdeutig", "kandidaten"} <= set(antwort["match"])
    if antwort["match"]["application"]:
        assert antwort["match"]["application"]["id"] == aid
    # dieselbe Mail ein zweites Mal: 409 mit der Kennung der vorhandenen (die Ablage zeigt „war schon da“)
    r2 = tc.post("/api/emails/upload", files={"file": ("antwort.eml", EML, "message/rfc822")})
    assert r2.status_code == 409
    assert r2.json()["existing_email_id"] == antwort["email_id"]


def test_unsicher_heisst_sonstiges_und_die_wahl_legt_nichts_an(dashboard):
    tc, db = dashboard
    r = tc.post("/api/documents/upload", files={"file": ("scan_0042.txt", b"Seite 1 von 1", "text/plain")})
    assert r.status_code == 200, r.text
    antwort = r.json()
    assert antwort["doc_type"] == "sonstiges"
    vorher = {t: _zahl(db, t) for t in ("jobs", "applications", "documents")}
    r = tc.put(f"/api/document/{antwort['id']}/doc-type", json={"doc_type": "stellenanzeige"})
    assert r.status_code == 200, r.text
    assert {t: _zahl(db, t) for t in ("jobs", "applications", "documents")} == vorher, "die Wahl legt nichts an"
    assert db.connect().execute("SELECT doc_type FROM documents WHERE id=?", (antwort["id"],)).fetchone()[0] == "stellenanzeige"


def test_lebenslauf_wird_sicher_erkannt(dashboard):
    tc, _ = dashboard
    r = tc.post("/api/documents/upload", files={"file": ("Lebenslauf_Beispiel.txt", b"Berufserfahrung", "text/plain")})
    assert r.json()["doc_type"] == "lebenslauf"


def test_startseite_ist_verdrahtet():
    seite = (FRONTEND / "pages" / "DashboardPage.jsx").read_text(encoding="utf-8-sig")
    block = seite[seite.index("function DashboardDocumentImport"):]
    block = block[:block.index("\nfunction ", 10) if "\nfunction " in block[10:] else len(block)]
    assert 'ablageWeg(file.name) === "mail"' in block and "uploadEmailFile(file)" in block
    assert "<AblageErgebnisse" in block
    assert "Dokument${count > 1" not in block, "keine Meldung ohne Anschluss mehr"
    assert ".eml,.msg" in block, "die Dateiauswahl nimmt Mails an"
    komp = (FRONTEND / "components" / "AblageErgebnisse.jsx").read_text(encoding="utf-8-sig")
    assert "naechsterSchritt(" in komp and "AUSWAHL.map" in komp
