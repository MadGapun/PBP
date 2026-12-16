"""Email parsing and processing service for Bewerbungs-Assistent.

Handles .msg and .eml file parsing, meeting extraction, status detection,
and auto-matching of emails to existing applications.
"""

import email
import email.utils
import email.header
import hashlib
import logging
import os
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

logger = logging.getLogger("bewerbungs_assistent.email_service")

# ---------------------------------------------------------------------------
# Meeting link patterns
# ---------------------------------------------------------------------------
TEAMS_PATTERN = re.compile(r'https://teams\.microsoft\.com/l/meetup-join/[^\s<>"\')\]]+', re.I)
ZOOM_PATTERN = re.compile(r'https://[a-z0-9]*\.?zoom\.us/[jw]/[^\s<>"\')\]]+', re.I)
MEET_PATTERN = re.compile(r'https://meet\.google\.com/[a-z\-]+', re.I)
WEBEX_PATTERN = re.compile(r'https://[a-z0-9]*\.?webex\.com/[^\s<>"\')\]]+', re.I)

MEETING_LINK_PATTERNS = [
    (TEAMS_PATTERN, "teams"),
    (ZOOM_PATTERN, "zoom"),
    (MEET_PATTERN, "google_meet"),
    (WEBEX_PATTERN, "webex"),
]

# ---------------------------------------------------------------------------
# Status detection patterns (German + English)
# ---------------------------------------------------------------------------
STATUS_PATTERNS = {
    "eingangsbestaetigung": [
        "vielen dank für ihre bewerbung",
        "vielen dank für ihre bewerbung",
        "bewerbung erhalten",
        "eingangsbestätigung",
        "eingangsbestaetigung",
        "bestätigen den eingang",
        "bestaetigen den eingang",
        "thank you for your application",
        "application has been received",
        "wir haben ihre bewerbung erhalten",
        "ihre bewerbung ist bei uns eingegangen",
        # #362: Du-Anrede Varianten (z.B. Lumesse-TalentLink-Systeme)
        "vielen dank für deine bewerbung",
        "herzlichen dank für deine bewerbung",
        "deine bewerbung ist bei uns eingegangen",
        "wir haben deine bewerbung erhalten",
        "deine bewerbung erhalten",
        "danke für deine bewerbung",
    ],
    "interview": [
        "einladen",
        "vorstellungsgespräch",
        "vorstellungsgespraech",
        "interview",
        "kennenlernen",
        "persönlich vorstellen",
        "persoenlich vorstellen",
        "telefonisch besprechen",
        "möchten sie gerne",
        "moechten sie gerne",
        "würden uns freuen sie",
        "wuerden uns freuen sie",
        "terminvorschlag",
        "gesprächstermin",
        "gespraechstermin",
        "invite you to",
        "schedule a call",
        "phone screen",
        # #362: Du-Anrede
        "möchten dich gerne",
        "moechten dich gerne",
        "würden uns freuen dich",
        "wuerden uns freuen dich",
        "dich kennenlernen",
        "laden dich ein",
    ],
    "abgelehnt": [
        "leider absagen",
        "leider mitteilen",
        "nicht weiter berücksichtigen",
        "nicht weiter beruecksichtigen",
        "anderen kandidaten",
        "absage",
        "leider müssen wir",
        "leider muessen wir",
        "unfortunately",
        "regret to inform",
        "not proceed",
        "position has been filled",
        "stelle wurde besetzt",
        "nicht mehr vakant",
        # #362: Du-Anrede
        "deine bewerbung leider",
        "dir leider absagen",
        "dir leider mitteilen",
        "dich leider nicht",
    ],
    "angebot": [
        "vertragsentwurf",
        "vertragsangebot",
        "konditionen",
        "freuen uns ihnen anbieten",
        "offer letter",
        "pleased to offer",
        "gehaltsvorschlag",
        "vertragsunterlagen",
        "rahmenvertrag",
        # #362: Du-Anrede
        "freuen uns dir anbieten",
        "dein vertragsangebot",
    ],
}

# ---------------------------------------------------------------------------
# German date patterns for meeting extraction from body text
# ---------------------------------------------------------------------------
# "am 15.03.2026 um 14:00"
DATE_TIME_DE = re.compile(
    r'(?:am\s+)?(\d{1,2})\.(\d{1,2})\.(\d{4})\s+(?:um\s+)?(\d{1,2})[:\.](\d{2})\s*(?:uhr)?',
    re.I,
)
# "Montag, 15. März 2026, 14:00 Uhr"
DATE_LONG_DE = re.compile(
    r'(?:montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag)[,\s]+(\d{1,2})\.\s*'
    r'(januar|februar|märz|maerz|april|mai|juni|juli|august|september|oktober|november|dezember)\s+'
    r'(\d{4})[,\s]+(\d{1,2})[:\.](\d{2})',
    re.I,
)
# "15.03.2026" (date only, no time)
DATE_ONLY_DE = re.compile(r'(\d{1,2})\.(\d{1,2})\.(\d{4})')

MONTH_DE = {
    "januar": 1, "februar": 2, "märz": 3, "maerz": 3, "april": 4,
    "mai": 5, "juni": 6, "juli": 7, "august": 8, "september": 9,
    "oktober": 10, "november": 11, "dezember": 12,
    # #1494: abgekuerzte Monate ("17. Dez. 2026")
    "jan": 1, "feb": 2, "mär": 3, "mrz": 3, "apr": 4, "jun": 6, "jul": 7,
    "aug": 8, "sep": 9, "sept": 9, "okt": 10, "nov": 11, "dez": 12,
}

