"""#1419: Befunde aus dem Dreh von Videofolge 9 (B1-B5), je ein Test."""
import asyncio
import importlib
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "docs" / "screenshots"))
sys.path.insert(0, str(ROOT / "scripts"))


# ── B1 / B2: Uebungsgespraech und Gehaltsverhandlung ohne Stelle und Firma ──

@pytest.mark.parametrize("bauer", ["build_interview_simulation_prompt", "build_gehaltsverhandlung_prompt"])
def test_b1_ohne_stelle_und_firma_keine_leeren_felder(bauer):
    from bewerbungs_assistent import prompts
    text = getattr(prompts, bauer)(None)
    assert "firmen_recherche('')" not in text
    assert "Stelle: \n" not in text and "Firma: \n" not in text and not text.rstrip().endswith("Firma:")
    assert "ZUERST KLÄREN" in text
    assert "status_filter='interview'" in text and "status_filter='zweitgespraech'" in text


@pytest.mark.parametrize("bauer", ["build_interview_simulation_prompt", "build_gehaltsverhandlung_prompt"])
def test_b1_mit_stelle_und_firma_stehen_beide_da(bauer):
    from bewerbungs_assistent import prompts
    text = getattr(prompts, bauer)(None, stelle="Sachbearbeitung Einkauf", firma="Musterbetrieb GmbH")
    assert "Stelle: Sachbearbeitung Einkauf" in text
    assert "Firma: Musterbetrieb GmbH" in text
    assert "firmen_recherche('Musterbetrieb GmbH')" in text
    assert "ZUERST KLÄREN" not in text


def test_b1_nur_stelle_ohne_firma_ruft_keine_leere_recherche():
    from bewerbungs_assistent import prompts
    text = prompts.build_interview_simulation_prompt(None, stelle="Lagerleitung")
    assert "Stelle: Lagerleitung" in text
    assert "Firma:" not in text
    assert "firmen_recherche('')" not in text


def test_b2_uebung_bietet_keinen_statuswechsel_an():
    from bewerbungs_assistent import prompts
    for text in (prompts.build_interview_simulation_prompt(None),
                 prompts.build_interview_simulation_prompt(None, "Lagerleitung", "Musterbetrieb GmbH")):
        assert "bewerbung_status_aendern" not in text
        assert "auf 'interview' setzen" not in text


def test_b1_b2_die_karten_im_dashboard_nutzen_denselben_text(tmp_path):
    """Die Karten im Schnellzugriff holen ihren Text aus der Prompt-Registry."""
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent import database as database_module
    importlib.reload(database_module)
    db = database_module.Database()
    db.initialize()
    assert str(tmp_path) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    try:
        from bewerbungs_assistent.tools.workflows import _prompt_registry
        reg = _prompt_registry(db)
        for name in ("interview_simulation", "gehaltsverhandlung"):
            text = reg[name]()
            assert "firmen_recherche('')" not in text, name
            assert "ZUERST KLÄREN" in text, name
    finally:
        db.close()


# ── B3: Umschrift in der Referenzart ──────────────────────────────────

def test_b3_geschaeftspartner_mit_umlaut_schluessel_bleibt():
    from bewerbungs_assistent.services import referenzen as ref
    assert ref.ARTEN["geschaeftspartner"] == "Geschäftspartner"
    assert ref.art_normalisieren("Geschäftspartner") == "geschaeftspartner"
    assert ref.art_normalisieren("geschaeftspartner") == "geschaeftspartner"


def test_b3_pruefskript_liest_die_referenzarten():
    import ui_texte_pruefen as u
    assert any(p.name == "referenzen.py" for p in u.BACKEND_DATEIEN)
    texte = [t for p, _z, t in u.backend_texte() if p.name == "referenzen.py"]
    assert "Geschäftspartner" in texte
    # Gegenprobe: die alte Umschrift waere ein Fund.
    assert list(u.umlaut_funde("Geschaeftspartner"))


# ── B4: Musterprofil zeigt Referenzen ────────────────────────────────

def test_b4_musterprofil_hat_zwei_referenzen_je_profil(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent import database as database_module
    importlib.reload(database_module)
    db = database_module.Database()
    db.initialize()
    assert str(tmp_path) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    try:
        import musterprofile
        importlib.reload(musterprofile)
        pids = musterprofile.seed_all(db)
        for schluessel in ("bob", "anna"):
            db.switch_profile(pids[schluessel])
            refs = db.list_contact_references()
            assert len(refs) == 2, (schluessel, refs)
    finally:
        db.close()


# ── B5: eine Statusliste fuer Beschreibung und Parameter ─────────────

def test_b5_beschreibung_und_parameter_nennen_dieselbe_liste(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    import bewerbungs_assistent.database as _db_mod
    importlib.reload(_db_mod)
    import bewerbungs_assistent.server as srv
    importlib.reload(srv)
    assert str(tmp_path) in str(srv.db.db_path), f"DB nicht isoliert: {srv.db.db_path}"
    from bewerbungs_assistent.services import bewerbung_status as bs
    try:
        tool = asyncio.run(srv.mcp.get_tool("bewerbung_status_aendern"))
        param = tool.parameters["properties"]["neuer_status"]["description"]
        for status in bs.ALLE:
            assert status in tool.description, status
            assert status in param, status
    finally:
        srv.db.close()
