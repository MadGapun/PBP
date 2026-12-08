# AGENTS.md — PBP (Persönliches Bewerbungs-Portal)

Hinweise für KI-Assistenten, die an PBP arbeiten. Verbindlich für Claude Code ist `CLAUDE.md`; diese Datei fasst das
Wichtigste für alle anderen zusammen. Versionen und Zahlen stehen bewusst nicht hier, sondern in `CHANGELOG.md` und
`pyproject.toml` — eine Zahl, die nicht bei jedem Release neu geschrieben wird, ist nach dem ersten falsch.

- **Aufbau des Codes:** [docs/architecture.md](docs/architecture.md)
- **Planung:** [Master-Plan im Wiki](https://github.com/MadGapun/PBP/wiki/Master-Plan) — vor jeder Änderung lesen
- **Mitmachen:** [CONTRIBUTING.md](CONTRIBUTING.md)

## Projektübersicht

PBP ist ein lokaler MCP-Server für Claude Desktop mit einem eigenen Dashboard im Browser. Er begleitet die Jobsuche
vom Profil über die Stellensuche bis zum Bewerbungsverlauf — für Menschen ohne Technikwissen. Leitlinie:
**Benutzerführung zuerst**, jeder Ablauf führt zum nächsten logischen Schritt.

**Sprache:** Deutsch (sichtbare Texte mit echten Umlauten; Werte, Schlüssel und Werkzeugnamen in ASCII-Umschrift)
**Technik:** Python 3.11+, FastMCP 3.x, FastAPI, SQLite (WAL), React (Vite, Tailwind), Playwright

## Setup & Tests

```bash
python -m venv .venv
.venv/Scripts/python.exe -m pip install -e ".[all,dev]"   # macOS/Linux: .venv/bin/python
.venv/Scripts/python.exe -m playwright install chromium

# Tests: immer mit dem Python der .venv (FastMCP 3), nie mit einem System-Python
.venv/Scripts/python.exe -m pytest -q

# Node-Tests der Oberfläche (alle)
cd frontend && pnpm test
```

## Harte Regeln

- **Datenisolation in Tests:** jede Datenbank in Tests und Prüfskripten liegt unter `BA_DATA_DIR` (nicht
  `PBP_DATA_DIR`), und der Test prüft das nach dem Öffnen. Auch ein bloßer Import von `server` öffnet eine Datenbank.
- **Nie direkt in `pbp.db` schreiben.** Änderungen laufen über Werkzeuge oder die REST-Schnittstelle.
- **Keine echten Firmen- oder Personennamen** in Code, Tests, Issues, Commits (`python scripts/scrub_pii.py --check`).
- **Schema nur additiv**, neue Tabellen idempotent in `initialize()` und mit Löschbereich.
- **Absagegründe nur aus der Liste**, Punkte nie als Prozent, „unbekannt“ ist ein eigener Zustand.
- **Experten-Werkzeuge** nur mit dem Zusatz „im Expertenmodus“ nennen.

### Dashboard-Regeln (Epic #978, externer Design-Review 05./06.09.2026)

Beide Regeln haben dieselbe Wurzel: es gab keine Regel, nur Gewohnheit.
Jede neue Ansicht entschied erneut, ob eine Onboarding-Kennzahl noch
dazugehört und ob unter die Überschrift noch ein Erklärsatz muss — und
entschied es jedes Mal mit „ja". Deshalb stehen sie hier und als
prüfbare Funktionen in `frontend/src/lib/dashboardRegeln.js`.

- **Onboarding-Fortschritt nur im Onboarding (#974).** Anzeigen wie
  „% Profil vollständig" gehören auf die Profilseite und in die
  Readiness-Stufen `onboarding` und `profil_aufbauen`. Außerhalb davon
  sind sie Wiederholung. Wer eine neue Ansicht baut, fragt
  `readiness.stage` ab, statt die Kennzahl erneut einzublenden.
- **Eine Dashboard-Zeile besteht aus Titel, Datum oder Zahl und
  Herkunft (#984).** Ein Beschreibungssatz nur, wenn er eine
  Information trägt, die der Titel nicht hat. Ein Kicker
  (Bereichsüberschrift in Versalien) höchstens einmal je Block, nie je
  Karte. Einen Schalter zum Ausblenden von Hilfetexten gibt es nicht
  und wird es nicht geben — Zeilen, die einen bräuchten, gehören
  stattdessen weg.
- **Eine Information hat einen Ort.** Was außerhalb seines Ortes steht,
  ist Wiederholung. Empfehlungen entstehen aus konkreten Objekten
  (dieser Termin, diese Bewerbung), nicht aus Zählungen.

## Branches

- `main` — laufende Entwicklung der nächsten Linie; Pull Requests gehen gegen `main`.
- `hotfix/v1.8.N` — die stabile Linie, abgezweigt vom letzten stabilen Tag. Ein Fehler, der auch die stabile Version
  betrifft, gehört dorthin UND nach `main`.

## Dokumentation

1. **`README.md`** — Projektbeschreibung und Installation
2. **`CHANGELOG.md`** — Änderungsprotokoll aller Versionen
3. **`CONTRIBUTING.md`** — Beitragsrichtlinien
4. **`SECURITY.md`** — Sicherheitsrichtlinie und Datenflüsse
5. **`docs/architecture.md`** — So ist PBP gebaut
