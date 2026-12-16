"""Konsequenz fuer erkannte Wiedergaenger (#941, v1.7.22).

Die Erkennung aus #671 arbeitete korrekt und hatte trotzdem keine
Wirkung: die Stelle wurde erkannt, als NICHT_EMPFOHLEN markiert — und
dann als aktive Stelle angelegt. Aus Nutzersicht sah das aus, als
funktioniere die Erkennung nicht.

Der Grund war ein fehlender Zustand. Eine Stelle kannte nur `aktiv`
(voll sichtbar, gleichrangig) und `aussortiert` (weg). Jede Erkennung
musste zwischen nichts tun und ungefragt loeschen waehlen, und beide
haben sich fuer nichts tun entschieden.

Jetzt drei Ausgaenge:

* **anlegen** — der Normalfall.
* **aussortieren** — erstmalig als Wiedergaenger erkannt: wird angelegt,
  aber sofort inaktiv gesetzt, mit Belegkette. Bleibt zurueckholbar.
* **ignorieren** — dieselbe Firma-Domaenen-Kombination wurde schon
  einmal aussortiert: gar nicht erst anlegen. Das ist der Kern der
  Nutzer-Vorgabe. Es geht nicht darum, dieselbe Entscheidung noch
  einmal bestaetigen zu duerfen, sondern darum, sie nicht erneut
  vorgelegt zu bekommen.

**Reposts bleiben ausgenommen.** Die Trennlinie: "Du hast diese Art
Stelle mehrfach verworfen" rechtfertigt automatisches Handeln, "Du hast
dich hier beworben" nicht — ein Repost kann eine echte zweite Chance
sein.
"""
from __future__ import annotations

import logging
from typing import Optional

from .ablehnungsgruende import ist_konform
from .datenguete import hat_beschreibung
from .wiedergaenger import (
    _TEXTABHAENGIGE_GRUENDE,
    _domain_tokens,
    _reasons_of,
    find_wiedergaenger_pattern,
    gemeinsam_traegt,
    grund_guete,
    ist_beleg,
    normalize_company,
)

logger = logging.getLogger(__name__)

# Nur diese Gruende rechtfertigen eine Entscheidung OHNE Rueckfrage.
# Es sind die echten Eignungs-Urteile des Nutzers. Bewusst NICHT dabei:
#
# * `bewerbung_erstellt`, `profil_match_negativ`, `firma_blacklisted`
#   und die uebrigen System-Gruende — sie sind Buchhaltung, kein Urteil.
#   `bewerbung_erstellt` ist sogar das GEGENTEIL: die Stelle wurde
#   geschlossen, WEIL sich der Nutzer beworben hat. Live gemessen kam
#   dieser Grund 23x zusammen und haette die aehnlichsten (also besten)
#   Stellen unterdrueckt.
# * `duplikat` und `bereits_beworben` — Buchhaltung, keine Aussage
#   ueber fachliche Passung.
# * `sonstiges` — sagt per Definition nicht, woran es lag.
AUTOMATIK_GRUENDE = frozenset({
    "zu_weit_entfernt", "gehalt_zu_niedrig", "falsches_fachgebiet",
    "falsches_system", "falsche_branche", "zu_junior", "zu_senior",
    "unpassendes_arbeitsmodell", "firma_uninteressant", "zeitarbeit",
    "befristet", "kein_hochschulabschluss",
})

# v1.7.80 (#1020): Welche Gruende sich FIRMENUEBERGREIFEND uebertragen
# lassen — also in Stufe 1b, wo nur der Titel verbindet.
#
# `zu_weit_entfernt`, `gehalt_zu_niedrig` und `firma_uninteressant`
# gehoeren nicht dazu. Sie sind Eigenschaften der EINZELNEN Anzeige,
# nicht des Berufsbilds: zwei Stellen mit identischem Titel koennen
# 5 km und 500 km entfernt liegen. Gemeldet wurde eine Stelle in 9,2 km,
# die als "zu weit entfernt" aussortiert wurde — bei einem Wunschwert
# von 20 km, und die Zahl stand in derselben Datenbankzeile wie das
# Urteil.
#
# Damals (v1.7.80) stand die Regel im Projekt schon zweimal, und der
# Aussortier-Pfad ist an beiden vorbeigelaufen (seit #1250 ist diese Menge
# ENGER als beide, siehe unten):
#
#   wiedergaenger.py       `FACHLICHE_KO_GRUENDE` (seit #1234 dort, vorher
#                          lokal in tools/jobs.py) — "Gehalt/Entfernung
#                          koennen sich aendern, taugen nicht als k.o."
#   wiedergaenger.py       `_TEXTABHAENGIGE_GRUENDE` — "firma_uninteressant
#                          und zu_weit_entfernt sind ohnehin keine
#                          Aussagen ueber den Text."
#
# Der Aussortier-Pfad ist dabei der folgenreichere von dreien: die
# Empfehlung sagt nur "nicht empfohlen", die Automatik laesst die Stelle
# verschwinden. Siebzehnter Fall desselben Musters (#963 zuerst).
#
# Am Bestand gemessen: ueber eine Stichprobe von 400 aussortierten
# Stellen greift das Titel-Muster bei 241 — **108 davon (45 %) auf einem
# Grund, der nichts ueber die Art der Stelle sagt**, 20 davon
# `zu_weit_entfernt` bei Stellen INNERHALB des Wunschwerts. Ein
# einzelner generischer Titel trug dabei 86 Belege.
#
# In Stufe 1 (GLEICHE Firma) bleiben alle drei erlaubt — dort ist der
# Bezug gegeben: derselbe Arbeitgeber am selben Ort ist beim naechsten
# Mal wieder gleich weit weg.
#
# #1250 (19.10.2026): auch die uebrigen Gruende ausser Fachgebiet und
# Branche sind Eigenschaften der EINZELNEN Anzeige und wandern nicht ueber
# ein gemeinsames Titelwort. Belegt: eine unbefristete Anzeige ("Ab sofort,
# in Vollzeit") wurde `befristet`, weil 13 andere Stellen mit dem Titelwort
# "data" befristet waren; eine Stelle im SAP-Umfeld wurde `falsches_system`
# ueber das Wort "mdm" - ohne dass ihr Anzeigentext geladen war. Vertrag
# (`befristet`, `zeitarbeit`), System, Stufe (`zu_junior`, `zu_senior`),
# Abschluss und Arbeitsmodell stehen in der Anzeige, nicht im Berufsbild.
# Die Vorgabe des Issues: firmenuebergreifend vererben nur
# `falsches_fachgebiet` und `falsche_branche`.
#
# `automatik_uebertragungen_pruefen` liest diese Menge: Aussortierungen
# "nach Fachgebiet" auf einem anderen Grund findet es als
# `grund_nicht_uebertragbar` und holt sie auf Wunsch zurueck.
UEBERTRAGBARE_GRUENDE = frozenset({
    "falsches_fachgebiet", "falsche_branche",
})

