"""Onboarding-Hints fuer ungenutzte Features (#652, G11, beta.76).

Hint-System fuer Features die im Code da sind, vom User aber kaum
genutzt werden. Reality-Check 2026-06-01 hat 3 Faelle aufgedeckt:

- 0 Suchprofile bei 4+ Bewerbungen
- 0 Reisekosten/Vorbereitungszeit-Eintraege bei vielen Terminen
- 0 Interview-Reflexionen bei mehreren Interview-Status

Frontend-Komponente kommt separat. Backend liefert:
- `list_active_hints(db)` — alle Hints mit erfuellter Bedingung + nicht
  dismissed
- `dismiss_hint(db, hint_id)` — persistiert die Wegklick-Entscheidung

Hints werden ueber `HINT_DEFINITIONS` deklariert. Pro Hint:
- `id`: stabiler String, persistiert
- `tab`: Wo der Hint sinnvoll waere (frontend-Routing-Hilfe)
- `title`: 1-Zeiler fuer die Card
- `body`: kurzer Text mit konkretem Vorschlag
- `cta_label`: Button-Text
- `cta_tool`: MCP-Tool-Vorschlag (Claude-Hint), oder leer
- `condition(db)`: liefert True wenn der Hint erscheinen soll
"""
from __future__ import annotations

import json
from typing import Callable


# Setting-Key fuer dismissed Hints (JSON-Liste)
_DISMISSED_KEY = "onboarding_hints_dismissed"


def _get_dismissed(db) -> list[str]:
    """Liest die Liste der bisher dismissten Hint-IDs aus profile_settings."""
    try:
        raw = db.get_setting(_DISMISSED_KEY, "") or ""
        if not raw:
            return []
        data = json.loads(raw)
        if isinstance(data, list):
            return [str(x) for x in data]
    except (json.JSONDecodeError, ValueError, TypeError):
        pass
    return []


def _set_dismissed(db, hint_ids: list[str]) -> None:
    """Schreibt die Liste der dismissten Hint-IDs zurueck."""
    try:
        db.set_setting(_DISMISSED_KEY, json.dumps(sorted(set(hint_ids))))
    except Exception:
        pass


# ── Condition-Helper ────────────────────────────────────────────────


def _condition_profil_ohne_suchbegriffe(db) -> bool:
    """G17-Anschluss (#744, v1.7.5): Profil existiert, aber noch keine
    Suchbegriffe — der Dashboard-First-User haengt genau da fest, wo der
    Chat-Wizard mit Phase 5 weiterfuehren wuerde."""
    try:
        if not db.get_profile():
            return False
        crit = db.get_search_criteria()
        return not (crit.get("keywords_muss") or crit.get("keywords_plus"))
    except Exception:
        return False


def _condition_notizen_leer_oder_kurz(db) -> bool:
    """H15 (#707, v1.7.6): Profil existiert, aber die informellen Notizen
    sind leer oder sehr kurz — dabei speisen sie Anschreiben-Tonalitaet,
    Bewertung und Interview-Vorbereitung."""
    try:
        profile = db.get_profile()
        if not profile:
            return False
        notizen = (profile.get("informal_notes") or "").strip()
        return len(notizen) < 80
    except Exception:
        return False


def _jobboersen_ohne_suchbegriffe(db) -> list[str]:
    """Gewaehlte Browser-Jobboersen ohne eigene Suchbegriffe (B70, #1087 C5).

    Bis v1.7.133 hiess der Hinweis "noch kein Suchprofil" und erschien, sobald
    irgendein Portal-Eintrag fehlte — auch bei gepflegten MUSS/PLUS/MINUS-
    Begriffen. Gemeint war der Eintrag je Jobboerse (#564). Jetzt zaehlt nur
    eine GEWAEHLTE Browser-Jobboerse, fuer die nichts hinterlegt ist, und der
    Hinweis nennt sie. Nachsehen legt nichts an (`find_...`, #1049).
    """
    from ..job_scraper import SOURCE_REGISTRY, zugriffsart_von
    from .search_service import aktive_quellen
    aktiv = aktive_quellen(db, SOURCE_REGISTRY) or []
    namen = []
    for key in aktiv:
        if zugriffsart_von(key) != "browser_login":
            continue
        eintrag = db.find_portal_search_profile(key)
        if eintrag and (eintrag.get("primaere_suchen") or eintrag.get("sekundaere_suchen")):
            continue
        namen.append(SOURCE_REGISTRY.get(key, {}).get("name") or key)
    return namen


