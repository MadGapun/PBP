"""PDF/DOCX Export Module for Bewerbungs-Assistent.

Generates professional CVs and cover letters in PDF and DOCX format.
Uses fpdf2 for PDF (pure Python, no system deps) and python-docx for DOCX.
"""

import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

from .services import dokument_regeln as dr
from .services import uhr
from .services import pdf_schrift
from .services.profile_service import offene_einschaetzungen, stufe_heute

logger = logging.getLogger("bewerbungs_assistent.export")


def _stationsart_text(wert):
    """Anstellungsart fuer den Lebenslauf: die Vorgabe bleibt unsichtbar (#1374)."""
    from .services import stationsart
    if str(wert or "").strip().lower() in ("", "festanstellung"):
        return ""
    return stationsart.bezeichnung(wert)


def _project_display_name(proj: dict) -> str:
    """Return project name, anonymizing customer_name if is_confidential (#246)."""
    name = proj.get("name", "")
    customer = proj.get("customer_name", "")
    if customer and proj.get("is_confidential"):
        return f"{name} (Kunde: [vertraulich])"
    if customer:
        return f"{name} (Kunde: {customer})"
    return name


def _project_date_range(proj: dict) -> str:
    """Return formatted date range for a project (#442)."""
    s = proj.get("start_date", "")
    e = proj.get("end_date", "")
    if s or e:
        return f" [{s or '?'} – {e or 'heute'}]"
    return ""


def _parse_date_ym(date_str: str) -> Optional[tuple]:
    """Parse a date string to (year, month) tuple for overlap detection."""
    if not date_str:
        return None
    date_str = str(date_str).strip()[:10]
    try:
        if len(date_str) >= 7:
            parts = date_str.split("-")
            return (int(parts[0]), int(parts[1]))
        if len(date_str) == 4:
            return (int(date_str), 1)
    except (ValueError, IndexError):
        pass
    return None


def detect_position_overlaps(positions: list) -> dict:
    """Detect temporal overlaps between positions.

    Returns a dict mapping position index to list of overlapping position indices.
    """
    overlaps = {}
    parsed = []
    now_ym = (datetime.now().year, datetime.now().month)

    for pos in positions:
        start = _parse_date_ym(pos.get("start_date"))
        end = _parse_date_ym(pos.get("end_date"))
        if pos.get("is_current"):
            end = now_ym
        parsed.append((start, end))

    for i in range(len(parsed)):
        s_i, e_i = parsed[i]
        if s_i is None:
            continue
        if e_i is None:
            e_i = now_ym
        for j in range(i + 1, len(parsed)):
            s_j, e_j = parsed[j]
            if s_j is None:
                continue
            if e_j is None:
                e_j = now_ym
            # Check overlap: start_i <= end_j AND start_j <= end_i
            if s_i <= e_j and s_j <= e_i:
                overlaps.setdefault(i, []).append(j)
                overlaps.setdefault(j, []).append(i)

    return overlaps


def _overlap_hint(pos_index: int, positions: list, overlaps: dict) -> str:
    """Generate a hint string for a position with overlaps."""
    if pos_index not in overlaps:
        return ""
    partner_indices = overlaps[pos_index]
    partners = []
    for idx in partner_indices:
        if idx < len(positions):
            name = positions[idx].get("company") or positions[idx].get("title", "")
            partners.append(name)
    if not partners:
        return ""
    return f"(parallel zu {', '.join(partners)})"


# Stile, die die Erzeuger benutzen. Fehlt einer in einer fremden
# Vorlage, wird er ANGELEGT statt die Vorlage abzulehnen: eine Vorlage,
# die nur "List Bullet" nicht kennt, ist immer noch die richtige
# Grundlage — und ein Absturz mitten im Export waere die schlechteste
# aller Antworten.
VORLAGEN_STILE = ("Heading 1", "Heading 2", "Heading 3", "List Bullet")


def neues_dokument(vorlage=None):
    """Ein leeres DOCX — auf Wunsch auf Grundlage einer Vorlage (#973).

    Gibt `(Document, befund)` zurueck. Der Befund unterscheidet vier
    Faelle, weil sie verschiedene naechste Schritte verlangen (#989):
    `ohne_vorlage`, `verwendet`, `nicht_lesbar`, `stile_ergaenzt`.

    Aus der Vorlage wird der INHALT entfernt und alles andere behalten:
    Schriften, Formatvorlagen, Seitenraender sowie Kopf- und Fusszeilen
    haengen am Abschnitt bzw. am Stil-Teil der Datei und ueberleben das
    Leeren des Rumpfs. Genau deshalb ist "Vorlage" hier eine echte
    Vorlage und keine Datei, an die etwas angehaengt wird.
    """
    from docx import Document

    if vorlage is None:
        return Document(), {"vorlage": "ohne_vorlage"}

    pfad = Path(vorlage)
    try:
        doc = Document(str(pfad))
    except Exception as exc:
        return Document(), {
            "vorlage": "nicht_lesbar",
            "datei": pfad.name,
            "grund": str(exc)[:200],
            "hinweis": "Die Vorlage liess sich nicht öffnen — PBP hat das "
                       "eingebaute Layout genommen. Ist es wirklich eine "
                       "DOCX-Datei (kein DOC, kein PDF, nicht passwort"
                       "geschützt)?",
        }

    _rumpf_leeren(doc)
    ergaenzt = _stile_sicherstellen(doc)
    befund = {"vorlage": "verwendet", "datei": pfad.name}
    if ergaenzt:
        befund["vorlage"] = "stile_ergaenzt"
        befund["ergaenzte_stile"] = ergaenzt
        befund["hinweis"] = (
            "Deine Vorlage kennt diese Formatvorlagen nicht: "
            + ", ".join(ergaenzt)
            + ". PBP hat sie im Standardformat angelegt — der Rest kommt "
              "aus deiner Vorlage.")
    return doc, befund


def _rumpf_leeren(doc) -> None:
    """Inhalt raus, Abschnittseigenschaften drin lassen.

    Das abschliessende `sectPr` traegt Seitengroesse, Raender und die
    Verweise auf Kopf- und Fusszeilen. Wird es mitgeloescht, faellt das
    Dokument auf Word-Vorgaben zurueck — und die Vorlage haette nichts
    bewirkt ausser Arbeit.
    """
    rumpf = doc.element.body
    for kind in list(rumpf):
        if kind.tag.endswith("}sectPr"):
            continue
        rumpf.remove(kind)


def _stile_sicherstellen(doc) -> list:
    """Fehlende Formatvorlagen anlegen. Liefert die Namen zurueck."""
    from docx.enum.style import WD_STYLE_TYPE

    vorhanden = {s.name for s in doc.styles}
    ergaenzt = []
    for name in VORLAGEN_STILE:
        if name in vorhanden:
            continue
        try:
            doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
            ergaenzt.append(name)
        except Exception:
            # Konnte nicht angelegt werden — dann faellt der Aufrufer auf
            # den Standardabsatz zurueck, statt hier abzubrechen.
            ergaenzt.append(name)
    return ergaenzt


def dokumente_zeilen(dokumente) -> list:
    """Die Dokumente eines Profil-Reports als Zeilen (#1340): Dateiname, Art, verknuepfte Bewerbung."""
    zeilen = []
    for d in dokumente or []:
        bewerbung = dr.zeile(d.get("app_title"), d.get("app_company"), trenner=" bei ")
        zeilen.append(dr.zeile(d.get("filename"), d.get("doc_type"), f"zu {bewerbung}" if bewerbung else ""))
    return [z for z in zeilen if z]


def generate_cv_docx(profile: dict, output_path: Path,
                     vorlage=None, befund: Optional[dict] = None,
                     dokumente: Optional[list] = None) -> Path:
    """Generate a professional CV as Word document.

    `dokumente`: nur fuer den Profil-Report (#1340) — dann folgt ein Abschnitt „Dokumente“."""
    from docx import Document
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    doc, _vorlage = neues_dokument(vorlage)
    if befund is not None:
        befund.update(_vorlage)
    if _vorlage["vorlage"] == "ohne_vorlage":
        # Mit Vorlage NICHT ueberschreiben: Schrift und Groesse sind
        # genau das, wofuer der Mensch die Vorlage hinterlegt hat.
        style = doc.styles["Normal"]
        style.font.name = "Calibri"
        style.font.size = Pt(10)

    # Header
    heading = doc.add_heading(profile.get("name", "Lebenslauf"), level=0)
    heading.alignment = WD_ALIGN_PARAGRAPH.CENTER

    # Contact — #1006: jeder Wert durch dr.text(). `profile.get("x", "")`
    # liefert bei einer NULL-Spalte `None`, nicht den Vorgabewert; genau
    # so kam viermal "None" in einen echten Lebenslauf.
    anschrift = dr.zeile(
        dr.zeile(dr.text(profile.get("address")),
                 dr.zeile(dr.text(profile.get("plz")),
                          dr.text(profile.get("city")), trenner=" "),
                 trenner=" "),
        trenner=" ")
    kopfzeile = dr.zeile(profile.get("email"), profile.get("phone"), anschrift)
    if kopfzeile:
        p = doc.add_paragraph(kopfzeile)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER

    # Summary
    kurzprofil = dr.fliesstext(profile.get("summary"))
    if kurzprofil:
        doc.add_heading("Profil", level=1)
        doc.add_paragraph(kurzprofil)

    # Work experience
    positions = profile.get("positions", [])
    if positions:
        doc.add_heading("Berufserfahrung", level=1)
        overlaps = detect_position_overlaps(positions)
        # #1006 Regel 4: aktuelle Taetigkeit oben. Vorher lief die
        # Schleife in Speicherreihenfolge — der gemeldete Lebenslauf
        # begann mit einer Station aus 2005.
        geordnet = dr.absteigend(positions)
        for pos_idx, pos in enumerate(geordnet):
            period = dr.zeitraum(pos.get("start_date"), pos.get("end_date"),
                                 bool(pos.get("is_current")))
            hint = _overlap_hint(positions.index(pos) if pos in positions
                                 else pos_idx, positions, overlaps)
            if hint:
                period += f"  {hint}"
            emp_type = dr.text(_stationsart_text(pos.get("employment_type")))
            type_str = f" ({emp_type})" if emp_type and emp_type != "festanstellung" else ""

            p = doc.add_paragraph()
            run = p.add_run(dr.zeile(dr.text(pos.get("title")),
                                     dr.text(pos.get("company")),
                                     trenner=" bei ") + type_str)
            run.bold = True
            run.font.size = Pt(11)

            kopf = dr.zeile(period, dr.text(pos.get("location")))
            if kopf:
                doc.add_paragraph(kopf)

            for etikett, feld in (("Aufgaben", "tasks"),
                                  ("Erfolge", "achievements"),
                                  ("Technologien", "technologies")):
                inhalt = dr.fliesstext(pos.get(feld))
                if inhalt:
                    doc.add_paragraph(f"{etikett}: {inhalt}")

            for proj in dr.projekte(pos.get("projects", [])):
                p = doc.add_paragraph()
                run = p.add_run(f"Projekt: {_project_display_name(proj)}{_project_date_range(proj)}")
                run.bold = True
                if proj.get("role"):
                    p.add_run(f" ({proj['role']})")
                if proj.get("result"):
                    doc.add_paragraph(f"Ergebnis: {proj['result']}", style="List Bullet")

    # Education
    education = profile.get("education", [])
    if education:
        doc.add_heading("Ausbildung", level=1)
        # #1006: hier standen die vier gemeldeten "None". `edu.get(k, "")`
        # gibt bei NULL-Spalten den gespeicherten None zurueck, nicht "".
        for edu in dr.absteigend(education):
            abschluss = dr.zeile(edu.get("degree"), edu.get("field_of_study"),
                                 trenner=" ")
            institut = dr.text(edu.get("institution"))
            p = doc.add_paragraph()
            run = p.add_run(abschluss or institut)
            run.bold = True
            note = dr.text(edu.get("grade"))
            unterzeile = dr.zeile(
                institut if abschluss else "",
                dr.zeitraum(edu.get("start_date"), edu.get("end_date")),
                f"Note: {note}" if note else "")
            if unterzeile:
                doc.add_paragraph(unterzeile)

    # Skills
    skills = profile.get("skills", [])
    if skills:
        doc.add_heading("Kompetenzen", level=1)
        # #1006 Regel 6+7: thematisch gruppiert, begrenzt, ohne
        # Satzfragmente aus der Dokumentenextraktion.
        for bezeichnung, namen in dr.kompetenzen(skills):
            doc.add_paragraph(f"{bezeichnung}: {', '.join(namen)}")

    if dokumente_zeilen(dokumente):
        doc.add_heading("Dokumente", level=1)
        for zeile in dokumente_zeilen(dokumente):
            doc.add_paragraph(zeile)

    doc.save(str(output_path))
    logger.info("CV DOCX generated: %s", output_path)
    return output_path


