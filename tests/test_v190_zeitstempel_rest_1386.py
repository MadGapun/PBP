"""#1386 (Rest, 1.9.0-beta.2): die letzten Schreibstellen im Bewerbungsverlauf und die Leser, die noch nach Text ordneten.

Stand nach 1.8.7/#1399: `uhr.jetzt()` ist die eine Funktion, kein `datetime.now().isoformat()` mehr. Offen waren:

- SQLite-`datetime('now')` als gespeicherter Wert (Stellen-Abgleich, Stellenbeschreibung): UTC OHNE Zone. Die Leser
  halten einen Wert ohne Zone fuer Ortszeit; in Berlin lag so ein Eintrag ein bis zwei Stunden daneben.
- Ein vom Menschen korrigiertes Datum eines Verlaufseintrags wurde als Ortszeit ohne Zone gespeichert.
- "Gespraech erreicht" (`status_rueckweg.interview_erreicht`) und "Letzte Aktivitaet" (`get_extended_stats`)
  ordneten den Verlauf als Text.

Der Altbestand wird NICHT umgeschrieben; die Tests mischen beide Formen.
"""
from __future__ import annotations

import importlib
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
PAKET = ROOT / "src" / "bewerbungs_assistent"

from bewerbungs_assistent.services import uhr  # noqa: E402


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("BA_DATA_DIR", str(tmp_path))
    from bewerbungs_assistent import database as _database
    importlib.reload(_database)
    d = _database.Database()
    d.initialize()
    assert str(tmp_path) in str(d.db_path), f"DB nicht isoliert: {d.db_path}"
    d.save_profile({"name": "Muster Person"})
    try:
        yield d
    finally:
        d.close()


def _verlauf(db, aid, eintraege):
    """Verlauf von Hand: (status, event_date) in dieser Einfuege-Reihenfolge."""
    conn = db.connect()
    conn.execute("DELETE FROM application_events WHERE application_id=?", (aid,))
    for status, wann in eintraege:
        conn.execute("INSERT INTO application_events (application_id, status, event_date, notes) VALUES (?,?,?,?)",
                     (aid, status, wann, status))
    conn.commit()


# -- Schreiber --------------------------------------------------------------

def test_kein_sqlite_jetzt_als_gespeicherter_wert():
    """`datetime('now')` darf nur noch VERGLICHEN werden (WHERE x >= datetime('now', ...)), nie gespeichert."""
    funde = []
    for p in sorted(PAKET.rglob("*.py")):
        text = p.read_text(encoding="utf-8-sig")
        for m in re.finditer(r"datetime\(\s*'now'", text):
            davor = text[max(0, m.start() - 12):m.start()]
            if not re.search(r"[<>]=?\s*$", davor):
                funde.append(f"{p.relative_to(PAKET).as_posix()}:{text.count(chr(10), 0, m.start()) + 1}")
    assert funde == [], "datetime('now') ist UTC ohne Zone; gespeichert wird uhr.jetzt(): " + ", ".join(funde)


@pytest.mark.parametrize("eingabe,datum", [
    ("2026-04-15", "2026-04-15"), ("15.04.2026", "2026-04-15"), ("2026-04-15T09:30:00", "2026-04-15"),
])
def test_korrigiertes_datum_hat_dieselbe_form_wie_der_verlauf(db, eingabe, datum):
    aid = db.add_application({"title": "Planer", "company": "Musterbetrieb GmbH", "status": "beworben"})
    eid = db.connect().execute("SELECT id FROM application_events WHERE application_id=?", (aid,)).fetchone()[0]
    erg = db.update_application_event_date(eid, eingabe, app_id=aid)
    assert erg["status"] == "ok", erg
    gespeichert = db.connect().execute("SELECT event_date FROM application_events WHERE id=?", (eid,)).fetchone()[0]
    assert gespeichert.endswith("+00:00"), gespeichert
    assert uhr.lokales_datum(gespeichert) == datum
    # die Uhrzeit des Menschen (Ortszeit) bleibt erhalten
    if "T09:30" in eingabe:
        assert uhr.zeitpunkt(gespeichert).astimezone().strftime("%H:%M") == "09:30"


