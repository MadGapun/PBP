"""MCP Server for Bewerbungs-Assistent — Composition Root.

Initialisiert Logging, Datenbank und MCP-Server.
Registriert alle Tools, Resources und Prompts aus den jeweiligen Modulen.
Startet das Web-Dashboard in einem Hintergrund-Thread.
"""

import sys
import os
import json
import threading
import logging
import functools
import time

_PROZESS_START = time.monotonic()  # #1393: Zeit seit Beginn des Imports

from fastmcp import FastMCP

from .database import Database, get_data_dir
from .heartbeat import write_heartbeat, start_periodic_heartbeat, start_ollama_warmup_loop

# Logging: Datei + stderr (stdout ist für MCP-Protokoll reserviert!)
from .logging_config import setup_logging
setup_logging(console=True)
logger = logging.getLogger("bewerbungs_assistent")
try:  # #1450: ein Nebenbestand aus einem fehlerhaften Startweg bis v1.8.13 wird genannt, nie angefasst
    from .datenordner_standard import nebenbestand_hinweis as _nebenbestand_hinweis
    _neben = _nebenbestand_hinweis()
    if _neben:
        logger.warning("%s", _neben)
except Exception:  # noqa: BLE001 - ein Hinweis darf den Start nie verhindern
    pass

def _start_ohne_datenbank_melden(exc: BaseException) -> None:
    """Der Start scheitert beim Öffnen der Datenbank: Spur im Log und eine Zeile für Menschen (#1149).

    Auf dem Weg über Claude Desktop (`python -m bewerbungs_assistent`) blieb ein
    solcher Fehler ohne Spur: Traceback nur auf stderr, `pbp.log` leer, der
    Dashboard-Port nie gebunden — und der Installer verweist für Fehler auf
    `pbp.log`. Gemessen mit gesperrtem Sicherungsordner.
    """
    try:
        ordner = str(get_data_dir())
    except Exception:  # noqa: BLE001 — selbst der Ordner kann das Problem sein
        ordner = "(Datenordner nicht ermittelbar)"
    grund = str(exc).strip() or exc.__class__.__name__
    text = (
        f"PBP konnte die Datenbank nicht öffnen und startet deshalb nicht. Grund: {grund} "
        f"Datenordner: {ordner}. Häufige Ursachen: kein Schreibrecht oder kein freier Platz "
        "im Datenordner (auch im Unterordner 'backups'), die Datei ist von einem anderen "
        "Programm gesperrt oder beschädigt. Behebe die Ursache und starte PBP neu; "
        "Sicherungen der Datenbank liegen im Unterordner 'backups'."
    )
    try:
        logger.critical(text, exc_info=exc)
    except Exception:  # noqa: BLE001
        pass
    try:
        sys.stderr.write(text + "\n")
        sys.stderr.flush()
    except Exception:  # noqa: BLE001
        pass


# Initialize database
db = Database()
try:
    db.initialize()
except Exception as _start_fehler:
    _start_ohne_datenbank_melden(_start_fehler)
    raise

# #303: Zombie-Background-Jobs bereinigen (von vorherigem Absturz).
# #1107: als Methode, damit sie pruefbar ist; sie kennt auch das alte
# 'laeuft' des Lernlaufs.
try:
    zombie_count = db.unterbrochene_jobs_abbrechen()
    if zombie_count:
        logger.info("Zombie-Jobs bereinigt: %d Jobs auf 'abgebrochen' gesetzt", zombie_count)
except Exception as e:
    logger.warning("Zombie-Job-Cleanup fehlgeschlagen: %s", e)

