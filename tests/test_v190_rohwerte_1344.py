"""#1344 (Rest): rohe Schluessel und technische Formate im Dashboard.

Was schon vorher behoben war (Aufgaben „seit 1 Tag“ und Datum, „Nicht
verknüpft“, Heatmap, Prozent mit Komma in den Statistik-Kacheln), halten die
Tests von #1345/#1087. Hier der Rest:

* Eintraege des Verlaufs (Notiz, Dokument, Mail, Termin) und unbekannte
  Status erscheinen als Wort, nie als Schluessel mit Unterstrich — im Browser
  (`statusLabel`) und auf dem Server (`status_text`), mit derselben Tabelle.
* „Was Absagen dir sagen“ nennt den Grund, nicht seinen Schluessel.
* Kein Dezimalpunkt aus `toFixed` im sichtbaren Text.
"""
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FRONTEND = REPO / "frontend" / "src"
sys.path.insert(0, str(REPO / "src"))


def _lesen(p: Path) -> str:
    return p.read_text(encoding="utf-8-sig")


def _js_tabelle(name: str) -> dict:
    js = _lesen(FRONTEND / "lib" / "anzeige.js")
    block = js[js.index(f"export const {name} = {{"):]
    block = block[:block.index("};")]
    return {k: json.loads(v) for k, v in re.findall(r'^\s*(\w+):\s*("(?:[^"\\]|\\.)*")', block, re.M)}


def test_ereignis_tabelle_in_python_und_js_gleich():
    from bewerbungs_assistent.services import anzeigenamen
    assert _js_tabelle("EREIGNIS_TEXT") == anzeigenamen.EREIGNIS_TEXT


def test_status_text_ohne_unterstrich():
    from bewerbungs_assistent.services.anzeigenamen import status_text
    assert status_text("interview_abgeschlossen") == "Interview abgeschlossen"
    assert status_text("email_eingang") == "E-Mail erhalten"
    assert status_text("dokument") == "Dokument"
    assert status_text("stil_tracking") == "Anschreiben-Stil"
    # Unbekannter Wert: lesbar, nie mit Unterstrich
    assert status_text("ganz_neuer_wert") == "Ganz neuer wert"


def test_status_label_im_browser_nutzt_die_tabelle():
    utils = _lesen(FRONTEND / "utils.js")
    rumpf = utils[utils.index("export function statusLabel"):]
    rumpf = rumpf[:rumpf.index("\n}")]
    assert "EREIGNIS_TEXT[status]" in rumpf and "lesbar(status)" in rumpf
    assert "|| status ||" not in rumpf, "kein roher Schluessel als Rueckfall"


def test_absagegruende_als_wort():
    stats = _lesen(FRONTEND / "pages" / "StatsPage.jsx")
    block = stats[stats.index('titel="Was Absagen dir sagen"'):]
    block = block[:block.index("Betroffene Firmen")]
    assert "{grundText(grund)}" in block
    assert ">{grund}<" not in block


def test_kein_dezimalpunkt_aus_tofixed():
    """`toFixed` schreibt einen Punkt; im sichtbaren Text gehoert ein Komma hin."""
    funde = []
    for p in list(FRONTEND.rglob("*.js")) + list(FRONTEND.rglob("*.jsx")):
        for nr, zeile in enumerate(_lesen(p).splitlines(), 1):
            if ".toFixed(" in zeile and '.replace(".", ",")' not in zeile:
                funde.append(f"{p.relative_to(FRONTEND).as_posix()}:{nr}")
    assert not funde, funde


def test_verlauf_der_bewerbung_zeigt_status_als_wort():
    """Die Abzeichen im Verlauf einer Bewerbung zeigten `email_eingang`, `in_vorbereitung`."""
    app = _lesen(FRONTEND / "pages" / "ApplicationsPage.jsx")
    assert '{event.status || event.event_type || "notiz"}' not in app
    assert '{statusLabel(event.status || event.event_type || "notiz")}' in app
