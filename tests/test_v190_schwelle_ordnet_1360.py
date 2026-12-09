"""1.9.0 — #1360 und #1116: die Score-Schwelle ordnet, sie blendet nicht aus.

Grundsatz des Inhabers (10.11.2026): kein Filter, den der Mensch nicht selbst
gesetzt hat. Der einzige Filter, der bei den Stellen bleibt, sind die
aussortierten. Eine Schwelle im Code ist kein vom Menschen gesetzter Filter.

- `stellen_anzeigen()` ohne Parameter liefert den ganzen aktiven Bestand; die
  Stellen unter der Schwelle stehen am Ende und tragen `unter_schwelle`.
- `schwelle_anwenden=True` blendet sie aus (nur auf ausdruecklichen Wunsch).
- Ein ausdrueckliches "ignorieren" an einem Regler gilt weiter (vom Menschen
  gesetzt) und wird getrennt gezaehlt.
- Der Stellen-Tab oeffnet mit beiden Schaltern AUS (er sendet das Abschalten),
  `sortieren()` stellt die Stellen unter der Schwelle in jeder Sortierung ans
  Ende, die Antwort nennt die Zahl fuer den Trenner.
Alle Firmen und Orte sind erfunden.
"""
import importlib
import logging
import os
import sys
from pathlib import Path

import pytest


def _repo() -> Path:
    return Path(__file__).resolve().parents[1]


sys.path.insert(0, str(_repo() / "src"))


@pytest.fixture
def db(tmp_path):
    """QA-Isolation (HART): eigenes Temp-Verzeichnis, hart geprueft."""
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


def _werkzeug(db, name):
    from bewerbungs_assistent.tools import jobs as job_tools
    gesammelt = {}

    class _Sammler:
        def tool(self, *a, **kw):
            def deko(fn):
                gesammelt[fn.__name__] = fn
                return fn
            return deko

    job_tools.register(_Sammler(), db, logging.getLogger("test"))
    return gesammelt[name]


def _stelle(hash_, score, **extra):
    stelle = {
        "hash": hash_, "title": f"Fachrolle {hash_}", "company": f"Musterwerk {hash_} GmbH",
        "location": "Musterstadt", "score": score,
        "url": f"https://example.org/stelle/{hash_}", "source": "manuell",
        "description": "Eine ausfuehrliche Stellenbeschreibung. " * 8,
    }
    stelle.update(extra)
    return stelle


def _kurz(s):
    return s["hash"].split(":")[-1]


def test_ohne_parameter_kommen_0_3_und_minus_50_punkte(db):
    """AK #1360: eine aktive Stelle mit 0, 3 und -50 Punkten erscheint ohne Parameter."""
    db.save_jobs([_stelle("null0001", 0), _stelle("drei0001", 3),
                  _stelle("minus001", -50), _stelle("stark001", 20)])
    db.set_scoring_config("schwellenwert", "auto_ignore", 5)
    antwort = _werkzeug(db, "stellen_anzeigen")()
    assert antwort["anzahl_gesamt"] == 4, antwort
    reihe = [_kurz(s) for s in antwort["stellen"]]
    assert set(reihe) == {"null0001", "drei0001", "minus001", "stark001"}
    # AK #1116: unter der Schwelle am Ende und markiert
    assert reihe[0] == "stark001"
    markiert = {_kurz(s): s.get("unter_schwelle", False) for s in antwort["stellen"]}
    assert markiert == {"stark001": False, "null0001": True, "drei0001": True, "minus001": True}
    assert antwort["unter_schwelle_anzahl"] == 3
    assert antwort["unter_schwelle_ab_platz"] == 2
    assert "durch_schwelle_verborgen" not in antwort


def test_gleiche_zahl_wie_der_stellen_tab(db):
    """AK #1360: stellen_anzeigen() liefert dieselbe Anzahl wie der Tab „Aktive (n)“."""
    from bewerbungs_assistent.services import stellen_liste
    db.save_jobs([_stelle("drei0002", 3), _stelle("stark002", 20)])
    db.set_scoring_config("schwellenwert", "auto_ignore", 5)
    jobs = db.get_active_jobs(exclude_blacklisted=True)
    db._mit_scoring_reglern(jobs, sortieren=False)
    # so fragt der Stellen-Tab beim Oeffnen (beide Schalter AUS, JobsPage)
    tab = stellen_liste.aufbereiten(jobs, {"rahmen_ausblenden": "false", "schwelle_ausblenden": "false"})
    mcp = _werkzeug(db, "stellen_anzeigen")()
    assert tab["treffer"] == mcp["anzahl_gesamt"] == 2
    assert tab["unter_schwelle_anzahl"] == 1


