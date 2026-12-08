"""Werkzeugkatalog: Tag, Beschreibung und Parametertexte je Werkzeug (H21, #1087 G1, G14).

Bis v1.7.134 bekam Claude 261 Werkzeuge mit zusammen rund 175.000
Zeichen Beschreibung, darin 327 Issue-Verweise und die Entwicklungs-
geschichte jedes Werkzeugs. Rund 50 davon sind Reparatur-, Nachzieh- und
Diagnosewerkzeuge, die im Alltag niemand braucht; sie standen
ungekennzeichnet neben `stellen_anzeigen`.

Hier entsteht, was Claude beim Registrieren sieht:

* **Tag** — genau einer aus `alltag`, `einstellung`, `wartung`,
  `entwickler`. `wartung` und `entwickler` sind nur im Expertenmodus
  sichtbar (`EXPERTEN_TAGS`, Einstellung `expertenmodus`).
* **Beschreibung** — Zweck und Einsatz in hoechstens `MAX_ZEICHEN`
  Zeichen, ohne Issue-Nummern und Versionsgeschichte. Kuratiert fuer die
  Werkzeuge des Kernwegs (`KURZ`), sonst aus dem Docstring abgeleitet.
  Der Docstring bleibt die Entwicklerdokumentation im Code.
* **Parametertexte** — aus dem `Args:`-Block, je Parameter im
  Eingabeschema statt im Fliesstext. Dorthin gehoeren sie: Claude liest
  sie beim Aufruf, nicht beim Auswaehlen.

Ein Werkzeug, das hier fehlt, gilt als `alltag`. Ein Guard prueft, dass
jeder Name in den Listen registriert ist und dass kein sichtbarer Text
ein ausgeblendetes Werkzeug nennt, ohne den Expertenmodus zu erwaehnen.
"""
from __future__ import annotations

import re

from . import bewerbung_status as _bs

MAX_ZEICHEN = 600
MAX_PARAMETER = 300
TAGS = ("alltag", "einstellung", "wartung", "entwickler")
EXPERTEN_TAGS = frozenset({"wartung", "entwickler"})

# Einmalige Reparaturen, Nachzieh- und Migrationslaeufe: nichts davon
# gehoert in einen Bewerbungsalltag. Nur im Expertenmodus sichtbar.
WARTUNG = frozenset({
    "ablehnungsgruende_vereinheitlichen",
    "automatik_uebertragungen_pruefen",
    "beschreibungen_nachladen_bestand",
    "bewerbung_notiz_drift",
    "bewerbung_notizen_zusammenfuehren",
    "bewerbungs_stellen_abgleichen",
    "dokument_dateien_uebersicht",
    "dokument_typen_nachziehen",
    "dokumente_text_nachziehen",
    "gehaelter_neu_auswerten",
    "phantom_termine_bereinigen",
    "profil_umlaute_reparieren",
    "quellen_aus_urls_korrigieren",
    "recherche_notizen_zusammenfuehren",
    "skills_bereinigen",
    "stellen_dubletten_pruefen",
    "stellen_merkmale_nachziehen",
    "stellen_qualitaet_pruefen",
    "stellen_urls_heilen",
    "termin_dubletten_bereinigen",
    "verwaiste_stellenrefs_bereinigen",
})

# Werkzeuge zum Untersuchen von PBP selbst.
ENTWICKLER = frozenset({
    "extraktions_verlauf",
    "pbp_mcp_diagnose",
})

