"""1.9.0-beta.3: die Reste aus #1346 und #1288.

#1346 (Rest): `POST /api/applications/{id}/snapshot` las die fremde Seite ohne Groessengrenze in den Speicher. Jetzt gilt
dieselbe Bauform wie bei den anderen Abrufen von aussen (`services/auto_update/quelle.py`, `services/api_backend.py`):
angekuendigte Laenge pruefen, hoechstens Grenze + 1 Byte lesen, bei Ueberschreitung eine verstaendliche Antwort (413),
kein Serverfehler, nichts gespeichert.

#1288 (Rest): jeder Weg, der eine Stelle aussortiert, nennt seine Herkunft ausdruecklich ("ich", "claude", "automatik" -
die drei Werte, die `dismiss_job` kennt). Vorher fielen `recruiter_anfrage_ablehnen` und
`bewerbung_zu_anfrage_konvertieren` (Werkzeuge fuer Claude) still auf "ich", und `stellen_qualitaet_pruefen` sortierte
veraltete Adressen als "ich" aus, waehrend die beiden anderen veraltet_url-Wege "automatik" schrieben.

Keine Netzverbindung: der Abruf laeuft gegen einen Testserver auf 127.0.0.1 oder einen nachgebauten `urlopen`.
"""
from __future__ import annotations

import ast
import asyncio
import http.server
import logging
import os
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "bewerbungs_assistent"
sys.path.insert(0, str(ROOT / "src"))


# ══ Umgebung ═══════════════════════════════════════════════════════

@pytest.fixture
def umgebung(monkeypatch, tmp_path):
    monkeypatch.setenv("BA_DATA_DIR", str(tmp_path))
    from bewerbungs_assistent.database import Database, get_data_dir
    assert str(tmp_path) in str(get_data_dir()), "Datenordner nicht isoliert"
    from fastapi.testclient import TestClient
    import bewerbungs_assistent.dashboard as dash

    db = Database(db_path=tmp_path / "pbp.db")
    db.initialize()
    assert str(tmp_path) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    db.save_profile({"name": "Beispiel Person"})
    monkeypatch.setattr(dash, "_db", db)
    yield TestClient(dash.app), dash, db
    db.close()


def _bewerbung(db):
    return db.add_application({"company": "Beispiel Werkzeugbau GmbH", "title": "Konstrukteur",
                               "status": "beworben"})


def _snapshot(db, aid):
    return db.get_application(aid).get("description_snapshot") or ""


# ══ #1346: Groessengrenze beim Sichern der Beschreibung ═════════════

