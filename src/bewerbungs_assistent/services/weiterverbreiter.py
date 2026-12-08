"""Weiterverbreiter: Seiten, die Stellenanzeigen anderer nur kopieren (#1120).

Google Jobs nennt zu jedem Treffer, "ueber" welche Seite er laeuft. Meist
ist das der Arbeitgeber selbst, eine Jobboerse oder ein Vermittler. Manche
Seiten spiegeln aber nur fremde Anzeigen, ohne Auftrag des Arbeitgebers
und ohne eigene Inhalte. Fuer sie gilt dreierlei:

* Das Datum der Karte ist das KOPIERdatum, nicht die Veroeffentlichung.
  Es wird deshalb nicht als `veroeffentlicht_am` gespeichert — unbekannt
  ist ein eigener Zustand (#949), ein falsches Datum saehe frisch aus.
* Titel und Ort koennen vom Original abweichen. Praxis-Fall 29.09.2026:
  die Kopie nannte die Nachbarstadt statt des Arbeitsorts, formulierte den
  Titel um und haengte `. Job in <Ort> <Portal>` an; das Original lief auf
  der Karriereseite des Arbeitgebers seit Juni.
* Der naechste Schritt ist das Original beim Arbeitgeber, nicht die Kopie.

Abgrenzung: Vermittler und Personaldienstleister schreiben eigene
Anzeigen (siehe `firma_kontext`, Rolle Vermittler); Jobboersen werden vom
Arbeitgeber selbst beschickt; Sammelquellen wie Kimeta oder Adzuna sind
eigene PBP-Quellen mit Verweis aufs Original. Keines davon gehoert hierher.

Pflege: ein Eintrag je Seite, kleingeschrieben und so, wie der Name hinter
"ueber" steht, mit Beleg (Datum und was gemessen wurde). Kandidaten ohne
Messung gehoeren NICHT in die Liste — ein falscher Eintrag nimmt einer
echten Anzeige ihr Datum.
"""
from __future__ import annotations

import re

#: Name (kleingeschrieben) -> Beleg. Der Beleg ist sichtbarer Text
#: (echte Umlaute, #1087 G66).
WEITERVERBREITER: dict[str, str] = {
    "move collective jobs": (
        "29.09.2026 (#1120): britische Seite, die Anzeigen aus Großbritannien, "
        "den USA und Deutschland spiegelt, ohne eigene Inhalte; Anzeigen von "
        "2024 noch online, kein einziger PLM/PDM-Treffer."
    ),
    "lilylifestyle jobs": (
        "29.09.2026 (#1120): jobs.lilylifestyle.co.uk nennt sich selbst Teil "
        "des JobBoard.com-Netzes und zeigt darüber fremde Stellen an (Seite "
        "'About'); dieselbe Software wie Move Collective Jobs und dasselbe "
        "Titel-Anhängsel '. Job in <Ort> <Portal>' im Google-Alert."
    ),
}


def _normalisiert(portal: str) -> str:
    name = re.sub(r"\s+", " ", (portal or "")).strip().lower()
    return re.sub(r"^(?:über|ueber)\s+", "", name)


def ist_weiterverbreiter(portal: str, namen=None) -> bool:
    """Steht die Seite hinter "ueber" auf der Liste?

    `namen`: die geltende Liste aus `aktive_namen(db)` (#1125: eingebaute + eigene - abgeschaltete). Ohne sie
    gilt nur die eingebaute Liste - fuer Aufrufer ohne Datenbank."""
    return _normalisiert(portal) in (WEITERVERBREITER if namen is None else namen)


# ── #1125: die Liste im Dashboard pflegen ─────────────────────────────
#
# Aufbau wie bei den Absagegruenden: die eingebaute Liste steht im Code (mit Beleg), die Tabelle haelt nur, was
# der Mensch geaendert hat - eigene Eintraege (`eingebaut=0`, Grund Pflicht) und abgeschaltete eingebaute
# (`eingebaut=1, is_active=0`). Eine Aenderung wirkt auf NEUE Treffer; bestehende Hinweise prueft `neu_pruefen`
# nur auf Knopfdruck (Entscheidung 29.09.2026). Geteilt zwischen den Profilen (Wissen ueber Seiten, nicht ueber
# den Menschen); Loeschbereich "einstellungen" (services/loeschbereiche.py, Guard #1025).

MIN_GRUND = 10  # ohne Beleg wird die Liste zur Meinungssammlung (#1125)