# Einstellungen: sichtbar, aber kein Arbeitsschritt.
EINSTELLUNG = frozenset({
    "ablehnungsgrund_aktivieren_setzen", "ablehnungsgrund_anlegen",
    "ablehnungsgrund_loeschen", "ablehnungsgrund_umbenennen",
    "ablehnungsgruende_wiederherstellen",
    "ablage_ordner", "ats_firmen_verwalten", "automatik_setzen",
    "automatik_status", "custom_quelle_hinzufuegen", "custom_quelle_loeschen",
    "custom_quellen_anzeigen", "daten_bereiche_anzeigen",
    "daten_bereiche_leeren", "elwosa_pause", "elwosa_tonfall",
    "expertenmodus_setzen", "fahrstrecken_verwalten", "ki_features_lesen",
    "ki_features_setzen", "komponente_installieren", "komponente_pfad_setzen",
    "komponenten_status", "kontakt_kategorie_anlegen",
    "kontakt_kategorie_bearbeiten", "kontakt_kategorie_loeschen",
    "kontakt_kategorien_auflisten", "muss_tor_setzen", "ollama_autostart",
    "ollama_beenden", "ollama_kontext", "plugins_anzeigen", "schnellzugriff_setzen",
    "schwelle_stufe_setzen", "scoring_konfigurieren", "sicherung_anlegen",
    "sicherungen_anzeigen", "stellen_entfernen_nach_quelle",
    "suchkriterien_bearbeiten", "suchkriterien_setzen", "telemetrie_setzen",
    "telemetrie_status", "umgang_mit_unbekannt_setzen",
    "update_status", "update_einstellungen_setzen", "update_jetzt_installieren", "update_zurueckschalten",
    "speicher_anzeigen", "speicher_bereinigen",
    "mail_quelle_anzeigen", "mail_quelle_einstellen",
})

# #1236: die Werkzeuge des optionalen API-Wegs. Sie werden nur registriert, wenn beim Start ein Schluessel in
# der Umgebung steht (`tools.register_all`), und stehen deshalb NICHT in EINSTELLUNG -- ein Guard haelt jede
# Liste dort gegen die registrierten Werkzeuge. Den Tag tragen sie trotzdem.
API_WEG = frozenset({"api_weg_anzeigen", "api_weg_einstellen", "api_weg_pruefen"})