# PBP-MCP Instruktionen — werden beim MCP-Initialize-Handshake an
# Claude Desktop gesendet und sind Teil des System-Kontextes fuer diesen
# Server.
#
# H28 (#1087 G10): bis v1.7.134 bestanden sie zu einem Drittel aus
# GitHub-Regeln und sagten nichts ueber die Menschen, die PBP nutzen,
# den Ton, den Einstieg, die Bedeutung der Punkte, erfundene
# Absagegruende, Loeschen, Datenschutz oder den Weg ins Dashboard. Die
# Regeln fuer Texte nach aussen stehen jetzt in pbp_grenze_melden und im
# Prompt problem_melden, wo sie gebraucht werden.
from .services.punkte import SCORE_BEDEUTUNG as _SCORE_BEDEUTUNG
from .services.ton import TON as _TON
from .services.datenschutz import KURZ as _DATENSCHUTZ
from .services.dashboard_link import dashboard_link as _dashboard_link

PBP_INSTRUCTIONS = f"""\
PBP (Persönliches Bewerbungs-Portal) ist die Quelle für alles rund um
die Jobsuche dieses Menschen: Profil, Stellen, Bewerbungen, Dokumente,
Termine, Aufgaben, Statistik.

NUTZER UND TON
Menschen auf Jobsuche, oft ohne Technikwissen, manchmal nach vielen
Absagen müde. {_TON} Sprich Deutsch. Nenne keine Werkzeugnamen,
IDs oder Fachbegriffe, wenn ein Satz genügt.

EINSTIEG
Rufe zu Beginn profil_status() auf. Die Antwort nennt den nächsten
Schritt; ohne Profil ist das die Ersterfassung ("Starte die
Ersterfassung"). Das Dashboard liegt unter {_dashboard_link()}; viele
Antworten tragen ein Feld dashboard_link, das direkt zur Stelle oder
Bewerbung führt — nenne es, wenn der Mensch dort weitermachen will.

WAHRHEIT
- Firmen-Status nie aus dem Gedaechtnis: sobald eine Firma mit einer
  Wertung fällt ("kenne ich", "war abgesagt", "läuft noch"), zuerst
  firma_kontext(firmenname) und nur dessen Ergebnis wiedergeben.
- Punkte: {_SCORE_BEDEUTUNG}
- Eine Bewertung einer Stelle entsteht erst, wenn du Anzeige und Profil
  gelesen hast (fit_analyse); halte es mit stelle_urteil_speichern fest.
- Absagegründe nie erfinden: nur aus der Liste, die das Werkzeug nennt,
  oder aus dem, was die Firma geschrieben hat.

SICHERHEIT UND DATENSCHUTZ
- NIEMALS direkt in die Datenbank (pbp.db) schreiben oder über andere
  Werkzeuge (Dateisystem, sqlite, Desktop Commander) an PBP-Daten gehen:
  das umgeht die PBP-Logik (Verlauf, Lerneffekte, Sicherungen).
- Vor jedem Loeschen die Vorschau zeigen und die Bestaetigung des
  Menschen abwarten; die Werkzeuge liefern die Vorschau von selbst.
- {_DATENSCHUTZ} Einzelne Bereiche lassen sich in den Einstellungen
  sperren; ein gesperrtes Werkzeug sagt das und nennt eine Alternative.

WERKZEUGWAHL
- Bei Unklarheit pbp_capabilities() — kuratierte Übersicht nach
  Aufgaben.
- Fehlt ein Werkzeug, zuerst pbp_capabilities(): nennt es einen
  ausgeschalteten Bereich, gib Grund und Link weiter und weiche nicht aus.
- Viele Stellen auf einmal aussortieren: stellen_bulk_bewerten mit
  dry_run=True, dann anwenden — nicht hundertmal stelle_einordnen.
- Soll ein Filter bleiben (als Ansicht oder als Regel für neue Treffer,
  auch nach der Sprache der Anzeige): stellen_filter_verwalten.
- Reparatur- und Diagnosewerkzeuge sind nur im Expertenmodus sichtbar
  (expertenmodus_setzen).
- Bietet PBP nichts Passendes: pbp_grenze_melden(...) statt eines
  stillen Umwegs. Die Antwort sagt, was vor einer Meldung zu tun ist.
"""

# Create MCP server
mcp = FastMCP(
    "Bewerbungs-Assistent",
    instructions=PBP_INSTRUCTIONS,
)