def _setup_ats_styles(doc):
    """Configure ATS-compliant styles (#174).

    Rules: Calibri font, no tables, Heading hierarchy, generous spacing.
    Color: #1F4E79 for headings only.
    """
    from docx.shared import Pt, RGBColor, Cm
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    # Normal style
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(10)
    style.font.color.rgb = RGBColor(0x33, 0x33, 0x33)
    style.paragraph_format.space_after = Pt(4)

    # Heading 1 — Section headers (Profil, Berufserfahrung, etc.)
    h1 = doc.styles["Heading 1"]
    h1.font.name = "Calibri"
    h1.font.size = Pt(14)
    h1.font.bold = True
    h1.font.color.rgb = RGBColor(0x1F, 0x4E, 0x79)
    h1.paragraph_format.space_before = Pt(18)
    h1.paragraph_format.space_after = Pt(6)

    # Heading 3 — Company/Position subheadings
    h3 = doc.styles["Heading 3"]
    h3.font.name = "Calibri"
    h3.font.size = Pt(11)
    h3.font.bold = True
    h3.font.color.rgb = RGBColor(0x1F, 0x4E, 0x79)
    h3.paragraph_format.space_before = Pt(10)
    h3.paragraph_format.space_after = Pt(2)


def _add_section_line(doc):
    """Add a thin colored line under section headings."""
    from docx.shared import Pt, RGBColor
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(4)
    run = p.add_run("_" * 80)
    run.font.size = Pt(2)
    run.font.color.rgb = RGBColor(0x1F, 0x4E, 0x79)


def generate_tailored_cv_docx(
    profile: dict, job_title: str, job_description: str, output_path: Path,
    vorlage=None, befund: Optional[dict] = None,
) -> Path:
    """Generate an ATS-compliant CV tailored for a specific job (#174).

    Design rules:
    - Font: Calibri (ATS standard)
    - NO tables anywhere — bullet lists only
    - NO columns, text boxes, or shapes
    - Heading hierarchy: H1 for sections, H3 for companies
    - Color: #1F4E79 for headings only, rest black/grey
    - Generous white space
    - Page 1: Large name header with subtitle + contact
    - Page 2+: Compact header with name
    """
    from docx import Document
    from docx.shared import Pt, RGBColor, Cm
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    # Determine relevant keywords from job
    job_text = f"{job_title} {job_description}".lower()
    job_keywords = set(w for w in job_text.split() if len(w) > 3)

    doc, _vorlage = neues_dokument(vorlage)
    if befund is not None:
        befund.update(_vorlage)
    if _vorlage["vorlage"] == "ohne_vorlage":
        # Die ATS-Stile ueberschreiben Normal und die Ueberschriften.
        # Mit Vorlage waere das ihr Ende — dann gilt das Layout des
        # Menschen. Die ATS-Regeln, auf die es wirklich ankommt, bleiben
        # ohnehin: keine Tabellen, keine Spalten, klare Hierarchie.
        _setup_ats_styles(doc)

    # === PAGE 1 HEADER: Large name ===
    name = profile.get("name", "Lebenslauf")
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    run = p.add_run(name)
    run.font.size = Pt(24)
    run.font.bold = True
    run.font.color.rgb = RGBColor(0x1F, 0x4E, 0x79)
    run.font.name = "Calibri"

    # Subtitle: target position
    p2 = doc.add_paragraph()
    run2 = p2.add_run(job_title)
    run2.font.size = Pt(12)
    run2.font.color.rgb = RGBColor(0x66, 0x66, 0x66)
    run2.font.name = "Calibri"

    # Contact info as bullet list (not centered, ATS-friendly)
    contact_parts = []
    if profile.get("email"):
        contact_parts.append(profile["email"])
    if profile.get("phone"):
        contact_parts.append(profile["phone"])
    if profile.get("city"):
        addr = dr.zeile(
            dr.text(profile.get("address")),
            dr.zeile(dr.text(profile.get("plz")), dr.text(profile.get("city")),
                     trenner=" "),
            trenner=" ")
        contact_parts.append(addr.strip())
    if contact_parts:
        p3 = doc.add_paragraph()
        p3.paragraph_format.space_before = Pt(4)
        run3 = p3.add_run(" | ".join(contact_parts))
        run3.font.size = Pt(9)
        run3.font.color.rgb = RGBColor(0x66, 0x66, 0x66)

    # === PROFIL ===
    doc.add_heading("Profil", level=1)
    _add_section_line(doc)
    summary = profile.get("summary", "")
    if summary:
        doc.add_paragraph(summary)

    # Strengths as bullet list if available
    prefs = profile.get("preferences", {})
    if isinstance(prefs, str):
        import json
        try:
            prefs = json.loads(prefs)
        except Exception:
            prefs = {}
    staerken = prefs.get("staerken") or prefs.get("strengths")
    if isinstance(staerken, list) and staerken:
        for s in staerken[:5]:
            doc.add_paragraph(s, style="List Bullet")

    # === KERNKOMPETENZEN (as Kategorie: Werte bullets, NO tables!) ===
    skills = profile.get("skills", [])
    if skills:
        doc.add_heading("Kernkompetenzen", level=1)
        _add_section_line(doc)

        def skill_relevance(s):
            name_lower = s.get("name", "").lower()
            if name_lower in job_text:
                return 0
            if any(kw in name_lower or name_lower in kw for kw in job_keywords):
                return 1
            return 2

        by_cat = {}
        for s in skills:
            by_cat.setdefault(s.get("category", "sonstige"), []).append(s)

        cat_labels = {
            "fachlich": "Fachlich", "methodisch": "Methodisch",
            "soft_skill": "Soft Skills", "sprache": "Sprachen",
            "tool": "Tools & Software", "zertifizierung": "Zertifizierungen",
            "fuehrung": "Führung",
        }

        def cat_relevance(cat_items):
            cat, items = cat_items
            return min((skill_relevance(s) for s in items), default=2)

        for cat, items in sorted(by_cat.items(), key=cat_relevance):
            label = cat_labels.get(cat, cat.capitalize())
            # #1264: nach dem heutigen Stand, nicht nach der Spitze (ein ruhender Skill rueckt nicht nach vorn)
            sorted_items = sorted(items, key=lambda s: (skill_relevance(s), -stufe_heute(s)))
            names = ", ".join(s["name"] for s in sorted_items)
            # Bullet format: "Kategorie: Wert1, Wert2, ..."
            p = doc.add_paragraph(style="List Bullet")
            run_label = p.add_run(f"{label}: ")
            run_label.bold = True
            run_label.font.size = Pt(10)
            run_values = p.add_run(names)
            run_values.font.size = Pt(10)

    # === BERUFSERFAHRUNG ===
    positions = profile.get("positions", [])
    if positions:
        doc.add_heading("Berufserfahrung", level=1)
        _add_section_line(doc)

        # #1384: die Stationen bleiben umgekehrt chronologisch, wie sie im
        # Profil stehen (neueste zuerst). Bis 1.8.5 sortierte die Zahl der
        # Suchwort-Treffer sie um: eine Station von 2012 stand vor der
        # aktuellen. Personaler lesen zeitlich; eine springende Reihenfolge
        # wirkt wie Verschleierung. Die Anpassung wirkt INNERHALB einer
        # Station (passende Aufgaben und Erfolge zuerst) und bei den
        # Kenntnissen.
        def zeilen_nach_treffern(text):
            zeilen = [z.strip().lstrip("- ") for z in (text or "").splitlines()]
            zeilen = [z for z in zeilen if z]
            return sorted(zeilen, key=lambda z: -sum(1 for kw in job_keywords if kw in z.lower()))

        sorted_positions = list(positions)
        overlaps = detect_position_overlaps(positions)
        pos_index_map = {id(p): i for i, p in enumerate(positions)}

        for pos in sorted_positions:
            orig_idx = pos_index_map.get(id(pos), -1)

            # H3: Company name
            company = pos.get("company", "")
            doc.add_heading(company, level=3)

            # Role + period as normal text
            end = "heute" if pos.get("is_current") else (pos.get("end_date") or "")
            period = dr.zeitraum(pos.get("start_date"), pos.get("end_date"),
                                 bool(pos.get("is_current")))
            hint = _overlap_hint(orig_idx, positions, overlaps) if orig_idx >= 0 else ""
            emp_type = _stationsart_text(pos.get("employment_type", ""))
            type_str = f" | {emp_type}" if emp_type and emp_type != "festanstellung" else ""
            _ort = dr.text(pos.get("location"))
            location_str = f" | {_ort}" if _ort else ""

            p = doc.add_paragraph()
            run_title = p.add_run(pos.get("title", ""))
            run_title.bold = True
            run_title.font.size = Pt(10)
            run_meta = p.add_run(f"\n{period}{location_str}{type_str}")
            run_meta.font.size = Pt(9)
            run_meta.font.color.rgb = RGBColor(0x66, 0x66, 0x66)
            if hint:
                run_hint = p.add_run(f"  {hint}")
                run_hint.font.size = Pt(8)
                run_hint.font.color.rgb = RGBColor(0x99, 0x99, 0x99)

            # Tasks as bullet points
            for task in zeilen_nach_treffern(pos.get("tasks")):
                doc.add_paragraph(task, style="List Bullet")

            # Achievements with arrow symbol for visual emphasis
            for ach in zeilen_nach_treffern(pos.get("achievements")):
                p = doc.add_paragraph(style="List Bullet")
                run = p.add_run(f"→ {ach}")
                run.bold = True
                run.font.size = Pt(10)

            # Technologies
            if pos.get("technologies"):
                p = doc.add_paragraph()
                run_lbl = p.add_run("Technologien: ")
                run_lbl.font.size = Pt(9)
                run_lbl.font.color.rgb = RGBColor(0x66, 0x66, 0x66)
                run_lbl.italic = True
                run_val = p.add_run(pos["technologies"])
                run_val.font.size = Pt(9)
                run_val.font.color.rgb = RGBColor(0x66, 0x66, 0x66)

            # Projects
            for proj in pos.get("projects", []):
                p = doc.add_paragraph(style="List Bullet")
                run = p.add_run(f"Projekt: {_project_display_name(proj)}{_project_date_range(proj)}")
                run.bold = True
                if proj.get("role"):
                    p.add_run(f" ({proj['role']})")
                if proj.get("result"):
                    p_res = doc.add_paragraph(style="List Bullet")
                    run_res = p_res.add_run(f"\u2192 {proj['result']}")
                    run_res.bold = True

    # === AUSBILDUNG ===
    education = profile.get("education", [])
    if education:
        doc.add_heading("Ausbildung", level=1)
        _add_section_line(doc)
        for edu in education:
            # #1006: hier stand dieselbe None-Falle wie in der
            # schlichten Fassung — `edu.get(k, "")` liefert bei einer
            # NULL-Spalte den gespeicherten None.
            degree = dr.zeile(edu.get("degree"), edu.get("field_of_study"),
                              trenner=" ")
            institution = dr.text(edu.get("institution"))
            period = dr.zeitraum(edu.get("start_date"), edu.get("end_date"))
            _note = dr.text(edu.get("grade"))
            grade = f" | Note: {_note}" if _note else ""

            p = doc.add_paragraph()
            if degree:
                run = p.add_run(degree)
                run.bold = True
                run.font.size = Pt(10)
                p.add_run(f"\n{institution}")
            else:
                run = p.add_run(institution)
                run.bold = True
            if period:
                run_meta = p.add_run(f" | {period}{grade}")
                run_meta.font.size = Pt(9)
                run_meta.font.color.rgb = RGBColor(0x66, 0x66, 0x66)

    # === FOOTER: Page numbers ===
    from docx.oxml.ns import qn
    section = doc.sections[0]
    footer = section.footer
    footer.is_linked_to_previous = False
    fp = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = fp.add_run()
    run.font.size = Pt(8)
    run.font.color.rgb = RGBColor(0x99, 0x99, 0x99)
    # Add page number field
    fld_xml = (
        '<w:fldSimple xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'w:instr=" PAGE "><w:r><w:t>1</w:t></w:r></w:fldSimple>'
    )
    try:
        from lxml import etree
        fp._p.append(etree.fromstring(fld_xml))
    except Exception:
        fp.add_run("  ")  # Fallback if lxml not available

    doc.save(str(output_path))
    logger.info("ATS-compliant tailored CV DOCX generated: %s", output_path)
    return output_path


