"""#1417 Praxisprobe Folge 8 (1.8.8): T1–T6, jeder Punkt mit eigenem Test.

T1 Datumsfelder deutsch (Waechter ueber alle `type="date"`), T2 Druckseite der
Zeitleiste ohne Rohwerte, T3 Anleitung „Gespraech vorbereiten“ (Tippfehler,
Kennung, Status nur anbieten, wenn noetig), T4 Profil-Sync (Beschreibung,
Jobboersen), T5 `skill_gap_analyse` ohne Bruchstuecke und ohne den eigenen
Stellentitel, T6 Elwosa-Linien mit echten Umlauten und lesbaren Status.
Alle Proben mit isoliertem BA_DATA_DIR.
"""
import asyncio
import importlib
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
FRONTEND = REPO / "frontend" / "src"
PAKET = REPO / "src" / "bewerbungs_assistent"
sys.path.insert(0, str(REPO / "src"))


def _lesen(p: Path) -> str:
    return p.read_text(encoding="utf-8-sig")


@pytest.fixture
def umgebung():
    tmpdir = tempfile.mkdtemp(prefix="pbp_1417_")
    os.environ["BA_DATA_DIR"] = tmpdir
    import bewerbungs_assistent.database as _db_mod
    importlib.reload(_db_mod)
    import bewerbungs_assistent.server as _srv_mod
    importlib.reload(_srv_mod)
    db = _srv_mod.db
    assert str(tmpdir) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    yield db, _srv_mod.mcp
    db.close()
    shutil.rmtree(tmpdir, ignore_errors=True)
    os.environ.pop("BA_DATA_DIR", None)


def _call(mcp, name, args=None):
    async def _run():
        tool = await mcp.get_tool(name)
        res = await tool.run(args or {})
        return getattr(res, "structured_content", res)
    erg = asyncio.run(_run())
    return erg["result"] if isinstance(erg, dict) and set(erg) == {"result"} else erg


# ── T3 Anleitung „Gespräch vorbereiten“ ───────────────────────────────────

def test_t3_kein_tippfehler():
    assert "frammen" not in _lesen(PAKET / "prompts.py")


def test_t3_kennung_und_status(umgebung):
    db, _mcp = umgebung
    from bewerbungs_assistent.prompts import build_interview_vorbereitung_prompt
    db.save_profile({"name": "Test Person"})
    alt = db.add_application({"title": "Produktionsplaner", "company": "Beispielwerk AG", "status": "abgelehnt"})
    neu = db.add_application({"title": "Produktionsplaner", "company": "Beispielwerk AG", "status": "interview"})
    text = build_interview_vorbereitung_prompt(db, bewerbung_id=neu)
    assert f"Bewerbung: {neu}" in text and f"bewerbung_details(bewerbung_id='{neu}')" in text
    assert alt not in text
    # Status steht schon auf Gespraech: kein Angebot, ihn zu setzen
    assert "bewerbung_status_aendern" not in text
    assert "NICHT anbieten" in text
    # Bewerbung noch vor dem Gespraech: Angebot mit genau dieser Kennung
    db.update_application_status(alt, "beworben")
    text2 = build_interview_vorbereitung_prompt(db, bewerbung_id=alt)
    assert f"bewerbung_status_aendern('{alt}', 'interview'" in text2
    # Ohne Kennung bleibt der Weg wie bisher, aber mit Bedingung
    text3 = build_interview_vorbereitung_prompt(db, stelle="X", firma="Y")
    assert "NUR wenn der Status noch nicht auf einem Gespräch steht" in text3


def test_t3_oberflaeche_gibt_die_kennung_mit():
    assert "bewerbung_id: application?.id" in _lesen(FRONTEND / "pages" / "ApplicationsPage.jsx")
    assert 'bewerbung_id="${meeting.application_id}"' in _lesen(FRONTEND / "pages" / "CalendarPage.jsx")


# ── T4 Profil-Sync ────────────────────────────────────────────────────────

def test_t4_beschreibung_und_jobboersen():
    from bewerbungs_assistent.prompts import build_profil_sync_prompt
    from bewerbungs_assistent.services.prompt_katalog import eintrag as katalog_eintrag
    eintrag = katalog_eintrag("profil_sync")
    assert "hochgeladenen Dokumenten" not in eintrag["beschreibung"]
    assert "LinkedIn" in eintrag["beschreibung"] and "Jobbörsen" in eintrag["beschreibung"]
    text = build_profil_sync_prompt()
    for boerse in ("StepStone", "Indeed", "Jobbörse der Arbeitsagentur"):
        assert boerse in text, boerse


# ── T5 skill_gap_analyse ─────────────────────────────────────────────────

