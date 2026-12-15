"""Die Ernte eines Browserlaufs nach PBP uebernehmen (#1187 Stufe 2).

## Warum es das gibt

Nach einem Lauf ueber sechs Browser-Quellen (StepStone, XING, Indeed, Google Jobs, Heise, LinkedIn) mit rund 1.300 Rohtreffern
stand keine einzige Stelle in PBP. Vier Ursachen: Die Anleitungen liessen Claude auswaehlen, was "passt" (Stufe 1 hat die Regel
gedreht: im Zweifel eintragen), die Werkzeuge widersprachen sich, **nur LinkedIn hatte einen Sammelweg**, und ein Lauf ohne
Anlage hinterliess nirgends eine Spur — er tauchte weder im Trichter noch in der Langzeit-Auswertung auf.

## Was dieses Modul haelt

Die reinen Teile des gemeinsamen Werkzeugs `browser_treffer_uebernehmen` (tools/jobs.py): der Trichter, sein Text, und die
Frage, ob ein Eintrag einen Anker traegt. Die Anlage selbst laeuft durch `_stelle_uebernehmen` — dieselben Regeln wie
`stelle_manuell_anlegen` und `linkedin_treffer_uebernehmen`; eine zweite Fassung waere das Muster aus #963.

Abgrenzung: `browser_handoff` schreibt die Anleitungen an Claude (vor dem Lauf), `job_scraper/handoff` baut die Such-URLs;
hier steht, was NACH dem Lauf mit der Ernte geschieht. `scraper_runs` (B25) bekommt den Lauf ueber
`Database.record_browser_run`, ohne den Gesundheitszustand der Quelle anzufassen: ein Browserlauf ist kein Scraper-Lauf, und
"0 neu" darf keine Quelle abschalten.
"""
from __future__ import annotations

#: Eine Anzeige ohne Volltext ist trotzdem eine Stelle (Regel "im Zweifel eintragen"); ihren Text holt
#: `stellenbeschreibung_nachladen`. Darunter gilt der Text als nicht gelesen (dieselbe Grenze wie `datenguete`).
URTEILE = ("EMPFOHLEN", "BEDINGT", "NICHT_EMPFOHLEN", "NICHT_BEURTEILBAR")

GRUND_TEXTE = {
    "titel_oder_firma_fehlt": "Titel oder Firma fehlt",
    "kein_anker": "weder Adresse noch Anzeigentext",
    "google_original_fehlt": "Google-Karte ohne Original (weder Detail-Adresse noch Text)",
    "duplikat_aktiv": "schon als aktive Stelle da",
    "duplikat_beworben": "schon eine Bewerbung",
    "blacklist": "Firma steht auf der Blacklist",
    "abgewiesen": "von der Anlage abgewiesen",
    "kein_eintrag": "kein gültiger Eintrag",
}


def trichter_leer() -> dict:
    return {
        "rohtreffer": 0,
        "uebergeben": 0,
        "volltexte_gelesen": 0,
        "angelegt": 0,
        "ohne_volltext": 0,
        "ohne_anker": 0,
        "mit_urteil": 0,
        "nach_lesen_aussortiert": 0,
        "an_grenze_aussortiert": 0,   # #1288: an einer harten Grenze (Entfernung, Vertragsform, Gehalt)
        "grenzfaelle": 0,             # #1288: davon fachlich EMPFOHLEN oder BEDINGT
        "kontakte": 0,
        "uebersprungen": 0,
        "gruende": {},
    }


def hat_anker(url, beschreibung, min_beschreibung: int) -> bool:
    """Adresse oder Anzeigentext - die Stelle muss fuer den Menschen etwas sein, in das er sich einlesen kann (#766)."""
    u = str(url or "").strip().lower()
    return u.startswith(("http://", "https://")) or len(str(beschreibung or "").strip()) >= min_beschreibung


def trichter_text(t: dict) -> str:
    """Der Trichter in einem Satz - ehrlich auch bei Null."""
    teile = [f"{t['rohtreffer']} Rohtreffer", f"{t['uebergeben']} übergeben", f"{t['angelegt']} angelegt"]
    davon = []
    if t.get("ohne_volltext"):
        davon.append(f"{t['ohne_volltext']} ohne Volltext")
    if t.get("ohne_anker"):
        davon.append(f"{t['ohne_anker']} ohne verfolgbaren Anker")
    if davon:
        teile[-1] += f" (davon {', '.join(davon)})"
    if t.get("nach_lesen_aussortiert"):
        teile.append(f"{t['nach_lesen_aussortiert']} nach dem Lesen aussortiert")
    if t.get("an_grenze_aussortiert"):
        satz = f"{t['an_grenze_aussortiert']} an einer harten Grenze aussortiert"
        if t.get("grenzfaelle"):
            satz += f" (davon {t['grenzfaelle']} Grenzfall)" if t["grenzfaelle"] == 1 else f" (davon {t['grenzfaelle']} Grenzfälle)"
        teile.append(satz)
    if t.get("uebersprungen"):
        gruende = ", ".join(f"{GRUND_TEXTE.get(g, g)}: {n}" for g, n in sorted(t["gruende"].items(), key=lambda x: -x[1]))
        teile.append(f"{t['uebersprungen']} nicht übernommen ({gruende})")
    return ", ".join(teile) + "."


