"""Bewerbungs-Management (#170: geführter Workflow, #443: Write-Back-Gaps)."""

from ..services.nutzerfuehrung import kein_profil, leer
from ..services import uhr as _uhr

import re
from ..services.typed_ids import kurz_job_kennung as _kurz
from ..services.dashboard_link import dashboard_link as _dashboard_link


# v1.7.0-beta.20: Status-Whitelist. Bestand hatte undefinierte Werte
# ("warte_auf_rueckmeldung", "abgesagt"), die das alte Tool einfach
# durchwinkte — die Statistik konnte sie nicht einordnen. Die
# Schema-v37-Migration hat den Bestand repariert, diese Liste verhindert
# das erneute Eindringen.
#
# v1.7.32 (#981, D43): auf Modulebene gehoben. Sie stand als lokale
# Variable in `bewerbung_status_aendern` — damit konnte sie NUR dieses
# eine Tool schuetzen. `POST /api/applications` schrieb jeden Wert
# durch, und der Stellen-Dialog bot "entwurf" an: ein Status, den
# danach weder die Statistik noch die Status-Journey kennt. Eine
# Whitelist, die nur an einer von mehreren Schreibstellen liegt, ist
# keine Whitelist (dieselbe Lehre wie #913 und #924 — Regeln gehoeren
# ans Nadeloehr).
# #1103: die Liste steht in services/bewerbung_status.py.
from ..services import bewerbung_status as _bewerbung_status
from typing import Annotated as _Annotated
from pydantic import Field as _Field
from ..services import profilgrenze as _pg  # #1338

# #1419 B5: Werkzeug- und Parameterbeschreibung nennen dieselbe Liste (services/bewerbung_status.ALLE).
_STATUS_TEXT = ", ".join(_bewerbung_status.ALLE)
VALID_STATUSES = set(_bewerbung_status.ALLE)

# Die zwei Werte, mit denen eine Bewerbung ENTSTEHT (#170). Alles andere
# ergibt sich aus dem Verlauf.
EINSTIEGS_STATUS = ("in_vorbereitung", "beworben")


def _normalize_company_for_dedup(name: str) -> str:
    """Normalisiert Firmennamen fuer Duplikat-Erkennung (#531).

    Entfernt Klammerzusaetze (Vermittler/Endkunde-Hinweise), Rechtsform-
    Suffixe (GmbH/AG/SE/KG), Sonderzeichen — vergleicht so dass
    'Ingenieurvermittlung Mitte (Endkunde: Anlagenbau Sued)'
    und 'Anlagenbau Sued (via Ingenieurvermittlung Mitte GmbH)'
    als verwandt erkennbar werden.
    """
    if not name:
        return ""
    s = str(name).lower().strip()
    # Klammern komplett raus (Vermittler, Endkunde, via, Stadt)
    s = re.sub(r"\([^)]*\)", " ", s)
    # Rechtsform-Suffixe
    for suffix in (" gmbh", " ag", " se", " kg", " kgaa", " ohg", " gbr",
                   " e.k.", " ek", " ug", " mbh", " ltd", " inc", " corp"):
        if s.endswith(suffix):
            s = s[: -len(suffix)]
    # Sonderzeichen / Doppel-Whitespace
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _normalize_title_for_dedup(title: str) -> str:
    """Normalisiert Stellentitel fuer Duplikat-Erkennung (#531).

    Entfernt Klammerzusaetze (m/w/d), Stadt-Suffixe wie '— Muelheim',
    Standard-Modifier wie '(Internal)' oder '(Senior)'.
    """
    if not title:
        return ""
    s = str(title).lower().strip()
    s = re.sub(r"\([^)]*\)", " ", s)
    # Em-dash + Stadt-Suffix
    s = re.sub(r"[—–-]\s*[\w\s]+$", "", s)
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _company_tokens_full(name: str) -> set[str]:
    """Tokens aus dem GANZEN Firmennamen inkl. Klammerinhalt — fuer
    Vermittler/Endkunde-Erkennung. Filtert generische Begriffe."""
    if not name:
        return set()
    s = str(name).lower()
    # Sonderzeichen raus, aber Klammern UND Inhalt drin lassen
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    s = re.sub(r"\s+", " ", s).strip()
    stop = {"gmbh", "ag", "se", "kg", "kgaa", "ohg", "gbr", "ek", "ug", "mbh",
            "ltd", "inc", "corp", "via", "endkunde", "kunde", "im", "auftrag",
            "von", "bei", "und", "the", "and", "of"}
    return {t for t in s.split() if len(t) >= 4 and t not in stop}


def _is_company_overlap(a: str, b: str) -> bool:
    """True wenn zwei normalisierte Firmennamen-Strings Tokens gemeinsam haben."""
    if not a or not b:
        return False
    if a == b:
        return True
    if a in b or b in a:
        return True
    tokens_a = {t for t in a.split() if len(t) >= 4}
    tokens_b = {t for t in b.split() if len(t) >= 4}
    overlap = tokens_a & tokens_b
    return len(overlap) >= 2


def _is_vermittler_endkunde_match(orig_a: str, orig_b: str) -> bool:
    """True wenn zwei Firmennamen die gleiche Vermittler/Endkunde-Beziehung
    beschreiben (z.B. 'IQ ... (Endkunde: Siemens)' vs 'Siemens (via IQ ...)').

    Vergleicht Tokens INKL. Klammerinhalt — wenn beide Strings mehrere
    seltene Tokens gemeinsam haben (>= 2), ist es vermutlich der gleiche
    Vorgang aus Vermittler- oder Endkunden-Sicht.
    """
    tok_a = _company_tokens_full(orig_a)
    tok_b = _company_tokens_full(orig_b)
    overlap = tok_a & tok_b
    return len(overlap) >= 2


def _normalize_date(value: str) -> str:
    """Normalisiert ein Datum auf YYYY-MM-DD (#529).

    Akzeptiert: YYYY-MM-DD, DD.MM.YYYY, ISO-Timestamps wie 2026-04-28T12:00:00.
    Liefert "" bei nicht-erkennbaren Eingaben (Caller meldet Fehler).
    """
    if not value:
        return ""
    s = str(value).strip()
    # ISO-Timestamp -> Datum nehmen
    if "T" in s:
        s = s.split("T", 1)[0]
    # YYYY-MM-DD direkt
    if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return s
    # DD.MM.YYYY
    m = re.match(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})$", s)
    if m:
        d, mo, y = m.groups()
        return f"{y}-{int(mo):02d}-{int(d):02d}"
    return ""


def _nachfass_template(app: dict) -> str:
    """v1.7.12 (#816, D34): fallbezogener Inhalt fuer Auto-Nachfassungen.

    v1.7.23 (#945): Der Baustein liegt jetzt in
    `services/nachfass_text.py`, weil er an VIER Anlagestellen gebraucht
    wird und nur an zwei benutzt wurde — die automatisch beim
    Statuswechsel erzeugten Eintraege blieben deshalb leer.
    """
    from ..services.nachfass_text import nachfass_text
    return nachfass_text(app)


# Status-zu-Aktionen Mapping (#170): Kontextabhängige Aktionen pro Status
# Jeder Status zeigt dem User genau die Aktionen die JETZT relevant sind.
STATUS_ACTIONS = {
    "in_vorbereitung": {
        "beschreibung": "Du bereitest dich auf diese Bewerbung vor. Hier sind deine nächsten Schritte:",
        "aktionen": [
            {"label": "Fit-Analyse durchführen", "tool": "fit_analyse", "prioritaet": 1},
            {"label": "Skill-Gap-Analyse", "tool": "skill_gap_analyse", "prioritaet": 2},
            {"label": "Lebenslauf anpassen", "tool": "lebenslauf_angepasst_exportieren", "prioritaet": 3},
            {"label": "Lebenslauf bewerten lassen", "tool": "lebenslauf_bewerten", "prioritaet": 4},
            {"label": "Anschreiben erstellen", "tool": "anschreiben_exportieren", "prioritaet": 5},
            {"label": "Firmen-Recherche", "tool": "firmen_recherche", "prioritaet": 6},
            {"label": "Dokument verknüpfen", "tool": "dokument_verknuepfen", "prioritaet": 7},
            {"label": "Als 'beworben' markieren", "tool": "bewerbung_status_aendern", "status": "beworben", "prioritaet": 8},
        ],
        "motivation": "Gute Vorbereitung ist der halbe Erfolg! Nimm dir die Zeit.",
    },
    "beworben": {
        "beschreibung": "Bewerbung ist raus! Nutze die Wartezeit um dich auf ein mögliches Interview vorzubereiten.",
        "aktionen": [
            {"label": "Interview-Vorbereitung starten", "tool": "workflow_starten", "workflow": "interview_vorbereitung", "prioritaet": 1},
            {"label": "Interview-Simulation", "tool": "workflow_starten", "workflow": "interview_simulation", "prioritaet": 2},
            {"label": "Firmen-Recherche", "tool": "firmen_recherche", "prioritaet": 3},
            {"label": "Nachfass-Erinnerung planen", "tool": "nachfass_planen", "prioritaet": 4},
            {"label": "Notiz hinzufügen", "tool": "bewerbung_notiz", "prioritaet": 5},
            {"label": "Eingangsbestätigung erhalten", "tool": "bewerbung_status_aendern", "status": "eingangsbestaetigung", "prioritaet": 6},
            {"label": "Absage erhalten", "tool": "bewerbung_status_aendern", "status": "abgelehnt", "prioritaet": 9},
        ],
        "motivation": "Du hast den wichtigsten Schritt gemacht! Bereite dich jetzt schon aufs Interview vor — wer vorbereitet ist, überzeugt.",
    },
    "eingangsbestaetigung": {
        "beschreibung": "Die Firma hat deine Bewerbung erhalten. Bereite dich auf ein mögliches Interview vor!",
        "aktionen": [
            {"label": "Interview-Vorbereitung starten", "tool": "workflow_starten", "workflow": "interview_vorbereitung", "prioritaet": 1},
            {"label": "Interview-Simulation", "tool": "workflow_starten", "workflow": "interview_simulation", "prioritaet": 2},
            {"label": "Firmen-Recherche", "tool": "firmen_recherche", "prioritaet": 3},
            {"label": "Nachfass-Erinnerung planen", "tool": "nachfass_planen", "prioritaet": 4},
            {"label": "Interview-Termin erhalten", "tool": "bewerbung_status_aendern", "status": "interview", "prioritaet": 5},
            {"label": "Absage erhalten", "tool": "bewerbung_status_aendern", "status": "abgelehnt", "prioritaet": 9},
        ],
        "motivation": "Positive Zeichen! Nutze die Wartezeit für die Vorbereitung.",
    },
    "interview": {
        "beschreibung": "Du hattest ein Interview! Dokumentiere deine Eindrücke und Erkenntnisse solange sie frisch sind.",
        "aktionen": [
            {"label": "Gesprächsnotizen erfassen", "tool": "bewerbung_notiz", "prioritaet": 1},
            {"label": "Gehaltsverhandlung vorbereiten", "tool": "workflow_starten", "workflow": "gehaltsverhandlung", "prioritaet": 2},
            {"label": "Nachfass-Erinnerung planen", "tool": "nachfass_planen", "prioritaet": 3},
            {"label": "Notiz hinzufügen", "tool": "bewerbung_notiz", "prioritaet": 4},
            {"label": "Zweitgespräch erhalten", "tool": "bewerbung_status_aendern", "status": "zweitgespraech", "prioritaet": 5},
            {"label": "Interview abgeschlossen", "tool": "bewerbung_status_aendern", "status": "interview_abgeschlossen", "prioritaet": 6},
            {"label": "Absage erhalten", "tool": "bewerbung_status_aendern", "status": "abgelehnt", "prioritaet": 9},
        ],
        "motivation": "Super, ein Interview geschafft! Halte fest was gut lief und was du beim nächsten Mal anders machen würdest.",
    },
    "zweitgespraech": {
        "beschreibung": "Du bist in der engeren Auswahl! Die Firma interessiert sich für dich.",
        "aktionen": [
            {"label": "Interview-Simulation (vertieft)", "tool": "workflow_starten", "workflow": "interview_simulation", "prioritaet": 1},
            {"label": "Gehaltsverhandlung vorbereiten", "tool": "workflow_starten", "workflow": "gehaltsverhandlung", "prioritaet": 2},
            {"label": "Gesprächsnotizen erfassen", "tool": "bewerbung_notiz", "prioritaet": 3},
            {"label": "Interview abgeschlossen", "tool": "bewerbung_status_aendern", "status": "interview_abgeschlossen", "prioritaet": 4},
            {"label": "Absage erhalten", "tool": "bewerbung_status_aendern", "status": "abgelehnt", "prioritaet": 9},
        ],
        "motivation": "Die Firma investiert Zeit in dich — ein sehr gutes Zeichen!",
    },
    "interview_abgeschlossen": {
        "beschreibung": "Die Gespräche sind abgeschlossen. Jetzt heißt es warten — oder proaktiv nachhaken.",
        "aktionen": [
            {"label": "Gehaltsverhandlung vorbereiten", "tool": "workflow_starten", "workflow": "gehaltsverhandlung", "prioritaet": 1},
            {"label": "Nachfass-Erinnerung planen", "tool": "nachfass_planen", "prioritaet": 2},
            {"label": "Gesprächsnotizen ergänzen", "tool": "bewerbung_notiz", "prioritaet": 3},
            {"label": "Angebot erhalten", "tool": "bewerbung_status_aendern", "status": "angebot", "prioritaet": 4},
            {"label": "Absage erhalten", "tool": "bewerbung_status_aendern", "status": "abgelehnt", "prioritaet": 9},
        ],
        "motivation": "Du hast alles gegeben! Nutze die Wartezeit um dich auf eine Gehaltsverhandlung vorzubereiten.",
    },
    "angebot": {
        "beschreibung": "Glückwunsch, du hast ein Angebot! Jetzt heißt es klug verhandeln.",
        "aktionen": [
            {"label": "Gehaltsverhandlung durchführen", "tool": "workflow_starten", "workflow": "gehaltsverhandlung", "prioritaet": 1},
            {"label": "Vertragsdetails notieren", "tool": "bewerbung_notiz", "prioritaet": 2},
            {"label": "Angebot annehmen", "tool": "bewerbung_status_aendern", "status": "angenommen", "prioritaet": 3},
            {"label": "Angebot ablehnen / zurückziehen", "tool": "bewerbung_status_aendern", "status": "zurueckgezogen", "prioritaet": 9},
        ],
        "motivation": "Fantastisch! Du hast es geschafft. Nimm dir Zeit für die Entscheidung.",
    },
    "abgelehnt": {
        "beschreibung": "Eine Absage — oft ohne Begründung. Was lässt sich daraus lernen?",
        "aktionen": [
            {"label": "Ablehnungsmuster analysieren", "tool": "ablehnungs_muster", "prioritaet": 1},
            {"label": "Rückfrage an Firma formulieren", "tool": "antwort_formulieren", "prioritaet": 2},
            {"label": "Ähnliche Stellen suchen", "tool": "stellen_anzeigen", "prioritaet": 3},
            {"label": "Neue Jobsuche starten", "tool": "jobsuche_starten", "prioritaet": 4},
        ],
        # H28 (#1087 G10): keine Floskel; der naechste Schritt steht oben.
        "motivation": "Die Ablehnungsmuster zeigen, ob sich ein Grund wiederholt.",
    },
    "offen": {
        "beschreibung": "Diese Bewerbung ist offen. Was möchtest du als nächstes tun?",
        "aktionen": [
            {"label": "Bewerbung vorbereiten", "tool": "bewerbung_status_aendern", "status": "in_vorbereitung", "prioritaet": 1},
            {"label": "Als beworben markieren", "tool": "bewerbung_status_aendern", "status": "beworben", "prioritaet": 2},
            {"label": "Notiz hinzufügen", "tool": "bewerbung_notiz", "prioritaet": 3},
        ],
        "motivation": "Los geht's! Der erste Schritt ist immer der wichtigste.",
    },
    "angenommen": {
        "beschreibung": "Glückwunsch, du hast den Job! Jetzt runden wir den Vorgang sauber ab.",
        "aktionen": [
            {"label": "Neue Position ins Profil übernehmen", "tool": "position_aus_bewerbung_uebernehmen", "prioritaet": 1},
            {"label": "Tatsächliches Gehalt eintragen", "tool": "bewerbung_bearbeiten", "prioritaet": 2},
            {"label": "Offene Bewerbungen archivieren / zurückziehen", "tool": "bewerbungen_anzeigen", "prioritaet": 3},
            {"label": "Abschluss-Notiz festhalten", "tool": "bewerbung_notiz", "prioritaet": 4},
        ],
        "motivation": "Respekt — du hast den Weg bis zum Ziel durchgezogen. Zeit, die Früchte einzusammeln.",
    },
    "zurueckgezogen": {
        "beschreibung": "Du hast diese Bewerbung zurückgezogen. Damit ist sie sauber geschlossen.",
        "aktionen": [
            {"label": "Grund als Notiz festhalten", "tool": "bewerbung_notiz", "prioritaet": 1},
            {"label": "Ähnliche Stellen ansehen", "tool": "stellen_anzeigen", "prioritaet": 2},
            {"label": "Neue Jobsuche starten", "tool": "jobsuche_starten", "prioritaet": 3},
        ],
        "motivation": "Bewusst nein zu sagen ist auch eine Entscheidung — sie schafft Platz für das Richtige.",
    },
}


def _get_context_actions(status: str) -> dict:
    """Gibt kontextabhängige Aktionen für einen Bewerbungsstatus zurück (#170)."""
    default = {
        "beschreibung": "Aktionen verfügbar:",
        "aktionen": [
            {"label": "Notiz hinzufügen", "tool": "bewerbung_notiz"},
            {"label": "Status ändern", "tool": "bewerbung_status_aendern"},
        ],
    }
    return STATUS_ACTIONS.get(status, default)


def _firma_normalisieren(name: str) -> str:
    """H18 (#753): Firmen-String fuer den Vergleich normalisieren.

    Seit v1.7.129 (#1080) die Namensform aus `services/firmen_bezuege`,
    damit `firma_kontext` Bewerbungen, Stellen und alle anderen Quellen
    nach DERSELBEN Regel vergleicht."""
    from ..services.firmen_bezuege import namensform
    return namensform(name)


def _firma_matcht(company: str, query_norm: str) -> bool:
    """True wenn der Firmen-String zum Such-String passt — gleich, als
    Wortfolge enthalten ('Acme' in 'Acme Solutions GmbH', aber nicht
    'ki' in 'Kita') oder als Abkuerzung (#1080)."""
    from ..services.firmen_bezuege import abgleich, namensform
    return abgleich(query_norm, namensform(company)) is not None


def _firma_link(name: str) -> str:
    """Der Link ins Dashboard auf die Firmen-Ansicht (#1080)."""
    from ..services.dashboard_link import firma_link
    return firma_link(name)


