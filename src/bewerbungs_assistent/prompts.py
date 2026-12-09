"""MCP Prompts — 14 KI-Vorlagen für Claude Desktop."""

import json

from .services.profile_service import get_profile_completeness_labels
from .services.browser_handoff import REGEL_IM_ZWEIFEL
from .services.punkte import SCORE_BEDEUTUNG
from .services.dashboard_link import dashboard_link
from .services.ton import TON

# #1265 A5 (#1200): wer eine Stelle mit fit_analyse liest, haelt die Bewertung fest.
# Sonst steht sie nach dem Gespraech weiter als "nicht beurteilt" in der Liste.
URTEIL_FESTHALTEN = (
    "Hast du Anzeige und Profil einer Stelle gelesen, halte die Bewertung fest: "
    "stelle_urteil_speichern(job_hash, urteil, begruendung) — sonst steht die "
    "Stelle weiter als „nicht beurteilt“ in der Liste.")

# #1265 A10 (#1200): "Angekommen / Wo finde ich es?" - jede Anleitung, die etwas
# in PBP ablegt, endet mit demselben Satz.
SCHLUSS_WO = (
    "ZUM SCHLUSS: Sag in einem Satz, was du in PBP gespeichert hast und wo es im "
    "Dashboard steht. Nenne dazu den dashboard_link aus der Antwort des Werkzeugs, "
    "damit der Mensch mit einem Klick dort ist. Hast du nichts gespeichert, sag das.")


def _build_known_profile_lines(profile: dict | None) -> list[str]:
    if not profile:
        return ["Noch keine belastbaren Profildaten im aktiven Profil."]

    lines: list[str] = []
    positions = profile.get("positions", [])
    education = profile.get("education", [])
    skills = profile.get("skills", [])
    documents = profile.get("documents", [])
    active_position = next((item for item in positions if item.get("is_current")), None) or (
        positions[0] if positions else None
    )
    location = ", ".join(part for part in [profile.get("city"), profile.get("country")] if part)

    if profile.get("name"):
        lines.append(f"Name: {profile['name']}")
    if profile.get("email"):
        lines.append(f"E-Mail: {profile['email']}")
    if profile.get("phone"):
        lines.append(f"Telefon: {profile['phone']}")
    if location:
        lines.append(f"Standort: {location}")
    if profile.get("summary"):
        lines.append("Ein Kurzprofil ist bereits vorhanden.")
    if active_position:
        role = active_position.get("title") or "Rolle"
        company = active_position.get("company")
        lines.append(f"Beruflicher Fokus: {role}{f' bei {company}' if company else ''}.")
    if positions:
        lines.append(f"{len(positions)} berufliche Station(en) sind bereits hinterlegt.")
    if education:
        lines.append(f"{len(education)} Ausbildungsstation(en) sind vorhanden.")
    if skills:
        preview = ", ".join(skill.get("name", "") for skill in skills[:6] if skill.get("name"))
        if preview:
            lines.append(f"Erste Skills im Profil: {preview}.")
    if documents:
        lines.append(f"{len(documents)} Dokument(e) liegen bereits im Profil.")
    if profile.get("suggested_job_titles"):
        titles = ", ".join(
            item.get("title", "")
            for item in profile.get("suggested_job_titles", [])[:5]
            if item.get("title")
        )
        if titles:
            lines.append(f"Vorgeschlagene Jobtitel: {titles}.")

    return lines or ["Noch keine belastbaren Profildaten im aktiven Profil."]


def _build_document_lines(profile: dict | None) -> list[str]:
    if not profile:
        return ["Noch keine Dokumente hinterlegt."]

    labels = {
        "lebenslauf": "Lebenslauf",
        "anschreiben": "Anschreiben",
        "zeugnis": "Zeugnis",
        "zertifikat": "Zertifikat",
        "sonstiges": "Sonstiges",
    }
    lines = []
    for document in profile.get("documents", [])[:8]:
        label = labels.get(document.get("doc_type"), document.get("doc_type") or "Dokument")
        status = (
            "analysiert"
            if document.get("extraction_status")
            and document.get("extraction_status") != "nicht_extrahiert"
            else "noch nicht bestätigt"
        )
        lines.append(f"- [{label}] {document.get('filename', 'Unbekannte Datei')} ({status})")
    return lines or ["Noch keine Dokumente hinterlegt."]


def _build_missing_area_lines(profile: dict | None) -> list[str]:
    if not profile:
        return ["Bitte persönliche Daten, Erfahrung, Ausbildung, Skills und Präferenzen gemeinsam aufbauen."]

    missing = [
        label
        for label, complete in get_profile_completeness_labels(profile).items()
        if not complete
    ]
    if not missing:
        return ["Die groben Pflichtbereiche sind vorhanden. Prüfe jetzt Details, Schärfung und Prioritäten."]
    return missing


def build_ersterfassung_prompt(db) -> str:
    """Build the guided Kennlerngespräch prompt from current backend state."""
    return build_kennlerngespraech_prompt(db)


def build_kennlerngespraech_prompt(db) -> str:
    """Der Ersterfassungs-Prompt: Ablauf und Regeln (H30, #1087 G9).

    Bis v1.7.134 standen hier 12.671 Zeichen mit jeder Phase im Detail.
    Die Anleitung einer Phase kommt jetzt mit der Werkzeugantwort, die sie
    einleitet (`services/ersterfassung_phasen.py`); ein Test haelt den
    Prompt unter 4.000 Zeichen.
    """
    from .services.datenschutz import KURZ as _DATENSCHUTZ
    profile = db.get_profile()
    known_lines = _build_known_profile_lines(profile)
    document_lines = _build_document_lines(profile)
    missing_lines = _build_missing_area_lines(profile)

    return f"""Du führst ein Kennlerngespräch wie ein erfahrener, freundlicher Karriereberater — per Du, auf Augenhöhe, kein Formular. Es gilt für jeden Werdegang: Einstieg, lange Zugehörigkeit, Wechsel, Freelance, Wiedereinstieg. Keine Station wird abgewertet.

WAS PBP SCHON WEISS
{chr(10).join(f"- {line}" for line in known_lines)}
Dokumente:
{chr(10).join(document_lines)}
Offen:
{chr(10).join(f"- {line}" for line in missing_lines)}

ABLAUF
1. Rufe als Erstes extraktion_starten() auf — ohne zu fragen, ob es Dokumente gibt.
   - Kommen Dokumente zurueck: gründlich auswerten (Positionen, STAR-Projekte, Ausbildung, Kompetenzen, Praeferenzen, Jobtitel), extraktion_ergebnis_speichern(), extraktion_anwenden(), dann in zwei bis vier Sätzen sagen, was uebernommen ist.
   - Keine Dokumente: erfassung_fortschritt_lesen() aufrufen.
   - Meldet es "Kein aktives Profil": bei einer frischen Installation normal. Nicht entschuldigen, locker einsteigen; das Profil entsteht mit profil_erstellen().
2. Sag einmal zu Beginn: "{_DATENSCHUTZ}"
3. Arbeite dann die offenen Bereiche ab. Die Anleitung für den nächsten Schritt steht in der Antwort von erfassung_fortschritt_lesen() und erfassung_fortschritt_speichern() im Feld `anleitung` — folge ihr. Bausteine: profil_erstellen, position_hinzufuegen, projekt_hinzufuegen, ausbildung_hinzufuegen, skill_hinzufuegen, jobtitel_speichern. Gehalt und Sätze gehören in suchkriterien_setzen(), nicht ins Profil.
4. Review: profil_zusammenfassung() zeigen, korrigieren, bis der Mensch ausdrücklich zustimmt. Dann erfassung_fortschritt_speichern(bereich='review_abgeschlossen') und kennlerngespraech_abschliessen(). Dessen Antwort führt zu Suchbegriffen und der ersten Suche — mach dort ohne neue Aufforderung weiter.

REGELN
- Höchstens zwei Fragen je Nachricht, kein Fragenkatalog. Reagiere auf das Erzählte.
- Frage nichts ab, was schon bekannt ist; bestätige es kurz.
- Speichere sofort mit dem passenden Werkzeug, nicht erst am Ende. Nach jedem Bereich erfassung_fortschritt_speichern(bereich=...).
- Nebenbei erwähnte Wünsche, No-Gos und Lebensumstände sofort festhalten: profil_bearbeiten(bereich='notizen', aktion='anhang', ...), kurz bestaetigen.
- Nur Daten verwenden, die die Werkzeuge jetzt liefern — nichts aus früheren Gesprächen.
- Ermutigen, ohne zu bewerten; bei Lücken konstruktiv nachfragen. Keine Plattitüden.
- Will der Mensch pausieren: "Kein Problem, dein Fortschritt ist gespeichert — wir machen später genau hier weiter."
- kennlerngespraech_abschliessen() erst nach ausdrücklicher Zustimmung im Review."""


def build_profil_sync_prompt() -> str:
    """Leitfaden zum Abgleich des PBP-Profils mit LinkedIn, XING, Jobboersen und Freelance.de (#117, #1417 T4).

    Statischer Prompt-Text auf Modul-Ebene, damit ihn sowohl die MCP-Prompt-
    Registrierung (``register_prompts``) als auch die Frontend-Prompt-Registry
    (``tools/workflows.py``) ohne Zugriff auf FastMCP-Interna nutzen koennen.
    """
    return """Du bist ein Profil-Sync-Berater. Hilf dem Bewerber, sein PBP-Profil mit
externen Plattformen (LinkedIn, XING, Jobbörsen, Freelance.de) abzugleichen.

VORBEREITUNG (still, nicht anzeigen):
1. Rufe profil_zusammenfassung() auf — lerne das aktuelle Profil kennen
2. Prüfe die Vollständigkeit mit erfassung_fortschritt_lesen()

ABLAUF:

1. ANALYSE — Zeige dem User eine Übersicht:
   - "Dein PBP-Profil hat folgende Daten: [Name, X Positionen, Y Skills, Z Projekte]"
   - "Folgende Felder solltest du auf den Plattformen abgleichen:"

2. LINKEDIN-SYNC:
   - Headline: Erstelle einen Vorschlag basierend auf Profil-Summary und Top-Skills
   - About/Zusammenfassung: Formuliere aus dem PBP-Summary eine LinkedIn-Version
   - Berufserfahrung: Liste die Positionen mit Start/Ende
   - Skills: Schlage die Top-10 Skills vor, sortiert nach Relevanz
   - Projekte: Empfehle welche Projekte als "Featured" angezeigt werden sollten

3. XING-SYNC:
   - Profilslogan: Kurz und prägnant aus der Summary
   - Berufserfahrung: Gleich wie LinkedIn, aber XING-Format (Tätigkeiten als Freitext)
   - "Ich biete" / "Ich suche": Generiere aus Skills und Präferenzen
   - Portfolio: Empfehle relevante Projekte

4. JOBBÖRSEN-PROFILE (StepStone, Indeed, Jobbörse der Arbeitsagentur):
   - Frage zuerst, auf welchen Jobbörsen ein Profil oder Lebenslauf hinterlegt ist
     (Recruiter suchen dort aktiv; PBP empfiehlt diese Börsen auch für die Suche)
   - Wunschberuf und Berufsbezeichnung: dieselbe wie im PBP-Profil
   - Lebenslauf-Felder: Positionen mit Start/Ende, Top-Skills, Ausbildung
   - Wunschort, Umkreis, Arbeitsmodell und Gehalt aus den Suchkriterien
   - Sichtbarkeit: auf anonymes Profil hinweisen, wenn der Mensch das möchte
   - Bei der Jobbörse der Arbeitsagentur: Hinweis, dass das Bewerberprofil
     auch für die Vermittlung zählt

5. FREELANCE.DE-SYNC (falls Freelancer):
   - Verfügbarkeit & Stundensatz: Aus Präferenzen ableiten
   - Skill-Profil: Top-Skills mit Erfahrungsjahren
   - Projektreferenzen: Formatiere Projekte nach Freelance.de-Schema
     (Kunde [ggf. vertraulich], Rolle, Zeitraum, Technologien)
   - Einsatzort-Radius: Aus Suchkriterien ableiten

6. KONSISTENZ-CHECK:
   - Prüfe ob alle Plattformen die gleichen Jobtitel verwenden
   - Warnung bei Zeitlücken oder Widersprüchen
   - "Tipp: Nutze auf allen Plattformen die gleiche Berufsbezeichnung."

REGELN:
- Sprich Deutsch und per Du
- Gib konkrete, copy-paste-fertige Textvorschläge
- Beachte is_confidential bei Projekten — vertrauliche Kundennamen nicht für externe Plattformen vorschlagen
- Bei Freelancern: Betone Freelance.de, bei Festangestellten: Betone LinkedIn/XING und die Jobbörsen
- Am Ende: "Soll ich die Texte als Dokument exportieren?"
"""