def merkmale_aus_treffer(eintrag: dict, *, quelle: str, url: str = "", titel: str = "",
                         beschreibung: str = "") -> dict:
    """Remote-Stufe und Anstellungsform eines Treffers - fuer Browser- UND LinkedIn-Uebernahme (#1298).

    Bis #1298 standen in beiden Werkzeugen `str(remote or "unbekannt")` und `anstellungsart or "festanstellung"`:
    aus `remote: true` wurde "True" (der Rahmen prueft auf "remote"), und ein Freelance-Projekt ohne Angabe
    wurde Festanstellung. Jetzt: Remote ueber `remote_jobspy.normalisieren`, die Art ueber
    `stellenart.form_bestimmen` (Angabe, sonst Portal, sonst Titel). Was nicht verstanden wurde, steht in
    `hinweise` und gehoert in die Antwort - gespeichert wird dann `unbekannt` bzw. die erkannte Art.

    Rueckgabe: {"remote", "stellenart", "stellenart_herkunft", "hinweise": [str]}
    """
    from . import remote_jobspy, stellenart
    remote, remote_hinweis = remote_jobspy.normalisieren(eintrag.get("remote"))
    art = stellenart.form_bestimmen(eintrag.get("anstellungsart"), titel=titel, beschreibung=beschreibung,
                                    quelle=quelle, url=url)
    hinweise = [h for h in (remote_hinweis, art["hinweis"]) if h]
    if art["hinweis"]:
        hinweise[-1] = f"{art['hinweis']} Gespeichert als „{art['form']}“ ({_HERKUNFT_TEXT[art['herkunft']]})."
    return {"remote": remote, "stellenart": art["form"], "stellenart_herkunft": art["herkunft"],
            "hinweise": hinweise}


#: #1479: die Gehaltsarten, die ein Treffer mitgeben darf (gespeicherte Werte, Umschrift).
GEHALT_ARTEN = ("jaehrlich", "monatlich", "taeglich", "stuendlich")
#: #1479: die Feldnamen je Treffer - die Browser-Anleitung nennt sie (`browser_handoff.GEHALT_FELDER`).
GEHALT_FELDNAMEN = ("gehalt_min", "gehalt_max", "gehalt_art", "gehalt_geschaetzt")


