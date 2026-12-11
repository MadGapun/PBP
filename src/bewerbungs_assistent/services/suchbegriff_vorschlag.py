"""Suchbegriffe aus dem Profil vorschlagen — eine Frage, eine Funktion (#1369, #744/#745).

Die Frage: *Welche Suchbegriffe passen zu diesem Profil, solange es keinen Stellen-Bestand gibt?*
Bis 1.9.0-beta.1 stand die Antwort als innere Hilfsfunktion im Werkzeug `keyword_vorschlaege`
(tools/analyse.py). Das Dashboard konnte sie nicht fragen; wer PBP ohne Claude einrichtete, musste
seine Suchbegriffe ohne Vorschlag tippen. Jetzt fragen BEIDE Wege hier: das Werkzeug (Feld
`profil_vorschlaege`) und `GET /api/suchbegriffe/profil-vorschlag` für die Seite „Suche & Bewertung“.

Seit 1.9.0-beta.3 (#1467) wohnt hier auch die zweite Frage: *Welche Begriffe unterscheiden im
Stellenbestand die guten von den schlechten Stellen?* (`aus_bestand`). Das Werkzeug und
`GET /api/keyword-suggestions` rechneten sie bis dahin jedes für sich.

Regeln:

* Lokale KI bevorzugt (EXTRACT_KEYWORDS, nur mit eingeschalteter Funktion „stellenanalyse“),
  sonst Heuristik: gespeicherte Jobtitel als Pflicht-, fachliche Kenntnisse (Fach, Werkzeug, Methode)
  nach heutigem Stand (#1264) als Wunschbegriffe.
* Was schon in einer Liste steht, wird nicht noch einmal vorgeschlagen.
* **Nie eine stille Änderung:** hier wird nur vorgeschlagen. Übernommen wird erst, wenn der Mensch
  bestätigt (Dashboard: Knopf „Übernehmen“; Claude: `suchkriterien_setzen` nach Rückfrage).

Abgrenzung: `suchbegriff_abgleich` prüft BESTEHENDE Listen gegen das Profil (fehlende Kenntnisse,
Widersprüche, Rahmenbegriffe). Dieses Modul schlägt für LEERE oder dünne Listen Begriffe aus dem
Profil vor. Zwei Fragen, zwei Module; ein Test hält fest, dass es beide gibt.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)

#: Kategorien von Kenntnissen, die als Suchbegriff taugen (Sprachen und Soziales nicht).
FACHLICHE_KATEGORIEN = ("fachlich", "tool", "methodisch")


def aus_profil(db: Any, muss: list, plus: list, ausschluss: list) -> Optional[dict]:
    """Vorschläge aus dem Profil. ``None`` heißt: es gibt kein Profil.

    Rückgabe: ``{"quelle": "lokale_ki" | "heuristik_profil", "datenquelle": <Satz>,
    "muss": [...], "plus": [...]}``.
    """
    from .profile_service import stufe_heute

    profile = db.get_profile()
    if not profile:
        return None

    vorhandene = list(muss) + list(plus) + list(ausschluss)
    bereits = {str(v).lower() for v in vorhandene}
    quelle = "heuristik_profil"
    vorschlag_muss: list = []
    vorschlag_plus: list = []

    # F24 (#745): lokale KI bevorzugt — Feature-Gate + Verfuegbarkeit
    try:
        if db.is_ki_feature_enabled("stellenanalyse"):
            from .llm_service import Backend, TaskKind, build_profil_kurztext, get_llm_service
            service = get_llm_service(db)
            if service.select_backend(TaskKind.EXTRACT_KEYWORDS) == Backend.LOCAL:
                result = service.run(TaskKind.EXTRACT_KEYWORDS, {
                    "profil_text": build_profil_kurztext(profile),
                    "vorhandene_keywords": vorhandene,
                })
                if result.success and isinstance(result.payload, dict):
                    vorschlag_muss = result.payload.get("keywords_muss") or []
                    vorschlag_plus = result.payload.get("keywords_plus") or []
                    if vorschlag_muss or vorschlag_plus:
                        quelle = "lokale_ki"
    except Exception as exc:
        logger.debug("EXTRACT_KEYWORDS lokal fehlgeschlagen: %s", exc)

    if not vorschlag_muss and not vorschlag_plus:
        # Heuristik: gespeicherte Jobtitel als MUSS-Kandidaten,
        # fachliche Skills/Tools/Methoden nach Level als PLUS
        try:
            pid = db.get_active_profile_id()
            vorschlag_muss = [
                t["title"] for t in db.get_suggested_job_titles(pid)
                if t.get("is_active", 1)
            ][:4]
        except Exception:
            vorschlag_muss = []
        skills = sorted(
            profile.get("skills", []),
            key=lambda s: -stufe_heute(s),  # #1264: heutiger Stand, nicht die Spitze
        )
        vorschlag_plus = [
            s["name"] for s in skills
            if s.get("name") and s.get("category") in FACHLICHE_KATEGORIEN
        ][:8]

    # Bereits gesetzte Keywords nicht nochmal vorschlagen
    vorschlag_muss = [k for k in vorschlag_muss if str(k).lower() not in bereits]
    muss_klein = {str(m).lower() for m in vorschlag_muss}
    vorschlag_plus = [
        k for k in vorschlag_plus
        if str(k).lower() not in bereits and str(k).lower() not in muss_klein
    ]
    return {
        "quelle": quelle,
        "datenquelle": (
            "Profil via lokale KI" if quelle == "lokale_ki"
            else "Profil (Heuristik: Jobtitel + Skills)"
        ),
        "muss": vorschlag_muss,
        "plus": vorschlag_plus,
    }


def aktuelle_listen(db: Any) -> tuple[list, list, list]:
    """MUSS, PLUS und Ausschluss aus den Suchkriterien, klein geschrieben (wie im Werkzeug)."""
    criteria = db.get_search_criteria() or {}
    return (
        [kw.lower() for kw in criteria.get("keywords_muss", [])],
        [kw.lower() for kw in criteria.get("keywords_plus", [])],
        [kw.lower() for kw in criteria.get("keywords_ausschluss", [])],
    )


# ---------------------------------------------------------------------------
# Vorschlaege aus dem Stellenbestand (#1467)
# ---------------------------------------------------------------------------

#: Ein Begriff, der in mehr als diesem Anteil ALLER Stellen steht, unterscheidet nichts.
ZU_ALLGEMEIN = 0.7
#: Wie viele Zeichen des Anzeigentextes gelesen werden (Titel plus Anfang des Textes).
TEXT_ZEICHEN = 1500


def _text(job: dict) -> str:
    return f"{job.get('title', '')} {(job.get('description') or '')[:TEXT_ZEICHEN]}"


def aus_bestand(db: Any) -> dict:
    """Suchbegriff-Vorschlaege aus dem Stellenbestand — die EINE Rechnung fuer Werkzeug und Dashboard (#1467).

    Bis 1.9.0-beta.2 stand diese Rechnung zweimal im Code: im Werkzeug `keyword_vorschlaege` und in
    `GET /api/keyword-suggestions` (mit eigener Stoppwortliste und Zaehlung, „synchron mit“ per Kommentar).

    Datenquelle, in dieser Reihenfolge: Stellen mit Bewerbung gegen aussortierte Stellen (ab je drei), sonst gut
    gegen schlecht bewertete aktive Stellen (Punkte >= 3 gegen <= 1). Begriffe aus `neigung.begriffe` (dieselben
    Stoppwoerter wie das Neigungssignal, #1052); was in mehr als 70 % aller Stellen steht, faellt weg. Ein Begriff
    wird nur dann als Ausschluss vorgeschlagen, wenn er in KEINER guten Stelle vorkommt (beta.35).

    Rueckgabe: die oeffentlichen Felder (``aktive_stellen``, ``gut_bewertet``, ``schlecht_bewertet``,
    ``datenquelle``, ``vorschlaege_plus`` (hoechstens 10), ``vorschlaege_ausschluss`` (hoechstens 5)) und unter
    ``_intern`` die Zwischenstaende, die das Werkzeug fuer tote Begriffe und MINUS-Kandidaten weiterliest. Ohne
    aktive Stellen ist ``aktive_stellen`` 0 und die Listen sind leer.
    """
    from collections import Counter
    from .bewerbung_status import ARCHIV
    from .neigung import begriffe

    muss, plus, ausschluss = aktuelle_listen(db)
    alle_keywords = set(muss + plus)

    applied_hashes = {
        a["job_hash"] for a in db.get_applications()
        if a.get("job_hash") and a.get("status") not in (*ARCHIV, "passt_nicht")
    }
    dismissed_jobs = db.get_dismissed_jobs() if hasattr(db, "get_dismissed_jobs") else []
    all_jobs = db.get_active_jobs(exclude_blacklisted=True)

    applied_job_objs = [j for j in all_jobs if j.get("hash") in applied_hashes]
    # Sind beworbene Stellen schon aussortiert, stehen sie bei den aussortierten.
    if not applied_job_objs and applied_hashes and dismissed_jobs:
        applied_job_objs = [j for j in dismissed_jobs if j.get("hash") in applied_hashes]

    if len(applied_job_objs) >= 3 and len(dismissed_jobs) >= 3:
        good_jobs = applied_job_objs
        bad_jobs = [j for j in dismissed_jobs if j.get("hash") not in applied_hashes]
        datenquelle = f"Vergleich: {len(good_jobs)} Stellen mit Bewerbung vs. {len(bad_jobs)} aussortierte Stellen"
    else:
        good_jobs = [j for j in all_jobs if j.get("score", 0) >= 3]
        bad_jobs = [j for j in all_jobs if j.get("score", 0) <= 1]
        datenquelle = (f"Score-Vergleich (kein Bewerbungs-Vergleich möglich, Bewerbungen: {len(applied_job_objs)}, "
                       f"Aussortiert: {len(dismissed_jobs)})")

    doc_freq: Counter = Counter()
    good_words: Counter = Counter()
    bad_words: Counter = Counter()
    for j in all_jobs:
        for term in set(begriffe(_text(j))):
            doc_freq[term] += 1
    for j in good_jobs:
        for term in begriffe(_text(j)):
            good_words[term] += 1
    for j in bad_jobs:
        for term in begriffe(_text(j)):
            bad_words[term] += 1

    anzahl = max(1, len(all_jobs))
    too_generic = {t for t, c in doc_freq.items() if c / anzahl > ZU_ALLGEMEIN}

    vorschlaege_plus: list = []
    min_freq = max(2, len(good_jobs) // 4) if good_jobs else 2
    for term, count in good_words.most_common(80):
        if term in alle_keywords or term in too_generic or count < min_freq:
            continue
        if count / max(1, bad_words.get(term, 0)) >= 2:
            vorschlaege_plus.append({"keyword": term, "in_guten_stellen": count,
                                     "in_schlechten_stellen": bad_words.get(term, 0)})

    vorschlaege_ausschluss: list = []
    min_bad_freq = max(2, len(bad_jobs) // 4) if bad_jobs else 2
    for term, count in bad_words.most_common(50):
        if term in alle_keywords or term in ausschluss or term in too_generic or count < min_bad_freq:
            continue
        if good_words.get(term, 0) > 0:      # in einer guten Stelle: kein Ausschluss-Kandidat
            continue
        vorschlaege_ausschluss.append({"keyword": term, "in_schlechten_stellen": count, "in_guten_stellen": 0})

    return {
        "aktive_stellen": len(all_jobs),
        "gut_bewertet": len(good_jobs),
        "schlecht_bewertet": len(bad_jobs),
        "datenquelle": datenquelle,
        "vorschlaege_plus": vorschlaege_plus[:10],
        "vorschlaege_ausschluss": vorschlaege_ausschluss[:5],
        "_intern": {
            "muss": muss, "plus": plus, "ausschluss": ausschluss,
            "alle_stellen": all_jobs, "aussortiert": dismissed_jobs,
            "good_words": good_words, "zu_allgemein": too_generic,
        },
    }


#: Die Felder von `aus_bestand`, die Werkzeug und Dashboard gleich ausgeben.
OEFFENTLICHE_FELDER = ("aktive_stellen", "gut_bewertet", "schlecht_bewertet", "datenquelle",
                       "vorschlaege_plus", "vorschlaege_ausschluss")
