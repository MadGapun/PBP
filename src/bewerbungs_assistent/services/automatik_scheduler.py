"""v1.7.0-beta.94 (#677/#678): Hintergrund-Scheduler fuer die Automatik.

Drei periodische Tasks, Intervall pro Profil konfigurierbar (0 = aus):
- **lernen**: laesst Ollama die Aktivitaet/Dokumente analysieren
  (`_run_analyze_user_patterns`, #594) — der „Sofort-Lauf" automatisiert.
- **jobsuche**: startet die **interne** Jobsuche (nur Scraper-Quellen, die
  Claude-in-Chrome-/Login-Wall-Quellen aus `_MANUAL_SOURCES` bleiben aussen
  vor — die laufen weiter manuell ueber die Chrome-Extension).
- **aufraeumen** (ab 1.8.0, #1139): die Aufraeum-Runde ("Bewerbungen im Blick
  behalten") — Vorgabe einmal am Tag und 90 Sekunden nach dem Start. Was sie
  tut und was bewusst nicht, steht in `services/aufraeum_runde`.

Architektur: ein Daemon-Thread, der alle paar Minuten tickt. Gestartet aus
`start_dashboard` (dort ist `dashboard._db` gesetzt und es ist die EINE
Instanz mit dem Dashboard — kein Doppel-Lauf bei mehreren MCP-Prozessen).

Constraint: laeuft nur, solange der MCP-Server / Claude Desktop laeuft —
das ist kein Windows-Dienst.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

logger = logging.getLogger(__name__)

_TICK_SECONDS = 300          # alle 5 Minuten pruefen
_INITIAL_DELAY = 90          # Start nicht sofort beim Hochfahren
_thread: Optional[threading.Thread] = None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse(ts: str) -> Optional[datetime]:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def _is_due(interval_tage: int, last_at: str, now: datetime) -> bool:
    if not interval_tage or interval_tage <= 0:
        return False
    last = _parse(last_at)
    if last is None:
        return True
    return (now - last).total_seconds() >= interval_tage * 86400


def compute_status(db) -> dict:
    """Status fuer UI/MCP: Intervall + letzter + naechster Lauf je Task."""
    s = db.get_automatik_settings()
    now = _utcnow()

    def _next(iv: int, last_at: str):
        if not iv:
            return None
        last = _parse(last_at)
        if last is None:
            return "faellig"
        due = last + timedelta(days=iv)
        return "faellig" if due <= now else due.isoformat()

    return {
        "jobsuche": {
            "intervall_tage": s["jobsuche_intervall_tage"],
            "letzter_lauf": s["jobsuche_last_at"] or None,
            "naechster_lauf": _next(s["jobsuche_intervall_tage"], s["jobsuche_last_at"]),
        },
        "lernen": {
            "intervall_tage": s["lernen_intervall_tage"],
            "letzter_lauf": s["lernen_last_at"] or None,
            "naechster_lauf": _next(s["lernen_intervall_tage"], s["lernen_last_at"]),
        },
        "aufraeumen": {
            "intervall_tage": s["aufraeumen_intervall_tage"],
            "letzter_lauf": s["aufraeumen_last_at"] or None,
            "naechster_lauf": _next(s["aufraeumen_intervall_tage"], s["aufraeumen_last_at"]),
        },
        "hinweis": (
            "Läuft nur solange Claude Desktop / der MCP-Server offen ist."
        ),
    }


def run_lernen_now(db, log: logging.Logger = logger,
                   ausloeser: str = "automatik") -> dict:
    """Startet den Lern-Lauf im HINTERGRUND (v1.7.11, #799).

    Vorher lief das synchron im Scheduler-Thread — inklusive des
    Ollama-Aufrufs aus `_run_analyze_user_patterns`, der bei kaltem Modell
    50-60 s braucht (#638). Da alle Threads sich EINE SQLite-Connection
    teilen (`check_same_thread=False`), zog ein haengender Lernlauf jeden
    weiteren DB-Zugriff mit — der MCP-Server war komplett blockiert.

    Jetzt wie die Jobsuche: eigener Thread, Eintrag in `background_jobs`
    mit Status/Dauer/Fehlertext. Damit hinterlaesst jeder Lauf eine Spur;
    vorher war in `background_jobs` ausschliesslich `jobsuche` zu sehen,
    obwohl die Automatik taeglich einen Lernlauf meldete.

    Zwei Stufen, in dieser Reihenfolge:
      1. REGELBASIERT (#799) — laeuft immer, braucht keine lokale KI
      2. Pattern-Analyse (#594) — self-gated, nutzt Ollama wenn verfuegbar
    Stufe 1 laeuft zuerst, damit der Nutzer auch dann Erkenntnisse
    bekommt, wenn Stufe 2 uebersprungen wird oder scheitert.
    """
    # #1107: die Automatik-Karte verspricht "läuft nur, wenn das Lernen
    # unter Datenschutz eingeschaltet ist". Das gilt fuer BEIDE Stufen —
    # bis v1.7.139 prueften nur die Muster den Schalter, die Regeln nicht.
    if not db.is_learning_enabled():
        # #792: auch ein ausgelassener Lauf steht im Protokoll — sonst sieht
        # ein leerer Tag aus wie ein Fehler.
        try:
            from .lernprotokoll import regeln_lauf
            regeln_lauf(db, ausloeser)
        except Exception as exc:  # pragma: no cover
            log.debug("Lernprotokoll: %s", exc)
        return {"status": "lernen_aus",
                "grund": "Das Lernen ist unter Datenschutz ausgeschaltet — "
                         "es wird nichts abgeleitet und nichts gespeichert."}
    if db.get_running_background_job("lernen"):
        return {"status": "laeuft_bereits"}
    job_id = db.create_background_job("lernen", {"quelle": ausloeser})

    def _run():
        ergebnis: dict = {}
        try:
            db.update_background_job(job_id, "running", progress=10,
                                     message="Regelbasierte Erkenntnisse")
            # #792: derselbe Weg wie erkenntnisse_ableiten — mit Eintrag
            # im Lernprotokoll.
            from .lernprotokoll import regeln_lauf
            lauf = regeln_lauf(db, ausloeser)
            ergebnis["lauf_id"] = lauf.get("id")
            ergebnis["regelbasiert"] = lauf.get("gespeichert") or {}
            ergebnis["regeln_gelaufen"] = lauf.get("regeln_gelaufen") or []
            if lauf.get("regeln_uebersprungen"):
                ergebnis["regeln_uebersprungen"] = lauf["regeln_uebersprungen"]
        except Exception as exc:
            log.warning("Regelbasierte Erkenntnisse fehlgeschlagen: %s", exc)
            ergebnis["regelbasiert_fehler"] = str(exc)

        try:
            db.update_background_job(job_id, "running", progress=60,
                                     message="Pattern-Analyse (lokale KI)")
            from ..dashboard import _run_analyze_user_patterns
            ergebnis["pattern_analyse"] = _run_analyze_user_patterns(
                _utcnow().isoformat())
            if ergebnis.get("lauf_id"):
                from .lernprotokoll import ki_nachtragen
                ki_nachtragen(db, ergebnis["lauf_id"], ergebnis["pattern_analyse"])
        except Exception as exc:
            log.warning("Pattern-Analyse fehlgeschlagen: %s", exc)
            ergebnis["pattern_analyse_fehler"] = str(exc)

        fehler = [k for k in ergebnis if k.endswith("_fehler")]
        db.update_background_job(
            job_id, "fehler" if len(fehler) == 2 else "fertig",
            progress=100,
            message=("Lern-Lauf abgeschlossen" if not fehler
                     else f"Teilweise fehlgeschlagen: {', '.join(fehler)}"),
            result=ergebnis)

    threading.Thread(target=_run, daemon=True, name="automatik-lernen").start()
    return {"status": "gestartet", "job_id": job_id}


def run_jobsuche_now(db, log: logging.Logger = logger) -> dict:
    """Startet die INTERNE Jobsuche im Hintergrund (nur Scraper-Quellen).

    #1096: derselbe Startweg wie Claude und der Dashboard-Knopf — mit
    Watchdog, Nachlauf und einem Fehlerzustand bei Abbruch. Browser-
    Quellen stehen im Lauf-Hinweis. Die Automatik uebernimmt keine
    Erstauswahl der Quellen."""
    from . import jobsuche_start
    erg = jobsuche_start.starten(db, herkunft="automatik")
    status = erg["status"]
    if status in ("keine_quellen", "nur_manuelle_quellen"):
        return {"status": "keine_internen_quellen"}
    if status == "kein_netz":
        # v1.7.148 (#1141): offline ist kein Lauf. Nicht als gelaufen
        # vermerken (der Tick unten tut das nur bei "gestartet"), damit der
        # naechste Takt es erneut versucht — und die Quellen bleiben, wie sie sind.
        log.info("Automatik: kein Netz, die Jobsuche wartet auf den naechsten Takt")
        return {"status": status}
    if status != "gestartet":
        return {"status": status}
    return {"status": "gestartet", "job_id": erg["job_id"], "quellen": erg["quellen"]}


def run_aufraeumen_now(db, log: logging.Logger = logger, ausloeser: str = "automatik") -> dict:
    """Startet die Aufraeum-Runde im HINTERGRUND (#1139).

    Wie der Lernlauf (#799): eigener Thread, Eintrag in `background_jobs` mit Status, Dauer und Ergebnis. Die Runde
    ruft Netz und lokale KI; im Scheduler-Thread selbst haengte sie bei geteilter SQLite-Connection den ganzen
    MCP-Server auf. Eine zweite Runde startet nicht, solange eine laeuft (Knopf und Planer teilen die Sperre).
    """
    if db.get_running_background_job("aufraeumen"):
        return {"status": "laeuft_bereits"}
    job_id = db.create_background_job("aufraeumen", {"quelle": ausloeser})

    def _run():
        try:
            db.update_background_job(job_id, "running", progress=5, message="Bewerbungen und Stellen werden geprüft")
            from ..dashboard import run_auto_actions
            ergebnis = run_auto_actions(ausloeser)
            if ergebnis.get("status") == "laeuft_bereits":
                db.update_background_job(job_id, "fertig", progress=100,
                                         message="Eine andere Runde lief schon, diese wurde nicht gestartet",
                                         result=ergebnis)
                return
            e = (ergebnis.get("expire") or {}).get("expired_count", 0)
            f = (ergebnis.get("followup_reconciler") or {}).get("created_count", 0)
            db.update_background_job(job_id, "fertig", progress=100,
                                     message=f"Geprüft: {e} abgelaufen, {f} neue Nachfassungen",
                                     result=ergebnis)
        except Exception as exc:  # noqa: BLE001 - der Thread darf nie still sterben
            log.warning("Aufraeum-Runde fehlgeschlagen: %s", exc)
            try:
                db.update_background_job(job_id, "fehler", message=f"Aufräum-Runde abgebrochen: {exc}")
            except Exception:  # pragma: no cover
                pass

    # Der Name beginnt mit "pbp-": so sieht `datenordner.laufende_arbeit()` die Runde (Daten loeschen und Speicher aufraeumen warten auf
    # sie), und die Test-Suite beendet sie vor dem Schliessen der Datenbank (tests/conftest.py, A22). Unter dem alten Namen
    # "automatik-aufraeumen" sah beides sie nicht: ein Absturz auf C-Ebene im CI (Exit 139, 16.10.2026).
    threading.Thread(target=_run, daemon=True, name="pbp-automatik-aufraeumen").start()
    return {"status": "gestartet", "job_id": job_id}


def _tick(db) -> None:
    # #1098: einmal am Tag eine Sicherung — unabhaengig von den Schaltern
    # der Automatik; sie laeuft im Hintergrund und blockiert den Tick nicht.
    try:
        from . import sicherung
        sicherung.taeglich(db)
    except Exception as exc:  # pragma: no cover — nie den Tick stoppen
        logger.warning("Tägliche Sicherung: %s", exc)
    s = db.get_automatik_settings()
    now = _utcnow()
    if _is_due(s["lernen_intervall_tage"], s["lernen_last_at"], now):
        logger.info("Automatik: Lern-Lauf faellig -> starte")
        res = run_lernen_now(db)
        # #1107: nur ein gestarteter Lauf gilt als gelaufen. "lernen_aus"
        # zaehlt mit, sonst versuchte es jeder Tick erneut.
        if res.get("status") in ("gestartet", "lernen_aus"):
            db.mark_automatik_run("lernen")
    if _is_due(s["aufraeumen_intervall_tage"], s["aufraeumen_last_at"], now):
        logger.info("Automatik: Aufraeum-Runde faellig -> starte")
        res = run_aufraeumen_now(db)
        # Nur ein gestarteter Lauf gilt als gelaufen: bei "laeuft_bereits" versucht es der naechste Takt erneut.
        if res.get("status") == "gestartet":
            db.mark_automatik_run("aufraeumen")
    if _is_due(s["jobsuche_intervall_tage"], s["jobsuche_last_at"], now):
        logger.info("Automatik: interne Jobsuche faellig -> starte")
        res = run_jobsuche_now(db)
        # Nur als gelaufen markieren, wenn es etwas zu tun gab (gestartet)
        # oder definitiv nichts zu tun ist (keine internen Quellen) — bei
        # 'laeuft_bereits' NICHT markieren, dann beim naechsten Tick erneut.
        if res.get("status") in ("gestartet", "keine_internen_quellen", "keine_suchbegriffe"):
            db.mark_automatik_run("jobsuche")
    # #1320: nach einem Update, das die Bewertung aendert, einmal die Punkte
    # nachrechnen - nach den anderen Starts, damit `laufende_arbeit` sie sieht
    # und die Rechnung nie neben anderer Hintergrundarbeit laeuft.
    try:
        from . import bewertung_stand
        bewertung_stand.tick(db)
    except Exception as exc:  # pragma: no cover - nie den Tick stoppen
        logger.warning("Punkte nachrechnen: %s", exc)
    # #1396: "KI lernt nach" - als LETZTER Schritt, damit er nie neben einer eben
    # gestarteten Jobsuche oder Aufraeum-Runde laeuft (die Automatik laeuft nie
    # neben anderer Hintergrundarbeit). Bei ausgeschalteter KI: sofort zurueck.
    try:
        from . import ki_nachlernen
        ki_nachlernen.tick(db)
    except Exception as exc:  # pragma: no cover - nie den Tick stoppen
        logger.warning("KI lernt nach: %s", exc)


def start_automatik_scheduler(db) -> None:
    """Startet den Daemon-Thread (idempotent)."""
    global _thread
    if _thread and _thread.is_alive():
        return

    def _loop():
        time.sleep(_INITIAL_DELAY)
        logger.info("Automatik-Scheduler gestartet (Tick alle %ds)", _TICK_SECONDS)
        while True:
            try:
                _tick(db)
            except Exception as exc:  # pragma: no cover - Loop darf nie sterben
                logger.warning("Automatik-Scheduler-Tick-Fehler: %s", exc)
            time.sleep(_TICK_SECONDS)

    _thread = threading.Thread(target=_loop, daemon=True, name="automatik-scheduler")
    _thread.start()
