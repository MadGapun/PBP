"""#1338: Werkzeuge und Routen geben keine Bewerbung oder Aufgabe eines anderen Profils heraus.

Zwei Profile in einer Wegwerf-Datenbank. Die Antwort für eine fremde Kennung ist dieselbe wie für eine unbekannte.
Dazu der Wächter: kein Aufruf von `get_application`/`get_task` ohne Profil in `tools/` und `dashboard.py`.
"""
from __future__ import annotations

import ast
import asyncio
import logging
import os
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "src" / "bewerbungs_assistent"


@pytest.fixture
def zwei(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent.database import Database
    d = Database(db_path=tmp_path / "test.db")
    d.initialize()
    assert str(tmp_path) in str(d.db_path), f"DB nicht isoliert: {d.db_path}"
    pa = d.create_profile("Profil Alpha")
    app_a = d.add_application({"title": "Lager", "company": "Beispiel AG", "status": "beworben"})
    task_a = d.add_task({"application_id": app_a, "titel": "Nachfassen"})
    task_frei_a = d.add_task({"titel": "Lebenslauf pflegen"})
    pb = d.create_profile("Profil Beta")  # Beta ist jetzt aktiv
    assert d.get_active_profile_id() == pb != pa
    import bewerbungs_assistent.dashboard as dash
    dash._db = d
    yield d, {"app": app_a, "task": task_a, "task_frei": task_frei_a}
    d.close()
    os.environ.pop("BA_DATA_DIR", None)


def _werkzeug(db, name, **args):
    from fastmcp import FastMCP
    from bewerbungs_assistent.tools import register_all
    mcp = FastMCP("t")
    register_all(mcp, db, logging.getLogger("t"))

    async def _run():
        tool = await mcp.get_tool(name)
        res = await tool.run(args)
        return res.structured_content if hasattr(res, "structured_content") else res
    erg = asyncio.run(_run())
    return erg["result"] if isinstance(erg, dict) and set(erg) == {"result"} else erg


def test_auflöser_kennt_nur_das_aktive_profil(zwei):
    db, k = zwei
    from bewerbungs_assistent.services import profilgrenze as pg
    assert pg.bewerbung_des_aktiven_profils(db, k["app"]) is None
    assert pg.aufgabe_des_aktiven_profils(db, k["task"]) is None
    assert pg.aufgabe_des_aktiven_profils(db, k["task_frei"]) is None
    assert db.get_application(k["app"]) is not None, "die Datenbank selbst kennt sie"
    pa = db.get_application(k["app"])["profile_id"]
    db.switch_profile(pa)
    assert pg.bewerbung_des_aktiven_profils(db, k["app"])["id"] == k["app"]
    assert pg.aufgabe_des_aktiven_profils(db, k["task"])["id"] == k["task"]


@pytest.mark.parametrize("name, args", [
    ("bewerbung_details", {}),
    ("bewerbung_bearbeiten", {"notes": "geändert"}),
    ("bewerbung_notiz", {"notiz": "fremd"}),
    ("bewerbung_status_aendern", {"neuer_status": "abgelehnt"}),
    ("bewerbung_loeschen", {"bestaetigung": True}),
    ("kosten_anzeigen", {}),
])
def test_werkzeuge_behandeln_fremde_bewerbung_wie_unbekannte(zwei, name, args):
    db, k = zwei
    vorher = db.get_application(k["app"])
    fremd = _werkzeug(db, name, bewerbung_id=k["app"], **args)
    unbekannt = _werkzeug(db, name, bewerbung_id="gibtsnicht", **args)
    assert isinstance(fremd, dict) and "nicht gefunden" in str(fremd.get("fehler", "")).lower(), fremd
    assert fremd == unbekannt or fremd.get("fehler") == "Bewerbung nicht gefunden.", (fremd, unbekannt)
    nachher = db.get_application(k["app"])
    assert nachher is not None, "nicht gelöscht"
    assert (nachher["status"], nachher.get("notes")) == (vorher["status"], vorher.get("notes"))
    assert len(nachher["events"]) == len(vorher["events"])


@pytest.mark.parametrize("name", ["todo_details", "todo_erledigen", "todo_hinfaellig", "todo_reaktivieren"])
def test_werkzeuge_behandeln_fremde_aufgabe_wie_unbekannte(zwei, name):
    db, k = zwei
    for tid in (k["task"], k["task_frei"]):
        fremd = _werkzeug(db, name, todo_id=tid)
        unbekannt = _werkzeug(db, name, todo_id="gibtsnicht")
        assert fremd == unbekannt == {"fehler": "Todo nicht gefunden."}
        assert db.get_task(tid)["status"] == "offen"


def test_todo_anlegen_an_fremder_bewerbung_wird_abgewiesen(zwei):
    db, k = zwei
    r = _werkzeug(db, "todo_anlegen", titel="X", bewerbung_id=k["app"])
    assert "nicht gefunden" in r["fehler"]
    assert len(db.list_tasks(application_id=k["app"], profile_id="")) == 1


def test_routen_behandeln_fremde_kennung_wie_unbekannte(zwei):
    db, k = zwei
    from fastapi.testclient import TestClient
    import bewerbungs_assistent.dashboard as dash
    c = TestClient(dash.app)
    for methode, pfad in [
        ("get", "/api/application/{a}/timeline"),
        ("put", "/api/applications/{a}"),
        ("get", "/api/applications/{a}/costs"),
        ("get", "/api/applications/{a}/jobs"),
        ("get", "/api/applications/{a}/tasks"),
        ("post", "/api/applications/{a}/adopt-position"),
    ]:
        r = getattr(c, methode)(pfad.format(a=k["app"]), **({"json": {"notes": "x"}} if methode in ("put", "post") else {}))
        assert r.status_code == 404 and r.json() == {"error": "Bewerbung nicht gefunden"}, (pfad, r.status_code, r.text)
    for methode, pfad in [("post", "/api/tasks/{t}/complete"), ("post", "/api/tasks/{t}/reopen"),
                          ("patch", "/api/tasks/{t}"), ("delete", "/api/tasks/{t}"),
                          ("post", "/api/tasks/{t}/hinfaellig")]:
        for tid in (k["task"], k["task_frei"]):
            kw = {"json": {"titel": "x"}} if methode == "patch" else {}
            r = getattr(c, methode)(pfad.format(t=tid), **kw)
            u = getattr(c, methode)(pfad.format(t="gibtsnicht"), **kw)
            assert r.status_code == u.status_code == 404 and r.json() == u.json(), (pfad, r.text, u.text)
    assert db.get_application(k["app"])["notes"] in (None, "")
    assert db.get_task(k["task"])["status"] == "offen"


def test_eigene_kennungen_laufen_weiter(zwei):
    db, k = zwei
    from fastapi.testclient import TestClient
    import bewerbungs_assistent.dashboard as dash
    eigene = db.add_application({"title": "Eigene", "company": "Beispiel GmbH", "status": "beworben"})
    tid = db.add_task({"application_id": eigene, "titel": "Eigene Aufgabe"})
    assert _werkzeug(db, "bewerbung_details", bewerbung_id=eigene).get("bewerbung_id_voll") == eigene
    assert _werkzeug(db, "todo_details", todo_id=tid).get("fehler") is None
    c = TestClient(dash.app)
    assert c.post(f"/api/tasks/{tid}/complete").status_code == 200
    # Literale Pfade (kein Kennungsteil) bleiben unberuehrt
    assert c.get("/api/applications").status_code == 200


def _aufrufe_ohne_profil(pfad: Path) -> list[str]:
    baum = ast.parse(pfad.read_text(encoding="utf-8-sig"))
    funde = []
    for n in ast.walk(baum):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr in ("get_application", "get_task")
                and not any(kw.arg == "profile_id" for kw in n.keywords)):
            funde.append(f"{pfad.name}:{n.lineno} {n.func.attr}")
    return funde


def test_waechter_kein_aufruf_ohne_profil_in_werkzeugen_und_routen():
    dateien = sorted((SRC / "tools").glob("*.py")) + [SRC / "dashboard.py"]
    assert len(dateien) > 10
    funde = [f for d in dateien for f in _aufrufe_ohne_profil(d)]
    assert not funde, ("Bewerbungen und Aufgaben in Werkzeugen und Routen nur über "
                       "services/profilgrenze.py lesen (#1338): " + ", ".join(funde))


def test_waechter_erkennt_einen_aufruf(tmp_path):
    probe = tmp_path / "probe.py"
    probe.write_text("def f(db):\n    return db.get_application('x')\n", encoding="utf-8")
    assert _aufrufe_ohne_profil(probe) == ["probe.py:2 get_application"]


def test_werkzeug_huelle_und_middleware_sind_eingehaengt():
    import inspect
    from bewerbungs_assistent import tools
    assert "_mit_profilgrenze(fn, name, self._db)" in inspect.getsource(tools._AnnotierendesMCP.tool)
    import bewerbungs_assistent.dashboard as dash
    assert any(m.cls.__name__ == "ProfilgrenzeMiddleware" for m in dash.app.user_middleware)
