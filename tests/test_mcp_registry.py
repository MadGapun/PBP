"""Smoke tests for the modular MCP registry."""

import asyncio
import logging
import os
import sys
from pathlib import Path

from fastmcp import FastMCP

# Add src to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from bewerbungs_assistent.database import Database  # noqa: E402
from bewerbungs_assistent.prompts import register_prompts  # noqa: E402
from bewerbungs_assistent.resources import register_resources  # noqa: E402
from bewerbungs_assistent.tools import register_all  # noqa: E402


EXPECTED_TOOL_NAMES = {
    "aussortier_protokoll",
    # v1.7.0-beta.24: Profil-basiertes Auto-Aussortieren via lokaler AI
    "stellen_auto_aussortieren",
    # v1.7.0-beta.20: Recruiter-Anfragen-Tools
    "recruiter_anfrage_ablehnen",
    "bewerbung_zu_anfrage_konvertieren",
    # v1.7.7 (#753, H18): Firmen-Stand in einem Call — nie aus Gedaechtnis
    "firma_kontext",
    # v1.7.129 (#1080): Firmennamen im Bestand, nur lesend
    "firmen_bestand_pruefen",
    # v1.7.129 (#1086): Ollama jetzt oder mit PBP beenden
    "ollama_beenden",
    "profil_status",
    "profil_zusammenfassung",
    # v1.7.3 (#741): STAR-Volltext aller Projekte + Projekt-IDs
    "positionen_anzeigen",
    "projekte_anzeigen",
    # v1.7.5 (#742, A20): Umlaut-Restaurierung Altbestand (Dry-Run-Default)
    "profil_umlaute_reparieren",
    "profil_bearbeiten",
    "profil_einordnung",
    "stellen_entfernen_nach_quelle",
    "profil_erstellen",
    "position_hinzufuegen",
    "projekt_hinzufuegen",
    "ausbildung_hinzufuegen",
    "skill_hinzufuegen",
    "skill_zeitraeume_anzeigen",
    "skill_zeitraum_hinzufuegen",
    "skill_zeitraum_loeschen",
    "skills_bereinigen",
    "stelle_vergleichen",
    "stellenbeschreibung_nachladen",
    "stellen_qualitaet_pruefen",
    "onboarding_hints_anzeigen",
    "onboarding_hint_dismiss",
    "dokument_typen_anzeigen",
    "dokument_typen_nachziehen",
    # v1.8.0 (#1162): der Typ EINES Dokuments von Hand
    "dokument_typ_setzen",
    # v1.8.0 (#1184 d): Hinweise aus Google-Benachrichtigungen (Treffer, die noch keine Stelle sind)
    "stellen_hinweise_verwalten",
    # #1307: eigene Filter als Ansicht oder Regel
    "stellen_filter_verwalten",
    "browser_treffer_uebernehmen",
    "dokument_ocr_ausfuehren",
    "newsletter_quelle_markieren",
    "newsletter_verarbeiten",
    # v1.7.7 (#750, E18): OCR-Text nachtragen mit Provenienz-Pflicht
    "dokument_text_setzen",
    "dokument_lesen",
    "dokumente_korrespondenz_abschliessen",
    "dokument_archivieren",
    "dokument_reaktivieren",
    "dokumente_bulk_archivieren",
    "dokumente_routing_plan_erstellen",
    "dokumente_text_nachziehen",
    "dokument_aktion_ausfuehren",
    # v1.7.81 (#1025): Datenbereiche aus dem Schema statt aus Listen
    "daten_bereiche_anzeigen",
    "daten_bereiche_leeren",
    # v1.7.82 (#1026): ein falsch erkanntes Gehalt von Hand korrigieren
    "gehalt_setzen",
    "quellen_aus_urls_korrigieren",
    "quellen_health_check",
    "quelle_handoff",
    "quellen_langzeit_auswertung",
    "custom_quelle_hinzufuegen",
    "custom_quellen_anzeigen",
    "custom_quelle_loeschen",
    "verwaiste_stellenrefs_bereinigen",
    # v1.7.9 (#763/#764): Bestands-Heilung fuer URL-Qualitaet und die
    # Divergenz zwischen applications.job_hash und application_jobs
    "stellen_dubletten_pruefen",
    "stellen_urls_heilen",
    "stellen_merkmale_nachziehen",
    "referenz_markieren",
    "referenz_bearbeiten",
    "referenz_entfernen",
    "referenzen_anzeigen",
    "referenzliste_exportieren",
    "bewerbungs_stellen_abgleichen",
    # v1.7.10/beta.9 (#778-#784, #774): Stabilisierungswelle 24.07.
    "kalibrierung_backtest",
    "suchperformance_auswerten",
    "kontakt_historie",
    "vermittler_historie",
    "erkenntnisse_ableiten",
    # #792: was PBP lernt, nachlesbar
    "lernprotokoll_anzeigen",
    "lerndaten_exportieren",
    "erkenntnisse_anzeigen",
    "erkenntnis_bestaetigen",
    # v1.7.11 (#804/D30): Termin-Dubletten im Bestand aufraeumen
    "termin_dubletten_bereinigen",
    "phantom_termine_bereinigen",
    "elwosa_fragen",
    "elwosa_prompt_kopieren",
    "profile_auflisten",
    "profil_wechseln",
    "neues_profil_erstellen",
    "profil_loeschen",
    "erfassung_fortschritt_lesen",
    "erfassung_fortschritt_speichern",
    "dokument_profil_extrahieren",
    "dokumente_zur_analyse",
    "extraktion_starten",
    "extraktion_ergebnis_speichern",
    "extraktion_anwenden",
    "extraktions_verlauf",
    "profil_exportieren",
    "profil_importieren",
    "aehnliche_stellen_finden",
    "aufwand_uebersicht",
    "bewerbung_stelle_entknuepfen",
    "bewerbung_stelle_verknuepfen",
    "bewerbung_stellen_anzeigen",
    "jobsuche_starten",
    "kontakt_anlegen",
    "kontakt_anzeigen",
    "kontakt_bearbeiten",
    "kontakt_entknuepfen",
    "kontakt_loeschen",
    "kontakt_verknuepfen",
    "kontakte_auflisten",
    "kontakte_zu_bewerbung",
    "interview_reflexion_speichern",
    # v1.7.12 (#824, D31): Mehrfach-Reflexionen + Auswertung
    "interview_reflexion_loeschen",
    "interview_lehren_auswerten",
    "issue_text_pruefen",
    "interview_reflexion_lesen",
    "interview_reflexionen_anzeigen",
    "kosten_anzeigen",
    "kosten_erfassen",
    "kosten_loeschen",
    "meeting_aufwand_setzen",
    "jobsuche_status",
    "stelle_analyse_loeschen",
    "stelle_reaktivieren",
    "stelle_wiedergaenger_pruefen",
    "umgang_mit_unbekannt_setzen",
    "todo_anlegen",
    # v1.7.12 (#814/#815, D35): Aufgaben vollwertig bedienbar
    "todo_bearbeiten",
    "todo_hinfaellig",
    "todo_details",
    "aufgaben_uebersicht",
    "todo_erledigen",
    "todo_reaktivieren",
    "todos_anzeigen",
    "komponenten_status",
    "komponente_installieren",
    "komponente_pfad_setzen",
    # v1.8.0 (#1093): Auto-Update
    "update_status",
    "update_einstellungen_setzen",
    "update_jetzt_installieren",
    "update_zurueckschalten",
    # v1.8.0 (#1131): Speicher & Downloads
    "speicher_anzeigen",
    "speicher_bereinigen",
    # v1.8.0 (#947): Mail-Ordner als Quelle
    "mail_quelle_anzeigen",
    "mail_quelle_einstellen",
    # v1.8.0 (#1080 Stufe 2): Firmen-Stammsatz
    "firmen_stamm_anzeigen",
    "firmen_vorschlaege_anzeigen",
    "firmen_stamm_bearbeiten",
    "plugins_anzeigen",
    "ablehnungsgruende_anzeigen",
    "ablehnungsgrund_anlegen",
    "ablehnungsgrund_umbenennen",
    "ablehnungsgruende_vereinheitlichen",
    "ablehnungsgrund_aktivieren_setzen",
    "ablehnungsgrund_loeschen",
    "ablehnungsgruende_wiederherstellen",
    "stellen_anzeigen",
    "fit_analyse",
    "bewerbung_erstellen",
    "bewerbung_status_aendern",
    "bewerbungen_anzeigen",
    "statistiken_abrufen",
    "suchkriterien_setzen",
    "blacklist_anwenden",
    "blacklist_wirkung",
    "blacklist_verwalten",
    "lebenslauf_exportieren",
    "termine_ics_exportieren",
    "lebenslauf_angepasst_exportieren",
    "fachprofil_exportieren",
    "anschreiben_exportieren",
    "gehalt_extrahieren",
    "gehaelter_neu_auswerten",
    "gehalt_marktanalyse",
    "firmen_recherche",
    "branchen_trends",
    "skill_gap_analyse",
    "ablehnungs_muster",
    "nachfass_planen",
    "muss_tor_setzen",
    "nachfass_anzeigen",
    "bewerbung_stil_tracken",
    "workflow_starten",
    "jobsuche_workflow_starten",
    "ersterfassung_starten",
    "expertenmodus_setzen",  # #1087 H21
    "werkzeugpakete",  # #1455 H50
    "stelle_einordnen",  # #1087 H29 (alter Name stelle_bewerten bleibt)
    "stelle_urteil_speichern",  # #1087 H29
    "jobtitel_speichern",  # #1087 H29
    "analyse_plan_erstellen",
    "dokumente_batch_analysieren",
    "dokumente_bulk_markieren",
    "bewerbungs_dokumente_erkennen",
    "jobtitel_verwalten",
    "lebenslauf_bewerten",
    "bewerbung_loeschen",
    "bewerbung_bearbeiten",
    "bewerbung_notiz",
    "bewerbung_notiz_drift",
    "bewerbung_notizen_zusammenfuehren",
    "bewerbung_details",
    "antwort_formulieren",
    "dokument_verknuepfen",
    "google_jobs_url",
    "linkedin_lauf_plan",
    "linkedin_treffer_uebernehmen",
    "linkedin_browser_search",
    "stelle_manuell_anlegen",
    "kennlerngespraech_abschliessen",
    "profil_report_exportieren",
    "suchkriterien_bearbeiten",
    "suchkriterien_anzeigen",
    "profil_suchbegriffe_abgleichen",  # v1.7.119 (#1054, C87)
    "profil_notizen_aufraeumen",  # v1.7.119 (#1056, D47)
    # v1.7.0-beta.32 (#564): Portal-spezifische Such-Profile
    "suchprofil_lesen",
    "suchprofil_aktualisieren",
    "suchprofile_auflisten",
    # v1.7.0-beta.37 (#599): Elwosa-Bridge
    "elwosa_lesen",
    "elwosa_schreiben",
    "elwosa_pause",
    "elwosa_tonfall",
    "elwosa_linie_vorschlagen",
    "elwosa_status",
    # v1.7.0-beta.39 (#608 + #606): Kontakt-Kategorien + Auto-Import
    "kontakt_kategorien_auflisten",
    "kontakt_kategorie_anlegen",
    "kontakt_kategorie_bearbeiten",
    "kontakt_kategorie_loeschen",
    "kontakte_aus_bestand_importieren",
    "kontakte_aus_bewerbungen_extrahieren",
    "scoring_konfigurieren",
    "score_verteilung_anzeigen",
    "scores_neu_berechnen",
    "schnellzugriff_setzen",
    "stilarchiv_kontext",
    "stilarchiv_outcome_setzen",
    "stilarchiv_speichern",
    "scoring_vorschau",
    "beschreibungen_nachladen_bestand",
    "bewerbungsbericht_exportieren",
    "keyword_vorschlaege",
    "pbp_diagnose",
    # v1.7.12 (#825, D32): Vollstaendigkeits-Befunde abweisbar
    "diagnose_befund_abweisen",
    # v1.7.12 (#797, E20): lose Dokumente auffindbar
    "dokumente_ohne_bewerbung",
    "recherche_notizen_zusammenfuehren",
    "recherche_speichern",
    # v1.5.4: Write-Back-Gaps (#443-#448)
    "meeting_hinzufuegen",
    "meeting_bearbeiten",
    "meeting_loeschen",
    "meetings_anzeigen",
    "email_verknuepfen",
    "email_loeschen",
    "emails_anzeigen",
    "stelle_bearbeiten",
    "stelle_mergen",
    "stil_auswertung",
    "dokument_entverknuepfen",
    "dokument_loeschen",
    # #1099: lesender Bericht ueber Dokument-Dateien (Expertenmodus)
    "dokument_dateien_uebersicht",
    "dokument_status_setzen",
    # v1.5.6: Scraper Health (#432)
    "schwelle_stufe_setzen",
    "sicherung_anlegen",
    "sicherungen_anzeigen",
    "scraper_diagnose",
    # v1.5.7: Journey-Abschluss (#453, #455)
    "follow_up_erledigen",
    "follow_up_hinfaellig",
    "follow_up_verschieben",
    # v1.7.12 (#816, D34): Nachfass-Inhalt nachtraeglich setzbar
    "follow_up_bearbeiten",
    "position_aus_bewerbung_uebernehmen",
    # v1.6.3: Anti-DB-Bypass-Pattern (#514)
    "stellen_bulk_bewerten",
    "pbp_capabilities",
    "pbp_grenze_melden",
    "privattermin_hinzufuegen",
    # v1.7.0-beta.56 (#425): Granulare KI-Steuerung
    "ki_features_lesen",
    "ki_features_setzen",
    "ablage_ordner",
    "dokument_regeln_pruefen",
    "ollama_autostart",
    "ollama_kontext",
    # #1396: Trefferquote der lokalen KI (nur lesend)
    "ki_lernstand",
    "fahrstrecken_verwalten",
    "ats_firmen_verwalten",
    "telemetrie_status",
    "telemetrie_setzen",
    "automatik_status",
    "automatik_setzen",
    "automatik_uebertragungen_pruefen",
    # v1.7.0-beta.60 (#636): MCP-Tool-Telemetrie fuer Hang/Timeout-Diagnose
    "pbp_mcp_diagnose",
    # v1.7.0-beta.60 (#631): Status-Wechsel-Datum nachtraeglich aenderbar
    "bewerbung_event_datum_setzen",
}

