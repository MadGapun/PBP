"""ingenieur.de (VDI) Job-Scraper — Engineering-Jobboerse des VDI.

Spezialisiert auf Ingenieur- und Technik-Stellen.
Kein Login erforderlich. HTML-Scraping via requests.

v1.7.104 (#1042): die Karten liest `jobboerse_karten` (dieselbe Plattform
wie Jobware). Bis v1.7.103 traf die Auswahl auch jeden Bestandteil einer
Karte (173 Treffer bei 15 Karten); jede Stelle stand 2-4-mal in der Liste,
fuer jede Kopie wurde die Detailseite erneut geholt, und die Firma war der
"erste beliebige Text" der Karte — ein HTML-Kommentar.
"""

import logging
import time

import httpx
from .rohtreffer import http_ok as _http_ok  # #1435

from . import stelle_hash, detect_remote_level, fetch_description_from_detail, make_session
from .jobboerse_karten import karten_aus_html

logger = logging.getLogger("bewerbungs_assistent.scraper.ingenieur_de")

FALLBACK_QUERIES = [
    "Software Engineer", "Projektmanager", "Data Analyst",
    "DevOps Engineer", "Consultant",
]

# #1478 (gemessen 15.12.2026): der vorgetaeuschte Chrome-Kennsatz bekam HTTP 403 (16 von 16 Abrufen im Suchlauf, und
# einzeln nachgemessen), der ehrliche PBP-Kennsatz der Probe HTTP 200 mit Stellen. Es war keine Drosselung: die Seite
# weist den falschen Browser ab. Deshalb dieselbe Sitzung wie die Probe (`make_session`, #748: Probe == Adapter).
HEADERS = {
    "Accept-Language": "de-DE,de;q=0.9",
}

#: #1478: so viele abgewiesene Abrufe in Folge, dann endet der Lauf - weitere Abrufe aendern am Befund nichts.
ABBRUCH_NACH_SPERREN = 3

BASIS_URL = "https://jobs.ingenieur.de"


def _stelle(titel: str, firma: str, ort: str, url: str) -> dict:
    return {
        # Der Titel stimmte schon bis v1.7.103 — die Kennung bleibt, und ein
        # Wiederfund fuellt Firma und Ort der gespeicherten Zeile.
        "hash": stelle_hash("ingenieur.de", titel),
        "title": titel,
        "company": firma or "Unbekannt",
        "location": ort,
        "url": url,
        "source": "ingenieur_de",
        "description": "",
        "employment_type": "",  # #1335: nicht angegeben, die Anzeige entscheidet
        "remote_level": detect_remote_level(f"{titel} {ort}"),
    }


def _region(params: dict) -> str:
    """Die erste Region aus den Suchkriterien — oder leer (#1042 Punkt 3)."""
    regionen = (params.get("keywords") or {}).get("regionen") or []
    region = str(regionen[0]).strip() if regionen else ""
    return "" if region.lower() in ("", "deutschland", "germany") else region


def search_ingenieur_de(params: dict) -> list:
    """Search ingenieur.de jobs via HTML scraping."""
    jobs = []
    gesehen: set = set()
    kw_data = params.get("keywords", {})
    queries = kw_data.get("general", FALLBACK_QUERIES)[:8]

    sperren_in_folge = 0
    with make_session(content_type="html", timeout=30, extra_headers=HEADERS) as client:
        # v1.7.128 (#1042 Punkt 3): erst die eigene Region, dann bundesweit.
        # Gemessen 25.09.2026: nur `l=` wirkt (ort/location/where werden
        # ignoriert), und zwar als ENGER Filter — 20 Treffer bundesweit,
        # 9 bzw. 1 mit Region. Deshalb zusaetzlich, nicht statt: eine
        # Region darf keine Stelle kosten (Recall vor Praezision, #910).
        region = _region(params)
        orte = ([region] if region else []) + [""]
        for query in queries:
            if sperren_in_folge >= ABBRUCH_NACH_SPERREN:
                logger.warning("ingenieur.de: %d Abrufe in Folge abgewiesen - Lauf beendet", sperren_in_folge)
                break
            for ort in orte:
                if sperren_in_folge >= ABBRUCH_NACH_SPERREN:
                    break
                try:
                    # v1.7.19 (#927): Der Pfad ist /jobs, NICHT /suche —
                    # /suche antwortet mit HTTP 404 (live geprueft 18.08.2026,
                    # alle Varianten).
                    resp = client.get(
                        f"{BASIS_URL}/jobs",
                        params={"q": query, **({"l": ort} if ort else {})},
                    )
                    if not _http_ok("ingenieur_de", resp):
                        logger.debug("ingenieur.de HTTP %d for '%s'", resp.status_code, query)
                        if resp.status_code in (403, 429):
                            sperren_in_folge += 1
                        continue
                    sperren_in_folge = 0

                    vorher = len(jobs)
                    for k in karten_aus_html(resp.text, BASIS_URL):
                        # Jede Anzeige genau einmal — auch ueber Suchbegriffe
                        # hinweg. Bis v1.7.103 zaehlte das Log die Kopien mit.
                        if k["url"] in gesehen:
                            continue
                        gesehen.add(k["url"])
                        jobs.append(_stelle(k["titel"], k["firma"], k["ort"], k["url"]))

                    logger.debug("ingenieur.de: %d neu fuer '%s'", len(jobs) - vorher, query)
                    time.sleep(1.5)
                except Exception as e:
                    logger.error("ingenieur.de error for '%s' (%s): %s", query, ort or "bundesweit", e)

    # Beschreibungen von den Detailseiten — einmal je Anzeige.
    if jobs:
        with make_session(content_type="html", timeout=30, extra_headers=HEADERS) as detail_client:
            for job in jobs:
                if job.get("description") or not job.get("url"):
                    continue
                desc = fetch_description_from_detail(job["url"], detail_client)
                if desc:
                    job["description"] = desc
                    job["remote_level"] = detect_remote_level(
                        f"{job['title']} {job.get('location', '')} {desc}"
                    )
                time.sleep(1)
        fetched = sum(1 for j in jobs if j.get("description"))
        logger.info("ingenieur.de: %d/%d Beschreibungen von Detail-Seiten", fetched, len(jobs))

    logger.info("ingenieur.de: %d Stellen gefunden", len(jobs))
    return jobs
