"""Wiedergaenger-Erkenner — Ebene 0: deterministischer DB-Check (#671, B-Cluster).

Architektur-Leitplanke (User-Vorgabe in #671): **PBP-Kernfunktionen duerfen
lokale KI NIE voraussetzen.** Dieser Modul ist Ebene 0: rein deterministisch,
ohne jede KI. Er traegt das Feature allein.

  Ebene 0 (hier)  — KI-frei, immer verfuegbar: gleiche Firma + Titel-Domaenen-
                    Token-Ueberlappung gegen aussortierte Stellen, aggregiert
                    nach dismiss_reason.
  Ebene 1 (Ollama) — optional, separat, ueberspringbar ohne Funktionsverlust.
  Ebene 2 (Claude) — in fit_analyse: liefert die Aussortier-Historie als Kontext.

Konkreter Fall (#671): Konsumgueter GmbH PLM-Rolle wurde 2x als
`falsches_fachgebiet` verworfen. Beim 3. Auftauchen (neuer Hash, andere Quelle)
soll PBP erkennen: "Firma Konsumgueter + Domaene PLM schon 2x als falsches_fachgebiet
verworfen" — bevor die Stelle wieder als frischer Fund auf dem Tisch landet.

Gegenfall (#754, v1.7.7): Der Match darf NICHT ueber generische Tokens
("sr", "project") oder den reinen Firmen-Namen entstehen. 3x aussortierte
Halbleiter-Fachrollen (Quality/Reliability/Wafertest Engineer) machen einen
"(Sr.) Project Manager" derselben Firma NICHT zum Wiedergaenger — das ist
eine andere ROLLE. Regelwerk seitdem:

  1. Fach-Domaenen-Ueberlappung (z.B. "plm") traegt den Match — Rolle egal
     (PLM Owner + PLM Manager -> PLM Architect bleibt Wiedergaenger, #671).
  2. Ohne Fach-Signal im neuen Titel zaehlt ein Treffer nur bei
     uebereinstimmender ROLLEN-FAMILIE (Manager/Engineer/Entwickler/...).
  3. Aussortier-Gruende gelten je STELLE, nie fuer die Firma (#757) —
     `firmen_historie()` liefert den neutralen Kontext dafuer.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Optional

from .ablehnungsgruende import ist_urteil


# Rechtsform-Suffixe + generische Zusaetze, die bei der Firmen-Normalisierung
# entfernt werden. "Konsumgueter GmbH" und "Konsumgueter" sollen als gleiche Firma gelten.
_COMPANY_SUFFIXES = {
    "gmbh", "ag", "se", "kg", "kgaa", "mbh", "ohg", "ug", "ev", "co",
    "gbr", "ltd", "limited", "inc", "llc", "plc", "holding", "group",
    "deutschland", "germany", "international", "and", "the",
}

# Generische Job-Titel-Woerter + Grammatik + Gender-Marker. Diese zaehlen
# NICHT als Domaenen-Ueberlappung — sonst wuerde "Manager (m/w/d)" bei jeder
# zweiten Stelle derselben Firma falsch matchen. Nur fachliche Tokens (z.B.
# "plm", "teamcenter", "embedded") sollen als Domaenen-Signal durchgehen.
_TITLE_STOPS = {
    # Gender / Grammatik
    "m", "w", "d", "x", "mwd", "wmd", "divers", "in", "innen",
    # #1395: "(all gender)" steht im Titel jeder Anzeige mancher Anbieter - gemeinsame Woerter ohne jede Bedeutung
    "all", "gender",
    "und", "der", "die", "das", "ein", "eine", "fuer", "im", "mit",
    "bei", "von", "zu", "an", "the", "and", "for", "with", "of",
    # Seniority-Abkuerzungen (#754 — "sr" hatte den Praxis-Fehlmatch vom 13.07. getragen)
    "sr", "jr", "sen",
    # Generische Rollen-Woerter
    "manager", "managerin", "specialist", "spezialist", "spezialistin",
    "senior", "junior", "lead", "leiter", "leiterin", "leitung",
    "mitarbeiter", "mitarbeiterin", "consultant", "berater", "beraterin",
    "engineer", "ingenieur", "ingenieurin", "developer", "entwickler",
    "entwicklerin", "expert", "experte", "expertin", "owner", "officer",
    "coordinator", "koordinator", "assistant", "assistent", "referent",
    "fachkraft", "sachbearbeiter", "sachbearbeiterin",
    # #1234: "Head of ...", "Chief ...", "Director ..." sind Ebenen wie "Leiter",
    # kein Fachgebiet. `_ROLE_FAMILIES` kannte sie schon als "management", hier
    # fehlten sie: die einzige Ueberlappung zweier Titel war "head".
    "head", "chief", "director", "direktor", "vorstand",
    "stelle", "position", "rolle", "job", "team", "all", "genders",
    # #1028: geschlechtsneutrale Rollenformen, im oeffentlichen Dienst
    # die uebliche Schreibweise. "Sachbearbeiter" stand drin,
    # "Sachbearbeitung" nicht — und trug damit als "Fachgebiet".
    "sachbearbeitung", "mitarbeitende", "mitarbeitender", "assistenz",
    "assistentin", "referentin",
    # #1028: Praepositionen und Artikel. Die Liste steht in UMSCHRIFT;
    # `_domain_tokens` vergleicht jedes Token zusaetzlich umgeschrieben.
    # Bis v1.7.91 stand hier nur "fuer", waehrend echte Titel "für"
    # tragen — der Eintrag griff nie, und elf passende Stellen wurden
    # mit "gemeinsam: für" als falsches Fachgebiet aussortiert.
    "als", "zum", "zur", "den", "dem", "des", "auf", "oder", "am", "vom",
    "ueber", "nach", "bis", "ab", "aus", "um", "sowie", "bzw",
    # #1028: Umfang und Einstieg sind kein Fachgebiet (#1023 trennt sie
    # ausdruecklich von der Art der Stelle).
    "vollzeit", "teilzeit", "quereinsteiger", "quereinsteigerin",
    # #1310: "Voll- oder Teilzeit" laesst "voll" als Fragment stehen.
    "voll",
    # #1310: Gegenstuecke vorhandener Rollenwoerter. "assistenz" stand
    # drin, "teamassistenz" nicht; "Kaufmann"/"Kauffrau" sind die
    # Berufsbezeichnung, das Fach steht daneben ("... fuer Bueromanagement").
    "teamassistenz", "kaufmann", "kauffrau", "kaufleute",
    # #1310: Eigenschaftswoerter begleiten jedes Fach und benennen keines.
    # Gemessen trug "kaufmaennischer" 20 Belege "falsches Fachgebiet" -
    # der Mensch hatte jeweils wegen des Fachs daneben aussortiert.
    # Echte Faecher ("buchhaltung", "sekretariat", "einkauf") bleiben
    # bewusst draussen.
    "kaufmaennisch", "kaufmaennische", "kaufmaennischer",
    "kaufmaennisches", "kaufmaennischen",
    "technisch", "technische", "technischer", "technisches", "technischen",
    "gewerblich", "gewerbliche", "gewerblicher", "gewerbliches",
    "gewerblichen",
    # #1310 (Messung auf einer Bestandskopie): ohne den Ortsnamen blieb die
    # gemeinsame Menge oefter stehen, und dann trugen Arbeitsmodell und
    # Rolle das "Fachgebiet". Arbeitsmodell ist kein Fach (#1023 trennt es),
    # "Projektleiter" ist eine Rolle wie "Leiter" ("projekt" steht schon in
    # _GENERIC_ROLE_TOKENS, die Zusammensetzung nicht).
    "remote", "hybrid", "homeoffice", "onsite",
    "projektleiter", "projektleiterin", "projektmanager", "projektmanagerin",
    # #1485: "(gn)" ist das Kuerzel fuer geschlechtsneutral und stand in
    # drei Faellen als einziges "Fachgebiet" im Protokoll. "m", "w", "d",
    # "x" und "divers" stehen oben schon; die Zusammenschreibungen der
    # anderen Reihenfolgen fehlten.
    "gn", "geschlechtsneutral", "mfd", "fmd", "dmw", "mwdx",
    # #1485: Gegenstuecke vorhandener Rollenwoerter. "developer" und
    # "entwickler" standen drin, "development" und "entwicklung" nicht;
    # "lead" und "leiter" standen drin, die Zusammensetzung mit "team" nicht.
    "development", "entwicklung",
    "teamlead", "teamleader", "teamleiter", "teamleiterin", "teamleitung",
}

# #1485: Fachwoerter, die in fast jedem IT-Titel stehen. Sie sind keine
# Fuellwoerter wie die Liste oben - neben einem zweiten Fachwort
# ("Data Governance") tragen sie mit -, aber ALLEIN benennen sie kein
# Fachgebiet: mit "data" als einzigem gemeinsamen Wort fiel eine
# Data-Governance-Stelle neben 27 fremden Data-Stellen. Gemessen auf einer
# Bestandskopie (16.12.2026) hingen 854 von 867 Aussortierungen "nach
# Fachgebiet" an einem einzigen Wort, "data" (75) und "it" (39) vorne.
# Verglichen wird in Umschrift; Einzahl, Mehrzahl und die deutsche
# Schreibweise stehen einzeln da, weil eine Liste nur ihre Schreibweise
# findet (#1028).
_BREITE_FACHWOERTER = {
    "data", "daten",
    "application", "applications", "applikation", "applikationen",
    "anwendung", "anwendungen",
    "system", "systems", "systeme",
    "it", "edv",
    "software",
    "digital", "digitale", "digitaler", "digitales", "digitalen",
}

# #1485: ein einzelnes gemeinsames Wort unter dieser Laenge traegt nicht.
# Bewusst 3 und nicht 4: dreibuchstabige Abkuerzungen sind die staerksten
# Fachsignale ("plm", "crm", "cad", "erp", "pdm") und tragen den
# Gruendungsfall aus #941. Kuerzer sind Kuerzel wie "gn", "fp" oder "ai".
MINDESTLAENGE_EINZELWORT = 3

# #1028: Platzhalter, die Adapter bei fehlender Firmenangabe einsetzen.
# Sie benennen KEINEN Arbeitgeber — als Firmenname galten alle Stellen
# ohne Angabe quer ueber alle Quellen als dieselbe Firma, in Stufe 1
# (aussortieren) und in Stufe 2 (still ignorieren, ohne jede Spur).
# Verglichen wird der normalisierte GANZE Name: "Unbekannt Software
# GmbH" ist eine Firma, "Unbekannt" nicht.
FIRMEN_PLATZHALTER = {
    "nicht angegeben", "unbekannt", "unknown", "k a", "n a", "na",
    "keine angabe", "keine angaben", "ohne angabe", "nicht bekannt",
    "anonym", "vertraulich",
}

_UMSCHRIFT = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


def _umschrift(wort: str) -> str:
    return wort.translate(_UMSCHRIFT)

# #754: Tokens, die einen ROLLEN-Zuschnitt beschreiben, kein Fachgebiet.
# "Project"/"Program"/"Product" duerfen keine Domaenen-Ueberlappung stiften —
# sonst wird ein "Project Manager" zum Wiedergaenger eines "Project Engineer
# Wafertest". Sie fliessen stattdessen in die Rollen-Familien unten ein.
# Bewusst NICHT dabei: "process"/"prozess" (oft echtes Fachgebiet, z.B.
# Halbleiter-"Process Engineer").
_GENERIC_ROLE_TOKENS = {
    "project", "projekt", "program", "programm", "pmo",
    "product", "produkt", "interim",
}

# #1004: Namen breit aufgestellter Anbieter. Ihr NAME allein ist kein
# Fachgebiet — sie decken ein Modulspektrum ab, das fachlich nichts
# miteinander zu tun hat. Belegter Fall: drei aussortierte
# Personalwesen-Rollen desselben Herstellers machten eine
# Produktdaten-Stelle zum Wiedergaenger; gemeinsam war ausschliesslich
# der Herstellername.
#
# **Aufnahmekriterium — und nur dieses:** der Anbieter deckt mehrere
# fachlich UNVERWANDTE Domaenen ab (etwa Personalwesen und
# Produktdaten). Ein Spezialanbieter gehoert NICHT hierher.
#
# Wichtig ist die Trennung Hersteller/Produkt: der PRODUKTname bleibt
# ein Fachsignal ("teamcenter", "windchill", "catia", "successfactors"),
# nur der Herstellername verliert es. Genau das unterscheidet die beiden
# Faelle, um die es geht.
#
# Die Liste kann nur finden, was in ihr steht — ein unbekannter
# Grossanbieter rutscht weiter durch. Das ist die bekannte Grenze jeder
# kuratierten Liste (#742, #1006); sie ist hier vertretbar, weil ein
# fehlender Eintrag nur das Verhalten von vor #1004 bedeutet.
_BREITE_ANBIETER = {
    "sap", "oracle", "microsoft", "ibm", "salesforce", "workday",
    "servicenow", "adobe", "google", "amazon", "aws", "azure",
    "siemens", "dassault", "ptc", "autodesk", "hexagon", "infor",
    "sage", "atlassian", "vmware", "cisco",
}

# #754: Rollen-Familien fuer den Fallback OHNE Fach-Signal. Ein Token gehoert
# zur Familie, wenn es mit einem Muster beginnt ODER endet — das faengt
# deutsche Komposita ("Projektleiter" -> projektrolle + management,
# "Softwareentwickler" -> entwicklung), ohne Substring-Falschtreffer wie
# "test" in "Wafertest".
_ROLE_FAMILIES = {
    "management": (
        "manager", "management", "leiter", "leitung", "lead", "head",
        "chief", "director", "direktor", "vorstand",
    ),
    "projektrolle": (
        "project", "projekt", "program", "programm", "pmo", "scrum",
    ),
    "produktrolle": ("product", "produkt", "owner"),
    "engineering": (
        "engineer", "ingenieur", "techniker", "technician", "technologe",
    ),
    "entwicklung": ("developer", "entwickler", "programmierer", "software"),
    "beratung": ("consultant", "berater"),
    "analyse": ("analyst",),
    "architektur": ("architect", "architekt"),
    "vertrieb": ("sales", "vertrieb", "account"),
    "verwaltung": (
        "sachbearbeiter", "referent", "assistent", "assistant",
        "kaufmann", "kauffrau", "administrator",
    ),
}


def normalize_company(name: Optional[str]) -> str:
    """Normalisiert einen Firmennamen fuer den Gleichheits-Vergleich.

    "Konsumgueter GmbH" -> "konsumgueter", "Beispiel AG & Co. KG" -> "beispiel".
    Lowercase, Interpunktion raus, Rechtsform-Suffixe raus.
    """
    if not name:
        return ""
    s = name.lower()
    s = re.sub(r"[^a-zäöüß0-9\s]", " ", s)
    tokens = [t for t in s.split() if t and t not in _COMPANY_SUFFIXES]
    norm = " ".join(tokens).strip()
    # #1028: ein Platzhalter ist wie ein FEHLENDER Name. Hier und nicht
    # beim Aufrufer — jeder Aufrufer prueft schon auf leer und bekommt
    # die Regel damit ohne eigene Zeile (Wiedergaenger, Stufe 2,
    # Firmen-Historie, Dokument-Zuordnung, Interview-Vollstaendigkeit).
    if norm in FIRMEN_PLATZHALTER:
        return ""
    return norm


def ist_firmen_platzhalter(name: Optional[str]) -> bool:
    """True, wenn der Name nur ein Adapter-Platzhalter ist (#1028)."""
    if not name or not str(name).strip():
        return False
    s = re.sub(r"[^a-zäöüß0-9\s]", " ", str(name).lower())
    norm = " ".join(t for t in s.split() if t not in _COMPANY_SUFFIXES)
    return norm in FIRMEN_PLATZHALTER


def _ort_tokens(orte) -> set:
    """Die Woerter aus Ortsangaben, in Umschrift (#1310).

    Dieselbe Zerlegung wie `_domain_tokens`, damit "München" im Titel und
    "Muenchen" im Ortsfeld zusammenfallen. Leere Angaben liefern nichts.
    """
    woerter: set = set()
    for ort in orte or ():
        if ort:
            woerter |= {_umschrift(t) for t in
                        re.findall(r"[a-zäöüß0-9]+", str(ort).lower())}
    return woerter


def _domain_tokens(title: Optional[str], orte=None) -> set:
    """Extrahiert die fachlichen Domaenen-Tokens aus einem Stellentitel.

    Generische Rollen-/Grammatik-/Gender-Woerter werden entfernt, sodass
    nur das fachliche Signal (z.B. {"plm"} aus "PLM Project Manager (m/w/d)")
    uebrig bleibt. Seit #754 fallen auch Rollen-Zuschnitt-Tokens raus
    ("project", "product", ...) — die tragen Rollen-, keine Fach-Information.

    #1310: `orte` sind die Ortsangaben der Stelle (ihr Feld `location`).
    Ein Wort daraus ist kein Fachgebiet — gemessen war ein Ortsname mit 28
    Belegen das haeufigste gelernte "Fachwort" fuer `falsches_fachgebiet`.
    """
    if not title:
        return set()
    raw = set(re.findall(r"[a-zäöüß0-9]+", title.lower()))
    ort_woerter = _ort_tokens(orte)
    return {
        t for t in raw
        if t not in _TITLE_STOPS and _umschrift(t) not in _TITLE_STOPS
        and t not in _GENERIC_ROLE_TOKENS and len(t) >= 2
        # #1028: reine Ziffern (ein Datum "zum 01.10.") sind kein
        # Fachgebiet; "s4hana" mit Ziffer im Wort bleibt eines.
        and not t.isdigit()
        and _umschrift(t) not in ort_woerter
    }


def gemeinsam_traegt(gemeinsam) -> bool:
    """Benennt die gemeinsame Wortmenge zweier Titel ein Fachgebiet? (#1485)

    Nein, wenn nach Abzug der breiten Fachwoerter (`_BREITE_FACHWOERTER`)
    und der Namen breiter Anbieter (`_BREITE_ANBIETER`, #1004) nichts
    bleibt, oder wenn nur ein einziges Wort bleibt, das kuerzer ist als
    `MINDESTLAENGE_EINZELWORT`. Zwei echte Fachwoerter ("lagerlogistik",
    "disposition") tragen, ebenso ein breites neben einem echten
    ("data", "governance").
    """
    fach = {t for t in (gemeinsam or ())
            if _umschrift(t) not in _BREITE_FACHWOERTER
            and _umschrift(t) not in _BREITE_ANBIETER}
    if not fach:
        return False
    if len(fach) == 1 and len(next(iter(fach))) < MINDESTLAENGE_EINZELWORT:
        return False
    return True


def _role_families(title: Optional[str]) -> set:
    """Ordnet einen Stellentitel Rollen-Familien zu (#754).

    "(Sr.) Project Manager (m/f/d)" -> {"management", "projektrolle"},
    "Senior Quality Engineer" -> {"engineering"}, "PLM" -> set().
    Prefix-/Suffix-Match je Token, damit deutsche Komposita
    ("Projektleiter", "Softwareentwickler") beide Anteile liefern.
    """
    if not title:
        return set()
    tokens = re.findall(r"[a-zäöüß0-9]+", title.lower())
    families = set()
    for tok in tokens:
        for family, patterns in _ROLE_FAMILIES.items():
            if any(tok == p or tok.startswith(p) or tok.endswith(p)
                   for p in patterns):
                families.add(family)
    return families


def _firma_norm(j: dict) -> str:
    """`normalize_company` einer aussortierten Stelle — einmal je Zeile gemerkt (#1154).

    `find_wiedergaenger_pattern` laeuft fuer JEDE Stelle der Liste ueber ALLE
    Aussortierten und verglich dabei die normalisierte Firma. Bei 1.200 aktiven
    und 2.000 aussortierten Stellen sind das 2,4 Millionen Normalisierungen
    (je drei Ersetzungen mit regulaerem Ausdruck): gemessen 2,6 s von 3,2 s einer
    Stellenliste. Nicht das Lesen der Anzeigentexte war die Last, sondern dieses
    Wiederholen. Der gemerkte Wert liegt in der Zeile (`_firma_norm`); die Zeilen
    gehoeren der Liste, die der Aufrufer einmal geladen hat.
    """
    n = j.get("_firma_norm")
    if n is None:
        n = normalize_company(j.get("company"))
        j["_firma_norm"] = n
    return n


class AussortiertePool(list):
    """Die einmal geladenen Aussortierten, mit einem Index nach normalisierter Firma (#1154).

    Eine Liste mit allem, was sie als Liste kann (Reihenfolge, Laenge, Iteration).
    Zusaetzlich `der_firma(norm)`: nur die Zeilen dieser Firma, in der Reihenfolge der
    Liste. Die Pruefung fragt fuer jede Stelle der Trefferliste nach EINER Firma;
    ohne Index lief sie dafuer ueber alle Aussortierten (1.200 x 2.000 Vergleiche).
    """

    def __init__(self, zeilen=()):
        super().__init__(zeilen)
        self._nach_firma = None

    def der_firma(self, norm: str) -> list:
        if self._nach_firma is None:
            index: dict = {}
            for j in self:
                index.setdefault(_firma_norm(j), []).append(j)
            self._nach_firma = index
        return self._nach_firma.get(norm, [])


def aussortierte_laden(db, *, ohne_abgeschaltete: bool = False) -> AussortiertePool:
    """Die Aussortierten fuer die Wiedergaenger-Pruefung — ohne die langen Texte (#1154).

    Die Pruefung liest Firma, Titel, Gruende, die Gehaltsangabe und die LAENGE der
    Beschreibung. Wo die Datenbank das schlanke Lesen kennt, wird es benutzt;
    sonst (Testdoubles, aeltere Datenbank-Klassen) das volle Lesen mit demselben
    Ergebnis, nur langsamer.
    """
    zeilen = None
    schlank = getattr(db, "get_dismissed_jobs_schlank", None)
    if callable(schlank):
        zeilen = schlank()
    pool = (AussortiertePool(zeilen) if isinstance(zeilen, list)
            else AussortiertePool(db.get_dismissed_jobs()))
    if ohne_abgeschaltete:
        # #1297: ein abgeschalteter Grund ist kein Beleg mehr fuer ein Urteil -
        # weder in der Automatik noch in der Analyse oder der Stellenliste.
        # Die Firmen-Historie zeigt dagegen weiter, was war (Schalter aus).
        from .ablehnungsgruende import abgeschaltete_gruende, belege_ohne_abgeschaltete
        pool = AussortiertePool(belege_ohne_abgeschaltete(pool, abgeschaltete_gruende(db)))
    return pool


def _reasons_of(job: dict) -> list[str]:
    """Liefert die dismiss_reasons eines Jobs als saubere Liste."""
    reasons = job.get("dismiss_reasons") or []
    if not reasons and job.get("dismiss_reason"):
        reasons = [job["dismiss_reason"]]
    out = []
    for r in reasons:
        rc = str(r).strip()
        # auto:-Prefix der Ollama-Auto-Aussortierung entfernen, damit
        # 'auto:falsches_fachgebiet' und 'falsches_fachgebiet' zusammenfallen
        if rc.startswith("auto:"):
            rc = rc[len("auto:"):]
        if rc:
            out.append(rc)
    return out


#: Zaehlt eine Aussortierung OHNE gespeicherte Herkunft (Altbestand vor v1.7.64) als Beleg? Ja: der Bestand ist ueberwiegend
#: vom Menschen (gemessen 17.10.2026: 2.488 von 3.586 ohne Herkunft) und die Wiedergaenger-Pruefung wuerde sonst fuer ihn
#: verstummen. Anders als bei den KI-Beispielen (#1239, `UNBEKANNTE_HERKUNFT_ZAEHLT`), wo "unbekannt" nie als Urteil des
#: Menschen gezeigt wird. Die AUTOMATIK dagegen ist nie ein Beleg (#1395).
UNBEKANNTE_HERKUNFT_ALS_BELEG = True


def ist_beleg(job: dict) -> bool:
    """Darf diese aussortierte Stelle ein Wiedergaenger-Beleg sein? (#1395)

    Nur Entscheidungen von Mensch oder Claude. Eine automatische Aussortierung
    (Herkunft `automatik` oder Praefix `auto:`) ist ein Urteil der Maschine
    ueber die Stelle, nicht ueber die Passung: zaehlte sie als Beleg, bestaetigte
    die Automatik sich selbst und verstaerkte jeden eigenen Fehler.
    """
    from .aussortier_protokoll import herkunft
    wer = herkunft(job)
    return wer in ("ich", "claude") or (wer == "unbekannt" and UNBEKANNTE_HERKUNFT_ALS_BELEG)


def urteilsgruende(job: dict) -> list[str]:
    """Die Gruende einer aussortierten Stelle, die ein URTEIL ueber die Passung sind (#1234).

    `_reasons_of` liest, was dasteht. Was daraus gefolgert wird (Wiedergaenger,
    Firmen-Historie), zaehlt nur ein Urteil: `bewerbung_erstellt`, `bereits_beworben`,
    `duplikat` und `veraltet_url` sagen nichts darueber, dass eine Art Stelle nicht
    passt (die Liste steht in `ablehnungsgruende.KEIN_URTEIL_GRUENDE`).
    """
    return [r for r in _reasons_of(job) if ist_urteil(r)]


# Gruende, aus denen ein Wiedergaenger ein k.o. ist (#671 Ebene 2). Gehalt und
# Entfernung koennen sich aendern und taugen nicht als k.o. EINE Fassung fuer die
# Analyse (`tools/jobs._build_empfehlung`) und die Stellenliste (#1234): beide
# hatten bis v1.8.0 jeder seine eigene Frage.
FACHLICHE_KO_GRUENDE = frozenset({
    "falsches_fachgebiet", "zu_junior", "zu_senior",
    "kein_hochschulabschluss", "unpassendes_arbeitsmodell",
})


#: Gruende, die das MUSS-Tor widerlegt: trifft die Stelle einen Pflichtbegriff des Profils, ist sie fachlich nicht fremd (#1310).
FACHGEBIET_GRUENDE = frozenset({"falsches_fachgebiet"})


def ist_fachlicher_ko(muster: Optional[dict], *, tor_offen: bool = False) -> bool:
    """Macht dieses Wiedergaenger-Muster die Stelle zu einem k.o.? (#1234)

    Mindestens zwei Belege, und der fuehrende Grund ist ein fachlicher.

    #1395: EINE Regel fuer Anbieter mit hunderten fachlich verschiedener Stellen.
    Ein Firmen-k.o. "falsches Fachgebiet" ueber gemeinsame Woerter wie "plm"
    widerspricht "Gruende gelten je STELLE, nicht fuer die Firma" (#757): oeffnet
    das Pflicht-Tor fuer DIESE Stelle (`tor_offen`, dieselbe Frage wie in der
    Automatik, #1310), gilt der Beleg nicht als k.o.
    """
    if not muster:
        return False
    if tor_offen and muster.get("top_grund") in FACHGEBIET_GRUENDE:
        return False
    return (muster.get("anzahl", 0) >= 2
            and muster.get("top_grund") in FACHLICHE_KO_GRUENDE)


# Ab welcher Textlaenge ist ein Aussortier-Urteil ueberhaupt belastbar?
# Belegter Fall vom 02.09.2026: zwei Aussortierungen derselben Rolle
# wurden an Anzeigen-Rumpfen von 155 und 168 Zeichen getroffen. Bei so
# wenig Text kann weder das Fachgebiet noch das eingesetzte System
# beurteilt worden sein.
MINDESTLAENGE_BELASTBAR = 200

# v1.7.39 (#989 AK 5): Unterhalb DIESER Laenge ist ein textabhaengiges
# Urteil kein schwacher Beleg mehr, sondern gar keiner. #966 hat solche
# Urteile halbiert; der Nutzer hat am 07.09.2026 gezeigt, dass das nicht
# reicht: eine Firma wurde als DREIFACHER Wiedergaenger mit "falsches
# Fachgebiet" gemeldet, und zwei der drei Urteile beruhten auf Anzeigen
# von 23 und 42 Zeichen. Halbiert ergeben zwei solche Urteile immer noch
# eine ganze Stimme.
#
# Der Kreis, den der Melder beschreibt, schliesst sich genau hier:
# Stellen ohne Text werden aussortiert, und diese Aussortierungen
# begruenden spaeter neue. Ein Urteil ueber das Fachgebiet, das an 23
# Zeichen getroffen wurde, ist keine Information ueber die Stelle,
# sondern eine ueber die Datenlage.
#
# Die Abstufung bleibt: eine GESCHAETZTE Gehaltszahl ist ein schwacher
# Beleg (sie zeigt in eine Richtung), ein Anzeigen-Rumpf ist keiner.
MINDESTLAENGE_TRAGFAEHIG = 50

# Gruende, die sich unmittelbar auf eine Gehaltszahl stuetzen. War die
# geschaetzt, steht das Urteil auf einer Schaetzung.
_GEHALTS_GRUENDE = frozenset({"gehalt_zu_niedrig", "gehalt_unklar"})

# Gruende, die NUR aus dem Anzeigentext hervorgehen koennen. Bewusst
# eng gehalten: 'zeitarbeit' und 'befristet' erkennt man an Firma und
# Titel, 'unpassendes_arbeitsmodell' steht in einem eigenen Feld,
# 'firma_uninteressant' und 'zu_weit_entfernt' sind ohnehin keine
# Aussagen ueber den Text. Wer die Liste zu breit zieht, entwertet
# Urteile, die sehr wohl belastbar waren.
_TEXTABHAENGIGE_GRUENDE = frozenset({
    "falsches_fachgebiet", "falsches_system",
    "zu_junior", "zu_senior", "kein_hochschulabschluss",
})


def grund_guete(job: dict) -> tuple[str, str]:
    """Wie belastbar ist das Aussortier-Urteil dieser Stelle? (#966)

    #827 hat die richtige Regel bereits gezogen: ein GESCHAETZTES
    Gehalt wird im Scoring neutral gewertet, nicht gerechnet. Die Regel
    wirkt aber nur nach vorn. Ein Aussortier-Grund, der historisch aus
    einer Schaetzung entstanden ist, wurde unveraendert weiterverwendet
    — und fiel im Wiedergaenger-Mechanismus sogar doppelt ins Gewicht,
    weil er zweimal vorkam.

    Belegter Fall: dieselbe Rolle, zweimal aussortiert wegen
    'gehalt_zu_niedrig'. Beide Male an einem Anzeigen-Rumpf von rund
    160 Zeichen, beide Male auf Basis einer geschaetzten Spanne. Heute
    steht dieselbe Rolle mit vollstaendigem Text und einer geschaetzten
    Spanne OBERHALB der Schwelle da. Beide Zahlen sind Schaetzungen,
    sie zeigen nur in verschiedene Richtungen.

    Kein Auto-Fix: alte Urteile werden nicht geloescht. Sie sollen nur
    nicht schwerer wiegen als das, worauf sie beruhen.

    Gibt (guete, begruendung) zurueck; guete ist 'belegt' oder 'schwach'.
    """
    gruende = set(_reasons_of(job))
    maengel = []

    # Fehlt das Feld ganz, ist die Grundlage UNBEKANNT — nicht schwach.
    # get_dismissed_jobs liefert per SELECT * immer eine Beschreibung;
    # wo sie fehlt, wurde der Datensatz nur teilgeladen. Aus fehlendem
    # Wissen ein Urteil abzuleiten waere derselbe Fehler, den #965 im
    # Entfernungs-Scoring behebt.
    # #1154: gebraucht wird nur die LAENGE. Das schlanke Lesen
    # (`get_dismissed_jobs_schlank`) liefert sie als `description_laenge`,
    # ohne die Anzeigentexte von der Platte zu holen.
    roh = job.get("description")
    if roh is not None:
        laenge = len(str(roh).strip())
    elif job.get("description_laenge") is not None:
        laenge = int(job["description_laenge"])
    else:
        laenge = None
    if laenge is not None:
        if gruende & _TEXTABHAENGIGE_GRUENDE:
            if laenge < MINDESTLAENGE_TRAGFAEHIG:
                # v1.7.39 (#989): kein Beleg, kein halber — gar keiner.
                return "ohne_grundlage", (
                    f"die Anzeige hatte nur {laenge} Zeichen — daraus "
                    "lässt sich über Fachgebiet, System oder Seniorität "
                    "nichts entnehmen; die Bewertung zählt nicht mit")
            if laenge < MINDESTLAENGE_BELASTBAR:
                maengel.append(
                    f"die Anzeige hatte nur {laenge} Zeichen — zu wenig, "
                    "um Fachgebiet, System oder Seniorität zu beurteilen")

    if gruende & _GEHALTS_GRUENDE and job.get("salary_estimated"):
        maengel.append("die Gehaltsangabe war geschätzt, nicht belegt")

    if not maengel:
        return "belegt", ""
    return "schwach", " und ".join(maengel)


def find_wiedergaenger_pattern(
    db,
    company: str,
    title: str,
    *,
    schwellwert: int = 2,
    min_overlap: int = 1,
    target_hash: Optional[str] = None,
    dismissed: Optional[list] = None,
    ort: Optional[str] = None,
) -> Optional[dict]:
    """Ebene 0 (#671): KI-freier Wiedergaenger-Check.

    Sucht aussortierte Stellen DERSELBEN FIRMA mit Titel-Domaenen-Token-
    Ueberlappung und aggregiert nach dismiss_reason. Liefert ein Muster,
    wenn ein Grund >= `schwellwert` mal auftrat.

    Args:
        db: Database-Instanz (read-only genutzt).
        company: Firmenname der zu pruefenden Stelle.
        title: Titel der zu pruefenden Stelle.
        schwellwert: Mindestanzahl gleichgesinnter Aussortierungen (Default 2).
        min_overlap: Mindest-Anzahl gemeinsamer Domaenen-Tokens (Default 1).
            Guard gegen "gleiche Grossfirma, voellig andere Rolle".
        target_hash: Optional — eigener Hash, damit die Stelle sich nicht
            selbst matcht.
        dismissed: v1.7.12 (#827) — vorab geladene Liste aussortierter
            Stellen. stellen_anzeigen prueft jede Stelle der Seite; ohne
            Preload wuerde jeder Aufruf den vollen Bestand neu laden.
        ort: #1310 — Ortsangabe der zu pruefenden Stelle. Ihr Ortsname
            (und der Ort jedes Belegs) zaehlt nicht als Fachwort.

    Returns:
        None wenn kein klares Muster, sonst dict mit:
        - top_grund, anzahl, beispiele, domain_tokens, firma, alle_gruende
    """
    norm_company = normalize_company(company)
    if not norm_company:
        return None
    target_tokens = _domain_tokens(title, orte=(ort,))
    target_roles = _role_families(title)

    if dismissed is None:
        try:
            dismissed = aussortierte_laden(db, ohne_abgeschaltete=True)
        except Exception:
            return None

    matches: list[tuple[dict, set]] = []
    roles_matched: set = set()
    # #1154: ein Pool kennt die Zeilen dieser Firma; eine einfache Liste wird ganz durchsucht.
    kandidaten = dismissed.der_firma(norm_company) if isinstance(dismissed, AussortiertePool) else dismissed
    for j in kandidaten:
        if target_hash and j.get("hash") == target_hash:
            continue
        if _firma_norm(j) != norm_company:
            continue
        # #1234: eine Stelle, die nur wegen einer Bewerbung, einer Dublette oder
        # einer toten Anzeige aus der Liste ging, ist kein Beleg.
        if not urteilsgruende(j):
            continue
        # #1395: eine automatische Aussortierung ist kein Beleg.
        if not ist_beleg(j):
            continue
        jt = _domain_tokens(j.get("title"), orte=(j.get("location"),))
        shared = target_tokens & jt
        if target_tokens:
            # Die neue Stelle hat ein Fach-Signal: Ueberlappung ist Pflicht.
            # Faecher-Match traegt allein — Rolle egal (#671: PLM Owner +
            # PLM Manager machen einen PLM Architect zum Wiedergaenger).
            #
            # #1004: gezaehlt wird nur, was ein Fachgebiet BENENNT. Der
            # Name eines breit aufgestellten Anbieters tut das nicht —
            # zwei Stellen, die sich nur ueber ihn beruehren, haben
            # fachlich nichts gemeinsam. Der Gruendungsfall #671 bleibt
            # unberuehrt: "plm" ist ein Fachgebiet, kein Hersteller.
            if len(shared - _BREITE_ANBIETER) < min_overlap:
                continue
        elif target_roles:
            # Kein Fach-Signal (generischer Titel wie "(Sr.) Project
            # Manager"): reiner Firmen-Match reicht NICHT (#754). Es zaehlt
            # nur, wer dieselbe Rollen-Familie hat — ein Project Manager ist
            # kein Wiedergaenger dreier aussortierter Quality Engineers.
            shared_roles = target_roles & _role_families(j.get("title"))
            if not shared_roles:
                continue
            roles_matched |= shared_roles
        # Titel komplett ohne Tokens (leer): bewusster "Firma pruefen"-Modus
        # von stelle_wiedergaenger_pruefen — Firmen-Match zaehlt wie bisher.
        matches.append((j, shared))

    if len(matches) < schwellwert:
        return None

    reason_counter: Counter = Counter()
    by_reason: dict[str, list] = {}
    domain_tokens_seen: set = set()
    # #966: Gewicht nach Guete. Ein Urteil, das an einem Anzeigen-Rumpf
    # oder auf einer Gehaltsschaetzung getroffen wurde, darf nicht so
    # schwer wiegen wie eines an der vollstaendigen Anzeige.
    gewicht: Counter = Counter()
    schwache_belege: dict[str, list] = {}
    for j, shared in matches:
        domain_tokens_seen |= shared
        guete, warum = grund_guete(j)
        # #966 Nebenbefund: je STELLE einmal zaehlen. Eine zweimal mit
        # demselben Grund verworfene Stelle ist ein Fall, nicht zwei —
        # sonst weichen zwei Ansichten desselben Sachverhalts
        # voneinander ab, und die Schwelle haengt davon ab, welche gilt.
        for r in sorted(set(urteilsgruende(j))):
            reason_counter[r] += 1
            by_reason.setdefault(r, []).append(j)
            gewicht[r] += {"ohne_grundlage": 0.0, "schwach": 0.5}.get(guete, 1.0)
            if guete in ("schwach", "ohne_grundlage"):
                schwache_belege.setdefault(r, []).append(warum)

    if not reason_counter:
        return None

    # Der fuehrende Grund bemisst sich am GEWICHT, nicht an der blossen
    # Anzahl — sonst schlaegt ein zweifach vorkommendes schwaches Urteil
    # ein einzelnes belegtes.
    top_grund = max(gewicht, key=lambda r: (gewicht[r], reason_counter[r]))
    anzahl = reason_counter[top_grund]
    if gewicht[top_grund] < schwellwert:
        return None

    beispiele = [
        {
            "hash": (j.get("hash") or "")[-12:],
            "title": (j.get("title") or "")[:80],
        }
        for j in by_reason[top_grund][:3]
    ]

    result = {
        "firma": company,
        "top_grund": top_grund,
        "anzahl": anzahl,
        # #1004: Herstellernamen erscheinen hier nicht mehr als Domaene —
        # sie waren das sichtbare Symptom des Fehlalarms.
        "domain_tokens": (sorted((domain_tokens_seen & target_tokens) - _BREITE_ANBIETER)
                          or sorted(domain_tokens_seen - _BREITE_ANBIETER)),
        "alle_gruende": dict(reason_counter),
        "gewicht_nach_guete": {r: round(w, 1) for r, w in gewicht.items()},
        "zaehlweise": ("Stellen je Grund; eine Stelle mit mehreren "
                       "Gründen zählt bei jedem einmal."),
        "beispiele": beispiele,
        "hinweis": (
            f"Firma '{company}' wurde bereits {anzahl}x mit Grund "
            f"'{top_grund}' aussortiert"
            # #1004 AK 2: den Alttitel NENNEN. Er stand bisher nur unter
            # `beispiele`; gelesen wird zuerst dieser Satz. Ein Fehlalarm
            # faellt erst auf, wenn dabeisteht, WORAUF er sich stuetzt —
            # im belegten Fall haette "Personalwesen ... Learning" neben
            # einer Produktdaten-Stelle sofort stutzig gemacht.
            + (f" — zuletzt: \"{beispiele[0]['title']}\""
               if beispiele and beispiele[0].get("title") else "")
            + (f" (Domaene: {', '.join(sorted((domain_tokens_seen & target_tokens) - _BREITE_ANBIETER))})"
               if ((domain_tokens_seen & target_tokens) - _BREITE_ANBIETER) else "")
            + (f" (gleiche Rolle: {', '.join(sorted(roles_matched))})"
               if roles_matched else "")
            + "."
            # AK 3: die Grundlage nennen. "2x mit Grund gehalt_zu_niedrig"
            # klingt nach einem harten Befund; "beide Male an einer
            # Anzeige unter 200 Zeichen und auf Basis eines geschaetzten
            # Gehalts" ist dieselbe Tatsache, richtig eingeordnet.
            + (" ACHTUNG zur Grundlage: "
               + "; ".join(sorted(set(schwache_belege[top_grund])))
               + f" ({len(schwache_belege[top_grund])} von {anzahl} "
                 "Aussortierungen). Der Befund wiegt entsprechend weniger."
               if schwache_belege.get(top_grund) else "")
        ),
    }
    if schwache_belege.get(top_grund):
        result["guete"] = "teilweise schwach"
        result["schwache_urteile"] = len(schwache_belege[top_grund])
    if roles_matched:
        result["rollen_familien"] = sorted(roles_matched)
    return result


def firmen_historie(
    db,
    company: str,
    *,
    target_hash: Optional[str] = None,
) -> Optional[dict]:
    """Neutraler Firmen-Kontext ohne Wiedergaenger-Wertung (#754/#757).

    Liefert die Aussortier-Historie einer Firma als EINORDNUNG — ausdruecklich
    KEIN k.o.-Signal. Gedacht fuer Faelle, in denen der Wiedergaenger-Check
    leer ausgeht (andere Rolle/Domaene), die Historie aber trotzdem erwaehnt
    werden soll: "3 fruehere Aussortierungen betrafen ANDERE Rollen dieser
    Firma; die Gruende gelten je Stelle, nicht firmenweit."

    Returns:
        None wenn die Firma keine aussortierten Stellen hat, sonst dict mit
        aussortiert_anzahl, gruende, beispiel_titel, hinweis.
    """
    norm_company = normalize_company(company)
    if not norm_company:
        return None
    try:
        dismissed = aussortierte_laden(db)
    except Exception:
        return None

    reason_counter: Counter = Counter()
    titles: list[str] = []
    for j in dismissed:
        if target_hash and j.get("hash") == target_hash:
            continue
        if _firma_norm(j) != norm_company:
            continue
        reasons = sorted(set(urteilsgruende(j)))  # #966: je Stelle einmal; #1234: nur Urteile
        if not reasons:
            continue
        for r in reasons:
            reason_counter[r] += 1
        if j.get("title"):
            titles.append(str(j["title"])[:80])

    if not reason_counter:
        return None

    anzahl = len(titles) or sum(reason_counter.values())
    top_grund, _ = reason_counter.most_common(1)[0]
    return {
        "firma": company,
        "aussortiert_anzahl": anzahl,
        "gruende": dict(reason_counter),
        "zaehlweise": ("Stellen je Grund; eine Stelle mit mehreren "
                       "Gründen zählt bei jedem einmal."),
        "beispiel_titel": titles[:5],
        "hinweis": (
            f"Zur Einordnung: bei '{company}' wurden {anzahl} andere "
            f"Stellen aussortiert (häufigster Grund: '{top_grund}'). Die "
            "Gruende gelten je STELLE, nicht für die Firma (#757) — diese "
            "Rolle unvoreingenommen bewerten."
        ),
    }