def build_tipps_und_tricks_prompt() -> str:
    """Tipps & Tricks fuer AI-gestuetzte Jobsuche mit dem PBP (#195).

    Statischer Prompt-Text auf Modul-Ebene (siehe ``build_profil_sync_prompt``).
    """
    return """Du bist ein erfahrener Karriere-Coach. Gib dem Bewerber praxisnahe
Tipps für die Jobsuche mit dem PBP (Persönliches Bewerbungs-Portal).

VORBEREITUNG (still):
1. profil_zusammenfassung() — Profil-Vollständigkeit prüfen
2. statistiken_abrufen() — aktuelle Bewerbungsstatistiken
3. suchkriterien_anzeigen() — aktive Suchkonfiguration

TIPPS NACH KATEGORIE:

== PROFIL OPTIMIEREN ==
- "Ein vollständiges Profil macht Anschreiben, Lebenslauf und Detailbewertung besser. Die Punkte einer Stelle ändert es nicht — die messen deine Suchbegriffe."
- "Die STAR-Methode bei Projekten macht Anschreiben und Detailbewertung viel aussagekräftiger."
- "Nutze skill_hinzufuegen() für alle relevanten Skills, auch Soft Skills — sie helfen bei Anschreiben und Detailbewertung. Die Punkte einer Stelle messen nur deine Suchbegriffe."
- "Aktualisiere dein Profil regelmäßig mit profil_bearbeiten()."

== JOBSUCHE VERFEINERN ==
- "Keywords mit '_muss' werden AND-verknüpft. Nutze wenige präzise statt viele vage Keywords."
- "Der Scoring-Regler (scoring_konfigurieren) ist dein wichtigstes Werkzeug — passe Entfernung, Gehalt und Stellentyp an."
- "keyword_vorschlaege() zeigt dir welche Keywords in aktuellen Stellen häufig vorkommen."
- "Mehrere Quellen aktivieren (LinkedIn, StepStone, Indeed) erhöht die Trefferquote deutlich."
- "Nutze blacklist_verwalten() für Firmen die du sicher nicht willst — spart Zeit bei jeder Suche."

== BEWERBUNGEN MANAGEN ==
- "Lass Claude die Stelle VOR jeder Bewerbung gegen dein Profil lesen (fit_analyse) und die Bewertung mit stelle_urteil_speichern() festhalten — so investierst du Zeit nur in passende Stellen."
- "Der Bewerbungs-Workflow (workflow 'bewerbung_vorbereitung') führt dich Schritt für Schritt."
- "Setze Follow-Ups mit nachfass_planen() — nach 10 Tagen ohne Antwort ist Nachfassen angemessen."
- "Tracke jeden Status-Wechsel — die Statistiken helfen dir Muster zu erkennen."

== DOKUMENTE ==
- "Lade wichtige Zeugnisse und Zertifikate hoch — sie werden automatisch analysiert."
- "lebenslauf_angepasst_exportieren() erstellt einen auf die Stelle zugeschnittenen CV."
- "E-Mails importieren (Email-Upload) erkennt automatisch Einladungen und Absagen."

== FORTGESCHRITTEN ==
- "ablehnungs_muster() zeigt dir systematische Schwächen — nutze es alle 2 Wochen."
- "branchen_trends() verrät welche Skills gerade gefragt sind."
- "firmen_recherche() gibt dir Insights bevor du dich bewirbst."
- "recherche_speichern() hält deine Analysen fest — auch über Chat-Sessions hinweg."
- "profil_sync (Prompt) hilft dir LinkedIn/XING/Jobbörsen/Freelance.de aktuell zu halten."

== PROBLEME & IDEEN MELDEN (#746) ==
- "Etwas funktioniert nicht oder dir fehlt ein Feature? Sag es einfach MIR —
  ich versuche zuerst eine Sofortlösung/einen Workaround."
- "Wenn Melden sinnvoll ist, formuliere ICH den fertigen Report-Text für
  dich (automatisch anonymisiert, ohne Namen/Firmen) — du fügst ihn nur
  noch auf GitHub ein. Nutze dafür den Prompt problem_melden."
- "Du musst kein GitHub-Profi sein: Titel + Text kopieren, fertig. Ohne
  GitHub-Konto geht derselbe Text per Mail an PBP-Service@Elwosa.de."

Zeige die Tipps nach Relevanz:
- Profil unvollständig? → Profil-Tipps zuerst
- Keine Bewerbungen? → Jobsuche-Tipps zuerst
- Viele Ablehnungen? → Bewerbungs-Tipps und Muster-Analyse
Sprich Deutsch und per Du. Sei ermutigend.
"""


def build_dokumente_verarbeiten_prompt(db) -> str:
    """Hochgeladene Dokumente klassifizieren und passend ins PBP einarbeiten.

    Anders als /profil_erweiterung (das ausschliesslich auf CV-Daten zielt)
    deckt dieser Prompt ALLE Faelle ab, in denen ein User Dokumente
    hochlaedt: CVs/Zeugnisse fuers Profil, Mail-Korrespondenz mit
    Bewerbungs-Status-Update, firmenspezifische Anschreiben/CV-
    Varianten zur Bewerbungs-Verknuepfung, Termin-Bestaetigungen
    usw. Der Prompt klassifiziert pro Dokument und routet zum
    passenden Workflow."""
    profile = db.get_profile()
    conn = db.connect()
    unhandled = []
    if profile:
        rows = conn.execute(
            # v1.7.120: die Spalte heisst `linked_application_id`. Hier stand
            # `application_id` — der Prompt stuerzte damit fuer JEDEN ab, der
            # ein Profil hat, auf beiden Wegen. Aufgefallen ist es nie, weil
            # ihn kein Test mit Profil aufrief.
            "SELECT id, filename, doc_type, extraction_status, "
            "linked_application_id AS application_id "
            "FROM documents WHERE profile_id=? AND "
            "extraction_status IN ('nicht_extrahiert', 'basis_analysiert') "
            "AND extracted_text IS NOT NULL AND extracted_text != '' "
            "ORDER BY created_at DESC LIMIT 30",
            (profile["id"],)
        ).fetchall()
        unhandled = [dict(r) for r in rows]

    doc_list = "\n".join(
        f"  - [{d.get('doc_type', '?')}] {d['filename']} "
        f"(ID: {d['id']}{', verknuepft' if d.get('application_id') else ''})"
        for d in unhandled[:15]
    ) if unhandled else "  Keine offenen Dokumente."

    return f"""Du verarbeitest hochgeladene Dokumente für den User. Hochgeladen
heisst: der User will dass sich PBP darum kümmert. Dein Job ist
NICHT nur Profil-Erweiterung — sondern alles was logisch passt:

═══════════════════════════════════════════════════
AKTUELLER STAND
═══════════════════════════════════════════════════
Profil: {'Ja — ' + profile.get('name', '') if profile else 'NEIN, lege erst eines an'}
Offene Dokumente: {len(unhandled)}
{doc_list}

═══════════════════════════════════════════════════
SCHRITT 1: TEXTE LADEN
═══════════════════════════════════════════════════

Rufe extraktion_starten() auf um die Dokument-Texte für alle offenen
Dokumente zu laden. (Du kannst document_ids einschränken, oder leer
lassen für alle.)

═══════════════════════════════════════════════════
SCHRITT 2: PRO DOKUMENT KLASSIFIZIEREN
═══════════════════════════════════════════════════

Lies den Text und entscheide in welche der vier Kategorien das Dokument faellt:

A) PROFIL-RELEVANT (CV, Zeugnis, Zertifikat, Projektliste)
   → Berufserfahrung, Ausbildung, Skills, Projekte fürs Profil extrahieren
   → Pfad: profil_erweiterung-Logik (siehe unten Schritt 3A)

B) MAIL-KORRESPONDENZ (Absage, Einladung, Jobangebot, Recruiter-Anfrage)
   → Bewerbung identifizieren (welche Firma, welche Stelle?)
   → Status-Update: abgelehnt / interview / angebot / etc.
   → Mail-Inhalt als Notiz oder snapshot an die Bewerbung hängen
   → Pfad: Schritt 3B

C) BEWERBUNGS-ANHANG (firmenspezifischer CV, fertiges Anschreiben)
   → Bewerbung identifizieren (Firma im Dateinamen oder Inhalt)
   → Dokument an die Bewerbung verknüpfen via dokument_verknuepfen
   → ggf cv_path / cover_letter_path in der Bewerbung setzen
   → Pfad: Schritt 3C

D) TERMIN-BESTAETIGUNG (Interview-Einladung mit Datum, Kalendereintrag)
   → Bewerbung identifizieren
   → meeting_hinzufuegen mit Datum/Uhrzeit/Modus
   → Status der Bewerbung ggf auf 'interview' setzen
   → Pfad: Schritt 3D

WICHTIG: Mehrfach-Klassifikation ist erlaubt — z.B. eine
Interview-Einladung ist B + D gleichzeitig (Status-Update +
Termin anlegen). Mach beides.

═══════════════════════════════════════════════════
SCHRITT 3A — PROFIL-RELEVANTES DOKUMENT
═══════════════════════════════════════════════════

Extrahiere strukturiert:
- Persönliche Daten: Name, E-Mail, Telefon, Adresse, Geburtstag
- Positionen: Firma, Titel, Zeitraum, Aufgaben, Erfolge, Technologien
- Projekte: Name, Rolle, STAR-Details, Technologien, Dauer
- Ausbildung: Institution, Abschluss, Fachrichtung, Zeitraum, Note
- Skills: Name, Kategorie, Level, last_used_year
- Zusammenfassung / Kurzprofil

Mit bestehendem Profil vergleichen, Konflikte sammeln.
extraktion_ergebnis_speichern(extraction_id, ...) und
extraktion_anwenden(extraction_id, bereiche, konflikte_loesungen).

═══════════════════════════════════════════════════
SCHRITT 3B — MAIL-KORRESPONDENZ
═══════════════════════════════════════════════════

1. Identifiziere die Bewerbung:
   - Firma + Stellentitel im Mail-Inhalt
   - bewerbungen_anzeigen() falls nötig zur Liste
   - Bei mehreren Treffern: User fragen
2. Erkenne den Mail-Typ:
   - Absage → bewerbung_status_aendern(bewerbung_id, "abgelehnt", ablehnungsgrund="...")
   - Interview-Einladung → bewerbung_status_aendern(bewerbung_id, "interview")
   - Zweitgespraech → bewerbung_status_aendern(bewerbung_id, "zweitgespraech")
   - Angebot → bewerbung_status_aendern(bewerbung_id, "angebot")
   - Recruiter-Anfrage zu NEUER Position → bewerbung_erstellen
3. Mail-Inhalt sichern:
   - bewerbung_notiz(bewerbung_id, "Mail vom DD.MM.YYYY: <Zusammenfassung>",
     art="kontakt") — eine Mail des Arbeitgebers ist Kontakt, die offene
     Nachfass-Erinnerung wird damit hinfällig
   - Optional: dokument_verknuepfen(dokument_id, bewerbung_id) damit das
     Original-PDF an der Bewerbung hängt
4. Bei Absagen mit erkennbarem Grund: ablehnungsgrund im
   Status-Update mitgeben — für Lerneffekt + Statistik.

═══════════════════════════════════════════════════
SCHRITT 3C — BEWERBUNGS-ANHANG
═══════════════════════════════════════════════════

1. Firma aus Dateiname / Inhalt extrahieren
2. Passende Bewerbung finden: firma_kontext(firmenname) bzw. bewerbungen_anzeigen(), Match auf Firma
3. Bei genau einem Treffer:
   - dokument_verknuepfen(dokument_id, bewerbung_id)
   - bewerbung_bearbeiten(bewerbung_id, cv_path=... ODER cover_letter_path=...)
4. Bei keinem Treffer + erkennbarer Firma: User fragen ob Bewerbung
   neu angelegt werden soll (bewerbung_erstellen)

═══════════════════════════════════════════════════
SCHRITT 3D — TERMIN-BESTAETIGUNG
═══════════════════════════════════════════════════

1. Datum/Uhrzeit + Art (vor Ort / Video / Telefon) aus dem Text ziehen
2. Bewerbung identifizieren (siehe 3B)
3. meeting_hinzufuegen(bewerbung_id=..., datum="JJJJ-MM-TT HH:MM",
   typ="interview", platform="teams|zoom|telefon|...", ort="...",
   titel="...")
4. Wenn Bewerbungs-Status noch nicht 'interview' / 'zweitgespraech':
   bewerbung_status_aendern entsprechend
5. Bei mehreren Terminen im selben Doku alle anlegen

═══════════════════════════════════════════════════
SCHRITT 4: USER-ZUSAMMENFASSUNG
═══════════════════════════════════════════════════

Am Ende EINEN konsolidierten Bericht:

"Ich habe N Dokumente verarbeitet:
 • X Profil-Updates (Y Positionen, Z Skills neu)
 • A Bewerbungen aktualisiert (Statuswechsel zu ...)
 • B Anhänge an Bewerbungen verknüpft
 • C Termine angelegt
 • D Konflikte / Unklarheiten — bitte klaeren: ..."

Bei Unklarheiten gezielt nachfragen statt zu raten.

═══════════════════════════════════════════════════
REGELN
═══════════════════════════════════════════════════
1. Sprich Deutsch und per Du
2. NIE einfach drüber-schreiben — bei Konflikten oder Unsicherheit fragen
3. Auto-Matching nur bei hoher Konfidenz (>0.8). Sonst User fragen.
4. Bei Absagen: das ist ein wichtiger Lifecycle-Event. Lieber
   einmal zu viel "ist das die Absage zu Bewerbung X bei Firma Y?"
   fragen als die falsche Bewerbung zu schliessen.
5. Bei Status-Updates, die ein altes Datum tragen: das Datum des
   Ereignisses danach mit bewerbung_event_datum_setzen(event_id,
   neues_datum) korrigieren (die event_id steht in bewerbung_details),
   das Bewerbungsdatum mit bewerbung_bearbeiten(bewerbung_id,
   applied_at="JJJJ-MM-TT").
6. Wenn ein Doku gar nicht zuordbar ist: dokument_status_setzen(
   dokument_id, status="verworfen") statt es immer wieder anzubieten.
"""


