"""#1369: Suchbegriffe aus dem Profil ohne Claude.

Das Dashboard fragt DIESELBE Funktion wie das Werkzeug `keyword_vorschlaege` (eine Frage, eine Funktion), und
der Vorschlag setzt nichts: erst die Übernahme durch den Menschen schreibt die Suchkriterien.
Isoliert ueber `_fuehrung_lage.Umgebung` (BA_DATA_DIR, Assert auf den DB-Pfad); die lokale KI ist abgeschaltet,
damit kein Test den echten Ollama erreicht.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from _fuehrung_lage import Umgebung

WURZEL = Path(__file__).resolve().parent.parent
SRC = WURZEL / "src" / "bewerbungs_assistent"


@pytest.fixture
def u(monkeypatch):
    umg = Umgebung()
    monkeypatch.setattr(type(umg.db), "is_ki_feature_enabled", lambda self, *a, **k: False)
    yield umg
    umg.schliessen()


def _profil(u):
    u.profil_voll()                                    # Kenntnis "CAD" (tool)
    u.db.add_skill({"name": "FEM", "category": "fachlich", "level": 4})
    u.db.add_skill({"name": "Englisch", "category": "sprache", "level": 4})
    u.db.add_job_title("Konstrukteurin", source="manuell", confidence=1.0)


def test_dashboard_und_werkzeug_liefern_denselben_vorschlag(u):
    _profil(u)
    werkzeug = u.werkzeug("keyword_vorschlaege")["profil_vorschlaege"]
    seite = u.client.get("/api/suchbegriffe/profil-vorschlag").json()
    assert seite["status"] == "ok"
    assert seite["muss"] == werkzeug["muss"] == ["Konstrukteurin"]
    assert seite["plus"] == werkzeug["plus"]
    assert "FEM" in seite["plus"] and "CAD" in seite["plus"]
    assert "Englisch" not in seite["plus"], "Sprachen sind kein Suchbegriff"
    assert seite["hat_pflichtbegriffe"] is False


def test_der_vorschlag_setzt_nichts(u):
    _profil(u)
    vorher = u.db.get_search_criteria()
    u.client.get("/api/suchbegriffe/profil-vorschlag")
    assert u.db.get_search_criteria() == vorher
    assert u.fuehrung()["stage"] == "suchbegriffe"


def test_uebernommene_begriffe_kommen_nicht_noch_einmal(u):
    _profil(u)
    u.client.post("/api/search-criteria", json={"keywords_muss": ["FEM"], "keywords_plus": []})
    seite = u.client.get("/api/suchbegriffe/profil-vorschlag").json()
    assert "FEM" not in seite["plus"] and "FEM" not in seite["muss"]
    assert seite["hat_pflichtbegriffe"] is True


def test_ohne_profil_sagt_der_endpunkt_das(u):
    seite = u.client.get("/api/suchbegriffe/profil-vorschlag").json()
    assert seite["status"] == "kein_profil" and seite["muss"] == [] and seite["plus"] == []


def test_eine_funktion_fuer_beide_wege():
    """Waechter: Werkzeug und Endpunkt fragen `suchbegriff_vorschlag.aus_profil`; im Werkzeug steht keine zweite Fassung."""
    analyse = (SRC / "tools" / "analyse.py").read_text(encoding="utf-8")
    dash = (SRC / "dashboard.py").read_text(encoding="utf-8-sig")
    assert "_sv.aus_profil(db," in analyse
    assert "get_suggested_job_titles" not in analyse, "die Heuristik wohnt im Dienst, nicht im Werkzeug"
    rumpf = dash[dash.index("def api_suchbegriffe_profil_vorschlag"):]
    rumpf = rumpf[:rumpf.index("\n@app.")]
    assert "_sv.aus_profil(_db," in rumpf


def test_abgrenzung_zum_abgleich_steht_in_beiden_modulen():
    """8d: zwei aehnliche Namen, zwei Fragen — beide Module existieren, der neue nennt den alten."""
    vorschlag = (SRC / "services" / "suchbegriff_vorschlag.py").read_text(encoding="utf-8")
    assert (SRC / "services" / "suchbegriff_abgleich.py").exists()
    assert "suchbegriff_abgleich" in vorschlag
