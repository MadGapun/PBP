"""Duplikat-Erkennung fuer Stellen (#471).

Haertet die Duplikat-Pruefung in stelle_manuell_anlegen gegen:
- Firma mit Klammer-Zusaetzen (z.B. "Systemhaus Nord Ltd." vs. "Systemhaus Nord Ltd. (Endkunde: Anlagenbau Sued)")
- Rechtsform-Suffixe (GmbH, AG, Ltd., KG, ...)
- Titel-Umformulierungen mit gleichem Fachbereich
- Zeitnaehe als zusaetzliches Signal
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Iterable, Optional

# Rechtsform-Suffixe die beim Vergleich ignoriert werden
_LEGAL_SUFFIXES = (
    "gmbh & co. kg", "gmbh & co kg", "gmbh + co kg",
    "ag & co kg", "ag + co kg",
    "gmbh", "ag", "kg", "ohg", "ug", "se",
    "ltd.", "ltd", "limited",
    "inc.", "inc", "llc", "plc",
    "e.v.", "ev", "e. v.",
    "co.", "co", "corp.", "corp",
    "holding", "group", "gruppe",
)

# Domaenen-Keywords: markieren den Fachbereich. v1.7.0-beta.87 (#670):
# NICHT mehr als Standalone-Trigger — nur noch als Bonus in der Titel-
# Aehnlichkeit (_title_similarity). Ein einzelnes geteiltes "PLM" macht
# zwei sonst verschiedene Stellen NICHT zu Duplikaten.
_DOMAIN_KEYWORDS = {
    "plm", "sap", "erp", "cad", "pdm", "ecm", "dms",
    "devops", "sre", "mlops", "qa",
    "teamcenter", "windchill", "aras", "enovia", "3dexperience",
    "solidworks", "catia", "nx", "inventor",
}

# v1.7.0-beta.87 (#670): Schwellwerte fuer die Duplikat-Entscheidung.
# Die Titel-Aehnlichkeit (inkl. Domain-Keyword-Bonus) muss diesen Wert
# erreichen, sonst KEIN Duplikat. Bloße Zeitnaehe oder ein einzelnes
# geteiltes Keyword reichen NICHT mehr.
_TITLE_DUP_THRESHOLD = 0.5
# Unterschiedliche URLs sind ein starkes "verschiedene Stellen"-Signal —
# dann nur bei nahezu identischem Titel als Duplikat werten.
_TITLE_DUP_THRESHOLD_DIFF_URL = 0.85


def normalize_company_name(name: Optional[str]) -> str:
    """Normalisiere Firmennamen fuer Vergleich.

    - lowercase
    - Inhalt in runden Klammern entfernen
    - Rechtsform-Suffixe abschneiden (GmbH, Ltd., ...)
    - Umlaute auf ASCII, uebrige Akzente auf den Grundbuchstaben (#1117)
    - Whitespace und Satzzeichen kollabieren

    Das Ergebnis haengt nur vom Namen ab und wird zwischengespeichert: ein
    Stellenabgleich fragt denselben Namen hundertfach (Stelle x Bewerbung).
    """
    if not name:
        return ""
    return _firma_normalisiert(str(name))


#: Buchstaben mit Strich oder Ligatur zerlegt Unicode nicht in Grundbuchstabe
#: und Akzent - sie brauchen eine eigene Zeile (#1117).
_SONDERBUCHSTABEN = str.maketrans({
    "ø": "o", "æ": "ae", "œ": "oe", "ł": "l", "đ": "d", "ð": "d", "þ": "th",
})


def _akzente_falten(text: str) -> str:
    """Akzente auf den Grundbuchstaben: "Société" -> "Societe" (#1117).

    Der Konzernname traegt den Akzent, die Landesgesellschaft in der
    Anzeige oft nicht - und "societe x" ist kein Teilstring von
    "société x deutschland", der Abgleich verfehlte die Firma. Umlaute sind
    vorher schon ersetzt ("ä" -> "ae"), sonst wuerde daraus ein "a".
    """
    zerlegt = unicodedata.normalize("NFD", text.translate(_SONDERBUCHSTABEN))
    return "".join(z for z in zerlegt if not unicodedata.combining(z))


@lru_cache(maxsize=8192)
def _firma_normalisiert(name: str) -> str:
    n = name.lower().strip()
    # Klammer-Zusaetze entfernen: "Systemhaus Nord Ltd. (Endkunde: ...)" -> "systemhaus nord ltd."
    n = re.sub(r"\([^)]*\)", " ", n)
    # Umlaute
    for uml, repl in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        n = n.replace(uml, repl)
    # Uebrige Akzente und Sonderbuchstaben (#1117)
    n = _akzente_falten(n)
    # Rechtsform-Suffixe iterativ abschneiden (von hinten)
    changed = True
    while changed:
        changed = False
        stripped = n.rstrip(" ,.")
        for suffix in _LEGAL_SUFFIXES:
            if stripped.endswith(" " + suffix) or stripped == suffix:
                stripped = stripped[: -len(suffix)].rstrip(" ,.-&+")
                n = stripped
                changed = True
                break
        else:
            n = stripped
    # Satzzeichen -> Leerzeichen, multiple Spaces kollabieren
    n = re.sub(r"[^\w\s]", " ", n)
    n = re.sub(r"\s+", " ", n).strip()
    return n


#: v1.7.126 (#1076, zweiter Fall): Portale setzen einen Vorspann vor den
#: Titel. "Freelancer Opportunity - Senior Engineering Data Management"
#: gegen denselben Titel ohne Vorspann ergab 0,71 — unter der Schwelle
#: fuer verschiedene URLs (0,85). Verlangt wird ein Trenner MIT
#: Leerzeichen davor, damit "Projekt- und Qualitaetsmanager" bleibt.
_PORTAL_VORSPANN = re.compile(
    r"^\s*(?:freelancer?\s+opportunity|freelance\s+(?:projekt|project|job)"
    r"|job(?:angebot)?|stellenangebot|projekt|project|position|remote\s+job)"
    r"(?:\s+[-–—|]\s+|\s*:\s*)",
    re.IGNORECASE)


def ohne_portal_vorspann(title: Optional[str]) -> str:
    """Titel ohne Vorspann wie "Job:" oder "Freelancer Opportunity -"."""
    return _PORTAL_VORSPANN.sub("", title or "", count=1)


def firmen_kanon(db, profile_id: Optional[str] = None):
    """Die bestaetigten Schreibweisen aus den Firmen-Eintraegen als Nachschlagetabelle (#1080) - oder None.

    Die Namensregeln unten kennen nur, was im Namen steht. Ein frueherer Name
    ("Alt AG" heisst heute "Neu GmbH") oder eine Kurzform steht in keinem
    Namen; das weiss nur der Mensch und hat es in den Firmen-Eintraegen
    bestaetigt. Mit dem Kanon (`kanon=`) zaehlen zwei Namen auch dann als
    dieselbe Firma, wenn dort DIESELBE Firma steht.

    Der Kanon fuegt Treffer hinzu und nimmt nie einen weg (Recall vor
    Praezision, #951); Mutter- und Tochterfirma sind nicht dieselbe Firma.
    None heisst: kein Firmen-Eintrag, keine Datenbank oder nicht lesbar - dann
    wird abgeglichen wie bisher. Einmal je Lauf bauen, nicht je Stelle.
    """
    if db is None:
        return None
    try:
        from .services.firmen_stamm import kanon
        return kanon(db, profile_id)
    except Exception:  # pragma: no cover - ein Fehler hier kostet nie eine Erkennung
        return None


def _gleiche_firma(a: str, b: str, kanon) -> bool:
    """Dieselbe Firma laut Firmen-Eintraegen? (`a`, `b` sind schon normalisiert.)"""
    return bool(kanon is not None and a and b and kanon.gleich(a, b))


def _title_tokens(title: Optional[str]) -> set[str]:
    """Titel in vergleichbare Tokens zerlegen (ohne Stopwords, ohne Gender-Suffixe)."""
    if not title:
        return set()
    t = ohne_portal_vorspann(title).lower()
    # Gender/Genus Suffixe entfernen
    t = re.sub(r"\(?\s*m\s*[/|]\s*w\s*[/|]?\s*d?\s*\)?", " ", t)
    # Alle Nicht-Wort-Zeichen -> Space
    t = re.sub(r"[^\w\s]", " ", t)
    stop = {
        "und", "oder", "der", "die", "das", "im", "in", "fuer", "für",
        "mit", "von", "zur", "zum", "als", "bei", "auf",
        "via", "for", "and", "or", "the", "a", "an",
        "senior", "junior", "lead", "chief", "principal",
        "m", "w", "d",
    }
    tokens = {w for w in t.split() if len(w) >= 2 and w not in stop}
    return tokens


def _title_similarity(t1: str, t2: str) -> tuple[float, set[str]]:
    """Vergleiche zwei Titel, Rueckgabe (similarity in [0..1], shared tokens).

    Gewichtung: wenn mindestens 1 Domain-Keyword (PLM/SAP/...) gemeinsam ist,
    wirkt das doppelt — sonst waeren zwei PLM-Stellen mit sehr unterschiedlichen
    Titeln nie erkannt.
    """
    a = _title_tokens(t1)
    b = _title_tokens(t2)
    if not a or not b:
        return 0.0, set()
    common = a & b
    if not common:
        return 0.0, set()
    # Jaccard mit Domain-Keyword-Bonus
    jaccard = len(common) / len(a | b)
    domain_hits = common & _DOMAIN_KEYWORDS
    if domain_hits:
        jaccard = min(1.0, jaccard + 0.2 * len(domain_hits))
    return jaccard, common


def _parse_iso(ts: Optional[str]) -> Optional[datetime]:
    """Parse ISO-Timestamp und gib IMMER ein tz-aware datetime zurueck (#565).

    Wenn der Timestamp keine Timezone-Info hat (Legacy-Eintraege), nehmen wir
    UTC an — sonst crasht jede spaetere Subtraktion mit `datetime.now(UTC)`.
    """
    if not ts:
        return None
    try:
        from datetime import timezone
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except (ValueError, TypeError):
        return None


def benennt_arbeitgeber(name: Optional[str]) -> bool:
    """False bei Platzhaltern wie "Nicht angegeben" oder "Unbekannt": sie benennen KEINEN Arbeitgeber (#1028).

    Zwei Stellen mit demselben Platzhalter sind nicht "derselbe Arbeitgeber" - bei Projektboersen, die den Auftraggeber
    nicht nennen (jobtic), waere sonst jedes zweite Projekt ein "Duplikat" des ersten.
    """
    if not name or not str(name).strip():
        return False
    try:
        from .services.wiedergaenger import normalize_company
        return bool(normalize_company(str(name)))
    except Exception:  # pragma: no cover - ein Fehler hier kostet nie eine Anlage
        return True


def _firma_schluessel(name: Optional[str]) -> str:
    """Der Vergleichsname einer Firma - leer bei einem Platzhalter ("Nicht angegeben"), damit er nie "dieselbe Firma" ergibt.

    Eine Stelle, die ihren Arbeitgeber nicht nennt, wird nur ueber die Adresse als Dublette erkannt (Regel 1 in
    `find_duplicate_job`): beide Seiten des Vergleichs gehen durch diese eine Funktion.
    """
    return normalize_company_name(name) if benennt_arbeitgeber(name) else ""


def find_duplicate_job(
    firma: str,
    titel: str,
    url: str,
    candidates: Iterable[dict],
    *,
    now: Optional[datetime] = None,
    time_window_hours: int = 72,
    kanon=None,
) -> Optional[dict]:
    """Sucht den staerksten Duplikat-Kandidaten unter ``candidates``.

    Rueckgabe: {"job": <candidate>, "grund": str, "score": float} oder None.

    Regeln (absteigend nach Staerke):
    1. URL exakt gleich (normalisiert)     -> sicher
    2. Normalisierte Firma gleich + (Titel-Sim >= 0.4 ODER Domain-Keyword-Overlap)
    3. Normalisierte Firma gleich + Zeitnaehe < 72h    (Vorsicht-Warnung)

    #1080: mit ``kanon`` (`firmen_kanon(db)`) zaehlen auch zwei Namen als
    dieselbe Firma, die in den Firmen-Eintraegen zusammengehoeren (frueherer
    Name, Kurzform). Ein solcher Treffer traegt ``firma_via: "stammsatz"``;
    die Titel-Regeln bleiben unveraendert.
    """
    if not firma or not titel:
        return None

    # Ein Platzhalter vergleicht nur ueber die Adresse (Regel 1), nie ueber "dieselbe Firma".
    norm_firma = _firma_schluessel(firma)
    url_norm = (url or "").strip().lower().rstrip("/") if url else ""
    # v1.6.9 (#565, #567): tz-aware now — vorher war das naive und crashte
    # gegen aware found_at-Werte aus der DB.
    from datetime import timezone
    now = now or datetime.now(timezone.utc)

    best: Optional[dict] = None
    best_score = 0.0

    for cand in candidates:
        cand_firma = _firma_schluessel(cand.get("company") or cand.get("firma"))
        cand_title = cand.get("title") or cand.get("titel") or ""
        cand_url = (cand.get("url") or "").strip().lower().rstrip("/")

        # 1. URL-Match
        if url_norm and cand_url and url_norm == cand_url:
            return {"job": cand, "grund": "url_match", "score": 1.0}

        # Firma muss normalisiert uebereinstimmen (oder Teilmenge, wenn der
        # kuerzere der Basisname ist — z.B. "systemhaus nord" in "systemhaus nord holding").
        if not norm_firma or not cand_firma:
            continue
        firma_match = (
            norm_firma == cand_firma
            or (len(norm_firma) >= 4 and len(cand_firma) >= 4
                and (norm_firma in cand_firma or cand_firma in norm_firma))
        )
        via_stamm = False
        if not firma_match and _gleiche_firma(norm_firma, cand_firma, kanon):
            firma_match = via_stamm = True
        if not firma_match:
            continue

        # 2. Titel-Aehnlichkeit
        sim, common = _title_similarity(titel, cand_title)

        # 3. Zeitnaehe — NUR Tiebreaker im Ranking, NIE Standalone-Trigger (#670)
        cand_ts = _parse_iso(cand.get("found_at") or cand.get("created_at")
                             or cand.get("applied_at"))
        time_bonus = 0.0
        hours_ago = None
        if cand_ts:
            hours_ago = (now - cand_ts).total_seconds() / 3600
            if 0 <= hours_ago <= time_window_hours:
                time_bonus = 0.3 * (1 - hours_ago / time_window_hours)

        # v1.7.0-beta.87 (#670): Entscheidung allein an der Titel-Aehnlichkeit.
        # Vorher triggerte ein einzelnes geteiltes Domain-Keyword ODER bloße
        # Zeitnaehe (ohne Titel-Overlap) einen harten Block — das machte
        # verschiedene Stellen derselben Firma unsichtbar (PLM Project Manager
        # vs PLM Product Owner). Jetzt: `sim` muss ueber den Schwellwert.
        # Das Domain-Keyword zaehlt nur als Bonus IN `sim` (siehe
        # _title_similarity), Zeitnaehe nur als Ranking-Tiebreaker. Wichtig:
        # der Schwellwert-Vergleich passiert auf `sim` (ohne time_bonus),
        # damit Zeitnaehe einen knappen Nicht-Treffer nicht ueber die Grenze hebt.
        urls_differ = bool(url_norm and cand_url and url_norm != cand_url)
        threshold = _TITLE_DUP_THRESHOLD_DIFF_URL if urls_differ else _TITLE_DUP_THRESHOLD
        if sim < threshold:
            continue

        final_score = sim + time_bonus
        if final_score > best_score:
            grund = (
                "firma_plus_domainkeyword" if (common & _DOMAIN_KEYWORDS)
                else "firma_plus_titel_fuzzy"
            )
            best = {
                "job": cand,
                "grund": grund,
                "score": round(final_score, 2),
                "shared_tokens": sorted(common),
                "hours_ago": round(hours_ago, 1) if hours_ago is not None else None,
                **({"firma_via": "stammsatz"} if via_stamm else {}),
            }
            best_score = final_score

    return best


#: (#1184) Ab dieser Titel-Aehnlichkeit gilt eine aussortierte Stelle auch OHNE gleichen Firmennamen als Verdacht,
#: wenn Ort und Fachbegriffe passen. Streng, weil hier die Firma als Beleg fehlt.
_TITEL_ORT_SCHWELLE = 0.8
#: Mindestens so viele gemeinsame Titelbegriffe: "Projektleiter" allein ist kein Beleg.
_TITEL_ORT_MIN_GEMEINSAM = 2

#: Angaben, die kein Ort sind (#1184).
_KEIN_ORT_TEXT = frozenset({
    "remote", "homeoffice", "home office", "hybrid", "deutschland", "germany", "bundesweit", "deutschlandweit",
    "beliebiger ort", "europa", "europe", "emea", "dach", "eu",
})


def ort_schluessel(ort: Optional[str]) -> str:
    """Die Stadt aus einer Ortsangabe, klein und ohne Zusaetze - oder "", wenn dort kein Ort steht (#1184).

    "Koeln, Nordrhein-Westfalen" und "50667 Köln (Innenstadt)" werden beide zu "koeln"; "Remote" oder
    "Beliebiger Ort, Homeoffice" zu "". Nur die ERSTE Angabe zaehlt.
    """
    t = str(ort or "").lower().strip()
    if not t:
        return ""
    t = re.sub(r"\([^)]*\)", " ", t)
    for uml, repl in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        t = t.replace(uml, repl)
    t = _akzente_falten(t)
    t = re.split(r"[,;/|]|\s[-–—]\s", t)[0]
    t = re.sub(r"[^a-z\s-]", " ", t)
    t = re.sub(r"\s+", " ", t).strip(" -")
    # #1333: "Remote möglich", "Homeoffice optional" - nur Zusatzwoerter, kein Ort.
    from .services.geocoding_service import _ORT_ZUSATZ_WOERTER
    if all(w in _ORT_ZUSATZ_WOERTER or w in ("moeglich", "ortsunabhaengig")
           for w in re.split(r"[\s-]+", t) if w):
        return ""
    return "" if (len(t) < 3 or t in _KEIN_ORT_TEXT) else t


def find_aussortierte_dublette(
    firma: str,
    titel: str,
    ort: str,
    url: str,
    aussortierte: Iterable[dict],
    *,
    kanon=None,
    own_hash: str = "",
) -> Optional[dict]:
    """Eine AUSSORTIERTE Stelle, die dieselbe Vakanz sein kann - als Hinweis beim Anlegen, nie als Sperre (#1184).

    Die Pruefung beim Anlegen (Stufe A und B in `stelle_manuell_anlegen`) vergleicht nur laufende Bewerbungen und
    AKTIVE Stellen, und der Textvergleich (`find_inhalt_repost`) braucht einen Anzeigentext. Eine aussortierte Stelle
    mit gleicher Firma und gleichem Titel blieb deshalb unsichtbar; erst `stelle_einordnen` schaute in die
    Aussortierten. Zwei Wege:

    1. gleiche Firma (dieselben Regeln wie `find_duplicate_job`, mit dem Kanon der Firmen-Eintraege) und aehnlicher
       Titel;
    2. anderer Firmenname (Muttermarke gegen Konzernunternehmen, wie Google sie fuehrt): nahezu gleicher Titel UND
       derselbe Ort. Ohne Ort gibt es hier keinen Treffer.

    Rueckgabe wie `find_duplicate_job` (`job`, `grund`, `score`, ...), mit `grund = "titel_plus_ort"` fuer Weg 2.
    """
    if not titel:
        return None
    kandidaten = [c for c in aussortierte
                  if not (own_hash and str(c.get("hash") or "").endswith(own_hash))]
    if not kandidaten:
        return None
    # Eine Suchadresse benennt keine Anzeige: zwei verschiedene Treffer einer Suche haetten dieselbe.
    vergleichs_url = str(url) if url and _stellen_url(str(url)) else ""
    treffer = find_duplicate_job(firma, titel, vergleichs_url, kandidaten, kanon=kanon)
    if treffer:
        return treffer
    mein_ort = ort_schluessel(ort)
    if not mein_ort:
        return None
    bester: Optional[dict] = None
    for cand in kandidaten:
        if ort_schluessel(cand.get("location")) != mein_ort:
            continue
        sim, common = _title_similarity(titel, cand.get("title") or cand.get("titel") or "")
        if sim < _TITEL_ORT_SCHWELLE or len(common) < _TITEL_ORT_MIN_GEMEINSAM:
            continue
        if bester is None or sim > bester["score"]:
            bester = {"job": cand, "grund": "titel_plus_ort", "score": round(sim, 2),
                      "shared_tokens": sorted(common)}
    return bester


@lru_cache(maxsize=8192)
def _stellen_url(url: str) -> str:
    """Die Anzeigen-URL als Vergleichsschluessel - leer, wenn sie keine
    einzelne Anzeige benennt (#1117).

    Dieselbe Bereinigung wie beim Aussortieren (`url_schluessel`: ohne
    Tracking-Parameter, klein, ohne Endstrich). Eine Suchergebnisseite
    benennt keine Anzeige - zwei verschiedene Stellen koennen dieselbe
    haben -, deshalb zaehlt sie nicht als Beleg.
    """
    from .services.stellen_dublette import url_schluessel
    schluessel = url_schluessel(url)
    if not schluessel:
        return ""
    try:
        from .job_scraper import is_search_result_url
        if is_search_result_url(url):
            return ""
    except Exception:  # pragma: no cover - ohne Scraper bleibt der Vergleich gueltig
        pass
    return schluessel


def _url_treffer(url, kandidaten) -> Optional[dict]:
    """Eine Bewerbung auf DIESELBE Anzeige, erkannt an der URL (#1117).

    Rueckgabe in der Form von `find_duplicate_job`, damit die Weiterver-
    arbeitung nur einen Weg kennt.
    """
    schluessel = _stellen_url(str(url or ""))
    if not schluessel:
        return None
    from .services.bewerbung_status import laeuft
    gleiche = [a for a in kandidaten
               if _stellen_url(str(a.get("url") or "")) == schluessel]
    if not gleiche:
        return None
    # Bei mehreren zaehlt die laufende, dann die juengste: sie sagt, was jetzt gilt.
    bester = max(gleiche, key=lambda a: (
        laeuft(a.get("status")),
        a.get("applied_at") or a.get("created_at") or ""))
    return {"job": bester, "grund": "url_match", "score": 1.0}


def bewerbungen_ohne_eigene(job: dict, applications) -> list:
    """Die Bewerbungen, die als "schon beworben" in Frage kommen.

    Ohne die Bewerbung, die an DIESER Stelle haengt (das ist "Bereits
    beworben", keine Wiederholung) und ohne Entwuerfe (`in_vorbereitung`):
    darauf wurde noch nicht beworben.
    """
    eigener = job.get("hash") or ""
    return [
        a for a in applications
        if not (eigener and (a.get("job_hash") or "") == eigener)
        and (a.get("status") or "") != "in_vorbereitung"
    ]


def _repost_texte(*, laeuft: bool, sicher: bool, datum: str, status: str,
                  titel: str, grund, grund_dokumentiert: bool) -> tuple:
    """(kurz, warnung) - der Wortlaut folgt dem Stand der Bewerbung (#1126).

    Eine LAUFENDE Bewerbung ist keine "zweite Chance": dort hilft nur der
    Satz, nicht noch einmal zu bewerben. Der Wortlaut fuer abgeschlossene
    Bewerbungen bleibt wie seit #782/#1083 - samt Absagegrund, nur Datum
    und Status stehen jetzt lesbar da statt als Rohwert.
    """
    from .services.anzeigenamen import datum_text, status_text
    am = f" am {datum_text(datum)}" if datum else ""
    vom = f" vom {datum_text(datum)}" if datum else ""
    stand = status_text(status)
    if laeuft:
        if sicher:
            kurz = f"Schon beworben{am} — die Bewerbung läuft noch"
            warnung = (
                f"Du hast dich auf diese Anzeige bereits{am} beworben "
                f"— die Bewerbung läuft noch (Stand: {stand}). "
                "Nicht noch einmal bewerben.")
        else:
            kurz = f"Schon beworben? Bewerbung{vom} — läuft noch"
            warnung = (
                "Das sieht nach der Stelle aus, auf die du dich"
                f"{am} beworben hast („{titel}“) — die "
                f"Bewerbung läuft noch (Stand: {stand}). Falls es "
                "dieselbe Stelle ist: nicht noch einmal bewerben.")
        return kurz, warnung

    kurz = (f"Schon beworben{am} — {stand}" if sicher else
            f"Schon beworben? Bewerbung{vom} — {stand}")
    kopf = ("Dieselbe Anzeige (gleiche URL): " if sicher
            else "Repost-Verdacht: ")
    # Datum und Status lesbar (G65, #1087 D2): in der Karte steht "12.05.2026
    # - Abgelehnt", und derselbe Kasten darf darunter nicht "2026-05-12" und
    # "abgelehnt" sagen.
    warnung = (
        f"{kopf}Auf diese Stelle wurde{am} bereits "
        f"beworben (Status: {stand}). "
        + (f"Dokumentierter Grund: „{grund['text']}“"
           + (f" (aus {grund.get('dateiname')})"
              if grund.get("quelle") == "dokument" else "") + "."
           if grund else
           "Ablehnungsgrund dokumentiert: ja."
           if grund_dokumentiert else
           "Ablehnungsgrund dokumentiert: NEIN — ob die alte Hürde "
           "noch steht, ist unbekannt.")
        + " Keine automatische Aussortierung — ein Repost kann eine "
        "echte zweite Chance sein."
    )
    return kurz, warnung


def find_repost_of_application(job: dict, applications,
                               db=None, kanon=None) -> Optional[dict]:
    """Repost-Erkennung (#782/C30, v1.7.10): entspricht eine (neu gefundene)
    Stelle einer Bewerbung, die es schon gab?

    Firma + Titel-Aehnlichkeit tragen bewusst OHNE URL-Vergleich: Reposts
    haben praktisch immer eine neue Portal-URL, und die "unterschiedliche
    URLs = verschiedene Stellen"-Regel aus #670 wuerde genau den Repost-Fall
    wegfiltern.

    v1.7.143 (#1117): eine IDENTISCHE URL ist der staerkste denkbare Beleg
    fuer dieselbe Anzeige - und wurde hier nie angesehen. Sie zaehlt jetzt
    ZUSAETZLICH, als hinreichender Treffer (`match_grund` "url_match"),
    nie als notwendige Bedingung: ein Repost mit neuer URL wird weiter
    ueber Firma und Titel erkannt.

    Liefert eine WARNUNG, keine Entscheidung - ein Repost nach Monaten kann
    eine echte zweite Chance sein (neue Ansprechpartner, geaenderte
    Anforderungen, besserer CV). Nichts wird automatisch aussortiert.

    v1.7.127 (#1083): mit `db` nennt die Warnung den dokumentierten
    Grund im Wortlaut - aus der Bewerbung oder aus der verknuepften
    Absagemail. "Ablehnungsgrund dokumentiert: ja" allein hat im
    Praxisfall dazu gefuehrt, dass die Neuausschreibung als zweite
    Chance galt, obwohl der Grund dagegen sprach.

    v1.7.143 (#1126): der Wortlaut folgt dem Stand. Bei einer LAUFENDEN
    Bewerbung steht dort "nicht noch einmal bewerben" statt einer Frage
    nach dem Absagegrund, den es nicht gibt (`laeuft`, `kurz`). Die
    Antwort traegt auch die volle Bewerbungs-ID (`bewerbung_id_voll`) -
    das Dashboard springt damit zur Bewerbung.

    #1080: ``kanon`` (`firmen_kanon(db)`) macht aus einem frueheren Namen
    oder einer Kurzform dieselbe Firma; ohne ``kanon`` wird er aus ``db``
    gebaut. Wer viele Stellen nacheinander fragt, baut ihn einmal und
    gibt ihn mit. Das Ergebnis traegt dann ``firma_via: "stammsatz"``.
    """
    kandidaten = bewerbungen_ohne_eigene(job, applications)
    if not kandidaten:
        return None
    if kanon is None and db is not None:
        kanon = firmen_kanon(db)
    hit = _url_treffer(job.get("url"), kandidaten)
    if not hit:
        hit = find_duplicate_job(
            job.get("company") or "", job.get("title") or "", "", kandidaten,
            kanon=kanon)
    if not hit:
        return None
    app = hit["job"]
    from .services.bewerbung_status import laeuft as _laeuft
    laeuft = _laeuft(app.get("status"))
    sicher = hit.get("grund") == "url_match"
    # Der Grund wird auch bei "laufend" nachgeschlagen: steht bei einer
    # Bewerbung im Stand "beworben" schon eine Absage im Bestand, ist das
    # ein Befund (Stand hinkt hinterher) - er gehoert in `repost_details`,
    # nicht unter den Tisch. Der Satz folgt trotzdem dem Stand.
    grund_dokumentiert = bool((app.get("rejection_reason") or "").strip())
    grund = None
    if db is not None:
        try:
            from .services import dokument_text
            grund = dokument_text.ablehnungsgrund(db, app.get("id") or "")
        except Exception:  # pragma: no cover - nie eine Liste stoppen
            grund = None
    if grund:
        grund_dokumentiert = True
    datum = (app.get("applied_at") or app.get("created_at") or "")[:10]
    kurz, warnung = _repost_texte(
        laeuft=laeuft, sicher=sicher, datum=datum,
        status=app.get("status") or "", titel=app.get("title") or "",
        grund=grund, grund_dokumentiert=grund_dokumentiert)
    via_stamm = hit.get("firma_via") == "stammsatz"
    if via_stamm:
        # Der Leser sieht zwei verschiedene Namen und fragt sich, warum die
        # Stelle trotzdem als bekannt gilt - der Satz sagt es.
        warnung += (f" Laut deinen Firmen-Einträgen sind „{app.get('company') or ''}“ "
                    f"und „{job.get('company') or ''}“ dieselbe Firma.")
    return {
        "art": "wiederholung",
        "bewerbung_id": (app.get("id") or "")[:8],
        "bewerbung_id_voll": app.get("id") or "",
        "beworben_am": datum,
        "status": app.get("status") or "",
        "laeuft": laeuft,
        "sicher": sicher,
        "titel_damals": app.get("title") or "",
        "firma_damals": app.get("company") or "",
        "ablehnungsgrund_dokumentiert": grund_dokumentiert,
        **({"ablehnungsgrund": grund} if grund else {}),
        "match_grund": hit.get("grund", ""),
        **({"firma_via": "stammsatz"} if via_stamm else {}),
        "kurz": kurz,
        "warnung": warnung,
    }


# ---------------------------------------------------------------------------
# v1.7.126 (#1076): zwei Wege, auf denen dieselbe Vakanz unerkannt blieb.
#
# 1. Ein Repost unter NEUEM Titel. Stufe B vergleicht nur Titel und URL,
#    und ein umbenannter Repost hat von beidem nichts mehr gemeinsam —
#    nur den Anzeigentext.
# 2. Eine Bewerbung ueber einen Vermittler. Ihre Firma ist der Vermittler;
#    der Endkunde steht im Klammerzusatz oder in den Notizen. Stufe A
#    vergleicht nur die Firma und sieht ihn nie.
#
# Beides wird GEMELDET, nicht geblockt: die Nutzervorgabe lautet Recall vor
# Praezision, und eine falsch verschmolzene Stelle ist schlimmer als ein
# Hinweis zu viel (#951).
# ---------------------------------------------------------------------------

#: Ab dieser Jaccard-Aehnlichkeit gilt ein Anzeigentext als derselbe.
#: Gemessen am 23.09.2026 ueber 2.098 Paare derselben Firma mit
#: verschiedenem Titel: 29 liegen darueber, die Spitzen sind echte
#: Umbenennungen mit identischem Text.
REPOST_SCHWELLE = 0.5
#: Ohne genug eigenen Text ist ein Vergleich keiner.
REPOST_MIN_SHINGLES = 60


def _shingles(text: Optional[str], n: int = 4) -> set:
    woerter = re.findall(r"[a-zäöüß0-9]+", (text or "").lower())
    return {tuple(woerter[i:i + n]) for i in range(len(woerter) - n + 1)}


def find_inhalt_repost(firma: str, titel: str, beschreibung: str,
                       candidates: Iterable[dict],
                       own_hash: str = "", kanon=None) -> Optional[dict]:
    """Dieselbe Vakanz derselben Firma unter anderem Titel (#1076).

    Firmen-Textbausteine ("Wir sind ...", Benefits) stehen in vielen
    Anzeigen einer Firma und machten verschiedene Rollen gleich — gemessen
    bis zu 100 % Ueberdeckung zwischen "Teamleiter Automatisierung" und
    "PLM Solution Architekt". Verglichen wird deshalb nur, was KEINE dritte
    Anzeige derselben Firma ebenfalls enthaelt.

    #1080: mit ``kanon`` gehoert auch eine Anzeige unter einem frueheren
    Namen oder einer Kurzform der Firma zu den Kandidaten. Die Kandidaten
    muss der Aufrufer dafuer auch unter diesen Namen holen
    (`kanon.formen_von`).
    """
    norm = normalize_company_name(firma)
    if not norm or (len(norm) < 4 and not _gleiche_firma(norm, norm, kanon)):
        return None
    neu = _shingles(beschreibung)
    if len(neu) < REPOST_MIN_SHINGLES:
        return None
    gleiche_firma = []
    for c in candidates:
        if own_hash and (c.get("hash") or "").endswith(own_hash):
            continue
        cf = normalize_company_name(c.get("company"))
        if cf and (cf == norm or (len(cf) >= 4 and (cf in norm or norm in cf))
                   or _gleiche_firma(norm, cf, kanon)):
            gleiche_firma.append((c, _shingles(c.get("description"))))
    best = None
    for i, (cand, sc) in enumerate(gleiche_firma):
        # Gleicher Titel ist Stufe B, nicht dieser Fall.
        sim, _ = _title_similarity(titel, cand.get("title") or "")
        if sim >= _TITLE_DUP_THRESHOLD_DIFF_URL:
            continue
        dritte = set()
        for j, (_c, s) in enumerate(gleiche_firma):
            if j != i:
                dritte |= s
        a, b = neu - dritte, sc - dritte
        if len(a) < REPOST_MIN_SHINGLES or len(b) < REPOST_MIN_SHINGLES:
            continue
        jac = len(a & b) / len(a | b)
        if jac >= REPOST_SCHWELLE and (best is None or jac > best["aehnlichkeit"]):
            best = {"job": cand, "aehnlichkeit": round(jac, 2)}
    return best


# ---------------------------------------------------------------------------
# #1444: dasselbe PROJEKT ueber mehrere Vermittler.
#
# `find_inhalt_repost` vergleicht nur innerhalb derselben Firma, und die
# 4-Wort-Folgen (`_shingles`) tragen nicht ueber Umformulierungen: an drei
# Kopien eines Projekts aus dem Issue gemessen nur 0,27 bis 0,33. Was jeder
# Vermittler stehen laesst, sind die seltenen Fachwoerter, die Reihenfolge der
# Aufgaben und die Eckdaten. Deshalb hier die WORTMENGE (Woerter ab fuenf
# Zeichen, ohne allgemeine Anzeigenwoerter und ohne die Textbausteine der
# jeweiligen Firma) und die Eckdaten (Datum, Stundenvolumen) als eigenes Signal.
#
# Ergebnis ist immer ein VERDACHT: nie zusammenfuehren, nie aussortieren - der
# Mensch entscheidet (PBP raet nicht, #951).
# ---------------------------------------------------------------------------

#: Ab dieser Jaccard-Aehnlichkeit der Projektwoerter: Verdacht "gleiches Projekt".
#: Begruendet mit den synthetischen Texten in tests/projekt_texte_1444.py
#: (Messung 08.12.2026, ohne Datenbank, nie am echten Bestand; nur Paare
#: VERSCHIEDENER Firmen): vier umformulierte Kopien eines Projekts liegen
#: untereinander bei 0,24 bis 0,36 (ohne Abzug der Firmen-Textbausteine) bzw.
#: 0,36 bis 0,53 (mit Abzug); andere Rollen im selben Fachgebiet und andere
#: Projekte derselben Vermittler hoechstens bei 0,074. Das Issue mass an
#: laengeren echten Texten 0,69 bis 0,79 gegen 0,07 bis 0,08. Die Schwelle steht
#: in der Luecke, nah an der unteren Kopie: ein Hinweis zu viel ist billiger als
#: eine Doppelbewerbung beim Endkunden - und er sortiert nichts aus.
PROJEKT_SCHWELLE = 0.2
#: Mit mindestens zwei gleichen Eckdaten (Start, Ende, Stundenvolumen) genuegt weniger.
PROJEKT_SCHWELLE_ECKDATEN = 0.15
PROJEKT_MIN_ECKDATEN = 2
#: Ohne genug eigene Woerter ist ein Vergleich keiner.
PROJEKT_MIN_WOERTER = 12

#: Woerter, die in fast jeder Anzeige stehen und nichts ueber das Projekt sagen.
_PROJEKT_ALLGEMEIN = frozenset("""
aufgaben anforderungen profil profils erfahrung erfahrungen kenntnisse kenntnissen
deutsch englisch sprache sprachen projekt projekte projekts projektes unternehmen
kunde kunden kunden unser unsere unseren unserem unserer ihren ihrem ihrer deine
deinen deinem deiner sowie gerne bieten suchen freuen bewerben bewerbung unterlagen
laufzeit start beginn remote prozent monate monaten wochen stunden sicher sicheres
gutes sehre erforderlich vorteil moeglich gemeinsam mitbringst machst arbeiten
arbeit position stelle rolle option verlaengerung uebernahme bereich bereichen
umfeld spannende spannenden langjaehrige mehrjaehrige fliessend kontakt telefon
zusammenarbeit selbststaendig freelancer freiberufler interessiert verfuegbarkeit
stundensatz einsatz einsatzort vorort taetigkeit taetigkeiten weitere weiteren
""".split())

_UMLAUT_FALTEN = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


@lru_cache(maxsize=4096)
def projekt_woerter(text: Optional[str]) -> frozenset:
    """Die Wortmenge eines Anzeigentexts: Woerter ab fuenf Zeichen, ohne allgemeine (#1444)."""
    t = _akzente_falten((text or "").lower().translate(_UMLAUT_FALTEN))
    return frozenset(w for w in re.findall(r"[a-z0-9]{5,}", t)
                     if w not in _PROJEKT_ALLGEMEIN and not w.isdigit())


_DATUM = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{2}|\d{4})\b")
_STUNDEN = re.compile(r"\b(\d{1,3}(?:[.\s]\d{3})+|\d{2,5})\s*(?:stunden|std\.?|h)\b", re.IGNORECASE)


@lru_cache(maxsize=4096)
def projekt_eckdaten(text: Optional[str]) -> frozenset:
    """Datumsangaben und Stundenvolumen eines Anzeigentexts (#1444)."""
    t = text or ""
    daten = set()
    for tag, monat, jahr in _DATUM.findall(t):
        jahr = jahr if len(jahr) == 4 else "20" + jahr
        daten.add(f"d:{int(tag):02d}.{int(monat):02d}.{jahr}")
    for zahl in _STUNDEN.findall(t):
        daten.add("h:" + re.sub(r"\D", "", zahl))
    return frozenset(daten)


def projekt_vorbereiten(kandidaten: Iterable[dict], *, text_feld=None) -> dict:
    """Die Kandidaten fuer `find_projekt_wiedergaenger`, einmal je Liste vorbereitet (#1444).

    Je Kandidat die Wortmenge ohne Textbausteine seiner Firma und die
    Eckdaten; dazu je Firma, wie oft ein Wort vorkommt. Wer viele Stellen
    gegen dieselben Bewerbungen prueft, baut das einmal (gemessen: sonst
    kostet der Neubau je Stelle den Grossteil der Zeit).
    """
    from collections import Counter

    lesen = text_feld or (lambda c: c.get("description") or c.get("description_snapshot") or "")
    roh = []
    je_firma: dict = {}
    for c in kandidaten:
        text = lesen(c)
        if not text:
            continue
        f = normalize_company_name(c.get("company")) or ""
        w = projekt_woerter(text)
        if f:
            je_firma.setdefault(f, Counter()).update(w)
        roh.append((c, f, w, text))
    liste = []
    for c, f, w, text in roh:
        zaehler = je_firma.get(f)
        b = frozenset(x for x in w if zaehler[x] == 1) if zaehler else w
        if len(b) < PROJEKT_MIN_WOERTER:
            b = w
        if len(b) < PROJEKT_MIN_WOERTER:
            continue
        liste.append((c, f, b, projekt_eckdaten(text)))
    return {"liste": liste, "je_firma": je_firma,
            "ids": frozenset(id(c) for c, *_ in roh)}


def find_projekt_wiedergaenger(firma: str, beschreibung: str, kandidaten: Iterable[dict],
                               *, own_hash: str = "", text_feld=None,
                               vorbereitet: Optional[dict] = None, alle: bool = False):
    """Dasselbe Projekt, auch ueber eine ANDERE Firma (Vermittler) ausgeschrieben (#1444).

    Args:
        firma: die Firma der neuen Stelle (meist der Vermittler).
        beschreibung: ihr Anzeigentext.
        kandidaten: Stellen oder Bewerbungen mit `company` und einem Text.
        own_hash: die eigene Kennung - sie ist kein Kandidat.
        text_feld: Funktion kandidat -> Text; Vorgabe `description`, sonst
            `description_snapshot` (Bewerbungen).
        vorbereitet: das Ergebnis von projekt_vorbereiten, wenn viele Stellen
            gegen dieselben Kandidaten geprueft werden; dann zaehlt nur er.

    Returns:
        ``{"kandidat", "aehnlichkeit", "eckdaten": [..]}`` des besten Treffers
        oder None. Immer ein Verdacht, nie eine Entscheidung. Mit ``alle=True``
        die Liste ALLER Treffer ueber der Schwelle, beste zuerst (die Gruppe
        derselben Projekte zwischen Stellen, #1444 Wunsch 3) - dieselbe Regel,
        kein zweiter Vergleich.

    Verglichen wird nur mit Kandidaten ANDERER Firmen - dieselbe Firma ist
    `find_inhalt_repost`. Textbausteine (Woerter, die auch in einem anderen
    Text derselben Firma stehen) zaehlen nicht; sie machten sonst zwei Projekte
    eines Vermittlers gleich.
    """
    neu = projekt_woerter(beschreibung)
    if len(neu) < PROJEKT_MIN_WOERTER:
        return [] if alle else None
    eigene_kennung = str(own_hash or "").split(":")[-1]
    if vorbereitet is None:
        vorbereitet = projekt_vorbereiten(
            [c for c in kandidaten
             if not (eigene_kennung and str(c.get("hash") or "").split(":")[-1] == eigene_kennung)],
            text_feld=text_feld)
    liste, je_firma = vorbereitet["liste"], vorbereitet["je_firma"]
    if not liste:
        return [] if alle else None
    eigene_firma = normalize_company_name(firma) or ""
    # Die eigenen Textbausteine: was in einem Text derselben Firma im Bestand steht.
    a = neu - set(je_firma.get(eigene_firma, ())) if eigene_firma else neu
    if len(a) < PROJEKT_MIN_WOERTER:
        a = neu  # ohne genug Eigenes bleibt der volle Text, lieber ein Hinweis zu viel
    eck_neu = projekt_eckdaten(beschreibung)
    if alle:
        treffer = []
    best = None
    # Gemessen (#1444 Wunsch 3, 3000 Stellen, 50 je Seite): die Mengen-Operationen je Paar kosteten 3,7 s.
    # Ein Wort-Index zaehlt die gemeinsamen Woerter nur fuer Kandidaten, die ueberhaupt eines teilen;
    # die Aehnlichkeit ist dieselbe (|A n B| / |A u B|), Kandidaten ohne gemeinsames Wort liegen bei 0.
    wort_index = vorbereitet.get("wort_index")
    if wort_index is None:
        wort_index = {}
        for i, (_c, _f, b, _e) in enumerate(liste):
            for w in b:
                wort_index.setdefault(w, []).append(i)
        vorbereitet["wort_index"] = wort_index
    gemeinsam: dict = {}
    for w in a:
        for i in wort_index.get(w, ()):
            gemeinsam[i] = gemeinsam.get(i, 0) + 1
    for i in sorted(gemeinsam):  # Reihenfolge der Liste: bei Gleichstand gewinnt wie bisher der erste
        cand, f, b, eck = liste[i]
        if f and f == eigene_firma:
            continue
        # Die Stelle selbst ist nie ihr eigener Treffer - auch nicht in einer vorbereiteten Liste (#1444 Wunsch 3).
        if eigene_kennung and str(cand.get("hash") or "").split(":")[-1] == eigene_kennung:
            continue
        schnitt = gemeinsam[i]
        jac = schnitt / (len(a) + len(b) - schnitt)
        gleich = sorted(eck_neu & eck)
        schwelle = (PROJEKT_SCHWELLE_ECKDATEN if len(gleich) >= PROJEKT_MIN_ECKDATEN
                    else PROJEKT_SCHWELLE)
        if jac < schwelle:
            continue
        eintrag = {"kandidat": cand, "aehnlichkeit": round(jac, 2), "eckdaten": gleich}
        if alle:
            treffer.append(eintrag)
        elif best is None or jac > best["aehnlichkeit"]:
            best = eintrag
    if alle:
        return sorted(treffer, key=lambda t: -t["aehnlichkeit"])
    return best


def _wortgrenze(name: str, text: str) -> bool:
    return bool(re.search(r"(?<![a-z0-9])" + re.escape(name) + r"(?![a-z0-9])",
                          text))


def find_vermittler_bewerbung(firma: str, applications,
                              kanon=None) -> Optional[dict]:
    """Laufende Bewerbung ueber einen Vermittler beim selben Endkunden (#1076).

    Ein eingetragenes `endkunde`-Feld ist massgeblich (#1198). Nur wenn es leer ist,
    werden Firmenangaben und Notizen als unsichere Hinweise durchsucht; ein
    Freitexttreffer belegt nicht, dass die genannte Firma Endkunde ist. Der
    Endkunde steht sonst im Klammerzusatz der Firma ("Vermittler X (Endkunde: Y)")
    oder in den Notizen. Wortgrenzen verhindern, dass ein kurzer Name in jedem
    laengeren Wort steckt (#970).

    #1080: mit ``kanon`` wird auch nach den bestaetigten anderen
    Schreibweisen der Firma gesucht ("IBM" im Klammerzusatz, die Stelle
    kommt unter dem langen Namen). Eine bestaetigte Schreibweise darf drei
    Zeichen kurz sein: der Mensch hat sie als diese Firma festgehalten, und
    die Wortgrenze schuetzt vor Zufallstreffern.
    """
    norm = normalize_company_name(firma)
    namen = [norm] if norm and len(norm) >= 4 else []
    if kanon is not None and norm:
        namen += [f for f in kanon.formen_von(norm) if len(f) >= 3 and f not in namen]
    if not namen:
        return None
    for app in applications:
        app_firma = normalize_company_name(app.get("company"))
        if app_firma == norm or _gleiche_firma(app_firma, norm, kanon):
            continue  # das ist Stufe A
        # #1198: ein ausgefuelltes Feld ist die ausdrueckliche Angabe des Menschen;
        # eine aeltere Notiz darf es nicht mit einem anderen moeglichen Endkunden
        # ueberstimmen. Nur ohne Eintrag zaehlen Firmenangaben und Notizen.
        endkunde = str(app.get("endkunde") or "").strip()
        roh = endkunde or " ".join(str(app.get(k) or "")
                                   for k in ("company", "notes"))
        for uml, repl in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
            roh = roh.lower().replace(uml, repl)
        # #1117: derselbe Schnitt wie in `normalize_company_name` - der Name
        # ist gefaltet, der Text muss es auch sein, sonst findet "societe"
        # kein "société".
        roh = _akzente_falten(roh)
        roh = re.sub(r"[^\w\s]", " ", roh)
        text = re.sub(r"\s+", " ", roh)
        if any(_wortgrenze(n, text) for n in namen):
            return app
    return None
