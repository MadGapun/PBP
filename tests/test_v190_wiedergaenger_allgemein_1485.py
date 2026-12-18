"""#1485 - ein allgemeines Wort allein traegt keinen Wiedergaenger "nach Fachgebiet".

Im Aussortier-Protokoll vom 15.12.2026 sortierte Stufe 1b
(`find_titel_muster`) Stellen aus, deren einziges gemeinsames Wort mit
frueheren Aussortierungen "gn", "data", "development", "teamlead" oder
"application" war. Zwei Teile:

1. Liste: Geschlechtskuerzel ("gn") und Gegenstuecke vorhandener
   Rollenwoerter ("development", "teamlead") sind Fuellwoerter.
2. Regel `gemeinsam_traegt`: besteht die gemeinsame Menge nur aus breiten
   Fachwoertern ("data", "it", "application", ...) oder nur aus einem Wort
   unter drei Zeichen, ist das kein gemeinsames Fachgebiet.

Beide Richtungen: ein echter Wiedergaenger mit zwei gemeinsamen Fachwoertern
("Lagerlogistik Disposition") und ein breites Wort NEBEN einem echten
("Data Governance") werden weiter erkannt. Testdaten fiktiv, jede Datenbank
isoliert (BA_DATA_DIR).
"""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bewerbungs_assistent.services import stellen_automatik as sa  # noqa: E402
from bewerbungs_assistent.services import wiedergaenger as wg  # noqa: E402

TEXT = ("Ihre Aufgaben: Bearbeitung der Vorgaenge, Abstimmung mit den "
        "Fachbereichen, Pflege der Unterlagen. Ihr Profil: abgeschlossene "
        "Ausbildung, sicherer Umgang mit den gaengigen Programmen. ") * 2


