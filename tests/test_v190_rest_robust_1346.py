"""#1346: die Dashboard-Schnittstelle bleibt bei kaputten Eingaben heil.

Befund (drittes Gesamt-Review, Stand 1.8.4): scheitert ein Schreibaufruf mitten in der Arbeit, bleibt die Transaktion
des Arbeits-Threads offen; der naechste erfolgreiche Aufruf auf demselben Thread schreibt die halbe Aenderung mit fest.
Kaputte Eingaben (falscher Typ, leeres Objekt) enden als Serverfehler, und Verknuepfungen oder Kosten lassen sich fuer
eine Bewerbung anlegen, die es nicht gibt.

Gemessen vor dem Fix (09.12.2026, Probelauf unten, 9 Eingaben je Route): siehe `test_probelauf_*` und den Bericht zu #1346.

Der Probelauf liest die schreibenden Routen ZUR LAUFZEIT aus der App -- keine feste Liste. Eine Route, die ein anderes
Paket spaeter hinzufuegt, ist damit automatisch dabei. Ausgenommen sind nur Routen, die Prozesse starten, Fenster
oeffnen oder die lokale KI wecken (Liste `_NICHT_PROBEN`, jede mit Grund).
"""
from __future__ import annotations

import importlib
import inspect
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

import pytest
from fastapi import Request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

_SCHREIBEND = {"POST", "PUT", "PATCH", "DELETE"}

# Routen, die der Probelauf NICHT aufruft -- jede mit Grund. Alles andere wird geprobt.
_NICHT_PROBEN = {
    "/api/danger/launch-uninstaller": "startet den Deinstaller",
    "/api/browse-directory": "oeffnet einen Ordnerdialog",
    "/api/speicher/ordner-oeffnen": "oeffnet den Explorer",
    "/api/components/{name}/install": "laedt und startet einen Installer",
    "/api/auto-update/pruefen": "fragt GitHub",
    "/api/auto-update/installieren": "tauscht die Programmfassung",
    "/api/auto-update/zurueck": "tauscht die Programmfassung",
    "/api/jobsuche/start": "startet einen Suchlauf (Hintergrund-Thread, Netz)",
    "/api/sources/{source_key}/login": "startet einen Browser",
    "/api/auto-actions/run": "startet die Automatik (Hintergrund-Thread, lokale KI)",
    "/api/automatik/run-now": "startet die Automatik (Hintergrund-Thread, lokale KI)",
    "/api/learning/analyze": "weckt die lokale KI",
    "/api/hilfe/ki": "weckt die lokale KI",
    "/api/dokumente-analysieren": "weckt die lokale KI",
    "/api/jobs/refresh-freelancermap-descriptions": "laedt Anzeigen aus dem Netz",
    "/api/jobs/{job_hash}/refetch-description": "laedt eine Anzeige aus dem Netz",
    "/api/api-weg/pruefen": "fragt den Anbieter der KI",
    "/api/quellen/adzuna": "prueft den Schluessel beim Anbieter (Netz)",
}
# Die ganze Familie der lokalen KI (Start, Stopp, Modell laden) bleibt aus: auf dem Entwicklungsrechner laeuft ein
# echtes Ollama.
_NICHT_PROBEN_PRAEFIX = ("/api/llm/",)

# Was am Ende laufen muss, weil es den Bestand leert (der Probelauf bleibt sonst bis dahin aussagekraeftig).
_ZULETZT = ("/api/reset", "/api/danger/leeren", "/api/privacy-delete-all", "/api/sicherungen/wiederherstellen",
            "/api/profiles/{profile_id}", "/api/wiederherstellen")

_SCHLUESSEL_MUSTER = re.compile(r"""(?:\.get\(|\[)\s*["']([A-Za-z_][A-Za-z0-9_]{0,40})["']""")


def _schluessel_der_route(endpoint) -> list[str]:
    """Die Feldnamen, die eine Route aus ihrem Inhalt liest (aus dem Quelltext; fuer Eingaben mit falschem Typ)."""
    try:
        quelle = inspect.getsource(inspect.unwrap(endpoint))
    except (OSError, TypeError):
        return []
    gesehen = []
    for name in _SCHLUESSEL_MUSTER.findall(quelle):
        if name not in gesehen:
            gesehen.append(name)
    return gesehen[:40]