EXPECTED_PROMPT_NAMES = {
    "ersterfassung",
    "bewerbung_schreiben",
    "interview_vorbereitung",
    "profil_ueberpruefen",
    "profil_analyse",
    "willkommen",
    "jobsuche_workflow",
    "bewerbungs_uebersicht",
    "interview_simulation",
    "gehaltsverhandlung",
    "netzwerk_strategie",
    "profil_erweiterung",
    "ablehnungs_coaching",
    "auto_bewerbung",
    "faq",
    "bewerbung_vorbereitung",
    "profil_sync",
    "tipps_und_tricks",
    # v1.7.4 (#746, H17): Melde-Hilfe — Sofortloesung + anonymisierter Report
    "problem_melden",
    # #1112: die ganze Stellenliste gegen das Profil
    "stellen_abgleich",
    # v1.7.0-beta.37 (#599): Elwosa-Bridge-Prompts
    "elwosa_status_anzeigen",
    "elwosa_pause_anfordern",
    "elwosa_antworten",
    "elwosa_linie_lehren",
    "elwosa_zurueckholen",
    # v1.7.0-beta.58 (#634): Sammel-Prompt fuer alle Doku-Typen
    "dokumente_verarbeiten",
}

EXPECTED_RESOURCE_NAMES = {
    "profil://aktuell",
    "jobs://aktiv",
    "jobs://aussortiert",
    "bewerbungen://alle",
    "bewerbungen://statistik",
    "config://suchkriterien",
}


