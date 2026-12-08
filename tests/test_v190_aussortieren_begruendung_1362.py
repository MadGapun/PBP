"""1.9.0 — #1362: Aussortieren mit nachvollziehbarem Grund.

- `stelle_einordnen` und `stellen_bulk_bewerten` nehmen eine Begruendung
  (Freitext) an; bei `sonstiges` ist sie Pflicht. Die Gruende bleiben NUR aus der
  Liste - der Freitext ist eine zusaetzliche Notiz (`dismiss_note`).
- Ueber MCP sortiert Claude aus: Herkunft `claude`, nicht `ich` (Kommentar in #1288).
- Taucht die Stelle wieder auf, nennt `aussortierte_dublette` Grund, Begruendung,
  Herkunft und Datum.
Alle Firmen sind erfunden.
"""
import importlib
import logging
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

TEXT = "Aufgaben: Disposition und Einkauf im Lager, Planung der Touren. " * 4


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
    titel = ["Buchhalter Kreditoren (m/w/d)", "Vertriebsinnendienst (m/w/d)",
             "Disponent Lager Nord (m/w/d)"]
    datenbank.save_jobs([{"hash": f"aus{i:04d}", "title": titel[i],
                          "company": "Beispiel AG", "location": "Musterstadt", "score": 3,
                          "url": f"https://jobs.example.org/aus/{i}", "description": TEXT}
                         for i in range(3)])
    try:
        yield datenbank
    finally:
        if alt is None:
            os.environ.pop("BA_DATA_DIR", None)
        else:
            os.environ["BA_DATA_DIR"] = alt


def _w(db):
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


def _zeile(db, h):
    return dict(db.connect().execute(
        "SELECT is_active, dismiss_reason, dismiss_note, dismissed_by FROM jobs WHERE hash=?",
        (db.resolve_job_hash(h),)).fetchone())


def test_sonstiges_ohne_begruendung_wird_abgelehnt(db):
    erg = _w(db)["stelle_einordnen"]("aus0000", "passt_nicht", gruende=["sonstiges"])
    assert erg["feld"] == "begruendung" and "Begründung" in erg["fehler"]
    assert _zeile(db, "aus0000")["is_active"] == 1   # nichts aussortiert


def test_begruendung_und_herkunft_claude_werden_gespeichert(db):
    erg = _w(db)["stelle_einordnen"]("aus0000", "passt_nicht", gruende=["sonstiges"],
                                     begruendung="Nur Nachtschicht, kommt nicht in Frage.")
    assert erg["status"] == "aussortiert" and erg["herkunft"] == "claude"
    z = _zeile(db, "aus0000")
    assert z["dismiss_reason"] == "sonstiges"            # der Grund bleibt aus der Liste
    assert z["dismiss_note"] == "Nur Nachtschicht, kommt nicht in Frage."
    assert z["dismissed_by"] == "claude"


def test_ohne_sonstiges_bleibt_die_begruendung_freiwillig(db):
    erg = _w(db)["stelle_einordnen"]("aus0001", "passt_nicht", gruende=["zu_weit_entfernt"])
    assert erg["status"] == "aussortiert"
    assert _zeile(db, "aus0001")["dismissed_by"] == "claude"


def test_erfundener_grund_bleibt_verboten_auch_mit_begruendung(db):
    erg = _w(db)["stelle_einordnen"]("aus0001", "passt_nicht", gruende=["nachtschicht"],
                                     begruendung="Nur Nachtschicht.")
    assert "fehler" in erg
    assert _zeile(db, "aus0001")["is_active"] == 1


def test_bulk_mit_begruendung_und_pflicht_bei_sonstiges(db):
    w = _w(db)
    ohne = w["stellen_bulk_bewerten"]("passt_nicht", gruende=["sonstiges"], firma="Beispiel",
                                      dry_run=False)
    assert ohne["feld"] == "begruendung"
    # Die Vorschau zeigt die Treffer auch ohne Begruendung; die Pflicht gilt beim Anwenden.
    vorschau = w["stellen_bulk_bewerten"]("passt_nicht", gruende=["sonstiges"], firma="Beispiel")
    assert vorschau.get("anzahl_treffer") == 3, vorschau
    mit = w["stellen_bulk_bewerten"]("passt_nicht", gruende=["sonstiges"], firma="Beispiel",
                                     dry_run=False, begruendung="Firma zieht um, Standort offen.")
    assert mit.get("bearbeitet") == 3, mit
    for i in range(3):
        z = _zeile(db, f"aus{i:04d}")
        assert z["dismissed_by"] == "claude" and z["dismiss_note"] == "Firma zieht um, Standort offen."


def test_wiedergaenger_nennt_begruendung_herkunft_und_datum(db):
    w = _w(db)
    w["stelle_einordnen"]("aus0002", "passt_nicht", gruende=["sonstiges"],
                          begruendung="Nur Nachtschicht.")
    neu = w["stelle_manuell_anlegen"](titel="Disponent Lager Nord (m/w/d)", firma="Beispiel AG",
                                      ort="Musterstadt", beschreibung=TEXT,
                                      url="https://jobs.example.org/aus/neu")
    alt = neu.get("aussortierte_dublette")
    assert alt, neu
    assert alt["aussortiert_wegen"] == ["sonstiges"]
    assert alt["begruendung"] == "Nur Nachtschicht."
    assert alt["aussortiert_von"] == "Claude"
    assert alt["aussortiert_am"]
    assert "Nur Nachtschicht" in alt["hinweis"]


def test_dashboard_bleibt_ich():
    """Der Mensch im Dashboard sortiert weiter als `ich` aus (der Dienst ist die Vorgabe)."""
    import inspect
    from bewerbungs_assistent.services import aussortieren
    assert inspect.signature(aussortieren.aussortieren).parameters["herkunft"].default == "ich"