def _condition_fahrstrecke_uebernommen(db) -> bool:
    """#1037: wer vor dem Haken einen Routing-Schluessel hatte, fuer den
    wurde der Haken gesetzt — damit sich seine Punkte nicht still
    verschieben. Das wird einmal gesagt, solange der Haken noch steht."""
    from . import routing
    try:
        return bool(db.get_setting(routing.EINSTELLUNG_HAKEN_UEBERNOMMEN, False)
                    and routing.aktiv(db))
    except Exception:
        return False


def _condition_keine_suchprofile_aber_bewerbungen(db) -> bool:
    """Hinweis, wenn eine gewaehlte Browser-Jobboerse keine Suchbegriffe hat
    und schon Bewerbungen laufen (dann lohnt die Pflege)."""
    try:
        if not _jobboersen_ohne_suchbegriffe(db):
            return False
        return len(db.get_applications(limit=0)) >= 3
    except Exception:
        return False


def _text_jobboersen_ohne_suchbegriffe(db) -> str:
    try:
        namen = _jobboersen_ohne_suchbegriffe(db)
    except Exception:
        return ""
    if not namen:
        return ""
    liste = ", ".join(namen)
    return (
        f"Für {liste} sind keine eigenen Suchbegriffe hinterlegt. Dort "
        "funktionieren oft andere Begriffe als in deinen Suchkriterien — "
        "zum Beispiel ein Titel statt einer Abkürzung. Claude merkt sich, "
        "was auf der Jobbörse Treffer bringt."
    )


def _condition_keine_aufwandskosten_aber_termine(db) -> bool:
    """Hint sinnvoll wenn: >=5 Meetings + 0 Reisekosten/Vorbereitungszeit-Eintraege."""
    try:
        conn = db.connect()
        pid = db.get_active_profile_id()
        # Die Tabelle heisst application_meetings. Bis hierher stand hier
        # `meetings`, die Abfrage scheiterte still, und der Tipp erschien nie.
        meeting_count = conn.execute(
            "SELECT COUNT(*) AS n FROM application_meetings WHERE "
            "(profile_id=? OR profile_id IS NULL)", (pid,)
        ).fetchone()
        if not meeting_count or (meeting_count["n"] or 0) < 5:
            return False
        kosten_count = conn.execute(
            "SELECT COUNT(*) AS n FROM application_costs WHERE "
            "(profile_id=? OR profile_id IS NULL)", (pid,)
        ).fetchone()
        if kosten_count and (kosten_count["n"] or 0) > 0:
            return False
        # Plus: Vorbereitungszeit pruefen (application_meetings.vorbereitungszeit_min)
        prep_count = conn.execute(
            "SELECT COUNT(*) AS n FROM application_meetings WHERE "
            "(profile_id=? OR profile_id IS NULL) AND vorbereitungszeit_min > 0",
            (pid,)
        ).fetchone()
        return not (prep_count and (prep_count["n"] or 0) > 0)
    except Exception:
        return False


def _condition_keine_interview_reflexion_aber_interviews(db) -> bool:
    """Hint sinnvoll wenn: >=2 Bewerbungen mit Interview-Status + 0 Reflexionen."""
    try:
        conn = db.connect()
        pid = db.get_active_profile_id()
        INTERVIEW_STATUSES = (
            "interview", "zweitgespraech", "interview_abgeschlossen",
        )
        placeholders = ",".join("?" for _ in INTERVIEW_STATUSES)
        interview_count = conn.execute(
            f"SELECT COUNT(*) AS n FROM applications WHERE "
            f"(profile_id=? OR profile_id IS NULL) "
            f"AND status IN ({placeholders})",
            (pid, *INTERVIEW_STATUSES)
        ).fetchone()
        if not interview_count or (interview_count["n"] or 0) < 2:
            return False
        reflexion_count = conn.execute(
            "SELECT COUNT(*) AS n FROM interview_reflections WHERE "
            "(profile_id=? OR profile_id IS NULL)", (pid,)
        ).fetchone()
        return not (reflexion_count and (reflexion_count["n"] or 0) > 0)
    except Exception:
        return False


# ── Hint-Definitionen ───────────────────────────────────────────────