def test_schwelle_nur_auf_ausdruecklichen_wunsch(db):
    db.save_jobs([_stelle("drei0003", 3), _stelle("stark003", 20)])
    db.set_scoring_config("schwellenwert", "auto_ignore", 5)
    antwort = _werkzeug(db, "stellen_anzeigen")(schwelle_anwenden=True)
    assert [_kurz(s) for s in antwort["stellen"]] == ["stark003"]
    assert antwort["durch_schwelle_verborgen"] == 1
    assert "stellen_anzeigen()" in antwort["schwellen_hinweis"]


def test_veraltetes_ohne_schwelle_bricht_nichts(db):
    """Ein Aufruf aus einer aelteren Unterhaltung scheitert nicht."""
    db.save_jobs([_stelle("drei0004", 3)])
    db.set_scoring_config("schwellenwert", "auto_ignore", 5)
    antwort = _werkzeug(db, "stellen_anzeigen")(ohne_schwelle=True)
    assert antwort["anzahl_gesamt"] == 1


def test_ausdrueckliches_ignorieren_gilt_und_wird_benannt(db):
    """Vom Menschen gesetzt: die Regel bleibt ein Filter, getrennt gezaehlt."""
    db.save_jobs([_stelle("zeitarb2", 20, employment_type="zeitarbeit"), _stelle("fest0002", 20)])
    db.set_scoring_config("stellentyp", "zeitarbeit", 0, ignore_flag=True)
    antwort = _werkzeug(db, "stellen_anzeigen")()
    assert [_kurz(s) for s in antwort["stellen"]] == ["fest0002"]
    assert antwort["durch_regel_verborgen"] == 1
    assert "durch_schwelle_verborgen" not in antwort


def test_stellen_tab_vorgabe_aus_und_ans_ende_in_jeder_sortierung():
    from bewerbungs_assistent.services import stellen_liste as sl
    quelle = (_repo() / "frontend" / "src" / "pages" / "JobsPage.jsx").read_text(encoding="utf-8-sig")
    oeffnen = quelle[quelle.index("schwelleAusblenden: false") - 400:quelle.index("schwelleAusblenden: false")]
    assert "rahmenAusblenden: false" in oeffnen
    jobs = [{"hash": "u1", "title": "Alpha", "score": 2, "unter_schwelle": True, "description": "x" * 400},
            {"hash": "o1", "title": "Zulu", "score": 9, "description": "x" * 400},
            {"hash": "u2", "title": "Beta", "score": 1, "unter_schwelle": True, "description": "x" * 400}]
    for sort in sl.SORTIERUNGEN:
        reihe = [j["hash"] for j in sl.sortieren(jobs, sort)]
        assert reihe[0] == "o1", (sort, reihe)
    # Der Schalter bleibt
    aus = sl.aufbereiten(jobs, {"schwelle_ausblenden": "true"})
    assert [j["hash"] for j in aus["jobs"]] == ["o1"]
    assert aus["schwelle_verborgen"] == 2


def test_angepinnt_bleibt_oben():
    from bewerbungs_assistent.services import stellen_liste as sl
    jobs = [{"hash": "o1", "score": 9}, {"hash": "p1", "score": 1, "unter_schwelle": True, "is_pinned": 1}]
    assert [j["hash"] for j in sl.sortieren(jobs)] == ["p1", "o1"]


def test_frontend_zeigt_den_trenner():
    quelle = (_repo() / "frontend" / "src" / "pages" / "JobsPage.jsx").read_text(encoding="utf-8")
    assert "istSchwellenTrenner(filteredJobs, index)" in quelle
    assert "schwellenTrennerText(ansichtMeta.unter_schwelle_anzahl)" in quelle
    assert "schwelleAusblenden: false" in quelle
