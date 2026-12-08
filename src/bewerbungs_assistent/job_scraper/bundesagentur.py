"""Bundesagentur für Arbeit REST API scraper.

Uses the public REST API (no authentication needed).
Reliable, no anti-bot measures.

#489 (seit v1.6.0-beta.2):
    Retry-Logik mit exponential backoff bei 503/transienten Fehlern (in
    ~30% der Faelle wirft die API ein „DNS cache overflow"-503, das auf
    Wiederholung ohne Aenderung verschwindet), plus Umkreis-Parameter
    und iOS-App User-Agent fuer stabile Ergebnisse.
"""

import logging
import time

import httpx

from . import detect_remote_level, make_session, stelle_hash
from .textgrenzen import fuer_speicher
from ..services import anzeigenalter

logger = logging.getLogger("bewerbungs_assistent.scraper.bundesagentur")

# v1.7.11 (#807/B29): Die Suche laeuft auf v6 — v4 und v5 liefern seit
# Sommer 2026 HTTP 404. Die produktivste Quelle von PBP lief dadurch ins
# Leere. Die DETAIL-API bleibt bewusst auf v4 (siehe DETAIL_URL unten):
# v5/v6 antworten dort mit 403.
API_URL = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs"
API_KEY = "jobboerse-jobsuche"  # Public key, no registration needed

# iOS-App User-Agent laut bundesAPI/jobsuche-api — die API mag dort einen
# Client-Kontext sehen statt leerem/python-UA (#489).
USER_AGENT = "Jobsuche/2.12.0 (de.arbeitsagentur.jobboerse; build:1081; iOS 16.0) Alamofire/5.6.2"

# Retry-Konfiguration (#489)
_RETRY_STATUS = {500, 502, 503, 504}
_RETRY_MAX = 3
_RETRY_BACKOFF_BASE = 2.0  # 2s, 4s, 8s

DEFAULT_KEYWORDS = [
    "Software Engineer", "Projektmanager", "Data Analyst",
    "DevOps Engineer", "Consultant", "Product Manager",
]

# #500: Limit fuer Detail-API-Calls pro Keyword. Vorher wurde fuer JEDE
# der bis zu 100 Stellen pro Keyword die Detail-API aufgerufen — das macht
# bei 6 Keywords 600 sequentielle Calls, also 5+ Minuten allein fuer BA.
# Wir holen Detail-Beschreibungen jetzt nur fuer die ersten N Treffer pro
# Keyword; fuer den Rest bleibt der `beruf`-String als Kurzbeschreibung.
# Das beschleunigt BA um Faktor ~4 ohne Volumenverlust.
_DETAIL_FETCH_LIMIT_PER_KW = 20


