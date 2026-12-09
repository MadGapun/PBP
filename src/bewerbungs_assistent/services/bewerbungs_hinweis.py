"""Habe ich mich hier schon beworben? - eine Frage, eine Antwort (#1126).

Stellensuchende interessiert bei einer neuen Stelle vor allem eines:
"Habe ich mich da schon beworben?" Die Erkennung dafuer gibt es seit C30
(#782): `find_repost_of_application` in `duplicate_detection.py`. Sie war
aber nur in drei Werkzeugen fuer Claude angeschlossen - wer PBP im
Dashboard nutzt, sah nie, dass er sich schon beworben hatte. Gemessen am
29.09.2026 auf einer isolierten Datenbank: Werkzeug `stellen_anzeigen` ja,
`GET /api/jobs` nein, `GET /api/jobs/{hash}` nein.

Dieses Modul ist der EINE Weg dorthin. Alle Anschluesse - Werkzeuge,
Dashboard-Liste und -Detail, Suchlauf-Automatik - fragen `fuer_stelle`,
und keiner baut die Antwort nach (L1: eine Frage, eine Funktion). Die
Antwort hat zwei Arten:

* ``wiederholung`` - diese Stelle ist eine Bewerbung, die es schon gab
  (gleiche Anzeige oder Firma + Titel). Die starke Aussage.
* ``vermittler`` - eine laufende Bewerbung ueber einen Vermittler nennt
  diese Firma als Endkunden (#1076). Die schwache: PBP fragt, der Mensch
  prueft.
* ``gleiches_projekt`` - der Anzeigentext gleicht einer laufenden
  Bewerbung, auch wenn ein anderer Vermittler ihn ausschreibt (#1444).
  Ebenfalls ein Verdacht.

Nichts hier schreibt. Eine Liste abzurufen darf nichts veraendern (#945).
"""
from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)

WIEDERHOLUNG = "wiederholung"
VERMITTLER = "vermittler"


def vermittler_name(bewerbung: dict) -> str:
    """Der ausdruecklich eingetragene Vermittler; aeltere Datensaetze ohne ihn nennen die Firma der Bewerbung (#1198)."""
    name = str(bewerbung.get("vermittler") or "").strip()
    return name or str(bewerbung.get("company") or "").strip()


def _vermittler_hinweis(job: dict, bewerbung: dict) -> dict:
    from .anzeigenamen import datum_text, status_text
    firma = job.get("company") or ""
    firma_damals = bewerbung.get("company") or ""
    vermittler = vermittler_name(bewerbung)
    titel = bewerbung.get("title") or ""
    datum = (bewerbung.get("applied_at") or bewerbung.get("created_at")
             or "")[:10]
    am = f" am {datum_text(datum)}" if datum else ""
    einordnung = vermittler_einordnung(firma, bewerbung)
    return {
        "art": VERMITTLER,
        "bewerbung_id": (bewerbung.get("id") or "")[:8],
        "bewerbung_id_voll": bewerbung.get("id") or "",
        "beworben_am": datum,
        "status": bewerbung.get("status") or "",
        "laeuft": True,
        "sicher": False,
        "titel_damals": titel,
        "firma_damals": firma_damals,
        "match_grund": "vermittler_endkunde",
        "kurz": f"Schon beworben? Läuft über {vermittler}",
        "warnung": (
            f"Über {vermittler} läuft{am} eine Bewerbung („{titel}“, Stand: "
            f"{status_text(bewerbung.get('status'))}). {einordnung} Prüfen, ob es "
            "dieselbe Stelle ist — sonst landet eine zweite Bewerbung am "
            "Vermittler vorbei beim selben Arbeitgeber."),
    }


def vermittler_einordnung(firma: str, bewerbung: dict) -> str:
    """Der Satz zur Einordnung: der Treffer kommt aus dem Feld `endkunde` (Tatsache) oder aus Freitext (offen) - #1198."""
    if str(bewerbung.get("endkunde") or "").strip():
        return f"{firma} ist als Endkunde in der Bewerbung eingetragen."
    return (
        f"{firma} wird in den Notizen oder Firmenangaben erwähnt; "
        "ob es der Endkunde ist, bleibt offen.")


GLEICHES_PROJEKT = "gleiches_projekt"


def _kennung(h) -> str:
    """Die oeffentliche Form einer Stellen-Kennung (ohne `profil:`-Praefix, #986)."""
    return str(h or "").split(":")[-1]


def eigene_bewerbungen(job: dict, bewerbungen, db=None) -> set:
    """IDs der Bewerbungen, die an DIESER Stelle haengen (#1444 Nebenbefund).

    Ueber `job_hash` (beide Schreibweisen der Kennung) und, mit `db`, ueber die
    Verknuepfungstabelle - eine Bewerbung kann mehrere Stellen tragen.
    """
    eigene = _kennung(job.get("hash"))
    ids = {a.get("id") for a in bewerbungen or []
           if eigene and _kennung(a.get("job_hash")) == eigene}
    if db is not None and eigene:
        try:
            ids |= {a.get("id") for a in db.get_applications_for_job(job.get("hash"))}
        except Exception:  # pragma: no cover - nie eine Liste stoppen
            pass
    ids.discard(None)
    return ids


