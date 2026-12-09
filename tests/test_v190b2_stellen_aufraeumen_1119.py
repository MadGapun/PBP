"""1.9.0-beta.2 — #1119 P1-P3: Aufraeumen nach der Suche.

Stufen A (Rahmen belegt verletzt), B (dieselbe Anzeige), C (kein Pflichtbegriff,
nur mit Text) verkettet, Vorschau zuerst, je Stelle ihr eigener Grund aus der
Liste; der Rest ohne Bewertung als Auftrag zum Lesen (Stufe D). Nach der Suche
per Vorgabe nur die Vorschau, angewendet nur mit Schalter.
Alle Firmen sind erfunden.
"""
import importlib
import logging
import os

import pytest

TEXT = "Aufgaben: Pflege der Stückliste und Änderungswesen im Engineering. " * 5
FREMD = "Aufgaben: Pflege von Kundenkonten im Vertrieb, Telefonakquise. " * 5


def _j(kurz, titel, **extra):
    basis = {"hash": kurz, "title": titel, "company": "Beispiel AG", "location": "Musterstadt",
             "url": f"https://jobs.example.org/{kurz}", "source": "manuell", "score": 7,
             "fachscore": 7, "description": TEXT}
    basis.update(extra)
    return basis


@pytest.fixture
def db(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent import database
    importlib.reload(database)
    d = database.Database(db_path=tmp_path / "aufraeumen.db")
    d.initialize()
    assert str(tmp_path) in str(d.db_path), f"DB nicht isoliert: {d.db_path}"
    d.switch_profile(d.create_profile("Aufraeumen"))
    d.set_search_criteria("keywords_muss", ["Stückliste"])
    d.set_search_criteria("min_gehalt", 75000)
    d.set_search_criteria("stellentypen", ["festanstellung"])
    d.save_jobs([
        _j("a1gehalt", "PDM Spezialist", salary_min=42000, salary_type="jaehrlich",
           employment_type="festanstellung"),
        _j("a2zeitar", "PDM Berater", employment_type="zeitarbeit"),
        _j("b1doppel", "Konstrukteur Stückliste", location="Musterstadt"),
        _j("c1fremd0", "Kundenberater Vertrieb", fachscore=0, score=0, description=FREMD),
        _j("c2ohnetx", "Sachbearbeitung Innendienst", fachscore=0, score=0, description=""),
        _j("p1schutz", "Teamassistenz", fachscore=0, score=0, description=FREMD),
        _j("ok1lesen", "Stücklistenmanager PLM"),
        _j("ok2beurt", "Änderungsmanager PLM"),
        _j("r1beworb", "Variantenmanager PLM"),
        _j("d1alt000", "Konstrukteur Stückliste", url="https://jobs.example.org/alt"),
    ])
    d.dismiss_job("d1alt000", "falsche_branche")
    con = d.connect()
    # Der Fachwert entsteht im Suchlauf (Score-Berechnung); `save_jobs` uebernimmt ihn nicht.
    for kurz in ("a1gehalt", "a2zeitar", "b1doppel", "ok1lesen", "ok2beurt", "r1beworb"):
        con.execute("UPDATE jobs SET fachscore=7 WHERE hash=?", (d.resolve_job_hash(kurz),))
    for kurz in ("c1fremd0", "c2ohnetx", "p1schutz"):
        con.execute("UPDATE jobs SET fachscore=0 WHERE hash=?", (d.resolve_job_hash(kurz),))
    con.execute("UPDATE jobs SET analyse_urteil='BEDINGT' WHERE hash=?", (d.resolve_job_hash("p1schutz"),))
    con.execute("UPDATE jobs SET analyse_urteil='NICHT_EMPFOHLEN' WHERE hash=?", (d.resolve_job_hash("ok2beurt"),))
    con.commit()
    d.add_application({"title": "Variantenmanager PLM", "company": "Beispiel AG",
                       "url": "https://jobs.example.org/r1beworb", "status": "beworben"})
    try:
        yield d
    finally:
        d.close()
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


def _nach_hash(erg):
    return {t["hash"]: t for t in erg["treffer"]}


def test_vorschau_stufen_und_gruende(db):
    from bewerbungs_assistent.services import stellen_aufraeumen as sa
    erg = sa.lauf(db, dry_run=True)
    t = _nach_hash(erg)
    assert t["a1gehalt"]["stufe"] == "A" and t["a1gehalt"]["grund"] == "gehalt_zu_niedrig"
    assert t["a2zeitar"]["grund"] == "zeitarbeit"
    assert t["b1doppel"]["stufe"] == "B" and t["b1doppel"]["grund"] == "duplikat"
    assert t["r1beworb"]["grund"] == "bereits_beworben"
    assert t["c1fremd0"]["stufe"] == "C" and t["c1fremd0"]["grund"] == "falsches_fachgebiet"
    # ohne Text keine fachliche Aussortierung (#1250), geschuetzt bleibt geschuetzt (#1250)
    assert "c2ohnetx" not in t and "p1schutz" not in t
    assert erg["geschuetzt"] == 1
    # nichts veraendert
    assert db.get_job("a1gehalt")["is_active"]


def test_gruende_nur_aus_der_liste(db):
    from bewerbungs_assistent.services import stellen_aufraeumen as sa
    from bewerbungs_assistent.services.ablehnungsgruende import STANDARD_GRUENDE
    for t in sa.lauf(db)["treffer"]:
        assert t["grund"] in STANDARD_GRUENDE, t


def test_stufe_d_rest_und_prompt(db):
    from bewerbungs_assistent.services import stellen_aufraeumen as sa
    erg = sa.lauf(db)
    assert "ok1lesen" in erg["prompt_lesen"] and "c2ohnetx" in erg["prompt_lesen"]
    assert "ok2beurt" not in erg["prompt_lesen"]    # hat schon eine Bewertung
    assert "a1gehalt" not in erg["prompt_lesen"]    # von einer Regel erfasst
    assert "stelle_urteil_speichern" in erg["prompt_lesen"]
    assert erg["ohne_bewertung"] == 2


def test_anwenden_ueber_das_werkzeug(db):
    w = _werkzeuge(db)
    vorschau = w["stellen_bulk_bewerten"](bewertung="passt_nicht", aufraeumen=True)
    assert vorschau["dry_run"] is True and vorschau["anzahl_treffer"] == 5
    erg = w["stellen_bulk_bewerten"](bewertung="passt_nicht", aufraeumen=True, dry_run=False)
    assert erg["bearbeitet"] == 5
    a1 = db.get_job("a1gehalt")
    assert not a1["is_active"] and a1["dismiss_reason"] == "gehalt_zu_niedrig"
    assert a1["dismissed_by"] == "claude"
    assert "Stufe A" in (a1["dismiss_note"] or "")
    assert db.get_job("p1schutz")["is_active"] and db.get_job("ok1lesen")["is_active"]


def test_aufraeumen_nur_mit_passt_nicht(db):
    erg = _werkzeuge(db)["stellen_bulk_bewerten"](bewertung="passt", aufraeumen=True)
    assert "fehler" in erg


@pytest.mark.parametrize("modus,aktiv_danach", [("vorschau", True), ("anwenden", False)])
def test_nach_suche_vorschau_oder_anwenden(db, modus, aktiv_danach):
    from bewerbungs_assistent.services import stellen_aufraeumen as sa
    if modus != sa.VORGABE:
        sa.modus_setzen(db, modus)
    job_id = db.create_background_job("jobsuche", {})
    db.update_background_job(job_id, "fertig", progress=100, message="ok", result={"total": 3})
    sa.nach_suche(db, job_id)
    assert bool(db.get_job("a1gehalt")["is_active"]) is aktiv_danach
    result = db.get_background_job(job_id)["result"]["aufraeumen"]
    assert result["modus"] == modus
    if modus == "vorschau":
        assert result["vorgeschlagen"] == 5 and result["aussortiert"] == 0
    else:
        assert result["aussortiert"] == 5
        assert db.get_job("a1gehalt")["dismissed_by"] == "automatik"


def test_nach_suche_aus(db):
    from bewerbungs_assistent.services import stellen_aufraeumen as sa
    sa.modus_setzen(db, "aus")
    assert sa.nach_suche(db, "") is None
    with pytest.raises(ValueError):
        sa.modus_setzen(db, "sofort")


def test_automatik_setzen_und_status(db):
    from bewerbungs_assistent.tools import analyse
    gesammelt = {}

    class _S:
        def tool(self, *a, **kw):
            def deko(fn):
                gesammelt[kw.get("name") or fn.__name__] = fn
                return fn
            return deko

    analyse.register(_S(), db, logging.getLogger("test"))
    assert gesammelt["automatik_status"]()["nach_suche_aufraeumen"] == "vorschau"
    erg = gesammelt["automatik_setzen"](nach_suche_aufraeumen="anwenden")
    assert erg["nach_suche_aufraeumen"] == "anwenden"
    assert "fehler" in gesammelt["automatik_setzen"](nach_suche_aufraeumen="quatsch")


def test_letzter_lauf_nennt_vorschlaege(db, monkeypatch):
    import bewerbungs_assistent.dashboard as dash
    from fastapi.testclient import TestClient
    from bewerbungs_assistent.services import stellen_aufraeumen as sa
    job_id = db.create_background_job("jobsuche", {})
    db.update_background_job(job_id, "fertig", progress=100, message="ok", result={"total": 3})
    sa.nach_suche(db, job_id)
    monkeypatch.setattr(dash, "_db", db)
    last = TestClient(dash.app).get("/api/jobsuche/last").json()
    assert last["aufraeumen_vorgeschlagen"] == 5, last