def _request_with_retry(client: httpx.Client, url: str, params: dict | None = None,
                        letzter_status: list | None = None) -> httpx.Response | None:
    """GET mit Retry+Backoff fuer transiente Fehler (#489).

    Liefert None bei permanenten Fehlern oder nach erschoepften Retries,
    damit der Caller einfach `continue`-en kann.

    v1.7.70 (#1014): `letzter_status` ist eine Liste, in die der zuletzt
    gesehene HTTP-Code geschrieben wird. Ohne sie ging die Auskunft
    verloren — und ein eindeutiges 404 der Detail-API sah danach genauso
    aus wie ein Timeout. Das ist derselbe Fehler wie oben im
    Nachlade-Pfad, nur eine Ebene tiefer: **eine vorhandene Antwort wird
    zu einer fehlenden gemacht** (#989).

    Bewusst ein Ausgabe-Parameter statt eines geaenderten
    Rueckgabewerts: die beiden Aufrufer pruefen auf `is None`, und ein
    Tupel haette beide umgebaut, ohne dass einer davon den Status
    braucht.
    """
    # v1.7.0-beta.52 (#624 Phase 3): Headers kommen jetzt von make_session.
    # Per-Request-Override nicht mehr noetig — der Client hat X-API-Key
    # und iOS-User-Agent schon gesetzt.
    last_exc: Exception | None = None
    for attempt in range(1, _RETRY_MAX + 1):
        try:
            resp = client.get(url, params=params)
            if letzter_status is not None:
                letzter_status.append(resp.status_code)
            if resp.status_code == 200:
                return resp
            if resp.status_code in _RETRY_STATUS and attempt < _RETRY_MAX:
                wait = _RETRY_BACKOFF_BASE ** attempt
                logger.info("BA %d (%s) — retry %d/%d in %.1fs",
                            resp.status_code, url.split("/")[-1][:40], attempt, _RETRY_MAX, wait)
                time.sleep(wait)
                continue
            # Permanente Fehler (4xx ausser Retry-Liste) oder letzter Versuch
            logger.warning("BA API %d nach Versuch %d fuer %s", resp.status_code, attempt, params)
            return None
        except (httpx.TimeoutException, httpx.TransportError) as e:
            last_exc = e
            if attempt < _RETRY_MAX:
                wait = _RETRY_BACKOFF_BASE ** attempt
                logger.info("BA Transport-Fehler (%s) — retry %d/%d in %.1fs",
                            type(e).__name__, attempt, _RETRY_MAX, wait)
                time.sleep(wait)
                continue
            logger.error("BA Transport-Fehler nach %d Versuchen: %s", attempt, e)
            return None
    if last_exc:
        logger.error("BA: alle Retries erschoepft (%s)", last_exc)
    return None


