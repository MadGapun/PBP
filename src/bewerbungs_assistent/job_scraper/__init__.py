"""Job Scraper Module — Multi-source job search engine.

Provides SOURCE_REGISTRY for all available job sources,
dynamic keyword building from DB criteria, and the run_search orchestrator.

v1.7.0-beta.50 (#624 Phase 1): Zentrale HTTP-Helper. Bisher hat jeder
Scraper sein eigenes _HEADERS-Dict + Timeout + httpx-Setup definiert
(5 verschiedene User-Agent-Strings, Timeouts 12-30s, kein einheitliches
Retry-Pattern). Neue Helpers:

- PBP_USER_AGENT — einheitlicher UA mit Kontakt-URL
- make_session(content_type, timeout, ...) — vorkonfigurierter httpx.Client
- with_retry(...) — Decorator fuer transient-error-Retry mit exponential backoff

Migration in einzelnen Scrapern erfolgt schrittweise (siehe #624 Phase 1).
"""

import functools
import hashlib
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed, TimeoutError as FuturesTimeoutError
from typing import Callable, Optional
from urllib.parse import quote

import httpx

from ..services.scraper_classifier import (
    classify_scraper_error,
    klasse_fuer_http_status,
    ERROR_CLASS_SERVER_WEG,
    ERROR_CLASS_KAPUTT,
    lauf_grund,
)

logger = logging.getLogger("bewerbungs_assistent.scraper")


# === Zentrale HTTP-Konstanten + Helpers (#624 Phase 1) ============

PBP_VERSION = "1.7"  # Major.Minor — bei jedem Major-Bump anpassen
PBP_USER_AGENT = (
    f"PBP-Bewerbungs-Assistent/{PBP_VERSION} "
    "(+https://github.com/MadGapun/PBP)"
)

_ACCEPT_HEADERS = {
    "json": "application/json",
    "rss": "application/rss+xml, application/xml;q=0.9",
    "xml": "application/xml, text/xml;q=0.9",
    "html": "text/html,application/xhtml+xml",
    "any": "*/*",
}

DEFAULT_TIMEOUT = 15.0


def make_session(
    content_type: str = "json",
    timeout: float = DEFAULT_TIMEOUT,
    extra_headers: Optional[dict] = None,
    user_agent: Optional[str] = None,
    follow_redirects: bool = True,
) -> httpx.Client:
    """Liefert einen vorkonfigurierten httpx.Client mit PBP-Standards.

    Verwendung:
        with make_session(content_type="json") as client:
            r = client.get(url)

    Args:
        content_type: 'json' (Default), 'rss', 'xml', 'html', 'any'
        timeout: Request-Timeout in Sekunden (Default 15)
        extra_headers: zusaetzliche/ueberschreibende Header
        user_agent: Override fuer User-Agent (sonst PBP_USER_AGENT)
        follow_redirects: Default True (httpx ist sonst False)
    """
    headers = {
        "User-Agent": user_agent or PBP_USER_AGENT,
        "Accept": _ACCEPT_HEADERS.get(content_type, _ACCEPT_HEADERS["any"]),
    }
    if extra_headers:
        headers.update(extra_headers)
    return httpx.Client(
        headers=headers,
        timeout=timeout,
        follow_redirects=follow_redirects,
    )


# Status-Codes die als transient gelten und Retry rechtfertigen
_RETRY_STATUS_CODES = frozenset({500, 502, 503, 504, 429})


def with_retry(
    max_attempts: int = 3,
    backoff_base: float = 2.0,
    retry_status: frozenset = _RETRY_STATUS_CODES,
):
    """Decorator: wiederholt eine HTTP-Funktion bei transienten Fehlern.

    Erkennt:
    - HTTP-Status in retry_status (Default 500/502/503/504/429)
    - httpx.TransportError (Connection-Probleme)
    - httpx.TimeoutException

    Backoff: exponential. Bei 429 mit Retry-After-Header wird der hoehere
    Wert genommen.

    Die dekorierte Funktion muss eine httpx.Response zurueckgeben.
    """
    def deco(fn: Callable):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            last_exc = None
            for attempt in range(max_attempts):
                try:
                    resp = fn(*args, **kwargs)
                    if (isinstance(resp, httpx.Response)
                            and resp.status_code in retry_status):
                        wait = backoff_base * (2 ** attempt)
                        if resp.status_code == 429:
                            ra = resp.headers.get("Retry-After")
                            try:
                                wait = max(wait, float(ra)) if ra else wait
                            except (TypeError, ValueError):
                                pass
                        if attempt < max_attempts - 1:
                            logger.debug(
                                "Retry %d/%d nach Status %d (wait %.1fs)",
                                attempt + 1, max_attempts, resp.status_code, wait
                            )
                            time.sleep(wait)
                            continue
                    return resp
                except (httpx.TransportError, httpx.TimeoutException) as exc:
                    last_exc = exc
                    if attempt < max_attempts - 1:
                        wait = backoff_base * (2 ** attempt)
                        logger.debug(
                            "Retry %d/%d nach %s (wait %.1fs)",
                            attempt + 1, max_attempts, type(exc).__name__, wait
                        )
                        time.sleep(wait)
                        continue
                    raise
            if last_exc:
                raise last_exc
            return None
        return wrapper
    return deco


# ── Source Registry ─────────────────────────────────────────────
# Describes all available sources. active_sources in settings DB
# controls which ones are actually used (default: none).

#: v1.7.122 (#1066): Quellen, die es nicht mehr gibt — und warum.
#:
#: `deprecated` hat fuer Monster nicht gereicht: die Quelle war seit
#: #653 (beta.77) so markiert, wurde aber weiter als Browser-Quelle
#: angeboten, bekam ein eigenes Zeitbudget, stand im Claude-Handoff
#: (#1049) und bekam mit #1060 sogar noch einen neuen Kartentext. Der
#: Mensch sah also eine waehlbare Quelle und einen kopierbaren Prompt
#: fuer eine Seite ohne Stellen. Gemeldet am 21.09.2026, nachgemessen:
#: monster.de antwortet mit 302 auf monster.com/de/, dort gibt es nur
#: noch Werbung fuer einen Lebenslauf-Generator, und das Onboarding
#: fragt nach einer US-Arbeitserlaubnis.
#:
#: Ein Eintrag hier heisst: aus der Registry raus, aber nicht vergessen.
#: Die Liste traegt den Grund, damit der naechste Fall (StepStone ist
#: der Kandidat) nicht wieder als Sonderfall geloest wird — und damit
#: eine gespeicherte Auswahl den Eintrag nicht stumm behaelt (#1039).
ENTFERNTE_QUELLEN = {
    "monster": {
        "name": "Monster",
        "entfernt_am": "2026-09-21",
        "grund": ("monster.de leitet auf monster.com/de/ um; dort gibt es "
                  "keine deutschen Stellenanzeigen mehr, und ein Profil "
                  "dort wird US-Arbeitgebern gezeigt."),
        "ersatz": "jobspy_indeed",
        "seit_issue": "#653",
    },
    # #1486: seit #1159 (02.10.2026) als defekt gefuehrt - python-jobspy liest Google nicht mehr, die Treffer kommen
    # erst mit JavaScript. Im Browser funktioniert Google Jobs ueber `google_jobs`. Alte Stellen mit dieser Quelle
    # bleiben lesbar (Anzeigename im Frontend) und gelten weiter als Google-Treffer (`google_angaben.ist_google_quelle`).
    "jobspy_google": {
        "name": "Google Jobs (via JobSpy)",
        "entfernt_am": "2026-12-15",
        "grund": ("python-jobspy liest Google Jobs nicht mehr: Google liefert die Stellen erst im Browser "
                  "nach (JavaScript), jede automatische Abfrage endete seit Oktober 2026 ohne Treffer."),
        "ersatz": "google_jobs",
        "seit_issue": "#1159",
    },
}

SOURCE_REGISTRY = {
    # ── Schnelle Quellen (HTTP/API, parallel, < 10s) ──────────────
    "bundesagentur": {
        "name": "Bundesagentur für Arbeit",
        "beschreibung": "Öffentliche Jobbörse der Arbeitsagentur. Grösstes deutsches Stellenportal.",
        "methode": "REST API",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
    },
    "hays": {
        "name": "Hays",
        "beschreibung": "Personaldienstleister mit eigenem Stellenportal. Schwerpunkt Engineering & IT.",
        "methode": "Sitemap + JSON-LD",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
    },
    "freelance_de": {
        # v1.7.19 (#927): live geprueft, kein automatischer Weg.
        # v1.7.107 (B53, gemessen 14.09.2026): die Stichwort-Seiten liefern
        # 20 Projektkarten je Seite mit Firma, Ort und Datum. Der Adapter
        # fiel auf Kategorieseiten mit zwei Karten zurueck und holte die
        # Detailseite JEDES Projekts, bis die Zeitgrenze griff.
        "name": "freelance.de",
        "beschreibung": "Projektbörse für Freelancer und IT-Projekte. Grosse Auswahl an Projekten in DACH.",
        "methode": "Stichwort-Seiten (HTML)",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
    },
    "ingenieur_de": {
        "name": "ingenieur.de (VDI)",
        "beschreibung": "Engineering-Jobbörse des VDI. Spezialisiert auf Ingenieur- und Technik-Stellen.",
        "methode": "HTML Scraping",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
        # #653 (B12, beta.77): URL-Migration — neue Job-Subdomain jobs.ingenieur.de.
        # Alte URL `/jobs/` ist seit 2026-04-25 dauerhaft 404. Scraper-Code in
        # `ingenieur_de.py` muss auf die neue Subdomain umgestellt werden.
        "url_aktualisiert_am": "2026-06-01 (Issue #653)",
        "manueller_fallback": "https://jobs.ingenieur.de/ (im Browser oder über die Claude-Erweiterung öffnen)",
    },
    "heise_jobs": {
        "name": "Heise Jobs",
        "beschreibung": "IT-Stellenmarkt von Heise Verlag. Starke IT/Admin-Community.",
        "methode": "HTML Scraping + JSON-LD",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
        # #500: SSR-HTML enthaelt nur Kategorie-Links, keine Stellen.
        # v1.7.107 (B53): Korrektur zu v1.7.106 — die 60 Links der Startseite
        # sind SEO-Linklisten, keine Stellen. Die Treffer kommen nur im Browser.
        "defekt": True,
        "defekt_grund": "Erneut gemessen 14.09.2026: die Suchtreffer lädt jobs.heise.de erst im Browser nach. Ohne Browser liefert die Suchseite eine leere Hülle, und die Datenroute der Seite antwortet mit HTTP 500 — auch mit nachgestelltem Formular-Ablauf. Die 60 Links der Startseite, die v1.7.106 als Stellenkarten nannte, sind Linklisten. Im Browser funktioniert die Suche: der Weg über die Claude-Erweiterung.",
        "manueller_fallback": "https://jobs.heise.de/search?q=<Begriff> im Browser oder über die Claude-Erweiterung",
    },
    "gulp": {
        "name": "GULP",
        "beschreibung": "Top IT/Engineering Freelance-Projektbörse. Grosse Auswahl an IT-Projekten.",
        "methode": "JSON-API (Projektsuche)",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
        # #500: Live-Test 2026-04-25 — alle bekannten Such-URLs HTTP 404.
        # v1.7.12 (#812/B34, live 11.08.): Projektliste liefert 200 mit
        # 9-KB-SPA-Huelle, die im Adapter hinterlegte JSON-API antwortet 404.
        # v1.7.106 (B53, live 14.09.2026): die App holt ihre Treffer ueber
        # eine offene Such-Schnittstelle (POST .../projects/search), ohne
        # Anmeldung — gefunden im Netzwerk-Mitschnitt des Browsers, nicht
        # im Bundle. Die Quelle liefert wieder; der Handoff bleibt als
        # zweiter Weg.
        "handoff_verfuegbar": True,
        "manueller_fallback": "quelle_handoff('gulp') — öffnet die Projektsuche im Browser",
    },
    "solcom": {
        # #1499 (31.12.2026): die Projektliste antwortet wieder mit HTTP 403 (am 15.12.2026 war sie offen, #1478).
        "defekt": True,
        "defekt_grund": "Die Projektliste weist automatische Abrufe wieder ab (HTTP 403, gemessen 31.12.2026; am 15.12.2026 war sie noch offen). Im Browser lädt sie normal.",
        "manueller_fallback": "Im Browser oder über die Claude-Erweiterung suchen und Treffer mit stelle_manuell_anlegen übernehmen",
        "name": "SOLCOM",
        "beschreibung": "IT + Engineering Projektportal. Personaldienstleister für IT-Projekte.",
        "methode": "Projektliste (HTML), ein Abruf je Lauf, Abgleich mit deinen Suchbegriffen",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
        # #653 (B12, beta.77): Bot-Schutz der Seite seit 2026-04-25, nur im Browser.
        # #1435 (24.11.2026): die neue Projektliste antwortete weiter mit HTTP 403.
        # #1478 (15.12.2026, gemessen): die Projektliste antwortet automatischen
        # Abrufen mit HTTP 200 und traegt alle rund 270 Projekte in einer Seite;
        # robots.txt erlaubt den Pfad. Wieder automatisch, siehe solcom.py.
        # `repariert_am`: eine von der Automatik abgeschaltete Zeile bekommt nach
        # diesem Datum einen Probelauf (quellen_einteilen) - sonst bliebe die
        # Reparatur wirkungslos, wie nach #1435 geschehen.
        "repariert_am": "2026-12-15",
        "handoff_verfuegbar": True,
        "manueller_fallback": "quelle_handoff('solcom') — öffnet die SOLCOM-Projektliste im Browser",
    },
    "stellenanzeigen_de": {
        "name": "Stellenanzeigen.de",
        "beschreibung": "Grosses deutsches Jobportal mit 3.2 Mio. Besuchern/Monat.",
        "methode": "HTML Scraping + JSON-LD",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
    },
    "adzuna": {
        "name": "Adzuna",
        "beschreibung": (
            "Aggregator-Jobsuche mit 19-Länder-Abdeckung. REST-API, "
            "deutsche Stellen, kostenlose Registrierung auf developer.adzuna.com. "
            "Liefert Aggregations-Coverage ähnlich Bundesagentur."
        ),
        "methode": "REST-API (JSON)",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
        # #654 (B17, beta.77): User muss app_id + app_key in Settings tragen.
        "api_key_erforderlich": True,
        "api_key_settings": ["adzuna_app_id", "adzuna_app_key"],
        "registrierungs_url": "https://developer.adzuna.com/",
    },
    "jobware": {
        # #1499 (31.12.2026): jede Suchanfrage bekommt HTTP 403 vom Server; letzte Stelle im Bestand vom 09.12.2026.
        # robots.txt sperrt KI-Crawler ausdruecklich. Eine andere Kennung kaeme durch - das waere ein Umgehen
        # der Sperre, deshalb bewusst nicht.
        "defekt": True,
        "defekt_grund": "Der Server weist automatische Suchanfragen ab (HTTP 403, gemessen 31.12.2026). Im echten Browser lädt die Suche normal — der Weg über die Claude-Erweiterung funktioniert.",
        "manueller_fallback": "Im Browser oder über die Claude-Erweiterung suchen und Treffer mit stelle_manuell_anlegen übernehmen",
        "name": "Jobware",
        "beschreibung": "Premium-Jobportal für Spezialisten und Führungskräfte.",
        "methode": "HTML Scraping + JSON-LD",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
    },
    "ferchau": {
        # v1.7.19 (#925): wiederhergestellt — der Adapter suchte JSON-LD
        # im DOM, die Stellendaten liegen im SSR-Hydration-Payload.
        # Liefert wieder 25 Stellen je Abruf, alle mit Detail-URL und
        # echter Gehaltsspanne (live verifiziert 18.08.2026). War im
        # Registry nie deprecated, aber in der DB auto-deaktiviert.
        "name": "FERCHAU",
        "beschreibung": "Engineering & IT Personaldienstleister. Grosser Footprint in Engineering.",
        "methode": "HTML Scraping + JSON-LD",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
        # #653 (B12, beta.77): URL-Migration zu touch.ferchau.com Karriere-
        # Plattform. Vermutlich SPA mit eigenem JSON-Endpoint. Erstmal HTML-
        # Scraping versuchen, ggf. Playwright-Update in B18.
        "url_aktualisiert_am": "2026-06-01 (Issue #653)",
        "manueller_fallback": "https://touch.ferchau.com/de/de?type=3 (im Browser oder über die Claude-Erweiterung)",
    },
    "kimeta": {
        "name": "Kimeta",
        "beschreibung": "Deutscher Job-Aggregator. Bündelt Stellen aus vielen Quellen.",
        "methode": "Handoff (Suche im Browser öffnen, kein automatischer Abruf)",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
        # v1.7.12 (#810/B32): SCRAPING EINGESTELLT — robots.txt untersagt
        # es fuer alle Bots ausser namentlich gelisteten Suchmaschinen
        # ('User-agent: *' -> 'Disallow: /', geprueft 11.08.2026). Kein
        # Defekt, keine Reparatur: die Quelle bleibt ueber den Handoff
        # nutzbar (quelle_handoff oeffnet die Suche im Browser).
        "deprecated": True,
        # #1478 (15.12.2026 erneut gelesen): weiter 'User-agent: *' -> 'Disallow: /'.
        # Im Browser liefert die Seite je Begriff und Ort (/jobs-<begriff>-in-<ort>) Karten.
        "deprecated_grund": "robots.txt untersagt automatisierten Abruf (erneut gelesen 15.12.2026) — im Browser liefert die Seite je Begriff und Ort",
        "handoff_verfuegbar": True,
        "manueller_fallback": "quelle_handoff('kimeta', <Suchbegriff>, <Ort>) — öffnet die Kimeta-Seite zu Begriff und Ort im Browser",
    },
    # ── JobSpy-basierte Quellen (#490, schnell, API-Scrapes via python-jobspy) ──
    "jobspy_linkedin": {
        "name": "LinkedIn (via JobSpy)",
        "beschreibung": "LinkedIn-Stellen über die Open-Source-Bibliothek python-jobspy (MIT). "
                         "Kein Login, keine API-Keys, kein Browser nötig.",
        "methode": "python-jobspy",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
        "warnung": "LinkedIn rate-limitet ab ca. Seite 10 pro IP — bei 429 wird die Site übersprungen.",
        "beta": True,
    },
    "jobspy_indeed": {
        "name": "Indeed.de (via JobSpy)",
        "beschreibung": "Indeed-Stellen über die Open-Source-Bibliothek python-jobspy (MIT). "
                         "Deckt Indeed DE/EU stabil ab, inkl. Volltext.",
        "methode": "python-jobspy",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
        "beta": True,
    },
    "jobspy_glassdoor": {
        "name": "Glassdoor (via JobSpy)",
        "beschreibung": "Glassdoor-Stellen über python-jobspy (MIT). Liefert oft 0 — "
                         "Glassdoor blockiert API-Zugriffe häufig. Wird trotzdem mitversucht.",
        "methode": "python-jobspy",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
        "beta": True,
        "warnung": "Glassdoor blockiert API-Zugriffe häufig — niedrige Trefferquote erwartet.",
    },
    # ── Freie Aggregatoren ohne API-Key (#500) ──
    "arbeitnow": {
        "name": "Arbeitnow",
        "beschreibung": "Freier deutscher Job-Aggregator mit offener REST-API. "
                         "Schwerpunkt Tech/Remote, kein API-Key, 100 Stellen pro Seite.",
        "methode": "REST API",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
    },
    # ── #590 Aufgabe A: Universelle Quellen fuer ALLE Profil-Typen ──
    "personio": {
        "name": "Personio (DACH-Mittelstand)",
        "beschreibung": "Personio ist DACH-spezifischer ATS, im KMU sehr verbreitet. "
                         "Stellen quer durch alle Branchen + Skill-Level (Azubi bis "
                         "Geschäftsführer). Für Service/Pflege/Hotel/Einzelhandel "
                         "oft die einzige zentrale Quelle.",
        "methode": "Public XML-Feed (jobs.personio.de/xml)",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
    },
    "workable": {
        # v1.7.19 (#927): live geprueft, kein automatischer Weg.
        # v1.7.106 (B53, live 14.09.2026): die oeffentliche Stellensuche
        # hat eine JSON-Schnittstelle (jobs.workable.com/api/v1/jobs) mit
        # vollem Anzeigentext, Ort und Weiterblaettern. Die alte Widget-API
        # je Firma antwortet dagegen leer oder 404 — sie war der tote Weg.
        "name": "Workable (Public Postings)",
        "beschreibung": "Internationales Bewerbermanagement-System mit öffentlicher "
                         "Stellensuche über alle Kunden. Mid-Level breit gestreut, "
                         "auch nicht-Tech.",
        "methode": "Öffentliche Such-API",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
    },
    "meinestadt": {
        # v1.7.19 (#927): live geprueft, kein automatischer Weg.
        "defekt": True,
        "defekt_grund": "Bot-Block für automatische Abrufe: HTTP 403 auf Suchseite und RSS (18.08.2026, erneut gemessen 14.09.2026). Im echten Browser lädt die Suche normal — der Weg über die Claude-Erweiterung funktioniert.",
        "manueller_fallback": "Im Browser oder über die Claude-Erweiterung suchen und Treffer mit stelle_manuell_anlegen übernehmen",
        "name": "meinestadt.de (Regional)",
        "beschreibung": "Regionale DACH-Stellenseite mit Schwerpunkt Service-, Trade- "
                         "und Pflege-Berufe (Kassierer, Hotel, Gastro, Handwerk). "
                         "Schliesst die Lücke zu JobSpy/LinkedIn für nicht-Tech.",
        "methode": "RSS-Feed pro Stadt",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
    },
    # ── #590 Aufgabe B.5: Tech-Remote-Cluster ──
    "himalayas": {
        "name": "Himalayas (Remote)",
        # #996 (08.09.2026): "gute DACH-Abdeckung ueber country=DE-Filter"
        # stand hier und war falsch. Live gemessen: die API beachtet den
        # Parameter NICHT — 20 von 20 Treffern lagen ausserhalb des
        # DACH-Raums ("Remote (United States)", "Remote (Romania)", ...).
        # Eine Registry-Beschreibung, die eine Abdeckung behauptet, die
        # es nicht gibt, ist der Grund, warum die Quelle ueberhaupt
        # aktiviert wurde.
        "beschreibung": "Remote-only Job-Aggregator mit Schwerpunkt Tech, "
                         "GLOBAL. Der country=DE-Filter der API wirkt "
                         "nicht — gemessen 0 von 20 Treffern im DACH-Raum "
                         "(08.09.2026).",
        "regionen_fokus": "global",
        "regionen_befund": "0 von 20 Treffern im DACH-Raum (08.09.2026)",
        "methode": "REST API",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
    },
    "remotive": {
        "name": "Remotive (Remote)",
        "beschreibung": "Kuratierter Remote-Job-Aggregator, GLOBAL — viele "
                         "Treffer sind aber 'Worldwide' oder 'Europe' und "
                         "damit auch von hier bewerbbar. Public REST API "
                         "mit Suchstring-Parameter.",
        # #996: die vertraeglichste der drei Remote-Boersen.
        "regionen_fokus": "global",
        "regionen_befund": "14 von 17 Treffern DACH-tauglich (08.09.2026)",
        "methode": "REST API",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
    },
    "remoteok": {
        "name": "RemoteOK",
        "beschreibung": "Remote-only Aggregator (englischsprachig), GLOBAL. "
                         "Liefert komplette Stellenliste als JSON-Feed. "
                         "Schwerpunkt Tech/Marketing.",
        # #996: gemessen 08.09.2026 — die Quelle wertet `regionen` nicht
        # aus und liefert weltweit.
        "regionen_fokus": "global",
        "regionen_befund": "10 von 100 Treffern DACH-tauglich (08.09.2026)",
        "methode": "REST API (JSON-Feed)",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
    },
    # ── #590 Aufgabe B.4: Student-Cluster ──
    "praktikum_de": {
        # v1.7.19 (#927): live geprueft, kein automatischer Weg.
        # v1.7.107 (B53, gemessen 14.09.2026): der RSS-Feed ist entfernt; die
        # Suche laeuft ueber ein Formular mit Sitzung, die Detailseite traegt
        # JobPosting-Microdata. Fuer Senior-Profile ohne Treffer-Erwartung.
        "name": "Praktikum.de",
        "beschreibung": "Grösste DACH-Plattform für Praktika und Werkstudenten-"
                         "Stellen. Suche über das Formular der Seite.",
        "methode": "Suchformular (HTML)",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
    },
    "studentjob": {
        "name": "StudentJob.de",
        "beschreibung": "Studentenjobs und Werkstudentenstellen in DACH. "
                         "Public RSS-Feed.",
        "methode": "RSS",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
        # #1435: der Feed ist weg (HTTP 404, gemessen 24.11.2026), die
        # Startseite lebt. Bis ein neuer Zugang gefunden ist, im Browser.
        "defekt": True,
        "defekt_grund": "Der RSS-Feed antwortet mit HTTP 404 (gemessen 24.11.2026); die Seite selbst ist im Browser erreichbar.",
        # #1478: im Browser-Auftrag nur fuer Profile, die Werkstudenten- oder Praktikumsstellen suchen.
        "nur_fuer_formen": ["werkstudent", "praktikum"],
        "manueller_fallback": "https://www.studentjob.de/ (im Browser oder über die Claude-Erweiterung)",
    },
    "berufsstart": {
        # #1499 (31.12.2026): die Seite leitet auf eine Liquidationsseite um, der Betreiber ist seit 01.12.2026
        # in Liquidation, der Geschaeftsbetrieb eingestellt. Der Feed liefert HTML statt RSS.
        "defekt": True,
        "defekt_grund": "Das Portal ist eingestellt: der Betreiber ist seit 01.12.2026 in Liquidation, die Suche zeigt keine Stellen mehr (gemessen 31.12.2026).",
        "manueller_fallback": "Für Einstiegsstellen und Praktika: praktikum_de oder die Bundesagentur (Filter Praktikum/Trainee)",
        "name": "Berufsstart.de",
        "beschreibung": "Karriere-Einstieg für Studenten und Absolventen "
                         "(Trainee, Junior, Praktika, Direkteinstieg).",
        "methode": "RSS",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
    },
    # ── #590 Aufgabe B.3: Workday-DAX-Cluster ──
    "workday_dax": {
        # v1.7.19 (#927): live geprueft, kein automatischer Weg.
        "defekt": True,
        "defekt_grund": "Die hinterlegten Karriereseiten sind veraltet (erneut gemessen 14.09.2026): die Adressen lösen wieder auf, die Such-Schnittstelle antwortet aber bei allen zehn mit HTTP 422, und die Karriereseite leitet im Browser auf eine Workday-Fehlerseite. Die Technik lebt, die Liste nicht — nötig wären aktuelle Adressen je Firma.",
        "manueller_fallback": "Karriereseite der jeweiligen Firma direkt aufrufen; als Custom-Quelle hinterlegen (custom_quelle_hinzufuegen)",
        # #1478: auch im Browser kein Weg (die Karriereseiten fuehren auf eine Workday-Fehlerseite) - nicht in den
        # Browser-Auftrag. Das Wort "Browser" im Grund hatte die Quelle dort hineingebracht.
        "im_browser": False,
        "name": "Workday-DAX-Cluster",
        "beschreibung": "Public Workday-Career-Sites grosser DACH-Konzerne "
                         "(Siemens, SAP, Bosch, Continental, ZF, Schaeffler, "
                         "Knorr-Bremse, KraussMaffei, Heidelberg, Vitesco). "
                         "Erweiterbar via workday_firmen-Suchkriterium.",
        "methode": "Workday wd/cxs JSON-API",
        "login_erforderlich": False,
        "geschwindigkeit": "mittel",
    },
    "greenhouse": {
        "name": "Greenhouse Boards",
        # v1.7.96 (#811): die feste Liste ist eine Beispielauswahl, keine
        # Auswahl fuer den Nutzer — so steht es jetzt auch da.
        "beschreibung": "Greenhouse-Karriereseiten einzelner Firmen. Abgefragt werden "
                         "die Firmen aus deinem Bestand, die Greenhouse nutzen "
                         "(ats_firmen_verwalten), dazu eine feste Beispielliste. "
                         "Kein API-Key nötig.",
        "methode": "Public Job-Board-API",
        "login_erforderlich": False,
        "geschwindigkeit": "schnell",
    },
    # ── Langsame Quellen (Browser/Playwright, sequentiell, 30-180s) ──
    "stepstone": {
        "name": "StepStone",
        "beschreibung": "Grosses deutsches Jobportal für Fach- und Führungskräfte.",
        "login_erforderlich": False,
        # v1.7.17 (#906): laeuft faktisch nur ueber Claude-in-Chrome mit
        # eingeloggtem Konto — als aktive Hintergrund-Quelle sah sie nur so aus.
        "zugriffsart": "browser_login",
        "konto_url": "https://www.stepstone.de/registrieren",
        "login_hinweis": "StepStone-Konto empfohlen; Treffer via stelle_manuell_anlegen().",
        "geschwindigkeit": "langsam",
    },
    "freelancermap": {
        "name": "Freelancermap",
        "beschreibung": "Projektbörse für Freelancer und Selbstständige.",
        "methode": "HTML Scraping + Playwright Fallback",
        "login_erforderlich": False,
        "geschwindigkeit": "langsam",
        "warnung": "Nutzt bei Bedarf einen Browser als Fallback. Kann 30-60 Sekunden dauern.\nBei häufigen Timeouts: Lass Claude direkt auf freelancermap.de suchen.",
        "beta": True,
    },
    "indeed": {
        # #1499 (31.12.2026): Indeed zeigt auch dem unsichtbaren Browser „Anfrage blockiert“ (HTTP 403).
        # Ueber JobSpy liefert Indeed weiter.
        "defekt": True,
        "defekt_grund": "Indeed sperrt den automatischen Browser („Anfrage blockiert“, HTTP 403, gemessen 31.12.2026). Indeed-Stellen kommen weiter über die Quelle „Indeed (via JobSpy)“.",
        "manueller_fallback": "Quelle „Indeed (via JobSpy)“ (jobspy_indeed) aktivieren oder im Browser über die Claude-Erweiterung suchen",
        "name": "Indeed",
        "beschreibung": "Grösste Jobsuchmaschine weltweit. Aggregiert Stellen aus vielen Quellen.",
        "login_erforderlich": False,
        "zugriffsart": "browser_login",
        "konto_url": "https://secure.indeed.com/account/register",
        "login_hinweis": "Ein Indeed-Konto verbessert die Treffer (Standort/Präferenzen).",
        "geschwindigkeit": "langsam",
        "doppelt_mit": "jobspy_indeed",
    },
    # ── Manuelle Quellen (Claude-in-Chrome, nicht automatisiert) ──
    "linkedin": {
        "name": "LinkedIn",
        "beschreibung": "LinkedIn-Jobsuche über die interne Voyager-API im eingeloggten Browser.",
        "methode_zusatz": "Voyager-API",
        "login_erforderlich": True,
        "zugriffsart": "browser_login",
        "konto_url": "https://www.linkedin.com/signup",
        "login_hinweis": "LinkedIn-Konto nötig und im Browser eingeloggt — HTTP von aussen blockt LinkedIn zuverlässig, Requests aus dem eingeloggten Tab laufen durch.",
        # v1.7.42 (#919): NICHT mehr 'veraltet'. Der Playwright-Weg ist
        # tot (Erfolgsrate 0 % seit April 2026), der Voyager-Weg wurde am
        # 17.08.2026 vollstaendig durchgespielt: 511 Rohtreffer, 59
        # Volltexte, 3 uebernommene Stellen. BEWUSST dieselbe Quellen-ID
        # statt eines zweiten Eintrags 'linkedin_voyager' — sonst zerfaellt
        # die Lauf-Historie einer Quelle, die es schon gibt, und
        # url_to_source zeigt weiterhin auf 'linkedin'.
        "beta": True,
        "geschwindigkeit": "manuell",
        "doppelt_mit": "jobspy_linkedin",
        "hinweis": "linkedin_lauf_plan() liefert Suchbegriffe und Browser-Skripte, linkedin_treffer_uebernehmen() schreibt die Ernte nach PBP. Ohne Login: Status 'wartet_auf_login' — die Quelle wird NICHT deaktiviert.",
        "manueller_fallback": "linkedin_lauf_plan() — der erprobte Weg über die Voyager-API",
    },
    "xing": {
        "name": "XING",
        "beschreibung": "XING-Suche über die Claude-Erweiterung im Browser (manuell, nicht automatisiert).",
        "login_erforderlich": True,
        "zugriffsart": "browser_login",
        "konto_url": "https://www.xing.com/signup",
        "login_hinweis": "XING-Konto nötig und im Browser eingeloggt — sonst sind Suchergebnisse stark beschnitten.",
        "veraltet": True,
        "beta": True,
        "geschwindigkeit": "manuell",
        "hinweis": "Automatische Suche deaktiviert. Treffer über die Claude-Erweiterung suchen und mit stelle_manuell_anlegen() übernehmen.",
    },
    "jobtic": {
        "name": "jobtic",
        "beschreibung": "Marktplatz für IT-Projekte und Freelancer (jobtic GmbH): Projekte mit Ort, Remote-Anteil, "
                         "Auslastung und Skills. Läuft manuell über den eigenen, angemeldeten Browser.",
        # #1189 (B78): wie XING und StepStone eine Browser-Quelle - die Sitzung liegt im eigenen Chrome, PBP kennt
        # keine Zugangsdaten. `login_erforderlich` bleibt False: der Login-Knopf des Dashboards kennt nur den alten
        # Weg fuer LinkedIn und XING. `konto_noetig` laesst die Karte trotzdem "Konto nötig" sagen.
        # Gemessen am 11.10.2026: die Liste und die Beschreibungen sieht auch ein Gast; angemeldet kommt der
        # Ansprechpartner dazu, also das Bewerben. Die AGB (§ 5.2, § 5.3) untersagen automatisiertes Auslesen und die
        # Aufnahme von Kontaktdaten in fremde Datenbanken - siehe `auflagen`, die `services/quellen_auflagen` liest.
        "login_erforderlich": False,
        "konto_noetig": True,
        "zugriffsart": "browser_login",
        "konto_url": "https://jobtic.com/register",
        "login_hinweis": "Du brauchst ein eigenes jobtic-Konto und musst im Browser angemeldet sein — ohne Anmeldung "
                         "siehst du die Projekte, aber keine Ansprechpartner. Die Nutzungsbedingungen von jobtic "
                         "untersagen automatisiertes Auslesen: starte die Quelle nur von Hand und mit Maß.",
        "geschwindigkeit": "manuell",
        "beta": True,
        "handoff_verfuegbar": True,
        "hinweis": "Läuft nicht automatisch. quelle_handoff('jobtic', Begriff) liefert Such-URL und Auflagen, "
                   "Treffer kommen mit stelle_manuell_anlegen() nach PBP.",
        "manueller_fallback": "quelle_handoff('jobtic', Begriff) — öffnet die Projektsuche im eigenen Browser",
        "auflagen": {
            "kein_automatischer_abruf": True,
            "keine_kontaktdaten": True,
            "nur_auf_wunsch": True,
            "stellenart": "freelance",
            "max_seiten_je_begriff": 2,
            "hinweis": "Auflagen von jobtic (Nutzungsbedingungen § 5.2 und § 5.3): nur auf ausdrücklichen Wunsch des "
                       "Nutzers starten, je Suchbegriff höchstens zwei Ergebnisseiten lesen, Detailseiten nur bei "
                       "fachlichem Treffer öffnen, mit Pausen dazwischen. Nie übernehmen: Ansprechpartner, "
                       "Kontaktdaten und Freelancer-Profile. Als Firma nicht den Namen der einstellenden Person "
                       "eintragen; ist der Auftraggeber nicht genannt, steht dort „Nicht angegeben“. Den Text der "
                       "Projektbeschreibung als Beschreibung mitgeben, OHNE den Abschnitt mit Ansprechpartner, "
                       "Mailadresse und Telefon: PBP ruft die Seite nicht selbst ab und streicht Mailadressen und "
                       "Rufnummern aus dem Text.",
        },
    },
    "google_jobs": {
        "name": "Google Jobs (im Browser)",
        "beschreibung": "Grösster Aggregator für DE-Stellen — aggregiert StepStone, Jobware, "
                         "Stellenanzeigen.de und Firmenwebseiten. Läuft manuell über den "
                         "eingeloggten Browser (keine Bot-Detection).",
        # v1.6.5 (#541): kein klassischer Login-Flow noetig — aktivieren reicht.
        # Vorher loeste der Login-Button einen Backend-Fehler aus, weil
        # api_start_source_login keinen google_jobs-Branch hatte.
        "login_erforderlich": False,
        "zugriffsart": "browser_login",
        "konto_url": "https://accounts.google.com/signup",
        "login_hinweis": "Eingeloggtes Google-Konto im Browser nötig — die Standortableitung der Jobsuche (udm=8) hängt daran.",
        "manueller_fallback": True,
        "geschwindigkeit": "manuell",
        # #1159: kein "doppelt_mit" mehr -- die automatische Schwester jobspy_google lieferte nichts (seit #1486 entfernt); der Satz
        # "deckt dasselbe Portal automatisch ab" waere falsch und liesse den Menschen glauben, der Browser sei ueberfluessig.
        "hinweis": "Tool jobsuche_starten liefert die Google-Jobs-URL — im Browser öffnen "
                    "und Treffer mit stelle_manuell_anlegen() übernehmen. Kein Login-Click "
                    "im Dashboard nötig.",
        "beta": True,
    },
}

