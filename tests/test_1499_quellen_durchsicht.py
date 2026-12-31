"""#1499: Quellen-Durchsicht zum Jahreswechsel (gemessen 31.12.2026).

- Stepstone: die Karten tragen <style>-Elemente im Link; `textContent` las den Stilcode mit in den Titel
  (".res-xrpel9{box-sizing:...}PDM/PLM Inhouse Consultant").
- berufsstart (Betreiber eingestellt), jobware (HTTP 403), solcom (wieder HTTP 403), indeed direkt
  ("Anfrage blockiert") werden als defekt mit Grund, Datum und Ausweichweg gefuehrt.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

STEPSTONE = Path(__file__).resolve().parents[1] / "src" / "bewerbungs_assistent" / "job_scraper" / "stepstone.py"

STILCODE = (".res-xrpel9{box-sizing:border-box;margin:0;display:flex;}"
            "@media screen and (min-width: 600px){.res-xrpel9{margin-right:0px;}}"
            ".res-ewgtgq{box-sizing:border-box;-webkit-line-clamp:2;}")


# --- zweites Netz im Python-Teil ------------------------------------------

@pytest.mark.parametrize("roh, erwartet", [
    (STILCODE + "PDM/PLM Inhouse Consultant (m/w/d)", "PDM/PLM Inhouse Consultant (m/w/d)"),
    (".a{color:red}Projektleiter Bau", "Projektleiter Bau"),
    ("Projektleiter", "Projektleiter"),
    ("Ingenieur (m/w/d) {Teilzeit}", "Ingenieur (m/w/d) {Teilzeit}"),
    ("C++ Entwickler {remote}", "C++ Entwickler {remote}"),
    ("", ""),
])
def test_ohne_stilcode(roh, erwartet):
    from bewerbungs_assistent.job_scraper.stepstone import ohne_stilcode
    assert ohne_stilcode(roh) == erwartet


def test_felder_werden_alle_gereinigt():
    from bewerbungs_assistent.job_scraper.stepstone import _ohne_stil_felder
    r = _ohne_stil_felder({"title": STILCODE + "Titel", "company": ".x{a:b}Firma", "location": "Hamburg"})
    assert r == {"title": "Titel", "company": "Firma", "location": "Hamburg"}


# --- der Browser-Teil liest ohne <style> ------------------------------------

def _karten_js() -> str:
    quelle = STEPSTONE.read_text(encoding="utf-8")
    m = re.search(r'raw_jobs = page\.evaluate\("""(.*?)"""\)', quelle, re.S)
    assert m, "Extraktionscode in stepstone.py nicht gefunden"
    return ast.literal_eval('"""' + m.group(1) + '"""')


def test_extraktion_nutzt_den_reiniger():
    js = _karten_js()
    assert "querySelectorAll('style, script, noscript')" in js
    assert "(titleEl.textContent || '').trim()" not in js
    assert "(a.textContent || '').trim()" not in js


KARTEN = """<html><body>
{karten}
</body></html>"""
KARTE = """<article>
  <a href="/stellenangebote--Titel-{n}--{n}-inline.html"><style>.res-xrpel9{{box-sizing:border-box;}}@media screen{{.res-xrpel9{{margin:0}}}}</style><div>PDM/PLM Inhouse Consultant {n} (m/w/d)</div></a>
  <span data-at="job-item-company-name"><style>.c{{color:red}}</style>Beispiel GmbH</span>
  <span data-at="job-item-location">Hamburg</span>
</article>"""


def test_extraktion_im_browser_ohne_stilcode():
    sync_api = pytest.importorskip("playwright.sync_api")
    try:
        with sync_api.sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            seite = browser.new_page()
            seite.set_content(KARTEN.format(karten="\n".join(KARTE.format(n=i) for i in range(6))))
            ergebnis = seite.evaluate(_karten_js())
            browser.close()
    except Exception as exc:  # kein Chromium auf dem Rechner
        pytest.skip(f"Chromium nicht verfuegbar: {exc}")
    assert len(ergebnis) == 6
    for r in ergebnis:
        assert r["title"].startswith("PDM/PLM Inhouse Consultant"), r["title"]
        assert "{" not in r["title"] and "res-" not in r["title"]
        assert r["company"] == "Beispiel GmbH"
        assert r["location"] == "Hamburg"


# --- gesperrte und eingestellte Quellen -------------------------------------

# In der stabilen Linie ist SOLCOM seit #653 "nur im Browser" (deprecated); #1478 lief nur in der Vorabversion.
GESPERRT = ("berufsstart", "jobware", "indeed")


@pytest.mark.parametrize("quelle", GESPERRT)
def test_quelle_ist_defekt_mit_grund_und_ausweg(quelle):
    from bewerbungs_assistent.job_scraper import SOURCE_REGISTRY
    info = SOURCE_REGISTRY[quelle]
    assert info.get("defekt") is True
    assert "31.12.2026" in info.get("defekt_grund", "")
    assert info.get("manueller_fallback")


def test_indeed_verweist_auf_jobspy():
    from bewerbungs_assistent.job_scraper import SOURCE_REGISTRY
    assert "jobspy_indeed" in SOURCE_REGISTRY["indeed"]["manueller_fallback"]
    assert not SOURCE_REGISTRY["jobspy_indeed"].get("defekt")


def test_suchlauf_prueft_defekt_vor_dem_aufruf():
    """Der Suchlauf ueberspringt eine defekte Quelle mit ihrem Grund, bevor ein Adapter laeuft."""
    import inspect
    import bewerbungs_assistent.job_scraper as js
    quelle = inspect.getsource(js.run_search)
    i_defekt = quelle.index('if info.get("defekt"):')
    i_aufruf = quelle.index("httpx_quellen.append(quelle)")
    assert i_defekt < i_aufruf
    assert "defekt_skipped[quelle] = grund" in quelle