def search_bundesagentur(params: dict) -> list:
    """Search Bundesagentur für Arbeit job API.

    Args:
        params: Search parameters with optional 'keywords' list

    Returns:
        List of job dicts
    """
    kw_data = params.get("keywords", {})
    if isinstance(kw_data, dict):
        keywords = kw_data.get("general", DEFAULT_KEYWORDS)
        regionen = kw_data.get("regionen", [])
    else:
        keywords = kw_data or DEFAULT_KEYWORDS
        regionen = []
    criteria = params.get("criteria", {}) or {}
    # #489: Umkreis aus Criteria uebernehmen (Dashboard-Einstellung „Umkreis km")
    umkreis = criteria.get("umkreis_km") or params.get("umkreis") or 100
    jobs = []

    # v1.7.0-beta.52 (#624 Phase 3): make_session mit iOS-App-UA-Override.
    # API erwartet diesen UA fuer stabile Ergebnisse (#489).
    with api_session() as client:
        for kw in keywords:
            try:
                api_params = {
                    "was": kw,
                    "size": 100,          # #489: API erlaubt bis 100 pro Seite
                    "page": 1,
                    "pav": "false",       # nur oeffentliche Stellen
                    "angebotsart": 1,     # nur Stellenangebote (kein Ausbildung/Praktikum)
                }
                if regionen:
                    api_params["wo"] = regionen[0]
                    api_params["umkreis"] = umkreis
                resp = _request_with_retry(client, API_URL, params=api_params)
                if resp is None:
                    continue

                data = resp.json()
                # v6 hat die Felder umbenannt (#807/B29). Fallback auf die
                # v4-Namen bleibt stehen, damit ein spaeterer Rueckbau oder
                # ein zwischenzeitlich abweichender Server nicht sofort
                # wieder alles kippt.
                stellenangebote = (data.get("ergebnisliste")
                                   or data.get("stellenangebote") or [])

                for idx, s in enumerate(stellenangebote):
                    title = s.get("stellenangebotsTitel") or s.get("titel", "")
                    company = (s.get("firma") or s.get("arbeitgeber")
                               or "Nicht angegeben")
                    location = ""
                    lokationen = s.get("stellenlokationen") or []
                    if lokationen:
                        location = (lokationen[0].get("adresse", {})
                                    .get("ort", "") or "")
                    if not location:
                        location = (s.get("arbeitsort", {}) or {}).get("ort", "")
                    ref_nr = s.get("referenznummer") or s.get("refnr", "")

                    # Detail-API nur fuer die ersten N pro Keyword (#500),
                    # sonst die Berufsbezeichnung als Kurzbeschreibung.
                    description = s.get("hauptberuf") or s.get("beruf", "")
                    # VOR dem Zweig initialisiert: gelesen wird es
                    # danach immer, gefuellt nur hier. Eine Variable,
                    # die in den falschen Zweig faellt, ist ein
                    # NameError im Kaltstart (v1.7.54 MERKE 4).
                    _ba_geh: dict = {}
                    # v1.7.84 (#1023): dieselbe Vorsichtsmassnahme wie
                    # bei `_ba_geh` — VOR dem Zweig angelegt, sonst
                    # NameError im Kaltstart.
                    _ba_merk: dict = {}
                    if ref_nr and idx < _DETAIL_FETCH_LIMIT_PER_KW:
                        description = _fetch_ba_detail(
                            client, ref_nr,
                            gehalt_raus=_ba_geh,
                            merkmale_raus=_ba_merk) or description

                    # v1.7.0-beta.7 (#526): Direkte jobdetail-URL statt
                    # jobsuche/suche?id=... — letzteres landet auf der
                    # Suchergebnis-Seite und nicht in der Stellenanzeige.
                    job = {
                        "hash": stelle_hash("arbeitsagentur.de", title),
                        "title": title,
                        "company": company,
                        "location": location,
                        "url": f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{ref_nr}",
                        "source": "bundesagentur",
                        "description": fuer_speicher(description),
                        "employment_type": "",  # #1335: nicht angegeben, die Anzeige entscheidet
                        "remote_level": detect_remote_level(f"{title} {location} {description}"),
                    }
                    # #1018: die strukturierte Angabe gewinnt. Sie steht
                    # hier VOR der Anreicherung, und die extrahiert nur
                    # `if not job.get("salary_min")` — damit laeuft die
                    # Regex ueber den Fliesstext gar nicht erst an, wenn
                    # die Quelle eine Zahl geliefert hat. Kein zweiter
                    # Vorrang-Mechanismus noetig.
                    if _ba_geh:
                        job.update(_ba_geh)
                    # #1023: Umfang und Arbeitnehmerueberlassung aus der
                    # strukturierten Antwort. `bundesagentur` schrieb bis
                    # hierher fuer JEDE Stelle `festanstellung` — die
                    # Quelle sagt es besser, und sie wurde nicht gefragt.
                    if _ba_merk:
                        job.update(_ba_merk)
                    # v1.7.26 (#949 Befund 2): das Veroeffentlichungs-
                    # datum ist ein eigenstaendiges Signal — `found_at`
                    # sagt nur, wann PBP die Stelle gesehen hat. Die
                    # Schluesselnamen unterscheiden sich zwischen den
                    # API-Versionen, deshalb tolerant gelesen und im
                    # Zweifel gar nichts gesetzt: ein falsches Datum
                    # erfindet ein Frischesignal.
                    _pub = anzeigenalter.aus_rohdaten(s)
                    if _pub:
                        job["veroeffentlicht_am"] = _pub
                    jobs.append(job)

                time.sleep(0.5)  # Be polite
            except Exception as e:
                logger.error("BA search error for '%s': %s", kw, e)

    logger.info("Bundesagentur: %d Stellen gefunden", len(jobs))
    return jobs


# #489: Detail-URL — base64(refnr) statt nacktem refnr, sonst 403.
# v1.7.11 (#807): bleibt auf v4! Getestet 06.08.2026: v4 -> 200,
# v5/v6 -> 403 "No match found for request". Nicht mit der Suche mitziehen.
DETAIL_URL = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v4/jobdetails/{encoded}"


def api_session():
    """Die Sitzung fuer die BA-API — an EINER Stelle gebaut (#1014).

    Schluessel und iOS-User-Agent sind Pflicht (#489/#624): ohne sie
    antwortet die API mit 403. Der Nachlade-Pfad braucht dieselbe
    Sitzung wie der Suchlauf — eine zweite Fassung der Header waere die
    naechste Gelegenheit, dass eine davon veraltet und PBP daraufhin
    "geblockt" meldet, obwohl nur ein Header fehlt.
    """
    return make_session(
        content_type="json",
        timeout=30,
        user_agent=USER_AGENT,
        extra_headers={"X-API-Key": API_KEY},
    )


