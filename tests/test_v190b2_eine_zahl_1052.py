"""1.9.0-beta.2 — #1052 Nachpruefung der Abnahme vom 18.09.

Eine Stelle, ein Begriffs-Regler (zaehlt in die Punkte) und ein Rahmen-Regler
(zaehlt nicht): `stellen_anzeigen`, `firma_kontext` und die Vorschau von
`stellen_bulk_bewerten` nennen dieselbe Zahl; `min_score`/`max_score` nehmen
Kommazahlen an und filtern nach genau dieser Zahl. Der Fachdaumen rechnet aus
dem Fachwert, nicht aus dem Wert samt Rahmen.
Alle Firmen sind erfunden.
"""
import asyncio
import importlib
import os
import shutil
import tempfile

import pytest

TEXT = ("Wir suchen Unterstuetzung im Einkauf mit SAP MM und Disposition. "
        "Lieferantenmanagement, Verhandlung mit Lieferanten, Englisch. " * 6)


@pytest.fixture
def umgebung():
    tmpdir = tempfile.mkdtemp(prefix="pbp_1052b2_")
    os.environ["BA_DATA_DIR"] = tmpdir
    import bewerbungs_assistent.database as _db_mod
    importlib.reload(_db_mod)
    import bewerbungs_assistent.server as _srv_mod
    importlib.reload(_srv_mod)
    db = _srv_mod.db
    assert str(tmpdir) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    db.save_profile({"name": "Erika Musterfrau"})
    db.set_search_criteria("keywords_muss", ["einkauf", "sap mm", "disposition"])
    db.set_search_criteria("keywords_plus", ["englisch", "verhandlung"])
    from bewerbungs_assistent.job_scraper import fit_analyse
    from bewerbungs_assistent.services import scoring_kriterien
    db.save_jobs([{"hash": "zahl1052", "title": "Sachbearbeitung Einkauf",
                   "company": "Musterbetrieb GmbH", "url": "https://example.com/zahl1052",
                   "source": "manuell", "description": TEXT, "remote_level": "remote",
                   "location": "Hamburg", "score": 0}])
    voll = db.resolve_job_hash("zahl1052")
    frisch = fit_analyse(db.get_job(voll), scoring_kriterien.fuer_scoring(db))["total_score"]
    db.update_job(voll, {"score": frisch})
    db.set_scoring_config("keyword", "verhandlung", 2)   # zaehlt
    db.set_scoring_config("remote", "remote", 5)         # Rahmen, zaehlt nicht
    yield db, _srv_mod.mcp, frisch
    db.close()
    shutil.rmtree(tmpdir, ignore_errors=True)
    os.environ.pop("BA_DATA_DIR", None)


def _call(mcp, name, args=None):
    async def _run():
        tool = await mcp.get_tool(name)
        res = await tool.run(args or {})
        return getattr(res, "structured_content", res)
    erg = asyncio.run(_run())
    return erg.get("result", erg) if isinstance(erg, dict) and set(erg) == {"result"} else erg


def _zahlen(mcp):
    liste = _call(mcp, "stellen_anzeigen", {"ohne_schwelle": True})
    anzeigen = next(e for e in liste["stellen"] if str(e["hash"]).endswith("zahl1052"))
    firma = _call(mcp, "firma_kontext", {"firmenname": "Musterbetrieb GmbH"})
    stellen = firma.get("aktive_stellen") or []
    kontext = next(e for e in stellen if str(e["hash"]).endswith("zahl1052"))
    bulk = _call(mcp, "stellen_bulk_bewerten", {"bewertung": "passt_nicht", "gruende": ["sonstiges"],
                                                "firma": "Musterbetrieb", "dry_run": True})
    vorschau = next(e for e in bulk["vorschau"] if "zahl1052" in str(e["hash"]))
    return {"stellen_anzeigen": anzeigen["punkte"], "stellen_anzeigen.score": anzeigen["score"],
            "firma_kontext": kontext["score"], "stellen_bulk_bewerten": vorschau["score"]}


def test_drei_werkzeuge_eine_zahl(umgebung):
    db, mcp, frisch = umgebung
    werte = _zahlen(mcp)
    assert len(set(werte.values())) == 1, werte
    # Der Begriffs-Regler zaehlt - sonst prueft der Test nur den Rohwert gegen sich selbst.
    assert werte["stellen_anzeigen"] > frisch, (werte, frisch)


def test_grenze_mit_komma_filtert_nach_derselben_zahl(umgebung):
    db, mcp, _ = umgebung
    punkte = _zahlen(mcp)["stellen_anzeigen"]
    args = {"bewertung": "passt_nicht", "gruende": ["sonstiges"], "dry_run": True}
    knapp_drueber = _call(mcp, "stellen_bulk_bewerten", {**args, "max_score": punkte - 0.1})
    assert knapp_drueber["anzahl_treffer"] == 0, knapp_drueber
    genau = _call(mcp, "stellen_bulk_bewerten", {**args, "max_score": punkte + 0.1})
    assert genau["anzahl_treffer"] == 1, genau
    mindestens = _call(mcp, "stellen_bulk_bewerten", {**args, "min_score": punkte - 0.1})
    assert mindestens["anzahl_treffer"] == 1, mindestens


def test_ganze_grenze_bleibt_wie_bisher():
    from bewerbungs_assistent.services import stellen_filter as sf
    b = sf.bedingungen_lesen({"max_score": 7})
    assert b == {"max_score": 7} and isinstance(b["max_score"], int)
    assert sf.passt({"score": 7.5}, b)          # ganzzahliger Teil, wie bis v1.8.1
    b2 = sf.bedingungen_lesen({"max_score": "7,2"})
    assert b2["max_score"] == 7.2
    assert not sf.passt({"score": 7.5}, b2) and sf.passt({"score": 7.0}, b2)
    with pytest.raises(sf.UngueltigeBedingung):
        sf.bedingungen_lesen({"max_score": "sieben"})


def test_fachdaumen_rechnet_aus_dem_fachwert():
    """Die zwei Faelle aus dem Bericht vom 18.09.: der Daumen folgt dem Fachwert, nicht dem Wert samt Rahmen."""
    from bewerbungs_assistent.services import indikatoren
    ktx = {"schwellen": {"trennschwelle": 7.2, "oberes_viertel": 28.9}, "kriterien": {}}
    knapp_unter = indikatoren.fuer_stelle({"score": 20.5, "fach_score": 7, "description": TEXT}, ktx)["fach"]
    assert knapp_unter["richtung"] == "runter", knapp_unter
    assert knapp_unter["grund"].startswith("7 Punkte"), knapp_unter
    weit_weg = indikatoren.fuer_stelle({"score": 0, "fach_score": 28, "description": TEXT}, ktx)["fach"]
    assert weit_weg["richtung"] == "mittel", weit_weg
    assert weit_weg["grund"].startswith("28 Punkte"), weit_weg
