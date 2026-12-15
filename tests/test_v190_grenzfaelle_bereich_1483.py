"""#1483: Grenzfaelle als eigener Dashboard-Bereich, "Stimmt so" / "Alle bestaetigen", schaerfere Definition, `auf_ansage`.

Vier Teile, je mit Gegenrichtung:

* **Definition** (`browser_uebernahme.ist_grenzfall`): Grenzfall nur, wenn JEDER Grund eine harte Grenze ist. Eine Stelle,
  die Claude mit "falsches System" aussortiert hat, steht unter "Claude hat nach dem Lesen aussortiert".
* **Bestaetigen** (`services/grenzfaelle`, `POST /api/stellen/grenzfaelle/bestaetigen`): die Stelle bleibt aussortiert,
  Grund bleibt, Herkunft wird "ich", `entschieden_von` "mensch"; sie zaehlt in der Statistik des Menschen, aber nicht doppelt
  im Lerneffekt (`dismiss_counts`). Zurueckholen lernt umgekehrt ("passt").
* **`stelle_einordnen(auf_ansage=True)`**: der Mensch hat im Gespraech entschieden - Herkunft "ich"; ohne die Angabe bleibt
  es "claude".
* **Bereich** (`dashboard_bereiche`): "grenzfaelle" ist abschaltbar, steht bei Bestandsnutzern hinter "Offen".

Isoliert: `BA_DATA_DIR` auf `tmp_path`, Assert auf den Pfad. Alle Firmen sind erfunden.
"""
from __future__ import annotations

import asyncio
import logging

import pytest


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
    yield TestClient(dash.app), db
    db.close()


def _stelle(db, nr, urteil="BEDINGT", grund="zeitarbeit", herkunft="claude", notiz="Zeitarbeit, nicht in deinen Typen."):
    h = f"g1483{nr:04d}"
    db.save_jobs([{"hash": h, "title": f"Konstrukteur {nr} (m/w/d)", "company": "Anlagenbau Sued GmbH",
                   "url": f"https://example.com/1483/{h}", "source": "manuell",
                   "description": "Konstruktion von Sondermaschinen. " * 5, "location": "Hamburg"}])
    if urteil:
        assert db.set_job_analysis(h, urteil, "Fachlich passend.")
    if grund:
        assert db.dismiss_job(h, grund, herkunft=herkunft, notiz=notiz)
    return db._public_job_hash(h, db.get_active_profile_id())


def _zeile(db, h):
    return db.connect().execute(
        "SELECT is_active, dismissed_by, dismiss_reason, dismiss_note, entschieden_von, analyse_urteil, zurueckgeholt_am "
        "FROM jobs WHERE hash=?", (db.resolve_job_hash(h),)).fetchone()


# ══ Definition ══════════════════════════════════════════════════════

def test_nur_harte_gruende_machen_einen_grenzfall():
    from bewerbungs_assistent.services import browser_uebernahme as bu
    for grund in ("zu_weit_entfernt", "zeitarbeit", "befristet", "gehalt_zu_niedrig", "unpassendes_arbeitsmodell"):
        assert bu.ist_grenzfall("BEDINGT", "claude", 0, grund), grund
    assert bu.ist_grenzfall("EMPFOHLEN", "claude", 0, '["zeitarbeit", "befristet"]'), "JSON-Liste, beide hart"
    assert bu.ist_grenzfall("EMPFOHLEN", "claude", 0, ["zu_weit_entfernt"])
    for grund in ("falsches_system", "falsches_fachgebiet", "sonstiges", "", None):
        assert not bu.ist_grenzfall("BEDINGT", "claude", 0, grund), grund
    assert not bu.ist_grenzfall("BEDINGT", "claude", 0, '["zeitarbeit", "falsches_system"]'), "ein fachlicher Grund genuegt"


def test_harte_gruende_sind_die_der_grenzen():
    """Eine Quelle: was `harte_grenzen` beim Uebernehmen schreibt, ist immer ein harter Grund."""
    from bewerbungs_assistent.services import browser_uebernahme as bu
    from bewerbungs_assistent.services.ablehnungsgruende import STANDARD_GRUENDE
    assert set(bu.GRENZE_GRUND.values()) <= bu.HARTE_GRUENDE
    namen = {g if isinstance(g, str) else (g.get("label") or g.get("name")) for g in STANDARD_GRUENDE}
    assert bu.HARTE_GRUENDE <= namen, "nur Gruende aus der Standardliste"


