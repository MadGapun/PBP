"""1.9.0 — #1270: die Antwort von `stellen_anzeigen(pro_seite=50)` ist begrenzt.

Messung (isolierte DB, 300 Stellen mit Anzeigentext, Gehalt, Entfernung, jede
fuenfte mit Urteil; Skript im Bericht zu #1270):

    vorher  pro_seite=50: 103.166 Bytes   pro_seite=20: 41.175 Bytes
    nachher pro_seite=50:  38.900 Bytes   pro_seite=20: 15.752 Bytes
            mit_details=True (alle Felder wie vorher): 103.748 Bytes

Die Kurzform laesst die je Stelle gleichlautenden Erklaertexte weg (Gruende der
Daumen, Herkunft, Fahrstrecken-Hinweis, Link). Was eine Entscheidung traegt,
bleibt: Urteil, Empfehlung, Repost, Schwelle, Rahmen-Einwand.
Alle Firmen sind erfunden.
"""
import importlib
import json
import logging
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

GRENZE_50 = 52_000   # Bytes fuer 50 Stellen in der Kurzform (gemessen 49.811 bei 300 Stellen; vorher 103.166)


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
    jobs = []
    for i in range(60):
        jobs.append({
            "hash": f"gr{i:05d}", "title": f"Projektleitung Anlagenbau {i} (m/w/d)",
            "company": f"Musterwerk {i % 20} GmbH", "location": "Musterstadt",
            "score": (i % 17) - 3, "fachscore": (i % 17) - 3, "rahmenscore": 1,
            "url": f"https://jobs.example.org/stelle/{i}",
            "source": ["stepstone", "indeed", "manuell"][i % 3],
            "description": "Aufgaben: Projektleitung, Planung und Steuerung von Anlagen. " * 40,
            "employment_type": "festanstellung", "remote_level": ["remote", "hybrid", "vor_ort"][i % 3],
            "salary_min": 60000 if i % 2 else None, "salary_max": 75000 if i % 2 else None,
            "distance_km": 10 + i % 90, "veroeffentlicht_am": "2026-11-01",
        })
    datenbank.save_jobs(jobs)
    for i in range(0, 60, 5):
        datenbank.connect().execute(
            "UPDATE jobs SET analyse_urteil='BEDINGT', analyse_begruendung=?, "
            "analyse_grundlage='detailanalyse' WHERE hash=?",
            ("Methoden übertragbar, Fachbegriff fehlt. " * 4,
             datenbank.resolve_job_hash(f"gr{i:05d}")))
    datenbank.connect().commit()
    try:
        yield datenbank
    finally:
        if alt is None:
            os.environ.pop("BA_DATA_DIR", None)
        else:
            os.environ["BA_DATA_DIR"] = alt


def _liste(db, **args):
    from bewerbungs_assistent.tools import jobs as job_tools
    gesammelt = {}

    class _S:
        def tool(self, *a, **kw):
            def deko(fn):
                gesammelt[fn.__name__] = fn
                return fn
            return deko

    job_tools.register(_S(), db, logging.getLogger("test"))
    return gesammelt["stellen_anzeigen"](**args)


def _bytes(erg) -> int:
    return len(json.dumps(erg, ensure_ascii=False).encode("utf-8"))


def test_fuenfzig_stellen_bleiben_unter_dem_grenzwert(db):
    kurz = _liste(db, pro_seite=50)
    voll = _liste(db, pro_seite=50, mit_details=True)
    assert kurz["angezeigt"] == voll["angezeigt"] == 50
    assert _bytes(kurz) <= GRENZE_50, _bytes(kurz)
    # Gegenprobe: die volle Form ist deutlich groesser (sonst misst der Test nichts)
    assert _bytes(voll) > 2 * _bytes(kurz), (_bytes(voll), _bytes(kurz))
    assert "mit_details=True" in kurz["kurzform"]
    assert "kurzform" not in voll


def test_die_kurzform_behaelt_was_entscheidet(db):
    kurz = _liste(db, pro_seite=50)
    mit_urteil = [s for s in kurz["stellen"] if s.get("analyse")]
    assert mit_urteil and all(s["analyse"]["urteil"] == "BEDINGT" for s in mit_urteil)
    assert all(s["analyse"].get("begruendung") for s in mit_urteil)
    for s in kurz["stellen"]:
        for feld in ("hash", "titel", "firma", "punkte", "url", "quelle"):
            assert feld in s, (feld, s)
        # Link ins Dashboard (H31) und Herkunft der Werte (#954) bleiben; der
        # wiederholte Fahrstrecken-Hinweis faellt weg.
        assert "dashboard_link" in s and "herkunft" in s
        assert "fahrstrecke_hinweis" not in s
        assert set(s["fach_daumen"]) <= {"richtung", "farbe"}
    voll = _liste(db, pro_seite=50, mit_details=True)
    assert any("fahrstrecke_hinweis" in s for s in voll["stellen"])
