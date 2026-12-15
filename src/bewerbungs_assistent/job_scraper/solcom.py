"""SOLCOM — IT- und Engineering-Projektliste: einmal laden, lokal filtern (#1478).

Geschichte:
- #653 (25.04.2026): Bot-Schutz, HTTP 403 auf jeden automatischen Abruf; seitdem nur im Browser.
- #1435 (24.11.2026): die alte Suchadresse `/de/projektportal.aspx` gab es nicht mehr, die neue Projektliste antwortete
  weiter mit 403.
- #1478 (15.12.2026, gemessen): `https://www.solcom.de/fuer-freelancer/projektliste` antwortet einem automatischen
  Abruf mit HTTP 200 und traegt ALLE Projekte in einer Seite (270 Karten `article.project-offer-card`, rund 3 MB).
  robots.txt erlaubt den Pfad (`User-agent: *` sperrt nur `/core/`, `/profiles/` und einzelne Dateien), die Seite
  traegt `robots: index, follow`, eigene Nutzungsbedingungen verlinkt sie nicht (nur Impressum und Datenschutz).
  Der Filter `aufgaben=<Begriff>` der Seite taugt nicht als Suche: 60 Begriffe ergaben zusammen 33 Projekte, die meist
  nicht zum Begriff passten. Deshalb EIN Abruf je Lauf und der gemeinsame Stichwort-Abgleich (#1394) hier im Adapter.

Eine Karte traegt: Titel mit Projektnummer, Link zur Detailseite, Meta-Angaben (Kennziffer, Dauer, Start, Ort, Land,
Arbeitsmodell, Remote-Anteil, Vertragsart, Auslastung) und einen Aufgaben-Auszug. Die Projektnummer steigt mit jedem
neuen Projekt; sie steht im Hash, damit zwei Projekte mit gleichem Titel zwei Stellen bleiben.
"""
from __future__ import annotations

import logging
import re

from bs4 import BeautifulSoup

from . import detect_remote_level, make_session, rohtreffer, stelle_hash
from .rohtreffer import http_ok as _http_ok  # #1435
from .stichwort_abgleich import passt as _passt
from .textgrenzen import fuer_speicher

logger = logging.getLogger("bewerbungs_assistent.scraper.solcom")

LISTEN_URL = "https://www.solcom.de/fuer-freelancer/projektliste"
BASIS = "https://www.solcom.de"

# Ehrlicher PBP-Kennsatz (`make_session`), wie die Probe: am 15.12.2026 antwortete die Liste beiden Kennsaetzen mit 200,
# ingenieur.de wies am selben Tag nur den vorgetaeuschten Browser ab (#1478).
_HEADERS = {
    "Accept-Language": "de-DE,de;q=0.9",
}

_DATUM = re.compile(r"^\d{1,2}\.\d{1,2}\.\d{4}$")
_DAUER = re.compile(r"\b(monat|woche|jahr|tag)", re.I)
_VERTRAG = re.compile(r"freiberuflich|arbeitnehmer|anue|festanstellung|werkvertrag", re.I)
_MODELL = re.compile(r"^(hybrid|remote|vor ort|onsite)$", re.I)
_LAENDER = {"deutschland", "österreich", "oesterreich", "schweiz", "europa", "eu"}


def _meta_lesen(werte: list[str]) -> dict:
    """Ordnet die Meta-Angaben einer Karte nach ihrem Inhalt zu (die Reihenfolge der Seite ist kein Vertrag)."""
    meta: dict = {}
    for i, wert in enumerate(werte):
        w = wert.strip()
        if not w:
            continue
        if i == 0 and w.isdigit():
            meta["kennziffer"] = w
        elif _DATUM.match(w):
            meta.setdefault("start", w)
        elif w.lower().startswith("remote:"):
            meta["remote_anteil"] = w.split(":", 1)[1].strip()
        elif _VERTRAG.search(w):
            meta["vertrag"] = w
        elif _MODELL.match(w):
            meta["modell"] = w
        elif _DAUER.search(w):
            meta.setdefault("dauer", w)
        elif w.lower() in _LAENDER:
            meta["land"] = w
        elif w.endswith("%"):
            meta["auslastung"] = w
        elif not w.isdigit():
            meta.setdefault("ort", w)
    return meta


