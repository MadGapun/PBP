"""Suchkriterien und Blacklist-Verwaltung — 6 Tools

#559 blacklist_anwenden, #992 blacklist_wirkung.
"""

from ..services import blacklist_regel
from ..services.nutzerfuehrung import leer

# v1.7.12 (#828, C33) / v1.7.41 (#992): die Wortliste liegt jetzt im
# Nadeloehr, weil sie drei Aufrufer hat — der Hinweis beim Anlegen, die
# Bestandspruefung und die Blockade-Auskunft.
_KATEGORIEN_WOERTER = blacklist_regel.KATEGORIEN_WOERTER


# Kriterien, die ein EIGENES Feld haben. Ein gleichnamiger Eintrag in
# `custom_kriterien` wirkt nicht — er wird beim Scoring nie gelesen
# (#813 AK 6).
_EIGENE_KRITERIEN = {
    "min_gehalt", "min_tagessatz", "min_stundensatz", "max_entfernung",
    "max_entfernung_km", "regionen", "stellentypen",
    # #931: auch die Nennwerte. Ein gleichnamiger Eintrag im
    # Sammelbecken waere wirkungslos und saehe doch nach einer
    # Einstellung aus — genau der Fall aus #988.
    "wunsch_gehalt", "wunsch_tagessatz", "wunsch_stundensatz",
}


def _custom_widerspruch(kriterien: dict):
    """Steht ein wirkungsloser Doppel-Eintrag im Bestand? (#813 AK 6)"""
    custom = (kriterien or {}).get("custom_kriterien") or {}
    if not isinstance(custom, dict):
        return None
    doppelt = [k for k in custom if str(k).strip().lower() in _EIGENE_KRITERIEN]
    if not doppelt:
        return None
    return (
        f"In custom_kriterien steht {', '.join(doppelt)} — dieses Kriterium "
        "hat ein EIGENES Feld, und nur das wird beim Bewerten gelesen. Der "
        "Eintrag im Sammelbecken ist wirkungslos. Setze den Wert direkt, "
        "dann stimmen Anzeige und Rechnung überein."
    )


def _entfernung_widerspruch(kriterien: dict):
    """Steht ein Entfernungswunsch da, gegen den niemand rechnet? (#1000)

    Bis v1.7.47 nahm `suchkriterien_setzen` keinen Einzelwert entgegen —
    das Frontend schrieb `max_entfernung_km` trotzdem in die Kriterien,
    gelesen wurde allein die Karte `max_entfernung` je Stellenart.
    Gemessen am 08.09.2026 im echten Bestand: `max_entfernung_km` stand
    auf 30, `max_entfernung.freelance` auf 1500.

    Solche Altwerte werden BENANNT statt still umgedeutet — dasselbe
    Vorgehen wie bei den wirkungslosen Scoring-Reglern aus #988. Eine
    stille Neudeutung waere eine Aenderung am Score, die niemand
    veranlasst hat.
    """
    einzel = kriterien.get("max_entfernung_km")
    karte = kriterien.get("max_entfernung") or {}
    if einzel in (None, "", 0) or not karte:
        return None
    abweichend = {art: km for art, km in karte.items()
                  if float(km or 0) != float(einzel)}
    if not abweichend:
        return None
    paare = ", ".join(f"{art} {km:g} km" for art, km in abweichend.items())
    return (
        f"In den Kriterien steht max_entfernung_km = {float(einzel):g}, "
        f"gerechnet wird aber je Stellenart: {paare}. Der Einzelwert "
        "hatte bis v1.7.47 gar keinen Leser. Setze ihn mit "
        "suchkriterien_setzen(max_entfernung_km=...) neu, dann gilt er "
        "für alle Stellenarten — oder nutze max_entfernung, wenn die "
        "Unterschiede Absicht sind."
    )


#: #1304: die Kategorie-Gewichte, die `_parse_weights` liest und die Regler im Dashboard (Profil > Suchbegriffe) zeigen.
KATEGORIE_GEWICHTE = ("muss", "plus", "minus", "remote", "naehe", "fern_malus", "gehalt")
#: Dieselben Grenzen wie die Regler im Dashboard.
GEWICHT_MIN, GEWICHT_MAX = 0.0, 10.0
_LISTE_JE_KATEGORIE = {"muss": "keywords_muss", "plus": "keywords_plus", "minus": "keywords_minus"}


def _kategorie_gewichte_setzen(db, werte, gewicht) -> dict:
    """Setzt ein oder mehrere Kategorie-Gewichte (#1304) und laesst alle anderen Eintraege von `gewichtung` stehen."""
    import json
    from ..job_scraper import _parse_weights

    kategorien = [str(w).strip().lower() for w in (werte or []) if str(w).strip()]
    unbekannt = [k for k in kategorien if k not in KATEGORIE_GEWICHTE]
    if not kategorien or unbekannt:
        return {"fehler": (
            "aktion='gewichten' mit kategorie='scoring' braucht werte mit einer oder mehreren Kategorien: "
            + ", ".join(KATEGORIE_GEWICHTE)
            + (f" (unbekannt: {', '.join(unbekannt)})" if unbekannt else "")
            + ". Für einen einzelnen Begriff: kategorie='muss' (oder plus/minus) und werte=[Begriff].")}
    try:
        wert = float(gewicht)
    except (TypeError, ValueError):
        wert = -1.0
    if not GEWICHT_MIN <= wert <= GEWICHT_MAX:
        return {"fehler": (f"gewicht muss zwischen {GEWICHT_MIN:g} und {GEWICHT_MAX:g} liegen, wie die Regler im "
                           "Dashboard. 0 heißt: die Kategorie zählt nicht.")}
    kriterien = db.get_search_criteria() or {}
    roh = kriterien.get("gewichtung") or {}
    if isinstance(roh, str):
        try:
            roh = json.loads(roh)
        except ValueError:
            roh = {}
    if not isinstance(roh, dict):
        roh = {}
    vorher = _parse_weights(kriterien)
    neu = {**roh, **{k: wert for k in kategorien}}
    db.set_search_criteria("gewichtung", neu)
    nachher = _parse_weights({"gewichtung": neu})

    # Einzelgewichte haben Vorrang: wer sie nicht kennt, wundert sich, dass sich fuer diese Begriffe nichts aendert.
    einzel = kriterien.get("keyword_gewichte") or {}
    einzel = einzel if isinstance(einzel, dict) else {}
    vorrang = {}
    for k in kategorien:
        liste = kriterien.get(_LISTE_JE_KATEGORIE.get(k, ""), []) or []
        if isinstance(liste, str):
            try:
                liste = json.loads(liste) if liste else []
            except ValueError:
                liste = []
        mit = sorted(w for w in liste if str(w).lower() in einzel)
        if mit:
            vorrang[k] = mit
    hinweis = ("Gilt für jeden Begriff dieser Kategorie ohne Einzelgewicht, auch für später hinzugefügte. Erst "
               "kalibrierung_backtest() ansehen, dann scores_neu_berechnen() — die gespeicherten Punkte rechnen bis "
               "dahin mit dem alten Gewicht.")
    if "plus" in kategorien:
        # Gemessen beim Bau von #1304: PLUS=3 statt 1 aenderte die Punkte einer Stelle mit einem MUSS-Treffer nicht, weil
        # PLUS hoechstens den Rahmen-Deckel mal den Pflichtpunkten zaehlt. Wer PLUS staerker will, muss das wissen.
        from ..job_scraper import rahmen_deckel_faktor
        hinweis += (f" PLUS zählt höchstens das {rahmen_deckel_faktor(kriterien):g}-Fache der Pflichtpunkte (Deckel); "
                    "soll PLUS die Reihenfolge stärker bestimmen, den Deckel mit aktion='deckel', werte=['rahmen'] "
                    "anheben.")
    if vorrang:
        hinweis += (" Einzelgewichte haben Vorrang: " + "; ".join(f"{k}: {', '.join(v)}" for k, v in vorrang.items())
                    + ". Zurück auf das Kategorie-Gewicht mit aktion='gewicht_entfernen'.")
    return {"status": "kategorie_gewicht_gesetzt",
            "geaendert": {k: {"vorher": vorher[k], "nachher": nachher[k]} for k in kategorien},
            "gewichtung": {k: nachher[k] for k in KATEGORIE_GEWICHTE},
            "einzelgewichte_mit_vorrang": vorrang,
            "hinweis": hinweis}


def _kategorienurteil_hinweis(grund: str):
    """Hinweis-Text, wenn ein Grund wie ein Gattungsurteil formuliert ist.

    Kein Block — nur der Hinweis. Die Entscheidung bleibt beim Nutzer.
    """
    g = (grund or "").lower()
    if not g:
        return None
    treffer = next((w for w in _KATEGORIEN_WOERTER if w in g), None)
    if not treffer:
        return None
    return (
        f"Der Grund klingt nach einer Pauschalaussage über eine ganze Gattung "
        f"('{treffer.strip()}'). Blacklist-Gruende werden bei späteren "
        "Bewertungen mitgelesen — ein Kategorienurteil färbt dann auf "
        "unbeteiligte Firmen derselben Art ab. Präziser ist, was mit "
        "DIESER Firma passiert ist (z. B. 'nie Rückmeldung auf 3 "
        "Bewerbungen'). Aendern geht jederzeit: "
        "blacklist_verwalten('aendern', entry_id=..., grund=...). "
        # v1.7.41 (#992): der Hinweis auf die Ausnahme kam bisher erst,
        # wenn eine Stelle schon abgewiesen war — also im schlechtest-
        # möglichen Moment. Personaldienstleister und Beratungen
        # schreiben quer durch alle Fachgebiete aus; ein pauschaler Block
        # wirft dort zwangsläufig auch die passenden Rollen weg.
        "Und wenn die Gattung wirklich der Grund ist: blocke die Firma, "
        "aber lass deine Fachrollen durch — "
        "blacklist_verwalten('aendern', entry_id=..., "
        "ausser_wenn_titel_enthaelt=['<dein MUSS-Begriff>'])."
    )


def _muss_kollisionen(db, wert: str, typ: str, limit: int = 5):
    """Wuerde dieser Eintrag Stellen mit MUSS-Begriffen wegwerfen? (#992)

    Der maschinell erkennbare Widerspruch, und er gehoert in den Moment
    des Anlegens: "das suche ich" und "das will ich nicht" ueber derselben
    Stelle. Geprueft wird gegen den bekannten Bestand — aktive wie
    aussortierte Stellen, denn gerade die aussortierten sind ja der
    Anlass fuer den Eintrag.
    """
    try:
        kriterien = db.get_search_criteria() or {}
        if not (kriterien.get("keywords_muss") or []):
            return []
        w = (wert or "").strip().lower()
        if not w:
            return []
        bestand = list(db.get_active_jobs()) + list(db.get_dismissed_jobs())
    except Exception:
        return []
    out, gesehen = [], set()
    for j in bestand:
        firma = (j.get("company") or "").lower()
        titel = j.get("title") or ""
        if typ == "firma":
            passt = bool(firma) and (w in firma or firma in w)
        else:
            passt = w in titel.lower() or w in firma
        if not passt:
            continue
        begriffe = blacklist_regel.muss_treffer(titel, kriterien)
        if not begriffe or titel.lower() in gesehen:
            continue
        gesehen.add(titel.lower())
        out.append({"titel": titel, "firma": j.get("company"),
                    "muss_begriffe": begriffe})
        if len(out) >= limit:
            break
    return out


