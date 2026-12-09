"""#1334 (Rest, Entscheidung 09.12.2026): Knopf "Zeitraum erweitern".

Bringt ein Suchlauf nichts, weil alles zu alt war, bietet das Dashboard an,
den Zeitraum zu erweitern: doppelter bisheriger Zeitraum, hoechstens 60 Tage,
die Wirkung vorher als Satz; gespeichert ueber den bestehenden Setzer der
Suchkriterien (`POST /api/search-criteria`). Der naechste Lauf nimmt die
aelteren Anzeigen dann mit.

Testdaten fiktiv, jede Datenbank isoliert (BA_DATA_DIR), keine Netzabrufe.
"""
from __future__ import annotations

import importlib
import os
from datetime import datetime, timedelta

import pytest

from bewerbungs_assistent.services import suchzeitraum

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
    d.save_profile({"name": "Test 1334b"})
    try:
        yield d
    finally:
        d.close()
        os.environ.pop("BA_DATA_DIR", None)


def _treffer(kennung, titel, alter_tage):
    datum = (datetime.now() - timedelta(days=alter_tage)).isoformat()
    return {"hash": kennung, "title": titel, "company": "Musterfirma GmbH", "location": "Musterstadt",
            "url": f"https://arbeitnow.example/1334b/{kennung}", "source": "arbeitnow",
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


def _last(db):
    from fastapi.testclient import TestClient
    import bewerbungs_assistent.dashboard as dash
    vorher = dash._db
    dash._db = db
    try:
        return TestClient(dash.app).get("/api/jobsuche/last").json()
    finally:
        dash._db = vorher


def _setzen(db, tage):
    """Der bestehende Setzer, den der Knopf benutzt."""
    from fastapi.testclient import TestClient
    import bewerbungs_assistent.dashboard as dash
    vorher = dash._db
    dash._db = db
    try:
        r = TestClient(dash.app).post("/api/search-criteria", json={suchzeitraum.SCHLUESSEL: tage})
        assert r.status_code == 200, r.text
    finally:
        dash._db = vorher


@pytest.mark.parametrize("bisher, neu", [(21, 42), (7, 14), (40, 60), (59, 60)])
def test_vorschlag_verdoppelt_hoechstens_60(bisher, neu):
    v = suchzeitraum.vorschlag(bisher)
    assert v["bisher"] == bisher and v["neu"] == neu
    assert f"{neu} Tage" in v["satz"] and str(bisher) in v["satz"]


@pytest.mark.parametrize("bisher", [60, 90, 0, None, "unsinn"])
def test_kein_vorschlag_ohne_spielraum(bisher):
    assert suchzeitraum.vorschlag(bisher) is None


ALT = [_treffer("z1", "Sachbearbeiter Einkauf", 30), _treffer("z2", "Sachbearbeiter Lager", 35)]


def test_alles_zu_alt_bietet_den_knopf_an_und_der_naechste_lauf_nimmt_mehr(db, monkeypatch):
    job = _lauf(db, monkeypatch, ALT)
    erg = job["result"]
    assert erg["alter_grenze_tage"] == 21
    assert erg.get("alles_zu_alt") is True, erg
    assert "Zeitraum erweitern" in erg["diagnose"] and "42 Tage" in erg["diagnose"]

    last = _last(db)
    assert last["zeitraum_erweitern"]["bisher"] == 21
    assert last["zeitraum_erweitern"]["neu"] == 42

    _setzen(db, last["zeitraum_erweitern"]["neu"])
    assert suchzeitraum.gespeichert(db) == 42
    # Schon erweitert: der Knopf kommt fuer denselben Lauf nicht noch einmal.
    assert _last(db)["zeitraum_erweitern"] is None

    job2 = _lauf(db, monkeypatch, ALT)
    erg2 = job2["result"]
    assert erg2["alter_grenze_tage"] == 42, erg2
    assert not erg2["bilanz"]["verluste"].get("zu_alt"), erg2["bilanz"]
    assert not erg2.get("alles_zu_alt")


def test_frische_treffer_bieten_keinen_knopf(db, monkeypatch):
    _lauf(db, monkeypatch, [_treffer("f1", "Sachbearbeiter Einkauf", 2)])
    assert _last(db)["zeitraum_erweitern"] is None


def test_gespeicherter_zeitraum_ist_eine_untergrenze(db):
    assert suchzeitraum.wirksam(7, db) == 7
    db.set_search_criteria(suchzeitraum.SCHLUESSEL, 42)
    assert suchzeitraum.wirksam(7, db) == 42
    assert suchzeitraum.wirksam(50, db) == 50
    db.set_search_criteria(suchzeitraum.SCHLUESSEL, 500)
    assert suchzeitraum.gespeichert(db) == 60