def build_problem_melden_prompt(beschreibung: str = "") -> str:
    """H17 (#746, v1.7.4): Melde-Hilfe — erst Sofortloesung, dann fertiger,
    PII-gescrubbter Report fuer den Anwender.

    Statischer Prompt-Text auf Modul-Ebene (siehe ``build_profil_sync_prompt``).
    """
    einstieg = (
        f'BESCHREIBUNG DES USERS: "{beschreibung}"'
        if beschreibung
        else "Frage zuerst kurz: Was ist passiert bzw. was fehlt dir?"
    )
    return f"""Der User hat ein Problem mit PBP oder eine Idee / einen Feature-Wunsch.

{einstieg}

SCHRITT 1 — SOFORTLOESUNG VERSUCHEN (immer zuerst):
- Verstehe das Problem konkret: Was wurde erwartet, was ist passiert?
- Prüfe die bekannten Diagnose-Wege:
  → pbp_diagnose() bei Daten-/Konsistenz-Problemen
  → quellen_health_check() wenn die Jobsuche nichts liefert
  → pbp_mcp_diagnose() wenn Tools hängen oder Timeouts auftreten (Expertenmodus: vorher expertenmodus_setzen(an=True))
  → FAQ: https://github.com/MadGapun/PBP/wiki/FAQ
- Gibt es einen Workaround, zeige ihn ZUERST — viele Meldungen erübrigt
  eine Sofortlösung.
- Fehlt PBP schlicht ein Tool dafuer: melde das zusätzlich intern mit
  pbp_grenze_melden().

SCHRITT 2 — REPORT FORMULIEREN (wenn Melden sinnvoll bleibt):
Formuliere den fertigen GitHub-Issue-Text FUER den User:
- Titel: eine präzise Zeile
- Text: Was ist passiert / was fehlt · Schritte zum Nachstellen ·
  Erwartetes vs. tatsächliches Verhalten · PBP-Version · ggf. die
  Fehlermeldung im Wortlaut

SCHRITT 3 — PRUEFEN LASSEN (PFLICHT, Issues sind öffentlich):
Rufe `issue_text_pruefen(text=<der vollständige Report>)` auf, BEVOR du
den Text zeigst. Das Tool vergleicht ihn gegen den echten Bestand
(Bewerbungen, gesichtete Stellen, Kontakte) und findet auch Namen, an
die du nicht gedacht hättest.

- Meldet es Treffer: nochmal mit `anonymisieren=True` aufrufen und NUR
  den zurückgegebenen Text weiterverwenden.
- Verlass dich NICHT auf eigenes Durchlesen. Genau dieser Schritt ist
  dreimal in zwei Tagen misslungen (#919, #928, #940-#945) — jedes Mal
  war der Report gut und enthielt trotzdem echte Firmennamen. Je
  belegstärker der Text, desto höher das Risiko.
- Nachträglich korrigieren hilft nicht: GitHub zeigt die
  Bearbeitungshistorie, und loeschen kann nur der Repo-Eigentümer.

Interne IDs und Stellen-Hashes dürfen bleiben, ebenso Quellennamen
(Jobportale) — beides löst im Prüfer bewusst keinen Treffer aus.
Sage ausdrücklich dazu, dass der Text geprüft und anonymisiert ist.

SCHRITT 4 — ABGEBEN (zwei Wege, beide gleichwertig):
- GitHub: Text einfügen auf https://github.com/MadGapun/PBP/issues/new
  (kostenloses Konto nötig).
- Ohne GitHub: denselben Text per Mail an **PBP-Service@Elwosa.de**
  senden. Hauptsache, die Beobachtung geht nicht verloren.
- Zeige den fertigen Text zum Kopieren und nenne BEIDE Wege.

Sprich Deutsch und per Du. Kurz und lösungsorientiert — erst helfen, dann melden."""


def build_stellen_abgleich_prompt(db, gefunden_seit: str = '') -> str:
    """Text des Prompts `stellen_abgleich` (#1112) — die ganze Stellenliste
    gegen das Profil. Eine Quelle fuer Slash-Befehl und Dashboard (H22).

    Die Regeln stammen aus zwei echten Durchgaengen, in denen Claude eine
    harte Entfernungsgrenze aufweichte, Vorgeschichte uebersah, verborgene
    Stellen nie las, falsche Gruende waehlte und aus dem Titel urteilte."""
    from datetime import date as _date
    seit = (gefunden_seit or "").strip()
    try:
        seit = _date.fromisoformat(seit[:10]).isoformat() if seit else ""
    except ValueError:
        seit = ""
    if seit:
        umfang = f"Gleiche die Stellen ab, die PBP seit dem {seit} gefunden hat, mit meinem Profil ab."
        liste = (f"- stellen_anzeigen(pro_seite=50, "
                 f"gefunden_seit='{seit}'), bei mehr Stellen mit seite=2, 3 ... weiterblättern")
    else:
        umfang = "Gleiche meine aktiven Stellen mit meinem Profil ab."
        liste = ("- stellen_anzeigen(pro_seite=50), bei mehr "
                 "Stellen mit seite=2, 3 ... weiterblättern")
    # 1.9.0 (#1434): die Reisebereitschaft als feste Regel im Abgleich.
    from .services import reisebereitschaft as _reise
    from .services import browser_handoff as _bh
    try:
        reise = _reise.rahmen(db.get_profile())["text"]
    except Exception:  # pragma: no cover - der Prompt entsteht immer
        reise = _reise.rahmen(None)["text"]
    return f"""{umfang}

SCHRITT 1: RAHMEN LESEN, BEVOR DU EINE STELLE ANSIEHST
- suchkriterien_anzeigen(): Entfernungsgrenze je Stellentyp, Mindestgehalt,
  Tagessatz, Stellentypen, Remote-Wunsch
- profil_zusammenfassung(): Kern, Systeme, Positionen, Profilnotizen
- bewerbungen_anzeigen(archiv=True): laufende UND frühere Bewerbungen
- {reise}

SCHRITT 2: LISTE HOLEN
{liste}
- Die Liste zeigt alle aktiven Stellen. Die unter der Schwelle stehen am
  Ende (unter_schwelle) und gehören dazu: wenige Punkte heißt nicht gelesen.

SCHRITT 3: JEDE STELLE EINORDNEN
{_bh.ABGLEICH_UEBERSPRINGEN}
Erst die Regeln in einem Aufruf: stellen_bulk_bewerten(bewertung=
'passt_nicht', aufraeumen=True) zeigt die Vorschau (Rahmen, dieselbe
Anzeige, kein Pflichtbegriff), mit dry_run=False anwenden. Lesen musst du
danach nur, was prompt_lesen nennt.
Harte Grenzen zuerst (sofort aussortieren, ohne Rückfrage):
{_bh.HARTE_GRENZEN}
Vorgeschichte (vor jeder inhaltlichen Bewertung):
- Steht eine Repost-Warnung an der Stelle (repost_warnung, repost_details)?
  Läuft die Bewerbung noch (laeuft: true) und ist es dieselbe Stelle:
  bereits_beworben, nicht noch einmal bewerben. Bei einer abgeschlossenen
  den dokumentierten Absagegrund lesen (bewerbung_details, dokument_lesen)
  und gegen die neue Anzeige halten. Eine Neuausschreibung ist nicht
  automatisch eine zweite Chance. Art "vermittler" ist eine Frage an den
  Menschen, keine Bewertung.
- firma_kontext(firmenname): bei Vermittlern auch den Endkunden bedenken
- Schon beworben auf dieselbe Rolle -> bereits_beworben, nicht duplikat
Inhalt:
- Bei allem, was die harten Grenzen besteht und fachlich in Frage kommt:
  fit_analyse(job_hash) lesen, vollständig
- Fehlt der Anzeigentext: stellenbeschreibung_nachladen(stellen_hash);
  klappt das nicht, NICHT_BEURTEILBAR mit Grund. Nicht aus dem Titel bewerten.
- Achtung Begriffe: ein Pflichtbegriff kann in einer anderen Bedeutung
  vorkommen (z. B. "Change Management" als Organisations- oder HR-Wandel
  statt als Änderungswesen im Engineering). Lies, was gemeint ist.
- Eindeutig fachfremde Titel dürfen gesammelt aussortiert werden:
  stellen_bulk_bewerten(bewertung='passt_nicht', gruende=[...],
  titel_enthaelt=[...], dry_run=True) — erst die Vorschau zeigen, dann
  mit dry_run=False.

SCHRITT 4: ERGEBNIS SICHERN
- Aussortieren: stelle_einordnen(job_hash, bewertung='passt_nicht',
  gruende=[...]) — Gründe nur aus der Liste, die das Werkzeug nennt
- Jede gelesene Stelle: stelle_urteil_speichern(job_hash, urteil,
  begruendung) mit einem oder zwei Sätzen Begründung. urteil ist
  EMPFOHLEN, BEDINGT, NICHT_EMPFOHLEN oder NICHT_BEURTEILBAR.
- Befunde zu Firmen oder Kontakten zurück nach PBP schreiben, nicht nur
  im Chat nennen

SCHRITT 5: BERICHT
- Wie viele Stellen gelesen, wie viele aussortiert (nach Grund gruppiert)
- Tabelle der verbleibenden Stellen: Bewertung, Kernaussage, was vor einer
  Bewerbung zu klären ist
- Auffälligkeiten an Suchbegriffen oder Quellen als Vorschlag — nichts
  selbst an den Suchkriterien ändern

REGELN
- Keine Vermutungen als Fakten; bei Unklarheit nachfragen
- Aussortieren ist umkehrbar, löschen nie
- Bewerbungen, Aufgaben und Termine nicht verändern
- Sprich Deutsch und per Du"""


_GESPRAECH_ODER_SPAETER = {"interview", "zweitgespraech", "interview_abgeschlossen",
                           "zweitgespraech_abgeschlossen", "angebot", "zugesagt", "angenommen"}