def analyse_cv_perspectives(
    profile: dict, job_title: str, job_description: str,
    weights: dict = None, firma: str = ""
) -> dict:
    """Analyse CV-job fit from 3 professional perspectives.

    Perspectives: Personalberater, HR-Recruiter, ATS.
    Each scores 0-100. Combined score uses weights.
    Returns detailed analysis with recommendations.
    """
    import re

    weights = weights or {"personalberater": 0.33, "ats": 0.34, "recruiter": 0.33}
    job_text = f"{job_title} {job_description}".lower()
    job_words = set(w for w in re.findall(r'\b\w+\b', job_text) if len(w) > 2)
    # #1385: Gross-/Kleinschreibung der Anzeige und der Firmenname gehen an die
    # Auswertung der fehlenden Begriffe (Kürzel wie "AV" stehen nur gross da).
    job_text_orig = f"{job_title}\n{job_description}"

    skills = profile.get("skills", [])
    positions = profile.get("positions", [])
    education = profile.get("education", [])

    # --- PERSONALBERATER perspective ---
    pb = _score_personalberater(profile, skills, positions, job_text, job_words)

    # --- ATS perspective ---
    ats = _score_ats(profile, skills, positions, education, job_text, job_words,
                     job_text_orig=job_text_orig, firma=firma)

    # --- HR-RECRUITER perspective ---
    rec = _score_recruiter(profile, skills, positions, job_text, job_words)

    # Combined score
    combined = round(
        pb["score"] * weights.get("personalberater", 0.33)
        + ats["score"] * weights.get("ats", 0.34)
        + rec["score"] * weights.get("recruiter", 0.33)
    )

    return {
        "gesamtscore": combined,
        "gewichtung": {
            "personalberater": f"{weights.get('personalberater', 0.33) * 100:.0f}%",
            "ats": f"{weights.get('ats', 0.34) * 100:.0f}%",
            "recruiter": f"{weights.get('recruiter', 0.33) * 100:.0f}%",
        },
        "perspektiven": {
            "personalberater": pb,
            "ats": ats,
            "recruiter": rec,
        },
        "top_empfehlungen": _top_recommendations(pb, ats, rec),
    }


# -- Messbare Ergebnisse und Führung: je EINE Funktion (#1385) -------------
#
# Die drei Blickwinkel von `lebenslauf_bewerten` widersprachen sich: die
# Fachabteilung zählte "14 Projekte mit messbaren Ergebnissen", der ATS-Blick
# sagte "Keine messbaren Erfolge", weil er Zahlen nur in den Stationen suchte
# und "Mitarbeitende" nicht kannte. Und Führung wurde nur am Titel erkannt
# ("Fertigungsmeister" mit 26 Mitarbeitenden in drei Schichten galt als
# führungslos). Jede Frage hat jetzt eine Funktion, beide Blickwinkel rufen sie.

_ZAHL_MIT_EINHEIT = re.compile(
    r"\d+(?:[.,]\d+)?\s*(?:%|\u20ac|k\b|\+|prozent|euro|mio\.?|mrd\.?|"
    r"mitarbeitende[rn]?|mitarbeiter(?:innen|n)?|ma\b|personen|kolleg\w+|"
    r"projekte?n?|jahre?n?|monate?n?|wochen|tage?n?|stunden|standorte?n?|"
    r"l\u00e4nder|schichten|tonnen|st\u00fcck|linien|maschinen|anlagen)",
    re.IGNORECASE)

_PROJEKT_TEXTFELDER = ("description", "result", "action", "task", "situation")


def messbare_ergebnisse(positions) -> dict:
    """Wo im Lebenslauf messbare Ergebnisse stehen: Stationen UND Projekte.

    Rückgabe: `zahlen` (Fundstellen mit Zahl und Einheit),
    `projekte_mit_ergebnis` (Projekte mit eingetragenem Ergebnis),
    `projekte_gesamt`.
    """
    zahlen: list[str] = []
    mit_ergebnis = 0
    gesamt = 0
    for pos in positions or []:
        text = f"{pos.get('achievements') or ''} {pos.get('tasks') or ''}"
        zahlen += [m.group(0).strip() for m in _ZAHL_MIT_EINHEIT.finditer(text)]
        for proj in pos.get("projects") or []:
            gesamt += 1
            if (proj.get("result") or "").strip():
                mit_ergebnis += 1
            ptext = " ".join(str(proj.get(f) or "") for f in _PROJEKT_TEXTFELDER)
            zahlen += [m.group(0).strip() for m in _ZAHL_MIT_EINHEIT.finditer(ptext)]
    return {"zahlen": zahlen, "projekte_mit_ergebnis": mit_ergebnis,
            "projekte_gesamt": gesamt}


#: Titel, die Führung bedeuten, wenn ein Wort DAMIT ENDET oder so heisst.
_FUEHRUNG_ENDUNG = ("leiter", "leiterin", "leitung", "meister", "meisterin",
                    "vorarbeiter", "vorarbeiterin", "polier", "manager",
                    "managerin", "direktor", "direktorin", "vorstand",
                    "geschaeftsfuehrer", "gesch\u00e4ftsf\u00fchrer",
                    "gesch\u00e4ftsf\u00fchrerin")
_FUEHRUNG_WORT = frozenset({"lead", "head", "director", "principal", "vp",
                            "chief", "cto", "ceo", "coo", "cfo", "senior",
                            "architekt", "schichtf\u00fchrer", "schichtfuehrer",
                            "vorgesetzter", "teamlead"})
_FUEHRUNG_TEXT = re.compile(
    r"personalverantwortung|disziplinarisch|f\u00fchrungsverantwortung|"
    r"fuehrungsverantwortung|\bf\u00fchrung\b|\bfuehrung\b|"
    r"\b(?:leitete|f\u00fchrte|fuehrte)\b|\bleitung\s+(?:von|des|der|eines)\b|"
    r"\d+\s*(?:mitarbeitende[rn]?|mitarbeiter(?:innen|n)?|ma\b|personen|kolleg\w+)",
    re.IGNORECASE)


def fuehrung_erkennbar(positions) -> str:
    """Woran Führung im Lebenslauf zu erkennen ist ('' = nicht erkennbar).

    Aus dem Titel ODER aus Aufgaben, Erfolgen und Beschreibung
    (Personalverantwortung, "26 Mitarbeitende").
    """
    for pos in positions or []:
        titel = str(pos.get("title") or "").lower()
        for w in re.findall(r"[a-z\u00e4\u00f6\u00fc\u00df]+", titel):
            if w in _FUEHRUNG_WORT or w.endswith(_FUEHRUNG_ENDUNG):
                return f"Titel: {pos.get('title')}"
        text = " ".join(str(pos.get(f) or "") for f in ("tasks", "achievements", "description"))
        m = _FUEHRUNG_TEXT.search(text)
        if m:
            return f"Aufgaben: {m.group(0).strip()}"
    return ""