@pytest.fixture
def db(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent import database

    importlib.reload(database)
    datenbank = database.Database()
    datenbank.initialize()
    assert str(tmp_path) in str(datenbank.db_path), (
        f"DB nicht isoliert: {datenbank.db_path}")
    datenbank.save_profile({"name": "Test 1485"})
    try:
        yield datenbank
    finally:
        datenbank.close()
        os.environ.pop("BA_DATA_DIR", None)


def _belege(db, titel, grund="falsches_fachgebiet", n=3, praefix="b"):
    """Drei Aussortierungen durch den Menschen, jede bei einer anderen Firma."""
    for i in range(n):
        kennung = f"{praefix}{i}"
        db.save_jobs([{
            "hash": kennung, "title": titel,
            "company": f"Musterfirma {praefix}{i} GmbH",
            "location": "Musterstadt",
            "url": f"https://example.com/1485/{kennung}",
            "source": "manuell", "_manual_entry": True,
            "description": TEXT, "score": 5,
        }])
        assert db.dismiss_job(db.resolve_job_hash(kennung), grund)


def _neu(titel):
    return {"hash": "neu1485", "title": titel, "company": "Neufirma GmbH",
            "location": "Musterstadt", "description": TEXT}


# Die fuenf Faelle aus dem Issue, fiktiv nachgebaut: (fruehere Titel, Grund,
# neuer Titel). Gemeinsam ist jeweils nur das Wort aus dem Protokoll.
FAELLE_ISSUE = {
    "gn": ("Pflegefachkraft Intensivstation (gn)", "falsche_branche",
           "Interim P2P Manager (gn)"),
    "data": ("Data Engineer Cloud Plattform", "falsches_fachgebiet",
             "Data Product & Data Strategy Consultant"),
    "development": ("Software Development Manager Banking", "falsches_fachgebiet",
                    "Hardware Development Lead"),
    "teamlead": ("Teamlead Kreditorenbuchhaltung", "falsches_fachgebiet",
                 "Interim Teamlead Linux"),
    "application": ("Application Manager Lohnabrechnung", "falsches_fachgebiet",
                    "Application Monitoring Spezialist"),
}


# ───────────────────────────── 1. die fuenf Faelle aus dem Issue ──


@pytest.mark.parametrize("wort", sorted(FAELLE_ISSUE))
def test_1485_allgemeines_wort_allein_ist_kein_wiedergaenger(db, wort):
    alt, grund, neu = FAELLE_ISSUE[wort]
    _belege(db, alt, grund)
    assert sa.find_titel_muster(db, neu, ort="Musterstadt") is None, (
        f"'{wort}' allein darf kein Fachgebiet tragen")
    e = sa.entscheide(db, _neu(neu))
    assert e["aktion"] == "anlegen", e


@pytest.mark.parametrize("titel", [
    "IT Spezialist Netzwerk",            # "it"
    "Digital Manager Marketing",         # "digital"
    "System Engineer Gebaeudetechnik",   # "system"
    "Software Engineer Embedded",        # "software"
])
def test_1485_weitere_breite_woerter_tragen_allein_nicht(db, titel):
    _belege(db, "IT Digital System Software Sachbearbeiter Einkauf")
    assert sa.find_titel_muster(db, titel, ort="Musterstadt") is None
    assert sa.entscheide(db, _neu(titel))["aktion"] == "anlegen"


def test_1485_name_eines_breiten_anbieters_traegt_auch_hier_nicht(db):
    """#1004 galt nur fuer dieselbe Firma; firmenuebergreifend trug "sap"
    allein (auf der Bestandskopie 52 Faelle)."""
    _belege(db, "SAP Berater Personalwesen")
    assert sa.find_titel_muster(db, "SAP Spezialist Lagerverwaltung",
                                ort="Musterstadt") is None


# ───────────────────────────── 2. Gegenrichtung: echte Wiedergaenger ──


def test_1485_zwei_fachwoerter_tragen_weiter(db):
    _belege(db, "Disposition Lagerlogistik Nord")
    m = sa.find_titel_muster(db, "Fachkraft Lagerlogistik Disposition",
                             ort="Musterstadt")
    assert m and m["tokens"] == ["disposition", "lagerlogistik"], m
    e = sa.entscheide(db, _neu("Fachkraft Lagerlogistik Disposition"))
    assert e["aktion"] == "aussortieren", e
    assert e["grund"] == "falsches_fachgebiet"


def test_1485_breites_wort_neben_echtem_fachwort_traegt(db):
    """Die Liste verbietet "data" nicht - sie verbietet nur "data" allein."""
    _belege(db, "Data Governance Lead")
    m = sa.find_titel_muster(db, "Data Governance Analyst", ort="Musterstadt")
    assert m and set(m["tokens"]) == {"data", "governance"}, m


def test_1485_dreibuchstabige_abkuerzung_traegt_weiter(db):
    """Gruendungsfall #941: "crm" ist ein Fachgebiet, kein Kuerzel ohne Inhalt."""
    _belege(db, "CRM Berater Vertrieb")
    m = sa.find_titel_muster(db, "CRM Consultant Kundenservice",
                             ort="Musterstadt")
    assert m and m["tokens"] == ["crm"], m


def test_1485_schnittmenge_ueber_alle_belege_zaehlt(db):
    """Jeder Beleg teilt zwei Woerter, ueber alle drei bleibt nur "data"."""
    for i, zweites in enumerate(("Governance", "Migration", "Qualitaet")):
        _belege(db, f"Data {zweites} Berater", n=1, praefix=f"s{i}")
    assert sa.find_titel_muster(
        db, "Data Governance Migration Qualitaet", ort="Musterstadt") is None


# ───────────────────────────── 3. die Regel selbst, beide Schreibweisen ──


@pytest.mark.parametrize("menge", [
    {"data"}, {"daten"}, {"it"}, {"edv"}, {"application"}, {"applikation"},
    {"anwendungen"}, {"system"}, {"systeme"}, {"software"}, {"digital"},
    {"digitale"}, {"data", "it"}, {"sap"}, {"ai"}, {"fp"}, set(),
])
def test_1485_gemeinsam_traegt_nicht(menge):
    assert wg.gemeinsam_traegt(menge) is False


@pytest.mark.parametrize("menge", [
    {"lagerlogistik", "disposition"}, {"data", "governance"}, {"crm"},
    {"plm"}, {"lohnbuchhaltung"}, {"ai", "ethik"},
])
def test_1485_gemeinsam_traegt(menge):
    assert wg.gemeinsam_traegt(menge) is True


@pytest.mark.parametrize("titel, erwartet", [
    ("Interim P2P Manager (gn)", {"p2p"}),
    ("Controller (m/f/d)", {"controller"}),
    ("Controller (mfd)", {"controller"}),
    ("Hardware Development Lead", {"hardware"}),
    ("Leiter Entwicklung Hardware", {"hardware"}),
    ("Teamleiter Buchhaltung", {"buchhaltung"}),
    ("Teamleiterin Buchhaltung", {"buchhaltung"}),
    ("Teamleitung Buchhaltung", {"buchhaltung"}),
    ("Teamlead Buchhaltung", {"buchhaltung"}),
    ("Teamleader Buchhaltung", {"buchhaltung"}),
])
def test_1485_neue_fuellwoerter(titel, erwartet):
    assert wg._domain_tokens(titel) == erwartet


def test_1485_zusammensetzungen_bleiben_fachwoerter():
    """Wortgrenzen: nur das ganze Wort ist breit, die Zusammensetzung nicht."""
    assert wg._domain_tokens("Datenanalyst Vertrieb") == {"datenanalyst", "vertrieb"}
    assert wg.gemeinsam_traegt({"datenanalyst"}) is True
    assert wg.gemeinsam_traegt({"softwareentwicklung"}) is True
    assert wg.gemeinsam_traegt({"systemadministration"}) is True
