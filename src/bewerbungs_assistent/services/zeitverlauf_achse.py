"""Zeitachse und Gespraeche fuer den Verlauf der Statistik-Seite (#1482).

Die Karte "Bewerbungen, Gespraeche und neue Stellen im Zeitverlauf" liest
`Database.get_timeline_stats`. Dieses Modul liefert dort drei Dinge:

- eine lueckenlose Zeitachse (ein leerer Monat fehlt nicht mehr und staucht
  die Zeit nicht),
- die Gespraeche je Zeitraum: nur Termine an einer Bewerbung, die laut PBP
  stattgefunden haben (Vergangenheit, nicht abgesagt oder verschoben, kein
  Vertrags- oder Sonstiges-Termin), gezaehlt im Zeitraum des Termins und
  erst ab dem PBP-Start,
- welche Zeitraeume ganz vor dem PBP-Start liegen (nachtraeglich erfasst).

Was als Gespraech zaehlt, entscheidet EINE Funktion:
`nachweis_daten.zaehlt_als_gespraech` (dieselbe wie im Nachweis).

Abgrenzung: `bericht_zeitraum` rechnet Quoten in einem Zeitraum,
`suchzeitraum` gehoert zur Stellensuche; hier geht es nur um die Achse der
Verlaufsdiagramme.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Optional

from .nachweis_daten import zaehlt_als_gespraech

#: Mehr Zeitraeume fuellt die Achse nicht auf (Schutz gegen ein Datum im
#: Jahr 1900: lieber Luecken als zehntausend leere Tage).
MAX_ZEITRAEUME = 400


def _tag(text) -> Optional[date]:
    roh = str(text or "").strip().replace("T", " ")[:10]
    if len(roh) != 10:
        return None
    try:
        return date.fromisoformat(roh)
    except ValueError:
        return None


def periode(tag: date, interval: str) -> str:
    """Der Schluessel des Zeitraums, in dem `tag` liegt (wie die SQL-Gruppen)."""
    if interval == "day":
        return tag.isoformat()
    if interval == "week":
        iso = tag.isocalendar()
        return f"{iso.year}-W{iso.week:02d}"
    if interval == "quarter":
        return f"{tag.year}-Q{(tag.month - 1) // 3 + 1}"
    if interval == "year":
        return f"{tag.year}"
    return f"{tag.year}-{tag.month:02d}"


def grenzen(schluessel: str, interval: str) -> Optional[tuple]:
    """Erster und letzter Tag eines Zeitraums; None bei einem fremden Schluessel."""
    try:
        if interval == "day":
            d = date.fromisoformat(schluessel)
            return d, d
        if interval == "week":
            jahr, woche = schluessel.split("-W")
            erster = date.fromisocalendar(int(jahr), int(woche), 1)
            return erster, erster + timedelta(days=6)
        if interval == "quarter":
            jahr, q = schluessel.split("-Q")
            m = (int(q) - 1) * 3 + 1
            erster = date(int(jahr), m, 1)
        elif interval == "year":
            erster = date(int(schluessel), 1, 1)
            return erster, date(erster.year, 12, 31)
        else:
            jahr, monat = schluessel.split("-")
            erster = date(int(jahr), int(monat), 1)
        monate = 3 if interval == "quarter" else 1
        m = erster.month - 1 + monate
        naechster = date(erster.year + m // 12, m % 12 + 1, 1)
        return erster, naechster - timedelta(days=1)
    except (ValueError, TypeError):
        return None


def achse(vorhanden, interval: str, von: Optional[date], bis: Optional[date]) -> list:
    """Alle Zeitraeume von `von` (sonst dem ersten vorhandenen) bis `bis`
    (sonst dem letzten vorhandenen), lueckenlos. Vorhandene Schluessel
    bleiben immer drin, auch ausserhalb."""
    schluessel = set(vorhanden)
    anfang = von
    ende = bis
    gueltig = [g for g in (grenzen(s, interval) for s in schluessel) if g]
    if anfang is None and gueltig:
        anfang = min(g[0] for g in gueltig)
    if ende is None and gueltig:
        ende = max(g[1] for g in gueltig)
    if anfang is None or ende is None or anfang > ende:
        return sorted(schluessel)
    tag = anfang
    for _ in range(MAX_ZEITRAEUME):
        if tag > ende:
            break
        k = periode(tag, interval)
        schluessel.add(k)
        g = grenzen(k, interval)
        tag = g[1] + timedelta(days=1)
    return sorted(schluessel)


def vor_start(schluessel: str, interval: str, start: Optional[str]) -> bool:
    """Liegt der Zeitraum GANZ vor dem PBP-Start? Der Zeitraum mit dem Start
    gehoert schon dazu."""
    s = _tag(start)
    g = grenzen(schluessel, interval)
    return bool(s and g and g[1] < s)


def gespraeche(db, interval: str, start: Optional[str], von: Optional[date] = None,
               bis: Optional[date] = None, jetzt: Optional[datetime] = None) -> dict:
    """Stattgefundene Gespraeche je Zeitraum, ab dem PBP-Start.

    Ein Termin zaehlt, wenn er an einer Bewerbung des aktiven Profils haengt,
    `zaehlt_als_gespraech` ja sagt und er nicht in der Zukunft liegt.
    """
    jetzt = jetzt or datetime.now()
    jetzt_text = jetzt.strftime("%Y-%m-%d %H:%M")
    start_tag = _tag(start)
    pid = db.get_active_profile_id()
    rows = db.connect().execute(
        "SELECT m.meeting_date, m.meeting_type, m.status FROM application_meetings m "
        "JOIN applications a ON a.id = m.application_id "
        "WHERE (a.profile_id=? OR a.profile_id IS NULL)",
        (pid,)).fetchall()
    zaehler: dict = {}
    for r in rows:
        if not zaehlt_als_gespraech(r["status"], r["meeting_type"]):
            continue
        roh = str(r["meeting_date"] or "").strip().replace("T", " ")
        tag = _tag(roh)
        if tag is None or roh[:16] > jetzt_text:
            continue
        if start_tag and tag < start_tag:
            continue
        if (von and tag < von) or (bis and tag > bis):
            continue
        k = periode(tag, interval)
        zaehler[k] = zaehler.get(k, 0) + 1
    return zaehler