def test_t5_keine_bruchstuecke_und_nicht_der_stellentitel(umgebung):
    db, mcp = umgebung
    db.save_profile({"name": "Test Person"})
    db.add_skill({"name": "Excel", "category": "Fachlich", "level": 4})
    # Der Stellentitel wird aus dem Bestand gelernt (drei von acht Anzeigen), so wie im Praxisfall.
    anzeigen = [{"hash": "t5x1417", "title": "Produktionsplaner (m/w/d)",
                 "company": "Beispielwerk AG", "url": "https://example.com/t5",
                 "source": "manuell", "score": 1,
                 "description": ("Serienplanung und Kapazitätsplanung, SAP PP/DS, "
                                 "Abstimmung mit der Fertigung. ") * 3}]
    for i, titel in enumerate(["Produktionsplaner", "Produktionsplaner", "Einkäufer", "Lagerleitung",
                               "Disponent", "Buchhaltung", "Vertrieb Innendienst"]):
        anzeigen.append({"hash": f"t5f{i}", "title": titel, "company": f"Beispielfirma {i} GmbH",
                         "url": f"https://example.com/t5f{i}", "source": "manuell", "score": 1,
                         "description": f"{titel} gesucht. Tätigkeit {i} mit Planung."})
    db.save_jobs(anzeigen)
    voll = db.connect().execute("SELECT hash FROM jobs WHERE hash LIKE '%t5x1417'").fetchone()["hash"]
    erg = _call(mcp, "skill_gap_analyse", {"job_hash": voll.split(":", 1)[-1]})
    fehlend = {g["skill"].lower() for g in erg["fehlende_skills"]}
    assert "ds" not in fehlend and "pp" not in fehlend, erg
    assert "produktionsplaner" not in fehlend, erg
    assert "pp/ds" in fehlend, erg


def test_t5_kuerzel_paar_ist_ein_begriff():
    from bewerbungs_assistent.services.stellen_skills import extrahiere_skills, ist_stellentitel_wort
    erg = extrahiere_skills("Erfahrung mit SAP PP/DS und SAP MM. Bewerbung (M/W/D) erwünscht.")
    assert "pp/ds" in erg and "pp" not in erg and "ds" not in erg, erg
    assert "mm" in erg
    assert ist_stellentitel_wort("produktionsplaner", "Produktionsplaner (m/w/d)")
    assert not ist_stellentitel_wort("sap", "SAP-Berater")
    assert not ist_stellentitel_wort("serienplanung", "Produktionsplaner")


# ── T6 Elwosa-Linien und Wiki-Hinweise der Seitenleiste ───────────────────

def test_t6_wiki_hinweise_ohne_umschrift_und_rohwerte():
    sys.path.insert(0, str(REPO / "scripts"))
    import ui_texte_pruefen as pruefer
    texte = list(pruefer.snippet_texte())
    assert len(texte) >= 15, "der Pruefer sieht die Wiki-Hinweise"
    from bewerbungs_assistent.services.elwosa import validate_tonfall
    for pfad, _zeile, text in texte:
        assert not list(pruefer.umlaut_funde(text)), (pfad.name, list(pruefer.umlaut_funde(text)))
        assert not re.search(r"\b[a-z]+_[a-z_]+\b", text), (pfad.name, text)
        assert "Settings" not in text, pfad.name
        validate_tonfall(text)


def test_t6_pruefer_findet_umschrift_in_einem_hinweis(tmp_path, monkeypatch):
    """Gegenprobe: ein Hinweis mit Umschrift faellt dem Pruefer auf."""
    sys.path.insert(0, str(REPO / "scripts"))
    import ui_texte_pruefen as pruefer
    (tmp_path / "x.md").write_text("---\nid: x\npage_route: global\nwiki_page: FAQ\n---\n"
                                   "Claude hat Werkzeuge fuer PBP. [link:wiki:FAQ|mehr]\n", encoding="utf-8")
    monkeypatch.setattr(pruefer, "WIKI_SNIPPETS", tmp_path)
    (_p, _z, text), = list(pruefer.snippet_texte())
    assert "[link:" not in text and list(pruefer.umlaut_funde(text)) == ["fuer"]


def test_t6_punkte_hinweis_sagt_nichts_von_kriterien():
    text = _lesen(REPO / "docs" / "wiki-snippets" / "jobs-scoring.md")
    assert "Kriterien" not in text and "Suchbegriffe" in text


# ── T2 Druckseite der Zeitleiste ──────────────────────────────────────────