def _condition_schwelle_nach_1052(db) -> bool:
    """Steht eine Schwelle aus der Zeit vor der Score-Trennung? (#1052)

    Bewusst BILLIG — zwei Lesezugriffe, kein Backtest. Diese Bedingung
    laeuft bei jedem Seitenaufbau; die teure Rechnung haengt am Klick.
    """
    try:
        from .schwellen_umstellung import offen
        return bool(offen(db).get("betroffen"))
    except Exception:
        return False


def _condition_gehalt_aus_praeferenzen_entfernt(db) -> bool:
    """Wurden doppelt gefuehrte Gehaltswerte aus dem Profil entfernt? (#1055)

    Der Hinweis erscheint genau so lange, bis der Mensch ihn weggeklickt
    hat — er nennt, was im Profil stand und was stattdessen gilt. Ohne
    ihn waere ein gesetzter Wert still verschwunden (#1053).
    """
    try:
        from .praeferenzen_quelle import entfernte_werte
        return bool(entfernte_werte(db))
    except Exception:
        return False


def _text_gehalt_entfernt(db) -> str:
    """Die entfernten Werte im Klartext — Zahlen statt Behauptung."""
    try:
        from .praeferenzen_quelle import entfernte_werte
        felder = entfernte_werte(db)
    except Exception:
        return ""
    teile = []
    for feld, angabe in sorted(felder.items()):
        gilt = angabe.get("gilt")
        teile.append(f"{feld}: im Profil stand {angabe.get('im_profil')}, "
                     f"es gilt {gilt if gilt is not None else 'kein Wert'}")
    return "; ".join(teile)


def _condition_schwelle_ist_jetzt_stufe(db) -> bool:
    """Wurde eine gesetzte Schwellen-ZAHL zu einer Stufe? (#1063)

    Ein gesetzter Wert darf nicht still wandern (#1053). Der Hinweis
    nennt die alte Zahl und die Stufe, auf der sie jetzt liegt.
    """
    try:
        from .schwellen_stufen import BELEG
        return bool(db.get_profile_setting(BELEG, None))
    except Exception:
        return False


def _text_schwelle_ist_jetzt_stufe(db) -> str:
    try:
        from . import schwellen_stufen as _st
        beleg = db.get_profile_setting(_st.BELEG, None) or []
        namen = {s["schluessel"]: s["name"] for s in _st.STUFEN}
    except Exception:
        return ""
    wo = {"speichern": "beim Speichern während der Suche",
          "liste": "beim Ausblenden in der Liste"}
    teile = []
    for e in beleg:
        teile.append(
            f"{wo.get(e.get('bereich'), e.get('bereich'))}: aus "
            f"{e.get('zahl_vorher')} wurde die Stufe "
            f"\"{namen.get(e.get('stufe'), e.get('stufe'))}\"")
    return "; ".join(teile)


def _condition_quelle_entfernt(db) -> bool:
    """Wurde eine gewaehlte Quelle entfernt, weil es sie nicht mehr gibt?

    #1066: Monster stand seit #653 als `deprecated` und wurde trotzdem
    weiter angeboten. Jetzt ist die Quelle weg — und ein stiller Wegfall
    waere das Muster aus #211.
    """
    try:
        return bool(db.get_profile_setting("entfernte_quellen_hinweis", None))
    except Exception:
        return False


def _text_quelle_entfernt(db) -> str:
    """Welche Quelle, warum, und was stattdessen taugt."""
    try:
        from ..job_scraper import ENTFERNTE_QUELLEN, SOURCE_REGISTRY
        keys = db.get_profile_setting("entfernte_quellen_hinweis", None) or []
    except Exception:
        return ""
    teile = []
    for k in keys:
        e = ENTFERNTE_QUELLEN.get(k)
        if not e:
            continue
        ersatz = (SOURCE_REGISTRY.get(e.get("ersatz") or "") or {}).get("name")
        satz = f"{e['name']}: {e['grund']}"
        if ersatz:
            satz += f" Stattdessen deckt {ersatz} dieses Portal ab."
        teile.append(satz)
    return " ".join(teile)


