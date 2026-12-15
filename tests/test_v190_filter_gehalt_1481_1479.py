"""#1481 (Melder-Bericht 15.12.2026) und #1479.

#1481: Trotz MUSS-Tor "hart" landeten Stellen ohne Pflichtbegriff im Bestand. Zwei Wege:
  * die Schwelle 0 liess eine 0 durch (`score >= 0`) - das Tor hing allein an der Schwelle;
  * beim Suchlauf fehlte der Anzeigentext, der Titel liess einen Pflichtbegriff anklingen, die Stelle blieb mit
    Mindestwert stehen; nach dem Nachladen prueft niemand das Tor erneut.

#1479: Portal-Schaetzungen ("geschätzt für Vollzeit", "von XING geschätzt") galten als belegtes Gehalt, und die
Untergrenze einer Spanne loeste den Ausschluss aus, obwohl das Minimum innerhalb der Spanne lag.
"""
from __future__ import annotations

import inspect
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bewerbungs_assistent import job_scraper  # noqa: E402
from bewerbungs_assistent.job_scraper import calculate_score  # noqa: E402
from bewerbungs_assistent.services import gehalt_extraktion as gx  # noqa: E402
from bewerbungs_assistent.services import nachladen, rahmen  # noqa: E402

HART = {"keywords_muss": ["Product Lifecycle Management"], "keywords_plus": [], "keywords_minus": [],
        "keywords_ausschluss": [], "gewichtung": {"muss": 7, "plus": 3, "minus": 6}, "min_score_schwelle": 0}


# ── #1481 Teil 1: das Tor haengt nicht mehr an der Schwelle ─────────

def test_1481_ohne_pflichttreffer_ist_die_stelle_auch_bei_schwelle_null_weg():
    ohne = {"title": "Lagerist", "description": "Wir suchen Unterstützung im Lager. " * 20}
    mit = {"title": "PLM Berater", "description": "Product Lifecycle Management im Mittelstand. " * 20}
    for j in (ohne, mit):
        j["score"] = calculate_score(j, dict(HART))
    assert ohne.get("_ko_kein_muss") and not mit.get("_ko_kein_muss")
    behalten, am_tor = job_scraper._hartes_tor([ohne, mit])
    assert behalten == [mit] and am_tor == 1
    # Die Schwelle 0 allein haette beide behalten - das war der Fehler.
    assert len(job_scraper._filter_nach_schwelle([ohne, mit], 0)[0]) == 2


def test_1481_der_suchlauf_ruft_das_tor_vor_der_schwelle():
    quelle = inspect.getsource(job_scraper.run_search)
    assert quelle.index("_hartes_tor(unique)") < quelle.index(
        "_filter_nach_schwelle(\n                unique, min_score_threshold)\n            verworfen_schwelle += _am_tor")


# ── #1481 Teil 2: nach dem Nachladen das Tor noch einmal ─────────────

@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("BA_DATA_DIR", str(tmp_path))
    from bewerbungs_assistent.database import Database
    d = Database(db_path=tmp_path / "pbp.db")
    d.initialize()
    assert str(tmp_path) in str(d.db_path), f"DB nicht isoliert: {d.db_path}"
    d.save_profile({"name": "Beispiel Person"})
    d.set_search_criteria("keywords_muss", ["Product Lifecycle Management"])
    from bewerbungs_assistent.services import muss_tor
    muss_tor.modus_setzen(d, muss_tor.HART)
    yield d
    d.close()


def _stelle(db, h, titel="Lifecycle Analyst (m/w/d)", quelle="bundesagentur", beschreibung=""):
    db.save_jobs([{"hash": h, "title": titel, "company": f"Beispiel Umwelt {h} GmbH",
                   "url": f"https://example.com/{h}", "source": quelle, "description": beschreibung,
                   "location": "Hamburg"}])
    return h


FREMD = ("Wir suchen einen Analysten für Ökobilanzen. Sie erstellen Studien zu Umweltwirkungen von Verpackungen, "
         "werten Daten aus und beraten Kunden aus dem Handel. ") * 6


def test_1481_nachgeladener_text_ohne_pflichtbegriff_sortiert_aus(db):
    h = _stelle(db, "h1481a")
    erg = nachladen.text_uebernehmen(db, h, FREMD)
    assert erg.get("muss_tor", {}).get("aussortiert") is True, erg
    job = db.get_job(h)
    assert not job["is_active"]
    assert job["dismiss_reason"] == "kein_pflichtbegriff" and job["dismissed_by"] == "automatik"


