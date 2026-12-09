"""Zaehl-Waechter fuer die Anwenderseiten des Wikis (#1356).

Das Wiki ist Hilfe fuer Menschen, nicht Technik (Wort des Inhabers, 25.10.2026). Wer wissen will, wie er eine Stelle
aussortiert, soll nicht "(#1007, seit v1.7.129)" mitten im Satz lesen. Dieses Skript zaehlt je Anwenderseite

* **Nummern:** Verweise auf Issues und Pull-Requests (`#1007`, `.../issues/1007`, `.../pull/1007`),
* **Versionsmarken:** `v1.7.129`, `1.8.0-beta.3`, `beta.85`, `Beta 85`, `ab 1.8.0`, `seit 1.8`, `(1.8.2)` und
  Planungs-Kennungen wie `G71`, `H30`, `C97`, `B70`, `U12` (Positionen des Master-Plans).

Nicht gezaehlt werden Codebloecke (ein Befehl darf eine Fassung nennen) und der Kasten **"Was ist neu?"** am Seitenende:
dort darf stehen, was eine Fassung fuer Anwender Neues bringt (Versionsmarken ja, Nummern nein).

Welche Seiten Anwenderseiten sind, steht an EINER Stelle: `WIKI_SEITEN` in `scripts/hilfe_wissen_bauen.py` (die Seiten,
aus denen die Hilfe "Frag mich" antwortet) plus die Startseite `Home`. Plan-Seiten, Master-Plan, Entwicklerseiten
(Architektur, Plugins, MCP-Tools, Profile-Cluster, Wiki-Pflege) und die Seitenleiste bleiben aussen vor.

Die Tabelle `HOECHSTWERTE` haelt je Seite den erreichten Stand (Nummern, Versionsmarken). Steigt ein Wert, endet das
Skript mit Exit 1; eine neue Anwenderseite ohne Eintrag startet bei (0, 0). Ziel ist ueberall null. Sinkt ein Wert,
meldet das Skript es: dann die Tabelle nachziehen (`--tabelle` druckt sie fertig zum Einfuegen).

Aufruf (Repo-Wurzel, im Wiki-Ablauf neben `masterplan_pruefen.py`):

    python scripts/wiki_anwenderseiten_pruefen.py D:/.../PBP.wiki            # Exit 1 bei einem Anstieg
    python scripts/wiki_anwenderseiten_pruefen.py D:/.../PBP.wiki --tabelle  # die Tabelle mit dem jetzigen Stand
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

HIER = Path(__file__).resolve().parent

#: Die Startseite ist eine Anwenderseite, liefert aber kein Hilfe-Wissen.
ZUSATZ_SEITEN = ("Home",)

#: Erreichter Stand je Anwenderseite: (Nummern, Versionsmarken). Ziel (0, 0). Nur nach unten nachziehen.
HOECHSTWERTE: dict[str, tuple[int, int]] = {
    "Dashboard": (0, 0),
    "Elwosa": (0, 0),
    "Erste-Schritte": (0, 0),
    "FAQ": (0, 0),
    "Firmen": (0, 0),
    "Home": (0, 0),
    "Installation": (0, 0),
    "Jobportale": (0, 0),
    "Lern-System": (0, 0),
    "Lokale-KI": (0, 0),
    "Mail-Ordner": (0, 0),
    "Profil-aus-Dokumenten": (0, 0),
    "Scoring": (2, 23),
    "Speicher-und-Downloads": (0, 0),
    "Stellen-Qualitaet": (12, 8),
    "Suchkriterien": (4, 6),
    "Tab-Aufgaben": (0, 11),
    "Tab-Bewerbungen": (1, 9),
    "Tab-Dashboard": (4, 12),
    "Tab-Dokumente": (2, 11),
    "Tab-Einstellungen": (0, 0),
    "Tab-Kalender": (0, 0),
    "Tab-Kontakte": (0, 0),
    "Tab-Profil": (0, 0),
    "Tab-Statistiken": (0, 0),
    "Tab-Stellen": (0, 0),
    "Updates": (0, 2),
    "Videos": (0, 0),
    "Wege-durch-PBP": (0, 0),
    "Workflows": (0, 0),
}

#: Ueberschrift des Kastens am Seitenende, in dem Versionsmarken stehen duerfen.
KASTEN = re.compile(r"^#{2,3}\s+Was ist neu\??\s*$", re.I)

_NUMMER = (
    re.compile(r"(?<![\w&/#])#\d{2,5}\b"),
    re.compile(r"github\.com/[\w.-]+/[\w.-]+/(?:issues|pull)/\d+", re.I),
)
#: Eine Fassung von PBP ohne "v": 1.x, 1.x.y oder 2.0 (nicht "8.3" fuer Kurznamen, nicht ein Datum wie 19.10.2026).
_PBP_FASSUNG = r"(?<![\w.])(?:1\.\d{1,2}(?:\.\d{1,3})?|2\.0(?:\.\d{1,3})?)(?![\d.]?\d)"
_VERSION = (
    re.compile(r"\bv\d+\.\d+(?:\.\d+)?(?:-(?:beta|rc)\.?\d+)?\b", re.I),
    re.compile(r"(?<![\w.])\d+\.\d+\.\d+-(?:beta|rc)\.?\d+\b", re.I),
    re.compile(r"\b(?:beta|rc)[ .-]?\d{1,3}\b", re.I),
    re.compile(r"\b(?:ab|seit|bis|in|vor|nach|mit)\s+(?:PBP\s+|Version\s+|Fassung\s+)?" + _PBP_FASSUNG, re.I),
    re.compile(r"\(\s*" + _PBP_FASSUNG + r"\s*\)"),
    # Positionen des Master-Plans (G71, H30, C97, B70, U12, A2 ...), nur als eigenes Wort und nicht in einer Einheit
    # als Verweis in einer Klammer oder Liste: "(v1.7.134, G62)", "#1170 U17", nicht "B2-Englisch" oder "Strg+F5"
    re.compile(r"(?:(?<=\()|(?<=, )|(?<=; )|(?<=/)|(?<=\d )|(?<=#\d\d\d\d ))[ABCFGHIU]\d{1,3}(?=[),;/:.]|\s|$)"),
)


def anwenderseiten() -> list[str]:
    """Die Anwenderseiten: die Seiten der Hilfe (EINE Liste, `hilfe_wissen_bauen.WIKI_SEITEN`) plus die Startseite."""
    sys.path.insert(0, str(HIER))
    from hilfe_wissen_bauen import WIKI_SEITEN  # noqa: PLC0415
    return sorted(set(WIKI_SEITEN) | set(ZUSATZ_SEITEN))


def _ohne_code(md: str) -> list[str]:
    zeilen, im_code = [], False
    for z in md.replace("\r\n", "\n").split("\n"):
        if z.strip().startswith("```"):
            im_code = not im_code
            continue
        if not im_code:
            zeilen.append(re.sub(r"`[^`\n]*`", lambda m: m.group(0) if "#" in m.group(0) else "", z))
    return zeilen


def zaehlen(md: str) -> tuple[int, int]:
    """(Nummern, Versionsmarken) einer Seite. Codebloecke zaehlen nicht, der Kasten "Was ist neu?" nur bei Nummern."""
    nummern = versionen = 0
    im_kasten = False
    for z in _ohne_code(md):
        if re.match(r"^#{1,3}\s", z):
            im_kasten = bool(KASTEN.match(z.strip()))
        nummern += sum(len(m.findall(z)) for m in _NUMMER)
        if not im_kasten:
            versionen += sum(len(m.findall(z)) for m in _VERSION)
    return nummern, versionen


def pruefen(wiki: Path, hoechst: dict[str, tuple[int, int]] | None = None, seiten: list[str] | None = None) -> tuple[list[str], dict]:
    """(Verstoesse, Stand je Seite). Ein Verstoss ist ein Anstieg ueber den Hoechstwert oder eine fehlende Anwenderseite."""
    hoechst = HOECHSTWERTE if hoechst is None else hoechst
    seiten = anwenderseiten() if seiten is None else seiten
    verstoesse, stand = [], {}
    for s in seiten:
        datei = wiki / f"{s}.md"
        if not datei.is_file():
            verstoesse.append(f"{s}: Seite fehlt im Wiki")
            continue
        n, v = zaehlen(datei.read_bytes().decode("utf-8-sig"))
        stand[s] = (n, v)
        hn, hv = hoechst.get(s, (0, 0))
        if n > hn:
            verstoesse.append(f"{s}: {n} Issue-Nummern (höchstens {hn})")
        if v > hv:
            verstoesse.append(f"{s}: {v} Versionsmarken (höchstens {hv})")
    return verstoesse, stand


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("wiki", help="Ordner mit dem Clone des Wikis")
    p.add_argument("--tabelle", action="store_true", help="die Tabelle HOECHSTWERTE mit dem jetzigen Stand ausgeben")
    a = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    wiki = Path(a.wiki)
    verstoesse, stand = pruefen(wiki)
    if a.tabelle:
        for s, (n, v) in sorted(stand.items()):
            print(f'    "{s}": ({n}, {v}),')
        return 0
    for s, (n, v) in sorted(stand.items()):
        hn, hv = HOECHSTWERTE.get(s, (0, 0))
        hinweis = "  <- gesunken, Tabelle nachziehen" if (n, v) < (hn, hv) and (n <= hn and v <= hv) and (n, v) != (hn, hv) else ""
        print(f"{s:24} Nummern {n:3} (≤{hn:3})  Versionsmarken {v:3} (≤{hv:3}){hinweis}")
    for z in verstoesse:
        print("ANSTIEG:", z)
    print(f"{len(stand)} Anwenderseiten; {'ANSTIEG' if verstoesse else 'kein Anstieg'}.")
    return 1 if verstoesse else 0


if __name__ == "__main__":
    sys.exit(main())
