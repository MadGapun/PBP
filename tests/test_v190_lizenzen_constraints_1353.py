"""#1353: Lizenzuebersicht und feste Versionen bleiben bei den Abhaengigkeiten.

- `docs/LIZENZEN.md` nennt jede ausgelieferte Abhaengigkeit (pyproject: Kern und Extras ausser dev; Frontend:
  `dependencies` aus `frontend/package.json`) und keine, die es nicht mehr gibt.
- Ist ein Paket installiert, stimmt die Copyleft-Familie (GPL, LGPL, MPL ...) aus seinen Metadaten mit der Seite
  ueberein, in beide Richtungen. Ein mitgezogenes Paket mit Copyleft muss in der Seite stehen.
- `constraints.txt` haelt jede direkte Abhaengigkeit (auch dev) mit `==` fest, innerhalb der Grenzen aus pyproject.

Pfade relativ zu dieser Datei (DoD 8c).
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]


def _modul():
    spec = importlib.util.spec_from_file_location("abhaengigkeiten", ROOT / "scripts" / "abhaengigkeiten.py")
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


A = _modul()


def _abschnitt(tabelle, wort):
    return {n: z for n, z in tabelle.items() if wort in z["abschnitt"]}


# ------------------------------------------------------------ Lizenzen

def test_jede_python_abhaengigkeit_steht_in_der_uebersicht():
    tabelle = _abschnitt(A.tabelle_lesen(), "Direkte")
    direkt = A.direkte_abhaengigkeiten()
    assert len(direkt) >= 15
    assert sorted(set(direkt) - set(tabelle)) == [], "fehlt in docs/LIZENZEN.md"
    assert sorted(set(tabelle) - set(direkt)) == [], "steht in docs/LIZENZEN.md, ist aber keine Abhaengigkeit mehr"


def test_jede_frontend_abhaengigkeit_steht_in_der_uebersicht():
    paket = json.loads((ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))
    erwartet = {A.name_normal(n) for n in paket.get("dependencies", {})}
    tabelle = set(_abschnitt(A.tabelle_lesen(), "Dashboard"))
    assert erwartet == tabelle


def test_jede_zeile_hat_lizenz_und_copyleft_eine_bewertung():
    for name, zeile in A.tabelle_lesen().items():
        assert zeile["lizenz"], name
        if A.lizenz_familie(zeile["lizenz"]):
            assert len(zeile["bewertung"]) > 20, f"{name}: Copyleft ohne Bewertung"


def test_lizenzfamilie_stimmt_mit_den_installierten_metadaten():
    """Wechselt ein Paket zu einer Copyleft-Lizenz (oder weg davon), faellt es hier auf."""
    tabelle = A.tabelle_lesen()
    geprueft, abweichend = 0, []
    for name in A.direkte_abhaengigkeiten():
        installiert = A.installierte_lizenz(name)
        if installiert is None:
            continue
        geprueft += 1
        if A.lizenz_familie(installiert) != A.lizenz_familie(tabelle[name]["lizenz"]):
            abweichend.append(f"{name}: Metadaten {installiert!r}, Seite {tabelle[name]['lizenz']!r}")
    assert geprueft >= 8, "zu wenige Abhaengigkeiten installiert, die Pruefung saehe nichts"
    assert abweichend == []


def test_mitgezogene_copyleft_pakete_stehen_in_der_uebersicht():
    tabelle = _abschnitt(A.tabelle_lesen(), "Mitgezogen")
    fehlt = []
    for name in A.mitgezogene_abhaengigkeiten(A.direkte_abhaengigkeiten()):
        fam = A.lizenz_familie(A.installierte_lizenz(name) or "")
        if fam and (name not in tabelle or A.lizenz_familie(tabelle[name]["lizenz"]) != fam):
            fehlt.append(f"{name} ({fam})")
    assert fehlt == [], "Copyleft-Paket fehlt in docs/LIZENZEN.md, Abschnitt Mitgezogene: " + ", ".join(fehlt)


@pytest.mark.parametrize("text,familie", [
    ("GPL", "GPL"), ("LGPL-3.0-only", "LGPL"), ("GNU Lesser General Public License v3 (LGPLv3)", "LGPL"),
    ("MPL-2.0", "MPL"), ("MIT", ""), ("Apache-2.0 OR BSD-3-Clause", ""), ("Public Domain | GPL", "GPL"),
    ("GNU General Public License v3 (GPLv3)", "GPL"), ("PSF-2.0", ""),
])
def test_lizenzfamilie_erkennen(text, familie):
    """Beide Richtungen: GPL steckt nicht in LGPL, und freie Lizenzen gelten nicht als Copyleft."""
    assert A.lizenz_familie(text) == familie


# ------------------------------------------------------------ constraints.txt

def test_constraints_halten_jede_direkte_abhaengigkeit_fest():
    fest = A.constraints_lesen()
    alle = A.anforderungen(extras=A.AUSGELIEFERTE_EXTRAS + ("dev",))
    assert "pytest-xdist" in alle, "dev braucht pytest-xdist (#1353)"
    fehlt, ausserhalb = [], []
    for name, (_herkunft, zeile) in alle.items():
        if name not in fest:
            fehlt.append(name)
            continue
        if not Requirement(zeile).specifier.contains(Version(fest[name]), prereleases=True):
            ausserhalb.append(f"{name}=={fest[name]} passt nicht zu {zeile!r}")
    assert fehlt == [] and ausserhalb == []


def namen_der(zeilen):
    return [A.name_normal(z.partition("==")[0]) for z in zeilen]


def test_constraints_sind_feste_versionen_ohne_eigenes_paket():
    roh = [z.split("#", 1)[0].strip() for z in (ROOT / "constraints.txt").read_text(encoding="utf-8").splitlines()]
    zeilen = [z for z in roh if z]
    assert namen_der(zeilen) == sorted(namen_der(zeilen)), "sortiert, damit ein Vergleich zweier Staende lesbar bleibt"
    namen = namen_der(zeilen)
    assert len(namen) == len(set(namen))
    for z in zeilen:
        name, gleich, version = z.partition("==")
        assert gleich and version and Version(version), z
    assert A.EIGENES_PAKET not in namen