# Kuratierte Beschreibungen fuer den Kernweg: Zweck, wann, wann nicht.
KURZ = {
    "ki_lernstand": (
        "Zeigt, wie oft die lokale KI mit ihrer Bewertung richtig lag (Quote, "
        "Verlauf, häufigste Fehler, größte Abweichungen). Nutzen, wenn der "
        "Mensch fragt, ob der KI zu trauen ist, oder bevor du eine automatisch "
        "aussortierte Stelle zurückholst. Ohne Parameter, nur lesend: es gibt nichts "
        "einzustellen, die KI lernt von selbst aus den Entscheidungen des Menschen und von Claude."),
    "profil_status": (
        "Prüft, ob es ein Profil gibt, und nennt den nächsten sinnvollen "
        "Schritt. Zu Beginn jedes Gesprächs aufrufen, bevor du etwas "
        "empfiehlst: ohne Profil ist der Weg die Ersterfassung "
        "(ersterfassung_starten), mit Profil nennt die Antwort, was als "
        "Nächstes fehlt (Suchbegriffe, erste Suche, offene Stellen). Liest "
        "nur, verändert nichts."),
    "stellen_anzeigen": (
        "Listet die gespeicherten Stellen, sortiert nach Punkten; Stellen "
        "mit fachlichem k.o. stehen am Ende. Nutzen, wenn der Mensch sehen "
        "will, was gefunden wurde, oder bevor du eine Stelle einordnest. "
        "Nicht für neue Treffer — dafür jobsuche_starten. Punkte messen, "
        "wie gut eine Anzeige die Suchbegriffe trifft, nicht die Passung "
        "zum Lebenslauf. Jede Stelle trägt einen Link ins Dashboard."),
    "fit_analyse": (
        "Liefert für eine Stelle den vollen Anzeigentext, die getroffenen "
        "und fehlenden Suchbegriffe, Rahmen (Entfernung, Gehalt, Remote) und "
        "eine Einordnung. Nutzen, bevor du eine einzelne Stelle "
        "bewertest. Liest nur. Hast du Anzeige und Profil gelesen, speichere "
        "deine Bewertung mit stelle_urteil_speichern — sonst bleibt die Stelle "
        "'nicht beurteilt'."),
    "stelle_einordnen": (
        "Ordnet eine Stelle ein: behalten ('passt') oder aussortieren "
        "('passt_nicht' mit Grund aus der Liste). Nutzen für einzelne "
        "Stellen nach einer Entscheidung des Menschen. Für viele Stellen "
        "stellen_bulk_bewerten, für eine gelesene Bewertung "
        "stelle_urteil_speichern. Nur Gruende aus 'verfuegbare_gruende' "
        "verwenden, nie eigene erfinden."),
    "stellen_bulk_bewerten": (
        "Sortiert viele Stellen auf einmal nach Filtern aus (Punkte, "
        "Titelwörter, Beschreibungswörter, Quelle, Alter, Sprache). Arbeitet nur in "
        "der Datenbank, ohne KI, und kostet deshalb nichts. Erst mit "
        "dry_run=True die Vorschau zeigen und bestaetigen lassen, dann mit "
        "dry_run=False anwenden. Nicht für einzelne Stellen — dafür "
        "stelle_einordnen. Aussortieren ist umkehrbar (stelle_reaktivieren)."),
    "stellen_filter_verwalten": (
        "Speichert eigene Filter mit Namen: als Ansicht (nur filtern, "
        "stellen_anzeigen(ansicht=...)) oder als Regel, die passende NEUE "
        "Treffer nach jeder Suche aussortiert. Dieselben Bedingungen wie "
        "stellen_bulk_bewerten, dazu die Sprache der Anzeige. Nutzen, wenn der "
        "Mensch einen Filter dauerhaft will; einmalig reicht "
        "stellen_bulk_bewerten. Eine Regel ändert beim Anlegen nichts am "
        "Bestand (aktion='anwenden' mit Vorschau). Gründe nur aus der Liste, "
        "nie erfinden."),
    "jobsuche_starten": (
        "Startet eine Suche über die gewählten Jobbörsen im Hintergrund "
        "und gibt eine job_id zurück. Nutzen, wenn Suchbegriffe gesetzt "
        "sind und neue Stellen gebraucht werden. Nicht warten und nicht in "
        "einer Schleife pruefen: den Stand fragt jobsuche_status(), auch "
        "ohne job_id. Browser-Jobbörsen nennt die Antwort gesondert."),
    "jobsuche_status": (
        "Zeigt Stand und Ergebnis einer Jobsuche: Fortschritt, neue Stellen "
        "je Quelle, Quellen ohne Ergebnis. Ohne job_id die letzte Suche — so "
        "funktioniert es auch in einem neuen Gespräch. Einmal fragen, wenn "
        "der Mensch wissen will, wie weit die Suche ist; nicht in einer "
        "Schleife aufrufen. Neue Stellen zeigt danach stellen_anzeigen."),
    "bewerbung_erstellen": (
        "Legt eine Bewerbung an (Firma, Titel, Status, optional Stelle, "
        "Kontakt, Notiz). Nutzen, wenn sich der Mensch beworben hat oder es "
        "gleich tut. Vorher firma_kontext aufrufen, damit keine doppelte "
        "Bewerbung entsteht. Für Änderungen bewerbung_bearbeiten, für "
        "einen Statuswechsel bewerbung_status_aendern."),
    "bewerbung_status_aendern": (
        "Setzt den Status einer Bewerbung auf genau eines dieser Wörter, "
        "klein geschrieben: " + ", ".join(_bs.ALLE) + ". Mit optionaler "
        "Notiz und Absagegrund; der Verlauf bekommt einen Eintrag. Nutzen, "
        "wenn sich im Verfahren etwas tut. Absagegründe nur aus der Liste "
        "oder aus dem, was die Firma geschrieben hat — nie erfinden. Für "
        "andere Felder bewerbung_bearbeiten."),
    "bewerbung_bearbeiten": (
        "Ändert Felder einer Bewerbung: Titel, Firma, Ort, Gehalt, "
        "Ansprechpartner, Vermittler, Endkunde, Bewerbungsweg. Eine Notiz "
        "wird angehaengt, nie überschrieben. Nutzen, wenn sich Angaben "
        "aendern oder nachgetragen werden. Für den Status "
        "bewerbung_status_aendern, für eine reine Notiz bewerbung_notiz, "
        "für Termine meeting_hinzufuegen. Den Absagegrund einer schon "
        "abgelehnten Bewerbung trägt ablehnungsgrund nach."),
    "bewerbung_details": (
        "Zeigt eine Bewerbung vollstaendig: Stelle mit Anzeigentext, "
        "Verlauf, Termine, Dokumente, Kontakte, Recherche, offene Aufgaben "
        "und einen Link ins Dashboard. Zuerst aktueller_stand lesen "
        "(nächster Termin mit Status, letzter Eintrag, offene Aufgaben): "
        "Notizen und ältere Einträge können überholt sein. Nutzen, bevor "
        "du über eine Bewerbung sprichst, ein Anschreiben oder eine "
        "Vorbereitung baust oder etwas daran änderst. Liest nur. Für die "
        "Liste aller Bewerbungen bewerbungen_anzeigen."),
    "bewerbungen_anzeigen": (
        "Listet die Bewerbungen mit Status, Datum, Firma und Link ins "
        "Dashboard, optional nach Status gefiltert (dieselben Wörter wie "
        "bei bewerbung_status_aendern; ein unbekanntes Wort wird mit der "
        "Liste der gültigen beantwortet); abgeschlossene nur auf "
        "Wunsch. Nutzen für einen Überblick oder um eine Bewerbung zu "
        "finden. Für eine einzelne Bewerbung mit allem Drum und Dran "
        "bewerbung_details, für den Stand bei einer Firma firma_kontext. "
        "Liest nur."),
    "firma_kontext": (
        "Sagt, was PBP über eine Firma weiss: Bewerbungen mit Status, "
        "Stellen, Kontakte, Vermittler, Endkunden, Anfragen, Blacklist, "
        "jeweils mit Verweis, dazu eine Warnung vor Doppelvorstellung. "
        "IMMER aufrufen, bevor du etwas über den Stand bei einer Firma "
        "sagst oder eine Bewerbung anlegst — nie aus dem Gedächtnis "
        "antworten. Liest nur."),
    "suchkriterien_setzen": (
        "Setzt die Suchbegriffe (MUSS, PLUS, MINUS, Ausschluss), Regionen, "
        "Wohnort, Anstellungsformen und Entfernung — ersetzt die Listen "
        "komplett. Nutzen nach der Ersterfassung oder wenn der Mensch neu "
        "sortieren will. Einzelne Begriffe ändert suchkriterien_bearbeiten. "
        "Begriffe aus dem Profil ableiten, nicht raten."),
    "suchkriterien_anzeigen": (
        "Zeigt die aktuellen Suchbegriffe (MUSS, PLUS, MINUS, Ausschluss), "
        "Regionen, Wohnort, Entfernung, Gehaltsangaben und die Schwelle. "
        "Nutzen, bevor du Suchbegriffe vorschlägst, eine leere Trefferliste "
        "erklärst oder eine Suche startest. Liest nur; aendern mit "
        "suchkriterien_setzen (alles) oder suchkriterien_bearbeiten "
        "(einzelne Begriffe)."),
    "stelle_urteil_speichern": (
        "Speichert deine Bewertung einer Stelle, nach dem Lesen von Anzeige und "
        "Profil (empfohlen, bedingt, nicht_empfohlen), mit "
        "Begruendung. Nur nach echtem Lesen; aus den Punkten abgeleitet "
        "ist sie falsch. Die Bewertung steht "
        "danach an der Stelle und in der Trefferliste, bis sich Profil oder "
        "Anzeige aendern."),
    "aufgaben_uebersicht": (
        "Zeigt alles Offene an einer Stelle: fällige und kommende "
        "Nachfassungen, Aufgaben und Termine, nach Fälligkeit sortiert, je "
        "mit Link ins Dashboard. Nutzen, wenn der Mensch fragt, was ansteht, "
        "oder zu Beginn einer Arbeitssitzung. Liest nur; erledigen mit "
        "follow_up_erledigen bzw. todo_erledigen, neue Aufgabe mit "
        "todo_anlegen."),
    "stelle_manuell_anlegen": (
        "Legt eine Stelle von Hand an (Titel, Firma, Anzeigentext, URL, "
        "Kontakt), etwa aus einer Mail, einem Anruf oder einem Link. Prüft "
        "Dubletten (auch Aussortiertes, dann als Hinweis), Blacklist und "
        "frühere Bewerbungen. Ohne URL, Dokument oder Kontakt ist die "
        "Stelle später kaum wiederzufinden — dann nachfragen. Aus Google "
        "Jobs gelten Remote und Ort erst mit dem Original (Detail-URL und "
        "Text), davor bleibt das Arbeitsmodell unbekannt. Treffer aus dem "
        "Browserlauf: im Zweifel eintragen, viele auf einmal mit "
        "browser_treffer_uebernehmen. Was PBPs eigene Suche schon angelegt "
        "hat, nicht doppelt."),
    "browser_treffer_uebernehmen": (
        "Übernimmt die Ernte eines Browserlaufs (StepStone, XING, Indeed, "
        "Google Jobs, Heise, eigene Quellen) in einem Zug nach PBP, mit "
        "denselben Prüfungen wie stelle_manuell_anlegen: Blacklist, "
        "Dubletten, Anker. Im Zweifel eintragen: eine Karte ohne Volltext "
        "ist trotzdem eine Stelle. Erst mit dry_run=True die Vorschau, "
        "dann dry_run=False: legt an und verbucht den Lauf, auch wenn "
        "nichts angelegt wird. rohtreffer immer mitgeben. Danach wartet "
        "die Ernte im Dashboard unter Stellen zu prüfen."),
    "profil_erstellen": (
        "Legt das Profil an oder ergänzt es (Name, Kontakt, Kurzprofil, "
        "Praeferenzen). Teil der Ersterfassung. Die Antwort nennt Dokumente, "
        "die dabei uebernommen wurden, und den nächsten Schritt — meist "
        "extraktion_starten für den Lebenslauf. Nicht für ein zweites "
        "Profil: dafür neues_profil_erstellen, und nur nach Rückfrage."),
}


