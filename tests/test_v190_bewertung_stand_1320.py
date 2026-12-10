"""#1320: Punkte nach einem Update einmal nachrechnen, wenn sich die Bewertung geaendert hat.

AK 1: nach einem Update mit geaendertem Stand stimmen die Punkte ohne Zutun.
AK 2: ohne Aenderung des Stands laeuft keine Neuberechnung.
AK 3: die Meldung nennt die Zahl der geaenderten Stellen.
AK 4: Waechter - aendert sich die Bewertungslogik, muss BEWERTUNG_STAND
      hochgezaehlt (oder der Fingerabdruck hier begruendet nachgetragen) werden.
AK 5: Gegenprobe - ohne Marke kein Nachrechnen.

Datenbank isoliert (BA_DATA_DIR); Hintergrund-Threads werden vor dem Schliessen
gejoint (db.close() nie bei laufenden Threads).
"""
from __future__ import annotations

import ast
import hashlib
import importlib
import os
import threading
from pathlib import Path

import pytest

from bewerbungs_assistent.services import bewertung_stand as bs

SRC = Path(__file__).resolve().parents[1] / "src" / "bewerbungs_assistent"

#: Die Funktionen, die ueber die gespeicherten Punkte entscheiden.
BEWERTUNG_FUNKTIONEN = (
    "_parse_weights", "_firmenabsatz_ende", "_word_boundary_match", "_strict_keyword_match",
    "_normalize_for_matching", "rahmen_deckel_faktor", "minus_deckel_faktor", "fach_maximum",
    "_muss_tor_match", "_fuzzy_keyword_match", "_strip_pbp_notes", "_keyword_gewichte",
    "_punkte_pro_treffer", "entfernungs_guete", "entfernungs_kompensationsgrad",
    "_teilscores_setzen", "_neigung_punkte", "harter_ausschluss", "calculate_score",
    # #1325: PLUS-Mehrwort zusammenhaengend, MINUS mit Beugung
    "_minus_keyword_match", "_mehrwort_teile", "_phrase_tolerant_match",
)
BEWERTUNG_MODULE = ("services/muss_tor.py",)

#: Stand -> Fingerabdruck der Bewertungslogik. Wer die Logik aendert:
#: BEWERTUNG_STAND in services/bewertung_stand.py hochzaehlen und hier den
#: neuen Stand eintragen. Aendert sich nichts an den Punkten (Umbenennung,
#: Logging), den Fingerabdruck des bestehenden Stands ersetzen und in einem
#: Kommentar begruenden, warum die Punkte gleich bleiben.
STAENDE = {
    1: "89efe75dc5305580",  # 1.9.0: erste Marke
    2: "929fcb42088dc415",  # 1.9.0-beta.3: #1325 PLUS-Mehrwort zusammenhaengend, MINUS gebeugt
}


def _ohne_docstrings(knoten):
    for k in ast.walk(knoten):
        if isinstance(k, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)):
            if (k.body and isinstance(k.body[0], ast.Expr)
                    and isinstance(getattr(k.body[0], "value", None), ast.Constant)
                    and isinstance(k.body[0].value.value, str)):
                k.body = k.body[1:] or [ast.Pass()]
    return knoten


def fingerabdruck() -> str:
    h = hashlib.sha256()
    baum = ast.parse((SRC / "job_scraper" / "__init__.py").read_text(encoding="utf-8"))
    funktionen = {k.name: k for k in baum.body if isinstance(k, ast.FunctionDef)}
    fehlend = [n for n in BEWERTUNG_FUNKTIONEN if n not in funktionen]
    assert not fehlend, f"Bewertungsfunktionen umbenannt? Liste anpassen: {fehlend}"
    for name in BEWERTUNG_FUNKTIONEN:
        h.update(ast.dump(_ohne_docstrings(funktionen[name]), include_attributes=False).encode())
    for modul in BEWERTUNG_MODULE:
        h.update(ast.dump(_ohne_docstrings(ast.parse((SRC / modul).read_text(encoding="utf-8"))),
                          include_attributes=False).encode())
    return h.hexdigest()[:16]


def test_waechter_bewertungslogik_zaehlt_den_stand():
    """AK 4."""
    jetzt = fingerabdruck()
    erwartet = STAENDE.get(bs.BEWERTUNG_STAND)
    assert erwartet == jetzt, (
        f"Die Bewertungslogik hat sich geaendert (Fingerabdruck {jetzt}), "
        f"BEWERTUNG_STAND steht auf {bs.BEWERTUNG_STAND} mit {erwartet!r}. "
        "Aendern sich gespeicherte Punkte: BEWERTUNG_STAND hochzaehlen und hier "
        "eintragen (#1320). Sonst den Fingerabdruck ersetzen und begruenden.")


