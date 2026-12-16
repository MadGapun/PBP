"""Was wurde wann und von wem aussortiert (#1010).

Nutzerwunsch vom 09.09.2026:

    "Ausserdem waere ein 'Log', welche man manuell aussortiert hat (sowie
    die automatisch aussortierten, ggf. oder besser in Kombination)
    hilfreich, damit man, wenn man sich mal verklickt hat, diese auch
    zurueckholen kann."

## Was schon da war — und warum es nicht reichte

Rueckholen ging: der Stellen-Tab hat den Filter "Ausgeblendet" mit einem
Knopf je Zeile, und `stelle_reaktivieren` gibt es als Werkzeug. Es fehlte
nicht die Faehigkeit, sondern das **Wiederfinden**:

* Die Liste sortierte nach `updated_at` — und diese Spalte fasst jede
  Score-Neuberechnung, jeden Beschreibungs-Nachzug und jeden
  Snapshot-Backfill an. Nach einem Suchlauf stand die eben weggeklickte
  Stelle nicht mehr oben.
* Manuell und automatisch waren nicht unterscheidbar. Die Automatik
  schreibt ihre Gruende seit #913 mit `auto:`-Praefix; sichtbar war das
  nirgends.
* Ueber 2.000 Eintraege ohne Zeitfenster sind ein Archiv, kein
  Rueckholweg.

## Zwei Entscheidungen, die hier festgehalten gehoeren

**Der Altbestand bekommt KEIN Datum.** `updated_at` als Ersatz
einzusetzen waere eine erfundene Angabe — genau der Fehler aus #987, wo
ein gespeicherter Wert etwas anderes bedeutete als er sagte. Wer keinen
Zeitpunkt hat, wird als solcher ausgewiesen und taucht nur im Fenster
"alle" auf. Ihn in "heute" zu zeigen waere eine Behauptung.

**Herkunft ist eine eigene Angabe, kein Praefix zum Selberlesen.** Ein
eigenes Urteil sieht man anders an als eines der Automatik — und der
Mensch soll das nicht aus einer Zeichenkette heraussuchen muessen.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

# Die Automatik markiert ihre Gruende seit v1.7.17 (#913) mit diesem
# Praefix. KURZFORM ohne Begruendung eingeschlossen ("auto:duplikat").
AUTO_PRAEFIX = "auto:"

ZEITFENSTER = ("heute", "7tage", "30tage", "alle")

OHNE_ZEITPUNKT = (
    "Zeitpunkt unbekannt — diese Stelle wurde vor v1.7.64 aussortiert, "
    "als PBP den Zeitpunkt noch nicht festgehalten hat.")


#: "claude" (#1187): nach dem Lesen im Browserlauf von Claude aussortiert - weder das Urteil des Menschen noch das der Automatik.
HERKUENFTE = ("ich", "automatik", "claude", "unbekannt")


def herkunft(job: dict) -> str:
    """'ich', 'automatik', 'claude' oder 'unbekannt' — gespeichert, nicht geraten.

    Die Spalte `dismissed_by` entsteht seit v1.7.64 an den
    Schreibstellen. Fuer den Altbestand gibt es nur einen sicheren
    Beleg: das `auto:`-Praefix, wie `save_jobs` es fuer den
    Wiedergaenger schreibt (#941).

    Alles andere bleibt **unbekannt**, und das ist Absicht. `duplikat`
    und `zu_weit_entfernt` setzt sowohl die Automatik (#641/#732) als
    auch der Mensch; und `normalisiere_dismiss_wert` entfernt das
    `auto:`-Praefix beim Schreiben (bewusst, #913) — aus dem Grund
    allein ist die Herkunft also nicht rekonstruierbar. Sie zu raten
    waere genau der Fehler, den #989 abgeschafft hat: unbekannt ist
    nicht dasselbe wie "war ich".
    """
    gespeichert = str(job.get("dismissed_by") or "").strip().lower()
    if gespeichert in ("ich", "automatik", "claude"):
        return gespeichert
    if str(job.get("dismiss_reason") or "").startswith(AUTO_PRAEFIX):
        return "automatik"
    return "unbekannt"


def _kerne(dismiss_reason) -> list:
    """Die Gruende ohne `auto:`-Praefix und ohne Anhang (`auto:x:wiedergaenger` -> `x`)."""
    from .ablehnungsgruende import gruende_aus_wert
    from .aussortier_schutz import _kern
    return [k for k in (_kern(g) for g in gruende_aus_wert(dismiss_reason)) if k]


def ohne_begruendung(job: dict) -> bool:
    """#1362 P5: mit `sonstiges` aussortiert und nirgends steht, warum.

    `sonstiges` sagt per Definition nicht, woran es lag; ohne Notiz kann
    spaeter weder der Mensch noch die KI die Entscheidung nachvollziehen.
    Eine Freitext-Begruendung (`dismiss_note`) genuegt.
    """
    if not job or job.get("is_active") not in (0, False, None):
        return False
    if "sonstiges" not in _kerne(job.get("dismiss_reason")):
        return False
    return not str(job.get("dismiss_note") or "").strip()


def begruendung_nachtragen(db, job_hash: str, text: str) -> dict:
    """#1362 P5: die Begruendung einer aussortierten Stelle nachtragen.

    Schreibt NUR `dismiss_note`. Grund, Herkunft und Zeitpunkt bleiben: wer
    eine Begruendung nachtraegt, hat nicht neu entschieden - ein erneutes
    Aussortieren schriebe `dismissed_by` und `dismissed_at` um und zaehlte den
    Grund in der Statistik doppelt. Eine vorhandene Notiz bleibt dahinter stehen.
    """
    text = str(text or "").strip()
    if not text:
        return {"fehler": "Die Begründung ist leer."}
    ziel = db.resolve_job_hash(job_hash)
    job = db.get_job(ziel) if ziel else None
    if not job:
        return {"fehler": "Stelle nicht gefunden."}
    if job.get("is_active"):
        return {"fehler": "Die Stelle ist nicht aussortiert."}
    alt = str(job.get("dismiss_note") or "").strip()
    neu = (text + ("; " + alt if alt else ""))[:500]
    conn = db.connect()
    conn.execute("UPDATE jobs SET dismiss_note=? WHERE hash=?", (neu, ziel))
    conn.commit()
    return {"status": "begruendung_nachgetragen", "begruendung": neu,
            "grund": grund_klartext(job.get("dismiss_reason")),
            "herkunft": herkunft(job)}


#: Wie die gespeicherte Bewertung im Widerspruchs-Hinweis heisst.
_URTEIL_TEXT = {"EMPFOHLEN": "empfohlen", "BEDINGT": "bedingt"}


def widerspruch(job: dict) -> dict | None:
    """#1362 P4: aussortiert, aber die gespeicherte Bewertung sagt EMPFOHLEN/BEDINGT.

    Aussortieren und Bewerten sind zwei getrennte Vorgaenge und duerfen sich
    widersprechen (Fall 10.11.2026: BEDINGT plus `sonstiges`). PBP entscheidet
    den Widerspruch nicht, es zeigt ihn - der Mensch holt zurueck oder die
    Bewertung wird angepasst. Dieselbe Menge wie der Automatik-Schutz
    (`aussortier_schutz.GESCHUETZTE_URTEILE`); Gruende, die eine Tatsache
    festhalten (`bewerbung_erstellt`, `veraltet_url`), sind kein Widerspruch.
    Eine Funktion fuer Werkzeug (`fit_analyse`) und Dashboard.
    """
    from .aussortier_schutz import GESCHUETZTE_URTEILE, TATSACHEN_GRUENDE
    if not job or job.get("is_active") not in (0, False):
        return None
    urteil = str(job.get("analyse_urteil") or "").strip().upper()
    if urteil not in GESCHUETZTE_URTEILE:
        return None
    # `get_job` legt bei mehreren Gruenden alle in `dismiss_reasons` ab und in `dismiss_reason` nur den ersten (#1483):
    # die Regel sieht alle.
    kerne = _kerne(job.get("dismiss_reasons") or job.get("dismiss_reason"))
    if kerne and set(kerne) <= TATSACHEN_GRUENDE:
        return None
    # #1483: hat der Mensch selbst entschieden (Herkunft "ich", etwa "Stimmt so" an einem Grenzfall) und ist jeder Grund
    # eine harte Grenze, ist das kein Widerspruch: die Stelle passt fachlich und scheitert an Entfernung, Vertragsform
    # oder Gehalt. Dieselbe Menge wie die Grenzfaelle (`browser_uebernahme.HARTE_GRUENDE`). Ein fachlicher Grund neben
    # einer guten Bewertung bleibt ein Widerspruch, auch wenn der Mensch ihn gesetzt hat.
    from .browser_uebernahme import HARTE_GRUENDE
    if kerne and herkunft(job) == "ich" and set(kerne) <= HARTE_GRUENDE:
        return None
    grund = ", ".join(kerne) or "ohne Grund"
    return {
        "urteil": urteil,
        "grund": grund,
        "text": (f"Widerspruch: aussortiert ({grund}), aber die gespeicherte "
                 f"Bewertung sagt „{_URTEIL_TEXT.get(urteil, urteil)}“. Hol die Stelle "
                 "zurück oder passe die Bewertung an."),
    }


def grund_klartext(dismiss_reason) -> str:
    """Der Grund ohne das technische Praefix."""
    roh = str(dismiss_reason or "").strip()
    if roh.startswith(AUTO_PRAEFIX):
        roh = roh[len(AUTO_PRAEFIX):].strip()
    return roh


def zeitpunkt_lesen(wert):
    """Den gespeicherten Zeitpunkt als vergleichbare Zeit — oder None.

    `_now()` schreibt UTC-ISO mit Zeitzonen-Offset. Zeichenketten
    verschiedener Formate zu vergleichen geht schief, ohne dass es
    auffaellt: "2026-09-09T14:37" und "2026-09-09 14:37" sortieren
    ueber das 'T' gegeneinander, nicht ueber die Zeit. Das ist die
    Zeitzonen-Falle aus v1.7.21 (`date('now')` in SQL neben
    `datetime.now()` in Python), nur eine Ebene hoeher.
    """
    roh = str(wert or "").strip()
    if not roh:
        return None
    try:
        stand = datetime.fromisoformat(roh.replace("Z", "+00:00"))
    except ValueError:
        return None
    # Ein Wert ohne Zeitzone stammt aus dem Altbestand; er wird als UTC
    # gelesen, weil `_now()` seit jeher UTC schreibt.
    if stand.tzinfo is None:
        stand = stand.replace(tzinfo=timezone.utc)
    return stand


def _grenze(zeitfenster: str):
    """Ab wann zaehlt ein Eintrag — oder None fuer 'alle'.

    "heute" heisst Mitternacht in der ORTSZEIT des Menschen, nicht in
    UTC: wer um 01:00 Uhr etwas wegklickt, sucht es am selben Morgen
    unter "heute". Verglichen wird danach zeitzonenbewusst.
    """
    if zeitfenster == "alle":
        return None
    if zeitfenster == "heute":
        lokal = datetime.now().astimezone()
        return lokal.replace(hour=0, minute=0, second=0, microsecond=0)
    tage = {"7tage": 7, "30tage": 30}[zeitfenster]
    return datetime.now(timezone.utc) - timedelta(days=tage)


#: #1473: so viele „ich“-Aussortierungen in so wenigen Sekunden sind eine Sammelaktion.
SAMMEL_MIN = 5
SAMMEL_SEKUNDEN = 10

SAMMEL_HINWEIS = (
    "Herkunft unsicher: Teil einer Sammelaktion (viele Aussortierungen innerhalb weniger Sekunden). "
    "Das kann ein Mehrfach-Klick im Dashboard gewesen sein, oder - vor PBP 1.9 - eine Aussortierung "
    "durch Claude: bis 1.8 schrieben Claudes Werkzeuge „ich“.")


def sammelaktionen(jobs: list) -> set:
    """Die Hashes der „ich“-Eintraege, die zu einer Sammelaktion gehoeren (#1473).

    Gespeichert bleibt, was gespeichert ist: PBP schreibt die Herkunft nicht um und raet sie nicht.
    Bis 1.8 standen Claudes Sammellaeufe mit „ich“ im Protokoll (72 Eintraege in 7 Sekunden), und
    Auswertungen schrieben sie dem Menschen zu. Der Vermerk sagt, wo das sein kann.
    """
    zeiten = []
    for job in jobs:
        if herkunft(job) != "ich":
            continue
        stand = zeitpunkt_lesen(job.get("dismissed_at"))
        if stand is not None:
            zeiten.append((stand, job.get("hash", "")))
    zeiten.sort()
    treffer: set = set()
    links = 0
    for rechts in range(len(zeiten)):
        while (zeiten[rechts][0] - zeiten[links][0]).total_seconds() > SAMMEL_SEKUNDEN:
            links += 1
        if rechts - links + 1 >= SAMMEL_MIN:
            treffer.update(h for _, h in zeiten[links:rechts + 1])
    return treffer


def eintraege(db, zeitfenster: str = "7tage", limit: int = 50,
              herkunft_filter: str = "", nur_ohne_begruendung: bool = False) -> dict:
    """Das Protokoll — beide Herkuenfte in EINER Liste.

    Args:
        zeitfenster: 'heute', '7tage', '30tage' oder 'alle'.
        limit: hoechstens so viele Zeilen.
        herkunft_filter: '' (alle), 'ich', 'automatik' oder 'claude'.
        nur_ohne_begruendung: #1362 P5 - nur `sonstiges` ohne Begruendung.

    Der Nutzer hat ausdruecklich beides zusammen verlangt ("ggf. oder
    besser in Kombination") — getrennt zu zeigen waere zwei Listen fuer
    dieselbe Frage.
    """
    if zeitfenster not in ZEITFENSTER:
        return {"fehler": f"Unbekanntes Zeitfenster '{zeitfenster}'. "
                          f"Moeglich: {', '.join(ZEITFENSTER)}."}
    if herkunft_filter and herkunft_filter not in HERKUENFTE:
        return {"fehler": "herkunft muss leer sein oder eines von: "
                          + ", ".join(HERKUENFTE) + "."}

    alle = db.get_dismissed_jobs() or []
    grenze = _grenze(zeitfenster)

    zeilen, ohne_datum, ausserhalb = [], 0, 0
    # #1362 P5: ueber den GANZEN Bestand gezaehlt, nicht nur im Fenster.
    nachtragen = sum(1 for j in alle if ohne_begruendung(j))
    # #1473: ebenfalls ueber den ganzen Bestand, damit eine Sammelaktion am Fensterrand nicht zerfaellt.
    sammel = sammelaktionen(alle)
    sammel_im_fenster = 0
    for job in alle:
        if nur_ohne_begruendung and not ohne_begruendung(job):
            continue
        wann = (job.get("dismissed_at") or "").strip()
        stand = zeitpunkt_lesen(wann)
        quelle = herkunft(job)
        if herkunft_filter and quelle != herkunft_filter:
            continue
        if grenze is not None:
            if stand is None:
                # Kein Datum heisst NICHT "alt genug zum Wegfiltern" —
                # es heisst "unbekannt". Gezaehlt statt verschwiegen.
                ohne_datum += 1
                continue
            if stand < grenze:
                ausserhalb += 1
                continue
        zeilen.append({
            "hash": job.get("hash", "").split(":")[-1],
            "titel": job.get("title", ""),
            "firma": job.get("company", ""),
            "grund": grund_klartext(job.get("dismiss_reason")),
            "herkunft": quelle,
            "aussortiert_am": wann or "",
            "notiz": job.get("dismiss_note") or "",
        })
        if not wann:
            zeilen[-1]["zeitpunkt_hinweis"] = OHNE_ZEITPUNKT
        if ohne_begruendung(job):
            zeilen[-1]["ohne_begruendung"] = True
        if job.get("hash", "") in sammel:
            zeilen[-1]["herkunft_unsicher"] = True
            sammel_im_fenster += 1
        _w = widerspruch(job)
        if _w:
            zeilen[-1]["widerspruch"] = _w["text"]

    # Neueste zuerst; ohne Zeitpunkt ans Ende, weil sie sich nicht
    # einordnen lassen.
    zeilen.sort(
        key=lambda z: (zeitpunkt_lesen(z["aussortiert_am"])
                       or datetime.min.replace(tzinfo=timezone.utc)),
        reverse=True)
    gesamt = len(zeilen)
    befund = {
        "zeitfenster": zeitfenster,
        "anzahl": min(gesamt, max(0, limit)),
        "anzahl_gesamt": gesamt,
        "eintraege": zeilen[:max(0, limit)],
        "aussortiert_gesamt": len(alle),
    }
    if ohne_datum:
        befund["ohne_zeitpunkt_verborgen"] = ohne_datum
        befund["hinweis_zeitpunkt"] = (
            f"{ohne_datum} aussortierte Stelle(n) tragen keinen Zeitpunkt "
            "und sind in diesem Fenster deshalb nicht enthalten — sie "
            "stammen aus der Zeit vor v1.7.64. Mit zeitfenster='alle' "
            "stehen sie mit dabei.")
    if ausserhalb:
        befund["ausserhalb_des_fensters"] = ausserhalb
    if sammel_im_fenster:
        befund["herkunft_unsicher"] = sammel_im_fenster
        befund["hinweis_herkunft"] = (
            f"{sammel_im_fenster} Eintrag/Einträge mit Herkunft „ich“ sind markiert (herkunft_unsicher). "
            + SAMMEL_HINWEIS + " Werte sie nicht als Entscheidungen des Menschen aus, ohne nachzufragen.")
    if nachtragen:
        befund["sonstiges_ohne_begruendung"] = nachtragen
        befund["hinweis_begruendung"] = (
            f"{nachtragen} Stelle(n) sind mit „sonstiges“ aussortiert, ohne dass "
            "dasteht, warum. Liste: nur_ohne_begruendung=True, zeitfenster='alle'. "
            "Nachtragen: stelle_einordnen(job_hash, 'passt_nicht', "
            "gruende=['sonstiges'], begruendung='...') - Grund, Herkunft und "
            "Zeitpunkt bleiben; ein anderer Grund aus der Liste ordnet neu ein.")
    if not zeilen:
        befund["nachricht"] = (
            "In diesem Zeitfenster wurde nichts aussortiert."
            if not ohne_datum else
            "In diesem Zeitfenster wurde nichts aussortiert — es gibt aber "
            f"{ohne_datum} Eintrag(e) ohne Zeitpunkt. "
            "Nimm zeitfenster='alle'.")
    return befund
