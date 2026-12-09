"""#1336: PDF-Lebenslauf mit Umlauten, Anschreiben mit Gedankenstrich und Euro, kein „None“ im Briefkopf.

Vorher wurde die Unicode-Schrift nur unter /usr/share/fonts gesucht; unter Windows und macOS fiel jedes PDF auf Helvetica
zurück (Umschrift „Mueller“), und „–“, „„“, „€“, „’“ ließen das Anschreiben abbrechen. Jetzt laden alle PDF-Wege DejaVu
aus matplotlib über `services/pdf_schrift.py` — dieselbe Funktion wie der Bewerbungsbericht. Läuft auf jedem System,
auch in der Windows-Probe der CI. Erfundene Namen.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from bewerbungs_assistent.services import pdf_schrift  # noqa: E402

SONDER = "Gehalt 55.000 € – „gern“ verhandelbar, Kollege’s Tipp"


def _text(pfad) -> str:
    import pypdf
    return "\n".join(s.extract_text() or "" for s in pypdf.PdfReader(str(pfad)).pages)


def _profil(**mehr):
    p = {"name": "Jürgen Müller", "email": "test@example.com", "phone": None, "city": None, "plz": None,
         "address": None, "summary": "Geschäftsführung mit Weitblick – seit 2010.",
         "positions": [{"title": "Geschäftsführer", "company": "Beispiel Größe GmbH", "start_date": "2010-01",
                        "end_date": None, "is_current": True, "projects": []}],
         "education": [{"degree": "Diplom", "field_of_study": None, "institution": "Hochschule Übersee",
                        "start_date": None, "end_date": None, "grade": None}],
         "skills": [{"name": "Führung", "category": "fachlich"}]}
    p.update(mehr)
    return p


def test_die_unicode_schrift_ist_auf_jedem_system_da():
    assert pdf_schrift.dejavu_pfade(), "DejaVu aus matplotlib fehlt — dann fiele jedes PDF auf Latin-1 zurück"


def test_bericht_und_lebenslauf_nutzen_dieselbe_funktion():
    from bewerbungs_assistent import export_report
    assert export_report._dejavu_pfade is pdf_schrift.dejavu_pfade


def test_lebenslauf_pdf_zeigt_umlaute(tmp_path):
    from bewerbungs_assistent.export import generate_cv_pdf
    pfad = generate_cv_pdf(_profil(), tmp_path / "cv.pdf")
    text = _text(pfad)
    for wort in ("Jürgen Müller", "Geschäftsführer", "Größe", "Übersee", "Führung"):
        assert wort in text, wort
    assert "Mueller" not in text and "None" not in text


def test_anschreiben_pdf_mit_sonderzeichen_wird_erzeugt(tmp_path):
    from bewerbungs_assistent.export import generate_cover_letter_pdf
    pfad = generate_cover_letter_pdf(_profil(), f"Sehr geehrte Damen und Herren,\n\n{SONDER}.", "Leitung – Vertrieb",
                                     "Beispiel GmbH", tmp_path / "anschreiben.pdf")
    text = _text(pfad)
    for zeichen in ("–", "„", "€", "’", "ü"):
        assert zeichen in text, zeichen


def test_kein_none_im_briefkopf(tmp_path):
    from bewerbungs_assistent.export import generate_cover_letter_pdf
    pfad = generate_cover_letter_pdf(_profil(), "Text", "Stelle", "Firma", tmp_path / "a.pdf")
    assert "None" not in _text(pfad)


def test_referenzliste_pdf_mit_umlauten(tmp_path):
    from bewerbungs_assistent.services.referenzen import liste_pdf
    zeilen = [{"name": "Bärbel Schön", "position": "Leiterin", "firma": "Muster Öl AG", "art": "fachlich", "zeitraum": "",
               "bemerkung": "Projekt – 2024, Budget 10.000 €", "kontakt": ""}]
    pfad = liste_pdf(zeilen, tmp_path / "ref.pdf", "Jürgen Müller")
    text = _text(pfad)
    assert "Bärbel Schön" in text and "€" in text


@pytest.mark.parametrize("schrift", ["Helvetica"])
def test_ohne_unicode_schrift_bleiben_umlaute_und_nichts_bricht_ab(schrift):
    """Rückfall (keine Schrift): Umlaute gehören zu Latin-1 und bleiben; nur Zeichen außerhalb werden ersetzt."""
    t = pdf_schrift.pdf_text("Müller " + SONDER, schrift)
    assert t.startswith("Müller")
    assert "EUR" in t and "–" not in t
    t.encode("latin-1")  # wirft nicht
    assert pdf_schrift.pdf_text(None, schrift) == ""


def test_anschreiben_im_rueckfall_bricht_nicht_ab(tmp_path, monkeypatch):
    from bewerbungs_assistent.export import generate_cover_letter_pdf
    monkeypatch.setattr(pdf_schrift, "dejavu_pfade", lambda: None)
    pfad = generate_cover_letter_pdf(_profil(), SONDER, "Stelle", "Firma", tmp_path / "a.pdf")
    text = _text(pfad)
    assert "Müller" in text and "EUR" in text
