"""#1459 (Rest): Stelle aus einer abgelegten Anzeige im Dashboard anlegen; das Dokument ist ihr Anker (#766).

Isoliert ueber `_fuehrung_lage.Umgebung` (BA_DATA_DIR, Assert auf den DB-Pfad). Kein Ort mit Wohnort-Koordinaten,
damit keine Entfernung gerechnet (und kein Netz gefragt) wird.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from _fuehrung_lage import Umgebung

WURZEL = Path(__file__).resolve().parent.parent
SRC = WURZEL / "src" / "bewerbungs_assistent"

ANZEIGE = """Stellenanzeige: Konstrukteur (m/w/d) Sondermaschinenbau
Musterfirma GmbH
Arbeitsort: Hamburg
Ihre Aufgaben: Konstruktion von Baugruppen mit CAD, Zeichnungserstellung.
Ihr Profil: Studium Maschinenbau, Erfahrung mit FEM.
Gehalt: 55.000 EUR
Mehr unter https://karriere.example.com/stellen/4711.
"""


@pytest.fixture
def u():
    umg = Umgebung()
    umg.profil_voll()
    umg.suchbegriffe()
    yield umg
    umg.schliessen()


def _hochladen(u, name="stellenanzeige_konstrukteur.txt", inhalt=ANZEIGE):
    r = u.client.post("/api/documents/upload", files={"file": (name, inhalt.encode("utf-8"), "text/plain")})
    assert r.status_code == 200, r.text
    return r.json().get("id") or r.json().get("document_id")


def test_kopf_aus_dem_text_und_was_nicht_dasteht_bleibt_leer():
    from bewerbungs_assistent.services.stelle_aus_dokument import kopf_aus_text
    k = kopf_aus_text(ANZEIGE)
    assert k["titel"] == "Konstrukteur (m/w/d) Sondermaschinenbau"
    assert k["firma"] == "Musterfirma GmbH"
    assert k["ort"] == "Hamburg"
    assert k["url"] == "https://karriere.example.com/stellen/4711"
    leer = kopf_aus_text("Hallo,\nanbei die Unterlagen.\nGruss")
    assert leer["gefunden"] == [] and leer["titel"] == leer["firma"] == ""


def test_vorschlag_schreibt_nichts(u):
    did = _hochladen(u)
    vorher = len(u.db.get_active_jobs(exclude_applied=False))
    v = u.client.get(f"/api/document/{did}/stelle-vorschlag").json()
    assert v["status"] == "ok" and v["felder"]["firma"] == "Musterfirma GmbH"
    assert set(v["gefunden"]) == {"titel", "firma", "ort", "url"}
    assert v["schon_angelegt"] is None
    assert len(u.db.get_active_jobs(exclude_applied=False)) == vorher


def test_anlegen_macht_das_dokument_zum_anker(u):
    did = _hochladen(u)
    # ohne Adresse: der einzige Anker ist das Dokument
    r = u.client.post(f"/api/document/{did}/stelle-anlegen",
                      json={"titel": "Konstrukteur (m/w/d)", "firma": "Musterfirma GmbH", "ort": ""}).json()
    assert r["status"] == "angelegt", r
    assert r["anker"] == ["dokument"]
    h = r["stelle"]["hash"]
    job = u.db.get_job(h)
    assert job and job["title"] == "Konstrukteur (m/w/d)"
    assert "Konstruktion von Baugruppen" in (job.get("description") or ""), "der Anzeigentext ist die Beschreibung"
    dok = u.db.get_document(did)
    assert dok["linked_job_hash"] == u.db.resolve_job_hash(job["hash"]), "die volle Kennung, wie in jobs.hash"
    assert dok["extraction_status"] == "angewendet", "die Anzeige taucht nicht noch einmal zur Analyse auf"
    from bewerbungs_assistent.services.stellen_anker import anker_status
    assert anker_status(u.db, job)["hat_anker"] is True
    # ein zweiter Klick legt keine zweite Stelle an
    zweit = u.client.post(f"/api/document/{did}/stelle-anlegen",
                          json={"titel": "Konstrukteur (m/w/d)", "firma": "Musterfirma GmbH"}).json()
    assert zweit["status"] == "schon_angelegt" and zweit["stelle"]["hash"] == job["hash"]
    assert u.client.get(f"/api/document/{did}/stelle-vorschlag").json()["schon_angelegt"]["hash"] == job["hash"]


def test_ohne_titel_oder_firma_wird_nichts_angelegt(u):
    did = _hochladen(u)
    vorher = len(u.db.get_active_jobs(exclude_applied=False))
    r = u.client.post(f"/api/document/{did}/stelle-anlegen", json={"titel": "Konstrukteur", "firma": " "}).json()
    assert r["status"] == "fehlt" and r["fehlt"] == ["firma"]
    assert len(u.db.get_active_jobs(exclude_applied=False)) == vorher


def test_dublette_wird_genannt_und_die_anzeige_kann_an_die_vorhandene(u):
    erste = _hochladen(u)
    r1 = u.client.post(f"/api/document/{erste}/stelle-anlegen",
                       json={"titel": "Konstrukteur (m/w/d)", "firma": "Musterfirma GmbH"}).json()
    assert r1["status"] == "angelegt"
    zweite = _hochladen(u, "anzeige_kopie.txt", ANZEIGE + "\nNoch einmal veroeffentlicht.\n")
    r2 = u.client.post(f"/api/document/{zweite}/stelle-anlegen",
                       json={"titel": "Konstrukteur (m/w/d)", "firma": "Musterfirma GmbH"}).json()
    assert r2["status"] == "nicht_angelegt", r2
    assert r2["vorhandene_stelle"]["hash"] == r1["stelle"]["hash"]
    r3 = u.client.post(f"/api/document/{zweite}/stelle-anlegen", json={"job_hash": r1["stelle"]["hash"]}).json()
    assert r3["status"] == "verknuepft" and "dokument" in r3["anker"]
    assert u.db.get_document(zweite)["linked_job_hash"] == u.db.resolve_job_hash(r1["stelle"]["hash"])


def test_unbekanntes_dokument_404(u):
    assert u.client.get("/api/document/gibtsnicht/stelle-vorschlag").status_code == 404
    assert u.client.post("/api/document/gibtsnicht/stelle-anlegen", json={"titel": "a", "firma": "b"}).status_code == 404


def test_ein_schreibweg_keine_zweite_fassung():
    """Waechter: die Anlage laeuft ueber stelle_manuell_anlegen, nicht ueber save_jobs im Dienst."""
    dienst = (SRC / "services" / "stelle_aus_dokument.py").read_text(encoding="utf-8")
    assert '["stelle_manuell_anlegen"](' in dienst
    assert "save_jobs" not in dienst and "calculate_score" not in dienst


def test_anker_liest_die_direkte_verknuepfung():
    anker = (SRC / "services" / "stellen_anker.py").read_text(encoding="utf-8")
    assert "linked_job_hash" in anker
    db = (SRC / "database.py").read_text(encoding="utf-8")
    assert "ALTER TABLE documents ADD COLUMN linked_job_hash" in db