def gehalt_aus_treffer(db, job_hash: str, eintrag: dict) -> dict:
    """#1479: Gehalt mit seiner Guete aus einem Browser-/LinkedIn-Treffer - VOR der Pruefung der harten Grenzen.

    Bis hierher konnte Claude ein Gehalt nur in die Beschreibung schreiben; dort entschied die Texterkennung, und ein aus
    Transparenz notierter Portal-Schaetzwert wurde zum belegten Gehalt (und sortierte als `gehalt_zu_niedrig` aus).
    Felder je Treffer: `gehalt_min`, `gehalt_max`, `gehalt_art` (jaehrlich | monatlich | taeglich | stuendlich,
    Vorgabe jaehrlich) und `gehalt_geschaetzt`. **Fehlt `gehalt_geschaetzt`, gilt der Wert als geschaetzt** - lieber
    grau als falsch belegt (#989). Uebergebene Werte haben Vorrang vor der Texterkennung; ein von Hand gesetztes Gehalt
    weist `save_salary_data` ab (#1026).

    Rueckgabe: {} ohne Angabe, sonst {"gehalt": {...}} oder {"gehalt_hinweis": str}.
    """
    roh_min, roh_max = eintrag.get("gehalt_min"), eintrag.get("gehalt_max")
    if roh_min in (None, "") and roh_max in (None, ""):
        return {}
    try:
        g_min = float(roh_min) if roh_min not in (None, "") else float(roh_max)
        g_max = float(roh_max) if roh_max not in (None, "") else g_min
    except (TypeError, ValueError):
        return {"gehalt_hinweis": "gehalt_min/gehalt_max sind keine Zahlen - nicht gespeichert."}
    art = str(eintrag.get("gehalt_art") or "jaehrlich").strip().lower()
    if art not in GEHALT_ARTEN:
        return {"gehalt_hinweis": f"gehalt_art '{art}' unbekannt ({', '.join(GEHALT_ARTEN)}) - nicht gespeichert."}
    if art == "monatlich":
        from .gehalt_extraktion import MONATE_PRO_JAHR
        g_min, g_max, art = round(g_min * MONATE_PRO_JAHR, 2), round(g_max * MONATE_PRO_JAHR, 2), "jaehrlich"
    geschaetzt_roh = eintrag.get("gehalt_geschaetzt")
    geschaetzt = True if geschaetzt_roh is None else str(geschaetzt_roh).strip().lower() not in (
        "false", "0", "nein", "no", "")
    try:
        ok = db.save_salary_data(job_hash, g_min, g_max, art, salary_estimated=1 if geschaetzt else 0)
    except Exception as exc:  # noqa: BLE001 - ein Gehalt kippt keine Anlage
        return {"gehalt_hinweis": f"Gehalt nicht gespeichert: {str(exc)[:100]}"}
    if not ok:
        return {"gehalt_hinweis": "Für diese Stelle ist ein Gehalt von Hand gesetzt - es bleibt."}
    gehalt = {"min": g_min, "max": g_max, "art": art, "geschaetzt": geschaetzt}
    if geschaetzt_roh is None:
        gehalt["hinweis"] = "ohne gehalt_geschaetzt als geschätzt gespeichert"
    return {"gehalt": gehalt}


_HERKUNFT_TEXT = {
    "angabe": "aus der Angabe",
    "quelle": "das Portal führt nur Projekte für Freiberufler",
    "titel": "aus dem Titel erkannt",
    "vorgabe": "Vorgabe, weil nichts anderes bekannt ist",
}


# ── #1288: harte Grenzen schon beim Uebernehmen ─────────────────────────────────────────────────────────────────────
#
# Lauf vom 25.10.2026: von 43 angelegten Stellen blieben 7 aktiv, obwohl der Ort klar ueber der Grenze lag, und 11 mit der
# Bewertung NICHT_EMPFOHLEN. Der Abgleich gleich danach las dieselben Volltexte noch einmal und sortierte genau diese aus.
# Jetzt gilt EINE Regel: dieselben drei Grenzen wie im Abgleich (`browser_handoff.HARTE_GRENZEN`), gerechnet von
# `rahmen.daumen` - der Rechnung, die auch Liste und Fit-Analyse zeigen. Kein eigener Nachbau der Entfernungsregel.

#: Welche Ausschluesse des Rahmens eine harte Grenze sind, und mit welchem Grund aus der Liste sie aussortieren.
#: Die Vertragsform hat zwei Gruende: Zeitarbeit hat einen eigenen, jede andere fremde Form ist ein unpassendes Modell.
GRENZE_GRUND = {
    "entfernung": "zu_weit_entfernt",
    "gehalt": "gehalt_zu_niedrig",
    "vertragsform": "unpassendes_arbeitsmodell",
}

#: Eine Stelle, die Claude aussortiert hat, die aber fachlich passt: der Grenzfall (#1288, Rueckweg aus #1187). Er steht
#: im Dashboard-Bereich "Grenzfälle" mit "Zurückholen" und "Stimmt so" (#1483).
GRENZFALL_URTEILE = ("EMPFOHLEN", "BEDINGT")

#: #1483: die Gruende, die eine harte Grenze sind - die drei Grenzen aus `browser_handoff.HARTE_GRENZEN` mit allen Gruenden,
#: die sie setzen. Abgeleitet aus `GRENZE_GRUND` (was `harte_grenzen` beim Uebernehmen schreibt) plus den beiden
#: Vertragsformen, die der Abgleich-Text nennt. Ein fachlicher Grund (`falsches_system`, `falsches_fachgebiet`, ...) ist
#: keine Grenze: eine so aussortierte Stelle steht unter "Claude hat nach dem Lesen aussortiert", nicht bei den Grenzfaellen.
HARTE_GRUENDE = frozenset(GRENZE_GRUND.values()) | {"zeitarbeit", "befristet"}


