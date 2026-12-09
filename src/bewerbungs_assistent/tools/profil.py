"""Profil-Verwaltung.

Enthalt: Profil-Grundlagen, Multi-Profil, Erfassungsfortschritt,
Skill-Pflege, Projekt-Abfrage (projekte_anzeigen, #741) und
Umlaut-Restaurierung (profil_umlaute_reparieren, #742).
"""

import json
import re

from ..services.nutzerfuehrung import kein_profil, leer
from ..services.menue import pfad as _menue_pfad
from ..services.profile_service import (
    get_profile_completeness,
    get_profile_completeness_labels,
    get_profile_preferences,
    get_profile_status_payload,
    skill_stand,
)


def _kurz(text, n):
    """Kuerzt fuer die Uebersicht; '…' zeigt an, dass Volltext existiert (#741)."""
    t = text or ""
    return t if len(t) <= n else t[:n] + "…"


# ── A20 (#742, v1.7.5): Umlaut-Restaurierung Altbestand ─────────────
# Kuratierte Positivliste: NUR diese Woerter werden ersetzt (wortweise,
# case-erhaltend). Stumpfes ue→ü/ae→ä/oe→ö ist unmoeglich (neue, Steuerung,
# Aussage, Queue, Eigennamen). ss→ß ist NIE dabei (dass/Straße-Problem);
# Woerter, deren korrekte Form ein ß enthaelt (regelmaessig→regelmäßig,
# groesser→größer, gemaess→gemäß), fehlen deshalb BEWUSST.
# Erweiterung: neue Eintraege unten anfuegen; das Tool listet ungemappte
# ae/oe/ue-Woerter als Kandidaten auf.
# #1006: die kuratierte Liste liegt jetzt in services/umlaute.py — sie hat
# einen zweiten Aufrufer bekommen (die Dokument-Regeln). Die Namen hier
# bleiben als Alias, damit nichts umbenannt werden muss.
from ..services.umlaute import (  # noqa: E402
    UMLAUT_REPAIR_MAP as _UMLAUT_REPAIR_MAP,
    WORT_RE as _UMLAUT_WORT_RE,
    KANDIDAT_RE as _UMLAUT_KANDIDAT_RE,
    umlaute_reparieren as _umlaute_im_text_reparieren,
)
from ..services import profilgrenze as _pg  # #1338


def _ungemappte_kandidaten(text, zaehler):
    """Sammelt ae/oe/ue-Woerter, die NICHT in der Map stehen — als
    Kuratierungs-Kandidaten fuer kuenftige Erweiterungen."""
    for m in _UMLAUT_WORT_RE.finditer(text or ""):
        wort = m.group(0)
        low = wort.lower()
        if len(low) >= 4 and _UMLAUT_KANDIDAT_RE.search(low) \
                and low not in _UMLAUT_REPAIR_MAP:
            zaehler[low] = zaehler.get(low, 0) + 1


# ── #994 (v1.7.40): Feldnamen — deutsch rein, ehrliche Antwort raus ──
# Der zweite Teil des Melder-Befunds: "Sieht wohl also so aus, dass der
# MCP die Ids und/oder die Feld Namen nicht alle korrekt uebermittelt."
# Er hat recht. Die Lesewerkzeuge sprechen Deutsch (aufgaben, erfolge,
# technologien), die Schreibschicht nimmt die Spaltennamen (tasks,
# achievements, technologies) — und filtert alles andere STILL heraus.
# Gemessen am 07.09.2026: profil_bearbeiten(daten={"aufgaben": ...})
# antwortete "aktualisiert, geaenderte_felder: ['aufgaben']" und schrieb
# nichts. Das ist eine Erfolgsmeldung ueber eine Nicht-Aenderung, also
# derselbe Fehlertyp wie #980 — nur ohne falschen Datensatz.
#
# Zwei Konsequenzen, beide noetig: die deutschen Namen werden uebersetzt
# (sonst treibt es Nutzer in den DB-Bypass, siehe #659), und was
# uebrigbleibt, wird BENANNT statt verschluckt.
_SCHREIBFELDER = {
    "position": ("company", "title", "location", "start_date", "end_date",
                 "is_current", "employment_type", "industry", "description",
                 "tasks", "achievements", "technologies"),
    "ausbildung": ("institution", "degree", "field_of_study", "start_date",
                   "end_date", "grade", "description"),
    "projekt": ("name", "description", "role", "situation", "task", "action",
                "result", "technologies", "duration", "customer_name",
                "is_confidential", "start_date", "end_date", "position_id"),
    # #997: der vierte Bereich. #994 hat die Uebersetzung fuer drei von
    # vier Datentypen gebaut und `skill` uebergangen — genau der Fehler,
    # den H19 MERKE (1) beschreibt, im selben Modul wiederholt. Ohne
    # diesen Eintrag hiesse `update_skill(...) is False` weiterhin zwei
    # Dinge gleichzeitig, und die neue Meldung "nicht_gefunden" waere in
    # der Haelfte der Faelle die falsche Auskunft.
    "skill": ("name", "category", "level", "years_experience",
              "last_used_year", "start_year", "end_year", "level_current",
              "eingeschaetzt"),  # #1379
}

_FELD_ALIASE = {
    "position": {
        "firma": "company", "unternehmen": "company", "arbeitgeber": "company",
        "titel": "title", "position": "title", "stellenbezeichnung": "title",
        "ort": "location", "standort": "location",
        "von": "start_date", "beginn": "start_date", "startdatum": "start_date",
        "bis": "end_date", "ende": "end_date", "enddatum": "end_date",
        "aktuell": "is_current", "laufend": "is_current",
        "stellenart": "employment_type", "anstellungsart": "employment_type",
        "branche": "industry",
        "beschreibung": "description",
        "aufgaben": "tasks", "taetigkeiten": "tasks",
        "erfolge": "achievements", "ergebnisse": "achievements",
        "technologien": "technologies", "tools": "technologies",
    },
    "ausbildung": {
        "einrichtung": "institution", "hochschule": "institution",
        "schule": "institution", "universitaet": "institution",
        "abschluss": "degree",
        "fachrichtung": "field_of_study", "studienfach": "field_of_study",
        "von": "start_date", "beginn": "start_date",
        "bis": "end_date", "ende": "end_date",
        "note": "grade", "abschlussnote": "grade",
        "beschreibung": "description",
    },
    "projekt": {
        "titel": "name", "projektname": "name",
        "beschreibung": "description",
        "rolle": "role",
        "ausgangslage": "situation", "aufgabe": "task",
        "vorgehen": "action", "massnahme": "action",
        "ergebnis": "result",
        "technologien": "technologies", "tools": "technologies",
        "dauer": "duration",
        "kunde": "customer_name", "auftraggeber": "customer_name",
        "vertraulich": "is_confidential",
        "von": "start_date", "bis": "end_date",
    },
    "skill": {
        "bezeichnung": "name", "kompetenz": "name", "faehigkeit": "name",
        "kategorie": "category", "art": "category",
        "niveau": "level", "stufe": "level",
        "jahre": "years_experience", "erfahrung": "years_experience",
        "berufsjahre": "years_experience",
        "zuletzt_genutzt": "last_used_year", "zuletzt": "last_used_year",
        "seit": "start_year", "startjahr": "start_year",
        "endjahr": "end_year",
        "aktuelles_niveau": "level_current",
    },
}


def _felder_uebersetzen(bereich, daten):
    """Deutsche Feldnamen abbilden; liefert (uebersetzt, ignoriert).

    `ignoriert` ist der Punkt: ein Feld, das weder Spaltenname noch Alias
    ist, wird nicht klammheimlich verworfen, sondern zurueckgemeldet.
    """
    if not isinstance(daten, dict):
        return daten, []
    erlaubt = _SCHREIBFELDER.get(bereich)
    if erlaubt is None:
        return daten, []
    aliase = _FELD_ALIASE.get(bereich, {})
    uebersetzt, ignoriert = {}, []
    for schluessel, wert in daten.items():
        name = str(schluessel).strip()
        if name in erlaubt or name in ("profile_id", "sort_order"):
            uebersetzt[name] = wert
            continue
        ziel = aliase.get(name.lower())
        if ziel:
            uebersetzt[ziel] = wert
        else:
            ignoriert.append(schluessel)
    return uebersetzt, ignoriert


def _stationsart(felder):
    """Prueft und normalisiert die Anstellungsart in `felder` (#1374).

    Liefert den Hinweis (oder ""). Ein unbekannter Wert bleibt erhalten.
    """
    if not isinstance(felder, dict) or "employment_type" not in felder:
        return ""
    from ..services import stationsart as _sa
    felder["employment_type"], hinweis = _sa.pruefen(felder["employment_type"])
    return hinweis


def _hinweis_dazu(antwort, hinweis):
    if hinweis:
        antwort["hinweis_anstellungsart"] = hinweis
    return antwort


def _skill_nicht_angelegt(name, grund):
    """Antwort fuer einen abgewiesenen Skill — mit dem echten Grund (#1073)."""
    return {
        "status": "nicht_angelegt", "bereich": "skill", "skill_id": "",
        "grund": grund or "unbekannt",
        "hinweis": (f"'{name}' wurde NICHT angelegt: {grund}. Mit einer "
                    "anderen Bezeichnung erneut versuchen."),
    }


def _feld_rueckmeldung(bereich, antwort, ignoriert):
    """Haengt die unbekannten Feldnamen an die Antwort — mit Wegweiser."""
    if ignoriert:
        antwort["ignorierte_felder"] = ignoriert
        antwort["moegliche_felder"] = list(_SCHREIBFELDER.get(bereich, ()))
        antwort["hinweis"] = (
            f"Nicht geschrieben: {', '.join(map(str, ignoriert))}. "
            f"Diese Feldnamen kennt der Bereich '{bereich}' nicht — "
            "mögliche stehen in moegliche_felder (deutsche Bezeichnungen "
            "wie 'aufgaben' oder 'erfolge' werden übersetzt)."
        )
    return antwort


# --- #997: der Rueckgabewert der DB-Ebene wird ausgewertet ------------
#
# Nutzer-Report (08.09.2026): `profil_bearbeiten` meldete
# `status: "aktualisiert"` samt `geaenderte_felder` fuer eine ID, die es
# gar nicht gibt. Geaendert wurde nichts, und weder Mensch noch Claude
# konnten das bemerken.
#
# Die DB-Ebene arbeitet korrekt: `update_position` und ihre sechs
# Geschwister geben `cur.rowcount > 0` zurueck. Die Auskunft war also da
# — sie wurde eine Ebene hoeher an SIEBEN Stellen weggeworfen.
#
# Zwei Dinge daran sind bemerkenswert:
#
# (1) Genau ein Zweig machte es richtig (`delete_skill`), und der
#     REST-Weg im Dashboard ebenfalls (`404 Position nicht gefunden`).
#     Dieselbe Frage, zwei Wege, und der schwaechere ist der, den Claude
#     nimmt — das ist #991 in einem anderen Modul. Deshalb steht die
#     Auswertung jetzt an EINER Stelle und nicht siebenmal als
#     copy-paste-if; die achte Verzweigung, die jemand spaeter
#     hinzufuegt, erbt sie damit automatisch.
#
# (2) `False` bedeutet auf DB-Ebene ZWEI verschiedene Dinge: "diese ID
#     gibt es nicht" und "kein schreibbares Feld dabei" (beide Wege
#     enden in `return False`). Eine Antwort, die sich fuer eines von
#     beiden entscheidet, ohne nachzusehen, schickt den Aufrufer im
#     halben Fall in die falsche Richtung — dieselbe Falle wie der
#     Hinweis aus #987, der die Ursache aktiv wegerklaerte. Deshalb wird
#     hier nachgesehen statt geraten.

_ID_WEGWEISER = {
    "position": "positionen_anzeigen() nennt Titel, Firma und ID jeder Position.",
    "projekt": "projekte_anzeigen() nennt die IDs aller Projekte.",
    "ausbildung": "positionen_anzeigen() nennt auch die IDs der Ausbildung.",
    # Der Verweis auf skills_bereinigen stand schon im alten
    # delete_skill-Zweig und bleibt erhalten — er ist der Grund, warum
    # eine Skill-ID am haeufigsten ins Leere zeigt.
    "skill": ("profil_zusammenfassung() nennt die Skill-IDs; für "
              "Extraktions-Müll gibt es skills_bereinigen() im Expertenmodus."),
}


def _kennt_id(db, bereich, element_id) -> bool:
    """Gibt es dieses Element ueberhaupt?

    Bewusst ueber `db.get_profile()` statt per eigener SQL-Abfrage: der
    Lesepfad ist derselbe, den `positionen_anzeigen` benutzt, und damit
    sieht die Pruefung genau die IDs, die PBP auch herausgibt
    (Anti-DB-Bypass, #514).
    """
    profil = db.get_profile() or {}
    ziel = str(element_id or "")
    if bereich == "position":
        return any(p.get("id") == ziel for p in profil.get("positions", []))
    if bereich == "projekt":
        return any(pr.get("id") == ziel
                   for p in profil.get("positions", [])
                   for pr in (p.get("projects") or []))
    if bereich == "ausbildung":
        return any(e.get("id") == ziel for e in profil.get("education", []))
    if bereich == "skill":
        return any(s.get("id") == ziel for s in profil.get("skills", []))
    return False


_LOESCH_TABELLE = {"position": "positions", "projekt": "projects",
                   "ausbildung": "education", "skill": "skills"}


def _element_bezeichnung(db, bereich, element_id) -> str:
    """Wie der Mensch das Element nennt — fuer die Vorschau (#1145)."""
    profil = db.get_profile() or {}
    ziel = str(element_id or "")
    if bereich == "position":
        for p in profil.get("positions", []):
            if p.get("id") == ziel:
                return f"{p.get('title') or 'Station'} bei {p.get('company') or '?'}"
    elif bereich == "projekt":
        for p in profil.get("positions", []):
            for pr in (p.get("projects") or []):
                if pr.get("id") == ziel:
                    return pr.get("name") or "Projekt"
    elif bereich == "ausbildung":
        for e in profil.get("education", []):
            if e.get("id") == ziel:
                return f"{e.get('degree') or 'Ausbildung'}, {e.get('institution') or '?'}"
    elif bereich == "skill":
        for s in profil.get("skills", []):
            if s.get("id") == ziel:
                return s.get("name") or "Kompetenz"
    return ziel


def _loesch_vorschau(db, bereich, element_id):
    """Was das Loeschen eines Profil-Elements mitnimmt (#1145).

    Eine gelöschte Station nimmt ihre Projekte mit (ON DELETE CASCADE),
    eine Kompetenz ihre Zeiträume — und bis v1.7.146 geschah das ohne
    Vorschau, obwohl die Server-Anleitung „vor jedem Löschen die Vorschau“
    verspricht. Dieselbe Rechnung wie bei `bewerbung_loeschen`.

    Returns:
        Die Vorschau, oder None, wenn es das Element nicht gibt (dann
        antwortet der normale Weg mit „nicht gefunden“).
    """
    if not _kennt_id(db, bereich, element_id):
        return None
    from ..services import abhaengige_zeilen as _az
    zaehler = _az.mit_bezuegen_loeschen(
        db, _LOESCH_TABELLE[bereich], str(element_id), dry_run=True)
    return {
        "status": "bestaetigung_erforderlich",
        "bereich": bereich,
        "id": element_id,
        "element": _element_bezeichnung(db, bereich, element_id),
        "folgen": _az.klartext(zaehler),
        "geloescht": zaehler["geloescht"],
        "geloest": zaehler["geloest"],
        "hinweis": ("Das lässt sich nicht rückgängig machen. Setze "
                    "bestaetigung=True, um es wirklich zu löschen."),
    }


def _skill_schon_da(db, daten):
    """Gibt es den Skill schon? Dann die Antwort "bereits_vorhanden" (#1148).

    `add_skill_mit_befund` liefert bei vorhandenem Namen die alte ID zurueck und
    aendert nichts; das Werkzeug meldete trotzdem "gespeichert" (gemessen: Python
    Level 9, erneutes Hinzufuegen mit Level 1 -> gleiche ID, Level bleibt 9).
    """
    vorhanden = db.find_skill((daten or {}).get("name", ""))
    if not vorhanden:
        return None
    return {
        "status": "bereits_vorhanden", "bereich": "skill",
        "id": vorhanden["id"], "skill_id": vorhanden["id"],
        "vorhanden": {"name": vorhanden.get("name"),
                      "kategorie": vorhanden.get("category"),
                      "jahre_erfahrung": vorhanden.get("years_experience"),
                      **skill_stand(vorhanden)},
        "hinweis": (f"Den Skill '{vorhanden.get('name')}' gibt es schon — es wurde "
                    "NICHTS geändert. Ändern: profil_bearbeiten(bereich='skill', "
                    f"aktion='aendern', element_id='{vorhanden['id']}', "
                    "daten={'level': ..., 'last_used_year': ...})."),
    }


