"""Tool-Module für den Bewerbungs-Assistent MCP Server.

Die Werkzeuge sind nach Fachgebiet auf Module aufgeteilt (profil, dokumente, jobs, bewerbungen, suche, export_tools, analyse,
workflows, kontakte, elwosa, tasks, komponenten, update, speicher, mail_quelle, firmen_stamm); `register_all` meldet jedes bei
FastMCP an. WIE VIELE es sind, steht absichtlich nicht hier: die Zahl wird zur Laufzeit gezaehlt
(`python scripts/werkzeug_inventar.py`, `pbp_capabilities`) und in `tests/test_v18_werkzeug_zahlen_1148.py` gegen die Dokumente
gehalten. Eine Zahl in einem Docstring war schon bei ihrer Niederschrift eine Momentaufnahme (47, dann 261).
"""

import functools
import os
import threading
import time
from collections import deque
from threading import Lock

from . import profil, dokumente, jobs, bewerbungen, suche, export_tools, analyse, workflows, kontakte, elwosa, tasks, komponenten, update, speicher, mail_quelle, firmen_stamm, api_weg


# === Tool-Timing Telemetrie (#636, beta.60) ============================
# Ringbuffer mit den letzten Tool-Calls fuer Diagnose. Hilft Timeouts
# einzugrenzen — wenn ein Tool 30+s braucht oder gar nicht zurueckkommt,
# sieht man das im pbp_diagnose-Output. Threadsafe.

_TOOL_CALL_LOG = deque(maxlen=200)
_TOOL_CALL_LOG_LOCK = Lock()
_SLOW_TOOL_THRESHOLD_SEC = 5.0


def record_tool_call(name: str, duration_sec: float, status: str = "ok",
                     args_summary: str = "", error: str = "") -> None:
    """Schreibt einen Tool-Call-Eintrag ins Ringbuffer."""
    with _TOOL_CALL_LOG_LOCK:
        _TOOL_CALL_LOG.append({
            "name": name,
            "duration_sec": round(duration_sec, 3),
            "status": status,
            "args_summary": args_summary[:120],
            "error": error[:200],
            "at": time.time(),
            "pid": os.getpid(),
        })


def get_recent_tool_calls(limit: int = 50) -> list:
    """Liefert die letzten N Tool-Calls (neueste zuerst)."""
    with _TOOL_CALL_LOG_LOCK:
        snapshot = list(_TOOL_CALL_LOG)
    return list(reversed(snapshot[-limit:]))


def get_slow_tool_calls(limit: int = 20, threshold_sec: float | None = None) -> list:
    """Liefert die langsamsten Tool-Calls aus dem Ringbuffer."""
    threshold = threshold_sec if threshold_sec is not None else _SLOW_TOOL_THRESHOLD_SEC
    with _TOOL_CALL_LOG_LOCK:
        snapshot = list(_TOOL_CALL_LOG)
    slow = [e for e in snapshot if e["duration_sec"] >= threshold]
    return sorted(slow, key=lambda e: e["duration_sec"], reverse=True)[:limit]


def time_tool(logger, name: str):
    """Decorator-Faktory fuer Tool-Funktionen.

    Misst Dauer, schreibt einen Eintrag ins Telemetrie-Buffer und loggt
    Warnings bei Slow-Calls. Verwendet von hot-paths (#636) — nicht alle
    Tools, sondern jene die in Issue-Reports auftauchen.

    Verwendung:
        gate = time_tool(logger, "bewerbung_status_aendern")
        @mcp.tool()
        @gate
        def bewerbung_status_aendern(...): ...
    """
    def decorator(fn):
        @functools.wraps(fn)  # WICHTIG: Pydantic/FastMCP brauchen die
                              # Original-Signatur fuer Schema-Generation
        def wrapper(*args, **kwargs):
            t0 = time.time()
            err = ""
            try:
                result = fn(*args, **kwargs)
                status = "ok"
                if isinstance(result, dict) and (result.get("fehler") or result.get("error")):
                    status = "fehler"
                    err = str(result.get("fehler") or result.get("error"))[:200]
                return result
            except Exception as exc:
                status = "exception"
                err = f"{type(exc).__name__}: {exc}"[:200]
                raise
            finally:
                dur = time.time() - t0
                # Args-Summary: nur erste 120 Zeichen
                try:
                    summary_parts = []
                    if args:
                        summary_parts.append(f"args={len(args)}")
                    if kwargs:
                        summary_parts.append(", ".join(
                            f"{k}={str(v)[:30]}" for k, v in list(kwargs.items())[:3]
                        ))
                    args_summary = "; ".join(summary_parts)
                except Exception:
                    args_summary = ""
                record_tool_call(name, dur, status, args_summary, err)
                if dur >= _SLOW_TOOL_THRESHOLD_SEC:
                    logger.warning(
                        "SLOW MCP-Tool: %s dauerte %.2fs (status=%s)",
                        name, dur, status,
                    )
                else:
                    logger.info("Tool %s: %.3fs (%s)", name, dur, status)
        return wrapper
    return decorator


