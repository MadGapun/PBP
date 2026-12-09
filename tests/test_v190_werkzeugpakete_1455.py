"""#1455 (H50) Werkzeugpakete und #1457 (H51, Server-Teil) gefuehrter Wechsel aus dem Chat.

Jedes Werkzeug gehoert zu genau einem Paket; sichtbar ist es, wenn sein Paket an ist UND (alltag/einstellung ODER
Expertenmodus). Die Rechnung steht in `werkzeug_katalog.sichtbar`, die Einstellung samt Vorgaben, Messung und Hinweis in
`services/werkzeugpakete.py`. Werkzeug `werkzeugpakete` und REST `/api/werkzeugpakete` rufen dieselben Funktionen.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
from pathlib import Path

import mcp.types
import pytest

ROOT = Path(__file__).resolve().parents[1]
GRUND_PFLICHT = {"pbp_capabilities", "werkzeugpakete", "pbp_grenze_melden", "firma_kontext"}


# ── Aufbau ────────────────────────────────────────────────────────────────────────────────────────────────────────

def _db(tmp_path, name="pakete.db"):
    from bewerbungs_assistent.database import Database
    db = Database(db_path=tmp_path / name)
    assert str(tmp_path) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    db.initialize()
    return db


def _server_bauen(db, *, start=True):
    from fastmcp import FastMCP

    from bewerbungs_assistent.prompts import register_prompts
    from bewerbungs_assistent.services import werkzeug_katalog as k
    from bewerbungs_assistent.services import werkzeugpakete as wp
    from bewerbungs_assistent.tools import register_all
    m = FastMCP("PBP Pakete-Test")
    register_all(m, db, logging.getLogger("test"))
    register_prompts(m, db, logging.getLogger("test"))
    if start:
        k.sichtbarkeit_anwenden(m, k.beim_start_sichtbar(db), pakete=wp.beim_start(db))
    return m


@pytest.fixture
def umgebung(tmp_path, monkeypatch):
    """Ein Server, wie ihn ein Mensch ohne Einstellung startet (keine Test-Schalter)."""
    monkeypatch.setenv("BA_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("BA_WERKZEUGPAKETE", raising=False)
    monkeypatch.delenv("BA_EXPERTENMODUS", raising=False)
    from bewerbungs_assistent.services import werkzeug_katalog as k
    from bewerbungs_assistent.services import werkzeugpakete as wp
    alt_server = k._SERVER["mcp"]
    wp._MESSUNG.update(schluessel=None, ergebnis=None)
    db = _db(tmp_path)
    m = _server_bauen(db)
    k.server_anmelden(m)
    yield db, m
    k._SERVER["mcp"] = alt_server
    k._SITZUNGEN.clear()
    wp._MESSUNG.update(schluessel=None, ergebnis=None)
    db.close()


def _call(m, name, args=None):
    async def _run():
        tool = await m.get_tool(name)
        assert tool is not None, f"{name} ist nicht sichtbar"
        res = await tool.run(args or {})
        return getattr(res, "structured_content", res)
    erg = asyncio.run(_run())
    return erg["result"] if isinstance(erg, dict) and set(erg) == {"result"} else erg


def _namen(m) -> set:
    return {t.name for t in asyncio.run(m.list_tools())}


def _registriert(m) -> set:
    return {t.name for t in asyncio.run(m.local_provider.list_tools())}


def _grund_alltag(m) -> set:
    from bewerbungs_assistent.services import werkzeug_katalog as k
    return {n for n in _registriert(m) if k.paket(n) == "grund" and not k.ausgeblendet(n)}


# ── Guard 1 und 2: die Zuordnung ──────────────────────────────────────────────────────────────────────────────────

def _zuordnungs_befunde(namen, zuordnung) -> list:
    """Guard 1: jedes Werkzeug genau ein Paket, jedes zugeordnete Werkzeug registriert (oder bewusst bedingt)."""
    from bewerbungs_assistent.services import werkzeug_katalog as k
    befunde = []
    zaehler: dict = {}
    for p, menge in zuordnung.items():
        for n in menge:
            zaehler[n] = zaehler.get(n, 0) + 1
    befunde += [f"{n} steht in {c} Paketen" for n, c in sorted(zaehler.items()) if c != 1]
    befunde += [f"{n} hat kein Paket" for n in sorted(namen) if n not in zaehler]
    befunde += [f"{n} ist zugeordnet, aber nicht registriert" for n in sorted(zaehler)
                if n not in namen and n not in k.API_WEG]
    befunde += [f"unbekanntes Paket {p}" for p in zuordnung if p not in k.PAKETE]
    return befunde


def test_guard1_jedes_werkzeug_hat_genau_ein_paket(umgebung):
    from bewerbungs_assistent.services import werkzeug_katalog as k
    _db_, m = umgebung
    assert _zuordnungs_befunde(_registriert(m), k.ZUORDNUNG) == []
    assert set(k.PAKETE) == set(k.ZUORDNUNG)


def test_guard1_gegenprobe(umgebung):
    """Ein Werkzeug ohne Paket und eines in zwei Paketen fallen auf (Lehre 5)."""
    from bewerbungs_assistent.services import werkzeug_katalog as k
    _db_, m = umgebung
    namen = _registriert(m) | {"neues_werkzeug_ohne_paket"}
    assert any("neues_werkzeug_ohne_paket hat kein Paket" in b for b in _zuordnungs_befunde(namen, k.ZUORDNUNG))
    doppelt = {**k.ZUORDNUNG, "system": k.ZUORDNUNG["system"] | {"stellen_anzeigen"}}
    assert any("stellen_anzeigen steht in 2 Paketen" in b for b in _zuordnungs_befunde(_registriert(m), doppelt))


def test_guard1_api_weg_hat_ein_paket():
    """Die Werkzeuge des API-Wegs werden nur mit Schluessel registriert; ein Paket haben sie trotzdem."""
    from bewerbungs_assistent.services import werkzeug_katalog as k
    assert {k.paket(n) for n in k.API_WEG} == {"system"}


def test_guard2_grundpaket_enthaelt_die_pflichtwerkzeuge_und_keine_wartung():
    from bewerbungs_assistent.services import werkzeug_katalog as k
    assert GRUND_PFLICHT <= k.ZUORDNUNG["grund"]
    assert not {n for n in k.ZUORDNUNG["grund"] if k.ausgeblendet(n)}
    assert k.PAKETE[0] == "grund"


def test_guard2_gegenprobe(monkeypatch):
    from bewerbungs_assistent.services import werkzeug_katalog as k
    monkeypatch.setitem(k.ZUORDNUNG, "grund", k.ZUORDNUNG["grund"] - {"firma_kontext"})
    assert not GRUND_PFLICHT <= k.ZUORDNUNG["grund"]


# ── Die Rechnung der Sichtbarkeit ─────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name,pakete,experten,erwartet", [
    ("stellen_anzeigen", (), False, True),                 # grund ist immer an
    ("stellen_bulk_bewerten", (), False, False),           # suchen aus
    ("stellen_bulk_bewerten", ("suchen",), False, True),
    ("stellen_urls_heilen", ("suchen",), False, False),    # wartung ohne Expertenmodus
    ("stellen_urls_heilen", ("suchen",), True, True),
    ("stellen_urls_heilen", ("bewerben",), True, False),   # Expertenmodus zeigt kein abgeschaltetes Paket
    ("phantom_termine_bereinigen", ("suchen",), True, False),
    ("unbekannt_ohne_paket", (), False, True),             # Testdoppel haengen nur am Tag
])
def test_sichtbar_rechnet_beide_dimensionen(name, pakete, experten, erwartet):
    from bewerbungs_assistent.services import werkzeug_katalog as k
    assert k.sichtbar(name, set(pakete), experten) is erwartet


def test_die_regel_wird_nur_einmal_angehaengt(umgebung):
    """FastMCPs enable/disable haengt je Aufruf eine Regel an; die Paketregel nicht."""
    from bewerbungs_assistent.services import werkzeug_katalog as k
    _db_, m = umgebung
    vorher = len(m._transforms)
    for i in range(5):
        k.sichtbarkeit_anwenden(m, bool(i % 2), pakete=["grund", "suchen"] if i % 2 else k.PAKETE)
    assert len(m._transforms) == vorher


def test_server_liste_entspricht_der_rechnung(umgebung):
    """Die Liste des Servers ist genau die Menge aus `sichtbare_werkzeuge` -- fuer mehrere Zustaende."""
    from bewerbungs_assistent.services import werkzeug_katalog as k
    _db_, m = umgebung
    alle = _registriert(m)
    for pakete in (["grund"], ["grund", "suchen"], list(k.PAKETE), ["grund", "bewerben", "system"]):
        for experten in (False, True):
            k.sichtbarkeit_anwenden(m, experten, pakete=pakete)
            assert _namen(m) == k.sichtbare_werkzeuge(alle, set(pakete), experten), (pakete, experten)


# ── Client: Sparsam liefert genau das Grundpaket, list_changed wird gemeldet ──────────────────────────────────────

class _Mitschrift:
    def __init__(self):
        self.geaendert = 0

    async def __call__(self, nachricht):
        if isinstance(nachricht, mcp.types.ServerNotification) and isinstance(
                nachricht.root, mcp.types.ToolListChangedNotification):
            self.geaendert += 1


async def _warten_auf(bedingung, s=3.0):
    for _ in range(int(s / 0.05)):
        if bedingung():
            return True
        await asyncio.sleep(0.05)
    return bedingung()


def test_client_sparsam_liefert_genau_das_grundpaket_und_meldet(umgebung):
    from fastmcp import Client
    db, m = umgebung
    mit = _Mitschrift()

    async def _run():
        async with Client(m, message_handler=mit) as c:
            vorher = {t.name for t in await c.list_tools()}
            erg = await c.call_tool("werkzeugpakete", {"aktion": "setzen", "voreinstellung": "sparsam",
                                                        "bestaetigt": True})
            assert await _warten_auf(lambda: mit.geaendert >= 1)
            nachher = {t.name for t in await c.list_tools()}
            return vorher, nachher, erg.structured_content

    vorher, nachher, erg = asyncio.run(_run())
    # Expertenmodus an (im Dashboard; das Werkzeug dafuer liegt im Paket system, das jetzt aus ist): das Grundpaket hat
    # keine Wartungswerkzeuge, die Liste bleibt gleich
    from bewerbungs_assistent.services import werkzeug_katalog as k
    assert "expertenmodus_setzen" not in nachher
    k.expertenmodus_setzen(db, True, mcp=m)
    experten = _namen(m)
    assert nachher == _grund_alltag(m)
    assert experten == _grund_alltag(m)
    assert len(vorher) > len(nachher)
    assert mit.geaendert >= 1
    erg = erg.get("result", erg)
    assert erg["voreinstellung"] == "sparsam" and erg["gemeldet"] >= 1
    assert db.get_setting("werkzeugpakete") == ["grund"]


def test_dashboard_weg_stellt_den_server_um_und_meldet(umgebung):
    """Der REST-Setzer laeuft in einem anderen Thread, ohne MCP-Anfrage."""
    from fastmcp import Client

    from bewerbungs_assistent.services import werkzeugpakete as wp
    db, m = umgebung
    mit = _Mitschrift()

    async def _run():
        async with Client(m, message_handler=mit) as c:
            await c.list_tools()  # die erste Nachricht: der Server lernt die Sitzung kennen
            ergebnis = {}
            t = threading.Thread(target=lambda: ergebnis.update(wp.setzen(db, voreinstellung="alles")))
            t.start()
            while t.is_alive():
                await asyncio.sleep(0.05)
            assert await _warten_auf(lambda: mit.geaendert >= 1)
            return {t.name for t in await c.list_tools()}, ergebnis

    namen, ergebnis = asyncio.run(_run())
    assert ergebnis["gemeldet"] == 1
    assert "anschreiben_exportieren" in namen and "kontakt_anlegen" in namen


def test_expertenmodus_respektiert_die_pakete(umgebung):
    from bewerbungs_assistent.services import werkzeug_katalog as k
    from bewerbungs_assistent.services import werkzeugpakete as wp
    db, m = umgebung
    wp.setzen(db, pakete=["grund", "suchen"], mcp=m)
    erg = k.expertenmodus_setzen(db, True, mcp=m)
    namen = _namen(m)
    assert "stellen_urls_heilen" in namen             # Wartung im Paket suchen
    assert "phantom_termine_bereinigen" not in namen  # Wartung im Paket bewerben, das aus ist
    assert erg["anzahl"] == len([n for n in k.WARTUNG | k.ENTWICKLER if k.paket(n) == "suchen"])
    assert "bewerben" in erg["pakete_aus"] and "bleiben verborgen" in erg["wirkung"]
    assert erg["wirkung"].endswith(k.WIRKUNG_SATZ)


# ── Vorgaben ──────────────────────────────────────────────────────────────────────────────────────────────────────

def test_frische_datenbank_bekommt_drei_pakete_und_speichert_sie(tmp_path, monkeypatch):
    monkeypatch.setenv("BA_DATA_DIR", str(tmp_path))
    from bewerbungs_assistent.services import werkzeugpakete as wp
    db = _db(tmp_path)
    try:
        erst = wp.pakete_lesen(db)
        assert erst == {"pakete": ["grund", "einrichten", "suchen"], "quelle": "vorgabe_neu"}
        assert db.get_setting("werkzeugpakete") == ["grund", "einrichten", "suchen"]
        assert wp.hinweis_offen(db) is False
        # eine Stunde spaeter gibt es ein Profil: die Vorgabe bleibt, sie ist gespeichert
        db.save_profile({"name": "Test Person", "email": "test@example.com"})
        assert wp.pakete_lesen(db) == {"pakete": ["grund", "einrichten", "suchen"], "quelle": "gespeichert"}
        assert wp.voreinstellung_von(erst["pakete"]) == "eigene"
    finally:
        db.close()


def test_datenbank_im_stand_vor_den_paketen_behaelt_alles_und_bekommt_den_hinweis(tmp_path, monkeypatch):
    """Stand 1.8.14: Daten vorhanden, Einstellung `werkzeugpakete` fehlt -> alles, Hinweis einmal."""
    monkeypatch.setenv("BA_DATA_DIR", str(tmp_path))
    from bewerbungs_assistent.services import werkzeug_katalog as k
    from bewerbungs_assistent.services import werkzeugpakete as wp
    db = _db(tmp_path)
    try:
        db.save_profile({"name": "Test Person", "email": "test@example.com"})
        db.connect().execute("DELETE FROM settings WHERE key IN ('werkzeugpakete', 'werkzeugpakete_hinweis')")
        db.connect().commit()
        assert db.get_setting("werkzeugpakete") is None
        assert wp.pakete_lesen(db) == {"pakete": list(k.PAKETE), "quelle": "vorgabe_bestehend"}
        assert wp.hinweis_offen(db) is True
        assert wp.anzeigen(db)["hinweis_nach_update"] is True
        assert wp.hinweis_gesehen(db) == {"hinweis_nach_update": False}
        assert wp.anzeigen(db)["hinweis_nach_update"] is False
        assert wp.pakete_lesen(db)["quelle"] == "gespeichert"
    finally:
        db.close()


@pytest.mark.parametrize("wert", ["kaputt", [], ["grund", "gibtsnicht"], {"a": 1}, [1, 2]])
def test_unlesbare_einstellung_ergibt_alles_ohne_sie_zu_ueberschreiben(tmp_path, monkeypatch, wert):
    monkeypatch.setenv("BA_DATA_DIR", str(tmp_path))
    from bewerbungs_assistent.services import werkzeug_katalog as k
    from bewerbungs_assistent.services import werkzeugpakete as wp
    db = _db(tmp_path)
    try:
        db.set_setting("werkzeugpakete", wert)
        assert wp.pakete_lesen(db) == {"pakete": list(k.PAKETE), "quelle": "unlesbar"}
        assert db.get_setting("werkzeugpakete") == wert
    finally:
        db.close()


def test_kaputtes_json_ergibt_alles(tmp_path, monkeypatch):
    monkeypatch.setenv("BA_DATA_DIR", str(tmp_path))
    from bewerbungs_assistent.services import werkzeug_katalog as k
    from bewerbungs_assistent.services import werkzeugpakete as wp
    db = _db(tmp_path)
    try:
        db.connect().execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('werkzeugpakete', '[grund')")
        db.connect().commit()
        assert wp.pakete_lesen(db)["pakete"] == list(k.PAKETE)
        assert wp.beim_start(db) == list(k.PAKETE)
    finally:
        db.close()


def test_server_start_frisch_zeigt_drei_pakete(umgebung):
    from bewerbungs_assistent.services import werkzeug_katalog as k
    _db_, m = umgebung
    erwartet = k.sichtbare_werkzeuge(_registriert(m), {"grund", "einrichten", "suchen"}, False)
    assert _namen(m) == erwartet
    assert "ersterfassung_starten" in erwartet  # "Starte die Ersterfassung" traegt sofort


def test_server_start_mit_altbestand_zeigt_alles(tmp_path, monkeypatch):
    monkeypatch.setenv("BA_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("BA_WERKZEUGPAKETE", raising=False)
    monkeypatch.delenv("BA_EXPERTENMODUS", raising=False)
    from bewerbungs_assistent.services import werkzeug_katalog as k
    db = _db(tmp_path)
    try:
        db.save_profile({"name": "Test Person", "email": "test@example.com"})
        m = _server_bauen(db)
        assert _namen(m) == k.sichtbare_werkzeuge(_registriert(m), set(k.PAKETE), False)
    finally:
        db.close()


def test_umgebungsvariable_ueberstimmt_ohne_zu_speichern(tmp_path, monkeypatch):
    monkeypatch.setenv("BA_DATA_DIR", str(tmp_path))
    from bewerbungs_assistent.services import werkzeug_katalog as k
    from bewerbungs_assistent.services import werkzeugpakete as wp
    db = _db(tmp_path)
    try:
        monkeypatch.setenv("BA_WERKZEUGPAKETE", "alles")
        assert wp.beim_start(db) == list(k.PAKETE)
        # die Vorgabe des ersten Starts ist trotzdem festgelegt
        assert db.get_setting("werkzeugpakete") == ["grund", "einrichten", "suchen"]
        monkeypatch.setenv("BA_WERKZEUGPAKETE", "suchen,bewerben")
        assert wp.beim_start(db) == ["grund", "suchen", "bewerben"]
    finally:
        db.close()


def test_server_py_legt_die_pakete_beim_start_an():
    """DoD 8c: der Start ruft die Pakete wirklich auf, nach dem Registrieren."""
    quelle = (ROOT / "src" / "bewerbungs_assistent" / "server.py").read_text(encoding="utf-8")
    reg = quelle.index("register_all(mcp, db, logger)")
    start = quelle.index("_werkzeugpakete.beim_start(db)")
    anw = quelle.index("pakete=_pakete_beim_start)")
    assert reg < start < anw


# ── Werkzeug und REST: eine Funktion ──────────────────────────────────────────────────────────────────────────────

VERTRAG_OBEN = {"pakete", "voreinstellung", "voreinstellungen", "grundlast", "wirkung", "hinweis_nach_update"}
VERTRAG_PAKET = {"id", "name", "beschreibung", "an", "abschaltbar", "werkzeuge", "zeichen", "anteil"}


def test_werkzeug_anzeigen_folgt_dem_vertrag(umgebung):
    from bewerbungs_assistent.services import werkzeug_katalog as k
    _db_, m = umgebung
    erg = _call(m, "werkzeugpakete", {})
    assert VERTRAG_OBEN <= set(erg)
    assert [p["id"] for p in erg["pakete"]] == list(k.PAKETE)
    for p in erg["pakete"]:
        assert VERTRAG_PAKET <= set(p)
        assert p["abschaltbar"] is (p["id"] != "grund")
        assert 2 <= len(p["beispiele"]) <= 3
    assert erg["pakete"][0]["name"] == "Immer dabei"
    assert {v["id"] for v in erg["voreinstellungen"]} == {"sparsam", "schritt", "alles", "eigene"}
    schritt = next(v for v in erg["voreinstellungen"] if v["id"] == "schritt")
    assert schritt["waehlbar"] is False and schritt["grund_nicht_waehlbar"]
    assert erg["wirkung"] == k.WIRKUNG_SATZ
    assert erg["voreinstellung"] == "eigene"  # die drei Pakete einer frischen Installation


def test_setzen_ohne_bestaetigung_aendert_nichts(umgebung):
    db, m = umgebung
    vorher = db.get_setting("werkzeugpakete")
    erg = _call(m, "werkzeugpakete", {"aktion": "setzen", "voreinstellung": "sparsam"})
    assert erg["vorschau"] is True and erg["ausschalten"] == ["einrichten", "suchen"]
    assert db.get_setting("werkzeugpakete") == vorher


def test_setzen_mit_unbekannter_kennung(umgebung):
    db, m = umgebung
    assert "Unbekanntes Paket" in _call(m, "werkzeugpakete", {"aktion": "setzen", "pakete": ["xyz"],
                                                                "bestaetigt": True})["fehler"]
    assert "noch nicht wählbar" in _call(m, "werkzeugpakete", {"aktion": "setzen", "voreinstellung": "schritt",
                                                                "bestaetigt": True})["fehler"]
    erg = _call(m, "werkzeugpakete", {"aktion": "setzen", "pakete": ["bewerben"], "bestaetigt": True})
    assert db.get_setting("werkzeugpakete") == ["grund", "bewerben"]  # grund wird immer ergaenzt
    assert erg["voreinstellung"] == "eigene"


def test_rest_get_und_put_aus_derselben_funktion(umgebung):
    from fastapi.testclient import TestClient

    import bewerbungs_assistent.dashboard as dash
    from bewerbungs_assistent.services import werkzeug_katalog as k
    db, m = umgebung
    dash._db = db
    c = TestClient(dash.app)
    get = c.get("/api/werkzeugpakete").json()
    assert get == _call(m, "werkzeugpakete", {})
    put = c.put("/api/werkzeugpakete", json={"voreinstellung": "sparsam"})
    assert put.status_code == 200 and put.json()["voreinstellung"] == "sparsam"
    assert put.json()["gemeldet"] == 0  # Server angemeldet, aber keine Sitzung verbunden
    assert _namen(m) == _grund_alltag(m)
    put = c.put("/api/werkzeugpakete", json={"pakete": ["suchen"]})
    assert db.get_setting("werkzeugpakete") == ["grund", "suchen"]
    assert put.json()["wirkung"] == k.WIRKUNG_SATZ
    for falsch in ({"pakete": ["xyz"]}, {"voreinstellung": "gibtsnicht"}, {"pakete": "suchen"}, {}, []):
        r = c.put("/api/werkzeugpakete", json=falsch)
        assert r.status_code == 400 and r.json()["nachricht"], falsch
    assert db.get_setting("werkzeugpakete") == ["grund", "suchen"]
    assert c.put("/api/werkzeugpakete/hinweis", json={"gesehen": True}).json() == {"hinweis_nach_update": False}
    assert c.put("/api/werkzeugpakete/hinweis", json={}).status_code == 400


def test_wirkungssatz_ist_eine_konstante_ueberall(umgebung):
    """Nach der Client-Probe (#1454) wird nur WIRKUNG_SATZ geaendert."""
    from bewerbungs_assistent.services import werkzeug_katalog as k
    from bewerbungs_assistent.services import werkzeugpakete as wp
    db, m = umgebung
    assert wp.WIRKUNG_SATZ is k.WIRKUNG_SATZ
    assert k.WIRKUNG_SATZ in k.expertenmodus_setzen(db, False, mcp=m)["wirkung"]
    assert _call(m, "werkzeugpakete", {})["wirkung"] == k.WIRKUNG_SATZ
    quelle = "".join(p.read_text(encoding="utf-8-sig") for p in (ROOT / "src").rglob("*.py"))
    assert quelle.count("Claude Desktop ganz beenden und neu starten") == 1


# ── Messung je Paket (Laufzeit) ───────────────────────────────────────────────────────────────────────────────────

def test_anteile_werden_zur_laufzeit_gemessen(umgebung):
    from bewerbungs_assistent.services import grundlast
    from bewerbungs_assistent.services import werkzeugpakete as wp
    _db_, m = umgebung
    erg = _call(m, "werkzeugpakete", {})
    assert erg["grundlast"]["gemessen"] is True
    summe = sum(p["zeichen"] for p in erg["pakete"])
    alle = grundlast.messen_aus_werkzeugen(
        [t for t in asyncio.run(m.local_provider.list_tools()) if not t.tags & {"wartung", "entwickler"}])
    assert summe == alle["zeichen"] == erg["grundlast"]["zeichen_alle"]
    assert 98 <= sum(p["anteil"] for p in erg["pakete"]) <= 102  # Rundung
    sparsam = next(v for v in erg["voreinstellungen"] if v["id"] == "sparsam")
    assert sparsam["anteil"] == erg["pakete"][0]["anteil"]
    assert next(v for v in erg["voreinstellungen"] if v["id"] == "alles")["anteil"] == 100
    m1 = wp.messung(m)
    assert wp.messung(m) is m1  # einmal je Prozess und Werkzeugliste

    @m.tool(name="zusatz_ohne_paket")
    def zusatz_ohne_paket() -> dict:
        return {}

    m2 = wp.messung(m)
    assert m2 is not m1 and m2["ohne_paket"]["werkzeuge"] == 1


def test_ohne_server_ist_der_anteil_unbekannt(tmp_path, monkeypatch):
    """Unbekannt ist ein eigener Zustand: das Dashboard allein misst nicht und sagt das."""
    monkeypatch.setenv("BA_DATA_DIR", str(tmp_path))
    from bewerbungs_assistent.services import werkzeug_katalog as k
    from bewerbungs_assistent.services import werkzeugpakete as wp
    alt = k._SERVER["mcp"]
    k._SERVER["mcp"] = None
    db = _db(tmp_path)
    try:
        erg = wp.anzeigen(db)
        assert erg["grundlast"] == {"zeichen_an": None, "zeichen_alle": None, "anteil_an": None,
                                    "gemessen": False, "einheit": "Zeichen"}
        assert all(p["anteil"] is None and p["zeichen"] is None for p in erg["pakete"])
    finally:
        k._SERVER["mcp"] = alt
        db.close()


# ── #1457: Link, pbp_capabilities, dashboard_saetze, ki_gate, Prompts ────────────────────────────────────────────

def test_einstellungs_link_testdaten_stimmen(monkeypatch):
    """Die Testdaten des Pakets karte (JavaScript-Leser) gelten auch fuer den Python-Bau: gleiche Form, alle Pakete."""
    from bewerbungs_assistent.services import dashboard_link as dl
    from bewerbungs_assistent.services import werkzeug_katalog as k
    faelle = json.loads((ROOT / "tests" / "fixtures" / "einstellung_links.json").read_text(encoding="utf-8"))
    monkeypatch.setenv("BA_DASHBOARD_PORT", "8250")
    assert {f["eingabe"]["paket"] for f in faelle if "paket" in f["eingabe"]} == set(k.PAKETE)
    for fall in faelle:
        assert dl.einstellung_hash(**fall["eingabe"]) == fall["link"]
        assert dl.einstellung_link(**fall["eingabe"]) == "http://localhost:8250/" + fall["link"]
    assert dl.einstellung_hash() == "#einstellungen/claude"
    assert dl.einstellung_hash(paket="suchen", ki="jobsuche") == "#einstellungen/claude?paket=suchen&ki=jobsuche"
    for falsch in ({"paket": "Bewerben"}, {"paket": "bewerben&ki=x"}, {"ki": "coaching?x=1"}, {"paket": "a b"},
                   {"reiter": "../x"}):
        with pytest.raises(ValueError):
            dl.einstellung_hash(**falsch)


def test_einstellungs_link_nimmt_den_port_aus_der_umgebung(monkeypatch):
    from bewerbungs_assistent.services import dashboard_link as dl
    monkeypatch.setenv("BA_DASHBOARD_PORT", "8251")
    assert dl.einstellung_link(paket="bewerben") == "http://localhost:8251/#einstellungen/claude?paket=bewerben"


def test_ein_link_schaltet_nie(umgebung):
    """Der Server hat keinen Weg, ueber einen Link (GET) zu schalten: der einzige Setzer ist PUT/das Werkzeug."""
    from fastapi.testclient import TestClient

    import bewerbungs_assistent.dashboard as dash
    db, _m = umgebung
    dash._db = db
    c = TestClient(dash.app)
    vorher = db.get_setting("werkzeugpakete")
    for weg in ("/api/werkzeugpakete?paket=bewerben", "/api/werkzeugpakete?voreinstellung=alles",
                "/#einstellungen/claude?paket=bewerben"):
        c.get(weg)
    assert db.get_setting("werkzeugpakete") == vorher
    routen = [r for r in dash.app.routes if getattr(r, "path", "").startswith("/api/werkzeugpakete")]
    schreibend = {(r.path, m) for r in routen for m in r.methods if m not in ("GET", "HEAD")}
    assert schreibend == {("/api/werkzeugpakete", "PUT"), ("/api/werkzeugpakete/hinweis", "PUT")}


def test_capabilities_nennt_abgeschaltete_pakete_mit_link(umgebung):
    from bewerbungs_assistent.services import werkzeugpakete as wp
    db, m = umgebung
    wp.setzen(db, voreinstellung="sparsam", mcp=m)
    erg = _call(m, "pbp_capabilities", {})
    aus = {p["paket"]: p for p in erg["pakete_aus"]}
    assert set(aus) == {"einrichten", "suchen", "bewerben", "dokumente", "nachfassen", "auswerten", "system"}
    bew = aus["bewerben"]
    assert bew["link"].endswith("#einstellungen/claude?paket=bewerben")
    assert 2 <= len(bew["beispiele"]) <= 3 and isinstance(bew["anteil"], int)
    assert "bewerbungen" in bew["kategorien"] and bew["grund"] and bew["naechster_schritt"]
    assert "bewerben" in erg["kategorien"]["bewerbungen"]["paket_aus"]
    # Aufruf mit der Kennung des Pakets: genau die Auskunft
    k = _call(m, "pbp_capabilities", {"kategorie": "bewerben"})
    assert k["paket_aus"] is True and [p["paket"] for p in k["pakete"]] == ["bewerben"]
    # eine Kategorie, deren Werkzeuge alle in ausgeschalteten Paketen liegen: Auskunft statt Liste
    d = _call(m, "pbp_capabilities", {"kategorie": "dokumente"})
    assert d["paket_aus"] is True and "tools" not in d
    assert {"dokumente", "einrichten", "bewerben"} <= {p["paket"] for p in d["pakete"]}
    # gemischt: die Liste bleibt, die unsichtbaren Werkzeuge sind benannt
    b = _call(m, "pbp_capabilities", {"kategorie": "bewerbungen"})
    assert b["tools"] and "anschreiben_exportieren" in b["nicht_sichtbar"]
    assert "bewerbung_erstellen" not in b["nicht_sichtbar"]


def test_capabilities_bei_allem_an_ohne_auskunft(umgebung):
    from bewerbungs_assistent.services import werkzeugpakete as wp
    db, m = umgebung
    wp.setzen(db, voreinstellung="alles", mcp=m)
    erg = _call(m, "pbp_capabilities", {})
    assert erg["pakete_aus"] == [] and erg["pakete_hinweis"] is None
    assert not any("paket_aus" in v for v in erg["kategorien"].values())
    assert "pakete_aus" not in _call(m, "pbp_capabilities", {"kategorie": "bewerbungen"})


def test_dashboard_saetze_tragen_paket_und_link_ueber_alle_eintraege():
    """Ueber ALLE Eintraege, nicht nur die heute bekannten."""
    from bewerbungs_assistent.services import werkzeug_katalog as k
    from bewerbungs_assistent.services.onboarding_hints import HINT_DEFINITIONS, dashboard_saetze
    mit_werkzeug = [h for h in HINT_DEFINITIONS if h.get("cta_tool")]
    alle_aus = [p for p in k.PAKETE if p != "grund"]
    saetze = dashboard_saetze(alle_aus)
    assert len(saetze) == len(mit_werkzeug)
    for s in saetze:
        assert s["paket"] == k.paket(s["werkzeug"]) and s["paket"] is not None, s
        if s["paket"] != "grund":
            assert s["paket_aus"] is True and f"paket={s['paket']}" in s["link"] and s["grund"], s
    for s in dashboard_saetze(()):
        assert "paket_aus" not in s and "link" not in s


def test_ki_gate_liefert_den_link_zum_schalter(tmp_path, monkeypatch):
    monkeypatch.setenv("BA_DATA_DIR", str(tmp_path))
    from bewerbungs_assistent.tools import ki_gate
    db = _db(tmp_path)
    try:
        db.set_ki_features(coaching=False)
        assert not db.is_ki_feature_enabled("coaching")
        g = ki_gate(db, "coaching")
        assert g["link"].endswith("#einstellungen/claude?ki=coaching")
        assert g["link"] in g["hinweis"]
    finally:
        db.close()


def _prompt_texte(m) -> dict:
    async def _run():
        aus = {}
        for p in await m.list_prompts():
            r = await p.render({})
            aus[p.name] = "\n".join(x.content.text for x in r.messages)
        return aus
    return asyncio.run(_run())


def _genannte_pakete(text: str) -> set:
    from bewerbungs_assistent.services import werkzeug_katalog as k
    return {k.paket(w) for w in re.findall(r"[a-z][a-z0-9_]+", text)} - {None, "grund"}


def test_prompt_tabelle_haelt_die_genannten_werkzeuge(tmp_path, monkeypatch):
    """Jeder Prompt, der ein Werkzeug nennt, nennt auch dessen Paket -- und kein Paket ohne Werkzeug. Zwei Lagen
    (ohne und mit Profil), weil die Texte aus dem Bestand entstehen."""
    monkeypatch.setenv("BA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("BA_WERKZEUGPAKETE", "alles")
    from bewerbungs_assistent.services import werkzeugpakete as wp
    genannt: dict = {}
    for lage in ("leer", "profil"):
        db = _db(tmp_path, f"{lage}.db")
        try:
            if lage == "profil":
                db.save_profile({"name": "Test Person", "email": "test@example.com"})
            db.set_setting("werkzeugpakete", ["grund", "einrichten", "suchen", "bewerben", "dokumente",
                                              "nachfassen", "auswerten", "system"])
            for name, text in _prompt_texte(_server_bauen(db)).items():
                genannt.setdefault(name, set()).update(_genannte_pakete(text))
        finally:
            db.close()
    assert set(genannt) == set(wp.PROMPT_PAKETE)
    for name, pakete in genannt.items():
        assert pakete == set(wp.PROMPT_PAKETE[name]), name


def test_prompt_beginnt_mit_dem_hinweis_wenn_ein_paket_fehlt(umgebung):
    from bewerbungs_assistent.services import werkzeugpakete as wp
    db, m = umgebung
    wp.setzen(db, voreinstellung="sparsam", mcp=m)
    texte = _prompt_texte(m)
    for name, pakete in wp.PROMPT_PAKETE.items():
        if pakete:
            assert texte[name].startswith("ZUERST (Werkzeugpakete)"), name
            for p in pakete:
                assert f"paket={p}" in texte[name].split("\n\n", 1)[0], (name, p)
        else:
            assert not texte[name].startswith("ZUERST"), name
    wp.setzen(db, voreinstellung="alles", mcp=m)
    assert not any(t.startswith("ZUERST") for t in _prompt_texte(m).values())


def test_guard3_server_anweisung_fuehrt_zu_h51():
    """Die Server-Anweisung nennt Werkzeuge abschaltbarer Pakete; der Satz zu fehlenden Werkzeugen fuehrt dann zu
    pbp_capabilities (Grund und Link)."""
    quelle = (ROOT / "src" / "bewerbungs_assistent" / "server.py").read_text(encoding="utf-8")
    anweisung = quelle[quelle.index('PBP_INSTRUCTIONS = f"""'):]
    anweisung = anweisung[:anweisung.index('"""\n', 25)]
    assert _genannte_pakete(anweisung), "Gegenprobe: die Anweisung nennt abschaltbare Werkzeuge"
    flach = " ".join(anweisung.split())
    assert "Fehlt ein Werkzeug, zuerst pbp_capabilities()" in flach
    assert "ausgeschalteten Bereich" in flach and "nicht aus" in flach


def test_guard3_profil_status_fuehrt_zum_schalter(umgebung):
    """Eine Werkzeugantwort mit naechstem Schritt: ohne Profil nennt sie die Ersterfassung (Paket einrichten)."""
    from bewerbungs_assistent.services import werkzeugpakete as wp
    db, m = umgebung
    wp.setzen(db, voreinstellung="sparsam", mcp=m)
    erg = _call(m, "profil_status")
    assert "einrichten" in {p["paket"] for p in erg.get("pakete_aus", [])}, erg
    wp.setzen(db, voreinstellung="alles", mcp=m)
    assert "pakete_aus" not in _call(m, "profil_status")


def test_ki_schalter_bleiben_getrennt(umgebung):
    """Ein Paket schaltet keinen KI-Schalter, und ein KI-Schalter blendet kein Werkzeug aus."""
    from bewerbungs_assistent.services import werkzeugpakete as wp
    db, m = umgebung
    vorher = db.get_ki_features()
    wp.setzen(db, voreinstellung="sparsam", mcp=m)
    wp.setzen(db, voreinstellung="alles", mcp=m)
    assert db.get_ki_features() == vorher
    quelle = (ROOT / "src" / "bewerbungs_assistent" / "services" / "werkzeugpakete.py").read_text(encoding="utf-8")
    assert "set_ki_features" not in quelle and "import ki_zuordnung" not in quelle


def test_workflow_starten_beginnt_mit_dem_hinweis(umgebung):
    """workflow_starten (Grundpaket) liefert dieselben Texte wie die Slash-Befehle -- mit demselben Hinweis."""
    from bewerbungs_assistent.services import werkzeugpakete as wp
    from bewerbungs_assistent.tools.workflows import _prompt_registry
    db, m = umgebung
    assert set(_prompt_registry(db)) <= set(wp.PROMPT_PAKETE)
    wp.setzen(db, voreinstellung="sparsam", mcp=m)
    erg = _call(m, "workflow_starten", {"name": "bewerbung_schreiben"})
    assert erg["anweisungen"].startswith("ZUERST (Werkzeugpakete)")
    assert "paket=bewerben" in erg["anweisungen"].split("\n\n", 1)[0]
    wp.setzen(db, voreinstellung="alles", mcp=m)
    assert not _call(m, "workflow_starten", {"name": "bewerbung_schreiben"})["anweisungen"].startswith("ZUERST")