# ============================================================
# Zentrale Tool-Aufruf-Protokollierung via FastMCP Middleware
# ============================================================

from fastmcp.server.middleware import Middleware


class HeartbeatMiddleware(Middleware):
    """Loggt jeden Tool-Aufruf, schreibt Heartbeat und erzwingt Timeouts (#303)."""

    # Tools die länger laufen dürfen (z.B. Jobsuche mit Scrapern)
    LONG_RUNNING_TOOLS = {"jobsuche_starten", "jobsuche_status"}
    DEFAULT_TIMEOUT = 60  # Sekunden
    LONG_TIMEOUT = 300    # 5 Minuten für Scraper-Tools

    #: Aufrufe, die in die Zeitüberschreitung liefen: (Werkzeug, Argumente) ->
    #: Zeitpunkt. Der Arbeits-Thread eines synchronen Werkzeugs lässt sich nicht
    #: abbrechen und rechnet weiter (#1148); eine sofortige Wiederholung mit
    #: denselben Argumenten startete dieselbe Rechnung ein zweites Mal.
    _abgelaufen: dict = {}

    #: Aufrufe, die nach der Frist weiterlaufen. Die Referenz haelt die Aufgabe am Leben, bis sie fertig ist.
    _nachlaeufer: set = set()

    @classmethod
    def _nachlauf_ende(cls, aufgabe) -> None:
        cls._nachlaeufer.discard(aufgabe)
        if not aufgabe.cancelled():
            aufgabe.exception()  # abholen, sonst meldet asyncio "Task exception was never retrieved"

    @classmethod
    async def _mit_frist(cls, coro, frist):
        """Wartet hoechstens `frist` Sekunden auf den Aufruf und laesst ihn danach weiterlaufen (#1148).

        `asyncio.wait_for` bricht nach der Frist ab und wartet dann auf das Ende des Abbruchs. Seit fastmcp 3.4.18
        (gemessen 31.12.2026) wartet der Abbruch eines synchronen Werkzeugs auf dessen Arbeits-Thread - die Antwort
        kam erst, wenn das Werkzeug fertig war, die Frist wirkte nicht mehr. Hier wird nach der Frist nicht
        abgebrochen: die Aufgabe rechnet zu Ende (wie der Thread ohnehin), die Antwort geht sofort.
        """
        import asyncio
        aufgabe = asyncio.ensure_future(coro)
        try:
            fertig, _ = await asyncio.wait({aufgabe}, timeout=frist)
        except asyncio.CancelledError:
            aufgabe.cancel()  # der Aufrufer selbst wurde abgebrochen (Verbindung weg)
            raise
        if aufgabe in fertig:
            return aufgabe.result()
        cls._nachlaeufer.add(aufgabe)
        aufgabe.add_done_callback(cls._nachlauf_ende)
        raise asyncio.TimeoutError

    @staticmethod
    def _schluessel(context, tool_name):
        try:
            args = json.dumps(getattr(context.message, "arguments", None) or {},
                              sort_keys=True, default=str, ensure_ascii=False)
        except Exception:  # noqa: BLE001
            args = ""
        return (tool_name, args)

    async def on_call_tool(self, context, call_next):
        import asyncio
        from fastmcp.exceptions import ToolError
        tool_name = context.message.name if context.message else "unknown"
        # Heartbeat VOR dem Log-Aufruf: friert Logging je ein (#760),
        # dokumentiert der Heartbeat den Call trotzdem noch.
        write_heartbeat(tool_name)
        logger.info("Tool aufgerufen: %s", tool_name)

        # #1093: ist die Datenbank neuer als dieses Programm (ein Auto-Update hat sie umgestellt, dieser Prozess
        # laeuft noch in der alten Fassung), schreibt dieser Prozess nichts mehr.
        from .services import schema_schutz
        abgewiesen = schema_schutz.werkzeug_abweisen(db, tool_name)
        if abgewiesen is not None:
            from fastmcp.exceptions import ToolError as _ToolError
            raise _ToolError(abgewiesen)

        # #1148 Punkt 9 (Rest): zwei Schreibweisen desselben Parameters (firma/company, titel/title, dokument_id/document_id, ...)
        # nimmt jedes Werkzeug an. Die Namen eines Werkzeugs stehen in seinem Eingabeschema; ein Name, den es NICHT kennt, wird in
        # den bekannten derselben Gruppe uebersetzt (services/parameter_aliase) — BEVOR die Kennungen normalisiert werden.
        try:
            from .services.parameter_aliase import uebersetzen as _alias_uebersetzen
            _werkzeug = await mcp.get_tool(tool_name)
            _bekannte = set((getattr(_werkzeug, "parameters", None) or {}).get("properties", {}))
            _aliase = _alias_uebersetzen(getattr(context.message, "arguments", None), _bekannte)
            if _aliase is not None and hasattr(context.message, "model_copy"):
                context = context.copy(message=context.message.model_copy(update={"arguments": _aliase}))
        except Exception:  # noqa: BLE001 -- eine Zugabe: ein Fehler dort kostet den Aufruf nie
            logger.debug("Parameter-Aliase nicht angewendet", exc_info=True)

        # #1148 Punkt 9: typisierte Kennungen ("APP-42061e46", "JOB-…") nimmt jedes Werkzeug an.
        # PBP gibt sie aus, aber nur einzelne Werkzeuge verstanden sie wieder; das Praefix faellt
        # deshalb hier weg, bevor ein Werkzeug die Argumente sieht.
        from .services.typed_ids import FalscheKennung, normalisiere_argumente
        try:
            neue_argumente = normalisiere_argumente(getattr(context.message, "arguments", None))
        except FalscheKennung as exc:
            raise ToolError(json.dumps({
                "error": "falsche_kennung",
                "tool": tool_name,
                "message": str(exc),
            }, ensure_ascii=False))
        if neue_argumente is not None and hasattr(context.message, "model_copy"):
            context = context.copy(
                message=context.message.model_copy(update={"arguments": neue_argumente}))

        timeout = self.LONG_TIMEOUT if tool_name in self.LONG_RUNNING_TOOLS else self.DEFAULT_TIMEOUT

        # #1148: lief derselbe Aufruf eben in die Zeitüberschreitung und rechnet
        # noch, nicht ein zweites Mal starten.
        schluessel = self._schluessel(context, tool_name)
        if schluessel in self._abgelaufen:
            from .tools import laufende_aufrufe
            if laufende_aufrufe(tool_name) > 0:
                raise ToolError(json.dumps({
                    "error": "laeuft_noch",
                    "tool": tool_name,
                    "message": (
                        f"'{tool_name}' rechnet mit diesen Angaben noch, nachdem die "
                        "Zeit überschritten war. Warte einen Moment und frage dann noch "
                        "einmal — eine Wiederholung jetzt würde dieselbe Rechnung ein "
                        "zweites Mal starten."),
                }, ensure_ascii=False))
            self._abgelaufen.pop(schluessel, None)

        try:
            result = await self._mit_frist(call_next(context), timeout)
            return result
        except asyncio.TimeoutError:
            logger.error("Tool %s Timeout nach %ds", tool_name, timeout)
            self._abgelaufen[schluessel] = True
            if len(self._abgelaufen) > 50:  # Altlasten nicht anhaeufen
                self._abgelaufen.pop(next(iter(self._abgelaufen)), None)
            # Strukturierter Fehler statt Silence (#303). #1148: als Fehler
            # MELDEN statt als Ergebnis ohne strukturierten Inhalt zu bauen —
            # jedes Werkzeug deklariert ein Ausgabeschema, und die Pruefung
            # ersetzte die deutsche Meldung durch "Output validation error:
            # outputSchema defined but no structured output returned".
            raise ToolError(json.dumps({
                "error": "timeout",
                "tool": tool_name,
                "timeout_seconds": timeout,
                "message": (
                    f"Tool '{tool_name}' hat nach {timeout} Sekunden nicht geantwortet. "
                    f"Mögliche Ursache: DB-Lock oder externer Service nicht erreichbar. "
                    f"Die Rechnung kann im Hintergrund noch laufen — warte einen "
                    f"Moment, bevor du es erneut versuchst."
                ),
            }, ensure_ascii=False))
        except Exception as e:
            logger.error("Tool %s Fehler: %s", tool_name, e, exc_info=True)
            raise
        finally:
            # #708: Bricht wait_for ein Tool mitten in einem Write ab (oder
            # leakt ein Fehlerpfad eine Transaktion), bliebe der Write-Lock
            # sonst dauerhaft offen — jeder weitere Write (auch der des
            # Dashboard-Threads) scheitert dann bis zum Neustart.
            # #1144: das wirkt nur auf die Connection DIESES Threads, also
            # des Event-Loops (asynchrone Werkzeuge). Synchrone Werkzeuge
            # laufen in Worker-Threads mit eigener Connection; dort raeumt
            # `tools/__init__._mit_aufraeumen` im Worker selbst auf.
            try:
                db.rollback_if_stale(context=f"Tool '{tool_name}'")
            except Exception:
                pass