def ist_grenzfall(urteil, dismissed_by, is_active, gruende) -> bool:
    """EINE Definition fuer Werkzeug-Antwort, Dashboard-Bereich und Bestaetigen (#1288, geschaerft in #1483).

    Abgeleitet, nicht gespeichert: von Claude aussortiert, fachlich EMPFOHLEN oder BEDINGT UND jeder Grund eine harte Grenze
    (`HARTE_GRUENDE`). `gruende` ist der gespeicherte `dismiss_reason` (Text oder JSON-Liste) oder eine Liste. Holt der
    Mensch die Stelle zurueck oder bestaetigt er sie ("Stimmt so", Herkunft dann "ich"), ist sie kein Grenzfall mehr.
    """
    if int(is_active or 0) or str(dismissed_by or "") != "claude":
        return False
    if str(urteil or "").strip().upper() not in GRENZFALL_URTEILE:
        return False
    from .ablehnungsgruende import gruende_aus_wert
    kerne = [str(g or "").strip().lower() for g in gruende_aus_wert(gruende)]
    kerne = [g for g in kerne if g]
    return bool(kerne) and all(g in HARTE_GRUENDE for g in kerne)


def harte_grenzen(job: dict, criteria: dict | None) -> list[dict]:
    """Die verletzten harten Grenzen einer Stelle: [{"grenze", "grund", "text"}], leer = keine.

    Nur BELEGTE Ausschluesse zaehlen. Eine Entfernung im Toleranzband, ein geschaetztes Gehalt oder eine fehlende Angabe
    ist kein Grund ("Unbekannt ist ein eigener Zustand", #989) - die Stelle bleibt dann aktiv. Der Zweitwohnsitz-Ausweg
    und volles Remote heben die Entfernung auf; beides entscheidet `rahmen.daumen`.
    """
    from . import rahmen
    try:
        marke = rahmen.daumen(job or {}, criteria or {})
    except Exception:  # noqa: BLE001 - eine fehlende Rechnung sortiert nichts aus
        return []
    treffer = []
    for name in marke.get("ausschluesse") or []:
        teil = (marke.get("teile") or {}).get(name) or {}
        if not teil.get("belegt") or name not in GRENZE_GRUND:
            continue
        grund = GRENZE_GRUND[name]
        if name == "vertragsform" and str(job.get("employment_type") or "").strip().lower() == "zeitarbeit":
            grund = "zeitarbeit"
        treffer.append({"grenze": name, "grund": grund, "text": str(teil.get("grund") or "")})
    return treffer


def einordnen_nach_anlage(db, job_hash: str, *, urteil: str = "", grund_roh: str = "", begruendung: str = "",
                          criteria: dict | None = None) -> dict:
    """Was nach der Anlage eines Browser-Treffers mit ihm geschieht (#1288) - fuer Browser- und LinkedIn-Uebernahme.

    Reihenfolge: ein ausdruecklicher Grund von Claude (`aussortieren_grund`) geht vor; sonst die erste verletzte harte
    Grenze; sonst sortiert eine gespeicherte Bewertung NICHT_EMPFOHLEN aus - ohne Grund mit `sonstiges` und der Begruendung
    als Notiz, damit kein Grund erfunden wird. Aussortiert wird mit Herkunft "claude", also mit einem Klick zurueckholbar.

    Rueckgabe: {} (bleibt aktiv) oder {"aussortiert": {...}, "aussortiert_weil": "angabe" | "harte_grenze" | "bewertung",
    "grenzfall": bool, "harte_grenzen": [...]} bzw.
    {"aussortieren_fehlgeschlagen": "..."}.
    """
    from . import ablehnungsgruende as _ag
    from . import aussortieren as _aus
    from . import scoring_kriterien

    urteil = str(urteil or "").strip().upper()
    job = db.get_job(job_hash) or {}
    if criteria is None:
        try:
            criteria = scoring_kriterien.fuer_scoring(db)
        except Exception:  # noqa: BLE001
            criteria = {}
    grenzen = harte_grenzen(job, criteria) if job else []
    notiz = ""
    if grund_roh:
        werte = [str(grund_roh).strip()]
        quelle = "angabe"
    elif grenzen:
        werte = [grenzen[0]["grund"]]
        notiz = "; ".join(g["text"] for g in grenzen if g["text"])
        quelle = "harte_grenze"
    elif urteil == "NICHT_EMPFOHLEN":
        werte = ["sonstiges"]
        notiz = str(begruendung or "").strip() or "Bewertung NICHT_EMPFOHLEN nach dem Lesen."
        quelle = "bewertung"
    else:
        return {}
    pruefung = _ag.gruende_pruefen(db, werte)
    if pruefung["abgeschaltet"] or pruefung["unbekannt"] or not pruefung["gruende"]:
        # #1297: ein abgeschalteter oder unbekannter Grund wird nicht umgedeutet - die Stelle bleibt aktiv.
        antwort = {"aussortieren_fehlgeschlagen": str(_ag.ablehnung_antwort(pruefung).get("fehler", ""))[:160]}
        if grenzen:
            antwort["harte_grenzen"] = grenzen
        return antwort
    gruende = pruefung["gruende"]
    try:
        _aus.aussortieren(db, job_hash, gruende, collect_hints=False, herkunft="claude", notiz=notiz)
    except Exception as exc:  # noqa: BLE001 - die Anlage steht schon
        return {"aussortieren_fehlgeschlagen": str(exc)[:120]}
    ergebnis = {"aussortiert": {"gruende": gruende, "herkunft": "claude"}, "aussortiert_weil": quelle,
                "grenzfall": ist_grenzfall(urteil, "claude", 0, gruende)}
    if grenzen:
        ergebnis["harte_grenzen"] = grenzen
    return ergebnis