#: #1060: Was jede Browser-Quelle gemeinsam hat, steht EINMAL hier und
#: wird aus `zugriffsart` abgeleitet. Vorher trug jede der sechs Quellen
#: ihren eigenen Satz — drei Formulierungen fuer denselben Sachverhalt,
#: und #1059 zog nur die Haelfte nach. Von Hand gepflegt wird nur noch
#: das Quellenspezifische (`methode_zusatz`, `warnung_zusatz`,
#: `doppelt_mit`).
BROWSER_METHODE = "Claude-Erweiterung im eigenen Browser"
BROWSER_HINWEIS = (
    "Läuft über die Claude-Erweiterung in deinem Browser (Chrome, Brave, Edge "
    "oder Vivaldi) und verbraucht dabei mehr Token als eine automatische Quelle."
)


def _doppelt_satz(andere: str) -> str:
    eintrag = SOURCE_REGISTRY.get(andere, {})
    name = eintrag.get("name", andere)
    if eintrag.get("zugriffsart") == "browser_login":
        return (f"Dasselbe Portal gibt es auch als Browser-Quelle \"{name}\" — "
                "wer beide aktiviert, fragt es zweimal ab.")
    return (f"Die Quelle \"{name}\" deckt dasselbe Portal automatisch ab — wer "
            "beide aktiviert, sucht es ein zweites Mal von Hand ab.")


def _registry_texte_ableiten() -> None:
    for name, q in SOURCE_REGISTRY.items():
        zeilen: list[str] = []
        if q.get("zugriffsart") == "browser_login":
            zusatz = q.get("methode_zusatz")
            q["methode"] = f"{BROWSER_METHODE} ({zusatz})" if zusatz else BROWSER_METHODE
            zeilen.append(BROWSER_HINWEIS)
        elif q.get("warnung"):
            zeilen.append(q["warnung"])
        if q.get("warnung_zusatz"):
            zeilen.append(q["warnung_zusatz"])
        partner = q.get("doppelt_mit") or next(
            (n for n, p in SOURCE_REGISTRY.items() if p.get("doppelt_mit") == name), None)
        if partner:
            zeilen.append(_doppelt_satz(partner))
        if zeilen:
            q["warnung"] = "\n".join(zeilen)


_registry_texte_ableiten()


def zugriffsart_von(source_id: str) -> str:
    """v1.7.17 (#906): Zugriffsart einer Quelle — 'api' (laeuft
    automatisch), 'browser' (nur via Claude-in-Chrome) oder
    'browser_login' (Chrome UND eingeloggtes Konto noetig).

    Explizites Registry-Feld gewinnt; sonst Ableitung aus der Methode.
    Hintergrund: linkedin/xing/stepstone & Co. standen als 'aktiv' im
    Profil, liefen aber nie automatisch — nichts sagte dem Nutzer, dass
    (und welches) Konto noetig ist.
    """
    meta = SOURCE_REGISTRY.get(source_id) or {}
    if meta.get("zugriffsart"):
        return meta["zugriffsart"]
    methode = str(meta.get("methode", ""))
    # #1060: auch der neue Wortlaut — heute tragen alle Browser-Quellen
    # `zugriffsart` ausdruecklich, der Rueckfall gilt kuenftigen Eintraegen.
    if methode.startswith(("Claude-in-Chrome", BROWSER_METHODE)):
        return "browser_login" if meta.get("login_erforderlich") else "browser"
    return "api"


# v1.7.17 (#906 Befund 2): welche Quellen einen Stellentyp ueberhaupt
# bedienen. Sind ALLE Quellen eines konfigurierten Typs inaktiv, wird
# das Kriterium still nie ausgewertet — der Nutzer suchte monatelang
# nur Festanstellung, obwohl sein Profil beides sagte.
STELLENTYP_QUELLEN = {
    "freelance": {"freelance_de", "freelancermap", "gulp", "solcom"},
}


def build_search_keywords(db) -> dict:
    """Build source-specific search keywords from DB criteria.

    Returns dict with:
        general: list[str] — for API-based sources (bundesagentur, linkedin)
        stepstone_urls: list[str] — constructed StepStone search URLs
        hays_keywords: list[str] — lowercase keywords for sitemap filtering
        freelancermap_urls: list[str] — constructed Freelancermap URLs
        freelance_de_urls: list[str] — constructed freelance.de skill URLs
        indeed_queries: list[str] — search queries for Indeed
    """
    criteria = db.get_search_criteria()
    muss = criteria.get("keywords_muss", [])
    plus = criteria.get("keywords_plus", [])
    regionen = criteria.get("regionen", [])

    all_kw = muss + plus
    if not all_kw:
        return {}
    # v1.7.126 (#1071): gesucht wird mit den MUSS-Begriffen, nie mit PLUS.
    # PLUS-Begriffe sind Bewertungsbegriffe — "Senior", "Aufbau",
    # "Strategie" holten als Einzelsuche fast nur Beifang: jobspy_indeed
    # 0,4 % Bewerbungsquote gegen 7,4 % fuer die Titelsuche im Browser,
    # "Senior" lieferte eine Pflegefachkraft. Nur ohne MUSS-Liste
    # (Kaltstart, #967) muss PLUS die Suche tragen.
    suchbegriffe = list(muss) if muss else list(plus)

    # First region or empty (used for location-aware URL building)
    region = regionen[0] if regionen else ""

    # General keywords (for API sources)
    general = list(suchbegriffe)

    # StepStone: URL-based search (with region parameter if available)
    stepstone_urls = []
    for kw in suchbegriffe:
        slug = kw.lower().replace(" ", "-").replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
        base = f"https://www.stepstone.de/jobs/{slug}"
        if region:
            base += f"?where={quote(region)}"
        stepstone_urls.append(base)

    # Hays: lowercase keywords for sitemap URL matching
    hays_keywords = [kw.lower().replace(" ", "-") for kw in suchbegriffe]

    # freelance.de: skill-based URLs (keyword → Skill-Projekte)
    freelance_de_urls = [
        f"https://www.freelance.de/{quote(kw.replace(' ', '-'))}-Projekte"
        for kw in suchbegriffe
    ]

    # Indeed/Monster: full search queries (with region if available)
    queries = list(suchbegriffe)

    # v1.7.126 (#1071): das Portal-Suchprofil — erprobte Titelsuchen je
    # Portal (#564) — las bisher nur der Browser-Weg. Fuer Indeed ist es
    # jetzt auch fuer die automatische Suche die Quelle der Wahrheit.
    # Gelesen wird ohne Anlegen (#1049); LinkedIn bleibt bewusst aussen
    # vor, weil dessen Vorgaben die Fachrichtung eines Profils tragen.
    portal_suchbegriffe: dict = {}
    try:
        from ..services.browser_handoff import suchbegriffe as _pb, PORTALE_MIT_SUCHPROFIL_IM_LAUF
        # #1302: auch freelancermap - ein gespeichertes Suchprofil der Quelle gilt vor den MUSS-Begriffen.
        for _portal in PORTALE_MIT_SUCHPROFIL_IM_LAUF:
            _liste = _pb(db.find_portal_search_profile(_portal))
            if _liste:
                portal_suchbegriffe[_portal] = _liste
    except Exception as _exc:  # pragma: no cover — nie den Suchlauf stoppen
        logger.debug("Portal-Suchprofile nicht gelesen (#1071): %s", _exc)

    # Freelancermap (#1302, gemessen 08.11.2026): die Volltextsuche `/projekte?query=<Begriff>`. Die
    # Schlagwort-Seiten (`/projekte/<slug>`, #500) waren enger - `/projekte/sap-mdm` 2 Projekte, die Suche 16.
    # Ohne eigenes Suchprofil der Quelle gelten die MUSS-Begriffe der Suchkriterien (wie bei jeder Quelle).
    from .freelancermap import such_url as _fmap_url
    freelancermap_urls = [_fmap_url(kw) for kw in
                          (portal_suchbegriffe.get("freelancermap") or suchbegriffe)]

    # #500: greenhouse_companies aus criteria durchschleusen, damit der User
    # eigene Greenhouse-Slugs (zusaetzlich zu DEFAULT_COMPANIES) konfigurieren
    # kann. Beispiel-Eintrag in search_criteria:
    #   {"greenhouse_companies": ["mein-arbeitgeber", "noch-einer"]}
    greenhouse_companies = criteria.get("greenhouse_companies", []) or []
    # v1.7.96 (#811): `personio_firmen` und `workable_firmen` versprachen die
    # Adapter seit #590 im Docstring — durchgereicht wurde nur Greenhouse.
    # Dazu die GEPRUEFTEN Firmen aus dem eigenen Bestand
    # (`ats_firmen_verwalten`), vor der Beispielliste der Adapter.
    personio_firmen = list(criteria.get("personio_firmen", []) or [])
    workable_firmen = list(criteria.get("workable_firmen", []) or [])
    try:
        from ..services import ats_firmen as _ats
        personio_firmen = list(dict.fromkeys(
            _ats.gueltige_slugs(db, _ats.PERSONIO) + personio_firmen))
        greenhouse_companies = list(dict.fromkeys(
            _ats.gueltige_slugs(db, _ats.GREENHOUSE) + list(greenhouse_companies)))
    except Exception as _exc:  # pragma: no cover — nie den Suchlauf stoppen
        logger.debug("ATS-Firmen nicht geladen (#811): %s", _exc)

    return {
        "general": general,
        "regionen": regionen,
        # linkedin/xing werten muss/plus separat aus, deshalb Original-Liste
        # unbearbeitet weiterreichen.
        "keywords_muss": list(muss),
        "keywords_plus": list(plus),
        "stepstone_urls": stepstone_urls,
        "hays_keywords": hays_keywords,
        "freelancermap_urls": freelancermap_urls,
        "freelance_de_urls": freelance_de_urls,
        "indeed_queries": queries,
        "portal_suchbegriffe": portal_suchbegriffe,
        "greenhouse_companies": greenhouse_companies,
        "personio_firmen": personio_firmen,
        "workable_firmen": workable_firmen,
    }


# ── Scraper Dispatch ────────────────────────────────────────────

_SCRAPER_MAP = {
    "bundesagentur": ("bundesagentur", "search_bundesagentur"),
    "stepstone": ("stepstone", "search_stepstone"),
    "hays": ("hays", "search_hays"),
    "freelancermap": ("freelancermap", "search_freelancermap"),
    "freelance_de": ("freelance_de", "search_freelance_de"),
    "linkedin": ("linkedin", "search_linkedin"),
    "indeed": ("indeed", "search_indeed"),
    "xing": ("xing", "search_xing"),
    "ingenieur_de": ("ingenieur_de", "search_ingenieur_de"),
    "heise_jobs": ("heise_jobs", "search_heise_jobs"),
    "gulp": ("gulp", "search_gulp"),
    "solcom": ("solcom", "search_solcom"),
    "stellenanzeigen_de": ("stellenanzeigen_de", "search_stellenanzeigen_de"),
    "jobware": ("jobware", "search_jobware"),
    "ferchau": ("ferchau", "search_ferchau"),
    "adzuna": ("adzuna", "search_adzuna"),
    "kimeta": ("kimeta", "search_kimeta"),
    "jobspy_linkedin": ("jobspy_source", "search_jobspy_linkedin"),
    "jobspy_indeed": ("jobspy_source", "search_jobspy_indeed"),
    "jobspy_glassdoor": ("jobspy_source", "search_jobspy_glassdoor"),
    "arbeitnow": ("arbeitnow", "search_arbeitnow"),
    "greenhouse": ("greenhouse", "search_greenhouse"),
    "google_jobs": ("google_jobs", "search_google_jobs"),
    # v1.7.0-beta.34 (#590 Aufgabe A): Universelle Quellen
    "personio": ("personio", "search_personio"),
    "workable": ("workable", "search_workable"),
    "meinestadt": ("meinestadt", "search_meinestadt"),
    # v1.7.0-beta.35 (#590 Aufgabe B.5): Tech-Remote-Cluster
    "himalayas": ("himalayas", "search_himalayas"),
    "remotive": ("remotive", "search_remotive"),
    "remoteok": ("remoteok", "search_remoteok"),
    # v1.7.0-beta.36 (#590 Aufgabe B.3+B.4): Student- + Workday-Cluster
    "praktikum_de": ("praktikum_de", "search_praktikum_de"),
    "studentjob": ("studentjob", "search_studentjob"),
    "berufsstart": ("berufsstart", "search_berufsstart"),
    "workday_dax": ("workday_dax", "search_workday_dax"),
}


def _token_overlap(a: str, b: str) -> float:
    """Calculate token overlap ratio between two strings (#154)."""
    tokens_a = set(re.sub(r'[^a-zäöüß0-9\s]', '', a.lower()).split())
    tokens_b = set(re.sub(r'[^a-zäöüß0-9\s]', '', b.lower()).split())
    if not tokens_a or not tokens_b:
        return 0.0
    intersection = tokens_a & tokens_b
    return len(intersection) / min(len(tokens_a), len(tokens_b))


#: #1435: so lange ruht eine Quelle, die die Automatik ohne Termin abgeschaltet hat.
PROBE_OHNE_TERMIN_TAGE = 7


def _probe_faellig(h: dict, jetzt: str) -> bool:
    """Lief die Quelle seit PROBE_OHNE_TERMIN_TAGE nicht mehr? Ohne Lauf: ja."""
    from datetime import datetime as _dt, timedelta as _td
    from ..services import uhr as _uhr
    letzter = str(h.get("last_run") or "")
    if not letzter:
        return True
    # #1399: beide Seiten als Zeitpunkt (last_run steht in UTC mit Zone, Altbestand ohne)
    tage = _uhr.tage_zwischen(letzter, jetzt)
    return tage is not None and tage >= PROBE_OHNE_TERMIN_TAGE


def _nach_reparatur_proben(h: dict) -> bool:
    """Hat ein Update die Quelle repariert, nachdem die AUTOMATIK sie abgeschaltet hat? (#1478)

    SOLCOM war seit dem 01.09.2026 "auto: 5 stille Laeufe in Serie" abgeschaltet; die Reparatur aus #1435 kam am
    24.11., gelaufen ist die Quelle danach nie. `repariert_am` in der Registry ist der Rueckweg: liegt der letzte Lauf
    (und die Abschaltung) vor diesem Tag, bekommt die Quelle EINEN Probelauf. Danach steht `last_run` hinter dem Datum,
    und es gelten wieder die gewoehnlichen Regeln. Von Hand abgeschaltet (Fehlerserie 0, kein "auto"-Grund) bleibt aus.
    """
    repariert = str((SOURCE_REGISTRY.get(h.get("scraper_name")) or {}).get("repariert_am") or "")
    if not repariert:
        return False
    von_automatik = (str(h.get("deaktiviert_grund") or "").startswith("auto")
                     or (h.get("consecutive_failures") or 0) >= 5
                     or (h.get("consecutive_silent") or 0) >= 5)
    if not von_automatik:
        return False
    letzter = str(h.get("last_run") or h.get("deaktiviert_am") or "")[:10]
    return not letzter or letzter < repariert


def quellen_einteilen(db, jetzt_iso: str = "") -> tuple:
    """Welche Quelle laeuft, welche nicht, welche bekommt einen Probelauf?

    Returns:
        `(uebersprungen, dauerhaft_defekt, probelauf)` — Mengen bzw. ein
        dict {Quelle: Fehlerserie}.

    #432 hat die Auto-Deaktivierung gebracht, #668 den Hard-Skip ab fuenf
    Fehlern in Serie. Was fehlte, war der Rueckweg: **#590-C.1 setzt beim
    Abschalten ein `reactivate_at` (24 h, danach 48/72/168), und gelesen
    hat es nie jemand.** Eine abgeschaltete Quelle lief damit nie wieder,
    ihr Zustand wurde nie widerlegt — genau der sich selbst
    bestaetigende Zustand, vor dem #906 warnt.

    Gemessen am 08.09.2026: sieben Quellen seit dem 01.09. abgeschaltet,
    `letzte_probe_am` bei allen sieben `null`. Eine davon (`himalayas`)
    lieferte in Wahrheit 20 Stellen — der Adapter starb nur an einem
    umgebauten Feld.

    Bewusst herausgezogen: als Inline-Block in einer mehrhundertzeiligen
    Funktion war diese Entscheidung von aussen nicht pruefbar, und genau
    deshalb ist der fehlende Zweig nie aufgefallen.
    """
    from ..services import uhr as _uhr

    uebersprungen: set = set()
    defekt: dict[str, int] = {}
    probelauf: set = set()
    jetzt = jetzt_iso or _uhr.jetzt()  # #1399
    try:
        for h in db.get_scraper_health():
            name = h.get("scraper_name")
            if not name:
                continue
            failures = h.get("consecutive_failures") or 0
            if not h.get("is_active"):
                faellig = h.get("reactivate_at")
                # Ohne Termin bleibt es beim Nein: wer bewusst
                # abgeschaltet hat, will keine Wiederbelebung. Von Hand
                # abgeschaltet setzt die Fehlerserie auf 0 (toggle_scraper);
                # eine Serie ab fuenf heisst: die AUTOMATIK hat abgeschaltet.
                if faellig and _uhr.erreicht(faellig, jetzt):  # #1399: Zeitpunkt statt Text
                    probelauf.add(name)
                elif _nach_reparatur_proben(h):
                    # #1478: die Quelle wurde repariert, nachdem die Automatik sie abschaltete.
                    probelauf.add(name)
                elif not faellig and failures >= 5 and _probe_faellig(h, jetzt):
                    # #1435: gulp, freelance_de und workable standen seit dem
                    # 02.10. so (21 Fehler, kein Termin) und lieferten in
                    # Wahrheit 37, 27 und 20 Stellen. Ohne Termin gab es
                    # keinen Rueckweg; jetzt einmal je Woche ein Probelauf.
                    probelauf.add(name)
                else:
                    uebersprungen.add(name)
                continue
            # #668: dauerhaft defekt obwohl is_active=1 — #1435: mit Probe je Woche
            if failures >= 5 and _nach_reparatur_proben(h):
                probelauf.add(name)
                continue
            if failures >= 5:
                if _probe_faellig(h, jetzt):
                    probelauf.add(name)
                    continue
                uebersprungen.add(name)
                defekt[name] = failures
    except Exception:
        pass
    return uebersprungen, defekt, probelauf


def _post_search_cleanup(db, jobs: list) -> dict:
    """Post-search cleanup: remove duplicates, blacklist, dismissed, mark applied (#153, #154).

    Returns dict with 'jobs' (cleaned list) and 'stats' (cleanup counters).
    """
    from ..services import blacklist_regel

    stats = {"duplikate_db": 0, "blacklist": 0, "bereits_bewertet": 0, "bereits_beworben": 0}

    # 1. Get existing job hashes from DB to skip already-known jobs
    try:
        existing_dismissed = {j["hash"] for j in db.get_dismissed_jobs()}
    except Exception:
        existing_dismissed = set()

    # 2. Get blacklist entries
    #
    # v1.7.41 (#992/C52): Der Suchlauf hatte eine EIGENE Blacklist-Fassung
    # ohne die Titel-Ausnahme aus #790. Wer die Ausnahme setzte, bekam die
    # Stelle beim manuellen Anlegen durch — und der naechste Suchlauf warf
    # sie wieder weg, stumm und ohne Spur. Jetzt derselbe Aufruf wie
    # ueberall, und jede Blockade wird protokolliert.
    try:
        bl_entries = db.get_blacklist()
    except Exception:
        bl_entries = []

    # 3. Get existing applications for fuzzy matching
    try:
        applications = db.get_applications()
        app_keys = []
        for a in applications:
            title = (a.get("title") or "").strip()
            company = (a.get("company") or "").strip()
            if title:
                app_keys.append({
                    "title": title, "company": company,
                    "id": a.get("id"), "status": a.get("status"),
                })
    except Exception:
        app_keys = []

    # 4. Get existing active job hashes to detect DB duplicates
    try:
        existing_active = {j["hash"] for j in db.get_active_jobs()}
    except Exception:
        existing_active = set()

    cleaned = []
    for job in jobs:
        h = job.get("hash", "")
        company = (job.get("company") or "").lower()
        title = (job.get("title") or "").lower()

        # Skip already-dismissed (previously rated as passt_nicht)
        if h in existing_dismissed:
            stats["bereits_bewertet"] += 1
            continue

        # Skip DB duplicates (already in active jobs)
        if h in existing_active:
            stats["duplikate_db"] += 1
            continue

        # Blacklist: Firmen als Substring, Keywords in Titel oder Firma,
        # Titel-Ausnahmen (#790) beachtet — die Entscheidung liegt im
        # Nadeloehr, nicht hier.
        if bl_entries:
            _hit = blacklist_regel.treffer(
                bl_entries, job.get("company") or "", job.get("title") or "")
            if _hit:
                stats["blacklist"] += 1
                # Die Blockade festhalten: ohne Protokoll erfaehrt niemand,
                # dass es diese Stelle gab (#992).
                db.record_blacklist_block(job, _hit, kontext="suchlauf")
                continue

        # Fuzzy match against existing applications (#154)
        matched_app = None
        for ak in app_keys:
            # Exact company match + title token overlap > 70%
            if ak["company"] and company and ak["company"].lower() == company:
                overlap = _token_overlap(ak["title"], job.get("title", ""))
                if overlap >= 0.7:
                    matched_app = ak
                    break
            # No company but high title overlap
            elif not ak["company"] and _token_overlap(ak["title"], job.get("title", "")) >= 0.85:
                matched_app = ak
                break

        if matched_app:
            stats["bereits_beworben"] += 1
            # Mark but don't remove — add application info to job
            job["_matched_application"] = {
                "id": matched_app["id"],
                "status": matched_app["status"],
            }

        cleaned.append(job)

    total_removed = stats["duplikate_db"] + stats["blacklist"] + stats["bereits_bewertet"]
    if total_removed or stats["bereits_beworben"]:
        logger.info(
            "Post-Search Cleanup: %d entfernt (DB-Duplikate: %d, Blacklist: %d, "
            "bereits bewertet: %d), %d als bereits beworben markiert",
            total_removed, stats["duplikate_db"], stats["blacklist"],
            stats["bereits_bewertet"], stats["bereits_beworben"],
        )

    return {"jobs": cleaned, "stats": stats}


def geocoding_auswahl(jobs: list, criteria: dict) -> tuple[list, int, int]:
    """Wer braucht eine Ortsaufloesung — und wie viele Orte sind das? (#1057)

    Ausgelassen werden Stellen mit **hartem Ausschluss**: ein
    Ausschluss-Begriff im Text (#762) oder ein Ort ausserhalb des
    erreichbaren Rechtsraums (#996). Beide setzen den Score auf 0, ohne
    die Entfernung je anzusehen — eine Koordinate fuer sie zu holen
    heisst, einen fremden Dienst fuer ein Ergebnis zu fragen, das
    niemand liest.

    Die k.o.-Marken bleiben am Job: die Stellen gehen durch dieselbe
    Filterkaskade wie bisher und werden dort gezaehlt. Gespart wird die
    Netzabfrage, nicht die Buchfuehrung.

    **Die zweite Zahl ist die ehrliche.** Gefragt wird der Dienst je
    ORT — `geocode_location` schluesselt seinen Zwischenspeicher auf
    den bereinigten Ort (`ort_schluessel`, #1158), jeder weitere Treffer
    desselben Orts kostet nichts. Die Laufkarte zaehlte STELLEN und meldete damit
    "3540/4536 Standorte" fuer einen Bestand von 2692 Stellen. Auf einer
    Bestandskopie gemessen: 2458 Stellen mit Ort tragen 501
    verschiedene Ortsstrings, der haeufigste 918-mal.

    Returns:
        (Stellen zum Geocodieren, verschiedene Orte darunter,
        uebersprungene k.o.-Stellen)
    """
    ko = 0
    auswahl = []
    for job in jobs or []:
        if harter_ausschluss(job, criteria):
            ko += 1
            continue
        if job.get("location") and not job.get("distance_km"):
            auswahl.append(job)
    # Derselbe Schluessel wie der Zwischenspeicher des Dienstes — eine
    # eigene Rechnung waere eine Zahl, die nicht zu den Abfragen passt,
    # also derselbe Fehler noch einmal. Ein Text ohne Ort ("Remote
    # moeglich") wird nie gefragt und zaehlt nicht mit (#1158).
    # #1300: nennt eine Stelle mehrere Orte, wird je Ort gefragt - jeder zaehlt.
    from ..services.geocoding_service import ort_schluessel_alle
    orte = len({k for j in auswahl for k in ort_schluessel_alle(str(j.get("location") or ""))} - {""})
    return auswahl, orte, ko


#: #1061: So lange wartet der Lauf nach dem Anhalte-Signal, damit der
#: gerade laufende Suchbegriff noch fertig wird (gemessen rund 14 s).
LANGLAUF_NACHLAUF_S = 45


