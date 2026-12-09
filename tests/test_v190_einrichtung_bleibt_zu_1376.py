"""#1376 (Rest, Entscheidung 09.12.2026): der Einrichtungsdialog bleibt zu.

Bis 1.9.0-beta.1 setzte jeder Fortschritt aus dem Gespraech mit Claude
(`erfassung_fortschritt_speichern`, `kennlerngespraech_abschliessen`) die
Merker "abgeschlossen" und "geschlossen" zurueck - der Dialog, den der Mensch
durchlaufen und zugemacht hatte, stand beim naechsten Neuladen wieder da
(Praxis-Fall 11.11.2026: Profil zu 88 % gefuellt, Dialog bei jedem Laden).

Wer ihn wieder braucht, findet ihn in der Hilfe (Statisch geprueft unten,
im Browser in test_1376_onboarding_schritt_browser.py).
"""
from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

import pytest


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


def _werkzeug(db, name, args):
    from fastmcp import FastMCP
    from bewerbungs_assistent.tools import register_all
    mcp = FastMCP("PBP #1376")
    register_all(mcp, db, logging.getLogger("test.1376"))

    async def lauf():
        t = await mcp.get_tool(name)
        return (await t.run(args)).structured_content
    return asyncio.run(lauf())


@pytest.fixture
def pid(db):
    _werkzeug(db, "profil_erstellen", {"name": "Musterfrau", "email": "m@example.com",
                                       "stellentyp": "festanstellung"})
    return db.get_active_profile_id()


def _merker(db, pid):
    return {k: db.get_user_preference(f"profile_onboarding_{k}_{pid}")
            for k in ("started", "completed", "dismissed")}


@pytest.mark.parametrize("zustand", ["completed", "dismissed"])
@pytest.mark.parametrize("aufruf", [
    ("erfassung_fortschritt_speichern", {"bereich": "kompetenzen", "abgeschlossen": True}),
    ("kennlerngespraech_abschliessen", {}),
])
def test_claudes_fortschritt_oeffnet_den_dialog_nicht_wieder(db, pid, zustand, aufruf):
    db.set_user_preference(f"profile_onboarding_started_{pid}", True)
    db.set_user_preference(f"profile_onboarding_{zustand}_{pid}", True)
    name, args = aufruf
    _werkzeug(db, name, args)
    assert _merker(db, pid)[zustand] is True, (
        f"{name} hat den vom Menschen gesetzten Zustand '{zustand}' zurueckgesetzt.")


def test_ohne_zustand_startet_der_fortschritt_die_einrichtung_wie_bisher(db, pid):
    """Gegenrichtung: ein Profil ohne Merker bekommt den Dialog weiterhin angeboten."""
    _werkzeug(db, "erfassung_fortschritt_speichern", {"bereich": "kompetenzen", "abgeschlossen": True})
    m = _merker(db, pid)
    assert m["started"] is True
    assert not m["completed"] and not m["dismissed"]


def test_hilfe_bietet_die_einrichtung_wieder_an():
    """Der Weg zurueck: ein Eintrag im Hilfe-Dialog, der den Dialog oeffnet - auch nach Abschluss."""
    src = Path(__file__).resolve().parent.parent / "frontend" / "src"
    hilfe = (src / "components" / "HilfeInhalt.jsx").read_text(encoding="utf-8")
    app = (src / "App.jsx").read_text(encoding="utf-8")
    assert "data-hilfe-einrichtung" in hilfe
    assert "onEinrichtung=" in app
    sichtbar = app[app.index("const showProfileOnboarding"):]
    sichtbar = sichtbar[:sichtbar.index(";")]
    assert "completed" not in sichtbar, (
        "Nach dem Abschluss liesse sich der Dialog ueber die Hilfe nicht mehr oeffnen.")
