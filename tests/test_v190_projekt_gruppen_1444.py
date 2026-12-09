"""#1444 Wunsch 3: dasselbe Projekt nur zwischen STELLEN (ohne Bewerbung) - als Gruppe an jeder Fassung.

Dieselbe Regel wie der Bewerbungs-Abgleich (`find_projekt_wiedergaenger`, hier mit ``alle=True``): vier
Vermittler schreiben ein Projekt umformuliert aus; jede Fassung nennt die drei anderen. Andere Rollen und
andere Projekte desselben Vermittlers bilden keine Gruppe. Nichts wird zusammengefuehrt oder aussortiert.
Texte und Firmen sind erfunden (`tests/projekt_texte_1444.py`). Datenbank isoliert.
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

import test_mcp_registry as reg
from bewerbungs_assistent import duplicate_detection as dd
from bewerbungs_assistent.services import projekt_gruppen as pg

from projekt_texte_1444 import ANDERE_ROLLEN, GLEICHER_VERMITTLER_ANDERES_PROJEKT, PROJEKT_KOPIEN
from test_v190_projekt_wiedergaenger_1444 import FIRMA, TITEL

ROOT = Path(__file__).resolve().parents[1]
ALLE = {**PROJEKT_KOPIEN, **ANDERE_ROLLEN, **GLEICHER_VERMITTLER_ANDERES_PROJEKT}


def _stellen(namen=ALLE):
    return [{"hash": f"{i:012x}", "title": TITEL[n], "company": FIRMA[n], "description": ALLE[n],
             "remote_level": "remote" if n == "vermittler_a" else "hybrid", "url": f"https://beispiel.example/{i}",
             "_name": n} for i, n in enumerate(namen, start=1)]


def test_jede_fassung_nennt_die_anderen_und_sonst_niemand():
    stellen = _stellen()
    assert pg.anreichern(None, stellen, kandidaten=[dict(s) for s in stellen]) == len(PROJEKT_KOPIEN)
    nach_name = {s["_name"]: s for s in stellen}
    for name in PROJEKT_KOPIEN:
        gruppe = nach_name[name]["projekt_gruppe"]
        assert gruppe["anzahl"] == len(PROJEKT_KOPIEN)
        andere = {s["hash"] for s in gruppe["stellen"]}
        erwartet = {nach_name[n]["hash"] for n in PROJEKT_KOPIEN if n != name}
        assert andere == erwartet, name
        assert "Dasselbe Projekt?" in gruppe["text"] and "weitere Stellen" in gruppe["text"]
    for name in list(ANDERE_ROLLEN) + list(GLEICHER_VERMITTLER_ANDERES_PROJEKT):
        assert "projekt_gruppe" not in nach_name[name], name


def test_alle_ist_dieselbe_regel_wie_der_beste_treffer():
    stellen = _stellen(PROJEKT_KOPIEN)
    neu = stellen[0]
    alle = dd.find_projekt_wiedergaenger(neu["company"], neu["description"], stellen[1:], alle=True)
    best = dd.find_projekt_wiedergaenger(neu["company"], neu["description"], stellen[1:])
    assert alle and alle[0]["kandidat"] is best["kandidat"] and alle[0]["aehnlichkeit"] == best["aehnlichkeit"]
    # die Stelle selbst ist nie ihr eigener Treffer, auch in einer vorbereiteten Liste
    index = dd.projekt_vorbereiten(stellen)
    treffer = dd.find_projekt_wiedergaenger(neu["company"], neu["description"], stellen, own_hash=neu["hash"],
                                            vorbereitet=index, alle=True)
    assert neu["hash"] not in {t["kandidat"]["hash"] for t in treffer}


def test_gegenprobe_ohne_alle_keine_gruppe(monkeypatch):
    """Die Gruppe haengt an der Projekt-Regel: ist sie aus, entsteht keine Gruppe."""
    monkeypatch.setattr(dd, "PROJEKT_SCHWELLE", 2.0)
    monkeypatch.setattr(dd, "PROJEKT_SCHWELLE_ECKDATEN", 2.0)
    stellen = _stellen()
    assert pg.anreichern(None, stellen, kandidaten=[dict(s) for s in stellen]) == 0


def test_eine_einzelne_fassung_hat_keine_gruppe():
    assert pg.gruppen_text([{"firma": "Vermittler Ost"}]).startswith("Dasselbe Projekt? Auch eine weitere Stelle")


# ── Durchstich: Datenbank, Werkzeug, Dashboard ─────────────────────────────────────────────────────────────────────

@pytest.fixture
def umgebung(tmp_path):
    mcp, db = reg._build_test_server(tmp_path)
    assert str(tmp_path) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    db.save_profile({"name": "Erika Musterfrau"})
    db.save_jobs([{k: v for k, v in s.items() if k != "_name"} | {"source": "manuell"}
                  for s in _stellen(list(PROJEKT_KOPIEN)[:2] + ["sap_mm"])])
    yield mcp, db
    db.close()


def _call(mcp, name, args=None):
    async def _run():
        tool = await mcp.get_tool(name)
        res = await tool.run(args or {})
        return res.structured_content if hasattr(res, "structured_content") else res
    erg = asyncio.run(_run())
    return erg["result"] if isinstance(erg, dict) and set(erg) == {"result"} else erg


def test_stellen_anzeigen_traegt_die_gruppe(umgebung):
    mcp, db = umgebung
    erg = _call(mcp, "stellen_anzeigen", {"pro_seite": 50})
    stellen = {s["hash"]: s for s in erg["stellen"]}
    a, b, mm = "000000000001", "000000000002", "000000000003"  # vermittler_a, vermittler_b, sap_mm
    assert [x["hash"] for x in stellen[a]["projekt_gruppe"]["stellen"]] == [b]
    assert [x["hash"] for x in stellen[b]["projekt_gruppe"]["stellen"]] == [a]
    assert stellen[b]["projekt_gruppe"]["stellen"][0]["remote_level"] == "remote", "Bedingungen zum Vergleich"
    assert "projekt_gruppe" not in stellen[mm], "anderes Projekt desselben Vermittlers"
    # nichts zusammengefuehrt, nichts aussortiert
    assert len(erg["stellen"]) == 3


def test_die_karte_zeigt_die_gruppe_mit_sprung():
    quelle = (ROOT / "frontend" / "src" / "pages" / "JobsPage.jsx").read_text(encoding="utf-8-sig")
    assert quelle.count("<ProjektGruppeHinweis job=") == 2, "Karte und Detail"
    assert "onOeffnen={() => openDetailDialog(job)}" in quelle, "auf der Karte ein Abzeichen, das die Details oeffnet"
    teil = quelle[quelle.index("function ProjektGruppeHinweis"):quelle.index("function SchonBeworbenHinweis")]
    assert 'navigateTo("stellen", { focus: "job", jobHash: s.hash })' in teil


def test_dashboard_liste_reichert_an():
    quelle = (ROOT / "src" / "bewerbungs_assistent" / "dashboard.py").read_text(encoding="utf-8")
    i = quelle.index("_bh.anreichern(_db, antwort[\"jobs\"])")
    assert "_pgr.anreichern(_db, antwort[\"jobs\"])" in quelle[i:i + 400]


# ── Messtest (CLAUDE.md 8f): 2000 aktive Stellen, eine Seite mit 50 ──────────────────────────────────────────────────

def test_messung_seite_mit_grossem_bestand(tmp_path):
    import random
    import string
    import time
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent.database import Database
    db = Database(db_path=tmp_path / "gross.db")
    db.initialize()
    assert str(tmp_path) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    try:
        db.save_profile({"name": "Erika Musterfrau"})
        rnd = random.Random(1444)
        vok = ["".join(rnd.choices(string.ascii_lowercase, k=rnd.randint(5, 12))) for _ in range(20000)]
        db.save_jobs([{"hash": f"{i:012x}", "title": f"Stelle {i}", "company": f"Beispiel Firma {i % 300}",
                       "url": f"https://beispiel.example/{i}", "source": "manuell",
                       "description": " ".join(rnd.sample(vok, 200))} for i in range(2000)])
        seite = [{"hash": f"{i:012x}", "company": f"Beispiel Firma {i % 300}"} for i in range(50)]
        pg._VORRAT.clear()
        t0 = time.perf_counter()
        pg.anreichern(db, [dict(s) for s in seite])
        kalt = time.perf_counter() - t0
        t0 = time.perf_counter()
        pg.anreichern(db, [dict(s) for s in seite])
        warm = time.perf_counter() - t0
        print(f"projekt_gruppen: kalt {kalt:.2f} s, warm {warm:.2f} s")
        # gemessen 09.12.2026 (Entwicklungsrechner): kalt ~1,5 s, warm ~0,2 s; die Grenze laesst CI-Luft
        assert warm < 1.5, warm
        assert kalt < 8.0, kalt
    finally:
        db.close()
        os.environ.pop("BA_DATA_DIR", None)