_AENDERN_HINWEIS = {
    "position": ("Ändern: profil_bearbeiten(bereich='position', aktion='aendern', "
                 "element_id=<id>, daten={...})."),
    "projekt": ("Ändern: profil_bearbeiten(bereich='projekt', aktion='aendern', "
                "element_id=<id>, daten={...})."),
    "ausbildung": ("Ändern: profil_bearbeiten(bereich='ausbildung', aktion='aendern', "
                   "element_id=<id>, daten={...})."),
}


def _doppelt(db, bereich, felder):
    """Gibt es diese Sache schon? Dann die Antwort "bereits_vorhanden", sonst None (#1148).

    Eine Wiederholung desselben Aufrufs (nach einer Zeitüberschreitung, nach einer
    unklaren Antwort) hätte sie sonst verdoppelt.
    """
    from ..services import doppelanlage as _da
    felder = felder or {}
    if bereich == "position":
        vorhanden = _da.position(db, felder.get("company"), felder.get("title"),
                                 felder.get("start_date"))
        was = f"Die Position '{felder.get('title') or '?'}' bei {felder.get('company') or '?'}"
    elif bereich == "ausbildung":
        vorhanden = _da.ausbildung(db, felder.get("institution"), felder.get("degree"),
                                   felder.get("field_of_study"), felder.get("start_date"))
        was = f"Die Ausbildung bei {felder.get('institution') or '?'}"
    elif bereich == "projekt":
        vorhanden = _da.projekt(db, felder.get("position_id"), felder.get("name"))
        was = f"Das Projekt '{felder.get('name') or '?'}' in dieser Position"
    else:
        return None
    if not vorhanden:
        return None
    antwort = _da.antwort(bereich, vorhanden, was, _AENDERN_HINWEIS.get(bereich, ""))
    antwort[f"{bereich}_id"] = vorhanden
    return antwort


def _nicht_gefunden(bereich, element_id, ignoriert=None):
    """Die Absage bei unbekannter ID — an einer Stelle formuliert."""
    antwort = {
        "status": "nicht_gefunden", "bereich": bereich, "id": element_id,
        "hinweis": (
            f"Es gibt kein Element '{element_id}' im Bereich "
            f"'{bereich}' — geschrieben wurde nichts. "
            + _ID_WEGWEISER.get(bereich, "")
        ),
    }
    if ignoriert:
        # Beides war falsch. Der Aufrufer soll das in EINER Runde
        # erfahren und nicht erst den Feldnamen reparieren, um dann
        # wieder ins Leere zu schreiben.
        antwort["ignorierte_felder"] = ignoriert
        antwort["moegliche_felder"] = list(_SCHREIBFELDER.get(bereich, ()))
    return antwort


def _nichts_zu_schreiben(db, bereich, element_id, ignoriert):
    """Kein schreibbares Feld dabei — aber stimmt wenigstens die ID?

    Diese Reihenfolge ist Absicht. Sind ID UND Feldname falsch, ist die
    ID der schwerere Befund: wer nur den Feldnamen korrigiert, schreibt
    beim zweiten Versuch weiterhin ins Leere. Vor #997 meldete PBP in
    diesem Fall ausschliesslich den Feldnamen — der Aufrufer haette den
    eigentlichen Fehler erst eine Runde spaeter gesehen.
    """
    if element_id and not _kennt_id(db, bereich, element_id):
        return _nicht_gefunden(bereich, element_id, ignoriert)
    return _feld_rueckmeldung(bereich, {
        "status": "nichts_geaendert", "bereich": bereich,
        "id": element_id}, ignoriert)


def _schreibbefund(db, bereich, element_id, ok, antwort):
    """Wertet den Rueckgabewert eines Schreibaufrufs aus — an EINER Stelle.

    Args:
        ok: was die DB-Schicht gemeldet hat (`rowcount > 0`).
        antwort: die Erfolgsantwort, die gelten soll, wenn wirklich
            geschrieben wurde.

    Returns:
        Bei Erfolg `antwort` unveraendert. Sonst eine Absage, die den
        Grund BENENNT statt ihn zu vermuten — Antwortform wie beim
        `delete_skill`-Zweig, der es als einziger schon richtig machte.
    """
    if ok:
        return antwort
    if not _kennt_id(db, bereich, element_id):
        return _nicht_gefunden(bereich, element_id)
    # Die ID stimmt, geschrieben wurde trotzdem nichts. Auf diesem Weg
    # bleibt nur "kein schreibbares Feld dabei" — die Felduebersetzung
    # faengt das vorher ab, das hier ist das Netz darunter.
    return {
        "status": "nichts_geaendert", "bereich": bereich, "id": element_id,
        "moegliche_felder": list(_SCHREIBFELDER.get(bereich, ())),
        "hinweis": (
            f"Das Element '{element_id}' gibt es, aber es war kein "
            f"schreibbares Feld dabei — geaendert wurde nichts. "
            "Mögliche Feldnamen stehen in moegliche_felder."
        ),
    }


def _phasen_suche() -> str:
    from ..services.ersterfassung_phasen import SUCHE
    return SUCHE


