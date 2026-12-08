"""#1333: dieselbe Stelle an zwei Standorten ist keine Dublette.

Beide Wege (Abgleich im Suchlauf und Speichern) fragen dieselbe Funktion
`stellen_dublette.sicher_gleich`; der Ort geht ein, ein unbekannter Ort
aendert nichts. Datenbank isoliert, keine Netzabrufe.
"""
from __future__ import annotations

import os

import pytest

from bewerbungs_assistent.services import stellen_dublette as sd


@pytest.fixture
def db(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent.database import Database

    d = Database(db_path=tmp_path / "test.db")
    d.initialize()
    assert str(tmp_path) in str(d.db_path), f"DB nicht isoliert: {d.db_path}"
    yield d
    d.close()
    os.environ.pop("BA_DATA_DIR", None)


def _stelle(hash_, ort, quelle="arbeitnow", titel="Projektleiter (m/w/d)",
            text="Ein Anzeigentext mit genug Inhalt. "):
    return {
        "hash": hash_, "title": titel, "company": "Musterfirma GmbH",
        "location": ort, "url": f"https://{quelle}.example/stelle/{hash_}",
        "source": quelle, "description": text * 8,
    }


@pytest.mark.parametrize("a, b, verschieden", [
    ("München", "Hamburg", True),
    ("München", "München, Bayern", False),
    ("80331 München", "München (Hybrid)", False),
    ("Frankfurt", "Frankfurt am Main", False),
    ("Bad Homburg", "Bad Tölz", True),
    ("München", "", False),            # unbekannt ist kein "anderswo"
    ("München", "Remote", False),      # Remote ist kein Ort
    ("Deutschland", "Hamburg", False),
])
def test_orte_verschieden(a, b, verschieden):
    assert sd.orte_verschieden({"location": a}, {"location": b}) is verschieden


def test_gleicher_titel_zwei_orte_ist_keine_dublette():
    assert sd.sicher_gleich(_stelle("a", "München"), _stelle("b", "Hamburg")) == ""
    assert sd.finde(_stelle("a", "München"), [_stelle("b", "Hamburg")]) is None


def test_gleicher_ort_bleibt_dublette():
    treffer = sd.finde(_stelle("a", "München", quelle="stepstone"),
                       [_stelle("b", "München, Bayern")])
    assert treffer and treffer["sicherheit"] == sd.SICHER, treffer


def test_unbekannter_ort_bleibt_beim_alten_verhalten():
    treffer = sd.finde(_stelle("a", ""), [_stelle("b", "Hamburg")])
    assert treffer and treffer["sicherheit"] == sd.SICHER, treffer


def test_gleiche_url_bleibt_dieselbe_anzeige():
    a, b = _stelle("a", "München"), _stelle("b", "Hamburg")
    b["url"] = a["url"]
    assert sd.sicher_gleich(a, b) == "url"


def test_speichern_behaelt_beide_standorte(db):
    db.save_jobs([_stelle("ort1", "Hamburg"), _stelle("ort2", "München")])
    aktiv = {j["location"] for j in db.get_active_jobs()}
    assert aktiv == {"Hamburg", "München"}, aktiv


def test_speichern_sortiert_gleichen_ort_als_duplikat_aus(db):
    db.save_jobs([_stelle("ort1", "München")])
    db.save_jobs([_stelle("ort2", "München", quelle="stepstone")])
    aktiv = db.get_active_jobs()
    assert len(aktiv) == 1, [j["hash"] for j in aktiv]


def _lauf(db, monkeypatch, treffer):
    from bewerbungs_assistent.job_scraper import arbeitnow, rohtreffer, run_search

    def an(_p):
        rohtreffer.melde("arbeitnow", len(treffer))
        return [dict(t) for t in treffer]
    monkeypatch.setattr(arbeitnow, "search_arbeitnow", an)
    job_id = db.create_background_job("jobsuche", {})
    run_search(db, job_id, {"quellen": ["arbeitnow"], "keywords": ["projektleiter"]})
    return db.get_background_job(job_id)


def test_suchlauf_behaelt_beide_standorte(db, monkeypatch):
    """AK 1 + 3: der Abgleich im Lauf folgt derselben Regel."""
    _lauf(db, monkeypatch, [_stelle("l1", "München"), _stelle("l2", "Hamburg", text="Laenger. ")])
    aktiv = {j["location"] for j in db.get_active_jobs()}
    assert aktiv == {"Hamburg", "München"}, aktiv


def test_suchlauf_fasst_gleichen_ort_zusammen(db, monkeypatch):
    _lauf(db, monkeypatch, [_stelle("l1", "München"), _stelle("l2", "München, Bayern")])
    assert len(db.get_active_jobs()) == 1


def test_suchlauf_nutzt_die_gemeinsame_funktion():
    """Eine Funktion, zwei Aufrufer: kein eigener Schluessel im Lauf."""
    from pathlib import Path
    quelle = (Path(__file__).resolve().parents[1] / "src" / "bewerbungs_assistent"
              / "job_scraper" / "__init__.py").read_text(encoding="utf-8")
    assert "_dublette.sicher_gleich(" in quelle
    assert "job.get('company','')}{job.get('title','')}" not in quelle
