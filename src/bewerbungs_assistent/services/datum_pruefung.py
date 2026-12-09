"""Plausible Daten: Bewerbungsdatum und Zeitraum einer Station (#1339, Punkte 1 und 5).

Eine Bewerbung mit Datum 2031 oder 1999 wurde ohne Rückfrage gespeichert; ein Tippfehler verschob Nachfass-Termine,
Statistik und Bericht, und ein falsches Datum wirkt wie ein richtiges. Diese EINE Prüfung gilt für alle Schreibwege
(Chat: `bewerbung_erstellen`, `bewerbung_bearbeiten`; Dashboard: Anlegen und Bearbeiten). Sie verbietet nichts: ein
Datum in der Zukunft oder mehr als zwei Jahre zurück führt zu einer Rückfrage, und mit der Bestätigung des Menschen
(`datum_bestaetigt`) wird es gespeichert.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Optional

#: So weit darf ein Bewerbungsdatum ohne Rückfrage zurückliegen.
JAHRE_ZURUECK = 2


def _als_datum(wert) -> Optional[date]:
    s = str(wert or "").strip()[:10]
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def rueckfrage(wert, heute: Optional[date] = None) -> str:
    """Leer, wenn das Datum plausibel ist (oder fehlt); sonst der Satz für die Rückfrage."""
    d = _als_datum(wert)
    if d is None:
        return ""
    heute = heute or date.today()
    if d > heute:
        return (f"Das Bewerbungsdatum {d:%d.%m.%Y} liegt in der Zukunft. Stimmt das? "
                "Ein Tippfehler verschiebt Nachfass-Termine und Statistik.")
    try:
        grenze = heute.replace(year=heute.year - JAHRE_ZURUECK)
    except ValueError:  # 29. Februar
        grenze = heute.replace(year=heute.year - JAHRE_ZURUECK, day=28)
    if d < grenze:
        return (f"Das Bewerbungsdatum {d:%d.%m.%Y} liegt mehr als {JAHRE_ZURUECK} Jahre zurück. Stimmt das? "
                "Ein Tippfehler verschiebt Nachfass-Termine und Statistik.")
    return ""


_TEIL = re.compile(r"^(\d{4})(?:-(\d{1,2})(?:-(\d{1,2}))?)?$|^(?:(\d{1,2})\.)?(\d{1,2})\.(\d{4})$")


def _teile(wert) -> Optional[tuple]:
    """'2020', '2020-03', '2020-03-15', '03.2020', '15.03.2020' -> (Jahr, Monat, Tag) mit None fuer Fehlendes."""
    m = _TEIL.match(str(wert or "").strip()[:10])
    if not m:
        return None
    if m.group(1):
        return (int(m.group(1)), int(m.group(2)) if m.group(2) else None, int(m.group(3)) if m.group(3) else None)
    return (int(m.group(6)), int(m.group(5)), int(m.group(4)) if m.group(4) else None)


def ende_vor_beginn(beginn, ende) -> str:
    """Leer, wenn Beginn und Ende zusammenpassen (oder eines fehlt); sonst der Satz für den Menschen (#1339, Punkt 5).

    Verglichen wird in der gröberen der beiden Angaben: '2020' gegen '2020-03' ist kein Widerspruch."""
    a, b = _teile(beginn), _teile(ende)
    if not a or not b:
        return ""
    for x, y in zip(a, b):
        if x is None or y is None:
            return ""
        if y < x:
            return (f"Das Ende ({str(ende).strip()}) liegt vor dem Beginn ({str(beginn).strip()}). "
                    "Bitte die beiden Angaben prüfen; gespeichert wurde nichts.")
        if y > x:
            return ""
    return ""


def station_fehler(db, felder: dict, position_id: str = "") -> str:
    """`ende_vor_beginn` fuer eine Berufsstation; beim Aendern fehlt die andere Seite aus dem Bestand."""
    beginn, ende = felder.get("start_date"), felder.get("end_date")
    if position_id and ("start_date" not in felder or "end_date" not in felder):
        r = db.connect().execute("SELECT start_date, end_date FROM positions WHERE id=?", (position_id,)).fetchone()
        if r:
            beginn = felder.get("start_date", r["start_date"])
            ende = felder.get("end_date", r["end_date"])
    return ende_vor_beginn(beginn, ende)