# #1494: EIN Muster fuer das Datum, EIN Muster fuer die Uhrzeit dahinter.
# DATE_TIME_DE und DATE_LONG_DE (oben, fuer Altverwender stehen gelassen)
# erlaubten zwischen Datum und Uhrzeit nur Leerraum, verlangten ein
# vierstelliges Jahr und Minuten und kannten kein "den/dem" — 12 von 16
# ueblichen Schreibweisen fielen durch. Wochentag, "den", "dem" stehen
# VOR dem Datum und sind fuer den Fund gleichgueltig; gesucht wird das
# Datum selbst und dann die Uhrzeit direkt dahinter.
_MONATSNAMEN = "|".join(sorted(MONTH_DE, key=len, reverse=True))
TERMIN_DATUM = re.compile(
    r"(?<![\d.])(?:"
    r"(?P<tag>\d{1,2})\.(?P<monat>\d{1,2})\.(?P<jahr>\d{4}|\d{2})(?!\d)"
    r"|(?P<tag2>\d{1,2})\.\s*(?P<monatsname>" + _MONATSNAMEN + r")\.?"
    r"(?![a-zäöüß])\s+(?P<jahr2>\d{4})(?!\d))",
    re.I,
)
# Zwischen Datum und Uhrzeit: Komma, "um", "von", "ab" und auch ein
# Zeilenwechsel mit "Uhrzeit:" ("Datum: 17.12.2026" / "Uhrzeit: 14:00").
# Minuten duerfen fehlen, wenn "Uhr" folgt ("um 14 Uhr"). "(?!\.\d)"
# haelt ein zweites Datum ab ("17.12.2026 bis 18.12.2026" ist kein 18:12).
TERMIN_ZEIT = re.compile(
    r"[ \t]*,?[ \t]*(?:\r?\n[ \t]*)?"
    r"(?:(?:uhrzeit|zeit|beginn)[ \t]*:[ \t]*)?"
    r"(?:(?:um|von|ab)[ \t]+)?"
    r"(?P<h>\d{1,2})(?:[:.](?P<m>\d{2}))?(?!\d|\.\d)[ \t]*(?P<uhr>uhr\b)?"
    r"(?:[ \t]*(?:bis|-|–)[ \t]*"
    r"(?P<eh>\d{1,2})(?:[:.](?P<em>\d{2}))?(?!\d|\.\d)[ \t]*(?P<euhr>uhr\b)?)?",
    re.I,
)


def _bytes_dekodieren(daten: bytes, charset) -> str:
    """Bytes einer Kopfzeile lesen (#1412 D3). Unkodierte Umlaute meldet
    die Standardbibliothek als `unknown-8bit`, ein kaputtes Wort mit einem
    Namen, den Python nicht kennt: beides kostete bisher den ganzen Import.
    Ersatz: UTF-8, danach Latin-1 (jedes Byte ist dort lesbar)."""
    name = (charset or "utf-8")
    if isinstance(name, bytes):
        name = name.decode("ascii", errors="replace")
    if name.lower() not in ("unknown-8bit", "unknown", "x-unknown"):
        try:
            return daten.decode(name, errors="replace")
        except (LookupError, ValueError):
            pass
    try:
        return daten.decode("utf-8")
    except UnicodeDecodeError:
        return daten.decode("latin-1")


def _decode_header(value):
    """Decode a possibly encoded email header value."""
    if not value:
        return ""
    decoded_parts = email.header.decode_header(value)
    parts = []
    for part, charset in decoded_parts:
        if isinstance(part, bytes):
            parts.append(_bytes_dekodieren(part, charset))
        else:
            parts.append(part)
    return " ".join(parts)