def register(mcp, db, logger):
    """Registriert Suchkriterien-Tools."""

    @mcp.tool()
    def score_verteilung_anzeigen(nur_aktive: bool = True,
                                  schwelle: float = -1) -> dict:
        """Wie die Scores im Bestand verteilt sind (#892).

        **Nicht zu verwechseln mit der Kennzahl aus #986**, die
        `statistiken_abrufen` liefert: die sagt, welchen Score die
        Stellen hatten, auf die du dich BEWORBEN hast. Hier geht es um
        den ganzen Bestand — die Grundlage für den Regler. Zwei Fragen,
        zwei Module (`services/schwellen_verteilung.py` gegen
        `services/score_verteilung.py`).

        Die Grundlage für den Schwellenregler: seine Spanne, sein
        Median und die drei Farbbereiche kommen aus dieser Verteilung
        und nicht aus einer festen Zahl. Der Regler reichte bis
        v1.7.73 nur bis 20 — gemessen liegt der höchste Score bei 110,
        er deckte also nicht einmal das oberste Zehntel ab.

        Gerechnet wird gegen die **Erst-Scores** (der Wert beim
        Speichern), weil `min_score_schwelle` beim Speichern filtert
        und nicht in der Liste (#1008). Für Stellen aus der Zeit vor
        v1.7.74 gibt es keinen — dort steht der aktuelle Wert,
        gekennzeichnet als rekonstruiert.

        Args:
            nur_aktive: True = nur aktive Stellen. False nimmt den
                ganzen Bestand, was bei wenigen aktiven Stellen die
                einzige belastbare Grundlage ist.
            schwelle: >= 0 rechnet zusätzlich aus, wie viele Stellen
                bei dieser Einstellung sichtbar blieben.
        """
        from ..services import schwellen_verteilung
        antwort = schwellen_verteilung.verteilung(db, nur_aktive=nur_aktive)
        if schwelle >= 0:
            antwort["wirkung"] = schwellen_verteilung.wirkung(
                db, schwelle, nur_aktive=nur_aktive)
        # v1.7.124 (#1063): die Zahl allein sagt nichts. Die benannten
        # Stufen stehen daneben, damit der Regler nicht der einzige Weg
        # bleibt — er ist seit diesem Release der Weg fuer
        # Fortgeschrittene, nicht der Normalweg.
        try:
            from ..services import schwellen_stufen as _st
            antwort["stufen"] = _st.stufen(db)
            antwort["gewaehlt"] = {
                b: _st.gewaehlte_stufe(db, b) for b in _st.BEREICHE}
        except Exception as exc:  # pragma: no cover
            logger.debug("Stufen (#1063) uebersprungen: %s", exc)
        return antwort

    @mcp.tool()
    def schwelle_stufe_setzen(bereich: str = "", stufe: str = "") -> dict:
        """Die Score-Schwelle als benannte Stufe setzen (#1063).

        Eine Zahl sagt nichts: ob 7 viel oder wenig ist, weiss nur, wer
        die Verteilung kennt — gemessen lag der Median bei 1, der
        Höchstwert bei 110, und eine 7 verwarf 82 % des Bestands. Und
        sie verschiebt sich unter dir: jede Änderung an Gewichten oder
        Begriffslisten deutet dieselbe Zahl um. Eine Stufe bleibt
        dieselbe und rechnet neu.

        **Ohne Argumente** zeigt das Werkzeug die Stufen mit ihren
        heutigen Werten, wie viele Stellen sie sichtbar lassen und —
        das ist die wichtigere Zahl — wie viele deiner EIGENEN
        Bewerbungen sie verworfen hätten.

        Args:
            bereich: 'speichern' (während der Suche, unwiederbringlich)
                oder 'liste' (blendet nur aus, jederzeit umkehrbar).
            stufe: alles_zeigen | offensichtliches_aus | locker |
                ausgewogen | streng | nur_volltreffer.
        """
        from ..services import schwellen_stufen as _st
        if not bereich and not stufe:
            antwort = _st.stufen(db)
            antwort["gewaehlt"] = {
                b: _st.gewaehlte_stufe(db, b) for b in _st.BEREICHE}
            antwort["hinweis"] = (
                "Zum Setzen: schwelle_stufe_setzen(bereich='liste', "
                "stufe='locker'). Der Bereich 'speichern' wirkt während "
                "der Suche — was er verwirft, kommt nie in den Bestand "
                "und ist nicht zurückzuholen. 'liste' blendet nur aus.")
            return antwort
        ergebnis = _st.stufe_setzen(db, bereich, stufe)
        if "fehler" in ergebnis:
            return ergebnis
        if (bereich == _st.SPEICHERN
                and ergebnis["stufe"].get("bewerbungen_darunter")):
            ergebnis["warnung"] = (
                f"Diese Stufe hätte "
                f"{ergebnis['stufe']['bewerbungen_darunter']} Stellen "
                "verworfen, auf die du dich tatsächlich beworben hast — "
                "und beim Speichern ist das endgültig.")
        return ergebnis

    @mcp.tool()
    def suchkriterien_setzen(
        keywords_muss: list[str] = None,
        keywords_plus: list[str] = None,
        keywords_minus: list[str] = None,
        keywords_ausschluss: list[str] = None,
        regionen: list[str] = None,
        standort: str = "",
        stellentypen: list[str] = None,
        max_entfernung: dict = None,
        max_entfernung_km: float = None,
        reisewiderstand: list = None,
        min_gehalt: float = None,
        min_tagessatz: float = None,
        min_stundensatz: float = None,
        wunsch_gehalt: float = None,
        wunsch_tagessatz: float = None,
        wunsch_stundensatz: float = None,
        min_score_schwelle: float = None,
        custom_kriterien: dict = None
    ) -> dict:
        """Setzt die Suchkriterien für die Jobsuche (ersetzt die gesamte Liste).

        MUSS-Keywords: Stelle wird nur berücksichtigt wenn mindestens eins vorkommt.
        PLUS-Keywords: Erhöhen den Score (= bessere Sortierung).
        MINUS-Keywords (#667, B19, beta.84): Senken den Score (weiche Abwertung).
            Stelle bleibt sichtbar, rutscht aber nach unten. Gegenstück zu PLUS.
        AUSSCHLUSS-Keywords: Stelle wird komplett ignoriert wenn eins vorkommt.

        Wann was nutzen:
        - **Ausschluss**: harte k.o.-Begriffe (Junior, Werkstudent, Zeitarbeit, Bauwesen)
        - **Minus**: weich unschön, aber nicht disqualifizierend (Automotive,
          Versicherung, Beratungshaus, "SAP-only")

        Tipp: Leite die Keywords aus dem Profil ab! Was kann der User,
        was sucht er? Nutze profil_zusammenfassung() als Basis.

        MALUS VERSCHAERFEN (#908): NIE ein Keyword doppelt eintragen —
        Listen werden dedupliziert. Der Weg zu einem stärkeren Einzel-
        Malus ist `keyword_gewichte` (#778):
        suchkriterien_bearbeiten(aktion='gewichten', ...).

        Args:
            keywords_muss: Pflicht-Keywords (müssen vorkommen)
            keywords_plus: Bonus-Keywords (erhöhen Score)
            keywords_minus: Malus-Keywords (senken Score, schliessen nicht aus)
            keywords_ausschluss: Ausschluss-Keywords (z.B. Junior, Praktikum)
            regionen: Bevorzugte Regionen
            standort: Wohnort des Bewerbers für Entfernungsberechnung (#167).
                z.B. 'Bremen' oder 'Bremen, Deutschland'. Wird einmalig geocoded und gecacht.
            stellentypen: Gewünschte ANSTELLUNGSFORMEN als Multi-Select
                (#166, #1023): festanstellung, zeitarbeit, freelance,
                praktikum, werkstudent, ausbildung. Die Auswahl
                entscheidet, ob eine Stelle aktiv geführt oder
                ausgeblendet wird — aber nur, wenn der Titel die Form
                ausweist. `teilzeit` wird als Altwert noch angenommen;
                es ist seit #1023 ein UMFANG und kein Vertragstyp, und
                als Umfang sortiert es bewusst nichts aus.
                Optionen: festanstellung, freelance, teilzeit, praktikum, werkstudent.
                Standard: ['festanstellung']
            max_entfernung: Max. Entfernung pro Stellentyp in km (#166).
                z.B. {"festanstellung": 50, "freelance": 200, "teilzeit": 30}
                Die Entfernung beeinflusst das Fit-Scoring als Malus.
            max_entfernung_km: EINE Zahl für alle Stellentypen (#1000) —
                der einfache Weg, wenn kein Unterschied nötig ist.
                Ein Mensch sagt "höchstens 30 km", nicht eine Karte je
                Stellenart. Wird in `max_entfernung` übersetzt und wirkt
                damit überall, wo gerechnet wird. Wer BEIDES angibt,
                bekommt `max_entfernung` — das ist der genauere Wunsch.
                Hintergrund: dieses Feld stand vorher in den Kriterien
                und hatte KEINEN Leser; gerechnet wurde allein gegen die
                Karte.
            reisewiderstand: Barrieren, die den Weg teurer machen (#965).
                Liste von {"richtung": "sueden"|"norden"|"osten"|"westen",
                "aufschlag_km": 40, "name": "Flussquerung"}. Der Aufschlag
                gilt für Ziele in dieser Richtung und wirkt auf den
                Entfernungs-MALUS, **nie auf die ausgewiesene Entfernung**
                — die bleibt, was sie ist (#950).
                Hintergrund: zwei Stellen mit derselben Kilometerzahl sind
                nicht gleich weit, wenn zwischen Wohnort und einer davon
                ein Fluss ohne dichte Querungen, eine Meerenge, ein
                Gebirgskamm oder eine Grenze liegt. Leere Liste löscht
                alle Regeln.
            min_gehalt: Wunsch-Jahresgehalt in EUR (#544). Beeinflusst Fit-Scoring
                via Gehalt-Dimension (Malus bei deutlich niedrigerem Angebot).
            min_tagessatz: Wunsch-Tagessatz in EUR für Freelance (#544).
            min_stundensatz: Wunsch-Stundensatz in EUR für Teilzeit/Werkstudent (#544).
            min_score_schwelle: Ab welchem Score eine gefundene Stelle
                überhaupt GESPEICHERT wird. Wirkt während der Suche,
                nicht in der Liste — der Anzeige-Filter heisst
                `schwellenwert/auto_ignore` und sitzt in
                `scoring_konfigurieren` (#1008).
                Seit v1.7.117 (#1052) ist der Score der Fachwert allein;
                eine Schwelle aus der Zeit davor filtert schärfer, als
                sie sollte. Einen neuen Wert schlägt
                `kalibrierung_backtest()` aus der eigenen
                Bewerbungshistorie vor.
            custom_kriterien: Eigene Kriterien mit Gewichtung, z.B. {"homeoffice": 8, "gehalt": 7}
        """
        # v1.7.17 (#908 Befund 6): dedupliziert wie 'hinzufuegen' —
        # der Vollersatz war die stille Hintertuer, ueber die ein doppelt
        # eingetragenes MINUS-Keyword doppelt zaehlte und die
        # Trefferanzeige verfaelschte ("2 Treffer" fuer ein Wort).
        # Malus VERSCHAERFEN geht ueber keyword_gewichte (#778), nie
        # ueber Duplikate.
        def _dedup(werte: list) -> list:
            gesehen: set = set()
            out = []
            for w in werte or []:
                k = str(w).strip().lower()
                if k and k not in gesehen:
                    gesehen.add(k)
                    out.append(str(w).strip())
            return out

        # #1148 Punkt 7: eine LEERE Liste aendert nichts (so bleibt eine Liste
        # nicht versehentlich leer, wenn ein Client "nicht angegeben" als []
        # schickt) — aber die Antwort sagte "gespeichert", als waere etwas
        # geschehen. Jetzt wird es benannt.
        _leer_ignoriert = [
            name for name, wert in (
                ("keywords_muss", keywords_muss), ("keywords_plus", keywords_plus),
                ("keywords_minus", keywords_minus),
                ("keywords_ausschluss", keywords_ausschluss),
                ("regionen", regionen))
            if wert is not None and not wert]
        _etwas_gesetzt = any([
            keywords_muss, keywords_plus, keywords_minus, keywords_ausschluss,
            regionen, standort, custom_kriterien,
            stellentypen is not None, max_entfernung is not None,
            max_entfernung_km is not None, reisewiderstand is not None,
            min_gehalt is not None, min_tagessatz is not None,
            min_stundensatz is not None, wunsch_gehalt is not None,
            wunsch_tagessatz is not None, wunsch_stundensatz is not None,
            min_score_schwelle is not None])
        if not _etwas_gesetzt:
            return {
                "status": "nichts_geaendert",
                "ignoriert": _leer_ignoriert,
                "hinweis": (
                    "Es wurde nichts übergeben, das etwas ändert"
                    + (" — eine leere Liste ändert nichts"
                       f" ({', '.join(_leer_ignoriert)})" if _leer_ignoriert else "")
                    + ". Einzelne Begriffe entfernen: suchkriterien_bearbeiten("
                    "kategorie='keywords_muss', aktion='entfernen', werte=[...])."),
                "kriterien": db.get_search_criteria(),
            }

        if keywords_muss:
            db.set_search_criteria("keywords_muss", _dedup(keywords_muss))
        if keywords_plus:
            db.set_search_criteria("keywords_plus", _dedup(keywords_plus))
        # #667 (B19, beta.84): Minus-Keywords als weiche Score-Abwertung
        if keywords_minus:
            db.set_search_criteria("keywords_minus", _dedup(keywords_minus))
        if keywords_ausschluss:
            db.set_search_criteria("keywords_ausschluss",
                                   _dedup(keywords_ausschluss))
        if regionen:
            db.set_search_criteria("regionen", regionen)
        if stellentypen is not None:
            # v1.7.84 (#1023 Befund 3): die Liste stand hier fest
            # verdrahtet und war mit keinem der beiden anderen
            # Vokabulare deckungsgleich — `ausbildung` fehlte ueberall,
            # `zeitarbeit` liess sich im Scoring bestrafen, aber nicht
            # auswaehlen. Jetzt kommt sie aus dem Modul, das die
            # Erkennung macht.
            from ..services import stellenart as _art
            valid = set(_art.BEKANNTE_ARTEN)
            stellentypen = [s for s in stellentypen if s in valid]
            db.set_search_criteria("stellentypen", stellentypen or ["festanstellung"])
        # #1000: eine Zahl fuer alle Stellentypen. Die Karte gewinnt,
        # wenn beides kommt — sie ist der genauere Wunsch.
        entfernung_hinweis = None
        if max_entfernung_km is not None and max_entfernung is None:
            arten = (stellentypen
                     or db.get_search_criteria().get("stellentypen")
                     or list(__import__(
                         "bewerbungs_assistent.services.stellenart",
                         fromlist=["x"]).BEKANNTE_ARTEN))
            max_entfernung = {a: float(max_entfernung_km) for a in arten}
            entfernung_hinweis = (
                f"{max_entfernung_km:g} km gilt jetzt fuer "
                f"{', '.join(arten)}. Entfernung ist ein Preis im Score, "
                "kein Ausschluss (#910/#988): eine weitere Stelle rutscht "
                "nach unten, statt zu verschwinden."
            )
        elif max_entfernung_km is not None and max_entfernung is not None:
            entfernung_hinweis = (
                "max_entfernung_km wurde ignoriert — die Karte "
                "max_entfernung ist der genauere Wunsch und gewinnt."
            )
        # #965 AK 8: ueber die MCP-Tools konfigurierbar, nicht per
        # Code- oder DB-Aenderung. Eine ungueltige Regel wird ABGEWIESEN
        # statt gespeichert — sonst entstuende wieder eine Einstellung,
        # die aussieht als wirke sie (#988).
        widerstand_hinweis = None
        if reisewiderstand is not None:
            from ..services import reisewiderstand as _widerstand
            geprueft, fehler = [], []
            for eintrag in (reisewiderstand or []):
                if not isinstance(eintrag, dict):
                    fehler.append(f"Kein Objekt: {eintrag!r}")
                    continue
                ergebnis = _widerstand.regel_pruefen(
                    eintrag.get("richtung"), eintrag.get("aufschlag_km"),
                    eintrag.get("name", ""))
                (geprueft if ergebnis["ok"] else fehler).append(
                    ergebnis.get("regel") or ergebnis["fehler"])
            if fehler:
                return {"fehler": "Reisewiderstand nicht gespeichert.",
                        "abgewiesen": fehler,
                        "hinweis": ("Nichts wurde geaendert — eine Regel, "
                                    "die nicht wirken kann, gehört nicht "
                                    "gespeichert.")}
            db.set_search_criteria(_widerstand.EINSTELLUNG, geprueft)
            widerstand_hinweis = (
                f"{len(geprueft)} Regel(n) gespeichert. Sie wirken auf den "
                "Entfernungs-MALUS, nicht auf die ausgewiesene Entfernung. "
                "Danach scores_neu_berechnen() aufrufen."
                if geprueft else "Alle Reisewiderstand-Regeln gelöscht.")
        if max_entfernung is not None:
            db.set_search_criteria("max_entfernung", max_entfernung)
            # Den frueher toten Einzelwert nicht als Leiche stehen
            # lassen: er wird mitgezogen, damit Anzeige und Rechnung
            # nicht auseinanderlaufen (#1000).
            werte = set(max_entfernung.values())
            db.set_search_criteria(
                "max_entfernung_km",
                float(next(iter(werte))) if len(werte) == 1 else None)
        # #544: Gehalts-Wuensche als top-level Parameter (nicht mehr in custom_kriterien
        # versteckt). Scoring liest sie aus criteria.get("min_gehalt"/...).
        if min_gehalt is not None:
            db.set_search_criteria("min_gehalt", float(min_gehalt))
        if min_tagessatz is not None:
            db.set_search_criteria("min_tagessatz", float(min_tagessatz))
        if min_stundensatz is not None:
            db.set_search_criteria("min_stundensatz", float(min_stundensatz))
        # #931: die Nennwerte fuers Gespraech. Sie stehen NEBEN dem
        # Minimum, nicht darin — und sie wirken nicht im Scoring. Wer
        # sie in dieselbe Zahl zwingt, hat entweder einen zu scharfen
        # Filter oder keinen Nennwert.
        from ..services import nennwerte as _nw
        for _feld, _wert in (("wunsch_gehalt", wunsch_gehalt),
                             ("wunsch_tagessatz", wunsch_tagessatz),
                             ("wunsch_stundensatz", wunsch_stundensatz)):
            if _wert is not None:
                db.set_search_criteria(_feld, float(_wert))
        # #813 AK 6: `min_gehalt` gibt es als eigenes Kriterium (#544) UND
        # frueher als Eintrag in `custom_kriterien`. Gelesen wird beim
        # Scoring nur das eigene Feld — ein Wert im Sammelbecken wirkt
        # also nicht und sieht doch so aus. Dieselbe Klasse wie der
        # zweite Schwellenwert-Regler aus #988: die Zeile wird BENANNT
        # statt still geloescht oder still umgedeutet.
        doppelt_hinweis = None
        if custom_kriterien:
            _kollision = [k for k in custom_kriterien
                          if str(k).strip().lower() in _EIGENE_KRITERIEN]
            if _kollision:
                doppelt_hinweis = (
                    f"{', '.join(_kollision)} steht auch als eigenes "
                    "Kriterium — beim Bewerten zählt NUR das eigene Feld, "
                    "der Eintrag in custom_kriterien bleibt wirkungslos. "
                    "Setze ihn direkt, z.B. "
                    "suchkriterien_setzen(min_gehalt=70000).")
            db.set_search_criteria("custom_kriterien", custom_kriterien)

        # v1.7.117 (#1052): die Aufnahmeschwelle. Der Weg wurde an drei
        # Stellen so genannt, ohne dass es ihn gab.
        schwellen_hinweis = None
        if min_score_schwelle is not None:
            db.set_search_criteria("min_score_schwelle",
                                   float(min_score_schwelle))
            from ..services import schwellen_umstellung as _su
            _su.abhaken(db, f"min_score_schwelle auf {min_score_schwelle:g}")
            schwellen_hinweis = (
                f"Ab jetzt werden nur Stellen mit einem Fachwert ab "
                f"{min_score_schwelle:g} gespeichert. Bereits gespeicherte "
                "Stellen bleiben — die Schwelle wirkt beim Suchlauf, nicht "
                "in der Liste (#1008).")

        # Geocode user location (#167)
        geo_info = None
        if standort:
            # #1090: ein ausdruecklich gesetzter Standort gewinnt vor dem
            # Wohnort aus dem Profil; aendert er sich, werden die
            # gespeicherten Entfernungen im Hintergrund neu gerechnet.
            try:
                from ..services import eigener_standort
                erg = eigener_standort.eigenen_setzen(db, standort)
                if erg.get("status") == "gesetzt":
                    geo_info = (f"Standort '{standort}' gilt jetzt für Entfernungen; "
                                "gespeicherte Entfernungen werden neu gerechnet.")
                else:
                    geo_info = erg.get("hinweis") or f"Standort '{standort}' konnte nicht aufgelöst werden."
            except Exception as e:
                geo_info = f"Geocoding fehlgeschlagen: {e}"

        result = {"status": "gespeichert", "kriterien": db.get_search_criteria()}
        if _leer_ignoriert:
            result["ignoriert"] = _leer_ignoriert
            result["hinweis_leer"] = (
                f"{', '.join(_leer_ignoriert)}: eine leere Liste ändert nichts — "
                "diese Liste blieb, wie sie war.")
        if geo_info:
            result["geocoding"] = geo_info
        if entfernung_hinweis:
            result["entfernung"] = entfernung_hinweis
        if widerstand_hinweis:
            result["reisewiderstand"] = widerstand_hinweis
        if doppelt_hinweis:
            result["hinweis_doppelt"] = doppelt_hinweis
        if schwellen_hinweis:
            result["schwelle"] = schwellen_hinweis
        # v1.7.12 (#827, C32): MUSS/PLUS-Ueberschneidung sichtbar machen.
        # Doppelt gelistete Begriffe zaehlen im Score nur noch EINMAL (als
        # MUSS) — der Hinweis erklaert, warum die PLUS-Liste kuerzer wirkt.
        _krit = result["kriterien"]
        _m = {k.strip().lower() for k in (_krit.get("keywords_muss") or [])}
        _doppelt = [k for k in (_krit.get("keywords_plus") or [])
                    if k.strip().lower() in _m]
        if _doppelt:
            result["hinweis_ueberschneidung"] = (
                f"{len(_doppelt)} Begriff(e) stehen in MUSS UND PLUS "
                f"({', '.join(_doppelt[:5])}) — sie zählen im Score nur "
                "einmal (als MUSS). In PLUS gehören Begriffe, die KEIN "
                "Pflichtkriterium sind, aber die Sortierung verbessern."
            )
        return result

    @mcp.tool()
    def suchkriterien_bearbeiten(
        kategorie: str,
        aktion: str,
        werte: list[str] = None,
        gewicht: float = 0.0,
    ) -> dict:
        """Einzelne Keywords zu Suchkriterien hinzufügen, entfernen oder gewichten.

        Statt die gesamte Liste zu ersetzen, können einzelne Keywords
        inkrementell hinzugefügt oder entfernt werden.

        v1.7.10 (#778/C29):
        - aktion='gewichten' setzt ein EINZELGEWICHT pro Keyword (Override
          des Kategorie-Gewichts, z.B. 'Arbeitnehmerueberlassung' mit
          Gewicht 2 statt Kategorie-Malus 6). aktion='gewicht_entfernen'
          setzt zurück auf das Kategorie-Gewicht.
        - kategorie='scoring', aktion='idf' mit werte=['an']/['aus']
          schaltet die IDF-Seltenheitsgewichtung + Top-5-Deckelung um
          (Default: aus). Danach `kalibrierung_backtest()` laufen lassen
          und erst dann `scores_neu_berechnen()`.

        v1.7.116 (#1045):
        - kategorie='scoring', aktion='deckel' mit werte=['rahmen'] oder
          ['minus'] und gewicht=Faktor setzt einen der beiden Deckel.
          Beide sind Anteile des Fachwerts (Vorgabe je 0.5): positive
          Rahmenpunkte zählen höchstens so viel, MINUS-Begriffe nehmen
          höchstens so viel.

        #1304:
        - kategorie='scoring', aktion='gewichten' mit werte=['muss'] (oder
          'plus', 'minus', 'remote', 'naehe', 'fern_malus', 'gehalt') und
          gewicht=0 bis 10 setzt das KATEGORIE-Gewicht: es gilt für jeden
          Begriff der Kategorie ohne Einzelgewicht, auch für später
          hinzugefügte, und für die Obergrenze ohne MUSS-Treffer. Dasselbe
          wie die Regler im Dashboard (Profil › Suchbegriffe).

        Args:
            kategorie: 'muss', 'plus', 'minus' oder 'ausschluss'
                (minus seit #667 / B19, beta.84 — weiche Score-Abwertung);
                'scoring' für aktion='idf', 'deckel' und 'gewichten'
                (Kategorie-Gewicht)
            aktion: 'hinzufügen', 'entfernen', 'gewichten',
                'gewicht_entfernen', 'idf' oder 'deckel'
            werte: Liste der Keywords (bei 'idf': ['an'] oder ['aus'];
                bei 'deckel': ['rahmen'] oder ['minus']; bei
                kategorie='scoring' und 'gewichten': die Kategorien)
            gewicht: Punktwert pro Treffer bei aktion='gewichten';
                Faktor bei aktion='deckel'
        """
        action_norm0 = (aktion or "").strip().lower()

        # --- #778: IDF-Schalter ---
        if action_norm0 == "idf":
            wert = (werte[0].lower() if werte else "").strip()
            if wert not in ("an", "aus", "on", "off"):
                return {"fehler": "aktion='idf' braucht werte=['an'] oder ['aus']."}
            an = wert in ("an", "on")
            db.set_search_criteria("scoring_idf", an)
            result = {
                "status": "idf_" + ("aktiviert" if an else "deaktiviert"),
                "hinweis": (
                    "Seltenheitsgewichtung (IDF) + Top-5-Deckelung der "
                    "MUSS-Summe sind jetzt "
                    + ("AKTIV. Empfehlung: erst kalibrierung_backtest() "
                       "prüfen, dann scores_neu_berechnen()."
                       if an else "aus — das Scoring rechnet wieder klassisch. "
                       "scores_neu_berechnen() nicht vergessen.")
                ),
            }
            return result

        # --- v1.7.116 (#1045 AK 7): die beiden Deckel ---
        # Der positive Deckel war seit v1.7.22 als "ueber
        # suchkriterien_bearbeiten einstellbar" dokumentiert — einen Weg
        # dorthin gab es nicht. Eine Einstellung ohne Setzer ist dieselbe
        # Klasse wie ein Regler ohne Leser (#1000).
        if action_norm0 == "deckel":
            _seite = (str(werte[0]).strip().lower() if werte else "")
            _schluessel = {"rahmen": "rahmen_deckel_faktor",
                           "minus": "minus_deckel_faktor"}.get(_seite)
            if not _schluessel:
                return {"fehler": ("aktion='deckel' braucht werte=['rahmen'] "
                                   "oder werte=['minus'] und gewicht=Faktor "
                                   "(z.B. 0.5).")}
            try:
                _faktor = float(gewicht)
            except (TypeError, ValueError):
                _faktor = -1.0
            if _faktor < 0:
                return {"fehler": ("Der Deckel ist ein Anteil des Fachwerts und "
                                   "kann nicht negativ sein. 0 schaltet die Seite "
                                   "ab, ein hoher Wert hebt die Grenze auf.")}
            db.set_search_criteria(_schluessel, _faktor)
            _hinweis = ("Erst kalibrierung_backtest() ansehen, dann "
                        "scores_neu_berechnen() — die gespeicherten Scores "
                        "rechnen bis dahin mit dem alten Deckel.")
            if _faktor == 0:
                _hinweis = (("Positive Rahmenpunkte zählen jetzt gar nicht mehr. "
                             if _seite == "rahmen" else
                             "MINUS-Begriffe wirken jetzt gar nicht mehr. ") + _hinweis)
            return {"status": "deckel_gesetzt", "seite": _seite,
                    "faktor": _faktor, "hinweis": _hinweis}

        # --- #1304: Kategorie-Gewichte ---
        # `gewichtung` wurde nur gelesen (`_parse_weights`); setzen liess sie sich allein ueber die Regler im Dashboard
        # (Profil > Suchbegriffe). Derselbe Schluessel wie dort, dieselben Grenzen wie die Regler (0 bis 10).
        if action_norm0 == "gewichten" and (kategorie or "").strip().lower() == "scoring":
            return _kategorie_gewichte_setzen(db, werte, gewicht)

        key_map = {
            "muss": "keywords_muss",
            "plus": "keywords_plus",
            "minus": "keywords_minus",  # #667
            "ausschluss": "keywords_ausschluss",
        }
        key = key_map.get(kategorie)
        if not key:
            return {
                "fehler": (
                    f"Kategorie muss 'muss', 'plus', 'minus' oder 'ausschluss' "
                    f"sein, nicht '{kategorie}'"
                )
            }
        if not werte:
            return {"fehler": "Keine Werte angegeben"}

        # --- #778: Einzelgewichte pro Keyword ---
        if action_norm0 in ("gewichten", "gewicht_entfernen"):
            if kategorie == "ausschluss":
                return {"fehler": (
                    "Ausschluss-Keywords haben kein Gewicht — sie sind ein "
                    "harter K.o. Für eine mildere Wirkung das Keyword nach "
                    "'minus' verschieben und dort gewichten."
                )}
            criteria_g = db.get_search_criteria()
            kg = criteria_g.get("keyword_gewichte") or {}
            if not isinstance(kg, dict):
                kg = {}
            geaendert = []
            for wrt in werte:
                wl = wrt.lower()
                if action_norm0 == "gewichten":
                    if gewicht <= 0:
                        return {"fehler": "gewicht muss > 0 sein (Punkte pro Treffer)."}
                    kg[wl] = gewicht
                    geaendert.append({wrt: gewicht})
                else:
                    kg.pop(wl, None)
                    geaendert.append({wrt: "Kategorie-Gewicht"})
            db.set_search_criteria("keyword_gewichte", kg)
            return {
                "status": "gewichtet" if action_norm0 == "gewichten" else "zurueckgesetzt",
                "kategorie": kategorie,
                "geaendert": geaendert,
                "alle_einzelgewichte": kg,
                "hinweis": "Wirkt ab der nächsten Score-Berechnung — "
                           "scores_neu_berechnen() für den Bestand.",
            }

        criteria = db.get_search_criteria()
        current = criteria.get(key, [])
        if isinstance(current, str):
            import json
            current = json.loads(current) if current else []

        # v1.6.4 (#528): Umlaut UND ASCII-Variante akzeptieren — KI-Aufrufer
        # wechseln je nach Kontext. Fehlermeldung nutzte selbst den Umlaut.
        action_norm = (aktion or "").strip().lower()
        if action_norm in ("hinzufügen", "hinzufuegen", "add"):
            current_set = set(w.lower() for w in current)
            added = []
            for w in werte:
                if w.lower() not in current_set:
                    current.append(w)
                    added.append(w)
            db.set_search_criteria(key, current)
            result = {"status": "hinzugefuegt", "kategorie": kategorie,
                      "hinzugefuegt": added, "gesamt": len(current)}
            # v1.7.10 (#778): DE/EN-Paare fuer Ausschluss-Klassiker. Praxis-
            # Fall 24.07.: nur deutsche Junior-Begriffe gepflegt — eine
            # englische "Working Student (f/m/d)"-Anzeige erreichte Score 40.
            if kategorie == "ausschluss":
                paare = {
                    "werkstudent": "Working Student",
                    "working student": "Werkstudent",
                    "praktikant": "Intern",
                    "praktikum": "Internship",
                    "intern": "Praktikant",
                    "internship": "Praktikum",
                    "auszubildende": "Apprentice",
                    "ausbildung": "Apprenticeship",
                    "apprentice": "Auszubildende",
                    "berufseinsteiger": "Entry Level",
                    "entry level": "Berufseinsteiger",
                    "studentische hilfskraft": "Student Assistant",
                }
                jetzt = {w.lower() for w in current}
                fehlend = sorted({
                    partner for wrt in added
                    for kw_l, partner in paare.items()
                    if kw_l == wrt.lower() and partner.lower() not in jetzt
                })
                if fehlend:
                    result["hinweis_sprachpaare"] = (
                        "Anzeigen sind oft englisch — diese Pendants fehlen "
                        f"noch im Ausschluss: {', '.join(fehlend)}. "
                        "Bei Bedarf gleich mit aufnehmen."
                    )
            return result
        elif action_norm in ("entfernen", "remove"):
            remove_set = set(w.lower() for w in werte)
            removed = [w for w in current if w.lower() in remove_set]
            current = [w for w in current if w.lower() not in remove_set]
            db.set_search_criteria(key, current)
            return {"status": "entfernt", "kategorie": kategorie, "entfernt": removed, "gesamt": len(current)}
        return {"fehler": "Aktion muss 'hinzufuegen'/'hinzufügen' oder 'entfernen' sein."}

    @mcp.tool()
    def profil_suchbegriffe_abgleichen(
        aktion: str = "anzeigen",
        schluessel: str = "",
        ziel: str = "",
        mindest_level: int = 3,
    ) -> dict:
        """Gleicht die Suchbegriffe gegen das Profil ab (#1054, v1.7.119).

        Auch findbar als: Vorschläge ansehen (Dashboard-Hinweis), Suchbegriffe
        mit Profil abgleichen, fehlende Skills in den Suchlisten.

        Der Fachwert misst, wie gut eine Anzeige die SUCHBEGRIFFE trifft.
        Das sagt nur dann etwas über dich, wenn die Listen dein Profil
        abbilden — und die driften, weil sie von Hand gepflegt werden.
        Drei Prüfungen, drei getrennte Listen:

        1. **fehlende_skills** — Profil-Skills, die weder in MUSS noch in
           PLUS stehen (verglichen über die Begriffsgruppierung aus
           #1012, nicht über Zeichenketten). Level 4/5 nach MUSS,
           darunter nach PLUS.
        2. **widersprüche** — MINUS-Begriffe, die einen Profil-Skill
           treffen ODER in einer Stelle stehen, auf die du dich beworben
           hast. Beide Seiten werden genannt, nichts wird aufgeloest:
           ein bewusster MINUS bleibt deine Entscheidung.
        3. **rahmenbegriffe** — Orte, Arbeitsmodelle, Vertragsformen und
           Zusatzleistungen in den Fachlisten. Sie gehören in Regler
           und Regionen, sonst verfälschen sie den Fachwert.

        Nichts wird ohne Bestaetigung geaendert. Ein verworfener
        Vorschlag kommt erst wieder, wenn sich Profil oder Liste an
        dieser Stelle aendern.

        Args:
            aktion: 'anzeigen' (Vorgabe), 'uebernehmen' oder 'verwerfen'.
            schluessel: der `schluessel` eines Vorschlags aus 'anzeigen'
                (für uebernehmen/verwerfen).
            ziel: nur bei uebernehmen eines fehlenden Skills —
                'keywords_muss' oder 'keywords_plus', wenn du vom
                Vorschlag abweichen willst.
            mindest_level: fehlende Skills unter diesem Level werden
                nicht vorgeschlagen (Vorgabe 3 — nach Grundkenntnissen
                sucht niemand Stellen). Auf 1 senken, um alles zu sehen.
        """
        from ..services import suchbegriff_abgleich as _ab
        if not db.get_profile():
            from ..services.nutzerfuehrung import kein_profil
            return kein_profil("deine Suchbegriffe mit dem Profil abgleichen")
        if aktion == "verwerfen":
            if not schluessel:
                return {"fehler": "schluessel fehlt — aus 'anzeigen' nehmen."}
            return _ab.verwerfen(db, schluessel)
        if aktion == "uebernehmen":
            if not schluessel:
                return {"fehler": "schluessel fehlt — aus 'anzeigen' nehmen."}
            return _ab.uebernehmen(db, schluessel, ziel)
        if aktion != "anzeigen":
            return {"fehler": f"Unbekannte Aktion '{aktion}'. Erlaubt: "
                              "anzeigen, uebernehmen, verwerfen."}
        try:
            _grenze = max(1, min(5, int(mindest_level)))
        except (TypeError, ValueError):
            _grenze = _ab.MIN_LEVEL_VORSCHLAG
        ergebnis = _ab.abgleich(db, mindest_level=_grenze)
        ergebnis["mindest_level"] = _grenze
        if not ergebnis["offen"]:
            return leer(
                ergebnis,
                "Profil und Suchbegriffe passen zusammen — kein offener "
                "Vorschlag." + (f" ({ergebnis['verworfen']} verworfene "
                                "bleiben stumm.)" if ergebnis["verworfen"] else ""),
                "Nach jeder Änderung am Profil oder an den Listen lohnt "
                "ein neuer Blick: profil_suchbegriffe_abgleichen().")
        ergebnis["zusammenfassung"] = _ab.kurzfassung(ergebnis)
        ergebnis["naechster_schritt"] = (
            "Je Vorschlag entscheiden: "
            "profil_suchbegriffe_abgleichen(aktion='uebernehmen', "
            "schluessel=...) oder aktion='verwerfen'. Nichts davon "
            "passiert von allein.")
        return ergebnis

    @mcp.tool()
    def suchkriterien_anzeigen() -> dict:
        """Zeigt die aktuellen Suchkriterien an.

        Gibt alle MUSS-, PLUS-, MINUS- und AUSSCHLUSS-Keywords, Regionen und
        benutzerdefinierte Kriterien zurück. (MINUS seit #667 / B19, beta.84.)
        """
        kriterien = db.get_search_criteria()
        # v1.7.21 (#927): Ein leeres {} war die haeufigste Sackgasse
        # ueberhaupt — die Suchkriterien sind die Grundlage JEDER
        # Jobsuche, und der Nutzer erfuhr nicht, dass sie fehlen.
        if not kriterien:
            return leer(
                {"kriterien": {}},
                "Es sind noch keine Suchkriterien gesetzt — ohne sie "
                "findet die Jobsuche nichts Passendes.",
                "Vorschläge aus deinem Profil bekommst du mit "
                "keyword_vorschlaege(); setzen kannst du sie mit "
                "suchkriterien_setzen(keywords_muss=[...]). MUSS-Begriffe "
                "müssen in der Anzeige vorkommen, PLUS-Begriffe "
                "verbessern nur die Reihenfolge.")
        antwort = {"kriterien": kriterien}
        # #931: Minimum und Nennwert GETRENNT ausgeben. Beide in einer
        # Zahl waeren genau die Vermischung, wegen der das Issue
        # entstanden ist — die eine filtert, die andere erinnert.
        from ..services import nennwerte as _nw
        _saetze = _nw.uebersicht(db)
        if _saetze.get("werte"):
            antwort["saetze"] = _saetze
        hinweis = _entfernung_widerspruch(kriterien)
        if hinweis:
            antwort["hinweis_entfernung"] = hinweis
        doppelt = _custom_widerspruch(kriterien)
        if doppelt:
            antwort["hinweis_doppelt"] = doppelt
        # v1.7.68 (#968): die Betriebsart des MUSS-Tors gehoert dorthin,
        # wo der Mensch seine Pflichtbegriffe pflegt. Sie entscheidet,
        # ob eine Anzeige ohne Pflichttreffer verworfen wird oder nur
        # weit unten steht — eine Einstellung, die man nicht sieht,
        # kann man nicht abwaegen.
        try:
            from ..services import muss_tor as _mt
            from ..services import scoring_kriterien as _sk
            _modus = _mt.modus(db)
            _, _warum = _mt.abgeleitet(
                _sk.gespeicherte_arten(db, kriterien.get("keywords_muss")))
            antwort["muss_tor"] = {
                "betriebsart": _modus,
                "bedeutet": _mt.MODI[_modus],
                # Eine Vorgabe, die sich selbst setzt, muss sagen
                # koennen warum — sonst ist sie von einer stillen
                # Verhaltensaenderung nicht zu unterscheiden.
                "begruendung": _warum,
                "umstellen": "muss_tor_setzen('gewichtet')",
            }
        except Exception:
            pass
        # v1.7.66 (#1012): welche MUSS-Begriffe als EINE Anforderung
        # zaehlen. Das ist die Stelle, an der der Mensch seine Liste
        # pflegt — und die Frage "warum ist mein Score gesunken"
        # beantwortet sich hier, nicht in der Trefferliste.
        try:
            from ..services.anforderungen import zusammengefasst
            _gruppen = zusammengefasst(kriterien.get("keywords_muss") or [])
        except Exception:
            _gruppen = []
        if _gruppen:
            antwort["muss_zusammengefasst"] = _gruppen
            _betroffen = sum(len(g["begriffe"]) for g in _gruppen)
            antwort["hinweis_zusammenfassung"] = (
                f"{_betroffen} deiner MUSS-Begriffe sind Schreibweisen "
                f"desselben Sachverhalts und zählen als {len(_gruppen)} "
                "Anforderung(en) — sonst hätte eine Anzeige, die dieselbe "
                "Sache mehrfach benennt, ein Vielfaches an Punkten (#1012). "
                "Für die SUCHE zählen weiterhin alle Begriffe einzeln; "
                "zusammengefasst wird nur beim Bewerten.")
            # Die Schwelle ist eine ABSOLUTE Zahl auf einer Skala, die
            # sich damit verschoben hat. Sie stillschweigend weiter
            # gelten zu lassen waere eine Einstellung, die etwas anderes
            # bedeutet als sie sagt (#988, #1008).
            _schwelle = kriterien.get("min_score_schwelle") or 0
            if _schwelle:
                antwort["hinweis_schwelle"] = (
                    f"Deine Speicher-Schwelle steht auf {_schwelle}. Seit "
                    "der Zusammenfassung fällt der Score für dieselbe "
                    "Anzeige niedriger aus — die Schwelle filtert damit "
                    "schärfer als vorher, ohne dass du sie geaendert "
                    "hast. Sieh sie einmal an: "
                    "suchkriterien_setzen(min_score_schwelle=N).")
        # v1.7.119 (#1054): der Abgleich gegen das Profil laeuft bei
        # jedem Lesen — wer die Listen ansieht, sieht auch, was ihnen
        # fehlt und was darin falsch steht. Nur die Zahl und ein Satz;
        # die Vorschlaege selbst holt profil_suchbegriffe_abgleichen().
        try:
            from ..services import suchbegriff_abgleich as _ab
            _abgleich = _ab.abgleich(db)
            if _abgleich["offen"]:
                antwort["abgleich_profil"] = {
                    "offene_vorschlaege": _abgleich["offen"],
                    "zusammenfassung": _ab.kurzfassung(_abgleich),
                    "werkzeug": "profil_suchbegriffe_abgleichen()",
                }
        except Exception as _e:
            logger.debug("Abgleich in suchkriterien_anzeigen uebersprungen: %s", _e)
        return antwort

    @mcp.tool()
    def blacklist_verwalten(
        aktion: str,
        typ: str = "firma",
        wert: str = "",
        grund: str = "",
        entry_id: int = 0,
        force: bool = False,
        ausser_wenn_titel_enthaelt: list[str] = None,
    ) -> dict:
        """Verwaltet die Blacklist (Firmen und Keywords die bei der Jobsuche automatisch aussortiert werden).

        WICHTIG (#168): Die Blacklist ist NUR für harte Ausschlüsse gedacht:
        - 'firma': Firmen die IMMER ignoriert werden (z.B. Musterfirma, Zeitarbeitsfirma XY)
        - 'keyword': Begriffe die IMMER ignoriert werden (z.B. Werkstudent, Praktikum)

        Individuelle Ablehnungsgründe (zu_weit, zu_junior, etc.) gehören NICHT hierher!
        Diese werden automatisch bei stelle_einordnen() als dismiss_reason gespeichert.

        Args:
            aktion: 'hinzufuegen', 'anzeigen', 'aendern', 'deaktivieren',
                'aktivieren', 'entfernen'. v1.7.12 (#828, C33): 'aendern'
                korrigiert grund/wert/ausser_wenn_titel_enthaelt in place
                (created_at bleibt, alter Grund wandert nach grund_vorher);
                'deaktivieren' pausiert den Eintrag ohne Datenverlust —
                für "die Firma will ich erstmal wieder zulassen, aber den
                Eintrag nicht wegwerfen".
            typ: 'firma' oder 'keyword' (keine anderen Typen mehr!)
            wert: Der Blacklist-Eintrag (Firmenname oder Keyword)
            grund: Grund für den Eintrag. WICHTIG: beschreiben, was mit
                DIESER Firma passiert ist ("nie Rückmeldung auf 3
                Bewerbungen"), nicht ihre Gattung ("Beratungshaus") —
                der Grund wird bei späteren Bewertungen mitgelesen, und
                ein Kategorienurteil färbt auf unbeteiligte Firmen
                derselben Branche ab.
            entry_id: ID des Eintrags (bei aendern/deaktivieren/
                aktivieren/entfernen; steht im hinzufuegen-Result und in
                'anzeigen')
            force: True überstimmt die Warnung bei laufenden Bewerbungen
                im Interview-Stadium (#699) und trägt trotzdem ein.
            ausser_wenn_titel_enthaelt: v1.7.11 (#790/C31) — Liste von
                Begriffen, bei denen ein FIRMEN-Block NICHT greift
                (case-insensitiv im Stellentitel). Gedacht für
                Personaldienstleister und Beratungen, die quer durch alle
                Fachgebiete ausschreiben: die Firma bleibt grundsätzlich
                geblockt, die fachlich passenden Rollen kommen trotzdem
                durch. Beispiel: ausser_wenn_titel_enthaelt=['PLM', 'PDM'].
                Wirkt auch retroaktiv in blacklist_anwenden().
        """
        if aktion == "hinzufuegen":
            # Validate type (#168)
            if typ not in ("firma", "keyword"):
                return {
                    "fehler": f"Ungültiger Typ '{typ}'. Nur 'firma' oder 'keyword' erlaubt. "
                              "Ablehnungsgründe werden automatisch bei stelle_einordnen() gespeichert."
                }
            if not wert or not wert.strip():
                return {"fehler": "Kein Wert angegeben."}
            # Warn if entry looks too specific (#168)
            if len(wert) > 50:
                return {
                    "warnung": f"Der Eintrag '{wert[:50]}...' ist sehr lang. "
                               "Blacklist-Einträge sollten kurz und generisch sein "
                               "(z.B. Firmenname oder einzelnes Keyword). "
                               "Trotzdem hinzufügen? Rufe erneut auf wenn ja."
                }
            # #699: Schutz fuer laufende Bewerbungen — eine Blacklist-Firma
            # deaktiviert automatisch alle aktiven Stellen der Firma. Laeuft
            # parallel eine Bewerbung im Interview-Stadium, verliert der User
            # genau dann den Stellen-Kontext (Fit-Analyse, Beschreibung),
            # wenn er ihn am dringendsten braucht.
            if typ == "firma" and not force:
                kritische_status = (
                    "interview", "zweitgespraech", "angebot",
                    "interview_abgeschlossen",
                )
                conn = db.connect()
                pid = db.get_active_profile_id()
                betroffene = conn.execute(
                    "SELECT id, title, company, status FROM applications "
                    f"WHERE status IN ({','.join('?' * len(kritische_status))}) "
                    "AND LOWER(company) LIKE ? "
                    "AND (profile_id=? OR profile_id IS NULL)",
                    (*kritische_status, f"%{wert.strip().lower()}%", pid)
                ).fetchall()
                if betroffene:
                    details = [
                        {
                            "id": r["id"], "titel": r["title"],
                            "firma": r["company"], "status": r["status"],
                        } for r in betroffene
                    ]
                    return {
                        "status": "warnung",
                        "nachricht": (
                            f"Firma '{wert.strip()}' hat {len(betroffene)} "
                            f"laufende Bewerbung(en) im Status "
                            f"{', '.join(sorted({r['status'] for r in betroffene}))}. "
                            "Ein Blacklist-Eintrag würde die zugehörigen "
                            "Stellen deaktivieren."
                        ),
                        "betroffene_bewerbungen": details,
                        "hinweis": "Mit force=True trotzdem eintragen.",
                    }
            ausnahmen = [a.strip() for a in (ausser_wenn_titel_enthaelt or [])
                         if a and a.strip()]
            neu_id = db.add_to_blacklist(typ, wert.strip(), grund,
                                         ausser_wenn_titel_enthaelt=ausnahmen)
            result = {"status": "hinzugefuegt", "typ": typ,
                      "wert": wert.strip(), "entry_id": neu_id}
            # v1.7.12 (#828): beim Anlegen zum praezisen Grund anleiten.
            warnung = _kategorienurteil_hinweis(grund)
            if warnung:
                result["hinweis_grund"] = warnung
            # v1.7.41 (#992): der harte, maschinell erkennbare Widerspruch.
            # Ein Eintrag, der Titel mit den eigenen MUSS-Begriffen
            # wegwirft, sagt zwei Dinge gleichzeitig — das gehoert gesagt,
            # bevor der Filter still zu arbeiten beginnt.
            kollisionen = _muss_kollisionen(db, wert.strip(), typ)
            if kollisionen and not ausnahmen:
                begriffe = sorted({b for k in kollisionen
                                   for b in k["muss_begriffe"]})
                result["muss_kollisionen"] = kollisionen
                result["warnung_muss"] = (
                    f"Dieser Eintrag betrifft {len(kollisionen)} bekannte "
                    "Stelle(n), deren Titel deine MUSS-Begriffe enthält "
                    f"({', '.join(begriffe)}). Künftige Treffer dieser Art "
                    "werden ab jetzt still verworfen. Wenn das nicht "
                    "gewollt ist, setz eine Ausnahme: "
                    f"blacklist_verwalten('aendern', entry_id={neu_id}, "
                    f"ausser_wenn_titel_enthaelt={begriffe!r})."
                )
            if ausnahmen:
                result["ausser_wenn_titel_enthaelt"] = ausnahmen
                result["hinweis_ausnahme"] = (
                    "Stellen dieser Firma werden NICHT geblockt, wenn ihr "
                    f"Titel einen dieser Begriffe enthaelt: {', '.join(ausnahmen)}."
                )
            # #109: Blacklist-Eintrag löscht sofort alle Stellen des Unternehmens
            # v1.7.11 (#790): ausser denen, die unter die Ausnahme fallen
            # #992-Klasse: ueber den gemeinsamen Weg — dieselbe Regel wie der
            # Suchlauf, nur das aktive Profil, mit Protokoll (#1010).
            if typ == "firma":
                from ..services import blacklist_bestand
                dismissed = blacklist_bestand.anwenden(
                    db, dry_run=False, nur_wert=wert)["deaktiviert"]
                if dismissed:
                    result["stellen_deaktiviert"] = dismissed
                    result["hinweis"] = (
                        f"{dismissed} aktive Stelle(n) von '{wert.strip()}' "
                        "wurden automatisch deaktiviert."
                        + (" Stellen mit den Ausnahme-Begriffen im Titel "
                           "blieben aktiv." if ausnahmen else "")
                    )
            return result
        elif aktion == "entfernen":
            if entry_id:
                ok = db.remove_blacklist_entry(entry_id)
                return {"status": "entfernt" if ok else "nicht_gefunden",
                        "hinweis": ("Loeschen verwirft Grund, Historie und "
                                    "Titel-Ausnahmen. 'deaktivieren' behält "
                                    "alles und lässt sich rückgängig machen.")}
            return {"fehler": "entry_id ist erforderlich zum Entfernen."}
        elif aktion == "aendern":
            # v1.7.12 (#828, C33): in place aendern statt loeschen+neu —
            # created_at und Ausnahmen bleiben, der alte Grund wandert nach
            # grund_vorher.
            if not entry_id:
                return {"fehler": "entry_id ist erforderlich zum Aendern. "
                                  "IDs zeigt blacklist_verwalten('anzeigen')."}
            neu = db.update_blacklist_entry(
                entry_id,
                wert=wert.strip() if wert and wert.strip() else None,
                grund=grund if grund else None,
                ausser_wenn_titel_enthaelt=(
                    [a.strip() for a in ausser_wenn_titel_enthaelt
                     if a and a.strip()]
                    if ausser_wenn_titel_enthaelt is not None else None),
            )
            if neu is None:
                return {"status": "nicht_gefunden", "entry_id": entry_id}
            result = {"status": "geaendert", "entry_id": entry_id,
                      "eintrag": {"wert": neu.get("value"),
                                  "grund": neu.get("reason"),
                                  "grund_vorher": neu.get("grund_vorher"),
                                  "updated_at": neu.get("updated_at")}}
            warnung = _kategorienurteil_hinweis(grund)
            if warnung:
                result["hinweis_grund"] = warnung
            return result
        elif aktion in ("deaktivieren", "aktivieren"):
            if not entry_id:
                return {"fehler": f"entry_id ist erforderlich zum "
                                  f"{aktion.capitalize()}."}
            aktiv = aktion == "aktivieren"
            ok = db.set_blacklist_active(entry_id, aktiv)
            if not ok:
                return {"status": "nicht_gefunden", "entry_id": entry_id}
            result = {"status": "aktiviert" if aktiv else "deaktiviert",
                      "entry_id": entry_id}
            if not aktiv:
                result["hinweis"] = (
                    "Der Eintrag bleibt sichtbar, greift aber nicht mehr — "
                    "weder bei neuen Funden noch in blacklist_anwenden. "
                    "Bereits deaktivierte Stellen der Firma bleiben "
                    "deaktiviert; stelle_reaktivieren holt sie zurück.")
            return result
        elif aktion == "anzeigen":
            entries = db.get_blacklist(include_inactive=True)
            aktive = [e for e in entries
                      if (e.get("is_active") if e.get("is_active") is not None
                          else 1)]
            inaktive = [e for e in entries if e not in aktive]
            mit_ausnahme = [e for e in aktive
                            if e.get("ausser_wenn_titel_enthaelt")]
            res = {
                "blacklist": aktive,
                "anzahl": len(aktive),
                "hinweis": ("Aendern: blacklist_verwalten('aendern', "
                            "entry_id=<id>, grund=...). Pausieren: "
                            "'deaktivieren' statt 'entfernen' — behält "
                            "Grund und Ausnahmen.")
            }
            if inaktive:
                res["inaktiv"] = [
                    {"id": e.get("id"), "typ": e.get("type"),
                     "wert": e.get("value"), "grund": e.get("reason")}
                    for e in inaktive
                ]
                res["inaktiv_hinweis"] = (
                    f"{len(inaktive)} Einträge sind deaktiviert und greifen "
                    "NICHT. Reaktivieren: blacklist_verwalten('aktivieren', "
                    "entry_id=<id>).")
            if mit_ausnahme:
                res["mit_titel_ausnahme"] = [
                    {"wert": e.get("value"),
                     "ausser_wenn_titel_enthaelt": e["ausser_wenn_titel_enthaelt"]}
                    for e in mit_ausnahme
                ]
            return res
        return {"fehler": "Unbekannte Aktion. Nutze 'hinzufuegen', 'anzeigen', "
                          "'aendern', 'deaktivieren', 'aktivieren' oder "
                          "'entfernen'."}

    @mcp.tool()
    def blacklist_anwenden(dry_run: bool = True) -> dict:
        """Wendet die aktuelle Blacklist retroaktiv auf alle aktiven Stellen an (#559).

        Wenn die Blacklist NACH einer Jobsuche erweitert wird, bleiben Stellen
        der neuen Blacklist-Firmen weiter aktiv. Dieses Tool sortiert sie
        nachträglich aus, ohne die Suche neu starten zu müssen.

        Args:
            dry_run: True (Standard) zeigt nur die Vorschau, False führt aus.

        Returns:
            dry_run=True: {"betroffen": N, "vorschau": [...10...]}
            dry_run=False: {"deaktiviert": N, "betroffene_firmen": [...]}
        """
        bl_entries = db.get_blacklist()
        bl_firms = [e["value"] for e in bl_entries if e.get("type") == "firma"]
        bl_keywords = [e["value"] for e in bl_entries if e.get("type") == "keyword"]

        if not bl_firms and not bl_keywords:
            return {
                "status": "leer",
                "nachricht": "Blacklist ist leer. Nutze blacklist_verwalten('hinzufuegen', ...).",
            }

        # v1.7.11 (#790/C31): Titel-Ausnahmen je Firmen-Eintrag;
        # v1.7.41 (#992/C52): ueber das Nadeloehr statt eigener Fassung;
        # #992-Klasse: Suche und Ausfuehrung im gemeinsamen Dienst.
        from ..services import blacklist_bestand
        lauf = blacklist_bestand.anwenden(db, dry_run=dry_run)
        matched, verschont = lauf["treffer"], lauf["verschont"]

        if not matched:
            res = {
                "status": "kein_treffer",
                "nachricht": "Keine aktiven Stellen passen zur Blacklist. Nichts zu tun.",
            }
            if verschont:
                res["durch_ausnahme_verschont"] = verschont
            return res

        if dry_run:
            preview = [
                {
                    "hash": (m["job"].get("hash") or "")[:12],
                    "titel": m["job"].get("title"),
                    "firma": m["job"].get("company"),
                    "blacklist_typ": m["trigger"],
                    "blacklist_wert": m["wert"],
                }
                for m in matched[:10]
            ]
            res = {
                "dry_run": True,
                "betroffen": len(matched),
                "vorschau": preview,
                "hinweis": (
                    f"{len(matched)} aktive Stelle(n) würden aussortiert. "
                    "Erneut mit dry_run=False aufrufen, um sie zu deaktivieren."
                ),
            }
            # v1.7.41 (#992): die verschonten Stellen standen bisher NUR im
            # Zweig "kein Treffer" — sobald irgendeine andere Stelle passte,
            # verschwand die Auskunft darueber, was die Ausnahme gerettet
            # hat. Sichtbar ist sie damit genau dann nicht, wenn es
            # interessant wird.
            if verschont:
                res["durch_ausnahme_verschont"] = verschont
            return res

        deaktiviert = lauf["deaktiviert"]
        firmen_betroffen = lauf["firmen"]
        res = {
            "dry_run": False,
            "deaktiviert": deaktiviert,
            "betroffene_firmen": dict(sorted(firmen_betroffen.items(), key=lambda x: -x[1])[:10]),
        }
        if verschont:
            res["durch_ausnahme_verschont"] = verschont
        return res

    @mcp.tool()
    def blacklist_wirkung(limit: int = 30, nur_auffaellige: bool = False) -> dict:
        """Was wirft deine Blacklist gerade weg — und ist das noch richtig? (#992)

        Ein Filter, dessen Wirkung niemand sehen kann, lässt sich nicht
        überprüfen. Man weiss nicht, ob er richtig arbeitet, und man
        merkt nicht, wenn seine Begruendung veraltet ist. Genau das ist
        am 07.09.2026 passiert: eine fachlich passende Stelle wurde von
        einem Eintrag geblockt, dessen Begruendung aus einer Zeit stammte,
        in der von dieser Firma nur unpassende Rollen kamen.

        Dieses Werkzeug beantwortet drei Fragen auf einmal:

        1. **Welche Stellen hat die Blacklist verworfen?** Seit v1.7.41
           protokolliert PBP jede Blockade — aus dem Suchlauf, beim
           Anlegen von Hand und über Plugins.
        2. **Widerspricht ein Eintrag den eigenen Suchkriterien?** Ein
           Eintrag, der Titel mit MUSS-Begriffen wegwirft, sagt zwei
           Dinge gleichzeitig. Das ist maschinell erkennbar und steht
           deshalb ganz oben.
        3. **Ist die Begruendung noch tragfähig?** Gattungsurteile
           ("Zeitarbeit", "Consulting") beschreiben keine Firma, sondern
           eine Annahme; mit Alter wird daraus eine Vermutung mit Datum.

        Der übliche Ausweg ist nicht Loeschen, sondern eine Ausnahme:
        `blacklist_verwalten('aendern', entry_id=...,
        ausser_wenn_titel_enthaelt=['PLM'])` hält die Firma draussen und lässt die
        Fachrollen durch.

        Args:
            limit: wie viele protokollierte Blockaden gelesen werden.
            nur_auffaellige: True zeigt nur Einträge mit Befund
                (MUSS-Kollision, Gattungsurteil ohne Ausnahme, fehlende
                Begruendung).
        """
        eintraege = db.get_blacklist(include_inactive=True)
        if not eintraege:
            return leer(
                {"status": "leer", "eintraege": [], "eintraege_gesamt": 0},
                "Die Blacklist ist leer — es wird nichts weggefiltert.",
                "Firmen oder Begriffe sperren: "
                "blacklist_verwalten('hinzufuegen', 'firma', '...').")

        try:
            kriterien = db.get_search_criteria() or {}
        except Exception:
            kriterien = {}
        blockaden = db.get_blacklist_blocks(limit=max(1, int(limit)))
        eintrags_befund = blacklist_regel.befund(eintraege, kriterien, blockaden)

        auffaellig = [e for e in eintrags_befund
                      if e["muss_kollisionen"]
                      or (e["gattungswoerter"] and not e["ausser_wenn_titel_enthaelt"])
                      or not e["grund"].strip()]

        letzte = [{
            "titel": b.get("titel"), "firma": b.get("firma"),
            "geblockt_durch": b.get("eintrag_wert"), "typ": b.get("typ"),
            "kontext": b.get("kontext"), "am": b.get("blockiert_am"),
            "muss_begriffe": blacklist_regel.muss_treffer(
                b.get("titel") or "", kriterien),
        } for b in blockaden]

        ergebnis = {
            "status": "ok",
            "eintraege_gesamt": len(eintraege),
            "eintraege": auffaellig if nur_auffaellige else eintrags_befund,
            "auffaellige_eintraege": len(auffaellig),
            "geblockt_protokolliert": len(blockaden),
            "geblockt_mit_muss_begriff": len([x for x in letzte
                                              if x["muss_begriffe"]]),
            "letzte_blockaden": letzte,
        }
        if not blockaden:
            ergebnis["hinweis_protokoll"] = (
                "Noch keine Blockade protokolliert. Das Protokoll beginnt "
                "mit v1.7.41 — ältere Blockaden sind nicht rekonstruierbar, "
                "weil sie nie irgendwo standen. Nach dem nächsten Suchlauf "
                "steht hier, was der Filter tatsächlich wegwirft."
            )
        # Die Zahl oben ist Protokoll, also Vergangenheit. Gewarnt wird
        # nur ueber das, was HEUTE noch blockt — sonst ermahnt PBP jemanden
        # fuer ein Problem, das er schon geloest hat.
        offen = sum(len(e["muss_kollisionen"]) for e in eintrags_befund)
        behoben = sum(e.get("muss_kollisionen_behoben", 0)
                      for e in eintrags_befund)
        ergebnis["muss_kollisionen_offen"] = offen
        if offen:
            ergebnis["warnung"] = (
                f"{offen} verworfene Stelle(n) tragen einen deiner "
                "MUSS-Begriffe im Titel und würden auch jetzt wieder "
                "verworfen. Das ist der Widerspruch aus #992 — sieh dir "
                "die betroffenen Einträge an."
            )
        elif behoben:
            ergebnis["hinweis_behoben"] = (
                f"{behoben} früher verworfene Stelle(n) mit MUSS-Begriff "
                "kämen inzwischen durch — die Ausnahme wirkt."
            )
        return ergebnis

    # === v1.7.0-beta.32 (#564): Portal-spezifische Such-Profile ===
    #
    # Wenn die Chrome-Extension auf LinkedIn/StepStone/XING sucht, soll
    # sie NICHT die naiven `keywords_muss` einsetzen — die sind fuer
    # Volltext-Filtern nach dem Scraping gebaut. LinkedIn akzeptiert z.B.
    # Phrase-Match `"PLM Architect"` nicht (0 Treffer), und 3-Buchstaben-
    # Abkuerzungen wie `PLM` matchen massenhaft Muell. Diese Tools
    # speichern erprobte Suchbegriffe pro Portal.

    @mcp.tool()
    def suchprofil_lesen(portal: str) -> dict:
        """Liefert die Suchbegriffe je Jobbörse für ein Portal (#564).

        Im Dashboard heisst das "Suchbegriffe je Jobbörse" (B70, #1087 C5) —
        nicht zu verwechseln mit den Suchkriterien (MUSS/PLUS/MINUS), die
        für alle Quellen gelten.

        Wird von der Chrome-Extension VOR jeder Suche aufgerufen, damit
        statt der naiven `keywords_muss` die portal-spezifisch erprobten
        Suchbegriffe + Filter eingesetzt werden.

        Args:
            portal: 'linkedin' | 'xing' | 'stepstone' | ...

        Rueckgabe-Struktur:
            primaere_suchen: list[{keywords, filter?, notiz?}]
            sekundaere_suchen: list[{keywords, filter?, notiz?}]
            nicht_verwenden: list[{wert, grund}]
            notizen: str
        """
        if not portal:
            return {"fehler": "portal-Parameter ist Pflicht"}
        # #1148: Lesen legt nichts an. Gibt es noch kein eigenes Profil, steht
        # hier der neutrale Start (ohne Fachbegriffe) — gespeichert wird erst
        # beim Aendern (suchprofil_aktualisieren).
        profil = db.find_portal_search_profile(portal)
        if profil is not None:
            return profil
        start = (db._LINKEDIN_START if portal.strip().lower() == "linkedin"
                 else {"primaere_suchen": [], "sekundaere_suchen": [],
                       "nicht_verwenden": [], "notizen": ""})
        # #1302: "gespeichert: false" hiess nicht "sucht ohne Begriffe" - der interne Lauf nimmt dann die MUSS-Begriffe.
        from ..services.browser_handoff import PORTALE_MIT_SUCHPROFIL_IM_LAUF
        ohne_profil = ({"interner_lauf_sucht_mit": "deinen Suchkriterien (MUSS-Begriffe), bis hier eigene Begriffe stehen"}
                       if portal.strip().lower() in PORTALE_MIT_SUCHPROFIL_IM_LAUF else {})
        return {
            **ohne_profil,
            "portal": portal.strip().lower(),
            "primaere_suchen": list(start["primaere_suchen"]),
            "sekundaere_suchen": list(start["sekundaere_suchen"]),
            "nicht_verwenden": list(start["nicht_verwenden"]),
            "notizen": start["notizen"],
            "gespeichert": False,
            "hinweis": ("Für dieses Portal gibt es noch kein eigenes Suchprofil — "
                        "das hier ist nur der Start. Eigene Begriffe: "
                        "suchprofil_aktualisieren(portal, primaere_suchen=[...])."),
        }

    @mcp.tool()
    def suchprofil_aktualisieren(
        portal: str,
        primaere_suchen: list = None,
        sekundaere_suchen: list = None,
        nicht_verwenden: list = None,
        notizen: str = None,
    ) -> dict:
        """Aktualisiert das Such-Profil eines Portals (#564).

        Nur die übergebenen Felder werden überschrieben — leer/None
        heisst „nicht aendern".

        Args:
            portal: 'linkedin' | 'xing' | 'stepstone' | ...
            primaere_suchen: Liste von Suchen, die zuerst probiert werden.
                Format: [{"keywords": "Pflegefachkraft",
                          "filter": {"branche": [...]},
                          "notiz": "treffsicher"}]
            sekundaere_suchen: Liste von Such-Fallbacks (z.B. generischere
                Begriffe, die ohne Filter Müll liefern).
            nicht_verwenden: Liste von ausgeschlossenen Suchen.
                Format: [{"wert": "Fachkraft Pflege 2. Klasse", "grund": "0 Treffer"}]
            notizen: Freitext mit Lessons.
        """
        if not portal:
            return {"fehler": "portal-Parameter ist Pflicht"}
        try:
            return db.update_portal_search_profile(
                portal,
                primaere_suchen=primaere_suchen,
                sekundaere_suchen=sekundaere_suchen,
                nicht_verwenden=nicht_verwenden,
                notizen=notizen,
            )
        except ValueError as exc:
            return {"fehler": str(exc)}

    @mcp.tool()
    def suchprofile_auflisten() -> dict:
        """Listet die Suchbegriffe je Jobbörse (Portal-Such-Profile, #564)."""
        items = db.list_portal_search_profiles()
        if not items:
            return leer(
                {"profile": [], "anzahl": 0},
                "Noch keine Suchbegriffe je Jobbörse angelegt.",
                "Auf manchen Jobbörsen (etwa LinkedIn) bringen andere "
                "Begriffe Treffer als in den Suchkriterien — ein Titel "
                "statt einer Abkürzung. Dafür gibt es je Jobbörse eigene "
                "Suchbegriffe (suchprofil_aktualisieren). Ohne Eintrag "
                "gelten die Suchkriterien.")
        return {"profile": items, "anzahl": len(items)}

    # === Ablehnungsgruende-Verwaltung (#663 C20, beta.85) ==================
    # Erweitert die hardcoded Whitelist um User-Custom-Eintraege. is_custom=1
    # + is_active=1 -> wird in stelle_einordnen zusaetzlich akzeptiert.

    @mcp.tool()
    def ablehnungsgruende_anzeigen(nur_aktiv: bool = False) -> dict:
        """Listet alle Ablehnungsgründe (Standard + Custom) mit Verwendungs-Häufigkeit (#663 C20).

        Args:
            nur_aktiv: True = nur aktive Gruende. False (Default) zeigt alle
                inkl. deaktivierte.
        """
        from ..services.ablehnungsgruende import NICHT_ABSCHALTBAR, ist_standardgrund
        rows = db.get_dismiss_reasons() or []
        items = []
        for r in rows:
            entry = {
                "id": r.get("id"),
                "label": r.get("label"),
                # #1297: ein Standardgrund ist kein eigener, auch wenn ihn ein
                # alter Bestand als eigene Zeile angelegt hat.
                "is_custom": bool(r.get("is_custom")) and not ist_standardgrund(r.get("label")),
                "abschaltbar": str(r.get("label") or "").strip().lower() not in NICHT_ABSCHALTBAR,
                "usage_count": r.get("usage_count", 0),
                "is_active": bool(r.get("is_active", 1)),
                "created_at": r.get("created_at"),
            }
            if nur_aktiv and not entry["is_active"]:
                continue
            items.append(entry)
        items.sort(key=lambda x: (-x["usage_count"], x["label"] or ""))
        return {
            "status": "ok",
            "anzahl": len(items),
            "gruende": items,
        }

    @mcp.tool()
    def ablehnungsgrund_anlegen(label: str) -> dict:
        """Legt einen neuen Custom-Ablehnungsgrund an (#663 C20).

        Wenn der Grund schon existiert (gleicher Label im Profil-Scope),
        wird das gemeldet ohne Duplikat anzulegen.

        Args:
            label: Kurzbezeichnung (z.B. 'kein_homeoffice', 'falsche_branche').
                Snake_case empfohlen, Umlaute erlaubt.
        """
        label = (label or "").strip()
        if not label:
            return {"fehler": "label ist Pflicht."}
        # Existenz-Check
        try:
            existing = next(
                (r for r in (db.get_dismiss_reasons() or []) if r.get("label") == label),
                None,
            )
            if existing:
                return {
                    "status": "bereits_vorhanden",
                    "id": existing.get("id"),
                    "label": label,
                    "is_active": bool(existing.get("is_active", 1)),
                    "hinweis": (
                        "Nutze ablehnungsgrund_aktivieren_setzen(id, True) "
                        "falls deaktiviert, oder ablehnungsgrund_umbenennen "
                        "wenn du einen ähnlichen meintest."
                    ),
                }
        except Exception:
            pass
        rid = db.add_dismiss_reason(label)
        return {
            "status": "angelegt",
            "id": rid,
            "label": label,
            "is_custom": True,
            "is_active": True,
            "hinweis": (
                "Custom-Grund ab sofort in stelle_einordnen/stellen_bulk_bewerten "
                "akzeptiert. Mit ablehnungsgrund_aktivieren_setzen(id, False) "
                "deaktivierbar."
            ),
        }

    @mcp.tool()
    def ablehnungsgruende_vereinheitlichen(dry_run: bool = True,
                                           ziele: dict = None) -> dict:
        """Führt Gruende zusammen, die sich nur in der Schreibweise
        unterscheiden (#663 C66).

        Am Bestand gemessen standen drei Gruppen doppelt — `Falsche
        Branche` neben `falsche_branche`, `Falsches System` neben
        `falsches_system`, `Dublikat` neben `duplikat`. Damit ist die
        Ablehnungs-Statistik zersplittert, und genau aus ihr ziehen
        #908 und #778 ihre Lerneffekte.

        **`ablehnungsgrund_umbenennen` reicht dafür nicht.** Es
        vergleicht gegen das alte LABEL, in den Stellen steht aber eine
        dritte Schreibweise (`falsches system`, mit Leerzeichen). Der
        Lauf hier gruppiert deshalb über einen normalisierten
        Schluessel und schreibt BEIDE Orte um.

        Zusammengefasst wird nur, was nach der Normalisierung IDENTISCH
        ist — `falsches_fachgebiet` und `falsches_system` bleiben
        getrennt. Ähnlichkeit entscheidet hier nichts.

        Args:
            dry_run: Vorgabe True — es wird nichts geschrieben. Die
                Zielschreibweise je Gruppe steht in der Antwort.
            ziele: je Gruppe eine abweichende Zielschreibweise, z.B.
                `{"falschessystem": "falsches_system"}`.
        """
        from ..services import gruende_schreibweise
        return gruende_schreibweise.vereinheitlichen(
            db, dry_run=dry_run, ziele=ziele or {})

    @mcp.tool()
    def ablehnungsgrund_umbenennen(grund_id: int, neues_label: str) -> dict:
        """Benennt einen Ablehnungsgrund um — z.B. zur Tippfehler-Korrektur (#663 C20).

        beta.92: bereits gespeicherte dismiss_reason-Werte in der jobs-Tabelle
        werden JETZT mit umgeschrieben — ein Tippfehler verschwindet damit
        komplett aus den Daten, statt als Karteileiche zurückzubleiben.
        Kollidiert das neue Label mit einem bestehenden Grund, werden beide
        zusammengeführt (Merge).

        Args:
            grund_id: ID des Grunds (aus ablehnungsgruende_anzeigen)
            neues_label: Neuer Label-Text
        """
        try:
            res = db.rename_dismiss_reason(grund_id, neues_label)
        except ValueError as exc:
            if "Standardgrund" not in str(exc):
                return {"fehler": str(exc)}
            # #1330: Standardgruende bleiben, wie sie heissen; der Weg dorthin.
            return {"fehler": str(exc), "naechster_schritt": (
                "Eigenen Grund mit ablehnungsgrund_anlegen anlegen, dann den "
                "Standardgrund mit ablehnungsgrund_aktivieren_setzen(aktiv=False) "
                "ausschalten. Bereits aussortierte Stellen behalten ihren Grund.")}
        if res.get("status") == "nicht_gefunden":
            return {"fehler": f"Kein Grund mit id={grund_id} gefunden."}
        return {
            "status": res.get("status", "umbenannt"),
            "id": grund_id,
            "neues_label": res.get("label", neues_label),
            "stellen_umgezogen": res.get("reassigned_jobs", 0),
        }

    @mcp.tool()
    def ablehnungsgrund_loeschen(grund_id: int, neu_zuordnen_zu: str = "",
                                 bestaetigung: bool = False) -> dict:
        """Löscht einen Ablehnungsgrund (#663 C20, beta.92).

        Wenn der Grund bereits Stellen zugeordnet ist (jobs.dismiss_reason),
        MUSS `neu_zuordnen_zu` einen anderen Grund nennen — diese Stellen
        werden dann darauf umgehängt, damit keine Stelle ohne gültigen
        Grund zurückbleibt. Ohne Verwendung wird direkt gelöscht.

        Args:
            grund_id: ID des Grunds (aus ablehnungsgruende_anzeigen)
            neu_zuordnen_zu: Label des Ziel-Grunds für betroffene Stellen
                (z.B. 'sonstiges'). Pflicht, wenn der Grund verwendet wird.
            bestaetigung: True löscht. Ohne kommt eine Vorschau mit der
                Zahl der betroffenen Stellen (H27, #1087 G7).
        """
        from ..services.ablehnungsgruende import ist_standardgrund
        if not bestaetigung:
            con = db.connect()
            row = con.execute("SELECT label FROM dismiss_reasons WHERE id=?",
                              (grund_id,)).fetchone()
            if not row:
                return {"fehler": f"Kein Grund mit id={grund_id} gefunden."}
            if ist_standardgrund(row["label"]):
                # #1297: ein Standardgrund wird abgeschaltet statt geloescht und
                # bleibt aus - auch nach einem Neustart. Der Bestand bleibt.
                return {"status": "vorschau", "id": grund_id, "label": row["label"],
                        **db.dismiss_reason_bestand(row["label"]),
                        "hinweis": ("Standardgrund: wird abgeschaltet, nicht gelöscht, und "
                                    "bleibt aus. Bisherige Aussortierungen bleiben. Zum "
                                    "Abschalten erneut mit bestaetigung=True.")}
            n = con.execute("SELECT COUNT(*) FROM jobs WHERE dismiss_reason=?",
                            (row["label"],)).fetchone()[0]
            vorschau = {"status": "vorschau", "id": grund_id,
                        "label": row["label"], "betroffene_stellen": n,
                        "hinweis": ("Noch nichts gelöscht. Zum Loeschen "
                                    "erneut mit bestaetigung=True aufrufen.")}
            if n and not neu_zuordnen_zu:
                vorschau["hinweis"] = (
                    f"{n} Stelle(n) tragen diesen Grund — nenne mit "
                    "neu_zuordnen_zu einen anderen, dann erneut mit "
                    "bestaetigung=True.")
            return vorschau
        try:
            res = db.delete_dismiss_reason(grund_id, neu_zuordnen_zu or None)
        except ValueError as exc:
            return {"fehler": str(exc)}
        if res.get("status") == "nicht_gefunden":
            return {"fehler": f"Kein Grund mit id={grund_id} gefunden."}
        if res.get("status") == "abgeschaltet":
            return {"status": "abgeschaltet", "id": grund_id, "label": res.get("label"),
                    "hinweis": ("Standardgrund abgeschaltet; er steht in keiner Liste "
                                "mehr und entsteht nicht neu.")}
        return {
            "status": "geloescht",
            "id": grund_id,
            "label": res.get("label"),
            "stellen_umgezogen": res.get("reassigned_jobs", 0),
            "neu_zugeordnet_zu": res.get("reassigned_to"),
        }

    @mcp.tool()
    def ablehnungsgrund_aktivieren_setzen(grund_id: int, aktiv: bool) -> dict:
        """Aktiviert/Deaktiviert einen Ablehnungsgrund (#663 C20).

        Gilt auch für Standardgründe (#1297). Ein abgeschalteter Grund
        wird beim Aussortieren abgewiesen und steht in keiner Liste mehr;
        bisherige Aussortierungen und Statistik bleiben.

        Args:
            grund_id: ID des Grunds
            aktiv: True = aktivieren, False = deaktivieren
        """
        try:
            changed = db.set_dismiss_reason_active(grund_id, bool(aktiv))
        except ValueError as exc:
            return {"fehler": str(exc)}
        if not changed:
            return {"fehler": f"Kein Grund mit id={grund_id} gefunden."}
        antwort = {
            "status": "aktualisiert",
            "id": grund_id,
            "is_active": bool(aktiv),
        }
        if not aktiv:
            # #1297 Punkt 7: was den Grund traegt, bleibt - der Mensch sieht es.
            row = db.connect().execute("SELECT label FROM dismiss_reasons WHERE id=?",
                                       (grund_id,)).fetchone()
            bestand = db.dismiss_reason_bestand(row["label"]) if row else {}
            antwort["bestand"] = bestand
            if bestand.get("davon_automatisch"):
                antwort["hinweis"] = (
                    f"{bestand['davon_automatisch']} Stelle(n) hat die Automatik mit diesem "
                    "Grund aussortiert. Zurückholen: aussortier_protokoll(zeitfenster='alle', "
                    "herkunft='automatik') zeigt sie, stelle_reaktivieren holt eine zurück.")
        return antwort

    @mcp.tool()
    def ablehnungsgruende_wiederherstellen(bestaetigung: bool = False) -> dict:
        """Holt alle Standard-Ablehnungsgründe zurück: fehlende anlegen, abgeschaltete einschalten (#1323).

        Ohne bestaetigung nur die Vorschau. Abgeschaltet hat sie der Mensch
        bewusst: Vorschau zeigen, erst nach seinem Ja ausführen. Eigene
        Gründe bleiben unverändert.

        Args:
            bestaetigung: True führt aus.
        """
        from ..services.ablehnungsgruende import standardgruende_wiederherstellen
        return standardgruende_wiederherstellen(db, bestaetigt=bool(bestaetigung))

    @mcp.tool()
    def stellen_filter_verwalten(
        aktion: str = "anzeigen",
        name: str = "",
        art: str = "",
        gruende: list[str] = None,
        dry_run: bool = True,
        min_score: int = None,
        max_score: int = None,
        min_alter_tage: int = None,
        max_alter_tage: int = None,
        quelle: str = "",
        firma: str = "",
        titel_enthaelt: list[str] = None,
        titel_enthaelt_nicht: list[str] = None,
        beschreibung_enthaelt: list[str] = None,
        beschreibung_enthaelt_nicht: list[str] = None,
        sprache: list[str] = None,
    ) -> dict:
        """Eigene Filter benannt speichern: als Ansicht (nur filtern) oder als Regel (neue Treffer aussortieren) (#1307).

        Die Bedingungen sind dieselben wie bei stellen_bulk_bewerten (alle
        mit UND verknüpft) und dieselbe Prüfung. Eine REGEL sortiert ab dem
        Anlegen passende NEUE Treffer nach jeder Suche und nach jeder
        Browser-Übernahme aus — beim Anlegen selbst nichts: die Antwort
        zeigt, was sie heute treffen würde; den Bestand nimmt
        aktion='anwenden' mit dry_run=False. Zurückgeholte Stellen, Stellen
        mit gelesener Bewertung (empfohlen/bedingt) und Stellen mit Bewerbung
        sortiert eine Regel nie aus; eine Stelle mit unbekannter Sprache
        trifft eine Sprach-Regel nie.

        Beispiel englische Anzeigen (#1308): erst einen eigenen Grund
        anlegen lassen (ablehnungsgrund_anlegen('englischsprachig')), dann
        stellen_filter_verwalten(aktion='anlegen', art='regel',
        name='Englische Anzeigen', sprache=['en'],
        gruende=['englischsprachig']).

        Args:
            aktion: 'anzeigen' (Vorgabe), 'anlegen', 'testen', 'anwenden'
                (Regel auf den Bestand), 'aktivieren', 'deaktivieren',
                'loeschen'.
            name: Name oder Kennung des Filters.
            art: beim Anlegen 'ansicht' oder 'regel'.
            gruende: nur für 'regel': Gründe NUR aus der Liste, nie erfinden.
            dry_run: 'anwenden'/'loeschen': True = nur Vorschau.
            min_score: Punkte mindestens.
            max_score: Punkte höchstens.
            min_alter_tage: Tage seit Fund mindestens.
            max_alter_tage: Tage seit Fund höchstens.
            quelle: Quelle, z. B. 'stepstone'.
            firma: Teil des Firmennamens.
            titel_enthaelt: Titel enthält ALLE.
            titel_enthaelt_nicht: Titel enthält KEINEN.
            beschreibung_enthaelt: Anzeige enthält ALLE.
            beschreibung_enthaelt_nicht: Anzeige enthält KEINEN.
            sprache: 'de', 'en', 'gemischt', 'andere', 'unbekannt'.
        """
        from ..services import gespeicherte_filter as _gf
        bedingungen = {
            "min_score": min_score, "max_score": max_score,
            "min_alter_tage": min_alter_tage, "max_alter_tage": max_alter_tage,
            "quelle": quelle, "firma": firma,
            "titel_enthaelt": titel_enthaelt, "titel_enthaelt_nicht": titel_enthaelt_nicht,
            "beschreibung_enthaelt": beschreibung_enthaelt,
            "beschreibung_enthaelt_nicht": beschreibung_enthaelt_nicht,
            "sprache": sprache,
        }
        return _gf.verwalten(db, aktion, name=name, art=art,
                             bedingungen={k: v for k, v in bedingungen.items() if v not in (None, "", [])},
                             gruende=gruende, dry_run=dry_run)