mcp.add_middleware(HeartbeatMiddleware())


# ============================================================
# Tools, Resources und Prompts registrieren
# ============================================================

from .tools import register_all
from .resources import register_resources
from .prompts import register_prompts

register_all(mcp, db, logger)
register_resources(mcp, db, logger)
register_prompts(mcp, db, logger)

# H21 (#1087 G1): Wartungs- und Entwicklerwerkzeuge nur im Expertenmodus.
# #1455 (H50): dazu die Werkzeugpakete; beim ersten Start ohne Einstellung legt `beim_start` die Vorgabe fest
# (bestehende Installation: alles, frische: grund/einrichten/suchen).
from .services import werkzeug_katalog as _werkzeug_katalog
from .services import werkzeugpakete as _werkzeugpakete
try:
    _pakete_beim_start = _werkzeugpakete.beim_start(db)
except Exception as _exc:  # noqa: BLE001 - im Zweifel alles (Recall vor Praezision)
    logger.warning("Werkzeugpakete nicht lesbar, es gilt alles: %s", _exc)
    _pakete_beim_start = list(_werkzeug_katalog.PAKETE)
_werkzeug_katalog.sichtbarkeit_anwenden(mcp, _werkzeug_katalog.beim_start_sichtbar(db), pakete=_pakete_beim_start)
# #1454 (H49): Umschalten (auch aus dem Dashboard) wirkt auf diesen Server und wird jeder KI-Sitzung gemeldet.
_werkzeug_katalog.server_anmelden(mcp)


