"""Die Reisebereitschaft als Rahmenangabe fuer Urteile (#1434).

Abgrenzung: `reisewiderstand.py` betrifft den ARBEITSWEG (Barrieren nach
Himmelsrichtung, #965). Hier geht es um DIENSTREISEN - den Reiseanteil, den
eine Anzeige nennt.

## Der Befund

Die Angabe `reisebereitschaft` (keine | gering | mittel | hoch) stand in den
Job-Praeferenzen des Profils, gelesen hat sie nur die Profil-Zusammenfassung.
`fit_analyse`, der Abgleich-Prompt und `stelle_urteil_speichern` kannten sie
nicht. Ein Mensch, der voll reisebereit ist, bekam deshalb bei Urteilen immer
wieder "Reisetaetigkeit im Gespraech klaeren" zu lesen.

## Die Entscheidung (1.9.0)

Keine neue Skala: der vorhandene Wert wird zur Rahmenzeile mit einem Satz fuer
die KI, an allen drei Orten derselbe (eine Funktion, `rahmen`). Der Wert wird
nicht umgedeutet (#1053). Unbekannt ist ein eigener Zustand: fehlt die Angabe,
oder steht nur die Vorgabe `mittel` aus der Ersterfassung ohne Bestaetigung,
sagt der Satz das, statt eine Bereitschaft zu behaupten.
"""
from __future__ import annotations

import json
import re

WERTE = ("keine", "gering", "mittel", "hoch")
#: So steht die Vorgabe der Ersterfassung im Profil, wenn niemand gefragt hat.
VORGABE = "mittel"
#: Merker in den Praeferenzen: der Mensch hat den Wert selbst gesetzt (Oberflaeche
#: oder ein ausdruecklicher Wert im Gespraech).
BESTAETIGT = "reisebereitschaft_bestaetigt"

_SAETZE = {
    "hoch": ("Reisebereitschaft hoch: der Reiseanteil einer Stelle ist für diesen "
             "Menschen kein Kriterium. Nicht als Risiko nennen und nicht als "
             "„vor der Bewerbung klären“ vorschlagen."),
    "mittel": ("Reisebereitschaft mittel: nur eine überwiegend reisende Tätigkeit "
               "ist ein offener Punkt; gelegentliche Reisen nicht erwähnen."),
    "gering": ("Reisebereitschaft gering: regelmäßige Reisetätigkeit ist ein offener "
               "Punkt und gehört in die Begründung; einzelne Termine nicht."),
    "keine": ("Reisebereitschaft keine: eine Stelle mit Reisetätigkeit passt nicht in "
              "den Rahmen. Den Reiseanteil der Anzeige als Risiko nennen."),
}
_UNBEKANNT = ("Reisebereitschaft unbekannt: den Reiseanteil nur nennen, wenn die "
              "Anzeige ihn ausdrücklich hervorhebt, und dann den Menschen fragen. "
              "Nicht raten.")
_VORGABE_UNBESTAETIGT = ("Reisebereitschaft: nur die Vorgabe „mittel“ aus der "
                         "Ersterfassung, nicht bestätigt. Wie unbekannt behandeln: "
                         "nicht raten, bei viel Reise den Menschen fragen.")

# Wortanfang: "Reiseanteil", "Dienstreisen" ja, "Preise" nein (Lehre L5/L6).
_REISE_WORT = re.compile(r"\b(?:dienst)?reise", re.IGNORECASE)


def _praeferenzen(profil) -> dict:
    roh = (profil or {}).get("preferences") or {}
    if isinstance(roh, str):
        try:
            roh = json.loads(roh) if roh else {}
        except ValueError:
            roh = {}
    return roh if isinstance(roh, dict) else {}


def rahmen(profil) -> dict:
    """Die Rahmenzeile: {wert, bestaetigt, text}. `wert` ist None, wenn unbekannt."""
    prefs = _praeferenzen(profil)
    wert = str(prefs.get("reisebereitschaft") or "").strip().lower()
    if wert not in WERTE:
        return {"wert": None, "bestaetigt": False, "text": _UNBEKANNT}
    bestaetigt = bool(prefs.get(BESTAETIGT)) or wert != VORGABE
    if not bestaetigt:
        return {"wert": wert, "bestaetigt": False, "text": _VORGABE_UNBESTAETIGT}
    return {"wert": wert, "bestaetigt": True, "text": _SAETZE[wert]}


def nennt_reise(text: str) -> bool:
    """Spricht eine Begruendung vom Reiseanteil?"""
    return bool(_REISE_WORT.search(text or ""))
