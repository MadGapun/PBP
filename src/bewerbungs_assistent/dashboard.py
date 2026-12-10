"""Web Dashboard for Bewerbungs-Assistent.

Serves a browser-based UI on localhost:8200 for visual management.
Runs in a background thread alongside the MCP server.
"""

import json
from .services import uhr as _uhr
import math
import os
import logging
import threading
import hashlib
from html import escape
from pathlib import Path, PurePosixPath, PureWindowsPath
from datetime import datetime, timedelta

from fastapi import FastAPI, Request, UploadFile, File, Form, Body
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool


def _sanitize_for_json(obj):
    """Recursively replace inf/nan floats with None for JSON safety."""
    if isinstance(obj, dict):
        return {k: _sanitize_for_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_for_json(v) for v in obj]
    if isinstance(obj, float) and (math.isinf(obj) or math.isnan(obj)):
        return None
    return obj


class SafeJSONResponse(JSONResponse):
    """JSONResponse that sanitizes inf/nan floats before serialization."""

    def render(self, content):
        return json.dumps(
            _sanitize_for_json(content),
            ensure_ascii=False,
            allow_nan=False,
            indent=None,
            separators=(",", ":"),
        ).encode("utf-8")

from .services.profile_service import (
    get_profile_completeness,
    get_profile_preferences,
    summarize_profile,
)
from .services.search_service import (
    build_source_rows,
    get_default_active_source_keys,
    get_search_status,
    summarize_active_sources,
)
from .services import ablage
from .services.dashboard_link import hash_ziel as _hash_ziel  # #1177: EINE Adressform fuer Links und Suchtreffer
from .services import dateiablage as _dateiablage
from .services import bewerbung_status as _bewerbung_status  # #1103
from .services.workspace_service import build_workspace_summary, summarize_follow_ups
from .document_analysis_prompts import (
    TEMPLATES as DOC_ANALYSIS_TEMPLATES,
    available_templates as doc_analysis_available_templates,
    build_prompt as build_document_analysis_prompt,
)

from .job_scraper.textgrenzen import fuer_speicher

logger = logging.getLogger("bewerbungs_assistent.dashboard")

# Reference to shared database (set in start_dashboard)
_db = None

_BLOCKED_PATH_PREFIXES = (
    "/etc",
    "/var",
    "/usr",
    "/bin",
    "/sbin",
    "/root",
    "/proc",
    "/sys",
    "C:\\Windows",
    "C:\\Program Files",
    "C:\\Program Files (x86)",
)

app = FastAPI(
    title="Bewerbungs-Assistent",
    docs_url=None,
    redoc_url=None,
    default_response_class=SafeJSONResponse,
)

# #1346: jede Route (auch spaeter hinzugefuegte) laeuft durch EINE Huelle: offene Transaktion im Thread des Endpunkts
# zurueckrollen, kaputte Eingabe -> 400 mit `nachricht`, unbekannte Bewerbung bei Schreibrouten -> 404.
# Muss VOR der ersten Route stehen; `test_v190_rest_robust_1346.py` prueft, dass keine Route daran vorbeigeht.
from .services import rest_huelle as _rest_huelle  # noqa: E402
app.router.route_class = _rest_huelle.PbpRoute
_rest_huelle.einrichten(lambda: _db)


class ApiRequestLoggingMiddleware:
    """ASGI logging middleware without BaseHTTPMiddleware response-body side effects."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        import time

        start = time.time()
        status_code = 500

        async def send_wrapper(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
            if scope.get("path", "").startswith("/api/"):
                duration = time.time() - start
                logger.debug(
                    "%s %s %d (%.1fms)",
                    scope.get("method", "HTTP"),
                    scope.get("path", ""),
                    status_code,
                    duration * 1000,
                )
        except Exception as exc:
            logger.error("%s %s Fehler: %s", scope.get("method", "HTTP"), scope.get("path", ""), exc)
            raise


app.add_middleware(ApiRequestLoggingMiddleware)

# #1338: eine Kennung (Bewerbung, Aufgabe) aus einem anderen Profil gilt als unbekannt.
from .services.profilgrenze import ProfilgrenzeMiddleware  # noqa: E402
app.add_middleware(ProfilgrenzeMiddleware, db_getter=lambda: _db)

# #1093: ist die Datenbank NEUER als dieses Programm (ein Update hat sie umgestellt, dieser Prozess laeuft noch in
# der alten Fassung), schreibt dieser Prozess nichts mehr. Vor dem lokalen Zugriff eingehaengt = danach geprueft.
from .services.schema_schutz import SchemaSchutzMiddleware  # noqa: E402
app.add_middleware(SchemaSchutzMiddleware, db_getter=lambda: _db)

# v1.7.145: nur das Dashboard selbst darf PBP veraendern. Eine fremde
# Webseite im selben Browser konnte bisher per einfacher Anfrage (POST mit
# text/plain) das Profil ueberschreiben, Ordner einlesen, die Datenbank
# leeren und den Deinstaller starten. Zuletzt hinzugefuegt = zuerst geprueft.
from .services.lokaler_zugriff import LokalerZugriffMiddleware  # noqa: E402
from .services import profilgrenze as _pg  # noqa: E402  #1338
app.add_middleware(LokalerZugriffMiddleware)


# Static files
STATIC_DIR = Path(__file__).parent / "static"
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

DASHBOARD_BUILD_HTML = Path(__file__).parent / "static" / "dashboard" / "index.html"


# === Pages ===

@app.get("/", response_class=HTMLResponse)
def index():
    """Main dashboard page."""
    if not DASHBOARD_BUILD_HTML.exists():
        logger.error("Dashboard-Frontend nicht gefunden: %s", DASHBOARD_BUILD_HTML)
        return HTMLResponse(
            _generate_dashboard_error_html(
                message="Das Dashboard-Frontend wurde nicht gefunden.",
                details=f"Erwarteter Pfad: {DASHBOARD_BUILD_HTML}",
                hint="Bitte Frontend-Build ausführen, z. B. mit 'pnpm run build:web'.",
            ),
            status_code=500,
        )
    try:
        return HTMLResponse(DASHBOARD_BUILD_HTML.read_text(encoding="utf-8"))
    except OSError as exc:
        logger.exception("Dashboard-Frontend konnte nicht geladen werden: %s", exc)
        return HTMLResponse(
            _generate_dashboard_error_html(
                message="Das Dashboard-Frontend konnte nicht geladen werden.",
                details=str(exc),
                hint=f"Pfad: {DASHBOARD_BUILD_HTML}",
            ),
            status_code=500,
        )


def _normalize_path_for_check(path: str) -> str:
    """Normalize user-provided and resolved paths for prefix checks."""
    return str(path).replace("/", "\\").rstrip("\\").lower()


def _is_blocked_path(raw_path: str, resolved_path: Path) -> bool:
    """Block obvious system directories on both Unix-like and Windows inputs."""
    blocked = {_normalize_path_for_check(prefix) for prefix in _BLOCKED_PATH_PREFIXES}
    candidates = {
        _normalize_path_for_check(raw_path),
        _normalize_path_for_check(str(resolved_path)),
    }
    return any(
        candidate == prefix or candidate.startswith(prefix + "\\")
        for candidate in candidates
        for prefix in blocked
    )


def _get_search_status_payload() -> dict:
    """Build the normalized search-status payload once for UI consumers."""
    return get_search_status(_db.get_profile_setting("last_search_at"), now=datetime.now())


def _get_source_summary() -> dict:
    """Return active vs. total configured job sources."""
    from .job_scraper import SOURCE_REGISTRY
    from .services.search_service import aktive_quellen

    return summarize_active_sources(aktive_quellen(_db, SOURCE_REGISTRY) or [], SOURCE_REGISTRY.keys())


def _get_follow_up_summary() -> dict:
    """Return follow-up totals and due count for the active profile."""
    return summarize_follow_ups(_db.get_pending_follow_ups())


def _build_workspace_summary() -> dict:
    """Aggregate the current workspace state for dashboard navigation and guidance."""
    # #534 v1.6.5: exclude_blacklisted=True konsistent zur Stellen-Liste
    # H32 (#1087 G14): derselbe Arbeitsstand, aus dem profil_status
    # seinen naechsten Schritt liest.
    from .services.workspace_service import workspace_aus_db
    summary = workspace_aus_db(_db)
    # #1370: Elwosa liest dieselbe Fuehrung und meldet einen abgeschlossenen Schritt (einmal je Wechsel).
    try:
        from .services import elwosa as _elwosa
        _elwosa.schritt_melden(_db, summary.get("readiness"))
    except Exception as exc:  # pragma: no cover - die Zusammenfassung darf daran nie scheitern
        logger.debug("Elwosa-Schrittmeldung: %s", exc)
    # #683: ueberfaellige offene Aufgaben fuer die Dashboard-Warnung
    try:
        summary["ueberfaellige_aufgaben"] = _db.get_overdue_tasks()
    except Exception:
        summary["ueberfaellige_aufgaben"] = []
    # v1.7.62 (#1008): `search_criteria` ist hier entfallen. v1.7.50
    # (#993) hat das Feld eingefuehrt, weil der Stellen-Tab
    # `min_score_schwelle` als Vorgabe seines Anzeige-Filters las. Der
    # Zugriffspfad war damals der Fund; die eigentliche Frage — ob diese
    # Schwelle die Anzeige ueberhaupt filtern darf — blieb ungestellt.
    # Sie darf es nicht: sie wirkt laut eigener Beschreibung waehrend
    # der SUCHE (ab wann eine Stelle gespeichert wird), der
    # Anzeige-Filter heisst `schwellenwert/auto_ignore`. Mit dem
    # Frontend-Leser faellt auch der Lieferant weg — ein Feld ohne Leser
    # ist keine Auskunft, sondern die naechste Fehlerquelle (#993,
    # #1000).
    return summary


def _build_live_update_token_payload() -> dict:
    """Build a stable token that changes whenever the DB content changes.

    v1.7.0-beta.19 (Dashboard-Flackern-Fix): vorher war der Token ein
    Hash aus der mtime/size der Haupt-DB **plus -wal/-shm-Sidecars**.
    Im WAL-Modus aendert SQLite die `-wal`-Datei aber bei JEDEM Read
    (Snapshot-Reads beruehren WAL-Header). Folge: Polling alle 2s sah
    den Token bei jedem Tick als geaendert, refreshChrome wurde
    permanent getriggert und das Dashboard hat geflackert.

    Fix: Token wird aus Datenbank-COUNTs der wichtigsten mutations-
    relevanten Tabellen + den juengsten updated_at/event_at-Zeitstempeln
    aufgebaut. Reine Lese-Polls aendern keinen dieser Werte → Token
    stabil. Inserts/Updates/Deletes aendern ihn unmittelbar → Live-
    Update funktioniert weiterhin.
    """
    profile_id = _db.get_active_profile_id() if _db else ""
    parts: list[str] = [str(profile_id or "")]

    if _db is not None:
        try:
            conn = _db.connect()
            row = conn.execute(
                "SELECT "
                "  (SELECT COUNT(*) FROM applications) AS a_cnt, "
                "  (SELECT COALESCE(MAX(updated_at), '') FROM applications) AS a_up, "
                "  (SELECT COUNT(*) FROM jobs) AS j_cnt, "
                "  (SELECT COALESCE(MAX(updated_at), '') FROM jobs) AS j_up, "
                "  (SELECT COUNT(*) FROM application_events) AS e_cnt, "
                "  (SELECT COUNT(*) FROM follow_ups) AS f_cnt, "
                "  (SELECT COUNT(*) FROM application_meetings) AS m_cnt, "
                "  (SELECT COUNT(*) FROM documents) AS d_cnt"
            ).fetchone()
            if row is not None:
                parts.append(
                    "agg:"
                    f"{row['a_cnt']}|{row['a_up']}|{row['j_cnt']}|{row['j_up']}"
                    f"|{row['e_cnt']}|{row['f_cnt']}|{row['m_cnt']}|{row['d_cnt']}"
                )
        except Exception:
            # Fallback: Aggregat-Query schlaegt fehl (z.B. fehlende Tabelle).
            # Dann nur Profile-ID — Token aendert sich nur bei Profilwechsel.
            # Schlechter als ideal, aber besser als Flackern.
            pass

    raw = "|".join(parts)
    token = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]
    return {
        "token": token,
        "profile_id": profile_id or None,
        "generated_at": _uhr.jetzt(),  # #1399
    }


def _get_active_profile_id() -> str | None:
    """Return the current active profile id for profile-scoped API guards."""
    return _db.get_active_profile_id() if _db else None


def _get_application_row_for_active_profile(app_id: str):
    """Fetch an application only if it belongs to the active profile."""
    profile_id = _get_active_profile_id()
    if not profile_id:
        return None
    conn = _db.connect()
    return conn.execute(
        "SELECT * FROM applications WHERE id=? AND (profile_id=? OR profile_id IS NULL)",
        (app_id, profile_id),
    ).fetchone()


def _get_meeting_row_for_active_profile(meeting_id: str):
    """Fetch a meeting with application metadata, scoped to the active profile."""
    profile_id = _get_active_profile_id()
    if not profile_id:
        return None
    conn = _db.connect()
    return conn.execute(
        """SELECT m.*, a.title as app_title, a.company as app_company, a.id as app_id
           FROM application_meetings m
           LEFT JOIN applications a ON m.application_id = a.id
           WHERE m.id=? AND (m.profile_id=? OR m.profile_id IS NULL)""",
        (meeting_id, profile_id),
    ).fetchone()


def _get_email_for_active_profile(email_id: str):
    """Fetch an email only if it belongs to the active profile."""
    profile_id = _get_active_profile_id()
    if not profile_id:
        return None
    return _db.get_email(email_id, profile_id=profile_id) if _db else None


# === API Endpoints ===

@app.get("/api/status")
def api_status():
    from . import __version__
    from .heartbeat import get_connection_status

    profile = _db.get_profile()
    summary = summarize_profile(profile)
    # #701: Serverzeit in Europe/Berlin fuer den Footer-Debughinweis.
    from datetime import datetime
    try:
        from zoneinfo import ZoneInfo
        _berlin_now = datetime.now(ZoneInfo("Europe/Berlin"))
    except Exception:
        _berlin_now = datetime.now()
    return {
        "version": __version__,
        "has_profile": profile is not None,
        "profile_name": summary["name"],
        # #534 v1.6.5: exclude_blacklisted=True angleichen an die Stellen-Liste,
        # die /api/jobs?active=true&exclude_blacklisted=true aufruft. Vorher
        # zaehlte die Sidebar Blacklist-Stellen mit, die Liste sortierte sie aus
        # — Counter-Drift war die Folge (Sidebar 2, Liste 1).
        "active_jobs": len(_db.get_active_jobs(exclude_applied=True, exclude_blacklisted=True)),
        "applications": len(_db.get_applications()),
        "statistics": _db.get_statistics(),
        "mcp_connection": get_connection_status(),
        "server_time": _berlin_now.strftime("%H:%M"),
        "timezone": "Europe/Berlin",
    }




def _version_tuple(v: str) -> tuple:
    """#711: '1.7.0-beta.101' -> (1, 7, 0, 0, 101); '1.7.0' -> (1, 7, 0, 1, 0).

    Das vierte Element (Stable-Flag) sorgt dafuer, dass ein Stable-Release
    NEUER ist als jede Beta derselben Versionsnummer.
    """
    import re
    s = str(v or "").strip()
    nums = [int(x) for x in re.findall(r"\d+", s)]
    is_beta = "beta" in s.lower() or "rc" in s.lower() or "a" == s.lower()[-1:]
    base = nums[:3] + [0] * (3 - len(nums[:3]))
    rest = nums[3:4] or [0]
    return tuple(base + [0 if is_beta else 1] + rest)


#: Wie lange die Hinweise gelten (#1144): ein Erfolg eine Stunde, ein
#: Fehlschlag nur so lange, dass ein Schwall von Seitenaufrufen nicht jedes
#: Mal auf den Abruf wartet.
_HINWEISE_ERFOLG_S = 3600
_HINWEISE_FEHLSCHLAG_S = 15


@app.get("/api/public/hints")
async def api_public_hints():
    """Holt dezente Hinweise/Updates aus einer öffentlichen GitHub-Quelle (#233).

    Kein Login nötig. Ein Erfolg wird 1h gemerkt. #1144: ein Fehlschlag
    NICHT — vorher galt ein Netzfehler eine Stunde lang als "keine
    Hinweise" (das Netz war beim Start nur noch nicht bereit); jetzt wird
    nur kurz gewartet, damit eine Folge von Seitenaufrufen nicht jedes Mal
    auf die Zeitgrenze des Abrufs wartet.
    """
    import time
    cache = getattr(api_public_hints, "_cache", None)
    now = time.time()
    if cache and now - cache["ts"] < (
            _HINWEISE_ERFOLG_S if cache.get("ok", True) else _HINWEISE_FEHLSCHLAG_S):
        return cache["data"]

    from . import __version__
    # PBP_HINTS_URL kann auf "off" oder einen lokalen file://-Pfad gesetzt werden,
    # z.B. fuer Screenshot-Generierung oder Tests, in denen Cloud-Pulls stoeren.
    hints_url = os.environ.get(
        "PBP_HINTS_URL",
        "https://raw.githubusercontent.com/MadGapun/PBP/main/hints.json",
    )
    result = {"hints": [], "version": __version__}
    if hints_url.lower() == "off":
        api_public_hints._cache = {"ts": now, "data": result, "ok": True}
        return result
    erfolg = True
    try:
        if hints_url.startswith(("file://", "./", "/")) or os.path.isabs(hints_url):
            local_path = hints_url[len("file://"):] if hints_url.startswith("file://") else hints_url
            with open(local_path, "r", encoding="utf-8") as fh:
                import json as _json
                data = _json.load(fh)
        else:
            import httpx
            async with httpx.AsyncClient(timeout=5) as client:
                resp = await client.get(hints_url)
                if resp.status_code != 200:
                    # #1144: eine Fehlerantwort (Sperre, Ausfall) ist keine
                    # Auskunft "es gibt keine Hinweise".
                    raise RuntimeError(f"HTTP {resp.status_code}")
                data = resp.json()
        hints = data if isinstance(data, list) else data.get("hints", [])
        result["hints"] = [
            h for h in hints
            # #1149: min_version wurde als TEXT verglichen ("1.7.9" <= "1.7.143" ist
            # falsch). Als Zahlentripel; die Beta-Kennung bleibt aussen vor, damit
            # "1.7.0-beta.5" einen Hinweis ab "1.7.0" sieht (wie bisher).
            if (not h.get("min_version")
                or _version_tuple(h["min_version"])[:3] <= _version_tuple(__version__)[:3])
            # #711: Release-Hints (mit `version`-Feld) sind UPDATE-Hinweise —
            # nur zeigen, wenn die angekuendigte Version NEUER ist als die
            # installierte. Sonst sieht ein beta.102-User "Neu in beta.101".
            and (not h.get("version") or _version_tuple(h["version"]) > _version_tuple(__version__))
        ]
    except Exception as exc:
        erfolg = False
        logger.debug("hints fetch failed: %s", exc)

    api_public_hints._cache = {"ts": now, "data": result, "ok": erfolg}
    return result


@app.get("/api/workspace-summary")
def api_workspace_summary():
    """Aggregated workspace state for dashboard guidance and navigation."""
    return _build_workspace_summary()


@app.get("/api/live-update-token")
def api_live_update_token():
    """Token for frontend polling to detect external DB writes in near realtime."""
    return _build_live_update_token_payload()


# === Daily Impulse (#163) ===


def _get_daily_impulse() -> dict:
    """Build the daily impulse payload using the impulse service (#163)."""
    from .services.daily_impulse_service import get_daily_impulse
    from .services.profile_service import get_profile_completeness

    enabled = _db.get_profile_setting("daily_impulse_enabled", True)

    try:
        profile = _db.get_profile()
        has_profile = profile is not None
        completeness = get_profile_completeness(profile)["completeness"] if profile else 0
        source_summary = _get_source_summary()
        search_status = _get_search_status_payload()
        follow_up_summary = _get_follow_up_summary()
        active_jobs = len(_db.get_active_jobs())
        total_applications = len(_db.get_applications())
        # Dieselbe Quelle wie die rote Warnung oben auf dem Dashboard
        # (D23/#683). Ohne sie sah der Impuls die ueberfaelligen Aufgaben
        # nicht und riet danebem zur Ruhe (#977).
        overdue_tasks = len(_db.get_overdue_tasks() or [])
    except Exception:
        has_profile = False
        completeness = 0
        source_summary = {"active": 0}
        search_status = {"status": "nie"}
        follow_up_summary = {"due": 0}
        active_jobs = 0
        total_applications = 0
        overdue_tasks = 0

    return get_daily_impulse(
        enabled=enabled,
        has_profile=has_profile,
        profile_completeness=completeness,
        active_sources=source_summary["active"],
        search_status=search_status["status"],
        active_jobs=active_jobs,
        total_applications=total_applications,
        follow_ups_due=follow_up_summary["due"],
        overdue_tasks=overdue_tasks,
    )


@app.get("/api/daily-impulse")
def api_daily_impulse():
    """Tagesimpuls für das Dashboard (#163)."""
    return _get_daily_impulse()


@app.post("/api/daily-impulse/toggle")
async def api_toggle_daily_impulse():
    """Toggle daily impulse on/off (#163)."""
    current = _db.get_profile_setting("daily_impulse_enabled", True)
    _db.set_profile_setting("daily_impulse_enabled", not current)
    return {"enabled": not current}


@app.get("/api/profile")
def api_profile():
    profile = _db.get_profile()
    if profile is None:
        return JSONResponse({"error": "Kein Profil vorhanden"}, status_code=404)
    return profile


@app.get("/api/standort")
def api_standort():
    """Von wo aus PBP Entfernungen rechnet (#1090)."""
    from .services import eigener_standort
    if not _db.get_profile():
        return {"ort": "", "quelle": None, "aufgeloest": False, "profil_wohnort": ""}
    return eigener_standort.befund(_db)


@app.put("/api/standort")
async def api_standort_setzen(request: Request):
    """Standort ausdruecklich setzen; leer heisst: Wohnort aus dem Profil."""
    from .services import eigener_standort
    if not _db.get_profile():
        return JSONResponse({"error": "Lege zuerst ein Profil an."}, status_code=400)
    data = await request.json()
    ort = data.get("ort", "")
    if not isinstance(ort, str):
        return JSONResponse({"error": "ort muss Text sein"}, status_code=400)
    # v1.7.147 (#1143): die Ortssuche wartet auf einen Online-Dienst (bis zu
    # mehreren Sekunden); auf der Ereignisschleife stand dabei das ganze
    # Dashboard still.
    erg = await run_in_threadpool(eigener_standort.eigenen_setzen, _db, ort)
    if erg.get("status") == "nicht_aufgeloest":
        return JSONResponse({"error": erg["hinweis"], **erg}, status_code=422)
    return {**erg, "befund": await run_in_threadpool(eigener_standort.befund, _db)}


@app.post("/api/profile")
async def api_save_profile(request: Request):
    data = await request.json()
    if not data.get("name", "").strip():
        return JSONResponse({"error": "Name ist ein Pflichtfeld"}, status_code=400)
    pid = _db.save_profile(data)
    return {"status": "ok", "id": pid}


@app.get("/api/profiles")
def api_list_profiles():
    """List all profiles for profile switching."""
    # Ensure active-profile state is canonicalized before listing.
    _db.get_active_profile_id()
    profiles = _db.get_profiles()
    return {"profiles": profiles}


@app.post("/api/profiles/switch")
async def api_switch_profile(request: Request):
    """Switch active profile."""
    data = await request.json()
    profile_id = data.get("profile_id")
    if not profile_id:
        return JSONResponse({"error": "Keine profil_id angegeben"}, status_code=400)
    success = _db.switch_profile(profile_id)
    if success:
        return {"status": "ok"}
    return JSONResponse({"error": "Profil nicht gefunden"}, status_code=404)


@app.post("/api/profiles/new")
async def api_new_profile(request: Request):
    """Create a new empty profile."""
    data = await request.json()
    name = data.get("name", "")
    if not name:
        return JSONResponse({"error": "Name ist erforderlich"}, status_code=400)
    pid = _db.create_profile(name, data.get("email", ""))
    return {"status": "ok", "id": pid}


@app.delete("/api/profiles/{profile_id}")
async def api_delete_profile(profile_id: str):
    """Delete a profile and all its data. If active, switch to another first."""
    active_id = _db.get_active_profile_id()
    if profile_id == active_id:
        # Try switching to another profile before deleting
        conn = _db.connect()
        other = conn.execute(
            "SELECT id FROM profile WHERE id != ? ORDER BY updated_at DESC LIMIT 1",
            (profile_id,),
        ).fetchone()
        if other:
            _db.switch_profile(other["id"])
        # else: last profile - delete anyway, no active profile afterwards
    deleted = _db.delete_profile(profile_id)
    if not deleted:
        return JSONResponse({"error": "Profil nicht gefunden"}, status_code=404)
    return {"status": "ok"}


# === Job Title Suggestions ===

@app.get("/api/job-titles")
def api_get_job_titles():
    titles = _db.get_suggested_job_titles()
    return {"titles": titles}


@app.post("/api/job-title")
async def api_add_job_title(request: Request):
    data = await request.json()
    title = data.get("title", "").strip()
    if not title:
        return JSONResponse({"error": "Titel ist ein Pflichtfeld"}, status_code=400)
    tid = _db.add_job_title(title, source="user", confidence=1.0)
    return {"status": "ok", "id": tid}


@app.put("/api/job-title/{title_id}")
async def api_update_job_title(title_id: str, request: Request):
    data = await request.json()
    profile_id = _get_active_profile_id()
    if not profile_id or not _db.update_job_title(title_id, data, profile_id=profile_id):
        return JSONResponse({"error": "Jobtitel nicht gefunden"}, status_code=404)
    return {"status": "ok"}


@app.delete("/api/job-title/{title_id}")
async def api_delete_job_title(title_id: str):
    profile_id = _get_active_profile_id()
    if not profile_id or not _db.delete_job_title(title_id, profile_id=profile_id):
        return JSONResponse({"error": "Jobtitel nicht gefunden"}, status_code=404)
    return {"status": "ok"}


@app.post("/api/position")
async def api_add_position(request: Request):
    data = await request.json()
    if not data.get("company", "").strip():
        return JSONResponse({"error": "Firma ist ein Pflichtfeld"}, status_code=400)
    if not data.get("title", "").strip():
        return JSONResponse({"error": "Titel ist ein Pflichtfeld"}, status_code=400)
    from .services import datum_pruefung as _dp
    falsch = _dp.station_fehler(_db, data)  # #1339: Ende vor Beginn
    if falsch:
        return JSONResponse({"error": falsch}, status_code=400)
    pid = _db.add_position(data)
    return {"status": "ok", "id": pid}


@app.post("/api/project")
async def api_add_project(request: Request):
    data = await request.json()
    if not data.get("name", "").strip():
        return JSONResponse({"error": "Projektname ist ein Pflichtfeld"}, status_code=400)
    position_id = data.pop("position_id")
    pid = _db.add_project(position_id, data)
    return {"status": "ok", "id": pid}


@app.put("/api/project/{project_id}")
async def api_update_project(project_id: str, request: Request):
    data = await request.json()
    if not data.get("name", "").strip():
        return JSONResponse({"error": "Projektname ist ein Pflichtfeld"}, status_code=400)
    profile_id = _get_active_profile_id()
    if not profile_id or not _db.update_project(project_id, data, profile_id=profile_id):
        return JSONResponse({"error": "Projekt nicht gefunden"}, status_code=404)
    return {"status": "ok"}


@app.delete("/api/project/{project_id}")
async def api_delete_project(project_id: str):
    profile_id = _get_active_profile_id()
    if not profile_id or not _db.delete_project(project_id, profile_id=profile_id):
        return JSONResponse({"error": "Projekt nicht gefunden"}, status_code=404)
    return {"status": "ok"}


@app.post("/api/education")
async def api_add_education(request: Request):
    data = await request.json()
    if not data.get("institution", "").strip():
        return JSONResponse({"error": "Einrichtung ist ein Pflichtfeld"}, status_code=400)
    eid = _db.add_education(data)
    return {"status": "ok", "id": eid}


@app.post("/api/skill")
async def api_add_skill(request: Request):
    data = await request.json()
    if not data.get("name", "").strip():
        return JSONResponse({"error": "Name ist ein Pflichtfeld"}, status_code=400)
    # #1073: eine Eingabe im Formular ist eine ausdrueckliche Eingabe —
    # und eine Abweisung ist kein {"status": "ok", "id": ""}.
    sid, grund = _db.add_skill_mit_befund(data, quelle="eingabe")
    if not sid:
        return JSONResponse(
            {"error": f"Skill nicht angelegt: {grund}", "grund": grund},
            status_code=422)
    return {"status": "ok", "id": sid}


@app.put("/api/position/{position_id}")
async def api_update_position(position_id: str, request: Request):
    data = await request.json()
    profile_id = _get_active_profile_id()
    from .services import datum_pruefung as _dp
    falsch = _dp.station_fehler(_db, data, position_id)  # #1339: Ende vor Beginn
    if falsch:
        return JSONResponse({"error": falsch}, status_code=400)
    if not profile_id or not _db.update_position(position_id, data, profile_id=profile_id):
        return JSONResponse({"error": "Position nicht gefunden"}, status_code=404)
    return {"status": "ok"}


@app.delete("/api/position/{position_id}")
async def api_delete_position(position_id: str):
    profile_id = _get_active_profile_id()
    if not profile_id or not _db.delete_position(position_id, profile_id=profile_id):
        return JSONResponse({"error": "Position nicht gefunden"}, status_code=404)
    return {"status": "ok"}


@app.put("/api/education/{education_id}")
async def api_update_education(education_id: str, request: Request):
    data = await request.json()
    profile_id = _get_active_profile_id()
    if not profile_id or not _db.update_education(education_id, data, profile_id=profile_id):
        return JSONResponse({"error": "Ausbildung nicht gefunden"}, status_code=404)
    return {"status": "ok"}


@app.delete("/api/education/{education_id}")
async def api_delete_education(education_id: str):
    profile_id = _get_active_profile_id()
    if not profile_id or not _db.delete_education(education_id, profile_id=profile_id):
        return JSONResponse({"error": "Ausbildung nicht gefunden"}, status_code=404)
    return {"status": "ok"}


@app.put("/api/skill/{skill_id}")
async def api_update_skill(skill_id: str, request: Request):
    data = await request.json()
    # #1379: eine Aenderung im Dashboard ist eine Einschaetzung des Menschen. Ein mitgeschicktes
    # `eingeschaetzt: 0` (die Karte schickt den ganzen Skill zurueck) darf das nicht ueberschreiben.
    if isinstance(data, dict) and not data.get("eingeschaetzt"):
        data.pop("eingeschaetzt", None)
    profile_id = _get_active_profile_id()
    if not profile_id or not _db.update_skill(skill_id, data, profile_id=profile_id):
        return JSONResponse({"error": "Skill nicht gefunden"}, status_code=404)
    return {"status": "ok"}


@app.delete("/api/skill/{skill_id}")
async def api_delete_skill(skill_id: str):
    profile_id = _get_active_profile_id()
    if not profile_id or not _db.delete_skill(skill_id, profile_id=profile_id):
        return JSONResponse({"error": "Skill nicht gefunden"}, status_code=404)
    return {"status": "ok"}


@app.delete("/api/document/{doc_id}")
async def api_delete_document(doc_id: str):
    profile_id = _get_active_profile_id()
    if not profile_id:
        return JSONResponse({"error": "Dokument nicht gefunden"}, status_code=404)
    befund = _db.delete_document_mit_befund(doc_id, profile_id=profile_id)
    if not befund or not befund["eintrag_geloescht"]:
        return JSONResponse({"error": "Dokument nicht gefunden"}, status_code=404)
    antwort = {"status": "ok", "datei_geloescht": befund["datei"]["geloescht"]}
    # #1099: fremde oder geteilte Dateien bleiben liegen, mit Grund.
    if not befund["datei"]["geloescht"] and befund["datei"]["grund"] != "kein Pfad":
        antwort["datei_hinweis"] = (
            f"Die Datei wurde nicht gelöscht: sie {befund['datei']['grund']}.")
    return antwort


@app.get("/api/document-types")
def api_document_types():
    """Die Typen, auf die ein Dokument von Hand gestellt werden darf, mit Namen (#1162)."""
    from .services import document_handlers
    return {"typen": document_handlers.typen_fuer_auswahl()}


@app.put("/api/document/{doc_id}/doc-type")
async def api_update_document_type(doc_id: str, request: Request):
    """Den Typ EINES Dokuments aendern (#1162). Derselbe Dienst wie das Werkzeug `dokument_typ_setzen`."""
    from .services import document_handlers
    data = await request.json()
    if not isinstance(data, dict):           # #1206: ein Nicht-Objekt (Liste, Zahl) war ein AttributeError und HTTP 500
        return JSONResponse({"error": "Erwartet wird ein Objekt mit doc_type.",
                             "erlaubte_typen": document_handlers.erlaubte_typen()}, status_code=400)
    profile_id = _get_active_profile_id()
    if not profile_id:
        return JSONResponse({"error": "Dokument nicht gefunden"}, status_code=404)
    erg = document_handlers.typ_setzen(_db, doc_id, data.get("doc_type", ""), profile_id=profile_id)
    if erg["status"] == "nicht_gefunden":
        return JSONResponse({"error": "Dokument nicht gefunden"}, status_code=404)
    if erg["status"] == "unbekannter_typ":
        return JSONResponse({"error": erg["fehler"], "erlaubte_typen": erg["erlaubte_typen"]}, status_code=400)
    return {"status": "ok", "ergebnis": erg["status"], "doc_type": erg["typ_neu"], "typ_name": erg["typ_name"]}


@app.put("/api/document/{doc_id}/link")
async def api_link_document(doc_id: str, request: Request):
    """Change or remove document-application link (#366)."""
    data = await request.json()
    app_id = data.get("application_id") or None
    profile_id = _get_active_profile_id()
    if not profile_id:
        return JSONResponse({"error": "Dokument nicht gefunden"}, status_code=404)
    if not _db.relink_document(doc_id, app_id, profile_id=profile_id):
        return JSONResponse({"error": "Dokument oder Bewerbung nicht gefunden"}, status_code=404)
    return {"status": "ok"}


def _document_type_label(doc_type: str | None) -> str:
    labels = {
        "lebenslauf": "Lebenslauf",
        "lebenslauf_vorlage": "Lebenslauf-Vorlage",
        "anschreiben": "Anschreiben",
        "anschreiben_vorlage": "Anschreiben-Vorlage",
        "zeugnis": "Zeugnis",
        "zertifikat": "Zertifikat",
        "referenz": "Referenz",
        "projektliste": "Projektliste",
        "stellenbeschreibung": "Stellenbeschreibung",
        "vorbereitung": "Interview-Vorbereitung",
        "portfolio": "Portfolio",
        "foto": "Foto",
        "sonstiges": "Sonstiges Dokument",
    }
    return labels.get(doc_type or "", doc_type or "Dokument")


def _termin_aus_mail(daten: dict):
    """Ein Termin aus einer Mail. Eine unlesbare Zeit (#1102) kostet nur
    diesen Termin, nicht den ganzen Mail-Import."""
    try:
        return _db.add_meeting(daten)
    except ValueError as exc:
        logger.warning("Termin aus Mail nicht uebernommen: %s", exc)
        return None


def _mail_termine_speichern(meetings: list, app_id: str, email_id: str | None) -> list:
    """Termine einer Mail an eine Bewerbung haengen (#1412 D1). EINE Stelle
    fuer Upload und spaetes Zuordnen: `meeting_type` nur mit Beleg (#922),
    und ein Termin, den diese Mail schon angelegt hat, kommt nicht doppelt."""
    vorhanden = set()
    if email_id:
        for m in _db.get_meetings_for_application(app_id):
            if m.get("email_id") == email_id:
                vorhanden.add((str(m.get("meeting_date") or "")[:16], m.get("title")))
    gespeichert = []
    for m in meetings:
        if not m.get("start"):
            continue
        titel = m.get("title", "Termin")
        if (str(m["start"])[:16], titel) in vorhanden:
            continue
        mid = _termin_aus_mail({
            "application_id": app_id,
            "email_id": email_id,
            "title": titel,
            "meeting_date": m["start"],
            "meeting_end": m.get("end"),
            "location": m.get("location", ""),
            "meeting_url": m.get("meeting_url"),
            "platform": m.get("platform"),
            # v1.7.17 (#922): 'interview' nur mit Beleg (ICS oder
            # Konferenzlink); eine Zeitangabe aus Fliesstext ist ein
            # Termin unbekannter Art.
            "meeting_type": ("interview"
                             if m.get("source") != "text" or m.get("meeting_url")
                             else "sonstiges"),
        })
        if mid:
            gespeichert.append({"id": mid, **m})
    return gespeichert


def _enrich_document_for_prompt(document: dict) -> dict:
    """Laedt Bewerbungs-Kontext (Firma/Stelle) zum Dokument, falls verknuepft."""
    enriched = dict(document)
    enriched["doc_type_label"] = _document_type_label(document.get("doc_type"))
    app_id = document.get("linked_application_id")
    if app_id:
        try:
            conn = _db.connect()
            row = conn.execute(
                # #1106: die Spalte heisst `title`. Mit `position` scheiterte
                # die Abfrage seit jeher, und der Prompt kam ohne Firma
                # und Stelle heraus — nur als Debug-Zeile vermerkt.
                "SELECT company, title FROM applications WHERE id=?",
                (app_id,),
            ).fetchone()
            if row:
                enriched["app_company"] = row["company"]
                enriched["app_title"] = row["title"]
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("Bewerbungskontext fuer Dokument %s nicht lesbar: %s",
                           document.get("id"), exc)
    return enriched


def _format_email_document_text(parsed: dict) -> str:
    """Build readable extracted text for a parsed .eml/.msg document."""
    attachments = ", ".join(
        attachment.get("filename", "")
        for attachment in parsed.get("attachments", [])
        if attachment.get("filename")
    )
    extracted_parts = [
        f"Betreff: {parsed.get('subject', '')}".strip(),
        f"Von: {parsed.get('sender', '')}".strip(),
        f"An: {parsed.get('recipients', '')}".strip(),
        f"Datum: {parsed.get('sent_date', '')}".strip(),
        "",
        parsed.get("body_text", "") or "",
    ]
    return "\n".join(part for part in extracted_parts if part).strip()


def _build_email_document_context(parsed: dict) -> dict:
    """Reuse email helpers for document uploads when a mail file is detected."""
    from .services.email_service import (
        detect_direction,
        detect_email_status,
        extract_meetings_from_email,
        match_email_to_application,
    )

    profile = _db.get_profile() or {}
    parsed_for_matching = dict(parsed)
    direction = detect_direction(parsed.get("sender", ""), profile.get("email", ""))
    parsed_for_matching["_direction"] = direction

    apps = _db.get_applications()
    match_app_id, match_confidence = match_email_to_application(parsed_for_matching, apps)
    detected_status, status_confidence = detect_email_status(
        parsed.get("subject", ""),
        parsed.get("body_text", ""),
    )
    meetings = extract_meetings_from_email(parsed_for_matching)

    matched_application = None
    if match_app_id:
        for app in apps:
            if app.get("id") == match_app_id:
                matched_application = {
                    "id": app["id"],
                    "title": app.get("title"),
                    "company": app.get("company"),
                }
                break

    # v1.7.0-beta.80 (#643/#657 Phase 3): Rauschen-Heuristik.
    # Erkennt LinkedIn-/XING-Digest-Mails und reine Notification-Pushes,
    # damit sie beim Import direkt auf lifecycle=archiviert gesetzt werden
    # koennen und gar nicht erst im Analyse-Plan auftauchen.
    is_noise = False
    try:
        from .services.document_handlers import is_pure_notification
        is_noise = is_pure_notification(
            sender=parsed.get("sender", ""),
            subject=parsed.get("subject", ""),
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("Rauschen-Heuristik fehlgeschlagen: %s", exc)

    return {
        "direction": direction,
        "match_application_id": match_app_id,
        "match_confidence": match_confidence,
        "matched_application": matched_application,
        "detected_status": detected_status,
        "status_confidence": status_confidence,
        "meeting_count": len(meetings),
        "is_pure_notification": is_noise,
    }


def _extract_document_text(filepath: Path) -> tuple[str, dict | None, dict | None]:
    """Extract readable text for supported document types.

    Returns:
        (extracted_text, email_context, ocr_info) — ocr_info ist None fuer
        normale Dokumente, sonst (E19/#750, v1.8.0-beta.0):
        - {"ocr": "durchgefuehrt", ...} Text kam per Komponenten-OCR
          (Provenienz-Header ist bereits im Text)
        - {"ocr": "erforderlich", "angebot": {...}} Scan erkannt, Komponente
          fehlt — On-Demand-Angebot fuer UI/Claude, NIE Auto-Install
        - {"ocr": "fehlgeschlagen", "fehler": ...}
    """
    fname = filepath.name.lower()
    email_context = None
    ocr_info = None
    extracted = ""

    if fname.endswith(".pdf"):
        from pypdf import PdfReader

        reader = PdfReader(str(filepath))
        extracted = "\n".join(page.extract_text() or "" for page in reader.pages)
        # E19 (#750 Teil 2): Scan ohne Text-Ebene -> Komponenten-OCR.
        # Ersetzt den toten #192-Fallback (pdf2image/pytesseract, brauchte
        # Poppler und war nie installiert).
        if len(extracted.strip()) < 50 and reader.pages:
            try:
                from .services import ocr_service
                result = ocr_service.ocr_pdf(_db, filepath)
                if result["status"] == "ok":
                    header = ocr_service.provenienz_header(result)
                    extracted = f"{header}\n\n{result['text']}"
                    ocr_info = {
                        "ocr": "durchgefuehrt",
                        "seiten": result["seiten"],
                        "sprachen": result["sprachen"],
                        "dauer_s": result["dauer_s"],
                    }
                    for k in ("hinweis_seiten", "hinweis_sprache"):
                        if result.get(k):
                            ocr_info[k] = result[k]
                    logger.info("Auto-OCR erfolgreich fuer %s (%d Zeichen, %ss)",
                                filepath.name, len(result["text"]), result["dauer_s"])
                elif result["status"] == "komponente_fehlt":
                    ocr_info = {"ocr": "erforderlich",
                                "angebot": result["angebot"]}
                    logger.info("Scan-PDF ohne OCR-Komponente: %s", filepath.name)
                else:
                    ocr_info = {"ocr": "fehlgeschlagen",
                                "fehler": result.get("fehler", "")}
                    logger.warning("Auto-OCR fehlgeschlagen fuer %s: %s",
                                   filepath.name, result.get("fehler"))
            except Exception as e:
                ocr_info = {"ocr": "fehlgeschlagen", "fehler": str(e)[:200]}
                logger.warning("Auto-OCR-Pfad fehlgeschlagen fuer %s: %s",
                               filepath.name, e)
    elif fname.endswith(".doc") and not fname.endswith(".docx"):
        # #192: .doc (legacy Word) support via antiword or textract
        import subprocess
        try:
            result = subprocess.run(
                ["antiword", str(filepath)],
                capture_output=True, encoding="utf-8", errors="replace", timeout=30
            )
            if result.returncode == 0:
                extracted = result.stdout
            else:
                logger.warning(".doc extraction via antiword failed: %s", result.stderr[:200])
        except FileNotFoundError:
            logger.debug(".doc support not available (apt install antiword)")
        except Exception as e:
            logger.warning(".doc extraction failed: %s", e)
    elif fname.endswith(".docx"):
        # #998: bis v1.7.46 stand hier `"\n".join(p.text for p in
        # doc.paragraphs)` — und das sind ausschliesslich Absaetze auf
        # Body-Ebene. Ein Lebenslauf im zweispaltigen Tabellenlayout
        # ergab damit 26 Zeichen. DOCX liest jetzt derselbe Dienst wie
        # PPTX/XLSX/ODT (E22/#833); der Sonderweg hier war der Grund,
        # warum die ehrliche "leer"-Meldung fuer .docx gar nicht griff.
        from .services import office_text
        try:
            extracted = office_text.extrahiere(filepath)
        except office_text.FormatNichtUnterstuetzt as exc:
            ocr_info = {"format": "nicht_unterstuetzt", "grund": str(exc)}
        if extracted.strip() == "" and ocr_info is None:
            ocr_info = {"format": "leer",
                        "grund": office_text.leer_grund(filepath)}
    elif fname.endswith((".eml", ".msg")):
        from .services.email_service import parse_email_file

        parsed = parse_email_file(str(filepath))
        extracted = _format_email_document_text(parsed)
        email_context = _build_email_document_context(parsed)
    elif fname.endswith((".txt", ".md", ".csv", ".json", ".xml", ".rtf")):
        extracted = filepath.read_text(encoding="utf-8", errors="replace")
    else:
        # v1.7.35 (#833): PPTX, XLSX und OpenDocument fielen bis hierher
        # durch — ohne Zweig, ohne Meldung, mit leerem Text und
        # `status: "ok"`. Ein Dokument, das nichts liefert, war von
        # einem Dokument, das nichts enthaelt, nicht unterscheidbar.
        from .services import office_text
        if office_text.kann_lesen(fname) or office_text.ist_altformat(fname):
            try:
                extracted = office_text.extrahiere(filepath)
            except office_text.FormatNichtUnterstuetzt as exc:
                # Ehrliche Absage statt stillem Nichts: der Aufrufer
                # traegt sie in `extraction_status` und in die Antwort.
                ocr_info = {"format": "nicht_unterstuetzt", "grund": str(exc)}
        if (extracted.strip() == "" and ocr_info is None
                and office_text.kann_lesen(fname)):
            ocr_info = {"format": "leer",
                        "grund": office_text.leer_grund(filepath)}

    return extracted, email_context, ocr_info


@app.post("/api/documents/auto-mark-templates")
async def api_auto_mark_templates():
    """Auto-detect and mark unlinked CVs/cover letters as templates (#132).

    Marks documents as templates when they have doc_type 'lebenslauf' or
    'anschreiben' AND are not linked to any application or position.
    """
    conn = _db.connect()
    pid = _db.get_active_profile_id()
    result = conn.execute("""
        UPDATE documents SET doc_type =
            CASE
                WHEN doc_type = 'lebenslauf' THEN 'lebenslauf_vorlage'
                WHEN doc_type = 'anschreiben' THEN 'anschreiben_vorlage'
            END
        WHERE doc_type IN ('lebenslauf', 'anschreiben')
        AND linked_application_id IS NULL
        AND linked_position_id IS NULL
        AND (profile_id=? OR profile_id IS NULL)
    """, (pid,))
    conn.commit()
    count = result.rowcount
    return {"status": "ok", "marked": count}


@app.post("/api/document/{doc_id}/reanalyze")
async def api_reanalyze_document(doc_id: str):
    """Reset extraction status so document can be analyzed again."""
    _db.update_document_extraction_status(doc_id, "nicht_extrahiert")
    return {"status": "ok"}


@app.get("/api/document/{doc_id}/extraction")
def api_get_document_extraction(doc_id: str):
    """Return latest extraction entry for a document in the active profile."""
    profile_id = _db.get_active_profile_id()
    if not profile_id:
        return JSONResponse({"error": "Kein aktives Profil vorhanden"}, status_code=400)

    history = _db.get_extraction_history(profile_id=profile_id, document_id=doc_id)
    if not history:
        return {"extraction": None}

    entry = history[0]
    entry["extracted_fields"] = json.loads(entry.get("extracted_fields") or "{}")
    entry["conflicts"] = json.loads(entry.get("conflicts") or "[]")
    entry["applied_fields"] = json.loads(entry.get("applied_fields") or "{}")
    return {"extraction": entry}


@app.get("/api/analysis-templates")
def api_list_analysis_templates():
    """Return all available document-analysis templates (#496)."""
    return {"templates": doc_analysis_available_templates()}


@app.get("/api/document/{doc_id}/analysis-prompt")
def api_get_document_analysis_prompt(doc_id: str, request: Request):
    """Return a Claude-ready prompt that targets exactly one uploaded document.

    Query params:
        template: Optional key to force a specific template (#496).
    """
    profile_id = _db.get_active_profile_id()
    if not profile_id:
        return JSONResponse({"error": "Kein aktives Profil vorhanden"}, status_code=400)

    conn = _db.connect()
    row = conn.execute(
        "SELECT * FROM documents WHERE id=? AND profile_id=?",
        (doc_id, profile_id),
    ).fetchone()
    if not row:
        return JSONResponse({"error": "Dokument nicht gefunden"}, status_code=404)

    document = _enrich_document_for_prompt(dict(row))
    requested_template = request.query_params.get("template")
    if requested_template and requested_template not in DOC_ANALYSIS_TEMPLATES:
        return JSONResponse(
            {"error": f"Template '{requested_template}' nicht bekannt",
             "available_templates": doc_analysis_available_templates()},
            status_code=400,
        )

    result = build_document_analysis_prompt(document, template_key=requested_template)
    return {
        "prompt": result["prompt"],
        "template": result["template"],
        "template_label": result["label"],
        "apply_to_profile": result["apply_to_profile"],
        "available_templates": doc_analysis_available_templates(),
        "document": {
            "id": document.get("id"),
            "filename": document.get("filename"),
            "doc_type": document.get("doc_type"),
            "extraction_status": document.get("extraction_status"),
            "app_company": document.get("app_company"),
            "app_title": document.get("app_title"),
        },
    }


@app.get("/api/prompts")
def api_list_prompts():
    """Der Prompt-Katalog (#979, G29) — eine Quelle fuer alle Anzeigen.

    Bis v1.7.32 standen Kategorie, Titel und Beschreibung hier in einem
    META-Dict und ein zweites Mal fest einprogrammiert im Frontend. Eine
    Umbenennung musste zweimal passieren, ein neuer Prompt dreimal. Und
    die Hilfe-Liste nannte sich "vollstaendig", zeigte aber nur die
    Prompts aus `_prompt_registry`.

    Jetzt kommt beides — Hilfe-Liste UND Schnellzugriff — aus
    `services/prompt_katalog.py`. `eintraege` sind die Karten (ein
    Eintrag darf feste Parameter tragen), `schnellzugriff` ist die
    Auswahl des Nutzers oder der Katalog-Standard.

    Der eigentliche Prompt-Body wird weiter ueber
    /api/workflow-prompt/{name} on-demand geladen, damit dieser Index
    leichtgewichtig bleibt.
    """
    from .services import prompt_katalog

    eintraege = prompt_katalog.alle()
    gewaehlt = prompt_katalog.auswahl(_db)
    return {
        # Rueckwaertskompatibel: `prompts` und `count` heissen wie bisher.
        "prompts": eintraege,
        "count": len(eintraege),
        "kategorien": list(prompt_katalog.KATEGORIEN),
        "schnellzugriff": gewaehlt,
        "schnellzugriff_standard": prompt_katalog.standard_auswahl(),
    }


@app.get("/api/dashboard/bereiche")
def api_dashboard_bereiche():
    """Welche Bloecke das Dashboard zeigt, in welcher Reihenfolge (#985).

    Nutzerwunsch: sein eigenes Dashboard zusammenstellen — an- und
    abschalten, einklappen, sortieren. Dieselbe Bauweise wie der
    Prompt-Katalog (#979): der Katalog gibt die Voreinstellung, die
    Abweichung liegt in `profile_settings`.
    """
    from .services import dashboard_bereiche
    return {
        "katalog": dashboard_bereiche.katalog(),
        "bereiche": dashboard_bereiche.zustand(_db),
        "standard": dashboard_bereiche.standard(),
    }


@app.put("/api/dashboard/bereiche")
async def api_dashboard_bereiche_setzen(request: Request):
    """Reihenfolge, Sichtbarkeit und Einklapp-Zustand speichern (#985)."""
    from .services import dashboard_bereiche
    body = await request.json()
    if body.get("zuruecksetzen"):
        return {"status": "ok", "bereiche": dashboard_bereiche.zuruecksetzen(_db)}
    try:
        erg = dashboard_bereiche.setzen(_db, body.get("bereiche"))
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return {"status": "ok", **erg}


@app.put("/api/prompts/schnellzugriff")
async def api_set_schnellzugriff(request: Request):
    """Welche Katalogeintraege im Dashboard-Schnellzugriff stehen (#979).

    Speichert in `profile_settings` — dasselbe Muster wie die
    weggeklickten Onboarding-Hints (#652): die Auswahl ueberlebt
    Neustart und Update.
    """
    from .services import prompt_katalog

    body = await request.json()
    ids = body.get("prompts")
    if not isinstance(ids, list):
        return JSONResponse(
            {"error": "prompts muss eine Liste von Katalog-Kennungen sein"},
            status_code=400)
    erg = prompt_katalog.auswahl_setzen(_db, ids)
    return {"status": "ok", **erg,
            "schnellzugriff": prompt_katalog.auswahl(_db)}


@app.get("/api/workflow-prompt/{workflow_name}")
def api_get_workflow_prompt(workflow_name: str, request: Request):
    """Return the resolved workflow instructions instead of a raw slash command.

    v1.7.6 (#706, G16): optionale Query-Parameter werden an die Prompt-
    Funktion durchgereicht, sofern deren Signatur sie kennt (z.B.
    ?stelle=...&firma=... fuer interview_vorbereitung) — so koennen
    UI-Buttons vorbefuellte Anleitungen holen. Unbekannte Parameter
    werden ignoriert, argumentlose Prompts bleiben unveraendert.
    """
    import inspect

    from .tools.workflows import _prompt_registry

    name = str(workflow_name or "").strip().lstrip("/")
    if not name:
        return JSONResponse({"error": "workflow_name ist erforderlich"}, status_code=400)

    prompt_funcs = _prompt_registry(_db)
    if name not in prompt_funcs:
        return JSONResponse({"error": f"Workflow '{name}' nicht gefunden"}, status_code=404)

    func = prompt_funcs[name]
    kwargs = {}
    try:
        params = inspect.signature(func).parameters
        for key, value in request.query_params.items():
            if key in params:
                kwargs[key] = value
    except (TypeError, ValueError):
        kwargs = {}
    return {"workflow": name, "prompt": func(**kwargs)}


@app.put("/api/document/{doc_id}/extraction")
async def api_update_document_extraction(doc_id: str, request: Request):
    """Persist corrected extraction fields and apply supported values to profile."""
    profile = _db.get_profile()
    if not profile:
        return JSONResponse({"error": "Kein aktives Profil vorhanden"}, status_code=400)

    data = await request.json()
    corrected_fields = data.get("corrected_fields")
    if not isinstance(corrected_fields, dict):
        return JSONResponse({"error": "corrected_fields muss ein Objekt sein"}, status_code=400)

    history = _db.get_extraction_history(profile_id=profile["id"], document_id=doc_id)
    if not history:
        return JSONResponse({"error": "Keine Extraktion für dieses Dokument vorhanden"}, status_code=404)

    extraction = history[0]
    conn = _db.connect()
    now = _uhr.jetzt()

    # Persist corrected extraction payload first.
    conn.execute(
        "UPDATE extraction_history SET extracted_fields=?, status=?, completed_at=? WHERE id=? AND profile_id=?",
        (json.dumps(corrected_fields, ensure_ascii=False), "manuell_korrigiert", now, extraction["id"], profile["id"]),
    )
    conn.commit()

    applied = {}

    # Apply corrected personal fields directly to profile.
    personal_data = corrected_fields.get("persoenliche_daten")
    if isinstance(personal_data, dict):
        allowed_fields = [
            "name",
            "email",
            "phone",
            "address",
            "city",
            "plz",
            "country",
            "birthday",
            "nationality",
            "summary",
            "informal_notes",
        ]
        update_data = {}
        for field in allowed_fields:
            if field in personal_data:
                value = personal_data.get(field)
                update_data[field] = value.strip() if isinstance(value, str) else value

        if update_data:
            payload = {key: profile.get(key) for key in allowed_fields}
            payload.update(update_data)
            payload["preferences"] = profile.get("preferences", {})
            _db.save_profile(payload)
            applied["persoenliche_daten"] = sorted(update_data.keys())

    # Apply corrected skills (add missing skills; existing names are de-duplicated in add_skill()).
    skills = corrected_fields.get("skills")
    if isinstance(skills, list):
        existing_skill_names = {
            str(skill.get("name", "")).strip().lower()
            for skill in (_db.get_profile() or {}).get("skills", [])
            if skill.get("name")
        }
        added = 0
        for item in skills:
            if isinstance(item, str):
                skill_name = item.strip()
                skill_data = {"name": skill_name, "category": "fachlich", "level": 3}
            elif isinstance(item, dict):
                skill_name = str(item.get("name", "")).strip()
                skill_data = {
                    "name": skill_name,
                    "category": item.get("category") or "fachlich",
                    "level": item.get("level", 3),
                    "years_experience": item.get("years_experience"),
                    "last_used_year": item.get("last_used_year"),
                }
            else:
                continue

            if not skill_name:
                continue

            key = skill_name.lower()
            if key in existing_skill_names:
                continue
            sid = _db.add_skill(skill_data)
            if sid:
                existing_skill_names.add(key)
                added += 1

        if added:
            applied["skills"] = added

    conn.execute(
        "UPDATE extraction_history SET applied_fields=?, status=?, completed_at=? WHERE id=? AND profile_id=?",
        (
            json.dumps(applied, ensure_ascii=False),
            "manuell_korrigiert",
            now,
            extraction["id"],
            profile["id"],
        ),
    )
    conn.commit()
    _db.update_document_extraction_status(doc_id, "basis_analysiert")

    return {"status": "ok", "extraction_id": extraction["id"], "angewendet": applied}


@app.post("/api/browse-directory")
async def api_browse_directory(request: Request):
    """Browse directories for folder import. Returns subdirectories and file counts."""
    data = await request.json()
    dir_path = data.get("path", "")

    if not dir_path:
        import platform
        home = Path.home()
        if platform.system() == "Windows":
            drives = []
            for letter in "CDEFGHIJ":
                p = Path(f"{letter}:\\")
                if p.exists():
                    drives.append({"name": f"{letter}:\\", "path": str(p), "type": "drive"})
            return {"entries": drives, "current": "", "parent": "",
                    "suggestions": [
                        {"name": "Eigene Dateien", "path": str(home / "Documents")},
                        {"name": "Desktop", "path": str(home / "Desktop")},
                        {"name": "Downloads", "path": str(home / "Downloads")},
                    ]}
        else:
            return {"entries": [
                {"name": "Home", "path": str(home), "type": "dir"},
                {"name": "/tmp", "path": "/tmp", "type": "dir"},
            ], "current": "", "parent": "",
                    "suggestions": [
                        {"name": "Dokumente", "path": str(home / "Documents")},
                        {"name": "Downloads", "path": str(home / "Downloads")},
                    ]}

    folder = Path(dir_path).resolve()
    if _is_blocked_path(dir_path, folder):
        return JSONResponse({"error": "Zugriff auf Systemverzeichnisse nicht erlaubt"}, status_code=403)
    if not folder.exists() or not folder.is_dir():
        return JSONResponse({"error": f"Verzeichnis nicht gefunden: {dir_path}"}, status_code=404)

    entries = []
    supported = {".pdf", ".docx", ".doc", ".txt", ".md", ".csv", ".json",
                 ".xml", ".rtf",
                 # v1.7.35 (#833)
                 ".pptx", ".xlsx", ".xlsm", ".odt", ".odp", ".ods"}
    file_count = 0
    try:
        for item in sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            if item.name.startswith("."):
                continue
            if item.is_dir():
                entries.append({"name": item.name, "path": str(item), "type": "dir"})
            elif item.suffix.lower() in supported:
                file_count += 1
                entries.append({"name": item.name, "path": str(item), "type": "file",
                                "size": item.stat().st_size})
    except PermissionError:
        return JSONResponse({"error": "Zugriff verweigert"}, status_code=403)

    parent = str(folder.parent) if folder.parent != folder else ""
    return {
        "entries": entries[:200],
        "current": str(folder),
        "parent": parent,
        "file_count": file_count,
        "total_entries": len(entries),
    }


def _import_dublette(content_hash: str, dateiname: str) -> bool:
    """Gibt es im aktiven Profil schon ein Dokument mit diesem Inhalt?

    #1099: Neben `content_hash` (seit #570 beim Upload gesetzt) werden
    Alteintraege ohne Hash mit gleichem Dateinamen ueber ihre Datei
    verglichen — sonst legte der erste Import nach dem Update alles, was
    frueher importiert wurde, noch einmal an. Ein Treffer traegt danach
    seinen Hash, der naechste Vergleich ist billig."""
    pid = _get_active_profile_id() if _db else None
    if not pid:
        return False
    conn = _db.connect()
    if conn.execute(
            "SELECT 1 FROM documents WHERE content_hash=? AND profile_id=? LIMIT 1",
            (content_hash, pid)).fetchone():
        return True
    for row in conn.execute(
            "SELECT id, filepath FROM documents WHERE profile_id=? "
            "AND (content_hash IS NULL OR content_hash='') AND filename=?",
            (pid, dateiname)).fetchall():
        if row["filepath"] and _dateiablage.inhalt_hash(row["filepath"]) == content_hash:
            conn.execute("UPDATE documents SET content_hash=? WHERE id=?",
                         (content_hash, row["id"]))
            conn.commit()
            return True
    return False


@app.post("/api/documents/import-folder")
async def api_import_folder(request: Request):
    data = await request.json()
    # v1.7.147 (#1143): 150 PDFs lesen und kopieren dauerte 5,7 s, in denen
    # das Dashboard nicht antwortete - die Arbeit laeuft im Thread-Pool.
    return await run_in_threadpool(_import_folder, data)


def _import_folder(data: dict):
    folder_path = data.get("folder_path", "")
    if not folder_path:
        return JSONResponse({"error": "Kein Ordnerpfad angegeben"}, status_code=400)

    folder = Path(folder_path).resolve()
    # Security: block obvious system paths
    if _is_blocked_path(folder_path, folder):
        return JSONResponse({"error": "Zugriff auf Systemverzeichnisse nicht erlaubt"}, status_code=403)
    if not folder.exists() or not folder.is_dir():
        return JSONResponse({"error": f"Ordner nicht gefunden: {folder_path}"}, status_code=404)

    doc_dir = _get_active_profile_document_dir()

    import_apps = data.get("import_applications", True)
    import_docs = data.get("import_documents", True)
    recursive = data.get("recursive", False)

    files_found = 0
    docs_imported = 0
    apps_found = 0
    skipped_files = 0
    skipped_duplicates = 0
    auto_linked_documents = 0
    warnings = []
    supported = (".pdf", ".docx", ".doc", ".txt", ".md", ".csv", ".json",
                 ".xml", ".rtf", ".msg", ".eml",
                 # v1.7.35 (#833): bisher fielen diese still durch
                 ".pptx", ".xlsx", ".xlsm", ".odt", ".odp", ".ods")

    file_iter = folder.rglob("*") if recursive else folder.glob("*")
    for fpath in file_iter:
        if not fpath.is_file() or fpath.suffix.lower() not in supported:
            continue
        # Skip Word temp files (~$...)
        if fpath.name.startswith("~$"):
            continue
        files_found += 1

        # #1099: Dublette ueber den INHALT, wie beim Upload (#570). Ein
        # zweiter Import desselben Ordners legt nichts noch einmal an —
        # auch keine Bewerbung aus dem Ordnernamen.
        content_hash = None
        if import_docs:
            content_hash = _dateiablage.inhalt_hash(fpath)
            if content_hash and _import_dublette(content_hash, fpath.name):
                skipped_duplicates += 1
                continue

        extracted = ""
        email_context = None
        ocr_info = None
        fname = fpath.name.lower()
        try:
            extracted, email_context, ocr_info = _extract_document_text(fpath)
            # E19: Scan ohne OCR-Komponente — einmalig als Warnung fuehren
            if ocr_info and ocr_info.get("ocr") == "erforderlich":
                hint = ("Scan ohne Text-Ebene — OCR-Komponente fehlt "
                        "(Einstellungen › Erweiterungen)")
                if not any(hint in w for w in warnings):
                    warnings.append(f"{fpath.name}: {hint}")
            # v1.7.35 (#833): auch der Ordner-Import sagt jetzt, wenn eine
            # Datei nichts hergibt. Vorher lief sie stumm durch.
            if ocr_info and ocr_info.get("format") in ("leer", "nicht_unterstuetzt"):
                warnings.append(f"{fpath.name}: {ocr_info.get('grund', '')}")
        except ImportError as exc:
            warnings.append(f"{fpath.name}: {exc}")
            skipped_files += 1
            logger.warning("Import: E-Mail-Parsing nicht verfuegbar fuer %s: %s", fpath.name, exc)
            continue
        except Exception as e:
            if fname.endswith((".msg", ".eml")):
                warnings.append(f"{fpath.name}: E-Mail konnte nicht gelesen werden ({e})")
                skipped_files += 1
                logger.warning("Import: E-Mail-Parsing fehlgeschlagen fuer %s: %s", fpath.name, e)
                continue
            logger.warning("Import: Text extraction failed for %s: %s", fpath.name, e)

        # Determine doc type from filename (use shared _detect_doc_type)
        doc_type = _detect_doc_type(fpath.name, extracted) or "sonstiges"

        if import_docs:
            # #1099: jede Datei bekommt ihre EIGENE Kopie mit freiem Namen
            # (FirmaA/Anschreiben.pdf und FirmaB/Anschreiben.pdf sind zwei
            # Dateien). Scheitert das Kopieren, entsteht kein Eintrag — ein
            # Eintrag auf das Original im Ordner des Nutzers wuerde beim
            # Loeschen genau dieses Original treffen.
            import shutil
            dest = _dateiablage.eindeutiges_ziel(
                doc_dir, _sanitize_upload_filename(fpath.name))
            try:
                shutil.copy2(str(fpath), str(dest))
            except Exception as exc:
                warnings.append(
                    f"{fpath.name}: nicht importiert, die Datei ließ sich "
                    f"nicht in den PBP-Datenordner kopieren ({exc})")
                skipped_files += 1
                logger.warning("Import: Kopieren fehlgeschlagen fuer %s: %s", fpath, exc)
                continue

            did = _db.add_document({
                "filename": fpath.name,
                "filepath": str(dest),
                "doc_type": doc_type,
                "extracted_text": extracted,
                "linked_application_id": (email_context or {}).get("match_application_id"),
                "content_hash": content_hash,
            })
            if email_context and email_context.get("match_application_id"):
                try:
                    _db.link_document_to_application(did, email_context["match_application_id"])
                    auto_linked_documents += 1
                except Exception as exc:
                    logger.warning("Import: Dokument %s konnte nicht mit Bewerbung verknuepft werden: %s", fpath.name, exc)
            if fname.endswith((".msg", ".eml")) and extracted.strip():
                _db.update_document_extraction_status(did, "basis_analysiert")
            # v1.7.0-beta.80 (#643/#657 Phase 3): Rauschen-Heuristik
            # Reine Notification-Mails (LinkedIn-/XING-Digest, Mail-Robot)
            # direkt auf lifecycle=archiviert setzen — verhindert dass sie
            # ueberhaupt erst im Analyse-Plan auftauchen.
            if email_context and email_context.get("is_pure_notification"):
                try:
                    _db.update_document_lifecycle(did, "archiviert")
                except Exception as exc:
                    logger.debug(
                        "Rauschen-Archivierung fehlgeschlagen fuer %s: %s",
                        did, exc,
                    )
            docs_imported += 1

        # Try to detect applications from folder structure
        if import_apps and doc_type == "anschreiben":
            parent = fpath.parent.name
            if parent and parent != folder.name:
                _db.add_application({
                    "title": parent,
                    "company": parent,
                    "status": "beworben",
                    "notes": f"Importiert aus: {fpath}",
                })
                apps_found += 1

    return {
        "status": "ok",
        "files_found": files_found,
        "documents_imported": docs_imported,
        "applications_found": apps_found,
        "skipped_files": skipped_files,
        "skipped_duplicates": skipped_duplicates,
        "auto_linked_documents": auto_linked_documents,
        "warning_count": len(warnings),
        "warnings": warnings,
    }


@app.get("/api/cv/generate")
def api_generate_cv(format: str = "text"):
    """Generate a Master-CV from profile data."""
    profile = _db.get_profile()
    if not profile:
        return JSONResponse({"error": "Kein Profil vorhanden"}, status_code=404)

    lines = []
    lines.append(f"{'='*60}")
    lines.append(f"LEBENSLAUF")
    lines.append(f"{'='*60}")
    lines.append("")

    # Personal data
    lines.append("PERSOENLICHE DATEN")
    lines.append(f"  Name:     {profile.get('name', '')}")
    if profile.get('address'): lines.append(f"  Adresse:  {profile['address']}")
    if profile.get('plz') or profile.get('city'):
        plz = profile.get('plz') or ''
        city = profile.get('city') or ''
        lines.append(f"  Ort:      {f'{plz} ' if plz else ''}{city}".rstrip())
    if profile.get('phone'): lines.append(f"  Telefon:  {profile['phone']}")
    if profile.get('email'): lines.append(f"  E-Mail:   {profile['email']}")
    lines.append("")

    # Summary
    if profile.get('summary'):
        lines.append("PROFIL / ZUSAMMENFASSUNG")
        lines.append(f"  {profile['summary']}")
        lines.append("")

    # Skills grouped by category
    skills = profile.get('skills', [])
    if skills:
        lines.append("KOMPETENZEN")
        cats = {}
        for s in skills:
            cat = s.get('category', 'sonstiges')
            cats.setdefault(cat, []).append(s)
        cat_labels = {'fachlich': 'Fachlich', 'tool': 'Tools/Software', 'methodisch': 'Methodisch',
                      'soft_skill': 'Soft Skills', 'sprache': 'Sprachen'}
        for cat, items in cats.items():
            skill_strs = []
            for s in items:
                entry = s['name']
                if s.get('years_experience'):
                    entry += f" ({s['years_experience']}J)"
                skill_strs.append(entry)
            lines.append(f"  {cat_labels.get(cat, cat)}: {', '.join(skill_strs)}")
        lines.append("")

    # Work experience
    positions = profile.get('positions', [])
    if positions:
        lines.append("BERUFSERFAHRUNG")
        for pos in positions:
            period = f"{pos.get('start_date', '?')} - {'heute' if pos.get('is_current') else pos.get('end_date', '?')}"
            lines.append(f"  {pos.get('title', '')} | {pos.get('company', '')} | {period}")
            if pos.get('employment_type'):
                lines.append(f"    Typ: {pos['employment_type']}")
            if pos.get('industry'):
                lines.append(f"    Branche: {pos['industry']}")
            if pos.get('tasks'):
                lines.append(f"    Aufgaben: {pos['tasks']}")
            if pos.get('achievements'):
                lines.append(f"    Erfolge: {pos['achievements']}")
            if pos.get('technologies'):
                lines.append(f"    Technologien: {pos['technologies']}")

            # Projects
            for pr in pos.get('projects', []):
                lines.append(f"    --- Projekt: {pr.get('name', '')} ---")
                if pr.get('role'): lines.append(f"      Rolle: {pr['role']}")
                if pr.get('duration'): lines.append(f"      Dauer: {pr['duration']}")
                if pr.get('description'): lines.append(f"      {pr['description']}")
                if pr.get('situation'): lines.append(f"      S: {pr['situation']}")
                if pr.get('task'): lines.append(f"      T: {pr['task']}")
                if pr.get('action'): lines.append(f"      A: {pr['action']}")
                if pr.get('result'): lines.append(f"      R: {pr['result']}")
                if pr.get('technologies'): lines.append(f"      Tech: {pr['technologies']}")
            lines.append("")

    # Education
    education = profile.get('education', [])
    if education:
        lines.append("AUSBILDUNG")
        for ed in education:
            start = ed.get('start_date') or ''
            end = ed.get('end_date') or ''
            period = f" | {start} - {end}" if start or end else ""
            lines.append(f"  {ed.get('degree', '')} {ed.get('field_of_study', '')} | {ed.get('institution', '')}{period}")
            if ed.get('grade'): lines.append(f"    Note: {ed['grade']}")
            if ed.get('description'): lines.append(f"    {ed['description']}")
        lines.append("")

    # Informal notes
    if profile.get('informal_notes'):
        lines.append("PERSOENLICHE NOTIZEN (nicht im CV)")
        lines.append(f"  {profile['informal_notes']}")

    cv_text = "\n".join(lines)
    return {"cv_text": cv_text, "line_count": len(lines)}


@app.get("/api/application/{app_id}/timeline")
def api_application_timeline(app_id: str):
    """Get full event timeline for an application with job details and documents."""
    profile_id = _get_active_profile_id()
    app_row = _get_application_row_for_active_profile(app_id)
    if not profile_id or not app_row:
        return JSONResponse({"error": "Bewerbung nicht gefunden"}, status_code=404)
    conn = _db.connect()
    events = _uhr.nach_zeit([dict(r) for r in conn.execute(
        "SELECT * FROM application_events WHERE application_id = ? ORDER BY event_date DESC",
        (app_id,)
    ).fetchall()], rueckwaerts=True)  # #1386: nach Zeitpunkt, nicht nach Text
    application = _db._serialize_application_row(app_row) if hasattr(_db, '_serialize_application_row') else dict(app_row)

    # Enrich with job details if linked
    job = None
    if application.get("job_hash"):
        job = _db.get_job(application["job_hash"])
        # C96 (#1087 C1): die Timeline zeigte den gespeicherten Wert ohne
        # Regler — dieselben Punkte wie Karte und Dashboard.
        if job:
            from .services import punkte as _punkte
            _punkte.anreichern(_db, [job])

    # Get linked documents
    documents = _db.get_documents_for_application(app_id, profile_id=profile_id)

    # #313: Emails und Meetings als Timeline-Einträge einfügen
    emails = _db.get_emails_for_application(app_id, profile_id=profile_id) if hasattr(_db, 'get_emails_for_application') else []
    meetings = _db.get_meetings_for_application(app_id, profile_id=profile_id) if hasattr(_db, 'get_meetings_for_application') else []

    # Unified timeline: events + emails + meetings chronologisch
    unified_timeline = list(events)
    for email in emails:
        unified_timeline.append({
            "id": email.get("id"),
            "event_type": "email",
            "event_date": email.get("received_at") or email.get("created_at", ""),
            "description": f"E-Mail: {email.get('subject', '(Kein Betreff)')}",
            "details": email.get("sender", ""),
            "_source": "email",
            "_email_id": email.get("id"),
        })
    for meeting in meetings:
        unified_timeline.append({
            "id": meeting.get("id"),
            "event_type": "meeting",
            "event_date": meeting.get("meeting_date", ""),
            "description": f"Termin: {meeting.get('title', 'Termin')}",
            "details": f"{meeting.get('location', '')} {meeting.get('platform', '')}".strip(),
            "_source": "meeting",
            "_meeting_id": meeting.get("id"),
        })
    # Chronologisch sortieren (neueste zuerst)
    unified_timeline.sort(key=lambda e: e.get("event_date", ""), reverse=True)

    # #673: strukturierte Recherchen (research_notes-Tabelle, alle Kategorien)
    recherchen = []
    try:
        recherchen = _db.get_research_notes(
            bewerbung_id=app_id, job_hash=application.get("job_hash"))
    except Exception:
        recherchen = []

    return {
        "application": application,
        "events": events,
        "unified_timeline": unified_timeline,
        "job": job,
        "documents": documents,
        "emails": emails,
        "meetings": meetings,
        "recherchen": recherchen,
    }


def _build_application_print_html(app_id: str) -> str | None:
    """Baut das HTML-Protokoll fuer eine Bewerbung (#313 / beta.28).

    Liefert None, wenn die Bewerbung nicht zum aktiven Profil gehoert.
    Wird genutzt von:
      - /api/application/{id}/timeline/print (HTML-Anzeige, beta.28)
      - /api/application/{id}/export.zip (ZIP-Inhalt, beta.31)
    """
    from html import escape as _esc
    profile_id = _get_active_profile_id()
    app_row = _get_application_row_for_active_profile(app_id)
    if not profile_id or not app_row:
        return None
    return _render_application_print_html(app_id, app_row, profile_id, _esc)


def _render_application_print_html(app_id, app_row, profile_id, _esc):
    """Eigentlicher HTML-Renderer (beta.28 Protokoll, refaktoriert beta.31).

    Wurde aus api_application_timeline_print extrahiert, damit der ZIP-
    Endpoint denselben Code wiederverwenden kann.
    """
    conn = _db.connect()
    app_data = dict(app_row)

    events = _uhr.nach_zeit([dict(r) for r in conn.execute(
        "SELECT * FROM application_events WHERE application_id = ? ORDER BY event_date ASC",
        (app_id,)
    ).fetchall()])  # #1386
    emails = _db.get_emails_for_application(app_id, profile_id=profile_id) if hasattr(_db, 'get_emails_for_application') else []
    meetings = _db.get_meetings_for_application(app_id, profile_id=profile_id) if hasattr(_db, 'get_meetings_for_application') else []
    documents = _db.get_documents_for_application(app_id, profile_id=profile_id)
    job = None
    if app_data.get("job_hash"):
        job_row = conn.execute(
            "SELECT * FROM jobs WHERE hash=?", (app_data["job_hash"],)
        ).fetchone()
        if job_row:
            job = dict(job_row)

    # ── Statistik-Block ─────────────────────────────────────────────
    from datetime import datetime as _dt
    today = _dt.now()

    def _parse_date(s):
        if not s:
            return None
        try:
            return _dt.fromisoformat(s.replace(" ", "T")[:19])
        except Exception:
            try:
                return _dt.fromisoformat(s[:10])
            except Exception:
                return None

    applied_dt = _parse_date(app_data.get("applied_at"))
    days_since_applied = (today - applied_dt).days if applied_dt else None

    # Reaktionszeit: erste eingehende E-Mail nach Bewerbung oder erstes
    # Status-Wechsel-Event (eingangsbestaetigung/interview).
    first_response_dt = None
    for em in sorted(emails, key=lambda x: x.get("received_at") or x.get("sent_date") or ""):
        if em.get("direction") == "eingang":
            d = _parse_date(em.get("received_at") or em.get("sent_date"))
            if d and (not applied_dt or d >= applied_dt):
                first_response_dt = d
                break
    if not first_response_dt:
        for ev in events:
            if ev.get("status") in ("eingangsbestaetigung", "interview", "zweitgespraech",
                                     "abgelehnt", "angebot"):
                d = _parse_date(ev.get("event_date"))
                if d and (not applied_dt or d >= applied_dt):
                    first_response_dt = d
                    break
    response_days = (first_response_dt - applied_dt).days if (first_response_dt and applied_dt) else None

    # Letzte Aktivitaet
    last_activity_candidates = []
    for ev in events:
        d = _parse_date(ev.get("event_date"))
        if d: last_activity_candidates.append(d)
    for em in emails:
        d = _parse_date(em.get("received_at") or em.get("sent_date"))
        if d: last_activity_candidates.append(d)
    for m in meetings:
        d = _parse_date(m.get("meeting_date"))
        if d: last_activity_candidates.append(d)
    last_activity = max(last_activity_candidates) if last_activity_candidates else None
    days_since_activity = (today - last_activity).days if last_activity else None

    # Status-Historie nur Status-Wechsel-Events
    status_changes = [
        e for e in events
        if e.get("status") and e.get("status") not in ("notiz", "")
    ]
    # E-Mail-Direction-Aufschluesselung
    emails_in = [em for em in emails if em.get("direction") == "eingang"]
    emails_out = [em for em in emails if em.get("direction") == "ausgang"]
    # Notizen separat
    notes = [e for e in events if e.get("status") == "notiz" or (e.get("notes") and not e.get("status"))]

    # Build unified chronological entries (kompletter Zeitstrahl)
    # #1417 T2: das Blatt geht in die Mappe zum Gespraech — Woerter statt
    # Schluessel, deutsches Datum, Gehalt mit Tausenderpunkt und Waehrung.
    from .services.anzeigenamen import (
        bewerbungsart_text, datum_text, gehalt_text, quelle_text, status_text, tage_text,
    )

    def _notiz(e):
        # Aeltere Eintraege tragen die Umschrift aus der Datenbank.
        import re as _re
        return _re.sub(r"^Dokument verkn(?:ue|ü)pft", "Dokument verknüpft",
                       e.get("notes") or e.get("description") or "")

    entries = []
    for e in events:
        entries.append({
            "date": e.get("event_date", ""),
            "type": "Status" if e.get("status") and e.get("status") != "notiz" else "Notiz",
            "text": (f"{status_text(e.get('status'))}: " if e.get("status") and e.get("status") != "notiz" else "") + _notiz(e),
        })
    for em in emails:
        direction = "Eingehend" if em.get("direction") == "eingang" else "Ausgehend"
        entries.append({
            "date": em.get("received_at") or em.get("sent_date", ""),
            "type": f"E-Mail ({direction})",
            "text": f"{em.get('subject', '(Kein Betreff)')} — {em.get('sender', '') if em.get('direction')=='eingang' else em.get('recipients', '')}",
        })
    for m in meetings:
        entries.append({
            "date": m.get("meeting_date", ""),
            "type": "Termin",
            "text": f"{m.get('title', 'Termin')}" + (f" ({m.get('platform', '')})" if m.get('platform') else ""),
        })
    entries.sort(key=lambda x: x["date"])

    # ── HTML rendern ────────────────────────────────────────────────
    title = _esc(str(app_data.get("title", "Bewerbung")))
    company = _esc(str(app_data.get("company", "")))
    status = _esc(status_text(app_data.get("status", "")))
    applied_at = app_data.get("applied_at", "")
    from .services.web_adresse import web_adresse_oder_leer  # v1.7.145
    url = _esc(web_adresse_oder_leer(
        app_data.get("url") or (job.get("url") if job else "") or ""))

    def _stat(label, value, hint=None):
        return f"""<div class="stat"><div class="stat-label">{_esc(label)}</div><div class="stat-value">{_esc(str(value))}</div>{f'<div class="stat-hint">{_esc(hint)}</div>' if hint else ''}</div>"""

    stats_blocks = [
        _stat("Bewerbung gesendet", datum_text(applied_at) if applied_at else "—",
              f"vor {tage_text(days_since_applied)}" if days_since_applied is not None else None),
        _stat("Letzte Aktivität", last_activity.strftime("%d.%m.%Y") if last_activity else "—",
              f"vor {tage_text(days_since_activity)}" if days_since_activity is not None else None),
        _stat("Reaktionszeit", tage_text(response_days) if response_days is not None else "Noch keine Reaktion",
              first_response_dt.strftime("%d.%m.%Y") if first_response_dt else None),
        _stat("Aktueller Status", status, None),
        _stat("Status-Wechsel", str(len(status_changes))),
        _stat("E-Mails", f"{len(emails)} ({len(emails_in)} ein, {len(emails_out)} aus)"),
        _stat("Termine", str(len(meetings))),
        _stat("Dokumente", str(len(documents))),
        _stat("Notizen", str(len(notes))),
        _stat("Einträge im Verlauf", str(len(entries))),
    ]

    stats_html = '<div class="stat-grid">' + "".join(stats_blocks) + "</div>"

    # Status-Historie
    history_html = ""
    if status_changes:
        history_html = "<h2>Status-Historie</h2><ol class='status-history'>"
        for ev in status_changes:
            d = datum_text(ev.get("event_date", "")) or "—"
            st = _esc(status_text(ev.get("status", "")))
            note = _esc(_notiz(ev))
            history_html += f"<li><strong>{d}</strong> — <span class='badge'>{st}</span>"
            if note:
                history_html += f"<div class='note-text'>{note}</div>"
            history_html += "</li>"
        history_html += "</ol>"

    # Chronologie (komplett)
    rows_html = ""
    for e in entries:
        rows_html += f"<tr><td class='date-col'>{_esc(datum_text(e['date']) if e['date'] else '-')}</td><td><strong>{_esc(e['type'])}</strong></td><td>{_esc(e['text'])}</td></tr>\n"

    # E-Mails-Block
    emails_html = ""
    if emails:
        emails_html = "<h2>E-Mail-Korrespondenz</h2><table><tr><th>Datum</th><th>Richtung</th><th>Von / An</th><th>Betreff</th></tr>"
        for em in sorted(emails, key=lambda x: x.get("received_at") or x.get("sent_date") or ""):
            d = datum_text(em.get("received_at") or em.get("sent_date") or "")
            direction = "Eingehend" if em.get("direction") == "eingang" else "Ausgehend"
            partner = em.get("sender") if em.get("direction") == "eingang" else em.get("recipients")
            emails_html += f"<tr><td class='date-col'>{_esc(d)}</td><td>{_esc(direction)}</td><td>{_esc(partner or '')}</td><td>{_esc(em.get('subject') or '(Kein Betreff)')}</td></tr>"
        emails_html += "</table>"

    # Termine-Block
    meetings_html = ""
    if meetings:
        meetings_html = "<h2>Termine</h2><table><tr><th>Datum</th><th>Titel</th><th>Plattform</th></tr>"
        for m in sorted(meetings, key=lambda x: x.get("meeting_date") or ""):
            d = datum_text(m.get("meeting_date") or "")
            meetings_html += f"<tr><td class='date-col'>{_esc(d)}</td><td>{_esc(m.get('title') or 'Termin')}</td><td>{_esc(m.get('platform') or '—')}</td></tr>"
        meetings_html += "</table>"

    # Dokumente-Block
    docs_html = ""
    if documents:
        docs_html = "<h2>Verknüpfte Dokumente</h2><table><tr><th>Datei</th><th>Typ</th><th>Hinzugefügt</th></tr>"
        for d in documents:
            created = datum_text(d.get("created_at") or "")
            docs_html += f"<tr><td>{_esc(d.get('filename') or '')}</td><td>{_esc(_document_type_label(d.get('doc_type')) if d.get('doc_type') else '—')}</td><td class='date-col'>{_esc(created)}</td></tr>"
        docs_html += "</table>"

    # Notizen-Block
    notes_html = ""
    if notes:
        notes_html = "<h2>Notizen</h2><div class='notes'>"
        for n in notes:
            d = datum_text(n.get("event_date") or "")
            text = _esc(_notiz(n))
            notes_html += f"<div class='note'><div class='note-date'>{d}</div><div class='note-text'>{text}</div></div>"
        notes_html += "</div>"

    # Stelle-Block
    job_html = ""
    if job or url:
        job_html = "<h2>Stelle</h2><dl class='kv'>"
        if job and job.get("location"):
            job_html += f"<dt>Standort</dt><dd>{_esc(job['location'])}</dd>"
        if job and job.get("source"):
            job_html += f"<dt>Quelle</dt><dd>{_esc(quelle_text(job['source']))}</dd>"
        if job and job.get("salary_min"):
            sal = gehalt_text(job.get("salary_min"), job.get("salary_max"))
            job_html += f"<dt>Gehalt</dt><dd>{_esc(sal)}</dd>"
        if url:
            job_html += f"<dt>Link</dt><dd><a href='{url}'>{url[:80]}</a></dd>"
        contact_partner = app_data.get("ansprechpartner") or ""
        contact_email = app_data.get("kontakt_email") or ""
        if contact_partner or contact_email:
            # Ohne Backslash im f-String-Ausdruck: der ist erst ab Python 3.12
            # erlaubt, und unter 3.11 startete das Dashboard sonst gar nicht.
            mail_link = (
                f' — <a href="mailto:{_esc(contact_email)}">{_esc(contact_email)}</a>'
                if contact_email else ""
            )
            job_html += f"<dt>Ansprechpartner</dt><dd>{_esc(contact_partner)}{mail_link}</dd>"
        if app_data.get("bewerbungsart"):
            job_html += f"<dt>Bewerbungsart</dt><dd>{_esc(bewerbungsart_text(app_data['bewerbungsart']))}</dd>"
        if app_data.get("lebenslauf_variante"):
            job_html += f"<dt>Lebenslauf</dt><dd>{_esc(app_data['lebenslauf_variante'])}</dd>"
        job_html += "</dl>"

    html = f"""<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="utf-8">
<title>Bewerbungsprotokoll — {title} bei {company}</title>
<style>
* {{ box-sizing: border-box; }}
body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
       max-width: 880px; margin: 0 auto; padding: 2rem; color: #2a2a2a; line-height: 1.45; }}
header {{ border-bottom: 3px solid #2c5282; padding-bottom: 1rem; margin-bottom: 1.2rem; }}
h1 {{ font-size: 1.55rem; margin: 0 0 0.3rem; color: #1a365d; }}
h2 {{ font-size: 1.1rem; margin-top: 1.8rem; margin-bottom: 0.6rem;
      border-bottom: 1px solid #cbd5e0; padding-bottom: 0.25rem; color: #2c5282; }}
.subtitle {{ color: #4a5568; font-size: 1rem; }}
.meta {{ color: #718096; font-size: 0.85rem; margin-top: 0.4rem; }}
.stat-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(160px, 1fr));
              gap: 0.6rem; margin: 0.8rem 0 1.2rem; }}
.stat {{ background: #f7fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 0.6rem 0.8rem; }}
.stat-label {{ font-size: 0.7rem; text-transform: uppercase; letter-spacing: 0.05em;
               color: #718096; margin-bottom: 0.2rem; }}
.stat-value {{ font-size: 1.05rem; font-weight: 600; color: #2d3748; }}
.stat-hint {{ font-size: 0.72rem; color: rgb(160 174 192); margin-top: 0.15rem; }}
table {{ width: 100%; border-collapse: collapse; font-size: 0.85rem; margin-top: 0.4rem; }}
th, td {{ text-align: left; padding: 0.5rem 0.7rem; border-bottom: 1px solid #edf2f7; vertical-align: top; }}
th {{ background: #edf2f7; font-weight: 600; color: #2d3748; font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.04em; }}
.date-col {{ white-space: nowrap; color: #718096; font-variant-numeric: tabular-nums; width: 1%; }}
ol.status-history {{ list-style: none; padding-left: 0; counter-reset: step; }}
ol.status-history li {{ counter-increment: step; padding: 0.5rem 0; border-bottom: 1px solid #edf2f7; }}
ol.status-history li::before {{ content: counter(step); display: inline-block;
       width: 1.6rem; height: 1.6rem; line-height: 1.6rem; text-align: center;
       background: #2c5282; color: white; border-radius: 50%; margin-right: 0.6rem;
       font-size: 0.75rem; font-weight: 600; }}
.badge {{ display: inline-block; padding: 0.15rem 0.5rem; background: #ebf8ff; color: #2c5282;
          border-radius: 4px; font-size: 0.78rem; font-weight: 500; }}
.note-text {{ margin-top: 0.3rem; margin-left: 2.2rem; color: #4a5568; font-style: italic; font-size: 0.85rem; }}
.notes .note {{ background: #fffaf0; border-left: 3px solid #ed8936; padding: 0.5rem 0.8rem; margin-bottom: 0.6rem; border-radius: 0 4px 4px 0; }}
.notes .note-date {{ font-size: 0.75rem; color: rgb(160 174 192); margin-bottom: 0.2rem; font-variant-numeric: tabular-nums; }}
.notes .note-text {{ margin: 0; color: #2d3748; font-style: normal; font-size: 0.88rem; }}
dl.kv {{ display: grid; grid-template-columns: 9rem 1fr; gap: 0.4rem 1rem; margin: 0.5rem 0; }}
dl.kv dt {{ color: #718096; font-size: 0.85rem; }}
dl.kv dd {{ margin: 0; color: #2d3748; font-size: 0.9rem; }}
a {{ color: #3182ce; }}
.footer {{ margin-top: 2.5rem; font-size: 0.72rem; color: rgb(160 174 192);
           border-top: 1px solid #edf2f7; padding-top: 0.6rem; text-align: center; }}
@media print {{
  body {{ padding: 1cm; max-width: none; }}
  h2 {{ page-break-after: avoid; }}
  table, dl, .stat-grid {{ page-break-inside: avoid; }}
  .stat-grid {{ grid-template-columns: repeat(5, 1fr); }}
}}
</style>
</head>
<body>
<header>
  <h1>Bewerbungsprotokoll</h1>
  <p class="subtitle"><strong>{title}</strong> bei {company}</p>
  <p class="meta">Kennung {_esc(app_id[:8])} | Erstellt {datetime.now().strftime('%d.%m.%Y %H:%M')}</p>
</header>

<h2>Kennzahlen</h2>
{stats_html}

{job_html}

{history_html}

{emails_html}

{meetings_html}

{notes_html}

{docs_html}

<h2>Vollständige Chronologie ({len(entries)} {'Eintrag' if len(entries) == 1 else 'Einträge'})</h2>
<table>
<tr><th>Datum</th><th>Typ</th><th>Beschreibung</th></tr>
{rows_html if rows_html else '<tr><td colspan="3" style="text-align:center;color:rgb(160 174 192);">Keine Einträge.</td></tr>'}
</table>

<div class="footer">Erstellt von PBP Bewerbungs-Assistent — {datetime.now().strftime('%d.%m.%Y %H:%M')}</div>
</body>
</html>"""

    return html


@app.get("/api/application/{app_id}/timeline/print")
def api_application_timeline_print(app_id: str):
    """Druckbare HTML-Seite des Bewerbungsprotokolls (#313 / beta.28)."""
    html = _build_application_print_html(app_id)
    if html is None:
        return JSONResponse({"error": "Bewerbung nicht gefunden"}, status_code=404)
    from starlette.responses import HTMLResponse
    return HTMLResponse(content=html)


@app.get("/api/application/{app_id}/export.zip")
def api_application_export_zip(
    app_id: str,
    dokumente: int = 1,
    mails: int = 1,
    pdf: int = 0,
):
    """Vollstaendiger Bewerbungs-Export als ZIP (#474 / beta.31).

    Ersetzt das urspruenglich angedachte "Ordner pro Bewerbung"-Feature
    aus #474: statt das Dateisystem zu reorganisieren, packt PBP auf
    Knopfdruck alles zusammen, was zu einer Bewerbung gehoert:

    Phase 1 (immer dabei):
      - 00_INHALT.md          — Uebersicht des ZIP-Inhalts
      - 01_Bewerbungsprotokoll.html
      - 02_Stellenanzeige.html
      - 03_Notizen.md
      - 04_Termine.ics        — importierbar in Outlook/Thunderbird/Apple Calendar
      - 05_Mail-Verlauf.md    — strukturierte Zusammenfassung

    Phase 2 (optional via Query-Params):
      - dokumente/<file>      — Original-Files (default an, ?dokumente=0 abschalten)
      - mails/<file>          — Original .eml/.msg falls vorhanden (default an)
      - 01_Bewerbungsprotokoll.pdf — Playwright-PDF zusaetzlich (?pdf=1)
    """
    import io, zipfile, re as _re
    from html import escape as _esc
    from datetime import datetime as _dt
    from pathlib import Path as _Path

    profile_id = _get_active_profile_id()
    app_row = _get_application_row_for_active_profile(app_id)
    if not profile_id or not app_row:
        return JSONResponse({"error": "Bewerbung nicht gefunden"}, status_code=404)
    app_data = dict(app_row)

    # Daten zusammensammeln
    conn = _db.connect()
    events = _uhr.nach_zeit([dict(r) for r in conn.execute(
        "SELECT * FROM application_events WHERE application_id=? ORDER BY event_date ASC",
        (app_id,)
    ).fetchall()])  # #1386
    emails = (
        _db.get_emails_for_application(app_id, profile_id=profile_id)
        if hasattr(_db, "get_emails_for_application") else []
    )
    meetings = (
        _db.get_meetings_for_application(app_id, profile_id=profile_id)
        if hasattr(_db, "get_meetings_for_application") else []
    )
    documents = _db.get_documents_for_application(app_id, profile_id=profile_id)
    job = None
    if app_data.get("job_hash"):
        row = conn.execute("SELECT * FROM jobs WHERE hash=?", (app_data["job_hash"],)).fetchone()
        if row:
            job = dict(row)

    # Slug fuer Datei-Namen
    def _slug(s, maxlen=40):
        s = (s or "").strip()
        s = _re.sub(r"[^\w\s-]", "", s, flags=_re.U)
        s = _re.sub(r"\s+", "-", s)
        return s[:maxlen] or "bewerbung"

    applied_at = (app_data.get("applied_at") or "")[:10]
    folder_slug = f"{applied_at}_{_slug(app_data.get('company'))}_{_slug(app_data.get('title'))}__{app_id[:8]}"
    folder_slug = folder_slug.strip("_-")

    # 01: Bewerbungsprotokoll-HTML
    bericht_html = _render_application_print_html(app_id, app_row, profile_id, _esc)

    # 02: Stellenanzeige als HTML
    stelle_html = _render_stelle_html(app_data, job, _esc)

    # 03: Notizen als Markdown
    notizen_md = _render_notes_md(app_data, events)

    # 04: Termine als ICS
    termine_ics = _render_termine_ics(app_data, meetings)

    # 05: Mail-Verlauf als Markdown
    mails_md = _render_mails_md(app_data, emails)

    # 00: Inhalt-Uebersicht
    inhalt_md = _render_inhalt_md(
        app_data, len(events), len(emails), len(meetings), len(documents),
        include_dokumente=bool(dokumente), include_mails=bool(mails),
        include_pdf=bool(pdf),
    )

    # ZIP zusammenbauen
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("00_INHALT.md", inhalt_md)
        zf.writestr("01_Bewerbungsprotokoll.html", bericht_html)
        zf.writestr("02_Stellenanzeige.html", stelle_html)
        zf.writestr("03_Notizen.md", notizen_md)
        zf.writestr("04_Termine.ics", termine_ics)
        zf.writestr("05_Mail-Verlauf.md", mails_md)

        # Phase 2: PDF via Playwright, falls angefordert
        if pdf:
            try:
                pdf_bytes = _render_html_to_pdf(bericht_html)
                if pdf_bytes:
                    zf.writestr("01_Bewerbungsprotokoll.pdf", pdf_bytes)
            except Exception as e:
                logger.warning("ZIP-Export: PDF-Konvertierung fehlgeschlagen: %s", e)

        # Phase 2: Original-Dokumente
        if dokumente:
            for d in documents:
                fp = d.get("filepath")
                if not fp:
                    continue
                src = _Path(fp)
                if not src.exists():
                    continue
                target = f"dokumente/{src.name}"
                try:
                    zf.write(src, target)
                except Exception as e:
                    logger.warning("ZIP-Export: Dokument %s konnte nicht gepackt werden: %s", src.name, e)

        # Phase 2: Original-Mail-Files
        if mails:
            for em in emails:
                fp = em.get("filepath")
                if not fp:
                    continue
                src = _Path(fp)
                if not src.exists():
                    continue
                target = f"mails/{src.name}"
                try:
                    zf.write(src, target)
                except Exception as e:
                    logger.warning("ZIP-Export: Mail %s konnte nicht gepackt werden: %s", src.name, e)

    buf.seek(0)
    from starlette.responses import StreamingResponse as _Stream
    filename = f"{folder_slug}.zip"
    return _Stream(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ── Helper fuer Bewerbungs-ZIP-Export (#474 / beta.31) ──────────────────

def _render_stelle_html(app_data: dict, job: dict | None, _esc) -> str:
    """Stellenanzeige als HTML (im ZIP)."""
    title = _esc(str(app_data.get("title", "")))
    company = _esc(str(app_data.get("company", "")))
    from .services.web_adresse import web_adresse_oder_leer  # v1.7.145
    url = _esc(web_adresse_oder_leer(
        app_data.get("url") or (job and job.get("url")) or ""))
    location = _esc(str((job and job.get("location")) or ""))
    description = (job and job.get("description")) or app_data.get("notes") or ""
    description_html = _esc(description).replace("\n", "<br>\n")
    return f"""<!DOCTYPE html>
<html lang="de"><head><meta charset="utf-8"><title>Stelle — {title} bei {company}</title>
<style>body{{font-family:-apple-system,Segoe UI,sans-serif;max-width:800px;margin:2rem auto;padding:1rem;line-height:1.5}}
h1{{font-size:1.5rem;margin-bottom:0.3rem}}.meta{{color:#666;margin-bottom:1.5rem}}</style></head>
<body><h1>{title}</h1><p class="meta"><strong>{company}</strong>{f" — {location}" if location else ""}
{f'<br><a href="{url}">{url}</a>' if url else ''}</p>
<section>{description_html or '<em>Keine Stellenbeschreibung gespeichert.</em>'}</section></body></html>"""


def _render_notes_md(app_data: dict, events: list) -> str:
    """Notizen als Markdown."""
    lines = [
        f"# Notizen — {app_data.get('title', '')} bei {app_data.get('company', '')}",
        "",
        f"Bewerbungs-ID: `{app_data.get('id', '')[:8]}`",
        "",
    ]
    notes = [e for e in events if e.get("status") == "notiz" or (e.get("notes") and not e.get("status"))]
    if not notes:
        lines.append("_Keine Notizen vorhanden._")
        return "\n".join(lines)
    for n in notes:
        date = (n.get("event_date") or "")[:10]
        text = n.get("notes") or n.get("description") or ""
        lines.append(f"## {date}")
        lines.append("")
        lines.append(text)
        lines.append("")
    return "\n".join(lines)


def _render_mails_md(app_data: dict, emails: list) -> str:
    """Mail-Verlauf als strukturierter Markdown-Output."""
    lines = [
        f"# Mail-Verlauf — {app_data.get('title', '')} bei {app_data.get('company', '')}",
        "",
        f"Insgesamt {len(emails)} E-Mails.",
        "",
    ]
    if not emails:
        lines.append("_Keine E-Mails verknüpft._")
        return "\n".join(lines)
    for em in sorted(emails, key=lambda x: x.get("received_at") or x.get("sent_date") or ""):
        date = (em.get("received_at") or em.get("sent_date") or "")[:10]
        direction = "Eingehend" if em.get("direction") == "eingang" else "Ausgehend"
        partner = em.get("sender") if em.get("direction") == "eingang" else em.get("recipients")
        lines.append(f"## {date} — {direction}")
        lines.append("")
        lines.append(f"**Von/An:** {partner or '—'}")
        lines.append(f"**Betreff:** {em.get('subject') or '(Kein Betreff)'}")
        lines.append("")
        body = (em.get("body_text") or "").strip()
        if body:
            lines.append("```")
            lines.append(body[:3000] + ("..." if len(body) > 3000 else ""))
            lines.append("```")
        lines.append("")
    return "\n".join(lines)


def _render_termine_ics(app_data: dict, meetings: list) -> str:
    """Termine als ICS (RFC 5545 minimal). Importierbar in jeden Kalender."""
    from datetime import datetime as _dt
    def _ics_dt(s):
        if not s:
            return None
        try:
            d = _dt.fromisoformat(s.replace(" ", "T")[:19])
            return d.strftime("%Y%m%dT%H%M%S")
        except Exception:
            try:
                d = _dt.fromisoformat(s[:10])
                return d.strftime("%Y%m%dT000000")
            except Exception:
                return None

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//PBP//Bewerbungs-Assistent//DE",
        f"X-WR-CALNAME:{app_data.get('title', '')} bei {app_data.get('company', '')}",
    ]
    for i, m in enumerate(meetings):
        start = _ics_dt(m.get("meeting_date"))
        # #1339: ohne Ende Beginn + Dauer (Vorgabe eine Stunde), nie DTEND = DTSTART
        from .services.termin_zeit import ende_fuer_kalender as _ende_fk
        end = _ics_dt(m.get("meeting_end")) or _ics_dt(
            _ende_fk(m.get("meeting_date"), None, m.get("duration_minutes"))) or start
        if not start:
            continue
        uid = f"{app_data.get('id', 'app')[:8]}-meeting-{i}@pbp"
        title = (m.get("title") or "Termin").replace("\n", " ")
        location = (m.get("location") or m.get("platform") or "").replace("\n", " ")
        lines += [
            "BEGIN:VEVENT",
            f"UID:{uid}",
            f"DTSTART:{start}",
            f"DTEND:{end}",
            f"SUMMARY:{title}",
            f"LOCATION:{location}" if location else "",
            f"DESCRIPTION:Bewerbung {app_data.get('title', '')} bei {app_data.get('company', '')}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    # ICS will lines no longer than 75 octets; we keep it simple here.
    return "\r\n".join(line for line in lines if line)


def _render_inhalt_md(app_data, n_events, n_emails, n_meetings, n_dokumente,
                      include_dokumente=True, include_mails=True, include_pdf=False) -> str:
    """ZIP-Inhalt-Uebersicht als Markdown."""
    from datetime import datetime as _dt
    lines = [
        f"# Bewerbungs-Export — {app_data.get('title', '')} bei {app_data.get('company', '')}",
        "",
        f"Exportiert am: {_dt.now().strftime('%d.%m.%Y %H:%M')}",
        f"Bewerbungs-ID: `{app_data.get('id', '')}`",
        f"Status: **{app_data.get('status', '')}**",
        f"Beworben am: {app_data.get('applied_at', '')[:10] or '—'}",
        "",
        "## Inhalt dieses ZIP",
        "",
        "| Datei | Beschreibung |",
        "|---|---|",
        "| `00_INHALT.md` | Diese Übersicht |",
        "| `01_Bewerbungsprotokoll.html` | Vollständiges Bewerbungs-Dossier (in Browser öffnen oder drucken) |",
    ]
    if include_pdf:
        lines.append("| `01_Bewerbungsprotokoll.pdf` | Selbiges als PDF |")
    lines += [
        "| `02_Stellenanzeige.html` | Original-Stellenbeschreibung mit Link zur Anzeige |",
        f"| `03_Notizen.md` | Alle Notizen ({n_events} Timeline-Einträge gesamt) |",
        f"| `04_Termine.ics` | {n_meetings} Termin(e), in Outlook/Thunderbird/Apple Calendar importierbar |",
        f"| `05_Mail-Verlauf.md` | {n_emails} E-Mail(s) als Zusammenfassung |",
    ]
    if include_dokumente:
        lines.append(f"| `dokumente/` | {n_dokumente} verknüpfte Original-Datei(en) |")
    if include_mails:
        lines.append("| `mails/` | Original-Mail-Dateien (.eml/.msg) falls vorhanden |")
    lines += [
        "",
        "## Tipps zum Lesen",
        "",
        "- **HTML-Dateien** im Browser öffnen (Doppelklick).",
        "- **Markdown-Dateien** mit jedem Text-Editor lesbar; Renderer wie VS Code, Obsidian oder GitHub formatieren sie schön.",
        "- **`.ics`** in deinen Kalender importieren — alle verknüpften Termine kommen sauber rein.",
        "",
        "Erstellt von [PBP — Persönliches Bewerbungs-Portal](https://github.com/MadGapun/PBP).",
    ]
    return "\n".join(lines)


def _render_html_to_pdf(html: str) -> bytes | None:
    """HTML -> PDF via Playwright (Phase 2). None bei Fehlern.

    Playwright ist seit beta.16 Core-Dep, damit ist die Konvertierung
    ohne neue Dependency moeglich.
    """
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        logger.info("PDF-Export: Playwright nicht verfuegbar")
        return None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.set_content(html, wait_until="load")
            pdf_bytes = page.pdf(format="A4", print_background=True,
                                  margin={"top": "1.5cm", "bottom": "1.5cm",
                                          "left": "1.5cm", "right": "1.5cm"})
            browser.close()
            return pdf_bytes
    except Exception as e:
        logger.warning("PDF-Export ueber Playwright fehlgeschlagen: %s", e)
        return None


@app.get("/api/stellen-filter-standard")
def api_stellen_filter_standard_lesen():
    """Die ausdruecklich gesetzte Voreinstellung der Filter der Stellenliste, oder `null` (#1158 Punkt 5)."""
    from .services import stellen_filter_standard
    return {"standard": stellen_filter_standard.lesen(_db)}


@app.put("/api/stellen-filter-standard")
async def api_stellen_filter_standard_setzen(payload: dict = Body(default={})):
    """Die Filter, die jetzt gelten, als Voreinstellung festhalten: sie gelten bei jedem Oeffnen von PBP."""
    from .services import stellen_filter_standard
    try:
        gesetzt = stellen_filter_standard.setzen(_db, payload.get("standard"))
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return {"standard": gesetzt}


@app.delete("/api/stellen-filter-standard")
async def api_stellen_filter_standard_loeschen():
    """Die Voreinstellung aufheben: danach gilt beim Oeffnen wieder der gemerkte Zustand des Browsers."""
    from .services import stellen_filter_standard
    stellen_filter_standard.loeschen(_db)
    return {"standard": None}


# #1307: eigene Filter (Ansichten und Regeln). Die Antworten entstehen in
# services/gespeicherte_filter.verwalten - derselbe Weg wie das Claude-Werkzeug
# stellen_filter_verwalten.
def _filter_antwort(erg: dict):
    if erg.get("fehler"):
        return JSONResponse(status_code=400, content=erg)
    return erg


@app.get("/api/stellen-filter")
def api_stellen_filter_liste():
    """Alle eigenen Filter des aktiven Profils, getrennt nach Ansichten und Regeln."""
    from .services import gespeicherte_filter as _gf
    antwort = _gf.verwalten(_db, "anzeigen")
    antwort["verfuegbare_gruende"] = _gf.erlaubte_gruende(_db)
    return antwort


@app.post("/api/stellen-filter")
async def api_stellen_filter_anlegen(payload: dict = Body(default={})):
    """Einen Filter anlegen: {name, art: ansicht|regel, bedingungen: {...}, gruende: [...]}. Eine Regel sortiert dabei nichts aus."""
    from .services import gespeicherte_filter as _gf
    return _filter_antwort(_gf.verwalten(
        _db, "anlegen", name=payload.get("name") or "", art=payload.get("art") or "",
        bedingungen=payload.get("bedingungen") or {}, gruende=payload.get("gruende")))


@app.post("/api/stellen-filter/{filter_id}/testen")
async def api_stellen_filter_testen(filter_id: int):
    """Was der Filter heute treffen wuerde - schreibt nichts."""
    from .services import gespeicherte_filter as _gf
    return _filter_antwort(_gf.verwalten(_db, "testen", name=str(filter_id)))


@app.post("/api/stellen-filter/{filter_id}/anwenden")
async def api_stellen_filter_anwenden(filter_id: int, payload: dict = Body(default={})):
    """Eine Regel auf den Bestand anwenden. Ohne {"dry_run": false} nur die Vorschau."""
    from .services import gespeicherte_filter as _gf
    return _filter_antwort(_gf.verwalten(_db, "anwenden", name=str(filter_id),
                                         dry_run=payload.get("dry_run") is not False))


@app.put("/api/stellen-filter/{filter_id}/aktiv")
async def api_stellen_filter_aktiv(filter_id: int, payload: dict = Body(default={})):
    """Eine Regel an- oder ausschalten: {"aktiv": true|false}."""
    from .services import gespeicherte_filter as _gf
    aktion = "aktivieren" if payload.get("aktiv") else "deaktivieren"
    return _filter_antwort(_gf.verwalten(_db, aktion, name=str(filter_id)))


@app.delete("/api/stellen-filter/{filter_id}")
async def api_stellen_filter_loeschen(filter_id: int):
    """Den Filter loeschen (die Oberflaeche fragt vorher). Aussortiertes bleibt aussortiert."""
    from .services import gespeicherte_filter as _gf
    return _filter_antwort(_gf.verwalten(_db, "loeschen", name=str(filter_id), dry_run=False))


@app.get("/api/jobs")
def api_jobs(active: bool = True,
                   exclude_blacklisted: bool = True,
                   exclude_applied: bool = False,
                   limit: int = 0,
                   offset: int = 0,
                   query: str = "",
                   source: str = "",
                   min_score: str = "",
                   remote: str = "",
                   nur_mit_gehalt: str = "",
                   employment_type: str = "",
                   arbeitsumfang: str = "",
                   beworbene_ausblenden: str = "",
                   nur_ohne_beschreibung: str = "",
                   pruefstand: str = "",
                   zeitfenster: str = "",
                   rahmen_ausblenden: str = "",
                   schwelle_ausblenden: str = "",
                   sprache: str = "",
                   ansicht: str = "",
                   sort: str = ""):
    """Get jobs with filtering and optional pagination (#118, #121, #145).

    By default, blacklisted companies are excluded from active jobs.
    Set exclude_applied=true to also hide already-applied jobs.
    Use limit/offset for pagination. limit=0 returns all (backward compatible).

    v1.7.93 (#1030, #1032): Filter und Sortierung wirken auf den
    BESTAND der Ansicht, bevor die Seite herausgeschnitten wird. Bis
    hierher schnitt der Endpunkt zuerst und ueberliess Filter und
    Sortierung dem Browser — der kannte nur die geladenen 20 Stellen.
    Beide Ansichten gehen durch `services/stellen_liste.py`; eine zweite
    Fassung der Regeln im JavaScript waere #963.

    Ohne Filter, Sortierung und `limit` bleibt die Antwort eine Liste
    (Dashboard, Onboarding).
    """
    from .services import stellen_liste as _liste

    filter_roh = {feld: wert for feld, wert in {
        "query": query, "source": source, "min_score": min_score,
        "remote": remote, "nur_mit_gehalt": nur_mit_gehalt,
        "employment_type": employment_type, "arbeitsumfang": arbeitsumfang,
        "beworbene_ausblenden": beworbene_ausblenden,
        "nur_ohne_beschreibung": nur_ohne_beschreibung,
        "pruefstand": pruefstand, "zeitfenster": zeitfenster,
        # #1052: die Vorgabe steht im Dienst (AN). Leer heisst hier
        # "nicht gesagt" und nicht "aus" — sonst haette jeder Aufrufer,
        # der den Parameter nicht kennt, den Filter still abgeschaltet.
        "rahmen_ausblenden": rahmen_ausblenden,
        "schwelle_ausblenden": schwelle_ausblenden,
        # #1308: Sprachen als Liste mit Komma ("de,gemischt").
        "sprache": sprache,
    }.items() if wert not in (None, "")}
    # #1307: eine gespeicherte Ansicht (Kennung oder Name) - der Dienst
    # bekommt ihre Bedingungen, nicht den Namen (er liest keine Datenbank).
    if (ansicht or "").strip():
        from .services import gespeicherte_filter as _gf
        _gespeichert = _gf.holen(_db, ansicht)
        if not _gespeichert:
            return JSONResponse(status_code=400, content={
                "fehler": f"Keine gespeicherte Ansicht „{ansicht}“.", "feld": "ansicht",
                "erlaubt": [f["name"] for f in _gf.alle(_db)]})
        filter_roh["ansicht"] = _gespeichert["bedingungen"]
    als_liste = limit > 0 or _liste.ist_listenanfrage(filter_roh, sort)

    def _aufbereitet(jobs: list) -> dict:
        # Beworben ist, was eine Bewerbung ausserhalb des Archivs hat —
        # dieselbe Konstante wie ueberall in der DB-Schicht. Der Browser
        # hatte bis v1.7.92 eine eigene Liste ohne
        # `arbeitgeber_ausgefallen` (#779).
        beworbene: list = []
        try:
            beworbene = [a.get("job_hash") for a in _db.get_applications()
                         if a.get("job_hash")
                         and a.get("status") not in _db.ARCHIVE_STATUSES]
        except Exception as exc:  # pragma: no cover — nie eine Liste stoppen
            logger.debug("Beworbene nicht lesbar (#1030): %s", exc)
        from .services import datenguete as _dg
        return _liste.aufbereiten(
            jobs, filter_roh, sort, limit=limit, offset=offset,
            beworbene=beworbene,
            hash_von=lambda h: _db._public_job_hash(str(h)) if h else "",
            guete_umgang=_dg.umgang(_db))

    def _ungueltig(fehler) -> JSONResponse:
        return JSONResponse(status_code=400, content={
            "fehler": str(fehler), "feld": fehler.feld,
            "erlaubt": fehler.erlaubt})

    if active:
        all_jobs = _db.get_active_jobs(
            exclude_blacklisted=exclude_blacklisted,
            exclude_applied=exclude_applied,
        )
        # v1.7.39 (#989): den Datenguete-Befund MITGEBEN. Der Melder hat
        # den Kern in einem Satz getroffen: "Es gibt bereits
        # entfernung_guete, score_status, grund_guete. Alle vier stehen
        # in Tool-Antworten. In der Trefferliste, die der Nutzer
        # tatsaechlich ansieht, kommt davon nichts an." Diese Liste IST
        # die Trefferliste — sie speist den Stellen-Tab.
        # v1.7.62 (#1008 Befund 2): dieselben Scoring-Regler wie die
        # MCP-Liste und der Bericht. Ohne diesen Schritt zeigte der
        # Stellen-Tab den rohen gespeicherten Wert und jedes andere
        # Werkzeug einen anderen. `sortieren=False`: die Rangfolge
        # (Pflichttreffer, Datenguete, Kriterium) setzt `stellen_liste`.
        _db._mit_scoring_reglern(all_jobs, sortieren=False)
        _guete_anreichern(all_jobs)
        if als_liste:
            try:
                antwort = _aufbereitet(all_jobs)
            except _liste.UngueltigerParameter as fehler:
                return _ungueltig(fehler)
            # v1.7.143 (#1126): "Schon beworben?" - nur fuer die Seite, die
            # der Mensch sieht. `_guete_anreichern` oben laeuft ueber den
            # ganzen Bestand; diese Pruefung vergleicht jede Stelle mit jeder
            # Bewerbung und gehoert deshalb hinter den Seitenschnitt.
            from .services import bewerbungs_hinweis as _bh
            _bh.anreichern(_db, antwort["jobs"])
            # #1444 Wunsch 3: dasselbe Projekt bei anderen Vermittlern (nur die Seite).
            from .services import projekt_gruppen as _pgr
            _pgr.anreichern(_db, antwort["jobs"])
            # #1022: die Kopfzeile beschreibt den BESTAND — ungefiltert.
            antwort["kennzahlen_basis"] = _kennzahlen_basis(all_jobs)
            antwort["aussortiert_gesamt"] = _aussortiert_zaehlen()
            return antwort
        return all_jobs
    # v1.7.64 (#1010): die Herkunft rechnet der DIENST, nicht das
    # Frontend. Eine gespiegelte Fassung im JavaScript waere der zweite
    # Rechenweg fuer dieselbe Frage — und die Regel ist nicht trivial
    # (gespeicherte Spalte, `auto:`-Praefix im Altbestand, sonst
    # ehrlich "unbekannt").
    from .services import aussortier_protokoll as _protokoll
    aussortiert = _db.get_dismissed_jobs()
    for _job in aussortiert:
        _job["herkunft"] = _protokoll.herkunft(_job)
        _aussortier_befund(_job)
    if als_liste:
        # #1030 AK 1: dieselben Filter fuer die Ausgeblendet-Ansicht.
        try:
            return _aufbereitet(aussortiert)
        except _liste.UngueltigerParameter as fehler:
            return _ungueltig(fehler)
    return aussortiert


def _kennzahlen_basis(jobs: list) -> list:
    """Die Felder, aus denen die Kopfzeile ihre Kennzahlen rechnet (#1022).

    **Warum eine Grundlage statt fertiger Zahlen.** Gehaltsdurchschnitt
    und Bandbreite entstehen in `frontend/src/lib/gehaltsKennzahl.js` —
    einem Modul, das v1.7.78 genau deshalb angelegt hat, weil die
    Rechnung vorher WORTGLEICH in zwei Seiten lag. Sie hier ein zweites
    Mal in Python zu schreiben waere dieselbe Bauform noch einmal, nur
    ueber die Sprachgrenze hinweg (#963, siebzehnter Fall).

    Also wandert nicht das Ergebnis heraus, sondern die Eingabe: vier
    Gehaltsfelder und der Score je Stelle. Ueber 1.110 Stellen sind das
    rund 60 KB — der Endpunkt hat die Liste ohnehin vollstaendig in der
    Hand und schneidet die Seite erst danach heraus.

    Der Befund dahinter: die Kennzahlen rechneten ueber die GELADENE
    Seite. Weil nach Score sortiert wird, sind das immer die besten —
    gemessen 13,82 Durchschnittsscore ueber die ersten 20 gegen 3,59
    ueber alle 1.110. **Eine Kennzahl, die sich beim Blaettern aendert,
    misst das Blaettern.**
    """
    basis = []
    for job in jobs:
        basis.append({
            "score": job.get("score"),
            "salary_min": job.get("salary_min"),
            "salary_max": job.get("salary_max"),
            "salary_type": job.get("salary_type"),
            "salary_estimated": job.get("salary_estimated"),
        })
    return basis


def _aussortiert_zaehlen() -> int:
    """Wie viele Stellen sind aussortiert — fuer den Tab-Namen (#1022).

    Die Zahl gehoert in den Tab, damit vor dem Klick erkennbar ist, was
    dahinter liegt. Sie hier mitzugeben spart dem Frontend einen zweiten
    Abruf, wenn nur geblaettert wird.
    """
    try:
        # v1.7.147 (#1143): zaehlen statt laden. `get_dismissed_jobs` liest
        # jede Zeile samt Anzeigentext - bei 20.000 Aussortierten 2-3 s
        # je Aufruf des Stellen-Tabs, fuer eine einzige Zahl.
        return _db.count_dismissed_jobs()
    except Exception as exc:  # pragma: no cover — nie eine Liste stoppen
        logger.debug("Aussortierte nicht zaehlbar (#1022): %s", exc)
        return 0


def _guete_anreichern(jobs: list) -> None:
    """Haengt jeder Stelle ihren Datenguete-Befund an (#989).

    Die Kriterien werden EINMAL geholt, nicht je Stelle — dasselbe
    Muster wie die Alternativbezeichnungen in #987.
    """
    try:
        from .services import datenguete, muss_tor, scoring_kriterien
        krit = scoring_kriterien.fuer_scoring(_db)
        _profil = _db.get_profile()
        _stand_krit = _db.get_search_criteria()
    except Exception as exc:  # pragma: no cover — nie eine Liste stoppen
        logger.debug("Datenguete-Anreicherung uebersprungen: %s", exc)
        return
    # v1.7.117 (#1052): die beiden Daumen. Sie entstehen im selben
    # Dienst wie in der MCP-Liste — zwei Fassungen desselben Indikators
    # waeren #1008 noch einmal. Die Schwellen kommen aus der ganzen
    # Bewerbungshistorie und werden EINMAL je Aufruf gebildet.
    try:
        from .services import indikatoren as _ind
        _ind.anhaengen(jobs, _ind.kontext(_db, krit))
    except Exception as exc:  # pragma: no cover — nie eine Liste stoppen
        logger.debug("Daumen uebersprungen (#1052): %s", exc)
    for job in jobs:
        # v1.7.68 (#968): derselbe Aufruf wie in stellen_anzeigen. Der
        # Befund gehoert an die Liste, die der Mensch ansieht — nicht
        # nur in die Tool-Antwort (#989 MERKE 1).
        try:
            tor_marke = muss_tor.marke(job, krit)
            if tor_marke:
                job["muss_tor"] = tor_marke
        except Exception:  # pragma: no cover — nie eine Liste stoppen
            pass
        try:
            marke = datenguete.kurzmarke(job, krit)
        except Exception:  # pragma: no cover
            continue
        if marke:
            job["datenguete"] = marke
        # v1.7.94 (#950): die Entfernung samt Art — die Karte zeigt sie,
        # und mit Routing-Schluessel steht dort die Fahrzeit.
        try:
            from .services import entfernung as _entfernung_befund
            _entf = _entfernung_befund.befund(job, krit)
            if _entf:
                job["entfernung"] = _entf
        except Exception:  # pragma: no cover — nie eine Liste stoppen
            pass
        # v1.7.140 (#954): belegt / geschätzt / unbekannt je Feld — die
        # Karte zeigt nur, was nicht belegt ist.
        try:
            from .services import wahrheit as _wahrheit
            job["herkunft"] = _wahrheit.felder(job, _stand_krit)
        except Exception:  # pragma: no cover — nie eine Liste stoppen
            pass
        # #1007: derselbe Aufruf wie in stellen_anzeigen. Zwei Fassungen
        # desselben Befunds waeren #963/#991 in der Trefferliste.
        try:
            from .services import passung
            # v1.7.112 (#1051): die ROHEN Kriterien — gegen sie wird der
            # Stand beim Speichern gebildet. `krit` oben ist schon
            # angereichert und gehoert der Rangfolge.
            befund = passung.analyse_lesen(job, _profil, _stand_krit)
            if befund:
                job["analyse"] = befund
            # #948 (G42): derselbe Aufruf wie in stellen_anzeigen.
            job["pruefstand"] = passung.zustand(job, _profil, _stand_krit)
            # #951 (AK 6): derselbe Aufruf wie in stellen_anzeigen.
            from .services import stellen_quellen as _sq
            _quellen = _sq.uebersicht(_db, job)
            if _quellen:
                job["quellen"] = _quellen
        except Exception:  # pragma: no cover — nie eine Liste stoppen
            pass


@app.post("/api/jobs/dismiss")
async def api_dismiss_job(request: Request):
    """Sortiert eine Stelle aus — ueber denselben Dienst wie
    `stelle_einordnen` (#1095): Zaehler, Lerneffekt (#908) und Hinweise.
    Die Hinweise kommen mit, damit die Oberflaeche einen ausgeloesten
    Lerneffekt nennen kann."""
    from .services import aussortieren as _aus
    from .services import ablehnungsgruende as _ag
    data = await request.json()
    # Einzelgrund (alt) oder Mehrfachauswahl (#108, #120)
    reasons = [str(r).strip() for r in (data.get("reasons") or []) if str(r).strip()]
    if not reasons and str(data.get("reason") or "").strip():
        reasons = [str(data["reason"]).strip()]
    if not reasons:
        return JSONResponse({"error": "Mindestens ein Ablehnungsgrund ist erforderlich"}, status_code=400)
    if not _db.get_job(str(data.get("hash") or "")):
        return JSONResponse({"error": "Stelle nicht gefunden"}, status_code=404)
    # #1297: dieselbe Pruefung wie stelle_einordnen. Ein abgeschalteter Grund
    # wird abgewiesen; einen GETIPPTEN neuen Grund legt der Mensch hier
    # ausdruecklich an (#126) - vorher entstand er still beim Zaehlen.
    pruefung = _ag.gruende_pruefen(_db, reasons)
    if pruefung["abgeschaltet"]:
        return JSONResponse({
            "error": ("Abgeschaltet: " + ", ".join(pruefung["abgeschaltet"])
                      + ". Wieder einschalten unter Einstellungen › Ablehnungsgründe."),
            "verfuegbare_gruende": pruefung["verfuegbar"]}, status_code=400)
    for neu in pruefung["unbekannt"]:
        _db.add_dismiss_reason(neu)
    reasons = pruefung["gruende"] + pruefung["unbekannt"]
    # #1288: das Dashboard ist der Mensch selbst.
    erg = _aus.aussortieren(_db, data["hash"], reasons, herkunft="ich")
    return {"status": "ok", "lerneffekt": erg["lerneffekt_text"],
            "hinweise": erg["hints"]}


@app.get("/api/jobs/auto-dismissed")
def api_auto_dismissed_jobs(limit: int = 20):
    """Die zuletzt automatisch aussortierten Stellen (#941).

    Grundlage der eingeklappten Rueckhol-Liste. Die Laenge ist
    einstellbar; der volle Aussortiert-Bestand (ueber 2.000 Eintraege)
    waere als Liste unbrauchbar.
    """
    jobs = _db.get_auto_dismissed_jobs(limit=limit)
    return {"jobs": jobs, "anzahl": len(jobs), "limit": limit}


def _aussortier_befund(job: dict) -> None:
    """#1362 P4/P5: Widerspruch zur Bewertung und fehlende Begruendung -
    derselbe Dienst wie `fit_analyse` und `aussortier_protokoll`."""
    from .services import aussortier_protokoll as _protokoll
    _w = _protokoll.widerspruch(job)
    if _w:
        job["widerspruch_aussortiert"] = _w
    if _protokoll.ohne_begruendung(job):
        job["ohne_begruendung"] = True


@app.post("/api/jobs/{job_hash}/begruendung")
async def api_begruendung_nachtragen(job_hash: str, request: Request):
    """#1362 P5: Begruendung einer aussortierten Stelle nachtragen (nur die Notiz)."""
    from .services import aussortier_protokoll as _protokoll
    data = await request.json()
    erg = _protokoll.begruendung_nachtragen(_db, job_hash, str(data.get("begruendung") or ""))
    if erg.get("fehler"):
        code = 404 if "nicht gefunden" in erg["fehler"] else 400
        return JSONResponse({"error": erg["fehler"]}, status_code=code)
    return erg


@app.get("/api/jobs/dismissed-log")
def api_aussortier_protokoll(zeitfenster: str = "7tage",
                                   limit: int = 50, herkunft: str = "",
                                   nur_ohne_begruendung: bool = False):
    """Aussortier-Protokoll (#1010) — derselbe Dienst wie das MCP-Werkzeug.

    Zwei Fassungen dieser Liste waeren das Muster, das dieses Projekt
    achtmal gekostet hat (#963, #913, #976, #987, #991, #992, #994,
    #1008). Deshalb rechnet hier nichts — `services/
    aussortier_protokoll.py` ist das Nadeloehr.
    """
    from .services import aussortier_protokoll as _protokoll
    return _protokoll.eintraege(_db, zeitfenster=zeitfenster, limit=limit,
                                herkunft_filter=herkunft,
                                nur_ohne_begruendung=nur_ohne_begruendung)


@app.post("/api/jobs/restore")
async def api_restore_job(request: Request):
    data = await request.json()
    # v1.7.22 (#941): Wird eine AUTOMATISCH aussortierte Stelle
    # zurueckgeholt, steht die Regel zu scharf. Das ist das einzige
    # Signal, das eine zu scharfe Automatik ueberhaupt sichtbar macht —
    # deshalb auch auf dem REST-Weg protokollieren, nicht nur ueber MCP.
    try:
        vorher = _db.get_job(data["hash"]) or {}
        grund = (vorher.get("dismiss_reason") or "")
        # #1395: die gespeicherte Herkunft - die lokale KI schreibt kein `auto:`.
        from .services.aussortier_protokoll import herkunft as _herkunft
        if _herkunft(vorher) == "automatik":
            _db.add_activity_event({
                "event_type": "auto_dismiss_zurueckgeholt",
                "entity_type": "job",
                "entity_id": _db._public_job_hash(str(data["hash"])),
                "action": "reaktivieren",
                "metadata": {"dismiss_reason": grund,
                             "titel": (vorher.get("title") or "")[:80],
                             "quelle": "dashboard"},
            })
    except Exception:
        logger.debug("Lernsignal fuer %s nicht protokolliert", data.get("hash"))
    if not _db.restore_job(str(data.get("hash") or "")):
        return JSONResponse({"error": "Stelle nicht gefunden"}, status_code=404)
    return {"status": "ok"}


@app.get("/api/jobs/{job_hash}/fit-analyse")
def api_fit_analyse(job_hash: str):
    """Detailed fit analysis for a specific job."""
    from .job_scraper import fit_analyse
    job = _db.get_job(job_hash)
    if not job:
        return JSONResponse({"error": "Stelle nicht gefunden"}, status_code=404)
    # #948: dieselbe Kriterien-Basis wie der MCP-Weg. Bis v1.7.70 stand
    # hier `get_search_criteria()` roh — also OHNE die Anreicherung aus
    # #987 (Titel, Synonyme), ohne die Begriffsart-Ableitung des
    # MUSS-Tors (#968) und ohne die Anforderungs-Gruppierung (#1012).
    # Damit rechnete der Fit-Dialog im Dashboard eine andere Zahl aus
    # als `fit_analyse` im Chat, an derselben Stelle. Das Nadeloehr gab
    # es seit v1.7.36 — dieser Aufrufer ging nur daran vorbei (#1008
    # MERKE 4).
    from .services import scoring_kriterien
    criteria = scoring_kriterien.fuer_scoring(_db)
    # #305: Education + Skills für Hochschulabschluss-Erkennung
    profile = _db.get_profile()
    if profile:
        skills = profile.get("skills", [])
        criteria["_profile_skills"] = [s.get("name", "").lower() for s in skills if s.get("name")]
        criteria["_profile_education"] = profile.get("education", [])
    # v1.7.62 (#1008 Befund 3): Hochschulabschluss-Malus entfernt —
    # er wurde geschrieben und nirgends gelesen (#972, #993, #1000).
    result = fit_analyse(job, criteria)
    # C96 (#1087 C1): Punkte samt Faktoren, die sich genau dazu addieren.
    from .services import punkte as _punkte
    result.update(_punkte.fuer_frisch(_db, job, result))
    # #306: Research notes (Claude-Analyse) mitsenden.
    # #956/#948: seit v1.7.70 liegt die Recherche in der Tabelle, nicht
    # mehr in `jobs.research_notes`. Die Spalte roh zu lesen haette den
    # Kasten nach der Zusammenfuehrung LEER gezeigt — also genau das
    # Symptom, wegen dem #956 aufgemacht wurde, nur an einer zweiten
    # Stelle. Gelesen wird deshalb ueber das Nadeloehr.
    from .services import recherche_ablage
    _eintraege = recherche_ablage.lesen(_db, job_hash=job.get("hash") or job_hash)
    if _eintraege:
        result["research_notes"] = "\n\n".join(
            (e.get("text") or e.get("inhalt") or "") for e in _eintraege
            if (e.get("text") or e.get("inhalt"))
        ).strip()
    else:
        result["research_notes"] = job.get("research_notes") or ""
    # #948 (AK 7): das gespeicherte Urteil gehoert in den Dialog, auf
    # den das Abzeichen der Liste zeigt — sonst fuehrt der Klick auf
    # "beurteilt" an eine Stelle, an der das Urteil nicht steht.
    # Gelesen wird VOR dem Sichtungs-Vermerk, damit der Dialog den
    # Stand von vorher zeigt und nicht den, den er selbst erzeugt.
    from .services import passung as _passung
    # v1.7.112 (#1051): gegen die rohen Kriterien, wie beim Speichern.
    _stand_krit = _db.get_search_criteria()
    _gespeichert = _passung.analyse_lesen(job, profile, _stand_krit)
    if _gespeichert:
        result["analyse"] = _gespeichert
    result["pruefstand"] = _passung.zustand(job, profile, _stand_krit)
    # #951 (AK 6): die Quellenliste gehoert auch in die Fit-Analyse.
    from .services import stellen_quellen as _sq
    _quellen = _sq.uebersicht(_db, job)
    if _quellen:
        result["quellen"] = _quellen
    # #948 (G42): derselbe Sichtungs-Vermerk wie im MCP-Weg. Zwei
    # Fassungen davon waeren #963 in einem neuen Feld.
    try:
        _db.mark_job_sighted(job.get("hash") or job_hash)
    except Exception as exc:  # pragma: no cover
        logger.debug("Sichtungs-Vermerk (#948) fehlgeschlagen: %s", exc)
    return result


@app.get("/api/applications")
def api_applications(
    status: str = None, limit: int = 30, offset: int = 0,
    include_archived: bool = False,
    from_date: str = None, to_date: str = None,
    search: str = None, sort_by: str = "applied_at", sort_order: str = "desc",
):
    filter_kwargs = dict(from_date=from_date, to_date=to_date, search=search)
    total = _db.count_applications(status, include_archived=True)
    archived_count = _db.count_archived_applications()
    active_count = total - archived_count
    if status:
        apps = _db.get_applications(
            status=status, limit=limit, offset=offset,
            sort_by=sort_by, sort_order=sort_order, **filter_kwargs,
        )
        filtered_total = _db.count_applications(status=status, **filter_kwargs)
    else:
        apps = _db.get_applications(
            include_archived=include_archived, limit=limit, offset=offset,
            sort_by=sort_by, sort_order=sort_order, **filter_kwargs,
        )
        filtered_total = _db.count_applications(
            include_archived=include_archived, **filter_kwargs,
        )
    return {
        "applications": apps, "total": total,
        "filtered_total": filtered_total,
        "archived_count": archived_count,
        "limit": limit, "offset": offset,
    }


@app.post("/api/applications")
async def api_add_application(request: Request):
    """Legt eine Bewerbung an — mit denselben Regeln wie `bewerbung_erstellen`
    (#1094): Dublettenpruefung, Anzeigentext als Snapshot, Ansprechpartner
    als Kontakt, Stelle aussortiert, Nachfass-Erinnerung. Der Status wird
    geprueft (#981), auch fuer Plugins und Skripte.

    Eine vermutete Dublette antwortet mit 409 und nennt die vorhandene
    Bewerbung; `force: true` legt trotzdem an."""
    from .services import bewerbung_lebenszyklus as _lz
    data = await request.json()
    force = bool(data.pop("force", False))
    erg = _lz.anlegen(_db, data, force=force)
    if not erg["ok"]:
        if erg["grund"] == "datum":  # #1339: Rueckfrage, `datum_bestaetigt: true` speichert
            return JSONResponse({"error": erg["fehler"], "datum_rueckfrage": erg["rueckfrage_datum"]}, status_code=409)
        if erg["grund"] == "duplikat":
            return JSONResponse({
                "error": erg["fehler"] + " Trotzdem anlegen, wenn es eine eigene, neue Bewerbung ist.",
                "duplikat": {k: erg[k] for k in (
                    "bestehende_bewerbung_id_voll", "bestehend_firma",
                    "bestehend_titel", "bestehend_status", "match_typ")},
            }, status_code=409)
        return JSONResponse({"error": erg["fehler"]}, status_code=400)
    antwort = {"status": "ok", "id": erg["id"]}
    if erg.get("auto_follow_up_id"):
        antwort["nachfass_in_tagen"] = erg["nachfass_tage"]
    if erg.get("stelle_aussortiert"):
        antwort["stelle_aussortiert"] = True
    if erg.get("stellen_notizen_uebernommen"):  # #1316
        antwort["stellen_notizen_uebernommen"] = erg["stellen_notizen_uebernommen"]
    return antwort


@app.put("/api/applications/{app_id}/status")
async def api_update_app_status(app_id: str, request: Request):
    """Wechselt den Status ueber den Lebenszyklus-Dienst (#1094) — mit
    Bewerbungsdatum, aussortierter Stelle, Nachfass-Erinnerung und
    veralteten Dokumenten wie `bewerbung_status_aendern`. Liefert den
    Rueckweg fuer "Rueckgaengig" (G67)."""
    data = await request.json()
    new_status = data.get("status")
    if not new_status:
        return JSONResponse({"error": "status ist erforderlich"}, status_code=400)
    profile_id = _get_active_profile_id()
    if not profile_id:
        return JSONResponse({"error": "Bewerbung nicht gefunden"}, status_code=404)
    from .services import status_rueckweg as _rueckweg
    rueckweg = _rueckweg.wechseln(_db, app_id, new_status, data.get("notes", ""),
                                  profile_id=profile_id)
    if not rueckweg.get("ok"):
        code = 404 if rueckweg.get("grund") == "nicht_gefunden" else 400
        return JSONResponse({"error": rueckweg["fehler"]}, status_code=code)
    lifecycle = {
        "followups_dismissed": len(rueckweg["geschlossen"]),
        "new_followup": None,
        "applied_at": rueckweg.get("applied_at_gesetzt"),
        "stelle_aussortiert": bool(rueckweg.get("stelle_aussortiert")),
        "dokumente_veraltet": len(rueckweg.get("dokumente_veraltet") or []),
    }
    if rueckweg["angelegt"]:
        pending = [fu for fu in _db.get_pending_follow_ups()
                   if fu.get("id") in set(rueckweg["angelegt"])]
        if pending:
            latest = max(pending, key=lambda f: f.get("created_at") or "")
            lifecycle["new_followup"] = {
                "id": latest.get("id"),
                "scheduled_date": latest.get("scheduled_date"),
            }
    return {"status": "ok", "lifecycle": lifecycle, "rueckweg": rueckweg}


@app.post("/api/applications/{app_id}/status/rueckgaengig")
async def api_app_status_rueckgaengig(app_id: str, request: Request):
    """Nimmt einen Statuswechsel zurueck (G67, #1087 D8)."""
    from .services import status_rueckweg as _rueckweg
    data = await request.json()
    if not _rueckweg.zuruecknehmen(_db, app_id, data.get("rueckweg") or {},
                                   profile_id=_get_active_profile_id()):
        return JSONResponse({"error": "Nichts zurückzunehmen"}, status_code=400)
    return {"status": "ok"}


@app.get("/api/settings/pbp-start-date")
def api_get_pbp_start_date():
    """Liefert das PBP-Start-Datum (User-Override oder Auto-Detect)."""
    auto = None
    try:
        conn = _db.connect()
        row = conn.execute(
            "SELECT MIN(event_date) AS first_event FROM application_events"
        ).fetchone()
        if row and row["first_event"]:
            auto = row["first_event"][:10]
    except Exception:
        pass
    override = _db.get_setting("pbp_first_active_at", None)
    return {
        "effective": _db.get_pbp_first_active_at(),
        "override": override,
        "auto_detect": auto,
    }


@app.put("/api/settings/pbp-start-date")
async def api_set_pbp_start_date(request: Request):
    """Setzt User-Override fuer PBP-Start-Datum, oder loescht ihn (Auto-Detect)."""
    data = await request.json()
    iso = (data.get("date") or "").strip()
    if iso == "" or iso.lower() == "auto":
        _db.set_pbp_first_active_at(None)
        return {"status": "ok", "mode": "auto_detect",
                "effective": _db.get_pbp_first_active_at()}
    # Validierung: YYYY-MM-DD
    import re
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", iso):
        return JSONResponse(
            {"error": "Datum muss im Format YYYY-MM-DD sein"}, status_code=400)
    _db.set_pbp_first_active_at(iso)
    return {"status": "ok", "mode": "override", "effective": iso}


@app.get("/api/settings/ablage")
def api_ablage_lesen():
    """Ausgabe- und Vorlagen-Ordner (#973)."""
    return ablage.uebersicht(_db)


@app.put("/api/settings/ablage")
async def api_ablage_setzen(request: Request):
    """Setzt einen der beiden Ordner — oder weist ihn begruendet ab.

    Ein Pfad, den es nicht gibt, wird NICHT gespeichert. Er stillschweigend
    abzulegen erzeugte eine Einstellung, an die der Mensch glaubt und die
    nichts tut (#988).
    """
    data = await request.json()
    art = (data.get("art") or "").strip().lower()
    if art not in ablage.ARTEN:
        return JSONResponse(
            {"error": "art muss 'ausgabe' oder 'vorlagen' sein"},
            status_code=400)
    pfad = data.get("pfad")
    if pfad is None:
        return JSONResponse({"error": "pfad fehlt"}, status_code=400)
    ergebnis = ablage.ordner_setzen(_db, art, str(pfad))
    if not ergebnis.get("gespeichert"):
        # #1173: die Begruendung steht als `hinweis` im Body, die Oberflaeche liest aber `error`/`message` — sie zeigte nur „HTTP 400“,
        # und der Mensch erfuhr nie, WARUM sein Pfad nicht gespeichert wurde. `error` traegt jetzt dieselbe Begruendung.
        return JSONResponse({**ergebnis, "error": ergebnis.get("hinweis") or "Der Pfad wurde nicht gespeichert."}, status_code=400)
    return ergebnis


@app.get("/api/settings/report")
def api_get_report_settings():
    """Liest Bewerbungsbericht-Einstellungen (v1.6.6, #540).

    Alle Felder sind optional. Nicht gesetzte Felder werden im Bericht
    nicht gerendert — der Bericht funktioniert auch ohne Arbeitsamt-Daten.
    """
    from .services import bericht as _bericht  # #1111: eine Liste
    return _bericht.einstellungen(_db)


@app.put("/api/settings/report")
async def api_set_report_settings(request: Request):
    """Speichert Bewerbungsbericht-Einstellungen (v1.6.6, #540)."""
    data = await request.json()
    allowed_strings = (
        "ba_vermittlungsnummer", "ba_aktenzeichen",
        "ba_berater_name", "ba_berater_stelle",
    )
    out: dict = {}
    for key in allowed_strings:
        if key in data:
            val = (str(data[key]) if data[key] is not None else "").strip()
            if len(val) > 200:
                return JSONResponse(
                    {"error": f"{key} darf maximal 200 Zeichen lang sein"},
                    status_code=400,
                )
            _db.set_profile_setting(f"report_{key}", val)
            out[key] = val
    for bool_key in ("nachweis_kosten", "arbeitsamt_block_enabled", "berater_kommentar_block", "taetigkeitsbericht_mode"):
        if bool_key in data:
            flag = bool(data[bool_key])
            _db.set_profile_setting(f"report_{bool_key}", flag)
            out[bool_key] = flag
    return {"status": "ok", "gespeichert": out}


@app.get("/api/settings/auto-aussortieren")
def api_get_auto_aussortieren():
    """#1092: Schalter "Nach jeder Suche mit der lokalen KI aussortieren"."""
    from .services import auto_aussortierung
    return {"an": auto_aussortierung.schalter_an(_db)}


@app.put("/api/settings/auto-aussortieren")
async def api_set_auto_aussortieren(request: Request):
    from .services import auto_aussortierung
    data = await request.json()
    if not isinstance(data.get("an"), bool):
        return JSONResponse({"error": "an muss true oder false sein"}, status_code=400)
    _db.set_profile_setting(auto_aussortierung.SCHALTER, "true" if data["an"] else "false")
    return {"status": "ok", "an": data["an"]}


@app.get("/api/settings/followup")
def api_get_followup_settings():
    """Liest die Follow-up-Automations-Einstellungen (#494)."""
    try:
        default_days = _db.get_setting_zahl("followup_default_days", 7)
    except Exception:
        default_days = 7
    try:
        interview_delay = _db.get_setting_zahl("followup_interview_delay_days", 14)
    except Exception:
        interview_delay = 14
    return {
        "followup_default_days": default_days,
        "followup_interview_delay_days": interview_delay,
    }


@app.put("/api/settings/followup")
async def api_set_followup_settings(request: Request):
    data = await request.json()
    out: dict[str, int] = {}
    for key in ("followup_default_days", "followup_interview_delay_days"):
        if key in data:
            try:
                val = int(data[key])
            except (TypeError, ValueError):
                return JSONResponse({"error": f"{key} muss eine Zahl sein"}, status_code=400)
            if val < 0 or val > 365:
                return JSONResponse({"error": f"{key} muss zwischen 0 und 365 liegen"}, status_code=400)
            _db.set_setting(key, val)
            out[key] = val
    return {"status": "ok", "gespeichert": out}


@app.put("/api/applications/{app_id}")
async def api_update_application(app_id: str, request: Request):
    """Update editable fields of an application (#134).

    Allowed fields: title, company, url, ansprechpartner, kontakt_email,
    portal_name, bewerbungsart, vermittler, endkunde, notes.
    Changes are logged as timeline events.
    """
    data = await request.json()
    allowed = (
        "title", "company", "url", "ansprechpartner", "kontakt_email",
        "portal_name", "bewerbungsart", "vermittler", "endkunde", "notes",
        "employment_type", "gehaltsvorstellung", "final_salary",
        "description_snapshot", "snapshot_date",
        "applied_at", "is_imported",
    )
    profile_id = _get_active_profile_id()
    if not profile_id:
        return JSONResponse({"error": "Bewerbung nicht gefunden"}, status_code=404)
    conn = _db.connect()
    app_row = conn.execute(
        "SELECT * FROM applications WHERE id=? AND (profile_id=? OR profile_id IS NULL)",
        (app_id, profile_id),
    ).fetchone()
    if not app_row:
        return JSONResponse({"error": "Bewerbung nicht gefunden"}, status_code=404)
    if data.get("applied_at") and not data.get("datum_bestaetigt"):
        # #1339: dieselbe Datumspruefung wie im Chat
        from .services import datum_pruefung as _bd
        frage = _bd.rueckfrage(data.get("applied_at"))
        if frage:
            return JSONResponse({"error": frage, "datum_rueckfrage": frage}, status_code=409)

    changes = []
    for field in allowed:
        if field in data:
            old_val = app_row[field] if field in app_row.keys() else ""
            new_val = data[field]
            if str(old_val or "") != str(new_val or ""):
                # Lange Felder (z.B. Snapshot) im Log kuerzen
                _old = str(old_val or "(leer)")
                _new = str(new_val or "(leer)")
                if len(_old) > 80:
                    _old = _old[:77] + "..."
                if len(_new) > 80:
                    _new = _new[:77] + "..."
                changes.append(f"{field}: {_old} \u2192 {_new}")

    if not changes:
        return {"status": "ok", "changes": 0}

    # Apply updates
    sets = []
    vals = []
    for field in allowed:
        if field in data:
            sets.append(f"{field}=?")
            vals.append(data[field])
    now = _uhr.jetzt()
    sets.append("updated_at=?")
    vals.append(now)
    vals.append(app_id)
    conn.execute(f"UPDATE applications SET {', '.join(sets)} WHERE id=?", vals)

    # Log change as timeline event
    change_text = "Bewerbung bearbeitet: " + "; ".join(changes)
    conn.execute(
        "INSERT INTO application_events (application_id, status, event_date, notes) VALUES (?, ?, ?, ?)",
        (app_id, "bearbeitet", now, change_text)
    )
    conn.commit()
    return {"status": "ok", "changes": len(changes)}


@app.put("/api/applications/{app_id}/research-notes")
async def api_update_research_notes(app_id: str, request: Request):
    """Speichert eine Firmen-Recherche an der BEWERBUNG (#956).

    Bis v1.7.69 schrieb dieser Weg in `jobs.research_notes`, also an die
    STELLE — und wies mit HTTP 400 ab, wenn keine verknuepft war.
    Gemessen (#986): **44 von 99 Bewerbungen haben gar keine Stelle.**
    Fuer die war der Eingabeweg damit nicht bloss unsichtbar, sondern
    strukturell tot; das Frontend versteckte das Feld folgerichtig.

    Jetzt geht der Text durch dasselbe Nadeloehr wie jede andere
    Recherche und landet in der Tabelle `research_notes` — dort, wo der
    Lese-Kasten ohnehin liest. Der `job_hash` wandert nur noch als
    Zusatzbezug mit, wenn es einen gibt.
    """
    profile_id = _get_active_profile_id()
    app_row = _get_application_row_for_active_profile(app_id)
    if not profile_id or not app_row:
        return JSONResponse({"error": "Bewerbung nicht gefunden"}, status_code=404)
    job_hash = app_row["job_hash"] if "job_hash" in app_row.keys() else None
    data = await request.json()
    notes = data.get("research_notes", "")
    from .services import recherche_ablage
    ergebnis = recherche_ablage.speichern(
        _db, notes, bewerbung_id=app_id, job_hash=job_hash or "")
    if ergebnis.get("status") == "fehler":
        return JSONResponse({"error": ergebnis["fehler"]}, status_code=500)
    return {"status": "ok", "recherche": ergebnis}


@app.post("/api/applications/{app_id}/link-document")
async def api_link_document(app_id: str, request: Request):
    """Link an existing document to an application."""
    data = await request.json()
    doc_id = data.get("document_id")
    if not doc_id:
        return JSONResponse({"error": "document_id ist Pflicht"}, status_code=400)
    profile_id = _get_active_profile_id()
    if not profile_id or not _db.link_document_to_application(doc_id, app_id, profile_id=profile_id):
        return JSONResponse({"error": "Dokument oder Bewerbung nicht gefunden"}, status_code=404)
    return {"status": "ok"}


@app.post("/api/applications/{app_id}/notes")
async def api_add_note(app_id: str, request: Request):
    """Add a timestamped note to an application."""
    if not _get_application_row_for_active_profile(app_id):
        return JSONResponse({"error": "Bewerbung nicht gefunden"}, status_code=404)
    data = await request.json()
    text = (data.get("text") or "").strip()
    if not text:
        return JSONResponse({"error": "Notiz-Text ist Pflicht"}, status_code=400)
    parent_id = data.get("parent_event_id")
    _db.add_application_note(app_id, text, parent_event_id=parent_id)
    return {"status": "ok"}


@app.put("/api/applications/{app_id}/notes/{event_id}")
async def api_update_note(app_id: str, event_id: int, request: Request):
    """Update an existing note/event text."""
    if not _get_application_row_for_active_profile(app_id):
        return JSONResponse({"error": "Bewerbung nicht gefunden"}, status_code=404)
    data = await request.json()
    text = (data.get("text") or "").strip()
    if not text:
        return JSONResponse({"error": "Notiz-Text ist Pflicht"}, status_code=400)
    _db.update_application_event(event_id, app_id, text)
    return {"status": "ok"}


@app.delete("/api/applications/{app_id}/notes/{event_id}")
async def api_delete_note(app_id: str, event_id: int):
    """Delete a note from the application timeline."""
    if not _get_application_row_for_active_profile(app_id):
        return JSONResponse({"error": "Bewerbung nicht gefunden"}, status_code=404)
    # G67 (#1087 H5): die Zeile fuer "Rueckgaengig" mitgeben.
    from .services import papierkorb
    zeile = papierkorb.aufheben(_db, "notiz", event_id)
    _db.delete_application_event(event_id, app_id)
    return {"status": "ok", "rueckweg": {"art": "notiz", "zeile": zeile} if zeile else None}


@app.put("/api/applications/{app_id}/events/{event_id}/date")
async def api_update_event_date(app_id: str, event_id: int, request: Request):
    """v1.7.0-beta.60 (#631): Status-Wechsel-Datum nachtraeglich korrigieren.

    Body: { "event_date": "YYYY-MM-DD" } oder ISO-Timestamp.
    """
    if not _get_application_row_for_active_profile(app_id):
        return JSONResponse({"error": "Bewerbung nicht gefunden"}, status_code=404)
    data = await request.json()
    new_date = (data.get("event_date") or data.get("new_date") or "").strip()
    if not new_date:
        return JSONResponse(
            {"error": "event_date ist Pflicht (YYYY-MM-DD)"}, status_code=400,
        )
    result = _db.update_application_event_date(event_id, new_date, app_id=app_id)
    if "fehler" in result:
        return JSONResponse({"error": result["fehler"]}, status_code=400)
    return result


#: Groesste Seite, die "Beschreibung sichern" liest (#1346). Eine Stellenanzeige
#: ist selten groesser als einige hundert KB; die Grenze schuetzt den Speicher.
SNAPSHOT_MAX_BYTES = 5 * 1024 * 1024


@app.post("/api/applications/{app_id}/snapshot")
async def api_snapshot_description(app_id: str, request: Request):
    """Fetch job description from URL and save as snapshot (#124).

    POST body: { "url": "https://..." }
    Uses simple HTTP fetch + HTML text extraction.
    """
    if not _get_application_row_for_active_profile(app_id):
        return JSONResponse({"error": "Bewerbung nicht gefunden"}, status_code=404)
    data = await request.json()
    url = (data.get("url") or "").strip()
    if not url:
        return JSONResponse({"error": "URL ist erforderlich"}, status_code=400)
    # v1.7.145: urlopen versteht auch file:// und ftp://; so konnte jede
    # lokale Datei als "Beschreibung" in die Bewerbung gelesen werden.
    from .services.web_adresse import ist_web_adresse
    if not ist_web_adresse(url):
        return JSONResponse(
            {"error": "Nur http- und https-Adressen können geladen werden."},
            status_code=400)

    import urllib.request
    import re

    class _ZuGross(Exception):
        pass

    def _laden() -> str:
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (compatible; PBP/1.0)",
            "Accept": "text/html,application/xhtml+xml",
        })
        with urllib.request.urlopen(req, timeout=15) as resp:
            # #1346: Groessengrenze wie bei den anderen Abrufen von aussen
            # (services/auto_update/quelle.py, services/api_backend.py):
            # angekuendigte Laenge pruefen, dann hoechstens Grenze + 1 Byte
            # lesen. Ohne Grenze las eine riesige Seite alles in den Speicher.
            kopf = getattr(resp, "headers", None)
            roh_laenge = kopf.get("Content-Length") if kopf is not None else None
            try:
                angekuendigt = int(roh_laenge) if roh_laenge is not None else None
            except (TypeError, ValueError):
                angekuendigt = None
            if angekuendigt is not None and angekuendigt > SNAPSHOT_MAX_BYTES:
                raise _ZuGross()
            roh = resp.read(SNAPSHOT_MAX_BYTES + 1)
            if len(roh) > SNAPSHOT_MAX_BYTES:
                raise _ZuGross()
            return roh.decode("utf-8", errors="replace")

    try:
        # v1.7.147 (#1143): bis zu 15 s Warten auf eine fremde Seite gehoeren
        # nicht auf die Ereignisschleife.
        html = await run_in_threadpool(_laden)
    except _ZuGross:
        return JSONResponse(
            {"error": (f"Die Seite ist größer als {SNAPSHOT_MAX_BYTES // (1024 * 1024)} MB und wurde "
                       "nicht übernommen. Kopiere den Text der Stellenanzeige stattdessen von Hand "
                       "in die Bewerbung."),
             "grund": "zu_gross"},
            status_code=413,
        )
    except Exception as e:
        return JSONResponse(
            {"error": f"URL konnte nicht geladen werden: {str(e)}"},
            status_code=502
        )

    # Smart extraction: JSON-LD → CSS selectors → fallback regex (#268)
    text = ""
    try:
        from bs4 import BeautifulSoup
        import json as _json
        soup = BeautifulSoup(html, "html.parser")

        # Strategy 1: JSON-LD structured data (best quality)
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                data = _json.loads(script.string or "")
                items = data if isinstance(data, list) else data.get("@graph", [data])
                for item in items:
                    if item.get("@type") == "JobPosting":
                        desc = item.get("description", "")
                        if desc:
                            # #1047: mit Absaetzen und Listen — der
                            # Selektor-Weg darunter trennte schon mit "\n".
                            from .job_scraper.html_text import gegliederter_text
                            text = gegliederter_text(desc)
                            break
            except Exception:
                continue
            if text:
                break

        # Strategy 2: Common CSS selectors for job descriptions
        if not text:
            for selector in [
                "[class*='job-description']", "[class*='jobDescription']",
                "[class*='stellenbeschreibung']", "[class*='description']",
                "[class*='detail-content']", "[class*='job-detail']",
                "article .content", "article", ".content-area",
                "[itemprop='description']", "main",
            ]:
                el = soup.select_one(selector)
                if el:
                    candidate = el.get_text(separator="\n", strip=True)
                    if len(candidate) > 100:
                        text = candidate
                        break
    except ImportError:
        pass  # bs4 not available, fall through to regex fallback

    # Strategy 3: Regex fallback (only if smart extraction found nothing)
    if not text:
        text = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.DOTALL | re.IGNORECASE)
        text = re.sub(r'<style[^>]*>.*?</style>', '', text, flags=re.DOTALL | re.IGNORECASE)
        text = re.sub(r'<[^>]+>', '\n', text)
        text = re.sub(r'&nbsp;', ' ', text)
        text = re.sub(r'&amp;', '&', text)
        text = re.sub(r'&lt;', '<', text)
        text = re.sub(r'&gt;', '>', text)
        text = re.sub(r'&#\d+;', '', text)
    text = re.sub(r'\n\s*\n', '\n\n', text).strip()

    # Limit to reasonable size
    if len(text) > 20000:
        text = text[:20000] + "\n\n[... gekuerzt]"

    conn = _db.connect()
    now = _uhr.jetzt()
    conn.execute(
        "UPDATE applications SET description_snapshot=?, snapshot_date=?, updated_at=? WHERE id=?",
        (text, now, now, app_id)
    )
    conn.commit()

    return {
        "status": "ok",
        "snapshot_length": len(text),
        "snapshot_date": now,
        "preview": text[:500],
    }


@app.get("/api/documents")
def api_documents(
    q: str = "",
    doc_type: str = "",
    application_id: str = "",
    unlinked: str = "",
    extraction_status: str = "",
    sort: str = "created_at",
    order: str = "desc",
    page: int = 1,
    per_page: int = 25,
    doc_id: str = "",
):
    """List documents with search, filter, sort, pagination and application cross-reference (#360, #366).

    `doc_id` (#1177): genau dieses eine Dokument — damit ein Link `#dokumente/<id>` und ein Treffer der Suche das Dokument
    finden, ohne dass die Seite seinen Namen kennt (die Liste ist nach Seiten geteilt).
    """
    pid = _db.get_active_profile_id()
    conn = _db.connect()

    # Base query with LEFT JOIN to applications for cross-reference
    base = """
        FROM documents d
        LEFT JOIN applications a ON d.linked_application_id = a.id
        WHERE (d.profile_id=? OR d.profile_id IS NULL)
    """
    params = [pid]

    # Fulltext search across filename and extracted_text
    if q:
        base += " AND (d.filename LIKE ? OR d.extracted_text LIKE ?)"
        like = f"%{q}%"
        params.extend([like, like])

    # Genau ein Dokument (#1177)
    if doc_id:
        base += " AND d.id = ?"
        params.append(doc_id)

    # Filter by document type
    if doc_type:
        base += " AND d.doc_type = ?"
        params.append(doc_type)

    # Filter by application (#366)
    if application_id:
        base += " AND d.linked_application_id = ?"
        params.append(application_id)

    # Filter unlinked documents (#366)
    if unlinked == "1":
        base += " AND (d.linked_application_id IS NULL OR d.linked_application_id = '')"

    # Filter by extraction status (#369). #492: "nicht_extrahiert" ist
    # fuer den UI-Filter ein Sammelbegriff fuer alle "nicht-fertigen"
    # Stati (inkl. basis_analysiert + NULL + leer) — sonst stimmen
    # Filter-Ergebnis und Zaehler nicht ueberein.
    if extraction_status == "nicht_extrahiert":
        base += " AND (d.extraction_status IS NULL OR d.extraction_status IN ('nicht_extrahiert', '', 'basis_analysiert'))"
    elif extraction_status:
        base += " AND d.extraction_status = ?"
        params.append(extraction_status)

    # Count total + unlinked count for badge
    total = conn.execute(f"SELECT COUNT(*) as cnt {base}", params).fetchone()["cnt"]
    unlinked_count = conn.execute(
        """SELECT COUNT(*) as cnt FROM documents d
           WHERE (d.profile_id=? OR d.profile_id IS NULL)
             AND (d.linked_application_id IS NULL OR d.linked_application_id = '')""",
        (pid,),
    ).fetchone()["cnt"]

    # Sort (#369: nicht-analysierte zuerst als Option, #569: Workflow-Sortierung)
    allowed_sorts = {"created_at": "d.created_at", "filename": "d.filename", "doc_type": "d.doc_type",
                     "extraction_status": "d.extraction_status"}
    sort_col = allowed_sorts.get(sort, "d.created_at")
    sort_dir = "ASC" if order.lower() == "asc" else "DESC"
    # #388: Documents linked to archived applications sort to end
    # v1.6.9 (#569): Workflow-Sortierung — nicht_extrahiert > basis_analysiert >
    # extrahiert > angewendet > verworfen/duplikat. Rank-Werte: kleiner = oben.
    archive_suffix = "CASE WHEN a.status IN ('abgelehnt', 'zurueckgezogen', 'abgelaufen', 'arbeitgeber_ausgefallen') THEN 1 ELSE 0 END, "
    workflow_rank = (
        "CASE COALESCE(d.extraction_status, 'nicht_extrahiert') "
        "WHEN 'nicht_extrahiert' THEN 0 "
        "WHEN '' THEN 0 "
        "WHEN 'basis_analysiert' THEN 1 "
        "WHEN 'extrahiert' THEN 2 "
        "WHEN 'manuell_korrigiert' THEN 2 "
        "WHEN 'angewendet' THEN 3 "
        "WHEN 'verworfen' THEN 4 "
        "WHEN 'duplikat' THEN 4 "
        "ELSE 5 END, "
    )
    unanalyzed_prefix = workflow_rank + archive_suffix

    # Paginate
    offset = (max(1, page) - 1) * per_page
    rows = conn.execute(
        # #1262: `app_job_hash` traegt den Ein-Klick-Weg Dokument -> Stelle (Weg-Leiste), ohne Umweg ueber die Bewerbung.
        f"""SELECT d.*, a.company as app_company, a.title as app_title, a.status as app_status,
                   a.job_hash as app_job_hash
            {base}
            ORDER BY {unanalyzed_prefix}{sort_col} {sort_dir}
            LIMIT ? OFFSET ?""",
        params + [per_page, offset],
    ).fetchall()

    # Available doc_types for filter dropdown
    type_rows = conn.execute(
        "SELECT DISTINCT doc_type FROM documents WHERE (profile_id=? OR profile_id IS NULL) AND doc_type IS NOT NULL ORDER BY doc_type",
        (pid,),
    ).fetchall()

    # Available applications for filter dropdown (#366)
    app_rows = conn.execute(
        """SELECT DISTINCT a.id, a.company, a.title
           FROM documents d
           JOIN applications a ON d.linked_application_id = a.id
           WHERE (d.profile_id=? OR d.profile_id IS NULL)
           ORDER BY a.company""",
        (pid,),
    ).fetchall()

    # Count unanalyzed documents (#369)
    unanalyzed_count = conn.execute(
        """SELECT COUNT(*) as cnt FROM documents d
           WHERE (d.profile_id=? OR d.profile_id IS NULL)
             AND (d.extraction_status IS NULL OR d.extraction_status IN ('nicht_extrahiert', '', 'basis_analysiert'))""",
        (pid,),
    ).fetchone()["cnt"]

    return {
        "documents": [dict(r) for r in rows],
        "total": total,
        "unlinked_count": unlinked_count,
        "unanalyzed_count": unanalyzed_count,
        "page": page,
        "per_page": per_page,
        "pages": max(1, (total + per_page - 1) // per_page),
        "doc_types": [r["doc_type"] for r in type_rows],
        "applications": [dict(r) for r in app_rows],
    }


@app.get("/api/documents/{doc_id}/download")
def api_download_document(doc_id: str):
    """Download/preview a document by ID."""
    profile_id = _get_active_profile_id()
    if not profile_id:
        return JSONResponse({"error": "Dokument nicht gefunden"}, status_code=404)
    row = _db.get_document(doc_id, profile_id=profile_id)
    if not row:
        return JSONResponse({"error": "Dokument nicht gefunden"}, status_code=404)
    filepath = Path(row["filepath"])
    if not filepath.exists():
        return JSONResponse({"error": "Datei nicht gefunden auf dem Dateisystem"}, status_code=404)
    import mimetypes
    mime, _ = mimetypes.guess_type(str(filepath))
    return FileResponse(str(filepath), filename=row["filename"], media_type=mime or "application/octet-stream")


@app.get("/api/emails/{email_id}/download")
def api_download_email(email_id: str):
    """Download the original email file (.msg/.eml) by ID."""
    profile_id = _get_active_profile_id()
    if not profile_id:
        return JSONResponse({"error": "E-Mail nicht gefunden"}, status_code=404)
    row = _db.get_email(email_id, profile_id=profile_id)
    if not row:
        return JSONResponse({"error": "E-Mail nicht gefunden"}, status_code=404)
    filepath = Path(row.get("filepath", ""))
    if not filepath.exists():
        return JSONResponse({"error": "E-Mail-Datei nicht auf dem Dateisystem gefunden"}, status_code=404)
    import mimetypes
    mime, _ = mimetypes.guess_type(str(filepath))
    return FileResponse(str(filepath), filename=row.get("filename", filepath.name), media_type=mime or "application/octet-stream")


@app.get("/api/statistics")
def api_statistics():
    return _db.get_statistics()


@app.get("/api/stats/timeline")
def api_stats_timeline(interval: str = "month", range: str = "", to: str = "",
                       request: Request = None):
    """Application timeline grouped by interval (week/month/quarter/year).
    Optional range param overrides time window: 30d, 90d, 6m, 12m, alles.
    from/to (JJJJ-MM-TT) haben Vorrang (#1345)."""
    von = (request.query_params.get("from") if request else "") or ""
    return _db.get_timeline_stats(interval, time_range=range, von=von, bis=to or "")


@app.get("/api/stats/scores")
def api_stats_scores():
    """Score distribution and trend data for charts."""
    return _db.get_score_stats()


@app.get("/api/stats/score-over-time")
def api_stats_score_over_time(interval: str = "month", weeks: int = 26):
    """Fit-Score-Verteilung ueber Zeit als Histogramm pro Periode (#520).

    Liefert pro Zeit-Bucket (week/month) die Anzahl Stellen pro Score-Range.
    Ideal als Stacked-Bar-Chart: X=Zeit, Y=Anzahl, Farbe=Score-Bucket.

    Score-Buckets: 0-30 (rot), 30-60 (amber), 60-80 (gelb), 80-100 (gruen).
    """
    from datetime import datetime, timedelta
    from collections import defaultdict

    interval = interval if interval in ("week", "month") else "month"
    weeks = max(4, min(int(weeks or 26), 104))
    cutoff_date = (datetime.now() - timedelta(weeks=weeks)).date().isoformat()
    pid = _db.get_active_profile_id()
    conn = _db.connect()

    sql = (
        "SELECT score, found_at FROM jobs "
        "WHERE found_at >= ? AND is_pinned = 0 "
        "AND (profile_id=? OR profile_id IS NULL) "
        "AND score IS NOT NULL"
    )
    rows = conn.execute(sql, (cutoff_date, pid)).fetchall()

    def _bucket(score):
        if score < 30: return "0-30"
        if score < 60: return "30-60"
        if score < 80: return "60-80"
        return "80-100"

    def _period_key(iso_date):
        if not iso_date: return None
        try:
            d = datetime.fromisoformat(iso_date[:10])
        except Exception:
            return None
        if interval == "week":
            iso_year, iso_week, _ = d.isocalendar()
            return f"{iso_year}-W{iso_week:02d}"
        return d.strftime("%Y-%m")

    # period -> bucket -> count
    grid = defaultdict(lambda: defaultdict(int))
    for r in rows:
        p = _period_key(r["found_at"])
        if p:
            grid[p][_bucket(r["score"] or 0)] += 1

    periods = sorted(grid.keys())
    buckets = ["0-30", "30-60", "60-80", "80-100"]
    return {
        "interval": interval,
        "weeks": weeks,
        "periods": periods,
        "buckets": buckets,
        "data": [
            {"period": p, **{b: grid[p].get(b, 0) for b in buckets}}
            for p in periods
        ],
        "total": sum(sum(v.values()) for v in grid.values()),
    }


@app.post("/api/documents/bulk-analyze-prep")
async def api_documents_bulk_prepare(request: Request):
    """Bereitet eine Bulk-Analyse-Aufforderung fuer Claude vor (#533).

    Body: {
        "filter_unverknuepft_nur": bool,
        "filter_status_offen_nur": bool,
        "max_dokumente": int (default 20, cap 50)
    }

    Wir lassen die eigentliche Analyse von Claude (via MCP-Tool
    `dokumente_batch_analysieren`) erledigen. Dieser Endpoint:
    1. Sammelt die passenden Dokument-IDs (Filter angewendet)
    2. Liefert eine Prompt-Vorlage fuer Claude zurueck
    3. UI kopiert die Vorlage in die Zwischenablage und sagt dem User
       „Diesen Prompt in Claude einfuegen"

    Damit ist die Bulk-Aktion nicht mehr 'unsichtbar' — sie ist eine
    klare 1-Klick-Aktion mit Filtern.
    """
    data = await request.json() if request.headers.get("content-length", "0") != "0" else {}
    f_unverknuepft = bool((data or {}).get("filter_unverknuepft_nur"))
    f_status_offen = bool((data or {}).get("filter_status_offen_nur"))
    cap = max(1, min(int((data or {}).get("max_dokumente") or 20), 50))

    pid = _db.get_active_profile_id()
    conn = _db.connect()
    sql = (
        "SELECT id, filename, doc_type, extraction_status, "
        "linked_application_id, created_at "
        "FROM documents "
        "WHERE (profile_id=? OR profile_id IS NULL)"
    )
    params: list = [pid]
    if f_unverknuepft:
        sql += " AND linked_application_id IS NULL"
    if f_status_offen:
        sql += " AND (extraction_status IS NULL OR extraction_status='nicht_extrahiert' OR extraction_status='ausstehend')"
    sql += " ORDER BY created_at DESC LIMIT ?"
    params.append(cap)

    rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    if not rows:
        return {
            "status": "empty",
            "count": 0,
            "message": "Keine Dokumente passen zum Filter.",
        }

    ids = [r["id"] for r in rows]
    file_lines = [
        f"- {r['filename']} (Typ: {r.get('doc_type') or 'unbekannt'}, "
        f"ID: {r['id']})"
        for r in rows
    ]
    prompt = (
        "Bitte analysiere diese Dokumente in PBP — extrahiere Profil-Daten, "
        "klassifiziere und markiere abgeschlossen.\n\n"
        f"Dokumente ({len(rows)}):\n" + "\n".join(file_lines) + "\n\n"
        # #1200 A12: dokumente_batch_analysieren kennt keine ID-Liste (es
        # arbeitet in Stapeln ueber alle offenen) — der Waechter fand den Aufruf.
        f"Lade genau diese Dokumente mit extraktion_starten(document_ids={ids}) und "
        "verarbeite sie wie im Ablauf workflow_starten(name='dokumente_verarbeiten')."
    )
    return {
        "status": "ok",
        "count": len(rows),
        "ids": ids,
        "prompt": prompt,
        "documents": rows,
    }


@app.get("/api/stats/extended")
def api_stats_extended():
    """Extended statistics: daily activity, response times, dismiss reasons, import vs new (#135)."""
    return _db.get_extended_stats()


@app.get("/api/keyword-suggestions")
def api_keyword_suggestions():
    """Keyword-Vorschlaege fuer das Frontend (#458 / beta.35).

    War bis beta.34 eine alte Schwester-Implementierung mit kurzer
    Stop-Word-Liste — User-Beobachtung "kunden, sowie, aufgaben usw.
    werden noch vorgeschlagen". Jetzt eine duenne Wrapper, die den
    schon ueberarbeiteten MCP-Tool-Algorithmus aus tools/analyse.py
    aufruft, sodass beide Pfade dieselbe Logik nutzen.
    """
    import re as _re
    from collections import Counter as _Counter

    criteria = _db.get_search_criteria()
    muss = [kw.lower() for kw in criteria.get("keywords_muss", [])]
    plus = [kw.lower() for kw in criteria.get("keywords_plus", [])]
    ausschluss = [kw.lower() for kw in criteria.get("keywords_ausschluss", [])]
    alle_keywords = set(muss + plus)

    # Erweiterte Stop-Word-Liste (DACH-Stellenanzeigen-Floskeln) — synchron
    # mit tools/analyse.py::keyword_vorschlaege.
    _stopwords = {
        "und", "oder", "der", "die", "das", "den", "dem", "des", "ein", "eine", "einer", "einem", "einen",
        "ist", "sind", "war", "waren", "hat", "habe", "haben", "wird", "werden", "wurde", "wurden",
        "mit", "ohne", "von", "vor", "nach", "fuer", "für", "als", "bei", "zur", "zum", "zu",
        "auf", "aus", "nach", "ueber", "über", "unter", "durch", "an", "am", "im", "in", "ins",
        "nicht", "auch", "sich", "wir", "sie", "uns", "ihr", "ihre", "ihren", "ihrer",
        "unser", "unsere", "unseren", "unserer", "unserem", "unseres",
        "deine", "dein", "dich", "dir", "du", "diese", "dieser", "diesem",
        "team", "stelle", "stellen", "job", "jobs", "position", "rolle",
        "aufgabe", "aufgaben", "taetigkeit", "taetigkeiten",
        "anforderung", "anforderungen", "kenntnisse", "kenntnis", "erfahrung", "erfahrungen",
        "kollege", "kollegen", "kolleginnen", "mitarbeiter", "mitarbeitern", "mitarbeiterinnen",
        "kunde", "kunden", "kundinnen", "partner", "partnern",
        "unternehmen", "firma", "gmbh", "ag", "co", "kg", "ohg", "sa",
        "bereich", "bereiche", "abteilung", "abteilungen",
        "projekt", "projekte", "projekten",
        "arbeit", "arbeiten", "arbeitsplatz", "arbeitsplaetze",
        "moeglichkeit", "moeglichkeiten",
        "deutsch", "deutsche", "deutschen", "english", "englisch",
        "bieten", "bietet", "suchen", "sucht", "gerne", "gern",
        "sowie", "sowohl", "ebenso",
        "erstellung", "erstellen", "umsetzung", "umsetzen", "durchfuehrung",
        "verantwortung", "verantwortlich",
        "qualifikation", "qualifikationen", "ausbildung",
        "stunden", "tage", "tag", "wochen", "woche",
        "montag", "dienstag", "mittwoch", "donnerstag", "freitag",
        "monat", "monaten", "jahr", "jahre", "jahren",
        "m/w/d", "m/w", "w/m/d", "w/m", "d/m/w",
        "macht", "machen", "tun", "tuen", "geht", "gehen", "kommt", "kommen",
        "gibt", "geben", "nehmen", "nimmt",
        "kann", "koennen", "muss", "muessen", "soll", "sollen", "will", "wollen",
    }

    def _terms(text: str) -> list[str]:
        # Min 5 Zeichen — eliminiert "team", "ihre", "sowie" wenn Stoppwort fehlt
        words = _re.findall(r"[a-zA-ZäöüÄÖÜß]{5,}", text.lower())
        return [w for w in words if w not in _stopwords]

    # Datenquelle: Bewerbungen vs. aussortierte Stellen (User-Wunsch beta.29);
    # Fallback Score-Vergleich wenn nicht genug Daten.
    applications = _db.get_applications()
    applied_hashes = {
        a["job_hash"] for a in applications
        if a.get("job_hash") and a.get("status") not in (
            *_bewerbung_status.ARCHIV, "passt_nicht"
        )
    }
    dismissed_jobs = _db.get_dismissed_jobs() if hasattr(_db, "get_dismissed_jobs") else []

    all_jobs = _db.get_active_jobs(exclude_blacklisted=True)
    if not all_jobs:
        return {"status": "keine_jobs", "aktive_stellen": 0}
    if len(all_jobs) < 20:
        return {"status": "zu_wenig_jobs", "aktive_stellen": len(all_jobs), "min_jobs": 20}

    applied_job_objs = [j for j in all_jobs if j.get("hash") in applied_hashes]
    if not applied_job_objs and applied_hashes and dismissed_jobs:
        applied_job_objs = [j for j in dismissed_jobs if j.get("hash") in applied_hashes]

    use_application_source = (
        len(applied_job_objs) >= 3 and len(dismissed_jobs) >= 3
    )

    if use_application_source:
        good_jobs = applied_job_objs
        bad_jobs = [j for j in dismissed_jobs if j.get("hash") not in applied_hashes]
        datenquelle = (
            f"Vergleich: {len(good_jobs)} Stellen mit Bewerbung "
            f"vs. {len(bad_jobs)} aussortierte Stellen"
        )
    else:
        good_jobs = [j for j in all_jobs if j.get("score", 0) >= 3]
        bad_jobs = [j for j in all_jobs if j.get("score", 0) <= 1]
        datenquelle = (
            f"Score-Vergleich (kein Bewerbungs-Vergleich möglich, "
            f"Bewerbungen: {len(applied_job_objs)}, "
            f"Aussortiert: {len(dismissed_jobs)})"
        )

    # Document Frequency fuer Spezifitaets-Filter
    all_jobs_count = max(1, len(all_jobs))
    doc_freq: _Counter[str] = _Counter()
    for j in all_jobs:
        text = f"{j.get('title', '')} {(j.get('description') or '')[:1500]}"
        for term in set(_terms(text)):
            doc_freq[term] += 1

    good_words: _Counter[str] = _Counter()
    bad_words: _Counter[str] = _Counter()
    for j in good_jobs:
        text = f"{j.get('title', '')} {(j.get('description') or '')[:1500]}"
        for term in _terms(text):
            good_words[term] += 1
    for j in bad_jobs:
        text = f"{j.get('title', '')} {(j.get('description') or '')[:1500]}"
        for term in _terms(text):
            bad_words[term] += 1

    # Begriffe in >70% aller Stellen werden ausgefiltert (zu generisch)
    TOO_GENERIC_THRESHOLD = 0.7
    too_generic = {
        term for term, count in doc_freq.items()
        if count / all_jobs_count > TOO_GENERIC_THRESHOLD
    }

    vorschlaege_plus: list[dict] = []
    min_freq = max(2, len(good_jobs) // 4) if good_jobs else 2
    for term, count in good_words.most_common(80):
        if term in alle_keywords or term in too_generic:
            continue
        if count < min_freq:
            continue
        ratio = count / max(1, bad_words.get(term, 0))
        if ratio >= 2:
            vorschlaege_plus.append({
                "keyword": term,
                "in_guten_stellen": count,
                "in_schlechten_stellen": bad_words.get(term, 0),
            })

    # beta.35 / User-Feedback: "manager" wurde als Ausschluss empfohlen,
    # obwohl User sich auf Manager-Stellen beworben hatte. Logik
    # verschaerft: ein Term darf nur als Ausschluss vorgeschlagen werden,
    # wenn er in KEINER Bewerbung vorkommt (good_words.get(term, 0) == 0).
    # So vermeidet PBP, dass User echte Zielbegriffe ablehnen.
    vorschlaege_ausschluss: list[dict] = []
    min_bad_freq = max(2, len(bad_jobs) // 4) if bad_jobs else 2
    for term, count in bad_words.most_common(50):
        if term in alle_keywords or term in ausschluss or term in too_generic:
            continue
        if count < min_bad_freq:
            continue
        if good_words.get(term, 0) > 0:
            # Term ist in mindestens einer Bewerbung des Users vorhanden
            # -> kein Ausschluss-Kandidat.
            continue
        vorschlaege_ausschluss.append({
            "keyword": term,
            "in_schlechten_stellen": count,
            "in_guten_stellen": 0,
        })

    return {
        "status": "ok",
        "aktive_stellen": len(all_jobs),
        "gut_bewertet": len(good_jobs),
        "schlecht_bewertet": len(bad_jobs),
        "datenquelle": datenquelle,
        "vorschlaege_plus": vorschlaege_plus[:10],
        "vorschlaege_ausschluss": vorschlaege_ausschluss[:5],
    }


@app.get("/api/suchbegriffe/profil-vorschlag")
def api_suchbegriffe_profil_vorschlag():
    """Suchbegriffe aus dem Profil vorschlagen, ohne Claude (#1369).

    Dieselbe Funktion wie das Werkzeug `keyword_vorschlaege` ohne Stellen-Bestand
    (`services/suchbegriff_vorschlag.aus_profil`). Hier wird NICHTS gesetzt: die Seite zeigt den
    Vorschlag, und erst der Knopf „Übernehmen“ schreibt ihn über den gewohnten Weg der Suchkriterien.
    """
    from .services import suchbegriff_vorschlag as _sv
    muss, plus, ausschluss = _sv.aktuelle_listen(_db)
    vorschlag = _sv.aus_profil(_db, muss, plus, ausschluss)
    if vorschlag is None:
        return {"status": "kein_profil", "muss": [], "plus": [],
                "nachricht": "Für einen Vorschlag braucht PBP zuerst ein Profil."}
    return {
        "status": "ok",
        "quelle": vorschlag["quelle"],
        "datenquelle": vorschlag["datenquelle"],
        "muss": vorschlag["muss"],
        "plus": vorschlag["plus"],
        # Die Führung zählt nur Pflichtbegriffe als „Suchbegriffe gesetzt“ (workspace_service).
        "hat_pflichtbegriffe": bool(muss),
    }


@app.get("/api/stats/style")
def api_stats_style():
    """Anschreiben-Stil-Auswertung: Welcher Stil bringt mehr Interviews/Angebote? (#454)."""
    import re as _re

    conn = _db.connect()
    # #1106-Klasse: nur die Bewerbungen des aktiven Profils.
    rows = conn.execute(
        """
        SELECT e.notes, e.application_id, a.status
        FROM application_events e
        JOIN applications a ON a.id = e.application_id
        WHERE e.status = 'stil_tracking'
          AND (a.profile_id=? OR a.profile_id IS NULL)
        ORDER BY e.event_date ASC
        """,
        (_db.get_active_profile_id(),),
    ).fetchall()

    if not rows:
        return {"status": "keine_daten", "stile": {}, "min_samples_fuer_quoten": 3}

    latest_per_app: dict[str, tuple[str, str]] = {}
    for r in rows:
        notes = r["notes"] or ""
        m = _re.match(r"Anschreiben-Stil:\s*(\w+)", notes)
        if not m:
            continue
        latest_per_app[r["application_id"]] = (m.group(1).lower(), r["status"])

    INTERVIEW_STATES = {"interview", "zweitgespraech"}
    OFFER_STATES = {"angebot", "angenommen"}
    REJECT_STATES = {"abgelehnt", "abgesagt"}

    per_stil: dict[str, dict] = {}
    for stil, app_status in latest_per_app.values():
        bucket = per_stil.setdefault(stil, {
            "anzahl": 0, "interviews": 0, "angebote": 0, "absagen": 0, "in_prozess": 0,
        })
        bucket["anzahl"] += 1
        if app_status in INTERVIEW_STATES:
            bucket["interviews"] += 1
            bucket["in_prozess"] += 1
        elif app_status in OFFER_STATES:
            bucket["interviews"] += 1
            bucket["angebote"] += 1
        elif app_status in REJECT_STATES:
            bucket["absagen"] += 1
        else:
            bucket["in_prozess"] += 1

    MIN_SAMPLES = 3
    for bucket in per_stil.values():
        n = bucket["anzahl"]
        if n >= MIN_SAMPLES:
            bucket["interview_quote"] = round(bucket["interviews"] / n * 100, 1)
            bucket["angebots_quote"] = round(bucket["angebote"] / n * 100, 1)
            bucket["absage_quote"] = round(bucket["absagen"] / n * 100, 1)

    sortiert = sorted(
        per_stil.items(),
        key=lambda kv: kv[1].get("interview_quote", -1),
        reverse=True,
    )
    return {
        "status": "ok",
        "gesamt_getrackt": sum(b["anzahl"] for b in per_stil.values()),
        "stile": dict(sortiert),
        "min_samples_fuer_quoten": MIN_SAMPLES,
    }


# === E-Mail Integration (#136) ===

@app.post("/api/emails/upload")
async def api_upload_email(file: UploadFile = File(...)):
    """Upload and parse a .msg or .eml file.

    Parses the email, auto-matches to an application, detects status,
    extracts meetings, and saves attachments as documents.
    """
    content = await file.read()
    if len(content) > MAX_UPLOAD_SIZE:
        return JSONResponse(
            {"error": f"Datei zu gross ({len(content) // 1024 // 1024} MB). Maximum: 50 MB."},
            status_code=413,
        )
    incoming_name = file.filename or "email.eml"
    ext = Path(incoming_name).suffix.lower()
    if ext not in (".msg", ".eml"):
        return JSONResponse(
            {"error": "Nur .msg und .eml Dateien werden unterstützt."},
            status_code=400,
        )

    from .services.email_service import (
        parse_email_file,
        detect_direction,
        match_email_to_application,
        titel_firma_kandidaten,
        detect_email_status,
        extract_meetings_from_email,
        save_attachments,
        extract_sender_email,
        find_duplicate_document,
    )
    from .database import get_data_dir

    # Save the raw email file
    email_dir = get_data_dir() / "emails"
    email_dir.mkdir(parents=True, exist_ok=True)
    safe_name = _sanitize_upload_filename(incoming_name)
    email_path = email_dir / safe_name
    counter = 1
    stem, suffix = email_path.stem, email_path.suffix
    while email_path.exists():
        email_path = email_dir / f"{stem}_{counter}{suffix}"
        counter += 1
    email_path.write_bytes(content)

    # Parse the email
    try:
        parsed = parse_email_file(str(email_path))
    except ImportError as e:
        return JSONResponse({"error": str(e)}, status_code=500)
    except Exception as e:
        logger.error("E-Mail Parsing fehlgeschlagen: %s", e)
        return JSONResponse(
            {"error": f"E-Mail konnte nicht geparst werden: {str(e)}"},
            status_code=400,
        )

    # Duplicate protection against rapid drag-and-drop double-imports (#476)
    dup_email = _db.find_recent_duplicate_email(
        sender=parsed.get("sender", ""),
        subject=parsed.get("subject", ""),
        sent_date=parsed.get("sent_date"),
    )
    if dup_email:
        try:
            Path(email_path).unlink(missing_ok=True)
        except Exception:
            pass
        return JSONResponse(
            {
                "error": "E-Mail bereits importiert",
                "duplicate": True,
                "existing_email_id": dup_email["id"],
                "existing_created_at": dup_email.get("created_at"),
                "message": (
                    "Diese E-Mail wurde in den letzten 5 Minuten bereits importiert. "
                    "Falls das ein Fehlalarm ist, warte einen Moment und versuche es erneut."
                ),
            },
            status_code=409,
        )

    # Detect direction (incoming vs outgoing)
    profile = _db.get_profile()
    profile_email = (profile or {}).get("email", "")
    direction = detect_direction(parsed.get("sender", ""), profile_email)
    parsed["_direction"] = direction

    # Auto-match to application
    apps = _db.get_applications()
    from .duplicate_detection import firmen_kanon
    kanon = firmen_kanon(_db)
    match_app_id, match_confidence = match_email_to_application(parsed, apps, kanon=kanon)
    # #1412 D2: bleibt die Mail unzugeordnet, weil mehrere Bewerbungen zu Titel
    # und Firma passen, stehen die Kandidaten in der Antwort (nie eine Wahl).
    kandidaten = [] if match_app_id else titel_firma_kandidaten(parsed, apps, kanon)

    # Detect status from content
    detected_status, status_confidence = detect_email_status(
        parsed.get("subject", ""),
        parsed.get("body_text", ""),
    )

    # Extract meetings
    meetings = extract_meetings_from_email(parsed)

    # Save attachments as documents
    doc_dir = _get_active_profile_document_dir()
    saved_attachments = save_attachments(parsed, str(doc_dir))

    # Check for duplicate documents and auto-import new ones
    existing_docs = _db._get_documents(_db.get_active_profile_id())
    imported_docs = []
    for att in saved_attachments:
        # Check for duplicate
        dup_id = find_duplicate_document(att["content_hash"], existing_docs)
        if dup_id:
            att["duplicate_of"] = dup_id
            att["imported"] = False
            # Remove the duplicate file
            try:
                Path(att["filepath"]).unlink(missing_ok=True)
            except Exception:
                pass
        else:
            # Import as document
            fname = att["filename"].lower()
            # Auto-detect doc_type
            doc_type = _detect_doc_type(att["filename"], "") or "sonstiges"
            did = _db.add_document({
                "filename": att["filename"],
                "filepath": att["filepath"],
                "doc_type": doc_type,
                "extracted_text": "",
                "content_hash": att["content_hash"],
            })
            att["doc_id"] = did
            att["doc_type"] = doc_type
            att["imported"] = True
            # Link to matched application
            if match_app_id:
                try:
                    _db.link_document_to_application(did, match_app_id)
                except Exception:
                    pass
            imported_docs.append(att)

    # Store the email
    attachments_meta = [
        {k: v for k, v in a.items() if k != "payload"}
        for a in saved_attachments
    ]
    email_id = _db.add_email({
        "application_id": match_app_id,
        "filename": email_path.name,
        "filepath": str(email_path),
        "subject": parsed.get("subject", ""),
        "sender": parsed.get("sender", ""),
        "recipients": parsed.get("recipients", ""),
        "sent_date": parsed.get("sent_date"),
        "direction": direction,
        "body_text": parsed.get("body_text", ""),
        "body_html": parsed.get("body_html", ""),
        "detected_status": detected_status,
        "detected_status_confidence": status_confidence,
        "match_confidence": match_confidence,
        "attachments_meta": attachments_meta,
        "meeting_extracted": False,
    })

    # Store meetings if matched to an application
    stored_meetings = []
    if match_app_id and meetings:
        stored_meetings = _mail_termine_speichern(meetings, match_app_id, email_id)
    # #1412 D1: "Termine geholt" heisst "Termine gespeichert" — bei einer
    # unzugeordneten Mail bleibt das Feld offen, das spaetere Zuordnen holt nach.
    if stored_meetings:
        _db.update_email(email_id, {"meeting_extracted": 1})

    # Add timeline event if matched
    if match_app_id:
        event_note = f"E-Mail: {parsed.get('subject', 'Ohne Betreff')}"
        if direction == "ausgang":
            event_note = f"Ausgehende Mail: {parsed.get('subject', '')}"
        _db.add_application_event(match_app_id, "email_" + direction, event_note)

    # #225: Kontaktdaten aus E-Mail automatisch in Bewerbung übernehmen
    contact_updated = False
    if match_app_id and direction == "eingang":
        sender = parsed.get("sender", "")
        # Extract email and name from sender (e.g. "Max Müller <max@firma.de>")
        import re as _re_email
        email_match = _re_email.search(r'[\w.+-]+@[\w.-]+\.\w+', sender)
        name_match = _re_email.match(r'^([^<]+?)\s*<', sender)
        sender_email = email_match.group(0) if email_match else ""
        sender_name = name_match.group(1).strip().strip('"') if name_match else ""

        if sender_email or sender_name:
            conn = _db.connect()
            app_row = conn.execute(
                "SELECT kontakt_email, ansprechpartner FROM applications WHERE id=?",
                (match_app_id,)
            ).fetchone()
            updates = {}
            if app_row:
                if sender_email and not app_row["kontakt_email"]:
                    updates["kontakt_email"] = sender_email
                if sender_name and not app_row["ansprechpartner"]:
                    updates["ansprechpartner"] = sender_name
            if updates:
                set_clause = ", ".join(f"{k}=?" for k in updates)
                conn.execute(
                    f"UPDATE applications SET {set_clause}, updated_at=? WHERE id=?",
                    (*updates.values(), _uhr.jetzt(), match_app_id)
                )
                conn.commit()
                contact_updated = True

    # Find matched application info for response
    matched_app = None
    if match_app_id:
        for a in apps:
            if a.get("id") == match_app_id:
                matched_app = {"id": a["id"], "title": a.get("title"), "company": a.get("company")}
                break

    return {
        "status": "ok",
        "email_id": email_id,
        "contact_updated": contact_updated,
        "parsed": {
            "subject": parsed.get("subject", ""),
            "sender": parsed.get("sender", ""),
            "recipients": parsed.get("recipients", ""),
            "sent_date": parsed.get("sent_date"),
            "direction": direction,
            "body_preview": (parsed.get("body_text") or "")[:500],
            "attachment_count": len(parsed.get("attachments", [])),
        },
        "match": {
            "application": matched_app,
            "confidence": match_confidence,
            "mehrdeutig": len(kandidaten) > 1,
            "kandidaten": kandidaten,
        },
        "detected_status": {
            "status": detected_status,
            "confidence": status_confidence,
        },
        "meetings": [
            {k: v for k, v in m.items() if k != "payload"}
            for m in stored_meetings
        ],
        "attachments": [
            {k: v for k, v in a.items() if k not in ("payload", "filepath")}
            for a in saved_attachments
        ],
        "imported_documents": len(imported_docs),
    }


@app.post("/api/emails/{email_id}/confirm-match")
async def api_confirm_email_match(email_id: str, request: Request):
    """Confirm or override auto-matched application for an email."""
    profile_id = _get_active_profile_id()
    data = await request.json()
    app_id = data.get("application_id")
    if not app_id:
        return JSONResponse({"error": "application_id ist erforderlich"}, status_code=400)

    em = _get_email_for_active_profile(email_id)
    if not profile_id or not em:
        return JSONResponse({"error": "E-Mail nicht gefunden"}, status_code=404)
    if not _get_application_row_for_active_profile(app_id):
        return JSONResponse({"error": "Bewerbung nicht gefunden"}, status_code=404)

    _db.update_email(
        email_id,
        {"application_id": app_id, "match_confidence": 1.0, "is_processed": 1},
        profile_id=profile_id,
    )

    # Link any imported documents to the application
    for att in (em.get("attachments_meta") or []):
        doc_id = att.get("doc_id")
        if doc_id:
            try:
                _db.link_document_to_application(doc_id, app_id, profile_id=profile_id)
            except Exception:
                pass

    # Termine nachziehen, wenn noch keine gespeichert sind (#1412 D1). Die
    # Quelldatei wird neu gelesen, damit auch ein Termin im ICS-Anhang
    # ankommt; der Mailtext allein ist der Rueckfall.
    termine = []
    if not em.get("meeting_extracted"):
        from .services.email_service import extract_meetings_from_email, parse_email_file
        parsed_mail = None
        if em.get("filepath") and Path(em["filepath"]).exists():
            try:
                parsed_mail = parse_email_file(em["filepath"])
            except Exception as exc:  # noqa: BLE001 — Rueckfall auf den Text
                logger.warning("Mail %s nicht neu gelesen: %s", email_id, exc)
        if parsed_mail is None:
            parsed_mail = {"subject": em.get("subject", ""),
                           "body_text": em.get("body_text", ""),
                           "body_html": em.get("body_html", ""),
                           "attachments": []}
        meetings = extract_meetings_from_email(parsed_mail)
        termine = _mail_termine_speichern(meetings, app_id, email_id)
        if termine or not meetings:
            _db.update_email(email_id, {"meeting_extracted": 1}, profile_id=profile_id)

    return {"status": "ok",
            "meetings": [{k: v for k, v in m.items() if k != "payload"} for m in termine],
            "detected_status": em.get("detected_status")}


@app.post("/api/emails/{email_id}/apply-status")
async def api_apply_email_status(email_id: str, request: Request):
    """Apply the detected status from an email to the linked application."""
    profile_id = _get_active_profile_id()
    data = await request.json()
    status = data.get("status")
    if not status:
        return JSONResponse({"error": "status ist erforderlich"}, status_code=400)

    em = _get_email_for_active_profile(email_id)
    if not profile_id or not em:
        return JSONResponse({"error": "E-Mail nicht gefunden"}, status_code=404)
    if not em.get("application_id"):
        return JSONResponse({"error": "E-Mail ist keiner Bewerbung zugeordnet"}, status_code=400)

    app_id = em["application_id"]
    # #1094: ueber den Lebenszyklus-Dienst — geprueft, mit allen Folgen,
    # und mit EINEM Timeline-Eintrag (vorher schrieb der Endpunkt nach dem
    # Statuswechsel ein zweites Ereignis mit demselben Status).
    from .services import bewerbung_lebenszyklus as _lz
    erg = _lz.status_wechseln(_db, app_id, status,
                              f"Status aus E-Mail: {em.get('subject', '')}",
                              profile_id=profile_id)
    if not erg["ok"]:
        code = 404 if erg["grund"] == "nicht_gefunden" else 400
        return JSONResponse({"error": erg["fehler"]}, status_code=code)
    _db.update_email(email_id, {"is_processed": 1}, profile_id=profile_id)

    # Extract rejection feedback if applicable
    if status == "abgelehnt":
        from .services.email_service import extract_rejection_feedback
        feedback = extract_rejection_feedback(em.get("body_text", ""))
        if feedback:
            _db.add_application_event(app_id, "notiz", f"Feedback aus Absage:\n{feedback}")

    return {"status": "ok", "applied_status": status}


@app.get("/api/emails")
def api_list_emails():
    """List all emails for the active profile."""
    emails = _db.get_all_emails()
    # #1412 D2: bei einer unzugeordneten Mail die Bewerbungen nennen, die zu
    # Titel und Firma passen — die Auswahl zeigt sie oben.
    offen = [e for e in emails if not e.get("application_id")]
    if offen:
        from .duplicate_detection import firmen_kanon
        from .services.email_service import titel_firma_kandidaten
        apps = _db.get_applications()
        kanon = firmen_kanon(_db)
        for e in offen:
            e["kandidaten"] = titel_firma_kandidaten(
                {"subject": e.get("subject"), "sender": e.get("sender")}, apps, kanon)
    return {"emails": emails, "count": len(emails)}


@app.get("/api/emails/{email_id}")
def api_get_email(email_id: str):
    """Get a single email with full body."""
    em = _get_email_for_active_profile(email_id)
    if not em:
        return JSONResponse({"error": "E-Mail nicht gefunden"}, status_code=404)
    if not em.get("application_id"):
        from .duplicate_detection import firmen_kanon
        from .services.email_service import titel_firma_kandidaten
        em["kandidaten"] = titel_firma_kandidaten(
            {"subject": em.get("subject"), "sender": em.get("sender")},
            _db.get_applications(), firmen_kanon(_db))
    return em


@app.get("/api/applications/{app_id}/emails")
def api_get_application_emails(app_id: str):
    """List all emails linked to a specific application."""
    profile_id = _get_active_profile_id()
    if not profile_id or not _get_application_row_for_active_profile(app_id):
        return JSONResponse({"error": "Bewerbung nicht gefunden"}, status_code=404)
    emails = _db.get_emails_for_application(app_id, profile_id=profile_id)
    return {"emails": emails, "count": len(emails)}


@app.post("/api/emails/{email_id}/create-application")
async def api_create_application_from_email(email_id: str, request: Request):
    """Erzeugt eine neue Bewerbung aus einer unzugeordneten E-Mail und verknuepft sie (#459).

    Body (optional): {title, company} — Felder zum manuellen Ueberschreiben der heuristischen
    Werte. Default: Subject als Titel, Sender-Domain als Firma.
    """
    profile_id = _get_active_profile_id()
    em = _get_email_for_active_profile(email_id)
    if not profile_id or not em:
        return JSONResponse({"error": "E-Mail nicht gefunden"}, status_code=404)
    if em.get("application_id"):
        return JSONResponse(
            {"error": "E-Mail ist bereits einer Bewerbung zugeordnet"},
            status_code=400,
        )

    try:
        data = await request.json()
    except Exception:
        data = {}

    sender = (em.get("sender") or "").strip()
    subject = (em.get("subject") or "").strip()
    sender_domain = ""
    if "@" in sender:
        domain_part = sender.rsplit("@", 1)[-1]
        domain_part = domain_part.split(">")[0].strip()
        sender_domain = domain_part.split(".")[0] if domain_part else ""

    title = (data.get("title") or "").strip() or subject or "Initiativ-Anfrage"
    company = (data.get("company") or "").strip() or sender_domain or "Unbekannt"

    aid = _db.add_application({
        "title": title,
        "company": company,
        "status": "offen",
        "notes": f"Aus E-Mail erstellt: {subject}",
    })
    _db.update_email(
        email_id,
        {"application_id": aid, "match_confidence": 1.0, "is_processed": 1},
        profile_id=profile_id,
    )
    for att in (em.get("attachments_meta") or []):
        doc_id = att.get("doc_id")
        if doc_id:
            try:
                _db.link_document_to_application(doc_id, aid, profile_id=profile_id)
            except Exception:
                pass
    return {"status": "ok", "id": aid, "title": title, "company": company}


@app.delete("/api/emails/{email_id}")
async def api_delete_email(email_id: str):
    """Delete an email."""
    profile_id = _get_active_profile_id()
    em = _get_email_for_active_profile(email_id)
    if not em:
        return JSONResponse({"error": "E-Mail nicht gefunden"}, status_code=404)
    # Delete file from disk
    filepath = em.get("filepath")
    if filepath:
        try:
            Path(filepath).unlink(missing_ok=True)
        except Exception:
            pass
    _db.delete_email(email_id, profile_id=profile_id)
    return {"status": "ok"}


# === Meetings (#136) ===

@app.get("/api/meetings")
def api_upcoming_meetings(days: int = 30):
    """Get upcoming meetings for the dashboard widget."""
    meetings = _db.get_upcoming_meetings(days=days)
    return {"meetings": meetings, "count": len(meetings)}


@app.get("/api/meetings/export.ics")
def api_meetings_export_ics():
    """Export all planned meetings as a single .ics calendar file (#310).

    v1.8.0-beta.3 (J4.1/#481): Kern nach services/ics_service.py extrahiert
    — jetzt mit RFC-5545-Escaping (Kommas/Semikolons/mehrzeilige Notizen
    zerbrachen vorher die Datei) und 75-Oktett-Line-Folding. Gleicher Kern
    wie das MCP-Tool `termine_ics_exportieren`.
    """
    from .services.ics_service import build_meetings_ics
    ics_content, _count = build_meetings_ics(_db)

    from starlette.responses import Response
    return Response(
        content=ics_content,
        media_type="text/calendar",
        headers={
            "Content-Disposition": 'attachment; filename="pbp-termine.ics"',
        },
    )


@app.get("/api/meetings/calendar")
def api_meetings_calendar(days: int = 90):
    """Get all meetings + follow-ups for calendar view with collision detection (#267, #364)."""
    meetings = _db.get_upcoming_meetings(days=days)
    # Also include past meetings (last 30 days) for context
    conn = _db.connect()
    pid = _db.get_active_profile_id()
    # #1399: Termine stehen in Ortszeit ohne Zone - verglichen wird mit der Uhr der Termine.
    from .services import termin_zeit as _tz
    past_cutoff = _tz._format(datetime.now().replace(microsecond=0) - timedelta(days=30))
    now = _tz.jetzt_lokal()
    past_rows = conn.execute(
        """SELECT m.*, a.title as app_title, a.company as app_company
           FROM application_meetings m
           LEFT JOIN applications a ON m.application_id = a.id
           WHERE m.meeting_date >= ? AND m.meeting_date < ?
             AND m.status != 'abgesagt'
             AND (m.profile_id=? OR m.profile_id IS NULL)
           ORDER BY m.meeting_date ASC""",
        (past_cutoff, now, pid),
    ).fetchall()
    all_meetings = [dict(r) for r in past_rows] + meetings

    # G64 (#1087 D1): der Kalender zeigt nur ECHTE Termine. Bis v1.7.133
    # standen Nachfassungen hier als Eintraege (#364) — dieselbe Nachfassung
    # stand damit an vier Orten unter fuenf Namen. Massgeblich ist der
    # Aufgaben-Tab; hier steht nur noch die Zahl, damit der Kalender auf
    # die Arbeitsliste verweisen kann.
    follow_up_rows = conn.execute(
        """SELECT f.*, a.title as app_title, a.company as app_company
           FROM follow_ups f
           LEFT JOIN applications a ON f.application_id = a.id
           WHERE f.scheduled_date IS NOT NULL
             AND f.scheduled_date >= ?
             AND f.status = 'geplant'
             AND (a.profile_id=? OR a.profile_id IS NULL)
           ORDER BY f.scheduled_date ASC""",
        (past_cutoff, pid),
    ).fetchall()
    follow_ups = []
    for fu in follow_up_rows:
        fu = dict(fu)
        fu_type = fu.get("follow_up_type") or "nachfass"
        label = {"nachfass": "Nachfassen", "erinnerung": "Erinnerung"}.get(fu_type, fu_type.replace("_", " ").title())
        company = fu.get("app_company") or ""
        title = fu.get("app_title") or ""
        follow_ups.append({
            "id": f"followup-{fu['id']}",
            "title": f"{label}: {company}" if company else f"{label}: {title}" if title else label,
            "meeting_date": fu["scheduled_date"],
            "meeting_type": "followup",
            "app_title": title,
            "app_company": company,
            "application_id": fu.get("application_id"),
            "is_follow_up": True,
            "status": fu.get("status", "geplant"),
        })

    # Collision detection (#267): find overlapping meetings (exclude follow-ups)
    collisions = []
    sorted_m = sorted(all_meetings, key=lambda x: x.get("meeting_date", ""))
    for i, m1 in enumerate(sorted_m):
        for m2 in sorted_m[i + 1:]:
            try:
                start1 = datetime.fromisoformat(m1["meeting_date"])
                end1 = datetime.fromisoformat(m1.get("meeting_end") or m1["meeting_date"])
                if end1 == start1:
                    end1 = start1 + timedelta(hours=1)
                start2 = datetime.fromisoformat(m2["meeting_date"])
                if start2 < end1:
                    collisions.append({
                        "meeting_1": m1["id"],
                        "meeting_2": m2["id"],
                        "overlap_start": max(start1, start2).isoformat(),
                    })
            except (ValueError, TypeError):
                continue

    # Enrich meetings with category info (#417)
    _db.ensure_system_categories()
    categories = _db.get_meeting_categories()
    cat_map = {c["id"]: c for c in categories}
    for m in all_meetings:
        cat = cat_map.get(m.get("category_id"))
        if cat:
            m["category_name"] = cat["name"]
            m["category_color"] = cat["color"]

    return {
        "meetings": all_meetings,
        "collisions": collisions,
        "count": len(all_meetings),
        "nachfassen_anzahl": len(follow_ups),
        "categories": categories,
    }


@app.get("/api/activity-log")
def api_activity_log(days: int = 90, categories: str = ""):
    """Aggregated activity log from multiple sources (#373).

    Categories: termine, bewerbungen, followups, dokumente (comma-separated).
    If empty, returns all categories.
    """
    conn = _db.connect()
    pid = _db.get_active_profile_id()
    cutoff = (datetime.now() - timedelta(days=days)).isoformat()
    cat_set = set(c.strip() for c in categories.split(",") if c.strip()) if categories else None
    entries = []

    # 1. Meetings (termine) — exclude private meetings and categories with show_in_stats=0 (#394, #417)
    if not cat_set or "termine" in cat_set:
        rows = conn.execute(
            """SELECT m.id, m.meeting_date as event_date, m.title, m.meeting_type,
                      a.company as app_company, a.title as app_title, m.application_id,
                      m.is_private, m.category_id, mc.show_in_stats as cat_show_in_stats
               FROM application_meetings m
               LEFT JOIN applications a ON m.application_id = a.id
               LEFT JOIN meeting_categories mc ON m.category_id = mc.id
               WHERE m.meeting_date >= ? AND (m.profile_id=? OR m.profile_id IS NULL)
               ORDER BY m.meeting_date DESC""",
            (cutoff, pid),
        ).fetchall()
        for r in rows:
            r = dict(r)
            # Skip private meetings and categories with show_in_stats=0 (#394, #417)
            if r.get("is_private"):
                continue
            if r.get("cat_show_in_stats") == 0:
                continue
            label = r.get("title") or r.get("meeting_type") or "Termin"
            entries.append({
                "id": r["id"], "category": "termine", "event_date": r["event_date"],
                "title": label, "subtitle": f"{r.get('app_company', '')} — {r.get('app_title', '')}".strip(" —"),
                "link_type": "bewerbung", "link_id": r.get("application_id"),
            })

    # 2. Applications (bewerbungen) — applied_at events
    if not cat_set or "bewerbungen" in cat_set:
        rows = conn.execute(
            """SELECT id, title, company, applied_at, status, is_imported
               FROM applications
               WHERE COALESCE(applied_at, created_at) >= ?
                 AND (profile_id=? OR profile_id IS NULL)
               ORDER BY COALESCE(applied_at, created_at) DESC""",
            (cutoff, pid),
        ).fetchall()
        for r in rows:
            r = dict(r)
            date = r.get("applied_at") or r.get("created_at") or ""
            entries.append({
                "id": r["id"], "category": "bewerbungen", "event_date": date,
                "title": f"Bewerbung: {r['company']}" + (f" — {r['title']}" if r.get("title") else ""),
                "subtitle": r.get("status", ""),
                "link_type": "bewerbung", "link_id": r["id"],
                "is_imported": bool(r.get("is_imported")),
            })

    # 3. Follow-ups
    if not cat_set or "followups" in cat_set:
        rows = conn.execute(
            """SELECT f.id, f.scheduled_date as event_date, f.follow_up_type,
                      f.status, a.company as app_company, a.title as app_title, f.application_id
               FROM follow_ups f
               LEFT JOIN applications a ON f.application_id = a.id
               WHERE f.scheduled_date >= ?
                 AND (a.profile_id=? OR a.profile_id IS NULL)
               ORDER BY f.scheduled_date DESC""",
            (cutoff, pid),
        ).fetchall()
        for r in rows:
            r = dict(r)
            label = {"nachfass": "Nachfassen", "erinnerung": "Erinnerung"}.get(r.get("follow_up_type", ""), r.get("follow_up_type", ""))
            entries.append({
                "id": r["id"], "category": "followups", "event_date": r["event_date"],
                "title": label, "subtitle": f"{r.get('app_company', '')} — {r.get('app_title', '')}".strip(" —"),
                "link_type": "bewerbung", "link_id": r.get("application_id"),
                "status": r.get("status", ""),
            })

    # 4. Documents (incoming emails and uploads)
    if not cat_set or "dokumente" in cat_set:
        rows = conn.execute(
            """SELECT d.id, d.created_at as event_date, d.filename, d.doc_type,
                      a.company as app_company, a.title as app_title, d.linked_application_id
               FROM documents d
               LEFT JOIN applications a ON d.linked_application_id = a.id
               WHERE d.created_at >= ? AND (d.profile_id=? OR d.profile_id IS NULL)
               ORDER BY d.created_at DESC""",
            (cutoff, pid),
        ).fetchall()
        for r in rows:
            r = dict(r)
            entries.append({
                "id": r["id"], "category": "dokumente", "event_date": r["event_date"],
                "title": r.get("filename", "Dokument"), "subtitle": r.get("doc_type", ""),
                "link_type": "dokument" if not r.get("linked_application_id") else "bewerbung",
                "link_id": r.get("linked_application_id") or r["id"],
            })

    # Sort all entries by date descending
    entries.sort(key=lambda x: x.get("event_date", ""), reverse=True)

    return {
        "entries": entries,
        "total": len(entries),
        "days": days,
    }


@app.get("/api/meetings/export.csv")
def api_meetings_csv(from_: str = "", to: str = "",
                            request: Request = None):
    """Termine als CSV exportieren (#578).

    v1.7.0-beta.13: Ergaenzt CSV-Export-Familie. MUSS vor der Parameter-
    Route /api/meetings/{meeting_id} stehen, sonst matcht FastAPI das
    `export.csv` als meeting_id und liefert 404.
    """
    zeitraum_von = (request.query_params.get("from") if request else "") or from_
    zeitraum_bis = to or ""
    conn = _db.connect()
    pid = _db.get_active_profile_id()
    sql = (
        "SELECT m.*, a.title AS app_title, a.company AS app_company "
        "FROM application_meetings m "
        "LEFT JOIN applications a ON m.application_id = a.id "
        # #1104: der Termin hat eine eigene profile_id. Ueber die Bewerbung
        # gefiltert kamen Termine ohne Bewerbung aus allen Profilen.
        "WHERE (m.profile_id=? OR m.profile_id IS NULL)"
    )
    params: list = [pid]
    if zeitraum_von:
        sql += " AND m.meeting_date >= ?"
        params.append(zeitraum_von)
    if zeitraum_bis:
        sql += " AND m.meeting_date <= ?"
        params.append(zeitraum_bis + "T23:59:59")
    sql += " ORDER BY m.meeting_date DESC"
    rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    columns = [
        ("ID", "id"),
        ("Datum/Zeit", "meeting_date"),
        ("Titel", "title"),
        ("Typ", "meeting_type"),
        ("Bewerbung Firma", "app_company"),
        ("Bewerbung Stelle", "app_title"),
        ("Ort", "location"),
        ("Status", "status"),
        ("Notizen", "notes"),
    ]
    return _csv_response(rows, columns, "termine.csv")


@app.get("/api/meetings/{meeting_id}")
def api_get_meeting(meeting_id: str):
    """Get a single meeting."""
    row = _get_meeting_row_for_active_profile(meeting_id)
    if not row:
        return JSONResponse({"error": "Termin nicht gefunden"}, status_code=404)
    return dict(row)


@app.put("/api/meetings/{meeting_id}")
async def api_update_meeting(meeting_id: str, request: Request):
    """Update a meeting."""
    data = await request.json()
    profile_id = _get_active_profile_id()
    if not profile_id:
        return JSONResponse({"error": "Termin nicht gefunden"}, status_code=404)
    # #1123: Termin UND Folgen (Vorbereitung, Nachfassung) — dieselbe
    # Regel wie im MCP-Werkzeug meeting_bearbeiten.
    from .services import termin_folgen
    try:
        ergebnis = termin_folgen.aendern(_db, meeting_id, data,
                                         profile_id=profile_id)
    except ValueError as exc:  # #1102: unlesbare Zeit
        return JSONResponse({"error": str(exc)}, status_code=400)
    if not ergebnis.pop("geaendert", False):
        return JSONResponse({"error": "Termin nicht gefunden"}, status_code=404)
    return {"status": "ok", **ergebnis}


@app.delete("/api/meetings/{meeting_id}")
async def api_delete_meeting(meeting_id: str):
    """Cancel/delete a meeting."""
    profile_id = _get_active_profile_id()
    if not profile_id:
        return JSONResponse({"error": "Termin nicht gefunden"}, status_code=404)
    from .services import termin_folgen
    ergebnis = termin_folgen.loeschen(_db, meeting_id, profile_id=profile_id)
    if not ergebnis.pop("geloescht", False):
        return JSONResponse({"error": "Termin nicht gefunden"}, status_code=404)
    return {"status": "ok", **ergebnis}


@app.post("/api/meetings")
async def api_create_meeting(request: Request):
    """Manually create a meeting, optionally linked to an application (#394)."""
    data = await request.json()
    app_id = data.get("application_id")
    meeting_date = data.get("meeting_date")
    if not meeting_date:
        return JSONResponse(
            {"error": "meeting_date ist erforderlich"},
            status_code=400,
        )
    if app_id and not _get_application_row_for_active_profile(app_id):
        return JSONResponse({"error": "Bewerbung nicht gefunden"}, status_code=404)
    # #1102: eine Form fuer alle Termine; Unlesbares wird abgewiesen.
    from .services import termin_zeit as _termin_zeit
    try:
        meeting_date = _termin_zeit.normalisieren(meeting_date)
        if data.get("meeting_end"):
            data["meeting_end"] = _termin_zeit.normalisieren(data["meeting_end"])
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    mid = _db.add_meeting({
        "application_id": app_id or None,
        "title": data.get("title", "Termin"),
        "meeting_date": meeting_date,
        "meeting_end": data.get("meeting_end"),
        "location": data.get("location", ""),
        "meeting_url": data.get("meeting_url"),
        "meeting_type": data.get("meeting_type", "sonstiges"),
        "platform": data.get("platform"),
        "notes": data.get("notes"),
        "is_private": data.get("is_private", False),
        "duration_minutes": data.get("duration_minutes"),
        "category_id": data.get("category_id"),
    })
    # Add timeline event only if linked to an application
    if app_id:
        _db.add_application_event(app_id, "termin_erstellt", f"Termin: {data.get('title', 'Termin')} am {meeting_date}")
    return {"status": "ok", "id": mid}


@app.get("/api/applications/{app_id}/meetings")
def api_get_application_meetings(app_id: str):
    """List all meetings for a specific application."""
    profile_id = _get_active_profile_id()
    if not _get_application_row_for_active_profile(app_id):
        return JSONResponse({"error": "Bewerbung nicht gefunden"}, status_code=404)
    meetings = _db.get_meetings_for_application(app_id, profile_id=profile_id)
    return {"meetings": meetings, "count": len(meetings)}


# === Interview-Reflexionen (#824, D31, v1.7.12) ====================
# Die Reflexion existierte seit #464 ausschliesslich als MCP-Tool — im
# Frontend gab es KEINE Eingabemoeglichkeit, und genau deshalb hatten die
# drei juengsten Interviews keine Nachbereitung. Diese Endpunkte sind die
# Ursachen-Behebung; das Formular haengt in der Bewerbungs-Timeline.

@app.get("/api/applications/{app_id}/reflexionen")
def api_get_reflexionen(app_id: str):
    if not _get_application_row_for_active_profile(app_id):
        return JSONResponse({"error": "Bewerbung nicht gefunden"},
                            status_code=404)
    return {"reflexionen": _db.get_interview_reflections(app_id)}


@app.post("/api/applications/{app_id}/reflexionen")
async def api_add_reflexion(app_id: str, request: Request):
    if not _get_application_row_for_active_profile(app_id):
        return JSONResponse({"error": "Bewerbung nicht gefunden"},
                            status_code=404)
    body = await request.json()
    gefuehl = body.get("gefuehl")
    if gefuehl and not 1 <= int(gefuehl) <= 5:
        return JSONResponse({"error": "gefuehl muss 1-5 sein"},
                            status_code=400)
    rid = _db.add_interview_reflection(app_id, {
        "was_lief_gut": body.get("was_lief_gut", ""),
        "was_lief_schlecht": body.get("was_lief_schlecht", ""),
        "was_war_ueberraschend": body.get("was_war_ueberraschend", ""),
        "gefuehl": int(gefuehl) if gefuehl else None,
        "next_steps": body.get("next_steps", ""),
        "wiederverwendbare_antwort": body.get("wiederverwendbare_antwort", ""),
    }, meeting_id=body.get("meeting_id", ""))
    return {"status": "gespeichert", "reflexion_id": rid}


@app.put("/api/reflexionen/{reflexion_id}")
async def api_update_reflexion(reflexion_id: int, request: Request):
    body = await request.json()
    erlaubt = ("was_lief_gut", "was_lief_schlecht", "was_war_ueberraschend",
               "gefuehl", "next_steps", "wiederverwendbare_antwort",
               "meeting_id")
    daten = {k: body[k] for k in erlaubt if k in body}
    if "gefuehl" in daten and daten["gefuehl"]:
        if not 1 <= int(daten["gefuehl"]) <= 5:
            return JSONResponse({"error": "gefuehl muss 1-5 sein"},
                                status_code=400)
        daten["gefuehl"] = int(daten["gefuehl"])
    neu = _db.update_interview_reflection(reflexion_id, daten)
    if neu is None:
        return JSONResponse({"error": "Reflexion nicht gefunden"},
                            status_code=404)
    return {"status": "aktualisiert", "reflexion": neu}


@app.delete("/api/reflexionen/{reflexion_id}")
async def api_delete_reflexion(reflexion_id: int):
    ok = _db.delete_interview_reflection(reflexion_id)
    if not ok:
        return JSONResponse({"error": "Reflexion nicht gefunden"},
                            status_code=404)
    return {"status": "geloescht"}


@app.get("/api/interview-lehren")
def api_interview_lehren():
    """Quer-Auswertung aller Reflexionen (#824) — regelbasiert."""
    from .services.interview_lehren import lehren_auswerten
    return lehren_auswerten(_db)


@app.get("/api/meetings/{meeting_id}/ics")
def api_meeting_ics(meeting_id: str):
    """Export a single meeting as .ics file (#261, #263)."""
    row = _get_meeting_row_for_active_profile(meeting_id)
    if not row:
        return JSONResponse({"error": "Meeting nicht gefunden"}, status_code=404)

    # #1102: derselbe Weg wie der Gesamtexport — maskiert, gefaltet,
    # Zeitzonen als UTC. Vorher eine zweite Fassung ohne beides.
    from .services.ics_service import build_meeting_ics
    ics_content = build_meeting_ics(dict(row))
    if not ics_content:
        return JSONResponse({"error": "Ungültiges Meeting-Datum"}, status_code=400)

    from starlette.responses import Response
    return Response(
        content=ics_content,
        media_type="text/calendar",
        headers={
            "Content-Disposition": f'attachment; filename="termin-{meeting_id[:8]}.ics"',
        },
    )


# === Meeting Categories (#417) ===

@app.get("/api/meeting-categories")
def api_get_meeting_categories():
    """List all meeting categories for the active profile."""
    _db.ensure_system_categories()
    categories = _db.get_meeting_categories()
    return {"categories": categories}


@app.post("/api/meeting-categories")
async def api_create_meeting_category(request: Request):
    """Create a custom meeting category."""
    data = await request.json()
    name = (data.get("name") or "").strip()
    if not name:
        return JSONResponse({"error": "Name ist erforderlich"}, status_code=400)
    cid = _db.add_meeting_category({
        "name": name,
        "color": data.get("color", "#3b82f6"),
        "show_in_stats": data.get("show_in_stats", True),
    })
    return {"status": "ok", "id": cid}


@app.put("/api/meeting-categories/{category_id}")
async def api_update_meeting_category(category_id: str, request: Request):
    """Update a meeting category (name, color, show_in_stats)."""
    data = await request.json()
    if not _db.update_meeting_category(category_id, data):
        return JSONResponse({"error": "Kategorie nicht gefunden oder Systemkategorie"}, status_code=404)
    return {"status": "ok"}


@app.delete("/api/meeting-categories/{category_id}")
async def api_delete_meeting_category(category_id: str, request: Request):
    """Delete a custom category. Optional: reassign_to in body."""
    try:
        data = await request.json()
    except Exception:
        data = {}
    reassign_to = data.get("reassign_to")
    if not _db.delete_meeting_category(category_id, reassign_to=reassign_to):
        return JSONResponse({"error": "Kategorie nicht gefunden oder Systemkategorie"}, status_code=400)
    return {"status": "ok"}


@app.put("/api/jobs/{job_hash}/score")
async def api_update_job_score(job_hash: str, request: Request):
    data = await request.json()
    # v1.7.95 (#1035): eine Nachkommastelle wie ueberall, nicht abgeschnitten.
    try:
        score = round(float(data.get("score", 0)), 1)
    except (TypeError, ValueError):
        return JSONResponse({"error": "Der Score muss eine Zahl sein."},
                            status_code=400)
    _db.update_job_score(job_hash, score)
    return {"status": "ok", "score": score}


@app.put("/api/jobs/{job_hash}/pin")
async def api_toggle_job_pin(job_hash: str):
    new_state = _db.toggle_job_pin(job_hash)
    return {"status": "ok", "is_pinned": new_state}


@app.put("/api/jobs/{job_hash}")
async def api_update_job(job_hash: str, request: Request):
    """Titel, Firma, Ort, Beschreibung, Link, Anstellungsform, Umfang oder Remote aendern (#90, #1299).

    #1095: ueber denselben Dienst wie `stelle_bearbeiten` — danach stimmen
    Punkte und Faktoren mit der neuen Beschreibung, und ein neuer Ort
    bekommt eine neue Entfernung."""
    from .services import stelle_aendern as _aendern
    data = await request.json()
    erg = _aendern.aendern(_db, job_hash, data or {})
    if not erg["ok"]:
        if erg["grund"] == "leer":
            return {"status": "unveraendert"}
        code = 404 if erg["grund"] == "nicht_gefunden" else 400
        return JSONResponse({"error": erg["fehler"]}, status_code=code)
    antwort = {"status": "ok", "geaendert": sorted(k for k in erg["updates"] if k != "is_search_url")}
    if erg.get("score_neu_berechnet"):
        antwort["score"] = erg["score_neu_berechnet"]
    if erg.get("entfernung_text"):
        antwort["entfernung_hinweis"] = erg["entfernung_text"]
    # #1299: Anstellungsform, Umfang, Remote — von Hand gesetzt gilt dauerhaft.
    if erg.get("merkmale_hinweis"):
        antwort["merkmale_hinweis"] = erg["merkmale_hinweis"]
    if erg.get("remote_neu"):
        antwort["remote_neu"] = erg["remote_neu"]
    return antwort


# v1.7.0-beta.44 (#622): Beschreibung von URL nachladen (Layer B)
@app.post("/api/jobs/{job_hash}/refetch-description")
def api_refetch_description(job_hash: str):
    """Holt die Beschreibung einer Stelle aus ihrer URL nach.

    Genutzt vom JobsPage-Button 'Beschreibung nachladen'. Macht EINEN
    HTTP-GET auf job.url, parsed mit BeautifulSoup, speichert in
    jobs.description. Bei Fehler (404, Bot-Block, leerer Treffer)
    wird der `description_fetch_failed_count` hochgezaehlt — Layer C
    nutzt das fuer Backoff.
    """
    import httpx
    from .job_scraper import fetch_description_from_detail
    job = _db.get_job(job_hash)
    if not job:
        return JSONResponse({"error": "Stelle nicht gefunden"},
                             status_code=404)
    url = (job.get("url") or "").strip()
    if not url:
        return JSONResponse(
            {"error": "Stelle hat keine URL — Beschreibung muss manuell "
                      "über 'Bearbeiten' eingetragen werden."},
            status_code=400,
        )
    try:
        with httpx.Client(follow_redirects=True, timeout=15,
                           headers={"User-Agent": "PBP/1.7 (+github.com/MadGapun/PBP)"}) as client:
            # #690: grosszuegiges max_chars beim expliziten Nachladen, damit
            # lange Stellenbeschreibungen nicht bei 2000 Zeichen abgeschnitten
            # gespeichert werden (Display kappt ohnehin erst bei 20000).
            from .services import nachladen
            befund = nachladen.beschreibung_holen(
                url, client, timeout=15, max_chars=20000)
            text = befund.text
    except Exception as exc:
        _bump_refetch_failure(job_hash)
        return JSONResponse(
            {"error": f"HTTP-Fehler: {exc}", "url": url},
            status_code=502,
        )
    if befund.status == nachladen.NICHT_AUTOMATISCH:
        # #1189: die Seite wurde nie abgefragt - kein Fehlversuch, kein Backoff. Der Mensch traegt den Text selbst ein.
        return JSONResponse(
            {"error": befund.klartext(), "url": url, **befund.als_dict()}, status_code=409)
    if befund.status == nachladen.FEHLER:
        # Ein Transportfehler ist kein Befund ueber die Anzeige, sondern
        # ueber diesen Moment — und er behaelt seinen eigenen Code (502),
        # damit er nicht wie eine fehlende Beschreibung aussieht.
        _bump_refetch_failure(job_hash)
        return JSONResponse(
            {"error": befund.klartext(), "url": url,
             **befund.als_dict()}, status_code=502)
    if not text or len(text) < 50:
        # v1.7.70 (#1014): der Grund kommt vom Server. Bei einer
        # ausdruecklich entfernten Anzeige (404/410) wird die Stelle
        # aussortiert statt weiter als offene Aufgabe gefuehrt.
        antwort = {"error": befund.klartext(), "url": url,
                   "got_chars": len(text or "")}
        antwort.update(befund.als_dict())
        if befund.soll_aussortiert_werden:
            try:
                _db.dismiss_job(job_hash, reason="veraltet_url",
                                herkunft="automatik", notiz=befund.klartext())
                antwort["aussortiert"] = "veraltet_url"
            except Exception as exc:      # pragma: no cover
                antwort["aussortieren_fehlgeschlagen"] = str(exc)[:200]
        else:
            _bump_refetch_failure(job_hash)
        return JSONResponse(antwort, status_code=404)
    # #1048: Text, Snapshot (C23/#687), Gehalt, Umfang und Score an EINER
    # Stelle — der Knopf schrieb bisher nur den Text.
    nachgezogen = nachladen.text_uebernehmen(_db, job_hash, text,
                                             kopf=befund.kopf)
    _reset_refetch_failure(job_hash)
    return {
        "status": "ok",
        "chars": len(text),
        "preview": text[:200],
        "neu_ausgewertet": nachgezogen,
    }


def _bump_refetch_failure(job_hash: str) -> None:
    """Notiert eine fehlgeschlagene Beschreibungs-Holung (Backoff, #1038:
    derselbe Zaehler wie text_nachzug)."""
    from .services import text_nachzug
    text_nachzug.fehlversuch_zaehlen(_db, job_hash)


def _reset_refetch_failure(job_hash: str) -> None:
    from .services import text_nachzug
    text_nachzug.fehlversuche_loeschen(_db, job_hash)


# v1.7.0-beta.31 (#595): GET /api/jobs/{hash} wird weiter unten nach
# /api/jobs/compare registriert (Routing-Reihenfolge!). Siehe dort.


@app.post("/api/applications/{app_id}/fit-analyse")
async def api_save_app_fit_analyse(app_id: str, request: Request):
    """Save fit analysis result to an application (#84)."""
    profile_id = _get_active_profile_id()
    data = await request.json()
    if not profile_id or not _db.save_fit_analyse(app_id, data, profile_id=profile_id):
        return JSONResponse({"error": "Bewerbung nicht gefunden"}, status_code=404)
    return {"status": "ok"}


@app.get("/api/applications/zombies")
def api_zombie_applications(days: int = 60):
    """Detect zombie applications â€” stuck in early status without activity (#130)."""
    zombies = _db.get_zombie_applications(days_threshold=days)
    return {"zombies": zombies, "count": len(zombies), "threshold_days": days}


@app.get("/api/applications/export")
def api_export_applications(
    format: str = "pdf",
    from_: str = "",
    to: str = "",
    request: Request = None,
):
    """Export applications as PDF or Excel.

    Query params:
        format: 'pdf' (default) or 'xlsx'
        from:   Start-Datum (YYYY-MM-DD), optional
        to:     End-Datum (YYYY-MM-DD), optional
    """
    # #1111: derselbe Dienst wie bewerbungsbericht_exportieren.
    from .services import bericht as _bericht
    # FastAPI kann 'from' nicht als Parameter-Name nutzen -> aus request holen
    zeitraum_von = (request.query_params.get("from") if request else "") or ""
    zeitraum_bis = to or ""
    export_dir = ablage.ausgabe_ordner(_db)

    if format == "xlsx":
        try:
            path = ablage.freier_pfad(export_dir, "bewerbungsbericht.xlsx")
            _bericht.erzeugen(_db, path, "xlsx", zeitraum_von, zeitraum_bis)
            return FileResponse(
                str(path),
                filename="Bewerbungsbericht.xlsx",
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
        except ImportError:
            return JSONResponse(
                {"error": "openpyxl nicht installiert. Installiere mit: pip install openpyxl"},
                status_code=501
            )
    path = ablage.freier_pfad(export_dir, "bewerbungsbericht.pdf")
    _bericht.erzeugen(_db, path, "pdf", zeitraum_von, zeitraum_bis)
    return FileResponse(
        str(path),
        filename="Bewerbungsbericht.pdf",
        media_type="application/pdf"
    )


@app.get("/api/bericht/nachweis")
def api_bericht_nachweis(to: str = "", request: Request = None):
    """Nachweis der Bewerbungsbemuehungen als PDF (#798); `from` und `to` optional."""
    from .services import bericht as _bericht
    von = (request.query_params.get("from") if request else "") or ""
    path = ablage.freier_pfad(ablage.ausgabe_ordner(_db), "nachweis-bewerbungen.pdf")
    _bericht.nachweis_erzeugen(_db, path, von, to or "")
    return FileResponse(str(path), filename="Nachweis-Bewerbungen.pdf",
                        media_type="application/pdf")


@app.get("/api/bericht/auswertung")
def api_bericht_auswertung(to: str = "", request: Request = None):
    """Auswertung fuer den Bewerber als PDF (#798); `from` und `to` optional."""
    from .services import bericht as _bericht
    von = (request.query_params.get("from") if request else "") or ""
    path = ablage.freier_pfad(ablage.ausgabe_ordner(_db), "auswertung-bewerbungen.pdf")
    _bericht.auswertung_erzeugen(_db, path, von, to or "")
    return FileResponse(str(path), filename="Auswertung-Bewerbungen.pdf",
                        media_type="application/pdf")


@app.get("/api/bericht/kennzahlen")
def api_bericht_kennzahlen(to: str = "", request: Request = None):
    """Dieselben Zahlen wie die Auswertung, fuer die Statistik-Seite (#798)."""
    from .services.auswertung_daten import auswertung_daten
    von = (request.query_params.get("from") if request else "") or ""
    return auswertung_daten(_db, von, to or "")


@app.get("/api/datenguete/umgang")
def api_datenguete_umgang():
    """#989: Wie geht PBP mit ungeprueften Angaben um?

    Die Liste im Browser muss dieselbe Reihenfolge zeigen wie die im
    Chat — sonst ist die Einstellung eine halbe.
    """
    from .services import datenguete
    jetzt = datenguete.umgang(_db)
    return {"umgang": jetzt,
            "bedeutet": datenguete.UMGANG_MIT_UNBEKANNT[jetzt],
            "moeglich": datenguete.UMGANG_MIT_UNBEKANNT}


@app.post("/api/datenguete/umgang")
async def api_datenguete_umgang_setzen(request: Request):
    from .services import datenguete
    data = await request.json()
    ergebnis = datenguete.umgang_setzen(_db, str(data.get("umgang") or ""))
    if ergebnis.get("fehler"):
        return JSONResponse(ergebnis, status_code=400)
    return ergebnis


@app.get("/api/score-verteilung")
def api_score_verteilung(nur_aktive: bool = True, schwelle: float = -1):
    """#892: Reglerspanne, Median und Farbzonen aus der echten Verteilung.

    Der Regler stand fest auf 0..20, waehrend der hoechste Score im
    Bestand bei 110 liegt. Die Grenzen kommen deshalb vom Server —
    dieselbe Rechnung im JavaScript nachzubauen waere die Bauform, die
    dieses Projekt vierzehnmal gekostet hat.
    """
    from .services import schwellen_verteilung
    antwort = schwellen_verteilung.verteilung(_db, nur_aktive=nur_aktive)
    if schwelle >= 0:
        antwort["wirkung"] = schwellen_verteilung.wirkung(
            _db, schwelle, nur_aktive=nur_aktive)
    # #1063: die Stufen kommen aus DEMSELBEN Dienst wie im Werkzeug.
    # Sie hier im JavaScript zu rechnen waere #963 im Frontend.
    try:
        from .services import schwellen_stufen as _st
        antwort["stufen"] = _st.stufen(_db)
        antwort["gewaehlt"] = {
            b: _st.gewaehlte_stufe(_db, b) for b in _st.BEREICHE}
    except Exception as exc:  # pragma: no cover
        logger.debug("Stufen fuer die Verteilung (#1063): %s", exc)
    return antwort


@app.post("/api/schwellen-stufe")
async def api_schwellen_stufe(request: Request):
    """#1063: eine benannte Stufe statt einer Zahl ohne Bezugsgroesse."""
    from .services import schwellen_stufen as _st
    daten = await request.json()
    bereich = str(daten.get("bereich") or "")
    stufe = str(daten.get("stufe") or "")
    if bereich not in _st.BEREICHE:
        return JSONResponse({"error": f"Unbekannter Bereich: {bereich!r}. "
                   f"Möglich: {', '.join(_st.BEREICHE)}"}, status_code=400)
    if stufe not in _st.SCHLUESSEL:
        return JSONResponse({"error": f"Unbekannte Stufe: {stufe!r}. "
                   f"Möglich: {', '.join(_st.SCHLUESSEL)}"}, status_code=400)
    _st.stufe_setzen(_db, bereich, stufe)
    alle = _st.stufen(_db)
    return {
        "bereich": bereich,
        "stufe": stufe,
        "wert": _st.wert_fuer(_db, bereich),
        "stufen": alle,
        "gewaehlt": {b: _st.gewaehlte_stufe(_db, b) for b in _st.BEREICHE},
    }


@app.get("/api/search-criteria")
def api_search_criteria():
    return _db.get_search_criteria()


@app.get("/api/entfernung/vorgaben")
def api_entfernung_vorgaben():
    """#1036: die Vorgaben der Entfernungsgrenze je Anstellungsform kommen
    vom Server — im Profil stand eine dritte Fassung der Tabelle. Eigener
    Endpunkt, damit leere Kriterien leer bleiben (#927)."""
    from .services import entfernung as _entf
    return {"grenzen": dict(_entf.VORGABE_GRENZE_KM),
            "sonst": _entf.VORGABE_GRENZE_SONST}


@app.post("/api/search-criteria")
async def api_set_criteria(request: Request):
    data = await request.json()
    for key, value in data.items():
        _db.set_search_criteria(key, value)
    # v1.7.117 (#1052): wer die Aufnahmeschwelle anfasst, hat sie
    # angesehen — danach schweigt der Umstellungs-Hinweis (#929).
    if "min_score_schwelle" in data:
        from .services import schwellen_umstellung as _su
        _su.abhaken(_db, "min_score_schwelle über das Dashboard")
    return {"status": "ok"}


@app.get("/api/dismiss-reasons")
def api_dismiss_reasons():
    """Get all dismiss reasons for the dismiss dialog (#108, #120).

    #1297: je Zeile `ist_standard` und `abschaltbar` - die Einstellungen
    kennzeichnen Standardgruende und bieten nur Abschaltbares zum Abschalten an.
    """
    from .services.ablehnungsgruende import NICHT_ABSCHALTBAR, ist_standardgrund
    zeilen = []
    for r in _db.get_dismiss_reasons():
        label = str(r.get("label") or "").strip()
        zeilen.append({**r, "ist_standard": ist_standardgrund(label),
                       "abschaltbar": label.lower() not in NICHT_ABSCHALTBAR})
    return zeilen


@app.get("/api/weiterverbreiter")
def api_weiterverbreiter():
    """#1125: die Liste der Kopier-Seiten (eingebaut mit Beleg + eigene) und Vorschlaege aus dem Titel-Muster."""
    from .services import weiterverbreiter as _wv
    return {"eintraege": _wv.liste(_db), "vorschlaege": _wv.vorschlaege(_db), "min_grund": _wv.MIN_GRUND}


@app.post("/api/weiterverbreiter")
async def api_weiterverbreiter_aendern(request: Request):
    """#1125: eine Aenderung an der Liste. `aktion`: hinzufuegen (name, grund) | abschalten | einschalten |
    entfernen (name) | neu_pruefen. Wirkt auf neue Treffer; bestehende nur ueber `neu_pruefen`."""
    from .services import weiterverbreiter as _wv
    try:
        data = await request.json()
    except Exception:
        data = {}
    aktion = str(data.get("aktion") or "")
    name = str(data.get("name") or "")
    if aktion == "hinzufuegen":
        erg = _wv.hinzufuegen(_db, name, str(data.get("grund") or ""))
    elif aktion in ("abschalten", "einschalten"):
        erg = _wv.schalten(_db, name, aktion == "einschalten")
    elif aktion == "entfernen":
        erg = _wv.entfernen(_db, name)
    elif aktion == "neu_pruefen":
        erg = _wv.neu_pruefen(_db)
    else:
        return JSONResponse({"status": "fehler", "fehler": "Unbekannte Aktion."}, status_code=400)
    if erg.get("status") == "fehler":
        return JSONResponse(erg, status_code=400)
    return erg


@app.post("/api/dismiss-reasons")
async def api_add_dismiss_reason(request: Request):
    """Add a custom dismiss reason (#108)."""
    data = await request.json()
    label = (data.get("label") or "").strip()
    if not label:
        return JSONResponse({"error": "Label ist erforderlich"}, status_code=400)
    rid = _db.add_dismiss_reason(label)
    return {"status": "ok", "id": rid}


@app.post("/api/dismiss-reasons/standard-wiederherstellen")
async def api_standardgruende_wiederherstellen(request: Request):
    """Alle Standardgruende zurueck (#1323), zwei Schritte.

    Ohne ``{"bestaetigt": true}`` nur die Vorschau (was angelegt, was wieder
    eingeschaltet wird), mit ``bestaetigt: true`` die Ausfuehrung. Dieselbe
    Funktion wie das Werkzeug `ablehnungsgruende_wiederherstellen`.
    """
    from .services.ablehnungsgruende import standardgruende_wiederherstellen
    try:
        data = await request.json()
    except Exception:
        data = {}
    return standardgruende_wiederherstellen(
        _db, bestaetigt=isinstance(data, dict) and data.get("bestaetigt") is True)


# v45 (#663 C20, beta.85): Ablehnungsgruende-Verwaltung
@app.patch("/api/dismiss-reasons/{reason_id}")
async def api_update_dismiss_reason(reason_id: int, request: Request):
    """Umbenennen + Aktiv-Toggle in einem Endpoint.

    beta.92: Umbenennen zieht bestehende jobs.dismiss_reason-Werte mit
    (Tippfehler-Korrektur, #663 C20-Fix) und mergt bei Namens-Kollision.
    """
    data = await request.json()
    rename_info = None
    if "label" in data:
        try:
            res = _db.rename_dismiss_reason(reason_id, data["label"])
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        if res.get("status") == "nicht_gefunden":
            return JSONResponse({"error": "Nicht gefunden"}, status_code=404)
        rename_info = res
    bestand = None
    if "is_active" in data:
        try:
            ok = _db.set_dismiss_reason_active(reason_id, bool(data["is_active"]))
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        if not ok:
            return JSONResponse({"error": "Nicht gefunden"}, status_code=404)
        if not data["is_active"]:
            # #1297 Punkt 7: was den Grund traegt, bleibt - die Oberflaeche nennt es.
            row = _db.connect().execute("SELECT label FROM dismiss_reasons WHERE id=?",
                                        (reason_id,)).fetchone()
            bestand = _db.dismiss_reason_bestand(row["label"]) if row else None
    return {"status": "ok", "rename": rename_info, "bestand": bestand}


@app.delete("/api/dismiss-reasons/{reason_id}")
async def api_delete_dismiss_reason(reason_id: int, request: Request):
    """Loescht einen Ablehnungsgrund (#663 C20-Fix, beta.92).

    Body optional ``{"reassign_to": "<label>"}`` — Pflicht, wenn der Grund
    bereits in der jobs-Tabelle verwendet wird (dann werden die Stellen
    umgehaengt statt grundlos zu werden)."""
    try:
        data = await request.json()
    except Exception:
        data = {}
    reassign_to = (data.get("reassign_to") or "").strip() or None
    try:
        res = _db.delete_dismiss_reason(reason_id, reassign_to)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    if res.get("status") == "nicht_gefunden":
        return JSONResponse({"error": "Nicht gefunden"}, status_code=404)
    return res


# v45 (#666 D19, beta.85): Tasks-API
@app.get("/api/applications/{application_id}/tasks")
def api_list_tasks_for_app(application_id: str, offen: int = 0):
    """Liefert Tasks fuer eine Bewerbung."""
    return _db.list_tasks(application_id=application_id, nur_offen=bool(offen))


@app.get("/api/tasks")
def api_list_all_tasks(offen: int = 0):
    """Liefert alle Tasks des aktiven Profils."""
    return _db.list_tasks(nur_offen=bool(offen))


@app.post("/api/applications/{application_id}/tasks")
async def api_add_task(application_id: str, request: Request):
    data = await request.json()
    if not (data.get("titel") or "").strip():
        return JSONResponse({"error": "titel ist Pflicht"}, status_code=400)
    try:
        tid = _db.add_task({
            "application_id": application_id,
            "titel": data.get("titel"),
            "beschreibung": data.get("beschreibung") or "",
            "faellig_am": data.get("faellig_am") or None,
            "typ": data.get("typ") or "custom",
        })
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return {"status": "ok", "id": tid}


@app.post("/api/tasks/{task_id}/complete")
async def api_complete_task(task_id: str, request: Request):
    payload = {}
    try:
        payload = await request.json()
    except Exception:
        pass
    notiz = (payload or {}).get("notiz") or ""
    ok = _db.complete_task(task_id, status="erledigt", notiz=notiz)
    if not ok:
        return JSONResponse({"error": "Nicht gefunden"}, status_code=404)
    return {"status": "ok"}


@app.post("/api/tasks/{task_id}/reopen")
async def api_reopen_task(task_id: str):
    ok = _db.reopen_task(task_id)
    if not ok:
        return JSONResponse({"error": "Nicht gefunden"}, status_code=404)
    return {"status": "ok"}


@app.delete("/api/tasks/{task_id}")
async def api_delete_task(task_id: str):
    from .services import papierkorb
    zeile = papierkorb.aufheben(_db, "aufgabe", task_id)
    ok = _db.delete_task(task_id)
    if not ok:
        return JSONResponse({"error": "Nicht gefunden"}, status_code=404)
    return {"status": "ok", "rueckweg": {"art": "aufgabe", "zeile": zeile} if zeile else None}


@app.post("/api/wiederherstellen")
async def api_wiederherstellen(request: Request):
    """Legt eine eben geloeschte kleine Zeile wieder an (G67, #1087 H5)."""
    from .services import papierkorb
    data = await request.json()
    if not papierkorb.wiederherstellen(_db, str(data.get("art") or ""), data.get("zeile") or {}):
        return JSONResponse({"error": "Nicht wiederherstellbar"}, status_code=400)
    return {"status": "ok"}


# === Aufgaben vollwertig bedienbar (#814/#815, D35, v1.7.12) =========

@app.post("/api/tasks")
async def api_add_free_task(request: Request):
    """Aufgabe OHNE Bewerbungsbezug anlegen (#815) — vorher unmoeglich."""
    data = await request.json()
    if not (data.get("titel") or "").strip():
        return JSONResponse({"error": "titel ist Pflicht"}, status_code=400)
    try:
        tid = _db.add_task({
            "application_id": data.get("application_id") or None,
            "titel": data.get("titel"),
            "beschreibung": data.get("beschreibung") or "",
            "faellig_am": data.get("faellig_am") or None,
            "typ": data.get("typ") or "custom",
        })
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return {"status": "ok", "id": tid}


@app.patch("/api/tasks/{task_id}")
async def api_update_task(task_id: str, request: Request):
    """Titel/Beschreibung/Faelligkeit/Typ aendern (#814) — es gab keinen
    Weg, ein Faelligkeitsdatum zu aendern."""
    data = await request.json()
    erlaubt = ("titel", "beschreibung", "faellig_am", "typ", "notiz")
    daten = {k: data[k] for k in erlaubt if k in data}
    if not daten:
        return JSONResponse({"error": "Keine Änderungen"}, status_code=400)
    ok = _db.update_task(task_id, daten)
    if not ok:
        return JSONResponse({"error": "Nicht gefunden"}, status_code=404)
    return {"status": "ok", "task": _pg.aufgabe_des_aktiven_profils(_db, task_id)}


@app.post("/api/tasks/{task_id}/hinfaellig")
async def api_task_hinfaellig(task_id: str, request: Request):
    payload = {}
    try:
        payload = await request.json()
    except Exception:
        pass
    ok = _db.complete_task(task_id, status="hinfaellig",
                           notiz=(payload or {}).get("grund") or "")
    if not ok:
        return JSONResponse({"error": "Nicht gefunden"}, status_code=404)
    return {"status": "ok"}


@app.get("/api/aufgaben")
def api_aufgaben_uebersicht(status: str = "offen"):
    """Alle Toepfe (Todos, Nachfassungen, Termine, Vorbereitung) in einer
    Sicht, gruppiert nach Faelligkeit (#815).

    Seit v1.7.31 (#976) laeuft das ueber `services/aufgaben_sicht.py` —
    denselben Weg wie das MCP-Tool `aufgaben_uebersicht`. Vorher stand
    die Aggregation hier ein zweites Mal, und der Kommentar "dieselbe
    Logik wie das MCP-Tool" stimmte bereits nicht mehr: dieser Weg kannte
    `ueberholt` und `notiz`, der andere `erledigen_mit`. Ein Kommentar
    haelt zwei Rechenwege nicht zusammen (Lehre aus #963).
    """
    from .services.aufgaben_sicht import uebersicht
    return uebersicht(_db, status=status)


@app.get("/api/dashboard/offen")
def api_dashboard_offen():
    """Der Block "Offen" auf dem Dashboard (#976, #982, #983).

    Ueberfaellig, heute und diese Woche aus derselben Quelle wie der
    Aufgaben-Tab. "Spaeter" bleibt draussen — dafuer gibt es den Tab und
    den Kalender. Der leere Zustand ist eine Zeile, kein Rahmen (#984);
    `leer` sagt das, damit die Oberflaeche es nicht selbst entscheidet.
    """
    from .services.aufgaben_sicht import dashboard_block
    return dashboard_block(_db)


# === Adzuna-Zugang (#809, B31, v1.7.12) ==============================
# Der Adapter war seit #654 fertig und lieferte nie etwas — es gab
# schlicht kein Eingabefeld fuer die beiden Keys. Speichern loest sofort
# einen Testabruf aus: kein stiller Zustand mehr, in dem die Quelle wie
# defekt aussieht, obwohl nur die Registrierung fehlt.

@app.get("/api/quellen/adzuna")
def api_adzuna_status():
    app_id = _db.get_setting("adzuna_app_id", "") or ""
    app_key = _db.get_setting("adzuna_app_key", "") or ""
    return {
        "konfiguriert": bool(app_id and app_key),
        "app_id_gesetzt": bool(app_id),
        "app_key_gesetzt": bool(app_key),
        "registrierungs_url": "https://developer.adzuna.com/",
    }


@app.post("/api/quellen/adzuna")
async def api_adzuna_speichern(request: Request):
    body = await request.json()
    app_id = (body.get("app_id") or "").strip()
    app_key = (body.get("app_key") or "").strip()
    if not app_id or not app_key:
        return JSONResponse({"error": "app_id und app_key sind Pflicht"},
                            status_code=400)
    # Erst testen, dann speichern — ein kaputter Key soll nicht als
    # 'konfiguriert' in den Settings landen.
    try:
        import httpx
        r = await run_in_threadpool(
            httpx.get,
            "https://api.adzuna.com/v1/api/jobs/de/search/1",
            params={"app_id": app_id, "app_key": app_key,
                    "results_per_page": 1, "what": "software"},
            timeout=15)
        if r.status_code in (401, 403):
            return JSONResponse(
                {"error": ("Adzuna lehnt die Keys ab (HTTP "
                           f"{r.status_code}). Auf developer.adzuna.com "
                           "prüfen — der Free Tier reicht.")},
                status_code=400)
        r.raise_for_status()
        anzahl = len((r.json() or {}).get("results") or [])
    except Exception as exc:
        return JSONResponse(
            {"error": f"Testabruf fehlgeschlagen: {exc}"},
            status_code=502)
    _db.set_setting("adzuna_app_id", app_id)
    _db.set_setting("adzuna_app_key", app_key)
    return {"status": "verbunden", "test_treffer": anzahl,
            "hinweis": ("Adzuna ist einsatzbereit — in den Quellen "
                        "aktivieren, dann läuft sie beim nächsten "
                        "Suchlauf mit.")}


# === Fahrstrecke (#950, v1.7.94) =====================================
# Erst pruefen, dann speichern — dasselbe Vorgehen wie bei Adzuna. Der
# Schluessel verlaesst den Server nie wieder: der Status sagt nur, OB
# einer eingerichtet ist.

@app.get("/api/routing")
def api_routing_status():
    from .services import routing as _routing
    return _routing.status(_db)


@app.post("/api/routing")
async def api_routing_speichern(request: Request):
    from .services import routing as _routing
    body = await request.json()
    ergebnis = _routing.schluessel_setzen(_db, body.get("schluessel") or "")
    if ergebnis.get("fehler"):
        return JSONResponse({"error": ergebnis["fehler"],
                             "befund": ergebnis.get("befund", "")},
                            status_code=400)
    if ergebnis.get("haken"):
        hinweis = ("Schlüssel gespeichert. Neue Stellen bekommen die Fahrstrecke "
                   "(nur Auto) beim nächsten Suchlauf; vorhandene zieht Claude "
                   "mit fahrstrecken_verwalten('nachziehen') nach.")
    else:
        # #1037: der Schluessel schaltet nichts ein.
        hinweis = ("Schlüssel gespeichert und geprüft. Benutzt wird er erst, "
                   "wenn du unter Suche & Bewertung › Max. Entfernung pro "
                   "Stellentyp den Haken „Echte Fahrstrecke und Fahrzeit "
                   "verwenden (nur Auto)“ setzt.")
    return {**_routing.status(_db), "status": ergebnis["status"],
            "hinweis": hinweis}


@app.put("/api/routing/aktiv")
async def api_routing_aktiv(request: Request):
    """Der Haken aus #1037 — getrennt vom Schluessel."""
    from .services import routing as _routing
    body = await request.json()
    ergebnis = _routing.haken_setzen(_db, bool(body.get("aktiv")))
    if ergebnis.get("fehler"):
        return JSONResponse({"error": ergebnis["fehler"],
                             "befund": ergebnis.get("befund", "")},
                            status_code=400)
    return {**_routing.status(_db), **ergebnis,
            "hinweis": ("Fahrstrecke (nur Auto) ist an. Vorhandene Stellen "
                        "zieht Claude mit fahrstrecken_verwalten('nachziehen') "
                        "nach, danach scores_neu_berechnen()."
                        if ergebnis["status"] == "an" else
                        "Fahrstrecke ist aus — PBP rechnet überall mit der "
                        "Luftlinie, auch wo schon eine Fahrstrecke steht. "
                        "Die Punkte zieht scores_neu_berechnen() nach.")}


@app.delete("/api/routing")
async def api_routing_entfernen():
    from .services import routing as _routing
    return {**_routing.schluessel_entfernen(_db), **_routing.status(_db),
            "hinweis": ("Schlüssel entfernt und der Haken abgenommen. PBP "
                        "rechnet überall mit der Luftlinie, auch für Stellen, "
                        "an denen schon eine Fahrstrecke steht. Die Punkte "
                        "zieht scores_neu_berechnen() nach.")}


@app.get("/api/blacklist")
def api_blacklist():
    return _db.get_blacklist()


@app.post("/api/blacklist")
async def api_add_blacklist(request: Request):
    data = await request.json()
    _db.add_to_blacklist(data["type"], data["value"], data.get("reason", ""))
    # #992-Klasse: wie ueber Claude sortiert ein Firmen-Eintrag die
    # aktiven Stellen dieser Firma gleich aus — derselbe Weg, dieselbe Regel.
    deaktiviert = 0
    if data["type"] == "firma":
        from .services import blacklist_bestand
        deaktiviert = blacklist_bestand.anwenden(
            _db, dry_run=False, nur_wert=data["value"])["deaktiviert"]
    return {"status": "ok", "stellen_deaktiviert": deaktiviert}


@app.delete("/api/blacklist/{entry_id}")
async def api_delete_blacklist(entry_id: int):
    if _db.remove_blacklist_entry(entry_id):
        return {"status": "ok"}
    return JSONResponse({"error": "Blacklist-Eintrag nicht gefunden"}, status_code=404)


MAX_UPLOAD_SIZE = 50 * 1024 * 1024  # 50 MB


def _sanitize_upload_filename(raw_name: str) -> str:
    """Normalize uploaded filenames so relative paths from drag&drop stay safe."""
    candidate = str(raw_name or "").replace("\x00", "").strip()
    candidate = PurePosixPath(candidate).name
    candidate = PureWindowsPath(candidate).name
    candidate = candidate.replace("/", "_").replace("\\", "_").strip()
    return candidate or "upload.bin"


def _resolve_upload_filepath(doc_dir: Path, raw_name: str) -> tuple[str, Path]:
    """Resolve a safe target filepath and avoid collisions on duplicate names."""
    safe_name = _sanitize_upload_filename(raw_name)
    target = doc_dir / safe_name
    stem = target.stem or "upload"
    suffix = target.suffix
    counter = 1
    while target.exists():
        target = doc_dir / f"{stem}_{counter}{suffix}"
        counter += 1
    return target.name, target


def _get_active_profile_document_dir() -> Path:
    """Use profile-specific storage to avoid filename collisions across profiles."""
    from .database import get_data_dir

    doc_dir = get_data_dir() / "dokumente"
    profile_id = _db.get_active_profile_id() if _db else None
    if profile_id:
        doc_dir = doc_dir / str(profile_id)
    doc_dir.mkdir(parents=True, exist_ok=True)
    return doc_dir


@app.post("/api/documents/upload")
async def api_upload_document(
    file: UploadFile = File(...),
    doc_type: str = Form("sonstiges"),
    position_id: str = Form(""),
    link_application_id: str = Form(""),
    create_application: str = Form(""),
):
    # Read with size check
    content = await file.read()
    if len(content) > MAX_UPLOAD_SIZE:
        return JSONResponse(
            {"error": f"Datei zu gross ({len(content) // 1024 // 1024} MB). Maximum: 50 MB."},
            status_code=413
        )

    incoming_name = file.filename or "upload.bin"
    # Reject Word temp files (~$...)
    if incoming_name.startswith("~$"):
        return JSONResponse(
            {"error": "Temporäre Word-Datei (~$...) wird nicht importiert."},
            status_code=400,
        )

    # v1.6.9 (#570): Hash-basierte Deduplizierung. Wenn dasselbe File-Inhalt
    # bereits im aktiven Profil existiert, kein Duplikat anlegen — stattdessen
    # das vorhandene Dokument verknuepfen (falls applicationId mitgegeben) und
    # in der Antwort `duplicate_of` setzen.
    import hashlib
    content_hash = hashlib.sha256(content).hexdigest()
    profile_id = _get_active_profile_id() if _db else None
    existing_doc = None
    if profile_id:
        try:
            conn = _db.connect()
            row = conn.execute(
                "SELECT id, filename FROM documents "
                "WHERE content_hash=? AND profile_id=? LIMIT 1",
                (content_hash, profile_id),
            ).fetchone()
            if row:
                existing_doc = dict(row)
        except Exception:
            # content_hash-Spalte gibt's erst ab Migration v32 — bei aelteren
            # Schemas einfach durchlaufen lassen (kein Dedup, aber kein Crash).
            pass

    if existing_doc:
        # Schon da — nicht doppelt speichern. Nur ggf. mit Application verknuepfen.
        did = existing_doc["id"]
        linked_app = None
        if link_application_id:
            try:
                _db.link_document_to_application(did, str(link_application_id))
                linked_app = str(link_application_id)
            except Exception as e:
                logger.warning("Failed to link existing doc %s to app %s: %s",
                               did, link_application_id, e)
        return {
            "status": "duplicate",
            "document_id": did,
            "filename": existing_doc.get("filename"),
            "duplicate_of": did,
            "linked_application_id": linked_app,
            "nachricht": "Dokument war schon vorhanden — wurde nur verknüpft.",
        }

    doc_dir = _get_active_profile_document_dir()
    stored_filename, filepath = _resolve_upload_filepath(doc_dir, incoming_name)
    with open(filepath, "wb") as f:
        f.write(content)

    # Try to extract text
    extracted = ""
    email_context = None
    ocr_info = None
    fname = stored_filename.lower()
    try:
        # v1.7.147 (#1143): PDF lesen (und bei Scans erkennen) dauert bei
        # grossen Dateien Sekunden.
        extracted, email_context, ocr_info = await run_in_threadpool(
            _extract_document_text, filepath)
    except ImportError as exc:
        logger.warning("Text extraction failed for %s: %s", incoming_name, exc)
        if fname.endswith(".msg"):
            filepath.unlink(missing_ok=True)
            return JSONResponse(
                {
                    "error": (
                        "Outlook-Mails (.msg) werden in dieser Installation nicht unterstützt. "
                        "Das Paket 'extract-msg' fehlt oder konnte nicht installiert werden."
                    ),
                    "hinweis": (
                        "Bitte PBP neu installieren (INSTALLIEREN.bat). "
                        "Falls das Problem bestehen bleibt: "
                        "Die Mail in Outlook öffnen und als .eml oder PDF speichern, "
                        "dann hier erneut hochladen. "
                        "(Datei > Speichern unter > 'Nur Text (*.eml)' oder PDF)"
                    ),
                },
                status_code=501,
            )
    except Exception as e:
        if fname.endswith((".msg", ".eml")):
            logger.warning("E-Mail extraction failed for %s: %s", incoming_name, e)
            filepath.unlink(missing_ok=True)
            return JSONResponse(
                {"error": f"E-Mail-Datei konnte nicht verarbeitet werden: {e}"},
                status_code=400,
            )
        logger.warning("Text extraction failed for %s: %s", incoming_name, e)

    # Smart detection: auto-detect doc_type if "sonstiges"
    if doc_type == "sonstiges":
        if email_context is not None:
            # #1412 D4: eine Mail wird nach Inhalt und erkanntem Status
            # eingeordnet, nicht nach ihrem Dateinamen.
            from .services.email_service import mail_dokumenttyp
            doc_type = mail_dokumenttyp(email_context.get("detected_status"),
                                        bool(email_context.get("meeting_count")))
        else:
            detected = _detect_doc_type(stored_filename, extracted)
            if detected:
                doc_type = detected

    did = _db.add_document({
        "filename": stored_filename,
        "filepath": str(filepath),
        "doc_type": doc_type,
        "extracted_text": extracted,
        "linked_position_id": position_id or None,
        "linked_application_id": link_application_id or (email_context or {}).get("match_application_id"),
        # v1.6.9 (#570): Hash mitspeichern fuer kuenftige Duplikat-Erkennung
        "content_hash": content_hash,
    })

    # Auto-link to application if requested
    linked_app = None
    if link_application_id:
        try:
            _db.link_document_to_application(did, str(link_application_id))
            linked_app = str(link_application_id)
        except Exception as e:
            logger.warning("Failed to link doc %s to app %s: %s", did, link_application_id, e)
    elif email_context and email_context.get("match_application_id"):
        try:
            _db.link_document_to_application(did, email_context["match_application_id"])
            linked_app = email_context["match_application_id"]
        except Exception as e:
            logger.warning(
                "Failed to auto-link mail doc %s to app %s: %s",
                did,
                email_context["match_application_id"],
                e,
            )
    elif create_application:
        # Create new application from detected info
        try:
            import json as _json
            app_data = _json.loads(create_application)
            aid = _db.add_application({
                "title": app_data.get("title", ""),
                "company": app_data.get("company", ""),
                "status": "beworben",
                "bewerbungsart": "mit_dokumenten",
            })
            _db.link_document_to_application(did, aid)
            linked_app = aid
        except Exception as e:
            logger.warning("Failed to create app from doc: %s", e)

    if fname.endswith((".msg", ".eml")) and extracted.strip():
        _db.update_document_extraction_status(did, "basis_analysiert")
    # v1.7.35 (#833): Eine Datei, aus der nichts herauskam, muss das
    # SAGEN. Bis hierher blieb sie auf `nicht_extrahiert` stehen und
    # tauchte in jedem `analyse_plan_erstellen` erneut als offen auf —
    # eine Endlosschleife im Arbeitsablauf, die bei jedem Versuch
    # dasselbe Nichts produzierte. `nicht_extrahiert` bleibt Dateien
    # vorbehalten, die noch nie versucht wurden.
    elif ocr_info and ocr_info.get("format") in ("leer", "nicht_unterstuetzt"):
        try:
            _db.update_document_extraction_status(did, "analysiert_leer")
        except Exception as exc:
            logger.debug("Status analysiert_leer fehlgeschlagen (%s): %s",
                         did, exc)
    # v1.7.0-beta.80 (#643/#657 Phase 3): Rauschen-Heuristik im Upload-Pfad.
    if email_context and email_context.get("is_pure_notification"):
        try:
            _db.update_document_lifecycle(did, "archiviert")
        except Exception as exc:
            logger.debug(
                "Rauschen-Archivierung fehlgeschlagen fuer %s: %s",
                did, exc,
            )

    # For email documents: apply full email intelligence (meetings, status, timeline)
    stored_meetings = []
    if email_context and linked_app:
        try:
            from .services.email_service import parse_email_file, extract_meetings_from_email

            parsed = parse_email_file(str(filepath))

            # Store meetings if detected
            meetings = extract_meetings_from_email(parsed)
            for m in meetings:
                if m.get("start"):
                    # #1102: eine unlesbare Zeit kostet nur diesen Termin —
                    # nicht die uebrigen und nicht den Timeline-Eintrag der Mail.
                    mid = _termin_aus_mail({
                        "application_id": linked_app,
                        "title": m.get("title", "Termin"),
                        "meeting_date": m["start"],
                        "meeting_end": m.get("end"),
                        "location": m.get("location", ""),
                        "meeting_url": m.get("meeting_url"),
                        "platform": m.get("platform"),
                        "meeting_type": "interview",
                    })
                    if mid:
                        stored_meetings.append({"id": mid, **m})

            # Add timeline event
            direction = email_context.get("direction", "eingang")
            subject = parsed.get("subject", "Ohne Betreff")
            if direction == "ausgang":
                event_note = f"Ausgehende Mail: {subject}"
            else:
                event_note = f"E-Mail: {subject}"
            _db.add_application_event(linked_app, f"email_{direction}", event_note)
        except Exception as e:
            logger.warning("Email intelligence for doc %s failed: %s", did, e)

    # J5 (#525, v1.8.0-beta.4): Job-Newsletter erkennen und die enthaltenen
    # Stellen direkt in den Pool uebernehmen (Ebene 0 KI-frei). Die Mail
    # selbst wird nach erfolgreicher Uebernahme archiviert — ihr Wert
    # steckt jetzt in den Stellen, nicht im Dokument.
    newsletter_result = None
    if fname.endswith((".eml", ".msg")):
        try:
            from .services.email_service import parse_email_file
            from .services import newsletter_service
            parsed_nl = parse_email_file(str(filepath))
            quelle = newsletter_service.erkennung(parsed_nl, _db)
            if quelle:
                newsletter_result = newsletter_service.verarbeite_newsletter(
                    _db, parsed_nl, quelle["label"])
                newsletter_result["erkannt_ueber"] = quelle["erkannt_ueber"]
                if newsletter_result.get("status") in ("uebernommen", "hinweise_notiert"):
                    try:
                        _db.update_document_lifecycle(did, "archiviert")
                        newsletter_result["dokument"] = "archiviert"
                    except Exception:
                        pass
        except Exception as exc:  # noqa: BLE001 — Newsletter-Pfad ist Zusatz
            logger.debug("Newsletter-Erkennung uebersprungen fuer %s: %s",
                         stored_filename, exc)

    # #1412 D5: was PBP in der Mail erkannt hat, gehoert in die Antwort — der
    # Status wird nur ANGEBOTEN, nie gesetzt.
    erkannt = None
    if email_context is not None:
        from .services.email_service import status_angebot
        aktuell = None
        if linked_app:
            app_row = _pg.bewerbung_des_aktiven_profils(_db, linked_app)
            aktuell = (app_row or {}).get("status")
        erkannt = {
            "status": email_context.get("detected_status"),
            "angebot": status_angebot(email_context.get("detected_status"), aktuell) if linked_app else None,
            "termine": len(stored_meetings),
            "dokumenttyp_sicher": doc_type != "sonstiges",
        }

    antwort = {
        "status": "ok",
        "id": did,
        "filename": stored_filename,
        "doc_type": doc_type,
        "mail_erkannt": erkannt,
        "extracted_length": len(extracted),
        "linked_application": linked_app,
        "email_context": email_context,
        "meetings": [
            {k: v for k, v in m.items() if k not in ("payload",)}
            for m in stored_meetings
        ] if stored_meetings else [],
    }
    # E19 (#750 Teil 2): OCR-Ergebnis bzw. On-Demand-Angebot in die
    # Upload-Antwort — der naechste logische Schritt steht direkt am Fund.
    if ocr_info:
        antwort["ocr"] = ocr_info
    if newsletter_result:
        antwort["newsletter"] = newsletter_result
    return antwort


# #1383: Schluesselwoerter im Dateinamen nur als WORT erkennen. Ein Teilstring-
# Vergleich machte aus "Lebenslauf_Bob_Mustermann.docx" eine Vorlage ("muster"),
# aus "Attest" ein Test-Dokument ("test"), aus "Wissenschaftler" ein
# Referenzdokument ("wissen"). Regeln:
#  * Wort = Folge von Buchstaben; Trenner sind _ - Leerzeichen . Ziffern.
#  * Ein Wort trifft, wenn es das Schluesselwort ist (auch Mehrzahl e/en/n/s).
#  * Lange, eindeutige Woerter (ab 7 Buchstaben) zaehlen auch am Rand eines
#    Kompositums ("Arbeitszeugnis", "Standardlebenslauf" als Lebenslauf).
#  * Wendungen mit Trennzeichen ("interview confirmation") bleiben ein
#    Teilstring-Vergleich; sie sind lang genug, um eindeutig zu sein.
_NAME_NUR_WORT = frozenset({"standard", "generic", "entwurf", "chaotisch"})
_NAME_PLURAL = ("", "e", "en", "n", "s")


def _name_hat(fname: str, schluessel) -> bool:
    import re as _re
    woerter = _re.findall(r"[a-zäöüß]+", fname.lower())
    for kw in schluessel:
        kw = kw.lower()
        if not _re.fullmatch(r"[a-zäöüß]+", kw):
            if kw in fname.lower():
                return True
            continue
        rand = len(kw) >= 7 and kw not in _NAME_NUR_WORT
        for w in woerter:
            if any(w == kw + suf for suf in _NAME_PLURAL):
                return True
            if rand and (w.startswith(kw) or w.endswith(kw)):
                return True
    return False


def _detect_doc_type(filename: str, text: str) -> str | None:
    """Auto-detect document type from filename and extracted text (#131, #538).

    v1.7.0-beta.3 (#538): Erweitert um neue Cluster, weil 'sonstiges' vorher
    58% aller Dokumente aufgesogen hat. Neue Typen:
    - 'recruiter_anfrage' — Inbound-Mails von Headhuntern/Recruitern
    - 'interview_transkript', 'interview_einladung'
    - 'eingangsbestaetigung'
    - 'absage'
    - 'angebot' (Vertragsangebot)
    """
    fname = filename.lower()
    text_lower = (text or "").lower()[:2000]

    # Special cases: known internal/reference documents
    if _name_hat(fname, ["master-wissen", "bewerbungs-master", "wissen"]):
        return "referenz"
    # Test/draft documents → sonstiges
    if _name_hat(fname, ["test", "chaotisch", "draft", "entwurf", "tmp"]):
        return "sonstiges"
    # Templates/Vorlagen — generic CVs not tied to a specific application.
    # #1383: "template"/"vorlage" sind eindeutig und gehen vor; wer seine Datei
    # "Lebenslauf" nennt, meint seinen Lebenslauf - die schwachen Hinweise
    # (standard, generic, muster) stehen deshalb HINTER dieser Regel.
    if _name_hat(fname, ["template", "vorlage"]):
        return "vorlage"
    if _name_hat(fname, ["lebenslauf", "cv", "resume"]):
        return "lebenslauf"
    if _name_hat(fname, ["standard", "generic", "muster"]):
        return "vorlage"

    # v1.7.0-beta.3 (#538): Neue Cluster — Reihenfolge wichtig (spezifisch zuerst)
    if _name_hat(fname, ["transkript", "transcript", "mitschrift"]):
        return "interview_transkript"
    if _name_hat(fname, ["einladung", "invitation"]) and _name_hat(fname, ["interview", "vorstell", "gespraech", "gespräch"]):
        return "interview_einladung"
    # #655 (E14, beta.77): Vor dem generischen "confirmation"-Match die
    # spezifische Interview-Bestaetigung pruefen — sonst landet "Interview
    # confirmation - 24_..." in eingangsbestaetigung statt interview_bestaetigung.
    if "interview confirmation" in fname or "interview-confirmation" in fname:
        return "interview_bestaetigung"
    if _name_hat(fname, ["eingangsbestaetigung", "eingangsbestätigung", "confirmation", "bewerbungseingang"]):
        return "eingangsbestaetigung"
    if _name_hat(fname, ["absage", "rejection", "abgelehnt"]):
        return "absage"
    if _name_hat(fname, ["arbeitsvertrag", "vertrag", "offer", "angebot", "projektangebot"]):
        return "angebot"
    if _name_hat(fname, ["spickzettel", "spick", "cheat-sheet", "cheatsheet"]):
        return "vorbereitung"
    # #655 (E14, beta.77): Interview-Bestaetigung — speziell die Termin-
    # Bestaetigungs-Mails nach erfolgter Einladung. Unterscheidet sich
    # von interview_einladung (initial Anfrage vs. konkrete Termin-Zusage).
    if _name_hat(fname, [
        "interview confirmation", "interview-confirmation",
        "confidential - interview", "confirmation - 24_",  # Datums-Pattern
        "confirmation - 20_", "confirmation - 13_",
    ]):
        return "interview_bestaetigung"
    # #655 (E14): Projekt-Update-/Zwischenfeedback-Mails von Recruitern.
    if _name_hat(fname, [
        "zwischenfeedback", "update zum projekt", "update zur projekt",
        "update zum projektanfrage",
    ]):
        return "projekt_update"
    # #655 (E14): Persoenliche Rueckmeldung nach Gespraech.
    if _name_hat(fname, [
        "persoenliche rueckmeldung", "persönliche rückmeldung",
        "persoenliche rueckmeldung zum projekt",
        "personal feedback",
    ]):
        return "gespraechs_feedback"
    # #649 (E13, beta.75): erweiterte Filename-Patterns fuer moderne
    # Recruiter-Outreach. Vorher: Recall-Problem bei "X hat Ihnen eine
    # Nachricht gesendet", "Wir suchen einen ...", "Live <ROLE> Roles..".
    if _name_hat(fname, [
        "recruiter", "headhunter", "vakanz", "opportunity", "anfrage",
        "projektanfrage", "projektangebot",
        "hat ihnen eine nachricht gesendet",
        "neue recruiting-nachricht", "recruiting-nachricht",
        "wir suchen einen", "wir suchen eine",
        "sie sind der richtige kandidat",
        "neuer job fuer dich", "neuer job für dich",
        "live ", "live_",  # "Live German Solution Architect Roles.."
        "interested?", "interested_",  # englische Outreach
        "follow-up on my last email",
        "follow-up on my project",
        "consulting opportunity",
    ]):
        return "recruiter_anfrage"

    # Filename patterns (order matters — more specific first)
    if _name_hat(fname, ["vorbereitung", "preparation", "interview-prep"]):
        return "vorbereitung"
    if _name_hat(fname, ["projektliste", "project-list", "projekte"]):
        return "projektliste"
    if _name_hat(fname, ["stellenbeschreibung", "job-description", "ausschreibung"]):
        return "stellenbeschreibung"
    if _name_hat(fname, ["lebenslauf", "cv", "resume", "curriculum", "vita"]):
        return "lebenslauf"
    if _name_hat(fname, ["anschreiben", "cover", "motivations"]):
        return "anschreiben"
    if _name_hat(fname, ["zeugnis", "arbeitszeugnis"]):
        return "zeugnis"
    if _name_hat(fname, ["referenz", "reference", "empfehlung"]):
        return "referenz"
    if _name_hat(fname, ["zertifikat", "certificate", "bescheinigung"]):
        return "zertifikat"
    if _name_hat(fname, ["foto", "bild", "bewerbungsfoto", "portrait", "photo"]):
        return "foto"
    if _name_hat(fname, ["portfolio", "mappe", "arbeitsproben"]):
        return "portfolio"

    # .md files are rarely cover letters — treat as reference/sonstiges
    if fname.endswith(".md"):
        return "referenz"

    # Text content patterns
    if text_lower:
        cv_keywords = ["berufserfahrung", "ausbildung", "kenntnisse", "werdegang",
                        "beruflicher werdegang", "work experience", "education"]
        letter_keywords = ["sehr geehrte", "bewerbung als", "mit grossem interesse",
                           "hiermit bewerbe", "ihre stellenanzeige", "dear"]
        project_keywords = ["auftraggeber", "technologien", "projektbeschreibung",
                            "projektlaufzeit", "projektzeitraum", "kunde"]
        # v1.7.0-beta.3 (#538): neue Inhalts-Cluster
        # #649 (E13, beta.75): Recall-Erweiterung fuer moderne Outreach-Pattern.
        # Vorher fielen LinkedIn/XING-Standard-Texte und englischsprachige
        # Recruiter-Mails durch und landeten in 'sonstiges'.
        recruiter_keywords = [
            "offene vakanz", "ich bin auf sie aufmerksam geworden",
            "haetten sie interesse", "darf ich ihnen die stelle vorstellen",
            "stellenanzeige", "open position", "would you be interested",
            # LinkedIn/XING-Outreach
            "hat ihnen eine nachricht gesendet",
            "neue recruiting-nachricht",
            "ich habe ihr profil",
            "ihr profil hat mich",
            "auf ihr profil aufmerksam",
            "i came across your profile",
            "i found your profile",
            "your background caught my attention",
            # Projekt-/Headhunter-Outreach
            "wir suchen einen", "wir suchen eine",
            "wir haben aktuell eine", "wir haben eine spannende",
            "projektanfrage", "projektangebot",
            "consulting opportunity",
            "freelance opportunity", "contract opportunity",
            "live roles", "live position", "live vacancy",
            "are you interested", "would you be open to",
            "let me know if you are interested",
            "please let me know",
            # Recruiter-Signaturen-Phrasen
            "talent acquisition", "talent partner",
            "ich freue mich auf ihre rueckmeldung",
            "ich freue mich auf eine rueckmeldung",
            "ich wuerde mich freuen von ihnen zu hoeren",
            "looking forward to hearing from you",
        ]
        absage_keywords = ["leider muessen wir ihnen mitteilen", "leider müssen wir ihnen",
                           "absage", "we regret to inform", "decided not to proceed",
                           "haben uns fuer einen anderen kandidaten"]
        einladung_keywords = ["wir freuen uns sie kennenzulernen", "vorstellungsgespraech",
                              "moechten wir sie zu einem", "interview einladen",
                              "we would like to invite you"]
        eingangs_keywords = ["bestaetigung des eingangs", "vielen dank fuer ihre bewerbung",
                             "thank you for your application"]
        # #655 (E14, beta.77): neue Content-Marker fuer 3 neue doc_types
        interview_bestaetigung_keywords = [
            "termin bestaetigt", "termin bestätigt",
            "interview confirmed", "confirmation of our",
            "wir bestaetigen den interview-termin",
            "bestaetigung des interview-termins",
            "der termin findet statt am",
            "your interview is scheduled for",
        ]
        projekt_update_keywords = [
            "zwischenfeedback", "kurzes update zu",
            "update zum projekt", "status-update zum projekt",
            "stand der dinge", "stand zum projekt",
            "auf den prozess gespannt warten",
            "update on the project",
        ]
        gespraechs_feedback_keywords = [
            "rueckmeldung zum gespraech", "rückmeldung zum gespräch",
            "feedback zum gespraech", "feedback zum gespräch",
            "nach unserem gespraech",
            "feedback nach dem interview",
            "feedback on our conversation",
        ]

        cv_hits = sum(1 for kw in cv_keywords if kw in text_lower)
        letter_hits = sum(1 for kw in letter_keywords if kw in text_lower)
        project_hits = sum(1 for kw in project_keywords if kw in text_lower)
        recruiter_hits = sum(1 for kw in recruiter_keywords if kw in text_lower)
        absage_hits = sum(1 for kw in absage_keywords if kw in text_lower)
        einladung_hits = sum(1 for kw in einladung_keywords if kw in text_lower)
        eingangs_hits = sum(1 for kw in eingangs_keywords if kw in text_lower)
        # #655 (E14)
        interview_bestaetigung_hits = sum(
            1 for kw in interview_bestaetigung_keywords if kw in text_lower
        )
        projekt_update_hits = sum(
            1 for kw in projekt_update_keywords if kw in text_lower
        )
        gespraechs_feedback_hits = sum(
            1 for kw in gespraechs_feedback_keywords if kw in text_lower
        )

        # Reihenfolge: spezifischere Marker zuerst, damit z.B. eine
        # Interview-Bestaetigung nicht in "interview_einladung" landet.
        if interview_bestaetigung_hits >= 1:
            return "interview_bestaetigung"
        if projekt_update_hits >= 1:
            return "projekt_update"
        if gespraechs_feedback_hits >= 1:
            return "gespraechs_feedback"
        if absage_hits >= 1:
            return "absage"
        if einladung_hits >= 1:
            return "interview_einladung"
        if eingangs_hits >= 1:
            return "eingangsbestaetigung"
        if recruiter_hits >= 1:
            return "recruiter_anfrage"
        if project_hits >= 2:
            return "projektliste"
        if letter_hits >= 2:
            return "anschreiben"
        if cv_hits >= 3:
            return "lebenslauf"

    # v1.7.24 (#961): letzter Schritt, bevor 'sonstiges' herauskommt.
    # Die Erkennung oberhalb arbeitet an Dateinamen und festen
    # Formulierungen; eine Recruiter-Mail mit unauffaelligem Betreff
    # faellt dadurch durch — auch wenn ihr Inhalt unmissverstaendlich
    # eine Ausschreibung ist.
    #
    # Bewusst GANZ HINTEN: Absage, Einladung und Bestaetigung haben
    # Vorrang. Eine Absage nennt oft dieselbe Rolle und denselben
    # Standort; sie soll nicht zur Recruiter-Anfrage werden.
    try:
        from .services.stellenangebot_erkennung import ist_stellenangebot
        if ist_stellenangebot(text or "", filename)[0]:
            return "recruiter_anfrage"
    except Exception:  # Erkennung darf den Import nie blockieren
        pass

    return None


@app.post("/api/documents/analyze-filename")
async def api_analyze_filename(request: Request):
    """Analyze filename to detect document type and match to existing applications."""
    import re
    data = await request.json()
    filename = data.get("filename", "")
    fname = filename.lower()

    # Detect document type from filename
    doc_type = _detect_doc_type(filename, "") or "sonstiges"

    # Extract company/recipient from filename
    # Common patterns: "Anschreiben_Firma_2026-03-01.pdf", "CV_Firma_Stadt.docx",
    # "Bewerbung Firma Stellentitel.pdf"
    company_hint = ""
    date_hint = ""

    # Remove extension and common prefixes
    base = re.sub(r'\.\w{2,4}$', '', filename)
    # Remove common doc type words
    cleaned = re.sub(
        r'(?i)(anschreiben|bewerbung|lebenslauf|cv|resume|cover.?letter|motivations?schreiben)',
        '', base
    )
    # Extract date (YYYY-MM-DD, DD.MM.YYYY, YYYYMMDD)
    date_match = re.search(r'(\d{4}[-_.]\d{2}[-_.]\d{2}|\d{2}[.]\d{2}[.]\d{4}|\d{8})', cleaned)
    if date_match:
        date_hint = date_match.group(1)
        cleaned = cleaned.replace(date_match.group(0), "")

    # What remains after cleanup = likely company/position name
    parts = re.split(r'[_\-\s]+', cleaned.strip())
    parts = [p.strip() for p in parts if p.strip() and len(p.strip()) > 1]
    if parts:
        company_hint = " ".join(parts)

    # Match against existing applications
    matching_apps = []
    if company_hint:
        apps = _db.get_applications()
        hint_lower = company_hint.lower()
        for app in apps:
            app_company = (app.get("company") or "").lower()
            app_title = (app.get("title") or "").lower()
            if (app_company and any(w in app_company for w in hint_lower.split())) or \
               (app_title and any(w in app_title for w in hint_lower.split())):
                matching_apps.append({
                    "id": app["id"],
                    "title": app.get("title", ""),
                    "company": app.get("company", ""),
                    "status": app.get("status", ""),
                })

    return {
        "detected_type": doc_type,
        "company_hint": company_hint,
        "date_hint": date_hint,
        "matching_applications": matching_apps,
    }


@app.get("/api/document/{doc_id}/stelle-vorschlag")
def api_dokument_stelle_vorschlag(doc_id: str):
    """#1459: was PBP fuer eine Stelle aus dieser Anzeige vorschlaegt (Titel, Firma, Ort, Adresse). Schreibt nichts."""
    from .services import stelle_aus_dokument as _sad
    erg = _sad.vorschlag(_db, doc_id)
    return erg if erg.get("status") != "nicht_gefunden" else JSONResponse(erg, status_code=404)


@app.post("/api/document/{doc_id}/stelle-anlegen")
async def api_dokument_stelle_anlegen(doc_id: str, request: Request):
    """#1459/#766: Stelle aus der abgelegten Anzeige anlegen, das Dokument ist ihr Anker.

    Koerper: ``titel``, ``firma`` (Pflicht), ``ort``, ``url``, ``force`` — oder ``job_hash``, um die Anzeige an eine
    VORHANDENE Stelle zu haengen (nach einer gemeldeten Dublette). Angelegt wird ueber denselben Weg wie mit Claude
    (`stelle_manuell_anlegen`).
    """
    from .services import stelle_aus_dokument as _sad
    daten = await request.json()
    if str(daten.get("job_hash") or "").strip():
        erg = _sad.verknuepfen(_db, doc_id, str(daten["job_hash"]).strip())
    else:
        erg = await run_in_threadpool(
            lambda: _sad.anlegen(_db, doc_id, titel=str(daten.get("titel") or ""),
                                 firma=str(daten.get("firma") or ""), ort=str(daten.get("ort") or ""),
                                 url=str(daten.get("url") or ""), force=bool(daten.get("force"))))
    if erg.get("status") == "nicht_gefunden":
        return JSONResponse(erg, status_code=404)
    return erg


@app.get("/api/sources")
def api_sources():
    """List all available job sources with active status and health (#499)."""
    from .job_scraper import SOURCE_REGISTRY
    from .services.search_service import aktive_quellen
    # #1039: defekte Quellen fliegen auch aus der GESPEICHERTEN Auswahl.
    active = aktive_quellen(_db, SOURCE_REGISTRY)
    if active is None and _db.get_active_profile_id():
        # B69 (#1087 C7): die Empfehlung fuer das Profil statt aller
        # Quellen ohne Login — und sichtbar, statt still aktiviert.
        from .services.search_service import erstauswahl
        auswahl = erstauswahl(_db, SOURCE_REGISTRY)
        active = auswahl["quellen"]
        _db.set_profile_setting("active_sources", active)
        _db.set_profile_setting("quellen_erstauswahl", {
            **auswahl, "am": _uhr.jetzt(),
            "bestaetigt": False})
    active = active or []
    rows = build_source_rows(SOURCE_REGISTRY, active)
    # #1170 U3: eine Quelle, die einen Zugangsschluessel braucht, sagt es. Vorher stand sie nach dem Anhaken auf
    # "Aktiv" und lieferte nichts, ohne dass es jemand merkte (das Muster aus #989).
    for row in rows:
        felder = (SOURCE_REGISTRY.get(row["key"]) or {}).get("api_key_settings") or []
        row["schluessel_noetig"] = bool(felder)
        row["schluessel_fehlt"] = bool(felder) and not all((_db.get_setting(f, "") or "") for f in felder)
    health_by_name = {h["scraper_name"]: h for h in _db.get_scraper_health()}
    for row in rows:
        h = health_by_name.get(row["key"])
        if not h:
            row["health"] = None
            continue
        last_count = h.get("last_count") or 0
        consec_silent = h.get("consecutive_silent") or 0
        consec_fail = h.get("consecutive_failures") or 0
        # #722: Fehlerklasse + Probe-Zeitpunkt differenzieren das frueher
        # pauschale "deaktiviert"-Badge.
        error_class = h.get("error_class")
        reactivate_at = h.get("reactivate_at")
        if not h.get("is_active"):
            if error_class == "tot":
                badge = "tot"
            elif error_class == "kaputt":
                badge = "kaputt"
            elif error_class == "blockiert":
                badge = "blockiert"
            elif reactivate_at:
                # server_weg ODER stumm-Auto-Deaktivierung: pausiert-mit-Probe
                badge = "pausiert"
            else:
                badge = "deaktiviert"
        elif consec_fail > 0:
            badge = "fehler"
        elif consec_silent >= 3:
            badge = "stumm"
        elif last_count > 0:
            badge = "ok"
        elif h.get("last_run"):
            badge = "leer"
        else:
            badge = "nie"
        row["health"] = {
            "last_run": h.get("last_run"),
            "last_success": h.get("last_success"),
            "last_count": last_count,
            "last_status_detail": h.get("last_status_detail"),
            "consecutive_silent": consec_silent,
            "consecutive_failures": consec_fail,
            "avg_time_s": h.get("avg_time_s") or 0,
            "is_active_health": bool(h.get("is_active")),
            "error_class": error_class,
            "reactivate_at": reactivate_at,
            "badge": badge,
        }
    return rows


@app.post("/api/sources")
async def api_set_sources(request: Request):
    """Set active job sources.

    #1039: eine defekte Quelle nimmt die Auswahl nicht an — auch nicht ueber
    den Knopf "empfohlene Quellen aktivieren". Abgewiesene stehen in
    `abgelehnt_defekt`, damit der Aufrufer es sagen kann.
    """
    from .job_scraper import SOURCE_REGISTRY
    from .services.search_service import ohne_defekte
    data = await request.json()
    gewuenscht = list(data.get("active_sources", []) or [])
    active = ohne_defekte(gewuenscht, SOURCE_REGISTRY)
    _db.set_profile_setting("active_sources", active)
    # B69 (#1087 C7): wer selbst auswaehlt, hat die Erstauswahl gesehen.
    _erst = _db.get_profile_setting("quellen_erstauswahl", None)
    if isinstance(_erst, dict) and not _erst.get("bestaetigt"):
        _erst["bestaetigt"] = True
        _db.set_profile_setting("quellen_erstauswahl", _erst)
    abgelehnt = [key for key in gewuenscht if key not in active]
    return {"status": "ok", "active_sources": active, "abgelehnt_defekt": abgelehnt}


@app.get("/api/sources/{source_key}/stellen")
def api_source_stellen_vorschau(source_key: str):
    """Wie viele Stellen eine Quelle im Bestand hat — und welche blieben (#1075).

    Nur eine Vorschau. Das Dashboard fragt sie nach dem Abwaehlen einer
    Quelle ab, um das Entfernen anzubieten.
    """
    from .services import stellen_nach_quelle
    return stellen_nach_quelle.entfernen(_db, source_key, dry_run=True)


@app.post("/api/sources/{source_key}/stellen-entfernen")
async def api_source_stellen_entfernen(source_key: str):
    """Entfernt die Stellen einer Quelle endgueltig (#1075).

    Stellen mit Bewerbung und Stellen, die eine gewaehlte Quelle ebenfalls
    gefunden hat, bleiben — die Antwort nennt sie.
    """
    from .services import stellen_nach_quelle
    erg = stellen_nach_quelle.entfernen(_db, source_key, dry_run=False)
    if erg.get("status") == "fehler":
        return JSONResponse({"error": erg["fehler"], **erg}, status_code=500)
    return erg


@app.post("/api/sources/{source_key}/login")
async def api_start_source_login(source_key: str):
    """Start the manual first-login flow for login-protected job sources."""
    from .job_scraper import SOURCE_REGISTRY

    source = SOURCE_REGISTRY.get(source_key)
    if source is None:
        return JSONResponse({"error": "Quelle nicht gefunden"}, status_code=404)
    if not source.get("login_erforderlich"):
        return JSONResponse({"error": "Für diese Quelle ist kein Login erforderlich"}, status_code=400)

    job_id = _db.create_background_job("quellen_login", {"source": source_key})

    def _progress(message: str, progress: int = 35):
        _db.update_background_job(job_id, "running", progress=progress, message=message)

    def _run_login():
        try:
            if source_key == "linkedin":
                from .job_scraper.linkedin import ensure_linkedin_session

                ready = ensure_linkedin_session(progress_callback=lambda message: _progress(message, 40))
            elif source_key == "xing":
                from .job_scraper.xing import ensure_xing_session

                ready = ensure_xing_session(progress_callback=lambda message: _progress(message, 40))
            else:
                # v1.6.5 (#541): klare Fehlermeldung statt generischem Exception-Text.
                # Falls ein zukuenftiger Source `login_erforderlich=True` hat, aber
                # ohne Implementation hier, kriegt der User wenigstens einen
                # nuetzlichen Hinweis statt eines kryptischen Fehlers.
                raise ValueError(
                    f"Quelle '{source_key}' braucht keinen Login-Flow im Dashboard — "
                    f"nutze sie direkt über jobsuche_starten oder die zuständige "
                    f"Browser-/Chrome-Extension. Falls du hier landest, war "
                    f"login_erforderlich fälschlich auf True gesetzt — bitte als "
                    f"Issue auf GitHub melden."
                )

            if ready:
                _db.update_background_job(
                    job_id,
                    "fertig",
                    progress=100,
                    message=f"{source['name']}: Login abgeschlossen.",
                    result={"source": source_key, "session_ready": True},
                )
            else:
                _db.update_background_job(
                    job_id,
                    "fehler",
                    progress=100,
                    message=f"{source['name']}: Login wurde nicht abgeschlossen.",
                    result={"source": source_key, "session_ready": False},
                )
        except Exception as exc:
            logger.error("Login-Start für %s fehlgeschlagen: %s", source_key, exc, exc_info=True)
            _db.update_background_job(
                job_id,
                "fehler",
                progress=100,
                message=str(exc),
                result={"source": source_key, "session_ready": False},
            )

    threading.Thread(target=_run_login, daemon=True).start()

    return {
        "status": "gestartet",
        "job_id": job_id,
        "source": source_key,
        "nachricht": f"{source['name']}: Browser wird für den Login gestartet, falls noch keine Session vorhanden ist.",
    }


@app.get("/api/cv/export/{fmt}")
def api_export_cv(fmt: str):
    """Export CV as DOCX or PDF."""
    profile = _db.get_profile()
    if not profile:
        return JSONResponse({"error": "Kein Profil vorhanden"}, status_code=404)

    from .database import get_data_dir
    from .export import generate_cv_docx, generate_cv_pdf

    export_dir = ablage.ausgabe_ordner(_db)
    name_slug = ablage.dateiname_teil(profile.get("name"), "lebenslauf")

    if fmt == "docx":
        path = ablage.freier_pfad(export_dir, f"lebenslauf_{name_slug}.docx")
        # #973: dieselbe Vorlage wie ueber Claude. Zwei Layouts fuer
        # dasselbe Dokument, je nachdem wo geklickt wurde, waere das
        # Muster aus #963/#991.
        _vorlage, _ = ablage.vorlage_finden(_db, "lebenslauf")
        generate_cv_docx(profile, path, vorlage=_vorlage)
        return FileResponse(str(path), filename=path.name,
                          media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    elif fmt == "pdf":
        path = ablage.freier_pfad(export_dir, f"lebenslauf_{name_slug}.pdf")
        generate_cv_pdf(profile, path)
        return FileResponse(str(path), filename=path.name, media_type="application/pdf")
    return JSONResponse({"error": "Format muss 'docx' oder 'pdf' sein"}, status_code=400)


@app.post("/api/cover-letter/export/{fmt}")
async def api_export_cover_letter(fmt: str, request: Request):
    """Export cover letter as DOCX or PDF."""
    data = await request.json()
    text = data.get("text", "")
    stelle = data.get("stelle", "")
    firma = data.get("firma", "")
    if not text:
        return JSONResponse({"error": "Kein Anschreiben-Text angegeben"}, status_code=400)

    profile = _db.get_profile() or {}

    from .database import get_data_dir
    from .export import generate_cover_letter_docx, generate_cover_letter_pdf

    export_dir = ablage.ausgabe_ordner(_db)
    firma_slug = ablage.dateiname_teil(firma, "bewerbung")

    if fmt == "docx":
        path = ablage.freier_pfad(export_dir, f"anschreiben_{firma_slug}.docx")
        _vorlage, _ = ablage.vorlage_finden(_db, "anschreiben")
        generate_cover_letter_docx(profile, text, stelle, firma, path,
                                   vorlage=_vorlage)
        return FileResponse(str(path), filename=path.name,
                          media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    elif fmt == "pdf":
        path = ablage.freier_pfad(export_dir, f"anschreiben_{firma_slug}.pdf")
        generate_cover_letter_pdf(profile, text, stelle, firma, path)
        return FileResponse(str(path), filename=path.name, media_type="application/pdf")
    return JSONResponse({"error": "Format muss 'docx' oder 'pdf' sein"}, status_code=400)


@app.get("/api/background-jobs/{job_id}")
def api_background_job(job_id: str):
    job = _db.get_background_job(job_id)
    if job is None:
        return JSONResponse({"error": "Not found"}, status_code=404)
    # Stale-Detection (#265). #1118: zeitzonenfest und mit der Grenze des
    # Jobs — vorher scheiterte der Vergleich immer still am TypeError.
    from .services.hintergrund_alter import abschliessen, veraltet
    if veraltet(job) and abschliessen(_db, job):
        job = _db.get_background_job(job_id) or job
    return job


# ============================================================
# Erweiterungen: optionale Komponenten (I10/#751, v1.8.0-beta.0)
# ============================================================

@app.get("/api/components")
def api_components_overview():
    """Status aller Komponenten + Ollama als mit-angezeigte Sonderrolle (D2).

    Gewoehnlicher Handler (Threadpool), kein `async def`: die Ollama-Abfrage und die Suche nach Zusatzprogrammen blockieren
    sonst den ganzen Server (#1227, gemessen 4 s ohne Ollama auf einem Windows-PC).
    """
    from .services import components as comp
    result = {"komponenten": comp.get_components_overview(_db)}
    # Ollama wird NUR angezeigt (eigenstaendig verwaltet via llm_service)
    try:
        from .services.llm_service import get_llm_service
        status = get_llm_service(_db).get_status()
        result["ollama"] = {
            "label": "Ollama (Lokale KI)",
            "verfuegbar": bool(status.ollama_available),
            "modelle": list(status.available_models or []),
            "verwaltung": "Eigener Bereich: Einstellungen › Lokale KI",
        }
    except Exception:
        result["ollama"] = {"label": "Ollama (Lokale KI)", "verfuegbar": False,
                            "verwaltung": "Eigener Bereich: Einstellungen › Lokale KI"}
    return result


@app.post("/api/components/{name}/install")
async def api_component_install(name: str):
    """Startet die Installation als Background-Job (explizite User-Aktion).

    Die Zustimmung IST der Button-Klick in der Settings-UI — der Endpoint
    wird nie automatisch aufgerufen (I10-Grundregel: kein Auto-Install).
    """
    from .services import components as comp
    if name not in comp.COMPONENT_DEFS:
        return JSONResponse({"error": f"Unbekannte Komponente '{name}'"},
                            status_code=404)
    result = comp.start_install_job(_db, name)
    if result.get("status") == "laeuft_bereits":
        return JSONResponse(
            {"error": result.get("hinweis", ""), "job_id": result.get("job_id")},
            status_code=409,
        )
    if result.get("status") != "gestartet":
        return JSONResponse({"error": result.get("fehler", "unbekannt")},
                            status_code=400)
    result["hinweis"] = "Fortschritt: GET /api/background-jobs/" + result["job_id"]
    return result


@app.post("/api/components/{name}/path")
async def api_component_set_path(name: str, payload: dict):
    """Manueller Pfad zu einem extern installierten Binary (Offline-Weg)."""
    from .services import components as comp
    pfad = (payload or {}).get("pfad", "").strip()
    if not pfad:
        return JSONResponse({"error": "pfad ist Pflicht"}, status_code=400)
    result = comp.set_manual_path(_db, name, pfad)
    if result.get("status") != "installiert":
        return JSONResponse({"error": result.get("fehler", "unbekannt")},
                            status_code=400)
    return result


@app.delete("/api/components/{name}")
async def api_component_uninstall(name: str):
    """Entfernt eine VON PBP installierte Komponente (extern bleibt heil)."""
    from .services import components as comp
    # PP26: das Entfernen wartet auf das Deinstallationsprogramm des Setups (bis zu einer Minute) -- nicht im Ereignis-Thread
    result = await run_in_threadpool(comp.uninstall_component, _db, name)
    if result.get("status") == "fehler":
        return JSONResponse({"error": result.get("fehler", "unbekannt")},
                            status_code=400)
    return result


# ============================================================
# Gekoppelte Plugins + Ingest-API v1 (J1/#504, v1.8.0-beta.2)
# Architektur D1-D4: Plugins sind externe Prozesse; Pairing per
# API-Key (sha256 in DB, Klartext einmalig); API 127.0.0.1-bound
# wie das gesamte Dashboard.
# ============================================================

@app.get("/api/plugins")
def api_plugins_list():
    from .services import plugins as plug
    return {
        "plugins": _db.get_plugins(),
        "capabilities": plug.CAPABILITIES,
        "ingest_api": f"v{plug.INGEST_API_MAJOR} (Beta — Freeze mit 1.8-Stable)",
    }


@app.post("/api/plugins/pair")
async def api_plugins_pair(payload: dict):
    """Koppelt ein Plugin (expliziter User-Schritt in der Settings-UI).

    Body: das Manifest (pbp-plugin.json-Inhalt) oder {"manifest": {...}}.
    Antwort enthaelt den API-Key GENAU EINMAL.
    """
    from .services import plugins as plug
    manifest = payload.get("manifest") if isinstance(payload, dict) and "manifest" in payload else payload
    result = plug.pair_plugin(_db, manifest or {})
    if result.get("status") != "gekoppelt":
        return JSONResponse({"error": result.get("fehler")}, status_code=400)
    return result


@app.delete("/api/plugins/{plugin_id}")
async def api_plugins_revoke(plugin_id: str):
    """Widerruft ein Plugin — der zugehoerige API-Key ist sofort tot."""
    if not _db.delete_plugin(plugin_id):
        return JSONResponse({"error": "Plugin nicht gefunden"}, status_code=404)
    return {"status": "widerrufen", "plugin_id": plugin_id}


def _require_plugin(request: Request, capability: str):
    """Key-Auth fuer Ingest-Endpoints. Liefert (plugin, None) oder
    (None, JSONResponse)."""
    from .services import plugins as plug
    api_key = request.headers.get("X-PBP-API-Key", "")
    plugin, fehler = plug.verify_key(_db, api_key, capability)
    if plugin is None:
        return None, JSONResponse(
            {"error": fehler,
             "hinweis": "Pairing: Einstellungen › Erweiterungen (Plugins) koppeln."},
            status_code=401 if "Header" in fehler or "unbekannt" in fehler else 403,
            headers={"X-PBP-Ingest-API": str(plug.INGEST_API_MAJOR)},
        )
    return plugin, None


@app.get("/api/v1/ingest/ping")
def api_ingest_ping(request: Request):
    """Verbindungs-/Key-Check fuer Plugins (Setup-Validierung)."""
    from .services import plugins as plug
    plugin, err = _require_plugin(request, "")
    if err:
        return err
    from . import __version__
    return {
        "status": "ok",
        "plugin": plugin.get("name"),
        "capabilities": plugin.get("capabilities"),
        "ingest_api": plug.INGEST_API_MAJOR,
        "pbp_version": __version__,
    }


@app.post("/api/v1/ingest/job")
async def api_ingest_job(request: Request, payload: dict):
    """Nimmt ein Stellenangebot von einem gekoppelten Plugin entgegen.

    Body: {titel, firma, url?, ort?, beschreibung?, remote?, stellenart?}.
    Laeuft durch dieselbe Pipeline wie manuell angelegte Stellen: Scoring,
    Inhalts-Duplikat-Erkennung (#641), Bewerbungs-Duplikat-Check (#317),
    Blacklist. Quelle wird 'plugin:<name>'.
    """
    plugin, err = _require_plugin(request, "ingest:job")
    if err:
        return err
    titel = str((payload or {}).get("titel") or "").strip()
    firma = str((payload or {}).get("firma") or "").strip()
    if not titel or not firma:
        return JSONResponse({"error": "titel und firma sind Pflicht"},
                            status_code=422)

    from .job_scraper import stelle_hash, calculate_score
    from .duplicate_detection import find_duplicate_job

    quelle = f"plugin:{plugin['name']}"
    url = str(payload.get("url") or "").strip()
    beschreibung = str(payload.get("beschreibung") or "")

    # v1.7.41 (#992): der Titel entscheidet mit — ohne ihn greift die
    # Ausnahme aus #790 hier nicht, und ein Plugin kann kein force.
    _bl = _db.is_company_blacklisted(firma, titel)
    if _bl:
        _db.record_blacklist_block(
            {"title": titel, "company": firma, "url": url, "source": quelle},
            {"typ": "firma", "wert": _bl.get("value"),
             "eintrag_id": _bl.get("id"), "grund": _bl.get("reason") or ""},
            kontext="plugin_ingest")
        return JSONResponse(
            {"error": f"Firma '{firma}' steht auf der Blacklist — nicht angelegt."},
            status_code=409)

    job_hash = stelle_hash(quelle, f"{firma} {titel}")
    existing = _db.get_job(job_hash)
    if existing:
        _db.record_plugin_ingest(plugin["id"], f"job (bereits vorhanden): {titel[:60]}")
        return {"status": "bereits_vorhanden",
                "job_hash": existing["hash"][-12:]}

    # #317: laufende Bewerbung mit aehnlichem Titel? Plugin kann kein
    # force — ehrliche 409-Antwort, der User entscheidet in PBP.
    try:
        # #1103: `arbeitgeber_ausgefallen` blockte bisher mit.
        apps = [a for a in _db.get_applications()
                if _bewerbung_status.laeuft(a.get("status"))]
        from .duplicate_detection import firmen_kanon
        dup = find_duplicate_job(firma, titel, url, apps,
                                 kanon=firmen_kanon(_db))
        if dup:
            kandidat = dup.get("job") or {}
            return JSONResponse(
                {"error": "Zu dieser Firma läuft bereits eine Bewerbung "
                          "mit sehr ähnlichem Titel — nicht angelegt.",
                 "duplikat": {
                     "titel": kandidat.get("title", ""),
                     "status": kandidat.get("status", ""),
                     "grund": dup.get("grund", ""),
                 }},
                status_code=409)
    except Exception as exc:  # noqa: BLE001 — Dup-Check darf Ingest nie killen
        logger.debug("Ingest-Dup-Check uebersprungen: %s", exc)

    # v1.7.36 (#987): dasselbe Nadeloehr wie der Suchlauf — sonst traegt
    # eine zugelieferte Stelle einen Score, den kein anderes Werkzeug
    # nachrechnen kann.
    from .services import scoring_kriterien as _skrit
    criteria = _skrit.fuer_scoring(_db)
    job = {
        "hash": job_hash,
        "title": titel,
        "company": firma,
        "location": str(payload.get("ort") or ""),
        "url": url,
        "source": quelle,
        "description": beschreibung,
        "remote_level": str(payload.get("remote") or "unbekannt"),
        "employment_type": str(payload.get("stellenart") or "festanstellung"),
        "_manual_entry": True,  # bewusste Zulieferung: kein Geo-Auto-Dismiss
    }
    try:
        job["score"] = calculate_score(job, criteria)
    except Exception:
        job["score"] = 0
    stats = _db.save_jobs([job])
    saved = _db.get_job(job_hash)
    _db.record_plugin_ingest(plugin["id"], f"job: {titel[:60]}")
    return {
        "status": "angelegt" if (saved and saved.get("is_active")) else "als_duplikat_markiert",
        "job_hash": (saved or {}).get("hash", job_hash)[-12:],
        "score": (saved or {}).get("score", job.get("score", 0)),
        "duplikate_erkannt": stats.get("duplikate_erkannt", 0),
    }


@app.get("/api/v1/ingest/mail-policy")
def api_ingest_mail_policy(request: Request):
    """Was ein Mail-Add-on lesen darf (#947). Ist der Ordner-Scan nicht wirksam, ist die Liste leer.

    Jedes Add-on fragt das, bevor es einen Ordner anfasst, und sendet bei jeder Scan-Mail Anbieter, Konto und Ordner mit.
    PBP prueft beim Entgegennehmen noch einmal (`modus=scan`): wer sich nicht an die Liste haelt, wird abgewiesen.
    """
    plugin, err = _require_plugin(request, "ingest:email")
    if err:
        return err
    from .services import mail_quelle
    return mail_quelle.richtlinie(_db)


@app.post("/api/v1/ingest/email")
async def api_ingest_email(request: Request, file: UploadFile = File(...), modus: str = Form("push"),
                           anbieter: str = Form(""), konto: str = Form(""), ordner: str = Form("")):
    """Nimmt eine E-Mail (.eml/.msg) von einem gekoppelten Plugin entgegen.

    Laeuft durch die volle Upload-Pipeline: Duplikat-Erkennung (#570),
    E-Mail-Intelligenz (Matching, Termine, Timeline), Auto-OCR-Angebote.

    `modus=push` (Vorgabe): der Mensch hat diese Mail bewusst geschickt - unveraendert, ohne Schalter.
    `modus=scan` (#947): das Add-on hat sie von sich aus aus einem Ordner gelesen. Dann muss der Ordner-Scan an sein und
    Anbieter, Konto und Ordner muessen GENAU mit einer Freigabe uebereinstimmen. Sonst 403 - bevor etwas gespeichert wird.
    """
    plugin, err = _require_plugin(request, "ingest:email")
    if err:
        return err
    modus = (modus or "push").strip().lower()
    if modus not in ("push", "scan"):
        return JSONResponse({"error": f"Unbekannter Modus „{modus}“.", "erlaubt": ["push", "scan"]}, status_code=400)
    freigabe_id = None
    if modus == "scan":
        from .services import mail_quelle
        urteil = mail_quelle.pruefe_scan(_db, anbieter, konto, ordner)
        if not urteil["erlaubt"]:
            return JSONResponse({"error": urteil["text"], "code": urteil["code"], "modus": "scan",
                                 "hinweis": "Die Richtlinie steht unter GET /api/v1/ingest/mail-policy."}, status_code=403)
        freigabe_id = urteil["freigabe_id"]
    result = await api_upload_document(
        file=file, doc_type="sonstiges", position_id="",
        link_application_id="", create_application="",
    )
    fname = (file.filename or "mail")[:60]
    _db.record_plugin_ingest(plugin["id"], f"email: {fname}")
    if freigabe_id:
        from .services import mail_quelle
        neu = ((result.get("newsletter") or {}).get("neu") or 0) if isinstance(result, dict) else 0
        mail_quelle.lauf_verbuchen(_db, freigabe_id, mails=1, stellen=int(neu))
        if isinstance(result, dict):
            result["quelle"] = {"modus": "scan", "freigabe": freigabe_id}
    return result


# === Mail-Ordner als Quelle: Zugangsschicht (#947) ===
#
# Die Regel sitzt in PBP (`services/mail_quelle.py`), nicht im Add-on: anbieterunabhaengig, Vorgabe AUS, harte Liste.

@app.get("/api/mail-quelle")
def api_mail_quelle():
    from .services import mail_quelle
    return mail_quelle.uebersicht(_db)


@app.post("/api/mail-quelle/scan")
async def api_mail_quelle_scan(payload: dict):
    """Ordner-Scan ein- oder ausschalten. Einschalten verlangt `bestaetigt: true` (der Mensch hat die Warnung gesehen)."""
    from .services import mail_quelle
    if payload.get("an") is True:
        erg = mail_quelle.scan_einschalten(_db, bestaetigt=payload.get("bestaetigt") is True)
        if erg["status"] == "bestaetigung_noetig":
            return JSONResponse({**erg, "error": erg["text"]}, status_code=400)
    else:
        erg = mail_quelle.scan_ausschalten(_db)
    return {**erg, "stand": mail_quelle.uebersicht(_db)}


@app.post("/api/mail-quelle/freigaben")
async def api_mail_quelle_freigabe_neu(payload: dict):
    from .services import mail_quelle
    erg = mail_quelle.freigabe_hinzufuegen(
        _db, payload.get("anbieter", ""), payload.get("ordner", ""), payload.get("konto", ""),
        posteingang_bestaetigt=payload.get("posteingang_bestaetigt") is True)
    if erg["status"] == "fehler":
        return JSONResponse({**erg, "error": erg["text"]}, status_code=400)
    return {**erg, "stand": mail_quelle.uebersicht(_db)}


@app.delete("/api/mail-quelle/freigaben/{freigabe_id}")
async def api_mail_quelle_freigabe_weg(freigabe_id: str):
    from .services import mail_quelle
    erg = mail_quelle.freigabe_entfernen(_db, freigabe_id)
    if erg["status"] == "nicht_gefunden":
        return JSONResponse({**erg, "error": erg["text"]}, status_code=404)
    return {**erg, "stand": mail_quelle.uebersicht(_db)}


@app.post("/api/mail-quelle/zuruecksetzen")
async def api_mail_quelle_zuruecksetzen():
    from .services import mail_quelle
    erg = mail_quelle.zuruecksetzen(_db)
    return {**erg, "stand": mail_quelle.uebersicht(_db)}


# === Optionaler API-Weg der KI (#1236) ===
#
# Die Karte unter Einstellungen › Lokale KI. Ohne Schluessel in der Umgebung und ohne Freigabe antwortet GET nur
# {"sichtbar": false}: die Oberflaeche zeigt dann nichts. Der Schluessel selbst steht in keiner Antwort.

@app.get("/api/api-weg")
def api_api_weg_lesen():
    from .services import api_backend
    return api_backend.uebersicht(_db)


@app.put("/api/api-weg")
async def api_api_weg_setzen(payload: dict):
    """Aufgaben freigeben oder sperren, Modell wählen, Budget setzen. Freigeben verlangt `bestaetigt: true`."""
    from .services import api_backend
    erg = api_backend.einstellungen_setzen(
        _db, aufgaben=payload.get("aufgaben"), modelle=payload.get("modelle"),
        budget_usd=payload.get("budget_usd"), bestaetigt=payload.get("bestaetigt") is True)
    if erg.get("status") in ("fehler", "bestaetigung_noetig"):
        return JSONResponse({**erg, "error": erg["text"]}, status_code=400)
    return {**erg, "stand": api_backend.uebersicht(_db)}


@app.post("/api/api-weg/pruefen")
def api_api_weg_pruefen(payload: dict = Body(default={})):
    """Die Probe: eine einzige kleine Anfrage an Anthropic. Nur auf Klick (`bestaetigt: true`); laeuft im Threadpool."""
    from .services import api_backend
    if payload.get("bestaetigt") is not True:
        return JSONResponse({"status": "bestaetigung_noetig", "error": (
            "Die Probe schickt eine kleine Anfrage an Anthropic (das Wort „ok“, nichts aus deinem Profil). "
            "Bestätige sie, damit sie läuft.")}, status_code=400)
    erg = api_backend.schluessel_pruefen(_db)
    return {**erg, "stand": api_backend.uebersicht(_db)}


@app.post("/api/jobsuche/start")
async def api_jobsuche_start(payload: dict = Body(default={})):
    """Startet die interne Jobsuche aus dem Dashboard (#461).

    #1096: derselbe Startweg wie `jobsuche_starten` und die Automatik
    (services/jobsuche_start) — mit Suchbegriff-Pruefung, #906-Warnung,
    Browser-Quellen im Lauf-Hinweis, Watchdog und Nachlauf."""
    from .services import jobsuche_start
    erg = jobsuche_start.starten(_db, quellen=payload.get("quellen") or [],
                                 keywords=payload.get("keywords") or None,
                                 herkunft="dashboard")
    status = erg["status"]
    if status == "keine_quellen":
        return JSONResponse({"status": status, "nachricht": (
            "Keine Jobbörse ausgewählt. Wähle Jobbörsen unter "
            "Einstellungen › Quellen.")}, status_code=400)
    if status == "keine_suchbegriffe":
        return JSONResponse({"status": status, "nachricht": (
            "Noch keine Suchbegriffe — ohne sie würde PBP mit allgemeinen "
            "Begriffen suchen. Lege sie unter Profil › Suche & Bewertung fest "
            "oder bitte Claude: „Hilf mir, meine Suchbegriffe festzulegen“.")},
            status_code=400)
    if status == "nur_manuelle_quellen":
        return JSONResponse({"status": status,
                             "manuelle_quellen": erg["manuelle_quellen"],
                             "nachricht": (
            "Alle ausgewählten Quellen laufen nur über den Browser mit Claude "
            "— hier gibt es nichts, was PBP selbst abfragen kann.")}, status_code=400)
    if status == "laeuft_bereits":
        return {"status": status, "job_id": erg["job_id"],
                "nachricht": "Eine Jobsuche läuft bereits."}
    if status == "kein_netz":
        # v1.7.148 (#1141): die Oberflaeche zeigt `nachricht` als Meldung
        return JSONResponse({"status": status, "nachricht": erg["nachricht"]},
                            status_code=503)

    # v1.7.0-beta.40 (#609): Elwosa kommentiert den Suchstart
    _elwosa_speak_safe("llm_task_running", ctx={"count": len(erg["quellen"])})
    result = {
        "status": "gestartet",
        "job_id": erg["job_id"],
        "quellen": erg["quellen"],
        "nachricht": (
            f"Jobsuche läuft auf {len(erg['quellen'])} Portalen. "
            "Fortschritt in der Sidebar-Statusanzeige."
        ),
    }
    if erg["manuelle_quellen"]:
        result["manuelle_quellen"] = erg["manuelle_quellen"]
    if erg["stellentyp_ohne_quelle"]:
        result["stellentyp_ohne_quelle"] = erg["stellentyp_ohne_quelle"]
    return result


@app.get("/api/jobsuche/running")
def api_jobsuche_running():
    """Return whether a jobsuche background job is currently running."""
    job = _db.get_running_background_job("jobsuche")
    if not job:
        return {"running": False}
    # Stale-Job-Erkennung (#155): Job > 30 Minuten ohne Update â†’ abbrechen
    updated = job.get("updated_at") or job.get("created_at")
    # #1118: zeitzonenfest, mit der Grenze des Laufs (LinkedIn meldet sich
    # bis zu 20 Minuten nicht), und nie, solange sein Thread noch lebt.
    from .services.hintergrund_alter import abschliessen, veraltet
    if veraltet(job) and abschliessen(_db, job):
        return {"running": False}
    return {
        "running": True,
        "job_id": job.get("id"),
        "status": job.get("status"),
        "progress": int(job.get("progress") or 0),
        "message": job.get("message") or "",
        "updated_at": updated,
    }


@app.get("/api/jobsuche/browser-quellen")
def api_jobsuche_browser_quellen():
    """Quellen, die nur im Browser liefern, samt kopierbarem Prompt (#1049).

    Liste und Prompt entstehen in `services/browser_handoff.py` — die
    Oberflaeche liest beides nur vor. Grundlage ist die gespeicherte
    Auswahl: eine gewaehlte Quelle mit Browser-Zugang hat der interne Lauf
    uebersprungen.
    """
    from .services import browser_handoff
    from .services.search_service import aktive_quellen
    auswahl = aktive_quellen(_db) or []
    eintraege = browser_handoff.browser_quellen(_db, auswahl=auswahl)
    # #1367: der Weg ohne Claude — je Quelle die Suche der Boerse mit dem
    # ersten eigenen Suchbegriff (dieselbe Adresse wie im Auftrag an Claude).
    from .job_scraper.handoff import build_handoff
    ersatz = browser_handoff._suchkriterien_begriffe(_db)
    for e in eintraege:
        begriff = ((e.get("suchbegriffe") or ersatz or [""])[0])
        try:
            paket = build_handoff(e["key"], begriff)
        except Exception:  # pragma: no cover - ein fehlender Link stoppt die Karte nicht
            paket = {}
        e["such_link"] = paket.get("url", "") if paket.get("status") == "handoff" else ""
    # #1367: ausstehend seit dem letzten Suchlauf, und ob der Mensch den Teil uebersprungen hat
    from .services.workspace_service import browser_stand
    stand = browser_stand(_db, _db.get_profile_setting("last_search_at"), auswahl=auswahl)
    # #1436: Einklapp-Zustand der Karte und der Auftrag "Suche pflegen mit Claude".
    return {"quellen": eintraege, "prompt": browser_handoff.prompt(eintraege),
            "ausstehend": stand["keys"], "uebersprungen": stand["uebersprungen"],
            "offen": browser_handoff.karte_offen(_db),
            "pflege_prompt": browser_handoff.pflege_prompt(browser_handoff.pflegbare_quellen(_db, auswahl=auswahl))}


@app.put("/api/jobsuche/browser-quellen/ueberspringen")
async def api_jobsuche_browser_quellen_ueberspringen(request: Request):
    """Den Browser-Teil der Suche fuer den aktuellen Suchlauf ueberspringen (#1367).

    Gilt bis zum naechsten Suchlauf; `ueberspringen: false` nimmt es zurueck.
    """
    from .services.workspace_service import browser_ueberspringen
    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict) or not isinstance(body.get("ueberspringen"), bool):
        return JSONResponse({"error": "ueberspringen muss true oder false sein"}, status_code=400)
    stand = browser_ueberspringen(_db, body["ueberspringen"])
    return {"status": "ok", "uebersprungen": stand["uebersprungen"], "offen": stand["offen"]}


@app.put("/api/jobsuche/browser-quellen/offen")
async def api_jobsuche_browser_quellen_offen(request: Request):
    """Karte "Diese Quellen laufen nur ueber den Browser" ein- oder ausklappen (#1436, Zustand im Profil)."""
    from .services import browser_handoff
    body = await request.json()
    offen = body.get("offen")
    if not isinstance(offen, bool):
        return JSONResponse({"error": "offen muss true oder false sein"}, status_code=400)
    _db.set_profile_setting(browser_handoff.KARTE_OFFEN, offen)
    return {"status": "ok", "offen": browser_handoff.karte_offen(_db)}


@app.get("/api/suchprofile")
def api_suchprofile():
    """Suchbegriffe je Quelle zum Pflegen in den Einstellungen (#1436).

    Nur Quellen, deren Begriffe PBP auch liest (Auftrag an Claude, interner Lauf) oder die schon ein Profil haben.
    """
    from .services import browser_handoff
    from .services.search_service import aktive_quellen
    quellen = browser_handoff.pflegbare_quellen(_db, auswahl=aktive_quellen(_db) or [])
    return {"quellen": quellen, "pflege_prompt": browser_handoff.pflege_prompt(quellen)}


@app.put("/api/suchprofile/{portal}")
async def api_suchprofil_speichern(portal: str, request: Request):
    """Suchbegriffe einer Quelle speichern (#1436) - derselbe Weg wie das Werkzeug suchprofil_aktualisieren."""
    from .services import browser_handoff
    from .services.search_service import aktive_quellen
    key = (portal or "").strip().lower()
    erlaubt = {q["key"] for q in browser_handoff.pflegbare_quellen(_db, auswahl=aktive_quellen(_db) or [])}
    if key not in erlaubt:
        return JSONResponse({"error": "Für diese Quelle liest PBP keine eigenen Suchbegriffe."}, status_code=400)
    body = await request.json()
    felder = {}
    for feld in ("primaere_suchen", "sekundaere_suchen", "nicht_verwenden"):
        wert = body.get(feld, [])
        if not isinstance(wert, list) or not all(isinstance(w, str) for w in wert):
            return JSONResponse({"error": f"{feld} muss eine Liste von Texten sein"}, status_code=400)
        felder[feld] = wert
    browser_handoff.profil_speichern(_db, key, **felder)
    quellen = browser_handoff.pflegbare_quellen(_db, auswahl=aktive_quellen(_db) or [])
    return {"status": "ok", "quelle": next((q for q in quellen if q["key"] == key), None)}


@app.get("/api/jobsuche/last")
def api_jobsuche_last():
    """Return the most recently finished jobsuche job (#487 Status-Badge).

    v1.7.91 (#1033): der Endpunkt las `neue_stellen` — einen Schluessel,
    den kein Suchlauf je geschrieben hat. Das Ergebnis traegt die Zahl
    unter `total`, und der Hinweis in der Navigation meldete deshalb nach
    JEDEM Lauf "0 neue Stellen". Der Timeout-Zaehler suchte den Status
    in `quellen` (dort stehen nur Zahlen je Quelle) statt in
    `quellen_status` und blieb immer 0. Und ein abgebrochener Lauf kam
    ebenfalls als "fertig" an, weil das Frontend den Status nicht las.
    """
    job = _db.get_last_finished_background_job("jobsuche")
    if not job:
        return {"vorhanden": False}
    result = job.get("result") if isinstance(job.get("result"), dict) else {}

    def _zahl(wert):
        try:
            return int(wert) if wert is not None else None
        except (TypeError, ValueError):
            return None

    quellen_status = result.get("quellen_status") or {}
    zaehler = {"ok": 0, "timeout": 0, "fehler": 0, "uebersprungen": 0}
    if isinstance(quellen_status, dict):
        for info in quellen_status.values():
            status = str((info or {}).get("status") or "").lower() if isinstance(info, dict) else ""
            if status == "timeout":
                zaehler["timeout"] += 1
            elif status in ("ok", "erfolg", "success"):
                zaehler["ok"] += 1
            elif status in ("uebersprungen", "skipped", "deaktiviert"):
                zaehler["uebersprungen"] += 1
            elif status:
                zaehler["fehler"] += 1

    if job.get("status") == "fehler":
        ergebnis = "fehlgeschlagen"
    elif result.get("nicht_gestartet"):
        ergebnis = "nicht_gestartet"
    else:
        ergebnis = "fertig"

    # v1.7.114 (#1049): die uebersprungenen Browser-Quellen stehen in den
    # Job-Parametern, nicht im Ergebnis — der Lauf fasst sie nie an.
    params = job.get("params") if isinstance(job.get("params"), dict) else {}
    zaehler["nur_browser"] = len(params.get("browser_quellen") or [])
    # #1096: Stellenarten, fuer die in diesem Lauf keine Quelle lief (#906)
    ohne_quelle = [b.get("stellentyp") for b in (params.get("stellentyp_ohne_quelle") or [])
                   if isinstance(b, dict) and b.get("stellentyp")]

    neue = _zahl(result.get("total"))
    # #1334 (Rest): nichts uebernommen, weil alles zu alt war -> Vorschlag "Zeitraum erweitern".
    # Ist der Zeitraum schon so weit gespeichert, kommt der Knopf nicht noch einmal.
    zeitraum = None
    if ergebnis == "fertig" and result.get("alles_zu_alt"):
        from .services import suchzeitraum as _suchzeitraum
        zeitraum = _suchzeitraum.vorschlag(result.get("alter_grenze_tage"))
        if zeitraum and (_suchzeitraum.gespeichert(_db) or 0) >= zeitraum["neu"]:
            zeitraum = None
    return {
        "vorhanden": True,
        "job_id": job.get("id"),
        "zeitraum_erweitern": zeitraum,
        "status": job.get("status"),
        "ergebnis": ergebnis,
        # `None` heisst "nicht bekannt" (fehlgeschlagen, Altlauf), nicht 0.
        "neue_stellen": neue if ergebnis == "fertig" else None,
        "neu_aktiv": _zahl(result.get("neu_aktiv")) if ergebnis == "fertig" else None,
        # C97 (#1087 C8): wie viele der neuen Stellen noch ohne Volltext sind.
        "ohne_volltext": _zahl(result.get("ohne_volltext")) if ergebnis == "fertig" else None,
        # #1038 Punkt 4: was danach im Hintergrund nachgeladen wurde
        # ({geholt, fehlgeschlagen, offen}); None, solange es nicht lief.
        "nachgeladen": result.get("nachgeladen") if ergebnis == "fertig" else None,
        # #1092 AK 6: was die lokale KI danach aussortiert hat.
        "auto_aussortiert": _zahl((result.get("auto_aussortiert") or {}).get("aussortiert"))
            if ergebnis == "fertig" else None,
        # #1119: was die Regel-Stufen danach vorschlagen (Vorschau) bzw. aussortiert haben.
        "aufraeumen_vorgeschlagen": _zahl((result.get("aufraeumen") or {}).get("vorgeschlagen"))
            if ergebnis == "fertig" else None,
        "aufraeumen_aussortiert": _zahl((result.get("aufraeumen") or {}).get("aussortiert"))
            if ergebnis == "fertig" else None,
        "quellen": zaehler,
        "timeout_quellen": zaehler["timeout"],
        "stellentyp_ohne_quelle": ohne_quelle,
        "meldung": job.get("message") or "",
        "updated_at": job.get("updated_at"),
    }


# ============================================================
# SMART AUTO-EXTRACTION & PROFILE BACKUP (PBP v0.8.0)
# ============================================================

@app.get("/api/follow-ups")
def api_follow_ups():
    """Get all follow-ups with due status.

    v1.7.0-beta.13 (#518): `faellig` ist jetzt typ-sensitiv. Nur Follow-ups
    vom Typ `nachfass` (oder unbekannte/legacy) loesen den Banner aus —
    Interview-Erinnerungen, Danke-Mails und Notizen werden zwar angezeigt,
    aber nicht als „Nachfrage faellig" gewertet.
    """
    follow_ups = _db.get_pending_follow_ups()
    from datetime import date
    today = date.today().isoformat()
    BANNER_TYPES = {"nachfass", None, ""}  # legacy entries ohne Typ als nachfass behandeln
    for fu in follow_ups:
        is_due_date = fu.get("scheduled_date", "") <= today
        is_banner_type = (fu.get("follow_up_type") or "") in BANNER_TYPES
        fu["faellig"] = bool(is_due_date and is_banner_type)
        # Beide Felder fuer Frontend-Filter (Banner vs. „demnaechst")
        fu["faellig_datum"] = bool(is_due_date)
        fu["banner_typ"] = bool(is_banner_type)
    return {
        "follow_ups": follow_ups,
        "faellige": sum(1 for f in follow_ups if f.get("faellig")),
    }


def _nachfassung_antwort(erg: dict, ok: dict):
    if erg["ok"]:
        return ok
    codes = {"nicht_gefunden": 404, "zustand": 409, "leer": 400}
    return JSONResponse({"error": erg["fehler"]}, status_code=codes.get(erg["grund"], 400))


@app.post("/api/follow-ups/{follow_up_id}/complete")
async def api_follow_up_complete(follow_up_id: str, payload: dict = Body(default={})):
    """Nachfassung erledigt (#453). Nur eine geplante (#1094): 409 sonst."""
    from .services import bewerbung_lebenszyklus as _lz
    erg = _lz.nachfassung_abschliessen(_db, follow_up_id, "erledigt",
                                       (payload or {}).get("notiz") or "")
    return _nachfassung_antwort(erg, {"status": "erledigt", "id": follow_up_id})


@app.post("/api/follow-ups/{follow_up_id}/dismiss")
async def api_follow_up_dismiss(follow_up_id: str, payload: dict = Body(default={})):
    """Nachfassung hinfaellig (#453). Nur eine geplante (#1094): 409 sonst."""
    from .services import bewerbung_lebenszyklus as _lz
    erg = _lz.nachfassung_abschliessen(_db, follow_up_id, "hinfaellig",
                                       (payload or {}).get("grund") or "")
    return _nachfassung_antwort(erg, {"status": "hinfaellig", "id": follow_up_id})


@app.put("/api/follow-ups/{follow_up_id}")
async def api_follow_up_reschedule(follow_up_id: str, payload: dict = Body(...)):
    """Datum, Text oder Art einer geplanten Nachfassung aendern (#453).
    Ein leerer Text wird abgewiesen (#816, #1094)."""
    from .services import bewerbung_lebenszyklus as _lz
    erg = _lz.nachfassung_aendern(_db, follow_up_id, payload or {})
    return _nachfassung_antwort(erg, {"status": "aktualisiert", "id": follow_up_id,
                                      "updated": erg.get("geaendert", [])})


@app.post("/api/applications/{app_id}/adopt-position")
async def api_adopt_position(app_id: str, payload: dict = Body(default={})):
    """Uebernimm Stelle/Firma als neue Profil-Position. #455 / v1.5.7"""
    app_row = _pg.bewerbung_des_aktiven_profils(_db, app_id)
    if not app_row:
        return JSONResponse({"error": "application_not_found"}, status_code=404)
    if not app_row.get("title") or not app_row.get("company"):
        return JSONResponse({"error": "application_without_title_or_company"}, status_code=400)
    from datetime import date as _date
    start_date = (payload or {}).get("start_date") or _date.today().isoformat()
    description = (payload or {}).get("description") or f"Übernommen aus Bewerbung {app_id[:8]}"
    position_id = _db.add_position({
        "title": app_row["title"],
        "company": app_row["company"],
        "start_date": start_date,
        "end_date": "",
        "is_current": 1,
        "description": description,
    })
    try:
        _db.add_application_note(
            app_id,
            f"Position ins Profil übernommen (position_id={position_id}, Start {start_date})."
        )
    except Exception:
        pass
    return {"status": "uebernommen", "position_id": position_id, "start_date": start_date}


@app.get("/api/salary-stats")
def api_salary_stats():
    """Get salary statistics for dashboard."""
    stats = _db.get_salary_statistics()
    # #1055: dieselbe Quelle wie die MCP-Antwort — die Suchkriterien.
    from .services import praeferenzen_quelle as _pq
    wunsch = _pq.wunschwerte(_db)
    if wunsch:
        stats["deine_vorstellungen"] = {
            "min_gehalt": wunsch.get("min_gehalt"),
            "ziel_gehalt": wunsch.get("ziel_gehalt"),
            "min_tagessatz": wunsch.get("min_tagessatz"),
            "quelle": "Suchkriterien (Suche & Bewertung)",
        }
    return stats


@app.get("/api/next-steps")
def api_next_steps():
    """Der naechste Schritt aus der EINEN Rechnung (#1364).

    Bis 1.8 lieferte der Endpunkt eine dritte, eigene Liste
    (`database.get_next_steps`), die keine Oberflaeche aufrief. Jetzt liefert
    er die Fuehrung aus `services/workspace_service.py` — dieselbe wie Karte,
    Schritt-Leiste und `profil_status`.
    """
    from .services.workspace_service import fuehrung_aus_db
    return {"readiness": fuehrung_aus_db(_db)}


@app.get("/api/rejection-patterns")
def api_rejection_patterns():
    """Get rejection analysis data."""
    return _db.get_rejection_patterns()


@app.get("/api/profile/completeness")
def api_profile_completeness():
    """Calculate profile completeness percentage."""
    return get_profile_completeness(_db.get_profile())


# v1.7.0-beta.35 (#590 Aufgabe B): Profil-Typ-Erkennung + Quellen-Empfehlung
@app.get("/api/sources/erstauswahl")
def api_sources_erstauswahl():
    """Was PBP beim ersten Oeffnen ausgewaehlt hat (B69, #1087 C7).

    Die Oberflaeche zeigt es einmal an und fragt "Passt so?", statt die
    Auswahl still zu setzen. Nach der Bestaetigung (oder einer eigenen
    Aenderung der Auswahl) ist nichts mehr zu zeigen.
    """
    daten = _db.get_profile_setting("quellen_erstauswahl", None) if _db.get_active_profile_id() else None
    if not isinstance(daten, dict) or daten.get("bestaetigt"):
        return {"offen": False}
    from .job_scraper import SOURCE_REGISTRY
    namen = [(SOURCE_REGISTRY.get(k) or {}).get("name", k) for k in daten.get("quellen") or []]
    return {"offen": True, **daten, "namen": namen}


@app.post("/api/sources/erstauswahl/bestaetigen")
async def api_sources_erstauswahl_bestaetigen():
    daten = _db.get_profile_setting("quellen_erstauswahl", None)
    if isinstance(daten, dict):
        daten["bestaetigt"] = True
        _db.set_profile_setting("quellen_erstauswahl", daten)
    return {"status": "ok"}


@app.get("/api/profile/recommended-sources")
def api_profile_recommended_sources():
    """Heuristische Profil-Klassifikation + empfohlene Quellen-Liste.

    Liefert:
        type: 'student'|'service'|'trade'|'tech_junior'|'tech_senior'
              |'engineering_senior'|'freelance'|'executive'|'mixed'
        confidence: 0.0..1.0
        reasons: [...]   — was die Heuristik begruendet hat
        label: Mensch-lesbares Label
        recommended: ['bundesagentur', ...] — empfohlene Quellen-IDs
        rationale: Kurztext fuer das UI

    User-Vorgabe (#590): PBP wird nicht nur fuer High-Performer gebaut.
    Die Empfehlung gibt jedem Profil-Typ einen sinnvollen Quellen-Cluster.
    """
    from .services.profile_classifier import recommend_sources
    from .services.profile_classifier import suchbegriffe_aus
    return recommend_sources(_db.get_profile(), suchbegriffe_aus(_db))


@app.get("/api/extractions")
def api_extraction_history():
    """Get extraction history for the active profile."""
    profile_id = _db.get_active_profile_id()
    if not profile_id:
        return {"extractions": []}
    history = _db.get_extraction_history(profile_id=profile_id)
    for h in history:
        h["extracted_fields"] = json.loads(h.get("extracted_fields") or "{}")
        h["conflicts"] = json.loads(h.get("conflicts") or "[]")
        h["applied_fields"] = json.loads(h.get("applied_fields") or "{}")
    return {"extractions": history}


@app.get("/api/profile/export")
def api_export_profile():
    """Export active profile as JSON file download."""
    from .database import get_data_dir
    profile_id = _db.get_active_profile_id()
    if not profile_id:
        return JSONResponse({"error": "Kein Profil vorhanden"}, status_code=404)

    data = _db.export_profile_json(profile_id)
    if not data:
        return JSONResponse({"error": "Profil nicht gefunden"}, status_code=404)

    name_slug = ablage.dateiname_teil(data.get("name"), "profil")
    date_str = datetime.now().strftime("%Y%m%d")
    filename = f"profil_backup_{name_slug}_{date_str}.json"

    export_dir = ablage.ausgabe_ordner(_db)
    filepath = ablage.freier_pfad(export_dir, filename)
    filepath.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8"
    )

    return FileResponse(str(filepath), filename=filename, media_type="application/json")


# v1.6.5 (#542): Log-Download fuer Bug-Reports.
# Pfad ist je nach Plattform anders + tief in AppData verschachtelt — User-
# Friction beim Bug-Report-Workflow. Endpoint macht's einen Klick weg.

@app.get("/api/system/logs/download")
def api_download_logs():
    """Liefert die aktuelle pbp.log als Download — fuer Bug-Reports (#542)."""
    from .logging_config import get_log_path
    from datetime import datetime as _dt
    import os as _os
    log_path = get_log_path()
    if not log_path or not _os.path.isfile(str(log_path)):
        return JSONResponse(
            {"error": "Logfile nicht gefunden", "expected_path": str(log_path) if log_path else "(unbekannt)"},
            status_code=404,
        )
    timestamp = _dt.now().strftime("%Y-%m-%d_%H%M%S")
    return FileResponse(
        str(log_path),
        filename=f"pbp-log-{timestamp}.log",
        media_type="text/plain; charset=utf-8",
    )


@app.get("/api/system/logs/info")
def api_logs_info():
    """Kompakte Info zum Logfile (Groesse, letzte Warnungen) — fuer Settings-UI."""
    from .logging_config import get_log_path
    import os as _os
    log_path = get_log_path()
    if not log_path or not _os.path.isfile(str(log_path)):
        return {"available": False}
    size_bytes = _os.path.getsize(str(log_path))
    # Letzte ~50 Zeilen einlesen, daraus WARNING/ERROR zaehlen
    warn_lines: list[str] = []
    err_count = 0
    warn_count = 0
    try:
        with open(str(log_path), "r", encoding="utf-8", errors="replace") as f:
            # Performant: letzten 64KB lesen
            try:
                f.seek(max(0, size_bytes - 65536))
                content = f.read()
            except (OSError, ValueError):
                content = f.read()
            for line in content.splitlines()[-200:]:
                if "ERROR" in line:
                    err_count += 1
                    if len(warn_lines) < 5:
                        warn_lines.append(line[:160])
                elif "WARNING" in line:
                    warn_count += 1
    except Exception as exc:
        logger.warning("Log-Info-Read fehlgeschlagen: %s", exc)
    return {
        "available": True,
        "size_bytes": size_bytes,
        "size_kb": round(size_bytes / 1024, 1),
        "path": str(log_path),
        "recent_errors": err_count,
        "recent_warnings": warn_count,
        "last_error_lines": warn_lines,
    }


@app.post("/api/profile/import")
async def api_import_profile(file: UploadFile = File(...)):
    """Import a profile from JSON backup file."""
    content = await file.read()
    try:
        data = json.loads(content.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        return JSONResponse({"error": f"Ungültige JSON-Datei: {e}"}, status_code=400)

    if "_export_meta" not in data:
        return JSONResponse(
            {"error": "Keine gültige PBP-Backup-Datei (fehlende Metadaten)"},
            status_code=400
        )

    pid = _db.import_profile_json(data)
    return {"status": "ok", "id": pid, "name": data.get("name", "")}


@app.get("/api/backup")
async def api_backup():
    """Create a full backup of the pbp.db database file (#212)."""
    import shutil
    from .database import get_data_dir

    db_path = get_data_dir() / "pbp.db"
    if not db_path.exists():
        return JSONResponse({"error": "Keine Datenbank vorhanden"}, status_code=404)

    # #1098: derselbe Ordner und dieselbe Rotation wie die automatischen
    # Sicherungen, samt Dokumenten — und nicht mehr im Event-Loop.
    from .services import sicherung as _sicherung
    erg = await run_in_threadpool(_sicherung.sichern, _db, "manuell")
    if erg["status"] != "gesichert":
        return JSONResponse({"error": erg["fehler"]}, status_code=507)
    backup_path = _sicherung.ordner(_db) / erg["name"]
    return FileResponse(
        str(backup_path),
        filename=erg["name"],
        media_type="application/octet-stream",
    )


@app.get("/api/sicherungen")
def api_sicherungen():
    """Liste der Sicherungen, die letzte, der Platz und eine Vormerkung (#1098)."""
    from .services import sicherung as _sicherung
    alle = _sicherung.liste(_db)
    alter = _sicherung.alter_tage(_db)
    return {"sicherungen": alle,
            "letzte": alle[0] if alle else None,
            "alter_tage": round(alter, 2) if alter is not None else None,
            "platz_belegt": sum(e["groesse"] for e in alle),
            # v1.7.146 (#1142): Ausgang des juengsten Versuchs - ein
            # Fehler (gesperrte Datei, Platte voll) war nirgends zu sehen.
            "letzter_versuch": _sicherung.letzter_versuch(_db),
            # v1.7.146 (#1138): die taegliche Sicherung laeuft jetzt wirklich - wer
            # Platz sparen will, nimmt die Dokumente heraus (Datenbank bleibt).
            "dokumente_taeglich": _sicherung.dokumente_taeglich(_db),
            "dokumente_groesse": _sicherung.dokumente_groesse(_db),
            "vorgemerkt": _sicherung.vormerkung(_db),
            # v1.8.5 (#1350): wie das Einspielen beim Start ausgegangen ist
            # (ganz, teilweise, gescheitert) - bis der Mensch es quittiert.
            "letztes_einspielen": _sicherung.einspielen_ergebnis(_db),
            "regel": (f"Behalten werden alle Sicherungen der letzten "
                      f"{_sicherung.TAGE_BEHALTEN} Tage und je eine der "
                      f"{_sicherung.WOCHEN_BEHALTEN} Wochen davor.")}


@app.post("/api/sicherungen")
async def api_sicherung_anlegen():
    """Jetzt sichern — im Hintergrund, mit Eintrag in der Statusanzeige."""
    from .services import sicherung as _sicherung
    return _sicherung.im_hintergrund(_db, "manuell")


@app.put("/api/sicherungen/einstellung")
async def api_sicherung_einstellung(payload: dict = Body(default={})):
    """Die Dokumente in der taeglichen Sicherung ein- oder ausschalten (#1138)."""
    from .services import sicherung as _sicherung
    wert = payload.get("dokumente_taeglich")
    if not isinstance(wert, bool):
        return JSONResponse({"error": "dokumente_taeglich (true oder false) fehlt."},
                            status_code=400)
    _sicherung.dokumente_taeglich_setzen(_db, wert)
    return {"dokumente_taeglich": _sicherung.dokumente_taeglich(_db)}


@app.post("/api/sicherungen/wiederherstellen")
async def api_sicherung_wiederherstellen(payload: dict = Body(default={})):
    """Eine Sicherung beim naechsten Start einspielen (#1098). Vorher wird
    der aktuelle Stand gesichert."""
    from .services import sicherung as _sicherung
    if (payload or {}).get("confirm") != "WIEDERHERSTELLEN":
        return JSONResponse({"error": "Bestätigung fehlt (confirm: WIEDERHERSTELLEN)"},
                            status_code=400)
    erg = await run_in_threadpool(_sicherung.vormerken, _db,
                                  str((payload or {}).get("name") or ""))
    if erg["status"] != "vorgemerkt":
        return JSONResponse({"error": erg["fehler"]}, status_code=400)
    erg["naechster_schritt"] = (
        "Beende PBP und Claude Desktop ganz (Claude Desktop: Rechtsklick auf das "
        "Symbol unten rechts in der Taskleiste → Beenden) und starte beides neu. "
        "Beim Start wird der gewählte Stand eingespielt.")
    return erg


@app.delete("/api/sicherungen/wiederherstellen")
async def api_sicherung_vormerkung_aufheben():
    from .services import sicherung as _sicherung
    return {"aufgehoben": _sicherung.vormerkung_aufheben(_db)}


@app.delete("/api/sicherungen/einspielen-ergebnis")
async def api_sicherung_einspielen_quittieren():
    """Der Mensch hat den Ausgang des Einspielens gesehen (#1350)."""
    from .services import sicherung as _sicherung
    return {"quittiert": _sicherung.einspielen_ergebnis_quittieren(_db)}


# === User Preferences (PBP v0.10.0) ===

@app.get("/api/user-preferences/{key}")
def api_get_user_preference(key: str):
    value = _db.get_user_preference(key)
    return {"key": key, "value": value}


@app.post("/api/user-preferences/{key}")
async def api_set_user_preference(key: str, request: Request):
    data = await request.json()
    _db.set_user_preference(key, data.get("value"))
    return {"status": "ok"}


# === Search Status (PBP v0.10.0) ===

@app.get("/api/search-status")
def api_search_status():
    return _get_search_status_payload()


# === Auto-Analyze Documents (v0.13.0) ===

@app.post("/api/dokumente-analysieren")
async def api_analyze_documents(request: Request):
    """Analyze uploaded documents and apply extracted data to the profile automatically."""
    import re as _re
    data = await request.json() if request.headers.get("content-length", "0") != "0" else {}
    force = data.get("force", False)

    profile = _db.get_profile()
    if not profile:
        return JSONResponse({"fehler": "Kein aktives Profil vorhanden."}, status_code=400)

    conn = _db.connect()
    pid = profile["id"]

    if force:
        rows = conn.execute(
            "SELECT * FROM documents WHERE profile_id=?",
            (pid,)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM documents WHERE profile_id=? AND extraction_status IN ('nicht_extrahiert', 'basis_analysiert')",
            (pid,)
        ).fetchall()

    if not rows:
        return {"status": "keine_dokumente", "nachricht": "Keine neuen Dokumente zur Analyse gefunden."}

    combined_text = ""
    doc_ids = []
    empty_text_doc_ids = []
    for row in rows:
        doc = dict(row)
        extracted_text = (doc.get("extracted_text") or "").strip()
        if extracted_text:
            combined_text += f"\n--- {doc['filename']} ---\n{extracted_text}\n"
            doc_ids.append(doc["id"])
        else:
            empty_text_doc_ids.append(doc["id"])

    if not doc_ids:
        for doc_id in empty_text_doc_ids:
            _db.update_document_extraction_status(doc_id, "analysiert_leer")
        return {
            "status": "keine_daten",
            "nachricht": (
                f"{len(empty_text_doc_ids)} Dokument(e) enthalten keinen extrahierbaren Text "
                "und wurden als 'analysiert_leer' markiert."
            ),
            "analysiert_leer": len(empty_text_doc_ids),
        }

    # Rule-based extraction (no LLM needed)
    extracted = {}
    pers = {}
    email_match = _re.search(r'[\w.+-]+@[\w-]+\.[\w.-]+', combined_text)
    if email_match:
        pers["email"] = email_match.group()
    phone_match = _re.search(r'(?:Tel\.?|Telefon|Phone|Mobil|Handy)[:\s]*([+\d\s()/.-]{8,20})', combined_text, _re.IGNORECASE)
    if phone_match:
        pers["phone"] = phone_match.group(1).strip()
    addr_match = _re.search(r'(\w[\w\s.-]+(?:str(?:\.|ae|asse)|weg|gasse|platz|ring|allee)\s*\d+\w?)', combined_text, _re.IGNORECASE)
    if addr_match:
        pers["address"] = addr_match.group(1).strip()
    plz_city = _re.search(r'(\d{5})\s+([A-Za-zäöü][a-zäöü]+(?:\s+[a-zäöü]+)*)', combined_text)
    if plz_city:
        pers["plz"] = plz_city.group(1)
        pers["city"] = plz_city.group(2).strip()
    name_match = _re.search(r'^([A-Z][a-zäöü]+(?:\s+[A-Z][a-zäöü]+)+)\s*$', combined_text[:500], _re.MULTILINE)
    if name_match:
        pers["name"] = name_match.group(1).strip()
    bday_match = _re.search(r'(?:Geburtsdatum|geb\.|geboren)[:\s]*(\d{1,2}[./]\d{1,2}[./]\d{4})', combined_text, _re.IGNORECASE)
    if bday_match:
        pers["birthday"] = bday_match.group(1)
    nat_match = _re.search(r'(?:Nationalit(?:ä|ae)t|Staatsangeh(?:ö|oe)rigkeit)[:\s]*([A-Za-zäöü]+)', combined_text, _re.IGNORECASE)
    if nat_match:
        pers["nationality"] = nat_match.group(1).strip()
    if pers:
        extracted["persoenliche_daten"] = pers

    skill_patterns = _re.findall(
        r'(?:Kenntnisse|Skills|Kompetenzen|Faehigkeiten|Fähigkeiten|Technologien)[:\s]*([^\n]+(?:\n[^\n]+)*?)(?=\n\n|\n[A-Z])',
        combined_text, _re.IGNORECASE
    )
    if skill_patterns:
        skills = []
        for block in skill_patterns:
            for item in _re.split(r'[,;â€¢Â·|/\n]+', block):
                item = item.strip(' -â€“*')
                if 2 < len(item) < 50 and not _re.match(r'^\d+$', item):
                    skills.append({"name": item, "category": "Fachkenntnisse", "level": 3})
        if skills:
            extracted["skills"] = skills[:30]

    if not extracted:
        for doc_id in doc_ids:
            _db.update_document_extraction_status(doc_id, "basis_analysiert")
        for doc_id in empty_text_doc_ids:
            _db.update_document_extraction_status(doc_id, "analysiert_leer")
        return {
            "status": "keine_daten",
            "nachricht": (
                "Keine strukturierten Profildaten erkannt. "
                "Nutze im Profil den Button 'Profil-Prompt kopieren' oder den Analyse-Prompt des Dokuments "
                "für die Claude-gestützte Auswertung."
            ),
            "basis_analysiert": len(doc_ids),
            "analysiert_leer": len(empty_text_doc_ids),
        }

    eid = _db.add_extraction_history({
        "document_id": doc_ids[0],
        "profile_id": pid,
        "extraction_type": "auto_dashboard",
    })
    conn.execute("""
        UPDATE extraction_history SET extracted_fields=?, conflicts='[]', status='ausstehend'
        WHERE id=?
    """, (json.dumps(extracted, ensure_ascii=False), eid))
    conn.commit()

    # Apply extracted data directly
    applied = {}
    _DEFAULT_VALUES = {"Mein Profil", "mein profil", ""}

    if extracted.get("persoenliche_daten"):
        p = extracted["persoenliche_daten"]
        update_data = {}
        for field in ["name", "email", "phone", "address", "city", "plz",
                      "country", "birthday", "nationality", "summary"]:
            if field in p and p[field]:
                current = profile.get(field)
                if not current or str(current).strip().lower() in {v.lower() for v in _DEFAULT_VALUES}:
                    update_data[field] = p[field]
        if update_data:
            for key in ["name", "email", "phone", "address", "city", "plz",
                        "country", "birthday", "nationality", "summary", "informal_notes"]:
                if key not in update_data:
                    update_data[key] = profile.get(key)
            update_data["preferences"] = profile.get("preferences", {})
            _db.save_profile(update_data)
            applied["persoenliche_daten"] = list(update_data.keys())

    if extracted.get("skills"):
        existing_skills = [s.get("name", "").lower() for s in profile.get("skills", [])]
        added = 0
        for skill in extracted["skills"]:
            if skill.get("name", "").lower() not in existing_skills:
                _db.add_skill(skill)
                existing_skills.append(skill.get("name", "").lower())
                added += 1
        if added:
            applied["skills"] = added

    _db.update_extraction_history(eid, "angewendet", applied)
    for doc_id in doc_ids:
        _db.update_document_extraction_status(doc_id, "basis_analysiert")
    for doc_id in empty_text_doc_ids:
        _db.update_document_extraction_status(doc_id, "analysiert_leer")

    return {
        "status": "angewendet",
        "extraction_id": eid,
        "angewendet": applied,
        "nachricht": f"{len(applied)} Bereiche aktualisiert." if applied else "Keine neuen Daten zum Anwenden."
    }


# === Factory Reset (v0.10.1) ===

@app.post("/api/reset")
async def api_factory_reset(request: Request):
    """Factory reset â€” delete ALL data for clean testing."""
    data = await request.json()
    if data.get("confirm") != "RESET":
        return JSONResponse({"error": "Bestätigung fehlt (confirm: RESET)"}, status_code=400)
    erg = _db.reset_all_data()
    # Bis v1.7.80 stand hier "Alle Daten geloescht" — und genau das
    # stimmte nicht: 29 von 47 Tabellen blieben stehen, darunter 81
    # Kontakte mit Namen und Mailadressen Dritter (#1025). Jetzt nennt
    # die Antwort, was wirklich passiert ist.
    return {
        "status": "ok",
        "zeilen_geloescht": erg.get("zeilen_gesamt", 0),
        "tabellen_geleert": len(erg.get("je_tabelle", {})),
        "dateien_geloescht": erg.get("dateien_geloescht", 0),
        "message": (
            f"{erg.get('zeilen_gesamt', 0)} Zeilen aus "
            f"{len(erg.get('je_tabelle', {}))} Tabellen und "
            f"{erg.get('dateien_geloescht', 0)} Dateien gelöscht. "
            "Neustart empfohlen."),
    }


# === Gefahrenzone: ein Bereich statt vier (#1025 Stufe 2, #1024) ===
#
# Stufe 1 hat die Frage "was gehoert wozu" aus dem Schema ABGELEITET
# (`services/loeschbereiche.py`) statt sie aufzuzaehlen. Stufe 2 gibt
# genau das heraus: dieselbe Auskunft, die `daten_bereiche_anzeigen`
# ueber den MCP liefert, damit die Oberflaeche keine zweite Fassung
# davon baut — das Muster, das dieses Projekt siebzehnmal gekostet hat.

@app.get("/api/danger/bereiche")
def api_danger_bereiche(bereiche: str = "", profil_id: str = ""):
    """Was wuerde ein Leeren kosten — je Bereich, ohne etwas zu aendern.

    `profil_id` leer heisst ALLE Profile. Geteilte Bereiche (Quellen,
    Einstellungen, Protokolle) gelten fuer alle Profile; beim Leeren
    eines EINZELNEN Profils bleiben sie unangetastet, und die Antwort
    sagt welche das sind.
    """
    from .services import loeschbereiche

    gewaehlt = [b.strip() for b in bereiche.split(",") if b.strip()] or None
    pid = profil_id.strip() or None
    vor = loeschbereiche.vorschau(_db, gewaehlt, pid)
    # Alle Profile zur Auswahl, nicht nur das aktive — der Melder hat
    # ausdruecklich danach gefragt, und die Gefahrenzone bot bis
    # v1.7.83 nur das gerade gewaehlte an.
    profile = [{"id": p["id"], "name": p.get("name") or p["id"]}
               for p in (_db.get_profiles() or [])]
    # #1097: was der DSGVO-Modus loescht — aus derselben Liste wie die
    # Loeschung, die Datenuebersicht und die Selbstauskunft.
    from .services import datenordner
    return {
        **vor,
        "profile": profile,
        "bereiche_reihenfolge": list(loeschbereiche.BEREICHE),
        "bestaetigungswort": "LOESCHEN",
        "dsgvo": {
            "inhalt": datenordner.uebersicht(),
            "ausserhalb": datenordner.ausserhalb(_db),
            "ausserhalb_hinweis": datenordner.AUSSERHALB_SATZ,
        },
    }


@app.post("/api/danger/leeren")
async def api_danger_leeren(request: Request):
    """Leert die gewaehlten Bereiche — Bestaetigungswort `LOESCHEN`.

    Zwei Modi, die einander ausschliessen:

    * `bereiche` — leert Zeilen, die Datei bleibt bestehen.
    * `dsgvo` — loescht die Datenbankdatei und die Dokumentordner.

    Der Melder hat den Unterschied genau benannt: als Checkbox waere
    DSGVO eine Auswahl, die alle anderen Haekchen zwangsweise
    mitsetzt — und die vollen Haekchen behaupteten dann etwas Falsches,
    denn geloescht werden nicht die Bereiche, sondern die Datei. Als
    Modus schliessen sie sich von selbst aus, so wie in der Sache auch.
    """
    from .services import loeschbereiche

    data = await request.json()
    if data.get("confirm") != "LOESCHEN":
        return JSONResponse(
            {"error": "Bestätigung fehlt (confirm: LOESCHEN)"},
            status_code=400)

    modus = (data.get("modus") or "bereiche").strip().lower()
    if modus not in ("bereiche", "dsgvo"):
        return JSONResponse(
            {"error": f"Unbekannter Modus '{modus}' — "
                      "erlaubt sind 'bereiche' und 'dsgvo'."},
            status_code=400)

    if modus == "dsgvo":
        erg = await _dsgvo_loeschen()
        if erg["status"] == "abgelehnt":
            return JSONResponse(erg, status_code=409)
        return erg

    gewaehlt = data.get("bereiche") or []
    if not isinstance(gewaehlt, list) or not gewaehlt:
        return JSONResponse(
            {"error": "Kein Bereich gewählt. Wähle mindestens einen "
                      f"aus: {', '.join(loeschbereiche.BEREICHE)}"},
            status_code=400)
    unbekannt = [b for b in gewaehlt if b not in loeschbereiche.BEREICHE]
    if unbekannt:
        # Still ignorieren waere #988: eine Auswahl, der man glaubt,
        # die aber nichts bewirkt.
        return JSONResponse(
            {"error": f"Unbekannte Bereiche: {', '.join(unbekannt)}. "
                      f"Erlaubt: {', '.join(loeschbereiche.BEREICHE)}"},
            status_code=400)

    pid = (data.get("profil_id") or "").strip() or None
    # #1098: vorher sichern — samt Dokumenten; ohne Sicherung kein Leeren.
    erg = await run_in_threadpool(loeschbereiche.leeren, _db, gewaehlt, pid,
                                  dry_run=False, sichern=True)
    if erg.get("status") == "abgebrochen":
        return JSONResponse({**erg, "error": erg["fehler"]}, status_code=507)
    # `status` kommt aus dem Dienst ("geloescht") und wird hier NICHT
    # ueberschrieben: zwei Bedeutungen unter einem Feldnamen sind der
    # Fehler aus #1008.
    return {**erg, "modus": "bereiche"}


async def _dsgvo_loeschen() -> dict:
    """Datei weg statt Zeilen weg — der zweite Modus der Gefahrenzone.

    Herausgeloest aus `api_privacy_delete_all`, damit beide Wege
    dieselbe Mechanik nehmen. Zwei Fassungen davon waeren genau das
    Muster, gegen das #1025 angetreten ist.

    #1097: geleert wird der GANZE Datenordner — Sicherungen, Mails,
    Protokolle, WAL-Datei und Browser-Sitzungen eingeschlossen, nicht nur
    Datenbank, `dokumente/` und `export/`. Laeuft Hintergrundarbeit,
    wird abgelehnt (`status: abgelehnt`), statt eine benutzte Verbindung
    zu schliessen (v1.7.11, Exit 139). Was sich nicht loeschen laesst,
    wird benannt (`status: teilweise`) und beim naechsten Start entfernt.
    """
    from .database import get_data_dir
    from .services import datenordner

    laufend = datenordner.laufende_arbeit()
    if laufend:
        return {"status": "abgelehnt", "modus": "dsgvo", "deleted": [],
                "laufend": laufend,
                "message": (f"Gerade läuft {datenordner.arbeit_klartext(laufend)}. "
                            "Warte, bis sie fertig ist, und lösche dann erneut — "
                            "sonst könnte PBP mitten im Schreiben abbrechen.")}

    data_dir = get_data_dir()
    ausserhalb = datenordner.ausserhalb(_db)
    _db.close()
    erg = datenordner.alles_loeschen(data_dir)
    antwort = {"modus": "dsgvo", "deleted": erg["geloescht"],
               "nicht_geloescht": erg["fehler"],
               # Nicht von PBP angelegt (fremde Dateien, Programmteile):
               # bleibt liegen und wird genannt.
               "unberuehrt": erg.get("unberuehrt", []),
               "ausserhalb": ausserhalb,
               "ausserhalb_hinweis": datenordner.AUSSERHALB_SATZ}
    if erg["fehler"]:
        return {**antwort, "status": "teilweise",
                "message": (
                    f"{len(erg['fehler'])} Einträge ließen sich nicht löschen, "
                    "vermutlich hält Claude Desktop sie noch offen. Beende "
                    "Claude Desktop und PBP; beim nächsten Start löscht PBP "
                    "den Rest, bevor es etwas anderes tut.")}
    bleibt = ""
    if antwort["unberuehrt"]:
        bleibt = (" Nicht angefasst, weil PBP es nicht angelegt hat: "
                  + ", ".join(antwort["unberuehrt"]) + ".")
    return {**antwort, "status": "ok",
            "message": ("Alle Daten von PBP im Datenordner gelöscht." + bleibt
                        + " Bitte PBP und Claude Desktop neu starten.")}


# === PBP Komplett-Deinstallation aus der Gefahrenzone (#620 Folge-Issue) ===

@app.get("/api/danger/uninstaller")
def api_uninstaller_info():
    """Wo der Deinstaller liegt und wie er heisst — je Plattform (#975).

    Die Gefahrenzone versprach auf jeder Plattform dasselbe ("Entfernt
    Programmdateien, Registry-Eintrag, Desktop-Verknuepfung und
    MCP-Eintrag"), obwohl es davon nur unter Windows stimmt. Jetzt sagt
    die Oberflaeche, was auf DIESEM Rechner passiert.
    """
    from .services import deinstallation
    return deinstallation.auskunft()


@app.post("/api/danger/launch-uninstaller")
async def api_launch_uninstaller(request: Request):
    """Startet den Deinstaller — unter Windows, macOS und Linux (#975).

    Der Nutzer muss `DEINSTALLIEREN` als Bestaetigung schicken. Der
    gestartete Prozess laeuft in einem EIGENEN Fenster, damit er den
    Dashboard-Prozess gefahrlos beenden kann.

    Bis v1.7.34 antwortete dieser Endpunkt auf allem ausser Windows mit
    HTTP 400 und dem Hinweis auf einen Repo-Pfad — den kennt nur, wer
    das Repo hat. Das ist die Sackgassen-Definition aus G23/#927:
    technisch korrekte Antwort, keine Antwort auf die Frage des
    Menschen. Laesst sich kein Terminal oeffnen, kommt jetzt der
    fertige Befehl zum Kopieren zurueck statt einer Absage.
    """
    from .services import deinstallation

    data = await request.json()
    if data.get("confirm") != "DEINSTALLIEREN":
        return JSONResponse(
            {"error": "Bestätigung fehlt (confirm: DEINSTALLIEREN)"},
            status_code=400,
        )
    erg = deinstallation.starten()
    if erg.get("status") == "nicht_gefunden":
        return JSONResponse(erg, status_code=404)
    return erg


@app.delete("/api/extraction-history/{entry_id}")
async def api_delete_extraction_entry(entry_id: str):
    """Delete a single extraction history entry."""
    conn = _db.connect()
    conn.execute("DELETE FROM extraction_history WHERE id=?", (entry_id,))
    conn.commit()
    return {"status": "ok"}


@app.delete("/api/extraction-history")
async def api_clear_extraction_history():
    """Clear all extraction history for the active profile."""
    pid = _db.get_active_profile_id()
    conn = _db.connect()
    if pid:
        conn.execute("DELETE FROM extraction_history WHERE profile_id=?", (pid,))
    else:
        conn.execute("DELETE FROM extraction_history")
    conn.commit()
    return {"status": "ok"}


# === Runtime Log Viewer (v0.10.1) ===

@app.get("/api/logs")
def api_get_logs(lines: int = 100):
    """Return the last N lines of the runtime log."""
    from .logging_config import get_log_path
    log_path = get_log_path()
    if not log_path or not Path(log_path).exists():
        return {"lines": [], "path": log_path, "error": "Log-Datei nicht gefunden"}
    try:
        with open(log_path, "r", encoding="utf-8", errors="replace") as f:
            all_lines = f.readlines()
        return {"lines": all_lines[-lines:], "path": log_path, "total": len(all_lines)}
    except Exception as e:
        return {"lines": [], "path": log_path, "error": str(e)}


# === Update Check (v1.4.0, #286) ===

_update_cache = {"ts": 0, "data": None, "pause_s": 3600, "fehlversuche": 0}

@app.get("/api/update-check")
async def api_update_check(frisch: int = 0):
    """Gibt es eine neue Version? (#286, v1.7.122 #1069, v1.7.144 #1134)

    Fragt die konfigurierten Quellen der Reihe nach. Antwortet keine,
    steht `stand: "unbekannt"` in der Antwort — bis v1.7.121 kam dann
    ein stilles "aktuell", und niemand merkte, dass die Pruefung gar
    nicht mehr stattfand.

    #1134: Ein Erfolg bleibt bei der Pause der Quelle gemerkt (eine Stunde),
    ein FEHLSCHLAG nur kurz (120 s, bei Wiederholung laenger bis 15 Minuten).
    Vorher galt auch "unbekannt" eine Stunde, und ein Netzfehler beim Start
    liess die Anzeige so lange stumm. `frisch=1` ("Jetzt pruefen") umgeht
    den Speicher, aber nicht dichter als `MIN_ABSTAND_FRISCH_S`. Die Antwort
    sagt in `wieder_fragen_nach_s`, wann die Oberflaeche erneut fragen soll.
    """
    import time
    from datetime import datetime, timezone

    from . import __version__
    from .services import update_quelle as _uq

    now = time.time()
    if _update_cache["data"]:
        pause = _update_cache.get("pause_s", 3600)
        alter = now - _update_cache["ts"]
        umgehen = bool(frisch) and alter >= _uq.MIN_ABSTAND_FRISCH_S
        if alter < pause and not umgehen:
            return _uq.mit_restzeit(_update_cache["data"], pause - alter)

    linie = _uq.linie_von(__version__)
    result = {
        "current_version": __version__,
        "latest_version": __version__,
        "update_available": False,
        "release_url": None,
        "linie": linie,
        "stand": "unbekannt",
        "geprueft_am": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "quellen_versucht": [],
    }
    pause_s = _uq.STANDARD_PAUSE_S
    neue_linie = None   # #1168: die neueste stabile Version einer hoeheren Linie, aus jeder Antwort
    for quelle in _uq.quellen(_db):
        versuch = {"name": quelle.get("name") or quelle["art"]}
        try:
            import httpx
            url = quelle["url"]
            if quelle["art"] not in _uq.GITHUB_ARTEN and linie:
                url += ("&" if "?" in url else "?") + f"linie={linie}"
            kopf = ({"Accept": "application/vnd.github.v3+json"}
                    if quelle["art"] in _uq.GITHUB_ARTEN else {})
            async with httpx.AsyncClient(timeout=5) as client:
                resp = await client.get(url, headers=kopf)
            versuch["status"] = resp.status_code
            if resp.status_code != 200:
                result["quellen_versucht"].append(versuch)
                continue
            daten = resp.json()
            befund = _uq.auswerten(quelle["art"], daten, __version__, linie)
            gefunden = _uq.neue_linie(quelle["art"], daten, __version__)
            if gefunden and (neue_linie is None or _uq.ist_neuer(gefunden["version"], neue_linie["version"])):
                neue_linie = gefunden
        except Exception as exc:
            versuch["fehler"] = str(exc)[:120]
            result["quellen_versucht"].append(versuch)
            logger.debug("Update-Quelle %s: %s", versuch["name"], exc)
            continue
        if not befund:
            versuch["ergebnis"] = "nichts_passendes"
            result["quellen_versucht"].append(versuch)
            continue
        versuch["ergebnis"] = befund["version"]
        result["quellen_versucht"].append(versuch)
        result["stand"] = "geprueft"
        result["quelle"] = versuch["name"]
        pause_s = befund["pause_s"]
        if _uq.ist_neuer(befund["version"], __version__):
            result["latest_version"] = befund["version"]
            result["update_available"] = True
            result["release_url"] = befund["url"]
            result["release_name"] = befund["name"]
        break

    # #1168: eine hoehere Linie wird gemeldet, nie angeboten (der Wechsel geht einmal von Hand)
    result["neue_linie"] = neue_linie

    if result["stand"] == "unbekannt":
        # #1144 Punkt 2: hat eine Quelle ANTWORTEN koennen (200) und nur nichts aus der eigenen Linie
        # genannt, war das kein Netzfehler - der Grund steht ehrlich da und die Frist ist die normale.
        geantwortet = any(v.get("status") == 200 and v.get("ergebnis") == "nichts_passendes"
                          for v in result["quellen_versucht"])
        if geantwortet:
            result["grund"] = "keine_version_der_linie"
            result["hinweis"] = (
                f"Die Update-Quelle hat geantwortet, nennt aber keine veröffentlichte Version der "
                f"Linie {linie}. Ob es eine neue Version gibt, ist damit UNBEKANNT — nicht "
                f"'alles aktuell'.")
            _update_cache["fehlversuche"] = 0
        else:
            result["grund"] = "keine_antwort"
            result["hinweis"] = (
                "Keine Update-Quelle hat geantwortet. Ob es eine neue Version "
                "gibt, ist damit UNBEKANNT — nicht 'alles aktuell'.")
            # #1134: ein Fehlschlag wird nur kurz gemerkt
            _update_cache["fehlversuche"] = _update_cache.get("fehlversuche", 0) + 1
            pause_s = _uq.fehlschlag_pause_s(_update_cache["fehlversuche"])
    else:
        _update_cache["fehlversuche"] = 0

    _uq.befund_merken(result)   # #1180: Elwosa nennt eine neue Version, ohne selbst zu fragen
    _update_cache["ts"] = now
    _update_cache["pause_s"] = pause_s
    _update_cache["data"] = result
    return _uq.mit_restzeit(result, pause_s)


# === Health Info (v1.4.0, #290) ===

# === Auto-Update (#1093) ===
#
# Die Quelle der Installation steht fest im Code (services/auto_update/quelle.py) und ist KEINE Einstellung:
# diese Aufrufe koennen Stufe, Zahl der Vorgaenger und das Aufraeumen des Installers aendern, nie die Herkunft.

_AUTO_UPDATE_ANTWORTEN = {
    "automatisch": ("auto_meldung", "ja"),
    "klick": ("hinweis", "ja"),
    "nein": ("aus", "nein"),
}


@app.get("/api/auto-update")
def api_auto_update():
    """Alles zum Auto-Update in einer Antwort: Stufe, Stand, neue Version, laufender Lauf, Verlauf."""
    from .services.auto_update import lauf
    return lauf.uebersicht(_db)


@app.post("/api/auto-update/einstellungen")
async def api_auto_update_einstellungen(payload: dict = Body(default={})):
    """Stufe, Zahl der behaltenen Vorgaenger und Aufraeumen des Installers setzen."""
    from .services.auto_update import lauf, zustand
    if not any(k in payload for k in ("stufe", "vorgaenger_behalten", "installer_aufraeumen", "vorab")):
        return JSONResponse({"error": "Nichts zu ändern: erwartet stufe, vorgaenger_behalten, installer_aufraeumen oder vorab."},
                            status_code=400)
    try:
        if "stufe" in payload:
            zustand.stufe_setzen(_db, payload["stufe"])
            # Wer die Stufe selbst waehlt, hat die Rueckfrage beantwortet.
            zustand.antwort_merken(_db, "nein" if payload["stufe"] == "aus" else "ja")
        if "vorgaenger_behalten" in payload:
            zustand.vorgaenger_setzen(_db, payload["vorgaenger_behalten"])
        if "installer_aufraeumen" in payload:
            zustand.installer_aufraeumen_setzen(_db, payload["installer_aufraeumen"])
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    if "vorab" in payload:
        # #1226: der Schalter aendert die Frage; die Antwort wird gleich neu geholt (Netz: nicht im Ereignis-Thread)
        import asyncio
        await asyncio.to_thread(lauf.vorab_einstellen, _db, bool(payload["vorab"]))
    return lauf.uebersicht(_db)


@app.post("/api/auto-update/antwort")
async def api_auto_update_antwort(payload: dict = Body(default={})):
    """Die Rueckfrage zum neuen Update beantworten: automatisch, klick, nein oder spaeter."""
    from .services.auto_update import lauf, zustand
    antwort = payload.get("antwort")
    bei = payload.get("bei_version")
    if antwort == "spaeter":
        zustand.antwort_merken(_db, "spaeter", bei)
    elif antwort in _AUTO_UPDATE_ANTWORTEN:
        stufe, gemerkt = _AUTO_UPDATE_ANTWORTEN[antwort]
        zustand.stufe_setzen(_db, stufe)
        zustand.antwort_merken(_db, gemerkt, bei)
    else:
        return JSONResponse({"error": "antwort muss automatisch, klick, nein oder spaeter sein."}, status_code=400)
    return lauf.uebersicht(_db)


@app.post("/api/auto-update/pruefen")
async def api_auto_update_pruefen():
    """„Jetzt prüfen“: fragt die feste Quelle (nicht dichter als alle 15 Sekunden)."""
    import asyncio
    from .services.auto_update import lauf
    await asyncio.to_thread(lauf.pruefen, _db, frisch=True)
    return lauf.uebersicht(_db)


@app.post("/api/auto-update/installieren")
async def api_auto_update_installieren(payload: dict = Body(default={})):
    """Die neue Version jetzt installieren (Ein-Klick-Update). Laeuft im Hintergrund; Stand: GET /api/auto-update."""
    from .services.auto_update import lauf
    version = payload.get("version")
    if not version:
        letzte = lauf.letzte_pruefung(_db) or {}
        version = letzte.get("version") if letzte.get("status") == "neu" else None
    if not version:
        return JSONResponse({"error": "Es gibt keine neue Version, die installiert werden könnte."}, status_code=400)
    r = lauf.starte_installation(_db, version, ausloeser="klick")
    code = {"gestartet": 200, "abgelehnt": 400}.get(r["status"], 409)
    return JSONResponse({**r, "uebersicht": lauf.uebersicht(_db)}, status_code=code)


@app.post("/api/auto-update/zurueck")
async def api_auto_update_zurueck(payload: dict = Body(default={})):
    """Beim naechsten Start eine aeltere, noch installierte Fassung nutzen."""
    from .services.auto_update import lauf
    r = lauf.zurueckschalten(_db, str(payload.get("version") or ""))
    code = 200 if r["status"] in ("ok", "nichts_zu_tun") else 409
    return JSONResponse({**r, "uebersicht": lauf.uebersicht(_db)}, status_code=code)


@app.post("/api/auto-update/rueckgang-gesehen")
async def api_auto_update_rueckgang_gesehen():
    """Die Meldung „Version X ließ sich nicht starten“ als gesehen vermerken."""
    from .services.auto_update import lauf, zustand
    zustand.rueckgang_gesehen()
    return lauf.uebersicht(_db)


# === Speicher & Downloads (#1131, I19) ===
#
# Wohin PBP schreibt und lädt, wie viel dort liegt, wer es angelegt hat — und Bereinigen in zwei Schritten.
# Dieselbe Auskunft wie `speicher_anzeigen` im Chat (`services/speicher.py`); die Oberfläche führt keine zweite Liste.

@app.get("/api/speicher")
async def api_speicher():
    """Die Orte mit Größe und Urheber. Das Nachmessen kann einige Sekunden dauern (große Ordner), darum im Thread."""
    from .services import speicher
    return await run_in_threadpool(speicher.uebersicht, _db)


@app.post("/api/speicher/bereinigen")
async def api_speicher_bereinigen(request: Request):
    """Zwei Schritte: ohne `bestaetigt: true` nur Auswahl oder Vorschau, mit `bestaetigt: true` wird gelöscht.

    409, solange Hintergrundarbeit läuft (genannt wird, was läuft); 400 bei unbekannter Aktion oder fehlender Auswahl.
    """
    from .services import speicher
    data = await request.json()
    erg = await run_in_threadpool(speicher.bereinigen, _db, str(data.get("aktion") or ""), data.get("auswahl"),
                                  bestaetigt=data.get("bestaetigt") is True)
    if erg["status"] == "abgelehnt":
        return JSONResponse({**erg, "error": erg["text"]}, status_code=409)
    if erg["status"] == "fehler":
        return JSONResponse({**erg, "error": erg["text"]}, status_code=400)
    return erg


@app.post("/api/speicher/ordner-oeffnen")
async def api_speicher_ordner_oeffnen(request: Request):
    """Öffnet den Ordner eines Ortes im Dateimanager. Der Pfad kommt aus der festen Liste, nie aus der Anfrage."""
    from .services import speicher
    data = await request.json()
    erg = await run_in_threadpool(speicher.ordner_oeffnen, str(data.get("ort") or ""), _db)
    if erg["status"] == "fehler":
        return JSONResponse({**erg, "error": erg["text"]}, status_code=400)
    return erg


#: Pakete, die die Gesundheitsauskunft nennt (#1282): Importname -> Paket in `pyproject.toml`. NUR Pakete, die PBP wirklich
#: einbindet; ein Test haelt die Liste gegen die Abhaengigkeiten. `pdfplumber` stand hier ohne je benutzt zu werden, und wer die Auskunft
#: las, hielt das fehlende Paket fuer einen Fehler. Optionale Pakete (Browser, Excel, Dokumente) zeigen "—", wenn sie nicht da sind.
GESUNDHEIT_MODULE = {
    "httpx": "httpx",
    "bs4": "beautifulsoup4",
    "jobspy": "python-jobspy",
    "geopy": "geopy",
    "docx": "python-docx",
    "pypdf": "pypdf",
    "openpyxl": "openpyxl",
    "playwright": "playwright",
}


@app.get("/api/health")
def api_health():
    """System health information for diagnostics."""
    import platform
    import sys
    from . import __version__
    from .database import get_data_dir
    from .heartbeat import get_connection_status

    data_dir = get_data_dir()
    db_path = data_dir / "pbp.db"
    db_size = db_path.stat().st_size if db_path.exists() else 0
    doc_dir = data_dir / "dokumente"
    doc_count = len(list(doc_dir.glob("*"))) if doc_dir.exists() else 0

    modules = {}
    for mod_name in GESUNDHEIT_MODULE:
        try:
            m = __import__(mod_name)
            modules[mod_name] = getattr(m, "__version__", "installed")
        except ImportError:
            modules[mod_name] = None

    # #701: Serverzeit in Europe/Berlin als einfaches Debugging-Mittel fuer
    # Zeitverwechslungen (Footer zeigt "Serverzeit: HH:MM (Europe/Berlin)").
    from datetime import datetime
    try:
        from zoneinfo import ZoneInfo
        _berlin_now = datetime.now(ZoneInfo("Europe/Berlin"))
    except Exception:
        _berlin_now = datetime.now()
    return {
        "pbp_version": __version__,
        "python_version": platform.python_version(),
        "platform": platform.system(),
        "platform_detail": platform.platform(),
        "data_dir": str(data_dir),
        "db_size_bytes": db_size,
        "db_size_mb": round(db_size / (1024 * 1024), 2),
        "document_count": doc_count,
        "modules": modules,
        "mcp_connection": get_connection_status(),
        "server_time": _berlin_now.strftime("%H:%M"),
        "server_time_iso": _berlin_now.isoformat(),
        "timezone": "Europe/Berlin",
        # #1093: laufen Dashboard und MCP-Server in verschiedenen Fassungen, und ist die Datenbank neuer als dieses Programm?
        "fassung_laufend": os.environ.get("PBP_FASSUNG") or __version__,
        "datenbank_zu_neu": _schema_zu_neu(),
    }


def _schema_zu_neu():
    from .services import schema_schutz
    return schema_schutz.zu_neu(_db)


# === Datenschutz-Selbstauskunft (v1.7.0 #581) ===

@app.get("/api/privacy/self-disclosure.pdf")
def api_privacy_self_disclosure():
    """Erstellt ein PDF mit allen ueber den User gespeicherten Daten (#581).

    DSGVO-Art-15-tauglich. Enthaelt keine sensitive Dokumente-Inhalte —
    nur Metadaten + Anzahlen.
    """
    from .export_report import generate_data_self_disclosure
    profile = _db.get_profile()
    from .database import get_data_dir
    export_dir = ablage.ausgabe_ordner(_db)
    path = ablage.freier_pfad(export_dir, "datenauskunft.pdf")
    generate_data_self_disclosure(_db, profile, path)
    return FileResponse(
        str(path),
        filename="PBP_Datenauskunft.pdf",
        media_type="application/pdf",
    )


# === Aktivitaets-Heatmap (v1.7.0 #579) ===

@app.get("/api/stats/heatmap")
def api_stats_heatmap(days: int = 365):
    """Liefert Tages-Aktivitaet fuer die Heatmap (#579).

    Aggregiert pro Tag die Anzahl Aktionen aus:
    - Bewerbungen (applied_at)
    - Statuswechsel (application_events)
    - Termine (application_meetings.meeting_date)
    - Follow-ups (scheduled_date)
    - Notizen (created_at)

    Rueckgabe: Liste von {date: 'YYYY-MM-DD', count: N, breakdown: {...}}
    """
    from datetime import datetime, timedelta
    from collections import defaultdict

    days = max(30, min(int(days or 365), 730))
    today = datetime.now().date()
    cutoff = (today - timedelta(days=days)).isoformat()
    pid = _db.get_active_profile_id()
    conn = _db.connect()

    counts = defaultdict(lambda: {"applications": 0, "events": 0, "meetings": 0, "followups": 0})
    # #1106: jede Quelle mit Profilfilter, und eine Abfrage, die scheitert,
    # wird benannt statt still als 0 gezaehlt (#989).
    luecken = []
    quellen = (
        ("applications",
         "SELECT applied_at AS tag FROM applications "
         "WHERE applied_at >= ? AND (profile_id=? OR profile_id IS NULL)"),
        ("events",
         "SELECT e.event_date AS tag FROM application_events e "
         "JOIN applications a ON a.id = e.application_id "
         "WHERE e.event_date >= ? AND (a.profile_id=? OR a.profile_id IS NULL)"),
        ("meetings",
         "SELECT meeting_date AS tag FROM application_meetings "
         "WHERE meeting_date >= ? AND (profile_id=? OR profile_id IS NULL)"),
        ("followups",
         "SELECT f.scheduled_date AS tag FROM follow_ups f "
         "JOIN applications a ON a.id = f.application_id "
         "WHERE f.scheduled_date >= ? AND (a.profile_id=? OR a.profile_id IS NULL)"),
    )
    for art, sql in quellen:
        try:
            for r in conn.execute(sql, (cutoff, pid)).fetchall():
                d = (r["tag"] or "")[:10]
                if d >= cutoff:
                    counts[d][art] += 1
        except Exception as exc:
            logger.warning("Heatmap: %s nicht lesbar: %s", art, exc)
            luecken.append(art)

    result = []
    for day_str, data in sorted(counts.items()):
        total = sum(data.values())
        if total > 0:
            result.append({"date": day_str, "count": total, "breakdown": dict(data)})

    return {
        "from": cutoff,
        "to": today.isoformat(),
        "days": days,
        "total_active_days": len(result),
        "max_per_day": max((r["count"] for r in result), default=0),
        "data": result,
        # #1106: was fehlt, ist keine 0.
        "nicht_lesbar": luecken,
    }


# === Skill-Zeitraeume API (v1.7.0 #572) ===

@app.get("/api/skills/{skill_id}/periods")
def api_skill_periods(skill_id: str):
    """Liste der Zeitraeume eines Skills (#572)."""
    return {"periods": _db.get_skill_periods(skill_id)}


@app.post("/api/skills/{skill_id}/periods")
async def api_add_skill_period(skill_id: str, request: Request):
    """Neuen Zeitraum hinzufuegen (#572)."""
    data = await request.json()
    sp_id = _db.add_skill_period(
        skill_id,
        start_year=data.get("start_year"),
        end_year=data.get("end_year"),
        level=data.get("level"),
        notes=data.get("notes") or "",
    )
    return {"status": "created", "id": sp_id}


@app.delete("/api/skills/periods/{period_id}")
async def api_delete_skill_period(period_id: str):
    """Skill-Zeitraum loeschen (#572)."""
    ok = _db.delete_skill_period(period_id)
    if not ok:
        return JSONResponse({"error": "Nicht gefunden"}, status_code=404)
    return {"status": "deleted"}


# === Application-Jobs / Aufwand / Stellen-Vergleich (v1.7.0-beta.11) ===

@app.get("/api/applications/{app_id}/jobs")
def api_app_jobs(app_id: str):
    """Alle Stellen, die mit einer Bewerbung verknuepft sind (#472)."""
    jobs = _db.get_jobs_for_application(app_id)
    return {"jobs": jobs, "count": len(jobs)}


@app.post("/api/applications/{app_id}/jobs")
async def api_link_app_job(app_id: str, request: Request):
    """Eine Stelle mit einer Bewerbung verknuepfen (#472)."""
    data = await request.json()
    job_hash = data.get("job_hash") or ""
    if not job_hash:
        return JSONResponse({"error": "job_hash ist Pflicht"}, status_code=400)
    link_id = _db.link_application_to_job(
        app_id, job_hash,
        version_label=data.get("version_label") or "",
        is_primary=bool(data.get("is_primary", False)),
    )
    # 1.9.0 (#1324): die Notizen der Stelle gehen mit, wie beim Anlegen; nichts doppelt.
    uebernommen = 0
    try:
        from .services import stellen_notizen as _sn
        uebernommen = _sn.in_bewerbung_uebernehmen(_db, app_id, job_hash)
    except Exception as exc:  # noqa: BLE001 - die Verknuepfung steht schon
        logger.debug("Stellennotizen beim Verknuepfen (#1324): %s", exc)
    return {"status": "linked", "id": link_id, "stellen_notizen_uebernommen": uebernommen}


@app.delete("/api/applications/{app_id}/jobs/{job_hash:path}")
async def api_unlink_app_job(app_id: str, job_hash: str):
    """Stellen-Verknuepfung von einer Bewerbung entfernen (#472)."""
    ok = _db.unlink_application_job(app_id, job_hash)
    if not ok:
        return JSONResponse({"error": "Verknüpfung nicht gefunden"}, status_code=404)
    return {"status": "unlinked"}


@app.get("/api/applications/{app_id}/aufwand")
def api_app_aufwand(app_id: str):
    """Aufwand-Aggregation pro Bewerbung (#568)."""
    return _db.get_aufwand_summary(application_id=app_id)


@app.get("/api/applications/{app_id}/costs")
def api_app_costs(app_id: str):
    """Kosten-Liste pro Bewerbung (#568)."""
    return {"costs": _db.list_application_costs(application_id=app_id)}


@app.post("/api/applications/{app_id}/costs")
async def api_app_add_cost(app_id: str, request: Request):
    """Kosten zu einer Bewerbung erfassen (#568)."""
    data = await request.json()
    try:
        cid = _db.add_application_cost({
            "application_id": app_id,
            "kind": data.get("kind") or "sonstiges",
            "amount": data.get("amount") or 0,
            "description": data.get("description"),
            "incurred_at": data.get("incurred_at"),
        })
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return {"status": "created", "id": cid}


@app.get("/api/costs")
def api_costs_list():
    """Alle Kostenposten des Profils, auch die ohne Bewerbung (#1422)."""
    posten = _db.list_application_costs()
    ohne_datum = sum(1 for p in posten if not (p.get("incurred_at") or "")[:10])
    summe = round(sum(float(p.get("amount") or 0) for p in posten), 2)
    return {"costs": posten, "summe_eur": summe, "ohne_datum": ohne_datum}


@app.post("/api/costs")
async def api_add_cost(request: Request):
    """Kosten ohne Bewerbung erfassen (#1422): Abo, Pruefungsgebuehr, Reise."""
    data = await request.json()
    try:
        betrag = float(data.get("amount") or 0)
    except (TypeError, ValueError):
        betrag = 0.0
    if betrag <= 0:
        return JSONResponse({"error": "Bitte einen Betrag über 0 € angeben."},
                            status_code=400)
    tag = str(data.get("incurred_at") or "").strip()[:10]
    if tag:
        try:
            datetime.strptime(tag, "%Y-%m-%d")
        except ValueError:
            return JSONResponse({"error": "Das Datum muss TT.MM.JJJJ sein."},
                                status_code=400)
    try:
        cid = _db.add_application_cost({
            "kind": data.get("kind") or "sonstiges",
            "amount": betrag,
            "description": data.get("description"),
            "incurred_at": tag or None,
        })
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return {"status": "created", "id": cid}


@app.delete("/api/costs/{cost_id}")
async def api_delete_cost(cost_id: str):
    """Kosten-Eintrag loeschen (#568)."""
    ok = _db.delete_application_cost(cost_id)
    if not ok:
        return JSONResponse({"error": "Nicht gefunden"}, status_code=404)
    return {"status": "deleted"}


@app.get("/api/jobs/compare")
def api_jobs_compare(a: str, b: str):
    """Vergleicht zwei Stellen strukturiert (#580). Frontend-friendly Variante."""
    from .services.typed_ids import strip_prefix
    ha = strip_prefix(a)
    hb = strip_prefix(b)
    ja = _db.get_job(ha)
    jb = _db.get_job(hb)
    if not ja or not jb:
        return JSONResponse({"fehler": "Mindestens eine Stelle nicht gefunden"}, status_code=404)
    import re
    def _tokens(text):
        return set(re.findall(r"[a-zäöüß0-9]+", (text or "").lower())) - {
            "und", "der", "die", "das", "ein", "eine", "fuer", "im", "mit",
            "bei", "von", "zu", "in", "an", "the", "and", "for", "with",
        }
    title_a = _tokens(ja.get("title", ""))
    title_b = _tokens(jb.get("title", ""))
    desc_a = _tokens(ja.get("description", ""))
    desc_b = _tokens(jb.get("description", ""))
    common_title = title_a & title_b
    return {
        "stelle_a": {
            "hash": ja.get("hash"), "title": ja.get("title"),
            "company": ja.get("company"), "score": ja.get("score"),
            "source": ja.get("source"),
            "salary_min": ja.get("salary_min"), "salary_max": ja.get("salary_max"),
            "location": ja.get("location"),
            "is_active": bool(ja.get("is_active")),
            "description_length": len(ja.get("description") or ""),
        },
        "stelle_b": {
            "hash": jb.get("hash"), "title": jb.get("title"),
            "company": jb.get("company"), "score": jb.get("score"),
            "source": jb.get("source"),
            "salary_min": jb.get("salary_min"), "salary_max": jb.get("salary_max"),
            "location": jb.get("location"),
            "is_active": bool(jb.get("is_active")),
            "description_length": len(jb.get("description") or ""),
        },
        "vergleich": {
            "titel_gemeinsam": sorted(common_title),
            "titel_nur_a": sorted(title_a - title_b),
            "titel_nur_b": sorted(title_b - title_a),
            "beschreibung_overlap_pct": (
                round(len(desc_a & desc_b) / max(len(desc_a | desc_b), 1) * 100, 1)
                if (desc_a or desc_b) else 0
            ),
            "score_diff": (ja.get("score") or 0) - (jb.get("score") or 0),
            "gleiche_firma": (ja.get("company") or "").lower().strip() == (jb.get("company") or "").lower().strip(),
        },
    }


# v1.7.0-beta.31 (#595): GET /api/jobs/{hash} — bewusst NACH
# /api/jobs/compare (oben) registriert, damit FastAPI die statische
# Compare-Route zuerst matcht.
@app.get("/api/jobs/{job_hash}")
def api_get_job_detail(job_hash: str):
    """Liefert Job-Details unabhaengig von is_active.

    Anwendungsfall: Bewerbung verlinkt auf eine Stelle, die nach
    `bewerbung_erstellt` aussortiert wurde — die Detail-Ansicht muss
    trotzdem aufrufbar sein.
    """
    pid = _db.get_active_profile_id()
    resolved = _db.resolve_job_hash(job_hash)
    if not resolved:
        return JSONResponse({"error": "Stelle nicht gefunden"}, status_code=404)
    conn = _db.connect()
    row = conn.execute(
        "SELECT * FROM jobs WHERE hash=? AND (profile_id=? OR profile_id IS NULL)",
        (resolved, pid)
    ).fetchone()
    if not row:
        return JSONResponse({"error": "Stelle nicht gefunden"}, status_code=404)
    job = _db._serialize_job_row(row)
    # #1171 (G85): dieselben Felder wie in der Liste — Punkte mit Reglern, Daumen, Datenguete. Die Stelle sieht aus
    # JEDEM Weg gleich aus; vorher kam sie von hier ohne Daumen und mit dem rohen Wert (Sprung aus einer Firma,
    # Timeline, Nachladen der Beschreibung), waehrend die Liste sie angereichert zeigte (#1087 C1: ein Wert je Stelle).
    try:
        _db._mit_scoring_reglern([job], sortieren=False)
        _guete_anreichern([job])
    except Exception as exc:  # pragma: no cover — die Details duerfen nie an der Anreicherung scheitern
        logger.debug("Anreicherung der Stelle uebersprungen (#1171): %s", exc)
    # v1.7.143 (#1126): dieselbe Antwort auf "schon beworben?" wie in der
    # Liste und in den Werkzeugen.
    from .services import bewerbungs_hinweis as _bh
    _bh.anreichern(_db, [job])
    _aussortier_befund(job)  # #1362 P4/P5
    return job


# === Notizen an Stellen (#1316) ===
# Analog zu den Notizen der Bewerbung (/api/applications/{id}/notes), aber in
# einer eigenen Tabelle: nie Teil des Anzeigentexts, nie in den Punkten.
# Schreibende Aufrufe faengt der Schema-Schutz von selbst ab (/api/..., POST/PUT/DELETE).

def _notiz_fehler(erg: dict):
    code = 404 if erg.get("grund") == "nicht_gefunden" else 400
    return JSONResponse({"error": erg.get("fehler") or "Fehler"}, status_code=code)


@app.get("/api/jobs/{job_hash}/notizen")
def api_job_notizen(job_hash: str):
    from .services import stellen_notizen as _sn
    job = _db.get_job(job_hash)
    if not job:
        return JSONResponse({"error": "Stelle nicht gefunden"}, status_code=404)
    return {"notizen": _sn.liste(_db, job_hash),
            "notizteil_in_beschreibung": _sn.notizteil_erkennen(job.get("description"))}


@app.post("/api/jobs/{job_hash}/notizen")
async def api_job_notiz_anlegen(job_hash: str, request: Request):
    from .services import stellen_notizen as _sn
    data = await request.json()
    erg = _sn.anlegen(_db, job_hash, (data or {}).get("text"), herkunft="mensch")
    return {"status": "ok", "notiz": erg["notiz"]} if erg["ok"] else _notiz_fehler(erg)


@app.get("/api/notizteile")
def api_notizteile_vorschau():
    """Sammel-Vorschau (#1324): alle aktiven Stellen mit einem alten Notizteil hinter '---'."""
    from .services import stellen_notizen as _sn
    stellen = _sn.sammel_vorschau(_db)
    return {"stellen": stellen, "anzahl": len(stellen)}


@app.post("/api/notizteile/uebernehmen")
async def api_notizteile_uebernehmen(request: Request):
    """Sammel-Uebernahme (#1324) nach der Vorschau; `hashes` grenzt ein, sonst alle aus der Vorschau."""
    from .services import stellen_notizen as _sn
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001 - leerer Rumpf heisst: alle
        data = {}
    return {"status": "ok", **_sn.sammel_uebernehmen(_db, (data or {}).get("hashes"))}


@app.post("/api/jobs/{job_hash}/notizen/aus-beschreibung")
async def api_job_notiz_aus_beschreibung(job_hash: str):
    """Verschiebt den Notizteil hinter '---' in eine Notiz - nur auf Klick, je Stelle."""
    from .services import stellen_notizen as _sn
    erg = _sn.aus_beschreibung_uebernehmen(_db, job_hash)
    return {"status": "ok", "notiz": erg["notiz"]} if erg["ok"] else _notiz_fehler(erg)


@app.put("/api/jobs/{job_hash}/notizen/{notiz_id}")
async def api_job_notiz_aendern(job_hash: str, notiz_id: int, request: Request):
    from .services import stellen_notizen as _sn
    data = await request.json()
    erg = _sn.aendern(_db, job_hash, notiz_id, (data or {}).get("text"))
    return {"status": "ok", "notiz": erg["notiz"]} if erg["ok"] else _notiz_fehler(erg)


@app.delete("/api/jobs/{job_hash}/notizen/{notiz_id}")
async def api_job_notiz_loeschen(job_hash: str, notiz_id: int):
    from .services import stellen_notizen as _sn
    erg = _sn.loeschen(_db, job_hash, notiz_id)
    return {"status": "ok"} if erg["ok"] else _notiz_fehler(erg)


# === Kontakte API (v1.7.0 #563) ===

# v1.7.0-beta.39 (#608): Kontakt-Kategorien CRUD

@app.get("/api/contacts/categories")
def api_list_contact_categories():
    items = _db.list_contact_categories()
    return {"categories": items, "count": len(items)}


@app.post("/api/contacts/categories")
async def api_add_contact_category(request: Request):
    data = await request.json()
    try:
        cid = _db.add_contact_category(
            name=data.get("name") or "",
            color=data.get("color") or "",
            sort_order=int(data.get("sort_order") or 0),
        )
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return {"status": "ok", "id": cid}


@app.put("/api/contacts/categories/{category_id}")
async def api_update_contact_category(category_id: int, request: Request):
    data = await request.json()
    ok = _db.update_contact_category(
        category_id,
        name=data.get("name"),
        color=data.get("color"),
        sort_order=data.get("sort_order"),
    )
    if not ok:
        return JSONResponse({"error": "Kategorie nicht gefunden oder keine Änderung"},
                             status_code=404)
    return {"status": "ok"}


@app.delete("/api/contacts/categories/{category_id}")
async def api_delete_contact_category(category_id: int):
    out = _db.delete_contact_category(category_id)
    if out.get("fehler"):
        return JSONResponse(out, status_code=409)
    return out


@app.post("/api/contacts/categories/migrate-tags")
async def api_migrate_legacy_tags():
    """One-Shot: bestehende Tag-Strings zu Kategorien promoten."""
    n = _db.migrate_legacy_tags_to_categories()
    return {"status": "ok", "migrated_count": n}


# v1.7.0-beta.39 (#606): Pending-Contact-Workflow

@app.get("/api/contacts/pending")
def api_list_pending_contacts():
    """Liste aller LLM-extrahierten Kontakte, die User-Genehmigung
    benoetigen (is_pending=1)."""
    pid = _db.get_active_profile_id()
    conn = _db.connect()
    rows = conn.execute(
        "SELECT * FROM contacts "
        "WHERE (profile_id=? OR profile_id IS NULL) AND is_pending=1 "
        "ORDER BY created_at DESC",
        (pid,)
    ).fetchall()
    items = []
    for r in rows:
        d = dict(r)
        try:
            d["tags"] = json.loads(d.get("tags") or "[]")
        except Exception:
            d["tags"] = []
        items.append(d)
    return {"pending": items, "count": len(items)}


@app.post("/api/contacts/pending/{contact_id}/approve")
async def api_approve_pending_contact(contact_id: str):
    """Genehmigt einen pending-Kontakt — setzt is_pending=0."""
    pid = _db.get_active_profile_id()
    conn = _db.connect()
    cur = conn.execute(
        "UPDATE contacts SET is_pending=0, updated_at=? "
        "WHERE id=? AND (profile_id=? OR profile_id IS NULL) AND is_pending=1",
        (_db_now(), contact_id, pid)
    )
    conn.commit()
    if cur.rowcount == 0:
        return JSONResponse({"error": "Pending-Kontakt nicht gefunden"},
                             status_code=404)
    return {"status": "approved"}


@app.delete("/api/contacts/pending/{contact_id}")
async def api_reject_pending_contact(contact_id: str):
    """Verwirft einen pending-Kontakt (loescht ihn komplett).

    #1110: vorher bleibt eine Spur (nur ein Hash), damit derselbe
    Vorschlag beim naechsten Lauf nicht wiederkommt."""
    pid = _db.get_active_profile_id()
    conn = _db.connect()
    zeile = conn.execute(
        "SELECT full_name, email, company, phone FROM contacts "
        "WHERE id=? AND (profile_id=? OR profile_id IS NULL) AND is_pending=1",
        (contact_id, pid)).fetchone()
    if zeile:
        from .services import kontakt_pflicht
        kontakt_pflicht.ablehnung_merken(_db, dict(zeile))
    cur = conn.execute(
        "DELETE FROM contacts "
        "WHERE id=? AND (profile_id=? OR profile_id IS NULL) AND is_pending=1",
        (contact_id, pid)
    )
    conn.commit()
    if cur.rowcount == 0:
        return JSONResponse({"error": "Pending-Kontakt nicht gefunden"},
                             status_code=404)
    return {"status": "rejected"}


def _db_now():
    """Helper damit wir _now() aus database.py nicht importieren muessen."""
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


@app.get("/api/contacts")
def api_list_contacts(search: str = "", role: str = "", company: str = ""):
    """Liste aller Kontakte des aktiven Profils (#563)."""
    contacts = _db.list_contacts(search=search, role=role, company=company)
    return {"contacts": contacts, "count": len(contacts)}


@app.get("/api/contacts/discover")
def api_contacts_discover():
    """Vorschau-Kandidaten fuer Kontakt-Import aus Bewerbungen + E-Mail-Dokumenten.

    v1.7.0-beta.19: User-Feedback — Kontakte als neues Feature brauchen
    einen einfachen Weg, bestehende Daten (Bewerbungen, Mails) zu
    importieren. Stellen werden NICHT abgeklopft (User-Vorgabe: zu viel
    Rauschen, erst wenn Stelle zur Bewerbung wird ist es relevant).

    Sammelt:
    1. Aus `applications`: distinct (ansprechpartner, kontakt_email)-Paare,
       die nicht leer sind und noch keinen Kontakt mit dieser E-Mail haben.
    2. Aus `documents` mit doc_type='email' und vorhandenem extracted_text:
       E-Mail-Adressen via Regex aus dem Text extrahieren, gruppieren.

    Antwortet mit beiden Listen — der Frontend-Wizard zeigt sie und der
    User entscheidet welche tatsaechlich importiert werden.
    """
    import re
    pid = _db.get_active_profile_id()
    conn = _db.connect()

    # 1. Bewerbungs-Ansprechpartner
    rows = conn.execute(
        "SELECT DISTINCT TRIM(ansprechpartner) AS name, "
        "  TRIM(LOWER(kontakt_email)) AS email, company "
        "FROM applications "
        "WHERE (profile_id=? OR profile_id IS NULL) "
        "AND (TRIM(IFNULL(ansprechpartner, '')) != '' "
        "  OR TRIM(IFNULL(kontakt_email, '')) != '')",
        (pid,)
    ).fetchall()
    existing_emails = {
        (r["email"] or "").strip().lower()
        for r in conn.execute(
            "SELECT email FROM contacts WHERE profile_id=?", (pid,)
        ).fetchall()
        if r["email"]
    }
    from_apps = []
    seen = set()
    for r in rows:
        name = (r["name"] or "").strip()
        email = (r["email"] or "").strip().lower()
        company = (r["company"] or "").strip()
        # Schluessel zur Dedup: email > name+company
        key = email or f"{name}|{company}".lower()
        if not key or key in seen:
            continue
        if email and email in existing_emails:
            continue  # schon als Kontakt vorhanden
        if not name and not email:
            continue
        seen.add(key)
        from_apps.append({
            "full_name": name or email.split("@")[0],
            "email": email,
            "company": company,
            "source": "bewerbung",
            "tags": ["recruiter"],  # vorgeschlagene Default-Rolle
        })

    # 2. Mail-Dokumente
    email_re = re.compile(r"[\w\.-]+@[\w\.-]+\.[\w]{2,}")
    rows = conn.execute(
        "SELECT id, filename, extracted_text "
        "FROM documents WHERE (profile_id=? OR profile_id IS NULL) "
        "AND doc_type='email' AND extracted_text IS NOT NULL "
        "AND LENGTH(extracted_text) > 20",
        (pid,)
    ).fetchall()
    from_mails: dict[str, dict] = {}
    for r in rows:
        text = r["extracted_text"] or ""
        # Limitieren — nur die ersten 4 KB des extracted_text durchsuchen
        # (typischer Header-Bereich), spart Rechenzeit bei langen Mails
        for m in email_re.findall(text[:4000]):
            email = m.lower().strip(".,;:")
            if email in existing_emails:
                continue
            if email.endswith((".png", ".jpg", ".gif")):  # Bilder skippen
                continue
            if email not in from_mails:
                from_mails[email] = {
                    "full_name": email.split("@")[0],
                    "email": email,
                    "company": email.split("@", 1)[1].split(".")[0].title()
                                if "@" in email else "",
                    "source": "email",
                    "tags": [],
                    "found_in": [],
                }
            if r["filename"] and r["filename"] not in from_mails[email]["found_in"]:
                from_mails[email]["found_in"].append(r["filename"])

    return {
        "from_applications": from_apps,
        "from_emails": list(from_mails.values()),
        "summary": {
            "applications_count": len(from_apps),
            "emails_count": len(from_mails),
            "total_existing_contacts": len(existing_emails),
        },
    }


@app.post("/api/contacts/import-discovered")
async def api_contacts_import_discovered(request: Request):
    """Importiert ausgewaehlte Kandidaten als echte Kontakte (#563).

    Body: {
      "candidates": [
        {"full_name": "...", "email": "...", "company": "...", "tags": [...]},
        ...
      ]
    }
    """
    data = await request.json()
    candidates = data.get("candidates") or []
    if not isinstance(candidates, list):
        return JSONResponse({"error": "candidates muss eine Liste sein"}, status_code=400)

    pid = _db.get_active_profile_id()
    conn = _db.connect()
    existing_emails = {
        (r["email"] or "").strip().lower()
        for r in conn.execute(
            "SELECT email FROM contacts WHERE profile_id=?", (pid,)
        ).fetchall()
        if r["email"]
    }

    created = 0
    skipped = 0
    errors = []
    for cand in candidates:
        if not isinstance(cand, dict):
            continue
        email = (cand.get("email") or "").strip().lower()
        name = (cand.get("full_name") or "").strip()
        if not name and not email:
            skipped += 1
            continue
        if email and email in existing_emails:
            skipped += 1
            continue
        try:
            # v1.7.67 (#1011): ueber das Nadeloehr. Die lokale
            # E-Mail-Pruefung oben bleibt als schneller Vorfilter; der
            # Dienst erkennt zusaetzlich Name+Firma wieder.
            from .services import kontakt_pflicht as _kp
            _befund = _kp.sicherstellen(
                _db, name=name or email.split("@")[0], email=email,
                firma=(cand.get("company") or "").strip(),
                tags=cand.get("tags") or [],
                zusatz={"notes": cand.get("notes") or ""})
            if _befund.get("status") == "fehler":
                raise RuntimeError(_befund.get("fehler", "unbekannt"))
            if email:
                existing_emails.add(email)
            if _befund.get("status") == "angelegt":
                created += 1
            else:
                skipped += 1
        except Exception as exc:
            errors.append({"name": name, "email": email, "error": str(exc)[:200]})

    return {
        "status": "ok",
        "created": created,
        "skipped": skipped,
        "errors": errors,
    }


@app.post("/api/contacts")
async def api_create_contact(request: Request):
    """Neuen Kontakt anlegen (#563)."""
    data = await request.json()
    try:
        cid = _db.add_contact(data)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return {"status": "created", "id": cid}


@app.post("/api/contacts/enrich-from-linkedin")
async def api_contact_enrich_from_linkedin(request: Request):
    """Erstellt einen Claude-in-Chrome-Prompt zur LinkedIn-Anreicherung (#563).

    v1.7.0-beta.21: User-Feedback — wenn ein LinkedIn-Link beim Kontakt
    eingegeben wird, sollte PBP daraus weitere Daten ziehen koennen.
    LinkedIn blockt direkten Scraping zuverlaessig (Login-Wall, Bot-
    Detection), aber im **eingeloggten Chrome-Tab** mit der Claude-in-
    Chrome-Extension funktioniert es stabil.

    Body: {"contact_id": "..."} ODER {"linkedin_url": "..."}

    Antwort: ein Prompt-Block den der User in Claude einfuegt. Claude
    liest das Profil im angemeldeten Chrome-Tab, entnimmt die
    sichtbaren Felder (Name, Position, Firma, Standort, Skills) und
    traegt das Ergebnis mit kontakt_bearbeiten/kontakt_anlegen ein (#1200 A1).
    """
    data = await request.json()
    cid = (data.get("contact_id") or "").strip()
    li_url = (data.get("linkedin_url") or "").strip()

    if cid:
        contact = _db.get_contact(cid)
        if not contact:
            return JSONResponse({"error": "Kontakt nicht gefunden"}, status_code=404)
        li_url = li_url or contact.get("linkedin_url") or ""
    if not li_url:
        return JSONResponse(
            {"error": "linkedin_url fehlt — entweder im Body oder am Kontakt hinterlegen"},
            status_code=400,
        )
    if "linkedin.com/in/" not in li_url:
        return JSONResponse(
            {"error": "URL ist keine LinkedIn-Profil-URL (linkedin.com/in/...)"},
            status_code=400,
        )

    # JS-Snippet fuer DOM-Extraktion. Selektoren rotieren bei LinkedIn,
    # daher mehrere Strategien.
    extraction_js = """
(() => {
  const text = (sel) => {
    const el = document.querySelector(sel);
    return (el?.innerText || el?.textContent || '').trim();
  };
  const all = (sel) => Array.from(document.querySelectorAll(sel))
    .map((el) => (el?.innerText || el?.textContent || '').trim())
    .filter(Boolean);
  return {
    name: text('h1') || text('h2'),
    headline: text('.text-body-medium') || text('[data-generated-suggestion-target]'),
    location: text('.text-body-small.inline.t-black--light.break-words')
              || text('.pv-text-details__left-panel'),
    current_position: text('[data-field="experience"] li:first-child .t-bold span')
                       || text('.pv-text-details__right-panel'),
    company: text('.pv-text-details__right-panel .inline-show-more-text')
              || text('section[data-section="experience"] .pvs-entity__path-node'),
    skills: all('section[data-section="skills"] .pvs-entity__path-node, [data-field="skills"] .pvs-entity__path-node').slice(0, 10),
    about_excerpt: text('section[data-section="summary"] .pvs-entity__path-node')?.slice(0, 400),
    _source_url: window.location.href,
    _selector_health: {
      h1: !!document.querySelector('h1'),
      sections: document.querySelectorAll('section').length,
    },
  };
})()
""".strip()

    # #1200 A1: Claude schreibt ueber die PBP-Werkzeuge zurueck, nicht ueber
    # die REST-Schnittstelle (die erreicht Claude Desktop gar nicht), und der
    # Nutzertext traegt keinen Code. Das Skript bleibt im Feld extraction_js.
    if cid:
        kid = f"CON-{str(contact.get('id') or cid)[:8]}"
        wer = (contact.get("full_name") or "").strip() or "diesen Kontakt"
        zurueck = (
            f"3. Lies mit kontakt_anzeigen(kontakt_id='{kid}'), was PBP schon über {wer} weiß.\n"
            f"4. Ergänze den Kontakt mit kontakt_bearbeiten(kontakt_id='{kid}', ...): "
            "leere Felder füllst du direkt (position, firma). Steht dort schon etwas anderes, "
            "frag mich kurz, bevor du es ersetzt.\n"
            "5. Standort und Kurzprofil gehören in notizen. kontakt_bearbeiten ersetzt die Notizen, "
            "also gib die bisherigen Notizen mit und hänge das Neue an.\n"
        )
    else:
        zurueck = (
            "3. Lege den Kontakt mit kontakt_anlegen(name=..., firma=..., position=..., "
            f"linkedin_url='{li_url}', notizen=<Standort und Kurzprofil>) an. Meldet PBP, dass es "
            "ihn schon gibt, ergänze den vorhandenen mit kontakt_bearbeiten(kontakt_id=...) und "
            "lege keinen zweiten an.\n"
        )
    prompt = (
        "PBP — Kontakt aus LinkedIn ergänzen\n\n"
        f"1. Öffne im Chrome-Tab, in dem ich bei LinkedIn angemeldet bin: {li_url}\n"
        "2. Lies die sichtbare Seite (get_page_text): Name, Position, Firma, Standort und die "
        "ersten Sätze des Profiltexts. Übernimm nur, was dort steht — nichts ergänzen oder raten.\n"
        f"{zurueck}"
        "Zum Schluss: sag mir in einem Satz, was du in PBP geändert hast. Konntest du das Profil "
        "nicht lesen (nicht angemeldet, Seite leer), sag das und ändere nichts."
    )

    return {
        "status": "ok",
        "linkedin_url": li_url,
        "contact_id": cid or None,
        "prompt": prompt,
        "extraction_js": extraction_js,
        "hinweis": (
            "LinkedIn lässt keine Abrufe vom Server zu (Login-Wall, Bot-Detection). "
            "Claude liest das Profil deshalb in deinem angemeldeten Chrome-Tab — so, "
            "wie du es selbst siehst — und trägt es über PBP ein."
        ),
    }


@app.put("/api/contacts/{contact_id}")
async def api_update_contact(contact_id: str, request: Request):
    """Kontakt aktualisieren (#563)."""
    data = await request.json()
    ok = _db.update_contact(contact_id, data)
    if not ok:
        return JSONResponse({"error": "Kontakt nicht gefunden oder keine Änderungen"}, status_code=404)
    return {"status": "updated"}


@app.delete("/api/contacts/{contact_id}")
async def api_delete_contact(contact_id: str):
    """Kontakt loeschen (#563). FK CASCADE entfernt Verknuepfungen."""
    ok = _db.delete_contact(contact_id)
    if not ok:
        return JSONResponse({"error": "Kontakt nicht gefunden"}, status_code=404)
    return {"status": "deleted"}


@app.get("/api/contacts/{contact_id}/links")
def api_contact_links(contact_id: str):
    """Alle Verknuepfungen eines Kontakts (#563), mit lesbarem Ziel (#1171): Titel, Firma, Status."""
    return {"links": _db.get_contact_links_mit_ziel(contact_id)}


@app.post("/api/contacts/{contact_id}/links")
async def api_link_contact(contact_id: str, request: Request):
    """Verknuepft Kontakt mit Bewerbung/Meeting/Stelle/Firma (#563)."""
    data = await request.json()
    target_kind = data.get("target_kind") or ""
    target_id = data.get("target_id") or ""
    role = data.get("role") or ""
    notes = data.get("notes") or ""
    if target_kind not in ("application", "meeting", "job", "company"):
        return JSONResponse(
            {"error": "target_kind muss application/meeting/job/company sein"},
            status_code=400,
        )
    try:
        link_id = _db.link_contact(contact_id, target_kind, target_id, role=role, notes=notes)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return {"status": "linked", "id": link_id}


@app.delete("/api/contacts/links/{link_id}")
async def api_unlink_contact(link_id: str):
    """Loescht eine Kontakt-Verknuepfung (#563)."""
    ok = _db.unlink_contact(link_id)
    if not ok:
        return JSONResponse({"error": "Verknüpfung nicht gefunden"}, status_code=404)
    return {"status": "unlinked"}


@app.get("/api/applications/{app_id}/contacts")
def api_application_contacts(app_id: str):
    """Liste aller Kontakte zu einer Bewerbung (#563)."""
    contacts = _db.get_contacts_for_target("application", app_id)
    return {"contacts": contacts, "count": len(contacts)}


# === CSV-Export (v1.7.0 #578) ===

def _csv_zelle_sicher(text: str) -> str:
    """Neutralisiert Zellen, die Excel/LibreOffice als Formel lesen wuerden.

    Beginnt ein Text mit =, +, @, Tabulator oder Wagenruecklauf (oder mit -,
    wenn es keine Zahl ist), steht ein Hochkomma davor. Negative Zahlen
    ("-5", "-3,5") bleiben Zahlen. v1.7.145: ein Firmen- oder Titeltext aus
    einer Anzeige oder Mail wie  =HYPERLINK(...)  wurde sonst beim Oeffnen
    des Exports ausgefuehrt.
    """
    import re
    if not text:
        return text
    if text[0] in ("=", "+", "@", chr(9), chr(13)) or (
            text[0] == "-" and not re.fullmatch(r"-[0-9]+(?:[.,][0-9]+)?", text)):
        return "'" + text
    return text


def _csv_response(rows: list[dict], columns: list[tuple[str, str]],
                   filename: str) -> Response:
    """Hilfsfunktion fuer CSV-Antworten mit UTF-8-BOM und de-Locale.

    columns ist [(label, db_field), ...]. Header in Deutsch, Daten als
    Strings (Datums-Formatierung DD.MM.YYYY).
    """
    import csv
    import io
    from datetime import datetime

    out = io.StringIO()
    writer = csv.writer(out, delimiter=",", quoting=csv.QUOTE_MINIMAL)
    writer.writerow([label for label, _ in columns])
    for row in rows:
        line = []
        for _, key in columns:
            val = row.get(key) if isinstance(row, dict) else None
            if val is None:
                line.append("")
                continue
            # Datums-Erkennung
            sval = str(val)
            if isinstance(val, str) and len(sval) >= 10 and sval[4] == "-" and sval[7] == "-":
                try:
                    line.append(datetime.fromisoformat(sval[:10]).strftime("%d.%m.%Y"))
                    continue
                except Exception:
                    pass
            line.append(_csv_zelle_sicher(sval))
        writer.writerow(line)
    body = "﻿" + out.getvalue()  # UTF-8-BOM fuer Excel
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/applications/export.csv")
def api_applications_csv():
    """Bewerbungen als CSV exportieren (#578)."""
    apps = _db.get_applications()
    columns = [
        ("ID", "id"),
        ("Firma", "company"),
        ("Titel", "title"),
        ("Status", "status"),
        ("Beworben am", "applied_at"),
        ("Quelle", "source"),
        ("Bewerbungsart", "bewerbungsart"),
        ("URL", "url"),
        ("Ansprechpartner", "ansprechpartner"),
        ("Kontakt-E-Mail", "kontakt_email"),
        ("Notizen", "notes"),
    ]
    return _csv_response(apps, columns, "bewerbungen.csv")


@app.get("/api/jobs/export.csv")
def api_jobs_csv(filter: str = "alle"):
    """Stellen als CSV exportieren (#578)."""
    if filter == "aussortiert":
        jobs = _db.get_dismissed_jobs()
    elif filter == "aktiv":
        jobs = _db.get_active_jobs()
    else:
        jobs = _db.get_active_jobs() + _db.get_dismissed_jobs()
    columns = [
        ("Hash", "hash"),
        ("Firma", "company"),
        ("Titel", "title"),
        ("Standort", "location"),
        ("Score", "score"),
        ("Quelle", "source"),
        ("Stellenart", "employment_type"),
        ("Remote", "remote_level"),
        ("Gefunden am", "found_at"),
        ("Status", "is_active"),
        ("URL", "url"),
    ]
    return _csv_response(jobs, columns, f"stellen_{filter}.csv")


# === Referenzen an Kontakten (v1.7.88, #884, D24) ===
#
# Eigener Pfad `/api/references` statt `/api/contacts/references`: unter
# `/api/contacts/{contact_id}` wuerde FastAPI den festen Pfadteil sonst
# je nach Reihenfolge als Kontakt-ID lesen (#578).

@app.get("/api/references")
def api_references(art: str = "", application_id: str = "",
                         project_id: str = "", contact_id: str = ""):
    from .services import referenzen
    try:
        schluessel = referenzen.art_normalisieren(art) if art else ""
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    refs = _db.list_contact_references(schluessel, application_id,
                                       project_id, contact_id)
    for r in refs:
        r["art_label"] = referenzen.bezeichnung(r["reference_type"])
    return {"referenzen": refs, "anzahl": len(refs),
            "arten": referenzen.arten_liste()}


@app.post("/api/references")
async def api_reference_create(request: Request):
    data = await request.json()
    try:
        erg = _db.add_contact_reference(
            data.get("contact_id") or "", data.get("reference_type") or "",
            data.get("period_text") or "", data.get("note") or "",
            data.get("application_id") or "", data.get("project_id") or "")
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return {"status": "ok", **erg}


@app.get("/api/references/export")
def api_references_export(format: str = "docx", art: str = "",
                                application_id: str = "",
                                project_id: str = "",
                                mit_kontaktdaten: bool = False):
    from .services import referenzen
    try:
        erg = referenzen.exportieren(_db, format, art, application_id,
                                     project_id, mit_kontaktdaten)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    if erg.get("status") != "exportiert":
        return JSONResponse({"error": erg.get("hinweis", "Keine Referenzen.")},
                            status_code=404)
    pfad = Path(erg["datei"])
    media = ("application/pdf" if pfad.suffix == ".pdf" else
             "application/vnd.openxmlformats-officedocument."
             "wordprocessingml.document")
    return FileResponse(str(pfad), filename=pfad.name, media_type=media)


@app.put("/api/references/{ref_id}")
async def api_reference_update(ref_id: str, request: Request):
    data = await request.json()
    felder = {k: data.get(k) for k in ("reference_type", "period_text",
                                        "note", "application_id",
                                        "project_id") if k in data}
    try:
        erg = _db.update_contact_reference(ref_id, felder)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404
                            if "nicht gefunden" in str(exc) else 400)
    return {"status": "ok", **erg}


@app.delete("/api/references/{ref_id}")
async def api_reference_delete(ref_id: str):
    from .services import papierkorb
    zeile = papierkorb.aufheben(_db, "referenz", ref_id)
    if not _db.delete_contact_reference(ref_id):
        return JSONResponse({"error": "Referenz nicht gefunden"},
                            status_code=404)
    return {"status": "ok", "rueckweg": {"art": "referenz", "zeile": zeile} if zeile else None}


# ── Firmen-Ansicht (#1080, Stufe 2) ─────────────────────────────────────────────────────────────────────
# Dieselben Dienste wie die MCP-Werkzeuge firmen_stamm_anzeigen / firmen_vorschlaege_anzeigen / firmen_stamm_bearbeiten: was der
# Mensch hier klickt, kann Claude ebenso. Loeschen, Zusammenfuehren und das Anlegen von Vorschlaegen verlangen `bestaetigt: true`;
# die Rueckfrage stellt das Dashboard dem Menschen, bevor es das sendet.

_FIRMEN_FEHLER = {"fehler": 400, "nicht_gefunden": 404, "schon_da": 409, "gehoert_anderer_firma": 409}


def _firmen_antwort(erg: dict):
    """Ein Dienst-Ergebnis als HTTP-Antwort: Fehlerstatus als 4xx mit `error`, sonst das Ergebnis selbst."""
    code = _FIRMEN_FEHLER.get(erg.get("status"))
    if code:
        return JSONResponse({"error": erg.get("text") or "Das hat nicht geklappt.", **erg}, status_code=code)
    return erg


@app.get("/api/firmen")
def api_firmen_liste(suche: str = ""):
    from .services import firmen_stamm
    liste = firmen_stamm.firmen_liste(_db, suche)
    return {"firmen": liste, "anzahl": len(liste),
            "offene_vorschlaege": firmen_stamm.vorschlaege(_db, maximal=1)["anzahl"]}


@app.get("/api/firmen/ansicht")
def api_firmen_ansicht(name: str = "", id: str = ""):
    from .services import firmen_ansicht
    return _firmen_antwort(firmen_ansicht.ansicht(_db, name=name, firma_id=id))


@app.get("/api/firmen/vorschlaege")
def api_firmen_vorschlaege():
    from .services import firmen_stamm
    return firmen_stamm.vorschlaege(_db)


@app.post("/api/firmen/vorschlaege/anwenden")
async def api_firmen_vorschlaege_anwenden(request: Request):
    from .services import firmen_stamm
    data = await request.json()
    return _firmen_antwort(firmen_stamm.vorschlaege_anwenden(_db, data.get("auswahl"), bestaetigt=data.get("bestaetigt") is True))


@app.post("/api/firmen")
async def api_firma_anlegen(request: Request):
    from .services import firmen_stamm
    data = await request.json()
    return _firmen_antwort(firmen_stamm.firma_anlegen(
        _db, data.get("name"), mutterfirma_id=data.get("mutterfirma_id") or "", branche=data.get("branche") or "",
        standorte=data.get("standorte") or "", notizen=data.get("notizen") or "", aliase=data.get("aliase") or []))


@app.patch("/api/firmen/zuordnungen/{zuordnung_id}")
async def api_firma_zuordnung_aendern(zuordnung_id: str, request: Request):
    from .services import firmen_stamm
    data = await request.json()
    felder = {k: data[k] for k in ("rolle", "von", "bis", "aktuell", "notizen") if k in data}
    if not felder:
        return JSONResponse({"error": "Nichts zu ändern."}, status_code=400)
    return _firmen_antwort(firmen_stamm.zuordnung_aendern(_db, zuordnung_id, **felder))


@app.delete("/api/firmen/zuordnungen/{zuordnung_id}")
async def api_firma_zuordnung_entfernen(zuordnung_id: str):
    from .services import firmen_stamm
    return _firmen_antwort(firmen_stamm.zuordnung_entfernen(_db, zuordnung_id))


@app.patch("/api/firmen/{firma_id}")
async def api_firma_aendern(firma_id: str, request: Request):
    from .services import firmen_stamm
    data = await request.json()
    ergebnis: dict = {}
    if "name" in data:
        ergebnis = firmen_stamm.umbenennen(_db, firma_id, data.get("name"))
        if ergebnis.get("status") != "umbenannt":
            return _firmen_antwort(ergebnis)
    if "mutterfirma_id" in data:
        ergebnis = firmen_stamm.mutterfirma_setzen(_db, firma_id, data.get("mutterfirma_id") or "")
        if ergebnis.get("status") != "gesetzt":
            return _firmen_antwort(ergebnis)
    felder = {k: data[k] for k in ("branche", "standorte", "notizen") if k in data}
    if felder:
        ergebnis = firmen_stamm.firma_bearbeiten(_db, firma_id, **felder)
    if not ergebnis:
        return JSONResponse({"error": "Nichts zu ändern."}, status_code=400)
    return _firmen_antwort(ergebnis)


@app.post("/api/firmen/{firma_id}/aliase")
async def api_firma_alias_hinzufuegen(firma_id: str, request: Request):
    from .services import firmen_stamm
    data = await request.json()
    return _firmen_antwort(firmen_stamm.alias_hinzufuegen(_db, firma_id, data.get("alias"), data.get("art") or "schreibweise"))


@app.delete("/api/firmen/{firma_id}/aliase/{alias_id}")
async def api_firma_alias_entfernen(firma_id: str, alias_id: str):
    from .services import firmen_stamm
    return _firmen_antwort(firmen_stamm.alias_entfernen(_db, firma_id, alias_id))


@app.post("/api/firmen/{firma_id}/zusammenfuehren")
async def api_firma_zusammenfuehren(firma_id: str, request: Request):
    from .services import firmen_stamm
    data = await request.json()
    ziel, quelle = firmen_stamm.firma_laden(_db, firma_id), firmen_stamm.firma_laden(_db, data.get("quelle_id") or "")
    if ziel is None or quelle is None:
        return JSONResponse({"error": "Eine der beiden Firmen gibt es nicht (mehr)."}, status_code=404)
    if data.get("bestaetigt") is not True:
        vorschau = firmen_stamm.zusammenfuehren_vorschau(_db, firma_id, data.get("quelle_id"))
        return JSONResponse({"error": "Bestätigung fehlt.", **vorschau}, status_code=400)
    return _firmen_antwort(firmen_stamm.zusammenfuehren(_db, firma_id, data.get("quelle_id")))


@app.get("/api/firmen/{firma_id}/zusammenfuehren-vorschau")
def api_firma_zusammenfuehren_vorschau(firma_id: str, quelle_id: str = ""):
    """Was beim Zusammenführen übernommen wird und welche Angaben sich widersprechen (#1341). Schreibt nichts."""
    from .services import firmen_stamm
    vorschau = firmen_stamm.zusammenfuehren_vorschau(_db, firma_id, quelle_id)
    if vorschau["status"] == "nicht_gefunden":
        return JSONResponse({"error": vorschau["text"]}, status_code=404)
    return vorschau


@app.delete("/api/firmen/{firma_id}")
async def api_firma_loeschen(firma_id: str, bestaetigt: bool = False):
    from .services import firmen_stamm
    if firmen_stamm.firma_laden(_db, firma_id) is None:
        return JSONResponse({"error": "Diese Firma gibt es nicht (mehr)."}, status_code=404)
    if not bestaetigt:
        return JSONResponse({"error": "Bestätigung fehlt.", "status": "bestaetigung_noetig"}, status_code=400)
    return _firmen_antwort(firmen_stamm.firma_loeschen(_db, firma_id))


@app.post("/api/firmen/{firma_id}/kontakte")
async def api_firma_kontakt_zuordnen(firma_id: str, request: Request):
    from .services import firmen_stamm
    data = await request.json()
    return _firmen_antwort(firmen_stamm.kontakt_zuordnen(
        _db, firma_id, data.get("kontakt_id") or "", rolle=data.get("rolle") or "", von=data.get("von") or "",
        bis=data.get("bis") or "", aktuell=data.get("aktuell"), notizen=data.get("notizen") or ""))


@app.get("/api/contacts/{contact_id}/firmen")
def api_kontakt_firmen(contact_id: str):
    from .services import firmen_stamm
    return {"firmen": firmen_stamm.firmen_des_kontakts(_db, contact_id)}


@app.get("/api/contacts/export.csv")
def api_contacts_csv():
    """Kontakte als CSV exportieren (#578)."""
    contacts = _db.list_contacts()
    columns = [
        ("ID", "id"),
        ("Name", "full_name"),
        ("E-Mail", "email"),
        ("Telefon", "phone"),
        ("LinkedIn", "linkedin_url"),
        ("Firma", "company"),
        ("Position", "position"),
        ("Tags", "tags"),
        ("Notizen", "notes"),
        ("Erstellt am", "created_at"),
    ]
    # Tags-Liste fuer CSV als kommagetrennte String
    for c in contacts:
        if isinstance(c.get("tags"), list):
            c["tags"] = "; ".join(c["tags"])
    return _csv_response(contacts, columns, "kontakte.csv")


# #1171 (G85): EINE Person per Kennung — fuer den Sprung "Zum Kontakt" aus einer Bewerbung, einer Firma oder einem
# anderen Kontakt-Link. Steht bewusst NACH `/api/contacts/export.csv` (und den anderen festen Pfaden unter
# /api/contacts/): FastAPI nimmt sonst "export.csv" als Kennung (derselbe Grund wie bei /api/meetings/export.csv).
@app.get("/api/contacts/{contact_id}")
def api_get_contact(contact_id: str):
    kontakt = _db.get_contact(contact_id)
    if not kontakt:
        return JSONResponse({"error": "Kontakt nicht gefunden"}, status_code=404)
    return kontakt


# Hinweis: /api/meetings/export.csv steht weiter oben in dieser Datei,
# bevor /api/meetings/{meeting_id}, weil FastAPI Routen sonst auf den
# Parameter matched und 404 liefert (#578 in beta.13).


# === Globale Suche (v1.7.0 #571) ===

@app.get("/api/search")
def api_global_search(q: str = "", limit: int = 8):
    """DB-weite Suche ueber alle Entitaeten (#571).

    Stufe 2: Eine Suche, gruppierte Treffer pro Entitaet.
    Suchstring case-insensitive in Titel/Firma/Beschreibung/Notes/Filename.
    """
    query = (q or "").strip().lower()
    if len(query) < 2:
        return {"query": q, "groups": [], "total": 0,
                "hint": "Mindestens 2 Zeichen eingeben"}

    pid = _db.get_active_profile_id()
    conn = _db.connect()
    pattern = f"%{query}%"

    groups = []
    # #1106: eine Gruppe, deren Abfrage scheitert, wird benannt (#989).
    luecken = []
    total = 0

    # 0. Kennung (#1416): sieht die Eingabe aus wie eine Kennung, kommen die Objekte mit dieser Kennung
    # zuerst — aus allen Arten, bei mehreren Treffern alle (PBP waehlt nie still eins).
    from .services.kennung_suche import suche_kennung
    nach_kennung = suche_kennung(_db, q, limit=max(limit, 10))
    luecken.extend(nach_kennung["nicht_lesbar"])
    if nach_kennung["treffer"]:
        groups.append({"label": "Passt zur Kennung", "kind": "kennung",
                       "items": nach_kennung["treffer"], "eindeutig": nach_kennung["eindeutig"]})
        total += len(nach_kennung["treffer"])

    # 1. Bewerbungen
    apps = conn.execute(
        "SELECT id, title, company, status FROM applications "
        "WHERE (LOWER(title) LIKE ? OR LOWER(company) LIKE ? OR LOWER(notes) LIKE ?) "
        "AND (profile_id=? OR profile_id IS NULL) LIMIT ?",
        (pattern, pattern, pattern, pid, limit)
    ).fetchall()
    if apps:
        items = [{
            "kind": "application",
            "id": a["id"],
            "id_typed": f"APP-{a['id'][:8]}",
            "title": a["title"] or "(ohne Titel)",
            "subtitle": f"{a['company'] or ''} · {a['status'] or 'offen'}",
            "url": _hash_ziel("bewerbungen", a["id"]),
        } for a in apps]
        groups.append({"label": "Bewerbungen", "kind": "application", "items": items})
        total += len(items)

    # 1b. Kontakte (#1445): wer einen Namen sucht, meint meist die Person - deshalb direkt nach den Bewerbungen.
    try:
        kontakte = conn.execute(
            "SELECT id, full_name, company, position, email FROM contacts "
            "WHERE (LOWER(full_name) LIKE ? OR LOWER(company) LIKE ? OR LOWER(position) LIKE ? "
            "OR LOWER(email) LIKE ? OR LOWER(notes) LIKE ?) "
            # unbestaetigte Vorschlaege der KI (is_pending) stehen auf der Kontakte-Seite in einem eigenen Block, nicht in der
            # Liste (#1110) - ein Sprung per Kennung faende sie dort nicht.
            "AND profile_id=? AND COALESCE(is_pending, 0)=0 ORDER BY LOWER(full_name) LIMIT ?",
            (pattern, pattern, pattern, pattern, pattern, pid, limit)
        ).fetchall()
        if kontakte:
            items = [{
                "kind": "contact",
                "id": k["id"],
                "title": k["full_name"] or "(ohne Namen)",
                "subtitle": " · ".join(t for t in (k["position"], k["company"]) if t) or (k["email"] or ""),
                "url": "",  # oeffnet sich ueber `kind` + `id` (lib/wege.js `zuKontakt`), wie eine Mail
            } for k in kontakte]
            groups.append({"label": "Kontakte", "kind": "contact", "items": items})
            total += len(items)
    except Exception as exc:
        logger.warning("Suche: Kontakte nicht lesbar: %s", exc)
        luecken.append("Kontakte")

    # 2. Stellen
    jobs = conn.execute(
        "SELECT hash, title, company, source, score, is_active FROM jobs "
        "WHERE (LOWER(title) LIKE ? OR LOWER(company) LIKE ? OR LOWER(description) LIKE ?) "
        "AND (profile_id=? OR profile_id IS NULL) ORDER BY is_active DESC, score DESC LIMIT ?",
        (pattern, pattern, pattern, pid, limit)
    ).fetchall()
    if jobs:
        # #1177: die OEFFENTLICHE Kennung (ohne Profil-Praefix) — dieselbe, die die Stellenliste und jeder Link traegt; mit dem
        # gespeicherten Hash fand die Stellen-Seite die Karte nicht.
        items = [{
            "kind": "job",
            "id": _db._public_job_hash(j["hash"]),
            "id_typed": f"JOB-{(j['hash'] or '').split(':')[-1][:8]}",
            "title": j["title"] or "(ohne Titel)",
            "subtitle": f"{j['company'] or ''} · {j['source'] or ''} · Score {j['score'] or 0}{' (aussortiert)' if not j['is_active'] else ''}",
            "url": _hash_ziel("stellen", _db._public_job_hash(j["hash"])),
        } for j in jobs]
        groups.append({"label": "Stellen", "kind": "job", "items": items})
        total += len(items)

    # 3. Skills (aus profile)
    profile = _db.get_profile()
    if profile:
        skills = profile.get("skills") or []
        matched_skills = [s for s in skills
                          if query in (s.get("name") or "").lower()][:limit]
        if matched_skills:
            items = [{
                "kind": "skill",
                "id": s.get("id"),
                "title": s.get("name"),
                "subtitle": f"Level {s.get('level') or '?'}/5"
                           + (f" seit {s.get('start_year')}" if s.get('start_year') else ""),
                "url": _hash_ziel("profil", "skills"),
            } for s in matched_skills]
            groups.append({"label": "Skills", "kind": "skill", "items": items})
            total += len(items)

    # 4. Dokumente
    try:
        docs = conn.execute(
            "SELECT id, filename, doc_type FROM documents "
            "WHERE LOWER(filename) LIKE ? "
            "AND (profile_id=? OR profile_id IS NULL) LIMIT ?",
            (pattern, pid, limit)
        ).fetchall()
        if docs:
            items = [{
                "kind": "document",
                "id": d["id"],
                "id_typed": f"DOC-{d['id'][:8]}",
                "title": d["filename"],
                "subtitle": f"Typ: {d['doc_type'] or 'sonstiges'}",
                "url": _hash_ziel("dokumente", d["id"]),
            } for d in docs]
            groups.append({"label": "Dokumente", "kind": "document", "items": items})
            total += len(items)
    except Exception as exc:
        logger.warning("Suche: Dokumente nicht lesbar: %s", exc)
        luecken.append("Dokumente")

    # 5. E-Mails
    try:
        emails = conn.execute(
            "SELECT id, subject, sender, application_id FROM application_emails "
            "WHERE (LOWER(subject) LIKE ? OR LOWER(sender) LIKE ? "
            "OR LOWER(body_text) LIKE ?) "
            "AND (profile_id=? OR profile_id IS NULL) LIMIT ?",
            (pattern, pattern, pattern, pid, limit)
        ).fetchall()
        if emails:
            items = [{
                "kind": "email",
                "id": e["id"],
                "id_typed": f"EML-{e['id'][:8]}",
                "title": e["subject"] or "(ohne Betreff)",
                "subtitle": f"Von: {e['sender'] or '?'}",
                # Eine Mail hat ihr eigenes Fenster (Dokumente-Seite, `EmailDetailModal`), aber keine Adresse im Hash: sie oeffnet
                # sich ueber `kind` + `id` (lib/wege.js `zuMail`), gleich ob sie zu einer Bewerbung gehoert (#1177).
                "url": "",
            } for e in emails]
            groups.append({"label": "E-Mails", "kind": "email", "items": items})
            total += len(items)
    except Exception as exc:
        logger.warning("Suche: Mails nicht lesbar: %s", exc)
        luecken.append("E-Mails")

    # 6. Termine
    try:
        meetings = conn.execute(
            "SELECT m.id, m.title, m.notes, m.meeting_date, a.company, a.id as app_id "
            "FROM application_meetings m LEFT JOIN applications a ON a.id = m.application_id "
            "WHERE (LOWER(m.title) LIKE ? OR LOWER(m.notes) LIKE ?) "
            "AND (m.profile_id=? OR m.profile_id IS NULL) LIMIT ?",
            (pattern, pattern, pid, limit)
        ).fetchall()
        if meetings:
            items = [{
                "kind": "meeting",
                "id": m["id"],
                "id_typed": f"APT-{m['id'][:8]}",
                "title": m["title"] or "(ohne Titel)",
                # „ohne Bewerbung“ statt eines Fragezeichens: so sagt schon die Trefferliste, dass der Termin im Kalender aufgeht (#1177)
                "subtitle": f"{m['company'] or 'ohne Bewerbung'} · {(m['meeting_date'] or '')[:10]}",
                # Wie im Kalender selbst: ein Termin mit Bewerbung fuehrt in deren Timeline (Abschnitt Termine), einer ohne
                # Bewerbung oeffnet sich im Kalender (#1177).
                "application_id": m["app_id"] or "",
                "url": (_hash_ziel("bewerbungen", m["app_id"]) if m["app_id"] else _hash_ziel("kalender", m["id"])),
            } for m in meetings]
            groups.append({"label": "Termine", "kind": "meeting", "items": items})
            total += len(items)
    except Exception as exc:
        logger.warning("Suche: Termine nicht lesbar: %s", exc)
        luecken.append("Termine")

    return {"query": q, "groups": groups, "total": total, "nicht_lesbar": luecken}


# === Recap-Funktion (v1.7.0 #576) ===

# === v1.7.0-beta.20: Auto-Aktionen (Expire + Followup-Reconciler) ===

def _run_auto_expire(now_iso: str) -> dict:
    """Setzt Bewerbungen ohne Aktivitaet seit N Tagen auf 'abgelaufen'.

    Settings:
    - `expire_default_days` (Default 60): fuer status='beworben'
    - `expire_eingangsbestaetigung_days` (Default 30): fuer status='eingangsbestaetigung'

    Logik:
    - Letzter Stichtag = max(applied_at, last_event_at)
    - Wenn Stichtag + threshold < now: Status -> 'abgelaufen' + Event schreiben.
    - 'in_vorbereitung' wird NICHT abgelaufen (User arbeitet noch dran).
    - Stati 'interview', 'zweitgespraech', 'angebot', 'angenommen' bleiben
      unangetastet (laufende Verhandlung).
    """
    from datetime import datetime, timedelta
    try:
        d_default = _db.get_setting_zahl("expire_default_days", 60)
    except Exception:
        d_default = 60
    try:
        d_eb = _db.get_setting_zahl("expire_eingangsbestaetigung_days", 30)
    except Exception:
        d_eb = 30

    # #1399: der Tag zaehlt in Ortszeit, gespeichert wird `now_iso` (UTC mit Zone).
    now = (_uhr.zeitpunkt(now_iso) or datetime.now().astimezone()).astimezone()
    stempel = now_iso if isinstance(now_iso, str) and now_iso else _uhr.jetzt()
    pid = _db.get_active_profile_id()
    conn = _db.connect()

    expired = []
    for status, threshold in (("beworben", d_default),
                              ("eingangsbestaetigung", d_eb)):
        cutoff = (now - timedelta(days=threshold)).date().isoformat()
        rows = conn.execute(
            "SELECT a.id, a.company, a.title, a.applied_at, "
            "  COALESCE((SELECT MAX(event_date) FROM application_events "
            "            WHERE application_id=a.id), a.applied_at) AS last_seen "
            "FROM applications a "
            "WHERE a.status=? "
            "AND (a.profile_id=? OR a.profile_id IS NULL) "
            "AND a.applied_at IS NOT NULL",
            (status, pid)
        ).fetchall()
        for r in rows:
            last_seen = (r["last_seen"] or r["applied_at"] or "")[:10]
            if last_seen and last_seen < cutoff:
                conn.execute(
                    "UPDATE applications SET status='abgelaufen', updated_at=? WHERE id=?",
                    (stempel, r["id"])
                )
                conn.execute(
                    "INSERT INTO application_events "
                    "(application_id, status, event_date, notes) VALUES (?, ?, ?, ?)",
                    (r["id"], "abgelaufen", stempel,
                     f"Auto-Expire: {threshold}d ohne Aktivitaet "
                     f"(letzter Stand {last_seen}, vorher: {status}).")
                )
                expired.append({
                    "id": r["id"], "company": r["company"], "title": r["title"],
                    "previous_status": status, "last_seen": last_seen,
                })
    conn.commit()
    return {"expired_count": len(expired), "expired": expired,
            "thresholds": {"beworben": d_default,
                           "eingangsbestaetigung": d_eb}}


def _run_followup_ueberholt(now_iso: str) -> dict:
    """Schliesst Nachfassungen, die der Verfahrensstand ueberholt hat (#945).

    Belegter Fall: eine Nachfassung war seit Tagen ueberfaellig, waehrend
    der Bewerbungsstatus laengst `zweitgespraech` war und ein
    bestaetigter Termin acht Tage spaeter vorlag. Die Aufgabe war
    gegenstandslos und wurde trotzdem angemahnt — und solches Rauschen
    ist der Grund, warum die WICHTIGEN Eintraege uebersehen werden.

    Bewusst auf `hinfaellig`, nicht loeschen: die Historie bleibt.
    Bewusst in der Automatik und nicht beim Lesen — eine Liste
    abzurufen darf nichts veraendern.
    """
    # #1123: dieselbe Funktion wie beim Start und bei den Ereignissen
    # (Statuswechsel, Termin, Mail, Notiz) — eine Frage, eine Antwort.
    from .services import nachfass_abgleich

    try:
        offene = _db.get_pending_follow_ups() or []
        geschlossen = [
            {"id": str(g["id"])[:8], "firma": g["firma"], "grund": g["grund"]}
            for g in nachfass_abgleich.ueberholte_schliessen(_db)]
    except Exception:
        return {"geprueft": 0, "hinfaellig": 0}

    if geschlossen:
        logger.info("Nachfass-Aufraeumer: %d gegenstandslose Nachfassung(en) "
                    "auf hinfaellig gesetzt (#945)", len(geschlossen))
    return {"geprueft": len(offene), "hinfaellig": len(geschlossen),
            "details": geschlossen[:10]}


def _run_auto_followup_reconciler(now_iso: str) -> dict:
    """Stellt sicher dass jede aktive Bewerbung einen offenen Follow-up hat.

    Setting: `followup_default_days` (Default 7) — Tage nach letztem Stand
    bis zum naechsten geplanten FU.

    Logik:
    - Aktive Bewerbungen (status in beworben/eingangsbestaetigung) ohne
      offenen 'geplant'-Follow-up bekommen einen automatisch.
    - scheduled_date = max(applied_at, last_event_at) + N Tage
    - Wenn das Datum bereits in der Vergangenheit liegt: heute + 1d
      (User soll nicht 50 ueberfaellige FUs auf einmal bekommen).
    """
    from datetime import datetime, timedelta
    try:
        default_days = _db.get_setting_zahl("followup_default_days", 7)
    except Exception:
        default_days = 7

    # #1399: Tag und Terminvergleich in Ortszeit (Termine stehen ohne Zone in Ortszeit).
    now = (_uhr.zeitpunkt(now_iso) or datetime.now().astimezone()).astimezone().replace(tzinfo=None)
    today = now.date()
    pid = _db.get_active_profile_id()
    conn = _db.connect()

    rows = conn.execute(
        "SELECT a.id, a.company, a.title, a.applied_at, "
        "  COALESCE((SELECT MAX(event_date) FROM application_events "
        "            WHERE application_id=a.id), a.applied_at) AS last_seen "
        "FROM applications a "
        "WHERE a.status IN ('beworben', 'eingangsbestaetigung') "
        "AND (a.profile_id=? OR a.profile_id IS NULL) "
        "AND a.applied_at IS NOT NULL "
        "AND NOT EXISTS ("
        "  SELECT 1 FROM follow_ups f "
        "  WHERE f.application_id=a.id AND f.status='geplant' "
        "  AND (f.follow_up_type='nachfass' OR f.follow_up_type IS NULL)"
        ") "
        # #700: kein Auto-Nachfass wenn bereits ein zukuenftiger Termin
        # (Interview etc.) existiert — sonst erscheint die Nachfass-
        # Erinnerung NACH dem Interview und verwirrt.
        "AND NOT EXISTS ("
        "  SELECT 1 FROM application_meetings m "
        "  WHERE m.application_id=a.id "
        "  AND m.meeting_date > ? "
        "  AND m.status IN ('geplant', 'bestaetigt')"
        ")",
        (pid, now.isoformat())
    ).fetchall()

    created = []
    for r in rows:
        last_seen = (r["last_seen"] or r["applied_at"] or "")[:10]
        try:
            base = datetime.fromisoformat(last_seen).date()
        except Exception:
            base = today
        scheduled = base + timedelta(days=default_days)
        if scheduled < today:
            scheduled = today + timedelta(days=1)
        try:
            fid = _db.add_follow_up(
                r["id"], scheduled.isoformat(),
                follow_up_type="nachfass",
                template=(
                    f"Auto-Reconciler: {default_days}d nach letzter Aktivität "
                    "({last_seen}). Nachfrage senden falls keine Antwort?"
                ).format(last_seen=last_seen)
            )
            created.append({
                "id": fid, "application_id": r["id"],
                "company": r["company"], "scheduled": scheduled.isoformat(),
            })
        except Exception:
            pass
    return {"created_count": len(created), "created": created,
            "default_days": default_days}


def _run_auto_refetch_descriptions(now_iso: str, max_jobs: int = 8) -> dict:
    """v1.7.0-beta.44 (#622): Auto-Nachladung fehlender Stellenbeschreibungen.

    Bis zu max_jobs aktive Stellen mit leerer/zu kurzer Beschreibung.
    Seit #1038 dieselbe Schleife wie das Nachladen nach dem Suchlauf
    (`services/text_nachzug.holen`): Backoff nach drei Fehlversuchen,
    Text samt Kopf und Neubewertung ueber `nachladen.text_uebernehmen`.

    Bewusst niedriger max_jobs-Default — wir bombardieren keine
    fremden Server. Postet eine Elwosa-Linie, wenn etwas passiert ist.
    """
    from .services import text_nachzug
    # #1139: feste Reihenfolge - nie versuchte zuerst, dann die am laengsten nicht versuchte; Stellen im Backoff fehlen.
    # Vorher die ersten 24 nach Zeilennummer: standen die im Backoff, wurden die uebrigen nie versucht. Auch die Auswahl
    # (#645 Such-URLs, #1189 Quellen mit Auflage) steht dort, an EINER Stelle.
    wahl = text_nachzug.auswahl_befund(_db, limit=max_jobs * 2)
    hashes = wahl["hashes"]
    erg = text_nachzug.holen(_db, hashes, max_jobs=max_jobs, pause=0.5)
    successes, failures = erg["geholt"], erg["fehlgeschlagen"]
    processed, skipped_backoff = erg["versucht"], erg["backoff"] + wahl["im_backoff"]

    if successes > 0 or failures > 0:
        _elwosa_speak_safe("auto_refetch_descriptions", ctx={
            "count": successes,
            "failed": failures,
        })

    return {
        "ran_at": now_iso,
        "found_candidates": wahl["kandidaten"],
        "processed": processed,
        "successes": successes,
        "failures": failures,
        "skipped_backoff": skipped_backoff,
        "netzfehler": erg.get("netzfehler", 0),
        "abgebrochen": erg.get("abgebrochen", ""),
    }


def _run_url_aging_check(now_iso: str, max_jobs: int = 10) -> dict:
    """v1.7.0-beta.73 (#645): URL-Aging-Check.

    Pruefe pro Lauf bis zu max_jobs aktive Stellen auf URL-Health:
      - 404 / Hard-Error -> dismiss als 'veraltet_url'
      - "Stelle vergeben"-Marker im Body -> dismiss
      - Workday-API-404 -> dismiss (SPA-Sonderfall)
      - Title-Token-Mismatch -> dismiss (Server-Replacement)

    Bewusst niedriger Default — wir bombardieren keine fremden Server,
    und ein langsamer Crawl ist akzeptabel weil die Engine ohnehin alle
    paar Minuten laeuft. Mit Backoff: Stellen die einen URL-Aging-Check
    erfolgreich durchlaufen haben werden fuer 24h nicht erneut geprueft
    (in settings als 'url_aging_lastok:{hash}').

    Nicht-dismiss-relevante Status (timeout, blocked, http_error 5xx)
    werden NUR geloggt, nicht aussortiert — koennen transient sein.
    """
    from .services.url_health import check_job_url_health, HealthStatus
    from datetime import datetime, timezone, timedelta
    pid = _db.get_active_profile_id()
    conn = _db.connect()
    # #1189: Quellen mit Auflage (jobtic) ruft PBP nicht selbst ab - sie kommen gar nicht erst in die Auswahl
    # (im SQL, denn nach dem LIMIT wuerden sie jedes Mal dieselben anderen Stellen verdraengen).
    from .services.quellen_auflagen import sql_ohne_abruf
    _ohne, _ohne_params = sql_ohne_abruf("url")
    # #1139: feste Reihenfolge - nie geprueft zuerst, dann die am laengsten nicht geprueft; vorher die ersten 30 nach
    # Zeilennummer, also bei jedem Lauf dieselben (die uebrigen kamen nie dran).
    rows = conn.execute(
        "SELECT j.hash AS hash, j.url AS url, j.title AS title FROM jobs j "
        "LEFT JOIN settings k ON k.key = 'url_aging_lastcheck:' || j.hash "
        "WHERE j.is_active=1 AND (j.profile_id=? OR j.profile_id IS NULL) "
        "AND j.url IS NOT NULL AND j.url != '' "
        "AND COALESCE(j.is_search_url, 0) = 0 "
        + _ohne +
        " ORDER BY (k.value IS NOT NULL), k.value, j.hash LIMIT ?",
        (pid, *_ohne_params, max_jobs * 3),  # Overshoot fuer Backoff-Skip
    ).fetchall()

    now_dt = datetime.now(timezone.utc)
    backoff_window = timedelta(hours=24)
    checked = 0
    dismissed = 0
    expired_hashes: list[str] = []
    skipped_backoff = 0
    by_status: dict[str, int] = {}

    try:
        import httpx
        with httpx.Client(
            follow_redirects=True,
            timeout=15.0,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                              "AppleWebKit/537.36 (KHTML, like Gecko) "
                              "Chrome/131.0.0.0 Safari/537.36",
                "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
            },
        ) as client:
            for row in rows:
                if checked >= max_jobs:
                    break
                h = row["hash"]
                last_ok = _db.get_setting(f"url_aging_lastok:{h}", "") or ""
                if last_ok:
                    try:
                        last_dt = datetime.fromisoformat(last_ok)
                        if now_dt - last_dt < backoff_window:
                            skipped_backoff += 1
                            continue
                    except (ValueError, TypeError):
                        pass
                checked += 1
                # Jede Pruefung steht fest, auch die ohne Ergebnis (Zeitueberschreitung, gesperrt): sonst bliebe sie
                # bei jedem Lauf vorn in der Reihe und verdraengte die uebrigen.
                try:
                    _db.set_setting(f"url_aging_lastcheck:{h}", now_dt.isoformat())
                except Exception:
                    pass
                try:
                    health = check_job_url_health(
                        row["url"], row["title"], client=client,
                    )
                except Exception:
                    by_status["unhandled"] = by_status.get("unhandled", 0) + 1
                    continue
                by_status[health.status.value] = by_status.get(
                    health.status.value, 0
                ) + 1
                if health.should_dismiss:
                    try:
                        _db.dismiss_job(h, "veraltet_url",
                                        herkunft="automatik")
                        dismissed += 1
                        expired_hashes.append(h)
                    except Exception:
                        pass
                elif health.status == HealthStatus.OK:
                    # 24h-Backoff fuer naechsten Check setzen
                    try:
                        _db.set_setting(
                            f"url_aging_lastok:{h}", now_dt.isoformat()
                        )
                    except Exception:
                        pass
    except Exception:
        pass

    if dismissed > 0:
        _elwosa_speak_safe("auto_url_aging", ctx={
            "count": dismissed,
            "checked": checked,
        })

    return {
        "ran_at": now_iso,
        "checked": checked,
        "dismissed": dismissed,
        "by_status": by_status,
        "skipped_backoff": skipped_backoff,
        "expired_hashes": expired_hashes[:5],  # erste 5 fuer Audit
    }


def _run_check_stale_applications(now_iso: str) -> dict:
    """D15 (#650, beta.76): Nachfass-Trigger fuer Bewerbungen ohne Update >7d.

    Iteriert ueber alle Bewerbungen in aktiven Statuses
    (`beworben`, `interview`, `zweitgespraech`, `eingangsbestaetigung`,
    `offen`, `in_vorbereitung`). Prueft das Datum des letzten Timeline-
    Events.

    - **>=7d ohne Update**: setzt `stale_app_lastnotified_at` (ISO) als
      Setting `stale_app_lastnotified:{app_id}`. Wird vom Frontend
      bzw. `bewerbung_details:nächste_aktionen` aufgegriffen.
    - **>=14d ohne Update**: zusaetzlich Elwosa-Linie
      `auto_followup_overdue` triggern (mit Anzahl der ueberfaelligen).

    Idempotent: Setting trackt das letzte Bescheid-Datum, sodass wir den
    User nicht jeden Tag fragen. Re-Trigger erst nach weiteren 5 Tagen.

    Pure DB-Operation — kein LLM-Call, laeuft immer (auch ohne Ollama).
    """
    from datetime import datetime, timedelta, timezone
    pid = _db.get_active_profile_id()
    conn = _db.connect()
    AKTIVE_STATUSES = (
        "offen", "in_vorbereitung", "beworben",
        "eingangsbestaetigung", "interview", "zweitgespraech",
    )
    TERMINAL_STATUSES = (
        "abgelehnt", "zurueckgezogen", "abgelaufen",
        "angenommen", "interview_abgeschlossen", "arbeitgeber_ausgefallen",
    )
    # Aktive Bewerbungen + ihre letzten Events holen.
    try:
        rows = conn.execute(
            "SELECT a.id, a.title, a.company, a.status, "
            "       (SELECT MAX(event_date) "
            "        FROM application_events e "
            "        WHERE e.application_id = a.id) AS last_event_date "
            "FROM applications a "
            "WHERE (a.profile_id=? OR a.profile_id IS NULL) "
            "AND a.status IN " + str(AKTIVE_STATUSES),
            (pid,)
        ).fetchall()
    except Exception as exc:
        return {"skipped": True, "reason": str(exc)[:200], "stale_7d": 0}

    now_dt = datetime.now(timezone.utc)
    stale_7d = []
    stale_14d = []
    fresh_reset = 0
    re_notify_window = timedelta(days=5)

    for r in rows:
        last_str = r["last_event_date"] or ""
        if not last_str:
            continue
        # Datum robust parsen — events haben mal ISO mit, mal ohne Timezone
        last_dt = None
        for fmt_try in (
            lambda s: datetime.fromisoformat(s.replace("Z", "+00:00")),
            lambda s: datetime.fromisoformat(s),
        ):
            try:
                last_dt = fmt_try(last_str)
                if last_dt.tzinfo is None:
                    last_dt = last_dt.replace(tzinfo=timezone.utc)
                break
            except (ValueError, TypeError):
                continue
        if last_dt is None:
            continue
        age = now_dt - last_dt
        app_id = r["id"]

        # Bereits notified? Erst nach `re_notify_window` erneut.
        last_notified_iso = _db.get_setting(
            f"stale_app_lastnotified:{app_id}", ""
        ) or ""
        last_notified_dt = None
        if last_notified_iso:
            try:
                last_notified_dt = datetime.fromisoformat(last_notified_iso)
            except (ValueError, TypeError):
                last_notified_dt = None

        # Wenn die Bewerbung wieder frisch ist (neueres Event als letzte
        # Notification): Counter loeschen
        if last_notified_dt and last_dt > last_notified_dt:
            try:
                _db.set_setting(f"stale_app_lastnotified:{app_id}", "")
                fresh_reset += 1
            except Exception:
                pass
            continue

        # Re-Notify-Window noch nicht abgelaufen → skip
        if last_notified_dt and (now_dt - last_notified_dt) < re_notify_window:
            continue

        if age >= timedelta(days=14):
            stale_14d.append({
                "id": app_id,
                "title": (r["title"] or "")[:80],
                "company": (r["company"] or "")[:60],
                "status": r["status"],
                "tage_seit_letztem_event": age.days,
            })
            try:
                _db.set_setting(
                    f"stale_app_lastnotified:{app_id}", now_dt.isoformat()
                )
            except Exception:
                pass
        elif age >= timedelta(days=7):
            stale_7d.append({
                "id": app_id,
                "title": (r["title"] or "")[:80],
                "company": (r["company"] or "")[:60],
                "status": r["status"],
                "tage_seit_letztem_event": age.days,
            })
            try:
                _db.set_setting(
                    f"stale_app_lastnotified:{app_id}", now_dt.isoformat()
                )
            except Exception:
                pass

    if stale_14d:
        _elwosa_speak_safe("auto_followup_overdue", ctx={
            "count": len(stale_14d),
            "first_company": stale_14d[0]["company"] if stale_14d else "",
            "first_days": stale_14d[0]["tage_seit_letztem_event"] if stale_14d else 0,
            "ref": stale_14d[0]["id"] if len(stale_14d) == 1 else "",  # #1443: eine Bewerbung = direkt dorthin
        })

    return {
        "ran_at": now_iso,
        "checked": len(rows),
        "stale_7d": len(stale_7d),
        "stale_14d": len(stale_14d),
        "fresh_reset": fresh_reset,
        "stale_7d_details": stale_7d[:5],
        "stale_14d_details": stale_14d[:5],
    }


def _elwosa_speak_safe(trigger_kind: str, ctx: dict = None,
                        cluster: str = None) -> None:
    """Hilfs-Funktion: ruft elwosa.speak() ohne dass Fehler den Aufrufer
    stoeren. Wird von allen Aktions-Hooks genutzt — Elwosa-Probleme duerfen
    nie die eigentliche Aktion blockieren.
    """
    try:
        from .services import elwosa as _elwosa
        _elwosa.speak(_db, trigger_kind, ctx=ctx or {}, cluster=cluster)
    except Exception:
        pass


def _elwosa_arbeit_beginnt(art: str, count: int) -> None:
    """#1443: "Ich mache gerade ..." - stoert die Arbeit nie."""
    try:
        from .services import elwosa as _elwosa
        _elwosa.arbeit_beginnt(_db, art, count)
    except Exception:
        pass


def _run_auto_classify_emails(now_iso: str, max_emails: int = 30) -> dict:
    """Klassifiziert eingehende Mails ohne `detected_status` via lokale AI.

    v1.7.0-beta.25: Greift nur wenn lokale AI aktiv + Modell installiert ist.
    Sonst skipped — Claude-Pending wuerde Tokens kosten ohne User-Trigger.

    Pro Mail: classify_email-Task → Kategorie wird in `detected_status`
    geschrieben. Idempotent: bewertet keine Mail erneut die schon einen
    `detected_status` hat.
    """
    from .services.llm_service import get_llm_service, TaskKind, Backend
    svc = get_llm_service(_db)
    s = svc.get_status()
    if not s.ollama_available or s.user_state != "active" or not s.available_models:
        return {
            "skipped": True,
            "reason": "Lokale AI nicht aktiv (off/paused oder Ollama down)",
            "classified": 0,
        }
    pid = _db.get_active_profile_id()
    conn = _db.connect()
    try:
        rows = conn.execute(
            "SELECT id, subject, sender, body_text "
            "FROM application_emails "
            "WHERE direction='eingang' "
            "AND (detected_status IS NULL OR detected_status='') "
            "AND (profile_id=? OR profile_id IS NULL) "
            "ORDER BY created_at DESC LIMIT ?",
            (pid, max_emails)
        ).fetchall()
    except Exception as exc:
        return {"skipped": True, "reason": str(exc)[:200], "classified": 0}

    classified = 0
    errors = 0
    if rows:
        _elwosa_arbeit_beginnt("mails", len(rows))  # #1443
    for r in rows:
        try:
            result = svc.run(TaskKind.CLASSIFY_EMAIL, {
                "sender": r["sender"] or "",
                "subject": r["subject"] or "",
                "body": (r["body_text"] or "")[:2000],
            })
            if result.success and result.payload:
                category = result.payload.get("category")
                confidence = result.payload.get("confidence", 0.5)
                if category:
                    conn.execute(
                        "UPDATE application_emails "
                        "SET detected_status=?, detected_status_confidence=? "
                        "WHERE id=?",
                        (category, confidence, r["id"])
                    )
                    classified += 1
        except Exception:
            errors += 1
    conn.commit()
    # v1.7.0-beta.40 (#609): Elwosa-Hook
    if classified > 0:
        _elwosa_speak_safe("mail_classify", ctx={"count": classified})
    return {
        "skipped": False,
        "checked": len(rows),
        "classified": classified,
        "errors": errors,
    }


def _run_auto_classify_documents(now_iso: str, max_docs: int = 30) -> dict:
    """Klassifiziert Dokumente mit `doc_type='sonstiges'` via lokale AI.

    v1.7.0-beta.25: greift nur wenn lokale AI aktiv ist. Dokumente die
    schon eine spezifischere Klasse haben (lebenslauf, anschreiben, ...)
    werden nicht angetastet. Idempotent.
    """
    from .services.llm_service import get_llm_service, TaskKind
    svc = get_llm_service(_db)
    s = svc.get_status()
    if not s.ollama_available or s.user_state != "active" or not s.available_models:
        return {
            "skipped": True,
            "reason": "Lokale AI nicht aktiv",
            "classified": 0,
        }
    pid = _db.get_active_profile_id()
    conn = _db.connect()
    try:
        rows = conn.execute(
            "SELECT id, filename, extracted_text "
            "FROM documents "
            "WHERE doc_type='sonstiges' "
            "AND extracted_text IS NOT NULL AND LENGTH(extracted_text) > 50 "
            "AND (profile_id=? OR profile_id IS NULL) "
            "ORDER BY created_at DESC LIMIT ?",
            (pid, max_docs)
        ).fetchall()
    except Exception as exc:
        return {"skipped": True, "reason": str(exc)[:200], "classified": 0}

    classified = 0
    errors = 0
    if rows:
        _elwosa_arbeit_beginnt("dokumente_einordnen", len(rows))  # #1443
    for r in rows:
        try:
            result = svc.run(TaskKind.CLASSIFY_DOCUMENT, {
                "filename": r["filename"] or "",
                "text": (r["extracted_text"] or "")[:3000],
            })
            if result.success and result.payload:
                category = result.payload.get("category")
                # Nur ueberschreiben wenn LLM was Spezifisches sagt
                if category and category != "sonstiges":
                    conn.execute(
                        "UPDATE documents SET doc_type=? WHERE id=?",
                        (category, r["id"])
                    )
                    classified += 1
        except Exception:
            errors += 1
    conn.commit()
    # v1.7.0-beta.40 (#609): Elwosa-Hook
    if classified > 0:
        _elwosa_speak_safe("dokumente_eingeordnet", ctx={"count": classified})  # #1443: vorher "Mails"
    return {
        "skipped": False,
        "checked": len(rows),
        "classified": classified,
        "errors": errors,
    }


def _run_auto_deep_analysis(now_iso: str, max_docs: int = 3) -> dict:
    """E12 (#651, beta.76; E15 #658, beta.78): Auto-Tiefenanalyse fuer basis_analysiert-Docs.

    Lokale-AI-Schritt der bis zu `max_docs` Dokumente pro Lauf aus dem
    `extraction_status='basis_analysiert'`-Bucket nimmt und tiefer
    verarbeitet:

    1. `CLASSIFY_DOCUMENT`-Call holt ggf. spezifischere `doc_type`.
    2. `extraction_status` wird auf `angewendet` gesetzt — das Doku
       gilt damit als endgueltig verarbeitet und verschwindet aus
       `analyse_plan_erstellen()`/`dokumente_batch_analysieren()`.
       (beta.78 #658: vorher wurde hier `analysiert` gesetzt; das war
       semantisch ein Halbschritt und liess Korrespondenz-Docs im
       Plan haengen, weil `extraktion_anwenden()` mangels Profildaten
       nie aufgerufen wurde.)
    3. Backoff: nach 3 Fehlversuchen pro Doc wird es fuer 7d skippt
       (Setting `deep_analysis_fail:{doc_id}` zaehlt Fehler).

    Voraussetzung: Lokale AI aktiv (Ollama, user_state='active').
    Sonst Skip mit klarer Meldung — keine Claude-Tokens verbrennen
    fuer Hintergrund-Tasks.

    Bewusst niedriger Default (3/Lauf) weil Ollama-Latenz pro Call
    ~5-15s. Bei der Auto-Engine-Frequenz von ~5min ergibt das pro
    Stunde ~36 Docs — mehr als jeder echte User in einer Woche
    produziert.
    """
    from .services.llm_service import get_llm_service, TaskKind
    svc = get_llm_service(_db)
    s = svc.get_status()
    if not s.ollama_available or s.user_state != "active" or not s.available_models:
        return {
            "skipped": True,
            "reason": "Lokale AI nicht aktiv",
            "processed": 0,
        }
    pid = _db.get_active_profile_id()
    conn = _db.connect()
    try:
        # Overshoot — manche werden via Backoff geskippt
        rows = conn.execute(
            "SELECT id, filename, doc_type, extracted_text "
            "FROM documents "
            "WHERE extraction_status = 'basis_analysiert' "
            "AND extracted_text IS NOT NULL AND LENGTH(extracted_text) >= 200 "
            "AND (profile_id=? OR profile_id IS NULL) "
            "ORDER BY created_at DESC LIMIT ?",
            (pid, max_docs * 3)
        ).fetchall()
    except Exception as exc:
        return {"skipped": True, "reason": str(exc)[:200], "processed": 0}

    processed = 0
    classified_anders = 0
    failures = 0
    skipped_backoff = 0
    if rows:
        _elwosa_arbeit_beginnt("dokumente", min(len(rows), max_docs))  # #1443
    for r in rows:
        if processed >= max_docs:
            break
        doc_id = r["id"]
        # Backoff-Check: bei 3+ Fehlern in <7d nicht erneut versuchen
        fail_count = 0
        try:
            fail_count = int(_db.get_setting(f"deep_analysis_fail:{doc_id}", "0") or "0")
        except Exception:
            pass
        if fail_count >= 3:
            skipped_backoff += 1
            continue
        try:
            result = svc.run(TaskKind.CLASSIFY_DOCUMENT, {
                "filename": r["filename"] or "",
                "text": (r["extracted_text"] or "")[:3000],
            })
        except Exception:
            try:
                _db.set_setting(f"deep_analysis_fail:{doc_id}", str(fail_count + 1))
            except Exception:
                pass
            failures += 1
            continue

        new_category: str | None = None
        if result.success and result.payload:
            cat = result.payload.get("category")
            if cat and cat != "sonstiges" and cat != r["doc_type"]:
                new_category = cat

        try:
            if new_category:
                # beta.78 (#658): direkt auf `angewendet` heben, nicht auf
                # `analysiert`. LLM hat das Doku gesehen und neu klassifiziert
                # — fuer Korrespondenz ist das der finale Schritt, und fuer
                # Profil-Docs uebernimmt extraktion_anwenden() das Setzen
                # ohnehin nochmal (idempotent).
                conn.execute(
                    "UPDATE documents SET doc_type=?, extraction_status='angewendet', last_extraction_at=? "
                    "WHERE id=?",
                    (new_category, now_iso, doc_id)
                )
                classified_anders += 1
            else:
                # Auch ohne neue Klasse: das Doku ist jetzt tiefenanalysiert
                # (LLM hat es gesehen, keine bessere Klasse gefunden) — auf
                # `angewendet` heben statt `analysiert` (#658).
                conn.execute(
                    "UPDATE documents SET extraction_status='angewendet', last_extraction_at=? WHERE id=?",
                    (now_iso, doc_id)
                )
            processed += 1
            # Backoff-Counter zuruecksetzen (nur bei Erfolg)
            try:
                _db.set_setting(f"deep_analysis_fail:{doc_id}", "0")
            except Exception:
                pass
        except Exception:
            try:
                _db.set_setting(f"deep_analysis_fail:{doc_id}", str(fail_count + 1))
            except Exception:
                pass
            failures += 1

    conn.commit()

    if processed > 0:
        _elwosa_speak_safe("auto_deep_analysis", ctx={
            "count": processed,
            "umklassifiziert": classified_anders,
        })

    return {
        "skipped": False,
        "ran_at": now_iso,
        "candidates_total": len(rows),
        "processed": processed,
        "classified_anders": classified_anders,
        "failures": failures,
        "skipped_backoff": skipped_backoff,
    }


def _run_analyze_user_patterns(now_iso: str, days: int = 30,
                                min_events: int = 50) -> dict:
    """v1.7.0-beta.28 (#594 Stufe 3): laesst die lokale LLM die letzten N Tage
    Activity-Aggregat analysieren und max 3 Insights ableiten.

    Greift nur wenn:
    - learning_enabled (User-Setting an)
    - Mindestens `min_events` events vorhanden (sonst Mustererkennung sinnlos)
    - Lokale AI aktiv + Modell installiert (sonst keine Kosten verursachen)

    Veraltete Insights (andere Version, > 30 Tage nicht mehr beobachtet)
    werden VORHER deaktiviert — beim Update wird also automatisch
    revalidiert (User-Vorgabe Stufe 5).
    """
    from .services.llm_service import get_llm_service, TaskKind
    from . import __version__ as _APP_VERSION

    if not _db.is_learning_enabled():
        return {"skipped": True, "reason": "learning_enabled=False",
                "insights": 0}

    # Update-Reset-Mechanik (User-Vorgabe): bei neuer Version Insights
    # erneut validieren. Alte Insights, die nicht mehr beobachtet werden,
    # werden hier weggeraeumt.
    try:
        deactivated = _db.deactivate_outdated_insights(_APP_VERSION)
    except Exception:
        deactivated = 0

    aggregate = _aggregate_user_activity(days)
    if aggregate.get("total_events", 0) < min_events:
        return {
            "skipped": True,
            "reason": (
                f"Nur {aggregate.get('total_events', 0)} Events in letzten "
                f"{days} Tagen — Mindestschwelle {min_events} für "
                "Mustererkennung nicht erreicht."
            ),
            "insights": 0,
            "deactivated_outdated": deactivated,
        }

    svc = get_llm_service(_db)
    s = svc.get_status()
    if not s.ollama_available or s.user_state != "active" or not s.available_models:
        return {
            "skipped": True,
            "reason": "Lokale AI nicht aktiv (off/paused oder Ollama down)",
            "insights": 0,
            "deactivated_outdated": deactivated,
        }

    try:
        result = svc.run(TaskKind.ANALYZE_USER_PATTERNS, {
            "aggregate": aggregate,
        })
    except Exception as exc:
        return {
            "skipped": True,
            "reason": f"LLM-Aufruf fehlgeschlagen: {str(exc)[:200]}",
            "insights": 0,
            "deactivated_outdated": deactivated,
        }

    if not result.success or not result.payload:
        return {
            "skipped": True,
            "reason": result.error or "LLM-Antwort leer",
            "insights": 0,
            "deactivated_outdated": deactivated,
        }

    insights = result.payload.get("insights") or []
    persisted = 0
    for idx, ins in enumerate(insights):
        try:
            # Score: erstes Insight am wichtigsten, abnehmend
            score = round(1.0 - (idx * 0.2), 2)
            _db.upsert_learning_insight({
                "kind": ins.get("kind", "unknown"),
                "title": ins.get("title", "")[:120],
                "scope": ins.get("scope") or "global",
                "details": {
                    "recommendation": ins.get("recommendation", ""),
                    "source": "llm_pattern_analysis",
                    "window_days": days,
                },
                "score": score,
                "app_version": _APP_VERSION,
            })
            persisted += 1
        except Exception:
            pass

    return {
        "skipped": False,
        "insights": persisted,
        "deactivated_outdated": deactivated,
        "window_days": days,
        "events_analysed": aggregate.get("total_events", 0),
    }


def _run_extract_contacts(now_iso: str, max_items: int = 20) -> dict:
    """v1.7.0-beta.39 (#606): scannt neue Bewerbungen + Mails seit dem
    letzten Lauf nach Personen-Kontakten und legt sie als pending an.

    Greift nur wenn:
    - Lokale AI aktiv + Modell installiert
    - Mindestens 1 Bewerbung/Mail mit Inhalt vorhanden

    Hooks bei manuellem `bewerbung_erstellen` triggern dasselbe Tool
    (siehe tools/bewerbungen.py).
    """
    from .services.llm_service import get_llm_service, TaskKind
    svc = get_llm_service(_db)
    s = svc.get_status()
    if not s.ollama_available or s.user_state != "active" or not s.available_models:
        return {
            "skipped": True,
            "reason": "Lokale AI nicht aktiv",
            "extracted": 0,
        }

    pid = _db.get_active_profile_id()
    conn = _db.connect()

    # Bekannte Kategorien-Slugs holen
    bekannte = [c["slug"] for c in _db.list_contact_categories()]

    # Neue Bewerbungen ohne extracted_from-Marker
    new_apps = conn.execute(
        "SELECT a.id, a.title, a.company, a.notes, a.description_snapshot, "
        "a.ansprechpartner, a.kontakt_email "
        "FROM applications a "
        "WHERE (a.profile_id=? OR a.profile_id IS NULL) "
        "AND a.created_at >= datetime('now', '-7 days') "
        "AND NOT EXISTS ("
        "  SELECT 1 FROM contacts c "
        "  WHERE c.extracted_from = 'application:' || a.id"
        ") "
        "ORDER BY a.created_at DESC LIMIT ?",
        (pid, max_items)
    ).fetchall()

    extracted = 0
    skipped = 0
    for app_row in new_apps:
        text_parts = [
            app_row["company"] or "",
            app_row["ansprechpartner"] or "",
            app_row["kontakt_email"] or "",
            (app_row["description_snapshot"] or "")[:1500],
            (app_row["notes"] or "")[:1500],
        ]
        text = "\n".join([p for p in text_parts if p])
        if not text.strip():
            skipped += 1
            continue
        try:
            result = svc.run(TaskKind.EXTRACT_CONTACTS, {
                "text": text,
                "context_company": app_row["company"] or "",
                "bekannte_kategorien": bekannte,
            })
        except Exception:
            skipped += 1
            continue
        if not result.success or not result.payload:
            skipped += 1
            continue
        for c in result.payload.get("contacts") or []:
            if c.get("confidence", 0) < 0.5:
                continue  # zu unsicher, ueberspringen
            # v1.7.67 (#1011): ueber das Nadeloehr. Hier haeuften sich
            # sonst Dubletten — wer die Extraktion zweimal laufen
            # laesst, bekam jeden Kontakt zweimal.
            from .services import kontakt_pflicht as _kp
            _befund = _kp.sicherstellen(
                _db, name=c.get("name", ""), email=c.get("email", ""),
                firma=app_row["company"] or "",
                tags=[c.get("kategorie", "sonstiges")],
                zusatz={"position": c.get("rolle", ""), "is_pending": 1,
                        "extracted_from": f"application:{app_row['id']}"})
            if _befund.get("status") == "angelegt":
                extracted += 1

    # v1.7.0-beta.40 (#609): Elwosa-Hook. #1443: eigener Anlass - bis 1.9 stand hier "auto_dismiss_ran", und
    # erkannte Kontakte erschienen als "Auto-Aussortierung: N Stellen geprueft".
    if extracted > 0:
        _elwosa_speak_safe("kontakte_erkannt", ctx={"count": extracted})
    return {
        "skipped": False,
        "checked": len(new_apps),
        "extracted": extracted,
        "errors": skipped,
    }


def _run_elwosa_speak(now_iso: str) -> dict:
    """v1.7.0-beta.37 (#599): Elwosa-Trigger-Engine als Auto-Engine-Step.

    Pruefte alle Trigger-Klassen die zu *neuen* Daten passen seit dem
    letzten Auto-Engine-Lauf:
    - Welt-Trigger (Tageszeit, Wochentag)
    - Idle-Trigger wenn lange Stille
    - Profile-spezifische Linien

    Hard-Trigger (mail_received, auto_dismiss_ran, status_change) werden
    NICHT hier gefeuert — die kommen direkt aus den jeweiligen
    Aktionen (z.B. _run_auto_classify_emails ruft elwosa.speak nach jeder
    klassifizierten Mail).

    Greift nur wenn:
    - elwosa_enabled (User-Setting)
    - lokale AI nicht 'off'
    - kein Cooldown / Limit erreicht
    """
    try:
        from .services import elwosa, profile_classifier
    except Exception:
        return {"skipped": True, "reason": "elwosa-module nicht verfuegbar"}

    settings = _db.get_elwosa_settings()
    if not settings.get("enabled"):
        return {"skipped": True, "reason": "elwosa_enabled=False"}

    # Cluster ableiten
    profile = _db.get_profile()
    detection = profile_classifier.detect_profile_type(
        profile, profile_classifier.suchbegriffe_aus(_db))
    cluster = detection.get("type", "mixed")

    posted = []

    # 0. v1.7.12 (#823, F37): Inhaltskanaele ZUERST — Betriebslage und
    # Changelog haben Vorrang vor Wetter und Uhrzeit. Vier Tage Sommerloch-
    # Kommentare, waehrend eine Zweitgespraechs-Einladung einging, war
    # genau die falsche Reihenfolge.
    try:
        from .services.elwosa_provider import alle_kandidaten
        for cand in alle_kandidaten(_db):
            msg_id = elwosa.post_candidate(_db, cand)
            if msg_id:
                posted.append({"trigger": cand.trigger_kind, "id": msg_id})
                break  # ein Kanal-Post pro Tick reicht
    except Exception:
        pass

    # 1. Welt-Trigger
    world_trigger = elwosa.detect_world_trigger()
    if world_trigger:
        msg_id = elwosa.speak(_db, world_trigger, ctx={
            "count": _count_new_jobs_today(),
            "days": _days_since_last_application(),
        }, cluster=cluster)
        if msg_id:
            posted.append({"trigger": world_trigger, "id": msg_id})

    # 2. Idle-Trigger (wenn lange keine Nachricht)
    last_at = _db.get_last_elwosa_message_at()
    is_long_idle = False
    if last_at:
        try:
            from datetime import datetime, timedelta
            alter = _uhr.alter(last_at)  # #1399
            if alter is not None and alter > timedelta(hours=4):
                is_long_idle = True
        except Exception:
            pass
    else:
        is_long_idle = True

    if is_long_idle:
        msg_id = elwosa.speak(_db, "idle", ctx={
            "count": _count_pending_applications(),
            "days": _days_since_last_application(),
        }, cluster=cluster)
        if msg_id:
            posted.append({"trigger": "idle", "id": msg_id})

    # 3. v1.7.0-beta.88 (#669): Tageslebenszeichen-Garantie. Wenn nach den
    # Welt-/Idle-Checks HEUTE immer noch nichts gepostet wurde, sorgt das
    # KI-freie Sicherheitsnetz fuer mindestens eine Linie (z.B. die Morgen-
    # Linie, auch wenn die Engine erst nachmittags tickt).
    if not posted:
        try:
            msg_id = elwosa.ensure_daily_lifesign(_db, cluster=cluster)
            if msg_id:
                posted.append({"trigger": "daily_lifesign", "id": msg_id})
        except Exception as exc:
            logger.debug("ensure_daily_lifesign fehlgeschlagen: %s", exc)

    return {"posted_count": len(posted), "posted": posted}


def _count_new_jobs_today() -> int:
    """Hilfs-Funktion fuer Elwosa-Variablen."""
    try:
        from datetime import datetime
        today = datetime.now().date().isoformat()
        pid = _db.get_active_profile_id()
        conn = _db.connect()
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM jobs WHERE date(found_at) = date(?) "
            "AND (profile_id=? OR profile_id IS NULL)",
            (today, pid)
        ).fetchone()
        return row["n"] if row else 0
    except Exception:
        return 0


def _days_since_last_application() -> int:
    try:
        from datetime import datetime
        pid = _db.get_active_profile_id()
        conn = _db.connect()
        row = conn.execute(
            "SELECT MAX(applied_at) AS last FROM applications "
            "WHERE (profile_id=? OR profile_id IS NULL)",
            (pid,)
        ).fetchone()
        if not row or not row["last"]:
            return 0
        last = datetime.fromisoformat(row["last"])
        return (datetime.now() - last).days
    except Exception:
        return 0


def _count_pending_applications() -> int:
    try:
        pid = _db.get_active_profile_id()
        conn = _db.connect()
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM applications "
            "WHERE status='beworben' "
            "AND (profile_id=? OR profile_id IS NULL)",
            (pid,)
        ).fetchone()
        return row["n"] if row else 0
    except Exception:
        return 0


def _run_scraper_probe(now_iso: str) -> dict:
    """v1.7.0-beta.33 (#590-C.1): pruefe ob ausgeschalterte Scraper
    fuer einen Probe-Run faellig sind. Markiert sie als 'due' — der
    User triggert den Probe-Run dann selbst (oder die naechste
    automatische Suche faehrt sie als kandidaten an).

    Wir schalten Scraper hier NICHT automatisch wieder an — der User
    soll das Deaktivieren / Reaktivieren bewusst sehen. Stattdessen
    listen wir die faelligen Scraper im Health-Score-Tab.
    """
    try:
        due = _db.get_scrapers_due_for_probe()
    except Exception:
        due = []
    return {
        "due_count": len(due),
        "due": [
            {
                "name": d.get("scraper_name"),
                "reactivate_at": d.get("reactivate_at"),
                "attempt": d.get("reactivate_attempt"),
            }
            for d in due
        ],
    }


# #1139: Knopf und Planer teilen EINE Sperre - zwei Runden gleichzeitig wuerden dieselben Stellen doppelt abrufen.
_auto_actions_sperre = threading.Lock()


def run_auto_actions(ausloeser: str = "knopf") -> dict:
    """Die Aufraeum-Runde, ein Weg fuer den Knopf (synchron) und den Planer (im Hintergrund-Thread).

    `ausloeser`: "knopf" (Einstellungen), "automatik" (Planer, einmal am Tag) oder "claude". Nur der automatische
    Lauf fragt den Schalter "von selbst abschliessen"; wer den Knopf drueckt, will es. Laeuft schon eine Runde,
    kommt `{"status": "laeuft_bereits"}` zurueck.
    """
    from datetime import datetime
    if not _auto_actions_sperre.acquire(blocking=False):
        return {"status": "laeuft_bereits"}
    try:
        now = _uhr.jetzt()  # #1399: UTC mit Zone; die Schritte rechnen ueber uhr
        # #708: Engine-Steps schreiben viel — ein abgebrochener Step darf keine
        # offene Transaktion (= dauerhaften Write-Lock fuer den MCP-Server-
        # Writer) hinterlassen. Netz am Ende des Zyklus, siehe finally.
        try:
            return _run_auto_actions_inner(now, ausloeser=ausloeser)
        finally:
            try:
                _db.rollback_if_stale(context="Auto-Engine-Zyklus")
            except Exception:
                pass
    finally:
        _auto_actions_sperre.release()


@app.post("/api/auto-actions/run")
def api_run_auto_actions():
    """Der Knopf "Jetzt pruefen": die Aufraeum-Runde, sofort und synchron.

    Seit 1.8.0 laeuft dieselbe Runde auch einmal am Tag von selbst (`automatik_scheduler`, #1139). Idempotent:
    mehrfacher Aufruf am selben Tag erzeugt keine Duplikate.
    """
    return run_auto_actions("knopf")


def _run_snapshot_backfill(now_iso: str, max_jobs: int = 500) -> dict:
    """v1.8.0-beta.2 (#688 B24): Volltext-Snapshot-Nachhol-Trigger.

    Fuellt fuer Bestands-Stellen den unveraenderlichen
    `description_snapshot` (C23/#687) aus der vorhandenen Beschreibung —
    deterministisch, DB-only, kein HTTP. Der HTTP-Refetch fuer Stellen
    OHNE Beschreibung laeuft separat im bestehenden #622-Step
    (_run_auto_refetch_descriptions); sobald der eine Beschreibung
    liefert, greift dieser Step im naechsten Zyklus.

    Flag: Setting `auto_snapshot_backfill` (Default an; '0' deaktiviert).
    """
    if str(_db.get_setting("auto_snapshot_backfill", "1")) in ("0", "false", "False"):
        return {"status": "deaktiviert"}
    conn = _db.connect()
    try:
        cur = conn.execute(
            "UPDATE jobs SET description_snapshot=description, "
            "snapshot_at=?, snapshot_source='nachhol' "
            "WHERE hash IN (SELECT hash FROM jobs "
            "  WHERE (description_snapshot IS NULL OR description_snapshot='') "
            "  AND description IS NOT NULL AND LENGTH(TRIM(description)) >= 50 "
            "  LIMIT ?)",
            (now_iso, max_jobs),
        )
        conn.commit()
        nachgezogen = cur.rowcount
        offen = conn.execute(
            "SELECT COUNT(*) AS n FROM jobs "
            "WHERE (description_snapshot IS NULL OR description_snapshot='') "
            "AND description IS NOT NULL AND LENGTH(TRIM(description)) >= 50"
        ).fetchone()["n"]
        if nachgezogen:
            logger.info("Snapshot-Backfill (#688): %d nachgezogen, %d offen",
                        nachgezogen, offen)
        return {"status": "ok", "nachgezogen": nachgezogen, "offen": offen}
    except Exception as exc:  # noqa: BLE001
        logger.warning("Snapshot-Backfill fehlgeschlagen: %s", exc)
        return {"status": "fehler", "fehler": str(exc)[:150]}


def _run_auto_actions_inner(now: str, ausloeser: str = "knopf") -> dict:
    # v1.7.17 (#915): jeder Step meldet sich im DB-freien
    # Hintergrund-Register an. Laeuft ein schreibendes Tool in sein
    # Wall-Clock-Budget, kann das Timeout-Ergebnis benennen, welcher
    # Auto-Engine-Step gerade arbeitet — der wahrscheinlichste
    # Sperrhalter. Vorher war die Telemetrie genau dann blind, wenn man
    # sie brauchte.
    from .services.hintergrund_status import laufender_task

    def _step(name, fn):
        with laufender_task(f"auto_engine:{name}"):
            return fn(now)

    from .services import aufraeum_runde
    # #1139: Das Abschliessen aendert den Status einer Bewerbung. Der automatische Lauf tut es nur mit dem Schalter
    # (Vorgabe aus); der Knopf immer.
    if aufraeum_runde.schliesst_ab(_db, ausloeser):
        expire_result = _step("expire", _run_auto_expire)
    else:
        expire_result = {"expired_count": 0, "expired": [], "uebersprungen": "schalter_aus"}
    # Der automatische Lauf darf mehr holen als der Knopf (er laeuft im Hintergrund, einmal am Tag).
    gross = ausloeser == "automatik"
    # v1.7.23 (#945): ZUERST aufraeumen, dann nachlegen. Andersherum
    # wuerde der Reconciler eine Nachfassung anlegen, die der
    # Aufraeumer im selben Lauf wieder schliesst.
    fu_ueberholt = _step("followup_ueberholt", _run_followup_ueberholt)
    fu_result = _step("followup_reconciler", _run_auto_followup_reconciler)
    # v1.7.0-beta.25: Mail- + Doku-Auto-Klassifikation. Lokale AI sortiert
    # neue Mails + Dokumente von selbst ein wenn aktiv.
    mail_result = _step("mail_classify", _run_auto_classify_emails)
    doc_result = _step("document_classify", _run_auto_classify_documents)
    # v1.7.0-beta.76 (#651 E12): Tiefenanalyse fuer basis_analysiert-Docs
    deep_analysis_result = _step("deep_analysis", _run_auto_deep_analysis)
    # v1.7.0-beta.28 (#594 Stufe 3): LLM-Pattern-Analyse als 5. Schritt.
    # Greift nur wenn lokale AI aktiv und genug events vorhanden sind.
    patterns_result = _step("pattern_analysis", _run_analyze_user_patterns)
    # v1.7.0-beta.33 (#590-C.1): Probe-Run-Faelligkeit pruefen
    probe_result = _step("scraper_probe", _run_scraper_probe)
    # v1.7.0-beta.39 (#606): Auto-Extract Contacts
    contacts_result = _step("extract_contacts", _run_extract_contacts)
    # v1.7.0-beta.44 (#622): Auto-Nachladung fehlender Beschreibungen
    refetch_result = _step("auto_refetch_descriptions",
                           lambda n: _run_auto_refetch_descriptions(n, max_jobs=16 if gross else 8))
    # v1.8.0-beta.2 (#688 B24): Snapshot-Backfill fuer den Bestand
    snapshot_result = _step("snapshot_backfill", _run_snapshot_backfill)
    # v1.7.0-beta.73 (#645): Auto-Aging — 404/expired-URLs aussortieren
    url_aging_result = _step("url_aging_check",
                             lambda n: _run_url_aging_check(n, max_jobs=25 if gross else 10))
    # v1.7.0-beta.76 (#650 D15): Nachfass-Trigger bei staleness
    stale_apps_result = _step("stale_applications",
                              _run_check_stale_applications)
    # v1.7.0-beta.37 (#599): Elwosa-Trigger-Engine
    elwosa_result = _step("elwosa", _run_elwosa_speak)
    # v1.7.12 (#768, A27): WAL-Hygiene je Zyklus. PASSIVE blockiert nie;
    # ohne diesen Anstoss wuchs die WAL bei parallel laufendem Zweit-
    # prozess unbegrenzt (belegt: 3,9 MB / 29 h Rueckstand am 23.07.).
    try:
        wal_result = _db.wal_checkpoint(truncate=False)
        if wal_result.get("blockiert"):
            logger.warning(
                "WAL-Checkpoint blockiert — ein zweiter Prozess haelt die "
                "DB offen (WAL aktuell %d Bytes). Siehe #768.",
                _db.wal_groesse_bytes())
    except Exception:
        wal_result = {"fehler": "checkpoint fehlgeschlagen"}
    _db.set_setting(aufraeum_runde.LETZTER_LAUF, now)
    _db.set_setting(aufraeum_runde.LETZTER_AUSLOESER, ausloeser)
    # Der Planer rechnet das naechste Mal ab dem letzten Lauf - gleich, wer ihn ausgeloest hat.
    try:
        _db.mark_automatik_run("aufraeumen", now)
    except Exception:  # noqa: BLE001
        pass
    return {
        "ran_at": now,
        "ausloeser": ausloeser,
        "expire": expire_result,
        "followup_ueberholt": fu_ueberholt,
        "followup_reconciler": fu_result,
        "mail_classify": mail_result,
        "document_classify": doc_result,
        "deep_analysis": deep_analysis_result,
        "pattern_analysis": patterns_result,
        "scraper_probe": probe_result,
        "extract_contacts": contacts_result,
        "auto_refetch_descriptions": refetch_result,
        "snapshot_backfill": snapshot_result,
        "url_aging_check": url_aging_result,
        "stale_applications": stale_apps_result,
        "elwosa": elwosa_result,
    }


# === v1.7.0-beta.37 (#599): Elwosa API ============================

@app.get("/api/elwosa/messages")
def api_elwosa_messages(limit: int = 20, since: str = ""):
    msgs = _db.get_elwosa_messages(
        limit=max(1, min(int(limit or 20), 100)),
        since_iso=since or None,
    )
    return {"messages": msgs, "count": len(msgs)}


@app.post("/api/elwosa/messages/mark-read")
async def api_elwosa_mark_read():
    n = _db.mark_elwosa_messages_read()
    return {"status": "ok", "marked": n}


@app.delete("/api/elwosa/messages/{message_id}")
async def api_elwosa_dismiss(message_id: int):
    # v1.7.12 (#823, F37): geteilter Dismiss-Zustand — wer eine
    # Feature-Tipp-Linie im Stream abweist, weist damit den zugrunde
    # liegenden Onboarding-Hint mit ab (und umgekehrt filtert
    # list_active_hints laengst). Wer die Karte wegklickt, darf den
    # Hinweis nicht eine Stunde spaeter im Stream wiederfinden.
    try:
        row = _db.connect().execute(
            "SELECT trigger_kind, trigger_ref FROM elwosa_messages "
            "WHERE id=?", (int(message_id),)).fetchone()
        if row and row["trigger_kind"] == "tip" and row["trigger_ref"]:
            from .services.onboarding_hints import dismiss_hint
            dismiss_hint(_db, row["trigger_ref"])
    except Exception:
        pass
    ok = _db.dismiss_elwosa_message(int(message_id))
    if not ok:
        return JSONResponse({"error": "Nachricht nicht gefunden"},
                             status_code=404)
    return {"status": "ok"}


@app.get("/api/elwosa/settings")
def api_elwosa_settings_get():
    return _db.get_elwosa_settings()


@app.put("/api/elwosa/settings")
async def api_elwosa_settings_put(request: Request):
    data = await request.json()
    try:
        return _db.set_elwosa_settings(**data)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@app.post("/api/elwosa/pause")
async def api_elwosa_pause(request: Request):
    from datetime import datetime, timedelta
    data = await request.json()
    try:
        mins = int(data.get("minuten", 60))
    except (TypeError, ValueError):
        return JSONResponse({"error": "minuten muss eine Zahl sein"},
                             status_code=400)
    if mins < 1 or mins > 1440:
        return JSONResponse(
            {"error": "minuten muss zwischen 1 und 1440 (24h) liegen"},
            status_code=400)
    until = (datetime.now() + timedelta(minutes=mins)).isoformat()
    _db.set_elwosa_settings(paused_until=until)
    return {"status": "pausiert", "paused_until": until, "minuten": mins}


@app.get("/api/elwosa/pending-lines")
def api_elwosa_pending():
    items = _db.get_elwosa_pending_lines()
    return {"pending": items, "count": len(items)}


@app.post("/api/elwosa/pending-lines/{line_id}/approve")
async def api_elwosa_approve(line_id: int):
    ok = _db.approve_elwosa_pending_line(int(line_id))
    if not ok:
        return JSONResponse({"error": "Linie nicht gefunden"},
                             status_code=404)
    return {"status": "approved"}


@app.delete("/api/elwosa/pending-lines/{line_id}")
async def api_elwosa_reject(line_id: int):
    ok = _db.reject_elwosa_pending_line(int(line_id))
    if not ok:
        return JSONResponse({"error": "Linie nicht gefunden"},
                             status_code=404)
    return {"status": "rejected"}


@app.post("/api/elwosa/user-action")
async def api_elwosa_user_action(request: Request):
    """v1.7.0-beta.41 (#612): User-Aktion-Hook.

    Frontend ruft diesen Endpoint, wenn der User eine relevante UI-
    Aktion ausgelost hat — primaer fuer Settings-Selbst-Reflektion
    (Schalter umlegen → Elwosa quittiert kurz).

    Body: {action, target?, payload?}
    - action="settings_change" + target=<feld> + payload={value}
      → mappt auf SETTINGS_REFLECTION_LINES-Sub-Trigger und postet eine
        Reflektions-Linie (auch bei sachlich/cooldown).

    Andere actions werden derzeit still verworfen — Erweiterungen
    (job_dismissed, status_changed, ...) kommen mit den naechsten Betas.
    """
    from .services import elwosa
    try:
        data = await request.json()
    except Exception:
        return JSONResponse({"error": "invalid json"}, status_code=400)
    action = (data.get("action") or "").strip()
    target = (data.get("target") or "").strip()
    payload = data.get("payload") or {}
    if not action:
        return JSONResponse({"error": "action required"}, status_code=400)

    if action == "settings_change":
        sub = _map_settings_change_to_sub(target, payload)
        if not sub:
            return {"posted": 0, "reason": "no_reflection_for_target"}
        mid = elwosa.speak_settings_reflection(_db, sub)
        if mid:
            return {"posted": 1, "id": mid, "sub": sub}
        return {"posted": 0, "reason": "suppressed"}

    return {"posted": 0, "reason": "unknown_action"}


def _map_settings_change_to_sub(target: str, payload: dict) -> str:
    """Mappt Settings-Feld + Wert auf einen SETTINGS_REFLECTION_LINES-Key."""
    val = payload.get("value")
    if target == "frequency" and isinstance(val, str):
        return f"frequency_{val}"
    if target == "tonfall_modus" and isinstance(val, str):
        return f"tonfall_{val}"
    if target == "comment_user_actions":
        return "comment_user_actions_on" if val else "comment_user_actions_off"
    if target == "triggers_disabled":
        # payload kann list-of-strings sein; reflektieren ob enable/disable
        if payload.get("added"):
            return "trigger_disabled"
        if payload.get("removed"):
            return "trigger_enabled"
        return "trigger_disabled"
    if target == "cooldown_seconds":
        return "cooldown_changed"
    if target == "enabled":
        return "enabled_off" if not val else ""
    if target == "paused_until":
        if val:
            return "paused"
        return "paused_resumed"
    return ""


# === Wiki-Hint-Endpoint (#623, v1.7.0-beta.45) ====================

@app.post("/api/wiki/request-hint")
async def api_wiki_request_hint(request: Request):
    """v1.7.0-beta.45 (#623): Frontend triggert pro Page-Mount einen
    kontextuellen Wiki-Hint von Elwosa.

    Body: {page: "jobs"} (siehe page_route in den Snippet-Files).

    Drosselung:
    - Max 1 Wiki-Hint pro Route pro Tag (pro Profil)
    - Snippets die heute schon kamen (irgendeine Route) werden nicht
      nochmal geliefert — Repeat erst wenn Pool durch
    - Wenn elwosa_enabled=False: silent skip

    Liefert {posted: 0|1, snippet_id?, reason?}.
    """
    from .services import elwosa
    from .services import wiki_snippets
    try:
        data = await request.json()
    except Exception:
        return JSONResponse({"error": "invalid json"}, status_code=400)
    page = (data.get("page") or "").strip()
    if not page:
        return JSONResponse({"error": "page required"}, status_code=400)

    settings = _db.get_elwosa_settings()
    if not settings.get("enabled"):
        return {"posted": 0, "reason": "elwosa_disabled"}

    # Per-Route-Cap: 1 Wiki-Hint pro Route pro Tag (pro Profil)
    # v1.7.0-beta.46: UTC-Date weil created_at in UTC gespeichert wird.
    pid = _db.get_active_profile_id()
    from datetime import timezone
    today = datetime.now(timezone.utc).date().isoformat()
    conn = _db.connect()
    same_route_today = conn.execute(
        "SELECT 1 FROM elwosa_messages "
        "WHERE (profile_id=? OR profile_id IS NULL) "
        "AND trigger_kind='wiki_hint' "
        "AND trigger_ref LIKE ? "
        "AND date(created_at)=date(?) LIMIT 1",
        (pid, f"{page}:%", today)
    ).fetchone()
    if same_route_today:
        return {"posted": 0, "reason": "already_today_for_route"}

    # Bereits gezeigte Snippet-IDs (irgendeine Route) → fuer Pool-Filter
    rows = conn.execute(
        "SELECT trigger_ref FROM elwosa_messages "
        "WHERE (profile_id=? OR profile_id IS NULL) "
        "AND trigger_kind='wiki_hint' "
        "AND date(created_at) >= date(?, '-7 days')",
        (pid, today)
    ).fetchall()
    seen_ids = set()
    for r in rows:
        ref = r["trigger_ref"] or ""
        # trigger_ref format: "{route}:{snippet_id}"
        if ":" in ref:
            seen_ids.add(ref.split(":", 1)[1])

    snippet = wiki_snippets.pick_snippet_for_route(page, seen_ids=seen_ids)
    if not snippet:
        return {"posted": 0, "reason": "no_snippets_for_route"}

    # Direkt persistieren — bypass cooldown weil User-getrieben
    try:
        elwosa.validate_tonfall(snippet["body"])
    except Exception as exc:
        return JSONResponse(
            {"posted": 0, "reason": f"snippet_validator_failed: {exc}",
             "snippet_id": snippet["id"]},
            status_code=500,
        )
    msg_id = _db.add_elwosa_message(
        content=snippet["body"],
        trigger_kind="wiki_hint",
        trigger_ref=f"{page}:{snippet['id']}",
    )
    return {
        "posted": 1,
        "id": msg_id,
        "snippet_id": snippet["id"],
        "wiki_page": snippet["wiki_page"],
    }


@app.post("/api/elwosa/heartbeat")
async def api_elwosa_heartbeat():
    """v1.7.0-beta.40 (#609): Frontend-Heartbeat fuer Welt-Trigger.

    Wird vom Frontend ~1x/h aufgerufen + bei Tab-Sichtbar-werden.
    Prueft:
    - Welcome-Nachricht falls noch keine Messages existieren
    - Welt-Trigger (morning/evening/weekend/...) falls passend zur Tageszeit
    - Idle-Trigger falls > 4h Stille
    """
    from .services import elwosa
    settings = _db.get_elwosa_settings()
    if not settings.get("enabled"):
        return {"posted": 0, "reason": "elwosa_enabled=False"}

    posted = []

    # 1. Welcome (1x ever)
    msgs = _db.get_elwosa_messages(limit=1)
    if not msgs:
        try:
            from .services.elwosa_lines import WELCOME_MESSAGE
            mid = elwosa.speak_raw(_db, WELCOME_MESSAGE,
                                    trigger_kind="welcome")
            posted.append({"trigger": "welcome", "id": mid})
        except Exception:
            pass

    # 2. Welt-Trigger
    world_trigger = elwosa.detect_world_trigger()
    if world_trigger:
        try:
            mid = elwosa.speak(_db, world_trigger, ctx={
                "count": _count_new_jobs_today(),
            })
            if mid:
                posted.append({"trigger": world_trigger, "id": mid})
        except Exception:
            pass

    return {"posted": len(posted), "details": posted}


@app.get("/api/elwosa/status")
def api_elwosa_status_endpoint():
    """Status-Snapshot fuer das Frontend (Polling)."""
    from .services.elwosa import get_status
    try:
        from .services.llm_service import get_llm_service
        svc = get_llm_service(_db)
        s = svc.get_status()
        ai_state = s.user_state if s.ollama_available else "off"
    except Exception:
        ai_state = "active"
    return get_status(_db, ai_state=ai_state)


# === #1233 (F51): interaktive Hilfe - Fragen zur Bedienung, beantwortet aus Hilfe, FAQ, Wiki und Prompt-Katalog ===

@app.post("/api/hilfe/frage")
async def api_hilfe_frage(request: Request):
    """Antwortkarten zu einer Frage (Suche ohne KI) und, wenn die lokale KI laeuft, der Auftrag fuer eine Kurzantwort.

    Die Frage wird nicht gespeichert und nicht protokolliert (Nutzerentscheidung 16.10.2026)."""
    from .services import hilfe_ki, hilfe_suche
    try:
        data = await request.json()
    except Exception:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("frage", ""), str):
        return JSONResponse({"error": "frage muss Text sein"}, status_code=400)
    vorherige = data.get("vorherige", "")
    if not isinstance(vorherige, str):
        vorherige = ""
    if not hilfe_suche.verfuegbar():
        return JSONResponse({"error": "Die Daten der Hilfe fehlen in dieser Installation."}, status_code=503)

    def _antworten():
        wissen = hilfe_suche.laden()
        # #1370: "Was jetzt?" beantwortet die gemeinsame Fuehrung (#1364); mit der
        # lokalen KI geht die Lage (Stufe und Zahlen) als Kontext mit.
        fuehrung = None
        if hilfe_suche.ist_schrittfrage(data.get("frage", "")) or data.get("mit_ki"):
            try:
                from .services.workspace_service import fuehrung_aus_db
                fuehrung = fuehrung_aus_db(_db)
            except Exception:  # pragma: no cover - ohne Lage bleibt die Hilfe die Hilfe
                fuehrung = None
        erg = hilfe_suche.antwort(data.get("frage", ""), vorherige, wissen, fuehrung=fuehrung)
        erg["ki"] = hilfe_ki.anstossen(_db, erg, wissen, mit_ki=bool(data.get("mit_ki")),
                                       lage=hilfe_ki.lage_text(fuehrung))
        return erg

    return await run_in_threadpool(_antworten)


@app.get("/api/hilfe/ki/{job_id}")
def api_hilfe_ki_lesen(job_id: str):
    """Stand einer Kurzantwort: laeuft | fertig | verworfen | fehler | unbekannt."""
    from .services import hilfe_ki
    return hilfe_ki.lesen(job_id)


@app.get("/api/hilfe/ki")
async def api_hilfe_ki_einstellung():
    """Ob die lokale KI Kurzantworten formulieren soll, und ob sie dazu gerade bereit ist."""
    from .services import hilfe_ki
    return {"formulieren": hilfe_ki.einstellung(_db), "zustand": await run_in_threadpool(hilfe_ki.zustand, _db)}


@app.put("/api/hilfe/ki")
async def api_hilfe_ki_setzen(request: Request):
    from .services import hilfe_ki
    try:
        data = await request.json()
    except Exception:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("formulieren"), bool):
        return JSONResponse({"error": "formulieren muss true oder false sein"}, status_code=400)
    return hilfe_ki.einstellung_setzen(_db, data["formulieren"])


# === #1187 (Stufe 3): was nach einem Browserlauf auf das Urteil des Menschen wartet ===

@app.get("/api/stellen/zu-pruefen")
def api_stellen_zu_pruefen():
    """Zaehlung fuer die Dashboard-Karte: ungeprueft (gesamt und neu) und von Claude nach dem Lesen aussortiert."""
    from .services import stellen_zu_pruefen
    return stellen_zu_pruefen.uebersicht(_db)


# === #1184 (d): Hinweise aus Benachrichtigungen - Treffer, die noch keine Stelle sind ===

@app.get("/api/stellen-hinweise")
def api_stellen_hinweise(status: str = "offen", limit: int = 100, offset: int = 0):
    """Die Hinweise des aktiven Profils samt Zaehlung; je Hinweis die vorbereitete Suche nach dem Original.

    `offset` blaettert (#1205); `gesamt` ist die Zahl dieses Stands, `weitere` was hinter dieser Seite noch kommt."""
    from .services import stellen_hinweise, google_angaben
    st = (status or "offen").strip().lower()
    start = max(0, int(offset or 0))
    eintraege = stellen_hinweise.liste(_db, status=st, limit=limit, offset=start)
    for e in eintraege:
        such = google_angaben.original_suchen(e["titel"], e["firma"], (e.get("ort") or "").split(";")[0])
        e["suche"] = such["suchen"]
    zaehlung = stellen_hinweise.zaehlen(_db)
    gesamt = zaehlung.get(st, 0) if st in zaehlung else sum(zaehlung.values())
    return {"zaehlung": zaehlung, "hinweise": eintraege, "gesamt": gesamt, "offset": start,
            "weitere": max(0, gesamt - start - len(eintraege))}


@app.post("/api/stellen-hinweise/{hinweis_id}/verwerfen")
async def api_stellen_hinweis_verwerfen(hinweis_id: str):
    from .services import stellen_hinweise
    if not stellen_hinweise.verwerfen(_db, hinweis_id):
        return JSONResponse({"error": "Hinweis nicht gefunden oder nicht mehr offen."}, status_code=404)
    return {"status": "ok"}


@app.post("/api/stellen-hinweise/{hinweis_id}/zurueckholen")
async def api_stellen_hinweis_zurueckholen(hinweis_id: str):
    from .services import stellen_hinweise
    if not stellen_hinweise.wiederherstellen(_db, hinweis_id):
        return JSONResponse({"error": "Hinweis nicht gefunden oder nicht verworfen."}, status_code=404)
    return {"status": "ok"}


@app.get("/api/auto-actions/status")
def api_auto_actions_status():
    """Gibt Settings + Zeitpunkt des letzten Auto-Actions-Laufs zurueck (#1139: auch wer ihn ausgeloest hat)."""
    from .services import aufraeum_runde
    from .services.automatik_scheduler import compute_status
    letzter = aufraeum_runde.letzter_lauf(_db)
    last = letzter["am"]
    plan = compute_status(_db)["aufraeumen"]
    laeuft = bool(_db.get_running_background_job("aufraeumen"))
    return {
        "last_run_at": last,
        "last_run_by": letzter["von"],
        "intervall_tage": plan["intervall_tage"],
        "naechster_lauf": plan["naechster_lauf"],
        "laeuft": laeuft,
        "expire_automatisch": aufraeum_runde.expire_automatisch(_db),
        "settings": {
            "expire_default_days": _db.get_setting_zahl("expire_default_days", 60),
            "expire_eingangsbestaetigung_days":
                _db.get_setting_zahl("expire_eingangsbestaetigung_days", 30),
            "followup_default_days":
                _db.get_setting_zahl("followup_default_days", 7),
        },
    }


@app.put("/api/auto-actions/settings")
async def api_set_auto_actions_settings(request: Request):
    """Setzt die Schwellwerte fuer Auto-Expire + Auto-Followup und den Schalter "von selbst abschliessen" (#1139)."""
    data = await request.json()
    out = {}
    if "expire_automatisch" in data:
        from .services import aufraeum_runde
        if not isinstance(data["expire_automatisch"], bool):
            return JSONResponse({"error": "expire_automatisch muss wahr oder falsch sein"}, status_code=400)
        out["expire_automatisch"] = aufraeum_runde.expire_automatisch_setzen(_db, data["expire_automatisch"])
    for key, lo, hi in (
        ("expire_default_days", 7, 365),
        ("expire_eingangsbestaetigung_days", 7, 180),
        ("followup_default_days", 1, 60),
    ):
        if key in data:
            try:
                v = int(data[key])
            except (TypeError, ValueError):
                return JSONResponse({"error": f"{key} muss eine Zahl sein"},
                                     status_code=400)
            if not (lo <= v <= hi):
                return JSONResponse(
                    {"error": f"{key} muss zwischen {lo} und {hi} liegen"},
                    status_code=400)
            _db.set_setting(key, v)
            out[key] = v
    return {"status": "ok", "gespeichert": out}


# === v1.7.0-beta.26 (#594 Stufe 1): Lern-System-Foundation ===

@app.post("/api/activity/track")
async def api_activity_track(request: Request):
    """Speichert User-Activity-Events fuer den Lerneffekt (#594 Stufe 1).

    Frontend pooled Events und schickt sie alle ~10s als Batch.
    Wenn `learning_enabled` (Profil-Setting) auf False steht: schweigend
    verworfen, kein 4xx — sonst wuerde das Frontend permanent retryen.

    Body: {"events": [{event_type, page, action, ...}, ...]}
    """
    if not _db.is_learning_enabled():
        # Silent-Discard wenn User Tracking deaktiviert hat
        return {"status": "disabled", "stored": 0}
    data = await request.json()
    events = data.get("events") or []
    if not isinstance(events, list):
        return JSONResponse({"error": "events muss eine Liste sein"},
                             status_code=400)
    n = _db.add_activity_events_batch(events)
    return {"status": "ok", "stored": n}


@app.get("/api/activity/stats")
def api_activity_stats():
    """Liefert Anzahl + ein paar Aggregat-Daten fuer den Datenschutz-Tab."""
    pid = _db.get_active_profile_id()
    conn = _db.connect()
    try:
        total = _db.get_activity_event_count()
        oldest_row = conn.execute(
            "SELECT MIN(timestamp) AS first FROM user_activity_events "
            "WHERE profile_id=? OR profile_id IS NULL", (pid,)
        ).fetchone()
        types_rows = conn.execute(
            "SELECT event_type, COUNT(*) AS n FROM user_activity_events "
            "WHERE profile_id=? OR profile_id IS NULL "
            "GROUP BY event_type ORDER BY n DESC LIMIT 10",
            (pid,)
        ).fetchall()
    except Exception:
        total = 0
        oldest_row = None
        types_rows = []
    return {
        "total_events": total,
        "oldest_event_at": (oldest_row and oldest_row["first"]) or None,
        "by_type": [{"type": r["event_type"], "count": r["n"]} for r in types_rows],
        "learning_enabled": _db.is_learning_enabled(),
    }


def _fill_dismiss_reasons(out: dict, conn, pid: str) -> None:
    """Hilfs-Funktion fuer _aggregate_user_activity — wird unabhaengig
    von Activity-Events befuellt (basiert auf jobs.dismiss_reason)."""
    try:
        from .services.ablehnungsgruende import gruende_zaehlen
        liste, _ = gruende_zaehlen(conn, pid, ausser=())
        out["dismiss_reasons_top"] = [
            {"reason": g, "count": n} for g, n in liste[:5]
        ]
    except Exception:
        pass


def _aggregate_user_activity(days: int = 30) -> dict:
    """v1.7.0-beta.27 (#594 Stufe 2): Deterministische Aggregation der
    Activity-Events der letzten N Tage. Output-Schema bleibt stabil
    fuer LLM-Pattern-Analyse in Stufe 3.

    Liefert:
    - top_pages: Top-5 besuchte Seiten mit Klick-Volumen + Verweildauer
    - workflow_stats: gestartet/abgeschlossen/abgebrochen pro workflow
    - top_filters: haeufigste Filter-Anwendungen
    - dismiss_reasons_top: Top-3 dismiss-Reasons aus jobs-Tabelle (#586)
    - anti_patterns: Erkannte Anti-Patterns (Suchverhalten)
    """
    from datetime import datetime, timedelta
    cutoff = (datetime.now() - timedelta(days=days)).isoformat()
    pid = _db.get_active_profile_id()
    conn = _db.connect()

    out: dict = {
        "window_days": days,
        "since": cutoff,
        "total_events": 0,
        "top_pages": [],
        "workflow_stats": {},
        "top_filters": [],
        "dismiss_reasons_top": [],
        "anti_patterns": [],
    }

    # Total
    try:
        out["total_events"] = conn.execute(
            "SELECT COUNT(*) AS n FROM user_activity_events "
            "WHERE timestamp >= ? AND (profile_id=? OR profile_id IS NULL)",
            (cutoff, pid)
        ).fetchone()["n"]
    except Exception:
        out["total_events"] = 0

    # Top-Pages: Klicks + Dwell pro Seite (nur wenn Events vorhanden)
    if out["total_events"] == 0:
        # Trotzdem dismiss_reasons aus jobs holen — sind unabhaengig von
        # activity events. Skip nur die Activity-Aggregate.
        _fill_dismiss_reasons(out, conn, pid)
        return out

    # Top-Pages
    try:
        rows = conn.execute(
            "SELECT page, "
            "  SUM(CASE WHEN event_type='click' THEN 1 ELSE 0 END) AS clicks, "
            "  SUM(CASE WHEN event_type='page_view' THEN 1 ELSE 0 END) AS views, "
            "  SUM(CASE WHEN event_type='dwell' "
            "    THEN CAST(json_extract(metadata_json,'$.duration_ms') AS INTEGER) "
            "    ELSE 0 END) AS dwell_total_ms "
            "FROM user_activity_events "
            "WHERE timestamp >= ? AND page IS NOT NULL "
            "AND (profile_id=? OR profile_id IS NULL) "
            "GROUP BY page ORDER BY views DESC LIMIT 5",
            (cutoff, pid)
        ).fetchall()
        out["top_pages"] = [
            {
                "page": r["page"],
                "views": r["views"] or 0,
                "clicks": r["clicks"] or 0,
                "dwell_minutes": round((r["dwell_total_ms"] or 0) / 60000, 1),
                # Anti-Pattern-Hinweis: viele Klicks pro View = Sucht-Verhalten
                "clicks_per_view": (
                    round((r["clicks"] or 0) / r["views"], 1) if r["views"] else 0.0
                ),
            }
            for r in rows
        ]
    except Exception:
        pass

    # Workflow-Stats
    try:
        rows = conn.execute(
            "SELECT action AS workflow, event_type, COUNT(*) AS n "
            "FROM user_activity_events "
            "WHERE timestamp >= ? AND event_type IN "
            "('workflow_start','workflow_abort','workflow_complete') "
            "AND (profile_id=? OR profile_id IS NULL) "
            "GROUP BY action, event_type",
            (cutoff, pid)
        ).fetchall()
        wf: dict = {}
        for r in rows:
            wfid = r["workflow"] or "?"
            wf.setdefault(wfid, {"start": 0, "abort": 0, "complete": 0})
            key = r["event_type"].replace("workflow_", "")
            wf[wfid][key] = r["n"]
        out["workflow_stats"] = wf
    except Exception:
        pass

    # Top-Filters
    try:
        rows = conn.execute(
            "SELECT json_extract(metadata_json,'$.filter') AS filter_name, "
            "  COUNT(*) AS n "
            "FROM user_activity_events "
            "WHERE timestamp >= ? AND event_type='filter_apply' "
            "AND (profile_id=? OR profile_id IS NULL) "
            "GROUP BY filter_name ORDER BY n DESC LIMIT 5",
            (cutoff, pid)
        ).fetchall()
        out["top_filters"] = [
            {"filter": r["filter_name"] or "?", "count": r["n"]}
            for r in rows if r["filter_name"]
        ]
    except Exception:
        pass

    # Top-Dismiss-Reasons (aus jobs.dismiss_reason)
    _fill_dismiss_reasons(out, conn, pid)

    # Anti-Patterns:
    # 1. Hohe Klick-pro-View-Quote (Sucht-Verhalten)
    for p in out["top_pages"]:
        if p["clicks_per_view"] >= 8 and p["views"] >= 5:
            out["anti_patterns"].append({
                "kind": "high_clicks_per_view",
                "page": p["page"],
                "value": p["clicks_per_view"],
                "message": (
                    f"Auf der Seite '{p['page']}' wird viel geklickt "
                    f"({p['clicks_per_view']} Klicks pro Besuch). "
                    "Vermutlich Sucht-Verhalten — Filter oder Sortierung "
                    "könnten optimiert werden."
                ),
            })
    # 2. Workflow-Abbruch-Quote > 40%
    for wfid, wf in out["workflow_stats"].items():
        starts = wf.get("start", 0)
        aborts = wf.get("abort", 0)
        if starts >= 5 and aborts / starts > 0.4:
            out["anti_patterns"].append({
                "kind": "high_abort_rate",
                "workflow": wfid,
                "value": round(aborts / starts * 100, 0),
                "message": (
                    f"Workflow '{wfid}' wird in {round(aborts/starts*100)}% "
                    "der Fälle abgebrochen. UX-Schwäche?"
                ),
            })

    return out


@app.get("/api/activity/aggregate")
def api_activity_aggregate(days: int = 30):
    """Gibt aggregierte Lern-Daten zurueck (#594 Stufe 2).

    Frontend nutzt das fuer Recap-Card und spaeter Stufe 3 als Input
    fuer LLM-Pattern-Analyse.
    """
    days = max(1, min(int(days or 30), 180))
    return _aggregate_user_activity(days)


@app.delete("/api/activity/clear")
async def api_activity_clear():
    """Loescht alle Activity-Events des aktiven Profils.
    Domain-Daten bleiben unangetastet."""
    n = _db.clear_activity_events()
    return {"status": "ok", "deleted": n}


@app.get("/api/settings/learning")
def api_get_learning_settings():
    """Lern-System-Settings (Default On, User-Vorgabe)."""
    return {
        "learning_enabled": _db.is_learning_enabled(),
    }


@app.put("/api/settings/learning")
async def api_set_learning_settings(request: Request):
    """Setzt das Lern-System-Setting (kann jederzeit aus-/eingeschaltet werden)."""
    data = await request.json()
    if "learning_enabled" in data:
        flag = bool(data["learning_enabled"])
        _db.set_profile_setting("learning_enabled", flag)
        return {"status": "ok", "learning_enabled": flag}
    return JSONResponse({"error": "learning_enabled ist Pflicht"},
                         status_code=400)


@app.get("/api/settings/ki-features")
def api_get_ki_features():
    """Granulare KI-Steuerung (#425, beta.56). 8 Toggles, default True."""
    return {"features": _db.get_ki_features()}


@app.put("/api/settings/ki-features")
async def api_set_ki_features(request: Request):
    """Setzt KI-Feature-Toggles. Akzeptiert {features: {...}} oder Top-Level."""
    data = await request.json()
    payload = data.get("features", data)
    if not isinstance(payload, dict):
        return JSONResponse({"error": "JSON-Body mit features-Dict erwartet"},
                              status_code=400)
    fields = {}
    for k in _db.KI_FEATURES:
        if k in payload:
            fields[k] = bool(payload[k])
    if not fields:
        return JSONResponse(
            {"error": "Mindestens ein bekannter Toggle muss gesetzt sein",
             "erlaubt": sorted(_db.KI_FEATURES)},
            status_code=400,
        )
    try:
        cfg = _db.set_ki_features(**fields)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return {"status": "ok", "features": cfg}


@app.get("/api/local-ai/auto-dismissed")
def api_local_ai_auto_dismissed(limit: int = 50):
    """F21 (#689): Liste der von Ollama automatisch aussortierten Stellen.

    Die KI-Begruendung steckt im dismiss_reason-Format
    'auto:profil_match_negativ:<begruendung>' (beta.63ff). Zurueckholen
    laeuft ueber den bestehenden POST /api/jobs/restore.
    """
    pid = _get_active_profile_id()
    conn = _db.connect()
    rows = conn.execute(
        "SELECT hash, title, company, dismiss_reason, updated_at FROM jobs "
        "WHERE is_active=0 AND dismiss_reason LIKE 'auto:%' "
        "AND (profile_id=? OR profile_id IS NULL) "
        "ORDER BY updated_at DESC LIMIT ?",
        (pid, max(1, min(int(limit), 200))),
    ).fetchall()
    items = []
    for r in rows:
        teile = (r["dismiss_reason"] or "").split(":", 2)
        items.append({
            "hash": r["hash"],
            "title": r["title"],
            "company": r["company"],
            "datum": r["updated_at"],
            "begruendung": teile[2] if len(teile) > 2 else "",
        })
    return {"items": items, "count": len(items)}


@app.get("/api/lernen/transparenz")
def api_lernen_transparenz(limit: int = 10):
    """#792: was fliesst ins Lernen ein, und was haben die letzten Laeufe
    ergeben — derselbe Inhalt wie `lernprotokoll_anzeigen`."""
    from .services.lernprotokoll import anzeigen
    from .services.lernquellen import uebersicht
    return {"lernen_eingeschaltet": _db.is_learning_enabled(),
            "quellen": uebersicht(_db), "laeufe": anzeigen(_db, limit=limit)}


@app.get("/api/lernen/export")
def api_lernen_export():
    """#792: die Lerndaten als ZIP — derselbe Export wie
    `lerndaten_exportieren`. Er liegt danach auch im Ausgabe-Ordner."""
    from .services.lernprotokoll import export_erstellen
    erg = export_erstellen(_db)
    datei = Path(erg["datei"])
    return FileResponse(str(datei), filename=datei.name, media_type="application/zip")


@app.get("/api/learning/insights")
def api_get_learning_insights(only_active: int = 1, limit: int = 20):
    """Liefert die LLM-generierten + heuristischen learning_insights
    (v1.7.0-beta.28 / #594 Stufe 3).

    Frontend nutzt das fuer die LearningInsightsCard im Dashboard und
    die Adaptive-UI-Hinweise (Stufe 4).
    """
    only = bool(int(only_active or 1))
    lim = max(1, min(int(limit or 20), 100))
    try:
        items = _db.list_learning_insights(only_active=only, limit=lim)
    except Exception:
        items = []
    return {"insights": items, "count": len(items)}


@app.delete("/api/learning/insights/{insight_id}")
async def api_dismiss_learning_insight(insight_id: int):
    """User klickt 'Nicht mehr anzeigen' auf einem Insight."""
    ok = _db.dismiss_learning_insight(int(insight_id))
    if not ok:
        return JSONResponse({"error": "Insight nicht gefunden"},
                             status_code=404)
    return {"status": "ok", "dismissed": insight_id}


@app.post("/api/learning/insights/reset")
async def api_reset_learning_insights():
    """v1.7.6 (#689, F21-Rest): Lernprotokoll komplett zuruecksetzen.

    Harter Reset auf Wunsch des Users (Steuerung der lokalen KI): loescht
    alle Insights des aktiven Profils; die Pattern-Analyse (#594) baut das
    Protokoll aus kuenftigen Ereignissen neu auf.
    """
    try:
        geloescht = _db.reset_learning_insights()
    except Exception as exc:
        logger.warning("learning insights reset failed: %s", exc)
        return JSONResponse({"error": str(exc)}, status_code=500)
    return {"status": "ok", "geloescht": geloescht}


# === v1.7.0-beta.30 (#594 Stufe 5): Telemetrie-Sharing ===

def _telemetry_significant_insights(insights: list) -> list:
    """Filtert „groessere Sachen" (User-Vorgabe): nur wiederholte oder
    starke Insights. Ein Insight gilt als signifikant wenn:
    - observed_count >= 5 (wurde mehrfach beobachtet), ODER
    - score >= 0.8 (hoher LLM-Confidence)

    Damit landet KEIN One-Off-Hinweis in der Telemetrie.
    """
    out = []
    for i in insights:
        score = float(i.get("score") or 0.0)
        obs = int(i.get("observed_count") or 0)
        if obs >= 5 or score >= 0.8:
            out.append(i)
    return out


def _build_telemetry_payload() -> dict:
    """Anonymisiertes Aggregat fuer das Telemetrie-Sharing.

    Privacy-Garantie:
    - KEINE Profil-Daten (kein Name, keine Skills, keine Position)
    - KEINE Job-Daten (keine Titel, keine Firmen)
    - KEINE Domain-Inhalte (keine Bewerbungs-Notes, keine Anschreiben)
    - NUR aggregierte Zahlen + Insight-Titel/Empfehlung (in der LLM-
      Analyse abstrahiert, ohne PII)
    """
    from . import __version__ as _APP_VERSION

    aggregate = _aggregate_user_activity(30)
    try:
        all_insights = _db.list_learning_insights(only_active=True, limit=50)
    except Exception:
        all_insights = []
    significant = _telemetry_significant_insights(all_insights)

    # llm_correction-Count als Lerneffekt-Indikator
    try:
        llm_corrections = _db.count_llm_corrections()
    except Exception:
        llm_corrections = 0

    return {
        "app_version": _APP_VERSION,
        "schema_version": 38,
        "window_days": aggregate.get("window_days", 30),
        "total_events": aggregate.get("total_events", 0),
        "anti_patterns": aggregate.get("anti_patterns", []),
        "workflow_stats": aggregate.get("workflow_stats", {}),
        "top_filters": aggregate.get("top_filters", []),
        "dismiss_reasons_top": aggregate.get("dismiss_reasons_top", []),
        "llm_corrections": llm_corrections,
        "significant_insights": [
            {
                "kind": i.get("kind"),
                "scope": i.get("scope"),
                "title": i.get("title"),
                "recommendation": i.get("recommendation", ""),
                "observed_count": i.get("observed_count"),
                "score": i.get("score"),
            }
            for i in significant
        ],
        "insight_total": len(all_insights),
        "insight_significant": len(significant),
    }


def _format_telemetry_mail(payload: dict) -> dict:
    """Erzeugt Subject + Body fuer das Mail-Sharing. Plain Text damit
    der User vor dem Senden sehen kann was rausgeht."""
    from datetime import datetime
    lines = []
    lines.append(f"PBP-Telemetrie (v{payload.get('app_version', '?')})")
    lines.append(f"Erstellt: {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    lines.append(f"Fenster: letzte {payload.get('window_days', 30)} Tage")
    lines.append("")
    lines.append(f"Events gesamt: {payload.get('total_events', 0)}")
    lines.append(f"LLM-Korrekturen: {payload.get('llm_corrections', 0)}")
    lines.append(
        f"Insights: {payload.get('insight_significant', 0)} signifikant von "
        f"{payload.get('insight_total', 0)} gesamt"
    )
    lines.append("")

    if payload.get("anti_patterns"):
        lines.append("Anti-Patterns:")
        for ap in payload["anti_patterns"][:5]:
            lines.append(f"  - {ap.get('kind')}: {ap.get('message', '')[:160]}")
        lines.append("")

    if payload.get("dismiss_reasons_top"):
        lines.append("Top-Aussortier-Gruende:")
        for r in payload["dismiss_reasons_top"][:5]:
            lines.append(f"  - {r.get('reason')}: {r.get('count')}x")
        lines.append("")

    if payload.get("significant_insights"):
        lines.append("Signifikante Insights (>= 5x beobachtet ODER score>=0.8):")
        for i in payload["significant_insights"][:10]:
            lines.append(
                f"  [{i.get('kind')}] {i.get('title')} "
                f"(beobachtet {i.get('observed_count', 0)}x)"
            )
            if i.get("recommendation"):
                lines.append(f"    -> {i['recommendation'][:200]}")
        lines.append("")

    lines.append("---")
    lines.append("Diese Mail enthält KEINE persönlichen Daten:")
    lines.append("- keine Job-Titel, keine Firmen, keine Profile-Inhalte")
    lines.append("- nur aggregierte Zahlen + abstrahierte Insights")
    lines.append("")
    lines.append("Generiert von PBP — https://github.com/MadGapun/PBP")
    return {
        "subject": (
            f"PBP-Telemetrie v{payload.get('app_version', '?')} "
            f"({payload.get('insight_significant', 0)} Insights)"
        ),
        "body": "\n".join(lines),
    }


def _telemetry_should_trigger() -> dict:
    """Pruefe ob es Zeit ist, Telemetrie zu teilen. Greift die User-Vorgabe:
    - nur wenn enabled
    - nur wenn interval_days seit letztem Share vergangen
    - nur wenn signifikante Insights vorliegen
    """
    from datetime import datetime, timezone
    s = _db.get_telemetry_settings()
    if not s["enabled"]:
        return {"due": False, "reason": "telemetry_share_enabled=False"}
    iv = s["interval_days"]
    if iv == 0:
        return {"due": False, "reason": "interval_days=0 (deaktiviert)"}
    last = s["last_share_at"]
    if last:
        try:
            last_dt = datetime.fromisoformat(last)
            now = datetime.now(last_dt.tzinfo) if last_dt.tzinfo else datetime.now()
            delta = (now - last_dt).days
            if delta < iv:
                return {
                    "due": False,
                    "reason": f"erst in {iv - delta} Tag(en) fällig",
                    "next_in_days": iv - delta,
                }
        except Exception:
            pass

    payload = _build_telemetry_payload()
    if payload.get("insight_significant", 0) == 0:
        return {
            "due": False,
            "reason": "Keine signifikanten Insights — User wird nicht gespammt",
        }
    return {"due": True, "payload": payload}


@app.get("/api/telemetry/settings")
def api_telemetry_settings():
    return _db.get_telemetry_settings()


@app.put("/api/telemetry/settings")
async def api_set_telemetry_settings(request: Request):
    data = await request.json()
    try:
        out = _db.set_telemetry_settings(
            enabled=data.get("enabled"),
            interval_days=data.get("interval_days"),
        )
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return out


@app.get("/api/telemetry/preview")
def api_telemetry_preview():
    """Vorschau, was geshared wuerde — User MUSS das vor dem Senden
    sehen koennen (User-Vorgabe / Privacy First)."""
    payload = _build_telemetry_payload()
    mail = _format_telemetry_mail(payload)
    s = _db.get_telemetry_settings()
    return {
        "payload": payload,
        "mail": mail,
        "recipient": s["recipient"],
        "trigger": _telemetry_should_trigger(),
    }


@app.post("/api/telemetry/mark-shared")
async def api_telemetry_mark_shared():
    """Wird vom Frontend aufgerufen NACHDEM der User die Mail tatsaechlich
    abgeschickt hat (mailto-Link wurde geklickt). Es gibt keinen Server-
    seitigen Versand — bleibt User-Hand."""
    ts = _db.mark_telemetry_shared()
    return {"status": "ok", "shared_at": ts}


# === v1.7.0-beta.94 (#677/#678): Automatik-Scheduler ==================
@app.get("/api/automatik/settings")
def api_automatik_settings():
    """Status der Hintergrund-Automatik (Intervalle + letzter/naechster Lauf)."""
    from .services.automatik_scheduler import compute_status
    return compute_status(_db)


@app.put("/api/automatik/settings")
async def api_set_automatik_settings(request: Request):
    data = await request.json()
    try:
        _db.set_automatik_settings(
            jobsuche_intervall_tage=data.get("jobsuche_intervall_tage"),
            lernen_intervall_tage=data.get("lernen_intervall_tage"),
            aufraeumen_intervall_tage=data.get("aufraeumen_intervall_tage"),
        )
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    from .services.automatik_scheduler import compute_status
    return compute_status(_db)


@app.post("/api/automatik/run-now")
async def api_automatik_run_now(request: Request):
    """Sofort-Lauf eines Automatik-Tasks. Body: {"kind": "lernen"|"jobsuche"}."""
    data = await request.json()
    kind = data.get("kind")
    from .services.automatik_scheduler import run_lernen_now, run_jobsuche_now
    if kind == "lernen":
        res = run_lernen_now(_db, ausloeser="manuell")
        # #1107: "laeuft_bereits" ist kein neuer Lauf.
        if res.get("status") == "gestartet":
            _db.mark_automatik_run("lernen")
    elif kind == "jobsuche":
        res = run_jobsuche_now(_db)
        if res.get("status") in ("gestartet", "keine_internen_quellen", "keine_suchbegriffe"):
            _db.mark_automatik_run("jobsuche")
    else:
        return JSONResponse(
            {"error": "kind muss 'lernen' oder 'jobsuche' sein"}, status_code=400)
    return res


@app.get("/api/learning/hints")
def api_get_learning_hints(page: str = "", limit: int = 3):
    """v1.7.0-beta.29 (#594 Stufe 4): Adaptive UI-Hints, gefiltert nach Page.

    Liefert max `limit` aktive Insights, deren `scope` zur uebergebenen Page
    passt (z.B. `page=stellen` matcht `scope='page:stellen'`). Insights mit
    `scope='global'` werden nur zurueckgegeben wenn `page=''`.

    Frontend nutzt das fuer den AdaptiveHintBanner: jede Listen-Seite zeigt
    nur die fuer sie relevanten KI-Empfehlungen.
    """
    try:
        all_items = _db.list_learning_insights(only_active=True, limit=50)
    except Exception:
        all_items = []
    page = (page or "").strip().lower()
    if page:
        scope_match = f"page:{page}"
        filtered = [
            i for i in all_items
            if (i.get("scope") or "") == scope_match
        ]
    else:
        filtered = [i for i in all_items if (i.get("scope") or "") == "global"]
    return {
        "hints": filtered[: max(1, min(int(limit or 3), 10))],
        "count": len(filtered),
        "page": page or "global",
    }


@app.get("/api/onboarding/hints")
def api_get_onboarding_hints(tab: str = ""):
    """v1.7.5 (#652, G11): Onboarding-Hints fuer ungenutzte Features.

    Backend existierte seit beta.76 (services/onboarding_hints.py), war aber
    nur per MCP erreichbar — das Frontend konnte die Hints nie anzeigen.
    Optionaler tab-Filter (dashboard/stellen/bewerbungen/kalender).
    """
    try:
        from .services.onboarding_hints import list_active_hints
        hints = list_active_hints(_db)
    except Exception as exc:
        logger.debug("onboarding hints failed: %s", exc)
        hints = []
    tab = (tab or "").strip().lower()
    if tab:
        hints = [h for h in hints if h.get("tab") == tab]
    return {"hints": hints, "count": len(hints), "tab": tab or "alle"}


@app.delete("/api/onboarding/hints/{hint_id}")
async def api_dismiss_onboarding_hint(hint_id: str):
    """v1.7.5 (#652, G11): Hint dauerhaft wegklicken (persistiert in settings,
    gleicher Mechanismus wie das MCP-Tool onboarding_hint_dismiss)."""
    try:
        from .services.onboarding_hints import dismiss_hint
        return dismiss_hint(_db, hint_id)
    except Exception as exc:
        logger.debug("onboarding hint dismiss failed: %s", exc)
        return {"error": str(exc)}


@app.post("/api/learning/analyze")
async def api_run_learning_analysis(request: Request):
    """Manueller Trigger fuer LLM-Pattern-Analyse (z.B. 'Jetzt analysieren'
    Button in der UI). Auto-Engine ruft das ohnehin periodisch auf."""
    try:
        data = await request.json()
    except Exception:
        data = {}
    days = max(1, min(int(data.get("days", 30) or 30), 180))
    min_events = max(1, int(data.get("min_events", 50) or 50))
    from datetime import datetime
    # v1.7.147 (#1143): die Analyse fragt die lokale KI - Minuten, nicht Millisekunden.
    return await run_in_threadpool(
        _run_analyze_user_patterns, _uhr.jetzt(),
        days=days, min_events=min_events)


@app.get("/api/recap")
def api_recap():
    """Liefert eine Zusammenfassung dessen, was seit dem letzten Besuch passiert ist.

    Gemessen wird gegen den Beginn des laufenden Besuchs (`services/besuch.py`,
    #1144) — derselbe Zeitpunkt wie bei den "Neu"-Marken im Block "Offen".
    Vorher schrieb dieser Aufruf den letzten Zugriff bei JEDEM Aufruf fort:
    nach einer Pause zeigte der erste Aufruf die Rueckschau, ein Neuladen
    eine Minute spaeter eine leere. Beim ersten Zugriff ueberhaupt gelten die
    letzten 72h als Fenster.
    """
    from datetime import datetime, timedelta, timezone
    from .services.besuch import neu_seit as _neu_seit_besuch

    since = _neu_seit_besuch(_db)

    pid = _db.get_active_profile_id()
    conn = _db.connect()
    since_iso = since.isoformat()

    # Aggregationen
    new_jobs = conn.execute(
        "SELECT COUNT(*) AS n FROM jobs WHERE found_at >= ? "
        "AND (profile_id=? OR profile_id IS NULL)",
        (since_iso, pid)
    ).fetchone()["n"]

    top_jobs_rows = conn.execute(
        "SELECT * FROM jobs WHERE found_at >= ? AND is_active=1 "
        "AND (profile_id=? OR profile_id IS NULL) "
        "ORDER BY score DESC LIMIT 3",
        (since_iso, pid)
    ).fetchall()
    top_jobs = [_db._serialize_job_row(r) for r in top_jobs_rows]

    new_apps = conn.execute(
        "SELECT COUNT(*) AS n FROM applications WHERE created_at >= ? "
        "AND (profile_id=? OR profile_id IS NULL)",
        (since_iso, pid)
    ).fetchone()["n"]

    # #1106: jede Zahl mit Profilfilter und richtigen Spalten; eine
    # Abfrage, die scheitert, wird benannt statt still als 0 gemeldet.
    luecken = []

    def _zahl(name, sql, args):
        try:
            return conn.execute(sql, args).fetchone()["n"]
        except Exception as exc:
            logger.warning("Rueckschau: %s nicht lesbar: %s", name, exc)
            luecken.append(name)
            return 0

    # Statusaenderung ist ein Ereignis, das einen Bewerbungsstatus traegt —
    # nicht jede Timeline-Zeile (Dokument verknuepft, Notiz ...).
    from .tools.bewerbungen import VALID_STATUSES as _stati
    _platz = ",".join("?" * len(_stati))
    status_changes = _zahl(
        "status_changes",
        "SELECT COUNT(*) AS n FROM application_events e "
        "JOIN applications a ON a.id = e.application_id "
        f"WHERE e.event_date >= ? AND e.status IN ({_platz}) "
        "AND (a.profile_id=? OR a.profile_id IS NULL)",
        (since_iso, *sorted(_stati), pid))

    new_emails = _zahl(
        "new_emails",
        "SELECT COUNT(*) AS n FROM application_emails WHERE created_at >= ? "
        "AND (profile_id=? OR profile_id IS NULL)",
        (since_iso, pid))

    # Faellige Follow-ups (heute oder ueberfaellig)
    # v1.7.0-beta.13 (#518): nur Typ `nachfass` (+ legacy) zaehlen als Banner-faellig.
    # `scheduled_date` ist ein LOKALES Datum (v1.7.21).
    today_iso = datetime.now().date().isoformat()
    overdue_followups = _zahl(
        "overdue_followups",
        "SELECT COUNT(*) AS n FROM follow_ups f "
        "JOIN applications a ON f.application_id = a.id "
        "WHERE f.scheduled_date <= ? AND f.status='geplant' "
        "AND (f.follow_up_type IS NULL OR f.follow_up_type='' OR f.follow_up_type='nachfass') "
        "AND (a.profile_id=? OR a.profile_id IS NULL)",
        (today_iso, pid))

    # Anstehende Termine (naechste 7 Tage). Terminzeiten stehen als
    # LOKALE Zeit ohne Zone da — verglichen wird deshalb mit lokaler Zeit.
    _jetzt_lokal = datetime.now().replace(microsecond=0)
    upcoming_meetings = _zahl(
        "upcoming_meetings",
        "SELECT COUNT(*) AS n FROM application_meetings "
        "WHERE meeting_date >= ? AND meeting_date <= ? "
        "AND (profile_id=? OR profile_id IS NULL)",
        (_jetzt_lokal.isoformat(), (_jetzt_lokal + timedelta(days=7)).isoformat(), pid))

    has_anything = any([
        new_jobs, new_apps, status_changes, new_emails,
        overdue_followups, upcoming_meetings,
    ])

    return {
        "since": since_iso,
        "has_anything": bool(has_anything),
        "new_jobs": new_jobs,
        "top_jobs": top_jobs,
        "new_applications": new_apps,
        "new_emails": new_emails,
        "status_changes": status_changes,
        "overdue_followups": overdue_followups,
        "upcoming_meetings": upcoming_meetings,
        # #1106: was fehlt, ist keine 0.
        "nicht_lesbar": luecken,
    }


# === Lokale AI Status (v1.7.0 #512, #583) ===

@app.get("/api/llm/status")
def api_llm_status(refresh: int = 0):
    """Liefert den Status der lokalen AI fuer den Sidebar-Indicator und
    den Settings-Bereich.

    v1.7.0-beta.62 (#638): Query-Param `?refresh=1` erzwingt einen frischen
    Check (statt 30s-Cache). Wichtig wenn der User gerade Ollama gestoppt
    oder gestartet hat und sofort sehen will ob es greift.
    """
    from .services.llm_service import get_llm_service
    svc = get_llm_service(_db)
    s = svc.get_status(force_refresh=bool(refresh))
    # UI-State aus den Daten ableiten
    if not s.ollama_available:
        ui_state = "not_installed"
    elif not s.available_models:
        ui_state = "no_model"
    elif s.user_state == "off":
        ui_state = "off"
    elif s.user_state == "paused":
        ui_state = "paused"
    elif s.user_state == "active":
        ui_state = "active"
    else:
        ui_state = "unknown"
    return {
        "ui_state": ui_state,
        "ollama_available": s.ollama_available,
        "ollama_endpoint": s.ollama_endpoint,
        "available_models": s.available_models,
        "models_detail": s.models_detail,  # v1.7.0-beta.25 (#591/#592)
        "selected_model": s.selected_model,
        "user_state": s.user_state,
        "error": s.error,
        # v1.7.97 (#785): ein Hinweis, wenn das aktive Modell einen
        # Nachfolger im Katalog hat — kein Download, keine Umstellung.
        "nachfolger": _modell_nachfolger(s),
    }


def _modell_nachfolger(status) -> dict | None:
    try:
        from .services import modell_katalog
        befund = modell_katalog.nachfolger_fuer(status.selected_model or "")
    except Exception:  # pragma: no cover — der Status laeuft trotzdem
        return None
    if befund and befund["nachfolger"] in (status.available_models or []):
        befund["bereits_installiert"] = True
    return befund


@app.get("/api/llm/accuracy")
def api_llm_accuracy():
    """v1.7.0-beta.66 (#638 Stufe 5): Genauigkeit der Ollama-Auto-Aussortierung.

    Wie oft hat der User eine automatische Aussortierung korrigiert?
    Dashboard kann das als Vertrauens-Indikator anzeigen.
    """
    erg = _db.get_ollama_accuracy_stats()
    # #1396: der Lernstand aus den Markern (Gegenprobe gegen Mensch und Claude) -
    # dieselbe Antwort wie das Werkzeug `ki_lernstand`.
    try:
        from .services import ki_lernen
        erg["lernstand"] = ki_lernen.lernstand(_db)
    except Exception as exc:  # pragma: no cover - die alten Felder bleiben
        erg["lernstand"] = {"gesehen": 0, "fehler": str(exc)[:120]}
    return erg


@app.post("/api/llm/warmup")
def api_llm_warmup():
    """v1.7.0-beta.62 (#638): Triggert manuell einen Warmup-Ping an Ollama.

    Nuetzlich vor Bulk-Operationen oder wenn der User merkt dass die naechste
    Aktion sonst Cold-Load-Verzoegerung haette. Im Normalfall macht der
    Heartbeat-Loop das automatisch alle 4 Minuten.
    """
    from .services.llm_service import get_llm_service
    svc = get_llm_service(_db)
    return svc.warmup()


@app.post("/api/llm/start")
def api_llm_start():
    """Startet Ollama auf Knopfdruck (#637, v1.7.0-beta.60).

    Use Case: Lokale KI wurde via Taskmanager / Reboot gestoppt. PBP zeigt
    'nicht erreichbar', aber der User hat keinen Weg das aus dem Dashboard
    heraus zu starten.

    Seit #1001 liegt die Logik in `services/ollama_start.py` — dieselbe
    Fassung, die auch der Autostart beim Hochfahren benutzt. Eine zweite
    Fassung nebeneinander waere das Muster aus #963/#991/#992.

    Pollt nicht selbst — Frontend prueft via /api/llm/status nach.
    """
    from .services import ollama_start

    ergebnis = ollama_start.ollama_starten(_db)
    status = ergebnis.get("status")
    if status == "lief_bereits":
        # Antwortform aus beta.60 beibehalten — das Frontend liest sie.
        return {"status": "already_running",
                "endpoint": ergebnis.get("endpoint")}
    if status == "nicht_installiert":
        return JSONResponse(
            {
                "status": "not_installed",
                "error": ergebnis.get("fehler"),
                "hilfe_url": ergebnis.get("hilfe_url"),
                "hinweis": ergebnis.get("hinweis"),
            },
            status_code=404,
        )
    if status != "gestartet":
        return JSONResponse(
            {"status": "error", "error": ergebnis.get("fehler")},
            status_code=500,
        )
    return {
        "status": "starting",
        "pid": ergebnis.get("pid"),
        "hinweis": ergebnis.get("hinweis"),
    }


@app.get("/api/expertenmodus")
def api_expertenmodus_lesen():
    """H21 (#1087 G1): Wartungs- und Entwicklerwerkzeuge sichtbar?"""
    from .services import werkzeug_katalog as _k
    an = _k.expertenmodus(_db)
    return {"expertenmodus": an, "anzahl": len(_k.WARTUNG | _k.ENTWICKLER)}


@app.put("/api/expertenmodus")
async def api_expertenmodus_setzen(request: Request):
    """Setzt den Expertenmodus; nur true oder false (kein Rueckfall, #980)."""
    from .services import werkzeug_katalog as _k
    data = await request.json()
    an = data.get("an")
    if not isinstance(an, bool):
        return JSONResponse({"error": "an muss true oder false sein"}, status_code=400)
    return _k.expertenmodus_setzen(_db, an)


@app.get("/api/werkzeugpakete")
def api_werkzeugpakete_lesen():
    """#1455 (H50): welche Bereiche Claude sieht, mit Anteil an der Grundlast. Leser = Werkzeug `werkzeugpakete`."""
    from .services import werkzeugpakete as _wp
    return _wp.anzeigen(_db)


@app.put("/api/werkzeugpakete")
async def api_werkzeugpakete_setzen(request: Request):
    """Setzt Voreinstellung ODER Paketliste; derselbe Setzer wie das Werkzeug. Ein Link schaltet nie, nur dieser Aufruf."""
    from .services import werkzeugpakete as _wp
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = None
    if not isinstance(data, dict):
        return JSONResponse({"nachricht": "Erwartet wird {\"voreinstellung\": ...} oder {\"pakete\": [...]}."},
                            status_code=400)
    voreinstellung = data.get("voreinstellung")
    pakete = data.get("pakete")
    if voreinstellung is not None and not isinstance(voreinstellung, str):
        return JSONResponse({"nachricht": "voreinstellung muss Text sein."}, status_code=400)
    if pakete is not None and (not isinstance(pakete, list) or not all(isinstance(p, str) for p in pakete)):
        return JSONResponse({"nachricht": "pakete muss eine Liste von Kennungen sein."}, status_code=400)
    try:
        return _wp.setzen(_db, voreinstellung=voreinstellung or None, pakete=pakete)
    except _wp.PaketFehler as exc:
        return JSONResponse({"nachricht": str(exc)}, status_code=400)


@app.put("/api/werkzeugpakete/hinweis")
async def api_werkzeugpakete_hinweis(request: Request):
    """Der einmalige Hinweis nach dem Update ist gesehen."""
    from .services import werkzeugpakete as _wp
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = None
    if not isinstance(data, dict) or data.get("gesehen") is not True:
        return JSONResponse({"nachricht": "Erwartet wird {\"gesehen\": true}."}, status_code=400)
    return _wp.hinweis_gesehen(_db)


@app.get("/api/llm/autostart")
def api_llm_autostart_lesen():
    """Soll Ollama mit PBP starten? (#1001)"""
    from .services import ollama_start
    return ollama_start.autostart_lesen(_db)


@app.put("/api/llm/autostart")
async def api_llm_autostart_setzen(request: Request):
    """Setzt den Autostart. Vorgabe ist AUS (#1001).

    Antwortet mit der WIRKUNG, nicht nur mit dem gespeicherten Wert:
    steht die lokale KI auf 'off' oder 'paused', greift der Autostart
    nicht — und das gehoert gesagt statt still hingenommen (#988).
    """
    from .services import ollama_start

    data = await request.json()
    an = data.get("an")
    if isinstance(an, str):
        # Nur ausdrueckliche Ja/Nein-Woerter. Alles andere auf False zu
        # kippen waere der Fehler aus #980: ein Fallback, der eine ANDERE
        # Bedeutung speichert als die gemeinte — der Nutzer bekaeme eine
        # Erfolgsmeldung und einen abgeschalteten Autostart.
        wort = an.strip().lower()
        if wort in ("true", "1", "yes", "an", "ja"):
            an = True
        elif wort in ("false", "0", "no", "aus", "nein"):
            an = False
    if not isinstance(an, bool):
        return JSONResponse(
            {"error": "an muss true oder false sein"}, status_code=400)
    return await run_in_threadpool(ollama_start.autostart_setzen, _db, an)


@app.post("/api/llm/stop")
async def api_llm_stop(request: Request):
    """Beendet Ollama (#1086). Nur mit `bestaetigt: true` — die Rueckfrage
    stellt der Dialog, der Endpunkt verlangt die Antwort."""
    from .services import ollama_start
    try:
        data = await request.json()
    except Exception:
        data = {}
    if data.get("bestaetigt") is not True:
        return JSONResponse(
            {"error": "Beenden nur mit bestaetigt=true."}, status_code=400)
    return await run_in_threadpool(ollama_start.ollama_beenden)


@app.get("/api/llm/autostop")
def api_llm_autostop_lesen():
    """Soll Ollama mit PBP enden? (#1086)"""
    from .services import ollama_start
    return ollama_start.autostop_lesen(_db)


@app.put("/api/llm/autostop")
async def api_llm_autostop_setzen(request: Request):
    """Setzt 'aus' / 'gestartet' / 'immer'. 'immer' nur mit Bestaetigung."""
    from .services import ollama_start
    data = await request.json()
    ergebnis = await run_in_threadpool(
        ollama_start.autostop_setzen,
        _db, str(data.get("wert") or ""), bestaetigt=data.get("bestaetigt") is True)
    if "fehler" in ergebnis:
        return JSONResponse(ergebnis, status_code=400)
    return ergebnis


@app.post("/api/llm/stop-verknuepfung")
def api_llm_stop_verknuepfung():
    """Legt die Desktop-Verknuepfung "Ollama beenden" an (#1086)."""
    from .services import ollama_start
    ergebnis = ollama_start.verknuepfung_anlegen()
    if ergebnis.get("status") != "angelegt":
        return JSONResponse(ergebnis, status_code=500)
    return ergebnis


@app.post("/api/llm/test-connection")
def api_llm_test_connection():
    """Diagnose-Snapshot fuer Lokale-AI-Setup (#584).

    Liefert auf einen Schlag:
    - Ollama erreichbar
    - Liste installierter Modelle
    - Aktuell ausgewaehltes Modell
    - User-State (off/paused/active)
    - Test-Roundtrip mit classify_document — Latenz + Result
    """
    from .services.llm_service import get_llm_service, TaskKind, Backend
    import time
    svc = get_llm_service(_db)
    s = svc.get_status(force_refresh=True)

    result = {
        "ollama_available": s.ollama_available,
        "ollama_endpoint": s.ollama_endpoint,
        "available_models": s.available_models,
        "selected_model": s.selected_model,
        "user_state": s.user_state,
        "error": s.error,
        "test_roundtrip": None,
    }

    # Test-Roundtrip nur wenn alles bereit
    if s.ollama_available and s.available_models and s.user_state == "active":
        start = time.time()
        try:
            tr = svc.run(TaskKind.CLASSIFY_DOCUMENT, {
                "filename": "test_lebenslauf.pdf",
                "text": (
                    "Markus Mustermann, geb. 01.01.1980. Berufserfahrung: "
                    "Senior PLM Architect bei ACME GmbH (2018-heute). "
                    "Skills: PRO.FILE, Teamcenter, SAP PLM."
                ),
            })
            duration_ms = int((time.time() - start) * 1000)
            result["test_roundtrip"] = {
                "success": tr.success,
                "backend": tr.backend.value if tr.backend else "?",
                "duration_ms": duration_ms,
                "result_payload": tr.payload,
                "fallback_message": tr.fallback_message,
            }
        except Exception as exc:
            result["test_roundtrip"] = {
                "success": False,
                "error": str(exc)[:300],
            }
    else:
        result["test_roundtrip"] = {
            "skipped": True,
            "reason": (
                "Voraussetzungen für Test-Roundtrip nicht erfüllt: "
                f"ollama_available={s.ollama_available}, "
                f"models={len(s.available_models)}, "
                f"user_state={s.user_state}"
            ),
        }

    return result


@app.put("/api/llm/state")
async def api_llm_set_state(request: Request):
    """Setzt den User-State (off|paused|active) fuer die lokale AI."""
    data = await request.json()
    state = (data.get("state") or "").strip().lower()
    if state not in ("off", "paused", "active"):
        return JSONResponse(
            {"error": "state muss 'off', 'paused' oder 'active' sein"},
            status_code=400,
        )
    _db.set_profile_setting("llm_local_state", state)
    # Cache invalidieren damit naechster /status den neuen Wert sieht
    from .services.llm_service import get_llm_service
    svc = get_llm_service(_db)
    # v1.7.147 (#1143): die Statusabfrage geht ueber das Netz zu Ollama.
    await run_in_threadpool(svc.get_status, force_refresh=True)
    return {"status": "ok", "state": state}


@app.put("/api/llm/model")
async def api_llm_set_model(request: Request):
    """Setzt das aktive Modell. Wird beim naechsten LLM-Aufruf verwendet."""
    data = await request.json()
    model = (data.get("model") or "").strip()
    if not model:
        return JSONResponse({"error": "model ist Pflicht"}, status_code=400)
    _db.set_profile_setting("llm_local_model", model)
    from .services.llm_service import get_llm_service
    svc = get_llm_service(_db)
    await run_in_threadpool(svc.get_status, force_refresh=True)
    return {"status": "ok", "model": model}


@app.post("/api/llm/pull")
async def api_llm_pull(request: Request):
    """Startet einen Modell-Download in Ollama im Hintergrund (#1154 Punkt 1).

    Antwortet sofort (202) mit der Kennung des Jobs; den Stand liefert
    `GET /api/llm/pull/{job_id}`. Bis v1.7.149 wartete dieser Aufruf auf das Ende
    des Downloads, die Oberflaeche zeigte keinen Fortschritt und meldete nach
    zehn Minuten "fehlgeschlagen", obwohl Ollama weiterlud. Laeuft schon ein
    Download, wird kein zweiter gestartet: die Antwort nennt den laufenden.
    """
    data = await request.json()
    model = (data.get("model") or "").strip()
    if not model:
        return JSONResponse({"error": "model ist Pflicht"}, status_code=400)
    from .services.llm_service import get_llm_service
    svc = get_llm_service(_db)
    return JSONResponse(await run_in_threadpool(svc.start_pull_job, model), status_code=202)


@app.get("/api/llm/pull")
async def api_llm_pull_aktuell():
    """Der laufende Modell-Download, falls es einen gibt (die Seite fragt beim Laden danach)."""
    from .services import modell_download
    laufend = await run_in_threadpool(_db.get_running_background_job, modell_download.JOB_TYP)
    return {"job": modell_download.job_beschreiben(laufend)}


@app.get("/api/llm/pull/{job_id}")
async def api_llm_pull_stand(job_id: str):
    """Stand eines Modell-Downloads: Status, Prozent, Satz fuer den Menschen, Fehler."""
    from .services import modell_download
    job = await run_in_threadpool(_db.get_background_job, job_id)
    if not job or job.get("job_type") != modell_download.JOB_TYP:
        return JSONResponse({"error": "Download nicht gefunden"}, status_code=404)
    return modell_download.job_beschreiben(job)


@app.post("/api/jobs/refresh-freelancermap-descriptions")
async def api_refresh_freelancermap_descriptions(request: Request):
    """Holt Beschreibungen fuer Freelancermap-Stellen ohne Beschreibung nach (#527).

    Body: {"max": 50}  // optional, Default 50, Max 200.

    Geht den Bestand der aktiven Freelancermap-Stellen durch, fetcht pro
    Stelle mit fehlender Beschreibung die Detail-Seite und persistiert die
    extrahierte Beschreibung. Rate-limited (0.3s Sleep) damit Freelancermap
    nicht blockt.
    """
    data = await request.json() if request.headers.get("content-length", "0") != "0" else {}
    # v1.7.147 (#1143): bis zu 200 Abrufe mit Pause gehoeren nicht auf die
    # Ereignisschleife.
    return await run_in_threadpool(_refresh_freelancermap_descriptions, data)


def _refresh_freelancermap_descriptions(data: dict):
    import httpx
    import re
    import time as _time
    from bs4 import BeautifulSoup

    cap = max(1, min(int((data or {}).get("max") or 50), 200))

    pid = _db.get_active_profile_id()
    conn = _db.connect()
    rows = conn.execute(
        "SELECT hash, url FROM jobs "
        "WHERE source='freelancermap' AND is_active=1 "
        "AND (description IS NULL OR description = '' OR LENGTH(description) < 50) "
        "AND url LIKE '%freelancermap.de/projekt/%' "
        "AND (profile_id=? OR profile_id IS NULL) "
        "LIMIT ?",
        (pid, cap)
    ).fetchall()

    if not rows:
        return {"status": "ok", "updated": 0, "checked": 0,
                "message": "Keine Freelancermap-Stellen ohne Beschreibung im Bestand."}

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
        "Accept-Language": "de-DE,de;q=0.9",
    }

    updated = 0
    errors = 0
    with httpx.Client(timeout=15.0, follow_redirects=True, headers=headers) as client:
        for r in rows:
            try:
                resp = client.get(r["url"])
                if resp.status_code != 200:
                    errors += 1
                    continue
                soup = BeautifulSoup(resp.text, "lxml")
                description = ""
                for sel in ("[class*='project-description']",
                            "[class*='description']", "main", "article"):
                    el = soup.select_one(sel)
                    if el:
                        # #1047: mit Absaetzen und Listen.
                        from .job_scraper.html_text import gegliederter_text
                        txt = gegliederter_text(str(el))
                        if len(txt) > 100:
                            # #952: Ablage vollstaendig, Grenze nur in der Ausgabe
                            description = fuer_speicher(txt)
                            break
                if description:
                    _db.update_job(r["hash"], {"description": description})
                    updated += 1
                _time.sleep(0.3)
            except Exception as exc:
                errors += 1
    return {
        "status": "ok",
        "checked": len(rows),
        "updated": updated,
        "errors": errors,
        "remaining_in_db": _db.connect().execute(
            "SELECT COUNT(*) AS n FROM jobs WHERE source='freelancermap' "
            "AND is_active=1 AND (description IS NULL OR description='' OR LENGTH(description) < 50) "
            "AND (profile_id=? OR profile_id IS NULL)",
            (pid,)
        ).fetchone()["n"],
    }


@app.get("/api/llm/recommended-models")
def api_llm_recommended_models():
    """Liefert die kuratierte Liste der von PBP empfohlenen Modelle.

    UI nutzt das fuer den Setup-Wizard (drei Standardgroessen + Eigenes).

    v1.7.97 (#785): der Katalog wohnt in `services/modell_katalog.py` und
    traegt ein Stand-Datum — hier stand er seit Ende 2024 unveraendert.
    """
    from .services import modell_katalog
    return {
        "models": modell_katalog.KATALOG,
        "stand": modell_katalog.STAND,
        "stand_text": modell_katalog.stand_text(),
    }


# === Scraper Health (#432) ===

@app.get("/api/scraper-health/{quelle}/meldung")
def api_quellen_meldung(quelle: str):
    """#937: der fertige Meldetext plus Prefill-URL fuer eine Quelle.

    PBP sendet NICHTS. Der Mensch sieht den Text im Dialog und schickt
    ihn im GitHub-Formular selbst ab — deshalb braucht PBP kein Token
    und kann nichts versehentlich veroeffentlichen.
    """
    from . import __version__
    from .services import quellen_meldung
    zeile = next((h for h in _db.get_scraper_health()
                  if h.get("scraper_name") == quelle), None)
    if not zeile:
        return JSONResponse({"error": "Quelle nicht gefunden"},
                            status_code=404)
    angebot = quellen_meldung.angebot(zeile, version=__version__)
    if not angebot:
        # `deprecated` ist eine Entscheidung, kein Defekt (#906).
        return JSONResponse(
            {"error": "Diese Quelle ist nicht meldbar",
             "grund": ("Abgeschaltete Quellen sind eine Entscheidung, "
                       "kein Defekt — eine Meldung darüber hätte "
                       "keinen Adressaten.")},
            status_code=409)
    return angebot


@app.get("/api/scraper-health")
def api_scraper_health():
    """Return per-scraper health status for dashboard display."""
    return {"scrapers": _db.get_scraper_health()}


@app.post("/api/scraper-health/{name}/toggle")
async def api_toggle_scraper(name: str, request: Request):
    """Activate or deactivate a scraper."""
    data = await request.json()
    active = data.get("active", True)
    _db.toggle_scraper(name, active)
    return {"status": "ok", "scraper": name, "active": active}


# v1.7.0-beta.33 (#590 Aufgabe C): Auto-Reactivate-Mechanik

@app.get("/api/scraper-health/probes-due")
def api_scraper_probes_due():
    """Liefert die Scraper, deren Auto-Reactivate-Probe-Run faellig ist."""
    return {"due": _db.get_scrapers_due_for_probe()}


@app.post("/api/scraper-health/{name}/probe-result")
async def api_scraper_probe_result(name: str, request: Request):
    """Adapter meldet das Ergebnis eines Probe-Runs.

    Body: {"success": true|false, "hours": <optional>}
    Bei success=True wird der Scraper reaktiviert. Bei success=False
    wird die naechste Backoff-Stufe geplant (24h/48h/72h/168h).
    """
    data = await request.json()
    out = _db.schedule_scraper_probe(
        name,
        success=bool(data.get("success", False)),
        hours=data.get("hours"),
    )
    return {"status": "ok", **out}


@app.post("/api/scraper-health/{name}/retry-after")
async def api_scraper_retry_after(name: str, request: Request):
    """Adapter setzt Retry-After (HTTP 429) fuer einen Scraper.

    Body: {"retry_after": "2026-05-07T15:30:00"}
    """
    data = await request.json()
    ts = data.get("retry_after")
    if not ts:
        return JSONResponse({"error": "retry_after Pflicht"}, status_code=400)
    _db.set_scraper_retry_after(name, ts)
    return {"status": "ok", "scraper": name, "retry_after": ts}


# === Privacy / Data Info (v1.4.0, #287) ===

@app.get("/api/privacy-info")
def api_privacy_info():
    """Return data storage locations and statistics for privacy page."""
    import sys
    from .database import get_data_dir

    data_dir = get_data_dir()
    db_path = data_dir / "pbp.db"

    storage = {
        "data_dir": str(data_dir),
        "db_path": str(db_path),
        "db_exists": db_path.exists(),
        "db_size_bytes": db_path.stat().st_size if db_path.exists() else 0,
        "platform": sys.platform,
    }

    # Count stored items
    profile = _db.get_profile()
    counts = {
        "profiles": len(_db.list_profiles()) if hasattr(_db, "list_profiles") else (1 if profile else 0),
        "jobs": len(_db.get_active_jobs(exclude_applied=False)),
        "applications": len(_db.get_applications()),
        "documents": len(profile.get("documents", [])) if profile else 0,
    }

    # #1097: alle Ordner, die PBP im Datenordner anlegt — aus derselben
    # Liste wie die DSGVO-Loeschung. Vorher standen hier vier von zehn.
    from .services import datenordner
    subdirs = {}
    for eintrag in datenordner.INHALT:
        if eintrag["art"] != "ordner":
            continue
        sub = data_dir / eintrag["name"]
        anzahl = len(list(sub.glob("*"))) if sub.exists() else 0
        subdirs[eintrag["name"]] = {"path": str(sub), "file_count": anzahl,
                                    "was": eintrag["was"]}

    return {
        "storage": storage,
        "counts": counts,
        "subdirs": subdirs,
        # H25 (#1087 G5): bis v1.7.134 stand hier "an Claude nur Prompts
        # per Kopieren" — tatsaechlich uebergeben die Werkzeuge Volltexte,
        # Adresse und Geburtsdatum. Die Anzeige sagt jetzt, was geschieht.
        "data_flow": _datenfluss(),
    }


def _datenfluss() -> dict:
    """Wohin Daten gehen — eine Quelle fuer Dashboard und Doku (H25)."""
    from .services.datenschutz import datenfluss
    # #1236: nur wenn der Mensch eine Aufgabe fuer die Anthropic-API freigegeben hat, steht hier eine vierte Zeile
    return datenfluss(_db)


@app.delete("/api/privacy-delete-all")
async def api_privacy_delete_all(request: Request):
    """DSGVO-Loeschung — der alte Weg, dieselbe Mechanik (#1025).

    Seit v1.7.85 ruft er `_dsgvo_loeschen()` auf, also genau das, was
    auch `POST /api/danger/leeren` im Modus `dsgvo` tut. Vorher stand
    die Loeschung hier ein zweites Mal im Code; dass zwei Wege
    dieselbe Sache verschieden machen, ist der Befund, aus dem dieses
    Issue entstanden ist.

    Beide Bestaetigungsworte gelten: `LOESCHEN` ist das Wort der neuen
    Gefahrenzone, `ALLES_LOESCHEN` das bisherige. Das aeltere
    abzuschaffen waere eine Aenderung am Vertrag, um die niemand
    gebeten hat.
    """
    data = await request.json()
    if data.get("confirm") not in ("LOESCHEN", "ALLES_LOESCHEN"):
        return JSONResponse(
            {"error": "Bestätigung fehlt (confirm: LOESCHEN)"},
            status_code=400
        )
    erg = await _dsgvo_loeschen()
    if erg["status"] == "abgelehnt":
        return JSONResponse(erg, status_code=409)
    # Der alte Schluessel bleibt, damit bestehende Aufrufer nicht
    # brechen. `status` meldet eine teilweise Loeschung nicht als Erfolg
    # (#1097, #997).
    return {"status": erg["status"], "deleted": erg["deleted"],
            "nicht_geloescht": erg["nicht_geloescht"],
            "message": erg["message"]}


# === Export Package (v1.4.0, #289) ===

@app.get("/api/export-package")
def api_export_package():
    """Create a ZIP package with all user data."""
    import shutil
    import tempfile
    import zipfile
    from .database import get_data_dir

    data_dir = get_data_dir()
    db_path = data_dir / "pbp.db"

    if not db_path.exists():
        return JSONResponse({"error": "Keine Daten vorhanden"}, status_code=404)

    tmp = tempfile.mkdtemp()
    zip_name = f"pbp_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
    zip_path = Path(tmp) / zip_name

    try:
        import sqlite3
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            # Database (SQLite backup for consistency)
            backup_path = Path(tmp) / "pbp.db"
            src = sqlite3.connect(str(db_path))
            dst = sqlite3.connect(str(backup_path))
            src.backup(dst)
            dst.close()
            src.close()
            zf.write(backup_path, "pbp.db")

            # Documents - v1.8.5 (#1350): auch die Unterordner. Die Dokumente
            # liegen in dokumente/<Profil>/; die Schleife ueber die oberste
            # Ebene packte sie nie, Lebenslaeufe, Zeugnisse und Anschreiben
            # fehlten im "Komplett"-Export.
            doc_dir = data_dir / "dokumente"
            gepackt, uebersprungen = 0, []
            if doc_dir.exists():
                for f in sorted(doc_dir.rglob("*")):
                    if not f.is_file():
                        continue
                    rel = f.relative_to(doc_dir).as_posix()
                    try:
                        zf.write(f, f"dokumente/{rel}")
                        gepackt += 1
                    except OSError as exc:  # gesperrt oder ohne Zugriff
                        uebersprungen.append(rel)
                        logger.warning("Export: %s uebersprungen (%s)", rel, exc)

            # README - Anleitung wie in der Installationsanleitung der Releases
            zeilen = [
                "PBP Export-Paket",
                "================",
                "",
                "Inhalt:",
                "  - pbp.db: Deine Datenbank (Profile, Stellen, Bewerbungen)",
                f"  - dokumente/: Deine Dokumente ({gepackt} Dateien, samt Unterordnern je Profil)",
                "",
                "Auf einem neuen Rechner einspielen:",
                "  1. PBP installieren: Windows INSTALLIEREN.bat, macOS INSTALLIEREN.command,",
                "     Linux installer/install.sh (Anleitung: Wiki > Installation).",
                "  2. PBP und Claude Desktop ganz beenden.",
                "  3. Deinen Datenordner suchen:",
                "       Windows:       %LOCALAPPDATA%\\BewerbungsAssistent\\data",
                "       macOS / Linux: ~/.bewerbungs-assistent",
                "  4. Dort pbp.db durch die Datei aus diesem Paket ersetzen und den Ordner",
                "     dokumente samt Unterordnern hineinkopieren.",
                "  5. PBP starten.",
            ]
            if uebersprungen:
                zeilen += ["", f"ACHTUNG: {len(uebersprungen)} Datei(en) waren gesperrt und fehlen in diesem Paket:"]
                zeilen += [f"  - {n}" for n in uebersprungen[:20]]
                zeilen += ["  Schließe Programme, die sie offen halten, und exportiere noch einmal."]
            zf.writestr("README.txt", "\n".join(zeilen) + "\n")

        # Leseprobe (Regel 8g): das Paket wird geoeffnet und gezaehlt, bevor es
        # angeboten wird.
        with zipfile.ZipFile(zip_path) as probe:
            if probe.testzip() is not None:
                raise OSError("Das Export-Paket ist beschädigt.")
            im_paket = sum(1 for n in probe.namelist() if n.startswith("dokumente/"))
        if im_paket != gepackt:
            raise OSError(f"Im Export-Paket fehlen Dokumente ({im_paket} statt {gepackt}).")

        # v1.7.145: der Ordner mit der vollstaendigen Datenbankkopie wurde nie
        # geloescht und blieb bei jedem Export im Temp-Ordner liegen. Die Datei
        # wird nach dem Senden gebraucht, also raeumt eine Hintergrundaufgabe
        # NACH der Antwort auf.
        from starlette.background import BackgroundTask
        return FileResponse(str(zip_path), filename=zip_name, media_type="application/zip",
                            background=BackgroundTask(shutil.rmtree, tmp, ignore_errors=True))
    except Exception as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        logger.error("Export failed: %s", exc)
        return JSONResponse({"error": str(exc)}, status_code=500)


DASHBOARD_PORT = int(os.environ.get("BA_DASHBOARD_PORT", "8200"))

def _cleanup_stale_jobs(db):
    """Startup-Bereinigung: Alte stuck Background-Jobs auf 'fehler' setzen (#155)."""
    try:
        conn = db.connect()
        rows = conn.execute(
            "SELECT id, job_type, params, status, updated_at, created_at FROM background_jobs "
            # #1107: 'laeuft' schrieb bis v1.7.139 nur der Lernlauf.
            "WHERE status IN ('running', 'pending', 'laeuft')"
        ).fetchall()
        # #1118: zeitzonenfest — vorher endete jeder Vergleich im
        # TypeError, und ein toter Lauf ueberlebte jeden Neustart.
        from .services.hintergrund_alter import veraltet
        cleaned = 0
        for row in rows:
            job = dict(row)
            job.setdefault("status", "running")
            if veraltet(job, mindestens_sek=3600):
                db.update_background_job(
                    job["id"], "fehler",
                    message="Startup-Bereinigung: Job war beim Neustart noch als laufend markiert")
                cleaned += 1
        if cleaned:
            logger.info("Startup: %d veraltete Background-Jobs bereinigt", cleaned)
    except Exception as exc:
        logger.warning("Startup-Bereinigung fehlgeschlagen: %s", exc)


def start_dashboard(db_instance, port: int = None):
    """Start the dashboard web server (called from background thread).

    Port priority: port argument > BA_DASHBOARD_PORT env var > 8200
    """
    global _db
    _db = db_instance
    _cleanup_stale_jobs(db_instance)
    # #1130: Reste einer fehlgeschlagenen oder abgebrochenen Komponenten-
    # Installation weg; nach den toten Jobs, damit ein abgestuerzter Lauf
    # das Aufraeumen nicht blockiert.
    try:
        from .services import components as _komponenten
        _komponenten.setup_reste_entfernen(db_instance)
    except Exception as exc:
        logger.warning("Komponenten-Aufraeumen uebersprungen: %s", exc)
    # v1.7.0-beta.94 (#677/#678): Hintergrund-Automatik (Lernen + interne
    # Jobsuche nach Intervall). Hier gestartet, weil _db gesetzt ist und es
    # die EINE Instanz mit Dashboard ist (kein Doppel-Lauf).
    try:
        from .services.automatik_scheduler import start_automatik_scheduler
        start_automatik_scheduler(db_instance)
    except Exception as exc:
        logger.warning("Automatik-Scheduler konnte nicht starten: %s", exc)
    # #1093: Auto-Update — Reste weg, Start melden, Zeitgeber. Ohne Installer-Layout tut es nichts.
    try:
        from .services.auto_update import lauf as _auto_update
        _auto_update.beim_start(db_instance)
    except Exception as exc:
        logger.warning("Auto-Update-Start uebersprungen: %s", exc)
    # #1001: Ollama auf Wunsch mitstarten — derselbe Aufruf wie im
    # MCP-Startweg (server.py). Vorgabe AUS.
    try:
        from .services import ollama_start
        ollama_start.beim_start(db_instance)
    except Exception as exc:
        logger.warning("Ollama-Autostart uebersprungen: %s", exc)
    use_port = port or DASHBOARD_PORT
    logger.info("Dashboard startet auf http://localhost:%d", use_port)
    import uvicorn
    # #1086: Ollama auf Wunsch mit beenden. atexit fuer ein Ende ohne
    # Rueckkehr aus uvicorn, der Aufruf danach fuer das normale Ende —
    # `beim_beenden` laeuft je Prozess hoechstens einmal.
    import atexit
    from .services import ollama_start as _ollama_start
    atexit.register(_ollama_start.beim_beenden, db_instance)
    try:
        uvicorn.run(app, host="127.0.0.1", port=use_port, log_level="warning")
    finally:
        try:
            _ollama_start.beim_beenden(db_instance)
        except Exception as exc:
            logger.warning("Ollama-Stop beim Beenden uebersprungen: %s", exc)


def _generate_dashboard_error_html(message: str, details: str = "", hint: str = "") -> str:
    """Generate a standalone error page when dashboard frontend is unavailable."""
    message = escape(message)
    details = escape(details)
    hint = escape(hint)
    details_block = f"<p><strong>Details:</strong> {details}</p>" if details else ""
    hint_block = f"<p><strong>Hinweis:</strong> {hint}</p>" if hint else ""
    return f"""<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>PBP Dashboard-Fehler</title>
<style>
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
body {{
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
    background: #0f172a;
    color: #e2e8f0;
    min-height: 100vh;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 24px;
}}
.card {{
    width: min(760px, 100%);
    background: #111827;
    border: 1px solid #334155;
    border-radius: 12px;
    padding: 24px;
}}
h1 {{ color: #f87171; font-size: 1.4rem; margin-bottom: 12px; }}
p {{ margin: 8px 0; line-height: 1.5; color: #cbd5e1; }}
code {{
    display: inline-block;
    background: #0b1220;
    border: 1px solid #243043;
    border-radius: 6px;
    padding: 2px 6px;
    color: #93c5fd;
}}
</style>
</head>
<body>
<main class="card" role="alert" aria-live="assertive">
  <h1>Dashboard-Fehler</h1>
  <p>{message}</p>
  {details_block}
  {hint_block}
</main>
</body>
</html>"""

