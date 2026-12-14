"""#1366: "Sichten" ist ein eigener Schritt, steht vor der naechsten Suche und
gilt auch nach der ersten Bewerbung."""
import pytest

from _fuehrung_lage import Umgebung


@pytest.fixture
def u():
    umg = Umgebung()
    umg.profil_voll()
    umg.suchbegriffe()
    umg.quellen("bundesagentur")
    yield umg
    umg.schliessen()


def test_ungesichtete_stellen_und_suche_von_gestern_heisst_sichten(u):
    u.gesucht_vor(1)
    u.stellen(4)
    assert u.stufen() == ("sichten", "sichten")
    f = u.fuehrung()
    assert f["headline"].startswith("4 Stellen warten auf deine Entscheidung")
    assert "neu seit gestern" in f["headline"]
    assert f["wege"][0]["intent"] == {"pruefstand": "ungeprueft"}
    assert f["wege"][1]["prompt"] == "/stellen_abgleich"
    # die Suche von gestern ist ein ruhiger Hinweis, kein Hauptknopf
    assert f["suche_hinweis"] == "ruhig"


def test_nach_zehn_bewerbungen_bleibt_das_sichten(u):
    u.gesucht_vor(0)
    for i in range(10):
        u.bewerbung(f"Bewerbung {i}")
    u.stellen(5)
    assert u.stufen() == ("sichten", "sichten")


def test_leere_liste_und_alte_suche_heisst_suchen(u):
    u.gesucht_vor(8)
    assert u.stufen() == ("jobsuche_erneuern", "jobsuche_erneuern")


def test_alte_suche_mit_stellen_heisst_suchen(u):
    u.gesucht_vor(8)
    u.stellen(2)
    assert u.stufen()[0] == "jobsuche_erneuern"


@pytest.mark.parametrize("lage", ["sichten", "zehn_bewerbungen", "suchen"])
def test_ueberfaellige_nachfassung_bleibt_in_jeder_lage_sichtbar(u, lage):
    if lage == "sichten":
        u.gesucht_vor(1)
        u.stellen(3)
    elif lage == "zehn_bewerbungen":
        u.gesucht_vor(0)
        for i in range(10):
            u.bewerbung(f"Bewerbung {i}")
        u.stellen(5)
    else:
        u.gesucht_vor(8)
    u.nachfassung(-1)   # ueberfaellig
    f = u.fuehrung()
    assert f["stage"] == "nachfassen"
    kette = {k["id"]: k for k in f["kette"]}
    assert kette["nachfassen"]["zustand"] == "aktuell"
    if lage != "suchen":
        # das Sichten ist nicht "erledigt", nur weil die Nachfassung vorgeht
        assert kette["sichten"]["zustand"] == "offen"


def test_nachfassung_von_heute_steht_als_zweiter_punkt(u):
    u.gesucht_vor(1)
    u.stellen(3)
    u.nachfassung(0)    # heute faellig, nicht ueberfaellig
    f = u.fuehrung()
    assert f["stage"] == "sichten"
    assert f["nebenhinweis"]["text"] == "1 Nachfassung ist fällig"
    assert f["nebenhinweis"]["ziel"] == "bewerbungen"


def test_die_zahl_im_satz_ist_die_der_liste_mit_filter_ungeprueft(u):
    u.gesucht_vor(0)
    hashes = u.stellen(6)
    u.db.set_job_analysis(hashes[0], "EMPFOHLEN", "passt", "detailanalyse")
    u.db.mark_job_sighted(hashes[1])
    u.db.dismiss_job(hashes[2], "sonstiges")
    f = u.fuehrung()
    liste = u.client.get("/api/jobs", params={
        "pruefstand": "ungeprueft", "limit": 500, "rahmen_ausblenden": "false",
        "schwelle_ausblenden": "false", "beworbene_ausblenden": "true"}).json()
    assert f["fakten"]["ungesichtet"] == liste["treffer"] == 3
    nav = u.client.get("/api/workspace-summary").json()["navigation"]
    # Nutzerwunsch 14.12.2026: die Zahl sind wieder ALLE aktiven Stellen, die ungesichteten nennt das Wort.
    aktiv = sum(1 for _ in u.db.get_active_jobs())
    assert nav["jobs_badge"] == str(aktiv) and aktiv > 3
    assert nav["kurz"]["stellen"] == "3 neu"


def test_bewerben_gilt_auch_nach_der_ersten_bewerbung(u):
    u.gesucht_vor(0)
    u.bewerbung("Fruehere Bewerbung")
    h = u.stellen(1)[0]
    u.db.set_job_analysis(h, "EMPFOHLEN", "passt", "detailanalyse")
    assert u.stufen() == ("bewerben", "bewerben")
    f = u.fuehrung()
    assert f["headline"] == "1 Stelle passt und hat noch keine Bewerbung."


def test_angesehen_ohne_urteil_heisst_bewerten(u):
    u.gesucht_vor(0)
    h = u.stellen(1)[0]
    u.db.mark_job_sighted(h)
    assert u.stufen() == ("bewerten", "bewerten")
