"""PDF/DOCX-Export für Lebenslauf, Anschreiben und Profil-Report — 5 Tools."""

from ..services.nutzerfuehrung import kein_profil
from ..services import ablage
from ..services import uhr as _uhr  # #1386: SQLites datetime-now ist UTC OHNE Zone

#: #1340: die Bereiche des Profil-Reports (Schluessel, Anzeige). Jeder wirkt; leer heisst alle.
PROFIL_BEREICHE = {
    "persoenlich": "persönliche Daten",
    "positionen": "Berufserfahrung",
    "skills": "Kenntnisse",
    "ausbildung": "Ausbildung",
    "dokumente": "Dokumente",
}
_BEREICH_SCHREIBWEISEN = {"persönlich": "persoenlich", "personlich": "persoenlich", "kenntnisse": "skills",
                          "berufserfahrung": "positionen", "erfahrung": "positionen"}
_PERSOENLICHE_FELDER = ("summary", "email", "phone", "address", "plz", "city")


def profil_bereiche_filtern(profile: dict, bereiche: str) -> tuple:
    """(Profil nur mit den gewaehlten Bereichen, gewaehlte Schluessel, unbekannte Angaben). Der Name bleibt als Titel."""
    roh = [b.strip().lower() for b in str(bereiche or "").replace(";", ",").split(",") if b.strip()]
    gewaehlt, unbekannt = [], []
    for b in roh:
        b = _BEREICH_SCHREIBWEISEN.get(b, b)
        if b not in PROFIL_BEREICHE:
            unbekannt.append(b)
        elif b not in gewaehlt:
            gewaehlt.append(b)
    enthalten = [b for b in PROFIL_BEREICHE if not roh or b in gewaehlt]
    p = dict(profile)
    if "persoenlich" not in enthalten:
        for feld in _PERSOENLICHE_FELDER:
            p[feld] = ""
    if "positionen" not in enthalten:
        p["positions"] = []
    if "skills" not in enthalten:
        p["skills"] = []
    if "ausbildung" not in enthalten:
        p["education"] = []
    if "dokumente" not in enthalten:
        p["documents"] = []
    return p, enthalten, unbekannt


def _auto_save_job_description(db, firma: str, stelle: str, beschreibung: str):
    """Speichert Stellenbeschreibung automatisch bei passender Stelle/Bewerbung (#172)."""
    if not beschreibung or not firma:
        return
    try:
        conn = db.connect()
        pid = db.get_active_profile_id()
        # Find matching job by company+title
        row = conn.execute(
            "SELECT hash, description FROM jobs WHERE company LIKE ? AND title LIKE ? "
            "AND (profile_id=? OR profile_id IS NULL) LIMIT 1",
            (f"%{firma}%", f"%{stelle}%", pid)
        ).fetchone()
        if row and (not row["description"] or len(row["description"]) < len(beschreibung)):
            conn.execute(
                "UPDATE jobs SET description=?, updated_at=? WHERE hash=?",
                (beschreibung, _uhr.jetzt(), row["hash"])
            )
            conn.commit()
        # Also update application description_snapshot if exists
        app_row = conn.execute(
            "SELECT id, description_snapshot FROM applications "
            "WHERE company LIKE ? AND title LIKE ? "
            "AND (profile_id=? OR profile_id IS NULL) LIMIT 1",
            (f"%{firma}%", f"%{stelle}%", pid)
        ).fetchone()
        if app_row and not app_row["description_snapshot"]:
            conn.execute(
                "UPDATE applications SET description_snapshot=?, snapshot_date=?, "
                "updated_at=? WHERE id=?",
                (beschreibung, _uhr.jetzt(), _uhr.jetzt(), app_row["id"])
            )
            conn.commit()
    except Exception:
        pass  # Non-critical feature


