"""#1368 (Waechter): jedes Werkzeug, das einen Ablauf abschliesst, traegt `naechster_schritt`.

Die Liste steht in `services/nutzerfuehrung.ABSCHLIESSENDE_WERKZEUGE`. Dieser Test ruft jedes Werkzeug darin in dem
Zustand auf, in dem es abschliesst, und verlangt einen nicht leeren `naechster_schritt`. Ein neuer Eintrag in der Liste
ohne Fall hier macht den Test rot - die Liste und die Faelle laufen nicht auseinander.

Gegenprobe (beim Bau gemacht): ein Anschluss ausgebaut (`stellen_bulk_bewerten` ohne `naechster_schritt`) -> rot.
Alle Firmen sind erfunden.
"""
from __future__ import annotations

import asyncio

import pytest

import test_mcp_registry as reg
from bewerbungs_assistent.services.nutzerfuehrung import ABSCHLIESSENDE_WERKZEUGE

TEXT = ("Ihre Aufgaben: Sie betreuen die Engineering-Systeme unseres Werks, pflegen Stuecklisten und Freigabeprozesse "
        "und begleiten die Einfuehrung eines neuen PLM-Systems. Ihr Profil: abgeschlossenes Studium, mehrjaehrige "
        "Erfahrung im Maschinenbau, sicherer Umgang mit Datenmodellen. ") * 4


@pytest.fixture
def umgebung(tmp_path):
    mcp, db = reg._build_test_server(tmp_path)
    # QA-Isolations-Regel: nie die echte Datenbank treffen
    assert str(tmp_path) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    db.save_profile({"name": "Erika Musterfrau"})
    db.set_search_criteria("keywords_muss", ["PLM"])
    yield mcp, db
    db.close()


def _call(mcp, name, args=None):
    async def _run():
        tool = await mcp.get_tool(name)
        assert tool is not None, f"Werkzeug {name} fehlt"
        res = await tool.run(args or {})
        return res.structured_content if hasattr(res, "structured_content") else res
    erg = asyncio.run(_run())
    return erg["result"] if isinstance(erg, dict) and set(erg) == {"result"} else erg


def _jobsuche_status(mcp, db):
    jid = db.create_background_job("jobsuche", {})
    db.update_background_job(jid, "fertig", 100, "Fertig", {"neu": 0})
    return _call(mcp, "jobsuche_status", {"job_id": jid})


def _browser(mcp, db):
    return _call(mcp, "browser_treffer_uebernehmen", {
        "quelle": "stepstone", "dry_run": False,
        "treffer": [{"titel": "PLM Berater (m/w/d)", "firma": "Nordlicht Werke GmbH", "beschreibung": TEXT,
                     "url": "https://karriere.beispiel.example/jobs/1"}]})


def _linkedin(mcp, db):
    return _call(mcp, "linkedin_treffer_uebernehmen", {
        "dry_run": False,
        "treffer": [{"job_id": "9001", "titel": "PLM Berater (m/w/d)", "firma": "Sonnenhof Systeme AG",
                     "ort": "Musterstadt", "beschreibung": TEXT}]})


def _bulk(mcp, db):
    db.save_jobs([{"hash": "aa11bb22cc33", "title": "Einkaeufer (m/w/d)", "company": "Kupferberg Anlagenbau GmbH",
                   "url": "https://beispiel.example/1", "source": "manuell", "description": TEXT}])
    return _call(mcp, "stellen_bulk_bewerten", {"bewertung": "passt_nicht", "grund": "falsches_fachgebiet",
                                                "titel_enthaelt": ["Einkaeufer"], "dry_run": False})


def _bewerbung(mcp, db):
    return _call(mcp, "bewerbung_erstellen", {"title": "PLM Berater", "company": "Wiesengrund Software GmbH",
                                              "status": "in_vorbereitung"})


def _extraktion(mcp, db):
    doc_id = db.add_document({"filename": "lebenslauf.txt", "file_path": "/tmp/lebenslauf.txt",
                              "doc_type": "lebenslauf", "extracted_text": "Platzhalter"})
    lauf_id = db.add_extraction_history({
        "document_id": doc_id, "profile_id": db.get_active_profile_id(), "extraction_type": "test_1368",
        "extracted_fields": {"praeferenzen": {"arbeitsmodell": "remote"}}})
    return _call(mcp, "extraktion_anwenden", {"extraction_id": lauf_id, "bereiche": ["praeferenzen"]})


FAELLE = {
    "jobsuche_status": _jobsuche_status,
    "browser_treffer_uebernehmen": _browser,
    "linkedin_treffer_uebernehmen": _linkedin,
    "stellen_bulk_bewerten": _bulk,
    "bewerbung_erstellen": _bewerbung,
    "extraktion_anwenden": _extraktion,
}


def test_jedes_abschliessende_werkzeug_hat_einen_fall():
    assert set(FAELLE) == set(ABSCHLIESSENDE_WERKZEUGE)


@pytest.mark.parametrize("name", sorted(ABSCHLIESSENDE_WERKZEUGE))
def test_abschliessendes_werkzeug_traegt_den_naechsten_schritt(umgebung, name):
    mcp, db = umgebung
    antwort = FAELLE[name](mcp, db)
    assert isinstance(antwort, dict) and "fehler" not in antwort, antwort
    schritt = str(antwort.get("naechster_schritt") or "").strip()
    assert len(schritt) > 20, f"{name} ({ABSCHLIESSENDE_WERKZEUGE[name]}): kein naechster_schritt in {sorted(antwort)}"
