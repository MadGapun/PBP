"""Die Lage einer Quelle aus EINER Rechnung - fuer Diagnose und Langzeitauswertung (#1478).

Durchsicht vom 15.12.2026: `scraper_diagnose` zeigte bei LinkedIn, StepStone, XING, Indeed und Google Jobs "letzter
Lauf April, 0 % Erfolg, nie", die Langzeitauswertung fuer dieselben Quellen acht Laeufe mit 36, 18 und 11 neuen Stellen.
Grund: Browserlaeufe stehen nur im Lauf-Protokoll `scraper_runs` (`Database.record_browser_run`), nicht in
`scraper_health` - BEWUSST (#1187): ein Browserlauf ist kein Scraper-Lauf, und "0 neu" darf keine Quelle abschalten.

Hier wird die Browser-Seite einer Quelle aus denselben Zeilen gerechnet, die auch die Langzeitauswertung liest: Laeufe,
letzter Erfolg, Treffer, neue Stellen und die Fehlerserie (Laeufe, die als blockiert verbucht wurden). `scraper_health`
bleibt unberuehrt, die Auto-Abschaltung kennt Browserlaeufe weiterhin nicht.

Dazu die Lage aus der Registry, die bisher als "deprecated" in `letzter_fehler` stand und vier verschiedene Dinge
bedeutete: nur im Browser (Bot-Schutz, robots.txt), defekt, entfernt, Zugangsschluessel fehlt (Adzuna, #809).
"""
from __future__ import annotations

#: Woran ein Browserlauf im Lauf-Protokoll zu erkennen ist (`Database.record_browser_run` schreibt den Anfang).
BROWSER_MARKE = "Browserlauf:"

#: Fehlerklasse eines Browserlaufs, den eine Sperre der Seite verhindert hat (Sicherheitsabfrage, Bot-Schutz).
BLOCKIERT = "blockiert"


def ist_browserlauf(zeile: dict) -> bool:
    return str(zeile.get("detail") or "").startswith(BROWSER_MARKE)


def browser_bilanz(laeufe: list[dict]) -> dict:
    """Bilanz der Browserlaeufe EINER Quelle. `laeufe`: Zeilen aus `scraper_runs`, beliebig sortiert.

    Ein Lauf mit Treffern ist ein Erfolg, ein blockierter ein Fehler, ein Lauf ohne Treffer keins von beidem (er sagt
    etwas ueber den Markt, nicht ueber die Quelle). Die Fehlerserie zaehlt blockierte Laeufe vom neuesten an.
    """
    eigene = sorted((z for z in laeufe if ist_browserlauf(z)), key=lambda z: str(z.get("run_at") or ""), reverse=True)
    if not eigene:
        return {}
    erfolge = [z for z in eigene if z.get("state") == "ok" and int(z.get("count") or 0) > 0]
    serie = 0
    for z in eigene:
        if z.get("state") != "fail":
            break
        serie += 1
    neuester = eigene[0]
    return {
        "laeufe": len(eigene),
        "letzter_lauf": neuester.get("run_at"),
        "letzter_erfolg": erfolge[0].get("run_at") if erfolge else None,
        "letzte_rohtreffer": int(neuester.get("count") or 0),
        "letzte_neue_treffer": int(neuester.get("new_count") or 0),
        "neu_gesamt": sum(int(z.get("new_count") or 0) for z in eigene),
        "erfolgsrate": f"{round(len(erfolge) / len(eigene) * 100)}%",
        "fehler_serie": serie,
        "blockiert": sum(1 for z in eigene if z.get("state") == "fail"),
        "letzter_befund": str(neuester.get("detail") or "")[len(BROWSER_MARKE):].strip()[:160],
    }


def browser_bilanzen(db, quellen: list[str] | None = None) -> dict[str, dict]:
    """{Quelle: browser_bilanz} fuer alle Quellen mit Browserlaeufen (oder nur die genannten)."""
    try:
        zeilen = db.connect().execute(
            "SELECT scraper_name, run_at, state, count, new_count, detail FROM scraper_runs "
            "WHERE detail LIKE ?", (BROWSER_MARKE + "%",)).fetchall()
    except Exception:
        return {}
    je_quelle: dict[str, list] = {}
    for z in zeilen:
        d = dict(z)
        if quellen is not None and d["scraper_name"] not in quellen:
            continue
        je_quelle.setdefault(d["scraper_name"], []).append(d)
    return {q: browser_bilanz(z) for q, z in je_quelle.items()}


def registry_lage(name: str, registry: dict | None = None, zugang=None) -> dict:
    """Was die Registry ueber die Quelle sagt - als eigenes Feld statt eines alten `letzter_fehler`.

    `zugang`: Funktion(name) -> bool|None, ob die Zugangsschluessel eingerichtet sind (Tests tauschen sie aus).
    Rueckgabe: {} fuer eine gewoehnliche Quelle, sonst {"art": ..., "grund": ..., "weg": ...}.
    """
    if registry is None:
        from ..job_scraper import SOURCE_REGISTRY as registry
    from ..job_scraper import ENTFERNTE_QUELLEN
    if name in ENTFERNTE_QUELLEN:
        e = ENTFERNTE_QUELLEN[name]
        return {"art": "entfernt", "grund": e.get("grund", ""), "weg": e.get("ersatz", "")}
    info = registry.get(name)
    if info is None:
        return {"art": "unbekannt", "grund": "Diese Quelle kennt PBP nicht (mehr).", "weg": ""}
    if info.get("defekt"):
        return {"art": "defekt", "grund": info.get("defekt_grund") or "", "weg": info.get("manueller_fallback") or ""}
    if info.get("deprecated"):
        return {"art": "nur_im_browser", "grund": info.get("deprecated_grund") or "",
                "weg": info.get("manueller_fallback") or ""}
    if info.get("api_key_erforderlich"):
        eingerichtet = (zugang or _zugang_eingerichtet)(name)
        if eingerichtet is False:
            return {"art": "zugang_fehlt",
                    "grund": "Die Zugangsschlüssel fehlen; ohne sie fragt PBP die Quelle nicht ab. Das ist kein Defekt.",
                    "weg": f"Kostenlos registrieren: {info.get('registrierungs_url') or ''}, dann die Schlüssel in den "
                           "Einstellungen eintragen."}
        if eingerichtet:
            return {"art": "zugang_eingerichtet", "grund": "", "weg": ""}
    return {}


def _zugang_eingerichtet(name: str):
    if name != "adzuna":
        return None
    try:
        from ..job_scraper.adzuna import _get_credentials
        return bool(_get_credentials({}))
    except Exception:
        return None