def test_fachlicher_grund_steht_in_der_zweiten_liste(umgebung):
    _, db = umgebung
    from bewerbungs_assistent.services import stellen_zu_pruefen
    grenz = _stelle(db, 1)
    fach = _stelle(db, 2, grund="falsches_system", notiz="Anderes System.")
    erg = stellen_zu_pruefen.uebersicht(db)
    assert [g["hash"] for g in erg["grenzfaelle"]] == [grenz]
    assert erg["grenzfaelle_anzahl"] == 1
    assert fach in [z["hash"] for z in erg["aussortiert"]]


def test_alle_grenzfaelle_stehen_in_der_liste(umgebung):
    """"Alle bestaetigen" bestaetigt die angezeigten - also muessen alle angezeigt sein, nicht die neuesten 20."""
    _, db = umgebung
    from bewerbungs_assistent.services import stellen_zu_pruefen
    for i in range(stellen_zu_pruefen.MAX_LISTE + 3):
        _stelle(db, i)
    erg = stellen_zu_pruefen.uebersicht(db)
    assert erg["grenzfaelle_anzahl"] == stellen_zu_pruefen.MAX_LISTE + 3 == len(erg["grenzfaelle"])


# ══ Bestaetigen ═════════════════════════════════════════════════════

def test_stimmt_so_bleibt_aussortiert_und_wird_entscheidung_des_menschen(umgebung):
    tc, db = umgebung
    h = _stelle(db, 1)
    zaehler_vorher = dict(db.get_setting("dismiss_counts", {}))
    r = tc.post("/api/stellen/grenzfaelle/bestaetigen", json={"hashes": [h]})
    assert r.status_code == 200, r.text
    erg = r.json()
    assert erg["bestaetigt"] == [h] and erg["uebersprungen"] == []
    assert erg["uebersicht"]["grenzfaelle_anzahl"] == 0, "die bestaetigte Stelle verlaesst die Liste"
    z = _zeile(db, h)
    assert z["is_active"] == 0 and z["dismiss_reason"] == "zeitarbeit", "bleibt aussortiert, Grund bleibt"
    assert z["dismissed_by"] == "ich" and z["entschieden_von"] == "mensch"
    from bewerbungs_assistent.services.grenzfaelle import VERMERK
    assert z["dismiss_note"].startswith(VERMERK) and "Zeitarbeit, nicht in deinen Typen." in z["dismiss_note"]
    assert db.get_setting("dismiss_counts", {}) == zaehler_vorher, "Claudes Aussortierung hat schon gezaehlt"
    # nicht unter "von Claude aussortiert" wieder auftauchen
    assert h not in [x["hash"] for x in erg["uebersicht"]["aussortiert"]]


def test_bestaetigung_zaehlt_in_der_statistik_des_menschen_und_im_lernen(umgebung):
    tc, db = umgebung
    from bewerbungs_assistent.services import ablehnungsgruende as ag
    from bewerbungs_assistent.services import ki_lernen
    h = _stelle(db, 1)
    conn = db.connect()
    pid = db.get_active_profile_id()
    vorher, _ = ag.gruende_zaehlen(conn, pid, nur_menschen=True)
    assert "zeitarbeit" not in dict(vorher), "Claudes Aussortierung ist kein Urteil des Menschen"
    tc.post("/api/stellen/grenzfaelle/bestaetigen", json={"hashes": [h]})
    nachher, _ = ag.gruende_zaehlen(conn, pid, nur_menschen=True)
    assert dict(nachher).get("zeitarbeit") == 1
    assert ki_lernen.entscheidungsklasse(_zeile(db, h)) == "passt_nicht"


def test_zurueckholen_lernt_umgekehrt(umgebung):
    tc, db = umgebung
    from bewerbungs_assistent.services import ki_lernen
    h = _stelle(db, 1)
    assert tc.post("/api/jobs/restore", json={"hash": h}).status_code == 200
    z = _zeile(db, h)
    assert z["is_active"] == 1 and z["entschieden_von"] == "mensch"
    assert ki_lernen.entscheidungsklasse(z) == "passt"


