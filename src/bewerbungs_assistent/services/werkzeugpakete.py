"""Werkzeugpakete (#1455, H50; #1457, H51): wie viel Werkzeug Claude von PBP sieht.

Bei jeder Nachricht schickt PBP die Liste der sichtbaren Werkzeuge an die KI (Grundlast, `services/grundlast.py`). Pakete
blenden ganze Bereiche aus, die gerade niemand braucht. Die KI-Schalter (`ki_zuordnung.py`) beantworten eine ANDERE Frage
(was an Claude gehen darf, Datenschutz) und bleiben davon getrennt: ein Werkzeug, das ein KI-Schalter sperrt, bleibt
sichtbar, damit `ki_gate` Grund und Alternative nennen kann.

Eine Frage, eine Funktion:

* Zuordnung Werkzeug -> Paket und die Rechnung der Sichtbarkeit: `werkzeug_katalog` (`ZUORDNUNG`, `sichtbar`).
* Einstellung lesen, Vorgabe beim ersten Start, setzen und melden: hier (`pakete_lesen`, `setzen`). Das Werkzeug
  `werkzeugpakete` und der REST-Endpunkt `/api/werkzeugpakete` rufen dieselben Funktionen (Setzer und Leser, Lehre 4).
* Anteil je Paket an der Grundlast: zur Laufzeit gemessen (`messung`), einmal je Prozess und Werkzeugliste.
* Der gefuehrte Hinweis, wenn ein Paket aus ist (Grund und Link): `auskunft`, `hinweis_text` -- fuer
  `pbp_capabilities`, `dashboard_saetze` und die Prompts.

Vorgaben (Einstellung `werkzeugpakete` fehlt):

* Bestehende Installation (es gibt schon Daten: ein Profil, Stellen, Bewerbungen oder Dokumente): ALLES, genau der
  bisherige Umfang, dazu der einmalige Hinweis (`werkzeugpakete_hinweis`). Begruendung: die Einstellung gibt es erst ab
  1.9; fehlt sie in einer Datenbank mit Daten, hat diese Datenbank schon mit einer Fassung ohne Pakete gearbeitet.
  Update-Grundsatz: Einstellungen und Umfang der letzten stabilen Fassung bleiben.
* Frische Datenbank (keine Daten): `grund`, `einrichten`, `suchen`, damit "Starte die Ersterfassung" sofort traegt.
* Die Vorgabe wird beim ersten Lesen GESPEICHERT: eine frische Installation hat eine Stunde spaeter Daten und waere sonst
  beim naechsten Start "bestehend".
* Unlesbar (kaputter Wert, unbekannte Kennung): ALLES, ohne den Wert zu ueberschreiben (im Zweifel nichts wegnehmen).
"""
from __future__ import annotations

import os

from . import werkzeug_katalog as _k
from .werkzeug_katalog import PAKETE, WIRKUNG_SATZ

EINSTELLUNG = "werkzeugpakete"
HINWEIS_EINSTELLUNG = "werkzeugpakete_hinweis"

#: Vorgabe einer frischen Installation (#1455).
VORGABE_NEU = ("grund", "einrichten", "suchen")