def _condition_suchbegriffe_offen(db) -> bool:
    """Gibt es offene Vorschlaege aus dem Abgleich Profil/Suchbegriffe? (#1054)

    Gerechnet wird beim Lesen — damit ist der Hinweis nach JEDER
    Aenderung an Profil oder Listen aktuell, ohne dass ein Schreibweg
    daran denken muss, ihn anzustossen. Ein Zwischenspeicher haette
    genau die Drift, gegen die der Abgleich gebaut ist.
    """
    try:
        from .suchbegriff_abgleich import abgleich
        return abgleich(db)["offen"] > 0
    except Exception:
        return False


def _text_suchbegriffe_offen(db) -> str:
    try:
        from .suchbegriff_abgleich import abgleich, kurzfassung
        return kurzfassung(abgleich(db))
    except Exception:
        return ""


def _condition_notizen_mit_bewerbungsbezug(db) -> bool:
    """Stehen Profilsektionen mit Bewerbungsbezug im Bestand? (#1056)"""
    try:
        from .notiz_routing import vorschlaege
        return bool(vorschlaege(db))
    except Exception:
        return False


def _text_notizen_mit_bewerbungsbezug(db) -> str:
    try:
        from .notiz_routing import vorschlaege
        v = vorschlaege(db)
    except Exception:
        return ""
    if not v:
        return ""
    namen = "; ".join(f"'{x['sektion']}' -> {x['firma']} ({x['zeichen']} Zeichen)"
                      for x in v[:3])
    rest = f" und {len(v) - 3} weitere" if len(v) > 3 else ""
    return f"{len(v)} Sektion(en): {namen}{rest}"


def _condition_auto_aussortieren_aus(db) -> bool:
    """#1092: nur wer die lokale KI aktiv hat und den Schalter nie selbst
    gesetzt hat — also genau die, bei denen die alte Vorgabe "an" wirkte."""
    try:
        from .auto_aussortierung import schalter_gesetzt
        aktiv = db.get_profile_setting("llm_local_state", "off") == "active"
        return aktiv and not schalter_gesetzt(db)
    except Exception:
        return False


def _condition_standort_fehlt(db) -> bool:
    """#1090: kein aufgeloester Standort, aber Stellen mit Ort — PBP
    rechnet dann keine Entfernung, und das sagte bisher nichts. Bei einem
    frischen Profil ohne Stellen bleibt es beim naechsten Schritt (#652)."""
    try:
        pid = db.get_active_profile_id()
        if not pid:
            return False
        from .eigener_standort import befund
        if befund(db)["aufgeloest"]:
            return False
        return db.connect().execute(
            "SELECT 1 FROM jobs WHERE is_active=1 AND profile_id=? "
            "AND location IS NOT NULL AND TRIM(location) != '' LIMIT 1",
            (pid,)).fetchone() is not None
    except Exception:
        return False


def _condition_herkunft_neu(db) -> bool:
    """#954: einmal nach dem Update — solange aktive Stellen Punkte tragen,
    von denen nicht bekannt ist, auf welchem Stand sie gerechnet wurden."""
    try:
        pid = db.get_active_profile_id()
        if not pid:
            return False
        row = db.connect().execute(
            "SELECT 1 FROM jobs WHERE is_active=1 AND profile_id=? "
            "AND score_stand IS NULL LIMIT 1", (pid,)).fetchone()
        return row is not None
    except Exception:
        return False


def _condition_sicherung_alt(db) -> bool:
    """#1098: die letzte Sicherung ist aelter als eine Woche (oder es gibt
    keine), obwohl Daten da sind. Ein frisches Profil ohne Bewerbungen
    und Stellen wird nicht ermahnt."""
    try:
        if not db.get_active_profile_id():
            return False
        con = db.connect()
        daten = (con.execute("SELECT 1 FROM applications LIMIT 1").fetchone()
                 or con.execute("SELECT 1 FROM jobs LIMIT 1").fetchone())
        if not daten:
            return False
        from . import sicherung
        alter = sicherung.alter_tage(db)
        return alter is None or alter >= 7
    except Exception:
        return False