_PAREN_HISTORIE = re.compile(
    r"\s*\((?:[^()]*?(?:#\d|\bv\d+\.\d|beta\.\d|seit\s+v|\b[A-J]\d{1,2}\b)[^()]*?)\)")
_HISTORIE = re.compile(
    r"#\d{2,4}|\bv\d+\.\d+|beta\.\d+|\bBis v|\bseit v|Gemessen|^Hintergrund\s*:|"
    r"Praxis-Fall|MERKE|Bug\b|\bFix\b|frueher|bisher|Bis hierher|Vorher", re.I)
_SATZ = re.compile(r"(?<=[.!?])\s+(?=[A-ZÄÖÜ`'\"(])")


def _abschnitte(doc: str) -> tuple[str, str]:
    """(Beschreibung, Args-Block) aus einem Docstring."""
    m = re.search(r"^\s*(Args|Arguments|Parameter)\s*:\s*$", doc, re.M)
    if not m:
        return doc, ""
    rest = doc[m.end():]
    ende = re.search(r"^\s*(Returns|Rueckgabe|Raises|Beispiel)\s*:\s*$", rest, re.M)
    return doc[:m.start()], rest[:ende.start()] if ende else rest


def _saetze(text: str):
    for absatz in re.split(r"\n\s*\n", text):
        flach = " ".join(z.strip() for z in absatz.strip().splitlines())
        if not flach:
            continue
        flach = _PAREN_HISTORIE.sub("", flach)
        for s in _SATZ.split(flach):
            yield s.strip()