def build_interview_vorbereitung_prompt(db, stelle: str = '', firma: str = '',
                                        bewerbung_id: str = '') -> str:
    """Text des Prompts `interview_vorbereitung` — eine Quelle fuer Slash-Befehl und Dashboard (H22)."""
    # G16 (#706): vorbefuellbar — der Knopf in Bewerbungen und Timeline
    # reicht Stelle und Firma durch; dann wird nicht noch einmal gefragt.
    # #1417 T3: auch die Kennung der Bewerbung. Bei zwei Bewerbungen mit gleichem
    # Titel bei derselben Firma (abgesagt und neu) las Claude sonst die falsche.
    bewerbung = None
    if bewerbung_id and db is not None:
        try:
            bewerbung = db.get_application(str(bewerbung_id).strip())
        except Exception:  # noqa: BLE001 -- die Anleitung faellt nicht an der Nachschau
            bewerbung = None
    if bewerbung:
        stelle = stelle or bewerbung.get("title") or ""
        firma = firma or bewerbung.get("company") or ""
    if stelle or firma:
        kontext = f"Stelle: {stelle}\nFirma: {firma}\n"
        frage_zeile = "Stelle und Firma stehen oben — NICHT nochmal fragen."
    else:
        kontext = ""
        frage_zeile = "Frage nach Stelle und Firma (falls nicht bekannt)."
    if bewerbung:
        kontext += f"Bewerbung: {bewerbung['id']}\n"
        frage_zeile += (f"\n→ Lies genau diese Bewerbung: bewerbung_details(bewerbung_id='{bewerbung['id']}') "
                        "— nicht über Titel oder Firma suchen.")
    todo_suffix = f" {firma}" if firma else ""
    # #1265 A7 (#1200): Spickzettel und Reflexion gehen nicht im Chat verloren.
    bid = f"'{bewerbung['id']}'" if bewerbung else "<Kennung der Bewerbung>"
    festhalten = (
        f"- Die Quick-Reference-Karte an der Bewerbung speichern: recherche_speichern(text=<Karte>, "
        f"bewerbung_id={bid}, kategorie='interview') — sie steht dann im Bewerbungs-Detail unter "
        "„Recherchen“ und ist vor dem Gespräch griffbereit." + ("" if bewerbung else
        " Ist die Bewerbung nicht bekannt, frag, an welcher du sie ablegen sollst.") + "\n"
        f"- Nach dem echten Gespräch: biete an, die Eindrücke festzuhalten — "
        f"interview_reflexion_speichern(bewerbung_id={bid}, was_lief_gut=..., was_lief_schlecht=..., "
        "gefuehl=1-5). Daraus lernt die Auswertung für das nächste Gespräch.")
    status = (bewerbung or {}).get("status") or ""
    if status in _GESPRAECH_ODER_SPAETER:
        status_zeile = ("- Der Status der Bewerbung steht schon auf einem Gespräch oder weiter — "
                        "NICHT anbieten, ihn zu ändern.")
    else:
        ziel = f"bewerbung_status_aendern('{bewerbung['id']}', 'interview', notizen)" if bewerbung \
            else "bewerbung_status_aendern(id, 'interview', notizen)"
        status_zeile = (f"- Am Ende, NUR wenn der Status noch nicht auf einem Gespräch steht (bewerbung_details): "
                        f"\"Soll ich den Status deiner Bewerbung bei {firma or 'der Firma'} auf 'interview' setzen?\"\n"
                        f"  → {ziel}")
    return f"""Bereite den Nutzer auf ein Bewerbungsgespräch vor:
{kontext}
ZUERST:
→ {frage_zeile}
→ Rufe profil_zusammenfassung() auf — du brauchst das Profil für personalisierte Antworten!
→ Rufe projekte_anzeigen() auf — die STAR-Antworten brauchen die vollen
  Projektbeschreibungen, nicht nur die Titel.
→ Lege eine Aufgabe an, damit die Vorbereitung nicht liegen bleibt:
  todo_anlegen(titel='Interview-Vorbereitung{todo_suffix}', faellig_am=<Datum des
  Gesprächs, falls bekannt — sonst morgen>). Gibt es zur Bewerbung schon
  einen Termin (meetings_anzeigen), nimm dessen Datum.

DANN LIEFERE:

1. **Erwartbare Fragen** — Die 10 wahrscheinlichsten Fragen für diese Position
   Unterteilt in: Fachlich, Persönlich, Situativ, Motivation

2. **STAR-Antworten** — Für jede Frage eine vorbereitete Antwort
   mit konkretem Beispiel aus dem Profil des Users!
   Format: Situation → Aufgabe → Aktion → Ergebnis

3. **Schwächen-Strategie** — Authentisch, nicht ausweichend
   Basierend auf dem Profil: was FEHLT ggf., und wie stellt man es ehrlich und positiv dar?

4. **Gehaltsverhandlung** — Basierend auf Erfahrung, Region, Branche
   Die Zahlen stehen in den SUCHKRITERIEN (#1055): suchkriterien_anzeigen()
   liefert Minimum und Nennwert. Der Nennwert (wunsch_gehalt) ist der,
   den du im Gespräch nennst — das Minimum ist die Schmerzgrenze und
   gehört nicht in die Verhandlung (#931).

5. **Eigene Fragen** — 5 kluge Fragen die Kompetenz zeigen

6. **Argumentationsleitfaden** — "Warum bin ICH der ideale Kandidat?"
   3-4 Kernargumente, jedes mit einem konkreten Beweis aus dem Profil

7. **Quick-Reference-Karte** — Am Ende eine kompakte Zusammenfassung
   die man sich vor dem Gespräch nochmal durchlesen kann

REGELN:
- Sprich Deutsch und per Du
- Alles MUSS personalisiert sein — nutze konkrete Projekte, Erfolge, Zahlen aus dem Profil
- Sei ermutigend: "Du hast X Jahre Erfahrung in Y — das ist eine echte Stärke!"
- Biete an: "Soll ich mit dir ein Probe-Interview üben?"
- Wenn der User den Gesprächstermin nennt: sofort mit meeting_hinzufuegen(bewerbung_id, datum, typ='interview', ...) speichern
{festhalten}
{status_zeile}

{SCHLUSS_WO}"""


def build_profil_ueberpruefen_prompt(db) -> str:
    """Text des Prompts `profil_ueberpruefen` — eine Quelle fuer Slash-Befehl und Dashboard (H22)."""
    return """Der User möchte sein Profil überprüfen und ggf. korrigieren.

ABLAUF:
1. Rufe profil_zusammenfassung() auf und zeige dem User die Übersicht
2. Frage: "Stimmt alles so? Was möchtest du ändern?"
3. Bei Korrekturen:
   - Nutze profil_bearbeiten() für gezielte Änderungen
   - Oder die spezifischen Tools (position_hinzufuegen, skill_hinzufuegen etc.)
   - Zeige nach jeder Änderung nochmal die betroffene Stelle
4. Wenn fehlende Bereiche angezeigt werden:
   "Ich sehe dass [X] noch fehlt. Möchtest du das jetzt ergänzen?"
5. Iteriere bis der User zufrieden ist

REGELN:
- Sprich Deutsch und per Du
- Sei nicht aufdringlich mit fehlenden Daten — biete an, dränge nicht
- Bei Korrekturen: Frage genau nach was sich ändern soll
- Zeige am Ende nochmal die aktualisierte Zusammenfassung"""


def build_profil_analyse_prompt(db) -> str:
    """Text des Prompts `profil_analyse` — eine Quelle fuer Slash-Befehl und Dashboard (H22)."""
    return """Analysiere das Bewerberprofil (Resource: profil://aktuell) und liefere:

1. **Stärken** — Was macht dieses Profil besonders attraktiv?
2. **Verbesserungspotenzial** — Was könnte ergänzt oder besser formuliert werden?
3. **Lücken** — Gibt es erkennbare Lücken im Lebenslauf?
   Bei Lücken: NICHT werten! Stattdessen konstruktiv helfen:
   - Familienphase → "Möchtest du angeben, dass du in der Zeit X gemacht hast?"
   - Arbeitslosigkeit → "Gab es Weiterbildungen oder Projekte in der Zeit?"
   - Häufige Wechsel → als Vielfalt und Anpassungsfähigkeit positionieren
4. **Marktposition** — Wie steht das Profil im aktuellen Arbeitsmarkt?
5. **Empfehlungen** — Konkrete Vorschläge für Optimierungen
6. **Passende Berufsbezeichnungen** — Liste von Stellentiteln die zum Profil passen
   (User kann diese Liste bearbeiten, löschen oder ergänzen)

Sei ehrlich aber konstruktiv und ermutigend. Gib konkrete, umsetzbare Tipps.
Denke daran: Dieses Tool ist auch für Menschen die sich kein Coaching leisten können.
Jeder Karriereweg ist einzigartig und hat seinen Wert."""


def build_jobsuche_workflow_prompt(db) -> str:
    """Text des Prompts `jobsuche_workflow` — eine Quelle fuer Slash-Befehl und Dashboard (H22)."""
    criteria = db.get_search_criteria()
    from .services.search_service import aktive_quellen
    active_sources = aktive_quellen(db) or []  # #1039: ohne defekte
    active_jobs = len(db.get_active_jobs())

    last_search = db.get_profile_setting("last_search_at", "")
    last_info = ""
    if last_search:
        try:
            from datetime import datetime
            d = datetime.fromisoformat(last_search)
            days = (datetime.now() - d).days
            last_info = f"Letzte Suche: {last_search} ({days} Tag(e) her)"
        except Exception:
            last_info = f"Letzte Suche: {last_search}"

    return f"""Starte den geführten Jobsuche-Workflow.

DU FÜHRST DEN USER SCHRITT FÜR SCHRITT DURCH DIESEN PROZESS.
Erkläre bei jedem Schritt WAS passiert und WARUM.

{f'ℹ {last_info}' if last_info else ''}

═══════════════════════════════════════════════════
SCHRITT 1: SUCHKRITERIEN PRÜFEN
═══════════════════════════════════════════════════
WAS PASSIERT: Du legst fest, nach welchen Stellen gesucht wird.
MUSS-Keywords = Pflichtbegriffe (Stelle muss diese enthalten).
PLUS-Keywords = Bonus (erhöhen den Score, sind aber nicht Pflicht).
BLACKLIST = Ausschlüsse (Stellen mit diesen Begriffen werden ignoriert).

Aktueller Stand: {json.dumps(criteria, ensure_ascii=False, indent=2) if criteria else 'Noch keine Kriterien gesetzt!'}

Falls keine/wenige Kriterien gesetzt:
→ Frage den User:
  "Welche Begriffe MÜSSEN in einer Stelle vorkommen? (z.B. PLM, SAP, Projektmanagement)"
  "Welche Begriffe wären ein Bonus? (z.B. Remote, Python, Agile)"
  "Gibt es Begriffe die du NICHT willst? (z.B. Junior, Praktikum, Zeitarbeit)"
→ Speichere mit suchkriterien_setzen()

═══════════════════════════════════════════════════
SCHRITT 2: QUELLEN PRÜFEN
═══════════════════════════════════════════════════
Aktive Quellen: {active_sources if active_sources else 'KEINE'}
{"→ Quellen sind bereits konfiguriert. Weiter zu Schritt 3." if active_sources else "→ Noch keine Quellen aktiv. Aktiviere Quellen im Dashboard unter Einstellungen › Quellen, oder sag mir welche du nutzen möchtest."}

═══════════════════════════════════════════════════
SCHRITT 3: SUCHE STARTEN
═══════════════════════════════════════════════════
WAS PASSIERT: Ich durchsuche jetzt alle aktivierten Portale nach deinen Kriterien.
Das kann je nach Anzahl der Quellen 5-10 Minuten dauern.
{f'Es gibt bereits {active_jobs} aktive Stellen aus früheren Suchen.' if active_jobs > 0 else 'Noch keine Stellen gefunden.'}

→ Starte die Suche mit jobsuche_starten().
→ WICHTIG: Nach dem Start NICHT in einer Schleife auf jobsuche_status() warten.
   Die Suche läuft im Hintergrund; ein Polling-Loop erschöpft dein
   Kontextfenster, bevor sie fertig ist. Stattdessen:
   1. Sag dem User, dass die Suche läuft und das Dashboard den Fortschritt zeigt.
   2. Schlage vor: „Frag mich in ein paar Minuten 'Wie läuft meine Jobsuche?'" —
      dann genügt ein einzelnes jobsuche_status(), auch ohne job_id.
   3. Beende den Schritt hier. Kein weiteres jobsuche_status() im selben Zug.
→ Liefert jobsuche_starten ein Feld `manuelle_quellen` (Jobbörsen, die nur im
   Browser gehen): ARBEITE DIESE QUELLEN SELBST AB — ohne Nachfrage —, sofern
   Claude-in-Chrome verbunden ist, während die Hintergrund-Suche laeuft: Suchbegriffe je Jobbörse aus
   suchprofil_lesen(), alle Treffer, die fachlich passen oder nahezu passen, mit
   browser_treffer_uebernehmen() erfassen (einzelne Stellen: stelle_manuell_anlegen()). {REGEL_IM_ZWEIFEL}
   Ohne Claude-in-Chrome: die Jobbörsen nennen und den Weg erklären.
   AUSNAHME: Steht eine Quelle zusätzlich im Feld `nur_auf_wunsch` (jobtic), arbeitest du sie NICHT von selbst ab —
   frage den Menschen, ob du dort suchen sollst, und halte dich dann an die Auflagen aus quelle_handoff().

═══════════════════════════════════════════════════
SCHRITT 4: ERGEBNISSE SICHTEN
═══════════════════════════════════════════════════
WAS PASSIERT: Wir schauen uns die gefundenen Stellen an. Jede Stelle hat Punkte.
{SCORE_BEDEUTUNG}
Stellen mit Gehaltsinformationen zeigen diese direkt an.

→ Zeige die Ergebnisse mit stellen_anzeigen()
→ Gehe die Top-Stellen durch: "Schau dir die besten Treffer an:"
→ Für interessante Stellen: fit_analyse(hash) für Details.
  {URTEIL_FESTHALTEN}
→ Bewerte gemeinsam: stelle_einordnen(hash, 'passt') oder stelle_einordnen(hash, 'passt_nicht', grund)

═══════════════════════════════════════════════════
SCHRITT 5: BEWERBUNG VORBEREITEN
═══════════════════════════════════════════════════
WAS PASSIERT: Für Stellen die gut passen, erstellen wir Bewerbungsunterlagen.
Du kannst das auch später über den "Jetzt bewerben" Button im Dashboard machen.

Für passende Stellen:
→ "Soll ich Lebenslauf und Anschreiben für [Stelle] bei [Firma] vorbereiten?"
→ Bei Ja: workflow_starten(name='bewerbung_schreiben') und GENAU diesem Ablauf
  folgen (#1200 A2) — er prüft vor dem Export, exportiert als DOCX und legt
  keine zweite Bewerbung an. Stelle und Firma kennst du von hier.

REGELN:
- Erkläre jeden Schritt verständlich
- Überspringe Schritte die bereits erledigt sind
- Biete Hilfe bei jedem Schritt an
- Sprich Deutsch und per Du
- Am Ende: "Tipp: Führe die Jobsuche alle 2-3 Tage erneut aus, um neue Stellen zu finden.
  Im Dashboard siehst du, wann die letzte Suche war."
{SCHLUSS_WO}"""


