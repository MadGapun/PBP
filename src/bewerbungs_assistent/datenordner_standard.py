"""Der Standard-Datenordner - an EINER Stelle (#1450).

Bis v1.8.13 rechneten drei Stellen den Ordner selbst aus, und unter Linux
und macOS kamen drei verschiedene heraus:

- `database.get_data_dir()`, `_setup_claude.py`, die Installer:
  `~/.bewerbungs-assistent` (richtig)
- `start_dashboard.py` (auch `Dashboard starten.command`): der Windows-Pfad
  ohne `LOCALAPPDATA`, also `~/BewerbungsAssistent/data`
- `logging_config.setup_logging()`: `~/.bewerbungs_assistent` (Unterstrich).
  Das Ergebnis schrieb es nach `BA_DATA_DIR`, die Datenbank folgte ihm.

Wer so startete, sah ein leeres Profil und arbeitete auf einem Nebenbestand.
Dieses Modul nutzt nur die Standardbibliothek: `start_dashboard.py` und das
Logging laden es, bevor irgendetwas anderes aus PBP geladen ist.

Installer-Skripte im Repository-Wurzelordner (`_setup_claude.py`) laufen ohne
das Paket und behalten eine eigene Kopie; ein Test haelt sie gleich.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def standard_datenordner() -> Path:
    """Der Datenordner ohne `BA_DATA_DIR`: Windows `%LOCALAPPDATA%\\BewerbungsAssistent\\data`,
    sonst `~/.bewerbungs-assistent`."""
    if sys.platform == "win32":
        basis = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(basis) / "BewerbungsAssistent" / "data"
    return Path.home() / ".bewerbungs-assistent"


def datenordner() -> Path:
    """`BA_DATA_DIR`, wenn gesetzt, sonst der Standard (ohne Anlegen, ohne die #380-Korrektur)."""
    env = os.environ.get("BA_DATA_DIR")
    return Path(env) if env else standard_datenordner()


def fehlwege() -> list[Path]:
    """Ordner, in die die fehlerhaften Startwege bis v1.8.13 schrieben (nur ausserhalb von Windows)."""
    if sys.platform == "win32":
        return []
    home = Path.home()
    return [home / "BewerbungsAssistent" / "data", home / ".bewerbungs_assistent"]


def nebenbestaende(aktiv: Path | str | None = None) -> list[Path]:
    """Fehlweg-Ordner mit einer eigenen `pbp.db`, die nicht der aktive Ordner sind.

    Wer bis v1.8.13 ueber `Dashboard starten.command` oder von Hand gestartet
    hat, hat dort womoeglich Eintraege, die im Hauptbestand fehlen. PBP
    loescht und verschiebt nichts davon - es nennt den Ordner."""
    try:
        ziel = Path(aktiv if aktiv is not None else datenordner()).resolve()
    except OSError:
        return []
    treffer = []
    for ordner in fehlwege():
        try:
            if ordner.resolve() != ziel and (ordner / "pbp.db").is_file():
                treffer.append(ordner)
        except OSError:
            continue
    return treffer


def nebenbestand_hinweis(aktiv: Path | str | None = None) -> str:
    """Ein Satz fuer Menschen, wenn es einen Nebenbestand gibt; sonst leer."""
    neben = nebenbestaende(aktiv)
    if not neben:
        return ""
    orte = ", ".join(str(o) for o in neben)
    return (f"Hinweis: Neben deinen Daten in {Path(aktiv) if aktiv else datenordner()} liegt ein zweiter "
            f"PBP-Bestand in {orte}. Ältere Versionen haben ihn angelegt, wenn PBP über "
            "„Dashboard starten.command“ oder von Hand gestartet wurde. Was du dort eingetragen hast, "
            "fehlt in deinen Daten. PBP lässt den Ordner unverändert; eine Anleitung zum Übernehmen "
            "steht im Wiki unter FAQ.")
