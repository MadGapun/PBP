"""#1325 (Variante c2): PLUS-Mehrwortbegriffe zaehlen nur zusammenhaengend, MINUS trifft auch gebeugt.

Vorher (bis 1.9.0-beta.2):
* PLUS "Stakeholder Management" zaehlte, sobald "Stakeholder" und "Management"
  irgendwo im Text standen (Mehrwort-Split) - dieselbe Regel, die bei MUSS (#1287)
  und MINUS (#755) schon gefallen war.
* MINUS "Schichtdienst" traf "Schichtdiensten" nicht.

Gemessen auf einer Kopie (5.173 Stellen): ca. 909-955 Stellen aendern sich, alle nach
unten, Median -2, Spearman 0,95 (`scripts/messung_1325.py`, historisch).

Beide Richtungen (Lehre 3): Treffer, die bleiben muessen (zusammengeschrieben, gebeugt,
Bindestrich), und Treffer, die wegfallen muessen (verstreute Woerter, Wortgrenzen wie
"ki" in "Kita"). Eine Frage, eine Funktion (Lehre 1): Score, Fit-Analyse,
IDF-Zaehlung und Suchbegriff-Abgleich fragen dieselben Funktionen.

Testdaten fiktiv; die Datenbank laeuft isoliert (BA_DATA_DIR).
"""
from __future__ import annotations

import inspect
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bewerbungs_assistent import job_scraper as js  # noqa: E402


@pytest.fixture(autouse=True)
def _isoliert(tmp_path):
    alt = os.environ.get("BA_DATA_DIR")
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent.database import Database
    db = Database()
    db.initialize()
    assert str(tmp_path) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    yield db
    db.close()
    if alt is None:
        os.environ.pop("BA_DATA_DIR", None)
    else:
        os.environ["BA_DATA_DIR"] = alt


FUELL = " Wir bieten ein gutes Team, flexible Arbeitszeiten und eine moderne Ausstattung."


# --- PLUS: Treffer, die bleiben muessen -------------------------------------
@pytest.mark.parametrize("begriff, text", [
    ("Stakeholder Management", "Aufgaben: Stakeholder Management im Projekt."),
    ("Stakeholder Management", "Aufgaben: Stakeholdermanagement im Projekt."),      # zusammengeschrieben
    ("Stakeholder Management", "Aufgaben: Stakeholder-Management im Projekt."),     # Bindestrich
    ("Change-Management", "Erfahrung im Change Management."),                       # Bindestrich im Begriff
    ("Program Management", "Erfahrung im Programme Management."),                  # Endung am ersten Wort
    ("Technische Dokumentation", "Erstellung der technischen Dokumentation."),     # gebeugt
    ("Technische Dokumentation", "Erstellung technischer Dokumentationen."),        # an beiden Woertern
    ("Projektleiter Konstruktion", "Wir suchen eine Projektleiterin Konstruktion."),
    ("Qualitaetsmanagement System", "Pflege des Qualitätsmanagement-Systems."),    # Umschrift
])
def test_plus_mehrwort_treffer_bleibt(begriff, text):
    assert js._fuzzy_keyword_match(begriff, text + FUELL)


# --- PLUS: Treffer, die wegfallen muessen -----------------------------------
@pytest.mark.parametrize("begriff, text", [
    # verstreute Woerter eines Mehrwortbegriffs
    ("Stakeholder Management",
     "Sie berichten an das Management. Abstimmung mit internen Stakeholdern ist Alltag."),
    ("Data Office", "All the data that powers it. Not your typical office job."),
    ("PLM Projektleiter", "Projektleiter (m/w/d) im Bereich Vertrieb, Kenntnisse in PLM von Vorteil."),
    # andere Woerter in der Mitte
    ("Technische Dokumentation", "Technische Leitung und Dokumentation der Ablaeufe."),
    # Wortgrenzen
    ("KI Strategie", "Leitung einer Kita, Strategie fuer die Elternarbeit."),
    ("Data Office", "Pflege der Database Office-Anbindung."),
])
def test_plus_mehrwort_verstreut_trifft_nicht(begriff, text):
    assert not js._fuzzy_keyword_match(begriff, text + FUELL)


def test_plus_einwort_bleibt_wie_bisher():
    """Ein-Wort-Begriffe sind nicht Teil von #1325: Teilwort und Synonyme bleiben."""
    assert js._fuzzy_keyword_match("Konstruktion", "Leitung Konstruktionsabteilung" + FUELL)
    assert js._fuzzy_keyword_match("Projektmanager", "Projektleiter (m/w/d)" + FUELL)
    # Wortgrenze bei Kurzbegriffen (#546)
    assert not js._fuzzy_keyword_match("KI", "Leitung einer Kita" + FUELL)
    assert js._fuzzy_keyword_match("KI", "Einsatz von KI im Alltag" + FUELL)


