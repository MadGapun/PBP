"""1.9.0-beta.2 — #1362 P4/P5.

P4: aussortiert, aber die gespeicherte Bewertung sagt EMPFOHLEN/BEDINGT ->
    Widerspruch in `fit_analyse` und im Dashboard (Liste, Detail).
P5: mit `sonstiges` ohne Begruendung aussortiert -> Liste zum Nachtragen
    (`aussortier_protokoll(nur_ohne_begruendung=True)`), Nachtragen ohne
    Herkunft und Zeitpunkt zu aendern (Werkzeug und Dashboard).
Alle Firmen sind erfunden.
"""
import importlib
import logging
import os

import pytest

TEXT = "Aufgaben: Disposition und Einkauf im Lager, Planung der Touren. " * 4


@pytest.fixture
def umgebung(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent import database
    importlib.reload(database)
    db = database.Database(db_path=tmp_path / "befund.db")
    db.initialize()
    assert str(tmp_path) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    db.switch_profile(db.create_profile("Befund"))
    db.save_jobs([{"hash": f"bef{i:04d}", "title": f"Disponent Lager {i} (m/w/d)",
                   "company": "Beispiel AG", "location": "Musterstadt", "score": 3,
                   "url": f"https://jobs.example.org/bef/{i}", "description": TEXT}
                  for i in range(4)])
    import bewerbungs_assistent.dashboard as dash
    from fastapi.testclient import TestClient
    vorher = dash._db
    dash._db = db
    try:
        yield db, TestClient(dash.app)
    finally:
        dash._db = vorher
        db.close()
        os.environ.pop("BA_DATA_DIR", None)


def _werkzeuge(db):
    from bewerbungs_assistent.tools import jobs as job_tools
    gesammelt = {}

    class _S:
        def tool(self, *a, **kw):
            def deko(fn):
                gesammelt[kw.get("name") or fn.__name__] = fn
                return fn
            return deko

    job_tools.register(_S(), db, logging.getLogger("test"))
    return gesammelt


def _urteil(db, kurz, urteil):
    con = db.connect()
    con.execute("UPDATE jobs SET analyse_urteil=? WHERE hash=?", (urteil, db.resolve_job_hash(kurz)))
    con.commit()


# ── P4 ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("urteil,grund,erwartet", [
    ("BEDINGT", "falsche_branche", True),
    ("EMPFOHLEN", "sonstiges", True),
    ("NICHT_EMPFOHLEN", "falsche_branche", False),
    (None, "falsche_branche", False),
    ("BEDINGT", "bewerbung_erstellt", False),   # Tatsache, kein Widerspruch
])
def test_widerspruch_dienst(umgebung, urteil, grund, erwartet):
    db, _ = umgebung
    from bewerbungs_assistent.services.aussortier_protokoll import widerspruch
    db.dismiss_job("bef0000", grund, notiz="ein Satz")
    if urteil:
        _urteil(db, "bef0000", urteil)
    w = widerspruch(db.get_job("bef0000"))
    assert bool(w) is erwartet, w
    if erwartet:
        assert "Widerspruch" in w["text"] and w["urteil"] == urteil


def test_aktive_stelle_ist_kein_widerspruch(umgebung):
    db, _ = umgebung
    from bewerbungs_assistent.services.aussortier_protokoll import widerspruch
    _urteil(db, "bef0001", "BEDINGT")
    assert widerspruch(db.get_job("bef0001")) is None


def test_fit_analyse_zeigt_widerspruch(umgebung):
    db, _ = umgebung
    db.dismiss_job("bef0000", "falsche_branche")
    _urteil(db, "bef0000", "BEDINGT")
    erg = _werkzeuge(db)["fit_analyse"](job_hash="bef0000")
    assert erg["widerspruch_aussortiert"]["urteil"] == "BEDINGT", erg.keys()
    assert "stelle_reaktivieren" in erg["widerspruch_aussortiert"]["naechster_schritt"]
    # Gegenprobe: ohne Bewertung kein Feld
    erg2 = _werkzeuge(db)["fit_analyse"](job_hash="bef0001")
    assert "widerspruch_aussortiert" not in erg2