# ============================================================
# Server runner
# ============================================================

#: Wie lange ein Prozess auf die erste Antwort seines Webteils wartet, bevor er selbst meldet, dass er haengt (#1393).
DASHBOARD_BEREIT_FRIST_S = 90.0


def dashboard_bereit_melden(port: int, *, warte=None, frist: float = DASHBOARD_BEREIT_FRIST_S) -> bool:
    """Wartet auf die erste Antwort von /api/health und meldet das Ergebnis ins Log (#1393).

    Am 16.11.2026 meldete ein Prozess das Dashboard als gestartet, obwohl es ueber
    80 s nicht antwortete. Jetzt steht "gestartet" erst nach einer Antwort (mit der
    Zeit), sonst eine Warnung, dass der Webteil haengt. True/False fuer Tests.
    """
    if warte is None:
        from .services.browser_oeffnen import warte_bis_bereit
        warte = lambda p, f: warte_bis_bereit(p, frist=f)  # noqa: E731
    t0 = time.monotonic()
    try:
        antwortet = bool(warte(port, frist))
    except Exception as exc:  # noqa: BLE001 — die Meldung darf nie etwas stoeren
        logger.warning("Dashboard-Bereitschaft nicht pruefbar: %s", exc)
        return False
    dauer = time.monotonic() - t0
    if antwortet:
        logger.info("Web Dashboard gestartet auf http://localhost:%d — /api/health antwortet nach %.1f s "
                    "(Prozess seit %.0f s)", port, dauer, time.monotonic() - _PROZESS_START)
    else:
        logger.warning("Web Dashboard: Port %d ist gebunden, /api/health antwortet nach %.0f s nicht — der "
                       "Webteil dieses Prozesses haengt (siehe #1290).", port, dauer)
    return antwortet