def test_1481_treffer_im_text_bleibt(db):
    h = _stelle(db, "h1481b")
    nachladen.text_uebernehmen(db, h, FREMD + " Erfahrung mit Product Lifecycle Management ist ein Plus.")
    assert db.get_job(h)["is_active"]


def test_1481_von_hand_angelegte_und_bewertete_stellen_bleiben(db):
    h1 = _stelle(db, "h1481c", quelle="manuell")
    erg = nachladen.text_uebernehmen(db, h1, FREMD)
    assert db.get_job(h1)["is_active"] and erg["muss_tor"]["aussortiert"] is False
    h2 = _stelle(db, "h1481d", titel="Lifecycle Spezialist (m/w/d)")
    db.set_job_analysis(h2, "BEDINGT", "gelesen", "detailanalyse")
    erg2 = nachladen.text_uebernehmen(db, h2, FREMD)
    job2 = db.get_job(h2)
    assert job2["is_active"], (job2.get("dismiss_reason"), erg2)


def test_1481_gewichtet_sortiert_nie_aus(db):
    from bewerbungs_assistent.services import muss_tor
    muss_tor.modus_setzen(db, muss_tor.GEWICHTET)
    h = _stelle(db, "h1481e")
    erg = nachladen.text_uebernehmen(db, h, FREMD)
    assert "muss_tor" not in erg and db.get_job(h)["is_active"]


def test_1481_kein_pflichtbegriff_ist_ein_systemgrund():
    from bewerbungs_assistent.services import ablehnungsgruende as ag
    assert "kein_pflichtbegriff" in ag.SYSTEM_GRUENDE
    assert "kein_pflichtbegriff" not in ag.STANDARD_GRUENDE


# ── #1479 Ursache 1: Schaetzvermerk im Umfeld ────────────────────────

@pytest.mark.parametrize("text", [
    "Gehalt: 54.000€ - 74.000€/Jahr (geschätzt für Vollzeit)",
    "81.500 € – 107.000 € (von XING geschätzt)",
    "StepStone-Schätzung 50.000 bis 79.000 EUR",
    "Google zeigt 60.750 bis 74.250 EUR (Schätzung eines Portals)",
])
def test_1479_portal_schaetzung_ist_geschaetzt(text):
    erg = gx.extrahieren(text)
    assert erg["art"] == "jaehrlich" and erg["geschaetzt"] is True, erg


@pytest.mark.parametrize("text", [
    "52.000 € – 65.000 € (Unternehmensangabe)",
    "Wir bieten 70.000 bis 85.000 EUR im Jahr. " + "Ihre Aufgaben sind vielfältig und spannend. " * 6
    + "Die geschätzte Reisezeit liegt bei 20 Prozent.",
])
def test_1479_echte_angabe_bleibt_belegt(text):
    erg = gx.extrahieren(text)
    assert erg["art"] == "jaehrlich" and erg["geschaetzt"] is False, erg


def test_1479_nachladen_speichert_schaetzung_als_geschaetzt(db):
    h = _stelle(db, "h1479a", titel="PLM Berater", beschreibung="kurz")
    nachladen.text_uebernehmen(db, h, "Product Lifecycle Management. " * 5
                               + "Gehalt: 54.000€ - 74.000€/Jahr (geschätzt für Vollzeit). " + FREMD)
    job = db.get_job(h)
    assert job["salary_min"] == 54000 and job["salary_estimated"]
    assert not rahmen.gehalt_belegt(job)


# ── #1479 Ursache 2: Spanne gegen Minimum ────────────────────────────

KRIT = {"min_gehalt": 75000, "wunsch_gehalt": 90000}


def test_1479_spanne_die_das_minimum_erreicht_ist_kein_ausschluss():
    befund = rahmen._gehalts_befund({"salary_min": 68000, "salary_max": 111000, "salary_type": "jaehrlich"}, KRIT)
    assert "ausschluss" not in befund and befund["stufe"] == rahmen.MITTEL


def test_1479_spanne_unter_dem_minimum_bleibt_ausschluss():
    befund = rahmen._gehalts_befund({"salary_min": 54000, "salary_max": 74000, "salary_type": "jaehrlich"}, KRIT)
    assert befund["ausschluss"] == "gehalt" and "Spanne" in befund["grund"]