#: Gruende, gegen die ein gemessenes Feld ANTRITT. Liegt die Zahl vor
#: und widerspricht sie dem uebertragenen Urteil, gewinnt die Zahl.
MESSBARE_GRUENDE = frozenset({"zu_weit_entfernt", "gehalt_zu_niedrig"})

#: #1310: Gruende, gegen die das MUSS-Tor ANTRITT. Traegt die Stelle einen
#: Pflichtbegriff des aktuellen Profils, ist sie nicht das falsche
#: Fachgebiet - das Tor schlaegt das Muster, wie die Zahl in #1020.
#:
#: #1395 (1.9.0-beta.2): ALLE Gruende, die nur der Anzeigentext belegen kann
#: (`_TEXTABHAENGIGE_GRUENDE`: Fachgebiet, System, junior, senior,
#: Hochschulabschluss) - dieselbe Menge wie die Guete-Pruefung, keine zweite
#: Liste. Belegt am 25.11.2026: eine Stelle mit 7 Pflichttreffern fiel als
#: `falsches_system` ueber eine Firma, die sechsmal Teamcenter-Rollen hatte;
#: ob DIESE Anzeige das falsche System oder die falsche Stufe verlangt, sagt
#: nur ihr eigener Text, nicht der Titel einer anderen. Mit Pflichttreffer
#: setzt die Regel deshalb nur den Hinweis. Bewusst NICHT dabei: Branche
#: (kann trotz Pflichtbegriff die falsche sein, #1310), Vertrag, Ort, Gehalt,
#: Firma - sie haengen an Arbeitgeber und Ort, nicht an der Fachlichkeit.
TOR_GRUENDE = _TEXTABHAENGIGE_GRUENDE


def _handlungsgruende(job: dict) -> list:
    """Nur echte Eignungs-Urteile rechtfertigen eine Automatik.

    Live-Befund vom 19.08.2026, der diese Regel erzwungen hat: die
    bestbewertete Stelle im Bestand (Score 83, acht MUSS-Treffer) waere
    automatisch aussortiert worden, weil vier Alt-Eintraege den
    FREITEXT-Grund 'zu "hands-on"' trugen und ueber gemeinsame
    Fachtokens zusammenfielen.

    Freitext ist eine Notiz, keine Kategorie — er taugt fuer die
    Anzeige, aber nicht als Grundlage einer Entscheidung, die ohne
    Rueckfrage getroffen wird. Der Altbestand enthaelt allein 101
    verschiedene Freitext-Gruende (#913).
    """
    gruende = []
    for g in _reasons_of(job):
        if not ist_konform(g):
            continue
        # auto:-Praefix abstreifen, dann gegen die Positivliste pruefen.
        kern = g.split(":")[1] if g.startswith("auto:") and ":" in g[5:] + ":" else g
        kern = kern.strip().lower()
        if kern in AUTOMATIK_GRUENDE:
            gruende.append(kern)
    return gruende

# Ab wie vielen gleichgesinnten Aussortierungen die Automatik greift.
# Bewusst gleich dem Default aus #671 — die Automatik soll dieselbe
# Schwelle nutzen wie die Anzeige, sonst erklaert die Warnung etwas
# anderes als die Konsequenz.
AUTOMATIK_SCHWELLE = 2