def _build_test_server(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    db = Database(db_path=tmp_path / "test.db")
    db.initialize()

    mcp = FastMCP("PBP Test")
    logger = logging.getLogger("test.mcp_registry")
    register_all(mcp, db, logger)
    register_resources(mcp, db, logger)
    register_prompts(mcp, db, logger)
    return mcp, db


async def _run_tool(mcp, name, arguments=None):
    if hasattr(mcp, "call_tool"):
        result = await mcp.call_tool(name, arguments or {})
    else:
        tool = await mcp.get_tool(name)
        result = await tool.run(arguments or {})
    if hasattr(result, 'structured_content') and result.structured_content:
        return result.structured_content
    # Fallback: parse text content
    import json
    for c in (result.content if hasattr(result, 'content') else []):
        if hasattr(c, 'text'):
            try:
                return json.loads(c.text)
            except (json.JSONDecodeError, TypeError):
                return {"text": c.text}
    return {}


def _collect_names(mcp):
    """Collect tool, prompt and resource names from the MCP server."""
    async def _gather():
        if hasattr(mcp, "list_tools"):
            tools = await mcp.list_tools()
        else:
            tools = list((await mcp.get_tools()).values())
        if hasattr(mcp, "list_prompts"):
            prompts = await mcp.list_prompts()
        else:
            prompts = list((await mcp.get_prompts()).values())
        if hasattr(mcp, "list_resources"):
            resources = await mcp.list_resources()
        else:
            resources = list((await mcp.get_resources()).values())
        return (
            {t.name for t in tools},
            {p.name for p in prompts},
            {str(r.uri) for r in resources},
        )
    return asyncio.run(_gather())


def test_mcp_registry_counts(tmp_path):
    """Server registriert alle erwarteten Tools, Prompts und Resources."""
    mcp, db = _build_test_server(tmp_path)
    try:
        tools, prompts, resources = _collect_names(mcp)
        assert len(tools) == 286  # #1496: +privattermin_hinzufuegen; #1455: +werkzeugpakete; #1396: +ki_lernstand; #1323: +ablehnungsgruende_wiederherstellen; #1307: +stellen_filter_verwalten; #1187: +browser_treffer_uebernehmen; #1184 d: +stellen_hinweise_verwalten; #1148 Punkt 13: -stelle_bewerten, -stelle_analyse_speichern, -jobtitel_vorschlagen; #1162: +dokument_typ_setzen; #1080: +firmen_stamm_anzeigen, +firmen_vorschlaege_anzeigen, +firmen_stamm_bearbeiten; #947: +mail_quelle_anzeigen, +mail_quelle_einstellen; #1131: +speicher_anzeigen, +speicher_bereinigen; #1093: +update_status, +update_einstellungen_setzen, +update_jetzt_installieren, +update_zurueckschalten; #792: +lernprotokoll_anzeigen, +lerndaten_exportieren; #1087 H21: +expertenmodus_setzen; H29: +3 neue Namen, alte bleiben; #1099: +dokument_dateien_uebersicht; #1098: +sicherung_anlegen, +sicherungen_anzeigen
        assert len(prompts) == 26  # v1.7.4 (#746): + problem_melden; #1112: + stellen_abgleich
        assert len(resources) == 6
    finally:
        db.close()
        os.environ.pop("BA_DATA_DIR", None)


def test_mcp_public_interface_names_are_stable(tmp_path):
    """Die oeffentliche MCP-Schnittstelle bleibt namentlich stabil."""
    mcp, db = _build_test_server(tmp_path)
    try:
        tools, prompts, resources = _collect_names(mcp)
        assert tools == EXPECTED_TOOL_NAMES
        assert prompts == EXPECTED_PROMPT_NAMES
        assert resources == EXPECTED_RESOURCE_NAMES
    finally:
        db.close()
        os.environ.pop("BA_DATA_DIR", None)


def test_representative_tools_smoke_run(tmp_path):
    """Mindestens ein repraesentatives Tool pro Modul laeuft auf leerer Test-DB."""
    mcp, db = _build_test_server(tmp_path)
    try:
        export_result = asyncio.run(_run_tool(mcp, "lebenslauf_exportieren", {}))
        assert "fehler" in export_result

        db.save_profile({"name": "Smoke Test"})

        profil_result = asyncio.run(_run_tool(mcp, "profil_status", {}))
        dokumente_result = asyncio.run(_run_tool(mcp, "dokumente_zur_analyse", {}))
        jobs_result = asyncio.run(_run_tool(mcp, "stellen_anzeigen", {}))
        bewerbungen_result = asyncio.run(_run_tool(mcp, "bewerbungen_anzeigen", {}))
        suche_result = asyncio.run(
            _run_tool(
                mcp,
                "suchkriterien_setzen",
                {"keywords_muss": ["Python"], "regionen": ["Hamburg"]},
            )
        )
        analyse_result = asyncio.run(_run_tool(mcp, "gehalt_marktanalyse", {}))

        assert profil_result["status"] == "vorhanden"
        assert dokumente_result["status"] == "ok"
        assert jobs_result["anzahl"] == 0
        assert bewerbungen_result["anzahl"] == 0
        assert suche_result["status"] == "gespeichert"
        assert analyse_result["anzahl"] == 0
    finally:
        db.close()
        os.environ.pop("BA_DATA_DIR", None)
