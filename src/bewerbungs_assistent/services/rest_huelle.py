"""Huelle um jede Route des Dashboards (#1346).

Die Werkzeug-Seite hat ein Netz gegen halbe Schreibvorgaenge (`tools/__init__._mit_aufraeumen`); die REST-Seite hatte
keins. Scheiterte ein Schreibaufruf mitten in der Arbeit, blieb die Transaktion des Arbeits-Threads offen, und der
naechste erfolgreiche Aufruf auf demselben Thread schrieb die halbe Aenderung mit fest. Kaputte Eingaben (kein JSON,
eine Liste statt eines Objekts, ein Feld mit falschem Typ) endeten als Serverfehler mit technischem Text.

Die Regel steht hier EINMAL und gilt fuer jede Route, auch fuer die, die ein anderes Paket spaeter hinzufuegt:
`dashboard.py` setzt `app.router.route_class = PbpRoute`, bevor die erste Route entsteht.

1. **Rueckrollen im richtigen Thread.** Die Datenbank haelt eine Verbindung je Thread (A28, #900). Eine synchrone Route
   laeuft in einem Arbeits-Thread, eine asynchrone im Thread der Ereignisschleife. Darum umhuellt `PbpRoute` den
   Endpunkt SELBST (nicht die Middleware): nach dem Endpunkt, mit oder ohne Fehler, rollt `rollback_if_stale` eine
   offene Transaktion dieses Threads zurueck. Am Ende einer Route ist eine offene Transaktion immer ein Leck.
2. **Kaputte Eingabe -> 400 mit `nachricht`.** Scheitert ein schreibender Aufruf mit Inhalt an einem Fehler, der aus
   der Form der Eingabe kommt (`EINGABE_FEHLER`), antwortet die Route mit 400 und einem Satz. Jeder andere Fehler
   bleibt 500, jetzt aber mit einem Satz statt eines Python-Textes. Beide stehen mit Verlauf im Protokoll.
3. **Unbekannte Bewerbung -> 404.** Eine schreibende Route mit einer Bewerbungskennung im Pfad prueft vor der Arbeit,
   ob es die Bewerbung im aktiven Profil gibt (`profilgrenze.bewerbung_des_aktiven_profils`). Vorher liessen sich
   Kosten und Stellen-Verknuepfungen fuer eine Bewerbung anlegen, die es nicht gibt.

Grenze: was eine Route vor dem Fehler schon selbst festgeschrieben hat (`commit` in einem Datenbank-Helfer), rollt
niemand zurueck. Die Huelle verhindert, dass der UNFERTIGE Teil spaeter von fremder Arbeit mitgeschrieben wird.
"""
from __future__ import annotations

import functools
import inspect
import json
import logging
import sqlite3

from fastapi.routing import APIRoute
from starlette.exceptions import HTTPException as _StarletteHTTPException
from starlette.responses import JSONResponse

logger = logging.getLogger("bewerbungs_assistent.dashboard")

SCHREIBEND = frozenset({"POST", "PUT", "PATCH", "DELETE"})

#: Pfadparameter, die eine Bewerbung meinen.
BEWERBUNG_PARAMETER = ("app_id", "application_id")

#: Fehler, die bei einem schreibenden Aufruf MIT Inhalt aus der Form der Eingabe kommen: Attribut fehlt (`.get` an
#: einer Liste), falscher Typ (`.strip()` an einer Zahl), Schluessel fehlt, Wert unbrauchbar (`int("x")`), Zahl zu gross
#: fuer SQLite, Wert nicht speicherbar (Liste als Parameter), Verweis auf etwas, das es nicht gibt (Fremdschluessel).
EINGABE_FEHLER = (AttributeError, TypeError, KeyError, ValueError, OverflowError, IndexError,
                  sqlite3.InterfaceError, sqlite3.ProgrammingError, sqlite3.IntegrityError)

SATZ_KEIN_JSON = "Die Angaben kamen nicht lesbar an. Lade die Seite neu und versuche es noch einmal."
SATZ_EINGABE = ("Die Angaben passen so nicht: ein Feld fehlt oder hat nicht die erwartete Form. "
                "Bitte prüfe die Eingabe und versuche es noch einmal.")
SATZ_VERWEIS = "Die Angabe verweist auf einen Eintrag, den es nicht gibt. Lade die Seite neu und versuche es noch einmal."
SATZ_INTERN = ("In PBP ist ein Fehler aufgetreten. Die angefangene Änderung wurde verworfen. Versuche es noch einmal; "
               "bleibt der Fehler, melde ihn über die Hilfe (Fehler melden).")
SATZ_BEWERBUNG_FEHLT = "Bewerbung nicht gefunden"

_db_getter = None


def einrichten(db_getter) -> None:
    """Wer die Datenbank liefert (die Huelle liest `dashboard._db` erst zur Laufzeit)."""
    global _db_getter
    _db_getter = db_getter


def _db():
    try:
        return _db_getter() if _db_getter else None
    except Exception:  # noqa: BLE001
        return None


