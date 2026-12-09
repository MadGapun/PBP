"""Dasselbe Projekt ueber mehrere Vermittler - als Gruppe an der Stelle (#1444 Wunsch 3).

Abgrenzung: `services/bewerbungs_hinweis._projekt_hinweis` fragt "laeuft dieses Projekt schon als
BEWERBUNG?" (Warnung, Wunsch 2). Hier geht es um Treffer NUR zwischen aktiven Stellen: dieselbe
Ausschreibung, umformuliert von mehreren Vermittlern. Der Mensch soll einmal waehlen, ueber wen er
geht, und die Bedingungen nebeneinander sehen (eine Kopie sagt 100 % remote, die andere 80/20).

Die Regel ist dieselbe wie beim Bewerbungs-Abgleich: `duplicate_detection.find_projekt_wiedergaenger`
(Wortmenge ohne Firmen-Textbausteine, Eckdaten), hier mit ``alle=True``. Ein Verdacht: nichts wird
zusammengefuehrt oder aussortiert (PBP raet nicht, #951).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

#: Verglichen wird mit aktiven Stellen der letzten 60 Tage (#1444 Wunsch 1).
TAGE = 60


def _kennung(h) -> str:
    return str(h or "").split(":")[-1]


def _bedingung(db, tage):
    grenze = (datetime.now() - timedelta(days=tage)).date().isoformat()
    pid = db.get_active_profile_id() or None
    return [grenze, pid, pid]


def kandidaten_laden(db, tage: int = TAGE) -> list:
    """Die aktiven Stellen des aktiven Profils mit Anzeigentext."""
    werte = _bedingung(db, tage)
    sql = ("SELECT hash, title, company, description, remote_level, location, url FROM jobs "
           "WHERE is_active=1 AND COALESCE(description,'') != '' "
           "AND (found_at IS NULL OR found_at >= ?) "
           "AND (? IS NULL OR profile_id = ? OR profile_id IS NULL)")
    return [dict(r) for r in db.connect().execute(sql, werte).fetchall()]


#: Gemessen (09.12.2026, 3000 aktive Stellen, synthetisch): Vorbereiten und Wort-Index kosten ~0,9 s, der
#: Vergleich einer Seite danach ~0,3 s. Der Bestand aendert sich selten zwischen zwei Seitenaufrufen; die
#: Vorbereitung bleibt deshalb stehen, bis sich der Fingerabdruck des Bestands aendert (Anzahl, Textlaenge,
#: neueste Fundzeit). Ein veralteter Stand kostet hoechstens einen Hinweis, nie eine Stelle.
_VORRAT: dict = {}


def _vorbereitet(db, tage: int = TAGE):
    from ..duplicate_detection import projekt_vorbereiten
    werte = _bedingung(db, tage)
    zeile = db.connect().execute(
        "SELECT COUNT(*), COALESCE(SUM(LENGTH(description)), 0), MAX(found_at), "
        "COALESCE(SUM(LENGTH(company)), 0) FROM jobs "
        "WHERE is_active=1 AND COALESCE(description,'') != '' "
        "AND (found_at IS NULL OR found_at >= ?) "
        "AND (? IS NULL OR profile_id = ? OR profile_id IS NULL)", werte).fetchone()
    schluessel = (str(getattr(db, "db_path", "")), tuple(werte), tuple(zeile))
    treffer = _VORRAT.get("schluessel") == schluessel and _VORRAT.get("wert")
    if treffer:
        return treffer
    kandidaten = kandidaten_laden(db, tage)
    wert = (kandidaten, projekt_vorbereiten(kandidaten))
    _VORRAT.clear()
    _VORRAT.update(schluessel=schluessel, wert=wert)
    return wert


def gruppen_text(stellen: list) -> str:
    firmen = []
    for s in stellen:
        f = (s.get("firma") or "").strip()
        if f and f not in firmen:
            firmen.append(f)
    n = len(stellen)
    wer = ", ".join(firmen[:3]) + (" …" if len(firmen) > 3 else "")
    return (f"Dasselbe Projekt? Auch {'eine weitere Stelle' if n == 1 else f'{n} weitere Stellen'} "
            f"anderer Vermittler: {wer}. Einmal wählen, über wen du gehst.")


def anreichern(db, jobs: list, *, kandidaten=None) -> int:
    """Haengt jeder Stelle, deren Projekt auch ein ANDERER Vermittler ausschreibt, `projekt_gruppe` an.

    ``{"anzahl": N (mit dieser Stelle), "stellen": [{hash, firma, titel, remote_level, ort,
    aehnlichkeit}], "text", "kurz"}``. Rueckgabe: wie viele Stellen eine Gruppe bekamen. Ein Fehler stoppt
    nie eine Liste.
    """
    if not jobs:
        return 0
    try:
        from ..duplicate_detection import find_projekt_wiedergaenger, projekt_vorbereiten
        if kandidaten is None:
            kandidaten, index = _vorbereitet(db)
        else:
            index = projekt_vorbereiten(kandidaten)
        if len(kandidaten) < 2:
            return 0
        text_je_kennung = {_kennung(k["hash"]): k for k in kandidaten}
    except Exception as exc:  # pragma: no cover - nie eine Liste stoppen
        logger.debug("Projekt-Gruppen nicht vorbereitet (#1444): %s", exc)
        return 0
    anzahl = 0
    for job in jobs:
        try:
            kennung = _kennung(job.get("hash"))
            eigen = text_je_kennung.get(kennung) or {}
            text = job.get("description") or eigen.get("description") or ""
            if not text:
                continue
            treffer = find_projekt_wiedergaenger(
                job.get("company") or eigen.get("company") or "", text, kandidaten,
                own_hash=kennung, vorbereitet=index, alle=True)
        except Exception as exc:  # pragma: no cover
            logger.debug("Projekt-Gruppe fuer %s (#1444): %s", job.get("hash"), exc)
            continue
        if not treffer:
            continue
        stellen = [{
            "hash": _kennung(t["kandidat"].get("hash")),
            "firma": t["kandidat"].get("company") or "",
            "titel": t["kandidat"].get("title") or "",
            "remote_level": t["kandidat"].get("remote_level") or "unbekannt",
            "ort": t["kandidat"].get("location") or "",
            "aehnlichkeit": t["aehnlichkeit"],
        } for t in treffer]
        job["projekt_gruppe"] = {"anzahl": len(stellen) + 1, "stellen": stellen, "text": gruppen_text(stellen),
                                 # die Karte: eine Zeile, die Namen stehen als Spruenge daneben
                                 "kurz": "Dasselbe Projekt auch bei"}
        anzahl += 1
    return anzahl