#: Das Anhaengsel der JobBoard.com-Kopien am Titel (#1120): `<Titel>. Job in <Ort> <Seite>`.
_KOPIER_MUSTER = r"^(.*?)\.?\s+Job\s+in\s+.+?\s+{portal}$"


def tabelle_anlegen(conn) -> None:
    """Safety-Net statt Schema-Bump - additiv (Muster #992)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS weiterverbreiter (
            name TEXT PRIMARY KEY,
            anzeige TEXT DEFAULT '',
            grund TEXT DEFAULT '',
            eingebaut INTEGER NOT NULL DEFAULT 0,
            is_active INTEGER NOT NULL DEFAULT 1,
            erstellt_am TEXT,
            geaendert_am TEXT
        )
    """)
    conn.commit()


def _zeilen(db) -> dict:
    conn = db.connect()
    tabelle_anlegen(conn)
    return {z["name"]: dict(z) for z in conn.execute("SELECT * FROM weiterverbreiter").fetchall()}


def liste(db) -> list[dict]:
    """Alle Eintraege fuer die Anzeige: eingebaute (mit Beleg) zuerst, dann eigene."""
    zeilen = _zeilen(db)
    aus: list[dict] = []
    for name, beleg in WEITERVERBREITER.items():
        z = zeilen.get(name) or {}
        aus.append({"name": name, "anzeige": name, "grund": beleg, "eingebaut": True,
                    "aktiv": bool(z.get("is_active", 1))})
    for name, z in sorted(zeilen.items()):
        if name in WEITERVERBREITER or z.get("eingebaut"):
            continue
        aus.append({"name": name, "anzeige": z.get("anzeige") or name, "grund": z.get("grund") or "",
                    "eingebaut": False, "aktiv": bool(z.get("is_active", 1))})
    return aus


def aktive_namen(db) -> frozenset:
    """DIE geltende Liste (eingebaute + eigene - abgeschaltete). Alle Leser fragen hier (L1)."""
    return frozenset(e["name"] for e in liste(db) if e["aktiv"])


def _jetzt() -> str:
    from datetime import datetime
    return datetime.now().isoformat(timespec="seconds")


def hinzufuegen(db, name: str, grund: str) -> dict:
    """Eigenen Eintrag anlegen. Der Grund ist Pflicht."""
    schluessel = _normalisiert(name)
    grund = re.sub(r"\s+", " ", grund or "").strip()
    if not schluessel:
        return {"status": "fehler", "fehler": "Bitte den Namen der Seite angeben, so wie er hinter „über“ steht."}
    if len(grund) < MIN_GRUND:
        return {"status": "fehler",
                "fehler": f"Bitte kurz begründen, warum die Seite nur kopiert (mindestens {MIN_GRUND} Zeichen)."}
    if schluessel in WEITERVERBREITER:
        return {"status": "fehler", "fehler": "Diese Seite steht schon in der eingebauten Liste."}
    conn = db.connect()
    tabelle_anlegen(conn)
    if conn.execute("SELECT 1 FROM weiterverbreiter WHERE name=?", (schluessel,)).fetchone():
        return {"status": "fehler", "fehler": "Diese Seite steht schon auf der Liste."}
    jetzt = _jetzt()
    conn.execute("INSERT INTO weiterverbreiter (name, anzeige, grund, eingebaut, is_active, erstellt_am, geaendert_am) "
                 "VALUES (?,?,?,0,1,?,?)", (schluessel, re.sub(r"\s+", " ", name).strip(), grund, jetzt, jetzt))
    conn.commit()
    return {"status": "angelegt", "name": schluessel}


def schalten(db, name: str, aktiv: bool) -> dict:
    """Eingebauten oder eigenen Eintrag an- oder abschalten."""
    schluessel = _normalisiert(name)
    conn = db.connect()
    tabelle_anlegen(conn)
    jetzt = _jetzt()
    if schluessel in WEITERVERBREITER:
        conn.execute("INSERT INTO weiterverbreiter (name, anzeige, eingebaut, is_active, erstellt_am, geaendert_am) "
                     "VALUES (?,?,1,?,?,?) ON CONFLICT(name) DO UPDATE SET is_active=excluded.is_active, "
                     "geaendert_am=excluded.geaendert_am", (schluessel, schluessel, 1 if aktiv else 0, jetzt, jetzt))
    elif not conn.execute("UPDATE weiterverbreiter SET is_active=?, geaendert_am=? WHERE name=?",
                          (1 if aktiv else 0, jetzt, schluessel)).rowcount:
        return {"status": "fehler", "fehler": "Diese Seite steht nicht auf der Liste."}
    conn.commit()
    return {"status": "eingeschaltet" if aktiv else "abgeschaltet", "name": schluessel}