def test_alle_bestaetigen_leert_die_liste_und_ueberspringt_was_keiner_ist(umgebung):
    tc, db = umgebung
    a, b, c = _stelle(db, 1), _stelle(db, 2, grund="zu_weit_entfernt"), _stelle(db, 3, grund="befristet")
    fach = _stelle(db, 4, grund="falsches_fachgebiet")
    r = tc.post("/api/stellen/grenzfaelle/bestaetigen", json={"hashes": [a, b, c, fach, a, "gibtsnicht"]})
    erg = r.json()
    assert sorted(erg["bestaetigt"]) == sorted([a, b, c])
    assert {u["hash"]: u["warum"] for u in erg["uebersprungen"]} == {fach: "kein_grenzfall", "gibtsnicht": "nicht_gefunden"}
    assert erg["uebersicht"]["grenzfaelle_anzahl"] == 0
    assert _zeile(db, fach)["dismissed_by"] == "claude", "kein Grenzfall: nichts geaendert"
    # zweiter Klick: schon bestaetigt, nichts passiert
    zweit = tc.post("/api/stellen/grenzfaelle/bestaetigen", json={"hashes": [a]}).json()
    assert zweit["bestaetigt"] == [] and zweit["uebersprungen"] == [{"hash": a, "warum": "kein_grenzfall"}]
    assert _zeile(db, a)["dismiss_note"].count("bestätigt") == 1


@pytest.mark.parametrize("koerper", [None, {}, {"hashes": []}, {"hashes": "abc"}, {"hashes": [1]}])
def test_ungueltige_anfrage_wird_abgewiesen(umgebung, koerper):
    tc, _ = umgebung
    r = tc.post("/api/stellen/grenzfaelle/bestaetigen", json=koerper)
    assert r.status_code == 400


# ══ stelle_einordnen(auf_ansage=True) ═══════════════════════════════

def _mcp(db):
    from fastmcp import FastMCP
    from bewerbungs_assistent.tools import jobs, mit_katalog
    mcp = FastMCP("PBP #1483")
    jobs.register(mit_katalog(mcp, db), db, logging.getLogger("test.1483"))
    return mcp


def _call(mcp, name, args):
    async def _run():
        tool = await mcp.get_tool(name)
        res = await tool.run(args)
        return getattr(res, "structured_content", res)
    erg = asyncio.run(_run())
    return erg["result"] if isinstance(erg, dict) and set(erg) == {"result"} else erg


def test_ohne_ansage_bleibt_es_claude_mit_ansage_ich(umgebung):
    _, db = umgebung
    mcp = _mcp(db)
    claude = _stelle(db, 1, urteil="", grund="")
    mensch = _stelle(db, 2, urteil="", grund="")
    e1 = _call(mcp, "stelle_einordnen", {"job_hash": claude, "bewertung": "passt_nicht", "gruende": ["falsches_system"]})
    e2 = _call(mcp, "stelle_einordnen", {"job_hash": mensch, "bewertung": "passt_nicht", "gruende": ["falsches_system"],
                                        "auf_ansage": True})
    assert e1["herkunft"] == "claude" and _zeile(db, claude)["dismissed_by"] == "claude"
    assert e2["herkunft"] == "ich" and _zeile(db, mensch)["dismissed_by"] == "ich"
    assert _zeile(db, mensch)["entschieden_von"] == "mensch"


def test_ansage_an_claudes_aussortierung_bestaetigt_ohne_doppelt_zu_zaehlen(umgebung):
    """Der Fall aus dem Issue: nach einer Einzelbewertung sagt der Mensch "ja, raus" zu einer schon aussortierten Stelle."""
    _, db = umgebung
    mcp = _mcp(db)
    h = _stelle(db, 1)
    zaehler_vorher = dict(db.get_setting("dismiss_counts", {}))
    erg = _call(mcp, "stelle_einordnen", {"job_hash": h, "bewertung": "passt_nicht", "gruende": ["zeitarbeit"],
                                         "auf_ansage": True})
    assert erg["status"] == "bestaetigt" and erg["herkunft"] == "ich"
    z = _zeile(db, h)
    assert z["dismissed_by"] == "ich" and z["is_active"] == 0 and z["dismiss_reason"] == "zeitarbeit"
    assert db.get_setting("dismiss_counts", {}) == zaehler_vorher


def test_das_werkzeug_kennt_auf_ansage_mit_vorgabe_false(umgebung):
    _, db = umgebung
    mcp = _mcp(db)

    async def _schema():
        return (await mcp.get_tool("stelle_einordnen")).parameters
    schema = asyncio.run(_schema())
    assert schema["properties"]["auf_ansage"]["default"] is False


# ══ Dashboard-Bereich ═══════════════════════════════════════════════

