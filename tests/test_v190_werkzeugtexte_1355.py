"""#1355: Werkzeugtexte an Claude - Zweck-Satz, unsichtbare und unbekannte Werkzeugnamen.

1. Der Reiniger (`werkzeug_katalog.ohne_historie`) strich ganze Saetze mit
   "Hintergrund" oder einer Versionsangabe - bei 16 Werkzeugen den ersten,
   der den Zweck nennt ("Setzt die Hintergrund-Automatik.").
2. Texte nannten Werkzeuge, die nur im Expertenmodus sichtbar sind, ohne
   diesen Zusatz: Claude sucht sie dann vergeblich.
3. Der alte Waechter (H23) ueberspringt unbekannte Namen. Hier sind sie
   ein Fehler (mit einer kleinen Liste fremder Werkzeuge, z. B. aus
   Claude in Chrome).
4. Zwei Werkzeugpaare grenzen sich in beiden Beschreibungen voneinander ab.
"""
import ast
import asyncio
import importlib
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
PAKET = REPO / "src" / "bewerbungs_assistent"

# Werkzeuge ANDERER Server, die Claude in einem Ablauf benutzt.
FREMDE_WERKZEUGE = {"javascript_tool", "get_page_text", "read_page", "find",
                    "navigate", "computer", "tabs_context_mcp"}

AUFRUF = re.compile(r"\b([a-z][a-z0-9]*(?:_[a-z0-9]+)+)\(")
FENSTER = 250


@pytest.fixture(scope="module")
def katalog():
    tmpdir = tempfile.mkdtemp(prefix="pbp_1355_")
    alt_env = {k: os.environ.get(k) for k in ("BA_DATA_DIR", "BA_EXPERTENMODUS")}
    os.environ["BA_DATA_DIR"] = tmpdir
    os.environ["BA_EXPERTENMODUS"] = "1"
    from bewerbungs_assistent.services import werkzeug_katalog as k
    docs = {}
    original = k.beschreibung

    def _merken(name, doc):
        docs[name] = doc or ""
        return original(name, doc)

    k.beschreibung = _merken
    try:
        import bewerbungs_assistent.database as _db_mod
        importlib.reload(_db_mod)
        import bewerbungs_assistent.server as srv
        importlib.reload(srv)
    finally:
        k.beschreibung = original
    db = srv.db
    assert str(tmpdir) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"

    async def _sammeln():
        tools = await srv.mcp.list_tools()
        texte = {}
        for t in tools:
            texte[f"beschreibung:{t.name}"] = t.description or ""
            for p, d in ((t.parameters or {}).get("properties") or {}).items():
                texte[f"parameter:{t.name}.{p}"] = (d or {}).get("description", "") or ""
        for pr in await srv.mcp.list_prompts():
            r = await (await srv.mcp.get_prompt(pr.name)).render({})
            texte[f"prompt:{pr.name}"] = "".join(
                getattr(m.content, "text", "") for m in r.messages)
        return {t.name: t for t in tools}, texte

    tools, texte = asyncio.run(_sammeln())
    texte["anleitung"] = srv.PBP_INSTRUCTIONS
    yield k, docs, tools, texte
    db.close()
    for schluessel, wert in alt_env.items():
        if wert is None:
            os.environ.pop(schluessel, None)
        else:
            os.environ[schluessel] = wert
    shutil.rmtree(tmpdir, ignore_errors=True)


# ── 1. Zweck-Satz ──────────────────────────────────────────────────────

def test_erster_satz_jedes_docstrings_steht_in_der_beschreibung(katalog):
    k, docs, tools, _ = katalog
    assert len(docs) >= 280
    fehlt = []
    for name, doc in docs.items():
        if name in k.KURZ:
            continue
        text, _ = k._abschnitte(doc)
        saetze = [s for s in k._saetze(text) if s]
        if not saetze:
            continue
        kern = k.ohne_versionsangabe(saetze[0])[:30].lower()
        if kern and kern not in (tools[name].description or "").lower():
            fehlt.append((name, saetze[0][:80]))
    assert not fehlt, f"{len(fehlt)} Werkzeuge ohne Zweck-Satz: {fehlt}"


@pytest.mark.parametrize("doc,erwartet", [
    ("Setzt die Hintergrund-Automatik.\n\nArgs:\n    stufe: an oder aus\n",
     "Setzt die Hintergrund-Automatik."),
    ("v1.7.12: markiert einen Todo als hinfaellig.", "Markiert einen Todo als hinfaellig."),
    ("v1.7.0-beta.49: Strukturierte Reflexion nach einem Interview (#812).",
     "Strukturierte Reflexion nach einem Interview."),
    ("Legt jetzt eine Sicherung an, im Hintergrund.", "Legt jetzt eine Sicherung an, im Hintergrund."),
])
def test_reiniger_behaelt_den_zweck_satz(katalog, doc, erwartet):
    k = katalog[0]
    assert k.beschreibung("irgendwas", doc).startswith(erwartet)