def run_search(db, job_id: str, params: dict):
    """Run a background job search across configured sources.

    Args:
        db: Database instance
        job_id: Background job ID for progress reporting
        params: Search parameters (keywords, quellen, etc.)
    """
    quellen = params.get("quellen", [])
    total = len(quellen)
    all_jobs = []
    # #995: die Zahlen des letzten Laufs verwerfen — eine alte
    # Zahl ist schlimmer als keine.
    from . import rohtreffer as _rohtreffer
    _rohtreffer.lauf_beginnen()

    # v1.7.27 (#967): VOR dem Lauf pruefen, ob ueberhaupt etwas da ist,
    # womit sich suchen laesst. Vorher lief die Suche durch, holte
    # Stellen von allen Quellen und warf sie am Ende geschlossen weg —
    # gemessen 7 von 7 bei einem frisch angelegten Profil. Der erste
    # Eindruck des Werkzeugs war eine leere Liste ohne Begruendung.
    from ..services import suchbereitschaft as _bereit
    _stand = _bereit.pruefe(db)
    # Ein Aufrufer, der Suchbegriffe ausdruecklich mitgibt, hat eine
    # Grundlage — die Pruefung gilt dem leeren Kaltstart, nicht dem
    # gezielten Aufruf.
    _explizit = bool(params.get("keywords"))
    if not _stand["bereit"] and not _explizit:
        db.update_background_job(
            job_id, "fertig", progress=100,
            message="Suche nicht gestartet — es fehlen Suchbegriffe.",
            result={
                "total": 0,
                "nicht_gestartet": True,
                "grund": _stand.get("grund", ""),
                "naechster_schritt": _stand.get("naechster_schritt", ""),
                "hinweis": (
                    "Ohne Suchbegriffe bewertet PBP jede gefundene Stelle "
                    "mit 0 und verwirft sie anschliessend. Ein Lauf hätte "
                    "die Quellen belastet und dir eine leere Liste "
                    "gezeigt."),
            },
        )
        logger.info("Suchlauf abgebrochen: keine Suchkriterien (#967)")
        return

    # Aus dem Profil abgeleitete Begriffe wirken wie gesetzte — mit dem
    # Unterschied, dass PBP im Ergebnis sagt, dass es sie abgeleitet hat.
    _abgeleitet = (_stand["quelle"] == "profil" and not _explizit)
    if _abgeleitet:
        try:
            db.set_search_criteria("keywords_plus", _stand["keywords_plus"])
        except Exception as exc:  # pragma: no cover — nie den Lauf blockieren
            logger.warning("Abgeleitete Keywords nicht speicherbar: %s", exc)

    # Build dynamic keywords from DB if not explicitly provided
    if not params.get("keywords"):
        params["keywords"] = build_search_keywords(db)

    # Deprecated sources (#159): skip with warning
    # #1435: auch die in der Registry abgekuendigten (robots.txt, Bot-Schutz).
    # kimeta und solcom liefen bis hier jeden Probelauf, fanden nichts und
    # zaehlten das als "still" — mit dem Abruf, den robots.txt untersagt.
    _deprecated_sources = {"linkedin", "xing"} | {
        q for q, i in SOURCE_REGISTRY.items() if i.get("deprecated")}
    # #1435: eine Quelle ohne Zugangsschluessel ist nicht eingerichtet, nicht still.
    def _nicht_eingerichtet(quelle: str) -> bool:
        if quelle != "adzuna":
            return False
        try:
            from .adzuna import _get_credentials
            return not _get_credentials(params)
        except Exception:
            return False

    nicht_eingerichtet: set = set()

    # Per-source timeout (#500 / Real-Run-Bilanz 2026-04-25): pauschale
    # 90s sind fuer mehrere Quellen zu kurz, wenn der User viele Keywords
    # konfiguriert hat. Quellen die regelmaessig durchliefen aber knapp am
    # Limit waren bekommen jetzt einen erhoehten Timeout. Stepstone bleibt
    # bei 180s Sonderbehandlung, alle anderen aus der Map werden hier
    # nachgeschlagen.
    _SOURCE_TIMEOUT = 90
    _STEPSTONE_TIMEOUT = 180
    _SOURCE_TIMEOUT_MAP = {
        "stepstone": 180,
        "bundesagentur": 180,    # Detail-API-Calls fuer 1980+ Treffer
        "freelance_de": 180,     # ~40 Keywords x Detail-Page
        "jobspy_indeed": 150,    # Lief in Real-Run 114s — knapp am 90s-Limit
        "jobspy_linkedin": 120,  # LinkedIn-Rate-Limit pro Page
        "freelancermap": 120,    # Slug-URL pro Keyword
        "indeed": 120,           # Playwright + Anti-Bot
        # Schnelle API-Quellen behalten 90s (default):
        # arbeitnow, greenhouse, hays, jobspy_glassdoor,
        # stellenanzeigen_de, jobware, kimeta, heise_jobs, ferchau, gulp,
        # solcom, ingenieur_de, google_jobs, linkedin, xing
    }

    def _timeout_for(quelle: str) -> int:
        return _SOURCE_TIMEOUT_MAP.get(quelle, _SOURCE_TIMEOUT)

    skipped_sources = []

    # #234: Playwright-basierte Scraper sequentiell, httpx-basierte parallel
    _PLAYWRIGHT_SOURCES = {"stepstone", "indeed", "freelancermap"}

    # #402: Sort sources by reliability (fast API sources first, beta/unreliable last)
    _SOURCE_PRIORITY = {
        "bundesagentur": 1, "hays": 2, "freelance_de": 3, "ingenieur_de": 4,
        "stepstone": 10, "indeed": 11, "freelancermap": 12,
    }
    quellen = sorted(quellen, key=lambda q: _SOURCE_PRIORITY.get(q, 9))
    # #252: Stepstone immer als letztes Portal starten (already handled by priority above)

    def _run_with_loop(fn, p):
        """Run scraper in thread with fresh asyncio event loop (#238)."""
        import asyncio
        import sys
        try:
            if sys.platform == "win32":
                asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
            asyncio.set_event_loop(asyncio.new_event_loop())
        except Exception:
            pass
        return fn(p)

    # #499 Beta.12: Feature-Flag flip — wenn aktiv, Suche ueber Adapter-Pfad
    from ..feature_flags import is_enabled as _flag_enabled
    _use_adapters = _flag_enabled("scraper_adapter_v2")

    def _load_scraper(quelle):
        """Load scraper function by source name.

        Mit Flag `scraper_adapter_v2` laueft die Suche ueber den
        registrierten Adapter (Fehler-Isolation, typisierte Rueckgabe).
        Ohne Flag laeuft der alte direkte Aufruf unveraendert weiter.
        """
        if _use_adapters:
            from .adapters import get_adapter
            adapter = get_adapter(quelle)
            if adapter is None:
                raise ImportError(f"Kein Adapter registriert: {quelle}")

            def _adapter_call(p):
                result = adapter.search(p)
                # Legacy-Pipeline erwartet list[dict] — Adapter liefert
                # typisierte JobPostings. Status-Fehler werden als Exception
                # propagiert, damit das bestehende Error-Handling greift.
                from .adapters import AdapterStatus
                if result.status in (AdapterStatus.ERROR, AdapterStatus.NOT_CONFIGURED):
                    raise RuntimeError(result.message or result.status.value)
                return [posting.to_job_dict() for posting in result.postings]

            return _adapter_call

        module_name, func_name = _SCRAPER_MAP[quelle]
        import importlib
        mod = importlib.import_module(f".{module_name}", package=__package__)
        return getattr(mod, func_name)

    # #432: Filter out auto-deactivated scrapers
    # #668 (B21, beta.85): ZUSAETZLICH zu is_active=0 jetzt auch
    # consecutive_failures>=5 als "dauerhaft defekt" behandeln. Hintergrund:
    # ferchau/gulp/heise_jobs/kimeta/solcom standen mit 8 Fehlern in
    # Serie weiter auf is_active=1 (Auto-Deaktivierung griff nicht) und
    # blockierten den Gesamt-Job bis zum 10-Min-Timeout. Hard-Skip-Schwelle
    # = 5: kompromiss zwischen Toleranz und Selbstschutz.
    _deactivated, _broken_skipped, _probelauf = quellen_einteilen(db)

    # #234: Separate httpx (parallel) and playwright (sequential) sources
    # #500: Defekt-Flag in SOURCE_REGISTRY blockiert die Quelle automatisch.
    httpx_quellen = []
    sequential_quellen = []
    defekt_skipped = {}
    for quelle in quellen:
        info = SOURCE_REGISTRY.get(quelle, {})
        if info.get("defekt"):
            grund = info.get("defekt_grund") or "Quelle als defekt markiert"
            logger.warning("%s: defekt — %s. Manuell ueber die Claude-Erweiterung im Browser nutzen.", quelle, grund)
            skipped_sources.append(quelle)
            defekt_skipped[quelle] = grund
        elif _nicht_eingerichtet(quelle):
            logger.info("%s: nicht eingerichtet (Zugangsschluessel fehlt) — uebersprungen", quelle)
            skipped_sources.append(quelle)
            nicht_eingerichtet.add(quelle)
        elif quelle in _deprecated_sources:
            logger.warning(
                "%s: Automatische Suche deaktiviert. Treffer ueber die Claude-Erweiterung im Browser suchen, stelle_manuell_anlegen().", quelle)
            skipped_sources.append(quelle)
        elif quelle in _deactivated:
            broken_n = _broken_skipped.get(quelle)
            if broken_n:
                # #668: dauerhaft-defekt-Skip (consecutive_failures >= 5)
                logger.warning(
                    "%s: Auto-skip — %d Fehler in Serie. Reaktivierung "
                    "via scraper_diagnose().",
                    quelle, broken_n,
                )
            else:
                logger.info("%s: Auto-deaktiviert (zu viele Fehler). Reaktivierung via scraper_diagnose().", quelle)
            skipped_sources.append(quelle)
        elif quelle not in _SCRAPER_MAP:
            logger.warning("Unbekannte Quelle: %s", quelle)
            skipped_sources.append(quelle)
        elif quelle in _PLAYWRIGHT_SOURCES:
            sequential_quellen.append(quelle)
        else:
            httpx_quellen.append(quelle)

    completed = 0

    # #316: Per-Source Status-Tracking (Fokus-Modus)
    source_status = {}  # quelle -> {"status": ok|timeout|error|skipped, "count": N, "time_s": N}

    for q in skipped_sources:
        if q in defekt_skipped:
            source_status[q] = {
                "status": "skipped",
                "count": 0,
                "time_s": 0,
                "detail": f"defekt: {defekt_skipped[q]}",
            }
        elif q in _broken_skipped:
            # #668: dauerhaft defekt, automatisch geskippt
            source_status[q] = {
                "status": "skipped",
                "count": 0,
                "time_s": 0,
                "detail": (
                    f"auto-skip: {_broken_skipped[q]} Fehler in Serie. "
                    "scraper_diagnose() zum Reaktivieren."
                ),
            }
        elif q in nicht_eingerichtet:
            source_status[q] = {"status": "skipped", "count": 0, "time_s": 0,
                                "detail": "nicht eingerichtet: Zugangsschlüssel fehlt"}
        elif q in _deprecated_sources:
            _grund = (SOURCE_REGISTRY.get(q) or {}).get("deprecated_grund")
            source_status[q] = {"status": "skipped", "count": 0, "time_s": 0,
                                "detail": f"nur im Browser: {_grund}" if _grund else "deprecated"}
        elif q in _deactivated:
            # v1.7.148 (#1141): hier stand „deprecated“ fuer JEDE uebersprungene
            # Quelle - auch fuer eine, die nur pausiert ist. Wer das las, hielt
            # eine gesunde Quelle fuer abgekuendigt.
            source_status[q] = {"status": "skipped", "count": 0, "time_s": 0,
                                "detail": "pausiert (wird spaeter erneut geprueft)"}
        else:
            source_status[q] = {"status": "skipped", "count": 0, "time_s": 0, "detail": "unbekannte Quelle"}

    # Phase 1: Run httpx-based scrapers in parallel (#234)
    if httpx_quellen:
        # v1.6.9 (#551): Initialisierungs-Phase explizit signalisieren —
        # vorher zeigte die UI 60-90s lang "0%" mit statischem Text und
        # sprang dann auf 11% → User dachte das System haengt. Jetzt 5%
        # mit klarem "Initialisiere..."-Label.
        db.update_background_job(
            job_id, "running", progress=5,
            message=f"Initialisiere {len(httpx_quellen)} Quellen..."
        )
        parallel_executor = ThreadPoolExecutor(max_workers=min(4, len(httpx_quellen)))
        futures = {}
        _start_times = {}
        # #1038: Quellen, deren Dauer mit der Zahl der Suchbegriffe waechst.
        from .jobspy_source import (linkedin_langlauf_budget, begriffe_im_budget,
                                    LINKEDIN_MESSWERT_SCHLUESSEL)
        _LANGLAUF_SCHAETZER = {"jobspy_linkedin": linkedin_langlauf_budget}
        # #1061: die Dauer je Suchbegriff wird GEMESSEN und fuer den
        # naechsten Lauf abgelegt — eine Konstante lag zweimal daneben.
        _LANGLAUF_MESSWERT = {"jobspy_linkedin": LINKEDIN_MESSWERT_SCHLUESSEL}
        _langlauf_budget: dict[str, int] = {}
        # #1061: Zwischenstand je Langlaeufer — was bis zum Abbruch
        # gefunden ist, und ein Signal, nach dem aktuellen Begriff
        # anzuhalten.
        _zwischen: dict[str, dict] = {}

        def _messwert(quelle: str):
            try:
                return db.get_setting(_LANGLAUF_MESSWERT[quelle])
            except Exception:
                return None

        def _messen(quelle: str, dauer: float) -> None:
            zw = _zwischen.get(quelle)
            if not zw or zw["fertig"] < 3:
                return  # zu wenig Begriffe fuer einen belastbaren Wert
            try:
                db.set_setting(_LANGLAUF_MESSWERT[quelle], round(dauer / zw["fertig"], 1))
            except Exception as e:
                logger.debug("Messwert %s nicht gespeichert: %s", quelle, e)

        for quelle in httpx_quellen:
            try:
                search_func = _load_scraper(quelle)
                timeout = _timeout_for(quelle)
                quell_params = params
                if quelle in _LANGLAUF_SCHAETZER:
                    _langlauf_budget[quelle] = _LANGLAUF_SCHAETZER[quelle](
                        params, timeout, _messwert(quelle))
                    _zwischen[quelle] = {"jobs": [], "fertig": 0, "abfragen": 0,
                                         "stopp": threading.Event()}
                    quell_params = dict(params, _zwischenstand=_zwischen[quelle])
                _start_times[quelle] = time.time()
                futures[parallel_executor.submit(_run_with_loop, search_func, quell_params)] = (quelle, timeout)
            except ImportError as e:
                logger.warning("Scraper %s nicht verfügbar: %s", quelle, e)
                skipped_sources.append(quelle)
                source_status[quelle] = {"status": "error", "count": 0, "time_s": 0,
                                         "detail": str(e), "error_class": ERROR_CLASS_KAPUTT}

        # #668: Ergebnisse in FERTIGSTELLUNGS-Reihenfolge einsammeln (nicht in
        # Submit-Reihenfolge). Vorher blockierte EIN langsamer, zuerst
        # submitteter Scraper die Fortschrittsanzeige aller schnellen — die UI
        # stand bis zu 90-180s bei 5% ("laeuft komplett in Timeout / 0%").
        # Zusaetzlich ein globales Phasen-Budget: nach max(Quellen-Timeout)+15s
        # werden alle noch haengenden Scraper gemeinsam als timeout markiert,
        # statt seriell auf jeden einzeln bis zu seinem Timeout zu warten.
        # #1038: langlaufende Quellen zaehlen NICHT ins Phasen-Budget. Die
        # Phase richtet sich nach den schnellen Quellen; eine Quelle, deren
        # Dauer mit der Zahl der Suchbegriffe waechst, bekommt danach ihr
        # eigenes Budget. Vorher galt auch fuer LinkedIn das Budget der
        # schnellen Quellen (195 s) — bei 44 Begriffen dauert die Abfrage
        # rund acht Minuten, das Ergebnis (gemessen: 1.030 bis 1.100 Stellen)
        # wurde verworfen und die Quelle als `server_weg` gefuehrt, bis sie
        # nach fuenf Laeufen pausiert war.
        _schnell = [t for q, t in futures.values() if q not in _langlauf_budget]
        phase_budget = max(_schnell or [_SOURCE_TIMEOUT]) + 15
        pending = dict(futures)  # future -> (quelle, timeout)
        phase_start = time.time()

        def _einsammeln(frist: float, nur_schnelle: bool = False) -> None:
            """Sammelt, was innerhalb der Frist fertig wird — EIN Weg fuer
            schnelle und langlaufende Quellen, damit ein spaetes Ergebnis
            genau so gezaehlt, gefiltert und gespeichert wird wie ein
            fruehes (#963: keine zweite Pipeline fuer Nachzuegler)."""
            nonlocal completed
            for future in as_completed(list(pending), timeout=frist):
                quelle, timeout = pending.pop(future)
                elapsed = round(time.time() - _start_times.get(quelle, phase_start), 1)
                try:
                    jobs = future.result()
                    all_jobs.extend(jobs)
                    logger.info("%s: %d Stellen gefunden", quelle, len(jobs))
                    source_status[quelle] = {"status": "ok", "count": len(jobs), "time_s": elapsed}
                    if quelle in _zwischen:
                        _messen(quelle, elapsed)
                except Exception as e:
                    logger.error("Fehler bei %s: %s", quelle, e, exc_info=True)
                    skipped_sources.append(quelle)
                    source_status[quelle] = {"status": "error", "count": 0, "time_s": elapsed,
                                             "detail": str(e)[:100],
                                             "error_class": classify_scraper_error(e)}
                completed += 1
                # #316: Fokus-Modus Progress mit Per-Source-Status
                ok_count = sum(1 for s in source_status.values() if s["status"] == "ok")
                db.update_background_job(
                    job_id, "running",
                    progress=int((completed / total) * 100),
                    message=f"{quelle}: {source_status[quelle]['status']} ({source_status[quelle]['count']} Stellen) | {ok_count}/{completed} Quellen OK"
                )
                # Stufe 1 endet, sobald keine SCHNELLE Quelle mehr aussteht —
                # sonst stuende "LinkedIn laeuft noch" erst nach dem ganzen
                # Phasen-Budget da, obwohl alles andere laengst fertig ist.
                if nur_schnelle and all(q in _langlauf_budget for q, _t in pending.values()):
                    return

        try:
            _einsammeln(phase_budget, nur_schnelle=True)
        except FuturesTimeoutError:
            # #668: das Phasen-Budget gilt fuer die SCHNELLEN Quellen. Haengt
            # eine davon noch, ist das wirklich verdaechtig — sie wird wie
            # bisher als timeout/server_weg gefuehrt.
            _haengend = [(f, q) for f, (q, _t) in pending.items() if q not in _langlauf_budget]
            for _f, quelle in _haengend:
                pending.pop(_f)
                logger.warning("%s: Phasen-Budget %ds erreicht — uebersprungen", quelle, phase_budget)
                skipped_sources.append(quelle)
                source_status[quelle] = {"status": "timeout", "count": 0, "time_s": phase_budget,
                                         "error_class": ERROR_CLASS_SERVER_WEG}
                completed += 1
            if _haengend:
                ok_count = sum(1 for s in source_status.values() if s["status"] == "ok")
                db.update_background_job(
                    job_id, "running",
                    progress=int((completed / total) * 100),
                    message=f"{len(_haengend)} Quelle(n) im Timeout übersprungen | {ok_count} OK"
                )

        # #1038: Stufe 2 — die langlaufenden Quellen, jede mit ihrem Budget
        # ab ihrem eigenen Start. Der Fortschritt sagt, worauf gewartet wird
        # und wie lange es dauern kann, statt still bei einer Zahl zu stehen.
        if pending:
            _rest = {q: _langlauf_budget[q] - (time.time() - _start_times.get(q, phase_start))
                     for _f, (q, _t) in pending.items()}
            _namen = ", ".join(SOURCE_REGISTRY.get(q, {}).get("name", q) for q in _rest)
            _minuten = max(1, round(max(_rest.values()) / 60))
            db.update_background_job(
                job_id, "running",
                progress=int((completed / total) * 100),
                message=(f"{_namen} läuft noch — bei vielen Suchbegriffen dauert "
                         f"das bis zu {_minuten} Min. Die übrigen Quellen sind fertig.")
            )
            try:
                _einsammeln(max(1.0, max(_rest.values())))
            except FuturesTimeoutError:
                for _f, (quelle, _t) in list(pending.items()):
                    pending.pop(_f)
                    budget = _langlauf_budget[quelle]
                    logger.warning(
                        "%s: eigenes Budget %ds erreicht — zu langsam, nicht ausgefallen",
                        quelle, budget)
                    # #1061: anhalten lassen und nehmen, was da ist. Vorher
                    # wurde hier verworfen, und 39 s spaeter lagen 1.075
                    # Stellen vor, die niemand mehr einsammelte. Der
                    # Nachlauf deckt den gerade laufenden Begriff ab.
                    zw = _zwischen.get(quelle)
                    jobs: list = []
                    if zw is not None:
                        zw["stopp"].set()
                        try:
                            jobs = _f.result(timeout=LANGLAUF_NACHLAUF_S)
                        except Exception:
                            jobs = list(zw["jobs"])
                    dauer = time.time() - _start_times.get(quelle, phase_start)
                    if zw is not None:
                        _messen(quelle, dauer)
                    all_jobs.extend(jobs)
                    fertig = zw["fertig"] if zw else 0
                    abfragen = zw["abfragen"] if zw else 0
                    if abfragen and fertig >= abfragen:
                        # Im Nachlauf doch noch vollstaendig geworden.
                        logger.info("%s: %d Stellen gefunden (im Nachlauf)", quelle, len(jobs))
                        source_status[quelle] = {"status": "ok", "count": len(jobs),
                                                 "time_s": round(dauer, 1)}
                        completed += 1
                        continue
                    # #1038: KEIN server_weg. Die Quelle antwortet — sie
                    # braucht nur laenger, als der Lauf wartet. Ein
                    # `server_weg` wuerde sie nach fuenf Laeufen pausieren,
                    # und die Diagnose saehe genau so aus wie ein Ausfall.
                    _passen = (begriffe_im_budget(_messwert(quelle))
                               if quelle in _LANGLAUF_MESSWERT else None)
                    source_status[quelle] = {
                        "status": "zu_langsam", "count": len(jobs), "time_s": budget,
                        "detail": (
                            f"zu langsam, teilweise: {fertig} von {abfragen} Suchbegriffen in {budget}s, "
                            f"{len(jobs)} Stellen übernommen"
                            + (f" — ins Höchstbudget passen etwa {_passen} Begriffe"
                               if _passen else "")),
                    }
                    logger.info("%s: %d Stellen aus %d von %d Begriffen uebernommen",
                                quelle, len(jobs), fertig, abfragen)
                    completed += 1
        parallel_executor.shutdown(wait=False)

    # Phase 2: Run playwright-based scrapers sequentially (#234)
    if sequential_quellen:
        est_time = len(sequential_quellen) * 60  # ~60s pro Browser-Quelle
        source_names = ", ".join(
            SOURCE_REGISTRY.get(q, {}).get("name", q) for q in sequential_quellen
        )
        db.update_background_job(
            job_id, "running",
            progress=int((completed / total) * 100),
            message=f"Browser-Quellen starten ({source_names}) — kann {est_time // 60}-{est_time * 2 // 60} Min dauern..."
        )

    for quelle in sequential_quellen:
        completed += 1
        quelle_name = SOURCE_REGISTRY.get(quelle, {}).get("name", quelle)
        db.update_background_job(
            job_id, "running",
            progress=int((completed / total) * 100),
            message=f"Durchsuche {quelle_name}... ({completed}/{total}, Browser-Quelle)"
        )
        _start = time.time()
        try:
            search_func = _load_scraper(quelle)
            # #1302: die Zeitgrenze aus der Tabelle oben. Hier stand bisher "StepStone 180 s, sonst 90 s" -
            # die 120 s fuer freelancermap und indeed galten nie, der Lauf brach nach 90 s ab.
            timeout = _timeout_for(quelle)
            # #1302: der Scraper schreibt hier hinein, wie weit er kam - daraus entsteht der Grund, den die
            # Quellen-Diagnose nennt, statt nur "timeout"/"server_weg".
            _fortschritt: dict = {}

            executor = ThreadPoolExecutor(max_workers=1)
            future = executor.submit(_run_with_loop, search_func, dict(params, _fortschritt=_fortschritt))
            try:
                jobs = future.result(timeout=timeout)
            except FuturesTimeoutError:
                logger.warning("%s: Timeout nach %ds — uebersprungen", quelle, timeout)
                executor.shutdown(wait=False, cancel_futures=True)
                skipped_sources.append(quelle)
                source_status[quelle] = {"status": "timeout", "count": 0, "time_s": timeout,
                                         "error_class": ERROR_CLASS_SERVER_WEG,
                                         "detail": lauf_grund(_fortschritt, timeout)
                                         or f"Zeitgrenze {timeout}s erreicht"}
                continue
            finally:
                executor.shutdown(wait=False)

            elapsed = round(time.time() - _start, 1)
            all_jobs.extend(jobs)
            logger.info("%s: %d Stellen gefunden", quelle, len(jobs))
            source_status[quelle] = {"status": "ok", "count": len(jobs), "time_s": elapsed}
            _grund = lauf_grund(_fortschritt)
            if _grund:
                source_status[quelle]["detail"] = _grund
        except ImportError as e:
            logger.warning("Scraper %s nicht verfügbar: %s", quelle, e)
            skipped_sources.append(quelle)
            source_status[quelle] = {"status": "error", "count": 0, "time_s": 0,
                                     "detail": str(e)[:100], "error_class": ERROR_CLASS_KAPUTT}
        except Exception as e:
            elapsed = round(time.time() - _start, 1)
            logger.error("Fehler bei %s: %s", quelle, e, exc_info=True)
            skipped_sources.append(quelle)
            source_status[quelle] = {"status": "error", "count": 0, "time_s": elapsed,
                                     "detail": str(e)[:100],
                                     "error_class": classify_scraper_error(e)}

    # v1.6.5 (#550): Defensiv NaN-Strings ("nan", "none", "<NA>") aus
    # Firmenname filtern, falls ein Scraper sie versehentlich durchlaesst.
    _nan_strings = {"nan", "none", "null", "<na>", "n/a"}
    for job in all_jobs:
        company = job.get("company")
        if isinstance(company, str) and company.strip().lower() in _nan_strings:
            job["company"] = "Nicht angegeben"
        elif company is None:
            job["company"] = "Nicht angegeben"

    # Deduplicate — first by hash, then cross-source by normalized title+company (#59)
    #
    # #1333: ob zwei Treffer dieselbe Stelle sind, entscheidet dieselbe
    # Funktion wie beim Speichern (`stellen_dublette.sicher_gleich`) - mit
    # dem Ort. Vorher fiel "Projektleiter" in Muenchen und in Hamburg hier
    # zusammen, und welche blieb, hing an der Laenge des Anzeigentexts.
    from ..services import stellen_dublette as _dublette
    seen_hashes = set()
    seen_titles: dict = {}  # lauf_schluessel -> behaltene Treffer
    unique = []
    duplicates_merged = 0
    for job in all_jobs:
        if job["hash"] in seen_hashes:
            continue
        seen_hashes.add(job["hash"])

        norm_key = _dublette.lauf_schluessel(job)
        existing = None
        for kandidat in (seen_titles.get(norm_key, []) if norm_key else []):
            if _dublette.sicher_gleich(job, kandidat):
                existing = kandidat
                break
        if existing is not None:
            # Keep the one with more description text
            if len(job.get("description", "") or "") > len(existing.get("description", "") or ""):
                bucket = seen_titles[norm_key]
                bucket[next(i for i, k in enumerate(bucket) if k is existing)] = job
                unique[next(i for i, k in enumerate(unique) if k is existing)] = job
            duplicates_merged += 1
            continue
        if norm_key:
            seen_titles.setdefault(norm_key, []).append(job)
        unique.append(job)

    if duplicates_merged:
        logger.info("Cross-Source Duplikate entfernt: %d", duplicates_merged)

    # #1334: jede Stufe, die Treffer aus der Liste nimmt, zaehlt sie hier.
    # Die Bilanz am Ende muss aufgehen: geliefert = uebergeben + Verluste.
    # Ein neuer Filter ohne Eintrag macht sie (und den Test) rot.
    verluste: dict[str, int] = {}
    alter_grenze_tage = None
    verluste["im_lauf_doppelt"] = len(all_jobs) - len(unique)

    # v1.7.148 (#1141): Ohne Netz gaben ALLE Adapter bei einem Verbindungs-
    # fehler eine leere Liste zurueck (24 von 24 getestet) — der Lauf sah aus
    # wie „8 von 8 Quellen ok, keine neuen Stellen“, zaehlte als stiller
    # Lauf, und nach fuenf solchen Laeufen waren alle Quellen pausiert. Hat
    # keine gelaufene Quelle auch nur einen Rohtreffer geliefert, wird das
    # Netz geprueft - gleich, ob die Quellen „ok“ oder mit einem Fehler
    # meldeten: wer offline ist, bekommt auch von den Adaptern, die den
    # Fehler nicht schlucken, nur Verbindungsfehler gebucht. Antwortet nichts,
    # ist das KEIN Ergebnis der Suche: der Lauf endet als Fehler mit dem
    # wahren Grund, die Quellen werden nicht gezaehlt, und die Zeit der
    # letzten Suche bleibt, wie sie war.
    _gelaufen = [q for q, s in source_status.items() if s.get("status") != "skipped"]
    if (not all_jobs and _gelaufen
            and all((_rohtreffer.stand(q) or 0) == 0 for q in _gelaufen)):
        from ..services import netz_pruefung
        if not netz_pruefung.erreichbar():
            logger.warning(
                "Jobsuche ohne Verbindung: %d Quellen ohne einen Rohtreffer und "
                "kein Ziel erreichbar (#1141) - Lauf wird nicht gezaehlt",
                len(_gelaufen))
            db.update_background_job(
                job_id, "fehler", progress=100,
                message=netz_pruefung.MELDUNG_LAUF,
                result={"kein_netz": True, "quellen": sorted(_gelaufen)},
            )
            return

    # Score, extract/estimate salary, and save
    #
    # v1.7.36 (#987): die Anreicherung stand HIER und nur hier. Damit war
    # der gespeicherte Score von keinem anderen Werkzeug reproduzierbar —
    # `scores_neu_berechnen` und `fit_analyse` rechneten mit anderen
    # Kriterien und kamen auf einen anderen Wert, ohne dass irgendwo ein
    # Fehler auftrat. Jetzt baut `services/scoring_kriterien.py` die
    # Basis fuer alle Wege; hier wird nur noch die Netzabfrage
    # ausgeloest, die ein Lesewerkzeug nicht machen darf.
    from ..services import scoring_kriterien as _skrit
    _skrit.synonyme_auffrischen(db)
    criteria = _skrit.fuer_scoring(db)

    # v1.7.22 (#940): Filterkaskade mitzaehlen. Ohne diese Zahlen sieht
    # der Nutzer nur "7.100 Rohtreffer -> 15 Stellen" und kann nicht
    # beurteilen, ob die Suche zu streng oder die Quelle schlecht war.
    filterstufen: dict[str, int] = {}

    for job in unique:
        # v1.7.94 (#1034, gefunden bei #950): hier stand `calculate_score` — VOR
        # Gehaltserkennung, Freelance-Heuristik und Geocoding. Der Score
        # liest alle drei, der gespeicherte Wert kannte keinen davon, und
        # `scores_neu_berechnen` kam auf einen anderen. Er entsteht jetzt
        # nach dem Geocoding, siehe unten.

        # Auto-extract salary from description/salary_info
        if not job.get("salary_min"):
            text = f"{job.get('description', '')} {job.get('salary_info', '')} {job.get('title', '')}"
            from ..services import gehalt_extraktion as _gx
            _g = _gx.extrahieren(text)
            if _g["min"]:
                job["salary_min"] = _g["min"]
                job["salary_max"] = _g["max"]
                job["salary_type"] = _g["art"]
                # #1479: eine Portal-Schaetzung aus der Kopfzeile ist kein Beleg
                job["salary_estimated"] = 1 if _g["geschaetzt"] else 0

        # Estimate if still no salary found
        if not job.get("salary_min"):
            s_min, s_max, s_type = estimate_salary(
                job.get("title", ""), job.get("employment_type", ""), job.get("location", "")
            )
            job["salary_min"] = s_min
            job["salary_max"] = s_max
            job["salary_type"] = s_type
            job["salary_estimated"] = 1

    # Heuristik: employment_type aus Quelle/Titel/Beschreibung erkennen (#151, #201)
    _freelance_sources = {"freelance_de", "freelancermap", "gulp", "solcom"}
    _freelance_keywords = {"freelance", "freiberuflich", "freiberufler", "kontingent",
                           "projektbasiert", "auf projektbasis", "interim",
                           "interims", "interimsmanag"}
    for job in unique:
        # #1335: auch "nicht angegeben" ("") ist offen fuer diese Erkennung.
        if (job.get("employment_type") or "") in ("", "festanstellung"):
            # Source-based detection (#201)
            if job.get("source") in _freelance_sources:
                job["employment_type"] = "freelance"
                continue
            # Hays with hourly rate → freelance (#201)
            if job.get("source") == "hays" and job.get("salary_type") == "hourly":
                job["employment_type"] = "freelance"
                continue
            # Keyword-based detection in title and description
            haystack = f"{job.get('title', '')} {job.get('description', '')[:500]}".lower()
            if any(kw in haystack for kw in _freelance_keywords):
                job["employment_type"] = "freelance"

    # #251 / beta.26: Stellenalter automatisch begrenzen
    # Strategie:
    #   - Wenn last_search_at existiert: max_age = max(7, intervall*2)
    #     Beispiel: vor 3 Tagen gesucht -> max_age 7 Tage (eng)
    #     Beispiel: vor 14 Tagen gesucht -> max_age 28 Tage (offen)
    #   - Ohne last_search_at (frische Installation / neue Quelle):
    #     Default 21 Tage. User soll nicht mit jahrealten Stellen
    #     erschlagen werden, auch wenn er das erste Mal sucht.
    #   - Stellen ohne Datum (weder found_at noch veroeffentlicht_am):
    #     bleiben drin (defensiv — wir wissen nicht ob sie alt sind).
    # Bug-Fix (User-Feedback beta.25): Vorher wurde `published_at`
    # gepruft, das DB-Feld heisst aber `veroeffentlicht_am` -> Filter
    # griff bei fast keiner Stelle.
    try:
        from datetime import datetime, timedelta
        now_dt = datetime.now()
        last_search_at = db.get_profile_setting("last_search_at", None)
        if last_search_at:
            last_dt = datetime.fromisoformat(last_search_at)
            interval = (now_dt - last_dt).days
            max_age_days = max(7, interval * 2)
            reason = f"intervall*2 seit letzter Suche ({interval}d)"
        else:
            max_age_days = 21
            reason = "Default für frische Installation/neue Quelle"
        # #1334 (Rest): ein ueber "Zeitraum erweitern" gespeicherter Zeitraum ist die Untergrenze.
        from ..services import suchzeitraum as _suchzeitraum
        _wirksam = _suchzeitraum.wirksam(max_age_days, db)
        if _wirksam != max_age_days:
            reason += f", erweitert auf {_wirksam}d"
            max_age_days = _wirksam
        cutoff_dt = (now_dt - timedelta(days=max_age_days)).isoformat()
        cutoff_date = cutoff_dt[:10]
        before_age = len(unique)
        unique = [
            j for j in unique
            if (j.get("found_at") or j.get("veroeffentlicht_am") or "9999")[:10] >= cutoff_date
        ]
        alter_grenze_tage = max_age_days
        verluste["zu_alt"] = before_age - len(unique)
        if before_age > len(unique):
            logger.info(
                "Stellenalter-Filter: %d von %d Stellen aelter als %d Tage entfernt (%s)",
                before_age - len(unique), before_age, max_age_days, reason
            )
    except Exception as e:
        logger.debug("Stellenalter-Filter fehlgeschlagen: %s", e)

    # v1.7.118 (#1057): wer ohnehin herausfaellt, braucht keine
    # Koordinaten. Beide harten k.o. lesen nur Text (Ausschluss-Begriff
    # #762, Rechtsraum #996) — die Entfernung sieht dort kein Rechenweg
    # an. Gemeldet war eine Laufkarte mit "3540/4536 Standorte" bei 2692
    # Stellen im ganzen Bestand.
    #
    # Die Stellen bleiben in der Liste: sie gehen durch dieselbe
    # Filterkaskade wie bisher und werden dort gezaehlt. Gespart wird die
    # Netzabfrage, nicht die Buchfuehrung.
    # #1300: "Deutschland (remote)" im Ortsfeld ist eine Auskunft ueber das Arbeitsmodell - sie geht an
    # `remote_level`, wo die Quelle nichts sagt, statt mit dem Ort verworfen zu werden.
    try:
        from ..services.geocoding_service import remote_aus_ort
        for job in unique:
            remote_aus_ort(job)
    except Exception as _exc:  # pragma: no cover - nie den Suchlauf kippen
        logger.debug("Remote aus dem Ort (#1300): %s", _exc)
    needs_geocoding, orte_verschieden, ko_vor_geocoding = geocoding_auswahl(
        unique, criteria)
    if ko_vor_geocoding:
        logger.info("Geocoding uebersprungen fuer %d Stellen mit hartem "
                    "Ausschluss (#1057)", ko_vor_geocoding)

    # Geocoding: calculate distance for jobs with location (#167)
    try:
        from ..services.geocoding_service import get_user_coordinates, geocode_and_calculate_distance
        # #1090: ohne ausdruecklichen Standort gilt der Wohnort aus dem
        # Profil. Vorher uebersprang der Lauf die Entfernung hier still.
        try:
            from ..services import eigener_standort as _standort
            _standort.aus_profil_uebernehmen(db, neu_rechnen=False)
        except Exception as _exc:
            logger.debug("Standort aus dem Profil nicht uebernommen: %s", _exc)
        user_coords = get_user_coordinates(db)
        if user_coords:
            geocoded_count = 0
            total_geocode = len(needs_geocoding)
            if total_geocode > 50:
                # #215: Warnung bei vielen Geocoding-Requests.
                # v1.7.118 (#1057): geschaetzt wird ueber die
                # VERSCHIEDENEN Orte — der Dienst wird je Ort gefragt,
                # jeder weitere Treffer desselben Orts kommt aus dem
                # Zwischenspeicher. Mit der alten Rechnung (eine
                # Sekunde je Stelle) sagte die Karte fuer einen Lauf 75
                # Minuten voraus, und die Zahl war der Anlass fuer
                # #1057.
                est_seconds = orte_verschieden * 1  # 1 req/sec je Ort
                # #1118: die Anzeige darf den Zweck des Blocks nicht kippen —
                # scheiterte dieser erste Schreibvorgang, fiel das ganze
                # Geocoding still aus.
                _fortschritt_sicher(
                    db, job_id, progress=int(90),
                    message=(f"Geocoding: {orte_verschieden} verschiedene Orte "
                             f"aus {total_geocode} Stellen (~{max(1, est_seconds // 60)} Min)..."))
                logger.info("Geocoding: %d verschiedene Orte aus %d Stellen "
                            "(~%d Sek bei 1 Req/Sek je Ort) (#215, #1057)",
                            orte_verschieden, total_geocode, est_seconds)
            for i, job in enumerate(needs_geocoding):
                loc = job.get("location", "")
                dist = geocode_and_calculate_distance(loc, user_coords[0], user_coords[1])
                _koord = None
                if dist is None:
                    # #1235: ein Ort, den es mehrfach gibt ("Rosengarten"), bekommt hier keine Entfernung. Nennt die
                    # Anzeige direkt dahinter PLZ oder Bundesland, wird damit noch einmal gefragt.
                    try:
                        from ..services.geocoding_service import entfernung_aus_anzeige
                        _genau = entfernung_aus_anzeige(
                            loc, user_coords[0], user_coords[1], job.get("description") or "")
                    except Exception:  # noqa: BLE001 - nie den Suchlauf kippen
                        _genau = None
                    if _genau:
                        dist, _koord = _genau["km"], _genau["koordinaten"]
                if dist is not None:
                    job["distance_km"] = dist
                    geocoded_count += 1
                    # #965 Befund 2: die Koordinaten mit ablegen. Ohne
                    # sie liesse sich die RICHTUNG nur durch eine neue
                    # Netzabfrage bestimmen — und ein Score darf nicht
                    # am Netz haengen (v1.7.36 MERKE 3). Der Aufruf
                    # kostet nichts: `geocode_location` liefert den
                    # Ort aus seinem Cache, er wurde eben aufgeloest.
                    try:
                        from ..services.geocoding_service import geocode_location
                        _koord = _koord or geocode_location(loc)
                        if _koord:
                            # Die Spalten `lat`/`lon` gibt es in der
                            # jobs-Tabelle seit jeher und save_jobs
                            # schreibt sie — nur gesetzt hat sie NIE
                            # jemand. Zwei tote Spalten, dieselbe Klasse
                            # wie #993/#1000; hier bekommen sie endlich
                            # ihren Inhalt.
                            job["lat"], job["lon"] = _koord
                    except Exception:
                        pass
                # Update progress periodically during geocoding (#215)
                if total_geocode > 20 and i > 0 and i % 20 == 0:
                    _fortschritt_sicher(
                        db, job_id, progress=int(90 + (i / total_geocode) * 9),
                        message=(f"Geocoding: {i}/{total_geocode} Stellen "
                                 f"({orte_verschieden} verschiedene Orte)..."))
            if geocoded_count:
                logger.info("Geocoding: %d Stellen mit Entfernung berechnet", geocoded_count)
    except Exception as e:
        # #1118: Warnung statt Debug — sonst stehen hunderte Stellen ohne
        # Entfernung da, und nichts sagt warum.
        logger.warning("Geocoding im Suchlauf fehlgeschlagen, Stellen bleiben ohne "
                       "Entfernung: %s", e)

    # v1.7.94 (#1034): der Score erst, wenn alles da ist, was er liest — Gehalt,
    # Anstellungsart und Entfernung. Vorher war der gespeicherte Wert von
    # keinem anderen Werkzeug nachzurechnen (#987, diesmal an der
    # Reihenfolge statt an den Kriterien). Die Filter darunter lesen ihn.
    for job in unique:
        job["score"] = calculate_score(job, criteria)

    # Filter out zero-score jobs (#53) — no keyword match = irrelevant
    # v1.7.22 (#940): Stufe 0 der Filterkaskade. Die Zaehler wandern ins
    # Ergebnis, nicht nur ins Log — ohne sie sieht der Nutzer nur, dass
    # von 7.100 Rohtreffern 15 uebrig blieben, aber nicht warum.
    min_score_threshold = criteria.get("min_score_schwelle", 1)
    before = len(unique)
    # v1.7.68 (#968): in der Betriebsart `gewichtet` markiert
    # `calculate_score` mit `_ohne_muss_treffer` statt mit
    # `_ko_kein_muss` — der Trichter muss beide zaehlen, sonst meldet er
    # ausgerechnet in der neuen Betriebsart null Verwerfungen.
    ohne_muss = sum(1 for j in unique
                    if j.get("_ko_kein_muss") or j.get("_ohne_muss_treffer"))

    # v1.7.27 (#967): Ohne gesetzte MUSS-Begriffe hat JEDE Stelle Score 0
    # — die Schwelle wuerde also den kompletten Lauf verwerfen. Dann
    # sortiert sie nur noch, statt auszusortieren: eine ungefilterte
    # erste Liste ist besser als gar keine. Das ist die Leitlinie
    # "lieber ein Job zu viel", angewendet auf den Kaltstart.
    _hat_muss = bool([k for k in (criteria.get("keywords_muss") or [])
                      if str(k).strip()])
    # Vor der Verzweigung setzen: ohne MUSS-Liste wird nicht gefiltert,
    # es gibt also nichts zu belegen — die Namen muessen trotzdem
    # existieren, sonst faellt der Kaltstart in einen NameError.
    _knapp, _ausloeser = {}, {}
    if not _hat_muss:
        unique.sort(key=lambda j: float(j.get("score") or 0), reverse=True)
        filterstufen["ungefiltert_ohne_muss"] = 0
        verworfen_schwelle = 0
    else:
        # #813 AK 3+4: der Trichter zaehlt, aber er BELEGT nichts. Eine
        # Zahl sagt nicht, ob die Schwelle zu hoch steht oder ein
        # einzelnes Ausschluss-Keyword den halben Lauf kostet. Beides
        # wird deshalb VOR dem Filtern eingesammelt — danach sind die
        # Stellen weg.
        _knapp, _ausloeser = _trichter_belege(unique, min_score_threshold)
        # v1.7.68 (#968): ohne Pflichttreffer heisst in `gewichtet`
        # nicht mehr "weg". Diese Stellen gehen deshalb NICHT durch die
        # Schwelle — ihr Score ist auf MAX_OHNE_MUSS gedeckelt und
        # laege bei fast jeder Einstellung darunter, die Betriebsart
        # waere also wirkungslos gewesen. Das ist derselbe Sonderweg wie
        # beim Kaltstart (#967): die Schwelle sortiert, sie sortiert
        # nicht aus.
        from ..services import muss_tor as _tor
        if _tor.gewichtet_aktiv(criteria):
            _ohne = [j for j in unique if j.get("_ohne_muss_treffer")]
            _mit = [j for j in unique if not j.get("_ohne_muss_treffer")]
            _mit, verworfen_schwelle = _filter_nach_schwelle(
                _mit, min_score_threshold)
            _ohne.sort(key=lambda j: float(j.get("score") or 0), reverse=True)
            # Eine benannte Grenze statt einer stillen Flut: im Lauf aus
            # #813 waren es 312 Stellen ohne Pflichttreffer in EINEM
            # Durchgang.
            _behalten, _zuviel = _ohne[:_tor.MAX_JE_LAUF], _ohne[_tor.MAX_JE_LAUF:]
            unique = _mit + _behalten
            filterstufen["ohne_pflichttreffer_behalten"] = len(_behalten)
            if _zuviel:
                filterstufen["ohne_pflichttreffer_ueber_grenze"] = len(_zuviel)
            filterstufen["unter_schwelle"] = verworfen_schwelle
        else:
            # #1481: ohne Pflichttreffer ist die Stelle im harten Tor weg, auch wenn die Schwelle auf 0 steht
            # (`score >= 0` liess eine 0 durch). Vorher hing das Tor an der Schwelle.
            unique, _am_tor = _hartes_tor(unique)
            unique, verworfen_schwelle = _filter_nach_schwelle(
                unique, min_score_threshold)
            verworfen_schwelle += _am_tor
            filterstufen["kein_muss_keyword"] = ohne_muss
            filterstufen["unter_schwelle"] = max(
                0, verworfen_schwelle - ohne_muss)
    verluste["punkte_filter"] = before - len(unique)
    if verluste.get("zu_alt"):
        # #1334: auch im Trichter und in der Leer-Diagnose sichtbar.
        filterstufen["zu_alt"] = verluste["zu_alt"]
    if before > len(unique):
        logger.info("Score-Filter: %d von %d Stellen verworfen (Score < %d, "
                    "davon %d ohne MUSS-Keyword)",
                    before - len(unique), before, min_score_threshold, ohne_muss)

    # === Post-Search Cleanup (#153, #154) ===
    cleanup = _post_search_cleanup(db, unique)
    unique = cleanup["jobs"]
    for _k in ("duplikate_db", "blacklist", "bereits_bewertet"):
        verluste[_k] = cleanup["stats"].get(_k, 0)

    # v1.7.22 (#941): Stufe 1 der Kaskade — erkannte Wiedergaenger
    # bekommen endlich eine Konsequenz. Vorher wurden sie erkannt, als
    # NICHT_EMPFOHLEN markiert und trotzdem als aktive Stelle angelegt;
    # aus Nutzersicht sah das aus, als funktioniere die Erkennung nicht.
    try:
        from ..services.stellen_automatik import anwenden as _automatik
        _beworben = set()
        try:
            for _a in db.get_applications():
                if _a.get("job_hash"):
                    _beworben.add(_a["job_hash"])
        except Exception:
            pass
        _vor_automatik = len(unique)
        _erg = _automatik(db, unique, beworbene_hashes=_beworben)
        unique = _erg["jobs"]
        verluste["wiedergaenger_ignoriert"] = _vor_automatik - len(unique)
        for _k, _v in _erg["zaehler"].items():
            if _v:
                filterstufen[_k] = _v
    except Exception as e:  # pragma: no cover - Automatik darf nie blockieren
        logger.warning("Wiedergaenger-Automatik uebersprungen: %s", e)

    # v1.7.94 (#950 AK 3/4): echte Fahrstrecke und Fahrzeit, wenn ein
    # Routing-Schluessel eingerichtet ist — erst HIER, nach allen Filtern,
    # damit das Tageskontingent nicht fuer Stellen draufgeht, die gleich
    # verworfen werden. Ohne Schluessel passiert nichts (AK 5).
    try:
        from ..services import routing as _routing
        if _routing.aktiv(db):
            from ..services.geocoding_service import get_user_coordinates as _start
            _rout = _routing.fuer_stellen(db, unique, _start(db))
            logger.info("Routing (#950): %d Fahrstrecken, Befund %s",
                        _rout["berechnet"], _rout["befund"])
            # Die Route kam nach den Filtern, also nach dem Score. Ohne
            # Neuberechnung stuende die Fahrstrecke an der Stelle und
            # waere trotzdem nicht im gespeicherten Score (AK 6).
            for _j in unique:
                if _j.get("fahrstrecke_km") is not None:
                    _j["score"] = calculate_score(_j, criteria)
    except Exception as _exc:  # pragma: no cover — nie den Lauf stoppen
        logger.debug("Routing uebersprungen (#950): %s", _exc)

    # v1.7.108 (#1041, B54): Jobware- und ingenieur.de-Stellen aus v1.7.104
    # bis v1.7.107 tragen Kommentar-Reste und eine Kennung aus dem Titel MIT
    # Rest. VOR dem Speichern richtigstellen — sonst sortiert die
    # Duplikat-Erkennung jeden sauberen Neufund ueber die URL als `duplikat`
    # des verfaelschten Eintrags aus. Idempotent; ohne Befund passiert nichts.
    try:
        from ..services import karten_heilung as _heilung
        from ..services.geocoding_service import get_user_coordinates as _wohnort
        _heilung.heilen(db, koordinaten=_wohnort(db),
                        bewerten=lambda _z: calculate_score(_z, criteria))
    except Exception as _exc:  # pragma: no cover — nie den Lauf stoppen
        logger.warning("Kartenleser-Heilung uebersprungen (#1041): %s", _exc)

    bilanz = laufbilanz(len(all_jobs), len(unique), verluste)
    if bilanz["offen"]:
        logger.warning("Suchlauf-Bilanz geht nicht auf (#1334): %s", bilanz)

    save_stats = db.save_jobs(unique) or {}
    new_per_source = save_stats.get("new_per_source", {}) if isinstance(save_stats, dict) else {}
    db.set_profile_setting("last_search_at", time.strftime("%Y-%m-%dT%H:%M:%S"))

    # v1.6.5 (#553): pro Quelle ermitteln, wie viele Stellen nach Filtering
    # uebrig geblieben sind (= in `unique` enthalten).
    filtered_per_source: dict[str, int] = {}
    for j in unique:
        s = j.get("source") or "unbekannt"
        filtered_per_source[s] = filtered_per_source.get(s, 0) + 1

    # #1435: "ok ohne Treffer" nur, wenn die Quelle auch geantwortet hat.
    # Antwortete JEDER Abruf mit einem Fehlerstatus, ist das ein Fehler mit
    # Klasse — sichtbar in der Diagnose, statt einer stillen Abschaltung.
    for quelle, status_info in source_status.items():
        if status_info.get("status") != "ok" or status_info.get("count", 0) > 0:
            continue
        _fehlschlag = _rohtreffer.http_fehlschlag(quelle)
        if _fehlschlag:
            _code, _anzahl = _fehlschlag
            status_info.update(
                status="error",
                detail=f"HTTP {_code} bei {_anzahl} Abruf{'en' if _anzahl != 1 else ''}",
                error_class=klasse_fuer_http_status(_code))

    # #432: Persist scraper health after each search
    for quelle, status_info in source_status.items():
        # v1.7.148 (#1141): eine uebersprungene Quelle ist nicht gelaufen. Sie
        # bekam bisher einen Fehler gebucht (jeder Lauf einen mehr) — und
        # damit eine Fehlerserie, die sie nie erzeugt hat.
        if status_info.get("status") == "skipped":
            continue
        try:
            db.update_scraper_health(
                quelle, status_info["status"],
                status_info.get("count", 0),
                status_info.get("time_s", 0),
                status_info.get("detail"),
                filtered_count=filtered_per_source.get(quelle, 0),
                new_count=new_per_source.get(quelle, 0),
                # #995: was die QUELLE geliefert hat, vor dem
                # adaptereigenen Keyword-Filter. None heisst
                # "nicht gemeldet", nicht "null gesehen".
                seen_count=_rohtreffer.stand(quelle),
                error_class=status_info.get("error_class"),  # #720
            )
        except Exception as e:
            logger.debug("Scraper health update failed for %s: %s", quelle, e)

    # #432: Auto-deactivate scrapers with 10+ consecutive failures.
    # #721: Backstop nur noch fuer Quellen OHNE Fehlerklasse (Altdaten) bzw.
    # ohne geplanten Probe-Run. Klassifizierte Fehler werden bereits in
    # update_scraper_health differenziert behandelt (server_weg/blockiert ->
    # pausiert-mit-Probe, tot/kaputt -> hart). Eine pausierte Quelle
    # (reactivate_at gesetzt) wird hier NICHT hart abgeschaltet.
    try:
        for h in db.get_scraper_health():
            if (h.get("consecutive_failures", 0) >= 10 and h.get("is_active")
                    and not h.get("reactivate_at")):
                db.toggle_scraper(h["scraper_name"], False)
                logger.info("Scraper '%s' nach %d Fehlern auto-deaktiviert",
                            h["scraper_name"], h["consecutive_failures"])
    except Exception as e:
        logger.debug("Scraper auto-deactivation check failed: %s", e)

    result_data = {
        "total": len(unique),
        # #1033: davon AKTIV in der Liste gelandet. `total` enthaelt auch
        # die Stellen, die beim Speichern sofort ausgeblendet wurden
        # (Wiedergaenger, Duplikate) — der Hinweis in der Navigation
        # nennt beides, statt eine der Zahlen fuer die andere auszugeben.
        "neu_aktiv": sum(new_per_source.values()) if isinstance(new_per_source, dict) else None,
        "quellen": {q: sum(1 for j in unique if j.get("source") == q) for q in quellen},
        "quellen_status": source_status,  # #316: Per-Source Fokus-Modus
        "adapter_pfad": "v2" if _use_adapters else "legacy",  # #499 Beta.12
    }
    # C97 (#1087 C8): die erste Trefferliste wirkt fertig, fuellt sich aber
    # erst durch das Nachladen — im Praxislauf hatten 32 von 44 Stellen
    # keinen Anzeigentext. Der Lauf sagt das jetzt selbst.
    try:
        from ..services.datenguete import MIN_BESCHREIBUNG as _MIN_TEXT
        result_data["ohne_volltext"] = sum(
            1 for j in unique
            if len((j.get("description") or "").strip()) < _MIN_TEXT)
    except Exception:  # pragma: no cover
        pass
    # #1394: Quellen ohne eigene Suche: geliefert / durch den Filter / mit
    # Pflichttreffer im Titel. Ein undichter Filter faellt so sofort auf
    # (177 von 300 bei 3 echten Treffern wuerde hier ins Auge springen).
    try:
        _bilanz = _rohtreffer.bilanz()
        if _bilanz:
            result_data["quellen_abgleich"] = _bilanz
    except Exception:  # pragma: no cover
        pass
    if cleanup["stats"]:
        result_data["bereinigung"] = cleanup["stats"]
    # #1334: wo die gelieferten Treffer geblieben sind - je Grund eine Zahl.
    result_data["bilanz"] = bilanz
    if alter_grenze_tage is not None:
        result_data["alter_grenze_tage"] = alter_grenze_tage
    if any(filterstufen.values()):
        result_data["filterstufen"] = dict(filterstufen)
        # #813 AK 3: die knapp Gescheiterten als Stichprobe. Wer sieht,
        # dass fuenf Stellen bei Score 4 gegen eine Schwelle von 5
        # gelaufen sind, kann die Schwelle beurteilen — die blosse Zahl
        # "37 unter der Schwelle" laesst offen, ob sie richtig steht.
        if _knapp:
            result_data["knapp_gescheitert"] = _knapp
        # #813 AK 4: welches Ausschluss-Keyword hat wie oft gefeuert.
        if _ausloeser:
            result_data["ausschluss_ausloeser"] = _ausloeser
    if _abgeleitet:
        result_data["suchbegriffe_abgeleitet"] = {
            "keywords": _stand["keywords_plus"],
            "hinweis": _stand.get("hinweis", ""),
            "naechster_schritt": _stand.get("naechster_schritt", ""),
        }
    if not _hat_muss:
        result_data["ohne_muss_ungefiltert"] = (
            "Es sind keine MUSS-Begriffe gesetzt, deshalb wurde nichts "
            "aussortiert — die Liste ist nach Passung sortiert, aber "
            "vollständig. Mit suchkriterien_setzen(keywords_muss=[...]) "
            "wird sie enger.")

    # v1.6.9 (#548): Counter konsequent aus source_status ableiten — sonst
    # kommen Diskrepanzen zwischen `total` (Eingangs-Liste) und `source_status`
    # (tatsaechlich gelaufene Quellen) zustande, die in "10/18" enden ohne
    # dass sich die Mathematik nachvollziehen laesst.
    ok_count = sum(1 for s in source_status.values() if s.get("status") == "ok")
    skipped_count = sum(1 for s in source_status.values() if s.get("status") == "skipped")
    timeout_count = sum(1 for s in source_status.values() if s.get("status") == "timeout")
    error_count = sum(1 for s in source_status.values() if s.get("status") == "error")
    sources_total = len(source_status)
    successful_sources = ok_count
    msg_parts = [
        f"{len(unique)} Stellen gefunden ({ok_count} von {sources_total} Quellen ok"
        + (f", {skipped_count} uebersprungen" if skipped_count else "")
        + (f", {timeout_count} Timeout" if timeout_count else "")
        + (f", {error_count} Fehler" if error_count else "")
        + ")"
    ]
    # #337: Nutzerfreundliche Meldungen bei Timeout/Fehler
    timeout_sources = [q for q, s in source_status.items() if s.get("status") == "timeout"]
    error_sources = [q for q, s in source_status.items() if s.get("status") == "error"]
    if timeout_sources:
        names = ", ".join(SOURCE_REGISTRY.get(q, {}).get("name", q) for q in timeout_sources)
        msg_parts.append(f"Timeout: {names} (Tipp: Lass Claude gezielt auf diesen Portalen suchen)")
    if error_sources:
        names = ", ".join(SOURCE_REGISTRY.get(q, {}).get("name", q) for q in error_sources)
        msg_parts.append(f"Fehler: {names}")
    other_skipped = [q for q in skipped_sources if q not in timeout_sources and q not in error_sources]
    if other_skipped:
        msg_parts.append(f"Uebersprungen: {', '.join(other_skipped)}")
    stats = cleanup["stats"]
    if stats.get("duplikate_db") or stats.get("blacklist") or stats.get("bereits_bewertet") or stats.get("bereits_beworben"):
        details = []
        if stats.get("duplikate_db"):
            details.append(f"{stats['duplikate_db']} bereits bekannt")
        if stats.get("blacklist"):
            details.append(f"{stats['blacklist']} Blacklist")
        if stats.get("bereits_bewertet"):
            details.append(f"{stats['bereits_bewertet']} bereits bewertet")
        if stats.get("bereits_beworben"):
            details.append(f"{stats['bereits_beworben']} bereits beworben")
        msg_parts.append(f"Bereinigt: {', '.join(details)}")

    _verlust_satz = bilanz_satz(bilanz, alter_grenze_tage)
    if _verlust_satz:
        msg_parts.append(_verlust_satz)

    # G17 (#744, v1.7.4): 0-Treffer-Diagnostik — sagen WARUM nichts kam,
    # statt einen Einsteiger mit "0 Stellen gefunden" raten zu lassen.
    if not unique:
        diagnose = zero_treffer_diagnose(
            stats, source_status, ok_count, error_count, timeout_count,
            filterstufen=filterstufen, quellen_konfiguriert=len(quellen),
            alter_grenze_tage=alter_grenze_tage)
        result_data["diagnose"] = diagnose
        msg_parts.append(diagnose)
        # #1334 (Rest): nichts uebernommen, weil alles zu alt war - das Dashboard bietet
        # "Zeitraum erweitern" an (/api/jobsuche/last liest diesen Merker).
        try:
            from ..services import suchzeitraum as _suchzeitraum
            _entfernt = sum(stats.get(k, 0) for k in (
                "duplikate_db", "blacklist", "bereits_bewertet", "bereits_beworben"))
            if alter_grenze_tage and _suchzeitraum.alles_zu_alt(filterstufen, _entfernt):
                result_data["alles_zu_alt"] = True
        except Exception:  # pragma: no cover - die Meldung steht ohnehin
            pass

    # #1090 AK 5: Stellen mit Ort, aber ohne Entfernung nachholen —
    # begrenzt je Lauf, eine Anfrage je verschiedenem Ort.
    try:
        from ..services import eigener_standort as _standort
        _nach = _standort.nachholen(db)
        if _nach.get("stellen"):
            result_data["entfernungen_nachgeholt"] = _nach["stellen"]
    except Exception as _exc:
        logger.debug("Entfernungen nicht nachgeholt: %s", _exc)

    # #1038 Punkt 4: Treffer, die den Filter passiert haben und keinen
    # Anzeigentext tragen — genau diese laedt text_nachzug danach im
    # Hintergrund nach. Verworfene Treffer loesen keinen Abruf aus (#1057).
    try:
        from ..services.datenguete import MIN_BESCHREIBUNG as _min_text
        result_data["ohne_anzeigentext"] = [
            j["hash"] for j in unique
            if j.get("hash") and j.get("url") and not j.get("is_search_url")
            and len((j.get("description") or "").strip()) < _min_text]
    except Exception as _exc:  # pragma: no cover
        logger.debug("Treffer ohne Text nicht gemerkt: %s", _exc)
    # #1307: die neuen Treffer dieses Laufs - auf sie wenden die eigenen Regeln
    # (services/gespeicherte_filter.nach_suche) ihre Bedingungen an.
    result_data["neue_treffer"] = [j["hash"] for j in unique if j.get("hash")]

    db.update_background_job(
        job_id, "fertig", progress=100,
        message=" | ".join(msg_parts),
        result=result_data,
    )


