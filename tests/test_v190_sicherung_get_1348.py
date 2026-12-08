"""#1348: lesende Adressen verdrängen die Schutzsicherung nicht mehr.

1. Sicherungen vor einem Eingriff (vor Update, vor Leeren, vor Zusammenführen, vor Wiederherstellen) haben in der
   Aufbewahrung eine eigene Grenze; manuelle Sicherungen verdrängen sie nicht.
2. GET-Adressen, die etwas anlegen, lehnen eine fremde Herkunft ab (Sec-Fetch-Site, Origin, Referer).
3. Wächter: jede GET-Route in dashboard.py, die schreibt, steht in `GET_MIT_NEBENWIRKUNG`.
"""
from __future__ import annotations

import ast
import os
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest

DASHBOARD = Path(__file__).resolve().parent.parent / "src" / "bewerbungs_assistent" / "dashboard.py"


@pytest.fixture
def db(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent.database import Database
    d = Database(db_path=tmp_path / "pbp.db")
    d.initialize()
    assert str(tmp_path) in str(d.db_path), f"DB nicht isoliert: {d.db_path}"
    d.save_profile({"name": "Sicherung"})
    import bewerbungs_assistent.dashboard as dash
    dash._db = d
    yield d
    for t in threading.enumerate():
        if t.name.startswith("pbp-sicherung"):
            t.join(timeout=10)
    try:
        d.close()
    except Exception:
        pass
    os.environ.pop("BA_DATA_DIR", None)


def _client():
    import bewerbungs_assistent.dashboard as dash
    from fastapi.testclient import TestClient
    return TestClient(dash.app)


# ── 1. Aufbewahrung ──────────────────────────────────────────────────

def test_manuelle_sicherungen_verdraengen_keine_schutzsicherung(db):
    from bewerbungs_assistent.services import sicherung
    jetzt = datetime(2026, 12, 8, 9, 0, 0)
    sicherung.sichern(db, "vor_update", mit_dokumenten=False, jetzt=jetzt)
    sicherung.sichern(db, "vor_leeren", mit_dokumenten=False, jetzt=jetzt + timedelta(minutes=1))
    for i in range(12):
        sicherung.sichern(db, "manuell", mit_dokumenten=False, jetzt=jetzt + timedelta(minutes=10 + i))
    anlaesse = [e["anlass"] for e in sicherung.liste(db)]
    assert "vor_update" in anlaesse and "vor_leeren" in anlaesse
    assert anlaesse.count("manuell") == sicherung.EREIGNISSE_JE_TAG


def test_schutzsicherungen_haben_ihre_eigene_grenze(db):
    from bewerbungs_assistent.services import sicherung
    jetzt = datetime(2026, 12, 8, 9, 0, 0)
    for i in range(8):
        sicherung.sichern(db, "vor_leeren", mit_dokumenten=False, jetzt=jetzt + timedelta(minutes=i))
    assert len(sicherung.liste(db)) == sicherung.EREIGNISSE_JE_TAG


# ── 2. Herkunft lesender Aufrufe mit Nebenwirkung ────────────────────

def test_pruefen_lehnt_fremde_herkunft_bei_get_mit_nebenwirkung_ab():
    from bewerbungs_assistent.services import lokaler_zugriff as lz
    h = "localhost:8250"
    assert lz.pruefen("GET", "/api/backup", h, None, "cross-site")[0] is False
    assert lz.pruefen("GET", "/api/backup", h, None, "same-site")[0] is False, "anderer Port auf localhost"
    assert lz.pruefen("GET", "/api/profile/export", h, "http://evil.example")[0] is False
    assert lz.pruefen("GET", "/api/cv/export/pdf", h, None, None, "http://evil.example/seite")[0] is False
    # die eigene Seite, die Adresszeile und Werkzeuge ohne Browser
    assert lz.pruefen("GET", "/api/backup", h, None, "same-origin", f"http://{h}/#einstellungen")[0]
    assert lz.pruefen("GET", "/api/backup", h, None, "none")[0]
    assert lz.pruefen("GET", "/api/backup", h, None)[0]
    # andere lesende Adressen bleiben offen
    assert lz.pruefen("GET", "/api/status", h, None, "cross-site")[0]
    assert lz.pruefen("GET", "/api/cv/export", h, None, "cross-site")[0], "Muster mit {fmt} braucht einen Pfadteil"


def test_erlaubte_herkunft_aus_der_umgebung_gilt_auch_fuer_get(monkeypatch):
    from bewerbungs_assistent.services import lokaler_zugriff as lz
    monkeypatch.setenv("BA_ERLAUBTE_HERKUENFTE", "http://localhost:5173")
    assert lz.pruefen("GET", "/api/backup", "localhost:8250", None, "same-site", "http://localhost:5173/")[0]


def test_fremde_seite_kann_die_schutzsicherung_nicht_verdraengen(db):
    from bewerbungs_assistent.services import sicherung
    sicherung.sichern(db, "vor_update", mit_dokumenten=False, jetzt=datetime.now() - timedelta(minutes=5))
    c = _client()
    for _ in range(8):
        r = c.get("/api/backup", headers={"Sec-Fetch-Site": "cross-site"})
        assert r.status_code == 403
        r = c.get("/api/profile/export", headers={"Referer": "http://evil.example/bild"})
        assert r.status_code == 403
    alle = sicherung.liste(db)
    assert [e["anlass"] for e in alle] == ["vor_update"], "keine neue Sicherung, die Schutzsicherung bleibt"
    # die eigene Seite darf weiter sichern
    assert c.get("/api/backup", headers={"Sec-Fetch-Site": "same-origin"}).status_code == 200


# ── 3. Wächter: keine GET-Route schreibt ohne Herkunftsprüfung ───────

_SCHREIBT = ("write_text", "write_bytes", "sichern", "freier_pfad", "ausgabe_ordner", "export_erstellen", "im_hintergrund")


def _schreibende_get_routen() -> dict:
    baum = ast.parse(DASHBOARD.read_text(encoding="utf-8-sig"))
    erg = {}
    for knoten in baum.body:
        if not isinstance(knoten, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for d in knoten.decorator_list:
            if isinstance(d, ast.Call) and getattr(d.func, "attr", "") == "get" and d.args:
                # auch weitergereichte Funktionen (run_in_threadpool(sicherung.sichern, ...))
                aufrufe = {k.attr if isinstance(k, ast.Attribute) else k.id
                           for k in ast.walk(knoten) if isinstance(k, (ast.Attribute, ast.Name))}
                treffer = sorted(a for a in aufrufe if a in _SCHREIBT)
                if treffer:
                    erg[d.args[0].value] = treffer
    return erg


def test_waechter_jede_schreibende_get_route_prueft_die_herkunft():
    from bewerbungs_assistent.services import lokaler_zugriff as lz
    routen = _schreibende_get_routen()
    assert "/api/backup" in routen and "/api/profile/export" in routen, "der Wächter findet die bekannten Fälle"
    fehlend = [p for p in routen if p not in lz.GET_MIT_NEBENWIRKUNG]
    assert not fehlend, f"GET-Routen schreiben ohne Herkunftsprüfung: {fehlend} — in GET_MIT_NEBENWIRKUNG aufnehmen"