def _html_to_plaintext(html: str) -> str:
    """Fallback-Konvertierung HTML -> Plaintext via BeautifulSoup."""
    if not html:
        return ""
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        return ""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    text = soup.get_text(separator="\n")
    lines = [ln.strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _get_text_parts(msg):
    """Extract plain text and html from an email.message.Message.

    Thunderbird-Exporte enthalten oft ausschliesslich text/html. In diesem Fall
    wird body_text aus dem HTML abgeleitet, damit Textsuche und Downstream-
    Analysen (Status-Detection, Rejection-Feedback, etc.) funktionieren (#476).
    """
    text_parts = []
    html_parts = []
    if msg.is_multipart():
        for part in msg.walk():
            ct = part.get_content_type()
            if ct == "text/plain":
                payload = part.get_payload(decode=True)
                if payload:
                    charset = part.get_content_charset() or "utf-8"
                    text_parts.append(payload.decode(charset, errors="replace"))
            elif ct == "text/html":
                payload = part.get_payload(decode=True)
                if payload:
                    charset = part.get_content_charset() or "utf-8"
                    html_parts.append(payload.decode(charset, errors="replace"))
    else:
        ct = msg.get_content_type()
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if ct == "text/html":
                html_parts.append(decoded)
            else:
                text_parts.append(decoded)
    body_text = "\n".join(text_parts)
    body_html = "\n".join(html_parts)
    if not body_text.strip() and body_html.strip():
        body_text = _html_to_plaintext(body_html)
    return body_text, body_html


def _extract_attachments_eml(msg):
    """Extract attachment metadata from an email.message.Message."""
    attachments = []
    for part in msg.walk():
        cd = part.get("Content-Disposition")
        if cd and ("attachment" in cd.lower() or "inline" in cd.lower()):
            filename = part.get_filename()
            if filename:
                filename = _decode_header(filename)
                payload = part.get_payload(decode=True)
                size = len(payload) if payload else 0
                ct = part.get_content_type() or ""
                attachments.append({
                    "filename": filename,
                    "content_type": ct,
                    "size": size,
                    "payload": payload,
                })
    return attachments


# =====================================================================
# Main parsing functions
# =====================================================================

def parse_eml(filepath: str) -> dict:
    """Parse a .eml file and return structured email data."""
    with open(filepath, "rb") as f:
        msg = email.message_from_bytes(f.read())

    sender = _decode_header(msg.get("From", ""))
    to = _decode_header(msg.get("To", ""))
    subject = _decode_header(msg.get("Subject", ""))
    date_str = msg.get("Date", "")
    date_tuple = email.utils.parsedate_tz(date_str)
    sent_date = None
    if date_tuple:
        ts = email.utils.mktime_tz(date_tuple)
        sent_date = datetime.fromtimestamp(ts).isoformat()

    body_text, body_html = _get_text_parts(msg)
    attachments = _extract_attachments_eml(msg)

    return {
        "subject": subject,
        "sender": sender,
        "recipients": to,
        "sent_date": sent_date,
        "body_text": body_text,
        "body_html": body_html,
        "attachments": attachments,
        "source_format": "eml",
    }


def parse_msg(filepath: str) -> dict:
    """Parse a .msg (Outlook) file and return structured email data."""
    try:
        import extract_msg
    except ImportError:
        raise ImportError(
            "extract-msg ist nicht installiert. "
            "Bitte PBP neu installieren (INSTALLIEREN.bat). "
            "Falls das nicht hilft: Mail in Outlook als .eml oder PDF speichern und erneut hochladen."
        )
    msg = extract_msg.Message(filepath)
    sender = msg.sender or ""
    to = msg.to or ""
    subject = msg.subject or ""
    body_text = msg.body or ""
    body_html = getattr(msg, "htmlBody", None) or ""
    if isinstance(body_html, bytes):
        body_html = body_html.decode("utf-8", errors="replace")
    sent_date = None
    if msg.date:
        try:
            if isinstance(msg.date, datetime):
                sent_date = msg.date.isoformat()
            else:
                sent_date = str(msg.date)
        except Exception:
            pass

    attachments = []
    for att in (msg.attachments or []):
        att_name = getattr(att, "longFilename", None) or getattr(att, "shortFilename", None) or "attachment"
        att_data = getattr(att, "data", None) or b""
        attachments.append({
            "filename": att_name,
            "content_type": getattr(att, "mimetype", "") or "",
            "size": len(att_data),
            "payload": att_data,
        })

    msg.close()

    return {
        "subject": subject,
        "sender": sender,
        "recipients": to,
        "sent_date": sent_date,
        "body_text": body_text,
        "body_html": body_html,
        "attachments": attachments,
        "source_format": "msg",
    }


def parse_email_file(filepath: str) -> dict:
    """Auto-detect format (.msg or .eml) and parse."""
    ext = Path(filepath).suffix.lower()
    if ext == ".msg":
        return parse_msg(filepath)
    elif ext == ".eml":
        return parse_eml(filepath)
    else:
        raise ValueError(f"Nicht unterstütztes E-Mail-Format: {ext}")


# =====================================================================
# Direction detection
# =====================================================================

def detect_direction(sender: str, profile_email: str) -> str:
    """Determine if email is incoming or outgoing based on sender vs profile email."""
    if not profile_email:
        return "eingang"
    sender_lower = sender.lower()
    profile_lower = profile_email.lower()
    # Check if profile email appears in the sender field
    if profile_lower in sender_lower:
        return "ausgang"
    return "eingang"


def extract_sender_email(sender: str) -> str:
    """Extract bare email address from 'Name <email@example.com>' format."""
    match = re.search(r'[\w.+-]+@[\w-]+\.[\w.-]+', sender or "")
    return match.group(0).lower() if match else ""


def extract_sender_domain(sender: str) -> str:
    """Extract domain from sender email."""
    addr = extract_sender_email(sender)
    if "@" in addr:
        return addr.split("@", 1)[1]
    return ""


# =====================================================================
# Application matching
# =====================================================================

# v1.7.3 (#743): Bekannte Personaldienstleister-/Vermittler-Domains. Bei diesen
# ist die Sender-Domain als Signal wertlos — JEDE Mail der Agentur kommt von
# derselben Domain, unabhaengig von Berater, Endkunde und Thema. Ein Auto-Match
# braucht dort immer zusaetzlich ein inhaltliches Signal (exakte kontakt_email,
# Ansprechpartner oder Stellentitel). Liste bewusst konservativ, erweiterbar.
RECRUITER_DOMAIN_KEYWORDS = (
    "hays", "sthree", "randstad", "adecco", "gulp", "ferchau", "brunel",
    "akkodis", "manpower", "michaelpage", "robertwalters", "computerfutures",
    "progressiverecruitment", "huxley", "westhouse", "etengo", "solcom",
)


def _is_recruiter_domain(domain: str) -> bool:
    """True wenn die Domain zu einem bekannten Personaldienstleister gehoert."""
    d = (domain or "").lower()
    return bool(d) and any(k in d for k in RECRUITER_DOMAIN_KEYWORDS)


def match_email_to_application(parsed_email: dict, applications: list,
                                 kanon=None) -> tuple[Optional[str], float]:
    """Ordnet eine Mail einer Bewerbung zu: erst das Domain-Verfahren
    (#523/#743), danach - wenn es nichts findet - Stellentitel UND Firmenname
    im Betreff (#1412 D2). Mehrere Treffer sind `mehrdeutig`: dann bleibt die
    Mail unzugeordnet (die Kandidaten liefert `titel_firma_kandidaten`)."""
    app_id, konfidenz = _match_ueber_domain(parsed_email, applications)
    if app_id:
        return app_id, konfidenz
    kandidaten = titel_firma_kandidaten(parsed_email, applications, kanon)
    if len(kandidaten) == 1:
        return kandidaten[0], 0.9
    return None, 0.0


_TEXT_UMSCHRIFT = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


def _text_norm(text) -> str:
    """Klein, Umlaute umgeschrieben, nur Woerter und einfache Leerzeichen."""
    t = (text or "").lower().translate(_TEXT_UMSCHRIFT)
    t = re.sub(r"\(?\s*[mwfd]\s*[/|*]\s*[mwfd]\s*(?:[/|*]\s*[mwfdx])?\s*\)?", " ", t)
    return " ".join(re.sub(r"[^\w\s]", " ", t).split())


def titel_firma_kandidaten(parsed_email: dict, applications: list, kanon=None) -> list:
    """Bewerbungen, deren Stellentitel UND Firmenname in der Mail stehen (#1412 D2).

    Titel als ganze Wortfolge im Betreff, Firma (Name oder eine bestaetigte
    Schreibweise aus `firmen_kanon`) im Betreff oder Absender. Recall vor
    Praezision: die Liste kann mehrere enthalten, nie entscheidet sie
    zwischen ihnen. Archivierte Bewerbungen zaehlen nicht (#743).
    """
    from .bewerbung_status import ARCHIV as _archiv
    from ..duplicate_detection import normalize_company_name as _firma_norm
    betreff = _text_norm(parsed_email.get("subject"))
    absender = _text_norm(parsed_email.get("sender"))
    if not betreff:
        return []
    treffer = []
    for app in applications or []:
        if (app.get("status") or "").lower() in _archiv:
            continue
        titel = _text_norm(app.get("title"))
        firma = (app.get("company") or "").strip()
        if len(titel) < 5 or not firma or f" {titel} " not in f" {betreff} ":
            continue
        formen = {_text_norm(firma), _text_norm(_firma_norm(firma))}
        if kanon is not None:
            for f in list(formen):
                formen.update(_text_norm(x) for x in kanon.formen_von(f))
        formen = {f for f in formen if len(f) >= 3}
        if any(f" {f} " in f" {betreff} " or f" {f} " in f" {absender} " for f in formen):
            treffer.append(app.get("id"))
    return treffer


def _match_ueber_domain(parsed_email: dict, applications: list) -> tuple[Optional[str], float]:
    """Try to match an email to an existing application.

    Returns (application_id, confidence) or (None, 0.0) if no match.
    Matching strategies (in order of confidence):
    1. Sender email domain matches application kontakt_email domain
    2. Sender email exactly matches application kontakt_email
    3. Company name appears in subject or sender
    4. Ansprechpartner name appears in sender

    v1.7.0-beta.16 (#523): Leitprinzip „Im Zweifel unverknuepft."
    Default-Threshold von 0.5 auf **0.90** erhoeht UND Domain-Pflicht-
    kriterium: ein Auto-Match braucht mindestens EIN Domain-Signal
    (kontakt_email-Match, Domain-Match, oder URL-Domain-Match) — reine
    Firmenname-im-Betreff-Treffer reichen NICHT mehr.

    v1.7.3 (#743): drei Haertungen gegen Fehlzuordnung bei Vermittler-Mails:
    - Bewerbungen mit Archiv-Status (abgelehnt/zurueckgezogen/abgelaufen)
      matchen nur noch bei exakter kontakt_email — Domain-Signale allein
      reichen nicht mehr (Status war vorher nur Tie-Break, #389).
    - Teilen sich mehrere Bewerbungen denselben Domain-Treffer, entscheidet
      nur noch ein inhaltliches Signal (Ansprechpartner/Titel/kontakt_email)
      auf genau EINER Kandidatin; sonst bleibt die Mail unverknuepft.
    - Bekannte Vermittler-Domains (RECRUITER_DOMAIN_KEYWORDS) matchen nie
      ueber Domain-Signale allein.
    """
    if not applications:
        return None, 0.0

    sender = (parsed_email.get("sender") or "").lower()
    sender_email = extract_sender_email(sender)
    sender_domain = extract_sender_domain(sender)
    subject = (parsed_email.get("subject") or "").lower()
    recipients = (parsed_email.get("recipients") or "").lower()
    # For outgoing emails, match by recipient domain instead
    direction = parsed_email.get("_direction", "eingang")
    match_text = recipients if direction == "ausgang" else sender

    # #389: Archive statuses are deprioritized; #743: nie per Domain-Signal allein
    from .bewerbung_status import ARCHIV as _archive_statuses  # #1103

    candidates = []

    for app in applications:
        score = 0.0
        # v1.7.0-beta.16 (#523): explizit tracken ob ein Domain-Signal vorliegt.
        # Ohne Domain-Signal kommt KEIN Auto-Match zustande, egal wie hoch
        # der Score ueber andere Strategien wird.
        has_domain_signal = False
        # v1.7.3 (#743): inhaltliche Signale (exakte kontakt_email, Titel im
        # Betreff, Ansprechpartner im Absender) getrennt tracken — bei
        # mehrdeutigen Domain-Treffern entscheidet nur noch der Inhalt.
        has_content_signal = False
        exact_email_match = False
        app_id = app.get("id")
        company = (app.get("company") or "").lower()
        kontakt_email = (app.get("kontakt_email") or "").lower()
        ansprechpartner = (app.get("ansprechpartner") or "").lower()
        title = (app.get("title") or "").lower()
        app_url = (app.get("url") or "").lower()
        app_status = (app.get("status") or "").lower()
        app_date = app.get("applied_at") or app.get("created_at") or ""

        # Strategy 1: Exact kontakt_email match → highest confidence (Domain-Signal)
        if kontakt_email and kontakt_email == sender_email:
            score = max(score, 0.95)
            has_domain_signal = True
            has_content_signal = True
            exact_email_match = True

        # Strategy 2: Domain match (kontakt_email domain) — Domain-Signal
        if kontakt_email and "@" in kontakt_email:
            app_domain = kontakt_email.split("@", 1)[1]
            if sender_domain and sender_domain == app_domain:
                score = max(score, 0.9)  # v1.7.0 #523: angehoben (war 0.8)
                has_domain_signal = True

        # Strategy 3: Company name in sender/subject (KEIN Domain-Signal)
        if company and len(company) > 2:
            # Exact company in sender
            if company in match_text:
                score = max(score, 0.7)
            # Company in subject
            if company in subject:
                score = max(score, 0.65)
            # Domain contains company (e.g. "siemens" in "siemens.com") — Domain-Signal!
            if sender_domain and company.replace(" ", "").replace("-", "") in sender_domain.replace("-", ""):
                score = max(score, 0.9)  # v1.7.0 #523: angehoben (war 0.75)
                has_domain_signal = True

        # Strategy 4: Job title in subject (KEIN Domain-Signal, aber Inhalts-Signal)
        if title and len(title) > 4:
            # Look for significant words from title in subject
            title_words = [w for w in title.split() if len(w) > 3]
            if title_words:
                matches = sum(1 for w in title_words if w in subject)
                if matches >= 2 or (matches >= 1 and len(title_words) <= 2):
                    score = max(score, 0.6)
                    has_content_signal = True

        # Strategy 5: Ansprechpartner in sender (KEIN Domain-Signal, aber Inhalts-Signal)
        if ansprechpartner and len(ansprechpartner) > 3:
            name_parts = [p for p in ansprechpartner.split() if len(p) > 2]
            if name_parts and all(p in sender for p in name_parts):
                score = max(score, 0.5)
                has_content_signal = True

        # Strategy 6: URL domain match — Domain-Signal
        if app_url and sender_domain:
            url_match = re.search(r'://([^/]+)', app_url)
            if url_match:
                url_domain = url_match.group(1).lower()
                if sender_domain in url_domain or url_domain.endswith(sender_domain):
                    score = max(score, 0.85)  # v1.7.0 #523: angehoben (war 0.7)
                    has_domain_signal = True

        if score > 0:
            candidates.append({
                "app_id": app_id,
                "score": score,
                "domain_signal": has_domain_signal,
                "content_signal": has_content_signal,
                "exact_email": exact_email_match,
                "archived": app_status in _archive_statuses,
                "date": app_date,
            })

    if not candidates:
        return None, 0.0

    # v1.7.3 (#743): Bewerbungen mit Archiv-Status kommen nur noch bei exaktem
    # kontakt_email-Match fuer ein Auto-Match in Frage. Vorher wirkte der
    # Status nur als Tie-Break (#389) — war die abgeschlossene Bewerbung der
    # einzige Kandidat, hing jede neue Agentur-Mail (gleiche Domain, anderer
    # Berater/Endkunde) an der toten Bewerbung.
    eligible = [c for c in candidates if not c["archived"] or c["exact_email"]]
    if not eligible:
        return None, 0.0

    # #389: Tie-Breaking — hoechster Score, dann aktive vor archivierten,
    # dann neuere vor aelteren.
    best = max(eligible, key=lambda c: (c["score"], not c["archived"], c["date"]))

    # v1.7.0-beta.16 (#523): „Im Zweifel unverknuepft."
    # Threshold auf 0.90 angehoben (war 0.5) UND Domain-Signal-Pflicht.
    # Eine Mail wird nur dann automatisch zugeordnet wenn:
    #   - Score >= 0.90 UND
    #   - mindestens ein Domain-Signal positiv ist
    #     (kontakt_email-Match, kontakt_email-Domain-Match,
    #      Firma-in-Sender-Domain, oder URL-Domain-Match)
    # Reine Firmen-im-Betreff- oder Titel-Treffer reichen nicht mehr.
    if best["score"] < 0.90 or not best["domain_signal"]:
        return None, 0.0

    # v1.7.3 (#743): Ambiguitaets-Check. Stuetzt sich der beste Treffer NUR
    # auf Domain-Signale (kein Inhalts-Signal), gilt:
    #   - Hat genau EINE zulaessige Kandidatin Domain- UND Inhalts-Signal
    #     (mit Score >= 0.90), gewinnt diese.
    #   - Teilen sich mehrere Bewerbungen den Domain-Treffer ODER ist die
    #     Sender-Domain eine bekannte Vermittler-Domain → unverknuepft.
    #   - Sonst (einzelner Domain-Treffer einer normalen Firma) bleibt der
    #     Match erhalten (bisheriges Verhalten, z.B. HR-Mail von firma.de).
    if not best["content_signal"]:
        # Ambiguitaet nur ueber ZULAESSIGE Kandidaten zaehlen: archivierte
        # Bewerbungen sind vom Auto-Match ohnehin ausgeschlossen und duerfen
        # den einzigen aktiven Kandidaten einer normalen Firma nicht blocken
        # (aktive + alte abgelehnte Bewerbung derselben Firma ist der
        # Normalfall). Vermittler-Faelle deckt die Domain-Liste ab.
        domain_hits = [c for c in eligible if c["domain_signal"]]
        with_content = [
            c for c in domain_hits
            if c["content_signal"] and c["score"] >= 0.90
        ]
        if len(with_content) == 1:
            best = with_content[0]
        elif len(domain_hits) >= 2 or _is_recruiter_domain(sender_domain):
            return None, 0.0

    return best["app_id"], round(best["score"], 2)


# =====================================================================
# Status detection
# =====================================================================

def detect_email_status(subject: str, body_text: str) -> tuple[Optional[str], float]:
    """Detect application status from email content.

    Returns (status, confidence) where status is one of:
    - 'eingangsbestaetigung'
    - 'interview'
    - 'abgelehnt'
    - 'angebot'
    - None (if unclear)
    """
    combined = f"{subject} {body_text}".lower()
    # Normalize umlauts for matching
    combined_norm = (
        combined
        .replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
        .replace("ß", "ss")
    )

    best_status = None
    best_score = 0.0

    for status, patterns in STATUS_PATTERNS.items():
        hits = 0
        for pattern in patterns:
            p_norm = pattern.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
            if p_norm in combined_norm or pattern in combined:
                hits += 1
        if hits > 0:
            # More hits = higher confidence
            confidence = min(0.5 + hits * 0.15, 0.95)
            if confidence > best_score:
                best_score = confidence
                best_status = status

    # Map to application status
    status_map = {
        "eingangsbestaetigung": "beworben",  # Confirms current status
        "interview": "interview",
        "abgelehnt": "abgelehnt",
        "angebot": "angebot",
    }

    if best_status:
        return status_map.get(best_status, best_status), round(best_score, 2)
    return None, 0.0


_STATUS_ZU_DOKUMENTTYP = {
    "abgelehnt": "absage",
    "interview": "interview_einladung",
    "angebot": "angebot",
    "beworben": "eingangsbestaetigung",
}


def mail_dokumenttyp(detected_status, hat_termin: bool = False) -> str:
    """Dokumenttyp einer Mail aus INHALT und erkanntem Status (#1412 D4),
    nie aus dem Dateinamen: „Ihre Bewerbung als ...“ ist eine Absage, eine
    Einladung oder eine Eingangsbestaetigung, aber kein Anschreiben. Ist
    der Inhalt unklar, bleibt es `sonstiges` (der Zustand „unbekannt“)."""
    typ = _STATUS_ZU_DOKUMENTTYP.get(detected_status or "")
    if typ:
        return typ
    return "interview_einladung" if hat_termin else "sonstiges"


STATUS_NAMEN = {"abgelehnt": "Absage", "interview": "Interview",
                "angebot": "Angebot"}


def status_angebot(detected_status, aktueller_status):
    """Welchen Status PBP nach einer Mail ANBIETET (#1412 D5): einen, der
    sich vom jetzigen unterscheidet und eine Aenderung ist (die
    Eingangsbestaetigung aendert nichts). Gesetzt wird er nie von selbst."""
    if detected_status not in STATUS_NAMEN or detected_status == aktueller_status:
        return None
    return {"status": detected_status, "name": STATUS_NAMEN[detected_status]}


# =====================================================================
# Meeting extraction
# =====================================================================

def extract_meeting_links(text: str) -> list[dict]:
    """Extract meeting URLs (Teams, Zoom, Meet, WebEx) from text."""
    results = []
    for pattern, platform in MEETING_LINK_PATTERNS:
        for match in pattern.finditer(text or ""):
            url = match.group(0).rstrip(".,;:)>]")
            results.append({"url": url, "platform": platform})
    return results


def _parse_ics(content: str) -> list[dict]:
    """Parse .ics calendar data and extract events."""
    events = []
    try:
        from icalendar import Calendar
        cal = Calendar.from_ical(content)
        for component in cal.walk():
            if component.name == "VEVENT":
                start = component.get("DTSTART")
                end = component.get("DTEND")
                summary = str(component.get("SUMMARY", ""))
                location = str(component.get("LOCATION", ""))
                description = str(component.get("DESCRIPTION", ""))

                start_dt = start.dt if start else None
                end_dt = end.dt if end else None

                # Convert date to datetime if needed
                if start_dt and not isinstance(start_dt, datetime):
                    start_dt = datetime.combine(start_dt, datetime.min.time())
                if end_dt and not isinstance(end_dt, datetime):
                    end_dt = datetime.combine(end_dt, datetime.min.time())

                # Look for meeting links in location or description
                links = extract_meeting_links(f"{location} {description}")

                events.append({
                    "title": summary,
                    "start": start_dt.isoformat() if start_dt else None,
                    "end": end_dt.isoformat() if end_dt else None,
                    "location": location,
                    "description": description,
                    "meeting_url": links[0]["url"] if links else None,
                    "platform": links[0]["platform"] if links else None,
                    "source": "ics",
                })
    except ImportError:
        logger.warning("icalendar nicht installiert — .ics Parsing übersprungen")
    except Exception as e:
        logger.warning("ICS Parsing fehlgeschlagen: %s", e)

    return events


def _uhrzeit(stunde, minute) -> tuple[int, int] | None:
    """(h, m) oder None, wenn es keine Tageszeit ist — verworfen, nie
    korrigiert (dieselbe Regel wie #1019)."""
    try:
        h, m = int(stunde), int(minute or 0)
    except (TypeError, ValueError):
        return None
    return (h, m) if 0 <= h <= 23 and 0 <= m <= 59 else None


def termin_funde(text: str) -> list[dict]:
    """Jedes Datum im Text, mit Uhrzeit, wenn direkt dahinter eine steht (#1494).

    Liefert je Fund ``{"datum": date, "start": datetime|None,
    "ende": datetime|None}``. ``start`` ist None, wenn hinter dem Datum
    keine Uhrzeit erkennbar ist — das ist ein eigener Zustand und kein
    Termin (Lehre 2: unbekannt nicht fuellen).
    """
    funde: list[dict] = []
    for m in TERMIN_DATUM.finditer(text or ""):
        g = m.groupdict()
        try:
            if g.get("tag"):
                jahr = int(g["jahr"])
                if jahr < 100:
                    jahr += 2000
                datum = datetime(jahr, int(g["monat"]), int(g["tag"]))
            else:
                monat = MONTH_DE.get((g.get("monatsname") or "").lower())
                if not monat:
                    continue
                datum = datetime(int(g["jahr2"]), monat, int(g["tag2"]))
        except ValueError:
            continue
        start = ende = None
        z = TERMIN_ZEIT.match(text, m.end())
        if z:
            zg = z.groupdict()
            # Ohne Minuten nur mit "Uhr" (am Beginn oder am Ende der
            # Spanne) — "17.12.2026, 3 Bewerber" ist keine Uhrzeit.
            belegt = zg.get("m") is not None or zg.get("uhr") or (
                zg.get("eh") is not None and (zg.get("em") is not None or zg.get("euhr")))
            beginn = _uhrzeit(zg.get("h"), zg.get("m")) if belegt else None
            if beginn:
                start = datum.replace(hour=beginn[0], minute=beginn[1])
                if zg.get("eh") is not None:
                    schluss = _uhrzeit(zg.get("eh"), zg.get("em"))
                    if schluss:
                        kandidat = datum.replace(hour=schluss[0], minute=schluss[1])
                        if kandidat > start:
                            ende = kandidat
        funde.append({"datum": datum.date(), "start": start, "ende": ende})
    return funde


def _extract_dates_from_text(text: str) -> list[dict]:
    """Termine (Datum MIT Uhrzeit) aus deutschem Fliesstext (#1494).

    Ein genanntes Ende ("bis 15:30 Uhr") wird uebernommen; fehlt es,
    gilt wie bisher eine Stunde.
    """
    results = []
    gesehen = set()
    grenze = datetime.now() - timedelta(days=365)
    for fund in termin_funde(text):
        start = fund["start"]
        # Only consider future or recent dates (not older than 1 year)
        if start is None or start <= grenze or start in gesehen:
            continue
        gesehen.add(start)
        ende = fund["ende"] or (start + timedelta(hours=1))
        results.append({
            "start": start.isoformat(),
            "end": ende.isoformat(),
            "source": "text",
        })
    return results


# =====================================================================
# v1.7.17 (#922): Zitat-Erkennung + Termin-Beleg
# =====================================================================
# Belegter Fall 31.07.: der Import EINER Mail legte VIER Termine an —
# die Sendezeiten der zitierten Vorgaengermails ("Am 28.07.2026 um 17:17
# schrieb ..."), alle als 'interview' mit erfundenen 60 Minuten. Der
# Extraktor lief ueber den kompletten Mailtext; ein Datum-Zeit-Treffer
# im Fliesstext reichte zur Terminanlage. Folge: vermuellter Kalender,
# verfaelschte Aufwands-Statistik und — am schwersten — firma_kontext
# berichtete fuenf Interviews statt einem. Die Regel "nie aus dem
# Gedaechtnis, immer aus PBP" setzt voraus, dass PBP stimmt.

_ZITAT_MARKER = [
    r"^\s*-{2,}\s*urspr(?:u|ue|ü)ngliche nachricht\s*-{2,}",
    r"^\s*-{2,}\s*original message\s*-{2,}",
    r"^\s*-{2,}\s*weitergeleitete nachricht\s*-{2,}",
    r"^\s*am .{0,60}\s+schrieb\s",
    r"^\s*on .{0,60}\s+wrote:",
    r"^\s*von:\s",
    r"^\s*from:\s",
    r"^\s*gesendet:\s",
    r"^\s*sent:\s",
]

# Terminvokabular im NICHT zitierten Teil — ohne das (oder ICS/Link)
# entsteht kein Termin mehr.
_TERMIN_VOKABULAR = (
    "termin", "gespraech", "gespräch", "interview", "meeting",
    "laden wir sie ein", "laden wir dich ein", "einladung",
    "findet statt", "treffen", "kennenlernen", "vorstellung",
    "besprechung", "call", "appointment", "invite you",
)


def strip_quoted_reply(text: str) -> str:
    """Schneidet zitierte Vorgaengermails ab (#922).

    Alles ab dem ersten Zitat-Marker bzw. ab einem '>'-Block gehoert zur
    Historie und ist KEIN Terminhinweis fuer die aktuelle Nachricht.
    """
    import re as _re
    if not text:
        return ""
    rows = text.splitlines()
    muster = [_re.compile(m, _re.IGNORECASE) for m in _ZITAT_MARKER]
    for i, row in enumerate(rows):
        if row.lstrip().startswith(">"):
            return chr(10).join(rows[:i])
        if any(m.search(row) for m in muster):
            return chr(10).join(rows[:i])
        # #1494: "Am 17.12.2026 um 14:00 Uhr in unserem Werk." ist eine
        # EINLADUNG. Ein Zitatkopf ist die Zeile nur, wenn in ihr oder in
        # der naechsten "schrieb"/"geschrieben"/"wrote" folgt (Mailprogramme
        # brechen den Kopf gern um). Bis 1.9.0-beta.8 genuegte "Am … um
        # HH:MM" allein, und die Einladung wurde als Zitat abgeschnitten.
        if _ZITAT_AM_UM.search(row):
            folge = rows[i + 1] if i + 1 < len(rows) else ""
            if _ZITAT_VERB.search(row + " " + folge):
                return chr(10).join(rows[:i])
    return text


_ZITAT_AM_UM = re.compile(r"^\s*am .{0,40}\s+um\s+\d{1,2}[:.]\d{2}", re.I)
_ZITAT_VERB = re.compile(r"schrieb|wrote", re.I)


def termin_hinweis(parsed_email: dict, meetings: list[dict]) -> str | None:
    """Ein Satz fuer den Import, wenn ein Termin gemeint ist, aber die
    Uhrzeit fehlt (#1494 Befund 3).

    Bis 1.9.0-beta.8 merkte der Mensch erst am leeren Kalender, dass eine
    Einladung nicht verstanden wurde. Gemeldet wird nur, wenn KEIN Termin
    mit Beginn entstand, der eigene Text (ohne Zitat) Terminvokabular oder
    einen Konferenzlink traegt und ein kuenftiges Datum ohne erkennbare
    Uhrzeit nennt. Geraten wird nichts.
    """
    if any(m.get("start") for m in (meetings or [])):
        return None
    eigener_text = strip_quoted_reply(parsed_email.get("body_text", "") or "")
    betreff = parsed_email.get("subject", "") or ""
    if not (hat_termin_beleg(eigener_text) or hat_termin_beleg(betreff)
            or extract_meeting_links(eigener_text)):
        return None
    heute = datetime.now().date()
    for fund in termin_funde(eigener_text):
        if fund["start"] is None and fund["datum"] >= heute:
            return (f"Datum gefunden ({fund['datum'].strftime('%d.%m.%Y')}), "
                    "Uhrzeit nicht erkannt. Bitte den Termin von Hand anlegen.")
    return None


def hat_termin_beleg(text: str) -> bool:
    """True, wenn der NICHT zitierte Text Terminvokabular traegt (#922)."""
    low = (text or "").lower()
    return any(w in low for w in _TERMIN_VOKABULAR)


def extract_meetings_from_email(parsed_email: dict) -> list[dict]:
    """Extract meeting information from a parsed email.

    Checks:
    1. .ics attachments
    2. Meeting links in body
    3. Date/time patterns in body text
    """
    meetings = []
    body = parsed_email.get("body_text", "") or ""
    html = parsed_email.get("body_html", "") or ""
    subject = parsed_email.get("subject", "") or ""
    combined_text = f"{subject}\n{body}\n{html}"
    # v1.7.17 (#922): nur der EIGENE Text der Nachricht zaehlt
    # fuer die Terminableitung — zitierte Threads liefern sonst
    # je Sendezeit einen Phantom-Termin.
    eigener_text = strip_quoted_reply(body)

    # 1. Parse .ics attachments
    for att in (parsed_email.get("attachments") or []):
        fname = (att.get("filename") or "").lower()
        if fname.endswith(".ics") and att.get("payload"):
            try:
                ics_content = att["payload"]
                if isinstance(ics_content, bytes):
                    ics_content = ics_content.decode("utf-8", errors="replace")
                ics_events = _parse_ics(ics_content)
                meetings.extend(ics_events)
            except Exception as e:
                logger.warning("ICS attachment parsing failed: %s", e)

    # 2. Extract meeting links from body
    links = extract_meeting_links(combined_text)

    # 3. Extract dates from text
    # v1.7.17 (#922): NUR aus dem eigenen Teil
    dates = _extract_dates_from_text(eigener_text)

    # Combine: if we have dates and links but no ICS meetings, create meetings
    # v1.7.17 (#922): ein Datum allein genuegt NICHT. Es braucht
    # einen Beleg — Konferenzlink oder Terminvokabular im eigenen
    # Text. Sonst ist die Datumsangabe Fliesstext und kein Termin;
    # die Mail bleibt dann ein reiner Timeline-Eintrag.
    # #1494: auch der Betreff belegt ("Einladung zum Gespraech" im Betreff,
    # im Text nur "Wir freuen uns, Sie am ... zu begruessen").
    if dates and not meetings and (links or hat_termin_beleg(eigener_text)
                                   or hat_termin_beleg(subject)):
        for date_info in dates:
            meeting = {
                "title": subject,
                "start": date_info["start"],
                "end": date_info["end"],
                "location": "Online" if links else "",
                "meeting_url": links[0]["url"] if links else None,
                "platform": links[0]["platform"] if links else None,
                "source": "text",
            }
            meetings.append(meeting)
    elif meetings and links:
        # Enrich ICS meetings with links found in body (if ICS didn't have them)
        for m in meetings:
            if not m.get("meeting_url") and links:
                m["meeting_url"] = links[0]["url"]
                m["platform"] = links[0]["platform"]

    # If we only have links but no dates, record the link for reference
    if links and not meetings and not dates:
        meetings.append({
            "title": subject,
            "start": None,
            "end": None,
            "location": "Online",
            "meeting_url": links[0]["url"],
            "platform": links[0]["platform"],
            "source": "link_only",
        })

    return meetings


# =====================================================================
# Attachment processing
# =====================================================================

def save_attachments(parsed_email: dict, target_dir: str) -> list[dict]:
    """Save email attachments to disk and return metadata.

    Returns list of dicts with: filename, filepath, size, content_hash
    """
    saved = []
    target = Path(target_dir)
    target.mkdir(parents=True, exist_ok=True)

    for att in (parsed_email.get("attachments") or []):
        fname = att.get("filename", "")
        payload = att.get("payload")
        if not fname or not payload:
            continue
        # Skip .ics files (handled by meeting extraction)
        if fname.lower().endswith(".ics"):
            continue
        # Skip tiny or temp files
        if len(payload) < 100:
            continue
        if fname.startswith("~$"):
            continue

        # Resolve unique filename
        dest = target / fname
        counter = 1
        stem = dest.stem
        suffix = dest.suffix
        while dest.exists():
            dest = target / f"{stem}_{counter}{suffix}"
            counter += 1

        dest.write_bytes(payload)
        content_hash = hashlib.sha256(payload).hexdigest()

        saved.append({
            "filename": dest.name,
            "filepath": str(dest),
            "size": len(payload),
            "content_hash": content_hash,
            "content_type": att.get("content_type", ""),
        })

    return saved


def compute_file_hash(filepath: str) -> str:
    """Compute SHA256 hash of a file."""
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def find_duplicate_document(content_hash: str, existing_docs: list) -> Optional[str]:
    """Check if a document with the same content hash already exists.

    Returns the document ID if found, None otherwise.
    """
    for doc in existing_docs:
        if doc.get("content_hash") == content_hash:
            return doc.get("id")
    return None


# =====================================================================
# Rejection feedback extraction
# =====================================================================

def extract_rejection_feedback(body_text: str) -> Optional[str]:
    """Extract useful feedback from rejection emails."""
    if not body_text:
        return None

    text_lower = body_text.lower()

    # Look for feedback indicators
    feedback_markers = [
        "profil passt nicht",
        "andere qualifikation",
        "erfahrung in",
        "stelle wurde intern",
        "position is no longer",
        "better suited candidate",
        "andere kandidaten bevorzugt",
        "anforderungsprofil",
        "leider nicht",
    ]

    has_feedback = any(m in text_lower for m in feedback_markers)
    if not has_feedback:
        return None

    # Extract relevant paragraph (around rejection keywords)
    paragraphs = body_text.split("\n\n")
    feedback_parts = []
    for para in paragraphs:
        para_lower = para.lower()
        if any(m in para_lower for m in feedback_markers):
            cleaned = para.strip()
            if 20 < len(cleaned) < 500:
                feedback_parts.append(cleaned)

    if feedback_parts:
        return "\n\n".join(feedback_parts[:3])
    return None