def _fortschritt_sicher(db, job_id, progress: int, message: str) -> None:
    """Fortschritt melden, ohne dass ein Schreibfehler die Arbeit abbricht (#1118)."""
    try:
        db.update_background_job(job_id, "running", progress=progress, message=message)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Fortschritt des Suchlaufs nicht gespeichert: %s", exc)


# Klartext fuer die Filterstufen (#813). Die internen Schluessel sagen
# dem Nutzer nichts; "kein_muss_keyword" ist kein Satz.
_STUFEN_TEXT = {
    "kein_muss_keyword": "ohne MUSS-Keyword",
    "unter_schwelle": "unter der Score-Schwelle",
    # v1.7.68 (#968): in der Betriebsart `gewichtet` ist "ohne
    # Pflichttreffer" keine Verwerfung mehr, sondern eine Gruppe. Beide
    # Zeilen muessen trotzdem im Trichter stehen — sonst sieht ein Lauf
    # mit 50 behaltenen und 262 uebergangenen Stellen aus wie ein Lauf
    # ohne jede Filterung (#813).
    "ohne_pflichttreffer_behalten": "ohne Pflichttreffer, trotzdem behalten",
    "ohne_pflichttreffer_ueber_grenze": (
        "ohne Pflichttreffer und über der Behalten-Grenze"),
    "automatisch_aussortiert": "automatisch aussortiert (Wiedergänger)",
    "ignoriert": "als Wiedergänger ignoriert",
    # #1250: ohne Anzeigentext sortiert die Automatik nicht aus.
    "wiedergaenger_ohne_text": (
        "wie frühere Wiedergänger, aber ohne Anzeigentext behalten"),
    # #1334: der Altersfilter zaehlt mit.
    "zu_alt": "älter als die Altersgrenze",
}


#: #1334: die Verlustgruende der Laufbilanz, in Klartext. Jeder Schluessel,
#: den `run_search` in `verluste` schreibt, steht hier.
VERLUST_TEXT = {
    "im_lauf_doppelt": "im Lauf doppelt (dieselbe Anzeige aus mehreren Quellen)",
    "zu_alt": "älter als die Altersgrenze",
    "punkte_filter": "an Pflichtbegriffen oder Punkteschwelle gescheitert",
    "duplikate_db": "schon in deiner Liste",
    "blacklist": "auf deiner Sperrliste",
    "bereits_bewertet": "früher schon aussortiert",
    "wiedergaenger_ignoriert": "wie früher aussortierte Stellen (Wiedergänger)",
}

#: Diese Gruende nennt die Abschlussmeldung schon unter "Bereinigt".
_VERLUST_SCHON_GEMELDET = ("duplikate_db", "blacklist", "bereits_bewertet")


def laufbilanz(geliefert: int, uebergeben: int, verluste: dict) -> dict:
    """Wo sind die gelieferten Treffer geblieben? (#1334)

    `geliefert` sind alle Treffer der Quellen, `uebergeben` die, die zum
    Speichern gehen. Die Differenz muss in `verluste` stehen, je Grund eine
    Zahl. `offen` ist der Rest, den keine Stufe gezaehlt hat - er muss 0
    sein; alles andere ist ein stiller Verlust.
    """
    gezaehlt = {k: int(v) for k, v in (verluste or {}).items() if v}
    return {
        "geliefert": int(geliefert),
        "uebergeben": int(uebergeben),
        "verluste": gezaehlt,
        "offen": int(geliefert) - int(uebergeben) - sum(gezaehlt.values()),
    }