# #1355: "v1.7.12: setzt ..." - die Versionsangabe vor dem Zweck-Satz.
_VERSIONS_PRAEFIX = re.compile(
    r"^\s*(?:v\d+\.\d+(?:\.\d+)?(?:-beta\.\d+)?|beta\.\d+)\s*[:,\-–—]?\s*")
_VERSIONS_MARKE = re.compile(
    r"\s*\(?#\d{2,4}[^)\s]*\)?|\s*\b(?:seit\s+|ab\s+)?v\d+\.\d+(?:\.\d+)?(?:-beta\.\d+)?\b",
    re.I)


def ohne_versionsangabe(satz: str) -> str:
    """Den Satz behalten, nur Versions- und Issue-Angaben entfernen (#1355)."""
    rest = _VERSIONS_PRAEFIX.sub("", satz)
    rest = _VERSIONS_MARKE.sub("", rest).strip()
    if rest == satz.strip():
        return rest  # nichts entfernt: Schreibweise bleibt (Feldnamen wie 'titel')
    return rest[:1].upper() + rest[1:] if rest else rest


def ohne_historie(text: str) -> str:
    """Saetze ohne Versions- und Issue-Geschichte, ein Absatz.

    #1355: Der ERSTE Satz traegt den Zweck des Werkzeugs und bleibt immer
    stehen; aus ihm verschwindet nur die Versionsangabe. Vorher fiel er
    bei 16 Werkzeugen weg ("Setzt die Hintergrund-Automatik." traf das
    Wort "Hintergrund"), und Claude sah nur noch Parameter.
    """
    teile: list[str] = []
    for satz in _saetze(text):
        if not satz:
            continue
        if not teile:
            erster = ohne_versionsangabe(satz)
            if erster:
                teile.append(erster)
            continue
        if not _HISTORIE.search(satz):
            teile.append(satz)
    return " ".join(teile)


