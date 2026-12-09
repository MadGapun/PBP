"""Grundlast der Werkzeugliste (#1453, H48): wie viel PBP bei JEDER Nachricht an die KI schickt.

Bei jeder Nachricht geht die Liste der sichtbaren Werkzeuge mit (Name, Beschreibung, Eingabe- und Ausgabeschema,
Annotations). Diese Last entsteht, bevor der Mensch etwas gefragt hat. Gemessen wird in ZEICHEN der Werkzeugliste, so wie
sie ueber die Leitung geht (kompaktes JSON je Werkzeug, `tools/list`). Tokens haengen vom Tokenizer des Anbieters ab und
stehen hoechstens als grobe Spanne daneben, ausdruecklich als Schaetzung (Lehre 2: Unbekanntes sieht nicht aus wie Gemessenes).

Eine Frage, eine Funktion: `messen(mcp)` ist die einzige Rechnung. Leser: `scripts/werkzeug_inventar.py --groesse`,
`pbp_capabilities` (Feld `grundlast`) und spaeter die Einstellungsseite (G167). Der Messtest
`tests/test_v190_grundlast_1453.py` haelt die Alltagsliste unter `GRENZWERT_ALLTAG`.

Abgrenzung: `werkzeug_katalog` entscheidet, WAS sichtbar ist; dieses Modul misst nur, was dabei herauskommt.

Messung 04.12.2026 (v1.8.14, `main` b28c1cc3): 261 sichtbare Werkzeuge, 242.090 Zeichen kompakt (252.619 mit lesbaren
Trennzeichen `", "`/`": "`, so stand es in #1453 als 252.358). Beschreibungen 80.647, Eingabeschemas 120.029.
"""
from __future__ import annotations

import json
import statistics
from typing import Any, Iterable

#: Obergrenze der Alltagsliste in Zeichen: gemessener Stand 242.090 plus 5 % Spielraum (#1453). Gesenkt wird sie bewusst,
#: wenn die Werkzeugpakete (H50) die Last senken; angehoben wird sie NIE still, sondern nur mit Begruendung im CHANGELOG.
GRENZWERT_ALLTAG = 254_200

#: Die Last von 1.8.14 (Normalbetrieb, kompakt): Bezug der Zielwerte im Release-Tor 1.9 (#1463, Punkt 1).
LAST_1_8_14 = 242_090

#: Obergrenzen je Voreinstellung (#1455, Guard 4): "Sparsam" hoechstens 12 %, die Vorgabe einer Neuinstallation
#: (grund, einrichten, suchen) hoechstens 50 % der Last von 1.8.14 -- die Zielwerte aus dem Release-Tor.
GRENZWERT_VOREINSTELLUNG = {"sparsam": LAST_1_8_14 * 12 // 100, "neu": LAST_1_8_14 * 50 // 100}

#: Obergrenzen je Paket im Normalbetrieb (#1455, Guard 4): gemessen am 09.12.2026 plus 5 % Spielraum. Angehoben wird
#: eine Grenze nie still, sondern nur mit Begruendung im CHANGELOG (wie `GRENZWERT_ALLTAG`).
GRENZWERT_JE_PAKET = {
    "grund": 28_700, "einrichten": 39_500, "suchen": 51_000, "bewerben": 30_800,
    "dokumente": 22_100, "nachfassen": 28_300, "auswerten": 15_000, "system": 40_800,
}

#: Grobe Umrechnung Zeichen -> Tokens fuer die Spanne (deutscher Text und JSON). Keine Messung, nur eine Groessenordnung.
ZEICHEN_JE_TOKEN = (4.0, 3.0)


def _kompakt(obj: Any) -> int:
    if obj is None:
        return 0
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))


def _parametertexte(schema: Any) -> int:
    """Summe der Laengen aller `description`-Texte im Eingabeschema (rekursiv, auch in $defs)."""
    if isinstance(schema, dict):
        n = 0
        for k, v in schema.items():
            if k == "description" and isinstance(v, str):
                n += len(v)
            else:
                n += _parametertexte(v)
        return n
    if isinstance(schema, list):
        return sum(_parametertexte(x) for x in schema)
    return 0


def _als_wire(tool: Any) -> dict:
    """Ein Werkzeug als das JSON-Objekt, das ein MCP-Client in `tools/list` bekommt."""
    if hasattr(tool, "to_mcp_tool"):
        tool = tool.to_mcp_tool()
    return tool.model_dump(by_alias=True, exclude_none=True, mode="json")


