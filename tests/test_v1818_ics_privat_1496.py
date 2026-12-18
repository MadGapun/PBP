"""v1.8.18 (#1496): private Termine stehen nicht mehr ungefragt im ICS-Export.

Bis 1.8.17 exportierten Kalender-Download und `termine_ics_exportieren` jeden
geplanten Termin, private mit ihrem Originaltitel. Eine Kalenderdatei wird
weitergegeben (Partner, Arbeitskalender) — privat heisst: nur auf Wunsch,
und dann neutral.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

import pytest
from fastmcp import FastMCP


def _call(mcp, name, args=None):
    async def _run():
        tool = await mcp.get_tool(name)
        res = await tool.run(args or {})
        return getattr(res, "structured_content", res)
    erg = asyncio.run(_run())
    return erg["result"] if isinstance(erg, dict) and set(erg) == {"result"} else erg


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("BA_DATA_DIR", str(tmp_path))
    import importlib
    from bewerbungs_assistent import database
    importlib.reload(database)
    d = database.Database()
    d.initialize()
    assert str(tmp_path) in str(d.db_path), f"DB nicht isoliert: {d.db_path}"
    d.save_profile({"name": "Test Person", "email": "test@example.com"})
    tag = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%d")
    app_id = d.add_application({"title": "Testrolle", "company": "Beispiel GmbH", "status": "beworben"})
    d.add_meeting({"application_id": app_id, "title": "Vorstellungsgespräch",
                   "meeting_date": f"{tag}T10:00", "status": "geplant"})
    d.add_meeting({"application_id": None, "title": "Arzt Dr. Beispiel",
                   "meeting_date": f"{tag}T08:00", "location": "Praxis Musterstrasse",
                   "notes": "Befund mitnehmen", "status": "geplant", "is_private": True})
    yield d
    d.close()


def test_vorgabe_ohne_privat(db):
    from bewerbungs_assistent.services.ics_service import build_meetings_ics
    inhalt, anzahl = build_meetings_ics(db)
    assert anzahl == 1
    assert "Vorstellungsgespr" in inhalt
    assert "Arzt" not in inhalt and "Musterstrasse" not in inhalt and "Privat" not in inhalt


def test_auf_wunsch_neutral(db):
    from bewerbungs_assistent.services.ics_service import build_meetings_ics
    inhalt, anzahl = build_meetings_ics(db, privat_einschliessen=True)
    assert anzahl == 2
    assert "SUMMARY:Privat" in inhalt
    assert "Arzt" not in inhalt and "Musterstrasse" not in inhalt and "Befund" not in inhalt


def test_auf_wunsch_mit_titel(db):
    from bewerbungs_assistent.services.ics_service import build_meetings_ics
    inhalt, _ = build_meetings_ics(db, privat_einschliessen=True, privat_neutral=False)
    assert "Arzt Dr. Beispiel" in inhalt


def test_werkzeug_und_download(db):
    from bewerbungs_assistent.tools import register_all
    mcp = FastMCP("t1818")
    register_all(mcp, db, logging.getLogger("test.1818"))
    assert _call(mcp, "termine_ics_exportieren", {})["termine"] == 1
    assert _call(mcp, "termine_ics_exportieren", {"privat_einschliessen": True})["termine"] == 2
    from fastapi.testclient import TestClient
    from bewerbungs_assistent import dashboard
    dashboard._db = db
    c = TestClient(dashboard.app)
    assert "SUMMARY:Privat" not in c.get("/api/meetings/export.ics").text
    assert "SUMMARY:Privat" in c.get("/api/meetings/export.ics?privat=1").text
    assert "Arzt Dr. Beispiel" in c.get("/api/meetings/export.ics?privat=1&neutral=0").text
