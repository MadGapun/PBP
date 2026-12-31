"""#1478: Quellen-Durchsicht 15.12.2026 — Diagnose und Langzeitauswertung zaehlen dieselben Laeufe.

Datenbank isoliert (BA_DATA_DIR, Assert auf den Pfad), keine Netzabrufe: Scraper und Proben bekommen nachgebaute
Antworten. Die SOLCOM-Seite unten ist dem gemessenen Aufbau nachgebaut (15.12.2026), mit erfundenen Projekten.
"""
from __future__ import annotations

import os

import pytest

from _fuehrung_lage import Umgebung


@pytest.fixture
def u():
    umg = Umgebung()
    assert str(umg.tmpdir) in str(umg.db.db_path), f"DB nicht isoliert: {umg.db.db_path}"
    yield umg
    umg.schliessen()


def _browserlauf(db, quelle, *, roh=0, neu=0, blockiert="", wann=None):
    assert db.record_browser_run(quelle, rohtreffer=roh, neu=neu, detail="t", blockiert=blockiert)
    if wann:
        conn = db.connect()
        conn.execute("UPDATE scraper_runs SET run_at=? WHERE id=(SELECT id FROM scraper_runs "
                     "WHERE scraper_name=? ORDER BY rowid DESC LIMIT 1)", (wann, quelle))
        conn.commit()


def _eintrag(diag, name):
    return next(e for e in diag["scrapers"] if e["name"] == name)


# ── 1c/9: Browserlaeufe in der Diagnose, Blockade verbuchen ──────────────────────────────────────────────────────────

def test_blockade_wird_als_fehler_verbucht_nicht_als_leerer_lauf(u):
    erg = u.werkzeug("browser_treffer_uebernehmen", {"quelle": "indeed", "blockiert": "Sicherheitsabfrage"})
    assert erg["status"] == "blockiert" and erg["verbucht"] is True, erg
    zeile = u.db.get_scraper_runs(scraper_name="indeed")[0]
    assert zeile["state"] == "fail" and zeile["error_class"] == "blockiert" and zeile["count"] == 0, zeile
    assert "Sicherheitsabfrage" in zeile["detail"]
    # scraper_health bleibt unberuehrt: ein Browserlauf schaltet nie eine Quelle ab (#1187)
    assert "indeed" not in {h["scraper_name"] for h in u.db.get_scraper_health()}


def test_diagnose_zeigt_die_browser_bilanz_wie_die_langzeitauswertung(u):
    db = u.db
    db.update_scraper_health("stepstone", "error", count=0, detail="timeout", error_class="server_weg")
    conn = db.connect()
    conn.execute("UPDATE scraper_health SET last_run='2026-04-25T10:00:00' WHERE scraper_name='stepstone'")
    conn.execute("DELETE FROM scraper_runs")
    conn.commit()
    _browserlauf(db, "stepstone", roh=40, neu=6)
    _browserlauf(db, "stepstone", roh=0, blockiert="Sicherheitsabfrage")
    _browserlauf(db, "google_jobs", roh=12, neu=2)

    diag = u.werkzeug("scraper_diagnose")
    st = _eintrag(diag, "stepstone")
    assert st["browser"]["laeufe"] == 2 and st["browser"]["neu_gesamt"] == 6, st["browser"]
    assert st["browser"]["fehler_serie"] == 1 and st["browser"]["letzter_erfolg"], st["browser"]
    assert st["zuletzt_gelaufen"] == st["browser"]["letzter_lauf"], st
    assert st["zuletzt_erfolgreich"] == st["browser"]["letzter_erfolg"], st
    # Eine reine Browser-Quelle ohne scraper_health-Zeile erscheint trotzdem
    gj = _eintrag(diag, "google_jobs")
    assert gj["browser"]["letzte_rohtreffer"] == 12 and gj["aktiv"] is None, gj

    lang = {q["quelle"]: q for q in u.werkzeug("quellen_langzeit_auswertung", {"tage": 30})["quellen"]}
    assert lang["stepstone"]["laeufe"] == st["browser"]["laeufe"]
    assert lang["stepstone"]["neu"] == st["browser"]["neu_gesamt"]
    assert lang["stepstone"]["fehlerklassen"] == {"blockiert": 1}
    assert lang["google_jobs"]["neu"] == gj["browser"]["neu_gesamt"]