def _bereit_melden_starten(port: int) -> threading.Thread:
    t = threading.Thread(target=dashboard_bereit_melden, args=(port,), daemon=True, name="dashboard-bereit")
    t.start()
    return t


def dashboard_im_hintergrund_starten(datenbank, port: int | None = None):
    """Startet das Dashboard als Thread dieses Prozesses — und mit ihm den Planer.

    v1.7.146 (#1138): Der Planer (tägliche Sicherung, geplante Suche, Lernen)
    wurde bisher nur in `dashboard.start_dashboard` gestartet, also nur im
    eigenständigen Dashboard. Der Weg, den Claude Desktop nimmt (dieser hier),
    startete ihn nie: die Karte versprach "PBP sichert einmal am Tag von
    selbst", und es geschah nichts. Wer das Dashboard hostet, hostet auch den
    Planer — an EINER Stelle, damit kein Weg ihn wieder vergisst.

    Gibt den uvicorn-Server zurück (zum sauberen Beenden) oder None, wenn der
    Port belegt ist: dort läuft eine andere Instanz, die das Dashboard und
    damit den Planer hat (kein Doppellauf). Wird sie geschlossen, übernimmt
    dieser Prozess später (`dashboard_nachholen_starten`, #1155).
    """
    from .dashboard import app as dashboard_app
    import uvicorn
    from . import dashboard as _dashboard_module
    from .services import dashboard_halter
    _dashboard_module._db = datenbank  # Set shared database reference

    dash_port = port or int(os.environ.get("BA_DASHBOARD_PORT", "8200"))

    # Port-Konflikt pruefen (#293); #1290: nur eine abgelehnte Verbindung heisst frei
    if dashboard_halter.port_belegt(dash_port):
        # #1149: nicht jeder belegte Port gehoert einem PBP. #1290/#1282: und "keine Antwort" ist unbekannt, nicht fremd.
        auskunft = dashboard_halter.port_auskunft(dash_port)
        if auskunft == dashboard_halter.ANTWORT_PBP:
            logger.warning(
                "Port %d ist bereits belegt — dort laeuft eine andere PBP-Instanz. "
                "Dashboard wird nicht erneut gestartet, MCP-Server laeuft trotzdem.",
                dash_port,
            )
            dashboard_halter.setzen(dashboard_halter.ANDERER, port=dash_port)
        elif auskunft == dashboard_halter.ANTWORT_KEINE:
            from .services import port_besitzer
            besitzer = port_besitzer.besitzer_von_port(dash_port)
            logger.warning(
                "%s Dashboard und Planer starten hier nicht; der MCP-Server laeuft trotzdem.",
                dashboard_halter.belegt_text(dash_port, auskunft, besitzer),
            )
            dashboard_halter.setzen(dashboard_halter.HAENGT, port=dash_port, besitzer=besitzer)
        else:
            from .services import port_besitzer
            besitzer = port_besitzer.besitzer_von_port(dash_port)
            logger.warning(
                "Port %d wird von einem anderen Programm benutzt (kein PBP)%s. "
                "Dashboard und Planer starten hier nicht; der MCP-Server laeuft trotzdem.",
                dash_port, dashboard_halter.besitzer_zusatz(besitzer),
            )
            dashboard_halter.setzen(dashboard_halter.FREMDES, port=dash_port, besitzer=besitzer)
        return None

    config = uvicorn.Config(
        dashboard_app, host="127.0.0.1", port=dash_port, log_level="warning",
    )
    dashboard_server = uvicorn.Server(config)
    dashboard_thread = threading.Thread(target=dashboard_server.run, daemon=True)
    dashboard_thread.start()
    # #1393: "gestartet" erst, wenn /api/health antwortet (Thread, blockiert nichts).
    logger.info("Web Dashboard wird gestartet auf http://localhost:%d", dash_port)
    _bereit_melden_starten(dash_port)
    dashboard_halter.setzen(dashboard_halter.EIGENER, port=dash_port, server=dashboard_server)

    try:
        from .services.automatik_scheduler import start_automatik_scheduler
        start_automatik_scheduler(datenbank)
    except Exception as exc:  # der Planer darf den Serverstart nie verhindern
        logger.warning("Automatik-Scheduler konnte nicht starten: %s", exc)
    return dashboard_server


