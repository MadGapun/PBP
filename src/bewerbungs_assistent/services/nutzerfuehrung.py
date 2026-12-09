"""Einheitliche Antworten fuer leere Zustaende (#927, v1.7.21).

Leitlinie: **Benutzerfuehrung ist oberste Prioritaet — jeder Flow fuehrt
zum naechsten logischen Schritt.** Gemessen am 18.08.2026 endeten 18 von
53 einstiegsnahen Tools im leeren Zustand in einer Sackgasse: technisch
korrekt (`{"anzahl": 0}`), aber ohne jede Antwort auf die Frage, die der
Nutzer wirklich hat — *was kann ich hier tun?*

Die Zielgruppe sind Menschen ohne Technikwissen. Fuer sie ist ein leeres
JSON-Objekt kein Ergebnis, sondern ein Stopp.

Zwei Bausteine:

* `kein_profil()` — statt 17 unterschiedlich formulierter Fehlermeldungen
  ueberall dieselbe, die den Weg zur gefuehrten Ersterfassung nennt.
* `leer(...)` — haengt an eine leere Liste einen Satz, der weiterfuehrt.

Bewusst KEIN Roman: ein Satz, der zum naechsten Schritt fuehrt. Wer
schon weiss, was er tut, wird von zwei Zeilen nicht aufgehalten.
"""
from __future__ import annotations

from typing import Any

# G59 (#1087 A4): der Startsatz, derselbe wie in Dashboard
# (frontend/src/lib/startsatz.js), README und Installer.
STARTSATZ = "Starte die Ersterfassung"

# Der Einstieg. Wird an genau einer Stelle formuliert, damit die
# Anleitung nicht in 17 Varianten auseinanderlaeuft.
ERSTERFASSUNG_HINWEIS = (
    "Es ist noch kein Profil angelegt — PBP weiss also noch nichts über "
    "dich. Am einfachsten geht das gefuehrt: sag Claude einfach "
    "\"Starte die Ersterfassung\". Dann werden Lebenslauf, Kenntnisse und "
    "Suchwünsche Schritt für Schritt aufgenommen. Wer lieber selbst "
    "anfaengt: profil_erstellen(name, email) legt ein leeres Profil an."
)


def kein_profil(aktion: str = "") -> dict:
    """Einheitliche Antwort, wenn noch kein Profil existiert (#927).

    Args:
        aktion: Optional, was der Nutzer gerade versucht hat, als
            Verbphrase im Infinitiv ohne "zu" ("deine Notizen aufraeumen").
            Sie wird eingewoben: "Um <aktion> zu koennen, ...". Ein
            Werkzeugname oder ein ganzer Satz ergibt dort Unsinn (H32,
            #1087 G14: "Um Ohne Profil gibt es nichts einzuordnen. zu
            koennen ..."); ein Test prueft jeden Aufrufer.
    """
    grund = "Dafür braucht PBP zuerst ein Profil."
    if aktion:
        grund = f"Um {aktion} zu können, braucht PBP zuerst ein Profil."
    return {
        "status": "kein_profil",
        "fehler": "Kein aktives Profil vorhanden.",
        "erklaerung": grund,
        "naechster_schritt": ERSTERFASSUNG_HINWEIS,
    }


def leer(daten: dict, hinweis: str, naechster_schritt: str = "") -> dict:
    """Ergaenzt eine leere Antwort um einen Wegweiser (#927).

    Args:
        daten: das bisherige Antwort-Dict (bleibt unveraendert erhalten).
        hinweis: ein Satz, der den leeren Zustand einordnet.
        naechster_schritt: optional der konkrete Tool-Aufruf.
    """
    out = dict(daten)
    text = hinweis
    if naechster_schritt:
        text = f"{hinweis} {naechster_schritt}"
    out["hinweis"] = text
    return out


def ist_leer(wert: Any) -> bool:
    """True fuer die ueblichen 'nichts da'-Formen."""
    if wert is None:
        return True
    if isinstance(wert, (list, tuple, dict, str)):
        return len(wert) == 0
    if isinstance(wert, (int, float)):
        return wert == 0
    return False


#: #1368 (Waechter): Werkzeuge, die einen Ablauf ABSCHLIESSEN, und der Zustand, in dem sie es tun. In diesem Zustand traegt
#: ihre Antwort `naechster_schritt` - eine Bestaetigung allein ist ein Ende ohne Anschluss. Ein Test ruft jedes Werkzeug in
#: diesem Zustand auf; wer ein abschliessendes Werkzeug baut, traegt es hier ein (und der Test verlangt dann einen Fall).
ABSCHLIESSENDE_WERKZEUGE = {
    "jobsuche_status": "Suchlauf fertig",
    "browser_treffer_uebernehmen": "echter Lauf (dry_run=False)",
    "linkedin_treffer_uebernehmen": "echter Lauf (dry_run=False)",
    "stellen_bulk_bewerten": "angewendet (dry_run=False)",
    "bewerbung_erstellen": "Bewerbung angelegt",
    "extraktion_anwenden": "Extraktion ins Profil übernommen",
}
