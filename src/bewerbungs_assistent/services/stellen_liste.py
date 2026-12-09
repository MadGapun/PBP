"""Filter, Sortierung und Seiten der Stellenliste — an EINER Stelle (#1030, #1032).

## Der Befund

Der Stellen-Tab lud 20 Stellen und filterte und sortierte dann diese 20.
Der Endpunkt hatte die volle Liste in der Hand, schnitt die Seite heraus
und ueberliess den Rest dem Browser ("sortiert wird im Frontend"). Beim
Melder hiess das: Suchtext "buchhaltung" 5 statt 209 Treffer, Umfang
"Vollzeit" 0 statt 59, und der Hinweis dazu lautete, die Filter seien
"strenger als noetig".

**Ein Filter, der nur auf die geladene Seite wirkt, beantwortet eine
andere Frage als die, die er stellt.** Dieselbe Klasse wie #1022 (eine
Kennzahl ueber die geladene Seite misst das Blaettern) — nur dass hier
nicht eine Zahl falsch war, sondern die Liste selbst.

## Warum auf den Server und nicht "alles laden"

Beide Wege erfuellen die Akzeptanzkriterien. Der Unterschied liegt darin,
wie viele Fassungen der Regeln es danach gibt: der Ausgeblendet-Tab laedt
schon heute alles und filtert im Browser. Filterte der Server nur die
aktiven Stellen, gaebe es eine Fassung in Python und eine in JavaScript
fuer dieselben zehn Filter — #963 zum achtzehnten Mal. Deshalb gehen
BEIDE Ansichten durch diesen Dienst, und der Browser zeigt nur noch an.

## Was hier bewusst nicht neu formuliert wird

- ob ein Gehalt belegt ist: `gehalt_vergleich.vergleich` (#1017, #827)
- ob eine Beschreibung traegt: `datenguete.hat_beschreibung` (#989)
- die Datenguete-Ordnung: `datenguete.sortierschluessel` (#989)
- der Pruefstand: kommt fertig als `job["pruefstand"]` (#948)
- der Pflichttreffer: kommt fertig als `job["muss_tor"]` (#968)
- eine gespeicherte Ansicht und die Sprache: `stellen_filter.passt` (#1307,
  #1308) - dieselbe Pruefung wie `stellen_bulk_bewerten` und die Regeln

Der Dienst liest keine Datenbank. Was er ueber den Bestand wissen muss
(beworbene Stellen, Einstellung zur Datenguete), bekommt er uebergeben —
damit bleibt er ohne Fixture pruefbar.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Callable, Iterable, Optional

from . import datenguete, gehalt_vergleich, indikatoren
from . import stellen_filter as _sf

VORGABE_SORTIERUNG = "score_desc"
SORTIERUNGEN = (
    "score_desc", "score_asc", "salary_desc", "company", "title",
    # #1032: nach dem ERSTFUND. Bewusst nicht `veroeffentlicht_am` mit
    # Rueckfall — das Datum liefert nur eine Quelle, und eine Mischung
    # stellte eine heute gefundene Stelle hinter eine von gestern, nur
    # weil die andere Quelle kein Veroeffentlichungsdatum kennt.
    "found_desc", "found_asc",
    # #1010: die Ordnung des Protokolls. Bis v1.7.92 wurde sie im Browser
    # vorsortiert und danach vom gewaehlten Kriterium ueberschrieben —
    # sie hielt nur bei gleichem Score.
    "dismissed_desc",
)
PRUEFSTAENDE = ("ungeprueft", "gesichtet", "beurteilt")
ZEITFENSTER = ("alle", "heute", "7tage", "30tage")

FILTER_VORGABE: dict = {
    "query": "",
    "source": "",
    # #1158: Vorgabe KEINE Untergrenze (None), nicht 0. Mit 0.0 verschwand jede Stelle mit negativem
    # Stand - ein Entfernungs- oder Gehaltsabzug, kein Urteil ueber die Passung - ohne dass der Mensch je
    # einen Filter gesetzt haette (gemessen: 2 von 4 aktiven Stellen). Eine Untergrenze gilt nur, wenn
    # sie ausdruecklich gesetzt ist - auch 0 und negative Werte.
    "min_score": None,
    "remote": "",
    "nur_mit_gehalt": False,
    "employment_type": "",
    "arbeitsumfang": "",
    # Vorgabe AUS: andere Aufrufer (Dashboard, Onboarding) erwarten alle
    # Stellen. Der Stellen-Tab schickt den Wert ausdruecklich mit.
    "beworbene_ausblenden": False,
    "nur_ohne_beschreibung": False,
    "pruefstand": "",
    "zeitfenster": "alle",
    # Vorgabe des DIENSTES (der Stellen-Tab schickt seit v1.7.150, #1158, ausdruecklich
    # "false", wenn der Mensch den Filter nicht gesetzt hat - die Seite startet ohne
    # Einschraenkung). v1.7.117 (#1052): Vorgabe AN — eine Stelle, deren Rahmen BELEGT
    # nicht passt, kommt fuer diesen Menschen nicht in Frage
    # (Nutzerantwort 15.09.2026). Die Lehre aus #1008 gilt trotzdem und
    # sogar staerker: der Filter steht sichtbar da und nennt seine Zahl
    # (`rahmen_verborgen`).
    # 1.9.0 (#1360): bleibt AN, weil der Stellen-Tab nur das ABSCHALTEN sendet
    # (JobsPage: ein fehlender Parameter heisst "wie vorgegeben"); der Tab
    # oeffnet seit #1158 mit beiden Schaltern AUS, er setzt also keinen Filter.
    "rahmen_ausblenden": True,
    # v1.7.127 (#1082): die Score-Schwelle aus den Einstellungen. Bis
    # hierher versprach die Einstellung "blendet in der Liste aus", und
    # der Stellen-Tab wandte sie nie an — nur die MCP-Liste. Vorgabe AN,
    # weil der Mensch sie eingestellt hat; sichtbar mit Zahl
    # (`schwelle_verborgen`) und mit einem Klick aus (#1008).
    # 1.9.0 (#1116, #1360): bleibt AN aus demselben Grund; der Tab oeffnet mit
    # dem Schalter AUS, und `sortieren` stellt diese Stellen ans Ende.
    "schwelle_ausblenden": True,
    # #1308: Sprachen der Anzeige (leer = alle). #1307: die Bedingungen einer
    # gespeicherten Ansicht (der Endpunkt loest Name/Kennung auf).
    "sprache": (),
    "ansicht": None,
}

_UMFANG_BEIDES = "beides"
_WAHR = {"1", "true", "ja", "yes", "on"}


class UngueltigerParameter(ValueError):
    """Ein Wert, den die Liste nicht kennt — benannt statt ignoriert (#988)."""

    def __init__(self, feld: str, wert, erlaubt: Iterable[str]):
        self.feld = feld
        self.wert = wert
        self.erlaubt = list(erlaubt)
        super().__init__(
            f"'{wert}' ist fuer '{feld}' nicht möglich. Moeglich: "
            + ", ".join(self.erlaubt))


def _zahl(wert) -> float:
    try:
        return float(wert or 0)
    except (TypeError, ValueError):
        return 0.0


def _wahr(wert) -> bool:
    if isinstance(wert, bool):
        return wert
    return str(wert or "").strip().lower() in _WAHR


def filter_lesen(roh: Optional[dict]) -> dict:
    """Macht aus Anfrage-Parametern einen gueltigen Filter.

    Ein unbekannter Wert wird ABGEWIESEN. Ihn still zu ignorieren waere
    #988: eine Auswahl, der man glaubt, die aber nichts bewirkt.
    """
    roh = roh or {}
    f = dict(FILTER_VORGABE)
    for feld in ("query", "source", "remote", "employment_type",
                 "arbeitsumfang", "pruefstand", "zeitfenster"):
        if roh.get(feld) is not None:
            f[feld] = str(roh[feld]).strip()
    for feld in ("nur_mit_gehalt", "beworbene_ausblenden",
                 "nur_ohne_beschreibung", "rahmen_ausblenden",
                 "schwelle_ausblenden"):
        if roh.get(feld) is not None:
            f[feld] = _wahr(roh[feld])
    if roh.get("min_score") not in (None, ""):
        try:
            f["min_score"] = float(roh["min_score"])
        except (TypeError, ValueError):
            raise UngueltigerParameter("min_score", roh["min_score"],
                                       ["eine Zahl"]) from None
        # "nan" liesse alles durch, "inf" verbaerge alles - beides ist keine Untergrenze (#1158).
        if not math.isfinite(f["min_score"]):
            raise UngueltigerParameter("min_score", roh["min_score"],
                                       ["eine endliche Zahl"])
    if f["pruefstand"] and f["pruefstand"] not in PRUEFSTAENDE:
        raise UngueltigerParameter("pruefstand", f["pruefstand"], PRUEFSTAENDE)
    if roh.get("sprache") not in (None, "", [], ()):
        werte = roh["sprache"]
        if isinstance(werte, str):
            werte = werte.split(",")
        try:
            f["sprache"] = tuple(_sf.bedingungen_lesen({"sprache": list(werte)}).get("sprache", ()))
        except _sf.UngueltigeBedingung:
            from .sprache import SPRACHEN
            raise UngueltigerParameter("sprache", roh["sprache"], SPRACHEN) from None
    if roh.get("ansicht"):
        try:
            f["ansicht"] = _sf.bedingungen_lesen(roh["ansicht"]) or None
        except _sf.UngueltigeBedingung as fehler:
            raise UngueltigerParameter("ansicht", str(fehler), _sf.BEDINGUNGEN) from None
    if not f["zeitfenster"]:
        f["zeitfenster"] = "alle"
    if f["zeitfenster"] not in ZEITFENSTER:
        raise UngueltigerParameter("zeitfenster", f["zeitfenster"], ZEITFENSTER)
    return f


def ist_listenanfrage(roh: Optional[dict], sort: str = "") -> bool:
    """Wurde irgendetwas verlangt, das ueber "gib mir alles" hinausgeht?"""
    if sort:
        return True
    try:
        return filter_lesen(roh) != FILTER_VORGABE
    except UngueltigerParameter:
        return True  # der Fehler soll beim Aufbereiten benannt werden


def hat_belegtes_gehalt(job: dict) -> bool:
    """#1030 Nebenbefund: "nur mit Gehalt" zaehlte Schaetzungen mit.

    Beim Melder galten 1.169 von 1.174 Stellen als "mit Gehalt", eine
    Angabe aus der Anzeige hatten 124 — der Filter blendete praktisch
    nichts aus. Die Unterscheidung kennt `gehalt_vergleich` seit #1017;
    ohne Wunschwert antwortet es mit `ohne_wunsch`, und das heisst hier:
    ein Betrag steht in der Anzeige.
    """
    stand = gehalt_vergleich.vergleich(job, {})["stand"]
    return stand not in (gehalt_vergleich.GESCHAETZT,
                         gehalt_vergleich.OHNE_ANGABE)


def _zeitpunkt(wert) -> Optional[datetime]:
    if not wert:
        return None
    try:
        ts = datetime.fromisoformat(str(wert).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.astimezone()  # Altbestand ohne Offset: Ortszeit
    return ts


def zeitfenster_grenze(fenster: str,
                       jetzt: Optional[datetime] = None) -> Optional[datetime]:
    """Ab wann eine Aussortierung im Fenster liegt (#1010).

    "heute" beginnt um Mitternacht ORTSZEIT — wer um 01:00 Uhr etwas
    wegklickt, sucht es am selben Morgen unter "heute" (v1.7.64 MERKE 6).
    """
    if fenster == "alle":
        return None
    jetzt = jetzt or datetime.now().astimezone()
    if fenster == "heute":
        return jetzt.replace(hour=0, minute=0, second=0, microsecond=0)
    return jetzt - timedelta(days=30 if fenster == "30tage" else 7)


def _passt(job: dict, f: dict, beworbene: set, hash_von: Callable,
           grenze: Optional[datetime],
           sprache_von: Optional[Callable] = None) -> bool:
    query = f["query"].lower()
    if query:
        heuhaufen = " ".join(str(job.get(k) or "") for k in
                             ("title", "company", "description")).lower()
        if query not in heuhaufen:
            return False
    if f["source"] and job.get("source") != f["source"]:
        return False
    if f["min_score"] is not None and _zahl(job.get("score")) < f["min_score"]:
        return False
    if f["remote"] and job.get("remote_level") != f["remote"]:
        return False
    if f["nur_mit_gehalt"] and not hat_belegtes_gehalt(job):
        return False
    if f["employment_type"] and job.get("employment_type") != f["employment_type"]:
        return False
    if f["arbeitsumfang"]:
        umfang = job.get("arbeitsumfang")
        # #1023: "beides" ist fuer BEIDE Richtungen ein Treffer.
        if not (umfang == f["arbeitsumfang"]
                or (umfang == _UMFANG_BEIDES
                    and f["arbeitsumfang"] in ("vollzeit", "teilzeit"))):
            return False
    if f["beworbene_ausblenden"] and hash_von(job.get("hash")) in beworbene:
        return False
    if f["nur_ohne_beschreibung"] and datenguete.hat_beschreibung(job):
        return False
    # #1052: nur BELEGT verletzte Rahmenbedingungen. Ein grauer Daumen
    # nach unten heisst "ungeprueft" — ihn auszublenden waere die
    # Verwechslung aus #989.
    if f["rahmen_ausblenden"] and indikatoren.rahmen_passt_nicht(job):
        return False
    # #1082: `unter_schwelle` setzt `_mit_scoring_reglern` — gegen den
    # FACHWERT, nie gegen Entfernung, Remote oder Gehalt.
    if f["schwelle_ausblenden"] and job.get("unter_schwelle"):
        return False
    if f["pruefstand"]:
        art = (job.get("pruefstand") or {}).get("art") or "ungeprueft"
        if art != f["pruefstand"]:
            return False
    if f["sprache"] and not _sf.passt(job, {"sprache": list(f["sprache"])},
                                      sprache_von=sprache_von):
        return False
    if f["ansicht"] and not _sf.passt(job, f["ansicht"], sprache_von=sprache_von):
        return False
    if grenze is not None:
        wann = _zeitpunkt(job.get("dismissed_at"))
        # Ohne Zeitpunkt (Altbestand) laesst sich nichts einordnen — die
        # Zeile erscheint nur unter "alle" (#1010).
        if wann is None or wann < grenze:
            return False
    return True


#: Der Wert, bei dem ein Filter nichts ausblendet (#1158). Daran erkennt `aufbereiten`, welche Filter wirken,
#: und rechnet fuer jeden einzeln, wie viele Stellen er verbirgt.
FILTER_NEUTRAL: dict = {
    "query": "",
    "source": "",
    "min_score": None,
    "remote": "",
    "nur_mit_gehalt": False,
    "employment_type": "",
    "arbeitsumfang": "",
    "beworbene_ausblenden": False,
    "nur_ohne_beschreibung": False,
    "pruefstand": "",
    "rahmen_ausblenden": False,
    "schwelle_ausblenden": False,
    "sprache": (),
    "ansicht": None,
}


def _datum_schluessel(job: dict, feld: str, neueste_zuerst: bool) -> tuple:
    """Ohne Datum steht eine Stelle HINTEN, in beiden Richtungen.

    "Unbekannt" ist weder das neueste noch das aelteste Datum (#989).
    """
    wann = _zeitpunkt(job.get(feld))
    if wann is None:
        return (1, 0.0)
    ts = wann.timestamp()
    return (0, -ts if neueste_zuerst else ts)


def _kriterium(sort: str) -> Callable[[dict], object]:
    if sort == "score_asc":
        return lambda j: _zahl(j.get("score"))
    if sort == "salary_desc":
        return lambda j: -(_zahl(j.get("salary_max")) or _zahl(j.get("salary_min")))
    if sort == "company":
        return lambda j: str(j.get("company") or "").casefold()
    if sort == "title":
        return lambda j: str(j.get("title") or "").casefold()
    if sort == "found_desc":
        return lambda j: _datum_schluessel(j, "found_at", True)
    if sort == "found_asc":
        return lambda j: _datum_schluessel(j, "found_at", False)
    if sort == "dismissed_desc":
        return lambda j: _datum_schluessel(j, "dismissed_at", True)
    return lambda j: -_zahl(j.get("score"))


def sortieren(jobs: list, sort: str = VORGABE_SORTIERUNG,
              guete_umgang: str = datenguete.NACHRANGIG) -> list:
    """Dieselbe Rangfolge, die der Stellen-Tab bis v1.7.92 im Browser hatte.

    1. angepinnt vor nicht angepinnt (eine Wahl des Menschen schlaegt alles)
    2. ueber der Schwelle vor darunter (#1116 - ans Ende statt ausblenden,
       in jeder Sortierung)
    3. mit Pflichttreffer vor ohne (#968 AK 4 — Gruppe vor Zahl)
    4. mit Bewertungsgrundlage vor ohne, je nach Einstellung (#989)
    5. das gewaehlte Kriterium
    """
    if sort not in SORTIERUNGEN:
        raise UngueltigerParameter("sort", sort, SORTIERUNGEN)
    kriterium = _kriterium(sort)
    return sorted(jobs, key=lambda j: (
        0 if j.get("is_pinned") else 1,
        1 if j.get("unter_schwelle") else 0,
        1 if j.get("muss_tor") else 0,
        datenguete.sortierschluessel(j, guete_umgang),
        kriterium(j),
    ))


def optionen(jobs: Iterable[dict]) -> dict:
    """Die Werte der Auswahllisten — ueber die GANZE Ansicht (#1030 AK 6).

    Vorher entstanden sie aus den geladenen aktiven plus allen
    ausgeblendeten Stellen: ein Wert konnte fehlen, obwohl aktive Stellen
    ihn tragen, oder angeboten werden, ohne dass eine passt.
    `unbekannt` gehoert nicht in eine Auswahl, die etwas einschraenken
    soll (#1023).
    """
    jobs = list(jobs)

    def werte(feld: str, ohne: tuple = ()) -> list:
        return sorted({str(j.get(feld)) for j in jobs
                       if j.get(feld) and j.get(feld) not in ohne},
                      key=str.casefold)

    return {
        "source": werte("source"),
        "remote": werte("remote_level", ("unbekannt",)),
        "employment_type": werte("employment_type"),
        "arbeitsumfang": werte("arbeitsumfang", ("unbekannt",)),
    }


def aufbereiten(jobs: list, filter_roh: Optional[dict] = None,
                sort: str = "", *, limit: int = 0, offset: int = 0,
                beworbene: Iterable[str] = (),
                hash_von: Optional[Callable] = None,
                guete_umgang: str = datenguete.NACHRANGIG,
                jetzt: Optional[datetime] = None) -> dict:
    """Filtert, sortiert und schneidet die Seite — in dieser Reihenfolge.

    `total` bleibt die Zahl der Stellen in der Ansicht (Tab-Name, Kachel:
    Bestandsanzeigen, #1022). `treffer` ist die Zahl, die durch die
    Filter kommt — sie gehoert an den Zaehler neben dem Suchfeld, und
    `has_more` rechnet mit ihr.
    """
    f = filter_lesen(filter_roh)
    sort = sort or VORGABE_SORTIERUNG
    if sort not in SORTIERUNGEN:
        raise UngueltigerParameter("sort", sort, SORTIERUNGEN)
    limit = max(0, int(limit or 0))
    offset = max(0, int(offset or 0))
    hv = hash_von or (lambda h: str(h or ""))
    bew = {hv(h) for h in beworbene if h}
    grenze = zeitfenster_grenze(f["zeitfenster"], jetzt)

    # #1308: die Sprache je Stelle einmal - die Zaehlung unten prueft jede
    # Stelle je wirksamem Filter noch einmal.
    sv = _sf.sprach_speicher()
    treffer = [j for j in jobs if _passt(j, f, bew, hv, grenze, sv)]
    sortiert = sortieren(treffer, sort, guete_umgang)
    seite = sortiert[offset:offset + limit] if limit else sortiert[offset:]
    from . import sprache as _sprache
    for j in seite:
        # #1308: das Merkmal an der Stelle (beim Lesen erkannt, nicht gespeichert).
        j.update(_sprache.merkmal(j, sv(j)))

    # #1158 (vorher drei Einzelrechnungen fuer Beworbene, Rahmen und Schwelle - #1008, #1052, #1082):
    # fuer JEDEN wirksamen Filter, wie viele Stellen er allein verbirgt - gezaehlt ueber die Stellen,
    # die ALLE anderen Filter passieren, sonst zaehlte er Zeilen mit, die ohnehin nicht zu sehen waeren.
    # Gezaehlt wird ueber die OFFENEN Stellen (ohne laufende Bewerbung); nur "Beworbene ausblenden"
    # zaehlt die beworbenen selbst. Eine Stelle, an der zwei Filter zugleich scheitern, steht bei keinem
    # von beiden - die Differenz zu `offen_verborgen` meldet die Seite als "durch mehrere Filter zugleich".
    offene = [j for j in jobs if hv(j.get("hash")) not in bew]
    offene_treffer = [j for j in treffer if hv(j.get("hash")) not in bew]
    verborgen: dict = {}
    for feld, neutral in FILTER_NEUTRAL.items():
        if f[feld] == neutral:
            continue
        ohne_diesen = dict(f, **{feld: neutral})
        basis, eigene = ((jobs, len(treffer)) if feld == "beworbene_ausblenden"
                         else (offene, len(offene_treffer)))
        durchgelassen = sum(
            1 for j in basis if _passt(j, ohne_diesen, bew, hv, grenze, sv))
        verborgen[feld] = max(0, durchgelassen - eigene)
    # Fuer den Hinweis "alle Treffer sind nur wegen 'Beworbene ausblenden' weg".
    treffer_mit_beworbenen = len(treffer) + verborgen.get("beworbene_ausblenden", 0)
    rahmen_verborgen = verborgen.get("rahmen_ausblenden", 0)
    schwelle_verborgen = verborgen.get("schwelle_ausblenden", 0)
    # #1158 Punkt 7: "offen" ist, was keine laufende Bewerbung hat. Menue und Tab zaehlen diese Zahl;
    # Stellen mit Bewerbung gehoeren zu den Bewerbungen und stehen hier nur auf Wunsch.
    offen = len(offene)

    return {
        "jobs": seite,
        "total": len(jobs),
        "offen": offen,
        "offen_verborgen": offen - len(offene_treffer),
        "beworbene_anzahl": len(jobs) - offen,
        "verborgen": verborgen,
        "treffer": len(treffer),
        "treffer_mit_beworbenen": treffer_mit_beworbenen,
        "offset": offset,
        "limit": limit,
        "has_more": bool(limit) and offset + limit < len(treffer),
        "sort": sort,
        "filter": f,
        "optionen": optionen(jobs),
        "ohne_beschreibung": sum(
            1 for j in jobs if not datenguete.hat_beschreibung(j)),
        "ohne_zeitpunkt": sum(1 for j in jobs if not j.get("dismissed_at")),
        "rahmen_verborgen": rahmen_verborgen,
        "schwelle_verborgen": schwelle_verborgen,
        # #1116: fuer den Trenner "ab hier unter deiner Schwelle, N Stellen"
        # - gezaehlt ueber alle Treffer, nicht nur die Seite.
        "unter_schwelle_anzahl": sum(1 for j in treffer if j.get("unter_schwelle")),
    }