def kuerzen(text: str, grenze: int = MAX_ZEICHEN) -> str:
    """Auf `grenze` Zeichen, an einer Satzgrenze."""
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= grenze:
        return text
    stueck = text[:grenze]
    punkt = max(stueck.rfind(". "), stueck.rfind("! "), stueck.rfind("? "))
    if punkt >= grenze // 3:
        return stueck[:punkt + 1]
    wort = stueck[:grenze - 2].rfind(" ")
    return stueck[:wort].rstrip(",;:") + " …"


def beschreibung(name: str, doc: str) -> str:
    """Die Beschreibung, die Claude beim Auswaehlen liest."""
    if name in KURZ:
        return KURZ[name]
    text, _ = _abschnitte(doc or "")
    kurz = kuerzen(ohne_historie(text))
    if not kurz:
        # Ein Docstring aus nichts als Geschichte: die erste Zeile traegt
        # trotzdem den Zweck.
        erster = re.split(r"\n\s*\n", text.strip())[0] if text.strip() else name
        erster = " ".join(z.strip() for z in erster.splitlines())
        erster = re.sub(r"^\s*(?:v\d+\.\d+(?:\.\d+)?(?:-beta\.\d+)?|beta\.\d+)\s*[:,-]?\s*", "", erster)
        erster = _PAREN_HISTORIE.sub("", erster)
        kurz = kuerzen(re.sub(r"\s*\(?#\d{2,4}[^)\s]*\)?", "", erster))
    # Ein Einzeiler wie "Listet Todos." sagt nicht, womit man ihn aufruft:
    # die Parameternamen gehoeren dann in den Satz.
    parameter = list(parameter_texte(doc or ""))
    if len(kurz) < 120 and parameter:
        kurz = kuerzen(f"{kurz} Parameter: {', '.join(parameter)}.")
    return kurz


