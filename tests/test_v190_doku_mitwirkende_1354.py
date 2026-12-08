"""#1354: Doku fuer Mitwirkende - kein veralteter Stand, `pnpm test` laeuft ueber alle Node-Tests,
der Zahlen-Waechter prueft auch CLAUDE.md und CONTRIBUTING.md."""
import importlib.util
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _lies(*teile) -> str:
    return ROOT.joinpath(*teile).read_text(encoding="utf-8-sig")


def _release_check():
    spec = importlib.util.spec_from_file_location("release_check_1354", ROOT / "release_check.py")
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


# ── Kein alter Stand ──────────────────────────────────────────────────

ALTER_STAND = re.compile(r"(?:Stand|Version)\b[^\n]{0,60}\bv?(?:0\.\d+|1\.[0-7])\.\d+", re.I)


@pytest.mark.parametrize("datei", sorted(
    str(p.relative_to(ROOT)).replace("\\", "/") for p in (ROOT / "docs").glob("*.md")) + [
    "AGENTS.md", "CONTRIBUTING.md"])
def test_keine_datei_nennt_einen_stand_vor_1_8_als_aktuell(datei):
    kopf = "\n".join(_lies(datei).splitlines()[:15])
    treffer = ALTER_STAND.search(kopf)
    assert not treffer, f"{datei}: {treffer.group(0)}"


def test_architektur_beschreibt_den_heutigen_aufbau():
    text = _lies("docs", "architecture.md")
    for pflicht in ("bewerbungs_assistent_boot", "werkzeug_katalog", "BA_DATA_DIR", "pnpm test",
                    "Expertenmodus", "datenordner_standard.py"):
        assert pflicht in text, pflicht


def test_contributing_nennt_die_stabile_linie_und_die_node_tests():
    text = _lies("CONTRIBUTING.md")
    assert "hotfix/v1.8.N" in text
    assert "pnpm test" in text
    assert "BA_DATA_DIR" in text


def test_kein_veraltetes_npm_lock_neben_pnpm():
    paket = json.loads(_lies("frontend", "package.json"))
    assert paket["packageManager"].startswith("pnpm@")
    assert not (ROOT / "frontend" / "package-lock.json").exists()


# ── pnpm test ─────────────────────────────────────────────────────────

def test_pnpm_test_startet_den_sammellauf():
    paket = json.loads(_lies("frontend", "package.json"))
    assert paket["scripts"]["test"] == "node node-tests.mjs"
    lauf = _lies("frontend", "node-tests.mjs")
    assert '"src", "lib"' in lauf and '.endsWith(".test.mjs")' in lauf


def test_die_ci_faehrt_den_sammellauf():
    assert "run: node frontend/node-tests.mjs" in _lies(".github", "workflows", "tests.yml")


def test_der_sammellauf_laeuft_alle_node_tests_gruen():
    node = shutil.which("node")
    if not node:
        pytest.skip("node nicht verfuegbar")
    erg = subprocess.run([node, str(ROOT / "frontend" / "node-tests.mjs")], capture_output=True,
                         cwd=str(ROOT), timeout=600)
    ausgabe = erg.stdout.decode("utf-8", "replace") + erg.stderr.decode("utf-8", "replace")
    anzahl = len(list((ROOT / "frontend" / "src" / "lib").glob("*.test.mjs")))
    assert erg.returncode == 0, ausgabe[-2000:]
    assert f"{anzahl} von {anzahl} gruen" in ausgabe


# ── Zahlen-Waechter ──────────────────────────────────────────────────

def test_zahlenwaechter_prueft_claude_md_und_verbietet_zahlen_in_contributing():
    rc = _release_check()
    assert "CLAUDE.md" in rc.TESTZAHL_PFLEGEN
    assert {"CONTRIBUTING.md", "AGENTS.md"} <= set(rc.TESTZAHL_VERBOTEN)
    befunde = rc.testzahl_befunde({
        "CLAUDE.md": "- **Umfang:** 9814 Tests; viele Werkzeuge",
        "CONTRIBUTING.md": "Die Suite hat 10342 Tests.",
    }, 11000)
    assert any("CLAUDE.md nennt 9814" in b for b in befunde), befunde
    assert any(b.startswith("CONTRIBUTING.md nennt eine Testzahl") for b in befunde), befunde


def test_zahlenwaechter_schweigt_bei_stimmender_zahl():
    rc = _release_check()
    assert rc.testzahl_befunde({"CLAUDE.md": "Umfang: 11000 Tests", "CONTRIBUTING.md": "Tests laufen mit pytest."},
                               11000) == []


@pytest.mark.parametrize("datei", ["AGENTS.md", "CONTRIBUTING.md", "docs/architecture.md"])
def test_die_dateien_ohne_testzahl_nennen_heute_keine(datei):
    rc = _release_check()
    assert rc.testzahl_befunde({datei: _lies(datei)}, 1) == []