class _Server:
    """Ein Testserver auf 127.0.0.1, der eine Seite der gewuenschten Groesse ausliefert."""

    def __init__(self, groesse: int, laenge_ankuendigen: bool, laenge_luegen: int | None = None):
        koerper = (b"<html><body><article>" + b"Aufgaben und Anforderungen. " * (groesse // 28 + 1))[:groesse]
        koerper += b"</article></body></html>"

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                if laenge_luegen is not None:
                    self.send_header("Content-Length", str(laenge_luegen))
                elif laenge_ankuendigen:
                    self.send_header("Content-Length", str(len(koerper)))
                self.end_headers()
                try:
                    self.wfile.write(koerper)
                except (ConnectionError, OSError):
                    pass  # der Abruf hat an der Grenze aufgehoert

            def log_message(self, *a):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/stelle"
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="test-1346-server", daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


@pytest.fixture
def ohne_proxy(monkeypatch):
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")


def test_1346_die_grenze_ist_fuenf_megabyte():
    import bewerbungs_assistent.dashboard as dash
    assert dash.SNAPSHOT_MAX_BYTES == 5 * 1024 * 1024


def test_1346_zu_grosse_seite_ohne_laengenangabe_wird_abgewiesen(umgebung, ohne_proxy):
    """Die echte Grenze, eine echte Verbindung: 6 MB ohne Content-Length."""
    tc, dash, db = umgebung
    aid = _bewerbung(db)
    with _Server(6 * 1024 * 1024, laenge_ankuendigen=False) as srv:
        r = tc.post(f"/api/applications/{aid}/snapshot", json={"url": srv.url})
    assert r.status_code == 413, (r.status_code, r.text[:200])
    erg = r.json()
    assert erg["grund"] == "zu_gross"
    assert "5 MB" in erg["error"] and "von Hand" in erg["error"]
    assert _snapshot(db, aid) == ""


def test_1346_angekuendigte_ueberlaenge_wird_vor_dem_lesen_abgewiesen(umgebung, ohne_proxy, monkeypatch):
    tc, dash, db = umgebung
    monkeypatch.setattr(dash, "SNAPSHOT_MAX_BYTES", 4096)
    aid = _bewerbung(db)
    with _Server(10_000, laenge_ankuendigen=True) as srv:
        r = tc.post(f"/api/applications/{aid}/snapshot", json={"url": srv.url})
    assert r.status_code == 413, r.text[:200]
    assert _snapshot(db, aid) == ""


def test_1346_seite_unter_der_grenze_wird_gesichert(umgebung, ohne_proxy, monkeypatch):
    """Die Gegenrichtung: ein Schutz, der den Normalfall bricht, ist keiner."""
    tc, dash, db = umgebung
    monkeypatch.setattr(dash, "SNAPSHOT_MAX_BYTES", 64 * 1024)
    aid = _bewerbung(db)
    for ankuendigen in (True, False):
        with _Server(3000, laenge_ankuendigen=ankuendigen) as srv:
            r = tc.post(f"/api/applications/{aid}/snapshot", json={"url": srv.url})
        assert r.status_code == 200, r.text[:200]
        assert "Aufgaben und Anforderungen" in _snapshot(db, aid)


def test_1346_seite_genau_auf_der_grenze_ist_erlaubt(umgebung, monkeypatch):
    tc, dash, db = umgebung
    monkeypatch.setattr(dash, "SNAPSHOT_MAX_BYTES", 2000)
    aid = _bewerbung(db)
    seite = (b"<html><body><article>" + b"Aufgaben und Anforderungen. " * 100)[:1976] + b"</article></body></html>"
    seite = seite[:2000]
    assert len(seite) == 2000

    class _Antwort:
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n=-1):
            return seite if n is None or n < 0 else seite[:n]

    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=0: _Antwort())
    r = tc.post(f"/api/applications/{aid}/snapshot", json={"url": "https://example.com/job"})
    assert r.status_code == 200, r.text[:200]


def test_1346_gegenprobe_es_wird_nie_unbegrenzt_gelesen(umgebung, monkeypatch):
    """Eine Antwort, die bei read() ohne Grenze 50 MB liefern wuerde: gelesen wird hoechstens Grenze + 1 Byte."""
    tc, dash, db = umgebung
    aid = _bewerbung(db)
    gelesen = []

    class _Riesig:
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n=-1):
            gelesen.append(n)
            menge = 50 * 1024 * 1024 if n is None or n < 0 else n
            return b"x" * menge

    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=0: _Riesig())
    r = tc.post(f"/api/applications/{aid}/snapshot", json={"url": "https://example.com/riesig"})
    assert r.status_code == 413
    assert gelesen == [dash.SNAPSHOT_MAX_BYTES + 1], gelesen
    assert _snapshot(db, aid) == ""


def test_1346_angekuendigte_ueberlaenge_liest_gar_nichts(umgebung, monkeypatch):
    """Gegenprobe zur Laengenangabe: kuendigt die Seite mehr als die Grenze an, wird kein Byte gelesen."""
    tc, dash, db = umgebung
    aid = _bewerbung(db)
    gelesen = []

    class _Angekuendigt:
        headers = {"Content-Length": str(dash.SNAPSHOT_MAX_BYTES + 1)}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n=-1):
            gelesen.append(n)
            return b"<html><body><article>" + b"Aufgaben und Anforderungen. " * 10 + b"</article></body></html>"

    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=0: _Angekuendigt())
    r = tc.post(f"/api/applications/{aid}/snapshot", json={"url": "https://example.com/gross"})
    assert r.status_code == 413
    assert gelesen == []