# --- MINUS: gebeugt treffen, ganze Woerter bleiben Pflicht -------------------
@pytest.mark.parametrize("begriff, text", [
    ("Schichtdienst", "Arbeit im Schichtdienst."),
    ("Schichtdienst", "Bereitschaft zu Schichtdiensten."),
    ("Callcenter", "Mitarbeit eines Callcenters."),
    ("Zeitarbeit", "Einsatz in der Zeitarbeit."),
    ("Technischer Vertrieb", "Leitung des Technischer Vertriebs."),
    ("Technischer Vertrieb", "Leitung Technischer-Vertrieb."),
])
def test_minus_gebeugt_trifft(begriff, text):
    assert js._minus_keyword_match(begriff, text + FUELL)


@pytest.mark.parametrize("begriff, text", [
    ("Zeitarbeit", "Keine Zeitarbeitsfirma, sondern direkte Anstellung."),   # Kompositum
    ("Technischer Vertrieb", "Technischer Support und Vertrieb von Ersatzteilen."),  # verstreut
    ("KI", "Leitung einer Kita."),                                            # Wortgrenze
    ("Sales", "Leitung des Salesteams."),                                      # Kompositum
])
def test_minus_trifft_nicht(begriff, text):
    assert not js._minus_keyword_match(begriff, text + FUELL)


def test_tor_beugung_unveraendert():
    """#1287: das Pflicht-Tor behaelt seine Endungen; kein -s ("product lifecycles", #940)."""
    assert js._muss_tor_match("Projektleiter", "Projektleiterin gesucht" + FUELL)
    assert not js._strict_keyword_match("Product Lifecycle", "manage product lifecycles", beugung=True)
    assert not js._strict_keyword_match("Schichtdienst", "Schichtdiensten")


# --- Score und Fit-Analyse --------------------------------------------------
def _krit(plus=None, minus=None):
    return {"keywords_muss": [], "keywords_plus": list(plus or []),
            "keywords_minus": list(minus or []), "keywords_ausschluss": []}


VERSTREUT = {
    "hash": "t1325a", "title": "Sachbearbeiter (m/w/d)",
    "description": ("Sie berichten an das Management und unterstuetzen die Teamleitung. "
                    "Abstimmung mit internen Stakeholdern gehoert dazu." + FUELL * 2),
}
ZUSAMMEN = {
    "hash": "t1325b", "title": "Referent (m/w/d)",
    "description": ("Ihre Aufgaben: Stakeholdermanagement und Berichtswesen. "
                    "Arbeit in Schichtdiensten." + FUELL * 2),
}


def test_score_und_fit_zaehlen_verstreut_nicht():
    krit = _krit(plus=["Stakeholder Management"])
    assert js.calculate_score(dict(VERSTREUT), krit) == js.calculate_score(
        dict(VERSTREUT), _krit(plus=["Gibtesnicht Begriff"]))
    assert js.fit_analyse(dict(VERSTREUT), krit)["plus_hits"] == []


def test_score_und_fit_zaehlen_zusammengeschrieben_und_minus_gebeugt():
    krit = _krit(plus=["Stakeholder Management"], minus=["Schichtdienst"])
    fit = js.fit_analyse(dict(ZUSAMMEN), krit)
    assert fit["plus_hits"] == ["Stakeholder Management"]
    assert fit["minus_hits"] == ["Schichtdienst"]
    ohne_minus = js.calculate_score(dict(ZUSAMMEN), _krit(plus=["Stakeholder Management"]))
    mit_minus = js.calculate_score(dict(ZUSAMMEN), krit)
    assert mit_minus < ohne_minus


# --- Eine Frage, eine Funktion ----------------------------------------------
def test_alle_minus_wege_fragen_dieselbe_funktion():
    from bewerbungs_assistent.services import kalibrierung, suchbegriff_abgleich
    assert "(kw, _minus_keyword_match)" in inspect.getsource(kalibrierung.berechne_idf_faktoren)
    assert "_minus_keyword_match" in inspect.getsource(suchbegriff_abgleich._im_text)
    quelle = inspect.getsource(js.calculate_score) + inspect.getsource(js.fit_analyse)
    assert "_minus_keyword_match(kw, text)" in quelle
    assert "for kw in minus if _strict_keyword_match" not in quelle
    # der Abgleich bestraft wie der Score: gebeugt ist ein Treffer
    assert suchbegriff_abgleich._im_text("Schichtdienst", "Arbeit in Schichtdiensten")


def test_messskript_ist_historisch_markiert():
    """Lehre 1: keine zweite, gepflegte Kopie der Regel im Messskript."""
    text = (Path(__file__).resolve().parents[1] / "scripts" / "messung_1325.py").read_text(
        encoding="utf-8")
    assert "HISTORISCHE MESSUNG" in text
    assert 'hasattr(js, "_minus_keyword_match")' in text