#: Anzeigename, ein Satz, was drin ist, und Beispielsaetze, an denen der Mensch den Bereich wiedererkennt.
INFO: dict = {
    "grund": {
        "name": "Immer dabei",
        "beschreibung": "Das Nötigste für jeden Tag: Profilstand, Stellen ansehen und einordnen, Bewerbungen anlegen "
                        "und ihren Status ändern, Aufgaben und Termine.",
        "beispiele": ["Was steht als Nächstes an?", "Zeig mir meine neuen Stellen.",
                      "Ich habe mich beworben, trag das bitte ein."],
    },
    "einrichten": {
        "name": "Profil einrichten",
        "beschreibung": "Profil im Gespräch aufbauen, Lebenslauf einlesen, Berufserfahrung, Fähigkeiten und "
                        "Suchbegriffe pflegen.",
        "beispiele": ["Starte die Ersterfassung.", "Lies meinen Lebenslauf ein.", "Ergänze meine Suchbegriffe."],
    },
    "suchen": {
        "name": "Stellen suchen und sichten",
        "beschreibung": "Quellen, Filter, Punkte und Aussortieren: alles, um viele Stellen zu finden und zu sichten.",
        "beispiele": ["Sortiere alle Stellen in Zeitarbeit aus.", "Welche Quellen liefern gerade nichts?",
                      "Speichere einen Filter für Stellen ohne Homeoffice."],
    },
    "bewerben": {
        "name": "Bewerbungen und Unterlagen",
        "beschreibung": "Anschreiben und Lebenslauf zur Stelle, Firmenrecherche, Stilarchiv und alles, was eine "
                        "Bewerbung ausführlich bearbeitet.",
        "beispiele": ["Exportiere mein Anschreiben für die Stelle von gestern.",
                      "Passe meinen Lebenslauf an diese Stelle an.", "Recherchiere die Firma, bevor ich mich bewerbe."],
    },
    "dokumente": {
        "name": "Dokumente und Mails",
        "beschreibung": "Hochgeladene Dokumente und Mails lesen, zuordnen und archivieren.",
        "beispiele": ["Ordne meine neuen Dokumente den Bewerbungen zu.", "Lies die Absage, die ich hochgeladen habe.",
                      "Zeig mir die Mails zu dieser Bewerbung."],
    },
    "nachfassen": {
        "name": "Kontakte, Termine, Aufgaben",
        "beschreibung": "Kontakte, Nachfassen, Aufgaben und Termine im Detail, Kosten und Referenzen.",
        "beispiele": ["Plane ein Nachfassen in einer Woche.", "Leg die Ansprechpartnerin als Kontakt an.",
                      "Erfasse die Fahrtkosten für das Gespräch."],
    },
    "auswerten": {
        "name": "Auswerten und Training",
        "beschreibung": "Statistik, Bewerbungsbericht, Interview-Nachgang und was PBP aus deinen Entscheidungen lernt.",
        "beispiele": ["Erstelle meinen Bewerbungsbericht.", "Woran scheitern meine Bewerbungen?",
                      "Halte fest, wie das Interview lief."],
    },
    "system": {
        "name": "Einstellungen und Technik",
        "beschreibung": "Updates, Sicherungen, lokale KI, Elwosa, Speicher, Ablehnungsgründe und mehrere Profile.",
        "beispiele": ["Leg eine Sicherung an.", "Gibt es ein Update?", "Wechsle zu meinem zweiten Profil."],
    },
}

#: Die Voreinstellungen (G167 waehlt aus). `schritt` kommt mit G168 (#1458).
VOREINSTELLUNGEN = (
    {"id": "sparsam", "name": "Sparsam", "pakete": ("grund",)},
    {"id": "schritt", "name": "Passend zum Schritt", "waehlbar": False,
     "grund_nicht_waehlbar": "Kommt mit einer späteren Version."},
    {"id": "alles", "name": "Alles", "pakete": PAKETE},
    {"id": "eigene", "name": "Eigene Auswahl"},
)


class PaketFehler(ValueError):
    """Unbekannte Kennung oder nicht waehlbare Voreinstellung; die Nachricht ist fuer Menschen."""


# ── Lesen und Vorgabe ─────────────────────────────────────────────────────────────────────────────────────────────

def bestehende_installation(db) -> bool:
    """Hat diese Datenbank schon Daten (Profil, Stellen, Bewerbungen, Dokumente)? Dann kommt sie aus einer Fassung ohne
    Pakete. Eine Tabelle, die sich nicht lesen laesst, zaehlt als "Daten vorhanden" (im Zweifel nichts wegnehmen)."""
    conn = db.connect()
    for tabelle in ("profile", "jobs", "applications", "documents"):
        try:
            if conn.execute(f"SELECT 1 FROM {tabelle} LIMIT 1").fetchone():  # noqa: S608 - feste Namen
                return True
        except Exception:  # noqa: BLE001
            return True
    return False


def _ordnen(pakete) -> list:
    menge = set(pakete) | {"grund"}
    return [p for p in PAKETE if p in menge]