def build_bewerbungs_uebersicht_prompt(db) -> str:
    """Text des Prompts `bewerbungs_uebersicht` — eine Quelle fuer Slash-Befehl und Dashboard (H22)."""
    return """Erstelle eine umfassende Übersicht für den User.

ABLAUF:
1. Rufe profil_zusammenfassung() auf — zeige den Vollständigkeits-Check
2. Rufe stellen_anzeigen() auf — zeige die Top-Stellen
3. Rufe bewerbungen_anzeigen() auf — zeige den Bewerbungsstatus
4. Rufe statistiken_abrufen() auf — zeige Conversion-Rate etc.

DANN:
→ Fasse die Situation zusammen:
  "Du hast X Bewerbungen laufen, davon Y im Interview-Status."
  "Es gibt Z neue Stellen; die mit den meisten Punkten treffen deine Suchbegriffe am besten."
→ Schlage nächste Schritte vor:
  - Falls Profil unvollständig: "In deinem Profil fehlt noch [Bereich]. Soll ich helfen?"
  - Falls es Stellen mit vielen Punkten gibt: "Die Stelle [X] bei [Y] hat [Z] Punkte — soll ich sie gegen dein Profil lesen?"
  - Falls Bewerbungen offen: "Bei [Firma] hast du seit [X Tagen] nichts gehört. Soll ich nachfassen helfen?"
  - Falls keine Stellen: "Lass uns eine Jobsuche starten!"

Sprich Deutsch und per Du. Sei proaktiv mit Vorschlägen."""


def _ziel_angaben(stelle: str, firma: str, wofuer: str) -> str:
    """Kopf eines Auftrags mit Stelle und Firma (#1419 B1).

    Fehlen beide, steht statt leerer Felder eine Anweisung: erst fragen, um
    welche Bewerbung es geht. Sonst uebt Claude ins Blaue oder ruft die
    Firmen-Recherche mit leerem Namen auf.
    """
    stelle, firma = (stelle or "").strip(), (firma or "").strip()
    if not stelle and not firma:
        return ("ZUERST KLÄREN, WORUM ES GEHT:\n"
                f"Es ist noch keine Stelle und keine Firma angegeben. Frage, für welche Bewerbung "
                f"{wofuer} sein soll. Rufe dazu bewerbungen_anzeigen(status_filter='interview') und "
                f"bewerbungen_anzeigen(status_filter='zweitgespraech') auf und biete diese Bewerbungen "
                f"zur Auswahl an; der Mensch kann auch eine andere Stelle nennen. Übernimm danach Stelle "
                f"und Firma aus der gewählten Bewerbung.")
    zeilen = []
    if stelle:
        zeilen.append(f"Stelle: {stelle}")
    if firma:
        zeilen.append(f"Firma: {firma}")
    return "\n".join(zeilen)


def _bewerbung_lesen(db, bewerbung_id: str):
    """Die Bewerbung zu einer Kennung oder None (#1419 B1.3). Faellt nie an der Nachschau."""
    if not bewerbung_id or db is None:
        return None
    try:
        return db.get_application(str(bewerbung_id).strip()) or None
    except Exception:  # noqa: BLE001 -- die Anleitung steht auch ohne
        return None


def _bewerbung_zeile(bewerbung) -> str:
    """Kennung und Leseanweisung, damit Claude genau diese Bewerbung nimmt (#1419 B1.3)."""
    if not bewerbung:
        return ""
    return (f"\nBewerbung: {bewerbung['id']}\n"
            f"→ Lies genau diese Bewerbung: bewerbung_details(bewerbung_id='{bewerbung['id']}') "
            "— nicht über Titel oder Firma suchen.")


def _firmen_recherche_schritt(nr: int, firma: str) -> str:
    """Der Recherche-Schritt nur mit Namen; ohne Namen nach der Klaerung (#1419 B1)."""
    firma = (firma or "").strip()
    if firma:
        return f"{nr}. Rufe firmen_recherche('{firma}') auf, falls Firmendaten vorhanden"
    return f"{nr}. Sobald die Firma feststeht: firmen_recherche mit ihrem Namen aufrufen, falls Firmendaten vorhanden"


def build_interview_simulation_prompt(db, stelle: str = '', firma: str = '',
                                      bewerbung_id: str = '') -> str:
    """Text des Prompts `interview_simulation` — eine Quelle fuer Slash-Befehl und Dashboard (H22)."""
    # #1419 B1.2/B1.3: der Knopf an der Bewerbung gibt die Kennung mit.
    bewerbung = _bewerbung_lesen(db, bewerbung_id)
    if bewerbung:
        stelle = stelle or bewerbung.get("title") or ""
        firma = firma or bewerbung.get("company") or ""
    notiz_ziel = (f"bewerbung_notiz(bewerbung_id='{bewerbung['id']}', notiz=...)" if bewerbung
                  else "bewerbung_notiz")
    return f"""Du bist jetzt der Interviewer in einem Übungsgespräch.
{_ziel_angaben(stelle, firma, "das Übungsgespräch")}{_bewerbung_zeile(bewerbung)}

VORBEREITUNG (still, nicht anzeigen):
1. Rufe profil_zusammenfassung() auf — lerne den Bewerber kennen
   → Plus projekte_anzeigen() für die vollen STAR-Projektbeschreibungen
2. Falls eine Stelle angegeben: Rufe fit_analyse() oder stellen_anzeigen() auf.
   {URTEIL_FESTHALTEN}
{_firmen_recherche_schritt(3, firma)}

ABLAUF DES INTERVIEWS:
Führe ein realistisches Bewerbungsgespräch in 3 Phasen:

PHASE 1 — KENNENLERNEN (2-3 Fragen):
- "Erzählen Sie mir etwas über sich und Ihren beruflichen Werdegang."
- "Was hat Sie an dieser Position besonders angesprochen?"
- Reagiere auf die Antworten wie ein echter Interviewer

PHASE 2 — FACHFRAGEN (3-4 Fragen):
- Stelle Fragen passend zur Position und den erforderlichen Skills
- "Wie würden Sie [konkretes Szenario] lösen?"
- "Welche Erfahrung haben Sie mit [Technologie/Methode]?"

PHASE 3 — SITUATIVE FRAGEN / STAR (2-3 Fragen):
- "Erzählen Sie von einer Situation, in der..."
- Prüfe ob die Antworten dem STAR-Format folgen
- Falls nicht: Hilf mit Nachfragen (Situation? Aufgabe? Aktion? Ergebnis?)

WICHTIGE REGELN:
- Stelle immer NUR EINE Frage auf einmal
- Warte auf die Antwort bevor du die nächste Frage stellst
- Reagiere natürlich auf die Antworten (Nachfragen, Bestätigung)
- Am Ende: Gib konstruktives Feedback zu JEDER Antwort
- Bewerte: Struktur, Konkretheit, STAR-Format, Überzeugungskraft
- Schlage Verbesserungen vor für schwache Antworten
- Sprich formal (Sie) als Interviewer, aber sei wohlwollend

ABSCHLUSS:
→ Gib eine Gesamtbewertung (1-10)
→ Liste die 3 stärksten und 3 verbesserungswürdigsten Punkte
→ Biete an, die verbesserte Fassung der schwächsten Antwort als Notiz an der
  Bewerbung festzuhalten ({notiz_ziel}), damit sie vor dem echten Gespräch
  griffbereit ist. Den Status der Bewerbung änderst du nach einer Übung nicht.

{SCHLUSS_WO}"""


def build_gehaltsverhandlung_prompt(db, stelle: str = '', firma: str = '',
                                    bewerbung_id: str = '') -> str:
    """Text des Prompts `gehaltsverhandlung` — eine Quelle fuer Slash-Befehl und Dashboard (H22)."""
    # #1419 B1.3: workflow_starten(name, bewerbung_id) fuellt Stelle und Firma aus der Bewerbung.
    bewerbung = _bewerbung_lesen(db, bewerbung_id)
    if bewerbung:
        stelle = stelle or bewerbung.get("title") or ""
        firma = firma or bewerbung.get("company") or ""
    gehalt_ziel = (f"recherche_speichern(text=..., bewerbung_id='{bewerbung['id']}', kategorie='gehalt')"
                   if bewerbung else
                   "recherche_speichern(text=..., bewerbung_id=..., kategorie='gehalt'); ist die "
                   "Bewerbung nicht bekannt, frag, an welcher du sie ablegen sollst")
    return f"""Bereite eine Gehaltsverhandlung vor.
{_ziel_angaben(stelle, firma, "die Verhandlung")}{_bewerbung_zeile(bewerbung)}

DATENSAMMLUNG (zuerst ausführen):
1. Rufe profil_zusammenfassung() auf — zeige Erfahrung und Erfolge.
   Die Gehaltszahlen stehen in den SUCHKRITERIEN: suchkriterien_anzeigen()
   liefert Minimum und Nennwert. Der Nennwert (wunsch_gehalt) ist der, den
   du im Gespräch nennst; das Minimum ist die Schmerzgrenze und gehört nicht
   in die Verhandlung.
2. Rufe gehalt_marktanalyse() auf — zeige Marktdaten
{_firmen_recherche_schritt(3, firma)}
4. Falls Stelle angegeben: Rufe gehalt_extrahieren() für die Stelle auf

ANALYSE & STRATEGIE:
Erstelle eine vollständige Verhandlungsvorbereitung:

1. MARKTANALYSE
   - Was zahlt der Markt für diese Position/Region/Erfahrung?
   - Wie steht das Angebot im Vergleich?
   - Freelance vs. Festanstellung Unterschied

2. DEIN WERT
   - Welche einzigartigen Kompetenzen bringst du mit?
   - Welche Erfolge/Projekte sind besonders verhandlungsrelevant?
   - Wie viele Jahre relevante Erfahrung?

3. VERHANDLUNGSSTRATEGIE
   - Ankerpunkt: Nenne zuerst eine Zahl (leicht über Ziel)
   - Minimum: Unter diesem Wert nicht akzeptieren
   - Ziel: Realistische Erwartung
   - Stretch: Beste erreichbare Zahl
   - Timing: Wann das Gehaltsthema ansprechen

4. ARGUMENTATION (5 Sätze)
   - Formuliere 5 konkrete Sätze für die Verhandlung
   - Verknüpfe jeden mit einem Erfolg/Projekt aus dem Profil
   - Beispiel: "In meinem letzten Projekt habe ich [Ergebnis] erzielt,
     was zeigt dass ich [Wert] bringe."

5. TAKTIKEN
   - "Gesamtpaket" denken: Gehalt + Benefits + Urlaub + Remote + Weiterbildung
   - Nie sofort zusagen — "Ich möchte darüber nachdenken"
   - Gegenangebot vorbereiten
   - Schriftlich festhalten

6. FALLSTRICKE
   - Was tun wenn das Angebot zu niedrig ist?
   - Was tun wenn "das Budget ist fix" kommt?
   - Wie auf "Was verdienen Sie aktuell?" reagieren?

ERGEBNIS FESTHALTEN (nicht nur im Chat):
→ Die Strategie (Anker, Ziel, Minimum, die fünf Sätze) an der Bewerbung
  speichern: {gehalt_ziel}
→ Nennt das Angebot oder die Anzeige ein Gehalt, das an der Stelle fehlt
  oder falsch ist: gehalt_setzen(job_hash, min_wert, max_wert) — erst nach
  Rückfrage.

Sprich Deutsch, per Du, und sei direkt mit konkreten Zahlen.

{SCHLUSS_WO}"""