def test_reiniger_streicht_weiter_reine_geschichte(katalog):
    k = katalog[0]
    doc = ("Zeigt die Stellen an.\n\nHintergrund: bis v1.7.3 war das anders. "
           "Seit v1.7.12 (#827) sinken k.o.-Stellen ans Ende. Nutze stelle_einordnen.")
    text = k.beschreibung("irgendwas", doc)
    assert text.startswith("Zeigt die Stellen an.")
    assert "Hintergrund" not in text and "#827" not in text and "v1.7" not in text
    assert "stelle_einordnen" in text


# ── 2. und 3. Namen in ausgehenden Texten ─────────────────────────────

def _experten_ohne_zusatz(texte: dict, experten: set) -> list:
    befunde = []
    for herkunft, text in texte.items():
        for name in experten:
            for m in re.finditer(rf"(?<!\w){re.escape(name)}(?!\w)", text):
                fenster = text[max(0, m.start() - FENSTER):m.end() + FENSTER]
                if "xpertenmodus" not in fenster:
                    befunde.append((herkunft, name))
    return sorted(set(befunde))


def _unbekannte_aufrufe(texte: dict, bekannt: set) -> list:
    befunde = []
    for herkunft, text in texte.items():
        for m in AUFRUF.finditer(text):
            if m.group(1) not in bekannt and m.group(1) not in FREMDE_WERKZEUGE:
                befunde.append((herkunft, m.group(1)))
    return sorted(set(befunde))


def _literale_ausserhalb_von_experten_werkzeugen(experten: set) -> dict:
    """Zeichenketten der Werkzeugmodule und Prompts - ohne die Antworten
    der Experten-Werkzeuge selbst (die sieht nur, wer den Modus an hat)."""
    texte = {}
    dateien = (list((PAKET / "tools").glob("*.py"))
               + [PAKET / "prompts.py", PAKET / "services" / "prompt_katalog.py"])
    for datei in dateien:
        baum = ast.parse(datei.read_text(encoding="utf-8-sig"))
        ausnahmen = set()
        for knoten in ast.walk(baum):
            if isinstance(knoten, (ast.FunctionDef, ast.AsyncFunctionDef)) and knoten.name in experten:
                ausnahmen |= {id(n) for n in ast.walk(knoten)}
        # Der Modulkopf geht nicht nach draussen.
        kopf = ast.get_docstring(baum, clean=False)
        teile = [n.value for n in ast.walk(baum)
                 if isinstance(n, ast.Constant) and isinstance(n.value, str)
                 and id(n) not in ausnahmen and n.value != kopf]
        texte[f"quelle:{datei.name}"] = "\x00".join(teile)
    texte["hilfe.js"] = (REPO / "frontend" / "src" / "lib" / "hilfe.js").read_text(encoding="utf-8")
    return texte


def test_kein_experten_werkzeug_ohne_zusatz(katalog):
    k, _docs, tools, texte = katalog
    experten = {n for n in tools if k.ausgeblendet(n)}
    assert len(experten) >= 15
    befunde = _experten_ohne_zusatz(texte, experten)
    befunde += _experten_ohne_zusatz(
        _literale_ausserhalb_von_experten_werkzeugen(experten), experten)
    assert not befunde, befunde


def test_kein_unbekannter_werkzeugaufruf_in_texten_an_claude(katalog):
    _k, _docs, tools, texte = katalog
    befunde = _unbekannte_aufrufe(texte, set(tools))
    assert not befunde, befunde


def test_gegenprobe_erfundener_name_macht_den_waechter_rot(katalog):
    k, _docs, tools, _texte = katalog
    experten = {n for n in tools if k.ausgeblendet(n)}
    erfunden = {"prompt:probe": "Rufe stellen_zaubern(anzahl=3) auf."}
    assert _unbekannte_aufrufe(erfunden, set(tools)) == [("prompt:probe", "stellen_zaubern")]
    name = sorted(experten)[0]
    ohne = {"prompt:probe": f"Danach {name}() aufrufen."}
    mit = {"prompt:probe": f"Danach {name}() aufrufen (im Expertenmodus)."}
    assert _experten_ohne_zusatz(ohne, experten) == [("prompt:probe", name)]
    assert _experten_ohne_zusatz(mit, experten) == []


# ── 4. Abgrenzung der Paare ───────────────────────────────────────────

@pytest.mark.parametrize("a,b", [
    ("dokument_profil_extrahieren", "extraktion_starten"),
    ("jobsuche_workflow_starten", "workflow_starten"),
])
def test_paare_grenzen_sich_in_beiden_beschreibungen_ab(katalog, a, b):
    _k, _docs, tools, _texte = katalog
    assert re.search(rf"(?<!\w){b}(?!\w)", tools[a].description), a
    assert re.search(rf"(?<!\w){a}(?!\w)", tools[b].description), b
