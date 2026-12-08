"""Eine Form fuer Terminzeiten (#1102).

Termine wurden in der Form gespeichert, in der sie ankamen, und danach als
Text verglichen. `"2026-04-18 14:00" < "2026-04-18T09:30"` — ein Leerzeichen
sortiert vor `T`, also fehlte jeder Termin von heute in dieser Form bei den
kommenden. Eine Einladung mit Zeitzone (`...+00:00`) landete im Kalender
zwei Stunden zu frueh, weil der Export die Zone wegliess.

Die Regeln:

* Gespeichert wird **Ortszeit ohne Zone** als `YYYY-MM-DDTHH:MM`
  (Sekunden nur, wenn sie nicht 0 sind). Eine Angabe mit Zone wird in die
  Ortszeit umgerechnet — danach ist der Textvergleich richtig.
* Ein **reines Datum** ist ein ganztaegiger Termin und bleibt `YYYY-MM-DD`.
* Die deutsche Form `18.04.2026 14:00` wird umgewandelt.
* **Unlesbares wird abgewiesen**, nicht gespeichert (`ValueError`, der Satz
  nennt die erlaubten Formen). Ein Termin, den nichts einordnen kann, waere
  nie "kommend" und nie "vergangen".
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

FORMEN = "2026-04-18T14:00, 2026-04-18 14:00, 18.04.2026 14:00 oder 2026-04-18 (ganztägig)"

_DEUTSCH = re.compile(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})(?:[ ,T]+(\d{1,2}):(\d{2})(?::(\d{2}))?)?(?:\s*Uhr)?$")
_NUR_DATUM = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _format(dt: datetime) -> str:
    if dt.second:
        return dt.strftime("%Y-%m-%dT%H:%M:%S")
    return dt.strftime("%Y-%m-%dT%H:%M")


def ist_ganztaegig(wert) -> bool:
    return bool(_NUR_DATUM.match(str(wert or "").strip()))


def normalisieren(wert) -> str:
    """Die gespeicherte Form eines Terminzeitpunkts. Wirft ValueError."""
    text = str(wert or "").strip()
    if not text:
        raise ValueError("Kein Termindatum angegeben. Erlaubt: " + FORMEN)
    if _NUR_DATUM.match(text):
        try:
            datetime.strptime(text, "%Y-%m-%d")  # prueft das Datum selbst
        except ValueError:
            raise ValueError(f"„{text}“ ist kein gültiges Datum. Erlaubt: {FORMEN}")
        return text
    m = _DEUTSCH.match(text)
    if m:
        tag, monat, jahr, std, minute, sek = m.groups()
        try:
            dt = datetime(int(jahr), int(monat), int(tag),
                          int(std or 0), int(minute or 0), int(sek or 0))
        except ValueError:
            raise ValueError(f"„{text}“ ist kein gültiges Datum. Erlaubt: {FORMEN}")
        return _format(dt) if std is not None else dt.strftime("%Y-%m-%d")
    iso = text.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        raise ValueError(f"„{text}“ lässt sich nicht als Termin lesen. Erlaubt: {FORMEN}")
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)  # in die Ortszeit
    return _format(dt)


def normalisieren_oder_lassen(wert) -> tuple[str, bool]:
    """Fuer den Bestand: (neuer Wert, geaendert). Unlesbares bleibt stehen."""
    try:
        neu = normalisieren(wert)
    except ValueError:
        return str(wert or ""), False
    return neu, neu != str(wert or "")


def jetzt_lokal() -> str:
    """Der Vergleichswert fuer "kommend": Ortszeit in derselben Form."""
    return _format(datetime.now().replace(microsecond=0))


def lesbar(wert) -> str:
    """`2026-09-30T11:00:00` -> `30.09.2026 11:00`; ohne Uhrzeit (oder bei 00:00)
    nur das Datum. Unlesbares bleibt stehen. Eine Fassung fuer Antworten und
    Verlaufszeilen (vorher in `termin_folgen`)."""
    roh = str(wert or "")
    try:
        tag = datetime.strptime(roh[:10], "%Y-%m-%d")
    except ValueError:
        return roh
    text = tag.strftime("%d.%m.%Y")
    zeit = roh[11:16]
    return f"{text} {zeit}" if zeit and zeit != "00:00" else text


#: #1339: ohne Ende und ohne Dauer steht ein Termin im Kalender eine Stunde lang (vorher DTEND = DTSTART, null Minuten).
VORGABE_DAUER_MIN = 60
#: Status eines Termins, dessen Ausgang noch niemand eingetragen hat.
OFFENE_STATUS = ("geplant", "bestaetigt", "verschoben")


def ende_fuer_kalender(beginn, ende=None, dauer_min=None) -> str:
    """Das Ende fuer den Kalender (#1339): ein gueltiges Ende, sonst Beginn + Dauer, sonst Beginn + eine Stunde.

    Leer bei einem ganztaegigen oder unlesbaren Beginn (dort regelt der Kalender das Ende selbst)."""
    if not beginn or ist_ganztaegig(beginn):
        return ""
    try:
        b = datetime.fromisoformat(str(beginn).strip().replace("Z", "+00:00").replace(" ", "T"))
    except ValueError:
        return ""
    if b.tzinfo is not None:
        b = b.astimezone().replace(tzinfo=None)
    gueltig, _ = ende_korrigieren(_format(b), normalisieren_oder_lassen(ende)[0] if ende else ende, dauer_min)
    if gueltig:
        return gueltig
    try:
        dauer = int(dauer_min) if dauer_min not in (None, "") else 0
    except (TypeError, ValueError):
        dauer = 0
    return _format(b + timedelta(minutes=dauer if dauer > 0 else VORGABE_DAUER_MIN))


def ausgang_offen(termin: dict, jetzt: str = "") -> bool:
    """Ist der Termin vorbei, ohne dass sein Ausgang eingetragen ist? (#1339)

    Ein vergangener Termin bleibt sonst „geplant“ stehen. PBP setzt ihn nicht selbst auf „durchgeführt“ — ob er
    stattfand, weiß nur der Mensch (Unbekannt ist ein eigener Zustand)."""
    if (termin.get("status") or "geplant") not in OFFENE_STATUS:
        return False
    ende = str(termin.get("meeting_end") or termin.get("meeting_date") or "")
    if not ende:
        return False
    jetzt = jetzt or jetzt_lokal()
    if ist_ganztaegig(ende):
        return ende < jetzt[:10]
    return normalisieren_oder_lassen(ende)[0] < jetzt


def ende_korrigieren(beginn, ende, dauer_min=None) -> tuple:
    """(gueltiges Ende oder None, geaendert) — v1.7.146, #1140.

    Ein Ende zaehlt nur, wenn es NACH dem Beginn liegt. Bis v1.7.145
    schrieb das Kalender-Formular das Ende in UTC statt in Ortszeit: aus
    "14:00, 60 Minuten" wurde im Sommer das Ende 13:00, im Winter 14:00.
    Die ICS-Datei war damit ungueltig, und die Kollisionspruefung sah keine
    Ueberschneidung. Ein solches Ende wird aus Beginn + Dauer gerechnet; fehlt
    die Dauer, bleibt es leer (unbekannt) statt falsch.

    Unberuehrt bleiben: ein fehlendes Ende, ein ganztaegiger Termin und alles,
    was sich nicht lesen laesst (das meldet `normalisieren`, nicht diese
    Funktion). Erwartet die gespeicherte Form (Ortszeit ohne Zone).
    """
    if not ende or ist_ganztaegig(beginn):
        return ende, False
    try:
        b = datetime.fromisoformat(str(beginn).strip())
        e = datetime.fromisoformat(str(ende).strip())
    except ValueError:
        return ende, False
    if e > b:
        return ende, False
    try:
        dauer = int(dauer_min) if dauer_min not in (None, "") else 0
    except (TypeError, ValueError):
        dauer = 0
    if dauer > 0:
        return _format(b + timedelta(minutes=dauer)), True
    return None, True
