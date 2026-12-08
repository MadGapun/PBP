"""SQLite Database Layer for Bewerbungs-Assistent.

Handles all data persistence: profiles, jobs, applications, documents.
Synchronous SQLite with WAL mode and check_same_thread=False for
cross-thread access (MCP thread + Dashboard thread).
"""

import sqlite3
from .services import uhr as _uhr
import threading
import json
import os
import sys
import time
import uuid
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import Optional
import logging

logger = logging.getLogger("bewerbungs_assistent.database")

SCHEMA_VERSION = 52

# #723: Wie lange ein Writer auf einen gehaltenen Write-Lock wartet, bevor
# SQLite mit 'database is locked' abbricht. Dashboard (Port 8200) und
# MCP-Server sind zwei Prozesse mit je eigener Connection auf dieselbe
# pbp.db — SQLite erlaubt nur einen Writer. 30s ueberdauert jeden
# legitimen einzelnen Schreibvorgang (auch Bulk-Tools/Auto-Engine-Zyklen),
# bleibt aber weit unter dem 4-Min-Client-Timeout des MCP-Clients. Wird der
# Lock laenger gehalten, ist das ein echter Leak — dann greift die klare
# Fehlermeldung + das rollback_if_stale-Sicherheitsnetz (#708).
BUSY_TIMEOUT_MS = 30000


def _gen_id() -> str:
    """Generate a short unique ID (8 hex chars)."""
    return str(uuid.uuid4())[:8]


def _iso_week_key(date_str: str) -> str | None:
    """Konvertiert YYYY-MM-DD oder YYYY-MM-DD HH:MM:SS in ISO-Wochenschluessel
    'YYYY-Www' (#User-Feedback nach beta.32 — SQLite kann kein %V).

    Beispiel: '2026-04-26' -> '2026-W17' (statt '%W' = 16).
    """
    if not date_str:
        return None
    try:
        from datetime import datetime as _dt
        d = _dt.fromisoformat(date_str.replace(" ", "T")[:19])
        iso = d.isocalendar()
        return f"{iso.year}-W{iso.week:02d}"
    except Exception:
        try:
            from datetime import datetime as _dt
            d = _dt.fromisoformat(date_str[:10])
            iso = d.isocalendar()
            return f"{iso.year}-W{iso.week:02d}"
        except Exception:
            return None


def _group_by_iso_week(rows) -> list[dict]:
    """Gruppiert sqlite3.Row-Liste {dt, status} nach ISO-Woche.
    Liefert das Format das die get_timeline_stats-Aggregation erwartet:
    [{'period': 'YYYY-Www', 'count': N, 'status': str}, ...].
    """
    grouped = {}
    for r in rows:
        period = _iso_week_key(r["dt"])
        if not period:
            continue
        status = r["status"]
        key = (period, status)
        grouped[key] = grouped.get(key, 0) + 1
    return [
        {"period": p, "count": c, "status": s}
        for (p, s), c in sorted(grouped.items())
    ]


def _group_by_iso_week_count(rows) -> list[dict]:
    """Gruppiert sqlite3.Row-Liste {dt} nach ISO-Woche, mit Count.
    Liefert: [{'period': 'YYYY-Www', 'count': N}, ...].
    """
    counts = {}
    for r in rows:
        period = _iso_week_key(r["dt"])
        if not period:
            continue
        counts[period] = counts.get(period, 0) + 1
    return [{"period": p, "count": c} for p, c in sorted(counts.items())]


def get_data_dir() -> Path:
    """Get the data directory, create if needed.

    Priority: BA_DATA_DIR env var > platform default.
    Windows default: %LOCALAPPDATA%/BewerbungsAssistent/data  (v1.5.0+)
    Linux default:   ~/.bewerbungs-assistent

    Notes:
    - Die alte v1.4.x-zu-v1.5-Layout-Migration (Flat → data/) wurde in
      v1.7.0-beta.18 entfernt. Wer noch auf v1.4 ist (sehr unwahrscheinlich,
      v1.5 ist seit > 1 Jahr Standard) muss zuerst v1.6.9 installieren —
      die hat die Move-Logik noch.
    """
    env_dir = os.environ.get("BA_DATA_DIR")
    if env_dir:
        data_dir = Path(env_dir)
        # Warn if BA_DATA_DIR points to parent instead of data/ subdirectory (#380)
        if not (data_dir / "pbp.db").exists() and (data_dir / "data" / "pbp.db").exists():
            logger.warning(
                "BA_DATA_DIR zeigt auf '%s', aber pbp.db liegt in data/ Unterordner. "
                "Korrigiere auf '%s/data'.", data_dir, data_dir
            )
            data_dir = data_dir / "data"
    else:
        # #1450: der Standard steht an einer Stelle (Dashboard-Starter und Logging lesen ihn dort).
        from .datenordner_standard import standard_datenordner
        data_dir = standard_datenordner()
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "dokumente").mkdir(exist_ok=True)
    (data_dir / "export").mkdir(exist_ok=True)
    (data_dir / "logs").mkdir(exist_ok=True)
    return data_dir


def create_backup(db_path: Path, backup_dir: Path, max_backups: int = 5) -> Optional[Path]:
    """Create a timestamped backup of the database.

    Returns the backup path on success, None if the source DB doesn't exist.
    Rotates old backups to keep at most *max_backups*.
    """
    if not db_path.exists():
        return None
    backup_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    # #1098: der Anlass steht im Namen — im selben Ordner liegen jetzt auch
    # taegliche und manuelle Sicherungen (services/sicherung.py).
    backup_path = backup_dir / f"pbp-backup-{timestamp}-vor_update.db"
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(backup_path))
    try:
        src.execute("PRAGMA busy_timeout=5000")
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    logger.info("Backup erstellt: %s", backup_path)
    # Rotate: keep only the newest max_backups — NUR unter den Sicherungen
    # vor einem Update (#1098). Die uebrigen rotiert services/sicherung.
    import re as _re
    _update = _re.compile(
        r"^pbp-backup-\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}(-vor_update)?(-\d+)?\.db$")
    backups = sorted((b for b in backup_dir.glob("pbp-backup-*.db")
                      if _update.match(b.name)),
                     key=lambda p: p.stat().st_mtime)
    while len(backups) > max_backups:
        oldest = backups.pop(0)
        oldest.unlink()
        logger.info("Altes Backup entfernt: %s", oldest)
    return backup_path


def get_db_path() -> Path:
    """Get the SQLite database file path."""
    return get_data_dir() / "pbp.db"


def _entities_aufloesen(wert):
    """HTML-Entities in Textfeldern aufloesen (#965, v1.7.24).

    Belegter Fall: ein Stellentitel aus dem LinkedIn-Import trug
    '&amp;' statt '&'. Das betrifft nicht nur die Anzeige — ein
    Suchbegriff oder MUSS-Keyword mit Und-Zeichen findet den Titel so
    NICHT. Der Fehler wirkt also im Scoring, wo er nicht auffaellt.

    Sitzt bewusst in save_jobs, dem Nadeloehr aller Stellen-Writes:
    dieselbe Lehre wie bei dismiss_job (#913) und add_elwosa_message
    (#924) — eine Regel, die fuer alle Wege gelten soll, gehoert an die
    eine Stelle, durch die alle Wege laufen, nicht in 26 Adapter.
    """
    if not isinstance(wert, str) or "&" not in wert:
        return wert
    import html as _html
    aufgeloest = _html.unescape(wert)
    # Doppelt kodierte Faelle ('&amp;amp;') brauchen einen zweiten Gang.
    if "&" in aufgeloest and aufgeloest != wert:
        aufgeloest = _html.unescape(aufgeloest)
    return aufgeloest


def _gehalt_gesund(s_min, s_max):
    """`salary_min > salary_max` kommt nicht in die Datenbank (#1018).

    Der Riegel sitzt am SPEICHER-Nadeloehr und nicht in der Erkennung,
    weil die Werte auch aus einer Quelle kommen koennen — eine Regel in
    nur einem der beiden Wege verschiebt die Divergenz bloss (#963).

    Im hiesigen Bestand gibt es keine solche Zeile; der Melder hat eine
    gesehen (75 bei 30), deren Herkunft sich nicht mehr rekonstruieren
    liess. Das ist also ein Schutz gegen den Rueckfall und keine
    Reparatur.
    """
    from .services.gehalt_extraktion import gesund
    return gesund(s_min, s_max)


def _stempelt_profil(fn):
    """Markiert eine Schreibmethode, die ins Profil schreibt (#1389).

    Eine gespeicherte Bewertung einer Stelle merkt sich den Stand des Profils
    (`passung.profil_stand`). Der bestand aus Zahl der Kompetenzen, Zahl der
    Stationen und `updated_at` - ein neuer ZEITRAUM einer Kompetenz aendert
    keines davon, die Bewertung galt weiter als aktuell
    (`skill_zeitraum_hinzufuegen`). Jetzt erhoeht jede erfolgreiche
    Schreibmethode ein Zaehlwerk (`profile.stand_nr`); der Registrierungstest
    haelt fest, dass keine Schreibmethode fehlt.
    """
    import functools

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        erg = fn(self, *args, **kwargs)
        ok = erg[0] if isinstance(erg, tuple) and erg else erg
        if ok:
            try:
                self._profil_stempeln()
            except Exception as exc:  # nie das Schreiben selbst kippen
                logger.debug("Profilstand nicht gestempelt: %s", exc)
        return erg
    wrapper._stempelt_profil = True
    return wrapper


class Database:
    """Synchronous SQLite database manager."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or get_db_path()
        # A28 (#900): eine Connection JE THREAD statt einer geteilten.
        # Die alte geteilte Connection (check_same_thread=False, ein
        # Objekt fuer alle Threads) liess Transaktionen zweier Threads
        # verschraenken: execute+commit des einen committete/verwarf
        # halbfertige Arbeit des anderen, und jeder sah die uncommitteten
        # Zwischenstaende der anderen (belegter Fall: #857-Flake).
        # WAL traegt mehrere Connections auf dieselbe Datei; die Registry
        # existiert nur, damit close() alle sauber schliessen kann.
        self._local = threading.local()
        self._conns: list[sqlite3.Connection] = []
        self._conns_lock = threading.Lock()

    def connect(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            # #708/#723: MCP-Server und Dashboard sind zwei Prozesse mit je
            # eigener Connection (zwei Writer). Ohne busy_timeout scheitert ein
            # Write SOFORT mit 'database is locked', sobald der andere gerade
            # schreibt — mit Timeout wird bis BUSY_TIMEOUT_MS gewartet.
            # Seit A28 gilt dasselbe auch fuer die Threads EINES Prozesses.
            conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
            self._local.conn = conn
            with self._conns_lock:
                self._conns.append(conn)
        return conn

    def offene_transaktion(self) -> bool:
        """Haelt die Connection DIESES Threads gerade eine Transaktion offen?

        Legt keine Connection an. Die Werkzeug-Huelle (#1144) fragt das vor
        dem Aufruf, damit sie nur zuruecknimmt, was der Aufruf selbst offen
        liess — nicht die Transaktion eines Aufrufers.
        """
        conn = getattr(self._local, "conn", None)
        return bool(conn is not None and conn.in_transaction)

    def rollback_if_stale(self, context: str = "") -> bool:
        """#708: Sicherheitsnetz gegen geleakte Transaktionen.

        Wird an Ausfuehrungs-Grenzen gerufen (Tool-Middleware, Auto-Engine-
        Zyklus). Eine dort noch offene implizite Transaktion ist IMMER ein
        Leak (z.B. Tool via Timeout mitten im Write abgebrochen) und wuerde
        den Write-Lock dauerhaft halten — alle anderen Writer scheitern dann
        bis zum Prozess-Neustart.

        A28 (#900): wirkt nur auf die Connection des AUFRUFENDEN Threads —
        vorher rollte die geteilte Connection auch fremde, noch laufende
        Writes anderer Threads zurueck.

        #1144: das heisst, der Aufruf muss im Thread des Werkzeugs
        stattfinden. Die Middleware ruft ihn im Event-Loop-Thread; ein
        synchrones Werkzeug laeuft aber in einem Worker-Thread mit eigener
        Connection, und seine offene Transaktion blieb liegen (ein anderer
        Schreiber scheiterte mit "database is locked", und der naechste
        Commit dieses Workers schrieb die halbe Arbeit fest). Darum ruft
        `tools/__init__._mit_aufraeumen` ihn jetzt im Worker selbst.
        """
        conn = getattr(self._local, "conn", None)
        if conn is not None and conn.in_transaction:
            try:
                conn.rollback()
                logger.warning(
                    "Offene Transaktion nach %s zurueckgerollt (#708) — "
                    "ein Write wurde vermutlich abgebrochen.", context or "Lauf"
                )
                return True
            except Exception as exc:
                logger.error("Rollback-Sicherheitsnetz fehlgeschlagen: %s", exc)
        return False

    def wal_checkpoint(self, truncate: bool = False) -> dict:
        """v1.7.12 (#768, A27): WAL-Checkpoint explizit anstossen.

        Belegter Vorfall 23.07.: MCP-Server und Dashboard hielten die DB
        von zwei Seiten offen — die Hauptdatei blieb 29 Stunden
        unveraendert, waehrend 3,9 MB Schreibvorgaenge in der WAL
        steckten. SQLite checkpointet nur, wenn kein anderer Prozess
        liest; ohne expliziten Anstoss passierte das NIE. Bei einem
        harten Kill waeren Stunden Arbeit in der Schwebe gewesen.

        PASSIVE blockiert nie (kopiert, was moeglich ist); TRUNCATE beim
        Beenden setzt die WAL auf 0 zurueck. Rueckgabe meldet ehrlich,
        ob der Checkpoint durchkam — `blockiert=True` ist das Signal
        "ein zweiter Prozess haelt die DB offen".
        """
        modus = "TRUNCATE" if truncate else "PASSIVE"
        try:
            row = self.connect().execute(
                f"PRAGMA wal_checkpoint({modus})").fetchone()
            # (busy, log_frames, checkpointed_frames)
            busy, log_frames, ok_frames = (row[0], row[1], row[2]) \
                if row else (1, -1, -1)
            return {"modus": modus, "blockiert": bool(busy),
                    "wal_frames": log_frames,
                    "uebertragen": ok_frames}
        except Exception as exc:
            return {"modus": modus, "fehler": str(exc)}

    def wal_groesse_bytes(self) -> int:
        """Aktuelle Groesse der WAL-Datei (0 wenn keine existiert)."""
        try:
            wal = Path(str(self.db_path) + "-wal")
            return wal.stat().st_size if wal.exists() else 0
        except OSError:
            return 0

    def close(self):
        # A28 (#900): alle registrierten Thread-Connections schliessen.
        # Der Vertrag bleibt wie bei A22/#759: erst pbp-Threads joinen,
        # DANN close() — eine von einem noch laufenden Thread benutzte
        # Connection zu schliessen bleibt ein Use-after-close.
        with self._conns_lock:
            conns, self._conns = list(self._conns), []
        self._local = threading.local()
        if not conns:
            return
        # #768: beim sauberen Beenden die WAL zurueckschreiben — sonst
        # haengt der letzte Arbeitstag in der Sidecar-Datei. Bewusst auf
        # einer BESTEHENDEN Connection, nicht via connect() — das wuerde
        # eine frische Connection in der geleerten Registry anlegen.
        try:
            conns[0].execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except Exception:
            pass
        for conn in conns:
            try:
                conn.close()
            except Exception:
                pass

    def initialize(self):
        """Create all tables if they don't exist."""
        _t_start = time.perf_counter()  # #1393: Dauer im Log
        # #1097: eine DSGVO-Loeschung, die im laufenden Betrieb nicht alles
        # entfernen konnte (Datei von einem zweiten Prozess gesperrt), hat
        # eine Vormerkung hinterlassen. Der Rest geht JETZT, bevor die
        # Datenbank geoeffnet wird — danach waere sie wieder gesperrt.
        if not self._conns:
            try:
                from .services.datenordner import vorgemerkte_loeschung_ausfuehren
                vorgemerkte_loeschung_ausfuehren(self.db_path.parent)
            except Exception as exc:  # pragma: no cover
                logger.warning("Vorgemerkte Loeschung nicht ausgefuehrt: %s", exc)
            # #1098: eine vorgemerkte Sicherung — ebenfalls BEVOR die
            # Datenbank geoeffnet wird. Nach einer DSGVO-Loeschung gibt es
            # die Vormerkung nicht mehr (der ganze Ordner ist weg).
            try:
                from .services.sicherung import vorgemerkt_einspielen
                vorgemerkt_einspielen(self.db_path)
            except Exception as exc:  # pragma: no cover
                logger.warning("Vorgemerkte Sicherung nicht eingespielt: %s", exc)
        conn = self.connect()
        conn.executescript(SCHEMA_SQL)
        # Check schema version
        cur = conn.execute("SELECT value FROM settings WHERE key='schema_version'")
        row = cur.fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),)
            )
            # Pre-populate standard dismiss reasons for fresh databases (#108)
            _standard_reasons = [
                "zu_weit_entfernt", "gehalt_zu_niedrig", "falsches_fachgebiet",
                "zu_junior", "zu_senior", "unpassendes_arbeitsmodell",
                "firma_uninteressant", "zeitarbeit", "befristet", "sonstiges",
            ]
            for label in _standard_reasons:
                try:
                    conn.execute(
                        "INSERT INTO dismiss_reasons (label, is_custom, profile_id, created_at) VALUES (?, 0, '', ?)",
                        (label, _now())
                    )
                except Exception:
                    pass
            # Pre-populate scoring defaults for fresh databases (#169)
            _scoring_defaults = [
                ("stellentyp", "freelance", 3, 0),
                ("stellentyp", "festanstellung", 0, 0),
                ("stellentyp", "zeitarbeit", -5, 0),
                ("stellentyp", "befristet", -2, 0),
                ("stellentyp", "praktikum", -8, 1),
                ("stellentyp", "werkstudent", -8, 1),
                ("remote", "remote", 2, 0),
                ("remote", "hybrid", 1, 0),
                ("remote", "vor_ort", -2, 0),
                ("remote", "unbekannt", 0, 0),
                ("entfernung_fest", "30", 0, 0),
                ("entfernung_fest", "50", -2, 0),
                ("entfernung_fest", "80", -5, 0),
                ("entfernung_fest", "999", -8, 0),
                ("entfernung_freelance", "100", 0, 0),
                ("entfernung_freelance", "200", 0, 0),
                ("entfernung_freelance", "999", -1, 0),
                ("gehalt", "pro_10_prozent", 1, 0),
                ("schwellenwert", "auto_ignore", 0, 0),
                # v1.7.62 (#1008 Befund 3): der Hochschulabschluss-Regler
                # (#698) ist hier BEWUSST nicht mehr enthalten. Die
                # Pruefung dahinter wurde in v1.7.35 (#972) ersatzlos
                # entfernt; ein Default, der einen abgeschafften
                # Mechanismus steuert, ist keine Einstellung, sondern
                # eine Behauptung — und er stand in JEDER frischen
                # Datenbank.
                # #910: Entfernung-Gehalt-Kompensation, 0 = aus.
                # Spanne in EUR/Jahr ueber min_gehalt, ab der der
                # Entfernungs-Malus vollstaendig kompensiert ist.
                ("entfernung_gehalt_kompensation", "spanne", 0, 0),
            ]
            for dim, sub, val, ign in _scoring_defaults:
                try:
                    conn.execute(
                        "INSERT OR IGNORE INTO scoring_config "
                        "(profile_id, dimension, sub_key, value, ignore_flag, created_at) "
                        "VALUES ('', ?, ?, ?, ?, ?)",
                        (dim, sub, val, ign, _now())
                    )
                except Exception:
                    pass
            conn.commit()
        else:
            current = int(row["value"])
            if current < SCHEMA_VERSION:
                # #705: Pflicht-Backup VOR dem ersten Migrationsschritt.
                # Schlaegt es fehl, wird die Migration HART abgebrochen statt
                # ohne Sicherheitsnetz zu migrieren — ein fehlgeschlagenes
                # Update ist reparierbar, ein Datenverlust ohne Backup nicht.
                backup_dir = self.db_path.parent / "backups"
                try:
                    backup_path = create_backup(self.db_path, backup_dir)
                except Exception as exc:
                    raise RuntimeError(
                        f"Pre-Migration-Backup fehlgeschlagen ({exc}) — "
                        f"Migration abgebrochen, um Datenverlust zu vermeiden. "
                        f"Bitte Speicherplatz/Schreibrechte unter {backup_dir} "
                        f"prüfen und PBP neu starten."
                    ) from exc
                # Die DB existiert hier garantiert (schema_version wurde gerade
                # gelesen) — also MUSS ein gueltiges Backup entstanden sein.
                if (not backup_path or not backup_path.exists()
                        or backup_path.stat().st_size < 1024):
                    raise RuntimeError(
                        f"Pre-Migration-Backup wurde nicht gültig geschrieben "
                        f"(Pfad: {backup_path}) — Migration abgebrochen, um "
                        f"Datenverlust zu vermeiden."
                    )
                self._migrate(current, SCHEMA_VERSION)
        # Safety net: ensure is_pinned column exists (may be missing if a prior
        # v10 migration only added profile-scoped tables but not this column).
        try:
            conn.execute("SELECT is_pinned FROM jobs LIMIT 1")
        except Exception:
            try:
                conn.execute("ALTER TABLE jobs ADD COLUMN is_pinned INTEGER DEFAULT 0")
                conn.execute(
                    "UPDATE jobs SET is_pinned=1, score=0 WHERE source='manuell' AND score=99"
                )
                conn.commit()
            except Exception:
                pass

        # v1.7.3 (#738, Fund des Schema-Parity-Tests): Safety net fuer
        # applications.is_imported. Das v1.6.x-SCHEMA_SQL enthielt die Spalte
        # NICHT (#737-Fehlerklasse) — eine v1.6.x-NEUinstallation startet
        # daher mit schema_version >= 22 OHNE die Spalte, die v22-Migration
        # laeuft beim Upgrade nie mehr, und /api/stats/extended crasht mit
        # HTTP 500 (COALESCE(a.is_imported, 0)). Der #737-Hotfix (v1.7.1)
        # deckte nur Neuinstallationen ab; hier idempotent fuer Upgrader
        # nachziehen.
        try:
            conn.execute("SELECT is_imported FROM applications LIMIT 1")
        except Exception:
            try:
                conn.execute(
                    "ALTER TABLE applications ADD COLUMN is_imported INTEGER DEFAULT 0"
                )
                conn.commit()
                logger.info(
                    "Safety-Net: applications.is_imported nachgezogen "
                    "(v1.6.x-Fresh-Install-Upgrade, #737/#738)"
                )
            except Exception:
                pass

        # v1.7.11 (#790, C31): Titel-Ausnahmen fuer Firmen-Blocks.
        # Ohne Schema-Bump als Safety-Net — die Spalte ist optional und
        # aendert das Verhalten bestehender Eintraege nicht.
        # v1.7.12 (#828, C33): dazu is_active/updated_at/grund_vorher —
        # Eintraege sind damit aenderbar und deaktivierbar, statt nur
        # loeschbar. DEFAULT 1 gilt in SQLite auch fuer Bestandszeilen.
        try:
            _bl_cols = {r["name"] for r in conn.execute(
                "PRAGMA table_info(blacklist)").fetchall()}
            if _bl_cols and "ausser_wenn_titel_enthaelt" not in _bl_cols:
                conn.execute("ALTER TABLE blacklist "
                             "ADD COLUMN ausser_wenn_titel_enthaelt TEXT")
                conn.commit()
                logger.info("Safety-Net: blacklist.ausser_wenn_titel_enthaelt "
                            "nachgezogen (#790)")
            for _neu, _ddl in (
                ("is_active", "is_active INTEGER DEFAULT 1"),
                ("updated_at", "updated_at TEXT"),
                ("grund_vorher", "grund_vorher TEXT"),
            ):
                if _bl_cols and _neu not in _bl_cols:
                    conn.execute(f"ALTER TABLE blacklist ADD COLUMN {_ddl}")
                    conn.commit()
                    logger.info("Safety-Net: blacklist.%s nachgezogen (#828)",
                                _neu)
            # v1.7.51 (#995, B44): was die QUELLE geliefert hat, vor
            # dem adaptereigenen Keyword-Filter. Ohne diese Zahl sehen
            # "liefert nichts" und "liefert nichts Passendes" gleich aus
            # — und beide fuehren zur Abschaltung. Additive Spalte,
            # deshalb Safety-Net statt Schema-Bump.
            try:
                _sh_cols = {r[1] for r in conn.execute(
                    "PRAGMA table_info(scraper_health)").fetchall()}
                if _sh_cols and "last_seen_count" not in _sh_cols:
                    conn.execute("ALTER TABLE scraper_health "
                                 "ADD COLUMN last_seen_count INTEGER")
                    conn.commit()
                    logger.info("Safety-Net: scraper_health.last_seen_count "
                                "nachgezogen (#995)")
            except Exception:
                pass

            # v1.7.61 (#1007, G36): das Analyse-Ergebnis haengt an der
            # STELLE, nicht am Gespraech. Bis hierher entstand der
            # Verdict bei jedem `fit_analyse`-Aufruf neu und verschwand
            # mit der Antwort — deshalb konnte die Trefferliste ihn nicht
            # zeigen, und eine Claude-Detailanalyse war ein Chat-Verlauf
            # statt ein Befund. Der teuerste Arbeitsschritt war der
            # fluechtigste.
            #
            # `analyse_grundlage` ist Pflicht und nicht Zierde: ein
            # maschinelles Urteil und ein gelesenes Urteil sind nicht
            # dasselbe und duerfen in der Liste nicht gleich aussehen.
            # Additive Spalten, deshalb Safety-Net statt Schema-Bump —
            # die beiden Linien stehen auf v48 und v52 (Muster #784).
            try:
                _job_cols = {r[1] for r in conn.execute(
                    "PRAGMA table_info(jobs)").fetchall()}
                for _sp, _typ in (("analyse_urteil", "TEXT"),
                                  ("analyse_begruendung", "TEXT"),
                                  ("analyse_grundlage", "TEXT"),
                                  ("analyse_am", "TEXT"),
                                  ("analyse_profil_stand", "TEXT"),
                                  # v1.7.71 (#948, G42): der Score ZUM
                                  # ZEITPUNKT der Analyse, und die
                                  # Sichtung als eigene Groesse. Warum
                                  # getrennt: siehe services/passung.py.
                                  ("analyse_score", "REAL"),
                                  ("gesichtet_am", "TEXT"),
                                  ("gesichtet_score", "REAL"),
                                  # v1.7.112 (#1051): worauf Urteil
                                  # und Sichtung beruhen (Profil,
                                  # Anzeigentext, Suchkriterien). Der
                                  # Score taugte dafuer nicht: er
                                  # entsteht auf mehreren Wegen.
                                  ("analyse_stand", "TEXT"),
                                  ("gesichtet_stand", "TEXT"),
                                  # v1.7.74 (#892, C64): der Score beim
                                  # ERSTEN Speichern. Er wird danach nie
                                  # wieder ueberschrieben — ohne ihn
                                  # laesst sich nicht messen, wie stark
                                  # eine nachgeladene Beschreibung den
                                  # Wert hebt, und die Schwellen-
                                  # Empfehlung raet.
                                  ("initial_score", "REAL"),
                                  ("initial_score_rekonstruiert", "INTEGER"),
                                  # v1.7.82 (#1026, C72): woher der
                                  # Gehaltswert stammt. Leer heisst
                                  # "automatisch erkannt", "mensch"
                                  # heisst von Hand gesetzt — und ein
                                  # solcher Wert ueberlebt jeden
                                  # automatischen Lauf. Ohne die Spalte
                                  # gaebe es keinen Weg, eine falsch
                                  # erkannte Angabe dauerhaft zu
                                  # korrigieren: der Extraktor liest
                                  # denselben Text beim naechsten Mal
                                  # wieder gleich.
                                  ("salary_quelle", "TEXT"),
                                  # v1.7.84 (#1023): der UMFANG als
                                  # eigene Dimension. Bis hierher
                                  # musste `employment_type` beides
                                  # ausdruecken, und "Festanstellung in
                                  # Teilzeit" ging dabei verloren — am
                                  # Bestand gemessen trugen 0 von 1.282
                                  # Stellen `teilzeit`. `befristet` ist
                                  # ein Kennzeichen am Vertrag, keine
                                  # Anstellungsform.
                                  ("arbeitsumfang", "TEXT"),
                                  ("befristet", "INTEGER"),
                                  # v1.7.94 (#950 AK 3/4): echte
                                  # Fahrstrecke und Fahrzeit, sobald ein
                                  # Routing-Schluessel eingerichtet ist.
                                  # `distance_km` bleibt die Luftlinie.
                                  ("fahrstrecke_km", "REAL"),
                                  ("fahrzeit_min", "REAL"),
                                  ("route_quelle", "TEXT"),
                                  # v1.7.126 (#1077): `mensch`, wenn die
                                  # Entfernung von Hand gesetzt wurde —
                                  # dann ueberschreibt sie kein Suchlauf.
                                  ("entfernung_quelle", "TEXT"),
                                  # v1.7.140 (#954): wann Entfernung und
                                  # Score erhoben wurden, und worauf der
                                  # Score beruht (Anzeigentext +
                                  # Suchkriterien, services/wahrheit.py).
                                  ("entfernung_am", "TEXT"),
                                  ("score_am", "TEXT"),
                                  ("score_stand", "TEXT"),
                                  # #1250: wann der MENSCH die Stelle
                                  # zurueckgeholt hat. Danach sortiert
                                  # keine Automatik sie wieder aus
                                  # (services/aussortier_schutz.py).
                                  ("zurueckgeholt_am", "TEXT"),
                                  # #1299: `mensch`, wenn Anstellungsform,
                                  # Umfang oder Remote-Stufe von Hand
                                  # gesetzt wurden — dann ueberschreibt
                                  # sie kein Suchlauf und kein
                                  # Nachzieh-Lauf (Muster von
                                  # `entfernung_quelle`, #1077).
                                  ("art_quelle", "TEXT"),
                                  ("umfang_quelle", "TEXT"),
                                  ("remote_quelle", "TEXT")):
                    if _job_cols and _sp not in _job_cols:
                        conn.execute(
                            f"ALTER TABLE jobs ADD COLUMN {_sp} {_typ}")
                        conn.commit()
                        logger.info("Safety-Net: jobs.%s nachgezogen (#1007)",
                                    _sp)
                # v1.7.74 (#892 AK 2): der Altbestand bekommt den
                # AKTUELLEN Score als Erst-Score — und zwar
                # ausdruecklich als REKONSTRUIERT markiert. Ein
                # rekonstruierter Wert, der wie ein gemessener aussieht,
                # waere #987; eine leere Spalte waere eine Empfehlung
                # ohne jede Grundlage. Idempotent ueber die
                # NULL-Bedingung: ein zweiter Lauf findet nichts mehr.
                conn.execute(
                    "UPDATE jobs SET initial_score=COALESCE(score, 0), "
                    "initial_score_rekonstruiert=1 "
                    "WHERE initial_score IS NULL")
                conn.commit()
            except Exception:
                pass

            # v1.7.41 (#992, C52): Protokoll der geblockten Stellen.
            # Ein Filter, dessen Wirkung niemand sehen kann, laesst sich
            # nicht ueberpruefen — man weiss nicht, ob er richtig
            # arbeitet, und merkt nicht, wenn seine Begruendung veraltet.
            # Additive Tabelle, deshalb Safety-Net statt Schema-Bump
            # (Muster #784/#913).
            conn.execute("""
                CREATE TABLE IF NOT EXISTS blacklist_blocks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    profile_id TEXT DEFAULT '',
                    titel TEXT,
                    firma TEXT,
                    url TEXT,
                    quelle TEXT,
                    typ TEXT,
                    eintrag_wert TEXT,
                    eintrag_id INTEGER,
                    grund TEXT,
                    kontext TEXT,
                    blockiert_am TEXT
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_bl_blocks_profil "
                         "ON blacklist_blocks(profile_id, blockiert_am)")
            conn.commit()

            # v1.7.94 (#950 AK 4): Routen je Ortspaar zwischenspeichern.
            # Die Stellenorte wiederholen sich stark; ohne Zwischenspeicher
            # kostete jeder Suchlauf das Tageskontingent des Dienstes.
            # Additive Tabelle, Safety-Net statt Schema-Bump (#992-Muster).
            conn.execute("""
                CREATE TABLE IF NOT EXISTS routen_cache (
                    start_lat REAL NOT NULL,
                    start_lon REAL NOT NULL,
                    ziel_lat REAL NOT NULL,
                    ziel_lon REAL NOT NULL,
                    km REAL,
                    minuten REAL,
                    anbieter TEXT,
                    abgerufen_am TEXT,
                    PRIMARY KEY (start_lat, start_lon, ziel_lat, ziel_lon)
                )
            """)
            conn.commit()

            # #1037: Schluessel und Nutzung sind getrennt. Wer vorher einen
            # Schluessel hatte, fuer den rechnete PBP schon mit der
            # Fahrstrecke — der Haken wird fuer ihn einmal gesetzt, statt
            # seine Scores still zu verschieben; ein Hinweis sagt es.
            try:
                from .services import routing as _routing_uebernahme
                _routing_uebernahme.uebernahme(self)
            except Exception as exc:  # pragma: no cover
                logger.debug("Routing-Uebernahme (#1037): %s", exc)

            # #1090 AK 6: aufgeloeste Orte dauerhaft. Vorher lebte der
            # Zwischenspeicher nur im Arbeitsspeicher, und nach jedem
            # Neustart fragte PBP den Dienst fuer jeden Ort wieder, mit
            # einer Anfrage je Sekunde. `status` ist 'gefunden' oder
            # 'nicht_gefunden' — ein AUSFALL des Dienstes steht hier nie,
            # er ist kein Befund ueber den Ort (#950, #811).
            conn.execute("""
                CREATE TABLE IF NOT EXISTS geo_cache (
                    ort_key TEXT PRIMARY KEY,
                    lat REAL,
                    lon REAL,
                    status TEXT NOT NULL,
                    abgerufen_am TEXT
                )
            """)
            conn.commit()
            # #1235: der Stand der Zeile (vor der Mehrdeutigkeits-Pruefung: NULL, wird neu gefragt) und die
            # Kandidaten eines Ortes, den der Dienst mehrfach kennt. Additiv, ohne Schema-Bump.
            _geo_spalten = {r[1] for r in conn.execute("PRAGMA table_info(geo_cache)").fetchall()}
            for _sp, _typ in (("stand", "INTEGER"), ("kandidaten", "TEXT")):
                if _sp not in _geo_spalten:
                    conn.execute(f"ALTER TABLE geo_cache ADD COLUMN {_sp} {_typ}")
                    conn.commit()
                    logger.info("Safety-Net: geo_cache.%s nachgezogen (#1235)", _sp)
            try:
                from .services import geocoding_service as _geo
                _geo.speicher_setzen(self)
            except Exception as exc:  # pragma: no cover
                logger.debug("Geo-Speicher nicht angebunden: %s", exc)

            # #1110: ein abgelehnter Kontaktvorschlag hinterlaesst eine
            # Spur, damit er beim naechsten Lauf nicht wiederkommt — als
            # Hash, nicht als Name oder Mail: die Daten, die der Mensch
            # gerade verworfen hat, sollen nicht liegen bleiben.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS kontakt_vorschlag_abgelehnt (
                    profile_id TEXT,
                    schluessel TEXT NOT NULL,
                    created_at TEXT,
                    PRIMARY KEY (profile_id, schluessel)
                )
            """)
            conn.commit()

            # #792: ein Eintrag je Lernlauf — was ausgewertet wurde, was
            # herauskam und warum nichts kam.
            from .services import lernprotokoll as _lernprotokoll
            _lernprotokoll.tabelle_anlegen(conn)
            conn.commit()

            # #1307: eigene Filter als Ansicht oder Regel. Additive Tabelle,
            # Safety-Net statt Schema-Bump (Muster #992); Loeschbereich
            # "einstellungen" (services/loeschbereiche.py, Guard #1025).
            from .services import gespeicherte_filter as _gespeicherte_filter
            _gespeicherte_filter.tabelle_anlegen(conn)

            # #1316: eigene Notizen an Stellen, getrennt vom Anzeigentext.
            # Additive Tabelle, Safety-Net statt Schema-Bump; Loeschbereich
            # "stellen" (services/loeschbereiche.py, Guard #1025).
            from .services import stellen_notizen as _stellen_notizen
            _stellen_notizen.tabelle_anlegen(conn)

            # #1125: die gepflegte Weiterverbreiter-Liste. Additive Tabelle, Safety-Net statt Schema-Bump;
            # Loeschbereich "einstellungen" (services/loeschbereiche.py, Guard #1025).
            from .services import weiterverbreiter as _weiterverbreiter
            _weiterverbreiter.tabelle_anlegen(conn)

            # v1.7.96 (#811): welche Firma nutzt welches Bewerbermanagement-
            # System — geprueft und gespeichert, damit nicht jeder Suchlauf
            # neu raet. Additive Tabelle, Safety-Net statt Schema-Bump.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS ats_firmen (
                    profile_id TEXT NOT NULL,
                    system TEXT NOT NULL,
                    slug TEXT NOT NULL,
                    firma TEXT,
                    quelle TEXT,
                    befund TEXT,
                    stellen INTEGER,
                    geprueft_am TEXT,
                    PRIMARY KEY (profile_id, system, slug)
                )
            """)
            conn.commit()

            # v1.7.88 (#884, D24): Referenzen an Kontakten. Additive
            # Tabelle, deshalb Safety-Net statt Schema-Bump (Muster
            # #784/#913/#992). Eigene Tabelle statt `contact_links`: eine
            # Referenz ist meist GLOBAL (kein Ziel) und traegt Art und
            # Zeitraum — beides hat `contact_links` nicht.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS contact_references (
                    id TEXT PRIMARY KEY,
                    profile_id TEXT NOT NULL DEFAULT '',
                    contact_id TEXT NOT NULL
                        REFERENCES contacts(id) ON DELETE CASCADE,
                    reference_type TEXT NOT NULL,
                    period_text TEXT,
                    note TEXT,
                    application_id TEXT,
                    project_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_contact_refs_profil "
                         "ON contact_references(profile_id, reference_type)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_contact_refs_kontakt "
                         "ON contact_references(contact_id)")
            conn.commit()

            # v1.7.12 (#824, D31): Reflexion optional an den konkreten
            # Termin binden — Erstgespraech laeuft anders als Endrunde,
            # und die Auswertung soll das unterscheiden koennen.
            _ir_cols = {r["name"] for r in conn.execute(
                "PRAGMA table_info(interview_reflections)").fetchall()}
            if _ir_cols and "meeting_id" not in _ir_cols:
                conn.execute("ALTER TABLE interview_reflections "
                             "ADD COLUMN meeting_id TEXT DEFAULT ''")
                conn.commit()
                logger.info("Safety-Net: interview_reflections.meeting_id "
                            "nachgezogen (#824)")
            # v1.7.12 (#823, F37): Elwosa-Linien koennen verlinken —
            # dezenter Verweis unter der Linie, extern oder pbp://-Deeplink.
            _em_cols = {r["name"] for r in conn.execute(
                "PRAGMA table_info(elwosa_messages)").fetchall()}
            for _neu in ("link_url", "link_label"):
                if _em_cols and _neu not in _em_cols:
                    conn.execute(f"ALTER TABLE elwosa_messages "
                                 f"ADD COLUMN {_neu} TEXT DEFAULT ''")
                    conn.commit()
                    logger.info("Safety-Net: elwosa_messages.%s "
                                "nachgezogen (#823)", _neu)
            # v1.7.12 (#815, D35): tasks.application_id NOT NULL loesen —
            # Aufgaben ohne Bewerbungsbezug. Gewachsene DBs tragen das
            # NOT NULL aus v45; der Umbau laeuft ueber writable_schema +
            # PRAGMA schema_version (NIE db.close() — CI-Segfault-Lehre
            # aus #796: Hintergrund-Threads teilen die Connection).
            _t_info = {r["name"]: r["notnull"] for r in conn.execute(
                "PRAGMA table_info(tasks)").fetchall()}
            if _t_info.get("application_id") == 1:
                ddl_row = conn.execute(
                    "SELECT sql FROM sqlite_master WHERE type='table' "
                    "AND name='tasks'").fetchone()
                if ddl_row and "application_id TEXT NOT NULL" in ddl_row["sql"]:
                    conn.execute("PRAGMA writable_schema=ON")
                    conn.execute(
                        "UPDATE sqlite_master SET sql=? WHERE type='table' "
                        "AND name='tasks'",
                        (ddl_row["sql"].replace(
                            "application_id TEXT NOT NULL",
                            "application_id TEXT"),))
                    conn.execute("PRAGMA writable_schema=OFF")
                    _sv = conn.execute("PRAGMA schema_version").fetchone()[0]
                    conn.execute(f"PRAGMA schema_version={_sv + 1}")
                    conn.commit()
                    logger.info("Safety-Net: tasks.application_id ist jetzt "
                                "nullable (#815)")
        except Exception as e:
            logger.warning("Blacklist-Ausnahme-Spalte (#790): %s", e)

        # v1.7.17 (#917): scoring_config heilen — drei Altlasten:
        # (0) set_by_user-Spalte: kennzeichnet explizite Nutzer-Regler,
        #     die _auto_adjust_scoring nicht mehr anfassen darf (belegt:
        #     Automatik kehrte eine Nutzerkorrektur im selben Durchgang
        #     kommentarlos wieder um, Zaehler 71 >= Schwelle 5).
        # (1) Fehl-adressierte Entfernungs-Lern-Zeilen: '50km' landete via
        #     Ziffern-Extraktion im Bracket 50 (= Stellen BIS 50 km) und
        #     bestrafte NAHE Stellen mit bis zu -10, waehrend 600 km nur
        #     -8 bekam. Der gelernte Malus wandert in die Stufe 999
        #     (jenseits aller normalen Grenzen), tiefer gewinnt.
        # (2) Dubletten aus dem INSERT-OR-REPLACE-Fehler (#917/A):
        #     profilspezifische Zeile gewinnt, die ''-Zeile faellt weg.
        try:
            _sc_cols = {r["name"] for r in conn.execute(
                "PRAGMA table_info(scoring_config)").fetchall()}
            if _sc_cols and "set_by_user" not in _sc_cols:
                conn.execute("ALTER TABLE scoring_config "
                             "ADD COLUMN set_by_user INTEGER DEFAULT 0")
                conn.commit()
                logger.info("Safety-Net: scoring_config.set_by_user "
                            "nachgezogen (#917)")
            if _sc_cols:
                _km_rows = conn.execute(
                    "SELECT id, profile_id, value FROM scoring_config "
                    "WHERE dimension='entfernung_fest' "
                    "AND sub_key LIKE '%km'").fetchall()
                for _r in _km_rows:
                    _ziel = conn.execute(
                        "SELECT id, value FROM scoring_config "
                        "WHERE dimension='entfernung_fest' AND sub_key='999' "
                        "AND (profile_id=? OR profile_id='') "
                        "ORDER BY CASE WHEN profile_id=? THEN 0 ELSE 1 END "
                        "LIMIT 1",
                        (_r["profile_id"], _r["profile_id"])).fetchone()
                    if _ziel is None:
                        conn.execute(
                            "INSERT INTO scoring_config (profile_id, "
                            "dimension, sub_key, value, ignore_flag, "
                            "created_at) VALUES (?, 'entfernung_fest', "
                            "'999', ?, 0, ?)",
                            (_r["profile_id"], _r["value"], _now()))
                    elif _r["value"] < _ziel["value"]:
                        conn.execute(
                            "UPDATE scoring_config SET value=? WHERE id=?",
                            (_r["value"], _ziel["id"]))
                    conn.execute("DELETE FROM scoring_config WHERE id=?",
                                 (_r["id"],))
                if _km_rows:
                    conn.commit()
                    logger.info(
                        "Safety-Net #917: %d Entfernungs-Lern-Zeile(n) "
                        "('...km') in Stufe 999 ueberfuehrt — der Malus "
                        "traf vorher Stellen BIS 50 km", len(_km_rows))
                _n_dub = conn.execute(
                    "DELETE FROM scoring_config WHERE profile_id='' "
                    "AND EXISTS (SELECT 1 FROM scoring_config s2 "
                    "WHERE s2.dimension=scoring_config.dimension "
                    "AND s2.sub_key=scoring_config.sub_key "
                    "AND s2.profile_id<>'')").rowcount
                if _n_dub:
                    conn.commit()
                    logger.info("Safety-Net #917: %d Scoring-Dublette(n) "
                                "zusammengefuehrt (profilspezifische "
                                "Zeile gewinnt)", _n_dub)
                # (3) #908: ignore_flags der ALTEN Automatik zuruecknehmen.
                #     _auto_adjust_scoring setzte fuer genau diese drei
                #     sub_keys ab 5 Nennungen ignore_flag=1 — der Nutzer
                #     wollte abgewertet, nicht ausgeblendet, und konnte
                #     es wegen #917/A nicht einmal zuruecknehmen. Nur
                #     Zeilen OHNE set_by_user (Nutzer-Zeilen bleiben);
                #     wer das Ausblenden doch will, setzt es jetzt
                #     wirksam ueber scoring_konfigurieren.
                _n_ign = conn.execute(
                    "UPDATE scoring_config SET ignore_flag=0 "
                    "WHERE dimension='stellentyp' "
                    "AND sub_key IN ('zeitarbeit','befristet','praktikum') "
                    "AND ignore_flag=1 "
                    "AND COALESCE(set_by_user,0)=0").rowcount
                if _n_ign:
                    conn.commit()
                    logger.info(
                        "Safety-Net #908: %d automatisch gesetzte(s) "
                        "Ignorieren-Flag(s) zurueckgenommen — Malus "
                        "bleibt, Stellenart ist wieder sichtbar", _n_ign)
        except Exception as e:
            logger.warning("Scoring-Config-Safety-Net (#917): %s", e)

        # #1389: Zaehlwerk fuer den Profilstand (additiv, kein Schema-Bump)
        try:
            conn.execute("SELECT stand_nr FROM profile LIMIT 1")
        except Exception:
            try:
                conn.execute("ALTER TABLE profile ADD COLUMN stand_nr INTEGER DEFAULT 0")
                conn.commit()
                logger.info("Safety-Net: profile.stand_nr nachgezogen (#1389)")
            except Exception:
                pass

        # #1382: Unterlagen, die nur als Pfad an der Bewerbung stehen
        # (cv_path/cover_letter_path), als Dokument der Bewerbung nachziehen.
        # Additiv und idempotent; kein Schema-Bump. Nur EINMAL: wer ein so
        # angelegtes Dokument spaeter loescht, soll es nicht beim naechsten
        # Start zurueckbekommen (die Pfade stehen ja weiter an der Bewerbung).
        # Neue Unterlagen kommen ueber bewerbung_bearbeiten. Der Vermerk steht
        # in `settings` und endet auf `_nachgezogen`: ein Vermerk des Programms
        # (loeschbereiche._VORGABEN), keine Einstellung des Menschen - eine
        # frische Installation zaehlt ihn nicht als Daten (#1170 U9).
        try:
            if not self.get_setting("unterlagen_1382_nachgezogen", False):
                from .services import unterlagen as _unterlagen
                _unterlagen.altbestand_nachziehen(self)
                self.set_setting("unterlagen_1382_nachgezogen", True)
        except Exception as e:
            logger.warning("Unterlagen-Nachzug (#1382): %s", e)

        # v1.7.113 (#1053): eine Spur fuer die Scoring-Regler. Zeitpunkt der
        # letzten Aenderung, Vorgaengerwert und Begruendung an der Zeile,
        # dazu ein Verlauf mit Herkunft. Additiv, deshalb Safety-Net statt
        # Schema-Bump (Muster #784).
        #
        # Und der wirkungslose Regler `schwellenwert/schwellenwert` faellt
        # weg. v1.7.36 (#988) hat ihn bewusst BENANNT statt geloescht; die
        # Nutzervorgabe vom 15.09.2026 lautet: faellt raus, wenn die
        # Historie keinen Vorgang nennt, der ihn erklaert. Sie nennt nur,
        # dass er ungeprueft angelegt wurde — und dass der Nutzer seine
        # Schwelle deshalb bei 35 glaubte, waehrend sie bei 0 lag. Die
        # Loeschung steht mit dem alten Wert im Verlauf.
        try:
            _sc_cols = {r["name"] for r in conn.execute(
                "PRAGMA table_info(scoring_config)").fetchall()}
            if _sc_cols:
                for _sp, _typ in (("updated_at", "TEXT"),
                                  ("wert_vorher", "REAL"),
                                  ("begruendung", "TEXT")):
                    if _sp not in _sc_cols:
                        conn.execute(
                            f"ALTER TABLE scoring_config ADD COLUMN {_sp} {_typ}")
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS scoring_config_verlauf (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        profile_id TEXT NOT NULL DEFAULT '',
                        dimension TEXT NOT NULL,
                        sub_key TEXT NOT NULL,
                        wert_vorher REAL,
                        wert_neu REAL,
                        ignore_vorher INTEGER,
                        ignore_neu INTEGER,
                        herkunft TEXT NOT NULL,
                        begruendung TEXT,
                        am TEXT NOT NULL
                    )""")
                _stray = conn.execute(
                    "SELECT profile_id, value, ignore_flag FROM scoring_config "
                    "WHERE dimension='schwellenwert' AND sub_key='schwellenwert'"
                ).fetchall()
                for _z in _stray:
                    conn.execute(
                        "INSERT INTO scoring_config_verlauf (profile_id, "
                        "dimension, sub_key, wert_vorher, wert_neu, "
                        "ignore_vorher, ignore_neu, herkunft, begruendung, am) "
                        "VALUES (?, 'schwellenwert', 'schwellenwert', ?, NULL, "
                        "?, NULL, 'bereinigung', ?, ?)",
                        (_z["profile_id"], _z["value"], _z["ignore_flag"],
                         "Wirkungsloser Regler: gelesen wird nur "
                         "schwellenwert/auto_ignore. Vor v1.7.36 ungeprueft "
                         "angelegt, ein Zweck ist nicht belegt (#988, #1053).",
                         _now()))
                if _stray:
                    conn.execute(
                        "DELETE FROM scoring_config WHERE dimension="
                        "'schwellenwert' AND sub_key='schwellenwert'")
                    logger.info("Safety-Net: %d wirkungslosen Regler "
                                "schwellenwert/schwellenwert entfernt (#1053)",
                                len(_stray))
                conn.commit()
        except Exception as e:
            logger.warning("Scoring-Verlauf-Safety-Net (#1053): %s", e)

        # v1.7.17 (#906): Deaktivierungs-Metadaten an scraper_health —
        # die Auto-Deaktivierung konnte nicht zwischen "Quelle tot" und
        # "Quelle lebt, Parser liefert nichts" unterscheiden; beides
        # verschwand als Freitext in last_status_detail und wurde nie
        # wieder geprueft (sich selbst bestaetigender Zustand).
        try:
            _sh_cols = {r["name"] for r in conn.execute(
                "PRAGMA table_info(scraper_health)").fetchall()}
            for _neu in ("deaktiviert_am", "deaktiviert_grund",
                         "letzte_probe_am", "letzte_probe_status"):
                if _sh_cols and _neu not in _sh_cols:
                    conn.execute(f"ALTER TABLE scraper_health "
                                 f"ADD COLUMN {_neu} TEXT")
                    conn.commit()
                    logger.info("Safety-Net: scraper_health.%s "
                                "nachgezogen (#906)", _neu)
        except Exception as e:
            logger.warning("Scraper-Health-Safety-Net (#906): %s", e)

        # v1.7.17 (#913): Ablehnungsgrund-Vokabular durchsetzen.
        # Befund: 101 verschiedene Freitext-Gruende in 182 Datensaetzen —
        # die drei haeufigsten Nutzer-Signale erzeugten NULL Lerneffekt,
        # jede Aggregation war systematisch falsch. Jetzt: dismiss_note-
        # Spalte, Bestands-Migration (Freitext bleibt als Note erhalten,
        # NICHTS geht verloren; Bericht im Log), neue regulaere Gruende
        # falsches_system/falsche_branche in den Seeds.
        try:
            _j_cols = {r["name"] for r in conn.execute(
                "PRAGMA table_info(jobs)").fetchall()}
            if _j_cols and "dismiss_note" not in _j_cols:
                conn.execute("ALTER TABLE jobs ADD COLUMN dismiss_note TEXT")
                conn.commit()
                logger.info("Safety-Net: jobs.dismiss_note nachgezogen (#913)")
            # v1.7.22 (#942): Teilscores getrennt speichern. Ohne sie
            # sieht man nur die Summe und muss raten, ob die Punkte
            # fachlich oder aus dem Rahmen kommen — genau daran war der
            # Fehlgriff bisher nicht erkennbar. Additiv und optional,
            # deshalb Safety-Net statt Schema-Bump (Muster #913).
            # v1.7.64 (#1010): Zeitpunkt der Aussortierung. `updated_at`
            # taugt dafuer NICHT — die Spalte fasst jede
            # Score-Neuberechnung, jeder Beschreibungs-Nachzug und jeder
            # Snapshot-Backfill an; nach einem Suchlauf steht die eben
            # weggeklickte Stelle nicht mehr oben. Genau das braucht der
            # Verklicker aber: "was habe ich gerade weggeklickt".
            # Altbestand bleibt bewusst NULL — `updated_at` einzusetzen
            # waere eine erfundene Angabe (#987).
            if _j_cols and "dismissed_at" not in _j_cols:
                conn.execute("ALTER TABLE jobs ADD COLUMN dismissed_at TEXT")
                conn.commit()
                logger.info("Safety-Net: jobs.dismissed_at nachgezogen (#1010)")
            # Und die HERKUNFT als eigene Angabe. Aus dem Grund ableiten
            # laesst sie sich nicht: das `auto:`-Praefix (#913) wird von
            # `normalisiere_dismiss_wert` bewusst entfernt, und
            # `duplikat` oder `zu_weit_entfernt` kann sowohl die
            # Automatik (#641/#732) als auch der Mensch gesetzt haben.
            # Eine geratene Herkunft waere schlimmer als keine (#989).
            if _j_cols and "dismissed_by" not in _j_cols:
                conn.execute("ALTER TABLE jobs ADD COLUMN dismissed_by TEXT")
                conn.commit()
                logger.info("Safety-Net: jobs.dismissed_by nachgezogen (#1010)")
            # #1396: Bearbeitungsmarker je Stelle (wer hat entschieden, was hat
            # die lokale KI gesagt, lag sie richtig) - additiv, ohne Bump; die
            # vorhandenen Stellen bekommen die Marker einmalig, soweit sie aus den
            # Daten ableitbar sind. Ein Fehler hier darf den Start nie verhindern.
            try:
                from .services import ki_lernen
                ki_lernen.migrieren(self)
            except Exception as _exc:  # pragma: no cover
                logger.warning("KI-Marker (#1396) nicht gesetzt: %s", _exc)
            # v1.7.62 (#1008 Befund 3): tote Regler abraeumen. Der
            # Mechanismus hinter `hochschulabschluss/fehlt` ist seit
            # v1.7.35 (#972) entfernt; die Zeile lag danach in jedem
            # Bestand und sah aus wie eine wirksame Einstellung. Der
            # Melder hat genau das verlangt: beim Entfernen einer
            # Pruefung gehoeren ihre Regler mit weg.
            try:
                _weg = conn.execute(
                    "DELETE FROM scoring_config WHERE dimension="
                    "'hochschulabschluss'").rowcount
                if _weg:
                    conn.commit()
                    logger.info(
                        "Safety-Net: %d toten Hochschulabschluss-Regler "
                        "entfernt (#1008)", _weg)
            except Exception:
                pass
            for _sp in ("fachscore", "rahmenscore"):
                if _j_cols and _sp not in _j_cols:
                    conn.execute(f"ALTER TABLE jobs ADD COLUMN {_sp} REAL")
                    conn.commit()
                    logger.info("Safety-Net: jobs.%s nachgezogen (#942)", _sp)
            # #1297: ALLE Standardgruende, nicht nur die zwei aus #913 - ohne
            # Zeile kann der Mensch einen Grund nicht abschalten (alte
            # Bestaende hatten keine fuer `kein_hochschulabschluss`,
            # `bereits_beworben`, `duplikat`). Eine vorhandene Zeile bleibt,
            # wie sie ist: ein abgeschalteter Grund wird nie neu angelegt
            # und nie wieder eingeschaltet.
            from .services.ablehnungsgruende import STANDARD_GRUENDE as _STD
            from .services.ablehnungsgruende import standardgrund_geloescht as _weg_gewesen
            _vorhanden = {str(r[0] or "").strip().lower() for r in
                          conn.execute("SELECT label FROM dismiss_reasons")}
            for _label in _STD:
                if _label in _vorhanden:
                    continue
                # #1297 (Abnahme 09.11.): fehlt die Zeile, obwohl Stellen mit
                # dem Grund aussortiert sind, hat der Mensch sie geloescht -
                # bis 1.8.2 hiess Loeschen genau das. Ein geloeschter Grund
                # gilt als abgeschaltet und kommt so zurueck; einer, der nie
                # benutzt wurde, kommt eingeschaltet.
                _aktiv = 0 if _weg_gewesen(conn, _label) else 1
                conn.execute(
                    "INSERT INTO dismiss_reasons (label, is_custom, "
                    "profile_id, created_at, is_active) VALUES (?, 0, '', ?, ?)",
                    (_label, _now(), _aktiv))
                if not _aktiv:
                    logger.info("Safety-Net: geloeschter Standardgrund %s "
                                "abgeschaltet angelegt (#1297)", _label)
            conn.commit()
            # #1115: das Anlegen allein spaltet. Gab es vorher einen
            # eigenen Eintrag "falsches system", stand er nach dem Seed
            # NEBEN dem Standardgrund, und neue Aussortierungen liefen
            # weiter in den alten (38/41 Verwendungen am 17.08., 67/59 am
            # 29.09.). Deshalb wird nach dem Anlegen zusammengefuehrt — bei
            # jedem Start, idempotent, fuer jeden Standardgrund.
            try:
                self._standardgruende_zusammenfuehren()
            except Exception as _exc:  # pragma: no cover — nie den Start stoppen
                logger.warning("Standardgruende nicht zusammengefuehrt: %s", _exc)
            # #1123: Erinnerungen, deren Bewerbung schon im Gespraech ist,
            # standen bis v1.7.141 offen und unter "Ueberfaellig".
            try:
                from .services import nachfass_abgleich
                _zu = nachfass_abgleich.ueberholte_schliessen(self)
                if _zu:
                    logger.info("Safety-Net: %d ueberholte Nachfragen "
                                "geschlossen (#1123)", len(_zu))
            except Exception as _exc:  # pragma: no cover — nie den Start stoppen
                logger.warning("Ueberholte Nachfragen nicht geschlossen: %s", _exc)
            # #1122: "&amp;" in Titeln und offene Platzhalter in Nachfass-Texten.
            try:
                self._text_bestand_heilen()
            except Exception as _exc:  # pragma: no cover — nie den Start stoppen
                logger.warning("Text im Bestand nicht bereinigt: %s", _exc)
            if _j_cols:
                from .services.ablehnungsgruende import (
                    ist_konform, normalisiere_dismiss_wert)
                # #1297: geprueft wird gegen ALLE Gruende der Tabelle, auch
                # abgeschaltete - eine bestehende Aussortierung bleibt, wie
                # sie ist. Vorher wurde ein abgeschalteter eigener Grund bei
                # jedem Start im Bestand zu 'sonstiges'.
                try:
                    _custom = {str(r["label"]).lower() for r in
                               (self.get_dismiss_reasons() or [])}
                except Exception:
                    _custom = set()
                _rows = conn.execute(
                    "SELECT hash, dismiss_reason, dismiss_note FROM jobs "
                    "WHERE COALESCE(dismiss_reason,'') != ''").fetchall()
                _bericht: dict = {}
                _geheilt = 0
                for _r in _rows:
                    if ist_konform(_r["dismiss_reason"], _custom):
                        continue
                    _neu, _texte = normalisiere_dismiss_wert(
                        _r["dismiss_reason"], _custom)
                    _note = _r["dismiss_note"]
                    if not _note:
                        # Original IMMER sichern — Migrationsbericht in
                        # den Daten selbst, der Nutzer kann widersprechen.
                        _note = "; ".join(_texte) if _texte \
                            else str(_r["dismiss_reason"])[:500]
                    conn.execute(
                        "UPDATE jobs SET dismiss_reason=?, dismiss_note=? "
                        "WHERE hash=?", (_neu, _note[:500], _r["hash"]))
                    _key = f"{str(_r['dismiss_reason'])[:60]} -> {_neu}"
                    _bericht[_key] = _bericht.get(_key, 0) + 1
                    _geheilt += 1
                if _geheilt:
                    conn.commit()
                    _top = sorted(_bericht.items(), key=lambda kv: -kv[1])[:15]
                    logger.info(
                        "Safety-Net #913: %d Ablehnungsgrund-Datensaetze "
                        "normalisiert (Original steht in dismiss_note). "
                        "Haeufigste Abbildungen: %s", _geheilt,
                        "; ".join(f"{k} ({n}x)" for k, n in _top))
                # #1321: bis 1.8.3 wurde 'wiedergaenger:<grund>' schon beim
                # Speichern zu 'sonstiges', das Original stand allein in der
                # Notiz. Ist der Grund bekannt, kommt er zurueck (die Notiz
                # bleibt als Spur). Idempotent: danach ist es kein 'sonstiges'.
                from .services.ablehnungsgruende import STANDARD_GRUENDE
                _bekannt = set(STANDARD_GRUENDE) | _custom
                _zurueck = 0
                for _r in conn.execute(
                        "SELECT hash, dismiss_note FROM jobs "
                        "WHERE dismiss_reason = 'sonstiges' "
                        "AND dismiss_note LIKE 'wiedergaenger:%'").fetchall():
                    _kern = str(_r["dismiss_note"]).strip()[
                        len("wiedergaenger:"):].strip().lower()
                    if _kern in _bekannt and _kern != "sonstiges":
                        conn.execute(
                            "UPDATE jobs SET dismiss_reason=? WHERE hash=?",
                            (_kern, _r["hash"]))
                        _zurueck += 1
                if _zurueck:
                    conn.commit()
                    logger.info("#1321: %d Wiedergaenger-Gruende aus der "
                                "Notiz wiederhergestellt", _zurueck)
        except Exception as e:
            logger.warning("Ablehnungsgrund-Safety-Net (#913): %s", e)

        # v1.7.11 (#796, A25): Spalten-Affinitaet bei Text-IDs heilen.
        # Gewachsene Bestaende haben `documents.linked_application_id` als
        # INTEGER — eine Hex-ID wie '42061e46' wird darin still zu
        # 4.2061e+50, '1e960980' sogar zu `inf`. Folge: FK-Fehler beim
        # Verknuepfen und, schlimmer, still falsche Zuordnungen (inf = inf
        # ist wahr, also passt so ein Dokument rechnerisch zu JEDER
        # ueberlaufenden Bewerbung). Frische DBs sind nicht betroffen.
        # Laeuft nur, wenn es wirklich etwas zu tun gibt, und ist idempotent.
        try:
            from .services.spalten_affinitaet import pruefe as _aff_pruefe, heilen as _aff_heilen
            _diag = _aff_pruefe(self)
            if _diag["handlungsbedarf"]:
                _res = _aff_heilen(self, dry_run=False)
                logger.warning(
                    "Safety-Net #796: Spalten-Affinitaet korrigiert: %s",
                    _res.get("ergebnis"))
        except Exception as e:
            logger.warning("Affinitaets-Safety-Net (#796): %s", e)

        # v1.7.11 (#799, F35): KORREKTUR eines Fehlers aus v1.7.10/#784.
        # Damals wurde `learned_insights` neu angelegt, ohne zu pruefen, dass
        # `learning_insights` (#594, Stufe 3) bereits existiert — ein
        # Buchstabe Unterschied, zwei Konzepte, beide im Schema. Die UI las
        # die alte, die neue Logik schrieb in die neue: deshalb blieb der
        # Lernbereich fuer den Nutzer leer.
        #
        # Entscheidung: `learning_insights` GEWINNT (dort liegen die Daten,
        # dort haengen UI + REST + CRUD). `learned_insights` wird migriert
        # und entfernt. Die fehlende Kuratier-Dimension aus #784 zieht als
        # Spalte in die Gewinner-Tabelle ein — weiter ohne Schema-Bump
        # (v49 bleibt in der 1.8-Linie fuer `components` reserviert).
        try:
            cols = {r["name"] for r in conn.execute(
                "PRAGMA table_info(learning_insights)").fetchall()}
            if cols and "bestaetigt_vom_user" not in cols:
                conn.execute(
                    "ALTER TABLE learning_insights "
                    "ADD COLUMN bestaetigt_vom_user INTEGER DEFAULT 0")
                conn.commit()
                logger.info("Safety-Net: learning_insights.bestaetigt_vom_user "
                            "nachgezogen (#799)")
        except Exception as e:
            logger.warning("learning_insights-Kuratier-Spalte (#799): %s", e)

        # #1379: ob die Stufe eines Skills vom Menschen stammt. 0 = noch nicht
        # eingeschaetzt (aus einem Import, die Stufe ist ein Platzhalter),
        # 1 = eingeschaetzt, NULL = Bestand von vor 1.9 (unbekannt; gilt wie
        # bisher als Angabe — rueckwirkend raten waere eine Datenmigration).
        # Additiv, ohne Versionssprung.
        try:
            cols = {r["name"] for r in conn.execute(
                "PRAGMA table_info(skills)").fetchall()}
            if cols and "eingeschaetzt" not in cols:
                conn.execute("ALTER TABLE skills ADD COLUMN eingeschaetzt INTEGER")
                conn.commit()
                logger.info("Safety-Net: skills.eingeschaetzt nachgezogen (#1379)")
        except Exception as e:
            logger.warning("skills.eingeschaetzt (#1379): %s", e)

        # Bestand aus der Fehl-Tabelle uebernehmen und sie danach entfernen.
        # Idempotent: existiert `learned_insights` nicht (mehr), passiert
        # nichts. Doppelte Aussagen werden dabei nicht erneut angelegt.
        try:
            hat_alt = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name='learned_insights'").fetchone()
            if hat_alt:
                uebernommen = 0
                for r in conn.execute(
                    "SELECT profile_id, kategorie, aussage, evidenz_json, "
                    "konfidenz, belegt_durch_n, erstellt_am, "
                    "bestaetigt_vom_user FROM learned_insights"
                ).fetchall():
                    schon_da = conn.execute(
                        "SELECT id FROM learning_insights "
                        "WHERE title=? LIMIT 1", (r["aussage"],)).fetchone()
                    if schon_da:
                        continue
                    now_m = _now()
                    conn.execute(
                        "INSERT INTO learning_insights "
                        "(profile_id, kind, scope, title, details_json, score, "
                        " observed_count, first_seen_at, last_seen_at, "
                        " is_active, bestaetigt_vom_user) "
                        "VALUES (?,?,?,?,?,?,?,?,?,1,?)",
                        (r["profile_id"], r["kategorie"] or "strategie",
                         "strategie", r["aussage"], r["evidenz_json"] or "{}",
                         r["konfidenz"] or 0.0, r["belegt_durch_n"] or 1,
                         r["erstellt_am"] or now_m, now_m,
                         r["bestaetigt_vom_user"] or 0))
                    uebernommen += 1
                conn.execute("DROP TABLE learned_insights")
                conn.commit()
                logger.info(
                    "Migration #799: learned_insights -> learning_insights "
                    "(%d uebernommen), Fehl-Tabelle entfernt", uebernommen)
        except Exception as e:
            logger.warning("learned_insights-Migration (#799): %s", e)

        # v44 (#657, E16): Safety net fuer Lifecycle-Index. Bei frischen DBs
        # ist die Spalte ueber SCHEMA_SQL bereits da; bei alten DBs wird sie
        # in _migrate v43->v44 ergaenzt. Index in beiden Faellen idempotent
        # nachziehen — wenn die Spalte aus irgendeinem Grund fehlt, bewusst
        # still failen lassen.
        try:
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_documents_lifecycle "
                "ON documents(lifecycle, profile_id)"
            )
            conn.commit()
        except Exception:
            pass

        # v45 (#666 D19): Safety net fuer Task-Indizes. Analog zur v44-
        # Begruendung — bei alten DBs ist die Tabelle erst nach _migrate da,
        # die Indizes ziehen wir hier idempotent nach.
        try:
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tasks_app ON tasks(application_id)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, faellig_am)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tasks_profile ON tasks(profile_id, status)"
            )
            conn.commit()
        except Exception:
            pass
        # Safety net: if active_sources / last_search_at were migrated to
        # profile_settings by a prior profile-scoped migration, copy them back
        # to settings so the current code can read them.
        for _key in ("active_sources", "last_search_at"):
            try:
                cur2 = conn.execute("SELECT value FROM settings WHERE key=?", (_key,))
                if cur2.fetchone() is None:
                    ps_row = conn.execute(
                        "SELECT value FROM profile_settings WHERE key=? LIMIT 1",
                        (_key,)
                    ).fetchone()
                    if ps_row:
                        conn.execute(
                            "INSERT INTO settings (key, value) VALUES (?, ?)",
                            (_key, ps_row["value"])
                        )
                        conn.commit()
            except Exception:
                pass  # profile_settings table may not exist
        # Create indexes that depend on migrated columns (safe after migration)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_jobs_pinned ON jobs(is_pinned DESC, score DESC)"
        )
        # v1.7.147 (#1143): der 2-Sekunden-Takt des Dashboards fragt
        # MAX(updated_at) ueber alle Stellen; ohne Index durchsucht SQLite
        # jedes Mal die ganze Tabelle (bei 20.000 Stellen etwa 350 ms).
        # Idempotent, kein Schema-Bump.
        try:
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_jobs_updated_at ON jobs(updated_at)"
            )
        except Exception as exc:  # pragma: no cover - nie den Start verhindern
            logger.warning("Index idx_jobs_updated_at nicht angelegt: %s", exc)
        conn.commit()
        # Safety net: if profiles exist but none is active, auto-activate the newest
        active_check = conn.execute("SELECT id FROM profile WHERE is_active=1 LIMIT 1").fetchone()
        if active_check is None:
            orphan = conn.execute(
                "SELECT id FROM profile ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
            if orphan:
                conn.execute("UPDATE profile SET is_active=1 WHERE id=?", (orphan["id"],))
                conn.commit()
                logger.warning("Kein aktives Profil gefunden — %s automatisch aktiviert", orphan["id"])
        # #503: Dokument-Pfad-Reparatur nach Verzeichnisstruktur-Aenderungen.
        # Wenn beim Update von v1.4.x → v1.5.x oder durch manuelle Eingriffe
        # absolute Pfade in der DB veraltet sind, suchen wir die Dateien im
        # aktuellen data_dir wieder und aktualisieren die Pfade still im
        # Hintergrund. Vorher musste der User das per Hand SQL-skripten.
        try:
            self._repair_document_paths()
        except Exception as e:
            logger.debug("Pfad-Reparatur uebersprungen: %s", e)

        # v1.7.118 (#1055): Gehalt und Saetze standen an zwei Orten mit
        # verschiedenen Werten — in den Suchkriterien (die das Scoring
        # liest) und in den Job-Praeferenzen aus der Ersterfassung, die
        # kein Eingabefeld haben und deshalb nie nachgezogen wurden.
        # Nutzervorgabe: es gilt die Einstellungsseite, der Rest faellt
        # weg. Was dort stand, wird beim Entfernen aufgeschrieben und
        # einmal genannt — ein gesetzter Wert darf nicht still
        # verschwinden (#1053). Idempotent.
        try:
            from .services import praeferenzen_quelle as _pq
            _pq.bereinigen(self)
        except Exception as e:
            logger.debug("Praeferenzen-Bereinigung uebersprungen (#1055): %s", e)
        # v1.7.140 (#1102): Terminzeiten in eine Form (Ortszeit mit `T`).
        # Unlesbares bleibt stehen und wird gemeldet. Idempotent.
        try:
            self.termine_normalisieren()
        except Exception as e:
            logger.debug("Termin-Normalisierung uebersprungen (#1102): %s", e)
        # v1.7.140 (#1109): umbenannte Systemkategorien finden ihre
        # Kontakte wieder. Idempotent.
        try:
            self.kontakt_kategorien_reparieren()
        except Exception as e:
            logger.debug("Kategorie-Reparatur uebersprungen (#1109): %s", e)
        # v1.7.124 (#1063): eine gesetzte Zahl wird zur naechstliegenden
        # Stufe. Idempotent, und wer nie eine Schwelle gesetzt hat,
        # merkt nichts davon.
        try:
            from .services import schwellen_stufen as _sst
            _sst.umstellen(self)
        except Exception as e:
            logger.debug("Stufen-Umstellung uebersprungen (#1063): %s", e)
        # v1.7.126 (#1072): der Remote-Grad der JobSpy-Stellen stammte aus
        # `is_remote`, das bei jedem "remote" im Text True wird. Einmal
        # aus dem Text nachziehen; idempotent ueber einen Merker.
        try:
            from .services import remote_jobspy as _rj
            _rj.bestand_nachziehen(self)
        except Exception as e:
            logger.debug("Remote-Nachzug uebersprungen (#1072): %s", e)
        # #1298: `remote_level` ausserhalb des Vokabulars ("True"/"False" aus
        # der Browser-Uebernahme) auf eine Stufe bringen. Idempotent ueber die
        # Abfrage selbst; danach Punkte der betroffenen Stellen neu.
        try:
            from .services import remote_jobspy as _rj1298
            _rj1298.ungueltige_bereinigen(self)
        except Exception as e:
            logger.debug("Remote-Bereinigung uebersprungen (#1298): %s", e)
        # v1.7.148 (#1147): die LinkedIn-Vorgabe trug die Suchbegriffe des
        # Entwicklers. Eine UNVERAENDERTE Zeile dieser Art wird auf den
        # neutralen Start gesetzt; eine bearbeitete bleibt. Idempotent.
        try:
            self._linkedin_vorgabe_bereinigen(conn)
        except Exception as e:
            logger.debug("LinkedIn-Vorgabe nicht bereinigt (#1147): %s", e)
        logger.info("Database initialized at %s", self.db_path)
        # #1393: ein langsamer Start soll belegbar sein, nicht geschaetzt.
        logger.info("Startschritt Datenbank: %.2f s", time.perf_counter() - _t_start)

    def _repair_document_paths(self) -> int:
        """Validiert alle `documents.filepath`-Eintraege und repariert
        veraltete absolute Pfade nach Verzeichnisstruktur-Aenderungen
        (#503).

        Strategie:
            1. Pruefe jeden filepath; wenn die Datei existiert: alles ok.
            2. Wenn nicht: probiere bekannte Fallback-Stellen im aktuellen
               data_dir (data/dokumente/<basename>, dokumente/<basename>,
               data/dokumente/<profile_id>/<basename>).
            3. Bei Treffer: Pfad in der DB still aktualisieren.

        Returns: Anzahl reparierter Pfade.
        """
        _t_start = time.perf_counter()  # #1393
        conn = self.connect()
        try:
            cur = conn.execute(
                "SELECT id, filepath, profile_id FROM documents "
                "WHERE filepath IS NOT NULL AND filepath != ''"
            )
            rows = cur.fetchall()
        except Exception:
            return 0

        if not rows:
            return 0

        data_dir = self.db_path.parent
        repaired = 0
        broken = 0

        for r in rows:
            doc_id = r["id"]
            old_path = r["filepath"]
            profile_id = r["profile_id"]
            if Path(old_path).exists():
                continue
            broken += 1
            # #503/CI: separator-agnostisch — ein in der DB gespeicherter
            # Windows-Pfad (Backslashes) muss auch auf Linux korrekt zum
            # Basenamen aufgeloest werden, sonst schlaegt die Pfad-Reparatur
            # nach einem Backup-Umzug Windows->Linux fehl (Path(...).name auf
            # POSIX behandelt '\' nicht als Trenner).
            basename = old_path.replace("\\", "/").split("/")[-1]
            candidates = [
                data_dir / "dokumente" / basename,
                data_dir / "dokumente" / (profile_id or "") / basename,
                data_dir.parent / "dokumente" / basename,
            ]
            # Auch: wenn der alte Pfad ein .../BewerbungsAssistent/dokumente/...
            # Format hat, dann das data/-Vorhaengen probieren.
            if "BewerbungsAssistent" in old_path and "data" not in old_path:
                fixed = old_path.replace(
                    "BewerbungsAssistent" + os.sep + "dokumente",
                    "BewerbungsAssistent" + os.sep + "data" + os.sep + "dokumente"
                )
                candidates.insert(0, Path(fixed))

            # #1099: nur ueber den Dateinamen gesucht, traefe ein Kandidat
            # oft die Datei eines ANDEREN Dokuments ("Anschreiben.pdf").
            # Umgebogen wird deshalb nur auf eine Datei, die kein anderer
            # Eintrag benutzt und deren Inhalt passt, wo er bekannt ist.
            from .services import dateiablage
            try:
                erwartet = conn.execute(
                    "SELECT content_hash FROM documents WHERE id=?",
                    (doc_id,)).fetchone()[0]
            except Exception:
                erwartet = None
            for cand in candidates:
                if cand and cand.exists():
                    if dateiablage.verweise(self, cand):
                        continue
                    if erwartet and dateiablage.inhalt_hash(cand) != erwartet:
                        continue
                    conn.execute(
                        "UPDATE documents SET filepath=? WHERE id=?",
                        (str(cand), doc_id)
                    )
                    repaired += 1
                    break

        # #1393: Dauer und Zahlen immer ins Log. Gemessen mit 223 nicht
        # aufloesbaren Eintraegen: 0,05 s — die Pruefung ist nicht die Ursache
        # eines langsamen Starts; das Log soll es auf jedem Rechner belegen.
        logger.info(
            "Startschritt Dokumentpfade: %.2f s (%d Eintraege, %d nicht auffindbar, %d repariert)",
            time.perf_counter() - _t_start, len(rows), broken - repaired, repaired)
        if repaired:
            conn.commit()
            logger.warning(
                "Dokument-Pfade repariert: %d von %d kaputten Eintraegen "
                "automatisch korrigiert (#503).", repaired, broken
            )
        elif broken:
            logger.info(
                "Dokument-Pfade: %d Eintraege koennen nicht aufgeloest werden "
                "(Datei wurde geloescht oder verschoben).", broken
            )
        return repaired

    def _migrate(self, from_ver: int, to_ver: int):
        """Run schema migrations."""
        logger.info("Migrating schema from v%d to v%d", from_ver, to_ver)
        conn = self.connect()

        if from_ver < 2:
            # v2: Extended application fields
            for col, default in [
                ("bewerbungsart", "'mit_dokumenten'"),
                ("lebenslauf_variante", "'standard'"),
                ("ansprechpartner", "''"),
                ("kontakt_email", "''"),
                ("portal_name", "''"),
            ]:
                try:
                    conn.execute(
                        f"ALTER TABLE applications ADD COLUMN {col} TEXT DEFAULT {default}"
                    )
                except Exception as e:
                    logger.debug("Spalte existiert bereits oder Fehler: %s", e)
            logger.info("Migration v1->v2: applications erweitert")

        if from_ver < 3:
            # v3: Multi-Profil + Erfassungsfortschritt + Auto-Extraktion
            migrations_v3 = [
                ("profile", "is_active", "INTEGER DEFAULT 1"),
                ("profile", "erfassung_fortschritt", "TEXT DEFAULT '{}'"),
                ("positions", "profile_id", "TEXT"),
                ("education", "profile_id", "TEXT"),
                ("skills", "profile_id", "TEXT"),
                ("documents", "profile_id", "TEXT"),
            ]
            for table, col, coltype in migrations_v3:
                try:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {coltype}")
                except Exception as e:
                    logger.debug("Spalte existiert bereits: %s", e)
            # Link existing data to first profile
            cur = conn.execute("SELECT id FROM profile LIMIT 1")
            row = cur.fetchone()
            if row:
                pid = row["id"]
                for table in ["positions", "education", "skills", "documents"]:
                    conn.execute(f"UPDATE {table} SET profile_id=? WHERE profile_id IS NULL", (pid,))
            # Create index for profile_id lookups
            for table in ["positions", "education", "skills", "documents"]:
                try:
                    conn.execute(f"CREATE INDEX IF NOT EXISTS idx_{table}_profile ON {table}(profile_id)")
                except Exception:
                    pass
            logger.info("Migration v2->v3: Multi-Profil + Erfassung")

        if from_ver < 4:
            # v4: Erweiterte KI-Features (Gehalt, Follow-ups)
            migrations_v4 = [
                ("jobs", "salary_min", "REAL"),
                ("jobs", "salary_max", "REAL"),
                ("jobs", "salary_type", "TEXT"),
            ]
            for table, col, coltype in migrations_v4:
                try:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {coltype}")
                except Exception as e:
                    logger.debug("Spalte existiert bereits: %s", e)
            # Create follow_ups table
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS follow_ups (
                    id TEXT PRIMARY KEY,
                    application_id TEXT NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
                    scheduled_date TEXT NOT NULL,
                    follow_up_type TEXT DEFAULT 'nachfass',
                    template TEXT,
                    status TEXT DEFAULT 'geplant',
                    created_at TEXT,
                    completed_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_followups_app ON follow_ups(application_id);
                CREATE INDEX IF NOT EXISTS idx_followups_date ON follow_ups(scheduled_date, status);
            """)
            logger.info("Migration v3->v4: Gehalt-Spalten + Follow-ups Tabelle")

        if from_ver < 5:
            # v5: Smart Auto-Extraction + Profile Backup
            migrations_v5 = [
                ("documents", "extraction_status", "TEXT DEFAULT 'nicht_extrahiert'"),
                ("documents", "last_extraction_at", "TEXT"),
            ]
            for table, col, coltype in migrations_v5:
                try:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {coltype}")
                except Exception as e:
                    logger.debug("Spalte existiert bereits: %s", e)
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS extraction_history (
                    id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    profile_id TEXT NOT NULL,
                    extraction_type TEXT DEFAULT 'auto',
                    extracted_fields TEXT DEFAULT '{}',
                    conflicts TEXT DEFAULT '[]',
                    applied_fields TEXT DEFAULT '{}',
                    status TEXT DEFAULT 'ausstehend',
                    created_at TEXT,
                    completed_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_extraction_doc ON extraction_history(document_id);
                CREATE INDEX IF NOT EXISTS idx_extraction_profile ON extraction_history(profile_id);
            """)
            logger.info("Migration v4->v5: Smart Auto-Extraction + Profile Backup")

        if from_ver < 6:
            # v6: FK fix (applications.job_hash ON DELETE SET NULL), rejection tracking
            # Recreate applications table with proper FK constraint
            try:
                conn.execute("PRAGMA foreign_keys=OFF")
                conn.executescript("""
                    CREATE TABLE IF NOT EXISTS applications_new (
                        id TEXT PRIMARY KEY,
                        job_hash TEXT REFERENCES jobs(hash) ON DELETE SET NULL,
                        title TEXT NOT NULL,
                        company TEXT NOT NULL,
                        url TEXT,
                        status TEXT DEFAULT 'beworben',
                        applied_at TEXT,
                        cover_letter_path TEXT,
                        cv_path TEXT,
                        project_list_path TEXT,
                        notes TEXT,
                        bewerbungsart TEXT DEFAULT 'mit_dokumenten',
                        lebenslauf_variante TEXT DEFAULT 'standard',
                        ansprechpartner TEXT DEFAULT '',
                        kontakt_email TEXT DEFAULT '',
                        portal_name TEXT DEFAULT '',
                        rejection_reason TEXT,
                        created_at TEXT,
                        updated_at TEXT
                    );
                    INSERT OR IGNORE INTO applications_new
                        SELECT id, job_hash, title, company, url, status,
                               applied_at, cover_letter_path, cv_path, project_list_path,
                               notes, bewerbungsart, lebenslauf_variante,
                               ansprechpartner, kontakt_email, portal_name,
                               NULL, created_at, updated_at
                        FROM applications;
                    DROP TABLE IF EXISTS applications;
                    ALTER TABLE applications_new RENAME TO applications;
                    CREATE INDEX IF NOT EXISTS idx_apps_status ON applications(status);
                """)
                conn.execute("PRAGMA foreign_keys=ON")
            except Exception as e:
                logger.warning("Migration v5->v6 applications: %s", e)
                conn.execute("PRAGMA foreign_keys=ON")
            logger.info("Migration v5->v6: FK fix + rejection_reason Spalte")

        if from_ver < 7:
            # v7: Salary estimation flag + user preferences table
            try:
                conn.execute("ALTER TABLE jobs ADD COLUMN salary_min REAL")
            except Exception:
                pass  # Already exists from v4
            try:
                conn.execute("ALTER TABLE jobs ADD COLUMN salary_max REAL")
            except Exception:
                pass
            try:
                conn.execute("ALTER TABLE jobs ADD COLUMN salary_type TEXT")
            except Exception:
                pass
            try:
                conn.execute("ALTER TABLE jobs ADD COLUMN salary_estimated INTEGER DEFAULT 0")
            except Exception as e:
                logger.debug("salary_estimated already exists: %s", e)
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS user_preferences (
                    key TEXT PRIMARY KEY,
                    value TEXT,
                    updated_at TEXT
                );
            """)
            try:
                conn.execute(
                    "ALTER TABLE documents ADD COLUMN linked_application_id INTEGER "
                    "REFERENCES applications(id) ON DELETE SET NULL"
                )
            except Exception:
                pass  # Already exists
            logger.info("Migration v6->v7: salary_estimated + user_preferences + doc-app link")

        if from_ver < 8:
            # v8: Profile isolation — add profile_id to applications and jobs
            for col_add in [
                ("applications", "profile_id TEXT"),
                ("jobs", "profile_id TEXT"),
            ]:
                try:
                    conn.execute(f"ALTER TABLE {col_add[0]} ADD COLUMN {col_add[1]}")
                except Exception:
                    pass  # Already exists
            # Backfill: assign existing data to active profile
            active = conn.execute("SELECT id FROM profile WHERE is_active=1 LIMIT 1").fetchone()
            if active:
                pid = active["id"]
                conn.execute("UPDATE applications SET profile_id=? WHERE profile_id IS NULL", (pid,))
                conn.execute("UPDATE jobs SET profile_id=? WHERE profile_id IS NULL", (pid,))
            logger.info("Migration v7->v8: profile_id on applications + jobs, data backfilled")

        if from_ver < 9:
            # v9: Skill recency + suggested job titles
            try:
                conn.execute("ALTER TABLE skills ADD COLUMN last_used_year INTEGER")
            except Exception:
                pass
            conn.execute("""
                CREATE TABLE IF NOT EXISTS suggested_job_titles (
                    id TEXT PRIMARY KEY,
                    profile_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    source TEXT DEFAULT 'auto',
                    confidence REAL DEFAULT 0.0,
                    is_active INTEGER DEFAULT 1,
                    created_at TEXT
                )
            """)
            logger.info("Migration v8->v9: last_used_year on skills + suggested_job_titles table")

        if from_ver < 10:
            # v10: is_pinned flag on jobs (replaces score=99 hack) + abgelaufen status support
            try:
                conn.execute("ALTER TABLE jobs ADD COLUMN is_pinned INTEGER DEFAULT 0")
            except Exception:
                pass  # Already exists
            # Migrate existing score=99 manual entries: set is_pinned=1, recalculate score to 0
            conn.execute(
                "UPDATE jobs SET is_pinned=1, score=0 WHERE source='manuell' AND score=99"
            )
            # Add index for pinned+score sorting
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_jobs_pinned ON jobs(is_pinned DESC, score DESC)"
            )
            logger.info("Migration v9->v10: is_pinned on jobs + abgelaufen status")

        if from_ver < 11:
            # v11: profile_id on search_criteria and blacklist for profile isolation
            for col_add in [
                ("search_criteria", "profile_id TEXT NOT NULL DEFAULT ''"),
                ("blacklist", "profile_id TEXT NOT NULL DEFAULT ''"),
            ]:
                try:
                    conn.execute(f"ALTER TABLE {col_add[0]} ADD COLUMN {col_add[1]}")
                except Exception:
                    pass  # Already exists
            # Backfill: assign existing data to active profile
            active = conn.execute("SELECT id FROM profile WHERE is_active=1 LIMIT 1").fetchone()
            if active:
                pid = active["id"]
                conn.execute("UPDATE search_criteria SET profile_id=? WHERE profile_id=''", (pid,))
                conn.execute("UPDATE blacklist SET profile_id=? WHERE profile_id=''", (pid,))
            logger.info("Migration v10->v11: profile_id on search_criteria + blacklist")

        if from_ver < 12:
            # v12: fit_analyse on applications, parent_event_id for threaded notes
            for col_add in [
                ("applications", "fit_analyse TEXT"),
                ("application_events", "parent_event_id INTEGER"),
            ]:
                try:
                    conn.execute(f"ALTER TABLE {col_add[0]} ADD COLUMN {col_add[1]}")
                except Exception:
                    pass  # Already exists
            logger.info("Migration v11->v12: fit_analyse + threaded notes")

        if from_ver < 13:
            # v13: dismiss_reasons table for multi-select + custom reasons (#108, #120)
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS dismiss_reasons (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    label TEXT NOT NULL,
                    is_custom INTEGER DEFAULT 0,
                    usage_count INTEGER DEFAULT 0,
                    profile_id TEXT,
                    created_at TEXT
                );
            """)
            # Pre-populate with standard reasons
            from datetime import datetime as _dt
            _now_str = _uhr.jetzt()
            _standard = [
                "zu_weit_entfernt", "gehalt_zu_niedrig", "falsches_fachgebiet",
                "zu_junior", "zu_senior", "unpassendes_arbeitsmodell",
                "firma_uninteressant", "zeitarbeit", "befristet", "sonstiges",
            ]
            for label in _standard:
                try:
                    conn.execute(
                        "INSERT INTO dismiss_reasons (label, is_custom, profile_id, created_at) VALUES (?, 0, '', ?)",
                        (label, _now_str)
                    )
                except Exception:
                    pass
            logger.info("Migration v12->v13: dismiss_reasons table")

        if from_ver < 14:
            # v14: description_snapshot (#124), vermittler/endkunde (#134), activity tracking (#135)
            migrations_v14 = [
                ("applications", "description_snapshot", "TEXT"),
                ("applications", "snapshot_date", "TEXT"),
                ("applications", "vermittler", "TEXT DEFAULT ''"),
                ("applications", "endkunde", "TEXT DEFAULT ''"),
            ]
            for table, col, coltype in migrations_v14:
                try:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {coltype}")
                except Exception as e:
                    logger.debug("Spalte existiert bereits: %s", e)
            logger.info("Migration v13->v14: description_snapshot, vermittler/endkunde")

        if from_ver < 15:
            # v15: E-Mail-Integration — application_emails, application_meetings, content_hash
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS application_emails (
                    id TEXT PRIMARY KEY,
                    application_id TEXT REFERENCES applications(id) ON DELETE SET NULL,
                    profile_id TEXT,
                    filename TEXT NOT NULL,
                    filepath TEXT,
                    subject TEXT,
                    sender TEXT,
                    recipients TEXT,
                    sent_date TEXT,
                    direction TEXT DEFAULT 'eingang',
                    body_text TEXT,
                    body_html TEXT,
                    detected_status TEXT,
                    detected_status_confidence REAL DEFAULT 0.0,
                    match_confidence REAL DEFAULT 0.0,
                    attachments_json TEXT DEFAULT '[]',
                    meeting_extracted INTEGER DEFAULT 0,
                    is_processed INTEGER DEFAULT 0,
                    created_at TEXT
                );

                CREATE TABLE IF NOT EXISTS application_meetings (
                    id TEXT PRIMARY KEY,
                    application_id TEXT NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
                    email_id TEXT REFERENCES application_emails(id) ON DELETE SET NULL,
                    profile_id TEXT,
                    title TEXT NOT NULL,
                    meeting_date TEXT NOT NULL,
                    meeting_end TEXT,
                    location TEXT,
                    meeting_url TEXT,
                    meeting_type TEXT DEFAULT 'interview',
                    platform TEXT,
                    ics_data TEXT,
                    notes TEXT,
                    status TEXT DEFAULT 'geplant',
                    created_at TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_emails_app ON application_emails(application_id);
                CREATE INDEX IF NOT EXISTS idx_emails_profile ON application_emails(profile_id);
                CREATE INDEX IF NOT EXISTS idx_meetings_app ON application_meetings(application_id);
                CREATE INDEX IF NOT EXISTS idx_meetings_date ON application_meetings(meeting_date, status);
            """)
            # Add content_hash to documents for duplicate detection
            try:
                conn.execute("ALTER TABLE documents ADD COLUMN content_hash TEXT")
            except Exception:
                pass
            logger.info("Migration v14->v15: application_emails, application_meetings, content_hash")

        if from_ver < 16:
            # v16: employment_type in applications für manuelle Stellenart-Zuordnung (#151)
            try:
                conn.execute("ALTER TABLE applications ADD COLUMN employment_type TEXT")
            except Exception:
                pass
            logger.info("Migration v15->v16: applications.employment_type")

        if from_ver < 17:
            # v17: Geocoding (#167), Scoring-Config (#169), Bewerbungs-Workflow (#170),
            #      Quellenfeld bei Bewerbungen (#173)

            # 1. Geocoding: lat/lon auf jobs Tabelle (#167)
            for col_add in [
                ("jobs", "lat REAL"),
                ("jobs", "lon REAL"),
            ]:
                try:
                    conn.execute(f"ALTER TABLE {col_add[0]} ADD COLUMN {col_add[1]}")
                except Exception:
                    pass

            # 2. Scoring-Config Tabelle (#169)
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS scoring_config (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    profile_id TEXT NOT NULL DEFAULT '',
                    dimension TEXT NOT NULL,
                    sub_key TEXT NOT NULL,
                    value REAL DEFAULT 0,
                    ignore_flag INTEGER DEFAULT 0,
                    created_at TEXT,
                    UNIQUE(profile_id, dimension, sub_key)
                );
                CREATE INDEX IF NOT EXISTS idx_scoring_profile
                    ON scoring_config(profile_id, dimension);
            """)

            # Pre-populate scoring defaults
            _scoring_defaults = [
                # Stellentyp
                ("stellentyp", "freelance", 3, 0),
                ("stellentyp", "festanstellung", 0, 0),
                ("stellentyp", "zeitarbeit", -5, 0),
                ("stellentyp", "befristet", -2, 0),
                ("stellentyp", "praktikum", -8, 1),
                ("stellentyp", "werkstudent", -8, 1),
                # Remote
                ("remote", "remote", 2, 0),
                ("remote", "hybrid", 1, 0),
                ("remote", "vor_ort", -2, 0),
                ("remote", "unbekannt", 0, 0),
                # Entfernung Festanstellung (km-Stufen)
                ("entfernung_fest", "30", 0, 0),
                ("entfernung_fest", "50", -2, 0),
                ("entfernung_fest", "80", -5, 0),
                ("entfernung_fest", "999", -8, 0),
                # Entfernung Freelance (km-Stufen)
                ("entfernung_freelance", "100", 0, 0),
                ("entfernung_freelance", "200", 0, 0),
                ("entfernung_freelance", "999", -1, 0),
                # Gehalt (pro 10% Abweichung)
                ("gehalt", "pro_10_prozent", 1, 0),
                # Schwellenwert
                ("schwellenwert", "auto_ignore", 0, 0),
            ]
            for dim, sub, val, ign in _scoring_defaults:
                try:
                    conn.execute(
                        "INSERT OR IGNORE INTO scoring_config "
                        "(profile_id, dimension, sub_key, value, ignore_flag, created_at) "
                        "VALUES ('', ?, ?, ?, ?, ?)",
                        (dim, sub, val, ign, _now())
                    )
                except Exception:
                    pass

            # 3. Quellen-Feld bei Bewerbungen (#173)
            for col_add in [
                ("applications", "source TEXT DEFAULT ''"),
                ("applications", "source_secondary TEXT DEFAULT ''"),
            ]:
                try:
                    conn.execute(f"ALTER TABLE {col_add[0]} ADD COLUMN {col_add[1]}")
                except Exception:
                    pass

            # 4. Blacklist bereinigen (#168): dismiss_pattern Einträge migrieren
            # Konvertiere generische dismiss_patterns zu keywords oder lösche sie
            try:
                _generic_patterns = {
                    "zu_junior", "zu_senior", "zu_weit_entfernt", "gehalt_zu_niedrig",
                    "falsches_fachgebiet", "unpassendes_arbeitsmodell", "firma_uninteressant",
                    "zeitarbeit", "befristet", "bereits_beworben", "sonstiges",
                    "duplikat",
                }
                dp_rows = conn.execute(
                    "SELECT id, value FROM blacklist WHERE type='dismiss_pattern'"
                ).fetchall()
                for dp in dp_rows:
                    val = dp["value"].lower().strip()
                    if val in _generic_patterns:
                        # Generic reason — just delete, these belong in dismiss_reasons
                        conn.execute("DELETE FROM blacklist WHERE id=?", (dp["id"],))
                    elif len(val) > 40:
                        # Long free-text entry (e.g. duplicate descriptions) — delete
                        conn.execute("DELETE FROM blacklist WHERE id=?", (dp["id"],))
                    else:
                        # Short custom pattern — convert to keyword
                        conn.execute(
                            "UPDATE blacklist SET type='keyword' WHERE id=?", (dp["id"],)
                        )
            except Exception as e:
                logger.warning("Blacklist migration (dismiss_pattern): %s", e)

            logger.info("Migration v16->v17: Geocoding, Scoring-Config, Quellen, Blacklist-Bereinigung")

        if from_ver < 18:
            # v18: Gehaltsvorstellung pro Bewerbung (#203)
            try:
                conn.execute("ALTER TABLE applications ADD COLUMN gehaltsvorstellung TEXT DEFAULT ''")
            except Exception:
                pass
            logger.info("Migration v17->v18: applications.gehaltsvorstellung (#203)")

        if from_ver < 19:
            # v19: documents.linked_application_id INTEGER→TEXT (#242)
            # SQLite kann keine Spaltentypen aendern → Tabelle neu erstellen
            try:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS documents_new (
                        id TEXT PRIMARY KEY,
                        filename TEXT NOT NULL,
                        filepath TEXT,
                        doc_type TEXT DEFAULT 'sonstiges',
                        extracted_text TEXT,
                        linked_position_id TEXT REFERENCES positions(id) ON DELETE SET NULL,
                        linked_application_id TEXT REFERENCES applications(id) ON DELETE SET NULL,
                        profile_id TEXT,
                        extraction_status TEXT DEFAULT 'nicht_extrahiert',
                        last_extraction_at TEXT,
                        content_hash TEXT,
                        created_at TEXT
                    )
                """)
                conn.execute("""
                    INSERT OR IGNORE INTO documents_new
                    SELECT id, filename, filepath, doc_type, extracted_text,
                           linked_position_id, CAST(linked_application_id AS TEXT),
                           profile_id, extraction_status, last_extraction_at,
                           content_hash, created_at
                    FROM documents
                """)
                conn.execute("DROP TABLE documents")
                conn.execute("ALTER TABLE documents_new RENAME TO documents")
            except Exception as e:
                logger.warning("Migration v18->v19 documents: %s", e)
            logger.info("Migration v18->v19: documents.linked_application_id TEXT (#242)")

        if from_ver < 20:
            # v20: projects.customer_name + is_confidential (#246)
            try:
                conn.execute("ALTER TABLE projects ADD COLUMN customer_name TEXT")
            except Exception:
                pass
            try:
                conn.execute("ALTER TABLE projects ADD COLUMN is_confidential INTEGER DEFAULT 0")
            except Exception:
                pass
            try:
                conn.execute("ALTER TABLE jobs ADD COLUMN research_notes TEXT")
            except Exception:
                pass
            logger.info("Migration v19->v20: projects.customer_name, is_confidential (#246); jobs.research_notes (#240)")

        if from_ver < 21:
            # v21: Fix is_active for jobs with existing applications (#382, closes #375)
            try:
                fixed = conn.execute(
                    """UPDATE jobs SET is_active = 0, dismiss_reason = 'bewerbung_erstellt'
                    WHERE hash IN (SELECT job_hash FROM applications WHERE job_hash IS NOT NULL)
                    AND is_active = 1"""
                ).rowcount
                if fixed:
                    logger.info("Migration v20->v21: %d Jobs mit bestehenden Bewerbungen auf is_active=0 gesetzt (#382)", fixed)
            except Exception as e:
                logger.warning("Migration v20->v21: %s", e)
            logger.info("Migration v20->v21: is_active cleanup (#382)")

        if from_ver < 22:
            # v22: Add is_imported flag for distinguishing native vs imported applications (#368)
            try:
                conn.execute("ALTER TABLE applications ADD COLUMN is_imported INTEGER DEFAULT 0")
                logger.info("Migration v21->v22: is_imported Spalte hinzugefuegt (#368)")
            except Exception:
                pass  # Already exists

        if from_ver < 23:
            # v23: Calendar enhancements — nullable application_id, categories,
            # private entries, duration (#394, #417, #418, #419)
            try:
                conn.executescript("""
                    CREATE TABLE IF NOT EXISTS application_meetings_new (
                        id TEXT PRIMARY KEY,
                        application_id TEXT REFERENCES applications(id) ON DELETE CASCADE,
                        email_id TEXT REFERENCES application_emails(id) ON DELETE SET NULL,
                        profile_id TEXT,
                        title TEXT NOT NULL,
                        meeting_date TEXT NOT NULL,
                        meeting_end TEXT,
                        location TEXT,
                        meeting_url TEXT,
                        meeting_type TEXT DEFAULT 'interview',
                        platform TEXT,
                        ics_data TEXT,
                        notes TEXT,
                        status TEXT DEFAULT 'geplant',
                        is_private INTEGER DEFAULT 0,
                        duration_minutes INTEGER,
                        category_id TEXT,
                        created_at TEXT
                    );

                    INSERT OR IGNORE INTO application_meetings_new
                        (id, application_id, email_id, profile_id, title, meeting_date,
                         meeting_end, location, meeting_url, meeting_type, platform,
                         ics_data, notes, status, is_private, duration_minutes,
                         category_id, created_at)
                    SELECT id, application_id, email_id, profile_id, title, meeting_date,
                           meeting_end, location, meeting_url, meeting_type, platform,
                           ics_data, notes, status, 0, NULL, NULL, created_at
                    FROM application_meetings;

                    DROP TABLE IF EXISTS application_meetings;
                    ALTER TABLE application_meetings_new RENAME TO application_meetings;

                    CREATE INDEX IF NOT EXISTS idx_meetings_app ON application_meetings(application_id);
                    CREATE INDEX IF NOT EXISTS idx_meetings_date ON application_meetings(meeting_date, status);

                    CREATE TABLE IF NOT EXISTS meeting_categories (
                        id TEXT PRIMARY KEY,
                        profile_id TEXT,
                        name TEXT NOT NULL,
                        color TEXT DEFAULT '#3b82f6',
                        show_in_stats INTEGER DEFAULT 1,
                        is_system INTEGER DEFAULT 0,
                        created_at TEXT
                    );
                """)
                logger.info("Migration v22->v23: calendar enhancements (#394, #417, #418)")
            except Exception as exc:
                logger.warning("Migration v22->v23 partial: %s", exc)

        if from_ver < 24:
            # v24: Veröffentlichungsdatum für Stellen (#434)
            try:
                conn.execute("ALTER TABLE jobs ADD COLUMN veroeffentlicht_am TEXT")
                logger.info("Migration v23->v24: veroeffentlicht_am Spalte hinzugefuegt (#434)")
            except Exception:
                pass  # Already exists

        if from_ver < 25:
            # v25: Projekt-Zeitraeume (#442), Scraper-URL-Flag (#436), Health-Tracking (#432)
            for col, table in [
                ("start_date TEXT", "projects"),
                ("end_date TEXT", "projects"),
                ("is_search_url INTEGER DEFAULT 0", "jobs"),
            ]:
                try:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col}")
                except Exception:
                    pass
            conn.execute("""
                CREATE TABLE IF NOT EXISTS scraper_health (
                    scraper_name TEXT PRIMARY KEY,
                    last_run TEXT,
                    last_success TEXT,
                    last_error TEXT,
                    consecutive_failures INTEGER DEFAULT 0,
                    total_runs INTEGER DEFAULT 0,
                    total_successes INTEGER DEFAULT 0,
                    avg_time_s REAL DEFAULT 0,
                    is_active INTEGER DEFAULT 1
                )
            """)
            logger.info("Migration v24->v25: projects.start_date/end_date (#442), "
                        "jobs.is_search_url (#436), scraper_health (#432)")

        if from_ver < 26:
            # v26: final_salary fuer abgeschlossene Bewerbungen (#460 / v1.5.7)
            try:
                conn.execute("ALTER TABLE applications ADD COLUMN final_salary TEXT DEFAULT ''")
            except Exception:
                pass
            logger.info("Migration v25->v26: applications.final_salary (#460)")

        if from_ver < 27:
            # v27: scraper_health-Wahrheit (#499 / v1.6.0-beta.14):
            # ok+0-Treffer wird als "silent" getrackt, damit stumme Quellen
            # (Indeed, XING & Co. die status=ok mit count=0 melden) erkannt
            # und nach mehreren Stille-Laeufen automatisch deaktiviert werden.
            for col in (
                "last_count INTEGER DEFAULT 0",
                "last_status_detail TEXT",
                "consecutive_silent INTEGER DEFAULT 0",
            ):
                try:
                    conn.execute(f"ALTER TABLE scraper_health ADD COLUMN {col}")
                except Exception:
                    pass
            logger.info("Migration v26->v27: scraper_health.last_count/"
                        "last_status_detail/consecutive_silent (#499)")

        if from_ver < 28:
            # v28: Skill-Datenmodell-Erweiterung (#511 / v1.6.0-beta.22):
            # - start_year/end_year statt nur "seit". end_year=NULL = laeuft noch.
            # - level_current zusaetzlich zu level (= peak). NULL = identisch
            #   mit peak (durchgehend genutzt). Wenn end_year gesetzt,
            #   typischerweise level_current < peak.
            for col in (
                "start_year INTEGER",
                "end_year INTEGER",
                "level_current INTEGER",
            ):
                try:
                    conn.execute(f"ALTER TABLE skills ADD COLUMN {col}")
                except Exception:
                    pass
            # Bestehende Daten migrieren: start_year aus last_used_year-years_experience
            # ableiten (wenn beide vorhanden), sonst keine Aenderung.
            try:
                conn.execute("""
                    UPDATE skills
                    SET start_year = last_used_year - years_experience
                    WHERE start_year IS NULL
                      AND last_used_year IS NOT NULL
                      AND years_experience IS NOT NULL
                      AND years_experience > 0
                """)
            except Exception:
                pass
            logger.info("Migration v27->v28: skills.start_year/end_year/"
                        "level_current (#511)")

        if from_ver < 29:
            # v29 / #530 v1.6.4: applications.has_reached_interview Flag.
            # Vorher zaehlte die Statistik nur den AKTUELLEN Status — Interviews
            # die in 'abgelehnt' oder 'abgelaufen' rutschten verschwanden aus
            # den Zahlen. Das verzerrte Track-Record-Statistiken (User-Issue:
            # statt 7 Interviews wurden nur 1 angezeigt).
            try:
                conn.execute(
                    "ALTER TABLE applications ADD COLUMN has_reached_interview INTEGER DEFAULT 0"
                )
            except Exception:
                pass
            # Backfill aus application_events: alle Bewerbungen die jemals
            # einen 'interview*'-Status hatten kriegen das Flag.
            try:
                conn.execute("""
                    UPDATE applications
                    SET has_reached_interview = 1
                    WHERE id IN (
                        SELECT DISTINCT application_id
                        FROM application_events
                        WHERE status LIKE 'interview%'
                           OR status = 'zweitgespraech'
                           OR status = 'angebot'
                           OR status = 'angenommen'
                    )
                """)
                # Plus: aktueller Status ist Interview-Stufe oder darueber
                conn.execute("""
                    UPDATE applications
                    SET has_reached_interview = 1
                    WHERE status IN ('interview', 'zweitgespraech',
                                     'interview_abgeschlossen',
                                     'angebot', 'angenommen')
                """)
            except Exception as exc:
                logger.warning("Backfill has_reached_interview teilweise fehlgeschlagen: %s", exc)
            logger.info("Migration v28->v29: applications.has_reached_interview (#530)")

        if from_ver < 30:
            # v30 / #553 v1.6.5: Trefferzaehlung pro Scraper aufschluesseln.
            # last_count war ambig: Roh-Zahl vom Scraper? Nach Filter? Neu in DB?
            # Wir behalten last_count als raw und ergaenzen filtered/new fuer
            # Diagnose-Transparenz.
            for col in (
                "last_filtered_count INTEGER DEFAULT 0",
                "last_new_count INTEGER DEFAULT 0",
            ):
                try:
                    conn.execute(f"ALTER TABLE scraper_health ADD COLUMN {col}")
                except Exception:
                    pass
            logger.info("Migration v29->v30: scraper_health.last_filtered_count/"
                        "last_new_count (#553)")

        if from_ver < 31:
            # v31 / #574 v1.6.9: Hash-Format vereinheitlichen.
            # Vorher gab es zwei Formate in der jobs-Tabelle:
            #   Format A (alt):  hash = '33c272d736ba'                 # nackter Hash
            #   Format B (neu):  hash = '{profile_id}:33c272d736ba'    # scoped
            # stellen_anzeigen() matchte nur Format B → 35 Alteintraege wurden
            # unterschlagen. Migration: alle Format-A-Eintraege auf Format B
            # umstellen, sofern sie eine profile_id haben.
            #
            # Wichtig: applications.job_hash ist FK auf jobs.hash mit ON DELETE
            # SET NULL — das greift nicht bei UPDATE. Deshalb FK temporaer
            # deaktivieren und beide Tabellen synchron updaten.
            migrated_jobs = 0
            try:
                conn.execute("PRAGMA foreign_keys=OFF")
                cur1 = conn.execute(
                    "UPDATE jobs SET hash = profile_id || ':' || hash "
                    "WHERE hash NOT LIKE '%:%' AND profile_id IS NOT NULL AND profile_id != ''"
                )
                migrated_jobs = cur1.rowcount
                # applications.job_hash mit-migrieren (nur dort wo es Sinn macht)
                conn.execute(
                    "UPDATE applications SET job_hash = profile_id || ':' || job_hash "
                    "WHERE job_hash IS NOT NULL AND job_hash != '' AND job_hash NOT LIKE '%:%' "
                    "AND profile_id IS NOT NULL AND profile_id != ''"
                )
                conn.commit()
            except Exception as exc:
                migrated_jobs = -1
                logger.warning("Hash-Migration fehlgeschlagen: %s", exc)
            finally:
                conn.execute("PRAGMA foreign_keys=ON")

            # v31 / #574 Fix 2: dismiss_reason Format vereinheitlichen.
            # Mal als String "falsches_fachgebiet", mal als JSON
            # '["falsches_fachgebiet","duplikat"]'. Wir migrieren alle plain
            # strings auf JSON-Array-Format. Reader-Code akzeptiert weiter
            # beide Formate als Sicherheitsgurt.
            migrated_reasons = 0
            try:
                rows = conn.execute(
                    "SELECT hash, dismiss_reason FROM jobs "
                    "WHERE dismiss_reason IS NOT NULL AND dismiss_reason != '' "
                    "AND dismiss_reason NOT LIKE '[%]'"
                ).fetchall()
                for r in rows:
                    raw = r["dismiss_reason"]
                    # Bereits JSON? skip
                    if raw.startswith("["):
                        continue
                    new_val = json.dumps([raw], ensure_ascii=False)
                    conn.execute(
                        "UPDATE jobs SET dismiss_reason=? WHERE hash=?",
                        (new_val, r["hash"]),
                    )
                    migrated_reasons += 1
            except Exception as exc:
                logger.warning("dismiss_reason-Migration fehlgeschlagen: %s", exc)

            logger.info(
                "Migration v30->v31: hash-Format=%d Eintraege migriert, "
                "dismiss_reason=%d normalisiert (#574)",
                migrated_jobs, migrated_reasons,
            )

        if from_ver < 32:
            # v32 / #577 v1.7.0-beta.2: Stilarchiv fuer Anschreiben/Lebenslauf.
            # Tabelle versions speichert Texte mit Metadaten — beim Erstellen
            # einer neuen Version werden die letzten N als Kontext fuer Claude
            # mitgegeben. Verlinkung optional zur Bewerbung (fuer Erfolgs-
            # Markierung: hat dieses Anschreiben ein Interview ausgeloest?).
            try:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS document_versions (
                        id TEXT PRIMARY KEY,
                        profile_id TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        title TEXT,
                        content TEXT NOT NULL,
                        word_count INTEGER DEFAULT 0,
                        application_id TEXT,
                        outcome TEXT,
                        created_at TEXT NOT NULL,
                        notes TEXT
                    )
                """)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_document_versions_profile_kind "
                    "ON document_versions(profile_id, kind, created_at DESC)"
                )
                conn.commit()
            except Exception as exc:
                logger.warning("document_versions-Migration fehlgeschlagen: %s", exc)
            logger.info("Migration v31->v32: document_versions-Tabelle (#577)")

        if from_ver < 33:
            # v33 / #563 v1.7.0-beta.4: Kontaktdatenbank.
            # Personen als zentrale Entitaet mit Historie ueber Bewerbungen,
            # Stellen, Mails und Meetings. Rollen als JSON-Array Tags
            # (recruiter, hiring_manager, interviewer, hr, kollege, mentor, ...).
            try:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS contacts (
                        id TEXT PRIMARY KEY,
                        profile_id TEXT NOT NULL,
                        full_name TEXT NOT NULL,
                        email TEXT,
                        phone TEXT,
                        linkedin_url TEXT,
                        company TEXT,
                        position TEXT,
                        tags TEXT,
                        notes TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT
                    )
                """)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_contacts_profile ON contacts(profile_id)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_contacts_email ON contacts(email)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_contacts_company ON contacts(company)"
                )
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS contact_links (
                        id TEXT PRIMARY KEY,
                        contact_id TEXT NOT NULL,
                        target_kind TEXT NOT NULL,
                        target_id TEXT NOT NULL,
                        role TEXT,
                        notes TEXT,
                        created_at TEXT NOT NULL,
                        FOREIGN KEY (contact_id) REFERENCES contacts(id) ON DELETE CASCADE
                    )
                """)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_contact_links_contact "
                    "ON contact_links(contact_id)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_contact_links_target "
                    "ON contact_links(target_kind, target_id)"
                )
                conn.commit()
            except Exception as exc:
                logger.warning("contacts-Migration fehlgeschlagen: %s", exc)
            logger.info("Migration v32->v33: contacts + contact_links (#563)")

        if from_ver < 34:
            # v34 / #472 + #572 v1.7.0-beta.5: n:m Bewerbung-Stelle +
            # Skill-Zeitraum-Splitting.
            #
            # n:m Bewerbung-Stelle: applications.job_hash bleibt erhalten als
            # 'primary' (Backwards-Compat); zusaetzlich application_jobs als
            # Junction. Bestand wird migriert: jeder application mit job_hash
            # bekommt einen Eintrag in application_jobs.
            try:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS application_jobs (
                        id TEXT PRIMARY KEY,
                        application_id TEXT NOT NULL,
                        job_hash TEXT NOT NULL,
                        version_label TEXT,
                        is_primary INTEGER DEFAULT 0,
                        added_at TEXT NOT NULL,
                        UNIQUE(application_id, job_hash)
                    )
                """)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_application_jobs_app "
                    "ON application_jobs(application_id)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_application_jobs_job "
                    "ON application_jobs(job_hash)"
                )
                # Bestand migrieren
                migrated_aj = 0
                rows = conn.execute(
                    "SELECT id, job_hash FROM applications "
                    "WHERE job_hash IS NOT NULL AND job_hash != ''"
                ).fetchall()
                for r in rows:
                    aj_id = _gen_id()
                    try:
                        conn.execute(
                            "INSERT OR IGNORE INTO application_jobs "
                            "(id, application_id, job_hash, is_primary, added_at) "
                            "VALUES (?, ?, ?, 1, ?)",
                            (aj_id, r["id"], r["job_hash"], _now())
                        )
                        migrated_aj += 1
                    except Exception:
                        pass
                conn.commit()
                logger.info("Migration v33->v34: application_jobs Junction angelegt, "
                            "%d Bestands-Verknuepfungen migriert (#472)", migrated_aj)
            except Exception as exc:
                logger.warning("application_jobs-Migration fehlgeschlagen: %s", exc)

            # Skill-Zeitraeume: skill_periods erlaubt diskontinuierliche
            # Zeitraeume pro Skill. skills.start_year/end_year aus v28
            # bleiben unveraendert — werden bei Existenz nach skill_periods
            # gespiegelt.
            try:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS skill_periods (
                        id TEXT PRIMARY KEY,
                        skill_id TEXT NOT NULL,
                        start_year INTEGER,
                        end_year INTEGER,
                        level_at_period INTEGER,
                        notes TEXT,
                        created_at TEXT,
                        FOREIGN KEY (skill_id) REFERENCES skills(id) ON DELETE CASCADE
                    )
                """)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_skill_periods_skill "
                    "ON skill_periods(skill_id)"
                )
                # Bestand spiegeln
                migrated_sp = 0
                try:
                    rows = conn.execute(
                        "SELECT id, start_year, end_year, level FROM skills "
                        "WHERE start_year IS NOT NULL"
                    ).fetchall()
                    for r in rows:
                        sp_id = _gen_id()
                        try:
                            conn.execute(
                                "INSERT INTO skill_periods "
                                "(id, skill_id, start_year, end_year, level_at_period, created_at) "
                                "VALUES (?, ?, ?, ?, ?, ?)",
                                (sp_id, r["id"], r["start_year"],
                                 r["end_year"], r["level"], _now())
                            )
                            migrated_sp += 1
                        except Exception:
                            pass
                    conn.commit()
                except Exception:
                    pass
                logger.info("Migration v33->v34: skill_periods angelegt, "
                            "%d Bestands-Zeitraeume migriert (#572)", migrated_sp)
            except Exception as exc:
                logger.warning("skill_periods-Migration fehlgeschlagen: %s", exc)

        if from_ver < 35:
            # v35 / #568 v1.7.0-beta.6: Bewerbungsaufwand erfassen.
            # Erweitert application_meetings um Vorbereitungszeit, Runden-
            # Zaehler, Reise-Daten. Neue Tabelle application_costs fuer
            # versteckte Kosten (Tool-Abos, Pruefungen, etc.).
            for col in (
                "runde_nr INTEGER",
                "vorbereitungszeit_min INTEGER",
                "reise_modus TEXT",
                "reisekosten_brutto REAL",
                "reisekosten_erstattet REAL",
            ):
                try:
                    conn.execute(f"ALTER TABLE application_meetings ADD COLUMN {col}")
                except Exception:
                    pass
            try:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS application_costs (
                        id TEXT PRIMARY KEY,
                        application_id TEXT,
                        profile_id TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        amount REAL NOT NULL,
                        description TEXT,
                        incurred_at TEXT,
                        created_at TEXT NOT NULL
                    )
                """)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_application_costs_app "
                    "ON application_costs(application_id)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_application_costs_profile "
                    "ON application_costs(profile_id)"
                )
                conn.commit()
            except Exception as exc:
                logger.warning("application_costs-Migration fehlgeschlagen: %s", exc)
            logger.info("Migration v34->v35: application_meetings erweitert + "
                        "application_costs (#568)")

        if from_ver < 36:
            # v36 / #526 v1.7.0-beta.16: Bundesagentur-URLs reparieren.
            # Bestand-Daten haben URLs der Form
            # `https://www.arbeitsagentur.de/jobsuche/suche?id={refnr}` —
            # die landen auf der Suchergebnis-Seite, nicht der Stellen-
            # anzeige. Korrekt waere `/jobsuche/jobdetail/{refnr}`.
            # Der Scraper-Code ist seit beta.7 korrekt; diese Migration
            # bringt den Bestand auf den neuen Stand.
            try:
                cur = conn.execute(
                    "UPDATE jobs "
                    "SET url = REPLACE(url, "
                    "  'arbeitsagentur.de/jobsuche/suche?id=', "
                    "  'arbeitsagentur.de/jobsuche/jobdetail/') "
                    "WHERE source='bundesagentur' "
                    "AND url LIKE '%arbeitsagentur.de/jobsuche/suche?id=%'"
                )
                migrated_count = cur.rowcount
                conn.commit()
                logger.info("Migration v35->v36: %d Bundesagentur-URLs "
                            "auf jobdetail-Format umgestellt (#526).",
                            migrated_count)
            except Exception as exc:
                logger.warning("Bundesagentur-URL-Migration fehlgeschlagen: %s", exc)

        if from_ver < 37:
            # v37 / v1.7.0-beta.20: Status-Hygiene-Migration.
            # Bestand enthielt undefinierte Status-Werte:
            #   warte_auf_rueckmeldung -> eingangsbestaetigung
            #     (User-Vorgabe: semantisch identisch)
            #   abgesagt -> abgelaufen
            #     (User-Vorgabe: meist Auto-Verfall, nicht Eigen-Rueckzug)
            # Plus: ein application_event pro Migration als Audit-Trail.
            try:
                migrated = []
                for old, new, note in (
                    ("warte_auf_rueckmeldung", "eingangsbestaetigung",
                     "Auto-Migration v37: warte_auf_rueckmeldung -> eingangsbestaetigung"),
                    ("abgesagt", "abgelaufen",
                     "Auto-Migration v37: abgesagt -> abgelaufen"),
                ):
                    affected = conn.execute(
                        "SELECT id FROM applications WHERE status=?", (old,)
                    ).fetchall()
                    for r in affected:
                        conn.execute(
                            "UPDATE applications SET status=?, updated_at=? WHERE id=?",
                            (new, _now(), r[0])
                        )
                        try:
                            conn.execute(
                                "INSERT INTO application_events "
                                "(application_id, status, event_date, notes) "
                                "VALUES (?, ?, ?, ?)",
                                (r[0], new, _now(), note)
                            )
                        except Exception:
                            pass
                    if affected:
                        migrated.append(f"{old}->{new}: {len(affected)}")
                conn.commit()
                if migrated:
                    logger.info("Migration v36->v37 (Status-Hygiene): %s",
                                "; ".join(migrated))
                else:
                    logger.info("Migration v36->v37: keine alten Status-Werte gefunden")
            except Exception as exc:
                logger.warning("Status-Hygiene-Migration fehlgeschlagen: %s", exc)

        if from_ver < 38:
            # v38 / v1.7.0-beta.26: Lern-System-Foundation (#594 Stufe 1).
            # `user_activity_events` sammelt UI-Klicks, Tab-Wechsel, Scroll,
            # Verweildauer, Workflow-Abbrueche. `learning_insights` speichert
            # aggregierte Erkenntnisse (Top-3-dismiss-Reasons, Anti-Patterns).
            # `app_version` ermoeglicht Update-Reset.
            try:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS user_activity_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        profile_id TEXT,
                        event_type TEXT NOT NULL,
                        entity_type TEXT,
                        entity_id TEXT,
                        page TEXT,
                        action TEXT,
                        metadata_json TEXT DEFAULT '{}',
                        session_id TEXT,
                        app_version TEXT,
                        timestamp TEXT NOT NULL
                    )
                """)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_uae_profile_ts "
                    "ON user_activity_events(profile_id, timestamp DESC)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_uae_event_type "
                    "ON user_activity_events(event_type, timestamp DESC)"
                )
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS learning_insights (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        profile_id TEXT,
                        kind TEXT NOT NULL,
                        scope TEXT,
                        title TEXT NOT NULL,
                        details_json TEXT DEFAULT '{}',
                        score REAL DEFAULT 0.0,
                        observed_count INTEGER DEFAULT 1,
                        first_seen_at TEXT NOT NULL,
                        last_seen_at TEXT NOT NULL,
                        app_version_at_creation TEXT,
                        is_active INTEGER DEFAULT 1,
                        is_shared INTEGER DEFAULT 0,
                        dismissed_at TEXT
                    )
                """)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_li_profile_active "
                    "ON learning_insights(profile_id, is_active, last_seen_at DESC)"
                )
                conn.commit()
                logger.info("Migration v37->v38: Lern-System-Tabellen "
                            "(user_activity_events + learning_insights) angelegt")
            except Exception as exc:
                logger.warning("Lern-System-Migration fehlgeschlagen: %s", exc)

        if from_ver < 39:
            # v39 / v1.7.0-beta.32 (#564): portal_search_profiles —
            # portal-spezifische Suchbegriffe + Filter + "nicht-verwenden"-
            # Liste. Wird von Chrome-Extension-Quellen (LinkedIn, XING,
            # StepStone) genutzt um die naive `keywords_muss`-Suche durch
            # erprobte Such-Idiosynkrasien zu ersetzen.
            try:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS portal_search_profiles (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        profile_id TEXT,
                        portal TEXT NOT NULL,
                        primaere_suchen_json TEXT DEFAULT '[]',
                        sekundaere_suchen_json TEXT DEFAULT '[]',
                        nicht_verwenden_json TEXT DEFAULT '[]',
                        notizen TEXT DEFAULT '',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        UNIQUE(profile_id, portal)
                    )
                """)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_psp_profile_portal "
                    "ON portal_search_profiles(profile_id, portal)"
                )
                conn.commit()
                logger.info("Migration v38->v39: portal_search_profiles angelegt")
            except Exception as exc:
                logger.warning("Such-Profile-Migration fehlgeschlagen: %s", exc)

        if from_ver < 41:
            # v41 / v1.7.0-beta.37 (#599): Elwosa — Live-Statusanzeige
            # mit eigener Persoenlichkeit. elwosa_messages haelt den
            # Stream pro Profil, elwosa_pending_lines die von Claude
            # vorgeschlagenen aber noch nicht vom User genehmigten Linien.
            try:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS elwosa_messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        profile_id TEXT,
                        content TEXT NOT NULL,
                        trigger_kind TEXT,
                        trigger_ref TEXT,
                        cluster TEXT,
                        created_at TEXT NOT NULL,
                        read_at TEXT,
                        is_dismissed INTEGER DEFAULT 0
                    )
                """)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_em_profile_ts "
                    "ON elwosa_messages(profile_id, created_at DESC)"
                )
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS elwosa_pending_lines (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        profile_id TEXT,
                        cluster TEXT NOT NULL,
                        trigger_kind TEXT NOT NULL,
                        content TEXT NOT NULL,
                        suggested_at TEXT NOT NULL,
                        approved_at TEXT,
                        rejected_at TEXT
                    )
                """)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_epl_profile "
                    "ON elwosa_pending_lines(profile_id, suggested_at DESC)"
                )
                conn.commit()
                logger.info("Migration v40->v41: Elwosa-Tabellen "
                            "(elwosa_messages + elwosa_pending_lines) angelegt")
            except Exception as exc:
                logger.warning("Elwosa-Migration fehlgeschlagen: %s", exc)

        if from_ver < 43:
            # v43 / v1.7.0-beta.49 (#464): Post-Interview-Reflexion.
            # Strukturierter Fragebogen nach Interview, fuer spaetere
            # Wiederverwendung beim naechsten Interview (Pre-Stufe von
            # #452 Interview-Training-Arc).
            try:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS interview_reflections (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        application_id TEXT NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
                        profile_id TEXT,
                        was_lief_gut TEXT,
                        was_lief_schlecht TEXT,
                        was_war_ueberraschend TEXT,
                        gefuehl INTEGER,
                        next_steps TEXT,
                        wiederverwendbare_antwort TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT
                    )
                """)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_ir_app "
                    "ON interview_reflections(application_id)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_ir_profile "
                    "ON interview_reflections(profile_id)"
                )
                conn.commit()
                logger.info("Migration v42->v43: interview_reflections angelegt")
            except Exception as exc:
                logger.warning("Reflexions-Migration fehlgeschlagen: %s", exc)

        if from_ver < 42:
            # v42 / v1.7.0-beta.39 (#608): Kontakt-Kategorien als eigene
            # Entity mit Farben. tags-Feld in contacts bleibt erhalten und
            # wird als Slug-Liste (CSV) interpretiert. Beim Lesen werden
            # Slugs zu Categories aufgeloest.
            try:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS contact_categories (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        profile_id TEXT,
                        name TEXT NOT NULL,
                        slug TEXT NOT NULL,
                        color TEXT NOT NULL,
                        sort_order INTEGER DEFAULT 0,
                        is_system INTEGER DEFAULT 0,
                        created_at TEXT NOT NULL,
                        updated_at TEXT,
                        UNIQUE(profile_id, slug)
                    )
                """)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_cc_profile "
                    "ON contact_categories(profile_id)"
                )
                # contacts.pending_bucket fuer Auto-Import-Vorschlaege
                # (#606): Kontakte die LLM extrahiert hat, die User noch
                # genehmigen muss. Statt eigener Tabelle ein Flag auf
                # contacts (Approval-Workflow ist genauso effektiv).
                try:
                    conn.execute(
                        "ALTER TABLE contacts ADD COLUMN is_pending INTEGER DEFAULT 0"
                    )
                except Exception:
                    pass
                try:
                    conn.execute(
                        "ALTER TABLE contacts ADD COLUMN extracted_from TEXT"
                    )
                except Exception:
                    pass
                conn.commit()
                logger.info("Migration v41->v42: contact_categories + "
                            "is_pending angelegt")
            except Exception as exc:
                logger.warning("Kategorien-Migration fehlgeschlagen: %s", exc)

        if from_ver < 40:
            # v40 / v1.7.0-beta.33 (#590 Aufgabe C): Robustheit-Upgrade.
            # scraper_health bekommt:
            # - reactivate_at: Zeitpunkt fuer naechsten Probe-Run nach
            #   Auto-Deaktivierung. NULL=kein Probe geplant.
            # - reactivate_attempt: Zaehler fuer exponential Backoff
            #   (24h, 48h, 72h, 168h).
            # - retry_after: respektiert HTTP-429 Retry-After-Header.
            for col in (
                "reactivate_at TEXT",
                "reactivate_attempt INTEGER DEFAULT 0",
                "retry_after TEXT",
            ):
                try:
                    conn.execute(
                        f"ALTER TABLE scraper_health ADD COLUMN {col}"
                    )
                except Exception:
                    pass
            conn.commit()
            logger.info("Migration v39->v40: scraper_health Auto-Reactivate-Felder")

        if from_ver < 44:
            # v44 / v1.7.0-beta.79 (#657, E16): Dokument-Lifecycle
            # Orthogonale Spalte zum extraction_status:
            #   aktiv      = Default, taucht im analyse_plan_erstellen() auf
            #   archiviert = manuell ausgeblendet (Rauschen, erledigte Korrespondenz)
            #   veraltet   = auto-gesetzt wenn ausschliesslich verknuepfte
            #                Bewerbung auf abgelehnt/abgelaufen/zurueckgezogen geht
            # Default-Filter "nur aktiv" in den drei Analyse-Ansichten;
            # archiv=True zeigt alles.
            try:
                conn.execute(
                    "ALTER TABLE documents ADD COLUMN lifecycle TEXT NOT NULL DEFAULT 'aktiv'"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_documents_lifecycle "
                    "ON documents(lifecycle, profile_id)"
                )
                # Defensive: alle bestehenden Eintraege explizit auf 'aktiv'
                # setzen, falls SQLite den Default bei ALTER nicht durchzieht
                # (variiert zwischen SQLite-Versionen).
                conn.execute(
                    "UPDATE documents SET lifecycle='aktiv' "
                    "WHERE lifecycle IS NULL OR lifecycle=''"
                )
                conn.commit()
                logger.info("Migration v43->v44: documents.lifecycle + Index angelegt")
            except Exception as exc:
                logger.warning("Lifecycle-Migration fehlgeschlagen: %s", exc)

        if from_ver < 45:
            # v45 / v1.7.0-beta.85 (#666 D19): Generisches Task-System pro
            # Bewerbung. Eigene Tabelle, NICHT generalisierte follow_ups —
            # damit der bestehende Nachfass-Flow nicht touched wird.
            #
            # `typ`-Werte: custom | nachfass | termin | vorbereitung
            # `status`: offen | erledigt | hinfaellig
            #
            # Plus: v45 (#663 Teil 1 / C20): dismiss_reasons.is_active
            # damit der User Gruende deaktivieren kann ohne sie zu loeschen
            # (Statistik bleibt erhalten).
            try:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS tasks (
                        id TEXT PRIMARY KEY,
                        application_id TEXT NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
                        profile_id TEXT,
                        typ TEXT NOT NULL DEFAULT 'custom',
                        titel TEXT NOT NULL,
                        beschreibung TEXT,
                        faellig_am TEXT,
                        status TEXT NOT NULL DEFAULT 'offen',
                        erledigt_am TEXT,
                        notiz TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT
                    )
                """)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_tasks_app "
                    "ON tasks(application_id)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_tasks_status "
                    "ON tasks(status, faellig_am)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_tasks_profile "
                    "ON tasks(profile_id, status)"
                )
                conn.commit()
                logger.info("Migration v44->v45: tasks-Tabelle angelegt (#666 D19)")
            except Exception as exc:
                logger.warning("Tasks-Migration fehlgeschlagen: %s", exc)

            # C20: dismiss_reasons.is_active (Standard 1 = aktiv)
            try:
                conn.execute(
                    "ALTER TABLE dismiss_reasons ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1"
                )
                conn.execute(
                    "UPDATE dismiss_reasons SET is_active=1 WHERE is_active IS NULL"
                )
                conn.commit()
                logger.info("Migration v44->v45: dismiss_reasons.is_active angelegt (#663 C20)")
            except Exception as exc:
                logger.warning("dismiss_reasons.is_active-Migration: %s", exc)

        if from_ver < 46:
            # v46 / v1.7.0-beta.98 (#674): Dedizierte research_notes-Tabelle
            # fuer strukturierte Recherche-Eintraege (Kategorie + Datum + Text),
            # gebunden an eine Bewerbung ODER eine Stelle (n:m, #472). Loest die
            # Sammeltopf-Kollision aus #672 (Recherche landete in fit_analyse)
            # und macht #673 (Anzeige aller Recherchen) zu einer einfachen Query.
            #
            # WICHTIG: Tabelle `research_notes` ist NICHT die Spalte
            # `jobs.research_notes` (freier Firmen-Recherche-Notizblock auf der
            # Stelle, manuell im UI editierbar). Beide existieren parallel.
            try:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS research_notes (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        profile_id TEXT,
                        bewerbung_id TEXT,
                        job_hash TEXT,
                        kategorie TEXT NOT NULL DEFAULT 'allgemein',
                        text TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT
                    )
                """)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_research_notes_bewerbung "
                    "ON research_notes(bewerbung_id)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_research_notes_job "
                    "ON research_notes(job_hash)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_research_notes_profile "
                    "ON research_notes(profile_id)"
                )
                conn.commit()
                logger.info("Migration v45->v46: research_notes-Tabelle angelegt (#674)")
            except Exception as exc:
                logger.warning("research_notes-Migration fehlgeschlagen: %s", exc)

        if from_ver < 47:
            # v47 / v1.7.0-beta.106 (#720): Scraper-Fehlerklasse. Speichert die
            # Klasse des letzten Fehlers (tot/blockiert/server_weg/kaputt), damit
            # die Reaktion (#721) zur Fehlerart passt — temporaere Fehler werden
            # pausiert-mit-Probe statt hart deaktiviert. Rein additiv.
            try:
                conn.execute("ALTER TABLE scraper_health ADD COLUMN error_class TEXT")
            except Exception:
                pass
            logger.info("Migration v46->v47: scraper_health.error_class (#720)")

        if from_ver < 48:
            # v48 / v1.7.0-beta.107 (#698): Hochschulabschluss-Malus als
            # sichtbarer Scoring-Regler (Default -2). Rein additiv — der Wert
            # galt vorher hart codiert, jetzt ist er konfigurierbar/ignorierbar.
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO scoring_config "
                    "(profile_id, dimension, sub_key, value, ignore_flag, created_at) "
                    "VALUES ('', 'hochschulabschluss', 'fehlt', -2, 0, ?)",
                    (_now(),)
                )
            except Exception:
                pass
            logger.info("Migration v47->v48: scoring_config hochschulabschluss/fehlt (#698)")

        if from_ver < 49:
            # v49 / v1.8.0-beta.0 (#751, I10): Status-Tabelle fuer optionale
            # nachinstallierbare Komponenten (Tesseract-OCR, spaeter
            # Playwright). Die Komponenten-DEFINITIONEN leben im Code
            # (services/components.py) — hier nur der Installations-Zustand.
            # Rein additiv, kein Bestandsdaten-Umbau.
            try:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS components (
                        name TEXT PRIMARY KEY,
                        status TEXT NOT NULL DEFAULT 'nicht_installiert',
                        version TEXT DEFAULT '',
                        install_path TEXT DEFAULT '',
                        installed_at TEXT,
                        last_error TEXT DEFAULT '',
                        updated_at TEXT
                    )
                """)
            except Exception:
                pass
            logger.info("Migration v48->v49: components-Tabelle (#751, I10)")

        if from_ver < 50:
            # v50 / v1.8.0-beta.2: (a) plugins-Tabelle fuer gekoppelte
            # externe Plugins (J1/#504 — API-Key nur als sha256-Hash, der
            # Klartext wird genau einmal beim Pairing angezeigt);
            # (b) unveraenderlicher Beschreibungs-Snapshot auf jobs
            # (C23/#687 — schuetzt vor Offline-Gehen der URL und vor
            # Ueberschreiben durch spaetere schlechte Refetches).
            # Rein additiv.
            try:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS plugins (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        version TEXT DEFAULT '',
                        api_key_hash TEXT NOT NULL,
                        capabilities TEXT DEFAULT '[]',
                        manifest TEXT DEFAULT '{}',
                        ingest_api TEXT DEFAULT '^1',
                        created_at TEXT,
                        last_ingest_at TEXT,
                        last_ingest_info TEXT DEFAULT ''
                    )
                """)
            except Exception:
                pass
            for col, decl in (
                ("description_snapshot", "TEXT"),
                ("snapshot_at", "TEXT"),
                ("snapshot_source", "TEXT"),
            ):
                try:
                    conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} {decl}")
                except Exception:
                    pass
            logger.info("Migration v49->v50: plugins-Tabelle (#504 J1) + "
                        "jobs.description_snapshot (#687 C23)")

        if from_ver < 51:
            # v51 / v1.8.0-beta.4 (#525, J5): gelernte Newsletter-Quellen.
            # Der User markiert eine Mail EINMAL als Job-Newsletter — Sender-
            # Domain + Betreff-Muster landen hier, kuenftige Mails desselben
            # Absenders werden automatisch erkannt und extrahiert. Die
            # eingebauten Portal-Muster (StepStone, LinkedIn, XING, ...)
            # leben im Code (services/newsletter_service.py). Rein additiv.
            try:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS newsletter_sources (
                        id TEXT PRIMARY KEY,
                        label TEXT NOT NULL,
                        sender_pattern TEXT NOT NULL,
                        subject_pattern TEXT DEFAULT '',
                        created_at TEXT
                    )
                """)
            except Exception:
                pass
            logger.info("Migration v50->v51: newsletter_sources (#525 J5)")

        if from_ver < 52:
            # v52 / v1.8.0-beta.5 (Welle B): (a) scraper_runs — Append-Log
            # jedes Quellen-Laufs fuer die Langzeit-Auswertung (B25/#735;
            # scraper_health haelt nur den AKTUELLEN Stand); (b)
            # custom_sources — eigene Karriereseiten-URLs als
            # Handoff-Quellen (B16/#627, bewusst KEIN Auto-Scraping).
            # Rein additiv.
            try:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS scraper_runs (
                        id TEXT PRIMARY KEY,
                        scraper_name TEXT NOT NULL,
                        run_at TEXT NOT NULL,
                        state TEXT DEFAULT '',
                        count INTEGER DEFAULT 0,
                        new_count INTEGER DEFAULT 0,
                        time_s REAL DEFAULT 0,
                        error_class TEXT DEFAULT '',
                        detail TEXT DEFAULT ''
                    )
                """)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_scraper_runs_name "
                    "ON scraper_runs(scraper_name, run_at)")
            except Exception:
                pass
            try:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS custom_sources (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        url TEXT NOT NULL,
                        created_at TEXT,
                        last_check_at TEXT,
                        last_status TEXT DEFAULT ''
                    )
                """)
            except Exception:
                pass
            logger.info("Migration v51->v52: scraper_runs (#735 B25) + "
                        "custom_sources (#627 B16)")

        conn.execute(
            "UPDATE settings SET value=? WHERE key='schema_version'",
            (str(to_ver),)
        )
        conn.commit()

    # === Profile ===

    def get_active_profile_id(self) -> Optional[str]:
        """Get the ID of the currently active profile."""
        conn = self.connect()
        cur = conn.execute("SELECT id FROM profile WHERE is_active=1 LIMIT 1")
        row = cur.fetchone()
        return row["id"] if row else None

    def get_profile(self) -> Optional[dict]:
        """Get the currently active profile with all related data."""
        conn = self.connect()
        cur = conn.execute("SELECT * FROM profile WHERE is_active=1 LIMIT 1")
        row = cur.fetchone()
        if row is None:
            return None
        profile = dict(row)
        profile["preferences"] = json.loads(profile["preferences"] or "{}")
        profile["erfassung_fortschritt"] = json.loads(profile.get("erfassung_fortschritt") or "{}")
        pid = profile["id"]
        profile["positions"] = self._get_positions(pid)
        profile["education"] = self._get_education(pid)
        profile["skills"] = self._get_skills(pid)
        profile["documents"] = self._get_documents(pid)
        profile["suggested_job_titles"] = self.get_suggested_job_titles(pid)
        return profile

    def get_profiles(self) -> list:
        """List all profiles (for profile switching)."""
        conn = self.connect()
        rows = conn.execute(
            "SELECT id, name, email, is_active, created_at, updated_at FROM profile ORDER BY is_active DESC, updated_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    def switch_profile(self, profile_id: str) -> bool:
        """Activate a specific profile, deactivate all others."""
        conn = self.connect()
        exists = conn.execute("SELECT 1 FROM profile WHERE id=?", (profile_id,)).fetchone()
        if not exists:
            return False
        conn.execute("UPDATE profile SET is_active=0")
        conn.execute("UPDATE profile SET is_active=1 WHERE id=?", (profile_id,))
        conn.commit()
        return True

    def delete_profile(self, profile_id: str, delete_files: bool = True):
        """Loescht ein Profil und ALLE daran haengenden Daten (#1025).

        Bis v1.7.80 stand hier eine Liste von neun Tabellen. Am echten
        Bestand gemessen traegt die Datenbank **29 profilgebundene
        Tabellen** — 17 blieben als verwaiste Zeilen stehen, mit einer
        `profile_id`, die es nicht mehr gibt. Die Liste war nicht
        schlecht gepflegt, sie war der falsche Mechanismus: wer eine
        Tabelle anlegt, denkt nicht an das Loeschen.

        Die Bereiche kommen jetzt aus dem Schema
        (`services/loeschbereiche.py`), und ein Guard haelt jede Tabelle
        der Datenbank gegen die Bereichsliste.
        """
        from .services import loeschbereiche

        conn = self.connect()
        vorhanden = conn.execute(
            "SELECT 1 FROM profile WHERE id=?", (profile_id,)).fetchone()
        if not vorhanden:
            return False

        conn.execute("PRAGMA foreign_keys=OFF")
        try:
            # Kaputte job_hash="" zuerst (Altlast aus einem frueheren
            # Defekt) — sonst blockiert der leere String den Bezug.
            conn.execute(
                "UPDATE applications SET job_hash=NULL "
                "WHERE profile_id=? AND job_hash=''", (profile_id,))
            erg = loeschbereiche.leeren(
                self, profil_id=profile_id, dry_run=False,
                dateien_loeschen=delete_files)
            conn.commit()
        finally:
            conn.execute("PRAGMA foreign_keys=ON")

        logger.info(
            "Profil %s geloescht: %d Zeilen aus %d Tabellen, %d Dateien",
            profile_id, erg.get("zeilen_gesamt", 0),
            len(erg.get("je_tabelle", {})), erg.get("dateien_geloescht", 0))
        return True

    def reset_all_data(self):
        """Factory Reset — alle Daten, alle Profile, alle Dateien (#1025).

        Bis v1.7.80 raeumte diese Methode 18 von 47 Tabellen ab. Am
        echten Bestand gemessen blieben **29 stehen**, und nicht nur
        Einstellungen: 81 Kontakte samt Namen und Mailadressen Dritter,
        68 Bewerbungs-Stellen-Verknuepfungen, 26 Dokumentversionen, 15
        Recherche-Notizen, 1.304 Zeilen Aktivitaetsprotokoll.

        **Damit war das nicht nur eine Beschreibung, die nicht stimmt.**
        Wer "Factory Reset" waehlt, um den Rechner weiterzugeben, liess
        personenbezogene Daten zurueck. Das ist der Grund, warum diese
        Arbeit vor dem Oberflaechen-Umbau (#1024) kommt.

        `settings.schema_version` bleibt erhalten — es ist keine
        Nutzerdatei, sondern der Stand der Datenbank selbst. Die Regel
        steht in `loeschbereiche._BEWAHREN_ZEILEN`, damit sie beim
        naechsten Umbau nicht wieder in einem SQL-Text verschwindet.
        """
        from .services import loeschbereiche

        conn = self.connect()
        conn.execute("PRAGMA foreign_keys=OFF")
        try:
            conn.execute("UPDATE applications SET job_hash=NULL "
                         "WHERE job_hash=''")
            erg = loeschbereiche.leeren(self, dry_run=False)
            conn.commit()
        finally:
            conn.execute("PRAGMA foreign_keys=ON")

        logger.info(
            "Factory Reset: %d Zeilen aus %d Tabellen, %d Dateien geloescht",
            erg.get("zeilen_gesamt", 0), len(erg.get("je_tabelle", {})),
            erg.get("dateien_geloescht", 0))
        return erg

    def _scope_job_hash(self, job_hash: Optional[str], profile_id: Optional[str] = None) -> Optional[str]:
        """Return the internal storage hash for one profile."""
        if not job_hash:
            return job_hash
        pid = profile_id or self.get_active_profile_id()
        if not pid:
            return job_hash
        prefix = f"{pid}:"
        if job_hash.startswith(prefix):
            return job_hash
        return f"{prefix}{job_hash}"

    def _public_job_hash(self, job_hash: Optional[str], profile_id: Optional[str] = None) -> Optional[str]:
        """Convert an internal storage hash back to the stable public hash."""
        if not job_hash:
            return job_hash
        pid = profile_id or self.get_active_profile_id()
        if not pid:
            return job_hash
        prefix = f"{pid}:"
        if job_hash.startswith(prefix):
            return job_hash[len(prefix):]
        return job_hash

    def _job_hash_candidates(self, job_hash: Optional[str], profile_id: Optional[str] = None) -> list[str]:
        """Return compatible hashes for scoped and legacy rows."""
        if not job_hash:
            return []
        pid = profile_id or self.get_active_profile_id()
        candidates: list[str] = []
        for candidate in (
            job_hash,
            self._scope_job_hash(job_hash, pid),
            self._public_job_hash(job_hash, pid),
        ):
            if candidate and candidate not in candidates:
                candidates.append(candidate)
        return candidates

    def _find_job_row(self, job_hash: str, profile_id: Optional[str] = None) -> Optional[sqlite3.Row]:
        """Find a job for the requested profile, including legacy unscoped rows.

        v1.7.0-beta.46 (#618): Bei kurzen Hashes (< 12 Zeichen) wird ein
        Prefix-LIKE-Lookup gemacht, damit `stelle_bearbeiten` & Co.
        konsistent zur 8-Zeichen-Anzeige in `stellen_anzeigen` arbeiten.
        """
        conn = self.connect()
        pid = profile_id or self.get_active_profile_id()
        for candidate in self._job_hash_candidates(job_hash, pid):
            if pid:
                row = conn.execute(
                    "SELECT * FROM jobs WHERE hash=? AND (profile_id=? OR profile_id IS NULL)",
                    (candidate, pid),
                ).fetchone()
            else:
                row = conn.execute("SELECT * FROM jobs WHERE hash=?", (candidate,)).fetchone()
            if row is not None:
                return row
        # #618: Prefix-LIKE-Fallback fuer kurze Hashes
        if job_hash and len(job_hash) < 12:
            short = job_hash
            # v1.7.92 (#1029): der Rueckfall OHNE Praefix trifft nur noch
            # Altzeilen ohne Doppelpunkt. Vorher passte `short%` auch auf
            # `<profil>:...` — eine Kurz-Kennung, die aus dem gespeicherten
            # Hash gekuerzt war (also der Profil-Praefix), traf damit JEDE
            # Stelle des Profils, und `LIMIT 1` nahm irgendeine.
            if pid:
                # Scoped-Lookup: pid:short% ODER short% ohne Prefix (legacy)
                row = conn.execute(
                    "SELECT * FROM jobs WHERE (hash LIKE ? "
                    "OR (hash LIKE ? AND hash NOT LIKE '%:%')) "
                    "AND (profile_id=? OR profile_id IS NULL) LIMIT 1",
                    (f"{pid}:{short}%", f"{short}%", pid),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM jobs WHERE hash LIKE ? "
                    "OR (hash LIKE ? AND hash NOT LIKE '%:%') LIMIT 1",
                    (f"%:{short}%", f"{short}%"),
                ).fetchone()
            if row is not None:
                return row
        return None

    def _serialize_job_row(self, row: sqlite3.Row | dict | None) -> Optional[dict]:
        """Return one job row in the public API shape."""
        if row is None:
            return None
        job = dict(row)
        job["hash"] = self._public_job_hash(job.get("hash"), job.get("profile_id"))
        # v1.7.0 (#505): typisierte ID — `hash_typed` mit JOB-Praefix
        try:
            from .services.typed_ids import format_id, IdKind
            if job.get("hash"):
                job["hash_typed"] = format_id(IdKind.JOB, job["hash"])
        except Exception:
            pass
        # v1.6.9 (#574): dismiss_reason wird mal als Plain-String, mal als
        # JSON-Array gespeichert. Wir normalisieren beim Lesen IMMER auf:
        #   - dismiss_reason: Plain-String (erster Grund) — fuer Backwards-Compat
        #   - dismiss_reasons: Liste aller Gruende — fuer Konsumenten die alle wollen
        raw_reason = job.get("dismiss_reason")
        if raw_reason:
            try:
                if isinstance(raw_reason, str) and raw_reason.startswith("["):
                    parsed = json.loads(raw_reason)
                    if isinstance(parsed, list):
                        job["dismiss_reasons"] = parsed
                        job["dismiss_reason"] = parsed[0] if parsed else ""
                    else:
                        job["dismiss_reasons"] = [str(parsed)]
                        job["dismiss_reason"] = str(parsed)
                else:
                    job["dismiss_reasons"] = [str(raw_reason)]
                    job["dismiss_reason"] = str(raw_reason)
            except (json.JSONDecodeError, TypeError):
                job["dismiss_reasons"] = [str(raw_reason)]
        else:
            job["dismiss_reasons"] = []
        return job

    def _serialize_application_row(self, row: sqlite3.Row | dict | None) -> Optional[dict]:
        """Return one application row in the public API shape."""
        if row is None:
            return None
        app = dict(row)
        app["job_hash"] = self._public_job_hash(app.get("job_hash"), app.get("profile_id"))
        # v1.7.0 (#505): typisierte ID-Felder ergaenzen — `id` und `job_hash`
        # bleiben unveraendert (Backwards-Compat), zusaetzlich gibt es
        # `id_typed` und `job_hash_typed` mit Praefix.
        try:
            from .services.typed_ids import format_id, IdKind
            if app.get("id"):
                app["id_typed"] = format_id(IdKind.APPLICATION, app["id"])
            if app.get("job_hash"):
                app["job_hash_typed"] = format_id(IdKind.JOB, app["job_hash"])
        except Exception:
            pass
        if app.get("fit_analyse"):
            try:
                app["fit_analyse"] = json.loads(app["fit_analyse"])
            except (json.JSONDecodeError, TypeError):
                pass
        return app

    def _preferred_application_source(self, app_source: Optional[str], job_source: Optional[str]) -> str:
        """Return the most accurate source for an application/report row."""
        app_val = (app_source or "").strip()
        job_val = (job_source or "").strip()
        if app_val and app_val.lower() != "manuell":
            return app_val
        if job_val:
            return job_val
        return app_val

    def resolve_job_hash(self, job_hash: str, profile_id: Optional[str] = None) -> Optional[str]:
        """Resolve a public job hash to the stored value for one profile."""
        if not job_hash:
            return None
        row = self._find_job_row(job_hash, profile_id)
        if row is not None:
            return row["hash"]
        return self._scope_job_hash(job_hash, profile_id)

    def get_job(self, job_hash: str, profile_id: Optional[str] = None) -> Optional[dict]:
        """Return one job by public or stored hash for the selected profile."""
        return self._serialize_job_row(self._find_job_row(job_hash, profile_id))

    def save_profile(self, data: dict) -> str:
        """Speichert das Profil. Danach gilt der Wohnort als Standort,
        solange keiner ausdruecklich gesetzt ist (#1090) — an diesem Nadeloehr,
        damit jeder Schreibweg (Dashboard, Claude, Import) ihn mitnimmt."""
        pid = self._save_profile_roh(data)
        try:
            from .services import eigener_standort
            eigener_standort.nach_profil_speichern(self)
        except Exception as exc:  # pragma: no cover
            logger.debug("Standort aus dem Profil nicht uebernommen: %s", exc)
        return pid

    def _save_profile_roh(self, data: dict) -> str:
        conn = self.connect()
        now = _now()
        cur = conn.execute("SELECT id FROM profile WHERE is_active=1 LIMIT 1")
        existing = cur.fetchone()
        prefs = json.dumps(data.get("preferences", {}), ensure_ascii=False)
        if existing:
            conn.execute("""
                UPDATE profile SET
                    name=?, email=?, phone=?, address=?, city=?, plz=?,
                    country=?, birthday=?, nationality=?,
                    summary=?, informal_notes=?, preferences=?,
                    updated_at=?
                WHERE id=?
            """, (
                data.get("name"), data.get("email"), data.get("phone"),
                data.get("address"), data.get("city"), data.get("plz"),
                data.get("country", "Deutschland"), data.get("birthday"),
                data.get("nationality"),
                data.get("summary"), data.get("informal_notes"), prefs,
                now, existing["id"]
            ))
            conn.commit()
            return existing["id"]
        else:
            pid = _gen_id()
            # Deactivate other profiles, activate new one
            conn.execute("UPDATE profile SET is_active=0")
            conn.execute("""
                INSERT INTO profile (id, name, email, phone, address, city, plz,
                    country, birthday, nationality, summary, informal_notes,
                    preferences, is_active, erfassung_fortschritt,
                    created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, '{}', ?, ?)
            """, (
                pid, data.get("name"), data.get("email"), data.get("phone"),
                data.get("address"), data.get("city"), data.get("plz"),
                data.get("country", "Deutschland"), data.get("birthday"),
                data.get("nationality"),
                data.get("summary"), data.get("informal_notes"), prefs,
                now, now
            ))
            # Adopt orphaned documents (uploaded before any profile existed)
            adopted = conn.execute(
                "UPDATE documents SET profile_id=? WHERE profile_id IS NULL", (pid,)
            ).rowcount
            if adopted:
                logger.info("Adopted %d orphaned document(s) for new profile %s", adopted, pid)
            conn.commit()
            return pid

    def create_profile(self, name: str, email: str = "") -> str:
        """Create a new, empty profile and activate it. Deactivates previous profile."""
        conn = self.connect()
        now = _now()
        pid = _gen_id()
        conn.execute("UPDATE profile SET is_active=0")
        conn.execute("""
            INSERT INTO profile (id, name, email, phone, address, city, plz,
                country, birthday, nationality, summary, informal_notes,
                preferences, is_active, erfassung_fortschritt,
                created_at, updated_at)
            VALUES (?, ?, ?, NULL, NULL, NULL, NULL,
                'Deutschland', NULL, NULL, NULL, NULL,
                '{}', 1, '{}', ?, ?)
        """, (pid, name, email, now, now))
        conn.commit()
        return pid

    # === Erfassungsfortschritt (PBP-026) ===

    def get_erfassung_fortschritt(self) -> dict:
        """Get progress of the profile creation conversation."""
        conn = self.connect()
        cur = conn.execute("SELECT erfassung_fortschritt FROM profile WHERE is_active=1 LIMIT 1")
        row = cur.fetchone()
        if row and row["erfassung_fortschritt"]:
            return json.loads(row["erfassung_fortschritt"])
        return {}

    def set_erfassung_fortschritt(self, fortschritt: dict):
        """Update the profile creation progress."""
        conn = self.connect()
        conn.execute(
            "UPDATE profile SET erfassung_fortschritt=?, updated_at=? WHERE is_active=1",
            (json.dumps(fortschritt, ensure_ascii=False), _now())
        )
        conn.commit()

    # === Positions (Berufserfahrung) ===

    def _get_positions(self, profile_id: str = None) -> list:
        conn = self.connect()
        if profile_id:
            rows = conn.execute(
                "SELECT * FROM positions WHERE profile_id=? ORDER BY start_date DESC",
                (profile_id,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM positions ORDER BY start_date DESC"
            ).fetchall()
        positions = []
        for row in rows:
            pos = dict(row)
            pos["projects"] = [
                dict(p) for p in conn.execute(
                    "SELECT * FROM projects WHERE position_id=? ORDER BY sort_order",
                    (row["id"],)
                ).fetchall()
            ]
            positions.append(pos)
        return positions

    def _profil_stempeln(self, profile_id: str = None) -> None:
        """Erhoeht den Stand-Zaehler des Profils (#1389)."""
        conn = self.connect()
        if profile_id:
            conn.execute("UPDATE profile SET stand_nr=COALESCE(stand_nr,0)+1 WHERE id=?",
                         (profile_id,))
        else:
            conn.execute("UPDATE profile SET stand_nr=COALESCE(stand_nr,0)+1 WHERE is_active=1")
        conn.commit()

    @_stempelt_profil
    def add_position(self, data: dict) -> str:
        conn = self.connect()
        pid = _gen_id()
        now = _now()
        profile_id = data.get("profile_id") or self.get_active_profile_id()
        conn.execute("""
            INSERT INTO positions (id, company, title, location, start_date, end_date,
                is_current, employment_type, industry, description,
                tasks, achievements, technologies, profile_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            pid, data.get("company"), data.get("title"), data.get("location"),
            data.get("start_date"), data.get("end_date"),
            data.get("is_current", False), data.get("employment_type", "festanstellung"),
            data.get("industry"), data.get("description"),
            data.get("tasks"), data.get("achievements"), data.get("technologies"),
            profile_id, now
        ))
        conn.commit()
        return pid

    @_stempelt_profil
    def add_project(self, position_id: str, data: dict) -> str:
        conn = self.connect()
        pid = _gen_id()
        conn.execute("""
            INSERT INTO projects (id, position_id, name, description,
                role, situation, task, action, result,
                technologies, duration, customer_name, is_confidential,
                sort_order, start_date, end_date)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            pid, position_id, data.get("name"), data.get("description"),
            data.get("role"), data.get("situation"), data.get("task"),
            data.get("action"), data.get("result"),
            data.get("technologies"), data.get("duration"),
            data.get("customer_name"), data.get("is_confidential", 0),
            data.get("sort_order", 0),
            data.get("start_date"), data.get("end_date")
        ))
        conn.commit()
        return pid

    @_stempelt_profil
    def update_project(self, project_id: str, data: dict, profile_id: str = None) -> bool:
        conn = self.connect()
        fields = ["name", "description", "role", "situation", "task",
                  "action", "result", "technologies", "duration",
                  "customer_name", "is_confidential",
                  "start_date", "end_date"]
        sets, vals = [], []
        for f in fields:
            if f in data:
                sets.append(f"{f}=?")
                vals.append(data[f])
        if not sets:
            return False
        query = "UPDATE projects SET {sets} WHERE id=?".format(sets=','.join(sets))
        vals.append(project_id)
        if profile_id is not None:
            query += " AND position_id IN (SELECT id FROM positions WHERE profile_id=? OR profile_id IS NULL)"
            vals.append(profile_id)
        cur = conn.execute(query, vals)
        conn.commit()
        return cur.rowcount > 0

    @_stempelt_profil
    def delete_project(self, project_id: str, profile_id: str = None) -> bool:
        conn = self.connect()
        query = "DELETE FROM projects WHERE id = ?"
        params: list[str] = [project_id]
        if profile_id is not None:
            query += " AND position_id IN (SELECT id FROM positions WHERE profile_id=? OR profile_id IS NULL)"
            params.append(profile_id)
        cur = conn.execute(query, params)
        conn.commit()
        return cur.rowcount > 0

    @_stempelt_profil
    def update_position(self, position_id: str, data: dict, profile_id: str = None) -> bool:
        conn = self.connect()
        fields = ["company", "title", "location", "start_date", "end_date",
                  "is_current", "employment_type", "industry", "description",
                  "tasks", "achievements", "technologies"]
        sets, vals = [], []
        for f in fields:
            if f in data:
                sets.append(f"{f}=?")
                vals.append(data[f])
        if not sets:
            return False
        query = f"UPDATE positions SET {','.join(sets)} WHERE id=?"
        vals.append(position_id)
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            vals.append(profile_id)
        cur = conn.execute(query, vals)
        conn.commit()
        return cur.rowcount > 0

    @_stempelt_profil
    def update_education(self, education_id: str, data: dict, profile_id: str = None) -> bool:
        conn = self.connect()
        fields = ["institution", "degree", "field_of_study", "start_date",
                  "end_date", "grade", "description"]
        sets, vals = [], []
        for f in fields:
            if f in data:
                sets.append(f"{f}=?")
                vals.append(data[f])
        if not sets:
            return False
        query = f"UPDATE education SET {','.join(sets)} WHERE id=?"
        vals.append(education_id)
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            vals.append(profile_id)
        cur = conn.execute(query, vals)
        conn.commit()
        return cur.rowcount > 0

    @_stempelt_profil
    def update_skill(self, skill_id: str, data: dict, profile_id: str = None) -> bool:
        conn = self.connect()
        # #511: start_year, end_year, level_current dazu
        fields = ["name", "category", "level", "years_experience", "last_used_year",
                  "start_year", "end_year", "level_current", "eingeschaetzt"]
        # #1379: wer die Stufe setzt, hat sie eingeschaetzt (ausser es steht ausdruecklich anders da).
        if ("level" in data or "level_current" in data) and "eingeschaetzt" not in data:
            data = {**data, "eingeschaetzt": 1}
        if "eingeschaetzt" in data and data["eingeschaetzt"] is not None:
            data = {**data, "eingeschaetzt": 1 if data["eingeschaetzt"] else 0}
        sets, vals = [], []
        for f in fields:
            if f in data:
                sets.append(f"{f}=?")
                vals.append(data[f])
        if not sets:
            return False
        query = f"UPDATE skills SET {','.join(sets)} WHERE id=?"
        vals.append(skill_id)
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            vals.append(profile_id)
        cur = conn.execute(query, vals)
        conn.commit()
        return cur.rowcount > 0

    @_stempelt_profil
    def delete_position(self, position_id: str, profile_id: str = None) -> bool:
        conn = self.connect()
        # Projects are deleted automatically via ON DELETE CASCADE
        query = "DELETE FROM positions WHERE id = ?"
        params: list[str] = [position_id]
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            params.append(profile_id)
        cur = conn.execute(query, params)
        conn.commit()
        return cur.rowcount > 0

    # === Education ===

    def _get_education(self, profile_id: str = None) -> list:
        conn = self.connect()
        if profile_id:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM education WHERE profile_id=? ORDER BY end_date DESC",
                (profile_id,)
            ).fetchall()]
        return [dict(r) for r in conn.execute(
            "SELECT * FROM education ORDER BY end_date DESC"
        ).fetchall()]

    @_stempelt_profil
    def add_education(self, data: dict) -> str:
        conn = self.connect()
        eid = _gen_id()
        profile_id = data.get("profile_id") or self.get_active_profile_id()
        conn.execute("""
            INSERT INTO education (id, institution, degree, field_of_study,
                start_date, end_date, grade, description, profile_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            eid, data.get("institution"), data.get("degree"),
            data.get("field_of_study"), data.get("start_date"),
            data.get("end_date"), data.get("grade"), data.get("description"),
            profile_id
        ))
        conn.commit()
        return eid

    @_stempelt_profil
    def delete_education(self, education_id: str, profile_id: str = None) -> bool:
        conn = self.connect()
        query = "DELETE FROM education WHERE id = ?"
        params: list[str] = [education_id]
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            params.append(profile_id)
        cur = conn.execute(query, params)
        conn.commit()
        return cur.rowcount > 0

    # === Skills ===

    def _get_skills(self, profile_id: str = None) -> list:
        conn = self.connect()
        if profile_id:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM skills WHERE profile_id=? ORDER BY category, level DESC",
                (profile_id,)
            ).fetchall()]
        return [dict(r) for r in conn.execute(
            "SELECT * FROM skills ORDER BY category, level DESC"
        ).fetchall()]

    # #1073: Kurzbezeichner, die ueberwiegend aus Sonderzeichen bestehen
    # und trotzdem echte Kompetenzen sind. Die Zeichen-Quote allein haette
    # `C++` (1 von 3 Zeichen alphanumerisch) als Muell gefuehrt.
    _SKILL_KURZBEZEICHNER = frozenset({
        "r", "c", "c++", "c/c++", "c#", "f#", "j#", ".net", "asp.net", "r&d", "ui/ux",
        "b2b", "b2c", "ci/cd", "tcp/ip", "vb.net", "c++/cli",
        "objective-c", "node.js", "vue.js", "next.js", "d3.js",
    })

    @staticmethod
    def _ohne_klammerinhalt(name: str) -> str:
        """Text ohne balancierte Klammerinhalte (#1073).

        Eine Aufzaehlung in Klammern ist eine Praezisierung, kein Satz:
        `Programmierung (Perl, C++, COBOL, Java, PHP, C#)`.
        """
        aus, tiefe = [], 0
        for zeichen in name:
            if zeichen == "(":
                tiefe += 1
            elif zeichen == ")" and tiefe:
                tiefe -= 1
            elif not tiefe:
                aus.append(zeichen)
        return "".join(aus)

    @classmethod
    def skill_ablehnungsgrund(cls, name: str,
                              quelle: str = "extraktion"):
        """Warum ein Skill-Name abgewiesen wird — None heisst: angelegt (#1073).

        Zwei Regelsaetze, weil zwei verschiedene Fragen gestellt werden.
        Die HARTEN Regeln gelten fuer jeden Anlageweg: leer, zu lang, URL
        oder Mailadresse, Formatierungs-Reste, reine Ziffern oder reine
        Sonderzeichen. Die Satzfragment-Heuristik (#43, #129, #681) wurde
        fuer Bruchstuecke aus der DOKUMENTENEXTRAKTION gebaut und gilt nur
        dort (`quelle="extraktion"`). Auf eine ausdrueckliche Eingabe
        angewandt, verwarf sie `C++` und Namen mit Klammer-Aufzaehlung —
        und drei Aufrufer meldeten dabei "gespeichert".
        """
        import re
        roh = (name or "").strip()
        klein = roh.lower()
        if not roh:
            return "leerer Name"
        if klein in cls._SKILL_KURZBEZEICHNER:
            return None
        grenze = 150 if quelle == "eingabe" else 100
        if len(roh) > grenze:
            return f"laenger als {grenze} Zeichen"
        if "://" in roh or "@" in roh:
            return "sieht aus wie eine URL oder Mailadresse"
        _FORMATIERUNG = ["---", "===", "***", "|||", "```", "<!--", "-->",
                         "##", "**", "__", "- -", "...", "~~~"]
        if any(m in roh for m in _FORMATIERUNG):
            return "enthält Formatierungs-Reste (Markdown/HTML)"
        if roh.isdigit():
            return "besteht nur aus Ziffern"
        if not any(c.isalnum() for c in roh):
            return "besteht nur aus Satz- oder Sonderzeichen"
        # Die Quote erst ab einer Mindestlaenge: kurze Bezeichner wie
        # `C++` oder `C/C++` tragen naturgemaess viele Sonderzeichen.
        if len(roh) >= 6 and sum(
                1 for c in roh if c.isalnum() or c == " ") < len(roh) * 0.5:
            return "besteht überwiegend aus Sonderzeichen"
        if quelle == "eingabe":
            return None

        # --- nur Extraktion: Satzfragmente ------------------------------
        if len(roh) < 2:
            return "kürzer als zwei Zeichen"
        if re.match(r'^\d+[\.\)]\s', roh):
            return "nummerierter Listenpunkt"
        if roh.startswith("("):
            return "beginnt mit einer Klammer"
        if ": " in roh and len(roh) > 30:
            return "Überschrift mit Doppelpunkt"
        if cls._ohne_klammerinhalt(roh).count(" ") > 5:
            return "mehr als sechs Wörter ausserhalb von Klammern — eher ein Satz"
        if roh.isupper() and len(roh) > 20:
            return "Überschrift in Grossbuchstaben"
        _STOPWORDS = {"enabling", "efficient", "power", "detailliert", "sonstige",
                      "diverse", "verschiedene", "übersicht", "zusammenfassung",
                      "verantwortlich", "zustaendig", "erfahrung"}
        if klein in _STOPWORDS:
            return "Füllwort ohne Kompetenz"
        # #681: Satzfragmente aus der Extraktion ausfiltern (z.B.
        # "in Systemen wie Creo", "Programmierung in CATIA.").
        woerter = roh.split()
        _FRAGMENT_PREFIXES = {
            "in", "im", "an", "am", "auf", "mit", "und", "oder", "wie", "bzw",
            "fuer", "für", "von", "vom", "bei", "aus", "zu", "zur", "zum",
            "ueber", "über", "der", "die", "das", "den", "dem", "des", "ein",
            "eine", "einem", "einen", "einer", "sowie", "etc", "bzgl", "ggf",
            "inkl", "sehr",
        }
        if woerter and woerter[0].lower().strip(".,;:") in _FRAGMENT_PREFIXES:
            return "beginnt mit einem Funktionswort (aus einem Satz gerissen)"
        # ".NET" beginnt mit Punkt, endet aber nicht damit — bleibt erlaubt.
        if roh.endswith((".", ",", ";")):
            return "endet mit einem Satzzeichen (abgeschnittener Satz)"
        if roh.count("(") != roh.count(")"):
            return "unbalancierte Klammern"
        return None

    @classmethod
    def _is_garbage_skill(cls, name: str) -> bool:
        """Alte Schnittstelle: Extraktions-Regeln als Wahrheitswert (#129)."""
        return bool(cls.skill_ablehnungsgrund(name, quelle="extraktion"))

    @staticmethod
    def _normalize_skill_category(raw: str) -> str:
        """Normalize skill category against a whitelist (#128)."""
        if not raw:
            return "fachlich"
        _CATEGORY_MAP = {
            "fachlich": "fachlich", "fachkenntnisse": "fachlich", "fachkenntnis": "fachlich",
            "fachkompetenz": "fachlich", "engineering": "fachlich",
            "tool": "tool", "tools": "tool", "software": "tool", "systeme": "tool",
            "system": "tool", "anwendungen": "tool",
            "sprache": "sprache", "sprachen": "sprache", "language": "sprache",
            "soft_skill": "soft_skill", "softskill": "soft_skill", "softskills": "soft_skill",
            "soft skill": "soft_skill", "soft skills": "soft_skill", "sozial": "soft_skill",
            "methodisch": "methodisch", "methoden": "methodisch", "methodik": "methodisch",
            "methodenkompetenz": "methodisch",
            "zertifizierung": "zertifizierung", "zertifikat": "zertifizierung",
            "zertifikate": "zertifizierung", "certification": "zertifizierung",
            "fuehrung": "fuehrung", "management": "fuehrung", "leadership": "fuehrung",
        }
        normalized = raw.strip().lower().replace("-", "_")
        return _CATEGORY_MAP.get(normalized, "fachlich")

    def add_skill(self, data: dict, quelle: str = "extraktion") -> str:
        """Legt einen Skill an und gibt seine ID zurueck, "" bei Abweisung.

        Den GRUND einer Abweisung liefert `add_skill_mit_befund` (#1073).
        """
        return self.add_skill_mit_befund(data, quelle=quelle)[0]

    def find_skill(self, name: str, profile_id: str = None) -> Optional[dict]:
        """Der Skill gleichen Namens im Profil — oder None (#1148).

        Gleiche Normalisierung wie `add_skill_mit_befund` (Aufzaehlungszeichen
        vorn weg, Gross-/Kleinschreibung egal). Die Werkzeuge fragen vorher,
        damit ein erneutes Hinzufuegen nicht "gespeichert" meldet, obwohl der
        Skill unveraendert blieb.
        """
        import re
        sauber = re.sub(r'^[\-\*\+•]\s+', '', (name or "").strip()).strip()
        if not sauber:
            return None
        pid = profile_id or self.get_active_profile_id()
        row = self.connect().execute(
            "SELECT * FROM skills WHERE profile_id=? AND LOWER(name)=LOWER(?)",
            (pid, sauber)).fetchone()
        return dict(row) if row else None

    @_stempelt_profil
    def add_skill_mit_befund(self, data: dict,
                             quelle: str = "extraktion") -> tuple:
        """Wie `add_skill`, liefert aber `(id, grund)` (#1073).

        `quelle="eingabe"` fuer ausdrueckliche Eingaben eines Menschen:
        dort gelten nur die harten Regeln, nicht die Satzfragment-
        Heuristik aus der Dokumentenextraktion. `grund` ist bei Erfolg
        None, sonst ein lesbarer Satz.
        """
        conn = self.connect()
        name = (data.get("name") or "").strip()
        # Strip leading bullet markers from extraction
        import re
        name = re.sub(r'^[\-\*\+•]\s+', '', name).strip()
        # Validate: reject garbage skills (#43, #129, #1073)
        grund = self.skill_ablehnungsgrund(name, quelle=quelle)
        if grund:
            return "", grund
        sid = _gen_id()
        profile_id = data.get("profile_id") or self.get_active_profile_id()
        # Normalize category (#128)
        category = self._normalize_skill_category(data.get("category", "fachlich"))
        # Deduplicate: skip if same name already exists for this profile
        existing = conn.execute(
            "SELECT id FROM skills WHERE profile_id=? AND LOWER(name)=LOWER(?)",
            (profile_id, name)
        ).fetchone()
        if existing:
            return existing["id"], None
        # #511: Neue Felder. Backward-compat: wenn start_year nicht gegeben,
        # aber last_used_year + years_experience da sind, ableiten.
        start_year = data.get("start_year")
        end_year = data.get("end_year")
        level_current = data.get("level_current")
        last_used_year = data.get("last_used_year")
        years_experience = data.get("years_experience")
        if start_year is None and last_used_year and years_experience:
            try:
                start_year = int(last_used_year) - int(years_experience)
            except (TypeError, ValueError):
                start_year = None
        # Wenn end_year nicht gesetzt aber last_used_year, nutzen wir
        # last_used_year als end_year-Hinweis (vorhandene Daten).
        if end_year is None and last_used_year:
            # nur als Hinweis — bleibt offen, wenn Skill aktiv ist
            pass
        # #1379: eine Stufe aus einem Import (Lebenslauf, Extraktion) ist ein
        # Platzhalter, keine Angabe des Menschen. Eingeschaetzt ist sie nur bei
        # einer ausdruecklichen Eingabe mit Stufe — oder wenn es dasteht.
        if "eingeschaetzt" in data:
            eingeschaetzt = None if data["eingeschaetzt"] is None else (1 if data["eingeschaetzt"] else 0)
        else:
            eingeschaetzt = 1 if (quelle == "eingabe" and data.get("level") is not None) else 0
        conn.execute("""
            INSERT INTO skills (id, name, category, level, years_experience,
                                last_used_year, profile_id,
                                start_year, end_year, level_current, eingeschaetzt)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            sid, name, category,
            data.get("level", 3), years_experience,
            last_used_year, profile_id,
            start_year, end_year, level_current, eingeschaetzt
        ))
        conn.commit()
        return sid, None

    @_stempelt_profil
    def delete_skill(self, skill_id: str, profile_id: str = None) -> bool:
        conn = self.connect()
        query = "DELETE FROM skills WHERE id = ?"
        params: list[str] = [skill_id]
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            params.append(profile_id)
        cur = conn.execute(query, params)
        conn.commit()
        return cur.rowcount > 0

    def find_junk_skills(self, profile_id: str = None) -> list:
        """#681: Skills, die laut Heuristik Satzfragmente/Junk sind.

        Greift dieselbe (verschaerfte) `_is_garbage_skill`-Heuristik, die
        beim Anlegen filtert — faengt damit auch Altbestand, der unter einer
        frueheren, schwaecheren Version reingerutscht ist.
        """
        conn = self.connect()
        pid = profile_id or self.get_active_profile_id()
        rows = conn.execute(
            "SELECT id, name, category FROM skills "
            "WHERE profile_id=? OR profile_id IS NULL",
            (pid,),
        ).fetchall()
        # #1073: jeder Kandidat nennt die Regel, die gegriffen hat — ein
        # Mensch soll eine Fehlerkennung sehen, BEVOR er loescht.
        treffer = []
        for r in rows:
            grund = self.skill_ablehnungsgrund(
                (r["name"] or "").strip(), quelle="extraktion")
            if grund:
                treffer.append({"id": r["id"], "name": r["name"],
                                "category": r["category"], "grund": grund})
        return treffer

    # === Suggested Job Titles ===

    def get_suggested_job_titles(self, profile_id: str = None) -> list:
        conn = self.connect()
        pid = profile_id or self.get_active_profile_id()
        if not pid:
            return []
        return [dict(r) for r in conn.execute(
            "SELECT * FROM suggested_job_titles WHERE profile_id=? ORDER BY confidence DESC",
            (pid,)
        ).fetchall()]

    def add_job_title(self, title: str, source: str = "auto",
                      confidence: float = 0.0, profile_id: str = None) -> str:
        conn = self.connect()
        pid = profile_id or self.get_active_profile_id()
        tid = _gen_id()
        conn.execute("""
            INSERT INTO suggested_job_titles (id, profile_id, title, source, confidence, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, 1, ?)
        """, (tid, pid, title, source, confidence, _now()))
        conn.commit()
        return tid

    def update_job_title(self, title_id: str, data: dict, profile_id: str = None) -> bool:
        conn = self.connect()
        fields = ["title", "is_active", "confidence"]
        sets, vals = [], []
        for f in fields:
            if f in data:
                sets.append(f"{f}=?")
                vals.append(data[f])
        if not sets:
            return False
        query = f"UPDATE suggested_job_titles SET {','.join(sets)} WHERE id=?"
        vals.append(title_id)
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            vals.append(profile_id)
        cur = conn.execute(query, vals)
        conn.commit()
        return cur.rowcount > 0

    def delete_job_title(self, title_id: str, profile_id: str = None) -> bool:
        conn = self.connect()
        query = "DELETE FROM suggested_job_titles WHERE id=?"
        params: list[str] = [title_id]
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            params.append(profile_id)
        cur = conn.execute(query, params)
        conn.commit()
        return cur.rowcount > 0

    # === Documents ===

    def _get_documents(self, profile_id: str = None) -> list:
        conn = self.connect()
        if profile_id:
            return [dict(r) for r in conn.execute(
                """SELECT d.*, a.company as app_company, a.title as app_title, a.status as app_status
                   FROM documents d
                   LEFT JOIN applications a ON d.linked_application_id = a.id
                   WHERE d.profile_id=? ORDER BY d.created_at DESC""",
                (profile_id,)
            ).fetchall()]
        return [dict(r) for r in conn.execute(
            """SELECT d.*, a.company as app_company, a.title as app_title, a.status as app_status
               FROM documents d
               LEFT JOIN applications a ON d.linked_application_id = a.id
               ORDER BY d.created_at DESC"""
        ).fetchall()]

    def get_document(self, doc_id: str, profile_id: str = None) -> dict | None:
        """Get a single document, optionally scoped to a profile."""
        conn = self.connect()
        query = "SELECT * FROM documents WHERE id=?"
        params: list[str] = [str(doc_id)]
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            params.append(profile_id)
        row = conn.execute(query, params).fetchone()
        return dict(row) if row else None

    # === Bewerbungsaufwand / Kosten (v1.7.0 #568) ===

    def add_application_cost(self, data: dict) -> str:
        """Speichert einen Kosten-Eintrag (Tool-Abo, Pruefungs-Gebuehr, etc.).

        kind: 'tool', 'pruefung', 'reise', 'fortbildung', 'sonstiges'.
        amount in EUR (positive Zahl).
        """
        conn = self.connect()
        cid = _gen_id()
        pid = data.get("profile_id") or self.get_active_profile_id() or ""
        kind = data.get("kind") or "sonstiges"
        amount = float(data.get("amount") or 0)
        if amount < 0:
            raise ValueError("amount muss >= 0 sein.")
        conn.execute(
            "INSERT INTO application_costs "
            "(id, application_id, profile_id, kind, amount, description, "
            " incurred_at, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (cid, data.get("application_id"), pid, kind, amount,
             data.get("description") or None,
             data.get("incurred_at") or None,
             _now())
        )
        conn.commit()
        return cid

    def list_application_costs(self, application_id: str = None,
                                  kind: str = "") -> list[dict]:
        """Liste aller Kostenpositionen, optional gefiltert."""
        conn = self.connect()
        pid = self.get_active_profile_id()
        query = "SELECT * FROM application_costs WHERE (profile_id=? OR profile_id IS NULL)"
        params: list = [pid]
        if application_id:
            query += " AND application_id=?"
            params.append(application_id)
        if kind:
            query += " AND kind=?"
            params.append(kind)
        query += " ORDER BY incurred_at DESC, created_at DESC"
        return [dict(r) for r in conn.execute(query, params).fetchall()]

    def delete_application_cost(self, cost_id: str) -> bool:
        conn = self.connect()
        cur = conn.execute("DELETE FROM application_costs WHERE id=?", (cost_id,))
        conn.commit()
        return cur.rowcount > 0

    def update_meeting_aufwand(self, meeting_id: str,
                                 runde_nr: int = None,
                                 vorbereitungszeit_min: int = None,
                                 reise_modus: str = None,
                                 reisekosten_brutto: float = None,
                                 reisekosten_erstattet: float = None) -> bool:
        """Aktualisiert die Aufwand-Felder eines Meetings (v1.7.0 #568)."""
        conn = self.connect()
        sets, vals = [], []
        if runde_nr is not None:
            sets.append("runde_nr=?")
            vals.append(int(runde_nr))
        if vorbereitungszeit_min is not None:
            sets.append("vorbereitungszeit_min=?")
            vals.append(int(vorbereitungszeit_min))
        if reise_modus is not None:
            sets.append("reise_modus=?")
            vals.append(reise_modus)
        if reisekosten_brutto is not None:
            sets.append("reisekosten_brutto=?")
            vals.append(float(reisekosten_brutto))
        if reisekosten_erstattet is not None:
            sets.append("reisekosten_erstattet=?")
            vals.append(float(reisekosten_erstattet))
        if not sets:
            return False
        vals.append(meeting_id)
        cur = conn.execute(
            f"UPDATE application_meetings SET {','.join(sets)} WHERE id=?",
            vals
        )
        conn.commit()
        return cur.rowcount > 0

    def get_aufwand_summary(self, application_id: str = None,
                            von: str = "", bis: str = "") -> dict:
        """Aggregiert Aufwand pro Bewerbung (oder gesamt).

        `von`/`bis` (#1420): nur Kosten und Termine im Zeitraum. Kosten ohne
        Datum lassen sich keinem Zeitraum zuordnen und zaehlen dort nicht.
        """
        conn = self.connect()
        pid = self.get_active_profile_id()
        # Costs
        cost_q = "SELECT COALESCE(SUM(amount), 0) AS total FROM application_costs " \
                 "WHERE (profile_id=? OR profile_id IS NULL)"
        cost_params = [pid]
        if application_id:
            cost_q += " AND application_id=?"
            cost_params.append(application_id)
        if von:
            cost_q += " AND substr(incurred_at,1,10) >= ?"
            cost_params.append(von[:10])
        if bis:
            cost_q += " AND substr(incurred_at,1,10) <= ?"
            cost_params.append(bis[:10])
        total_costs = conn.execute(cost_q, cost_params).fetchone()["total"] or 0
        # Reisekosten
        meet_q = (
            "SELECT COALESCE(SUM(reisekosten_brutto), 0) AS reise_brutto, "
            "COALESCE(SUM(reisekosten_erstattet), 0) AS reise_erstattet, "
            "COALESCE(SUM(vorbereitungszeit_min), 0) AS prep_min, "
            "COALESCE(SUM(duration_minutes), 0) AS dur_min, "
            "COUNT(*) AS termine "
            "FROM application_meetings"
        )
        # #1104: nur Termine des aktiven Profils — ohne Bewerbungsfilter
        # summierten sich Reisekosten und Vorbereitung ueber alle Profile.
        meet_q += " WHERE (profile_id=? OR profile_id IS NULL)"
        meet_params: list = [pid]
        if application_id:
            meet_q += " AND application_id=?"
            meet_params.append(application_id)
        if von:
            meet_q += " AND substr(meeting_date,1,10) >= ?"
            meet_params.append(von[:10])
        if bis:
            meet_q += " AND substr(meeting_date,1,10) <= ?"
            meet_params.append(bis[:10])
        m = conn.execute(meet_q, meet_params).fetchone()
        reise_brutto = m["reise_brutto"] or 0
        reise_erstattet = m["reise_erstattet"] or 0
        return {
            "kosten_summe_eur": float(total_costs),
            "reisekosten_brutto_eur": float(reise_brutto),
            "reisekosten_erstattet_eur": float(reise_erstattet),
            "reisekosten_netto_eur": float(reise_brutto - reise_erstattet),
            "vorbereitungszeit_min_summe": int(m["prep_min"] or 0),
            "termine_dauer_min_summe": int(m["dur_min"] or 0),
            "termine_anzahl": int(m["termine"] or 0),
        }

    # === n:m Bewerbung-Stelle (v1.7.0 #472) ===

    def link_application_to_job(self, application_id: str, job_hash: str,
                                  version_label: str = "",
                                  is_primary: bool = False) -> str:
        """Verknuepft eine Bewerbung mit einer (zusaetzlichen) Stelle.

        Idempotent: gleiche Kombi gibt vorhandene ID zurueck. Wenn
        is_primary=True, wird zuvor jede andere Verknuepfung der Bewerbung
        auf is_primary=0 gesetzt (es gibt nur eine primary pro Bewerbung).

        v1.7.9 (#764): `application_jobs` ist fuehrend — die Legacy-Spalte
        `applications.job_hash` wird bei is_primary=True SYNCHRON mitgezogen.
        Vorher liefen beide auseinander: die UI liest job_hash und zeigte
        weiter die alte Stellenversion (toter Link, alter Score), obwohl die
        Verknuepfung laengst umgehaengt war.
        """
        conn = self.connect()
        # v1.7.0: Hash auf scoped Form aufloesen (Format B aus #574)
        resolved = self.resolve_job_hash(job_hash) or job_hash
        job_hash = resolved
        # Idempotent
        existing = conn.execute(
            "SELECT id FROM application_jobs WHERE application_id=? AND job_hash=?",
            (application_id, job_hash)
        ).fetchone()
        if existing:
            if is_primary:
                conn.execute(
                    "UPDATE application_jobs SET is_primary=0 "
                    "WHERE application_id=? AND id != ?",
                    (application_id, existing["id"])
                )
                conn.execute(
                    "UPDATE application_jobs SET is_primary=1 WHERE id=?",
                    (existing["id"],)
                )
                # #764: Legacy-Spalte mitziehen
                conn.execute(
                    "UPDATE applications SET job_hash=?, updated_at=? WHERE id=?",
                    (job_hash, _now(), application_id)
                )
                conn.commit()
            return existing["id"]
        if is_primary:
            conn.execute(
                "UPDATE application_jobs SET is_primary=0 WHERE application_id=?",
                (application_id,)
            )
        aj_id = _gen_id()
        conn.execute(
            "INSERT INTO application_jobs "
            "(id, application_id, job_hash, version_label, is_primary, added_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (aj_id, application_id, job_hash, version_label or None,
             1 if is_primary else 0, _now())
        )
        # #764: Legacy-Spalte mitziehen. Auch wenn die Bewerbung bisher gar
        # keinen job_hash hatte, wird die erste Verknuepfung dort gespiegelt —
        # sonst bleiben Leser wie die Timeline/UI blind.
        if is_primary:
            conn.execute(
                "UPDATE applications SET job_hash=?, updated_at=? WHERE id=?",
                (job_hash, _now(), application_id)
            )
        else:
            conn.execute(
                "UPDATE applications SET job_hash=?, updated_at=? "
                "WHERE id=? AND (job_hash IS NULL OR job_hash='')",
                (job_hash, _now(), application_id)
            )
        conn.commit()
        return aj_id

    def unlink_application_job(self, application_id: str, job_hash: str) -> bool:
        """Entfernt eine Stellen-Verknuepfung.

        v1.7.9 (#764): Zieht die Legacy-Spalte `applications.job_hash` mit.
        Wenn die entfernte Stelle die dort eingetragene war, ruecken wir auf
        die naechste verbleibende Verknuepfung (bevorzugt is_primary) nach —
        bzw. leeren das Feld, wenn keine mehr existiert. Vorher blieb ein
        verwaister Verweis stehen und die UI zeigte die entknuepfte Stelle
        weiter an.
        """
        conn = self.connect()
        resolved = self.resolve_job_hash(job_hash) or job_hash
        cur = conn.execute(
            "DELETE FROM application_jobs WHERE application_id=? AND job_hash=?",
            (application_id, resolved)
        )
        geloescht = cur.rowcount > 0
        if geloescht:
            row = conn.execute(
                "SELECT job_hash FROM applications WHERE id=?", (application_id,)
            ).fetchone()
            if row and (row["job_hash"] or "") == resolved:
                nachfolger = conn.execute(
                    "SELECT job_hash FROM application_jobs WHERE application_id=? "
                    "ORDER BY is_primary DESC, added_at DESC LIMIT 1",
                    (application_id,)
                ).fetchone()
                neu = nachfolger["job_hash"] if nachfolger else None
                conn.execute(
                    "UPDATE applications SET job_hash=?, updated_at=? WHERE id=?",
                    (neu, _now(), application_id)
                )
                # Der Nachrueckende ist ab jetzt die primaere Stelle.
                if neu:
                    conn.execute(
                        "UPDATE application_jobs SET is_primary=1 "
                        "WHERE application_id=? AND job_hash=?",
                        (application_id, neu)
                    )
        conn.commit()
        return geloescht

    def get_jobs_for_application(self, application_id: str) -> list[dict]:
        """Alle Stellen, die mit einer Bewerbung verknuepft sind.

        Liefert die kompletten Job-Rows + zusaetzliches Feld
        `version_label` und `is_primary` aus der Junction.
        """
        conn = self.connect()
        rows = conn.execute(
            "SELECT j.*, aj.version_label as link_version, aj.is_primary as link_primary, "
            "aj.id as link_id "
            "FROM jobs j JOIN application_jobs aj ON aj.job_hash = j.hash "
            "WHERE aj.application_id=? "
            "ORDER BY aj.is_primary DESC, aj.added_at DESC",
            (application_id,)
        ).fetchall()
        result = []
        for r in rows:
            d = self._serialize_job_row(r)
            d["link_version"] = r["link_version"] if "link_version" in r.keys() else None
            d["link_primary"] = bool(r["link_primary"]) if "link_primary" in r.keys() else False
            d["link_id"] = r["link_id"] if "link_id" in r.keys() else None
            result.append(d)
        return result

    def get_applications_for_job(self, job_hash: str) -> list[dict]:
        """Alle Bewerbungen, die mit einer Stelle verknuepft sind."""
        conn = self.connect()
        resolved = self.resolve_job_hash(job_hash) or job_hash
        rows = conn.execute(
            "SELECT a.* FROM applications a "
            "JOIN application_jobs aj ON aj.application_id = a.id "
            "WHERE aj.job_hash=? "
            "ORDER BY a.created_at DESC",
            (resolved,)
        ).fetchall()
        return [self._serialize_application_row(r) for r in rows]

    # === Skill-Zeitraeume (v1.7.0 #572) ===

    @_stempelt_profil
    def add_skill_period(self, skill_id: str, start_year: int = None,
                          end_year: int = None, level: int = None,
                          notes: str = "") -> str:
        """Fuegt einem Skill einen weiteren Zeitraum hinzu (diskontinuierlich)."""
        conn = self.connect()
        sp_id = _gen_id()
        conn.execute(
            "INSERT INTO skill_periods "
            "(id, skill_id, start_year, end_year, level_at_period, notes, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (sp_id, skill_id, start_year, end_year, level, notes or None, _now())
        )
        conn.commit()
        return sp_id

    def get_skill_periods(self, skill_id: str) -> list[dict]:
        """Alle Zeitraeume eines Skills, sortiert nach start_year DESC."""
        conn = self.connect()
        rows = conn.execute(
            "SELECT * FROM skill_periods WHERE skill_id=? "
            "ORDER BY COALESCE(end_year, 9999) DESC, start_year DESC",
            (skill_id,)
        ).fetchall()
        return [dict(r) for r in rows]

    @_stempelt_profil
    def delete_skill_period(self, period_id: str) -> bool:
        conn = self.connect()
        cur = conn.execute("DELETE FROM skill_periods WHERE id=?", (period_id,))
        conn.commit()
        return cur.rowcount > 0

    # === Kontaktdatenbank (v1.7.0 #563) ===

    def add_contact(self, data: dict) -> str:
        """Legt einen neuen Kontakt an. full_name ist Pflicht.

        tags: Liste von Strings, wird intern als JSON serialisiert.
        Rollen-Beispiele: 'recruiter', 'hiring_manager', 'interviewer',
        'hr', 'kollege', 'mentor'.
        """
        conn = self.connect()
        cid = _gen_id()
        pid = data.get("profile_id") or self.get_active_profile_id() or ""
        full_name = (data.get("full_name") or "").strip()
        if not full_name:
            raise ValueError("full_name ist Pflicht.")
        tags = data.get("tags") or []
        if not isinstance(tags, list):
            tags = [str(tags)]
        now = _now()
        # v1.7.0-beta.39 (#606): is_pending + extracted_from fuer LLM-Auto-Import.
        # Beim Auto-Import (per LLM) is_pending=1, User genehmigt in der UI;
        # Hand-Anlage bleibt is_pending=0 (sofort sichtbar).
        conn.execute("""
            INSERT INTO contacts
                (id, profile_id, full_name, email, phone, linkedin_url,
                 company, position, tags, notes, created_at, updated_at,
                 is_pending, extracted_from)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            cid, pid, full_name,
            data.get("email") or None,
            data.get("phone") or None,
            data.get("linkedin_url") or None,
            data.get("company") or None,
            data.get("position") or None,
            json.dumps(tags, ensure_ascii=False),
            data.get("notes") or None,
            now, now,
            int(data.get("is_pending") or 0),
            data.get("extracted_from") or None,
        ))
        conn.commit()
        return cid

    def get_contact(self, contact_id: str) -> Optional[dict]:
        conn = self.connect()
        pid = self.get_active_profile_id()
        row = conn.execute(
            "SELECT * FROM contacts WHERE id=? AND (profile_id=? OR profile_id IS NULL)",
            (contact_id, pid)
        ).fetchone()
        if row is None:
            return None
        return self._serialize_contact_row(row)

    def list_contacts(self, search: str = "", role: str = "",
                      company: str = "", mit_vorschlaegen: bool = False) -> list[dict]:
        """Liste aller Kontakte des aktiven Profils. Optional gefiltert.

        #1110: unbestaetigte Vorschlaege (`is_pending`) stehen nur mit
        `mit_vorschlaegen=True` darin — sie haben einen eigenen Weg
        (/api/contacts/pending) und gehoeren nicht neben die echten."""
        conn = self.connect()
        pid = self.get_active_profile_id()
        query = "SELECT * FROM contacts WHERE (profile_id=? OR profile_id IS NULL)"
        if not mit_vorschlaegen:
            query += " AND COALESCE(is_pending, 0)=0"
        params: list = [pid]
        if search:
            pattern = f"%{search.lower()}%"
            query += (" AND (LOWER(full_name) LIKE ? OR LOWER(email) LIKE ? "
                      "OR LOWER(company) LIKE ?)")
            params.extend([pattern, pattern, pattern])
        if company:
            query += " AND LOWER(company) LIKE ?"
            params.append(f"%{company.lower()}%")
        query += " ORDER BY full_name"
        rows = conn.execute(query, params).fetchall()
        contacts = [self._serialize_contact_row(r) for r in rows]
        if role:
            contacts = [c for c in contacts if role in (c.get("tags") or [])]
        return contacts

    def update_contact(self, contact_id: str, data: dict) -> bool:
        conn = self.connect()
        pid = self.get_active_profile_id()
        allowed = ("full_name", "email", "phone", "linkedin_url",
                   "company", "position", "notes")
        sets, vals = [], []
        for f in allowed:
            if f in data:
                sets.append(f"{f}=?")
                vals.append(data[f])
        if "tags" in data:
            tags = data["tags"]
            if not isinstance(tags, list):
                tags = [str(tags)]
            sets.append("tags=?")
            vals.append(json.dumps(tags, ensure_ascii=False))
        if not sets:
            return False
        sets.append("updated_at=?")
        vals.extend([_now(), contact_id, pid])
        cur = conn.execute(
            f"UPDATE contacts SET {','.join(sets)} "
            f"WHERE id=? AND (profile_id=? OR profile_id IS NULL)",
            vals
        )
        conn.commit()
        return cur.rowcount > 0

    def delete_contact(self, contact_id: str) -> bool:
        conn = self.connect()
        pid = self.get_active_profile_id()
        cur = conn.execute(
            "DELETE FROM contacts WHERE id=? AND (profile_id=? OR profile_id IS NULL)",
            (contact_id, pid)
        )
        conn.commit()
        return cur.rowcount > 0

    # === v1.7.0-beta.39 (#608): Kontakt-Kategorien ===

    def kontakt_kategorien_reparieren(self) -> dict:
        """Bestand aus der Zeit vor #1109: eine umbenannte Systemkategorie
        bekam einen neuen Schluessel. Gibt es ihren alten Schluessel im
        Profil nicht noch einmal, bekommt sie ihn zurueck — dann finden
        ihre Kontakte sie wieder. Gibt es ihn schon (die Systemkategorie
        wurde neu angelegt), wird das nur gemeldet, nicht still geloescht.
        Idempotent."""
        from .services.contact_colors import DEFAULT_CATEGORIES
        standard = {c["sort_order"]: c["slug"] for c in DEFAULT_CATEGORIES}
        standard_slugs = set(standard.values())
        conn = self.connect()
        repariert, doppelt = [], []
        zeilen = conn.execute(
            "SELECT id, profile_id, name, slug, sort_order FROM contact_categories "
            "WHERE is_system=1").fetchall()
        for r in zeilen:
            if r["slug"] in standard_slugs:
                continue
            alt = standard.get(r["sort_order"])
            if not alt:
                continue
            schon_da = conn.execute(
                "SELECT id FROM contact_categories WHERE slug=? "
                "AND (profile_id IS ? OR profile_id=?)",
                (alt, r["profile_id"], r["profile_id"])).fetchone()
            if schon_da:
                doppelt.append({"id": r["id"], "name": r["name"], "zweite_id": schon_da["id"]})
                continue
            conn.execute("UPDATE contact_categories SET slug=?, updated_at=? WHERE id=?",
                         (alt, _now(), r["id"]))
            repariert.append({"id": r["id"], "name": r["name"], "schluessel": alt})
        if repariert:
            conn.commit()
        if doppelt:
            logger.warning("Kontakt-Kategorien doppelt nach Umbenennung (#1109): %s", doppelt)
        return {"repariert": repariert, "doppelt": doppelt}

    def _ensure_default_categories(self) -> int:
        """Legt die 7 Default-Kategorien fuer das aktive Profil an,
        falls noch keine vorhanden sind. Idempotent."""
        from .services.contact_colors import DEFAULT_CATEGORIES
        pid = self.get_active_profile_id()
        conn = self.connect()
        existing = conn.execute(
            "SELECT slug FROM contact_categories "
            "WHERE profile_id=? OR profile_id IS NULL",
            (pid,)
        ).fetchall()
        existing_slugs = {r["slug"] for r in existing}
        added = 0
        now = _now()
        for cat in DEFAULT_CATEGORIES:
            if cat["slug"] in existing_slugs:
                continue
            conn.execute(
                "INSERT INTO contact_categories "
                "(profile_id, name, slug, color, sort_order, is_system, "
                " created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
                (pid, cat["name"], cat["slug"], cat["color"],
                 cat["sort_order"], now, now)
            )
            added += 1
        if added:
            conn.commit()
        return added

    def list_contact_categories(self) -> list:
        """Liefert alle Kategorien des aktiven Profils + Anzahl Kontakte."""
        # Defaults sicherstellen
        self._ensure_default_categories()
        pid = self.get_active_profile_id()
        conn = self.connect()
        rows = conn.execute(
            "SELECT * FROM contact_categories "
            "WHERE profile_id=? OR profile_id IS NULL "
            "ORDER BY sort_order ASC, name ASC",
            (pid,)
        ).fetchall()
        # Kontakt-Anzahl pro Kategorie
        contacts = conn.execute(
            "SELECT tags FROM contacts "
            "WHERE (profile_id=? OR profile_id IS NULL) "
            "AND COALESCE(is_pending,0)=0",
            (pid,)
        ).fetchall()
        count_per_slug: dict[str, int] = {}
        for c in contacts:
            tags_raw = c["tags"] or ""
            slugs = []
            try:
                if tags_raw.startswith("["):
                    slugs = json.loads(tags_raw)
                else:
                    slugs = [t.strip() for t in tags_raw.split(",") if t.strip()]
            except Exception:
                slugs = []
            for s in slugs:
                count_per_slug[s] = count_per_slug.get(s, 0) + 1
        return [
            {
                "id": r["id"],
                "name": r["name"],
                "slug": r["slug"],
                "color": r["color"],
                "sort_order": r["sort_order"],
                "is_system": bool(r["is_system"]),
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
                "contact_count": count_per_slug.get(r["slug"], 0),
            }
            for r in rows
        ]

    def add_contact_category(self, name: str, color: str = "",
                              sort_order: int = 0) -> int:
        """Legt eine neue Kategorie an. Wenn color leer: Auto-Farbe aus Palette."""
        from .services.contact_colors import pick_next_color, slug_for_name
        if not name or not name.strip():
            raise ValueError("name darf nicht leer sein")
        slug = slug_for_name(name)
        pid = self.get_active_profile_id()
        conn = self.connect()
        # Duplikat-Check — ueber den NAMEN (#1109): seit Umbenennen den
        # Schluessel stehen laesst, kann ein Schluessel zu einer Kategorie
        # mit anderem Namen gehoeren. Dann bekommt die neue einen freien.
        vorhandene = {r["slug"]: r["name"] for r in conn.execute(
            "SELECT slug, name FROM contact_categories "
            "WHERE (profile_id=? OR profile_id IS NULL)", (pid,)).fetchall()}
        if any((n or "").strip().lower() == name.strip().lower()
               for n in vorhandene.values()):
            raise ValueError(f"Kategorie '{name.strip()}' existiert bereits")
        basis, nr = slug, 2
        while slug in vorhandene:
            slug = f"{basis}-{nr}"
            nr += 1
        if not color:
            existing_colors = [r["color"] for r in conn.execute(
                "SELECT color FROM contact_categories "
                "WHERE (profile_id=? OR profile_id IS NULL)",
                (pid,)
            ).fetchall()]
            color = pick_next_color(existing_colors)
        if not sort_order:
            max_order = conn.execute(
                "SELECT COALESCE(MAX(sort_order), 0) AS m "
                "FROM contact_categories "
                "WHERE profile_id=? OR profile_id IS NULL", (pid,)
            ).fetchone()
            sort_order = (max_order["m"] or 0) + 10
        now = _now()
        cur = conn.execute(
            "INSERT INTO contact_categories "
            "(profile_id, name, slug, color, sort_order, is_system, "
            " created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, 0, ?, ?)",
            (pid, name.strip(), slug, color, sort_order, now, now)
        )
        conn.commit()
        return cur.lastrowid or 0

    def update_contact_category(self, category_id: int,
                                 name: Optional[str] = None,
                                 color: Optional[str] = None,
                                 sort_order: Optional[int] = None) -> bool:
        conn = self.connect()
        sets = []
        vals: list = []
        if name is not None and name.strip():
            # #1109: nur der Name aendert sich. Die Kontakte tragen den
            # SCHLUESSEL in ihren Tags; ein neuer Schluessel trennte die
            # Kategorie von ihren Kontakten, und eine umbenannte
            # Systemkategorie entstand beim naechsten Aufruf neu.
            sets.append("name=?")
            vals.append(name.strip())
        if color is not None and color:
            sets.append("color=?")
            vals.append(color)
        if sort_order is not None:
            sets.append("sort_order=?")
            vals.append(int(sort_order))
        if not sets:
            return False
        sets.append("updated_at=?")
        vals.append(_now())
        vals.append(int(category_id))
        cur = conn.execute(
            f"UPDATE contact_categories SET {', '.join(sets)} WHERE id=?",
            vals
        )
        conn.commit()
        return cur.rowcount > 0

    def delete_contact_category(self, category_id: int) -> dict:
        """Loescht eine Kategorie. is_system=1 ist geschuetzt.

        Rueckgabe:
            {deleted: True} wenn ok
            {fehler: '...', betroffene_kontakte: N} wenn blockiert
        """
        conn = self.connect()
        row = conn.execute(
            "SELECT name, slug, is_system FROM contact_categories WHERE id=?",
            (int(category_id),)
        ).fetchone()
        if not row:
            return {"fehler": "Kategorie nicht gefunden"}
        if row["is_system"]:
            return {
                "fehler": "System-Kategorie kann nicht gelöscht werden",
                "hinweis": "Du kannst Name + Farbe aendern, aber nicht loeschen.",
            }
        # Pruefen ob noch Kontakte zugeordnet
        slug = row["slug"]
        pid = self.get_active_profile_id()
        contacts = conn.execute(
            "SELECT tags FROM contacts "
            "WHERE (profile_id=? OR profile_id IS NULL)",
            (pid,)
        ).fetchall()
        affected = 0
        for c in contacts:
            tags_raw = c["tags"] or ""
            try:
                if tags_raw.startswith("["):
                    slugs = json.loads(tags_raw)
                else:
                    slugs = [t.strip() for t in tags_raw.split(",") if t.strip()]
                if slug in slugs:
                    affected += 1
            except Exception:
                pass
        if affected > 0:
            return {
                "fehler": f"Kategorie ist noch {affected} Kontakt(en) zugeordnet",
                "betroffene_kontakte": affected,
                "hinweis": (
                    "Entferne die Kategorie zuerst aus den Kontakten oder "
                    "weise eine andere Kategorie zu."
                ),
            }
        cur = conn.execute(
            "DELETE FROM contact_categories WHERE id=?",
            (int(category_id),)
        )
        conn.commit()
        return {"deleted": cur.rowcount > 0}

    def migrate_legacy_tags_to_categories(self) -> int:
        """Sammelt einzigartige Tag-Werte aus contacts.tags und legt
        passende contact_categories an (mit Auto-Farbe). Idempotent.
        """
        from .services.contact_colors import slug_for_name
        pid = self.get_active_profile_id()
        conn = self.connect()
        # Bestehende Slugs sammeln
        existing = {r["slug"] for r in conn.execute(
            "SELECT slug FROM contact_categories "
            "WHERE profile_id=? OR profile_id IS NULL", (pid,)
        ).fetchall()}
        # Alle Tag-Strings einsammeln
        contacts = conn.execute(
            "SELECT tags FROM contacts "
            "WHERE (profile_id=? OR profile_id IS NULL) "
            "AND tags IS NOT NULL AND tags != ''",
            (pid,)
        ).fetchall()
        seen_slugs: set = set()
        seen_names: dict = {}  # slug -> original name
        for c in contacts:
            tags_raw = c["tags"] or ""
            try:
                if tags_raw.startswith("["):
                    raw_tags = json.loads(tags_raw)
                else:
                    raw_tags = [t.strip() for t in tags_raw.split(",") if t.strip()]
            except Exception:
                continue
            for t in raw_tags:
                if not isinstance(t, str):
                    continue
                slug = slug_for_name(t)
                if slug in existing or slug in seen_slugs:
                    continue
                seen_slugs.add(slug)
                seen_names[slug] = t
        added = 0
        for slug in seen_slugs:
            try:
                self.add_contact_category(seen_names[slug])
                added += 1
            except Exception:
                pass
        return added

    # === v1.7.88 (#884, D24): Referenzen an Kontakten ===

    def _referenz_bezuege_pruefen(self, conn, pid: str, application_id,
                                  project_id) -> tuple:
        """Bewerbung/Projekt aufloesen — optional, aber wenn, dann echt.

        Ein Verweis auf eine Kennung, die es nicht gibt, waere eine
        Referenz mit einem Bezug ins Leere, und die Liste zeigte ihn
        trotzdem an (#997: eine Erfolgsmeldung ueber nichts).
        """
        app_id = (application_id or "").strip() or None
        proj_id = (project_id or "").strip() or None
        if app_id:
            row = conn.execute(
                "SELECT id FROM applications WHERE (id=? OR id LIKE ?) "
                "AND (profile_id=? OR profile_id IS NULL) LIMIT 1",
                (app_id, f"{app_id}%", pid)).fetchone()
            if not row:
                raise ValueError(
                    f"Bewerbung nicht gefunden: {app_id}. "
                    "Prüfe die ID mit bewerbungen_anzeigen().")
            app_id = row["id"]
        if proj_id:
            row = conn.execute(
                "SELECT pr.id FROM projects pr "
                "JOIN positions po ON po.id = pr.position_id "
                "WHERE (pr.id=? OR pr.id LIKE ?) "
                "AND (po.profile_id=? OR po.profile_id IS NULL) LIMIT 1",
                (proj_id, f"{proj_id}%", pid)).fetchone()
            if not row:
                raise ValueError(
                    f"Projekt nicht gefunden: {proj_id}. "
                    "Prüfe die ID mit projekte_anzeigen().")
            proj_id = row["id"]
        return app_id, proj_id

    def add_contact_reference(self, contact_id: str, reference_type: str,
                              period_text: str = "", note: str = "",
                              application_id: str = "",
                              project_id: str = "") -> dict:
        """Markiert einen BESTEHENDEN Kontakt als Referenz (#884).

        Es entsteht kein zweiter Kontakt — die Referenz haengt am
        vorhandenen. Die Kategorie `referenz` wird als Etikett ergaenzt.
        """
        from .services import referenzen as _ref
        art = _ref.art_normalisieren(reference_type)
        conn = self.connect()
        pid = self.get_active_profile_id() or ""
        cid = (contact_id or "").strip()
        row = None
        if cid:
            row = conn.execute(
                "SELECT id, tags FROM contacts WHERE (id=? OR id LIKE ?) "
                "AND (profile_id=? OR profile_id IS NULL) LIMIT 1",
                (cid, f"{cid}%", pid)).fetchone()
        if not row:
            raise ValueError(
                f"Kontakt nicht gefunden: {contact_id}. "
                "Prüfe die ID mit kontakte_auflisten().")
        cid = row["id"]
        app_id, proj_id = self._referenz_bezuege_pruefen(
            conn, pid, application_id, project_id)
        rid = _gen_id()
        now = _now()
        conn.execute(
            "INSERT INTO contact_references (id, profile_id, contact_id, "
            "reference_type, period_text, note, application_id, project_id, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (rid, pid, cid, art, (period_text or "").strip() or None,
             (note or "").strip() or None, app_id, proj_id, now, now))
        try:
            tags = json.loads(row["tags"] or "[]")
            if not isinstance(tags, list):
                tags = [str(tags)]
        except Exception:
            tags = []
        etikett_neu = _ref.ETIKETT not in tags
        if etikett_neu:
            tags.append(_ref.ETIKETT)
            conn.execute("UPDATE contacts SET tags=?, updated_at=? WHERE id=?",
                         (json.dumps(tags, ensure_ascii=False), now, cid))
        conn.commit()
        return {"id": rid, "contact_id": cid, "reference_type": art,
                "etikett_ergaenzt": etikett_neu}

    def list_contact_references(self, reference_type: str = "",
                                application_id: str = "",
                                project_id: str = "",
                                contact_id: str = "") -> list[dict]:
        """Alle Referenzen des aktiven Profils, samt Kontaktangaben."""
        conn = self.connect()
        pid = self.get_active_profile_id() or ""
        sql = (
            "SELECT r.*, c.full_name, c.company, c.position, c.email, "
            "c.phone, a.title AS bewerbung_titel, "
            "a.company AS bewerbung_firma, pr.name AS projekt_name "
            "FROM contact_references r "
            "JOIN contacts c ON c.id = r.contact_id "
            "LEFT JOIN applications a ON a.id = r.application_id "
            "LEFT JOIN projects pr ON pr.id = r.project_id "
            "WHERE (r.profile_id=? OR r.profile_id='')")
        params: list = [pid]
        if reference_type:
            sql += " AND r.reference_type=?"
            params.append(reference_type)
        if application_id:
            sql += " AND (r.application_id=? OR r.application_id LIKE ?)"
            params.extend([application_id, f"{application_id}%"])
        if project_id:
            sql += " AND (r.project_id=? OR r.project_id LIKE ?)"
            params.extend([project_id, f"{project_id}%"])
        if contact_id:
            sql += " AND (r.contact_id=? OR r.contact_id LIKE ?)"
            params.extend([contact_id, f"{contact_id}%"])
        sql += " ORDER BY c.full_name COLLATE NOCASE, r.created_at"
        return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def update_contact_reference(self, ref_id: str, felder: dict) -> dict:
        """Aendert Art, Zeitraum, Bemerkung oder Bezuege.

        `None` laesst eine Angabe stehen, ein leerer String LOESCHT sie —
        sonst liesse sich ein Zeitraum nie wieder entfernen.
        """
        from .services import referenzen as _ref
        conn = self.connect()
        pid = self.get_active_profile_id() or ""
        rid = (ref_id or "").strip()
        row = None
        if rid:
            row = conn.execute(
                "SELECT * FROM contact_references WHERE (id=? OR id LIKE ?) "
                "AND (profile_id=? OR profile_id='') LIMIT 1",
                (rid, f"{rid}%", pid)).fetchone()
        if not row:
            raise ValueError(f"Referenz nicht gefunden: {ref_id}.")
        sets, werte = [], []
        if felder.get("reference_type") is not None:
            sets.append("reference_type=?")
            werte.append(_ref.art_normalisieren(felder["reference_type"]))
        for spalte in ("period_text", "note"):
            if felder.get(spalte) is not None:
                sets.append(f"{spalte}=?")
                werte.append((felder[spalte] or "").strip() or None)
        if (felder.get("application_id") is not None
                or felder.get("project_id") is not None):
            app_roh = (felder["application_id"]
                       if felder.get("application_id") is not None
                       else (row["application_id"] or ""))
            proj_roh = (felder["project_id"]
                        if felder.get("project_id") is not None
                        else (row["project_id"] or ""))
            app_id, proj_id = self._referenz_bezuege_pruefen(
                conn, pid, app_roh, proj_roh)
            sets.extend(["application_id=?", "project_id=?"])
            werte.extend([app_id, proj_id])
        if not sets:
            return {"geaendert": False, "id": row["id"]}
        sets.append("updated_at=?")
        werte.extend([_now(), row["id"]])
        conn.execute(
            f"UPDATE contact_references SET {', '.join(sets)} WHERE id=?",
            werte)
        conn.commit()
        return {"geaendert": True, "id": row["id"]}

    def delete_contact_reference(self, ref_id: str) -> bool:
        conn = self.connect()
        pid = self.get_active_profile_id() or ""
        rid = (ref_id or "").strip()
        if not rid:
            return False
        row = conn.execute(
            "SELECT id FROM contact_references WHERE (id=? OR id LIKE ?) "
            "AND (profile_id=? OR profile_id='') LIMIT 1",
            (rid, f"{rid}%", pid)).fetchone()
        if not row:
            return False
        conn.execute("DELETE FROM contact_references WHERE id=?", (row["id"],))
        conn.commit()
        return True

    def link_contact(self, contact_id: str, target_kind: str, target_id: str,
                      role: str = "", notes: str = "") -> Optional[str]:
        """Verknuepft einen Kontakt mit einem Bewerbung/Meeting/Job/Company.

        target_kind: 'application', 'meeting', 'job', 'company'.
        Doppelte Verknuepfungen (gleicher Kontakt → gleiches Ziel mit gleicher Rolle)
        werden ignoriert (idempotent).

        v1.7.0-beta.46 (#615): Explizite Existenz-Pruefung vor INSERT
        damit der User eine klare Meldung bekommt statt
        'FOREIGN KEY constraint failed'. Auch Kurz-Hash-Aufloesung fuer
        target_id (Stelle / Bewerbung) — analog zu anderen Tools.
        """
        if target_kind not in ("application", "meeting", "job", "company"):
            raise ValueError(
                f"target_kind muss application/meeting/job/company sein, nicht {target_kind!r}"
            )
        conn = self.connect()
        # Existenz des Kontakts pruefen — der einzige FK in contact_links
        contact_row = conn.execute(
            "SELECT id FROM contacts WHERE id=? LIMIT 1", (contact_id,)
        ).fetchone()
        if not contact_row:
            raise ValueError(
                f"Kontakt nicht gefunden: {contact_id}. "
                "Prüfe die ID mit kontakte_auflisten()."
            )
        # Existenz des Ziels (best-effort) — nicht harter FK, aber wir
        # warnen den Caller statt eines spaeteren orphaned Links
        if target_kind == "application":
            row = conn.execute("SELECT id FROM applications WHERE id=? OR id LIKE ? LIMIT 1",
                               (target_id, f"{target_id}%")).fetchone()
            if row:
                target_id = row["id"]
            else:
                raise ValueError(
                    f"Bewerbung nicht gefunden: {target_id}. "
                    "Prüfe die ID mit bewerbungen_anzeigen()."
                )
        elif target_kind == "job":
            row = conn.execute("SELECT hash FROM jobs WHERE hash=? OR hash LIKE ? LIMIT 1",
                               (target_id, f"%:{target_id}%")).fetchone()
            if row:
                target_id = row["hash"]
            else:
                raise ValueError(
                    f"Stelle nicht gefunden: {target_id}. "
                    "Die referenzierte Stelle existiert nicht (mehr) in der Datenbank "
                    "— evtl. orphaned FK (#616). Prüfe mit stellen_anzeigen()."
                )
        elif target_kind == "meeting":
            # #685: Tabelle heisst application_meetings, nicht meetings.
            row = conn.execute("SELECT id FROM application_meetings WHERE id=? OR id LIKE ? LIMIT 1",
                               (target_id, f"{target_id}%")).fetchone()
            if row:
                target_id = row["id"]
            else:
                raise ValueError(f"Meeting nicht gefunden: {target_id}.")
        # Idempotent: wenn schon verknuepft mit selber Rolle, return existing
        existing = conn.execute(
            "SELECT id FROM contact_links "
            "WHERE contact_id=? AND target_kind=? AND target_id=? AND COALESCE(role,'')=COALESCE(?,'')",
            (contact_id, target_kind, target_id, role or "")
        ).fetchone()
        if existing:
            return existing["id"]
        lid = _gen_id()
        conn.execute(
            "INSERT INTO contact_links (id, contact_id, target_kind, target_id, role, notes, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (lid, contact_id, target_kind, target_id, role or None, notes or None, _now())
        )
        conn.commit()
        return lid

    def unlink_contact(self, link_id: str) -> bool:
        conn = self.connect()
        cur = conn.execute("DELETE FROM contact_links WHERE id=?", (link_id,))
        conn.commit()
        return cur.rowcount > 0

    def get_contact_links(self, contact_id: str) -> list[dict]:
        """Liste aller Verknuepfungen eines Kontakts (Bewerbungen/Meetings/Jobs/Firmen)."""
        conn = self.connect()
        return [dict(r) for r in conn.execute(
            "SELECT * FROM contact_links WHERE contact_id=? ORDER BY created_at DESC",
            (contact_id,)
        ).fetchall()]

    def get_contact_links_mit_ziel(self, contact_id: str) -> list[dict]:
        """Verknuepfungen eines Kontakts MIT lesbarem Ziel (#1171, G85).

        Die Zeile aus `contact_links` kennt nur Art und Kennung des Ziels. Fuer einen Satz wie „Bewerbung: Titel bei
        Firma“ und einen Sprung dorthin braucht die Oberflaeche Titel, Firma und — bei Terminen — die Bewerbung dazu.
        `ziel_gefunden` ist False, wenn es das Ziel nicht mehr gibt; die Zeile bleibt dann Text. Ein Fehler bei EINEM Ziel
        macht die anderen nicht unbrauchbar.
        """
        conn = self.connect()
        ergebnis = []
        for link in self.get_contact_links(contact_id):
            link["ziel_titel"] = ""
            link["ziel_firma"] = ""
            link["ziel_status"] = ""
            link["ziel_bewerbung_id"] = ""
            link["ziel_gefunden"] = False
            kind, ziel_id = link.get("target_kind"), link.get("target_id") or ""
            try:
                if kind == "application":
                    row = conn.execute("SELECT title, company, status FROM applications WHERE id=? LIMIT 1", (ziel_id,)).fetchone()
                    if row:
                        link.update(ziel_titel=row["title"] or "", ziel_firma=row["company"] or "", ziel_status=row["status"] or "", ziel_gefunden=True)
                elif kind == "job":
                    row = conn.execute("SELECT title, company FROM jobs WHERE hash=? LIMIT 1", (ziel_id,)).fetchone()
                    if row:
                        link.update(ziel_titel=row["title"] or "", ziel_firma=row["company"] or "", ziel_gefunden=True)
                elif kind == "meeting":
                    row = conn.execute("SELECT title, application_id FROM application_meetings WHERE id=? LIMIT 1", (ziel_id,)).fetchone()
                    if row:
                        link.update(ziel_titel=row["title"] or "", ziel_bewerbung_id=row["application_id"] or "", ziel_gefunden=True)
                elif kind == "company":
                    # Bei Firmen steht in target_id der Name oder die Kennung eines Firmen-Eintrags — beides ist ein Ziel.
                    link.update(ziel_titel=ziel_id, ziel_gefunden=bool(ziel_id))
            except Exception:  # noqa: BLE001 - eine kaputte Verknuepfung darf die Liste nicht kippen
                pass
            ergebnis.append(link)
        return ergebnis

    def get_contacts_for_target(self, target_kind: str, target_id: str) -> list[dict]:
        """Alle Kontakte zu einem Ziel (Bewerbung/Meeting/Job/Firma)."""
        conn = self.connect()
        rows = conn.execute(
            "SELECT c.*, l.role as link_role, l.id as link_id "
            "FROM contacts c JOIN contact_links l ON l.contact_id = c.id "
            "WHERE l.target_kind=? AND l.target_id=? "
            "ORDER BY c.full_name",
            (target_kind, target_id)
        ).fetchall()
        result = []
        for r in rows:
            d = self._serialize_contact_row(r)
            d["link_role"] = r["link_role"] if "link_role" in r.keys() else None
            d["link_id"] = r["link_id"] if "link_id" in r.keys() else None
            result.append(d)
        return result

    def _serialize_contact_row(self, row) -> dict:
        if row is None:
            return None
        d = dict(row)
        # Tags-Liste aus JSON deserialisieren
        try:
            d["tags"] = json.loads(d.get("tags") or "[]")
        except (json.JSONDecodeError, TypeError):
            d["tags"] = []
        # Typisierte ID hinzufuegen (#505)
        try:
            from .services.typed_ids import format_id, IdKind
            # Kontakte haben kein eigenes IdKind — wir nutzen 'CON'
            # Kuenftig bei Bedarf in IdKind aufnehmen; hier minimal
            d["id_typed"] = f"CON-{(d.get('id') or '')[:8]}"
        except Exception:
            pass
        return d

    # === Stilarchiv (v1.7.0 #577) ===

    def add_document_version(self, data: dict) -> str:
        """Speichert eine Version eines Anschreibens/Lebenslaufs im Archiv.

        Required: kind ('cover_letter'|'cv'|'other'), content
        Optional: title, application_id, outcome, notes
        """
        conn = self.connect()
        vid = _gen_id()
        pid = data.get("profile_id") or self.get_active_profile_id() or ""
        content = data.get("content") or ""
        word_count = len(content.split())
        conn.execute("""
            INSERT INTO document_versions
                (id, profile_id, kind, title, content, word_count,
                 application_id, outcome, created_at, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            vid, pid,
            data.get("kind") or "other",
            data.get("title") or "",
            content,
            word_count,
            data.get("application_id") or None,
            data.get("outcome") or None,
            _now(),
            data.get("notes") or None,
        ))
        conn.commit()
        return vid

    def upsert_document_version(self, data: dict) -> str:
        """Wie add_document_version, aber 'letzte Version gewinnt' (#734).

        Loescht vorhandene Versionen mit gleichem (profile_id, kind) und
        gleichem Schluessel, bevor die neue eingefuegt wird:
        - application_id gesetzt -> Schluessel ist application_id
        - sonst -> Schluessel ist der (nicht-leere) title

        So stapeln sich beim automatischen Archivieren nach jedem Export
        nicht beliebig viele Versionen pro Bewerbung; es bleibt genau die
        aktuelle. add_document_version (manuelles Speichern) ist davon
        unberuehrt und legt weiterhin additiv ab.
        """
        conn = self.connect()
        pid = data.get("profile_id") or self.get_active_profile_id() or ""
        kind = data.get("kind") or "other"
        app_id = data.get("application_id") or None
        title = (data.get("title") or "").strip()
        if app_id:
            conn.execute(
                "DELETE FROM document_versions "
                "WHERE profile_id=? AND kind=? AND application_id=?",
                (pid, kind, app_id),
            )
            conn.commit()
        elif title:
            conn.execute(
                "DELETE FROM document_versions "
                "WHERE profile_id=? AND kind=? AND title=? "
                "AND (application_id IS NULL OR application_id='')",
                (pid, kind, title),
            )
            conn.commit()
        return self.add_document_version(data)

    def get_recent_document_versions(self, kind: str, limit: int = 5,
                                       only_with_outcome: bool = False) -> list[dict]:
        """Liefert die letzten Versionen eines Doku-Typs als Kontext.

        v1.7.0 (#577): Wird beim Generieren neuer Anschreiben als Kontext
        an Claude/lokale AI mitgegeben — damit Stil/Tonalitaet erhalten
        bleibt.
        """
        conn = self.connect()
        pid = self.get_active_profile_id()
        query = "SELECT * FROM document_versions WHERE profile_id=? AND kind=?"
        params: list = [pid or "", kind]
        if only_with_outcome:
            query += " AND outcome IS NOT NULL AND outcome != ''"
        # rowid als Tie-Breaker: tragen zwei Versionen denselben Zeitstempel (die Windows-Uhr unter Python 3.12
        # tickt nur alle ~15,6 ms), gilt die spaeter angelegte als neuere.
        query += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        params.append(int(limit))
        return [dict(r) for r in conn.execute(query, params).fetchall()]

    def update_document_version_outcome(self, version_id: str, outcome: str) -> bool:
        """Markiert eine Version als erfolgreich/erfolglos (interview, abgelehnt, ohne_antwort)."""
        conn = self.connect()
        cur = conn.execute(
            "UPDATE document_versions SET outcome=? WHERE id=?",
            (outcome, version_id)
        )
        conn.commit()
        return cur.rowcount > 0

    def add_document(self, data: dict) -> str:
        conn = self.connect()
        did = _gen_id()
        profile_id = data.get("profile_id") or self.get_active_profile_id()
        conn.execute("""
            INSERT INTO documents (id, filename, filepath, doc_type,
                extracted_text, linked_position_id, linked_application_id,
                profile_id, content_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            did, data.get("filename"), data.get("filepath"),
            data.get("doc_type", "sonstiges"), data.get("extracted_text"),
            data.get("linked_position_id"), data.get("linked_application_id"),
            profile_id,
            data.get("content_hash"), _now()
        ))
        conn.commit()

        # #177: Auto-assign document to matching application
        try:
            filename = data.get("filename", "")
            if filename and not data.get("linked_application_id"):
                self.auto_assign_document(did, filename)
        except Exception as e:
            logger.debug("Auto-assign document failed (non-critical): %s", e)

        return did

    def set_document_extracted_text(self, doc_id: str, text: str,
                                    profile_id: str = None) -> bool:
        """v1.7.7 (#750, E18): extracted_text nachtraeglich setzen (z.B.
        OCR-Ergebnis). Ersetzt den bisherigen Text und stempelt
        last_extraction_at — der bisher einzige Weg war Direkt-SQL
        (Anti-DB-Bypass-Verstoss)."""
        conn = self.connect()
        query = ("UPDATE documents SET extracted_text=?, last_extraction_at=? "
                 "WHERE id=?")
        params: list = [text, _now(), str(doc_id)]
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            params.append(profile_id)
        cur = conn.execute(query, params)
        conn.commit()
        return cur.rowcount > 0

    def update_document_type(self, doc_id: str, doc_type: str, profile_id: str = None) -> bool:
        """Update a document type, optionally scoped to a profile."""
        conn = self.connect()
        query = "UPDATE documents SET doc_type=? WHERE id=?"
        params: list[str] = [doc_type, str(doc_id)]
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            params.append(profile_id)
        cur = conn.execute(query, params)
        conn.commit()
        return cur.rowcount > 0

    def relink_document(self, doc_id: str, application_id: str | None, profile_id: str = None) -> bool:
        """Relink or unlink a document, optionally scoped to a profile."""
        conn = self.connect()
        if not self.get_document(doc_id, profile_id=profile_id):
            return False
        if application_id is not None:
            query = "SELECT 1 FROM applications WHERE id=?"
            params: list[str] = [str(application_id)]
            if profile_id is not None:
                query += " AND (profile_id=? OR profile_id IS NULL)"
                params.append(profile_id)
            if not conn.execute(query, params).fetchone():
                return False
        query = "UPDATE documents SET linked_application_id=? WHERE id=?"
        params = [application_id, str(doc_id)]
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            params.append(profile_id)
        cur = conn.execute(query, params)
        conn.commit()
        return cur.rowcount > 0

    def delete_document(self, doc_id: str, profile_id: str = None) -> bool:
        befund = self.delete_document_mit_befund(doc_id, profile_id=profile_id)
        return bool(befund and befund["eintrag_geloescht"])

    def delete_document_mit_befund(self, doc_id: str,
                                   profile_id: str = None) -> dict | None:
        """Loescht einen Dokument-Eintrag und — nur wenn PBP darf — die Datei.

        #1099: Die Datei wird nur entfernt, wenn sie im Datenordner liegt
        und kein anderer Eintrag (auch in anderen Profilen) auf sie zeigt.
        Sonst bleibt sie liegen, und `datei.grund` sagt warum. Rueckgabe
        None, wenn es den Eintrag nicht gibt."""
        from .services import dateiablage
        conn = self.connect()
        row = self.get_document(doc_id, profile_id=profile_id)
        if not row:
            return None
        datei = {"geloescht": False, "grund": "kein Pfad"}
        if row["filepath"]:
            datei = dateiablage.datei_loeschen(
                self, row["filepath"], eigene=("documents", str(doc_id)))
        query = "DELETE FROM documents WHERE id = ?"
        params: list[str] = [str(doc_id)]
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            params.append(profile_id)
        cur = conn.execute(query, params)
        conn.commit()
        return {"eintrag_geloescht": cur.rowcount > 0, "datei": datei,
                "pfad": row["filepath"] or ""}

    def _auto_link_documents(self, application_id: str, company: str):
        """Auto-link unlinked documents whose filename contains the company name."""
        if not company or len(company) < 2:
            return
        conn = self.connect()
        pid = self.get_active_profile_id()
        company_lower = company.lower()
        unlinked = conn.execute(
            "SELECT id, filename FROM documents "
            "WHERE (profile_id=? OR profile_id IS NULL) "
            "AND linked_application_id IS NULL",
            (pid,)
        ).fetchall()
        linked = 0
        for doc in unlinked:
            if company_lower in (doc["filename"] or "").lower():
                conn.execute(
                    "UPDATE documents SET linked_application_id=? WHERE id=?",
                    (application_id, doc["id"]),
                )
                linked += 1
        if linked:
            conn.commit()
            # v1.7.145: ohne Firmennamen. Die Protokolldatei wird in Fehler-
            # berichten oeffentlich eingefuegt; ein Arbeitgeber gehoert nicht hinein.
            logger.info("Auto-linked %d document(s) to application %s",
                        linked, application_id)

    @staticmethod
    def _normalize_umlauts(text: str) -> str:
        """Normalize umlauts for fuzzy matching (#177).

        Handles both directions: ü→ue and ue→ü, ö→oe, ä→ae, ß→ss.
        """
        t = text.lower()
        # Expand umlauts to ASCII
        for uml, repl in [("ü", "ue"), ("ö", "oe"), ("ä", "ae"), ("ß", "ss"),
                          ("Ü", "ue"), ("Ö", "oe"), ("Ä", "ae")]:
            t = t.replace(uml, repl)
        return t

    def auto_assign_document(self, doc_id: str, filename: str) -> dict:
        """Smart auto-assignment of uploaded document to matching application (#177).

        Matching criteria (in order of confidence):
        1. Company name in filename + document type → high confidence (0.95)
        2. Company name in filename only → medium confidence (0.7)
        3. Recently created application (within 24h) → low confidence (0.3)

        v1.7.3 (#743): Auto-Link erst ab 0.9 (Angleich an das #523-Prinzip
        „im Zweifel unverknuepft" — #523 hatte nur den E-Mail-Matcher auf
        0.90 gehoben, dieser aeltere Dateiname-Matcher blieb auf 0.7).
        Der reine Firmenname-im-Dateinamen-Treffer (0.7) ist damit nur noch
        ein Vorschlag. Bewerbungen mit Archiv-Status (abgelehnt/
        zurueckgezogen/abgelaufen) werden NIE auto-verknuepft — sonst haengt
        jede neue Mail/Datei derselben Firma (z.B. Vermittler-Agentur) an
        einer laengst abgeschlossenen Bewerbung.

        Returns dict with match info or None if no match.
        """
        conn = self.connect()
        pid = self.get_active_profile_id()
        if not pid:
            return {"match": None, "confidence": 0}

        fname_lower = (filename or "").lower()
        fname_normalized = self._normalize_umlauts(fname_lower)  # #177

        # Detect document type from filename
        doc_type = "sonstiges"
        type_keywords = {
            "lebenslauf": "lebenslauf", "cv": "lebenslauf", "resume": "lebenslauf",
            "anschreiben": "anschreiben", "cover": "anschreiben", "motivationsschreiben": "anschreiben",
            "projektliste": "projektliste", "referenz": "referenz", "zeugnis": "zeugnis",
        }
        for keyword, dtype in type_keywords.items():
            if keyword in fname_lower:
                doc_type = dtype
                break

        # Get all applications
        apps = conn.execute(
            "SELECT id, title, company, status, created_at FROM applications "
            "WHERE (profile_id=? OR profile_id IS NULL) "
            "ORDER BY created_at DESC",
            (pid,)
        ).fetchall()

        best_match = None
        best_confidence = 0
        best_is_archived = False
        # #743 (E17.1): Archiv-Status wie im E-Mail-Matcher (#389/#523)
        from .services.bewerbung_status import ARCHIV as _archive_statuses

        for app in apps:
            company = (app["company"] or "").lower()
            if not company or len(company) < 2:
                continue

            # Check company name match in filename (#177: with umlaut normalization)
            # Try full company name and significant parts
            company_parts = [company]
            company_normalized = self._normalize_umlauts(company)
            company_parts_normalized = [company_normalized]
            # Also try individual words > 3 chars (e.g. "Werft" from "Beispiel Werft GmbH")
            for part in company.split():
                if len(part) > 3:
                    company_parts.append(part.lower())
                    company_parts_normalized.append(self._normalize_umlauts(part.lower()))

            # Match against both original and normalized filenames
            company_match = (
                any(cp in fname_lower for cp in company_parts) or
                any(cp in fname_normalized for cp in company_parts_normalized)
            )

            if company_match and doc_type != "sonstiges":
                # High confidence: company + document type
                confidence = 0.95
            elif company_match:
                # Medium confidence: company only
                confidence = 0.7
            else:
                # Check time proximity (within 24h)
                from datetime import datetime, timedelta
                try:
                    created = datetime.fromisoformat(app["created_at"].replace("Z", "+00:00"))
                    if datetime.now(created.tzinfo or None) - created < timedelta(hours=24):
                        confidence = 0.3
                    else:
                        confidence = 0
                except Exception:
                    confidence = 0

            app_is_archived = (app["status"] or "").lower() in _archive_statuses
            # #743: bei gleicher Konfidenz aktive Bewerbung vor archivierter
            if confidence > best_confidence or (
                confidence == best_confidence and confidence > 0
                and best_is_archived and not app_is_archived
            ):
                best_confidence = confidence
                best_match = dict(app)
                best_is_archived = app_is_archived

        if not best_match:
            return {"match": None, "confidence": 0}

        result = {
            "match": {
                "bewerbung_id": best_match["id"][:8],
                "bewerbung_id_voll": best_match["id"],
                "firma": best_match["company"],
                "titel": best_match["title"],
                "status": best_match["status"],
            },
            "confidence": best_confidence,
            "doc_type": doc_type,
        }

        # Auto-link if confidence is high enough (#219: auch extraction_status setzen)
        # #743 (E17.2): Schwelle 0.7 → 0.9 — nur noch Firmenname+Doku-Typ
        # verknuepft automatisch. #743 (E17.1): Archiv-Bewerbungen nie.
        if best_confidence >= 0.9 and not best_is_archived:
            conn.execute(
                "UPDATE documents SET linked_application_id=?, "
                "extraction_status='angewendet', last_extraction_at=? WHERE id=?",
                (best_match["id"], _now(), doc_id)
            )
            # Add timeline event
            self.add_application_event(
                best_match["id"], "dokument",
                f"Dokument '{filename}' automatisch verknüpft (Konfidenz: {best_confidence:.0%})"
            )
            conn.commit()
            result["auto_verknuepft"] = True
        else:
            result["auto_verknuepft"] = False
            hinweis = (
                f"Möglicher Match mit '{best_match['company']}' "
                f"(Konfidenz: {best_confidence:.0%}). "
                f"Nutze dokument_verknuepfen('{doc_id}', '{best_match['id'][:8]}') "
                "um manuell zu verknuepfen."
            )
            if best_is_archived:
                hinweis += (
                    f" Achtung: Diese Bewerbung ist bereits abgeschlossen "
                    f"(Status: {best_match['status']}) — nur verknüpfen wenn "
                    "das Dokument eindeutig zu dieser alten Bewerbung gehört."
                )
            result["hinweis"] = hinweis
            # add_document verwirft den Rueckgabewert — den Vorschlag hier
            # loggen, damit nachvollziehbar bleibt, warum nichts verknuepft
            # wurde (#743).
            logger.info("Auto-Assign nur Vorschlag fuer '%s': %s", filename, hinweis)

        return result

    def link_document_to_application(self, doc_id, application_id: int, profile_id: str = None) -> bool:
        """Link a document to an application and create timeline entry (#176, #219)."""
        conn = self.connect()
        doc_row = self.get_document(str(doc_id), profile_id=profile_id)
        if not doc_row:
            return False
        app_query = "SELECT 1 FROM applications WHERE id=?"
        app_params: list[str] = [str(application_id)]
        if profile_id is not None:
            app_query += " AND (profile_id=? OR profile_id IS NULL)"
            app_params.append(profile_id)
        if not conn.execute(app_query, app_params).fetchone():
            return False
        update_query = (
            "UPDATE documents SET linked_application_id=?, "
            "extraction_status='angewendet', last_extraction_at=? WHERE id=?"
        )
        update_params: list[str] = [application_id, _now(), str(doc_id)]
        if profile_id is not None:
            update_query += " AND (profile_id=? OR profile_id IS NULL)"
            update_params.append(profile_id)
        cur = conn.execute(update_query, update_params)
        if cur.rowcount == 0:
            return False
        # Get filename for timeline entry (#176)
        filename = doc_row["filename"] if doc_row else "Dokument"
        conn.execute("""
            INSERT INTO application_events (application_id, status, event_date, notes)
            VALUES (?, 'dokument', ?, ?)
        """, (str(application_id), _now(), f"Dokument verknüpft: {filename}"))
        conn.commit()
        return True

    def get_documents_for_application(self, application_id: str, profile_id: str = None) -> list:
        """Return all documents linked to an application."""
        conn = self.connect()
        query = (
            "SELECT id, filename, filepath, doc_type, created_at, extraction_status "
            "FROM documents WHERE linked_application_id=?"
        )
        params: list[str] = [application_id]
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            params.append(profile_id)
        query += " ORDER BY created_at DESC"
        return [dict(r) for r in conn.execute(query, params).fetchall()]

    # === Jobs ===

    def _dedup_key(self, title: str, company: str) -> str:
        """v1.7.0-beta.64 (#641): Inhalts-Schluessel fuer Job-Duplikat-Erkennung.

        Normalisiert Titel + Firma so dass dieselbe Stelle von verschiedenen
        Quellen / zu verschiedenen Zeitpunkten den gleichen Key bekommt —
        auch wenn ihr Hash (URL/Timestamp-basiert) unterschiedlich ist.
        """
        import re as _re
        t = self._normalize_umlauts((title or "").strip())
        c = self._normalize_umlauts((company or "").strip())
        # Rechtsform-Suffixe + Klammerzusaetze raus (analog Bewerbungs-Dedup)
        c = _re.sub(r"\(.*?\)", "", c)
        c = _re.sub(r"\b(gmbh|ag|se|kg|kgaa|ohg|gbr|ug|co|mbh|e\.?v\.?|inc|ltd|llc)\b", "", c)
        # Alles ausser Buchstaben/Ziffern weg
        t = _re.sub(r"[^a-z0-9]+", "", t)
        c = _re.sub(r"[^a-z0-9]+", "", c)
        return f"{t}|{c}"

    # v1.7.74 (#892, beim Bauen gefunden): Spalten, die einen erneuten
    # Ingest UEBERLEBEN muessen.
    #
    # `save_jobs` schreibt mit `INSERT OR REPLACE` — und REPLACE loescht
    # die Zeile und legt sie neu an. Jede Spalte, die nicht in der
    # INSERT-Liste steht, ist danach NULL. Betroffen waren:
    #
    # * `analyse_urteil` und Geschwister (#1007) — das gelesene Urteil,
    #   die teuerste Auskunft im System, war nach dem naechsten
    #   Suchlauf weg.
    # * `dismiss_note` (#913) — der Freitext zur Aussortierung.
    # * `gesichtet_am`/`gesichtet_score` (#948) und `initial_score`
    #   (#892).
    #
    # Der Verlust faellt nicht auf: die Stelle sieht danach aus wie
    # eine, die nie beurteilt wurde. Genau die Bauform, die dieses
    # Projekt als "stille Null" kennt.
    #
    # Ein Guard-Test haelt fest, dass JEDE Spalte von `jobs` entweder
    # geschrieben oder hier gefuehrt wird — sonst faellt die naechste
    # neue Spalte in dieselbe Luecke.
    _BEWAHREN = (
        "analyse_urteil", "analyse_begruendung", "analyse_grundlage",
        "analyse_am", "analyse_profil_stand", "analyse_score",
        "gesichtet_am", "gesichtet_score",
        # v1.7.112 (#1051): worauf Urteil und Sichtung beruhen.
        "analyse_stand", "gesichtet_stand",
        "initial_score", "initial_score_rekonstruiert",
        "dismiss_note",
        # v1.7.82 (#1026): ohne diesen Eintrag loescht ein erneuter
        # Suchlauf die Herkunft, und der von Hand gesetzte Wert waere
        # beim naechsten automatischen Lauf wieder ueberschreibbar —
        # also genau die Luecke, die der Melder beschreibt, nur eine
        # Version spaeter. Das ist DoD 8e.
        "salary_quelle",
        # v1.7.94 (#950): eine berechnete Fahrstrecke kostet eine Anfrage
        # beim Routing-Dienst — ein erneuter Suchlauf darf sie nicht still
        # loeschen (DoD 8e).
        "fahrstrecke_km", "fahrzeit_min", "route_quelle",
        # v1.7.126 (#1077): die Herkunft einer von Hand gesetzten
        # Entfernung, dasselbe Muster wie `salary_quelle`.
        "entfernung_quelle",
        # v1.7.140 (#954): Erhebungszeitpunkte und Score-Grundlage. Ein
        # Lauf, der den Wert nicht neu erhebt, laesst sie stehen.
        "entfernung_am", "score_am", "score_stand",
        # #1250: das Zurueckholen durch den Menschen. Ohne diesen Eintrag
        # loeschte der naechste Suchlauf den Schutz vor der Automatik.
        "zurueckgeholt_am",
        # #1299: die Herkunft einer Handkorrektur an Anstellungsform, Umfang
        # und Remote-Stufe. Ohne diese Eintraege loeschte der naechste
        # Suchlauf den Schutz (DoD 8e).
        "art_quelle", "umfang_quelle", "remote_quelle",
        # #1396: was die lokale KI zu einer Stelle gesagt hat und ob sie richtig lag.
        # Ohne diese Eintraege loeschte der naechste Suchlauf das Gelernte (DoD 8e).
        "entschieden_von", "claude_gelesen_am", "ollama_gesehen_am",
        "ollama_urteil", "ollama_grund", "ollama_sicherheit",
        "ollama_lag_richtig", "ollama_grund_traf", "ollama_geprueft_am",
    )

    #: #1299: Merkmal -> Spalte, die festhaelt, dass der MENSCH es gesetzt hat.
    MERKMAL_QUELLE = {"employment_type": "art_quelle",
                      "arbeitsumfang": "umfang_quelle",
                      "remote_level": "remote_quelle"}

    def save_jobs(self, jobs: list) -> dict:
        """Persistiert Jobs (INSERT OR REPLACE).

        v1.6.5 (#553): Liefert Statistik zurueck:
        - new_per_source: dict[source, count] — Stellen, die noch nicht in der
          DB waren (echte Neuzugaenge).
        - total: insgesamt verarbeitete Jobs.

        v1.7.0-beta.64 (#641): Inhalts-Duplikat-Erkennung. Wenn eine Stelle
        mit gleichem normalisierten Titel+Firma aber anderem Hash schon
        aktiv existiert, wird der neue Eintrag als `duplikat` markiert
        (is_active=0) mit Verweis auf den Original-Hash in research_notes.
        So bleibt der Audit-Trail erhalten, aber die Stelle erscheint nicht
        doppelt in der aktiven Liste.

        v1.7.0-beta.72 (#645): Hard-Guard gegen leere URLs aus Scraper-Quellen.
        Wenn ein Scraper (alles ausser 'manuell' und 'email') eine Stelle ohne
        URL durchschiebt, wird das mit WARN-log markiert und `is_search_url`
        defensiv auf True gesetzt — damit der UI-Fallback greift und
        stellenbeschreibung_nachladen die Stelle nicht ins Leere schickt.
        Garantie aus #645: jobs.url-Inhalt ist entweder Detail-URL oder
        (mit Markierung) Such-URL; nie wieder leeres Feld ohne Indikator.
        """
        # #965: Entities aufloesen, BEVOR irgendetwas gespeichert,
        # gehasht oder gematcht wird.
        for _j in jobs or []:
            if not isinstance(_j, dict):
                continue
            for _feld in ("title", "company", "location", "description"):
                if _j.get(_feld):
                    _j[_feld] = _entities_aufloesen(_j[_feld])

        conn = self.connect()
        now = _now()
        # #954: Score-Grundlage — die Kriterien einmal je Aufruf.
        from .services import wahrheit as _wahrheit
        try:
            _kriterien_fuer_stand = self.get_search_criteria()
        except Exception:  # pragma: no cover
            _kriterien_fuer_stand = {}
        active_pid = self.get_active_profile_id()
        new_per_source: dict[str, int] = {}
        duplikate = 0
        wiederfunde_aufgeloest = 0  # #1084: Wiederfunde zusammengefuehrter Stellen
        ausland_erkannt = 0  # #732: nicht-DACH Stellen automatisch aussortiert
        stellenart_erkannt = 0  # #1015: Titel weist eine nicht gesuchte Art aus
        # Einmal je Lauf geladen, nicht je Stelle — ein Suchlauf
        # speichert hunderte Zeilen. `get_search_criteria` ist am
        # Methodennamen nachgeschlagen, nicht geraten (v1.7.67 MERKE 4).
        _art_kriterien = self.get_search_criteria() or {}
        leere_url_quellen: dict[str, int] = {}  # #645: Tracking pro source
        # #1250: Original -> Anzeigentext einer Dublette, wenn dem Original
        # der Text fehlt. Geschrieben NACH dem Lauf (eigener Weg mit Score).
        text_uebergaben: dict[str, str] = {}
        hand_neu_bewerten: list[str] = []  # #1299
        # Dedup-Index der bereits AKTIVEN Stellen pro Profil aufbauen
        # (key -> stored_hash des Originals)
        # #951: die aktiven Stellen EINMAL laden statt je neuer Stelle.
        # Neu angelegte haengen sich an, damit auch Duplikate INNERHALB
        # eines Laufs erkannt werden — das leistete vorher `dedup_index`.
        # Je Profil getrennt, weil die Suche profilgebunden ist.
        kandidaten_je_profil: dict[str, list] = {}
        # #1080: die bestaetigten Schreibweisen aus den Firmen-Eintraegen,
        # je Profil EINMAL gelesen (None = keine, dann wie bisher).
        kanon_je_profil: dict = {}
        # #645: Quellen, bei denen leere URL strukturell OK ist.
        # Alle anderen (XING, Stepstone, LinkedIn, Indeed, Bundesagentur,
        # Hays, Greenhouse, ...) MUESSEN eine URL liefern — sonst Regression.
        _URL_OPTIONAL_SOURCES = {"manuell", "email", "recruiter_inbound"}
        for job in jobs:
            job_pid = job.get("profile_id") or active_pid
            # #645: Guard fuer leere URLs aus Scraper-Quellen.
            src = (job.get("source") or "").strip()
            url_val = (job.get("url") or "").strip()
            # #1120: `_url_bewusst_leer` setzt ein Zulieferer, der die URL
            # absichtlich weglaesst (Google-Alert: jeder Link ist eine
            # Google-Suche). Sonst hiesse die Stelle "zeigt auf eine
            # Suchseite", obwohl sie gar keinen Link hat, und der Import
            # stuende als Regression in den Warnungen.
            if (not url_val and src and src not in _URL_OPTIONAL_SOURCES
                    and not job.get("_url_bewusst_leer")
                    and not src.startswith("plugin:")):  # J1 (#504): bewusste Zulieferung
                logger.warning(
                    "save_jobs: leere URL aus Scraper-Quelle %r (title=%r, "
                    "company=%r) — Regression-Indikator fuer #645, setze "
                    "is_search_url=1 als Fallback",
                    src, (job.get("title") or "")[:80],
                    (job.get("company") or "")[:60],
                )
                # Defensiv: is_search_url=True markieren, damit Auto-Refetch
                # und stellenbeschreibung_nachladen die Stelle korrekt skippen
                job["is_search_url"] = True
                leere_url_quellen[src] = leere_url_quellen.get(src, 0) + 1
            stored_hash = self.resolve_job_hash(job["hash"], job_pid)
            # Preserve existing score/pin state for pinned or manually scored jobs
            new_score = job.get("score", 0)
            new_pinned = 1 if job.get("is_pinned") else 0
            existing = conn.execute(
                "SELECT score, is_pinned, is_active, dismiss_reason, research_notes, "
                "description_snapshot, snapshot_at, snapshot_source, "
                "fachscore, rahmenscore, dismissed_at, dismissed_by "
                "FROM jobs WHERE hash=?", (stored_hash,)
            ).fetchone()
            is_new = existing is None
            # v1.7.127 (#1084): eine per `stelle_mergen` aufgeloeste Stelle
            # kommt nicht als Neufund zurueck. Der Wiederfund steht am
            # Master ("erneut gesehen") und zaehlt als Duplikat. Die
            # manuelle Anlage ist ausgenommen — dort entscheidet der Mensch.
            if is_new and not job.get("_manual_entry"):
                from .services import stellen_grabstein
                _master = stellen_grabstein.master_fuer(conn, stored_hash)
                if _master:
                    try:
                        stellen_grabstein.wiederfund(
                            conn, _master, src, url_val, now, job)
                    except Exception as _exc:  # pragma: no cover
                        logger.debug("Wiederfund nicht vermerkbar: %s", _exc)
                    duplikate += 1
                    wiederfunde_aufgeloest += 1
                    continue
            # #1250: der Text, auf dem der Score DIESES Laufs beruht - auch
            # wenn unten ein vorhandener Text die Zeile behaelt (#954-Stempel).
            _text_des_laufs = job.get("description")
            # #892: die Spalten, die ein REPLACE sonst auf NULL setzt.
            # Gelesen VOR dem Schreiben, zurueckgeschrieben danach.
            bewahrt = {}
            if not is_new:
                try:
                    _spalten = ", ".join(self._BEWAHREN)
                    _alt = conn.execute(
                        f"SELECT {_spalten} FROM jobs WHERE hash=?",
                        (stored_hash,)).fetchone()
                    if _alt:
                        bewahrt = {k: _alt[k] for k in self._BEWAHREN
                                   if _alt[k] is not None}
                except Exception as _exc:  # pragma: no cover
                    logger.debug("Bewahrte Spalten (#892): %s", _exc)
                # v1.7.82 (#1026, Befund 3): ein von Hand gesetztes
                # Gehalt ueberlebt den erneuten Suchlauf.
                #
                # `_BEWAHREN` genuegt dafuer NICHT: es schuetzt nur
                # Spalten AUSSERHALB der INSERT-Liste, und
                # `salary_min`/`salary_max` stehen darin. Ohne diese
                # Zeilen haette die Korrektur genau bis zum naechsten
                # Lauf gehalten — also so lange, dass man sie fuer
                # dauerhaft haelt, und kurz genug, dass sie unbemerkt
                # verschwindet.
                # #1250: ein Lauf OHNE Anzeigentext loescht keinen vorhandenen.
                # `description` steht in der INSERT-Liste; kam dieselbe Stelle
                # ueber einen Weg ohne Text (Plugin, Mail, Browser) erneut,
                # stand danach eine leere Beschreibung da - nachgeladen oder
                # von einer Dublette uebernommen war dann wieder weg.
                from .services.datenguete import hat_beschreibung as _hat_text_alt
                if not _hat_text_alt(job):
                    try:
                        _d = conn.execute(
                            "SELECT description FROM jobs WHERE hash=?",
                            (stored_hash,)).fetchone()
                        if _d and _hat_text_alt({"description": _d[0]}):
                            job["description"] = _d[0]
                    except Exception as _exc:  # pragma: no cover
                        logger.debug("Vorhandener Text (#1250): %s", _exc)
                if bewahrt.get("salary_quelle") == "mensch":
                    try:
                        _geh = conn.execute(
                            "SELECT salary_min, salary_max, salary_type, "
                            "salary_estimated FROM jobs WHERE hash=?",
                            (stored_hash,)).fetchone()
                        if _geh:
                            job["salary_min"] = _geh["salary_min"]
                            job["salary_max"] = _geh["salary_max"]
                            job["salary_type"] = _geh["salary_type"]
                            job["salary_estimated"] = _geh["salary_estimated"]
                    except Exception as _exc:  # pragma: no cover
                        logger.debug("Handgehalt (#1026): %s", _exc)
                # v1.7.126 (#1077): dasselbe fuer eine von Hand gesetzte
                # Entfernung. `distance_km`, `lat` und `lon` stehen in der
                # INSERT-Liste; ohne diese Zeilen rechnete der naechste
                # Lauf den Anzeigenort wieder hinein.
                if bewahrt.get("entfernung_quelle") == "mensch":
                    try:
                        _ort = conn.execute(
                            "SELECT distance_km, lat, lon FROM jobs "
                            "WHERE hash=?", (stored_hash,)).fetchone()
                        if _ort:
                            job["distance_km"] = _ort["distance_km"]
                            job["lat"] = _ort["lat"]
                            job["lon"] = _ort["lon"]
                            job.pop("fahrstrecke_km", None)
                    except Exception as _exc:  # pragma: no cover
                        logger.debug("Handentfernung (#1077): %s", _exc)
                # #1299: dasselbe fuer von Hand gesetzte Merkmale. Die
                # Spalten stehen in der INSERT-Liste, und Erkennung wie
                # Quelle liefern beim naechsten Lauf wieder ihren Wert.
                _hand_merkmale = [f for f, q in self.MERKMAL_QUELLE.items()
                                  if bewahrt.get(q) == "mensch"]
                if _hand_merkmale:
                    try:
                        _m = conn.execute(
                            f"SELECT {', '.join(_hand_merkmale)} FROM jobs "
                            "WHERE hash=?", (stored_hash,)).fetchone()
                        if _m:
                            for _f in _hand_merkmale:
                                job[f"_hand_{_f}"] = _m[_f]
                    except Exception as _exc:  # pragma: no cover
                        logger.debug("Handmerkmale (#1299): %s", _exc)
            # v1.7.62 (#1008 Befund 2): Gesamtwert und Aufteilung MUESSEN
            # aus demselben Lauf stammen. Bis hierher wurde der hoehere
            # alte `score` behalten, `fachscore`/`rahmenscore` aber
            # bedingungslos neu geschrieben — danach stand die Summe des
            # einen Laufs neben dem Gesamtwert eines anderen. Gemeldet als
            # "score 10.0 bei fachscore 0.0 und rahmenscore 0.0";
            # nachgestellt und bestaetigt. Die Aufteilung folgt deshalb
            # dem Wert, den sie erklaert.
            neue_teilscores = (job.get("_fachscore"), job.get("_rahmenscore"))
            # #954: hat dieser Lauf bewertet? (Teilscores kommen nur aus
            # calculate_score; ein Metadaten-Update traegt keine.)
            _score_dieses_laufs = job.get("_fachscore") is not None
            if existing:
                if existing["is_pinned"]:
                    new_pinned = 1
                if existing["score"] and existing["score"] > new_score:
                    new_score = existing["score"]
                    neue_teilscores = (existing["fachscore"],
                                       existing["rahmenscore"])
                    _score_dieses_laufs = False
                elif neue_teilscores == (None, None):
                    # Eine Aktualisierung ohne Bewertung (Metadaten,
                    # Beschreibung nachgeladen) darf die vorhandene
                    # Aufteilung nicht auf NULL setzen — sie gehoert
                    # weiterhin zum gespeicherten Wert.
                    neue_teilscores = (existing["fachscore"],
                                       existing["rahmenscore"])

            # #641: Inhalts-Duplikat-Check (nur fuer NEUE Stellen, nicht fuer
            # Updates an einem schon existierenden Hash)
            # #951: VOR dem Zweig gesetzt, nicht darin — sonst faellt die
            # Variable in den falschen Zweig und der Lesezugriff weiter
            # unten ist ein NameError, den nur der Kaltstart zeigt
            # (v1.7.54 MERKE 4).
            duplikat_notiz = ""
            is_active = 1
            dismiss_reason = None
            research_notes = job.get("research_notes")
            # v1.7.22 (#941): Der Aufrufer darf eine NEUE Stelle direkt
            # aussortiert anlegen — die Wiedergaenger-Automatik braucht
            # genau das. Bewusst nur fuer neue Stellen und nur mit
            # Begruendung: ohne diese Bedingung koennte ein beliebiger
            # Ingest-Pfad bestehende Stellen still abraeumen.
            if is_new and job.get("is_active") == 0 and job.get("dismiss_reason"):
                is_active = 0
                dismiss_reason = job.get("dismiss_reason")
            if not is_new:
                # v1.7.0-beta.64 (#641): Bestehenden Lifecycle-State erhalten —
                # re-ingestion darf eine vom User aussortierte Stelle NICHT
                # reaktivieren oder ihren dismiss_reason/Notizen ueberschreiben.
                # (INSERT OR REPLACE wuerde sonst die ganze Zeile neu schreiben.)
                is_active = existing["is_active"] if existing["is_active"] is not None else 1
                dismiss_reason = existing["dismiss_reason"]
                if existing["research_notes"]:
                    research_notes = existing["research_notes"]
            if is_new:
                # v1.7.72 (#951, C62): die Identitaetsfrage laeuft durch
                # EIN Nadeloehr. Bis hierher verglich dieser Weg exakt
                # (`_dedup_key`), waehrend `stelle_manuell_anlegen` mit
                # URL-Abgleich und Titel-Aehnlichkeit arbeitete — und
                # dort entscheidet das Ergebnis bereits, ob ueberhaupt
                # eine Zeile entsteht. Der SUCHLAUF, also der Weg, ueber
                # den fast alles hereinkommt, hatte die schwaechere
                # Regel. Gemessen ueber 2.491 Stellen: 53 Paare gegen
                # 116 sichere Zweitfunde.
                from .services import stellen_dublette
                if job_pid not in kandidaten_je_profil:
                    kandidaten_je_profil[job_pid] = [dict(r) for r in conn.execute(
                        "SELECT hash, title, company, url, location FROM jobs "
                        "WHERE is_active=1 AND (profile_id=? OR profile_id IS NULL)",
                        (job_pid,)
                    ).fetchall()]
                    # v1.7.127 (#1084): auch jede weitere bekannte URL
                    # einer aktiven Stelle — nicht nur die erste Anzeige.
                    from .services import stellen_grabstein
                    kandidaten_je_profil[job_pid].extend(
                        stellen_grabstein.fundstellen_kandidaten(conn, job_pid))
                kandidaten = kandidaten_je_profil[job_pid]
                if job_pid not in kanon_je_profil:
                    from .duplicate_detection import firmen_kanon
                    kanon_je_profil[job_pid] = firmen_kanon(self, job_pid)
                treffer = stellen_dublette.finde(job, [
                    k for k in kandidaten if k["hash"] != stored_hash],
                    kanon=kanon_je_profil[job_pid])
                original_hash = None
                if treffer and treffer["sicherheit"] == stellen_dublette.SICHER:
                    original_hash = treffer["stelle"]["hash"]
                if original_hash and original_hash != stored_hash:
                    # #951 AK 2: der wiederholte Fund wird zur
                    # ZUSATZINFORMATION statt zu einem neuen Eintrag.
                    # Die Stelle selbst wird trotzdem angelegt und
                    # aussortiert — sie ersatzlos zu verschlucken haette
                    # den Trichter aus #813 belogen und die Spur zum
                    # zweiten Portal gekappt.
                    is_active = 0
                    dismiss_reason = "duplikat"
                    pub_orig = self._public_job_hash(original_hash, job_pid)
                    # #956: der Protokolltext gehoert nach `dismiss_note`,
                    # nicht in den Recherche-Notizblock. Bis v1.7.71 stand
                    # er dort — und `ist_protokoll` erkannte ihn nicht, so
                    # dass die Zusammenfuehrung ihn als Recherche gewertet
                    # haette (gemessen: 9 von 107 Altzeilen).
                    duplikat_notiz = (
                        f"[Auto-Aussortierung] Duplikat von {pub_orig} "
                        f"({treffer['text']}). Beim Ingest erkannt.")
                    # #1250: es bleibt GENAU EINE Kopie aktiv - und sie soll
                    # die mit dem Volltext sein. Das Original behaelt Kennung,
                    # Urteil und Bewerbung; fehlt ihm der Text und bringt die
                    # neue Kopie einen, uebernimmt es ihn (nach dem Lauf, ueber
                    # `nachladen.text_uebernehmen`, samt Neubewertung). Bis
                    # hierher blieb die Titel-Kopie aktiv und der Volltext lag
                    # in der aussortierten Zeile.
                    from .services.datenguete import hat_beschreibung as _hat_text
                    if (_hat_text(job)
                            and original_hash not in text_uebergaben):
                        _orig_text = conn.execute(
                            "SELECT description FROM jobs WHERE hash=?",
                            (original_hash,)).fetchone()
                        if not _hat_text({"description": _orig_text[0]
                                          if _orig_text else ""}):
                            text_uebergaben[original_hash] = job.get("description")
                            duplikat_notiz += (
                                " Der Anzeigentext ging an das Original.")
                    duplikate += 1
                    # Die neue Fundstelle haengt am ORIGINAL — das ist der
                    # eigentliche Gewinn des Issues.
                    try:
                        from .services import stellen_quellen
                        stellen_quellen.tabelle_anlegen(conn)
                        conn.execute(
                            "INSERT OR IGNORE INTO job_sources "
                            "(job_hash, source, url, gefunden_am, "
                            "veroeffentlicht_am, suchbegriff) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            (original_hash, src or "unbekannt", url_val, now,
                             (job.get("veroeffentlicht_am") or ""),
                             (job.get("suchbegriff") or "")),
                        )
                    except Exception as _exc:  # pragma: no cover
                        logger.debug("Fundstelle nicht vermerkbar: %s", _exc)
                else:
                    duplikat_notiz = ""
                    # #951 AK 5: ein AEHNLICHER Titel wird MARKIERT, nicht
                    # zusammengefuehrt. Die Nutzervorgabe lautet Recall vor
                    # Praezision — zwei getrennte Eintraege sind aergerlich,
                    # eine falsch verschmolzene Stelle ist schlimmer.
                    if treffer and treffer["sicherheit"] == stellen_dublette.VERDACHT:
                        verdacht_hash = treffer["stelle"]["hash"]
                        if verdacht_hash != stored_hash:
                            duplikat_notiz = (
                                "[Auto-Aussortierung] Mögliches Duplikat von "
                                f"{self._public_job_hash(verdacht_hash, job_pid)} "
                                f"({treffer['text']}). NICHT zusammengeführt.")
                    # Diese Stelle traegt ihre eigene erste Fundstelle.
                    try:
                        from .services import stellen_quellen
                        stellen_quellen.tabelle_anlegen(conn)
                        conn.execute(
                            "INSERT OR IGNORE INTO job_sources "
                            "(job_hash, source, url, gefunden_am, "
                            "veroeffentlicht_am, suchbegriff) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            (stored_hash, src or "unbekannt", url_val, now,
                             (job.get("veroeffentlicht_am") or ""),
                             (job.get("suchbegriff") or "")),
                        )
                    except Exception as _exc:  # pragma: no cover
                        logger.debug("Fundstelle nicht vermerkbar: %s", _exc)

                # #732: Stellen mit erkennbar nicht-DACH Ort automatisch
                # aussortieren. Greift NUR fuer Scraper-Quellen — manuelle
                # und Email-Eintraege (bewusste User-Aktion) bleiben aktiv.
                # Der Entfernungs-Malus reicht hier nicht (gedeckelt) und
                # globale Remote-Aggregatoren liefern falsche Naehe-Werte
                # (z.B. 533 km statt ~10.000 km fuer "Brazil").
                if (is_active and src and src not in _URL_OPTIONAL_SOURCES
                        and not job.get("_manual_entry")):
                    from .services.geocoding_service import is_non_dach_location
                    if is_non_dach_location(job.get("location") or ""):
                        is_active = 0
                        dismiss_reason = "zu_weit_entfernt"
                        _geo_note = (
                            f"Automatisch aussortiert: Ort "
                            f"'{job.get('location')}' liegt erkennbar "
                            f"ausserhalb DACH (#732)."
                        )
                        research_notes = (
                            f"{research_notes} | {_geo_note}"
                            if research_notes else _geo_note
                        )
                        ausland_erkannt += 1

                # #1015: `stellentypen` hatte keinen filternden Leser.
                # Die Stelle wird NUR aussortiert, wenn der TITEL die Art
                # ausweist — die Angabe der Quelle taugt nicht dafuer
                # (`bundesagentur` schreibt fuer jede Stelle
                # `festanstellung`). Positiver Beleg statt Verdacht, wie
                # bei der DACH-Pruefung darueber (#996).
                if (is_active and src and src not in _URL_OPTIONAL_SOURCES
                        and not job.get("_manual_entry")):
                    from .services import stellenart as _art_modul
                    # v1.7.84 (#1023): gefiltert wird NUR ueber die
                    # Anstellungsform. Der Umfang steht bei 993 von
                    # 1.110 Stellen gar nicht da und ist oft
                    # verhandelbar — ein Ausschluss darauf traefe vor
                    # allem die, bei denen die Angabe nur fehlt.
                    _unerwuenscht = _art_modul.unerwuenscht(job, _art_kriterien)
                    if _unerwuenscht:
                        is_active = 0
                        dismiss_reason = "unpassendes_arbeitsmodell"
                        _art_note = (
                            f"Automatisch aussortiert: "
                            f"{_unerwuenscht['grund']} (#1015)"
                        )
                        research_notes = (
                            f"{research_notes} | {_art_note}"
                            if research_notes else _art_note
                        )
                        stellenart_erkannt += 1

            # v1.7.84 (#1023): beide Merkmale werden GESCHRIEBEN, auch
            # wenn nicht gefiltert wird. Bis v1.7.83 hat `stellenart`
            # zwar ENTSCHIEDEN, aber nichts abgelegt — deshalb standen
            # die 102 Teilzeitstellen des Melders weiterhin als
            # `festanstellung` in der Datenbank, obwohl die Erkennung
            # sie erkannte. Eine Erkennung, deren Ergebnis nirgends
            # landet, ist fuer jede Anzeige und jeden Filter unsichtbar.
            try:
                from .services import stellenart as _merk_modul
                _merk = _merk_modul.merkmale(job)
                _employment_type = _merk["form"]
                _arbeitsumfang = _merk["umfang"]
                _befristet = 1 if _merk["befristet"] else 0
            except Exception as _exc:  # pragma: no cover — nie den Lauf stoppen
                logger.debug("Stellen-Merkmale (#1023): %s", _exc)
                _employment_type = job.get("employment_type")
                _arbeitsumfang = None
                _befristet = None
            # #1299: eine Handkorrektur geht der Erkennung und der Quelle vor.
            # Brachte der Lauf einen anderen Wert, beruhen seine Punkte auf
            # diesem - die Stelle wird nach dem Lauf neu bewertet.
            _vorher = (_employment_type, _arbeitsumfang, job.get("remote_level"))
            if "_hand_employment_type" in job:
                _employment_type = job["_hand_employment_type"]
            if "_hand_arbeitsumfang" in job:
                _arbeitsumfang = job["_hand_arbeitsumfang"]
            if "_hand_remote_level" in job:
                job["remote_level"] = job["_hand_remote_level"]
            if _vorher != (_employment_type, _arbeitsumfang, job.get("remote_level")) and any(
                    k.startswith("_hand_") for k in job):
                hand_neu_bewerten.append(stored_hash)

            # v1.7.64 (#1010): `save_jobs` sortiert selbst aus — Wiedergaenger
            # (#941), Duplikat (#641) und Nicht-DACH-Ort (#732), alle drei nur
            # beim ANLEGEN. Der Kommentar zu #913 nennt `dismiss_job` das
            # Nadeloehr ALLER dismiss-Writes; fuer den Anlege-Weg stimmt das
            # nicht, und ohne diese Zeilen traegt ausgerechnet die Automatik
            # kein Datum — waehrend das Protokoll sie ausweisen soll.
            # Bestehende Zeilen behalten ihren Zeitpunkt: ein erneuter Ingest
            # sortiert nichts neu aus, er schreibt die Zeile nur neu.
            # Alle drei Anlage-Zweige (Wiedergaenger #941, Duplikat #641,
            # Nicht-DACH #732) sind Entscheidungen der Automatik — der
            # Mensch hat diese Stelle nie gesehen.
            if is_new:
                dismissed_at_wert = None if is_active else now
                dismissed_by_wert = None if is_active else "automatik"
            else:
                dismissed_at_wert = existing["dismissed_at"]
                dismissed_by_wert = existing["dismissed_by"]

            # C23 (#687): unveraenderlicher Beschreibungs-Snapshot.
            # Bestand hat Vorrang (INSERT OR REPLACE wuerde ihn sonst
            # verlieren); ist keiner da und die neue Beschreibung traegt
            # (>= 50 Zeichen), wird er GENAU EINMAL gefuellt.
            snap = snap_at = snap_src = None
            if not is_new:
                snap = existing["description_snapshot"]
                snap_at = existing["snapshot_at"]
                snap_src = existing["snapshot_source"]
            desc_val = (job.get("description") or "").strip()
            if not snap and len(desc_val) >= 50:
                snap = job.get("description")
                snap_at = now
                snap_src = "anlage" if is_new else "ingest_update"

            conn.execute("""
                INSERT OR REPLACE INTO jobs (hash, title, company, location, url,
                    source, description, score, remote_level, distance_km,
                    salary_info, salary_min, salary_max, salary_type, salary_estimated,
                    employment_type, is_pinned, lat, lon, veroeffentlicht_am,
                    is_search_url, profile_id, found_at, updated_at, is_active,
                    dismiss_reason, research_notes,
                    description_snapshot, snapshot_at, snapshot_source,
                    fachscore, rahmenscore, dismissed_at, dismissed_by,
                    arbeitsumfang, befristet)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                stored_hash, job.get("title"), job.get("company"),
                job.get("location"), job.get("url"), job.get("source"),
                job.get("description"), new_score,
                job.get("remote_level", "unbekannt"),
                job.get("distance_km"), job.get("salary_info"),
                *_gehalt_gesund(job.get("salary_min"),
                                job.get("salary_max")),
                job.get("salary_type"), job.get("salary_estimated", 0),
                # v1.7.84 (#1023): die ERKANNTE Form, nicht die rohe
                # Angabe der Quelle — sonst bleibt `festanstellung`
                # stehen, obwohl der Titel "Werkstudent" sagt.
                # #1335: nicht angegeben bleibt "", nie still "festanstellung".
                _employment_type or job.get("employment_type") or "",
                new_pinned, job.get("lat"), job.get("lon"),
                job.get("veroeffentlicht_am"),
                1 if job.get("is_search_url") else 0,
                job_pid, job.get("found_at", now), now, is_active,
                dismiss_reason, research_notes,
                snap, snap_at, snap_src,
                # v1.7.22 (#942): calculate_score legt die Teilscores am
                # Job-Dict ab. Fehlen sie (manuelle Anlage, Ingest ohne
                # Bewertung), bleibt die Spalte NULL statt 0 — 0 waere
                # eine Aussage, NULL ist ehrlich "nicht bewertet".
                # v1.7.62 (#1008): welcher Lauf gilt, entscheidet oben.
                neue_teilscores[0], neue_teilscores[1],
                dismissed_at_wert, dismissed_by_wert,
                _arbeitsumfang, _befristet
            ))
            # #892: zurueckschreiben, was das REPLACE geloescht hat.
            # Muss VOR dem Erst-Score laufen, damit der bewahrte Wert
            # dort steht, wenn die NULL-Bedingung darunter greift.
            if bewahrt:
                try:
                    _setz = ", ".join(f"{k}=?" for k in bewahrt)
                    conn.execute(f"UPDATE jobs SET {_setz} WHERE hash=?",
                                 (*bewahrt.values(), stored_hash))
                except Exception as _exc:  # pragma: no cover
                    logger.debug("Bewahrte Spalten zurueck (#892): %s", _exc)

            # v1.7.94 (#950): eine eben berechnete Fahrstrecke gewinnt
            # gegen die bewahrte. Die Spalten stehen nicht in der
            # INSERT-Liste — ohne diese Zeilen kaeme ein neuer Wert nie an.
            if job.get("fahrstrecke_km") is not None:
                try:
                    conn.execute(
                        "UPDATE jobs SET fahrstrecke_km=?, fahrzeit_min=?, "
                        "route_quelle=? WHERE hash=?",
                        (job.get("fahrstrecke_km"), job.get("fahrzeit_min"),
                         job.get("route_quelle"), stored_hash))
                except Exception as _exc:  # pragma: no cover
                    logger.debug("Fahrstrecke (#950): %s", _exc)

            # v1.7.140 (#954): Erhebungszeitpunkt und Grundlage stempeln —
            # nur, wenn DIESER Lauf den Wert erhoben hat. Sonst bleibt der
            # bewahrte Stempel (#892) stehen.
            try:
                _stempel = {}
                if (job.get("distance_km") is not None
                        and bewahrt.get("entfernung_quelle") != "mensch"):
                    _stempel["entfernung_am"] = now
                if _score_dieses_laufs:
                    _stempel["score_am"] = now
                    _stempel["score_stand"] = _wahrheit.score_stand(
                        _text_des_laufs, _kriterien_fuer_stand)
                if _stempel:
                    _setz = ", ".join(f"{k}=?" for k in _stempel)
                    conn.execute(f"UPDATE jobs SET {_setz} WHERE hash=?",
                                 (*_stempel.values(), stored_hash))
            except Exception as _exc:  # pragma: no cover
                logger.debug("Stempel (#954): %s", _exc)

            # #1396: die Anlage-Zweige (Wiedergaenger, Dublette, Nicht-DACH) sind
            # Regeln der Automatik, keine Entscheidung eines Menschen.
            if is_new and not is_active:
                conn.execute(
                    "UPDATE jobs SET entschieden_von='regel' WHERE hash=? "
                    "AND entschieden_von IS NULL", (stored_hash,))

            # v1.7.74 (#892, C64): der Erst-Score. Er wird NUR beim
            # ersten Speichern gesetzt und danach nie wieder angefasst —
            # sonst waere er der aktuelle Score unter anderem Namen.
            # Die Schwelle `min_score_schwelle` filtert beim SPEICHERN
            # (#1008), also ist genau dieser Wert die richtige
            # Grundlage fuer ihre Empfehlung.
            if is_new:
                try:
                    conn.execute(
                        "UPDATE jobs SET initial_score=?, "
                        "initial_score_rekonstruiert=0 WHERE hash=? "
                        "AND initial_score IS NULL",
                        (float(new_score or 0), stored_hash))
                except Exception as _exc:  # pragma: no cover
                    logger.debug("Erst-Score (#892): %s", _exc)

            # #913: Freitext gehoert nach dismiss_note, nie ins Lern-Feld.
            # #951/#956: das gilt auch fuer den Duplikat-Vermerk. Bis
            # v1.7.71 stand er in `jobs.research_notes` — dem Notizblock
            # fuer die Firmen-Recherche. Die Zusammenfuehrung aus #956
            # haette ihn deshalb als Recherche gewertet und in die Liste
            # des Menschen gelegt (gemessen: 9 von 107 Altzeilen).
            _notiz = job.get("dismiss_note") or duplikat_notiz
            # #1250: hat die Dubletten-Erkennung den Grund gesetzt, gehoert
            # ihre Notiz dazu - nicht die einer Automatik, die dieselbe Stelle
            # vorher aussortiert hatte (gemessen: Grund `duplikat` mit der
            # Notiz "Wiedergaenger nach Fachgebiet ... befristet").
            if dismiss_reason == "duplikat" and duplikat_notiz:
                _notiz = duplikat_notiz
            if is_new and _notiz:
                try:
                    conn.execute("UPDATE jobs SET dismiss_note=? WHERE hash=?",
                                 (_notiz[:500], stored_hash))
                except Exception:
                    pass
            if is_new and is_active:
                src = job.get("source") or "unbekannt"
                new_per_source[src] = new_per_source.get(src, 0) + 1
                # #951: die frisch angelegte Stelle ist ab jetzt selbst
                # Kandidatin — sonst blieben Duplikate INNERHALB eines
                # Laufs unerkannt, und genau die liefert ein Suchlauf
                # ueber mehrere Portale.
                kandidaten_je_profil.setdefault(job_pid, []).append({
                    "hash": stored_hash,
                    "title": job.get("title"),
                    "company": job.get("company"),
                    "url": job.get("url"),
                    # #1333: ohne den Ort galt der zweite Standort im
                    # selben Lauf als Dublette des ersten.
                    "location": job.get("location"),
                })
        conn.commit()
        # #1250: die behaltene Kopie bekommt den Volltext ihrer Dublette.
        # Derselbe Weg wie das Nachladen (Text, Snapshot, Gehalt, Score).
        # #1299: Stellen mit Handkorrektur, deren Lauf einen anderen Wert brachte.
        if hand_neu_bewerten:
            try:
                from .services.stelle_aendern import neu_bewerten as _neu_bewerten
                _neu_bewerten(self, hand_neu_bewerten)
            except Exception as _exc:  # pragma: no cover - nie den Lauf stoppen
                logger.warning("Neubewertung nach Handkorrektur (#1299): %s", _exc)
        texte_uebergeben = 0
        if text_uebergaben:
            from .services import nachladen as _nachladen
            for _orig, _text in text_uebergaben.items():
                try:
                    # `get_job` sucht im aktiven Profil; liegt das Original
                    # in einem anderen, schreibt der Weg nichts - dann wird
                    # auch nichts gezaehlt.
                    if not self.get_job(_orig):
                        continue
                    # kopf=None: eine SICHERE Dublette hat dieselbe Firma,
                    # und der Ort wird nicht aus einer fremden Zeile geraten.
                    _nachladen.text_uebernehmen(self, _orig, _text,
                                                herkunft="dublette", kopf=None)
                    texte_uebergeben += 1
                except Exception as _exc:  # pragma: no cover - nie den Lauf stoppen
                    logger.warning("Text der Dublette nicht uebernommen (%s): %s",
                                   _orig, _exc)
        result = {
            "new_per_source": new_per_source,
            "total": len(jobs),
            "duplikate_erkannt": duplikate,
            "wiederfunde_aufgeloest": wiederfunde_aufgeloest,
            "ausland_erkannt": ausland_erkannt,
            "stellenart_erkannt": stellenart_erkannt,
        }
        if texte_uebergeben:
            result["texte_von_dubletten"] = texte_uebergeben
        if leere_url_quellen:
            # #645: sichtbar machen, damit job_runner / scraper_health das
            # an scraper_diagnose weiterreichen koennen.
            result["leere_url_warnungen"] = leere_url_quellen
        return result

    def get_active_jobs(self, filters: Optional[dict] = None,
                        exclude_blacklisted: bool = False,
                        exclude_applied: bool = False) -> list:
        """Get active jobs with optional filtering (#118, #121).

        Args:
            filters: dict with source, employment_type, min_score
            exclude_blacklisted: exclude jobs from blacklisted companies
            exclude_applied: exclude jobs that already have an application
        """
        conn = self.connect()
        pid = self.get_active_profile_id()
        query = "SELECT * FROM jobs WHERE is_active=1 AND (profile_id=? OR profile_id IS NULL)"
        params: list = [pid]
        if filters:
            if filters.get("source"):
                # v1.6.5 (#557): Partial-Match fuer source — "linkedin" muss
                # auch "jobspy_linkedin" treffen, "indeed" auch "jobspy_indeed".
                # Exact-Match nur wenn Quelle bereits voll qualifiziert ist.
                src = filters["source"]
                if "_" in src or src in ("manuell", "google_jobs"):
                    query += " AND source=?"
                    params.append(src)
                else:
                    query += " AND (source=? OR source LIKE ?)"
                    params.append(src)
                    params.append(f"%{src}%")
            if filters.get("employment_type"):
                query += " AND employment_type=?"
                params.append(filters["employment_type"])
            if filters.get("min_score"):
                query += " AND score>=?"
                params.append(filters["min_score"])
        query += " ORDER BY is_pinned DESC, score DESC, found_at DESC"
        jobs = [self._serialize_job_row(r) for r in conn.execute(query, params).fetchall()]

        # Blacklist filter (#121): exclude jobs from blacklisted companies
        #
        # v1.7.41 (#992/C52): lief bis hier als EIGENE Fassung — Firmen
        # per GLEICHHEIT statt Substring (also anders als ueberall sonst)
        # und ohne die Titel-Ausnahme aus #790. Eine Stelle, die
        # `is_company_blacklisted` durchliess, verschwand damit trotzdem
        # aus genau der Liste, die der Mensch ansieht. Jetzt derselbe
        # Aufruf wie alle anderen.
        if exclude_blacklisted:
            bl_entries = self.get_blacklist()
            if bl_entries:
                from .services import blacklist_regel
                jobs = [j for j in jobs
                        if not blacklist_regel.treffer(
                            bl_entries, j.get("company") or "",
                            j.get("title") or "")]

        # Applied filter (#118): exclude jobs already applied to
        if exclude_applied:
            applied_hashes = {
                r["job_hash"] for r in self.get_applications()
                if r.get("job_hash") and r.get("status") not in _bewerbung_archiv()
            }
            if applied_hashes:
                jobs = [j for j in jobs if j["hash"] not in applied_hashes]

        return jobs

    def get_dismissed_jobs(self) -> list:
        conn = self.connect()
        pid = self.get_active_profile_id()
        return [self._serialize_job_row(r) for r in conn.execute(
            "SELECT * FROM jobs WHERE is_active=0 AND (profile_id=? OR profile_id IS NULL) ORDER BY updated_at DESC",
            (pid,)
        ).fetchall()]

    #: Spalten, die bei langen Anzeigen gross werden (SQLite legt sie auf
    #: Ueberlaufseiten ab) und die die Wiedergaenger-Pruefung nicht braucht (#1154).
    _SCHWERE_JOBSPALTEN = ("description", "research_notes", "description_snapshot",
                           "analyse_begruendung")

    def get_dismissed_jobs_schlank(self) -> list:
        """Die Aussortierten OHNE die langen Texte (#1154).

        Dieselbe Menge und Reihenfolge wie `get_dismissed_jobs`, aber ohne
        Beschreibung, Recherche-Notizen, Schnappschuss und Analyse-Begruendung.
        Statt der Beschreibung steht `description_laenge` in der Zeile: die
        Wiedergaenger-Pruefung braucht von ihr nur die Laenge, ob ein Urteil
        auf einem Anzeigen-Rumpf beruhte. Gemessen mit 1.200 aktiven Stellen,
        100 Bewerbungen und 2.000 Aussortierten zu je 8 KB Text: `SELECT *`
        liest die Ueberlaufseiten jeder Stelle (2,9 s je `stellen_anzeigen`),
        das schlanke Lesen nicht.

        Die Laenge zaehlt wie `len(text.strip())` in Python: SQLite entfernt
        mit TRIM nur Leerzeichen, deshalb stehen Tabulator und Zeilenumbruch
        ausdruecklich dabei.
        """
        conn = self.connect()
        pid = self.get_active_profile_id()
        spalten = [r["name"] for r in conn.execute("PRAGMA table_info(jobs)")]
        leicht = ", ".join(f'"{c}"' for c in spalten if c not in self._SCHWERE_JOBSPALTEN)
        laenge = ("LENGTH(TRIM(description, ' ' || char(9) || char(10) || char(13))) "
                  "AS description_laenge") if "description" in spalten else "NULL AS description_laenge"
        return [self._serialize_job_row(r) for r in conn.execute(
            f"SELECT {leicht}, {laenge} FROM jobs WHERE is_active=0 "
            "AND (profile_id=? OR profile_id IS NULL) ORDER BY updated_at DESC",
            (pid,)
        ).fetchall()]

    def fachwert_zeilen_aussortiert(self) -> list:
        """(score, dismiss_reason) aller Aussortierten — nur zwei Spalten (#1407).

        Dieselbe Menge wie `get_dismissed_jobs`, aber ohne die Anzeigentexte
        und ohne Serialisierung. Die Schwellen-Stufen brauchten bisher je
        Aufruf den ganzen Bestand (0,3 s bei 4.500 Stellen).
        """
        conn = self.connect()
        pid = self.get_active_profile_id()
        return [{"score": r["score"], "dismiss_reason": r["dismiss_reason"]}
                for r in conn.execute(
                    "SELECT score, dismiss_reason FROM jobs WHERE is_active=0 "
                    "AND (profile_id=? OR profile_id IS NULL)", (pid,)).fetchall()]

    def fachwert_scores_beworben(self) -> list:
        """Der gespeicherte Score der Stelle je Bewerbung (#1407).

        `applications.job_hash` traegt den oeffentlichen Hash, `jobs.hash` den
        profil-praefixierten — `_find_job_row` loest beide Formen auf. Eine
        Bewerbung ohne auffindbare Stelle oder ohne Score faellt weg, wie bei
        `get_job` in der Fassung bis 1.8.7.
        """
        conn = self.connect()
        pid = self.get_active_profile_id()
        werte = []
        for r in conn.execute(
                "SELECT job_hash FROM applications "
                "WHERE (profile_id=? OR profile_id IS NULL)", (pid,)).fetchall():
            if not r["job_hash"]:
                continue
            zeile = self._find_job_row(r["job_hash"])
            if zeile is not None and zeile["score"] is not None:
                werte.append(float(zeile["score"]))
        return werte

    def count_dismissed_jobs(self) -> int:
        """Wie viele Stellen sind aussortiert — gezaehlt, nicht geladen (#1143).

        Der Stellen-Tab nannte die Zahl bisher mit `len(get_dismissed_jobs())`,
        einem `SELECT *` samt aller Anzeigentexte: bei 20.000 Aussortierten
        zwei bis drei Sekunden je Aufruf, fuer eine Zahl. Dieselbe Menge
        wie `get_dismissed_jobs`.
        """
        conn = self.connect()
        pid = self.get_active_profile_id()
        return conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE is_active=0 "
            "AND (profile_id=? OR profile_id IS NULL)", (pid,)
        ).fetchone()[0]

    def get_auto_dismissed_jobs(self, limit: int = 20) -> list:
        """Die zuletzt AUTOMATISCH aussortierten Stellen (#941).

        Bewusst NICHT der ganze Aussortiert-Bestand — der liegt bei ueber
        2.000 Eintraegen und ist als Rueckhol-Liste unbrauchbar. Gezeigt
        wird nur, was die Automatik ohne Rueckfrage entschieden hat: das
        ist der Teil, den der Nutzer nie gesehen hat und der deshalb
        einsehbar bleiben muss.
        """
        conn = self.connect()
        pid = self.get_active_profile_id()
        return [self._serialize_job_row(r) for r in conn.execute(
            "SELECT * FROM jobs WHERE is_active=0 "
            "AND dismiss_reason LIKE 'auto:%' "
            "AND (profile_id=? OR profile_id IS NULL) "
            "ORDER BY updated_at DESC LIMIT ?",
            (pid, max(1, int(limit or 20)))
        ).fetchall()]

    def set_job_analysis(self, job_hash: str, urteil: str,
                         begruendung: str = "", grundlage: str = "") -> bool:
        """Legt den Befund einer Detailanalyse AN DER STELLE ab (#1007).

        Das Nadeloehr fuer alle Analyse-Writes — dieselbe Rolle wie
        `dismiss_job` fuer die Ablehnungsgruende (#913). Hier und nur
        hier wird das Vokabular durchgesetzt, der Zeitpunkt gesetzt und
        der Profil-Stand festgehalten. Ohne diesen einen Ort haette der
        naechste Schreibweg wieder ein eigenes Vokabular.

        Ein Urteil ausserhalb der vier Kategorien wird ABGEWIESEN, nicht
        normalisiert: hier gibt es kein sinnvolles "sonstiges", und ein
        still umgedeutetes Urteil waere schlimmer als gar keines (#980).

        Returns:
            True, wenn geschrieben wurde. False, wenn die Stelle nicht
            existiert — der Aufrufer darf nicht "gespeichert" melden,
            wo nichts gespeichert wurde (#997).
        """
        from .services.passung import KATEGORIEN, grundlage_stand, profil_stand
        wert = (urteil or "").strip().upper()
        if wert not in KATEGORIEN:
            raise ValueError(
                f"urteil muss eines von {', '.join(KATEGORIEN)} sein, "
                f"nicht '{urteil}'.")
        target_hash = self.resolve_job_hash(job_hash)
        if not target_hash:
            return False
        conn = self.connect()
        # #948: der Score ZUM ZEITPUNKT des Urteils. Er wird hier
        # gelesen und nicht vom Aufrufer entgegengenommen — sonst
        # entstuende ein zweiter Weg, auf dem eine andere Zahl
        # hineinkaeme als die, gegen die spaeter verglichen wird.
        cur_score = conn.execute(
            "SELECT COALESCE(score, 0), description FROM jobs WHERE hash=?",
            (target_hash,)).fetchone()
        score_jetzt = float(cur_score[0]) if cur_score else 0.0
        # v1.7.112 (#1051): worauf das Urteil beruht — Profil, Anzeigentext
        # und Suchkriterien. Daran misst `passung.ueberholt`, nicht mehr am
        # Score, der auf mehreren Wegen verschieden entsteht.
        profil = self.get_profile()
        stand = grundlage_stand(
            profil, {"description": cur_score[1] if cur_score else ""},
            self.get_search_criteria())
        cur = conn.execute(
            "UPDATE jobs SET analyse_urteil=?, analyse_begruendung=?, "
            "analyse_grundlage=?, analyse_am=?, analyse_profil_stand=?, "
            "analyse_score=?, analyse_stand=?, updated_at=? WHERE hash=?",
            (wert, (begruendung or "").strip()[:4000],
             (grundlage or "detailanalyse").strip()[:80],
             _now(), profil_stand(profil), score_jetzt, stand,
             _now(), target_hash),
        )
        # #1396: Claude hat Anzeige und Profil gelesen. Das ist seine
        # Entscheidung, ausser der Mensch hat bereits selbst entschieden
        # (sein Wort bleibt); danach die Gegenprobe gegen die lokale KI.
        if wert in ("EMPFOHLEN", "BEDINGT", "NICHT_EMPFOHLEN"):
            conn.execute(
                "UPDATE jobs SET claude_gelesen_am=?, entschieden_von="
                "CASE WHEN entschieden_von='mensch' THEN 'mensch' ELSE 'claude' END "
                "WHERE hash=?", (_now(), target_hash))
        else:
            conn.execute("UPDATE jobs SET claude_gelesen_am=? WHERE hash=?",
                         (_now(), target_hash))
        conn.commit()
        try:
            from .services import ki_lernen
            ki_lernen.nach_entscheidung(conn, target_hash)
        except Exception as _exc:  # pragma: no cover
            logger.debug("KI-Gegenprobe (#1396): %s", _exc)
        return cur.rowcount > 0

    def mark_job_sighted(self, job_hash: str) -> bool:
        """Haelt fest, DASS eine Stelle vertieft angesehen wurde (#948).

        Das ist ausdruecklich KEIN Urteil. `set_job_analysis` speichert,
        was ein Mensch nach dem Lesen entschieden hat; hier steht nur,
        dass die Fit-Analyse ueber diese Stelle gelaufen ist und mit
        welchem Score. Beides gleich zu behandeln waere die
        Verwechslung aus #989 — "angesehen" ist nicht "beurteilt".

        Der Score wird NICHT veraendert. `fit_analyse` ist seit #963 ein
        reines Lesewerkzeug, weil ein stiller Score-Write die Rangfolge
        verschob; diese Spur schreibt deshalb ausschliesslich in zwei
        Felder, die in keine Sortierung und in keine Rechnung eingehen.

        Returns:
            True, wenn geschrieben wurde. False, wenn es die Stelle
            nicht gibt (#997).
        """
        target_hash = self.resolve_job_hash(job_hash)
        if not target_hash:
            return False
        conn = self.connect()
        zeile = conn.execute(
            "SELECT COALESCE(score, 0), description FROM jobs WHERE hash=?",
            (target_hash,)).fetchone()
        if not zeile:
            return False
        # v1.7.112 (#1051): derselbe Stand wie beim Urteil — sonst hinge
        # "ueberholt" bei der Sichtung weiter am Score.
        from .services.passung import grundlage_stand
        stand = grundlage_stand(self.get_profile(),
                                {"description": zeile[1]},
                                self.get_search_criteria())
        # Bewusst OHNE `updated_at`: eine Sichtung ist keine Aenderung
        # an der Stelle, und `updated_at` traegt anderswo Bedeutung
        # (Wiedergaenger, Anzeigenalter).
        cur = conn.execute(
            "UPDATE jobs SET gesichtet_am=?, gesichtet_score=?, "
            "gesichtet_stand=? WHERE hash=?",
            (_now(), float(zeile[0]), stand, target_hash),
        )
        conn.commit()
        return cur.rowcount > 0

    def clear_job_analysis(self, job_hash: str) -> bool:
        """Loescht den Befund — fuer den Fall, dass er falsch war."""
        target_hash = self.resolve_job_hash(job_hash)
        if not target_hash:
            return False
        conn = self.connect()
        cur = conn.execute(
            "UPDATE jobs SET analyse_urteil=NULL, analyse_begruendung=NULL, "
            "analyse_grundlage=NULL, analyse_am=NULL, "
            "analyse_profil_stand=NULL, analyse_stand=NULL, "
            "updated_at=? WHERE hash=?",
            (_now(), target_hash),
        )
        conn.commit()
        return cur.rowcount > 0

    def dismiss_job(self, job_hash: str, reason: str, herkunft: str = "ich",
                    notiz: str = "", entschieden_von: str = "") -> bool:
        """Sortiert eine Stelle aus. `notiz` ist der Freitext dazu (#956).

        Vor v1.7.70 haengten drei Aufrufer ihren Protokolltext an
        `jobs.research_notes` — die Spalte des manuellen
        Firmen-Recherche-Notizblocks. Damit stand ein Aussortier-Protokoll
        in derselben Spalte wie eine Recherche, und die Anzeige zeigte
        beides nebeneinander als "Recherche". Gemessen am 10.09.2026: von
        143 gefuellten Spalten trugen **30 ein Protokoll statt einer
        Recherche**.

        Der richtige Ort gibt es seit #913: `dismiss_note`. Diese
        Funktion ist ohnehin das Nadeloehr aller dismiss-Writes — den
        Freitext hier entgegenzunehmen ist eine Zeile, drei Aufrufer
        weniger auf der falschen Spalte.
        """
        conn = self.connect()
        target_hash = self.resolve_job_hash(job_hash)
        if not target_hash:
            return False  # #1095: der Aufrufer soll wissen, dass nichts geschah
        # #1250: eine Automatik sortiert keine Stelle aus, die der Mensch
        # zurueckgeholt hat oder zu der ein gelesenes Urteil EMPFOHLEN/BEDINGT
        # vorliegt. Die Aufrufer fragen die Regel vorher; hier ist der
        # doppelte Boden fuer jeden Weg, der das vergisst.
        if herkunft == "automatik":
            from .services import aussortier_schutz
            _zeile = conn.execute(
                "SELECT analyse_urteil, zurueckgeholt_am FROM jobs WHERE hash=?",
                (target_hash,)).fetchone()
            _gesperrt = aussortier_schutz.automatik_gesperrt(
                dict(_zeile) if _zeile else None, reason)
            if _gesperrt:
                logger.info("Automatik darf %s nicht aussortieren (%s, #1250)",
                            target_hash, _gesperrt)
                return False
        # v1.7.17 (#913): SCHREIBSCHUTZ — dies ist die eine Stelle, durch
        # die alle dismiss_reason-Writes laufen. Werte ausserhalb der
        # Whitelist werden normalisiert, Freitext wandert nach
        # dismiss_note (Belegt: 101 Freitext-Gruende in 182 Datensaetzen,
        # die drei haeufigsten Nutzer-Signale ohne jeden Lerneffekt).
        try:
            from .services.ablehnungsgruende import (
                abgeschaltete_gruende, normalisiere_dismiss_wert)
            _zeilen = self.get_dismiss_reasons() or []
            custom = {r["label"].lower() for r in _zeilen
                      if r.get("is_custom") and r.get("is_active", 1)}
            # #1297: ein abgeschalteter Grund entsteht hier nicht (auch nicht
            # aus Freitext); die Werkzeuge weisen ihn vorher ab.
            reason, freitexte = normalisiere_dismiss_wert(
                reason, custom, abgeschaltete_gruende(self, _zeilen))
        except Exception as exc:
            logger.warning("dismiss_reason-Normalisierung (#913): %s", exc)
            freitexte = []
        # Der mitgegebene Freitext steht VORN: er ist die ausdrueckliche
        # Begruendung des Aufrufers, die normalisierten Reste sind der
        # Rueckfall aus #913.
        if (notiz or "").strip():
            freitexte = [notiz.strip()] + list(freitexte)
        # v1.7.64 (#1010): der Zeitpunkt entsteht HIER — an derselben
        # Stelle, die seit #913 schon den Vokabular-Schutz traegt. Jeder
        # Weg, der eine Stelle aussortiert, laeuft hier durch; ihn in den
        # Aufrufern zu setzen waere die achte Fassung derselben Sache.
        jetzt = _now()
        # #1187: "claude" = von Claude nach dem Lesen im Browserlauf aussortiert - eine eigene Herkunft, damit der Mensch
        # sie im Ausgeblendet-Tab findet und zurueckholen kann (sie ist weder sein Urteil noch das der Automatik).
        wer = herkunft if herkunft in ("automatik", "claude") else "ich"
        if freitexte:
            cur = conn.execute(
                "UPDATE jobs SET is_active=0, dismiss_reason=?, "
                "dismiss_note=?, dismissed_at=?, dismissed_by=?, "
                "updated_at=? WHERE hash=?",
                (reason, "; ".join(freitexte)[:500], jetzt, wer, jetzt,
                 target_hash)
            )
        else:
            # #1095: ohne Freitext gibt es keine Notiz — eine alte aus
            # einer frueheren Aussortierung waere jetzt eine falsche
            # Begruendung im Protokoll (#1010).
            cur = conn.execute(
                "UPDATE jobs SET is_active=0, dismiss_reason=?, dismiss_note=NULL, "
                "dismissed_at=?, dismissed_by=?, updated_at=? WHERE hash=?",
                (reason, jetzt, wer, jetzt, target_hash)
            )
        # #1250: sortiert der Mensch selbst aus, ist sein letztes Wort das
        # Aussortieren - ein frueheres Zurueckholen schuetzt dann nicht mehr
        # (sonst lebte der Schutz nach einer Reparatur wieder auf).
        if wer == "ich":
            conn.execute("UPDATE jobs SET zurueckgeholt_am=NULL WHERE hash=?",
                         (target_hash,))
        # #1396: wer hat entschieden - dieselbe Ableitung wie in der Migration.
        # Die lokale KI nennt sich selbst (`entschieden_von`), sonst folgt es aus
        # Herkunft und Grund. Danach die Gegenprobe, falls die KI die Stelle schon
        # gesehen hatte (ihr PASST gegen das Aussortieren des Menschen).
        try:
            from .services import ki_lernen
            _von = (entschieden_von if entschieden_von in ki_lernen.WERTE
                    else ki_lernen.ableiten(wer, reason, "; ".join(freitexte)))
            conn.execute("UPDATE jobs SET entschieden_von=? WHERE hash=?",
                         (_von, target_hash))
            conn.commit()
            ki_lernen.nach_entscheidung(conn, target_hash)
        except Exception as _exc:  # pragma: no cover
            logger.debug("KI-Marker beim Aussortieren (#1396): %s", _exc)
        conn.commit()
        return cur.rowcount > 0

    def restore_job(self, job_hash: str, durch_mensch: bool = True) -> bool:
        """Holt eine Stelle zurueck.

        #1250: `durch_mensch=True` (Vorgabe: Dashboard, `stelle_reaktivieren`,
        "passt") haelt den Zeitpunkt in
        `zurueckgeholt_am` fest - danach sortiert keine Automatik die Stelle
        wieder aus. Bis hierher loeschte das Zurueckholen jede Spur, und die
        lokale KI nahm die Stelle beim naechsten Lauf erneut weg. Eine
        REPARATUR, die Fehlurteile der Automatik zuruecknimmt
        (`automatik_uebertragungen_pruefen`) und das Zuruecknehmen eines
        Statuswechsels (`status_rueckweg`) sind kein Wort des Menschen
        ueber diese Stelle und geben `False`.
        """
        conn = self.connect()
        target_hash = self.resolve_job_hash(job_hash)
        if not target_hash:
            return False
        # v1.7.64 (#1010): mit dem Grund faellt auch der Zeitpunkt. Eine
        # zurueckgeholte Stelle ist nicht aussortiert — ein Datum, das
        # stehenbliebe, wuerde sie im Protokoll weiter fuehren.
        # #1095: auch die Notiz der Aussortierung faellt mit.
        jetzt = _now()
        cur = conn.execute(
            "UPDATE jobs SET is_active=1, dismiss_reason=NULL, dismiss_note=NULL, "
            "dismissed_at=NULL, dismissed_by=NULL, updated_at=?, "
            "zurueckgeholt_am=CASE WHEN ? THEN ? ELSE zurueckgeholt_am END "
            "WHERE hash=?",
            (jetzt, 1 if durch_mensch else 0, jetzt, target_hash)
        )
        # #1396: das Zurueckholen durch den Menschen ist sein Ja zur Stelle - und
        # die Gegenprobe gegen die KI, die sie aussortiert hatte ("lag falsch").
        if durch_mensch and cur.rowcount > 0:
            try:
                from .services import ki_lernen
                conn.execute("UPDATE jobs SET entschieden_von='mensch' WHERE hash=?",
                             (target_hash,))
                conn.commit()
                ki_lernen.nach_entscheidung(conn, target_hash)
            except Exception as _exc:  # pragma: no cover
                logger.debug("KI-Marker beim Zurueckholen (#1396): %s", _exc)
        conn.commit()
        return cur.rowcount > 0

    def update_job_score(self, job_hash: str, score: float):
        """Manually update a job's score.

        v1.7.95 (#1035): die Aufteilung in Fach- und Rahmenwert gilt fuer
        einen berechneten Score. Ein Handwert hat keine — die alten Teile
        daneben stehen zu lassen hiesse, eine Herkunft zu behaupten, die
        der neue Wert nicht hat.
        """
        conn = self.connect()
        target_hash = self.resolve_job_hash(job_hash)
        if not target_hash:
            return
        conn.execute(
            "UPDATE jobs SET score=?, fachscore=NULL, rahmenscore=NULL, "
            "score_am=?, score_stand='mensch', updated_at=? WHERE hash=?",
            (score, _now(), _now(), target_hash)
        )
        conn.commit()

    def toggle_job_pin(self, job_hash: str) -> bool:
        """Toggle is_pinned flag. Returns new pin state."""
        conn = self.connect()
        target_hash = self.resolve_job_hash(job_hash)
        if not target_hash:
            return False
        row = conn.execute("SELECT is_pinned FROM jobs WHERE hash=?", (target_hash,)).fetchone()
        if not row:
            return False
        new_val = 0 if row["is_pinned"] else 1
        conn.execute(
            "UPDATE jobs SET is_pinned=?, updated_at=? WHERE hash=?",
            (new_val, _now(), target_hash)
        )
        conn.commit()
        return bool(new_val)

    # === Applications ===

    # Statuses considered archived (inactive)
    # v1.7.10 (#779/D27): arbeitgeber_ausgefallen = Prozess endete ohne
    # Zutun des Bewerbers (Insolvenz, Stellenstreichung, Einstellungsstopp).
    from .services.bewerbung_status import ARCHIV as ARCHIVE_STATUSES  # #1103

    def get_applications(self, status: Optional[str] = None,
                         include_archived: bool = True,
                         limit: int = 0, offset: int = 0,
                         from_date: Optional[str] = None,
                         to_date: Optional[str] = None,
                         search: Optional[str] = None,
                         sort_by: str = "applied_at",
                         sort_order: str = "desc") -> list:
        conn = self.connect()
        pid = self.get_active_profile_id()
        query = "SELECT * FROM applications WHERE (profile_id=? OR profile_id IS NULL)"
        params: list = [pid]
        if status:
            query += " AND status=?"
            params.append(status)
        elif not include_archived:
            placeholders = ",".join("?" for _ in self.ARCHIVE_STATUSES)
            query += f" AND status NOT IN ({placeholders})"
            params.extend(self.ARCHIVE_STATUSES)
        if from_date:
            query += " AND applied_at >= ?"
            params.append(from_date)
        if to_date:
            query += " AND applied_at <= ?"
            params.append(to_date + " 23:59:59" if len(to_date) == 10 else to_date)
        if search:
            query += " AND (title LIKE ? OR company LIKE ? OR notes LIKE ?)"
            pattern = f"%{search}%"
            params.extend([pattern, pattern, pattern])
        # Whitelist allowed sort columns
        allowed_sort = {"applied_at", "title", "company", "status", "created_at", "updated_at"}
        col = sort_by if sort_by in allowed_sort else "applied_at"
        order = "ASC" if sort_order.lower() == "asc" else "DESC"
        query += f" ORDER BY {col} {order}"
        if limit > 0:
            query += " LIMIT ? OFFSET ?"
            params.extend([limit, offset])
        rows = conn.execute(query, params).fetchall()
        apps = []
        for row in rows:
            app = dict(row)
            # #1386: nach ZEITPUNKT ordnen, nicht nach Text - gespeichert sind
            # UTC mit Zone und (Altbestand) Ortszeit ohne Zone nebeneinander.
            app["events"] = _uhr.nach_zeit([dict(e) for e in conn.execute(
                "SELECT * FROM application_events WHERE application_id=? ORDER BY event_date",
                (row["id"],)
            ).fetchall()])
            # Last note excerpt for list display (#88): die NEUESTE Notiz
            notizen = [e for e in app["events"] if e.get("status") == "notiz"]
            app["last_note"] = notizen[-1].get("notes") if notizen else None
            # Document count for list display (#77)
            doc_count_row = conn.execute(
                "SELECT COUNT(*) FROM documents WHERE linked_application_id=?",
                (row["id"],)
            ).fetchone()
            app["document_count"] = doc_count_row[0] if doc_count_row else 0
            # Job metadata for list display (employment_type, source, url fallback)
            if row["job_hash"]:
                job_row = conn.execute(
                    "SELECT employment_type, source, url FROM jobs WHERE hash=? LIMIT 1",
                    (row["job_hash"],)
                ).fetchone()
                if job_row:
                    # Manuell gesetzter Typ hat Vorrang (#151)
                    app["job_employment_type"] = app.get("employment_type") or job_row["employment_type"]
                    app["job_source"] = self._preferred_application_source(
                        app.get("source"), job_row["source"]
                    )
                    if not app.get("url"):
                        app["url"] = job_row["url"]
            else:
                # Manuell angelegte Bewerbung ohne Job-Verknüpfung
                if app.get("employment_type"):
                    app["job_employment_type"] = app["employment_type"]
                if app.get("source"):
                    app["job_source"] = app["source"]
            apps.append(self._serialize_application_row(app))
        return apps

    def count_applications(self, status: Optional[str] = None,
                           include_archived: bool = True,
                           from_date: Optional[str] = None,
                           to_date: Optional[str] = None,
                           search: Optional[str] = None) -> int:
        """Count applications without loading full data."""
        conn = self.connect()
        pid = self.get_active_profile_id()
        query = "SELECT COUNT(*) FROM applications WHERE (profile_id=? OR profile_id IS NULL)"
        params: list = [pid]
        if status:
            query += " AND status=?"
            params.append(status)
        elif not include_archived:
            placeholders = ",".join("?" for _ in self.ARCHIVE_STATUSES)
            query += f" AND status NOT IN ({placeholders})"
            params.extend(self.ARCHIVE_STATUSES)
        if from_date:
            query += " AND applied_at >= ?"
            params.append(from_date)
        if to_date:
            query += " AND applied_at <= ?"
            params.append(to_date + " 23:59:59" if len(to_date) == 10 else to_date)
        if search:
            query += " AND (title LIKE ? OR company LIKE ? OR notes LIKE ?)"
            pattern = f"%{search}%"
            params.extend([pattern, pattern, pattern])
        return conn.execute(query, params).fetchone()[0]

    def get_applied_job_hashes(self) -> set:
        """Die Stellen, auf die es eine Bewerbung gibt — ein SELECT (#1143).

        Der Beworben-Bonus im Scoring fragte das bisher mit
        `get_applications()` ab, und das liest je Bewerbung Verlauf,
        letzte Notiz, Dokumentzahl und Stelle nach: fuenf Abfragen pro
        Bewerbung, und das fuer JEDE Stelle der Liste. 1.200 Stellen und
        100 Bewerbungen kosteten so 11,6 Sekunden je Aufruf.

        Dieselbe Menge wie vorher: Bewerbungen des aktiven Profils (oder
        ohne Profil), jeder Status, mit dem oeffentlichen Hash der Stelle.
        """
        conn = self.connect()
        pid = self.get_active_profile_id()
        return {
            self._public_job_hash(r["job_hash"], r["profile_id"])
            for r in conn.execute(
                "SELECT job_hash, profile_id FROM applications "
                "WHERE job_hash IS NOT NULL AND job_hash != '' "
                "AND (profile_id=? OR profile_id IS NULL)", (pid,)).fetchall()
        }

    def count_archived_applications(self) -> int:
        """Count archived (abgelehnt/zurückgezogen/abgelaufen) applications."""
        conn = self.connect()
        pid = self.get_active_profile_id()
        placeholders = ",".join("?" for _ in self.ARCHIVE_STATUSES)
        return conn.execute(
            f"SELECT COUNT(*) FROM applications WHERE status IN ({placeholders}) "
            "AND (profile_id=? OR profile_id IS NULL)",
            (*self.ARCHIVE_STATUSES, pid)
        ).fetchone()[0]

    def add_application(self, data: dict) -> str:
        # #1122: ein Portal liefert Titel als HTML; "&amp;" gehoert nicht in
        # den gespeicherten Titel. Dieselbe Funktion wie save_jobs (#965).
        data = dict(data)
        for _k in ("title", "company"):
            if _k in data:
                data[_k] = _entities_aufloesen(data[_k])
        conn = self.connect()
        aid = _gen_id()
        now = _now()
        pid = self.get_active_profile_id()
        stored_job_hash = self.resolve_job_hash(data.get("job_hash"), pid) if data.get("job_hash") else None
        source = data.get("source", "")
        if stored_job_hash and not str(source or "").strip():
            linked_job = self.get_job(stored_job_hash, pid)
            if linked_job:
                source = linked_job.get("source", "") or ""
        # v1.7.0-beta.32 (#588): description_snapshot mit gespeichert
        # damit der Originalwortlaut der Stellenanzeige read-mostly
        # erhalten bleibt — getrennt von `notes`.
        conn.execute("""
            INSERT INTO applications (id, job_hash, profile_id, title, company, url, status,
                applied_at, cover_letter_path, cv_path, notes, created_at,
                bewerbungsart, lebenslauf_variante, ansprechpartner,
                kontakt_email, portal_name, source,
                description_snapshot, snapshot_date, endkunde)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            aid, stored_job_hash, pid, data.get("title"), data.get("company"),
            data.get("url"), data.get("status", "beworben"),
            data.get("applied_at", now), data.get("cover_letter_path"),
            data.get("cv_path"), data.get("notes"), now,
            data.get("bewerbungsart", "mit_dokumenten"),
            data.get("lebenslauf_variante", "standard"),
            data.get("ansprechpartner", ""),
            data.get("kontakt_email", ""),
            data.get("portal_name", ""),
            source,
            data.get("description_snapshot", ""),
            data.get("snapshot_date", ""),
            data.get("endkunde", ""),
        ))
        # Add initial event
        conn.execute("""
            INSERT INTO application_events (application_id, status, event_date, notes)
            VALUES (?, ?, ?, ?)
        """, (aid, data.get("status", "beworben"), now, "Bewerbung erstellt"))
        # #530 v1.6.4: has_reached_interview-Flag setzen, falls die Bewerbung
        # bereits mit Interview-Stufen-Status angelegt wird (z.B. via Import).
        initial_status = data.get("status", "beworben")
        if initial_status in ("interview", "zweitgespraech", "interview_abgeschlossen",
                               "angebot", "angenommen"):
            conn.execute(
                "UPDATE applications SET has_reached_interview=1 WHERE id=?",
                (aid,)
            )
        # v1.7.9 (#764): Junction-Eintrag sofort mit anlegen. Die #472-Migration
        # (v34) hat den Bestand einmalig backfilled, aber seitdem entstand fuer
        # JEDE neue Bewerbung wieder ein Drift: applications.job_hash gesetzt,
        # application_jobs leer (Fall `2dbd0571` aus dem Issue). Damit lief die
        # Junction als "fuehrende" Tabelle strukturell leer.
        if stored_job_hash:
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO application_jobs "
                    "(id, application_id, job_hash, is_primary, added_at) "
                    "VALUES (?, ?, ?, 1, ?)",
                    (_gen_id(), aid, stored_job_hash, now)
                )
            except Exception as exc:
                logger.warning("application_jobs-Backfill fuer %s fehlgeschlagen: %s",
                               aid, exc)
        conn.commit()
        # Auto-link documents by company name match
        self._auto_link_documents(aid, data.get("company", ""))
        return aid

    # Terminal-Status: hier werden offene Follow-ups automatisch hinfaellig (#493)
    TERMINAL_STATUSES = ("abgelehnt", "zurueckgezogen", "angenommen",
                         "abgelaufen", "abgesagt", "arbeitgeber_ausgefallen")

    def update_application_status(
        self,
        app_id: str,
        new_status: str,
        notes: str = "",
        rejection_reason: str = "",
        profile_id: str = None,
    ) -> bool:
        """Aktualisiert den Status. Seiteneffekte siehe _apply_status_lifecycle()."""
        conn = self.connect()
        now = _now()
        params: list[str] = [new_status]
        if rejection_reason and new_status == "abgelehnt":
            query = "UPDATE applications SET status=?, rejection_reason=?, updated_at=? WHERE id=?"
            params.extend([rejection_reason, now, app_id])
        else:
            query = "UPDATE applications SET status=?, updated_at=? WHERE id=?"
            params.extend([now, app_id])
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            params.append(profile_id)
        cur = conn.execute(query, params)
        if cur.rowcount == 0:
            conn.commit()
            return False
        conn.execute("""
            INSERT INTO application_events (application_id, status, event_date, notes)
            VALUES (?, ?, ?, ?)
        """, (app_id, new_status, now, notes))
        conn.commit()
        # Lifecycle-Hooks (Event-System, minimal — #497): Follow-ups, Auto-Nachfrage
        self._apply_status_lifecycle(app_id, new_status)
        return True

    def _apply_status_lifecycle(self, app_id: str, new_status: str) -> dict:
        """Zentrale Lifecycle-Hooks nach Statuswechsel (#493, #494, #497).

        Returns dict mit keys:
            dismissed_followups (int), new_followup_id (str|None), new_followup_date (str|None)
        """
        result = {"dismissed_followups": 0, "new_followup_id": None, "new_followup_date": None}
        # #530 v1.6.4: has_reached_interview-Flag setzen sobald die Bewerbung
        # eine Interview-Stufe durchlaufen hat. Bleibt TRUE auch wenn der
        # Status spaeter auf abgelehnt/abgelaufen wechselt — sonst zaehlt die
        # Statistik nur das AKTUELLE Status und verliert historische Interviews.
        if new_status in ("interview", "zweitgespraech", "interview_abgeschlossen",
                           "angebot", "angenommen"):
            try:
                conn = self.connect()
                conn.execute(
                    "UPDATE applications SET has_reached_interview=1 WHERE id=?",
                    (app_id,)
                )
                conn.commit()
            except Exception:
                pass
        # #1123: hat der Arbeitgeber geantwortet (Eingangsbestaetigung,
        # Interview, Angebot ...), erledigt sich die Routine-Nachfrage —
        # nicht erst beim Lesen als "ueberholt" markiert. Terminale Status
        # und der Abschluss eines Interviews schliessen weiter unten selbst
        # (und legen dort bei Bedarf eine NEUE Nachfrage an).
        schliesst_hier = (new_status not in self.TERMINAL_STATUSES
                          and new_status != "interview_abgeschlossen")
        if schliesst_hier:
            try:
                from .services import nachfass_abgleich
                if new_status in nachfass_abgleich.KONTAKT_STATUS:
                    result["dismissed_followups"] = len(
                        nachfass_abgleich.kontakt_gemeldet(
                            self, app_id, f"Status {new_status}"))
            except Exception as _exc:  # noqa: BLE001 — nie den Statuswechsel kippen
                logger.debug("Nachfrage bei Kontakt (#1123): %s", _exc)
        # #493: Offene Follow-ups schliessen bei terminalen Status
        if new_status in self.TERMINAL_STATUSES:
            try:
                result["dismissed_followups"] = self.dismiss_open_followups_for_application(
                    app_id, reason=f"Bewerbung auf {new_status} gesetzt"
                )
            except Exception:
                pass
        # #494: Nach Interview alte Follow-ups schliessen + Nachfrage-FU anlegen
        elif new_status == "interview_abgeschlossen":
            try:
                result["dismissed_followups"] = self.dismiss_open_followups_for_application(
                    app_id, reason="Interview abgeschlossen"
                )
            except Exception:
                pass
            raw = self.get_setting("followup_interview_delay_days", 14)
            try:
                delay_days = int(raw) if raw is not None else 14
            except (TypeError, ValueError):
                delay_days = 14
            if delay_days > 0:
                from datetime import datetime, timedelta
                when = (datetime.now() + timedelta(days=delay_days)).date().isoformat()
                try:
                    # v1.7.23 (#945): auch hier den vollen Kontext
                    # erzeugen. Bisher stand nur der Anlass da — wer die
                    # Aufgabe oeffnete, musste Ansprechpartner, Kanal und
                    # Bewerbungsdatum wieder selbst zusammensuchen.
                    from .services.nachfass_text import nachfass_text
                    _app_tpl = self.get_application(app_id) or {}
                    fid = self.add_follow_up(
                        app_id, when, follow_up_type="nachfass",
                        template=nachfass_text(
                            _app_tpl,
                            anlass=(f"Nachfrage nach dem Gesprächsergebnis "
                                    f"(automatisch {delay_days} Tage nach "
                                    f"Abschluss)")),
                    )
                    result["new_followup_id"] = fid
                    result["new_followup_date"] = when
                except Exception:
                    pass
        return result

    def delete_application(self, app_id: str, dry_run: bool = False) -> dict:
        """Loescht eine Bewerbung samt allem, was an ihr haengt (#1100).

        Vorher blieben alle Bezuege ohne Fremdschluessel stehen:
        Stellen-Verknuepfungen (die Stelle galt weiter als beworben),
        Kosten (zaehlten im Aufwand weiter), Recherchen und die
        polymorphen Kontakt-Verknuepfungen. Dokumente, Mails,
        Dokumentversionen und Referenzen werden nur geloest.

        Rueckgabe: {"geloescht": {Tabelle: n}, "geloest": {Tabelle: n}};
        mit `dry_run=True` nur gezaehlt."""
        from .services import abhaengige_zeilen
        return abhaengige_zeilen.mit_bezuegen_loeschen(
            self, "applications", app_id, dry_run=dry_run)

    def update_application(self, app_id: str, data: dict):
        """Update application fields (#181: employment_type/source/vermittler/endkunde, #448: cover_letter_path/cv_path, #460: final_salary)."""
        conn = self.connect()
        now = _now()
        fields = []
        values = []
        allowed_keys = ("title", "company", "url", "notes", "ansprechpartner",
                        "kontakt_email", "portal_name", "bewerbungsart",
                        "employment_type", "source", "source_secondary",
                        "vermittler", "endkunde", "applied_at",
                        "cover_letter_path", "cv_path",
                        "gehaltsvorstellung", "final_salary",
                        # v1.7.0-beta.32 (#588): Originalwortlaut-Snapshot
                        "description_snapshot", "snapshot_date",
                        # #1200 A3: Absagegrund nachtragen (das Werkzeug
                        # prueft vorher den Status)
                        "rejection_reason")
        for key in allowed_keys:
            if key in data:
                fields.append(f"{key}=?")
                # #1122: dieselbe Funktion wie save_jobs (#965).
                values.append(_entities_aufloesen(data[key])
                              if key in ("title", "company") else data[key])
        if not fields:
            return
        fields.append("updated_at=?")
        values.append(now)
        values.append(app_id)
        conn.execute(f"UPDATE applications SET {', '.join(fields)} WHERE id=?", values)
        conn.commit()

    def add_application_note(self, app_id: str, note: str, parent_event_id: int = None):
        """Add a timestamped note to the application timeline."""
        conn = self.connect()
        now = _now()
        conn.execute("""
            INSERT INTO application_events (application_id, status, event_date, notes, parent_event_id)
            VALUES (?, 'notiz', ?, ?, ?)
        """, (app_id, now, note, parent_event_id))
        conn.commit()

    def add_application_event(self, app_id: str, status: str, notes: str = ""):
        """Add a generic event to the application timeline (#136)."""
        conn = self.connect()
        now = _now()
        conn.execute("""
            INSERT INTO application_events (application_id, status, event_date, notes)
            VALUES (?, ?, ?, ?)
        """, (app_id, status, now, notes))
        conn.commit()

    def update_application_event(self, event_id: int, app_id: str, text: str):
        """Update the notes text of an existing event."""
        conn = self.connect()
        conn.execute(
            "UPDATE application_events SET notes=? WHERE id=? AND application_id=?",
            (text, event_id, app_id)
        )
        conn.commit()

    def update_application_event_date(
        self,
        event_id: int,
        new_date: str,
        app_id: str | None = None,
    ) -> dict:
        """v1.7.0-beta.60 (#631): Status-Wechsel-Datum nachtraeglich korrigieren.

        Akzeptiert YYYY-MM-DD oder ISO-Timestamp. Liefert dict mit
        old_date / new_date / status zurueck (oder fehler-dict).
        """
        from datetime import datetime as _dt
        if not new_date:
            return {"fehler": "new_date ist Pflicht."}
        # Normalisierung: YYYY-MM-DD oder ISO. Bei reinem Datum Mittag setzen
        # damit timezone-sensitive Auswertung stabil ist.
        normalized = None
        for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y-%m-%dT%H:%M:%S",
                    "%Y-%m-%dT%H:%M:%S.%f"):
            try:
                parsed = _dt.strptime(new_date, fmt)
                if fmt in ("%Y-%m-%d", "%d.%m.%Y"):
                    parsed = parsed.replace(hour=12)
                normalized = parsed.isoformat()
                break
            except ValueError:
                continue
        if not normalized:
            try:
                normalized = _dt.fromisoformat(
                    new_date.replace("Z", "+00:00")
                ).isoformat()
            except (ValueError, AttributeError):
                return {
                    "fehler": f"Datum '{new_date}' nicht erkannt. "
                              "Erwartet YYYY-MM-DD oder DD.MM.YYYY."
                }

        conn = self.connect()
        # Nur Events des aktiven Profils (#1106-Klasse): Event-IDs sind
        # fortlaufende Zahlen, ohne Filter traf jede Zahl irgendein Profil.
        sql = ("SELECT e.id, e.application_id, e.status, e.event_date "
               "FROM application_events e JOIN applications a ON a.id = e.application_id "
               "WHERE e.id=? AND (a.profile_id=? OR a.profile_id IS NULL)")
        params: list = [int(event_id), self.get_active_profile_id()]
        if app_id is not None:
            sql += " AND e.application_id=?"
            params.append(app_id)
        row = conn.execute(sql, params).fetchone()
        if not row:
            return {"fehler": "Event nicht gefunden."}

        old_date = row["event_date"]
        conn.execute(
            "UPDATE application_events SET event_date=? WHERE id=?",
            (normalized, int(event_id)),
        )
        conn.commit()
        return {
            "status": "ok",
            "event_id": int(event_id),
            "application_id": row["application_id"],
            "event_status": row["status"],
            "old_date": old_date,
            "new_date": normalized,
        }

    def delete_application_event(self, event_id: int, app_id: str):
        """Delete a single event (only 'notiz' type should be deletable)."""
        conn = self.connect()
        conn.execute(
            "DELETE FROM application_events WHERE id=? AND application_id=? AND status='notiz'",
            (event_id, app_id)
        )
        conn.commit()

    def get_application(self, app_id: str, profile_id: str = None) -> dict | None:
        """Get a single application with events."""
        conn = self.connect()
        query = "SELECT * FROM applications WHERE id=?"
        params: list[str] = [app_id]
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            params.append(profile_id)
        row = conn.execute(query, params).fetchone()
        if not row:
            return None
        app = dict(row)
        app["events"] = _uhr.nach_zeit([dict(e) for e in conn.execute(
            "SELECT * FROM application_events WHERE application_id=? ORDER BY event_date",
            (app_id,)
        ).fetchall()])
        # v1.7.0-beta.32 (#588): description_snapshot ist die Source-of-Truth
        # fuer die wortgetreue Stellenanzeige (read-mostly, eingefroren bei
        # Anlage). Nur als Fallback auf jobs.description zugreifen wenn der
        # Snapshot leer ist (alte Bewerbungen ohne snapshot).
        snapshot = (app.get("description_snapshot") or "").strip()
        if snapshot:
            app["stellenbeschreibung"] = snapshot
            app["stellenbeschreibung_quelle"] = "snapshot"
            app["stellenbeschreibung_date"] = app.get("snapshot_date", "")
        elif app.get("job_hash"):
            job = conn.execute("SELECT description, url FROM jobs WHERE hash=?",
                               (app["job_hash"],)).fetchone()
            if job:
                app["stellenbeschreibung"] = dict(job).get("description", "")
                app["stellenbeschreibung_quelle"] = "jobs.description (Fallback)"
                if not app.get("url"):
                    app["url"] = dict(job).get("url", "")
        return self._serialize_application_row(app)

    # === Search Criteria ===

    def get_search_criteria(self) -> dict:
        pid = self.get_active_profile_id()
        conn = self.connect()
        if pid:
            cur = conn.execute("SELECT * FROM search_criteria WHERE profile_id=?", (pid,))
        else:
            cur = conn.execute("SELECT * FROM search_criteria")
        rows = cur.fetchall()
        criteria = {}
        for row in rows:
            criteria[row["key"]] = json.loads(row["value"])
        # v1.7.10 (#778/C29): Opt-in-IDF — nur wenn das Suchkriterium
        # 'scoring_idf' gesetzt ist, werden die gecachten Seltenheits-
        # faktoren injiziert. Ohne Opt-in: null Overhead, Verhalten
        # unveraendert. Fehler hier duerfen das Kriterien-Laden nie kippen.
        if criteria.get("scoring_idf"):
            try:
                from .services.kalibrierung import get_idf_faktoren
                criteria["_idf_faktoren"] = get_idf_faktoren(self, criteria)
            except Exception as e:
                logger.debug("IDF-Injektion fehlgeschlagen: %s", e)
        # v1.7.17 (#910): Entfernung-Gehalt-Kompensation — die Spanne aus
        # scoring_config wird nur injiziert, wenn sie > 0 ist (Opt-in;
        # ohne Eintrag null Overhead und exakt das alte Verhalten).
        try:
            row = conn.execute(
                "SELECT value FROM scoring_config "
                "WHERE (profile_id=? OR profile_id='') "
                "AND dimension='entfernung_gehalt_kompensation' "
                "AND sub_key='spanne' AND ignore_flag=0 "
                "ORDER BY profile_id DESC LIMIT 1",
                (pid or "",)).fetchone()
            if row and float(row["value"]) > 0:
                criteria["_entfernung_gehalt_spanne"] = float(row["value"])
        except Exception as e:
            logger.debug("Kompensations-Injektion (#910): %s", e)
        # v1.7.100 (#1037 Punkt 3): eine gespeicherte Fahrstrecke zaehlt nur,
        # solange die Fahrstrecke genutzt wird — seit #1037 Punkt 2 heisst
        # das Haken gesetzt UND Schluessel da (`routing.aktiv`). Die Rueckfrage
        # beim Entfernen verspricht "PBP rechnet wieder mit der Luftlinie" —
        # `entfernung.preis_km` hatte den Schluessel nie gesehen.
        # Opt-in wie die Injektionen darueber: ohne Schluessel steht KEIN
        # Eintrag da. Ein immer gesetzter Eintrag machte leere Kriterien
        # nicht-leer, und `suchkriterien_anzeigen` verlor fuer ein frisches
        # Profil den Hinweis auf den naechsten Schritt (#927).
        try:
            from .services import routing as _routing
            if _routing.aktiv(self):
                criteria["_fahrstrecke_zaehlt"] = True
        except Exception as e:
            logger.debug("Routing-Injektion (#1037): %s", e)
        # v1.7.124 (#1063): steht eine STUFE, gewinnt sie ueber die
        # gespeicherte Zahl. Gespeichert wird die Wahl, gerechnet wird
        # beim Lesen — nur so bleibt die Stufe dieselbe, wenn sich die
        # Zahl dahinter durch geaenderte Gewichte verschiebt (AK 5).
        # Ohne gesetzte Stufe bleibt alles wie vorher.
        try:
            from .services import schwellen_stufen as _st
            if _st.gewaehlte_stufe(self, _st.SPEICHERN) != _st.VORGABE:
                criteria["min_score_schwelle"] = _st.wert_fuer(
                    self, _st.SPEICHERN)
                criteria["_schwelle_stufe"] = _st.gewaehlte_stufe(
                    self, _st.SPEICHERN)
        except Exception as e:
            logger.debug("Stufen-Injektion (#1063): %s", e)
        return criteria

    # v1.7.62 (#1008 Befund 3): `get_hochschulabschluss_malus` (#698)
    # ist entfallen. Sie las einen Regler, dessen Pruefung v1.7.35
    # (#972) ersatzlos entfernt hat, und ihre beiden Aufrufer legten
    # das Ergebnis in `criteria` ab, wo es niemand mehr las. Der
    # Ablehnungsgrund 'kein_hochschulabschluss' bleibt bestehen — er
    # beschreibt eine Entscheidung des Menschen und steht in Altdaten.

    def set_search_criteria(self, key: str, value):
        pid = self.get_active_profile_id() or ""
        conn = self.connect()
        conn.execute("""
            INSERT OR REPLACE INTO search_criteria (profile_id, key, value, updated_at)
            VALUES (?, ?, ?, ?)
        """, (pid, key, json.dumps(value, ensure_ascii=False), _now()))
        conn.commit()

    # === Blacklist ===

    def add_to_blacklist(self, entry_type: str, value: str, reason: str = "",
                          ausser_wenn_titel_enthaelt: Optional[list] = None):
        """v1.7.11 (#790/C31): `ausser_wenn_titel_enthaelt` schraenkt einen
        Firmen-Block auf die Faelle ein, in denen KEINER dieser Begriffe im
        Stellentitel steht — damit blockt ein Personaldienstleister nicht
        mehr die fachlich passenden Rollen mit."""
        # #168: Nur noch firma und keyword erlaubt
        if entry_type not in ("firma", "keyword"):
            raise ValueError(f"Ungültiger Blacklist-Typ '{entry_type}'. Nur 'firma' oder 'keyword' erlaubt.")
        pid = self.get_active_profile_id() or ""
        conn = self.connect()
        ausnahmen = [a.strip() for a in (ausser_wenn_titel_enthaelt or [])
                     if a and a.strip()]
        conn.execute("""
            INSERT OR IGNORE INTO blacklist (profile_id, type, value, reason, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (pid, entry_type, value, reason, _now()))
        if ausnahmen:
            # Auch bei bestehendem Eintrag (INSERT OR IGNORE) die Ausnahmen
            # setzen — so lassen sie sich nachtraeglich ergaenzen.
            conn.execute(
                "UPDATE blacklist SET ausser_wenn_titel_enthaelt=? "
                "WHERE type=? AND value=? AND (profile_id=? OR profile_id='')",
                (json.dumps(ausnahmen, ensure_ascii=False), entry_type,
                 value, pid))
        # v1.7.12 (#828): Wieder-Anlage eines deaktivierten Eintrags
        # reaktiviert ihn — wer neu hinzufuegt, will dass der Block wirkt.
        conn.execute(
            "UPDATE blacklist SET is_active=1 "
            "WHERE type=? AND value=? AND (profile_id=? OR profile_id='') "
            "AND COALESCE(is_active, 1) = 0",
            (entry_type, value, pid))
        conn.commit()
        # #828: entry_id zurueckgeben, damit 'aendern' ohne Suche moeglich ist
        row = conn.execute(
            "SELECT id FROM blacklist WHERE type=? AND value=? "
            "AND (profile_id=? OR profile_id='') LIMIT 1",
            (entry_type, value, pid)).fetchone()
        return row["id"] if row else None

    def update_blacklist_entry(self, entry_id: int, wert: str = None,
                               grund: str = None,
                               ausser_wenn_titel_enthaelt: list = None):
        """v1.7.12 (#828, C33): aendert einen bestehenden Eintrag in place.

        Nur uebergebene Felder werden geschrieben; `created_at` bleibt
        unangetastet. Bei einer Grund-Aenderung wandert der alte Text nach
        `grund_vorher` — ein Feld, das Bewertungen steuert, soll seine
        letzte Fassung nachvollziehbar behalten (belegter Fall: ein als
        Gattungsurteil formulierter Einzelfall-Grund verzerrte die
        Bewertung zweier unbeteiligter Stellen).
        """
        pid = self.get_active_profile_id() or ""
        conn = self.connect()
        row = conn.execute(
            "SELECT * FROM blacklist WHERE id=? "
            "AND (profile_id=? OR profile_id='')",
            (entry_id, pid)).fetchone()
        if not row:
            return None
        sets, params = [], []
        if wert is not None and wert.strip():
            sets.append("value=?")
            params.append(wert.strip())
        if grund is not None:
            alt = row["reason"] or ""
            if alt and alt != grund:
                sets.append("grund_vorher=?")
                params.append(alt)
            sets.append("reason=?")
            params.append(grund)
        if ausser_wenn_titel_enthaelt is not None:
            ausnahmen = [a.strip() for a in ausser_wenn_titel_enthaelt
                         if a and a.strip()]
            sets.append("ausser_wenn_titel_enthaelt=?")
            params.append(json.dumps(ausnahmen, ensure_ascii=False)
                          if ausnahmen else None)
        if not sets:
            return dict(row)
        sets.append("updated_at=?")
        params.append(_now())
        params.append(entry_id)
        conn.execute(f"UPDATE blacklist SET {', '.join(sets)} WHERE id=?",
                     params)
        conn.commit()
        neu = conn.execute("SELECT * FROM blacklist WHERE id=?",
                           (entry_id,)).fetchone()
        return dict(neu) if neu else None

    def set_blacklist_active(self, entry_id: int, active: bool) -> bool:
        """v1.7.12 (#828): Eintrag deaktivieren/aktivieren statt loeschen.

        Deaktivierte Eintraege behalten Historie und Ausnahmen, greifen
        aber nirgends mehr — get_blacklist() filtert sie per Default, und
        alle drei Wirkorte (Anlegen, Sofort-Deaktivierung, retroaktives
        blacklist_anwenden) lesen ueber genau diese Funktion.
        """
        pid = self.get_active_profile_id() or ""
        conn = self.connect()
        cur = conn.execute(
            "UPDATE blacklist SET is_active=?, updated_at=? "
            "WHERE id=? AND (profile_id=? OR profile_id='')",
            (1 if active else 0, _now(), entry_id, pid))
        conn.commit()
        return cur.rowcount > 0

    # --- Scraper Health (#432) ---

    # Schwelle, ab der eine stumme Quelle (status=ok+count=0) automatisch
    # deaktiviert wird (#499 / v1.6.0-beta.14).
    SILENT_AUTO_DEACTIVATE_THRESHOLD = 5

    # #721: Schwelle, ab der eine FEHLERHAFTE Quelle in Serie reagiert wird —
    # gleiche Staffel wie silent (5). Ein einzelner server_weg-Aussetzer bei
    # sonst gesunder Quelle deaktiviert NICHT; erst nach 5 Fehlern in Folge.
    FAIL_AUTO_THRESHOLD = 5

    def update_scraper_health(self, name: str, status: str, count: int = 0,
                              time_s: float = 0, detail: str = None,
                              filtered_count: int = None,
                              new_count: int = None,
                              error_class: str = None,
                              seen_count: int = None) -> dict:
        """Persist per-scraper health after each search run.

        Returns a dict mit Status-Klassifikation (#499):
        - state: "ok" | "silent" | "fail"
        - auto_deactivated: True wenn consecutive_silent die Schwelle erreicht
          und die Quelle deshalb deaktiviert wurde

        v1.6.5 (#553): filtered_count = nach MUSS/AUSSCHLUSS/Score-Filter,
        new_count = neu in der DB gespeicherte Stellen (Duplikate raus).
        Wenn None, werden die Felder nicht aktualisiert.
        """
        # status=ok mit count=0 => "stumme" Quelle (z.B. Indeed/XING melden
        # ok ohne Treffer). Wir tracken das als eigenen Zustand, damit die
        # Quelle nicht ewig faelschlich als "gesund" gilt.
        # #995 (08.09.2026): `count` ist bei zehn Adaptern bereits das
        # Ergebnis ihres INTERNEN Keyword-Filters. Damit sahen zwei
        # voellig verschiedene Zustaende gleich aus — "die Quelle
        # liefert nichts" und "die Quelle liefert, aber nichts passt zum
        # Profil" — und beide fuehrten nach fuenf Laeufen zur
        # Abschaltung. Genau so wurde himalayas am 01.09. stillgelegt.
        #
        # `seen_count` ist, was die Quelle geliefert hat. Wer liefert,
        # ist nicht stumm: eine global ausgerichtete Boerse ohne
        # fachliche Passung ist die FALSCHE Quelle, keine kaputte
        # (#996 MERKE 5) — und sie gehoert benannt, nicht abgeschaltet.
        _hat_geliefert = seen_count is not None and seen_count > 0
        if status == "ok" and count <= 0 and _hat_geliefert:
            state = "ok"
        elif status == "ok" and count <= 0:
            state = "silent"
        elif status == "ok":
            state = "ok"
        elif status == "zu_langsam":
            # #1038: die Quelle antwortet, braucht aber laenger als der Lauf
            # wartet. Das ist KEIN Ausfall: kein Erfolg, aber auch keine
            # Fehlerserie, keine Pause, keine Abschaltung. Als `fail`
            # gezaehlt waere LinkedIn nach fuenf Laeufen pausiert worden —
            # und ohne Fehlerklasse (TEMPORARY_CLASSES) sogar HART
            # deaktiviert.
            state = "langsam"
        else:
            state = "fail"

        # Heuristik: ok + sehr kurze Laufzeit ist verdaechtig (Quelle hat
        # vermutlich gar nicht angefragt, sondern ist sofort durchgefallen).
        # v1.6.9 (#547): Auch ok + 0 Treffer + sehr LANGE Laufzeit (>60s) ist
        # verdaechtig — Beispiel jobware: status=ok, count=0, time_s=237s.
        # Sieht aus wie ein Timeout der vom Scraper als ok gemeldet wird.
        status_detail = detail
        if status == "ok" and count <= 0 and _hat_geliefert:
            # AK 4 aus #995: als solche BENANNT, nicht still uebergangen.
            status_detail = status_detail or (
                f"liefert ({seen_count}), nichts Passendes")
        if state == "silent":
            if time_s > 0 and time_s < 2:
                status_detail = status_detail or "verdaechtig schnell"
            elif time_s > 60:
                status_detail = status_detail or "silent_timeout"
            else:
                status_detail = status_detail or "silent"

        # #720: Bei echten Fehlern die Klasse in das Detail einweben
        # ("server_weg: timeout 90s"), konsistent fuer Insert und Update.
        detail_mit_klasse = status_detail
        if state == "fail" and error_class:
            detail_mit_klasse = (
                f"{error_class}: {status_detail}" if status_detail else error_class
            )

        conn = self.connect()
        now = _now()

        # B25 (#735, v1.8.0-beta.5): Append-Log fuer die Langzeit-Auswertung.
        # scraper_health haelt nur den aktuellen Stand — hier entsteht die
        # Historie (ein Datensatz pro Quelle pro Lauf).
        try:
            conn.execute(
                "INSERT INTO scraper_runs (id, scraper_name, run_at, state, "
                "count, new_count, time_s, error_class, detail) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (_gen_id(), name, now, state, int(count or 0),
                 int(new_count or 0), float(time_s or 0),
                 error_class or "", (detail_mit_klasse or "")[:200]),
            )
        except Exception:
            pass  # Historie darf den Health-Write nie blockieren

        existing = conn.execute(
            "SELECT * FROM scraper_health WHERE scraper_name=?", (name,)
        ).fetchone()
        auto_deactivated = False
        # v1.6.5 (#553): filtered_count/new_count nur updaten wenn explizit gesetzt
        _sc_clause = ", last_seen_count=?" if seen_count is not None else ""
        _fc_clause = ", last_filtered_count=?" if filtered_count is not None else ""
        _nc_clause = ", last_new_count=?" if new_count is not None else ""
        _extra_vals = []
        if seen_count is not None:
            _extra_vals.append(int(seen_count))
        if filtered_count is not None:
            _extra_vals.append(int(filtered_count))
        if new_count is not None:
            _extra_vals.append(int(new_count))
        if existing:
            total_runs = existing["total_runs"] + 1
            total_successes = existing["total_successes"] + (1 if state == "ok" else 0)
            avg_time = (existing["avg_time_s"] * existing["total_runs"] + time_s) / total_runs
            prev_silent = existing["consecutive_silent"] if "consecutive_silent" in existing.keys() else 0
            if state == "ok":
                # v1.7.0-beta.33 (#590-C.1): bei OK Probe-Run-Plan
                # zuruecksetzen + Scraper reaktivieren falls er wegen
                # Auto-Deaktivierung im "Probing"-Modus war.
                # #813 (08.09.2026): `last_error` wird jetzt MIT
                # geloescht. Vorher blieb der letzte Fehler fuer immer
                # stehen — gemessen am selben Tag trug die Bundesagentur
                # mit 91 % Erfolgsrate, Fehlerserie 0 und 5122 Treffern
                # weiterhin "server_weg", remoteok und remotive
                # "timeout", linkedin "deprecated". Wer die Diagnose las,
                # sah neben JEDER laufenden Quelle einen Fehler stehen,
                # den es nicht mehr gab. Eine Anzeige, die Fehler
                # behauptet, wo keine sind, wird genauso ignoriert wie
                # eine, die keine meldet (DoD-9-Lehre).
                conn.execute(f"""
                    UPDATE scraper_health SET last_run=?, last_success=?,
                        consecutive_failures=0, total_runs=?, total_successes=?,
                        avg_time_s=?, last_count=?, last_status_detail=?,
                        consecutive_silent=0, last_error=NULL, error_class=NULL,
                        reactivate_at=NULL, reactivate_attempt=0,
                        retry_after=NULL,
                        deaktiviert_am=NULL, deaktiviert_grund=NULL,
                        is_active=1
                        {_sc_clause}{_fc_clause}{_nc_clause} WHERE scraper_name=?
                """, (now, now, total_runs, total_successes, avg_time,
                      count, None, *_extra_vals, name))
            elif state == "silent":
                consec_silent = prev_silent + 1
                conn.execute(f"""
                    UPDATE scraper_health SET last_run=?,
                        consecutive_failures=0, total_runs=?, total_successes=?,
                        avg_time_s=?, last_count=?, last_status_detail=?,
                        last_error=NULL, error_class=NULL,
                        consecutive_silent=?{_sc_clause}{_fc_clause}{_nc_clause} WHERE scraper_name=?
                """, (now, total_runs, total_successes, avg_time,
                      count, status_detail, consec_silent, *_extra_vals, name))
                # #813: Ein Probelauf einer bereits abgeschalteten Quelle
                # bleibt still — dann muss `reactivate_at` WEITER nach
                # vorn, sonst probt jeder Lauf ab jetzt dieselbe tote
                # Quelle. Das ist die Backoff-Leiter aus #590-C.1, die
                # bis v1.7.43 nur als Datenfeld existierte.
                if not existing["is_active"] and existing["reactivate_at"]:
                    from datetime import datetime as _dt, timedelta as _td
                    _stufe = int(existing["reactivate_attempt"] or 1)
                    _stunden = (24, 48, 72, 168)[min(_stufe, 3)]
                    conn.execute(
                        "UPDATE scraper_health SET reactivate_at=?, "
                        "reactivate_attempt=? WHERE scraper_name=?",
                        ((_dt.now() + _td(hours=_stunden)).isoformat(),
                         _stufe + 1, name))
                    logger.info(
                        "Scraper %s: Probelauf blieb still, naechste Probe "
                        "in %d h (Versuch %d)", name, _stunden, _stufe + 1)
                if consec_silent >= self.SILENT_AUTO_DEACTIVATE_THRESHOLD \
                        and existing["is_active"]:
                    # v1.7.0-beta.33 (#590-C.1): Auto-Reactivate-Mechanik —
                    # nach Auto-Deaktivierung wird ein Probe-Run nach 24h
                    # geplant. Bei Erfolg wird der Scraper reaktiviert,
                    # sonst exponential Backoff (48h, 72h, 168h).
                    from datetime import datetime, timedelta
                    next_probe = (datetime.now() + timedelta(hours=24)).isoformat()
                    # v1.7.17 (#906): Grund + Zeitpunkt als eigene Felder —
                    # 'auto_deaktiviert' ist NICHT 'deprecated'.
                    conn.execute(
                        "UPDATE scraper_health SET is_active=0, "
                        "reactivate_at=?, reactivate_attempt=1, "
                        "deaktiviert_am=?, deaktiviert_grund=? "
                        "WHERE scraper_name=?",
                        (next_probe, now,
                         f"auto: {consec_silent} stille Laeufe in Serie "
                         "(ok ohne Treffer)", name)
                    )
                    auto_deactivated = True
                    logger.warning(
                        "Scraper %s nach %d stillen Laeufen automatisch "
                        "deaktiviert (#499). Probe-Run ab %s",
                        name, consec_silent, next_probe
                    )
            elif state == "langsam":
                # #1038: Lauf und Befund festhalten, die Serie NICHT anfassen.
                conn.execute(f"""
                    UPDATE scraper_health SET last_run=?, total_runs=?,
                        avg_time_s=?, last_count=?, last_status_detail=?,
                        last_error=?, error_class=NULL{_sc_clause}{_fc_clause}{_nc_clause}
                        WHERE scraper_name=?
                """, (now, total_runs, avg_time, count, status_detail,
                      status_detail, *_extra_vals, name))
                conn.commit()
            else:
                consec = existing["consecutive_failures"] + 1
                # #720: detail_mit_klasse (oben berechnet) traegt die Klasse +
                # Kurzdetail; error_class kommt zusaetzlich in die eigene Spalte.
                conn.execute(f"""
                    UPDATE scraper_health SET last_run=?, last_error=?,
                        consecutive_failures=?, total_runs=?, total_successes=?,
                        avg_time_s=?, last_count=?, last_status_detail=?,
                        error_class=?{_sc_clause}{_fc_clause}{_nc_clause}
                        WHERE scraper_name=?
                """, (now, detail_mit_klasse or status, consec, total_runs,
                      total_successes, avg_time, count, detail_mit_klasse,
                      error_class, *_extra_vals, name))
                # #721: Differenzierte Reaktion nach Fehlerklasse. Greift erst
                # ab FAIL_AUTO_THRESHOLD gleichartigen Fehlern in Folge und nur
                # solange die Quelle noch aktiv ist. Fehlt die Klasse (Altdaten
                # vor #720), passiert hier NICHTS — der >=10-Backstop im
                # job_runner uebernimmt wie bisher (kein Regressionsrisiko).
                if (error_class and consec >= self.FAIL_AUTO_THRESHOLD
                        and existing["is_active"]):
                    from .services.scraper_classifier import (
                        TEMPORARY_CLASSES, ERROR_CLASS_BLOCKIERT,
                    )
                    if error_class in TEMPORARY_CLASSES:
                        # server_weg / blockiert: NICHT hart deaktivieren,
                        # sondern pausieren-mit-Probe (is_active=0 MIT
                        # reactivate_at). Bei 429 den Retry-After respektieren.
                        conn.execute(
                            "UPDATE scraper_health SET is_active=0 "
                            "WHERE scraper_name=?", (name,)
                        )
                        held = None
                        if error_class == ERROR_CLASS_BLOCKIERT:
                            held = self.is_scraper_held_by_retry_after(name)
                        if held:
                            conn.execute(
                                "UPDATE scraper_health SET reactivate_at=?, "
                                "reactivate_attempt=COALESCE(reactivate_attempt,0)+1 "
                                "WHERE scraper_name=?", (held, name)
                            )
                            conn.commit()
                        else:
                            self.schedule_scraper_probe(name, success=False)
                        auto_deactivated = True
                        logger.warning(
                            "Scraper %s nach %d %s-Fehlern PAUSIERT-mit-Probe "
                            "(#721) — kommt automatisch zurueck", name,
                            consec, error_class
                        )
                    else:
                        # tot / kaputt: hart deaktivieren (kommt nicht von
                        # selbst zurueck), ohne reactivate_at.
                        conn.execute(
                            "UPDATE scraper_health SET is_active=0, "
                            "reactivate_at=NULL WHERE scraper_name=?", (name,)
                        )
                        conn.commit()
                        auto_deactivated = True
                        logger.warning(
                            "Scraper %s nach %d %s-Fehlern HART deaktiviert "
                            "(#721) — Code-/Endpoint-Fix noetig", name,
                            consec, error_class
                        )
        else:
            # v1.6.5 (#553): filtered/new auch beim ersten Insert mitnehmen
            conn.execute("""
                INSERT INTO scraper_health (scraper_name, last_run, last_success,
                    last_error, consecutive_failures, total_runs, total_successes,
                    avg_time_s, is_active, last_count, last_status_detail,
                    consecutive_silent, last_filtered_count, last_new_count,
                    error_class, last_seen_count)
                VALUES (?, ?, ?, ?, ?, 1, ?, 0, 1, ?, ?, ?, ?, ?, ?, ?)
            """, (name, now,
                  now if state == "ok" else None,
                  None if state != "fail" else (status_detail or status),
                  0 if state != "fail" else 1,
                  1 if state == "ok" else 0,
                  count,
                  detail_mit_klasse,
                  1 if state == "silent" else 0,
                  int(filtered_count) if filtered_count is not None else 0,
                  int(new_count) if new_count is not None else 0,
                  error_class if state == "fail" else None,
                  int(seen_count) if seen_count is not None else None))
        conn.commit()
        return {
            "state": state,
            "auto_deactivated": auto_deactivated,
            "detail": status_detail,
            "error_class": error_class,
        }

    def get_scraper_health(self) -> list:
        conn = self.connect()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM scraper_health ORDER BY scraper_name"
            ).fetchall()]
        except Exception:
            return []

    # === v1.7.0-beta.33 (#590 Aufgabe C.1): Auto-Reactivate-Mechanik ===

    # Backoff-Stufen in Stunden: nach 1. Fail 24h, dann 48h, 72h, 168h (1 Woche).
    _REACTIVATE_BACKOFF_HOURS = (24, 48, 72, 168)

    def get_scrapers_due_for_probe(self) -> list:
        """Liefert die Scraper, deren Probe-Run faellig ist (reactivate_at <= jetzt
        und is_active=0). Wird vom Auto-Engine-Tick abgefragt — der ruft dann
        die jeweiligen Adapter im Probe-Mode auf."""
        from datetime import datetime
        now = datetime.now().isoformat()
        conn = self.connect()
        try:
            rows = conn.execute(
                "SELECT * FROM scraper_health "
                "WHERE is_active=0 AND reactivate_at IS NOT NULL "
                "AND reactivate_at <= ? "
                "ORDER BY reactivate_at",
                (now,)
            ).fetchall()
            return [dict(r) for r in rows]
        except Exception:
            return []

    def schedule_scraper_probe(self, name: str, *, success: Optional[bool] = None,
                                hours: Optional[int] = None) -> dict:
        """Plant den naechsten Probe-Run fuer einen deaktivierten Scraper.

        Wenn success=True: Scraper wird reaktiviert (is_active=1), Backoff-
        Counter zurueckgesetzt.
        Wenn success=False: naechste Backoff-Stufe wird gesetzt (24h → 48h → 72h → 168h).
        Wenn hours uebergeben: explizite Dauer (statt automatischer Backoff).
        """
        from datetime import datetime, timedelta
        conn = self.connect()
        if success:
            conn.execute(
                "UPDATE scraper_health SET is_active=1, "
                "reactivate_at=NULL, reactivate_attempt=0, "
                "consecutive_silent=0, consecutive_failures=0 "
                "WHERE scraper_name=?",
                (name,)
            )
            conn.commit()
            return {"name": name, "reactivated": True}
        existing = conn.execute(
            "SELECT reactivate_attempt FROM scraper_health WHERE scraper_name=?",
            (name,)
        ).fetchone()
        attempt = (existing["reactivate_attempt"] or 0) + 1 if existing else 1
        if hours is None:
            idx = min(attempt - 1, len(self._REACTIVATE_BACKOFF_HOURS) - 1)
            hours = self._REACTIVATE_BACKOFF_HOURS[idx]
        next_probe = (datetime.now() + timedelta(hours=hours)).isoformat()
        conn.execute(
            "UPDATE scraper_health SET reactivate_at=?, "
            "reactivate_attempt=? WHERE scraper_name=?",
            (next_probe, attempt, name)
        )
        conn.commit()
        return {
            "name": name,
            "reactivated": False,
            "next_probe": next_probe,
            "attempt": attempt,
            "backoff_hours": hours,
        }

    def set_scraper_retry_after(self, name: str, retry_after_iso: str) -> None:
        """Setzt den HTTP 429 Retry-After-Wert. Adapter sollten den vor dem
        naechsten Aufruf pruefen und ggf. zurueckhalten."""
        conn = self.connect()
        conn.execute(
            "UPDATE scraper_health SET retry_after=? WHERE scraper_name=?",
            (retry_after_iso, name)
        )
        conn.commit()

    def is_scraper_held_by_retry_after(self, name: str) -> Optional[str]:
        """Wenn retry_after in der Zukunft liegt, gibt diesen Zeitpunkt zurueck,
        sonst None. Adapter pruefen das vor jedem Aufruf."""
        from datetime import datetime
        conn = self.connect()
        row = conn.execute(
            "SELECT retry_after FROM scraper_health WHERE scraper_name=?",
            (name,)
        ).fetchone()
        if not row or not row["retry_after"]:
            return None
        try:
            ts = datetime.fromisoformat(row["retry_after"])
            if ts > datetime.now():
                return row["retry_after"]
        except Exception:
            pass
        return None

    def toggle_scraper(self, name: str, active: bool):
        # v1.7.0-beta.33: bei manuellem Toggle Auto-Reactivate-Plan
        # zuruecksetzen — User uebersteuert die Heuristik.
        conn = self.connect()
        conn.execute(
            "UPDATE scraper_health SET is_active=?, consecutive_failures=0, "
            "consecutive_silent=0, reactivate_at=NULL, reactivate_attempt=0, "
            "retry_after=NULL WHERE scraper_name=?",
            (1 if active else 0, name)
        )
        conn.commit()

    def get_blacklist(self, include_inactive: bool = False) -> list:
        """v1.7.12 (#828): Deaktivierte Eintraege sind per Default draussen.

        WICHTIG: Diese Funktion ist der EINZIGE Lesepfad der Blacklist
        (is_company_blacklisted, blacklist_ausnahme_treffer, Such-Filter,
        blacklist_anwenden) — der Filter hier deckt damit alle Wirkorte
        gleichzeitig ab. `include_inactive=True` nur fuer die Anzeige.
        COALESCE, weil Bestands-DBs vor dem Safety-Net NULL tragen koennen.
        """
        pid = self.get_active_profile_id()
        conn = self.connect()
        aktiv_filter = "" if include_inactive \
            else " AND COALESCE(is_active, 1) = 1"
        if pid:
            rows = conn.execute(
                "SELECT * FROM blacklist WHERE profile_id=?"
                + aktiv_filter + " ORDER BY type, value", (pid,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM blacklist WHERE 1=1" + aktiv_filter
                + " ORDER BY type, value").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            # v1.7.11 (#790): Ausnahmen liegen als JSON-Liste in der Spalte
            roh = d.get("ausser_wenn_titel_enthaelt")
            if roh:
                try:
                    d["ausser_wenn_titel_enthaelt"] = json.loads(roh)
                except (ValueError, TypeError):
                    d["ausser_wenn_titel_enthaelt"] = []
            else:
                d["ausser_wenn_titel_enthaelt"] = []
            out.append(d)
        return out

    def is_company_blacklisted(self, company: str, titel: str = ""):
        """#729: Liefert den Blacklist-Eintrag (type='firma'), der auf `company`
        matcht, sonst None.

        v1.7.11 (#790/C31): Optionale Titel-Ausnahme — steht ein
        Ausnahme-Begriff im Stellentitel, greift der Block nicht.

        v1.7.41 (#992/C52): Die Entscheidung liegt jetzt in
        `services/blacklist_regel.py`. Sie stand vorher VIERMAL im Code,
        und zwei der vier Fassungen kannten die Ausnahme nicht —
        ausgerechnet der Suchlauf und die Trefferliste. Ein Kommentar
        haelt nichts zusammen, ein Aufruf schon.

        Args:
            company: Firmenname der Stelle.
            titel: Stellentitel — nur noetig, wenn Ausnahmen greifen sollen.
        """
        if not company:
            return None
        from .services import blacklist_regel
        hit = blacklist_regel.treffer(self.get_blacklist(), company, titel,
                                      typen=("firma",))
        return hit["eintrag"] if hit else None

    def blacklist_ausnahme_treffer(self, company: str, titel: str):
        """Welcher Ausnahme-Begriff hat einen Firmen-Block ausgehebelt? (#790)

        Fuer die Transparenz im Tool-Result: der Nutzer soll sehen, WARUM
        eine Stelle trotz Blacklist angelegt wurde.
        """
        from .services import blacklist_regel
        return blacklist_regel.verschont(self.get_blacklist(), company, titel)

    # === Blockade-Protokoll (#992, C52) ===

    def record_blacklist_block(self, job: dict, hit: dict,
                               kontext: str = "") -> None:
        """Haelt fest, welche Stelle die Blacklist gerade verworfen hat.

        Der Kern von #992: bis hierher war die Wirkung des Filters
        unsichtbar. Wer die Stelle nicht zufaellig selbst fand, erfuhr
        nie, dass es sie gab — und eine veraltete Begruendung konnte
        jahrelang weiterarbeiten, ohne je aufzufallen.

        Schreibt nie einen Fehler nach aussen: ein Protokoll darf einen
        Suchlauf nicht abbrechen.
        """
        try:
            conn = self.connect()
            pid = self.get_active_profile_id() or ""
            conn.execute(
                "INSERT INTO blacklist_blocks (profile_id, titel, firma, url,"
                " quelle, typ, eintrag_wert, eintrag_id, grund, kontext,"
                " blockiert_am) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (pid, (job or {}).get("title"), (job or {}).get("company"),
                 (job or {}).get("url"), (job or {}).get("source"),
                 (hit or {}).get("typ"), (hit or {}).get("wert"),
                 (hit or {}).get("eintrag_id"), (hit or {}).get("grund"),
                 kontext, _now()))
            # Kappung: die aeltesten Zeilen fallen heraus, sobald die
            # Grenze ueberschritten ist (#991 MERKE 5).
            from .services.blacklist_regel import PROTOKOLL_MAX
            conn.execute(
                "DELETE FROM blacklist_blocks WHERE profile_id=? AND id NOT IN "
                "(SELECT id FROM blacklist_blocks WHERE profile_id=? "
                " ORDER BY id DESC LIMIT ?)", (pid, pid, PROTOKOLL_MAX))
            conn.commit()
        except Exception as e:  # pragma: no cover - Protokoll ist Beiwerk
            logger.debug("Blacklist-Protokoll (#992) nicht geschrieben: %s", e)

    def get_blacklist_blocks(self, limit: int = 200,
                             eintrag_wert: str = "") -> list:
        """Die zuletzt von der Blacklist verworfenen Stellen (#992)."""
        try:
            conn = self.connect()
            pid = self.get_active_profile_id() or ""
            sql = ("SELECT * FROM blacklist_blocks WHERE profile_id=?")
            params = [pid]
            if eintrag_wert:
                sql += " AND LOWER(eintrag_wert)=?"
                params.append(eintrag_wert.strip().lower())
            sql += " ORDER BY id DESC LIMIT ?"
            params.append(max(1, int(limit)))
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        except Exception as e:  # pragma: no cover
            logger.debug("Blacklist-Protokoll (#992) nicht lesbar: %s", e)
            return []

    def remove_blacklist_entry(self, entry_id: int) -> bool:
        pid = self.get_active_profile_id()
        conn = self.connect()
        if pid:
            cur = conn.execute(
                "DELETE FROM blacklist WHERE id=? AND profile_id=?", (entry_id, pid)
            )
        else:
            cur = conn.execute("DELETE FROM blacklist WHERE id=?", (entry_id,))
        conn.commit()
        return cur.rowcount > 0

    # === Dismiss Reasons (#108, #120) ===

    def get_dismiss_reasons(self) -> list:
        """Get all dismiss reasons (standard + custom)."""
        conn = self.connect()
        pid = self.get_active_profile_id() or ""
        return [dict(r) for r in conn.execute(
            "SELECT * FROM dismiss_reasons WHERE profile_id='' OR profile_id=? ORDER BY usage_count DESC, label",
            (pid,)
        ).fetchall()]

    def get_ollama_accuracy_stats(self) -> dict:
        """v1.7.0-beta.66 (#638 Stufe 5): Genauigkeit der Ollama-Auto-Entscheidungen.

        Misst wie oft die automatische Aussortierung (dismiss_reason mit
        'auto:'-Prefix) vom User spaeter korrigiert wurde:
        - auto_aussortiert_gesamt: alle je auto-aussortierten Stellen
        - reaktiviert: davon wieder is_active=1 (User-Korrektur = false positive)
        - mit_bewerbung: davon mit einer Bewerbung verknuepft (starke Korrektur)
        - genauigkeit_prozent: 100 * (1 - korrigiert/gesamt)

        Liefert nur belastbare Zahlen — bei < 5 Auto-Entscheidungen wird
        `genauigkeit_prozent` als None zurueckgegeben (zu wenig Datenbasis).
        """
        conn = self.connect()
        pid = self.get_active_profile_id()
        # Alle je auto-aussortierten Stellen (auch wieder reaktivierte —
        # dismiss_reason bleibt als historische Spur erhalten)
        total = conn.execute(
            "SELECT COUNT(*) AS n FROM jobs "
            "WHERE (profile_id=? OR profile_id IS NULL) "
            "AND (dismiss_reason LIKE 'auto:%' OR dismiss_reason LIKE '%profil_match_negativ%')",
            (pid,)
        ).fetchone()["n"]
        # Davon wieder aktiv = User hat die Auto-Entscheidung zurueckgenommen
        reaktiviert = conn.execute(
            "SELECT COUNT(*) AS n FROM jobs "
            "WHERE (profile_id=? OR profile_id IS NULL) "
            "AND (dismiss_reason LIKE 'auto:%' OR dismiss_reason LIKE '%profil_match_negativ%') AND is_active=1",
            (pid,)
        ).fetchone()["n"]
        # Davon mit Bewerbung verknuepft = starke Korrektur (Ollama lag falsch)
        mit_bewerbung = conn.execute(
            "SELECT COUNT(DISTINCT j.hash) AS n FROM jobs j "
            "JOIN applications a ON a.job_hash = j.hash "
            "WHERE (j.profile_id=? OR j.profile_id IS NULL) "
            "AND (j.dismiss_reason LIKE 'auto:%' OR j.dismiss_reason LIKE '%profil_match_negativ%')",
            (pid,)
        ).fetchone()["n"]
        korrigiert = reaktiviert  # reaktivierte sind die messbaren Korrekturen
        genauigkeit = None
        if total >= 5:
            genauigkeit = round(100 * (1 - korrigiert / total), 1)
        return {
            "auto_aussortiert_gesamt": total,
            "reaktiviert": reaktiviert,
            "mit_bewerbung": mit_bewerbung,
            "genauigkeit_prozent": genauigkeit,
            "datenbasis_ausreichend": total >= 5,
        }

    def get_recent_user_dismissals(self, limit: int = 20) -> list:
        """v1.7.0-beta.63 (#638 Stufe 3): Few-Shot-Beispiele aus User-Verhalten.

        Liefert die letzten N manuell vom User abgelehnten Stellen mit
        Titel, Firma und Begruendung. Aggregat-Reasons sind via
        `get_dismiss_reasons()` schon da — diese Liste hier ist die
        zusaetzliche KONKRETE Ebene fuer Few-Shot-Prompting.

        Filter:
        - Nur Stellen mit is_active=0 (= aussortiert)
        - Nur Urteile des MENSCHEN (#1239): `urteilsgruende_des_menschen`
          ist die eine Antwort darauf. Davor schloss der Filter nur das
          Praefix `auto:` aus, das seit #913 beim Schreiben entfaellt:
          die Automatik schreibt `dismissed_by='automatik'` und einen Grund
          ohne Praefix, und das Modell sah seine eigenen Urteile als
          "selbst abgelehnt" (Echokammer). Ebenso Systemgruende wie
          `bewerbung_erstellt`, das Gegenteil einer Ablehnung.
        - Sortiert nach updated_at DESC (Neueste zuerst); das LIMIT gilt
          NACH dem Filter, sonst blieben bei einem Lauf der Automatik
          keine Beispiele uebrig.
        """
        from .services.ablehnungsgruende import (
            abgeschaltete_gruende, gruende_aus_wert, urteilsgruende_des_menschen)
        # #1297: ein abgeschalteter Grund ist fuer den Menschen kein
        # Ausschluss mehr - die KI soll ihn nicht als sein Muster lernen.
        _aus = abgeschaltete_gruende(self)
        conn = self.connect()
        pid = self.get_active_profile_id()
        cur = conn.execute(
            "SELECT title, company, dismiss_reason, updated_at, dismissed_by "
            "FROM jobs WHERE (profile_id=? OR profile_id IS NULL) "
            "AND is_active=0 "
            "AND dismiss_reason IS NOT NULL "
            "AND dismiss_reason != '' "
            "ORDER BY updated_at DESC",
            (pid,)
        )
        beispiele: list = []
        try:
            for r in cur:
                if len(beispiele) >= int(limit):
                    break
                gruende = urteilsgruende_des_menschen(r["dismissed_by"], r["dismiss_reason"])
                gruende = [g for g in gruende if g.lower() not in _aus]
                if gruende:
                    # Der gespeicherte Wert bleibt, wie er ist -- ausser eine Zeile mit mehreren Gruenden traegt auch
                    # einen, der nicht zaehlt (["zu_junior", "duplikat"]): die KI sieht nur die, die zaehlen.
                    grund = (r["dismiss_reason"] if len(gruende) == len(gruende_aus_wert(r["dismiss_reason"]))
                             else ", ".join(gruende))
                    beispiele.append({"title": r["title"], "company": r["company"],
                                      "dismiss_reason": grund, "updated_at": r["updated_at"]})
        finally:
            cur.close()  # ein vorzeitig verlassener Lauf haelt sonst die Leseverbindung offen
        return beispiele

    def add_dismiss_reason(self, label: str) -> int:
        """Add a custom dismiss reason. Returns the new id."""
        pid = self.get_active_profile_id() or ""
        conn = self.connect()
        cur = conn.execute(
            "INSERT INTO dismiss_reasons (label, is_custom, profile_id, created_at) VALUES (?, 1, ?, ?)",
            (label, pid, _now())
        )
        conn.commit()
        return cur.lastrowid

    def increment_dismiss_reason_usage(self, labels: list):
        """Increment usage_count for the given reason labels.

        #1297: legt KEINEN Grund mehr an. Bis 1.8.2 entstand hier jeder
        unbekannte Wert als eigener Grund - so kam `kein_hochschulabschluss`
        nach dem Loeschen beim naechsten Gebrauch still zurueck. Einen eigenen
        Grund legt nur der Mensch an (`add_dismiss_reason`; das Dashboard tut
        es fuer einen getippten Grund ausdruecklich vor dem Aussortieren).
        """
        conn = self.connect()
        for label in labels:
            conn.execute(
                "UPDATE dismiss_reasons SET usage_count = usage_count + 1 WHERE label=?",
                (label,)
            )
        conn.commit()

    # === Background Jobs ===

    # ------------------------------------------------------------------
    # Komponenten-Status (#751, I10 / v1.8.0-beta.0)
    # Die Komponenten-DEFINITIONEN (Download-Quelle, Groesse, Lizenz)
    # leben in services/components.py — hier nur der Install-Zustand.
    # ------------------------------------------------------------------

    def get_component_state(self, name: str) -> Optional[dict]:
        conn = self.connect()
        row = conn.execute(
            "SELECT * FROM components WHERE name=?", (str(name),)
        ).fetchone()
        return dict(row) if row else None

    def set_component_state(self, name: str, status: str,
                            version: str = None, install_path: str = None,
                            last_error: str = None) -> None:
        """Upsert des Komponenten-Zustands. None-Felder bleiben unveraendert."""
        conn = self.connect()
        now = _now()
        existing = self.get_component_state(name)
        if existing is None:
            conn.execute(
                "INSERT INTO components (name, status, version, install_path, "
                "installed_at, last_error, updated_at) VALUES (?,?,?,?,?,?,?)",
                (str(name), status, version or "", install_path or "",
                 now if status == "installiert" else None,
                 last_error or "", now),
            )
        else:
            fields = ["status=?", "updated_at=?"]
            params: list = [status, now]
            if version is not None:
                fields.append("version=?")
                params.append(version)
            if install_path is not None:
                fields.append("install_path=?")
                params.append(install_path)
            if last_error is not None:
                fields.append("last_error=?")
                params.append(last_error)
            if status == "installiert":
                fields.append("installed_at=?")
                params.append(now)
            params.append(str(name))
            conn.execute(
                f"UPDATE components SET {', '.join(fields)} WHERE name=?",
                params,
            )
        conn.commit()

    # ------------------------------------------------------------------
    # Gekoppelte Plugins (#504, J1 / v1.8.0-beta.2)
    # API-Key wird NUR als sha256-Hash gespeichert; der Klartext existiert
    # ausschliesslich in der Pairing-Antwort (einmalige Anzeige).
    # ------------------------------------------------------------------

    def add_plugin(self, name: str, version: str, api_key_hash: str,
                   capabilities: list, manifest: dict,
                   ingest_api: str = "^1") -> str:
        conn = self.connect()
        pid = _gen_id()
        conn.execute(
            "INSERT INTO plugins (id, name, version, api_key_hash, "
            "capabilities, manifest, ingest_api, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (pid, name, version, api_key_hash,
             json.dumps(capabilities or []), json.dumps(manifest or {}),
             ingest_api, _now()),
        )
        conn.commit()
        return pid

    def get_plugins(self) -> list:
        conn = self.connect()
        rows = conn.execute(
            "SELECT * FROM plugins ORDER BY created_at").fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d["capabilities"] = json.loads(d.get("capabilities") or "[]")
            d["manifest"] = json.loads(d.get("manifest") or "{}")
            d.pop("api_key_hash", None)  # Hash bleibt intern
            result.append(d)
        return result

    def get_plugin_by_key_hash(self, api_key_hash: str) -> Optional[dict]:
        conn = self.connect()
        row = conn.execute(
            "SELECT * FROM plugins WHERE api_key_hash=?",
            (api_key_hash,)).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["capabilities"] = json.loads(d.get("capabilities") or "[]")
        return d

    def delete_plugin(self, plugin_id: str) -> bool:
        conn = self.connect()
        cur = conn.execute("DELETE FROM plugins WHERE id=?", (str(plugin_id),))
        conn.commit()
        return cur.rowcount > 0

    def record_plugin_ingest(self, plugin_id: str, info: str) -> None:
        conn = self.connect()
        conn.execute(
            "UPDATE plugins SET last_ingest_at=?, last_ingest_info=? WHERE id=?",
            (_now(), (info or "")[:200], str(plugin_id)),
        )
        conn.commit()

    # ------------------------------------------------------------------
    # Quellen-Lauf-Historie + Custom-Quellen (B25/#735 + B16/#627, beta.5)
    # ------------------------------------------------------------------

    def record_browser_run(self, name: str, *, rohtreffer: int = 0, neu: int = 0, gelesen: int = 0,
                           detail: str = "") -> bool:
        """Verbucht einen Lauf ueber den Browser im Append-Log `scraper_runs` (#1187 Stufe 2).

        Ein Browserlauf hinterliess nirgends eine Spur - auch nicht, wenn er 1.300 Rohtreffer sah und keine Stelle anlegte.
        Hier entsteht die Zeile, mit der `quellen_langzeit_auswertung` und der Trichter ihn kennen. `scraper_health` wird
        BEWUSST nicht angefasst: ein Browserlauf ist kein Scraper-Lauf, und "0 neu" darf keine Quelle als stumm zaehlen
        und abschalten. Rueckgabe: ob die Zeile geschrieben wurde (die Historie darf nie einen Aufrufer kippen).
        """
        name = str(name or "").strip().lower()
        if not name:
            return False
        try:
            conn = self.connect()
            conn.execute(
                "INSERT INTO scraper_runs (id, scraper_name, run_at, state, count, new_count, time_s, error_class, detail) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (_gen_id(), name, _now(), "ok" if int(rohtreffer or 0) > 0 else "silent", int(rohtreffer or 0),
                 int(neu or 0), 0.0, "", ("Browserlauf: " + str(detail or ""))[:200]))
            conn.commit()
            return True
        except Exception as exc:  # noqa: BLE001
            logger.debug("Browserlauf nicht verbucht (%s): %s", name, exc)
            return False

    def get_scraper_runs(self, scraper_name: str = None,
                         seit_iso: str = None, limit: int = 2000) -> list:
        conn = self.connect()
        query = "SELECT * FROM scraper_runs WHERE 1=1"
        params: list = []
        if scraper_name:
            query += " AND scraper_name=?"
            params.append(scraper_name)
        if seit_iso:
            query += " AND run_at >= ?"
            params.append(seit_iso)
        query += " ORDER BY run_at DESC LIMIT ?"
        params.append(max(1, min(int(limit or 2000), 10000)))
        return [dict(r) for r in conn.execute(query, params).fetchall()]

    def add_custom_source(self, name: str, url: str) -> str:
        conn = self.connect()
        sid = _gen_id()
        conn.execute(
            "INSERT INTO custom_sources (id, name, url, created_at) "
            "VALUES (?,?,?,?)",
            (sid, (name or "")[:60], (url or "")[:500], _now()),
        )
        conn.commit()
        return sid

    def get_custom_sources(self) -> list:
        conn = self.connect()
        return [dict(r) for r in conn.execute(
            "SELECT * FROM custom_sources ORDER BY created_at").fetchall()]

    def delete_custom_source(self, source_id: str) -> bool:
        conn = self.connect()
        cur = conn.execute("DELETE FROM custom_sources WHERE id=?",
                           (str(source_id),))
        conn.commit()
        return cur.rowcount > 0

    def update_custom_source_status(self, source_id: str, status: str) -> None:
        conn = self.connect()
        conn.execute(
            "UPDATE custom_sources SET last_check_at=?, last_status=? WHERE id=?",
            (_now(), (status or "")[:120], str(source_id)),
        )
        conn.commit()

    # ------------------------------------------------------------------
    # Gelernte Newsletter-Quellen (#525, J5 / v1.8.0-beta.4)
    # ------------------------------------------------------------------

    def add_newsletter_source(self, label: str, sender_pattern: str,
                              subject_pattern: str = "") -> str:
        conn = self.connect()
        sid = _gen_id()
        conn.execute(
            "INSERT INTO newsletter_sources (id, label, sender_pattern, "
            "subject_pattern, created_at) VALUES (?,?,?,?,?)",
            (sid, (label or "")[:60], (sender_pattern or "").lower()[:120],
             (subject_pattern or "").lower()[:120], _now()),
        )
        conn.commit()
        return sid

    def get_newsletter_sources(self) -> list:
        conn = self.connect()
        rows = conn.execute(
            "SELECT * FROM newsletter_sources ORDER BY created_at").fetchall()
        return [dict(r) for r in rows]

    def delete_newsletter_source(self, source_id: str) -> bool:
        conn = self.connect()
        cur = conn.execute("DELETE FROM newsletter_sources WHERE id=?",
                           (str(source_id),))
        conn.commit()
        return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Beschreibungs-Snapshot (#687, C23 / v1.8.0-beta.2)
    # ------------------------------------------------------------------

    def set_description_snapshot_if_empty(self, job_hash: str, text: str,
                                          source: str) -> bool:
        """Fuellt den unveraenderlichen Snapshot GENAU EINMAL.

        Atomar via WHERE-Klausel — ein vorhandener Snapshot wird nie
        ueberschrieben (C23-Garantie). Es gibt bewusst keinen Setter ohne
        diese Bedingung, und `_ALLOWED_UPDATE_FIELDS` kennt die
        Snapshot-Spalten nicht.
        """
        if len((text or "").strip()) < 50:
            return False
        conn = self.connect()
        stored = self.resolve_job_hash(job_hash) or job_hash
        cur = conn.execute(
            "UPDATE jobs SET description_snapshot=?, snapshot_at=?, "
            "snapshot_source=? WHERE hash=? AND "
            "(description_snapshot IS NULL OR description_snapshot='')",
            (text, _now(), source, stored),
        )
        conn.commit()
        return cur.rowcount > 0

    def create_background_job(self, job_type: str, params: dict = None) -> str:
        conn = self.connect()
        jid = _gen_id()
        conn.execute("""
            INSERT INTO background_jobs (id, job_type, params, status, created_at)
            VALUES (?, ?, ?, 'running', ?)
        """, (jid, job_type, json.dumps(params or {}), _now()))
        conn.commit()
        return jid

    #: #1107: die Status, die ein Hintergrund-Job tragen kann. Wer etwas
    #: anderes schreibt, ist fuer `get_running_background_job` und die
    #: Bereinigung beim Start unsichtbar — so lief der Lernlauf doppelt.
    BACKGROUND_JOB_STATUS = ("pending", "running", "fertig", "fehler", "abgebrochen")
    #: #1118: Pause vor dem naechsten Versuch (Sekunden, waechst je Versuch).
    JOB_WIEDERHOLUNG_PAUSE = 2.0

    def update_background_job(self, job_id: str, status: str,
                               progress: int = 0, message: str = "",
                               result: dict = None):
        if status not in self.BACKGROUND_JOB_STATUS:
            raise ValueError(f"Unbekannter Job-Status {status!r} (#1107)")
        conn = self.connect()
        # #1118: haelt ein anderer Schreiber die Datei laenger als das
        # busy_timeout, scheiterte hier der Abschluss eines Suchlaufs — und
        # der Lauf blieb fuer immer als "laeuft" stehen. Das UPDATE ist
        # idempotent; drei Versuche mit Pause.
        for versuch in range(3):
            try:
                conn.execute("""
                    UPDATE background_jobs SET status=?, progress=?, message=?,
                        result=?, updated_at=?
                    WHERE id=?
                """, (
                    status, progress, message,
                    json.dumps(result) if result else None,
                    _now(), job_id
                ))
                conn.commit()
                return
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() or versuch == 2:
                    raise
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
                logger.warning("Hintergrund-Job %s: Datenbank gesperrt, neuer Versuch (%d/3)",
                               job_id, versuch + 2)
                import time as _time
                _time.sleep(self.JOB_WIEDERHOLUNG_PAUSE * (versuch + 1))

    def unterbrochene_jobs_abbrechen(self) -> int:
        """Beim Start: was noch als laufend markiert ist, lief beim letzten
        Beenden und laeuft jetzt nicht mehr (#303). #1107: dazu das alte
        'laeuft', das bis v1.7.139 nur der Lernlauf schrieb."""
        conn = self.connect()
        n = conn.execute(
            "UPDATE background_jobs SET status='abgebrochen', "
            "message='Server-Neustart: Job war noch als laufend markiert', "
            "updated_at=? WHERE status IN ('running', 'pending', 'laeuft')",
            (_now(),)).rowcount
        conn.commit()
        return n

    def get_background_job(self, job_id: str) -> Optional[dict]:
        conn = self.connect()
        cur = conn.execute("SELECT * FROM background_jobs WHERE id=?", (job_id,))
        row = cur.fetchone()
        if row is None:
            return None
        d = dict(row)
        d["params"] = json.loads(d["params"] or "{}")
        d["result"] = json.loads(d["result"] or "null")
        return d

    def get_last_finished_background_job(self, job_type: str) -> Optional[dict]:
        """Return the most recently finished background job of the given type (#487)."""
        conn = self.connect()
        row = conn.execute(
            "SELECT * FROM background_jobs WHERE job_type=? AND status IN ('fertig','fehler') "
            "ORDER BY updated_at DESC LIMIT 1",
            (job_type,)
        ).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["params"] = json.loads(d["params"] or "{}")
        d["result"] = json.loads(d["result"] or "null")
        return d

    def get_running_background_job(self, job_type: Optional[str] = None) -> Optional[dict]:
        """Return the most recent running/pending background job of the given type."""
        conn = self.connect()
        if job_type:
            row = conn.execute(
                "SELECT * FROM background_jobs WHERE job_type=? AND status IN ('running','pending') "
                "ORDER BY created_at DESC LIMIT 1",
                (job_type,)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM background_jobs WHERE status IN ('running','pending') "
                "ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["params"] = json.loads(d["params"] or "{}")
        d["result"] = json.loads(d["result"] or "null")
        return d

    # === Statistics ===

    def get_statistics(self) -> dict:
        conn = self.connect()
        pid = self.get_active_profile_id()
        stats = {}
        # Applications by status (profile-filtered)
        rows = conn.execute(
            "SELECT status, COUNT(*) as cnt FROM applications "
            "WHERE (profile_id=? OR profile_id IS NULL) GROUP BY status",
            (pid,)
        ).fetchall()
        stats["applications_by_status"] = {r["status"]: r["cnt"] for r in rows}
        stats["total_applications"] = sum(r["cnt"] for r in rows)
        # Jobs
        # v1.7.23 (#943): Dieselbe Basis wie die Stellenliste. Vorher
        # zaehlte die Statistik roh, waehrend stellen_anzeigen
        # Blacklist-Firmen ausschliesst — beide sollen dasselbe
        # beschreiben, wichen aber um die geblockten Stellen ab.
        stats["active_jobs_roh"] = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE is_active=1 AND (profile_id=? OR profile_id IS NULL)",
            (pid,)
        ).fetchone()[0]
        try:
            stats["active_jobs"] = len(
                self.get_active_jobs(exclude_blacklisted=True))
        except Exception:
            stats["active_jobs"] = stats["active_jobs_roh"]
        if stats["active_jobs_roh"] != stats["active_jobs"]:
            stats["active_jobs_hinweis"] = (
                f"{stats['active_jobs_roh'] - stats['active_jobs']} aktive "
                "Stelle(n) stammen von Firmen auf der Blacklist und werden "
                "in der Stellenliste ausgeblendet. active_jobs zeigt "
                "dieselbe Menge wie stellen_anzeigen.")
        stats["dismissed_jobs"] = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE is_active=0 AND (profile_id=? OR profile_id IS NULL)",
            (pid,)
        ).fetchone()[0]
        # v1.7.23 (#943): Die Differenz zu scored_jobs war unerklaert.
        # Sie hat zwei Ursachen, und beide sind erwartetes Verhalten.
        stats["scored_jobs_hinweis"] = (
            "scored_jobs zählt nur Stellen mit Score > 0 und ohne "
            "Anpinnung; seit v1.7.22 zusätzlich ohne die von der "
            "Automatik aussortierten. Die Differenz zu dismissed_jobs "
            "sind Stellen, die nie bewertet wurden — meist weil die "
            "Beschreibung fehlte (#756).")
        stats["pinned_jobs"] = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE is_pinned=1 AND is_active=1 AND (profile_id=? OR profile_id IS NULL)",
            (pid,)
        ).fetchone()[0]
        # Score statistics (excluding pinned/manual to avoid skew) —
        # #471 follow-up: auch dismissed Jobs zaehlen, sonst weicht der
        # "Spitzen-Score" von der Unapplied-Liste ab, die dismissed inkludiert.
        # v1.7.22 (#941): AUTOMATISCH aussortierte Stellen zaehlen NICHT
        # mit. Der Nutzer hat sie nie gesehen — je mehr die Automatik
        # wegraeumt, desto staerker waere der Durchschnitt von Stellen
        # bestimmt, die nie jemand beurteilt hat. Manuell aussortierte
        # bleiben drin: die Absicht von #471 (Spitzen-Score passt zur
        # Liste, die Aussortierte enthaelt) gilt fuer sie weiter.
        score_row = conn.execute(
            "SELECT AVG(score) as avg_score, MAX(score) as max_score, COUNT(*) as cnt "
            "FROM jobs WHERE is_pinned=0 AND score>0 "
            "AND (dismiss_reason IS NULL OR dismiss_reason NOT LIKE 'auto:%') "
            "AND (profile_id=? OR profile_id IS NULL)",
            (pid,)
        ).fetchone()
        if score_row and score_row["cnt"]:
            stats["avg_score"] = _safe_float(score_row["avg_score"], 0)
            if stats["avg_score"]:
                stats["avg_score"] = round(stats["avg_score"], 1)
            stats["max_score"] = _safe_float(score_row["max_score"], 0)
            stats["scored_jobs"] = score_row["cnt"]
        # Conversion rate — exclude in_vorbereitung from basis (#198)
        in_vorb = stats["applications_by_status"].get("in_vorbereitung", 0)
        submitted = stats["total_applications"] - in_vorb
        if submitted > 0:
            # #530 v1.6.4: has_reached_interview-Flag bevorzugen — zaehlt
            # Bewerbungen die JEMALS eine Interview-Stufe hatten, auch wenn
            # sie spaeter auf abgelehnt/abgelaufen rutschten. Vorher zaehlten
            # nur aktuelle Status, was Track-Record-Statistik verzerrte.
            interviews_total_row = conn.execute(
                "SELECT COUNT(*) as cnt FROM applications "
                "WHERE has_reached_interview=1 AND status != 'in_vorbereitung' "
                "AND (profile_id=? OR profile_id IS NULL)",
                (pid,)
            ).fetchone()
            interviews = interviews_total_row["cnt"] if interviews_total_row else 0
            stats["interview_count_total"] = interviews
            stats["interview_count_current"] = (
                stats["applications_by_status"].get("interview", 0)
                + stats["applications_by_status"].get("zweitgespraech", 0)
                + stats["applications_by_status"].get("interview_abgeschlossen", 0)
            )
            offers = (stats["applications_by_status"].get("angebot", 0)
                      + stats["applications_by_status"].get("angenommen", 0))
            stats["interview_rate"] = round(interviews / submitted * 100, 1)
            stats["offer_rate"] = round(offers / submitted * 100, 1)

        # #682: abgeleitete Quoten (expired/rejection/withdrawal) + Segmentierung
        # am PBP-Startdatum. Basis = abgeschickte Bewerbungen (ohne
        # in_vorbereitung), konsistent mit interview_rate/offer_rate.
        start_datum = self.get_pbp_first_active_at()
        all_apps = conn.execute(
            "SELECT id, company, status, applied_at, has_reached_interview "
            "FROM applications WHERE (profile_id=? OR profile_id IS NULL)",
            (pid,)
        ).fetchall()

        # #1337: Die Quoten rechnet EINE Funktion (`services/bericht_zeitraum`),
        # dieselbe wie im Bericht. Vorher stand die Angebotsrate dreimal im
        # Code (4,0 % gegen 8,0 % im selben Werkzeug).
        from .services import bericht_zeitraum as _bz
        _offer_event_ids = _bz.angebots_ids(self)

        def _quoten(apps):
            return _bz.quoten([dict(a) for a in apps], _offer_event_ids)

        gesamt_q = _quoten(all_apps)
        if start_datum:
            seit_pbp_q = _quoten([
                a for a in all_apps
                if (a["applied_at"] or "")[:10] >= start_datum
            ])
            vor_pbp_q = _quoten([
                a for a in all_apps
                if (a["applied_at"] or "")[:10] < start_datum
                and (a["applied_at"] or "").strip()
            ])
        else:
            seit_pbp_q = {"basis": 0}
            vor_pbp_q = {"basis": 0}
        stats["quoten"] = {
            "pbp_start_datum": start_datum,
            "segmentiert_nach": "applied_at",
            "gesamt": gesamt_q,
            "seit_pbp": seit_pbp_q,
            "vor_pbp": vor_pbp_q,
        }
        # v1.7.10 (#779/D27): Bewerbungen ohne applied_at fallen aus der
        # Segmentierung — sichtbar ausweisen statt still verschlucken.
        # Praxis-Fall 24.07.: der intensivste Vorgang des Jahres (3 Gespraeche,
        # Angebot, Insolvenz) war komplett unsichtbar, weil der Status
        # 'beworben' nie durchlaufen wurde.
        _ohne_datum = [
            {"id": (a["id"] or "")[:8], "firma": a["company"] or "",
             "status": a["status"]}
            for a in all_apps
            if not (a["applied_at"] or "").strip()
            and a["status"] not in ("in_vorbereitung", "offen")
        ]
        if _ohne_datum:
            stats["ausgeschlossen"] = {
                "anzahl": len(_ohne_datum),
                "grund": "applied_at fehlt — fällt aus der Segmentierung seit/vor PBP",
                "bewerbungen": _ohne_datum,
                "loesung": (
                    "pbp_diagnose(auto_fix=True) trägt applied_at aus dem "
                    "ältesten Timeline-Event nach."
                ),
            }
        # Top-Level-Convenience (Gesamt-Basis), analog interview_rate/offer_rate
        if gesamt_q.get("basis"):
            # #1337: ein Wert je Quote; die oberen Werte sind die der Quoten-Gruppe.
            stats["interview_rate"] = gesamt_q["interview_rate"]
            stats["offer_rate"] = gesamt_q["offer_rate"]
            stats["expired_rate"] = gesamt_q["expired_rate"]
            stats["rejection_rate"] = gesamt_q["rejection_rate"]
            stats["withdrawal_rate"] = gesamt_q["withdrawal_rate"]

        # Sources breakdown — count ALL jobs (active + dismissed) for historical accuracy (#125)
        source_rows = conn.execute(
            "SELECT source, COUNT(*) as cnt, "
            "SUM(CASE WHEN is_active=1 THEN 1 ELSE 0 END) as active_cnt "
            "FROM jobs WHERE (profile_id=? OR profile_id IS NULL) "
            "GROUP BY source ORDER BY cnt DESC",
            (pid,)
        ).fetchall()
        stats["jobs_by_source"] = {r["source"]: r["cnt"] for r in source_rows}
        stats["active_jobs_by_source"] = {r["source"]: r["active_cnt"] for r in source_rows}
        # #986: die Score-Verteilung ueber die beworbenen Stellen —
        # dieselbe Quelle wie im MCP-Weg (`statistiken_abrufen`), damit
        # Dashboard und Werkzeug nicht auseinanderlaufen. Rein lesend.
        try:
            from .services import score_verteilung as _sv
            _schwelle = (self.get_search_criteria() or {}).get(
                "min_score_schwelle")
            _vert = _sv.verteilung(self, _schwelle)
            if _vert:
                stats["score_verteilung"] = _vert
        except Exception as _exc:  # pragma: no cover
            logger.debug("Score-Verteilung uebersprungen: %s", _exc)

        return stats

    def get_timeline_stats(self, interval: str = "month", time_range: str = "",
                           von: str = "", bis: str = "") -> dict:
        """Get application counts grouped by time interval for charts (#125).

        ``interval`` controls the grouping: day / week / month / quarter / year.
        ``time_range`` optionally overrides the default time window:
            30d, 90d, 6m, 12m, or empty for defaults; "alles" = kein Limit.
        ``von``/``bis`` (JJJJ-MM-TT) haben Vorrang (#1345): die Verlaufs-
        diagramme zeigen denselben Zeitraum wie die Uebersicht darueber.
        """
        conn = self.connect()
        pid = self.get_active_profile_id()

        original_interval = interval
        # "all" shows everything grouped monthly
        if interval == "all":
            interval = "month"
        # #308: "day" für Tagesansicht, %W → konsistente ISO-Woche
        fmt_map = {"day": "%Y-%m-%d", "week": "%Y-W%W", "month": "%Y-%m", "year": "%Y"}
        fmt = fmt_map.get(interval, "%Y-%m")

        # Time window limits (#125) — only for non-"all" views
        # Note: SQLite does NOT support 'weeks' modifier — use days instead
        _default_limits = {
            "day": "date('now', '-30 days')",
            "week": "date('now', '-84 days')",
            "month": "date('now', '-12 months')",
            "quarter": "date('now', '-24 months')",
        }
        # Parse optional time_range override
        _range_map = {
            "30d": "date('now', '-30 days')",
            "90d": "date('now', '-90 days')",
            "6m": "date('now', '-6 months')",
            "12m": "date('now', '-12 months')",
        }
        _time_limits = _default_limits.copy()
        if time_range and time_range in _range_map:
            # Override the limit for the current interval
            _time_limits[interval] = _range_map[time_range]
        # #357: Use COALESCE(applied_at, created_at) so imported applications
        # (which may lack applied_at) still appear in the timeline.
        _effective_date = "COALESCE(NULLIF(applied_at, ''), created_at)"
        time_filter = ""
        if original_interval != "all" and interval in _time_limits:
            time_filter = f"AND {_effective_date} >= {_time_limits[interval]}"

        # #1345: nur streng gepruefte Daten gelangen in die Abfrage.
        from datetime import date as _datum

        def _tag(wert):
            text = str(wert or "")
            if len(text) != 10:
                return ""
            try:
                return _datum.fromisoformat(text).isoformat()
            except ValueError:
                return ""

        _von, _bis = _tag(von), _tag(bis)
        if _von or _bis or time_range == "alles":
            time_filter = ""
            if _von:
                time_filter += f" AND substr({_effective_date}, 1, 10) >= '{_von}'"
            if _bis:
                time_filter += f" AND substr({_effective_date}, 1, 10) <= '{_bis}'"
        time_filter_jobs = time_filter.replace(_effective_date, "found_at")

        # Normalize date: strip timezone suffix and skip empty strings (#197)
        _date_col = f"substr(replace({_effective_date}, 'T', ' '), 1, 19)"
        _date_filter = f"AND {_effective_date} IS NOT NULL"

        if interval == "quarter":
            rows = conn.execute(f"""
                SELECT
                    CAST(strftime('%Y', {_date_col}) AS TEXT) || '-Q' ||
                    CAST((CAST(strftime('%m', {_date_col}) AS INTEGER) - 1) / 3 + 1 AS TEXT)
                    as period,
                    COUNT(*) as count, status
                FROM applications
                WHERE (profile_id=? OR profile_id IS NULL)
                {_date_filter} {time_filter}
                GROUP BY period, status ORDER BY period
            """, (pid,)).fetchall()
        elif interval == "week":
            # beta.33: ISO-Wochengruppierung in Python (SQLite kennt kein %V).
            raw = conn.execute(f"""
                SELECT {_date_col} as dt, status
                FROM applications
                WHERE (profile_id=? OR profile_id IS NULL)
                {_date_filter} {time_filter}
            """, (pid,)).fetchall()
            rows = _group_by_iso_week(raw)
        else:
            rows = conn.execute(f"""
                SELECT strftime('{fmt}', {_date_col}) as period,
                       COUNT(*) as count, status
                FROM applications
                WHERE (profile_id=? OR profile_id IS NULL)
                {_date_filter} {time_filter}
                GROUP BY period, status ORDER BY period
            """, (pid,)).fetchall()

        periods = {}
        for r in rows:
            p = r["period"]
            if not p:  # skip NULL periods from empty dates (#197)
                continue
            if p not in periods:
                periods[p] = {"total": 0, "by_status": {}}
            periods[p]["total"] += r["count"]
            periods[p]["by_status"][r["status"]] = r["count"]

        # Jobs found — count ALL jobs (active + dismissed) for historical accuracy (#125)
        if interval == "quarter":
            job_rows = conn.execute(f"""
                SELECT
                    CAST(strftime('%Y', found_at) AS TEXT) || '-Q' ||
                    CAST((CAST(strftime('%m', found_at) AS INTEGER) - 1) / 3 + 1 AS TEXT)
                    as period, COUNT(*) as count
                FROM jobs WHERE found_at IS NOT NULL
                AND (profile_id=? OR profile_id IS NULL)
                {time_filter_jobs}
                GROUP BY period ORDER BY period
            """, (pid,)).fetchall()
        elif interval == "week":
            # beta.33: ISO-Wochengruppierung in Python
            raw_jobs = conn.execute(f"""
                SELECT found_at as dt
                FROM jobs WHERE found_at IS NOT NULL
                AND (profile_id=? OR profile_id IS NULL)
                {time_filter_jobs}
            """, (pid,)).fetchall()
            job_rows = _group_by_iso_week_count(raw_jobs)
        else:
            job_rows = conn.execute(f"""
                SELECT strftime('{fmt}', found_at) as period, COUNT(*) as count
                FROM jobs WHERE found_at IS NOT NULL
                AND (profile_id=? OR profile_id IS NULL)
                {time_filter_jobs}
                GROUP BY period ORDER BY period
            """, (pid,)).fetchall()

        # #308: Fill gaps for week/day intervals so charts don't skip empty periods
        all_periods = set(periods.keys()) | {r["period"] for r in job_rows if r["period"]}
        # #1345: ein Abschnitt nur mit neuen Stellen fehlte sonst im Diagramm.
        for _abschnitt in all_periods:
            periods.setdefault(_abschnitt, {"total": 0, "by_status": {}})
        if interval in ("week", "day") and all_periods:
            from datetime import datetime as _dt, timedelta
            sorted_p = sorted(all_periods)
            if interval == "day":
                try:
                    start = _dt.strptime(sorted_p[0], "%Y-%m-%d")
                    end = _dt.strptime(sorted_p[-1], "%Y-%m-%d")
                    d = start
                    while d <= end:
                        key = d.strftime("%Y-%m-%d")
                        if key not in periods:
                            periods[key] = {"total": 0, "by_status": {}}
                        d += timedelta(days=1)
                except ValueError:
                    pass
            elif interval == "week":
                try:
                    # beta.33: ISO-Woche fuer Gap-Fill
                    def _iso_week_to_date(w):
                        y, wn = w.split("-W")
                        return _dt.strptime(f"{y}-W{wn}-1", "%G-W%V-%u")
                    start = _iso_week_to_date(sorted_p[0])
                    end_period = sorted_p[-1]
                    # Auch die laufende ISO-Woche aufnehmen (User-Wunsch:
                    # nicht filtern, sichtbar lassen).
                    # Beta.34: lokales _dt nutzen (Module-Level _now()
                    # liefert String, nicht datetime).
                    iso_now = _dt.now().isocalendar()
                    cur_key = f"{iso_now.year}-W{iso_now.week:02d}"
                    if cur_key > end_period:
                        end_period = cur_key
                    end = _iso_week_to_date(end_period)
                    d = start
                    while d <= end:
                        iso = d.isocalendar()
                        key = f"{iso.year}-W{iso.week:02d}"
                        if key not in periods:
                            periods[key] = {"total": 0, "by_status": {}}
                        d += timedelta(weeks=1)
                except (ValueError, AttributeError):
                    pass

        # #358: Determine current (incomplete) period so frontend can mark it
        from datetime import datetime as _dt
        _now = _dt.now()
        if interval == "quarter":
            current_period = f"{_now.year}-Q{(_now.month - 1) // 3 + 1}"
        elif interval == "day":
            current_period = _now.strftime("%Y-%m-%d")
        elif interval == "week":
            # beta.33 / User-Feedback: ISO-Kalenderwoche statt %W,
            # damit die Anzeige mit der Woche im User-Kalender uebereinstimmt
            # (Beispiel 26.04.2026: %W = 16, ISO = 17 — User sieht Letzteres).
            iso = _now.isocalendar()
            current_period = f"{iso.year}-W{iso.week:02d}"
        elif interval == "year":
            current_period = _now.strftime("%Y")
        else:
            current_period = _now.strftime("%Y-%m")

        return {
            "interval": interval,
            "periods": sorted(periods.keys()),
            "applications": {p: d["total"] for p, d in sorted(periods.items())},
            "by_status": {p: d["by_status"] for p, d in sorted(periods.items())},
            "jobs_found": {r["period"]: r["count"] for r in job_rows if r["period"]},
            "current_period": current_period,
        }

    def get_score_stats(self) -> dict:
        """Get score distribution and source comparison data for charts (#125)."""
        conn = self.connect()
        pid = self.get_active_profile_id()

        # Score distribution using brackets — ALL jobs (active + dismissed) for full picture (#178)
        # #1345: Kommawerte und negative Punkte landeten sonst in "10+".
        dist_rows = conn.execute("""
            SELECT
                CASE
                    WHEN score <= 0 THEN '0'
                    WHEN score < 4 THEN '1-3'
                    WHEN score < 7 THEN '4-6'
                    WHEN score < 10 THEN '7-9'
                    ELSE '10+'
                END as bracket, COUNT(*) as cnt
            FROM jobs WHERE is_pinned=0
            AND (profile_id=? OR profile_id IS NULL)
            GROUP BY bracket ORDER BY bracket
        """, (pid,)).fetchall()

        # Separate: nur aktive Jobs für die "aktive Score-Verteilung"
        active_dist_rows = conn.execute("""
            SELECT
                CASE
                    WHEN score <= 0 THEN '0'
                    WHEN score < 4 THEN '1-3'
                    WHEN score < 7 THEN '4-6'
                    WHEN score < 10 THEN '7-9'
                    ELSE '10+'
                END as bracket, COUNT(*) as cnt
            FROM jobs WHERE is_pinned=0 AND is_active=1
            AND (profile_id=? OR profile_id IS NULL)
            GROUP BY bracket ORDER BY bracket
        """, (pid,)).fetchall()

        # Source stats — ALL jobs (active + dismissed) for historical view (#125)
        source_rows = conn.execute("""
            SELECT source, COUNT(*) as cnt,
                   ROUND(AVG(CASE WHEN is_pinned=0 AND score>0 THEN score END), 1) as avg_score,
                   MAX(CASE WHEN is_pinned=0 THEN score END) as max_score
            FROM jobs WHERE (profile_id=? OR profile_id IS NULL)
            GROUP BY source ORDER BY cnt DESC
        """, (pid,)).fetchall()

        # Application sources (#87, #185) – prefer applications.source over jobs.source
        app_sources = {}
        for app in self.get_applications(include_archived=True):
            source = self._preferred_application_source(
                app.get("source"), app.get("job_source")
            ) or "import"
            app_sources[source] = app_sources.get(source, 0) + 1

        from .services import anzeigenamen as _anzeigenamen
        return {
            "score_distribution": {r["bracket"]: r["cnt"] for r in dist_rows},
            "score_distribution_aktiv": {r["bracket"]: r["cnt"] for r in active_dist_rows},
            # G65 (#1087 D2): `name` bleibt der Schluessel (Vertrag),
            # `label` ist der Name fuer Achse und Legende.
            "sources": [
                {"name": r["source"] or "unbekannt", "count": r["cnt"],
                 "label": _anzeigenamen.quelle_text(r["source"] or "unbekannt"),
                 "avg_score": _safe_float(r["avg_score"]),
                 "max_score": _safe_float(r["max_score"])}
                for r in source_rows
            ],
            "application_sources": [
                {"name": name, "count": count,
                 "label": _anzeigenamen.quelle_text(name)}
                for name, count in sorted(app_sources.items(), key=lambda item: (-item[1], item[0]))
            ],
        }

    def get_zombie_applications(self, days_threshold: int = 60) -> list:
        """Detect zombie applications — stuck in early status with no recent activity (#130).

        Returns applications where:
        - Status is 'offen', 'beworben', or 'eingangsbestaetigung'
        - Last update was more than `days_threshold` days ago
        - No pending follow-up scheduled
        """
        conn = self.connect()
        pid = self.get_active_profile_id()
        rows = conn.execute(f"""
            SELECT a.id, a.title, a.company, a.status, a.applied_at, a.updated_at,
                   j.score, j.source as job_source,
                   CAST(julianday('now') - julianday(COALESCE(a.updated_at, a.applied_at, a.created_at))
                        AS INTEGER) as days_inactive
            FROM applications a
            LEFT JOIN jobs j ON a.job_hash = j.hash
            LEFT JOIN follow_ups f ON a.id = f.application_id AND f.status = 'offen'
            WHERE a.status IN ('offen', 'beworben', 'eingangsbestaetigung')
            AND (a.profile_id=? OR a.profile_id IS NULL)
            AND f.id IS NULL
            AND julianday('now') - julianday(COALESCE(a.updated_at, a.applied_at, a.created_at)) > ?
            ORDER BY days_inactive DESC
        """, (pid, days_threshold)).fetchall()
        return [dict(r) for r in rows]

    def get_extended_stats(self) -> dict:
        """Get extended statistics for the enhanced stats page (#135).

        Returns: daily activity, response times, dismiss reasons breakdown,
        import vs new applications, overall totals since start.
        """
        conn = self.connect()
        pid = self.get_active_profile_id()

        # --- Today's activity ---
        today_jobs_found = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE date(found_at) = date('now') "
            "AND (profile_id=? OR profile_id IS NULL)", (pid,)
        ).fetchone()[0]
        today_dismissed = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE date(updated_at) = date('now') AND is_active=0 "
            "AND (profile_id=? OR profile_id IS NULL)", (pid,)
        ).fetchone()[0]
        today_applied = conn.execute(
            "SELECT COUNT(*) FROM applications WHERE date(applied_at) = date('now') "
            "AND (profile_id=? OR profile_id IS NULL)", (pid,)
        ).fetchone()[0]

        # --- This week ---
        week_jobs = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE found_at >= date('now', '-7 days') "
            "AND (profile_id=? OR profile_id IS NULL)", (pid,)
        ).fetchone()[0]
        week_dismissed = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE updated_at >= date('now', '-7 days') AND is_active=0 "
            "AND (profile_id=? OR profile_id IS NULL)", (pid,)
        ).fetchone()[0]
        week_applied = conn.execute(
            "SELECT COUNT(*) FROM applications WHERE applied_at >= date('now', '-7 days') "
            "AND (profile_id=? OR profile_id IS NULL)", (pid,)
        ).fetchone()[0]

        # --- Overall totals (#308: Beworben vs. Aussortiert unterscheiden) ---
        total_jobs_ever = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE (profile_id=? OR profile_id IS NULL)", (pid,)
        ).fetchone()[0]
        # Jobs mit Bewerbung (haben Eintrag in applications)
        total_applied = conn.execute(
            "SELECT COUNT(DISTINCT j.hash) FROM jobs j "
            "JOIN applications a ON a.job_hash = j.hash "
            "WHERE (j.profile_id=? OR j.profile_id IS NULL)", (pid,)
        ).fetchone()[0]
        # Aussortiert = inaktiv OHNE Bewerbung
        total_dismissed = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE is_active=0 "
            "AND hash NOT IN (SELECT DISTINCT job_hash FROM applications WHERE job_hash IS NOT NULL) "
            "AND (profile_id=? OR profile_id IS NULL)", (pid,)
        ).fetchone()[0]
        total_active = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE is_active=1 AND (profile_id=? OR profile_id IS NULL)", (pid,)
        ).fetchone()[0]
        total_pinned = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE is_pinned=1 AND is_active=1 AND (profile_id=? OR profile_id IS NULL)", (pid,)
        ).fetchone()[0]

        # --- Import vs. new applications ---
        # Applications before first job found_at are considered "imported"
        first_job = conn.execute(
            "SELECT MIN(found_at) as first FROM jobs WHERE found_at IS NOT NULL "
            "AND (profile_id=? OR profile_id IS NULL)", (pid,)
        ).fetchone()
        first_job_date = first_job["first"] if first_job else None

        if first_job_date:
            imported = conn.execute(
                "SELECT COUNT(*) FROM applications WHERE applied_at < ? "
                "AND (profile_id=? OR profile_id IS NULL)", (first_job_date, pid)
            ).fetchone()[0]
            new_apps = conn.execute(
                "SELECT COUNT(*) FROM applications WHERE applied_at >= ? "
                "AND (profile_id=? OR profile_id IS NULL)", (first_job_date, pid)
            ).fetchone()[0]
        else:
            imported = 0
            new_apps = conn.execute(
                "SELECT COUNT(*) FROM applications WHERE (profile_id=? OR profile_id IS NULL)", (pid,)
            ).fetchone()[0]

        # --- Response times (days from applied_at to first status change beyond 'beworben') ---
        # #396: Exclude imported applications — their events were created at import time,
        # not when the actual response arrived, leading to wildly inflated values (e.g. 643d)
        # #1432: dieselbe Liste wie Nachweis und Datenkern; "abgelaufen" ist keine Antwort.
        from .services.bewerbung_status import ANTWORT_DER_FIRMA
        _antwort_platz = ",".join("?" * len(ANTWORT_DER_FIRMA))
        response_rows = conn.execute(f"""
            SELECT a.id,
                   CAST(julianday(MIN(e.event_date)) - julianday(a.applied_at) AS INTEGER) as days
            FROM applications a
            JOIN application_events e ON a.id = e.application_id
            WHERE e.status IN ({_antwort_platz})
            AND a.applied_at IS NOT NULL
            AND COALESCE(a.is_imported, 0) = 0
            AND (a.profile_id=? OR a.profile_id IS NULL)
            GROUP BY a.id
            HAVING days >= 0 AND days <= 365
        """, (*ANTWORT_DER_FIRMA, pid)).fetchall()
        response_days = [r["days"] for r in response_rows]
        avg_response = round(sum(response_days) / len(response_days), 1) if response_days else None
        min_response = min(response_days) if response_days else None
        max_response = max(response_days) if response_days else None

        # --- Dismiss reasons breakdown ---
        # v1.7.121: derselbe Leser wie Erkenntnisse und Lern-Karte —
        # beide Speicherformen, eine Zaehlung.
        from .services.ablehnungsgruende import gruende_zaehlen
        dismiss_reasons, _ = gruende_zaehlen(conn, pid, ausser=())

        # --- Recent activity (last 10 events) ---
        recent = conn.execute("""
            SELECT e.event_date, e.status, e.notes,
                   a.title, a.company
            FROM application_events e
            JOIN applications a ON e.application_id = a.id
            WHERE (a.profile_id=? OR a.profile_id IS NULL)
            ORDER BY e.event_date DESC LIMIT 10
        """, (pid,)).fetchall()
        recent_activity = [dict(r) for r in recent]

        # --- Start date ---
        start_date = conn.execute(
            "SELECT MIN(created_at) FROM profile WHERE is_active=1"
        ).fetchone()[0]

        return {
            "today": {
                "jobs_found": today_jobs_found,
                "dismissed": today_dismissed,
                "applied": today_applied,
            },
            "this_week": {
                "jobs_found": week_jobs,
                "dismissed": week_dismissed,
                "applied": week_applied,
            },
            "totals": {
                "jobs_ever": total_jobs_ever,
                "jobs_active": total_active,
                "jobs_dismissed": total_dismissed,
                "jobs_applied": total_applied,
                "jobs_pinned": total_pinned,
                "dismiss_rate": round(total_dismissed / total_jobs_ever * 100, 1) if total_jobs_ever else 0,
                "hit_rate": round(total_applied / total_jobs_ever * 100, 1) if total_jobs_ever else 0,
            },
            "applications": {
                "imported": imported,
                "new": new_apps,
                "total": imported + new_apps,
            },
            "response_times": {
                "average_days": avg_response,
                "fastest_days": min_response,
                "slowest_days": max_response,
                "sample_size": len(response_days),
            },
            "dismiss_reasons": dismiss_reasons,
            "recent_activity": recent_activity,
            "start_date": start_date,
        }

    def get_report_data(self) -> dict:
        """Get comprehensive data for the PDF/Excel Bewerbungsbericht.

        Returns everything needed: applications list, score stats,
        source breakdown, keyword analysis, unapplied high-score jobs.
        """
        conn = self.connect()
        pid = self.get_active_profile_id()

        # All applications with their linked job data
        apps = conn.execute("""
            SELECT a.*, j.score, j.source as job_source, j.is_pinned,
                   j.description as job_description, j.found_at as job_found_at
            FROM applications a
            LEFT JOIN jobs j ON a.job_hash = j.hash
            WHERE (a.profile_id=? OR a.profile_id IS NULL)
            ORDER BY a.applied_at DESC
        """, (pid,)).fetchall()

        # v1.7.0-beta.38 (#607): Dynamische Score-Buckets statt statisch
        # 0/1-3/4-6/7-9/10+. Aktuelle Scoring-Werte sind typisch 0-100,
        # die alte Aufteilung warf alles >= 10 in einen Bucket — keine
        # Aussagekraft. Buckets werden jetzt aus dem Max-Score abgeleitet.
        max_score_row = conn.execute(
            "SELECT MAX(score) AS m FROM jobs WHERE is_pinned=0 "
            "AND (profile_id=? OR profile_id IS NULL)",
            (pid,)
        ).fetchone()
        max_score = int((max_score_row and max_score_row["m"]) or 0)
        buckets = _make_score_buckets(max_score)
        score_dist_dict: dict[str, int] = {b[2]: 0 for b in buckets}
        rows = conn.execute(
            "SELECT score FROM jobs WHERE is_pinned=0 "
            "AND (profile_id=? OR profile_id IS NULL)",
            (pid,)
        ).fetchall()
        for r in rows:
            s = int(r["score"] or 0)
            for lo, hi, label in buckets:
                if lo <= s <= hi:
                    score_dist_dict[label] += 1
                    break

        # Bucket-Reihenfolge erhalten — niedriger Score zuerst.
        # In den naechsten Bauteilen (PDF/Excel) muss diese Reihenfolge
        # respektiert werden, deshalb kommt's als Liste-of-Pairs.
        score_dist = [
            {"bracket": label, "cnt": score_dist_dict[label]}
            for _lo, _hi, label in buckets
        ]

        # High-score jobs NOT applied to — NUR aktive (#532, v1.6.4):
        # Vorher waren auch dismissed-Stellen drin; das suggerierte verschwendete
        # Chancen, obwohl der User die Stellen aktiv ausgemustert hatte. Jetzt:
        # is_active=1 erzwingen + auch Stellen ausschliessen, deren Firma bereits
        # eine Bewerbung hat (Vermittler/Endkunde-Beziehung).
        # v1.6.5 (#540): Zusaetzlich Blacklist-Firmen ausschliessen — die hatten
        # vorher trotzdem in der Liste gestanden (z.B. eine Firma trotz
        # explizitem User-Ausschluss).
        unapplied_high = conn.execute("""
            SELECT j.hash, j.title, j.company, j.score, j.source,
                   j.dismiss_reason, j.is_active, j.found_at
            FROM jobs j
            LEFT JOIN applications a ON j.hash = a.job_hash
            WHERE a.id IS NULL
              -- v1.7.23 (#944): Schwelle war 5 — damit landeten
              -- Fehltreffer des Filters (#940) in einem Abschnitt mit
              -- der Ueberschrift "Nicht beworben trotz gutem Fit-Score".
              -- Fuer eine Vermittlerin liest sich das als Liste
              -- versaeumter Gelegenheiten; der Bericht machte damit
              -- einen Softwarefehler zu einem Vorwurf an den Nutzer.
              -- Jetzt gilt die konfigurierte Aufnahmeschwelle, und ein
              -- fachlicher Anker ist Pflicht: fachscore > 0 (seit
              -- v1.7.22 gespeichert). Aeltere Stellen ohne Teilscore
              -- bleiben ueber die Schwelle qualifiziert.
              AND j.score >= COALESCE((
                    SELECT CAST(value AS INTEGER) FROM search_criteria
                    WHERE key='min_score_schwelle'
                      AND (profile_id=? OR profile_id IS NULL)
                    LIMIT 1), 15)
              AND (j.fachscore IS NULL OR j.fachscore > 0)
              AND j.is_pinned = 0
              AND j.is_active = 1
              AND (j.profile_id=? OR j.profile_id IS NULL)
              AND NOT EXISTS (
                  SELECT 1 FROM applications a2
                  WHERE a2.profile_id IS j.profile_id
                    AND LOWER(TRIM(a2.company)) = LOWER(TRIM(j.company))
              )
              AND LOWER(TRIM(j.company)) NOT IN (
                  SELECT LOWER(TRIM(value)) FROM blacklist WHERE type='firma'
              )
            ORDER BY j.score DESC LIMIT 30
        """, (pid, pid)).fetchall()

        # Date range
        date_range = conn.execute("""
            SELECT MIN(applied_at) as first, MAX(applied_at) as last
            FROM applications WHERE (profile_id=? OR profile_id IS NULL)
        """, (pid,)).fetchone()

        serialized_apps = [
            self._serialize_application_row(
                {
                    **dict(r),
                    "job_source": self._preferred_application_source(
                        dict(r).get("source"), dict(r).get("job_source")
                    ),
                }
            )
            for r in apps
        ]

        # Bewerbungsart-Verteilung (#496 follow-up)
        bewerbungsart = {}
        for a in serialized_apps:
            art = (a.get("bewerbungsart") or "unbekannt").strip() or "unbekannt"
            bewerbungsart[art] = bewerbungsart.get(art, 0) + 1

        # Follow-up-Uebersicht (#496 follow-up)
        follow_ups = self.get_pending_follow_ups() or []
        today_iso = datetime.now().date().isoformat()
        overdue = [fu for fu in follow_ups if (fu.get("scheduled_date") or "") < today_iso]
        follow_up_summary = {
            "pending": len(follow_ups),
            "overdue": len(overdue),
            "items": [
                {
                    "firma": fu.get("company") or fu.get("application_company"),
                    "stelle": (fu.get("title") or fu.get("position")
                               or fu.get("application_title")),
                    "scheduled_date": fu.get("scheduled_date"),
                    "follow_up_type": fu.get("follow_up_type"),
                    "template": fu.get("template"),
                }
                for fu in follow_ups[:20]
            ],
        }

        # v1.6.5 (#540): Stellen-Aussortier-Statistik fuer den Bericht.
        # Aggregiert dismiss_reason aus jobs.is_active=0 (vom User aktiv
        # aussortierte Stellen). Macht im Bericht klar: 1014 von 1016
        # Stellen wurden NICHT „ignoriert", sondern aktiv mit Grund
        # gefiltert — wichtiger Beweis fuer „der User hat sich gekuemmert".
        # #1337: Stellen, auf die du dich beworben hast (`bewerbung_erstellt`),
        # sind das Gegenteil einer Aussortierung und zaehlen hier nicht.
        # `gruende_zaehlen` ist die eine Zaehlung ueber beide Speicherformen.
        from .services.ablehnungsgruende import gruende_zaehlen as _gruende_zaehlen
        _gruende_liste, dismissed_total = _gruende_zaehlen(
            conn, pid, ausser=("bewerbung_erstellt", "war_nur_anfrage"))

        # Total Jobs (gesichtet) und beworbene-Anteil
        total_jobs_seen = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE (profile_id=? OR profile_id IS NULL)",
            (pid,)
        ).fetchone()[0]
        active_jobs = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE is_active=1 AND (profile_id=? OR profile_id IS NULL)",
            (pid,)
        ).fetchone()[0]

        # v1.7.0-beta.31 (#598): Quellen-Volumen pro Quelle.
        # Abschnitt 12 zeigt jetzt die Gesamtzahlen, statt nur „letzte
        # Treffer" (die aus scraper_health kamen). Damit klar wird welche
        # Quelle wirklich produktiv ist.
        source_volume_rows = conn.execute(
            "SELECT j.source, "
            " COUNT(*) AS total, "
            " SUM(CASE WHEN j.is_active=1 THEN 1 ELSE 0 END) AS active, "
            " SUM(CASE WHEN j.is_active=0 AND j.dismiss_reason IS NOT NULL "
            "          AND j.dismiss_reason != '' "
            "     THEN 1 ELSE 0 END) AS dismissed, "
            " SUM(CASE WHEN EXISTS ("
            "     SELECT 1 FROM applications a WHERE a.job_hash=j.hash"
            "  ) THEN 1 ELSE 0 END) AS applied "
            "FROM jobs j "
            "WHERE (j.profile_id=? OR j.profile_id IS NULL) "
            "AND j.source IS NOT NULL AND j.source != '' "
            "GROUP BY j.source "
            "ORDER BY total DESC",
            (pid,)
        ).fetchall()
        source_volume = [
            {
                "source": r["source"],
                "total": r["total"] or 0,
                "active": r["active"] or 0,
                "dismissed": r["dismissed"] or 0,
                "applied": r["applied"] or 0,
            }
            for r in source_volume_rows
        ]

        # v1.7.0-beta.31 (#597): Dokumenten-Anzahl pro Bewerbung.
        # SQL aggregiert Anzahl + dominanten doc_type pro application_id.
        try:
            doc_rows = conn.execute(
                "SELECT linked_application_id AS app_id, "
                " COUNT(*) AS doc_count, "
                " SUM(CASE WHEN doc_type='lebenslauf' THEN 1 ELSE 0 END) AS cv, "
                " SUM(CASE WHEN doc_type='anschreiben' THEN 1 ELSE 0 END) AS cl, "
                " SUM(CASE WHEN doc_type='zeugnis' THEN 1 ELSE 0 END) AS cert, "
                " SUM(CASE WHEN doc_type='projektliste' THEN 1 ELSE 0 END) AS proj, "
                " SUM(CASE WHEN doc_type='email' OR doc_type='mail' THEN 1 ELSE 0 END) AS mail, "
                " SUM(CASE WHEN doc_type IS NULL OR doc_type='sonstiges' "
                "          THEN 1 ELSE 0 END) AS other "
                "FROM documents "
                "WHERE linked_application_id IS NOT NULL "
                "AND (profile_id=? OR profile_id IS NULL) "
                "GROUP BY linked_application_id",
                (pid,)
            ).fetchall()
        except Exception:
            doc_rows = []
        documents_per_application = {}
        for r in doc_rows:
            documents_per_application[str(r["app_id"])] = {
                "total": r["doc_count"] or 0,
                "lebenslauf": r["cv"] or 0,
                "anschreiben": r["cl"] or 0,
                "zeugnis": r["cert"] or 0,
                "projektliste": r["proj"] or 0,
                "email": r["mail"] or 0,
                "sonstiges": r["other"] or 0,
            }

        # Interviews historisch (nutzt has_reached_interview, #530)
        interviews_total = conn.execute(
            "SELECT COUNT(*) FROM applications WHERE has_reached_interview=1 "
            "AND (profile_id=? OR profile_id IS NULL)",
            (pid,)
        ).fetchone()[0]

        return {
            "applications": serialized_apps,
            # v1.7.0-beta.38 (#607): score_distribution ist jetzt eine
            # Liste-of-Pairs damit die Bucket-Reihenfolge (sortiert nach
            # Score-Wert aufsteigend) im Frontend/PDF erhalten bleibt.
            # Frontend faellt auf dict-Form zurueck wenn noetig (Backwards-
            # Compat).
            "score_distribution": {r["bracket"]: r["cnt"] for r in score_dist},
            "score_distribution_ordered": score_dist,
            # v1.7.23 (#944): Die Scoring-Regler (#169) werden in
            # stellen_anzeigen BEIM LESEN angewandt, im Bericht bisher
            # nicht — daher nannten beide fuer dieselbe Stelle
            # unterschiedliche Werte (belegt: 81 gegen 82, 52 gegen 49).
            # Fuer eine Leserin sind das schlicht falsche Zahlen.
            "unapplied_high_score": self._mit_scoring_reglern(
                [self._serialize_job_row(r) for r in unapplied_high]),
            "date_range": {
                "first": date_range["first"] if date_range else None,
                "last": date_range["last"] if date_range else None,
            },
            "statistics": self.get_statistics(),
            "rejection_patterns": self.get_rejection_patterns(),
            "follow_ups": follow_up_summary,
            "bewerbungsart": bewerbungsart,
            # #540: neue Felder fuer Bericht-Erweiterung
            "stellen_aussortiert": {
                "anzahl_total": dismissed_total,
                "anzahl_gesichtet": total_jobs_seen,
                "anzahl_aktiv": active_jobs,
                "top_gruende": dict(_gruende_liste[:10]),
            },
            "interviews_historisch_total": interviews_total,
            # v1.6.6 (#540): Scraper-Health fuer Sektion „Quellen-Aktivitaet"
            "scraper_health": self.get_scraper_health(),
            # v1.7.0-beta.31 (#598): Quellen-Volumen (Gesamttreffer)
            "source_volume": source_volume,
            # v1.7.0-beta.31 (#597): Dokumenten-Anzahl pro Bewerbung
            "documents_per_application": documents_per_application,
        }

    # === Salary Data (PBP-014) ===

    def save_salary_data(self, job_hash: str, salary_min: float, salary_max: float,
                         salary_type: str, salary_estimated: int | None = None,
                         quelle: str | None = None) -> bool:
        """Save extracted salary data for a job.

        v1.7.79 (#1018): `salary_estimated` ist neu und hat eine Vorgabe,
        damit die bestehenden Aufrufer unveraendert bleiben. Ohne das Feld
        liesse sich ein falsch erkannter Wert nicht loeschen — er wuerde
        weiter als BELEGT gelten, und seit v1.7.78 ist genau das die
        teurere Sorte (belegte Gehaelter behalten ihren Score-Anteil,
        geschaetzte nicht).

        `_gehalt_gesund` sitzt hier wie im Anlage-Weg: eine Regel in nur
        einem von zwei Schreibwegen verschiebt die Divergenz bloss (#963).

        v1.7.82 (#1026, Befund 3): `quelle="mensch"` markiert einen von
        Hand gesetzten Wert, und ein solcher wird von automatischen
        Laeufen **nicht** ueberschrieben. Die Regel sitzt hier und nicht
        bei den Aufrufern — es gibt drei (`gehalt_extrahieren`,
        `gehaelter_neu_auswerten`, der Handweg), und eine Regel in einem
        von dreien verschiebt die Divergenz bloss. Dieselbe Ueberlegung
        wie bei `dismiss_job` (#913) und `gehalt_vergleich` (#1017).

        Returns:
            True, wenn geschrieben wurde; False, wenn ein Handwert den
            automatischen Lauf abgewiesen hat. **Der Rueckgabewert muss
            gelesen werden** — eine Erfolgsmeldung ueber eine
            Nicht-Aenderung beendet die Fehlersuche (#994/#997).
        """
        conn = self.connect()
        target_hash = self.resolve_job_hash(job_hash)
        if not target_hash:
            return False
        if quelle != "mensch":
            try:
                _alt = conn.execute(
                    "SELECT salary_quelle FROM jobs WHERE hash=?",
                    (target_hash,)).fetchone()
                if _alt and _alt["salary_quelle"] == "mensch":
                    logger.debug(
                        "Gehalt von %s bleibt: von Hand gesetzt (#1026)",
                        target_hash)
                    return False
            except Exception as _exc:  # pragma: no cover
                logger.debug("salary_quelle nicht lesbar: %s", _exc)
        salary_min, salary_max = _gehalt_gesund(salary_min, salary_max)
        if salary_estimated is None:
            conn.execute(
                "UPDATE jobs SET salary_min=?, salary_max=?, salary_type=?, "
                "salary_quelle=?, updated_at=? WHERE hash=?",
                (salary_min, salary_max, salary_type, quelle or "",
                 _now(), target_hash)
            )
        else:
            conn.execute(
                "UPDATE jobs SET salary_min=?, salary_max=?, salary_type=?, "
                "salary_estimated=?, salary_quelle=?, updated_at=? "
                "WHERE hash=?",
                (salary_min, salary_max, salary_type, int(salary_estimated),
                 quelle or "", _now(), target_hash)
            )
        conn.commit()
        return True

    #: Ab so vielen BELEGTEN Gehaltsangaben traegt eine Kennzahl eine Aussage (#1147).
    GEHALT_MIN_BELEGT = 3

    def get_salary_statistics(self) -> dict:
        """Gehaltskennzahlen ueber die Stellen mit BELEGTEM Gehalt.

        #1147: Schaetzwerte (`salary_estimated = 1`) zaehlen nicht. Der
        Scraper fuellt die Spalte mit `estimate_salary`, und ohne Titeltreffer
        kommt immer dieselbe Standardspanne heraus (50.000 bis 70.000 EUR im
        Jahr, 700 bis 1.100 EUR am Tag) — fuer jeden Beruf. Gemessen: zwei
        echte Angaben (38.000 bis 44.000) plus 18 geschaetzte ergaben "Anzahl
        20, Median 50.000", und nichts kennzeichnete die Schaetzwerte. Scoring
        und fit_analyse neutralisieren Schaetzungen laengst; hier fehlte es.
        Wie viele nicht gezaehlt wurden, steht in der Antwort.
        """
        conn = self.connect()
        pid = self.get_active_profile_id()
        rows = conn.execute("""
            SELECT salary_min, salary_max, salary_type, employment_type, source, location,
                   COALESCE(salary_estimated, 0) AS geschaetzt
            FROM jobs
            WHERE salary_min IS NOT NULL AND is_active=1
              AND (? IS NULL OR profile_id=? OR profile_id IS NULL)
        """, (pid, pid)).fetchall()
        if not rows:
            return {"anzahl": 0, "geschaetzt_nicht_gezaehlt": 0,
                    "nachricht": "Keine Gehaltsdaten vorhanden"}
        alle = [dict(r) for r in rows]
        data = [d for d in alle if not d["geschaetzt"]]
        geschaetzt = len(alle) - len(data)
        if not data:
            return {
                "anzahl": 0,
                "geschaetzt_nicht_gezaehlt": geschaetzt,
                "nachricht": (
                    f"Keine belegten Gehaltsangaben vorhanden. {geschaetzt} "
                    f"{'Stelle trägt' if geschaetzt == 1 else 'Stellen tragen'} nur "
                    "einen geschätzten Wert (feste Standardspanne je Titel, kein "
                    "Beleg) — das sind keine Marktdaten."),
            }
        for d in data:  # eine Angabe ohne Obergrenze zaehlt als Punktwert
            if d["salary_max"] is None:
                d["salary_max"] = d["salary_min"]
        annual = [d for d in data if d["salary_type"] == "jaehrlich"]
        daily = [d for d in data if d["salary_type"] == "taeglich"]
        result = {"anzahl": len(data), "geschaetzt_nicht_gezaehlt": geschaetzt,
                  "aussagekraft": "ok" if len(data) >= self.GEHALT_MIN_BELEGT else "gering"}
        hinweise = []
        if geschaetzt:
            hinweise.append(
                f"{geschaetzt} {'Stelle' if geschaetzt == 1 else 'Stellen'} mit "
                "geschätztem Gehalt (feste Standardspanne, kein Beleg) "
                f"{'zählt' if geschaetzt == 1 else 'zählen'} nicht mit.")
        if result["aussagekraft"] == "gering":
            hinweise.append(
                f"Nur {len(data)} belegte {'Angabe' if len(data) == 1 else 'Angaben'}: "
                "das ist keine Marktzahl.")
        if hinweise:
            result["hinweis"] = " ".join(hinweise)
        if annual:
            mins = [d["salary_min"] for d in annual]
            maxs = [d["salary_max"] for d in annual]
            result["festanstellung"] = {
                "anzahl": len(annual),
                "gehalt_min": min(mins),
                "gehalt_max": max(maxs),
                "durchschnitt_min": round(sum(mins) / len(mins)),
                "durchschnitt_max": round(sum(maxs) / len(maxs)),
                "median_min": sorted(mins)[len(mins) // 2],
            }
        if daily:
            mins = [d["salary_min"] for d in daily]
            maxs = [d["salary_max"] for d in daily]
            result["freelance"] = {
                "anzahl": len(daily),
                "tagessatz_min": min(mins),
                "tagessatz_max": max(maxs),
                "durchschnitt_min": round(sum(mins) / len(mins)),
                "durchschnitt_max": round(sum(maxs) / len(maxs)),
            }
        return result

    def save_fit_analyse(self, app_id: str, fit_data: dict, profile_id: str = None) -> bool:
        """Save fit analysis result to an application (#84)."""
        conn = self.connect()
        query = "UPDATE applications SET fit_analyse=?, updated_at=? WHERE id=?"
        params: list[str] = [json.dumps(fit_data, ensure_ascii=False), _now(), app_id]
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            params.append(profile_id)
        cur = conn.execute(query, params)
        conn.commit()
        return cur.rowcount > 0

    def add_research_note(self, kategorie: str, text: str,
                          bewerbung_id: str = None, job_hash: str = None,
                          profile_id: str = None) -> int:
        """Speichert einen strukturierten Recherche-Eintrag (#674).

        Gebunden an eine Bewerbung und/oder eine Stelle. `job_hash` wird auf den
        gespeicherten (profil-praefixten) Hash aufgeloest. Gibt die neue id zurueck.
        NB: schreibt in die Tabelle `research_notes`, NICHT in die Spalte
        `jobs.research_notes` (manueller Firmen-Recherche-Notizblock).
        """
        conn = self.connect()
        if profile_id is None:
            profile_id = self.get_active_profile_id()
        stored_hash = self.resolve_job_hash(job_hash, profile_id) if job_hash else None
        now = _now()
        cur = conn.execute(
            "INSERT INTO research_notes "
            "(profile_id, bewerbung_id, job_hash, kategorie, text, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (profile_id, bewerbung_id or None, stored_hash,
             (kategorie or "allgemein").strip().lower(), text, now, now),
        )
        conn.commit()
        return cur.lastrowid

    def get_research_notes(self, bewerbung_id: str = None, job_hash: str = None,
                           profile_id: str = None) -> list:
        """Liest strukturierte Recherche-Eintraege (#674/#673).

        Filtert nach Bewerbung ODER verknuepfter Stelle (mindestens eins
        angeben). Neueste zuerst.
        """
        conn = self.connect()
        clauses, params = [], []
        if bewerbung_id:
            clauses.append("bewerbung_id=?")
            params.append(bewerbung_id)
        if job_hash:
            stored = self.resolve_job_hash(job_hash, profile_id)
            clauses.append("job_hash=?")
            params.append(stored or job_hash)
        if not clauses:
            return []
        where = " OR ".join(clauses)
        rows = conn.execute(
            f"SELECT id, bewerbung_id, job_hash, kategorie, text, created_at "
            f"FROM research_notes WHERE {where} ORDER BY created_at DESC, id DESC",
            params,
        ).fetchall()
        return [dict(r) for r in rows]

    def update_job(self, job_hash: str, data: dict):
        """Update editable fields of a job (#90).

        v1.6.5 (#539): score in allowed-Liste aufgenommen, damit fit_analyse
        und stelle_bearbeiten ihren neu berechneten Score zurueckschreiben
        koennen. Vorher wurde der Score-Update stillschweigend verworfen
        (Whitelist-Filter), v1.6.4-Score-Recompute wirkte daher nur auf
        Test-Ebene, nicht in der echten DB.
        """
        conn = self.connect()
        target_hash = self.resolve_job_hash(job_hash)
        if not target_hash:
            return
        allowed = ("title", "company", "location", "description", "research_notes",
                   "score", "url", "is_search_url",
                   # v1.7.22 (#942): sonst kommen die Teilscores beim
                   # Neuberechnen des Bestands nicht durch — die
                   # Whitelist filtert unbekannte Felder still weg.
                   "fachscore", "rahmenscore")
        sets, vals = [], []
        for f in allowed:
            if f in data:
                sets.append(f"{f}=?")
                val = data[f]
                if f == "is_search_url":
                    val = 1 if val else 0
                vals.append(val)
        if sets:
            if "score" in data:
                # #954: worauf der neue Score beruht, und wann.
                from .services import wahrheit
                if "description" in data:
                    text = data["description"]
                else:
                    row = conn.execute("SELECT description FROM jobs WHERE hash=?",
                                       (target_hash,)).fetchone()
                    text = row[0] if row else ""
                try:
                    kriterien = self.get_search_criteria()
                except Exception:  # pragma: no cover
                    kriterien = {}
                sets += ["score_am=?", "score_stand=?"]
                vals += [_now(), wahrheit.score_stand(text, kriterien)]
            sets.append("updated_at=?")
            vals.append(_now())
            vals.append(target_hash)
            conn.execute(f"UPDATE jobs SET {','.join(sets)} WHERE hash=?", vals)
            conn.commit()

    def merge_jobs(
        self,
        master_hash: str,
        duplicate_hash: str,
        field_strategy: Optional[dict] = None,
        dry_run: bool = True,
    ) -> dict:
        """Merge zwei Stellen-Datensaetze (#470).

        Verhalten:
        - ``field_strategy``: dict pro Feld, Wert ``'master'`` (default),
          ``'duplikat'`` oder ``'merge'`` (nur fuer description — konkateniert).
        - Felder, die im Master leer/None sind und im Duplikat gefuellt, werden
          automatisch uebernommen — AUSSER die Strategie nennt fuer das
          Feld ausdruecklich ``'master'`` (#1077). Ein leeres Feld kann eine
          Entscheidung sein, gerade bei berechneten Werten.
        - Ortsfelder sind eine Einheit (#1077): kommt ``location`` vom
          Master und unterscheidet sich vom Ort des Duplikats, stammen
          ``distance_km``, ``lat``, ``lon`` und die Fahrstrecke ebenfalls
          vom Master — eine Entfernung gilt fuer ihren Ort.
        - ``0`` ist bei Entfernung und Koordinaten ein Wert, kein
          Leerfeld: 0 km heisst "am Wohnort".
        - Jede Tabelle mit einer Spalte ``job_hash`` wird umgehaengt
          (Bewerbungen, Verknuepfungen, Fundstellen, ...), nicht nur
          ``applications`` (#1077).
        - Duplikat-Job wird geloescht.
        - Alles in einer Transaktion. Bei ``dry_run=True`` wird nur der Plan
          zurueckgegeben, nichts geschrieben.

        Returns:
            dict mit Schluesseln:
              - ``status``: 'vorschau' bei dry_run, sonst 'ok'
              - ``master``: {hash, title, company} des Masters
              - ``duplikat``: dito
              - ``feld_entscheidungen``: {feld: {vorher, nachher, quelle}}
              - ``konflikte``: Liste von Feldern mit abweichenden Werten
              - ``umgehaengte_bewerbungen``: Liste von application-IDs
              - ``fehler``: Optional — Problemen wie 'nicht_gefunden'
        """
        conn = self.connect()
        if master_hash == duplicate_hash:
            return {"fehler": "master und duplikat sind identisch"}

        master = self._find_job_row(master_hash)
        duplicate = self._find_job_row(duplicate_hash)
        if not master:
            return {"fehler": "master_nicht_gefunden", "hash": master_hash}
        if not duplicate:
            return {"fehler": "duplikat_nicht_gefunden", "hash": duplicate_hash}

        master_d = dict(master)
        duplicate_d = dict(duplicate)
        strategy = field_strategy or {}

        # Merge-Plan aufbauen
        mergeable_fields = (
            "title", "company", "location", "url", "description", "score",
            "remote_level", "distance_km", "salary_info", "salary_min",
            "salary_max", "salary_type", "employment_type", "research_notes",
            "veroeffentlicht_am", "lat", "lon",
            "fahrstrecke_km", "fahrzeit_min", "route_quelle",
            "entfernung_quelle", "entfernung_am",
        )
        # v1.7.126 (#1077): was aus dem Ort abgeleitet ist.
        ortsfelder = ("distance_km", "lat", "lon", "fahrstrecke_km",
                      "fahrzeit_min", "route_quelle", "entfernung_quelle",
                      "entfernung_am")
        # #1077 (zweiter Beleg): eine GESCHAETZTE Gehaltsspanne des
        # Duplikats wanderte an eine Stelle mit laufender Bewerbung — und
        # weil `salary_estimated` gar nicht mitging, stand sie dort als
        # BELEGT. Eine Schaetzung wird nie ohne Rueckfrage uebernommen.
        gehaltsfelder = ("salary_min", "salary_max", "salary_type",
                         "salary_info")
        dup_geschaetzt = bool(duplicate_d.get("salary_estimated"))
        null_ist_wert = {"distance_km", "lat", "lon", "fahrstrecke_km",
                         "fahrzeit_min"}

        def _ort_norm(v):
            return " ".join(str(v or "").lower().split())

        ort_vom_master = (
            strategy.get("location", "master") != "duplikat"
            and _ort_norm(master_d.get("location"))
            != _ort_norm(duplicate_d.get("location"))
            and _ort_norm(master_d.get("location")) != "")
        feld_entscheidungen: dict = {}
        konflikte: list[str] = []
        new_values: dict = {}
        for f in mergeable_fields:
            if f not in master_d and f not in duplicate_d:
                continue  # Spalte gibt es in diesem Bestand nicht
            mv = master_d.get(f)
            dv = duplicate_d.get(f)
            leer = (None, "") if f in null_ist_wert else (None, "", 0)
            mv_filled = mv not in leer
            dv_filled = dv not in leer
            if mv == dv:
                continue  # nichts zu tun
            # #1077: der Ort des Masters gilt, also auch seine Entfernung —
            # es sei denn, fuer das Feld steht ausdruecklich etwas anderes.
            if (f in ortsfelder and ort_vom_master
                    and strategy.get(f) != "duplikat"):
                feld_entscheidungen[f] = {
                    "vorher": mv, "nachher": mv, "quelle": "master_ort",
                }
                continue
            if (f in gehaltsfelder and dup_geschaetzt and not mv_filled
                    and dv_filled and strategy.get(f) != "duplikat"):
                feld_entscheidungen[f] = {
                    "vorher": mv, "nachher": mv,
                    "quelle": "duplikat_geschaetzt_nicht_uebernommen",
                }
                continue
            if not mv_filled and dv_filled and strategy.get(f) == "master":
                # #1077: ausdrueckliche Strategie gewinnt auch gegen ein
                # leeres Master-Feld.
                feld_entscheidungen[f] = {
                    "vorher": mv, "nachher": mv, "quelle": "master",
                }
                continue
            if not mv_filled and dv_filled:
                # Master leer, Duplikat gefuellt -> automatisch
                new_values[f] = dv
                feld_entscheidungen[f] = {
                    "vorher": mv, "nachher": dv, "quelle": "duplikat_auto",
                }
                continue
            if mv_filled and not dv_filled:
                feld_entscheidungen[f] = {
                    "vorher": mv, "nachher": mv, "quelle": "master_auto",
                }
                continue
            # Beide unterschiedlich gefuellt -> Konflikt
            konflikte.append(f)
            mode = strategy.get(f, "master")
            if mode == "duplikat":
                new_values[f] = dv
                feld_entscheidungen[f] = {
                    "vorher": mv, "nachher": dv, "quelle": "duplikat",
                }
            elif mode == "merge" and f == "description":
                merged = f"{mv}\n\n--- aus Duplikat {duplicate_hash.split(':', 1)[-1][:8]} ---\n{dv}"
                new_values[f] = merged
                feld_entscheidungen[f] = {
                    "vorher": mv, "nachher": merged, "quelle": "merge",
                }
            else:
                feld_entscheidungen[f] = {
                    "vorher": mv, "nachher": mv, "quelle": "master",
                }

        # #1077: kommt das Gehalt vom Duplikat, kommen seine Herkunft und
        # sein Schaetz-Kennzeichen mit — sonst stuende eine Schaetzung als
        # Beleg da, oder ein Beleg als Schaetzung.
        if any(f in new_values for f in ("salary_min", "salary_max")):
            for f in ("salary_estimated", "salary_quelle", "salary_type"):
                if f in duplicate_d and f not in new_values:
                    new_values[f] = duplicate_d.get(f)

        # Referenzen suchen
        pid = self.get_active_profile_id()
        # #1077: Bewerbungen tragen den Hash in beiden Formen (v1.7.56
        # MERKE 4) — die oeffentliche Form fand die alte Abfrage nie.
        dup_formen = tuple({duplicate_d["hash"],
                            self._public_job_hash(duplicate_d["hash"], pid)
                            or duplicate_d["hash"]})
        _platz = ",".join("?" * len(dup_formen))
        apps_to_move = conn.execute(
            f"SELECT id FROM applications WHERE job_hash IN ({_platz}) "
            "AND (profile_id=? OR profile_id IS NULL)",
            (*dup_formen, pid),
        ).fetchall()
        umgehaengte = [r["id"] for r in apps_to_move]
        # #1077: alle weiteren Tabellen mit einer `job_hash`-Spalte —
        # `application_jobs` (#764) und `job_sources` (#951) blieben vorher
        # auf die geloeschte Stelle zeigend stehen.
        weitere_bezuege: dict = {}
        for (_tab,) in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            if _tab in ("jobs", "applications"):
                continue
            _spalten = {r[1] for r in conn.execute(
                f"PRAGMA table_info({_tab})").fetchall()}
            if "job_hash" not in _spalten:
                continue
            _n = conn.execute(
                f"SELECT COUNT(*) FROM {_tab} WHERE job_hash IN ({_platz})",
                dup_formen).fetchone()[0]
            if _n:
                weitere_bezuege[_tab] = _n
        automatisch = sorted(
            f for f, e in feld_entscheidungen.items()
            if e["quelle"] == "duplikat_auto")
        geschaetzt_liegen_lassen = sorted(
            f for f, e in feld_entscheidungen.items()
            if e["quelle"] == "duplikat_geschaetzt_nicht_uebernommen")

        plan = {
            "status": "vorschau" if dry_run else "ok",
            "master": {
                "hash": master_d["hash"],
                "title": master_d.get("title"),
                "company": master_d.get("company"),
            },
            "duplikat": {
                "hash": duplicate_d["hash"],
                "title": duplicate_d.get("title"),
                "company": duplicate_d.get("company"),
            },
            "feld_entscheidungen": feld_entscheidungen,
            "konflikte": konflikte,
            "umgehaengte_bewerbungen": umgehaengte,
            "umgehaengte_bezuege": weitere_bezuege,
            "neue_werte": new_values,
        }
        # #1077 AK 3: was OHNE Rueckfrage uebernommen wird, steht als
        # eigener Block da — sonst sieht man es erst nach dem Ausfuehren.
        if automatisch:
            plan["ohne_rueckfrage_uebernommen"] = {
                "felder": automatisch,
                "hinweis": (
                    "Diese Felder sind im Master leer und werden aus dem "
                    "Duplikat uebernommen. Soll ein Feld leer bleiben: "
                    "feld_strategie={'<feld>': 'master'}."),
            }
        if geschaetzt_liegen_lassen:
            plan["geschaetzt_nicht_uebernommen"] = {
                "felder": geschaetzt_liegen_lassen,
                "hinweis": (
                    "Das Gehalt des Duplikats ist eine Schätzung und wird "
                    "nicht uebernommen. Wer es trotzdem will: "
                    "feld_strategie={'salary_min': 'duplikat', ...}."),
            }

        if dry_run:
            return plan

        # --- Ausfuehrung ---
        # #1084: Grabstein-Tabelle VOR der Transaktion — das Anlegen
        # committet, und ein commit mittendrin machte das Zusammenfuehren
        # halb.
        from .services import stellen_grabstein as _grabstein
        _grabstein.tabelle_anlegen(conn)
        conn.commit()
        try:
            with conn:
                # 1) Applications umhaengen
                if umgehaengte:
                    conn.execute(
                        "UPDATE applications SET job_hash=?, updated_at=? "
                        f"WHERE job_hash IN ({_platz}) "
                        "AND (profile_id=? OR profile_id IS NULL)",
                        (master_d["hash"], _now(), *dup_formen, pid),
                    )
                # 1b) #1077: weitere Bezuege. OR IGNORE, weil eine
                # Verknuepfung zum Master schon bestehen kann; was danach
                # noch aufs Duplikat zeigt, ist eine Doppelung und geht.
                for _tab in weitere_bezuege:
                    if _tab == "application_jobs":
                        # Eine primaere Verknuepfung bleibt primaer.
                        conn.execute(
                            "UPDATE application_jobs SET is_primary=1 "
                            "WHERE job_hash=? AND application_id IN ("
                            "SELECT application_id FROM application_jobs "
                            f"WHERE job_hash IN ({_platz}) AND is_primary=1)",
                            (master_d["hash"], *dup_formen))
                    conn.execute(
                        f"UPDATE OR IGNORE {_tab} SET job_hash=? "
                        f"WHERE job_hash IN ({_platz})",
                        (master_d["hash"], *dup_formen))
                    conn.execute(
                        f"DELETE FROM {_tab} WHERE job_hash IN ({_platz})",
                        dup_formen)
                # 1c) #1077: Kontakt-Verknuepfungen sind polymorph
                # (`target_kind='job'`) — ohne `job_hash`-Spalte fand die
                # Schema-Suche sie nicht.
                conn.execute(
                    "UPDATE OR IGNORE contact_links SET target_id=? "
                    f"WHERE target_kind='job' AND target_id IN ({_platz})",
                    (master_d["hash"], *dup_formen))
                conn.execute(
                    "DELETE FROM contact_links WHERE target_kind='job' "
                    f"AND target_id IN ({_platz})", dup_formen)
                # 2) Master updaten mit neuen Werten
                if new_values:
                    sets = ", ".join(f"{k}=?" for k in new_values)
                    vals = list(new_values.values()) + [_now(), master_d["hash"]]
                    conn.execute(
                        f"UPDATE jobs SET {sets}, updated_at=? WHERE hash=?",
                        vals,
                    )
                # 3) Duplikat-Job loeschen — mit Grabstein (#1084): sein
                # Hash zeigt dauerhaft auf den Master, und seine URL steht
                # als Fundstelle am Master. Sonst legt der naechste
                # Suchlauf die Stelle als Neufund wieder an.
                _grabstein.anlegen(
                    conn, duplicate_d["hash"], master_d["hash"],
                    url=duplicate_d.get("url") or "",
                    titel=duplicate_d.get("title") or "", jetzt=_now())
                for _eintrag in (master_d, duplicate_d):
                    if (_eintrag.get("url") or "").strip():
                        conn.execute(
                            "INSERT OR IGNORE INTO job_sources "
                            "(job_hash, source, url, gefunden_am) "
                            "VALUES (?, ?, ?, ?)",
                            (master_d["hash"], _eintrag.get("source") or "unbekannt",
                             _eintrag["url"].strip(),
                             _eintrag.get("found_at") or _now()))
                conn.execute("DELETE FROM jobs WHERE hash=?", (duplicate_d["hash"],))
            plan["status"] = "ok"
            return plan
        except Exception as exc:
            return {"fehler": "transaktion_fehlgeschlagen", "detail": str(exc)}

    def set_job_entfernung(self, job_hash: str, km) -> bool:
        """Setzt die Entfernung einer Stelle von Hand — oder gibt sie frei (#1077).

        ``km`` als Zahl (auch 0 = am Wohnort): gilt ab jetzt, und kein
        Suchlauf ueberschreibt sie (`entfernung_quelle = 'mensch'`). Eine
        gespeicherte Fahrstrecke faellt weg — sie gehoerte zum alten Wert —,
        ebenso die Koordinaten des Anzeigenorts: sonst rechnete der
        Reisewiderstand (#965) eine Richtung zu einem Ort, der nicht gilt.
        ``km=None``: die Entfernung ist unbekannt, und die Automatik darf
        sie wieder berechnen.
        """
        conn = self.connect()
        stored = self.resolve_job_hash(job_hash)
        if not stored:
            return False
        if km is None:
            cur = conn.execute(
                "UPDATE jobs SET distance_km=NULL, lat=NULL, lon=NULL, "
                "fahrstrecke_km=NULL, fahrzeit_min=NULL, route_quelle=NULL, "
                "entfernung_quelle=NULL, entfernung_am=NULL, updated_at=? "
                "WHERE hash=?",
                (_now(), stored))
        else:
            cur = conn.execute(
                "UPDATE jobs SET distance_km=?, lat=NULL, lon=NULL, "
                "fahrstrecke_km=NULL, "
                "fahrzeit_min=NULL, route_quelle=NULL, "
                "entfernung_quelle='mensch', entfernung_am=?, updated_at=? "
                "WHERE hash=?",
                (float(km), _now(), _now(), stored))
        conn.commit()
        return cur.rowcount > 0

    def set_job_remote_level(self, job_hash: str, remote_level: str) -> bool:
        """Setzt den Remote-Grad einer Stelle (#1184).

        Gebraucht, wenn das Original einer Google-Stelle nachgetragen wird: bis dahin steht `unbekannt` da,
        dann entscheidet der Text (`google_angaben`). Nur die vier bekannten Stufen; alles andere wird
        abgewiesen, damit kein Tippfehler den Rahmen verfaelscht.
        """
        if remote_level not in ("remote", "hybrid", "vor_ort", "unbekannt"):
            return False
        conn = self.connect()
        stored = self.resolve_job_hash(job_hash)
        if not stored:
            return False
        # #1299: eine von Hand gesetzte Stufe ueberschreibt keine Automatik.
        cur = conn.execute("UPDATE jobs SET remote_level=?, updated_at=? WHERE hash=? "
                           "AND COALESCE(remote_quelle, '') != 'mensch'",
                           (remote_level, _now(), stored))
        conn.commit()
        return cur.rowcount > 0

    def set_job_merkmal_hand(self, job_hash: str, feld: str, wert: str,
                             freigeben: bool = False) -> bool:
        """Setzt Anstellungsform, Umfang oder Remote-Stufe VON HAND (#1299).

        Der Wert gilt ab jetzt dauerhaft: `<feld>_quelle = 'mensch'`, und
        weder ein Suchlauf (`save_jobs`) noch ein Nachzieh-Lauf ueberschreibt
        ihn — dasselbe Muster wie die Entfernung (#1077). ``freigeben=True``
        (Remote oder Umfang auf "unbekannt") gibt das Merkmal an die
        Automatik zurueck. Geprueft wird der Wert vom Aufrufer
        (`services/stelle_aendern`); hier nur, dass das Feld eines der drei ist.
        """
        quelle = self.MERKMAL_QUELLE.get(feld)
        if not quelle:
            return False
        conn = self.connect()
        stored = self.resolve_job_hash(job_hash)
        if not stored:
            return False
        cur = conn.execute(
            f"UPDATE jobs SET {feld}=?, {quelle}=?, updated_at=? WHERE hash=?",
            (wert, None if freigeben else "mensch", _now(), stored))
        conn.commit()
        return cur.rowcount > 0

    def get_company_jobs(self, company: str) -> list:
        """Get all jobs from a specific company."""
        conn = self.connect()
        pid = self.get_active_profile_id()
        return [self._serialize_job_row(r) for r in conn.execute(
            "SELECT * FROM jobs WHERE company LIKE ? "
            "AND (? IS NULL OR profile_id=? OR profile_id IS NULL) "
            "ORDER BY score DESC",
            (f"%{company}%", pid, pid)
        ).fetchall()]

    def get_skill_frequency(self) -> list:
        """Analyze skill keywords frequency in active job descriptions."""
        conn = self.connect()
        pid = self.get_active_profile_id()
        rows = conn.execute(
            "SELECT description FROM jobs WHERE is_active=1 AND description IS NOT NULL "
            "AND (? IS NULL OR profile_id=? OR profile_id IS NULL)",
            (pid, pid)
        ).fetchall()
        return [r["description"] for r in rows]

    # === Follow-ups (PBP-014) ===

    # v1.7.0 (#518) Follow-up-Typ-Hygiene
    # Banner und „Faellige Nachfassaktionen"-Filter zaehlen NUR den Typ
    # `nachfass`. Interview-Erinnerungen / sonstige Notizen gehoeren in
    # die anderen Typen, lösen keinen Alarm aus.
    FOLLOWUP_TYPES = {
        "nachfass": "Nachfass — bei Stille nachhaken (löst Banner aus)",
        "interview_erinnerung": "Interview-Erinnerung (kein Banner)",
        "danke": "Danke-Mail (kein Banner)",
        "info": "Info / Notiz (kein Banner)",
        "sonstiges": "Sonstiges",
    }

    # === Tasks/Todos (v45, #666 D19) ===

    _TASK_TYPES = ("custom", "nachfass", "termin", "vorbereitung")
    _TASK_STATUS = ("offen", "erledigt", "hinfaellig")

    def add_task(self, data: dict) -> str:
        """Legt einen Todo/Task an (#666 D19).

        v1.7.12 (#815, D35): application_id ist optional — Aufgaben ohne
        Bewerbungsbezug ("Suchkriterien nachschaerfen") landeten vorher
        in Notizen, Chats oder gar nicht. Traeger der Profilzuordnung
        ist dann profile_id.
        """
        application_id = data.get("application_id") or None
        titel = (data.get("titel") or "").strip()
        if not titel:
            raise ValueError("titel ist Pflicht")
        typ = data.get("typ", "custom")
        if typ not in self._TASK_TYPES:
            typ = "custom"
        tid = _gen_id()
        profile_id = data.get("profile_id") or self.get_active_profile_id() or ""
        conn = self.connect()
        conn.execute("""
            INSERT INTO tasks (id, application_id, profile_id, typ, titel,
                beschreibung, faellig_am, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'offen', ?, ?)
        """, (
            tid, application_id, profile_id, typ, titel,
            data.get("beschreibung") or "",
            data.get("faellig_am") or None,
            _now(), _now(),
        ))
        conn.commit()
        return tid

    def get_task(self, task_id: str) -> Optional[dict]:
        conn = self.connect()
        row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        return dict(row) if row else None

    def list_tasks(
        self,
        application_id: str | None = None,
        nur_offen: bool = False,
        profile_id: str | None = None,
    ) -> list[dict]:
        """Listet Tasks. Default: alle Tasks des aktiven Profils."""
        conn = self.connect()
        clauses: list[str] = []
        params: list = []
        if application_id is not None:
            clauses.append("application_id=?")
            params.append(application_id)
        if nur_offen:
            clauses.append("status='offen'")
        if profile_id is None:
            profile_id = self.get_active_profile_id()
        if profile_id:
            clauses.append("(profile_id=? OR profile_id IS NULL OR profile_id='')")
            params.append(profile_id)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = conn.execute(
            f"SELECT * FROM tasks{where} "
            "ORDER BY CASE status WHEN 'offen' THEN 0 ELSE 1 END, "
            "COALESCE(faellig_am, '9999-12-31'), created_at",
            params,
        ).fetchall()
        return [dict(r) for r in rows]

    def get_overdue_tasks(self, profile_id: str | None = None,
                          heute: str | None = None) -> list[dict]:
        """Offene Aufgaben mit ueberschrittenem Faelligkeitsdatum (#683).

        Kriterium: status='offen' UND faellig_am < heute (heute selbst gilt
        noch nicht als ueberfaellig). Joint die Bewerbung fuer Titel/Firma +
        Sprung-ID. Aelteste Faelligkeit zuerst.
        """
        conn = self.connect()
        if profile_id is None:
            profile_id = self.get_active_profile_id()
        heute = heute or _now()[:10]
        clauses = ["t.status='offen'", "t.faellig_am IS NOT NULL",
                   "t.faellig_am < ?"]
        params: list = [heute]
        if profile_id:
            clauses.append(
                "(t.profile_id=? OR t.profile_id IS NULL OR t.profile_id='')")
            params.append(profile_id)
        rows = conn.execute(
            "SELECT t.id, t.titel, t.faellig_am, t.application_id, "
            "a.title AS bewerbung_titel, a.company AS firma "
            "FROM tasks t LEFT JOIN applications a ON a.id = t.application_id "
            "WHERE " + " AND ".join(clauses) + " ORDER BY t.faellig_am ASC",
            params,
        ).fetchall()
        return [dict(r) for r in rows]

    def update_task(self, task_id: str, data: dict) -> bool:
        """Update tasks-Felder.

        v1.7.24 (#960): application_id gehoert dazu. Ohne sie war der
        Bewerbungsbezug nur bei der Anlage setzbar — der haeufigste
        Fehlerfall (vergessener Bezug) hatte damit keine Reparatur,
        sondern nur den Ausweg Neuanlage plus hinfaellig. Das erzeugt
        genau das Rauschen, das #815 vermeiden wollte.
        """
        conn = self.connect()
        allowed = ("titel", "beschreibung", "faellig_am", "typ", "notiz",
                   "application_id")
        fields, values = [], []
        for k in allowed:
            if k in data:
                fields.append(f"{k}=?")
                values.append(data[k])
        if not fields:
            return False
        fields.append("updated_at=?")
        values.extend([_now(), task_id])
        cur = conn.execute(
            f"UPDATE tasks SET {', '.join(fields)} WHERE id=?", values,
        )
        conn.commit()
        return cur.rowcount > 0

    def complete_task(self, task_id: str, status: str = "erledigt",
                      notiz: str = "") -> bool:
        if status not in self._TASK_STATUS:
            raise ValueError(f"Ungültiger Status: {status}")
        conn = self.connect()
        cur = conn.execute(
            "UPDATE tasks SET status=?, erledigt_am=?, notiz=COALESCE(NULLIF(?, ''), notiz), updated_at=? "
            "WHERE id=?",
            (status, _now(), notiz, _now(), task_id),
        )
        conn.commit()
        return cur.rowcount > 0

    def reopen_task(self, task_id: str) -> bool:
        conn = self.connect()
        cur = conn.execute(
            "UPDATE tasks SET status='offen', erledigt_am=NULL, updated_at=? "
            "WHERE id=?",
            (_now(), task_id),
        )
        conn.commit()
        return cur.rowcount > 0

    def delete_task(self, task_id: str) -> bool:
        conn = self.connect()
        cur = conn.execute("DELETE FROM tasks WHERE id=?", (task_id,))
        conn.commit()
        return cur.rowcount > 0

    # === Dismiss-Reason-Verwaltung erweitert (v45 C20, #663 Teil 1) ===
    # add_dismiss_reason(label) -> int existiert bereits (Zeile 4939). Diese
    # Helfer ergaenzen es: gezieltes Update + is_active-Toggle (Default 1
    # via Migration). Die alte Signatur bleibt unveraendert.

    def update_dismiss_reason(self, reason_id: int, label: str) -> bool:
        label = (label or "").strip()
        if not label:
            raise ValueError("label ist Pflicht")
        conn = self.connect()
        cur = conn.execute(
            "UPDATE dismiss_reasons SET label=? WHERE id=?", (label, reason_id),
        )
        conn.commit()
        return cur.rowcount > 0

    def set_dismiss_reason_active(self, reason_id: int, is_active: bool) -> bool:
        """Schaltet einen Grund ein oder aus - auch einen Standardgrund (#1297).

        Gilt fuer alle Zeilen desselben Namens im sichtbaren Bereich (eine
        alte eigene Zeile neben der Standardzeile). `sonstiges` und die
        Systemgruende lassen sich nicht abschalten (ValueError).
        """
        from .services.ablehnungsgruende import NICHT_ABSCHALTBAR
        conn = self.connect()
        row = conn.execute("SELECT label FROM dismiss_reasons WHERE id=?",
                           (reason_id,)).fetchone()
        if not row:
            return False
        label = str(row["label"] or "").strip()
        if not is_active and label.lower() in NICHT_ABSCHALTBAR:
            raise ValueError(
                f"'{label}' lässt sich nicht abschalten (Rückfall bzw. Systemgrund).")
        pid = self.get_active_profile_id() or ""
        cur = conn.execute(
            "UPDATE dismiss_reasons SET is_active=? WHERE id=? OR "
            "(LOWER(TRIM(label))=? AND (profile_id='' OR profile_id=? "
            "OR profile_id IS NULL))",
            (1 if is_active else 0, reason_id, label.lower(), pid),
        )
        conn.commit()
        return cur.rowcount > 0

    def dismiss_reason_bestand(self, label: str) -> dict:
        """Wie viele Stellen tragen diesen Grund, wie viele davon von der Automatik (#1297)?

        Ein abgeschalteter Grund aendert den Bestand nicht; der Mensch soll
        aber sehen, was ihn traegt.
        """
        from .services.ablehnungsgruende import gruende_aus_wert
        klein = str(label or "").strip().lower()
        pid = self.get_active_profile_id()
        stellen = automatik = 0
        for r in self.connect().execute(
                "SELECT dismiss_reason, dismissed_by FROM jobs WHERE is_active=0 "
                "AND (profile_id=? OR profile_id IS NULL) "
                "AND LOWER(COALESCE(dismiss_reason,'')) LIKE ?",
                (pid, f"%{klein}%")).fetchall():
            if klein in {g.lower() for g in gruende_aus_wert(r["dismiss_reason"])}:
                stellen += 1
                automatik += (r["dismissed_by"] == "automatik")
        return {"stellen": stellen, "davon_automatisch": automatik}

    def _dismiss_reason_umschreiben(self, conn, alt: str, neu: str) -> int:
        """Ersetzt einen Ablehnungsgrund in `jobs.dismiss_reason` (#663 C65).

        Bis v1.7.75 stand hier ein einzelnes
        `UPDATE ... WHERE dismiss_reason=?`. Das hat den Normalfall NICHT
        getroffen, und zwar gleich zweifach:

        1. **Gross- und Kleinschreibung.** Der Grund heisst im Editor
           `Dublikat`, gespeichert wird `dublikat` — SQLite vergleicht
           TEXT exakt, also traf die Bedingung null Zeilen.
        2. **Die Listenform.** Ein Grund steht seit #913 normalerweise als
           JSON-Liste da (`["dublikat"]`, `["duplikat",
           "falsches_fachgebiet"]`), weil eine Stelle mehrere Gruende
           tragen kann. Ein Vergleich auf den nackten String sieht davon
           nichts.

        Am echten Bestand durchgespielt: **18 Stellen blieben auf dem
        Tippfehler stehen**, waehrend das Werkzeug `zusammengefuehrt`
        meldete — danach zeigten sie auf einen Grund, den es nicht mehr
        gab. Eine Erfolgsmeldung ueber eine Nicht-Aenderung beendet die
        Fehlersuche (#994, #997).

        Zusammengefuehrt wird auf Ebene der EINZELWERTE: eine Stelle, die
        schon beide Schreibweisen traegt, behaelt danach eine — sonst
        entstuende `["duplikat", "duplikat"]`.

        Returns:
            Zahl der geaenderten Stellen.
        """
        import json as _json

        alt_klein = (alt or "").strip().lower()
        neu_wert = (neu or "").strip()
        if not alt_klein or not neu_wert:
            return 0

        zeilen = conn.execute(
            "SELECT hash, dismiss_reason FROM jobs "
            "WHERE dismiss_reason IS NOT NULL AND TRIM(dismiss_reason) != ''"
        ).fetchall()

        geaendert = 0
        for zeile in zeilen:
            roh = zeile["dismiss_reason"]
            text = str(roh).strip()
            # Listenform?
            werte, war_liste = None, False
            if text.startswith("["):
                try:
                    geparst = _json.loads(text)
                    if isinstance(geparst, list):
                        werte, war_liste = [str(w) for w in geparst], True
                except Exception:
                    werte = None
            if werte is None:
                werte = [text]

            if not any(w.strip().lower() == alt_klein for w in werte):
                continue

            # Ersetzen und dabei entdoppeln — die Reihenfolge bleibt.
            neue_werte: list = []
            for w in werte:
                ersetzt = neu_wert if w.strip().lower() == alt_klein else w
                if ersetzt not in neue_werte:
                    neue_werte.append(ersetzt)

            ziel = (_json.dumps(neue_werte, ensure_ascii=False)
                    if war_liste else neue_werte[0])
            conn.execute("UPDATE jobs SET dismiss_reason=? WHERE hash=?",
                         (ziel, zeile["hash"]))
            geaendert += 1
        return geaendert

    #: Felder, in denen Menschen lesen und nie HTML stehen soll (#1122).
    #: Die Stellenbeschreibung gehoert bewusst NICHT dazu.
    _ENTITAETEN_FELDER = {
        "applications": ("title", "company"),
        "jobs": ("title", "company", "location"),
        "tasks": ("titel", "beschreibung", "notiz"),
    }

    def _text_bestand_heilen(self) -> dict:
        """Zeichenverweise und offene Platzhalter im Bestand beheben (#1122).

        Idempotent und nur fuer Zeilen mit Treffer: `&amp;` in Titeln
        (die Aufgabenzeile, der Nachfass-Text und die Bewerbung trugen es),
        `{applied_at}` und `{ansprechpartner}` in Nachfass-Texten. Neue
        Zeilen werden schon beim Schreiben bereinigt (`save_jobs` seit
        #965, `add_application` seit #1122); das hier holt den Bestand nach.
        """
        from .services.nachfass_platzhalter import platzhalter_fuellen
        entitaeten = _entities_aufloesen

        conn = self.connect()
        geheilt = {"zeichenverweise": 0, "platzhalter": 0}
        for tabelle, spalten in self._ENTITAETEN_FELDER.items():
            for spalte in spalten:
                try:
                    zeilen = conn.execute(
                        f"SELECT rowid AS rid, {spalte} AS wert FROM {tabelle} "
                        f"WHERE {spalte} LIKE '%&%;%'").fetchall()
                except sqlite3.Error:
                    continue
                for z in zeilen:
                    neu = entitaeten(z["wert"])
                    if neu != z["wert"]:
                        conn.execute(
                            f"UPDATE {tabelle} SET {spalte}=? WHERE rowid=?",
                            (neu, z["rid"]))
                        geheilt["zeichenverweise"] += 1
        try:
            zeilen = conn.execute(
                "SELECT f.id AS id, f.template AS template, a.applied_at AS applied_at, "
                "a.ansprechpartner AS ansprechpartner FROM follow_ups f "
                "LEFT JOIN applications a ON a.id=f.application_id "
                "WHERE f.template LIKE '%{%}%'").fetchall()
        except sqlite3.Error:
            zeilen = []
        for z in zeilen:
            neu = platzhalter_fuellen(z["template"], {
                "applied_at": z["applied_at"], "ansprechpartner": z["ansprechpartner"]})
            if neu != z["template"]:
                conn.execute("UPDATE follow_ups SET template=? WHERE id=?", (neu, z["id"]))
                geheilt["platzhalter"] += 1
        if any(geheilt.values()):
            conn.commit()
            logger.info("Safety-Net: Text im Bestand bereinigt: %s (#1122)", geheilt)
        return geheilt

    def _standardgruende_zusammenfuehren(self) -> int:
        """Fuehrt gleichbedeutende Eintraege in den Standardgrund zusammen (#1115).

        "Gleichbedeutend" heisst: derselbe Vergleichsschluessel wie in
        `gruende_schreibweise.schluessel` (Kleinschreibung, keine
        Trennzeichen) — `falsches system` und `Falsches-System` sind
        `falsches_system`. Feiner wird bewusst nicht verglichen (dieselbe
        Regel wie beim Werkzeug `ablehnungsgruende_vereinheitlichen`).

        Nur EIGENE Eintraege wandern in den Standardgrund, nie umgekehrt.
        Der Umzug laeuft ueber `rename_dismiss_reason`: Stellen werden
        umgeschrieben, die Zaehler addiert, die Dublette faellt weg.

        Returns:
            Zahl der zusammengefuehrten Eintraege.
        """
        from .services.ablehnungsgruende import STANDARD_GRUENDE
        from .services.gruende_schreibweise import schluessel

        conn = self.connect()
        zeilen = conn.execute(
            "SELECT id, label, is_custom FROM dismiss_reasons").fetchall()
        standard = {z["label"] for z in zeilen
                    if not z["is_custom"] and z["label"] in STANDARD_GRUENDE}
        nach_schluessel = {schluessel(s): s for s in standard}
        zusammen = 0
        for z in zeilen:
            ziel = nach_schluessel.get(schluessel(z["label"]))
            if ziel and z["is_custom"] and z["label"] != ziel:
                self.rename_dismiss_reason(z["id"], ziel)
                zusammen += 1
        if zusammen:
            logger.info("Safety-Net: %d gleichbedeutende Ablehnungsgruende "
                        "in Standardgruende zusammengefuehrt (#1115)", zusammen)
        return zusammen

    def rename_dismiss_reason(self, reason_id: int, new_label: str) -> dict:
        """Benennt einen Ablehnungsgrund um UND zieht bestehende
        ``jobs.dismiss_reason``-Werte mit (#663 C20-Fix, beta.92).

        Anders als das aeltere ``update_dismiss_reason`` (nur Label in der
        Tabelle) korrigiert das hier auch die historischen Eintraege in der
        jobs-Tabelle — genau das, was man bei einem Tippfehler will, sonst
        bliebe der falsch geschriebene Wert als Karteileiche zurueck.

        Kollidiert das neue Label mit einem schon vorhandenen Grund, werden
        beide zusammengefuehrt (Merge): die Jobs wandern aufs Ziel, die
        ``usage_count`` werden addiert, die umbenannte Zeile faellt weg.
        """
        new_label = (new_label or "").strip()
        if not new_label:
            raise ValueError("label ist Pflicht")
        conn = self.connect()
        row = conn.execute(
            "SELECT label, usage_count FROM dismiss_reasons WHERE id=?",
            (reason_id,),
        ).fetchone()
        if not row:
            return {"status": "nicht_gefunden"}
        old_label = row["label"]
        old_usage = row["usage_count"] or 0
        if new_label == old_label:
            return {"status": "unveraendert", "label": new_label,
                    "reassigned_jobs": 0}
        # Historische jobs.dismiss_reason mitziehen (Tippfehler verschwindet)
        reassigned = self._dismiss_reason_umschreiben(
            conn, old_label, new_label)
        other = conn.execute(
            "SELECT id, usage_count FROM dismiss_reasons WHERE label=? AND id!=?",
            (new_label, reason_id),
        ).fetchone()
        if other:
            # Merge in den bereits existierenden Grund
            conn.execute(
                "UPDATE dismiss_reasons SET usage_count=usage_count+? WHERE id=?",
                (old_usage, other["id"]),
            )
            conn.execute("DELETE FROM dismiss_reasons WHERE id=?", (reason_id,))
            conn.commit()
            return {"status": "zusammengefuehrt", "label": new_label,
                    "reassigned_jobs": reassigned, "merged_into": other["id"]}
        conn.execute(
            "UPDATE dismiss_reasons SET label=? WHERE id=?",
            (new_label, reason_id),
        )
        conn.commit()
        return {"status": "umbenannt", "label": new_label,
                "reassigned_jobs": reassigned}

    def delete_dismiss_reason(self, reason_id: int,
                              reassign_to: str = None) -> dict:
        """Loescht einen Ablehnungsgrund (#663 C20-Fix, beta.92).

        Hat der Grund bereits Verwendungen in der jobs-Tabelle, MUSS
        ``reassign_to`` ein anderer Grund sein — die betroffenen Stellen
        werden dann auf diesen umgehaengt, damit keine Stelle ohne gueltigen
        Grund zurueckbleibt (Statistik-/Lerneffekt-Treue). Ohne Verwendung
        wird einfach geloescht.

        #1297: ein STANDARDGRUND wird nicht geloescht, sondern abgeschaltet -
        die Zeile bleibt, damit er beim naechsten Start nicht neu entsteht;
        der Bestand bleibt, wie er ist. `sonstiges` und Systemgruende
        bleiben (ValueError).
        """
        from .services.ablehnungsgruende import NICHT_ABSCHALTBAR, ist_standardgrund
        conn = self.connect()
        row = conn.execute(
            "SELECT label, usage_count FROM dismiss_reasons WHERE id=?",
            (reason_id,),
        ).fetchone()
        if not row:
            return {"status": "nicht_gefunden"}
        if str(row["label"] or "").strip().lower() in NICHT_ABSCHALTBAR:
            raise ValueError(
                f"'{row['label']}' lässt sich nicht löschen (Rückfall bzw. Systemgrund).")
        if ist_standardgrund(row["label"]):
            self.set_dismiss_reason_active(reason_id, False)
            return {"status": "abgeschaltet", "label": row["label"],
                    "reassigned_jobs": 0, "reassigned_to": None}
        old_label = row["label"]
        old_usage = row["usage_count"] or 0
        used = conn.execute(
            "SELECT COUNT(*) AS n FROM jobs WHERE dismiss_reason=?",
            (old_label,),
        ).fetchone()["n"]
        target = (reassign_to or "").strip()
        reassigned = 0
        if used > 0:
            if not target:
                raise ValueError(
                    f"Neu-Zuordnung noetig: {used} Stellen nutzen "
                    f"'{old_label}'."
                )
            if target == old_label:
                raise ValueError("Neu-Zuordnung muss ein anderer Grund sein.")
            cur = conn.execute(
                "UPDATE jobs SET dismiss_reason=? WHERE dismiss_reason=?",
                (target, old_label),
            )
            reassigned = cur.rowcount or 0
        if target and (used > 0 or old_usage > 0):
            # Anzeige-Statistik (usage_count) aufs Ziel uebertragen
            conn.execute(
                "UPDATE dismiss_reasons SET usage_count=usage_count+? "
                "WHERE label=?",
                (max(reassigned, old_usage), target),
            )
        conn.execute("DELETE FROM dismiss_reasons WHERE id=?", (reason_id,))
        conn.commit()
        return {"status": "geloescht", "label": old_label,
                "reassigned_jobs": reassigned, "reassigned_to": target or None}

    def add_follow_up(self, application_id: str, scheduled_date: str,
                      follow_up_type: str = "nachfass", template: str = "") -> str:
        """Schedule a follow-up for an application.

        v1.7.0 (#518): follow_up_type wird gegen FOLLOWUP_TYPES validiert —
        unbekannte Typen werden auf 'sonstiges' normalisiert (statt
        stillschweigend als 'nachfass' zu landen, was Banner-Alarme
        ausgeloest haette).
        """
        if follow_up_type not in self.FOLLOWUP_TYPES:
            logger.warning("Unbekannter follow_up_type %r → normalisiert auf 'sonstiges'",
                           follow_up_type)
            follow_up_type = "sonstiges"
        conn = self.connect()
        fid = _gen_id()
        conn.execute("""
            INSERT INTO follow_ups (id, application_id, scheduled_date,
                follow_up_type, template, status, created_at)
            VALUES (?, ?, ?, ?, ?, 'geplant', ?)
        """, (fid, application_id, scheduled_date, follow_up_type, template, _now()))
        conn.commit()
        return fid

    def get_pending_follow_ups(self) -> list:
        """Get all pending follow-ups with application details."""
        conn = self.connect()
        pid = self.get_active_profile_id()
        return [dict(r) for r in conn.execute("""
            SELECT f.*, a.title, a.company, a.status as app_status, a.applied_at
            FROM follow_ups f
            JOIN applications a ON f.application_id = a.id
            WHERE f.status = 'geplant'
              AND (? IS NULL OR a.profile_id=? OR a.profile_id IS NULL)
            ORDER BY f.scheduled_date ASC
        """, (pid, pid)).fetchall()]

    def complete_follow_up(self, follow_up_id: str, status: str = "gesendet"):
        """Mark a follow-up as completed or skipped."""
        conn = self.connect()
        conn.execute(
            "UPDATE follow_ups SET status=?, completed_at=? WHERE id=?",
            (status, _now(), follow_up_id)
        )
        conn.commit()

    def get_follow_up(self, follow_up_id: str) -> Optional[dict]:
        """Get a single follow-up by ID (#453)."""
        conn = self.connect()
        row = conn.execute(
            "SELECT * FROM follow_ups WHERE id=?", (follow_up_id,)
        ).fetchone()
        return dict(row) if row else None

    def update_follow_up(self, follow_up_id: str, data: dict):
        """Update follow-up fields (scheduled_date, template). #453"""
        conn = self.connect()
        fields = []
        values = []
        for key in ("scheduled_date", "template", "follow_up_type"):
            if key in data:
                fields.append(f"{key}=?")
                values.append(data[key])
        if not fields:
            return
        values.append(follow_up_id)
        conn.execute(f"UPDATE follow_ups SET {', '.join(fields)} WHERE id=?", values)
        conn.commit()

    def dismiss_open_followups_for_application(self, application_id: str, reason: str = "") -> int:
        """Setze alle offenen Follow-ups einer Bewerbung auf 'hinfaellig' (z.B. bei Absage). #453"""
        conn = self.connect()
        cur = conn.execute(
            "UPDATE follow_ups SET status='hinfaellig', completed_at=? "
            "WHERE application_id=? AND status='geplant'",
            (_now(), application_id)
        )
        conn.commit()
        return cur.rowcount or 0

    # === Settings ===

    def get_setting(self, key: str, default=None):
        conn = self.connect()
        cur = conn.execute("SELECT value FROM settings WHERE key=?", (key,))
        row = cur.fetchone()
        return json.loads(row["value"]) if row else default

    def get_setting_zahl(self, key: str, vorgabe: int) -> int:
        """Eine ganzzahlige Einstellung — und eine 0 bleibt 0 (#1091).

        `int(get_setting(k, 14) or 14)` hielt eine eingetragene 0 fuer
        "fehlt" und machte daraus die Vorgabe: "0 schaltet sie ab" stand
        im Hilfetext, und nach dem Neuladen stand 14 im Feld. Die Vorgabe
        gilt nur, wenn nichts oder etwas Unlesbares gespeichert ist."""
        wert = self.get_setting(key, None)
        if wert is None or wert == "":
            return vorgabe
        try:
            return int(wert)
        except (TypeError, ValueError):
            return vorgabe

    def set_setting(self, key: str, value):
        conn = self.connect()
        conn.execute("""
            INSERT OR REPLACE INTO settings (key, value)
            VALUES (?, ?)
        """, (key, json.dumps(value, ensure_ascii=False)))
        conn.commit()

    def set_fahrstrecke(self, stored_hash: str, km=None, minuten=None,
                        quelle=None, *, lat=None, lon=None) -> bool:
        """Fahrstrecke und/oder Koordinaten einer Stelle nachtragen (#950).

        `stored_hash` ist die gespeicherte Form (mit Profil-Praefix), wie
        sie aus `SELECT hash FROM jobs` kommt. Ohne Wert passiert nichts —
        eine fehlende Route ueberschreibt keine vorhandene.
        """
        felder: dict = {}
        if km is not None:
            felder.update(fahrstrecke_km=km, fahrzeit_min=minuten,
                          route_quelle=quelle)
        if lat is not None and lon is not None:
            felder.update(lat=lat, lon=lon)
        if not felder:
            return False
        conn = self.connect()
        setz = ", ".join(f"{k}=?" for k in felder)
        cur = conn.execute(f"UPDATE jobs SET {setz} WHERE hash=?",
                           (*felder.values(), stored_hash))
        conn.commit()
        return (cur.rowcount or 0) > 0

    # === Lern-System (v1.7.0-beta.26, #594 Stufe 1) ===

    def add_activity_event(self, data: dict) -> int:
        """Speichert ein User-Activity-Event (UI-Klick, Tab-Wechsel, Scroll, ...).

        Wird ueber `POST /api/activity/track` befuellt. Gehoert zu Issue #594.

        Args (alle optional ausser event_type):
            event_type: Pflicht. z.B. 'page_view', 'click', 'filter_apply',
                        'workflow_abort', 'scroll', 'dwell', 'llm_correction'
            entity_type: optional, z.B. 'application', 'job', 'document'
            entity_id: optional, ID des betroffenen Datensatzes
            page: optional, Seiten-ID (z.B. 'bewerbungen', 'stellen')
            action: optional, Sub-Action (z.B. 'create', 'edit', 'delete')
            metadata: optional dict, wird als JSON gespeichert
            session_id: optional, fuer Sitzungs-Aggregation
            app_version: aktuelle PBP-Version (fuer Update-Reset)
        """
        if not (data.get("learning_enabled", True)):
            # Falls Setting deaktiviert ist, NICHT speichern
            return 0
        conn = self.connect()
        cur = conn.execute(
            "INSERT INTO user_activity_events "
            "(profile_id, event_type, entity_type, entity_id, page, action, "
            " metadata_json, session_id, app_version, timestamp) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                self.get_active_profile_id(),
                data.get("event_type"),
                data.get("entity_type"),
                data.get("entity_id"),
                data.get("page"),
                data.get("action"),
                json.dumps(data.get("metadata") or {}, ensure_ascii=False),
                data.get("session_id"),
                data.get("app_version"),
                _now(),
            )
        )
        conn.commit()
        return cur.lastrowid or 0

    def add_activity_events_batch(self, events: list) -> int:
        """Bulk-Insert mehrerer Events (vom Frontend gepoolt geschickt)."""
        if not events:
            return 0
        conn = self.connect()
        pid = self.get_active_profile_id()
        rows = [
            (
                pid,
                e.get("event_type"),
                e.get("entity_type"),
                e.get("entity_id"),
                e.get("page"),
                e.get("action"),
                json.dumps(e.get("metadata") or {}, ensure_ascii=False),
                e.get("session_id"),
                e.get("app_version"),
                e.get("timestamp") or _now(),
            )
            for e in events if e.get("event_type")
        ]
        conn.executemany(
            "INSERT INTO user_activity_events "
            "(profile_id, event_type, entity_type, entity_id, page, action, "
            " metadata_json, session_id, app_version, timestamp) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows
        )
        conn.commit()
        return len(rows)

    def get_activity_event_count(self) -> int:
        """Anzahl gespeicherter Events fuer das aktive Profil."""
        conn = self.connect()
        pid = self.get_active_profile_id()
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM user_activity_events "
            "WHERE profile_id=? OR profile_id IS NULL", (pid,)
        ).fetchone()
        return row["n"] if row else 0

    def clear_activity_events(self) -> int:
        """Loescht ALLE Activity-Events fuer das aktive Profil. Domain-Daten
        bleiben unangetastet. Fuer „Lerndaten loeschen"-Button."""
        conn = self.connect()
        pid = self.get_active_profile_id()
        cur = conn.execute(
            "DELETE FROM user_activity_events "
            "WHERE profile_id=? OR profile_id IS NULL", (pid,)
        )
        conn.commit()
        return cur.rowcount

    def prune_activity_events_older_than(self, days: int) -> int:
        """Aufraeumen: alte Events loeschen (Default-Cleanup nach 90 Tagen).
        Wird vom Auto-Engine-Tick aufgerufen."""
        from datetime import datetime, timedelta
        cutoff = (datetime.now() - timedelta(days=days)).isoformat()
        conn = self.connect()
        cur = conn.execute(
            "DELETE FROM user_activity_events WHERE timestamp < ?", (cutoff,)
        )
        conn.commit()
        return cur.rowcount

    def is_learning_enabled(self) -> bool:
        """Profil-Setting `learning_enabled` (Default True, User-Vorgabe)."""
        return bool(self.get_profile_setting("learning_enabled", True))

    # === v1.7.0-beta.28 (#594 Stufe 3): learning_insights CRUD ===

    def upsert_learning_insight(self, data: dict) -> int:
        """Speichert oder aktualisiert ein learning_insight.

        Wenn ein aktives Insight mit gleichem (profile_id, kind, title) existiert,
        wird `observed_count` inkrementiert und `last_seen_at` aktualisiert.
        Sonst wird ein neuer Eintrag angelegt.

        Args:
            kind: filter_recommendation | ux_friction | workflow_optimization |
                  dismiss_pattern | positive_signal
            title: kurzer Titel
            details: dict, wird als JSON gespeichert (z.B. {"recommendation": "..."})
            score: 0.0-1.0 fuer Sortierung
            scope: optional, z.B. "page:stellen" oder "workflow:erfassen"
            app_version: aktuelle PBP-Version (fuer Update-Reset)
        """
        pid = self.get_active_profile_id()
        kind = data.get("kind") or "unknown"
        title = data.get("title") or ""
        details = data.get("details") or {}
        score = float(data.get("score") or 0.0)
        scope = data.get("scope")
        app_version = data.get("app_version")

        conn = self.connect()
        # Existierendes aktives Insight suchen
        existing = conn.execute(
            "SELECT id, observed_count FROM learning_insights "
            "WHERE (profile_id=? OR (profile_id IS NULL AND ? IS NULL)) "
            "AND kind=? AND title=? AND is_active=1 LIMIT 1",
            (pid, pid, kind, title)
        ).fetchone()

        # v1.7.11 (#799): Der Exakt-Vergleich oben greift nicht, wenn sich
        # nur die Zahl in der Aussage aendert ("85 % der Aussortierungen…"
        # -> "86 % …"). Genau so entstand das belegte Duplikat. Zweiter
        # Versuch daher mit zahlen-normalisiertem Titel. Widersprochene
        # Aussagen (bestaetigt_vom_user=-1) werden dabei NICHT
        # wiederbelebt — sie sollen nie erneut auftauchen.
        if not existing:
            def _norm(s: str) -> str:
                return "".join(c for c in (s or "").lower() if not c.isdigit())
            ziel = _norm(title)
            # Schutz gegen Ueber-Deduplizierung: Bleibt nach dem Entfernen
            # der Zahlen kaum Text uebrig ("Hint 1" -> "hint "), taugt das
            # nicht als Identitaet — dann greift nur der Exakt-Vergleich.
            # Echte Erkenntnis-Saetze sind deutlich laenger.
            if len(ziel.strip()) < 25:
                ziel = None
            for r in (conn.execute(
                "SELECT id, observed_count, title, bestaetigt_vom_user "
                "FROM learning_insights "
                "WHERE (profile_id=? OR (profile_id IS NULL AND ? IS NULL)) "
                "AND kind=? AND is_active=1", (pid, pid, kind)
            ).fetchall() if ziel else []):
                if _norm(r["title"]) == ziel:
                    if r["bestaetigt_vom_user"] == -1:
                        return r["id"]  # widersprochen: nichts auffrischen
                    existing = r
                    break

        now = _now()
        if existing:
            conn.execute(
                "UPDATE learning_insights SET "
                "observed_count=observed_count+1, "
                "last_seen_at=?, score=?, details_json=?, title=? "
                "WHERE id=?",
                (now, score, json.dumps(details, ensure_ascii=False),
                 title, existing["id"])
            )
            conn.commit()
            return existing["id"]
        cur = conn.execute(
            "INSERT INTO learning_insights "
            "(profile_id, kind, scope, title, details_json, score, "
            " observed_count, first_seen_at, last_seen_at, "
            " app_version_at_creation, is_active, is_shared) "
            "VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, 1, 0)",
            (pid, kind, scope, title,
             json.dumps(details, ensure_ascii=False), score,
             now, now, app_version)
        )
        conn.commit()
        return cur.lastrowid or 0

    def list_learning_insights(self, only_active: bool = True,
                               limit: int = 20) -> list:
        """Liefert die aktuellsten learning_insights fuer das aktive Profil."""
        pid = self.get_active_profile_id()
        conn = self.connect()
        sql = (
            "SELECT id, kind, scope, title, details_json, score, "
            "observed_count, first_seen_at, last_seen_at, "
            "app_version_at_creation, is_active, is_shared, dismissed_at, "
            "COALESCE(bestaetigt_vom_user, 0) AS bvu "
            "FROM learning_insights "
            "WHERE (profile_id=? OR profile_id IS NULL) "
        )
        if only_active:
            sql += "AND is_active=1 "
        sql += "ORDER BY score DESC, last_seen_at DESC LIMIT ?"
        rows = conn.execute(sql, (pid, int(limit))).fetchall()
        out = []
        for r in rows:
            try:
                details = json.loads(r["details_json"] or "{}")
            except Exception:
                details = {}
            try:
                bvu = r["bvu"]
            except (IndexError, KeyError):
                bvu = 0
            out.append({
                "id": r["id"],
                "kind": r["kind"],
                "scope": r["scope"],
                "title": r["title"],
                "details": details,
                "recommendation": details.get("recommendation", ""),
                # v1.7.11 (#799): Evidenz, Konfidenz und Fallzahl mit
                # ausliefern, damit die Karte im Dashboard zeigen kann,
                # WORAUF eine Aussage beruht — und ob sie belastbar ist.
                "evidenz": details.get("evidenz", {}),
                "konfidenz": details.get("konfidenz", r["score"]),
                "belegt_durch_n": details.get("belegt_durch_n",
                                              r["observed_count"]),
                "bereich": r["scope"] or "strategie",
                "score": r["score"],
                "observed_count": r["observed_count"],
                "first_seen_at": r["first_seen_at"],
                "last_seen_at": r["last_seen_at"],
                "app_version_at_creation": r["app_version_at_creation"],
                "is_active": bool(r["is_active"]),
                "is_shared": bool(r["is_shared"]),
                "dismissed_at": r["dismissed_at"],
                "bestaetigt": {0: "offen", 1: "bestaetigt",
                               -1: "widersprochen"}.get(bvu, "offen"),
            })
        return out

    def dismiss_learning_insight(self, insight_id: int) -> bool:
        """Markiert ein Insight als dismissed (User klickt 'Nicht mehr anzeigen')."""
        conn = self.connect()
        cur = conn.execute(
            "UPDATE learning_insights SET is_active=0, dismissed_at=? "
            "WHERE id=?",
            (_now(), int(insight_id))
        )
        conn.commit()
        return cur.rowcount > 0

    def reset_learning_insights(self) -> int:
        """v1.7.6 (#689, F21-Rest): Lernprotokoll komplett zuruecksetzen.

        Loescht ALLE learning_insights des aktiven Profils (harter Reset,
        User-Steuerung ueber die lokale KI) — die Pattern-Analyse baut das
        Protokoll beim naechsten Lauf neu auf. Liefert die Anzahl geloeschter
        Eintraege.
        """
        conn = self.connect()
        pid = self.get_active_profile_id()
        cur = conn.execute(
            "DELETE FROM learning_insights WHERE (profile_id=? OR profile_id IS NULL)",
            (pid,)
        )
        conn.commit()
        return cur.rowcount

    def deactivate_outdated_insights(self, current_version: str) -> int:
        """Bei Version-Update: Insights, die fuer eine aeltere Version erstellt
        wurden und seit > 30 Tagen nicht mehr beobachtet wurden, deaktivieren.

        Hintergrund: User-Verhalten kann sich nach Update aendern. Alte Insights
        sollen erneut validiert werden, statt 1:1 weiter angezeigt zu werden.
        """
        from datetime import datetime, timedelta
        cutoff = (datetime.now() - timedelta(days=30)).isoformat()
        conn = self.connect()
        cur = conn.execute(
            "UPDATE learning_insights SET is_active=0, "
            "dismissed_at=COALESCE(dismissed_at, ?) "
            "WHERE is_active=1 "
            "AND (app_version_at_creation IS NULL "
            "     OR app_version_at_creation != ?) "
            "AND last_seen_at < ?",
            (_now(), current_version, cutoff)
        )
        conn.commit()
        return cur.rowcount

    # === v1.7.0-beta.30 (#594 Stufe 5): Telemetrie-Sharing-Settings ===

    def get_telemetry_settings(self) -> dict:
        """Telemetrie-Sharing-Konfiguration. User-Vorgabe:
        - Default OFF (nur „groessere Sachen" oder wiederholte Patterns)
        - Interval-konfigurierbar (Wochen-Default, abschaltbar mit 0)
        - Mail-Adresse: PBP-Service@Elwosa.de (User-Vorgabe)
        """
        # WICHTIG: 0 ist eine valide explizite Wahl ("nie automatisch"),
        # darf nicht durch `or 7` auf den Default zurueckfallen.
        raw_iv = self.get_profile_setting("telemetry_share_interval_days", 7)
        try:
            interval = int(raw_iv) if raw_iv is not None else 7
        except (TypeError, ValueError):
            interval = 7
        return {
            "enabled": bool(self.get_profile_setting("telemetry_share_enabled", False)),
            "interval_days": interval,
            "last_share_at": self.get_profile_setting("telemetry_share_last_at", "") or "",
            "recipient": self.get_setting(
                "telemetry_share_recipient", "PBP-Service@Elwosa.de"
            ) or "PBP-Service@Elwosa.de",
        }

    def set_telemetry_settings(self, *, enabled: Optional[bool] = None,
                               interval_days: Optional[int] = None) -> dict:
        if enabled is not None:
            self.set_profile_setting("telemetry_share_enabled", bool(enabled))
        if interval_days is not None:
            iv = int(interval_days)
            if iv not in (0, 7, 14, 30):
                raise ValueError("interval_days muss 0, 7, 14 oder 30 sein")
            self.set_profile_setting("telemetry_share_interval_days", iv)
        return self.get_telemetry_settings()

    def mark_telemetry_shared(self, when_iso: Optional[str] = None) -> str:
        ts = when_iso or _now()
        self.set_profile_setting("telemetry_share_last_at", ts)
        # Auch die Insights, die geshared wurden, markieren
        try:
            conn = self.connect()
            pid = self.get_active_profile_id()
            conn.execute(
                "UPDATE learning_insights SET is_shared=1 "
                "WHERE is_active=1 AND (profile_id=? OR profile_id IS NULL)",
                (pid,)
            )
            conn.commit()
        except Exception:
            pass
        return ts

    # === v1.7.0-beta.94 (#677/#678): Automatik-Scheduler ===============

    _AUTOMATIK_INTERVALS = (0, 1, 3, 7, 14, 30)  # Tage; 0 = aus

    def get_automatik_settings(self) -> dict:
        """Intervalle (in Tagen) + letzter Lauf fuer die Hintergrund-Automatik.

        Drei Tasks: `jobsuche` (interne Scraper), `lernen` (Ollama-Pattern-Analyse) und `aufraeumen` (die
        Aufraeum-Runde, #1139; Vorgabe taeglich). 0 = aus. Pro Profil gespeichert.
        """
        def _iv(key, vorgabe=0):
            raw = self.get_profile_setting(key, None)
            if raw is None or raw == "":
                return vorgabe
            try:
                v = int(raw)
            except (TypeError, ValueError):
                return vorgabe
            return v if v in self._AUTOMATIK_INTERVALS else vorgabe
        return {
            "jobsuche_intervall_tage": _iv("automatik_jobsuche_intervall_tage"),
            "jobsuche_last_at": self.get_profile_setting("automatik_jobsuche_last_at", "") or "",
            "lernen_intervall_tage": _iv("automatik_lernen_intervall_tage"),
            "lernen_last_at": self.get_profile_setting("automatik_lernen_last_at", "") or "",
            "aufraeumen_intervall_tage": _iv("automatik_aufraeumen_intervall_tage", 1),
            "aufraeumen_last_at": self.get_profile_setting("automatik_aufraeumen_last_at", "") or "",
        }

    def set_automatik_settings(self, *, jobsuche_intervall_tage: Optional[int] = None,
                               lernen_intervall_tage: Optional[int] = None,
                               aufraeumen_intervall_tage: Optional[int] = None) -> dict:
        if jobsuche_intervall_tage is not None:
            iv = int(jobsuche_intervall_tage)
            if iv not in self._AUTOMATIK_INTERVALS:
                raise ValueError(
                    f"intervall_tage muss eins von {self._AUTOMATIK_INTERVALS} sein")
            self.set_profile_setting("automatik_jobsuche_intervall_tage", iv)
        if lernen_intervall_tage is not None:
            iv = int(lernen_intervall_tage)
            if iv not in self._AUTOMATIK_INTERVALS:
                raise ValueError(
                    f"intervall_tage muss eins von {self._AUTOMATIK_INTERVALS} sein")
            self.set_profile_setting("automatik_lernen_intervall_tage", iv)
        if aufraeumen_intervall_tage is not None:
            iv = int(aufraeumen_intervall_tage)
            if iv not in self._AUTOMATIK_INTERVALS:
                raise ValueError(
                    f"intervall_tage muss eins von {self._AUTOMATIK_INTERVALS} sein")
            self.set_profile_setting("automatik_aufraeumen_intervall_tage", iv)
        return self.get_automatik_settings()

    def mark_automatik_run(self, kind: str, when_iso: Optional[str] = None) -> str:
        """Setzt den letzten-Lauf-Zeitstempel. kind: 'jobsuche', 'lernen' oder 'aufraeumen'."""
        if kind not in ("jobsuche", "lernen", "aufraeumen"):
            raise ValueError("kind muss 'jobsuche', 'lernen' oder 'aufraeumen' sein")
        ts = when_iso or _now()
        self.set_profile_setting(f"automatik_{kind}_last_at", ts)
        return ts

    # === v1.7.0-beta.32 (#564): Portal-spezifische Such-Profile ===

    # #1147: So sah die LinkedIn-Vorgabe bis v1.7.147 aus — mit den
    # Suchbegriffen des Entwicklers (PDM, PLM) und dem Branchenfilter
    # Maschinenbau. Sie wurde beim ersten Lesen fuer JEDEN angelegt; eine
    # Pflegekraft bekam damit 'PLM' in ihre LinkedIn-Suche. Die Vorlage
    # bleibt nur noch, um eine UNVERAENDERTE Zeile dieser Art zu erkennen
    # und zu bereinigen (`_linkedin_vorgabe_bereinigen`). Nichts liest sie
    # als Vorgabe.
    _LINKEDIN_VORGABE_ALT = {
        "primaere_suchen": [
            {
                "keywords": "PDM",
                "filter": {
                    "branche": ["Maschinenbau", "Automotive",
                                "Industrieautomation"],
                    "erfahrungslevel": ["mid_senior", "director"],
                },
                "notiz": "PDM ist seltener als PLM, treffsicherer.",
            },
            {
                "keywords": "PLM Berater",
                "notiz": "DACH-spezifisch, treffsicher.",
            },
            {
                "keywords": "Product Lifecycle Management",
                "notiz": "Ausgeschriebener Begriff schlägt Abkürzung.",
            },
        ],
        "sekundaere_suchen": [
            {
                "keywords": "PLM",
                "filter": {
                    "branche": ["Maschinenbau", "Automotive",
                                "Industrieautomation"],
                },
                "notiz": (
                    "ZWINGEND mit Branchen-Filter — sonst matcht jede "
                    "3-Buchstaben-Abkuerzung."
                ),
            },
        ],
        "nicht_verwenden": [
            {
                "wert": "PLM Architect",
                "grund": "Phrase-Match liefert 0 Treffer (LinkedIn).",
            },
            {
                "wert": "PLM Manager",
                "grund": "Phrase-Match liefert 0 Treffer (LinkedIn).",
            },
            {
                "wert": "PRO.FILE",
                "grund": "Produktname, keine Stellenbezeichnung.",
            },
        ],
        "notizen": (
            "LinkedIn-Volltextsuche scannt über Beschreibung statt nur "
            "Titel. Generische Begriffe wie 'PLM' matchen viel Müll. "
            "Branchen-Filter sind wichtiger als Phrase-Match."
        ),
    }

    # #1147: Womit ein LinkedIn-Suchprofil beginnt — OHNE Fachbegriffe. Die
    # allgemeinen Erfahrungen aus #564 bleiben als Notiz (sie gelten fuer
    # jedes Fachgebiet), die Suchbegriffe kommen aus den Suchkriterien oder
    # vom Menschen selbst.
    _LINKEDIN_START = {
        "primaere_suchen": [],
        "sekundaere_suchen": [],
        "nicht_verwenden": [],
        "notizen": (
            "LinkedIn-Volltextsuche scannt über die Beschreibung statt nur "
            "den Titel. Kurze Abkürzungen (etwa drei Buchstaben) treffen "
            "viel Unbeteiligtes; ein ausgeschriebener Titel schlägt sie. "
            "Ein Branchen-Filter ist wichtiger als ein Phrase-Match, und "
            "eine sehr seltene Berufsbezeichnung in Anführungszeichen "
            "liefert oft gar nichts."
        ),
    }

    def _linkedin_vorgabe_bereinigen(self, conn) -> int:
        """Setzt eine UNVERAENDERTE alte LinkedIn-Vorgabe auf den neutralen Start.

        Eine Zeile gilt als unveraendert, wenn ihr Inhalt der alten Vorgabe
        gleicht UND sie nie gespeichert wurde (`updated_at == created_at`).
        Wer sie angefasst hat — auch nur einen Begriff —, behaelt sie so, wie
        sie ist. Gibt zurueck, wie viele Zeilen bereinigt wurden.
        """
        alt = self._LINKEDIN_VORGABE_ALT
        geraeumt = 0
        for row in conn.execute(
                "SELECT id, primaere_suchen_json, sekundaere_suchen_json, "
                "nicht_verwenden_json, notizen, created_at, updated_at "
                "FROM portal_search_profiles WHERE portal='linkedin'").fetchall():
            if (row["updated_at"] or "") != (row["created_at"] or ""):
                continue
            try:
                heute = {
                    "primaere_suchen": json.loads(row["primaere_suchen_json"] or "[]"),
                    "sekundaere_suchen": json.loads(row["sekundaere_suchen_json"] or "[]"),
                    "nicht_verwenden": json.loads(row["nicht_verwenden_json"] or "[]"),
                    "notizen": row["notizen"] or "",
                }
            except Exception:  # noqa: BLE001
                continue
            if heute != {k: alt[k] for k in heute}:
                continue
            start = self._LINKEDIN_START
            conn.execute(
                "UPDATE portal_search_profiles SET primaere_suchen_json=?, "
                "sekundaere_suchen_json=?, nicht_verwenden_json=?, notizen=? WHERE id=?",
                (json.dumps(start["primaere_suchen"], ensure_ascii=False),
                 json.dumps(start["sekundaere_suchen"], ensure_ascii=False),
                 json.dumps(start["nicht_verwenden"], ensure_ascii=False),
                 start["notizen"], row["id"]))
            geraeumt += 1
        if geraeumt:
            conn.commit()
            logger.info(
                "Safety-Net #1147: %d unveraenderte LinkedIn-Vorgabe(n) mit "
                "fremden Suchbegriffen auf den neutralen Start gesetzt", geraeumt)
        return geraeumt

    def find_portal_search_profile(self, portal: str) -> dict | None:
        """Das Suchprofil eines Portals — oder None, OHNE eines anzulegen (#1049).

        `get_portal_search_profile` legt beim ersten Lesen ein Profil an
        (fuer LinkedIn mit Vorgaben). Fuer eine Anzeige oder einen Prompt
        waere das eine Nebenwirkung: wer nur nachsieht, ob es Suchbegriffe
        gibt, haette danach welche. "Kein Suchprofil" ist eine Auskunft
        und bleibt eine (#989).
        """
        portal = (portal or "").strip().lower()
        if not portal:
            return None
        pid = self.get_active_profile_id()
        row = self.connect().execute(
            "SELECT * FROM portal_search_profiles "
            "WHERE (profile_id=? OR profile_id IS NULL) AND portal=? LIMIT 1",
            (pid, portal)).fetchone()
        if not row:
            return None

        def _liste(spalte):
            try:
                return json.loads(row[spalte] or "[]")
            except Exception:
                return []

        return {
            "portal": row["portal"],
            "primaere_suchen": _liste("primaere_suchen_json"),
            "sekundaere_suchen": _liste("sekundaere_suchen_json"),
            "nicht_verwenden": _liste("nicht_verwenden_json"),
            "notizen": row["notizen"] or "",
        }

    def get_portal_search_profile(self, portal: str) -> dict:
        """Liefert das Such-Profil fuer ein Portal (LinkedIn/StepStone/XING).

        Wenn noch keins existiert: legt ein Profil ohne Suchbegriffe an. Fuer
        LinkedIn steht darin die allgemeine Erfahrung aus #564 als Notiz;
        Fachbegriffe stehen NICHT darin (#1147) — die kommen aus den
        Suchkriterien oder vom Menschen selbst.
        """
        portal = (portal or "").strip().lower()
        if not portal:
            return {}
        pid = self.get_active_profile_id()
        conn = self.connect()
        row = conn.execute(
            "SELECT * FROM portal_search_profiles "
            "WHERE (profile_id=? OR profile_id IS NULL) AND portal=? LIMIT 1",
            (pid, portal)
        ).fetchone()
        if not row:
            # Default-Profil anlegen
            now = _now()
            if portal == "linkedin":
                payload = self._LINKEDIN_START
            else:
                payload = {
                    "primaere_suchen": [],
                    "sekundaere_suchen": [],
                    "nicht_verwenden": [],
                    "notizen": "",
                }
            conn.execute(
                "INSERT INTO portal_search_profiles "
                "(profile_id, portal, primaere_suchen_json, "
                " sekundaere_suchen_json, nicht_verwenden_json, "
                " notizen, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    pid, portal,
                    json.dumps(payload.get("primaere_suchen", []),
                               ensure_ascii=False),
                    json.dumps(payload.get("sekundaere_suchen", []),
                               ensure_ascii=False),
                    json.dumps(payload.get("nicht_verwenden", []),
                               ensure_ascii=False),
                    payload.get("notizen", ""),
                    now, now,
                )
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM portal_search_profiles "
                "WHERE (profile_id=? OR profile_id IS NULL) AND portal=? "
                "LIMIT 1",
                (pid, portal)
            ).fetchone()

        try:
            primaere = json.loads(row["primaere_suchen_json"] or "[]")
        except Exception:
            primaere = []
        try:
            sekundaere = json.loads(row["sekundaere_suchen_json"] or "[]")
        except Exception:
            sekundaere = []
        try:
            nicht = json.loads(row["nicht_verwenden_json"] or "[]")
        except Exception:
            nicht = []
        return {
            "id": row["id"],
            "portal": row["portal"],
            "primaere_suchen": primaere,
            "sekundaere_suchen": sekundaere,
            "nicht_verwenden": nicht,
            "notizen": row["notizen"] or "",
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def update_portal_search_profile(self, portal: str, *,
                                      primaere_suchen: Optional[list] = None,
                                      sekundaere_suchen: Optional[list] = None,
                                      nicht_verwenden: Optional[list] = None,
                                      notizen: Optional[str] = None) -> dict:
        """Aktualisiert ein Such-Profil. Nur die uebergebenen Felder werden
        ueberschrieben. None heisst „nicht aendern"."""
        portal = (portal or "").strip().lower()
        if not portal:
            raise ValueError("portal darf nicht leer sein")
        # Stellt sicher dass das Profil existiert
        self.get_portal_search_profile(portal)
        pid = self.get_active_profile_id()
        conn = self.connect()
        sets = []
        vals: list = []
        if primaere_suchen is not None:
            sets.append("primaere_suchen_json=?")
            vals.append(json.dumps(primaere_suchen, ensure_ascii=False))
        if sekundaere_suchen is not None:
            sets.append("sekundaere_suchen_json=?")
            vals.append(json.dumps(sekundaere_suchen, ensure_ascii=False))
        if nicht_verwenden is not None:
            sets.append("nicht_verwenden_json=?")
            vals.append(json.dumps(nicht_verwenden, ensure_ascii=False))
        if notizen is not None:
            sets.append("notizen=?")
            vals.append(notizen)
        if not sets:
            return self.get_portal_search_profile(portal)
        sets.append("updated_at=?")
        vals.append(_now())
        vals.extend([pid, portal])
        conn.execute(
            f"UPDATE portal_search_profiles SET {', '.join(sets)} "
            "WHERE (profile_id=? OR profile_id IS NULL) AND portal=?",
            vals
        )
        conn.commit()
        return self.get_portal_search_profile(portal)

    def list_portal_search_profiles(self) -> list:
        pid = self.get_active_profile_id()
        conn = self.connect()
        rows = conn.execute(
            "SELECT portal, updated_at FROM portal_search_profiles "
            "WHERE profile_id=? OR profile_id IS NULL ORDER BY portal",
            (pid,)
        ).fetchall()
        return [
            {"portal": r["portal"], "updated_at": r["updated_at"]}
            for r in rows
        ]

    # === v1.7.0-beta.37 (#599): Elwosa-Helpers ===

    # v1.7.23 (#924): Wie viele Stunden dieselbe Linie gesperrt ist.
    ELWOSA_WIEDERHOLUNGSSPERRE_STUNDEN = 24

    def add_elwosa_message(self, content: str, trigger_kind: str = "",
                            trigger_ref: str = "", cluster: str = "",
                            link_url: str = "", link_label: str = "",
                            erlaube_wiederholung: bool = False) -> int:
        """Schreibt eine Elwosa-Nachricht in den Stream des aktiven Profils.

        v1.7.12 (#823, F37): `link_url`/`link_label` — Inhaltskanaele wie
        Changelog oder Betriebslage sind nur etwas wert, wenn man von der
        Linie aus weiterlesen kann. Externe URLs oder pbp://-Deeplinks;
        das aeltere [link:...]-Markup im Text (#611) bleibt gueltig.

        v1.7.23 (#924): WIEDERHOLUNGSSPERRE an dieser Stelle, nicht in
        den Aufrufern. `pick_line` hatte die Sperre seit #822 korrekt,
        aber mehrere Pfade schreiben direkt — Wiki-Hints, der
        Claude-Schreibzugriff, Provider-Linien. Belegt: dieselbe
        Ambiente-Linie stand dreimal wortgleich untereinander (3:07,
        4:07, 5:07 Uhr), waehrend der Frontend-Heartbeat stuendlich
        feuerte.

        Das ist dasselbe Muster wie bei `dismiss_job` (#913): eine Regel,
        die fuer ALLE Pfade gelten soll, gehoert an das Nadeloehr, durch
        das alle Schreibzugriffe laufen — nicht in jeden Aufrufer.
        Bewusst wird 0 zurueckgegeben statt einer Ausnahme: eine
        unterdrueckte Wiederholung ist kein Fehler, sondern der Normalfall.
        """
        pid = self.get_active_profile_id()
        conn = self.connect()
        if not erlaube_wiederholung and (content or "").strip():
            from datetime import timedelta as _td
            cutoff = (datetime.now(timezone.utc) - _td(
                hours=self.ELWOSA_WIEDERHOLUNGSSPERRE_STUNDEN)).isoformat()
            schon_da = conn.execute(
                "SELECT 1 FROM elwosa_messages "
                "WHERE (profile_id=? OR profile_id IS NULL) "
                "AND content=? AND created_at >= ? LIMIT 1",
                (pid, content, cutoff)).fetchone()
            if schon_da:
                logger.debug(
                    "Elwosa: Wiederholung unterdrueckt (%s): %.60s",
                    trigger_kind or "?", content)
                return 0
        cur = conn.execute(
            "INSERT INTO elwosa_messages "
            "(profile_id, content, trigger_kind, trigger_ref, cluster, "
            " link_url, link_label, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (pid, content, trigger_kind, trigger_ref, cluster,
             link_url or "", link_label or "", _now())
        )
        conn.commit()
        return cur.lastrowid or 0

    def get_elwosa_messages(self, limit: int = 20,
                             since_iso: Optional[str] = None) -> list:
        pid = self.get_active_profile_id()
        conn = self.connect()
        if since_iso:
            rows = conn.execute(
                "SELECT * FROM elwosa_messages "
                "WHERE (profile_id=? OR profile_id IS NULL) "
                "AND created_at > ? "
                "AND is_dismissed=0 "
                "ORDER BY created_at DESC LIMIT ?",
                (pid, since_iso, int(limit))
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM elwosa_messages "
                "WHERE (profile_id=? OR profile_id IS NULL) "
                "AND is_dismissed=0 "
                "ORDER BY created_at DESC LIMIT ?",
                (pid, int(limit))
            ).fetchall()
        return [dict(r) for r in rows]

    def count_elwosa_messages_today(self) -> int:
        from datetime import datetime
        today = datetime.now().date().isoformat()
        pid = self.get_active_profile_id()
        conn = self.connect()
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM elwosa_messages "
            "WHERE (profile_id=? OR profile_id IS NULL) "
            "AND date(created_at) = date(?)",
            (pid, today)
        ).fetchone()
        return row["n"] if row else 0

    def count_elwosa_messages_in_window(self, kind: str,
                                          window_seconds: int) -> int:
        """Anzahl Nachrichten einer Trigger-Klasse im Zeitfenster (Spam-Schutz)."""
        from datetime import datetime, timedelta
        cutoff = (datetime.now() - timedelta(seconds=window_seconds)).isoformat()
        pid = self.get_active_profile_id()
        conn = self.connect()
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM elwosa_messages "
            "WHERE (profile_id=? OR profile_id IS NULL) "
            "AND trigger_kind=? AND created_at >= ?",
            (pid, kind, cutoff)
        ).fetchone()
        return row["n"] if row else 0

    def get_last_elwosa_message_at(self) -> Optional[str]:
        pid = self.get_active_profile_id()
        conn = self.connect()
        row = conn.execute(
            "SELECT MAX(created_at) AS last FROM elwosa_messages "
            "WHERE (profile_id=? OR profile_id IS NULL)",
            (pid,)
        ).fetchone()
        return row["last"] if row and row["last"] else None

    def mark_elwosa_messages_read(self) -> int:
        pid = self.get_active_profile_id()
        conn = self.connect()
        now = _now()
        cur = conn.execute(
            "UPDATE elwosa_messages SET read_at=? "
            "WHERE (profile_id=? OR profile_id IS NULL) AND read_at IS NULL",
            (now, pid)
        )
        conn.commit()
        return cur.rowcount

    def dismiss_elwosa_message(self, message_id: int) -> bool:
        conn = self.connect()
        cur = conn.execute(
            "UPDATE elwosa_messages SET is_dismissed=1 WHERE id=?",
            (int(message_id),)
        )
        conn.commit()
        return cur.rowcount > 0

    def add_elwosa_pending_line(self, cluster: str, trigger_kind: str,
                                  content: str) -> int:
        pid = self.get_active_profile_id()
        conn = self.connect()
        cur = conn.execute(
            "INSERT INTO elwosa_pending_lines "
            "(profile_id, cluster, trigger_kind, content, suggested_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (pid, cluster, trigger_kind, content, _now())
        )
        conn.commit()
        return cur.lastrowid or 0

    def get_elwosa_pending_lines(self) -> list:
        pid = self.get_active_profile_id()
        conn = self.connect()
        rows = conn.execute(
            "SELECT * FROM elwosa_pending_lines "
            "WHERE (profile_id=? OR profile_id IS NULL) "
            "AND approved_at IS NULL AND rejected_at IS NULL "
            "ORDER BY suggested_at DESC",
            (pid,)
        ).fetchall()
        return [dict(r) for r in rows]

    def approve_elwosa_pending_line(self, line_id: int) -> bool:
        conn = self.connect()
        cur = conn.execute(
            "UPDATE elwosa_pending_lines SET approved_at=? WHERE id=?",
            (_now(), int(line_id))
        )
        conn.commit()
        return cur.rowcount > 0

    def reject_elwosa_pending_line(self, line_id: int) -> bool:
        conn = self.connect()
        cur = conn.execute(
            "UPDATE elwosa_pending_lines SET rejected_at=? WHERE id=?",
            (_now(), int(line_id))
        )
        conn.commit()
        return cur.rowcount > 0

    def get_elwosa_settings(self) -> dict:
        return {
            "enabled": bool(self.get_profile_setting("elwosa_enabled", True)),
            "frequency": str(self.get_profile_setting(
                "elwosa_frequency", "standard"
            ) or "standard"),
            "tonfall_modus": str(self.get_profile_setting(
                "elwosa_tonfall_modus", "standard"
            ) or "standard"),
            "triggers_disabled": json.loads(
                self.get_profile_setting("elwosa_triggers_disabled",
                                         "[]") or "[]"
            ),
            "paused_until": self.get_profile_setting(
                "elwosa_paused_until", ""
            ) or "",
            # v1.7.0-beta.38 (#601): Power-User-Optionen
            "cooldown_seconds": int(self.get_profile_setting(
                "elwosa_cooldown_seconds", 90
            ) or 90),
            "comment_user_actions": bool(self.get_profile_setting(
                "elwosa_comment_user_actions", False
            )),
            # v1.7.12 (#822, F36): Sperrfristen + Ambiente-Kontingent.
            # Dieselbe Linie fruehestens nach 24 h (Minimum 12 — darunter
            # wird beim Lesen hochgesetzt), derselbe trigger_kind nach 12 h.
            # Diese Sperren gelten IMMER, auch bei frequency='unbegrenzt' —
            # unbegrenzt heisst "viele Linien", nie "dieselbe Linie oefter".
            "sperrfrist_stunden": max(12, int(self.get_profile_setting(
                "elwosa_sperrfrist_stunden", 24
            ) or 24)),
            "kind_sperre_stunden": int(self.get_profile_setting(
                "elwosa_kind_sperre_stunden", 12
            ) or 12),
            # Ambiente (Welt + Idle) zusammen: max. N pro Tag. Ereignis-
            # Trigger sind davon unberuehrt.
            "ambiente_pro_tag": int(self.get_profile_setting(
                "elwosa_ambiente_pro_tag", 1
            ) or 1),
            # Ruhezeit "HH-HH" lokal: Ambiente ohne Praesenz unterdrueckt.
            "ruhezeit": str(self.get_profile_setting(
                "elwosa_ruhezeit", "22-07"
            ) or "22-07"),
        }

    def set_elwosa_settings(self, **fields) -> dict:
        valid_freq = {"ruhig", "standard", "aktiv", "unbegrenzt"}
        valid_modus = {"standard", "sachlich", "humorvoll", "minimal", "aus"}
        if "enabled" in fields and fields["enabled"] is not None:
            self.set_profile_setting("elwosa_enabled", bool(fields["enabled"]))
        if "frequency" in fields and fields["frequency"]:
            if fields["frequency"] not in valid_freq:
                raise ValueError(
                    f"frequency muss eines von {sorted(valid_freq)} sein"
                )
            self.set_profile_setting("elwosa_frequency", fields["frequency"])
        if "tonfall_modus" in fields and fields["tonfall_modus"]:
            if fields["tonfall_modus"] not in valid_modus:
                raise ValueError(
                    f"tonfall_modus muss eines von {sorted(valid_modus)} sein"
                )
            self.set_profile_setting(
                "elwosa_tonfall_modus", fields["tonfall_modus"]
            )
        if "triggers_disabled" in fields and fields["triggers_disabled"] is not None:
            self.set_profile_setting(
                "elwosa_triggers_disabled",
                json.dumps(fields["triggers_disabled"], ensure_ascii=False)
            )
        if "paused_until" in fields and fields["paused_until"] is not None:
            self.set_profile_setting(
                "elwosa_paused_until", fields["paused_until"] or ""
            )
        # v1.7.0-beta.38 (#601): Power-User-Optionen
        if "cooldown_seconds" in fields and fields["cooldown_seconds"] is not None:
            try:
                cd = int(fields["cooldown_seconds"])
            except (TypeError, ValueError):
                raise ValueError("cooldown_seconds muss eine Zahl sein")
            if cd < 10 or cd > 3600:
                raise ValueError("cooldown_seconds muss zwischen 10 und 3600 liegen")
            self.set_profile_setting("elwosa_cooldown_seconds", cd)
        if "comment_user_actions" in fields and fields["comment_user_actions"] is not None:
            self.set_profile_setting(
                "elwosa_comment_user_actions",
                bool(fields["comment_user_actions"])
            )
        return self.get_elwosa_settings()

    def count_llm_corrections(self, since_iso: Optional[str] = None) -> int:
        """Zaehlt Events vom Typ 'llm_correction' (User hat eine LLM-Entscheidung
        ueberstimmt — das ist Trainingsmaterial fuer adaptive Prompts)."""
        pid = self.get_active_profile_id()
        conn = self.connect()
        if since_iso:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM user_activity_events "
                "WHERE event_type='llm_correction' AND timestamp >= ? "
                "AND (profile_id=? OR profile_id IS NULL)",
                (since_iso, pid)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM user_activity_events "
                "WHERE event_type='llm_correction' "
                "AND (profile_id=? OR profile_id IS NULL)",
                (pid,)
            ).fetchone()
        return row["n"] if row else 0

    def get_pbp_first_active_at(self) -> Optional[str]:
        """Liefert das Datum, ab dem PBP aktiv genutzt wurde (#beta.22).

        Logik:
        1. Wenn `pbp_first_active_at` als Setting gesetzt ist (User-Override) → das.
        2. Sonst: kleinstes `event_date` der `application_events`. Jede
           Bewerbungs-Aktion in PBP erzeugt ein Event, daher ist das ein
           verlaesslicher Marker fuer den Zeitpunkt der ersten echten Nutzung.
        3. Wenn weder Setting noch Events: None (PBP noch nicht aktiv genutzt).

        Rueckgabe: ISO-Datum (YYYY-MM-DD) oder None.
        """
        override = self.get_setting("pbp_first_active_at", None)
        if override:
            return str(override)[:10]
        try:
            conn = self.connect()
            row = conn.execute(
                "SELECT MIN(event_date) AS first_event FROM application_events"
            ).fetchone()
            first = row["first_event"] if row else None
            return first[:10] if first else None
        except Exception:
            return None

    def set_pbp_first_active_at(self, iso_date: Optional[str]):
        """Setzt PBP-Start-Datum als User-Override. None = Auto-Detect aus DB."""
        if iso_date is None or iso_date == "":
            # Setting entfernen damit Auto-Detect wieder greift
            conn = self.connect()
            conn.execute("DELETE FROM settings WHERE key='pbp_first_active_at'")
            conn.commit()
            return
        self.set_setting("pbp_first_active_at", str(iso_date)[:10])

    def get_profile_setting(self, key: str, default=None):
        """Get a setting scoped to the active profile.

        Stored in settings as '{profile_id}:{key}'.  Falls back to *default*
        when no entry exists for the current profile (even if a global entry
        with the bare *key* exists from a previous schema).
        """
        pid = self.get_active_profile_id()
        if not pid:
            return self.get_setting(key, default)
        return self.get_setting(f"{pid}:{key}", default)

    def set_profile_setting(self, key: str, value):
        """Store a setting scoped to the active profile."""
        pid = self.get_active_profile_id() or ""
        self.set_setting(f"{pid}:{key}" if pid else key, value)

    # === Scoring Config (#169) ===

    def get_scoring_config(self, dimension: str = None) -> list:
        """Get scoring configuration entries, optionally filtered by dimension."""
        pid = self.get_active_profile_id() or ""
        conn = self.connect()
        if dimension:
            rows = conn.execute(
                "SELECT * FROM scoring_config WHERE (profile_id=? OR profile_id='') "
                # v1.7.17 (#917/B): Seed-Zeile zuerst, Profil-Zeile
                # zuletzt — der Consumer arbeitet last-wins.
                "AND dimension=? ORDER BY sub_key, "
                "CASE WHEN profile_id='' THEN 0 ELSE 1 END",
                (pid, dimension)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM scoring_config WHERE profile_id=? OR profile_id='' "
                # v1.7.17 (#917/B): Profil-Zeile zuletzt — last wins.
                "ORDER BY dimension, sub_key, "
                "CASE WHEN profile_id='' THEN 0 ELSE 1 END",
                (pid,)
            ).fetchall()
        return [dict(r) for r in rows]

    # v1.7.113 (#1053): die Regler bestimmen jede Sortierentscheidung und
    # waren der einzige Bereich ohne Spur. Ein Eintrag `schwellenwert/
    # schwellenwert` stand mit 35 im Bestand, und niemand konnte sagen,
    # wer ihn wann und warum gesetzt hatte. Blacklist (#828),
    # Ablehnungsgruende und Aussortierungen (#1010) haben das laengst.
    #
    # Deshalb gehen ALLE Aenderungen durch `_scoring_schreiben`: das
    # Werkzeug, der Lerneffekt und das Zuruecksetzen. Drei Schreiber mit
    # eigenem SQL waeren drei Stellen, an denen die Spur fehlen kann —
    # ein Guard-Test verbietet es ausserhalb dieser Datei.

    def _scoring_verlauf(self, conn, pid, dimension, sub_key, alt,
                         wert_neu, ignore_neu, herkunft, begruendung, am):
        conn.execute(
            "INSERT INTO scoring_config_verlauf (profile_id, dimension, "
            "sub_key, wert_vorher, wert_neu, ignore_vorher, ignore_neu, "
            "herkunft, begruendung, am) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (pid, dimension, sub_key,
             alt["value"] if alt is not None else None, wert_neu,
             alt["ignore_flag"] if alt is not None else None,
             None if ignore_neu is None else (1 if ignore_neu else 0),
             herkunft, (begruendung or "").strip()[:500] or None, am))

    def _scoring_schreiben(self, dimension: str, sub_key: str, value: float,
                           ignore_flag: bool, herkunft: str,
                           begruendung: str = "", set_by_user: bool = True):
        """Das Nadeloehr fuer jede Aenderung an einem Scoring-Regler (#1053).

        v1.7.17 (#917/A): echtes UPSERT — beide Varianten des Schluessels
        (Seed mit profile_id='' und Profilzeile) werden ersetzt, sonst
        entsteht eine Dublette neben einer unerreichbaren Altzeile.

        Neu: der Anlagezeitpunkt bleibt beim Aendern erhalten, der
        Vorgaengerwert steht in der Zeile, und jede Aenderung landet mit
        Herkunft ('ich', 'automatik', 'bereinigung') im Verlauf. Bleibt der
        Wert gleich, bleiben auch Vorgaengerwert und Begruendung stehen —
        ein erneutes Setzen desselben Werts ist keine Geschichte.
        """
        pid = self.get_active_profile_id() or ""
        conn = self.connect()
        alt = conn.execute(
            "SELECT value, ignore_flag, created_at, wert_vorher, begruendung "
            "FROM scoring_config WHERE dimension=? AND sub_key=? "
            "AND (profile_id=? OR profile_id='') "
            "ORDER BY CASE WHEN profile_id=? THEN 0 ELSE 1 END LIMIT 1",
            (dimension, sub_key, pid, pid)).fetchone()
        jetzt = _now()
        geaendert = alt is None or (
            float(alt["value"] or 0) != float(value or 0)
            or bool(alt["ignore_flag"]) != bool(ignore_flag))
        if alt is None:
            wert_vorher = None
        elif geaendert:
            wert_vorher = alt["value"]
        else:
            wert_vorher = alt["wert_vorher"]
        grund = (begruendung or "").strip()[:500] or (
            alt["begruendung"] if alt is not None else None)
        conn.execute(
            "DELETE FROM scoring_config WHERE dimension=? AND sub_key=? "
            "AND (profile_id=? OR profile_id='')",
            (dimension, sub_key, pid))
        conn.execute(
            "INSERT INTO scoring_config (profile_id, dimension, sub_key, "
            "value, ignore_flag, set_by_user, created_at, updated_at, "
            "wert_vorher, begruendung) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (pid, dimension, sub_key, value, 1 if ignore_flag else 0,
             1 if set_by_user else 0,
             (alt["created_at"] if alt is not None and alt["created_at"]
              else jetzt),
             jetzt, wert_vorher, grund))
        if geaendert:
            self._scoring_verlauf(conn, pid, dimension, sub_key, alt, value,
                                  ignore_flag, herkunft, begruendung, jetzt)
        conn.commit()

    def set_scoring_config(self, dimension: str, sub_key: str,
                           value: float = 0, ignore_flag: bool = False,
                           begruendung: str = ""):
        """Setzt einen Regler von Hand — geprueft, mit Spur.

        v1.7.113 (#1053): das Vokabular wird HIER geprueft, nicht nur im
        Werkzeug. Seit v1.7.36 (#988) wies `scoring_konfigurieren` einen
        unbekannten Schluessel ab; jeder andere Aufrufer haette ihn
        weiterhin angelegt. Ein wirkungsloser Regler ist teurer als eine
        Fehlermeldung, weil man ihm glaubt.

        Raises:
            ValueError: bei einem Schluessel, den niemand liest.
        """
        from .services.scoring_vokabular import pruefe
        absage = pruefe(dimension, sub_key)
        if absage:
            raise ValueError(absage)
        self._scoring_schreiben(dimension, sub_key, value, ignore_flag,
                                "ich", begruendung, set_by_user=True)

    def lerne_scoring_regler(self, dimension: str, sub_key: str,
                             value: float, anlass: str = ""):
        """Der Lerneffekt (#908) — ueber dasselbe Nadeloehr, als Automatik.

        `set_by_user` bleibt 0: eine gelernte Zeile darf der Lerneffekt
        spaeter weiter vertiefen, eine von Hand gesetzte nie (#917).
        """
        self._scoring_schreiben(dimension, sub_key, value, False,
                                "automatik", anlass, set_by_user=False)

    def delete_scoring_config(self, dimension: str, sub_key: str,
                              begruendung: str = "",
                              herkunft: str = "ich") -> int:
        """v1.7.17 (#917): Eintrag entfernen — faellt auf den Default
        zurueck. Der einzige Weg, ein von _auto_adjust_scoring gesetztes
        ignore_flag wieder loszuwerden. Seit v1.7.113 mit Verlaufseintrag."""
        pid = self.get_active_profile_id() or ""
        conn = self.connect()
        alt = conn.execute(
            "SELECT value, ignore_flag FROM scoring_config "
            "WHERE dimension=? AND sub_key=? AND (profile_id=? OR profile_id='') "
            "ORDER BY CASE WHEN profile_id=? THEN 0 ELSE 1 END LIMIT 1",
            (dimension, sub_key, pid, pid)).fetchone()
        cur = conn.execute(
            "DELETE FROM scoring_config WHERE dimension=? AND sub_key=? "
            "AND (profile_id=? OR profile_id='')",
            (dimension, sub_key, pid))
        if cur.rowcount:
            self._scoring_verlauf(conn, pid, dimension, sub_key, alt, None,
                                  None, herkunft, begruendung, _now())
        conn.commit()
        return cur.rowcount

    def reset_scoring_config(self, begruendung: str = "") -> int:
        """Alle Regler des Profils entfernen — jede Zeile mit Spur."""
        pid = self.get_active_profile_id() or ""
        conn = self.connect()
        jetzt = _now()
        for zeile in conn.execute(
                "SELECT dimension, sub_key, value, ignore_flag "
                "FROM scoring_config WHERE profile_id=?", (pid,)).fetchall():
            self._scoring_verlauf(
                conn, pid, zeile["dimension"], zeile["sub_key"], zeile, None,
                None, "ich", begruendung or "Alle Regler zurückgesetzt", jetzt)
        cur = conn.execute("DELETE FROM scoring_config WHERE profile_id=?",
                           (pid,))
        conn.commit()
        return cur.rowcount

    def get_scoring_verlauf(self, dimension: str | None = None,
                            limit: int = 20) -> list[dict]:
        """Die letzten Aenderungen an den Reglern, juengste zuerst."""
        pid = self.get_active_profile_id() or ""
        conn = self.connect()
        sql = ("SELECT dimension, sub_key, wert_vorher, wert_neu, "
               "ignore_vorher, ignore_neu, herkunft, begruendung, am "
               "FROM scoring_config_verlauf WHERE (profile_id=? OR profile_id='')")
        werte: list = [pid]
        if dimension:
            sql += " AND dimension=?"
            werte.append(dimension)
        sql += " ORDER BY am DESC, id DESC LIMIT ?"
        werte.append(max(1, int(limit)))
        return [dict(r) for r in conn.execute(sql, werte).fetchall()]

    def get_scoring_threshold(self) -> float:
        """Die Schwelle, ab der die LISTE ausblendet.

        v1.7.124 (#1063): steht eine Stufe, gewinnt sie. Eine feste Zahl
        bedeutet nach jeder Aenderung an Gewichten oder Listen etwas
        anderes; eine Stufe bleibt dieselbe und rechnet neu.
        """
        try:
            from .services import schwellen_stufen as _st
            if _st.gewaehlte_stufe(self, _st.LISTE) != _st.VORGABE:
                return _st.wert_fuer(self, _st.LISTE)
        except Exception as exc:  # pragma: no cover
            logger.debug("Stufen-Schwelle (#1063) nicht lesbar: %s", exc)
        pid = self.get_active_profile_id() or ""
        conn = self.connect()
        row = conn.execute(
            "SELECT value FROM scoring_config "
            "WHERE (profile_id=? OR profile_id='') "
            "AND dimension='schwellenwert' AND sub_key='auto_ignore' "
            "ORDER BY profile_id DESC LIMIT 1",
            (pid,)
        ).fetchone()
        return float(row["value"]) if row else 0

    # === User Preferences (PBP v0.10.0) ===

    def get_user_preference(self, key: str, default=None):
        """Get a user preference value."""
        conn = self.connect()
        cur = conn.execute("SELECT value FROM user_preferences WHERE key=?", (key,))
        row = cur.fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except (json.JSONDecodeError, TypeError):
            return row["value"]

    def set_user_preference(self, key: str, value):
        """Set a user preference value."""
        conn = self.connect()
        conn.execute("""
            INSERT OR REPLACE INTO user_preferences (key, value, updated_at)
            VALUES (?, ?, ?)
        """, (key, json.dumps(value, ensure_ascii=False), _now()))
        conn.commit()

    # === Rejection Analysis (PBP v0.9.0) ===

    def _mit_scoring_reglern(self, jobs: list, sortieren: bool = True) -> list:
        """Wendet die Scoring-Regler an, wie es die Stellenliste tut (#944).

        Ohne diesen Schritt weichen Bericht und Liste fuer dieselbe
        Stelle voneinander ab. Ignorierte Stellen fallen hier bewusst
        NICHT weg: der Bericht soll zeigen, was gesichtet wurde.

        v1.7.62 (#1008 Befund 2): jetzt auch der REST-Weg `GET
        /api/jobs`, der den Stellen-Tab speist. Der gab bis hierher den
        ROHEN gespeicherten Wert aus, waehrend MCP-Liste und Bericht den
        angepassten nannten — derselbe Feldname `score` mit
        verschiedenen Bedeutungen je nach Aufrufweg, und ausgerechnet
        die Oberflaeche war der Ausreisser. Genau das hat der Melder als
        "vier verschiedene Score-Werte fuer dieselbe Stelle" gesehen.

        `sortieren=False` fuer Aufrufer, die ihre eigene Reihenfolge
        haben — die Datenguete-Ordnung aus #989 darf nicht still durch
        eine reine Score-Sortierung ersetzt werden.
        """
        try:
            from .services.scoring_service import apply_scoring_adjustments
        except Exception:
            return jobs
        # v1.7.147 (#1143): die beworbenen Stellen EINMAL lesen, nicht je
        # Stelle (11,6 s bei 1.200 Stellen und 100 Bewerbungen).
        try:
            beworbene = self.get_applied_job_hashes()
        except Exception:
            beworbene = None
        for j in jobs:
            try:
                ergebnis = apply_scoring_adjustments(
                    j, j.get("score", 0), self, beworbene=beworbene)
                j["score"] = ergebnis.get("final_score", j.get("score", 0))
                # v1.7.127 (#1082): der Wert, gegen den die Schwelle und
                # der Fachdaumen vergleichen — ohne Entfernung, Remote
                # und Gehalt. Und ob die Stelle unter der Schwelle liegt:
                # der Stellen-Tab blendet sie danach sichtbar aus.
                j["fach_score"] = ergebnis.get("fach_score", j["score"])
                j["unter_schwelle"] = bool(ergebnis.get("unter_schwelle"))
            except Exception:
                continue
        # C96 (#1087 C1): `punkte` fuer jede Anzeige — dieselbe Zahl an
        # allen Orten (services/punkte.py).
        try:
            from .services import punkte as _punkte
            _punkte.anreichern(self, jobs)
        except Exception:  # pragma: no cover
            pass
        if sortieren:
            jobs.sort(key=lambda x: -(x.get("score") or 0))
        return jobs

    def get_rejection_patterns(self, app_ids=None) -> dict:
        """Analyze rejection patterns across all applications.

        `app_ids` (#1337): nur diese Bewerbungen, fuer den Zeitraum-Bericht.
        """
        conn = self.connect()
        pid = self.get_active_profile_id()
        apps = conn.execute("""
            SELECT a.*, ae.notes as event_notes, ae.event_date
            FROM applications a
            LEFT JOIN application_events ae ON a.id = ae.application_id AND ae.status = 'abgelehnt'
            WHERE a.status = 'abgelehnt'
              AND (? IS NULL OR a.profile_id=? OR a.profile_id IS NULL)
            ORDER BY a.updated_at DESC
        """, (pid, pid)).fetchall()
        if not apps:
            return {"anzahl": 0, "muster": [], "nachricht": "Keine Ablehnungen vorhanden."}

        # v1.7.23 (#944): Der LEFT JOIN auf application_events liefert je
        # 'abgelehnt'-Ereignis eine Zeile. Bewerbungen mit mehreren
        # solchen Ereignissen wurden deshalb mehrfach gezaehlt — daher
        # nannte derselbe Bericht 60 (Statusverteilung) und 64
        # (Fliesstext) fuer dieselbe Groesse. Ein Behoerdendokument darf
        # das nicht.
        gesehen: set = set()
        rejections = []
        for a in apps:
            row = dict(a)
            if row.get("id") in gesehen:
                continue
            gesehen.add(row.get("id"))
            if app_ids is not None and row.get("id") not in app_ids:
                continue
            rejections.append(row)
        if not rejections:
            return {"anzahl": 0, "muster": [], "nachricht": "Keine Ablehnungen vorhanden."}

        # Group by company
        by_company = {}
        for r in rejections:
            co = r.get("company", "Unbekannt")
            by_company.setdefault(co, []).append(r)

        # v1.7.23 (#944): Gruende auf das gepflegte Vokabular normalisieren
        # statt auf Freitext. Vorher erschien derselbe Grund doppelt (mit
        # und ohne Schlusspunkt), Einzelfall-Freitexte wurden zu
        # Kategorien, und ueber den event_notes-Rueckfall landete sogar
        # "Bewerbung erstellt" als Ablehnungsgrund in der Tabelle — das
        # ist ein Ereignistyp, kein Grund.
        from .services.ablehnungsgruende import normalisiere_dismiss_wert
        from .services.statistik_erweitert import sicherheitsgrad

        reasons: dict = {}
        vermutungen = 0
        for r in rejections:
            roh = (r.get("rejection_reason") or "").strip()
            if not roh:
                reasons["Kein Grund angegeben"] = (
                    reasons.get("Kein Grund angegeben", 0) + 1)
                continue
            # Vermutungen und eigene Zuschreibungen sind KEINE vom
            # Arbeitgeber genannten Gruende (#943, Befund 5). In einem
            # Dokument fuer die Vermittlung kann eine unbelegte
            # Selbstzuschreibung Schaden anrichten.
            if sicherheitsgrad(r) != "belegt":
                vermutungen += 1
                continue
            # normalisiere_dismiss_wert liefert (speicherwert, freitexte);
            # der Speicherwert kann eine JSON-Liste sein (Mehrfachauswahl).
            speicherwert, _freitexte = normalisiere_dismiss_wert(roh)
            labels = []
            if speicherwert:
                try:
                    import json as _json
                    geparst = _json.loads(speicherwert)
                    labels = [str(x) for x in geparst] if isinstance(
                        geparst, list) else [str(speicherwert)]
                except (ValueError, TypeError):
                    labels = [str(speicherwert)]
            if not labels:
                # Kein Whitelist-Treffer: Freitext bleibt sichtbar, aber
                # ohne Zeichensetzung, damit derselbe Grund nicht zweimal
                # als Kategorie erscheint.
                labels = [roh.rstrip(" .;,").strip()]
            for label in labels:
                if not label:
                    continue
                reasons[label] = reasons.get(label, 0) + 1

        return {
            "anzahl": len(rejections),
            "nach_firma": {k: len(v) for k, v in by_company.items()},
            "nach_grund": dict(sorted(reasons.items(), key=lambda x: -x[1])),
            "nicht_belegte_gruende": vermutungen,
            "ablehnungen": [{
                "firma": r.get("company"),
                "stelle": r.get("title"),
                "beworben_am": r.get("applied_at"),
                "grund": r.get("rejection_reason") or r.get("event_notes") or "",
            } for r in rejections[:20]],
        }

    def get_next_steps(self) -> list:
        """Get personalized next steps based on profile completeness and activity.

        Returns list of dicts with keys:
          aktion, beschreibung, prioritaet (hoch/mittel/info),
          prompt (optional), action_type (dashboard/prompt),
          action_target (JS function for dashboard), action_label (button text)
        """
        steps = []
        profile = self.get_profile()
        conn = self.connect()
        profile_id = self.get_active_profile_id()

        if not profile:
            steps.append({"aktion": "Profil erstellen", "prioritaet": "hoch",
                          "beschreibung": "Erstelle dein Bewerberprofil — per Gespräch, Dokument-Upload oder manuell.",
                          "action_type": "dashboard", "action_target": "wizardDocUpload()",
                          "action_label": "Lebenslauf hochladen",
                          "prompt": "/ersterfassung"})
            return steps

        # Check completeness — profile building
        if not profile.get("summary"):
            steps.append({"aktion": "Zusammenfassung ergänzen", "prioritaet": "hoch",
                          "beschreibung": "Dein Profil braucht eine Zusammenfassung für Anschreiben und CV.",
                          "action_type": "dashboard", "action_target": "showProfileForm()",
                          "action_label": "Profil bearbeiten", "prompt": "/profil_überprüfen"})
        if not profile.get("positions"):
            steps.append({"aktion": "Berufserfahrung hinzufügen", "prioritaet": "hoch",
                          "beschreibung": "Berufserfahrung ist für Bewerbungen essentiell.",
                          "action_type": "dashboard", "action_target": "showPage('profil'); setTimeout(showPositionForm, 200)",
                          "action_label": "+ Position", "prompt": "/ersterfassung"})
        if not profile.get("skills"):
            steps.append({"aktion": "Skills hinzufügen", "prioritaet": "mittel",
                          "beschreibung": "Skills helfen beim Job-Matching und Fit-Score.",
                          "action_type": "dashboard", "action_target": "showPage('profil'); setTimeout(showSkillForm, 200)",
                          "action_label": "+ Skill"})
        if not profile.get("education"):
            steps.append({"aktion": "Ausbildung ergänzen", "prioritaet": "mittel",
                          "beschreibung": "Für ein vollständiges Bewerberprofil.",
                          "action_type": "dashboard", "action_target": "showPage('profil'); setTimeout(showEducationForm, 200)",
                          "action_label": "+ Ausbildung"})

        # Check documents for extraction.
        # v1.7.0-beta.64 (#640): basis_analysiert ist ein ZWISCHEN-Status
        # (nur Regex-Basics gelaufen, KI-Tiefenanalyse fehlt noch) — muss
        # genauso als "zu analysieren" gelten wie nicht_extrahiert. Vorher
        # wurde nur nicht_extrahiert gezaehlt, sodass basis_analysiert-Docs
        # als "fertig" galten und nie tief analysiert wurden.
        docs = profile.get("documents", [])
        unextracted = [d for d in docs
                       if d.get("extraction_status") in ("nicht_extrahiert", "basis_analysiert", "", None)
                       and d.get("extracted_text")]
        if unextracted:
            steps.append({"aktion": f"{len(unextracted)} Dokument(e) analysieren",
                          "prioritaet": "hoch",
                          "beschreibung": "Hochgeladene Dokumente warten auf die KI-Tiefenanalyse — Claude kann die Daten extrahieren.",
                          "action_type": "prompt", "prompt": "/dokumente_verarbeiten"})
        elif not docs:
            # No documents at all — suggest upload
            steps.append({"aktion": "Dokumente hochladen", "prioritaet": "mittel",
                          "beschreibung": "Lade Lebenslauf oder Zeugnisse hoch für automatische Profil-Erweiterung.",
                          "action_type": "dashboard", "action_target": "wizardDocUpload()",
                          "action_label": "Dokument hochladen"})

        # Check follow-ups
        due_followups = conn.execute("""
            SELECT COUNT(*)
            FROM follow_ups f
            JOIN applications a ON a.id = f.application_id
            WHERE f.status = 'geplant'
              -- 'localtime': scheduled_date ist ein LOKALES Datum
              -- (die Aufrufer rechnen mit datetime.now()), waehrend
              -- SQLites date('now') UTC liefert. In Sommerzeit lagen
              -- dazwischen zwei Stunden: zwischen 00:00 und 02:00
              -- meldete PBP 'keine faelligen Nachfassungen', obwohl
              -- eine fuer heute anstand. Die Schwester-Pruefung in
              -- get_statistics rechnet bereits lokal.
              AND f.scheduled_date <= date('now', 'localtime')
              AND (? IS NULL OR a.profile_id=? OR a.profile_id IS NULL)
        """, (profile_id, profile_id)).fetchone()[0]
        if due_followups:
            steps.append({"aktion": f"{due_followups} faellige(s) Follow-up(s)",
                          "prioritaet": "hoch",
                          "beschreibung": "Nachfass-Aktionen sind fällig — nicht vergessen!",
                          "action_type": "dashboard",
                          "action_target": "showPage('bewerbungen')",
                          "action_label": "Bewerbungen ansehen"})

        # Check sources
        try:
            # #1039: eine Auswahl aus lauter defekten Quellen ist keine.
            from .services.search_service import aktive_quellen
            active_sources = aktive_quellen(self) or []
        except Exception:
            active_sources = self.get_profile_setting("active_sources", [])
        if not active_sources:
            steps.append({"aktion": "Jobquellen aktivieren", "prioritaet": "hoch",
                          "beschreibung": "Ohne aktive Quellen kann keine Jobsuche gestartet werden.",
                          "action_type": "dashboard",
                          "action_target": "showPage('einstellungen')",
                          "action_label": "Einstellungen"})

        # Check job search recency
        last_search = self.get_profile_setting("last_search_at")
        if last_search:
            try:
                from datetime import datetime
                days = (datetime.now() - datetime.fromisoformat(last_search)).days
                if days >= 7:
                    steps.append({"aktion": "Neue Jobsuche starten",
                                  "prioritaet": "hoch" if days > 14 else "mittel",
                                  "beschreibung": f"Letzte Suche war vor {days} Tagen. Neue Stellen warten!",
                                  "action_type": "prompt", "prompt": "/jobsuche_workflow"})
            except (ValueError, TypeError):
                pass

        # Check active jobs without applications
        where_profile = "AND (profile_id = ? OR profile_id IS NULL)" if profile_id else ""
        params_profile = (profile_id,) if profile_id else ()
        active_jobs = conn.execute(
            f"SELECT COUNT(*) FROM jobs WHERE is_active=1 {where_profile}",
            params_profile
        ).fetchone()[0]
        high_score_jobs = conn.execute(
            f"SELECT COUNT(*) FROM jobs WHERE is_active=1 AND score >= 8 {where_profile}",
            params_profile
        ).fetchone()[0]
        apps_count = conn.execute(
            f"SELECT COUNT(*) FROM applications {('WHERE (profile_id = ? OR profile_id IS NULL)' if profile_id else '')}",
            params_profile
        ).fetchone()[0]

        if high_score_jobs > 0 and apps_count == 0:
            steps.append({"aktion": "Erste Bewerbung schreiben", "prioritaet": "hoch",
                          "beschreibung": f"{high_score_jobs} gut passende Stelle(n) warten auf deine Bewerbung!",
                          "action_type": "dashboard",
                          "action_target": "showPage('stellen')",
                          "action_label": "Stellen ansehen"})
        elif active_jobs == 0 and not last_search and active_sources:
            steps.append({"aktion": "Erste Jobsuche starten", "prioritaet": "mittel",
                          "beschreibung": "Quellen sind aktiv — starte jetzt deine erste Suche.",
                          "action_type": "prompt", "prompt": "/jobsuche_workflow"})

        # Check rejections — suggest pattern analysis
        rejections = conn.execute(
            f"SELECT COUNT(*) FROM applications WHERE status='abgelehnt' {where_profile}",
            params_profile
        ).fetchone()[0]
        if rejections >= 3:
            steps.append({"aktion": "Ablehnungen analysieren", "prioritaet": "mittel",
                          "beschreibung": f"{rejections} Absagen erhalten — analysiere die Muster für bessere Chancen.",
                          "action_type": "prompt", "prompt": "/profil_analyse"})

        # Suggest interview prep when interviews scheduled
        interviews = conn.execute(
            f"SELECT COUNT(*) FROM applications WHERE status IN ('interview','zweitgespraech','interview_abgeschlossen') {where_profile}",
            params_profile
        ).fetchone()[0]
        if interviews > 0:
            steps.append({"aktion": "Interview vorbereiten", "prioritaet": "hoch",
                          "beschreibung": f"{interviews} Interview(s) stehen an — bereite dich vor!",
                          "action_type": "prompt", "prompt": "/interview_vorbereitung"})

        if not steps:
            steps.append({"aktion": "Alles auf dem neuesten Stand", "prioritaet": "info",
                          "beschreibung": "Weiter so! Prüfe regelmässig deine Bewerbungen und starte neue Suchen.",
                          "prompt": ""})
        return steps

    # === Extraction History (PBP v0.8.0) ===

    def add_extraction_history(self, data: dict) -> str:
        """Record an extraction operation."""
        conn = self.connect()
        eid = _gen_id()
        conn.execute("""
            INSERT INTO extraction_history (id, document_id, profile_id, extraction_type,
                extracted_fields, conflicts, applied_fields, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            eid, data["document_id"], data["profile_id"],
            data.get("extraction_type", "auto"),
            json.dumps(data.get("extracted_fields", {}), ensure_ascii=False),
            json.dumps(data.get("conflicts", []), ensure_ascii=False),
            json.dumps(data.get("applied_fields", {}), ensure_ascii=False),
            data.get("status", "ausstehend"), _now()
        ))
        conn.commit()
        return eid

    def update_extraction_history(self, extraction_id: str, status: str,
                                   applied_fields: dict = None):
        """Update extraction status and applied fields."""
        conn = self.connect()
        if applied_fields:
            conn.execute("""
                UPDATE extraction_history SET status=?, applied_fields=?, completed_at=?
                WHERE id=?
            """, (status, json.dumps(applied_fields, ensure_ascii=False),
                  _now(), extraction_id))
        else:
            conn.execute(
                "UPDATE extraction_history SET status=?, completed_at=? WHERE id=?",
                (status, _now(), extraction_id)
            )
        conn.commit()

    def get_extraction_history(self, profile_id: str = None,
                                document_id: str = None) -> list:
        """Get extraction history for a profile or document."""
        conn = self.connect()
        query = "SELECT * FROM extraction_history"
        params = []
        conditions = []
        if profile_id:
            conditions.append("profile_id=?")
            params.append(profile_id)
        if document_id:
            conditions.append("document_id=?")
            params.append(document_id)
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        query += " ORDER BY created_at DESC"
        return [dict(r) for r in conn.execute(query, params).fetchall()]

    def update_document_extraction_status(self, doc_id: str, status: str):
        """Update extraction status of a document."""
        conn = self.connect()
        conn.execute(
            "UPDATE documents SET extraction_status=?, last_extraction_at=? WHERE id=?",
            (status, _now(), doc_id)
        )
        conn.commit()

    # === Dokument-Lifecycle (v44, #657, E16) ===

    _LIFECYCLE_VALUES = ("aktiv", "archiviert", "veraltet")

    def update_document_lifecycle(
        self, doc_id: str, lifecycle: str, profile_id: str | None = None
    ) -> bool:
        """Setzt den Lifecycle-Status eines Dokuments (#657 E16).

        DB-only. Physische Dateien bleiben unberuehrt. Reversibel —
        ein archiviertes Doku kann jederzeit zurueck auf aktiv.

        Returns True wenn Aenderung durchgekommen ist (rowcount > 0).
        """
        if lifecycle not in self._LIFECYCLE_VALUES:
            raise ValueError(
                f"Ungültiger lifecycle-Wert '{lifecycle}'. "
                f"Erlaubt: {self._LIFECYCLE_VALUES}"
            )
        conn = self.connect()
        query = "UPDATE documents SET lifecycle=? WHERE id=?"
        params: list = [lifecycle, doc_id]
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            params.append(profile_id)
        cur = conn.execute(query, params)
        conn.commit()
        return cur.rowcount > 0

    def get_documents_linked_to_application(self, application_id) -> list[str]:
        """Liefert Doku-IDs, die mit dieser Bewerbung verknuepft sind (#657 E16).

        Verwendung: Auto-Veralten beim Bewerbungs-Statuswechsel
        (abgelehnt/abgelaufen/zurueckgezogen).

        Schema-Hinweis: `documents.linked_application_id` ist ein einzelnes
        Feld (1:1) — ein Doku kann schemamaessig nur mit max EINER Bewerbung
        verknuepft sein. "Exklusiv" ist daher automatisch erfuellt; der Auto-
        Veralten-Hook kann die Treffer direkt auf `veraltet` setzen, ohne
        Junction-Cross-Check.

        Cast-sicher: linked_application_id ist INTEGER, applications.id ist
        TEXT (Altlast). CAST(... AS TEXT) auf beiden Seiten.
        """
        if application_id is None or application_id == "":
            return []
        conn = self.connect()
        rows = conn.execute(
            "SELECT id FROM documents "
            "WHERE CAST(linked_application_id AS TEXT) = CAST(? AS TEXT)",
            (application_id,)
        ).fetchall()
        return [r["id"] for r in rows]

    # === Profile Export/Import (PBP v0.8.0) ===

    def export_profile_json(self, profile_id: str = None) -> Optional[dict]:
        """Export a complete profile as JSON for backup."""
        if not profile_id:
            profile_id = self.get_active_profile_id()
        if not profile_id:
            return None

        conn = self.connect()
        row = conn.execute("SELECT * FROM profile WHERE id=?", (profile_id,)).fetchone()
        if not row:
            return None

        profile = dict(row)
        profile["preferences"] = json.loads(profile.get("preferences") or "{}")
        profile["erfassung_fortschritt"] = json.loads(
            profile.get("erfassung_fortschritt") or "{}")
        profile["positions"] = self._get_positions(profile_id)
        profile["education"] = self._get_education(profile_id)
        profile["skills"] = self._get_skills(profile_id)
        # Documents: metadata only (no extracted_text to keep file small)
        docs = self._get_documents(profile_id)
        for d in docs:
            d.pop("extracted_text", None)
        profile["documents"] = docs

        profile["_export_meta"] = {
            "version": "0.8.0",
            "schema_version": SCHEMA_VERSION,
            "exported_at": _now(),
            "export_type": "full_profile_backup",
        }
        return profile

    def import_profile_json(self, data: dict) -> str:
        """Import a profile from JSON backup. Creates a new profile."""
        # Validate required fields
        required = ["name"]
        for field in required:
            if not data.get(field):
                raise ValueError(f"Pflichtfeld fehlt im Import: {field}")
        # Validate nested data types
        for key in ["positions", "education", "skills", "documents"]:
            val = data.get(key)
            if val is not None and not isinstance(val, list):
                raise ValueError(f"Ungültiges Format für '{key}': Liste erwartet")
        if data.get("preferences") is not None and not isinstance(data.get("preferences"), (dict, str)):
            raise ValueError("Ungültiges Format für 'preferences': Dict erwartet")
        # Ensure preferences is a dict (could be JSON string from export)
        if isinstance(data.get("preferences"), str):
            data["preferences"] = json.loads(data["preferences"])

        # Strip export metadata and nested data
        data.pop("_export_meta", None)
        positions = data.pop("positions", [])
        education = data.pop("education", [])
        skills = data.pop("skills", [])
        documents = data.pop("documents", [])

        # Strip internal IDs (will be regenerated)
        data.pop("id", None)
        data.pop("created_at", None)
        data.pop("updated_at", None)
        data.pop("is_active", None)

        # Deactivate all existing profiles so save_profile creates new one
        conn = self.connect()
        conn.execute("UPDATE profile SET is_active=0")
        conn.commit()

        # v1.7.118 (#1055): Gehalt und Saetze gehoeren in die
        # Suchkriterien. Ein Export von vor v1.7.118 traegt sie in den
        # Praeferenzen; sie dort wieder abzulegen hiesse, die Doppelung
        # mit dem Import zurueckzuholen. Der Import legt ein NEUES
        # Profil an, dessen Kriterien leer sind — die Angabe geht also
        # nicht verloren, sie kommt an ihrem Ort an.
        _import_prefs = data.get("preferences") or {}

        # Save new profile (no active profile → creates new)
        pid = self.save_profile(data)

        if _import_prefs:
            try:
                from .services import praeferenzen_quelle as _pq
                _rest, _in_kriterien = _pq.nach_suchkriterien(self, _import_prefs)
                if _in_kriterien:
                    data["preferences"] = _rest
                    self.save_profile({**data, "preferences": _rest})
                    logger.info("Import (#1055): %d Gehaltsangabe(n) in die "
                                "Suchkriterien uebernommen", len(_in_kriterien))
            except Exception as e:
                logger.debug("Import-Umleitung uebersprungen (#1055): %s", e)

        # Import positions with projects
        for pos in positions:
            projects = pos.pop("projects", [])
            pos.pop("id", None)
            pos.pop("created_at", None)
            pos["profile_id"] = pid
            pos_id = self.add_position(pos)
            for proj in projects:
                proj.pop("id", None)
                self.add_project(pos_id, proj)

        # Import education
        for edu in education:
            edu.pop("id", None)
            edu["profile_id"] = pid
            self.add_education(edu)

        # Import skills
        for skill in skills:
            skill.pop("id", None)
            skill["profile_id"] = pid
            # #1379: eine PBP-Sicherung bringt ihren Stand mit; eine aeltere ohne
            # das Feld ist Altbestand (NULL), kein frischer Import.
            skill.setdefault("eingeschaetzt", None)
            self.add_skill(skill)

        # Import document metadata. #1099: der Pfad aus der Exportdatei
        # zeigt auf die Datei eines ANDEREN Profils (oder eines anderen
        # Rechners). Uebernommen, haetten zwei Eintraege eine Datei geteilt,
        # und Loeschen im einen Profil haette sie dem anderen genommen.
        # Liegt die Datei vor, bekommt das neue Profil eine eigene Kopie;
        # sonst bleibt der Eintrag ohne Datei (Text und Metadaten bleiben).
        import shutil
        from .services import dateiablage
        ziel_ordner = get_data_dir() / "dokumente" / str(pid)
        for doc in documents:
            doc.pop("id", None)
            doc["profile_id"] = pid
            doc.pop("extraction_status", None)
            doc.pop("last_extraction_at", None)
            quelle = doc.get("filepath") or ""
            doc["filepath"] = ""
            if quelle and Path(quelle).is_file():
                try:
                    ziel_ordner.mkdir(parents=True, exist_ok=True)
                    ziel = dateiablage.eindeutiges_ziel(
                        ziel_ordner, Path(quelle).name)
                    shutil.copy2(quelle, ziel)
                    doc["filepath"] = str(ziel)
                except Exception as exc:
                    logger.warning(
                        "Profil-Import: Datei %s nicht kopiert (%s) — "
                        "Eintrag ohne Datei", quelle, exc)
            elif quelle:
                logger.info("Profil-Import: Datei fehlt, Eintrag ohne Datei: %s",
                            quelle)
            self.add_document(doc)

        return pid

    # === E-Mail Integration ===

    def add_email(self, data: dict) -> str:
        """Store a parsed email in the database."""
        conn = self.connect()
        eid = _gen_id()
        pid = self.get_active_profile_id()
        conn.execute(
            """INSERT INTO application_emails
               (id, application_id, profile_id, filename, filepath, subject, sender,
                recipients, sent_date, direction, body_text, body_html,
                detected_status, detected_status_confidence, match_confidence,
                attachments_json, meeting_extracted, is_processed, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                eid,
                data.get("application_id"),
                pid,
                data.get("filename", ""),
                data.get("filepath", ""),
                data.get("subject", ""),
                data.get("sender", ""),
                data.get("recipients", ""),
                data.get("sent_date"),
                data.get("direction", "eingang"),
                data.get("body_text", ""),
                data.get("body_html", ""),
                data.get("detected_status"),
                data.get("detected_status_confidence", 0.0),
                data.get("match_confidence", 0.0),
                json.dumps(data.get("attachments_meta", []), ensure_ascii=False),
                1 if data.get("meeting_extracted") else 0,
                1 if data.get("is_processed") else 0,
                _now(),
            ),
        )
        conn.commit()
        # #1123: eine zugeordnete Mail ist Kontakt — gemessen am Datum der
        # Mail, nicht am Import: eine alte Mail beantwortet keine Nachfrage,
        # die danach geplant wurde.
        if data.get("application_id"):
            try:
                from .services import nachfass_abgleich
                nachfass_abgleich.kontakt_gemeldet(
                    self, data["application_id"], "E-Mail zugeordnet",
                    wann=data.get("sent_date"))
            except Exception as _exc:  # noqa: BLE001
                logger.debug("Nachfrage bei Mail (#1123): %s", _exc)
        return eid

    def find_recent_duplicate_email(
        self,
        sender: str,
        subject: str,
        sent_date: Optional[str],
        window_minutes: int = 5,
    ) -> Optional[dict]:
        """Finde eine bereits importierte Mail mit gleichem sender/subject/sent_date
        die innerhalb der letzten ``window_minutes`` Minuten angelegt wurde.

        Schuetzt vor dem Drag-and-Drop-Zweit-Import aus Thunderbird, wenn der Import-
        Toast fuer den User nicht schnell genug erscheint und er die Mail erneut
        hineinzieht (#476). Identisches sent_date verhindert False-Positives bei
        Mails mit identischem Betreff von demselben Absender an unterschiedlichen
        Tagen.
        """
        conn = self.connect()
        pid = self.get_active_profile_id()
        row = conn.execute(
            """SELECT id, subject, sender, sent_date, created_at
               FROM application_emails
               WHERE (profile_id=? OR profile_id IS NULL)
                 AND sender=? AND subject=?
                 AND (sent_date IS ? OR sent_date=?)
                 AND created_at >= datetime('now', ?)
               ORDER BY created_at DESC
               LIMIT 1""",
            (pid, sender, subject, sent_date, sent_date, f"-{int(window_minutes)} minutes"),
        ).fetchone()
        return dict(row) if row else None

    def get_email(self, email_id: str, profile_id: str = None) -> Optional[dict]:
        """Get a single email by ID."""
        conn = self.connect()
        query = "SELECT * FROM application_emails WHERE id=?"
        params: list[str] = [email_id]
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            params.append(profile_id)
        row = conn.execute(query, params).fetchone()
        if not row:
            return None
        d = dict(row)
        d["attachments_meta"] = json.loads(d.get("attachments_json") or "[]")
        return d

    def get_emails_for_application(self, application_id: str, profile_id: str = None) -> list:
        """List all emails linked to an application."""
        conn = self.connect()
        query = "SELECT * FROM application_emails WHERE application_id=?"
        params: list[str] = [application_id]
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            params.append(profile_id)
        query += " ORDER BY sent_date DESC"
        rows = conn.execute(query, params).fetchall()
        result = []
        for row in rows:
            d = dict(row)
            d["attachments_meta"] = json.loads(d.get("attachments_json") or "[]")
            # Don't send full body in list view
            d.pop("body_html", None)
            result.append(d)
        return result

    def get_unmatched_emails(self) -> list:
        """Get emails not yet linked to an application."""
        conn = self.connect()
        pid = self.get_active_profile_id()
        rows = conn.execute(
            """SELECT * FROM application_emails
               WHERE application_id IS NULL AND (profile_id=? OR profile_id IS NULL)
               ORDER BY created_at DESC""",
            (pid,),
        ).fetchall()
        return [dict(r) for r in rows]

    def update_email(self, email_id: str, data: dict, profile_id: str = None) -> bool:
        """Update email fields (e.g., assign to application)."""
        conn = self.connect()
        allowed = {"application_id", "is_processed", "detected_status",
                    "detected_status_confidence", "match_confidence",
                    "meeting_extracted"}
        sets = []
        vals = []
        for k, v in data.items():
            if k in allowed:
                sets.append(f"{k}=?")
                vals.append(v)
        if not sets:
            return False
        query = f"UPDATE application_emails SET {', '.join(sets)} WHERE id=?"
        vals.append(email_id)
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            vals.append(profile_id)
        cur = conn.execute(query, vals)
        conn.commit()
        return cur.rowcount > 0

    def delete_email(self, email_id: str, profile_id: str = None) -> bool:
        """Delete an email record."""
        conn = self.connect()
        query = "DELETE FROM application_emails WHERE id=?"
        params: list[str] = [email_id]
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            params.append(profile_id)
        cur = conn.execute(query, params)
        conn.commit()
        return cur.rowcount > 0

    def get_all_emails(self) -> list:
        """Get all emails for the active profile."""
        conn = self.connect()
        pid = self.get_active_profile_id()
        rows = conn.execute(
            """SELECT id, application_id, filename, subject, sender, recipients,
                      sent_date, direction, detected_status, detected_status_confidence,
                      match_confidence, is_processed, created_at
               FROM application_emails
               WHERE profile_id=? OR profile_id IS NULL
               ORDER BY sent_date DESC""",
            (pid,),
        ).fetchall()
        return [dict(r) for r in rows]

    # === Meetings ===

    def add_meeting(self, data: dict) -> str:
        """Store a meeting/appointment.

        #1102: die Zeit wird hier in eine Form gebracht — jeder Weg (MCP,
        Dashboard, Mail-Import) kommt hier vorbei. Unlesbares wirft
        ValueError mit den erlaubten Formen.
        """
        from .services import termin_zeit
        data = dict(data)
        data["meeting_date"] = termin_zeit.normalisieren(data.get("meeting_date"))
        if data.get("meeting_end"):
            data["meeting_end"] = termin_zeit.normalisieren(data["meeting_end"])
            # v1.7.146 (#1140): ein Ende vor dem Beginn (das Formular schrieb
            # es bis v1.7.145 in UTC) wird aus Beginn + Dauer gerechnet.
            data["meeting_end"], _ = termin_zeit.ende_korrigieren(
                data["meeting_date"], data["meeting_end"],
                data.get("duration_minutes"))
        conn = self.connect()
        mid = _gen_id()
        pid = self.get_active_profile_id()
        conn.execute(
            """INSERT INTO application_meetings
               (id, application_id, email_id, profile_id, title, meeting_date,
                meeting_end, location, meeting_url, meeting_type, platform,
                ics_data, notes, status, is_private, duration_minutes,
                category_id, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                mid,
                data.get("application_id"),
                data.get("email_id"),
                pid,
                data.get("title", "Termin"),
                data["meeting_date"],
                data.get("meeting_end"),
                data.get("location", ""),
                data.get("meeting_url"),
                data.get("meeting_type", "interview"),
                data.get("platform"),
                data.get("ics_data"),
                data.get("notes"),
                data.get("status", "geplant"),
                1 if data.get("is_private") else 0,
                data.get("duration_minutes"),
                data.get("category_id"),
                _now(),
            ),
        )
        conn.commit()
        # #1123: ein vereinbarter Termin ist Kontakt — die Routine-Nachfrage
        # erledigt sich. Ein abgesagter Termin ist keiner.
        if data.get("application_id") and (data.get("status") or "geplant") != "abgesagt":
            try:
                from .services import nachfass_abgleich
                nachfass_abgleich.kontakt_gemeldet(
                    self, data["application_id"], "Termin vereinbart")
            except Exception as _exc:  # noqa: BLE001
                logger.debug("Nachfrage bei Termin (#1123): %s", _exc)
        return mid

    def get_upcoming_meetings(self, days: int = 30) -> list:
        """Get upcoming meetings for the active profile within N days."""
        conn = self.connect()
        pid = self.get_active_profile_id()
        # #1102: Termine stehen als Ortszeit mit `T` (termin_zeit); der
        # Vergleich nimmt dieselbe Form. Ein ganztaegiger Termin von heute
        # ist noch kommend, auch wenn "jetzt" als Text groesser ist.
        from .services import termin_zeit
        now = termin_zeit.jetzt_lokal()
        heute = now[:10]
        cutoff = termin_zeit._format(
            (datetime.now() + timedelta(days=days)).replace(microsecond=0))
        rows = conn.execute(
            """SELECT m.*, a.title as app_title, a.company as app_company
               FROM application_meetings m
               LEFT JOIN applications a ON m.application_id = a.id
               WHERE m.status != 'abgesagt'
                 AND (m.meeting_date >= ?
                      OR (LENGTH(m.meeting_date) = 10 AND m.meeting_date >= ?))
                 AND m.meeting_date <= ?
                 AND (m.profile_id=? OR m.profile_id IS NULL)
               ORDER BY m.meeting_date ASC""",
            (now, heute, cutoff, pid),
        ).fetchall()
        return [dict(r) for r in rows]

    def termine_normalisieren(self) -> dict:
        """Bestand in die gemeinsame Form bringen (#1102). Idempotent;
        Unlesbares bleibt stehen und wird genannt."""
        from .services import termin_zeit
        conn = self.connect()
        geaendert, unlesbar, ende_korrigiert = 0, [], 0
        for r in conn.execute(
                "SELECT id, meeting_date, meeting_end, duration_minutes "
                "FROM application_meetings").fetchall():
            satz = {}
            for feld in ("meeting_date", "meeting_end"):
                if not r[feld]:
                    continue
                try:
                    neu = termin_zeit.normalisieren(r[feld])
                except ValueError:
                    unlesbar.append(r["id"])
                    continue
                if neu != r[feld]:
                    satz[feld] = neu
            # v1.7.146 (#1140): ein Ende vor dem Beginn (bis v1.7.145 schrieb
            # das Formular es in UTC) wird aus Beginn + Dauer gerechnet; ohne
            # Dauer bleibt es leer. Deterministisch und idempotent.
            beginn = satz.get("meeting_date", r["meeting_date"])
            ende = satz.get("meeting_end", r["meeting_end"])
            if beginn and ende:
                neues_ende, korrigiert = termin_zeit.ende_korrigieren(
                    beginn, ende, r["duration_minutes"])
                if korrigiert:
                    satz["meeting_end"] = neues_ende
                    ende_korrigiert += 1
            if satz:
                setz = ", ".join(f"{k}=?" for k in satz)
                conn.execute(f"UPDATE application_meetings SET {setz} WHERE id=?",
                             (*satz.values(), r["id"]))
                geaendert += 1
        conn.commit()
        if unlesbar:
            logger.warning("Termine mit unlesbarer Zeit (#1102): %s", unlesbar)
        if ende_korrigiert:
            logger.info("Terminende korrigiert (#1140): %d Termin(e)", ende_korrigiert)
        return {"geaendert": geaendert, "unlesbar": unlesbar,
                "ende_korrigiert": ende_korrigiert}

    def get_meetings_for_application(self, application_id: str, profile_id: str = None) -> list:
        """Get all meetings for a specific application."""
        conn = self.connect()
        query = "SELECT * FROM application_meetings WHERE application_id=?"
        params: list[str] = [application_id]
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            params.append(profile_id)
        query += " ORDER BY meeting_date ASC"
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]

    def update_meeting(self, meeting_id: str, data: dict, profile_id: str = None) -> bool:
        """Update meeting fields."""
        conn = self.connect()
        allowed = {"title", "meeting_date", "meeting_end", "location",
                    "meeting_url", "meeting_type", "platform", "notes", "status",
                    "is_private", "duration_minutes", "category_id", "application_id"}
        # #1102: dieselbe Form wie beim Anlegen.
        from .services import termin_zeit
        data = dict(data)
        if "meeting_date" in data:
            data["meeting_date"] = termin_zeit.normalisieren(data["meeting_date"])
        if data.get("meeting_end"):
            data["meeting_end"] = termin_zeit.normalisieren(data["meeting_end"])
        # v1.7.146 (#1140): Beginn, Ende und Dauer gelten als Einheit. Wer den
        # Beginn verschiebt oder ein Ende aus UTC schickt, bekommt ein Ende
        # nach dem Beginn (aus der Dauer gerechnet), nie eines davor.
        if any(k in data for k in ("meeting_date", "meeting_end", "duration_minutes")):
            alt = conn.execute(
                "SELECT meeting_date, meeting_end, duration_minutes "
                "FROM application_meetings WHERE id=?", (meeting_id,)).fetchone()
            if alt:
                beginn = data.get("meeting_date", alt["meeting_date"])
                ende = data["meeting_end"] if "meeting_end" in data else alt["meeting_end"]
                dauer = (data["duration_minutes"] if "duration_minutes" in data
                         else alt["duration_minutes"])
                if beginn and ende:
                    neues_ende, korrigiert = termin_zeit.ende_korrigieren(beginn, ende, dauer)
                    if korrigiert:
                        data["meeting_end"] = neues_ende
        sets = []
        vals = []
        for k, v in data.items():
            if k in allowed:
                sets.append(f"{k}=?")
                vals.append(v)
        if not sets:
            return False
        query = f"UPDATE application_meetings SET {', '.join(sets)} WHERE id=?"
        vals.append(meeting_id)
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            vals.append(profile_id)
        cur = conn.execute(query, vals)
        conn.commit()
        return cur.rowcount > 0

    def delete_meeting(self, meeting_id: str, profile_id: str = None) -> bool:
        """Loescht einen Termin samt Kontakt-Verknuepfungen (#1100); eine
        Interview-Reflexion bleibt und verliert nur den Terminbezug."""
        conn = self.connect()
        query = "SELECT 1 FROM application_meetings WHERE id=?"
        params: list[str] = [meeting_id]
        if profile_id is not None:
            query += " AND (profile_id=? OR profile_id IS NULL)"
            params.append(profile_id)
        if not conn.execute(query, params).fetchone():
            return False
        from .services import abhaengige_zeilen
        abhaengige_zeilen.mit_bezuegen_loeschen(
            self, "application_meetings", meeting_id, dry_run=False)
        return True

    # === Meeting Categories (#417) ===

    def get_meeting_categories(self, profile_id: str = None) -> list:
        """Get all meeting categories for a profile, including system categories."""
        conn = self.connect()
        pid = profile_id or self.get_active_profile_id()
        rows = conn.execute(
            """SELECT * FROM meeting_categories
               WHERE profile_id=? OR profile_id IS NULL
               ORDER BY is_system DESC, name ASC""",
            (pid,),
        ).fetchall()
        return [dict(r) for r in rows]

    def ensure_system_categories(self, profile_id: str = None) -> None:
        """Create default system categories if they don't exist for a profile."""
        conn = self.connect()
        pid = profile_id or self.get_active_profile_id()
        if not pid:
            return
        existing = conn.execute(
            "SELECT name FROM meeting_categories WHERE profile_id=? AND is_system=1",
            (pid,),
        ).fetchall()
        existing_names = {r["name"] for r in existing}
        defaults = [
            ("Bewerbung", "#0ea5e9", 1),
            ("Interview", "#f59e0b", 1),
            ("Privat", "#6b7280", 0),
        ]
        for name, color, show_stats in defaults:
            if name not in existing_names:
                conn.execute(
                    """INSERT INTO meeting_categories
                       (id, profile_id, name, color, show_in_stats, is_system, created_at)
                       VALUES (?, ?, ?, ?, ?, 1, ?)""",
                    (_gen_id(), pid, name, color, show_stats, _now()),
                )
        conn.commit()

    def add_meeting_category(self, data: dict) -> str:
        """Create a custom meeting category."""
        conn = self.connect()
        cid = _gen_id()
        pid = self.get_active_profile_id()
        conn.execute(
            """INSERT INTO meeting_categories
               (id, profile_id, name, color, show_in_stats, is_system, created_at)
               VALUES (?, ?, ?, ?, ?, 0, ?)""",
            (cid, pid, data["name"], data.get("color", "#3b82f6"),
             1 if data.get("show_in_stats", True) else 0, _now()),
        )
        conn.commit()
        return cid

    def update_meeting_category(self, category_id: str, data: dict) -> bool:
        """Update a custom meeting category (not system categories)."""
        conn = self.connect()
        pid = self.get_active_profile_id()
        sets, vals = [], []
        for k in ("name", "color", "show_in_stats"):
            if k in data:
                sets.append(f"{k}=?")
                vals.append(data[k])
        if not sets:
            return False
        vals.extend([category_id, pid])
        cur = conn.execute(
            f"UPDATE meeting_categories SET {', '.join(sets)} WHERE id=? AND profile_id=?",
            vals,
        )
        conn.commit()
        return cur.rowcount > 0

    def delete_meeting_category(self, category_id: str, reassign_to: str = None) -> bool:
        """Delete a custom category. Optionally reassign meetings to another category."""
        conn = self.connect()
        pid = self.get_active_profile_id()
        # Prevent deleting system categories
        row = conn.execute(
            "SELECT is_system FROM meeting_categories WHERE id=? AND profile_id=?",
            (category_id, pid),
        ).fetchone()
        if not row or row["is_system"]:
            return False
        if reassign_to:
            conn.execute(
                "UPDATE application_meetings SET category_id=? WHERE category_id=? AND profile_id=?",
                (reassign_to, category_id, pid),
            )
        else:
            conn.execute(
                "UPDATE application_meetings SET category_id=NULL WHERE category_id=? AND profile_id=?",
                (category_id, pid),
            )
        conn.execute(
            "DELETE FROM meeting_categories WHERE id=? AND profile_id=? AND is_system=0",
            (category_id, pid),
        )
        conn.commit()
        return True

    # === Interview-Reflexion (#464, v1.7.0-beta.49) ============

    def add_interview_reflection(self, application_id: str, data: dict,
                                 meeting_id: str = "") -> int:
        """v1.7.12 (#824, D31): legt IMMER eine neue Reflexion an.

        Die alte 1:1-Bindung sass nur in der Upsert-Logik, nicht im
        Schema — bei zweistufigen Verfahren ueberschrieb die Nachbereitung
        des Zweitgespraechs die des ersten. Jetzt gehoert zu jedem
        Gespraech eine eigene Reflexion; `meeting_id` ordnet sie optional
        dem konkreten Termin zu.
        """
        conn = self.connect()
        pid = self.get_active_profile_id()
        cur = conn.execute(
            "INSERT INTO interview_reflections "
            "(application_id, profile_id, meeting_id, was_lief_gut, "
            " was_lief_schlecht, was_war_ueberraschend, gefuehl, next_steps, "
            " wiederverwendbare_antwort, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (application_id, pid, meeting_id or "",
             data.get("was_lief_gut") or "",
             data.get("was_lief_schlecht") or "",
             data.get("was_war_ueberraschend") or "",
             data.get("gefuehl"),
             data.get("next_steps") or "",
             data.get("wiederverwendbare_antwort") or "",
             _now()))
        conn.commit()
        return cur.lastrowid

    def update_interview_reflection(self, reflexion_id: int,
                                    data: dict) -> Optional[dict]:
        """v1.7.12 (#824): aendert eine bestehende Reflexion feldweise."""
        conn = self.connect()
        pid = self.get_active_profile_id()
        row = conn.execute(
            "SELECT * FROM interview_reflections WHERE id=? "
            "AND (profile_id=? OR profile_id IS NULL)",
            (reflexion_id, pid)).fetchone()
        if not row:
            return None
        fields = ("was_lief_gut", "was_lief_schlecht",
                  "was_war_ueberraschend", "gefuehl", "next_steps",
                  "wiederverwendbare_antwort", "meeting_id")
        sets, vals = [], []
        for f in fields:
            if f in data:
                sets.append(f"{f}=?")
                vals.append(data[f])
        if sets:
            sets.append("updated_at=?")
            vals.append(_now())
            vals.append(reflexion_id)
            conn.execute(
                f"UPDATE interview_reflections SET {','.join(sets)} "
                "WHERE id=?", vals)
            conn.commit()
        neu = conn.execute("SELECT * FROM interview_reflections WHERE id=?",
                           (reflexion_id,)).fetchone()
        return dict(neu) if neu else None

    def delete_interview_reflection(self, reflexion_id: int) -> bool:
        """v1.7.12 (#824): entfernt eine versehentlich angelegte Reflexion."""
        conn = self.connect()
        pid = self.get_active_profile_id()
        cur = conn.execute(
            "DELETE FROM interview_reflections WHERE id=? "
            "AND (profile_id=? OR profile_id IS NULL)",
            (reflexion_id, pid))
        conn.commit()
        return cur.rowcount > 0

    def get_interview_reflections(self, application_id: str) -> list:
        """v1.7.12 (#824): ALLE Reflexionen einer Bewerbung, neueste zuerst."""
        conn = self.connect()
        rows = conn.execute(
            "SELECT * FROM interview_reflections WHERE application_id=? "
            "ORDER BY created_at DESC", (application_id,)).fetchall()
        return [dict(r) for r in rows]

    def upsert_interview_reflection(self, application_id: str, data: dict) -> int:
        """Anlegen oder Aktualisieren der Reflexion fuer eine Bewerbung.

        HISTORISCH (bis v1.7.11): application_id als Quasi-Primary-Key —
        eine Reflexion pro Bewerbung, der zweite Aufruf ueberschrieb die
        erste. Seit v1.7.12 (#824) nutzen die Tools add/update mit echter
        reflexion_id; diese Funktion bleibt fuer Alt-Aufrufer erhalten.
        """
        conn = self.connect()
        pid = self.get_active_profile_id()
        now = _now()
        existing = conn.execute(
            "SELECT id FROM interview_reflections WHERE application_id=?",
            (application_id,)
        ).fetchone()
        fields = ("was_lief_gut", "was_lief_schlecht", "was_war_ueberraschend",
                   "gefuehl", "next_steps", "wiederverwendbare_antwort")
        if existing:
            sets = []
            vals = []
            for f in fields:
                if f in data:
                    sets.append(f"{f}=?")
                    vals.append(data[f])
            if not sets:
                return existing["id"]
            sets.append("updated_at=?")
            vals.append(now)
            vals.append(existing["id"])
            conn.execute(
                f"UPDATE interview_reflections SET {','.join(sets)} WHERE id=?",
                vals
            )
            conn.commit()
            return existing["id"]
        else:
            cur = conn.execute(
                "INSERT INTO interview_reflections "
                "(application_id, profile_id, was_lief_gut, was_lief_schlecht, "
                " was_war_ueberraschend, gefuehl, next_steps, "
                " wiederverwendbare_antwort, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (application_id, pid,
                 data.get("was_lief_gut") or "",
                 data.get("was_lief_schlecht") or "",
                 data.get("was_war_ueberraschend") or "",
                 data.get("gefuehl"),
                 data.get("next_steps") or "",
                 data.get("wiederverwendbare_antwort") or "",
                 now)
            )
            conn.commit()
            return cur.lastrowid

    def get_interview_reflection(self, application_id: str) -> Optional[dict]:
        conn = self.connect()
        row = conn.execute(
            "SELECT * FROM interview_reflections WHERE application_id=?",
            (application_id,)
        ).fetchone()
        return dict(row) if row else None

    # === Granulare KI-Feature-Steuerung (#425, v1.7.0-beta.56) =====

    KI_FEATURES = (
        "master",            # Master-Switch (False = alles aus)
        "jobsuche",          # Jobsuche via Claude (sonst nur Dashboard-Button)
        "dokumentenanalyse", # Profildaten aus Dokumenten extrahieren
        "stellenanalyse",    # Fit-Analyse, Skill-Gap, Score-Refinement
        "bewerbungserstellung",  # Anschreiben + angepasster CV via Claude
        "coaching",          # Interview-Sim, Gehaltsverhandlung
        "ersterfassung",     # Profil-Gespraech via Claude
        "guidance",          # Dashboard-Hinweise die auf Claude verweisen
    )

    def get_ki_features(self) -> dict:
        """Liefert dict mit allen 8 KI-Feature-Toggles. Default: alles True."""
        out = {}
        for f in self.KI_FEATURES:
            val = self.get_profile_setting(f"ki_{f}_enabled", "true")
            out[f] = str(val).lower() in ("true", "1", "yes")
        return out

    def set_ki_features(self, **fields) -> dict:
        """Aktualisiert KI-Feature-Toggles. Liefert aktuellen Stand."""
        for k, v in fields.items():
            if k not in self.KI_FEATURES:
                raise ValueError(f"Unbekanntes KI-Feature: {k}. "
                                 f"Erlaubt: {sorted(self.KI_FEATURES)}")
            self.set_profile_setting(f"ki_{k}_enabled",
                                       "true" if v else "false")
        return self.get_ki_features()

    def is_ki_feature_enabled(self, feature: str) -> bool:
        """Prueft ob ein konkretes Feature nutzbar ist (master AND specific)."""
        if feature not in self.KI_FEATURES:
            return True  # Unbekanntes Feature: nicht blocken
        cfg = self.get_ki_features()
        if not cfg.get("master", True):
            return False
        return cfg.get(feature, True)

    def list_interview_reflections(self, limit: int = 50) -> list:
        """Letzte Reflexionen fuer Lerneffekt-Auswertung."""
        conn = self.connect()
        pid = self.get_active_profile_id()
        rows = conn.execute(
            "SELECT r.*, a.company, a.title FROM interview_reflections r "
            "LEFT JOIN applications a ON a.id = r.application_id "
            "WHERE (r.profile_id=? OR r.profile_id IS NULL) "
            "ORDER BY r.updated_at DESC, r.created_at DESC LIMIT ?",
            (pid, limit)
        ).fetchall()
        return [dict(r) for r in rows]


def _safe_float(val, default=None):
    """Sanitize float values for JSON serialization (inf/nan -> default)."""
    import math
    if val is None:
        return default
    try:
        f = float(val)
        if math.isinf(f) or math.isnan(f):
            return default
        return f
    except (ValueError, TypeError):
        return default


def _bewerbung_archiv() -> tuple:
    from .services.bewerbung_status import ARCHIV
    return ARCHIV


def _now() -> str:
    return _uhr.jetzt()


def _make_score_buckets(max_score: int, num_buckets: int = 6) -> list[tuple]:
    """v1.7.0-beta.38 (#607): Dynamische Score-Bucket-Aufteilung.

    Aktuelle Scoring-Werte sind typisch 0-100. Die alte Aufteilung
    0/1-3/4-6/7-9/10+ warf alles >= 10 in einen Bucket. Diese Funktion
    erzeugt 5-6 sinnvolle Buckets basierend auf dem Max-Score:

    - max_score <= 10:  Legacy-Aufteilung (0 / 1-3 / 4-6 / 7-9 / 10+)
    - max_score >  10:  gleichgrosse Buckets, auf 5er gerundet,
                        niedrigster zuerst (sortiert nach Score-Wert)

    Rueckgabe: Liste von (lower, upper, label)-Tuples.
    """
    if max_score <= 10:
        return [
            (0, 0, "0"),
            (1, 3, "1-3"),
            (4, 6, "4-6"),
            (7, 9, "7-9"),
            (10, 10000, "10+"),
        ]
    # Step auf naechste 5 runden, mind. 5
    step = max(5, round(max_score / num_buckets / 5) * 5)
    buckets: list[tuple] = []
    lo = 0
    while lo <= max_score:
        hi = lo + step - 1
        if hi >= max_score:
            label = f"{lo}-{max_score}+"
            buckets.append((lo, 10000, label))
            break
        label = f"{lo}-{hi}"
        buckets.append((lo, hi, label))
        lo += step
    return buckets


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS profile (
    id TEXT PRIMARY KEY,
    name TEXT,
    email TEXT,
    phone TEXT,
    address TEXT,
    city TEXT,
    plz TEXT,
    country TEXT DEFAULT 'Deutschland',
    birthday TEXT,
    nationality TEXT,
    photo_path TEXT,
    summary TEXT,
    informal_notes TEXT,
    preferences TEXT DEFAULT '{}',
    is_active INTEGER DEFAULT 1,
    erfassung_fortschritt TEXT DEFAULT '{}',
    created_at TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS positions (
    id TEXT PRIMARY KEY,
    company TEXT NOT NULL,
    title TEXT NOT NULL,
    location TEXT,
    start_date TEXT,
    end_date TEXT,
    is_current INTEGER DEFAULT 0,
    employment_type TEXT DEFAULT 'festanstellung',
    industry TEXT,
    description TEXT,
    tasks TEXT,
    achievements TEXT,
    technologies TEXT,
    profile_id TEXT,
    sort_order INTEGER DEFAULT 0,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    position_id TEXT NOT NULL REFERENCES positions(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    description TEXT,
    role TEXT,
    situation TEXT,
    task TEXT,
    action TEXT,
    result TEXT,
    technologies TEXT,
    duration TEXT,
    customer_name TEXT,
    is_confidential INTEGER DEFAULT 0,
    sort_order INTEGER DEFAULT 0,
    start_date TEXT,
    end_date TEXT
);

CREATE TABLE IF NOT EXISTS education (
    id TEXT PRIMARY KEY,
    institution TEXT NOT NULL,
    degree TEXT,
    field_of_study TEXT,
    start_date TEXT,
    end_date TEXT,
    grade TEXT,
    description TEXT,
    profile_id TEXT
);

CREATE TABLE IF NOT EXISTS skills (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT DEFAULT 'fachlich',
    level INTEGER DEFAULT 3,           -- = level_peak (hoechstes erreichtes Niveau)
    years_experience INTEGER,           -- legacy, abgeleitet aus start_year/end_year
    last_used_year INTEGER,             -- legacy, redundant zu end_year
    profile_id TEXT,
    start_year INTEGER,                 -- v28 (#511): Anfang der Skill-Nutzung
    end_year INTEGER,                   -- v28: Ende; NULL = laeuft noch
    level_current INTEGER,              -- v28: aktuelles Niveau (NULL = wie peak)
    eingeschaetzt INTEGER               -- #1379: 0 = Stufe aus Import (Platzhalter), 1 = vom Menschen, NULL = Altbestand
);

CREATE TABLE IF NOT EXISTS suggested_job_titles (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL,
    title TEXT NOT NULL,
    source TEXT DEFAULT 'auto',
    confidence REAL DEFAULT 0.0,
    is_active INTEGER DEFAULT 1,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    filepath TEXT,
    doc_type TEXT DEFAULT 'sonstiges',
    extracted_text TEXT,
    linked_position_id TEXT REFERENCES positions(id) ON DELETE SET NULL,
    linked_application_id TEXT REFERENCES applications(id) ON DELETE SET NULL,
    profile_id TEXT,
    extraction_status TEXT DEFAULT 'nicht_extrahiert',
    last_extraction_at TEXT,
    content_hash TEXT,
    created_at TEXT,
    -- v44 (#657, E16): Lifecycle orthogonal zum extraction_status
    -- Werte: aktiv | archiviert | veraltet
    -- Index idx_documents_lifecycle wird in initialize() bzw. Migration
    -- angelegt — bei alten DBs ist die Spalte erst nach _migrate da.
    lifecycle TEXT NOT NULL DEFAULT 'aktiv'
);

CREATE TABLE IF NOT EXISTS jobs (
    hash TEXT PRIMARY KEY,
    title TEXT,
    company TEXT,
    location TEXT,
    url TEXT,
    source TEXT,
    description TEXT,
    score INTEGER DEFAULT 0,
    remote_level TEXT DEFAULT 'unbekannt',
    distance_km REAL,
    salary_info TEXT,
    salary_min REAL,
    salary_max REAL,
    salary_type TEXT,
    salary_estimated INTEGER DEFAULT 0,
    employment_type TEXT DEFAULT 'festanstellung',
    dismiss_reason TEXT,
    dismiss_note TEXT,
    is_active INTEGER DEFAULT 1,
    is_pinned INTEGER DEFAULT 0,
    lat REAL,
    lon REAL,
    research_notes TEXT,
    veroeffentlicht_am TEXT,
    is_search_url INTEGER DEFAULT 0,
    profile_id TEXT,
    found_at TEXT,
    updated_at TEXT,
    description_snapshot TEXT,
    snapshot_at TEXT,
    snapshot_source TEXT
);

CREATE TABLE IF NOT EXISTS applications (
    id TEXT PRIMARY KEY,
    job_hash TEXT REFERENCES jobs(hash) ON DELETE SET NULL,
    profile_id TEXT,
    title TEXT NOT NULL,
    company TEXT NOT NULL,
    url TEXT,
    status TEXT DEFAULT 'beworben',
    applied_at TEXT,
    cover_letter_path TEXT,
    cv_path TEXT,
    project_list_path TEXT,
    notes TEXT,
    bewerbungsart TEXT DEFAULT 'mit_dokumenten',
    lebenslauf_variante TEXT DEFAULT 'standard',
    ansprechpartner TEXT DEFAULT '',
    kontakt_email TEXT DEFAULT '',
    portal_name TEXT DEFAULT '',
    rejection_reason TEXT,
    fit_analyse TEXT,
    employment_type TEXT,
    source TEXT DEFAULT '',
    source_secondary TEXT DEFAULT '',
    vermittler TEXT DEFAULT '',
    endkunde TEXT DEFAULT '',
    description_snapshot TEXT,
    snapshot_date TEXT,
    gehaltsvorstellung TEXT DEFAULT '',
    final_salary TEXT DEFAULT '',
    has_reached_interview INTEGER DEFAULT 0,
    is_imported INTEGER DEFAULT 0,
    created_at TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS application_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id TEXT NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    event_date TEXT NOT NULL,
    notes TEXT,
    parent_event_id INTEGER REFERENCES application_events(id) ON DELETE SET NULL
);

-- v43 / v1.7.0-beta.49 (#464): Post-Interview-Reflexion
CREATE TABLE IF NOT EXISTS interview_reflections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id TEXT NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    profile_id TEXT,
    was_lief_gut TEXT,
    was_lief_schlecht TEXT,
    was_war_ueberraschend TEXT,
    gefuehl INTEGER,
    next_steps TEXT,
    wiederverwendbare_antwort TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_ir_app ON interview_reflections(application_id);
CREATE INDEX IF NOT EXISTS idx_ir_profile ON interview_reflections(profile_id);

CREATE TABLE IF NOT EXISTS search_criteria (
    profile_id TEXT NOT NULL DEFAULT '',
    key TEXT NOT NULL,
    value TEXT,
    updated_at TEXT,
    PRIMARY KEY (profile_id, key)
);

CREATE TABLE IF NOT EXISTS blacklist (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id TEXT NOT NULL DEFAULT '',
    type TEXT NOT NULL,
    value TEXT NOT NULL,
    reason TEXT,
    created_at TEXT,
    -- v1.7.11 (#790): JSON-Liste von Titel-Begriffen, bei denen ein
    -- Firmen-Block NICHT greift. Leer/NULL = Block wirkt wie bisher.
    ausser_wenn_titel_enthaelt TEXT,
    UNIQUE(profile_id, type, value)
);

CREATE TABLE IF NOT EXISTS background_jobs (
    id TEXT PRIMARY KEY,
    job_type TEXT NOT NULL,
    params TEXT DEFAULT '{}',
    status TEXT DEFAULT 'running',
    progress INTEGER DEFAULT 0,
    message TEXT DEFAULT '',
    result TEXT,
    created_at TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS follow_ups (
    id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    scheduled_date TEXT NOT NULL,
    follow_up_type TEXT DEFAULT 'nachfass',
    template TEXT,
    status TEXT DEFAULT 'geplant',
    created_at TEXT,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS components (
    name TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'nicht_installiert',
    version TEXT DEFAULT '',
    install_path TEXT DEFAULT '',
    installed_at TEXT,
    last_error TEXT DEFAULT '',
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS plugins (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    version TEXT DEFAULT '',
    api_key_hash TEXT NOT NULL,
    capabilities TEXT DEFAULT '[]',
    manifest TEXT DEFAULT '{}',
    ingest_api TEXT DEFAULT '^1',
    created_at TEXT,
    last_ingest_at TEXT,
    last_ingest_info TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS newsletter_sources (
    id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    sender_pattern TEXT NOT NULL,
    subject_pattern TEXT DEFAULT '',
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS scraper_runs (
    id TEXT PRIMARY KEY,
    scraper_name TEXT NOT NULL,
    run_at TEXT NOT NULL,
    state TEXT DEFAULT '',
    count INTEGER DEFAULT 0,
    new_count INTEGER DEFAULT 0,
    time_s REAL DEFAULT 0,
    error_class TEXT DEFAULT '',
    detail TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_scraper_runs_name ON scraper_runs(scraper_name, run_at);

CREATE TABLE IF NOT EXISTS custom_sources (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    created_at TEXT,
    last_check_at TEXT,
    last_status TEXT DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_jobs_active ON jobs(is_active, score DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_source ON jobs(source);
CREATE INDEX IF NOT EXISTS idx_apps_status ON applications(status);
CREATE INDEX IF NOT EXISTS idx_app_events ON application_events(application_id);
CREATE INDEX IF NOT EXISTS idx_followups_app ON follow_ups(application_id);
CREATE INDEX IF NOT EXISTS idx_followups_date ON follow_ups(scheduled_date, status);

CREATE TABLE IF NOT EXISTS extraction_history (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    profile_id TEXT NOT NULL,
    extraction_type TEXT DEFAULT 'auto',
    extracted_fields TEXT DEFAULT '{}',
    conflicts TEXT DEFAULT '[]',
    applied_fields TEXT DEFAULT '{}',
    status TEXT DEFAULT 'ausstehend',
    created_at TEXT,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_extraction_doc ON extraction_history(document_id);
CREATE INDEX IF NOT EXISTS idx_extraction_profile ON extraction_history(profile_id);

CREATE TABLE IF NOT EXISTS user_preferences (
    key TEXT PRIMARY KEY,
    value TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS dismiss_reasons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT NOT NULL,
    is_custom INTEGER DEFAULT 0,
    usage_count INTEGER DEFAULT 0,
    profile_id TEXT,
    created_at TEXT,
    -- v45 (#663 C20): Deaktivierung statt Loeschen, damit Statistik erhalten bleibt
    is_active INTEGER NOT NULL DEFAULT 1
);

-- v45 (#666 D19): Generisches Task/Todo-System pro Bewerbung
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    -- v1.7.12 (#815, D35): nullable — Aufgaben ohne Bewerbungsbezug
    -- ("Lebenslauf-Variante aktualisieren") sind regulaere Datensaetze,
    -- Traeger der Profilzuordnung ist dann profile_id.
    application_id TEXT REFERENCES applications(id) ON DELETE CASCADE,
    profile_id TEXT,
    typ TEXT NOT NULL DEFAULT 'custom',
    titel TEXT NOT NULL,
    beschreibung TEXT,
    faellig_am TEXT,
    status TEXT NOT NULL DEFAULT 'offen',
    erledigt_am TEXT,
    notiz TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_app ON tasks(application_id);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, faellig_am);
CREATE INDEX IF NOT EXISTS idx_tasks_profile ON tasks(profile_id, status);

-- #674 (v46): strukturierte Recherche-Eintraege (Kategorie+Datum+Text) an
-- Bewerbung ODER Stelle. NICHT zu verwechseln mit der Spalte jobs.research_notes.
CREATE TABLE IF NOT EXISTS research_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id TEXT,
    bewerbung_id TEXT,
    job_hash TEXT,
    kategorie TEXT NOT NULL DEFAULT 'allgemein',
    text TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_research_notes_bewerbung ON research_notes(bewerbung_id);
CREATE INDEX IF NOT EXISTS idx_research_notes_job ON research_notes(job_hash);
CREATE INDEX IF NOT EXISTS idx_research_notes_profile ON research_notes(profile_id);

CREATE TABLE IF NOT EXISTS application_emails (
    id TEXT PRIMARY KEY,
    application_id TEXT REFERENCES applications(id) ON DELETE SET NULL,
    profile_id TEXT,
    filename TEXT NOT NULL,
    filepath TEXT,
    subject TEXT,
    sender TEXT,
    recipients TEXT,
    sent_date TEXT,
    direction TEXT DEFAULT 'eingang',
    body_text TEXT,
    body_html TEXT,
    detected_status TEXT,
    detected_status_confidence REAL DEFAULT 0.0,
    match_confidence REAL DEFAULT 0.0,
    attachments_json TEXT DEFAULT '[]',
    meeting_extracted INTEGER DEFAULT 0,
    is_processed INTEGER DEFAULT 0,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS application_meetings (
    id TEXT PRIMARY KEY,
    application_id TEXT REFERENCES applications(id) ON DELETE CASCADE,
    email_id TEXT REFERENCES application_emails(id) ON DELETE SET NULL,
    profile_id TEXT,
    title TEXT NOT NULL,
    meeting_date TEXT NOT NULL,
    meeting_end TEXT,
    location TEXT,
    meeting_url TEXT,
    meeting_type TEXT DEFAULT 'interview',
    platform TEXT,
    ics_data TEXT,
    notes TEXT,
    status TEXT DEFAULT 'geplant',
    is_private INTEGER DEFAULT 0,
    duration_minutes INTEGER,
    category_id TEXT,
    created_at TEXT,
    -- v1.7.0 (#568) Bewerbungsaufwand
    runde_nr INTEGER,
    vorbereitungszeit_min INTEGER,
    reise_modus TEXT,
    reisekosten_brutto REAL,
    reisekosten_erstattet REAL
);

CREATE TABLE IF NOT EXISTS meeting_categories (
    id TEXT PRIMARY KEY,
    profile_id TEXT,
    name TEXT NOT NULL,
    color TEXT DEFAULT '#3b82f6',
    show_in_stats INTEGER DEFAULT 1,
    is_system INTEGER DEFAULT 0,
    created_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_emails_app ON application_emails(application_id);
CREATE INDEX IF NOT EXISTS idx_emails_profile ON application_emails(profile_id);
CREATE INDEX IF NOT EXISTS idx_meetings_app ON application_meetings(application_id);
CREATE INDEX IF NOT EXISTS idx_meetings_date ON application_meetings(meeting_date, status);

CREATE TABLE IF NOT EXISTS scoring_config (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id TEXT NOT NULL DEFAULT '',
    dimension TEXT NOT NULL,
    sub_key TEXT NOT NULL,
    value REAL DEFAULT 0,
    ignore_flag INTEGER DEFAULT 0,
    set_by_user INTEGER DEFAULT 0,
    created_at TEXT,
    updated_at TEXT,
    wert_vorher REAL,
    begruendung TEXT,
    UNIQUE(profile_id, dimension, sub_key)
);
CREATE INDEX IF NOT EXISTS idx_scoring_profile ON scoring_config(profile_id, dimension);

-- v1.7.113 (#1053): jede Aenderung an einem Regler, mit Herkunft.
CREATE TABLE IF NOT EXISTS scoring_config_verlauf (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id TEXT NOT NULL DEFAULT '',
    dimension TEXT NOT NULL,
    sub_key TEXT NOT NULL,
    wert_vorher REAL,
    wert_neu REAL,
    ignore_vorher INTEGER,
    ignore_neu INTEGER,
    herkunft TEXT NOT NULL,
    begruendung TEXT,
    am TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scraper_health (
    scraper_name TEXT PRIMARY KEY,
    last_run TEXT,
    last_success TEXT,
    last_error TEXT,
    consecutive_failures INTEGER DEFAULT 0,
    total_runs INTEGER DEFAULT 0,
    total_successes INTEGER DEFAULT 0,
    avg_time_s REAL DEFAULT 0,
    is_active INTEGER DEFAULT 1,
    last_count INTEGER DEFAULT 0,
    last_status_detail TEXT,
    consecutive_silent INTEGER DEFAULT 0,
    last_filtered_count INTEGER DEFAULT 0,
    last_new_count INTEGER DEFAULT 0,
    -- v1.7.0-beta.33 (#590 Aufgabe C): Auto-Reactivate
    reactivate_at TEXT,
    reactivate_attempt INTEGER DEFAULT 0,
    retry_after TEXT,
    -- v1.7.0-beta.106 (#720): Fehlerklasse des letzten Fehlers
    -- (tot/blockiert/server_weg/kaputt) — steuert die Reaktion (#721)
    error_class TEXT,
    -- v1.7.17 (#906): Deaktivierung nachvollziehbar statt Freitext —
    -- 'deprecated' (bewusst aufgegeben, Registry) und auto-deaktiviert
    -- (Automatik) sind zwei verschiedene Dinge.
    deaktiviert_am TEXT,
    deaktiviert_grund TEXT,
    letzte_probe_am TEXT,
    letzte_probe_status TEXT
);

-- v1.7.0 (#577) Stilarchiv fuer Anschreiben/Lebenslauf-Versionen
CREATE TABLE IF NOT EXISTS document_versions (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    title TEXT,
    content TEXT NOT NULL,
    word_count INTEGER DEFAULT 0,
    application_id TEXT,
    outcome TEXT,
    created_at TEXT NOT NULL,
    notes TEXT
);
CREATE INDEX IF NOT EXISTS idx_document_versions_profile_kind ON document_versions(profile_id, kind, created_at DESC);

-- v1.7.0 (#563) Kontaktdatenbank
CREATE TABLE IF NOT EXISTS contacts (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL,
    full_name TEXT NOT NULL,
    email TEXT,
    phone TEXT,
    linkedin_url TEXT,
    company TEXT,
    position TEXT,
    tags TEXT,
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT,
    -- v1.7.0-beta.39 (#606): Auto-Import via LLM legt is_pending=1 an
    is_pending INTEGER DEFAULT 0,
    extracted_from TEXT
);
CREATE INDEX IF NOT EXISTS idx_contacts_profile ON contacts(profile_id);
CREATE INDEX IF NOT EXISTS idx_contacts_email ON contacts(email);
CREATE INDEX IF NOT EXISTS idx_contacts_company ON contacts(company);

CREATE TABLE IF NOT EXISTS contact_links (
    id TEXT PRIMARY KEY,
    contact_id TEXT NOT NULL,
    target_kind TEXT NOT NULL,
    target_id TEXT NOT NULL,
    role TEXT,
    notes TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (contact_id) REFERENCES contacts(id) ON DELETE CASCADE
);
-- v1.8.0 (#1080 Stufe 2): Firmen-Stammsatz. Bewerbungen, Stellen, Kontakte und Lebenslauf behalten ihren Firmennamen als
-- Text; der Stammsatz fasst bestaetigte Schreibweisen zusammen und kennt die Mutterfirma. Er wird beim Lesen aufgeloest.
CREATE TABLE IF NOT EXISTS companies (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL,
    name TEXT NOT NULL,
    name_form TEXT NOT NULL,
    parent_id TEXT,
    branche TEXT DEFAULT '',
    standorte TEXT DEFAULT '',
    notizen TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_companies_profile ON companies(profile_id);
CREATE INDEX IF NOT EXISTS idx_companies_form ON companies(profile_id, name_form);
CREATE INDEX IF NOT EXISTS idx_companies_parent ON companies(parent_id);
CREATE TABLE IF NOT EXISTS company_aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id TEXT NOT NULL,
    profile_id TEXT NOT NULL,
    alias TEXT NOT NULL,
    alias_form TEXT NOT NULL,
    art TEXT DEFAULT 'schreibweise',
    created_at TEXT NOT NULL,
    FOREIGN KEY (company_id) REFERENCES companies(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_company_aliases_company ON company_aliases(company_id);
CREATE INDEX IF NOT EXISTS idx_company_aliases_form ON company_aliases(profile_id, alias_form);
-- v1.8.0 (#1080): ein Kontakt kann mehreren Firmen angehoeren - mit Rolle und Zeitraum (aktuell, frueher). Das Textfeld
-- contacts.company bleibt, wie es ist; die Zuordnung ist die bestaetigte, strukturierte Fassung.
CREATE TABLE IF NOT EXISTS company_contacts (
    id TEXT PRIMARY KEY,
    company_id TEXT NOT NULL,
    contact_id TEXT NOT NULL,
    profile_id TEXT NOT NULL,
    rolle TEXT DEFAULT '',
    von TEXT DEFAULT '',
    bis TEXT DEFAULT '',
    aktuell INTEGER NOT NULL DEFAULT 1,
    notizen TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT,
    FOREIGN KEY (company_id) REFERENCES companies(id) ON DELETE CASCADE,
    FOREIGN KEY (contact_id) REFERENCES contacts(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_company_contacts_company ON company_contacts(company_id);
CREATE INDEX IF NOT EXISTS idx_company_contacts_contact ON company_contacts(contact_id);

CREATE INDEX IF NOT EXISTS idx_contact_links_contact ON contact_links(contact_id);
CREATE INDEX IF NOT EXISTS idx_contact_links_target ON contact_links(target_kind, target_id);

-- v1.7.0 (#472) n:m Bewerbung-Stelle Junction
CREATE TABLE IF NOT EXISTS application_jobs (
    id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL,
    job_hash TEXT NOT NULL,
    version_label TEXT,
    is_primary INTEGER DEFAULT 0,
    added_at TEXT NOT NULL,
    UNIQUE(application_id, job_hash)
);
CREATE INDEX IF NOT EXISTS idx_application_jobs_app ON application_jobs(application_id);
CREATE INDEX IF NOT EXISTS idx_application_jobs_job ON application_jobs(job_hash);

-- v1.7.0 (#572) Skill-Zeitraeume (diskontinuierlich)
CREATE TABLE IF NOT EXISTS skill_periods (
    id TEXT PRIMARY KEY,
    skill_id TEXT NOT NULL,
    start_year INTEGER,
    end_year INTEGER,
    level_at_period INTEGER,
    notes TEXT,
    created_at TEXT,
    FOREIGN KEY (skill_id) REFERENCES skills(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_skill_periods_skill ON skill_periods(skill_id);

-- v1.7.0 (#568) Bewerbungsaufwand — versteckte Kosten
CREATE TABLE IF NOT EXISTS application_costs (
    id TEXT PRIMARY KEY,
    application_id TEXT,
    profile_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    amount REAL NOT NULL,
    description TEXT,
    incurred_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_application_costs_app ON application_costs(application_id);
CREATE INDEX IF NOT EXISTS idx_application_costs_profile ON application_costs(profile_id);

-- v1.7.0-beta.26 (#594 Stufe 1) Lern-System-Foundation
CREATE TABLE IF NOT EXISTS user_activity_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id TEXT,
    event_type TEXT NOT NULL,
    entity_type TEXT,
    entity_id TEXT,
    page TEXT,
    action TEXT,
    metadata_json TEXT DEFAULT '{}',
    session_id TEXT,
    app_version TEXT,
    timestamp TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_uae_profile_ts ON user_activity_events(profile_id, timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_uae_event_type ON user_activity_events(event_type, timestamp DESC);

CREATE TABLE IF NOT EXISTS learning_insights (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id TEXT,
    kind TEXT NOT NULL,
    scope TEXT,
    title TEXT NOT NULL,
    details_json TEXT DEFAULT '{}',
    score REAL DEFAULT 0.0,
    observed_count INTEGER DEFAULT 1,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    app_version_at_creation TEXT,
    is_active INTEGER DEFAULT 1,
    is_shared INTEGER DEFAULT 0,
    dismissed_at TEXT,
    -- v1.7.11 (#799): Kuratierung. 0 = offen, 1 = bestaetigt,
    -- -1 = widersprochen (wird nie erneut vorgeschlagen). Kam aus dem
    -- #784-Entwurf; die dortige Doppel-Tabelle `learned_insights` wurde
    -- nach hier migriert und entfernt.
    bestaetigt_vom_user INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_li_profile_active ON learning_insights(profile_id, is_active, last_seen_at DESC);

CREATE TABLE IF NOT EXISTS portal_search_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id TEXT,
    portal TEXT NOT NULL,
    primaere_suchen_json TEXT DEFAULT '[]',
    sekundaere_suchen_json TEXT DEFAULT '[]',
    nicht_verwenden_json TEXT DEFAULT '[]',
    notizen TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(profile_id, portal)
);
CREATE INDEX IF NOT EXISTS idx_psp_profile_portal ON portal_search_profiles(profile_id, portal);

-- v1.7.0-beta.37 (#599): Elwosa-Stream + Pending-Lines (Claude-Vorschlaege)
CREATE TABLE IF NOT EXISTS elwosa_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id TEXT,
    content TEXT NOT NULL,
    trigger_kind TEXT,
    trigger_ref TEXT,
    cluster TEXT,
    created_at TEXT NOT NULL,
    read_at TEXT,
    is_dismissed INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_em_profile_ts ON elwosa_messages(profile_id, created_at DESC);

CREATE TABLE IF NOT EXISTS elwosa_pending_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id TEXT,
    cluster TEXT NOT NULL,
    trigger_kind TEXT NOT NULL,
    content TEXT NOT NULL,
    suggested_at TEXT NOT NULL,
    approved_at TEXT,
    rejected_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_epl_profile ON elwosa_pending_lines(profile_id, suggested_at DESC);

-- v1.7.0-beta.39 (#608): Kontakt-Kategorien mit Farben
CREATE TABLE IF NOT EXISTS contact_categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id TEXT,
    name TEXT NOT NULL,
    slug TEXT NOT NULL,
    color TEXT NOT NULL,
    sort_order INTEGER DEFAULT 0,
    is_system INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT,
    UNIQUE(profile_id, slug)
);
CREATE INDEX IF NOT EXISTS idx_cc_profile ON contact_categories(profile_id);
"""