HINT_DEFINITIONS: list[dict] = [
    {
        # #954: die neue Kennzeichnung, einmal erklaert.
        "id": "f954_herkunft_der_angaben",
        "tab": "stellen",
        "title": "Neu: PBP sagt, woher eine Angabe kommt",
        "body": (
            "In den Stellendetails steht jetzt bei Entfernung, Gehalt, "
            "Anzeigentext und Punkten, ob der Wert belegt, geschätzt oder "
            "unbekannt ist. Bei älteren Stellen weiß PBP nicht, auf welchem "
            "Stand die Punkte gerechnet wurden — einmal neu berechnen, "
            "dann ist es bekannt."
        ),
        # #1266 B7: "Scores" ist Fachsprache; der Satz traegt "berechnen" fuer das Werkzeug (#1062).
        "cta_label": "PBP: Punkte meiner Stellen neu berechnen",
        "cta_tool": "scores_neu_berechnen",
        "condition": _condition_herkunft_neu,
    },
    {
        # #1090: ohne Standort keine Entfernung, und das war unsichtbar.
        "id": "f1090_standort_fehlt",
        "tab": "suche",
        "title": "PBP weiß nicht, von wo aus es Entfernungen rechnen soll",
        "body": (
            "Ohne Standort bekommt keine Stelle eine Entfernung, und die "
            "Nähe zählt nicht in die Punkte. Trage deinen Wohnort im Profil "
            "ein oder setze unter „Standort“ einen eigenen Ort."
        ),
        "cta_label": "PBP: Standort in den Suchkriterien setzen",
        "cta_tool": "suchkriterien_setzen",
        "condition": _condition_standort_fehlt,
    },
    {
        "id": "d47_notizen_an_die_bewerbung",
        "tab": "profil",
        "title": "Profilnotizen, die zu einer Bewerbung gehören",
        "body": (
            "Deine Profilnotizen sollen beschreiben, wer du bist. Einige "
            "Sektionen nennen in der Überschrift eine Firma, bei der du "
            "dich beworben hast — eine Interview-Nachlese etwa. Jedes "
            "Anschreiben und jedes Dossier liest das Profil mit, auch das "
            "für eine andere Firma. Solche Sektionen gehören in die "
            "Timeline der Bewerbung. Verschoben wird nur, was du "
            "bestätigst."
        ),
        "cta_label": "PBP: Profil-Notizen aufräumen",
        "cta_tool": "profil_notizen_aufraeumen",
        "condition": _condition_notizen_mit_bewerbungsbezug,
        "detail": _text_notizen_mit_bewerbungsbezug,
    },
    {
        "id": "c87_suchbegriffe_gegen_profil",
        "tab": "dashboard",
        "title": "Deine Suchbegriffe bilden dein Profil nicht ganz ab",
        "body": (
            "Die Punkte messen, wie gut eine Anzeige deine Suchbegriffe "
            "trifft. Das sagt nur dann etwas über dich, wenn die Listen "
            "dein Profil abbilden — und die werden von Hand gepflegt. Der "
            "Abgleich hat Vorschläge: Fähigkeiten, die in keiner Liste stehen; "
            "abwertende Begriffe (MINUS), die dein eigenes Fachgebiet treffen; "
            "Orte oder Arbeitsmodelle, die in den Listen für Fachbegriffe "
            "stehen. Nichts davon wird ohne dich geändert."
        ),
        "cta_label": "PBP: Suchbegriffe mit meinem Profil abgleichen",
        "cta_tool": "profil_suchbegriffe_abgleichen",
        "condition": _condition_suchbegriffe_offen,
        "detail": _text_suchbegriffe_offen,
    },
    {
        "id": "c86_gehalt_nur_einstellungsseite",
        "tab": "suche",
        "title": "Gehalt und Sätze stehen jetzt nur noch an einer Stelle",
        "body": (
            "Mindestgehalt, Tages- und Stundensätze und die "
            "Entfernungsgrenze standen doppelt: in den Suchkriterien "
            "(Suche & Bewertung) und in den Job-Präferenzen aus der "
            "Ersterfassung. Die zweiten hatten kein Eingabefeld und "
            "wurden nie nachgezogen — gemessen wichen sie ab. Es gilt "
            "„Suche & Bewertung“; die Werte im Profil sind entfernt. "
            "Was dort stand, steht hier, damit nichts still verschwindet."
        ),
        "cta_label": "PBP: Suchkriterien anzeigen",
        "cta_tool": "suchkriterien_anzeigen",
        "condition": _condition_gehalt_aus_praeferenzen_entfernt,
        "detail": _text_gehalt_entfernt,
    },
    {
        # #1092: bis v1.7.139 sortierte die lokale KI nach jeder Suche
        # ungefragt aus (Vorgabe "an", ohne Schalter). Jetzt ist die
        # Vorgabe aus — wer die KI aktiv hat, erfaehrt einmal davon.
        "id": "f1092_auto_aussortieren_ist_jetzt_aus",
        "tab": "einstellungen",
        "title": "Die lokale KI sortiert nach der Suche nicht mehr von selbst aus",
        "body": (
            "Bisher hat die lokale KI nach jeder Jobsuche Stellen "
            "aussortiert, ohne dass du das eingeschaltet hattest — auch "
            "solche ohne Anzeigentext. Das ist jetzt aus. Unter "
            "Einstellungen › Automatik kannst du es wieder einschalten; "
            "Stellen ohne Anzeigentext beurteilt sie dann nicht mehr."
        ),
        "cta_label": "PBP: Automatik-Einstellungen ändern",
        "cta_tool": "automatik_setzen",
        "condition": _condition_auto_aussortieren_aus,
    },
    {
        "id": "c91_schwelle_ist_jetzt_stufe",
        "tab": "suche",
        "title": "Deine Punkte-Schwelle ist jetzt eine Stufe",
        "body": (
            "Die Schwelle war eine Zahl ohne Bezugsgröße — ob 7 viel "
            "oder wenig ist, weiß nur, wer die Verteilung kennt. Und sie "
            "bedeutete nach jeder Änderung an Gewichten oder "
            "Begriffslisten etwas anderes, ohne dass du sie angefasst "
            "hast. Jetzt wählst du eine benannte Stufe; die Zahl dahinter "
            "rechnet PBP aus deinem eigenen Bestand und zieht sie nach. "
            "Deine bisherige Einstellung ist auf die nächstliegende Stufe "
            "gewandert — was vorher dastand, steht hier."
        ),
        "cta_label": "PBP: Schwellen-Stufen anzeigen",
        "cta_tool": "schwelle_stufe_setzen",
        "condition": _condition_schwelle_ist_jetzt_stufe,
        "detail": _text_schwelle_ist_jetzt_stufe,
    },
    {
        "id": "b59_quelle_entfernt",
        "tab": "einstellungen",
        "title": "Eine deiner Quellen gibt es nicht mehr",
        "body": (
            "Eine Quelle, die du ausgewählt hattest, ist aus PBP "
            "entfernt worden — sie liefert keine Stellen mehr. Sie war "
            "vorher als veraltet markiert und wurde trotzdem weiter "
            "angeboten. Der Haken ist jetzt weg; was dort stand und "
            "warum, steht hier, damit die Quelle nicht still "
            "verschwindet."
        ),
        "cta_label": "PBP: Quellen prüfen — liefern meine Jobbörsen noch Stellen?",
        "cta_tool": "quellen_health_check",
        "condition": _condition_quelle_entfernt,
        "detail": _text_quelle_entfernt,
    },
    {
        "id": "c83_schwelle_nach_score_trennung",
        "tab": "stellen",
        "title": "Deine Punkte-Schwelle meint jetzt etwas anderes",
        "body": (
            "Die Punkte zählen seit diesem Update nur noch, wie gut eine "
            "Anzeige deine Suchbegriffe trifft — Entfernung, Remote-Anteil "
            "und Gehalt stehen getrennt daneben. Die Zahl ist damit kleiner "
            "als vorher, und deine gespeicherte Punkte-Schwelle filtert "
            "schärfer, ohne dass du sie angefasst hast. "
            "Lass dir einen neuen Wert vorschlagen — er kommt aus deiner "
            "eigenen Bewerbungshistorie, nicht aus einer Umrechnung."
        ),
        "cta_label": "PBP: Kalibrierung — schlag mir aus meinen Bewerbungen eine neue Punkte-Schwelle vor",
        "cta_tool": "kalibrierung_backtest",
        "condition": _condition_schwelle_nach_1052,
    },
    {
        "id": "g11_erste_suche_starten",
        "tab": "dashboard",
        "title": "Nächster Schritt: Suchbegriffe festlegen und erste Suche starten",
        "body": (
            "Dein Profil steht — aber PBP weiß noch nicht, wonach es suchen "
            "soll. Sag Claude einfach: \"PBP: Suchbegriff-Vorschläge aus "
            "meinem Profil, dann die erste Suche starten.\" Claude leitet die Begriffe aus deinem "
            "Profil ab, du bestätigst sie nur."
        ),
        "cta_label": "PBP: Suchbegriff-Vorschläge aus meinem Profil",
        "cta_tool": "keyword_vorschlaege",
        "condition": _condition_profil_ohne_suchbegriffe,
    },
    {
        "id": "g11_notizen_pflegen",
        "tab": "profil",
        "title": "Tipp: Persönliche Notizen machen PBP treffsicherer",
        "body": (
            "Deine informellen Notizen sind noch (fast) leer. Präferenzen, "
            "No-Gos und Lebensumstände (z.B. \"max. 2 Bürotage\", \"kein "
            "Reisejob\") fließen in Anschreiben, Stellen-Bewertung und "
            "Interview-Vorbereitung ein. Erwähne sie einfach im Chat — "
            "Claude trägt sie automatisch ein."
        ),
        "cta_label": "PBP: Profil bearbeiten — merk dir, höchstens zwei Bürotage",
        "cta_tool": "profil_bearbeiten",
        "condition": _condition_notizen_leer_oder_kurz,
    },
    {
        "id": "g11_suchprofile_anlegen",
        "tab": "stellen",
        "title": "Tipp: Suchbegriffe je Jobbörse",
        "body": (
            "Für eine gewählte Jobbörse sind keine eigenen Suchbegriffe "
            "hinterlegt. Claude merkt sich, was dort Treffer bringt."
        ),
        "body_fn": _text_jobboersen_ohne_suchbegriffe,
        "cta_label": "PBP: Suchbegriffe je Jobbörse aktualisieren",
        "cta_tool": "suchprofil_aktualisieren",
        "condition": _condition_keine_suchprofile_aber_bewerbungen,
    },
    {
        "id": "g11_aufwand_tracken",
        "tab": "kalender",
        "title": "Tipp: Fahrtkosten und Zeitaufwand festhalten",
        "body": (
            "Du hast schon Termine — aber noch keine Reisekosten oder "
            "Vorbereitungszeit erfasst. Wenige Klicks, dafür eine saubere "
            "Übersicht deines Aufwands — für Arbeitsagentur oder Jobcenter "
            "und für die Steuererklärung."
        ),
        "cta_label": "PBP: Kosten für den nächsten Termin erfassen",
        "cta_tool": "kosten_erfassen",
        "condition": _condition_keine_aufwandskosten_aber_termine,
    },
    {
        "id": "g11_interview_reflexion",
        "tab": "bewerbungen",
        "title": "Tipp: Nach dem Gespräch kurz festhalten, wie es lief",
        "body": (
            "Du hattest schon Vorstellungsgespräche — aber noch keines "
            "nachbereitet. Was lief gut, was würdest du anders machen? "
            "Wenige Minuten jetzt, und beim nächsten Gespräch weißt du, "
            "worauf du achten willst."
        ),
        "cta_label": "PBP: Interview-Reflexion zum letzten Gespräch speichern",
        "cta_tool": "interview_reflexion_speichern",
        "condition": _condition_keine_interview_reflexion_aber_interviews,
    },
    {
        # #1037: Schluessel und Nutzung sind jetzt getrennt.
        "id": "f1037_fahrstrecke_haken",
        "tab": "dashboard",
        "title": "Fahrstrecke und Fahrzeit gelten nur fürs Auto",
        "body": (
            "Du hattest einen Schlüssel für die Routenberechnung eingerichtet, deshalb rechnet "
            "PBP weiter mit der Fahrstrecke — so wie bisher. Neu ist: der "
            "Schlüssel allein schaltet nichts mehr ein, das tut der Haken "
            "„Echte Fahrstrecke und Fahrzeit verwenden (nur Auto)“ unter "
            "Suche & Bewertung › Max. Entfernung pro Stellentyp. Pendelst du "
            "mit Bus und Bahn, nimm ihn ab: dann gilt überall die Luftlinie."
        ),
        "cta_label": "PBP: Fahrstrecken-Stand anzeigen",
        "cta_tool": "fahrstrecken_verwalten",
        "condition": _condition_fahrstrecke_uebernommen,
    },
    {
        # #1098: eine Sicherung, die niemand bemerkt, schuetzt nicht.
        "id": "f1098_sicherung_alt",
        "tab": "dashboard",
        "title": "Deine letzte Sicherung ist älter als eine Woche",
        "body": (
            "PBP sichert sonst einmal am Tag von selbst — das hat eine "
            "Weile nicht geklappt, oder PBP lief nicht. Lege jetzt eine an: "
            "Einstellungen › Datenschutz › Daten & Sicherung › „Jetzt "
            "sichern“ — oder über Claude. Dort siehst du auch alle "
            "Sicherungen und kannst einen Stand zurückholen."
        ),
        "cta_label": "PBP: Sicherung anlegen",
        "cta_tool": "sicherung_anlegen",
        "condition": _condition_sicherung_alt,
    },
]