def entfernen(db, name: str) -> dict:
    """Eigenen Eintrag loeschen. Eingebaute lassen sich nur abschalten."""
    schluessel = _normalisiert(name)
    if schluessel in WEITERVERBREITER:
        return {"status": "fehler", "fehler": "Eingebaute Einträge lassen sich nur abschalten, nicht löschen."}
    conn = db.connect()
    tabelle_anlegen(conn)
    if not conn.execute("DELETE FROM weiterverbreiter WHERE name=? AND eingebaut=0", (schluessel,)).rowcount:
        return {"status": "fehler", "fehler": "Diese Seite steht nicht auf der Liste."}
    conn.commit()
    return {"status": "entfernt", "name": schluessel}


def hat_kopier_muster(titel_roh: str, portal: str) -> bool:
    """Endet der Titel auf `. Job in <Ort> <Seite>` - das Anhaengsel der Kopier-Seiten (#1120)?"""
    if not (titel_roh or "").strip() or not (portal or "").strip():
        return False
    m = re.match(_KOPIER_MUSTER.format(portal=re.escape(portal.strip())), titel_roh.strip(), re.I)
    return bool(m and m.group(1).strip())


def vorschlaege(db) -> list[dict]:
    """Seiten mit dem Kopier-Muster im Titel, die noch nicht auf der Liste stehen (auch nicht abgeschaltet).

    PBP schlaegt vor, der Mensch entscheidet (#1125) - nie automatisch auf die Liste."""
    bekannt = set(WEITERVERBREITER) | set(_zeilen(db))
    conn = db.connect()
    from . import stellen_hinweise
    stellen_hinweise.tabelle_anlegen(conn)
    funde: dict[str, dict] = {}
    for z in conn.execute("SELECT portal FROM stellen_hinweise WHERE kopier_muster=1").fetchall():
        schluessel = _normalisiert(z["portal"])
        if not schluessel or schluessel in bekannt:
            continue
        f = funde.setdefault(schluessel, {"name": schluessel, "anzeige": (z["portal"] or "").strip(), "anzahl": 0})
        f["anzahl"] += 1
    return sorted(funde.values(), key=lambda f: (-f["anzahl"], f["name"]))


def neu_pruefen(db) -> dict:
    """Bestehende Hinweise gegen die geltende Liste pruefen - nur auf Knopfdruck (#1125).

    Seite neu auf der Liste: Vermerk setzen, Datum leeren (das Kartendatum ist das Kopierdatum). Seite von der
    Liste genommen: Vermerk weg, Datum aus dem Kartendatum zurueck. Hinweise von vor 1.9 haben kein gespeichertes
    Kartendatum: ihr Datum bleibt unbekannt (L7) und wird gezaehlt."""
    namen = aktive_namen(db)
    conn = db.connect()
    from . import stellen_hinweise
    stellen_hinweise.tabelle_anlegen(conn)
    markiert = entmarkiert = ohne_datum = 0
    for z in conn.execute("SELECT id, portal, weiterverbreiter, kartendatum FROM stellen_hinweise").fetchall():
        soll = ist_weiterverbreiter(z["portal"] or "", namen)
        if soll and not z["weiterverbreiter"]:
            conn.execute("UPDATE stellen_hinweise SET weiterverbreiter=1, veroeffentlicht_am='' WHERE id=?", (z["id"],))
            markiert += 1
        elif not soll and z["weiterverbreiter"]:
            datum = z["kartendatum"] or ""
            if not datum:
                ohne_datum += 1
            conn.execute("UPDATE stellen_hinweise SET weiterverbreiter=0, veroeffentlicht_am=? WHERE id=?",
                         (datum, z["id"]))
            entmarkiert += 1
    conn.commit()
    return {"status": "geprueft", "markiert": markiert, "entmarkiert": entmarkiert,
            "ohne_kartendatum": ohne_datum}


def vermerk(portal: str, firma: str) -> str:
    """Der Satz, der an der Stelle steht."""
    wer = f" ({firma})" if (firma or "").strip() else ""
    return (f"Weiterverbreiter: {portal.strip()} kopiert Anzeigen anderer "
            f"Seiten. Original beim Arbeitgeber suchen{wer}.")
