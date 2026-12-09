"""Der Messsatz zu #1268 (Trefferquote der Hilfe "Frag mich"): geschrieben am 09.12.2026 VOR jeder Aenderung an der Suche.

Drei Gruppen, alle in Alltagssprache. `erwartet` sind Kennungen oder Praefixe von Kennungen der Abschnitte (es genuegt
einer unter den ersten drei). Die Praefixe sind so kurz gewaehlt, dass sie die Kennung VOR und NACH dem Aufraeumen des
Wikis (#1356, Versionsmarken aus den Ueberschriften) treffen: `wiki:Tab-Stellen:aussortier_protokoll` passt auf
`..._v1_7_64_1010` wie auf die bereinigte Form.

* `KOMMENTAR`: die 15 Fragen aus dem Kommentar vom 10.11.2026 zu #1268. Der Kommentar nennt fuenf davon woertlich (die
  ersten fuenf hier); die anderen zehn sind nach demselben Muster ergaenzt (einfache Fragen eines Menschen ohne
  Technikwissen), weil die Liste des Reviews nicht ueberliefert ist.
* `PRUEFSATZ`: ungesehene Alltagsfragen. Die erwarteten Abschnitte sind aus der Titelliste gewaehlt, OHNE die Suche zu
  fragen. Sie wurden VOR dem Einstellen der Suche aufgeschrieben und danach nicht mehr geaendert. Wer die Suche an ihnen
  einstellt, misst sich selbst: dann eine neue Gruppe schreiben.
* `ERWARTET_FEHLEND`: Fragen zum Thema "Claude ist zu teuer / Limit erreicht / wie viel Claude sieht". Dazu gibt es beim
  Schreiben noch keinen Text (kommt mit dem Paket "karte" in 1.9.0-beta.2). Sie zaehlen NICHT als Fehlschlag; sobald der
  Text da ist, gehoeren sie mit ihrer Kennung in `PRUEFSATZ` (neue Gruppe).
"""

KOMMENTAR: list[tuple[str, list[str]]] = [
    # woertlich aus dem Kommentar
    ("Kann ich PBP ohne Claude benutzen?",
     ["faq:muss_claude_desktop_laufen", "wiki:FAQ:brauche_ich_ueberhaupt_eine_ki"]),
    ("Was ist der Expertenmodus?",
     ["wiki:Tab-Einstellungen:5_system"]),
    ("Wie erinnert mich PBP ans Nachfassen?",
     ["hilfe:bewerbungen:nachfassen", "wiki:Tab-Bewerbungen:follow_up_nachfass", "wiki:Tab-Aufgaben:nachfassungen_mit_inhalt",
      "wiki:Tab-Kalender:auto_followup"]),
    ("Warum findet die Suche nichts?",
     ["problem:die_jobsuche_findet_nichts", "wiki:FAQ:jobsuche_findet_nichts", "wiki:Jobportale:wenn_eine_quelle_nichts_liefert",
      "problem:eine_boerse_blockiert"]),
    ("Claude zeigt PBP nicht an",
     ["problem:claude_findet_die_pbp_werkzeuge_nicht", "wiki:FAQ:claude_zeigt_keine_pbp_tools"]),
    # nach demselben Muster ergaenzt
    ("Wo sehe ich meine Termine?",
     ["hilfe:kalender:termine", "wiki:Tab-Kalender:kalender", "wiki:Tab-Kalender:termine_in_einer_form"]),
    ("Wie lösche ich eine Bewerbung?",
     ["wiki:Tab-Bewerbungen:rueckweg_und_loeschen", "hilfe:bewerbungen:bewerbungen_verfolgen"]),
    ("Was macht die Datensicherung?",
     ["hilfe:einstellungen:datensicherung", "wiki:Tab-Einstellungen:datensicherung_und_ein_frueherer_stand",
      "faq:wie_hole_ich_einen_frueheren_stand_zurueck"]),
    ("Wie ändere ich meine Adresse?",
     ["hilfe:profil:dein_profil", "wiki:Tab-Profil:stammdaten"]),
    ("Warum hat eine Stelle so wenig Punkte?",
     ["hilfe:stellen:punkte_und_bewertung", "hilfe:suche:punkte", "wiki:Scoring:scoring_wie_die_punktzahl", "wiki:Tab-Stellen:punkte_fachwert",
      "wiki:Scoring:punkte_ein_wert"]),
    ("Wo stelle ich die Jobbörsen ein?",
     ["hilfe:einstellungen:quellen", "wiki:Tab-Einstellungen:1_quellen", "wiki:Jobportale:jobportale"]),
    ("Was ist eine Fit-Analyse?",
     ["wiki:Tab-Stellen:fit_analyse", "wiki:Tab-Bewerbungen:fit_analyse_pro_bewerbung", "wiki:Tab-Stellen:der_einstieg_zur_vertieften_analyse"]),
    ("Wie erledige ich eine Aufgabe?",
     ["hilfe:aufgaben:hinfaellig_oder_erledigt", "hilfe:aufgaben:alles_was_ansteht", "wiki:Tab-Aufgaben:was_du_in_der_zeile_tun_kannst"]),
    ("Wie füge ich einen Kontakt hinzu?",
     ["hilfe:kontakte:kontakte", "wiki:Tab-Kontakte:kontakte", "wiki:Tab-Kontakte:wann_ein_kontakt_entsteht", "wiki:Tab-Kontakte:import"]),
    ("Wie schalte ich das automatische Update aus?",
     ["hilfe:einstellungen:updates", "wiki:Updates:die_vier_stufen", "wiki:Updates:einstellungen_im_einzelnen",
      "wiki:FAQ:installiert_pbp_von_allein_updates"]),
]

