"""v1.8.14 - ein Datenordner fuer alle Startwege (#1450, externe Meldung).

Unter Linux/macOS oeffnete `Dashboard starten.command` (`start_dashboard.py`)
`~/BewerbungsAssistent/data`, der Rueckfall im Logging `~/.bewerbungs_assistent`;
Datenbank, Installer und Claude Desktop nehmen `~/.bewerbungs-assistent`.

Jeder Weg laeuft in einem eigenen Prozess mit Home-Ordner unter tmp_path und
ohne BA_DATA_DIR; `sys.platform` wird dort gezielt gesetzt. Kein Test beruehrt
den echten Datenordner (jede Ausgabe wird gegen tmp_path geprueft).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

WURZEL = Path(__file__).resolve().parents[1]
SRC = WURZEL / "src"
PLATTFORMEN = ["win32", "linux", "darwin"]


def _lauf(tmp_path: Path, plattform: str, code: str) -> str:
    """Fuehrt `code` mit gefaelschter Plattform aus; der Code setzt `ERG`."""
    home = tmp_path / "home"
    (home / "AppData" / "Local").mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k != "BA_DATA_DIR"}
    env.update(HOME=str(home), USERPROFILE=str(home), LOCALAPPDATA=str(home / "AppData" / "Local"),
               PYTHONPATH=str(SRC), PYTHONIOENCODING="utf-8")
    # Erst laden, dann die Plattform umstellen: Module wie shutil waehlen beim Import ihre Plattform-Teile
    # (unter Linux mit win32 fehlte sonst _winapi, CI 29.11.2026). Gelesen wird sys.platform erst beim Aufruf.
    kopf = ("import sys, os, json, shutil, subprocess, logging, logging.handlers, queue, re, sqlite3, threading, tempfile\n"
            "from pathlib import Path\n"
            f"sys.platform = {plattform!r}\n")
    fuss = "\nprint('ERG=' + json.dumps(str(ERG)))\n"
    aus = subprocess.run([sys.executable, "-c", kopf + code + fuss], cwd=str(tmp_path), env=env,
                         capture_output=True, timeout=120)
    text = aus.stdout.decode("utf-8", "replace")
    assert aus.returncode == 0, aus.stderr.decode("utf-8", "replace")[-2000:]
    zeile = [z for z in text.splitlines() if z.startswith("ERG=")][-1]
    ergebnis = json.loads(zeile[4:])
    assert str(tmp_path) in ergebnis, f"nicht isoliert: {ergebnis}"
    return ergebnis


def _erwartet(tmp_path: Path, plattform: str) -> str:
    home = tmp_path / "home"
    if plattform == "win32":
        return str(home / "AppData" / "Local" / "BewerbungsAssistent" / "data")
    return str(home / ".bewerbungs-assistent")


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(p))


@pytest.mark.parametrize("plattform", PLATTFORMEN)
def test_alle_startwege_nehmen_denselben_ordner(tmp_path, plattform):
    wege = {
        "datenbank": "from bewerbungs_assistent.database import get_data_dir\nERG = get_data_dir()",
        "logging": ("from bewerbungs_assistent.logging_config import setup_logging\n"
                    "setup_logging(console=False)\nERG = os.environ['BA_DATA_DIR']"),
        # start_dashboard.py bis vor das Logging: genau die Zeilen, die BA_DATA_DIR setzen
        "start_dashboard": (
            "quelle = Path(r'" + str(WURZEL / "start_dashboard.py") + "').read_text(encoding='utf-8')\n"
            "quelle = quelle.split('# Zentrales Logging aktivieren')[0].replace('__file__', repr(r'"
            + str(WURZEL / "start_dashboard.py") + "'))\n"
            "exec(compile(quelle, 'start_dashboard.py', 'exec'))\nERG = os.environ['BA_DATA_DIR']"),
        "setup_claude": ("sys.path.insert(0, r'" + str(WURZEL) + "')\n"
                         "import _setup_claude\nERG = _setup_claude.get_data_dir()"),
    }
    erwartet = _norm(_erwartet(tmp_path, plattform))
    ergebnisse = {name: _norm(_lauf(tmp_path, plattform, code)) for name, code in wege.items()}
    assert all(e == erwartet for e in ergebnisse.values()), (erwartet, ergebnisse)


def test_ein_gesetzter_ordner_gewinnt_weiter(tmp_path, monkeypatch):
    """BA_DATA_DIR (verlegter Ordner, QA-Isolation) bleibt vorrangig."""
    monkeypatch.setenv("BA_DATA_DIR", str(tmp_path / "eigen"))
    from bewerbungs_assistent.datenordner_standard import datenordner
    assert datenordner() == tmp_path / "eigen"


@pytest.mark.parametrize("fehlweg", [("BewerbungsAssistent", "data"), (".bewerbungs_assistent",)])
def test_ein_nebenbestand_wird_genannt(tmp_path, monkeypatch, fehlweg):
    from bewerbungs_assistent import datenordner_standard as d
    monkeypatch.setattr(d.sys, "platform", "linux")
    monkeypatch.setattr(d.Path, "home", classmethod(lambda cls: tmp_path))
    haupt = tmp_path / ".bewerbungs-assistent"
    haupt.mkdir()
    neben = tmp_path.joinpath(*fehlweg)
    neben.mkdir(parents=True)
    assert d.nebenbestaende(haupt) == [], "ein leerer Ordner ist kein Bestand"
    (neben / "pbp.db").write_bytes(b"x")
    assert d.nebenbestaende(haupt) == [neben]
    hinweis = d.nebenbestand_hinweis(haupt)
    assert str(neben) in hinweis and "unverändert" in hinweis
    # wer bewusst dorthin zeigt, bekommt keinen Hinweis auf sich selbst
    assert d.nebenbestaende(neben) == []
    assert (neben / "pbp.db").read_bytes() == b"x", "der Nebenbestand bleibt unberuehrt"


def test_unter_windows_gibt_es_keinen_fehlweg(monkeypatch, tmp_path):
    from bewerbungs_assistent import datenordner_standard as d
    monkeypatch.setattr(d.sys, "platform", "win32")
    monkeypatch.setattr(d.Path, "home", classmethod(lambda cls: tmp_path))
    (tmp_path / "BewerbungsAssistent" / "data").mkdir(parents=True)
    (tmp_path / "BewerbungsAssistent" / "data" / "pbp.db").write_bytes(b"x")
    assert d.nebenbestaende(tmp_path / "x") == []


def test_kein_startweg_rechnet_den_ordner_selbst_aus():
    """Waechter: die alten Rueckfaelle kommen nicht zurueck."""
    start = (WURZEL / "start_dashboard.py").read_text(encoding="utf-8")
    assert "standard_datenordner()" in start
    assert '"BewerbungsAssistent", "data"' not in start
    log = (SRC / "bewerbungs_assistent" / "logging_config.py").read_text(encoding="utf-8")
    assert ".bewerbungs_assistent\")" not in log and "standard_datenordner()" in log