# ── Public API ──────────────────────────────────────────────────────


def list_active_hints(db) -> list[dict]:
    """Liefert alle Hints deren Condition erfuellt ist UND die nicht
    dismissed sind."""
    dismissed = set(_get_dismissed(db))
    out = []
    for h in HINT_DEFINITIONS:
        if h["id"] in dismissed:
            continue
        try:
            if h["condition"](db):
                eintrag = {
                    "id": h["id"],
                    "tab": h["tab"],
                    "title": h["title"],
                    "body": h["body"],
                    "cta_label": h["cta_label"],
                    "cta_tool": h["cta_tool"],
                }
                # v1.7.118 (#1055): manche Hinweise tragen eine Zahl aus
                # dem Bestand — was genau entfernt wurde, was
                # stattdessen gilt. Ein Text ohne diese Angabe waere
                # eine Behauptung ueber Werte, die niemand mehr
                # nachlesen kann (#1053). Ein Feld, das die Definition
                # setzt und die Ausgabe verschweigt, waere die Bauform
                # aus #993.
                # B70 (#1087 C5): ein Hinweis, der eine Jobboerse NENNT,
                # braucht den Namen aus dem Bestand.
                if callable(h.get("body_fn")):
                    _body = h["body_fn"](db)
                    if _body:
                        eintrag["body"] = _body
                if callable(h.get("detail")):
                    _detail = h["detail"](db)
                    if _detail:
                        eintrag["detail"] = _detail
                out.append(eintrag)
        except Exception:
            continue
    return out


