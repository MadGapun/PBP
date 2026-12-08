"""#1261 Punkt 2: Texte, die Anwender sehen, tragen keine internen Kennungen wie "(#1052)".

Geprueft werden die Texte des Stellen-Scorings (Faktoren, Risiken, Begruendungen), nicht die
Protokollzeilen und Docstrings: dort gehoeren die Issue-Nummern hin.
"""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRAPER = ROOT / "src" / "bewerbungs_assistent" / "job_scraper" / "__init__.py"
KENNUNG = re.compile(r"\(#\d{3,4}[^)]*\)")
LOG = {"debug", "info", "warning", "error", "exception", "critical", "log"}


def _sichtbare_texte(quelle: str):
    baum = ast.parse(quelle)
    ausnahmen = set()
    for knoten in ast.walk(baum):
        # Docstrings
        if isinstance(knoten, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if knoten.body and isinstance(knoten.body[0], ast.Expr) and isinstance(
                    getattr(knoten.body[0], "value", None), ast.Constant):
                ausnahmen.add(id(knoten.body[0].value))
        # Protokollzeilen
        if isinstance(knoten, ast.Call) and isinstance(knoten.func, ast.Attribute) and knoten.func.attr in LOG:
            for kind in ast.walk(knoten):
                ausnahmen.add(id(kind))
    for knoten in ast.walk(baum):
        if isinstance(knoten, ast.Constant) and isinstance(knoten.value, str) and id(knoten) not in ausnahmen:
            yield knoten.lineno, knoten.value


def test_1261_score_texte_ohne_issue_kennung():
    funde = [(z, t) for z, t in _sichtbare_texte(SCRAPER.read_text(encoding="utf-8")) if KENNUNG.search(t)]
    assert not funde, funde


def test_1261_gegenprobe_eine_kennung_im_text_wird_gefunden():
    quelle = ('def f():\n    """Doku (#1)."""\n    logger.info("ok (#1052)")\n'
              '    return {"label": "Ähnelt deinen Bewerbungen (#1052)"}\n')
    funde = [t for _z, t in _sichtbare_texte(quelle) if KENNUNG.search(t)]
    assert funde == ["Ähnelt deinen Bewerbungen (#1052)"]


# ── Punkt 1: der Weg zum Claude-Symbol nennt den Pfeil im Infobereich ──

FRONTEND = ROOT / "frontend" / "src"


def test_1261_ein_weg_zum_beenden_mit_dem_pfeil():
    weg = (FRONTEND / "lib" / "claudeBeenden.js").read_text(encoding="utf-8")
    assert "Pfeil links neben der Uhr" in weg and "Rechtsklick auf das Claude-Symbol" in weg
    nutzer = [p for p in FRONTEND.rglob("*.js*") if "CLAUDE_BEENDEN_WEG" in p.read_text(encoding="utf-8")
              and p.name != "claudeBeenden.js"]
    assert len(nutzer) >= 8, nutzer


def test_1261_kein_eigener_taskleisten_satz_mehr():
    """Gegenprobe: ein Hinweis, der die Taskleiste nennt, aber nicht den gemeinsamen Weg, ist ein Fund."""
    funde = []
    for p in FRONTEND.rglob("*.js*"):
        if p.name.endswith(".test.mjs") or p.name == "claudeBeenden.js":
            continue
        for nr, zeile in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if "Taskleiste" in zeile and not zeile.lstrip().startswith(("*", "//")):
                funde.append(f"{p.name}:{nr}")
    assert not funde, funde