def _extract_text(data: dict, path: str) -> str:
    """Extract string value from nested dict using dot-notation path."""
    current = data
    for key in path.split("."):
        if isinstance(current, dict):
            current = current.get(key, "")
        else:
            return ""
    return current if isinstance(current, str) else ""



# v1.7.79 (#1018): die Bundesagentur liefert die Verguetung STRUKTURIERT.
# `gehaltsspanneVon`/`gehaltsspanneBis` kamen im ganzen Projekt nicht vor,
# gelesen wurde nur `verguetungsangabe` als Text in die Beschreibung — und
# danach lief eine Regex ueber den Fliesstext. Eine verlaessliche Zahl
# zugunsten einer Textsuche zu verwerfen ist dieselbe Klasse wie die
# Hydration-Funde aus #925/#926.
_BA_ART = {
    "JAHRESGEHALT": "jaehrlich",
    "MONATSGEHALT": "monatlich",
    "STUNDENLOHN": "stuendlich",
    "TAGESSATZ": "taeglich",
}


def _ba_gehalt(data: dict) -> dict:
    """Die strukturierte Verguetung aus einer Detail-Antwort.

    Leeres dict, wenn die Felder fehlen oder unplausibel sind — dann
    bleibt es beim Fliesstext, also beim bisherigen Verhalten.
    """
    from ..services import gehalt_extraktion as _ge

    try:
        von = data.get("gehaltsspanneVon")
        bis = data.get("gehaltsspanneBis")
        art = _BA_ART.get(str(data.get("verguetungsangabe") or "").upper())
        if von is None or not art:
            return {}
        von = float(von)
        bis = float(bis) if bis is not None else round(von * 1.1, 2)
        von, bis = _ge.gesund(von, bis)
        unten, oben = _ge.GRENZEN[art]
        if not (unten <= von <= oben):
            return {}
        if art == "monatlich":
            von, bis = von * _ge.MONATE_PRO_JAHR, bis * _ge.MONATE_PRO_JAHR
            art = "jaehrlich"
        return {"salary_min": von, "salary_max": bis, "salary_type": art,
                "salary_estimated": 0}
    except (TypeError, ValueError) as exc:  # pragma: no cover
        logger.debug("BA-Gehalt nicht lesbar: %s", exc)
        return {}


def _ba_merkmale(data: dict) -> dict:
    """Umfang und Anstellungsform aus den strukturierten BA-Feldern.

    Die Detail-API liefert `arbeitszeitVollzeit`,
    `arbeitszeitTeilzeitVormittag`, `arbeitszeitTeilzeitNachmittag`,
    `arbeitszeitTeilzeitFlexibel` und `istArbeitnehmerUeberlassung`.

    **Beides gesetzt heisst `beides`** — die Anzeige bietet dann
    tatsaechlich an, und das ist keine Mehrdeutigkeit, sondern eine
    Zusage (#1023). Ist nichts gesetzt, bleibt der Umfang leer und die
    Erkennung faellt auf den Titel zurueck; `vollzeit` zu unterstellen
    waere der stille Nulltarif aus #989.
    """
    ergebnis: dict = {}
    voll = bool(data.get("arbeitszeitVollzeit"))
    teil = any(bool(data.get(k)) for k in (
        "arbeitszeitTeilzeit",
        "arbeitszeitTeilzeitVormittag",
        "arbeitszeitTeilzeitNachmittag",
        "arbeitszeitTeilzeitFlexibel",
        "arbeitszeitTeilzeitSchicht",
        "arbeitszeitWochenende",
    ))
    if voll and teil:
        ergebnis["arbeitsumfang"] = "beides"
    elif teil:
        ergebnis["arbeitsumfang"] = "teilzeit"
    elif voll:
        ergebnis["arbeitsumfang"] = "vollzeit"

    if data.get("istArbeitnehmerUeberlassung"):
        # Die Quelle SAGT es. Bis v1.7.83 wurde dasselbe aus
        # Stichwoertern im Fliesstext geraten (`ablehnungsgruende.py`).
        ergebnis["employment_type"] = "zeitarbeit"

    befristung = str(data.get("befristung") or "").upper()
    if befristung.startswith("BEFRISTET"):
        ergebnis["befristet"] = 1
    elif befristung.startswith("UNBEFRISTET"):
        ergebnis["befristet"] = 0
    return ergebnis