#: Wie oft ein Prozess, der den Dashboard-Port nicht bekam, nachsieht, ob er
#: inzwischen frei ist (#1155). Selten genug, um nicht aufzufallen; oft genug,
#: dass niemand lange ohne Sicherung dasteht.
DASHBOARD_NACHHOLEN_S = 300


def dashboard_nachholen_starten(datenbank, port: int | None = None,
                                intervall_s: float | None = None):
    """Übernimmt Dashboard und Planer, sobald der Port frei wird (#1155).

    Bis v1.7.147 prüfte der Prozess den Port nur beim Start. Lief dort das
    eigenständige Dashboard (Desktop-Verknüpfung) und wurde später
    geschlossen, gab es bis zum Neustart von Claude Desktop weder Dashboard
    noch tägliche Sicherung noch geplante Suche — und die Karte
    "Sicherungen" versprach weiter "PBP sichert einmal am Tag von selbst".

    Ein Daemon-Thread sieht alle `intervall_s` Sekunden nach; ist der Port
    frei, startet er denselben Weg wie beim Start (Dashboard UND Planer, an
    einer Stelle) und endet. Solange der Port belegt bleibt, passiert nichts.
    Gibt den Thread zurück; `thread.stoppen()` beendet ihn (für Tests).
    """
    from .services import dashboard_halter

    dash_port = port or int(os.environ.get("BA_DASHBOARD_PORT", "8200"))
    pause = DASHBOARD_NACHHOLEN_S if intervall_s is None else intervall_s
    stopp = threading.Event()
    dashboard_halter.pruefintervall_merken(pause)

    def _port_belegt() -> bool:
        return dashboard_halter.port_belegt(dash_port)      # im Zweifel nicht anfassen

    def _schleife():
        while not stopp.wait(pause):
            if dashboard_halter.lesen()["halter"] == dashboard_halter.EIGENER:
                return
            dashboard_halter.versuch_zaehlen()
            if _port_belegt():
                continue
            logger.info(
                "Port %d ist frei geworden — Dashboard und Planer starten jetzt "
                "in diesem Prozess (#1155).", dash_port)
            try:
                if dashboard_im_hintergrund_starten(datenbank, dash_port) is not None:
                    return
            except Exception as exc:  # noqa: BLE001 — beim naechsten Mal wieder
                logger.warning("Dashboard-Nachstart fehlgeschlagen: %s", exc)

    thread = threading.Thread(target=_schleife, daemon=True, name="dashboard-nachholen")
    thread.stoppen = stopp.set
    thread.start()
    logger.info("Dashboard-Port %d ist belegt — dieser Prozess sieht alle %d s nach, "
                "ob er das Dashboard übernehmen kann.", dash_port, int(pause))
    return thread