@pytest.fixture
def dashboard(monkeypatch, tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from fastapi.testclient import TestClient
    import bewerbungs_assistent.dashboard as dash
    from bewerbungs_assistent.database import Database
    db = Database(db_path=tmp_path / "pbp.db")
    db.initialize()
    assert str(tmp_path) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    db.save_profile({"name": "Beispiel Person"})
    monkeypatch.setattr(dash, "_db", db)
    yield TestClient(dash.app), db
    db.close()
    os.environ.pop("BA_DATA_DIR", None)


def test_t2_druckseite_ohne_rohwerte(dashboard):
    tc, db = dashboard
    db.save_jobs([{"hash": "t2x1417", "title": "Produktionsplaner", "company": "Beispielwerk AG",
                   "url": "https://example.com/t2", "source": "stellenanzeigen_de", "score": 1,
                   "salary_min": 56000.0, "salary_max": 64000.0, "description": "Planung."}])
    voll = db.connect().execute("SELECT hash FROM jobs WHERE hash LIKE '%t2x1417'").fetchone()["hash"]
    aid = db.add_application({"title": "Produktionsplaner", "company": "Beispielwerk AG",
                              "status": "in_vorbereitung", "bewerbungsart": "mit_dokumenten",
                              "job_hash": voll.split(":", 1)[-1], "applied_at": "2026-11-03"})
    db.add_application_event(aid, "email_eingang", "Eingangsbestätigung erhalten")
    doc = db.add_document({"filename": "lebenslauf.pdf", "filepath": "x", "doc_type": "lebenslauf",
                           "extracted_text": ""})
    db.link_document_to_application(doc, aid)
    seite = tc.get(f"/api/application/{aid}/timeline/print").text
    sichtbar = re.sub(r"<style>.*?</style>", "", seite, flags=re.S)
    sichtbar = re.sub(r"<[^>]+>", " ", sichtbar)
    for roh in ("in_vorbereitung", "email_eingang", "mit_dokumenten", "56000.0", "verknuepft",
                "Eintraege", "lebenslauf<", "2026-11-03"):
        assert roh not in sichtbar, roh
    assert "56.000 – 64.000 €" in sichtbar
    assert "mit Unterlagen" in sichtbar and "In Vorbereitung" in sichtbar
    assert "E-Mail erhalten" in sichtbar and "Dokument verknüpft" in sichtbar
    assert "03.11.2026" in sichtbar
    assert "#a0äc0" not in seite, "Farbwert war durch eine Umlaut-Ersetzung kaputt"


def test_t2_gehalt_und_tage():
    from bewerbungs_assistent.services.anzeigenamen import gehalt_text, tage_text, zahl_de
    assert gehalt_text(56000.0, 64000.0) == "56.000 – 64.000 €"
    assert gehalt_text(56000, None) == "56.000 €"
    assert gehalt_text(None) == ""
    assert zahl_de(1234.5, 1) == "1.234,5"
    assert tage_text(1) == "1 Tag" and tage_text(2) == "2 Tage"


# ── T1 Datumsfelder ───────────────────────────────────────────────────────

_NATIVES_DATUM_JSX = re.compile(r"""type=\{?["'`]date["'`]\}?""")
_NATIVES_DATUM_BUNDLE = re.compile(r"""type:\s*["'`]date["'`]""")


def test_t1_kein_natives_datumsfeld_im_quelltext():
    """Ein <input type="date"> zeigt das Format der Browsersprache (mm/dd/yyyy);
    ueberall gilt DatumFeld (TT.MM.JJJJ)."""
    funde = []
    for p in list(FRONTEND.rglob("*.jsx")) + list(FRONTEND.rglob("*.js")):
        for nr, zeile in enumerate(_lesen(p).splitlines(), 1):
            if _NATIVES_DATUM_JSX.search(zeile) and not zeile.lstrip().startswith("//"):
                funde.append(f"{p.relative_to(FRONTEND).as_posix()}:{nr}")
    assert not funde, funde


def test_t1_kein_natives_datumsfeld_im_gebauten_bundle():
    assets = PAKET / "static" / "dashboard" / "assets"
    funde = [p.name for p in assets.glob("*.js") if _NATIVES_DATUM_BUNDLE.search(_lesen(p))]
    assert not funde, f"gebautes Bundle hat noch type=date: {funde} (Frontend neu bauen)"


def test_t1_waechter_erkennt_beide_schreibweisen():
    assert _NATIVES_DATUM_JSX.search('<input type="date" value={x} />')
    assert _NATIVES_DATUM_BUNDLE.search('jsx("input",{type:`date`,value:x})')
    assert not _NATIVES_DATUM_JSX.search('<input type="datetime-local" />')


def test_t1_aufgaben_verschieben_erst_beim_verlassen():
    tasks = _lesen(FRONTEND / "pages" / "TasksPage.jsx")
    block = tasks[tasks.index("<DatumFeld\n                beimVerlassen".replace("\n", "\r\n") if "\r\n" in tasks
                              else "<DatumFeld\n                beimVerlassen"):]
    assert "verschieben(e, iso)" in block[:600]
    ui = _lesen(FRONTEND / "components" / "ui.jsx")
    assert "beimVerlassen" in ui and "if (iso && !beimVerlassen) onChange(iso);" in ui