def bilanz_satz(bilanz: dict, alter_grenze_tage=None) -> str:
    """Ein Satz fuer die Abschlussmeldung: was nicht uebernommen wurde (#1334)."""
    teile = []
    for k, n in sorted((bilanz or {}).get("verluste", {}).items(), key=lambda p: -p[1]):
        if not n or k in _VERLUST_SCHON_GEMELDET:
            continue
        text = VERLUST_TEXT.get(k, k)
        if k == "zu_alt" and alter_grenze_tage:
            text = f"älter als {alter_grenze_tage} Tage"
        teile.append(f"{n} {text}")
    return ("Nicht übernommen: " + ", ".join(teile)) if teile else ""


def _trichter_belege(stellen, schwelle, stichprobe=5):
    """Belege zum Filtertrichter, VOR dem Filtern eingesammelt (#813).

    Der Trichter aus #940 zaehlt, wie viele Stellen an welcher Stufe
    verworfen wurden. Das beantwortet nicht die eigentliche Frage: **ist
    die Schwelle richtig gesetzt, und kostet ein einzelnes
    Ausschluss-Keyword den halben Lauf?**

    Zwei Belege, die genau das beantworten:

    * die knapp Gescheiterten — Stellen unterhalb, aber nahe der
      Schwelle. Fuenf Stellen bei Score 4 gegen eine Schwelle von 5
      sind ein anderer Befund als fuenf Stellen bei Score 0.
    * die ausloesenden Ausschluss-Keywords mit ihrer Haeufigkeit. Ein
      einzelnes zu breites Wort ist im Trichter unsichtbar, in dieser
      Liste steht es oben.

    Beides muss VOR dem Filtern entstehen — danach sind die Stellen weg.

    Returns:
        `(knapp, ausloeser)`. Beide leer, wenn es nichts zu belegen gibt.
    """
    knapp, ausloeser = [], {}
    for job in stellen or []:
        kw = job.get("_ko_ausschluss")
        if kw:
            ausloeser[str(kw).lower()] = ausloeser.get(str(kw).lower(), 0) + 1
        try:
            punkte = float(job.get("score") or 0)
        except (TypeError, ValueError):
            # Ein unlesbarer Score ist kein Grund, den ganzen Lauf zu
            # verlieren — der Beleg ist eine Zugabe, keine Bedingung.
            continue
        # "Knapp" heisst: die Stelle hat einen fachlichen Anker und ist
        # trotzdem gescheitert. Eine Stelle ohne MUSS-Treffer ist nicht
        # knapp, sondern nicht gemeint (#940).
        if punkte < schwelle and not job.get("_ko_kein_muss") and punkte > 0:
            knapp.append({
                "titel": (job.get("title") or "")[:70],
                "firma": (job.get("company") or "")[:40],
                "score": punkte,
                "fehlt_zur_schwelle": round(schwelle - punkte, 1),
            })
    knapp.sort(key=lambda e: -e["score"])
    ergebnis_knapp = knapp[:stichprobe]
    if ergebnis_knapp:
        ergebnis_knapp = {
            "schwelle": schwelle,
            "anzahl": len(knapp),
            "beispiele": ergebnis_knapp,
            "hinweis": (
                f"{len(knapp)} Stelle(n) haben einen fachlichen Anker und "
                f"blieben trotzdem unter der Schwelle von {schwelle}. "
                "Mit scoring_konfigurieren() lässt sie sich anpassen."),
        }
    else:
        ergebnis_knapp = {}
    if ausloeser:
        top = sorted(ausloeser.items(), key=lambda p: -p[1])[:8]
        ausloeser = {
            "begriffe": [{"keyword": k, "treffer": n} for k, n in top],
            "hinweis": (
                "So oft hat ein AUSSCHLUSS-Keyword eine Stelle verworfen. "
                "Steht ein Begriff weit oben, ist er womöglich zu breit "
                "— suchkriterien_bearbeiten() korrigiert das."),
        }
    else:
        ausloeser = {}
    return ergebnis_knapp, ausloeser


def zero_treffer_diagnose(stats, source_status, ok_count, error_count,
                          timeout_count, filterstufen=None,
                          quellen_konfiguriert=0, alter_grenze_tage=None) -> str:
    """G17 (#744, v1.7.4): Erklaert, warum eine Suche 0 NEUE Stellen brachte.

    Prioritaet: (0) der Filter hat den Grossteil verworfen, (1) alles
    bereinigt/bekannt, (2) gar keine Quelle gelaufen, (3) alle Quellen
    mit Fehler/Timeout, (4) alle uebersprungen, (5) Quellen ok, aber
    Suchbegriffe treffen nichts.

    v1.7.26 (#813 Problem 3): Stufe 0 ist neu, und sie steht bewusst
    VOR der Bereinigungs-Meldung. Im belegten Lauf vom 06.08.2026 kamen
    389 Rohtreffer, 387 starben am Filter und 2 waren bereits bekannt —
    gemeldet wurde: *"alle 2 waren schon bekannt [...] Bei haeufigen
    Suchen ist das normal."*

    Diese Meldung beruhigt bei einem Befund, der eine Warnung waere.
    Sie war nicht falsch, sie war nur der kleinste Teil der Wahrheit:
    die Reihenfolge der Verzweigungen entschied darueber, welcher Teil
    genannt wird.
    """
    stufen = {k: v for k, v in (filterstufen or {}).items() if v}
    rohtreffer = sum((s or {}).get("count", 0)
                     for s in (source_status or {}).values())
    entfernt = sum(
        (stats or {}).get(k, 0)
        for k in ("duplikate_db", "blacklist", "bereits_bewertet", "bereits_beworben")
    )

    # Warnung, wenn das Portfolio ueberwiegend nicht laeuft. Sie haengt
    # sich an JEDE Begruendung an — die Ursache kann in beiden Teilen
    # liegen, und der Nutzer soll nicht raten muessen.
    warnung = ""
    gelaufen = len(source_status or {})
    if quellen_konfiguriert and gelaufen < quellen_konfiguriert / 2:
        warnung = (f" ACHTUNG: nur {gelaufen} von {quellen_konfiguriert} "
                   "konfigurierten Quellen sind überhaupt gelaufen — "
                   "der Rest ist deaktiviert, defekt oder übersprungen. "
                   "scraper_diagnose() zeigt, welche.")

    # #1334: hat (fast) alles der Altersfilter genommen, ist das keine Frage
    # der Kriterien - die Meldung nennt die Grenze und den naechsten Schritt.
    zu_alt = stufen.get("zu_alt", 0)
    from ..services import suchzeitraum as _suchzeitraum
    if _suchzeitraum.alles_zu_alt(stufen, entfernt):
        grenze = f"{alter_grenze_tage} Tage" if alter_grenze_tage else "die Altersgrenze"
        _vorschlag = _suchzeitraum.vorschlag(alter_grenze_tage)
        erweitern = (
            f" Oder den Zeitraum erweitern: im Dashboard steht nach dem Lauf "
            f"der Knopf „Zeitraum erweitern“ ({_vorschlag['neu']} Tage)."
            if _vorschlag else "")
        return (
            f"Die Quellen lieferten Treffer, aber {zu_alt} davon waren älter "
            f"als {grenze} und wurden deshalb nicht übernommen. Die Grenze "
            "richtet sich nach dem Abstand zur letzten Suche (mindestens "
            "7 Tage, beim ersten Lauf 21). Nächster Schritt: weitere Quellen "
            "oder breitere Suchbegriffe bringen frischere Anzeigen; ein "
            "späterer Lauf schaut entsprechend weiter zurück." + erweitern + warnung
        )
    if stufen and sum(stufen.values()) >= max(1, entfernt):
        teile = ", ".join(f"{v} {_STUFEN_TEXT.get(k, k)}"
                          for k, v in sorted(stufen.items(),
                                             key=lambda p: -p[1]))
        return (
            f"{rohtreffer} Rohtreffer aus den Quellen, davon am Filter "
            f"verworfen: {teile}"
            + (f"; {entfernt} waren bereits bekannt" if entfernt else "")
            + ". Das ist KEIN leerer Markt, sondern das Ergebnis deiner "
            "Kriterien. scoring_konfigurieren() zeigt die Regler, "
            "suchkriterien_anzeigen() die Keywords." + warnung
        )
    if entfernt:
        return (
            f"Die Quellen lieferten Treffer, aber alle {entfernt} waren "
            "schon bekannt, bewertet oder geblacklistet — es gibt gerade "
            "nichts Neues. Bei häufigen Suchen ist das normal." + warnung
        )
    if not source_status:
        return (
            "Keine Quelle wurde tatsächlich durchsucht — alle "
            "ausgewählten Quellen wurden vorab übersprungen "
            "(defekt, deaktiviert oder nur manuell nutzbar). "
            "Prüfe quellen_health_check() oder aktiviere andere Quellen."
        )
    if ok_count == 0 and (error_count or timeout_count):
        return (
            f"Keine Quelle hat geliefert ({error_count} Fehler, "
            f"{timeout_count} Timeout). Vermutlich Netzwerk- oder "
            "Portal-Problem — prüfe quellen_health_check() und "
            "versuche es später erneut."
        )
    if ok_count == 0:
        return (
            "Alle Quellen wurden übersprungen (defekt oder deaktiviert). "
            "Aktiviere andere Quellen (Einstellungen › Quellen) oder "
            "prüfe quellen_health_check()."
        )
    return (
        f"{ok_count} Quelle(n) liefen fehlerfrei, fanden aber nichts "
        "zu deinen Suchbegriffen. Versuche breitere Keywords "
        "(weniger MUSS-Begriffe), prüfe Region/Entfernung oder "
        "nimm weitere Quellen dazu (keyword_vorschlaege() hilft)."
    )


def stelle_hash(domain: str, title: str) -> str:
    """Create a deterministic hash for deduplication.

    Uses domain + normalized title to prevent duplicates from URL changes.
    """
    normalized = re.sub(r'[^a-z0-9]', '', title.lower())
    raw = f"{domain}|{normalized}"
    return hashlib.md5(raw.encode()).hexdigest()[:12]


# Heuristik fuer "URL zeigt auf Suchergebnis-Seite statt konkrete Stellenanzeige" (#436).
# Wenn eine Stellen-URL auf eine generische Suchseite zeigt, kann der User sie nicht
# direkt oeffnen — der Scraper hat keine Detail-URL extrahiert, nur die Such-URL.
_SEARCH_URL_PATH_PATTERNS = (
    "/jobs/search",           # linkedin.com/jobs/search/?keywords=...
    "/projekte?",             # freelancermap.de/projekte?query=, freelance.de/projekte?skills=
    "/projekte/",             # Liste/Kategorie-Seiten ohne Detail-Slug
    "/projects/search",
    "/search/project",        # freelance.de/search/project.php
    "/stellenangebote?",      # stepstone /stellenangebote?where=...
    "/jobs?",                 # indeed.de/jobs?q=
    "/jobs/suche",            # xing.com/jobs/suche?...
    "/suche?",                # generic /suche?q=
    "/jobsuche/suche",        # arbeitsagentur.de/jobsuche/suche (auch ohne ?)
)
# v1.7.9 (#763): Pfade, die als GANZER Pfad (Portal-Wurzel, ohne weiteren
# Slug-Anteil) eine Suchseite sind — z.B. indeed.de/jobs, xing.com/jobs,
# arbeitsagentur.de/jobsuche. Bewusst NUR als exakter Pfad: "/jobs/12345"
# ist eine echte XING-Detail-URL und darf NICHT als Suche gelten, sonst
# blockieren wir stellenbeschreibung_nachladen (Regression).
_SEARCH_URL_BARE_PATHS = (
    "/jobs", "/jobsuche", "/stellenangebote", "/stellenmarkt",
    "/suche", "/projekte", "/jobboerse",
)
_SEARCH_URL_QUERY_KEYS = (
    "query=", "keywords=", "q=", "skills=", "search=",
    "searchterm=", "what=", "suchbegriff=",
)
# Konkrete Detail-URL-Marker — gewinnen gegenueber generischen Such-Pattern.
_DETAIL_URL_PATH_MARKERS = (
    "/jobs/view/",            # linkedin.com/jobs/view/1234
    "/projekt/",              # freelancermap.de/projekt/titel-id
    "/project/",
    "/stellenanzeige",        # stepstone konkrete Anzeige
    "/stellenangebote--",     # stepstone slug-artige Detail-URLs (SEO-Format mit --)
    "/job/view",
    "/viewjob",               # indeed.com/viewjob?jk=...
    "/stelle/",
    "/position/",
)


def is_search_result_url(url: str) -> bool:
    """Return True if *url* looks like a generic search result page rather
    than a concrete job listing (#436).

    Best-effort heuristic: concrete detail-URL markers (``/jobs/view/``,
    ``/projekt/<slug>``, ``/viewjob?jk=``, ...) outrank the generic search
    patterns, so detail URLs that happen to contain a query string are
    still classified as details. URLs that match known search paths or
    that carry typical search query parameters (``?keywords=``, ``?q=``,
    ...) are classified as search URLs.

    Empty/missing URLs return False — callers handle missing URLs separately.
    """
    if not url or not isinstance(url, str):
        return False
    u = url.lower().strip()
    if not u.startswith(("http://", "https://")):
        return False

    # Strip scheme+host to look at path+query only
    try:
        without_scheme = u.split("://", 1)[1]
        host = without_scheme.split("/", 1)[0]
        path_and_query = "/" + without_scheme.split("/", 1)[1] if "/" in without_scheme else "/"
    except Exception:
        host = ""
        path_and_query = u
    path_only = path_and_query.split("?", 1)[0].split("#", 1)[0]

    # Detail markers win. We require at least one alphanumeric char after
    # the marker so ".../projekt/" (empty suffix) stays a search-style URL.
    # v1.7.9 (#763): nur gegen den PFAD pruefen — sonst wuerde eine Such-URL
    # mit "?ref=/jobs/view/123" faelschlich als Detail-URL durchgehen.
    for marker in _DETAIL_URL_PATH_MARKERS:
        idx = path_only.find(marker)
        if idx < 0:
            continue
        rest = path_only[idx + len(marker):]
        if re.match(r"[a-z0-9]", rest):
            return False

    # v1.7.9 (#763): Portal-Wurzel als GANZER Pfad = Suchseite
    # (indeed.de/jobs, xing.com/jobs, arbeitsagentur.de/jobsuche).
    if path_only.rstrip("/") in _SEARCH_URL_BARE_PATHS:
        return True

    # v1.7.9 (#763): stepstone-SEO-Suchpfade. PBP baut diese Form in
    # handoff.py SELBST ("/jobs/{keyword_pfad}"), erkannte sie aber nicht.
    # Detail-URLs von stepstone tragen "--" im Slug (_DETAIL_URL_PATH_MARKERS
    # "/stellenangebote--"), Suchpfade nicht.
    if "stepstone." in host and "--" not in path_only:
        if path_only.startswith(("/jobs/", "/stellenangebote/")):
            return True

    for pat in _SEARCH_URL_PATH_PATTERNS:
        if pat in path_and_query:
            return True

    # Query-param based matches (e.g. ...?keywords=plm&...)
    if "?" in path_and_query:
        query = path_and_query.split("?", 1)[1]
        for key in _SEARCH_URL_QUERY_KEYS:
            if key in query:
                return True

    return False


def extract_jobposting_jsonld(html: str, max_chars: int | None = None) -> dict:
    """Extrahiert JobPosting-Daten aus JSON-LD-Script-Tags.

    v1.7.0-beta.52 (#624 Phase 3): aus fetch_description_from_detail
    extrahiert, damit jeder HTML-Scraper strukturierte Daten lesen
    kann (statt eigene Parser zu schreiben).

    Liefert ein dict mit den Standard-JobPosting-Feldern (siehe
    schema.org/JobPosting):

        title, description, datePosted, validThrough,
        employmentType, hiringOrganization (dict), jobLocation (dict),
        baseSalary (dict), industry, qualifications, ...

    Description ist plain-text (HTML gestripped, max max_chars Zeichen).

    Liefert {} wenn keine JobPosting-JSON-LD im HTML.
    """
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "html.parser")
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(script.string or "")
                items = data if isinstance(data, list) else data.get("@graph", [data])
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    if item.get("@type") != "JobPosting":
                        continue
                    result = dict(item)
                    desc = item.get("description", "")
                    if desc:
                        # #1047: mit Absaetzen, Listen und Ueberschriften —
                        # `separator=" "` machte daraus einen Absatz, und das
                        # Nachladen reparierte deshalb nichts.
                        from .html_text import gegliederter_text
                        text = gegliederter_text(desc)
                        # #1048: die Vorgabe war 2000 — dieselbe Falle,
                        # die #952 aus `fetch_description_from_detail`
                        # entfernt hat. Der einzige Aufrufer im Paket gibt
                        # die Notbremse mit; ein neuer ohne Argument haette
                        # wieder still gekappt.
                        if max_chars is None:
                            from .textgrenzen import SPEICHER_MAX
                            max_chars = SPEICHER_MAX
                        result["description"] = text[:max_chars]
                    return result
            except Exception:
                continue
        return {}
    except Exception:
        return {}


def fetch_description_from_detail(url: str, client, *, timeout: float = 15,
                                  max_chars: int = None) -> str:
    """Fetch job description from a detail page via httpx.

    Tries JSON-LD first (via extract_jobposting_jsonld), then common
    HTML content selectors. Returns plain text description (max
    ``max_chars`` chars) or empty string.

    v1.7.23 (#952): Der Default war 2000 — und damit kappte ausgerechnet
    der REFETCH, der duenne Beschreibungen heilen soll. Die Kette aus
    #622 und #756 (unbewertet fuehren, Volltext nachladen, Snapshot
    festschreiben) lief deshalb ins Leere: sie holte zuverlaessig immer
    wieder denselben halben Text. Jetzt greift die Notbremse aus
    `textgrenzen`, nicht die alte Anzeige-Grenze.
    """
    from .textgrenzen import SPEICHER_MAX
    if max_chars is None:
        max_chars = SPEICHER_MAX
    try:
        resp = client.get(url, timeout=timeout)
        if resp.status_code != 200:
            return ""
        return text_aus_html(resp.text, max_chars=max_chars)
    except Exception as e:
        logger.debug("Detail-fetch failed for %s: %s", url, e)
        return ""


def text_aus_html(html: str, *, max_chars: int | None = None) -> str:
    """Den Anzeigentext aus einer bereits GEHOLTEN Seite lesen (#1014).

    Herausgezogen, weil `services/nachladen.py` die Seite ohnehin schon
    hat: es prueft den HTTP-Status, um "weg" von "geblockt" von "lebt
    aber unlesbar" zu unterscheiden. Ohne diese Trennung haette jeder
    Nachladeversuch die Seite ZWEIMAL geholt — einmal fuer den Status,
    einmal fuer den Text. Bei 379 Stellen ohne Beschreibung waeren das
    758 Abrufe statt 379.

    Gefunden vom eigenen Test, der die Aufrufe zaehlt.
    """
    return seite_lesen(html, max_chars=max_chars)[0]


def seite_lesen(html: str, *, max_chars: int | None = None) -> tuple[str, dict]:
    """Text und Nebenbefunde einer geholten Seite: (text, extras).

    `extras["gehalt_text"]` traegt den Gehaltskasten einer LinkedIn-Seite
    (#1085) — er wird aus dem Text entfernt und eigens ausgewertet.
    """
    from .textgrenzen import SPEICHER_MAX
    if max_chars is None:
        max_chars = SPEICHER_MAX
    extras: dict = {}
    try:
        from bs4 import BeautifulSoup
        from .html_text import gegliederter_text

        # Strategy 1: JSON-LD structured data — uses zentralen Helper
        jp = extract_jobposting_jsonld(html, max_chars=max_chars)
        if jp.get("description"):
            return jp["description"], extras

        soup = BeautifulSoup(html, "html.parser")
        # #1085: LinkedIn — Kasten zur Ansprechperson und Gehaltskasten
        # verlassen das DOM, BEVOR Text entsteht; dann der Beschreibungsblock.
        from . import linkedin_seite
        linkedin = linkedin_seite.ist_linkedin_seite(soup)
        if linkedin:
            extras = linkedin_seite.bereinigen(soup)
            el = linkedin_seite.beschreibung(soup)
            if el is not None:
                text = gegliederter_text(str(el))
                if len(text) > 100 and not linkedin_seite.nur_gehaltskasten(text):
                    return text[:max_chars], extras

        # Strategy 2: Common content selectors als Fallback
        for selector in [
            "[class*='job-description']", "[class*='jobDescription']",
            "[class*='stellenbeschreibung']", "[class*='description']",
            "[class*='detail-content']", "[class*='job-detail']",
            "article .content", "article", ".content-area",
            "[itemprop='description']", "main",
        ]:
            el = soup.select_one(selector)
            if el:
                # #1047: mit Absaetzen und Listen, wie der JSON-LD-Weg.
                text = gegliederter_text(str(el))
                if len(text) > 100:
                    if linkedin and linkedin_seite.nur_gehaltskasten(text):
                        return "", extras  # #1085: kein Anzeigentext
                    return text[:max_chars], extras

        return "", extras
    except Exception as e:
        logger.debug("HTML-Auswertung fehlgeschlagen: %s", e)
        return "", extras


def _parse_weights(criteria: dict) -> dict:
    """Parse and normalize scoring weights from criteria dict."""
    w = criteria.get("gewichtung", {})
    if isinstance(w, str):
        try:
            import json
            w = json.loads(w)
        except Exception:
            w = {}
    return {
        "muss": w.get("muss", 2),
        "plus": w.get("plus", 1),
        # #667 (B19, beta.84): Minus-Keywords als Gegenstueck zu Plus.
        # Weicher Malus pro Treffer — Default 1, analog zu plus.
        "minus": w.get("minus", 1),
        "remote": w.get("remote", 2),
        "naehe": w.get("naehe", 2),
        "fern_malus": w.get("fern_malus", 3),
        "gehalt": w.get("gehalt", 1),
        # v1.7.12 (#827, C32): Treffer, die NUR im Firmen-Werbeabsatz
        # stehen, zaehlen mit diesem Faktor. 0 wuerde falsche Ausschluesse
        # produzieren, 1 waere der alte Fehler — 0.25 laesst die Stelle
        # sichtbar, ohne dass Portfolio-Prosa Fach-Rollen ueberholt.
        "firmenabsatz_faktor": float(w.get("firmenabsatz_faktor", 0.25)),
    }


# v1.7.12 (#827, C32): Ueberschriften, mit denen Anzeigen den Aufgaben-
# oder Anforderungsteil einleiten. Bewusst breit — die Formulierungen
# variieren stark ("In deiner Mission bluehst du auf", "Dein Spielfeld").
# Alles VOR der ersten dieser Ueberschriften ist typischerweise die
# Firmen-Selbstdarstellung, deren Portfolio-Aufzaehlung ("allen voran PLM
# und ERP") sonst fachfremde Stellen nach oben spuelt.
_AUFGABEN_MARKER = (
    "aufgaben", "taetigkeiten", "tätigkeiten", "mission",
    "das erwartet dich", "was dich erwartet", "das erwartet sie",
    "deine rolle", "ihre rolle", "die rolle", "dein spielfeld",
    "das machst du", "das bewegst du", "was du bei uns",
    "your tasks", "your role", "responsibilities", "what you",
    "dein aufgabengebiet", "ihr aufgabengebiet", "der job",
    "das bringst du mit", "dein profil", "ihr profil",
    "anforderungen", "qualifikation",
)

_WIR_SIGNALE = ("wir sind", "wir gestalten", "wir zaehlen", "wir zählen",
                "unsere", "unseren", "unserem", "als einer der",
                "als eines der", "fuehrende", "führende", "marktfuehrer",
                "marktführer")


def _firmenabsatz_ende(description: str) -> int:
    """Index, an dem die Firmen-Selbstdarstellung endet. 0 = keine erkannt.

    Zwei Stufen: (1) erste Aufgaben-artige Ueberschrift in den vorderen
    60 % des Texts — was davor liegt, ist Intro/Firmenzone. (2) Ohne
    Ueberschrift zaehlt nur der ERSTE Absatz als Firmenzone, und auch nur,
    wenn er nach Wir-Prosa aussieht (>= 2 Signale). Konservativ: im
    Zweifel 0, denn ein zu grosser Schnitt wuerde echte Aufgaben-Treffer
    abwerten — der teurere Fehler.
    """
    if not description:
        return 0
    d_lc = description.lower()
    # Untergrenze 80: steht die Ueberschrift praktisch am Textanfang,
    # BEGINNT die Anzeige mit den Aufgaben — es gibt keine Firmenzone.
    # Obergrenze 80 %: ein "Profil"-Marker kurz vor Schluss darf nicht
    # fast den ganzen Text zur Firmenzone erklaeren.
    limit = int(len(d_lc) * 0.8)
    kandidaten = [i for m in _AUFGABEN_MARKER
                  if 80 <= (i := d_lc.find(m)) < limit]
    if kandidaten:
        return min(kandidaten)
    erster_absatz = d_lc.split("\n\n", 1)[0]
    if len(erster_absatz) < len(d_lc) * 0.5:
        signale = sum(1 for s in _WIR_SIGNALE if s in erster_absatz)
        if signale >= 2:
            return len(erster_absatz)
    return 0


# Synonym-Map fuer echte Synonyme/Varianten (#183)
# NUR direkte Synonyme — KEINE Technologie-Familien (sonst matcht "Java" auf "Python-Stellen")
_SYNONYM_MAP = {
    "plm": ["teamcenter", "windchill", "enovia", "aras", "product lifecycle"],
    "projektmanager": ["projektleiter", "project manager", "projektleitung"],
    "projektleiter": ["projektmanager", "project manager", "projektleitung"],
    "scrum master": ["agile coach", "scrum"],
    "fullstack": ["full-stack", "full stack"],
    "remote": ["homeoffice", "home office", "home-office", "telearbeit"],
    "freelance": ["freiberuflich", "selbststaendig", "freiberufler"],
    "devops": ["site reliability", "sre", "platform engineer"],
    "maschinenbau": ["mechanical engineering", "maschinenbauingenieur"],
    "vertrieb": ["sales", "account manager", "business development"],
    # v1.6.5 (#545): Gender-/Stem-Varianten — vor allem fuer AUSSCHLUSS-Keywords
    # ("Werkstudent" filtert nicht "Werkstudierende" weg, "Praktikant" nicht
    # "Praktikum"/"Praktikantin"). Bidirektional uebers SYNONYM_MAP geloest.
    "werkstudent": ["werkstudentin", "werkstudenten", "werkstudentinnen",
                    "werkstudierend", "werkstudierende", "werkstudierender",
                    "werkstudierenden", "studentische hilfskraft", "shk"],
    # v1.7.0-beta.46 (#604): "intern" entfernt — false positives auf
    # "internationalen Kunden" / "interne Kommunikation" in deutschen
    # Stellentexten. "internship" bleibt — kommt nur in englischsprachigen
    # Anzeigen vor und ist dort unmissverstaendlich.
    "praktikant": ["praktikantin", "praktikanten", "praktikantinnen",
                   "praktikum", "praktikumsplatz", "pflichtpraktikum",
                   "praktikumsstelle", "internship"],
    "praktikum": ["praktikant", "praktikantin", "praktikanten",
                  "praktikumsplatz", "pflichtpraktikum", "praktikumsstelle",
                  "internship"],
    "azubi": ["auszubildende", "auszubildender", "ausbildung",
              "lehrling", "berufsausbildung"],
    "ausbildung": ["azubi", "auszubildende", "auszubildender",
                   "lehrling", "berufsausbildung"],
    "trainee": ["traineeprogramm", "traineeship", "graduate program"],
    "junior": ["berufseinsteiger", "berufseinsteigerin", "absolvent",
               "absolventin", "einsteiger", "einsteigerin"],
}

# v1.6.5 (#546): Kurz-Keywords ohne Wortgrenze treffen falsch (z.B. "ai" in
# "Mainz", "ml" in "html", "pm" in "compiler"). Fuer Keywords <= 4 Zeichen
# wenden wir Word-Boundary-Match an statt reinem Substring.
_SHORT_KW_BOUNDARY_THRESHOLD = 4


def _word_boundary_match(keyword: str, text: str) -> bool:
    """Match keyword nur an Wortgrenzen (regex \\b). Fuer Kurz-Keywords (#546)."""
    if not keyword:
        return False
    pattern = r"(?<![\w])" + re.escape(keyword) + r"(?![\w])"
    return re.search(pattern, text, flags=re.IGNORECASE) is not None


# #1287: Endungen, mit denen ein deutsches Wort in Anzeigen gebeugt oder gegendert steht ("Projektleiterin",
# "Ingenieure", "Konstrukteurinnen"). Nur fuer das Pflicht-Tor und nur an Woertern ab vier Buchstaben. Kein -s:
# "product lifecycles" ist nicht "Product Lifecycle" (#940), englische Plurale bleiben aussen vor.
_BEUGUNG = r"(?:innen|in|en|e|n)?"

# #1325 (Variante b): Endungen, mit denen ein MINUS-Begriff gebeugt im Text steht ("Schichtdienst" ->
# "Schichtdiensten", "Callcenter" -> "Callcenters"). Nur am letzten Wort ab vier Buchstaben; das Wort
# bleibt ganz: "Zeitarbeitsfirma" trifft "Zeitarbeit" nicht.
_BEUGUNG_MINUS = r"(?:en|er|es|e|s|n)?"


def _strict_keyword_match(keyword: str, text: str, beugung: bool = False,
                          endungen: str | None = None) -> bool:
    """v1.7.7 (#755, C25): Praezises Matching fuer MINUS-Keywords.

    MINUS-Keywords BESTRAFEN — anders als beim PLUS-Matching (Recall,
    _fuzzy_keyword_match) zaehlt hier Praezision: 'Product Manager' darf
    nicht feuern, nur weil 'product portfolio' und 'project manager'
    irgendwo im selben Text stehen (Multi-Word-Split war die Ursache der
    -12-Punkte-Fehlabwertung auf Project-Manager-Stellen).

    Regeln: Mehrwort-Keywords matchen nur als ZUSAMMENHAENGENDE Phrase
    (Whitespace/Bindestrich/Slash zwischen den Woertern variabel),
    Einwort-Keywords nur an Wortgrenzen. Umlaut-Normalisierung bleibt,
    Synonym-Expansion bewusst NICHT.

    `beugung=True` erlaubt die Endungen des Pflicht-Tors (#1287); `endungen`
    setzt eine eigene Endungsgruppe (MINUS, #1325) und hat Vorrang.
    """
    kw_lower = keyword.lower().strip()
    if not kw_lower:
        return False
    if endungen is None:
        endungen = _BEUGUNG if beugung else ""
    for needle, haystack in (
        (kw_lower, text.lower()),
        (_normalize_for_matching(kw_lower), _normalize_for_matching(text.lower())),
    ):
        parts = [re.escape(p) for p in re.split(r"[\s\-/]+", needle) if p]
        if not parts:
            continue
        endung = ""
        letztes = [w for w in re.split(r"[\s\-/]+", needle) if w][-1]
        if endungen and len(letztes) >= 4 and letztes.isalpha():
            endung = endungen
        pattern = (r"(?<![\w])" + r"[\s\-/]+".join(parts) + endung + r"(?![\w])")
        if re.search(pattern, haystack):
            return True
    return False


def _minus_keyword_match(keyword: str, text: str) -> bool:
    """#1325 (Variante b): DIE Frage "bestraft dieser MINUS-Begriff diese Anzeige?".

    Strikt wie seit #755 (zusammenhaengende Phrase, Wortgrenzen, keine
    Synonyme), dazu die einfache Beugung am letzten Wort
    (`_BEUGUNG_MINUS`): "Schichtdienst" trifft auch "Schichtdiensten".
    Score, Fit-Analyse, IDF-Zaehlung und Suchbegriff-Abgleich fragen hier,
    nirgends sonst.
    """
    return _strict_keyword_match(keyword, text, endungen=_BEUGUNG_MINUS)


def _mehrwort_teile(keyword: str) -> list[str]:
    """Die Woerter eines Begriffs, getrennt an Leerzeichen, Bindestrich und Schraegstrich."""
    return [w for w in re.split(r"[\s\-/]+", keyword.lower().strip()) if w]