def test_fehlerserie_zaehlt_nur_blockaden_vom_neuesten_an(u):
    from bewerbungs_assistent.services.quellen_lage import browser_bilanz
    zeilen = [
        {"run_at": "2026-12-10", "state": "fail", "count": 0, "detail": "Browserlauf: blockiert: x"},
        {"run_at": "2026-12-12", "state": "ok", "count": 5, "new_count": 1, "detail": "Browserlauf: t"},
        {"run_at": "2026-12-14", "state": "fail", "count": 0, "detail": "Browserlauf: blockiert: x"},
        {"run_at": "2026-12-15", "state": "fail", "count": 0, "detail": "Browserlauf: blockiert: x"},
        {"run_at": "2026-12-16", "state": "ok", "count": 9, "detail": "kein Browserlauf"},
    ]
    b = browser_bilanz(zeilen)
    assert b["laeufe"] == 4 and b["fehler_serie"] == 2 and b["blockiert"] == 3, b
    assert b["letzter_erfolg"] == "2026-12-12" and b["erfolgsrate"] == "25%", b


# ── 2: Monster ───────────────────────────────────────────────────────────────────────────────────────────────────────

def test_entfernte_quelle_verschwindet_aus_scraper_health_und_diagnose(u):
    db = u.db
    db.update_scraper_health("monster", "error", count=0, detail="timeout", error_class="server_weg")
    db.update_scraper_health("bundesagentur", "ok", count=3)
    assert "monster" not in {e["name"] for e in u.werkzeug("scraper_diagnose")["scrapers"]}
    db.initialize()  # das Safety-Net beim Start
    assert "monster" not in {h["scraper_name"] for h in db.get_scraper_health()}
    assert "bundesagentur" in {h["scraper_name"] for h in db.get_scraper_health()}


# ── 1b/8: Lage aus der Registry, Quellen ohne Lauf ───────────────────────────────────────────────────────────────────

def test_adzuna_unterscheidet_zugang_fehlt_von_defekt(u):
    from bewerbungs_assistent.services.quellen_lage import registry_lage
    assert registry_lage("adzuna", zugang=lambda n: False)["art"] == "zugang_fehlt"
    assert registry_lage("adzuna", zugang=lambda n: True)["art"] == "zugang_eingerichtet"
    assert registry_lage("kimeta")["art"] == "nur_im_browser"
    assert registry_lage("heise_jobs")["art"] == "defekt"
    assert registry_lage("monster")["art"] == "entfernt"
    assert registry_lage("bundesagentur") == {}
    # Im Werkzeug: ohne Schluessel "zugang_fehlt", das alte "deprecated" steht nicht mehr als Fehler da
    u.db.update_scraper_health("adzuna", "error", count=0, detail="deprecated")
    conn = u.db.connect()
    conn.execute("UPDATE scraper_health SET last_error='deprecated' WHERE scraper_name='adzuna'")
    conn.commit()
    ad = _eintrag(u.werkzeug("scraper_diagnose"), "adzuna")
    assert ad["lage"]["art"] == "zugang_fehlt" and ad["letzter_fehler"] is None, ad
    u.db.set_setting("adzuna_app_id", "test-id")
    u.db.set_setting("adzuna_app_key", "test-key")
    ad = _eintrag(u.werkzeug("scraper_diagnose"), "adzuna")
    assert ad["lage"]["art"] == "zugang_eingerichtet", ad


