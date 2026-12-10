"""Punkte nach einem Update einmal nachrechnen, wenn sich die Bewertung geaendert hat (#1320).

Abgrenzung: `services/bewerbung_stand.py` (ohne t) ist der Stand einer
BEWERBUNG; hier geht es um den Stand der BEWERTUNGSLOGIK der Stellen.

Ausgangslage: 1.8.3 aenderte, wie Pflichtbegriffe treffen (#1287). Die
gespeicherten Punkte stimmten danach nicht mehr mit der Bewertung ueberein,
bis jemand "Berechne die Punkte neu" sagte - wer PBP ohne Claude nutzt, blieb
auf den alten Punkten sitzen.

Entscheidung des Inhabers (09.11.2026): kein Knopf, sondern EINE automatische
Neuberechnung nach einem Update, das die Bewertung aendert.

* `BEWERTUNG_STAND` zaehlt hoch, sobald sich Treffer oder Punkte aendern.
  `tests/test_v190_bewertung_stand_1320.py` haelt einen Fingerabdruck der
  Bewertungsfunktionen fest und wird rot, wenn sich die Logik aendert, ohne
  dass jemand den Stand anfasst (oder begruendet, warum nicht).
* Der Stand wird je Profil gespeichert (`bewertung_stand`); die Kriterien sind
  je Profil verschieden.
* Gerechnet wird im Hintergrund, vom Planer-Takt aus, und nie neben anderer
  Hintergrundarbeit (`datenordner.laufende_arbeit`). Ist etwas anderes am
  Laufen, versucht es der naechste Takt.
* Bricht die Rechnung ab, bleibt der alte Stand stehen; der naechste Start
  versucht es wieder (ein Versuch je Programmstart und Profil, damit ein
  dauerhafter Fehler nicht jeden Takt rechnet).
* Danach eine Meldung an den Menschen: Eintrag in der Hintergrundarbeit und
  eine Elwosa-Zeile mit Link zur Stellenliste, beide mit der Zahl der
  geaenderten Stellen.
"""
from __future__ import annotations

import logging
import threading

logger = logging.getLogger(__name__)

#: Stand der Bewertungslogik. Hochzaehlen bei jeder Aenderung, die gespeicherte
#: Punkte veraendert (Treffer, Gewichte, Deckel, Abzuege). Verlauf:
#:   1 - 1.9.0: erste Marke; enthaelt #1287 (Pflichtbegriffe nur zusammenhaengend).
#:   2 - 1.9.0-beta.3: #1325 - PLUS-Mehrwortbegriffe nur zusammenhaengend (Zusammenschreibung
#:       und Beugung toleriert), MINUS-Begriffe treffen auch gebeugt.
BEWERTUNG_STAND = 2

SETTING = "bewertung_stand"
JOB_TYP = "punkte_nachrechnen"
THREAD_NAME = "pbp-punkte-nachrechnen"

_LOCK = threading.Lock()
_VERSUCHT: set = set()  # Profile, fuer die in diesem Programmlauf schon gerechnet wurde


def gespeicherter_stand(db):
    """Der Stand, mit dem die Punkte dieses Profils zuletzt gerechnet wurden (None = nie)."""
    wert = db.get_profile_setting(SETTING, None)
    try:
        return int(wert) if wert not in (None, "") else None
    except (TypeError, ValueError):
        return None


def faellig(db) -> bool:
    """Weicht der gespeicherte Stand vom Code ab?"""
    return gespeicherter_stand(db) != BEWERTUNG_STAND


def nachrechnen(db) -> dict:
    """Rechnet die aktiven Stellen des aktiven Profils neu und speichert den Stand.

    Wirft nie. Der Stand wird NUR nach einem vollstaendigen Lauf gespeichert.
    """
    from . import scoring_kriterien
    from .neu_bewerten import neu_bewerten
    try:
        # Bewusst ohne `synonyme_auffrischen`: der Lauf startet ungefragt und
        # geht deshalb nicht ins Netz. Gerechnet wird mit dem gespeicherten
        # Stand der Kriterien - wie `fit_analyse`.
        criteria = scoring_kriterien.fuer_scoring(db)
        stellen = db.get_active_jobs()
        ergebnis = neu_bewerten(db, stellen, criteria)
    except Exception as exc:  # noqa: BLE001 - der alte Stand bleibt, der naechste Start versucht es
        logger.warning("Punkte nach dem Update nicht nachgerechnet (#1320): %s", exc)
        return {"status": "fehler", "fehler": str(exc)[:200]}
    db.set_profile_setting(SETTING, str(BEWERTUNG_STAND))
    geaendert = int(ergebnis.get("geaendert") or 0)
    return {"status": "fertig", "geprueft": len(stellen), "geaendert": geaendert,
            "stand": BEWERTUNG_STAND}