# === Granulare KI-Steuerung (#425, beta.56) ============================
# Shared gate-Helper. Returnt None wenn erlaubt, sonst ein dict das die
# Tools direkt zurueckgeben koennen.

_KI_FEATURE_LABELS = {
    "jobsuche": "Jobsuche via Claude",
    "dokumentenanalyse": "Dokumentenanalyse",
    "stellenanalyse": "Stellenanalyse / Fit-Bewertung",
    "bewerbungserstellung": "Bewerbungs-Erstellung",
    "coaching": "Interview- und Verhandlungs-Coaching",
    "ersterfassung": "Profil-Ersterfassung via Claude",
    "guidance": "KI-Hinweise im Dashboard",
}


def ki_gate(db, feature: str) -> dict | None:
    """Pruefung vor jeder KI-Operation (#425).

    Liefert None wenn erlaubt, sonst ein Fehler-Dict das das Tool direkt
    zurueckgeben kann. Beachtet Master-Switch + Feature-Toggle.
    """
    try:
        if db.is_ki_feature_enabled(feature):
            return None
    except Exception:
        return None
    from ..services.menue import pfad
    from ..services.dashboard_link import einstellung_link
    label = _KI_FEATURE_LABELS.get(feature, feature)
    cfg = db.get_ki_features()
    if not cfg.get("master", True):
        grund = "KI-Master-Switch ist aus"
        wo = pfad("claude")
        schalter = "master"
    else:
        grund = f"Feature '{label}' ist deaktiviert"
        wo = f"{pfad('claude')} ({label})"
        schalter = feature
    # #1457 (H51): dazu der Link, der genau diesen Schalter hervorhebt. Er schaltet nie selbst.
    try:
        link = einstellung_link(ki=schalter)
    except ValueError:
        link = einstellung_link()
    return {
        "fehler": grund,
        "feature": feature,
        "ki_blockiert": True,
        "hinweis": (
            f"{grund}. Du kannst es im Dashboard wieder einschalten: {wo}. Direkt zum Schalter: {link}"
        ),
        "link": link,
    }


def veralteter_name(mcp, alt: str, neu_fn, neu: str) -> None:
    """Registriert `alt` als Weiterleitung auf `neu` (H29, #1087 G11).

    Ein umbenanntes Werkzeug bleibt einen Release lang unter dem alten
    Namen erreichbar — Anleitungen, Notizen und fremde Prompts, die ihn
    nennen, laufen nicht ins Leere. Die Beschreibung sagt, wie es heisst.
    """
    import functools

    @functools.wraps(neu_fn)
    def weiterleitung(*args, **kwargs):
        return neu_fn(*args, **kwargs)

    weiterleitung.__name__ = alt
    weiterleitung.__qualname__ = alt
    weiterleitung.__doc__ = (
        f"Veraltet: heisst jetzt {neu}. Gleiche Parameter, gleiche Wirkung; "
        f"der alte Name bleibt einen Release lang erreichbar. Nutze {neu}.")
    mcp.tool(name=alt)(weiterleitung)


def _parameter_beschreiben(fn, texte: dict) -> None:
    """Setzt je Parameter `Annotated[typ, Field(description=...)]`.

    FastMCP liest Parameterbeschreibungen nur aus Annotationen, nicht aus
    dem Docstring. Ein Parameter mit eigener Beschreibung bleibt, wie er ist.
    """
    if not texte:
        return
    import inspect
    import typing
    from pydantic import Field
    try:
        hinweise = typing.get_type_hints(fn, include_extras=True)
    except Exception:
        return
    parameter = inspect.signature(fn).parameters
    for pname, text in texte.items():
        if pname not in parameter or pname not in hinweise:
            continue
        typ = hinweise[pname]
        if typing.get_origin(typ) is typing.Annotated:
            continue
        fn.__annotations__[pname] = typing.Annotated[typ, Field(description=text)]


def _mit_ki_sperre(fn, name: str, db):
    """Setzt die KI-Sperre aus `services/ki_zuordnung` um ein Werkzeug (H25).

    Die Zuordnung steht an einer Stelle; hier wird sie beim Registrieren
    umgesetzt, damit kein Werkzeug die Pruefung selbst tragen (oder
    vergessen) muss.
    """
    import functools
    import inspect
    from ..services import ki_zuordnung

    signatur = inspect.signature(fn)

    @functools.wraps(fn)
    def gesperrt(*args, **kwargs):
        try:
            argumente = signatur.bind_partial(*args, **kwargs).arguments
        except TypeError:
            argumente = dict(kwargs)
        funktion, alternative = ki_zuordnung.funktion_fuer(name, argumente)
        if funktion:
            gate = ki_gate(db, funktion)
            if gate is not None:
                if alternative:
                    gate["alternative"] = alternative
                return gate
        return fn(*args, **kwargs)

    return gesperrt


