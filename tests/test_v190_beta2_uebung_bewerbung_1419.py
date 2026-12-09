"""#1419 B1.2 / B1.3: Uebungsgespraech aus der Bewerbung, workflow_starten nimmt bewerbung_id an."""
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


def _bewerbung(db, status="interview"):
    aid = db.add_application({"title": "Sachbearbeitung Einkauf", "company": "Musterbetrieb GmbH",
                              "status": status})
    return aid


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

    from bewerbungs_assistent.tools import mit_katalog, workflows
    m = FastMCP("t1419")
    workflows.register(mit_katalog(m, db), db, logging.getLogger("t"))
    return m


# ── Prompt-Texte mit Kennung ─────────────────────────────────────────

@pytest.mark.parametrize("bauer", ["build_interview_simulation_prompt", "build_gehaltsverhandlung_prompt"])
def test_mit_bewerbung_stehen_stelle_firma_und_kennung_da(db, bauer):
    from bewerbungs_assistent import prompts
    aid = _bewerbung(db)
    text = getattr(prompts, bauer)(db, bewerbung_id=aid)
    assert "Stelle: Sachbearbeitung Einkauf" in text
    assert "Firma: Musterbetrieb GmbH" in text
    assert f"bewerbung_details(bewerbung_id='{aid}')" in text
    assert "firmen_recherche('Musterbetrieb GmbH')" in text
    assert "ZUERST KLÄREN" not in text


def test_unbekannte_kennung_faellt_auf_die_klaerung_zurueck(db):
    from bewerbungs_assistent import prompts
    text = prompts.build_interview_simulation_prompt(db, bewerbung_id="gibt-es-nicht")
    assert "ZUERST KLÄREN" in text
    assert "bewerbung_details" not in text


def test_uebung_notiz_geht_an_genau_diese_bewerbung(db):
    from bewerbungs_assistent import prompts
    aid = _bewerbung(db)
    text = prompts.build_interview_simulation_prompt(db, bewerbung_id=aid)
    assert f"bewerbung_notiz(bewerbung_id='{aid}'" in text
    assert "bewerbung_status_aendern" not in text


# ── workflow_starten(name, bewerbung_id) ─────────────────────────────

def test_workflow_starten_nimmt_bewerbung_id_an(mcp, db):
    aid = _bewerbung(db)
    erg = _call(mcp, "workflow_starten", {"name": "interview_simulation", "bewerbung_id": aid})
    assert erg["status"] == "gestartet"
    assert "Firma: Musterbetrieb GmbH" in erg["anweisungen"]
    assert aid in erg["anweisungen"]
    assert "bewerbung_hinweis" not in erg


def test_workflow_starten_fuellt_stelle_und_firma_fuer_abläufe_ohne_kennung(mcp, db):
    aid = _bewerbung(db)
    erg = _call(mcp, "workflow_starten", {"name": "netzwerk_strategie", "bewerbung_id": aid})
    assert "Musterbetrieb GmbH" in erg["anweisungen"]


def test_workflow_starten_sagt_wenn_die_kennung_nicht_passt(mcp, db):
    aid = _bewerbung(db)
    erg = _call(mcp, "workflow_starten", {"name": "jobsuche_workflow", "bewerbung_id": aid})
    assert erg["status"] == "gestartet"
    assert "nicht verwendet" in erg["bewerbung_hinweis"]


def test_workflow_starten_unbekannte_bewerbung_ist_ein_fehler(mcp):
    erg = _call(mcp, "workflow_starten", {"name": "interview_simulation", "bewerbung_id": "nix"})
    assert "fehler" in erg


def test_ohne_bewerbung_bleibt_alles_wie_bisher(mcp):
    erg = _call(mcp, "workflow_starten", {"name": "interview_simulation"})
    assert "ZUERST KLÄREN" in erg["anweisungen"]


def test_der_mcp_prompt_nimmt_bewerbung_id_an(db):
    from fastmcp import FastMCP

    from bewerbungs_assistent.prompts import register_prompts
    m = FastMCP("p1419")
    register_prompts(m, db, logging.getLogger("t"))
    aid = _bewerbung(db)

    async def _run():
        p = await m.get_prompt("interview_simulation")
        r = await p.render({"bewerbung_id": aid})
        return "".join(msg.content.text for msg in r.messages)
    assert "Firma: Musterbetrieb GmbH" in asyncio.run(_run())


# ── Knopf im Bewerbungs-Detail ───────────────────────────────────────

def test_knopf_uebungsgespraech_holt_den_text_mit_kennung():
    jsx = (ROOT / "frontend" / "src" / "pages" / "ApplicationsPage.jsx").read_text(encoding="utf-8-sig")
    assert "/api/workflow-prompt/interview_simulation?" in jsx
    funktion = jsx.split("async function uebungsgespraechKopieren", 1)[1].split("\n  }\n", 1)[0]
    assert "bewerbung_id: application?.id" in funktion
    assert "copyPrompt(" in funktion
    # Knopf in der Liste und im Detail, nur im Gespraech-Status
    assert jsx.count("<MitClaude>Übungsgespräch</MitClaude>") == 1
    assert jsx.count("<MitClaude size={14}>Übungsgespräch</MitClaude>") == 1
    assert "uebungsgespraech: () => uebungsgespraechKopieren(app)" in jsx


def test_endpunkt_reicht_bewerbung_id_an_die_simulation(db):
    """Der Endpunkt reicht nur Parameter durch, die die Signatur kennt."""
    import inspect

    from bewerbungs_assistent.tools.workflows import _prompt_registry
    reg = _prompt_registry(db)
    for name in ("interview_simulation", "gehaltsverhandlung"):
        assert "bewerbung_id" in inspect.signature(reg[name]).parameters, name