# ── #1367 P6: nach der Uebernahme direkt zum Sichten ─────────────────────────────────────────────────────────────────

#: Die Listen-Spruenge im Hash (`#stellen/<kennung>`), die das Dashboard liest (`sprungAusHash` in frontend/src/utils.js).
#: Eine Stellenkennung ist hexadezimal und zwoelf Zeichen lang - diese Woerter koennen keine sein. Ein Test haelt beide
#: Seiten gleich.
LISTE_NEUESTE = "neueste"
LISTE_UNGEPRUEFT = "ungeprueft"


def sichten_schritt(db, angelegt: list, trichter: dict) -> dict:
    """Der naechste Schritt nach einem echten Lauf: wie viele Stellen jetzt zu sichten sind, und wohin (#1367 P6).

    Gezaehlt wird aus der Antwort selbst (aktiv geblieben = angelegt und nicht aussortiert), die Gesamtzahl der
    ungeprueften Stellen aus `stellen_zu_pruefen` - derselben Zahl, die die Dashboard-Karte zeigt.
    """
    from . import dashboard_link, stellen_zu_pruefen

    aktiv = [a for a in angelegt or [] if not a.get("aussortiert")]
    ohne_bewertung = sum(1 for a in aktiv if not a.get("urteil"))
    grenzfaelle = int((trichter or {}).get("grenzfaelle") or 0)
    try:
        ungeprueft = int(stellen_zu_pruefen.uebersicht(db).get("ungeprueft") or 0)
    except Exception:  # noqa: BLE001 - die Zahl ist ein Zusatz, kein Muss
        ungeprueft = None
    link_neu = dashboard_link.dashboard_link("stellen", LISTE_NEUESTE)
    saetze = []
    if aktiv:
        saetze.append(f"Jetzt sichten: {len(aktiv)} neue Stelle(n) aus diesem Lauf stehen aktiv in PBP, die neuesten "
                      f"oben: {link_neu} (auch im Dashboard unter „Stellen zu prüfen“).")
        ohne_text = sum(1 for a in aktiv if a.get("ohne_volltext"))
        if ohne_text:
            saetze.append(f"{ohne_text} ohne Volltext: stellenbeschreibung_nachladen.")
        if ohne_bewertung:
            saetze.append(f"{ohne_bewertung} davon noch ohne Bewertung (nur ungeprüfte: "
                          f"{dashboard_link.dashboard_link('stellen', LISTE_UNGEPRUEFT)}"
                          + (f", insgesamt {ungeprueft} ungeprüft" if ungeprueft else "") + ").")
    if grenzfaelle:
        wort = "Grenzfall (fachlich passend, an einer harten Grenze aussortiert) steht" if grenzfaelle == 1 else (
            "Grenzfälle (fachlich passend, an einer harten Grenze aussortiert) stehen")
        saetze.append(f"{grenzfaelle} {wort} "
                      f"im Dashboard im Bereich „Grenzfälle“ mit „Zurückholen“ und „Stimmt so“: "
                      f"{dashboard_link.dashboard_link('dashboard')}")
    if not saetze:
        saetze.append("Aus diesem Lauf ist keine Stelle aktiv geblieben. Weiter mit der nächsten Quelle; nach der "
                      "letzten den Bericht.")
    else:
        saetze.append("Danach der Bericht: Tabelle der aktiven Stellen mit Bewertung, Kernaussage und was vor einer "
                      "Bewerbung zu klären ist; ein eigener Abgleich dieser Stellen ist nicht nötig.")
    antwort = {"naechster_schritt": " ".join(saetze), "zu_sichten": len(aktiv), "grenzfaelle": grenzfaelle}
    if aktiv:
        antwort["dashboard_link"] = link_neu
    return antwort