def bewerbungs_text(bewerbung: dict, db=None) -> str:
    """Der Anzeigentext einer Bewerbung: der Schnappschuss, sonst die verknuepfte Stelle."""
    text = bewerbung.get("description_snapshot") or ""
    if not text and db is not None and bewerbung.get("job_hash"):
        try:
            text = (db.get_job(bewerbung["job_hash"]) or {}).get("description") or ""
        except Exception:  # pragma: no cover
            text = ""
    return text


def texte_laden(bewerbungen, db=None) -> dict:
    """Die Anzeigentexte der LAUFENDEN Bewerbungen nach ID, einmal je Liste (#1444)."""
    from .bewerbung_status import laeuft
    return {a.get("id"): bewerbungs_text(a, db) for a in bewerbungen or []
            if laeuft(a.get("status"))}


def _laufende_fremde(bewerbungen) -> list:
    """Die laufenden Bewerbungen, gegen die eine Stelle ohne eigene Bewerbung geprueft wird."""
    from ..duplicate_detection import bewerbungen_ohne_eigene
    from .bewerbung_status import laeuft
    return [a for a in bewerbungen_ohne_eigene({}, bewerbungen) if laeuft(a.get("status"))]


def projekt_index(bewerbungen, db=None, texte=None) -> dict:
    """Der Projektvergleich einmal je Liste vorbereitet (#1444; gemessen: der Neubau je Stelle
    war der Grossteil der Zeit). Gilt nur fuer Stellen ohne eigene Bewerbung."""
    from ..duplicate_detection import projekt_vorbereiten
    texte = texte if texte is not None else texte_laden(bewerbungen, db)
    return projekt_vorbereiten(_laufende_fremde(bewerbungen),
                               text_feld=lambda a: texte.get(a.get("id")) or "")


def _projekt_hinweis(job: dict, laufende, db=None, texte=None, index=None) -> Optional[dict]:
    """Gleicht der Anzeigentext einer LAUFENDEN Bewerbung, auch ueber einen anderen Vermittler? (#1444)

    Vermittler schreiben dasselbe Projekt umformuliert aus; der Endkunde steht
    meist nicht dabei. Der Vergleich haengt deshalb am Text, nicht am Namen.
    Ein Verdacht: PBP sortiert nichts aus und fuehrt nichts zusammen, es nennt
    die Bewerbung und schlaegt den Grund `bereits_beworben` vor.
    """
    from ..duplicate_detection import find_projekt_wiedergaenger
    beschreibung = job.get("description") or ""
    if not beschreibung or not laufende:
        return None
    if texte is None:
        texte = {a.get("id"): bewerbungs_text(a, db) for a in laufende}
    treffer = find_projekt_wiedergaenger(
        job.get("company") or "", beschreibung, laufende, own_hash=job.get("hash") or "",
        text_feld=lambda a: texte.get(a.get("id")) or bewerbungs_text(a, db),
        # Der vorbereitete Vergleich passt nur, wenn die Kandidaten dieselben sind.
        vorbereitet=index if index is not None and index["ids"] == frozenset(
            id(a) for a in laufende) else None)
    if not treffer:
        return None
    from .anzeigenamen import datum_text, status_text
    app = treffer["kandidat"]
    vermittler = vermittler_name(app)
    datum = (app.get("applied_at") or app.get("created_at") or "")[:10]
    am = f" am {datum_text(datum)}" if datum else ""
    return {
        "art": GLEICHES_PROJEKT,
        "bewerbung_id": (app.get("id") or "")[:8],
        "bewerbung_id_voll": app.get("id") or "",
        "beworben_am": datum,
        "status": app.get("status") or "",
        "laeuft": True,
        "sicher": False,
        "titel_damals": app.get("title") or "",
        "firma_damals": app.get("company") or "",
        "vermittler": vermittler,
        "aehnlichkeit_text": treffer["aehnlichkeit"],
        "gleiche_eckdaten": treffer["eckdaten"],
        "match_grund": "projekt_text",
        "vorschlag_grund": "bereits_beworben",
        "kurz": f"Gleiches Projekt? Läuft schon über {vermittler}",
        "warnung": (
            f"Der Anzeigentext gleicht dem Projekt, auf das du dich{am} über "
            f"{vermittler} beworben hast („{app.get('title') or ''}“, Stand: "
            f"{status_text(app.get('status'))}). Vermittler schreiben dasselbe "
            "Projekt oft mehrfach aus. Ist es dasselbe: nicht noch einmal "
            "bewerben, sonst landest du doppelt beim Endkunden. Zum Aussortieren "
            "passt dann der Grund „bereits_beworben“."),
    }