def test_1479_einzelner_betrag_mit_gerechneter_obergrenze_bleibt_ausschluss():
    """Die Erkennung legt an einen Einzelbetrag +10 % an; das ist keine Spanne der Anzeige."""
    g = gx.extrahieren("Jahresgehalt 70.000 EUR")
    assert g["gerechnete_spanne"]
    befund = rahmen._gehalts_befund({"salary_min": g["min"], "salary_max": g["max"],
                                     "salary_type": "jaehrlich"}, KRIT)
    assert befund["ausschluss"] == "gehalt"


# ── #1479 Ursache 3: der Browserweg gibt die Guete mit ───────────────

def test_1479_gehalt_aus_treffer_ohne_angabe_gilt_geschaetzt(db):
    from bewerbungs_assistent.services import browser_uebernahme as bu
    h = _stelle(db, "h1479b", titel="PLM Architekt")
    erg = bu.gehalt_aus_treffer(db, h, {"gehalt_min": 54000, "gehalt_max": 74000})
    assert erg["gehalt"]["geschaetzt"] is True and "hinweis" in erg["gehalt"]
    job = db.get_job(h)
    assert job["salary_estimated"] and not rahmen.gehalt_belegt(job)
    # Geschaetzt ist keine harte Grenze - die Stelle bleibt.
    assert bu.harte_grenzen(job, {"min_gehalt": 75000}) == []


def test_1479_gehalt_aus_treffer_belegt_und_monatlich(db):
    from bewerbungs_assistent.services import browser_uebernahme as bu
    h = _stelle(db, "h1479c", titel="PLM Projektleiter")
    erg = bu.gehalt_aus_treffer(db, h, {"gehalt_min": 4500, "gehalt_max": 5000, "gehalt_art": "monatlich",
                                        "gehalt_geschaetzt": False})
    assert erg["gehalt"] == {"min": 54000, "max": 60000, "art": "jaehrlich", "geschaetzt": False}
    job = db.get_job(h)
    assert not job["salary_estimated"]
    assert [g["grund"] for g in bu.harte_grenzen(job, {"min_gehalt": 75000})] == ["gehalt_zu_niedrig"]


def test_1479_gehalt_aus_treffer_ohne_felder_tut_nichts_und_unsinn_wird_gemeldet(db):
    from bewerbungs_assistent.services import browser_uebernahme as bu
    h = _stelle(db, "h1479d", titel="PLM Trainer")
    assert bu.gehalt_aus_treffer(db, h, {"titel": "x"}) == {}
    assert "gehalt_hinweis" in bu.gehalt_aus_treffer(db, h, {"gehalt_min": "viel"})
    assert "gehalt_hinweis" in bu.gehalt_aus_treffer(db, h, {"gehalt_min": 1, "gehalt_art": "woechentlich"})


def test_1479_beide_uebernahmen_rufen_den_helfer_vor_den_grenzen():
    from bewerbungs_assistent.tools import jobs
    quelle = (ROOT / "src/bewerbungs_assistent/tools/jobs.py").read_text(encoding="utf-8")
    for aufruf, grenze in (("_bu_m.gehalt_aus_treffer(db, res[\"hash\"], e)", "_bu_m.einordnen_nach_anlage("),
                           ("_bu.gehalt_aus_treffer(db, res[\"hash\"], e)", "_bu.einordnen_nach_anlage(")):
        assert quelle.count(aufruf) == 1, aufruf
        assert quelle.index(aufruf) < quelle.index(grenze), aufruf
    assert jobs  # Modul ladbar


def test_1479_browser_anleitung_erklaert_die_felder():
    from bewerbungs_assistent.services import browser_handoff as bh
    assert bh.GEHALT_FELDER in bh.REGEL_IM_ZWEIFEL
    for feld in ("gehalt_min", "gehalt_max", "gehalt_art", "gehalt_geschaetzt"):
        assert feld in bh.GEHALT_FELDER


# ── #1481 Teil 3: "ignorieren" an der Entfernungsstufe greift auch bei remote='unbekannt' (seit 1.9.0, #1421) ──

def test_1481_entfernung_ignorieren_gilt_auch_fuer_unbekanntes_arbeitsmodell(db):
    from bewerbungs_assistent.services.scoring_service import apply_scoring_adjustments
    for stufe, wert in (("50", -2), ("80", -5), ("999", -8)):
        db.set_scoring_config("entfernung_fest", stufe, wert, ignore_flag=True)
    unbekannt = apply_scoring_adjustments(
        {"hash": "junb", "title": "Projektleitung", "company": "Musterwerk GmbH", "employment_type": "festanstellung",
         "remote_level": "unbekannt", "distance_km": 66}, 10, db)
    assert unbekannt["ignored"] is True, unbekannt