def parameter_texte(doc: str) -> dict[str, str]:
    """Je Parameter der Text aus dem Args-Block, ohne Geschichte."""
    _, args = _abschnitte(doc or "")
    if not args:
        return {}
    aus: dict[str, list[str]] = {}
    aktuell = None
    einzug = None
    for zeile in args.splitlines():
        if not zeile.strip():
            continue
        m = re.match(r"^(\s*)([A-Za-z_][A-Za-z0-9_]*)\s*(?:\([^)]*\))?\s*:\s*(.*)$", zeile)
        tiefe = len(zeile) - len(zeile.lstrip())
        if m and (einzug is None or tiefe <= einzug):
            einzug = tiefe
            aktuell = m.group(2)
            aus[aktuell] = [m.group(3)]
        elif aktuell:
            aus[aktuell].append(zeile.strip())
    ergebnis = {}
    for name, teile in aus.items():
        text = ohne_historie(" ".join(teile)) or re.sub(
            r"\s*\(?#\d{2,4}[^)\s]*\)?", "", " ".join(teile)).strip()
        if text:
            ergebnis[name] = kuerzen(text, MAX_PARAMETER)
    return ergebnis


# H29 (#1087 G11): alte Namen, die einen Release lang weiter erreichbar sind (`tools.veralteter_name`). Ein Alias traegt den Tag
# seines neuen Namens. Leer seit 1.8.0 (#1148 Punkt 13): `stelle_bewerten`, `stelle_analyse_speichern` und `jobtitel_vorschlagen`
# galten seit v1.7.135 "einen Release lang" und sind entfallen; ein kuenftiger Rename traegt sich hier wieder ein.
ALIASE: dict = {}


def tag(name: str) -> str:
    name = ALIASE.get(name, name)
    if name in WARTUNG:
        return "wartung"
    if name in ENTWICKLER:
        return "entwickler"
    if name in EINSTELLUNG or name in API_WEG:
        return "einstellung"
    return "alltag"


def ausgeblendet(name: str) -> bool:
    return tag(name) in EXPERTEN_TAGS


def expertenmodus(db) -> bool:
    """Vorgabe AUS: wer nichts einstellt, sieht nur Alltag und Einstellungen."""
    try:
        return db.get_setting("expertenmodus", False) is True
    except Exception:
        return False


def beim_start_sichtbar(db) -> bool:
    """Was der Server beim Start zeigt: die Einstellung, oder
    `BA_EXPERTENMODUS=1` (Testumgebung und Fehlersuche — die Suite ruft
    Wartungswerkzeuge direkt auf und braucht sie sichtbar)."""
    import os
    return os.environ.get("BA_EXPERTENMODUS") == "1" or expertenmodus(db)


def expertenmodus_setzen(db, an: bool, mcp=None) -> dict:
    """Speichert die Einstellung und stellt, wenn ein Server angemeldet ist, die Sichtbarkeit sofort um.

    Beide Wege (Werkzeug und Dashboard, #1454) landen hier: der Server bekommt die neue Liste und meldet sie jeder
    verbundenen KI-Sitzung (`notifications/tools/list_changed`). Ob ein Programm die Meldung sofort uebernimmt, misst
    die Client-Probe (#1454); bis dahin bleibt der Hinweis auf den Neustart stehen.
    """
    db.set_setting("expertenmodus", bool(an))
    ausgeblendet_ = sorted(WARTUNG | ENTWICKLER)
    gemeldet = None
    ziel = mcp if mcp is not None else _SERVER["mcp"]
    if ziel is not None:
        try:
            gemeldet = sichtbarkeit_umschalten(ziel, bool(an))
        except Exception:  # noqa: BLE001 - die Einstellung ist gespeichert, der Neustart wirkt in jedem Fall
            gemeldet = None
    return {
        "expertenmodus": bool(an),
        "werkzeuge": ausgeblendet_,
        "anzahl": len(ausgeblendet_),
        "gemeldet": gemeldet,
        "wirkung": (
            f"{len(ausgeblendet_)} Wartungs- und Entwicklerwerkzeuge sind "
            + ("jetzt sichtbar." if an else "jetzt ausgeblendet.")
            + " Erscheinen sie in Claude nicht sofort: Claude Desktop neu starten."),
    }


