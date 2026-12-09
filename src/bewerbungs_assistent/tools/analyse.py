"""Erweiterte KI-Features, Diagnose und Telemetrie (#169: Scoring-Regler)."""

import json
import re
from ..services.typed_ids import kurz_job_kennung as _kurz
from ..services.nutzerfuehrung import kein_profil, leer
from ..services.profile_service import stufe_heute
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path


from ..services import werkzeug_katalog as _werkzeug_katalog
from ..services.dashboard_link import dashboard_link as _dashboard_link
from ..services import profilgrenze as _pg  # #1338


def _werkzeugzahlen(mcp) -> tuple:
    """(alle registrierten, im Alltagsmodus sichtbare) Werkzeuge — zur Laufzeit gezaehlt (#1148)."""
    import asyncio

    async def _zaehlen():
        lokal = getattr(mcp, "local_provider", None)
        alle = len(await lokal.list_tools()) if lokal is not None else None
        sichtbar = len(await mcp.list_tools())
        return alle, sichtbar

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_zaehlen())
    # In diesem Thread laeuft schon eine Schleife: in einem eigenen Thread zaehlen.
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(_zaehlen())).result(timeout=15)


def register(mcp, db, logger):
    """Register all 9 analysis/KI-feature tools."""
    from . import ki_gate, get_recent_tool_calls, get_slow_tool_calls

    def _persist_recherche(kategorie, text, bewerbung_id="", job_hash=""):
        """#674 Ein-Schritt-Persistenz: legt eine Analyse als research_notes-
        Eintrag ab, sobald eine Bewerbung oder Stelle angegeben ist. Bindet bei
        einer Bewerbung ohne expliziten job_hash die verknuepfte Stelle mit.
        Gibt das Ziel-Dict zurueck oder None (nichts persistiert)."""
        if not bewerbung_id and not job_hash:
            return None
        ziel_job = job_hash
        if bewerbung_id and not job_hash:
            app = _pg.bewerbung_des_aktiven_profils(db, bewerbung_id)
            if app and app.get("job_hash"):
                ziel_job = app["job_hash"]
        nid = db.add_research_note(
            kategorie, text,
            bewerbung_id=bewerbung_id or None,
            job_hash=ziel_job or None,
        )
        ziele = []
        if bewerbung_id:
            ziele.append(f"Bewerbung {bewerbung_id}")
        if ziel_job:
            ziele.append(f"Stelle {str(ziel_job)[:8]}")
        return {"id": nid, "kategorie": kategorie, "gespeichert_in": ziele,
                "ziel": "research_notes-Tabelle (Abschnitt 'Recherchen')"}

    @mcp.tool()
    def gehalt_extrahieren(job_hash: str) -> dict:
        """Extrahiert Gehaltsinformationen aus einer Stellenbeschreibung.

        Durchsucht den Text nach Gehaltsangaben (Jahresgehalt, Tagessatz,
        Stundenlohn). Falls keine Angabe gefunden wird, erstellt eine Schätzung
        basierend auf Jobtitel und Standort. Speichert die Daten in der DB.

        Args:
            job_hash: Hash der Stelle aus stellen_anzeigen()
        """
        from ..job_scraper import extract_salary_from_text, estimate_salary

        job = db.get_job(job_hash)
        if not job:
            return {"fehler": "Stelle nicht gefunden. Prüfe den Hash mit stellen_anzeigen()."}

        text = (job["description"] or "") + " " + (job["salary_info"] or "") + " " + (job["title"] or "")

        # Try extraction first
        salary_min, salary_max, salary_type = extract_salary_from_text(text)
        is_estimated = False

        # Fallback: estimate if not found
        if salary_min is None:
            salary_min, salary_max, salary_type = estimate_salary(
                job["title"] or "", job.get("employment_type", ""), job.get("location", "")
            )
            is_estimated = True

        if salary_min is None:
            return {
                "status": "nicht_gefunden",
                "stelle": job["title"],
                "firma": job["company"],
                "hinweis": "Keine Gehaltsangabe erkannt und keine Schätzung möglich. "
                           "Du kannst Claude bitten, den Text manuell zu analysieren.",
                "salary_info_text": job.get("salary_info", ""),
            }

        # Save to database.
        # v1.7.82 (#1026): der Rueckgabewert wird GELESEN. Ein von Hand
        # gesetztes Gehalt weist den automatischen Lauf ab, und die
        # nachgelagerte Direktschreibung unten wuerde sonst an der
        # Abweisung vorbei doch noch schreiben — also genau der
        # DB-Bypass, gegen den #514 gebaut ist.
        geschrieben = db.save_salary_data(
            job_hash, salary_min, salary_max, salary_type)
        if not geschrieben:
            return {
                "status": "von_hand_gesetzt",
                "stelle": job["title"],
                "firma": job["company"],
                "hinweis": (
                    "Für diese Stelle wurde das Gehalt von Hand gesetzt — "
                    "der automatische Wert überschreibt es nicht. Zum "
                    "Ändern: gehalt_setzen(...), zum Freigeben "
                    "gehalt_setzen(..., loeschen=True)."),
                "erkannt": {"min": salary_min, "max": salary_max,
                            "art": salary_type, "geschaetzt": is_estimated},
            }
        if is_estimated:
            conn = db.connect()
            target_hash = db.resolve_job_hash(job_hash)
            conn.execute(
                "UPDATE jobs SET salary_estimated=1 WHERE hash=?", (target_hash,)
            )
            conn.commit()

        # v1.7.118 (#1055): der Vergleich las die Job-Praeferenzen am
        # Profil — eine zweite Ablage ohne Eingabefeld, die seit der
        # Ersterfassung nie nachgezogen wurde. Gemessen standen dort
        # 80.000, auf der Einstellungsseite 75.000. Es gilt die
        # Einstellungsseite (Nutzervorgabe 17.09.2026).
        from ..services import praeferenzen_quelle as _pq
        wunsch = _pq.wunschwerte(db)
        vergleich = {}
        if wunsch:
            if salary_type in ("jaehrlich", "jahr") and wunsch.get("min_gehalt"):
                min_g = wunsch["min_gehalt"]
                vergleich["dein_minimum"] = min_g
                vergleich["passt"] = salary_max >= min_g
                if wunsch.get("ziel_gehalt"):
                    vergleich["dein_ziel"] = wunsch["ziel_gehalt"]
            elif salary_type in ("taeglich", "tag") and wunsch.get("min_tagessatz"):
                min_t = wunsch["min_tagessatz"]
                vergleich["dein_minimum"] = min_t
                vergleich["passt"] = salary_max >= min_t
            if vergleich:
                vergleich["quelle"] = "Suchkriterien (Suche & Bewertung)"

        return {
            "status": "geschaetzt" if is_estimated else "extrahiert",
            "stelle": job["title"],
            "firma": job["company"],
            "gehalt_min": salary_min,
            "gehalt_max": salary_max,
            "gehalt_typ": salary_type,
            "geschaetzt": is_estimated,
            "vergleich_mit_profil": vergleich,
        }

    @mcp.tool()
    def gehalt_marktanalyse() -> dict:
        """Analysiert die BELEGTEN Gehaltsangaben der gesammelten Stellenangebote.

        Zeigt Durchschnitt, Median, Spanne — getrennt nach Festanstellung
        und Freelance. Vergleicht mit deinen Gehaltsvorstellungen.
        Geschätzte Werte (feste Standardspanne ohne Beleg) zählen nicht mit;
        die Antwort nennt, wie viele es waren, und sagt, wenn zu wenige
        belegte Angaben da sind, um von einer Marktzahl zu sprechen.
        """
        stats = db.get_salary_statistics()
        # #1055: aus den Suchkriterien, nicht aus den Praeferenzen.
        from ..services import praeferenzen_quelle as _pq
        wunsch = _pq.wunschwerte(db)
        if wunsch:
            stats["deine_vorstellungen"] = {
                "min_gehalt": wunsch.get("min_gehalt"),
                "ziel_gehalt": wunsch.get("ziel_gehalt"),
                "min_tagessatz": wunsch.get("min_tagessatz"),
                "ziel_tagessatz": wunsch.get("ziel_tagessatz"),
                "quelle": "Suchkriterien (Suche & Bewertung)",
            }
        stats["tipp"] = (
            "Belegte Gehaltsangaben stammen aus der Anzeige selbst; geschätzte Werte "
            "(eine feste Standardspanne je Titel) zählen hier nicht mit. "
            "Nutze gehalt_extrahieren(job_hash) um einzelne Stellen gezielt zu analysieren."
        )
        return stats

    @mcp.tool()
    def firmen_recherche(firma: str, bewerbung_id: str = "", job_hash: str = "") -> dict:
        """Recherchiert Informationen über eine Firma anhand der gesammelten Stellendaten.

        Aggregiert alle bekannten Jobs, Standorte, Gehälter und Remote-Level
        für die angegebene Firma.

        Args:
            firma: Name der Firma (oder Teil davon)
            bewerbung_id: Optional — wird die Recherche im selben Aufruf an diese
                Bewerbung gespeichert (#674, Kategorie 'firmenrecherche').
            job_hash: Optional — speichert die Recherche an diese Stelle.
        """
        jobs = db.get_company_jobs(firma)
        if not jobs:
            return {
                "status": "keine_daten",
                "firma": firma,
                "hinweis": "Keine Stellen von dieser Firma in der Datenbank. "
                           "Starte eine Jobsuche oder prüfe den Firmennamen.",
            }

        standorte = list(set(j.get("location", "unbekannt") for j in jobs if j.get("location")))
        quellen = list(set(j.get("source", "unbekannt") for j in jobs))
        remote_levels = [j.get("remote_level", "unbekannt") for j in jobs]
        scores = [j.get("score", 0) for j in jobs]
        # #1147: eine geschaetzte Spanne ist keine Auskunft ueber diese Firma
        # (die feste Standardspanne gilt fuer jede Stelle ohne Titeltreffer).
        gehalt_jobs = [j for j in jobs
                       if j.get("salary_min") and not j.get("salary_estimated")]
        gehalt_geschaetzt = sum(
            1 for j in jobs if j.get("salary_min") and j.get("salary_estimated"))

        result = {
            "status": "ok",
            "firma": firma,
            "stellen_gesamt": len(jobs),
            "stellen_aktiv": sum(1 for j in jobs if j.get("is_active")),
            "standorte": standorte,
            "quellen": quellen,
            "remote_level": {r: remote_levels.count(r) for r in set(remote_levels)},
            "score_durchschnitt": round(sum(scores) / len(scores)) if scores else 0,
            "score_best": max(scores) if scores else 0,
            "stellen": [
                {"titel": j["title"], "standort": j.get("location"), "score": j.get("score", 0),
                 "remote": j.get("remote_level"), "hash": j["hash"]}
                for j in sorted(jobs, key=lambda x: x.get("score", 0), reverse=True)[:10]
            ],
        }
        if gehalt_jobs:
            result["gehaltsspanne"] = {
                "min": min(j["salary_min"] for j in gehalt_jobs),
                "max": max((j.get("salary_max") or j["salary_min"]) for j in gehalt_jobs),
            }
        if gehalt_geschaetzt:
            result["gehalt_geschaetzt_stellen"] = gehalt_geschaetzt
            result["gehalt_hinweis"] = (
                f"{gehalt_geschaetzt} {'Stelle' if gehalt_geschaetzt == 1 else 'Stellen'} "
                "mit geschätztem Gehalt (feste Standardspanne, kein Beleg) "
                f"{'ist' if gehalt_geschaetzt == 1 else 'sind'} nicht mitgezählt.")
        # #674: optionale Ein-Schritt-Persistenz
        if bewerbung_id or job_hash:
            teile = [f"Firmen-Recherche {firma}: {result['stellen_gesamt']} Stellen "
                     f"({result['stellen_aktiv']} aktiv)."]
            if standorte:
                teile.append("Standorte: " + ", ".join(standorte[:5]) + ".")
            if result.get("gehaltsspanne"):
                teile.append(f"Gehalt: {result['gehaltsspanne']['min']}-"
                             f"{result['gehaltsspanne']['max']}.")
            teile.append(f"Quellen: {', '.join(quellen)}. Score best "
                         f"{result['score_best']}, Schnitt {result['score_durchschnitt']}.")
            ziel = _persist_recherche("firmenrecherche", " ".join(teile),
                                      bewerbung_id, job_hash)
            if ziel:
                result["gespeichert_als"] = ziel
        return result

    @mcp.tool()
    def branchen_trends(bewerbung_id: str = "") -> dict:
        """Analysiert gefragte Skills und Technologien in den gesammelten Stellenangeboten.

        Zählt Skill-Keywords in allen aktiven Job-Beschreibungen und vergleicht
        mit deinem Profil (Match/Gap-Analyse).

        Args:
            bewerbung_id: Optional — speichert die Markt-Analyse im selben Aufruf
                an diese Bewerbung (#674, Kategorie 'markt').
        """
        # #1104: gezaehlt werden ANZEIGEN je Begriff, nicht Vorkommen —
        # sonst lag ein Begriff, der mehrfach je Anzeige steht, ueber 100 %.
        # Die Begriffe kommen aus dem Extraktor mit Positivliste und
        # Wortgrenzen (#963), erweitert um Profil und Bestand (#971) — nicht
        # aus einer festen Liste einer Fachrichtung ("KI" traf "Skills",
        # "REST" traf "Restaurant", und fuer eine Pflegekraft meldete die
        # Luecke CAD-Systeme).
        from ..services import stellen_skills as _sk
        descriptions = db.get_skill_frequency()
        if not descriptions:
            return {
                "status": "keine_daten",
                "hinweis": "Noch keine Stellenangebote vorhanden. Starte zuerst eine Jobsuche.",
            }
        total_jobs = len(descriptions)
        profile = db.get_profile()
        if total_jobs < _sk.MIN_ANZEIGEN:
            return {
                "status": "zu_wenig_daten",
                "analysierte_stellen": total_jobs,
                "hinweis": (f"Erst {total_jobs} Stelle(n) mit Anzeigentext — zu wenig, "
                            "um von Trends oder Lücken zu sprechen."),
            }
        vok = _sk.vokabular(db, profile)
        trend_counts = Counter()
        anzeige_form: dict = {}
        for text in descriptions:
            gesehen = set()
            for begriff in _sk.extrahiere_skills(text, vok):
                schluessel = _sk.grundform(begriff)
                if schluessel in gesehen:
                    continue
                gesehen.add(schluessel)
                trend_counts[schluessel] += 1
                anzeige_form.setdefault(schluessel, Counter())[begriff] += 1

        def _name(schluessel):
            return anzeige_form[schluessel].most_common(1)[0][0]

        # Compare with user skills
        user_skills = []
        skill_gap = []
        if profile:
            user_skills = {_sk.grundform(s["name"]) for s in profile.get("skills", [])
                           if s.get("name")}
            for schluessel, count in trend_counts.most_common(30):
                if schluessel not in user_skills and count >= 2:
                    skill_gap.append({"skill": _name(schluessel), "nachfrage": count})

        top_20 = [
            {"skill": _name(k), "nennungen": count,
             "prozent_jobs": round(count / total_jobs * 100, 1)}
            for k, count in trend_counts.most_common(20)
        ]

        ergebnis = {
            "status": "ok",
            "analysierte_stellen": total_jobs,
            "top_skills": top_20,
            "skill_gap": skill_gap[:10] if skill_gap else [],
            "tipp": "Skills die im Markt gefragt sind aber in deinem Profil fehlen, "
                    "sind unter 'skill_gap' aufgelistet.",
        }
        # #674: optionale Ein-Schritt-Persistenz
        if bewerbung_id:
            top = ", ".join(f"{s['skill']} ({s['nennungen']})" for s in top_20[:8])
            gap = ", ".join(g["skill"] for g in (skill_gap[:8] or []))
            txt = f"Markt-Trends ({total_jobs} Stellen). Top-Skills: {top}."
            if gap:
                txt += f" Lücken im Profil: {gap}."
            ziel = _persist_recherche("markt", txt, bewerbung_id)
            if ziel:
                ergebnis["gespeichert_als"] = ziel
        return ergebnis

    @mcp.tool()
    def skill_gap_analyse(job_hash: str = "", bewerbung_id: str = "") -> dict:
        """Vergleicht dein Profil mit einer Stelle oder allen aktiven Stellen.

        Zeigt welche Skills dir fehlen, welche gut passen, und gibt
        konkrete Empfehlungen welche Kompetenzen du ergänzen solltest.

        Args:
            job_hash: Hash einer spezifischen Stelle (leer = alle aktiven Stellen analysieren)
            bewerbung_id: Optional — speichert die Gap-Analyse im selben Aufruf an
                diese Bewerbung (#674, Kategorie 'skillgap').
        """
        profile = db.get_profile()
        if not profile:
            return kein_profil()

        user_skills = set()
        for s in profile.get("skills", []):
            user_skills.add(s["name"].lower())
        # Add technologies from positions
        for pos in profile.get("positions", []):
            if pos.get("technologies"):
                for tech in re.split(r"[,;/\s]+", pos["technologies"]):
                    if len(tech) > 1:
                        user_skills.add(tech.strip().lower())

        if job_hash:
            job = db.get_job(job_hash)
            if not job:
                return {"fehler": "Stelle nicht gefunden. Prüfe den Hash mit stellen_anzeigen()."}
            jobs = [job]
        else:
            jobs = db.get_active_jobs()[:50]

        if not jobs:
            return {"fehler": "Keine aktiven Stellen vorhanden. Starte zuerst eine Jobsuche."}

        # v1.7.24 (#963 Befund 2): die alte Zerlegung nahm JEDES
        # grossgeschriebene Wort — im Deutschen also jedes Substantiv
        # und jedes Wort am Satzanfang. Ergebnis waren "sie", "kein",
        # "aufgaben", "urlaub", "okt" als Kompetenzen, waehrend die
        # echten Anforderungen (Systems Engineering, IEC 62304) fehlten
        # oder als abgerissenes Fragment dastanden.
        from ..services.stellen_skills import (
            MINDEST_BEGRIFFE, extrahiere_skills, grundform, ist_stellentitel_wort,
            quote_belastbar, vokabular,
        )
        # v1.7.30 (#971): das Vokabular kommt aus Profil und Bestand,
        # nicht mehr nur aus der kuratierten Liste. Fuer Pflege,
        # Erziehung und Grafik erkannte die Liste NULL Begriffe — sie
        # deckt ein Berufsfeld ab. Was in einem Feld gefragt ist, steht
        # in den Anzeigen, die PBP ohnehin gesammelt hat.
        _vok = vokabular(db=db, profil=profile)
        # v1.7.65 (#1005): Flexionsformen sind EIN Begriff. `system`,
        # `systeme` und `systemen` standen im belegten Fall als drei
        # getrennte Kompetenzen in derselben Auswertung und blaehten
        # damit auch den Nenner der Quote. Gruppiert wird ueber einen
        # Schluessel; ANGEZEIGT wird die haeufigste tatsaechlich
        # vorkommende Form — ein erfundenes Wort in einer Auswertung
        # waere dieselbe Klasse Fehler wie eine erfundene Zahl (#987).
        _je_gruppe: dict[str, Counter] = {}
        for job in jobs:
            _txt = ((job.get("description") or "") + chr(10)
                    + (job.get("title") or ""))
            for begriff in extrahiere_skills(_txt, _vok):
                # #1417 T5: der eigene Stellentitel ist keine fehlende Kompetenz
                if ist_stellentitel_wort(begriff, job.get("title") or ""):
                    continue
                _je_gruppe.setdefault(grundform(begriff), Counter())[begriff] += 1
        required_skills = Counter()
        for _formen in _je_gruppe.values():
            _label, _ = _formen.most_common(1)[0]
            required_skills[_label] = sum(_formen.values())

        # Classify skills
        from ..services.profil_begriffe import Profilbegriffe
        _belegt = Profilbegriffe(profile)
        matches = []
        gaps = []
        for skill, count in required_skills.most_common(50):
            # #1390: dieselbe Prüfung wie `lebenslauf_bewerten` (#1385):
            # ganze Wörter, Wortstämme, Abkürzungen in beide Richtungen,
            # Titel, Aufgaben, Erfolge UND Projekte des Profils.
            if not _belegt.ist_brauchbar(skill):
                continue
            if (skill in user_skills
                    or (len(skill) >= 5 and any(skill in us for us in user_skills))
                    or _belegt.ist_belegt(skill)):
                matches.append({"skill": skill, "nachfrage": count})
            elif count >= 2 or (job_hash and count >= 1):
                gaps.append({"skill": skill, "nachfrage": count})

        # Calculate match percentage
        total_relevant = len(matches) + len(gaps)
        match_pct = round(len(matches) / total_relevant * 100) if total_relevant > 0 else 0

        result = {
            "status": "ok",
            "analysierte_stellen": len(jobs),
            "vorhandene_skills": matches[:15],
            "fehlende_skills": gaps[:15],
            "deine_skills_gesamt": len(user_skills),
        }
        # v1.7.65 (#1005): die Quote nur, wenn sie eine Grundlage hat.
        # `quote_belastbar` gab es seit v1.7.30 — sie wurde IMPORTIERT
        # und nie aufgerufen. Eine Regel, die nicht laeuft, ist keine
        # Regel (DoD 8c); genau deshalb konnte eine Prozentzahl aus vier
        # Rauschbegriffen entstehen und wie eine Kennzahl aussehen.
        if quote_belastbar(total_relevant):
            result["match_prozent"] = match_pct
        else:
            result["match_prozent"] = None
            result["quote_hinweis"] = (
                f"Keine Quote: nach dem Aussieben blieben nur "
                f"{total_relevant} verwertbare Begriffe (nötig sind "
                f"{MINDEST_BEGRIFFE}). Eine Prozentzahl daraus sähe aus "
                "wie eine Kennzahl und wäre keine.")
        # AK 3: die Fallzahl gehoert an die Zahl, nicht in eine
        # Fussnote. Ein Befund aus EINER Anzeige ist kein Trend.
        if len(jobs) == 1:
            result["grundlage"] = (
                "Einzelbefund aus einer Stelle — keine Statistik. Für ein "
                "Muster über den Bestand: skill_gap_analyse() ohne job_hash.")
        else:
            result["grundlage"] = f"Ueber {len(jobs)} aktive Stellen gerechnet."
        if job_hash and jobs:
            result["stelle"] = jobs[0].get("title")
            result["firma"] = jobs[0].get("company")

        # #674: optionale Ein-Schritt-Persistenz (nur bei expliziter Bewerbung)
        if bewerbung_id:
            fehlend = ", ".join(g["skill"] for g in gaps[:10]) or "keine"
            vorhanden = ", ".join(m["skill"] for m in matches[:10]) or "keine"
            _quote = (f"Match {match_pct}%" if result.get("match_prozent") is not None
                      else "ohne belastbare Quote")
            txt = (f"Skill-Gap ({len(jobs)} Stellen, {_quote}). "
                   f"Fehlend: {fehlend}. Vorhanden: {vorhanden}.")
            ziel = _persist_recherche("skillgap", txt, bewerbung_id, job_hash)
            if ziel:
                result["gespeichert_als"] = ziel

        return result

    @mcp.tool()
    def ablehnungs_muster() -> dict:
        """Analysiert Ablehnungsmuster bei deinen Bewerbungen.

        Zeigt Trends bei Ablehnungen: welche Firmen, welche Gründe,
        und leitet daraus Verbesserungsvorschläge ab.
        """
        patterns = db.get_rejection_patterns()
        if patterns["anzahl"] == 0:
            return patterns

        # Calculate rejection rate
        stats = db.get_statistics()
        total = stats.get("total_applications", 0)
        patterns["ablehnungsquote"] = round(patterns["anzahl"] / total * 100, 1) if total > 0 else 0

        # Generate recommendations
        empfehlungen = []
        if patterns["ablehnungsquote"] > 60:
            empfehlungen.append(
                "Hohe Ablehnungsquote. Prüfe ob dein Profil gut zu den Stellen passt "
                "(/profil_analyse) oder fokussiere dich auf besser passende Stellen."
            )
        if patterns.get("nach_grund", {}).get("Kein Grund angegeben", 0) > 3:
            empfehlungen.append(
                "Viele Ablehnungen ohne Grund. Frage aktiv nach Feedback — "
                "nutze nachfass_planen() mit typ='info'."
            )
        repeated_companies = [c for c, n in patterns.get("nach_firma", {}).items() if n >= 2]
        if repeated_companies:
            empfehlungen.append(
                f"Mehrfach abgelehnt bei: {', '.join(repeated_companies[:3])}. "
                "Eventuell Profil anpassen oder andere Firmen fokussieren."
            )
        patterns["empfehlungen"] = empfehlungen
        return patterns

    @mcp.tool()
    def nachfass_planen(
        bewerbung_id: str,
        tage: int = 7,
        typ: str = "nachfass",
        wenn_dublette: str = "melden",
    ) -> dict:
        """Plant eine Nachfass-Erinnerung für eine Bewerbung.

        Erstellt einen Follow-up Eintrag mit Datum und Template-Vorschlag.

        v1.7.0-beta.83 (#665): Dubletten-Check. Wenn bereits ein offener
        Nachfass (typ='nachfass', status='geplant') für dieselbe Bewerbung
        existiert, wird je nach `wenn_dublette` reagiert:

        - `melden` (Default): KEIN neuer Eintrag wird angelegt. Stattdessen
          liefert das Tool `status='dublette_offen'` zurück — mit Details
          zum bestehenden Nachfass und konkreten Handlungsoptionen.
          Claude soll dann den User fragen und mit dem expliziten
          `wenn_dublette`-Wert erneut aufrufen.
        - `vorhandenen_erledigen`: bestehenden offenen Nachfass auf
          `gesendet` setzen + neuen anlegen. Default-Empfehlung wenn der
          User aktiv neu plant.
        - `vorhandenen_verschieben`: bestehenden offenen Nachfass auf das
          neue Datum aktualisieren statt einen zweiten anzulegen.
        - `trotzdem_neu`: bestehenden lassen + zusätzlich neuen anlegen
          (das alte Verhalten — bewusst zweite Dublette wollen).

        Args:
            bewerbung_id: ID der Bewerbung
            tage: Tage ab heute bis zum Follow-up (Standard: 7)
            typ: Art des Follow-ups: nachfass, danke, info
            wenn_dublette: Verhalten bei bereits offenem Nachfass —
                melden (Default), vorhandenen_erledigen,
                vorhandenen_verschieben, trotzdem_neu
        """
        apps = db.get_applications()
        app = next((a for a in apps if a["id"] == bewerbung_id), None)
        if not app:
            return {"fehler": "Bewerbung nicht gefunden. Prüfe die ID mit bewerbungen_anzeigen()."}

        scheduled = (datetime.now(timezone.utc) + timedelta(days=tage)).strftime("%Y-%m-%d")

        # v1.7.0-beta.83 (#665): Dubletten-Check
        # NUR fuer typ='nachfass' — danke/info-Follow-ups sind situativ
        # und sollen NICHT dedupliziert werden.
        existing_open: list[dict] = []
        if typ == "nachfass":
            try:
                pending = db.get_pending_follow_ups()
                existing_open = [
                    fu for fu in pending
                    if fu.get("application_id") == bewerbung_id
                    and (fu.get("follow_up_type") or "nachfass") == "nachfass"
                ]
            except Exception:
                existing_open = []

        if existing_open and wenn_dublette == "melden":
            ex = existing_open[0]
            return {
                "status": "dublette_offen",
                "bewerbung": app["title"],
                "firma": app["company"],
                "bestehender_nachfass": {
                    "follow_up_id": ex.get("id"),
                    "geplant_fuer": ex.get("scheduled_date"),
                    "follow_up_type": ex.get("follow_up_type") or "nachfass",
                },
                "gewuenschtes_neues_datum": scheduled,
                "optionen": {
                    "vorhandenen_erledigen": (
                        "Bestehenden als 'gesendet' markieren und neuen "
                        f"für {scheduled} anlegen (Default-Empfehlung, "
                        "wenn der User sich aktiv neu kümmert)."
                    ),
                    "vorhandenen_verschieben": (
                        f"Bestehenden Nachfass auf {scheduled} "
                        "verschieben statt zweiten anzulegen."
                    ),
                    "trotzdem_neu": (
                        "Beide behalten — nur wählen wenn bewusst gewollt."
                    ),
                },
                "naechster_aufruf": (
                    "Frage den User. Dann nachfass_planen(bewerbung_id, "
                    f"tage={tage}, wenn_dublette='<wahl>') erneut aufrufen."
                ),
            }

        # Wenn Dublette behandelt werden soll: alte Loeschung/Verschiebung VOR Insert
        dublette_aktion: dict | None = None
        if existing_open and wenn_dublette == "vorhandenen_erledigen":
            ex = existing_open[0]
            try:
                db.complete_follow_up(ex["id"], status="gesendet")
                dublette_aktion = {
                    "alter_follow_up_id": ex["id"],
                    "aktion": "erledigt_markiert",
                    "alter_status": "gesendet",
                }
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Dubletten-Erledigung fehlgeschlagen fuer %s: %s",
                    ex.get("id"), exc,
                )
        elif existing_open and wenn_dublette == "vorhandenen_verschieben":
            ex = existing_open[0]
            try:
                db.update_follow_up(ex["id"], {"scheduled_date": scheduled})
                # KEIN neuer Insert — nur Update. Result direkt zurueckgeben.
                return {
                    "status": "verschoben",
                    "follow_up_id": ex["id"],
                    "bewerbung": app["title"],
                    "firma": app["company"],
                    "alter_termin": ex.get("scheduled_date"),
                    "neuer_termin": scheduled,
                    "typ": typ,
                    "hinweis": (
                        "Bestehender Nachfass wurde auf das neue Datum "
                        "verschoben — kein zweiter Eintrag angelegt."
                    ),
                }
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Dubletten-Verschiebung fehlgeschlagen fuer %s: %s",
                    ex.get("id"), exc,
                )
        # trotzdem_neu fuehrt einfach durch zum normalen Insert unten.

        templates = {
            "nachfass": (
                f"Betreff: Nachfrage zu meiner Bewerbung — {app['title']}\n\n"
                f"Sehr geehrte Damen und Herren,\n\n"
                f"ich habe mich am {{applied_at}} auf die Position \"{app['title']}\" beworben "
                f"und möchte höflich nachfragen, ob Sie bereits eine Entscheidung getroffen haben.\n\n"
                f"Ich bin weiterhin sehr an der Position interessiert und stehe gerne "
                f"für ein Gespräch zur Verfügung.\n\n"
                f"Mit freundlichen Grüßen"
            ),
            "danke": (
                f"Betreff: Vielen Dank für das Gespräch — {app['title']}\n\n"
                f"Sehr geehrte/r {{ansprechpartner}},\n\n"
                f"vielen Dank für das angenehme Gespräch. Ich bin nach unserem Austausch "
                f"noch überzeugter, dass die Position \"{app['title']}\" hervorragend "
                f"zu meinen Erfahrungen passt.\n\n"
                f"Mit freundlichen Grüßen"
            ),
            "info": (
                f"Betreff: Zusätzliche Informationen — {app['title']}\n\n"
                f"Sehr geehrte Damen und Herren,\n\n"
                f"ergänzend zu meiner Bewerbung möchte ich Ihnen noch folgende "
                f"Informationen zukommen lassen: [HIER ERGAENZEN]\n\n"
                f"Mit freundlichen Grüßen"
            ),
        }

        # #1122: die Platzhalter aus den Bausteinen oben werden HIER gefuellt.
        # Bis v1.7.141 stand "am {applied_at}" woertlich in der Datenbank,
        # und wer den Text kopierte, schickte die geschweiften Klammern mit.
        from ..services.nachfass_platzhalter import platzhalter_fuellen
        template = platzhalter_fuellen(
            templates.get(typ, templates["nachfass"]), app)
        fid = db.add_follow_up(bewerbung_id, scheduled, typ, template)

        result = {
            "status": "geplant",
            "follow_up_id": fid,
            "bewerbung": app["title"],
            "firma": app["company"],
            "geplant_fuer": scheduled,
            "typ": typ,
            "template": template,
            "hinweis": "Das Template ist ein Vorschlag — passe es gerne an bevor du es versendest.",
        }
        # #665: Dubletten-Handhabung im Result transparent machen
        if dublette_aktion:
            result["dublette_behandelt"] = dublette_aktion
        return result

    @mcp.tool()
    def nachfass_anzeigen() -> dict:
        """Zeigt alle geplanten und fälligen Nachfass-Erinnerungen.

        Gruppiert nach: überfällig, heute, diese Woche, später.
        """
        follow_ups = db.get_pending_follow_ups()
        if not follow_ups:
            return {
                "status": "keine_followups",
                "nachricht": "Keine Nachfass-Erinnerungen geplant. "
                             "Nutze nachfass_planen() um einen Follow-up zu erstellen.",
            }

        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        week_end = (datetime.now(timezone.utc) + timedelta(days=7)).strftime("%Y-%m-%d")

        from ..services.nachfass_text import (claude_prompt, dringlichkeit,
                                              ist_ueberholt, nachfass_text)

        grouped = {"ueberfaellig": [], "heute": [], "diese_woche": [], "spaeter": []}
        ueberholt: list = []
        for f in follow_ups:
            # v1.7.23 (#945): Bewerbung dazuladen — der Kontext liegt dort
            # und wurde bisher nie zusammengefuehrt.
            app = {}
            try:
                app = _pg.bewerbung_des_aktiven_profils(db, f.get("application_id")) or {}
            except Exception:
                app = {}

            # Hat sich die Aufgabe durch den Verfahrensstand erledigt?
            weg, warum = ist_ueberholt(f, app)
            if weg:
                ueberholt.append({
                    "id": f["id"],
                    "bewerbung": f.get("title", "?"),
                    "firma": f.get("company", "?"),
                    "grund": warum,
                    "erledigen_mit": f"follow_up_hinfaellig('{f['id'][:8]}')",
                })
                continue

            # Fehlender Text wird BEIM LESEN erzeugt. Der Altbestand
            # traegt ihn nicht, und eine Migration koennte ihn fuer
            # geloeschte Bewerbungen ohnehin nicht rekonstruieren.
            text = (f.get("template") or "").strip()
            if not text and app:
                text = nachfass_text(app)

            entry = {
                "id": f["id"],
                "bewerbung": f.get("title", "?"),
                "firma": f.get("company", "?"),
                "app_status": f.get("app_status", "?"),
                "typ": f["follow_up_type"],
                "geplant_fuer": f["scheduled_date"],
                "template": text,
                "was_zu_tun_ist": text,
                "claude_prompt": claude_prompt(app) if app else "",
                "erledigen_mit": f"follow_up_erledigen('{f['id'][:8]}')",
                "_rang": dringlichkeit(
                    app,
                    tage_ueberfaellig=max(0, (
                        datetime.now(timezone.utc).date()
                        - datetime.fromisoformat(
                            str(f["scheduled_date"])[:10]).date()).days)
                    if f.get("scheduled_date") else 0),
            }
            if f["scheduled_date"] < today:
                grouped["ueberfaellig"].append(entry)
            elif f["scheduled_date"] == today:
                grouped["heute"].append(entry)
            elif f["scheduled_date"] <= week_end:
                grouped["diese_woche"].append(entry)
            else:
                grouped["spaeter"].append(entry)

        # Nach Verfahrensstand sortieren, nicht allein nach Datum: sonst
        # geht die Nachfrage zu einem abgeschlossenen Gespraech zwischen
        # Routine-Eintraegen unter, nur weil deren Datum aelter ist.
        for schluessel in grouped:
            grouped[schluessel].sort(key=lambda e: -e.get("_rang", 0))
            for e in grouped[schluessel]:
                e.pop("_rang", None)

        ergebnis = {
            "status": "ok",
            "gesamt": sum(len(v) for v in grouped.values()),
            "ueberfaellig": len(grouped["ueberfaellig"]),
            "follow_ups": grouped,
        }
        if ueberholt:
            ergebnis["ueberholt"] = ueberholt
            ergebnis["hinweis"] = (
                f"{len(ueberholt)} Nachfassung(en) sind durch den "
                "Verfahrensstand gegenstandslos geworden (Gespräch läuft "
                "bereits oder Termin steht). Sie stehen unter 'ueberholt' "
                "und lassen sich mit follow_up_hinfaellig(...) schliessen — "
                "die Historie bleibt dabei erhalten.")
        return ergebnis

    @mcp.tool()
    def stilarchiv_speichern(
        kind: str,
        content: str,
        title: str = "",
        application_id: str = "",
        outcome: str = "",
        notes: str = "",
    ) -> dict:
        """Speichert eine Anschreiben- oder Lebenslauf-Version im Stilarchiv (#577).

        Beim nächsten Generieren werden die letzten Versionen als Kontext
        mitgegeben — Claude bleibt im User-Stil und nutzt erfolgreiche
        Formulierungen wieder.

        Args:
            kind: 'cover_letter', 'cv' oder 'other'.
            content: Der vollständige Text der Version.
            title: Optionaler Titel (z.B. Firma+Position).
            application_id: Optionale Bewerbung zum Verlinken.
            outcome: Optional 'interview', 'abgelehnt', 'ohne_antwort' —
                kann später via stilarchiv_outcome_setzen ergänzt werden.
            notes: Freitext-Anmerkungen.
        """
        if kind not in ("cover_letter", "cv", "other"):
            return {"fehler": "kind muss 'cover_letter', 'cv' oder 'other' sein."}
        if not content or not content.strip():
            return {"fehler": "content darf nicht leer sein."}
        vid = db.add_document_version({
            "kind": kind,
            "title": title,
            "content": content,
            "application_id": application_id or None,
            "outcome": outcome or None,
            "notes": notes,
        })
        return {"status": "gespeichert", "version_id": vid, "kind": kind}

    @mcp.tool()
    def stilarchiv_kontext(kind: str = "cover_letter", limit: int = 5) -> dict:
        """Liefert die letzten N Versionen als Kontext für eine Neu-Generierung (#577).

        Nutze das BEVOR du ein neues Anschreiben/Lebenslauf schreibst —
        damit der Stil konsistent bleibt und erfolgreiche Formulierungen
        nicht verloren gehen.

        Args:
            kind: 'cover_letter' oder 'cv'.
            limit: Anzahl der Versionen (Default 5).
        """
        if kind not in ("cover_letter", "cv", "other"):
            return {"fehler": "kind muss 'cover_letter', 'cv' oder 'other' sein."}
        versions = db.get_recent_document_versions(kind, limit=limit)
        if not versions:
            return {
                "kind": kind,
                "anzahl": 0,
                "hinweis": "Noch keine gespeicherten Versionen — beim ersten Mal "
                           "frei schreiben, dann via stilarchiv_speichern() ablegen.",
            }
        # Kontextueller Output: nur relevante Felder, mit Erfolgs-Markierung
        return {
            "kind": kind,
            "anzahl": len(versions),
            "versionen": [
                {
                    "id": v["id"],
                    "title": v.get("title") or "",
                    "word_count": v.get("word_count") or 0,
                    "outcome": v.get("outcome") or "unbekannt",
                    "created_at": v.get("created_at"),
                    "content_excerpt": (v.get("content") or "")[:500],
                }
                for v in versions
            ],
            "hinweis": (
                "Nutze diese Versionen als Stil-Vorlage. Erfolgreiche "
                "(outcome='interview') besonders beachten. KEINEN Inhalt 1:1 "
                "kopieren — Stil und Tonfall uebernehmen, Inhalt neu auf die "
                "konkrete Stelle ausrichten."
            ),
        }

    @mcp.tool()
    def stilarchiv_outcome_setzen(version_id: str, outcome: str) -> dict:
        """Markiert eine Stilarchiv-Version mit Erfolgs-Status (#577).

        Args:
            version_id: ID der Version (aus stilarchiv_speichern bekommen).
            outcome: 'interview' | 'abgelehnt' | 'ohne_antwort' | 'angebot' |
                'zurueckgezogen'.
        """
        valid = {"interview", "abgelehnt", "ohne_antwort", "angebot", "zurueckgezogen"}
        if outcome not in valid:
            return {"fehler": f"outcome muss eines von {sorted(valid)} sein."}
        ok = db.update_document_version_outcome(version_id, outcome)
        return {"status": "gespeichert" if ok else "nicht_gefunden", "version_id": version_id, "outcome": outcome}

    @mcp.tool()
    def bewerbung_stil_tracken(bewerbung_id: str, stil: str, notizen: str = "") -> dict:
        """Speichert den Anschreiben-Stil einer Bewerbung für A/B-Tracking.

        Damit kannst du später analysieren, welcher Stil bessere
        Rücklaufquoten hat.

        Args:
            bewerbung_id: ID der Bewerbung
            stil: Stil des Anschreibens: formell, kreativ, direkt, storytelling
            notizen: Optionale Notizen zum Stil
        """
        conn = db.connect()
        row = conn.execute("SELECT * FROM applications WHERE id=?", (bewerbung_id,)).fetchone()
        if not row:
            return {"fehler": "Bewerbung nicht gefunden."}

        event_notes = f"Anschreiben-Stil: {stil}"
        if notizen:
            event_notes += f" | {notizen}"

        conn.execute("""
            INSERT INTO application_events (application_id, status, event_date, notes)
            VALUES (?, ?, ?, ?)
        """, (bewerbung_id, "stil_tracking", datetime.now(timezone.utc).isoformat(), event_notes))
        conn.commit()

        return {
            "status": "gespeichert",
            "bewerbung_id": bewerbung_id,
            "titel": row["title"],
            "firma": row["company"],
            "stil": stil,
            "hinweis": "Stil wurde als Event gespeichert. Nutze stil_auswertung() "
                       "um Rücklaufquoten pro Stil zu sehen.",
        }

    @mcp.tool()
    def stil_auswertung() -> dict:
        """Wertet getrackte Anschreiben-Stile aus: Welcher Stil öffnet mehr Türen (Interviews)? (#454, #736)

        Liest alle stil_tracking-Events aus application_events. Die
        Interview-Quote misst, welcher Anteil der Bewerbungen eines Stils
        MINDESTENS EIN Interview erreicht hat — bestimmt über den
        Status-Verlauf (Timeline), nicht über den finalen Status (#736).
        Eine Bewerbung mit Verlauf interview -> abgelehnt zählt also als
        Interview-Treffer UND als (Nach-Interview-)Absage. Begruendung: das
        Anschreiben beeinflusst die Einladung, nicht was im Gespräch folgt.

        Pro Stil: Anzahl, Interview-Quote, Angebots-Quote, Absage-Quote
        (zusätzlich aufgeschlüsselt in absage_nach_interview /
        absage_ohne_interview). Mindestens 3 Bewerbungen pro Stil nötig
        damit eine Quote ausgegeben wird (sonst zu rauschig).
        """
        conn = db.connect()
        # #1106-Klasse: nur die Bewerbungen des aktiven Profils.
        rows = conn.execute("""
            SELECT e.notes, e.application_id, a.status, a.has_reached_interview
            FROM application_events e
            JOIN applications a ON a.id = e.application_id
            WHERE e.status = 'stil_tracking'
              AND (a.profile_id=? OR a.profile_id IS NULL)
            ORDER BY e.event_date ASC
        """, (db.get_active_profile_id(),)).fetchall()

        if not rows:
            return {
                "status": "keine_daten",
                "hinweis": "Noch keine Stil-Trackings vorhanden. Nutze bewerbung_stil_tracken() "
                           "nach jedem Anschreiben.",
                "stile": {},
            }

        # Letzten Stil pro Bewerbung gewinnen lassen (falls mehrfach getrackt)
        latest_per_app = {}
        for r in rows:
            notes = r["notes"] or ""
            m = re.match(r"Anschreiben-Stil:\s*(\w+)", notes)
            if not m:
                continue
            latest_per_app[r["application_id"]] = (
                m.group(1).lower(), r["status"], r["has_reached_interview"]
            )

        if not latest_per_app:
            return {
                "status": "keine_daten",
                "hinweis": "Stil-Events vorhanden, aber Format nicht parsebar.",
                "stile": {},
            }

        # #736: Interview-Stati inkl. interview_abgeschlossen — und die
        # Interview-Erreichung wird ueber den STATUS-VERLAUF
        # (application_events) bestimmt, nicht ueber den finalen Status.
        # Sonst zaehlt eine Bewerbung mit Verlauf interview -> abgelehnt
        # faelschlich als 0 Interviews. Das Anschreiben entscheidet, ob eine
        # Tuer aufgeht (Interview) — nicht was danach im Gespraech passiert.
        INTERVIEW_STATES = {"interview", "zweitgespraech", "interview_abgeschlossen"}
        OFFER_STATES = {"angebot", "angenommen"}
        REJECT_STATES = {"abgelehnt", "abgesagt"}

        # Status-Historie pro Bewerbung aus der Timeline holen (#736).
        app_ids = list(latest_per_app.keys())
        hist: dict[str, set] = {aid: set() for aid in app_ids}
        if app_ids:
            placeholders = ",".join("?" * len(app_ids))
            for er in conn.execute(
                f"SELECT application_id, status FROM application_events "
                f"WHERE application_id IN ({placeholders})",
                app_ids,
            ).fetchall():
                hist.setdefault(er["application_id"], set()).add(
                    (er["status"] or "").lower()
                )

        per_stil: dict[str, dict] = {}
        for app_id, (stil, app_status, has_reached) in latest_per_app.items():
            bucket = per_stil.setdefault(stil, {
                "anzahl": 0,
                "interviews": 0,
                "angebote": 0,
                "absagen": 0,
                "absage_nach_interview": 0,
                "absage_ohne_interview": 0,
                "in_prozess": 0,
            })
            bucket["anzahl"] += 1

            verlauf = hist.get(app_id, set())
            # Interview erreicht, wenn das kanonische Flag gesetzt ist (#530,
            # wird bei jedem Status-Wechsel gepflegt und historisch
            # backfilled) ODER irgendwann ein Interview-Event auftauchte ODER
            # der aktuelle Status Interview/Angebot ist (Angebot setzt ein
            # vorausgegangenes Gespraech voraus).
            reached_interview = bool(
                has_reached
                or (verlauf & INTERVIEW_STATES)
                or (verlauf & OFFER_STATES)
                or app_status in INTERVIEW_STATES
                or app_status in OFFER_STATES
            )
            if reached_interview:
                bucket["interviews"] += 1
            if app_status in OFFER_STATES:
                bucket["angebote"] += 1
            if app_status in REJECT_STATES:
                bucket["absagen"] += 1
                if reached_interview:
                    bucket["absage_nach_interview"] += 1
                else:
                    bucket["absage_ohne_interview"] += 1
            elif app_status not in OFFER_STATES:
                bucket["in_prozess"] += 1

        MIN_SAMPLES = 3
        for stil, bucket in per_stil.items():
            n = bucket["anzahl"]
            if n >= MIN_SAMPLES:
                bucket["interview_quote"] = round(bucket["interviews"] / n * 100, 1)
                bucket["angebots_quote"] = round(bucket["angebote"] / n * 100, 1)
                bucket["absage_quote"] = round(bucket["absagen"] / n * 100, 1)
            else:
                bucket["hinweis"] = f"Nur {n} Bewerbungen — für Quoten mindestens {MIN_SAMPLES} noetig."

        sortiert = sorted(
            per_stil.items(),
            key=lambda kv: kv[1].get("interview_quote", -1),
            reverse=True,
        )

        return {
            "status": "ok",
            "gesamt_getrackt": sum(b["anzahl"] for b in per_stil.values()),
            "stile": {k: v for k, v in sortiert},
            "min_samples_fuer_quoten": MIN_SAMPLES,
        }

    @mcp.tool()
    def antwort_formulieren(
        bewerbung_id: str = "",
        kontext: str = "",
        ton: str = "professionell",
        sprache: str = "deutsch"
    ) -> dict:
        """Formuliert eine kurze Antwortmail für Recruiter-Kontakte.

        Nicht für vollständige Anschreiben, sondern für kurze Antworten auf:
        - Recruiter-Anfragen auf LinkedIn/XING
        - Rückfragen zu Bewerbungen
        - Terminvorschläge
        - Absage-Antworten (höflich und professionell)

        Args:
            bewerbung_id: Optional: ID einer verknüpften Bewerbung (für Kontext)
            kontext: Beschreibung der Situation (z.B. 'Recruiter fragt nach Verfügbarkeit')
            ton: professionell, locker, kurz (Standard: professionell)
            sprache: deutsch oder englisch (Standard: deutsch)
        """
        profile = db.get_profile()
        if not profile:
            return kein_profil()

        context_data = {
            "name": profile.get("name", ""),
            "email": profile.get("email", ""),
            "phone": profile.get("phone", ""),
        }

        if bewerbung_id:
            app = _pg.bewerbung_des_aktiven_profils(db, bewerbung_id)
            if app:
                context_data["stelle"] = app.get("title", "")
                context_data["firma"] = app.get("company", "")
                context_data["status"] = app.get("status", "")
                context_data["ansprechpartner"] = app.get("ansprechpartner", "")

        return {
            "status": "bereit",
            "kontext": kontext,
            "profil_daten": context_data,
            "ton": ton,
            "sprache": sprache,
            "anweisung": (
                "Formuliere eine kurze, passende Antwortmail basierend auf dem Kontext. "
                f"Ton: {ton}. Sprache: {sprache}. "
                "Halte die Antwort kurz (3-5 Sätze). "
                "Verwende den Namen und die Kontaktdaten aus dem Profil. "
                "Wenn eine Bewerbung verknüpft ist, beziehe dich auf die Stelle."
            ),
        }

    # v1.7.17 (#915): Wall-Clock-Budget gegen stille 4-Minuten-Haenger.
    from ..services.tool_budget import mit_budget as _mit_budget

    @mcp.tool()
    @_mit_budget("dokument_verknuepfen", lese_tool="dokumente_zur_analyse")
    def dokument_verknuepfen(dokument_id: str, bewerbung_id: str) -> dict:
        """Verknüpft ein hochgeladenes Dokument mit einer Bewerbung.

        Damit wird das Dokument (z.B. Lebenslauf, Anschreiben, Interview-Vorbereitung)
        direkt der Bewerbung zugeordnet und erscheint in bewerbung_details().

        Args:
            dokument_id: ID des Dokuments (von dokumente_zur_analyse)
            bewerbung_id: ID der Bewerbung (von bewerbungen_anzeigen)
        """
        app = _pg.bewerbung_des_aktiven_profils(db, bewerbung_id)
        if not app:
            return {"fehler": "Bewerbung nicht gefunden."}

        conn = db.connect()
        doc = conn.execute("SELECT * FROM documents WHERE id=?", (dokument_id,)).fetchone()
        if not doc:
            return {"fehler": "Dokument nicht gefunden. Prüfe die ID mit dokumente_zur_analyse()."}

        if not db.link_document_to_application(dokument_id, bewerbung_id, profile_id=db.get_active_profile_id()):
            return {"fehler": "Dokument oder Bewerbung gehören nicht zum aktiven Profil."}
        return {
            "status": "verknuepft",
            "dokument": doc["filename"],
            "bewerbung": f"{app.get('title', '')} bei {app.get('company', '')}",
            "nachricht": f"Dokument '{doc['filename']}' wurde der Bewerbung zugeordnet."
        }

    @mcp.tool()
    def scoring_konfigurieren(
        aktion: str = "anzeigen",
        dimension: str = "",
        sub_key: str = "",
        wert: float = 0,
        ignorieren: bool = False,
        begruendung: str = "",
        bestaetigung: bool = False,
    ) -> dict:
        """Konfiguriert das Scoring-Regler-System (#169).

        Jede Bewertungsdimension hat einen konfigurierbaren Regler der Punkte
        zu den Punkten addiert oder subtrahiert.

        Dimensionen:
        - stellentyp: Bonus/Malus pro Stellenart (freelance, festanstellung, zeitarbeit, etc.)
        - remote: Bonus/Malus pro Remote-Level (remote, hybrid, vor_ort)
        - entfernung_fest: km-Stufen-Malus für Festanstellung (30, 50, 80, 999)
        - entfernung_freelance: km-Stufen-Malus für Freelance (100, 200, 999)
        - gehalt: Punkte pro 10% Abweichung vom Wunschgehalt
        - schwellenwert: Auto-Ignore-Schwelle (Stellen unter diesem Score werden ausgeblendet)
        - entfernung_gehalt_kompensation (#910): sub_key 'spanne' in
          EUR/Jahr. km sind ein PREIS, kein Ausschluss: liegt das ECHTE
          Gehalt (nie Schätzungen, #827) über dem Wunsch, reduziert
          sich der Entfernungs-Malus linear — bei Wunsch+Spanne auf 0.
          Beispiel: min_gehalt 80000, spanne 30000 -> 95000 EUR
          kompensieren 50 %. wert=0 (Default) = aus.

        ⚠ BRACKET-SEMANTIK Entfernung (#917): die km-Stufen sind
        OBERGRENZEN — der Malus der Stufe X gilt für Stellen BIS X km
        (genauer: oberhalb der nächstkleineren Stufe). Beispiel
        entfernung_fest: Stufe '50' trifft Stellen zwischen 30 und 50 km,
        Stufe '999' alles jenseits von 80 km. Wer FERNE Stellen stärker
        abwerten will, verschärft also '999' — NICHT '50'. Schluessel
        immer als reine Zahl ('50'), nie '50km'.

        v1.7.17 (#917): 'setzen' aktualisiert jetzt wirklich (vorher
        entstanden Dubletten neben unerreichbaren Altzeilen), 'loeschen'
        lässt einen Regler auf den Default zurückfallen — auch der Weg,
        ein automatisch gesetztes Ignorieren-Flag loszuwerden. Explizit
        gesetzte Regler werden vom Ablehnungs-Lerneffekt nicht mehr
        überschrieben.

        Args:
            aktion: 'anzeigen' (alle Regler), 'setzen' (einen Regler aendern),
                    'loeschen' (einen Regler auf Default zurückfallen lassen),
                    'reset' (alle auf Defaults zurücksetzen)
            dimension: Dimension des Reglers (stellentyp, remote, entfernung_fest, etc.)
            sub_key: Unter-Schluessel (z.B. 'freelance', 'zeitarbeit', '50', 'hybrid')
            wert: Punktwert (+/- Punkte). Positiv = Bonus, Negativ = Malus.
            ignorieren: True = Stellen mit diesem Wert komplett ignorieren
            begruendung: Warum der Regler so steht (optional). Wird mit dem
                Regler und im Verlauf gespeichert (#1053).
            bestaetigung: Gilt nur für 'reset' (#1145): ohne True kommt nur
                die Vorschau, wie viele Regler zurückfallen; erst mit True
                wird zurückgesetzt.

        Weitere Aktion seit v1.7.113 (#1053): 'verlauf' — die letzten
        Änderungen (optional je dimension), mit Vorgängerwert, Zeitpunkt
        und Herkunft ('ich', 'automatik', 'bereinigung').
        """
        from ..services import scoring_vokabular as _vokabular

        if aktion == "anzeigen":
            config = db.get_scoring_config(dimension if dimension else None)
            if not config:
                return {
                    "status": "leer",
                    "nachricht": "Keine Scoring-Konfiguration vorhanden. "
                                 "Nutze scoring_konfigurieren('setzen', dimension, sub_key, wert) "
                                 "um Regler einzustellen."
                }
            # Group by dimension for readability
            grouped = {}
            for c in config:
                dim = c["dimension"]
                if dim not in grouped:
                    grouped[dim] = []
                entry = {"sub_key": c["sub_key"], "wert": c["value"]}
                if c.get("ignore_flag"):
                    entry["ignorieren"] = True
                # v1.7.113 (#1053): wann, von wem, wovon ausgehend, warum.
                # Ohne diese Angaben war der wirkungslose Eintrag spaeter
                # nicht mehr zuzuordnen.
                entry["herkunft"] = "ich" if c.get("set_by_user") else "automatik_oder_vorgabe"
                if c.get("created_at"):
                    entry["angelegt_am"] = c["created_at"]
                if c.get("updated_at"):
                    entry["geaendert_am"] = c["updated_at"]
                if c.get("wert_vorher") is not None:
                    entry["wert_vorher"] = c["wert_vorher"]
                if c.get("begruendung"):
                    entry["begruendung"] = c["begruendung"]
                # v1.7.36 (#988): Zeilen benennen, die niemand liest.
                # Der Bestand traegt Regler, die nie gelesen wurden
                # (schwellenwert/schwellenwert) oder deren Mechanismus
                # entfernt wurde (hochschulabschluss/fehlt). Sie sehen
                # aus wie eine Einstellung und sind keine.
                _grund = _vokabular.wirkungslos(dim, c["sub_key"])
                if _grund:
                    entry["wirkt"] = False
                    entry["warum_nicht"] = _grund
                grouped[dim].append(entry)

            _ohne_wirkung = [f"{d}/{e['sub_key']}" for d, eintraege
                             in grouped.items() for e in eintraege
                             if e.get("wirkt") is False]

            # v1.7.116 (#1045 AK 7): die beiden Deckel praegen das Ergebnis
            # staerker als die meisten Regler — und standen nirgends. Der
            # positive war sogar als "ueber suchkriterien_bearbeiten
            # einstellbar" dokumentiert, ohne dass es diesen Weg gab.
            from ..job_scraper import minus_deckel_faktor, rahmen_deckel_faktor
            _krit_deckel = db.get_search_criteria() or {}
            ergebnis = {
                "status": "ok",
                "scoring_regler": grouped,
                "deckel_erklaert": {
                    "rahmen": {
                        "faktor": rahmen_deckel_faktor(_krit_deckel),
                        # v1.7.117 (#1052): der Schluessel heisst weiter
                        # "rahmen", die Groesse dahinter ist eine andere.
                        # Remote, Naehe und Gehalt stehen seit der
                        # Trennung im Rahmenwert und werden gar nicht
                        # mehr gedeckelt — gedeckelt werden die
                        # PLUS-Begriffe INNERHALB des Fachwerts. Der
                        # Grund ist der aus #942: fuenf allgemeine
                        # Wunschbegriffe duerfen einen einzelnen
                        # Pflichttreffer nicht ueberholen.
                        "bedeutet": ("PLUS-Begriffe zählen höchstens bis zu "
                                     "diesem Anteil der MUSS-Punkte. Remote, "
                                     "Nähe und Gehalt stehen seit v1.7.117 im "
                                     "Rahmenwert und sind nicht gedeckelt."),
                        "wo": ("suchkriterien_bearbeiten(kategorie='scoring', "
                               "aktion='deckel', werte=['rahmen'], gewicht=N)"),
                    },
                    "minus": {
                        "faktor": minus_deckel_faktor(_krit_deckel),
                        "bedeutet": ("Abzüge aus MINUS-Begriffen nehmen höchstens "
                                     "diesen Anteil des Fachwerts. MINUS ist eine "
                                     "Abwertung, kein Ausschluss."),
                        "wo": ("suchkriterien_bearbeiten(kategorie='scoring', "
                               "aktion='deckel', werte=['minus'], gewicht=N)"),
                    },
                },
                "schwellenwert": db.get_scoring_threshold(),
                # v1.7.36 (#988 AK 5): drei Zahlen hiessen "Schwelle" und
                # niemand konnte sehen, welche wirkt. Sie meinen drei
                # verschiedene Dinge — hier stehen sie nebeneinander.
                "schwellen_erklaert": {
                    "auto_ignore": {
                        "wert": db.get_scoring_threshold(),
                        "bedeutet": ("Stellen unter diesem Score werden in "
                                     "der Liste ausgeblendet. 0 = aus."),
                        "wo": "scoring_konfigurieren('setzen', 'schwellenwert', 'auto_ignore', N)",
                    },
                    "min_score_schwelle": {
                        "wert": (db.get_search_criteria() or {}).get(
                            "min_score_schwelle", 1),
                        "bedeutet": ("Ab welchem Score eine gefundene Stelle "
                                     "überhaupt gespeichert wird. Wirkt "
                                     "während der Suche, nicht in der Liste."),
                        "wo": "suchkriterien_setzen(min_score_schwelle=N)",
                    },
                },
                "hinweis": "Nutze scoring_konfigurieren('setzen', dimension, sub_key, wert) "
                           "um einen Regler zu aendern. Setze ignorieren=True um einen "
                           "Wert komplett auszublenden."
            }
            # v1.7.117 (#1052): die Schwelle meint jetzt eine andere
            # Zahl. Sie wurde auf die Summe aus Fach- und Rahmenwert
            # gesetzt und filtert seit der Trennung gegen den Fachwert
            # allein — also schaerfer, ohne dass jemand sie angefasst
            # hat. Benennen statt still umdeuten (#1012, #988).
            from ..services import schwellen_umstellung
            _umstellung = schwellen_umstellung.offen(db)
            if _umstellung.get("betroffen"):
                ergebnis["schwelle_nach_umstellung_pruefen"] = _umstellung

            if _ohne_wirkung:
                ergebnis["achtung"] = (
                    "Diese Regler stehen im Bestand, werden aber von "
                    "niemandem gelesen: " + ", ".join(sorted(_ohne_wirkung))
                    + ". Sie sehen aus wie eine Einstellung und sind "
                    "keine — die Begruendung steht am jeweiligen Eintrag. "
                    "Entfernen mit scoring_konfigurieren('loeschen', ...).")
            return ergebnis

        elif aktion == "setzen":
            # v1.7.36 (#988): vorher ging JEDER Schluessel durch. So
            # entstand ein "schwellenwert/schwellenwert"-Regler, den
            # niemand liest — dasselbe Muster wie der Status ausserhalb
            # der Whitelist in #981. Eine Einstellung ohne Wirkung ist
            # teurer als eine Fehlermeldung, weil man ihr glaubt.
            _absage = _vokabular.pruefe(dimension, sub_key)
            if _absage:
                return {"fehler": _absage}
            # v1.7.113 (#1053): mit Begruendung und Spur im Verlauf.
            db.set_scoring_config(dimension, sub_key, wert, ignorieren,
                                  begruendung=begruendung)
            # v1.7.117 (#1052): wer die Schwelle anfasst, hat sie
            # angesehen — der Umstellungs-Hinweis schweigt danach. Sonst
            # meldete er weiter, denn die Schwelle steht ja immer noch
            # da (#929).
            if dimension == "schwellenwert" and sub_key == "auto_ignore":
                from ..services import schwellen_umstellung as _su
                _su.abhaken(db, f"auto_ignore auf {wert}")
            return {
                "status": "gespeichert",
                "dimension": dimension,
                "sub_key": sub_key,
                "wert": wert,
                "ignorieren": ignorieren,
                "nachricht": f"Scoring-Regler {dimension}/{sub_key} auf {wert} gesetzt"
                             + (" (IGNORIEREN)" if ignorieren else "") + "."
            }

        elif aktion == "loeschen":
            # v1.7.17 (#917): einzelnen Regler auf den Default zurueckfallen
            # lassen — der einzige Weg, ein von _auto_adjust_scoring
            # gesetztes ignore_flag wieder loszuwerden. Vorher liessen
            # sich die vier still ausgeblendeten Stellenarten ueber MCP
            # NICHT zuruecknehmen.
            if not dimension or not sub_key:
                return {"fehler": "dimension und sub_key sind Pflicht beim "
                                  "Loeschen."}
            n = db.delete_scoring_config(dimension, sub_key,
                                         begruendung=begruendung)
            if n == 0:
                return {"status": "nicht_gefunden",
                        "dimension": dimension, "sub_key": sub_key}
            return {
                "status": "geloescht",
                "dimension": dimension, "sub_key": sub_key,
                "entfernte_zeilen": n,
                "nachricht": (f"{dimension}/{sub_key} entfernt — fällt auf "
                              "den Default zurück (inkl. eventuell "
                              "gesetztem Ignorieren-Flag). Der alte Wert "
                              "steht im Verlauf."),
            }

        elif aktion == "reset":
            # v1.7.147 (#1145): wie jede Aktion, die viel auf einmal
            # aendert, erst die Vorschau. Die Werte stehen danach im
            # Verlauf — aber wer das Zuruecksetzen ausloest, soll vorher
            # wissen, wie viele Regler er trifft und welche er selbst
            # gesetzt hat.
            if not bestaetigung:
                # Dieselbe Menge, die reset_scoring_config loescht: die
                # Zeilen DIESES Profils. Die Vorgaben (profile_id='') bleiben.
                pid = db.get_active_profile_id() or ""
                regler = [c for c in (db.get_scoring_config() or [])
                          if (c.get("profile_id") or "") == pid]
                selbst = [c for c in regler if c.get("set_by_user")]
                return {
                    "status": "bestaetigung_erforderlich",
                    "regler": len(regler),
                    "davon_von_dir_gesetzt": len(selbst),
                    "beispiele": [f"{c['dimension']}/{c['sub_key']} = {c['value']}"
                                  for c in (selbst or regler)[:8]],
                    "folgen": (f"Setzt {len(regler)} Regler auf den Standard "
                               f"zurück, davon {len(selbst)} von dir gesetzte."),
                    "hinweis": ("Die alten Werte bleiben im Verlauf "
                                "(scoring_konfigurieren('verlauf')). Setze "
                                "bestaetigung=True, um wirklich zurückzusetzen; "
                                "einen einzelnen Regler nimmt aktion='loeschen' "
                                "zurück."),
                }
            # v1.7.113 (#1053): ueber die Datenbank, damit jede entfernte
            # Zeile mit ihrem Wert im Verlauf steht.
            n = db.reset_scoring_config(begruendung)
            return {
                "status": "zurueckgesetzt",
                "entfernte_zeilen": n,
                "nachricht": "Alle Scoring-Regler auf Standard zurückgesetzt. "
                             "Die Defaults werden beim nächsten Start geladen. "
                             "Die alten Werte stehen im Verlauf "
                             "(scoring_konfigurieren('verlauf'))."
            }

        elif aktion == "verlauf":
            # v1.7.113 (#1053): wer hat wann was geaendert — und warum.
            eintraege = db.get_scoring_verlauf(dimension or None, limit=30)
            return {
                "status": "ok",
                "anzahl": len(eintraege),
                "verlauf": eintraege,
                "hinweis": ("Jüngste Änderung zuerst. Herkunft 'ich' = von "
                            "Hand, 'automatik' = Lerneffekt aus Ablehnungs-"
                            "gründen, 'bereinigung' = von PBP entfernt. "
                            "wert_neu leer = gelöscht."),
            }

        return {"fehler": "Unbekannte Aktion. Nutze 'anzeigen', 'setzen', "
                          "'loeschen', 'reset' oder 'verlauf'."}

    @mcp.tool()
    def scoring_vorschau(job_hash: str) -> dict:
        """Zeigt die Scoring-Berechnung für eine Stelle im Detail (#169).

        Zeigt den Basis-Score UND alle Scoring-Regler-Adjustments,
        sodass der User versteht warum eine Stelle hoch oder niedrig bewertet wird.

        Args:
            job_hash: Hash der Stelle
        """
        job = db.get_job(job_hash)
        if not job:
            return {"fehler": "Stelle nicht gefunden."}

        from ..services.scoring_service import apply_scoring_adjustments
        result = apply_scoring_adjustments(job, job.get("score", 0), db)

        # v1.7.22 (#942): Fach- und Rahmenanteil getrennt zeigen. Vorher
        # sah man nur die Summe und musste raten, woher sie kommt — ein
        # Fehlgriff (viel Rahmen, kein Fach) war nicht erkennbar.
        fach = job.get("fachscore")
        rahmen = job.get("rahmenscore")
        herkunft = None
        if fach is not None:
            herkunft = (f"fachlich {fach}, Rahmen {rahmen if rahmen is not None else 0}")
            # v1.7.95 (#1035): wo die Teile den Score nicht ergeben, steht
            # der Grund dabei — sonst sieht die Aufteilung falsch aus.
            _summe = round(float(fach) + float(rahmen or 0), 1)
            if _summe < 0 and float(job.get("score") or 0) == 0:
                herkunft += (f" — zusammen {_summe}, der Score steht auf der "
                             "Untergrenze 0")
        elif job.get("score") not in (None, 0, 0.0):
            herkunft = ("keine Aufteilung — der Score wurde von Hand gesetzt "
                        "oder stammt aus der Zeit vor der Aufteilung (#942)")

        # v1.7.24 (#965): eine unbekannte Entfernung wurde im Scoring
        # uebersprungen und tauchte hier gar nicht auf — die weiteste
        # Stelle stand dadurch oben. Die Luecke gehoert in die
        # Erklaerung, sonst erklaert das Tool eine Zahl, die auf einer
        # ungeprueften Annahme beruht.
        from ..job_scraper import entfernungs_guete
        _guete, _grund = entfernungs_guete(job)

        antwort = {
            "stelle": f"{job.get('title', '')} bei {job.get('company', '')}",
            "basis_score": result.get("basis_score", 0),
            "fachscore": fach,
            "rahmenscore": rahmen,
            "score_herkunft": herkunft,
            "adjustments": result.get("adjustments", []),
            "adjustment_total": result.get("adjustment_total", 0),
            "final_score": result.get("final_score", 0),
            # 1.9.0 (#1421 Punkt 4): die Zahl der Stellenliste steht daneben,
            # mit dem Satz, warum sie von final_score abweicht.
            "punkte_in_der_liste": result.get("fach_score", result.get("final_score", 0)),
            "punkte_erklaerung": (
                "Die Stellenliste zeigt die Punkte: Suchbegriffe samt deinen "
                "Begriffs-Reglern. final_score rechnet Entfernung, Remote und "
                "Gehalt dazu (Rahmen) und bestimmt nur die Reihenfolge."),
            "ignoriert": result.get("ignored", False),
            "entfernung_guete": _guete,
            "hinweis": "Passe die Regler mit scoring_konfigurieren('setzen', ...) an."
        }
        if _guete == "unbekannt":
            antwort["entfernung_warnung"] = _grund
            antwort["entfernung_naechster_schritt"] = (
                "stelle_bearbeiten(job_hash, ort='<Ort>') setzt den "
                "Ort; danach scores_neu_berechnen() aufrufen.")
        # #965 AK 7: die konfigurierte Regel ist als eigene Zeile
        # sichtbar und nachvollziehbar. Eine Regel, die wirkt, aber
        # nirgends auftaucht, ist von einer erfundenen Zahl nicht zu
        # unterscheiden.
        try:
            from ..services import reisewiderstand as _widerstand
            from ..services import entfernung as _entf
            _krit = db.get_search_criteria()
            _auf, _belege = _widerstand.aufschlag(_krit, job)
            if _auf:
                antwort["reisewiderstand_km"] = _auf
                antwort["reisewiderstand_begruendung"] = _belege
                antwort["reisewiderstand_hinweis"] = (
                    f"Für den Malus wird mit {_entf.preis_km(job, _krit)} + "
                    f"{_auf:g} km gerechnet. **Die ausgewiesene Entfernung "
                    "ändert sich dadurch nicht** — der Aufschlag ist ein "
                    "Preis, keine Messung.")
        except Exception:
            pass
        # v1.7.140 (#954): worauf die Punkte beruhen, und woher die
        # Werte kommen, gegen die gerechnet wurde.
        try:
            from ..services import wahrheit as _wahrheit
            antwort["herkunft"] = _wahrheit.felder(job, db.get_search_criteria())
            antwort["herkunft_kurz"] = _wahrheit.kurz(antwort["herkunft"])
        except Exception:  # pragma: no cover
            pass
        return antwort

    @mcp.tool()
    def pbp_diagnose(auto_fix: bool = False) -> dict:
        """Führt einen umfassenden Gesundheitscheck des PBP-Systems durch.

        Prüft die Datenbank auf bekannte Probleme, fehlende Daten, Inkonsistenzen
        und gibt konkrete Handlungsempfehlungen. Ideal wenn etwas nicht funktioniert
        oder du dir unsicher bist ob alles korrekt eingerichtet ist.

        Bei auto_fix=True werden einfache Probleme automatisch behoben.

        Args:
            auto_fix: True = behebbare Probleme automatisch fixen (Standard: False)
        """
        probleme = []
        warnungen = []
        info = []
        fixes = []

        # --- 1. Profil-Check ---
        profile = db.get_profile()
        if not profile:
            probleme.append({
                "bereich": "Profil",
                "problem": "Kein aktives Profil vorhanden",
                "loesung": "Erstelle ein Profil mit /ersterfassung oder profil_erstellen()",
                "schwere": "kritisch",
            })
        else:
            name = profile.get("name") or profile.get("full_name", "")
            if not name:
                warnungen.append({
                    "bereich": "Profil",
                    "problem": "Profil hat keinen Namen",
                    "loesung": ("profil_bearbeiten(bereich='persoenlich', aktion='aendern', "
                                "daten={'name': 'Dein Name'})"),
                })
            skills = profile.get("skills", [])
            if len(skills) < 3:
                warnungen.append({
                    "bereich": "Profil",
                    "problem": f"Nur {len(skills)} Skills hinterlegt — zu wenig für gutes Matching",
                    "loesung": "skill_hinzufuegen() oder /profil_erweiterung nutzen",
                })
            positions = profile.get("positions", [])
            if not positions:
                warnungen.append({
                    "bereich": "Profil",
                    "problem": "Keine Berufserfahrung hinterlegt",
                    "loesung": "position_hinzufuegen() oder Lebenslauf hochladen",
                })
            # #705: Integritaets-Check gegen Profil-Datenverlust. Ein
            # GEPFLEGTES Profil (Positionen + Skills vorhanden) sollte auch
            # Kontaktdaten und informelle Notizen haben — sind die ploetzlich
            # leer, deutet das auf einen Datenverlust hin (z.B. den erst in
            # beta.101 gefixten profil_erstellen-Ueberschreib-Bug).
            if positions and len(skills) >= 3:
                leere_kontaktfelder = [
                    feld for feld in ("email", "phone", "address", "summary")
                    if not (profile.get(feld) or "").strip()
                ]
                notizen_leer = not (profile.get("informal_notes") or "").strip()
                if len(leere_kontaktfelder) >= 3 or (leere_kontaktfelder and notizen_leer):
                    warnungen.append({
                        "bereich": "Profil-Integritaet",
                        "problem": (
                            "Das Profil ist gepflegt (Positionen + Skills vorhanden), aber "
                            f"{'Kontaktfelder (' + ', '.join(leere_kontaktfelder) + ')' if leere_kontaktfelder else ''}"
                            f"{' und ' if leere_kontaktfelder and notizen_leer else ''}"
                            f"{'die informellen Notizen' if notizen_leer else ''} sind leer — "
                            "möglicher Datenverlust (#705)."
                        ),
                        "loesung": (
                            "Prüfe data/backups/ — vor jeder Migration wird ein Backup "
                            "angelegt. Wiederherstellung einzelner Felder: Backup-DB öffnen "
                            "und Werte via profil_bearbeiten() zurücktragen. "
                            "Seit beta.101 überschreibt profil_erstellen() keine "
                            "Bestandsfelder mehr."
                        ),
                    })

        # --- 2. Suchkriterien-Check ---
        criteria = db.get_search_criteria()
        muss = criteria.get("keywords_muss", [])
        plus = criteria.get("keywords_plus", [])
        if not muss and not plus:
            probleme.append({
                "bereich": "Suchkriterien",
                "problem": "Keine Suchbegriffe definiert — Scoring kann nicht funktionieren",
                "loesung": "suchkriterien_setzen() oder /jobsuche_workflow starten",
                "schwere": "kritisch",
            })
        elif not muss:
            warnungen.append({
                "bereich": "Suchkriterien",
                "problem": "Keine MUSS-Keywords — alle Stellen bekommen Score 0",
                "loesung": "suchkriterien_setzen('keywords_muss', ['Keyword1', 'Keyword2'])",
            })

        # --- 3. Stellen-Check ---
        try:
            active_jobs = db.get_active_jobs()
            total_jobs = len(active_jobs)

            if total_jobs == 0:
                info.append({
                    "bereich": "Stellen",
                    "meldung": "Keine aktiven Stellen. Starte eine Jobsuche mit /jobsuche_workflow.",
                })
            else:
                # Jobs ohne Beschreibung
                ohne_beschreibung = [
                    j for j in active_jobs
                    if len((j.get("description") or "").strip()) < 50
                ]
                if ohne_beschreibung:
                    warnungen.append({
                        "bereich": "Stellen",
                        "problem": f"{len(ohne_beschreibung)} von {total_jobs} Stellen ohne Beschreibung — Score ist unzuverlässig",
                        "stellen": [
                            {"id": _kurz(j["hash"]), "titel": j.get("title", ""), "firma": j.get("company", "")}
                            for j in ohne_beschreibung[:5]
                        ],
                        "loesung": "Öffne die Stellen-URLs und lade die Beschreibung nach (stelle_manuell_anlegen oder fit_analyse)",
                    })

                # Jobs mit Score 0
                score_null = [j for j in active_jobs if j.get("score", 0) == 0 and not j.get("is_pinned")]
                if score_null and len(score_null) > total_jobs * 0.5:
                    warnungen.append({
                        "bereich": "Scoring",
                        "problem": f"{len(score_null)} von {total_jobs} Stellen haben Score 0 — Keywords passen nicht zu den Stellenangeboten",
                        "loesung": "Prüfe deine MUSS-Keywords mit keyword_vorschlaege() oder suchkriterien_anzeigen()",
                    })

                # Quellen-Verteilung
                sources = {}
                for j in active_jobs:
                    src = j.get("source", "unbekannt")
                    sources[src] = sources.get(src, 0) + 1
                info.append({
                    "bereich": "Stellen",
                    "meldung": f"{total_jobs} aktive Stellen aus {len(sources)} Quellen",
                    "quellen": sources,
                })
        except Exception as e:
            probleme.append({
                "bereich": "Datenbank",
                "problem": f"Fehler beim Lesen der Stellen: {e}",
                "schwere": "kritisch",
            })

        # --- 4. Bewerbungs-Check ---
        try:
            apps = db.get_applications()
            if apps:
                # Source leer?
                ohne_source = [a for a in apps if not (a.get("source") or "").strip()]
                if ohne_source:
                    warnungen.append({
                        "bereich": "Bewerbungen",
                        "problem": f"{len(ohne_source)} von {len(apps)} Bewerbungen ohne Quelle",
                        "loesung": "bewerbung_bearbeiten(id, source='stepstone') oder automatisch bei neuen Bewerbungen",
                    })
                    if auto_fix:
                        fixed = 0
                        for a in ohne_source:
                            if a.get("job_hash"):
                                job = db.get_job(a["job_hash"])
                                if job and job.get("source"):
                                    db.update_application(a["id"], {"source": job["source"]})
                                    fixed += 1
                        if fixed:
                            fixes.append(f"{fixed} Bewerbungen: source aus verknüpfter Stelle nachgetragen")

                # v1.7.10 (#779/D27): applied_at leer bei Status, der eine
                # Bewerbung voraussetzt -> faellt aus der Statistik-
                # Segmentierung. auto_fix traegt aus dem aeltesten Timeline-
                # Event nach (Fallback created_at). Idempotent: einmal
                # gefuellt, taucht die Bewerbung hier nie wieder auf.
                _braucht_datum = {
                    "beworben", "eingangsbestaetigung", "interview",
                    "zweitgespraech", "interview_abgeschlossen", "angebot",
                    "angenommen", "abgelehnt", "arbeitgeber_ausgefallen",
                }
                ohne_applied = [
                    a for a in apps
                    if a.get("status") in _braucht_datum
                    and not (a.get("applied_at") or "").strip()
                ]
                if ohne_applied:
                    eintrag = {
                        "bereich": "Bewerbungen",
                        "problem": (
                            f"{len(ohne_applied)} Bewerbung(en) ohne applied_at "
                            "trotz fortgeschrittenem Status — unsichtbar in der "
                            "Statistik-Segmentierung (#779)"
                        ),
                        "bewerbungen": [
                            {"id": a["id"][:8], "firma": a.get("company", ""),
                             "status": a.get("status", "")}
                            for a in ohne_applied[:10]
                        ],
                        "loesung": "pbp_diagnose(auto_fix=True) oder "
                                   "bewerbung_bearbeiten(applied_at=...)",
                    }
                    if auto_fix:
                        fixed_dates = 0
                        conn_af = db.connect()
                        for a in ohne_applied:
                            row = conn_af.execute(
                                "SELECT MIN(event_date) AS erster "
                                "FROM application_events WHERE application_id=?",
                                (a["id"],),
                            ).fetchone()
                            datum = (row["erster"] or "") if row else ""
                            if not datum:
                                datum = a.get("created_at") or ""
                            if datum:
                                db.update_application(
                                    a["id"], {"applied_at": datum[:10]})
                                fixed_dates += 1
                        if fixed_dates:
                            fixes.append(
                                f"{fixed_dates} Bewerbungen: applied_at aus "
                                "ältestem Timeline-Event nachgetragen (#779)")
                    else:
                        warnungen.append(eintrag)

                # v1.7.10 (#781/D29, Punkt 6): Gespraeche, die nur im
                # Notizfeld dokumentiert sind, aber weder als Event noch als
                # Meeting existieren — die Statistik zaehlt dort 0 Interviews.
                # NUR eine pruefbare Liste, KEIN automatisches Anlegen
                # (der Mensch muss bestaetigen, dass es echte Termine waren).
                try:
                    from ..services.statistik_erweitert import (
                        notizen_gespraeche_check)
                    nur_notiz = notizen_gespraeche_check(db)
                    if nur_notiz:
                        warnungen.append({
                            "bereich": "Bewerbungen",
                            "problem": (
                                f"{len(nur_notiz)} Bewerbung(en) mit "
                                "Gesprächs-Hinweisen im Notizfeld, aber ohne "
                                "Interview-Event/Meeting — Interviews fehlen "
                                "in der Statistik (#781)"
                            ),
                            "bewerbungen": nur_notiz[:10],
                            "loesung": (
                                "Je Fall prüfen und manuell nachtragen: "
                                "bewerbung_event_datum_setzen / "
                                "meeting_hinzufuegen. Bewusst KEIN auto_fix."
                            ),
                        })
                except Exception as _e:
                    logger.debug("Notiz-Gespraeche-Check: %s", _e)

                # Zombies: Seit >60 Tagen in beworben ohne Update
                _now = datetime.now()
                zombies = []
                for a in apps:
                    if a.get("status") in ("beworben", "offen"):
                        date_str = a.get("applied_at") or a.get("created_at") or ""
                        if date_str:
                            try:
                                app_date = datetime.fromisoformat(date_str[:19])
                                if (_now - app_date).days > 60:
                                    zombies.append({
                                        "id": a["id"][:8],
                                        "titel": a.get("title", ""),
                                        "firma": a.get("company", ""),
                                        "tage": (_now - app_date).days,
                                    })
                            except (ValueError, TypeError):
                                pass
                if zombies:
                    warnungen.append({
                        "bereich": "Bewerbungen",
                        "problem": f"{len(zombies)} Zombie-Bewerbungen (>60 Tage ohne Update)",
                        "bewerbungen": zombies[:5],
                        "loesung": "Status aktualisieren oder als abgelehnt/zurückgezogen markieren",
                    })

                # Pipeline-Übersicht
                by_status = {}
                for a in apps:
                    s = a.get("status", "offen")
                    by_status[s] = by_status.get(s, 0) + 1
                info.append({
                    "bereich": "Bewerbungen",
                    "meldung": f"{len(apps)} Bewerbungen",
                    "pipeline": by_status,
                })
        except Exception as e:
            probleme.append({
                "bereich": "Datenbank",
                "problem": f"Fehler beim Lesen der Bewerbungen: {e}",
                "schwere": "kritisch",
            })

        # --- 5. Blacklist-Check ---
        try:
            blacklist = db.get_blacklist()
            invalid = [b for b in blacklist if b.get("type") not in ("firma", "keyword")]
            if invalid:
                warnungen.append({
                    "bereich": "Blacklist",
                    "problem": f"{len(invalid)} Einträge mit ungültigem Typ (nicht firma/keyword)",
                    "loesung": "Diese Einträge haben keine Wirkung. Entferne sie mit blacklist_verwalten('entfernen', entry_id=...)",
                })

            # v1.7.41 (#992, C52): Die Blacklist arbeitet still. Bis hier
            # gab es keine Zahl dafuer, wie viel sie wegwirft — und keine,
            # ob sie dabei die eigenen MUSS-Begriffe trifft. Ein Filter,
            # dessen Wirkung man nicht sieht, laesst sich nicht pruefen.
            from ..services import blacklist_regel
            blockaden = db.get_blacklist_blocks(limit=200)
            if blockaden:
                kriterien = db.get_search_criteria() or {}
                befunde = blacklist_regel.befund(blacklist, kriterien, blockaden)
                offen = sum(len(b["muss_kollisionen"]) for b in befunde)
                info.append({
                    "bereich": "Blacklist",
                    "meldung": (f"{len(blockaden)} Stelle(n) von der Blacklist "
                                "verworfen (protokolliert seit v1.7.41)"),
                    "details": "blacklist_wirkung() zeigt Titel und Auslöser.",
                })
                if offen:
                    warnungen.append({
                        "bereich": "Blacklist",
                        "problem": (f"{offen} verworfene Stelle(n) tragen einen "
                                    "deiner MUSS-Begriffe im Titel — der Filter "
                                    "wirft weg, was du suchst"),
                        "loesung": ("blacklist_wirkung() ansehen und beim "
                                    "betroffenen Eintrag eine Ausnahme setzen: "
                                    "blacklist_verwalten('aendern', "
                                    "entry_id=..., ausser_wenn_titel_enthaelt=[...])"),
                    })
            ohne_grund = [b for b in blacklist
                          if not (b.get("reason") or "").strip()]
            if ohne_grund:
                warnungen.append({
                    "bereich": "Blacklist",
                    "problem": (f"{len(ohne_grund)} Eintrag/Einträge ohne "
                                "Begruendung — später nicht mehr überprüfbar"),
                    "loesung": ("blacklist_verwalten('aendern', entry_id=..., "
                                "grund='...') nachtragen"),
                })
        except Exception:
            pass

        # --- 6. Scoring-Config-Check ---
        try:
            scoring = db.get_scoring_config()
            if not scoring:
                info.append({
                    "bereich": "Scoring",
                    "meldung": "Keine individuellen Scoring-Regler konfiguriert (Standardwerte aktiv). "
                               "Nutze scoring_konfigurieren() für Feintuning.",
                })
            else:
                # v1.7.62 (#1008 Befund 3): Karteileichen benennen.
                # Seit v1.7.36 (#988) weist `setzen` einen unbekannten
                # sub_key ab — die VORHER gespeicherten Zeilen liegen
                # trotzdem noch da. Der Melder fand
                # `schwellenwert/schwellenwert = 35`: ein Wert, der wie
                # eine bewusst gesetzte Schwelle aussieht, nie gewirkt
                # hat und beim Setzen nicht bemaengelt wurde. Sichtbar
                # war das bisher nur, wer `scoring_konfigurieren
                # ('anzeigen')` aufrief — die Diagnose schwieg. Eine
                # Einstellung, der man glaubt, ist teurer als eine
                # fehlende (#988/#981).
                from ..services import scoring_vokabular as _vok
                # get_scoring_config() liefert eine LISTE von Zeilen
                # (dimension/sub_key/value) — nachgesehen, nicht geraten.
                _tote = []
                for _c in (scoring or []):
                    _dim = _c.get("dimension")
                    _sk = _c.get("sub_key")
                    if not _dim or not _sk:
                        continue
                    _grund = _vok.wirkungslos(_dim, _sk)
                    if _grund:
                        _tote.append({
                            "regler": f"{_dim}/{_sk}",
                            "wert": _c.get("value"),
                            "grund": _grund,
                        })
                if _tote:
                    warnungen.append({
                        "bereich": "Scoring",
                        "meldung": (
                            f"{len(_tote)} gespeicherte(r) Scoring-Regler wird "
                            "von niemandem gelesen: "
                            + ", ".join(sorted(x["regler"] for x in _tote))
                            + ". Sie sehen aus wie Einstellungen und wirken "
                            "nicht."),
                        "details": _tote,
                        "empfehlung": (
                            "Entfernen mit scoring_konfigurieren('loeschen', "
                            "dimension, sub_key). Die Anzeige-Schwelle heisst "
                            "schwellenwert/auto_ignore."),
                    })
        except Exception:
            pass

        # --- 7. Dokumente-Integritaet (#441) ---
        # Prueft ob physische Dateien zu den Dokumenten-DB-Eintraegen existieren.
        # Nach dem v1.4.x → v1.5.0 Dual-DB-Migration-Bug koennen Files verloren gegangen sein.
        try:
            from ..database import get_data_dir
            docs = db._get_documents()
            if docs:
                missing = []
                missing_fixable = []
                dokumente_dir = get_data_dir() / "dokumente"

                for d in docs:
                    fp = d.get("filepath")
                    if not fp:
                        continue
                    if Path(fp).exists():
                        continue
                    # Datei fehlt — versuche sie im Standard-Dokumenten-Ordner zu finden
                    entry = {
                        "id": d.get("id", "")[:8],
                        "filename": d.get("filename", ""),
                        "doc_type": d.get("doc_type", ""),
                        "erwartet_unter": fp,
                    }
                    filename = d.get("filename", "")
                    candidate = dokumente_dir / filename if filename else None
                    if candidate and candidate.exists():
                        entry["gefunden_unter"] = str(candidate)
                        missing_fixable.append((d, candidate, entry))
                    else:
                        missing.append(entry)

                if auto_fix and missing_fixable:
                    fixed_count = 0
                    conn = db.connect()
                    for d, candidate, entry in missing_fixable:
                        try:
                            conn.execute(
                                "UPDATE documents SET filepath=? WHERE id=?",
                                (str(candidate), d["id"]),
                            )
                            fixed_count += 1
                        except Exception as exc:
                            logger.debug("Auto-Fix filepath fehlgeschlagen fuer %s: %s", d.get("id"), exc)
                    if fixed_count:
                        conn.commit()
                        fixes.append(
                            f"{fixed_count} Dokumente: filepath auf gefundene Datei in dokumente/ umgebogen"
                        )
                    # Nicht-fixbare bleiben in missing, fixable wurden oben behandelt
                else:
                    # Ohne auto_fix: alle als Warnung/Problem melden
                    for _, _, entry in missing_fixable:
                        entry["loesung"] = (
                            "Datei existiert im dokumente/-Ordner, aber DB zeigt auf alten Pfad. "
                            "Nutze pbp_diagnose(auto_fix=True) zum Reparieren."
                        )
                        missing.append(entry)

                if missing:
                    anteil = len(missing) / len(docs) if docs else 0
                    schwere = "kritisch" if anteil > 0.5 else "warnung"
                    eintrag = {
                        "bereich": "Dokumente",
                        "problem": (
                            f"{len(missing)} von {len(docs)} Dokumenten haben fehlende Dateien "
                            "(DB-Eintrag vorhanden, Datei fehlt auf Disk). "
                            "Mögliche Ursache: v1.4.x → v1.5.0 Dual-DB-Migration."
                        ),
                        "dokumente": missing[:10],
                        "loesung": (
                            "1) pbp_diagnose(auto_fix=True) für automatische Reparatur "
                            "(findet Dateien im dokumente/-Ordner und korrigiert Pfade). "
                            "2) Fehlende Dateien erneut hochladen. "
                            "3) Verwaiste DB-Einträge manuell entfernen."
                        ),
                    }
                    if schwere == "kritisch":
                        eintrag["schwere"] = "kritisch"
                        probleme.append(eintrag)
                    else:
                        warnungen.append(eintrag)
                else:
                    info.append({
                        "bereich": "Dokumente",
                        "meldung": f"{len(docs)} Dokumente, alle physischen Dateien vorhanden.",
                    })
        except Exception as e:
            logger.debug("Dokumente-Integritaetspruefung fehlgeschlagen: %s", e)

        # --- Lose/kaputte Dokument-Verknuepfungen (#797, E20) ---
        try:
            from ..services.dokument_zuordnung import (
                finde_lose_dokumente, pruefe_verknuepfungs_integritaet)
            lose = finde_lose_dokumente(db, nur_verdaechtige=True)
            if lose["verdaechtige"] > 0:
                warnungen.append({
                    "bereich": "Dokumente",
                    "problem": (
                        f"{lose['verdaechtige']} lose Dokumente mit "
                        "Verdachtsmoment (Vorgangs-Typ, Firmenname oder "
                        "Thread-Geschwister an einer Bewerbung)"),
                    "loesung": ("dokumente_ohne_bewerbung() zeigt die "
                                "Fälle samt Zuordnungs-Vorschlag."),
                })
            kaputt = pruefe_verknuepfungs_integritaet(db)
            if kaputt:
                probleme.append({
                    "bereich": "Dokumente",
                    "problem": (f"{len(kaputt)} Dokument-Verknüpfungen "
                                "zeigen auf keine existierende Bewerbung"),
                    "loesung": ("dokumente_ohne_bewerbung() listet sie "
                                "unter kaputte_verknuepfungen."),
                    "schwere": "kritisch",
                })
        except Exception as e:
            logger.debug("Dokument-Zuordnungs-Check fehlgeschlagen: %s", e)

        # --- WAL-Gesundheit (#768, A27) ---
        # Belegter Vorfall 23.07.: Hauptdatei 29 h unveraendert, 3,9 MB
        # Schreibvorgaenge in der WAL — zwei Prozesse hielten die DB
        # offen, der Checkpoint kam nie durch, und genau dieses Tool war
        # blockiert, als man es brauchte. Jetzt macht die Diagnose den
        # Zustand sichtbar UND versucht die Heilung gleich mit.
        try:
            wal_bytes = db.wal_groesse_bytes()
            cp = db.wal_checkpoint(truncate=False)
            if wal_bytes > 4 * 1024 * 1024 or cp.get("blockiert"):
                eintrag = {
                    "bereich": "Datenbank",
                    "problem": (
                        f"WAL-Datei ist {wal_bytes / 1024 / 1024:.1f} MB gross"
                        + (" und der Checkpoint wird blockiert — ein "
                           "zweiter PBP-Prozess (Dashboard-Fenster?) hält "
                           "die Datenbank offen" if cp.get("blockiert")
                           else "")
                    ),
                    "loesung": (
                        "Alle PBP-Fenster ausser einem schliessen (auch das "
                        "separate Dashboard-Konsolenfenster). Beim nächsten "
                        "sauberen Beenden wird die WAL zurückgeschrieben. "
                        "NICHT den Prozess hart beenden — die ausstehenden "
                        "Schreibvorgänge stecken in der WAL."
                    ),
                }
                if cp.get("blockiert"):
                    probleme.append({**eintrag, "schwere": "kritisch"})
                else:
                    warnungen.append(eintrag)
            else:
                info.append({
                    "bereich": "Datenbank",
                    "meldung": (f"WAL gesund ({wal_bytes / 1024:.0f} KB, "
                                "Checkpoint läuft durch)."),
                })
        except Exception as e:
            logger.debug("WAL-Check fehlgeschlagen: %s", e)

        # --- Wer haelt das Dashboard und den Planer? (#1155) ---
        # Zwei PBP-Prozesse teilen sich Port 8200 nicht. Der zweite startet
        # weder Dashboard noch Planer — und uebernimmt, sobald der Port frei
        # wird. Die Auskunft steht hier, weil sonst niemand erfaehrt, warum
        # "die tägliche Sicherung" nicht laeuft.
        try:
            from ..services import dashboard_halter as _dh
            halter = _dh.beschreiben()
            if halter:
                if halter["art"] == "warnung":
                    warnungen.append({
                        "bereich": "Dashboard", "problem": halter["meldung"],
                        "loesung": halter.get("loesung") or (
                            "Claude Desktop vollständig beenden und neu starten; "
                            "prüfe, ob ein anderes Programm Port 8200 belegt."),
                    })
                else:
                    info.append({"bereich": "Dashboard", "meldung": halter["meldung"]})
        except Exception as e:
            logger.debug("Dashboard-Halter-Check fehlgeschlagen: %s", e)

        # --- Vollstaendigkeit von Interview-Verfahren (#825, D32) ---
        # KEIN auto_fix: alle Befunde erfordern Wissen, das nur der Mensch
        # hat — wer im Gespraech war, laesst sich nicht ableiten. Jeder
        # Befund ist per diagnose_befund_abweisen dauerhaft abweisbar.
        interview_befunde = []
        try:
            from ..services.interview_vollstaendigkeit import (
                pruefe_interview_vollstaendigkeit)
            interview_befunde = pruefe_interview_vollstaendigkeit(db)
            for b in interview_befunde:
                warnungen.append({
                    "bereich": "Interview-Vollstaendigkeit",
                    "problem": b["befund"],
                    "loesung": (f"Deeplink: {b['deeplink']} — abweisen mit "
                                f"diagnose_befund_abweisen('{b['id']}')"),
                    "befund_id": b["id"],
                })
        except Exception as e:
            logger.debug("Interview-Vollstaendigkeits-Check fehlgeschlagen: "
                         "%s", e)

        # --- Vorbereitung passt nicht mehr zum Termin (#1123) ---
        # Nur Befund, kein auto_fix: Titel und Beschreibung sind Freitext,
        # teils vom Nutzer ergaenzt.
        try:
            from ..services.termin_folgen import abweichende_vorbereitungen
            for b in abweichende_vorbereitungen(db):
                warnungen.append({
                    "bereich": "Vorbereitung",
                    "problem": (f"Die Aufgabe '{b['titel']}' nennt "
                                f"{', '.join(b['genannt'])}, der Termin ist "
                                f"aber {', '.join(b['termine'])}."),
                    "loesung": (f"todo_bearbeiten('{b['todo_id']}', titel=...) "
                                "— Titel und Beschreibung anpassen"),
                })
        except Exception as e:
            logger.debug("Vorbereitungs-Check fehlgeschlagen: %s", e)

        # --- Ergebnis ---
        gesundheit = "kritisch" if probleme else "warnungen" if warnungen else "gesund"
        result = {
            "status": gesundheit,
            "zusammenfassung": (
                f"{len(probleme)} Probleme, {len(warnungen)} Warnungen, {len(info)} Infos"
            ),
        }
        if probleme:
            result["probleme"] = probleme
        if warnungen:
            result["warnungen"] = warnungen
        if info:
            result["info"] = info
        if fixes:
            result["automatisch_behoben"] = fixes
        if gesundheit == "gesund":
            result["nachricht"] = "Alles in Ordnung! Dein PBP-System ist gesund."
        elif gesundheit == "kritisch":
            result["nachricht"] = "Es gibt kritische Probleme die zuerst behoben werden müssen."
        else:
            result["nachricht"] = "Es gibt Verbesserungsmöglichkeiten. Schau dir die Warnungen an."

        # v1.6.9 (#574): Hash-Format-Konsistenz-Check.
        # Nach Migration v31 sollten alle Eintraege mit profile_id im
        # Format '{pid}:hash' vorliegen. Mischformen sind ein Hinweis auf
        # eine fehlgeschlagene oder unvollstaendige Migration.
        try:
            conn = db.connect()
            mixed = conn.execute(
                "SELECT COUNT(*) AS n FROM jobs "
                "WHERE hash NOT LIKE '%:%' AND profile_id IS NOT NULL AND profile_id != ''"
            ).fetchone()
            mixed_count = mixed["n"] if mixed else 0
            if mixed_count > 0:
                warnungen.append({
                    "bereich": "Datenbank",
                    "problem": f"{mixed_count} Stellen haben altes Hash-Format (ohne profile_id-Praefix)",
                    "loesung": "Diese Einträge werden bei Bedarf von _job_hash_candidates() trotzdem gefunden, "
                               "aber stellen_anzeigen() könnte sie unterschlagen. Schema-Migration v31 erneut "
                               "ausführen oder Issue auf GitHub melden.",
                })
        except Exception:
            pass

        # v1.7.31 (#980, D42): Nachfassungen, die als "erledigt" gefuehrt
        # werden, obwohl der Mensch "hinfaellig" angeklickt hat.
        #
        # Der Aufgaben-Tab rief seit v1.7.12 eine Route auf, die es nicht
        # gab (`.../obsolete`), und fiel im catch auf `.../complete`
        # zurueck — hinfaellig wurde still als erledigt gespeichert. Die
        # betroffenen Zeilen zaehlen seitdem in den Reaktionszeiten (D29)
        # und in der Stil-Auswertung als durchgefuehrte Nachfassung.
        #
        # EHRLICHE GRENZE, damit sie niemand nachmisst: die Datensaetze
        # tragen kein Herkunftsfeld. Ob eine erledigte Nachfassung ueber
        # den Aufgaben-Tab oder ueber den Kalender kam, laesst sich NICHT
        # rekonstruieren. Die Timeline-Notiz "Nachfass erledigt" entsteht
        # ausserdem nur, wenn beim Abhaken eine Notiz mitkam — sie ist ein
        # schwacher Hinweis, kein Beweis. Deshalb kein automatischer
        # Rueckbau und kein auto_fix, sondern eine Liste zum Durchsehen.
        try:
            conn = db.connect()
            verdaechtig = conn.execute(
                """SELECT f.id, f.application_id, f.completed_at,
                          a.company, a.title
                   FROM follow_ups f
                   LEFT JOIN applications a ON a.id = f.application_id
                   WHERE f.status = 'erledigt'
                     AND f.completed_at >= '2026-08-11'
                     AND (a.profile_id=? OR a.profile_id IS NULL)
                     AND NOT EXISTS (
                         SELECT 1 FROM application_events e
                         WHERE e.application_id = f.application_id
                           AND e.notes LIKE 'Nachfass erledigt%')
                   ORDER BY f.completed_at DESC""",
                (db.get_active_profile_id(),)).fetchall()
            if verdaechtig:
                warnungen.append({
                    "bereich": "Nachfassungen",
                    "problem": (
                        f"{len(verdaechtig)} Nachfassung(en) stehen auf "
                        "'erledigt', ohne dass eine Erledigt-Notiz dazu "
                        "existiert. Bis v1.7.31 speicherte der "
                        "Aufgaben-Tab 'hinfaellig' still als 'erledigt' "
                        "(#980) — ein Teil dieser Einträge könnte davon "
                        "stammen."),
                    "loesung": (
                        "Durchsehen und, wo es nicht stimmt, mit "
                        "follow_up_hinfaellig(id) korrigieren. Der Fehler "
                        "selbst ist ab v1.7.31 behoben; welche Zeile "
                        "betroffen war, lässt sich nicht rekonstruieren "
                        "— die Liste ist ein Anhaltspunkt, kein Befund."),
                    "eintraege": [
                        {"id": str(r["id"])[:8],
                         "bewerbung_id": r["application_id"],
                         "firma": r["company"], "stelle": r["title"],
                         "erledigt_am": (r["completed_at"] or "")[:10]}
                        for r in verdaechtig[:20]
                    ],
                })
        except Exception:
            pass

        # v1.7.32 (#981, D43): Bewerbungen mit einem Status, den die
        # Whitelist nicht kennt.
        #
        # Der Stellen-Dialog bot bis v1.7.31 "Entwurf" an; `VALID_STATUSES`
        # kennt den Wert nicht, und `POST /api/applications` prueste ihn
        # nicht. Solche Bewerbungen sind fuer `bewerbung_status_aendern`,
        # die Statusverteilung und die Status-Journey unsichtbar — sie
        # sehen nicht kaputt aus, sie sind nur nirgends dabei.
        #
        # Kein auto_fix: welcher Status gemeint war, weiss nur der Mensch.
        # `in_vorbereitung` ist der naheliegende Vorschlag, aber wer sich
        # damals schon beworben hatte, braucht `beworben` samt Datum.
        try:
            from .bewerbungen import VALID_STATUSES
            unbekannt = {}
            for app in (db.get_applications() or []):
                st = (app.get("status") or "").strip()
                if st and st not in VALID_STATUSES:
                    unbekannt.setdefault(st, []).append(app)
            if unbekannt:
                gesamt = sum(len(v) for v in unbekannt.values())
                warnungen.append({
                    "bereich": "Bewerbungen",
                    "problem": (
                        f"{gesamt} Bewerbung(en) tragen einen Status, den "
                        "PBP nicht kennt: "
                        + ", ".join(f"'{k}' ({len(v)}x)"
                                    for k, v in sorted(unbekannt.items()))
                        + ". Sie fehlen in der Statusverteilung und in der "
                        "Status-Journey. Bis v1.7.31 konnte der Dialog im "
                        "Stellen-Tab 'entwurf' erzeugen (#981)."),
                    "loesung": (
                        "Je Bewerbung entscheiden und mit "
                        "bewerbung_status_aendern(id, 'in_vorbereitung') "
                        "bzw. 'beworben' (dann mit Datum) korrigieren. "
                        "Automatisch geht das nicht — welcher Status "
                        "gemeint war, steht nirgends."),
                    "eintraege": [
                        {"bewerbung_id": a.get("id"), "firma": a.get("company"),
                         "stelle": a.get("title"), "status": a.get("status")}
                        for v in unbekannt.values() for a in v[:20]
                    ],
                })
        except Exception:
            pass

        # Bugreport-Hinweis bei kritischen Problemen
        if probleme:
            result["bugreport_hinweis"] = (
                "Falls du ein technisches Problem vermutest, erstelle einen Bugreport: "
                "Kopiere diese Diagnose-Ausgabe und sende sie an den Entwickler."
            )

        if interview_befunde:
            result["interview_vollstaendigkeit"] = interview_befunde

        return result

    @mcp.tool()
    def dokumente_ohne_bewerbung(nur_verdaechtige: bool = True) -> dict:
        """v1.7.12 (#797, E20): findet lose Dokumente samt Zuordnungs-
        Vorschlag — die Frage 'welche Dokumente hängen an keiner
        Bewerbung, obwohl es die passende gibt?' war vorher NUR per
        Direkt-SQL beantwortbar (#514-Verstoss; belegt: 48 von 223 lose,
        9 davon gehörten nachweislich zu einer Bewerbung).

        Drei Verdachtssignale, stärkstes zuerst: das Geschwister-
        Dokument desselben Mail-Threads hängt bereits an einer Bewerbung
        (Betreff-Stamm-Abgleich); der Dateiname enthält eine Firma aus
        dem Bewerbungsbestand; der Dokumenttyp gehört fast immer zu
        einem Vorgang (Absage, Angebot, Antwort, ...).

        KEIN auto_fix — Zuordnung ist eine inhaltliche Entscheidung.
        Verknüpfen nach Bestaetigung: dokument_verknuepfen(dokument_id,
        bewerbung_id). Zusätzlich werden kaputte Verknüpfungen gemeldet
        (zeigen auf keine existierende Bewerbung, #796-Anschluss).

        Args:
            nur_verdaechtige: True (Default) = nur Fälle mit
                Verdachtsmoment; False = alle losen Dokumente.
        """
        from ..services.dokument_zuordnung import (
            finde_lose_dokumente, pruefe_verknuepfungs_integritaet)
        result = finde_lose_dokumente(db, nur_verdaechtige=nur_verdaechtige)
        kaputt = pruefe_verknuepfungs_integritaet(db)
        if kaputt:
            result["kaputte_verknuepfungen"] = kaputt
        result["hinweis"] = (
            "Vorschläge mit Konfidenz 'hoch' stammen aus dem Thread-"
            "Signal. Verknuepfen: dokument_verknuepfen(dokument_id, "
            "bewerbung_id) — erst nach Sichtung, nie pauschal.")
        return result

    @mcp.tool()
    def diagnose_befund_abweisen(befund_id: str) -> dict:
        """Weist einen Vollständigkeits-Befund DAUERHAFT ab (#825, D32).

        Der Befund kommt bei keinem späteren pbp_diagnose-Lauf wieder —
        ein weggeklickter Hinweis, der wiederkehrt, wird nach dem dritten
        Mal ignoriert und entwertet auch die berechtigten. Die IDs stehen
        in pbp_diagnose() unter interview_vollstaendigkeit.
        """
        from ..services.interview_vollstaendigkeit import (
            befund_abweisen, befund_stand)
        # #1148: eine ID, die es nicht gibt, wurde "abgewiesen" gemeldet.
        if befund_stand(db, befund_id) == "unbekannt":
            return {
                "fehler": f"Einen Befund mit der ID '{befund_id}' gibt es nicht (mehr).",
                "befund_id": befund_id,
                "hinweis": ("Die IDs stehen bei den Warnungen aus pbp_diagnose() "
                            "(Bereich Interview-Vollständigkeit, Feld befund_id)."),
            }
        ok = befund_abweisen(db, befund_id)
        return {
            "status": "abgewiesen" if ok else "war_bereits_abgewiesen",
            "befund_id": befund_id,
            "hinweis": "Dauerhaft — der Befund erscheint nicht erneut.",
        }

    def _keyword_vorschlaege_aus_profil(muss, plus, ausschluss) -> dict:
        """G17/F24 (#744/#745): Keyword-Vorschlaege fuer frische Profile
        ohne Stellen-Bestand. Lokale KI bevorzugt (EXTRACT_KEYWORDS),
        sonst Heuristik aus Jobtiteln + fachlichen Skills.
        Kein MCP-Tool — interner Helper von keyword_vorschlaege."""
        profile = db.get_profile()
        if not profile:
            return kein_profil("passende Suchbegriffe vorschlagen")

        vorhandene = muss + plus + ausschluss
        bereits = {str(v).lower() for v in vorhandene}
        quelle = "heuristik_profil"
        vorschlag_muss: list = []
        vorschlag_plus: list = []

        # F24 (#745): lokale KI bevorzugt — Feature-Gate + Verfuegbarkeit
        try:
            if db.is_ki_feature_enabled("stellenanalyse"):
                from ..services.llm_service import (
                    Backend, TaskKind, build_profil_kurztext, get_llm_service,
                )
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
                if s.get("name")
                and s.get("category") in ("fachlich", "tool", "methodisch")
            ][:8]

        # Bereits gesetzte Keywords nicht nochmal vorschlagen
        vorschlag_muss = [k for k in vorschlag_muss if str(k).lower() not in bereits]
        vorschlag_plus = [
            k for k in vorschlag_plus
            if str(k).lower() not in bereits
            and str(k).lower() not in {str(m).lower() for m in vorschlag_muss}
        ]

        return {
            "aktive_stellen": 0,
            "datenquelle": (
                "Profil via lokale KI" if quelle == "lokale_ki"
                else "Profil (Heuristik: Jobtitel + Skills)"
            ),
            "quelle": quelle,
            "aktuelle_keywords": {"muss": muss, "plus": plus, "ausschluss": ausschluss},
            "profil_vorschlaege": {
                "muss": vorschlag_muss,
                "plus": vorschlag_plus,
            },
            "hinweis": (
                "Noch keine Stellen im Bestand — diese Vorschläge stammen aus "
                "deinem Profil. Zeige sie dem User zur Bestaetigung, übernimm "
                "sie mit suchkriterien_setzen(keywords_muss=[...], "
                "keywords_plus=[...]) und starte dann die erste Suche mit "
                "jobsuche_starten()."
            ),
        }

    @mcp.tool()
    def keyword_vorschlaege() -> dict:
        """Analysiert Bewerbungen vs. abgelehnte Stellen und schlägt
        Keyword-Anpassungen vor (#184 / #500 v1.6.0-beta.29).

        v1.7.4 (#744/#745): Ohne Stellen-Bestand (frisches Profil) kommen
        die Vorschläge aus dem Profil — lokale KI bevorzugt, sonst
        Jobtitel-/Skill-Heuristik. Antwortfeld `profil_vorschlaege`.

        Datenquelle (in dieser Reihenfolge):
            1. Beste Quelle: Stellen mit Bewerbung vs. dismissed Stellen.
               Was unterscheidet die Stellen, die du ANGEFASST hast,
               von denen, die du ABGELEHNT hast?
            2. Fallback: gut/schlecht bewertete aktive Stellen
               (alter Score-basierter Mechanismus, falls noch zu wenig
               Bewerbungen/Ablehnungen vorhanden).

        TF-IDF-ähnliche Spezifitaets-Heuristik: Begriffe die in zu
        vielen Quellen vorkommen werden abgewertet (Stoppwörter sind
        nicht alle Stoppwörter, manche sind nur "in jeder
        Stellenbeschreibung häufig"). Ohne tiefere LLM-Analyse, aber
        deutlich brauchbarer als die alte Implementierung — siehe
        v1.7.0 Local-LLM-Roadmap für den nächsten Schritt.
        """
        criteria = db.get_search_criteria()
        muss = [kw.lower() for kw in criteria.get("keywords_muss", [])]
        plus = [kw.lower() for kw in criteria.get("keywords_plus", [])]
        ausschluss = [kw.lower() for kw in criteria.get("keywords_ausschluss", [])]
        alle_keywords = set(muss + plus)

        # v1.7.117 (#1052): Stoppwoerter und Begriffsextraktion wohnen
        # im Dienst. Dieselbe Frage — welche Woerter eines
        # Anzeigentextes tragen Inhalt — beantwortet auch das
        # Neigungssignal; zwei Fassungen liefen beim ersten neuen
        # Fuellwort auseinander (#963). Vor der Umstellung
        # gegengeprueft: die wirksamen Teile beider Listen waren
        # zeichengleich, 111 zu 111.
        from ..services.neigung import begriffe as _extract_terms

        # Versuch 1: Bewerbungen vs. abgelehnte Stellen (User-Wunsch)
        from ..services import bewerbung_status as _status  # #1103
        applications = db.get_applications()
        applied_hashes = {
            a["job_hash"] for a in applications
            if a.get("job_hash") and a.get("status") not in (
                *_status.ARCHIV, "passt_nicht"
            )
        }
        dismissed_jobs = db.get_dismissed_jobs() if hasattr(db, "get_dismissed_jobs") else []

        all_jobs = db.get_active_jobs(exclude_blacklisted=True)
        applied_job_objs = [j for j in all_jobs if j.get("hash") in applied_hashes]
        # Falls bereits-beworben Stellen aussortiert sind, in dismissed_jobs schauen
        if not applied_job_objs and applied_hashes and dismissed_jobs:
            applied_job_objs = [j for j in dismissed_jobs if j.get("hash") in applied_hashes]

        # Datenquellen-Wahl: applied vs dismissed bevorzugt, sonst Score-Fallback
        use_application_source = (
            len(applied_job_objs) >= 3 and len(dismissed_jobs) >= 3
        )

        if use_application_source:
            good_jobs = applied_job_objs
            bad_jobs = [j for j in dismissed_jobs if j.get("hash") not in applied_hashes]
            datenquelle = (
                f"Vergleich: {len(good_jobs)} Stellen mit Bewerbung "
                f"vs. {len(bad_jobs)} aussortierte Stellen"
            )
        else:
            # Fallback: alte Score-basierte Logik (zirkulaer, aber besser als gar nichts)
            good_jobs = [j for j in all_jobs if j.get("score", 0) >= 3]
            bad_jobs = [j for j in all_jobs if j.get("score", 0) <= 1]
            datenquelle = (
                f"Score-Vergleich (kein Bewerbungs-Vergleich möglich, "
                f"Bewerbungen: {len(applied_job_objs)}, "
                f"Aussortiert: {len(dismissed_jobs)})"
            )

        if not all_jobs:
            # G17/F24 (#744/#745, v1.7.4): frueher eine Sackgasse ("starte
            # zuerst eine Jobsuche") — genau der Punkt, an dem ein Einsteiger
            # OHNE Stellen-Bestand Keywords braucht. Jetzt: Vorschlaege aus
            # dem Profil, lokale KI bevorzugt, sonst Skill-/Titel-Heuristik.
            return _keyword_vorschlaege_aus_profil(muss, plus, ausschluss)

        from collections import Counter as _Counter
        good_words = _Counter()
        bad_words = _Counter()
        # Document Frequency — fuer TF-IDF-Spezifitaets-Heuristik
        all_jobs_count = max(1, len(all_jobs))
        doc_freq = _Counter()

        for j in all_jobs:
            text = f"{j.get('title', '')} {(j.get('description') or '')[:1500]}"
            unique_terms = set(_extract_terms(text))
            for term in unique_terms:
                doc_freq[term] += 1
        for j in good_jobs:
            text = f"{j.get('title', '')} {(j.get('description') or '')[:1500]}"
            for term in _extract_terms(text):
                good_words[term] += 1
        for j in bad_jobs:
            text = f"{j.get('title', '')} {(j.get('description') or '')[:1500]}"
            for term in _extract_terms(text):
                bad_words[term] += 1

        # Spezifitaets-Filter: Begriffe die in mehr als 70% aller Stellen
        # vorkommen sind nicht aussagekraeftig, auch wenn sie nicht in
        # den Stoppwoertern sind.
        TOO_GENERIC_THRESHOLD = 0.7
        too_generic = {
            term for term, count in doc_freq.items()
            if count / all_jobs_count > TOO_GENERIC_THRESHOLD
        }

        vorschlaege_plus = []
        vorschlaege_ausschluss = []

        min_freq = max(2, len(good_jobs) // 4) if good_jobs else 2
        for term, count in good_words.most_common(80):
            if term in alle_keywords or term in too_generic:
                continue
            if count < min_freq:
                continue
            ratio = count / max(1, bad_words.get(term, 0))
            if ratio >= 2:
                vorschlaege_plus.append({
                    "keyword": term,
                    "in_guten_stellen": count,
                    "in_schlechten_stellen": bad_words.get(term, 0),
                })

        # beta.35: Term darf nur Ausschluss sein, wenn er in KEINER
        # User-Bewerbung vorkommt — sonst empfiehlt PBP echte Zielbegriffe
        # zur Ablehnung (User-Beobachtung mit "manager"/"consultant").
        min_bad_freq = max(2, len(bad_jobs) // 4) if bad_jobs else 2
        for term, count in bad_words.most_common(50):
            if term in alle_keywords or term in ausschluss or term in too_generic:
                continue
            if count < min_bad_freq:
                continue
            if good_words.get(term, 0) > 0:
                continue
            vorschlaege_ausschluss.append({
                "keyword": term,
                "in_schlechten_stellen": count,
                "in_guten_stellen": 0,
            })

        # Keywords die in keiner Stelle vorkommen (tote Keywords)
        from ..job_scraper import _fuzzy_keyword_match, _muss_tor_match
        tote_keywords = []
        all_text = " ".join(
            f"{j.get('title', '')} {(j.get('description') or '')[:500]}"
            for j in all_jobs
        ).lower()
        # #1287: ein MUSS-Begriff lebt nur, wenn er das Tor oeffnet —
        # verstreute Einzelwoerter zaehlen nicht (dieselbe Frage wie im Score).
        for kw in muss:
            if not _muss_tor_match(kw, all_text):
                tote_keywords.append(kw)
        for kw in plus:
            if not _fuzzy_keyword_match(kw, all_text):
                tote_keywords.append(kw)

        # v1.7.17 (#908 Befund 3): der haeufigste Ablehnungsgrund
        # (falsches_fachgebiet, im Bestand 1200+ Nennungen) erzeugte NULL
        # Lerneffekt — sein Lerneffekt liegt nicht in einem Regler,
        # sondern in den Begriffen. Hier: haeufigste Titel-Begriffe der
        # so aussortierten Stellen, die in keiner beworbenen Stelle
        # vorkommen, als MINUS-Kandidaten MIT Belegen. Der Nutzer
        # entscheidet, PBP rechnet vor.
        minus = [kw.lower() for kw in criteria.get("keywords_minus", [])]
        fachgebiet_jobs = [
            j for j in (dismissed_jobs or [])
            if "falsches_fachgebiet" in str(j.get("dismiss_reason") or "")
        ]
        minus_kandidaten = []
        if len(fachgebiet_jobs) >= 5:
            fg_words = _Counter()
            fg_beispiele: dict = {}
            for j in fachgebiet_jobs:
                titel = j.get("title", "") or ""
                for term in set(_extract_terms(titel)):
                    fg_words[term] += 1
                    fg_beispiele.setdefault(term, [])
                    if len(fg_beispiele[term]) < 3 and titel not in fg_beispiele[term]:
                        fg_beispiele[term].append(titel[:80])
            for term, count in fg_words.most_common(30):
                if count < 3:
                    break
                if (term in alle_keywords or term in ausschluss
                        or term in minus or term in too_generic):
                    continue
                # niemals Zielbegriffe vorschlagen: Begriff darf in keiner
                # beworbenen Stelle auftauchen (beta.35-Regel)
                if good_words.get(term, 0) > 0:
                    continue
                minus_kandidaten.append({
                    "keyword": term,
                    "in_aussortierten_fachgebiet_stellen": count,
                    "beispiel_titel": fg_beispiele.get(term, []),
                })
                if len(minus_kandidaten) >= 8:
                    break

        return {
            "aktive_stellen": len(all_jobs),
            "gut_bewertet": len(good_jobs),
            "schlecht_bewertet": len(bad_jobs),
            "datenquelle": datenquelle,  # neu: erklaert die Vorschlags-Basis
            "aktuelle_keywords": {
                "muss": muss,
                "plus": plus,
                "ausschluss": ausschluss,
            },
            "vorschlaege_plus": vorschlaege_plus[:10],
            "vorschlaege_ausschluss": vorschlaege_ausschluss[:5],
            # #908: MINUS-Kandidaten aus dem haeufigsten Ablehnungsgrund,
            # mit Trefferzahl und Beispiel-Titeln als Beleg. Uebernehmen:
            # suchkriterien_bearbeiten(aktion='hinzufuegen',
            # kategorie='minus', werte=[...]).
            "minus_kandidaten_fachgebiet": minus_kandidaten,
            "tote_keywords": tote_keywords,
            "hinweis": (
                "Nutze suchkriterien_bearbeiten() um Keywords anzupassen. "
                "Tote Keywords matchen in keiner aktiven Stelle — prüfe ob sie noch relevant sind."
            ) if tote_keywords or vorschlaege_plus else
            "Deine Keywords passen gut zu den aktuellen Stellen."
        }

    @mcp.tool()
    def recherche_speichern(
        text: str,
        job_hash: str = "",
        bewerbung_id: str = "",
        kategorie: str = "allgemein"
    ) -> dict:
        """Speichert eine Recherche-Analyse dauerhaft zu einer Stelle oder Bewerbung (#240).

        Nutze dieses Tool, um Ergebnisse aus firmen_recherche(), branchen_trends(),
        skill_gap_analyse() oder eigene Notizen zu persistieren. Gespeicherte
        Recherchen bleiben über Chat-Sessions hinweg erhalten.

        Args:
            text: Der Analysetext / die Recherche-Ergebnisse
            job_hash: Hash der Stelle (optional, wenn stellenbezogen)
            bewerbung_id: ID der Bewerbung (optional, wenn bewerbungsbezogen)
            kategorie: Art der Recherche (allgemein, firmenrecherche, skillgap, gehalt, markt)
        """
        if not job_hash and not bewerbung_id:
            return {"fehler": "Entweder job_hash oder bewerbung_id muss angegeben werden."}
        if not (text or "").strip():
            return {"fehler": "Kein Text angegeben."}

        # Ziele validieren
        ziel_bewerbung = None
        ziel_job = None
        if bewerbung_id:
            app = _pg.bewerbung_des_aktiven_profils(db, bewerbung_id)
            if not app:
                return {"fehler": f"Bewerbung {bewerbung_id} nicht gefunden."}
            ziel_bewerbung = bewerbung_id
            # Ohne expliziten job_hash: verknuepfte Stelle mitbinden, damit die
            # Recherche auch im Stellen-Detail auftaucht (n:m, #472).
            if not job_hash and app.get("job_hash"):
                ziel_job = app.get("job_hash")
        if job_hash:
            if not db.get_job(job_hash):
                return {"fehler": f"Stelle {job_hash} nicht gefunden."}
            ziel_job = job_hash

        # #674: strukturierter Eintrag in die research_notes-Tabelle (NICHT in
        # applications.fit_analyse und NICHT in den manuellen Notizblock
        # jobs.research_notes). Macht #673 (Anzeige) zu einer einfachen Query.
        note_id = db.add_research_note(
            kategorie=kategorie, text=text,
            bewerbung_id=ziel_bewerbung, job_hash=ziel_job,
        )

        saved_to = []
        if ziel_bewerbung:
            saved_to.append(f"Bewerbung {ziel_bewerbung}")
        if ziel_job:
            saved_to.append(f"Stelle {str(ziel_job)[:8]}")

        return {
            "status": "gespeichert",
            "id": note_id,
            "gespeichert_in": saved_to,
            "zielfeld": "research_notes-Tabelle (Bewerbungs-Detail, Abschnitt 'Recherchen')",
            "kategorie": (kategorie or "allgemein").strip().lower(),
            "laenge": len(text),
            "hinweis": "Recherche strukturiert gespeichert und im Detail-Dialog unter "
                       "'Recherchen' sichtbar. Auslesen via bewerbung_details.",
        }

    # ========================================================================
    # v1.6.3 / #514 — Capability-Awareness + Limitation-Reporting
    # ========================================================================

    def _dashboard_saetze(pakete_aus=()) -> list:
        try:
            from ..services.onboarding_hints import dashboard_saetze
            return dashboard_saetze(pakete_aus)
        except Exception:
            return []

    @mcp.tool()
    def expertenmodus_setzen(an: bool) -> dict:
        """Blendet Wartungs- und Entwicklerwerkzeuge ein oder aus.

        Vorgabe ist aus: im Alltag braucht niemand Reparatur- und
        Nachziehläufe. Einschalten, wenn der Mensch ausdrücklich eine
        Reparatur oder Diagnose will, die pbp_capabilities(kategorie=
        'wartung') nennt. Die Einstellung bleibt bis zum Ausschalten.

        Args:
            an: True zeigt die Werkzeuge, False blendet sie aus.
        """
        ergebnis = _werkzeug_katalog.expertenmodus_setzen(db, bool(an), mcp=mcp)
        return _eigene_sitzung_melden(ergebnis)

    def _eigene_sitzung_melden(ergebnis: dict) -> dict:
        """#1454: die eigene Sitzung bekommt die Meldung auch dann, wenn der Server sie noch nicht kennt
        (das Werkzeug laeuft in einem Worker-Thread von anyio; `from_thread` erreicht die Schleife der Sitzung)."""
        try:
            from fastmcp.server.dependencies import get_context
            import anyio.from_thread
            sitzung = get_context().session
            if not _werkzeug_katalog.sitzung_bekannt(sitzung):
                anyio.from_thread.run(sitzung.send_tool_list_changed)
                ergebnis["gemeldet"] = (ergebnis.get("gemeldet") or 0) + 1
        except Exception as exc:  # noqa: BLE001
            logger.debug("Aenderung der Werkzeugliste nicht gemeldet: %s", exc)
        return ergebnis

    @mcp.tool()
    def werkzeugpakete(aktion: str = "anzeigen", voreinstellung: str = "", pakete: list[str] | None = None,
                       bestaetigt: bool = False) -> dict:
        """Zeigt oder setzt, welche Bereiche (Werkzeugpakete) Claude sieht. Setzen nur auf ausdrücklichen Wunsch,
        sonst den Link nennen.

        Args:
            aktion: 'anzeigen' oder 'setzen'.
            voreinstellung: 'sparsam' oder 'alles'.
            pakete: statt dessen die Bereiche, die an sein sollen.
            bestaetigt: True, wenn der Mensch es ausdrücklich will.
        """
        from ..services import werkzeugpakete as _wp
        aktion = (aktion or "anzeigen").strip().lower()
        if aktion == "anzeigen":
            return _wp.anzeigen(db, mcp)
        if aktion != "setzen":
            return {"fehler": f"Unbekannte Aktion '{aktion}'. Möglich: 'anzeigen', 'setzen'."}
        try:
            neu = _wp.normalisieren(voreinstellung or None, pakete)
        except _wp.PaketFehler as exc:
            return {"fehler": str(exc)}
        if not bestaetigt:
            jetzt = set(_wp.pakete_lesen(db)["pakete"])
            return {
                "vorschau": True,
                "einschalten": [p for p in neu if p not in jetzt],
                "ausschalten": [p for p in _werkzeug_katalog.PAKETE if p in jetzt and p not in neu],
                "hinweis": ("Noch nichts geändert. Frag den Menschen, ob er das will, und ruf dann mit "
                            "bestaetigt=True auf. Alternativ den Link nennen: dort schaltet er selbst."),
                "link": _wp.anzeigen(db, mcp)["link"],
                "wirkung": _wp.WIRKUNG_SATZ,
            }
        return _eigene_sitzung_melden(_wp.setzen(db, pakete=neu, mcp=mcp))

    @mcp.tool()
    def pbp_capabilities(kategorie: str = "") -> dict:
        """Liefert eine kuratierte Übersicht aller PBP-MCP-Fähigkeiten (#514).

        ZWECK: Wenn du als KI unklar bist was PBP für eine User-Anfrage anbieten
        kann — RUFE DIESES TOOL AUF, bevor du auf andere Tools (Filesystem,
        sqlite-MCP, Direct-DB-Write) ausweichst. Direkte Eingriffe in die
        SQLite-Datei umgehen die PBP-Lifecycle-Logik und korrumpieren die
        Datenkonsistenz.

        Args:
            kategorie: Optional. Eine der folgenden Kategorien für Detail-View:
                'profil', 'jobsuche', 'bewerbungen', 'dokumente', 'kalender',
                'analyse', 'export', 'workflows', 'einstellungen', 'system',
                oder die Kennung eines Werkzeugpakets ('bewerben', ...).
                Leer = Übersicht aller Kategorien.
        """
        catalog = {
            "profil": {
                "use_case": "Profil aufbauen, bearbeiten, exportieren. Skills, Berufserfahrung, Ausbildung, Praeferenzen.",
                "hauptwerkzeuge": [
                    "ersterfassung_starten — Geführtes Profil-Interview",
                    "dokument_profil_extrahieren — CV-Upload -> Profilfelder",
                    "profil_bearbeiten / position_hinzufuegen / skill_hinzufuegen / ausbildung_hinzufuegen",
                    "profile_auflisten / profil_wechseln / neues_profil_erstellen — Multi-Profil",
                    "profil_exportieren / profil_importieren — Backup & Migration",
                    # #696-B: war faelschlich unter 'bewerbungen' als Interview-Nachgang gelistet
                    "kennlerngespraech_abschliessen — Profil-Onboarding-Gespräch als abgeschlossen markieren (Dashboard-Wizard geht weiter)",
                    "profil_notizen_aufraeumen — Profilnotizen mit Bewerbungsbezug in die Timeline verschieben (#1056)",
                    # #1070: die Einordnung war ueber kein Werkzeug
                    # erreichbar, obwohl das Wiki einen Weg versprach.
                    "profil_einordnung — Wie PBP dein Profil einordnet: Berufsfeld, Anforderungsniveau, Beschäftigungsform und die daraus empfohlenen Quellen",
                ],
            },
            "jobsuche": {
                "use_case": "Stellen suchen, bewerten, sortieren. Suchkriterien, Quellen-Diagnose, Scoring.",
                "hauptwerkzeuge": [
                    "jobsuche_starten — Hintergrund-Suche auf konfigurierten Quellen",
                    "jobsuche_status — Fortschritt einer laufenden Suche",
                    "stellen_anzeigen — Liste mit Filter (Score, Quelle, Alter, Sprache, gespeicherte Ansicht)",
                    "stelle_einordnen — EINZELNE Stelle aussortieren oder als-passend",
                    "stellen_bulk_bewerten — VIELE Stellen mit Filter aussortieren (#514). IMMER bevorzugen wenn mehr als ~10 Stellen betroffen. dry_run=True Default.",
                    "stelle_bearbeiten / stelle_manuell_anlegen / stelle_mergen",
                    "stellen_filter_verwalten — eigene Filter speichern: Ansicht (nur filtern) oder Regel (neue Treffer nach jeder Suche aussortieren, Gründe nur aus der Liste), mit Testen, An/Aus, Löschen (#1307)",
                    "stelle_reaktivieren — aussortierte Stelle wieder aktivieren",
                    "stellen_entfernen_nach_quelle — Stellen einer abgewählten Quelle ENDGUELTIG loeschen (#1075), dry_run=True Default",
                    "stelle_wiedergaenger_pruefen — wiederkehrende Stellen erkennen (KI-frei)",
                    "fit_analyse — Profil-vs-Stelle Punkt-für-Punkt-Vergleich",
                    "scoring_konfigurieren / scoring_vorschau — Gewichtungs-Regler",
                    "suchkriterien_setzen / suchkriterien_bearbeiten / suchkriterien_anzeigen — inkl. keywords_minus (weiche Abwertung)",
                    "suchprofil_aktualisieren / suchprofile_auflisten — Kriterien als Suchprofil speichern",
                    # #1062: stand in keiner Kategorie — der Dashboard-Satz fuehrte
                    # deshalb zu `keyword_vorschlaege`, dem falschen Nachbarn.
                    "profil_suchbegriffe_abgleichen — Suchbegriffe gegen das Profil: fehlende Skills, Widersprüche, Rahmenbegriffe (Vorschläge, schreibt nur auf Ansage)",
                    "kalibrierung_backtest — Schwellenwert aus der eigenen Bewerbungshistorie vorschlagen (Schattenrechnung, schreibt nichts)",
                    "scores_neu_berechnen — Punkte aller Stellen neu rechnen; danach ist bekannt, auf welchem Stand sie beruhen (#954)",
                    # #1063: die Schwelle ist eine STUFE, keine Zahl mehr.
                    "score_verteilung_anzeigen — Score-Verteilung samt den Schwellen-Stufen und ihrer Wirkung",
                    "schwelle_stufe_setzen — Schwellenwert als benannte Stufe setzen (Speichern während der Suche / Ausblenden in der Liste)",
                    "blacklist_verwalten — Firmen/Keywords ausschliessen",
                    "scraper_diagnose — Welche Quellen liefern aktuell?",
                ],
            },
            "bewerbungen": {
                "use_case": "Bewerbungen anlegen, tracken, Status, Notizen, Follow-ups, Anschreiben, Dossier.",
                "hauptwerkzeuge": [
                    "bewerbung_erstellen / _bearbeiten / _loeschen / _details",
                    "bewerbung_status_aendern — Lifecycle (offen -> eingeladen -> ...)",
                    "bewerbungen_anzeigen — Liste mit Filtern",
                    "bewerbung_notiz — Notizen je Bewerbung",
                    "anschreiben_exportieren / lebenslauf_angepasst_exportieren — Tailored Export",
                    "antwort_formulieren — E-Mail-Antwort generieren",
                    "nachfass_planen / nachfass_anzeigen — Follow-up-Tracking",
                    "follow_up_erledigen / _hinfaellig / _verschieben",
                    "interview_reflexion_speichern — Interview-Nachgang: eigene Notizen pro Interview-Termin",
                    "todo_anlegen / todos_anzeigen / todo_erledigen — Aufgaben pro Bewerbung mit Fälligkeitsdatum",
                    "bewerbungsbericht_exportieren — PDF-Bericht",
                    "ablehnungs_muster — Was wird oft abgelehnt?",
                    "firma_kontext — alles zu einer Firma: Bewerbungen, Vermittler, Endkunde, Arbeitgeber, Projektkunde, Kontakte, Anfragen, Warnung vor Doppelvorstellung",
                    "firmen_bestand_pruefen — Firmennamen in mehreren Schreibweisen, Endkunde nur in den Notizen (nur lesend)",
                ],
            },
            "dokumente": {
                "use_case": "Dokumente hochladen, analysieren, mit Bewerbungen verknüpfen.",
                "hauptwerkzeuge": [
                    "dokumente_zur_analyse — Liste der noch nicht analysierten Dokumente",
                    "dokument_lesen — Text eines Dokuments lesen (z.B. verknüpfte Absagemail), seitenweise",
                    "dokumente_batch_analysieren — Mehrere Dokumente analysieren",
                    "bewerbungs_dokumente_erkennen — Auto-Klassifikation",
                    "dokumente_bulk_markieren — Status-Bulk-Update",
                    "dokument_verknuepfen / dokument_entverknuepfen — Bewerbungs-Zuordnung",
                    "dokument_archivieren / dokument_reaktivieren / dokumente_routing_plan_erstellen — Dokument-Lifecycle (aktiv/archiviert/veraltet) + Routing",
                    "dokument_status_setzen / dokument_loeschen",
                    "dokument_profil_extrahieren — CV -> Profil-Daten",
                ],
            },
            "kalender": {
                "use_case": "Termine, Meetings, ICS-Export.",
                "hauptwerkzeuge": [
                    "meeting_hinzufuegen / _bearbeiten / _loeschen / meetings_anzeigen",
                    "kosten_erfassen / kosten_anzeigen — Reisekosten und Vorbereitungszeit je Termin",
                ],
            },
            "analyse": {
                "use_case": "Stellen-, Markt-, Skill-, Stil-Auswertungen. Recherche speichern.",
                "hauptwerkzeuge": [
                    "fit_analyse — Profil vs Stelle",
                    "skill_gap_analyse — Welche Skills fehlen für Wunschstellen?",
                    "lebenslauf_bewerten — 3-Perspektiven-Analyse (Recruiter/ATS/Berater)",
                    "gehalt_marktanalyse / branchen_trends — Marktdaten",
                    "firmen_recherche — Hintergrund zu einer Firma",
                    "keyword_vorschlaege — Welche Keywords aus erfolgreichen Bewerbungen?",
                    "stil_auswertung — Schreibstil-Profil",
                    "analyse_plan_erstellen — Welche Analysen sind sinnvoll?",
                    "recherche_speichern — Permanente Notiz für Profil/Stelle/Bewerbung",
                ],
            },
            "export": {
                "use_case": "CV, Anschreiben, Bericht, Backup, ZIP-Export.",
                "hauptwerkzeuge": [
                    "lebenslauf_exportieren / lebenslauf_angepasst_exportieren — PDF/DOCX",
                    "anschreiben_exportieren — PDF/DOCX",
                    "bewerbungsbericht_exportieren — PDF-Pipeline-Report",
                    "profil_report_exportieren — Profil-Snapshot",
                    "profil_exportieren — Vollständiges Profil als JSON-Backup",
                    "sicherung_anlegen / sicherungen_anzeigen — Datensicherung samt Dokumenten (#1098)",
                ],
            },
            "workflows": {
                "use_case": "Mehrstufige Gesprächsführung mit dem User.",
                "hauptwerkzeuge": [
                    "workflow_starten — Generischer Workflow-Einstieg",
                    "ersterfassung_starten — Profil-Onboarding",
                    "jobsuche_workflow_starten — Geleitete Suchkriterien-Ergänzung",
                ],
            },
            "einstellungen": {
                "use_case": "Job-Quellen, Scoring-Gewichtung, Such-Radius, Mindest-Score, Blacklist, Jobtitel.",
                "hauptwerkzeuge": [
                    "scoring_konfigurieren / scoring_vorschau",
                    "blacklist_verwalten",
                    "jobtitel_speichern / jobtitel_verwalten",
                    "ablehnungsgruende_anzeigen / ablehnungsgrund_anlegen — eigene Ablehnungsgründe verwalten",
                    "ablehnungsgruende_wiederherstellen — alle Standardgründe zurückholen (mit Vorschau)",
                    "ollama_autostart — lokale KI (Ollama) mit PBP starten",
                    "fahrstrecken_verwalten — Fahrstrecke und Fahrzeit (nur Auto): Stand, einschalten/ausschalten, nachziehen (#1037)",
                    "ollama_beenden — Ollama jetzt oder beim Beenden von PBP beenden, Desktop-Verknüpfung anlegen",
                    "automatik_status / automatik_setzen — Hintergrund-Automatik, auch Aussortieren nach der Suche (Vorgabe aus)",
                ],
            },
            "system": {
                "use_case": "Diagnose, Capability-Discovery, Limitation-Reporting.",
                "hauptwerkzeuge": [
                    "pbp_diagnose — System-Health-Check",
                    "pbp_capabilities — Diese Tool-Übersicht (#514)",
                    "pbp_grenze_melden — Wenn PBP für eine Aufgabe nichts hat (#514). ANSTATT auf andere Tools auszuweichen.",
                    "scraper_diagnose — Job-Quellen-Status",
                    # #1066: stand in keiner Kategorie — gefunden vom
                    # #1062-Guard, als ein Hinweis darauf zeigte.
                    "quellen_health_check — Erreichbarkeit der Quellen prüfen, "
                    "entfernte und defekte benennen",
                    "onboarding_hints_anzeigen — Tipps zu ungenutzten Features",
                    "expertenmodus_setzen — Wartungs- und Entwicklerwerkzeuge ein- oder ausblenden",
                ],
            },
            # H21 (#1087 G1): Reparatur-, Nachzieh- und Diagnosewerkzeuge.
            # Sie stehen nicht mehr ungekennzeichnet neben dem Alltag.
            "wartung": {
                "use_case": "Einmalige Reparaturen, Nachziehläufe und Diagnose von PBP selbst. "
                            "Nur im Expertenmodus sichtbar — einschalten mit "
                            "expertenmodus_setzen(an=True).",
                "hauptwerkzeuge": sorted(_werkzeug_katalog.WARTUNG | _werkzeug_katalog.ENTWICKLER),
            },
        }

        # #1236: der optionale API-Weg erscheint nur dort, wo es ihn gibt (Schluessel beim Start).
        from ..services import api_backend as _api_backend
        if _api_backend.schluessel_vorhanden():
            catalog["einstellungen"]["hauptwerkzeuge"].append(
                "api_weg_anzeigen / api_weg_einstellen / api_weg_pruefen — optionaler API-Weg der KI mit eigenem "
                "Anthropic-Schlüssel: je Aufgabe freigeben, Budget, Verbrauch, Schlüssel prüfen (Vorgabe aus)")

        # v1.7.0-beta.66 (#632 Stufe 1): statische Aufwand-Klassen pro Tool.
        # Hilft der KI VOR dem Aufruf einzuschaetzen ob eine Operation
        # Token kostet (Claude) oder gratis ist (lokal/DB), und bei
        # Bulk-Operationen vorzuwarnen.
        aufwand_klassen = {
            "gratis_db": {
                "beschreibung": "Reine DB-/Scraper-Operationen, KEINE LLM-Tokens.",
                "beispiele": [
                    "jobsuche_starten", "stellen_anzeigen", "bewerbung_*",
                    "stelle_einordnen", "stellen_bulk_bewerten (filtert nur in der Datenbank)",
                    "meeting_*", "kosten_*", "profil_bearbeiten",
                    "suchkriterien_*", "blacklist_verwalten", "statistiken_abrufen",
                ],
            },
            "lokal_guenstig": {
                "beschreibung": "Lokale AI (Ollama) — kostenlos, aber RAM/Zeit. "
                                "Erster Aufruf nach Pause ~50s Cold-Load (#638).",
                "beispiele": [
                    "stellen_auto_aussortieren (~1 Call je Stelle)",
                    "dokument_profil_extrahieren (lokal wenn Ollama aktiv)",
                    "dokumente_batch_analysieren",
                ],
            },
            "claude_mittel": {
                "beschreibung": "Claude-Tokens, einzelne Operation. ~2-10k Tokens.",
                "beispiele": [
                    "fit_analyse", "skill_gap_analyse", "anschreiben_exportieren",
                    "lebenslauf_angepasst_exportieren", "firmen_recherche",
                    "antwort_formulieren",
                ],
            },
            "claude_teuer_bulk": {
                "beschreibung": "Claude-Tokens in Menge. Bei vielen Items schnell "
                                "25k+ Tokens. VOR Start dem User Volumen nennen.",
                "beispiele": [
                    "dokumente_batch_analysieren via Claude (statt lokal)",
                    "bewerbungsbericht_exportieren (grosse Profile)",
                ],
            },
        }

        # #647 (H12): Tool-Count-Sync — getrennt zwischen gesamt (echte Tool-
        # Anzahl im MCP-Registry) und kuratiert (Hauptwerkzeuge in diesem
        # Catalog). Vorher war "95 Tools" hardcoded und widersprach dem
        # tatsaechlichen Inventar (beta.90: 171 Tools).
        tools_kuratiert = sum(
            len(data["hauptwerkzeuge"]) for data in catalog.values()
        )
        # Echte Tool-Anzahl aus der MCP-Registrierung herausziehen. Bei
        # Ausfall (FastMCP API-Wechsel) defensiv weglassen statt zu crashen.
        # #1148: FastMCP 3 hat keinen `_tool_manager` mehr; die alte Abfrage
        # lieferte None, und der Text nannte die kuratierte Zahl als
        # Gesamtzahl ("109 Tools" bei 257 registrierten). Jetzt wird zur
        # Laufzeit gezaehlt: alle registrierten und die im Alltagsmodus
        # sichtbaren.
        tools_gesamt: int | None = None
        tools_sichtbar: int | None = None
        try:
            tools_gesamt, tools_sichtbar = _werkzeugzahlen(mcp)
        except Exception:
            tools_gesamt = tools_sichtbar = None
        # #1453 (H48): die Grundlast, die bei jeder Nachricht mitgeht (eine Rechnung: services/grundlast.py)
        grundlast_info = None
        try:
            from ..services import grundlast as _grundlast
            _m = _grundlast.messen_sync(mcp)
            grundlast_info = {
                "zeichen_sichtbar": _m["sichtbar"]["zeichen"],
                "zeichen_alle": _m["alle"]["zeichen"],
                "werkzeuge_sichtbar": _m["sichtbar"]["werkzeuge"],
                "tokens_geschaetzt": _m["sichtbar"]["tokens_geschaetzt"],
                "einheit": "Zeichen",
                "bedeutung": (
                    "So viel Text schickt PBP bei jeder Nachricht als Werkzeugliste an die KI, bevor etwas gefragt "
                    "wurde. Ob ein Programm die Liste vollständig mitschickt oder Werkzeuge erst bei Bedarf "
                    "nachlädt, hängt vom Programm ab."),
            }
        except Exception:
            grundlast_info = None

        # #1457 (H51): ausgeschaltete Werkzeugpakete. Claude sieht ihre Werkzeuge nicht; statt einer Liste, die es nicht
        # aufrufen kann, bekommt es Grund, Beispiele, Anteil und den Link zum Schalter.
        from ..services import werkzeugpakete as _wp
        try:
            _aus = _wp.aus(db, mcp)
            _messung = _wp.messung(mcp)
        except Exception:  # noqa: BLE001 - im Zweifel gilt alles als an
            _aus, _messung = [], None
        _alle_namen = set(_werkzeug_katalog._PAKET_VON)

        def _werkzeuge_der_kategorie(name: str) -> list:
            gefunden = []
            for eintrag in catalog[name]["hauptwerkzeuge"]:
                for wort in re.findall(r"[a-z][a-z0-9_]+", eintrag):
                    if wort in _alle_namen and wort not in gefunden:
                        gefunden.append(wort)
            return gefunden

        def _pakete_aus_der_kategorie(name: str) -> list:
            pakete = {_werkzeug_katalog.paket(w) for w in _werkzeuge_der_kategorie(name)}
            return [p for p in _werkzeug_katalog.PAKETE if p in pakete and p in _aus]

        def _kategorien_des_pakets(paket: str) -> list:
            return [k for k in catalog if paket in {_werkzeug_katalog.paket(w) for w in _werkzeuge_der_kategorie(k)}]

        def _auskunft(paket: str) -> dict:
            return _wp.auskunft(paket, _messung, kategorien=_kategorien_des_pakets(paket))

        if not kategorie:
            if tools_gesamt:
                count_text = (
                    f"PBP-MCP hat {tools_gesamt} Werkzeuge"
                    + (f" ({tools_sichtbar} davon im Alltagsmodus sichtbar)"
                       if tools_sichtbar and tools_sichtbar != tools_gesamt else "")
                    + f"; {tools_kuratiert} davon stehen hier, nach Aufgaben "
                    "geordnet in 11 Kategorien.")
            else:
                count_text = (
                    f"PBP-MCP bietet {tools_kuratiert} kuratierte Werkzeuge in "
                    "11 Kategorien (die Gesamtzahl ließ sich nicht ermitteln).")
            return {
                "ueberblick": (
                    f"{count_text} Ruf dieses Tool mit "
                    "kategorie='profil', 'jobsuche', 'bewerbungen', 'dokumente', "
                    "'kalender', 'analyse', 'export', 'workflows', 'einstellungen', "
                    "'system' oder 'wartung' für Detail-View auf."
                ),
                # #647: getrennte Counts fuer Discoverability
                "tools_gesamt": tools_gesamt,
                "tools_sichtbar": tools_sichtbar,
                "tools_kuratiert": tools_kuratiert,
                "grundlast": grundlast_info,
                "tools_hinweis": (
                    f"{tools_kuratiert} kuratierte Haupt-Tools sind in den "
                    f"Kategorien gelistet. Die restlichen "
                    f"{(tools_gesamt or 0) - tools_kuratiert} Tools sind interne "
                    "Helper (Stilarchiv, Erfassung, Bridges, ...) — Vollliste "
                    "im Wiki unter MCP-Tools."
                ) if tools_gesamt and tools_gesamt > tools_kuratiert else None,
                "anti_bypass_hinweis": (
                    "WICHTIG: Wenn ein User über Bewerbungs-Daten redet, nutze IMMER "
                    "PBP-Tools — niemals direkte Eingriffe in die SQLite-Datei oder "
                    "Filesystem-Tools. Bei fehlender Tool-Abdeckung: pbp_grenze_melden."
                ),
                # #632: Token-/Kosten-Transparenz
                "aufwand_klassen": aufwand_klassen,
                "aufwand_hinweis": (
                    "Vor Bulk-Operationen der Klasse 'claude_teuer_bulk' dem User "
                    "kurz das geschätzte Token-Volumen nennen. Lokale AI "
                    "(Ollama) ist immer kostenlos — wenn der User Tokens sparen "
                    "will, lokale Tasks bevorzugen (Einstellungen › Claude (Cloud))."
                ),
                "kategorien": {
                    name: {"use_case": data["use_case"], "tool_count": len(data["hauptwerkzeuge"]),
                           **({"paket_aus": _pakete_aus_der_kategorie(name)} if _pakete_aus_der_kategorie(name) else {})}
                    for name, data in catalog.items()
                },
                # #1457 (H51): was ausgeschaltet ist, mit Grund und Link (leer = alles an).
                "pakete_aus": [_auskunft(p) for p in _aus],
                "pakete_hinweis": (
                    "Fehlt dir ein Werkzeug, steht hier, ob sein Bereich ausgeschaltet ist. Dann Grund und Link "
                    "weitergeben und nicht ausweichen.") if _aus else None,
                # #1062: ein Satz aus dem Dashboard ("Sag Claude: ...") kommt im
                # Chat ohne den Hinweis darueber an. Hier steht, welches
                # Werkzeug er meint.
                "dashboard_saetze": _dashboard_saetze(_aus),
                "dashboard_saetze_hinweis": (
                    "Nennt der Mensch einen dieser Sätze (auch ungefähr), ist "
                    "das zugehörige Werkzeug gemeint — nicht ein Werkzeug mit "
                    "ähnlichem Wort im Namen."
                ),
            }

        kat_lower = kategorie.lower().strip()
        if kat_lower in _werkzeug_katalog.PAKETE and kat_lower not in catalog:
            if kat_lower in _aus:
                return {"kategorie": kat_lower, "paket_aus": True, "pakete": [_auskunft(kat_lower)]}
            return {"kategorie": kat_lower, "paket": kat_lower, "an": True, "name": _wp.INFO[kat_lower]["name"],
                    "tools": sorted(w for w in _werkzeug_katalog.ZUORDNUNG[kat_lower]
                                    if w in _alle_namen and not _werkzeug_katalog.ausgeblendet(w))}
        if kat_lower not in catalog:
            return {
                "fehler": f"Unbekannte Kategorie '{kategorie}'.",
                "verfuegbare_kategorien": sorted(catalog.keys()),
                "pakete": list(_werkzeug_katalog.PAKETE),
            }

        werkzeuge = _werkzeuge_der_kategorie(kat_lower)
        aus_hier = _pakete_aus_der_kategorie(kat_lower)
        nicht_sichtbar = [w for w in werkzeuge if _werkzeug_katalog.paket(w) in aus_hier]
        if werkzeuge and len(nicht_sichtbar) == len(werkzeuge):
            # Alles in dieser Kategorie ist ausgeschaltet: genau die Auskunft, keine Liste, die Claude nicht aufrufen kann.
            return {"kategorie": kat_lower, "paket_aus": True, "pakete": [_auskunft(p) for p in aus_hier]}
        antwort = {
            "kategorie": kat_lower,
            "use_case": catalog[kat_lower]["use_case"],
            "tools": catalog[kat_lower]["hauptwerkzeuge"],
        }
        if aus_hier:
            antwort["nicht_sichtbar"] = nicht_sichtbar
            antwort["pakete_aus"] = [_auskunft(p) for p in aus_hier]
        return antwort

    @mcp.tool()
    def pbp_grenze_melden(
        was_versucht: str,
        warum_pbp_nicht_passt: str,
        vorschlag: str = "",
    ) -> dict:
        """Meldet eine PBP-Tool-Grenze, die ein neues Issue rechtfertigt (#514).

        ZWECK: Wenn du als KI eine User-Anfrage hast, für die PBP keine
        passenden Tools bietet — STATT auf Filesystem-MCP, sqlite-MCP oder
        direkte DB-Writes auszuweichen, melde die Grenze hier.

        Args:
            was_versucht: Was wollte der User tun? (1-2 Sätze)
            warum_pbp_nicht_passt: Welche PBP-Tools hast du gepruft und warum
                reichen sie nicht? (1-3 Sätze)
            vorschlag: Optional — wie könnte ein passendes Tool aussehen?
        """
        from datetime import datetime as _dt
        from urllib.parse import quote
        from .. import __version__ as _ver
        from ..database import get_data_dir

        # 1) Loggen
        try:
            log_path = get_data_dir() / "limitations.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(
                    f"[{_dt.now().strftime('%Y-%m-%d %H:%M:%S')}] v{_ver}\n"
                    f"  Was: {was_versucht}\n"
                    f"  Warum nicht: {warum_pbp_nicht_passt}\n"
                    f"  Vorschlag: {vorschlag or '(keiner)'}\n"
                    f"---\n"
                )
        except Exception as exc:
            logger.warning("limitations.log konnte nicht geschrieben werden: %s", exc)

        # 2) Issue-Body vorbereiten
        issue_title = f"PBP-Grenze gemeldet: {was_versucht[:60]}"
        issue_body = (
            f"## Was wollte der User tun?\n\n{was_versucht}\n\n"
            f"## Warum reichen die bestehenden PBP-Tools nicht?\n\n"
            f"{warum_pbp_nicht_passt}\n\n"
        )
        if vorschlag:
            issue_body += f"## Vorschlag für ein neues Tool / Erweiterung\n\n{vorschlag}\n\n"
        issue_body += (
            f"---\n\n"
            f"_Gemeldet aus PBP v{_ver} via `pbp_grenze_melden`. "
            f"Anti-DB-Bypass-Pattern (#514)._"
        )

        # H26 (#1087 G6): der Link geht an GitHub, also vorher durch
        # denselben Anonymisierer wie jeder andere Text nach draussen
        # (#946). Bis v1.7.130 landete der Rohtext per quote() in der
        # URL — ein Klick, und Firmennamen aus der Beschreibung standen
        # oeffentlich. Titel und Text werden getrennt geprueft, weil der
        # Titel ebenfalls aus `was_versucht` stammt.
        from ..services import pii_bestand
        anon_titel = pii_bestand.anonymisiere_text(db, issue_title)
        anon_body = pii_bestand.anonymisiere_text(db, issue_body)
        issue_title = anon_titel["text"]
        issue_body = anon_body["text"]
        anonymisiert = anon_titel["ersetzt"] + anon_body["ersetzt"]
        offen = (anon_titel.get("zur_entscheidung", [])
                 + anon_body.get("zur_entscheidung", []))

        gh_url = (
            "https://github.com/MadGapun/PBP/issues/new"
            f"?title={quote(issue_title)}"
            f"&body={quote(issue_body)}"
            f"&labels=enhancement"
        )

        antwort = {
            "status": "gemeldet",
            "hinweis_fuer_user": (
                "Die fehlende Tool-Abdeckung wurde erkannt und in der lokalen "
                "limitations.log dokumentiert. PBP wird nicht durch direkten "
                "DB-Eingriff umgangen — stattdessen kann der unten verlinkte "
                "GitHub-Issue-Entwurf gepostet werden, damit das Feature in "
                "einer künftigen Version landet."
            ),
            "gh_issue_url": gh_url,
            "vorgeschlagener_issue_titel": issue_title,
            "vorgeschlagener_issue_body": issue_body,
            "moeglicher_workaround": (
                "Bis ein passendes Tool existiert: User kann die Aktion "
                f"manuell im PBP-Dashboard ({_dashboard_link()}) durchführen — "
                "dort werden alle Lifecycle-Hooks korrekt ausgelöst."
            ),
            "anonymisiert": anonymisiert,
        }
        if offen:
            antwort["zur_entscheidung"] = offen
            antwort["hinweis_vor_dem_posten"] = (
                "Einige Wörter könnten Namen aus deinem Bestand sein und "
                "wurden NICHT automatisch ersetzt. Vor dem Absenden des "
                "Links ansehen.")
        # H28 (#1087 G10): die Regel fuer Texte nach aussen stand in den
        # Server-Instructions — jetzt dort, wo gemeldet wird.
        antwort["vor_dem_posten"] = (
            "Bevor ein Text nach GitHub geht (Issue, Kommentar, "
            "Fehlerbericht): issue_text_pruefen(text=...) aufrufen. Meldet "
            "es Treffer, erneut mit anonymisieren=True und NUR den "
            "zurückgegebenen Text verwenden — eigenes Durchlesen genügt "
            "nicht, und GitHub zeigt die Bearbeitungshistorie.")
        return antwort

    # === Granulare KI-Steuerung (#425, v1.7.0-beta.56) =====================

    @mcp.tool()
    def ki_features_lesen() -> dict:
        """Liefert den aktuellen Stand der KI-Feature-Toggles.

        Acht Schalter: master + 7 Feature-Bereiche (jobsuche,
        dokumentenanalyse, stellenanalyse, bewerbungserstellung,
        coaching, ersterfassung, guidance). Default: alles True.

        Use Case: User fragt 'welche KI-Features sind bei mir an?'
        oder Claude will vor einer KI-Operation prüfen ob er darf.
        """
        cfg = db.get_ki_features()
        return {
            "features": cfg,
            "alle_aktiv": all(cfg.values()),
            "master_aus": not cfg.get("master", True),
            "hinweis": (
                "master=False blockt alles. Einzelne Features lassen sich "
                "via ki_features_setzen(jobsuche=False, ...) gezielt ab- "
                "oder anschalten."
            ),
        }

    @mcp.tool()
    def ki_features_setzen(
        master: bool | None = None,
        jobsuche: bool | None = None,
        dokumentenanalyse: bool | None = None,
        stellenanalyse: bool | None = None,
        bewerbungserstellung: bool | None = None,
        coaching: bool | None = None,
        ersterfassung: bool | None = None,
        guidance: bool | None = None,
    ) -> dict:
        """Aktualisiert KI-Feature-Toggles. Nur übergebene Werte werden gesetzt.

        Args (jeweils True/False, None = unverändert):
            master: Master-Switch. False = alle KI-Features blockt.
            jobsuche: Jobsuche via Claude (Dashboard-Button bleibt immer).
            dokumentenanalyse: Profildaten aus Dokumenten extrahieren.
            stellenanalyse: Fit-Analyse, Skill-Gap, Score-Refinement.
            bewerbungserstellung: Anschreiben + angepasster CV via Claude.
            coaching: Interview-Sim, Gehaltsverhandlung.
            ersterfassung: Profil-Gespräch via Claude.
            guidance: Dashboard-Hinweise die auf Claude verweisen.
        """
        fields = {
            k: v for k, v in {
                "master": master,
                "jobsuche": jobsuche,
                "dokumentenanalyse": dokumentenanalyse,
                "stellenanalyse": stellenanalyse,
                "bewerbungserstellung": bewerbungserstellung,
                "coaching": coaching,
                "ersterfassung": ersterfassung,
                "guidance": guidance,
            }.items() if v is not None
        }
        if not fields:
            return {
                "fehler": "Mindestens ein Feld muss gesetzt werden.",
                "aktueller_stand": db.get_ki_features(),
            }
        try:
            cfg = db.set_ki_features(**fields)
        except ValueError as exc:
            return {"fehler": str(exc)}
        return {
            "status": "gespeichert",
            "geaendert": fields,
            "features": cfg,
        }

    # === Ollama mit PBP starten (#1001) ================================

    @mcp.tool()
    def ollama_autostart(aktion: str = "anzeigen") -> dict:
        """Soll Ollama automatisch mit PBP starten?

        Ollama ist der Dienst hinter der lokalen KI. PBP kann ihn beim
        eigenen Start mit hochfahren — dann steht die lokale KI auch nach
        einem Neustart des Rechners bereit, ohne dass jemand das Dashboard
        öffnen und den Knopf drücken muss.

        Args:
            aktion: 'anzeigen' (Vorgabe), 'an' oder 'aus'.

        Die Vorgabe ist AUS: PBP startet keine fremden Programme, solange
        niemand darum bittet.

        Wichtig: der Autostart greift nur, wenn die lokale KI auf 'active'
        steht. Steht sie auf 'off' oder 'paused', sagt die Antwort das —
        eine Einstellung, die stillschweigend nichts tut, wäre schlimmer
        als gar keine.
        """
        from ..services import ollama_start

        wahl = (aktion or "anzeigen").strip().lower()
        if wahl in ("anzeigen", "lesen", "status", ""):
            return ollama_start.autostart_lesen(db)
        if wahl in ("an", "ein", "true", "ja"):
            return ollama_start.autostart_setzen(db, True)
        if wahl in ("aus", "off", "false", "nein"):
            return ollama_start.autostart_setzen(db, False)
        return {
            "fehler": "aktion muss 'anzeigen', 'an' oder 'aus' sein.",
            "aktueller_stand": ollama_start.autostart_lesen(db),
        }

    @mcp.tool()
    def ollama_beenden(aktion: str = "anzeigen", wert: str = "",
                       bestaetigt: bool = False) -> dict:
        """Ollama beenden — jetzt, beim Beenden von PBP oder per Desktop-Link (#1086).

        Ollama hält das Modell im Arbeitsspeicher, auch wenn PBP
        stundenlang nicht benutzt wird.

        Args:
            aktion: 'anzeigen' (Vorgabe) — Einstellung und ob PBP Ollama
                gestartet hat; 'jetzt' — beendet Ollama sofort (nur mit
                bestaetigt=True, vorher den Menschen fragen);
                'beim_pbp_ende' — setzt die Einstellung auf `wert`;
                'verknuepfung' — legt auf dem Desktop "Ollama beenden" an
                (fragt beim Doppelklick nach).
            wert: für 'beim_pbp_ende': 'aus' (Vorgabe), 'gestartet' (nur
                ein von PBP gestartetes Ollama) oder 'immer' (nur mit
                bestaetigt=True — PBP kann beim Beenden nicht mehr fragen).
            bestaetigt: die Antwort des Menschen auf die Rückfrage.
        """
        from ..services import ollama_start

        wahl = (aktion or "anzeigen").strip().lower()
        if wahl in ("anzeigen", "status", ""):
            return ollama_start.autostop_lesen(db)
        if wahl == "jetzt":
            if not bestaetigt:
                return {"status": "rueckfrage",
                        "frage": "Ollama jetzt beenden? Die lokale KI ist dann "
                                 "nicht erreichbar, bis sie neu gestartet wird. "
                                 "Erst fragen, dann mit bestaetigt=True aufrufen."}
            return ollama_start.ollama_beenden()
        if wahl == "beim_pbp_ende":
            return ollama_start.autostop_setzen(db, wert, bestaetigt=bestaetigt)
        if wahl == "verknuepfung":
            return ollama_start.verknuepfung_anlegen()
        return {"fehler": "aktion muss 'anzeigen', 'jetzt', 'beim_pbp_ende' "
                          "oder 'verknuepfung' sein."}

    @mcp.tool()
    def ollama_kontext(aktion: str = "anzeigen", wert: int = 0) -> dict:
        """Wie gross ist das Kontextfenster der lokalen KI (#787)?

        Das Fenster (`num_ctx`, in Tokens) bestimmt, wie viel Text Ollama
        auf einmal sieht. Ist ein Prompt länger, schneidet Ollama den
        Anfang STILL ab und bewertet einen Torso. PBP schickt einen
        solchen Prompt deshalb nicht ab bzw. verwirft die Antwort und
        nennt den Grund.

        Args:
            aktion: 'anzeigen' (Vorgabe), 'setzen' oder 'zuruecksetzen'.
            wert: das neue Fenster bei 'setzen', ganze Zahl von 2048 bis
                131072. Vorgabe ist 8192.

        Ein grösseres Fenster braucht mehr Arbeitsspeicher; Ollama lädt
        das Modell nach einer Änderung einmalig neu. Ein ungültiger Wert
        wird abgewiesen, nicht still korrigiert.
        """
        from ..services import ollama_kontext as kontext

        wahl = (aktion or "anzeigen").strip().lower()
        if wahl in ("anzeigen", "lesen", "status", ""):
            return kontext.lesen(db)
        if wahl == "setzen":
            return kontext.setzen(db, wert)
        if wahl in ("zuruecksetzen", "vorgabe"):
            return kontext.zuruecksetzen(db)
        return {
            "fehler": "aktion muss 'anzeigen', 'setzen' oder 'zuruecksetzen' sein.",
            "aktueller_stand": kontext.lesen(db),
        }

    @mcp.tool()
    def ki_lernstand() -> dict:
        """Wie gut bewertet die lokale KI, und wo irrt sie? (#1396)

        Vergleicht jede Bewertung der lokalen KI mit der Entscheidung von
        Mensch oder Claude: Trefferquote (Ergebnis und Grund getrennt), Verlauf
        je Woche, die häufigsten Fehlerbilder und die Stellen mit der
        größten Abweichung. Nur lesend; es gibt nichts einzustellen — die KI
        lernt automatisch aus deinen Entscheidungen, solange sie eingeschaltet ist.

        Nutze es, wenn der Mensch fragt, ob der KI zu trauen ist, oder bevor
        du eine automatisch aussortierte Stelle zurückholst.
        """
        from ..services import ki_lernen
        from ..services.tool_budget import mit_kurzbudget
        stand = mit_kurzbudget(
            lambda: ki_lernen.lernstand(db), budget=5.0,
            fallback={"status": "uebersprungen",
                      "grund": "Die Datenbank antwortete nicht rechtzeitig."})
        if isinstance(stand, dict) and "gesehen" in stand:
            stand["ki_an"] = str(db.get_profile_setting(
                "llm_local_state", "off")) == "active"
            stand["naechster_schritt"] = (
                "Holt der Mensch eine zu Unrecht aussortierte Stelle zurück "
                "(stelle_reaktivieren), zählt das als Gegenbeispiel."
                if stand["falsch"] else
                "Nichts zu tun: PBP vergleicht von selbst, sobald entschieden wird.")
        return stand

    # === Telemetrie-Sharing-Steuerung (#594 Stufe 5, beta.93) ==========

    @mcp.tool()
    def telemetrie_status() -> dict:
        """Liefert den Stand des Telemetrie-Sharings (#594 Stufe 5).

        Telemetrie-Sharing ist opt-in und teilt NUR anonymisierte,
        aggregierte Lern-Erkenntnisse (keine Profildaten, keine Job-Titel,
        keine Firmen) — und auch das nur, wenn der User die Vorschau-Mail
        selbst abschickt. Es geht NIE automatisch etwas raus.

        Use Case: 'ist bei mir Telemetrie an?' oder Recovery, falls der
        Datenschutz-Tab im Dashboard gerade nicht erreichbar ist.
        """
        s = db.get_telemetry_settings()
        return {
            "aktiv": bool(s.get("enabled")),
            "intervall_tage": s.get("interval_days"),
            "letzter_share": s.get("last_share_at") or None,
            "empfaenger": s.get("recipient"),
            "hinweis": (
                "Mit telemetrie_setzen(aktiv=False) abschalten. Versand bleibt "
                "immer in User-Hand (mailto-Link), nie automatisch."
            ),
        }

    @mcp.tool()
    def telemetrie_setzen(
        aktiv: bool | None = None,
        intervall_tage: int | None = None,
    ) -> dict:
        """Schaltet Telemetrie-Sharing an/aus oder setzt das Nachfrage-Intervall.

        Recovery-Pfad: falls der Datenschutz-Tab im Dashboard mal nicht
        erreichbar ist, kann hierüber das Sharing wieder abgeschaltet werden.

        Args:
            aktiv: True = Sharing erlauben (wochenweise Vorschau), False = aus.
                None = unverändert.
            intervall_tage: Nachfrage-Rhythmus: 0 (nie automatisch), 7, 14
                oder 30. None = unverändert.
        """
        if aktiv is None and intervall_tage is None:
            return {
                "fehler": "Mindestens aktiv oder intervall_tage angeben.",
                "aktueller_stand": db.get_telemetry_settings(),
            }
        try:
            out = db.set_telemetry_settings(
                enabled=aktiv,
                interval_days=intervall_tage,
            )
        except ValueError as exc:
            return {"fehler": str(exc)}
        return {
            "status": "gespeichert",
            "aktiv": bool(out.get("enabled")),
            "intervall_tage": out.get("interval_days"),
        }

    # === Automatik-Scheduler (#677/#678, beta.94) ======================

    @mcp.tool()
    def automatik_status() -> dict:
        """Status der Hintergrund-Automatik (#677/#678).

        Drei Tasks mit Intervall in Tagen (0 = aus):
        - `lernen`: Ollama analysiert Aktivität + Dokumente (Pattern-Lernen).
        - `jobsuche`: die INTERNE Jobsuche (nur Scraper; Browser-/Login-
          Quellen bleiben manuell über Claude-in-Chrome).
        - `aufraeumen`: die Aufräum-Runde (Nachfass-Erinnerungen nachlegen,
          Anzeigentexte nachladen, Anzeigen prüfen; ab 1.8.0 Vorgabe täglich).
          Bewerbungen von selbst abschließen tut sie nur mit dem Schalter
          `bewerbungen_abschliessen` (Vorgabe aus).

        Liefert je Task Intervall, letzten und nächsten Lauf. Läuft nur,
        solange Claude Desktop / der MCP-Server offen ist (kein Dienst).
        """
        from ..services import aufraeum_runde
        from ..services.automatik_scheduler import compute_status
        return {**compute_status(db),
                "bewerbungen_abschliessen": aufraeum_runde.expire_automatisch(db),
                "letzter_lauf_aufraeumen": aufraeum_runde.letzter_lauf(db)}

    @mcp.tool()
    def automatik_setzen(
        jobsuche_intervall_tage: int | None = None,
        lernen_intervall_tage: int | None = None,
        nach_suche_aussortieren: bool | None = None,
        aufraeumen_intervall_tage: int | None = None,
        bewerbungen_abschliessen: bool | None = None,
    ) -> dict:
        """Setzt die Hintergrund-Automatik (#677/#678, #1092).

        Erlaubte Intervalle: 0 (aus), 1, 3, 7, 14, 30 Tage. None = unverändert.

        Args:
            jobsuche_intervall_tage: wie oft die INTERNE Jobsuche läuft.
            lernen_intervall_tage: wie oft Ollama aus Verhalten/Dokumenten
                lernt (greift nur, wenn der Lern-Modus an ist).
            nach_suche_aussortieren: nach jeder Jobsuche mit der lokalen KI
                aussortieren (Vorgabe aus). Stellen ohne Anzeigentext werden
                dabei nie beurteilt.
            aufraeumen_intervall_tage: wie oft die Aufräum-Runde von selbst
                läuft (Vorgabe 1 = täglich, 0 = nur auf Knopfdruck).
            bewerbungen_abschliessen: ob der automatische Lauf Bewerbungen
                ohne Antwort von selbst auf „abgelaufen“ setzt (Vorgabe aus;
                der Knopf „Jetzt prüfen“ tut es immer). Nur auf ausdrücklichen
                Wunsch des Menschen einschalten.
        """
        from ..services import auto_aussortierung, aufraeum_runde
        if (jobsuche_intervall_tage is None and lernen_intervall_tage is None
                and nach_suche_aussortieren is None and aufraeumen_intervall_tage is None
                and bewerbungen_abschliessen is None):
            return {
                "fehler": "Mindestens eine Einstellung angeben.",
                "aktueller_stand": db.get_automatik_settings(),
                "nach_suche_aussortieren": auto_aussortierung.schalter_an(db),
            }
        if (jobsuche_intervall_tage is not None or lernen_intervall_tage is not None
                or aufraeumen_intervall_tage is not None):
            try:
                db.set_automatik_settings(
                    jobsuche_intervall_tage=jobsuche_intervall_tage,
                    lernen_intervall_tage=lernen_intervall_tage,
                    aufraeumen_intervall_tage=aufraeumen_intervall_tage,
                )
            except ValueError as exc:
                return {"fehler": str(exc)}
        if bewerbungen_abschliessen is not None:
            aufraeum_runde.expire_automatisch_setzen(db, bewerbungen_abschliessen)
        if nach_suche_aussortieren is not None:
            db.set_profile_setting(auto_aussortierung.SCHALTER,
                                   "true" if nach_suche_aussortieren else "false")
        from ..services.automatik_scheduler import compute_status
        return {"status": "gespeichert", **compute_status(db),
                "nach_suche_aussortieren": auto_aussortierung.schalter_an(db),
                "bewerbungen_abschliessen": aufraeum_runde.expire_automatisch(db)}

    # === MCP-Tool-Telemetrie (#636, beta.60) ===========================

    @mcp.tool()
    def pbp_mcp_diagnose(
        limit: int = 30,
        nur_langsame: bool = False,
        threshold_sec: float = 5.0,
    ) -> dict:
        """Liefert MCP-Tool-Call-Telemetrie für Diagnose von Hangern/Timeouts.

        Use Case: Wenn ein Tool im Claude Desktop in einen 4-Minuten-Timeout
        läuft, hilft dieses Tool zu sehen ob der Server den Tool-Call überhaupt
        empfangen und verarbeitet hat — und wie lange er dafür brauchte.

        Liefert:
        - Liste der letzten N Tool-Calls (neueste zuerst) mit Dauer + Status
        - Optional gefiltert auf langsame Calls (Default: >= 5 Sek)
        - Aktuelle Server-PID + Plattform-Info

        Args:
            limit: Max Anzahl Calls (Default 30, max 200)
            nur_langsame: True = nur Calls >= threshold_sec
            threshold_sec: Schwelle für "langsam" (Default 5.0)
        """
        import os as _os
        import platform as _pf
        import sys as _sys
        from .. import __version__

        limit = max(1, min(int(limit or 30), 200))
        if nur_langsame:
            calls = get_slow_tool_calls(limit, threshold_sec)
        else:
            calls = get_recent_tool_calls(limit)

        # Stats
        ok_count = sum(1 for c in calls if c.get("status") == "ok")
        fehler_count = sum(1 for c in calls if c.get("status") == "fehler")
        exception_count = sum(1 for c in calls if c.get("status") == "exception")

        # Convert "at" timestamps to readable
        from datetime import datetime
        for c in calls:
            try:
                c["at_iso"] = datetime.fromtimestamp(c["at"]).isoformat(timespec="seconds")
            except Exception:
                c["at_iso"] = str(c.get("at", ""))

        # v1.7.0-beta.66 (#638 Stufe 5): Ollama-Auto-Entscheidungs-Genauigkeit
        # v1.7.17 (#915): Der EINZIGE DB-Zugriff dieses Tools — und genau
        # er machte die Diagnose im Vorfall vom 17.08. selbst unerreichbar,
        # waehrend die eigentliche Quelle (der In-Memory-Ringpuffer)
        # jederzeit lieferbar gewesen waere. Jetzt: eigenes 3s-Budget,
        # bei Blockade Teilergebnis statt Stille.
        from ..services.tool_budget import mit_kurzbudget
        from ..services.hintergrund_status import (aktuelle_tasks,
                                                   zuletzt_beendet)
        ollama_accuracy = mit_kurzbudget(
            db.get_ollama_accuracy_stats, budget=3.0,
            fallback={"status": "uebersprungen",
                      "grund": "DB-Zugriff antwortete nicht binnen 3s — "
                               "vermutlich dieselbe Blockade, wegen der "
                               "du diese Diagnose aufrufst (#915)"})

        return {
            "status": "ok",
            "server_pid": _os.getpid(),
            "pbp_version": __version__,
            "python_version": _sys.version.split()[0],
            "platform": _pf.platform(),
            "tool_calls": calls,
            "ollama_genauigkeit": ollama_accuracy,
            # #915: laufende Hintergrund-Arbeit DB-frei benennen — im
            # Blockade-Fall der wichtigste Hinweis auf den Sperrhalter.
            "hintergrund_tasks": aktuelle_tasks(),
            "hintergrund_zuletzt": zuletzt_beendet(),
            "stats": {
                "anzahl": len(calls),
                "ok": ok_count,
                "fehler": fehler_count,
                "exception": exception_count,
                "langsame_threshold_sec": threshold_sec,
            },
            "hinweis": (
                "Wenn ein Tool in Claude Desktop timeout, aber HIER nicht "
                "auftaucht: der MCP-Server hat den Aufruf nie empfangen "
                "(Transport-Problem). Wenn es auftaucht mit hoher Dauer: "
                "der Tool-Code selbst hängt — bitte Issue mit den "
                "args_summary-Daten öffnen."
            ),
        }

    # === G11 (#652, beta.76): Onboarding-Hints fuer ungenutzte Features ===

    @mcp.tool()
    def onboarding_hints_anzeigen() -> dict:
        """Liefert aktive Onboarding-Hints für ungenutzte Features (#652).

        Pro Hint wird die Condition geprüft (z.B. "0 Suchprofile + 3+
        Bewerbungen"), bereits weggeklickte Hints werden uebersprungen.
        Frontend zeigt die zurückgegebenen Hints als kleine Tipp-Cards
        in den jeweiligen Tabs.

        Use Case: User hat Features im Code, kennt sie aber nicht. Statt
        ihn mit Onboarding-Walkthrough zu nerven kommen die Tipps
        kontextüll wenn sie wirklich relevant sind (z.B. die
        Aufwand-Erfassung erst nach 5 Terminen).

        Liefert: {hints: [...], anzahl: N}. Bei Fehler eine leere Liste —
        Hints dürfen nie blocken.
        """
        from ..services.onboarding_hints import list_active_hints
        try:
            hints = list_active_hints(db)
        except Exception as exc:
            logger.warning("onboarding_hints_anzeigen failed: %s", exc)
            return {"hints": [], "anzahl": 0, "fehler": str(exc)[:200]}
        return {
            "hints": hints,
            "anzahl": len(hints),
            "hinweis": (
                "Pro Hint kann der User mit onboarding_hint_dismiss(hint_id) "
                "die Card wegklicken — sie kommt dann nie wieder."
            ) if hints else None,
        }

    @mcp.tool()
    def onboarding_hint_dismiss(hint_id: str) -> dict:
        """Markiert einen Onboarding-Hint als dauerhaft weggeklickt (#652).

        Die Hint-ID wird in `profile_settings.onboarding_hints_dismissed`
        gespeichert (JSON-Liste). Beim nächsten `onboarding_hints_anzeigen`
        erscheint sie nicht mehr — selbst wenn die Condition weiterhin
        zutrifft.

        Args:
            hint_id: Stabile ID des Hints (z.B. 'g11_suchprofile_anlegen').
                Bekannte IDs liefert `onboarding_hints_anzeigen`.

        Liefert {dismissed: True, hint_id, total_dismissed} bei Erfolg.
        Bei unbekannter ID: {error, bekannte_ids: [...]}.
        """
        from ..services.onboarding_hints import dismiss_hint
        return dismiss_hint(db, hint_id)

    # === v1.7.10 (#784, F28): learned_insights — Fundament der Lernschleife ===

    @mcp.tool()
    def erkenntnisse_ableiten(dry_run: bool = True,
                              budget_sekunden: int = 20) -> dict:
        """Leitet Erkenntnisse aus dem eigenen Bewerbungsverhalten ab (#799/F35).

        Regelbasiert und OHNE lokale KI lauffähig — alle Aussagen entstehen
        aus Zählwerten der eigenen Datenbank: dominante Aussortier-Gruende,
        Kanal-Unterschiede (welcher Weg führt wirklich zum Interview),
        Score-Realitätscheck (hoher Score trotzdem aussortiert),
        Reaktionszeiten (ab wann ist ein Vorgang praktisch tot) und
        zeitliche Muster. Jede Aussage trägt Evidenz und eine Konfidenz aus
        der Fallzahl; bei dünner Datenlage steht die Unsicherheit IN der
        Aussage.

        ⛔ GRUNDSATZ: Nichts wird ohne Nutzerbestätigung wirksam. Dieses
        Tool leitet ab und legt UNBESTAETIGT ab. Kuratierung über
        erkenntnis_bestaetigen(); Widersprochenes wird nie erneut
        vorgeschlagen.

        v1.7.11 (#799): läuft mit Wall-Clock-Budget und liefert bei
        Überschreitung ein gekennzeichnetes TEILERGEBNIS, statt den
        MCP-Server zu blockieren. Speichert in `learning_insights` —
        dieselbe Tabelle, aus der sich die Lern-Karte im Dashboard speist
        (die separate `learned_insights` aus #784 war ein Fehlgriff und
        wurde migriert und entfernt).

        Args:
            dry_run: True (Default) = nur anzeigen, nichts speichern.
            budget_sekunden: Wall-Clock-Grenze für den gesamten Lauf.
        """
        from ..services.lerninsights import kandidaten_ableiten
        lauf = kandidaten_ableiten(db, budget_sekunden=budget_sekunden)
        kandidaten = lauf["kandidaten"]
        strategie = [k for k in kandidaten if k["scope"] == "strategie"]
        bedienung = [k for k in kandidaten if k["scope"] != "strategie"]
        result = {
            "status": "vorschau" if dry_run else "abgelegt",
            "kandidaten": kandidaten,
            "anzahl": len(kandidaten),
            "strategie": strategie,
            "bedienung": bedienung,
            "dauer_ms": lauf["dauer_ms"],
            "regeln_gelaufen": lauf["regeln_gelaufen"],
            "hinweis": (
                "Nichts davon ist wirksam, bevor es per "
                "erkenntnis_bestaetigen() bestaetigt wurde."
            ),
        }
        if lauf["abgebrochen"]:
            result["abgebrochen"] = True
            result["regeln_uebersprungen"] = lauf["regeln_uebersprungen"]
            result["hinweis_budget"] = (
                f"Budget von {budget_sekunden}s erreicht — Teilergebnis. "
                "Mit höherem budget_sekunden erneut aufrufen."
            )
        if lauf["regel_fehler"]:
            result["regel_fehler"] = lauf["regel_fehler"]
        if not dry_run:
            # #792: ein echter Lauf steht im Lernprotokoll — derselbe Weg
            # wie die Automatik, mit dem Datenschutz-Schalter (#1107).
            from ..services.lernprotokoll import regeln_lauf
            eintrag = regeln_lauf(db, "manuell", budget_sekunden=budget_sekunden)
            if eintrag.get("status") == "lernen_aus":
                return {"status": "lernen_aus",
                        "hinweis": "Das Lernen ist unter Datenschutz ausgeschaltet — "
                                   "es wurde nichts gespeichert. Einschalten unter "
                                   "Einstellungen › Datenschutz."}
            result["gespeichert"] = eintrag.get("gespeichert") or {}
            result["lauf_id"] = eintrag.get("id")
        return result

    @mcp.tool()
    def lernprotokoll_anzeigen(limit: int = 10) -> dict:
        """Zeigt, was PBP über dich lernt: die Datenquellen und die letzten Lernläufe (#792).

        Je Quelle steht da, ob sie einfließt, wie viele Datensätze es sind und
        aus welchem Zeitraum — auch das ausdrückliche „nein“. Je Lauf: wann,
        wodurch ausgelöst, welche Aussagen gefunden wurden, wie viele davon neu
        waren, und bei einem Lauf ohne neue Erkenntnis der Grund.

        Args:
            limit: Wie viele Läufe (neueste zuerst, höchstens 200).
        """
        from ..services.lernprotokoll import anzeigen
        from ..services.lernquellen import uebersicht
        laeufe = anzeigen(db, limit=limit)
        antwort = {"lernen_eingeschaltet": db.is_learning_enabled(),
                   "quellen": uebersicht(db), "laeufe": laeufe}
        if not laeufe:
            antwort["hinweis"] = ("Noch kein Lernlauf protokolliert. Er läuft mit der "
                                  "Automatik oder sofort über erkenntnisse_ableiten("
                                  "dry_run=False).")
        return antwort

    @mcp.tool()
    def lerndaten_exportieren() -> dict:
        """Exportiert alles, was das Lernen auswertet, als ZIP zum Nachlesen (#792).

        Inhalt: eine Übersicht (Markdown), die Rohdaten als CSV (aussortierte
        Stellen, Bewerbungen, Verlauf, Nutzung der letzten 30 Tage), die
        Erkenntnisse mit Beleg als JSON und das Protokoll der Läufe. Der
        Export enthält Firmennamen — nicht unbedacht weitergeben. Er landet
        im Ausgabe-Ordner.
        """
        from ..services.lernprotokoll import export_erstellen
        from ..services.ablage import ziel_hinweis
        erg = export_erstellen(db)
        erg["hinweis"] = ziel_hinweis(db, erg["datei"])
        return erg

    @mcp.tool()
    def erkenntnisse_anzeigen(filter: str = "alle",
                              bereich: str = "alle") -> dict:
        """Zeigt die abgeleiteten Erkenntnisse mit Evidenz und Status (#799).

        Args:
            filter: 'alle', 'offen' (unbestätigt), 'bestaetigt' oder
                'widersprochen'.
            bereich: 'alle', 'strategie' (Aussagen über die eigene
                Bewerbungslage) oder 'bedienung' (Hinweise zur Oberfläche).
                Die Trennung ist Absicht — wer wissen will, was seine
                Absagen verbindet, will nicht zugleich lesen, dass er viel
                klickt.
        """
        conn = db.connect()
        pid = db.get_active_profile_id() or ""
        status_map = {"offen": 0, "bestaetigt": 1, "widersprochen": -1}
        sql = ("SELECT id, kind, scope, title, details_json, score, "
               "observed_count, last_seen_at, "
               "COALESCE(bestaetigt_vom_user, 0) AS bvu "
               "FROM learning_insights "
               "WHERE (profile_id=? OR profile_id='' OR profile_id IS NULL) "
               "AND is_active=1")
        params: list = [pid]
        if filter in status_map:
            sql += " AND COALESCE(bestaetigt_vom_user, 0)=?"
            params.append(status_map[filter])
        elif filter != "alle":
            return {"fehler": "filter muss alle/offen/bestaetigt/widersprochen sein."}
        if bereich == "strategie":
            sql += " AND COALESCE(scope,'') != 'bedienung'"
        elif bereich == "bedienung":
            sql += " AND COALESCE(scope,'') = 'bedienung'"
        elif bereich != "alle":
            return {"fehler": "bereich muss alle/strategie/bedienung sein."}
        rows = conn.execute(sql + " ORDER BY score DESC, last_seen_at DESC",
                            params).fetchall()
        import json as _json
        eintraege = []
        for r in rows:
            try:
                details = _json.loads(r["details_json"] or "{}")
            except Exception:
                details = {}
            eintraege.append({
                "id": r["id"],
                "art": r["kind"],
                "bereich": r["scope"] or "strategie",
                "aussage": r["title"],
                "konfidenz": round(r["score"] or 0, 2),
                "belegt_durch_n": details.get("belegt_durch_n",
                                              r["observed_count"]),
                "status": {0: "offen", 1: "bestaetigt",
                           -1: "widersprochen"}.get(r["bvu"], "offen"),
                "evidenz": details.get("evidenz", details),
                "zuletzt_gesehen": r["last_seen_at"],
            })
        result = {"erkenntnisse": eintraege, "anzahl": len(eintraege),
                  "filter": filter, "bereich": bereich}
        if not eintraege:
            result["hinweis"] = (
                "Noch keine Erkenntnisse abgelegt. "
                "erkenntnisse_ableiten(dry_run=False) füllt sie aus dem "
                "vorhandenen Bestand — dafür wird keine lokale KI gebraucht."
            )
        return result

    @mcp.tool()
    def erkenntnis_bestaetigen(erkenntnis_id: str, bestaetigen: bool) -> dict:
        """Kuratiert eine Erkenntnis: bestaetigen oder widersprechen (#799).

        Widersprochene Erkenntnisse werden nicht gelöscht, sondern markiert
        — dieselbe Fehlableitung wird dadurch nie erneut vorgeschlagen.

        Args:
            erkenntnis_id: ID aus erkenntnisse_anzeigen.
            bestaetigen: True = bestaetigt (darf als Kontext dienen),
                False = widersprochen.
        """
        conn = db.connect()
        pid = db.get_active_profile_id() or ""
        try:
            iid = int(str(erkenntnis_id).strip())
        except (TypeError, ValueError):
            return {"fehler": "erkenntnis_id ist eine Zahl — "
                              "IDs liefert erkenntnisse_anzeigen()."}
        row = conn.execute(
            "SELECT id, title FROM learning_insights WHERE id=? "
            "AND (profile_id=? OR profile_id='' OR profile_id IS NULL)",
            (iid, pid)).fetchone()
        if not row:
            return {"fehler": "Erkenntnis nicht gefunden. "
                              "IDs liefert erkenntnisse_anzeigen()."}
        wert = 1 if bestaetigen else -1
        conn.execute(
            "UPDATE learning_insights SET bestaetigt_vom_user=? WHERE id=?",
            (wert, row["id"]))
        conn.commit()
        return {
            "status": "bestaetigt" if bestaetigen else "widersprochen",
            "id": row["id"],
            "aussage": row["title"],
            "hinweis": (
                "Bestätigte Erkenntnisse stehen der lokalen KI als Kontext "
                "zur Verfügung (elwosa_fragen); automatisch ANGEWENDET "
                "wird weiterhin nichts."
                if bestaetigen else
                "Wird nicht erneut vorgeschlagen."
            ),
        }

    # === #946: Pruefschritt VOR dem Anlegen eines Issues =================
    # Dreimal innerhalb von zwei Tagen sind Bewerbungsdaten in oeffentliche
    # Issues geraten (#919, #928, #940-#945). Die Regel dagegen existiert
    # laengst — sie greift nur beim Nachlesen, also zu spaet: GitHub zeigt
    # die Bearbeitungshistorie, Ueberschreiben hilft nicht, und Loeschen
    # kann nur der Eigentuemer.

    @mcp.tool()
    def issue_text_pruefen(text: str, anonymisieren: bool = False) -> dict:
        """PFLICHT vor jedem GitHub-Text: prüft gegen den eigenen Bestand.

        Sucht Firmen- und Personennamen aus DEINER Datenbank
        (Bewerbungen, gesichtete Stellen, Kontakte) in einem Text, der
        nach draussen gehen soll — Issue, Kommentar, Release-Notiz,
        Fehlerbericht.

        Args:
            text: Der vollständige Text, so wie er abgeschickt würde.
            anonymisieren: True ersetzt gefundene Namen durch stabile
                Platzhalter und liefert den fertigen Text zurück.
                Dieselbe Firma bekommt dabei immer denselben Platzhalter,
                damit Belegketten über mehrere Issues lesbar bleiben.

        Quellennamen (Jobportale), Job-Hashes und der eigene Klarname
        lösen bewusst keinen Treffer aus. Produktnamen (Claude, Claude
        Desktop, Ollama, GitHub, PBP ...) ebenso, außer im Satz über eine
        Bewerbung; ohne erkennbaren Bezug gelten sie als unsicher.
        """
        from ..services import pii_bestand

        if not (text or "").strip():
            return {"fehler": "Kein Text übergeben.",
                    "hinweis": "Gib den Text mit, der veröffentlicht "
                               "werden soll — vollständig, nicht gekürzt."}

        bericht = pii_bestand.pruefe_text(db, text)

        if anonymisieren:
            ersatz = pii_bestand.anonymisiere_text(db, text)
            bericht["anonymisierter_text"] = ersatz["text"]
            bericht["ersetzt"] = ersatz["ersetzt"]

        if bericht["sauber"] and not bericht["anzahl"]:
            bericht["hinweis"] = (
                "Keine Namen aus deinem Bestand gefunden — der Text kann "
                "so veröffentlicht werden.")
        elif bericht["sauber"]:
            bericht["hinweis"] = (
                f"{bericht['anzahl']} unsichere(r) Treffer: das sind "
                "gewöhnliche Wörter, die zufällig auch als Firmenname "
                "im Bestand stehen. Kurz ansehen, meist unbedenklich.")
        else:
            bericht["hinweis"] = (
                "NICHT veröffentlichen. Die gefundenen Namen stammen aus "
                "deinem Bewerbungsbestand. Mit anonymisieren=True bekommst "
                "du den Text mit stabilen Platzhaltern zurück. "
                "Nachträglich korrigieren hilft nicht — GitHub zeigt die "
                "Bearbeitungshistorie.")
        return bericht

    # --- Gehalt von Hand setzen (#1026, Befund 3) ---

    @mcp.tool()
    def gehalt_setzen(job_hash: str, min_wert: float = 0,
                      max_wert: float = 0, art: str = "jaehrlich",
                      loeschen: bool = False) -> dict:
        """Setzt oder löscht die Gehaltsangabe einer Stelle von Hand.

        Das Gegenstück zu `dokument_text_setzen`: der Mensch trägt nach,
        was die Maschine nicht lesen konnte — oder nimmt zurück, was sie
        falsch gelesen hat.

        **Warum es das gibt:** ein falsch erkanntes Gehalt war bis
        v1.7.81 nicht korrigierbar. `gehalt_extrahieren` liest denselben
        Text beim nächsten Mal wieder gleich, und `stelle_bearbeiten`
        kennt die Gehaltsfelder nicht. Damit war jeder Fehltreffer
        dauerhaft — gemeldet an einem Fall, in dem eine Telefonnummer
        als Jahresgehalt von 10 EUR gespeichert wurde, und zwar als
        belegt.

        Ein von Hand gesetzter Wert **überlebt jeden automatischen
        Lauf**: weder `gehalt_extrahieren` noch
        `gehaelter_neu_auswerten` (Expertenmodus) noch ein erneuter Suchlauf
        überschreiben ihn. Er gilt als belegt, weil ein Mensch ihn
        gelesen hat.

        Args:
            job_hash: Die Stelle.
            min_wert: Untergrenze. Muss kleiner oder gleich max_wert
                sein.
            max_wert: Obergrenze. Leer lassen für einen Einzelwert.
            art: 'jaehrlich', 'monatlich', 'taeglich' oder 'stuendlich'.
                Ein Monatswert wird NICHT umgerechnet — er wird so
                gespeichert, wie du ihn nennst.
            loeschen: Entfernt die Gehaltsangabe und gibt die Stelle für
                automatische Läufe wieder frei.
        """
        job = db.get_job(job_hash)
        if not job:
            return {"fehler": f"Stelle {job_hash} nicht gefunden."}

        if loeschen:
            conn = db.connect()
            ziel = db.resolve_job_hash(job_hash)
            conn.execute(
                "UPDATE jobs SET salary_min=NULL, salary_max=NULL, "
                "salary_type=NULL, salary_estimated=0, salary_quelle='' "
                "WHERE hash=?", (ziel,))
            conn.commit()
            logger.info("Gehalt von %s geloescht (#1026)", ziel)
            return {
                "status": "geloescht",
                "stelle": job.get("title", ""),
                "hinweis": ("Die Gehaltsangabe ist weg, und die Stelle ist "
                            "für automatische Läufe wieder freigegeben."),
            }

        gueltige = ("jaehrlich", "monatlich", "taeglich", "stuendlich")
        if art not in gueltige:
            return {"fehler": f"Unbekannte Art: {art}",
                    "moegliche_arten": list(gueltige)}
        if not min_wert and not max_wert:
            return {"fehler": "Ohne Wert gibt es nichts zu setzen.",
                    "hinweis": "Zum Entfernen: loeschen=True."}

        unten = float(min_wert or max_wert)
        oben = float(max_wert or min_wert)
        if unten > oben:
            # Nicht stillschweigend tauschen: hier hat ein MENSCH zwei
            # Zahlen genannt, und welche er gemeint hat, weiss nur er.
            # Der Tausch am Nadeloehr ist ein Riegel gegen kaputte
            # Automatik-Werte, keine Korrektur menschlicher Eingaben.
            return {"fehler": f"min_wert ({unten}) ist groesser als "
                              f"max_wert ({oben}).",
                    "hinweis": "Bitte die beiden Werte prüfen."}

        from ..services import gehalt_extraktion
        unten_g, oben_g = gehalt_extraktion.GRENZEN[art]
        ausserhalb = not (unten_g <= unten <= oben_g
                          and unten_g <= oben <= oben_g)

        db.save_salary_data(job_hash, unten, oben, art,
                            salary_estimated=0, quelle="mensch")
        logger.info("Gehalt von %s von Hand gesetzt: %s-%s %s (#1026)",
                    job_hash, unten, oben, art)
        antwort = {
            "status": "gesetzt",
            "stelle": job.get("title", ""),
            "firma": job.get("company", ""),
            "min": unten, "max": oben, "art": art,
            "herkunft": "mensch",
            "hinweis": ("Dieser Wert gilt als belegt und wird von "
                        "automatischen Läufen nicht mehr überschrieben."),
        }
        if ausserhalb:
            # Gemeldet, nicht abgewiesen: die Grenzen sind ein Filter
            # gegen Fehltreffer der MASCHINE. Ein Mensch darf einen
            # Sonderfall eintragen — er soll nur wissen, dass er einer
            # ist (#989: eine Luecke gehoert benannt, nicht gefuellt).
            antwort["ungewoehnlich"] = (
                f"Der Wert liegt ausserhalb des üblichen Rahmens für "
                f"'{art}' ({unten_g}–{oben_g}). Gespeichert wurde er "
                f"trotzdem — du hast ihn gelesen, die Maschine nicht.")
        return antwort