def _eingaben(endpoint):
    """Kaputte Eingaben: kein Inhalt, kein JSON, falsche Grundform, leeres Objekt, jedes Feld mit falschem Typ."""
    felder = _schluessel_der_route(endpoint)
    roh = [None, b"{kein json", b"[]", b'"text"', b"42", b"null", b"{}"]
    for wert in ({"x": 1}, [1, 2], "x", -1, None, True, 10 ** 30):
        if felder:
            roh.append(json.dumps({f: wert for f in felder}).encode())
    return roh


def _pfad(path: str, ids: dict) -> str:
    def ersetze(m):
        name = m.group(1).split(":")[0]
        return str(ids.get(name, "999999"))
    return re.sub(r"\{([^}]+)\}", ersetze, path)


def _sperre_einmal_frei(db_path) -> bool:
    con = sqlite3.connect(str(db_path), timeout=0)
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute("ROLLBACK")
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        con.close()


def _schreib_sperre_frei(db_path, db=None) -> bool:
    """Haelt irgendeine Verbindung (gleich welcher Thread) noch eine offene Schreib-Transaktion?

    Eine liegen gebliebene Transaktion bleibt liegen; ein kurzer Moment unter Last
    (Checkpoint, Hintergrundschreiber) nicht. Deshalb: eigene Verbindungen direkt
    fragen und die Sperre bis zu 2 s lang mehrmals probieren (xdist-Lauf
    09.12.2026: ein einzelnes 'busy' bei timeout=0 ohne offene Transaktion).
    """
    if db is not None:
        with db._conns_lock:
            if any(c.in_transaction for c in db._conns):
                return False
    for _ in range(20):
        if _sperre_einmal_frei(db_path):
            return True
        time.sleep(0.1)
    return False


@pytest.fixture
def umgebung(tmp_path, monkeypatch):
    """Isolierte Datenbank (QA-Isolation, HART) mit Profil, Bewerbung, Stelle und einigen Eintraegen."""
    monkeypatch.setenv("BA_DATA_DIR", str(tmp_path))
    from bewerbungs_assistent import database as _database
    importlib.reload(_database)
    db = _database.Database()
    db.initialize()
    assert str(tmp_path) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    db.save_profile({"name": "Muster Person", "email": "test@example.com"})
    ids = {}
    ids["app_id"] = ids["application_id"] = db.add_application(
        {"title": "Sachbearbeitung", "company": "Musterfirma GmbH", "status": "beworben"})
    db.save_jobs([{"hash": "abc123", "title": "Sachbearbeitung", "company": "Musterfirma GmbH",
                   "url": "https://example.com/stelle/abc123", "source": "manuell"}])
    ids["job_hash"] = "abc123"
    from bewerbungs_assistent import dashboard as _dashboard
    _dashboard._db = db
    try:
        yield _dashboard, db, ids
    finally:
        _dashboard._db = None
        db.close()


def _schreibende_routen(app):
    from fastapi.routing import APIRoute
    routen = []
    for r in app.routes:
        if not isinstance(r, APIRoute):
            continue
        for m in sorted(r.methods & _SCHREIBEND):
            routen.append((m, r.path, r.endpoint))
    return routen


def _hintergrund_sicherung_abwarten(grenze_s: float = 60.0) -> None:
    """POST /api/sicherungen startet eine Sicherung im Hintergrund-Thread. Deren Transaktion ist
    gewollt und kein Ueberbleibsel der Route; auf langsamen Runnern dauerte sie laenger als die
    2 s der Sperrprobe (CI 10.12.2026: zwei falsche Befunde an /api/sicherungen). Erst nach ihrem
    Ende pruefen; das verhindert auch ein db.close() bei laufendem Thread (Exit 139)."""
    from bewerbungs_assistent.services import sicherung as _sicherung
    ende = time.monotonic() + grenze_s
    while time.monotonic() < ende:
        if _sicherung._LAUF.acquire(blocking=False):
            _sicherung._LAUF.release()
            return
        time.sleep(0.05)
    raise AssertionError("Hintergrund-Sicherung nach 60 s nicht fertig")


