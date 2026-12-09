# Lizenzen der mitgelieferten Pakete

PBP selbst steht unter der MIT-Lizenz (`LICENSE`). PBP benutzt fremde Pakete; der Installer lädt sie beim Einrichten
aus dem Python-Paketverzeichnis (PyPI) auf den Rechner. Das Dashboard enthält dazu einige JavaScript-Bibliotheken und
eine Schrift, die im Programmpaket selbst liegen.

Diese Übersicht ist keine Rechtsberatung. Sie hält fest, welche Lizenzen dabei sind, und wo eine Lizenz Pflichten bei
der Weitergabe mitbringt (Copyleft: GPL, LGPL, MPL).

Der Test `tests/test_v190_lizenzen_constraints_1353.py` hält diese Seite gegen die Abhängigkeiten in `pyproject.toml`
und `frontend/package.json`: fehlt ein Paket, steht eines zu viel da, oder hat ein installiertes Paket laut seinen
Metadaten eine andere Lizenzfamilie als hier, wird er rot. Den Bericht über die installierte Umgebung liefert
`python scripts/abhaengigkeiten.py`.

## Direkte Abhängigkeiten (Python)

| Paket | Lizenz | Wofür in PBP | Bewertung |
|---|---|---|---|
| `fastmcp` | Apache-2.0 | Verbindung zu Claude (MCP-Server) | frei, Hinweis auf Lizenz und Änderungen bei Weitergabe |
| `uvicorn` | BSD-3-Clause | Webserver des Dashboards | frei |
| `fastapi` | MIT | Schnittstelle des Dashboards | frei |
| `python-multipart` | Apache-2.0 | Datei-Upload im Dashboard | frei |
| `httpx` | BSD-3-Clause | Abrufe aus dem Netz | frei |
| `geopy` | MIT | Entfernungen zu Arbeitsorten | frei |
| `beautifulsoup4` | MIT | Stellenanzeigen lesen | frei |
| `lxml` | BSD-3-Clause | Stellenanzeigen lesen | frei |
| `python-jobspy` | MIT | Jobsuche auf großen Portalen | frei |
| `playwright` | Apache-2.0 | Browser-Suchläufe | frei; der Browser selbst (Chromium) wird getrennt geladen |
| `python-docx` | MIT | Word-Dateien schreiben und lesen | frei |
| `pypdf` | BSD-3-Clause | PDF lesen | frei |
| `fpdf2` | LGPL-3.0-only | PDF schreiben (Lebenslauf, Bericht) | Copyleft (schwach): PBP benutzt das Paket unverändert als eigenständige Bibliothek und liefert es nicht selbst aus; wer PBP samt installierter Pakete weitergibt, muss den Lizenztext beilegen und den Austausch der Bibliothek ermöglichen |
| `matplotlib` | PSF-basiert (Matplotlib License) | Diagramme im Bericht | frei |
| `pypdfium2` | Apache-2.0 / BSD-3-Clause | Seiten eingescannter PDFs als Bild | frei; bringt PDFium mit (BSD-3-Clause und Apache-2.0) |
| `pillow` | MIT-CMU | Bilder für die Texterkennung | frei |
| `openpyxl` | MIT | Excel-Export | frei |
| `extract-msg` | GPL-3.0-only | Outlook-Nachrichten (.msg) lesen | Copyleft (stark): optional (Extra `email`), PBP liefert es nicht selbst aus, der Installer lädt es von PyPI; wer PBP samt installierter Pakete weitergibt, gibt GPL-Code weiter und muss dessen Bedingungen erfüllen (Lizenztext, Quelltext). Ohne das Paket fehlt nur das Lesen von .msg-Dateien |
| `icalendar` | BSD-2-Clause | Termine als Kalenderdatei | frei |

## Mitgezogene Pakete mit Copyleft (Python)

Pakete, die eine direkte Abhängigkeit mitbringt. Aufgeführt sind nur die mit Copyleft-Lizenz; alle übrigen
(rund 90, MIT, BSD, Apache-2.0, PSF) nennt `python scripts/abhaengigkeiten.py`.

| Paket | Lizenz | Kommt über | Bewertung |
|---|---|---|---|
| `certifi` | MPL-2.0 | `httpx`, `requests` | Copyleft auf Dateiebene: unverändert benutzt, keine Pflicht über den Lizenzhinweis hinaus |
| `docutils` | Public Domain / BSD-2-Clause / GPL (einzelne Dateien) | `fastmcp` | der Kern ist gemeinfrei; GPL betrifft einzelne Hilfsdateien, die PBP nicht benutzt |
| `pcodedmp` | GPL-3.0 | `extract-msg` | wie `extract-msg`: nur mit dem Extra `email` |
| `rtfde` | LGPL-3.0 | `extract-msg` | wie `extract-msg`: nur mit dem Extra `email` |

## Im Dashboard ausgeliefert (JavaScript, Schrift)

Diese Teile liegen gebaut im Programmpaket (`static/dashboard`) und werden mit PBP weitergegeben.

| Paket | Lizenz | Wofür in PBP | Bewertung |
|---|---|---|---|
| `react` | MIT | Oberfläche | frei, Lizenzhinweis im gebauten Paket |
| `react-dom` | MIT | Oberfläche | frei |
| `recharts` | MIT | Diagramme der Statistik | frei |
| `lucide-react` | ISC | Symbole | frei |
| `@fontsource/inter` | OFL-1.1 | Schrift Inter (im Paket statt aus dem Netz) | frei, auch zur Weitergabe; die Schrift darf nicht allein verkauft werden |

## Feste Versionen (`constraints.txt`)

`constraints.txt` hält die Versionen fest, mit denen die Suite zuletzt grün lief (erzeugt mit
`python scripts/abhaengigkeiten.py --constraints-schreiben`). Entwickler und Prüfläufe installieren damit
reproduzierbar: `pip install -c constraints.txt -e ".[all,dev]"`.

Der Installer benutzt die Datei noch nicht. Gründe:

- Die Versionen stammen aus einer Umgebung (Windows, Python 3.13). Der Installer läuft auch unter macOS mit dem
  Python des Menschen (ab 3.11) und unter Linux; für eine feste Version gibt es dort nicht immer ein fertiges Paket,
  dann bricht die Einrichtung ab oder übersetzt Quelltext.
- Wer neu über eine bestehende Installation installiert, bekäme Pakete auf die festen Versionen zurückgesetzt.
- Dafür braucht es einen Lauf der Suite auf jedem Betriebssystem mit genau diesen Versionen und einen regelmäßigen
  Lauf mit den neuesten Versionen, der Brüche vorab meldet. Beides ist eine Entscheidung des Inhabers (Windows-Lauf).