def _phrase_tolerant_match(keyword: str, text: str) -> bool:
    """#1325 (Variante a2): Mehrwortbegriff als ZUSAMMENHAENGENDE Phrase, tolerant.

    Die Woerter stehen direkt hintereinander - getrennt durch Leerzeichen,
    Bindestrich, Schraegstrich oder gar nicht ("Stakeholdermanagement" fuer
    "Stakeholder Management"). Jedes Wort ab vier Buchstaben darf bis zu drei
    Zeichen Endung tragen ("Programme Management"). Wortgrenzen aussen bleiben
    Pflicht. Verstreute Einzelwoerter treffen NICHT.
    """
    for needle, hay in ((keyword.lower().strip(), text.lower()),
                        (_normalize_for_matching(keyword.lower().strip()),
                         _normalize_for_matching(text.lower()))):
        teile = _mehrwort_teile(needle)
        if not teile:
            continue
        stuecke = [re.escape(t) + (r"\w{0,3}" if len(t) >= 4 and t.isalpha() else "")
                   for t in teile]
        pat = r"(?<![\w])" + r"[\s\-/]*".join(stuecke) + r"(?![\w])"
        if re.search(pat, hay):
            return True
    return False


def _normalize_for_matching(text: str) -> str:
    """Normalisiere Text fuer Matching: Umlaute, Bindestriche, Gross/Klein (#183)."""
    text = text.lower()
    # Umlaute normalisieren (bidirektional: ue->ü UND ü->ue)
    replacements = [
        ("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss"),
    ]
    # Erst die echten Umlaute im Suchtext durch ae/oe/ue ersetzen
    normalized = text
    for uml, repl in replacements:
        normalized = normalized.replace(uml, repl)
    return normalized


def _hartes_tor(stellen):
    """#1481: Stellen ohne Pflichttreffer (`_ko_kein_muss`, MUSS-Tor hart/automatisch) sind weg - unabhaengig von der
    Schwelle. Vorher hing das Tor allein an `score >= schwelle`; mit Schwelle 0 kam eine 0 durch."""
    behalten = [j for j in stellen if not j.get("_ko_kein_muss")]
    return behalten, len(stellen) - len(behalten)


def _filter_nach_schwelle(stellen, schwelle):
    """v1.7.22 (#940): Schwellenfilter als eigene Funktion.

    Vorher stand die Bedingung inline im Suchlauf — testbar war sie
    damit nur ueber einen kompletten Durchlauf, und die Zahl der
    verworfenen Treffer landete ausschliesslich im Log, nicht im
    Ergebnis. Beides braucht die Filterkaskade.
    """
    behalten = [j for j in stellen if (j.get("score") or 0) >= schwelle]
    return behalten, len(stellen) - len(behalten)


# v1.7.22 (#942): Deckel fuer den positiven Rahmenanteil, relativ zum
# Fachscore. Der Wert ist NICHT geraten, sondern am eigenen Bestand
# kalibriert (siehe Backtest im Issue): er trennt bewerbungsverknuepfte
# Stellen am deutlichsten von aussortierten.
RAHMEN_DECKEL_STANDARD = 0.5


def rahmen_deckel_faktor(criteria: dict) -> float:
    """Wieviel Rahmen darf der Fachscore hoechstens tragen.

    0.5 bedeutet: hoechstens 50 Prozent Aufschlag auf den Fachscore.
    Ueber `suchkriterien_bearbeiten` einstellbar; 0 schaltet den
    Rahmenbonus ganz ab, ein sehr hoher Wert stellt das alte additive
    Verhalten wieder her.
    """
    try:
        wert = criteria.get("rahmen_deckel_faktor")
        if wert is None or wert == "":
            return RAHMEN_DECKEL_STANDARD
        wert = float(wert)
        return wert if wert >= 0 else RAHMEN_DECKEL_STANDARD
    except (TypeError, ValueError):
        return RAHMEN_DECKEL_STANDARD


# v1.7.116 (#1045, #1052): Deckel fuer den NEGATIVEN Rahmenanteil,
# ebenfalls relativ zum Fachscore. #942 hatte die Abzuege bewusst
# ungedeckelt gelassen ("ein Malus darf Eignung entwerten"). Gemessen
# wirkte das umgekehrt als gedacht: je schwaecher der Fachtreffer, desto
# kleiner der positive Deckel — die Abzuege blieben in voller Hoehe.
# Eine Stelle mit fuenf Pflicht- und fuenfzehn PLUS-Treffern stand bei 0,
# unter einer mit einem einzigen zufaelligen Pflichttreffer. Die
# Entscheidung ist mit dem Nutzer getroffen (#1045 AK 1a/2a).
# Der Wert ist gemessen (Backtest 15.09.2026, 56 Bewerbungen gegen 300
# Aussortierte, feste Stichprobe, Deckel nur auf MINUS-Begriffen): 0,5
# hebt eine Bewerbung ueber die Schwelle 7 (9 -> 8 darunter) und zwei
# Aussortierte (54 -> 56 darueber); 1,0 aenderte gegenueber ungedeckelt
# nur eine Aussortierte. Der Effekt ist klein, die Richtung eindeutig.
# Spiegelbildlich zum positiven Deckel.
MINUS_DECKEL_STANDARD = 0.5


def minus_deckel_faktor(criteria: dict) -> float:
    """Wieviel Abzug darf den Fachscore hoechstens aufzehren.

    0.5 bedeutet: MINUS-Begriffe nehmen hoechstens die Haelfte des
    Fachwerts —
    MINUS bleibt eine Abwertung und wird kein Ausschluss (dafuer gibt es
    `keywords_ausschluss`). Ein sehr hoher Wert stellt das alte
    ungedeckelte Verhalten wieder her.
    """
    try:
        wert = criteria.get("minus_deckel_faktor")
        if wert is None or wert == "":
            return MINUS_DECKEL_STANDARD
        wert = float(wert)
        return wert if wert >= 0 else MINUS_DECKEL_STANDARD
    except (TypeError, ValueError):
        return MINUS_DECKEL_STANDARD


def fach_maximum(criteria: dict) -> float:
    """Was kann eine Stelle FACHLICH hoechstens erreichen? (#1052 AK 2)

    Gezaehlt werden nur MUSS und PLUS, also das, was ueber den
    Anzeigentext etwas ueber die Passung sagt. Entfernung, Remote und
    Gehalt bleiben draussen — sie beschreiben die Rahmenbedingungen und
    gehoeren nach #1052 nicht in dieselbe Zahl.

    Der Vorgaenger `score_maximum` (#999) rechnete den Hoechstwert der
    Summe aus beidem. Er ist mit der Summe selbst entfallen: ein
    Hoechstwert fuer eine Zahl, die niemand mehr bildet, laedt nur dazu
    ein, sie wieder zu bilden.

    MINUS geht ebenfalls nicht ein: ein Abzug ist kein Teil dessen, was
    erreichbar IST. Waere er es, haette eine Anzeige ohne jeden
    MINUS-Treffer mehr als 100 Prozent.

    Gruppiert wird wie in der Rechnung (#1012, #1052 Schritt 1) — sonst
    laege der Hoechstwert ueber allem, was eine Anzeige erreichen kann,
    und die 100 Prozent waeren nicht erreichbar.

    Returns:
        Der erreichbare Fachwert in Punkten, oder 0.0 wenn er sich nicht
        bestimmen laesst. **0 heisst "unbekannt", nicht "nichts
        erreichbar"** — der Aufrufer darf daraus keinen Anteil rechnen
        (#989).
    """
    if not isinstance(criteria, dict):
        return 0.0
    w = _parse_weights(criteria)
    overrides = criteria.get("keyword_gewichte") or {}
    idf = criteria.get("_idf_faktoren") or {}
    from ..services.anforderungen import zaehlbare_punkte

    muss = criteria.get("keywords_muss", []) or []
    muss_punkte = sorted(
        zaehlbare_punkte(
            muss, lambda kw: _punkte_pro_treffer(kw, w["muss"], overrides, idf)),
        reverse=True)
    if idf and muss_punkte:
        from ..services.kalibrierung import MUSS_TOP_N
        muss_punkte = muss_punkte[:MUSS_TOP_N]

    # Ein PLUS-Begriff, der schon als MUSS gefuehrt wird, zaehlt nicht
    # doppelt — sonst laege der Hoechstwert ueber allem, was eine
    # Anzeige erreichen kann.
    _muss_norm = {str(kw).strip().lower() for kw in muss}
    plus = [kw for kw in (criteria.get("keywords_plus", []) or [])
            if str(kw).strip().lower() not in _muss_norm]
    plus_punkte = zaehlbare_punkte(
        plus, lambda kw: _punkte_pro_treffer(kw, w["plus"], overrides, idf))
    return round(float(sum(muss_punkte)) + float(sum(plus_punkte)), 1)


def _muss_tor_match(keyword: str, text: str, synonyme=None) -> bool:
    """v1.7.22 (#940): Tor-Entscheidung fuer MUSS-Keywords.

    MUSS beantwortet die Frage *kommt die Stelle ueberhaupt in Frage*.
    Dafuer zaehlt Praezision, nicht Recall — genau umgekehrt zu PLUS.
    `_fuzzy_keyword_match` wurde fuer Recall gebaut und war trotzdem als
    Torwaechter im Einsatz; zwei seiner Regeln qualifizieren dabei
    fachfremde Stellen:

    * **Mehrwort-Split** — alle Einzelwoerter irgendwo im Text, in
      beliebiger Reihenfolge und Entfernung. "Engineering Data
      Management" passte damit auf jede Anzeige, in der die drei Woerter
      einzeln vorkamen (gemessen: Data Analytics, Data Science, Physics
      of CT). Dieselbe Regel war in der Gegenrichtung schon einmal die
      Ursache falscher MINUS-Abzuege, siehe #755/C25.
    * **generische Synonym-Phrasen** — `PLM` traegt das Synonym
      "product lifecycle"; die Wendung "manage product lifecycles" in
      einer Produktmanager-Anzeige machte daraus eine PLM-Stelle,
      obwohl das Kuerzel PLM dort null Mal vorkam.

    Deshalb hier: zusammenhaengende Phrase beziehungsweise Wortgrenze
    fuer das Keyword selbst (wie bei MINUS), Synonym-Expansion NUR fuer
    eindeutige Ein-Wort-Produktnamen. Die muessen bleiben — eine
    Teamcenter-Stelle IST eine PLM-Stelle, auch ohne das Kuerzel im
    Text.
    """
    if _strict_keyword_match(keyword, text, beugung=True):
        return True

    # v1.7.28 (#969): amtliche Alternativbezeichnungen desselben Berufs.
    # Eine Pflegekraft traegt "Pflegefachkraft" ein; "Gesundheits- und
    # Krankenpflegerin" ist derselbe Beruf und bekam bis hierher Score 0
    # (#968). Die Bezeichnungen kommen aus der Berufs-Facette der
    # Bundesagentur und werden EINMAL je Suchlauf geholt, nicht je
    # Stelle — dasselbe Muster wie die IDF-Faktoren (#778).
    #
    # Geprueft werden sie strikt wie das Keyword selbst: ein Synonym
    # darf den Torwaechter erweitern, nicht aufweichen.
    for alternative in (synonyme or []):
        if _strict_keyword_match(alternative, text, beugung=True):
            return True

    kw_lower = keyword.lower().strip()
    for syn_key, synonyme in _SYNONYM_MAP.items():
        if syn_key != kw_lower and kw_lower not in synonyme:
            continue
        for begriff in [syn_key] + list(synonyme):
            # Nur Ein-Wort-Synonyme: Produktnamen sind eindeutig,
            # Mehrwort-Phrasen sind es nicht.
            if " " in begriff or "-" in begriff:
                continue
            if begriff == kw_lower:
                continue
            if _strict_keyword_match(begriff, text):
                return True
    return False


def _fuzzy_keyword_match(keyword: str, text: str) -> bool:
    """Fuzzy-Keyword-Matching: Substring + Synonyme + Umlaut-Normalisierung (#183).

    Matcht wenn:
    1. Keyword als Substring im Text (exakt) — bei Kurz-Keywords (<=4 Zeichen)
       mit Word-Boundary-Regex (#546).
    2. Normalisiertes Keyword im normalisierten Text (Umlaute)
    3. Mehrwortbegriffe als zusammenhaengende Phrase, tolerant gegen
       Zusammenschreibung und Beugung (#1325; frueher: Multi-Word Split)
    4. Ein Synonym des Keywords im Text vorkommt
    """
    kw_lower = keyword.lower().strip()
    text_lower = text.lower()

    # v1.6.5 (#546): Kurz-Keywords brauchen Word-Boundary-Match —
    # sonst matcht "AI" in "Mainz", "ML" in "HTML", "PM" in "compiler".
    is_short = len(kw_lower) <= _SHORT_KW_BOUNDARY_THRESHOLD and " " not in kw_lower

    # 1. Exakter Substring-Match (mit Word-Boundary fuer Kurz-Keywords)
    if is_short:
        if _word_boundary_match(kw_lower, text_lower):
            return True
    else:
        if kw_lower in text_lower:
            return True

    # 2. Umlaut-normalisierter Match
    kw_norm = _normalize_for_matching(kw_lower)
    text_norm = _normalize_for_matching(text_lower)
    if is_short:
        if _word_boundary_match(kw_norm, text_norm):
            return True
    else:
        if kw_norm in text_norm:
            return True

    # 3. Mehrwortbegriff: nur ZUSAMMENHAENGEND (#1325, Variante a2).
    #    Bis 1.9.0-beta.2 reichte es, wenn alle Einzelwoerter irgendwo im
    #    Text standen ("Stakeholder Management" auf "Stakeholder" oben und
    #    "Management" unten) - dieselbe Regel, die bei MUSS (#1287) und
    #    MINUS (#755) schon gefallen ist. Toleriert werden Zusammenschreibung,
    #    Bindestrich und Beugung (`_strict_keyword_match` mit Tor-Beugung,
    #    `_phrase_tolerant_match`).
    if len(_mehrwort_teile(kw_lower)) > 1:
        if (_strict_keyword_match(kw_lower, text_lower, beugung=True)
                or _phrase_tolerant_match(kw_lower, text_lower)):
            return True

    # 4. Synonym-Match (inkl. Genderform-Stems aus #545)
    for syn_key, synonyms in _SYNONYM_MAP.items():
        if syn_key == kw_lower or kw_lower in synonyms:
            # Prüfe ob das Keyword oder ein Synonym im Text vorkommt
            all_terms = [syn_key] + synonyms
            for term in all_terms:
                term_norm = _normalize_for_matching(term)
                if len(term) <= _SHORT_KW_BOUNDARY_THRESHOLD and " " not in term:
                    if (_word_boundary_match(term, text_lower) or
                            _word_boundary_match(term_norm, text_norm)):
                        return True
                else:
                    if term in text_lower or term_norm in text_norm:
                        return True

    return False


# v1.7.0-beta.46 (#603): PBP-Notizen-Trenner. Wenn Claude (oder ein
# anderer Agent) redaktionelle Analyse in jobs.description schreibt,
# soll das Scoring nur den Original-Text bewerten, nicht Notizen mit
# Ausschluss-Keywords drin (z.B. "Hands-on" als Teil einer Analyse).
# Konvention: Ein '---' am Zeilenanfang oder eine '## Auffaelliges:'-
# Zeile markiert den Beginn der Notizen.
import re as _re_pbpnotes

_PBP_NOTES_RE = _re_pbpnotes.compile(
    r"(\n[ \t]*-{3,}[ \t]*\n)"           # ---
    r"|(\n[ \t]*##\s*(Auffaelliges|Auffälliges|PBP-Notizen|Analyse)\b)"
    r"|(\n[ \t]*Gehaltsschaetzung lt\. PBP:)"
    r"|(\n[ \t]*PBP-Notiz:)",
    _re_pbpnotes.IGNORECASE,
)


def _strip_pbp_notes(description: str) -> str:
    """Schneidet alles ab dem ersten PBP-Notizen-Trenner ab."""
    if not description:
        return ""
    m = _PBP_NOTES_RE.search(description)
    if m:
        return description[:m.start()].strip()
    return description


def _keyword_gewichte(criteria: dict) -> dict:
    """Einzelgewicht-Overrides pro Keyword (#778/C29, v1.7.10).

    criteria['keyword_gewichte'] = {"<keyword lower>": punkte}. Default
    bleibt das Kategorie-Gewicht — ein Override macht z.B. den Minus-Begriff
    'Arbeitnehmerueberlassung' milder als 'Bauwesen', ohne die ganze
    Kategorie umzustellen.
    """
    kg = criteria.get("keyword_gewichte") or {}
    if isinstance(kg, str):
        try:
            import json as _json
            kg = _json.loads(kg)
        except Exception:
            kg = {}
    return {str(k).lower(): v for k, v in kg.items()} if isinstance(kg, dict) else {}


def _punkte_pro_treffer(kw: str, kategorie_gewicht: float,
                        overrides: dict, idf: dict) -> float:
    """Punkte fuer EINEN Keyword-Treffer: Override vor Kategorie-Gewicht,
    multipliziert mit dem IDF-Seltenheitsfaktor (nur wenn Faktoren
    injiziert sind — sonst neutral 1.0)."""
    basis = overrides.get(kw.lower(), kategorie_gewicht)
    try:
        basis = float(basis)
    except (TypeError, ValueError):
        basis = kategorie_gewicht
    if idf:
        basis *= idf.get(kw.lower(), 1.0)
    return basis


def entfernungs_guete(job: dict) -> tuple[str, str]:
    """Wie belastbar ist die Entfernungsangabe dieser Stelle? (#965)

    Belegter Fall vom 02.09.2026: von vier aktiven Stellen trug genau
    eine keine Entfernung — ausgerechnet die weiteste (rund 230 km).
    Weil eine unbekannte Entfernung im Scoring schlicht uebersprungen
    wird, entfiel ihr Malus, und sie stand mit dem hoechsten Score ganz
    oben.

    Der Fehler ist nicht der fehlende Wert, sondern seine STILLE
    Behandlung: unbekannt wirkte wie nah. Ein stiller Bonus fuer
    schlechte Datenqualitaet ist das Gegenteil dessen, was ein Scoring
    leisten soll.

    Gibt (guete, erklaerung) zurueck. Bewusst wird bei 'unbekannt'
    KEINE Ersatzzahl erfunden — die Luecke wird benannt.
    """
    if job.get("distance_km") is not None:
        return "belegt", ""
    # #996 (08.09.2026): "remote" hiess hier bis v1.7.44 pauschal
    # "Entfernung ohne Belang" — und damit KEIN Abzug, egal wo die
    # Stelle liegt. Fuer eine deutsche Remote-Stelle stimmt das, fuer
    # eine US-gebundene nicht: sie ist nicht weit weg, sondern gar nicht
    # bewerbbar. Der Nutzer hat es bemerkt ("Was habe ich mit US zu
    # tun?"), gemessen am selben Tag lagen bei einer Remote-Boerse
    # 20 von 20 Treffern ausserhalb des DACH-Raums.
    from ..services import arbeitsregion
    _fremd, _belege = arbeitsregion.ausserhalb(job)
    if _fremd:
        return "verletzt", arbeitsregion.hinweis(_belege)
    if (job.get("remote_level") or "") == "remote":
        return "entfaellt", "Vollständig remote — Entfernung ohne Belang."
    ort = (job.get("location") or "").strip()
    if not ort:
        return "unbekannt", ("Kein Ort in der Anzeige — die Entfernung "
                             "konnte nicht bestimmt werden.")
    # #1300: nur ein Land, vollstaendig remote laut Ort oder ein Treffer in
    # Uebersee - dann sagt der Satz das, statt "liess sich nicht aufloesen".
    try:
        from ..services.geocoding_service import warum_keine_entfernung
        _methode, _satz = warum_keine_entfernung(ort)
    except Exception:  # noqa: BLE001 - eine Auskunft, nie ein Abbruch
        _methode, _satz = "", ""
    if _satz:
        return "unbekannt", (f"{_satz} Die Entfernung geht deshalb NICHT in den "
                             "Score ein.")
    return "unbekannt", (
        f"Der Ort '{ort}' liess sich nicht in Koordinaten auflösen. "
        "Die Entfernung geht deshalb NICHT in den Score ein — die "
        "Stelle ist dadurch weder besser noch schlechter, als sie "
        "aussieht, sondern ungeprüft.")


def entfernungs_kompensationsgrad(job: dict, criteria: dict) -> float:
    """#910 (v1.7.17): km sind ein PREIS, kein Ausschluss — 0.0 bis 1.0.

    Nutzer-Formulierung: "km sind ein Malus, der durch Verdienst behoben
    werden kann." Liegt das ECHTE Gehalt ueber dem Wunsch, reduziert der
    Grad den Entfernungs-Malus anteilig (linear ueber die konfigurierte
    Spanne). Belegt: Rollen in mehreren hundert km Entfernung wurden
    ernsthaft verfolgt, weil die Konditionen stimmten — der harte Malus
    arbeitete gegen Recall-vor-Praezision.

    Aktivierung: scoring_konfigurieren('setzen',
    'entfernung_gehalt_kompensation', 'spanne', wert=30000).
    spanne=0 (Default) = aus, exakt heutiges Verhalten. Geschaetzte
    Gehaelter kompensieren NIE (#827) — sonst bezahlt eine erfundene
    Zahl einen echten Malus.
    """
    try:
        spanne = float(criteria.get("_entfernung_gehalt_spanne") or 0)
    except (TypeError, ValueError):
        return 0.0
    if spanne <= 0:
        return 0.0
    # Dieselbe Rechnung wie im Score, also dasselbe Nadeloehr (#1017).
    # Bis v1.7.77 war das hier eine VIERTE Fassung: Schaetzungen wurden
    # korrekt ausgeschlossen und `stuendlich` korrekt umgerechnet, aber
    # der Wunschwert kam nur aus `min_gehalt` — mit `min_tagessatz` als
    # Sonderfall fuer freelance und ohne `min_stundensatz` ueberhaupt.
    # Wer nur einen Stundensatz gepflegt hat, bekam damit gar keine
    # Kompensation. Gefunden hat es der Guard aus #1017 beim ERSTEN Lauf,
    # nicht das Nachdenken.
    from ..services import gehalt_vergleich as _geh_modul
    _geh = _geh_modul.vergleich(job, criteria)
    if _geh["stand"] != _geh_modul.VERGLEICHBAR:
        return 0.0
    return min(1.0, max(0.0,
                        (_geh["job_jahr"] - _geh["wunsch_jahr"]) / spanne))


def _teilscores_setzen(job: dict, fach: float, rahmen: float) -> None:
    """Teilscores IMMER mitschreiben — auch bei einem Frueh-Ausstieg.

    v1.7.36 (#987, zweite Beobachtung des Issues): `calculate_score`
    setzte `_fachscore`/`_rahmenscore` erst ganz am Ende. Bei jedem
    Frueh-Ausstieg (Ausschluss-Keyword, kein MUSS-Treffer) blieben sie
    also ungesetzt, `scores_neu_berechnen` fand nichts zum Nachziehen —
    und in der Datenbank stand weiter der ALTE Fachscore neben dem neuen
    Gesamtscore. Gemeldet als "fachscore 56 gegen score 1". Eine Stelle,
    die am Tor scheitert, hat keinen Fachwert; genau das gehoert
    hingeschrieben.

    v1.7.117 (#1052): `_rahmen_ungedeckelt` ist weg. Es zeigte, was der
    Rahmen OHNE den Deckel aus #942 getragen haette — den Deckel gibt es
    nicht mehr, also war das Feld immer identisch mit `_rahmenscore`.
    Ein Feld, das nichts mehr unterscheidet, gehoert entfernt und nicht
    stehen gelassen (v1.7.108 MERKE 5).
    """
    job["_fachscore"] = round(fach, 1)
    job["_rahmenscore"] = round(rahmen, 1)


def _neigung_punkte(job: dict, criteria: dict, w: dict) -> float:
    """Wieviel hebt das eigene Verhalten diese Stelle? (#1052)

    Das Profil kommt durch das Nadeloehr aus #987 als
    `_neigungsprofil` — nie aus der Datenbank, sonst rechnete der
    Suchlauf wieder anders als die Neuberechnung.

    Faellt hier etwas aus, ist das Ergebnis 0 und nicht ein Fehler: ein
    Zusatzsignal darf keine Bewertung stoppen. Und 0 ist hier sicher —
    das Signal hebt nur, also ist sein Ausfall ein fehlender Bonus und
    nie ein stiller Abzug.
    """
    profil = (criteria or {}).get("_neigungsprofil")
    if not profil:
        return 0.0
    try:
        from ..services import neigung as _neigung
        return float(_neigung.signal(job, profil, w.get("muss", 0)).get(
            "punkte", 0.0) or 0.0)
    except Exception:  # pragma: no cover — ein Bonus stoppt nie eine Rechnung
        return 0.0


def _neigung_beleg(job: dict, criteria: dict, w: dict) -> dict:
    """Das Verhaltenssignal samt Beschriftung fuer die Faktorenliste.

    `calculate_score` braucht nur die Zahl, `fit_analyse` auch den
    Beleg — beide holen sie aus derselben Rechnung, damit nicht zwei
    Fassungen entstehen (#963).
    """
    profil = (criteria or {}).get("_neigungsprofil")
    if not profil:
        return {"punkte": 0.0, "label": ""}
    try:
        from ..services import neigung as _neigung
        s = _neigung.signal(job, profil, w.get("muss", 0))
    except Exception:  # pragma: no cover — ein Bonus stoppt nie eine Rechnung
        return {"punkte": 0.0, "label": ""}
    punkte = float(s.get("punkte", 0.0) or 0.0)
    if not punkte:
        return {"punkte": 0.0, "label": ""}
    return {
        "punkte": punkte,
        "label": (f"Ähnelt {s['aehnliche']} deiner Bewerbungen "
                  f"({', '.join(s['begriffe'])}) — hebt nur"),
    }


def harter_ausschluss(job: dict, criteria: dict,
                      text: str | None = None) -> dict | None:
    """Faellt diese Stelle raus, ohne dass irgendetwas gerechnet wird? (#1057)

    Zwei Gruende beenden die Bewertung sofort, und beide lesen
    ausschliesslich Text:

    * ein **Ausschluss-Begriff** in Titel oder Beschreibung (#762,
      striktes Matching — der harte k.o. darf nicht fuzzy feuern),
    * ein Ort **ausserhalb des erreichbaren Rechtsraums** (#996, nur bei
      Positivbeleg; "Bedford" bleibt unbekannt).

    **Warum das eine eigene Funktion ist.** Der Suchlauf geocodiert vor
    der Bewertung — der Score liest die Entfernung, sie muss also vorher
    dastehen (#1034). Fuer eine Stelle mit hartem k.o. liest sie
    niemand: die Rueckgabe ist 0, egal wie weit sie weg ist. Ohne diese
    Auskunft fragte PBP fuer jede spaeter verworfene Anzeige einen
    fremden Dienst nach Koordinaten, die kein Rechenweg je ansieht
    (#1057: gemeldet waren 4536 Standorte in einem Lauf bei 2692 Stellen
    im ganzen Bestand).

    Die Pruefung im Suchlauf ein zweites Mal hinzuschreiben waere das
    Muster, das dieses Projekt seit #963 immer wieder gekostet hat.
    Deshalb entscheidet sie hier, und beide Aufrufer fragen sie.

    Args:
        text: der schon gebaute Vergleichstext (Titel plus Anzeige ohne
            PBP-Notizen, klein). `calculate_score` hat ihn ohnehin und
            reicht ihn herein; sonst entsteht er hier.

    Returns:
        `None`, wenn nichts greift — sonst der GRUND. Die Marken stehen
        zusaetzlich am Job (`_ko_ausschluss` / `_ko_ausserhalb`), damit
        der Trichter sie zaehlen kann.
    """
    if not isinstance(criteria, dict):
        return None
    if text is None:
        # Dieselbe Grundlage wie in `calculate_score`: der Anzeigentext
        # OHNE die redaktionellen PBP-Notizen (#603). Ein k.o. aus einer
        # eigenen Notiz waere ein Eigentor — genau das war #917 Defekt D.
        titel = str(job.get("title") or "")
        beschreibung = _strip_pbp_notes(str(job.get("description") or ""))
        text = f"{titel} {beschreibung}".lower()

    for _kw in criteria.get("keywords_ausschluss", []) or []:
        if _strict_keyword_match(_kw, text):
            job["_ko_ausschluss"] = _kw
            return {"grund": "ausschluss_keyword", "keyword": _kw}

    from ..services import arbeitsregion as _region
    _fremd, _belege = _region.ausserhalb(job)
    if _fremd:
        job["_ko_ausserhalb"] = _belege
        job["_ko_ausserhalb_hinweis"] = _region.hinweis(_belege)
        return {"grund": "ausserhalb_rechtsraum", "belege": _belege}
    return None