def test_quellen_ohne_lauf_sind_benannt(u):
    u.db.update_scraper_health("bundesagentur", "ok", count=3)
    ohne = {e["name"]: e["lage"] for e in u.werkzeug("scraper_diagnose")["ohne_lauf"]}
    # #1499: berufsstart ist seit 31.12.2026 eingestellt und deshalb "defekt" wie studentjob.
    assert ohne["arbeitnow"] == "nicht_gewaehlt" and ohne["studentjob"] == "defekt", ohne
    assert ohne["berufsstart"] == "defekt", ohne
    assert "bundesagentur" not in ohne


# ── 1a: SOLCOM ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _karte(nr, titel, meta, text):
    lis = "".join(f'<li class="project-offer-card__meta-item"><div><svg></svg></div><span>{m}</span></li>' for m in meta)
    return (f'<div class="views-row"><article class="project-offer-card"><h2 class="project-offer-card__title">'
            f'<a href="/fuer-freiberufler/projektliste/{nr}-x" class="project-offer-card__title-link">{nr} {titel}</a>'
            f'</h2><ul class="project-offer-card__meta" role="list">{lis}</ul>'
            f'<div class="project-offer-card__description"><p>{text}</p></div></article></div>')


SOLCOM_SEITE = "<html><body>" + "".join([
    _karte("1086432", "Projektleiter Einkauf (m/w/d)",
           ["1086348", "3-6 Monate", "15.02.2027", "remote und Musterstadt", "Deutschland", "Hybrid",
            "Remote: 80 %", "freiberuflich", "10%"], "Steuerung der Beschaffung"),
    _karte("1086433", "Embedded Entwickler C (m/w/d)",
           ["1086349", "6 Monate", "01.03.2027", "Beispielhausen", "Deutschland", "Vor Ort", "freiberuflich"],
           "Firmware fuer Steuergeraete"),
]) + "</body></html>"


class _Antwort:
    def __init__(self, code, text="", ctype="text/html"):
        self.status_code = code
        self.text = text
        self.headers = {"content-type": ctype}


class _Sitzung:
    def __init__(self, antwort, abrufe):
        self._antwort, self._abrufe = antwort, abrufe

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get(self, url, **k):
        self._abrufe.append((url, k))
        return self._antwort


def test_solcom_liest_karten_mit_nummer_ort_und_meta():
    from bewerbungs_assistent.job_scraper.solcom import projekte_aus_liste
    p = projekte_aus_liste(SOLCOM_SEITE)
    assert [x["nummer"] for x in p] == ["1086432", "1086433"]
    assert p[0]["titel"] == "Projektleiter Einkauf (m/w/d)" and p[0]["ort"] == "remote und Musterstadt", p[0]
    assert p[0]["start"] == "15.02.2027" and p[0]["remote_anteil"] == "80 %" and p[0]["vertrag"] == "freiberuflich"
    assert p[0]["url"].startswith("https://www.solcom.de/fuer-freiberufler/projektliste/1086432")
    assert projekte_aus_liste("<html>Zugriff verweigert</html>") is None


def test_solcom_ein_abruf_dann_lokaler_abgleich(monkeypatch):
    from bewerbungs_assistent.job_scraper import rohtreffer, solcom
    abrufe = []
    monkeypatch.setattr(solcom, "make_session",
                        lambda **k: _Sitzung(_Antwort(200, SOLCOM_SEITE), abrufe))
    rohtreffer.lauf_beginnen()
    stellen = solcom.search_solcom({"keywords": {"general": ["Einkauf", "Projektleiter"]}})
    assert len(abrufe) == 1 and abrufe[0][0] == solcom.LISTEN_URL and not abrufe[0][1], abrufe
    assert [s["title"] for s in stellen] == ["Projektleiter Einkauf (m/w/d)"], stellen
    assert stellen[0]["employment_type"] == "freelance" and "1086432" in stellen[0]["description"]
    assert rohtreffer.stand("solcom") == 2
    # eine Sperrseite liefert nichts, statt zu raten
    monkeypatch.setattr(solcom, "make_session", lambda **k: _Sitzung(_Antwort(200, "<html></html>"), []))
    assert solcom.search_solcom({"keywords": {"general": ["Einkauf"]}}) == []


