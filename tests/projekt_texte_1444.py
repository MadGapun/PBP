"""Synthetische Anzeigentexte fuer #1444 (Projekt-Wiedergaenger ueber Vermittler).

Alle Texte sind erfunden. Sie bilden die Lage aus dem Issue nach: EIN Projekt,
von vier Vermittlern umformuliert ausgeschrieben (eigene Einleitung, eigener
Schluss, Aufgaben in anderen Worten, aber dieselben Fachwoerter und Eckdaten),
dazu Anzeigen fuer ANDERE Rollen im selben Fachgebiet und zwei weitere Projekte
desselben Vermittlers (gleiche Textbausteine, andere Aufgaben).
"""

_VERMITTLER_A_KOPF = (
    "Für unseren Kunden, ein Unternehmen der Verteidigungsindustrie, suchen wir "
    "ab sofort einen erfahrenen Freelancer. Wir sind ein inhabergeführter "
    "Projektdienstleister mit langjähriger Erfahrung in der Vermittlung von "
    "Spezialisten. ")
_VERMITTLER_A_FUSS = (
    " Interessiert? Dann senden Sie uns Ihr aktuelles Profil mit Stundensatz und "
    "Verfügbarkeit. Unser Team meldet sich innerhalb von zwei Werktagen.")
_VERMITTLER_B_KOPF = (
    "Projektangebot: Im Auftrag eines Endkunden aus dem Rüstungsumfeld besetzen "
    "wir eine spannende Position. Als Partner für Technologieprojekte begleiten "
    "wir Freiberufler seit vielen Jahren. ")
_VERMITTLER_B_FUSS = (
    " Bewerben Sie sich gern direkt über unser Portal, wir freuen uns auf "
    "Ihre Unterlagen und stehen für Rückfragen telefonisch bereit.")
_VERMITTLER_C_KOPF = (
    "Neues Projekt für Selbstständige. Unser Kunde ist ein namhafter Konzern im "
    "Bereich Defense. Wir bieten faire Konditionen und schnelle Abrechnung. ")
_VERMITTLER_C_FUSS = (
    " Klingt das nach dir? Schick uns dein Profil, und wir besprechen alles "
    "Weitere in einem kurzen Telefonat.")
_VERMITTLER_D_KOPF = (
    "Unternehmenskunde sucht Unterstützung. Wir vermitteln IT-Experten in "
    "anspruchsvolle Vorhaben bei Industriekunden in ganz Deutschland. ")
_VERMITTLER_D_FUSS = (
    " Wir freuen uns auf deine Kontaktaufnahme per Mail oder über das "
    "Kontaktformular auf unserer Webseite.")

# --- Das Projekt, viermal umformuliert --------------------------------------

PROJEKT_KOPIEN = {
    "vermittler_a": _VERMITTLER_A_KOPF + (
        "Projekt: SAP PDM/PLM Berater für eine S/4HANA Greenfield Einführung. "
        "Aufgaben: Aufnahme der Anforderungen im Produktdatenmanagement und "
        "Durchführung der Fit-to-Standard Workshops nach SAP Activate. "
        "Konzeption des Statusnetzes für Materialstämme und Stücklisten. "
        "Abstimmung des Variantenmanagements mit Konstruktion und Fertigung. "
        "Spezifikation der RICEFW-Objekte und Begleitung der Entwickler. "
        "Sicherstellung eines Clean Core Ansatzes ohne Modifikationen. "
        "Begleitung von Integrationstests, Datenmigration und Schulung der Keyuser. "
        "Anforderungen: mehrjährige Projekterfahrung in SAP PLM, Kenntnisse in "
        "Dokumentenverwaltung, Änderungsdienst und Klassifizierung, sicheres "
        "Deutsch. Eckdaten: Start 30.11.2026, Ende 31.12.2027, Auslastung "
        "1.300 Stunden, überwiegend remote, gelegentlich vor Ort.") + _VERMITTLER_A_FUSS,
    "vermittler_b": _VERMITTLER_B_KOPF + (
        "Rolle: SAP PLM / PDM Consultant (S/4HANA Greenfield). Ihre Aufgaben: "
        "Sie erheben die Anforderungen im Produktdatenmanagement und moderieren "
        "Fit-to-Standard Workshops entlang SAP Activate. Sie konzipieren das "
        "Statusnetz für Materialstämme und Stücklisten und stimmen das "
        "Variantenmanagement mit Konstruktion und Fertigung ab. Sie spezifizieren "
        "RICEFW-Objekte, achten auf Clean Core ohne Modifikationen und begleiten "
        "Integrationstests, Datenmigration sowie die Schulung der Keyuser. "
        "Ihr Profil: Projekterfahrung in SAP PLM, Dokumentenverwaltung, "
        "Änderungsdienst, Klassifizierung, sehr gutes Deutsch. Start 30.11.2026 "
        "bis 31.12.2027, rund 1.300 Stunden, 100 Prozent remote möglich.") + _VERMITTLER_B_FUSS,
    "vermittler_c": _VERMITTLER_C_KOPF + (
        "Gesucht: SAP PLM Experte (PDM) im S/4HANA Greenfield Programm. "
        "Was du machst: Anforderungsaufnahme Produktdatenmanagement, Fit-to-Standard "
        "Workshops gemäß SAP Activate, Design des Statusnetzes für Materialstämme "
        "und Stücklisten, Variantenmanagement gemeinsam mit Konstruktion und "
        "Fertigung, Spezifikation von RICEFW-Objekten, Clean Core statt "
        "Modifikationen, Integrationstests, Datenmigration, Keyuser-Schulung. "
        "Was du mitbringst: SAP PLM Projekterfahrung, Dokumentenverwaltung, "
        "Änderungsdienst, Klassifizierung, Deutsch fließend. Laufzeit 30.11.2026 "
        "bis 31.12.2027, Volumen 1.300 Stunden, 80 Prozent remote, 20 Prozent "
        "vor Ort.") + _VERMITTLER_C_FUSS,
    "vermittler_d": _VERMITTLER_D_KOPF + (
        "SAP PDM/PLM Spezialist für S/4HANA Greenfield gesucht. Schwerpunkte: "
        "Anforderungen im Produktdatenmanagement erheben, Fit-to-Standard "
        "Workshops (SAP Activate) leiten, Statusnetz für Materialstämme und "
        "Stücklisten entwerfen, Variantenmanagement mit Konstruktion und "
        "Fertigung abstimmen, RICEFW-Objekte spezifizieren, Clean Core "
        "sicherstellen, Integrationstests und Datenmigration begleiten, Keyuser "
        "schulen. Erfahrung mit SAP PLM, Dokumentenverwaltung, Änderungsdienst "
        "und Klassifizierung erforderlich. Beginn 30.11.2026, Ende 31.12.2027, "
        "1.300 Stunden.") + _VERMITTLER_D_FUSS,
}