def _mit_profilgrenze(fn, name: str, db):
    """Kennungen eines anderen Profils gelten als unbekannt (#1338).

    Jedes Werkzeug mit `bewerbung_id`, `application_id` oder `todo_id` laeuft
    hier vorbei: gehoert die Kennung einem anderen als dem aktiven Profil,
    antwortet es wie bei einer unbekannten Kennung, ohne das Werkzeug zu rufen.
    Die Regel steht in `services/profilgrenze.py`.
    """
    import functools
    import inspect
    from ..services import profilgrenze

    signatur = inspect.signature(fn)
    if not set(signatur.parameters) & set(profilgrenze.PARAMETER):
        return fn

    def _fremd(args, kwargs):
        try:
            argumente = signatur.bind_partial(*args, **kwargs).arguments
        except TypeError:
            argumente = dict(kwargs)
        return profilgrenze.fremder_parameter(db, argumente)

    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def begrenzt_async(*args, **kwargs):
            art = _fremd(args, kwargs)
            if art:
                return {"fehler": profilgrenze.ANTWORT[art]}
            return await fn(*args, **kwargs)
        return begrenzt_async

    @functools.wraps(fn)
    def begrenzt(*args, **kwargs):
        art = _fremd(args, kwargs)
        if art:
            return {"fehler": profilgrenze.ANTWORT[art]}
        return fn(*args, **kwargs)

    return begrenzt


# Wie tief steckt dieser Thread gerade in Werkzeugaufrufen? Nur der aeusserste
# Aufruf raeumt auf: ein Werkzeug darf ein anderes als Funktion aufrufen, und
# dessen Ende ist nicht das Ende der Arbeit.
_AUFRUF = threading.local()

# Wie viele Aufrufe je Werkzeug laufen gerade (aeusserste Ebene)? Die
# Middleware fragt das nach einer Zeitueberschreitung (#1148): der Arbeits-
# Thread laesst sich nicht abbrechen und rechnet weiter, und eine sofortige
# Wiederholung startete dieselbe Rechnung ein zweites Mal.
_LAUFENDE = {}
_LAUFENDE_LOCK = threading.Lock()


def laufende_aufrufe(name: str) -> int:
    """Wie viele Aufrufe dieses Werkzeugs laufen gerade?"""
    with _LAUFENDE_LOCK:
        return _LAUFENDE.get(name, 0)


def _laufend_zaehlen(name: str, delta: int) -> None:
    with _LAUFENDE_LOCK:
        stand = _LAUFENDE.get(name, 0) + delta
        if stand > 0:
            _LAUFENDE[name] = stand
        else:
            _LAUFENDE.pop(name, None)


def _mit_aufraeumen(fn, name: str, db):
    """Nimmt eine Transaktion zurueck, die ein Werkzeug offen liess (#1144).

    Das Sicherheitsnetz aus #708 sass in der Middleware, also im
    Event-Loop-Thread — und seit A28 (#900) hat jeder Thread seine eigene
    Connection. Ein synchrones Werkzeug laeuft in einem Worker-Thread; dort
    bleibt eine nicht abgeschlossene Transaktion liegen, wenn es vor dem
    Commit abbricht. Gemessen: ein anderer Schreiber scheitert dann mit
    "database is locked", und der naechste Commit desselben Workers
    schreibt die halbe Arbeit eines ganz anderen Aufrufs fest.

    Darum im Worker, direkt nach dem aeussersten Aufruf. Zurueckgenommen wird
    nur, was dieser Aufruf selbst offen liess: war beim Eintritt schon eine
    Transaktion offen, gehoert sie dem Aufrufer. Asynchrone Werkzeuge laufen
    im Event-Loop-Thread; fuer sie genuegt die Middleware.
    """
    import functools
    import inspect

    if inspect.iscoroutinefunction(fn):
        return fn

    @functools.wraps(fn)
    def aufgeraeumt(*args, **kwargs):
        tiefe = getattr(_AUFRUF, "tiefe", 0)
        war_offen = db.offene_transaktion() if tiefe == 0 else True
        _AUFRUF.tiefe = tiefe + 1
        if tiefe == 0:
            _laufend_zaehlen(name, +1)
        try:
            return fn(*args, **kwargs)
        finally:
            _AUFRUF.tiefe = tiefe
            if tiefe == 0:
                _laufend_zaehlen(name, -1)
            if not war_offen:
                try:
                    db.rollback_if_stale(context=f"Tool '{name}'")
                except Exception:  # noqa: BLE001 — das Netz darf nie selbst fallen
                    pass

    return aufgeraeumt