def pakete_lesen(db) -> dict:
    """Die geltenden Pakete und woher sie kommen: `gespeichert`, `vorgabe_neu`, `vorgabe_bestehend` oder `unlesbar`.

    Fehlt die Einstellung, wird die Vorgabe jetzt festgelegt und gespeichert (siehe Modulkopf).
    """
    try:
        wert = db.get_setting(EINSTELLUNG, None)
    except Exception:  # noqa: BLE001 - kaputtes JSON
        return {"pakete": list(PAKETE), "quelle": "unlesbar"}
    if wert is None:
        try:
            bestehend = bestehende_installation(db)
        except Exception:  # noqa: BLE001
            return {"pakete": list(PAKETE), "quelle": "unlesbar"}
        pakete = list(PAKETE) if bestehend else list(VORGABE_NEU)
        try:
            db.set_setting(EINSTELLUNG, pakete)
            if bestehend:
                db.set_setting(HINWEIS_EINSTELLUNG, True)
        except Exception:  # noqa: BLE001 - nicht speicherbar: dann gilt die Vorgabe eben nur jetzt
            pass
        return {"pakete": pakete, "quelle": "vorgabe_bestehend" if bestehend else "vorgabe_neu"}
    if not isinstance(wert, list) or not wert or any(not isinstance(p, str) or p not in PAKETE for p in wert):
        return {"pakete": list(PAKETE), "quelle": "unlesbar"}
    return {"pakete": _ordnen(wert), "quelle": "gespeichert"}


def beim_start(db) -> list:
    """Die Pakete, mit denen der Server startet. `BA_WERKZEUGPAKETE` (`alles` oder eine Liste mit Kommas) ueberstimmt die
    Einstellung, ohne sie zu aendern: die Testsuite ruft jedes Werkzeug direkt auf (wie `BA_EXPERTENMODUS`)."""
    umgebung = os.environ.get("BA_WERKZEUGPAKETE", "").strip()
    if umgebung:
        if umgebung == "alles":
            pakete_lesen(db)  # die Vorgabe trotzdem festlegen: der erste Start entscheidet "bestehend" oder "neu"
            return list(PAKETE)
        return _ordnen(p.strip() for p in umgebung.split(",") if p.strip() in PAKETE)
    return pakete_lesen(db)["pakete"]


def voreinstellung_von(pakete) -> str:
    menge = set(pakete) | {"grund"}
    if menge == {"grund"}:
        return "sparsam"
    if menge == set(PAKETE):
        return "alles"
    return "eigene"


def hinweis_offen(db) -> bool:
    try:
        return db.get_setting(HINWEIS_EINSTELLUNG, False) is True
    except Exception:  # noqa: BLE001
        return False


def hinweis_gesehen(db) -> dict:
    db.set_setting(HINWEIS_EINSTELLUNG, False)
    return {"hinweis_nach_update": False}


def in_kraft(db, mcp=None) -> list:
    """Die Pakete, die Claude gerade sieht: die des laufenden Servers, sonst die gespeicherte Einstellung."""
    ziel = mcp if mcp is not None else _k._SERVER["mcp"]
    return _ordnen(_k._pakete_in_kraft(ziel, db))


def aus(db, mcp=None) -> list:
    an = set(in_kraft(db, mcp))
    return [p for p in PAKETE if p not in an]


# ── Messung ───────────────────────────────────────────────────────────────────────────────────────────────────────

_MESSUNG: dict = {"schluessel": None, "ergebnis": None}