def fehlende_begriffe(profile: dict, job_text_orig: str, firma: str = "",
                      grenze: int = 15) -> list[str]:
    """Begriffe der Anzeige, die im Profil nicht belegt sind (#1385).

    Dieselbe Begriffslogik wie `skill_gap_analyse` (#1390): Begriffe zieht
    `stellen_skills.extrahiere_skills` aus der Anzeige (also keine Füllwörter
    wie "zwecke"), belegt wird gegen alles, was im Profil steht
    (`profil_begriffe`). Der Firmenname der Anzeige ist kein Begriff.
    """
    from .services.profil_begriffe import Profilbegriffe, normieren
    from .services.stellen_skills import extrahiere_skills, vokabular
    firmenwoerter = set(re.findall(r"[a-z0-9]+", normieren(firma)))
    belegt = Profilbegriffe(profile)
    erg: list[str] = []
    for begriff in extrahiere_skills(job_text_orig or "", vokabular(profil=profile)):
        woerter = re.findall(r"[a-z0-9]+", normieren(begriff))
        if not woerter or not belegt.ist_brauchbar(begriff):
            continue
        if firmenwoerter and all(w in firmenwoerter for w in woerter):
            continue
        if not belegt.ist_belegt(begriff) and begriff not in erg:
            erg.append(begriff)
    return erg[:grenze]


def _detect_career_gaps(positions, threshold_months=6):
    """Detect gaps longer than threshold_months between positions.

    Returns list of dicts with 'from' and 'to' date strings.
    """
    import re
    gaps = []
    dated = []
    for pos in positions:
        start = pos.get("start_date", "")
        end = pos.get("end_date", "")
        if not start:
            continue
        # Parse YYYY-MM or YYYY
        m_start = re.match(r"(\d{4})(?:-(\d{1,2}))?", start)
        if not m_start:
            continue
        s_year, s_month = int(m_start.group(1)), int(m_start.group(2) or 1)

        if pos.get("is_current") or not end:
            heute = uhr.heute()  # laufend: bis heute, nie bis zu einer festen Zahl (#1237)
            e_year, e_month = heute.year, heute.month
        else:
            m_end = re.match(r"(\d{4})(?:-(\d{1,2}))?", end)
            if not m_end:
                continue
            e_year, e_month = int(m_end.group(1)), int(m_end.group(2) or 12)

        dated.append({"start": s_year * 12 + s_month, "end": e_year * 12 + e_month,
                       "start_str": start, "end_str": end or "heute"})

    dated.sort(key=lambda x: x["start"])

    for i in range(1, len(dated)):
        gap_months = dated[i]["start"] - dated[i - 1]["end"]
        if gap_months > threshold_months:
            gaps.append({"from": dated[i - 1]["end_str"], "to": dated[i]["start_str"],
                          "months": gap_months})
    return gaps


def _score_personalberater(profile, skills, positions, job_text, job_words):
    """Personalberater perspective: career progression, soft skills, leadership.

    Beruecksichtigt professionelle Recruiter-Kriterien:
    - Lueckenloser, antichronologischer Werdegang
    - Konkrete Erfolge statt Aufgabenbeschreibungen
    - Erkennbare Karriereentwicklung
    - Professionelles Summary/Kurzprofil
    """
    score = 0
    factors = []
    empfehlungen = []

    # Career progression: do titles show growth?
    titles = [p.get("title", "").lower() for p in positions]
    # #1385: aus dem Titel ODER aus Aufgaben/Personalverantwortung
    fuehrung = fuehrung_erkennbar(positions)
    has_leadership = bool(fuehrung)
    if has_leadership:
        score += 20
        factors.append(f"Führungserfahrung erkennbar ({fuehrung})")
    else:
        empfehlungen.append("Führungsverantwortung oder Teamleitung hervorheben (auch informell)")

    # Career length and continuity
    if len(positions) >= 3:
        score += 12
        factors.append(f"{len(positions)} Stationen zeigen breite Erfahrung")
    elif len(positions) >= 1:
        score += 6

    # Career gaps check — Personalberater achten auf lueckenlosen Werdegang
    _gaps = _detect_career_gaps(positions)
    if not _gaps:
        score += 8
        factors.append("Lückenloser Werdegang")
    else:
        gap_desc = ", ".join(f"{g['from']}-{g['to']}" for g in _gaps[:3])
        empfehlungen.append(
            f"Karrierelücken erkannt ({gap_desc}) — Personalberater fragen danach. "
            "Tipp: Weiterbildungen, Ehrenamt oder Familienzeit eintragen."
        )

    # Soft skills presence
    soft_skills = [s for s in skills if s.get("category") == "soft_skill"]
    if len(soft_skills) >= 3:
        score += 10
        factors.append(f"{len(soft_skills)} Soft Skills dokumentiert")
    elif soft_skills:
        score += 5
        empfehlungen.append("Mehr Soft Skills ergänzen (Kommunikation, Teamfähigkeit, Problemlösung)")
    else:
        empfehlungen.append("Soft Skills fehlen komplett — für Personalberater ein Warnsignal")

    # Summary/profile statement quality
    summary = profile.get("summary", "")
    if len(summary) > 100:
        score += 12
        factors.append("Aussagekräftiges Profil-Statement vorhanden")
    elif summary:
        score += 6
        empfehlungen.append("Profil-Statement ausführlicher formulieren (min. 2-3 Sätze)")
    else:
        empfehlungen.append(
            "Profil-Statement fehlt — das ist das Erste was ein Personalberater liest. "
            "Tipp: 3-4 Sätze mit Kernkompetenz, Branchenfokus und Alleinstellungsmerkmal."
        )

    # Projects with results (STAR format)
    projects_with_results = messbare_ergebnisse(positions)["projekte_mit_ergebnis"]
    if projects_with_results >= 3:
        score += 15
        factors.append(f"{projects_with_results} Projekte mit eingetragenem Ergebnis (STAR)")
    elif projects_with_results >= 1:
        score += 8
        empfehlungen.append("Mehr Projekte mit konkreten Ergebnissen dokumentieren")
    else:
        empfehlungen.append(
            "STAR-Projekte mit messbaren Ergebnissen hinzufügen — "
            "Personalberater lieben konkrete Erfolge (Budget, Teamgrösse, Zeitersparnis)"
        )

    # Achievements vs. task descriptions — Erfolge statt Aufgabenbeschreibungen
    has_achievements = sum(1 for p in positions if p.get("achievements"))
    has_tasks = sum(1 for p in positions if p.get("tasks"))
    if has_achievements >= len(positions) * 0.6 and positions:
        score += 8
        factors.append("Erfolge bei den meisten Positionen dokumentiert")
    elif has_tasks and not has_achievements:
        empfehlungen.append(
            "Nur Aufgaben, keine Erfolge dokumentiert — "
            "Recruiter wollen wissen WAS du ERREICHT hast, nicht nur was du GETAN hast. "
            "Tipp: Jede Position sollte 1-2 quantifizierte Erfolge haben."
        )

    # Match with job description keywords for cultural/industry fit
    all_text = f"{summary} {' '.join(titles)}".lower()
    industry_hits = sum(1 for w in job_words if w in all_text and len(w) > 4)
    if industry_hits >= 5:
        score += 10
        factors.append("Starke Branchen-/Rollenpassung")
    elif industry_hits >= 2:
        score += 5

    # Contact info completeness (Personalberater erwarten vollstaendige Kontaktdaten)
    contact_complete = all([
        profile.get("name"), profile.get("email"), profile.get("phone"), profile.get("city")
    ])
    if contact_complete:
        score += 5
        factors.append("Kontaktdaten vollständig")
    else:
        empfehlungen.append("Kontaktdaten vervollständigen (Name, E-Mail, Telefon, Ort)")

    return {
        "score": min(score, 100),
        "label": "Personalberater (Executive Search)",
        "fokus": "Karriereverlauf, Soft Skills, Führung, Branchen-Fit, Lückenlosigkeit",
        "faktoren": factors,
        "empfehlungen": empfehlungen,
    }