class _AnnotierendesMCP:
    """Reicht alles an den echten Server durch und setzt beim Registrieren
    die MCP-Annotations aus `services/werkzeug_schutz` (H27, #1087 G7).

    Die Werkzeuge schreiben weiter schlicht `@mcp.tool()`. Annotations an
    260 Decorators einzeln zu pflegen, waere dieselbe Bauform wie die
    sechs Schutzkonventionen, die hier abgeloest werden.
    """

    def __init__(self, mcp, db=None):
        self._mcp = mcp
        self._db = db

    def __getattr__(self, attr):
        return getattr(self._mcp, attr)

    def tool(self, name_or_fn=None, **kwargs):
        from ..services.werkzeug_schutz import annotations_fuer

        from ..services import werkzeug_katalog as _katalog

        def registrieren(fn):
            name = kwargs.get("name") or (
                name_or_fn if isinstance(name_or_fn, str) else fn.__name__)
            anno = annotations_fuer(name)
            if anno and not kwargs.get("annotations"):
                kwargs["annotations"] = anno
            # H21 (#1087 G1): Tag, Kurzbeschreibung ohne Geschichte, und
            # die Parametertexte ins Eingabeschema statt in den Fliesstext.
            doc = fn.__doc__ or ""
            kwargs.setdefault("tags", {_katalog.tag(name)})
            kwargs.setdefault("description", _katalog.beschreibung(name, doc))
            _parameter_beschreiben(fn, _katalog.parameter_texte(doc))
            # H25 (#1087 G5): KI-Sperre zentral aus der Zuordnung.
            from ..services import ki_zuordnung as _ki
            if self._db is not None and (name in _ki.ZUORDNUNG or name == "workflow_starten"):
                fn = _mit_ki_sperre(fn, name, self._db)
            # #1338: Kennungen eines anderen Profils gelten als unbekannt.
            if self._db is not None:
                fn = _mit_profilgrenze(fn, name, self._db)
            # #1144: das Rollback-Netz gehoert in den Worker-Thread des Werkzeugs.
            if self._db is not None:
                fn = _mit_aufraeumen(fn, name, self._db)
            if isinstance(name_or_fn, str):
                return self._mcp.tool(name_or_fn, **kwargs)(fn)
            return self._mcp.tool(**kwargs)(fn)

        if callable(name_or_fn):
            return registrieren(name_or_fn)
        return registrieren


def mit_katalog(mcp, db):
    """Der Server, so wie `register_all` ihn an die Module reicht: mit
    Tags, Kurzbeschreibungen, Annotations und KI-Sperre. Fuer Tests, die
    nur einzelne Module registrieren."""
    return _AnnotierendesMCP(mcp, db)


def register_all(mcp, db, logger):
    """Registriert alle Tools beim MCP-Server."""
    # #1144: der Budget-Pool raeumt die Connection seiner Worker selbst auf.
    from ..services import tool_budget as _tb
    _tb.aufraeumen_fuer(db)
    mcp = _AnnotierendesMCP(mcp, db)
    profil.register(mcp, db, logger)
    dokumente.register(mcp, db, logger)
    jobs.register(mcp, db, logger)
    bewerbungen.register(mcp, db, logger)
    suche.register(mcp, db, logger)
    export_tools.register(mcp, db, logger)
    analyse.register(mcp, db, logger)
    workflows.register(mcp, db, logger)
    kontakte.register(mcp, db, logger)  # v1.7.0 #563
    elwosa.register(mcp, db, logger)    # v1.7.0-beta.37 #599
    tasks.register(mcp, db, logger)     # v1.7.0-beta.85 #666 D19
    komponenten.register(mcp, db, logger)  # v1.8.0-beta.0 #751 I10
    update.register(mcp, db, logger)       # v1.8.0 #1093 Auto-Update
    speicher.register(mcp, db, logger)     # v1.8.0 #1131 Speicher & Downloads
    mail_quelle.register(mcp, db, logger)  # v1.8.0 #947 Mail-Ordner als Quelle (Zugangsschicht)
    firmen_stamm.register(mcp, db, logger)  # v1.8.0 #1080 Firmen-Stammsatz (Stufe 2)
    # #1236: der optionale API-Weg. Nur mit Schluessel in der Umgebung beim Start -- ohne ihn gibt es diese Werkzeuge nicht,
    # und die Werkzeugliste ist genau die von vorher.
    from ..services import api_backend as _api_backend
    if _api_backend.schluessel_vorhanden():
        api_weg.register(mcp, db, logger)
