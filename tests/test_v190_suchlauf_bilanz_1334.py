"""#1334: der Suchlauf verliert keine Stelle mehr ohne Zaehler.

1. Bilanz: geliefert = uebergeben + Summe der Verluste (je Grund eine Zahl).
2. Altersfilter und Abgleich im Lauf zaehlen mit; die Leer-Meldung nennt die
   Altersgrenze und den naechsten Schritt.
3. Stufe 2 der Wiedergaenger-Automatik (still ignorieren) laeuft erst nach
   denselben Schutzpruefungen wie Stufe 1.

Testdaten fiktiv, jede Datenbank isoliert (BA_DATA_DIR), keine Netzabrufe.
"""
from __future__ import annotations

import importlib
import os
from datetime import datetime, timedelta

import pytest

from bewerbungs_assistent.job_scraper import laufbilanz, zero_treffer_diagnose

TEXT = ("Ihre Aufgaben: Bearbeitung der Vorgaenge, Abstimmung mit den "
        "Fachbereichen, Pflege der Unterlagen. Ihr Profil: abgeschlossene "
        "Ausbildung, sicherer Umgang mit den gaengigen Programmen. ") * 2


@pytest.fixture
def db(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent import database

    importlib.reload(database)
    d = database.Database()
    d.initialize()
    assert str(tmp_path) in str(d.db_path), f"DB nicht isoliert: {d.db_path}"
    d.save_profile({"name": "Test 1334"})
    try:
        yield d
    finally:
        d.close()
        os.environ.pop("BA_DATA_DIR", None)


def _treffer(kennung, titel, firma="Musterfirma GmbH", ort="Musterstadt", alter_tage=1):
    datum = (datetime.now() - timedelta(days=alter_tage)).isoformat()
    return {"hash": kennung, "title": titel, "company": firma, "location": ort,
            "url": f"https://arbeitnow.example/1334/{kennung}", "source": "arbeitnow",
            "description": TEXT, "found_at": datum}


def _lauf(db, monkeypatch, treffer):
    from bewerbungs_assistent.job_scraper import arbeitnow, rohtreffer, run_search

    def an(_p):
        rohtreffer.melde("arbeitnow", len(treffer))
        return [dict(t) for t in treffer]
    monkeypatch.setattr(arbeitnow, "search_arbeitnow", an)
    job_id = db.create_background_job("jobsuche", {})
    run_search(db, job_id, {"quellen": ["arbeitnow"], "keywords": ["sachbearbeitung"]})
    return db.get_background_job(job_id)


def test_laufbilanz_rechnet_den_rest():
    b = laufbilanz(10, 6, {"zu_alt": 3, "im_lauf_doppelt": 0})
    assert b == {"geliefert": 10, "uebergeben": 6, "verluste": {"zu_alt": 3}, "offen": 1}


def test_bilanz_geht_auf_und_nennt_jeden_grund(db, monkeypatch):
    """AK 1 + 3: je Grund eine Zahl, die Summe geht auf."""
    treffer = [
        _treffer("a1", "Sachbearbeiter Einkauf"),
        _treffer("a1", "Sachbearbeiter Einkauf"),                 # gleicher Hash
        _treffer("a2", "Sachbearbeiter Einkauf"),                 # gleiche Stelle, andere Kennung
        _treffer("a3", "Sachbearbeiter Lager", alter_tage=60),   # zu alt
        _treffer("a4", "Sachbearbeiter Versand"),
    ]
    job = _lauf(db, monkeypatch, treffer)
    erg = job["result"]
    b = erg["bilanz"]
    assert b["geliefert"] == 5, b
    assert b["offen"] == 0, b
    assert b["verluste"] == {"im_lauf_doppelt": 2, "zu_alt": 1}, b
    assert b["uebergeben"] == 2, b
    assert erg["alter_grenze_tage"] == 21
    assert "Nicht übernommen" in job["message"] and "älter als 21 Tage" in job["message"], job["message"]


def test_bilanz_zaehlt_bekannte_stellen(db, monkeypatch):
    _lauf(db, monkeypatch, [_treffer("b1", "Sachbearbeiter Einkauf")])
    job = _lauf(db, monkeypatch, [_treffer("b1", "Sachbearbeiter Einkauf"),
                                   _treffer("b2", "Sachbearbeiter Versand")])
    b = job["result"]["bilanz"]
    assert b["offen"] == 0 and b["verluste"].get("duplikate_db") == 1, b


def test_erster_lauf_nur_alte_anzeigen_nennt_die_grenze(db, monkeypatch):
    """AK 2: die Leer-Meldung nennt die Altersgrenze und den naechsten Schritt."""
    job = _lauf(db, monkeypatch, [_treffer("c1", "Sachbearbeiter Einkauf", alter_tage=40),
                                   _treffer("c2", "Sachbearbeiter Lager", alter_tage=50)])
    diagnose = job["result"]["diagnose"]
    assert "älter als 21 Tage" in diagnose, diagnose
    assert "Nächster Schritt" in diagnose, diagnose
    assert job["result"]["bilanz"]["verluste"] == {"zu_alt": 2}


def test_diagnose_ohne_altersverlust_bleibt_wie_bisher():
    text = zero_treffer_diagnose({}, {"x": {"status": "ok", "count": 3}}, 1, 0, 0,
                                 filterstufen={"unter_schwelle": 3}, alter_grenze_tage=21)
    assert "älter als" not in text and "unter der Score-Schwelle" in text


def test_jeder_verlustgrund_hat_einen_klartext():
    """Ein neuer Zaehler ohne Text faellt hier auf (nicht still als Schluessel)."""
    import re
    from pathlib import Path

    from bewerbungs_assistent.job_scraper import VERLUST_TEXT
    quelle = (Path(__file__).resolve().parents[1] / "src" / "bewerbungs_assistent"
              / "job_scraper" / "__init__.py").read_text(encoding="utf-8")
    schluessel = set(re.findall(r'verluste\["([a-z_]+)"\]', quelle))
    schluessel |= {"duplikate_db", "blacklist", "bereits_bewertet"}
    assert schluessel <= set(VERLUST_TEXT), schluessel - set(VERLUST_TEXT)


# ── Stufe 2 der Automatik: erst die Schutzpruefungen ───────────────────

def _aussortiert(db, kennung, titel, firma, grund):
    db.save_jobs([{"hash": kennung, "title": titel, "company": firma,
                   "location": "Musterstadt", "url": f"https://example.com/1334/{kennung}",
                   "source": "manuell", "_manual_entry": True,
                   "description": TEXT, "score": 5}])
    voll = db.resolve_job_hash(kennung)
    assert db.dismiss_job(voll, grund)


def test_stufe2_ignoriert_nicht_gegen_einen_pflichtbegriff(db):
    from bewerbungs_assistent.services import stellen_automatik as sa
    _aussortiert(db, "d1", "Lohnbuchhaltung Sachbearbeitung", "Musterfirma GmbH",
                 "falsches_fachgebiet")
    neu = {"hash": "neu", "title": "Lohnbuchhaltung Sachbearbeitung",
           "company": "Musterfirma GmbH", "location": "Musterstadt", "description": TEXT}
    # Ohne Pflichtbegriff: die Kombination war schon weg -> still ignorieren.
    assert sa.entscheide(db, neu)["aktion"] == "ignorieren"
    # Mit Pflichtbegriff, den die Stelle traegt: der Schutz greift VOR Stufe 2.
    db.set_search_criteria("keywords_muss", ["Lohnbuchhaltung"])
    e = sa.entscheide(db, neu, kriterien=sa.kriterien_laden(db))
    assert e["aktion"] != "ignorieren", e
    assert "Pflichtbegriff" in (e.get("hinweis") or ""), e