def firma_kontext_daten(db, firmenname: str, logger, roh: bool = False) -> dict:
    """Der dokumentierte Stand zu einer Firma (#753, H18, #1080) - die eine Quelle fuer das Werkzeug `firma_kontext` und die
    Firmen-Ansicht im Dashboard. `roh=True` haengt die vollen Bezuege an (`_roh_bezuege`); das Werkzeug fragt sie nie."""
    query_norm = _firma_normalisieren(firmenname)
    if not query_norm:
        return {"fehler": "firmenname ist Pflicht."}

    from ..services import firmen_bezuege as _fb

    # #1080 Stufe 2: bestaetigte Schreibweisen (Firmen-Stammsatz) sowie Mutter- und Tochterfirma erweitern die Suche.
    # Ein Treffer, der nur darueber gefunden wurde, sagt es (`via`); Konzern wird gefunden, nie verschmolzen.
    stamm_aufloesung = {"firma": None, "mehrdeutig": [], "art": ""}
    suchformen = [(query_norm, "direkt")]
    try:
        from ..services import firmen_stamm as _fs
        stamm_aufloesung = _fs.aufloesen(db, firmenname)
        if stamm_aufloesung["firma"]:
            for _f, _via, _ in _fs.formen_der_gruppe(db, stamm_aufloesung["firma"]["id"]):
                if _f and all(_f != s for s, _ in suchformen):
                    suchformen.append((_f, _via))
    except Exception as exc:  # noqa: BLE001 — der Stammsatz ist eine Zugabe
        logger.debug("firma_kontext: Stammsatz nicht gelesen: %s", exc)

    def _via_von(company):
        """None = kein Treffer; sonst 'direkt', 'schreibweise', 'mutterfirma' oder 'tochterfirma' (der beste Weg)."""
        beste = None
        for form, via in suchformen:
            if _firma_matcht(company or "", form):
                rang = _fb._VIA_RANG.get(via, 1)
                if beste is None or rang < beste[0]:
                    beste = (rang, via)
        return beste[1] if beste else None

    bewerbungen = []
    for app in db.get_applications():
        rolle = None
        via = None
        for feld, name in (("company", "bewerbungsziel"),
                           ("endkunde", "endkunde"),
                           ("vermittler", "vermittler")):
            via = _via_von(app.get(feld) or "")
            if via:
                rolle = name
                break
        if not rolle:
            continue
        eintrag = {
            "bewerbung_id": (app.get("id") or "")[:8],
            "bewerbung_id_voll": app.get("id") or "",
            "titel": app.get("title"),
            "firma": app.get("company"),
            "rolle": rolle,
            "status": app.get("status"),
            "beworben_am": app.get("applied_at"),
        }
        if via != "direkt":
            eintrag["via"] = via
        for feld in ("vermittler", "endkunde"):
            if (app.get(feld) or "").strip():
                eintrag[feld] = app.get(feld)
        # Nutzerwort 25.09.2026: nicht alles hinschreiben — die
        # Timeline steht in der Bewerbung, hier steht der Weg dorthin.
        try:
            meetings = db.get_meetings_for_application(app.get("id"))
            if meetings:
                eintrag["termine"] = len(meetings)
        except Exception:
            pass
        eintrag["bereich"] = "Bewerbungen › Timeline"
        eintrag["oeffnen"] = f"bewerbung_details('{app.get('id')}')"
        eintrag["dashboard_link"] = _dashboard_link("bewerbungen", app.get("id") or "")
        bewerbungen.append(eintrag)

    # v1.7.10 (#782/C30): Repost-Verdacht direkt am aktiven Treffer —
    # der Praxis-Fall war genau hier: aktive Stelle, auf die vor
    # 10 Monaten schon beworben wurde, ohne dass es jemand sah.
    from ..services import bewerbungs_hinweis as _bh
    _apps_fuer_repost = db.get_applications()
    _texte_fuer_repost = _bh.texte_laden(_apps_fuer_repost, db)  # #1444
    aktive_stellen = []
    for j in db.get_active_jobs():
        via_st = _via_von(j.get("company", ""))
        if not via_st:
            continue
        # #1052: die Punkte wie in stellen_anzeigen, nicht der gespeicherte Rohwert.
        from ..services.punkte import fuer_gespeichert as _punkte_fg
        eintrag_st = {"hash": j.get("hash"), "titel": j.get("title"),
                      "score": _punkte_fg(db, j),
                      "gefunden_am": (j.get("found_at") or "")[:10],
                      "oeffnen": f"fit_analyse('{j.get('hash')}')"}
        if via_st != "direkt":
            eintrag_st["via"] = via_st
        try:
            _rp = _bh.fuer_stelle(j, _apps_fuer_repost, db=db,
                                  texte=_texte_fuer_repost)
            if _rp:
                eintrag_st.update(_bh.als_felder(_rp))
        except Exception:
            pass
        aktive_stellen.append(eintrag_st)
        if len(aktive_stellen) >= 15:
            break

    aussortiert = [
        j for j in (db.get_dismissed_jobs() or [])
        if _via_von(j.get("company", ""))
    ]
    gruende: dict = {}
    for j in aussortiert:
        grund = j.get("dismiss_reason") or "unbekannt"
        gruende[grund] = gruende.get(grund, 0) + 1
    # Auch eine aussortierte Stelle sagt etwas ueber die Firma —
    # welche Rollen sie ausschreibt und warum sie nicht passte.
    aussortiert_beispiele = [
        {"titel": j.get("title"), "grund": j.get("dismiss_reason"),
         "oeffnen": f"fit_analyse('{j.get('hash')}')"}
        for j in aussortiert[:8]
    ]

    # #1080: alle weiteren Quellen. Bewerbungen stehen oben schon mit
    # Termin, hier kommen nur die Rollen dazu, die dort nicht stehen.
    try:
        weitere = _fb.bezuege(db, firmenname)
    except Exception as exc:  # eine Quelle darf den Lookup nie kosten
        logger.warning("firma_kontext: Bezuege nicht ermittelbar: %s", exc)
        weitere = {"bezuege": [], "rollen": {}, "schreibweisen": [],
                   "warnungen": []}
    andere = [b for b in weitere["bezuege"] if b["quelle"] != "bewerbung"]
    erwaehnt = [b for b in weitere["bezuege"]
                if b["rolle"] == "in_notizen_erwaehnt"]
    je_rolle: dict = {}
    for b in andere:
        je_rolle.setdefault(b["rolle"], []).append(b)
    weitere_bezuege = {r: [_fb.kompakt(b) for b in liste[:_fb.MAX_JE_ROLLE]]
                       for r, liste in je_rolle.items()}
    schreibweisen = sorted(
        (set(weitere["schreibweisen"])
         | {b.get("firma") for b in bewerbungen
            if b["rolle"] == "bewerbungsziel"}
         | {j.get("company") for j in aussortiert})
        - {None, ""})

    gefunden = bool(bewerbungen or aktive_stellen or aussortiert
                    or andere or erwaehnt)
    # #1148: Bei einer erfolglosen Suche Namen nennen, die so BEGINNEN —
    # "Personal" fand "Personalservice ..." nicht. Nur Kandidaten zum
    # Nachfragen, nie Treffer: sie loesen keine Aussage und keine Warnung aus.
    aehnliche = []
    if not gefunden:
        try:
            aehnliche = _fb.aehnliche_namen(db, firmenname)
        except Exception as exc:  # noqa: BLE001
            logger.debug("firma_kontext: aehnliche Namen (#1148): %s", exc)
    # #1080 Stufe 2: der Stammsatz, falls der Name zu genau einer Firma gehoert; sonst die Namen, zwischen denen PBP nicht raet.
    stamm_antwort = {}
    _sf = stamm_aufloesung["firma"]
    if _sf:
        stamm_antwort["stammsatz"] = {
            "id": _sf["id"], "name": _sf["name"], "aliase": [a["alias"] for a in _sf["aliase"]],
            "mutterfirma": (_sf["mutterfirma"] or {}).get("name", ""),
            "tochterfirmen": [k["name"] for k in _sf["tochterfirmen"]],
            "branche": _sf["branche"], "notizen": _sf["notizen"]}
    elif stamm_aufloesung["mehrdeutig"]:
        stamm_antwort["stammsatz_mehrdeutig"] = stamm_aufloesung["mehrdeutig"]
        stamm_antwort["stammsatz_hinweis"] = (
            "Der Name passt zu mehreren Firmen im Stammsatz: " + ", ".join(stamm_aufloesung["mehrdeutig"])
            + ". Frag nach, welche gemeint ist; PBP rät hier nicht.")
    ergebnis = {
        "firma_suchbegriff": firmenname,
        "gefunden": gefunden,
        "dashboard_link": _firma_link(_sf["id"] if _sf else firmenname),
        **stamm_antwort,
        **({"aehnliche_firmen": aehnliche,
            "aehnliche_hinweis": (
                "Keine Firma dieses Namens, aber diese Namen BEGINNEN so: "
                + ", ".join(aehnliche) + ". Frag nach, ob eine davon gemeint ist — "
                "und rufe firma_kontext erst mit dem vollen Namen auf, bevor du "
                "etwas über einen Status sagst.")} if aehnliche else {}),
        "warnungen": weitere["warnungen"],
        "rollen": weitere["rollen"],
        "weitere_bezuege": weitere_bezuege,
        "in_notizen_erwaehnt": [_fb.kompakt(b) for b in erwaehnt[:_fb.MAX_JE_ROLLE]],
        "schreibweisen": schreibweisen,
        "bewerbungen": bewerbungen,
        "aktive_stellen": aktive_stellen,
        "aussortiert_anzahl": len(aussortiert),
        "aussortiert_gruende": gruende,
        "aussortiert_beispiele": aussortiert_beispiele,
        "hinweis": (
            "WICHTIG (#757): Aussortier-Gruende gelten je STELLE, nicht "
            "für die Firma insgesamt — dieselbe Firma kann passende und "
            "unpassende Rollen ausschreiben. Jeder Treffer nennt seine "
            "ROLLE (#1080): ein früherer Arbeitgeber oder Projektkunde "
            "ist kein Bewerbungsstand. `abgleich: abkürzung` ist der "
            "schwächste Namensabgleich — dort vor einer Aussage "
            "nachfragen, ob dieselbe Firma gemeint ist."
        ) if gefunden else (
            "Kein dokumentierter Kontakt mit dieser Firma in PBP — weder "
            "Bewerbungen, Stellen, Lebenslauf, Kontakte, Anfragen noch "
            "Recherchen. Wenn du (Claude) etwas anderes "
            "'weisst', stammt es NICHT aus PBP und gehört nicht in eine "
            "Status-Aussage. Auch alternative Schreibweisen prüfen."
        ),
    }
    if roh:
        # Fuer das Dashboard (Firmen-Ansicht): die vollen Bezuege samt Datum, nicht nur die Verweise. Nie Teil der MCP-Antwort.
        ergebnis["_roh_bezuege"] = weitere["bezuege"]
    return ergebnis


