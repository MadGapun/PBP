"""Suchbegriffe aus dem Profil vorschlagen — eine Frage, eine Funktion (#1369, #744/#745).

Die Frage: *Welche Suchbegriffe passen zu diesem Profil, solange es keinen Stellen-Bestand gibt?*
Bis 1.9.0-beta.1 stand die Antwort als innere Hilfsfunktion im Werkzeug `keyword_vorschlaege`
(tools/analyse.py). Das Dashboard konnte sie nicht fragen; wer PBP ohne Claude einrichtete, musste
seine Suchbegriffe ohne Vorschlag tippen. Jetzt fragen BEIDE Wege hier: das Werkzeug (Feld
`profil_vorschlaege`) und `GET /api/suchbegriffe/profil-vorschlag` für die Seite „Suche & Bewertung“.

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