def _fetch_ba_detail(client: httpx.Client, ref_nr: str,
                     status_raus: list | None = None,
                     gehalt_raus: dict | None = None,
                     merkmale_raus: dict | None = None) -> str:
    """Fetch full job description from BA detail API.

    #387: The BA API v4 nests description fields in various locations.
    We check multiple paths to handle both old and new response formats.
    #489: Retry+Backoff auch hier — die Detail-API hat dasselbe 503-Flackern.
    """
    try:
        import base64
        encoded = base64.b64encode(ref_nr.encode("utf-8")).decode("ascii")
        resp = _request_with_retry(client, DETAIL_URL.format(encoded=encoded),
                                   letzter_status=status_raus)
        if resp is None:
            return ""
        data = resp.json()
        parts = []

        # Primary description fields — API v4 liefert camelCase (#489),
        # die lowercase-Varianten bleiben als Fallback fuer aeltere Responses.
        _fields = [
            "stellenangebotsBeschreibung",     # #489: Hauptfeld der neuen API
            "stellenangebotsTitel",
            "verguetungsangabe",
            "vertragsdauer",
            "arbeitgeberdarstellung",
            "arbeitgeberdarstellungUrl",
            # Legacy / Fallback
            "stellenbeschreibung",
            "stellenangebotsbeschreibung",
            "stellenangebotsinhalte.stellenbeschreibung",
            "stellenangebotsinhalte.beschreibung",
            "beruf",
            "branche",
            "taetigkeit",
        ]
        for path in _fields:
            val = _extract_text(data, path)
            if val and val not in parts:
                parts.append(val)

        # Also check freieBezeichnung and details from top-level dict values
        for key in ("freieBezeichnung", "externeUrl", "beschreibung"):
            val = data.get(key, "")
            if val and isinstance(val, str) and val not in parts:
                parts.append(val)

        # #1018: die Verguetung liegt hier STRUKTURIERT vor
        # (`gehaltsspanneVon`/`Bis`, `verguetungsangabe`). Bis v1.7.78 las
        # PBP davon nur `verguetungsangabe` als TEXT in die Beschreibung
        # und liess danach eine Regex ueber den Fliesstext laufen. Die
        # verlaessliche Angabe war da und wurde zugunsten einer Schaetzung
        # aus Prosa verworfen. Aus DERSELBEN Antwort gelesen, nicht aus
        # einem zweiten Abruf (#1014 MERKE 3).
        if gehalt_raus is not None:
            gehalt_raus.update(_ba_gehalt(data))

        # v1.7.84 (#1023): Umfang und Arbeitnehmerueberlassung liegen
        # hier ebenfalls STRUKTURIERT vor. Der Melder hat die Felder
        # benannt; im Projekt kam keines davon vor. Zeitarbeit wurde
        # stattdessen aus Stichwoertern im Text GERATEN, obwohl die
        # Quelle es ausdruecklich sagt. Aus DERSELBEN Antwort gelesen
        # (#1014 MERKE 3).
        if merkmale_raus is not None:
            merkmale_raus.update(_ba_merkmale(data))

        desc = " | ".join(parts) if parts else ""
        if not desc:
            logger.debug("BA detail for %s: no description fields found in keys %s",
                         ref_nr, list(data.keys()))
        return desc
    except Exception as e:
        logger.debug("BA detail error for %s: %s", ref_nr, e)
        return ""
