"""Eine Stelle aus einer abgelegten Anzeige anlegen, ohne Claude (#1459, #766).

Bis 1.9.0-beta.1 endete die Ablage auf der Startseite bei einer Stellenanzeige mit „Anzeige ansehen“ und dem Weg
mit Claude. Wer PBP ohne Claude nutzt, musste die Stelle von Hand abtippen — und die Anzeige hing danach an nichts:
ein Dokument galt nur ueber eine BEWERBUNG als Anker (Dokument -> Bewerbung -> Stelle), und vor der Bewerbung gibt
es keine. Die Stelle war damit „ohne Anker“, obwohl das Original daneben lag.

Was hier gilt:

* **Das Dokument ist der Anker** (#766): nach dem Anlegen steht die Kennung der Stelle am Dokument
  (`documents.linked_job_hash`); `stellen_anker._hat_dokument` liest sie. Die Stelle ist damit verfolgbar, auch ohne
  Adresse und ohne Ansprechpartner.
* **Ein Schreibweg:** angelegt wird ueber `stelle_manuell_anlegen` (tools/jobs.py, Rumpf `_stelle_uebernehmen`) —
  mit Sperrliste, Dubletten-Stufen, Wiedergaenger, Bewertung und Entfernung. Hier steht KEINE zweite Fassung dieser
  Regeln; `_werkzeuge` holt die Funktion aus dem Modul, ohne einen Server zu starten.
* **PBP raet nicht:** `vorschlag` liest Titel, Firma, Ort und Adresse aus dem Text, wo sie als solche erkennbar sind,
  und sagt, welche es gefunden hat. Leer bleibt, was nicht dasteht. Angelegt wird erst, wenn der Mensch die Angaben
  gesehen und „Stelle anlegen“ gedrueckt hat; Titel und Firma sind Pflicht.
* **Eine Dublette wird nicht verdeckt:** meldet die Anlage eine vorhandene Stelle, kann der Mensch die Anzeige an
  DIESE haengen (`verknuepfen`), statt eine zweite anzulegen.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Optional

logger = logging.getLogger(__name__)

_GESCHLECHT = re.compile(r"\((?:m|w|d|f|x|div)(?:\s*/\s*(?:m|w|d|f|x|div)){1,3}\)|\b[mwd]/[mwd]/[mwd]\b", re.IGNORECASE)
_TITEL_FELD = re.compile(
    r"^\s*(?:position|stelle|stellenbezeichnung|stellentitel|jobtitel|job\s*title|vakanz|rolle)\s*[:\-]\s*(.+)$",
    re.IGNORECASE)
_FIRMA_FELD = re.compile(
    r"^\s*(?:firma|unternehmen|arbeitgeber|auftraggeber|company|employer)\s*[:\-]\s*(.+)$", re.IGNORECASE)
_ORT_FELD = re.compile(
    r"^\s*(?:arbeitsort|einsatzort|standort|dienstsitz|dienstort|ort|location)\s*[:\-]\s*(.+)$", re.IGNORECASE)
_RECHTSFORM = re.compile(
    r"\b(?:GmbH(?:\s*&\s*Co\.?\s*KG)?|mbH|AG|SE|KGaA|KG|OHG|e\.\s?V\.|eG|Ltd\.?|Inc\.?|GbR|UG)(?=$|[\s,.;)])")
_URL = re.compile(r"https?://[^\s<>\"')]+", re.IGNORECASE)
_PRAEFIX = re.compile(r"^\s*(?:stellenanzeige|stellenangebot|jobangebot|ausschreibung)\s*[:\-]\s*", re.IGNORECASE)

#: Wie viele Zeilen vom Anfang gelesen werden — Kopf und Eckdaten stehen oben.
KOPF_ZEILEN = 40


def _zeilen(text: str) -> list[str]:
    return [z.strip() for z in (text or "").splitlines() if z.strip()][:KOPF_ZEILEN]


def _sauber(wert: str, laenge: int = 120) -> str:
    wert = re.sub(r"\s+", " ", (wert or "")).strip(" \t-–—|:;,")
    return wert[:laenge].strip()


def kopf_aus_text(text: str) -> dict:
    """Titel, Firma, Ort und Adresse, soweit der Text sie als solche nennt.

    Rueckgabe: ``{"titel", "firma", "ort", "url", "gefunden": [Feldnamen]}`` — leere Felder sind NICHT gefunden.
    """
    from .stellenangebot_erkennung import nennt_eine_rolle

    zeilen = _zeilen(text)
    felder = {"titel": "", "firma": "", "ort": "", "url": ""}
    for z in zeilen:
        if not felder["titel"]:
            m = _TITEL_FELD.match(z)
            if m:
                felder["titel"] = _sauber(m.group(1))
        if not felder["firma"]:
            m = _FIRMA_FELD.match(z)
            if m:
                felder["firma"] = _sauber(m.group(1), 80)
        if not felder["ort"]:
            m = _ORT_FELD.match(z)
            if m:
                felder["ort"] = _sauber(m.group(1), 80)
    if not felder["titel"]:
        # Eine Zeile mit Geschlechtsangabe ist in deutschen Anzeigen der Titel; sonst die erste kurze Zeile mit Rolle.
        kandidat = next((z for z in zeilen if _GESCHLECHT.search(z) and len(z) <= 140), "")
        if not kandidat:
            kandidat = next((z for z in zeilen if len(z) <= 100 and nennt_eine_rolle(z)), "")
        felder["titel"] = _sauber(_PRAEFIX.sub("", kandidat))
    if not felder["firma"]:
        kandidat = next((z for z in zeilen if len(z) <= 80 and _RECHTSFORM.search(z)
                         and not _GESCHLECHT.search(z)), "")
        felder["firma"] = _sauber(kandidat, 80)
    m = _URL.search(text or "")
    if m:
        felder["url"] = m.group(0).rstrip(".,;:")
    felder["gefunden"] = [k for k in ("titel", "firma", "ort", "url") if felder[k]]
    return felder


def _dokument(db: Any, dokument_id: str) -> Optional[dict]:
    return db.get_document(str(dokument_id), db.get_active_profile_id())


def _verknuepfte_stelle(db: Any, dok: dict) -> Optional[dict]:
    h = (dok or {}).get("linked_job_hash") or ""
    if not h:
        return None
    job = db.get_job(h)
    return job or None


def _stelle_kurz(job: dict) -> dict:
    from .typed_ids import kurz_job_kennung
    return {"hash": job.get("hash") or "", "id": kurz_job_kennung(job.get("hash") or ""),
            "titel": job.get("title") or "", "firma": job.get("company") or "",
            "aktiv": bool(job.get("is_active", 1))}


def vorschlag(db: Any, dokument_id: str) -> dict:
    """Was PBP fuer die Stelle aus dem Dokument vorschlaegt. Schreibt nichts."""
    dok = _dokument(db, dokument_id)
    if not dok:
        return {"status": "nicht_gefunden", "nachricht": "Das Dokument gibt es nicht (mehr)."}
    vorhanden = _verknuepfte_stelle(db, dok)
    text = dok.get("extracted_text") or ""
    kopf = kopf_aus_text(text)
    return {
        "status": "ok",
        "dokument": {"id": dok["id"], "dateiname": dok.get("filename") or "", "hat_text": bool(text.strip())},
        "felder": {k: kopf[k] for k in ("titel", "firma", "ort", "url")},
        "gefunden": kopf["gefunden"],
        "schon_angelegt": _stelle_kurz(vorhanden) if vorhanden else None,
    }


class _Sammler:
    """Nimmt die Werkzeuge eines Moduls entgegen, ohne Server (nur `mcp.tool` wird gebraucht)."""

    def __init__(self):
        self.werkzeuge: dict = {}

    def tool(self, *args, **kwargs):
        if args and callable(args[0]):
            self.werkzeuge[args[0].__name__] = args[0]
            return args[0]
        name = kwargs.get("name")

        def deko(fn):
            self.werkzeuge[name or fn.__name__] = fn
            return fn
        return deko


_WERKZEUGE: dict = {}


def _werkzeuge(db: Any) -> dict:
    """Die Werkzeuge aus tools/jobs.py fuer diese Datenbank (einmal je Datenbank gebaut)."""
    eintrag = _WERKZEUGE.get(id(db))
    if eintrag is None or eintrag[0] is not db:
        from ..tools import jobs as _jobs
        sammler = _Sammler()
        _jobs.register(sammler, db, logger)
        _WERKZEUGE.clear()      # immer nur die aktuelle Datenbank halten
        eintrag = (db, sammler.werkzeuge)
        _WERKZEUGE[id(db)] = eintrag
    return eintrag[1]


def dokument_fuer_anlage(db: Any, dokument_id: str) -> dict:
    """Darf aus diesem Dokument eine Stelle werden? Schreibt nichts (#1466).

    Gefragt von BEIDEN Wegen, bevor etwas angelegt wird: vom Werkzeug `stelle_manuell_anlegen(dokument_id=...)`
    und von `anlegen` (Dashboard). Ein Dokument eines anderen Profils gilt als nicht vorhanden.
    Rueckgabe: ``{"status": "ok", "dokument": {...}}`` oder ``nicht_gefunden`` / ``schon_angelegt`` mit Satz.
    """
    dok = _dokument(db, dokument_id) if str(dokument_id or "").strip() else None
    if not dok:
        return {"status": "nicht_gefunden", "dokument_id": str(dokument_id or ""),
                "nachricht": "Das Dokument gibt es nicht (mehr) — oder es gehört zu einem anderen Profil. "
                             "Es wurde nichts angelegt."}
    vorhanden = _verknuepfte_stelle(db, dok)
    if vorhanden:
        return {"status": "schon_angelegt", "stelle": _stelle_kurz(vorhanden),
                "nachricht": "Aus dieser Anzeige gibt es schon eine Stelle. Es wurde keine zweite angelegt."}
    return {"status": "ok", "dokument": dok}


def nach_anlage_verknuepfen(db: Any, dok: dict, ergebnis: dict) -> dict:
    """Haengt das Dokument an die eben angelegte Stelle und traegt das ins Ergebnis ein (#1466, #1459).

    Der EINE Schritt nach der Anlage fuer Werkzeug und Dashboard. Wurde nichts angelegt (Dublette, Sperrliste),
    bleibt das Dokument unverknuepft, und das Ergebnis sagt es.
    """
    kurz = {"id": dok["id"], "dateiname": dok.get("filename") or ""}
    if not (isinstance(ergebnis, dict) and ergebnis.get("status") == "angelegt" and ergebnis.get("hash")):
        if isinstance(ergebnis, dict):
            ergebnis["dokument"] = {**kurz, "verknuepft": False,
                                    "hinweis": "Die Anzeige hängt an keiner Stelle, weil keine angelegt wurde."}
        return ergebnis
    _anker_setzen(db, dok["id"], ergebnis["hash"])
    befund = _anker_befund(db, ergebnis["hash"])
    ergebnis["anker"] = befund["anker"]
    if befund.get("hat_anker") and ergebnis.pop("anker_warnung", None):
        ergebnis["nachricht"] = (ergebnis.get("nachricht") or "").split(" ⚠ OHNE ANKER")[0]
    ergebnis["dokument"] = {**kurz, "verknuepft": True}
    return ergebnis


def _anker_setzen(db: Any, dokument_id: str, job_hash: str) -> None:
    voll = db.resolve_job_hash(job_hash) or job_hash
    conn = db.connect()
    conn.execute("UPDATE documents SET linked_job_hash=? WHERE id=?", (voll, str(dokument_id)))
    conn.commit()
    # Die Anzeige ist verarbeitet: sie soll nicht in der Warteschlange „zur Analyse“ wieder auftauchen und dort
    # ein zweites Mal zu einer Stelle werden.
    db.update_document_extraction_status(str(dokument_id), "angewendet")


def _anker_befund(db: Any, job_hash: str) -> dict:
    from .stellen_anker import anker_status
    job = db.get_job(job_hash) or {"hash": job_hash}
    return anker_status(db, job)


def anlegen(db: Any, dokument_id: str, *, titel: str, firma: str, ort: str = "", url: str = "",
            force: bool = False) -> dict:
    """Legt die Stelle aus dem Dokument an und haengt das Dokument als Anker an.

    #1466: angelegt UND verknuepft wird im Werkzeug `stelle_manuell_anlegen(dokument_id=...)` — derselbe Aufruf,
    den Claude im Chat macht. Hier steht nur, was die Seite anders braucht (Pflichtfelder mit Satz, kurze Antwort).
    """
    pruefung = dokument_fuer_anlage(db, dokument_id)
    if pruefung["status"] != "ok":
        return pruefung
    dok = pruefung["dokument"]
    titel, firma = _sauber(titel), _sauber(firma, 80)
    if not titel or not firma:
        return {"status": "fehlt", "fehlt": [k for k, v in (("titel", titel), ("firma", firma)) if not v],
                "nachricht": "Titel und Firma braucht jede Stelle — trag sie ein, wo PBP sie nicht gefunden hat."}
    ergebnis = _werkzeuge(db)["stelle_manuell_anlegen"](
        titel=titel, firma=firma, url=(url or "").strip(), ort=_sauber(ort, 80),
        quelle="manuell", force=bool(force), dokument_id=dok["id"])
    ergebnis = ergebnis if isinstance(ergebnis, dict) else {}
    if ergebnis.get("status") == "angelegt" and ergebnis.get("hash"):
        job = db.get_job(ergebnis["hash"]) or {"hash": ergebnis["hash"], "title": titel, "company": firma}
        antwort = {"status": "angelegt", "stelle": _stelle_kurz(job), "anker": ergebnis.get("anker") or [],
                   "nachricht": f"Stelle „{titel}“ bei {firma} angelegt. Die Anzeige hängt als Beleg an ihr."}
        for feld in ("warnung", "aussortierte_dublette", "repost_verdacht", "bewerbung_vorher",
                     "laufende_bewerbung_verdacht", "vermittler_bewerbung"):
            if ergebnis.get(feld):
                antwort[feld] = ergebnis[feld]
        return antwort
    # Nicht angelegt: Dublette, Sperrliste oder ein anderer Grund. Die vorhandene Stelle nennen, damit der Mensch die
    # Anzeige an sie haengen kann.
    vorhandene = ergebnis.get("vorhandene_stelle") or {}
    h = vorhandene.get("hash") or ergebnis.get("existing_hash") or ""
    job = db.get_job(h) if h else None
    return {
        "status": "nicht_angelegt",
        "grund": ergebnis.get("warnung") or ergebnis.get("duplikat") or ("sperrliste" if ergebnis.get("blacklist_treffer")
                                                                          else "unbekannt"),
        "nachricht": ergebnis.get("nachricht") or ergebnis.get("fehler") or "Die Stelle wurde nicht angelegt.",
        "vorhandene_stelle": _stelle_kurz(job) if job else None,
        "trotzdem_moeglich": bool(ergebnis.get("blacklist_treffer")) or ergebnis.get("warnung") in (
            "duplikat_aktive_stelle", "duplikat_bewerbung"),
    }


def verknuepfen(db: Any, dokument_id: str, job_hash: str) -> dict:
    """Haengt die Anzeige als Anker an eine VORHANDENE Stelle (der Mensch hat sie als dieselbe erkannt)."""
    dok = _dokument(db, dokument_id)
    if not dok:
        return {"status": "nicht_gefunden", "nachricht": "Das Dokument gibt es nicht (mehr)."}
    job = db.get_job(job_hash) if job_hash else None
    if not job:
        return {"status": "nicht_gefunden", "nachricht": "Die Stelle gibt es nicht (mehr)."}
    _anker_setzen(db, dok["id"], job["hash"])
    return {"status": "verknuepft", "stelle": _stelle_kurz(job), "anker": _anker_befund(db, job["hash"])["anker"],
            "nachricht": f"Die Anzeige hängt jetzt als Beleg an „{job.get('title') or ''}“."}
