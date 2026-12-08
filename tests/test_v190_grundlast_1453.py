"""#1453 (H48): die Grundlast der Werkzeugliste ist eine gemessene Zahl mit Grenzwert.

Bei jeder Nachricht geht die Liste der sichtbaren Werkzeuge an die KI. Gemessen wird in Zeichen, so wie die Liste ueber die
Leitung geht. Eine Rechnung (`services/grundlast.py`), zwei Leser: `werkzeug_inventar.py --groesse` und `pbp_capabilities`.
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def _server(tmp_path, monkeypatch):
    monkeypatch.setenv("BA_DATA_DIR", str(tmp_path))
    from fastmcp import FastMCP

    from bewerbungs_assistent.database import Database
    from bewerbungs_assistent.services import werkzeug_katalog
    from bewerbungs_assistent.tools import register_all

    db = Database(db_path=tmp_path / "grundlast.db")
    assert str(tmp_path) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    db.initialize()
    mcp = FastMCP("PBP Grundlast-Test")
    register_all(mcp, db, logging.getLogger("test"))
    werkzeug_katalog.sichtbarkeit_anwenden(mcp, False)
    return mcp, db


@pytest.fixture
def server(tmp_path, monkeypatch):
    mcp, db = _server(tmp_path, monkeypatch)
    yield mcp
    db.close()


@pytest.fixture(scope="module")
def inventar_groesse():
    import werkzeug_inventar
    return werkzeug_inventar.groesse()


def _client_zeichen(mcp) -> tuple[int, int]:
    """So zaehlt ein echter MCP-Client: Liste ueber das Protokoll holen, jedes Werkzeug als kompaktes JSON."""
    from fastmcp import Client

    async def _run():
        async with Client(mcp) as c:
            return await c.list_tools()

    tools = asyncio.run(_run())
    return len(tools), sum(len(t.model_dump_json(by_alias=True, exclude_none=True)) for t in tools)


def test_die_messung_zaehlt_wie_ein_client(server):
    from bewerbungs_assistent.services import grundlast
    m = asyncio.run(grundlast.messen(server))["sichtbar"]
    anzahl, zeichen = _client_zeichen(server)
    assert (m["werkzeuge"], m["zeichen"]) == (anzahl, zeichen)


def test_die_alltagsliste_bleibt_unter_dem_grenzwert(inventar_groesse):
    from bewerbungs_assistent.services import grundlast
    alltag = inventar_groesse["alltag"]
    assert grundlast.grenzwert_pruefen(alltag) == [], alltag["groesste"]
    assert alltag["zeichen"] <= grundlast.GRENZWERT_ALLTAG


def test_gegenprobe_ein_verlaengertes_werkzeug_macht_den_grenzwert_rot(server):
    """Gegenprobe (Lehre 5): der Messtest muss anschlagen, wenn die Liste waechst."""
    from bewerbungs_assistent.services import grundlast
    vorher = asyncio.run(grundlast.messen(server))["sichtbar"]
    spielraum = grundlast.GRENZWERT_ALLTAG - vorher["zeichen"]
    assert spielraum >= 0

    @server.tool(name="gegenprobe_riesig", description="x" * (spielraum + 10))
    def gegenprobe_riesig(x: str = "") -> dict:
        return {}

    nachher = asyncio.run(grundlast.messen(server))["sichtbar"]
    assert nachher["werkzeuge"] == vorher["werkzeuge"] + 1
    befunde = grundlast.grenzwert_pruefen(nachher)
    assert befunde and "gegenprobe_riesig" in befunde[0]


def test_inventar_und_pbp_capabilities_nennen_dieselbe_zahl(server, inventar_groesse):
    """Eine Frage, eine Funktion: das Skript und das Werkzeug lesen dieselbe Rechnung."""
    async def _run():
        tool = await server.get_tool("pbp_capabilities")
        res = await tool.run({})
        return getattr(res, "structured_content", res)

    erg = asyncio.run(_run())
    erg = erg.get("result", erg) if isinstance(erg, dict) and set(erg) == {"result"} else erg
    g = erg["grundlast"]
    assert g["zeichen_sichtbar"] == inventar_groesse["alltag"]["zeichen"]
    assert g["werkzeuge_sichtbar"] == inventar_groesse["alltag"]["werkzeuge"]
    assert g["zeichen_alle"] == inventar_groesse["expertenmodus"]["zeichen"]
    assert g["einheit"] == "Zeichen"


def test_die_zerlegung_geht_auf_und_tokens_sind_als_schaetzung_gekennzeichnet(inventar_groesse):
    m = inventar_groesse["alltag"]
    t = m["teile"]
    assert t["beschreibungen"] + t["eingabeschemas"] + t["ausgabeschemas"] + t["annotations"] + t["rest"] == m["zeichen"]
    assert 0 < t["parametertexte"] < t["eingabeschemas"]
    assert "Schätzung" in m["tokens_geschaetzt"]["hinweis"]
    assert m["tokens_geschaetzt"]["von"] < m["tokens_geschaetzt"]["bis"]


def test_expertenmodus_zeigt_mehr_als_der_alltag(inventar_groesse):
    a, e = inventar_groesse["alltag"], inventar_groesse["expertenmodus"]
    assert e["werkzeuge"] > a["werkzeuge"] and e["zeichen"] > a["zeichen"]


def test_skript_gibt_json_aus(capsys):
    import werkzeug_inventar
    assert werkzeug_inventar.main(["--groesse", "--json"]) == 0
    daten = json.loads(capsys.readouterr().out)
    assert set(daten) >= {"alltag", "expertenmodus", "grenzwert_alltag"}


def test_der_wiki_abschnitt_kommt_aus_der_messung(inventar_groesse, tmp_path):
    """Die Wiki-Seite nennt die Grundlast aus dem Inventar; eine von Hand geaenderte Zahl faellt auf."""
    import werkzeug_inventar as wi
    seite = tmp_path / "MCP-Tools.md"
    seite.write_bytes("# MCP-Tools\n\n## Tool-Module\n\nText\n".encode("utf-8"))
    assert wi.grundlast_pruefen(inventar_groesse, tmp_path)
    assert wi.grundlast_ergaenzen(inventar_groesse, tmp_path) is True
    assert wi.grundlast_pruefen(inventar_groesse, tmp_path) == []
    assert wi.grundlast_ergaenzen(inventar_groesse, tmp_path) is False  # idempotent
    text = seite.read_text(encoding="utf-8")
    assert text.index("Grundlast") < text.index("## Tool-Module")
    zahl = f"{inventar_groesse['alltag']['zeichen']:,}".replace(",", ".")
    assert zahl in text
    seite.write_bytes(text.replace(zahl, "1.000").encode("utf-8"))
    assert wi.grundlast_pruefen(inventar_groesse, tmp_path)
