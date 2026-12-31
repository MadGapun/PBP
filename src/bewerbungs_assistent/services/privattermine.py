"""Privattermine und Abwesenheiten ohne Bewerbung (#1496).

Ein Privattermin ist eine Zeile in `application_meetings` mit
`is_private = 1`. Eine Bewerbung braucht er nicht (die Spalte war nie
Pflicht). Ein Zeitraum steht als Beginn (`meeting_date`) und Ende
(`meeting_end`); ein reines Datum ist ganztaegig, das Ende eines
ganztaegigen Zeitraums ist der LETZTE Tag (inklusive).

Abgrenzung: `termin_dubletten` prueft Bewerbungstermine je Bewerbung im
+/-30-Minuten-Fenster; hier geht es um Zeitraeume ohne Bewerbung. Beide
Module existieren nebeneinander (Lehre 8d).

Privattermine zaehlen NIE in Statistik, Aufwand und Bericht. Die Leser,
die das sicherstellen, filtern auf `is_private` (Aufwand, Datenbestand)
oder lesen nur Termine mit Bewerbung (Zeitverlauf, Rohdaten, Nachweis).
"""
from __future__ import annotations

from datetime import datetime, timedelta

from . import termin_zeit

# Status, die einen Zeitraum NICHT mehr blockieren.
_NICHT_BLOCKIEREND = ("abgesagt",)


def zeitraum(beginn: str, ende: str | None = None) -> tuple[datetime, datetime]:
    """(von, bis) als halboffenes Intervall [von, bis).

    Ganztaegig: von = 00:00 des ersten Tags, bis = 00:00 des Tags NACH dem
    letzten. Ohne Ende: ein ganzer Tag (ganztaegig) bzw. eine Stunde.
    """
    b = str(beginn or "").strip()
    e = str(ende or "").strip()
    if termin_zeit.ist_ganztaegig(b):
        von = datetime.strptime(b, "%Y-%m-%d")
    else:
        von = datetime.fromisoformat(b)
    if not e:
        bis = von + (timedelta(days=1) if termin_zeit.ist_ganztaegig(b) else timedelta(hours=1))
    elif termin_zeit.ist_ganztaegig(e):
        bis = datetime.strptime(e, "%Y-%m-%d") + timedelta(days=1)
    else:
        bis = datetime.fromisoformat(e)
    if bis <= von:
        bis = von + (timedelta(days=1) if termin_zeit.ist_ganztaegig(b) else timedelta(hours=1))
    return von, bis


def _ueberlappt(a: tuple, b: tuple) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def _private_zeilen(db, ausser_id: str = "") -> list[dict]:
    pid = db.get_active_profile_id()
    rows = db.connect().execute(
        "SELECT * FROM application_meetings WHERE COALESCE(is_private, 0) = 1 "
        "AND (profile_id=? OR profile_id IS NULL) AND id != ?",
        (pid, ausser_id or "")).fetchall()
    return [dict(r) for r in rows if (r["status"] or "") not in _NICHT_BLOCKIEREND]


def ueberschneidungen(db, beginn: str, ende: str | None = None,
                      ausser_id: str = "") -> list[dict]:
    """Private Zeitraeume, die [beginn, ende) beruehren."""
    try:
        ziel = zeitraum(beginn, ende)
    except ValueError:
        return []
    treffer = []
    for z in _private_zeilen(db, ausser_id):
        try:
            if _ueberlappt(ziel, zeitraum(z["meeting_date"], z.get("meeting_end"))):
                treffer.append(z)
        except ValueError:
            continue
    return treffer


def dublette(db, titel: str, beginn: str, ende: str | None = None,
             ausser_id: str = "") -> dict | None:
    """Ein Privattermin mit gleichem Titel (ohne Gross/Klein) und
    ueberlappendem Zeitraum, sonst None."""
    soll = (titel or "").strip().casefold()
    for z in ueberschneidungen(db, beginn, ende, ausser_id):
        if (z.get("title") or "").strip().casefold() == soll:
            return z
    return None


def kurz(z: dict) -> dict:
    """Die Angaben, die Claude und das Dashboard zu einem Privattermin zeigen."""
    return {
        "meeting_id": z.get("id"),
        "titel": z.get("title"),
        "von": z.get("meeting_date"),
        "bis": z.get("meeting_end") or z.get("meeting_date"),
        "status": z.get("status"),
    }


def warnung_bei_bewerbungstermin(db, beginn: str, ende: str | None = None,
                                 dauer_min=None) -> str | None:
    """Ein Satz, wenn ein Bewerbungstermin in einen privaten Zeitraum faellt.

    Blockiert nie: ein Gespraech waehrend des Urlaubs kann gewollt sein.
    """
    if not ende and dauer_min and not termin_zeit.ist_ganztaegig(beginn):
        try:
            ende = termin_zeit._format(
                datetime.fromisoformat(beginn) + timedelta(minutes=int(dauer_min)))
        except (TypeError, ValueError):
            ende = None
    treffer = ueberschneidungen(db, beginn, ende)
    if not treffer:
        return None
    z = treffer[0]
    bis = z.get("meeting_end") or z.get("meeting_date")
    return (f"Achtung: Der Termin fällt in deinen privaten Zeitraum "
            f"„{z.get('title')}“ ({termin_zeit.lesbar(z.get('meeting_date'))} bis "
            f"{termin_zeit.lesbar(bis)}). Angelegt ist er trotzdem.")
