"""#1454 (H49), automatischer Teil: PBP meldet einer verbundenen KI, wenn sich die Werkzeugliste aendert.

Befund 08.12.2026 (vor dem Fix): `mcp.enable/disable` blendete Werkzeuge um, meldete das aber keinem Client
(`notifications/tools/list_changed` kam weder beim Werkzeug `expertenmodus_setzen` noch beim Schalter im Dashboard);
der Schalter im Dashboard stellte die Sichtbarkeit nicht einmal im laufenden Server um.

Ob Claude Desktop oder Claude Code die Meldung sofort uebernehmen, ist eine eigene Messung am Client (Prueftabelle in #1454).
"""
from __future__ import annotations

import asyncio
import logging
import threading

import mcp.types
import pytest


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("BA_DATA_DIR", str(tmp_path))
    from fastmcp import FastMCP

    from bewerbungs_assistent.database import Database
    from bewerbungs_assistent.services import werkzeug_katalog
    from bewerbungs_assistent.tools import register_all

    db = Database(db_path=tmp_path / "liste.db")
    assert str(tmp_path) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    db.initialize()
    mcp_server = FastMCP("PBP Listen-Test")
    register_all(mcp_server, db, logging.getLogger("test"))
    werkzeug_katalog.sichtbarkeit_anwenden(mcp_server, False)
    alt_server = werkzeug_katalog._SERVER["mcp"]
    yield mcp_server, db
    werkzeug_katalog._SERVER["mcp"] = alt_server
    werkzeug_katalog._SITZUNGEN.clear()
    db.close()


class _Mitschrift:
    def __init__(self):
        self.geaendert = 0

    async def __call__(self, nachricht):
        if isinstance(nachricht, mcp.types.ServerNotification) and isinstance(
                nachricht.root, mcp.types.ToolListChangedNotification):
            self.geaendert += 1


async def _warten_auf(bedingung, s=3.0):
    for _ in range(int(s / 0.05)):
        if bedingung():
            return True
        await asyncio.sleep(0.05)
    return bedingung()


def test_der_server_kuendigt_listchanged_an(server):
    from fastmcp import Client
    mcp_server, _ = server

    async def _run():
        async with Client(mcp_server) as c:
            return c.initialize_result.capabilities.tools

    tools_cap = asyncio.run(_run())
    assert tools_cap is not None and tools_cap.listChanged is True


def test_werkzeug_expertenmodus_meldet_die_geaenderte_liste(server):
    from fastmcp import Client
    mcp_server, _ = server
    mit = _Mitschrift()

    async def _run():
        async with Client(mcp_server, message_handler=mit) as c:
            vorher = len(await c.list_tools())
            erg = await c.call_tool("expertenmodus_setzen", {"an": True})
            assert await _warten_auf(lambda: mit.geaendert >= 1)
            nachher = len(await c.list_tools())
            return vorher, nachher, erg.structured_content

    vorher, nachher, erg = asyncio.run(_run())
    assert nachher > vorher
    assert mit.geaendert >= 1
    erg = erg.get("result", erg)
    assert erg["gemeldet"] >= 1


def test_dashboard_schalter_wirkt_auf_den_server_und_meldet(server):
    """Der Dashboard-Weg: ein anderer Thread ruft `expertenmodus_setzen(db, an)` ohne MCP-Anfrage."""
    from fastmcp import Client

    from bewerbungs_assistent.services import werkzeug_katalog
    mcp_server, db = server
    werkzeug_katalog.server_anmelden(mcp_server)
    mit = _Mitschrift()

    async def _run():
        async with Client(mcp_server, message_handler=mit) as c:
            vorher = len(await c.list_tools())  # erste Nachricht: der Server lernt die Sitzung kennen
            ergebnis = {}
            t = threading.Thread(target=lambda: ergebnis.update(werkzeug_katalog.expertenmodus_setzen(db, True)))
            t.start()
            while t.is_alive():
                await asyncio.sleep(0.05)
            assert await _warten_auf(lambda: mit.geaendert >= 1)
            nachher = len(await c.list_tools())
            return vorher, nachher, ergebnis

    vorher, nachher, ergebnis = asyncio.run(_run())
    assert nachher > vorher, "der Dashboard-Schalter muss die Sichtbarkeit im laufenden Server umstellen"
    assert ergebnis["gemeldet"] == 1 and mit.geaendert >= 1
    assert db.get_setting("expertenmodus", False) is True


def test_ohne_angemeldeten_server_bleibt_es_bei_der_einstellung(server):
    """Laeuft das Dashboard allein (Desktop-Verknuepfung ohne Claude), gibt es nichts zu melden; gespeichert wird trotzdem."""
    from bewerbungs_assistent.services import werkzeug_katalog
    _, db = server
    werkzeug_katalog._SERVER["mcp"] = None
    erg = werkzeug_katalog.expertenmodus_setzen(db, True)
    assert erg["gemeldet"] is None
    assert db.get_setting("expertenmodus", False) is True
    assert "neu starten" in erg["wirkung"]


def test_ausgeblendetes_werkzeug_aufrufen_ergibt_einen_fehler(server):
    """Frage 5 aus #1454: was passiert, wenn die KI ein gerade ausgeblendetes Werkzeug aufruft."""
    from fastmcp import Client
    from fastmcp.exceptions import ToolError
    mcp_server, _ = server
    from bewerbungs_assistent.services import werkzeug_katalog
    ausgeblendet = sorted(werkzeug_katalog.WARTUNG)[0]

    async def _run():
        async with Client(mcp_server) as c:
            with pytest.raises(ToolError) as fehler:
                await c.call_tool(ausgeblendet, {})
            return str(fehler.value)

    text = asyncio.run(_run())
    assert ausgeblendet in text