def messung(mcp=None) -> dict | None:
    """Zeichen und Werkzeuge je Paket im Normalbetrieb (ohne Expertenmodus), gemessen an der Werkzeugliste des Servers.

    Einmal je Prozess und Werkzeugliste: die Liste der registrierten Namen ist der Schluessel; aendert sie sich, wird neu
    gemessen. Ohne Server (Dashboard allein gestartet) oder bei einem Fehler: None ("nicht gemessen").
    """
    ziel = mcp if mcp is not None else _k._SERVER["mcp"]
    if ziel is None:
        return None
    try:
        from . import grundlast
        werkzeuge = grundlast.registrierte_werkzeuge_sync(ziel)
        schluessel = (id(getattr(ziel, "_mcp", ziel)), tuple(sorted(t.name for t in werkzeuge)))
        if _MESSUNG["schluessel"] == schluessel:
            return _MESSUNG["ergebnis"]
        je = grundlast.zeichen_je_werkzeug(werkzeuge)
    except Exception:  # noqa: BLE001 - Unbekannt ist ein eigener Zustand
        return None
    pakete = {p: {"werkzeuge": 0, "zeichen": 0, "werkzeuge_experten": 0, "zeichen_experten": 0} for p in PAKETE}
    ohne = {"werkzeuge": 0, "zeichen": 0}
    for name, zeichen in je.items():
        p = _k.paket(name)
        ziel_p = pakete.get(p) if p else None
        if ziel_p is None:
            ohne["werkzeuge"] += 1
            ohne["zeichen"] += zeichen
            continue
        if _k.ausgeblendet(name):
            ziel_p["werkzeuge_experten"] += 1
            ziel_p["zeichen_experten"] += zeichen
        else:
            ziel_p["werkzeuge"] += 1
            ziel_p["zeichen"] += zeichen
    alle = sum(v["zeichen"] for v in pakete.values()) + ohne["zeichen"]
    for v in pakete.values():
        v["anteil"] = round(100 * v["zeichen"] / alle) if alle else None
    ergebnis = {"pakete": pakete, "ohne_paket": ohne, "zeichen_alle": alle}
    _MESSUNG.update(schluessel=schluessel, ergebnis=ergebnis)
    return ergebnis


def _zeichen_an(m: dict | None, pakete) -> int | None:
    if not m:
        return None
    menge = set(pakete) | {"grund"}
    return sum(v["zeichen"] for p, v in m["pakete"].items() if p in menge) + m["ohne_paket"]["zeichen"]


def _anteil(m: dict | None, pakete) -> int | None:
    z = _zeichen_an(m, pakete)
    return round(100 * z / m["zeichen_alle"]) if m and m["zeichen_alle"] else None


# ── Anzeigen und Setzen (Werkzeug und REST) ───────────────────────────────────────────────────────────────────────

def anzeigen(db, mcp=None) -> dict:
    """Der Zustand, so wie Werkzeug und Dashboard ihn zeigen (Vertrag `/api/werkzeugpakete`)."""
    from .dashboard_link import einstellung_link
    gelesen = pakete_lesen(db)
    an = set(gelesen["pakete"])
    m = messung(mcp)
    pakete = []
    for p in PAKETE:
        werte = m["pakete"][p] if m else None
        pakete.append({
            "id": p, "name": INFO[p]["name"], "beschreibung": INFO[p]["beschreibung"],
            "beispiele": list(INFO[p]["beispiele"]),
            "an": p in an, "abschaltbar": p != "grund",
            "werkzeuge": werte["werkzeuge"] if werte else None,
            "zeichen": werte["zeichen"] if werte else None,
            "anteil": werte["anteil"] if werte else None,
            "link": einstellung_link(paket=p),
        })
    voreinstellungen = []
    for v in VOREINSTELLUNGEN:
        eintrag = {"id": v["id"], "name": v["name"], "waehlbar": v.get("waehlbar", True)}
        if "grund_nicht_waehlbar" in v:
            eintrag["grund_nicht_waehlbar"] = v["grund_nicht_waehlbar"]
        if "pakete" in v:
            eintrag["pakete"] = list(v["pakete"])
            eintrag["anteil"] = _anteil(m, v["pakete"])
        voreinstellungen.append(eintrag)
    return {
        "pakete": pakete,
        "voreinstellung": voreinstellung_von(an),
        "voreinstellungen": voreinstellungen,
        "quelle": gelesen["quelle"],
        "grundlast": {
            "zeichen_an": _zeichen_an(m, an),
            "zeichen_alle": m["zeichen_alle"] if m else None,
            "anteil_an": _anteil(m, an),
            "gemessen": m is not None,
            "einheit": "Zeichen",
        },
        "wirkung": WIRKUNG_SATZ,
        "hinweis_nach_update": hinweis_offen(db),
        "link": einstellung_link(),
    }