def test_speicherform_ohne_zone_ist_ortszeit():
    lokal = datetime(2026, 11, 11, 20, 29, 3)
    assert uhr.speicherform(lokal) == lokal.astimezone().astimezone(timezone.utc).isoformat()
    assert uhr.speicherform(datetime(2026, 11, 11, 19, 30, tzinfo=timezone.utc)) == "2026-11-11T19:30:00+00:00"


# -- Leser mit gemischtem Altbestand ------------------------------------------
# 20:29+01:00 ist 19:29 UTC, also VOR 19:30+00:00 -- als Text stuende es danach. Mit festen Zonen ist der Fall in jeder
# Zeitzone des Rechners derselbe (auf dem CI-Runner gilt UTC).

FRUEH = "2026-11-11T20:29:03+01:00"
SPAET = "2026-11-11T19:30:00+00:00"


def test_gespraech_erreicht_ordnet_nach_zeitpunkt(db):
    from bewerbungs_assistent.services import status_rueckweg
    aid = db.add_application({"title": "Planer", "company": "Musterbetrieb GmbH", "status": "beworben"})
    # erst Gespraech (frueh), dann zurueck auf beworben (spaet) = Fehlgriff, kein Gespraech erreicht
    _verlauf(db, aid, [("interview", FRUEH), ("beworben", SPAET)])
    assert status_rueckweg.interview_erreicht(db.connect(), aid) is False
    _verlauf(db, aid, [("beworben", FRUEH), ("interview", SPAET)])
    assert status_rueckweg.interview_erreicht(db.connect(), aid) is True


def test_letzte_aktivitaet_ordnet_nach_zeitpunkt(db):
    aid = db.add_application({"title": "Planer", "company": "Musterbetrieb GmbH", "status": "beworben"})
    _verlauf(db, aid, [("beworben", SPAET), ("notiz", FRUEH)])
    letzte = db.get_extended_stats()["recent_activity"]
    assert [e["status"] for e in letzte] == ["beworben", "notiz"], letzte
    assert set(letzte[0]) == {"event_date", "status", "notes", "title", "company"}


def test_letzter_eintrag_und_letzte_notiz_bei_gemischtem_altbestand(db):
    from bewerbungs_assistent.services import bewerbung_stand
    aid = db.add_application({"title": "Planer", "company": "Musterbetrieb GmbH", "status": "beworben"})
    _verlauf(db, aid, [("notiz", SPAET), ("notiz", FRUEH)])
    conn = db.connect()
    conn.execute("UPDATE application_events SET notes='NEU' WHERE application_id=? AND event_date=?", (aid, SPAET))
    conn.execute("UPDATE application_events SET notes='ALT' WHERE application_id=? AND event_date=?", (aid, FRUEH))
    conn.commit()
    app = db.get_application(aid)
    assert bewerbung_stand.aktueller_stand(db, app)["letzter_eintrag"]["notiz"] == "NEU"
    assert next(a for a in db.get_applications() if a["id"] == aid)["last_note"] == "NEU"
    assert bewerbung_stand.aktueller_stand(db, app)["letzter_eintrag"]["datum"] == uhr.lokales_datum(SPAET)


def test_lokales_datum_vertraegt_altbestand():
    assert uhr.lokales_datum("2026-11-11") == "2026-11-11"
    assert uhr.lokales_datum("2026-11-11T20:29:03") == "2026-11-11"   # Ortszeit ohne Zone bleibt, wie sie ist
    assert uhr.lokales_datum("") == "" and uhr.lokales_datum(None) == ""
    assert uhr.lokales_datum("unlesbar-xyz") == "unlesbar-x"