@pytest.fixture
def db(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent import database

    importlib.reload(database)
    d = database.Database()
    d.initialize()
    assert str(tmp_path) in str(d.db_path), f"DB nicht isoliert: {d.db_path}"
    d.save_profile({"name": "Test 1320"})
    bs._vergessen()
    try:
        yield d
    finally:
        for t in threading.enumerate():
            if t.name == bs.THREAD_NAME:
                t.join(timeout=30)
        d.close()
        os.environ.pop("BA_DATA_DIR", None)
        bs._vergessen()


TEXT = "Wir suchen Unterstützung in der Lohnbuchhaltung und im Einkauf. " * 4


def _bestand(db):
    db.set_search_criteria("keywords_muss", ["Lohnbuchhaltung"])
    db.save_jobs([
        {"hash": f"p{i}", "title": f"Sachbearbeiter Lohnbuchhaltung {i}", "company": "Musterfirma GmbH",
         "location": "Musterstadt", "url": f"https://example.com/1320/{i}", "source": "manuell",
         "_manual_entry": True, "description": TEXT, "score": 999}
        for i in range(3)])
    # alte Punkte, wie sie eine fruehere Fassung gespeichert haette
    db.connect().execute("UPDATE jobs SET score=999")
    db.connect().commit()


def test_nach_update_stimmen_die_punkte(db):
    """AK 1 + 3."""
    from bewerbungs_assistent.job_scraper import calculate_score
    from bewerbungs_assistent.services import scoring_kriterien
    _bestand(db)
    assert bs.faellig(db)
    erg = bs.tick(db, im_hintergrund=False)
    assert erg["status"] == "fertig" and erg["geaendert"] == 3, erg
    kriterien = scoring_kriterien.fuer_scoring(db)
    for j in db.get_active_jobs():
        assert round(float(j["score"]), 1) == round(float(calculate_score(dict(j), kriterien)), 1)
    assert bs.gespeicherter_stand(db) == bs.BEWERTUNG_STAND
    lauf = db.get_last_finished_background_job(bs.JOB_TYP)
    assert lauf and "3 Stellen" in (lauf.get("message") or ""), lauf


def test_ohne_aenderung_des_stands_keine_neuberechnung(db):
    """AK 2."""
    _bestand(db)
    db.set_profile_setting(bs.SETTING, str(bs.BEWERTUNG_STAND))
    assert bs.tick(db, im_hintergrund=False) == {"status": "nicht_faellig"}
    assert {j["score"] for j in db.get_active_jobs()} == {999}


def test_gegenprobe_marke_ist_der_ausloeser(db, monkeypatch):
    """AK 5: dieselbe Datenbank, nur die Marke im Code steht wie gespeichert -> nichts passiert."""
    _bestand(db)
    db.set_profile_setting(bs.SETTING, "0")
    monkeypatch.setattr(bs, "BEWERTUNG_STAND", 0)
    assert bs.tick(db, im_hintergrund=False)["status"] == "nicht_faellig"
    monkeypatch.setattr(bs, "BEWERTUNG_STAND", 1)
    assert bs.tick(db, im_hintergrund=False)["status"] == "fertig"


def test_nicht_neben_anderer_hintergrundarbeit(db, monkeypatch):
    from bewerbungs_assistent.services import datenordner
    _bestand(db)
    monkeypatch.setattr(datenordner, "laufende_arbeit", lambda: ["pbp-jobsuche-1"])
    assert bs.tick(db, im_hintergrund=False)["status"] == "beschaeftigt"
    assert bs.faellig(db)  # naechster Takt versucht es wieder


def test_abbruch_laesst_den_alten_stand_stehen(db, monkeypatch):
    from bewerbungs_assistent.services import neu_bewerten as nb
    _bestand(db)

    def kaputt(*_a, **_k):
        raise RuntimeError("Probe")
    monkeypatch.setattr(nb, "neu_bewerten", kaputt)
    assert bs.tick(db, im_hintergrund=False)["status"] == "fehler"
    assert bs.gespeicherter_stand(db) is None
    # ein Versuch je Programmstart: der naechste Takt rechnet nicht im Kreis
    assert bs.tick(db, im_hintergrund=False)["status"] == "schon_versucht"


def test_im_hintergrund_und_vom_planer_gerufen(db, monkeypatch):
    from bewerbungs_assistent.services import automatik_scheduler, ki_nachlernen, sicherung
    _bestand(db)
    # nur der eigene Schritt des Takts: keine Sicherung, kein Lernlauf, keine Suche
    monkeypatch.setattr(sicherung, "taeglich", lambda *_a, **_k: None)
    monkeypatch.setattr(ki_nachlernen, "tick", lambda *_a, **_k: {"status": "ki_aus"})
    monkeypatch.setattr(automatik_scheduler, "_is_due", lambda *_a, **_k: False)
    automatik_scheduler._tick(db)
    for t in threading.enumerate():
        if t.name == bs.THREAD_NAME:
            t.join(timeout=30)
    assert bs.gespeicherter_stand(db) == bs.BEWERTUNG_STAND
    assert {j["score"] for j in db.get_active_jobs()} != {999}


def test_elwosa_meldung_besteht_den_tonfall():
    from bewerbungs_assistent.services.elwosa import validate_tonfall
    for n in (0, 1, 7):
        validate_tonfall(bs.meldung(n, 12))


def test_neues_profil_ohne_stellen_setzt_den_stand_still(db):
    """Ersteinrichtung ist kein Update: keine Meldung, kein Hintergrund-Eintrag."""
    assert bs.tick(db, im_hintergrund=False) == {"status": "leer"}
    assert bs.gespeicherter_stand(db) == bs.BEWERTUNG_STAND
    assert db.get_last_finished_background_job(bs.JOB_TYP) is None
    assert db.get_running_background_job(bs.JOB_TYP) is None