def _score_ats(profile, skills, positions, education, job_text, job_words,
               job_text_orig="", firma=""):
    """ATS perspective: keyword matches, standard format, measurables.

    Beruecksichtigt professionelle Recruiter-Kriterien:
    - Exakte Keyword-Übereinstimmung (ATS filtert rigoros)
    - Standardisiertes Format und Pflichtfelder
    - Quantifizierte Erfolge mit Zahlen/Metriken
    - Lueckenlose Datumsangaben (Monat/Jahr)
    """
    import re

    score = 0
    factors = []
    empfehlungen = []

    # Exact skill keyword matches
    skill_names = [s.get("name", "").lower() for s in skills]
    exact_matches = []
    for sn in skill_names:
        if sn in job_text:
            exact_matches.append(sn)

    if len(exact_matches) >= 8:
        score += 25
        factors.append(f"{len(exact_matches)} Skills direkt in Stelle gefunden: {', '.join(exact_matches[:8])}")
    elif len(exact_matches) >= 4:
        score += 18
        factors.append(f"{len(exact_matches)} Skill-Treffer: {', '.join(exact_matches)}")
    elif exact_matches:
        score += 8
        factors.append(f"Nur {len(exact_matches)} Skill-Treffer — zu wenig für ATS")
        empfehlungen.append("Mehr Keywords aus der Stellenbeschreibung als Skills hinzufügen")
    else:
        empfehlungen.append(
            "KRITISCH: Kein einziger Skill matcht die Stellenbeschreibung — "
            "ATS wird den CV wahrscheinlich aussortieren. "
            "Tipp: Übernimm die exakten Begriffe aus der Stellenanzeige."
        )

    # Partial matches (skill word appears in job text)
    partial = []
    for sn in skill_names:
        if sn not in job_text:
            for part in sn.split():
                if len(part) > 3 and part in job_text:
                    partial.append(sn)
                    break
    if partial:
        score += min(len(partial) * 2, 8)
        factors.append(f"{len(partial)} teilweise Treffer")

    # Job title match
    profile_titles = [p.get("title", "").lower() for p in positions]
    title_lower = job_text.split("\n")[0] if job_text else ""
    title_match = any(
        any(tw in pt for tw in re.findall(r'\b\w+\b', title_lower) if len(tw) > 3)
        for pt in profile_titles
    )
    if title_match:
        score += 12
        factors.append("Jobtitel-Übereinstimmung mit früheren Positionen")
    else:
        empfehlungen.append(
            "Frühere Positionstitel ähnlicher zur Zielstelle formulieren — "
            "ATS vergleicht Jobtitel direkt."
        )

    # Measurable achievements (numbers in text)
    # #1385: Stationen UND Projekte, eine Funktion (auch "Mitarbeitende", "MA")
    _mess = messbare_ergebnisse(positions)
    numbers = _mess["zahlen"]
    if len(numbers) >= 5:
        score += 12
        factors.append(f"{len(numbers)} messbare Erfolge/Metriken gefunden")
    elif len(numbers) >= 2:
        score += 8
        factors.append(f"{len(numbers)} messbare Erfolge gefunden")
        empfehlungen.append("Mehr Zahlen und Metriken einbauen (%, Euro, Teamgrösse, Zeitersparnis)")
    elif numbers:
        score += 4
        empfehlungen.append("Mehr Zahlen und Metriken in Erfolge einbauen (%, Euro, Teamgrösse)")
    elif _mess["projekte_mit_ergebnis"]:
        # Ergebnisse stehen da, nur ohne Zahl: das ist kein "keine Erfolge"
        # (der Widerspruch zum Personalberater-Blick, #1385).
        score += 4
        empfehlungen.append(
            f"{_mess['projekte_mit_ergebnis']} Projekt-Ergebnisse sind eingetragen, nennen "
            "aber keine Zahl — Tipp: Budget, Teamgrösse oder Zeitersparnis ergänzen."
        )
    else:
        empfehlungen.append(
            "Keine messbaren Erfolge — ATS und Recruiter bevorzugen quantifizierte Ergebnisse. "
            "Tipp: Jede Position sollte mind. eine Zahl enthalten (Budget, Teamgrösse, Ergebnis)."
        )

    # Date format completeness — Monat/Jahr statt nur Jahr
    incomplete_dates = 0
    for pos in positions:
        start = pos.get("start_date", "")
        end = pos.get("end_date", "")
        if start and len(start) <= 4:  # Only year, no month
            incomplete_dates += 1
        if end and len(end) <= 4:
            incomplete_dates += 1
    if incomplete_dates == 0 and positions:
        score += 5
        factors.append("Alle Datumsangaben mit Monat/Jahr")
    elif incomplete_dates > 0:
        empfehlungen.append(
            f"{incomplete_dates} Datumsangaben ohne Monat — "
            "Recruiter erwarten Format MM/JJJJ (z.B. '2019-04')."
        )

    # Education present
    if education:
        score += 8
        factors.append("Ausbildung dokumentiert")
    else:
        empfehlungen.append("Ausbildung fehlt — wird von vielen ATS als Pflichtfeld erwartet")

    # Contact info complete
    has_email = bool(profile.get("email"))
    has_phone = bool(profile.get("phone"))
    has_city = bool(profile.get("city"))
    has_name = bool(profile.get("name"))
    contact_score = sum([has_email, has_phone, has_city, has_name])
    if contact_score == 4:
        score += 8
        factors.append("Kontaktdaten vollständig")
    else:
        missing = []
        if not has_name: missing.append("Name")
        if not has_email: missing.append("E-Mail")
        if not has_phone: missing.append("Telefon")
        if not has_city: missing.append("Ort")
        score += contact_score * 2
        empfehlungen.append(f"Kontaktdaten unvollständig: {', '.join(missing)} fehlt")

    # Skills with standard categories
    categorized = [s for s in skills if s.get("category") and s["category"] != "sonstige"]
    if len(categorized) >= len(skills) * 0.8 and skills:
        score += 7
        factors.append("Skills gut kategorisiert")
    elif skills:
        empfehlungen.append("Skills besser kategorisieren (fachlich, methodisch, tool, sprache, soft_skill)")

    # Skill levels documented — zeigt Selbsteinschaetzung
    # #1379: eine Stufe aus dem Import ist keine Selbsteinschaetzung.
    offen = offene_einschaetzungen(skills)
    leveled = [s for s in skills if s.get("level") and s["level"] > 0 and s not in offen]
    if len(leveled) >= len(skills) * 0.7 and skills:
        score += 5
        factors.append("Skill-Level dokumentiert")
    if offen:
        empfehlungen.append(
            f"{len(offen)} {'Fähigkeit hat' if len(offen) == 1 else 'Fähigkeiten haben'} noch keine eigene "
            "Einschätzung (die Stufe stammt aus dem Import) — schätze sie im Profil ein")

    # Language skills — besonders für deutsche ATS relevant
    lang_skills = [s for s in skills if s.get("category") == "sprache"]
    if len(lang_skills) >= 2:
        score += 5
        factors.append(f"{len(lang_skills)} Sprachen dokumentiert")
    elif not lang_skills:
        empfehlungen.append(
            "Sprachkenntnisse fehlen — deutscher Arbeitsmarkt erwartet mindestens Deutsch + Englisch mit Niveau."
        )

    # Compile missing keywords for the user
    # #1385: Begriffe, die die Anzeige verlangt - keine Füllwörter, kein
    # Firmenname, und belegt gilt, was irgendwo im Profil steht (#1390).
    missing_kw = fehlende_begriffe(profile, job_text_orig or job_text, firma)

    return {
        "score": min(score, 100),
        "label": "ATS (Bewerbermanagementsystem)",
        "fokus": "Keyword-Treffer, Standard-Format, messbare Erfolge, vollständige Daten, Datumsformat",
        "faktoren": factors,
        "empfehlungen": empfehlungen,
        "keyword_matches": exact_matches,
        "fehlende_keywords": missing_kw,
    }


def _score_recruiter(profile, skills, positions, job_text, job_words):
    """HR-Recruiter perspective: technical depth, project complexity, specific fit.

    Beruecksichtigt professionelle Recruiter-Kriterien:
    - Technische Tiefe statt Breite
    - Branchenrelevante Projektbeschreibungen
    - Erkennbarer roter Faden in der Karriere
    - Konkrete Technologien und Methoden
    """
    score = 0
    factors = []
    empfehlungen = []

    # Technical skills depth (high-level skills)
    # #1264: Experte heisst HEUTE auf Stufe 4 oder 5; ein ruhender Skill mit hoher Spitze zaehlt nicht
    expert_skills = [s for s in skills if stufe_heute(s) >= 4]
    if len(expert_skills) >= 5:
        score += 20
        names = ", ".join(s["name"] for s in expert_skills[:6])
        factors.append(f"{len(expert_skills)} Expert-Skills (Level 4-5): {names}")
    elif expert_skills:
        score += 12
        empfehlungen.append("Mehr Skills auf Level 4-5 hochstufen wenn die Erfahrung es hergibt")
    else:
        empfehlungen.append("Keine Expert-Level Skills — Recruiter suchen Tiefe, nicht nur Breite")

    # Technology overlap with job
    tool_skills = [s.get("name", "").lower() for s in skills if s.get("category") in ("tool", "fachlich")]
    tech_hits = [t for t in tool_skills if t in job_text]
    if len(tech_hits) >= 5:
        score += 15
        factors.append(f"Starke Tech-Übereinstimmung: {', '.join(tech_hits[:6])}")
    elif tech_hits:
        score += 8
        factors.append(f"Teilweise Tech-Match: {', '.join(tech_hits)}")
    else:
        empfehlungen.append("Technologie-Stack stimmt kaum überein — Skills ggf. ergänzen")

    # Project complexity (projects with technologies and results)
    complex_projects = sum(
        1 for p in positions
        for proj in p.get("projects", [])
        if proj.get("technologies") or proj.get("result")
    )
    if complex_projects >= 3:
        score += 15
        factors.append(f"{complex_projects} technisch dokumentierte Projekte")
    elif complex_projects >= 1:
        score += 8
    else:
        empfehlungen.append(
            "Projekte mit Technologien und Ergebnissen dokumentieren — "
            "Recruiter in der Fachabteilung wollen Projektdetails sehen."
        )

    # Years of experience (total career span)
    years_exp = 0
    for pos in positions:
        start = pos.get("start_date", "")
        end = pos.get("end_date", "")
        if start:
            try:
                start_year = int(start[:4]) if len(start) >= 4 else 0
                if pos.get("is_current"):
                    end_year = uhr.heute().year  # #1237: bis v1.7.158 eine feste 2026
                elif end and len(end) >= 4:
                    end_year = int(end[:4])
                else:
                    end_year = start_year + 1
                years_exp += max(end_year - start_year, 0)
            except (ValueError, IndexError):
                pass

    if years_exp >= 10:
        score += 12
        factors.append(f"~{years_exp} Jahre Berufserfahrung")
    elif years_exp >= 5:
        score += 8
        factors.append(f"~{years_exp} Jahre Berufserfahrung")
    elif years_exp > 0:
        score += 4

    # Specific tasks/achievements match
    all_tasks = " ".join(
        f"{p.get('tasks', '')} {p.get('achievements', '')} {p.get('technologies', '')}"
        for p in positions
    ).lower()
    task_hits = sum(1 for w in job_words if w in all_tasks and len(w) > 4)
    if task_hits >= 10:
        score += 12
        factors.append(f"Starke Übereinstimmung in Aufgaben/Erfahrung ({task_hits} Treffer)")
    elif task_hits >= 5:
        score += 7
        factors.append(f"Moderate Aufgaben-Übereinstimmung ({task_hits} Treffer)")
    else:
        empfehlungen.append("Aufgabenbeschreibungen mit Begriffen aus der Stellenausschreibung anreichern")

    # Red thread — roter Faden: Haben die Positionen einen erkennbaren Zusammenhang?
    all_titles = " ".join(p.get("title", "").lower() for p in positions)
    all_industries = " ".join(
        f"{p.get('company', '')} {p.get('tasks', '')}" for p in positions
    ).lower()
    # Check if job keywords appear across multiple positions
    multi_pos_keywords = 0
    for w in job_words:
        if len(w) > 4:
            positions_mentioning = sum(
                1 for p in positions
                if w in f"{p.get('title', '')} {p.get('tasks', '')} {p.get('technologies', '')}".lower()
            )
            if positions_mentioning >= 2:
                multi_pos_keywords += 1
    if multi_pos_keywords >= 3:
        score += 8
        factors.append("Roter Faden erkennbar — Kernthemen ziehen sich durch mehrere Stationen")
    elif multi_pos_keywords >= 1:
        score += 4

    # Languages
    lang_skills = [s for s in skills if s.get("category") == "sprache"]
    if lang_skills:
        score += 3
        factors.append(f"{len(lang_skills)} Sprache(n) dokumentiert")

    # Certifications / Weiterbildungen (in education or skills)
    certifications = [e for e in (profile.get("education", []) or [])
                      if any(kw in (e.get("degree") or "").lower()
                             for kw in ("zertifik", "certif", "scrum", "prince", "itil", "pmp",
                                        "aws", "azure", "cisco", "sap"))]
    cert_skills = [s for s in skills if s.get("category") == "zertifizierung"]
    total_certs = len(certifications) + len(cert_skills)
    if total_certs >= 2:
        score += 8
        factors.append(f"{total_certs} Zertifizierungen/Weiterbildungen erkannt")
    elif total_certs == 1:
        score += 4
        factors.append("1 Zertifizierung erkannt")
    else:
        empfehlungen.append(
            "Zertifizierungen und Weiterbildungen ergänzen — "
            "zeigt Engagement und aktuelle Fachkompetenz."
        )

    return {
        "score": min(score, 100),
        "label": "HR-Recruiter (Fachabteilung)",
        "fokus": "Technische Tiefe, Projekt-Komplexität, roter Faden, Zertifizierungen",
        "faktoren": factors,
        "empfehlungen": empfehlungen,
    }


