"""1.9.0 — #1421: Entfernungsregler.

Punkt 1: eine vollstaendig remote ausgeschriebene Stelle bekommt keinen
Entfernungsabzug (dieselbe Regel wie der Rahmendaumen, `services/rahmen.py`).
Befund 2: "ignorieren" an einer Entfernungsstufe wurde gespeichert und nie
gelesen. Punkt 4: `scoring_vorschau` nennt die Zahl der Liste und erklaert,
warum `final_score` davon abweicht.
Alle Orte und Firmen sind erfunden.
"""
import importlib
import logging
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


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


def _job(remote, km=49, **extra):
    job = {"hash": f"j{remote}", "title": "Projektleitung", "company": "Musterwerk GmbH",
           "employment_type": "festanstellung", "remote_level": remote, "distance_km": km}
    job.update(extra)
    return job


def _entfernung(ergebnis):
    return [a for a in ergebnis["adjustments"] if a["dimension"] == "Entfernung"]


def test_voll_remote_kostet_keine_entfernung(db):
    from bewerbungs_assistent.services.scoring_service import apply_scoring_adjustments
    remote = apply_scoring_adjustments(_job("remote"), 10, db)
    hybrid = apply_scoring_adjustments(_job("hybrid"), 10, db)
    assert [a["punkte"] for a in _entfernung(remote)] == [0]
    assert "remote" in _entfernung(remote)[0]["detail"]
    # Hybrid loest die Grenze nicht
    assert _entfernung(hybrid) and _entfernung(hybrid)[0]["punkte"] < 0


def test_ignorieren_an_der_entfernungsstufe_greift(db):
    from bewerbungs_assistent.services.scoring_service import apply_scoring_adjustments
    for stufe, wert in (("50", -2), ("80", -5), ("999", -8)):
        db.set_scoring_config("entfernung_fest", stufe, wert, ignore_flag=True)
    hybrid = apply_scoring_adjustments(_job("hybrid"), 10, db)
    assert hybrid["ignored"] is True
    assert hybrid["ignoriert_vom_menschen"] is True
    assert _entfernung(hybrid)[0]["aktion"] == "IGNORIERT"
    # nah (unter 30 km, Stufe ohne ignorieren) bleibt
    nah = apply_scoring_adjustments(_job("vor_ort", km=12), 10, db)
    assert nah["ignored"] is False
    # voll remote wird nicht verworfen
    remote = apply_scoring_adjustments(_job("remote"), 10, db)
    assert remote["ignored"] is False


def test_voreinstellung_ignorieren_ist_kein_filter_des_menschen(db):
    """#1360: Werkstudent steht ab Werk auf ignorieren - das blendet in stellen_anzeigen nichts aus."""
    from bewerbungs_assistent.services.scoring_service import apply_scoring_adjustments
    from bewerbungs_assistent.tools import jobs as job_tools
    erg = apply_scoring_adjustments(_job("vor_ort", km=5, employment_type="werkstudent"), 10, db)
    assert erg["ignored"] is True and erg["ignoriert_vom_menschen"] is False

    db.save_jobs([{"hash": "prakt001", "title": "Werkstudent Einkauf", "company": "Musterwerk GmbH",
                   "employment_type": "werkstudent", "score": 10, "url": "https://example.org/p/1",
                   "description": "Eine ausfuehrliche Stellenbeschreibung. " * 8}])
    gesammelt = {}

    class _Sammler:
        def tool(self, *a, **kw):
            def deko(fn):
                gesammelt[fn.__name__] = fn
                return fn
            return deko

    job_tools.register(_Sammler(), db, logging.getLogger("test"))
    antwort = gesammelt["stellen_anzeigen"]()
    assert antwort["anzahl_gesamt"] == 1, antwort
    # setzt der Mensch die Regel selbst, blendet sie aus
    db.set_scoring_config("stellentyp", "werkstudent", -8, ignore_flag=True)
    antwort = gesammelt["stellen_anzeigen"]()
    assert antwort.get("anzahl", antwort.get("anzahl_gesamt")) == 0
    assert antwort["durch_regel_verborgen"] == 1


def test_vorschau_erklaert_die_listenzahl(db):
    from bewerbungs_assistent.tools import analyse as analyse_tools
    db.save_jobs([{"hash": "vorschau1", "title": "Projektleitung", "company": "Musterwerk GmbH",
                   "employment_type": "festanstellung", "remote_level": "vor_ort", "distance_km": 70,
                   "score": 6, "url": "https://example.org/v/1",
                   "description": "Eine ausfuehrliche Stellenbeschreibung. " * 8}])
    gesammelt = {}

    class _Sammler:
        def tool(self, *a, **kw):
            def deko(fn):
                gesammelt[fn.__name__] = fn
                return fn
            return deko

        def prompt(self, *a, **kw):
            return lambda fn: fn

        def resource(self, *a, **kw):
            return lambda fn: fn

    analyse_tools.register(_Sammler(), db, logging.getLogger("test"))
    v = gesammelt["scoring_vorschau"]("vorschau1")
    assert v["punkte_in_der_liste"] == 6
    assert v["final_score"] < 6
    assert "Reihenfolge" in v["punkte_erklaerung"]