def aufraeumen(kontext: str) -> bool:
    """Offene Transaktion DIESES Threads zurueckrollen. Wahr, wenn eine offen war."""
    db = _db()
    if db is None:
        return False
    try:
        return bool(db.rollback_if_stale(context=kontext))
    except Exception:  # noqa: BLE001 - das Netz darf die Antwort nie selbst verderben
        logger.debug("Rueckrollen nach %s gescheitert", kontext, exc_info=True)
        return False


def _menschlicher_satz(exc: BaseException) -> str:
    """Ein eigener Pruefsatz der Route (ValueError mit deutschem Satz) geht durch; alles andere ist der feste Satz."""
    if type(exc) is ValueError:
        text = str(exc).strip()
        if text[:1].isupper() and " " in text and "invalid literal" not in text and len(text) <= 300:
            return text
    return SATZ_EINGABE


def antwort_fuer_fehler(exc: BaseException, methode: str, hat_inhalt: bool) -> JSONResponse:
    """Die Antwort auf einen Fehler, den eine Route nicht selbst behandelt hat."""
    if isinstance(exc, json.JSONDecodeError):
        status, satz, art = 400, SATZ_KEIN_JSON, "eingabe"
    elif methode in SCHREIBEND and hat_inhalt and isinstance(exc, EINGABE_FEHLER):
        status, art = 400, "eingabe"
        satz = SATZ_VERWEIS if isinstance(exc, sqlite3.IntegrityError) else _menschlicher_satz(exc)
    else:
        status, satz, art = 500, SATZ_INTERN, "intern"
    return JSONResponse({"error": satz, "nachricht": satz, "fehlerart": art}, status_code=status)


def _bewerbung_fehlt(route_pfad: str, werte: dict) -> bool:
    if not route_pfad.startswith("/api/applications/"):
        return False
    db = _db()
    if db is None:
        return False
    for name in BEWERBUNG_PARAMETER:
        if name in werte:
            from . import profilgrenze
            return profilgrenze.bewerbung_des_aktiven_profils(db, werte[name]) is None
    return False


def _umhuellen(endpoint, route_pfad: str, methoden: frozenset):
    """Den Endpunkt so umhuellen, dass das Aufraeumen im Thread des Endpunkts laeuft."""
    kontext = f"Route {route_pfad}"
    schreibt = bool(methoden & SCHREIBEND)
    pruefe_bewerbung = schreibt and any(f"{{{n}}}" in route_pfad for n in BEWERBUNG_PARAMETER)

    if inspect.iscoroutinefunction(endpoint):
        @functools.wraps(endpoint)
        async def huelle(*args, **kwargs):
            if pruefe_bewerbung and _bewerbung_fehlt(route_pfad, kwargs):
                return JSONResponse({"error": SATZ_BEWERBUNG_FEHLT}, status_code=404)
            try:
                return await endpoint(*args, **kwargs)
            finally:
                aufraeumen(kontext)
    else:
        @functools.wraps(endpoint)
        def huelle(*args, **kwargs):
            if pruefe_bewerbung and _bewerbung_fehlt(route_pfad, kwargs):
                return JSONResponse({"error": SATZ_BEWERBUNG_FEHLT}, status_code=404)
            try:
                return endpoint(*args, **kwargs)
            finally:
                aufraeumen(kontext)
    huelle.__pbp_huelle__ = True
    return huelle


class PbpRoute(APIRoute):
    """Jede Route des Dashboards: Aufraeumen im richtigen Thread, verstaendliche Antwort statt Serverfehler."""

    def __init__(self, path: str, endpoint, **kwargs):
        methoden = frozenset(m.upper() for m in (kwargs.get("methods") or ()))
        if not getattr(endpoint, "__pbp_huelle__", False):
            endpoint = _umhuellen(endpoint, path, methoden)
        super().__init__(path, endpoint, **kwargs)

    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request):
            try:
                return await original(request)
            except (_StarletteHTTPException,):
                raise
            except Exception as exc:  # noqa: BLE001 - genau hier wird jeder unbehandelte Fehler zur Antwort
                from fastapi.exceptions import RequestValidationError, WebSocketRequestValidationError
                if isinstance(exc, (RequestValidationError, WebSocketRequestValidationError)):
                    raise
                inhalt = getattr(request, "_body", None)
                hat_inhalt = bool(inhalt) or request.headers.get("content-length", "0") not in ("", "0")
                antwort = antwort_fuer_fehler(exc, request.method, hat_inhalt)
                if antwort.status_code >= 500:
                    logger.error("%s %s: unbehandelter Fehler", request.method, request.url.path, exc_info=exc)
                else:
                    logger.warning("%s %s: Eingabe abgewiesen (%s: %s)", request.method, request.url.path,
                                   type(exc).__name__, exc)
                return antwort

        return handler


def alle_routen_umhuellt(app) -> list[str]:
    """Waechter: Routen, die NICHT durch die Huelle laufen (leer = gut)."""
    fehlend = []
    for r in app.routes:
        if isinstance(r, APIRoute) and not (isinstance(r, PbpRoute) and getattr(r.endpoint, "__pbp_huelle__", False)):
            fehlend.append(f"{sorted(r.methods)} {r.path}")
    return fehlend