def _domain_schluessel(company: str, title: str,
                       ort: Optional[str] = None) -> Optional[tuple]:
    """Firma + fachliche Titel-Tokens als vergleichbarer Schluessel.

    WICHTIG fuer die Abgrenzung der beiden Stufen: hier wird die
    Token-Menge EXAKT verglichen, waehrend der Wiedergaenger-Check aus
    #671 schon bei Ueberschneidung anschlaegt. Daraus ergibt sich die
    Arbeitsteilung:

    * identische Kombination ("PDM Spezialist" nach "PDM Berater",
      dieselbe Firma) -> **ignorieren**. Genau diese Entscheidung hat
      der Nutzer schon getroffen; sie ihm erneut vorzulegen ist die
      Stoerung, um die es im Issue geht.
    * ueberlappende, aber andere Kombination ("PLM Architect
      Teamcenter" nach "PLM Berater CAD") -> **aussortieren**. Aehnlich
      genug fuer eine Automatik, verschieden genug, um sie sichtbar in
      der eingeklappten Liste zu belassen.

    #1310: `ort` ist die Ortsangabe der Stelle; ihr Ortsname ist kein
    Fachwort und gehoert nicht in den Schluessel.
    """
    firma = normalize_company(company)
    tokens = _domain_tokens(title, orte=(ort,))
    if not firma or not tokens:
        return None
    return (firma, frozenset(tokens))


#: Gruende, die eine Eigenschaft des ORTES einer Anzeige beschreiben —
#: nicht der Firma und nicht des Titels (#1036). Sie wandern nur zu einer
#: Anzeige am selben Ort.
ORTSGEBUNDENE_GRUENDE = frozenset({"zu_weit_entfernt"})


def _ort(job: dict) -> str:
    """Vergleichsschluessel fuer den Ort — derselbe Normalisierer wie beim
    Geocoding (#965), kleingeschrieben. Leer heisst: unbekannt."""
    from .geocoding_service import normalisiere_ort

    return (normalisiere_ort(job.get("location") or "") or "").strip().lower()


def _nur_ortsgebunden(job: dict) -> bool:
    gruende = set(_handlungsgruende(job))
    return bool(gruende) and gruende <= ORTSGEBUNDENE_GRUENDE


def _anderer_ort(ort_a: str, ort_b: str) -> bool:
    """Nur zwei BEKANNTE, verschiedene Orte sind ein Beleg dagegen.

    Ein fehlender Ort ist nicht "anderswo" — dieselbe Regel wie bei der
    fehlenden Entfernung in #1020: "Unbekannt ist nicht innerhalb" (#989).
    Fehlt die Angabe, bleibt es beim bisherigen Verhalten.
    """
    return bool(ort_a) and bool(ort_b) and ort_a != ort_b


#: Markiert in den Stufe-2-Schluesseln "irgendwo mit bekanntem Ort
#: aussortiert" — fuer eine neue Anzeige OHNE Ortsangabe.
_ORT_BEKANNT = ""


def bereits_aussortierte_schluessel(dismissed: list) -> set:
    """Alle Firma-Domaenen-Kombinationen, die schon einmal weg waren.

    v1.7.99 (#1036): war "zu weit entfernt" der EINZIGE Grund und steht ein
    Ort dabei, gehoert der Ort mit in den Schluessel. Vorher verwarf Stufe 2
    dieselbe Stelle an einem nahen Standort still — ohne Eintrag und ohne
    Rueckholweg, weil `ignorieren` gar nichts speichert.
    """
    schluessel = set()
    for j in dismissed or []:
        if not _handlungsgruende(j):
            continue
        if not ist_beleg(j):  # #1395: die Automatik belegt sich nicht selbst
            continue
        if not _belastbar(j):  # #1395: ein schwaches Urteil ignoriert nichts still
            continue
        k = _domain_schluessel(j.get("company"), j.get("title"),
                               j.get("location"))
        if not k:
            continue
        ort = _ort(j) if _nur_ortsgebunden(j) else ""
        if ort:
            schluessel.add(k + (ort,))
            schluessel.add(k + (_ORT_BEKANNT,))
        else:
            schluessel.add(k)
    return schluessel


def _stufe2_trifft(job: dict, k: Optional[tuple], bekannte: set) -> bool:
    if not k:
        return False
    if k in bekannte:
        return True
    return (k + (_ort(job) or _ORT_BEKANNT,)) in bekannte


def _stufe2_gruende(dismissed: list, k: tuple) -> list:
    """Die Urteile hinter einem Stufe-2-Schluessel (#1334) - fuer die
    Schutzpruefungen, bevor eine Stelle still ignoriert wird."""
    gruende: list = []
    for j in dismissed or []:
        if not ist_beleg(j):
            continue
        kj = _domain_schluessel(j.get("company"), j.get("title"), j.get("location"))
        if kj != k[:2]:
            continue
        for g in _handlungsgruende(j):
            if g not in gruende:
                gruende.append(g)
    return gruende


def _belege_fuer_ort(dismissed: list, job: dict) -> list:
    """Stufe 1: ein Beleg, dessen EINZIGES Urteil am Ort haengt, zaehlt
    nicht fuer eine Anzeige an einem anderen, bekannten Ort.

    Gefiltert wird VOR dem Muster, nicht danach — so zaehlt
    `find_wiedergaenger_pattern` die Schwelle ueber genau die Belege, die
    etwas ueber diese Anzeige sagen, statt dass hinterher eine zweite
    Zaehlung mit eigenen Regeln entsteht (#963).
    """
    ort = _ort(job)
    return [j for j in dismissed or []
            if not (_nur_ortsgebunden(j) and _anderer_ort(_ort(j), ort))]