def probelauf(dashboard, db, ids):
    """Ruft jede schreibende Route mit kaputten Eingaben auf. Ergebnis: (Aufrufe, Liste der Befunde)."""
    from fastapi.testclient import TestClient
    routen = [x for x in _schreibende_routen(dashboard.app)
              if x[1] not in _NICHT_PROBEN and not x[1].startswith(_NICHT_PROBEN_PRAEFIX)]
    routen.sort(key=lambda x: x[1] in _ZULETZT)
    befunde, aufrufe = [], 0
    with TestClient(dashboard.app, raise_server_exceptions=False) as client:
        for methode, path, endpoint in routen:
            url = _pfad(path, ids)
            for roh in _eingaben(endpoint):
                aufrufe += 1
                kopf = {"content-type": "application/json"} if roh is not None else {}
                antwort = client.request(methode, url, content=roh, headers=kopf)
                _hintergrund_sicherung_abwarten()
                if antwort.status_code >= 500:
                    befunde.append(f"{methode} {path} {roh!r:.60} -> {antwort.status_code}")
                elif not _schreib_sperre_frei(db.db_path, db):
                    befunde.append(f"{methode} {path} {roh!r:.60} -> offene Transaktion")
                    # aufraeumen, damit der naechste Befund nicht von diesem stammt (der Client ruft nacheinander;
                    # keine andere Arbeit laeuft gerade)
                    with db._conns_lock:
                        for con in db._conns:
                            if con.in_transaction:
                                con.rollback()
    return aufrufe, befunde



# ------------------------------------------------------------ die Huelle sitzt an jeder Route

def test_jede_route_laeuft_durch_die_huelle(umgebung):
    """Ein Schutz zaehlt erst, wenn er aufgerufen wird (8c): keine Route geht an der Huelle vorbei."""
    dashboard, _db, _ids = umgebung
    from bewerbungs_assistent.services import rest_huelle
    assert rest_huelle.alle_routen_umhuellt(dashboard.app) == []
    assert len(_schreibende_routen(dashboard.app)) > 150, "Routen zur Laufzeit gelesen, nicht eine Handvoll"


def test_probelauf_keine_5xx_und_keine_offene_transaktion(umgebung):
    """Vorher (09.12.2026): 2345 Aufrufe, 705 Serverfehler und 3 offene Transaktionen ueber rund 100 Routen."""
    aufrufe, befunde = probelauf(*umgebung)
    assert aufrufe > 1500
    assert befunde == [], f"{len(befunde)} von {aufrufe} Aufrufen:\n" + "\n".join(befunde[:40])


# ------------------------------------------------------------ Rueckrollen, auch fuer spaeter hinzugefuegte Routen

def _zeile(db, key):
    con = sqlite3.connect(str(db.db_path))
    try:
        return con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    finally:
        con.close()


@pytest.fixture
def probe_routen(umgebung):
    """Routen, die ein anderes Paket spaeter hinzufuegen koennte: sie schreiben und scheitern dann."""
    dashboard, db, ids = umgebung
    app = dashboard.app
    vorher = list(app.router.routes)

    @app.post("/api/_probe_1346/sync-fehler")
    def _sync_fehler():
        dashboard._db.connect().execute("INSERT INTO settings(key, value) VALUES ('probe_sync', 'halb')")
        raise RuntimeError("mitten in der Arbeit")

    @app.post("/api/_probe_1346/async-fehler")
    async def _async_fehler(request: Request):
        dashboard._db.connect().execute("INSERT INTO settings(key, value) VALUES ('probe_async', 'halb')")
        daten = await request.json()
        return {"laenge": len(daten["text"].strip())}

    @app.post("/api/_probe_1346/sync-vergessen")
    def _sync_vergessen():
        dashboard._db.connect().execute("INSERT INTO settings(key, value) VALUES ('probe_offen', 'halb')")
        return {"status": "ok"}

    @app.post("/api/_probe_1346/sauber")
    def _sauber():
        con = dashboard._db.connect()
        con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('probe_sauber', 'ganz')")
        con.commit()
        return {"status": "ok"}

    try:
        yield dashboard, db
    finally:
        app.router.routes[:] = vorher