def zeichen_je_werkzeug(werkzeuge: Iterable[Any]) -> dict[str, int]:
    """Zeichen je Werkzeug, gezaehlt wie `messen_aus_werkzeugen` (dieselbe Wire-Form). Grundlage der Anteile je Paket (#1455)."""
    je: dict[str, int] = {}
    for t in werkzeuge:
        d = _als_wire(t)
        je[d["name"]] = je.get(d["name"], 0) + _kompakt(d)
    return je


def registrierte_werkzeuge_sync(mcp) -> list:
    """Alle registrierten Werkzeuge (unabhaengig von der Sichtbarkeit), auch aus synchronem Code in einem anderen Thread."""
    import asyncio
    lokal = getattr(mcp, "local_provider", None)

    async def _liste():
        return list(await lokal.list_tools()) if lokal is not None else list(await mcp.list_tools())
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_liste())
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(_liste())).result(timeout=30)


def messen_aus_werkzeugen(werkzeuge: Iterable[Any]) -> dict:
    """Groesse einer Werkzeugliste mit Zerlegung. Nimmt FastMCP- oder MCP-Werkzeuge."""
    je: dict[str, int] = {}
    teile = {"beschreibungen": 0, "eingabeschemas": 0, "parametertexte": 0, "ausgabeschemas": 0, "annotations": 0}
    for t in werkzeuge:
        d = _als_wire(t)
        groesse = _kompakt(d)
        je[d["name"]] = je.get(d["name"], 0) + groesse
        teile["beschreibungen"] += len(d.get("description") or "")
        teile["eingabeschemas"] += _kompakt(d.get("inputSchema"))
        teile["parametertexte"] += _parametertexte(d.get("inputSchema"))
        teile["ausgabeschemas"] += _kompakt(d.get("outputSchema"))
        teile["annotations"] += _kompakt(d.get("annotations"))
    zeichen = sum(je.values())
    rest = zeichen - (teile["beschreibungen"] + teile["eingabeschemas"] + teile["ausgabeschemas"] + teile["annotations"])
    groesste = sorted(je.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
    return {
        "werkzeuge": len(je),
        "zeichen": zeichen,
        "teile": {**teile, "rest": rest},
        "median": int(statistics.median(je.values())) if je else 0,
        "groesste": [{"name": n, "zeichen": z} for n, z in groesste],
        "tokens_geschaetzt": {
            "von": int(zeichen / ZEICHEN_JE_TOKEN[0]),
            "bis": int(zeichen / ZEICHEN_JE_TOKEN[1]),
            "hinweis": "grobe Schätzung, die genaue Zahl hängt vom KI-Anbieter ab",
        },
    }


async def messen(mcp) -> dict:
    """Grundlast je Zustand: `sichtbar` (was der Client JETZT bekommt) und `alle` (Expertenmodus: alles registrierte)."""
    sichtbar = await mcp.list_tools()
    lokal = getattr(mcp, "local_provider", None)
    alle = await lokal.list_tools() if lokal is not None else sichtbar
    return {"sichtbar": messen_aus_werkzeugen(sichtbar), "alle": messen_aus_werkzeugen(alle),
            "grenzwert_alltag": GRENZWERT_ALLTAG, "einheit": "Zeichen"}


def messen_sync(mcp) -> dict:
    """`messen` aus synchronem Code, auch wenn in diesem Thread schon eine Ereignisschleife laeuft."""
    import asyncio
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(messen(mcp))
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(messen(mcp))).result(timeout=30)


def grenzwert_pruefen(messung: dict, grenzwert: int = GRENZWERT_ALLTAG) -> list[str]:
    """Befunde (leer = in Ordnung): die Alltagsliste darf den Grenzwert nicht ueberschreiten."""
    zeichen = messung["zeichen"]
    if zeichen <= grenzwert:
        return []
    top = ", ".join(f"{g['name']} ({g['zeichen']})" for g in messung["groesste"][:3])
    return [f"Die Werkzeugliste hat {zeichen} Zeichen, der Grenzwert ist {grenzwert} (#1453). Größte: {top}."]


def pakete_pruefen(je_paket: dict, grenzwerte: dict | None = None) -> list[str]:
    """Befunde (leer = in Ordnung): Zeichen je Paket (`{paket: zeichen}`) gegen `GRENZWERT_JE_PAKET`.

    Ein Paket ohne Grenzwert ist selbst ein Befund: ein neues Paket braucht eine Grenze.
    """
    grenzen = GRENZWERT_JE_PAKET if grenzwerte is None else grenzwerte
    befunde = []
    for paket, zeichen in je_paket.items():
        grenze = grenzen.get(paket)
        if grenze is None:
            befunde.append(f"Das Paket {paket} hat keinen Grenzwert (#1455).")
        elif zeichen > grenze:
            befunde.append(f"Das Paket {paket} hat {zeichen} Zeichen, der Grenzwert ist {grenze} (#1455).")
    return befunde