def calculate_score(job: dict, criteria: dict) -> int:
    """Calculate relevance score for a job listing.

    Uses configurable weights from criteria['gewichtung']:
      muss: points per MUSS keyword hit (default 2)
      plus: points per PLUS keyword hit (default 1)
      remote: bonus for remote/hybrid (default 2)
      naehe: bonus for <30km distance (default 2)
      fern_malus: penalty for >200km distance (default 3)

    #180: Bei fehlender Beschreibung wird nur der Titel gematcht.
    Das Scoring laeuft trotzdem, aber der Score wird als "unsicher" markiert
    (via _description_missing Flag am Job).

    v1.7.10 (#778/C29): Einzelgewichte pro Keyword
    (criteria['keyword_gewichte'], wirkt immer) und optional
    IDF-Seltenheitsgewichtung + Top-5-Deckelung der MUSS-Summe — beides
    NUR aktiv, wenn criteria['_idf_faktoren'] injiziert ist (Opt-in via
    Suchkriterium 'scoring_idf'; get_search_criteria uebernimmt die
    Injektion). Ohne Opt-in ist das Verhalten unveraendert.
    """
    description = job.get("description", "") or ""
    title = job.get("title", "") or ""
    has_description = len(description.strip()) > 50  # Mindestens 50 Zeichen fuer sinnvollen Match

    # v1.7.0-beta.46 (#603): PBP-Notizen aus der Beschreibung
    # ausblenden bevor wir matchen. Claude schreibt manchmal redaktionelle
    # Analysen ('Auffaelliges:', 'Gehaltsschaetzung lt. PBP:') in
    # jobs.description — diese koennen Ausschluss-Keywords enthalten und
    # das Scoring sabotieren.
    description_for_score = _strip_pbp_notes(description)
    # #1310: der Tor-Text kommt aus `muss_tor.tor_text` — dieselbe Funktion
    # fragt die Wiedergaenger-Automatik.
    from ..services import muss_tor as _tor
    text = _tor.tor_text(job, bereinigt=description_for_score)
    w = _parse_weights(criteria)

    # v1.7.12 (#827, C32): Kern-Text = Titel + Beschreibung OHNE die
    # Firmen-Selbstdarstellung. Treffer dort zaehlen voll; Treffer, die
    # NUR im Firmenabsatz stehen, mit firmenabsatz_faktor. Belegt: eine
    # fachfremde Rolle sammelte 30 von 36 Punkten ausschliesslich aus dem
    # Portfolio-Absatz des Dienstleisters ("allen voran PLM und ERP").
    _grenze = _firmenabsatz_ende(description_for_score)
    if _grenze > 0:
        kern_text = f"{title} {description_for_score[_grenze:]}".lower()
    else:
        kern_text = text

    def _treffer_faktor(kw: str, fuzzy: bool = True) -> float:
        """1.0 = Treffer im Kern, firmenabsatz_faktor = nur im Firmenabsatz."""
        match = _fuzzy_keyword_match if fuzzy else _strict_keyword_match
        if _grenze <= 0 or match(kw, kern_text):
            return 1.0
        return w["firmenabsatz_faktor"]

    # #180: Markiere Jobs ohne Beschreibung damit Claude/Frontend warnen kann
    if not has_description:
        job["_beschreibung_fehlt"] = True

    # AUSSCHLUSS keywords (check first for early exit)
    # v1.7.8 (#762): STRIKTES Matching wie bei MINUS (#755/C25). Der harte
    # K.o. darf nicht durch Fuzzy-/Synonym-/Multi-Word-Split-Treffer ausgeloest
    # werden. Belegt: Ausschluss "Product Manager" feuerte auf einem PLM-
    # Volltext, weil 'product' (in "product lifecycle") und 'manager' (in
    # "manager der fachabteilung") irgendwo im Text standen — Score fiel auf 0,
    # obwohl die Rolle passte. Je LAENGER der Text, desto wahrscheinlicher der
    # Fehlalarm — also genau beim empfohlenen Volltext-Nachpflegen. Der Grund
    # wird am Job markiert, damit Tools erklaeren koennen, warum der Score 0 ist.
    # v1.7.118 (#1057): beide harten k.o. stehen in `harter_ausschluss`.
    # Der Text ist hier schon gebaut und um die PBP-Notizen bereinigt —
    # er wird hereingereicht, statt ein zweites Mal zu entstehen.
    if harter_ausschluss(job, criteria, text):
        _teilscores_setzen(job, 0, 0)
        return 0

    # #996: erkennbar ausserhalb des erreichbaren Rechtsraums. Das ist
    # ein k.o. und kein Malus — wie die bereits gesetzten Ausschluesse
    # "Umzug erforderlich" und "Relocation required", nur haerter: dort
    # koennte man umziehen wollen, hier fehlt die Arbeitserlaubnis.
    # BEWUSST nur bei Positivbeleg (ein Land steht ausdruecklich da),
    # nie auf Verdacht — ein falscher Ausschluss ist teurer als ein zu
    # hoher Score (#827), und Orte wie "Bedford" bleiben unbekannt.
    # v1.7.10 (#778): Einzelgewichte + optionale IDF-Faktoren
    overrides = _keyword_gewichte(criteria)
    idf = criteria.get("_idf_faktoren") or {}
    if not isinstance(idf, dict):
        idf = {}

    muss = criteria.get("keywords_muss", [])
    # #1310: die Tor-Frage steht in `muss_tor.pflicht_treffer` — dieselbe
    # Funktion fragt die Wiedergaenger-Automatik vor "falsches Fachgebiet".
    muss_tor_kws = _tor.pflicht_treffer(criteria, text)
    muss_found = len(muss_tor_kws)
    # #1287: die PUNKTE zaehlen dieselben Treffer wie das Tor. Seit #940
    # liefen hier zwei Matcher (Tor praezise, Punkte unscharf mit
    # Mehrwort-Split): "Business Architect" bekam Punkte, sobald irgendein
    # anderer Begriff das Tor oeffnete, obwohl nur "Business Process" und
    # "Process Architect" im Text standen. Eine Frage, eine Funktion.
    muss_hits_kws = muss_tor_kws
    # Ob ein Pflichttreffer ausserhalb des Firmenabsatzes steht (#827),
    # fragt ebenfalls das Tor — nicht der unscharfe Matcher.
    _muss_im_kern = (set(_tor.pflicht_treffer(criteria, kern_text))
                     if _grenze > 0 else None)

    def _muss_faktor(kw: str) -> float:
        if _muss_im_kern is None or kw in _muss_im_kern:
            return 1.0
        return w["firmenabsatz_faktor"]
    # v1.7.68 (#968): Betriebsart des Tors. `hart` verwirft (bisheriges
    # Verhalten und weiterhin Vorgabe), `gewichtet` laesst die Stelle
    # weiterrechnen und deckelt sie am Ende. Die Entscheidung steht in
    # den Kriterien, nicht in der Datenbank — sonst rechnete der
    # Suchlauf anders als die Neuberechnung (#987).
    _ohne_muss = bool(muss) and muss_found == 0 and _tor.gewichtet_aktiv(criteria)
    if _ohne_muss:
        job["_ohne_muss_treffer"] = True
    if muss and muss_found == 0:
        # #180: Ohne Beschreibung nicht sofort auf 0 setzen, WENN der Titel
        # zumindest Teilworte der MUSS-Keywords enthält (z.B. "PLM" im Titel)
        if not has_description and title.strip():
            title_lower = title.lower()
            # Prüfe ob mindestens ein Einzelwort aus MUSS-Keywords im Titel vorkommt
            has_partial = any(
                w in title_lower
                for kw in muss for w in kw.lower().split() if len(w) > 2
            )
            if has_partial:
                # Die Markierung gilt in BEIDEN Betriebsarten: sie sagt
                # "Beschreibung nachladen", und das bleibt richtig, auch
                # wenn die Stelle in `gewichtet` ohnehin nicht verworfen
                # wird. Nur der Frueh-Ausstieg gehoert dem harten Tor —
                # ein Frueh-Ausstieg laesst sonst Altwerte stehen
                # (v1.7.36 MERKE 4).
                job["_score_unsicher"] = True
                if not _ohne_muss:
                    _teilscores_setzen(job, 1, 0)
                    return 1  # Mindest-Score — Beschreibung nachladen!
    if muss and muss_found == 0 and not _ohne_muss:
        # #762: K.o.-Grund markieren (kein MUSS-Keyword getroffen)
        job["_ko_kein_muss"] = True
        # v1.7.117 (#1052): das Verhaltenssignal ist die zweite Tuer.
        # Der gemeldete Fall haengt genau hier: ein Multiprojektleiter
        # ohne Pflichttreffer stand bei 0 — und auf ihn hat sich der
        # Mensch beworben. Das Tor urteilt aus WORTLISTEN; das Signal
        # kommt aus dem Verhalten und ist damit kein Umgehen des Tors,
        # sondern die Auskunft, die den Wortlisten fehlt.
        #
        # Gedeckelt auf dieselbe Obergrenze wie in `gewichtet`: hoechstens
        # ein halber Pflichttreffer. Damit steht eine Stelle ohne
        # Fachbezug weiter unter jeder mit — `hart` bleibt strenger als
        # `gewichtet`, und der k.o.-Vermerk bleibt stehen. Die
        # Empfehlung entscheidet weiter #1007, nicht diese Zahl.
        _neig = min(_neigung_punkte(job, criteria, w),
                    _tor.obergrenze(w["muss"]))
        _teilscores_setzen(job, 0, 0)
        return round(max(0.0, _neig), 1)

    # v1.7.10 (#778): Punkte pro Treffer statt pauschal Anzahl x Gewicht.
    # Mit IDF-Faktoren zaehlen zusaetzlich nur die MUSS_TOP_N staerksten
    # MUSS-Treffer (Deckelung) — Masse darf Klasse nicht schlagen.
    # v1.7.12 (#827): jeder Treffer traegt seinen Firmenabsatz-Faktor.
    # v1.7.66 (#1012): je Anforderung einmal. Drei Schreibweisen
    # desselben Sachverhalts ergaben 21,0 statt 7,0 Punkte — Faktor 3
    # fuer eine blosse Umformulierung, und das verschiebt die Sortierung.
    from ..services.anforderungen import zaehlbare_punkte, zusammengefasst
    muss_punkte = sorted(
        zaehlbare_punkte(
            muss_hits_kws,
            lambda kw: (_punkte_pro_treffer(kw, w["muss"], overrides, idf)
                        * _muss_faktor(kw))),
        reverse=True,
    )
    # AK 4: sagen, WAS zusammengefasst wurde. Eine stille
    # Score-Aenderung ist in diesem Projekt schon zweimal teuer
    # geworden (#987, #988).
    _gruppiert = zusammengefasst(muss_hits_kws)
    if _gruppiert:
        job["_muss_zusammengefasst"] = _gruppiert
    if idf:
        from ..services.kalibrierung import MUSS_TOP_N
        muss_punkte = muss_punkte[:MUSS_TOP_N]
    # v1.7.22 (#942): Zwei getrennte Konten statt einer Summe.
    # Additiv verrechnet konnten Rahmenpunkte fachliche Passung nicht
    # nur verstaerken, sondern ERSETZEN — eine Hamburger
    # Senior-Remote-Stelle ohne jeden Fachbezug kam auf zweistellige
    # Scores. Der Fachscore ist die Basis und zugleich das Tor.
    fachscore = sum(muss_punkte)
    rahmen_plus = 0.0
    rahmen_minus = 0.0
    # v1.7.117 (#1052 Schritt 2): PLUS zaehlt FACHLICH. Bis hierher
    # floss es in `rahmen_plus` und wurde dort vom Rahmen-Deckel
    # begrenzt — ein Treffer auf einen Wunschbegriff konkurrierte
    # damit mit der Entfernung um denselben Platz.
    fach_plus = 0.0
    # v1.7.116 (#1045): die MINUS-Begriffe getrennt, weil nur sie
    # gedeckelt werden — siehe unten beim Deckel.
    minus_begriffe = 0.0

    # v1.7.12 (#827): Flag fuer Tools/Frontend, wenn ALLE MUSS-Treffer
    # nur in der Firmen-Selbstdarstellung sitzen — der Score ist dann
    # niedrig, und der Grund soll erklaerbar sein.
    if _grenze > 0 and muss_hits_kws and all(
            kw not in _muss_im_kern for kw in muss_hits_kws):
        job["_treffer_nur_firmenabsatz"] = True

    # PLUS keywords — #183: Fuzzy-Matching
    # v1.7.12 (#827): Begriffe, die schon in MUSS stehen, zaehlen hier
    # NICHT nochmal — vorher wurden PLM & Co. doppelt gewertet (einmal
    # als MUSS, einmal als PLUS). Normalisiert verglichen, weil die
    # Listen historisch Schreibvarianten tragen.
    plus = criteria.get("keywords_plus", [])
    _muss_norm = {kw.strip().lower() for kw in muss}
    plus_effektiv = [kw for kw in plus
                     if kw.strip().lower() not in _muss_norm]
    # v1.7.116 (#1052): je Anforderung einmal, wie bei MUSS seit #1012.
    # Fuenf Schreibweisen desselben Sachverhalts in der PLUS-Liste waren
    # fuenf Punkte — dieselbe Blaehung, nur auf der anderen Seite.
    plus_hits_kws = [kw for kw in plus_effektiv if _fuzzy_keyword_match(kw, text)]
    fach_plus += sum(zaehlbare_punkte(
        plus_hits_kws,
        lambda kw: (_punkte_pro_treffer(kw, w["plus"], overrides, idf)
                    * _treffer_faktor(kw))))

    # MINUS keywords (#667, B19, beta.84) — weiche Score-Abwertung als
    # Gegenstueck zu PLUS. Beispiel: kw="Automotive" zieht Punkte ab, schliesst
    # die Stelle aber nicht aus (harter Ausschluss = keywords_ausschluss).
    # #778: Einzelgewicht-Override gilt auch hier; IDF bewusst NICHT —
    # ein Malus soll nicht dadurch schrumpfen, dass der Begriff haeufig ist.
    minus = criteria.get("keywords_minus", [])
    if minus:
        # #755 (C25): strikt statt fuzzy — Malus nur bei echtem Treffer.
        # v1.7.116 (#1052): gruppiert — "Zeitarbeit" und
        # "Arbeitnehmerueberlassung" in einer Anzeige sind EIN Sachverhalt,
        # und auf der MINUS-Seite stehen die meisten Schreibweisen.
        minus_begriffe = sum(zaehlbare_punkte(
            [kw for kw in minus if _minus_keyword_match(kw, text)],
            lambda kw: _punkte_pro_treffer(kw, w["minus"], overrides, {})))

    # Distance bonus/malus (#60, #112, #166) — typ-abhaengige Entfernung
    # v1.7.94 (#950 AK 6): die Fahrstrecke, sobald sie vorliegt.
    from ..services import entfernung as _entf_score
    dist = _entf_score.preis_km(job, criteria)
    emp_type = job.get("employment_type", "festanstellung")
    # v1.7.99 (#1036): die Grenze kommt aus EINER Stelle — dieselbe, die
    # die Auto-Aussortierung fragt.
    type_max_dist = _entf_score.grenze_km(criteria, emp_type)
    if dist is None:
        # #965: nicht stillschweigend uebergehen. Ohne diese Markierung
        # sieht eine ungeprueft weite Stelle aus wie eine nahe.
        _guete, _grund = entfernungs_guete(job)
        if _guete == "unbekannt":
            job["_entfernung_unbekannt"] = True
            job["_entfernung_hinweis"] = _grund
            # v1.7.39 (#989): Nutzerentscheidung. Wer "nur remote oder im
            # Nahbereich" sucht, will eine Stelle mit unbekanntem Ort im
            # Zweifel NICHT als Nahstelle behandelt sehen. Vorgabe bleibt
            # aus — unbekannt ist nicht dasselbe wie weit weg, und ein
            # erfundener Malus waere derselbe Fehler wie der erfundene
            # Bonus, nur mit anderem Vorzeichen.
            if criteria.get("_unbekannt_streng"):
                rahmen_minus += w["fern_malus"]
                job["_entfernung_streng_gewertet"] = True
    if dist is not None:
        # #965 Befund 2: nicht jeder Kilometer kostet gleich viel. Liegt
        # eine Barriere zwischen Wohnort und Ziel (Fluss ohne dichte
        # Querungen, Meerenge, Gebirgskamm, Grenze), ist eine Stelle in
        # 92 km dort schlechter erreichbar als eine in 92 km hier. Der
        # Aufschlag wirkt auf die RECHENGROESSE, nie auf die
        # ausgewiesene Entfernung — die bleibt, was sie ist (#950).
        from ..services import reisewiderstand as _widerstand
        _auf, _belege = _widerstand.aufschlag(criteria, job)
        if _auf:
            dist = dist + _auf
            job["_reisewiderstand_km"] = _auf
            job["_reisewiderstand_belege"] = _belege
        # #910: echter Verdienst ueber Wunsch reduziert den
        # Entfernungs-Malus anteilig (nur die MALUS-Zweige — Naehe-Boni
        # bleiben unveraendert). Default-aus, siehe
        # entfernungs_kompensationsgrad.
        _komp = entfernungs_kompensationsgrad(job, criteria)
        if dist > type_max_dist * 4:
            # Way beyond limit: full penalty
            rahmen_minus += w["fern_malus"] * (1 - _komp)
        elif dist > type_max_dist * 2:
            # Moderately beyond: slight penalty
            rahmen_minus += 1 * (1 - _komp)
        else:
            # #1036: gleitend innerhalb der Grenze, dieselbe Funktion wie
            # in fit_analyse.
            _naehe = _entf_score.naehe_punkte(dist, type_max_dist, w["naehe"])
            if _naehe:
                rahmen_plus += _naehe

    # Remote bonus (#60) — differentiate remote vs hybrid
    remote = job.get("remote_level", "unbekannt")
    if remote == "remote":
        rahmen_plus += w["remote"] + 1  # full remote gets extra
    elif remote == "hybrid":
        rahmen_plus += w["remote"]

    # Application signal bonus (#68) — boost similar jobs
    applied_titles = criteria.get("_applied_titles", [])
    if applied_titles:
        job_title = job.get("title", "").lower()
        for at in applied_titles:
            if at in job_title or job_title in at:
                rahmen_plus += 2  # applied for similar = strong signal
                break

    # Gehalt ueber das Nadeloehr (#1017). Bis v1.7.77 prueste GENAU
    # DIESER Weg `salary_estimated` nicht und vergab den vollen Bonus
    # auf eine geschaetzte Zahl — bei 95 Prozent des Bestands (2.406 von
    # 2.535 Stellen). `fit_analyse` und der Regler neutralisieren
    # Schaetzungen seit #827/#918, und `salary_type` `stuendlich` kannte
    # dieser Weg ueberhaupt nicht: 25 EUR/Stunde wurden gegen ein
    # Jahresgehalt gehalten, der Bonus konnte nie ausloesen.
    if w.get("gehalt", 0):
        from ..services import gehalt_vergleich as _geh_modul
        _geh = _geh_modul.vergleich(job, criteria)
        if _geh["erfuellt"]:
            rahmen_plus += w["gehalt"]

    # v1.7.22 (#942): Asymmetrie ist der Kern. Ein Bonus darf fehlende
    # Eignung NICHT kompensieren — deshalb ist der positive Rahmen
    # relativ zum Fachscore gedeckelt (null mal irgendetwas bleibt
    # null). Ein Malus darf vorhandene Eignung sehr wohl entwerten —
    # deshalb bleibt der negative Rahmen ungedeckelt: eine fachlich
    # passende Stelle, die sich als reine Administrationsrolle
    # entpuppt, soll abstuerzen duerfen.
    # WICHTIG: Der Deckel gilt nur, wenn ueberhaupt MUSS-Keywords
    # konfiguriert sind. Ohne sie gibt es keinen Fachscore, an dem man
    # etwas relativieren koennte — der Rahmen IST dann die Bewertung.
    # Ohne diese Ausnahme bekaeme jede Stelle 0, und zwar ausgerechnet
    # bei frischen Profilen, die noch keine MUSS-Liste gepflegt haben.
    # v1.7.68 (#968): ohne Pflichttreffer ist der Fachscore 0 und damit
    # auch der Deckel — die Stelle laege wieder bei 0, und das
    # Weiterrechnen waere wirkungslos gewesen. Deshalb hier derselbe
    # Sonderweg wie beim Kaltstart ohne MUSS-Liste, nur zusaetzlich hart
    # begrenzt: der Rahmen ordnet die Gruppe, ueber die fachlich nichts
    # bekannt ist, und ersetzt keine Passung (#942).
    if _ohne_muss:
        # v1.7.117 (#1052 Schritt 2): ohne Pflichttreffer traegt das,
        # was fachlich UEBRIG ist — die Wunschbegriffe. Der Rahmen
        # zaehlt hier nicht mehr mit: eine nahe, remote ausgeschriebene
        # Stelle ohne jeden Fachbezug stand sonst in der Liste wie eine
        # fachlich passende (#1051, dritter Befund).
        score = _tor.ersatz_score(fach_plus, minus_begriffe, w["muss"])
        # Das Verhaltenssignal kommt OBENDRAUF und nicht unter die
        # Obergrenze des Tors. Genau hier liegt der gemeldete Fall:
        # ein Multiprojektleiter ohne Pflichttreffer, auf den sich der
        # Mensch beworben hat, stand bei 0,0. Die Rangfolge gegenueber
        # Stellen MIT Pflichttreffer haelt die Sortierung, nicht die
        # Zahl — Gruppe vor Zahl (#968, #989).
        score = round(score + _neigung_punkte(job, criteria, w), 1)
        _teilscores_setzen(job, 0, rahmen_plus - rahmen_minus)
        return score
    # v1.7.116 (#1045, #1052): der Abzug ist jetzt ebenfalls gedeckelt,
    # auf seiner eigenen Seite und relativ zum Fachscore. Die Asymmetrie
    # oben hat sich am Bestand umgekehrt: ein kleiner Fachscore machte den
    # positiven Deckel klein und liess die Abzuege voll wirken — schwache
    # Treffer wurden nicht nur nicht hochgetragen, sondern aktiv ins Minus
    # gedrueckt. Beide Deckel werden auf DERSELBEN Groesse berechnet wie
    # das, was sie begrenzen (#1045 AK 1).
    # Gedeckelt sind nur die MINUS-BEGRIFFE. Entfernungs- und
    # Unbekannt-Abzuege bleiben frei, bis #1052 Schritt 2 die Entfernung
    # als Tor aus der Zahl nimmt — sie jetzt zu deckeln hiesse, eine
    # 400-km-Stelle ohne jeden Ersatz nach oben zu holen (#968, #950).
    # v1.7.117 (#1052 Schritt 2): es gibt keine Summe mehr, also auch
    # nichts mehr zu deckeln. Der Rahmen-Deckel aus #942 begrenzte den
    # Rahmen gegen den Fachwert, weil beide in DIESELBE Zahl liefen;
    # getrennt konkurrieren sie nicht, und ein Deckel auf eine Zahl,
    # die NEBEN einer anderen steht, begrenzt nichts. Damit erledigt
    # sich zugleich #1045, wo er mehr abzog als er begrenzen sollte.
    #
    # Der MINUS-Deckel bleibt: er begrenzt die Abzuege INNERHALB des
    # Fachwerts, und die stehen weiter in derselben Zahl. Bezug ist
    # bewusst der PFLICHT-Anteil und nicht Pflicht plus Wunsch —
    # sonst kauften Wunschbegriffe Platz fuer Abzuege frei.
    if muss:
        minus_deckel = minus_deckel_faktor(criteria) * fachscore
        fach_minus = min(minus_begriffe, minus_deckel)
        # Der Deckel aus #942 ist NICHT ganz entfallen, und das ist ein
        # Befund gegen die eigene Planung: er hatte zwei Aufgaben.
        #
        # Gegen die ENTFERNUNG wirkt er nicht mehr — sie steht in einer
        # eigenen Zahl und konkurriert nicht. Gegen die WUNSCHBEGRIFFE
        # sehr wohl: die stehen weiter in derselben Zahl wie die
        # Pflichttreffer. Und genau darum ging es in #942: von 82
        # PLUS-Keywords sind viele rein generisch (Senior, Lead, Remote,
        # Hamburg), und ohne Grenze traegt eine Stelle mit EINEM
        # Pflichttreffer und fuenf Allerweltsbegriffen mehr als eine mit
        # zwei echten Treffern. Nachgemessen am #942-Fall: 22 gegen 14.
        #
        # Der Schluessel bleibt `rahmen_deckel_faktor` — ihn umzubenennen
        # hiesse, den vom Menschen gesetzten Wert still fallen zu lassen.
        fach_plus = min(fach_plus, rahmen_deckel_faktor(criteria) * fachscore)
    else:
        fach_minus = minus_begriffe
    rahmen_effektiv = rahmen_plus - rahmen_minus
    # v1.7.95 (#1035): erst die Teile runden, dann addieren. Umgekehrt
    # wurde jeder Teil einzeln gerundet und die Summe aus den ungerundeten
    # Werten gebildet — "fachlich 7,5, Rahmen 3,8" neben einem Score von
    # 11,2. Die Aufteilung soll erklaeren, woher die Punkte kommen (#942);
    # dafuer muss sie aufgehen.
    fachscore = round(fachscore, 1)
    rahmen_effektiv = round(rahmen_effektiv, 1)
    # Der FACHWERT: Pflicht plus Wunsch minus die gedeckelten Abzuege,
    # dazu das Signal aus dem eigenen Verhalten. Er ist ab hier
    # `score` — die Zahl, nach der sortiert wird (Nutzerantwort
    # 15.09.2026, Punkt 3). Der Rahmenwert steht daneben.
    score = round(fachscore + fach_plus - fach_minus
                  + _neigung_punkte(job, criteria, w), 1)

    # Teilscores mitgeben: ohne sie sieht man nur die Summe und muss
    # raten, woher die Punkte kommen (#942).
    # `_fachscore` bleibt der PFLICHT-Anteil: `ohne_pflichttreffer`
    # erkennt daran, ob das MUSS-Tor aufging (#968). Wer dort PLUS
    # hineinrechnet, macht aus einer Stelle ohne jeden Pflichttreffer
    # eine mit — und die Markierung in der Liste waere falsch.
    _teilscores_setzen(job, fachscore, rahmen_effektiv)

    # v1.7.117 (#1052): NICHT mehr bei 0 gekappt. Nutzerwort vom
    # 16.09.2026: "es gibt keine ober oder untergrenze ... es kann
    # sogar sein, dass die besten stellen sogar einen Minus score
    # haben". Mit der Kappung saehen eine Stelle bei -8 und eine bei 0
    # gleich aus — und das ist genau die Sorte Zahl, wegen der #1052
    # aufgemacht wurde.
    #
    # #778: Mit Einzelgewichten/IDF kann score ein Float sein — auf eine
    # Nachkommastelle runden; der Default-Pfad (Ints) bleibt unveraendert.
    return round(score, 1)


def _zusammengefasst_fit(muss_hits) -> list:
    """Die Gruppen der getroffenen MUSS-Begriffe — leer, wenn keine."""
    try:
        from ..services.anforderungen import zusammengefasst
        return zusammengefasst(muss_hits)
    except Exception:  # pragma: no cover — eine Auskunft stoppt nie
        return []