def test_fehler_mitten_in_der_arbeit_rollt_zurueck(probe_routen):
    dashboard, db = probe_routen
    from fastapi.testclient import TestClient
    with TestClient(dashboard.app, raise_server_exceptions=False) as client:
        r = client.post("/api/_probe_1346/sync-fehler")
        assert r.status_code == 500
        assert r.json()["nachricht"] and "RuntimeError" not in r.text
        assert _schreib_sperre_frei(db.db_path)
        # der naechste erfolgreiche Aufruf schreibt die halbe Aenderung NICHT mit fest
        for _ in range(8):
            assert client.post("/api/_probe_1346/sauber").status_code == 200
    assert _zeile(db, "probe_sync") is None
    assert _zeile(db, "probe_sauber") == ("ganz",)


def test_kaputte_eingabe_an_neuer_route_ist_400_und_rollt_zurueck(probe_routen):
    dashboard, db = probe_routen
    from fastapi.testclient import TestClient
    with TestClient(dashboard.app, raise_server_exceptions=False) as client:
        for roh in (b'{"text": 5}', b"[]", b"{}", b"{kein json"):
            r = client.post("/api/_probe_1346/async-fehler", content=roh,
                            headers={"content-type": "application/json"})
            assert r.status_code == 400, (roh, r.status_code, r.text)
            assert r.json()["nachricht"] and r.json()["fehlerart"] == "eingabe"
            assert _schreib_sperre_frei(db.db_path)
        assert client.post("/api/_probe_1346/sauber").status_code == 200
    assert _zeile(db, "probe_async") is None


def test_vergessene_transaktion_wird_am_ende_der_route_verworfen(probe_routen):
    dashboard, db = probe_routen
    from fastapi.testclient import TestClient
    with TestClient(dashboard.app, raise_server_exceptions=False) as client:
        assert client.post("/api/_probe_1346/sync-vergessen").status_code == 200
        assert _schreib_sperre_frei(db.db_path)
        for _ in range(8):
            client.post("/api/_probe_1346/sauber")
    assert _zeile(db, "probe_offen") is None


def test_fehler_ohne_inhalt_bleibt_500_mit_satz(umgebung):
    """Ein Fehler, der nicht aus der Eingabe kommt, wird nicht als Eingabefehler ausgegeben."""
    from bewerbungs_assistent.services import rest_huelle
    r = rest_huelle.antwort_fuer_fehler(TypeError("x"), "POST", hat_inhalt=False)
    assert r.status_code == 500
    r = rest_huelle.antwort_fuer_fehler(TypeError("x"), "GET", hat_inhalt=True)
    assert r.status_code == 500
    r = rest_huelle.antwort_fuer_fehler(ValueError("Bitte einen Betrag angeben."), "POST", hat_inhalt=True)
    assert r.status_code == 400 and json.loads(r.body)["nachricht"] == "Bitte einen Betrag angeben."
    r = rest_huelle.antwort_fuer_fehler(ValueError("invalid literal for int() with base 10: 'x'"), "POST", True)
    assert json.loads(r.body)["nachricht"] == rest_huelle.SATZ_EINGABE


# ------------------------------------------------------------ unbekannte Bewerbung

@pytest.mark.parametrize("pfad,inhalt", [
    ("/api/applications/{id}/costs", {"kind": "fahrt", "amount": 12.5}),
    ("/api/applications/{id}/jobs", {"job_hash": "abc123"}),
    ("/api/applications/{id}/notes", {"text": "Notiz"}),
    ("/api/applications/{id}/tasks", {"titel": "Nachfassen"}),
])
def test_schreiben_zu_unbekannter_bewerbung_ist_404(umgebung, pfad, inhalt):
    dashboard, db, ids = umgebung
    from fastapi.testclient import TestClient
    with TestClient(dashboard.app, raise_server_exceptions=False) as client:
        r = client.post(pfad.format(id="gibt-es-nicht"), json=inhalt)
        assert r.status_code == 404, r.text
        assert db.list_application_costs() == []
        con = db.connect()
        assert con.execute("SELECT COUNT(*) FROM application_jobs WHERE application_id='gibt-es-nicht'").fetchone()[0] == 0
        # mit einer echten Bewerbung geht derselbe Aufruf durch
        r = client.post(pfad.format(id=ids["app_id"]), json=inhalt)
        assert r.status_code < 400, r.text