def _auto_save_stilarchiv(db, kind: str, content: str, firma: str, stelle: str):
    """Legt nach einem Export automatisch eine Stilarchiv-Version an (#734).

    'Letzte Version gewinnt' pro (Bewerbung bzw. Titel, kind) via
    upsert_document_version — so stapeln sich nicht beliebig viele
    Versionen pro Bewerbung. Verlinkt die Bewerbung, wenn eine zu
    Firma+Stelle existiert. Komplett non-critical (Export schlaegt nie
    daran fehl). Gibt die Version-ID zurueck oder None.
    """
    if not content or not content.strip():
        return None
    try:
        title = " — ".join(t for t in (firma, stelle) if t) or "ohne Titel"
        application_id = None
        pid = db.get_active_profile_id()
        conn = db.connect()
        if firma and stelle:
            row = conn.execute(
                "SELECT id FROM applications WHERE company LIKE ? AND title LIKE ? "
                "AND (profile_id=? OR profile_id IS NULL) "
                "ORDER BY created_at DESC LIMIT 1",
                (f"%{firma}%", f"%{stelle}%", pid),
            ).fetchone()
            if row:
                application_id = row["id"]
        return db.upsert_document_version({
            "kind": kind,
            "title": title,
            "content": content,
            "application_id": application_id,
            "notes": "Automatisch beim Export archiviert (#734).",
        })
    except Exception:
        return None  # Non-critical feature