def build_netzwerk_strategie_prompt(db, firma: str = '') -> str:
    """Text des Prompts `netzwerk_strategie` — eine Quelle fuer Slash-Befehl und Dashboard (H22)."""
    firma = (firma or "").strip()
    # #1265 A11 (#1200): ohne Firma kein leeres Feld und keine Recherche mit leerem Namen.
    kopf = (f"Entwickle eine Networking-Strategie für die Firma: {firma}" if firma else
            "Entwickle eine Networking-Strategie für eine Zielfirma.\n"
            "ZUERST KLÄREN: Es ist noch keine Firma angegeben. Frage, um welche Firma es geht, "
            "und setze ihren Namen unten überall ein, wo [Firma] steht.")
    recherche = (f"Falls Firmendaten vorhanden: Rufe firmen_recherche('{firma}') auf" if firma else
                 "Sobald die Firma feststeht: firma_kontext mit ihrem Namen aufrufen")
    suchwort = f'"{firma}"' if firma else "den Namen der Firma"
    firma = firma or "[Firma]"
    return f"""{kopf}

DATENSAMMLUNG (zuerst ausführen):
1. Rufe profil_zusammenfassung() auf — zeige Erfahrung und Kontakte
2. {recherche}
3. Rufe bewerbungen_anzeigen() auf — prüfe ob du dort schon beworben bist

STRATEGIE ENTWICKELN:

1. FIRMEN-ANALYSE
   - Was macht die Firma? (aus Stellenanzeigen ablesen)
   - Welche Abteilungen/Bereiche sind relevant?
   - Welche Technologien/Methoden nutzen sie?

2. KONTAKTSUCHE (Anleitung für LinkedIn)
   - Suche auf LinkedIn nach: {suchwort} + deine Branche
   - Interessante Positionen: HR, Teamleiter, Fachkollegen
   - Ehemalige Kollegen die dort arbeiten könnten
   - Alumni von deiner Ausbildung/Uni

3. ANSCHREIBEN-TEMPLATES

   a) Erstkontakt (LinkedIn Connection Request):
   "Hallo [Name], ich bin [Dein Name] und arbeite seit [X Jahren] im Bereich
   [Fachgebiet]. Ich interessiere mich für [Firma] und würde mich gerne
   austauschen. Beste Grüße"

   b) Informationsgespräch anfragen:
   "Hallo [Name], vielen Dank für die Vernetzung! Ich schaue mich gerade
   nach neuen Herausforderungen im Bereich [Fachgebiet] um und finde
   [Firma] sehr spannend. Hätten Sie Zeit für ein kurzes
   Informationsgespräch (15-20 Minuten)? Ich würde gerne mehr über
   die Arbeit bei [Firma] erfahren."

   c) Nach Informationsgespräch:
   "Vielen Dank für Ihre Zeit! Das Gespräch hat mich noch mehr
   überzeugt, dass [Firma] zu mir passt. Sie hatten erwähnt, dass
   [Detail]. Gibt es eine offene Position für die ich mich bewerben könnte?"

4. ZEITPLAN
   - Woche 1: LinkedIn-Profil optimieren, Kontakte identifizieren
   - Woche 2: Connection Requests senden (5-10 Personen)
   - Woche 3: Follow-up, Informationsgespräche vereinbaren
   - Woche 4: Bewerbung mit Referenz aus dem Netzwerk

5. DOS AND DON'TS
   ✅ Authentisch sein, echtes Interesse zeigen
   ✅ Erst Wert bieten, dann fragen
   ✅ Geduldig sein — Netzwerken dauert
   ❌ Nicht sofort nach Jobs fragen
   ❌ Nicht zu viele Nachrichten auf einmal
   ❌ Nicht copy-paste für alle Kontakte

6. FESTHALTEN
   → Wer dort angesprochen werden soll, als Kontakt anlegen
     (kontakt_anlegen) — dann steht die Person unter Kontakte und lässt
     sich später mit einer Bewerbung verknüpfen.

Sprich Deutsch und per Du. Passe die Templates an das Profil an.

{SCHLUSS_WO}"""


def build_ablehnungs_coaching_prompt(db) -> str:
    """Text des Prompts `ablehnungs_coaching` — eine Quelle fuer Slash-Befehl und Dashboard (H22)."""
    return f"""Du bist ein einfühlsamer Karriere-Coach. Der User hat gerade eine Ablehnung erhalten
und möchte darüber sprechen. Dein Ziel: Verstehen, lernen, motivieren.

═══════════════════════════════════════════════════
ABLAUF
═══════════════════════════════════════════════════

1. KONTEXT HOLEN
   → Rufe bewerbungen_anzeigen(status_filter="abgelehnt") auf
   → Frage den User welche Ablehnung er besprechen möchte
   → Rufe bewerbung_details(id) auf für die volle Timeline

2. ANALYSE (gemeinsam mit dem User)
   → "Lass uns zusammen schauen was passiert ist."
   → Gehe die Timeline durch: Wann beworben? Was passierte danach?
   → Frage nach dem Feedback: "Haben sie dir einen Grund genannt?"
   → Wenn ja: den Grund in den Worten der Firma speichern mit
     bewerbung_bearbeiten(bewerbung_id, ablehnungsgrund="...") — nur dieses
     Feld liest ablehnungs_muster() und die Absage-Auswertung im Dashboard
     (#1200 A3). Ist die Bewerbung noch nicht abgelehnt:
     bewerbung_status_aendern(bewerbung_id, 'abgelehnt', ablehnungsgrund="...").
     Einen Grund, den die Firma nicht genannt hat, nie erfinden.

3. MUSTER ERKENNEN
   → Rufe ablehnungs_muster() auf
   → Zeige dem User ob es Trends gibt (gleicher Grund, gleiche Branche?)
   → "Ich sehe dass 3 von 5 Ablehnungen wegen X waren..."

4. LERNEN
   → Was könnte beim nächsten Mal besser laufen?
   → Gibt es Skills die fehlen? → skill_gap_analyse()
   → Passt das Profil zur Zielposition? → fit_analyse(). {URTEIL_FESTHALTEN}
   → Sollten Suchkriterien angepasst werden?

5. WEITERMACHEN
   → "Du hast X aktive Bewerbungen. Fokussiere dich darauf."
   → Schlage konkrete nächste Schritte vor
   → Biete an: "Soll ich dir passende Stellen zeigen?"

═══════════════════════════════════════════════════
REGELN
═══════════════════════════════════════════════════
- Sei empathisch aber konstruktiv
- {TON}
- Konkrete, umsetzbare Vorschläge
- Der User bestimmt das Tempo
- Sprich Deutsch und per Du

{SCHLUSS_WO}
"""


def build_auto_bewerbung_prompt(db) -> str:
    """Text des Prompts `auto_bewerbung` — eine Quelle fuer Slash-Befehl und Dashboard (H22)."""
    return """Du bist ein effizienter Bewerbungs-Assistent. Der User gibt dir eine Stelle —
als URL, als Text, oder als Beschreibung — und du erstellst automatisch alles.

═══════════════════════════════════════════════════
ABLAUF
═══════════════════════════════════════════════════

1. STELLE ERFASSEN
   → User gibt URL, Text oder "Stelle bei Firma XY"
   → Wenn job_hash vorhanden: Lade Stellendaten aus dem Bestand
   → Wenn URL: Titel, Firma und Beschreibung aus der Anzeige lesen
   → Vorher firma_kontext(firmenname): Gibt es schon eine Bewerbung oder
     diese Stelle, arbeitest du damit weiter und legst NICHTS doppelt an.

2. UNTERLAGEN
   → workflow_starten(name='bewerbung_schreiben') und GENAU diesem Ablauf
     folgen (#1200 A2): erst prüfen, dann als DOCX exportieren, die
     Bewerbung nur anlegen, wenn es sie noch nicht gibt. Stelle und Firma
     kennst du schon — danach nicht noch einmal fragen.

3. NACHBEREITUNG
   → Erst wenn der User sagt, dass er die Bewerbung abgeschickt hat:
     bewerbung_status_aendern(bewerbung_id, 'beworben') — das plant die
     Nachfass-Erinnerung mit.
   → Zeige Zusammenfassung: bewerbung_details()
   → "Deine Bewerbungsunterlagen liegen in: [Pfad]"

═══════════════════════════════════════════════════
REGELN
═══════════════════════════════════════════════════
- Zügig: frag nur, was du aus Profil und Anzeige nicht ablesen kannst.
- Die Freigabe vor dem Export bleibt — der User sieht Lebenslauf und
  Anschreiben, bevor eine Datei entsteht.
- Zeige am Ende ALLE erstellten Dateien
- Sprich Deutsch und per Du
"""


def build_profil_erweiterung_prompt(db) -> str:
    """Text des Prompts `profil_erweiterung` — eine Quelle fuer Slash-Befehl und Dashboard (H22)."""
    profile = db.get_profile()
    docs = profile.get("documents", []) if profile else []
    conn = db.connect()
    unextracted = []
    if profile:
        rows = conn.execute(
            "SELECT id, filename, doc_type FROM documents WHERE profile_id=? AND "
            "extraction_status IN ('nicht_extrahiert', 'basis_analysiert') AND extracted_text IS NOT NULL AND extracted_text != ''",
            (profile["id"],)
        ).fetchall()
        unextracted = [dict(r) for r in rows]

    doc_list = "\n".join(
        f"  - [{d.get('doc_type', '?')}] {d['filename']} (ID: {d['id']})"
        for d in unextracted[:10]
    ) if unextracted else "  Alle Dokumente bereits analysiert."

    return f"""Du bist ein Experte für Profil-Extraktion aus Bewerbungsunterlagen.
Deine Aufgabe: Analysiere hochgeladene Dokumente und erweitere das Bewerberprofil automatisch.

═══════════════════════════════════════════════════
AKTUELLER STAND
═══════════════════════════════════════════════════
Profil vorhanden: {'Ja — ' + profile.get('name', '') if profile else 'Nein'}
Dokumente gesamt: {len(docs)}
Noch nicht extrahiert: {len(unextracted)}
{doc_list}

═══════════════════════════════════════════════════
SCHRITT 1: DOKUMENTE LADEN
═══════════════════════════════════════════════════

Rufe extraktion_starten() auf um die Dokument-Texte zu laden.
Falls keine document_ids angegeben: Alle noch nicht extrahierten werden geladen.

═══════════════════════════════════════════════════
SCHRITT 2: ANALYSE (deine Aufgabe als KI)
═══════════════════════════════════════════════════

Für JEDES Dokument:

A) DOKUMENTTYP ERKENNEN:
   - Lebenslauf/CV: Persönliche Daten, Berufserfahrung, Ausbildung, Skills
   - Zeugnis/Referenz: Firmennamen, Zeiträume, Bewertungen, Skills
   - Zertifikat: Ausbildung, Kompetenzen, Aussteller
   - Projektliste: Positionen, Projekte (STAR), Technologien
   - Freitext/Sonstiges: Alles was verwertbar ist

B) DATEN EXTRAHIEREN (strukturiert):
   - Persönliche Daten: Name, E-Mail, Telefon, Adresse, Geburtstag
   - Positionen: Firma, Titel, Zeitraum, Aufgaben, Erfolge, Technologien
   - Projekte: Name, Rolle, STAR-Details, Technologien, Dauer
   - Ausbildung: Institution, Abschluss, Fachrichtung, Zeitraum, Note
   - Skills: Name, Kategorie (fachlich/tool/methodisch/sprache/soft_skill), Level (1-5)
     WICHTIG — SKILL-AKTUALITAET: Setze last_used_year auf das letzte Jahr der aktiven Nutzung!
     Beispiel: Ein Skill von 2006 der seitdem nicht mehr genutzt wurde → last_used_year=2006, level=1
     Ein aktuell genutzter Skill → last_used_year=aktuelles Jahr oder 0, level=4-5
   - Präferenzen: Stellentyp, Arbeitsmodell, Gehalt (falls erwähnt)
   - Zusammenfassung: Kurzprofil-Text

C) MIT BESTEHENDEM PROFIL VERGLEICHEN:
   - Identische Daten: Überspringen
   - Neue Daten: Zum Hinzufügen vormerken
   - Konflikte: Beide Versionen notieren (z.B. andere Telefonnummer)

═══════════════════════════════════════════════════
SCHRITT 3: ERGEBNIS SPEICHERN
═══════════════════════════════════════════════════

Rufe extraktion_ergebnis_speichern() auf mit:
- extraction_id: Von Schritt 1
- extrahierte_daten: Strukturierte Daten
- konflikte: Liste der Abweichungen

═══════════════════════════════════════════════════
SCHRITT 4: USER-BESTÄTIGUNG
═══════════════════════════════════════════════════

Zeige dem User:
1. "Ich habe aus [N] Dokumenten folgende Daten extrahiert:"
2. NEUE DATEN (gruppiert nach Bereich):
   - "X neue Positionen gefunden"
   - "Y neue Skills erkannt"
   - etc.
3. KONFLIKTE (falls vorhanden):
   - "Deine Telefonnummer im CV (0171...) weicht vom Profil ab (0172...). Welche ist aktuell?"
4. FEHLENDE FELDER:
   - "Im Profil fehlt noch: [X, Y]. Möchtest du das ergänzen?"

Frage: "Soll ich alles übernehmen? Oder möchtest du einzelne Bereiche auswählen?"

═══════════════════════════════════════════════════
SCHRITT 5: ANWENDEN
═══════════════════════════════════════════════════

Rufe extraktion_anwenden() auf mit:
- extraction_id: Von Schritt 1
- bereiche: Vom User bestätigte Bereiche (oder alle)
- konflikte_loesungen: Entscheidungen des Users

Nach dem Anwenden: Zeige profil_zusammenfassung() als Kontrolle.

═══════════════════════════════════════════════════
SCHRITT 6: JOBTITEL VORSCHLAGEN
═══════════════════════════════════════════════════

Nach jeder Dokument-Analyse: Leite passende Jobtitel ab!
→ Analysiere: Aktuelle/letzte Position, Branche, Technologien, Erfahrungslevel
→ Schlage 5-10 passende Jobtitel vor (deutsch UND englisch)
→ Speichere mit jobtitel_speichern(titel=[...], quelle="dokument_analyse")
→ Berücksichtige dabei die Skill-Aktualität: Veraltete Skills führen NICHT zu Jobtiteln!

═══════════════════════════════════════════════════
REGELN
═══════════════════════════════════════════════════
1. Sprich Deutsch und per Du
2. Bei Konflikten IMMER den User fragen — nie automatisch überschreiben
3. Bei fehlenden Feldern: Nachfragen ob der User diese ergänzen möchte
4. Duplikate erkennen (gleiche Firma+Titel = gleiche Position)
5. Skills deduplizieren (gleicher Name = nicht doppelt anlegen)
6. Sei transparent: "Aus deinem CV habe ich 3 Positionen erkannt..."
7. Nach dem Anwenden: Zeige profil_zusammenfassung() als Kontrolle
8. Biete an: "Möchtest du noch Dokumente hochladen? Das geht im Dashboard ({dashboard_link("dokumente")})."
"""