def dashboard_saetze(pakete_aus=()) -> list[dict]:
    """Jeder "Sag Claude"-Satz aus dem Dashboard mit seinem Werkzeug (#1062).

    Unabhaengig davon, ob der Hinweis gerade angezeigt wird: wer den Satz
    abgetippt hat, kommt damit auch dann in einer frischen Sitzung an,
    wenn der Hinweis inzwischen weg ist. `pbp_capabilities` liefert die
    Liste aus.

    #1457 (H51): jeder Eintrag nennt das Paket seines Werkzeugs; gehoert es zu
    einem ausgeschalteten Paket (`pakete_aus`), traegt der Eintrag den Link zum
    Schalter und den gefuehrten Hinweis -- statt eines Werkzeugs, das Claude
    nicht sieht.
    """
    from . import werkzeug_katalog as _k
    aus = set(pakete_aus or ())
    saetze = []
    for h in HINT_DEFINITIONS:
        if not h.get("cta_tool"):
            continue
        eintrag = {"satz": h["cta_label"], "werkzeug": h["cta_tool"], "hinweis": h["id"],
                   "paket": _k.paket(h["cta_tool"])}
        if eintrag["paket"] in aus:
            from . import werkzeugpakete as _wp
            info = _wp.auskunft(eintrag["paket"])
            eintrag.update(paket_aus=True, link=info["link"], paket_name=info["name"],
                           grund=info["grund"], naechster_schritt=info["naechster_schritt"])
        saetze.append(eintrag)
    return saetze


def dismiss_hint(db, hint_id: str) -> dict:
    """Markiert einen Hint als dismissed (persistent).

    Liefert {dismissed: True, hint_id, total_dismissed} bei Erfolg,
    {error} bei unbekanntem Hint.
    """
    valid_ids = {h["id"] for h in HINT_DEFINITIONS}
    if hint_id not in valid_ids:
        return {"error": f"Unbekannter Hint: {hint_id}", "bekannte_ids": sorted(valid_ids)}
    current = _get_dismissed(db)
    if hint_id not in current:
        current.append(hint_id)
        _set_dismissed(db, current)
    return {
        "dismissed": True,
        "hint_id": hint_id,
        "total_dismissed": len(current),
    }


def reset_dismissed_hints(db) -> dict:
    """Setzt alle dismissten Hints zurueck — fuer Testing / Settings-Reset."""
    _set_dismissed(db, [])
    return {"reset": True, "total_dismissed": 0}