def fit_analyse(job: dict, criteria: dict) -> dict:
    """Detailed fit analysis for a job — used by dashboard API.

    Returns dict with total_score, muss_hits, missing_muss, plus_hits,
    factors (breakdown), and risks.
    """
    # v1.7.17 (#917 Defekt D): dieselbe Textbasis wie calculate_score —
    # PBP-Notizen VOR dem Matchen ausblenden. Vorher matchte die
    # Fit-Analyse gegen den vollen Text inkl. redaktioneller Notizen,
    # calculate_score gegen den gestrippten; dieselbe Stelle bekam je
    # nach Pfad verschiedene Scores.
    _desc = _strip_pbp_notes(job.get("description", "") or "")
    from ..services import muss_tor as _tor
    text = _tor.tor_text(job, bereinigt=_desc)  # #1310: ein Tor-Text
    w = _parse_weights(criteria)

    muss = criteria.get("keywords_muss", [])
    plus = criteria.get("keywords_plus", [])
    # #667 (B19, beta.84): Minus-Keywords als weiche Score-Abwertung.
    minus = criteria.get("keywords_minus", [])

    # v1.7.17 (#917 Defekt D): Ausschluss-Keywords gelten in BEIDEN
    # Score-Pfaden. calculate_score setzte hart 0, fit_analyse ignorierte
    # die Liste — dieselbe Stelle hatte gleichzeitig Score 0 und 88, je
    # nachdem welches Tool zuletzt geschrieben hat. Strikt wie in
    # calculate_score (#762): Wortgrenzen, keine Synonym-Expansion.
    _raw_desc = job.get("description", "") or ""
    for _ko_kw in criteria.get("keywords_ausschluss", []):
        if _strict_keyword_match(_ko_kw, text):
            return {
                "total_score": 0,
                "muss_hits": [], "missing_muss": list(muss),
                "plus_hits": [], "minus_hits": [],
                "factors": {f"AUSSCHLUSS-Keyword '{_ko_kw}' — Score hart 0": 0},
                "risks": [
                    f"AUSSCHLUSS-Keyword '{_ko_kw}' kommt im Anzeigentext "
                    "vor — harter K.o. wie in der Stellenliste. Falls der "
                    "Treffer aus einer redaktionellen Notiz stammt: Notizen "
                    "gehören in die Notizen der Stelle (stelle_bearbeiten mit "
                    "notiz), dann zählen sie nicht."
                ],
                "ko_ausschluss": _ko_kw,
                "beschreibung_vorhanden": len(_raw_desc.strip()) >= 50,
                "beschreibung_kurz": 50 <= len(_raw_desc.strip()) < 400,
            }

    # #996: derselbe k.o. wie in calculate_score. Eine Regel in nur EINEN
    # der beiden Rechenwege zu bauen verschiebt die Divergenz bloss —
    # das hat dieses Projekt sieben Mal gekostet (#963 zuerst).
    from ..services import arbeitsregion as _region
    _fa_fremd, _fa_belege = _region.ausserhalb(job)
    if _fa_fremd:
        _fa_text = _region.hinweis(_fa_belege)
        return {
            "total_score": 0,
            "muss_hits": [], "missing_muss": list(muss),
            "plus_hits": [], "minus_hits": [],
            "factors": {"Ausserhalb des erreichbaren Rechtsraums — "
                        "Score hart 0": 0},
            "risks": [_fa_text],
            "ko_ausserhalb": _fa_belege,
            "beschreibung_vorhanden": len(_raw_desc.strip()) >= 50,
            "beschreibung_kurz": 50 <= len(_raw_desc.strip()) < 400,
        }

    # v1.7.12 (#827, C32): dieselbe Firmenabsatz-Logik wie calculate_score
    # — sonst erklaert die Fit-Analyse einen anderen Score als die Liste.
    _fa_grenze = _firmenabsatz_ende(_desc)
    if _fa_grenze > 0:
        _kern = f"{job.get('title', '')} {_desc[_fa_grenze:]}".lower()
    else:
        _kern = text

    def _fa_faktor(kw: str) -> float:
        if _fa_grenze <= 0 or _fuzzy_keyword_match(kw, _kern):
            return 1.0
        return w["firmenabsatz_faktor"]

    # #1287: Pflichtbegriffe fragt das Tor, auch im Kern — wie in
    # calculate_score (`_muss_faktor`). Der unscharfe Matcher bleibt PLUS.
    _muss_im_kern = (set(_tor.pflicht_treffer(criteria, _kern))
                     if _fa_grenze > 0 else None)

    def _fa_faktor_muss(kw: str) -> float:
        if _muss_im_kern is None or kw in _muss_im_kern:
            return 1.0
        return w["firmenabsatz_faktor"]

    # #183: Fuzzy-Matching auch in der Fit-Analyse
    # v1.7.12 (#827): PLUS zaehlt Begriffe nicht nochmal, die schon in
    # MUSS stehen — vorher wurden sie doppelt gewertet.
    _muss_norm = {kw.strip().lower() for kw in muss}
    plus_effektiv = [kw for kw in plus
                     if kw.strip().lower() not in _muss_norm]
    # v1.7.28 (#969): dieselbe Synonym-Regel wie in calculate_score —
    # sonst oeffnet das Tor und die Punkte bleiben aus. Gemessen: calc
    # 10,5 gegen fit 6,0 fuer dieselbe Anzeige. Der Guard-Test aus #963
    # haelt beide Wege zusammen.
    # #1287: `muss_hits` sind GENAU die Treffer des Tors
    # (`muss_tor.pflicht_treffer`). Vorher stand hier der unscharfe
    # Matcher mit Mehrwort-Split: "Data Office" galt als Treffer, sobald
    # "data" und "office" irgendwo im Text standen — die Liste meldete
    # zwei Pflichttreffer, der Score null. Und `missing_muss` fragte noch
    # einmal anders (ohne Alternativbezeichnungen), sodass ein Begriff in
    # beiden Listen stehen konnte.
    muss_hits = _tor.pflicht_treffer(criteria, text)
    missing_muss = [kw for kw in muss if kw not in muss_hits]
    plus_hits = [kw for kw in plus_effektiv if _fuzzy_keyword_match(kw, text)]
    # #755 (C25): MINUS strikt (Wortgrenzen + Phrase) statt fuzzy —
    # PLUS belohnt (Recall ok), MINUS bestraft (Praezision Pflicht).
    minus_hits = [kw for kw in minus if _minus_keyword_match(kw, text)]

    factors = {}
    total = 0

    # v1.7.10 (#778): dieselbe Punkte-Logik wie calculate_score —
    # Einzelgewichte immer, IDF + Top-5-Deckelung nur bei injizierten
    # Faktoren. Sonst laufen Listen-Score und Fit-Analyse auseinander.
    _overrides = _keyword_gewichte(criteria)
    _idf = criteria.get("_idf_faktoren") or {}
    if not isinstance(_idf, dict):
        _idf = {}

    _nur_firmenabsatz = (
        _fa_grenze > 0
        and (muss_hits or plus_hits)
        and all(kw not in _muss_im_kern for kw in muss_hits)
        and all(not _fuzzy_keyword_match(kw, _kern) for kw in plus_hits)
    )

    if muss_hits:
        # v1.7.66 (#1012): dieselbe Zusammenfassung wie in
        # calculate_score. Liefe nur einer der beiden Wege darueber,
        # waere das die Divergenz aus #963 — zum wievielten Mal auch
        # immer.
        from ..services.anforderungen import zaehlbare_punkte
        _muss_pts = sorted(
            zaehlbare_punkte(
                muss_hits,
                lambda kw: (_punkte_pro_treffer(kw, w["muss"], _overrides, _idf)
                            * _fa_faktor_muss(kw))),
            reverse=True,
        )
        if _idf:
            from ..services.kalibrierung import MUSS_TOP_N
            _muss_pts = _muss_pts[:MUSS_TOP_N]
        pts = round(sum(_muss_pts), 1)
        _label = f"MUSS-Keywords ({len(muss_hits)} Treffer)"
        if _fa_grenze > 0 and any(_fa_faktor_muss(kw) < 1.0 for kw in muss_hits):
            _label += " — teils nur im Firmenabsatz, abgewertet"
        factors[_label] = pts
        total += pts

    # v1.7.116 (#1052): PLUS und MINUS je Anforderung einmal — dieselbe
    # Zusammenfassung wie in calculate_score, sonst ist das #963 zum
    # naechsten Mal.
    from ..services.anforderungen import zaehlbare_punkte as _zaehlbar
    if plus_hits:
        pts = round(sum(_zaehlbar(
            plus_hits,
            lambda kw: (_punkte_pro_treffer(kw, w["plus"], _overrides, _idf)
                        * _fa_faktor(kw)))), 1)
        _label = f"PLUS-Keywords ({len(plus_hits)} Treffer)"
        if _fa_grenze > 0 and any(_fa_faktor(kw) < 1.0 for kw in plus_hits):
            _label += " — teils nur im Firmenabsatz, abgewertet"
        factors[_label] = pts
        total += pts

    # #667: Minus-Keywords abziehen — analog zu Plus, aber negativ.
    # Beispiel: kw="Automotive" mit Gewicht 1 -> -1 pro Treffer.
    # Bewusst weicher Malus, kein harter Ausschluss (das ist
    # keywords_ausschluss). Stelle bleibt in der Liste, rutscht nur runter.
    # #778: Override gilt, IDF bewusst nicht (wie in calculate_score).
    if minus_hits:
        pts = -round(sum(_zaehlbar(
            minus_hits,
            lambda kw: _punkte_pro_treffer(kw, w["minus"], _overrides, {}))), 1)
        factors[f"MINUS-Keywords ({len(minus_hits)} Treffer)"] = pts
        total += pts

    remote = job.get("remote_level", "unbekannt")
    if remote in ("remote", "hybrid"):
        # #963: calculate_score gibt vollstaendig Remote einen Punkt
        # mehr als Hybrid. fit_analyse tat das nicht — eine stille
        # Ein-Punkt-Divergenz je Remote-Stelle.
        _rp = w["remote"] + 1 if remote == "remote" else w["remote"]
        factors[f"Arbeitsmodell: {remote}"] = _rp
        total += _rp

    # v1.7.94 (#950 AK 6): dieselbe Zahl wie calculate_score (#963).
    from ..services import entfernung as _entf_fit
    dist = _entf_fit.preis_km(job, criteria)
    # #954: wie die Zahl entstanden ist, statt immer "Luftlinie".
    _art = _entf_fit.art_wort(job, criteria)
    fit_emp_type = job.get("employment_type", "festanstellung")
    # v1.7.99 (#1036): dieselbe Grenze wie calculate_score und die Automatik.
    fit_type_max = _entf_fit.grenze_km(criteria, fit_emp_type)
    if dist is not None:
        # #965 Befund 2: derselbe Reisewiderstand wie in
        # calculate_score. Eine Regel in nur EINEN von zwei parallelen
        # Rechenwegen zu bauen verschiebt die Divergenz bloss — das hat
        # dieses Projekt sieben Mal gekostet (#963 zuerst). Hier steht
        # der Aufschlag zusaetzlich als eigene Zeile in `factors`, damit
        # die Regel nachvollziehbar ist (AK 7).
        from ..services import reisewiderstand as _widerstand
        _fit_auf, _fit_belege = _widerstand.aufschlag(criteria, job)
        if _fit_auf:
            dist = dist + _fit_auf
            for _beleg in _fit_belege:
                factors[f"Reisewiderstand — {_beleg}"] = 0
        # #910: identische Kompensations-Logik wie calculate_score —
        # Basis-Malus, Kompensationsgrad und Ergebnis stehen GETRENNT
        # in den factors, damit die Rechnung nachvollziehbar bleibt.
        _fit_komp = entfernungs_kompensationsgrad(job, criteria)
        if dist > fit_type_max * 4:
            _basis = -w["fern_malus"]
            factors[f"Entfernung: {int(dist)} km {_art} (Max {fit_emp_type}: {fit_type_max} km)"] = _basis
            total += _basis
            if _fit_komp > 0:
                _gutschrift = round(-_basis * _fit_komp, 1)
                factors[f"Entfernungs-Malus durch Gehalt kompensiert "
                        f"({int(_fit_komp * 100)} %, #910)"] = _gutschrift
                total += _gutschrift
        elif dist > fit_type_max * 2:
            _basis = -1
            factors[f"Entfernung: {int(dist)} km {_art} (über Max {fit_type_max} km)"] = _basis
            total += _basis
            if _fit_komp > 0:
                _gutschrift = round(-_basis * _fit_komp, 1)
                factors[f"Entfernungs-Malus durch Gehalt kompensiert "
                        f"({int(_fit_komp * 100)} %, #910)"] = _gutschrift
                total += _gutschrift
        else:
            # #1036: gleitend, dieselbe Funktion wie calculate_score.
            pts = _entf_fit.naehe_punkte(dist, fit_type_max, w["naehe"])
            if pts:
                factors[f"Nähe: {int(dist)} km {_art} (Grenze {fit_type_max:g} km)"] = pts
                total += pts

    risks = []

    # Gehalt ueber dasselbe Nadeloehr wie der Basis-Score (#1017).
    # Die Regeln standen HIER schon richtig — Schaetzung neutral seit
    # #827/#918, Stundensatz seit #920. Sie lagen nur als zweite Fassung
    # neben `calculate_score`, und die beiden liefen auseinander: gleiche
    # Stelle, nur `salary_estimated` gedreht, ergab 3.0 gegen 2.0.
    from ..services import gehalt_vergleich as _geh_modul
    _geh = _geh_modul.vergleich(job, criteria)
    if _geh["stand"] == _geh_modul.GESCHAETZT:
        factors[_geh["grund"]] = 0
    elif _geh["erfuellt"]:
        factors["Gehalt passt zu Erwartung"] = w.get("gehalt", 1)
        total += w.get("gehalt", 1)
    elif _geh["deutlich_darunter"]:
        risks.append(
            f"Gehalt ({_geh['job_text']}) liegt unter "
            f"Mindestvorstellung ({_geh['wunsch_text']})")
    if missing_muss:
        risks.append(f"{len(missing_muss)} MUSS-Keywords nicht gefunden")
    if not job.get("url"):
        risks.append("Kein Link zur Stellenanzeige vorhanden")
    if job.get("employment_type") == "freelance" and not job.get("salary_info"):
        risks.append("Freelance ohne Tagessatz-Angabe")

    # #1390 (1.9.0-beta.3, Entscheidung des Inhabers 09.12.2026): der
    # Abgleich mit dem Profil laeuft ueber `Profilbegriffe`, dieselbe
    # Pruefung wie `skill_gap_analyse` und `lebenslauf_bewerten`. Bis
    # beta.2 standen hier nur die NAMEN der Kompetenzen als Teilstring im
    # Anzeigentext - ein Begriff, der nur in einem Projekt oder im Titel
    # einer Station stand, oder "AV" gegen "Arbeitsvorbereitung", galt
    # als nicht vorhanden. Der Faktor ist Rahmen/Information (punkte.
    # FACH_PRAEFIXE), er geht nicht in die Punkte und nicht in den Verdict.
    profil_abgleich = None
    if criteria.get("_profil"):
        from ..services.profil_begriffe import Profilbegriffe
        profil_abgleich = Profilbegriffe(criteria["_profil"]).anzeigen_abgleich(
            _desc, job.get("title") or "")
        _belegt = profil_abgleich["belegt"]
        _offen = profil_abgleich["nicht_gefunden"]
        if _belegt:
            factors[f"Kompetenzen-Match ({len(_belegt)} Begriffe im Profil belegt)"] = len(_belegt)
        if len(_offen) > len(_belegt):
            risks.append(
                f"Wenige Begriffe der Anzeige in deinem Profil gefunden "
                f"({len(_belegt)}/{len(_belegt) + len(_offen)})")

    # v1.7.35 (#972): Die automatische Hochschulabschluss-Pruefung ist
    # ERSATZLOS entfernt — Risiko-Hinweis, Malus und Feld.
    #
    # Drei Runden Nachbesserung (#698 Malus, #918 Bewerberstatistiken,
    # #955 beschreibende Wendungen) drehten sich alle um dieselbe Frage:
    # fordert die ANZEIGE einen Abschluss. Die Profilseite wurde nie
    # angefasst — sie kannte nur "Hochschulabschluss ja/nein".
    #
    # Damit war der Satz "Dein Profil enthält keinen" schlicht falsch:
    # ein Staatlich gepruefter Techniker liegt auf DQR-Niveau 6, also
    # demselben wie ein Bachelor, und landete trotzdem in der Schublade
    # "gar kein Abschluss". **Ein Merkmal, dessen Profilseite nie
    # modelliert wurde, darf kein k.o.-Kriterium sein.**
    #
    # Eine vierte Nachbesserung muesste DQR/EQR-Stufen fuer Techniker,
    # Meister, Fachwirt und auslaendische Abschluesse modellieren. Das
    # steht in keinem Verhaeltnis: dass eine Anzeige ein Studium nennt,
    # steht ohnehin im Text, den der Mensch liest.
    #
    # Der WAEHLBARE Ablehnungsgrund `kein_hochschulabschluss` bleibt —
    # ob das ein Ausschluss ist, entscheidet der Mensch je Stelle.
    desc = job.get("description") or ""
    # v1.7.23 (#952): Wurde der Anzeigentext bei der alten Grenze
    # abgeschnitten? Dann fehlt der Anforderungsteil. Das Feld
    # `beschreibung_unvollstaendig` haengt daran und bleibt — es sagt
    # etwas ueber die DATENLAGE, nicht ueber den Menschen.
    from .textgrenzen import ist_gekappt as _ist_gekappt
    # #1048: mit Quelle — `hays` kappte bei 500, nicht bei 2000.
    _text_gekappt = _ist_gekappt(desc, job.get("source"))

    # #180: Warnung bei fehlender Beschreibung
    if len(desc.strip()) < 50:
        risks.insert(0, "BESCHREIBUNG FEHLT — Score ist unzuverlässig! "
                     "Lade die Stellenbeschreibung nach: stellenbeschreibung_nachladen(hash), "
                     "oder übernimm den Anzeigentext mit stelle_bearbeiten(hash, "
                     "beschreibung=...). Nicht neu anlegen, die Stelle gibt es schon.")

    # v1.7.12 (#827): ALLE Keyword-Treffer sitzen im Firmen-Werbeabsatz —
    # die Anzeige redet ueber das Portfolio der Firma, nicht ueber die
    # Rolle. Belegter Fall: fachfremde Rolle sammelte 30 Punkte aus dem
    # Selbstdarstellungs-Absatz eines IT-Dienstleisters.
    if _nur_firmenabsatz:
        risks.insert(0,
            "KEYWORD-TREFFER NUR IM FIRMENABSATZ — alle MUSS/PLUS-Treffer "
            "stehen in der Selbstdarstellung der Firma, keiner in der "
            "Aufgabenbeschreibung. Die Punkte sind entsprechend abgewertet; "
            "die Rolle selbst hat mit deinen Suchbegriffen vermutlich "
            "nichts zu tun.")

    # #667: Risk-Hinweis wenn viele Minus-Treffer (weicher als k.o., aber
    # transparent fuer den User wenn die Stelle nicht zuoberst rutscht).
    if minus_hits and len(minus_hits) >= 2:
        risks.append(
            f"{len(minus_hits)} MINUS-Keyword-Treffer "
            f"({', '.join(minus_hits[:3])}{'...' if len(minus_hits) > 3 else ''}) "
            "- weiche Abwertung im Score."
        )

    # v1.7.24 (#963): der Rahmen-Deckel aus #942 sass NUR in
    # calculate_score. Dadurch lieferten die beiden Rechenwege fuer
    # dieselbe Stelle unterschiedliche Zahlen — bis zu 6 Punkte auf 21
    # gemessen, und welche davon in der Liste stand, hing davon ab,
    # welches Tool zuletzt lief.
    #
    # MERKE: das ist ein Fehler in MEINER #942-Arbeit. Eine Regel in
    # einen von zwei parallelen Rechenwegen einzubauen, verschiebt die
    # Divergenz nur an eine neue Stelle. Der Guard-Test
    # test_963_beide_rechenwege_stimmen_ueberein haelt sie kuenftig
    # zusammen — die fuenf Kommentare "dieselbe Logik wie
    # calculate_score" (#762/#778/#827/#910/#917) haben das nicht
    # geschafft.
    #
    # `factors` bildet `total` vollstaendig ab; der Anteil laesst sich
    # daraus ableiten, ohne die Akkumulation umzubauen.
    # v1.7.24 (#963): dasselbe MUSS-Tor wie calculate_score (#940).
    # Ohne es rechnete fit_analyse eine Stelle ohne einen einzigen
    # MUSS-Treffer allein aus PLUS-Keywords hoch — und schrieb den Wert
    # anschliessend ueber die 0 aus der Liste. Genau der gemeldete Fall:
    # basis_score 0, fit_analyse 20,8, gespeichert 20.
    #
    # Bewusst KEIN vorzeitiger Ausstieg: das Ergebnis muss alle Felder
    # behalten (beschreibung_vorhanden, beschreibung_unvollstaendig,
    # ...), sonst brechen Aufrufer weg, die nur die Analyse lesen. Das
    # Tor nullt den Score, es kuerzt nicht die Auskunft.
    _kein_muss_tor = bool(muss) and not muss_hits  # #1287: dieselbe Liste
    # v1.7.68 (#968): AK 5 — beide Rechenwege tragen die Betriebsart
    # gemeinsam. Stuende sie nur in `calculate_score`, haette dieselbe
    # Stelle je nach Werkzeug einen anderen Wert; das ist #963 und
    # #917 Defekt D, zum dritten Mal an derselben Stelle.
    from ..services import muss_tor as _tor
    _tor_gewichtet = _kein_muss_tor and _tor.gewichtet_aktiv(criteria)
    if _kein_muss_tor:
        risks.insert(0,
            "KEIN MUSS-KEYWORD GETROFFEN — die Stelle erfüllt keine "
            "deiner Pflichtanforderungen. PLUS-Keywords allein tragen "
            "keinen Score."
            if not _tor_gewichtet else
            "KEIN MUSS-KEYWORD GETROFFEN — die Stelle erfüllt keine "
            "deiner Pflichtanforderungen. Sie ist nicht verworfen, "
            "steht aber hinter jeder Stelle mit Pflichttreffer "
            "(MUSS-Tor: gewichtet).")

    # v1.7.117 (#1052 Schritt 2): dieselbe Trennung wie in
    # `calculate_score`. MUSS, PLUS und MINUS bilden den FACHWERT;
    # Entfernung, Remote, Gehalt und Vertragsform den Rahmenwert. Die
    # beiden werden nirgends addiert — deshalb ist `total` ab hier
    # der Fachwert und nicht mehr die Summe.
    #
    # Der Rahmen-Deckel aus #942 ist weg: er begrenzte den Rahmen
    # gegen den Fachwert, weil beide in dieselbe Zahl liefen.
    _zahlen = {k: v for k, v in factors.items() if isinstance(v, (int, float))}
    _fach = sum(v for k, v in _zahlen.items() if k.startswith("MUSS-Keywords"))
    _fach_plus = sum(v for k, v in _zahlen.items()
                     if k.startswith("PLUS-Keywords"))
    _minus_begriffe = -sum(v for k, v in _zahlen.items()
                           if k.startswith("MINUS-Keywords"))
    _rahmen_plus = sum(
        v for k, v in _zahlen.items()
        if v > 0 and not k.startswith(("MUSS-Keywords", "PLUS-Keywords")))
    _rahmen_minus = -sum(
        v for k, v in _zahlen.items()
        if v < 0 and not k.startswith("MINUS-Keywords"))
    if muss_hits and _fach > 0:
        # Der MINUS-Deckel bleibt: er begrenzt die Abzuege INNERHALB
        # des Fachwerts (#1045).
        _minus_deckel = minus_deckel_faktor(criteria) * _fach
        if _minus_begriffe > _minus_deckel:
            _entlastet = _minus_begriffe - _minus_deckel
            _minus_begriffe = _minus_deckel
            factors["Abzüge über Deckel begrenzt"] = round(_entlastet, 1)
        # Und derselbe Deckel auf die Wunschbegriffe wie in
        # `calculate_score`. Er ist nicht ganz entfallen: gegen die
        # Entfernung wirkt er nicht mehr, gegen PLUS sehr wohl — die
        # stehen weiter in derselben Zahl wie die Pflichttreffer (#942).
        _plus_deckel = rahmen_deckel_faktor(criteria) * _fach
        if _fach_plus > _plus_deckel:
            _gekuerzt = _fach_plus - _plus_deckel
            _fach_plus = _plus_deckel
            factors["Wunschbegriffe über Deckel gekürzt"] =                 -round(_gekuerzt, 1)
    # Das Signal aus dem eigenen Verhalten, als eigener Faktor mit
    # Beleg — Nutzervorgabe: nachvollziehbar, und wer sieht, dass die
    # Aehnlichkeit an einem unerwuenschten Wort haengt, kann
    # gegensteuern.
    _neigung_signal = _neigung_beleg(job, criteria, w)
    if _neigung_signal.get("punkte"):
        factors[_neigung_signal["label"]] = _neigung_signal["punkte"]
    total = round(_fach + _fach_plus - _minus_begriffe
                  + _neigung_signal.get("punkte", 0.0), 1)

    if _tor_gewichtet:
        # Ohne Pflichttreffer traegt, was fachlich uebrig ist — die
        # Wunschbegriffe, nicht der Rahmen (#1051, dritter Befund).
        total = _tor.ersatz_score(_fach_plus, _minus_begriffe, w["muss"])
        total = round(total + _neigung_signal.get("punkte", 0.0), 1)
        _fach = 0
        factors = {
            f"Kein MUSS-Keyword getroffen — höchstens "
            f"{_tor.obergrenze(w['muss']):g} Punkte aus PLUS":
                round(total - _neigung_signal.get("punkte", 0.0), 1),
        }
        if _neigung_signal.get("punkte"):
            factors[_neigung_signal["label"]] = _neigung_signal["punkte"]
    elif _kein_muss_tor:
        # Das harte Tor nullt den Fachwert — das Verhaltenssignal
        # bleibt als zweite Tuer, gedeckelt wie in `gewichtet`.
        _neig = min(_neigung_signal.get("punkte", 0.0),
                    _tor.obergrenze(w["muss"]))
        total = round(max(0.0, _neig), 1)
        _fach = 0
        factors = {"Kein MUSS-Keyword getroffen — Score 0": 0}
        if _neig > 0:
            factors[_neigung_signal["label"]] = total

    # C96 (#1087 C1): der Dialog listete alle Faktoren untereinander,
    # als ergaeben sie die Zahl — Rahmenfaktoren gehen aber seit v1.7.117
    # nicht mehr ein. Getrennt zurueckgegeben, damit sich die Fachfaktoren
    # genau zur Zahl addieren.
    from ..services.punkte import faktoren_teilen as _faktoren_teilen
    _faktoren_fach, _faktoren_rahmen = _faktoren_teilen(
        factors, _neigung_signal.get("label") if _neigung_signal.get("punkte") else None)
    _ergebnis = {
        "faktoren_fach": _faktoren_fach,
        "faktoren_rahmen": _faktoren_rahmen,
        # v1.7.117 (#1052): NICHT mehr bei 0 gekappt — der Fachwert darf
        # negativ sein, und eine Stelle bei -8 und eine bei 0 duerfen
        # nicht gleich aussehen (Nutzerwort 16.09.2026).
        "total_score": total,
        # #999: die Zahl allein sagt nichts, weil ihre Obergrenze aus den
        # Kriterien folgt. Sie wandert deshalb NIE ohne ihren Bezug nach
        # draussen.
        #
        # v1.7.117 (#1052): `total_score` ist der FACHWERT, also gehoert
        # das FACHmaximum daneben und nicht mehr der Gesamt-Hoechstwert.
        # Mit dem alten Bezug haette eine Anzeige, die fachlich alles
        # trifft, unter 100 Prozent gelegen — die in #999 geprueste
        # Eigenschaft waere STILL gebrochen. Ein Prozentwert wird daraus
        # trotzdem nicht gebildet (das Kriterium ist zurueckgezogen); die
        # Zahl steht als Zusatzangabe daneben.
        "total_score_max": fach_maximum(criteria),
        "fachscore": round(_fach, 1),
        "rahmenscore": round(_rahmen_plus - _rahmen_minus, 1),
        "muss_hits": muss_hits,
        # v1.7.66 (#1012) AK 4: welche Treffer als EINE Anforderung
        # gezaehlt wurden. Ohne diese Auskunft waere die Zusammenfassung
        # eine stille Score-Aenderung — und wer eine Zahl sinken sieht,
        # ohne den Grund zu erfahren, sucht ihn an der falschen Stelle
        # (#987 MERKE 5).
        "muss_zusammengefasst": _zusammengefasst_fit(muss_hits),
        "missing_muss": missing_muss,
        "plus_hits": plus_hits,
        # #667: Minus-Treffer im Result transparent machen — Claude kann
        # sie zitieren ("Stelle hat 'Automotive' und 'SAP' getroffen, das
        # zieht den Score").
        "minus_hits": minus_hits,
        "factors": factors,
        "risks": risks,
        "beschreibung_unvollstaendig": _text_gekappt,
        "beschreibung_vorhanden": len(desc.strip()) >= 50,
        # #762: Beschreibung da, aber nur eine Kurznotiz (typisch nach
        # stelle_manuell_anlegen). Dann matchen kaum MUSS-Keywords -> der Score
        # ist kuenstlich niedrig. Das ist KEIN fachliches Urteil, sondern
        # fehlende Datengrundlage. Echte Anzeigen liegen deutlich ueber 400
        # Zeichen; darunter behandeln wir den Score als nicht belastbar.
        "beschreibung_kurz": 50 <= len(desc.strip()) < 400,
    }
    if profil_abgleich is not None:
        # #1390: welche Begriffe der Anzeige im Profil stehen (Kompetenzen,
        # Stationen samt Titel/Aufgaben/Erfolgen, Projekte, Abkuerzungen in
        # beide Richtungen). "nicht_gefunden" heisst: im Profiltext nicht
        # gefunden - nicht "kann der Mensch nicht".
        _ergebnis["profil_abgleich"] = {
            "im_profil_belegt": profil_abgleich["belegt"],
            "im_profil_nicht_gefunden": profil_abgleich["nicht_gefunden"],
        }
    if _kein_muss_tor:
        # Die Empfehlung muss der Zahl folgen — sonst steht ein
        # freundliches Urteil ueber einer Null. Das gilt in BEIDEN
        # Betriebsarten: `gewichtet` laesst die Stelle sichtbar, es
        # macht sie nicht empfehlenswert.
        _ergebnis["ohne_pflichttreffer"] = True
        _ergebnis["empfehlung"] = {
            "kategorie": "NICHT_EMPFOHLEN",
            "kurz": "Keine Pflichtanforderung erfüllt.",
            "begruendung": (
                "Von deinen MUSS-Keywords trifft keines zu. Ein hoher "
                "PLUS-Anteil ändert daran nichts."
                if not _tor_gewichtet else
                "Von deinen MUSS-Keywords trifft keines zu. Die Stelle "
                "bleibt sichtbar, steht aber hinter jeder Stelle mit "
                "Pflichttreffer."),
        }
    return _ergebnis




# v1.7.126 (#1072): `REMOTE_KEYWORDS` ist ersatzlos entfallen — die
# Liste warf starke Signale, Angebote und Einsatzraeume in einen Topf.
# Die Aufteilung steht bei `detect_remote_level`.


_TEILREMOTE = re.compile(
    r"(?<!\d)(?:[1-9]\d?)\s*%\s*(?:remote|mobil|homeoffice|home[- ]office)"
    r"|(?<!\d)[1-4](?:\s*(?:-|bis)\s*[1-4])?\s*tage?\s*(?:pro\s*woche\s*|/\s*woche\s*)?"
    r"(?:im\s*|ins\s*)?(?:remote|mobil|homeoffice|home[- ]office)")


#: v1.7.126 (#1072): Formulierungen, die ein ANGEBOT neben dem Buero
#: beschreiben — "mobiles Arbeiten moeglich", "Homeoffice nach
#: Einarbeitung". Gemessen am Bestand standen sie ueberwiegend unter den
#: Vorteilen; als "vollstaendig remote" gewertet, fiel die Entfernung weg.
_REMOTE_ALS_ANGEBOT = (
    "homeoffice", "home office", "home-office", "mobiles arbeiten",
    "mobile arbeit", "flexibler arbeitsort", "flexible arbeitsmodelle",
)
#: Starke Signale fuer einen Arbeitsplatz ohne Buero.
_REMOTE_STARK = (
    "remote", "work from home", "working from home", "wfh",
    "ortsunabhaengig", "ortsunabhängig", "standortunabhaengig",
    "standortunabhängig",
)


def detect_remote_level(text: str) -> str:
    """Detect remote/hybrid/on-site from job description.

    v1.7.126 (#1072): die Rangfolge ist eine Kostenfrage. Ein falsches
    "hybrid" kostet einen Entfernungsabzug, ein falsches "remote" blendet
    die Entfernung ganz aus. Deshalb: ausdruecklich vollstaendig ->
    remote; jedes Hybrid- oder Anteil-Signal -> hybrid; Homeoffice als
    Angebot -> hybrid; nur die starken Remote-Woerter -> remote.
    "bundesweit" und "deutschlandweit" beschreiben den Einsatzraum oder
    die Firmengroesse, keinen Arbeitsplatz — gemessen stand "bundesweit
    rund 4.000 Mitarbeitende" in einer Laboranzeige.
    """
    # #1299: geschuetzte und schmale Leerzeichen ("100 % remote" aus einer
    # Webseite) zaehlen wie ein Leerzeichen — sonst traf die Liste nur
    # zufaellig ueber das blosse Wort "remote" weiter unten, und ein "hybrid"
    # im selben Text schlug sie.
    text_lower = re.sub(r"[\s   ]+", " ", text.lower())
    if any(kw in text_lower for kw in [
            "100% remote", "100 % remote", "vollstaendig remote",
            "vollständig remote", "full remote", "fully remote",
            "voll remote", "komplett remote", "100%-remote",
            "rein remote", "100% homeoffice", "100 % homeoffice",
            "komplett im homeoffice", "ausschliesslich im homeoffice",
            "ausschließlich im homeoffice", "remote-first", "remote first"]):
        return "remote"
    if any(kw in text_lower for kw in ["hybrid", "teilweise remote", "2-3 tage"]):
        return "hybrid"
    # #1072: ein Anteil unter 100 % ist hybrid — "bis zu 50 % remote",
    # "2 Tage Homeoffice pro Woche". Vorher griff darauf das blosse Wort
    # "remote" darunter und machte daraus "vollstaendig remote".
    if _TEILREMOTE.search(text_lower):
        return "hybrid"
    if any(kw in text_lower for kw in _REMOTE_ALS_ANGEBOT):
        return "hybrid"
    if any(kw in text_lower for kw in _REMOTE_STARK):
        return "remote"
    return "unbekannt"


# ── Salary Extraction & Estimation (PBP v0.10.0) ─────────────

# v1.7.79 (#1018): `SALARY_PATTERNS` und `_normalize_salary` sind
# ersatzlos entfernt — die Erkennung liegt in
# `services/gehalt_extraktion.py`. Sie hier stehen zu lassen waere
# ein Muster ohne Leser gewesen, und davon hat dieses Projekt genug
# gefunden (#993, #1000, #1008).

def extract_salary_from_text(text: str) -> tuple:
    """Gehalt aus einem Anzeigentext — Nadeloehr in `gehalt_extraktion`.

    v1.7.79 (#1018): die Muster lagen hier und verlangten NIRGENDS ein
    Waehrungszeichen. "Teilzeit: 30-35 Stunden pro Woche" wurde damit
    zu einem Stundensatz von 30 bis 35 Euro — und weil der Wert aus
    dem Text stammt, mit `salary_estimated = 0`, also als BELEGT.
    Am Bestand gemessen waren **10 von 12 stuendlich-Treffern in
    Wahrheit Arbeitszeiten**.

    Die Rueckgabeform bleibt `(min, max, art)`, weil zahlreiche
    Aufrufer genau dieses Tupel entpacken. Wer den Befund braucht —
    warum nichts gefunden wurde, ob die Anzeige monatlich rechnet —
    ruft `gehalt_extraktion.extrahieren`.
    """
    from ..services import gehalt_extraktion as _geh_extrakt
    return _geh_extrakt.als_tupel(text)

_SALARY_TITLE_RANGES = {
    # (min_annual, max_annual) for festanstellung
    "junior": (40000, 55000),
    "trainee": (35000, 45000),
    "werkstudent": (20000, 30000),
    "praktikant": (15000, 25000),
    "senior": (75000, 110000),
    "lead": (85000, 120000),
    "principal": (95000, 130000),
    "head": (90000, 130000),
    "director": (100000, 150000),
    "manager": (80000, 120000),
    "architekt": (75000, 110000),
    "architect": (75000, 110000),
    "consultant": (60000, 90000),
    "berater": (60000, 90000),
    "ingenieur": (55000, 85000),
    "engineer": (55000, 85000),
    "entwickler": (55000, 85000),
    "developer": (55000, 85000),
    "analyst": (50000, 75000),
    "admin": (45000, 65000),
    "administrator": (45000, 65000),
    "sachbearbeiter": (35000, 50000),
    "projektmanager": (65000, 95000),
    "project manager": (65000, 95000),
    "teamlead": (75000, 105000),
    "teamleiter": (75000, 105000),
    "scrum master": (65000, 90000),
    "product owner": (70000, 100000),
    "data scientist": (65000, 95000),
    "devops": (65000, 95000),
    "plm": (60000, 90000),
    "sap": (65000, 100000),
}

_DAILY_RATE_TITLE_RANGES = {
    # (min_daily, max_daily) for freelance
    "junior": (400, 600),
    "senior": (900, 1400),
    "lead": (1000, 1500),
    "architekt": (1000, 1500),
    "architect": (1000, 1500),
    "consultant": (800, 1200),
    "berater": (800, 1200),
    "ingenieur": (700, 1100),
    "engineer": (700, 1100),
    "entwickler": (700, 1100),
    "developer": (700, 1100),
    "projektmanager": (900, 1300),
    "project manager": (900, 1300),
    "scrum master": (800, 1200),
    "plm": (800, 1200),
    "sap": (900, 1400),
}

# Regional adjustment factors
_REGION_FACTORS = {
    "muenchen": 1.15, "münchen": 1.15, "munich": 1.15,
    "frankfurt": 1.10, "stuttgart": 1.10, "hamburg": 1.08,
    "duesseldorf": 1.05, "düsseldorf": 1.05, "koeln": 1.05, "köln": 1.05,
    "berlin": 1.0,
    "leipzig": 0.90, "dresden": 0.90, "chemnitz": 0.88,
    "rostock": 0.88, "magdeburg": 0.88, "erfurt": 0.90,
}


def estimate_salary(title: str, employment_type: str, location: str) -> tuple:
    """Estimate salary based on job title, type, and location.

    Returns (salary_min, salary_max, salary_type).
    """
    # #1015: fuer Praktika und studentische Taetigkeiten wird NICHT
    # geschaetzt. Die Spannen dieser Tabelle beschreiben Vollzeit-
    # Anstellungen; auf ein Pflichtpraktikum angewandt kamen dabei
    # 80.000 bis 120.000 EUR heraus (belegter Fall des Melders), und die
    # Zahl floss in die Durchschnittskennzahl. **Lieber keine Angabe als
    # eine unmoegliche** — eine geratene Zahl, die wie eine gemessene
    # aussieht, ist dieselbe Klasse Fehler wie ein erfundener Zeitpunkt
    # (#987) oder ein erfundener Monat (#1006).
    #
    # Die Art kommt aus demselben Nadeloehr wie der Filter. Eine zweite
    # Markerliste hier waere genau die Bauform, die dieses Projekt
    # sechzehnmal gekostet hat.
    from ..services import stellenart as _art_modul
    _art = _art_modul.erkenne({"title": title,
                               "employment_type": employment_type})
    if _art["art"] in (_art_modul.PRAKTIKUM, _art_modul.WERKSTUDENT):
        return None, None, None

    title_lower = (title or "").lower()
    location_lower = (location or "").lower()

    if employment_type == "freelance":
        lookup = _DAILY_RATE_TITLE_RANGES
        default_min, default_max = 700, 1100
        salary_type = "taeglich"
    else:
        lookup = _SALARY_TITLE_RANGES
        default_min, default_max = 50000, 70000
        salary_type = "jaehrlich"

    # Find best matching title keyword
    best_min, best_max = default_min, default_max
    for keyword, (s_min, s_max) in lookup.items():
        if keyword in title_lower:
            best_min, best_max = s_min, s_max
            break

    # Regional adjustment
    factor = 1.0
    for city, f in _REGION_FACTORS.items():
        if city in location_lower:
            factor = f
            break

    return round(best_min * factor), round(best_max * factor), salary_type
