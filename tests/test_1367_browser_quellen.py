"""#1367: Browser-Quellen sind ein sichtbarer Teil von "Suchen" — in der
Fuehrung, in jobsuche_status und in der Plakette; "Heute ueberspringen"
gilt bis zum naechsten Suchlauf und ist rueckgaengig zu machen."""
import pytest

from _fuehrung_lage import Umgebung

BROWSER = "stepstone"   # eine Quelle mit Zugang nur ueber den Browser (browser_login)


@pytest.fixture
def u():
    umg = Umgebung()
    umg.profil_voll()
    umg.suchbegriffe()
    yield umg
    umg.schliessen()


def _suchlauf_fertig(u):
    jid = u.db.create_background_job("jobsuche", {})
    u.db.update_background_job(jid, "fertig", 100, "Suche abgeschlossen", {"neue_stellen": 0})
    return jid


def test_mit_browser_quellen_nennen_dashboard_und_jobsuche_status_denselben_schritt(u):
    u.quellen("bundesagentur", BROWSER)
    u.gesucht_vor(0)
    _suchlauf_fertig(u)
    f = u.fuehrung()
    assert f["stage"] == "browser_quellen"
    assert f["headline"] == "Suchlauf fertig, 1 Browser-Quelle steht noch aus."
    assert f["wege"][0]["weg"] == "claude" and f["wege"][0]["prompt"]          # Auftrag fuer Claude
    assert f["wege"][1]["art"] == "browser_ueberspringen"
    status = u.werkzeug("jobsuche_status")
    assert status["status"] == "fertig"
    assert status["naechste_stufe"] == "browser_quellen"
    assert "browser_treffer_uebernehmen()" in status["naechster_schritt"]
    such = [k for k in f["kette"] if k["id"] == "suchen"][0]
    assert such["zustand"] == "aktuell" and "1 Browser-Quelle offen" in such["text"]
    nav = u.client.get("/api/workspace-summary").json()["navigation"]
    assert "+1 Browser" in nav["kurz"]["stellen"]
    assert "Browser-Quelle steht noch aus" in nav["titel"]["stellen"]


def test_ohne_browser_quellen_erscheint_der_schritt_nirgends(u):
    u.quellen("bundesagentur")
    u.gesucht_vor(0)
    _suchlauf_fertig(u)
    u.stellen(2)
    f = u.fuehrung()
    assert f["stage"] == "sichten"
    status = u.werkzeug("jobsuche_status")
    assert status["naechste_stufe"] == "sichten"
    nav = u.client.get("/api/workspace-summary").json()["navigation"]
    assert "Browser" not in nav["kurz"].get("stellen", "")


def test_vor_dem_ersten_suchlauf_steht_nichts_aus(u):
    u.quellen("bundesagentur", BROWSER)
    assert u.fuehrung()["stage"] == "jobsuche_erneuern"


def test_ein_browserlauf_nach_der_suche_erledigt_die_quelle(u):
    u.quellen("bundesagentur", BROWSER)
    u.gesucht_vor(0)
    assert u.fuehrung()["stage"] == "browser_quellen"
    u.db.record_browser_run(BROWSER, rohtreffer=4, neu=0)
    assert u.fuehrung()["stage"] == "im_fluss"


def test_heute_ueberspringen_gilt_bis_zum_naechsten_suchlauf_und_ist_umkehrbar(u):
    u.quellen("bundesagentur", BROWSER)
    u.gesucht_vor(0)
    r = u.client.put("/api/jobsuche/browser-quellen/ueberspringen", json={"ueberspringen": True}).json()
    assert r["uebersprungen"] is True
    assert u.fuehrung()["stage"] == "im_fluss"
    # rueckgaengig
    u.client.put("/api/jobsuche/browser-quellen/ueberspringen", json={"ueberspringen": False})
    assert u.fuehrung()["stage"] == "browser_quellen"
    # wieder ueberspringen, dann ein neuer Suchlauf: der Browser-Teil steht wieder aus
    u.client.put("/api/jobsuche/browser-quellen/ueberspringen", json={"ueberspringen": True})
    u.db.set_profile_setting("last_search_at", "2099-01-01T08:00:00")
    assert u.fuehrung()["stage"] == "browser_quellen"
    assert u.client.put("/api/jobsuche/browser-quellen/ueberspringen", json={"ueberspringen": "ja"}).status_code == 400


def test_weg_ohne_claude_steht_in_der_karte(u):
    """Je Browser-Quelle ein Such-Link der Boerse (die Liste kommt vom Server)."""
    u.quellen("bundesagentur", BROWSER)
    antwort = u.client.get("/api/jobsuche/browser-quellen").json()
    eintrag = [q for q in antwort["quellen"] if q["key"] == BROWSER][0]
    assert eintrag["such_link"].startswith("http")
