"""#1335: keine Quelle setzt die Anstellungsform ohne Beleg aus der Anzeige.

1. Waechter: in den Quellen steht kein fester Wert "festanstellung" mehr,
   weder als Feld noch als Rueckfall im letzten `else`.
2. `stellenart.erkenne` liefert "nicht angegeben" ("") statt einer Vermutung
   und liest die Form auch aus dem Anzeigentext (schwach: markiert, schliesst
   nie aus).
3. Probe: "befristet auf 12 Monate" wird nicht als Festanstellung gefuehrt.

Testdaten fiktiv, Datenbank isoliert (BA_DATA_DIR).
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from bewerbungs_assistent.services import stellenart as sa

QUELLEN = Path(__file__).resolve().parents[1] / "src" / "bewerbungs_assistent" / "job_scraper"


def _quelltexte():
    for p in sorted(list(QUELLEN.glob("*.py")) + list((QUELLEN / "adapters").glob("*.py"))):
        if p.name == "__init__.py" and p.parent == QUELLEN:
            continue  # Bewertung und Lauf, keine Quelle
        yield p, p.read_text(encoding="utf-8")


def test_keine_quelle_setzt_festanstellung_fest():
    """AK 1 (Waechter): kein fester Wert, kein Rueckfall ohne Bedingung."""
    verboten = (
        re.compile(r'["\']employment_type["\']\s*:\s*["\']festanstellung["\']'),
        re.compile(r'employment_type\s*:\s*str\s*=\s*["\']festanstellung["\']'),
        re.compile(r'else\s*:\s*\n\s+\w+\s*=\s*["\']festanstellung["\']'),
        re.compile(r'else\s+["\']festanstellung["\']'),
        # ein `return "festanstellung"`, vor dem keine Bedingung steht
        re.compile(r'^(?![^\n]*:\s*$)[^\n]*\n\s*return\s+["\']festanstellung["\']\s*$', re.M),
    )
    funde = [f"{p.name}: {m.group(0)!r}" for p, text in _quelltexte()
             for v in verboten for m in v.finditer(text)]
    assert not funde, "Feste Stellenart in einer Quelle (#1335):\n" + "\n".join(funde)


def test_ohne_angabe_nicht_angegeben():
    assert sa.erkenne({"title": "Sachbearbeiter Einkauf", "employment_type": ""})["art"] == ""
    assert sa.merkmale({"title": "Sachbearbeiter Einkauf"})["form"] == sa.NICHT_ANGEGEBEN


def test_befristet_ist_keine_festanstellung():
    """AK 2: die Probe aus dem Issue."""
    job = {"title": "Sachbearbeiter Einkauf",
           "description": "Die Stelle ist befristet auf 12 Monate. Wir freuen uns.",
           "employment_type": ""}
    m = sa.merkmale(job)
    assert m["form"] != sa.FESTANSTELLUNG and m["befristet"] is True, m
    # auch wenn eine Quelle es noch so meldet
    job["employment_type"] = "festanstellung"
    assert sa.merkmale(job)["form"] != sa.FESTANSTELLUNG


@pytest.mark.parametrize("text, form", [
    ("Einsatz im Rahmen der Arbeitnehmerüberlassung bei unserem Kunden.", sa.ZEITARBEIT),
    ("Für ein Projekt auf freiberuflicher Basis suchen wir Verstärkung.", sa.FREELANCE),
    ("Projektlaufzeit: 6 Monate, Auslastung 100 %.", sa.FREELANCE),
    ("Du unterstützt uns als Werkstudent im Einkauf.", sa.WERKSTUDENT),
    ("Wir bieten einen unbefristeten Arbeitsvertrag und 30 Tage Urlaub.", sa.FESTANSTELLUNG),
])
def test_form_aus_dem_anzeigentext(text, form):
    e = sa.erkenne({"title": "Sachbearbeiter Einkauf", "description": text})
    assert e["art"] == form and e["beleg"] == "beschreibung", e
    assert e["belegt"] is False  # der Text schliesst nie aus


@pytest.mark.parametrize("text", [
    "Direkteinstieg bei uns, keine Arbeitnehmerüberlassung.",
    "Kein Zeitarbeit-Einsatz, sondern Direktanstellung.",
    "Abgeschlossene Ausbildung oder ein Praktikum im Einkauf.",
    "Zunächst befristet, Ziel ist eine unbefristete Anstellung.",
])
def test_kein_falscher_beleg_aus_dem_text(text):
    e = sa.erkenne({"title": "Sachbearbeiter Einkauf", "description": text})
    assert e["art"] in ("", sa.FESTANSTELLUNG) and e["art"] != sa.ZEITARBEIT, e
    if "befristet" in text:
        assert e["art"] == ""


def test_text_schliesst_nichts_aus():
    """Nur ein Titelbeleg darf aussortieren (Stellentypen-Filter, #1015)."""
    job = {"title": "Sachbearbeiter Einkauf",
           "description": "Einsatz im Rahmen der Arbeitnehmerüberlassung."}
    assert sa.unerwuenscht(job, {"stellentypen": ["festanstellung"]}) is None


def test_quelle_mit_auskunft_bleibt():
    assert sa.erkenne({"title": "Projekt", "employment_type": "freelance",
                       "description": "Wir bieten einen unbefristeten Vertrag."})["art"] == sa.FREELANCE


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


def test_gespeichert_wird_nicht_angegeben(db):
    db.save_jobs([
        {"hash": "q1", "title": "Sachbearbeiter Einkauf", "company": "Musterfirma GmbH",
         "location": "Musterstadt", "url": "https://bundesagentur.example/1", "source": "bundesagentur",
         "employment_type": "", "description": "Die Stelle ist befristet auf 12 Monate. " * 6},
        {"hash": "q2", "title": "Sachbearbeiter Versand", "company": "Musterfirma GmbH",
         "location": "Musterstadt", "url": "https://bundesagentur.example/2", "source": "bundesagentur",
         "description": "Ein Anzeigentext ohne Angabe zur Vertragsform. " * 6},
    ])
    zeilen = {r["title"]: dict(r) for r in db.connect().execute(
        "SELECT title, employment_type, befristet FROM jobs")}
    assert zeilen["Sachbearbeiter Einkauf"]["employment_type"] == ""
    assert zeilen["Sachbearbeiter Einkauf"]["befristet"] == 1
    assert zeilen["Sachbearbeiter Versand"]["employment_type"] == ""
