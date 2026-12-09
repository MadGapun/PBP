"""Abhaengigkeiten: Lizenzen gegen `docs/LIZENZEN.md` halten, `constraints.txt` schreiben (#1353).

PBP wird verteilt (ZIP, Installer, Auto-Update) und bringt fremde Pakete mit, darunter Copyleft-Lizenzen
(`extract-msg` GPL, `fpdf2` LGPL). Die Uebersicht steht in `docs/LIZENZEN.md`; dieses Skript ist die eine Stelle, die
weiss, welche Pakete dazugehoeren und welche Lizenzfamilie sie laut ihren Metadaten haben. Der Test
`tests/test_v190_lizenzen_constraints_1353.py` benutzt dieselben Funktionen.

`constraints.txt` (Wurzel) haelt die Versionen fest, mit denen die Suite zuletzt gruen lief: die ausgelieferten
Abhaengigkeiten samt allem, was sie mitbringen, und die Entwicklungswerkzeuge. Erzeugt wird sie aus der installierten,
gruenen Umgebung (`.venv`), nie von Hand. Der Installer benutzt sie (noch) nicht, Begruendung in `docs/LIZENZEN.md`
unten und im Kopf von `constraints.txt`.

Aufruf (aus der gruenen Umgebung):

    python scripts/abhaengigkeiten.py                       # Bericht: jede Abhaengigkeit mit Lizenzfamilie
    python scripts/abhaengigkeiten.py --constraints-schreiben   # constraints.txt neu schreiben
"""
from __future__ import annotations

import re
import sys
from importlib import metadata as md
from pathlib import Path

WURZEL = Path(__file__).resolve().parent.parent
LIZENZEN_MD = WURZEL / "docs" / "LIZENZEN.md"
CONSTRAINTS = WURZEL / "constraints.txt"
EIGENES_PAKET = "bewerbungs-assistent"

#: Extras, die zur ausgelieferten Anwendung gehoeren (dev und das Sammel-Extra all nicht).
AUSGELIEFERTE_EXTRAS = ("scraper", "docs", "export", "email")

#: Lizenzfamilien mit Pflichten bei der Weitergabe; Reihenfolge: das laengste Wort zuerst (LGPL vor GPL).
COPYLEFT = ("AGPL", "LGPL", "GPL", "MPL", "EPL")


def name_normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _anforderung_name(zeile: str) -> str:
    return name_normal(re.split(r"[\s<>=!~;\[(,]", zeile.strip(), maxsplit=1)[0])


def anforderungen(extras=AUSGELIEFERTE_EXTRAS, pyproject: Path | None = None) -> dict[str, tuple[str, str]]:
    """Paketname -> (Herkunft, Versionsangabe) aus `pyproject.toml`; Herkunft ist "Kern" oder der Name des Extras."""
    import tomllib
    daten = tomllib.loads((pyproject or WURZEL / "pyproject.toml").read_text(encoding="utf-8"))
    projekt = daten["project"]
    erg: dict[str, tuple[str, str]] = {}
    for zeile in projekt.get("dependencies", []):
        erg.setdefault(_anforderung_name(zeile), ("Kern", zeile))
    for extra in extras:
        for zeile in projekt.get("optional-dependencies", {}).get(extra, []):
            erg.setdefault(_anforderung_name(zeile), (extra, zeile))
    return erg


def direkte_abhaengigkeiten(pyproject: Path | None = None) -> dict[str, str]:
    """Paketname -> Herkunft der AUSGELIEFERTEN Abhaengigkeiten (ohne dev)."""
    return {n: h for n, (h, _z) in anforderungen(pyproject=pyproject).items()}


def lizenz_familie(text: str) -> str:
    """Die Copyleft-Familie in einem Lizenztext ("LGPL", "GPL", ...) oder "" fuer freizuegig/unbekannt."""
    t = (text or "").upper().replace("LESSER GENERAL PUBLIC", "LGPL").replace("AFFERO GENERAL PUBLIC", "AGPL")
    t = t.replace("GENERAL PUBLIC LICENSE", "GPL").replace("MOZILLA PUBLIC", "MPL").replace("ECLIPSE PUBLIC", "EPL")
    for fam in COPYLEFT:
        if re.search(rf"(?<![A-Z]){fam}(?![A-Z])", t):
            return fam
    return ""


def installierte_lizenz(paket: str) -> str | None:
    """Lizenzangaben eines installierten Pakets als ein Text (Ausdruck, erste Zeile des Feldes, Klassifikatoren)."""
    try:
        m = md.metadata(paket)
    except md.PackageNotFoundError:
        return None
    teile = [m.get("License-Expression") or "", (m.get("License") or "").strip().splitlines()[0:1]]
    teile = [teile[0], teile[1][0] if teile[1] else ""]
    teile += [c.split("::")[-1].strip() for c in (m.get_all("Classifier") or []) if c.startswith("License ::")]
    return " | ".join(t for t in teile if t)