def _top_recommendations(pb, ats, rec):
    """Extract top recommendations across all perspectives, prioritized.

    Sortiert nach Wichtigkeit: ATS-Blocker > Recruiter-Concerns > Personalberater-Tipps.
    Markiert kritische Empfehlungen (KRITISCH) als hohe Prioritaet.
    """
    recs = []
    # ATS recommendations first (most critical for getting past the filter)
    for r in ats.get("empfehlungen", []):
        prio = "kritisch" if "KRITISCH" in r else "hoch"
        recs.append({"perspektive": "ATS", "empfehlung": r, "prioritaet": prio})
    for r in rec.get("empfehlungen", []):
        recs.append({"perspektive": "Recruiter", "empfehlung": r, "prioritaet": "mittel"})
    for r in pb.get("empfehlungen", []):
        # Career gaps and missing summary are high priority
        prio = "hoch" if any(kw in r.lower() for kw in ("luecken", "fehlt", "komplett")) else "mittel"
        recs.append({"perspektive": "Personalberater", "empfehlung": r, "prioritaet": prio})

    # Sort: kritisch > hoch > mittel
    prio_order = {"kritisch": 0, "hoch": 1, "mittel": 2}
    recs.sort(key=lambda x: prio_order.get(x["prioritaet"], 2))
    return recs[:8]


