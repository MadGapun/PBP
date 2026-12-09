"""Wie weit schaut ein Suchlauf zurueck? Der Knopf "Zeitraum erweitern" (#1334, Rest).

Der Suchlauf nimmt nur Anzeigen, die juenger sind als eine Altersgrenze
(`job_scraper.run_search`: doppelter Abstand zur letzten Suche, mindestens 7
Tage, beim ersten Lauf 21). Brachte ein Lauf nichts, weil alles aelter war,
bietet PBP an, den Zeitraum zu erweitern.

Entscheidung des Inhabers (09.12.2026): der Knopf nimmt den DOPPELTEN
bisherigen Zeitraum, hoechstens 60 Tage; die Wirkung steht vorher als Satz da;
gespeichert wird ueber den bestehenden Setzer der Suchkriterien
(`POST /api/search-criteria`, Schluessel `SCHLUESSEL`).

Der gespeicherte Wert ist eine Untergrenze: der Lauf nimmt den groesseren von
berechneter Grenze und gespeichertem Zeitraum. Eine Frage, eine Funktion: der
Lauf, der Vorschlag und das Dashboard lesen hier.
"""
from __future__ import annotations

SCHLUESSEL = "suche_zeitraum_tage"
HOECHSTENS = 60


def gespeichert(db):
    """Der gespeicherte Zeitraum in Tagen oder None (nichts gespeichert, unlesbar)."""
    try:
        wert = (db.get_search_criteria() or {}).get(SCHLUESSEL)
    except Exception:
        return None
    try:
        tage = int(wert)
    except (TypeError, ValueError):
        return None
    if tage <= 0:
        return None
    return min(tage, HOECHSTENS)


def wirksam(berechnet: int, db) -> int:
    """Die Altersgrenze eines Laufs: die berechnete, mindestens der gespeicherte Zeitraum."""
    extra = gespeichert(db)
    return max(int(berechnet), extra) if extra else int(berechnet)


def alles_zu_alt(stufen: dict, entfernt: int = 0) -> bool:
    """Hat (fast) alles der Altersfilter genommen? Dieselbe Bedingung wie die Leer-Meldung."""
    stufen = {k: v for k, v in (stufen or {}).items() if v}
    zu_alt = stufen.get("zu_alt", 0)
    return bool(zu_alt) and zu_alt >= sum(stufen.values()) - zu_alt + int(entfernt or 0)


def vorschlag(bisher) -> dict | None:
    """Der Vorschlag fuer den Knopf: doppelter Zeitraum, hoechstens 60 Tage.

    None, wenn die Grenze unbekannt ist oder schon bei 60 Tagen liegt -
    dann gibt es nichts mehr zu erweitern, und der Knopf erscheint nicht.
    """
    try:
        bisher = int(bisher)
    except (TypeError, ValueError):
        return None
    if bisher <= 0:
        return None
    neu = min(bisher * 2, HOECHSTENS)
    if neu <= bisher:
        return None
    return {
        "bisher": bisher,
        "neu": neu,
        "schluessel": SCHLUESSEL,
        "satz": (f"Die nächsten Suchläufe nehmen Anzeigen bis {neu} Tage zurück "
                 f"statt bis {bisher}. Ältere Anzeigen kommen dann mit; "
                 "danach startest du die Suche neu."),
    }