def mitgezogene_abhaengigkeiten(direkt) -> dict[str, str]:
    """Installierte Pakete, die die direkten Abhaengigkeiten mitbringen: Name -> ueber welches direkte Paket.

    Umgebungsmarken (Plattform, Extras) werden ausgewertet; was nicht installiert ist, faellt heraus."""
    from packaging.requirements import Requirement
    erg: dict[str, str] = {}
    offen = [(d, d) for d in direkt]
    gesehen = set(direkt)
    while offen:
        paket, wurzel = offen.pop()
        try:
            anforderungen = md.requires(paket) or []
        except md.PackageNotFoundError:
            continue
        for zeile in anforderungen:
            try:
                req = Requirement(zeile)
            except Exception:  # noqa: BLE001
                continue
            if req.marker is not None and not req.marker.evaluate({"extra": ""}):
                continue
            n = name_normal(req.name)
            if n in gesehen:
                continue
            try:
                md.metadata(n)
            except md.PackageNotFoundError:
                continue
            gesehen.add(n)
            erg[n] = wurzel
            offen.append((n, wurzel))
    return erg


def tabelle_lesen(pfad: Path | None = None) -> dict[str, dict]:
    """Zeilen der Tabellen in LIZENZEN.md: Paket -> {lizenz, bewertung, abschnitt}."""
    erg: dict[str, dict] = {}
    abschnitt = ""
    for zeile in (pfad or LIZENZEN_MD).read_text(encoding="utf-8").splitlines():
        if zeile.startswith("## "):
            abschnitt = zeile[3:].strip()
            continue
        if not zeile.startswith("| `"):
            continue
        zellen = [z.strip() for z in zeile.strip().strip("|").split("|")]
        paket = name_normal(zellen[0].strip("`"))
        erg[paket] = {"lizenz": zellen[1] if len(zellen) > 1 else "",
                      "bewertung": zellen[-1] if len(zellen) > 2 else "", "abschnitt": abschnitt}
    return erg


def constraints_lesen(pfad: Path | None = None) -> dict[str, str]:
    """`name==version`-Zeilen der constraints.txt: Name -> Version."""
    erg: dict[str, str] = {}
    for zeile in (pfad or CONSTRAINTS).read_text(encoding="utf-8").splitlines():
        zeile = zeile.split("#", 1)[0].strip()
        if not zeile:
            continue
        name, _, version = zeile.partition("==")
        erg[name_normal(name)] = version.strip()
    return erg


def constraints_text() -> str:
    """constraints.txt aus der installierten Umgebung: ausgelieferte und Entwicklungs-Abhaengigkeiten samt allem,
    was sie mitbringen (nur, was installiert ist)."""
    alle = anforderungen(extras=AUSGELIEFERTE_EXTRAS + ("dev",))
    namen = set(alle) | set(mitgezogene_abhaengigkeiten(alle))
    namen.discard(EIGENES_PAKET)
    zeilen = []
    for n in sorted(namen):
        try:
            zeilen.append(f"{n}=={md.version(n)}")
        except md.PackageNotFoundError:
            continue
    kopf = [
        "# Versionen, mit denen die Suite zuletzt gruen lief (#1353). Erzeugt aus der gruenen Umgebung mit",
        "#     python scripts/abhaengigkeiten.py --constraints-schreiben",
        "# Nicht von Hand pflegen. Nutzung: pip install -c constraints.txt -e \".[all,dev]\"",
        "# Der Installer benutzt die Datei noch nicht (Begruendung: docs/LIZENZEN.md, Abschnitt \"Feste Versionen\").",
        f"# Erzeugt mit Python {sys.version_info.major}.{sys.version_info.minor} auf {sys.platform}.",
    ]
    return chr(10).join(kopf + zeilen) + chr(10)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--constraints-schreiben" in argv:
        CONSTRAINTS.write_bytes(constraints_text().encode("utf-8"))
        print(f"geschrieben: {CONSTRAINTS} ({len(constraints_lesen())} Pakete)")
        return 0
    direkt = direkte_abhaengigkeiten()
    print("Direkte Abhaengigkeiten:")
    for n, herkunft in sorted(direkt.items()):
        lz = installierte_lizenz(n)
        print(f"  {n:22} {herkunft:8} {lizenz_familie(lz or '') or '-':5} {lz if lz is not None else '(nicht installiert)'}")
    print("Mitgezogen (installiert):")
    for n, wurzel in sorted(mitgezogene_abhaengigkeiten(direkt).items()):
        lz = installierte_lizenz(n) or ""
        fam = lizenz_familie(lz)
        print(f"  {'!' if fam else ' '} {n:22} ueber {wurzel:18} {fam or '-':5} {lz[:70]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