def register(mcp, db, logger):
    """Registriert alle Profil-Tools."""

    # --- Profil-Grundlagen (8 Tools) ---

    @mcp.tool()
    def profil_status() -> dict:
        """Prüft ob bereits ein Profil existiert und gibt eine Kurzübersicht.

        IMMER als erstes aufrufen wenn der User den Assistent startet.
        Entscheidet ob Ersterfassung nötig ist oder ob es direkt losgehen kann.
        """
        # H32 (#1087 G14): ohne Profil dieselbe Antwort wie ueberall
        # (kein_profil), mit Profil der naechste Schritt aus der Lage —
        # dieselbe, aus der das Dashboard seine Readiness-Stufe liest.
        from ..services import workspace_service as _ws
        profil = db.get_profile()
        antwort = get_profile_status_payload(profil)
        from ..services.datenschutz import einmaliger_hinweis
        hinweis = einmaliger_hinweis(db)
        if profil is None:
            antwort = {**kein_profil(), "dashboard_url": antwort["dashboard_url"]}
        else:
            schritt = _ws.naechster_schritt(db)
            antwort["naechster_schritt"] = schritt["text"]
            antwort["naechste_stufe"] = schritt["stufe"]  # #1364: dieselbe Stufe wie die Karte
        # H25 (#1087 A8): einmal sagen, wohin die Daten gehen.
        if hinweis:
            antwort["datenschutz"] = hinweis
        # #1457 (H51): nennt der naechste Schritt ein Werkzeug eines ausgeschalteten Pakets, kommt der Weg zum Schalter mit.
        try:
            from ..services import werkzeugpakete as _wp
            aus = _wp.verweise_aus(str(antwort), db, mcp)
            if aus:
                antwort["pakete_aus"] = aus
        except Exception:  # noqa: BLE001
            pass
        return antwort

    @mcp.tool()
    def profil_notizen_aufraeumen(
        aktion: str = "anzeigen",
        sektion: str = "",
        bewerbung_id: str = "",
    ) -> dict:
        """Profilnotizen mit Bewerbungsbezug an die Bewerbung verschieben (#1056, v1.7.119).

        Die informellen Profilnotizen beschreiben, wer du bist. Jede
        Ausgabe, die das Profil liest — Anschreiben, Dossier, die
        Vorbereitung für eine ANDERE Firma — bekommt sie mit. Eine
        Interview-Nachlese gehört deshalb an die Bewerbung, nicht ins
        Profil. Gemessen: drei Sektionen mit 11.700 Zeichen zu einer
        einzigen, längst abgelehnten Bewerbung standen im Profil.

        `anzeigen` (Vorgabe) nennt Sektionen, deren UEBERSCHRIFT genau
        eine Firma aus deinen Bewerbungen nennt — mit Zielbewerbung.
        Sektionen, die dich beschreiben und Firmen nur als Beispiel
        nennen, werden nicht vorgeschlagen. Nichts wird ohne dich
        verschoben.

        `verschieben` trägt die Sektion in die Timeline der Bewerbung
        ein und entfernt sie aus dem Profil — in einem Zug, und nur
        wenn der Eintrag gelungen ist.

        Args:
            aktion: 'anzeigen' oder 'verschieben'.
            sektion: die Überschrift (für verschieben).
            bewerbung_id: das Ziel (für verschieben).
        """
        from ..services import notiz_routing as _nr
        if not db.get_profile():
            return kein_profil("deine Profil-Notizen aufräumen")
        if aktion == "verschieben":
            if not sektion or not bewerbung_id:
                return {"fehler": "sektion und bewerbung_id sind Pflicht — "
                                  "beides steht in 'anzeigen'."}
            return _nr.verschieben(db, sektion, bewerbung_id)
        if aktion != "anzeigen":
            return {"fehler": f"Unbekannte Aktion '{aktion}'. Erlaubt: "
                              "anzeigen, verschieben."}
        vorschlaege = _nr.vorschlaege(db)
        if not vorschlaege:
            return leer(
                {"vorschlaege": []},
                "Keine Profilsektion nennt in der Überschrift eine Firma "
                "aus deinen Bewerbungen — nichts zu verschieben.",
                "Neue Auswertungen mit Bewerbungsbezug landen seit v1.7.119 "
                "von selbst in der Timeline.")
        return {
            "vorschlaege": vorschlaege,
            "anzahl": len(vorschlaege),
            "naechster_schritt": (
                "Je Sektion entscheiden: profil_notizen_aufraeumen("
                "aktion='verschieben', sektion=..., bewerbung_id=...). Bei "
                "'unsicher' stehen mehrere Bewerbungen zur Wahl — die "
                "richtige nennen. Nichts davon passiert von allein."),
        }

    @mcp.tool()
    def profil_zusammenfassung() -> dict:
        """Liest das komplette Profil und gibt eine formatierte Zusammenfassung zurück.

        Inkl. Vollständigkeits-Checkliste. Nutze dieses Tool um dem User
        sein Profil zur Kontrolle zu zeigen (Review-Phase).
        """
        profile = db.get_profile()
        if profile is None:
            return kein_profil("dein Profil zusammenfassen")

        positions = profile.get("positions", [])
        education = profile.get("education", [])
        skills = profile.get("skills", [])
        documents = profile.get("documents", [])
        prefs = get_profile_preferences(profile)

        # Build formatted summary
        lines = []
        lines.append("=" * 50)
        lines.append(f"PROFIL: {profile.get('name', '(kein Name)')}")
        lines.append("=" * 50)

        # Personal data
        lines.append("\n--- Persönliche Daten ---")
        for key, label in [
            ("email", "E-Mail"), ("phone", "Telefon"), ("address", "Adresse"),
            ("city", "Stadt"), ("plz", "PLZ"), ("country", "Land"),
            ("birthday", "Geburtstag"), ("nationality", "Nationalität"),
        ]:
            val = profile.get(key)
            if val:
                lines.append(f"  {label}: {val}")

        if profile.get("summary"):
            lines.append(f"\n--- Kurzprofil ---\n  {profile['summary']}")

        if profile.get("informal_notes"):
            lines.append(f"\n--- Persönliche Notizen ---\n  {profile['informal_notes']}")

        # Preferences
        if prefs:
            lines.append("\n--- Job-Präferenzen ---")
            # v1.7.118 (#1055): Gehalt und Saetze stehen NICHT mehr
            # hier — sie kommen aus den Suchkriterien und werden unten
            # mit ihrer Quelle genannt. In dieser Liste stehen nur die
            # Angaben, die es nur an diesem einen Ort gibt.
            pref_labels = {
                "stellentyp": "Stellentyp", "arbeitsmodell": "Arbeitsmodell",
                "remote_anteil": "Remote-Anteil (%)", "max_vor_ort_tage": "Max. Vor-Ort-Tage/Woche",
                "reisebereitschaft": "Reisebereitschaft", "umzug_moeglich": "Umzug möglich",
            }
            for key, label in pref_labels.items():
                val = prefs.get(key)
                if val and val != 0 and val != "":
                    if isinstance(val, bool):
                        val = "Ja" if val else "Nein"
                    lines.append(f"  {label}: {val}")

        # v1.7.118 (#1055): Gehalt und Saetze kommen aus den
        # Suchkriterien — der Einstellungsseite. Sie stehen hier mit
        # ihrer Herkunft, damit niemand sie fuer eine zweite Ablage
        # haelt: genau das war der gemeldete Fehler.
        from ..services import praeferenzen_quelle as _pq
        _wunsch = _pq.wunschwerte(db)
        if _wunsch:
            lines.append("\n--- Gehalt und Sätze (aus den Suchkriterien) ---")
            for key, label in [
                ("min_gehalt", "Min. Gehalt (EUR/Jahr)"),
                ("ziel_gehalt", "Nennwert Gehalt (EUR/Jahr)"),
                ("min_tagessatz", "Min. Tagessatz (EUR)"),
                ("ziel_tagessatz", "Nennwert Tagessatz (EUR)"),
                ("min_stundensatz", "Min. Stundensatz (EUR/h)"),
                ("ziel_stundensatz", "Nennwert Stundensatz (EUR/h)"),
                ("max_entfernung_km", "Max. Entfernung (km)"),
            ]:
                if _wunsch.get(key):
                    lines.append(f"  {label}: {_wunsch[key]:g}")
            lines.append("  Geaendert wird das im Dashboard unter "
                         f"{_menue_pfad('suche')} oder mit suchkriterien_setzen(...).")

        # Positions
        lines.append(f"\n--- Berufserfahrung ({len(positions)} Positionen) ---")
        for pos in positions:
            current = " (aktuell)" if pos.get("is_current") else ""
            end = pos.get("end_date") or "heute"
            emp_type = pos.get("employment_type", "")
            type_badge = f" [{emp_type}]" if emp_type else ""
            # #994: die ID steht hier, weil sie sonst nirgends steht — ohne
            # sie ist profil_bearbeiten(bereich='position', ...) nicht aufrufbar.
            lines.append(f"\n  [{pos.get('id', '?')}] {pos.get('title', '?')} bei {pos.get('company', '?')}{current}{type_badge}")
            lines.append(f"  {pos.get('start_date', '?')} - {end} | {pos.get('location', '')}")
            if pos.get("description"):
                lines.append(f"  Beschreibung: {_kurz(pos['description'], 200)}")
            if pos.get("tasks"):
                lines.append(f"  Aufgaben: {_kurz(pos['tasks'], 200)}")
            if pos.get("achievements"):
                lines.append(f"  Erfolge: {_kurz(pos['achievements'], 200)}")
            if pos.get("technologies"):
                lines.append(f"  Technologien: {pos['technologies']}")
            projects = pos.get("projects", [])
            if projects:
                lines.append(f"  Projekte ({len(projects)}):")
                for proj in projects:
                    date_info = ""
                    if proj.get("start_date") or proj.get("end_date"):
                        date_info = f" ({proj.get('start_date', '?')} - {proj.get('end_date', 'heute')})"
                    lines.append(f"    - {proj.get('name', '?')}{date_info}: {_kurz(proj.get('description', ''), 100)}")
                    if proj.get("result"):
                        lines.append(f"      Ergebnis: {_kurz(proj['result'], 100)}")

        # #741: Die Projektdarstellung hier ist bewusst eine Kurzuebersicht —
        # STAR-Felder (situation/task/action) fehlen ganz, description/result
        # sind gekuerzt. Fuer Bewerbungstexte den Volltext holen.
        if any(pos.get("projects") for pos in positions):
            lines.append(
                "\n  Hinweis: Projektbeschreibungen sind gekürzt (STAR-Felder "
                "fehlen hier) — Volltext via projekte_anzeigen()."
            )

        # Education
        lines.append(f"\n--- Ausbildung ({len(education)} Einträge) ---")
        for edu in education:
            degree = edu.get("degree", "")
            field = edu.get("field_of_study", "")
            degree_str = f"{degree} in {field}" if degree and field else degree or field or "?"
            lines.append(f"  [{edu.get('id', '?')}] {degree_str} — {edu.get('institution', '?')}")
            if edu.get("start_date") or edu.get("end_date"):
                lines.append(f"  {edu.get('start_date', '?')} - {edu.get('end_date', '?')}")
            if edu.get("grade"):
                lines.append(f"  Note: {edu['grade']}")

        if positions or education:
            lines.append(
                "\n  Die Kennung in eckigen Klammern ist die element_id. Aendern mit"
                "\n  profil_bearbeiten(bereich='position'|'ausbildung', aktion='aendern',"
                "\n  element_id=..., daten={...}); Volltext mit positionen_anzeigen()."
            )

        # Skills
        lines.append(f"\n--- Skills ({len(skills)} Einträge) ---")
        by_cat = {}
        for s in skills:
            cat = s.get("category", "sonstige")
            by_cat.setdefault(cat, []).append(s)
        cat_labels = {
            "fachlich": "Fachlich", "methodisch": "Methodisch",
            "soft_skill": "Soft Skills", "sprache": "Sprachen",
            "tool": "Tools", "sonstige": "Sonstige",
        }
        for cat, items in by_cat.items():
            label = cat_labels.get(cat, cat)
            # #1148: die Skill-ID steht in eckigen Klammern — ohne sie ist
            # profil_bearbeiten(bereich='skill', ...) nicht aufrufbar (der
            # Wegweiser sagte "profil_zusammenfassung() nennt die Skill-IDs",
            # und sie standen nicht darin).
            # #1190: nicht die Spitze als heutiges Koennen ausgeben — aktueller
            # Stand, Spitze und Ruhen stehen in der Klammer.
            skill_strs = [f"{s['name']} ({skill_stand(s)['stand'] or 'Lv.?'}) [{s.get('id', '?')}]"
                          for s in items]
            lines.append(f"  {label}: {', '.join(skill_strs)}")

        # Documents
        if documents:
            lines.append(f"\n--- Dokumente ({len(documents)}) ---")
            for doc in documents:
                lines.append(f"  [{doc.get('doc_type', '?')}] {doc.get('filename', '?')}")

        # Completeness check
        lines.append("\n" + "=" * 50)
        lines.append("VOLLSTÄNDIGKEITS-CHECK")
        lines.append("=" * 50)

        completeness = get_profile_completeness(profile)
        checks = get_profile_completeness_labels(profile)
        complete = completeness["complete"]
        for label, ok in checks.items():
            icon = "[OK]" if ok else "[FEHLT]"
            lines.append(f"  {icon} {label}")

        pct = completeness["completeness"]
        lines.append(f"\nVollständigkeit: {pct}% ({complete}/{len(checks)})")

        return {
            "zusammenfassung": "\n".join(lines),
            "vollstaendigkeit_prozent": pct,
            "fehlende_bereiche": [l for l, ok in checks.items() if not ok],
            "positionen_anzahl": len(positions),
            "projekte_anzahl": sum(len(p.get("projects", [])) for p in positions),
            "skills_anzahl": len(skills),
            "ausbildung_anzahl": len(education),
            # #994: der Weg zum Bearbeiten gehoert in die Auskunft, die man
            # tatsaechlich aufruft — nicht nur in den Docstring des Schreibers.
            "positionen_ids": [p.get("id") for p in positions],
            "ausbildung_ids": [e.get("id") for e in education],
            # #1148: Skill-IDs zum Aendern/Loeschen (profil_bearbeiten, skill_zeitraum_*)
            # #1190: kein mehrdeutiges `level` mehr — die Spitze eines Berufslebens
            # wurde als heutiges Koennen gelesen. `level_aktuell` ist der Stand,
            # `ruht`/`bis` sagen, ob und seit wann der Skill nicht mehr im Einsatz ist.
            "skills_liste": [{"id": s.get("id"), "name": s.get("name"),
                              "kategorie": s.get("category"), **skill_stand(s)}
                             for s in skills],
            "bearbeiten_hinweis": (
                "Berufserfahrung und Ausbildung sind aenderbar: "
                "profil_bearbeiten(bereich='position', aktion='aendern', "
                "element_id=<id>, daten={...}). Die IDs stehen oben in eckigen "
                "Klammern; den ungekürzten Text dazu liefert "
                "positionen_anzeigen()."
            ),
            # #741: klar dokumentierter Weg zum Volltext
            "projekt_volltext_hinweis": (
                "Projektbeschreibungen in dieser Zusammenfassung sind gekürzt "
                "und ohne STAR-Felder. Für Anschreiben/Lebenslauf den Volltext "
                "mit projekte_anzeigen() abrufen."
            ),
        }

    @mcp.tool()
    def positionen_anzeigen(nur_id: str = "") -> dict:
        """Berufserfahrung und Ausbildung im VOLLTEXT — mit ihren IDs.

        Nutzer-Report #994 (07.09.2026): "Beim Onboarding hat Claude die
        Stellen korrekt aus meinem Lebenslauf angelegt. Diese will ich im
        Nachhinein mit Claude besprechen und direkt aendern lassen.
        Allerdings sagt mir Claude immer, dass das Tool zum Bearbeiten
        nicht zur Verfügung steht."

        Das Werkzeug gab es: `profil_bearbeiten(bereich='position',
        aktion='aendern', element_id=..., daten=...)`. Was fehlte, war der
        Weg an die **element_id** — kein Lese-Werkzeug gab sie heraus.
        `profil_zusammenfassung` liefert formatierten Text, und
        `projekte_anzeigen` (H16/#741) nennt zwar `position_id`, aber nur
        für Positionen, die schon Projekte tragen. Nach einem frischen
        Lebenslauf-Import trifft das fast nie zu.

        Genau dafür gibt es dieses Werkzeug. Es ist die Entsprechung von
        `projekte_anzeigen` für die beiden Ebenen darueber:
        ungekürzte Felder, und je Eintrag die ID, die zum Aendern
        gebraucht wird.

        **Der übliche Ablauf:** `positionen_anzeigen()` aufrufen, mit dem
        Menschen über die Lücken sprechen (Aufgaben, Erfolge,
        Technologien fehlen nach einem CV-Import meist), und das Ergebnis
        mit `profil_bearbeiten` zurückschreiben.

        Args:
            nur_id: Optional — nur diese eine Position oder Ausbildung
                (Kurz-ID/Präfix reicht). Leer = alles.
        """
        profile = db.get_profile()
        if profile is None:
            return kein_profil("deine Stationen anzeigen")

        def _passt(eintrag) -> bool:
            return not nur_id or str(eintrag.get("id", "")).startswith(nur_id)

        positionen = []
        for pos in profile.get("positions", []):
            if not _passt(pos):
                continue
            positionen.append({
                "position_id": pos.get("id"),
                "titel": pos.get("title") or "",
                "firma": pos.get("company") or "",
                "ort": pos.get("location") or "",
                "zeitraum": (f"{pos.get('start_date') or '?'} - "
                             f"{'heute' if pos.get('is_current') else (pos.get('end_date') or '?')}"),
                "aktuell": bool(pos.get("is_current")),
                "stellenart": pos.get("employment_type") or "",
                "branche": pos.get("industry") or "",
                # Volltext, NICHT gekuerzt — das ist der Unterschied zu
                # profil_zusammenfassung (dort 200 Zeichen, #741-Lehre).
                "beschreibung": pos.get("description") or "",
                "aufgaben": pos.get("tasks") or "",
                "erfolge": pos.get("achievements") or "",
                "technologien": pos.get("technologies") or "",
                "projekte_anzahl": len(pos.get("projects") or []),
            })

        ausbildung = []
        for edu in profile.get("education", []):
            if not _passt(edu):
                continue
            ausbildung.append({
                "ausbildung_id": edu.get("id"),
                "abschluss": edu.get("degree") or "",
                "einrichtung": edu.get("institution") or "",
                "fachrichtung": edu.get("field_of_study") or "",
                "zeitraum": (f"{edu.get('start_date') or '?'} - "
                             f"{edu.get('end_date') or '?'}"),
                "note": edu.get("grade") or "",
                "beschreibung": edu.get("description") or "",
            })

        if nur_id and not positionen and not ausbildung:
            return {"status": "nicht_gefunden",
                    "nachricht": f"Keine Position und keine Ausbildung mit "
                                 f"ID '{nur_id}' gefunden."}

        if not positionen and not ausbildung:
            return {
                "status": "leer",
                "positionen": [], "ausbildung": [],
                "nachricht": ("Weder Berufserfahrung noch Ausbildung im "
                              "Profil. Anlegen mit position_hinzufuegen() "
                              "bzw. ausbildung_hinzufuegen(), oder den "
                              "Lebenslauf hochladen und "
                              "dokument_profil_extrahieren() nutzen."),
            }

        # Was nach einem CV-Import typischerweise fehlt — benannt, statt
        # es den Menschen selbst suchen zu lassen.
        luecken = []
        for pos in positionen:
            fehlt = [name for name, feld in
                     (("Aufgaben", "aufgaben"), ("Erfolge", "erfolge"),
                      ("Technologien", "technologien"))
                     if not pos[feld].strip()]
            if fehlt:
                luecken.append({
                    "position_id": pos["position_id"],
                    "position": f"{pos['titel']} bei {pos['firma']}",
                    "fehlende_felder": fehlt,
                })

        ergebnis = {
            "status": "ok",
            "positionen": positionen,
            "ausbildung": ausbildung,
            "anzahl_positionen": len(positionen),
            "anzahl_ausbildung": len(ausbildung),
            "aendern_mit": (
                "profil_bearbeiten(bereich='position', aktion='aendern', "
                "element_id=<position_id>, daten={'aufgaben': '...'}) — "
                "für Ausbildung bereich='ausbildung' mit der "
                "ausbildung_id. Die Feldnamen aus dieser Antwort "
                "funktionieren im daten-Dict (beschreibung, aufgaben, "
                "erfolge, technologien, titel, firma, ort, stellenart, "
                "branche), die englischen Spaltennamen ebenfalls. Was "
                "weder das eine noch das andere ist, wird als "
                "ignorierte_felder zurückgemeldet statt still verworfen."
            ),
        }
        if luecken:
            ergebnis["luecken"] = luecken
            ergebnis["hinweis"] = (
                f"{len(luecken)} Position(en) haben leere Felder — nach "
                "einem Lebenslauf-Import ist das normal, ein CV nennt "
                "selten Aufgaben, Erfolge und Technologien vollständig. "
                "Frag den Menschen danach und schreib die Antworten mit "
                "profil_bearbeiten zurück."
            )
        return ergebnis

    @mcp.tool()
    def projekte_anzeigen(position_id: str = "") -> dict:
        """Alle Projekte des Profils mit UNGEKUERZTEN STAR-Feldern (Volltext).

        Für Anschreiben, Lebenslauf und Interview-Vorbereitung IMMER dieses
        Tool nutzen statt der Projektdarstellung aus profil_zusammenfassung —
        dort sind Beschreibung/Ergebnis auf 100 Zeichen gekürzt und
        Situation/Task/Action fehlen ganz (#741). Liefert ausserdem die
        Projekt-IDs, die profil_bearbeiten(bereich='projekt',
        aktion='aendern') als element_id braucht.

        Args:
            position_id: Optional — nur Projekte dieser Position
                (Kurz-ID/Präfix reicht). Leer = alle Positionen.
        """
        profile = db.get_profile()
        if profile is None:
            return kein_profil("deine Projekte anzeigen")

        positions = profile.get("positions", [])
        if position_id:
            positions = [
                p for p in positions
                if str(p.get("id", "")).startswith(position_id)
            ]
            if not positions:
                return {
                    "status": "nicht_gefunden",
                    "nachricht": f"Keine Position mit ID '{position_id}' gefunden.",
                }

        projekte = []
        for pos in positions:
            for proj in pos.get("projects", []):
                # Vertraulichkeit wie in den Exporten (#246): Kundenname
                # bei is_confidential maskieren, nie in den Chat leaken.
                kunde = proj.get("customer_name") or ""
                if kunde and proj.get("is_confidential"):
                    kunde = "[vertraulich]"
                projekte.append({
                    "projekt_id": proj.get("id"),
                    "position_id": pos.get("id"),
                    "position": f"{pos.get('title', '?')} bei {pos.get('company', '?')}",
                    "name": proj.get("name"),
                    "rolle": proj.get("role") or "",
                    "zeitraum": (
                        f"{proj.get('start_date') or '?'} - {proj.get('end_date') or 'heute'}"
                        if (proj.get("start_date") or proj.get("end_date"))
                        else (proj.get("duration") or "")
                    ),
                    "kunde": kunde,
                    "beschreibung": proj.get("description") or "",
                    "situation": proj.get("situation") or "",
                    "task": proj.get("task") or "",
                    "action": proj.get("action") or "",
                    "ergebnis": proj.get("result") or "",
                    "technologien": proj.get("technologies") or "",
                })

        if not projekte:
            return {
                "status": "leer",
                "projekte": [],
                "nachricht": (
                    "Keine Projekte im Profil. Mit projekt_hinzufuegen() oder "
                    "profil_bearbeiten(bereich='projekt', aktion='hinzufuegen', "
                    "daten={...}) anlegen."
                ),
            }

        return {
            "status": "ok",
            "anzahl": len(projekte),
            "projekte": projekte,
            "hinweis": (
                "Alle Felder sind Volltext (ungekürzt). Diese STAR-"
                "Beschreibungen sind die Basis für konkrete, belegbare "
                "Formulierungen in Anschreiben und Lebenslauf."
            ),
        }

    @mcp.tool()
    def profil_umlaute_reparieren(anwenden: bool = False,
                                  bereiche: list[str] = []) -> dict:
        """Restauriert echte Umlaute im Profil-Altbestand (#742, A20).

        Ältere Profil-/Projekttexte enthalten ASCII-Umschreibungen
        (Mehrjährige, Ökosystem, für) — schlecht für generierte
        Anschreiben. Ersetzt werden AUSSCHLIESSLICH Wörter aus einer
        kuratierten Positivliste (wortweise, case-erhaltend). Legitime
        ü/ä/ö-Sequenzen (neue, Steuerung, Aussage, Queue, Eigennamen)
        und ss/ß bleiben grundsätzlich unangetastet;
        `technologies`-Felder sind ausgenommen (Produktnamen).

        Default ist die VORSCHAU (anwenden=False) — zeige sie dem User
        und rufe erst nach Bestaetigung mit anwenden=True auf. Vor dem
        Schreiben wird automatisch ein JSON-Backup des Profils erstellt.

        Args:
            anwenden: False = nur Diff-Vorschau (Default), True = schreiben.
            bereiche: Optional einschränken auf eine Teilmenge von
                ['persoenlich', 'positionen', 'projekte', 'ausbildung',
                'skills']. Leer = alle.
        """
        profile = db.get_profile()
        if not profile:
            return kein_profil("die Umlaute in deinem Profil reparieren")

        alle_bereiche = ["persoenlich", "positionen", "projekte",
                         "ausbildung", "skills"]
        gewaehlt = [b for b in (bereiche or alle_bereiche) if b in alle_bereiche]
        if not gewaehlt:
            return {"status": "fehler",
                    "nachricht": f"Unbekannte Bereiche. Erlaubt: {alle_bereiche}"}

        aenderungen = []   # geplante/durchgefuehrte Schreib-Operationen
        kandidaten = {}    # ungemappte ae/oe/ue-Woerter (Kuratierungs-Hilfe)

        def _pruefe(bereich, element_id, element_name, feld, text):
            _ungemappte_kandidaten(text, kandidaten)
            neu, ersetzt = _umlaute_im_text_reparieren(text)
            if ersetzt:
                aenderungen.append({
                    "bereich": bereich,
                    "element_id": element_id,
                    "element": element_name,
                    "feld": feld,
                    "ersetzungen": [
                        {"von": v, "nach": n} for v, n in ersetzt],
                    "_neu": neu,
                })

        if "persoenlich" in gewaehlt:
            for feld in ("summary", "informal_notes"):
                if profile.get(feld):
                    _pruefe("persoenlich", None, "Profil", feld, profile[feld])

        positions = profile.get("positions", [])
        for pos in positions:
            pos_name = f"{pos.get('title', '?')} bei {pos.get('company', '?')}"
            if "positionen" in gewaehlt:
                for feld in ("description", "tasks", "achievements"):
                    if pos.get(feld):
                        _pruefe("positionen", pos.get("id"), pos_name,
                                feld, pos[feld])
            if "projekte" in gewaehlt:
                for proj in pos.get("projects", []):
                    for feld in ("name", "description", "role", "situation",
                                 "task", "action", "result"):
                        if proj.get(feld):
                            _pruefe("projekte", proj.get("id"),
                                    proj.get("name", "?"), feld, proj[feld])

        if "ausbildung" in gewaehlt:
            for edu in profile.get("education", []):
                if edu.get("description"):
                    _pruefe("ausbildung", edu.get("id"),
                            edu.get("institution", "?"), "description",
                            edu["description"])

        if "skills" in gewaehlt:
            for skill in profile.get("skills", []):
                if skill.get("name"):
                    _pruefe("skills", skill.get("id"),
                            skill.get("name", "?"), "name", skill["name"])

        kandidaten_top = sorted(
            ({"wort": w, "anzahl": n} for w, n in kandidaten.items()),
            key=lambda e: -e["anzahl"],
        )[:20]
        gesamt = sum(len(a["ersetzungen"]) for a in aenderungen)

        if not anwenden:
            vorschau = [
                {k: v for k, v in a.items() if k != "_neu"}
                for a in aenderungen
            ]
            return {
                "status": "vorschau",
                "gesamt_ersetzungen": gesamt,
                "betroffene_felder": len(aenderungen),
                "aenderungen": vorschau,
                "nicht_gemappte_kandidaten": kandidaten_top,
                "hinweis": (
                    "Nichts geschrieben (Dry-Run). Zeige dem User die "
                    "Änderungen; nach Bestaetigung mit anwenden=True "
                    "aufrufen. nicht_gemappte_kandidaten sind ä/ö/ü-"
                    "Wörter ausserhalb der kuratierten Liste — NICHT "
                    "automatisch ersetzen, ggf. als Kuratierungs-Vorschlag "
                    "an den Maintainer melden (problem_melden)."
                ) if aenderungen else
                "Keine ASCII-Umschreibungen aus der kuratierten Liste gefunden.",
            }

        if not aenderungen:
            return {"status": "nichts_zu_tun", "gesamt_ersetzungen": 0,
                    "nachricht": "Keine reparierbaren Wörter gefunden."}

        # Pflicht-Backup VOR dem Schreiben (Reversibilitaet, #742-Kriterium).
        # Schlaegt das Backup fehl, wird HART abgebrochen (#705-Prinzip).
        from datetime import datetime
        from pathlib import Path
        export = db.export_profile_json()
        if not export:
            return {"status": "abgebrochen",
                    "nachricht": "Backup fehlgeschlagen (export_profile_json "
                                 "leer) — es wurde NICHTS geschrieben."}
        backup_dir = Path(db.db_path).parent / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        stempel = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_datei = backup_dir / f"profil_vor_umlautreparatur_{stempel}.json"
        backup_datei.write_text(
            json.dumps(export, ensure_ascii=False, indent=2), encoding="utf-8")

        # Schreiben — ausschliesslich ueber die bestehenden Whitelist-Pfade
        # (Anti-DB-Bypass #514): update_project/update_position/
        # update_education/update_skill bzw. save_profile-Merge.
        geschrieben = {"persoenlich": 0, "positionen": 0, "projekte": 0,
                       "ausbildung": 0, "skills": 0}
        profil_update = {}
        for a in aenderungen:
            bereich, feld, neu = a["bereich"], a["feld"], a["_neu"]
            ok = False
            if bereich == "persoenlich":
                profil_update[feld] = neu
                ok = True
            elif bereich == "positionen":
                ok = db.update_position(a["element_id"], {feld: neu})
            elif bereich == "projekte":
                ok = db.update_project(a["element_id"], {feld: neu})
            elif bereich == "ausbildung":
                ok = db.update_education(a["element_id"], {feld: neu})
            elif bereich == "skills":
                ok = db.update_skill(a["element_id"], {feld: neu})
            if ok:
                geschrieben[bereich] += 1
        if profil_update:
            merge = {
                "name": profile.get("name"), "email": profile.get("email"),
                "phone": profile.get("phone"), "address": profile.get("address"),
                "city": profile.get("city"), "plz": profile.get("plz"),
                "country": profile.get("country"),
                "birthday": profile.get("birthday"),
                "nationality": profile.get("nationality"),
                "summary": profil_update.get("summary", profile.get("summary")),
                "informal_notes": profil_update.get(
                    "informal_notes", profile.get("informal_notes")),
                "preferences": profile.get("preferences", {}),
            }
            db.save_profile(merge)

        return {
            "status": "angewendet",
            "gesamt_ersetzungen": gesamt,
            "geschriebene_felder": geschrieben,
            "backup_datei": str(backup_datei),
            "nicht_gemappte_kandidaten": kandidaten_top,
            "hinweis": (
                "Fertig. Kontrolle: profil_zusammenfassung() bzw. "
                "projekte_anzeigen(). Rueckweg: das JSON-Backup liegt unter "
                "backup_datei (Import erstellt ein NEUES Profil — siehe "
                "profil_importieren)."
            ),
        }

    @mcp.tool()
    def profil_bearbeiten(
        bereich: str,
        aktion: str,
        element_id: str = "",
        daten: dict | list | None = None,
        bestaetigung: bool = False,
    ) -> dict:
        """Bearbeitet Profildaten: Persönliches, Berufserfahrung, Skills, Ausbildung, Projekte.

        Universaltool für alle Profil-Änderungen. Auch nutzbar für Bulk-Import
        mit aktion='hinzufuegen_bulk' und daten als Liste.

        AKTIONEN PRO BEREICH:
        - persönlich: ändern (Felder in daten)
        - präferenzen: ändern (Key-Value in daten)
        - notizen: anhang (daten: {"sektion": "SEKTION", "text": "..."}) — hängt Text an eine Sektion an;
          lesen (gibt alle Sektionen strukturiert zurück); ersetzen (daten: {"sektion","text"} — ersetzt
          den Inhalt einer Sektion); löschen (daten: {"sektion"} — entfernt eine ganze Sektion); ändern
          (daten.informal_notes — kompletter Roh-Ersatz; ein leerer oder fehlender Text wird abgewiesen,
          ausdrücklich leeren geht nur mit daten={"informal_notes": "", "leeren": True})
        - position: hinzufügen, ändern (element_id + daten), löschen (element_id), hinzufügen_bulk
        - projekt: hinzufügen (daten.position_id nötig), ändern (element_id + daten), löschen (element_id), hinzufügen_bulk
        - ausbildung: hinzufügen, ändern (element_id + daten), löschen (element_id), hinzufügen_bulk
        - skill: hinzufügen, ändern (element_id + daten), löschen (element_id), hinzufügen_bulk

        Feldnamen-Aliase für bereich='persoenlich':
        adresse/anschrift->address, kurzprofil/zusammenfassung->summary,
        stadt/ort->city, telefon->phone

        Feldnamen-Aliase für position/ausbildung/projekt (#994): die
        deutschen Bezeichnungen aus positionen_anzeigen() funktionieren
        direkt — aufgaben->tasks, erfolge->achievements,
        technologien->technologies, beschreibung->description,
        firma->company, titel->title, ort->location, stellenart->
        employment_type, branche->industry; ausbildung: einrichtung->
        institution, abschluss->degree, fachrichtung->field_of_study,
        note->grade. Ein Feldname, den weder die Liste noch die
        Spaltennamen kennen, kommt als `ignorierte_felder` zurück; er
        wird nicht mehr still verworfen.

        Args:
            bereich: persönlich, präferenzen, notizen, position, projekt, ausbildung, skill
            aktion: ändern, löschen, hinzufügen, hinzufügen_bulk, anhang (bei notizen)
            element_id: ID des Elements (bei ändern/löschen)
            daten: Dict mit Änderungen, oder Liste von Dicts bei hinzufügen_bulk
            bestaetigung: Gilt nur für löschen (Station, Projekt, Ausbildung,
                Skill, Notiz-Sektion). Ohne True kommt nur die Vorschau, was
                alles mitgelöscht wird; erst mit True wird gelöscht.
        """
        if daten is None:
            daten = {}

        # v1.7.0-beta.81 (#659): Umlaut-Normalisierung fuer bereich + aktion.
        # Die Tool-Docstring fuehrt die deutschen Umlaut-Varianten als kanonisch
        # auf ("ändern", "löschen", "hinzufügen", "persönlich", "präferenzen"),
        # der Code matcht aber nur die ASCII-Form. Vorher schlug der Aufruf mit
        # Umlaut mit "Ungueltige Kombination" fehl — das hat User in den
        # DB-Bypass getrieben. Hier beide Schreibweisen akzeptieren.
        def _normalize_de(value: str) -> str:
            if not isinstance(value, str):
                return value
            s = value.strip().lower()
            for uml, repl in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
                s = s.replace(uml, repl)
            return s

        bereich = _normalize_de(bereich)
        aktion = _normalize_de(aktion)

        # #1073, Nebenbefund: `daten` war als dict erklaert — die Liste,
        # die der Docstring fuer hinzufuegen_bulk verspricht, wies das
        # Schema vor dem ersten Befehl ab. Jetzt erlaubt, aber nur dort.
        if isinstance(daten, list) and aktion != "hinzufuegen_bulk":
            return {"fehler": ("Eine Liste in `daten` gibt es nur bei "
                               "aktion='hinzufuegen_bulk'.")}

        if bereich == "persoenlich":
            if aktion == "aendern":
                profile = db.get_profile()
                if not profile:
                    return kein_profil("dein Profil bearbeiten")
                # Alias-Support: deutsche Feldnamen -> DB-Spalten
                _FIELD_ALIASES = {
                    "adresse": "address", "strasse": "address", "anschrift": "address",
                    "stadt": "city", "ort": "city", "wohnort": "city",
                    "kurzprofil": "summary", "zusammenfassung": "summary", "profil": "summary",
                    "telefon": "phone", "tel": "phone", "handy": "phone",
                    "land": "country", "geburtstag": "birthday",
                    "staatsangehoerigkeit": "nationality", "nationalitaet": "nationality",
                    "notizen": "informal_notes",
                }
                resolved = {}
                for k, v in daten.items():
                    canonical = _FIELD_ALIASES.get(k.lower(), k.lower())
                    resolved[canonical] = v
                # Known DB fields
                _KNOWN_FIELDS = {"name", "email", "phone", "address", "city", "plz",
                                 "country", "birthday", "nationality", "summary", "informal_notes"}
                ignoriert = [k for k in resolved if k not in _KNOWN_FIELDS]
                # Merge: keep existing, update provided
                update = {
                    "name": resolved.get("name", profile.get("name")),
                    "email": resolved.get("email", profile.get("email")),
                    "phone": resolved.get("phone", profile.get("phone")),
                    "address": resolved.get("address", profile.get("address")),
                    "city": resolved.get("city", profile.get("city")),
                    "plz": resolved.get("plz", profile.get("plz")),
                    "country": resolved.get("country", profile.get("country")),
                    "birthday": resolved.get("birthday", profile.get("birthday")),
                    "nationality": resolved.get("nationality", profile.get("nationality")),
                    "summary": resolved.get("summary", profile.get("summary")),
                    "informal_notes": resolved.get("informal_notes", profile.get("informal_notes")),
                    "preferences": profile.get("preferences", {}),
                }
                db.save_profile(update)
                result = {"status": "aktualisiert", "bereich": "persoenlich",
                          "akzeptierte_felder": [k for k in resolved if k in _KNOWN_FIELDS]}
                if ignoriert:
                    result["ignorierte_felder"] = ignoriert
                    result["hinweis"] = f"Unbekannte Felder ignoriert: {', '.join(ignoriert)}"
                return result

        elif bereich == "praeferenzen":
            if aktion == "aendern":
                profile = db.get_profile()
                if not profile:
                    return kein_profil("dein Profil bearbeiten")
                prefs = profile.get("preferences", {})
                if isinstance(prefs, str):
                    prefs = json.loads(prefs) if prefs else {}
                # v1.7.118 (#1055): Gehalt und Saetze gehoeren in die
                # Suchkriterien und NUR dorthin. Sie hier still
                # mitzuschreiben hat die Doppelung erzeugt, die der
                # Nutzer gemeldet hat — und ein Wert, den man setzen
                # kann und der nicht wirkt, ist schlimmer als ein
                # fehlendes Feld (#988).
                from ..services import praeferenzen_quelle as _pq
                _abgewiesen = [f for f in daten if f in _pq.DOPPELTE_FELDER]
                daten = {k: v for k, v in daten.items()
                         if k not in _pq.DOPPELTE_FELDER}
                prefs.update(daten)
                update_data = {
                    "name": profile.get("name"), "email": profile.get("email"),
                    "phone": profile.get("phone"), "address": profile.get("address"),
                    "city": profile.get("city"), "plz": profile.get("plz"),
                    "country": profile.get("country"), "birthday": profile.get("birthday"),
                    "nationality": profile.get("nationality"),
                    "summary": profile.get("summary"),
                    "informal_notes": profile.get("informal_notes"),
                    "preferences": prefs,
                }
                db.save_profile(update_data)
                antwort = {"status": "aktualisiert", "bereich": "praeferenzen",
                           "neue_werte": prefs}
                if _abgewiesen:
                    antwort["nicht_uebernommen"] = _abgewiesen
                    antwort["warum"] = (
                        "Gehalt, Sätze und die Entfernungsgrenze stehen in den "
                        "Suchkriterien (Dashboard: Suche & Bewertung), die auch "
                        "das Scoring liest. Bis v1.7.117 gab es sie zweimal mit "
                        "verschiedenen Werten (#1055).")
                    antwort["stattdessen"] = (
                        "suchkriterien_setzen(min_gehalt=..., wunsch_gehalt=..., "
                        "min_tagessatz=..., wunsch_tagessatz=..., "
                        "min_stundensatz=..., wunsch_stundensatz=..., "
                        "max_entfernung_km=...)")
                return antwort

        elif bereich == "notizen":
            if aktion == "anhang":
                profile = db.get_profile()
                if not profile:
                    return kein_profil("dein Profil bearbeiten")
                sektion = daten.get("sektion", "ALLGEMEIN").upper()
                text = daten.get("text", "")
                if not text:
                    return {"fehler": "Kein Text angegeben"}
                # v1.7.119 (#1056): nennt die Ueberschrift eine Firma aus
                # den eigenen Bewerbungen, gehoert die Notiz an die
                # Bewerbung — nicht ins Profil, aus dem jedes Anschreiben
                # und jedes Dossier liest. Eindeutig: umleiten. Unsicher
                # (mehrere Bewerbungen bei der Firma): fragen, nicht
                # raten. `daten.ziel='profil'` ist die Entscheidung des
                # Menschen, dass es doch ins Profil soll.
                from ..services import notiz_routing as _nr
                _ziel_profil = str(daten.get("ziel") or "").lower() == "profil"
                _bew_id = str(daten.get("bewerbung_id") or "").strip()
                if not _ziel_profil:
                    _bezug = _nr.bewerbungsbezug(db, daten.get("sektion", ""), text)
                    if _bew_id or (_bezug and _bezug["sicherheit"] == _nr.EINDEUTIG):
                        _app_id = _bew_id or _bezug["kandidaten"][0]["bewerbung_id"]
                        _app = _pg.bewerbung_des_aktiven_profils(db, _app_id)
                        if not _app:
                            return {"fehler": f"Bewerbung '{_app_id}' nicht gefunden."}
                        db.add_application_note(
                            _app_id, f"[{daten.get('sektion', '')}] {text}".strip())
                        return {
                            "status": "an_bewerbung_umgeleitet",
                            "bewerbung_id": _app_id,
                            "firma": _app.get("company"),
                            "titel": _app.get("title"),
                            "warum": (_bezug or {}).get("grund") or
                                     "bewerbung_id wurde angegeben.",
                            "hinweis": ("Notizen zu einer Bewerbung stehen in "
                                        "ihrer Timeline, nicht im Profil (#1056). "
                                        "Soll es doch ins Profil: "
                                        "daten={'ziel': 'profil', ...}."),
                        }
                    if _bezug and _bezug["sicherheit"] == _nr.UNSICHER:
                        return {
                            "status": "rueckfrage",
                            "warum": _bezug["grund"],
                            "kandidaten": _bezug["kandidaten"],
                            "hinweis": ("Nenne die Bewerbung: daten={'bewerbung_id': "
                                        "..., ...} — oder daten={'ziel': 'profil'}, "
                                        "wenn die Notiz den Menschen beschreibt."),
                        }
                current = profile.get("informal_notes") or ""
                # Find or create section
                from datetime import datetime
                timestamp = datetime.now().strftime("%Y-%m-%d")
                entry = f"[{timestamp}] {text}"
                header = f"## {sektion}"
                if header in current:
                    # Append to existing section
                    lines = current.split("\n")
                    idx = next(i for i, l in enumerate(lines) if l.strip() == header)
                    # Find next section or end
                    end = len(lines)
                    for j in range(idx + 1, len(lines)):
                        if lines[j].strip().startswith("## "):
                            end = j
                            break
                    lines.insert(end, entry)
                    new_notes = "\n".join(lines)
                else:
                    # Create new section at end
                    new_notes = f"{current}\n\n{header}\n{entry}" if current else f"{header}\n{entry}"
                update = {
                    "name": profile.get("name"), "email": profile.get("email"),
                    "phone": profile.get("phone"), "address": profile.get("address"),
                    "city": profile.get("city"), "plz": profile.get("plz"),
                    "country": profile.get("country"), "birthday": profile.get("birthday"),
                    "nationality": profile.get("nationality"),
                    "summary": profile.get("summary"),
                    "informal_notes": new_notes,
                    "preferences": profile.get("preferences", {}),
                }
                db.save_profile(update)
                return {"status": "notiz_angehaengt", "sektion": sektion, "text": text}
            elif aktion == "aendern":
                # Full replace of informal_notes
                profile = db.get_profile()
                if not profile:
                    return kein_profil("dein Profil bearbeiten")
                # v1.7.147 (#1145): bis v1.7.146 las dieser Zweig
                # `daten.get("informal_notes", daten.get("text", ""))`. Fehlte
                # der Schluessel (zum Beispiel weil der Aufrufer ihn "notizen"
                # nannte), ersetzte der leere Text ALLE persoenlichen Notizen
                # — und die Antwort lautete "aktualisiert". Die Notizen fliessen
                # in jedes Anschreiben. Jetzt: ein fehlender Schluessel ist ein
                # Fehler, ein leerer Text braucht ausdruecklich "leeren".
                daten_d = daten if isinstance(daten, dict) else {}
                neu_text = daten_d.get("informal_notes", daten_d.get("text"))
                bisher = (profile.get("informal_notes") or "")
                if neu_text is None:
                    return {
                        "fehler": ("Kein Text zum Ersetzen angegeben — die "
                                   "Notizen wurden NICHT verändert."),
                        "erwartet": ("daten={'informal_notes': '<der ganze neue "
                                     "Text>'} (oder 'text')"),
                        "uebergeben": sorted(str(k) for k in daten_d.keys()),
                        "hinweis": ("Einen Eintrag anhängen: aktion='anhang' mit "
                                    "{'sektion', 'text'}; eine Sektion ersetzen: "
                                    "aktion='ersetzen'."),
                    }
                if not str(neu_text).strip() and bisher.strip() and not daten_d.get("leeren"):
                    from ..services import notiz_routing as _nr
                    return {
                        "fehler": ("Der neue Text ist leer — das würde alle Notizen "
                                   f"löschen ({len(_nr.sektionen(bisher))} Sektion(en), "
                                   f"{len(bisher)} Zeichen). Die Notizen wurden NICHT "
                                   "verändert."),
                        "hinweis": ("Wenn sie wirklich weg sollen: "
                                    "daten={'informal_notes': '', 'leeren': True}. "
                                    "Eine einzelne Sektion löscht aktion='loeschen' "
                                    "mit {'sektion'}."),
                    }
                update = {
                    "name": profile.get("name"), "email": profile.get("email"),
                    "phone": profile.get("phone"), "address": profile.get("address"),
                    "city": profile.get("city"), "plz": profile.get("plz"),
                    "country": profile.get("country"), "birthday": profile.get("birthday"),
                    "nationality": profile.get("nationality"),
                    "summary": profile.get("summary"),
                    "informal_notes": neu_text,
                    "preferences": profile.get("preferences", {}),
                }
                db.save_profile(update)
                return {"status": "aktualisiert", "bereich": "notizen"}
            elif aktion == "lesen":
                # #680: strukturiertes Auslesen der informellen Notizen
                profile = db.get_profile() or {}
                blob = profile.get("informal_notes") or ""
                # v1.7.119 (#1056): EIN Parser fuer das Format, im Dienst.
                from ..services import notiz_routing as _nr
                sektionen = {n: [z.strip() for z in zeilen]
                             for n, zeilen in _nr.sektionen(blob)}
                return {
                    "status": "ok", "bereich": "notizen",
                    "informal_notes": blob,
                    "sektionen": sektionen,
                    "anzahl_sektionen": len(sektionen),
                }
            elif aktion in ("ersetzen", "loeschen"):
                # #680: Sektion ersetzen oder loeschen (nicht nur anhaengen)
                profile = db.get_profile()
                if not profile:
                    return kein_profil("dein Profil bearbeiten")
                ziel = (daten.get("sektion", "") or "").strip().upper()
                if not ziel:
                    return {"fehler": "daten.sektion muss angegeben werden "
                                      "(z.B. {'sektion': 'ALLGEMEIN'})"}
                blob = profile.get("informal_notes") or ""
                # v1.7.119 (#1056): EIN Parser fuer das Format, im Dienst.
                from ..services import notiz_routing as _nr
                sektionen = _nr.sektionen(blob)
                idx = next((i for i, (n, _) in enumerate(sektionen)
                            if n.upper() == ziel), None)
                if aktion == "loeschen":
                    if idx is None:
                        return {"status": "nicht_gefunden", "bereich": "notizen",
                                "sektion": ziel}
                    if not bestaetigung:
                        # v1.7.147 (#1145): erst zeigen, was verloren geht —
                        # die Notizen stehen nirgends sonst.
                        zeilen = [z.strip() for z in sektionen[idx][1] if z.strip()]
                        return {
                            "status": "bestaetigung_erforderlich",
                            "bereich": "notizen", "sektion": ziel,
                            "folgen": (f"Entfernt die Sektion {ziel} mit "
                                       f"{len(zeilen)} Eintrag/Einträgen."),
                            "inhalt": zeilen[:10],
                            "weitere_eintraege": max(0, len(zeilen) - 10),
                            "hinweis": ("Das lässt sich nicht rückgängig machen. "
                                        "Setze bestaetigung=True, um die Sektion "
                                        "zu löschen."),
                        }
                    sektionen.pop(idx)
                else:  # ersetzen
                    from datetime import datetime as _dt
                    text = (daten.get("text", "") or "").strip()
                    if not text:
                        return {"fehler": "daten.text muss angegeben werden"}
                    eintrag = f"[{_dt.now().strftime('%Y-%m-%d')}] {text}"
                    if idx is None:
                        sektionen.append([ziel, [eintrag]])
                    else:
                        sektionen[idx][1] = [eintrag]
                new_blob = _nr.zusammensetzen(sektionen)
                update = {
                    "name": profile.get("name"), "email": profile.get("email"),
                    "phone": profile.get("phone"), "address": profile.get("address"),
                    "city": profile.get("city"), "plz": profile.get("plz"),
                    "country": profile.get("country"), "birthday": profile.get("birthday"),
                    "nationality": profile.get("nationality"),
                    "summary": profile.get("summary"),
                    "informal_notes": new_blob,
                    "preferences": profile.get("preferences", {}),
                }
                db.save_profile(update)
                return {
                    "status": "geloescht" if aktion == "loeschen" else "ersetzt",
                    "bereich": "notizen", "sektion": ziel,
                }

        elif bereich == "position":
            if aktion == "loeschen" and element_id:
                if not bestaetigung:
                    vorschau = _loesch_vorschau(db, "position", element_id)
                    if vorschau:
                        return vorschau
                ok = db.delete_position(element_id)
                return _schreibbefund(db, "position", element_id, ok, {
                    "status": "geloescht", "bereich": "position",
                    "id": element_id})
            elif aktion == "aendern" and element_id:
                felder, ignoriert = _felder_uebersetzen("position", daten)
                if not felder:
                    return _nichts_zu_schreiben(
                        db, "position", element_id,
                        ignoriert or list(daten.keys()))
                from ..services import datum_pruefung as _dp
                _falsch = _dp.station_fehler(db, felder, element_id)  # #1339
                if _falsch:
                    return {"fehler": _falsch}
                _ah = _stationsart(felder)
                ok = db.update_position(element_id, felder)
                return _schreibbefund(db, "position", element_id, ok,
                                      _hinweis_dazu(_feld_rueckmeldung("position", {
                                          "status": "aktualisiert",
                                          "bereich": "position",
                                          "id": element_id,
                                          "geaenderte_felder":
                                              list(felder.keys())}, ignoriert), _ah))
            elif aktion == "hinzufuegen":
                felder, ignoriert = _felder_uebersetzen("position", daten)
                _schon = _doppelt(db, "position", felder)  # #1148
                if _schon:
                    return _schon
                from ..services import datum_pruefung as _dp
                _falsch = _dp.station_fehler(db, felder)  # #1339
                if _falsch:
                    return {"fehler": _falsch}
                _ah = _stationsart(felder)
                pid = db.add_position(felder)
                return _hinweis_dazu(_feld_rueckmeldung("position", {
                    "status": "hinzugefuegt", "bereich": "position",
                    "id": pid}, ignoriert), _ah)
            elif aktion == "hinzufuegen_bulk" and isinstance(daten, list):
                ids, schon, _ahs = [], [], []
                for d in daten:
                    vorhanden = _doppelt(db, "position", d)  # #1148
                    if vorhanden:
                        schon.append(vorhanden["id"])
                    else:
                        _h = _stationsart(d)
                        if _h:
                            _ahs.append(_h)
                        ids.append(db.add_position(d))
                antwort = {"status": "hinzugefuegt" if ids or not schon else "bereits_vorhanden",
                           "bereich": "position", "anzahl": len(ids), "ids": ids}
                if _ahs:
                    antwort["hinweis_anstellungsart"] = " ".join(dict.fromkeys(_ahs))
                if schon:
                    antwort["schon_vorhanden"] = schon
                    antwort["hinweis"] = (f"{len(schon)} von {len(daten)} Positionen gab es "
                                          "schon — sie wurden nicht noch einmal angelegt.")
                return antwort

        elif bereich == "projekt":
            if aktion == "loeschen" and element_id:
                if not bestaetigung:
                    vorschau = _loesch_vorschau(db, "projekt", element_id)
                    if vorschau:
                        return vorschau
                ok = db.delete_project(element_id)
                return _schreibbefund(db, "projekt", element_id, ok, {
                    "status": "geloescht", "bereich": "projekt",
                    "id": element_id})
            elif aktion == "aendern" and element_id:
                felder, ignoriert = _felder_uebersetzen("projekt", daten)
                if not felder:
                    return _nichts_zu_schreiben(
                        db, "projekt", element_id,
                        ignoriert or list(daten.keys()))
                ok = db.update_project(element_id, felder)
                return _schreibbefund(db, "projekt", element_id, ok,
                                      _feld_rueckmeldung("projekt", {
                                          "status": "aktualisiert",
                                          "bereich": "projekt",
                                          "id": element_id,
                                          "geaenderte_felder":
                                              list(felder.keys())}, ignoriert))
            elif aktion == "hinzufuegen" and daten.get("position_id"):
                _schon = _doppelt(db, "projekt", daten)  # #1148
                if _schon:
                    return _schon
                pid = db.add_project(daten["position_id"], daten)
                return {"status": "hinzugefuegt", "bereich": "projekt", "id": pid}
            elif aktion == "hinzufuegen_bulk" and isinstance(daten, list):
                ids, schon = [], []
                for d in daten:
                    if d.get("position_id"):
                        vorhanden = _doppelt(db, "projekt", d)  # #1148
                        if vorhanden:
                            schon.append(vorhanden["id"])
                        else:
                            ids.append(db.add_project(d["position_id"], d))
                antwort = {"status": "hinzugefuegt" if ids or not schon else "bereits_vorhanden",
                           "bereich": "projekt", "anzahl": len(ids), "ids": ids}
                if schon:
                    antwort["schon_vorhanden"] = schon
                    antwort["hinweis"] = (f"{len(schon)} Projekte gab es schon — sie wurden "
                                          "nicht noch einmal angelegt.")
                return antwort

        elif bereich == "ausbildung":
            if aktion == "loeschen" and element_id:
                if not bestaetigung:
                    vorschau = _loesch_vorschau(db, "ausbildung", element_id)
                    if vorschau:
                        return vorschau
                ok = db.delete_education(element_id)
                return _schreibbefund(db, "ausbildung", element_id, ok, {
                    "status": "geloescht", "bereich": "ausbildung",
                    "id": element_id})
            elif aktion == "aendern" and element_id:
                felder, ignoriert = _felder_uebersetzen("ausbildung", daten)
                if not felder:
                    return _nichts_zu_schreiben(
                        db, "ausbildung", element_id,
                        ignoriert or list(daten.keys()))
                ok = db.update_education(element_id, felder)
                return _schreibbefund(db, "ausbildung", element_id, ok,
                                      _feld_rueckmeldung("ausbildung", {
                                          "status": "aktualisiert",
                                          "bereich": "ausbildung",
                                          "id": element_id,
                                          "geaenderte_felder":
                                              list(felder.keys())}, ignoriert))
            elif aktion == "hinzufuegen":
                felder, ignoriert = _felder_uebersetzen("ausbildung", daten)
                _schon = _doppelt(db, "ausbildung", felder)  # #1148
                if _schon:
                    return _schon
                eid = db.add_education(felder)
                return _feld_rueckmeldung("ausbildung", {
                    "status": "hinzugefuegt", "bereich": "ausbildung",
                    "id": eid}, ignoriert)
            elif aktion == "hinzufuegen_bulk" and isinstance(daten, list):
                ids, schon = [], []
                for d in daten:
                    vorhanden = _doppelt(db, "ausbildung", d)  # #1148
                    if vorhanden:
                        schon.append(vorhanden["id"])
                    else:
                        ids.append(db.add_education(d))
                antwort = {"status": "hinzugefuegt" if ids or not schon else "bereits_vorhanden",
                           "bereich": "ausbildung", "anzahl": len(ids), "ids": ids}
                if schon:
                    antwort["schon_vorhanden"] = schon
                    antwort["hinweis"] = (f"{len(schon)} Ausbildungen gab es schon — sie wurden "
                                          "nicht noch einmal angelegt.")
                return antwort

        elif bereich == "skill":
            if aktion == "loeschen" and element_id:
                # Dieser Zweig war der einzige, der den Rueckgabewert schon
                # ausgewertet hat — jetzt tut er es ueber dasselbe
                # Nadeloehr wie die sechs anderen (#997).
                if not bestaetigung:
                    vorschau = _loesch_vorschau(db, "skill", element_id)
                    if vorschau:
                        return vorschau
                ok = db.delete_skill(element_id)
                return _schreibbefund(db, "skill", element_id, ok, {
                    "status": "geloescht", "bereich": "skill",
                    "id": element_id})
            elif aktion == "aendern" and element_id:
                felder, ignoriert = _felder_uebersetzen("skill", daten)
                if not felder:
                    return _nichts_zu_schreiben(
                        db, "skill", element_id,
                        ignoriert or list(daten.keys()))
                ok = db.update_skill(element_id, felder)
                return _schreibbefund(db, "skill", element_id, ok,
                                      _feld_rueckmeldung("skill", {
                                          "status": "aktualisiert",
                                          "bereich": "skill",
                                          "id": element_id,
                                          "geaenderte_felder":
                                              list(felder.keys())}, ignoriert))
            elif aktion == "hinzufuegen":
                felder, ignoriert = _felder_uebersetzen("skill", daten)
                # #1073: eine ausdrueckliche Eingabe, also nur die harten
                # Regeln — und bei Abweisung der TATSAECHLICHE Grund. Der
                # alte Hinweis nannte "zu kurz, reine Ziffern oder
                # Satzzeichen" auch fuer `C++`, wo keines davon zutraf.
                _schon = _skill_schon_da(db, felder)  # #1148
                if _schon:
                    return _schon
                sid, grund = db.add_skill_mit_befund(felder, quelle="eingabe")
                if not sid:
                    return _skill_nicht_angelegt(
                        (daten or {}).get("name", ""), grund)
                return _feld_rueckmeldung("skill", {
                    "status": "hinzugefuegt", "bereich": "skill",
                    "id": sid}, ignoriert)
            elif aktion == "hinzufuegen_bulk" and isinstance(daten, list):
                # #1073: angelegt und verworfen getrennt zaehlen. Vorher
                # stand `anzahl: len(ids)` da, leere IDs eingeschlossen.
                ids, verworfen, schon = [], [], []
                for d in daten:
                    felder_d, _ = _felder_uebersetzen("skill", d or {})
                    _da_schon = _skill_schon_da(db, felder_d)  # #1148
                    if _da_schon:
                        schon.append({"name": felder_d.get("name", ""),
                                      "id": _da_schon["id"]})
                        continue
                    sid, grund = db.add_skill_mit_befund(
                        felder_d, quelle="eingabe")
                    if sid:
                        ids.append(sid)
                    else:
                        verworfen.append({"name": (d or {}).get("name", ""),
                                          "grund": grund})
                antwort = {"status": ("hinzugefuegt" if ids else
                                      "bereits_vorhanden" if schon and not verworfen
                                      else "nicht_angelegt"),
                           "bereich": "skill", "anzahl": len(ids), "ids": ids}
                if schon:
                    antwort["schon_vorhanden"] = schon
                    antwort["hinweis_vorhanden"] = (
                        f"{len(schon)} Skills gab es schon — sie blieben unverändert.")
                if verworfen:
                    antwort["verworfen"] = verworfen
                    antwort["hinweis"] = (
                        f"{len(verworfen)} von {len(daten)} Skills wurden "
                        "NICHT angelegt — Grund steht je Eintrag.")
                return antwort

        return {"fehler": f"Ungültige Kombination: bereich={bereich}, aktion={aktion}"}

    @mcp.tool()
    def profil_erstellen(
        name: str,
        email: str = "",
        phone: str = "",
        address: str = "",
        city: str = "",
        plz: str = "",
        country: str = "Deutschland",
        birthday: str = "",
        nationality: str = "",
        summary: str = "",
        informal_notes: str = "",
        stellentyp: str = "",
        arbeitsmodell: str = "hybrid",
        min_gehalt: int = 0,
        ziel_gehalt: int = 0,
        min_tagessatz: int = 0,
        ziel_tagessatz: int = 0,
        reisebereitschaft: str = "mittel",
        umzug_moeglich: bool = False
    ) -> dict:
        """Erstellt oder aktualisiert das Bewerberprofil.

        Bestehende Werte bleiben erhalten, wenn ein Argument leer bleibt.
        Zum gezielten Leeren/Bearbeiten einzelner Felder profil_bearbeiten nutzen.

        Args:
            name: Vollständiger Name
            email: E-Mail-Adresse
            phone: Telefonnummer
            address: Straße und Hausnummer
            city: Stadt/Ort
            plz: Postleitzahl
            country: Land
            birthday: Geburtsdatum (YYYY-MM-DD)
            nationality: Staatsangehörigkeit
            summary: Kurzprofil / Zusammenfassung
            informal_notes: Zwanglose Informationen (Neigungen, Motivation, Wünsche)
            stellentyp: festanstellung, freelance, oder beides (leer lassen, solange der Mensch es nicht gesagt hat)
            arbeitsmodell: remote, hybrid, vor_ort
            min_gehalt: Mindestgehalt Festanstellung (EUR/Jahr)
            ziel_gehalt: Zielgehalt Festanstellung (EUR/Jahr)
            min_tagessatz: Mindest-Tagessatz Freelance (EUR)
            ziel_tagessatz: Ziel-Tagessatz Freelance (EUR)
            reisebereitschaft: keine, gering, mittel, hoch
            umzug_moeglich: Umzugsbereitschaft
        """
        preferences = {
            # #1108: nur eine Antwort wird geschrieben — die Vorgabe
            # "beides" machte die Praeferenzen vor der ersten Frage
            # "erledigt".
            **({"stellentyp": stellentyp} if stellentyp else {}),
            "arbeitsmodell": arbeitsmodell,
            "min_gehalt": min_gehalt,
            "ziel_gehalt": ziel_gehalt,
            "min_tagessatz": min_tagessatz,
            "ziel_tagessatz": ziel_tagessatz,
            "reisebereitschaft": reisebereitschaft,
            "umzug_moeglich": umzug_moeglich,
        }
        # v1.7.118 (#1055): Gehalt und Saetze wandern in die
        # Suchkriterien — die Einstellungsseite, die auch das Scoring
        # liest. Bis v1.7.117 landeten sie hier in den Praeferenzen, und
        # genau so ist die gemeldete Doppelung entstanden: dieselbe
        # Angabe an zwei Orten, von denen nur einer ein Eingabefeld hat.
        #
        # Umgeleitet statt abgewiesen: hier steht niemand, den man
        # fragen koennte, und die Zahl wegzuwerfen waere schlimmer, als
        # sie an den richtigen Ort zu legen.
        #
        # VOR dem Merge, und das ist der Punkt: nur was DIESER Aufruf
        # mitbringt, darf in die Kriterien. Nach dem Merge stuenden dort
        # auch die Altwerte aus den Praeferenzen — ein Aufruf nur mit
        # `name` haette die Einstellungsseite ueberschrieben, also genau
        # in die falsche Richtung.
        # Geschrieben wird erst NACH dem Speichern: die Suchkriterien
        # haengen am Profil, und auf einer frischen Datenbank gibt es
        # hier noch keines. Herausgenommen wird trotzdem jetzt, sonst
        # traegt der Merge sie in die Praeferenzen.
        from ..services import praeferenzen_quelle as _pq
        _gehalt_args = {k: preferences.pop(k)
                        for k in list(preferences)
                        if k in _pq.DOPPELTE_FELDER}
        # #695: Bestehendes Profil NICHT mit Leerwerten ueberschreiben.
        # db.save_profile setzt ALLE Spalten — ohne Merge loescht ein
        # "Aktualisierungs"-Aufruf nur mit name E-Mail/Telefon/Notizen etc.
        existing = db.get_profile()
        if existing:
            name = name or existing.get("name") or ""
            email = email or existing.get("email") or ""
            phone = phone or existing.get("phone") or ""
            address = address or existing.get("address") or ""
            city = city or existing.get("city") or ""
            plz = plz or existing.get("plz") or ""
            birthday = birthday or existing.get("birthday") or ""
            nationality = nationality or existing.get("nationality") or ""
            summary = summary or existing.get("summary") or ""
            # informal_notes besonders kritisch: nie durch Leerwert ersetzen
            informal_notes = informal_notes or existing.get("informal_notes") or ""
            # country hat Default "Deutschland" — den Default-Wert nicht als
            # explizite Eingabe werten, wenn schon ein Land hinterlegt ist
            if country == "Deutschland" and existing.get("country"):
                country = existing["country"]
            # Praeferenzen mergen: Bestand als Basis, nur Keys mit
            # nicht-Default-Werten gelten als explizit uebergeben
            existing_prefs = existing.get("preferences") or {}
            if isinstance(existing_prefs, str):
                existing_prefs = json.loads(existing_prefs) if existing_prefs else {}
            _PREF_DEFAULTS = {
                "stellentyp": "", "arbeitsmodell": "hybrid",
                "min_gehalt": 0, "ziel_gehalt": 0,
                "min_tagessatz": 0, "ziel_tagessatz": 0,
                "reisebereitschaft": "mittel", "umzug_moeglich": False,
            }
            merged_prefs = dict(existing_prefs)
            for key, value in preferences.items():
                if value != _PREF_DEFAULTS[key] or key not in merged_prefs:
                    merged_prefs[key] = value
            preferences = merged_prefs
        # 1.9.0 (#1434): ein ausdruecklich genannter Wert (nicht die Vorgabe
        # "mittel") ist bestaetigt - sonst behandelt die Analyse ihn wie
        # unbekannt, statt eine Bereitschaft zu behaupten.
        if reisebereitschaft and reisebereitschaft != "mittel":
            preferences["reisebereitschaft_bestaetigt"] = True
        # H30 (#1087 G12): beim ersten Profil uebernimmt save_profile die
        # vorher hochgeladenen Dokumente — bis v1.7.134 still, und die
        # Antwort forderte danach, Positionen von Hand einzutragen, die im
        # uebernommenen Lebenslauf standen.
        waisen = []
        if not existing:
            try:
                waisen = [r["filename"] for r in db.connect().execute(
                    "SELECT filename FROM documents WHERE profile_id IS NULL "
                    "ORDER BY created_at").fetchall()]
            except Exception:
                waisen = []
        pid = db.save_profile({
            "name": name, "email": email, "phone": phone,
            "address": address, "city": city, "plz": plz,
            "country": country, "birthday": birthday, "nationality": nationality,
            "summary": summary, "informal_notes": informal_notes,
            "preferences": preferences,
        })
        _, _in_kriterien = _pq.nach_suchkriterien(db, _gehalt_args)
        # Was aus dem Bestand mitgemergt wurde, gehoert ebenfalls nicht
        # in die Praeferenzen — aber es wird BELEGT statt verworfen, und
        # zwar von demselben Safety-Net, das beim Start laeuft (#1053).
        _pq.bereinigen(db)
        result = {
            "status": "gespeichert",
            "profil_id": pid,
            **({"gehalt_in_suchkriterien": _in_kriterien,
                "hinweis_gehalt": (
                    "Gehalt und Sätze stehen in den Suchkriterien, nicht "
                    "im Profil — dort liest sie auch das Scoring. Aendern "
                    "mit suchkriterien_setzen(...) oder im Dashboard unter "
                    "Suche & Bewertung (#1055).")} if _in_kriterien else {}),
            "naechster_schritt": (
                "extraktion_starten() — die Dokumente enthalten Stationen, "
                "Ausbildung und Kompetenzen; erst danach nach dem fragen, "
                "was fehlt." if waisen else
                "erfassung_fortschritt_lesen() — die Antwort nennt den "
                "nächsten offenen Bereich samt Anleitung."),
        }
        if waisen:
            result["uebernommene_dokumente"] = waisen
            result["hinweis_dokumente"] = (
                f"{len(waisen)} vorher hochgeladene(s) Dokument(e) gehören jetzt "
                "zu diesem Profil: " + ", ".join(waisen[:5])
                + (" …" if len(waisen) > 5 else "") + ".")
        if existing:
            result["hinweis"] = ("Bestehendes Profil aktualisiert — leere Argumente haben "
                                 "die vorhandenen Werte behalten. Gezieltes Leeren via profil_bearbeiten.")
        return result

    @mcp.tool()
    def position_hinzufuegen(
        company: str,
        title: str,
        start_date: str,
        end_date: str = "",
        is_current: bool = False,
        location: str = "",
        employment_type: str = "festanstellung",
        industry: str = "",
        description: str = "",
        tasks: str = "",
        achievements: str = "",
        technologies: str = ""
    ) -> dict:
        """Fügt eine Berufserfahrung (Position/Stelle/Job) zum Bewerberprofil hinzu.

        Alternativ: profil_bearbeiten(bereich='position', aktion='hinzufuegen')

        Args:
            company: Firmenname
            title: Jobtitel / Position
            start_date: Startdatum (YYYY-MM oder YYYY-MM-DD)
            end_date: Enddatum (leer wenn aktuell)
            is_current: Aktuelle Position?
            location: Arbeitsort
            employment_type: festanstellung, teilzeit, freelance, praktikum, werkstudent, ehrenamt, elternzeit, pflegezeit, weiterbildung, auszeit
            industry: Branche
            description: Allgemeine Beschreibung der Rolle
            tasks: Hauptaufgaben (kommasepariert oder als Text)
            achievements: Erfolge und Ergebnisse
            technologies: Verwendete Technologien und Tools
        """
        # #1148: dieselbe Position nicht zweimal anlegen
        _schon = _doppelt(db, "position", {"company": company, "title": title,
                                           "start_date": start_date})
        if _schon:
            return _schon
        from ..services import datum_pruefung as _dp
        _falsch = _dp.ende_vor_beginn(start_date, end_date)  # #1339
        if _falsch:
            return {"fehler": _falsch}
        from ..services import stationsart as _sa
        employment_type, _ah = _sa.pruefen(employment_type)
        pid = db.add_position({
            "company": company, "title": title, "location": location,
            "start_date": start_date, "end_date": end_date,
            "is_current": is_current, "employment_type": employment_type,
            "industry": industry, "description": description,
            "tasks": tasks, "achievements": achievements, "technologies": technologies,
        })
        return _hinweis_dazu({
            "status": "gespeichert",
            "position_id": pid,
            "naechster_schritt": f"Position '{title}' bei {company} hinzugefügt. "
                                "Frage jetzt nach Projekten bei dieser Position: "
                                "projekt_hinzufuegen(). Nutze STAR: Situation, Task, Action, Result. "
                                "Frage am Ende: 'Gab es noch ein weiteres Projekt bei dieser Firma?'"
        }, _ah)

    @mcp.tool()
    def projekt_hinzufuegen(
        position_id: str,
        name: str,
        description: str = "",
        role: str = "",
        situation: str = "",
        task: str = "",
        action: str = "",
        result: str = "",
        technologies: str = "",
        duration: str = "",
        customer_name: str = "",
        is_confidential: bool = False,
        start_date: str = "",
        end_date: str = ""
    ) -> dict:
        """Fügt ein Projekt zu einer Berufsposition hinzu (STAR-Methode).

        Args:
            position_id: ID der Position (von position_hinzufuegen)
            name: Projektname
            description: Kurzbeschreibung des Projekts
            role: Rolle im Projekt (z.B. Projektleiter, Architekt)
            situation: STAR-S: Ausgangssituation / Kontext
            task: STAR-T: Aufgabe / Herausforderung
            action: STAR-A: Durchgeführte Maßnahmen
            result: STAR-R: Ergebnis / Erfolg (möglichst quantifizierbar)
            technologies: Eingesetzte Technologien
            duration: Dauer (z.B. "6 Monate", "2020-2021")
            customer_name: Name des Kunden/Endkunden (optional)
            is_confidential: True = Kundenname wird im CV-Export anonymisiert (#246)
            start_date: Projektbeginn (YYYY-MM oder YYYY-MM-DD)
            end_date: Projektende (YYYY-MM oder YYYY-MM-DD)
        """
        # #1148: dasselbe Projekt nicht zweimal in dieselbe Position
        _schon = _doppelt(db, "projekt", {"position_id": position_id, "name": name})
        if _schon:
            return _schon
        pid = db.add_project(position_id, {
            "name": name, "description": description, "role": role,
            "situation": situation, "task": task, "action": action,
            "result": result, "technologies": technologies, "duration": duration,
            "customer_name": customer_name or None,
            "is_confidential": 1 if is_confidential else 0,
            "start_date": start_date or None,
            "end_date": end_date or None,
        })
        result_data = {
            "status": "gespeichert",
            "projekt_id": pid,
            "hinweis": "Frage den User: 'Gab es noch ein weiteres Projekt in dieser Position?'"
        }
        if customer_name and not is_confidential:
            result_data["rueckfrage"] = (
                f"Der Kundenname '{customer_name}' wird im CV sichtbar sein. "
                "Soll er als vertraulich markiert werden? "
                "(is_confidential=true → wird im Export anonymisiert)"
            )
        return result_data

    @mcp.tool()
    def ausbildung_hinzufuegen(
        institution: str,
        degree: str = "",
        field_of_study: str = "",
        start_date: str = "",
        end_date: str = "",
        grade: str = "",
        description: str = ""
    ) -> dict:
        """Fügt eine Ausbildung, Studium oder Weiterbildung hinzu.

        Args:
            institution: Name der Bildungseinrichtung
            degree: Abschluss (z.B. Diplom, Master, Bachelor, Zertifikat)
            field_of_study: Studiengang / Fachrichtung
            start_date: Startdatum
            end_date: Enddatum
            grade: Note / Bewertung
            description: Zusätzliche Details
        """
        # #1148: dieselbe Ausbildung nicht zweimal anlegen
        _schon = _doppelt(db, "ausbildung", {
            "institution": institution, "degree": degree,
            "field_of_study": field_of_study, "start_date": start_date})
        if _schon:
            return _schon
        eid = db.add_education({
            "institution": institution, "degree": degree,
            "field_of_study": field_of_study,
            "start_date": start_date, "end_date": end_date,
            "grade": grade, "description": description,
        })
        return {"status": "gespeichert", "ausbildung_id": eid}

    @mcp.tool()
    def skill_hinzufuegen(
        name: str,
        category: str = "fachlich",
        level: int = 3,
        years_experience: int = 0,
        last_used_year: int = 0
    ) -> dict:
        """Fügt einen Skill (Kompetenz/Fähigkeit/Expertise) zum Bewerberprofil hinzu.

        Für Fachwissen, Tools, Soft Skills, Sprachen und Methoden-Kompetenzen.
        Alternativ: profil_bearbeiten(bereich='skill', aktion='hinzufuegen')

        WICHTIG für Skill-Level-Bewertung:
        - Berücksichtige WANN der Skill zuletzt aktiv genutzt wurde
        - Ein Skill von vor 20 Jahren der seitdem nicht mehr genutzt wurde → Level 1
        - Setze last_used_year auf das Jahr der letzten aktiven Nutzung
        - Level sollte die AKTUELLE Kompetenz widerspiegeln, nicht die historische
        - Beispiel: "C++ Programmierung, 5 Jahre Erfahrung, zuletzt 2008" → level=1, last_used_year=2008

        Args:
            name: Name der Kompetenz (z.B. Python, Projektmanagement, SAP)
            category: fachlich, methodisch, soft_skill, sprache, tool
            level: AKTUELLE Kompetenzstufe 1-5 (1=Grundkenntnisse, 5=Experte). Alte, nicht mehr genutzte Skills → niedrig bewerten!
            years_experience: Jahre Erfahrung (gesamt, auch historisch)
            last_used_year: Jahr der letzten aktiven Nutzung (z.B. 2024). 0 = aktuell/unbekannt.
        """
        # #1148: ein vorhandener Skill bleibt, wie er ist — und das wird gesagt.
        _schon = _skill_schon_da(db, {"name": name})
        if _schon:
            return _schon
        sid, grund = db.add_skill_mit_befund({
            "name": name, "category": category,
            "level": level, "years_experience": years_experience,
            "last_used_year": last_used_year if last_used_year else None,
        }, quelle="eingabe")
        # #1073: kein "gespeichert" ohne ID — genau so blieben drei von
        # zwoelf Skills unbemerkt weg.
        if not sid:
            return _skill_nicht_angelegt(name, grund)
        antwort = {"status": "gespeichert", "skill_id": sid}
        # v1.7.119 (#1054): ein neuer Skill, der in keiner Suchliste
        # steht, ist genau die Drift, die der Abgleich finden soll — und
        # der Moment, in dem man sie am billigsten behebt. Nur ein Satz;
        # geaendert wird nichts (AK 3).
        if sid:
            try:
                from ..services import suchbegriff_abgleich as _ab
                _erg = _ab.abgleich(db)
                _neu = [v for v in _erg["fehlende_skills"]
                        if v["begriff"].strip().lower() == str(name).strip().lower()]
                if _neu:
                    antwort["suchbegriffe"] = {
                        "hinweis": (f"'{name}' steht in keiner Suchliste — "
                                    f"Vorschlag: {_neu[0]['ziel']}."),
                        "werkzeug": ("profil_suchbegriffe_abgleichen("
                                     "aktion='uebernehmen', "
                                     f"schluessel='{_neu[0]['schluessel']}')"),
                    }
            except Exception as _e:
                logger.debug("Abgleich nach skill_hinzufuegen uebersprungen: %s", _e)
        return antwort

    # --- v1.7.0 (#572) Skill-Zeitraeume (diskontinuierlich) ---

    @mcp.tool()
    def skill_zeitraum_hinzufuegen(
        skill_id: str,
        start_jahr: int = None,
        end_jahr: int = None,
        level: int = None,
        notizen: str = "",
    ) -> dict:
        """Fügt einem Skill einen weiteren Zeitraum hinzu (#572).

        Sinnvoll bei Skills mit diskontinuierlicher Erfahrung — z.B. eine
        Programmiersprache 2010-2015 genutzt, Pause, dann 2022-heute wieder.
        Pro Zeitraum kann ein eigenes Niveau (level 1-5) gesetzt werden.

        Args:
            skill_id: ID des Skills.
            start_jahr: Beginn des Zeitraums (Jahr als Zahl).
            end_jahr: Ende. None = läuft noch.
            level: Niveau 1-5 in diesem Zeitraum.
            notizen: Freitext (z.B. 'bei TestCorp im Team Backend').
        """
        try:
            sp_id = db.add_skill_period(
                skill_id, start_year=start_jahr, end_year=end_jahr,
                level=level, notes=notizen
            )
        except Exception as e:
            return {"fehler": f"Fehler beim Anlegen: {e}"}
        return {"status": "angelegt", "zeitraum_id": sp_id}

    @mcp.tool()
    def skill_zeitraeume_anzeigen(skill_id: str) -> dict:
        """Listet alle Zeiträume eines Skills (#572)."""
        periods = db.get_skill_periods(skill_id)
        skill = next((s for s in (db.get_profile() or {}).get("skills", []) if s.get("id") == skill_id), None)
        return {
            "skill_id": skill_id,
            # #1264: der heutige Stand neben den Zeitraeumen; die Stufen der Zeitraeume sind Vergangenheit
            **({"name": skill.get("name"), **skill_stand(skill)} if skill else {}),
            "anzahl": len(periods),
            "zeitraeume": periods,
        }

    @mcp.tool()
    def skill_zeitraum_loeschen(zeitraum_id: str) -> dict:
        """Löscht einen Skill-Zeitraum."""
        ok = db.delete_skill_period(zeitraum_id)
        return {"status": "geloescht" if ok else "nicht_gefunden"}

    @mcp.tool()
    def skills_bereinigen(anwenden: bool = False) -> dict:
        """Findet und entfernt Junk-Skills aus der Extraktion (#681).

        Die Skill-Extraktion erzeugt manchmal Satzfragmente statt echter
        Skills (z.B. 'in Systemen wie Creo', 'Programmierung in CATIA.',
        'SAP oder vergleichbar)'). Dieses Tool findet sie über die
        Garbage-Heuristik und entfernt sie auf Wunsch.

        Args:
            anwenden: False (Default) = nur Vorschau, welche Skills als Junk
                erkannt werden. True = die gefundenen Junk-Skills loeschen.
        """
        junk = db.find_junk_skills()
        if not junk:
            return {"status": "sauber", "anzahl": 0, "skills": []}
        namen = [j["name"] for j in junk]
        # #1073: je Kandidat die Regel, die gegriffen hat — eine
        # Fehlerkennung soll VOR dem Loeschen sichtbar sein.
        kandidaten = [{"name": j["name"], "grund": j.get("grund")} for j in junk]
        if not anwenden:
            return {
                "status": "vorschau",
                "anzahl": len(junk),
                "skills": namen,
                "kandidaten": kandidaten,
                "hinweis": ("Mit skills_bereinigen(anwenden=True) entfernen. "
                            "Vorher je Eintrag den Grund prüfen — ist ein "
                            "echter Skill dabei, NICHT anwenden."),
            }
        geloescht = sum(1 for j in junk if db.delete_skill(j["id"]))
        return {"status": "bereinigt", "geloescht": geloescht, "skills": namen,
                "kandidaten": kandidaten}

    # --- Multi-Profil (4 Tools) ---

    @mcp.tool()
    def profile_auflisten() -> dict:
        """Listet alle vorhandenen Profile auf. Zeigt welches aktiv ist.

        Nutze dieses Tool wenn mehrere Personen den gleichen PC nutzen
        oder wenn der User zwischen Profilen wechseln möchte.
        """
        profiles = db.get_profiles()
        if not profiles:
            return {"status": "keine_profile", "nachricht": "Keine Profile vorhanden. Starte die Ersterfassung."}
        return {
            "status": "ok",
            "anzahl": len(profiles),
            "profile": [
                {
                    "id": p["id"],
                    "name": p["name"] or "(Ohne Name)",
                    "email": p.get("email", ""),
                    "aktiv": bool(p.get("is_active")),
                    "erstellt": p.get("created_at", ""),
                    "aktualisiert": p.get("updated_at", ""),
                }
                for p in profiles
            ],
        }

    @mcp.tool()
    def profil_wechseln(profil_id: str) -> dict:
        """Wechselt zum angegebenen Profil. Alle anderen Profile werden deaktiviert.

        Args:
            profil_id: Die ID des Profils zu dem gewechselt werden soll.
        """
        success = db.switch_profile(profil_id)
        if success:
            profile = db.get_profile()
            return {
                "status": "gewechselt",
                "aktives_profil": profile.get("name") if profile else "?",
                "nachricht": f"Profil gewechselt zu: {profile.get('name') if profile else profil_id}"
            }
        return {"fehler": f"Profil mit ID '{profil_id}' nicht gefunden."}

    @mcp.tool()
    def neues_profil_erstellen(name: str, email: str = "",
                               bestaetigung: bool = False) -> dict:
        """Legt ein ZWEITES Profil an und aktiviert es — für eine andere Person oder eine ganz andere Suche.

        Nicht für die Ersterfassung und nicht zum Ergänzen des eigenen
        Profils (dafür profil_erstellen). Ohne bestaetigung=True kommt nur
        eine Rueckfrage: danach arbeitet PBP mit dem neuen, leeren Profil,
        bis profil_wechseln zurückschaltet.

        Args:
            name: Name der Person für das neue Profil
            email: Optional: E-Mail-Adresse
            bestaetigung: True legt das Profil an, nachdem der Mensch zugestimmt hat.
        """
        # H29 (#1087 G11): stand neben profil_erstellen und legte ohne
        # Rueckfrage ein zweites Profil an und AKTIVIERTE es — danach sah
        # jede Liste leer aus.
        if not bestaetigung:
            aktiv = db.get_profile() or {}
            return {
                "status": "rueckfrage",
                "nachricht": (
                    f"Das legt ein zweites Profil '{name}' an und schaltet darauf um"
                    + (f"; '{aktiv.get('name')}' bleibt gespeichert" if aktiv.get("name") else "")
                    + ". Alle Listen zeigen danach das neue, leere Profil. Soll das so "
                    "sein? Dann erneut mit bestaetigung=True. Zum Ergänzen des "
                    "eigenen Profils ist profil_erstellen der richtige Weg."),
            }
        pid = db.create_profile(name, email)
        return {
            "status": "erstellt",
            "profil_id": pid,
            "name": name,
            "nachricht": f"Neues Profil '{name}' erstellt und aktiviert. Das vorherige Profil wurde gespeichert."
        }

    @mcp.tool()
    def profil_loeschen(profil_id: str, bestaetigung: bool = False) -> dict:
        """Löscht ein Profil und alle zugehörigen Daten (Positionen, Skills, Dokumente).

        ACHTUNG: Diese Aktion kann nicht rückgängig gemacht werden!
        Erstelle vorher ein Backup mit profil_exportieren().

        Zwei Schritte, immer: ohne bestaetigung=True kommt nur eine
        Vorschau mit Zahlen (was wird gelöscht). Erst der zweite Aufruf
        mit bestaetigung=True löscht. Wenn das aktive Profil gelöscht wird
        und es weitere gibt, wechselt PBP automatisch zum nächsten.

        Args:
            profil_id: Die ID des zu löschenden Profils
            bestaetigung: True löscht; ohne kommt nur die Vorschau.
        """
        active_id = db.get_active_profile_id()
        profiles = db.get_profiles()

        # H27 (#1087 G7): bis v1.7.130 verlangte das Werkzeug eine
        # Bestaetigung nur fuer das EINZIGE Profil; ein Zweitprofil wurde
        # sofort samt Positionen, Skills und Dokumenten geloescht. Jetzt
        # gilt fuer jedes Profil dasselbe Muster wie fuer alles
        # Destruktive: Vorschau mit Zahlen, dann bestaetigung=True.
        ziel = next((p for p in profiles if p["id"] == profil_id), None)
        if ziel is None:
            return {"fehler": f"Profil '{profil_id}' gibt es nicht.",
                    "hinweis": "Die IDs stehen in profile_auflisten()."}
        if not bestaetigung:
            from ..services import loeschbereiche
            v = loeschbereiche.vorschau(db, profil_id=profil_id)
            je_bereich = {b: d["zeilen_gesamt"]
                          for b, d in v["bereiche"].items() if d["zeilen_gesamt"]}
            return {
                "status": "vorschau",
                "profil": ziel.get("name") or profil_id,
                "ist_aktiv": profil_id == active_id,
                "einziges_profil": len(profiles) == 1,
                "zeilen_gesamt": v["zeilen_gesamt"],
                "je_bereich": je_bereich,
                "dateien_auf_der_platte": v["dateien_auf_der_platte"],
                "hinweis": (
                    "Noch nichts gelöscht. Das kann nicht rückgängig "
                    "gemacht werden — vorher profil_exportieren() für ein "
                    "Backup. Zum Loeschen erneut mit bestaetigung=True "
                    "aufrufen, nachdem der Mensch zugestimmt hat."),
            }

        if profil_id == active_id:
            if len(profiles) > 1:
                # Switch to another profile first, then delete
                other = next(p for p in profiles if p["id"] != profil_id)
                db.switch_profile(other["id"])
                db.delete_profile(profil_id)
                return {
                    "status": "geloescht",
                    "nachricht": f"Profil gelöscht. Automatisch gewechselt zu: {other['name']}",
                    "aktives_profil": other["name"],
                }
            else:
                db.delete_profile(profil_id)
                return {
                    "status": "geloescht",
                    "nachricht": "Einziges Profil gelöscht. Erstelle ein neues mit profil_erstellen().",
                }

        db.delete_profile(profil_id)
        return {"status": "geloescht", "nachricht": f"Profil {profil_id} und alle zugehörigen Daten wurden gelöscht."}

    # --- Erfassungsfortschritt (2 Tools) ---

    @mcp.tool()
    def erfassung_fortschritt_lesen() -> dict:
        """Liest den Fortschritt der Profil-Ersterfassung.

        Gibt zurück welche Bereiche bereits ausgefüllt sind und welche noch fehlen.
        Nutze dies zu Beginn einer Ersterfassung um zu prüfen ob es eine
        angefangene Erfassung gibt die fortgesetzt werden soll.
        """
        profile = db.get_profile()
        if profile is None:
            return {"status": "kein_profil", "fortschritt": {}}

        # Automatisch berechnen was schon da ist
        fortschritt = profile.get("erfassung_fortschritt", {})
        # H30 (#1087 G9): die Anleitung fuer den naechsten Schritt kommt
        # mit dieser Antwort, nicht vorab im Prompt.
        # #1108: dieselbe Regel wie ueberall (vorher eine dritte Fassung).
        from ..services import ersterfassung_phasen as _phasen
        auto_check = _phasen.stand(profile, fortschritt)
        phase, anleitung = _phasen.anleitung(auto_check)
        return {
            "status": "ok",
            "profil_name": profile.get("name"),
            "bereiche": auto_check,
            "alle_komplett": all(auto_check.values()),
            "fehlende_bereiche": [k for k, v in auto_check.items() if not v],
            "letzte_notizen": fortschritt.get("notizen", ""),
            "phase": phase,
            "anleitung": anleitung,
        }

    @mcp.tool()
    def erfassung_fortschritt_speichern(
        bereich: str,
        abgeschlossen: bool = True,
        notizen: str = ""
    ) -> dict:
        """Speichert den Fortschritt eines Erfassungsbereichs.

        Wird automatisch während der Ersterfassung aufgerufen um den Stand zu merken.
        So kann die Ersterfassung jederzeit unterbrochen und später fortgesetzt werden.

        Args:
            bereich: Name des Bereichs (persoenliche_daten, berufserfahrung, ausbildung, kompetenzen, praeferenzen, review_abgeschlossen). Hat der Mensch keine Berufserfahrung oder keine Ausbildung, bestätige den Bereich mit abgeschlossen=True — dann gilt er als erledigt.
            abgeschlossen: Ob der Bereich fertig ist. False hält offen, True bestätigt.
            notizen: Optionale Notizen zum Fortschritt
        """
        from ..services import ersterfassung_phasen as _phasen
        schluessel = _phasen.bereich_schluessel(bereich)
        if not schluessel:
            # #1108: ein unbekannter Bereich wurde still gespeichert und nie gelesen.
            return {"fehler": f"Unbekannter Bereich '{bereich}'.",
                    "moegliche_bereiche": list(_phasen.BEREICHE)}
        bereich = schluessel
        fortschritt = db.get_erfassung_fortschritt()
        fortschritt[bereich] = abgeschlossen
        if notizen:
            fortschritt["notizen"] = notizen
        db.set_erfassung_fortschritt(fortschritt)

        # UI-Signal: Sobald das Kennlerngespräch arbeitet, Status auf "active" setzen.
        profile_id = db.get_active_profile_id()
        if profile_id:
            # #1376: Claudes Fortschritt oeffnet einen Einrichtungsdialog, den der Mensch
            # geschlossen oder abgeschlossen hat, nicht wieder (bis 1.9.0-beta.1 setzte
            # jeder Aufruf "abgeschlossen" und "geschlossen" zurueck).
            db.set_user_preference(f"profile_onboarding_started_{profile_id}", True)
            conversation_key = f"profile_onboarding_conversation_{profile_id}"
            if db.get_user_preference(conversation_key) != "complete":
                db.set_user_preference(conversation_key, "active")
        # H30 (#1087 G9): was als Naechstes dran ist, samt Anleitung.
        from ..services import ersterfassung_phasen as _phasen
        stand = _phasen.stand(db.get_profile(), fortschritt)
        phase, anleitung = _phasen.anleitung(stand)
        antwort = {"status": "gespeichert", "bereich": bereich, "abgeschlossen": abgeschlossen,
                   "phase": phase, "anleitung": anleitung}
        if abgeschlossen is False:
            # #1375: ein Setter braucht einen Leser, und der Mensch den Weg zurueck.
            antwort["hinweis"] = (
                f"Der Bereich '{bereich}' bleibt offen, auch wenn er schon Einträge hat, "
                f"bis du ihn mit erfassung_fortschritt_speichern(bereich='{bereich}', "
                "abgeschlossen=True) bestätigst.")
        return antwort

    @mcp.tool()
    def kennlerngespraech_abschliessen() -> dict:
        """Markiert das Kennlerngespräch für das aktive Profil als abgeschlossen.

        Dieses Signal wird vom Onboarding in der Web-UI ausgewertet, damit nach dem
        Review direkt zum Schritt "Quellen" weitergegangen werden kann.
        """
        profile_id = db.get_active_profile_id()
        if not profile_id:
            return kein_profil()

        # #1376: "abgeschlossen" und "geschlossen" des Dialogs bleiben, wie der Mensch sie gesetzt hat.
        db.set_user_preference(f"profile_onboarding_started_{profile_id}", True)
        db.set_user_preference(f"profile_onboarding_conversation_{profile_id}", "complete")

        return {
            "status": "ok",
            "profil_id": profile_id,
            # G17 (#744, v1.7.4): der Wizard fuehrt jetzt selbst weiter —
            # Keywords vorschlagen, Smart-Default-Quellen, erste Suche.
            "naechster_schritt": "erste_suche",
            "ui_signal": "profile_onboarding_conversation=complete",
            "nachricht": (
                "Kennlerngespräch abgeschlossen. Fahre DIREKT mit Phase 5 "
                "fort: keyword_vorschlaege() aufrufen, Suchbegriffe "
                "bestätigen lassen, suchkriterien_setzen(), dann "
                "jobsuche_starten(quellen=['bundesagentur', 'arbeitnow', "
                "'jobspy_indeed']) für die erste Suche."
            ),
            # H30 (#1087 G9): die ganze Anleitung zu Phase 5.
            "phase": "suche",
            "anleitung": _phasen_suche(),
        }

    # --- Jobtitel-Vorschläge (2 Tools) ---

    @mcp.tool()
    def jobtitel_speichern(titel: list[str] = [], quelle: str = "auto") -> dict:
        """Speichert vorgeschlagene Jobtitel für das aktive Profil.

        Rufe dieses Tool auf nachdem du das Profil analysiert hast, um passende
        Jobtitel/Stellenbezeichnungen vorzuschlagen. Die Titel werden im Dashboard
        angezeigt und können vom User bearbeitet werden.

        v1.7.4 (#745, F24): Ohne `titel` generiert die lokale KI (Ollama)
        die Vorschläge selbst aus dem Profil — falls installiert und aktiv.
        Sonst kommt ein Hinweis, dass du (Claude) analysieren und mit
        titel=[...] aufrufen sollst.

        WICHTIG: Berücksichtige bei der Analyse:
        - Aktuelle Positionen und deren Titel
        - Branchen und Technologien aus der Berufserfahrung
        - Skill-Level und Aktualität (alte Skills zählen weniger)
        - Typische Stellenbezeichnungen im deutschen Arbeitsmarkt
        - Sowohl deutsch als auch englisch (z.B. "Software-Architekt" UND "Software Architect")

        Args:
            titel: Liste von vorgeschlagenen Jobtiteln (z.B. ["Software-Architekt", "IT-Projektmanager"]). Leer = lokale KI generiert selbst.
            quelle: Woher der Vorschlag kommt: 'auto' (aus Analyse), 'user' (vom Benutzer), 'extraktion' (aus Dokument)
        """
        profile_id = db.get_active_profile_id()
        if not profile_id:
            return kein_profil()

        # F24 (#745): ohne uebergebene Titel generiert die lokale KI selbst
        generiert_von = None
        if not titel:
            try:
                if db.is_ki_feature_enabled("stellenanalyse"):
                    from ..services.llm_service import (
                        Backend, TaskKind, build_profil_kurztext, get_llm_service,
                    )
                    service = get_llm_service(db)
                    if service.select_backend(TaskKind.SUGGEST_JOB_TITLES) == Backend.LOCAL:
                        result = service.run(TaskKind.SUGGEST_JOB_TITLES, {
                            "profil_text": build_profil_kurztext(db.get_profile()),
                        })
                        if result.success and isinstance(result.payload, dict):
                            titel = result.payload.get("titel") or []
                            if titel:
                                generiert_von = "lokale_ki"
                                quelle = "lokale_ki"
            except Exception as exc:
                logger.debug("SUGGEST_JOB_TITLES lokal fehlgeschlagen: %s", exc)
            if not titel:
                return {
                    "status": "keine_titel",
                    "nachricht": (
                        "Keine Titel übergeben und lokale KI nicht "
                        "verfügbar/aktiv. Analysiere das Profil "
                        "(profil_zusammenfassung + projekte_anzeigen) und rufe "
                        "jobtitel_speichern(titel=[...]) mit deinen "
                        "Vorschlägen auf."
                    ),
                }

        existing = {t["title"].lower() for t in db.get_suggested_job_titles(profile_id)}
        added = []
        skipped = []
        for t in titel:
            t = t.strip()
            if not t:
                continue
            if t.lower() in existing:
                skipped.append(t)
                continue
            db.add_job_title(t, source=quelle,
                             confidence=0.8 if quelle in ("auto", "lokale_ki") else 1.0,
                             profile_id=profile_id)
            existing.add(t.lower())
            added.append(t)

        result = {
            "status": "ok",
            "hinzugefuegt": added,
            "uebersprungen_duplikate": skipped,
            "gesamt": len(db.get_suggested_job_titles(profile_id)),
            "hinweis": "Jobtitel sind im Dashboard unter 'Profil' sichtbar und editierbar."
        }
        if generiert_von:
            result["generiert_von"] = generiert_von
        return result

    @mcp.tool()
    def jobtitel_verwalten(titel_id: str = "", aktion: str = "anzeigen", neuer_titel: str = "") -> dict:
        """Verwaltet die gespeicherten Jobtitel (anzeigen, ändern, löschen, deaktivieren).

        Mit `aktion='anzeigen'` (die Vorgabe) kommen alle Titel samt ID. Statt
        der ID genügt auch der Titeltext, genau wie er gespeichert ist.
        Bis v1.7.146 war die Vorgabe `loeschen`: ein Aufruf ohne Aktion
        löschte einen Titel (#1145).

        Args:
            titel_id: ID des Jobtitels oder der Titeltext
            aktion: 'anzeigen' (Vorgabe), 'loeschen', 'aendern', 'deaktivieren', 'aktivieren'
            neuer_titel: Neuer Titeltext (nur bei aktion='aendern')
        """
        pid = db.get_active_profile_id()
        titel = db.get_suggested_job_titles(pid)
        if aktion == "anzeigen":
            return {"titel": [{"id": t["id"], "titel": t["title"],
                               "aktiv": bool(t.get("is_active", 1)),
                               "quelle": t.get("source")} for t in titel],
                    "anzahl": len(titel)}
        if aktion not in ("loeschen", "aendern", "deaktivieren", "aktivieren"):
            return {"fehler": f"Unbekannte Aktion: {aktion}",
                    "moegliche_aktionen": ["anzeigen", "loeschen", "aendern",
                                           "deaktivieren", "aktivieren"]}
        # Bis hierher gab kein Werkzeug die IDs heraus, und eine unbekannte
        # ID meldete trotzdem Erfolg (#997-Klasse). Jetzt: ID oder Text,
        # und "nicht gefunden", wenn es den Titel in diesem Profil nicht gibt.
        wunsch = (titel_id or "").strip()
        treffer = next((t for t in titel if t["id"] == wunsch), None) or next(
            (t for t in titel if (t["title"] or "").strip().lower() == wunsch.lower()), None)
        if not treffer:
            return {"status": "nicht_gefunden",
                    "fehler": f"Keinen Jobtitel '{wunsch}' in diesem Profil gefunden.",
                    "naechster_schritt": "jobtitel_verwalten(aktion='anzeigen') nennt alle Titel mit ID."}
        tid = treffer["id"]
        if aktion == "loeschen":
            ok = db.delete_job_title(tid, profile_id=pid)
            return {"status": "geloescht" if ok else "nicht_gefunden", "titel": treffer["title"]}
        if aktion == "aendern":
            if not (neuer_titel or "").strip():
                return {"fehler": "neuer_titel fehlt."}
            ok = db.update_job_title(tid, {"title": neuer_titel.strip()}, profile_id=pid)
            return {"status": "geaendert" if ok else "nicht_gefunden",
                    "vorher": treffer["title"], "titel": neuer_titel.strip()}
        ok = db.update_job_title(tid, {"is_active": 0 if aktion == "deaktivieren" else 1},
                                 profile_id=pid)
        return {"status": ("deaktiviert" if aktion == "deaktivieren" else "aktiviert")
                if ok else "nicht_gefunden", "titel": treffer["title"]}

    # --- Datenbereiche loeschen (#1025) ---

    @mcp.tool()
    def daten_bereiche_anzeigen(profil_id: str = "") -> dict:
        """Zeigt, was in welchem Datenbereich steht — ohne etwas zu ändern.

        Die Antwort auf „was verliere ich eigentlich?". PBP hatte drei
        Löschwege mit drei verschiedenen Vorstellungen davon, was
        dazugehört; die Bereiche kommen jetzt aus dem Schema, und ein
        Guard hält jede Tabelle der Datenbank dagegen.

        Args:
            profil_id: Nur dieses Profil betrachten. Leer = alle Profile.
                Geteilte Bereiche (Einstellungen, Quellen-Gesundheit)
                gelten für ALLE Profile und bleiben bei einem einzelnen
                Profil unangetastet — sie werden benannt.
        """
        from ..services import loeschbereiche

        v = loeschbereiche.vorschau(db, profil_id=profil_id or None)
        waisen = loeschbereiche.verwaiste_zeilen(db)
        v["verwaiste_zeilen"] = waisen["zeilen_gesamt"]
        if waisen["zeilen_gesamt"]:
            v["verwaiste_hinweis"] = (
                "Diese Zeilen zeigen auf ein Profil oder eine Zeile, die "
                "es nicht mehr gibt — Altschaden der bisherigen "
                "Löschwege. `daten_bereiche_leeren` legt keine neuen an.")
        return v

    @mcp.tool()
    def sicherungen_anzeigen() -> dict:
        """Zeigt die Sicherungen von PBP: wann, warum, wie gross, ob mit
        Dokumenten — und wann zuletzt gesichert wurde.

        PBP sichert einmal am Tag von selbst, vor dem Leeren eines
        Bereichs und vor dem Zusammenführen zweier Stellen. Zurückholen
        geht im Dashboard (Einstellungen › Datenschutz › Daten &
        Sicherung) und wirkt beim nächsten Start.
        """
        from ..services import sicherung
        alle = sicherung.liste(db)
        alter = sicherung.alter_tage(db)
        return {
            "sicherungen": alle[:20],
            "anzahl": len(alle),
            "letzte_vor_tagen": round(alter, 1) if alter is not None else None,
            "vorgemerkt": sicherung.vormerkung(db),
            "hinweis": (
                "Noch keine Sicherung — sicherung_anlegen() legt eine an."
                if alter is None else
                "Einen Stand zurückholen: im Dashboard unter Einstellungen › "
                "Datenschutz › Daten & Sicherung."),
        }

    @mcp.tool()
    def sicherung_anlegen() -> dict:
        """Legt jetzt eine Sicherung an — Datenbank und Dokumente, im
        Hintergrund. Sinnvoll vor größeren Aufräumaktionen oder wenn die
        letzte Sicherung alt ist (sicherungen_anzeigen)."""
        from ..services import sicherung
        erg = sicherung.im_hintergrund(db, "manuell")
        if erg["status"] == "laeuft_bereits":
            return {"status": "laeuft_bereits",
                    "nachricht": "Eine Sicherung läuft gerade schon."}
        return {"status": "gestartet", "job_id": erg["job_id"],
                "nachricht": ("Sicherung läuft im Hintergrund. In einer Minute "
                              "zeigt sicherungen_anzeigen() sie an.")}

    @mcp.tool()
    def daten_bereiche_leeren(bereiche: list = None, profil_id: str = "",
                              bestaetigung: str = "") -> dict:
        """Leert ausgewählte Datenbereiche. Vorschau ist die Vorgabe.

        Ohne `bestaetigung` wird NICHTS gelöscht — es kommt eine
        Vorschau mit Zahlen je Bereich zurück. Zum Ausführen muss
        `bestaetigung='LOESCHEN'` gesetzt werden.

        Args:
            bereiche: Welche Bereiche — 'profil', 'bewerbungen',
                'stellen', 'dokumente', 'einstellungen', 'gelerntes'.
                Leer = alle.
            profil_id: Nur dieses Profil. Leer = alle Profile; geteilte
                Bereiche gehen dann mit.
            bestaetigung: 'LOESCHEN' führt aus. Alles andere zeigt nur.

        Zum Bereich `stellen` gehört ausdrücklich: mit den aussortierten
        Stellen verschwinden auch die Lernsignale (Ablehnungsgründe,
        Wiedergänger-Muster, Kalibrierung).
        """
        from ..services import loeschbereiche

        gewuenscht = list(bereiche or loeschbereiche.BEREICHE)
        unbekannt = [b for b in gewuenscht if b not in loeschbereiche.BEREICHE]
        if unbekannt:
            return {"fehler": f"Unbekannte Bereiche: {unbekannt}",
                    "moegliche_bereiche": list(loeschbereiche.BEREICHE)}

        if bestaetigung != "LOESCHEN":
            v = loeschbereiche.leeren(
                db, gewuenscht, profil_id=profil_id or None, dry_run=True)
            v["naechster_schritt"] = (
                "Zum Ausführen: daten_bereiche_leeren(..., "
                "bestaetigung='LOESCHEN')")
            return v

        vorher = loeschbereiche.verwaiste_zeilen(db)["zeilen_gesamt"]
        # #1098: vorher sichern; ohne Sicherung wird nichts geloescht.
        erg = loeschbereiche.leeren(
            db, gewuenscht, profil_id=profil_id or None, dry_run=False,
            sichern=True)
        if erg.get("status") == "abgebrochen":
            return erg
        nachher = loeschbereiche.verwaiste_zeilen(db)["zeilen_gesamt"]
        # Die Probe auf die eigene Arbeit: ein Löschvorgang darf keine
        # Zeile zurücklassen, die auf nichts mehr zeigt. Genau das war
        # der zweite Befund des Issues.
        erg["verwaiste_zeilen_vorher"] = vorher
        erg["verwaiste_zeilen_nachher"] = nachher
        if nachher > vorher:
            erg["warnung"] = (
                f"Es sind {nachher - vorher} neue verwaiste Zeilen "
                "entstanden — bitte melden, das ist ein Defekt.")
        logger.info("Datenbereiche geleert: %s (Profil %s), %d Zeilen",
                    gewuenscht, profil_id or "alle", erg["zeilen_gesamt"])
        return erg

    @mcp.tool()
    def profil_einordnung() -> dict:
        """Wie PBP dein Profil einordnet — Feld, Niveau und Form.

        Die Einordnung steuert, welche Quellen empfohlen werden. Sie war
        bis v1.7.125 über KEIN Werkzeug erreichbar: es gab sie nur im
        Dashboard und intern für Elwosa, obwohl die Wiki-Seite einen
        Weg über Claude versprach (#1070).

        Drei Angaben statt einer (an der Klassifikation der Berufe 2010
        orientiert):

        * **Feld** — in welchem Berufsbereich du arbeitest
        * **Niveau** — Helfer, Fachkraft, Spezialist oder Experte, samt
          der Grundlage (Berufsbezeichnung oder nur Berufsjahre)
        * **Form** — Festanstellung, freiberuflich, Studium, Praktikum

        Bis v1.7.124 beantwortete EIN Schluessel alle drei Fragen, und
        der erste Treffer gewann: ein freiberuflicher Senior-Entwickler
        wurde `freelance` und verlor damit die Tech-Quellen. Jetzt
        stehen alle Treffer da, und die Empfehlung kommt aus der
        Kombination.

        Ist ein Wert `unbekannt`, heisst das "nicht einzuordnen" und
        NICHT "trifft nicht zu" — PBP empfiehlt dann breit statt schmal.
        """
        profile = db.get_profile()
        if not profile:
            return kein_profil("dein Profil einordnen")

        from ..services.profile_classifier import (
            recommend_sources, suchbegriffe_aus)
        erg = recommend_sources(profile, suchbegriffe_aus(db))
        return {
            "feld": erg.get("feld"),
            "feld_name": erg.get("feld_name"),
            "berufsbereich": erg.get("bereich"),
            "weitere_felder": [
                {"feld": f["feld"], "name": f["name"],
                 "treffer": f["gewicht"], "begriffe": f["begriffe"]}
                for f in (erg.get("alle_felder") or [])[1:]
            ],
            "niveau": erg.get("niveau"),
            "niveau_name": erg.get("niveau_name"),
            "niveau_grundlage": erg.get("niveau_beleg"),
            # #1074: jede Angabe nennt ihre Grundlage — bei der Form, die
            # am weitesten danebenlag, fehlte sie.
            "feld_grundlage": erg.get("feld_beleg"),
            "feld_aus_lebenslauf": erg.get("lebenslauf_feld"),
            "quereinstieg": erg.get("quereinstieg"),
            "form": erg.get("form"),
            "formen": erg.get("formen"),
            "form_grundlage": erg.get("form_beleg"),
            "berufsjahre": erg.get("berufsjahre"),
            "schluessel": erg.get("type"),
            "label": erg.get("label"),
            "konfidenz": erg.get("confidence"),
            "begruendung": erg.get("reasons"),
            "empfohlene_quellen": erg.get("recommended"),
            "quellen_herkunft": erg.get("quellen_herkunft"),
            "nicht_angeboten_weil_defekt": erg.get("ausgelassen_defekt"),
            "hinweis": erg.get(
                "hinweis",
                "Quellen aktivierst du im Dashboard unter "
                "Einstellungen › Quellen."),
        }
