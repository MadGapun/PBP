"""#1349: Das Dashboard lud bei jedem Oeffnen Schriften von Google; die
Datenschutz-Auskunft nannte das nicht, ebenso die Ziele der Verbindungspruefung.

Seit 1.9.0:
* `frontend/index.html` und die Styles laden nichts von fremden Adressen.
* Jedes feste Netzziel im Python-Code (ausserhalb der Jobboersen-Module) steht in
  `services/datenschutz.NETZZIELE`, und das Stichwort dort steht in einer Zeile der
  Auskunft. Ein neues Ziel ohne Eintrag macht diesen Test rot.
"""
import ast
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

REPO = Path(__file__).resolve().parents[1]
PAKET = REPO / "src" / "bewerbungs_assistent"
FRONTEND = REPO / "frontend"
sys.path.insert(0, str(REPO / "src"))

#: Adressen im Code, die PBP NICHT abruft — nur als Link gezeigt, als Muster erkannt
#: oder als XML-Namensraum geschrieben. Jede mit Grund.
NUR_VERWEIS = {
    "developer.adzuna.com": "Link zur Anmeldung fuer einen eigenen Schluessel",
    "openrouteservice.org": "Link zur Anmeldung fuer einen eigenen Schluessel",
    "ollama.com": "Link zum Download der lokalen KI",
    "schemas.openxmlformats.org": "XML-Namensraum in Word-Dateien",
    "www.firma-xyz.de": "Beispieladresse",
    "www.linkedin.com": "Muster zum Erkennen der Quelle einer Adresse",
}
_URL = re.compile(r"https?://([a-z0-9.-]+\.[a-z]{2,})", re.I)


def _docstrings(baum) -> set:
    ids = set()
    for n in ast.walk(baum):
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body:
            erst = n.body[0]
            if isinstance(erst, ast.Expr) and isinstance(erst.value, ast.Constant):
                ids.add(id(erst.value))
    return ids


def netzziele_im_code() -> dict:
    """host -> erste Datei, aus Zeichenketten des Codes (ohne Kommentare, Docstrings, Jobboersen-Module)."""
    funde = {}
    for p in PAKET.rglob("*.py"):
        rel = p.relative_to(PAKET).as_posix()
        if rel.startswith("job_scraper/") or rel.startswith("static/"):
            continue
        baum = ast.parse(p.read_text(encoding="utf-8-sig"))
        doku = _docstrings(baum)
        for n in ast.walk(baum):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in doku:
                for host in _URL.findall(n.value):
                    funde.setdefault(host.lower(), rel)
    return funde


def test_jedes_netzziel_steht_in_der_auskunft():
    from bewerbungs_assistent.services.datenschutz import NETZZIELE
    fehlt = {h: d for h, d in netzziele_im_code().items() if h not in NETZZIELE and h not in NUR_VERWEIS}
    assert not fehlt, f"Netzziel ohne Eintrag in services/datenschutz.NETZZIELE: {fehlt}"


def test_jedes_stichwort_steht_in_einer_zeile():
    from bewerbungs_assistent.services import datenschutz
    zeilen = " ".join(datenschutz.DATENFLUSS["external_requests"])
    api_satz = "PBP ruft selbst die Anthropic-API auf"
    assert api_satz in Path(datenschutz.__file__).read_text(encoding="utf-8")
    for host, stichwort in datenschutz.NETZZIELE.items():
        assert stichwort in zeilen or stichwort in api_satz, (host, stichwort)


def test_verbindungspruefung_und_nominatim_sind_erfasst():
    from bewerbungs_assistent.services.datenschutz import NETZZIELE
    from bewerbungs_assistent.services.netz_pruefung import ZIELE
    for ziel in ZIELE:
        assert urlparse(ziel).hostname in NETZZIELE, ziel
    # geopy fragt ohne feste Adresse im Code
    assert "nominatim.openstreetmap.org" in NETZZIELE


def test_gegenprobe_neues_ziel_faellt_auf(tmp_path, monkeypatch):
    """Der Sammler findet eine Adresse in einer Zeichenkette, nicht in Kommentar oder Docstring."""
    baum = ast.parse('"""https://doku.example.org"""\n# https://kommentar.example.org\nX = "https://neu.example.org/api"\n')
    doku = _docstrings(baum)
    hosts = {h for n in ast.walk(baum) if isinstance(n, ast.Constant) and isinstance(n.value, str)
             and id(n) not in doku for h in _URL.findall(n.value)}
    assert hosts == {"neu.example.org"}


def test_dashboard_laedt_nichts_von_fremden_adressen():
    html = (FRONTEND / "index.html").read_text(encoding="utf-8-sig")
    assert not _URL.search(html), "index.html darf beim Start nichts von fremden Adressen laden"
    for css in (FRONTEND / "src").rglob("*.css"):
        text = css.read_text(encoding="utf-8-sig")
        assert not re.search(r"@import\s+url\(\s*['\"]?https?:|url\(\s*['\"]?https?:", text), css.name


def test_gebautes_dashboard_laedt_nichts_von_fremden_adressen():
    """Das ausgelieferte Bundle (nach `vite build`)."""
    gebaut = PAKET / "static" / "dashboard" / "index.html"
    html = gebaut.read_text(encoding="utf-8-sig")
    assert "fonts.googleapis.com" not in html and "fonts.gstatic.com" not in html, (
        "gebautes index.html laedt noch Schriften von Google: Frontend neu bauen")


def test_auskunft_nennt_die_neuen_zeilen_auch_in_security_md():
    text = (REPO / "SECURITY.md").read_text(encoding="utf-8")
    assert "Verbindungsprüfung" in text and "Bundesagentur für Arbeit" in text
    assert "lädt beim Öffnen nichts von fremden Adressen" in text
