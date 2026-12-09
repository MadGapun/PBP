"""#1379: importierte Faehigkeiten tragen eine Platzhalter-Stufe — PBP sagt das.

* Neue Spalte `skills.eingeschaetzt` (additiv, Safety-Net in `initialize`):
  0 = Stufe aus Import, 1 = vom Menschen, NULL = Altbestand (gilt wie bisher).
* Ein Import (Quelle „extraktion“) legt 0 an; eine Eingabe mit Stufe 1.
  Wer die Stufe aendert (Werkzeug, Dashboard), hat sie eingeschaetzt.
* `skill_stand` (die eine Funktion fuer den Stand) behandelt 0 als unbekannt:
  keine Stufe, kein Experte, `stand` sagt es.
* Fit-Analyse nennt die offenen Stufen, die Lebenslauf-Bewertung zaehlt sie
  nicht als dokumentiert und empfiehlt das Einschaetzen.
* Die Profilseite zeigt die Zahl und markiert die Karte.
"""
from __future__ import annotations

import asyncio
import importlib
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
FRONTEND = REPO / "frontend" / "src"


@pytest.fixture()
def db(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent.database import Database
    d = Database(db_path=tmp_path / "pbp.db")
    d.initialize()
    assert str(tmp_path) in str(d.db_path), f"DB nicht isoliert: {d.db_path}"
    d.save_profile({"name": "Beispiel Person"})
    yield d
    d.close()
    os.environ.pop("BA_DATA_DIR", None)


def _wert(db, sid):
    return db.connect().execute("SELECT eingeschaetzt FROM skills WHERE id=?", (sid,)).fetchone()[0]


def test_import_ist_offen_eingabe_ist_eingeschaetzt(db):
    imp = db.add_skill({"name": "Produktionsplanung", "level": 3})          # Quelle extraktion
    ein = db.add_skill_mit_befund({"name": "SAP PP", "level": 4}, quelle="eingabe")[0]
    ohne = db.add_skill_mit_befund({"name": "Kanban"}, quelle="eingabe")[0]
    assert _wert(db, imp) == 0
    assert _wert(db, ein) == 1
    assert _wert(db, ohne) == 0, "ohne Stufe ist nichts eingeschaetzt"


def test_stufe_setzen_macht_eingeschaetzt(db):
    sid = db.add_skill({"name": "Produktionsplanung", "level": 3})
    assert db.update_skill(sid, {"name": "Produktionsplanung"})
    assert _wert(db, sid) == 0, "ein Namenswechsel ist keine Einschaetzung"
    assert db.update_skill(sid, {"level": 4})
    assert _wert(db, sid) == 1


def test_profil_import_aus_sicherung_behaelt_den_stand(db):
    from bewerbungs_assistent.services.profile_service import ist_eingeschaetzt
    assert ist_eingeschaetzt({"eingeschaetzt": None}) is True     # Altbestand
    assert ist_eingeschaetzt({}) is True
    assert ist_eingeschaetzt({"eingeschaetzt": 0}) is False
    sid = db.add_skill({"name": "Altbestand", "level": 3, "eingeschaetzt": None})
    assert _wert(db, sid) is None


def test_safety_net_zieht_die_spalte_nach(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent.database import Database
    d = Database(db_path=tmp_path / "alt.db")
    d.initialize()
    assert str(tmp_path) in str(d.db_path)
    d.close()
    # eine Datenbank ohne die Spalte (Stand bis 1.8): Spalte entfernen und neu oeffnen
    con = sqlite3.connect(tmp_path / "alt.db")
    con.execute("ALTER TABLE skills DROP COLUMN eingeschaetzt")
    con.commit()
    con.close()
    d = Database(db_path=tmp_path / "alt.db")
    d.initialize()
    d.initialize()   # idempotent
    spalten = {r["name"] for r in d.connect().execute("PRAGMA table_info(skills)").fetchall()}
    assert "eingeschaetzt" in spalten
    d.close()
    os.environ.pop("BA_DATA_DIR", None)


def test_skill_stand_behandelt_offen_als_unbekannt():
    from bewerbungs_assistent.services.profile_service import STUFE_OFFEN, skill_stand, stufe_heute
    offen = {"name": "SAP PP", "level": 5, "eingeschaetzt": 0}
    st = skill_stand(offen)
    assert st["level_aktuell"] is None and st["level_spitze"] is None
    assert st["eingeschaetzt"] is False and st["stand"] == STUFE_OFFEN
    assert stufe_heute(offen) == 0, "eine Import-Stufe 5 ist kein Experte"
    # Gegenprobe: eingeschaetzt und Altbestand rechnen wie bisher
    assert stufe_heute({"level": 5, "eingeschaetzt": 1}) == 5
    assert stufe_heute({"level": 5}) == 5
    assert skill_stand({"level": 4})["eingeschaetzt"] is True


def test_lebenslauf_bewertung_zaehlt_offene_nicht():
    from bewerbungs_assistent.export import _score_ats
    import inspect
    quelle = inspect.getsource(_score_ats)
    assert "offene_einschaetzungen(skills)" in quelle
    assert "noch keine eigene" in quelle


@pytest.fixture()
def server():
    tmpdir = tempfile.mkdtemp(prefix="pbp_1379_")
    os.environ["BA_DATA_DIR"] = tmpdir
    import bewerbungs_assistent.database as _db_mod
    importlib.reload(_db_mod)
    import bewerbungs_assistent.server as _srv_mod
    importlib.reload(_srv_mod)
    d = _srv_mod.db
    assert str(tmpdir) in str(d.db_path), f"DB nicht isoliert: {d.db_path}"
    yield d, _srv_mod.mcp
    d.close()
    shutil.rmtree(tmpdir, ignore_errors=True)
    os.environ.pop("BA_DATA_DIR", None)


def _call(mcp, name, args=None):
    async def _run():
        tool = await mcp.get_tool(name)
        res = await tool.run(args or {})
        return getattr(res, "structured_content", res)
    erg = asyncio.run(_run())
    return erg["result"] if isinstance(erg, dict) and set(erg) == {"result"} else erg


def test_fit_analyse_nennt_offene_stufen(server):
    d, mcp = server
    d.save_profile({"name": "Beispiel Person"})
    d.add_skill({"name": "SAP PP", "level": 3})                                   # Import
    d.add_skill_mit_befund({"name": "Kanban", "level": 4}, quelle="eingabe")
    d.save_jobs([{"hash": "f1379", "title": "Produktionsplaner", "company": "Beispielwerk AG",
                  "url": "https://example.com/f", "source": "manuell", "score": 1,
                  "description": "Planung mit SAP PP und Kanban in der Fertigung."}])
    erg = _call(mcp, "fit_analyse", {"job_hash": "f1379"})
    assert erg["stufen_offen"]["anzahl"] == 1
    assert erg["stufen_offen"]["in_dieser_anzeige"] == ["SAP PP"]
    # Gegenprobe: alles eingeschaetzt -> kein Feld
    sid = d.find_skill("SAP PP")["id"]
    d.update_skill(sid, {"level": 3})
    assert "stufen_offen" not in _call(mcp, "fit_analyse", {"job_hash": "f1379"})


def test_dashboard_aenderung_ist_einschaetzung(db, monkeypatch):
    from fastapi.testclient import TestClient
    import bewerbungs_assistent.dashboard as dash
    monkeypatch.setattr(dash, "_db", db)
    tc = TestClient(dash.app)
    sid = db.add_skill({"name": "Produktionsplanung", "level": 3})
    skill = db.find_skill("Produktionsplanung")
    # die Karte schickt den ganzen Skill zurueck, samt eingeschaetzt=0
    r = tc.put(f"/api/skill/{sid}", json={**skill, "level": 4})
    assert r.status_code == 200
    assert _wert(db, sid) == 1
    sid2 = db.add_skill({"name": "Disposition", "level": 3})
    assert tc.put(f"/api/skill/{sid2}", json={"eingeschaetzt": 1}).status_code == 200   # „Stufe stimmt“
    assert _wert(db, sid2) == 1
    profil = tc.get("/api/profile").json()
    assert any("eingeschaetzt" in s for s in profil.get("skills", []))


def test_profilseite_zeigt_zahl_und_marke():
    seite = (FRONTEND / "pages" / "ProfilePage.jsx").read_text(encoding="utf-8-sig")
    assert "<OffeneEinschaetzungenHinweis skills={profile.skills} />" in seite
    assert "<StufeOffenMarke skill={item}" in seite
    komp = (FRONTEND / "components" / "SkillEinschaetzung.jsx").read_text(encoding="utf-8-sig")
    assert "skill?.eingeschaetzt === 0" in komp
    assert "noch keine eigene Einschätzung" in komp