def projekte_aus_liste(html: str) -> list[dict] | None:
    """Liest die Projektkarten der Liste. None = die Seite traegt keine Kartenliste (Aufbau geaendert, Sperrseite)."""
    soup = BeautifulSoup(html or "", "html.parser")
    karten = soup.select("article.project-offer-card")
    if not karten:
        return None
    projekte = []
    for karte in karten:
        link = karte.select_one(".project-offer-card__title a[href]")
        if not link:
            continue
        kopf = link.get_text(" ", strip=True)
        m = re.match(r"^(\d{5,})\s+(.*)$", kopf)
        nummer, titel = (m.group(1), m.group(2)) if m else ("", kopf)
        if not titel:
            continue
        href = link.get("href") or ""
        meta = _meta_lesen([(li.find("span") or li).get_text(" ", strip=True)
                            for li in karte.select(".project-offer-card__meta-item")])
        beschreibung_el = karte.select_one(".project-offer-card__description")
        beschreibung = beschreibung_el.get_text("\n", strip=True) if beschreibung_el else ""
        projekte.append({
            "nummer": nummer,
            "titel": titel,
            "url": href if href.startswith("http") else f"{BASIS}{href}",
            "beschreibung": beschreibung,
            **meta,
        })
    return projekte


def _als_stelle(p: dict) -> dict:
    ort = ", ".join(x for x in (p.get("ort"), p.get("land")) if x)
    kopf = [f"SOLCOM-Projekt {p['nummer']}" if p.get("nummer") else "SOLCOM-Projekt"]
    for feld, name in (("start", "Start"), ("dauer", "Dauer"), ("modell", "Arbeitsmodell"),
                       ("remote_anteil", "Remote"), ("auslastung", "Auslastung"), ("vertrag", "Vertrag")):
        if p.get(feld):
            kopf.append(f"{name}: {p[feld]}")
    text = " · ".join(kopf) + ("\n\n" + p["beschreibung"] if p.get("beschreibung") else "")
    return {
        "hash": stelle_hash("solcom.de", f"{p.get('nummer', '')} {p['titel']}".strip()),
        "title": p["titel"],
        "company": "SOLCOM",
        "location": ort,
        "url": p["url"],
        "source": "solcom",
        "description": fuer_speicher(text),
        "employment_type": "freelance",
        "remote_level": detect_remote_level(
            f"{p['titel']} {ort} {p.get('modell', '')} {p.get('remote_anteil', '')}"),
    }


def _suchbegriffe(params: dict) -> list:
    kw = params.get("keywords", {})
    if isinstance(kw, dict):
        return list(kw.get("general") or [])
    return list(kw or [])


def search_solcom(params: dict) -> list:
    """Ein Abruf der ganzen Projektliste, dann der gemeinsame Stichwort-Abgleich (#1394) je Projekt."""
    begriffe = _suchbegriffe(params)
    try:
        with make_session(content_type="html", timeout=45, extra_headers=_HEADERS) as client:
            antwort = client.get(LISTEN_URL)
    except Exception as exc:
        logger.warning("SOLCOM: Projektliste nicht abrufbar: %s", exc)
        raise
    if not _http_ok("solcom", antwort):
        logger.warning("SOLCOM: Projektliste HTTP %s", antwort.status_code)
        return []
    projekte = projekte_aus_liste(antwort.text)
    if projekte is None:
        logger.warning("SOLCOM: die Projektliste traegt keine Projektkarten mehr (Seitenaufbau geaendert?)")
        return []
    rohtreffer.melde("solcom", len(projekte))
    stellen = [_als_stelle(p) for p in projekte
               if _passt(begriffe, p["titel"], "", p.get("beschreibung", ""), quelle="solcom")]
    logger.info("SOLCOM: %d von %d Projekten passen zu den Suchbegriffen", len(stellen), len(projekte))
    return stellen