def _ortsgrund_belegt(job: dict, firma: str, grund: str, belege: list) -> bool:
    """Doppelter Boden fuer Belege mit MEHREREN Gruenden: steht ein
    ortsgebundener Grund oben, muessen genug Belege gelten, die nicht an
    einem anderen bekannten Ort liegen. Schraenkt nur zusaetzlich ein."""
    if grund not in ORTSGEBUNDENE_GRUENDE:
        return True
    ort = _ort(job)
    norm = normalize_company(firma)
    treffer = sum(
        1 for j in belege
        if normalize_company(j.get("company")) == norm
        and grund in set(_handlungsgruende(j))
        and not _anderer_ort(_ort(j), ort))
    return treffer >= AUTOMATIK_SCHWELLE


# Firmenuebergreifend wird BEWUSST spaeter gehandelt als firmenbezogen.
# "Dieselbe Firma zweimal" ist ein enger Beleg; "dieselbe Fachrichtung
# irgendwo dreimal" ist eine Aussage ueber ein ganzes Feld und darf
# nicht bei zwei Zufaellen zuschlagen.
TITEL_SCHWELLE = 3


def find_titel_muster(db, title: str, dismissed: Optional[list] = None,
                      *, schwellwert: int = TITEL_SCHWELLE,
                      target_hash: Optional[str] = None,
                      ort: Optional[str] = None) -> Optional[dict]:
    """Wiedergaenger ueber Titel und Fachgebiet, unabhaengig von der Firma.

    Der firmenbezogene Check aus #671 uebersieht den Fall, dass dieselbe
    Art Stelle bei wechselnden Anbietern auftaucht — Regressionsfall aus
    #941: ein CRM-Titel wurde dreimal aussortiert ("falsche Branche",
    "falsches_fachgebiet", "duplikat"), tauchte beim naechsten Lauf bei
    einem anderen Anbieter wieder auf und wurde nicht erkannt.

    Verlangt wird eine gemeinsame Fach-Token-Schnittmenge ueber ALLE
    Belege — ein einzelnes geteiltes Allerweltswort genuegt nicht.

    v1.7.80 (#1020): und es zaehlen nur Gruende aus
    `UEBERTRAGBARE_GRUENDE`. Eine Entfernung, ein Gehalt oder ein Urteil
    ueber die Firma sagen nichts ueber eine ANDERE Firma mit aehnlichem
    Titel.

    #1310: ein Ortsname ist kein Fachgebiet. `ort` ist die Ortsangabe der
    neuen Stelle; bei jedem Beleg zaehlt sein eigenes Ortsfeld.
    """
    tokens = _domain_tokens(title, orte=(ort,))
    if not tokens:
        return None
    if dismissed is None:
        dismissed = _lade(db)

    nach_grund: dict = {}
    for j in dismissed or []:
        if target_hash and j.get("hash") == target_hash:
            continue
        # #1020: firmenuebergreifend zaehlen nur Gruende, die die ART
        # der Stelle beschreiben. Die Filterung sitzt HIER und nicht
        # beim Aufrufer — sonst haette der naechste Aufrufer sie wieder
        # nicht (dieselbe Bauform, um die es in diesem Issue geht).
        gruende = [g for g in _handlungsgruende(j)
                   if g in UEBERTRAGBARE_GRUENDE]
        if not gruende:
            continue
        if not ist_beleg(j):  # #1395
            continue
        gemeinsam = tokens & _domain_tokens(j.get("title"),
                                            orte=(j.get("location"),))
        # #1485: ein allgemeines Wort allein ("data", "it", "gn") ist kein
        # gemeinsames Fachgebiet - ein solcher Beleg zaehlt nicht mit.
        if not gemeinsam_traegt(gemeinsam):
            continue
        belastbar = _belastbar(j)
        for g in gruende:
            eintrag = nach_grund.setdefault(g, {"anzahl": 0, "tokens": None,
                                                "beispiele": [], "belegt": 0})
            eintrag["anzahl"] += 1
            eintrag["belegt"] += 1 if belastbar else 0
            eintrag["tokens"] = (gemeinsam if eintrag["tokens"] is None
                                 else eintrag["tokens"] & gemeinsam)
            if len(eintrag["beispiele"]) < 3:
                eintrag["beispiele"].append(j.get("title"))

    for grund, e in sorted(nach_grund.items(), key=lambda x: -x[1]["anzahl"]):
        # Die Schnittmenge muss ueber alle Belege bestehen bleiben,
        # sonst war es dreimal etwas anderes.
        # #1485: auch die Schnittmenge ueber ALLE Belege muss ein
        # Fachgebiet benennen; sie kann auf ein breites Wort schrumpfen.
        if e["anzahl"] >= schwellwert and gemeinsam_traegt(e["tokens"]):
            return {"top_grund": grund, "anzahl": e["anzahl"],
                    "belegt": e["belegt"],
                    "tokens": sorted(e["tokens"]), "beispiele": e["beispiele"]}
    return None


def _belastbar(job: dict) -> bool:
    """#1395: traegt dieses Urteil eine Entscheidung ohne Rueckfrage?

    Dieselbe Frage wie die Gewichtung im Muster (`grund_guete`, #966): ein
    Urteil an einem Anzeigen-Rumpf unter 200 Zeichen oder auf einem
    geschaetzten Gehalt ist "schwach". Schwache Urteile duerfen einen
    Hinweis setzen, aber nicht entscheiden - sechs halbe Belege sind keine
    drei ganzen (Fall 25.11.2026: 6 Anzeigen mit 79 bis 138 Zeichen).
    Fehlt die Laenge ganz, ist die Grundlage unbekannt, nicht schwach (#989).
    """
    return grund_guete(job)[0] == "belegt"