def normalisieren(voreinstellung: str | None = None, pakete=None) -> list:
    """Aus einer Voreinstellung ODER einer Paketliste die zu speichernde Liste; `grund` immer dabei."""
    if voreinstellung:
        for v in VOREINSTELLUNGEN:
            if v["id"] == voreinstellung:
                if not v.get("waehlbar", True):
                    raise PaketFehler(f"„{v['name']}“ ist noch nicht wählbar: {v['grund_nicht_waehlbar']}")
                if "pakete" not in v:
                    raise PaketFehler("„Eigene Auswahl“ entsteht aus der Liste der Pakete; gib die Pakete an.")
                return list(v["pakete"])
        raise PaketFehler(f"Unbekannte Voreinstellung „{voreinstellung}“. Möglich: sparsam, alles, "
                          "oder eine Liste von Paketen.")
    if pakete is None:
        raise PaketFehler("Gib eine Voreinstellung (sparsam, alles) oder eine Liste von Paketen an.")
    if isinstance(pakete, str):
        pakete = [p.strip() for p in pakete.split(",") if p.strip()]
    unbekannt = [p for p in pakete if p not in PAKETE]
    if unbekannt:
        raise PaketFehler(f"Unbekanntes Paket: {', '.join(map(str, unbekannt))}. Möglich: {', '.join(PAKETE)}.")
    return _ordnen(pakete)


def setzen(db, voreinstellung: str | None = None, pakete=None, mcp=None) -> dict:
    """Speichert die Auswahl, stellt die Sichtbarkeit im laufenden Server um und meldet es jeder KI-Sitzung.

    Der EINZIGE Setzer (Werkzeug und REST-PUT rufen ihn); ein Link schaltet nie selbst. Wirft `PaketFehler`.
    """
    liste = normalisieren(voreinstellung, pakete)
    db.set_setting(EINSTELLUNG, liste)
    gemeldet = None
    ziel = mcp if mcp is not None else _k._SERVER["mcp"]
    if ziel is not None:
        try:
            gemeldet = _k.sichtbarkeit_umschalten(ziel, None, liste)
        except Exception:  # noqa: BLE001 - gespeichert ist es; der Neustart wirkt in jedem Fall
            gemeldet = None
    antwort = anzeigen(db, mcp)
    antwort["gemeldet"] = gemeldet
    return antwort


# ── Der gefuehrte Hinweis bei einem abgeschalteten Paket (#1457, H51) ─────────────────────────────────────────────

def auskunft(paket: str, m: dict | None = None, kategorien=None) -> dict:
    """Grund in zwei Saetzen, Beispiele, Anteil und Link zum Schalter fuer EIN abgeschaltetes Paket."""
    from .dashboard_link import einstellung_link
    info = INFO[paket]
    anteil = m["pakete"][paket]["anteil"] if m else None
    eintrag = {
        "paket": paket,
        "name": info["name"],
        "an": False,
        "grund": (f"Der Bereich „{info['name']}“ ist in PBP ausgeschaltet, damit Claude bei jeder Nachricht weniger "
                  "mitlesen muss. Seine Werkzeuge sind deshalb gerade nicht sichtbar."),
        "beispiele": list(info["beispiele"]),
        "anteil": anteil,
        "link": einstellung_link(paket=paket),
        "naechster_schritt": (
            "Nenne dem Menschen den Grund und den Link; dort schaltet er den Bereich mit einem Klick ein. Weiche nicht "
            "auf andere Wege aus. Nur auf seinen ausdrücklichen Wunsch selbst einschalten: "
            f"werkzeugpakete(aktion='setzen', pakete=[...], bestaetigt=True)."),
        "wirkung": WIRKUNG_SATZ,
    }
    if kategorien is not None:
        eintrag["kategorien"] = list(kategorien)
    return eintrag