def fuer_stelle(job: dict, bewerbungen, db=None, kanon=None, texte=None,
                index=None) -> Optional[dict]:
    """Die Antwort auf "habe ich mich hier schon beworben?" - oder None.

    Args:
        job: die Stelle (hash, title, company, url).
        bewerbungen: alle Bewerbungen, einmal geladen (`db.get_applications()`).
        db: nur fuer den dokumentierten Absagegrund im Text; ohne `db`
            bleibt der Grund aus der Bewerbung.
        kanon: die Firmen-Eintraege als Nachschlagetabelle (#1080,
            `firmen_kanon(db)`) - frueherer Name und Kurzform zaehlen als
            dieselbe Firma. Wer viele Stellen nacheinander fragt, baut ihn
            einmal (`anreichern` tut das); ohne Angabe wird er aus `db`
            gebaut.
        texte: Anzeigentexte der Bewerbungen nach ID (`anreichern` baut sie
            einmal je Liste); ohne Angabe werden sie hier gelesen (#1444).
        index: das Ergebnis von projekt_index, ebenfalls einmal je Liste.

    Returns:
        Das Ergebnis von `find_repost_of_application` (Art
        ``wiederholung``) oder der Vermittler-Hinweis (Art ``vermittler``);
        beide tragen `warnung` (Satz fuer Claude), `kurz` (eine Zeile fuer
        die Karte), `laeuft`, `bewerbung_id_voll` und `sicher`.
    """
    from ..duplicate_detection import (
        bewerbungen_ohne_eigene, find_repost_of_application,
        find_vermittler_bewerbung, firmen_kanon)
    from .bewerbung_status import laeuft

    if kanon is None and db is not None:
        kanon = firmen_kanon(db)
    # #1444 Nebenbefund: die eigene, verknuepfte Bewerbung loest keine Warnung
    # aus - auch nicht ueber die Verknuepfungstabelle oder die andere
    # Schreibweise der Kennung.
    eigene = eigene_bewerbungen(job, bewerbungen, db)
    andere = [a for a in bewerbungen if a.get("id") not in eigene]
    treffer = find_repost_of_application(job, andere, db=db, kanon=kanon)
    if treffer and eigene and not treffer.get("sicher"):
        # Die Stelle hat ihre Bewerbung. Ein Treffer nur ueber Firma und
        # aehnlichen Titel ist dann eine ANDERE Bewerbung desselben
        # Vermittlers (im Praxis-Fall ein anderes Projekt) - ob es dasselbe
        # Projekt ist, sagt nur der Text, und den prueft der Vergleich darunter.
        treffer = None
    if treffer:
        return treffer
    laufende = [a for a in bewerbungen_ohne_eigene(job, andere)
                if laeuft(a.get("status"))]
    projekt = _projekt_hinweis(job, laufende, db=db, texte=texte, index=index)
    if projekt:
        return projekt
    bewerbung = find_vermittler_bewerbung(job.get("company") or "", laufende,
                                          kanon=kanon)
    return _vermittler_hinweis(job, bewerbung) if bewerbung else None


def als_felder(hinweis: dict) -> dict:
    """Die Felder, unter denen ein Hinweis an eine Stelle gehaengt wird.

    Dieselben Namen in Werkzeug-Antworten und Dashboard - so laesst sich
    ein Test schreiben, der beide Wege gegeneinander haelt.
    """
    return {
        "repost_warnung": hinweis["warnung"],
        "repost_details": {k: v for k, v in hinweis.items() if k != "warnung"},
    }


def anreichern(db, jobs: list, *, bewerbungen=None) -> int:
    """Haengt jedem Treffer seinen Hinweis an (`repost_warnung`,
    `repost_details`) und meldet, wie viele einen bekamen.

    Die Bewerbungen werden EINMAL geladen, nicht je Stelle. Ein Fehler
    stoppt nie eine Liste.
    """
    if not jobs:
        return 0
    if bewerbungen is None:
        try:
            bewerbungen = db.get_applications()
        except Exception as exc:  # pragma: no cover - nie eine Liste stoppen
            logger.debug("Bewerbungen nicht lesbar (#1126): %s", exc)
            return 0
    if not bewerbungen:
        return 0
    from ..duplicate_detection import firmen_kanon
    kanon = firmen_kanon(db)  # einmal je Liste, nicht je Stelle (#1080)
    # Die Anzeigentexte der Bewerbungen einmal je Liste (#1444).
    texte = texte_laden(bewerbungen, db)
    index = projekt_index(bewerbungen, db, texte)
    anzahl = 0
    for job in jobs:
        try:
            hinweis = fuer_stelle(job, bewerbungen, db=db, kanon=kanon,
                                  texte=texte, index=index)
        except Exception as exc:  # pragma: no cover - nie eine Liste stoppen
            logger.debug("Hinweis fuer %s nicht berechenbar (#1126): %s",
                         job.get("hash"), exc)
            continue
        if hinweis:
            job.update(als_felder(hinweis))
            anzahl += 1
    return anzahl


def ist_wiederholung(job: dict, bewerbungen, kanon=None) -> bool:
    """Gab es diese Stelle schon als Bewerbung?

    Nur die starke Aussage (Art ``wiederholung``); der Vermittler-Verdacht
    ist eine Frage an den Menschen und haelt die Automatik nicht auf.
    ``kanon``: siehe `fuer_stelle` (#1080).
    """
    from ..duplicate_detection import find_repost_of_application
    return find_repost_of_application(job, bewerbungen, kanon=kanon) is not None
