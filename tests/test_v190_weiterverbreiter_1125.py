"""#1125: die Weiterverbreiter-Liste ist im Dashboard pflegbar (PBP ohne Claude).

Entschieden 29.09.2026: eingebaute Eintraege lassen sich abschalten (nicht loeschen), eigene brauchen einen
Grund, eine Aenderung wirkt auf neue Treffer, bestehende nur auf Knopfdruck; PBP schlaegt Seiten mit dem
Kopier-Muster im Titel vor, der Mensch entscheidet. Kein Abzeichen in der Stellenliste.
"""
import importlib
import os
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EINGEBAUT = "move collective jobs"


@pytest.fixture
def db(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    import bewerbungs_assistent.database as _db_mod
    importlib.reload(_db_mod)
    d = _db_mod.Database()
    d.initialize()
    assert str(tmp_path) in str(d.db_path), f"DB nicht isoliert: {d.db_path}"
    d.save_profile({"name": "Test"})
    yield d
    d.close()


def _zeilen(titel, portal, datum="23. Apr. Vollzeit", firma="Musterbetrieb GmbH", ort="Musterstadt"):
    return [(titel, "https://www.google.com/search?q=x"), (firma, ""), (ort, ""), (f"über {portal}", ""), (datum, "")]


# ── Pflege ────────────────────────────────────────────────────────

def test_1125_eingebaute_lassen_sich_abschalten_aber_nicht_loeschen(db):
    from bewerbungs_assistent.services import weiterverbreiter as wv
    assert EINGEBAUT in wv.aktive_namen(db)
    assert wv.entfernen(db, EINGEBAUT)["status"] == "fehler"
    assert wv.schalten(db, EINGEBAUT, False)["status"] == "abgeschaltet"
    assert EINGEBAUT not in wv.aktive_namen(db)
    eintrag = next(e for e in wv.liste(db) if e["name"] == EINGEBAUT)
    assert eintrag["eingebaut"] and not eintrag["aktiv"] and eintrag["grund"]
    wv.schalten(db, EINGEBAUT, True)
    assert EINGEBAUT in wv.aktive_namen(db)


def test_1125_eigener_eintrag_braucht_einen_grund(db):
    from bewerbungs_assistent.services import weiterverbreiter as wv
    assert wv.hinzufuegen(db, "Kopierportal Jobs", "")["status"] == "fehler"
    assert wv.hinzufuegen(db, "Kopierportal Jobs", "kopiert")["status"] == "fehler"
    assert wv.hinzufuegen(db, "", "Spiegelt fremde Anzeigen ohne eigenen Inhalt")["status"] == "fehler"
    assert wv.hinzufuegen(db, "Move Collective Jobs", "Spiegelt fremde Anzeigen ohne eigenen Inhalt")["status"] == "fehler"
    erg = wv.hinzufuegen(db, "über  Kopierportal Jobs", "Spiegelt fremde Anzeigen ohne eigenen Inhalt")
    assert erg == {"status": "angelegt", "name": "kopierportal jobs"}
    assert wv.hinzufuegen(db, "Kopierportal Jobs", "Spiegelt fremde Anzeigen ohne eigenen Inhalt")["status"] == "fehler"
    assert wv.ist_weiterverbreiter("Kopierportal Jobs", wv.aktive_namen(db))
    assert wv.entfernen(db, "Kopierportal Jobs")["status"] == "entfernt"
    assert not wv.ist_weiterverbreiter("Kopierportal Jobs", wv.aktive_namen(db))


def test_1125_ohne_datenbank_gilt_die_eingebaute_liste():
    from bewerbungs_assistent.services import weiterverbreiter as wv
    assert wv.ist_weiterverbreiter("Move Collective Jobs")
    assert not wv.ist_weiterverbreiter("Kopierportal Jobs")


# ── Neue Treffer lesen die gepflegte Liste ────────────────────────

def test_1125_neue_treffer_folgen_der_gepflegten_liste(db):
    from bewerbungs_assistent.services import google_alert as ga, weiterverbreiter as wv
    zeilen = _zeilen("Sachbearbeitung Einkauf. Job in Musterstadt Kopierportal Jobs", "Kopierportal Jobs")
    vorher = ga._bloecke(zeilen, date(2026, 12, 1), wv.aktive_namen(db))[0]
    assert not vorher["weiterverbreiter"] and vorher["veroeffentlicht_am"] and vorher["kopier_muster"]
    wv.hinzufuegen(db, "Kopierportal Jobs", "Spiegelt fremde Anzeigen ohne eigenen Inhalt")
    nachher = ga._bloecke(zeilen, date(2026, 12, 1), wv.aktive_namen(db))[0]
    assert nachher["weiterverbreiter"] and nachher["veroeffentlicht_am"] == "" and nachher["kartendatum"]
    # Gegenprobe: ein abgeschalteter eingebauter Eintrag zaehlt nicht mehr
    wv.schalten(db, EINGEBAUT, False)
    t = ga._bloecke(_zeilen("Lagerleitung", "Move Collective Jobs"), date(2026, 12, 1), wv.aktive_namen(db))[0]
    assert not t["weiterverbreiter"]


def test_1125_der_import_fragt_die_gepflegte_liste():
    quelle = (ROOT / "src" / "bewerbungs_assistent" / "services" / "newsletter_service.py").read_text(encoding="utf-8")
    assert "weiterverbreiter_namen=aktive_namen(db)" in quelle
    jobs = (ROOT / "src" / "bewerbungs_assistent" / "tools" / "jobs.py").read_text(encoding="utf-8")
    assert "sorted(aktive_namen(db))" in jobs and "sorted(WEITERVERBREITER)" not in jobs


def test_1125_kopier_muster_nur_mit_dem_anhaengsel():
    from bewerbungs_assistent.services import weiterverbreiter as wv
    assert wv.hat_kopier_muster("Sachbearbeitung. Job in Musterstadt Kopierportal Jobs", "Kopierportal Jobs")
    assert not wv.hat_kopier_muster("Sachbearbeitung (m/w/d) in Musterstadt", "Kopierportal Jobs")
    assert not wv.hat_kopier_muster("Sachbearbeitung. Job in Musterstadt Kopierportal Jobs", "")


# ── Hinweise, Vorschlag und Neu-Pruefen ───────────────────────────

def _merken(db, titel, portal, datum="23. Apr. Vollzeit"):
    from bewerbungs_assistent.services import google_alert as ga, stellen_hinweise as sh, weiterverbreiter as wv
    treffer = ga._bloecke(_zeilen(titel, portal, datum), date(2026, 12, 1), wv.aktive_namen(db))
    sh.merken(db, treffer)
    conn = db.connect()
    return conn.execute("SELECT * FROM stellen_hinweise WHERE portal=? ORDER BY erstellt_am DESC",
                        (portal,)).fetchone()


def test_1125_vorschlag_aus_dem_titel_muster_bis_der_mensch_entscheidet(db):
    from bewerbungs_assistent.services import weiterverbreiter as wv
    z = _merken(db, "Sachbearbeitung Einkauf. Job in Musterstadt Kopierportal Jobs", "Kopierportal Jobs")
    assert z["kopier_muster"] == 1 and z["kartendatum"]
    _merken(db, "Lagerleitung", "Ordentliches Portal")
    namen = [v["name"] for v in wv.vorschlaege(db)]
    assert namen == ["kopierportal jobs"], namen
    assert "kopierportal jobs" not in wv.aktive_namen(db), "nie automatisch auf die Liste"
    wv.hinzufuegen(db, "Kopierportal Jobs", "Titel mit dem Anhaengsel der Kopier-Seiten")
    assert wv.vorschlaege(db) == []
    # auch ein abgeschalteter Eintrag wird nicht wieder vorgeschlagen
    wv.schalten(db, "Kopierportal Jobs", False)
    assert wv.vorschlaege(db) == []


def test_1125_neu_pruefen_nur_auf_knopfdruck_und_in_beide_richtungen(db):
    from bewerbungs_assistent.services import weiterverbreiter as wv
    z = _merken(db, "Sachbearbeitung Einkauf", "Kopierportal Jobs")
    datum = z["veroeffentlicht_am"]
    assert datum and not z["weiterverbreiter"]
    wv.hinzufuegen(db, "Kopierportal Jobs", "Spiegelt fremde Anzeigen ohne eigenen Inhalt")
    conn = db.connect()
    zeile = lambda: conn.execute("SELECT * FROM stellen_hinweise WHERE id=?", (z["id"],)).fetchone()
    assert not zeile()["weiterverbreiter"], "die Aenderung wirkt nicht still auf den Bestand"
    erg = wv.neu_pruefen(db)
    assert erg["markiert"] == 1 and zeile()["weiterverbreiter"] == 1 and zeile()["veroeffentlicht_am"] == ""
    wv.schalten(db, "Kopierportal Jobs", False)
    erg = wv.neu_pruefen(db)
    assert erg["entmarkiert"] == 1 and erg["ohne_kartendatum"] == 0
    assert zeile()["weiterverbreiter"] == 0 and zeile()["veroeffentlicht_am"] == datum


def test_1125_alter_hinweis_ohne_kartendatum_bleibt_unbekannt(db):
    from bewerbungs_assistent.services import weiterverbreiter as wv
    z = _merken(db, "Lagerleitung", "Move Collective Jobs")
    assert z["weiterverbreiter"] == 1
    db.connect().execute("UPDATE stellen_hinweise SET kartendatum='' WHERE id=?", (z["id"],))
    wv.schalten(db, EINGEBAUT, False)
    erg = wv.neu_pruefen(db)
    assert erg["entmarkiert"] == 1 and erg["ohne_kartendatum"] == 1
    assert db.connect().execute("SELECT veroeffentlicht_am FROM stellen_hinweise WHERE id=?",
                                (z["id"],)).fetchone()[0] == ""


# ── Schema, Loeschbereich, REST ───────────────────────────────────

def test_1125_tabelle_und_loeschbereich(db):
    from bewerbungs_assistent.services import loeschbereiche
    tabellen = {z[0] for z in db.connect().execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "weiterverbreiter" in tabellen
    assert "weiterverbreiter" in loeschbereiche.BEREICHE["einstellungen"]


def test_1125_rest_weg_fuer_das_dashboard(db):
    import bewerbungs_assistent.dashboard as dash
    importlib.reload(dash)
    dash._db = db
    from fastapi.testclient import TestClient
    c = TestClient(dash.app)
    r = c.get("/api/weiterverbreiter")
    assert r.status_code == 200 and any(e["name"] == EINGEBAUT for e in r.json()["eintraege"])
    r = c.post("/api/weiterverbreiter", json={"aktion": "hinzufuegen", "name": "Kopierportal Jobs", "grund": "kurz"})
    assert r.status_code == 400 and "begründen" in r.json()["fehler"]
    r = c.post("/api/weiterverbreiter", json={"aktion": "hinzufuegen", "name": "Kopierportal Jobs",
                                              "grund": "Spiegelt fremde Anzeigen ohne eigenen Inhalt"})
    assert r.status_code == 200
    assert c.post("/api/weiterverbreiter", json={"aktion": "abschalten", "name": EINGEBAUT}).status_code == 200
    assert c.post("/api/weiterverbreiter", json={"aktion": "neu_pruefen"}).json()["status"] == "geprueft"
    assert c.post("/api/weiterverbreiter", json={"aktion": "quatsch"}).status_code == 400
    namen = {e["name"]: e["aktiv"] for e in c.get("/api/weiterverbreiter").json()["eintraege"]}
    assert namen == {EINGEBAUT: False, "lilylifestyle jobs": True, "kopierportal jobs": True}


def test_1125_dashboard_karte_bei_den_quellen():
    seite = (ROOT / "frontend" / "src" / "pages" / "SettingsPage.jsx").read_text(encoding="utf-8")
    assert "<WeiterverbreiterKarte />" in seite
    karte = (ROOT / "frontend" / "src" / "components" / "WeiterverbreiterKarte.jsx").read_text(encoding="utf-8")
    for teil in ('"/api/weiterverbreiter"', "neu_pruefen", "abschalten", "einschalten", "entfernen", "vorschlaege"):
        assert teil in karte, teil