def hinweis_text(pakete_aus) -> str:
    """Der Hinweis als Text (Prompts): ein Absatz, der vor allem anderen steht."""
    from .dashboard_link import einstellung_link
    pakete_aus = [p for p in PAKETE if p in set(pakete_aus)]
    if not pakete_aus:
        return ""
    namen = " und ".join(f"„{INFO[p]['name']}“" for p in pakete_aus)
    links = ", ".join(einstellung_link(paket=p) for p in pakete_aus)
    mehrzahl = len(pakete_aus) > 1
    return (
        "ZUERST (Werkzeugpakete): Für diesen Ablauf braucht PBP "
        + ("die Bereiche " if mehrzahl else "den Bereich ") + namen + ", "
        + ("die gerade ausgeschaltet sind" if mehrzahl else "der gerade ausgeschaltet ist")
        + "; deren Werkzeuge siehst du deshalb nicht. Sag das dem Menschen zuerst in zwei Sätzen und gib den Link "
        f"zum Schalter weiter: {links} . Schritte mit diesen Werkzeugen gehen erst, wenn der Bereich an ist; weiche "
        "dort nicht auf andere Wege aus. Nur auf ausdrücklichen Wunsch selbst einschalten: "
        f"werkzeugpakete(aktion='setzen', pakete=[...], bestaetigt=True). {WIRKUNG_SATZ}\n\n")


# ── Prompts: welche Pakete ein Ablauf braucht ────────────────────────────────────────────────────────────────────
#
# Je Prompt die Pakete (ausser `grund`), deren Werkzeuge sein Text nennt. Ein Test rendert jeden Prompt und haelt die
# genannten Werkzeuge gegen diese Tabelle (in beiden Richtungen: kein Werkzeug ohne sein Paket, kein Paket ohne Werkzeug).
PROMPT_PAKETE: dict = {
    "ablehnungs_coaching": ("bewerben", "auswerten"),
    "auto_bewerbung": (),
    "bewerbung_schreiben": ("einrichten", "suchen", "bewerben"),
    "bewerbung_vorbereitung": ("bewerben", "dokumente"),
    "bewerbungs_uebersicht": ("auswerten",),
    "dokumente_verarbeiten": ("einrichten", "bewerben", "dokumente"),
    "elwosa_antworten": ("system",),
    "elwosa_linie_lehren": ("system",),
    "elwosa_pause_anfordern": ("system",),
    "elwosa_status_anzeigen": ("system",),
    "elwosa_zurueckholen": ("system",),
    "ersterfassung": ("einrichten",),
    "faq": ("einrichten",),
    "gehaltsverhandlung": ("einrichten", "suchen", "bewerben"),
    "interview_simulation": ("einrichten", "bewerben"),
    "interview_vorbereitung": ("einrichten", "bewerben", "auswerten"),
    "jobsuche_workflow": ("einrichten", "suchen"),
    "netzwerk_strategie": ("nachfassen",),
    "problem_melden": ("suchen", "system"),
    "profil_analyse": (),
    "profil_erweiterung": ("einrichten",),
    "profil_sync": ("einrichten",),
    "profil_ueberpruefen": ("einrichten",),
    "stellen_abgleich": ("einrichten", "suchen", "dokumente"),
    "tipps_und_tricks": ("einrichten", "suchen", "bewerben", "nachfassen", "auswerten"),
    "willkommen": ("einrichten", "suchen", "bewerben", "nachfassen"),
}


def prompt_hinweis(db, prompt: str, mcp=None) -> str:
    """Leer, wenn alle Pakete des Prompts an sind; sonst der Hinweis, der vor dem Prompt steht."""
    noetig = PROMPT_PAKETE.get(prompt, ())
    if not noetig:
        return ""
    fehlen = [p for p in noetig if p in set(aus(db, mcp))]
    return hinweis_text(fehlen)


def verweise_aus(text: str, db, mcp=None) -> list:
    """Auskuenfte zu ausgeschalteten Paketen, deren Werkzeuge `text` nennt (Werkzeugantworten mit "naechster Schritt")."""
    import re
    ausgeschaltet = set(aus(db, mcp))
    if not ausgeschaltet or not text:
        return []
    genannt = {_k.paket(w) for w in re.findall(r"[a-z][a-z0-9_]+", text)}
    return [auskunft(p) for p in PAKETE if p in genannt and p in ausgeschaltet]
