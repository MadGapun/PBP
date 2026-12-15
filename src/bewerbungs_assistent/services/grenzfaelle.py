"""Grenzfaelle bestaetigen: "Stimmt so" und "Alle bestaetigen" (#1483).

Ein Grenzfall (`browser_uebernahme.ist_grenzfall`) ist eine Stelle, die Claude an einer harten Grenze aussortiert hat,
obwohl sie fachlich passt. Bis 1.9.0-beta.5 gab es dazu nur "Zurueckholen" ("PBP lag falsch"); eine Stelle, bei der Claude
richtig lag, blieb fuer immer in der Liste. Hier steht der zweite Weg: der Mensch bestaetigt die Aussortierung.

Was eine Bestaetigung tut - EIN Weg durch das Nadeloehr `Database.dismiss_job`, mit Herkunft "ich":

* Die Stelle bleibt aussortiert, mit demselben Grund. Umkehrbar wie jede andere ueber Stellen > Aussortiert.
* `dismissed_by` wird "ich": die Aussortier-Statistik des Menschen (`ablehnungsgruende.urteilsgruende_des_menschen`,
  "GELERNT", Beispiele der lokalen KI) zaehlt sie jetzt als seine Entscheidung.
* `entschieden_von` wird "mensch" (Ableitung `ki_lernen.ableiten` in `dismiss_job`), danach die Gegenprobe gegen die lokale
  KI (`ki_lernen.nach_entscheidung`) - dieselben Lernwege wie eine eigene Aussortierung, sichtbar in `ki_lernstand`.
* Vor die Notiz kommt `VERMERK`, damit im Protokoll steht, wer zuerst entschieden hat ("von Claude, von dir bestaetigt").

Bewusst NICHT ueber `services/aussortieren.aussortieren`: das zaehlt `dismiss_counts` und die Nutzung der Gruende hoch. Das
hat Claudes Aussortierung schon getan; ein zweites Mal waere dieselbe Stelle doppelt im Lerneffekt des Scorings
(dieselbe Ueberlegung wie bei `aussortier_protokoll.begruendung_nachtragen`).

Bestaetigt wird nur, was JETZT ein Grenzfall ist. Eine inzwischen zurueckgeholte oder schon bestaetigte Stelle wird
uebersprungen und in der Antwort genannt - ein zweiter Klick oder ein veraltetes Fenster sortiert nichts neu aus.
"""
from __future__ import annotations

#: Steht vor der Notiz einer bestaetigten Stelle (sichtbar im Protokoll und in Stellen > Aussortiert).
VERMERK = "Von Claude aussortiert, von dir bestätigt."


def als_entscheidung_des_menschen(db, job: dict, zusatz: str = "") -> bool:
    """Eine von Claude aussortierte Stelle wird die Entscheidung des Menschen - Grund bleibt, Herkunft "ich".

    Der eine Schreibweg fuer "Stimmt so" im Dashboard und fuer `stelle_einordnen(..., auf_ansage=True)` an einer Stelle,
    die Claude schon mit denselben Gruenden aussortiert hatte (der Mensch sagt im Gespraech "ja, raus").
    """
    alt = str(job.get("dismiss_note") or "").strip()
    if alt.startswith(VERMERK):
        alt = alt[len(VERMERK):].strip()
    teile = [VERMERK] + [s for s in (str(zusatz or "").strip(), alt) if s]
    return bool(db.dismiss_job(job["hash"], job.get("dismiss_reason") or "", herkunft="ich", notiz=" ".join(teile)))


def bestaetigen(db, hashes) -> dict:
    """Bestaetigt die genannten Grenzfaelle. Rueckgabe: {"bestaetigt": [...], "uebersprungen": [{"hash", "warum"}]}."""
    from .browser_uebernahme import ist_grenzfall

    bestaetigt: list = []
    uebersprungen: list = []
    gesehen: set = set()
    for roh in hashes or []:
        h = str(roh or "").strip()
        if not h or h in gesehen:
            continue
        gesehen.add(h)
        job = db.get_job(h)
        if not job:
            uebersprungen.append({"hash": h, "warum": "nicht_gefunden"})
            continue
        if not ist_grenzfall(job.get("analyse_urteil"), job.get("dismissed_by"), job.get("is_active"),
                             job.get("dismiss_reason")):
            uebersprungen.append({"hash": h, "warum": "kein_grenzfall"})
            continue
        if als_entscheidung_des_menschen(db, job):
            bestaetigt.append(h)
        else:
            uebersprungen.append({"hash": h, "warum": "nicht_gespeichert"})
    return {"bestaetigt": bestaetigt, "uebersprungen": uebersprungen}