def register(mcp, db, logger):
    from . import ki_gate
    """Registriert Export-Tools."""

    @mcp.tool()
    def termine_ics_exportieren(privat_einschliessen: bool = False,
                                privat_neutral: bool = True) -> dict:
        """Exportiert alle geplanten Bewerbungstermine als .ics-Kalenderdatei
        (J4.1/#481, v1.8.0-beta.3).

        Die Datei lässt sich in Thunderbird, Outlook, Apple- oder
        Google-Kalender importieren (Doppelklick reicht meist). Enthalten
        sind alle Termine mit Status 'geplant': Titel + Firma, Zeitraum,
        Ort, Meeting-Link und ein Rücklink in die PBP-Bewerbung.

        RFC-5545-fest (Escaping + Line-Folding) — identischer Kern wie der
        Download-Button im Kalender-Tab (`/api/meetings/export.ics`).

        Args:
            privat_einschliessen: private Termine mitnehmen (Vorgabe nein)
            privat_neutral: dann nur „Privat“ ohne Ort/Notizen (Vorgabe ja)
        """
        from ..services.ics_service import build_meetings_ics
        ics_content, anzahl = build_meetings_ics(
            db, privat_einschliessen=privat_einschliessen,
            privat_neutral=privat_neutral)
        if anzahl == 0:
            return {
                "status": "leer",
                "hinweis": (
                    "Keine geplanten Termine vorhanden. Termine entstehen "
                    "aus E-Mail-Analyse oder via meeting_hinzufuegen()."
                ),
            }
        export_dir = ablage.ausgabe_ordner(db)
        vorlagen_befund: dict = {}
        path = export_dir / "pbp-termine.ics"
        path.write_text(ics_content, encoding="utf-8", newline="")
        return {
            "status": "exportiert",
            "datei": str(path),
            "termine": anzahl,
            "hinweis": (
                "Import: Datei im Kalender-Programm öffnen (Doppelklick) "
                "oder in Thunderbird/Outlook importieren. Alternativ gibt "
                "es den Download-Button im PBP-Kalender-Tab."
            ),
        }

    @mcp.tool()
    def lebenslauf_exportieren(
        format: str = "docx",
        angepasst_fuer: str = ""
    ) -> dict:
        """Exportiert den Lebenslauf als DOCX (Default), PDF, Markdown oder TXT-Datei.

        Erzeugt ein professionell formatiertes Dokument aus dem gespeicherten Profil.
        Die Datei landet im eingestellten Ausgabe-Ordner (#973) —
        ohne Einstellung im Datenordner von PBP. Die Antwort nennt
        immer den tatsächlichen Pfad.

        Default ist DOCX, weil ein direkt generiertes PDF typischerweise an Schrift,
        Layout und Formulierung als KI-generiert erkennbar ist. DOCX erlaubt es dir,
        das Dokument im eigenen Template nachzubearbeiten und erst dann zu finalisieren.

        Args:
            format: 'docx' (empfohlen), 'pdf', 'md' (Markdown) oder 'txt' (Klartext)
            angepasst_fuer: Optional — Firma/Stelle für die der CV angepasst wird (für Dateinamen)
        """
        profile = db.get_profile()
        if not profile:
            return kein_profil("deinen Lebenslauf exportieren")

        export_dir = ablage.ausgabe_ordner(db)
        vorlagen_befund: dict = {}
        name_slug = ablage.dateiname_teil(profile.get("name"), "lebenslauf")
        suffix = ("_" + ablage.dateiname_teil(angepasst_fuer, "angepasst")) if angepasst_fuer else ""

        if format == "docx":
            from ..export import generate_cv_docx
            path = ablage.freier_pfad(export_dir, f"lebenslauf_{name_slug}{suffix}.docx")
            _vorlage, _ = ablage.vorlage_finden(db, "lebenslauf")
            generate_cv_docx(profile, path, vorlage=_vorlage,
                             befund=vorlagen_befund)
        elif format == "pdf":
            from ..export import generate_cv_pdf
            path = ablage.freier_pfad(export_dir, f"lebenslauf_{name_slug}{suffix}.pdf")
            generate_cv_pdf(profile, path)
        elif format in ("md", "markdown"):
            from ..export import generate_cv_markdown
            path = ablage.freier_pfad(export_dir, f"lebenslauf_{name_slug}{suffix}.md")
            generate_cv_markdown(profile, path)
            format = "md"
        elif format in ("txt", "text"):
            from ..export import generate_cv_text
            path = ablage.freier_pfad(export_dir, f"lebenslauf_{name_slug}{suffix}.txt")
            generate_cv_text(profile, path)
            format = "txt"
        else:
            return {"fehler": "Format muss 'pdf', 'docx', 'md' oder 'txt' sein."}

        result = {
            "vorlage": vorlagen_befund or None,
            "status": "erstellt",
            "datei": str(path),
            "format": format,
            "ordner": str(export_dir),
            "nachricht": f"Lebenslauf als {format.upper()} exportiert: "
                         f"{path.name}. " + ablage.ziel_hinweis(db, path)
        }
        if format == "pdf":
            result["empfehlung"] = (
                "DOCX ist für Bewerbungen in der Regel besser geeignet: "
                "DOCX manuell im eigenen Template nachbearbeiten und erst dann als PDF speichern. "
                "Direkt generierte PDFs wirken häufig KI-generiert."
            )
        return result

    @mcp.tool()
    def lebenslauf_angepasst_exportieren(
        stelle: str,
        firma: str,
        stellenbeschreibung: str = ""
    ) -> dict:
        """Exportiert einen auf die Stelle angepassten Lebenslauf als DOCX.

        Erstellt einen Lebenslauf der relevante Skills und Erfahrungen
        für die Zielstelle hervorhebt und priorisiert. Immer als DOCX,
        da die finale Formatierung manuell erfolgt.

        Args:
            stelle: Stellentitel (z.B. 'Software Architect')
            firma: Firmenname (z.B. 'TechCorp GmbH')
            stellenbeschreibung: Optional — Beschreibung der Stelle für bessere Anpassung
        """
        profile = db.get_profile()
        if not profile:
            return kein_profil("einen angepassten Lebenslauf exportieren")

        from ..export import generate_tailored_cv_docx

        export_dir = ablage.ausgabe_ordner(db)
        vorlagen_befund: dict = {}
        name_slug = ablage.dateiname_teil(profile.get("name"), "lebenslauf")
        firma_slug = ablage.dateiname_teil(firma, "stelle")

        path = ablage.freier_pfad(export_dir, f"lebenslauf_{name_slug}_{firma_slug}.docx")
        _vorlage, _ = ablage.vorlage_finden(db, "lebenslauf")
        generate_tailored_cv_docx(profile, stelle, stellenbeschreibung, path,
                                  vorlage=_vorlage, befund=vorlagen_befund)

        # #172: Stellenbeschreibung automatisch speichern
        if stellenbeschreibung:
            _auto_save_job_description(db, firma, stelle, stellenbeschreibung)

        return {
            # Leer heisst: dieser Zweig hat kein DOCX gebaut (PDF, MD, TXT).
            # `None` ist hier "nicht anwendbar", nicht "keine Vorlage" —
            # der Unterschied steht im Befund selbst (#989).
            "vorlage": vorlagen_befund or None,
            "status": "erstellt",
            "datei": str(path),
            "format": "docx",
            "ordner": str(export_dir),
            "nachricht": f"Angepasster Lebenslauf für '{stelle}' bei {firma} "
                         f"als DOCX exportiert: {path.name}. "
                         + ablage.ziel_hinweis(db, path)
        }

    @mcp.tool()
    def fachprofil_exportieren(
        stelle: str,
        firma: str,
        stellenbeschreibung: str = "",
        projekte_anzahl: int = 5,
        format: str = "docx",
    ) -> dict:
        """v1.7.0-beta.53 (#617): Kombiniertes Dokument 'Fachprofil & Referenzprojekte'.

        Anders als `lebenslauf_angepasst_exportieren` (Lebenslauf-
        Format mit inline-Projekten unter Stationen) zieht dieses Tool
        die Projekte als eigene prominente Sektion heraus — nach
        Stellen-Relevanz sortiert und ausführlicher dargestellt.

        Aufbau:
        1. Header (Name + Zielposition + Kontakt)
        2. Kurzprofil (3-4 Sätze)
        3. Kernkompetenzen (priorisiert nach Stellen-Match)
        4. Referenzprojekte (Top-N, ausführlich)
        5. Berufliche Stationen (kompakt, ohne Projekt-Inline)
        6. Ausbildung

        Sinnvoll fuer:
        - Direktkontakte über LinkedIn/XING wo ein einzelnes Dokument
          kompakter wirkt als CV + separate Projektliste
        - Freelance-Anfragen ohne formelle Ausschreibung
        - Vorstellung beim ersten Recruiter-Gespräch

        Args:
            stelle: Zielposition (z.B. 'Senior PLM Architect')
            firma: Zielfirma (z.B. 'ACME GmbH')
            stellenbeschreibung: Optional — für bessere Projekt-Priorisierung
            projekte_anzahl: Top-N relevanteste Projekte (Default 5)
            format: 'docx' (empfohlen, manuell nachbearbeitbar) oder 'pdf'

        Returns:
            status, datei, format, nachricht.
        """
        profile = db.get_profile()
        if not profile:
            return kein_profil("dein Fachprofil exportieren")
        if format not in ("docx", "pdf"):
            return {"fehler": "format muss 'docx' oder 'pdf' sein."}

        from ..export import generate_fachprofil_docx

        export_dir = ablage.ausgabe_ordner(db)
        vorlagen_befund: dict = {}
        name_slug = ablage.dateiname_teil(profile.get("name"), "fachprofil")
        firma_slug = ablage.dateiname_teil(firma, "stelle")

        path = ablage.freier_pfad(export_dir, f"fachprofil_{name_slug}_{firma_slug}.{format}")
        if format == "docx":
            _vorlage, _ = ablage.vorlage_finden(db, "fachprofil")
            generate_fachprofil_docx(
                profile, stelle, firma, stellenbeschreibung,
                projekte_anzahl, path,
                vorlage=_vorlage, befund=vorlagen_befund,
            )
        else:
            # format == 'pdf': generiert DOCX als Zwischenstufe
            from ..export import generate_fachprofil_pdf
            actual = generate_fachprofil_pdf(
                profile, stelle, firma, stellenbeschreibung,
                projekte_anzahl, path,
            )
            path = actual

        # Stellenbeschreibung in DB speichern (analog #172)
        if stellenbeschreibung:
            _auto_save_job_description(db, firma, stelle, stellenbeschreibung)

        return {
            # Leer heisst: dieser Zweig hat kein DOCX gebaut (PDF, MD, TXT).
            # `None` ist hier "nicht anwendbar", nicht "keine Vorlage" —
            # der Unterschied steht im Befund selbst (#989).
            "vorlage": vorlagen_befund or None,
            "status": "erstellt",
            "datei": str(path),
            "format": format,
            "projekte_anzahl_genutzt": projekte_anzahl,
            "projekte_im_dokument": min(max(0, projekte_anzahl), sum(len(p.get("projects") or [])
                                                                     for p in profile.get("positions") or [])),
            "nachricht": (
                f"Fachprofil & Referenzprojekte für '{stelle}' bei {firma} "
                f"als {format.upper()} exportiert: {path.name}. "
                "Top-Projekte wurden nach Stellen-Relevanz priorisiert. "
                "Bei DOCX bitte vor dem Versenden manuell prüfen "
                "(Layout, Formulierungen). " + ablage.ziel_hinweis(db, path)
            ),
            "ordner": str(export_dir),
        }

    @mcp.tool()
    def anschreiben_exportieren(
        text: str,
        stelle: str,
        firma: str,
        format: str = "docx",
        stellenbeschreibung: str = ""
    ) -> dict:
        """Exportiert ein Anschreiben als DOCX (Default), PDF, Markdown oder TXT-Datei.

        Nimmt den fertigen Anschreiben-Text und erzeugt ein formatiertes Dokument
        mit Absender, Datum, Betreffzeile und Text.

        Default ist DOCX, weil ein direkt generiertes PDF typischerweise an Schrift,
        Layout und Formulierung als KI-generiert erkennbar ist. DOCX erlaubt das
        manuelle Nachbearbeiten im eigenen Template vor dem Versand.

        Args:
            text: Der vollständige Anschreiben-Text (Absätze mit Leerzeilen trennen)
            stelle: Stellentitel (z.B. 'Software Architect')
            firma: Firmenname (z.B. 'TechCorp GmbH')
            format: 'docx' (empfohlen), 'pdf', 'md' (Markdown) oder 'txt' (Klartext)
            stellenbeschreibung: Optional — wird automatisch in der DB gespeichert (#172)
        """
        if not text.strip():
            return {"fehler": "Kein Anschreiben-Text angegeben. Nutze den Prompt 'bewerbung_schreiben' um einen Text zu erstellen."}

        profile = db.get_profile() or {}

        export_dir = ablage.ausgabe_ordner(db)
        vorlagen_befund: dict = {}
        firma_slug = ablage.dateiname_teil(firma, "bewerbung")

        if format == "docx":
            from ..export import generate_cover_letter_docx
            path = ablage.freier_pfad(export_dir, f"anschreiben_{firma_slug}.docx")
            _vorlage, _ = ablage.vorlage_finden(db, "anschreiben")
            generate_cover_letter_docx(profile, text, stelle, firma, path,
                                       vorlage=_vorlage,
                                       befund=vorlagen_befund)
        elif format == "pdf":
            from ..export import generate_cover_letter_pdf
            path = ablage.freier_pfad(export_dir, f"anschreiben_{firma_slug}.pdf")
            generate_cover_letter_pdf(profile, text, stelle, firma, path)
        elif format in ("md", "markdown"):
            path = ablage.freier_pfad(export_dir, f"anschreiben_{firma_slug}.md")
            from ..export import generate_cover_letter_text
            generate_cover_letter_text(profile, text, stelle, firma, path, markdown=True)
            format = "md"
        elif format in ("txt", "text"):
            path = ablage.freier_pfad(export_dir, f"anschreiben_{firma_slug}.txt")
            from ..export import generate_cover_letter_text
            generate_cover_letter_text(profile, text, stelle, firma, path, markdown=False)
            format = "txt"
        else:
            return {"fehler": "Format muss 'pdf', 'docx', 'md' oder 'txt' sein."}

        # #172: Stellenbeschreibung automatisch speichern
        if stellenbeschreibung:
            _auto_save_job_description(db, firma, stelle, stellenbeschreibung)

        # #734: Anschreiben automatisch im Stilarchiv ablegen (letzte
        # Version gewinnt) — damit stil_auswertung()/stilarchiv_kontext()
        # echte Daten haben, ohne dass der manuelle Schritt vergessen wird.
        _stil_vid = _auto_save_stilarchiv(db, "cover_letter", text, firma, stelle)

        result = {
            "vorlage": vorlagen_befund or None,
            "status": "erstellt",
            "datei": str(path),
            "format": format,
            "ordner": str(export_dir),
            "nachricht": f"Anschreiben für {stelle} bei {firma} als "
                         f"{format.upper()} exportiert: {path.name}. "
                         + ablage.ziel_hinweis(db, path)
        }
        if _stil_vid:
            result["stilarchiv_version_id"] = _stil_vid
            result["nachricht"] += " Im Stilarchiv abgelegt (#734)."
        if format == "pdf":
            result["empfehlung"] = (
                "DOCX ist für Bewerbungen in der Regel besser geeignet: "
                "DOCX manuell im eigenen Template nachbearbeiten und erst dann als PDF speichern. "
                "Direkt generierte PDFs wirken häufig KI-generiert."
            )
        return result

    @mcp.tool()
    def profil_report_exportieren(
        format: str = "pdf",
        bereiche: str = ""
    ) -> dict:
        """Exportiert einen Profil-Report: persönliche Daten, Berufserfahrung mit Projekten, Skills, Ausbildung, Dokumente.

        Args:
            format: 'pdf' (Standard) oder 'docx'.
            bereiche: Auswahl, kommagetrennt: persoenlich,positionen,skills,ausbildung,dokumente (leer = alle).
        """
        profile = db.get_profile()
        if not profile:
            return kein_profil("einen Profilbericht exportieren")
        format = (format or "pdf").strip().lower()
        if format not in ("pdf", "docx"):
            return {"fehler": "format muss 'pdf' oder 'docx' sein."}
        gefiltert, enthalten, unbekannt = profil_bereiche_filtern(profile, bereiche)
        if unbekannt:
            return {"fehler": f"Unbekannte Bereiche: {', '.join(unbekannt)}.", "erlaubt": list(PROFIL_BEREICHE)}

        export_dir = ablage.ausgabe_ordner(db)
        vorlagen_befund: dict = {}
        name_slug = ablage.dateiname_teil(profile.get("name"), "profil")
        path = ablage.freier_pfad(export_dir, f"profil_report_{name_slug}.{format}")
        dokumente = gefiltert.get("documents") if "dokumente" in enthalten else None
        if format == "pdf":
            from ..export import generate_cv_pdf
            generate_cv_pdf(gefiltert, path, dokumente=dokumente)
        else:
            from ..export import generate_cv_docx
            _vorlage, _ = ablage.vorlage_finden(db, "lebenslauf")
            generate_cv_docx(gefiltert, path, vorlage=_vorlage, befund=vorlagen_befund, dokumente=dokumente)
        namen = ", ".join(PROFIL_BEREICHE[b] for b in enthalten)
        return {
            # Leer heisst: dieser Zweig hat kein DOCX gebaut (PDF, MD, TXT).
            # `None` ist hier "nicht anwendbar", nicht "keine Vorlage" —
            # der Unterschied steht im Befund selbst (#989).
            "vorlage": vorlagen_befund or None,
            "status": "erstellt",
            "datei": str(path),
            "format": format,
            "bereiche": enthalten,
            "ordner": str(export_dir),
            "nachricht": f"Profil-Report als {format.upper()} exportiert: {path.name}. "
                         + ablage.ziel_hinweis(db, path) + f" Enthält: {namen}."
        }

    @mcp.tool()
    def bewerbungsbericht_exportieren(
        format: str = "pdf",
        zeitraum_von: str = "",
        zeitraum_bis: str = "",
        art: str = ""
    ) -> dict:
        """Bewerbungsbericht: Auswertung (PDF), Nachweis fürs Amt oder Excel.

        Ohne art: die Auswertung, mit format='excel' die Tabelle.

        Args:
            format: 'pdf' (Standard) oder 'excel'
            zeitraum_von: Optional: Start-Datum (YYYY-MM-DD)
            zeitraum_bis: Optional: End-Datum (YYYY-MM-DD)
            art: 'auswertung', 'nachweis' (fürs Amt) oder 'bericht' (alter Gesamtbericht)
        """
        # #798: ohne art dasselbe wie der Knopf der Statistik-Seite; Excel bleibt der Tabellenweg.
        if not art:
            art = "bericht" if format in ("excel", "xlsx") else "auswertung"
        if art not in ("bericht", "nachweis", "auswertung"):
            return {"status": "fehler",
                    "nachricht": "art ist 'bericht', 'nachweis' oder 'auswertung'."}
        if art == "auswertung":
            from ..services import bericht as _bericht
            export_dir = ablage.ausgabe_ordner(db)
            name_slug = ablage.dateiname_teil((db.get_profile() or {}).get("name") or "profil")
            path = ablage.freier_pfad(export_dir, f"auswertung_{name_slug}.pdf")
            inhalt = _bericht.auswertung_erzeugen(db, path, zeitraum_von, zeitraum_bis)
            return {
                "status": "erstellt", "art": "auswertung", "datei": str(path), "format": "pdf",
                "bewerbungen": len(inhalt["bewerbungen"]), "ordner": str(export_dir),
                "nachricht": f"Auswertung exportiert: {path.name}. " + ablage.ziel_hinweis(db, path)
                             + " Den alten Gesamtbericht gibt es mit art='bericht'.",
            }
        if art == "nachweis":
            from ..services import bericht as _bericht
            export_dir = ablage.ausgabe_ordner(db)
            name_slug = ablage.dateiname_teil((db.get_profile() or {}).get("name") or "profil")
            path = ablage.freier_pfad(export_dir, f"nachweis_{name_slug}.pdf")
            inhalt = _bericht.nachweis_erzeugen(db, path, zeitraum_von, zeitraum_bis)
            return {
                "status": "erstellt", "art": "nachweis", "datei": str(path), "format": "pdf",
                "bewerbungen": len(inhalt["bewerbungen"]), "ordner": str(export_dir),
                "nachricht": f"Nachweis der Bewerbungsbemühungen exportiert: {path.name}. "
                             + ablage.ziel_hinweis(db, path),
            }
        # #1111: derselbe Weg wie der Knopf im Dashboard — Einstellungen,
        # Taetigkeitsbericht und Beginn der PBP-Nutzung inklusive.
        from ..services import bericht as _bericht
        profile = db.get_profile()
        export_dir = ablage.ausgabe_ordner(db)
        vorlagen_befund: dict = {}
        name_slug = ablage.dateiname_teil(profile.get("name") if profile else "", "bericht")
        endung = "xlsx" if format == "excel" else "pdf"
        path = ablage.freier_pfad(export_dir, f"bewerbungsbericht_{name_slug}.{endung}")
        report_data = _bericht.erzeugen(db, path, format, zeitraum_von, zeitraum_bis)

        return {
            # Leer heisst: dieser Zweig hat kein DOCX gebaut (PDF, MD, TXT).
            # `None` ist hier "nicht anwendbar", nicht "keine Vorlage" —
            # der Unterschied steht im Befund selbst (#989).
            "vorlage": vorlagen_befund or None,
            "status": "erstellt",
            "datei": str(path),
            "format": format,
            "bewerbungen": len(report_data.get("applications", [])),
            "ordner": str(export_dir),
            "nachricht": f"Bewerbungsbericht als {format.upper()} exportiert: "
                         f"{path.name}. " + ablage.ziel_hinweis(db, path)
        }

    @mcp.tool()
    def lebenslauf_bewerten(
        stelle: str,
        firma: str,
        stellenbeschreibung: str = "",
        gewicht_personalberater: float = 0.33,
        gewicht_ats: float = 0.34,
        gewicht_recruiter: float = 0.33
    ) -> dict:
        """Bewertet den Lebenslauf aus 3 Experten-Perspektiven für eine bestimmte Stelle.

        Analysiert wie der CV auf einen Personalberater, ein ATS-System und einen
        HR-Recruiter wirkt. Gibt Score (0-100) pro Perspektive und konkrete
        Verbesserungsvorschläge zurück. Die Gewichtung der Perspektiven ist einstellbar.

        Auch findbar als: CV bewerten, Lebenslauf analysieren, CV check, resume review,
        3-Perspektiven-Analyse, Personalberater, ATS, Recruiter.

        Args:
            stelle: Stellentitel (z.B. 'Software Architect')
            firma: Firmenname (z.B. 'TechCorp GmbH')
            stellenbeschreibung: Stellenbeschreibung für präzise Analyse
            gewicht_personalberater: Gewicht Personalberater-Perspektive (0.0-1.0, Standard 0.33)
            gewicht_ats: Gewicht ATS-Perspektive (0.0-1.0, Standard 0.34)
            gewicht_recruiter: Gewicht Recruiter-Perspektive (0.0-1.0, Standard 0.33)
        """
        profile = db.get_profile()
        if not profile:
            return kein_profil("deinen Lebenslauf bewerten")

        from ..export import analyse_cv_perspectives

        # Normalize weights
        total = gewicht_personalberater + gewicht_ats + gewicht_recruiter
        if total <= 0:
            total = 1.0
        weights = {
            "personalberater": gewicht_personalberater / total,
            "ats": gewicht_ats / total,
            "recruiter": gewicht_recruiter / total,
        }

        analysis = analyse_cv_perspectives(profile, stelle, stellenbeschreibung or stelle, weights,
                                          firma=firma)

        return {
            "status": "analysiert",
            "stelle": stelle,
            "firma": firma,
            **analysis,
            "naechster_schritt": "Nutze lebenslauf_angepasst_exportieren() um den optimierten CV zu erstellen. "
                                 "Oder passe dein Profil basierend auf den Empfehlungen an."
        }

    @mcp.tool()
    def ablage_ordner(art: str = "", pfad: str = "") -> dict:
        """Wohin PBP schreibt und woher es die Vorlage nimmt (#973).

        Ohne Argumente: zeigt beide Ordner und was daraus folgt.

        Args:
            art: 'ausgabe' (wohin erzeugte Dateien gehen) oder
                'vorlagen' (wo deine DOCX-Vorlagen liegen).
            pfad: der vollständige Ordnerpfad. '-' löscht die
                Einstellung und stellt das bisherige Verhalten wieder her.

        **Ausgabe-Ordner:** ist er gesetzt, landen Lebenslauf,
        Anschreiben, Fachprofil, Berichte und Profil-Sicherungen direkt
        dort statt im Datenordner von PBP. Kein Umkopieren mehr.

        **Vorlagen-Ordner:** liegt dort eine `lebenslauf.docx`,
        `anschreiben.docx` oder `fachprofil.docx`, baut PBP das Dokument
        AUF DIESER GRUNDLAGE — Schriften, Ränder sowie Kopf- und
        Fusszeilen bleiben deine. Fehlt eine Datei, gilt für sie das
        eingebaute Layout.

        Ein Pfad, den es nicht gibt, wird ABGEWIESEN und nicht
        gespeichert: eine Einstellung, an die man glaubt und die nichts
        tut, ist schlimmer als keine.
        """
        wahl = (art or "").strip().lower()
        if not wahl:
            return ablage.uebersicht(db)
        if wahl not in ablage.ARTEN:
            return {
                "fehler": "art muss 'ausgabe' oder 'vorlagen' sein "
                          "(oder leer bleiben zum Anzeigen).",
                "aktueller_stand": ablage.uebersicht(db),
            }
        # „-“ heisst „zurücksetzen“ — die Regel steht in ablage.ordner_setzen, damit der Weg über das Dashboard dieselbe hat (#1173)
        return ablage.ordner_setzen(db, wahl, (pfad or "").strip())

    @mcp.tool()
    def dokument_regeln_pruefen(pfad: str = "") -> dict:
        """Prüft ein erzeugtes Dokument gegen die Versand-Regeln (#1006).

        Args:
            pfad: DOCX-Datei. Leer = die zuletzt geaenderte DOCX-Datei im
                Ausgabe-Ordner — also im Normalfall genau das, was gerade
                erzeugt wurde.

        Geprüft wird das ERGEBNIS, nicht der Quelltext: Platzhalter im
        Text (`None`, `null`), Gedankenstriche als Satzzeichen,
        umschriebene Umlaute und dritte Person im Kurzprofil.

        Zwei Dinge, die das Werkzeug bewusst NICHT tut: es schreibt keine
        Prosa um (aus "Er verfügt über" wird maschinell kein guter
        Satz), und es meldet einen Bis-Strich zwischen zwei Datumsangaben
        nicht als Fehler — der ist typografisch richtig. Ein Prüfer, der
        bei korrektem Ergebnis Alarm gibt, wird nach dem zweiten Mal
        ignoriert.

        Auch für eigene Vorlagen nutzbar: `pfad` auf die Vorlage zeigen
        lassen, dann sagt PBP, was an ihr den Regeln widerspricht.
        """
        from pathlib import Path
        from ..services import dokument_regeln

        ziel = (pfad or "").strip().strip('"')
        if not ziel:
            ordner = ablage.ausgabe_ordner(db)
            kandidaten = sorted(
                (p for p in ordner.glob("*.docx") if p.is_file()),
                key=lambda p: p.stat().st_mtime, reverse=True)
            if not kandidaten:
                return {
                    "status": "nichts_zu_pruefen",
                    "ordner": str(ordner),
                    "hinweis": "Im Ausgabe-Ordner liegt keine DOCX-Datei. "
                               "Erzeuge zuerst eine (lebenslauf_exportieren) "
                               "oder gib einen Pfad an.",
                }
            ziel = str(kandidaten[0])

        ergebnis = dokument_regeln.pruefe_docx(Path(ziel))
        if "fehler" in ergebnis:
            return ergebnis
        if ergebnis["sauber"]:
            ergebnis["hinweis"] = (
                "Keine Regelverstösse gefunden — das Dokument ist ohne "
                "Nachformatierung versandfähig.")
        else:
            hart = [b for b in ergebnis["befunde"] if not b.get("weich")]
            ergebnis["hinweis"] = (
                f"{len(hart)} Befund(e), die vor dem Versand gehören. "
                "Regel 8 (dritte Person) betrifft deinen Profiltext und "
                "wird bewusst nicht automatisch umgeschrieben.")
        return ergebnis

