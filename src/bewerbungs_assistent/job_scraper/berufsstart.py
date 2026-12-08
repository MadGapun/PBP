"""Berufsstart.de RSS (#590 Aufgabe B.4).

berufsstart.de bedient den Karriere-Einstieg fuer Studenten und
Absolventen. Public RSS-Feeds:

    GET https://www.berufsstart.de/jobs/rss

Filterung clientseitig nach Keyword + Region.
"""

from __future__ import annotations

import logging
import re
from xml.etree import ElementTree as ET

import httpx
from .rohtreffer import http_ok as _http_ok  # #1435

from . import detect_remote_level, stelle_hash, make_session
from .stichwort_abgleich import passt as _passt
from .textgrenzen import fuer_speicher
from . import rohtreffer

logger = logging.getLogger("bewerbungs_assistent.scraper.berufsstart")

_BASE = "https://www.berufsstart.de/jobs/rss"
_TIMEOUT = 12


def _strip_html(text: str) -> str:
    if not text:
        return ""
    # #1047: Absaetze, Listen und Ueberschriften bleiben erhalten.
    from .html_text import gegliederter_text
    return fuer_speicher(gegliederter_text(text))


def _matches(title: str, desc: str, keywords: list,
              region: str | None) -> bool:
    haystack = f"{title} {desc[:1500]}".lower()
    if keywords:
        if not _passt(keywords, title, "", desc[:1500], quelle="berufsstart"):
            return False
    if region:
        if region.lower() in haystack:
            return True
        return False
    return True


def _parse_item(item: ET.Element) -> dict | None:
    def _t(name: str) -> str:
        el = item.find(name)
        return (el.text or "").strip() if el is not None and el.text else ""

    title = _t("title")
    if not title:
        return None
    link = _t("link")
    desc = _strip_html(_t("description"))
    return {
        "hash": stelle_hash("berufsstart", f"{link} {title}"),
        "title": title,
        "company": "Nicht angegeben",
        "location": "",
        "url": link,
        "source": "berufsstart",
        "description": desc,
        # Berufsstart deckt Trainee/Junior-Tier ab
        "employment_type": "",  # #1335: nicht angegeben, die Anzeige entscheidet
        "remote_level": detect_remote_level(f"{title} {desc[:500]}"),
    }


def search_berufsstart(params: dict) -> list[dict]:
    kw_data = params.get("keywords", {})
    if isinstance(kw_data, dict):
        keywords = kw_data.get("general", [])
        regionen = kw_data.get("regionen", [])
    else:
        keywords = kw_data or []
        regionen = []
    region = regionen[0] if regionen else None

    found: list[dict] = []
    try:
        # v1.7.0-beta.51 (#624 Phase 2): zentraler make_session-Helper
        with make_session(content_type="rss", timeout=_TIMEOUT) as client:
            r = client.get(_BASE)
            if not _http_ok("berufsstart", r):
                logger.debug("Berufsstart HTTP %d", r.status_code)
                return []
            try:
                root = ET.fromstring(r.content)
            except ET.ParseError as exc:
                logger.warning("Berufsstart Parse-Fehler: %s", exc)
                return []
            # #995: melden, was die QUELLE geliefert hat — der
            # Rueckgabewert unten ist bereits gefiltert.
            rohtreffer.melde("berufsstart", len(root.findall('.//item')))
            for item in root.findall(".//item"):
                j = _parse_item(item)
                if not j:
                    continue
                if not _matches(j["title"], j["description"], keywords, region):
                    continue
                found.append(j)
    except Exception as exc:
        logger.warning("Berufsstart Verbindungsfehler: %s", exc)

    logger.info("Berufsstart: %d Stellen gefunden", len(found))
    return found
