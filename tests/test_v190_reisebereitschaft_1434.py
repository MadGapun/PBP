"""1.9.0 — #1434: die Reisebereitschaft hat Leser.

Der vorhandene Wert (keine | gering | mittel | hoch, Profil-Praeferenzen) steht als
Rahmenzeile in `fit_analyse` und im Abgleich-Prompt; `stelle_urteil_speichern`
weist darauf hin, wenn eine Begruendung die Reise nennt. Keine neue Skala, kein
Umdeuten; die blosse Vorgabe "mittel" gilt als unbestaetigt (unbekannt ist ein
eigener Zustand). Eingabefeld: Profil › Suche & Bewertung.
Alle Firmen sind erfunden.
"""
import importlib
import logging
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


@pytest.fixture
def db(tmp_path):
    alt = os.environ.get("BA_DATA_DIR")
    os.environ["BA_DATA_DIR"] = str(tmp_path / "daten")
    from bewerbungs_assistent import database as _database
    importlib.reload(_database)
    datenbank = _database.Database()
    datenbank.initialize()
    assert str(tmp_path) in str(datenbank.db_path), f"DB nicht isoliert: {datenbank.db_path}"
    try:
        yield datenbank
    finally:
        if alt is None:
            os.environ.pop("BA_DATA_DIR", None)
        else:
            os.environ["BA_DATA_DIR"] = alt


def _werkzeuge(db):
    from bewerbungs_assistent.tools import jobs as job_tools
    from bewerbungs_assistent.tools import profil as profil_tools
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
    profil_tools.register(_S(), db, logging.getLogger("test"))
    return gesammelt


def _stelle(db):
    db.save_jobs([{"hash": "reise001", "title": "Servicetechniker (m/w/d)", "company": "Musterwerk GmbH",
                   "location": "Musterstadt", "score": 5, "url": "https://jobs.example.org/r/1",
                   "description": "Reisebereitschaft national und international (80 %). " * 6}])
    return db.resolve_job_hash("reise001")


def test_hoch_steht_als_rahmenzeile_in_fit_analyse(db):
    w = _werkzeuge(db)
    w["profil_erstellen"](name="Muster Person", reisebereitschaft="hoch")
    _stelle(db)
    erg = w["fit_analyse"]("reise001")
    rahmen = erg["reisebereitschaft"]
    assert rahmen["wert"] == "hoch" and rahmen["bestaetigt"] is True
    assert "kein Kriterium" in rahmen["text"] and "Nicht als Risiko" in rahmen["text"]
    # PBP selbst nennt die Reise nicht als Risiko
    assert not any("reise" in str(r).lower() for r in erg.get("risks") or [])


def test_vorgabe_mittel_ist_unbestaetigt_und_fehlend_ist_unbekannt():
    from bewerbungs_assistent.services import reisebereitschaft as r
    assert r.rahmen(None)["wert"] is None and "unbekannt" in r.rahmen(None)["text"]
    vorgabe = r.rahmen({"preferences": {"reisebereitschaft": "mittel"}})
    assert vorgabe["bestaetigt"] is False and "nicht bestätigt" in vorgabe["text"]
    gesetzt = r.rahmen({"preferences": '{"reisebereitschaft": "mittel", "reisebereitschaft_bestaetigt": true}'})
    assert gesetzt["bestaetigt"] is True and gesetzt["wert"] == "mittel"
    # kein Umdeuten: ein fremder Wert wird nicht in eine Stufe gebogen
    assert r.rahmen({"preferences": {"reisebereitschaft": "75"}})["wert"] is None


def test_reisewort_in_beiden_richtungen():
    from bewerbungs_assistent.services import reisebereitschaft as r
    for ja in ("Reiseanteil 90 %", "viele Dienstreisen", "Reisetätigkeit klären"):
        assert r.nennt_reise(ja), ja
    for nein in ("Preise verhandeln", "Gehalt passt", ""):
        assert not r.nennt_reise(nein), nein


def test_urteil_mit_reise_bekommt_den_hinweis(db):
    w = _werkzeuge(db)
    w["profil_erstellen"](name="Muster Person", reisebereitschaft="hoch")
    _stelle(db)
    mit = w["stelle_urteil_speichern"]("reise001", "BEDINGT", "Fachlich passend, Reisetätigkeit im Gespräch klären.")
    assert "kein Kriterium" in mit["reise_hinweis"] and "ohne sie neu speichern" in mit["reise_hinweis"]
    ohne = w["stelle_urteil_speichern"]("reise001", "BEDINGT", "Fachlich passend, Gehalt offen.")
    assert "reise_hinweis" not in ohne


def test_abgleich_prompt_nennt_die_regel(db):
    w = _werkzeuge(db)
    w["profil_erstellen"](name="Muster Person", reisebereitschaft="hoch")
    from bewerbungs_assistent.prompts import build_stellen_abgleich_prompt
    text = build_stellen_abgleich_prompt(db)
    assert "Reisebereitschaft hoch" in text


def test_eingabefeld_in_der_oberflaeche():
    quelle = (ROOT / "frontend" / "src" / "pages" / "ProfilePage.jsx").read_text(encoding="utf-8")
    assert 'data-testid="reisebereitschaft"' in quelle
    assert "reisebereitschaft_bestaetigt: Boolean(event.target.value)" in quelle