def test_grenzfaelle_sind_ein_eigener_abschaltbarer_bereich():
    from bewerbungs_assistent.services import dashboard_bereiche as b
    eintrag = b.bereich("grenzfaelle")
    assert eintrag and not eintrag.get("fest"), "ein- und ausschaltbar"
    assert eintrag["standard_sichtbar"] and eintrag["standard_offen"]
    ids = [x["id"] for x in b.standard()]
    assert ids.index("grenzfaelle") == ids.index("offen") + 1


def test_bestandsnutzer_bekommen_den_bereich_hinter_offen(umgebung):
    _, db = umgebung
    from bewerbungs_assistent.services import dashboard_bereiche as b
    alt = [e for e in b.standard() if e["id"] != "grenzfaelle"]
    alt = [alt[-1]] + alt[:-1]  # eigene Reihenfolge: recap ganz oben
    db.set_profile_setting(b.EINSTELLUNG, alt)
    ids = [x["id"] for x in b.zustand(db)]
    assert ids.index("grenzfaelle") == ids.index("offen") + 1
    assert ids[0] == "recap", "die eigene Reihenfolge bleibt"


def test_abschalten_und_einklappen_bleiben_gespeichert(umgebung):
    tc, db = umgebung
    zustand = tc.get("/api/dashboard/bereiche").json()["bereiche"]
    neu = [dict(e, sichtbar=False, offen=False) if e["id"] == "grenzfaelle" else e for e in zustand]
    assert tc.put("/api/dashboard/bereiche", json={"bereiche": neu}).status_code == 200
    gelesen = {e["id"]: e for e in tc.get("/api/dashboard/bereiche").json()["bereiche"]}
    assert gelesen["grenzfaelle"]["sichtbar"] is False and gelesen["grenzfaelle"]["offen"] is False


# ══ Nachtrag: kein "Widerspruch" nach der Entscheidung des Menschen (#1483, Frage 2) ══

def _widerspruch(db, h):
    from bewerbungs_assistent.services.aussortier_protokoll import widerspruch
    job = db.get_job(h)
    assert job is not None
    return widerspruch(job)


def test_bestaetigter_grenzfall_ist_kein_widerspruch_mehr(umgebung):
    tc, db = umgebung
    h = _stelle(db, 60)
    assert _widerspruch(db, h) is not None, "vor der Bestaetigung zeigt PBP den Widerspruch (Gegenrichtung)"
    assert tc.post("/api/stellen/grenzfaelle/bestaetigen", json={"hashes": [h]}).status_code == 200
    assert _widerspruch(db, h) is None, "passt fachlich, scheitert an einer Grenze - vom Menschen bestaetigt"


def test_mensch_mit_fachlichem_grund_bleibt_ein_widerspruch(umgebung):
    _, db = umgebung
    h = _stelle(db, 61, grund="falsches_system", herkunft="ich", notiz="Anderes System.")
    w = _widerspruch(db, h)
    assert w is not None and "falsches_system" in w["grund"], "ein fachlicher Grund neben BEDINGT bleibt ein Widerspruch"


def test_mensch_mit_hartem_und_fachlichem_grund_bleibt_ein_widerspruch(umgebung):
    _, db = umgebung
    h = _stelle(db, 62, grund=["zeitarbeit", "falsches_fachgebiet"], herkunft="ich")
    assert _widerspruch(db, h) is not None, "nur wenn JEDER Grund eine harte Grenze ist"


def test_claude_an_der_grenze_bleibt_ein_widerspruch_bis_der_mensch_entscheidet(umgebung):
    _, db = umgebung
    for nr, grund in enumerate(sorted(__import__(
            "bewerbungs_assistent.services.browser_uebernahme", fromlist=["x"]).HARTE_GRUENDE), start=63):
        h = _stelle(db, nr, grund=grund)
        assert _widerspruch(db, h) is not None, grund
        h2 = _stelle(db, nr + 20, grund=grund, herkunft="ich")
        assert _widerspruch(db, h2) is None, grund


def test_fit_analyse_und_protokoll_lesen_dieselbe_regel(umgebung):
    tc, db = umgebung
    h = _stelle(db, 90)
    tc.post("/api/stellen/grenzfaelle/bestaetigen", json={"hashes": [h]})
    from bewerbungs_assistent.services import aussortier_protokoll as ap
    zeilen = [z for z in ap.eintraege(db, zeitfenster="alle")["eintraege"] if z["hash"] == h]
    assert zeilen, "die Stelle steht im Protokoll"
    assert all("widerspruch" not in z for z in zeilen)
    erg = _call(_mcp(db), "fit_analyse", {"job_hash": h})
    assert "widerspruch_aussortiert" not in erg, erg.get("widerspruch_aussortiert")
