"""#1486: die Quelle `jobspy_google` ist entfernt - Google Jobs laeuft ueber den Browser (`google_jobs`).

Seit #1159 (02.10.2026) als defekt gefuehrt: python-jobspy liest Google nicht mehr, die Treffer kommen erst mit JavaScript.
Entfernt ueber den vorhandenen Weg `ENTFERNTE_QUELLEN` (wie Monster, #1066).

Abnahme:
1. steht in `ENTFERNTE_QUELLEN` mit Grund und Ersatz, nicht mehr in `SOURCE_REGISTRY` (auch nicht im Laufwerk);
2. eine gespeicherte Auswahl mit `jobspy_google` zeigt den Entfernt-Hinweis und den Weg ueber `google_jobs`;
3. alte Stellen mit Quelle `jobspy_google` bleiben lesbar (Anzeigename) und gelten weiter als Google-Treffer (#1201).
"""
import importlib
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bewerbungs_assistent.job_scraper import (  # noqa: E402
    ENTFERNTE_QUELLEN, SOURCE_REGISTRY)


@pytest.fixture
def db():
    tmpdir = tempfile.mkdtemp(prefix="pbp_v190_1486_")
    os.environ["BA_DATA_DIR"] = tmpdir
    import bewerbungs_assistent.database as _db_mod
    importlib.reload(_db_mod)
    d = _db_mod.Database()
    d.initialize()
    assert str(tmpdir) in str(d.db_path), f"DB nicht isoliert: {d.db_path}"
    d.save_profile({"name": "Test"})
    yield d
    d.close()
    shutil.rmtree(tmpdir, ignore_errors=True)


# ══ AK 1: entfernt, mit Grund und Ersatz ═════════════════════════════════════════

def test_1486_steht_in_entfernte_quellen_mit_grund_und_ersatz():
    e = ENTFERNTE_QUELLEN["jobspy_google"]
    assert e["name"] == "Google Jobs (via JobSpy)"
    assert e["entfernt_am"] == "2026-12-15"
    assert "JavaScript" in e["grund"] and len(e["grund"]) > 30
    assert e["ersatz"] == "google_jobs"
    assert e["ersatz"] in SOURCE_REGISTRY, "der Ersatz muss eine waehlbare Quelle sein"


def test_1486_nicht_mehr_in_der_registry():
    assert "jobspy_google" not in SOURCE_REGISTRY


def test_1486_nicht_mehr_im_laufwerk():
    from bewerbungs_assistent import job_scraper
    from bewerbungs_assistent.job_scraper import jobspy_source
    assert "jobspy_google" not in job_scraper._SCRAPER_MAP
    assert not hasattr(jobspy_source, "search_jobspy_google")
    from bewerbungs_assistent.services import quellen_texte
    assert "jobspy_google" not in quellen_texte.KURZ


def test_1486_die_lage_der_quelle_heisst_entfernt():
    from bewerbungs_assistent.services import quellen_lage
    lage = quellen_lage.registry_lage("jobspy_google")
    assert lage["art"] == "entfernt"
    assert lage["weg"] == "google_jobs"


# ══ AK 2: eine gespeicherte Auswahl bekommt den Hinweis ══════════════════════════

def test_1486_gespeicherte_auswahl_verliert_die_quelle_im_speicher(db):
    from bewerbungs_assistent.services import search_service
    db.set_profile_setting("active_sources", ["bundesagentur", "jobspy_google", "google_jobs"])
    assert search_service.aktive_quellen(db) == ["bundesagentur", "google_jobs"]
    assert db.get_profile_setting("active_sources", None) == ["bundesagentur", "google_jobs"]
    assert db.get_profile_setting("entfernte_quellen_hinweis", None) == ["jobspy_google"]


def test_1486_der_hinweis_nennt_grund_und_den_weg_ueber_den_browser(db):
    from bewerbungs_assistent.services import onboarding_hints, search_service
    db.set_profile_setting("active_sources", ["bundesagentur", "jobspy_google"])
    search_service.aktive_quellen(db)
    hints = {h["id"]: h for h in onboarding_hints.list_active_hints(db)}
    hinweis = hints.get("b59_quelle_entfernt")
    assert hinweis is not None
    assert "Google Jobs (via JobSpy)" in hinweis["detail"]
    assert "JavaScript" in hinweis["detail"]
    # Der Ersatz steht beim Namen da, nicht als Schluessel.
    assert SOURCE_REGISTRY["google_jobs"]["name"] in hinweis["detail"]
    assert "google_jobs" not in hinweis["detail"]


def test_1486_ohne_die_quelle_kein_hinweis(db):
    from bewerbungs_assistent.services import onboarding_hints, search_service
    db.set_profile_setting("active_sources", ["bundesagentur", "google_jobs"])
    search_service.aktive_quellen(db)
    ids = {h["id"] for h in onboarding_hints.list_active_hints(db)}
    assert "b59_quelle_entfernt" not in ids


# ══ AK 3: alte Stellen bleiben lesbar ════════════════════════════════════════════

def test_1486_alte_stelle_bleibt_mit_ihrer_quelle(db):
    db.save_jobs([{
        "hash": "k1486alt", "title": "Alte Stelle", "company": "Musterbetrieb",
        "url": "https://example.com/stelle/1486", "source": "jobspy_google",
        "description": "Ein Anzeigentext. " * 10,
    }])
    stellen = [j for j in db.get_active_jobs() if j["hash"].endswith("k1486alt")]
    assert len(stellen) == 1
    assert stellen[0]["source"] == "jobspy_google"


def test_1486_anzeigename_im_server_bleibt():
    from bewerbungs_assistent.services.anzeigenamen import quelle_text
    assert quelle_text("jobspy_google") == "Google Jobs (via JobSpy)"
    # dieselbe Regel traegt Monster (#1066)
    assert quelle_text("monster") == "Monster"


def test_1486_anzeigename_im_dashboard_bleibt():
    text = (ROOT / "frontend" / "src" / "lib" / "anzeige.js").read_text(encoding="utf-8-sig")
    assert 'jobspy_google: "Google Jobs (via JobSpy)"' in text


def test_1486_alte_stellen_gelten_weiter_als_google_treffer():
    """#1201: der Schutz fuer Google-Treffer (Original fehlt, Remote/Ort unter Vorbehalt) greift auch fuer den Altbestand."""
    from bewerbungs_assistent.services import google_angaben
    assert google_angaben.ist_google_quelle("jobspy_google")
    assert google_angaben.ist_google_quelle("JobSpy Google")
    assert google_angaben.google_schluessel("jobspy-google") == "jobspy_google"


def test_1486_remote_nachzug_kennt_den_altbestand():
    """Der einmalige Remote-Nachzug (#1072) laeuft ueber gespeicherte Stellen - dort steht die Quelle weiter."""
    from bewerbungs_assistent.services import remote_jobspy
    assert "jobspy_google" in remote_jobspy.QUELLEN