#: #1395: Hinweis, wenn nur schwache Urteile hinter einem Muster stehen.
SCHWACH_HINWEIS = (
    "Gleicht früher aussortierten Stellen ({grund}), aber nur {belegt} der "
    "{anzahl} früheren Entscheidungen stützen sich auf einen vollständigen Anzeigentext — "
    "das reicht für einen Hinweis, nicht für ein Aussortieren.")


def _schwach(muster: dict, grund: str, belegt: int, anzahl: int) -> dict:
    return {"aktion": "anlegen", "grund": "", "beleg": "",
            "verdacht_schwach": grund,
            "hinweis": SCHWACH_HINWEIS.format(grund=grund, belegt=belegt,
                                              anzahl=anzahl),
            "muster": muster}


def ist_sammelanbieter(firma: Optional[str]) -> bool:
    """#1395: ist der "Firmenname" eine Jobboerse, Projektboerse oder ein
    Personaldienstleister aus den PBP-Quellen - also kein Arbeitgeber?

    Ueber eine Boerse laufen hunderte fremde Projekte; Anzeigen ohne
    Firmenangabe tragen dort den Portalnamen (Fall 26.11.2026: zehnmal
    "sonstiges" bei der Boerse selbst wurde zum Firmen-Wiedergaenger). Eine
    Firma, die keine ist, kann kein Firmen-Muster stiften. Massgeblich ist die
    Quellenliste (`SOURCE_REGISTRY`, Schluessel und Anzeigename) - keine
    geratene Namensregel: ein fehlender Eintrag bedeutet nur das alte
    Verhalten.
    """
    norm = normalize_company(firma)
    return bool(norm) and norm in _sammelanbieter_namen()


_SAMMELANBIETER: Optional[frozenset] = None


def _sammelanbieter_namen() -> frozenset:
    global _SAMMELANBIETER
    if _SAMMELANBIETER is None:
        import re as _re
        namen: set = set()
        try:
            from ..job_scraper import SOURCE_REGISTRY
        except Exception:  # pragma: no cover - die Automatik darf nie blockieren
            SOURCE_REGISTRY = {}
        for schluessel, eintrag in SOURCE_REGISTRY.items():
            kern = schluessel.replace("jobspy_", "")
            namen.add(normalize_company(kern.replace("_", " ")))
            if kern.endswith("_de"):  # "freelance_de" -> "freelance", "freelance de"
                namen.add(normalize_company(kern[:-3]))
            anzeige = _re.sub(r"\(.*?\)", " ", str(eintrag.get("name") or ""))
            namen.add(normalize_company(anzeige))
        namen.discard("")
        _SAMMELANBIETER = frozenset(namen)
    return _SAMMELANBIETER



def _zahl_widerspricht(db, job: dict, grund: str) -> str:
    """Widerspricht ein GEMESSENES Feld dem uebertragenen Urteil?

    Gibt die Begruendung zurueck, wenn ja — sonst einen leeren String.

    Der Melder hat es auf den Punkt gebracht: die Entfernung stand in
    DERSELBEN Datenbankzeile wie das Urteil "zu weit entfernt", und sie
    lag innerhalb des Wunschwerts. Ein Muster darf eine vorhandene Zahl
    nicht ueberstimmen.

    Fuer die Gehaltsseite fragt die Pruefung das Nadeloehr aus #1017
    statt die Regel ein drittes Mal zu formulieren — dort steckt auch
    schon, dass eine SCHAETZUNG nichts belegt (#827).
    """
    if grund not in MESSBARE_GRUENDE:
        return ""
    try:
        criteria = db.get_search_criteria() or {}
    except Exception:  # pragma: no cover
        return ""

    if grund == "zu_weit_entfernt":
        # v1.7.94 (#950 AK 6): dieselbe Zahl wie im Score.
        from . import entfernung as _entfernung
        dist = _entfernung.preis_km(job, criteria)
        if dist is None:
            return ""
        # v1.7.99 (#1036): dieselbe Grenze wie Score und Fit-Analyse. Hier
        # stand ein eigener Rueckfall auf den GROESSTEN Profilwert — eine
        # Ausbildungsstelle bekam die 200 km von Freelance, im Score 50.
        grenze = _entfernung.grenze_km(criteria, job.get("employment_type"))
        try:
            dist = float(dist)
        except (TypeError, ValueError):
            return ""
        if grenze and dist <= grenze:
            return (f"{dist:.1f} km liegt innerhalb deiner "
                    f"{grenze:.0f} km — die gemessene Entfernung schlägt "
                    f"das Titel-Muster.")
        return ""

    # gehalt_zu_niedrig
    from . import gehalt_vergleich as _gv

    befund = _gv.vergleich(job, criteria)
    if befund["stand"] != _gv.VERGLEICHBAR:
        return ""
    if befund["erfuellt"]:
        return (f"{befund['job_text']} erreicht deinen Wunsch "
                f"({befund['wunsch_text']}) — die belegte Zahl schlägt "
                f"das Titel-Muster.")
    return ""


