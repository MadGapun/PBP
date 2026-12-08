"""#798 Restpunkte 2 und 4.

2. `bewerbungsbericht_exportieren` ohne `art` erzeugt die Auswertung (wie der Knopf auf der Statistik-Seite);
   der alte Gesamtbericht nur noch mit `art='bericht'` oder als Excel.
4. Ein Test über alle fünf Ausgaben: Nachweis (PDF), Auswertung (PDF), Excel, Statistik-Seite
   (`/api/bericht/kennzahlen`) und `statistiken_abrufen` zeigen für denselben Zeitraum dieselben Bewerbungen
   und dieselben Zahlen.
Wegwerf-Datenbank, erfundene Firmen.
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import date, timedelta
from pathlib import Path

import pytest

HEUTE = date.today()
VON = (HEUTE - timedelta(days=60)).isoformat()
BIS = HEUTE.isoformat()


@pytest.fixture
def db(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent.database import Database
    d = Database(db_path=tmp_path / "test.db")
    d.initialize()
    assert str(tmp_path) in str(d.db_path), f"DB nicht isoliert: {d.db_path}"
    d.save_profile({"name": "Bericht Probe"})
    import bewerbungs_assistent.dashboard as dash
    dash._db = d
    yield d
    d.close()
    os.environ.pop("BA_DATA_DIR", None)


def _werkzeug(db, name, **args):
    from fastmcp import FastMCP
    from bewerbungs_assistent.tools import register_all
    mcp = FastMCP("t")
    register_all(mcp, db, logging.getLogger("t"))

    async def _run():
        tool = await mcp.get_tool(name)
        res = await tool.run(args)
        return res.structured_content if hasattr(res, "structured_content") else res
    erg = asyncio.run(_run())
    return erg["result"] if isinstance(erg, dict) and set(erg) == {"result"} else erg


def _bestand(db) -> tuple[list[str], list[str]]:
    """12 Bewerbungen im Zeitraum (3 mit Gespräch, 1 Angebot, 4 Absagen), 3 davor (abgeschlossen)."""
    drin, draussen = [], []
    verlauf = (["interview", "abgelehnt"], ["interview"], ["interview", "angebot"],
               ["abgelehnt"], ["abgelehnt"], ["abgelehnt"], ["abgelaufen"], ["zurueckgezogen"])
    for i in range(12):
        tag = (HEUTE - timedelta(days=5 + i * 4)).isoformat()
        titel = f"Imstelle{i:02d}"
        aid = db.add_application({"title": titel, "company": f"Beispielfirma {i} GmbH",
                                  "status": "beworben", "applied_at": tag})
        for st in (verlauf[i] if i < len(verlauf) else []):
            db.update_application_status(aid, st)
        drin.append(titel)
    for i in range(3):
        tag = (HEUTE - timedelta(days=200 + i)).isoformat()
        titel = f"Altstelle{i:02d}"
        aid = db.add_application({"title": titel, "company": "Fruehere Beispiel AG",
                                  "status": "beworben", "applied_at": tag})
        # Datum des Ereignisses vor dem Zeitraum: sonst stuende es zu Recht in der Chronik
        db.update_application_status(aid, "abgelehnt")
        db.connect().execute("UPDATE application_events SET event_date=? WHERE application_id=?", (tag, aid))
        db.connect().commit()
        draussen.append(titel)
    return drin, draussen


def _pdf_text(pfad) -> str:
    from pypdf import PdfReader
    return " ".join((s.extract_text() or "") for s in PdfReader(str(pfad)).pages)


def _excel_text(pfad) -> str:
    from openpyxl import load_workbook
    wb = load_workbook(str(pfad), read_only=True)
    return " ".join(str(c) for ws in wb.worksheets for row in ws.iter_rows(values_only=True)
                    for c in row if c is not None)


def test_ohne_art_entsteht_die_auswertung(db):
    _bestand(db)
    r = _werkzeug(db, "bewerbungsbericht_exportieren")
    assert r["art"] == "auswertung" and Path(r["datei"]).name.startswith("auswertung_"), r
    assert "Gesamtbericht" in r["nachricht"] or "art='bericht'" in r["nachricht"]
    alt = _werkzeug(db, "bewerbungsbericht_exportieren", art="bericht")
    assert Path(alt["datei"]).name.startswith("bewerbungsbericht_")
    xl = _werkzeug(db, "bewerbungsbericht_exportieren", format="excel")
    assert xl["format"] == "excel" and xl["datei"].endswith(".xlsx"), "Excel bleibt die Tabelle"


def test_fuenf_ausgaben_zeigen_dieselben_bewerbungen_und_zahlen(db):
    drin, draussen = _bestand(db)

    # 1 + 2: Nachweis und Auswertung als PDF
    nw = _werkzeug(db, "bewerbungsbericht_exportieren", art="nachweis", zeitraum_von=VON, zeitraum_bis=BIS)
    aw = _werkzeug(db, "bewerbungsbericht_exportieren", art="auswertung", zeitraum_von=VON, zeitraum_bis=BIS)
    # 3: Excel
    xl = _werkzeug(db, "bewerbungsbericht_exportieren", format="excel", zeitraum_von=VON, zeitraum_bis=BIS)
    # 4: Statistik-Seite
    from fastapi.testclient import TestClient
    import bewerbungs_assistent.dashboard as dash
    seite = TestClient(dash.app).get("/api/bericht/kennzahlen", params={"from": VON, "to": BIS}).json()
    # 5: statistiken_abrufen
    st = _werkzeug(db, "statistiken_abrufen", zeitraum_von=VON, zeitraum_bis=BIS)

    # dieselben Bewerbungen: alle aus dem Zeitraum, keine von davor
    texte = {"Nachweis": _pdf_text(nw["datei"]), "Auswertung": _pdf_text(aw["datei"]),
             "Excel": _excel_text(xl["datei"])}
    for name, text in texte.items():
        fehlen = [t for t in drin if t not in text]
        zuviel = [t for t in draussen if t in text]
        assert not fehlen and not zuviel, (name, fehlen, zuviel)
    assert nw["bewerbungen"] == aw["bewerbungen"] == xl["bewerbungen"] == len(drin)
    assert len(seite["bewerbungen"]) == len(drin)

    # dieselben Zahlen: Seite (= Auswertung) und statistiken_abrufen
    k = seite["kennzahlen"]
    q = st["quoten"]["zeitraum"]
    assert k["bewerbungen"]["wert"] == q["basis"] == st["total_applications"] == len(drin)
    assert k["mit_gespraech"]["anzahl"] == q["interview"] == st["interview_count_total"] == 3
    assert k["angebote"]["anzahl"] == q["angebot"] == 1
    assert k["absagen"]["anzahl"] == q["abgelehnt"] == 4
    assert k["versandet"]["anzahl"] == q["abgelaufen"] == 1
    assert k["zurueckgezogen"]["anzahl"] == q["zurueckgezogen"] == 1
    assert k["mit_gespraech"]["wert"] == st["interview_rate"] == 25.0
    assert k["absagen"]["wert"] == st["rejection_rate"]

    # die Kacheln der Auswertung tragen dieselben Zahlen ins PDF
    kacheln = {x["name"]: x["wert"] for x in seite["kacheln"]}
    assert kacheln["eingeladen"] == "3" and kacheln["Bewerbungen"] == str(len(drin))
