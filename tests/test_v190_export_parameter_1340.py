"""#1340: jeder Parameter von `fachprofil_exportieren` und `profil_report_exportieren` verändert das Ergebnis.

Vorher: `fachprofil_exportieren(format='pdf')` lieferte still ein DOCX, `profil_report_exportieren(bereiche=...)` exportierte
trotzdem alles, `format` kannte nur 'pdf'. Je Parameter ein Test: anderer Wert, anderes Ergebnis. Erfundene Daten,
Wegwerf-Datenbank.
"""
import asyncio
import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


@pytest.fixture
def db(tmp_db, tmp_path):
    assert str(tmp_path) in str(tmp_db.db_path), f"DB nicht isoliert: {tmp_db.db_path}"
    tmp_db.save_profile({"name": "Erika Beispiel", "email": "test@example.com", "phone": "0000 111",
                         "city": "Musterstadt", "summary": "Kurzprofil Prüftext"})
    tmp_db.add_skill({"name": "Python", "level": 4, "category": "fachlich"})
    tmp_db.add_skill({"name": "Lagerlogistik", "level": 3, "category": "fachlich"})
    pos = tmp_db.add_position({"title": "Entwicklerin", "company": "Beispiel AG", "start_date": "2020-01",
                               "end_date": "2024-12", "is_current": 0})
    tmp_db.add_project(pos, {"name": "Projekt Cloud", "description": "Umzug in die Cloud", "technologies": "AWS"})
    tmp_db.add_project(pos, {"name": "Projekt Lager", "description": "Lagerverwaltung", "technologies": "SAP"})
    tmp_db.add_project(pos, {"name": "Projekt Druck", "description": "Druckstrecke", "technologies": "Zebra"})
    tmp_db.add_education({"institution": "Hochschule Beispiel", "degree": "Bachelor", "field_of_study": "Informatik"})
    return tmp_db


def _werkzeug(db, name, **args):
    from fastmcp import FastMCP
    from bewerbungs_assistent.tools.export_tools import register
    mcp = FastMCP("test")
    register(mcp, db, logging.getLogger("test"))

    async def _run():
        tool = await mcp.get_tool(name)
        res = await tool.run(args)
        return res.structured_content if hasattr(res, "structured_content") else res
    return asyncio.run(_run())


def _text(pfad) -> str:
    pfad = Path(pfad)
    if pfad.suffix == ".pdf":
        import pypdf
        return "\n".join(s.extract_text() or "" for s in pypdf.PdfReader(str(pfad)).pages)
    from docx import Document
    return "\n".join(p.text for p in Document(str(pfad)).paragraphs)


# ── fachprofil_exportieren ───────────────────────────────────────────

def test_fachprofil_format_pdf_ist_ein_pdf_docx_ist_ein_docx(db):
    pdf = _werkzeug(db, "fachprofil_exportieren", stelle="Leitung", firma="Beispiel GmbH", format="pdf")
    docx = _werkzeug(db, "fachprofil_exportieren", stelle="Leitung", firma="Beispiel GmbH", format="docx")
    assert Path(pdf["datei"]).read_bytes()[:5] == b"%PDF-" and pdf["format"] == "pdf"
    assert Path(docx["datei"]).read_bytes()[:2] == b"PK" and docx["format"] == "docx"
    assert "Prüftext" in _text(pdf["datei"]), "Umlaute im PDF (#1336)"


def test_fachprofil_projekte_anzahl_wirkt(db):
    eins = _werkzeug(db, "fachprofil_exportieren", stelle="X", firma="Y", format="pdf", projekte_anzahl=1)
    drei = _werkzeug(db, "fachprofil_exportieren", stelle="X", firma="Y", format="pdf", projekte_anzahl=3)
    t1, t3 = _text(eins["datei"]), _text(drei["datei"])
    assert sum(n in t1 for n in ("Projekt Cloud", "Projekt Lager", "Projekt Druck")) == 1
    assert sum(n in t3 for n in ("Projekt Cloud", "Projekt Lager", "Projekt Druck")) == 3
    assert eins["projekte_im_dokument"] == 1 and drei["projekte_im_dokument"] == 3


def test_fachprofil_stellenbeschreibung_ordnet_die_projekte(db):
    a = _werkzeug(db, "fachprofil_exportieren", stelle="X", firma="Y", format="pdf", projekte_anzahl=1,
                  stellenbeschreibung="Lagerverwaltung mit SAP")
    b = _werkzeug(db, "fachprofil_exportieren", stelle="X", firma="Y", format="pdf", projekte_anzahl=1,
                  stellenbeschreibung="Druckstrecke mit Zebra")
    assert "Projekt Lager" in _text(a["datei"]) and "Projekt Druck" in _text(b["datei"])


def test_fachprofil_stelle_und_firma_stehen_im_dokument(db):
    r = _werkzeug(db, "fachprofil_exportieren", stelle="Teamleitung Lager", firma="Beispiel GmbH", format="pdf")
    t = _text(r["datei"])
    assert "Teamleitung Lager" in t and "Beispiel GmbH" in t


# ── profil_report_exportieren ────────────────────────────────────────

def test_profil_report_format_wirkt(db):
    pdf = _werkzeug(db, "profil_report_exportieren", format="pdf")
    docx = _werkzeug(db, "profil_report_exportieren", format="docx")
    assert Path(pdf["datei"]).read_bytes()[:5] == b"%PDF-"
    assert Path(docx["datei"]).read_bytes()[:2] == b"PK" and docx["format"] == "docx"
    assert "fehler" in _werkzeug(db, "profil_report_exportieren", format="odt")


def test_profil_report_bereiche_wirken(db):
    alle = _werkzeug(db, "profil_report_exportieren", format="pdf")
    nur = _werkzeug(db, "profil_report_exportieren", format="pdf", bereiche="positionen, Kenntnisse")
    t_alle, t_nur = _text(alle["datei"]), _text(nur["datei"])
    assert "Hochschule Beispiel" in t_alle and "Hochschule Beispiel" not in t_nur
    assert "Prüftext" in t_alle and "Prüftext" not in t_nur and "test@example.com" not in t_nur
    assert "Entwicklerin" in t_nur and "Lagerlogistik" in t_nur
    assert nur["bereiche"] == ["positionen", "skills"]
    assert "Berufserfahrung" in nur["nachricht"] and "Ausbildung" not in nur["nachricht"]


def test_profil_report_dokumente_nur_wenn_gewaehlt(db):
    db.add_document({"filename": "zeugnis_beispiel.pdf", "doc_type": "zeugnis", "filepath": ""})
    mit = _werkzeug(db, "profil_report_exportieren", format="pdf")
    ohne = _werkzeug(db, "profil_report_exportieren", format="pdf", bereiche="persoenlich")
    assert "zeugnis_beispiel.pdf" in _text(mit["datei"])
    assert "zeugnis_beispiel.pdf" not in _text(ohne["datei"])


def test_profil_report_unbekannter_bereich_wird_genannt(db):
    r = _werkzeug(db, "profil_report_exportieren", bereiche="hobbys")
    assert "fehler" in r and "hobbys" in r["fehler"] and "positionen" in r["erlaubt"]