def test_1346_unlesbare_laengenangabe_faellt_auf_die_lesegrenze_zurueck(umgebung, monkeypatch):
    tc, dash, db = umgebung
    monkeypatch.setattr(dash, "SNAPSHOT_MAX_BYTES", 100)
    aid = _bewerbung(db)

    class _Antwort:
        headers = {"Content-Length": "viel"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n=-1):
            return b"y" * (n if n and n > 0 else 1000)

    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=0: _Antwort())
    r = tc.post(f"/api/applications/{aid}/snapshot", json={"url": "https://example.com/job"})
    assert r.status_code == 413


# ══ #1288: jeder Weg nennt seine Herkunft ══════════════════════════

_HERKUNFT_BEKANNT = {"ich", "claude", "automatik"}


def _aussortier_aufrufe(quelle: str):
    """(zeile, funktion, name, herkunft_ausdruck|None) fuer jeden Aufruf von `dismiss_job` und
    `services.aussortieren.aussortieren` (erkannt an drei Positionsargumenten: db, hash, gruende; die gleichnamige
    `auto_aussortierung.aussortieren(db, max_stellen=...)` ist eine andere Funktion)."""
    baum = ast.parse(quelle)
    funde = []

    def geh(knoten, fn):
        for k in ast.iter_child_nodes(knoten):
            innen = k.name if isinstance(k, (ast.FunctionDef, ast.AsyncFunctionDef)) else fn
            if isinstance(k, ast.Call):
                f = k.func
                name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
                gemeint = (name == "dismiss_job") or (name == "aussortieren" and len(k.args) >= 3)
                if gemeint:
                    ausdruck = None
                    for kw in k.keywords:
                        if kw.arg == "herkunft":
                            ausdruck = kw.value
                    # positional: dismiss_job(hash, grund, herkunft) / aussortieren(db, h, g, ch, saa, herkunft)
                    stelle = 2 if name == "dismiss_job" else 5
                    if ausdruck is None and len(k.args) > stelle:
                        ausdruck = k.args[stelle]
                    funde.append((k.lineno, fn, name, ausdruck))
            geh(k, innen)

    geh(baum, "<modul>")
    return funde


def _alle_aufrufe():
    erg = []
    for p in sorted(SRC.rglob("*.py")):
        quelle = p.read_text(encoding="utf-8-sig")
        if "dismiss_job" not in quelle and "aussortieren" not in quelle:
            continue
        rel = p.relative_to(SRC).as_posix()
        erg += [(rel, *f) for f in _aussortier_aufrufe(quelle)]
    return erg


def _ohne_herkunft(aufrufe):
    return [f"{rel}:{zeile} ({fn})" for rel, zeile, fn, _name, ausdruck in aufrufe if ausdruck is None]


def test_1288_waechter_kein_aufrufer_ohne_herkunft():
    aufrufe = _alle_aufrufe()
    # Der Waechter muss etwas sehen, sonst prueft er nichts (8c).
    assert len(aufrufe) >= 15, aufrufe
    assert not _ohne_herkunft(aufrufe), _ohne_herkunft(aufrufe)


def test_1288_waechter_gegenprobe_erkennt_fehlende_herkunft():
    quelle = (
        "def weg(db, h):\n"
        "    db.dismiss_job(h, 'veraltet_url')\n"
        "    db.dismiss_job(h, reason='x', notiz='y')\n"
        "    _aus.aussortieren(db, h, ['zeitarbeit'])\n"
        "    db.dismiss_job(h, 'x', herkunft='ich')\n"
        "    db.dismiss_job(h, 'x', 'automatik')\n"
        "    aussortieren(db, h, ['x'], herkunft='claude')\n"
        "    auto_aussortierung.aussortieren(db, max_stellen=30)\n"
    )
    funde = [(z, fn, a) for z, fn, _n, a in _aussortier_aufrufe(quelle)]
    ohne = [z for z, _fn, a in funde if a is None]
    assert ohne == [2, 3, 4], funde
    # Die andere Funktion gleichen Namens zaehlt nicht mit.
    assert len(funde) == 6