def register(mcp, db, logger):
    """Registriert Bewerbungs-Tools."""
    from . import time_tool

    @mcp.tool()
    def firma_kontext(firmenname: str) -> dict:
        """Kompletter dokumentierter Stand zu einer Firma in EINEM Aufruf (#753, H18).

        ⛔ PFLICHT-LOOKUP: Sobald ein Firmenname mit einer WERTUNG fällt
        ("kenne ich", "war abgesagt", "läuft noch", "da hatte ich ein
        Interview", auch beiläufig in einem Fallback-Vorschlag), rufe
        ZUERST dieses Tool auf und antworte NUR auf Basis des Ergebnisses.
        Nie Firmen-Status, Interview-Verlauf oder Absagen aus dem
        Gedächtnis behaupten — PBP hält die dokumentierte Wahrheit.

        Liefert: alle Bewerbungen (Titel, Status, Datum, Termine) — auch
        die, bei denen die Firma Vermittler oder Endkunde ist —, aktive
        Stellen, Aussortier-Historie mit Gründen und seit #1080 jede
        andere Stelle im Bestand, an der die Firma vorkommt, mit ihrer
        ROLLE: früherer/aktueller Arbeitgeber, Projektkunde, Kontakt,
        Anfrage, Korrespondenz, Recherche, Blacklist.

        Jeder Treffer ist ein VERWEIS, kein Volltext: eine Zeile, der
        Bereich im Dashboard und `oeffnen` — der Aufruf, der die Details
        zeigt (Timeline der Bewerbung, Station im Lebenslauf, Stelle samt
        Aussortier-Grund, Kontakt, Dokument). Nur nachladen, was die
        Frage wirklich braucht.

        ⛔ `warnungen` zuerst lesen: eine laufende Vorstellung über einen
        Vermittler heisst, dass eine direkte Bewerbung oder ein zweiter
        Vermittler eine Doppelvorstellung wäre.

        Args:
            firmenname: Name der Firma (ein Namensteil reicht — 'Acme'
                findet 'Acme Solutions GmbH'; Rechtsform, Umlaute und
                Abkürzungen werden abgeglichen).
        """
        return firma_kontext_daten(db, firmenname, logger)

    @mcp.tool()
    def firmen_bestand_pruefen() -> dict:
        """Wo Firmennamen im Bestand auseinanderlaufen — nur lesend (#1080).

        Nennt zwei Dinge, die `firma_kontext` ungenauer machen:

        * **Schreibweisen**: Namen aus Bewerbungen, Lebenslauf, Kontakten
          und Projekten, die dieselbe Firma sind, aber verschieden
          geschrieben stehen (Rechtsform, Umlaut, Bindestrich).
        * **Endkunde nur in den Notizen**: Bewerbungen über einen
          Vermittler ohne eingetragenen Endkunden, deren Notizen eine
          bekannte Firma nennen. Ohne den Eintrag erkennt PBP keine
          Doppelvorstellung bei diesem Endkunden.

        Ändert nichts. Einen Endkunden trägt der Mensch mit
        `bewerbung_bearbeiten(bewerbung_id, endkunde=...)` nach — ob eine
        genannte Firma der Endkunde ist, entscheidet er, nicht PBP.
        """
        from ..services import firmen_bezuege as _fb
        return _fb.bestandsbericht(db)

    @mcp.tool()
    @time_tool(logger, "bewerbung_event_datum_setzen")
    def bewerbung_event_datum_setzen(
        event_id: int,
        neues_datum: str,
        bewerbung_id: str = "",
    ) -> dict:
        """v1.7.0-beta.60 (#631): Korrigiert das Datum eines Status-Wechsel-Events.

        Use Case: User hat den Status erst später eingetragen als die
        eigentliche Änderung passiert ist (z.B. heute 'abgelehnt' geklickt,
        aber Absage kam am 2026-04-15). Mit diesem Tool lässt sich das
        Event-Datum nachträglich korrigieren — Statistik (Reaktionszeit etc)
        wird damit korrekt.

        Args:
            event_id: ID des Events (steht in `bewerbung_details` unter
                `timeline` als `event_id`)
            neues_datum: YYYY-MM-DD oder DD.MM.YYYY oder ISO-Timestamp
            bewerbung_id: Optional — Cross-Profile-Schutz (wenn gesetzt, muss
                der Event zur angegebenen Bewerbung gehören)
        """
        result = db.update_application_event_date(
            event_id=event_id,
            new_date=neues_datum,
            app_id=(bewerbung_id or None),
        )
        return result

    @mcp.tool()
    @time_tool(logger, "bewerbung_erstellen")
    def bewerbung_erstellen(
        title: str,
        company: str,
        url: str = "",
        job_hash: str = "",
        status: str = "beworben",
        applied_at: str = "",
        notes: str = "",
        bewerbungsart: str = "mit_dokumenten",
        lebenslauf_variante: str = "standard",
        ansprechpartner: str = "",
        kontakt_email: str = "",
        portal_name: str = "",
        bereits_beworben: bool = True,
        stellenbeschreibung: str = "",
        endkunde: str = "",
        force: bool = False,
        datum_bestaetigt: bool = False,
    ) -> dict:
        """Erstellt eine neue Bewerbung (manuell oder aus einer gefundenen Stelle).

        EINSTIEGSFRAGE (#170): Frage den User zuerst:
        "Hast du dich bereits beworben, oder möchtest du dich bewerben?"
        - Bereits beworben (bereits_beworben=True): Status 'beworben', Datum erfassen
        - Will mich bewerben (bereits_beworben=False): Status 'in_vorbereitung',
          direkt in Bewerbungsdetails mit nächsten Schritten

        Args:
            title: Stellentitel
            company: Firmenname
            url: Link zur Stellenanzeige
            job_hash: Optional: Hash einer gefundenen Stelle
            status: in_vorbereitung, offen, beworben, eingangsbestaetigung, interview, zweitgespraech, interview_abgeschlossen, angebot, angenommen, abgelehnt, zurueckgezogen, abgelaufen
            applied_at: Bewerbungsdatum (YYYY-MM-DD, Standard: heute)
            notes: Notizen
            bewerbungsart: mit_dokumenten, elektronisch, ueber_portal
            lebenslauf_variante: standard, angepasst, keiner
            ansprechpartner: Name des Ansprechpartners
            kontakt_email: E-Mail des Ansprechpartners
            portal_name: Name des Portals (bei bewerbungsart=ueber_portal)
            bereits_beworben: True = schon beworben (Standard), False = will mich bewerben (#170)
            stellenbeschreibung: Optional: Vollständige Stellenbeschreibung (#172) — wird automatisch gespeichert
            endkunde: Optional (#710): Endkunde bei Vermittler-Engagements
                (company = Vermittler). Bei gesetztem Endkunden vergleicht die
                Duplikat-Erkennung company+endkunde statt nur company+title —
                mehrere Engagements über denselben Vermittler sind dann
                getrennt erfassbar.
            force: True überstimmt die Duplikat-Erkennung bewusst (#709) —
                nutzen wenn es wirklich eine eigene, neue Bewerbung ist.
            datum_bestaetigt: True, wenn der Mensch ein ungewöhnliches Datum bestätigt hat.
        """
        # #170: Wenn der User sich noch nicht beworben hat → in_vorbereitung
        # #506: Aber NUR, wenn der Aufrufer keinen expliziten Status gesetzt hat.
        if not bereits_beworben and status == "beworben":
            status = "in_vorbereitung"

        # v1.7.0-beta.20: Schutzgitter gegen Recruiter-Anfragen-Missbrauch.
        # Vorher gab es einen Workaround: bewerbung_erstellen(bereits_beworben=False,
        # status="zurueckgezogen") fuer Inbound-Anfragen, die nie eine Bewerbung waren.
        # Das verfaelscht die Statistik (Quoten zaehlen das als "submitted").
        # Jetzt: blockieren mit Hinweis auf das richtige Tool.
        if not bereits_beworben and status in ("zurueckgezogen", "abgelehnt"):
            return {
                "fehler": (
                    "Eine Inbound-Ablehnung gehört nicht in die Bewerbungs-Tabelle. "
                    "Sie würde deine Bewerbungs-Statistik verfälschen "
                    "(Quoten zählen sie als 'submitted')."
                ),
                "vorschlag_tool": "recruiter_anfrage_ablehnen",
                "vorschlag_aufruf": (
                    f"recruiter_anfrage_ablehnen(firma=\"{company}\", "
                    f"titel=\"{title}\", grund=\"<dein-grund>\")"
                ),
                "begruendung": (
                    "Bei Recruiter-Anfragen ohne Bewerbung wird KEIN "
                    "applications-Eintrag angelegt. Stattdessen wird die "
                    "Stelle in der jobs-Tabelle als ausgemustert markiert "
                    "(is_active=0 mit dismiss_reason). Dadurch bleibt die "
                    "Markt-Beobachtung erhalten ohne deine Track-Record-"
                    "Statistik zu verfälschen."
                ),
            }

        # #1094: Dublettenpruefung, Snapshot, Kontakt, aussortierte Stelle
        # und Erinnerung stehen im Lebenszyklus-Dienst — dieselben Regeln
        # fuer diesen Weg und fuer den Dialog im Dashboard.
        from ..services import bewerbung_lebenszyklus as _lz
        erg = _lz.anlegen(db, {
            "title": title, "company": company, "url": url,
            "job_hash": job_hash, "status": status, "applied_at": applied_at,
            "notes": notes, "bewerbungsart": bewerbungsart,
            "lebenslauf_variante": lebenslauf_variante,
            "ansprechpartner": ansprechpartner, "kontakt_email": kontakt_email,
            "portal_name": portal_name, "stellenbeschreibung": stellenbeschreibung,
            "endkunde": endkunde, "datum_bestaetigt": datum_bestaetigt,
        }, force=force)
        if not erg["ok"]:
            if erg["grund"] == "datum":  # #1339: nachfragen, nicht still speichern
                return {"status": "rueckfrage", "rueckfrage_datum": erg["rueckfrage_datum"],
                        "naechster_schritt": "Den Menschen fragen. Stimmt das Datum: dasselbe mit datum_bestaetigt=True."}
            if erg["grund"] != "duplikat":
                return {k: v for k, v in erg.items() if k in ("fehler", "vorschlag_status")}
            antwort = {
                "status": "duplikat",
                "match_typ": erg["match_typ"],
                "bestehende_bewerbung_id": erg["bestehende_bewerbung_id"],
                "bestehend_firma": erg["bestehend_firma"],
                "bestehend_titel": erg["bestehend_titel"],
            }
            if erg["match_typ"] == "exakt":
                antwort["nachricht"] = (
                    f"Es gibt bereits eine Bewerbung bei {company} für '{title}' "
                    f"(Status: {erg['bestehend_status'] or '?'}). "
                    "Nutze bewerbung_bearbeiten() um diese zu aktualisieren — "
                    "oder force=True, wenn es wirklich eine neue, eigene Bewerbung ist.")
            elif erg["match_typ"] == "fuzzy_firma_titel":
                antwort["nachricht"] = (
                    f"Ähnliche Bewerbung gefunden: '{erg['bestehend_titel']}' bei "
                    f"{erg['bestehend_firma']} (Status: {erg['bestehend_status'] or '?'}). "
                    "Vermutlich Vermittler/Endkunde-Beziehung oder Titelvariante. "
                    "Falls neue Bewerbung trotzdem gewuenscht: force=True setzen — "
                    "bei Vermittler-Engagements zusätzlich endkunde='...' angeben, "
                    "dann unterscheidet die Duplikat-Erkennung künftig selbst.")
            else:
                antwort["nachricht"] = (
                    "Identischer Ansprechpartner/Email + ähnlicher Titel: "
                    f"'{erg['bestehend_titel']}' bei {erg['bestehend_firma']} "
                    f"(Status: {erg['bestehend_status'] or '?'}). "
                    "Sehr wahrscheinlich Duplikat. Falls doch eigenstaendig: force=True.")
            return antwort
        aid = erg["id"]
        effective_hash = erg["job_hash"]
        kontakt_befund = erg["kontakt"]
        auto_followup_id = erg["auto_follow_up_id"]
        default_days = erg["nachfass_tage"]

        result = {
            "status": "erstellt",
            "bewerbung_id": aid[:8],
            "bewerbung_id_voll": aid,
            "job_hash": _kurz(effective_hash) or None,
            "bewerbungsstatus": status,
            "nachricht": f"Bewerbung bei {company} für '{title}' erfasst.",
        }
        if auto_followup_id:
            result["auto_follow_up"] = {"id": auto_followup_id, "tage": default_days}
        if erg.get("stellen_notizen_uebernommen"):  # #1316
            result["stellen_notizen_uebernommen"] = erg["stellen_notizen_uebernommen"]
        # #931: der Nennwert fuers Gespraech steht VOR dem Termin fest,
        # statt im Gespraech gebildet zu werden. Nur ein Vorschlag —
        # was tatsaechlich genannt wird, entscheidet der Mensch je
        # Vorgang, und zwar mit `bewerbung_bearbeiten`. `gehaltsvorstellung`
        # gibt es an DIESEM Werkzeug bewusst nicht: beim Erfassen steht
        # die Zahl meist noch nicht fest.
        try:
            from ..services import nennwerte as _nw
            _stellenart = ""
            if effective_hash:
                _j = db.get_job(effective_hash) or {}
                _stellenart = _j.get("employment_type") or ""
            _vorschlag = _nw.vorbelegung(db, _stellenart)
            if _vorschlag:
                result["gehaltsvorstellung_vorschlag"] = _vorschlag
        except Exception as _exc:  # pragma: no cover
            logger.debug("Nennwert-Vorbelegung (#931): %s", _exc)
        # #1011: den Befund melden. Ein Rueckgabewert, den niemand liest,
        # ist dasselbe wie kein Rueckgabewert (#997) — und wer nicht
        # erfaehrt, dass ein Kontakt entstanden ist, legt ihn ein
        # zweites Mal an.
        if kontakt_befund and kontakt_befund.get("status") in ("angelegt", "vorhanden"):
            result["kontakt"] = kontakt_befund
            if kontakt_befund["status"] == "angelegt":
                result["nachricht"] += (
                    f" Ansprechpartner '{kontakt_befund['name']}' als Kontakt "
                    "angelegt — ab jetzt hängt die Historie an ihm.")

        # #766: Anker-Pruefung am Uebergang Stelle -> Bewerbung. Die eigentliche
        # Gefahr ist nicht die fehlende URL, sondern dass Anschreiben und CV
        # gegen eine Zusammenfassung optimiert werden statt gegen die echte
        # Ausschreibung — ohne dass jemand die Anzeige je gesehen hat.
        # Bewusst KEIN Block: die Bewerbung ist bereits erfasst, das Verwerfen
        # der Eingaben waere schlimmer als der fehlende Anker.
        try:
            from ..services.stellen_anker import anker_status
            _job_fuer_anker = db.get_job(effective_hash) if effective_hash else None
            if _job_fuer_anker:
                _anker = anker_status(db, _job_fuer_anker)
                # Ansprechpartner auf Bewerbungsebene zaehlt als Kontakt-Anker
                # (bei Vermittler-Stellen oft das Einzige, was es gibt).
                if not _anker["hat_anker"] and (ansprechpartner or kontakt_email):
                    _anker = {"hat_anker": True, "anker": ["kontakt"],
                              "url_art": _anker["url_art"]}
                result["anker"] = _anker["anker"]
                if not _anker["hat_anker"]:
                    result["anker_warnung"] = (
                        "Zu dieser Bewerbung gibt es KEINE nachvollziehbare "
                        "Ausschreibung (weder Detail-URL noch Dokument noch "
                        "Ansprechpartner)."
                        + (" Die hinterlegte URL ist eine Suchergebnis-Seite."
                           if _anker["url_art"] == "suche" else "")
                        + " Unterlagen jetzt zu erstellen hiesse, sie gegen "
                        "eine Zusammenfassung zu optimieren statt gegen die "
                        "echten Anforderungen."
                    )
                    result["anker_naechster_schritt"] = (
                        "ZUERST die Anzeige beschaffen: Original-Link per "
                        f"stelle_bearbeiten('{_kurz(effective_hash)}', url=...) "
                        "nachtragen und stellenbeschreibung_nachladen() "
                        "aufrufen, oder die Anzeige als Dokument hochladen, "
                        "oder den Ansprechpartner per bewerbung_bearbeiten() "
                        "erfassen. Dann prüfen, ob die Stelle noch aktiv ist "
                        "— erst danach Anschreiben und Lebenslauf."
                    )
        except Exception:
            pass  # Anker-Pruefung darf das Anlegen nie kippen

        # #170: Bei in_vorbereitung direkt die nächsten Schritte zeigen
        if status == "in_vorbereitung":
            # #1387: ein Weg mit Details und Statuswechsel - der Stand
            # (Bewertung, Unterlagen, Nachfass) streicht Erledigtes.
            from ..services import bewerbung_stand as _stand_neu
            result["nächste_schritte"] = _stand_neu.aktionen_zum_status(
                db, aid, "in_vorbereitung", _get_context_actions("in_vorbereitung"))
            result["nachricht"] += (
                " Status: in_vorbereitung — Nutze bewerbung_details() um die "
                "Bewerbung zu öffnen und die Vorbereitung zu starten."
            )
        else:
            result["nachricht"] += f" ({bewerbungsart})"
        # #1368: ein abschliessendes Werkzeug nennt den naechsten Schritt (Waechter: nutzerfuehrung.ABSCHLIESSENDE_WERKZEUGE).
        result["naechster_schritt"] = (
            f"Die Bewerbung öffnen: bewerbung_details('{aid[:8]}') — dort stehen die nächsten Schritte "
            "(Unterlagen, Nachfassen); im Dashboard: " + _dashboard_link("bewerbungen", aid))

        return result

    @mcp.tool()
    @time_tool(logger, "bewerbung_status_aendern")
    def bewerbung_status_aendern(
        bewerbung_id: str,
        neuer_status: _Annotated[str, _Field(description=_STATUS_TEXT)],
        notizen: str = "",
        ablehnungsgrund: str = "",
        auto_follow_up: bool = True,
    ) -> dict:
        """Ändert den Status einer Bewerbung (Bewerbungsstatus ändern/aktualisieren).

        Auch findbar als: status ändern, bewerbung aktualisieren, application status update,
        interview eingetragen, absage melden, angebot erhalten, zurückgezogen.

        Status-Journey (#170):
        in_vorbereitung -> beworben -> eingangsbestaetigung -> interview -> zweitgespraech -> interview_abgeschlossen -> angebot -> angenommen
        (von jedem Status auch: abgelehnt, zurueckgezogen)

        Args:
            bewerbung_id: ID der Bewerbung
            neuer_status: einer aus services/bewerbung_status.ALLE (die Beschreibung im
                Schema kommt von dort, #1419 B5).
            notizen: Optionale Notizen zum Statuswechsel
            ablehnungsgrund: Grund der Ablehnung (nur bei status=abgelehnt). Wird für Musteranalyse gespeichert.
            auto_follow_up: Default True. Wenn False, wird beim Wechsel auf
                'beworben' kein automatischer Nachfass-Follow-up nach 7 Tagen
                angelegt (#522). Sinnvoll wenn der Recruiter ausdrücklich
                zugesagt hat sich zu melden.
        """
        # #695: Typ-Pruefung am Tool-Eingang — gleiches Muster wie
        # bewerbung_details (#505). DOC-/JOB-IDs fliegen sofort raus.
        from ..services.typed_ids import validate_id, IdKind, TypedIdMismatch
        try:
            bewerbung_id = validate_id(IdKind.APPLICATION, bewerbung_id)
        except TypedIdMismatch as e:
            return {"fehler": str(e),
                    "hinweis": "Du hast eine ID des falschen Typs übergeben. "
                               "Bewerbungs-IDs haben das Präfix 'APP-'."}

        # #1094: der Wechsel und seine Folgen (Datum, Stelle, Erinnerung,
        # Dokumente) laufen ueber den Lebenszyklus-Dienst — derselbe Weg
        # wie das Auswahlfeld im Dashboard.
        from ..services import bewerbung_lebenszyklus as _lz
        from ..services import bewerbung_stand as _stand_modul
        erg = _lz.status_wechseln(db, bewerbung_id, neuer_status, notizen,
                                  ablehnungsgrund, auto_follow_up=auto_follow_up)
        if not erg["ok"]:
            if erg["grund"] == "nicht_gefunden":
                return {"fehler": "Bewerbung nicht gefunden. "
                                  "Prüfe die ID mit bewerbungen_anzeigen()."}
            return {k: v for k, v in erg.items() if k in ("fehler", "vorschlag_status")}
        auto_followup_id = erg["auto_follow_up_id"]
        default_days = erg["nachfass_tage"]
        applied_at_nachgetragen = erg["applied_at_nachgetragen"]
        veraltet_docs = [d["id"] for d in erg["dokumente_veraltet"]]
        pending_after = [fu for fu in db.get_pending_follow_ups()
                         if fu.get("application_id") == bewerbung_id]
        dismissed_followups = len(erg["geschlossen"])
        result = {
            "status": "aktualisiert",
            "neuer_status": neuer_status,
            # #1342: zeitbewusst — bei "Interview" liegt der Termin oft noch
            # vor uns (Einladung gemeldet); "Du hattest ein Interview" waere falsch.
            "nächste_aktionen": _stand_modul.aktionen_zum_status(
                db, bewerbung_id, neuer_status, _get_context_actions(neuer_status)),
        }
        if applied_at_nachgetragen:
            result["applied_at_nachgetragen"] = applied_at_nachgetragen
            result["applied_at_hinweis"] = (
                f"applied_at war leer und wurde auf "
                f"{applied_at_nachgetragen['datum']} gesetzt "
                f"({applied_at_nachgetragen['quelle']}) — sonst fällt die "
                "Bewerbung aus der Statistik. Bei Bedarf mit "
                "bewerbung_bearbeiten(applied_at=...) korrigieren."
            )
        # v1.7.10 (#782/C30): Absage ohne Grund ist bei einem spaeteren
        # Repost ein Blindflug — Rueckfrage, kein Zwang.
        if neuer_status == "abgelehnt" and not (ablehnungsgrund or "").strip():
            result["rueckfrage_ablehnungsgrund"] = (
                "Kein Ablehnungsgrund angegeben. Frag den Nutzer kurz: Gab es "
                "ein Absageschreiben oder eine Begruendung? Nachtragen mit "
                "bewerbung_bearbeiten(bewerbung_id, ablehnungsgrund='...') — "
                "nur dieses Feld liest die Musteranalyse. Hintergrund: "
                "Taucht die Stelle als Repost wieder auf, lässt sich ohne "
                "Grund nicht beurteilen, ob die alte Hürde noch steht."
            )
        if neuer_status == "arbeitgeber_ausgefallen":
            result["hinweis"] = (
                "Status 'arbeitgeber_ausgefallen' gesetzt: zählt NICHT als "
                "Rückzug (withdrawal_rate) und NICHT als Absage. Ein vorher "
                "erreichtes Angebot bleibt in der offer_rate erhalten."
            )
        if veraltet_docs:
            # #657 E16: Auto-Veralten-Hook hat Docs gekippt
            result["dokumente_veraltet"] = {
                "anzahl": len(veraltet_docs),
                "ids": veraltet_docs,
                "hinweis": (
                    "Mit der Bewerbung verknüpfte Dokumente wurden auf "
                    "lifecycle=veraltet gesetzt (DB-only, Dateien unberührt). "
                    "Reversibel über dokument_reaktivieren."
                ),
            }
        if auto_followup_id:
            result["auto_follow_up"] = {
                "id": auto_followup_id,
                "hinweis": f"Nachfass-Erinnerung in {default_days} Tagen automatisch gesetzt. Mit follow_up_erledigen/follow_up_hinfaellig abschliessbar.",
            }
        if dismissed_followups:
            result["follow_ups_geschlossen"] = dismissed_followups
        if neuer_status == "interview_abgeschlossen" and pending_after:
            # juengster offener Follow-up ist der automatisch angelegte
            latest = max(pending_after, key=lambda f: f.get("created_at") or "")
            result["nachfrage_follow_up"] = {
                "id": latest.get("id"),
                "scheduled_date": latest.get("scheduled_date"),
                "hinweis": "Nachfrage-Follow-up automatisch gemäss Einstellung angelegt.",
            }
        if neuer_status == "abgelehnt":
            actions = _get_context_actions("abgelehnt")
            result["motivation"] = actions.get("motivation", "")
            result["hinweis"] = "Nutze ablehnungs_muster() um Ablehnungsmuster zu analysieren und daraus zu lernen."
        elif neuer_status == "angenommen":
            result["nachricht"] = "Herzlichen Glückwunsch! Du hast es geschafft!"
            result["naechste_schritte"] = (
                "Übernimm die neue Position mit position_aus_bewerbung_uebernehmen, "
                "trage das verhandelte Gehalt via bewerbung_bearbeiten(final_salary=...) ein "
                "und ziehe offene Parallel-Bewerbungen zurück."
            )
        return result

    @mcp.tool()
    def bewerbungen_anzeigen(
        status_filter: str = "",
        archiv: bool = False,
        stellenart: str = "",
        sortierung: str = "datum",
    ) -> dict:
        """Zeigt erfasste Bewerbungen mit Status und Timeline.

        Standardmäßig werden zurückgezogene, abgelehnte und abgelaufene Bewerbungen
        ausgeblendet. Setze archiv=True um sie zu sehen.

        Args:
            status_filter: Optional: Nur Bewerbungen mit diesem Status
                (offen, in_vorbereitung, beworben, eingangsbestaetigung, interview,
                 zweitgespraech, interview_abgeschlossen, angebot, angenommen,
                 abgelehnt, zurueckgezogen, abgelaufen, arbeitgeber_ausgefallen).
                Groß-/Kleinschreibung und Umlaute sind egal; ein Wort, das kein
                Status ist, wird mit der Liste der gültigen beantwortet.
            archiv: True = auch abgelehnte/zurückgezogene/abgelaufene zeigen (Standard: False)
            stellenart: Optional: Filter nach Stellenart (festanstellung, freelance, etc.)
            sortierung: datum (Standard), firma, status, score
        """
        # v1.7.147 (#1146): Ein Filterwert, den es nicht gibt, war bisher eine
        # leere Liste — und eine leere Liste hiess "Noch keine Bewerbungen
        # erfasst. Erstelle eine neue". Wer viele Bewerbungen hat, hoerte
        # "du hast noch keine" (Risiko doppelter Eintraege). Jetzt: Status
        # normalisieren, unbekannte Werte mit den gueltigen beantworten, und
        # bei einem Filter ohne Treffer nie "noch keine" sagen.
        status_filter = (status_filter or "").strip()
        status_gesucht = None
        if status_filter:
            status_gesucht = _bewerbung_status.status_aus_text(status_filter)
            if status_gesucht is None:
                antwort = {
                    "fehler": f"Einen Status „{status_filter}“ gibt es nicht.",
                    "gueltige_status": list(_bewerbung_status.ALLE),
                    "hinweis": ("Ohne status_filter zeigt bewerbungen_anzeigen() "
                                "alle laufenden Bewerbungen, mit archiv=True auch "
                                "die abgeschlossenen."),
                }
                vorschlag = _bewerbung_status.vorschlag_fuer(status_filter)
                if vorschlag:
                    antwort["vorschlag_status"] = vorschlag
                    antwort["hinweis"] = (
                        f"Meinst du „{vorschlag}“? Dann bewerbungen_anzeigen("
                        f"status_filter=\"{vorschlag}\"). Ohne status_filter "
                        "kommen alle laufenden Bewerbungen.")
                return antwort
        apps = db.get_applications(status_gesucht)

        # #182: Archivierte Bewerbungen standardmäßig ausblenden
        ARCHIVE_STATUSES = set(_bewerbung_status.ARCHIV)
        if not archiv and not status_gesucht:
            aktive = [a for a in apps if a.get("status") not in ARCHIVE_STATUSES]
            archivierte_count = len(apps) - len(aktive)
            apps = aktive
        else:
            archivierte_count = 0

        # Stellenart-Filter (#182)
        if stellenart:
            apps = [a for a in apps if (a.get("employment_type") or "").lower() == stellenart.lower()]

        if not apps and (status_gesucht or stellenart):
            gesamt_liste = db.get_applications()
            if gesamt_liste:
                filter_woerter = []
                if status_gesucht:
                    filter_woerter.append(f"Status „{status_gesucht}“")
                if stellenart:
                    filter_woerter.append(f"Stellenart „{stellenart}“")
                antwort = {
                    "anzahl": 0,
                    "gesamt": len(gesamt_liste),
                    "nachricht": (
                        f"Keine Bewerbung für diesen Filter ({', '.join(filter_woerter)}) — "
                        f"du hast {len(gesamt_liste)} Bewerbung(en) insgesamt. "
                        "Das ist ein Filter ohne Treffer, kein leerer Bestand."),
                    "naechster_schritt": (
                        "Ohne Filter zeigt bewerbungen_anzeigen() alle "
                        "laufenden Bewerbungen; archiv=True auch die "
                        "abgeschlossenen."),
                }
                if stellenart:
                    antwort["stellenarten_im_bestand"] = sorted(
                        {(a.get("employment_type") or "").lower()
                         for a in gesamt_liste if a.get("employment_type")})
                if archivierte_count:
                    antwort["archiv_hinweis"] = (
                        f"{archivierte_count} abgeschlossene Bewerbungen sind "
                        "ausgeblendet. Zeige sie mit archiv=True.")
                return antwort

        if not apps and archivierte_count:
            # D49 (#1087 G8): nur Abgeschlossenes ist nicht "nichts". Wer
            # bisher nur Absagen hat, hoerte "Noch keine Bewerbungen
            # erfasst" — sachlich falsch, entmutigend, und es droht, dass
            # dieselben Bewerbungen ein zweites Mal angelegt werden.
            return {
                "anzahl": 0,
                "archiviert": archivierte_count,
                "nachricht": (
                    f"Keine laufenden Bewerbungen — {archivierte_count} "
                    f"abgeschlossene (abgesagt, zurueckgezogen oder "
                    f"abgelaufen). Anzeigen mit bewerbungen_anzeigen("
                    f"archiv=True)."),
                "naechster_schritt": (
                    "Aus den Absagen lernen: Prompt 'ablehnungs_coaching' "
                    "oder ablehnungs_muster(). Neue Stellen finden: "
                    "stellen_anzeigen() oder jobsuche_starten()."),
            }
        if not apps:
            return {
                "anzahl": 0,
                "nachricht": "Noch keine Bewerbungen erfasst. "
                             "Erstelle eine neue Bewerbung mit bewerbung_erstellen() oder "
                             "nutze den Prompt 'bewerbung_schreiben' für eine geführte Bewerbung."
            }

        formatted = []
        for a in apps:
            entry = {
                "id": a["id"][:8],  # #171: Kurz-ID für schnelle Referenz
                "id_voll": a["id"],
                "titel": a.get("title", ""),
                "firma": a.get("company", ""),
                "status": a.get("status", ""),
                "bewerbungsart": a.get("bewerbungsart", ""),
                "datum": a.get("applied_at", ""),
                "events": len(a.get("events", [])),
                # H31 (#1087 G13): der Weg zurueck ins Dashboard.
                "dashboard_link": _dashboard_link("bewerbungen", a["id"]),
            }
            if a.get("job_hash"):
                entry["stellen_id"] = _kurz(a["job_hash"])  # #171
            if a.get("ansprechpartner"):
                entry["ansprechpartner"] = a["ansprechpartner"]
            if a.get("kontakt_email"):
                entry["kontakt_email"] = a["kontakt_email"]
            if a.get("notes"):
                entry["notizen"] = a["notes"][:200]
            # #170: Fortschritts-Tracking bei in_vorbereitung
            if a.get("status") == "in_vorbereitung":
                events = a.get("events", [])
                done_steps = set()
                for e in events:
                    note = (e.get("notes") or "").lower()
                    if "fit-analyse" in note or "fit_analyse" in note:
                        done_steps.add("fit_analyse")
                    if "lebenslauf" in note or "cv" in note:
                        done_steps.add("cv")
                    if "anschreiben" in note:
                        done_steps.add("anschreiben")
                    if "skill-gap" in note or "skill_gap" in note:
                        done_steps.add("skill_gap")
                entry["vorbereitung_fortschritt"] = {
                    "erledigt": len(done_steps),
                    "gesamt": 5,
                    "schritte": list(done_steps),
                }
            formatted.append(entry)

        # #182: Sortierung
        if sortierung == "firma":
            formatted.sort(key=lambda x: x.get("firma", "").lower())
        elif sortierung == "status":
            status_order = ["in_vorbereitung", "beworben", "eingangsbestaetigung",
                            "interview", "zweitgespraech", "interview_abgeschlossen",
                            "angebot", "angenommen",
                            "offen", "abgelehnt", "zurueckgezogen", "abgelaufen",
                            "arbeitgeber_ausgefallen"]
            formatted.sort(key=lambda x: (
                status_order.index(x.get("status", "offen"))
                if x.get("status") in status_order else 99
            ))
        else:  # datum (default) — neueste zuerst
            formatted.sort(key=lambda x: x.get("datum", ""), reverse=True)

        stats = db.get_statistics()
        result = {
            "anzahl": len(formatted),
            "bewerbungen": formatted,
            "statistik": {
                "gesamt": stats.get("total_applications", 0),
                "nach_status": stats.get("applications_by_status", {}),
                "interview_rate": stats.get("interview_rate", 0),
            },
            "hinweis": "Nutze bewerbung_status_aendern(id, status, notizen) um den Status zu aktualisieren."
        }
        # #182: Archiv-Hinweis wenn Bewerbungen ausgeblendet
        if archivierte_count > 0:
            result["archiv_hinweis"] = (
                f"{archivierte_count} archivierte Bewerbungen ausgeblendet "
                "(abgelehnt/zurueckgezogen/abgelaufen). Zeige mit archiv=True."
            )
        return result

    @mcp.tool()
    def bewerbung_loeschen(bewerbung_id: str, bestaetigung: bool = False) -> dict:
        """Löscht eine Bewerbung und alles, was an ihr hängt.

        Timeline, Nachfassungen, Aufgaben, Termine, Kosten, Recherchen und
        Verknüpfungen werden gelöscht; Dokumente, Mails, Dokumentversionen
        und Referenzen bleiben und verlieren nur den Bezug. Der erste
        Aufruf ohne bestaetigung zeigt vorher, was mit wie vielen Zeilen
        geschieht.

        ACHTUNG: Diese Aktion kann nicht rückgängig gemacht werden!

        Args:
            bewerbung_id: ID der Bewerbung
            bestaetigung: Muss True sein um die Löschung zu bestätigen
        """
        from ..services import abhaengige_zeilen
        app = _pg.bewerbung_des_aktiven_profils(db, bewerbung_id)
        if not app:
            return {"fehler": "Bewerbung nicht gefunden."}
        if not bestaetigung:
            vorschau = db.delete_application(bewerbung_id, dry_run=True)
            return {
                "status": "bestaetigung_erforderlich",
                "bewerbung": f"{app.get('title', '')} bei {app.get('company', '')}",
                "folgen": abhaengige_zeilen.klartext(vorschau),
                "geloescht": vorschau["geloescht"],
                "geloest": vorschau["geloest"],
                "hinweis": "Setze bestaetigung=True um die Bewerbung unwiderruflich zu löschen."
            }
        title = app.get("title", "")
        company = app.get("company", "")
        befund = db.delete_application(bewerbung_id)
        return {
            "status": "gelöscht",
            "nachricht": f"Bewerbung '{title}' bei {company} wurde gelöscht.",
            "folgen": abhaengige_zeilen.klartext(befund).replace(
                "Löscht", "Gelöscht:", 1).replace("; löst", "; gelöst:", 1),
            "geloescht": befund["geloescht"],
            "geloest": befund["geloest"],
        }

    @mcp.tool()
    @time_tool(logger, "bewerbung_bearbeiten")
    def bewerbung_bearbeiten(
        bewerbung_id: str,
        title: str = "",
        company: str = "",
        url: str = "",
        notes: str = "",
        ansprechpartner: str = "",
        kontakt_email: str = "",
        portal_name: str = "",
        bewerbungsart: str = "",
        employment_type: str = "",
        source: str = "",
        vermittler: str = "",
        endkunde: str = "",
        cover_letter_path: str = "",
        cv_path: str = "",
        gehaltsvorstellung: str = "",
        final_salary: str = "",
        applied_at: str = "",
        stellenbeschreibung_original: str = "",
        notizen_ersetzen: bool = False,
        ablehnungsgrund: str = "",
        datum_bestaetigt: bool = False,
    ) -> dict:
        """Bearbeitet eine bestehende Bewerbung (Felder nachträglich ändern/ergänzen).

        Nur die angegebenen Felder werden geändert, leere Felder bleiben unverändert.

        STRIKTE FELDTRENNUNG (v1.7.0-beta.32 / #588):
        - `stellenbeschreibung_original` = wortgetreuer Originalwortlaut
          der Stellenanzeige (read-mostly). Hier KEINE Notizen, keine
          Recherche, kein Vermittler-Kontext. Wird in `description_snapshot`
          gespeichert und ist Grundlage für Anschreiben/Fit-Analyse/CV.
        - `notes` = eigene Recherche, Termin-Vorbereitung, Fragenlisten,
          Vermittler-Kontext, Endkunde-Mutmassungen. Mutable.

        Beim erstmaligen Setzen von stellenbeschreibung_original wird
        snapshot_date auf jetzt gesetzt.

        Args:
            bewerbung_id: ID der Bewerbung
            title: Neuer Stellentitel
            company: Neuer Firmenname
            url: Neuer Link zur Stellenanzeige
            notes: Notiz, die an die bisherigen angehaengt wird
            notizen_ersetzen: True ersetzt die bisherigen Notizen durch
                `notes` — nur, wenn der Mensch das ausdrücklich will
            ansprechpartner: Neuer Ansprechpartner
            kontakt_email: Neue Kontakt-E-Mail
            portal_name: Neues Portal
            bewerbungsart: Neue Bewerbungsart
            employment_type: Stellenart (festanstellung, freelance, teilzeit, praktikum, werkstudent)
            source: Quelle der Stelle (stepstone, indeed, linkedin, manuell, etc.)
            vermittler: Name des Vermittlers/der Agentur
            endkunde: Name des Endkunden (bei Freelance/Vermittlung)
            cover_letter_path: Pfad zum Anschreiben-PDF (#448)
            cv_path: Pfad zum Lebenslauf-PDF (#448)
            gehaltsvorstellung: Geforderte Gehaltsvorstellung (Freitext, z.B. "85.000 EUR/Jahr")
            final_salary: Tatsächlich verhandeltes Gehalt nach Zusage (#460)
            applied_at: Bewerbungsdatum nachträglich setzen/korrigieren (#529).
                Format YYYY-MM-DD oder leer (= unverändert). Akzeptiert auch
                "DD.MM.YYYY" und ISO-Timestamps; Datum wird normalisiert.
            stellenbeschreibung_original: Wortgetreuer Originalwortlaut
                der Stellenanzeige (#588). Wird in description_snapshot
                gespeichert. NICHT für Notizen verwenden.
            ablehnungsgrund: Absagegrund einer schon abgelehnten Bewerbung
                nachtragen, in den Worten der Firma — nie erfinden. Speist
                ablehnungs_muster und die Absage-Auswertung.
        """
        app = _pg.bewerbung_des_aktiven_profils(db, bewerbung_id)
        if not app:
            return {"fehler": "Bewerbung nicht gefunden."}

        # #1200 A3: Bis 1.8.0 gab es fuer eine schon abgelehnte Bewerbung
        # keinen Weg, den Grund nachzutragen, ausser den Status ein zweites
        # Mal auf 'abgelehnt' zu setzen (zweiter Verlaufseintrag). Das
        # Coaching speicherte ihn deshalb als Notiz — die liest die
        # Musteranalyse nicht. Erst pruefen, dann schreiben.
        ablehnungsgrund = (ablehnungsgrund or "").strip()
        if ablehnungsgrund and (app.get("status") or "") != "abgelehnt":
            return {
                "fehler": "Ein Absagegrund gehört nur an eine abgelehnte Bewerbung.",
                "hinweis": (
                    "Ist die Absage gerade gekommen: bewerbung_status_aendern("
                    f"bewerbung_id, 'abgelehnt', ablehnungsgrund='{ablehnungsgrund}'). "
                    "Es wurde nichts geändert."),
            }

        # #529: applied_at separat normalisieren
        applied_at_norm = ""
        if applied_at:
            applied_at_norm = _normalize_date(applied_at)
            if not applied_at_norm:
                return {"fehler": f"applied_at '{applied_at}' nicht erkannt. Erwartet YYYY-MM-DD oder DD.MM.YYYY."}
            # #1339: dieselbe Datumspruefung wie beim Anlegen
            from ..services import datum_pruefung as _bd
            frage = "" if datum_bestaetigt else _bd.rueckfrage(applied_at_norm)
            if frage:
                return {"status": "rueckfrage", "rueckfrage_datum": frage, "geaendert": False,
                        "naechster_schritt": "Den Menschen fragen. Stimmt das Datum: dasselbe mit datum_bestaetigt=True."}

        # H29 (#1087 G11): `notes` ueberschrieb bis v1.7.134 die bisherigen
        # Notizen — ein "bearbeiten" mit einer neuen Zeile loeschte alles,
        # was vorher dort stand. Jetzt haengt es an; ersetzen nur auf
        # ausdrueckliche Anweisung.
        notiz_modus = ""
        if notes:
            bisher = (app.get("notes") or "").strip()
            if notizen_ersetzen or not bisher:
                notiz_modus = "ersetzt" if bisher else "gesetzt"
            elif notes.strip() in bisher:
                notes = ""
                notiz_modus = "schon_vorhanden"
            else:
                notes = f"{bisher}\n\n{notes.strip()}"
                notiz_modus = "angehaengt"

        updates = {}
        for key, val in [("title", title), ("company", company), ("url", url),
                         ("notes", notes), ("ansprechpartner", ansprechpartner),
                         ("kontakt_email", kontakt_email), ("portal_name", portal_name),
                         ("bewerbungsart", bewerbungsart), ("employment_type", employment_type),
                         ("source", source), ("vermittler", vermittler), ("endkunde", endkunde),
                         ("cover_letter_path", cover_letter_path), ("cv_path", cv_path),
                         ("gehaltsvorstellung", gehaltsvorstellung), ("final_salary", final_salary),
                         ("applied_at", applied_at_norm),
                         ("rejection_reason", ablehnungsgrund)]:
            if val:
                updates[key] = val

        # v1.7.0-beta.32 (#588): description_snapshot als getrenntes Feld
        if stellenbeschreibung_original:
            from datetime import datetime as _dt_now
            updates["description_snapshot"] = stellenbeschreibung_original
            updates["snapshot_date"] = _uhr.jetzt()

        if not updates:
            return {"fehler": "Keine Änderungen angegeben."}

        db.update_application(bewerbung_id, updates)
        antwort = {
            "status": "aktualisiert",
            "geänderte_felder": list(updates.keys()),
            "nachricht": f"Bewerbung bei {app.get('company', '')} aktualisiert."
        }
        # #1382: Unterlagen sind erst Dokumente der Bewerbung (Dialog, ZIP),
        # wenn sie als Dokument eingetragen sind - nicht nur als Pfad.
        if cv_path or cover_letter_path:
            from ..services import unterlagen
            eintrag = unterlagen.felder_registrieren(
                db, bewerbung_id, cv_path, cover_letter_path,
                app.get("profile_id"))
            if eintrag:
                antwort["unterlagen"] = eintrag
                fehlt = [f for f, v in eintrag.items() if v == "nicht_gefunden"]
                if fehlt:
                    antwort["nachricht"] += (
                        " Die Datei zu " + " und ".join(
                            "Lebenslauf" if f == "cv_path" else "Anschreiben"
                            for f in fehlt) + " gibt es unter dem Pfad nicht; "
                        "sie erscheint deshalb nicht unter Dokumente. "
                        "Pfad prüfen und erneut setzen.")
        if notiz_modus:
            antwort["notizen"] = notiz_modus
        return antwort

    @mcp.tool()
    def recherche_notizen_zusammenfuehren(dry_run: bool = True,
                                          max_stellen: int = 0) -> dict:
        """Bringt den Altbestand der Firmen-Recherche an einen Ort (#956).

        PBP hielt Recherche in ZWEI Speichern: der Spalte
        `jobs.research_notes` (an der Stelle, #463) und der Tabelle
        `research_notes` (an der Bewerbung, #673/#674). Seit v1.7.70
        schreibt niemand mehr in die Spalte — was drinsteht, holt dieser
        Lauf ab.

        Gemessen am 10.09.2026 sind es zwei verschiedene Sorten: von 143
        gefüllten Spalten tragen **113 eine Recherche** und **30 ein
        Aussortier-Protokoll**. Das Protokoll geht nach `dismiss_note`,
        wo Freitext zu einer Aussortierung seit #913 hingehört — es in
        die Recherche-Liste zu schieben wäre eine zweite Verwechslung.

        Args:
            dry_run: Vorgabe True — es wird NICHTS geschrieben, nur
                gezählt. Ein Lauf, der ungefragt 143 Datensätze
                umschreibt, ist keine Migration, sondern eine
                Überraschung.
            max_stellen: 0 = alle.
        """
        from ..services import recherche_migration
        return recherche_migration.zusammenfuehren(
            db, dry_run=dry_run, max_stellen=max_stellen)

    @mcp.tool()
    def bewerbung_notizen_zusammenfuehren(dry_run: bool = True,
                                          max_bewerbungen: int = 0) -> dict:
        """Führt abweichende Notiz-Fassungen zusammen (#957, Stufe 2).

        **Nichts wird weggeworfen.** Stehen Notizfeld und Anlage-Eintrag
        auseinander, stehen danach BEIDE Fassungen im Feld, getrennt
        durch eine benannte Zeile. Der Timeline-Eintrag bleibt
        unangetastet — er belegt die Herkunft des unteren Teils.

        Das ist die Nutzerentscheidung vom 10.09.2026, und sie war
        noetig: Stufe 1 hat gemessen, dass **23 von 97 Bewerbungen**
        zwei Fassungen tragen und die Abweichung in BEIDE Richtungen
        geht. Eine Regel "die neuere gilt" braucht einen Zeitstempel,
        den das Feld nicht hat; "die längere gilt" wäre eine
        Vermutung, die eine gekürzte Korrektur vernichtet.

        Vorgabe ist ZAEHLEN, nicht Schreiben. Der Lauf ist idempotent:
        eine bereits verkettete Notiz enthält den Anlage-Eintrag und
        gilt damit nicht mehr als abweichend.

        Args:
            dry_run: Vorgabe True — es wird nichts geschrieben.
            max_bewerbungen: 0 = alle.
        """
        from ..services import notiz_drift
        return notiz_drift.zusammenfuehren(
            db, dry_run=dry_run, max_bewerbungen=max_bewerbungen)

    @mcp.tool()
    def bewerbung_notiz_drift() -> dict:
        """Wo laufen Notizfeld und Timeline auseinander? (#957, Stufe 1)

        Beim Anlegen einer Bewerbung landet die Notiz an ZWEI Orten: im
        Feld `applications.notes` und als Timeline-Eintrag (#224).
        `bewerbung_bearbeiten(notes=...)` ändert danach nur das Feld —
        der Timeline-Eintrag bleibt unmarkiert stehen. Jede spätere
        Korrektur erzeugt damit zwei Fassungen derselben Notiz.

        Dieses Werkzeug **schreibt nichts**. Es beantwortet nur, wie
        verbreitet die Drift im eigenen Bestand ist — denn erst diese
        Zahl sagt, ob ein Rückbau ein Aufräumen wäre oder ein
        Eingriff in gepflegte Inhalte. Bei zwei abweichenden Fassungen
        ist die Frage, welche gilt, eine INHALTLICHE; die kann kein
        Programm beantworten.

        Der Bericht nennt bewusst **keine Notiztexte** — nur die
        Bewerbungs-Kennung und die Grössenordnung. Eine Notiz ist das
        Privateste im Bestand.
        """
        from ..services import notiz_drift
        return notiz_drift.bericht(db)

    @mcp.tool()
    def bewerbung_notiz(bewerbung_id: str, notiz: str, art: str = "intern") -> dict:
        """Fügt eine Notiz mit Datum und Uhrzeit zur Timeline einer Bewerbung hinzu.

        `art` entscheidet, ob die Notiz die offene Nachfass-Erinnerung
        berührt: `intern` (Vorgabe) für eigene Recherche, Vorbereitung und
        Einschätzung — die Erinnerung bleibt; `kontakt` für ein Gespräch,
        Telefonat oder eine Antwort des Arbeitgebers — die Erinnerung wird
        hinfällig; `nachfrage`, wenn der Mensch selbst nachgefragt hat — die
        Erinnerung gilt als erledigt. Im Zweifel `intern`.

        Args:
            bewerbung_id: ID der Bewerbung
            notiz: Die Notiz (wird mit Datum und Uhrzeit gespeichert)
            art: `intern` (Vorgabe), `kontakt` oder `nachfrage`. Nur `kontakt`
                und `nachfrage` schließen die offene Nachfass-Erinnerung.
        """
        # #1232: jede Notiz als Kontakt zu werten, ließ den 21-Tage-Nachfass
        # sterben, sobald nach dem Anlegen einer Bewerbung eine interne Notiz
        # kam. Kontakt ist nur, was der Aufrufer ausdrücklich so nennt.
        from ..services import nachfass_abgleich
        art_norm = str(art or "intern").strip().lower()
        if art_norm not in nachfass_abgleich.NOTIZ_ARTEN:
            return {
                "fehler": f"Unbekannte Art '{art}'.",
                "erlaubt": list(nachfass_abgleich.NOTIZ_ARTEN),
                "hinweis": ("intern = eigene Notiz (Vorgabe, die Nachfass-Erinnerung "
                            "bleibt), kontakt = Gespräch oder Antwort des Arbeitgebers, "
                            "nachfrage = du hast selbst nachgefragt."),
            }
        app = _pg.bewerbung_des_aktiven_profils(db, bewerbung_id)
        if not app:
            return {"fehler": "Bewerbung nicht gefunden."}

        db.add_application_note(bewerbung_id, notiz)
        ergebnis = {
            "status": "gespeichert",
            "art": art_norm,
            "nachricht": f"Notiz zu '{app.get('title', '')}' bei {app.get('company', '')} hinzugefügt.",
            "timeline_eintraege": len(app.get("events", [])) + 1,
            # #1265 A10 (#1200): "Wo finde ich es?"
            "dashboard_link": _dashboard_link("bewerbungen", app["id"]),
            "wo_im_dashboard": "Bewerbungen › diese Bewerbung › Verlauf",
        }
        if art_norm == "kontakt":
            # #1123: wer mit dem Arbeitgeber gesprochen hat und das meldet,
            # muss nicht nach dem Sachstand fragen. Gespeichert wird
            # `hinfaellig`, und so heißt auch das Feld (#1232).
            hinfaellig = nachfass_abgleich.kontakt_gemeldet(
                db, bewerbung_id, "Gesprächsnotiz")
            if hinfaellig:
                ergebnis["nachfassung_hinfaellig"] = hinfaellig
                ergebnis["hinweis"] = (
                    f"{len(hinfaellig)} offene Nachfass-Erinnerung(en) auf hinfällig "
                    "gesetzt, weil du Kontakt gemeldet hast. War es keiner: "
                    "nachfass_planen legt eine neue Erinnerung an.")
        elif art_norm == "nachfrage":
            erledigt = nachfass_abgleich.nachfrage_gesendet(db, bewerbung_id)
            if erledigt:
                ergebnis["nachfassung_erledigt"] = erledigt
                ergebnis["hinweis"] = (
                    f"{len(erledigt)} offene Nachfass-Erinnerung(en) als erledigt "
                    "markiert, weil du selbst nachgefragt hast.")
        return ergebnis

    @mcp.tool()
    def bewerbung_details(bewerbung_id: str) -> dict:
        """Zeigt alle Details einer Bewerbung: Stellenbeschreibung, Timeline, Notizen, Dokumente.

        Das vollständige Dossier — alles auf einen Blick für Interview-Vorbereitung.

        ⛔ ZUERST `aktueller_stand` lesen (nächster Termin mit Status, letzter
        Eintrag, offene Aufgaben), NICHT die Notizen: Notizen und ältere
        Timeline-Einträge können überholt sein (Termin verschoben, Zusage
        gegeben). Die Timeline steht mit dem Neuesten zuerst; `termine`
        zeigt kommende und vergangene Termine (#1153).

        Args:
            bewerbung_id: ID der Bewerbung. Akzeptiert sowohl die nackte
                Hex-ID (z.B. '42061e46') als auch die typisierte Form
                'APP-42061e46'. Bei falschem Präfix (z.B. 'DOC-...') gibt
                es eine klare Fehlermeldung.
        """
        # v1.7.0 (#505): Typ-Pruefung am Tool-Eingang. Wenn ein User
        # versehentlich eine Dokument-ID uebergibt, sehen wir das sofort.
        from ..services.typed_ids import validate_id, IdKind, TypedIdMismatch
        try:
            bewerbung_id = validate_id(IdKind.APPLICATION, bewerbung_id)
        except TypedIdMismatch as e:
            return {"fehler": str(e),
                    "hinweis": "Du hast eine ID des falschen Typs übergeben. "
                               "Bewerbungs-IDs haben das Präfix 'APP-'."}
        app = _pg.bewerbung_des_aktiven_profils(db, bewerbung_id)
        if not app:
            return {"fehler": "Bewerbung nicht gefunden."}

        result = {
            "aktueller_stand": None,  # v1.7.146 (#1153): zuerst lesen, unten gefuellt
            "bewerbung_id": app["id"][:8],  # #171: Kurz-ID
            "bewerbung_id_voll": app["id"],
            "titel": app.get("title", ""),
            "firma": app.get("company", ""),
            "status": app.get("status", ""),
            "datum": app.get("applied_at", ""),
            "url": app.get("url", ""),
            "bewerbungsart": app.get("bewerbungsart", ""),
            "ansprechpartner": app.get("ansprechpartner", ""),
            "kontakt_email": app.get("kontakt_email", ""),
            "dashboard_link": _dashboard_link("bewerbungen", app["id"]),
        }
        # #1080: von der Bewerbung zu jeder beteiligten Firma - Arbeitgeber, Vermittler, Endkunde - mit einem Aufruf.
        try:
            from ..services import firmen_bezuege as _fb_oeffnen
            result["firma_oeffnen"] = _fb_oeffnen.oeffnen_aufrufe(
                app.get("company"), app.get("vermittler"), app.get("endkunde"))
        except Exception as exc:  # noqa: BLE001 — eine Zugabe
            logger.debug("firma_oeffnen nicht berechenbar: %s", exc)
        # v1.7.10 (#782/C30): rekonstruierte Altbewerbung kennzeichnen —
        # ABGELEITET (applied_at deutlich vor created_at), kein Schema-Feld.
        # Fehlende Details (Ablehnungsgrund, Ansprechpartner) sind dann kein
        # Pflegefehler, sondern Folge der nachtraeglichen Erfassung.
        try:
            from datetime import datetime as _dq_dt
            _applied = (app.get("applied_at") or "")[:10]
            _created = (app.get("created_at") or "")[:10]
            if _applied and _created:
                _delta = (_dq_dt.fromisoformat(_created)
                          - _dq_dt.fromisoformat(_applied)).days
                if _delta > 30:
                    result["datenqualitaet"] = "rekonstruiert"
                    result["datenqualitaet_hinweis"] = (
                        f"Erst {_delta} Tage nach dem Bewerbungsdatum in PBP "
                        "erfasst (nachträglich rekonstruiert) — fehlende "
                        "Details sind kein Pflegefehler. Timeline und "
                        "Interview-Zahlen sind eine Untergrenze."
                    )
        except (ValueError, TypeError):
            pass
        if app.get("job_hash"):
            result["stellen_id"] = _kurz(app["job_hash"])  # #171
            result["stellen_id_voll"] = app["job_hash"]
        if app.get("stellenbeschreibung"):
            result["stellenbeschreibung"] = app["stellenbeschreibung"]
        if app.get("employment_type"):
            result["stellenart"] = app["employment_type"]
        # v1.7.146 (#1153): Termine einmal lesen, der Stand und die Vorschlaege
        # unten stuetzen sich auf dieselben Zeilen.
        from ..services import bewerbung_stand as _stand
        try:
            _termine = _stand.termine_einteilen(db.get_meetings_for_application(app["id"]))
            result["aktueller_stand"] = _stand.aktueller_stand(db, app, _termine)
        except Exception as exc:
            logger.warning("Aktueller Stand fuer Bewerbung %s fehlgeschlagen: %s",
                           app.get("id"), exc)
            _termine = {"kommend": [], "vergangen": []}
            result["aktueller_stand"] = {
                "status": app.get("status", ""),
                "hinweis": "Der aktuelle Stand konnte nicht berechnet werden; "
                           "Termine mit meetings_anzeigen prüfen."}
        _naechster = _stand._erster_echter(_termine["kommend"])
        result["termine"] = _termine
        if app.get("events"):
            # Neueste zuerst; aeltere "offen"-Hinweise kennzeichnen (#1153).
            result["timeline"] = _stand.timeline_aufbereiten(app["events"])
            result["timeline_reihenfolge"] = "neueste zuerst"

        # #223: Verknuepfte Dokumente anzeigen
        conn = db.connect()
        linked_docs = conn.execute(
            "SELECT id, filename, doc_type, extraction_status, extracted_text "
            "FROM documents WHERE linked_application_id=?",
            (app["id"],)
        ).fetchall()
        if linked_docs:
            # v1.7.127 (#1083): bei Absagen und Recruiter-Mails steht der
            # Anfang des Textes mit dabei — der Grund einer Absage ist die
            # Information, nicht der Dateiname. Den ganzen Text liefert
            # dokument_lesen(dokument_id).
            from ..services import dokument_text as _doktext
            result["dokumente"] = []
            for d in linked_docs:
                eintrag = {"id": d["id"], "dateiname": d["filename"],
                           "typ": d["doc_type"], "status": d["extraction_status"]}
                if (d["doc_type"] in _doktext.KORRESPONDENZ_MIT_TEXT
                        and (d["extracted_text"] or "").strip()):
                    eintrag["textanfang"] = _doktext.anfang(d["extracted_text"])
                    eintrag["ganzer_text"] = f"dokument_lesen(dokument_id='{d['id']}')"
                result["dokumente"].append(eintrag)

        # #673: Gespeicherte Recherchen (research_notes-Tabelle, alle Kategorien)
        # — getrennt vom manuellen Firmen-Recherche-Notizblock (jobs.research_notes).
        try:
            rnotes = db.get_research_notes(
                bewerbung_id=app["id"], job_hash=app.get("job_hash"))
            if rnotes:
                result["recherchen"] = [
                    {"id": r["id"],
                     "kategorie": r.get("kategorie", "allgemein"),
                     "datum": (r.get("created_at") or "")[:10],
                     "text": r.get("text", "")}
                    for r in rnotes
                ]
        except Exception:
            pass

        # #170: Kontextabhängige Aktionen basierend auf aktuellem Status
        actions = _stand.aktionen_zum_status(
            db, app["id"], app.get("status", ""),
            _get_context_actions(app.get("status", "")), _termine)

        # D15 (#650, beta.76): Bei staleness >=7d einen prioritaeren Nachfass-
        # Eintrag voranstellen. Liest das letzte Event und vergleicht mit jetzt.
        try:
            from datetime import datetime, timezone, timedelta
            AKTIVE = (
                "offen", "in_vorbereitung", "beworben",
                "eingangsbestaetigung", "interview", "zweitgespraech",
            )
            # Mit einem kommenden Termin wartet niemand auf Antwort (#1153).
            if app.get("status") in AKTIVE and app.get("events") and not _naechster:
                last_event = max(
                    app["events"],
                    key=lambda e: e.get("event_date", ""),
                )
                last_date_str = last_event.get("event_date") or ""
                last_dt = None
                if last_date_str:
                    for parser in (
                        lambda s: datetime.fromisoformat(s.replace("Z", "+00:00")),
                        lambda s: datetime.fromisoformat(s),
                    ):
                        try:
                            last_dt = parser(last_date_str)
                            if last_dt.tzinfo is None:
                                last_dt = last_dt.replace(tzinfo=timezone.utc)
                            break
                        except (ValueError, TypeError):
                            continue
                if last_dt:
                    age = datetime.now(timezone.utc) - last_dt
                    if age >= timedelta(days=14):
                        # v1.7.12 (#816, D34): fallbezogen statt status-
                        # generisch. Belegter Fall: 55 Tage Funkstille,
                        # nie ein Interview — und ganz oben standen
                        # "Interview-Vorbereitung" (Prio 1) und
                        # "-Simulation" (Prio 2), dazu 'zurueckgezogen'
                        # als Vorschlag, obwohl niemand zurueckzog.
                        _hatte_interview = app.get("status") in (
                            "interview", "zweitgespraech") or any(
                            (e.get("event_type") or "").startswith("status")
                            and "interview" in str(e.get("new_value") or "")
                            for e in (app.get("events") or []))
                        _basis = actions.get("aktionen", []) or []
                        if not _hatte_interview:
                            # Ohne je ein Interview verdraengen die
                            # Interview-Workflows nur die sinnvolle Aktion.
                            _basis = [a for a in _basis
                                      if a.get("workflow") not in (
                                          "interview_vorbereitung",
                                          "interview_simulation")]
                        # Nachfass-Label mit dem, was der Datensatz weiss.
                        _wer = (app.get("ansprechpartner") or "").strip() \
                            or app.get("company", "Firma")
                        _mail = (app.get("kontakt_email") or "").strip()
                        _nachfass_label = f"Nachfass-Mail an {_wer}"
                        if _mail:
                            _nachfass_label += f" ({_mail})"
                        _nachfass_label += " verfassen"
                        _neu = [
                            {"label": _nachfass_label,
                             "tool": "antwort_formulieren"},
                            # Funkstille heisst 'abgelaufen', nicht
                            # 'zurueckgezogen' — der Bewerber hat nichts
                            # zurueckgezogen, und die Statistik trennt
                            # withdrawal_rate von expired_rate (#779).
                            {"label": ("Als 'abgelaufen' ablegen (keine "
                                       "Reaktion der Firma)"),
                             "tool": "bewerbung_status_aendern",
                             "status": "abgelaufen"},
                        ] + _basis
                        # Deterministische Rangfolge: 1..n, keine Dubletten.
                        for _i, _a in enumerate(_neu, start=1):
                            _a["prioritaet"] = _i
                        actions = {
                            "beschreibung": (
                                f"Wartest du seit {age.days} Tagen auf Antwort — "
                                "höchste Zeit nachzufassen."
                            ),
                            "aktionen": _neu,
                            "motivation": (
                                f"Ohne aktives Zutun bleibt's bei {app.get('company', 'der Firma')} "
                                "still — bei manchen überbrückt das System einen Nachfass-Anstoss."
                            ),
                            "staleness_tage": age.days,
                        }
                    elif age >= timedelta(days=7):
                        actions["staleness_hinweis"] = (
                            f"Seit {age.days} Tagen kein Update — ein Nachfass "
                            "wäre bald angebracht."
                        )
                        actions["staleness_tage"] = age.days
        except Exception as exc:
            logger.warning("staleness-Check fuer Bewerbung %s fehlgeschlagen: %s",
                           app.get("id"), exc)

        result["nächste_aktionen"] = actions
        if app.get("notes"):
            result["notizen"] = app.get("notes", "")
            result["notizen_hinweis"] = (
                "Zusammengeführter Notiztext; er kann älter sein als der "
                "aktuelle Stand oben.")

        return result

    @mcp.tool()
    def statistiken_abrufen(
        zeitraum_von: str = "",
        zeitraum_bis: str = ""
    ) -> dict:
        """Ruft Bewerbungsstatistiken ab: Conversion-Rate, Antwortzeiten, Status-Verteilung.

        Gibt einen Überblick ueber:
        - Gesamtzahl Bewerbungen und aktive Stellen
        - Bewerbungen nach Status (in_vorbereitung, beworben, interview, angebot, etc.)
        - Interview-Rate (% der Bewerbungen die zum Interview führen)
        - Quoten (#682): expired_rate / rejection_rate / withdrawal_rate, plus
          ein `quoten`-Block mit Segmentierung am PBP-Startdatum
          (gesamt / seit_pbp / vor_pbp) — zeigt, ob seit der systematischen
          PBP-Nutzung anteilig weniger Bewerbungen versanden.
        - Pipeline-Übersicht (wie viele Bewerbungen in welchem Status)

        Args:
            zeitraum_von: Optional: Start-Datum (YYYY-MM-DD) für den Bericht (#173)
            zeitraum_bis: Optional: End-Datum (YYYY-MM-DD) für den Bericht (#173)

        v1.7.10 (#781/D29) — drei neue Bloecke:
        - `zeitliche_kennzahlen`: Prozessdauer nach Ausgang, Reaktionszeit,
          Zeit bis Interview/Absage (Median + Mittel), längste laufende
          Prozesse, Verteilung pro Monat
        - `kanal_auswertung`: Interview-Quote pro Kanal (Portal, Vermittler,
          Netzwerk, Direktbewerbung) — Erfolg statt Trefferzahl
        - `ablehnungs_kategorien`: still/automatisch/nach Interview/
          Vermittler/extern bedingt; Quote roh UND bereinigt (extern
          bedingte Fälle sind keine Ablehnung des Bewerbers)
        Vor-PBP-Zahlen sind eine Untergrenze (rekonstruierter Altbestand) —
        siehe `zeitliche_kennzahlen.datenqualitaet` und `quoten.fussnote`.
        """
        stats = db.get_statistics()

        # v1.7.10 (#781/D29): erweiterte Bloecke. Fehler hier duerfen die
        # Basis-Statistik nie kippen.
        try:
            from ..services import statistik_erweitert as _se
            stats["zeitliche_kennzahlen"] = _se.zeitliche_kennzahlen(db)
            stats["kanal_auswertung"] = _se.kanal_auswertung(db)
            stats["ablehnungs_kategorien"] = _se.ablehnungs_kategorien(db)
            # v1.7.23 (#943): drei Auswertungen, die aus dem vorhandenen
            # Bestand ohne Zusatzerfassung berechenbar waren und
            # trotzdem fehlten.
            stats["erfolg_nach_score_band"] = _se.erfolg_nach_score_band(db)
            stats["nachfass_wirksamkeit"] = _se.nachfass_wirksamkeit(db)
            stats["trend_vergleich"] = _se.trend_vergleich(db)
            if isinstance(stats.get("quoten"), dict):
                stats["quoten"]["fussnote"] = (
                    "Zahlen aus der Zeit vor der PBP-Nutzung stammen aus "
                    "rekonstruierten Altbewerbungen (typisch nur 1-2 Events) "
                    "— Interview- und Zeitkennzahlen dieses Zeitraums sind "
                    "eine Untergrenze, keine Wahrheit."
                )
        except Exception as e:
            logger.warning("Erweiterte Statistik (#781) fehlgeschlagen: %s", e)

        # Zeitraumfilter (#173). #1339: derselbe Zeitraum und dieselben Quoten
        # wie im Bericht (`bericht_zeitraum`) — vorher zaehlte dieser Zweig
        # Gespraeche nach dem AKTUELLEN Status (Gesamtweg: je erreicht), liess
        # Absage-, Ablauf- und Rueckzugsquote auf dem Gesamtbestand stehen und
        # schrieb 0 statt "keine Angabe".
        if zeitraum_von or zeitraum_bis:
            from ..services import bericht_zeitraum as _bz
            filtered = [a for a in db.get_applications()
                        if _bz.im_zeitraum(a, zeitraum_von, zeitraum_bis)]
            teil = _bz._statistik_fuer(db, filtered, stats)
            q = teil["quoten"]["gesamt"]
            stats["zeitraum"] = {"von": zeitraum_von, "bis": zeitraum_bis,
                                 "hinweis": "Bewerbungen ohne Bewerbungsdatum liegen in keinem Zeitraum."}
            stats["total_applications"] = teil["total_applications"]
            stats["applications_by_status"] = teil["applications_by_status"]
            for k in ("interview_rate", "offer_rate", "expired_rate", "rejection_rate", "withdrawal_rate"):
                stats[k] = q.get(k)
            stats["interview_count_total"] = q.get("interview", 0)
            stats["quoten"] = {**(stats.get("quoten") or {}), "zeitraum": q}
            try:
                from ..services import statistik_erweitert as _se
                stats["zeitliche_kennzahlen"] = _se.zeitliche_kennzahlen(db, apps=filtered)
                stats["kanal_auswertung"] = _se.kanal_auswertung(db, apps=filtered)
                stats["ablehnungs_kategorien"] = _se.ablehnungs_kategorien(db, apps=filtered)
            except Exception as e:  # nie die Statistik kippen
                logger.warning("Erweiterte Statistik im Zeitraum fehlgeschlagen: %s", e)

        # Pipeline-Zusammenfassung (#170)
        by_status = stats.get("applications_by_status", {})
        pipeline = {
            "in_vorbereitung": by_status.get("in_vorbereitung", 0),
            "beworben": by_status.get("beworben", 0),
            # #1339: auch "Gespräch geführt, Antwort steht aus" ist im Prozess
            "im_prozess": (by_status.get("eingangsbestaetigung", 0)
                           + by_status.get("in_pruefung", 0)
                           + by_status.get("interview", 0)
                           + by_status.get("zweitgespraech", 0)
                           + by_status.get("interview_abgeschlossen", 0)),
            "angebote": by_status.get("angebot", 0) + by_status.get("angenommen", 0),
        }
        stats["pipeline"] = pipeline

        # #986: die Score-Verteilung ueber die BEWORBENEN Stellen. Sie
        # zeigt, wie weit das eigene Urteil vom Modell abweicht — eine
        # Frage, die keine andere Kennzahl beantwortet. Die Zahlen gab es
        # bisher nur als Nebenprodukt von `kalibrierung_backtest`, das
        # fuer die Schwellenkalibrierung gebaut wurde.
        try:
            from ..services import score_verteilung as _sv
            _schwelle = None
            try:
                _schwelle = (db.get_search_criteria() or {}).get(
                    "min_score_schwelle")
            except Exception:
                pass
            _vert = _sv.verteilung(db, _schwelle)
            if _vert:
                stats["score_verteilung"] = _vert
        except Exception as exc:  # pragma: no cover — nie die Statistik kippen
            logger.debug("Score-Verteilung uebersprungen: %s", exc)

        return stats

    # === Meetings (#444) ===================================================
    # Schreibzugriff auf application_meetings. Bisher konnte Claude Interviews,
    # Telefonate und Termine nur per direktem SQL anlegen — jetzt sauber ueber MCP.

    _MEETING_TYPES = {
        "interview", "telefon", "video", "vor_ort", "kennenlernen",
        "zweitgespraech", "assessment", "probearbeiten", "vertrag", "sonstiges",
    }
    _MEETING_STATUS = {"geplant", "bestaetigt", "durchgefuehrt", "abgeschlossen", "abgesagt", "verschoben"}

    # v1.7.17 (#915): Wall-Clock-Budget. Belegt 17.08.: fuenf Aufrufe je
    # 4 Minuten Stille bis zum Client-Timeout, ohne Wirkung und ohne
    # Fehlermeldung. Bei Budget-Riss kommt jetzt ein status='timeout'-
    # Ergebnis mit den laufenden Hintergrund-Tasks.
    from ..services.tool_budget import mit_budget as _mit_budget

    @mcp.tool()
    @_mit_budget("meeting_hinzufuegen", lese_tool="meetings_anzeigen")
    def meeting_hinzufuegen(
        bewerbung_id: str,
        datum: str,
        typ: str = "interview",
        platform: str = "",
        ort: str = "",
        titel: str = "",
        notizen: str = "",
        dauer_minuten: int = 0,
        status: str = "geplant",
        wenn_dublette: str = "melden",
    ) -> dict:
        """Fügt einen Termin (Interview, Telefonat, Video-Call) zu einer Bewerbung hinzu (#444).

        Nutze dies immer wenn der Anwender einen Gesprächstermin erwähnt. Das
        Meeting erscheint anschliessend in `bewerbung_details()` und im Kalender.

        v1.7.11 (#804/D30): Dubletten-Pruefung. Termine entstehen inzwischen
        aus mehreren Quellen gleichzeitig (Mail-/ICS-Import, Claude, manuelle
        Eingabe) — ohne Pruefung liegt derselbe Termin doppelt im Kalender und
        jede Auswertung zählt ihn zweimal.

        Args:
            bewerbung_id: ID der Bewerbung (aus bewerbungen_anzeigen)
            datum: Datum/Uhrzeit als ISO-String (z.B. '2026-04-18T14:00' oder '2026-04-18 14:00')
            typ: Meeting-Typ (interview, telefon, video, vor_ort, kennenlernen, zweitgespraech, assessment, probearbeiten, vertrag, sonstiges)
            platform: Plattform bei Video-Calls (z.B. 'Teams', 'Zoom', 'Google Meet')
            ort: Ort bei Vor-Ort-Terminen
            titel: Optionaler Titel (Default: abgeleitet vom Typ)
            notizen: Freie Notizen zum Termin
            dauer_minuten: Geplante Dauer in Minuten (0 = unbekannt)
            status: Status (geplant, bestaetigt, abgeschlossen, abgesagt, verschoben)
            wenn_dublette: Verhalten bei einem bestehenden Termin derselben
                Bewerbung im Zeitfenster (+/- 30 Minuten, nicht abgesagt):
                'melden' (Default) = nichts anlegen, bestehenden Termin
                zurückgeben; 'zusammenfuehren' = LEERE Felder des
                bestehenden Termins mit den neuen Werten füllen, gefüllte
                nie überschreiben; 'trotzdem_neu' = zweiten Termin anlegen
                (echte Doppeltermine am selben Tag gibt es).
        """
        app = _pg.bewerbung_des_aktiven_profils(db, bewerbung_id)
        if not app:
            return {"fehler": "Bewerbung nicht gefunden. Prüfe die ID mit bewerbungen_anzeigen()."}
        if not datum:
            return {"fehler": "Datum ist ein Pflichtfeld."}
        # #1102: eine Form fuer alle Termine — vor der Dublettenpruefung,
        # damit sie dieselbe Zeit vergleicht, die gespeichert wird.
        from ..services import termin_zeit as _termin_zeit
        try:
            datum = _termin_zeit.normalisieren(datum)
        except ValueError as exc:
            return {"fehler": str(exc)}
        if wenn_dublette not in ("melden", "zusammenfuehren", "trotzdem_neu"):
            return {"fehler": "wenn_dublette muss 'melden', 'zusammenfuehren' "
                              "oder 'trotzdem_neu' sein."}
        if typ not in _MEETING_TYPES:
            return {
                "fehler": f"Ungültiger Typ '{typ}'.",
                "erlaubte_typen": sorted(_MEETING_TYPES),
            }
        if status not in _MEETING_STATUS:
            return {
                "fehler": f"Ungültiger Status '{status}'.",
                "erlaubte_status": sorted(_MEETING_STATUS),
            }

        # v1.7.11 (#804/D30): bestehenden Termin im Zeitfenster suchen
        from ..services.termin_dubletten import finde_dublette, zusammenfuehren
        bestehend = finde_dublette(db, bewerbung_id, datum)
        if bestehend and wenn_dublette != "trotzdem_neu":
            if wenn_dublette == "melden":
                return {
                    "status": "dublette_moeglich",
                    "bestehender_termin": bestehend,
                    "nicht_angelegt": True,
                    "nachricht": (
                        f"Für diese Bewerbung gibt es bereits einen Termin am "
                        f"{bestehend.get('meeting_date')} "
                        f"('{bestehend.get('title')}'). Es wurde NICHTS "
                        "angelegt."
                    ),
                    "optionen": {
                        "zusammenfuehren": (
                            "wenn_dublette='zusammenfuehren' — füllt leere "
                            "Felder des bestehenden Termins mit den neuen "
                            "Angaben (gefüllte bleiben unangetastet)."
                        ),
                        "trotzdem_neu": (
                            "wenn_dublette='trotzdem_neu' — echter zweiter "
                            "Termin am selben Tag."
                        ),
                    },
                }
            # zusammenfuehren
            merge = zusammenfuehren(db, bestehend, {
                "title": titel, "meeting_type": typ, "platform": platform,
                "location": ort, "notes": notizen, "status": status,
                "duration_minutes": dauer_minuten, "meeting_date": datum,
            })
            return {
                "status": "zusammengefuehrt",
                "meeting_id": bestehend.get("id"),
                "ergaenzte_felder": merge["ergaenzt"],
                "unveraendert": merge["behalten"],
                "nachricht": (
                    f"Bestehender Termin ergänzt statt doppelt angelegt "
                    f"({len(merge['ergaenzt'])} Feld(er) gefüllt)."
                ),
            }

        data = {
            "application_id": bewerbung_id,
            "title": titel or f"{typ.capitalize()} — {app.get('company', '')}".strip(" —"),
            "meeting_date": datum,
            "meeting_type": typ,
            "platform": platform or None,
            "location": ort,
            "notes": notizen or None,
            "status": status,
            "duration_minutes": dauer_minuten or None,
        }
        meeting_id = db.add_meeting(data)
        result = {
            "status": "angelegt",
            "meeting_id": meeting_id,
            "bewerbung": f"{app.get('title', '')} bei {app.get('company', '')}",
            "typ": typ,
            "datum": datum,
            "nachricht": (
                f"{typ.capitalize()} am {datum} zu '{app.get('title', '')}' "
                f"bei {app.get('company', '')} gespeichert."
            ),
        }
        if bestehend:
            result["dublette_uebersteuert"] = {
                "bestehender_termin_id": bestehend.get("id"),
                "hinweis": "Ein Termin im selben Zeitfenster existierte "
                           "bereits — auf Wunsch trotzdem angelegt.",
            }
        # #1496: ein Gespräch im Urlaub kann gewollt sein — warnen, nie blockieren.
        from ..services.privattermine import warnung_bei_bewerbungstermin
        warnung = warnung_bei_bewerbungstermin(db, datum, None, dauer_minuten)
        if warnung:
            result["warnung_privater_zeitraum"] = warnung
        return result

    @mcp.tool()
    def privattermin_hinzufuegen(
        titel: str,
        datum_von: str,
        datum_bis: str = "",
        ganztaegig: bool = False,
        ort: str = "",
        notizen: str = "",
        status: str = "geplant",
        wenn_dublette: str = "melden",
    ) -> dict:
        """Privater Termin oder Abwesenheit OHNE Bewerbung: Urlaub, Arzt, Umzug, auch über Wochen.

        Zählt nie in Statistik/Bericht. Ändern: `meeting_bearbeiten`.

        Args:
            titel: z. B. 'Urlaub'
            datum_von: '2026-12-20' (ganztägig) oder '2026-12-20T09:00'
            datum_bis: Ende; ganztägig der LETZTE Tag (inklusive). Leer = ein Tag/eine Stunde
            ganztaegig: True verwirft Uhrzeiten
            status: geplant, bestaetigt, abgesagt, verschoben
            wenn_dublette: 'melden' (Vorgabe) oder 'trotzdem_neu'
        """
        from ..services import privattermine as _pt
        from ..services import termin_zeit as _termin_zeit
        if not (titel or "").strip():
            return {"fehler": "Ein Titel ist Pflicht, z. B. 'Urlaub'."}
        if wenn_dublette not in ("melden", "trotzdem_neu"):
            return {"fehler": "wenn_dublette muss 'melden' oder 'trotzdem_neu' sein."}
        if status not in _MEETING_STATUS:
            return {"fehler": f"Ungültiger Status '{status}'.",
                    "erlaubte_status": sorted(_MEETING_STATUS)}
        try:
            von = _termin_zeit.normalisieren(datum_von)
            bis = _termin_zeit.normalisieren(datum_bis) if datum_bis else None
        except ValueError as exc:
            return {"fehler": str(exc)}
        if ganztaegig:
            von = von[:10]
            bis = bis[:10] if bis else None
        try:
            v, b = _pt.zeitraum(von, bis)
        except ValueError as exc:
            return {"fehler": str(exc)}
        if bis and (bis[:10] < von[:10] or (len(bis) > 10 and len(von) > 10 and bis <= von)):
            return {"fehler": f"Das Ende ({bis}) liegt vor dem Beginn ({von})."}
        bestehend = _pt.dublette(db, titel, von, bis)
        if bestehend and wenn_dublette == "melden":
            return {
                "status": "dublette_moeglich",
                "nicht_angelegt": True,
                "bestehender_termin": _pt.kurz(bestehend),
                "nachricht": (f"Es gibt schon einen privaten Termin „{bestehend.get('title')}“ "
                              "in diesem Zeitraum. Es wurde NICHTS angelegt."),
                "optionen": {
                    "aendern": "meeting_bearbeiten(meeting_id=..., ende=...) verlängert oder verschiebt ihn.",
                    "trotzdem_neu": "wenn_dublette='trotzdem_neu' legt einen zweiten an.",
                },
            }
        meeting_id = db.add_meeting({
            "application_id": None,
            "title": titel.strip(),
            "meeting_date": von,
            "meeting_end": bis,
            "meeting_type": "sonstiges",
            "location": ort or "",
            "notes": notizen or None,
            "status": status,
            "is_private": True,
        })
        tage = (b - v).days if _termin_zeit.ist_ganztaegig(von) else None
        ergebnis = {
            "status": "angelegt",
            "meeting_id": meeting_id,
            "privat": True,
            "von": von,
            "bis": bis or von,
            "nachricht": (f"Privater Termin „{titel.strip()}“ eingetragen: "
                          f"{_termin_zeit.lesbar(von)}"
                          + (f" bis {_termin_zeit.lesbar(bis)}" if bis else "")
                          + (f" ({tage} Tage)" if tage and tage > 1 else "") + "."),
            "hinweis": "Zählt nicht in Statistik, Aufwand und Bericht.",
        }
        if bestehend:
            ergebnis["dublette_uebersteuert"] = _pt.kurz(bestehend)
        return ergebnis

    @mcp.tool()
    def phantom_termine_bereinigen(
        dry_run: bool = True,
        termin_ids: list[str] = None,
    ) -> dict:
        """Findet Termine, die aus zitierten Mail-Zeitstempeln entstanden (#922).

        Belegter Fall: der Import EINER Mail mit Antwortverlauf legte VIER
        Termine an — die Sendezeiten der zitierten Vorgängermails, alle
        mit dem Mail-Betreff als Titel. Sie sind keine Dubletten (die
        Zeitpunkte liegen weit auseinander), sondern schlicht keine
        Termine; die #804-Pruefung greift dort nicht.

        Ohne Argumente: Report der verdächtigen Gruppen mit Begruendung.
        Mit `termin_ids` + `dry_run=False`: löscht genau diese Termine.

        Sicherheitsnetz: verdächtig ist nur, was ALLE Merkmale trägt —
        Mail-Betreff-Präfix im Titel (AW:/Re:/WG:/Fwd:), kein Link, keine
        Notizen, kein Ort, UND mindestens zwei gleich betitelte Einträge
        derselben Bewerbung. Ein einzelner Termin fällt nie darunter.
        Gelöscht wird NUR auf ausdrückliche Anweisung.

        Args:
            dry_run: True (Default) = nur zeigen, nichts loeschen.
            termin_ids: Termine, die gelöscht werden sollen.
        """
        from ..services.termin_dubletten import finde_phantom_termine

        if not termin_ids:
            gruppen = finde_phantom_termine(db)
            gesamt = sum(g["anzahl"] for g in gruppen)
            return {
                "status": "report",
                "gruppen": gruppen,
                "anzahl_gruppen": len(gruppen),
                "anzahl_termine": gesamt,
                "hinweis": (
                    "Zum Loeschen: phantom_termine_bereinigen("
                    "termin_ids=[...], dry_run=False). Bitte die Liste "
                    "VORHER mit dem Nutzer durchgehen — echte Termine mit "
                    "Betreff-Titel sind möglich, wenn sie ohne Link und "
                    "Notizen erfasst wurden."
                ) if gruppen else (
                    "Keine Phantom-Termine gefunden. Für echte Dubletten "
                    "(gleicher Zeitpunkt): termin_dubletten_bereinigen()."
                ),
            }

        if dry_run:
            return {
                "status": "vorschau",
                "wuerde_loeschen": termin_ids,
                "anzahl": len(termin_ids),
                "hinweis": "Mit dry_run=False wird tatsächlich gelöscht.",
            }

        geloescht, fehler = [], []
        for tid in termin_ids:
            try:
                db.delete_meeting(tid)
                geloescht.append(tid)
            except Exception as exc:  # noqa: BLE001
                fehler.append({"id": tid, "fehler": str(exc)[:120]})
        result = {
            "status": "bereinigt",
            "geloescht": geloescht,
            "anzahl": len(geloescht),
        }
        if fehler:
            result["fehler"] = fehler
        return result

    @mcp.tool()
    def termin_dubletten_bereinigen(
        dry_run: bool = True,
        master_id: str = "",
        duplikat_id: str = "",
    ) -> dict:
        """Findet und bereinigt doppelte Termine im Bestand (#804/D30).

        Ohne Argumente: Report aller Termin-Paare derselben Bewerbung im
        selben Zeitfenster (+/- 30 Minuten, abgesagte ausgenommen). Mit
        `master_id` + `duplikat_id`: führt genau dieses Paar zusammen —
        leere Felder des Masters werden aus dem Duplikat gefüllt, gefüllte
        bleiben unangetastet, danach wird das Duplikat gelöscht.

        Idempotent: ein zweiter Lauf findet das bereinigte Paar nicht mehr.

        Args:
            dry_run: True (Default) = nur zeigen, nichts aendern.
            master_id: Termin, der bestehen bleibt.
            duplikat_id: Termin, der nach dem Uebernehmen gelöscht wird.
        """
        from ..services.termin_dubletten import (
            finde_alle_dubletten, zusammenfuehren)

        if not master_id and not duplikat_id:
            paare = finde_alle_dubletten(db)
            return {
                "status": "report",
                "dubletten": paare,
                "anzahl": len(paare),
                "hinweis": (
                    "Zum Zusammenfuehren: termin_dubletten_bereinigen("
                    "master_id=..., duplikat_id=..., dry_run=False). Der "
                    "Master ist vorbelegt mit dem inhaltsreicheren Termin."
                ) if paare else "Keine Termin-Dubletten gefunden.",
            }
        if not (master_id and duplikat_id):
            return {"fehler": "master_id UND duplikat_id angeben — oder "
                              "beide weglassen für den Report."}
        if str(master_id) == str(duplikat_id):
            return {"fehler": "master_id und duplikat_id sind identisch."}

        _conn = db.connect()
        alle = {
            str(r["id"]): dict(r) for r in _conn.execute(
                "SELECT * FROM application_meetings WHERE id IN (?, ?)",
                (str(master_id), str(duplikat_id))).fetchall()
        }
        master, dupl = alle.get(str(master_id)), alle.get(str(duplikat_id))
        if not master or not dupl:
            return {"fehler": "Termin nicht gefunden. IDs liefert "
                              "meetings_anzeigen() oder der Report."}
        if master.get("application_id") != dupl.get("application_id"):
            return {"fehler": "Die Termine gehören zu verschiedenen "
                              "Bewerbungen — kein Zusammenfuehren."}
        if dry_run:
            from ..services.termin_dubletten import _MERGE_FELDER, _ist_leer
            wuerde = [f for f in _MERGE_FELDER
                      if _ist_leer(master.get(f)) and not _ist_leer(dupl.get(f))]
            return {
                "status": "vorschau",
                "master": {"id": master.get("id"), "titel": master.get("title"),
                           "datum": master.get("meeting_date")},
                "duplikat": {"id": dupl.get("id"), "titel": dupl.get("title")},
                "wuerde_uebernehmen": wuerde,
                "hinweis": "Mit dry_run=False ausführen.",
            }
        merge = zusammenfuehren(db, master, dupl)
        geloescht = False
        try:
            geloescht = bool(db.delete_meeting(dupl.get("id")))
        except Exception as e:
            return {"status": "teilweise", "ergaenzt": merge["ergaenzt"],
                    "fehler": f"Duplikat nicht geloescht: {e}"}
        return {
            "status": "zusammengefuehrt",
            "master_id": master.get("id"),
            "ergaenzte_felder": merge["ergaenzt"],
            "unveraendert": merge["behalten"],
            "duplikat_geloescht": geloescht,
        }

    @mcp.tool()
    @_mit_budget("meeting_bearbeiten", lese_tool="meetings_anzeigen")
    def meeting_bearbeiten(
        meeting_id: str,
        titel: str = "",
        datum: str = "",
        ort: str = "",
        platform: str = "",
        notizen: str = "",
        status: str = "",
        dauer_minuten: int = 0,
        ende: str = "",
        privat: str = "",
    ) -> dict:
        """Aktualisiert einen bestehenden Termin (#444), auch einen Privattermin (#1496).

        Nur die angegebenen Felder werden geaendert. Leere Strings bleiben unverändert.
        Nutze dies z.B. um einen Termin zu bestaetigen, zu verschieben oder Notizen zu ergänzen.

        Args:
            meeting_id: ID des Meetings (aus meetings_anzeigen)
            titel: Neuer Titel
            datum: Neues Datum/Uhrzeit (ISO-String)
            ort: Neuer Ort
            platform: Neue Plattform
            notizen: Neue Notizen (überschreibt bisherige)
            status: Neuer Status (geplant, bestaetigt, abgeschlossen, abgesagt, verschoben)
            dauer_minuten: Neue Dauer (0 = nicht aendern)
            ende: Neues Ende, z. B. Urlaub verlängern ('2027-01-10' = inklusive)
            privat: 'ja'/'nein' ('' = nicht ändern); ohne Bewerbung immer privat
        """
        updates: dict = {}
        if ende:
            from ..services import termin_zeit as _termin_zeit
            try:
                updates["meeting_end"] = _termin_zeit.normalisieren(ende)
            except ValueError as exc:
                return {"fehler": str(exc)}
        if privat:
            if privat not in ("ja", "nein"):
                return {"fehler": "privat muss 'ja' oder 'nein' sein."}
            if privat == "nein":
                from ..services import termin_folgen as _tf0
                alt = _tf0._termin(db, meeting_id)
                if alt and not alt.get("application_id"):
                    return {"fehler": "Ein Termin ohne Bewerbung bleibt privat. "
                                      "Verknüpfe ihn zuerst mit einer Bewerbung."}
            updates["is_private"] = 1 if privat == "ja" else 0
        if titel:
            updates["title"] = titel
        if datum:
            # #1102: Unlesbares wird benannt, nicht gespeichert.
            from ..services import termin_zeit as _termin_zeit
            try:
                updates["meeting_date"] = _termin_zeit.normalisieren(datum)
            except ValueError as exc:
                return {"fehler": str(exc)}
        if ort:
            updates["location"] = ort
        if platform:
            updates["platform"] = platform
        if notizen:
            updates["notes"] = notizen
        if status:
            if status not in _MEETING_STATUS:
                return {
                    "fehler": f"Ungültiger Status '{status}'.",
                    "erlaubte_status": sorted(_MEETING_STATUS),
                }
            updates["status"] = status
        if dauer_minuten:
            updates["duration_minutes"] = dauer_minuten

        if not updates:
            return {"fehler": "Keine Änderungen angegeben."}

        profile_id = db.get_active_profile_id()
        # #1123: Termin UND Folgen — dieselbe Regel wie im Dashboard.
        from ..services import termin_folgen
        try:
            ergebnis = termin_folgen.aendern(db, meeting_id, updates,
                                             profile_id=profile_id)
        except ValueError as exc:
            return {"fehler": str(exc)}
        if not ergebnis.pop("geaendert", False):
            return {"fehler": "Meeting nicht gefunden oder gehört nicht zum aktiven Profil."}
        return {
            "status": "aktualisiert",
            "meeting_id": meeting_id,
            "geaenderte_felder": list(updates.keys()),
            **ergebnis,
        }

    @mcp.tool()
    def meeting_loeschen(meeting_id: str, bestaetigung: bool = False) -> dict:
        """Löscht einen Termin (#444).

        ACHTUNG: Nicht rückgängig zu machen. Beim ersten Aufruf ohne
        Bestaetigung wird nur eine Rückfrage zurückgegeben.

        Args:
            meeting_id: ID des Meetings
            bestaetigung: Muss True sein um tatsächlich zu loeschen
        """
        profile_id = db.get_active_profile_id()
        if not bestaetigung:
            # #1148: die Vorschau nennt den Termin, statt nur seine ID zu wiederholen.
            from ..services import abhaengige_zeilen as _az
            from ..services import termin_folgen as _tf
            termin = _tf._termin(db, meeting_id)
            if not termin:
                return {"fehler": "Meeting nicht gefunden oder gehört nicht zum aktiven Profil."}
            vorschau = {
                "status": "bestaetigung_erforderlich",
                "meeting_id": meeting_id,
                "termin": {
                    "titel": termin.get("title"),
                    "datum": termin.get("meeting_date"),
                    "art": termin.get("meeting_type"),
                    "ort": termin.get("location"),
                },
                "hinweis": "Setze bestaetigung=True um den Termin unwiderruflich zu loeschen.",
            }
            try:
                app = _pg.bewerbung_des_aktiven_profils(db, termin.get("application_id") or "")
                if app:
                    vorschau["bewerbung"] = f"{app.get('title', '')} bei {app.get('company', '')}"
                zaehler = _az.mit_bezuegen_loeschen(
                    db, "application_meetings", meeting_id, dry_run=True)
                vorschau["folgen"] = _az.klartext(zaehler)
                vorschau["geloescht"] = zaehler["geloescht"]
                vorschau["geloest"] = zaehler["geloest"]
            except Exception as exc:  # noqa: BLE001 — die Vorschau darf nie scheitern
                logger.debug("Termin-Vorschau (#1148): %s", exc)
            return vorschau
        from ..services import termin_folgen
        ergebnis = termin_folgen.loeschen(db, meeting_id, profile_id=profile_id)
        if not ergebnis.pop("geloescht", False):
            return {"fehler": "Meeting nicht gefunden oder gehört nicht zum aktiven Profil."}
        return {"status": "geloescht", "meeting_id": meeting_id, **ergebnis}

    @mcp.tool()
    def meetings_anzeigen(bewerbung_id: str = "", tage: int = 30,
                          privat_ausblenden: bool = False) -> dict:
        """Zeigt Termine — entweder für eine bestimmte Bewerbung oder kommende im Zeitraum (#444).

        Args:
            bewerbung_id: Optional — wenn gesetzt, nur Termine zu dieser Bewerbung
            tage: Wenn keine Bewerbung angegeben: Anzahl Tage in die Zukunft (Default: 30)
            privat_ausblenden: True = private Termine weglassen
        """
        profile_id = db.get_active_profile_id()
        if bewerbung_id:
            app = _pg.bewerbung_des_aktiven_profils(db, bewerbung_id)
            if not app:
                return {"fehler": "Bewerbung nicht gefunden."}
            meetings = db.get_meetings_for_application(bewerbung_id, profile_id=profile_id)
            return {
                "status": "ok",
                "bewerbung": f"{app.get('title', '')} bei {app.get('company', '')}",
                "anzahl": len(meetings),
                "meetings": meetings,
            }
        meetings = db.get_upcoming_meetings(days=tage)
        for m in meetings:
            m["privat"] = bool(m.get("is_private"))
        if privat_ausblenden:
            meetings = [m for m in meetings if not m["privat"]]
        if not meetings:
            # v1.7.21 (#927): leere Liste ohne Angebot ist eine Sackgasse.
            return leer(
                {"status": "ok", "zeitraum_tage": tage, "anzahl": 0,
                 "meetings": []},
                f"Keine Termine in den nächsten {tage} Tagen.",
                "Sobald ein Gespräch vereinbart ist, sag es einfach "
                "Claude ('Interview am 3.9. um 14 Uhr bei ...') — der "
                "Termin landet dann hier, im Kalender und in der "
                "Vorbereitung. Zurückliegende Termine siehst du über "
                "die jeweilige Bewerbung.")
        return {
            "status": "ok",
            "zeitraum_tage": tage,
            "anzahl": len(meetings),
            "davon_privat": sum(1 for m in meetings if m["privat"]),
            "meetings": meetings,
        }

    # === E-Mails (#445) ====================================================
    # Schreibzugriff auf application_emails. Tools um E-Mails manuell mit
    # Bewerbungen zu verknuepfen, zu loeschen oder unmatched aufzulisten.

    @mcp.tool()
    def email_verknuepfen(email_id: str, bewerbung_id: str) -> dict:
        """Verknüpft eine eingegangene E-Mail mit einer Bewerbung (#445).

        Nutze dies für E-Mails die die Pipeline nicht automatisch zuordnen
        konnte oder die falsch zugeordnet wurden. Setze `bewerbung_id` auf den
        leeren String um die Verknüpfung zu entfernen (E-Mail wird wieder
        'unmatched').

        Args:
            email_id: ID der E-Mail (aus emails_anzeigen)
            bewerbung_id: ID der Bewerbung ODER leerer String zum Entkoppeln
        """
        profile_id = db.get_active_profile_id()
        email = db.get_email(email_id, profile_id=profile_id)
        if not email:
            # v1.7.0-beta.70 (#644): Fallback auf den Dokument-Store.
            # Hochgeladene .eml/.msg landen als `documents`, nicht als gepollte
            # `emails` — die IDs sehen identisch aus. Statt "E-Mail nicht
            # gefunden" pruefen wir ob es ein Mail-DOKUMENT mit der ID gibt
            # und verknuepfen transparent ueber linked_application_id.
            if bewerbung_id:
                app = _pg.bewerbung_des_aktiven_profils(db, bewerbung_id)
                if not app:
                    return {"fehler": "Bewerbung nicht gefunden."}
                try:
                    conn = db.connect()
                    doc = conn.execute(
                        "SELECT id FROM documents WHERE id=? "
                        "AND (profile_id=? OR profile_id IS NULL)",
                        (email_id, profile_id),
                    ).fetchone()
                    if doc:
                        conn.execute(
                            "UPDATE documents SET linked_application_id=? WHERE id=?",
                            (bewerbung_id, email_id),
                        )
                        conn.commit()
                        return {
                            "status": "verknuepft",
                            "document_id": email_id,
                            "bewerbung": f"{app.get('title', '')} bei {app.get('company', '')}",
                            "hinweis": (
                                "Die ID gehörte zu einem hochgeladenen "
                                "Mail-DOKUMENT (nicht zu einer gepollten "
                                "E-Mail) — über den Dokument-Store verknüpft."
                            ),
                        }
                except Exception:
                    pass
            return {
                "fehler": "Weder E-Mail noch Dokument mit dieser ID gefunden.",
                "hinweis": (
                    "IDs aus emails_anzeigen() sind E-Mails, IDs aus "
                    "dokumente_zur_analyse() sind Dokumente. Beide werden hier "
                    "akzeptiert — prüfe ob die ID stimmt."
                ),
            }

        if bewerbung_id:
            app = _pg.bewerbung_des_aktiven_profils(db, bewerbung_id)
            if not app:
                return {"fehler": "Bewerbung nicht gefunden."}
            changed = db.update_email(
                email_id, {"application_id": bewerbung_id}, profile_id=profile_id
            )
            if not changed:
                return {"fehler": "Verknüpfung konnte nicht aktualisiert werden."}
            return {
                "status": "verknuepft",
                "email_id": email_id,
                "bewerbung": f"{app.get('title', '')} bei {app.get('company', '')}",
                "betreff": email.get("subject", ""),
            }
        # bewerbung_id leer -> entkoppeln
        changed = db.update_email(
            email_id, {"application_id": None}, profile_id=profile_id
        )
        if not changed:
            return {"fehler": "Entkoppelung konnte nicht aktualisiert werden."}
        return {
            "status": "entkoppelt",
            "email_id": email_id,
            "betreff": email.get("subject", ""),
        }

    @mcp.tool()
    def email_loeschen(email_id: str, bestaetigung: bool = False) -> dict:
        """Löscht eine E-Mail aus der Datenbank (#445).

        Args:
            email_id: ID der E-Mail
            bestaetigung: Muss True sein um tatsächlich zu loeschen
        """
        profile_id = db.get_active_profile_id()
        email = db.get_email(email_id, profile_id=profile_id)
        if not email:
            return {"fehler": "E-Mail nicht gefunden."}
        if not bestaetigung:
            return {
                "status": "bestaetigung_erforderlich",
                "email_id": email_id,
                "betreff": email.get("subject", ""),
                "hinweis": "Setze bestaetigung=True um die E-Mail unwiderruflich zu loeschen.",
            }
        deleted = db.delete_email(email_id, profile_id=profile_id)
        if not deleted:
            return {"fehler": "E-Mail konnte nicht gelöscht werden."}
        return {"status": "geloescht", "email_id": email_id}

    @mcp.tool()
    def emails_anzeigen(bewerbung_id: str = "") -> dict:
        """Zeigt E-Mails — entweder zu einer Bewerbung oder alle nicht zugeordneten (#445).

        Args:
            bewerbung_id: Optional — wenn gesetzt, nur E-Mails dieser Bewerbung.
                          Leer = alle noch nicht zugeordneten E-Mails (unmatched).
        """
        profile_id = db.get_active_profile_id()
        if bewerbung_id:
            app = _pg.bewerbung_des_aktiven_profils(db, bewerbung_id)
            if not app:
                return {"fehler": "Bewerbung nicht gefunden."}
            emails = db.get_emails_for_application(bewerbung_id, profile_id=profile_id)
            return {
                "status": "ok",
                "bewerbung": f"{app.get('title', '')} bei {app.get('company', '')}",
                "anzahl": len(emails),
                "emails": emails,
            }
        emails = db.get_unmatched_emails()
        return {
            "status": "ok",
            "filter": "unmatched",
            "anzahl": len(emails),
            "emails": emails,
        }

    # === Follow-up Lifecycle (#453 / v1.5.7) ===

    @mcp.tool()
    def follow_up_erledigen(follow_up_id: str, notiz: str = "") -> dict:
        """Markiert einen Follow-up (Nachfass-Erinnerung) als erledigt.

        Auch findbar als: nachfass erledigt, nachfassen abhaken, follow up done.

        Args:
            follow_up_id: ID des Follow-ups
            notiz: Optionale Notiz zu wie es erledigt wurde (wird an die Bewerbung gehängt)
        """
        # #1094: dieselbe Pruefung wie im Dashboard, an einer Stelle
        from ..services import bewerbung_lebenszyklus as _lz
        erg = _lz.nachfassung_abschliessen(db, follow_up_id, "erledigt", notiz)
        if not erg["ok"]:
            return {"fehler": erg["fehler"]}
        return {
            "status": "erledigt",
            "follow_up_id": follow_up_id,
            "nachricht": "Nachfass als erledigt markiert.",
            # #1265 A10 (#1200): "Wo finde ich es?"
            "dashboard_link": _dashboard_link("aufgaben"),
            "wo_im_dashboard": "Aufgaben, Auswahl „Erledigte“",
        }

    @mcp.tool()
    def follow_up_hinfaellig(follow_up_id: str, grund: str = "") -> dict:
        """Markiert einen Follow-up als hinfaellig (z.B. weil Absage kam, kein Nachfassen mehr nötig).

        Auch findbar als: nachfass schliessen, nachfassen entfernen, follow up dismiss.

        Args:
            follow_up_id: ID des Follow-ups
            grund: Optional — warum hinfaellig (Absage erhalten, Bewerbung zurueckgezogen, ...)
        """
        from ..services import bewerbung_lebenszyklus as _lz
        erg = _lz.nachfassung_abschliessen(db, follow_up_id, "hinfaellig", grund)
        if not erg["ok"]:
            return {"fehler": erg["fehler"]}
        return {
            "status": "hinfaellig",
            "follow_up_id": follow_up_id,
        }

    @mcp.tool()
    def follow_up_verschieben(follow_up_id: str, neues_datum: str) -> dict:
        """Verschiebt ein geplantes Follow-up auf ein neues Datum.

        Args:
            follow_up_id: ID des Follow-ups
            neues_datum: Neues Datum (YYYY-MM-DD)
        """
        fu = db.get_follow_up(follow_up_id)
        if not fu:
            return {"fehler": "Follow-up nicht gefunden."}
        if fu.get("status") != "geplant":
            return {"fehler": f"Nur geplante Follow-ups können verschoben werden (aktuell: {fu.get('status')})."}
        db.update_follow_up(follow_up_id, {"scheduled_date": neues_datum})
        return {"status": "verschoben", "follow_up_id": follow_up_id, "neues_datum": neues_datum}

    @mcp.tool()
    def follow_up_bearbeiten(follow_up_id: str, text: str) -> dict:
        """v1.7.12 (#816, D34): setzt oder ändert den INHALT einer
        Nachfassung nachträglich.

        Bisher gab es dafür keinen Weg — follow_up_verschieben ändert
        nur das Datum, und ein leerer Reminder blieb leer. Der Text soll
        sagen, WAS zu tun ist: an wen, worauf bezogen, über welchen
        Kanal.

        Args:
            follow_up_id: ID des Follow-ups (nachfass_anzeigen zeigt sie).
            text: Die Handlungsanweisung (ersetzt den bisherigen Inhalt).
        """
        fu = db.get_follow_up(follow_up_id)
        if not fu:
            return {"fehler": "Follow-up nicht gefunden."}
        if not (text or "").strip():
            return {"fehler": "text darf nicht leer sein — genau der leere "
                              "Reminder ist das Problem (#816)."}
        db.update_follow_up(follow_up_id, {"template": text.strip()})
        return {"status": "aktualisiert", "follow_up_id": follow_up_id,
                "text": text.strip()}

    # === v1.7.0-beta.6: Bewerbungsaufwand (#568) ===

    @mcp.tool()
    def meeting_aufwand_setzen(
        meeting_id: str,
        runde: int = None,
        vorbereitung_minuten: int = None,
        reise_modus: str = "",
        reisekosten_brutto: float = None,
        reisekosten_erstattet: float = None,
    ) -> dict:
        """Setzt Aufwand-Daten an einem bestehenden Termin (#568).

        Args:
            meeting_id: ID des Termins.
            runde: Welche Interview-Runde (1, 2, 3...) bei Mehr-Runden-Interviews.
            vorbereitung_minuten: Wieviel Zeit floss in Vorbereitung (Recherche,
                Folien, Antworten üben).
            reise_modus: 'vor_ort' / 'video' / 'telefon' / 'hybrid'.
            reisekosten_brutto: Selbst getragene Reisekosten in EUR.
            reisekosten_erstattet: Davon vom Arbeitgeber erstattet (zur Differenz-
                Auswertung).
        """
        ok = db.update_meeting_aufwand(
            meeting_id,
            runde_nr=runde,
            vorbereitungszeit_min=vorbereitung_minuten,
            reise_modus=reise_modus or None,
            reisekosten_brutto=reisekosten_brutto,
            reisekosten_erstattet=reisekosten_erstattet,
        )
        if not ok:
            return {"fehler": "Meeting nicht gefunden oder keine Änderungen angegeben."}
        return {"status": "aktualisiert", "meeting_id": meeting_id}

    @mcp.tool()
    def kosten_erfassen(
        kategorie: str,
        betrag_eur: float,
        beschreibung: str = "",
        bewerbung_id: str = "",
        datum: str = "",
    ) -> dict:
        """Erfasst eine Kosten-Position (z.B. Tool-Abo, Prüfungs-Gebühr) (#568).

        Args:
            kategorie: 'tool' | 'pruefung' | 'reise' | 'fortbildung' | 'sonstiges'.
            betrag_eur: Betrag in EUR (positive Zahl).
            beschreibung: Was war es genau (z.B. 'LinkedIn Premium 1 Monat').
            bewerbung_id: Optional eine Bewerbung verknüpfen.
            datum: ISO-Datum wann angefallen. Leer = heute.
        """
        valid = ("tool", "pruefung", "reise", "fortbildung", "sonstiges")
        if kategorie not in valid:
            return {"fehler": f"kategorie muss eines von {valid} sein."}
        if betrag_eur < 0:
            return {"fehler": "Betrag muss >= 0 sein."}
        from ..services.typed_ids import strip_prefix
        from datetime import datetime as _dt
        _app_id = strip_prefix(bewerbung_id) if bewerbung_id else None
        # #1148: eine erfundene Bewerbungs-ID legte eine verwaiste Zeile an.
        if _app_id and not _pg.bewerbung_des_aktiven_profils(db, _app_id):
            return {"fehler": ("Bewerbung nicht gefunden — die Kosten wurden nicht "
                               "gespeichert. Prüfe die ID mit bewerbungen_anzeigen().")}
        # #1148: dieselbe Zahlung, eben erst erfasst, ist eine Wiederholung.
        from ..services import doppelanlage as _da
        _datum = datum or _dt.now().date().isoformat()
        _schon = _da.kosten_wiederholung(
            db, _app_id, kategorie, betrag_eur, beschreibung, _datum)
        if _schon:
            antwort = _da.antwort(
                "kosten", _schon, "Diese Zahlung (gleiche Angaben, eben erst erfasst)",
                "Ist es eine zweite, gleich hohe Zahlung, ändere die Beschreibung.")
            antwort["kosten_id"] = _schon
            return antwort
        try:
            cid = db.add_application_cost({
                "application_id": _app_id,
                "kind": kategorie,
                "amount": betrag_eur,
                "description": beschreibung or None,
                "incurred_at": _datum,
            })
        except ValueError as e:
            return {"fehler": str(e)}
        return {"status": "gespeichert", "kosten_id": cid}

    @mcp.tool()
    def kosten_anzeigen(bewerbung_id: str = "", kategorie: str = "") -> dict:
        """Listet Kostenpositionen, optional gefiltert (#568)."""
        from ..services.typed_ids import strip_prefix
        items = db.list_application_costs(
            application_id=strip_prefix(bewerbung_id) if bewerbung_id else None,
            kind=kategorie,
        )
        total = sum((c.get("amount") or 0) for c in items)
        return {
            "anzahl": len(items),
            "summe_eur": round(total, 2),
            "kosten": items,
        }

    @mcp.tool()
    def kosten_loeschen(kosten_id: str) -> dict:
        """Löscht eine Kosten-Position."""
        ok = db.delete_application_cost(kosten_id)
        return {"status": "geloescht" if ok else "nicht_gefunden"}

    # === v1.7.0-beta.20: Recruiter-Anfrage-Tools ===
    # Ein Recruiter meldet sich, ich entscheide gegen die Stelle ohne mich
    # ueberhaupt zu bewerben. Das ist KEINE Bewerbung — es darf also keinen
    # applications-Eintrag geben (verfaelscht sonst die Statistik). Die
    # Stelle wird trotzdem in jobs angelegt (fuer Markt-Beobachtung) und
    # sofort dismissed.

    @mcp.tool()
    def recruiter_anfrage_ablehnen(
        firma: str,
        titel: str,
        grund: str,
        notizen: str = "",
        url: str = "",
    ) -> dict:
        """Lehnt eine Recruiter-Anfrage ab OHNE Bewerbung anzulegen.

        Wann nutzen: Ein Recruiter (LinkedIn-DM, E-Mail, Anruf) bietet eine
        Stelle an. Du entscheidest sofort dagegen — Standort passt nicht,
        Branche stimmt nicht, Gehalt unrealistisch, Tonalität unprofessionell
        etc. Es kommt zu KEINER Bewerbung.

        Was passiert:
        1. Eine Stelle wird in `jobs` angelegt (source='recruiter_inbound')
        2. Diese Stelle wird sofort dismissed (is_active=0, dismiss_reason=grund)
        3. KEIN applications-Eintrag wird angelegt
        4. Notizen werden in research_notes der Stelle gespeichert

        Vorteil ggü. bewerbung_erstellen(status='zurueckgezogen'):
        - Track-Record-Statistik bleibt sauber (zählt nicht als 'submitted')
        - Markt-Beobachtung trotzdem möglich (Stelle ist im Bestand)
        - Semantisch korrekt: keine Bewerbung war geplant, also keine erfasst

        Args:
            firma: Firma die angefragt hat
            titel: Stellentitel der angefragten Position
            grund: Warum abgelehnt (z.B. 'standort', 'gehalt', 'branche')
            notizen: Optional ausführlicher Notiz für's Recherche-Archiv
            url: Optionaler Link zur Anfrage / Stelle
        """
        if not firma or not titel:
            return {"fehler": "firma und titel sind Pflichtfelder."}
        if not grund:
            return {"fehler": "grund ist Pflicht — sonst lernt PBP nichts über Ablehnungsmuster."}

        from ..job_scraper import stelle_hash
        from datetime import datetime as _dt
        h = stelle_hash("recruiter_inbound", f"{firma}-{titel}")
        notiz_block = (
            f"[{_dt.now().strftime('%Y-%m-%d')}] Recruiter-Anfrage abgelehnt. "
            f"Grund: {grund}."
        )
        if notizen:
            notiz_block += f" Notizen: {notizen}"

        # Stelle anlegen (oder finden falls Hash schon existiert)
        existing = db.get_job(h)
        if existing:
            target_hash = existing["hash"]
            # v1.7.70 (#956): das Protokoll geht nach `dismiss_note`,
            # nicht in den Firmen-Recherche-Notizblock. Ein
            # Aussortier-Vermerk ist keine Recherche — er stand dort
            # nur, weil die Spalte zufaellig ein Freitextfeld an der
            # Stelle war. `dismiss_job` unten nimmt ihn entgegen.
        else:
            db.save_jobs([{
                "hash": h,
                "title": titel,
                "company": firma,
                "url": url or "",
                "source": "recruiter_inbound",
                "description": notiz_block,
                "score": 0,
            }])
            target_hash = h

        # Sofort ausmustern — samt Protokolltext (#956)
        # #1288: ein Werkzeug fuer Claude - Herkunft "claude", nicht "ich".
        db.dismiss_job(target_hash, reason=grund, herkunft="claude", notiz=notiz_block)

        # Lerneffekt: dismiss_count fuer den Grund hochzaehlen damit
        # AblehnungsMuster-Statistik den Inbound-Pfad mitbekommt
        # #1297: gezaehlt wird der GESPEICHERTE (normalisierte) Grund - der
        # Zaehler legt keinen neuen Grund mehr an ('standort' entstand so
        # frueher als eigener Grund neben zu_weit_entfernt).
        try:
            from ..services.ablehnungsgruende import gruende_aus_wert
            _gespeichert = (db.get_job(target_hash) or {}).get("dismiss_reason")
            db.increment_dismiss_reason_usage(gruende_aus_wert(_gespeichert) or [grund])
        except Exception:
            pass

        return {
            "status": "abgelehnt",
            "stelle_hash": target_hash,
            "firma": firma,
            "titel": titel,
            "grund": grund,
            "nachricht": (
                f"Recruiter-Anfrage von {firma} ({titel}) als "
                f"'{grund}' abgelehnt. KEIN Bewerbungs-Eintrag erzeugt — "
                "deine Statistik bleibt sauber."
            ),
        }

    @mcp.tool()
    def bewerbung_zu_anfrage_konvertieren(
        bewerbung_id: str,
        grund: str = "war_nur_anfrage",
        bestaetigung: bool = False,
    ) -> dict:
        """Konvertiert einen fälschlich angelegten Bewerbungseintrag zu einer abgelehnten Recruiter-Anfrage.

        Wann nutzen: Beim Audit der Bewerbungsliste fällt auf, dass ein Eintrag
        mit Status 'zurueckgezogen' oder 'abgelehnt' eigentlich nie eine Bewerbung
        war — es war nur eine Anfrage die du sofort abgelehnt hast. Dieses Tool:

        1. Löscht den applications-Eintrag (Statistik bleibt sauber) — samt
           Verlauf, Terminen, Aufgaben, Nachfassungen und Reflexionen
        2. Behält die verknüpfte Stelle, dismisst sie mit dem gegebenen Grund
        3. Legt einen Notiztext (Status, Notizen, Absagegrund; höchstens 500
           Zeichen) an der Stelle ab — NUR dieser Text bleibt von der Bewerbung

        ACHTUNG: Der erste Aufruf zeigt nur die Vorschau mit den Zahlen. Erst
        mit bestaetigung=True wird umgewandelt, und die Bewerbung wird nur
        gelöscht, wenn die Stelle vorher sicher aussortiert werden konnte.

        Args:
            bewerbung_id: ID der zu konvertierenden Bewerbung
            grund: Dismiss-Reason für die Stelle (default 'war_nur_anfrage')
            bestaetigung: Muss True sein, damit wirklich umgewandelt wird
        """
        app = _pg.bewerbung_des_aktiven_profils(db, bewerbung_id)
        if not app:
            return {"fehler": "Bewerbung nicht gefunden."}
        if app.get("status") not in ("zurueckgezogen", "abgelehnt", "in_vorbereitung"):
            return {
                "fehler": (
                    f"Konvertierung nur erlaubt für Status zurueckgezogen, "
                    f"abgelehnt oder in_vorbereitung. Aktuell: {app.get('status')}."
                )
            }

        from datetime import datetime as _dt
        notiz_archiv = (
            f"[{_dt.now().strftime('%Y-%m-%d')}] Konvertiert von "
            f"applications->dismissed. Ursprünglicher Status: "
            f"{app.get('status')}. "
        )
        if app.get("notes"):
            notiz_archiv += f"Notizen: {app['notes']}"
        if app.get("rejection_reason"):
            notiz_archiv += f" Rejection: {app['rejection_reason']}"

        # v1.7.147 (#1145): "konvertieren" klang nach Umwandeln und LOESCHTE
        # die Bewerbung samt Terminen, Reflexionen und Aufgaben, ohne
        # Vorschau. Gesichert wurde nur dieser Notiztext, und auch er nur
        # bis 500 Zeichen (db.dismiss_job kuerzt). Jetzt: erst die Vorschau
        # mit Zahlen, dieselbe Rechnung wie bei bewerbung_loeschen.
        from ..services import abhaengige_zeilen
        archiv_laenge = len(notiz_archiv)
        job_hash = app.get("job_hash")
        if not bestaetigung:
            vorschau = db.delete_application(bewerbung_id, dry_run=True)
            return {
                "status": "bestaetigung_erforderlich",
                "bewerbung": f"{app.get('title', '')} bei {app.get('company', '')}",
                "folgen": abhaengige_zeilen.klartext(vorschau),
                "geloescht": vorschau["geloescht"],
                "geloest": vorschau["geloest"],
                "stelle": (
                    "Die verknüpfte Stelle wird aussortiert."
                    if job_hash else
                    "Es ist keine Stelle verknüpft: PBP legt eine neue an "
                    "(Quelle recruiter_inbound) und sortiert sie aus."),
                "archiv_notiz": {
                    "zeichen": archiv_laenge,
                    "gespeichert_bis": 500,
                    "gekuerzt": archiv_laenge > 500,
                },
                "hinweis": (
                    "Von der Bewerbung bleibt nur der Notiztext an der Stelle "
                    "(Status, Notizen, Absagegrund). Verlauf, Termine, "
                    "Aufgaben und Reflexionen gehen verloren. Setze "
                    "bestaetigung=True, um wirklich umzuwandeln — oder "
                    "bewerbung_status_aendern(..., 'zurueckgezogen'), wenn "
                    "die Bewerbung bleiben soll."),
            }

        # Die Stelle MUSS sicher aussortiert sein, bevor etwas geloescht
        # wird. Bis v1.7.146 schluckte `except Exception: pass` jeden
        # Fehler, und `dismiss_job` meldet "nichts geschehen" als False —
        # der Rueckgabewert wurde nie gelesen. Danach wurde trotzdem
        # geloescht.
        def _archivieren(hash_):
            try:
                return bool(db.dismiss_job(hash_, reason=grund, herkunft="claude",
                                           notiz=notiz_archiv))
            except Exception as exc:
                logger.warning("Archivieren der Stelle %s fehlgeschlagen: %s", hash_, exc)
                return False

        if job_hash:
            archiviert = _archivieren(job_hash)
        else:
            # Keine Stelle verknuepft — neue inbound-Stelle aus den Bewerbungs-Daten anlegen
            from ..job_scraper import stelle_hash
            h = stelle_hash("recruiter_inbound", f"{app['company']}-{app['title']}")
            try:
                db.save_jobs([{
                    "hash": h,
                    "title": app["title"],
                    "company": app["company"],
                    "url": app.get("url") or "",
                    "source": "recruiter_inbound",
                    "description": notiz_archiv,
                    "score": 0,
                }])
                archiviert = _archivieren(h)
            except Exception as exc:
                logger.warning("Anlegen der Stelle %s fehlgeschlagen: %s", h, exc)
                archiviert = False
            job_hash = h
        if not archiviert:
            return {
                "status": "abgebrochen",
                "fehler": ("Die Stelle konnte nicht sicher aussortiert werden — "
                           "die Bewerbung wurde NICHT gelöscht."),
                "stelle_hash": job_hash,
                "naechster_schritt": (
                    "Prüfe die Stelle mit stellen_anzeigen(filter='alle') "
                    "und versuche es erneut; die Bewerbung ist unverändert."),
            }

        # Bewerbung loeschen — mit allem, was an ihr haengt (dieselbe
        # Funktion wie bewerbung_loeschen)
        befund = db.delete_application(bewerbung_id)
        # Verifikation: ist sie wirklich weg?
        check = _pg.bewerbung_des_aktiven_profils(db, bewerbung_id)
        antwort = {
            "status": "konvertiert" if check is None else "fehlgeschlagen",
            "bewerbung_id": bewerbung_id[:8],
            "stelle_hash": job_hash,
            "grund": grund,
            "nachricht": (
                f"Bewerbung {bewerbung_id[:8]} ({app.get('company')}/"
                f"{app.get('title')}) zu Recruiter-Anfrage konvertiert. "
                "Statistik wird ab sofort sauber sein."
            ),
            "archiv_notiz_gekuerzt": archiv_laenge > 500,
        }
        if isinstance(befund, dict) and "geloescht" in befund:
            antwort["folgen"] = abhaengige_zeilen.klartext(befund)
        return antwort


    @mcp.tool()
    def aufwand_uebersicht(bewerbung_id: str = "") -> dict:
        """Aggregiert den Aufwand pro Bewerbung oder über alles (#568).

        Liefert: Reisekosten brutto/erstattet/netto, Vorbereitungszeit-Summe
        in Minuten, Termin-Dauer in Minuten, Anzahl Termine, Summe sonstiger
        Kosten.
        """
        from ..services.typed_ids import strip_prefix
        bid = strip_prefix(bewerbung_id) if bewerbung_id else None
        return db.get_aufwand_summary(application_id=bid)

    # === Abschluss-Flow (#455 / v1.5.7) ===

    @mcp.tool()
    def position_aus_bewerbung_uebernehmen(
        bewerbung_id: str,
        start_date: str = "",
        description: str = "",
    ) -> dict:
        """Übernimmt Titel und Firma einer angenommenen Bewerbung als neue Profil-Position.

        Gedacht für den Abschluss-Flow nach Status=angenommen: die frischen Daten
        (Stelle, Firma, Startdatum) werden als neue `positions`-Zeile im Profil angelegt,
        ohne Daten doppelt eingeben zu müssen.

        Args:
            bewerbung_id: ID der angenommenen Bewerbung
            start_date: Start-Datum (YYYY-MM-DD). Leer = heute.
            description: Optionale Beschreibung der Rolle.
        """
        app = _pg.bewerbung_des_aktiven_profils(db, bewerbung_id)
        if not app:
            return {"fehler": "Bewerbung nicht gefunden."}
        if not app.get("title") or not app.get("company"):
            return {"fehler": "Bewerbung hat keine Stelle oder Firma hinterlegt."}
        from datetime import datetime as _dt
        effective_start = start_date or _dt.now().date().isoformat()
        position_id = db.add_position({
            "title": app["title"],
            "company": app["company"],
            "start_date": effective_start,
            "end_date": "",
            "is_current": 1,
            "description": description or f"Uebernommen aus Bewerbung {bewerbung_id[:8]}",
        })
        try:
            db.add_application_note(
                bewerbung_id,
                f"Position ins Profil uebernommen (position_id={position_id}, Start {effective_start})."
            )
        except Exception:
            pass
        return {
            "status": "uebernommen",
            "position_id": position_id,
            "titel": app["title"],
            "firma": app["company"],
            "start": effective_start,
            "nachricht": f"Position '{app['title']}' bei {app['company']} als aktuelle Stelle im Profil angelegt.",
        }

    # === Post-Interview-Reflexion (#464, v1.7.0-beta.49) ============

    @mcp.tool()
    def interview_reflexion_speichern(
        bewerbung_id: str,
        was_lief_gut: str = "",
        was_lief_schlecht: str = "",
        was_war_ueberraschend: str = "",
        gefuehl: int = 0,
        next_steps: str = "",
        wiederverwendbare_antwort: str = "",
        meeting_id: str = "",
        reflexion_id: str = "",
    ) -> dict:
        """v1.7.0-beta.49 (#464): Strukturierte Reflexion nach einem Interview.

        Statt Freitext in `bewerbung_notiz` wird hier ein strukturierter
        Fragebogen abgelegt — wiederverwendbar bei der nächsten
        Interview-Vorbereitung. Erste Stufe von #452 (Interview-
        Training-Arc).

        v1.7.12 (#824, D31): Jeder Aufruf legt eine NEUE Reflexion an —
        bei zweistufigen Verfahren gehört zu jedem Gespräch eine eigene.
        (Vorher überschrieb der zweite Aufruf die erste; die Nachbereitung
        des Erstgesprächs war damit weg.) Zum Nachbearbeiten einer
        bestehenden Reflexion `reflexion_id` übergeben. Alle Felder
        optional — zwei ausgefüllte Felder sind besser als keine.

        Teilnehmer des Gesprächs werden als Kontakte am TERMIN erfasst:
        kontakt_verknuepfen(kontakt_id, ziel_typ='meeting',
        ziel_id=<meeting_id>, rolle='fachlicher Gegenpart'). Unbekannte
        Namen als Kontakt "Rolle, Name unbekannt" anlegen — die ehrliche
        Lücke ist wertvoller als ein leeres Feld.

        Args:
            bewerbung_id: ID der Bewerbung (akzeptiert auch kurzen Hash).
            was_lief_gut: was hast du gut hinbekommen? (1-3 Sätze)
            was_lief_schlecht: wo hat es geknirscht? (1-3 Sätze)
            was_war_ueberraschend: was hast du NICHT erwartet? (Frage,
                Stimmung, Ablauf)
            gefuehl: 1 (mies) bis 5 (super) — Bauchgefühl direkt nach Interview
            next_steps: was macht der User als nächstes? (Nachfass, warten, ...)
            wiederverwendbare_antwort: Falls eine konkrete Antwort gut
                lief — für die Stilarchiv-Wiederverwendung.
            meeting_id: Optional — der Termin, zu dem das Gespräch gehört
                (meetings_anzeigen liefert die IDs). Erstgespräch läuft
                anders als Endrunde; die Auswertung unterscheidet das.
            reflexion_id: Optional — bestehende Reflexion nachbearbeiten
                statt eine neue anzulegen. Nur übergebene Felder aendern
                sich.
        """
        from ..services.typed_ids import strip_prefix
        bid = strip_prefix(bewerbung_id)
        app = _pg.bewerbung_des_aktiven_profils(db, bid)
        if not app:
            return {"fehler": "Bewerbung nicht gefunden",
                    "bewerbung_id": bewerbung_id}
        if gefuehl and not 1 <= int(gefuehl) <= 5:
            return {"fehler": "gefuehl muss zwischen 1 und 5 liegen"}

        if reflexion_id:
            daten = {}
            if was_lief_gut:
                daten["was_lief_gut"] = was_lief_gut
            if was_lief_schlecht:
                daten["was_lief_schlecht"] = was_lief_schlecht
            if was_war_ueberraschend:
                daten["was_war_ueberraschend"] = was_war_ueberraschend
            if gefuehl:
                daten["gefuehl"] = int(gefuehl)
            if next_steps:
                daten["next_steps"] = next_steps
            if wiederverwendbare_antwort:
                daten["wiederverwendbare_antwort"] = wiederverwendbare_antwort
            if meeting_id:
                daten["meeting_id"] = strip_prefix(meeting_id)
            neu = db.update_interview_reflection(int(reflexion_id), daten)
            if neu is None:
                return {"fehler": "Reflexion nicht gefunden",
                        "reflexion_id": reflexion_id}
            return {"status": "aktualisiert", "reflexion_id": neu["id"],
                    "bewerbung_id": bewerbung_id,
                    "firma": app.get("company")}

        rid = db.add_interview_reflection(bid, {
            "was_lief_gut": was_lief_gut,
            "was_lief_schlecht": was_lief_schlecht,
            "was_war_ueberraschend": was_war_ueberraschend,
            "gefuehl": int(gefuehl) if gefuehl else None,
            "next_steps": next_steps,
            "wiederverwendbare_antwort": wiederverwendbare_antwort,
        }, meeting_id=strip_prefix(meeting_id) if meeting_id else "")
        # Auch eine kurze Notiz an die Bewerbung haengen damit die Reflexion
        # im Verlauf sichtbar ist
        try:
            db.add_application_note(
                bid, "Interview-Reflexion gespeichert (siehe interview_reflexion_lesen)."
            )
        except Exception:
            pass
        vorhandene = db.get_interview_reflections(bid)
        result = {
            "status": "gespeichert",
            "reflexion_id": rid,
            "bewerbung_id": bewerbung_id,
            "firma": app.get("company"),
            "stelle": app.get("title"),
            # #1265 A10 (#1200): "Wo finde ich es?"
            "dashboard_link": _dashboard_link("bewerbungen", app["id"]),
            "wo_im_dashboard": "Bewerbungen › diese Bewerbung › Interview-Nachbereitung",
        }
        if len(vorhandene) > 1:
            result["hinweis"] = (
                f"Das ist Reflexion Nr. {len(vorhandene)} zu dieser "
                "Bewerbung — jede bleibt erhalten (#824). Nachbearbeiten "
                "per reflexion_id.")
        return result

    @mcp.tool()
    def interview_reflexion_lesen(bewerbung_id: str) -> dict:
        """Liest ALLE Reflexionen zu einer Bewerbung, neueste zuerst (#824).

        Leer wenn keine vorhanden. Vor einem Folgegespräch lesen: was
        lief beim letzten Mal, wer war dabei (Kontakte am Termin), was
        waren die offenen Punkte.
        """
        from ..services.typed_ids import strip_prefix
        bid = strip_prefix(bewerbung_id)
        rs = db.get_interview_reflections(bid)
        if not rs:
            return {"status": "leer",
                    "bewerbung_id": bewerbung_id,
                    "hinweis": "Noch keine Reflexion gespeichert. "
                               "Nutze interview_reflexion_speichern."}
        return {"status": "vorhanden", "anzahl": len(rs),
                "reflexionen": rs,
                # Alt-Feld fuer bestehende Aufrufer: die neueste.
                "reflexion": rs[0]}

    @mcp.tool()
    def interview_reflexion_loeschen(reflexion_id: str,
                                     bestaetigung: bool = False) -> dict:
        """Entfernt eine versehentlich angelegte Reflexion (#824).

        Zwei Schritte (H27): ohne bestaetigung=True kommt nur, was
        gelöscht würde. Die IDs stehen in interview_reflexion_lesen bzw.
        interview_reflexionen_anzeigen.
        """
        if not bestaetigung:
            row = db.connect().execute(
                "SELECT id, application_id, created_at, was_lief_gut "
                "FROM interview_reflections WHERE id=? AND "
                "(profile_id=? OR profile_id IS NULL)",
                (int(reflexion_id), db.get_active_profile_id())).fetchone()
            if not row:
                return {"status": "nicht_gefunden", "reflexion_id": reflexion_id}
            return {"status": "vorschau", "reflexion_id": reflexion_id,
                    "angelegt": row["created_at"],
                    "anfang": (row["was_lief_gut"] or "")[:120],
                    "hinweis": ("Noch nichts gelöscht. Die Reflexion ist "
                                "eigener Text und lässt sich nicht "
                                "wiederherstellen. Zum Loeschen erneut mit "
                                "bestaetigung=True aufrufen.")}
        ok = db.delete_interview_reflection(int(reflexion_id))
        return {"status": "geloescht" if ok else "nicht_gefunden",
                "reflexion_id": reflexion_id}

    @mcp.tool()
    def interview_lehren_auswerten() -> dict:
        """Quer-Auswertung über ALLE Interview-Reflexionen (#824, D31).

        Regelbasiert, ohne Sprachmodell: Antwortarchiv (alle
        wiederverwendbaren Antworten mit Herkunft), wiederkehrende
        Selbstkritik und Überraschungen (mit Fallzahl — Beobachtung,
        keine Bewertung), Bauchgefühl gegen tatsächlichen Ausgang, offene
        nächste Schritte aus laufenden Verfahren.

        Muster werden erst ab 4 Reflexionen ausgewiesen (#798-Regel:
        zwei Vorkommen sind kein Muster). Nutze das VOR einer
        Gesprächsvorbereitung — die wiederkehrenden Überraschungen
        sind die Fragen, die in der Recherche bisher fehlten.
        """
        from ..services.interview_lehren import lehren_auswerten
        return lehren_auswerten(db)

    @mcp.tool()
    def interview_reflexionen_anzeigen(limit: int = 20) -> dict:
        """Liste der letzten Interview-Reflexionen (für Lerneffekt vor nächstem Interview).

        Sortiert nach updated_at desc. Zeigt firma + stelle + gefuehl
        + Kurz-Auszug pro Eintrag. Hilft beim Pre-Interview-Lesen:
        was lief gut bei ähnlichen Stellen, was war überraschend.
        """
        items = db.list_interview_reflections(limit=max(1, min(int(limit), 100)))
        if not items:
            # v1.7.21 (#927): gerade hier zaehlt der Hinweis — die
            # Nachbereitung ist der Teil, den man am leichtesten
            # vergisst, und der am meisten fuer das naechste Gespraech
            # bringt.
            return leer(
                {"anzahl": 0, "reflexionen": []},
                "Noch keine Gesprächs-Nachbereitung erfasst.",
                "Nach einem Gespräch lohnt es sich, die Eindrücke "
                "festzuhalten, solange sie frisch sind: welche Fragen "
                "kamen, was lief gut, was hat gefehlt. Speichern mit "
                "interview_reflexion_speichern(bewerbung_id, ...) — vor "
                "dem nächsten Gespräch liest PBP das wieder vor.")
        return {
            "anzahl": len(items),
            "reflexionen": items,
        }
