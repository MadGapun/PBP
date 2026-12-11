"""#1390 (1.9.0-beta.3): fit_analyse gleicht über `Profilbegriffe` ab.

Entscheidung des Inhabers 09.12.2026: die Fit-Analyse nutzt dasselbe
Profil-Vokabular wie `skill_gap_analyse` (Kompetenzen, Stationen mit Titel,
Aufgaben und Erfolgen, Projekte, Abkürzungen in beide Richtungen). Bis
beta.2 kannte sie nur die Namen der Kompetenzen als Teilstring.

Gegenprobe (einmal von Hand gemacht): wird der Aufruf von
`Profilbegriffe(...).anzeigen_abgleich` in `job_scraper.fit_analyse`
ausgebaut, werden die Tests dieser Datei rot.
"""
import asyncio
import importlib
import os
import shutil
import tempfile

import pytest

from bewerbungs_assistent.job_scraper import fit_analyse

#: Musterprofil eines Produktionsplaners (fiktiv).
PROFIL = {
    "skills": [{"name": "SAP PP"}, {"name": "QS"}],
    "positions": [
        {"title": "Fertigungsplaner", "tasks": "Kapazitätsplanung, Terminierung",
         "projects": [{"name": "SAP-PP-Feinplanung eingeführt",
                       "result": "Rüstzeiten halbiert"}]},
        {"title": "Disponent", "tasks": "Arbeitsvorbereitung und Arbeitspläne",
         "projects": []},
    ],
}

_ANZEIGE = (
    "Ihre Aufgaben: Leitung der AV im Werk, Feinplanung der Fertigung, "
    "Zusammenarbeit mit dem Fertigungsplaner und der Qualitätssicherung. "
    "Erfahrung mit SAP PP und Windchill erwünscht. Wir bieten ein "
    "spannendes Umfeld in einem Familienunternehmen. ") * 2


def _analyse(profil=PROFIL, anzeige=_ANZEIGE, titel="Teamleiter Produktion (m/w/d)"):
    job = {"hash": "f1390", "title": titel, "company": "Musterfirma GmbH",
           "url": "https://example.com/f1390", "description": anzeige}
    criteria = {"keywords_muss": ["feinplanung"], "keywords_plus": [],
                "_profil": profil}
    return fit_analyse(job, criteria)


def _belegt(erg) -> set[str]:
    return {b.lower() for b in erg["profil_abgleich"]["im_profil_belegt"]}


def _nicht_gefunden(erg) -> set[str]:
    return {b.lower() for b in erg["profil_abgleich"]["im_profil_nicht_gefunden"]}


def test_begriff_nur_im_projekt_ist_vorhanden():
    erg = _analyse()
    assert "feinplanung" in _belegt(erg), erg["profil_abgleich"]
    assert "feinplanung" not in _nicht_gefunden(erg)


def test_begriff_nur_im_stationstitel_ist_vorhanden():
    erg = _analyse()
    assert "fertigungsplaner" in _belegt(erg), erg["profil_abgleich"]


def test_abkuerzung_in_anzeige_ausgeschrieben_im_profil():
    # Anzeige: "AV", Profil: "Arbeitsvorbereitung" (nur in den Aufgaben)
    erg = _analyse()
    assert "av" in _belegt(erg), erg["profil_abgleich"]
    assert "av" not in _nicht_gefunden(erg)


def test_ausgeschrieben_in_anzeige_abkuerzung_im_profil():
    # Anzeige: "Qualitätssicherung", Profil: Kompetenz "QS"
    erg = _analyse()
    assert "qualitaetssicherung" in _belegt(erg), erg["profil_abgleich"]
    # und umgekehrt: Anzeige "Arbeitsvorbereitung", Profil nur "AV"
    p = {"skills": [{"name": "AV"}], "positions": []}
    erg2 = _analyse(profil=p, anzeige=("Verstärkung für die Arbeitsvorbereitung "
                                      "in der Fertigung gesucht. ") * 4)
    assert "arbeitsvorbereitung" in _belegt(erg2), erg2["profil_abgleich"]


def test_wirklich_fehlendes_wird_nicht_belegt():
    erg = _analyse()
    assert "windchill" not in _belegt(erg)
    assert "windchill" in _nicht_gefunden(erg), erg["profil_abgleich"]


def test_kompetenzen_faktor_nennt_die_belegten_begriffe_und_aendert_keine_punkte():
    mit = _analyse()
    ohne = _analyse(profil=None)
    label = [k for k in mit["factors"] if k.startswith("Kompetenzen-Match")]
    assert label and mit["factors"][label[0]] == len(mit["profil_abgleich"]["im_profil_belegt"])
    # Rahmen/Information: die Punkte bleiben dieselben (Verdict kommt nie aus dem Score)
    assert mit["total_score"] == ohne["total_score"]
    assert label[0] in mit["faktoren_rahmen"]
    assert "profil_abgleich" not in ohne


# -- Ende zu Ende über das Werkzeug ----------------------------------------

@pytest.fixture
def umgebung():
    tmpdir = tempfile.mkdtemp(prefix="pbp_1390_fit_")
    os.environ["BA_DATA_DIR"] = tmpdir
    import bewerbungs_assistent.database as _db_mod
    importlib.reload(_db_mod)
    import bewerbungs_assistent.server as _srv_mod
    importlib.reload(_srv_mod)
    db = _srv_mod.db
    assert str(tmpdir) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    yield db, _srv_mod.mcp
    db.close()
    shutil.rmtree(tmpdir, ignore_errors=True)
    os.environ.pop("BA_DATA_DIR", None)


def _call(mcp, name, args=None):
    async def _run():
        tool = await mcp.get_tool(name)
        res = await tool.run(args or {})
        return getattr(res, "structured_content", res)
    erg = asyncio.run(_run())
    return erg["result"] if isinstance(erg, dict) and set(erg) == {"result"} else erg


def test_fit_analyse_werkzeug_nutzt_das_ganze_profil(umgebung):
    db, mcp = umgebung
    db.save_profile({"name": "Test Person"})
    db.add_skill({"name": "SAP PP", "category": "Fachlich", "level": 4})
    pid = db.add_position({"company": "Musterbetrieb GmbH", "title": "Fertigungsplaner",
                           "start_date": "2015-01", "tasks": "Arbeitsvorbereitung"})
    db.add_project(pid, {"name": "SAP-PP-Feinplanung eingeführt",
                         "result": "Rüstzeiten halbiert"})
    db.save_jobs([{"hash": "w1390", "title": "Teamleiter Arbeitsvorbereitung (AV)",
                   "company": "Beispielwerk AG", "url": "https://example.com/w1390",
                   "source": "manuell", "score": 1, "description": _ANZEIGE}])
    voll = db.connect().execute(
        "SELECT hash FROM jobs WHERE hash LIKE '%w1390'").fetchone()["hash"]
    erg = _call(mcp, "fit_analyse", {"job_hash": voll.split(":", 1)[-1]})
    assert "profil_abgleich" in erg, erg
    belegt = _belegt(erg)
    assert "feinplanung" in belegt, erg["profil_abgleich"]
    assert "av" in belegt, erg["profil_abgleich"]
    assert "fertigungsplaner" in belegt, erg["profil_abgleich"]