def kriterien_laden(db) -> dict:
    """Die Kriterien fuer das MUSS-Tor - dieselben wie fuer den Score (#1310).

    `scoring_kriterien.fuer_scoring` ist das Nadeloehr jeder
    Score-Berechnung (mit den Alternativbezeichnungen der Pflichtbegriffe).
    EINMAL je Lauf laden (`anwenden`), nicht je Stelle (#1154). Lassen sie
    sich nicht lesen, gibt es kein Veto - das bisherige Verhalten.
    """
    try:
        from .scoring_kriterien import fuer_scoring
        return fuer_scoring(db) or {}
    except Exception as exc:  # pragma: no cover - die Automatik darf nie blockieren
        logger.debug("Kriterien fuer das MUSS-Tor nicht lesbar: %s", exc)
        return {}


#: #1310: Hinweis, wenn ein Pflichtbegriff das Muster schlaegt.
TOR_HINWEIS = (
    "Gleicht früher als {grund_text} aussortierten Stellen "
    "(gemeinsam: {gemeinsam}), trägt aber deinen Pflichtbegriff „{begriff}“ — "
    "der Pflichtbegriff schlägt das Titel-Muster.")

#: Wie der Grund im Hinweis heisst (sichtbarer Text).
_GRUND_TEXT = {
    "falsches_fachgebiet": "falsches Fachgebiet",
    "falsches_system": "falsches System",
    "zu_junior": "zu junior",
    "zu_senior": "zu senior",
    "kein_hochschulabschluss": "ohne Hochschulabschluss",
}


def _tor_widerspricht(db, job: dict, grund: str, muster: Optional[dict],
                      kriterien: Optional[dict]) -> str:
    """Oeffnet das MUSS-Tor fuer diese Stelle? Dann gilt das Muster nicht (#1310).

    Gefragt wird `muss_tor.tor_offen` - dieselbe Pruefung wie im Score
    (`calculate_score`) und in der Fit-Analyse, keine zweite Fassung. Ohne
    Pflichtbegriffe im Profil oeffnet nichts, es gibt kein Veto.
    Gibt die Begruendung zurueck, sonst einen leeren String.
    """
    if grund not in TOR_GRUENDE:
        return ""
    if kriterien is None:
        kriterien = kriterien_laden(db)
    from . import muss_tor
    treffer = muss_tor.tor_offen(job, kriterien)
    if not treffer:
        return ""
    m = muster or {}
    woerter = m.get("tokens") or m.get("domain_tokens") or []
    return TOR_HINWEIS.format(gemeinsam=", ".join(list(woerter)[:4]) or "-",
                              begriff=treffer[0],
                              grund_text=_GRUND_TEXT.get(grund, grund))


#: Hinweis fuer eine Stelle, die einem Muster gleicht, aber ohne
#: Anzeigentext gekommen ist (#1250).
OHNE_TEXT_HINWEIS = (
    "Gleicht früher aussortierten Stellen ({grund}), aber der Anzeigentext "
    "fehlt — ohne Text keine Bewertung. Erst den Text nachladen, dann entscheiden.")


def _ohne_text(job: dict, muster: dict, grund: str) -> dict:
    """#1250: ohne Anzeigentext sortiert die Automatik nicht aus.

    Ein Muster aus Titelwoertern ist ein Verdacht, kein Urteil - dieselbe
    Regel wie bei der lokalen KI (#756) und der Fit-Analyse (#180),
    gefragt ueber `datenguete.hat_beschreibung`. Belegt: eine Stelle mit
    0 Zeichen wurde ueber das Titelwort "mdm" `falsches_system`; nach dem
    Nachladen (5.252 Zeichen, SAP-Umfeld) stieg der Score von 26 auf 58.
    Die Stelle wird angelegt; der Wiedergaenger-Hinweis der Trefferliste
    (#671) zeigt das Muster weiter an.
    """
    return {"aktion": "anlegen", "grund": "", "beleg": "",
            "verdacht_ohne_text": grund,
            "hinweis": OHNE_TEXT_HINWEIS.format(grund=grund),
            "muster": muster}