def test_1288_feste_herkunft_ist_ein_bekannter_wert():
    """Ein Tippfehler ("Claude", "auto") wuerde in `dismiss_job` still zu "ich" - deshalb hier pruefen."""
    falsch = [(rel, zeile, ast.unparse(a)) for rel, zeile, _fn, _n, a in _alle_aufrufe()
              if isinstance(a, ast.Constant) and a.value not in _HERKUNFT_BEKANNT]
    assert not falsch, falsch


# Die Herkunft je Weg. Neue Wege fallen hier auf und muessen eingeordnet werden.
_ERWARTET = {
    ("dashboard.py", "api_dismiss_job"): "ich",
    ("dashboard.py", "_run_url_aging_check"): "automatik",
    ("services/auto_aussortierung.py", "aussortieren"): "automatik",
    ("services/bewerbung_lebenszyklus.py", "_stelle_aussortieren"): "automatik",
    ("services/blacklist_bestand.py", "anwenden"): "ich",
    # #1483: "Stimmt so" / "Alle bestaetigen" und stelle_einordnen(auf_ansage=True) an Claudes Aussortierung.
    ("services/grenzfaelle.py", "als_entscheidung_des_menschen"): "ich",
    ("services/browser_uebernahme.py", "einordnen_nach_anlage"): "claude",
    ("services/gespeicherte_filter.py", "_aussortieren"): "HERKUNFT",
    ("services/aussortieren.py", "aussortieren"): "herkunft",
    # #1472/#1473: Einzelweg (Werkzeug) und Knopf im Dashboard sortieren eine entfernte Anzeige hierueber aus.
    ("services/nachladen.py", "als_weg_aussortieren"): "automatik",
    ("services/nachladen.py", "tor_nachpruefen"): "automatik",  # #1481
    ("services/stellen_aufraeumen.py", "anwenden"): "herkunft",
    ("tools/bewerbungen.py", "recruiter_anfrage_ablehnen"): "claude",
    ("tools/bewerbungen.py", "_archivieren"): "claude",
    # #1483: Vorgabe "claude"; "ich" nur aus stelle_einordnen(auf_ansage=True) - geprueft in
    # test_v190_grenzfaelle_bereich_1483.py (Vorgabe UND Verhalten).
    ("tools/jobs.py", "_apply_dismiss_with_lifecycle"): "herkunft",
    ("tools/jobs.py", "stelle_wiedergaenger_pruefen"): "automatik",
    ("tools/jobs.py", "beschreibungen_nachladen_bestand"): "automatik",
    ("tools/jobs.py", "stellen_qualitaet_pruefen"): "automatik",
}


def test_1288_jeder_weg_hat_die_erwartete_herkunft():
    gefunden = {}
    for rel, _zeile, fn, _name, ausdruck in _alle_aufrufe():
        wert = ausdruck.value if isinstance(ausdruck, ast.Constant) else ast.unparse(ausdruck)
        gefunden.setdefault((rel, fn), set()).add(wert)
    unbekannt = sorted(set(gefunden) - set(_ERWARTET))
    assert not unbekannt, f"neuer Aussortier-Weg, bitte in _ERWARTET einordnen: {unbekannt}"
    falsch = {k: v for k, v in gefunden.items() if v != {_ERWARTET[k]}}
    assert not falsch, falsch
    fehlt = sorted(set(_ERWARTET) - set(gefunden))
    assert not fehlt, f"Weg verschwunden (Tabelle nachziehen): {fehlt}"


def test_1288_gespeicherte_filter_und_aufraeumen_reichen_bekannte_werte_weiter():
    from bewerbungs_assistent.services import gespeicherte_filter, stellen_aufraeumen
    import inspect
    assert gespeicherte_filter.HERKUNFT == "automatik"
    vorgabe = inspect.signature(stellen_aufraeumen.lauf).parameters["herkunft"].default
    assert vorgabe in _HERKUNFT_BEKANNT


# ── Verhalten: je Weg landet die Herkunft in der Datenbank ─────────

def _werkzeuge(db):
    from fastmcp import FastMCP
    from bewerbungs_assistent.tools import bewerbungen, jobs, mit_katalog
    mcp = FastMCP("PBP #1288")
    katalog = mit_katalog(mcp, db)
    jobs.register(katalog, db, logging.getLogger("test.1288"))
    bewerbungen.register(katalog, db, logging.getLogger("test.1288"))
    return mcp