def sichtbarkeit_anwenden(mcp, an: bool) -> None:
    """Blendet Wartungs- und Entwicklerwerkzeuge aus oder ein."""
    if an:
        mcp.enable(tags=set(EXPERTEN_TAGS))
    else:
        mcp.disable(tags=set(EXPERTEN_TAGS))


# ── Aenderungsmeldung an die KI (#1454, H49) ──────────────────────────────────────────────────────────────────────
#
# FastMCP blendet Werkzeuge mit `mcp.enable/disable` global um, meldet das aber keinem Client. Ohne Meldung fragt ein
# Client die Liste erst bei der naechsten Gelegenheit neu ab (oft erst nach einem Neustart). Der Server kuendigt
# `tools.listChanged` an; hier wird die Meldung tatsaechlich verschickt, an JEDE verbundene Sitzung, auch wenn das
# Dashboard (eigener Thread) umschaltet.

import asyncio as _asyncio
import weakref as _weakref

_SERVER: dict = {"mcp": None}
_SITZUNGEN: "_weakref.WeakKeyDictionary" = _weakref.WeakKeyDictionary()


def sitzung_merken(session, loop=None) -> None:
    """Merkt sich eine MCP-Sitzung mit ihrer Ereignisschleife (schwach: eine geschlossene Sitzung faellt heraus)."""
    if session is None:
        return
    try:
        _SITZUNGEN[session] = loop or _asyncio.get_running_loop()
    except (RuntimeError, TypeError):
        pass


def sitzung_bekannt(session) -> bool:
    try:
        return session in _SITZUNGEN
    except TypeError:
        return False


def _sitzungs_middleware():
    from fastmcp.server.middleware import Middleware

    class SitzungMerken(Middleware):
        """Merkt sich bei jeder Nachricht die Sitzung, damit eine Aenderung der Liste gemeldet werden kann."""

        async def on_message(self, context, call_next):
            ctx = getattr(context, "fastmcp_context", None)
            try:
                sitzung_merken(ctx.session if ctx is not None else None)
            except Exception:  # noqa: BLE001 - ausserhalb einer Anfrage gibt es keine Sitzung
                pass
            return await call_next(context)

    return SitzungMerken()


def server_anmelden(mcp) -> None:
    """Meldet den laufenden Server an: Umschalten wirkt dann auf ihn und wird den Sitzungen gemeldet."""
    if getattr(mcp, "_pbp_sitzungen_gemerkt", False) is not True:
        mcp.add_middleware(_sitzungs_middleware())
        mcp._pbp_sitzungen_gemerkt = True
    _SERVER["mcp"] = mcp


def liste_geaendert_melden(warten_s: float = 2.0) -> int:
    """Schickt `notifications/tools/list_changed` an alle bekannten Sitzungen. Gibt die Zahl der zugestellten Meldungen.

    Laeuft der Aufruf in der Schleife einer Sitzung selbst, wird die Meldung dort eingeplant (und gezaehlt, sobald sie
    eingeplant ist); aus einem anderen Thread wird auf die Zustellung gewartet.
    """
    try:
        eigene = _asyncio.get_running_loop()
    except RuntimeError:
        eigene = None
    zugestellt = 0
    for session, loop in list(_SITZUNGEN.items()):
        if loop is None or loop.is_closed():
            continue
        try:
            if loop is eigene:
                loop.create_task(session.send_tool_list_changed())
                zugestellt += 1
                continue
            fut = _asyncio.run_coroutine_threadsafe(session.send_tool_list_changed(), loop)
            fut.result(timeout=warten_s)
            zugestellt += 1
        except Exception:  # noqa: BLE001 - eine geschlossene Verbindung ist kein Fehler des Umschaltens
            continue
    return zugestellt


def sichtbarkeit_umschalten(mcp, an: bool) -> int:
    """Sichtbarkeit umstellen UND melden. Gibt die Zahl der benachrichtigten Sitzungen."""
    sichtbarkeit_anwenden(mcp, an)
    return liste_geaendert_melden()
