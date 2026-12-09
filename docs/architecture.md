# So ist PBP gebaut

Diese Seite beschreibt den Aufbau, wie er im Code steht, ohne Zahlen, die mit jedem Release veralten. Was sich wann
geändert hat, steht im `CHANGELOG.md`; was als Nächstes kommt, im [Master-Plan](https://github.com/MadGapun/PBP/wiki/Master-Plan).
Anwenderhilfe gibt es im [Wiki](https://github.com/MadGapun/PBP/wiki).

## Überblick

PBP (Persönliches Bewerbungs-Portal) läuft lokal auf dem Rechner des Menschen, der sich bewirbt. Zwei Wege führen
zu denselben Daten:

```text
Claude Desktop / Claude Code            Browser (http://localhost:8200)
        │ MCP über stdio                         │ REST + React-Oberfläche
        ▼                                        ▼
  server.py (FastMCP 3)                   dashboard.py (FastAPI)
        │                                        │
        ├── tools/      Werkzeuge                │
        ├── prompts.py  geführte Abläufe         │
        └── resources.py                         │
                    \                           /
                     services/  gemeinsame Fachlogik
                              │
                     database.py  SQLite (WAL) im Datenordner
```

PBP ist auch ohne Claude bedienbar: was ein Werkzeug kann, soll es auch im Dashboard geben (Dashboard-Parität).

## Ordner

| Ort | Inhalt |
|---|---|
| `src/bewerbungs_assistent/server.py` | Composition Root: Logging, Datenbank, FastMCP, Registrierung von Werkzeugen, Prompts und Resources, Start des Dashboards im Hintergrund |
| `src/bewerbungs_assistent/tools/` | die MCP-Werkzeuge, nach Fachgebiet (Profil, Dokumente, Stellen, Bewerbungen, Analyse, Export, Suche, Abläufe, Elwosa, Update, Speicher, Firmen, Mail-Ordner, Komponenten ...) |
| `src/bewerbungs_assistent/services/` | Fachlogik, die Werkzeuge und Dashboard gemeinsam nutzen (eine Frage, eine Funktion) |
| `src/bewerbungs_assistent/services/werkzeug_katalog.py` | Tags, Kurzbeschreibungen und Expertenmodus der Werkzeuge |
| `src/bewerbungs_assistent/prompts.py`, `services/prompt_katalog.py` | geführte Abläufe (Ersterfassung, Jobsuche, Bewerbung, Interview ...) |
| `src/bewerbungs_assistent/dashboard.py` | FastAPI-App: REST-Schnittstelle und die gebaute Oberfläche aus `static/dashboard/` |
| `src/bewerbungs_assistent/database.py` | Schema, Migrationen, Zugriffe; `SCHEMA_VERSION` nennt den Stand |
| `src/bewerbungs_assistent/job_scraper/` | Stellenquellen (Jobportale, Feeds, Browser-Übergaben) und das Punkte-Scoring |
| `src/bewerbungs_assistent/export*.py` | Lebenslauf, Anschreiben und Bewerbungsbericht als PDF/DOCX |
| `src/bewerbungs_assistent_boot/` | Startbaustein des Auto-Updates (nur Standardbibliothek, eingefrorener Vertrag) |
| `frontend/` | React-Oberfläche (Vite, Tailwind); Node-Tests unter `frontend/src/lib/*.test.mjs` |
| `installer/`, `INSTALLIEREN.bat`, `INSTALLIEREN.command` | Installation und Deinstallation für Windows, macOS und Linux |
| `scripts/` | Release-, Prüf- und Pflegeskripte (PII-Prüfer, Werkzeuginventar, Update-Archiv ...) |
| `tests/` | pytest-Suite; `tests/conftest.py` isoliert jede Datenbank über `BA_DATA_DIR` |

## Regeln, die der Aufbau trägt

- **Eine Schnittstelle zu den Daten.** Claude schreibt nie direkt in die Datenbank; alle Änderungen laufen über
  Werkzeuge oder die REST-Schnittstelle, damit Verlauf, Zähler und Lerneffekte stimmen.
- **Schema nur additiv.** Neue Tabellen und Spalten entstehen idempotent beim Start (`initialize()`), damit stabile
  Linie und Vorabversion dieselbe Datenbank lesen. Eine neue Tabelle braucht einen Löschbereich.
- **Expertenmodus.** Wartungs- und Entwicklerwerkzeuge sind ohne ihn unsichtbar; Texte nennen sie nur mit dem Zusatz
  „im Expertenmodus“.
- **Auto-Update.** Unter Windows liegen Fassungen nebeneinander (`app\versions\<fassung>\`); der Startbaustein wählt
  die aktuelle und fällt bei einem Fehler auf die vorige zurück. Updates sind signiert und werden vor dem Umschalten
  selbst getestet.
- **Lokal zuerst.** Daten bleiben auf dem Rechner; welche Anfragen nach draußen gehen, steht in `SECURITY.md`.

## Datenordner

- Windows: `%LOCALAPPDATA%\BewerbungsAssistent\data\` (darin `pbp.db`, Dokumente, Sicherungen, Protokolle)
- macOS und Linux: `~/.bewerbungs-assistent/`
- abweichend über die Umgebungsvariable `BA_DATA_DIR` (Tests und Prüfläufe setzen sie immer)

Den Ort rechnet nur `datenordner_standard.py` aus.

## Tests

- Python: `.venv/Scripts/python.exe -m pytest` (Windows) bzw. `.venv/bin/python -m pytest`; FastMCP 3 ist Pflicht.
- Node: `cd frontend && pnpm test` startet alle Node-Tests (`frontend/node-tests.mjs`).
- Die CI (`.github/workflows/tests.yml`) läuft auf `main` und Pull Requests, dazu eine Windows-Probe des Installers.
