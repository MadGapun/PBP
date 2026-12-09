"""Aufraeumen der Stellenliste nach der Suche - Stufen A bis C, Vorschau zuerst (#1119).

Nach einem Suchlauf steht der Bestand voll unbewerteter Stellen. Gemessen am 29.09.2026: von 25 aussortierten
Stellen waren 22 ohne jede KI entscheidbar. Die Bausteine gab es alle; es fehlte die Verkettung. Dieses Modul
verkettet sie, es erkennt nichts neu:

* **A. Rahmen als Tor** - `rahmen.daumen`: ein BELEGTER Ausschluss (Entfernung ueber der Grenze ohne Vollremote
  und ohne tragenden Zweitwohnsitz, belegtes Gehalt unter dem Minimum, Vertragsform ausserhalb der Stellentypen).
  Ein geschaetzter oder fehlender Wert schliesst nichts aus (#827, #989).
* **B. Dieselbe Anzeige** - nachrechenbar gleich (`stellen_dublette.sicher_gleich`: gleiche URL, oder gleiche
  Firma und gleicher Titel am selben Ort) wie eine aussortierte Stelle, oder dieselbe URL wie eine Bewerbung
  (`find_repost_of_application`, nur der sichere Fall). Eine blosse Aehnlichkeit entscheidet nichts (#951).
* **C. Kein Pflichtbegriff** - `muss_tor.ohne_pflichttreffer` (gespeicherter Fachwert 0), aber NUR mit
  Anzeigentext: ohne Text keine fachliche Aussortierung (#1250).
* **D. Lesen** bleibt bei Claude: die Stellen, die alles passiert haben und noch keine Bewertung tragen, kommen als
  kopierbarer Auftrag zurueck.

Regeln, die nicht weich werden:

* **Vorschau zuerst** (`dry_run=True`): je Treffer Stelle, Stufe, Grund und Begruendung. Angewendet wird mit den
  Gruenden aus der Liste (`zu_weit_entfernt`, `gehalt_zu_niedrig`, `zeitarbeit`, `duplikat`, `bereits_beworben`,
  `falsches_fachgebiet`; eine andere Vertragsform als `sonstiges` MIT Begruendung).
* **Geschuetzt bleibt geschuetzt** (`aussortier_schutz.schutz`): eine zurueckgeholte Stelle und eine mit Bewertung
  EMPFOHLEN/BEDINGT schlaegt keine Regel vor.
* **Nach der Suche** (`nach_suche`) laeuft per Vorgabe nur die Vorschau und meldet die Zahl; angewendet wird nur,
  wenn der Mensch es einschaltet (`SCHALTER` = "anwenden").

Abgrenzung: `aufraeum_runde.py` ist die taegliche Runde fuer BEWERBUNGEN (Nachfass, Abschliessen, Texte
nachladen); hier geht es um die STELLENLISTE. `stellen_automatik.py` entscheidet beim Speichern eines neuen
Treffers (Wiedergaenger); `auto_aussortierung.py` ist die lokale KI.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

STUFE_RAHMEN = "A"
STUFE_DUPLIKAT = "B"
STUFE_PFLICHT = "C"

STUFE_TEXT = {
    STUFE_RAHMEN: "Rahmen passt nicht",
    STUFE_DUPLIKAT: "dieselbe Anzeige",
    STUFE_PFLICHT: "kein Pflichtbegriff",
}

#: Profil-Einstellung: was nach jeder Suche geschieht ("aus", "vorschau", "anwenden").
SCHALTER = "stellen_aufraeumen_nach_suche"
MODI = ("aus", "vorschau", "anwenden")
VORGABE = "vorschau"

#: Wie viele Stellen der Auftrag fuer Stufe D einzeln nennt.
MAX_PROMPT = 25

_GRUND_JE_AUSSCHLUSS = {"entfernung": "zu_weit_entfernt", "gehalt": "gehalt_zu_niedrig"}


def modus(db) -> str:
    try:
        wert = str(db.get_profile_setting(SCHALTER, VORGABE) or VORGABE).strip().lower()
    except Exception:  # noqa: BLE001 - nie die Suche kippen
        return VORGABE
    return wert if wert in MODI else VORGABE


def modus_setzen(db, wert: str) -> str:
    wert = str(wert or "").strip().lower()
    if wert not in MODI:
        raise ValueError(f"Unbekannter Wert '{wert}'. Möglich: {', '.join(MODI)}.")
    db.set_profile_setting(SCHALTER, wert)
    return wert


def _kurz(h) -> str:
    return str(h or "").split(":")[-1]


def _stufe_a(job: dict, krit: dict):
    from . import rahmen
    try:
        marke = rahmen.daumen(job, krit)
    except Exception as exc:  # noqa: BLE001 - eine Stelle kippt nie den Lauf
        logger.debug("Rahmen fuer %s nicht lesbar: %s", job.get("hash"), exc)
        return None
    teile = marke.get("teile") or {}
    for name in marke.get("ausschluesse") or []:
        teil = teile.get(name) or {}
        if not teil.get("belegt"):
            continue
        text = str(teil.get("grund") or "").strip()
        if name in _GRUND_JE_AUSSCHLUSS:
            return _GRUND_JE_AUSSCHLUSS[name], text
        if name == "vertragsform":
            art = str(job.get("employment_type") or "").strip().lower()
            if art == "zeitarbeit":
                return "zeitarbeit", text
            return "sonstiges", text or "Vertragsform passt nicht zu deinen Stellentypen."
    return None


def _dubletten_index(aussortierte: list) -> tuple[dict, dict]:
    """Die aussortierten Stellen nach den beiden NACHRECHENBAREN Schluesseln (#951) - ein Durchlauf statt N x M."""
    from .stellen_dublette import firma_schluessel, titel_schluessel, url_schluessel
    nach_url: dict = {}
    nach_titel: dict = {}
    for j in aussortierte:
        u = url_schluessel(j.get("url"))
        if u:
            nach_url.setdefault(u, j)
        f, t = firma_schluessel(j.get("company")), titel_schluessel(j.get("title"))
        if f and t:
            nach_titel.setdefault((f, t), []).append(j)
    return nach_url, nach_titel


def _stufe_b(job: dict, index: tuple, bewerbungen: list, kanon):
    from .ablehnungsgruende import gruende_aus_wert
    from .stellen_dublette import (firma_schluessel, sicher_gleich,
                                   titel_schluessel, url_schluessel)
    nach_url, nach_titel = index
    kandidaten = []
    u = url_schluessel(job.get("url"))
    if u and u in nach_url:
        kandidaten.append(nach_url[u])
    kandidaten += nach_titel.get((firma_schluessel(job.get("company")),
                                  titel_schluessel(job.get("title"))), [])
    for alt in kandidaten:
        # `sicher_gleich` traegt beide Regeln: gleiche Adresse, oder gleiche Firma und Titel nicht an zwei Orten (#1333).
        if _kurz(alt.get("hash")) == _kurz(job.get("hash")) or not sicher_gleich(job, alt):
            continue
        frueher = gruende_aus_wert(alt.get("dismiss_reason"))
        grund = "bereits_beworben" if "bewerbung_erstellt" in frueher else "duplikat"
        return grund, (f"Dieselbe Anzeige wie die aussortierte Stelle {_kurz(alt.get('hash'))}"
                       + (f" ({', '.join(frueher)})" if frueher else "") + ".")
    if bewerbungen:
        from ..duplicate_detection import find_repost_of_application
        try:
            treffer = find_repost_of_application(job, bewerbungen, kanon=kanon)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Repost-Pruefung: %s", exc)
            treffer = None
        # Nur die identische Adresse: ein Repost mit neuer Adresse kann eine echte zweite Chance sein (#941).
        if treffer and treffer.get("sicher"):
            return "bereits_beworben", (f"Dieselbe Anzeige wie deine Bewerbung vom "
                                        f"{treffer.get('beworben_am') or '?'}.")
    return None


def _stufe_c(job: dict, krit: dict):
    from . import muss_tor
    from .datenguete import hat_beschreibung
    if not muss_tor.ohne_pflichttreffer(job, krit):
        return None
    if not hat_beschreibung(job):  # #1250: ohne Text keine fachliche Aussortierung
        return None
    return "falsches_fachgebiet", "Kein einziger Pflichtbegriff in Titel und Anzeigentext."


def vorschlaege(db, *, max_treffer: int = 0) -> dict:
    """Die Vorschau: welche aktive Stelle trifft welche Stufe - und was bleibt zum Lesen (Stufe D)."""
    from . import aussortier_schutz, passung
    from .scoring_kriterien import fuer_scoring
    try:
        krit = fuer_scoring(db) or {}
    except Exception:  # noqa: BLE001
        krit = {}
    aktive = db.get_active_jobs(exclude_applied=True) or []
    try:
        aussortierte = db.get_dismissed_jobs() or []
    except Exception:  # noqa: BLE001
        aussortierte = []
    try:
        bewerbungen = db.get_applications() or []
    except Exception:  # noqa: BLE001
        bewerbungen = []
    kanon = None
    if bewerbungen:
        try:
            from ..duplicate_detection import firmen_kanon
            kanon = firmen_kanon(db)
        except Exception:  # noqa: BLE001
            kanon = None
    index = _dubletten_index(aussortierte)

    treffer: list = []
    rest: list = []
    geschuetzt = 0
    for job in aktive:
        if aussortier_schutz.schutz(job):
            geschuetzt += 1
            continue
        befund = None
        for stufe, pruefung in ((STUFE_RAHMEN, lambda j: _stufe_a(j, krit)),
                                (STUFE_DUPLIKAT, lambda j: _stufe_b(j, index, bewerbungen, kanon)),
                                (STUFE_PFLICHT, lambda j: _stufe_c(j, krit))):
            erg = pruefung(job)
            if erg:
                befund = (stufe, *erg)
                break
        if befund and (not max_treffer or len(treffer) < max_treffer):
            stufe, grund, begruendung = befund
            treffer.append({"hash": _kurz(job.get("hash")), "titel": job.get("title") or "",
                            "firma": job.get("company") or "", "stufe": stufe,
                            "regel": STUFE_TEXT[stufe], "grund": grund,
                            "begruendung": begruendung})
        elif not befund and passung.zustand_art(job) != passung.BEURTEILT:
            rest.append({"hash": _kurz(job.get("hash")), "titel": job.get("title") or "",
                         "firma": job.get("company") or ""})

    je_stufe = {s: sum(1 for t in treffer if t["stufe"] == s) for s in STUFE_TEXT}
    return {"aktive": len(aktive), "treffer": treffer, "je_stufe": je_stufe,
            "geschuetzt": geschuetzt, "ohne_bewertung": rest}


def prompt_stufe_d(rest: list) -> str:
    """Der kopierbare Auftrag fuer das, was nur Lesen entscheidet (Stufe D)."""
    if not rest:
        return ""
    zeilen = [f"- {r['hash']}: {r['titel']} ({r['firma'] or 'Firma unbekannt'})" for r in rest[:MAX_PROMPT]]
    if len(rest) > MAX_PROMPT:
        zeilen.append(f"- und {len(rest) - MAX_PROMPT} weitere (stellen_anzeigen, nur ungeprüfte)")
    return ("Diese Stellen haben die Aufräum-Regeln passiert, tragen aber noch keine Bewertung. Lies je Stelle "
            "den Anzeigentext (fit_analyse) und speichere eine Bewertung (stelle_urteil_speichern). "
            "Aussortieren nur mit einem Grund aus der Liste:\n" + "\n".join(zeilen))


def anwenden(db, treffer: list, *, herkunft: str = "claude") -> dict:
    """Wendet die Treffer der Vorschau an - je Stelle ihr eigener Grund, der Text als Begruendung."""
    from . import aussortier_schutz
    from .aussortieren import aussortieren
    bearbeitet, uebersprungen = 0, 0
    for t in treffer:
        job = db.get_job(t["hash"])
        if not job or not job.get("is_active") or aussortier_schutz.schutz(job):
            uebersprungen += 1
            continue
        aussortieren(db, t["hash"], [t["grund"]], collect_hints=False, skip_auto_adjust=True,
                     herkunft=herkunft,
                     notiz=f"Aufräumen Stufe {t['stufe']} ({t['regel']}): {t['begruendung']}")
        bearbeitet += 1
    return {"bearbeitet": bearbeitet, "uebersprungen": uebersprungen}


def lauf(db, *, dry_run: bool = True, herkunft: str = "claude", max_treffer: int = 0) -> dict:
    """Vorschau oder Anwenden, mit dem naechsten Schritt (Stufe D) - fuer Werkzeug und Automatik."""
    v = vorschlaege(db, max_treffer=max_treffer)
    antwort = {
        "dry_run": dry_run,
        "aktive_stellen": v["aktive"],
        "anzahl_treffer": len(v["treffer"]),
        "je_stufe": {f"{s} ({STUFE_TEXT[s]})": n for s, n in v["je_stufe"].items()},
        "treffer": v["treffer"],
        "geschuetzt": v["geschuetzt"],
        "ohne_bewertung": len(v["ohne_bewertung"]),
    }
    if v["geschuetzt"]:
        antwort["geschuetzt_hinweis"] = (f"{v['geschuetzt']} Stelle(n) bleiben unangetastet: zurückgeholt oder mit "
                                         "Bewertung „empfohlen“/„bedingt“.")
    if dry_run:
        antwort["hinweis"] = ("Vorschau - nichts wurde verändert. Mit dry_run=False werden die Treffer mit ihrem "
                              "jeweiligen Grund aussortiert (zurückholbar unter Stellen › Aussortiert).")
    else:
        antwort.update(anwenden(db, v["treffer"], herkunft=herkunft))
        # Nach dem Anwenden bleibt genau der Rest - neu gezaehlt waere dieselbe Menge.
    prompt = prompt_stufe_d(v["ohne_bewertung"])
    if prompt:
        antwort["naechster_schritt"] = (f"{len(v['ohne_bewertung'])} Stelle(n) brauchen jetzt das Lesen. "
                                        "Der Auftrag dafür steht in prompt_lesen.")
        antwort["prompt_lesen"] = prompt
    return antwort


def nach_suche(db, such_job_id: str) -> dict | None:
    """Nach einer erfolgreichen Suche: Vorschau (Vorgabe) oder Anwenden (eingeschaltet), Ergebnis in den Such-Job.

    Laeuft NACH den eigenen Regeln und der lokalen KI - was die schon entschieden haben, steht hier nicht mehr an.
    """
    m = modus(db)
    if m == "aus":
        return None
    job = db.get_background_job(such_job_id) if such_job_id else None
    if job is not None and job.get("status") not in ("fertig", "erledigt"):
        return None
    erg = lauf(db, dry_run=(m != "anwenden"), herkunft="automatik")
    if job is not None:
        try:
            result = job.get("result") if isinstance(job.get("result"), dict) else {}
            result["aufraeumen"] = {
                "modus": m,
                "vorgeschlagen": erg["anzahl_treffer"] if m == "vorschau" else 0,
                "aussortiert": erg.get("bearbeitet", 0),
                "ohne_bewertung": erg["ohne_bewertung"],
            }
            db.update_background_job(such_job_id, job.get("status", "fertig"),
                                     progress=job.get("progress", 100),
                                     message=job.get("message", ""), result=result)
        except Exception as exc:  # noqa: BLE001 - die Suche war gut
            logger.warning("Aufräumen: Ergebnis nicht gespeichert: %s", exc)
    return erg
