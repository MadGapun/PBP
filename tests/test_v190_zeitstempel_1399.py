"""#1399: die letzten Stellen mit Ortszeit ohne Zone lesen und schreiben über `services/uhr.py`.

Jeder Leser bekommt einen gemischten Bestand: UTC mit Zone (neu) und Ortszeit ohne Zone (Altbestand).
Alter und Reihenfolge müssen in beiden Formen stimmen. Wegwerf-Datenbank, erfundene Daten.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

import pytest


def _utc(**delta) -> str:
    return (datetime.now(timezone.utc) + timedelta(**delta)).isoformat()


def _lokal(**delta) -> str:
    return (datetime.now() + timedelta(**delta)).replace(microsecond=0).isoformat()


@pytest.fixture
def db(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent.database import Database
    d = Database(db_path=tmp_path / "test.db")
    d.initialize()
    assert str(tmp_path) in str(d.db_path), f"DB nicht isoliert: {d.db_path}"
    d.save_profile({"name": "Zeit Probe"})
    yield d
    d.close()
    os.environ.pop("BA_DATA_DIR", None)


# -- die Rechenhilfen ---------------------------------------------------------

def test_uhr_rechnet_mit_beiden_formen():
    from bewerbungs_assistent.services import uhr
    for wert in (_utc(hours=-3), _lokal(hours=-3)):
        a = uhr.alter(wert)
        assert timedelta(hours=2, minutes=59) < a < timedelta(hours=3, minutes=1), (wert, a)
        assert uhr.erreicht(wert)
    for wert in (_utc(hours=2), _lokal(hours=2)):
        assert not uhr.erreicht(wert), wert
    assert not uhr.erreicht("") and not uhr.erreicht(None) and not uhr.erreicht("kaputt")
    assert round(uhr.tage_zwischen(_lokal(days=-8), uhr.jetzt()), 1) == 8.0
    assert round(uhr.tage_zwischen(_utc(days=-8), uhr.jetzt()), 1) == 8.0
    assert uhr.jetzt_plus(stunden=24).endswith("+00:00")


# -- Quellen: Probelauf-Termin (database.py, job_scraper, tools/jobs.py) -------

def _quelle(db, name, reactivate_at, last_run="", failures=0, aktiv=0):
    db.connect().execute(
        "INSERT INTO scraper_health (scraper_name, is_active, reactivate_at, last_run, "
        "consecutive_failures) VALUES (?,?,?,?,?)", (name, aktiv, reactivate_at, last_run, failures))
    db.connect().commit()


def test_faellige_proben_mit_gemischtem_bestand(db):
    _quelle(db, "q_utc_vorbei", _utc(hours=-1))
    _quelle(db, "q_lokal_vorbei", _lokal(hours=-3))
    _quelle(db, "q_utc_spaeter", _utc(minutes=20))  # als Text (Berlin) schon "vorbei"
    _quelle(db, "q_lokal_spaeter", _lokal(minutes=30))
    faellig = [r["scraper_name"] for r in db.get_scrapers_due_for_probe()]
    assert faellig == ["q_lokal_vorbei", "q_utc_vorbei"], "nur Vergangenes, das Aeltere zuerst"


def test_quellen_einteilen_mit_gemischtem_bestand(db):
    from bewerbungs_assistent.job_scraper import quellen_einteilen
    _quelle(db, "q_lokal_vorbei", _lokal(minutes=-10))
    _quelle(db, "q_utc_spaeter", _utc(minutes=30))
    # aktiv, aber fuenf Fehler: Probe nach einer Woche ohne Lauf
    _quelle(db, "q_alt_utc", None, last_run=_utc(days=-8), failures=6, aktiv=1)
    _quelle(db, "q_neu_lokal", None, last_run=_lokal(days=-1), failures=6, aktiv=1)
    uebersprungen, defekt, probe = quellen_einteilen(db)
    assert {"q_lokal_vorbei", "q_alt_utc"} <= probe
    assert {"q_utc_spaeter", "q_neu_lokal"} <= uebersprungen
    assert not ({"q_utc_spaeter", "q_neu_lokal"} & probe)


def test_neue_probe_termine_tragen_eine_zone(db):
    _quelle(db, "q", None, aktiv=0)
    db.schedule_scraper_probe("q", success=False, hours=24)
    termin = db.connect().execute("SELECT reactivate_at FROM scraper_health WHERE scraper_name='q'").fetchone()[0]
    assert termin.endswith("+00:00")
    from bewerbungs_assistent.services import uhr
    assert timedelta(hours=23, minutes=59) < -uhr.alter(termin) < timedelta(hours=24, minutes=1)


# -- Kalibrierung: Cache-Alter --------------------------------------------------

@pytest.mark.parametrize("stempel, frisch", [
    (_utc(hours=-1), True), (_lokal(hours=-1), True),
    (_utc(hours=-30), False), (_lokal(hours=-30), False),
], ids=["utc-1h", "lokal-1h", "utc-30h", "lokal-30h"])  # #1353: feste Namen fuer pytest-xdist
def test_idf_cache_alter_in_beiden_formen(db, monkeypatch, stempel, frisch):
    from bewerbungs_assistent.services import kalibrierung as k
    criteria = {"keywords_muss": ["Lager"], "keywords_plus": [], "keywords_minus": []}
    db.set_setting(k.IDF_CACHE_KEY, json.dumps({"computed_at": stempel, "keywords": ["lager"],
                                                 "faktoren": {"lager": 0.123}}))
    monkeypatch.setattr(k, "berechne_idf_faktoren", lambda *_a, **_k: {"lager": 0.9})
    assert k.get_idf_faktoren(db, criteria) == ({"lager": 0.123} if frisch else {"lager": 0.9})
    if not frisch:
        neu = json.loads(db.get_setting(k.IDF_CACHE_KEY, ""))
        assert neu["computed_at"].endswith("+00:00")


# -- Statistik: Tage ohne Bewegung ------------------------------------------------

def test_tage_ohne_bewegung_mit_gemischtem_verlauf(db):
    from bewerbungs_assistent.services import statistik_erweitert as se
    a1 = db.add_application({"title": "A", "company": "Beispiel AG", "status": "beworben"})
    a2 = db.add_application({"title": "B", "company": "Beispiel GmbH", "status": "beworben"})
    conn = db.connect()
    for aid, wann in ((a1, _utc(days=-5)), (a2, _lokal(days=-5))):
        conn.execute("DELETE FROM application_events WHERE application_id=?", (aid,))
        conn.execute("INSERT INTO application_events (application_id, status, event_date, notes) "
                     "VALUES (?,?,?,?)", (aid, "beworben", wann, ""))
    conn.commit()
    laufend = {x["titel"]: x["tage_ohne_bewegung"] for x in se.zeitliche_kennzahlen(db)["laengste_laufende_prozesse"]}
    assert laufend == {"A": 5, "B": 5}


# -- Schreiber: Lernlauf, Elwosa-Dialog, Einspielen ---------------------------------

def test_schreiber_tragen_eine_zone(db, tmp_path):
    from bewerbungs_assistent.services import elwosa_dialog, lernprotokoll, sicherung
    assert lernprotokoll._jetzt().endswith("+00:00")
    elwosa_dialog._log_dialog(db, "Wie steht es?", "Ruhig.")
    zeiten = [r[0] for r in db.connect().execute(
        "SELECT created_at FROM elwosa_messages WHERE cluster='dialog'")]
    assert zeiten and all(z.endswith("+00:00") for z in zeiten)
    erg = sicherung._einspielen_melden(tmp_path, "ganz", "probe.zip", True, "")
    assert erg["zeit"].endswith("+00:00")


def test_elwosa_ruhe_trigger_liest_utc(db, monkeypatch):
    """Vorher scheiterte `datetime.now() - <Wert mit Zone>` still: der Ruhe-Trigger kam nie."""
    import inspect
    import bewerbungs_assistent.dashboard as dash
    quelle = inspect.getsource(dash._run_elwosa_speak)
    assert "_uhr.alter(last_at)" in quelle
    from bewerbungs_assistent.services import uhr
    assert uhr.alter(_utc(hours=-5)) > timedelta(hours=4)


# -- Aufraeum-Runde: Ablauf speichert UTC, zaehlt den Tag in Ortszeit --------------------

def test_auto_ablauf_speichert_utc(db, monkeypatch):
    import bewerbungs_assistent.dashboard as dash
    monkeypatch.setattr(dash, "_db", db)
    alt = (datetime.now() - timedelta(days=90)).date().isoformat()
    aid = db.add_application({"title": "Alt", "company": "Beispiel AG", "status": "beworben", "applied_at": alt})
    db.connect().execute("UPDATE application_events SET event_date=? WHERE application_id=?", (alt, aid))
    db.connect().commit()
    from bewerbungs_assistent.services import uhr
    jetzt = uhr.jetzt()
    erg = dash._run_auto_expire(jetzt)
    assert [e["id"] for e in erg["expired"]] == [aid]
    ev = [e for e in db.get_application(aid)["events"] if e["status"] == "abgelaufen"]
    assert ev and ev[0]["event_date"] == jetzt