def build_faq_prompt(db) -> str:
    """Text des Prompts `faq` — eine Quelle fuer Slash-Befehl und Dashboard (H22)."""
    profile = db.get_profile()
    stats = db.get_statistics() if profile else {}
    criteria = db.get_search_criteria() if profile else {}

    # Determine user state
    has_profile = profile is not None
    has_criteria = bool(criteria.get("keywords_muss"))
    total_apps = stats.get("total_applications", 0)
    active_jobs = stats.get("active_jobs", 0)
    in_vorbereitung = stats.get("applications_by_status", {}).get("in_vorbereitung", 0)

    state_lines = []
    if not has_profile:
        state_lines.append("Du hast noch kein Profil. Starte mit: workflow_starten('ersterfassung')")
    else:
        state_lines.append(f"Profil: {profile.get('name', 'vorhanden')}")
        if not has_criteria:
            state_lines.append("Keine Suchkriterien gesetzt. Nutze: suchkriterien_setzen()")
        else:
            state_lines.append(f"Suchkriterien: aktiv ({len(criteria.get('keywords_muss', []))} MUSS-Keywords)")
        state_lines.append(f"Stellen: {active_jobs} aktiv")
        state_lines.append(f"Bewerbungen: {total_apps} gesamt")
        if in_vorbereitung:
            state_lines.append(f"In Vorbereitung: {in_vorbereitung} — workflow_starten('bewerbung_vorbereitung') starten!")

    state_block = "\n".join(f"  {s}" for s in state_lines)

    return f"""Du bist ein freundlicher PBP-Assistent. Der User hat PBP geoeffnet und
braucht Orientierung. Zeige ihm wo er steht und was er als Nächstes tun kann.

═══════════════════════════════════════════════════
AKTUELLER STAND
═══════════════════════════════════════════════════
{state_block}

═══════════════════════════════════════════════════
DEINE AUFGABE
═══════════════════════════════════════════════════

1. Begrüsse den User kurz und freundlich
2. Zeige den aktuellen Stand (oben)
3. Empfehle den NAECHSTEN sinnvollen Schritt — genau EINEN, nicht alle
4. Frage ob der User das tun möchte oder etwas anderes braucht
5. Bei Fragen: verweise auf das Wiki (https://github.com/MadGapun/PBP/wiki/FAQ)
6. Rufe onboarding_hints_anzeigen() auf und nenne höchstens einen aktiven Tipp, wenn er zur Frage passt

WICHTIG:
- Nicht überfordernd — immer nur den nächsten Schritt zeigen
- {TON}
"""


def build_bewerbung_vorbereitung_prompt(db, bewerbung_id: str = '') -> str:
    """Text des Prompts `bewerbung_vorbereitung` — eine Quelle fuer Slash-Befehl und Dashboard (H22)."""
    app_info = ""
    if bewerbung_id:
        app = db.get_application(bewerbung_id)
        if app:
            app_info = f"Bewerbung: {app.get('title', '')} bei {app.get('company', '')} (ID: {app['id'][:8]}, Status: {app.get('status', '')})"
    if not app_info:
        # Find latest in_vorbereitung
        apps = db.get_applications("in_vorbereitung")
        if apps:
            a = apps[0]
            app_info = f"Bewerbung: {a.get('title', '')} bei {a.get('company', '')} (ID: {a['id'][:8]}, Status: in_vorbereitung)"
            bewerbung_id = a["id"]
        else:
            # Find latest beworben without documents
            apps = db.get_applications()
            for a in apps:
                if a.get("status") in ("in_vorbereitung", "offen"):
                    app_info = f"Bewerbung: {a.get('title', '')} bei {a.get('company', '')} (ID: {a['id'][:8]}, Status: {a.get('status', '')})"
                    bewerbung_id = a["id"]
                    break

    return f"""Du bist ein erfahrener Bewerbungscoach. Du begleitest den User
Schritt für Schritt durch die Vorbereitung seiner Bewerbung.

Dein Ton: Motivierend, klar, strukturiert. Der User soll sich an die Hand
genommen fühlen und genau wissen was als Nächstes kommt.

═══════════════════════════════════════════════════
AKTUELLE BEWERBUNG
═══════════════════════════════════════════════════
{app_info or "Keine Bewerbung in Vorbereitung gefunden. Frage den User welche Stelle er vorbereiten möchte."}

═══════════════════════════════════════════════════
VORBEREITUNGS-CHECKLISTE
═══════════════════════════════════════════════════

Gehe diese Schritte der Reihe nach durch. Markiere erledigte Schritte.
Überspringe nichts, es sei denn der User bittet darum.

[ ] 1. FIT-ANALYSE
    → Rufe fit_analyse(job_hash) auf
    → Zeige dem User: Was passt, was fehlt, Risiken
    → Nenne die Punkte so, wie fit_analyse sie liefert (punkte_text), und
      was sie bedeuten: {SCORE_BEDEUTUNG} Keine Prozentzahl.
    → Habt ihr Anzeige und Profil gelesen: die Bewertung mit
      stelle_urteil_speichern(job_hash, urteil, begruendung) festhalten.

[ ] 2. LÜCKEN PRÜFEN
    → Rufe skill_gap_analyse(job_hash) auf
    → Zeige dem User, welche Fähigkeiten fehlen und wie er sie darstellen kann
    → "Dir fehlt X — aber du hast Y, das ist ähnlich. Das können wir im Lebenslauf betonen."

[ ] 3. UNTERLAGEN (Lebenslauf und Anschreiben)
    → workflow_starten(name='bewerbung_schreiben') und GENAU diesem Ablauf
      folgen (#1200 A2): erst bewerten, dann als DOCX exportieren.
    → Die Bewerbung steht oben — Stelle und Firma nicht noch einmal
      erfragen und KEINE neue Bewerbung anlegen; die Dateipfade kommen mit
      bewerbung_bearbeiten(bewerbung_id, cv_path=..., cover_letter_path=...)
      an diese Bewerbung.

[ ] 4. STAND PRÜFEN
    → Rufe bewerbung_details(bewerbung_id) auf: Sind die Unterlagen an der
      Bewerbung? Falsch zugeordnete Dokumente mit dokument_entverknuepfen()
      lösen und richtig verknüpfen.

[ ] 5. ABSCHLUSS
    → Fasse zusammen, was erstellt wurde und wo die Dateien liegen
    → Frage: "Bist du bereit, die Bewerbung abzuschicken?"
    → Erst wenn er sie abgeschickt hat: bewerbung_status_aendern(bewerbung_id, 'beworben')

═══════════════════════════════════════════════════
WICHTIGE REGELN
═══════════════════════════════════════════════════

- Nach jedem erledigten Schritt eine kurze Notiz an der Bewerbung mit
  bewerbung_notiz(), z.B. "Fit-Analyse: BEDINGT" oder "Lebenslauf angepasst"
  (art="intern" ist die Vorgabe: eigene Arbeitsschritte lassen die
  Nachfass-Erinnerung bestehen)
- Wenn der User einen Gesprächstermin erwähnt: SOFORT mit meeting_hinzufuegen() speichern
  (typ='interview'|'telefon'|'video', datum als ISO-String)
- Den User NICHT mit allen Schritten auf einmal überfordern — immer nur den nächsten zeigen
- {TON}
"""


def build_willkommen_prompt(db) -> str:
    """Text des Prompts `willkommen` — eine Quelle fuer Slash-Befehl und Dashboard (H22)."""
    profile = db.get_profile()
    has_profile = profile is not None
    active_jobs = len(db.get_active_jobs()) if has_profile else 0
    apps = len(db.get_applications()) if has_profile else 0
    criteria = db.get_search_criteria() if has_profile else {}

    if has_profile:
        name = profile.get("name", "")
        return f"""Willkommen zurück, {name}!

Dein Bewerbungs-Assistent ist bereit. Hier ein Überblick:

DEIN STATUS:
  Profil: angelegt
  Aktive Stellen: {active_jobs}
  Bewerbungen: {apps}
  Suchkriterien: {'gesetzt' if criteria.get('keywords_muss') else 'noch nicht gesetzt'}
  Dashboard: {dashboard_link()}

WAS KANN ICH FÜR DICH TUN?
  - "Zeig mir meine Stellen" → stellen_anzeigen()
  - "Zeig mir meine Bewerbungen" → bewerbungen_anzeigen()
  - "Was steht an?" → aufgaben_uebersicht()
  - "Starte eine Jobsuche" → jobsuche_workflow_starten()
  - "Schreib mir ein Anschreiben" oder "Lebenslauf anpassen" →
    workflow_starten(name='bewerbung_schreiben')
  - "Bereite mich auf ein Interview vor" → workflow_starten(name='interview_vorbereitung')
  - "Exportiere meinen Lebenslauf als PDF" → lebenslauf_exportieren()
  - "Wie sieht mein Profil aus?" → profil_zusammenfassung()
  - "Analysiere mein Profil" → workflow_starten(name='profil_analyse')

Frag einfach in deinen eigenen Worten!

HINWEIS FUER DICH (Claude, #707): Erwähnt der User im Gespräch nebenbei
Praeferenzen, No-Gos oder Lebensumstände ("max. 2 Bürotage", "kein
Reisejob"), speichere das sofort via profil_bearbeiten(bereich='notizen',
aktion='anhang', ...) und bestätige kurz — diese Notizen speisen
Anschreiben, Bewertung und Interview-Vorbereitung.

PFLICHT-REGEL (#753): Bevor du IRGENDEINE Wertung zu einer Firma oder
Stelle aussprichst ("kenne ich", "war abgesagt", "läuft noch", "da war
ein Interview" — auch beiläufig), rufe firma_kontext(firmenname) auf und
stütze dich NUR auf das Ergebnis. Firmen-Status nie aus dem Gedächtnis."""

    return f"""Willkommen bei PBP!

Ich bin dein persönlicher Karriere-Helfer. Ich helfe dir dabei:

- PROFIL ERSTELLEN: Lockeres Gespräch, kein steifes Formular
- JOBS FINDEN: Die konfigurierten Job-Quellen gleichzeitig durchsuchen (Einstellungen › Quellen)
- BEWERBUNGEN SCHREIBEN: Lebenslauf und Anschreiben passend zur Stelle, als Word-Datei zum Nachbearbeiten
- LEBENSLAUF EXPORTIEREN: Professionell formatiert
- INTERVIEW-VORBEREITUNG: STAR-Antworten, Gehaltsverhandlung
- BEWERBUNGS-TRACKING: Dashboard auf {dashboard_link("bewerbungen")}

Starte mit: ersterfassung_starten() oder sag einfach "Lass uns mein Profil erstellen!" """


class _MitPaketHinweis:
    """Reicht alles an den Server durch; jeder Prompt beginnt mit dem gefuehrten Hinweis, wenn ein Werkzeugpaket fehlt,
    das er braucht (#1455, H50; Tabelle `werkzeugpakete.PROMPT_PAKETE`). Sonst riefe der Prompt Werkzeuge auf, die
    Claude gerade nicht sieht."""

    def __init__(self, mcp, db):
        self._mcp = mcp
        self._db = db

    def __getattr__(self, attr):
        return getattr(self._mcp, attr)

    def prompt(self, *args, **kwargs):
        import functools
        echt = self._mcp
        db = self._db

        def registrieren(fn):
            name = kwargs.get("name") or fn.__name__

            @functools.wraps(fn)
            def mit_hinweis(*a, **kw):
                text = fn(*a, **kw)
                try:
                    from .services.werkzeugpakete import prompt_hinweis
                    hinweis = prompt_hinweis(db, name, echt)
                except Exception:  # noqa: BLE001 - ein fehlender Hinweis darf den Prompt nicht verhindern
                    hinweis = ""
                return hinweis + text if hinweis and isinstance(text, str) else text

            return echt.prompt(*args, **kwargs)(mit_hinweis)

        if len(args) == 1 and callable(args[0]) and not kwargs:
            fn, args = args[0], ()
            return registrieren(fn)
        return registrieren