# --- Andere Rollen im selben Fachgebiet (duerfen NICHT anschlagen) ----------

ANDERE_ROLLEN = {
    "plm_support": _VERMITTLER_A_KOPF + (
        "Projekt: SAP PLM Support im Second Level Betrieb. Aufgaben: Bearbeitung "
        "von Störungsmeldungen im Ticketsystem, Analyse von Fehlern in der "
        "Dokumentenverwaltung, Pflege von Berechtigungen, Unterstützung der "
        "Anwender bei Fragen zum Änderungsdienst, Dokumentation von Lösungen in "
        "der Wissensdatenbank, Rufbereitschaft im Wechsel. Anforderungen: "
        "Erfahrung im Anwendungsbetrieb, ITIL Grundkenntnisse, Deutsch. "
        "Laufzeit zwölf Monate, Verlängerung möglich.") + _VERMITTLER_A_FUSS,
    "sap_mm": _VERMITTLER_B_KOPF + (
        "Rolle: SAP MM Berater für ein Rollout Projekt. Ihre Aufgaben: Sie "
        "betreuen Einkauf und Bestandsführung, passen Bestellprozesse an, "
        "migrieren Lieferantenstämme und Konditionen und schulen Anwender in "
        "den Werken. Ihr Profil: Erfahrung in SAP MM und Logistik, Kenntnisse "
        "in Rechnungsprüfung und Bestandsbewertung, Reisebereitschaft. Start "
        "im Januar, Laufzeit neun Monate.") + _VERMITTLER_B_FUSS,
    "teamcenter": _VERMITTLER_C_KOPF + (
        "Gesucht: PLM Architekt Teamcenter. Was du machst: Weiterentwicklung "
        "der Teamcenter Landschaft, Anbindung von CAD Systemen, Konfiguration "
        "von Workflows und Freigabeprozessen, Betreuung von Upgrades, "
        "Abstimmung mit der Konstruktion. Was du mitbringst: tiefe Kenntnisse "
        "in Teamcenter, Erfahrung mit Datenmodellen und Schnittstellen, gutes "
        "Englisch. Laufzeit sechs Monate mit Option.") + _VERMITTLER_C_FUSS,
    "plm_greenfield_andere_firma": _VERMITTLER_D_KOPF + (
        "SAP PLM Berater für eine S/4HANA Einführung im Maschinenbau. Schwerpunkte: "
        "Prozessaufnahme in der Entwicklung, Einführung des Engineering Change "
        "Managements, Aufbau der Dokumentenverwaltung, Anbindung des CAD "
        "Systems, Abstimmung mit dem Qualitätsmanagement, Begleitung des "
        "Go-Live. Erfahrung mit SAP PLM und Engineering Prozessen erforderlich. "
        "Beginn im Frühjahr, Laufzeit zwölf Monate.") + _VERMITTLER_D_FUSS,
}

# --- Derselbe Vermittler, andere Projekte (gleiche Textbausteine) -----------

GLEICHER_VERMITTLER_ANDERES_PROJEKT = {
    "a_netzwerk": _VERMITTLER_A_KOPF + (
        "Projekt: Netzwerkadministrator für den Umbau eines Rechenzentrums. "
        "Aufgaben: Planung der Verkabelung, Konfiguration von Switches und "
        "Firewalls, Migration der Serverlandschaft, Dokumentation. "
        "Anforderungen: Erfahrung mit Routing und Switching, Zertifizierungen "
        "von Vorteil, Deutsch. Eckdaten: Start 01.02.2027, sechs Monate.") + _VERMITTLER_A_FUSS,
    "a_controlling": _VERMITTLER_A_KOPF + (
        "Projekt: SAP FI/CO Berater für ein Controlling Vorhaben. Aufgaben: "
        "Konzeption der Kostenstellenrechnung, Einführung einer Profit Center "
        "Struktur, Abstimmung mit dem Finanzbereich, Testmanagement, "
        "Anwenderschulung. Anforderungen: Erfahrung in SAP FI/CO, Deutsch. "
        "Eckdaten: Start 15.01.2027, Laufzeit acht Monate.") + _VERMITTLER_A_FUSS,
}