PRUEFSATZ: list[tuple[str, list[str]]] = [
    ("Ich will keine Zeitarbeitsfirmen mehr sehen",
     ["hilfe:stellen:aussortieren", "wiki:Suchkriterien:blacklist", "wiki:Tab-Stellen:sperren_gehoert", "wiki:Tab-Stellen:eigene_ansichten_und_regeln",
      "wiki:Suchkriterien:minus_abzug", "hilfe:suche:suchbegriffe"]),
    ("Wo trage ich ein, was ich verdienen möchte?",
     ["wiki:Suchkriterien:gehalt_verguetung", "wiki:Suchkriterien:gehalt_und_saetze", "hilfe:suche:feinabstimmung"]),
    ("Mein Rechner ist zu langsam für die KI",
     ["wiki:Lokale-KI:welches_modell", "wiki:Lokale-KI:lokale_ai_ollama", "wiki:FAQ:brauche_ich_ueberhaupt_eine_ki", "wiki:Lokale-KI:abschalten"]),
    ("Wie bekomme ich eine Stelle aus einer Mail in PBP?",
     ["wiki:Mail-Ordner:", "hilfe:einstellungen:mail_ordner", "wiki:Jobportale:google_jobs_benachrichtigungen_per_mail", "wiki:Tab-Dokumente:e_mails"]),
    ("Ich habe den Job bekommen, was trage ich ein?",
     ["hilfe:bewerbungen:bewerbungen_verfolgen", "wiki:Tab-Bewerbungen:status_lifecycle"]),
    ("Wie sehe ich nur Teilzeitstellen?",
     ["wiki:Tab-Stellen:anstellungsform_und_umfang", "wiki:Tab-Stellen:umfang", "wiki:Tab-Stellen:auf_der_karte_und_in_den_filtern",
      "wiki:Tab-Stellen:suche_und_filter"]),
    ("Wie oft sollte ich nachfragen, wenn sich eine Firma nicht meldet?",
     ["hilfe:bewerbungen:nachfassen", "wiki:Tab-Bewerbungen:follow_up_nachfass", "wiki:Tab-Aufgaben:nachfassungen_mit_inhalt",
      "wiki:Tab-Kalender:auto_followup"]),
    ("Wo ist mein Anschreiben gespeichert?",
     ["wiki:Tab-Einstellungen:ausgabe_ordner", "wiki:Speicher-und-Downloads:den_ordner_fuer", "hilfe:einstellungen:speicher_downloads",
      "hilfe:bewerbungen:unterlagen", "wiki:Speicher-und-Downloads:die_orte"]),
    ("PBP startet nach dem Neustart des Computers nicht mehr",
     ["problem:das_dashboard_startet_nicht", "wiki:FAQ:dashboard_startet_nicht"]),
    ("Wie bekomme ich PBP wieder vom Computer runter?",
     ["wiki:Installation:pbp_wieder_entfernen", "wiki:Tab-Einstellungen:pbp_komplett_deinstallieren", "wiki:Tab-Einstellungen:gefahrenzone"]),
    ("Wie markiere ich eine Stelle als Favorit?",
     ["wiki:Tab-Stellen:pin_unpin"]),
    ("Woher weiß PBP, wie weit ich fahren muss?",
     ["hilfe:suche:fahrstrecke_und_fahrzeit", "wiki:Tab-Stellen:entfernung_gleitend", "wiki:Tab-Stellen:fahrstrecke_und_fahrzeit_statt",
      "wiki:Tab-Einstellungen:fahrstrecke_und_fahrzeit", "hilfe:suche:entfernung"]),
    ("Was bedeutet befristet bei einer Stelle?",
     ["wiki:Tab-Stellen:befristet"]),
    ("Wie zeige ich Claude eine Stellenanzeige, die ich gefunden habe?",
     ["prompt:auto_bewerbung", "wiki:FAQ:wie_sage_ich_claude"]),
    ("Ich habe mich verklickt und eine Bewerbung auf abgesagt gesetzt",
     ["hilfe:bewerbungen:bewerbungen_verfolgen", "wiki:Tab-Bewerbungen:rueckweg_und_loeschen"]),
    ("Kann ich das Dashboard dunkel machen?",
     ["wiki:Tab-Dashboard:heller_modus", "wiki:Tab-Einstellungen:6_erscheinungsbild", "hilfe:einstellungen:grundlagen"]),
    ("Wie sehe ich, welche Bewerbungen noch offen sind?",
     ["hilfe:bewerbungen:bewerbungen_verfolgen", "wiki:Tab-Bewerbungen:bewerbungen", "wiki:Tab-Bewerbungen:status_lifecycle",
      "wiki:Tab-Bewerbungen:nach_status_fragen"]),
    ("Ich finde mein Zeugnis nicht mehr in PBP",
     ["hilfe:dokumente:", "wiki:Tab-Dokumente:dokumente", "wiki:Tab-Dokumente:dokument_lifecycle"]),
    ("Warum zeigt PBP mir Stellen, die gar nicht passen?",
     ["hilfe:stellen:punkte_und_bewertung", "hilfe:suche:suchbegriffe", "wiki:Scoring:das_muss_tor", "wiki:Suchkriterien:muss_kriterium",
      "wiki:Tab-Stellen:bewertung_und_dein_urteil", "wiki:Suchkriterien:passen_die_listen"]),
    ("Wie oft sucht PBP von allein nach neuen Stellen?",
     ["wiki:Tab-Einstellungen:3_automatik", "wiki:Tab-Einstellungen:automatik_im_hintergrund"]),
    ("Wie drucke ich meinen Lebenslauf aus?",
     ["prompt:bewerbung_schreiben_lebenslauf", "hilfe:bewerbungen:unterlagen", "wiki:Tab-Bewerbungen:unterlagen_erstellen",
      "wiki:Tab-Profil:profil_report_export"]),
    ("Schickt Claude meine Daten an Firmen?",
     ["wiki:Tab-Einstellungen:2a_claude_cloud", "wiki:Tab-Einstellungen:7_datenschutz", "wiki:Jobportale:pbp_schickt_nichts_ab",
      "wiki:FAQ:bewirbt_sich_pbp_automatisch"]),
    ("Ich will die alten Stellen loswerden",
     ["wiki:Tab-Einstellungen:nur_den_stellen_bestand_leeren", "hilfe:stellen:aussortieren", "wiki:Tab-Einstellungen:daten_loeschen",
      "wiki:Jobportale:eine_quelle_abwaehlen", "faq:was_raeumt_pbp_auf", "wiki:Tab-Einstellungen:die_aufraeum_runde"]),
    ("Wo sehe ich, wie viele Absagen ich hatte?",
     ["hilfe:statistiken:statistiken", "wiki:Tab-Statistiken:statistiken", "wiki:Tab-Statistiken:outcome_quoten"]),
    ("Wie verknüpfe ich ein Dokument mit einer Bewerbung?",
     ["hilfe:dokumente:zuordnen", "wiki:Tab-Dokumente:verknuepfungen", "wiki:Tab-Dokumente:dateien_gehoeren_genau_einem_eintrag"]),
    ("Kann ich PBP auf einem Mac installieren?",
     ["wiki:Installation:macos", "wiki:FAQ:macos_python"]),
    ("Das Installieren bricht ab",
     ["wiki:Installation:wenn_etwas_nicht_klappt", "wiki:FAQ:das_installer_fenster", "wiki:FAQ:der_installer_meldet", "wiki:FAQ:der_installer_endet"]),
    ("Wie sage ich PBP, dass ich nur im Homeoffice arbeiten will?",
     ["wiki:Suchkriterien:remote_modus", "wiki:Tab-Stellen:entfernung_und_remote_einstellen", "hilfe:suche:entfernung"]),
    ("Wie bekomme ich Stellen von Indeed?",
     ["hilfe:einstellungen:quellen", "wiki:Jobportale:jobspy_aggregator", "wiki:Jobportale:jobportale", "wiki:Tab-Einstellungen:1_quellen",
      "wiki:Jobportale:etablierte_portale"]),
    ("Wie trage ich ein Vorstellungsgespräch ein?",
     ["hilfe:kalender:termine", "wiki:Tab-Kalender:termin_typen", "wiki:Tab-Kalender:termine_in_einer_form", "wiki:Tab-Kalender:kalender"]),
    ("Was passiert, wenn ich auf Aussortieren klicke?",
     ["hilfe:stellen:aussortieren", "wiki:Tab-Stellen:aussortieren_und_bearbeiten", "wiki:Tab-Stellen:aussortier_protokoll",
      "wiki:Tab-Einstellungen:4_ablehnungsgruende"]),
    ("Wie mache ich ein Übungsinterview?",
     ["prompt:interview_simulation", "prompt:interview_vorbereitung"]),
]

ERWARTET_FEHLEND: list[str] = [
    "Claude ist mir zu teuer, was kann ich tun?",
    "Ich habe mein Limit bei Claude erreicht",
    "Wie viel von meinen Daten sieht Claude?",
    "Warum verbraucht PBP so viele Nachrichten bei Claude?",
]