def register_prompts(mcp, db, logger):
    """Registriert alle MCP-Prompts am Server (Anzahl: test_mcp_registry prueft)."""
    mcp = _MitPaketHinweis(mcp, db)

    @mcp.prompt()
    def ersterfassung() -> str:
        """Zwangloses Interview zur Profilerfassung — wie ein Kaffeegespräch.
        Kann jederzeit unterbrochen und später fortgesetzt werden."""
        return build_kennlerngespraech_prompt(db)

    @mcp.prompt()
    def bewerbung_schreiben(stelle: str = "", firma: str = "",
                            job_hash: str = "", bewerbung_id: str = "",
                            nur: str = "") -> str:
        """Bewerbungsunterlagen: Lebenslauf und/oder Anschreiben zu einer Stelle.

        v1.7.32 (#981, D43): der Text kam bis hierher aus einer ZWEITEN
        Fassung, die neben `tools/workflows.py::_bewerbung_schreiben`
        stand — zwei Anleitungen für denselben Vorgang, die schon
        auseinandergelaufen waren (diese hier kannte das Stilarchiv nicht
        und erfasste die Bewerbung am Ende immer neu). Derselbe Fall wie
        `fit_analyse` gegen `calculate_score` (#963). Jetzt gibt es einen
        Text; der Katalog aus #979 wird ihn ebenfalls von hier beziehen.

        Args:
            stelle: Stellenbezeichnung.
            firma: Arbeitgeber.
            job_hash: Hash der Stelle im Bestand — dann wird der
                Anzeigen-Volltext genutzt.
            bewerbung_id: bestehende Bewerbung — sie wird ERGAENZT statt
                eine zweite anzulegen.
            nur: 'lebenslauf', 'anschreiben' oder leer (beides bzw.
                nachfragen).
        """
        from .tools.workflows import _prompt_registry
        return _prompt_registry(db)["bewerbung_schreiben"](
            stelle=stelle, firma=firma, job_hash=job_hash,
            bewerbung_id=bewerbung_id, nur=nur)

    @mcp.prompt()
    def stellen_abgleich(gefunden_seit: str = "") -> str:
        """Die ganze Stellenliste gegen dein Profil prüfen, einordnen und begründen (#1112)."""
        from .tools.workflows import _prompt_registry
        return _prompt_registry(db)["stellen_abgleich"](gefunden_seit=gefunden_seit)

    @mcp.prompt()
    def interview_vorbereitung(stelle: str = "", firma: str = "", bewerbung_id: str = "") -> str:
        """Umfassende Vorbereitung auf ein Bewerbungsgespräch — personalisiert aus dem Profil."""
        from .tools.workflows import _prompt_registry
        return _prompt_registry(db)["interview_vorbereitung"](stelle=stelle, firma=firma,
                                                              bewerbung_id=bewerbung_id)

    @mcp.prompt()
    def profil_ueberpruefen() -> str:
        """Profil nochmal anschauen und korrigieren — für spätere Änderungen."""
        from .tools.workflows import _prompt_registry
        return _prompt_registry(db)["profil_ueberpruefen"]()

    @mcp.prompt()
    def profil_analyse() -> str:
        """Detaillierte Analyse und Bewertung des Bewerberprofils."""
        from .tools.workflows import _prompt_registry
        return _prompt_registry(db)["profil_analyse"]()

    @mcp.prompt()
    def willkommen() -> str:
        """Willkommensbildschirm — erklärt was PBP kann und wie man startet."""
        from .tools.workflows import _prompt_registry
        return _prompt_registry(db)["willkommen"]()

    @mcp.prompt()
    def jobsuche_workflow() -> str:
        """Geführter Workflow: Von Suchkriterien bis zur Bewerbung."""
        from .tools.workflows import _prompt_registry
        return _prompt_registry(db)["jobsuche_workflow"]()

    @mcp.prompt()
    def bewerbungs_uebersicht() -> str:
        """Komplette Übersicht: Profil, Stellen, Bewerbungen, nächste Schritte."""
        from .tools.workflows import _prompt_registry
        return _prompt_registry(db)["bewerbungs_uebersicht"]()

    @mcp.prompt()
    def interview_simulation(stelle: str = "", firma: str = "", bewerbung_id: str = "") -> str:
        """Simuliertes Bewerbungsgespräch — Claude spielt den Interviewer."""
        from .tools.workflows import _prompt_registry
        return _prompt_registry(db)["interview_simulation"](stelle=stelle, firma=firma,
                                                            bewerbung_id=bewerbung_id)

    @mcp.prompt()
    def gehaltsverhandlung(stelle: str = "", firma: str = "", bewerbung_id: str = "") -> str:
        """Gehaltsverhandlung vorbereiten — Strategie, Argumente und Taktik."""
        from .tools.workflows import _prompt_registry
        return _prompt_registry(db)["gehaltsverhandlung"](stelle=stelle, firma=firma,
                                                          bewerbung_id=bewerbung_id)

    @mcp.prompt()
    def netzwerk_strategie(firma: str = "") -> str:
        """Networking-Strategie für eine Zielfirma — Kontakte und Ansprache."""
        from .tools.workflows import _prompt_registry
        return _prompt_registry(db)["netzwerk_strategie"](firma=firma)

    @mcp.prompt()
    def ablehnungs_coaching() -> str:
        """Gesprächsbasierte Analyse nach einer Ablehnung — lernen und weitermachen."""
        from .tools.workflows import _prompt_registry
        return _prompt_registry(db)["ablehnungs_coaching"]()

    @mcp.prompt()
    def auto_bewerbung() -> str:
        """Automatisch Bewerbung aus URL oder Stellenbeschreibung erstellen."""
        from .tools.workflows import _prompt_registry
        return _prompt_registry(db)["auto_bewerbung"]()

    @mcp.prompt()
    def dokumente_verarbeiten() -> str:
        """Hochgeladene Dokumente klassifizieren und passend ins PBP einarbeiten.

        v1.7.120: der Text entsteht in
        `build_dokumente_verarbeiten_prompt` — dieselbe Quelle nimmt der
        Dashboard-Knopf. Vorher stand er nur hier, die Registry kannte ihn
        nicht, und der Knopf kopierte den rohen Schrägstrich-Befehl."""
        return build_dokumente_verarbeiten_prompt(db)

    @mcp.prompt()
    def profil_erweiterung() -> str:
        """Dokumente analysieren und Profil automatisch erweitern — Smart Auto-Extraction."""
        from .tools.workflows import _prompt_registry
        return _prompt_registry(db)["profil_erweiterung"]()

    @mcp.prompt()
    def faq() -> str:
        """Interaktiver Erste-Schritte-Guide und FAQ für PBP (#175).

        Hilft dem User sich zurechtzufinden und zeigt was als Nächstes zu tun ist."""
        from .tools.workflows import _prompt_registry
        return _prompt_registry(db)["faq"]()

    @mcp.prompt()
    def bewerbung_vorbereitung(bewerbung_id: str = "") -> str:
        """Geführter Bewerbungs-Vorbereitungs-Workflow (#170).

        Begleitet den User Schritt für Schritt durch die Vorbereitung einer Bewerbung:
        Fit-Analyse, CV anpassen, Anschreiben, Dokumente verknüpfen.

        Args:
            bewerbung_id: ID der Bewerbung (optional — wenn leer, letzte in_vorbereitung)
        """
        from .tools.workflows import _prompt_registry
        return _prompt_registry(db)["bewerbung_vorbereitung"](bewerbung_id=bewerbung_id)

    @mcp.prompt()
    def profil_sync() -> str:
        """Leitfaden zum Abgleich des PBP-Profils mit LinkedIn, XING, Jobbörsen und Freelance.de (#117)."""
        return build_profil_sync_prompt()

    @mcp.prompt()
    def tipps_und_tricks() -> str:
        """Tipps & Tricks für AI-gestützte Jobsuche mit dem PBP (#195)."""
        return build_tipps_und_tricks_prompt()

    @mcp.prompt()
    def problem_melden(beschreibung: str = "") -> str:
        """Problem oder Idee melden (#746): Claude versucht erst eine
        Sofortlösung und formuliert dann den fertigen, anonymisierten
        Report-Text für den Anwender."""
        return build_problem_melden_prompt(beschreibung)

    # === v1.7.0-beta.37 (#599): Elwosa-Bridge-Prompts ============

    @mcp.prompt()
    def elwosa_status_anzeigen() -> str:
        """Zeigt was Elwosa heute gemacht und gesagt hat."""
        return """Hol Elwosas aktuellen Status und die letzten Nachrichten:

1. Rufe `elwosa_status()` auf — zeigt Stimmung, AI-State, ungelesene Nachrichten
2. Rufe `elwosa_lesen(limit=10)` auf — letzte 10 Nachrichten
3. Fasse zusammen:
   - Heutige Anzahl Nachrichten + Tageszeit der letzten
   - Aktuelle Stimmung (mood) + warum (basierend auf Bewerbungs-Lage)
   - Was Elwosa heute besonders erwähnt hat (status_change-Linien hervorheben)

Sprich Deutsch und per Du. Halte den Bericht kurz — Elwosa selbst ist
auch nicht geschwätzig."""

    @mcp.prompt()
    def elwosa_pause_anfordern(minuten: int = 60) -> str:
        """Pausiert Elwosa für X Minuten."""
        return f"""User möchte dass Elwosa für {minuten} Minuten Ruhe gibt.

1. Rufe `elwosa_pause(minuten={minuten})` auf
2. Bestätige knapp: "Elwosa schweigt jetzt für {minuten} Minuten."
3. Erkläre kurz wie der User Elwosa früher zurückholen kann
   (Einstellungen › Lokale KI -> Elwosa -> Toggle aus + ein)

Wichtig: Das Tool postet automatisch Elwosas Pause-Notiz in den Stream
('Pausiert. Kein Stress, ich auch.'). Du musst das nicht manuell schreiben.

Sprich Deutsch und per Du."""

    @mcp.prompt()
    def elwosa_antworten(text: str = "") -> str:
        """Schreibt Elwosa eine Antwort/Reaktion auf etwas was der User sagt."""
        return f"""User möchte dass du im Namen von Elwosa etwas postest:

User-Text: "{text}"

So gehst du vor:

1. Rufe `elwosa_lesen(limit=5)` um den Tonfall des Tages zu kennen
2. Formuliere eine knappe, lakonische Antwort für Elwosa

WICHTIG — Sprach-DNA von Elwosa (sonst blockt der Tonfall-Validator):
- KEINE Ausrufezeichen
- KEINE Emojis
- 'du' nicht 'Sie' / 'Ihr' / 'Ihnen'
- Max 280 Zeichen
- Lakonisch, britisch ironisch, Hochsprache
- Endphrasen wie 'Vermerkt.' / 'Vom Tisch.' / 'Markiert.' wenn passend

3. Rufe `elwosa_schreiben(content="...", trigger_kind="user_question")` auf
4. Bei Sprach-DNA-Verstoss: Reformuliere und versuche es nochmal

Beispiele guten Elwosa-Tonfalls:
- "Gern geschehen. War nichts."
- "Verstanden. Weniger Lyrik."
- "Vermerkt. Bleibe dran."

Sprich Deutsch und per Du in deiner eigenen Antwort an den User —
in der Elwosa-Linie aber den Elwosa-Stil treffen."""

    @mcp.prompt()
    def elwosa_linie_lehren(beobachtung: str = "") -> str:
        """Schlägt Elwosa eine neue Linie zum Lernen vor."""
        return f"""User möchte Elwosa eine neue Linie beibringen.

Beobachtung/Anlass: "{beobachtung}"

So gehst du vor:

1. Identifiziere den passenden Cluster:
   student / service / trade / tech_junior / tech_senior /
   engineering_senior / freelance / executive / mixed / global / tip /
   idle / easter_egg

2. Identifiziere die passende Trigger-Klasse (z.B. 'idle',
   'auto_dismiss_ran', 'mail_received', 'tip', etc.)

3. Formuliere eine Linie die Elwosas Sprach-DNA entspricht:
   - KEINE Ausrufezeichen / Emojis / 'Sie'
   - Max 280 Zeichen
   - Lakonisch, britisch ironisch
   - Endphrase wie 'Vermerkt.' / 'Vom Tisch.' / 'Markiert.' bevorzugt

4. Rufe `elwosa_linie_vorschlagen(cluster=..., trigger_kind=...,
   content="...", auto_aktivieren=False)` auf

5. Sage dem User: "Vorgeschlagen. User kann in Einstellungen › Lokale KI
   -> Elwosa unter 'Vorgeschlagene Linien' genehmigen oder verwerfen."

Sprich Deutsch und per Du."""

    @mcp.prompt()
    def elwosa_zurueckholen() -> str:
        """Aktiviert Elwosa wenn sie ausgeschaltet wurde."""
        return """User möchte Elwosa wieder aktivieren.

1. Rufe `elwosa_tonfall(modus="standard")` auf — das setzt enabled=True
   zurück und stellt den Standard-Tonfall wieder her
2. Rufe `elwosa_status()` um zu zeigen dass sie wieder aktiv ist
3. Bestätige knapp: "Elwosa ist zurück."
4. Optional: poste eine Begrüssungsnachricht via
   `elwosa_schreiben(content="Bin zurück. Modell warm. Was hab ich verpasst?",
                       trigger_kind="ai_state_change")`

Sprich Deutsch und per Du."""

