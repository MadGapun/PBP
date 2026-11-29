"""Zentrales Logging für alle PBP-Komponenten.

Schreibt in eine rotierende Log-Datei (max 1MB, 1 Backup).
Log-Verzeichnis: %BA_DATA_DIR%/logs/pbp.log
Log-Level konfigurierbar via BA_LOG_LEVEL Umgebungsvariable.

Nutzung:
    from bewerbungs_assistent.logging_config import setup_logging
    setup_logging()  # Einmal beim Start aufrufen
"""
import logging
import os
import queue
import sys
from logging.handlers import QueueHandler, QueueListener, RotatingFileHandler

_initialized = False
_queue_listener = None


class DropOnFullQueueHandler(QueueHandler):
    """QueueHandler der bei voller Queue Records verwirft statt zu blockieren.

    #760: Der MCP-Server laeuft als Kind von Claude Desktop. Liest der
    Client stderr nicht (mehr), laeuft der OS-Pipe-Puffer voll und ein
    direkter StreamHandler-write blockiert — der schreibende Thread haelt
    dabei den Handler-Lock, womit JEDER weitere logger-Aufruf (auch im
    Event-Loop der Tool-Middleware) einfriert: der ganze Server wirkt tot,
    waehrend Dashboard/DB weiterlaufen. Die Queue entkoppelt App-Threads
    vom stderr-write; verworfen wird nur die Console-Ausgabe, die
    Log-DATEI bekommt weiterhin alles.
    """

    def enqueue(self, record):
        try:
            self.queue.put_nowait(record)
        except queue.Full:
            pass


class SafeRotatingFileHandler(RotatingFileHandler):
    """RotatingFileHandler that tolerates transient file locks on Windows."""

    def doRollover(self):
        try:
            super().doRollover()
        except PermissionError:
            # Another process may temporarily hold the log file.
            # Skip this rollover attempt; keep logging to current file.
            if self.stream is None:
                try:
                    self.stream = self._open()
                except Exception:
                    pass
        except OSError as exc:
            if getattr(exc, "winerror", None) == 32:
                if self.stream is None:
                    try:
                        self.stream = self._open()
                    except Exception:
                        pass
                return
            raise


def setup_logging(level=None, console=True, console_level=None):
    """Richte zentrales Logging ein.

    Args:
        level: Log-Level (default: aus BA_LOG_LEVEL env oder INFO)
        console: Auch auf stderr ausgeben (default: True, aber
                 bei MCP-Server auf False setzen da stdout/stderr
                 für das MCP-Protokoll reserviert sind)
        console_level: Stufe NUR für die Console (default: wie `level`). Das Dashboard-Fenster
                 nimmt "WARNING": die Log-Datei bekommt weiter alles, im Fenster stehen nur
                 Warnungen und Fehler. Vorher schoben sich Protokollzeilen in die Frage
                 "Claude jetzt neu starten?" und zeigten bei jedem ersten Start Dutzende
                 Zeilen "Safety-Net ... nachgezogen" (Praxisprobe 1.8, PP14).

    Returns:
        Der konfigurierte Root-Logger für bewerbungs_assistent
    """
    global _initialized

    logger = logging.getLogger("bewerbungs_assistent")

    # Nur einmal initialisieren
    if _initialized:
        return logger

    # Log-Level bestimmen
    log_level_str = level or os.environ.get("BA_LOG_LEVEL", "INFO")
    log_level = getattr(logging, log_level_str.upper(), logging.INFO)
    logger.setLevel(log_level)
    # Logging errors should not spam stderr in production-like runs.
    logging.raiseExceptions = False

    # Format
    fmt = logging.Formatter(
        "%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # Datenverzeichnis ermitteln
    # #1450: derselbe Standard wie die Datenbank. Bis v1.8.13 stand hier ein eigener Rueckfall
    # (%LOCALAPPDATA%\BewerbungsAssistent ohne data, sonst ~/.bewerbungs_assistent mit Unterstrich), und weil
    # er nach BA_DATA_DIR geschrieben wird, folgte ihm die Datenbank: ein Start von Hand unter Linux/macOS
    # arbeitete auf einem Nebenbestand.
    from .datenordner_standard import standard_datenordner
    data_dir = os.environ.get("BA_DATA_DIR") or str(standard_datenordner())
    os.environ["BA_DATA_DIR"] = data_dir

    # Log-Verzeichnis erstellen
    log_dir = os.path.join(data_dir, "logs")
    try:
        os.makedirs(log_dir, exist_ok=True)

        # Rotierende Log-Datei (max 1MB, 1 Backup = max 2MB gesamt)
        log_file = os.path.join(log_dir, "pbp.log")
        fh = SafeRotatingFileHandler(
            log_file,
            maxBytes=1_000_000,
            backupCount=1,
            encoding="utf-8",
        )
        fh.setFormatter(fmt)
        fh.setLevel(log_level)
        logger.addHandler(fh)
    except Exception:
        # Kann nicht in Datei loggen (z.B. Rechte-Problem)
        # Dann halt nur Console
        pass

    # Console-Handler (stderr, nicht stdout!) — via Queue entkoppelt,
    # damit ein blockierender stderr-write nie App-Threads einfriert (#760).
    if console:
        global _queue_listener
        # Stufe der Console: ausdruecklich uebergeben, sonst aus BA_CONSOLE_LEVEL, sonst wie die Datei.
        # Unbekannte Namen fallen auf die Stufe der Datei zurueck (nie stiller als gewollt).
        console_str = console_level or os.environ.get("BA_CONSOLE_LEVEL")
        console_stufe = getattr(logging, str(console_str).upper(), None) if console_str else None
        if not isinstance(console_stufe, int):
            console_stufe = log_level
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(fmt)
        sh.setLevel(console_stufe)
        log_queue = queue.Queue(maxsize=1000)
        qh = DropOnFullQueueHandler(log_queue)
        qh.setLevel(console_stufe)
        logger.addHandler(qh)
        _queue_listener = QueueListener(log_queue, sh, respect_handler_level=True)
        _queue_listener.start()

    _initialized = True
    return logger


def get_log_path():
    """Gibt den Pfad zur Log-Datei zurück."""
    data_dir = os.environ.get("BA_DATA_DIR", "")
    if data_dir:
        return os.path.join(data_dir, "logs", "pbp.log")
    return None