def test_solcom_probe_zaehlt_mit_dem_leser_des_scrapers():
    from bewerbungs_assistent.job_scraper import health
    # #1499: seit 31.12.2026 wieder gesperrt - keine Probe (#927); der Leser bleibt fuer die Rueckkehr pruefbar.
    assert "solcom" not in health.get_probable_sources()
    assert health._inhalt_solcom(_Antwort(200, SOLCOM_SEITE)) == ("ok", 2, "")
    assert health._inhalt_solcom(_Antwort(200, "<html></html>"))[0] == "verdaechtig"


@pytest.mark.parametrize("zeile, erwartet", [
    ({"is_active": 0, "deaktiviert_grund": "auto: 5 stille Laeufe", "last_run": "2026-11-23T10:00:00"}, True),
    ({"is_active": 1, "consecutive_failures": 7, "last_run": "2026-11-23T10:00:00"}, True),
    ({"is_active": 0, "deaktiviert_grund": "auto: 5 stille Laeufe", "last_run": "2026-12-16T10:00:00"}, False),
    ({"is_active": 0, "deaktiviert_grund": None, "consecutive_failures": 0, "last_run": "2026-11-23"}, False),
])
def test_eine_reparierte_quelle_bekommt_einen_probelauf(zeile, erwartet):
    from bewerbungs_assistent.job_scraper import _nach_reparatur_proben

    assert _nach_reparatur_proben(dict(zeile, scraper_name="solcom")) is erwartet
    assert _nach_reparatur_proben(dict(zeile, scraper_name="gulp")) is False  # ohne repariert_am


def test_reparierte_quelle_im_einteilen(u):
    from bewerbungs_assistent.job_scraper import quellen_einteilen
    db = u.db
    for _ in range(5):
        db.update_scraper_health("solcom", "ok", count=0, time_s=1)
    conn = db.connect()
    conn.execute("UPDATE scraper_health SET last_run='2026-11-23T10:00:00', reactivate_at=NULL "
                 "WHERE scraper_name='solcom'")
    conn.commit()
    assert not db.get_scraper_health()[0]["is_active"]
    uebersprungen, _defekt, probe = quellen_einteilen(db)
    assert "solcom" in probe and "solcom" not in uebersprungen


def test_solcom_handoff_ohne_untauglichen_filter_kimeta_je_begriff_und_ort():
    from bewerbungs_assistent.job_scraper.handoff import build_handoff
    assert build_handoff("solcom", "Einkauf")["url"] == "https://www.solcom.de/fuer-freelancer/projektliste"
    assert build_handoff("kimeta", "Projektleiter Einkauf", "Hamburg")["url"] == \
        "https://www.kimeta.de/jobs-projektleiter-einkauf-in-hamburg"
    assert build_handoff("kimeta", "Einkauf")["url"].startswith("https://www.kimeta.de/jobs?q=Einkauf")


# ── 3: ingenieur.de ──────────────────────────────────────────────────────────────────────────────────────────────────

def test_ingenieur_de_fragt_mit_dem_kennsatz_der_probe_und_hoert_bei_sperren_auf(monkeypatch):
    from bewerbungs_assistent.job_scraper import PBP_USER_AGENT, ingenieur_de
    abrufe, koepfe = [], []

    def sitzung(**k):
        koepfe.append(k)
        return _Sitzung(_Antwort(403, "gesperrt"), abrufe)
    monkeypatch.setattr(ingenieur_de, "make_session", sitzung)
    monkeypatch.setattr(ingenieur_de.time, "sleep", lambda *_: None)
    assert ingenieur_de.search_ingenieur_de({"keywords": {"general": ["a", "b", "c", "d", "e"]}}) == []
    assert len(abrufe) == ingenieur_de.ABBRUCH_NACH_SPERREN, abrufe
    assert "User-Agent" not in (koepfe[0].get("extra_headers") or {}), koepfe
    assert "Chrome" not in PBP_USER_AGENT