def _call(mcp, name, args):
    async def _run():
        tool = await mcp.get_tool(name)
        res = await tool.run(args)
        return getattr(res, "structured_content", res)
    erg = asyncio.run(_run())
    return erg["result"] if isinstance(erg, dict) and set(erg) == {"result"} else erg


def _stelle(db, h):
    db.save_jobs([{"hash": h, "title": "Sachbearbeitung Einkauf", "company": "Beispiel Handel GmbH",
                   "url": f"https://example.com/1288/{h}", "source": "manuell",
                   "description": "Wir suchen Unterstützung im Einkauf. " * 5, "location": "Hamburg"}])
    return h


def _wer(db, h):
    job = db.get_job(h)
    assert job is not None and not job.get("is_active"), job
    return job.get("dismissed_by")


def test_1288_dashboard_sortiert_als_ich_aus(umgebung):
    tc, dash, db = umgebung
    h = _stelle(db, "h1288dash")
    r = tc.post("/api/jobs/dismiss", json={"hash": h, "reasons": ["zeitarbeit"]})
    assert r.status_code == 200, r.text
    assert _wer(db, h) == "ich"


def test_1288_stelle_einordnen_sortiert_als_claude_aus(umgebung):
    _tc, _dash, db = umgebung
    h = _stelle(db, "h1288einordnen")
    erg = _call(_werkzeuge(db), "stelle_einordnen",
                {"job_hash": h, "bewertung": "passt_nicht", "gruende": ["zeitarbeit"]})
    assert erg, erg
    assert _wer(db, h) == "claude"


def test_1288_recruiter_anfrage_ablehnen_sortiert_als_claude_aus(umgebung):
    _tc, _dash, db = umgebung
    erg = _call(_werkzeuge(db), "recruiter_anfrage_ablehnen",
                {"firma": "Beispiel Personal GmbH", "titel": "Konstrukteur", "grund": "zu_weit_entfernt"})
    assert erg["status"] == "abgelehnt", erg
    assert _wer(db, erg["stelle_hash"]) == "claude"


def test_1288_bewerbung_zu_anfrage_konvertieren_sortiert_als_claude_aus(umgebung):
    _tc, _dash, db = umgebung
    aid = db.add_application({"title": "Planung", "company": "Musterbetrieb GmbH", "status": "abgelehnt",
                              "notes": "kurz"})
    erg = _call(_werkzeuge(db), "bewerbung_zu_anfrage_konvertieren",
                {"bewerbung_id": aid, "bestaetigung": True})
    assert erg["status"] == "konvertiert", erg
    assert _wer(db, erg["stelle_hash"]) == "claude"


def test_1288_stellen_qualitaet_pruefen_sortiert_als_automatik_aus(umgebung, monkeypatch):
    """Veraltete Adresse: derselbe Wert wie die beiden anderen veraltet_url-Wege."""
    _tc, _dash, db = umgebung
    h = _stelle(db, "h1288qualitaet")
    gesehen = []
    echt = type(db).dismiss_job

    def _merken(self, job_hash, reason, herkunft="ich", **kw):
        gesehen.append((reason, herkunft))
        return echt(self, job_hash, reason, herkunft=herkunft, **kw)

    monkeypatch.setattr(type(db), "dismiss_job", _merken)

    from bewerbungs_assistent.services import url_health

    class _Befund:
        status = url_health.HealthStatus.HTTP_404
        should_dismiss = True

        def to_dict(self):
            return {"status": "http_404"}

    # Kein Netz: die Pruefung der Adresse liefert sofort "404".
    monkeypatch.setattr(url_health, "check_job_url_health", lambda *a, **k: _Befund())
    erg = _call(_werkzeuge(db), "stellen_qualitaet_pruefen", {"auto_aussortieren": True})
    assert erg.get("aussortiert") == 1, erg
    assert gesehen == [("veraltet_url", "automatik")], gesehen
    assert _wer(db, h) == "automatik"
