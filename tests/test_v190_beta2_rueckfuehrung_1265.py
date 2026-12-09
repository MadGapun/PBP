"""#1265 (Rest aus #1200, A5-A11): was Claude erarbeitet, kommt in PBP an, und die Antwort sagt, wo."""
import asyncio
import importlib
import logging
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def db(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent import database as database_module
    importlib.reload(database_module)
    d = database_module.Database()
    d.initialize()
    assert str(tmp_path) in str(d.db_path), f"DB nicht isoliert: {d.db_path}"
    d.save_profile({"name": "Test Person", "email": "test@example.com"})
    yield d
    d.close()


def _call(mcp, name, args=None):
    async def _run():
        tool = await mcp.get_tool(name)
        res = await tool.run(args or {})
        return getattr(res, "structured_content", res)
    erg = asyncio.run(_run())
    return erg["result"] if isinstance(erg, dict) and set(erg) == {"result"} else erg


@pytest.fixture
def mcp(db):
    from fastmcp import FastMCP

    from bewerbungs_assistent.tools import analyse, bewerbungen, jobs, mit_katalog
    m = FastMCP("t1265")
    k = mit_katalog(m, db)
    log = logging.getLogger("t")
    for modul in (jobs, bewerbungen, analyse):
        modul.register(k, db, log)
    return m


def _bewerbung(db, status="interview"):
    return db.add_application({"title": "Sachbearbeitung Einkauf", "company": "Musterbetrieb GmbH",
                               "status": status})


def _stelle(db):
    db.save_jobs([{"hash": "abc123def456", "title": "Sachbearbeitung Einkauf",
                   "company": "Musterbetrieb GmbH", "location": "Hamburg", "url": "https://example.com/1",
                   "source": "manuell", "description": "Einkauf, SAP, Lieferanten. " * 20}])
    return "abc123def456"


# ── A5: Fit-Analyse ohne gespeicherte Bewertung ──────────────────────

@pytest.mark.parametrize("bauer", ["build_jobsuche_workflow_prompt", "build_interview_simulation_prompt",
                                   "build_ablehnungs_coaching_prompt"])
def test_a5_prompts_mit_fit_analyse_verlangen_das_speichern(db, bauer):
    from bewerbungs_assistent import prompts
    text = getattr(prompts, bauer)(db)
    assert "fit_analyse" in text
    assert "stelle_urteil_speichern(job_hash, urteil, begruendung)" in text, bauer


def test_a5_fit_analyse_sagt_ohne_gespeicherte_bewertung_wie_es_weitergeht(mcp, db):
    h = _stelle(db)
    erg = _call(mcp, "fit_analyse", {"job_hash": h})
    assert "stelle_urteil_speichern(job_hash='abc123def456'" in erg["bewertung_festhalten"]
    _call(mcp, "stelle_urteil_speichern", {"job_hash": h, "urteil": "BEDINGT",
                                            "begruendung": "Einkauf passt, SAP fehlt."})
    erg2 = _call(mcp, "fit_analyse", {"job_hash": h})
    assert "bewertung_festhalten" not in erg2


# ── A6: Nachfassen schliesst die Aufgabe ─────────────────────────────

def test_a6_nachfass_auftrag_schliesst_die_erinnerung():
    from bewerbungs_assistent.services.nachfass_text import claude_prompt
    p = claude_prompt({"id": "app-1", "title": "Lagerleitung", "company": "Musterbetrieb GmbH"})
    assert "bewerbung_notiz(bewerbung_id='app-1', notiz='Nachfass-Mail gesendet', art='nachfrage')" in p
    # ohne Kennung kein Aufruf mit leerem Ziel
    assert "bewerbung_notiz" not in claude_prompt({"title": "Lagerleitung"})


def test_a6_die_nachfrage_notiz_erledigt_die_nachfassung_wirklich(mcp, db):
    aid = _bewerbung(db, status="beworben")
    db.add_follow_up(aid, "2026-01-01", "nachfass")
    offen = [f for f in db.get_pending_follow_ups() if f.get("application_id") == aid]
    assert offen
    erg = _call(mcp, "bewerbung_notiz", {"bewerbung_id": aid, "notiz": "Nachfass-Mail gesendet",
                                         "art": "nachfrage"})
    assert erg.get("nachfassung_erledigt")
    assert erg["dashboard_link"].endswith(f"#bewerbungen/{aid}")


def test_a6_knopf_nachfassen_im_dashboard_nennt_den_abschluss():
    jsx = (ROOT / "frontend" / "src" / "pages" / "ApplicationsPage.jsx").read_text(encoding="utf-8-sig")
    zeile = next(z for z in jsx.splitlines() if z.strip().startswith("nachfassen: () => copyPrompt("))
    assert "art='nachfrage'" in zeile and "bewerbung_id='${app.id}'" in zeile


# ── A7: Interview-Vorbereitung und Reflexion ─────────────────────────

def test_a7_vorbereitung_speichert_karte_und_bietet_reflexion_an(db):
    from bewerbungs_assistent import prompts
    aid = _bewerbung(db)
    text = prompts.build_interview_vorbereitung_prompt(db, bewerbung_id=aid)
    assert f"recherche_speichern(text=<Karte>, bewerbung_id='{aid}', kategorie='interview')" in text
    assert f"interview_reflexion_speichern(bewerbung_id='{aid}'" in text
    ohne = prompts.build_interview_vorbereitung_prompt(db)
    assert "frag, an welcher du sie ablegen sollst" in ohne


def test_a7_kategorie_interview_hat_eine_beschriftung():
    jsx = (ROOT / "frontend" / "src" / "pages" / "ApplicationsPage.jsx").read_text(encoding="utf-8-sig")
    assert 'interview: "Gesprächsvorbereitung"' in jsx


# ── A8: Gehalt aus den Suchkriterien, Ergebnis gespeichert ───────────

def test_a8_gehalt_aus_suchkriterien_und_speichern(db):
    from bewerbungs_assistent import prompts
    aid = _bewerbung(db, status="angebot")
    text = prompts.build_gehaltsverhandlung_prompt(db, bewerbung_id=aid)
    assert "suchkriterien_anzeigen()" in text
    assert "Gehaltsvorstellungen" not in text
    assert f"recherche_speichern(text=..., bewerbung_id='{aid}', kategorie='gehalt')" in text
    assert "gehalt_setzen(job_hash, min_wert, max_wert)" in text


# ── A9: Firmenrecherche ──────────────────────────────────────────────

def test_a9_firmenrecherche_ohne_bestand_nennt_den_speicherweg(mcp, db):
    aid = _bewerbung(db)
    erg = _call(mcp, "firmen_recherche", {"firma": "Unbekannt AG", "bewerbung_id": aid})
    assert erg["status"] == "keine_daten"
    assert f"recherche_speichern(text=..., bewerbung_id='{aid}', kategorie='firmenrecherche')" \
        in erg["weitere_recherche"]


def test_a9_knopf_recherche_nennt_den_speicherweg():
    jsx = (ROOT / "frontend" / "src" / "pages" / "ApplicationsPage.jsx").read_text(encoding="utf-8-sig")
    assert "recherche_speichern(text=..., bewerbung_id='${bid}', kategorie='firmenrecherche')" in jsx


# ── A10: Angekommen / Wo finde ich es? ───────────────────────────────

@pytest.mark.parametrize("bauer", ["build_interview_vorbereitung_prompt", "build_interview_simulation_prompt",
                                   "build_gehaltsverhandlung_prompt", "build_ablehnungs_coaching_prompt",
                                   "build_jobsuche_workflow_prompt", "build_netzwerk_strategie_prompt"])
def test_a10_anleitungen_enden_mit_dem_ort_im_dashboard(db, bauer):
    from bewerbungs_assistent import prompts
    text = getattr(prompts, bauer)(db)
    assert prompts.SCHLUSS_WO in text
    assert text.rstrip().endswith(prompts.SCHLUSS_WO), bauer


def test_a10_bewerbung_schreiben_endet_mit_dem_ort(db):
    from bewerbungs_assistent import prompts
    from bewerbungs_assistent.tools.workflows import _prompt_registry
    assert _prompt_registry(db)["bewerbung_schreiben"]().rstrip().endswith(prompts.SCHLUSS_WO)


def test_a10_speicherwerkzeuge_nennen_link_und_ort(mcp, db):
    aid = _bewerbung(db)
    h = _stelle(db)
    antworten = [
        _call(mcp, "stelle_urteil_speichern", {"job_hash": h, "urteil": "EMPFOHLEN", "begruendung": "passt"}),
        _call(mcp, "recherche_speichern", {"text": "Notiz", "bewerbung_id": aid}),
        _call(mcp, "recherche_speichern", {"text": "Notiz", "job_hash": h}),
        _call(mcp, "bewerbung_notiz", {"bewerbung_id": aid, "notiz": "intern"}),
        _call(mcp, "interview_reflexion_speichern", {"bewerbung_id": aid, "was_lief_gut": "Einstieg"}),
    ]
    for erg in antworten:
        assert erg["dashboard_link"].startswith("http://localhost:"), erg
        assert erg["wo_im_dashboard"], erg
    assert antworten[0]["dashboard_link"].endswith("#stellen/abc123def456")
    assert antworten[1]["dashboard_link"].endswith(f"#bewerbungen/{aid}")
    assert antworten[2]["dashboard_link"].endswith("#stellen/abc123def456")


def test_a10_follow_up_erledigen_nennt_den_ort(mcp, db):
    aid = _bewerbung(db, status="beworben")
    fid = db.add_follow_up(aid, "2026-01-01", "nachfass")
    erg = _call(mcp, "follow_up_erledigen", {"follow_up_id": fid})
    assert erg["status"] == "erledigt"
    assert erg["dashboard_link"].endswith("#aufgaben")


# ── A11: Form der Prompts ────────────────────────────────────────────

def test_a11_punkte_nicht_als_passung_oder_prozent(db):
    from bewerbungs_assistent import prompts
    tipps = prompts.build_tipps_und_tricks_prompt()
    uebersicht = prompts.build_bewerbungs_uebersicht_prompt(db)
    assert "zählen beim Scoring" not in tipps
    assert "AI-Matching" not in tipps
    assert "gut zu dir passen" not in uebersicht
    assert "X%" not in uebersicht and "Score [Z]" not in uebersicht


def test_a11_netzwerk_ohne_firma_hat_keine_leeren_felder(db):
    from bewerbungs_assistent import prompts
    text = prompts.build_netzwerk_strategie_prompt(db)
    assert "firmen_recherche('')" not in text
    assert "für die Firma: \n" not in text
    assert 'nach: "" +' not in text
    assert "ZUERST KLÄREN" in text
    mit = prompts.build_netzwerk_strategie_prompt(db, firma="Musterbetrieb GmbH")
    assert "firmen_recherche('Musterbetrieb GmbH')" in mit
    assert "ZUERST KLÄREN" not in mit


def test_a11_umschrift_in_ueberschriften_ist_weg(db):
    from bewerbungs_assistent import prompts
    from bewerbungs_assistent.tools.workflows import _prompt_registry
    jobsuche = prompts.build_jobsuche_workflow_prompt(db)
    for alt in ("PRUEFEN", "FUEHRST", "MUESSEN"):
        assert alt not in jobsuche, alt
    schreiben = _prompt_registry(db)["bewerbung_schreiben"]()
    assert "KLAEREN" not in schreiben
    assert "persoenlich" not in _prompt_registry(db)["bewerbung_schreiben"](stelle="X", firma="Y")
    tipps = prompts.build_tipps_und_tricks_prompt()
    assert "regelmässig" not in tipps and "erhoht" not in tipps


def test_a11_hilfe_erklaert_den_weg_ohne_kopieren():
    js = (ROOT / "frontend" / "src" / "lib" / "hilfe.js").read_text(encoding="utf-8-sig")
    assert 'q: "Geht das auch ohne Kopieren?"' in js