# ── 6: Browser-Auftrag ───────────────────────────────────────────────────────────────────────────────────────────────

def test_browser_auftrag_ohne_workday_studentjob_nur_fuer_studierende(u, monkeypatch):
    from bewerbungs_assistent.services import browser_handoff as bh
    monkeypatch.setattr(bh, "_profil_formen", lambda db: {"festanstellung"})
    keys = {e["key"] for e in bh.browser_quellen(u.db, auswahl=[], ersatzwege={})}
    assert "workday_dax" not in keys and "studentjob" not in keys, keys
    assert {"heise_jobs", "meinestadt"} <= keys, keys
    assert "jobspy_google" not in keys
    monkeypatch.setattr(bh, "_profil_formen", lambda db: {"werkstudent"})
    assert "studentjob" in {e["key"] for e in bh.browser_quellen(u.db, auswahl=[], ersatzwege={})}
    monkeypatch.setattr(bh, "_profil_formen", lambda db: None)  # nicht einzuordnen: im Zweifel nennen
    assert "studentjob" in {e["key"] for e in bh.browser_quellen(u.db, auswahl=[], ersatzwege={})}


# ── 8: Probe wird zurueckgeschrieben ─────────────────────────────────────────────────────────────────────────────────

def test_health_check_schreibt_jede_probe_zurueck_auch_wenn_eine_scheitert(u, monkeypatch):
    from bewerbungs_assistent.job_scraper import health
    db = u.db
    for q in ("arbeitnow", "remotive"):
        db.update_scraper_health(q, "ok", count=1)

    # Die Datenbank weist das Schreiben fuer EINE Quelle ab (vorher kippte das den Vermerk fuer alle)
    conn = db.connect()
    conn.execute("CREATE TRIGGER sperre BEFORE UPDATE ON scraper_health WHEN NEW.scraper_name='remotive' "
                 "BEGIN SELECT RAISE(ABORT, 'gesperrt'); END")
    conn.commit()

    def probe(src, timeout=None):
        return {"source": src, "reachable": True, "http_status": 200, "inhalt": "ok"}
    monkeypatch.setattr(health, "check_source", probe)
    erg = u.werkzeug("quellen_health_check", {"quellen": ["remotive", "arbeitnow"], "parallel": False})
    zeilen = {h["scraper_name"]: h for h in db.get_scraper_health()}
    assert zeilen["arbeitnow"]["letzte_probe_am"] and zeilen["arbeitnow"]["letzte_probe_status"] == "HTTP 200"
    assert erg.get("probe_vermerkt") == 1, erg
    # Quellen ohne Probe tragen ein eigenes Feld, statt ein altes letzte_probe_am wie einen Fehler aussehen zu lassen
    diag = u.werkzeug("scraper_diagnose")
    assert _eintrag(diag, "arbeitnow")["probe_im_health_check"] is True


# ── 7: Langzeitauswertung ────────────────────────────────────────────────────────────────────────────────────────────

def test_langzeit_nennt_globalen_fokus_und_leere_firmenliste(u):
    db = u.db
    conn = db.connect()
    conn.execute("DELETE FROM scraper_runs")
    conn.commit()
    for _ in range(5):
        db.update_scraper_health("himalayas", "ok", count=0, seen_count=20, new_count=0)
        db.update_scraper_health("personio", "ok", count=0, new_count=0)
    lang = {q["quelle"]: q for q in u.werkzeug("quellen_langzeit_auswertung", {"tage": 30})["quellen"]}
    assert lang["himalayas"]["empfehlung"].startswith("abschalten erwägen"), lang["himalayas"]
    assert "globaler Fokus" in lang["himalayas"]["empfehlung"]
    assert "Firmenliste" in lang["personio"].get("hinweis", ""), lang["personio"]