def generate_cv_pdf(profile: dict, output_path: Path, dokumente: Optional[list] = None) -> Path:
    """Generate a professional CV as PDF.

    `dokumente`: nur fuer den Profil-Report (#1340) — dann folgt ein Abschnitt „Dokumente“."""
    from fpdf import FPDF
    from fpdf.enums import XPos, YPos

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    # #1336: dieselbe Schrift wie der Bewerbungsbericht (DejaVu aus matplotlib), auf jedem System.
    font_name = pdf_schrift.schrift_einrichten(pdf)

    epw = pdf.epw  # effective page width

    def safe(text):
        return pdf_schrift.pdf_text(text, font_name)

    def next_line():
        """Move cursor to left margin on next line."""
        pdf.set_x(pdf.l_margin)

    # Header
    pdf.set_font(font_name, "B", 18)
    pdf.cell(epw, 12, safe(profile.get("name", "Lebenslauf")),
             new_x=XPos.LMARGIN, new_y=YPos.NEXT, align="C")

    contact = []
    if profile.get("email"): contact.append(profile["email"])
    if profile.get("phone"): contact.append(profile["phone"])
    if profile.get("city"):
        contact.append(dr.zeile(dr.text(profile.get("plz")),
                                dr.text(profile.get("city")), trenner=" "))
    if contact:
        pdf.set_font(font_name, "", 9)
        pdf.cell(epw, 6, safe(" | ".join(contact)),
                 new_x=XPos.LMARGIN, new_y=YPos.NEXT, align="C")
    pdf.ln(4)

    def section(title):
        pdf.set_font(font_name, "B", 13)
        pdf.cell(epw, 8, safe(title), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_draw_color(58, 134, 255)
        pdf.line(10, pdf.get_y(), 200, pdf.get_y())
        pdf.ln(2)

    # Summary
    if profile.get("summary"):
        section("Profil")
        pdf.set_font(font_name, "", 10)
        next_line()
        pdf.multi_cell(epw, 5, safe(profile["summary"]))
        pdf.ln(3)

    # Positions
    positions = profile.get("positions", [])
    if positions:
        section("Berufserfahrung")
        overlaps = detect_position_overlaps(positions)
        for pos_idx, pos in enumerate(positions):
            end = "heute" if pos.get("is_current") else (pos.get("end_date") or "")
            pdf.set_font(font_name, "B", 11)
            pdf.cell(epw, 6, safe(dr.zeile(dr.text(pos.get("title")),
                                            dr.text(pos.get("company")),
                                            trenner=" bei ")),
                     new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            pdf.set_font(font_name, "", 9)
            _ort = dr.text(pos.get("location"))
            loc = f" | {_ort}" if _ort else ""
            hint = _overlap_hint(pos_idx, positions, overlaps)
            hint_str = f"  {hint}" if hint else ""
            pdf.cell(epw, 5, safe(dr.zeile(dr.text(pos.get('start_date')), dr.text(end), trenner=" - ") + f"{loc}{hint_str}"),
                     new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            pdf.set_font(font_name, "", 10)
            if pos.get("tasks"):
                next_line()
                pdf.multi_cell(epw, 5, safe(f"Aufgaben: {pos['tasks']}"))
            if pos.get("achievements"):
                next_line()
                pdf.multi_cell(epw, 5, safe(f"Erfolge: {pos['achievements']}"))
            if pos.get("technologies"):
                next_line()
                pdf.multi_cell(epw, 5, safe(f"Technologien: {pos['technologies']}"))
            for proj in pos.get("projects", []):
                pdf.set_font(font_name, "B", 10)
                role = f" ({proj['role']})" if proj.get("role") else ""
                pdf.cell(epw, 5, safe(f"  Projekt: {_project_display_name(proj)}{_project_date_range(proj)}{role}"),
                         new_x=XPos.LMARGIN, new_y=YPos.NEXT)
                if proj.get("result"):
                    pdf.set_font(font_name, "", 9)
                    next_line()
                    pdf.multi_cell(epw, 4, safe(f"    Ergebnis: {proj['result']}"))
            pdf.ln(3)

    # Education
    education = profile.get("education", [])
    if education:
        section("Ausbildung")
        for edu in education:
            pdf.set_font(font_name, "B", 10)
            degree = dr.zeile(edu.get("degree"), edu.get("field_of_study"), trenner=" ")
            pdf.cell(epw, 5, safe(degree or dr.text(edu.get("institution"))),
                     new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            pdf.set_font(font_name, "", 9)
            line = dr.zeile(edu.get("institution"),
                            dr.zeile(edu.get("start_date"), edu.get("end_date"), trenner=" - "),
                            f"Note: {dr.text(edu.get('grade'))}" if dr.text(edu.get("grade")) else "")
            pdf.cell(epw, 5, safe(line), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            pdf.ln(2)

    # Skills
    skills = profile.get("skills", [])
    if skills:
        section("Kompetenzen")
        by_cat = {}
        for s in skills:
            by_cat.setdefault(s.get("category", "sonstige"), []).append(s)
        cat_labels = {"fachlich": "Fachlich", "methodisch": "Methodisch",
                      "soft_skill": "Soft Skills", "sprache": "Sprachen", "tool": "Tools / Software"}
        pdf.set_font(font_name, "", 10)
        for cat, items in by_cat.items():
            label = cat_labels.get(cat, cat)
            names = ", ".join(s["name"] for s in items)
            next_line()
            pdf.multi_cell(epw, 5, safe(f"{label}: {names}"))

    if dokumente_zeilen(dokumente):
        section("Dokumente")
        pdf.set_font(font_name, "", 10)
        for zeile in dokumente_zeilen(dokumente):
            next_line()
            pdf.multi_cell(epw, 5, safe(zeile))

    # Footer
    pdf.set_y(-20)
    pdf.set_font(font_name, "", 7)
    pdf.cell(epw, 4, safe(f"Erstellt am {datetime.now().strftime('%d.%m.%Y')}"), align="R")

    pdf.output(str(output_path))
    logger.info("CV PDF generated: %s", output_path)
    return output_path


def generate_cover_letter_docx(
    profile: dict, text: str, stelle: str, firma: str, output_path: Path,
    vorlage=None, befund: Optional[dict] = None,
) -> Path:
    """Generate a cover letter as Word document."""
    from docx import Document
    from docx.shared import Pt
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    doc, _vorlage = neues_dokument(vorlage)
    if befund is not None:
        befund.update(_vorlage)
    if _vorlage["vorlage"] == "ohne_vorlage":
        style = doc.styles["Normal"]
        style.font.name = "Calibri"
        style.font.size = Pt(11)

    # Sender
    for val in [profile.get("name"), profile.get("address"),
                f"{profile.get('plz', '')} {profile.get('city', '')}".strip(),
                profile.get("phone"), profile.get("email")]:
        if val and val.strip():
            p = doc.add_paragraph(val)
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT

    doc.add_paragraph()
    p = doc.add_paragraph(datetime.now().strftime("%d.%m.%Y"))
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    doc.add_paragraph()

    # Subject
    p = doc.add_paragraph()
    run = p.add_run(f"Bewerbung als {stelle}")
    run.bold = True
    run.font.size = Pt(12)
    doc.add_paragraph()

    # Body
    for paragraph in text.split("\n\n"):
        paragraph = paragraph.strip()
        if paragraph:
            doc.add_paragraph(paragraph)

    doc.save(str(output_path))
    logger.info("Cover letter DOCX generated: %s", output_path)
    return output_path


def generate_cover_letter_pdf(
    profile: dict, text: str, stelle: str, firma: str, output_path: Path
) -> Path:
    """Generate a cover letter as PDF."""
    from fpdf import FPDF
    from fpdf.enums import XPos, YPos

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    # #1336: dieselbe Schrift wie der Bewerbungsbericht; Gedankenstrich, Euro und Anführungszeichen brechen nichts ab.
    font_name = pdf_schrift.schrift_einrichten(pdf)

    epw = pdf.epw

    def safe(t):
        return pdf_schrift.pdf_text(t, font_name)

    # Sender
    pdf.set_font(font_name, "", 10)
    for val in [dr.text(profile.get("name")), dr.text(profile.get("address")),
                dr.zeile(dr.text(profile.get("plz")), dr.text(profile.get("city")), trenner=" "),
                dr.text(profile.get("phone")), dr.text(profile.get("email"))]:
        if val:
            pdf.cell(epw, 5, safe(val), new_x=XPos.LMARGIN, new_y=YPos.NEXT, align="R")
    pdf.ln(8)

    pdf.cell(epw, 5, datetime.now().strftime("%d.%m.%Y"),
             new_x=XPos.LMARGIN, new_y=YPos.NEXT, align="R")
    pdf.ln(8)

    # Subject
    pdf.set_font(font_name, "B", 12)
    pdf.cell(epw, 7, safe(f"Bewerbung als {dr.text(stelle)}" if dr.text(stelle) else "Bewerbung"),
             new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(6)

    # Body
    pdf.set_font(font_name, "", 11)
    for paragraph in text.split("\n\n"):
        paragraph = paragraph.strip()
        if paragraph:
            pdf.set_x(pdf.l_margin)
            pdf.multi_cell(epw, 5.5, safe(paragraph))
            pdf.ln(3)

    pdf.output(str(output_path))
    logger.info("Cover letter PDF generated: %s", output_path)
    return output_path


def generate_cv_markdown(profile: dict, output_path: Path) -> Path:
    """Generate a CV as Markdown file."""
    lines = [f"# {profile.get('name', 'Lebenslauf')}", ""]

    contact = []
    if profile.get("email"):
        contact.append(profile["email"])
    if profile.get("phone"):
        contact.append(profile["phone"])
    if profile.get("city"):
        addr = f"{profile.get('address', '')} ".strip()
        addr += f" {profile.get('plz', '')} {profile['city']}".strip()
        contact.append(addr.strip())
    if contact:
        lines.append(" | ".join(contact))
        lines.append("")

    if profile.get("summary"):
        lines.extend(["## Profil", "", profile["summary"], ""])

    positions = profile.get("positions", [])
    if positions:
        lines.append("## Berufserfahrung")
        lines.append("")
        for pos in positions:
            end = "heute" if pos.get("is_current") else (pos.get("end_date") or "")
            period = dr.zeitraum(pos.get("start_date"), pos.get("end_date"),
                                 bool(pos.get("is_current")))
            emp = _stationsart_text(pos.get("employment_type", ""))
            t = f" ({emp})" if emp and emp != "festanstellung" else ""
            lines.append(f"### {pos.get('title', '')} bei {pos.get('company', '')}{t}")
            lines.append(f"*{period}*")
            lines.append("")
            if pos.get("tasks"):
                lines.append(f"**Aufgaben:** {pos['tasks']}")
            if pos.get("achievements"):
                lines.append(f"**Erfolge:** {pos['achievements']}")
            if pos.get("technologies"):
                lines.append(f"**Technologien:** {pos['technologies']}")
            for proj in pos.get("projects", []):
                lines.append(f"- **Projekt: {_project_display_name(proj)}{_project_date_range(proj)}**"
                             + (f" ({proj.get('role', '')})" if proj.get("role") else ""))
                if proj.get("result"):
                    lines.append(f"  Ergebnis: {proj['result']}")
            lines.append("")

    skills = profile.get("skills", [])
    if skills:
        lines.append("## Kompetenzen")
        lines.append("")
        by_cat = {}
        for s in skills:
            cat = s.get("category", "sonstiges")
            by_cat.setdefault(cat, []).append(s.get("name", ""))
        for cat, names in by_cat.items():
            lines.append(f"**{cat}:** {', '.join(names)}")
        lines.append("")

    education = profile.get("education", [])
    if education:
        lines.append("## Ausbildung")
        lines.append("")
        for edu in education:
            period = f"{edu.get('start_date', '')} - {edu.get('end_date', '')}".strip(" -")
            lines.append(f"- **{edu.get('degree', '')}** — {edu.get('institution', '')} ({period})")
        lines.append("")

    output_path.write_text("\n".join(lines), encoding="utf-8")
    logger.info("CV Markdown generated: %s", output_path)
    return output_path


def generate_cv_text(profile: dict, output_path: Path) -> Path:
    """Generate a CV as plain text file."""
    lines = [profile.get("name", "Lebenslauf"), "=" * len(profile.get("name", "Lebenslauf")), ""]

    contact = []
    if profile.get("email"):
        contact.append(profile["email"])
    if profile.get("phone"):
        contact.append(profile["phone"])
    if profile.get("city"):
        addr = f"{profile.get('address', '')} ".strip()
        addr += f" {profile.get('plz', '')} {profile['city']}".strip()
        contact.append(addr.strip())
    if contact:
        lines.append(" | ".join(contact))
        lines.append("")

    if profile.get("summary"):
        lines.extend(["PROFIL", "-" * 6, profile["summary"], ""])

    positions = profile.get("positions", [])
    if positions:
        lines.extend(["BERUFSERFAHRUNG", "-" * 15, ""])
        for pos in positions:
            end = "heute" if pos.get("is_current") else (pos.get("end_date") or "")
            period = dr.zeitraum(pos.get("start_date"), pos.get("end_date"),
                                 bool(pos.get("is_current")))
            lines.append(f"{pos.get('title', '')} bei {pos.get('company', '')}")
            lines.append(f"  {period}")
            if pos.get("tasks"):
                lines.append(f"  Aufgaben: {pos['tasks']}")
            if pos.get("achievements"):
                lines.append(f"  Erfolge: {pos['achievements']}")
            for proj in pos.get("projects", []):
                lines.append(f"  Projekt: {_project_display_name(proj)}{_project_date_range(proj)}"
                             + (f" ({proj.get('role', '')})" if proj.get("role") else ""))
            lines.append("")

    skills = profile.get("skills", [])
    if skills:
        lines.extend(["KOMPETENZEN", "-" * 11, ""])
        by_cat = {}
        for s in skills:
            cat = s.get("category", "sonstiges")
            by_cat.setdefault(cat, []).append(s.get("name", ""))
        for cat, names in by_cat.items():
            lines.append(f"  {cat}: {', '.join(names)}")
        lines.append("")

    education = profile.get("education", [])
    if education:
        lines.extend(["AUSBILDUNG", "-" * 10, ""])
        for edu in education:
            period = f"{edu.get('start_date', '')} - {edu.get('end_date', '')}".strip(" -")
            lines.append(f"  {edu.get('degree', '')} — {edu.get('institution', '')} ({period})")
        lines.append("")

    output_path.write_text("\n".join(lines), encoding="utf-8")
    logger.info("CV text generated: %s", output_path)
    return output_path


def generate_cover_letter_text(
    profile: dict, text: str, stelle: str, firma: str,
    output_path: Path, markdown: bool = False
) -> Path:
    """Generate a cover letter as Markdown or plain text."""
    lines = []
    name = profile.get("name", "")

    if markdown:
        lines.append(f"# Bewerbung als {stelle}")
        lines.append(f"**{firma}**")
        lines.append("")
        if name:
            lines.append(f"*{name}*")
            contact = []
            if profile.get("email"):
                contact.append(profile["email"])
            if profile.get("phone"):
                contact.append(profile["phone"])
            if contact:
                lines.append(f"*{' | '.join(contact)}*")
            lines.append("")
        lines.append(f"*{datetime.now().strftime('%d.%m.%Y')}*")
        lines.append("")
        lines.append("---")
        lines.append("")
        lines.append(text)
    else:
        lines.append(f"Bewerbung als {stelle}")
        lines.append(firma)
        lines.append("")
        if name:
            lines.append(name)
            if profile.get("email"):
                lines.append(profile["email"])
            if profile.get("phone"):
                lines.append(profile["phone"])
            lines.append("")
        lines.append(datetime.now().strftime("%d.%m.%Y"))
        lines.append("")
        lines.append(text)

    output_path.write_text("\n".join(lines), encoding="utf-8")
    logger.info("Cover letter %s generated: %s", "MD" if markdown else "TXT", output_path)
    return output_path


# === Fachprofil & Referenzprojekte (#617, v1.7.0-beta.53) ============

def _collect_all_projects(profile: dict) -> list[dict]:
    """Sammelt alle Projekte aus allen Positionen mit Position-Kontext."""
    out = []
    for pos in profile.get("positions", []) or []:
        for proj in pos.get("projects", []) or []:
            entry = dict(proj)
            entry["_position_company"] = pos.get("company", "")
            entry["_position_title"] = pos.get("title", "")
            out.append(entry)
    return out


def _score_project_relevance(proj: dict, job_keywords: set[str]) -> int:
    """Heuristische Relevanz-Score gegen Job-Keywords. Hoeher = relevanter."""
    if not job_keywords:
        return 0
    text = " ".join([
        proj.get("name") or proj.get("title") or "",
        proj.get("description") or "",
        proj.get("technologies") or "",
        proj.get("role") or "",
        proj.get("result") or "",
    ]).lower()
    score = 0
    for kw in job_keywords:
        if kw in text:
            score += 3
    # Plus: Projekte mit messbarem Ergebnis bekommen Bonus
    if proj.get("result"):
        score += 1
    if proj.get("technologies"):
        score += 1
    return score


_FACHPROFIL_KATEGORIEN = {
    "fachlich": "Fachlich", "methodisch": "Methodisch",
    "soft_skill": "Soft Skills", "sprache": "Sprachen",
    "tool": "Tools / Software",
}


def _fachprofil_auswahl(profile: dict, stelle: str, stellenbeschreibung: str, projekte_anzahl: int) -> dict:
    """Was ins Fachprofil kommt, fuer DOCX und PDF gleich (#1340): Kompetenzen (stellenrelevante zuerst) und Top-Projekte."""
    job_text = f"{stelle or ''} {stellenbeschreibung or ''}".lower()
    job_keywords = {w for w in job_text.split() if len(w) > 3}
    skills = profile.get("skills", []) or []
    skills_sorted = sorted(skills, key=lambda s: 0 if (s.get("name") or "").lower() in job_text else 1)
    by_cat: dict = {}
    for s in skills_sorted:
        by_cat.setdefault(s.get("category") or "sonstige", []).append(s)
    kompetenzen = [(_FACHPROFIL_KATEGORIEN.get(cat, cat.capitalize()), ", ".join(s["name"] for s in items))
                   for cat, items in by_cat.items()]
    projekte = sorted(_collect_all_projects(profile), key=lambda p: _score_project_relevance(p, job_keywords),
                      reverse=True)[:max(0, int(projekte_anzahl or 0))]
    return {"kompetenzen": kompetenzen, "projekte": projekte}


def generate_fachprofil_docx(
    profile: dict,
    stelle: str,
    firma: str,
    stellenbeschreibung: str = "",
    projekte_anzahl: int = 5,
    output_path: Optional[Path] = None,
    vorlage=None,
    befund: Optional[dict] = None,
) -> Path:
    """Erstellt ein 'Fachprofil & Referenzprojekte'-Dokument (#617).

    Anders als generate_tailored_cv_docx (Lebenslauf-Format mit
    inline-Projekten unter Stationen) werden Projekte hier als
    eigene prominente Sektion herausgezogen — nach Stellen-Relevanz
    sortiert und ausfuehrlicher dargestellt.

    Aufbau:
    1. Header (Name + Zielposition + Kontakt)
    2. Kurzprofil (3-4 Saetze, ggf. an Stelle angepasst)
    3. Kernkompetenzen (priorisiert)
    4. Referenzprojekte (Top-N, ausfuehrlich)
    5. Berufliche Stationen (kompakt, ohne Projekt-Inline)
    6. Ausbildung
    """
    from docx import Document
    from docx.shared import Pt, RGBColor

    if output_path is None:
        raise ValueError("output_path required")

    doc, _vorlage = neues_dokument(vorlage)
    if befund is not None:
        befund.update(_vorlage)
    if _vorlage["vorlage"] == "ohne_vorlage":
        _setup_ats_styles(doc)

    # #1340: Auswahl (Kompetenzen, Top-Projekte) EINMAL fuer DOCX und PDF
    auswahl = _fachprofil_auswahl(profile, stelle, stellenbeschreibung, projekte_anzahl)

    # === Header ===
    name = profile.get("name", "Fachprofil")
    p = doc.add_paragraph()
    run = p.add_run(name)
    run.font.size = Pt(24)
    run.font.bold = True
    run.font.color.rgb = RGBColor(0x1F, 0x4E, 0x79)
    run.font.name = "Calibri"

    # Subtitle = Zielposition
    sub_text = f"Fachprofil & Referenzprojekte – {stelle}"
    if firma:
        sub_text += f" bei {firma}"
    p2 = doc.add_paragraph()
    r2 = p2.add_run(sub_text)
    r2.font.size = Pt(12)
    r2.font.color.rgb = RGBColor(0x66, 0x66, 0x66)

    # Kontakt
    contact_parts = []
    if profile.get("email"):
        contact_parts.append(profile["email"])
    if profile.get("phone"):
        contact_parts.append(profile["phone"])
    if profile.get("city"):
        addr = ""
        if profile.get("plz"):
            addr += f"{profile['plz']} "
        addr += profile["city"]
        contact_parts.append(addr.strip())
    if contact_parts:
        p3 = doc.add_paragraph()
        p3.paragraph_format.space_before = Pt(4)
        r3 = p3.add_run(" | ".join(contact_parts))
        r3.font.size = Pt(9)
        r3.font.color.rgb = RGBColor(0x66, 0x66, 0x66)

    # === 1. Kurzprofil ===
    doc.add_heading("Kurzprofil", level=1)
    _add_section_line(doc)
    summary = (profile.get("summary") or "").strip()
    if summary:
        doc.add_paragraph(summary)
    else:
        # Heuristischer Fallback: 1-Satz aus Berufserfahrung
        positions = profile.get("positions") or []
        if positions:
            current = positions[0]
            doc.add_paragraph(
                f"{current.get('title', 'Senior')} mit Erfahrung bei "
                f"{current.get('company', 'verschiedenen Unternehmen')}. "
                "Schwerpunkte siehe Kernkompetenzen und Referenzprojekte."
            )

    # === 2. Kernkompetenzen ===
    if auswahl["kompetenzen"]:
        doc.add_heading("Kernkompetenzen", level=1)
        _add_section_line(doc)
        for label, names in auswahl["kompetenzen"]:
            p = doc.add_paragraph()
            run = p.add_run(f"{label}: ")
            run.bold = True
            p.add_run(names)

    # === 3. Referenzprojekte (TOP-N nach Relevanz) ===
    top = auswahl["projekte"]
    if top:
        doc.add_heading("Referenzprojekte", level=1)
        _add_section_line(doc)
        for i, proj in enumerate(top, 1):
            # Projekt-Titel
            p = doc.add_paragraph()
            r = p.add_run(f"{i}. {_project_display_name(proj)}{_project_date_range(proj)}")
            r.bold = True
            r.font.size = Pt(11)
            # Kontext-Zeile: Position + Firma
            ctx_parts = []
            if proj.get("role"):
                ctx_parts.append(f"Rolle: {proj['role']}")
            if proj.get("_position_company"):
                ctx_parts.append(f"bei {proj['_position_company']}")
            if ctx_parts:
                p_ctx = doc.add_paragraph()
                r_ctx = p_ctx.add_run(" · ".join(ctx_parts))
                r_ctx.font.size = Pt(9)
                r_ctx.font.color.rgb = RGBColor(0x66, 0x66, 0x66)
            # Beschreibung
            if proj.get("description"):
                doc.add_paragraph(proj["description"])
            # Technologien als Bullet
            if proj.get("technologies"):
                doc.add_paragraph(
                    f"Technologien: {proj['technologies']}",
                    style="List Bullet",
                )
            # Ergebnis als Bullet
            if proj.get("result"):
                doc.add_paragraph(
                    f"Ergebnis: {proj['result']}",
                    style="List Bullet",
                )

    # === 4. Berufliche Stationen (kompakt, ohne inline-Projekte) ===
    positions = profile.get("positions", []) or []
    if positions:
        doc.add_heading("Berufliche Stationen", level=1)
        _add_section_line(doc)
        for pos in positions:
            p = doc.add_paragraph()
            line = pos.get("title", "")
            if pos.get("company"):
                line += f" | {pos['company']}"
            r = p.add_run(line)
            r.bold = True
            # Datum
            start = pos.get("start_date", "")
            end = pos.get("end_date") or "heute"
            if start or end:
                p_date = doc.add_paragraph()
                r_date = p_date.add_run(f"{start} – {end}")
                r_date.font.size = Pt(9)
                r_date.font.color.rgb = RGBColor(0x66, 0x66, 0x66)
            # KEIN Projekt-Inline hier — die stehen oben in Sektion 3.

    # === 5. Ausbildung ===
    education = profile.get("education", []) or []
    if education:
        doc.add_heading("Ausbildung", level=1)
        _add_section_line(doc)
        for edu in education:
            p = doc.add_paragraph()
            degree = f"{edu.get('degree', '')} {edu.get('field_of_study', '')}".strip()
            r = p.add_run(degree or edu.get("institution", ""))
            r.bold = True
            line = edu.get("institution", "")
            start = edu.get("start_date", "")
            end = edu.get("end_date", "")
            if start or end:
                line += f" | {start} - {end}"
            if edu.get("grade"):
                line += f" | Note: {edu['grade']}"
            doc.add_paragraph(line)

    doc.save(str(output_path))
    logger.info("Fachprofil DOCX generated: %s", output_path)
    return output_path


def generate_fachprofil_pdf(
    profile: dict,
    stelle: str,
    firma: str,
    stellenbeschreibung: str = "",
    projekte_anzahl: int = 5,
    output_path: Optional[Path] = None,
) -> Path:
    """PDF-Variante des Fachprofils (#1340): derselbe Aufbau wie das DOCX, direkt mit fpdf2.

    Bis 1.9 entstand hier still ein DOCX, obwohl das Werkzeug „pdf“ anbot. Die Schrift kommt aus `pdf_schrift`
    (#1336), damit Umlaute auf jedem System stehen.
    """
    from fpdf import FPDF
    from fpdf.enums import XPos, YPos

    if output_path is None:
        raise ValueError("output_path required")
    output_path = Path(output_path).with_suffix(".pdf")
    auswahl = _fachprofil_auswahl(profile, stelle, stellenbeschreibung, projekte_anzahl)

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    schrift = pdf_schrift.schrift_einrichten(pdf)
    epw = pdf.epw

    def t(text):
        return pdf_schrift.pdf_text(text, schrift)

    def absatz(text, groesse=10, stil="", hoehe=5, grau=False):
        if not text:
            return
        pdf.set_font(schrift, stil, groesse)
        pdf.set_text_color(102, 102, 102) if grau else pdf.set_text_color(0, 0, 0)
        pdf.set_x(pdf.l_margin)
        pdf.multi_cell(epw, hoehe, t(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_text_color(0, 0, 0)

    def abschnitt(titel):
        pdf.ln(3)
        pdf.set_font(schrift, "B", 13)
        pdf.set_text_color(31, 78, 121)
        pdf.cell(epw, 8, t(titel), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_text_color(0, 0, 0)
        pdf.set_draw_color(31, 78, 121)
        pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + epw, pdf.get_y())
        pdf.ln(2)

    pdf.set_font(schrift, "B", 22)
    pdf.set_text_color(31, 78, 121)
    pdf.cell(epw, 11, t(dr.text(profile.get("name")) or "Fachprofil"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    untertitel = "Fachprofil & Referenzprojekte"
    if dr.text(stelle):
        untertitel += f" – {dr.text(stelle)}"
    if dr.text(firma):
        untertitel += f" bei {dr.text(firma)}"
    absatz(untertitel, 12, grau=True, hoehe=6)
    absatz(dr.zeile(profile.get("email"), profile.get("phone"),
                    dr.zeile(dr.text(profile.get("plz")), dr.text(profile.get("city")), trenner=" ")), 9, grau=True)

    abschnitt("Kurzprofil")
    summary = dr.text(profile.get("summary"))
    positions = profile.get("positions") or []
    if not summary and positions:
        current = positions[0]
        summary = (f"{dr.text(current.get('title')) or 'Fachkraft'} mit Erfahrung bei "
                   f"{dr.text(current.get('company')) or 'verschiedenen Unternehmen'}. "
                   "Schwerpunkte siehe Kernkompetenzen und Referenzprojekte.")
    absatz(summary)

    if auswahl["kompetenzen"]:
        abschnitt("Kernkompetenzen")
        for label, namen in auswahl["kompetenzen"]:
            absatz(f"{label}: {namen}")

    if auswahl["projekte"]:
        abschnitt("Referenzprojekte")
        for i, proj in enumerate(auswahl["projekte"], 1):
            absatz(f"{i}. {_project_display_name(proj)}{_project_date_range(proj)}", 11, "B", 6)
            kontext = dr.zeile(f"Rolle: {proj['role']}" if dr.text(proj.get("role")) else "",
                               f"bei {proj['_position_company']}" if dr.text(proj.get("_position_company")) else "",
                               trenner=" · ")
            absatz(kontext, 9, grau=True)
            absatz(dr.text(proj.get("description")))
            if dr.text(proj.get("technologies")):
                absatz(f"• Technologien: {proj['technologies']}")
            if dr.text(proj.get("result")):
                absatz(f"• Ergebnis: {proj['result']}")
            pdf.ln(2)

    if positions:
        abschnitt("Berufliche Stationen")
        for pos in positions:
            absatz(dr.zeile(pos.get("title"), pos.get("company")), 10, "B")
            absatz(dr.zeile(dr.text(pos.get("start_date")), dr.text(pos.get("end_date")) or "heute", trenner=" – "),
                   9, grau=True)

    education = profile.get("education") or []
    if education:
        abschnitt("Ausbildung")
        for edu in education:
            abschluss = dr.zeile(edu.get("degree"), edu.get("field_of_study"), trenner=" ")
            absatz(abschluss or dr.text(edu.get("institution")), 10, "B")
            absatz(dr.zeile(dr.text(edu.get("institution")) if abschluss else "",
                            dr.zeile(edu.get("start_date"), edu.get("end_date"), trenner=" - "),
                            f"Note: {dr.text(edu.get('grade'))}" if dr.text(edu.get("grade")) else ""))

    pdf.output(str(output_path))
    logger.info("Fachprofil PDF generated: %s", output_path)
    return output_path
