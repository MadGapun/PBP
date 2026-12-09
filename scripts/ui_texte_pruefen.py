"""Sichtbare Texte der Oberflaeche pruefen — G66 (#1087 E1, E2).

Zwei Regeln, beide gegen das, was ein Mensch im Dashboard liest:

1. **Echte Umlaute.** Ein Wort mit "ae/oe/ue" als Umschrift ist ein
   Fund, ausser es steht in `ECHTE_WOERTER` (neue, aktuell, Quelle ...).
   Bis v1.7.133 stand "HEUTE FÜR DICH" neben "Uebungsgespraech" auf
   demselben Bildschirm.
2. **Ein Wort je Begriff.** Woerter aus `GLOSSAR_VERBOTEN` sind ein Fund
   (Follow-up statt Nachfassen, Todo statt Aufgabe, Docs statt
   Dokumente ...).
3. **Bewertung und Urteil (#1391).** Was Claude ueber eine Stelle sagt
   (empfohlen, bedingt, nicht empfohlen), ist eine BEWERTUNG; das URTEIL
   gibt es nur einmal, und es kommt vom Menschen. "Urteil" steht in
   sichtbaren Texten nur mit dem Menschen ("dein Urteil", "Urteil des
   Menschen"); in Texten fuer Claude gar nicht als Claudes Ergebnis.
   Werkzeug- und Feldnamen (`stelle_urteil_speichern`, `urteil`) bleiben.

Gelesen werden JSX-Textknoten und Zeichenketten-Literale in den
Oberflaechen-Dateien sowie Titel und Beschreibung im Prompt-Katalog.
Code, Pfade, CSS-Klassen und Kommentare zaehlen nicht.

Aufruf: ``python scripts/ui_texte_pruefen.py`` — Exit 1 bei Funden.
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FRONTEND = REPO / "frontend" / "src"

# Woerter, in denen ae/oe/ue KEIN umschriebener Umlaut ist.
ECHTE_WOERTER = {
    "neu", "neue", "neuen", "neuer", "neues", "neuem", "erneut", "erneute", "erneuten",
    "aktuell", "aktuelle", "aktuellen", "aktueller", "aktuelles", "manuell", "manuelle",
    "manuellen", "manueller", "individuell", "individuelle", "individuellen", "eventuell",
    "virtuell", "virtuelle", "virtuellen", "quelle", "quellen", "quellenauswahl",
    "quellenliste", "quellenname", "quellenwahl", "dauer", "dauert", "dauerhaft",
    "genauer", "genaue", "genauen", "steuer", "steuern", "steuert", "gesteuert",
    "bauen", "baue", "gebaut", "treue", "abenteuer", "frequenz", "sequenz",
    "konsequenz", "konsequent", "konsequenzen", "queue", "blue", "true", "value",
    "issue", "issues", "continue", "michael", "israel", "poesie", "duell", "duelle",
    "feuer", "teuer", "teure", "teuren", "ungeheuer", "zuerst", "trauen", "vertrauen",
    "vertrauen", "schauen", "anschauen", "angeschaut", "schaue", "genau", "grauen",
    "frauen", "bauer", "mauer", "trauer", "sauer", "ueberhaupt_false", "bequem",
    "quer", "bequeme", "aquarell", "tuer", "rueckfall_false", "baueinheit",
    "reue", "freuen", "freue", "freut", "erfreut", "erfreulich", "betreuen", "betreut",
    "betreuung", "betreuer", "scheuen", "gebrauen", "euer", "eure", "euren", "heuer",
    "gebaeude_false", "requests", "request", "guest", "question", "questions",
    "unique", "league", "venue", "revenue", "avenue", "statue", "vue", "cue",
    "clue", "glue", "due", "sue", "tuesday", "hue", "argue", "aerobic", "aero",
    "coe", "joe", "shoe", "toe", "does", "goes", "heroes", "canoe", "oboe",
    "fraeulein_false", "boeing", "phoenix", "noel", "aeon", "raphael", "gael",
    "mae", "sundae", "reggae", "israeli", "kafkaesque", "ueberraschung_false",
    "zuerst", "abgebaut", "aufgebaut", "ausgebaut", "eingebaut", "umgebaut",
    "anbauen", "aufbauen", "ausbauen", "einbauen", "umbauen", "abbauen",
    "gefreut", "vertraut", "vertraute", "misstrauen", "stauen", "gestaut",
    "kauen", "hauen", "klauen", "tauen", "abschauen", "reinschauen",
    "nachschauen", "vorschauen", "durchschauen", "zuschauen", "zuschauer",
    "queere", "queer", "suez", "muenchen_false",
    # Eigennamen und Schrift in Backend-Texten (G73)
    "segoe", "poetisch", "schaeffler",
}

# Ein Wort je Begriff (Glossar). Links das verbotene Wort (klein), rechts
# das Wort, das stattdessen gilt — fuer die Meldung.
GLOSSAR_VERBOTEN = {
    "follow-up": "Nachfassen", "follow-ups": "Nachfassungen", "followup": "Nachfassen",
    "nachfass": "Nachfassen", "nachfässe": "Nachfassungen", "nachfaesse": "Nachfassungen",
    "nachfassaktion": "Nachfassung", "nachfassaktionen": "Nachfassungen",
    "todo": "Aufgabe", "todos": "Aufgaben", "to-do": "Aufgabe",
    "docs": "Dokumente",
    "hiring manager": "Fachvorgesetzte/r", "interviewer": "Gesprächspartner/in",
}

# Produktname: gross geschrieben ist er ein Name. Klein und mit Bindestrich
# ist "bewerbungs-assistent" der technische Name des MCP-Servers und des
# Datenordners — der bleibt.
GLOSSAR_NAME = {
    "Bewerbungs-Assistent": "PBP", "Bewerbungsassistent": "PBP",
    "Bewerbungs-Begleiter": "PBP", "Bewerbungs-Pilot": "PBP",
}

# Schreibweisen mit ss statt ß, die im UI vorkamen.
SCHREIBWEISE = {"schliessen": "Schließen", "groesse": "Größe", "grösse": "Größe"}

UI_DATEIEN = sorted(
    list((FRONTEND / "pages").glob("*.jsx"))
    + list((FRONTEND / "components").glob("*.jsx"))
    + [FRONTEND / "App.jsx", FRONTEND / "utils.js"]
    + list((FRONTEND / "lib").glob("*.js"))
)

_KOMMENTAR_BLOCK = re.compile(r"/\*.*?\*/", re.S)
_KOMMENTAR_ZEILE = re.compile(r"(^|[^:\"'`\\])//[^\n]*")
_LITERAL = re.compile(r'"((?:[^"\\\n]|\\.)*)"|`((?:[^`\\]|\\.)*)`')
# Dieselbe Suche je ZEILE (#1170 U13): ein einzelnes gerades Anfuehrungszeichen im JSX-Text (`„Kopieren"`) verschob die Paarung
# bis zum Dateiende, und alle Zeichenketten danach blieben ungelesen (ElwosaSidebarChat.jsx: „fuer“, „einfuegen“, „oeffnen“).
_LITERAL_ZEILE = re.compile(r'"((?:[^"\\\n]|\\.)*)"|`((?:[^`\\\n]|\\.)*)`')
_TEXTKNOTEN = re.compile(r">([^<>{}]+)<")
# Text NEBEN einem Ausdruck: `{n} Datensaetze`, `Gilt fuer alle Profile: {liste}`. Bis v1.8.0-beta.19 stand er ausserhalb der
# Pruefung, weil `[^<>{}]+` an der Klammer endet und ein Textknoten mit Ausdruck nie von `>` bis `<` reicht (#1170 U13).
_TEXTKNOTEN_AUSDRUCK = re.compile(r"[>}]([^<>{}]+)[<{]")
_WORT = re.compile(r"[A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß-]*")


def _ohne_kommentare(text: str) -> str:
    text = _KOMMENTAR_BLOCK.sub(lambda m: "\n" * m.group(0).count("\n"), text)
    return _KOMMENTAR_ZEILE.sub(lambda m: m.group(1), text)


def _sieht_aus_wie_text(s: str) -> bool:
    """Prosa statt Code: ein Leerzeichen und kein typisches Code-Zeichen."""
    s = s.strip()
    if not s or " " not in s:
        # Einzelwoerter nur, wenn sie gross beginnen (Beschriftungen).
        return bool(re.fullmatch(r"[A-ZÄÖÜ][a-zäöüß-]{2,}", s))
    if any(z in s for z in ("=>", "&&", "||", "===", "className", "px-", "text-", "bg-",
                            "border-", "rounded", "flex ", "grid ", "/api/", "${")):
        return "${" in s and not any(z in s for z in ("=>", "&&", "px-", "text-", "bg-"))
    return True


def _ist_jsx_code(t: str) -> bool:
    """Zwischen zwei Tags steht manchmal Code, kein Text: bei einer Verzweigung im JSX
    ist `) : laeuft ? (` zwischen `</Badge>` und `<Badge>` der Rest der Bedingung.
    Das Wort war dort ein NAME. Der Pruefer hielt es fuer Text und verlangte den
    Umlaut — die Umstellung machte aus `laeuft` an dieser einen Stelle `läuft`, der
    Reiter „Erweiterungen“ stürzte bei jeder frischen Installation ab (Praxisprobe
    1.8, 05.10.2026). Ein Text beginnt nicht mit einer schliessenden Klammer und
    endet nicht mit einer oeffnenden."""
    s = t.strip()
    return s.startswith(")") or s.endswith("(")


def texte(pfad: Path):
    """(zeile, text) je sichtbarem Textstueck, jedes Stueck einmal. Die Suchlaeufe ueberlappen (ein Textknoten `>Text<` passt auf
    zwei Muster, ein einzeiliges Literal auf `_LITERAL` und `_LITERAL_ZEILE`); ohne Zusammenfuehren stuende ein Fund doppelt da."""
    gesehen = set()
    for eintrag in _texte_roh(pfad):
        if eintrag not in gesehen:
            gesehen.add(eintrag)
            yield eintrag


def _texte_roh(pfad: Path):
    roh = pfad.read_text(encoding="utf-8-sig")
    code = _ohne_kommentare(roh)
    for m in _TEXTKNOTEN.finditer(code):
        t = m.group(1)
        if _ist_jsx_code(t):
            continue
        if _sieht_aus_wie_text(t) and not any(z in t for z in ("&&", "=>", "?.", "===")):
            yield code[:m.start()].count("\n") + 1, t
    for m in _TEXTKNOTEN_AUSDRUCK.finditer(code):
        t = m.group(1)
        # Nach einer schliessenden Klammer steht oft Code (`} else if (x) {`): was Zeichen des Codes traegt, ist kein Text.
        # Ein Objektschluessel (`},\n  todo: {`) beginnt hinter einem Komma; ein Satz tut das nicht.
        if any(z in t for z in ";=()[]") or _ist_jsx_code(t) or t.lstrip().startswith(","):
            continue
        if _sieht_aus_wie_text(t) and not any(z in t for z in ("&&", "=>", "?.", "===")):
            yield code[:m.start(1)].count("\n") + 1, t
    for m in _LITERAL.finditer(code):
        t = m.group(1) if m.group(1) is not None else m.group(2)
        if t and _sieht_aus_wie_text(t):
            yield code[:m.start()].count("\n") + 1, t
    for nr, zeile in enumerate(code.split("\n"), 1):
        for m in _LITERAL_ZEILE.finditer(zeile):
            t = m.group(1) if m.group(1) is not None else m.group(2)
            if t and _sieht_aus_wie_text(t):
                yield nr, t


HILFE_WISSEN = REPO / "src" / "bewerbungs_assistent" / "content" / "hilfe_wissen.json"


def wissen_texte():
    """(pfad, nr, text) je Titel und Text der Hilfe-Wissensbasis (#1391). Die Datei ist aus Hilfe, Wiki und Prompt-Katalog
    gebaut; ein Fund dort heisst: die Quelle (meist eine Wiki-Seite) und dann die Datei neu bauen."""
    if not HILFE_WISSEN.exists():
        return
    daten = json.loads(HILFE_WISSEN.read_text(encoding="utf-8"))
    eintraege = daten.get("abschnitte", daten) if isinstance(daten, dict) else daten
    for nr, e in enumerate(eintraege, 1):
        for feld in ("titel", "text"):
            if isinstance(e, dict) and e.get(feld):
                yield HILFE_WISSEN, nr, e[feld]


def katalog_texte():
    pfad = REPO / "src" / "bewerbungs_assistent" / "services" / "prompt_katalog.py"
    roh = pfad.read_text(encoding="utf-8")
    for m in re.finditer(r'"(titel|beschreibung|gruppe)":\s*"((?:[^"\\]|\\.)*)"', roh):
        yield pfad, roh[:m.start()].count("\n") + 1, m.group(2)


# ── Backend-Texte, die das Dashboard zeigt (G73) ─────────────────────
#
# Bis v1.7.137 las der Pruefer nur das Frontend. Tagesimpuls, Elwosa,
# Hinweise, Quellenbeschreibungen, Meldungen der Endpunkte und die
# Faktoren im Fit-Dialog kommen aber vom Server — dort stand
# "Nachfassen ist kein Stoeren" neben "HEUTE FÜR DICH".
BACKEND = REPO / "src" / "bewerbungs_assistent"
BACKEND_DATEIEN = [BACKEND / p for p in (
    "services/elwosa_lines.py", "services/elwosa.py", "services/elwosa_provider.py",
    "services/onboarding_hints.py", "services/workspace_service.py",
    "services/datenguete.py", "services/rahmen.py", "services/punkte.py",
    "services/schwellen_stufen.py", "services/schwellen_verteilung.py",
    "services/score_verteilung.py", "services/statistik_erweitert.py",
    "services/loeschbereiche.py", "services/deinstallation.py", "services/ablage.py",
    "services/ollama_start.py", "services/components.py", "services/quellen_meldung.py",
    "services/schwellen_umstellung.py", "services/status_rueckweg.py",
    "services/papierkorb.py", "services/stellen_nach_quelle.py",
    "services/quellen_texte.py", "services/menue.py", "services/dashboard_bereiche.py",
    "dashboard.py", "job_scraper/__init__.py", "export.py",
    # #1420: der PDF-Erzeuger war nie erfasst; Umschrift und Rohwerte standen darin.
    # #1419 B3: die Arten der Referenzen sind Beschriftungen (Auswahl in Kontakte > Referenzen).
    "services/referenzen.py",
    "export_report.py", "services/bericht.py", "services/bericht_zeitraum.py", "services/bericht_daten.py", "services/nachweis_daten.py", "export_nachweis.py", "services/auswertung_daten.py", "export_auswertung.py", "services/rohdaten.py",
)]
# Die ganze Datei ist Anzeige (Linienpool) — auch kleingeschriebene Texte.
BACKEND_NUR_ANZEIGE = {"elwosa_lines.py"}
# Dateien, in denen auch einzelne Woerter Beschriftungen sind.
BACKEND_EINZELWORTE = {"export_report.py", "referenzen.py"}
TAGESIMPULSE = BACKEND / "content" / "tagesimpulse.json"
# #1417 T6: die Wiki-Hinweise, die Elwosa in der Seitenleiste zeigt.
WIKI_SNIPPETS = REPO / "docs" / "wiki-snippets"

# Kein Anzeigetext: SQL, Shell-Zeilen fuer Skripte.
_KEIN_TEXT = re.compile(r"^\s*(SELECT|UPDATE|INSERT|DELETE|CREATE|ALTER|WITH|PRAGMA)\b"
                        r"|\bFROM\b|\bWHERE\b|\bCASE WHEN\b|\becho\b")
# Aufrufe, deren Zeichenketten Muster, Schluessel oder Protokoll sind.
_KEIN_TEXT_AUFRUF = {"execute", "executemany", "compile", "sub", "search", "match",
                     "findall", "fullmatch", "split", "get_setting", "set_setting",
                     "get_profile_setting", "set_profile_setting", "startswith", "endswith"}


def _uebersprungene_knoten(baum) -> set:
    """Docstrings, Protokoll, Muster, Einstellungsschluessel, Dict-Schluessel
    und Vergleiche. Kleingeschriebene Wortlisten (Suchmuster fuer Mails
    und Anzeigen) fallen ueber die Grossbuchstaben-Regel weg — sie
    vergleichen Text von aussen und muessen beide Schreibweisen kennen."""
    skip = set()
    for n in ast.walk(baum):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)) \
                and n.body and isinstance(n.body[0], ast.Expr) \
                and isinstance(n.body[0].value, ast.Constant):
            skip.add(id(n.body[0].value))
        if isinstance(n, ast.Call):
            f = n.func
            name = f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else "")
            besitzer = f.value.id if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) else ""
            if besitzer in ("logger", "log", "logging", "re") or name in _KEIN_TEXT_AUFRUF:
                skip.update(id(s) for s in ast.walk(n) if s is not n.func)
        if isinstance(n, ast.Dict):
            skip.update(id(k) for k in n.keys if k is not None)
        if isinstance(n, ast.Compare):
            skip.update(id(s) for s in ast.walk(n))
    return skip


def backend_texte():
    """(pfad, zeile, text) je Anzeigetext im Backend."""
    for pfad in BACKEND_DATEIEN:
        if not pfad.exists():
            # Module der 1.8-Linie (components.py) fehlen auf der Stable-Linie.
            continue
        baum = ast.parse(pfad.read_text(encoding="utf-8-sig"))
        skip = _uebersprungene_knoten(baum)
        alle = pfad.name in BACKEND_NUR_ANZEIGE
        for n in ast.walk(baum):
            if not (isinstance(n, ast.Constant) and isinstance(n.value, str)) or id(n) in skip:
                continue
            t = n.value
            # #1420: im PDF-Erzeuger stehen die Beschriftungen oft als EIN Wort
            # ("Taetigkeitsbericht", "Portal/Jobboerse") — die zaehlen mit.
            einzelwort = (pfad.name in BACKEND_EINZELWORTE
                          and bool(re.fullmatch(r"[A-ZÄÖÜ][A-Za-zäöüß/&-]{2,}", t)))
            if (" " not in t and not einzelwort) or _KEIN_TEXT.search(t):
                continue
            if not alle and not einzelwort and not (
                    re.search(r"[A-ZÄÖÜ]", t) and _sieht_aus_wie_text(t)):
                continue
            yield pfad, n.lineno, t
    for nr, eintrag in enumerate(json.loads(TAGESIMPULSE.read_text(encoding="utf-8")), 1):
        yield TAGESIMPULSE, nr, eintrag["text"]
    # Nur Hinweise unter dem geprueften Repository (Tests biegen REPO auf einen Temp-Ordner um).
    if WIKI_SNIPPETS.resolve().is_relative_to(REPO.resolve()):
        yield from snippet_texte()


def snippet_texte():
    """(pfad, zeile, text) je Wiki-Hinweis der Seitenleiste (#1417 T6); ohne Link-Markup."""
    for pfad in sorted(WIKI_SNIPPETS.glob("*.md")):
        if pfad.name.lower() == "readme.md":
            continue
        roh = pfad.read_text(encoding="utf-8")
        teile = roh.split("---", 2)
        if len(teile) < 3:
            continue
        zeile = teile[0].count("\n") + teile[1].count("\n") + 2
        text = re.sub(r"\[link:[^|\]]*\|([^\]]*)\]", r"\1", teile[2]).strip()
        yield pfad, zeile, text


# ── Texte fuer Claude (H33) ──────────────────────────────────────────
#
# Werkzeugbeschreibungen, Antworten, Prompts und Server-Anleitung.
# Claude gibt sie oft woertlich weiter. Anders als im Dashboard stehen
# hier Werte, die Claude ZURUECKSCHICKT — Status (`zurueckgezogen`),
# Aktionen (`loeschen`), Gehaltsarten (`jaehrlich`), Parameternamen.
# Die bleiben in Umschrift, sonst kennt der Code den Wert nicht mehr.
CLAUDE_AUSGENOMMEN = {
    # Prompts an die lokale KI: anderes Modell, eigene Messungen (#787).
    "llm_service.py", "elwosa_dialog.py",
    # #1233: die Anweisung an die lokale KI fuer die Kurzantwort der Hilfe (Umschrift; das Modell antwortet mit Umlauten).
    "hilfe_ki.py",
}
_WERTELISTE = re.compile(r"(?i)valid|erlaubt|status|gruende|grund|kategori|aktion|bereich"
                         r"|typen|arten|stufe|modus|whitelist|vokabular|zustaend|art$")
_ZITAT = "'`\""


def claude_dateien():
    return sorted(d for d in BACKEND.rglob("*.py")
                  if d.name not in CLAUDE_AUSGENOMMEN and "__pycache__" not in d.parts)


def _ist_werkzeug(fn) -> bool:
    for d in fn.decorator_list:
        ziel = d.func if isinstance(d, ast.Call) else d
        if isinstance(ziel, ast.Attribute) and ziel.attr in ("tool", "prompt", "resource"):
            return True
    return False


def _einzelwerte(knoten):
    """Zeichenketten ohne Leerzeichen — ohne Stoppwort- und Musterlisten
    (Sammlungen ab acht Eintraegen)."""
    listen = {id(e) for x in ast.walk(knoten)
              if isinstance(x, (ast.Set, ast.List, ast.Tuple)) and len(x.elts) >= 8
              for e in x.elts}
    return [c.value.strip() for c in ast.walk(knoten)
            if isinstance(c, ast.Constant) and isinstance(c.value, str)
            and c.value.strip() and " " not in c.value.strip() and id(c) not in listen]


_GESCHUETZT: set | None = None


def geschuetzte_werte() -> set:
    """Was Claude zurueckschicken kann: Werkzeugnamen, Parameter und ihre
    Vorgaben, Werte, mit denen ein Parameter oder eine Werte-Variable
    verglichen wird, und Werte-Listen (Status, Gruende, Aktionen ...).
    Lokale Variablennamen gehoeren NICHT dazu — sonst sperrte `ueber` als
    Variable das Wort "ueber" in jedem Text."""
    global _GESCHUETZT
    if _GESCHUETZT is not None:
        return _GESCHUETZT
    # llm_service vergleicht dieselben Werte (Status, Gruende) — seine
    # Vergleiche zaehlen mit, seine Prompts werden nicht geprueft.
    quellen = claude_dateien() + [BACKEND / "services" / "llm_service.py"]
    baeume = [ast.parse(d.read_text(encoding="utf-8-sig")) for d in quellen if d.exists()]
    args = set()
    for baum in baeume:
        for n in ast.walk(baum):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and _ist_werkzeug(n):
                args.update(a.arg for a in n.args.args + n.args.kwonlyargs)
    woerter = set()
    for baum in baeume:
        for n in ast.walk(baum):
            namen = []
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and _ist_werkzeug(n):
                namen = [n.name] + [a.arg for a in n.args.args + n.args.kwonlyargs] + _einzelwerte(n.args)
            elif isinstance(n, ast.Compare):
                beteiligt = [x.id for x in ast.walk(n) if isinstance(x, ast.Name)]
                if any(b in args or _WERTELISTE.search(b) for b in beteiligt):
                    namen = _einzelwerte(n)
            elif isinstance(n, (ast.Assign, ast.AnnAssign)):
                ziele = n.targets if isinstance(n, ast.Assign) else [n.target]
                if n.value is not None and any(
                        isinstance(z, ast.Name) and _WERTELISTE.search(z.id) for z in ziele):
                    namen = _einzelwerte(n.value)
            for name in namen:
                woerter.update(t.lower() for t in re.split(r"[^A-Za-zÄÖÜäöüß_]+", name) if t)
    _GESCHUETZT = woerter
    return woerter


def _claude_knoten(baum):
    """(skip, werkzeug_docstrings) — wie beim Dashboard, dazu
    kleingeschriebene Wortlisten als Suchmuster. Docstrings von Werkzeugen
    und Prompts sind Beschreibungen, die Claude liest; alle anderen
    Docstrings sind Code und bleiben in Umschrift."""
    skip, doc = _uebersprungene_knoten(baum), set()
    for n in ast.walk(baum):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and _ist_werkzeug(n) \
                and n.body and isinstance(n.body[0], ast.Expr) \
                and isinstance(n.body[0].value, ast.Constant):
            skip.discard(id(n.body[0].value))
            doc.add(id(n.body[0].value))
        if isinstance(n, ast.Call):
            f = n.func
            name = f.attr if isinstance(f, ast.Attribute) else ""
            if name in ("replace", "count", "index", "find"):
                skip.update(id(s) for s in ast.walk(n) if s is not n.func)
        if isinstance(n, ast.Subscript):
            skip.update(id(s) for s in ast.walk(n))
        if isinstance(n, (ast.List, ast.Tuple, ast.Set)):
            elts = [e for e in n.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            if elts and all(not re.search(r"[A-ZÄÖÜ]", e.value) for e in elts):
                skip.update(id(e) for e in elts)
    return skip, doc


def claude_texte():
    """(pfad, zeile, text) je Text fuer Claude."""
    for pfad in claude_dateien():
        baum = ast.parse(pfad.read_text(encoding="utf-8-sig"))
        skip, doc = _claude_knoten(baum)
        for n in ast.walk(baum):
            if not (isinstance(n, ast.Constant) and isinstance(n.value, str)) or id(n) in skip:
                continue
            t = n.value
            if " " not in t.strip() or _KEIN_TEXT.search(t):
                continue
            if id(n) not in doc and not re.search(r"[A-ZÄÖÜ]", t):
                continue
            yield pfad, n.lineno, t


def claude_umlaut_funde(text: str):
    """Umschrift, die kein geschuetzter Wert ist und nicht rundum in
    Anfuehrungszeichen steht (`'zurueckgezogen'` ist ein Wert)."""
    geschuetzt = geschuetzte_werte()
    for wort in set(umlaut_funde(text)):
        teile = [t.lower() for t in wort.split("-") if t]
        if any(t in geschuetzt for t in teile if ist_umschrift(t)):
            continue
        muster = (r"(?<![A-Za-zÄÖÜäöüß_\-])" + re.escape(wort) + r"(?![A-Za-zÄÖÜäöüß_=(\-:])")
        for m in re.finditer(muster, text):
            vor = text[m.start() - 1] if m.start() else ""
            nach = text[m.end()] if m.end() < len(text) else ""
            if vor and vor in _ZITAT and nach == vor:
                continue
            yield wort
            break


def ist_umschrift(wort: str) -> bool:
    """Steht in diesem Wort ein umschriebener Umlaut?

    Kein Fund: Woerter aus `ECHTE_WOERTER`, Bezeichner (camelCase,
    GROSS), und "ue"/"ae"/"oe" direkt nach einem Vokal oder nach "q"
    (dauern, neueste, Steuer, Quelle) — dort ist es keiner.
    """
    klein = wort.lower()
    if klein in ECHTE_WOERTER:
        return False
    if (wort.isupper() and len(wort) > 1) or re.search(r"[a-zäöü][A-ZÄÖÜ]", wort):
        return False
    for m in re.finditer(r"(?=(ae|oe|ue))", klein):
        i = m.start()
        vor = klein[i - 1] if i > 0 else ""
        if vor and vor in "aeiouq":
            continue
        if i + 2 > len(klein):
            continue
        return True
    return False


def umlaut_funde(text: str):
    text = re.sub(r"\$\{[^}]*\}", " ", text)
    for m in _WORT.finditer(text):
        wort = m.group(0)
        # Ein Parametername in einem Prompt (`begruendung=`, `stelle_x`)
        # ist ein Bezeichner, kein Text — er MUSS in Umschrift bleiben.
        nach = text[m.end():m.end() + 1]
        vor = text[m.start() - 1:m.start()] if m.start() else ""
        if nach in ("=", "_", "(") or vor in ("_", "."):
            continue
        teile = [t for t in wort.split("-") if t]
        if any(ist_umschrift(t) for t in teile):
            yield wort


# ── Bewertung und Urteil (#1391) ─────────────────────────────────────
#
# "Urteil" und "urteilen" nur als Wort des Menschen. Bezeichner bleiben:
# alles mit Unterstrich (`stelle_urteil_speichern`, `urteil_begruendung`)
# und das kleingeschriebene Einzelwort `urteil` (der Parametername; das
# Nomen schreibt man gross). "beurteilt" und "Vorurteil" sind andere Woerter.
URTEIL_ERLAUBTE_WOERTER = {"gattungsurteil", "gattungsurteile", "kategorienurteil",
                           "pauschalurteil", "pauschalurteile"}
_URTEIL_WORT = re.compile(r"[A-Za-zÄÖÜäöüß_]+")
# Das Urteil des MENSCHEN: "dein Urteil", "dein eigenes Urteil", "auf dein Urteil".
_URTEIL_MENSCH_DAVOR = re.compile(r"(?i)(?<![a-zäöüß])(?:dein\w*|euer\w*)\s+(?:\w+\s+)?$")
_URTEIL_MENSCH_DANACH = re.compile(
    r"(?i)^\w*\s+(?:des|der)\s+(?:menschen|nutzers|nutzerin|bewerbers|bewerberin)(?![a-zäöüß])"
    r"|^\w*\s+(?:ueber|über)\s+(?:dich|dein\w*)(?![a-zäöüß])")


def urteil_funde(text: str, fuer_claude: bool = False):
    """Woerter mit "urteil", die kein Wort des Menschen sind (#1391).

    `fuer_claude`: in einem Text, der an Claude geht, ist "dein Urteil" Claudes
    Urteil (du = Claude) und deshalb ein Fund; erlaubt bleibt nur das Urteil
    "des Menschen"."""
    for m in _URTEIL_WORT.finditer(text):
        wort = m.group(0)
        klein = wort.lower()
        if ("urteil" not in klein or "_" in wort or wort == "urteil"
                or "beurteil" in klein or "vorurteil" in klein
                or klein in URTEIL_ERLAUBTE_WOERTER):
            continue
        if not fuer_claude and _URTEIL_MENSCH_DAVOR.search(text[max(0, m.start() - 40):m.start()]):
            continue
        if _URTEIL_MENSCH_DANACH.search(wort + text[m.end():m.end() + 40]):
            continue
        yield wort


def glossar_funde(text: str):
    klein = text.lower()
    for verboten, statt in {**GLOSSAR_VERBOTEN, **SCHREIBWEISE}.items():
        if re.search(r"(?<![\w-])" + re.escape(verboten) + r"(?![\w-])", klein):
            yield verboten, statt
    for verboten, statt in GLOSSAR_NAME.items():
        if re.search(r"(?<![\w-])" + re.escape(verboten) + r"(?![\w-])", text):
            yield verboten, statt


def pruefen():
    funde = []
    quellen = [(p, z, t) for p in UI_DATEIEN for z, t in texte(p)] + list(katalog_texte())
    backend = set()
    for eintrag in backend_texte():
        quellen.append(eintrag)
        backend.add(id(eintrag[2]))
    angezeigt = {(p, z, t) for p, z, t in quellen}
    # Die Wissensbasis stammt zum Teil aus dem Wiki (Umschrift dort ist Sache der Wiki-Pflege): nur die Begriffsregel.
    for pfad, zeile, text in wissen_texte():
        for wort in urteil_funde(text):
            funde.append(f"{pfad.relative_to(REPO).as_posix()}:{zeile}: '{wort}' — Claudes Ergebnis heisst Bewertung, "
                         "Urteil nur dein eigenes (#1391); Quelle (Wiki, Hilfe) aendern und die Datei neu bauen")
    for pfad, zeile, text in claude_texte():
        name = pfad.relative_to(REPO).as_posix()
        for wort in claude_umlaut_funde(text):
            funde.append(f"{name}:{zeile}: Umschrift '{wort}' im Claude-Text — echter Umlaut")
        if (pfad, zeile, text) not in angezeigt:
            for wort in urteil_funde(text, fuer_claude=True):
                funde.append(f"{name}:{zeile}: '{wort}' im Claude-Text — Claudes Ergebnis heisst Bewertung (#1391)")
    for pfad, zeile, text in quellen:
        name = pfad.relative_to(REPO).as_posix()
        ist_backend = id(text) in backend
        text = re.sub(r"\$\{[^}]*\}", " ", text)
        for wort in umlaut_funde(text):
            funde.append(f"{name}:{zeile}: Umschrift '{wort}' — echter Umlaut")
        for wort in urteil_funde(text):
            funde.append(f"{name}:{zeile}: '{wort}' — Claudes Ergebnis heisst Bewertung, Urteil nur dein eigenes (#1391)")
        if ist_backend:
            # Das Glossar gilt fuer die Oberflaeche; Backend-Texte nennen
            # Werkzeugnamen und Server-Begriffe, die bleiben.
            continue
        for verboten, statt in glossar_funde(text):
            funde.append(f"{name}:{zeile}: '{verboten}' — Glossar: {statt}")
    return list(dict.fromkeys(funde))


def main() -> int:
    funde = pruefen()
    for f in funde:
        print(f)
    print(f"{len(funde)} Funde")
    return 1 if funde else 0


if __name__ == "__main__":
    sys.exit(main())