def run_server():
    """Start the MCP server with optional web dashboard."""
    import atexit
    import signal

    from .services import dashboard_halter

    _dashboard_server = None

    # Start web dashboard in background thread (with managed uvicorn.Server for clean shutdown)
    try:
        _dashboard_server = dashboard_im_hintergrund_starten(db)
    except Exception as e:
        logger.warning("Dashboard konnte nicht gestartet werden: %s", e)
        dashboard_halter.setzen(dashboard_halter.KEINER, fehler=str(e))

    # #1155: hat dieser Prozess das Dashboard nicht bekommen (Port belegt),
    # sieht er spaeter nach, ob er es uebernehmen kann.
    if _dashboard_server is None:
        try:
            dashboard_nachholen_starten(db)
        except Exception as e:
            logger.warning("Dashboard-Nachholen nicht gestartet: %s", e)

    # Clean shutdown handler — stops dashboard + closes DB
    def _cleanup():
        logger.info("Bewerbungs-Assistent wird beendet...")
        # Auch ein SPAETER uebernommenes Dashboard (#1155) muss gestoppt werden.
        _laufend = dashboard_halter.server() or _dashboard_server
        if _laufend:
            try:
                _laufend.should_exit = True
                logger.info("Dashboard-Server gestoppt")
            except Exception as ex:
                logger.warning("Dashboard-Stop Fehler: %s", ex)
        # #1086: Ollama auf Wunsch mit beenden — vor db.close(), weil die
        # Einstellung am Profil liegt. Vorgabe AUS.
        try:
            from .services import ollama_start
            ollama_start.beim_beenden(db)
        except Exception as ex:
            logger.warning("Ollama-Stop beim Beenden uebersprungen: %s", ex)
        try:
            db.close()
            logger.info("Datenbank geschlossen")
        except Exception as ex:
            logger.warning("DB-Close Fehler: %s", ex)

    atexit.register(_cleanup)

    # Signal handlers for graceful shutdown
    def _signal_handler(signum, frame):
        logger.info("Signal %s empfangen, beende...", signum)
        _cleanup()
        sys.exit(0)

    try:
        signal.signal(signal.SIGTERM, _signal_handler)
        signal.signal(signal.SIGINT, _signal_handler)
        if hasattr(signal, "SIGBREAK"):  # Windows
            signal.signal(signal.SIGBREAK, _signal_handler)
    except (OSError, ValueError):
        pass  # Signals not available in all contexts

    # Heartbeat beim Start schreiben (#295) — Dashboard zeigt sofort "Verbunden"
    write_heartbeat("server_start")
    # #304: Periodischer Heartbeat — Dashboard erkennt ob Server lebt (ohne Tool-Calls)
    start_periodic_heartbeat()
    # #638 (v1.7.0-beta.62): Ollama-Warmup-Loop — haelt das lokale Modell warm
    # damit der erste Aufruf nach Inaktivitaet nicht 50-60s Cold-Load kostet
    # (MCP-Timeout-Risiko). Nur aktiv wenn user_state='active'.
    start_ollama_warmup_loop(db)
    # #1001: Ollama auf Wunsch mitstarten. Vorgabe AUS; die Logik liegt in
    # services/ollama_start.py und wird auch vom Dashboard-Startweg und vom
    # Knopf im Einstellungen-Tab aufgerufen — eine Fassung, drei Aufrufer.
    try:
        from .services import ollama_start
        ollama_start.beim_start(db)
    except Exception as exc:
        logger.warning("Ollama-Autostart uebersprungen: %s", exc)
    # #1130: Reste einer fehlgeschlagenen oder abgebrochenen Komponenten-
    # Installation wegraeumen. Beide Startwege (hier und start_dashboard)
    # rufen dieselbe Funktion; laeuft gerade eine Installation, tut sie nichts.
    try:
        from .services import components as _komponenten
        _komponenten.setup_reste_entfernen(db)
    except Exception as exc:
        logger.warning("Komponenten-Aufraeumen uebersprungen: %s", exc)

    # #1093: Auto-Update — Reste weg, Start melden, Zeitgeber. Ohne Installer-Layout tut es nichts.
    try:
        from .services.auto_update import lauf as _auto_update
        _auto_update.beim_start(db)
    except Exception as exc:
        logger.warning("Auto-Update-Start uebersprungen: %s", exc)

    # Run MCP server (blocks on stdio)
    from . import __version__
    logger.info("Bewerbungs-Assistent MCP Server v%s gestartet", __version__)
    mcp.run(transport="stdio")
