"""#1356: Waechter fuer die Anwenderseiten des Wikis (keine Issue-Nummern, keine Versionsgeschichte im Fliesstext).

Geprueft gegen ein kleines Muster-Verzeichnis in beide Richtungen: ein Anstieg endet mit Exit 1, ein gleicher oder
gesunkener Stand mit 0. Dazu Faelle, die NICHT zaehlen duerfen (Codeblock, Kasten "Was ist neu?", Kurznamen, Daten,
"B2-Englisch", "Strg+F5"), und die Registrierung: die Anwenderseiten sind die Seiten der Hilfe.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SKRIPT = Path(__file__).resolve().parent.parent / "scripts" / "wiki_anwenderseiten_pruefen.py"


def _laden():
    spec = importlib.util.spec_from_file_location("wiki_anwenderseiten_pruefen", SKRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["wiki_anwenderseiten_pruefen"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def w():
    return _laden()


def _seite(ordner: Path, name: str, text: str) -> None:
    (ordner / f"{name}.md").write_bytes(text.encode("utf-8"))


SAUBER = "# Stellen\n\nDu siehst hier deine Stellen. Klick auf eine Karte.\n"
MIT_GESCHICHTE = (
    "# Stellen\n\nSeit v1.7.120 gilt das (#1234). Bis 1.8.0 war es anders.\n"
    "Siehe https://github.com/MadGapun/PBP/issues/99 und (G71).\n"
)


@pytest.mark.parametrize(
    "text, erwartet",
    [
        (SAUBER, (0, 0)),
        (MIT_GESCHICHTE, (2, 3)),
        ("Mit beta.93 kam das.\n", (0, 1)),
        ("Ab 1.8.3 lassen sich Gruende abschalten.\n", (0, 1)),
    ],
)
def test_zaehlen_findet_nummern_und_versionen(w, text, erwartet):
    assert w.zaehlen(text) == erwartet


@pytest.mark.parametrize(
    "text",
    [
        "```\nSeit v1.7.120 (#1234)\n```\n",  # Codeblock
        "Der Kurzname (8.3) ist kein Problem.\n",
        "Am 19.10.2026 gemessen, um 14.30 Uhr.\n",
        "Englisch auf B2-Niveau, neu laden mit Strg+F5.\n",
        "Die Datei `pbp-1.8.0.zip` laden.\n",  # Inline-Code ohne Nummer
        "Die Gruppe hat 12 Leute; Seite 1.\n",
    ],
)
def test_was_nicht_zaehlt(w, text):
    assert w.zaehlen(text) == (0, 0)


def test_kasten_am_ende_zaehlt_versionen_nicht_aber_nummern(w):
    text = SAUBER + "\n## Was ist neu?\n\n- **1.8.3:** Standardgruende abschalten.\n- **1.8.4:** zurueckholen.\n"
    assert w.zaehlen(text) == (0, 0)
    assert w.zaehlen(text + "- siehe #1297\n") == (1, 0)
    # Nach dem Kasten beginnt wieder normaler Text
    assert w.zaehlen(text + "\n## Weiter\n\nSeit v1.7.1 so.\n") == (0, 1)


def test_anstieg_ist_ein_verstoss_gleich_oder_weniger_nicht(w, tmp_path):
    _seite(tmp_path, "Tab-Stellen", MIT_GESCHICHTE)
    hoechst = {"Tab-Stellen": (2, 3)}
    assert w.pruefen(tmp_path, hoechst, ["Tab-Stellen"])[0] == []
    _seite(tmp_path, "Tab-Stellen", SAUBER)
    verstoesse, stand = w.pruefen(tmp_path, hoechst, ["Tab-Stellen"])
    assert verstoesse == [] and stand == {"Tab-Stellen": (0, 0)}
    _seite(tmp_path, "Tab-Stellen", MIT_GESCHICHTE + "Seit v1.8.9 neu.\n")
    verstoesse, _ = w.pruefen(tmp_path, hoechst, ["Tab-Stellen"])
    assert len(verstoesse) == 1 and "Versionsmarken" in verstoesse[0]


def test_neue_seite_ohne_eintrag_startet_bei_null(w, tmp_path):
    _seite(tmp_path, "Neu", "Bis v1.7.3 anders.\n")
    assert w.pruefen(tmp_path, {}, ["Neu"])[0]
    _seite(tmp_path, "Neu", SAUBER)
    assert w.pruefen(tmp_path, {}, ["Neu"])[0] == []


def test_fehlende_seite_ist_ein_verstoss(w, tmp_path):
    verstoesse, _ = w.pruefen(tmp_path, {}, ["Gibt-es-nicht"])
    assert verstoesse and "fehlt" in verstoesse[0]


def test_main_exit_codes(w, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(w, "anwenderseiten", lambda: ["Tab-Stellen"])
    monkeypatch.setattr(w, "HOECHSTWERTE", {"Tab-Stellen": (0, 0)})
    _seite(tmp_path, "Tab-Stellen", SAUBER)
    assert w.main([str(tmp_path)]) == 0
    _seite(tmp_path, "Tab-Stellen", MIT_GESCHICHTE)
    assert w.main([str(tmp_path)]) == 1
    assert "Tab-Stellen" in capsys.readouterr().out


def test_gegenprobe_ohne_versionsmuster_bleibt_ein_anstieg_unbemerkt(w, tmp_path, monkeypatch):
    """Baut man die Muster aus, faellt der Anstieg nicht mehr auf: die Muster tragen den Waechter."""
    _seite(tmp_path, "Tab-Stellen", "Seit v1.7.120 so.\n")
    assert w.pruefen(tmp_path, {}, ["Tab-Stellen"])[0]
    monkeypatch.setattr(w, "_VERSION", ())
    assert w.pruefen(tmp_path, {}, ["Tab-Stellen"])[0] == []


def test_anwenderseiten_sind_die_seiten_der_hilfe(w):
    sys.path.insert(0, str(SKRIPT.parent))
    from hilfe_wissen_bauen import WIKI_SEITEN

    seiten = w.anwenderseiten()
    assert set(WIKI_SEITEN) <= set(seiten)
    assert "Home" in seiten
    assert not any(s.startswith(("Plan-", "Master-Plan", "Roadmap")) for s in seiten)
    # Jede Anwenderseite hat einen Eintrag in der Tabelle (keine stillen Luecken)
    assert set(seiten) == set(w.HOECHSTWERTE)