def entscheide(db, job: dict, *, dismissed: Optional[list] = None,
               bekannte_schluessel: Optional[set] = None,
               ist_repost: bool = False,
               kriterien: Optional[dict] = None) -> dict:
    """Was soll mit einem frischen Treffer geschehen?

    Args:
        job: Der Rohtreffer (title, company, hash).
        dismissed: Vorab geladene aussortierte Stellen — beide Pruefungen
            brauchen sie, und ohne Preload laedt jeder Treffer den
            vollen Bestand neu.
        bekannte_schluessel: Ergebnis von
            `bereits_aussortierte_schluessel`, ebenfalls vorab.
        ist_repost: Auf diese Stelle wurde bereits beworben — dann wird
            NIE automatisch gehandelt.
        kriterien: #1310 - die Kriterien aus `kriterien_laden`, vorab
            geladen. Fehlen sie, werden sie erst geladen, wenn ein Muster
            "falsches Fachgebiet" sie braucht.

    Returns:
        dict mit `aktion` (anlegen|aussortieren|ignorieren), `grund`
        (Vokabular-konform, fuer den Lerneffekt) und `beleg` (Freitext
        fuer dismiss_note — nie ins Lern-Feld, siehe #913).
    """
    if ist_repost:
        return {"aktion": "anlegen", "grund": "", "beleg": "",
                "hinweis": "Repost — bewusst nur markiert, nicht aussortiert."}

    titel = job.get("title") or ""
    firma = job.get("company") or ""
    ort = job.get("location") or ""

    if dismissed is None:
        dismissed = _lade(db)

    # Stufe 2: schon einmal weggeworfen -> gar nicht erst zeigen.
    # v1.7.99 (#1036): ein reines Entfernungs-Urteil gilt nur fuer denselben Ort.
    if bekannte_schluessel is None:
        bekannte_schluessel = bereits_aussortierte_schluessel(dismissed)
    k = _domain_schluessel(firma, titel, ort)
    _stufe2_schutz = ""
    # #1395: eine Boerse oder ein Personaldienstleister aus den Quellen ist
    # kein Arbeitgeber - Stufe 2 und Stufe 1 (dieselbe "Firma") gelten nicht.
    sammelanbieter = ist_sammelanbieter(firma)
    if not sammelanbieter and _stufe2_trifft(job, k, bekannte_schluessel):
        # #1334: "ignorieren" speichert nichts - die Stelle ist danach
        # spurlos weg. Deshalb gelten hier VORHER dieselben Schutzpruefungen
        # wie in Stufe 1: eine gemessene Zahl (#1020) oder ein Pflichtbegriff
        # (#1310), die dem frueheren Urteil widersprechen, schlagen es.
        for _g in _stufe2_gruende(dismissed, k):
            _stufe2_schutz = (_zahl_widerspricht(db, job, _g)
                              or _tor_widerspricht(db, job, _g,
                                                   {"tokens": sorted(k[1])},
                                                   kriterien))
            if _stufe2_schutz:
                break
        if not _stufe2_schutz:
            return {
                "aktion": "ignorieren",
                "grund": "duplikat",
                "beleg": (f"Diese Firma-Fachgebiet-Kombination wurde bereits "
                          f"aussortiert ({titel[:60]})."),
            }

    # Stufe 1: erstmalig als Wiedergaenger erkannt -> aussortieren.
    # v1.7.99 (#1036): "derselbe Arbeitgeber am selben Ort" (#1020) wird
    # jetzt geprueft statt angenommen.
    belege = _belege_fuer_ort(dismissed, job)
    muster = None if sammelanbieter else find_wiedergaenger_pattern(
        db, firma, titel,
        schwellwert=AUTOMATIK_SCHWELLE,
        target_hash=job.get("hash"),
        dismissed=belege,
        ort=ort,
    )
    if muster and not _ortsgrund_belegt(
            job, firma, muster.get("top_grund") or "", belege):
        muster = None
    if muster:
        grund = muster.get("top_grund") or "sonstiges"
        anzahl = muster.get("anzahl") or AUTOMATIK_SCHWELLE
        # #1020: eine vorhandene Zahl schlaegt das Muster. In Stufe 1
        # bleiben `zu_weit_entfernt` und `gehalt_zu_niedrig` erlaubt —
        # derselbe Arbeitgeber am selben Ort ist beim naechsten Mal
        # wieder gleich weit weg. Hat sich die Zahl aber geaendert,
        # steht sie in derselben Zeile wie das Urteil.
        # #1310: ebenso schlaegt ein Pflichtbegriff "falsches Fachgebiet".
        _widerspruch = (_zahl_widerspricht(db, job, grund)
                        or _tor_widerspricht(db, job, grund, muster, kriterien))
        # #1250: in Stufe 1 (dieselbe Firma) braucht nur ein Grund, den
        # allein der Anzeigentext belegt, den Text. Entfernung, Gehalt,
        # Vertrag und Firma haengen am Arbeitgeber und am Ort (#1020, #1036).
        if (not _widerspruch and grund in _TEXTABHAENGIGE_GRUENDE
                and not hat_beschreibung(job)):
            return _ohne_text(job, muster, grund)
        # #1395: nur belegte Urteile entscheiden; schwache setzen den Hinweis.
        _belegt = anzahl - int(muster.get("schwache_urteile") or 0)
        if not _widerspruch and _belegt < AUTOMATIK_SCHWELLE:
            return _schwach(muster, grund, _belegt, anzahl)
        if not _widerspruch:
            return {
                "aktion": "aussortieren",
                "grund": grund,
                "beleg": (f"Wiedergaenger: dieselbe Firma wurde bereits "
                          f"{anzahl}x mit Grund '{grund}' aussortiert."),
                "muster": muster,
            }
        muster = None
        _stufe1_widerspruch = _widerspruch
    else:
        _stufe1_widerspruch = _stufe2_schutz

    # Stufe 1b: dieselbe Art Stelle, andere Firma (#941-Regressionsfall).
    titel_muster = find_titel_muster(db, titel, dismissed,
                                     target_hash=job.get("hash"), ort=ort)
    if titel_muster:
        grund = titel_muster.get("top_grund") or "sonstiges"
        # Doppelter Boden: nach der Filterung kann hier kein messbarer
        # Grund mehr ankommen — geprueft wird trotzdem, weil die Menge
        # sich aendern kann und die Zahl dann wieder ueberstimmt wuerde.
        # #1310: ein Pflichtbegriff des Profils schlaegt "falsches Fachgebiet".
        _widerspruch = (_zahl_widerspricht(db, job, grund)
                        or _tor_widerspricht(db, job, grund, titel_muster,
                                             kriterien))
        if _widerspruch:
            return {"aktion": "anlegen", "grund": "", "beleg": "",
                    "hinweis": _widerspruch}
        if not hat_beschreibung(job):
            return _ohne_text(job, titel_muster, grund)
        _belegt = titel_muster.get("belegt", titel_muster["anzahl"])
        if _belegt < TITEL_SCHWELLE:  # #1395
            return _schwach(titel_muster, grund, _belegt, titel_muster["anzahl"])
        return {
            "aktion": "aussortieren",
            "grund": grund,
            "beleg": (f"Wiedergänger nach Fachgebiet: "
                      f"{titel_muster['anzahl']}x mit Grund '{grund}' "
                      f"aussortiert (gemeinsam: "
                      f"{', '.join(titel_muster['tokens'][:4])})."),
            "muster": titel_muster,
        }

    return {"aktion": "anlegen", "grund": "", "beleg": "",
            **({"hinweis": _stufe1_widerspruch} if _stufe1_widerspruch
               else {})}