def test_dashboard_zeigt_widerspruch_in_liste_und_detail(umgebung):
    db, client = umgebung
    db.dismiss_job("bef0000", "falsche_branche")
    _urteil(db, "bef0000", "EMPFOHLEN")
    detail = client.get("/api/jobs/bef0000").json()
    assert detail["widerspruch_aussortiert"]["urteil"] == "EMPFOHLEN"
    liste = client.get("/api/jobs", params={"active": "false"}).json()
    zeilen = liste["jobs"] if isinstance(liste, dict) else liste
    treffer = [j for j in zeilen if str(j.get("hash", "")).endswith("bef0000")]
    assert treffer and treffer[0].get("widerspruch_aussortiert"), zeilen[:1]


# ── P5 ─────────────────────────────────────────────────────────────

def test_ohne_begruendung_erkennt_sonstiges_ohne_notiz(umgebung):
    db, _ = umgebung
    from bewerbungs_assistent.services.aussortier_protokoll import ohne_begruendung
    db.dismiss_job("bef0000", "sonstiges")
    db.dismiss_job("bef0001", "sonstiges", notiz="Konzern zu gross")
    db.dismiss_job("bef0002", "falsche_branche")
    db.dismiss_job("bef0003", '["sonstiges", "zu_junior"]')
    assert ohne_begruendung(db.get_job("bef0000")) is True
    assert ohne_begruendung(db.get_job("bef0001")) is False
    assert ohne_begruendung(db.get_job("bef0002")) is False
    assert ohne_begruendung(db.get_job("bef0003")) is True


def test_protokoll_liste_zum_nachtragen(umgebung):
    db, _ = umgebung
    db.dismiss_job("bef0000", "sonstiges")
    db.dismiss_job("bef0001", "falsche_branche")
    w = _werkzeuge(db)
    alle = w["aussortier_protokoll"](zeitfenster="alle")
    assert alle["sonstiges_ohne_begruendung"] == 1
    assert "nur_ohne_begruendung" in alle["hinweis_begruendung"]
    nur = w["aussortier_protokoll"](zeitfenster="alle", nur_ohne_begruendung=True)
    assert [e["hash"] for e in nur["eintraege"]] == ["bef0000"]
    assert nur["eintraege"][0]["ohne_begruendung"] is True


def test_nachtragen_ueber_stelle_einordnen_behaelt_herkunft(umgebung):
    db, _ = umgebung
    db.dismiss_job("bef0000", "sonstiges", herkunft="ich")
    vorher = db.get_job("bef0000")
    counts_vorher = dict(db.get_setting("dismiss_counts", {}) or {})
    w = _werkzeuge(db)
    erg = w["stelle_einordnen"](job_hash="bef0000", bewertung="passt_nicht",
                                gruende=["sonstiges"], begruendung="Nur Schichtdienst")
    assert erg["status"] == "begruendung_nachgetragen", erg
    nachher = db.get_job("bef0000")
    assert nachher["dismiss_note"] == "Nur Schichtdienst"
    assert nachher["dismissed_by"] == vorher["dismissed_by"] == "ich"
    assert nachher["dismissed_at"] == vorher["dismissed_at"]
    assert dict(db.get_setting("dismiss_counts", {}) or {}) == counts_vorher
    # Ein anderer Grund ordnet neu ein (der normale Weg).
    erg2 = w["stelle_einordnen"](job_hash="bef0000", bewertung="passt_nicht",
                                 gruende=["falsche_branche"], begruendung="doch Branche")
    assert erg2["status"] == "aussortiert"


def test_nachtragen_im_dashboard(umgebung):
    db, client = umgebung
    db.dismiss_job("bef0000", "sonstiges")
    assert client.get("/api/jobs/bef0000").json().get("ohne_begruendung") is True
    r = client.post("/api/jobs/bef0000/begruendung", json={"begruendung": "Zu weit im Ausland"})
    assert r.status_code == 200, r.text
    assert "ohne_begruendung" not in client.get("/api/jobs/bef0000").json()
    assert client.post("/api/jobs/bef0001/begruendung", json={"begruendung": "x"}).status_code == 400
    assert client.post("/api/jobs/bef0000/begruendung", json={"begruendung": " "}).status_code == 400
