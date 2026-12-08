"""1.9.0 — #1343: eine als Dublette abgelehnte Anlage verliert den eingefuegten Text nicht.

1. Aehnliche Stelle derselben Firma ("Projektleiter Anlagenbau" / "...technik"):
   die Ablehnung nennt die gefundene Stelle und BEIDE Auswege
   (stelle_bearbeiten(beschreibung=...) und force=True).
2. Gleiche Kennung und die vorhandene Stelle hat keinen Anzeigentext: der Text
   wird dorthin uebernommen (nie ein vorhandener ueberschrieben).
3. Der Hinweis der Fit-Analyse bei fehlendem Text nennt nur Wege, die bei einer
   vorhandenen Stelle funktionieren.
Alle Firmen sind erfunden.
"""
import importlib
import logging
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

TEXT = ("Wir suchen eine Projektleitung für den Anlagenbau. Aufgaben: Planung, "
        "Steuerung, Abnahme. Anforderungen: Studium, fünf Jahre Erfahrung. ") * 3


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

    job_tools.register(_S(), db, logging.getLogger("test"))
    return gesammelt


def test_aehnliche_stelle_nennt_beide_auswege(db):
    w = _werkzeuge(db)
    erste = w["stelle_manuell_anlegen"](titel="Projektleiter Anlagenbau (m/w/d)",
                                        firma="Musterfirma GmbH", beschreibung=TEXT,
                                        url="https://jobs.example.org/a")
    assert erste.get("hash") or erste.get("job_hash") or erste.get("status") != "bereits_vorhanden"
    zweite = w["stelle_manuell_anlegen"](titel="Projektleiter Anlagenbau Nord (m/w/d)",
                                         firma="Musterfirma GmbH", beschreibung=TEXT + " Zweite.")
    assert zweite.get("warnung") == "duplikat_aktive_stelle", zweite
    assert zweite["vorhandene_stelle"]["titel"].startswith("Projektleiter Anlagenbau")
    wege = zweite["auswege"]
    assert "stelle_bearbeiten(" in wege["dieselbe_stelle"] and "beschreibung=" in wege["dieselbe_stelle"]
    assert "force=True" in wege["andere_stelle"]
    assert "NICHT gespeichert" in zweite["beschreibung_hinweis"]
    assert "Identische" not in zweite["nachricht"]
    # Der Ausweg funktioniert: force=True legt sie an
    dritte = w["stelle_manuell_anlegen"](titel="Projektleiter Anlagenbau Nord (m/w/d)",
                                         firma="Musterfirma GmbH", beschreibung=TEXT + " Zweite.",
                                         force=True)
    assert dritte.get("status") != "bereits_vorhanden" and "auswege" not in dritte


def test_gleiche_kennung_uebernimmt_den_text_in_die_leere_stelle(db):
    w = _werkzeuge(db)
    w["stelle_manuell_anlegen"](titel="Disponent (m/w/d)", firma="Beispiel AG",
                                url="https://jobs.example.org/d")
    nochmal = w["stelle_manuell_anlegen"](titel="Disponent (m/w/d)", firma="Beispiel AG",
                                          url="https://jobs.example.org/d", beschreibung=TEXT)
    assert nochmal["grund"] == "gleiche_kennung"
    assert nochmal["beschreibung_uebernommen"] is True
    gespeichert = db.get_job(nochmal["existing_hash"])
    assert TEXT.strip()[:40] in (gespeichert.get("description") or "")


def test_gleiche_kennung_ueberschreibt_keinen_vorhandenen_text(db):
    w = _werkzeuge(db)
    w["stelle_manuell_anlegen"](titel="Disponent (m/w/d)", firma="Beispiel AG",
                                url="https://jobs.example.org/d", beschreibung=TEXT)
    nochmal = w["stelle_manuell_anlegen"](titel="Disponent (m/w/d)", firma="Beispiel AG",
                                          url="https://jobs.example.org/d",
                                          beschreibung="Ganz anderer Text. " * 10)
    assert "beschreibung_uebernommen" not in nochmal
    assert "stelle_bearbeiten(" in nochmal["auswege"]["dieselbe_stelle"]
    assert "force=True" not in nochmal["auswege"]["andere_stelle"]   # hilft hier nicht
    assert "Ganz anderer" not in (db.get_job(nochmal["existing_hash"]).get("description") or "")


def test_fit_hinweis_nennt_nur_wege_fuer_vorhandene_stellen():
    quelle = (Path(__file__).resolve().parents[1] / "src" / "bewerbungs_assistent"
              / "job_scraper" / "__init__.py").read_text(encoding="utf-8")
    assert "stelle_manuell_anlegen oder URL öffnen" not in quelle
    assert "stellenbeschreibung_nachladen(hash)" in quelle