def _lade(db) -> list:
    """Die Belege der Automatik: die Aussortierten, ohne abgeschaltete Gruende.

    #1297: ein Grund, den der Mensch abgeschaltet hat, ist keine Grundlage
    mehr fuer eine Entscheidung ohne Rueckfrage - in keiner Stufe (1, 1b, 2),
    denn alle drei lesen diese eine Liste.
    """
    try:
        dismissed = db.get_dismissed_jobs()
    except Exception:
        return []
    from .ablehnungsgruende import abgeschaltete_gruende, belege_ohne_abgeschaltete
    return belege_ohne_abgeschaltete(dismissed, abgeschaltete_gruende(db))


def _bewerbungen_lesen(db) -> list:
    try:
        return db.get_applications()
    except Exception:  # pragma: no cover - die Automatik darf nie blockieren
        return []


def anwenden(db, jobs: list, *, beworbene_hashes: Optional[set] = None) -> dict:
    """Wendet die Automatik auf eine frische Trefferliste an.

    Gibt die zu speichernden Stellen zurueck (ignorierte fehlen, zum
    Aussortieren markierte tragen `is_active=0` samt Begruendung) sowie
    die Zaehler fuer die Abschlussmeldung.

    Die Zaehlung ist keine Kosmetik: automatisches Aussortieren ohne
    Rueckfrage hat den Preis, dass eine zu scharfe Regel niemandem
    auffaellt. Die Zahl in der Abschlussmeldung ist die Gegenmassnahme.
    """
    dismissed = _lade(db)
    schluessel = bereits_aussortierte_schluessel(dismissed)
    # #1310: einmal je Lauf, nicht je Stelle.
    kriterien = kriterien_laden(db)
    beworbene = beworbene_hashes or set()
    bewerbungen = _bewerbungen_lesen(db)
    # #1080: einmal je Lauf - frueherer Name und Kurzform aus den Firmen-
    # Eintraegen zaehlen als dieselbe Firma (None = keine Eintraege).
    from ..duplicate_detection import firmen_kanon
    kanon = firmen_kanon(db) if bewerbungen else None

    behalten: list = []
    zaehler = {"automatisch_aussortiert": 0, "ignoriert": 0,
               "wiedergaenger_ohne_text": 0}
    belege: list = []

    for job in jobs:
        # #1250: eine Stelle, die schon im Bestand liegt, entscheidet diese
        # Automatik nicht neu. `save_jobs` uebernimmt `is_active=0` ohnehin
        # nur fuer NEUE Stellen (#941) - ohne diese Zeilen zaehlte die
        # Abschlussmeldung eine Aussortierung, die nie geschah. Im Suchlauf
        # entfernt `_post_search_cleanup` vorhandene aktive Stellen schon
        # vorher; die Zeilen sichern jeden anderen Aufrufer ab.
        if job.get("hash") and db.get_job(job["hash"]):
            behalten.append(job)
            continue
        # v1.7.143 (#1126): `_repost_verdacht` wurde hier gelesen und
        # nirgends gesetzt (L11) - die Automatik kannte eine Wiederholung
        # nur bei gleichem Hash. Der Setter ist dieselbe Funktion wie im
        # Dashboard: erkennt sie die Stelle als frueher beworben, wird sie
        # gezeigt statt aussortiert.
        if (bewerbungen and job.get("hash") not in beworbene
                and not job.get("_repost_verdacht")):
            from . import bewerbungs_hinweis
            if bewerbungs_hinweis.ist_wiederholung(job, bewerbungen, kanon=kanon):
                job["_repost_verdacht"] = True
        e = entscheide(
            db, job, dismissed=dismissed, bekannte_schluessel=schluessel,
            ist_repost=bool(job.get("hash") in beworbene
                            or job.get("_repost_verdacht")),
            kriterien=kriterien,
        )
        if e["aktion"] == "ignorieren":
            zaehler["ignoriert"] += 1
            continue
        if e.get("verdacht_ohne_text"):
            zaehler["wiedergaenger_ohne_text"] += 1
        if e["aktion"] == "aussortieren":
            job["is_active"] = 0
            # #913: das Lern-Feld bekommt NUR Vokabular, der Freitext
            # geht nach dismiss_note.
            job["dismiss_reason"] = f"auto:{e['grund']}:wiedergaenger"
            job["dismiss_note"] = e["beleg"]
            job["_auto_aussortiert"] = True
            zaehler["automatisch_aussortiert"] += 1
            belege.append({"titel": job.get("title"), "grund": e["grund"]})
        behalten.append(job)

    return {"jobs": behalten, "zaehler": zaehler, "belege": belege}