def meldung(geaendert: int, geprueft: int) -> str:
    """Der Satz fuer den Menschen (Hintergrundarbeit und Elwosa)."""
    if not geaendert:
        return (f"Nach dem Update habe ich die Punkte von {geprueft} Stellen "
                "nachgerechnet. Keine hat sich verändert.")
    einheit = "Stelle hat" if geaendert == 1 else "Stellen haben"
    return (f"Nach dem Update habe ich die Punkte nachgerechnet. {geaendert} "
            f"{einheit} jetzt andere Punkte, die Liste ist wieder auf dem Stand "
            "der Bewertung.")


def _melden(db, erg: dict) -> None:
    text = meldung(erg["geaendert"], erg["geprueft"])
    try:
        einstellungen = db.get_elwosa_settings() or {}
        if einstellungen.get("enabled") and erg["geaendert"]:
            from .elwosa import validate_tonfall
            validate_tonfall(text)
            db.add_elwosa_message(content=text, trigger_kind="bewertung_neu",
                                  trigger_ref=f"stand:{BEWERTUNG_STAND}",
                                  link_url="pbp://tab/stellen", link_label="Stellen ansehen")
    except Exception as exc:  # noqa: BLE001 - die Meldung kippt nie den Lauf
        logger.debug("Elwosa-Meldung zur Neuberechnung: %s", exc)


def tick(db, *, im_hintergrund: bool = True) -> dict:
    """Vom Planer-Takt gerufen. Billig, wenn nichts zu tun ist.

    Rueckgabe: {"status": nicht_faellig|schon_versucht|beschaeftigt|leer|gestartet|fertig|fehler}
    """
    if not faellig(db):
        return {"status": "nicht_faellig"}
    profil = db.get_active_profile_id() or ""
    with _LOCK:
        if profil in _VERSUCHT:
            return {"status": "schon_versucht"}
        from .datenordner import laufende_arbeit
        busy = laufende_arbeit()
        if busy:
            return {"status": "beschaeftigt", "arbeit": busy}
        _VERSUCHT.add(profil)

    # Ein neues Profil ohne Stellen hat nichts nachzurechnen: der Stand wird
    # still gesetzt, keine Meldung "nach dem Update" bei der Ersteinrichtung.
    try:
        leer = not db.get_active_jobs()
    except Exception:  # noqa: BLE001 - dann rechnet der Lauf und meldet selbst
        leer = False
    if leer:
        db.set_profile_setting(SETTING, str(BEWERTUNG_STAND))
        return {"status": "leer"}

    def _run():
        job_id = None
        try:
            job_id = db.create_background_job(JOB_TYP, {"quelle": "update", "stand": BEWERTUNG_STAND})
            db.update_background_job(job_id, "running", progress=5,
                                     message="Punkte werden nach dem Update nachgerechnet")
            erg = nachrechnen(db)
            if erg["status"] != "fertig":
                db.update_background_job(job_id, "fehler", progress=100,
                                         message="Punkte nicht nachgerechnet; der nächste Start versucht es wieder",
                                         result=erg)
                return erg
            db.update_background_job(job_id, "fertig", progress=100,
                                     message=meldung(erg["geaendert"], erg["geprueft"]), result=erg)
            _melden(db, erg)
            return erg
        except Exception as exc:  # noqa: BLE001 - der Thread darf nie still sterben
            logger.warning("Punkte nachrechnen (#1320): %s", exc)
            if job_id:
                try:
                    db.update_background_job(job_id, "fehler", message=f"Abbruch: {exc}")
                except Exception:  # pragma: no cover
                    pass
            return {"status": "fehler", "fehler": str(exc)[:200]}

    if not im_hintergrund:
        return _run()
    # Der Name beginnt mit "pbp-": `laufende_arbeit` sieht den Lauf, und die
    # Test-Suite wartet vor dem Schliessen der Datenbank auf ihn.
    threading.Thread(target=_run, daemon=True, name=THREAD_NAME).start()
    return {"status": "gestartet"}


def _vergessen() -> None:
    """Nur fuer Tests: den Merker "in diesem Programmlauf schon versucht" leeren."""
    with _LOCK:
        _VERSUCHT.clear()
