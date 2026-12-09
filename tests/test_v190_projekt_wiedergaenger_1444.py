"""#1444: dasselbe Projekt ueber mehrere Vermittler - Verdacht, keine Entscheidung.

Lage aus dem Issue (Praxis-Fall, hier mit erfundenen Firmen): EIN Projekt
wird von vier Vermittlern umformuliert ausgeschrieben. Auf eine Fassung
laeuft schon eine Bewerbung. Jede weitere Fassung soll warnen ("gleiches
Projekt?"), mit Vorschlag `bereits_beworben` - aber nie still zusammenfuehren
oder aussortieren. Andere Rollen im selben Fachgebiet und andere Projekte
desselben Vermittlers (gleiche Textbausteine) duerfen NICHT anschlagen.

Nebenbefund: eine Stelle, die an ihrer EIGENEN Bewerbung haengt, warnte vor
einer anderen Bewerbung desselben Vermittlers (Firma gleich, Titel aehnlich,
Projekt anders).

Die Schwelle ist an synthetischen Texten gemessen
(`tests/projekt_texte_1444.py`), nie am echten Bestand. Datenbank isoliert.
"""
from __future__ import annotations

import os

import pytest

from bewerbungs_assistent import duplicate_detection as dd
from bewerbungs_assistent.services import bewerbungs_hinweis as bh

from projekt_texte_1444 import (ANDERE_ROLLEN, GLEICHER_VERMITTLER_ANDERES_PROJEKT,
                                PROJEKT_KOPIEN)

FIRMA = {
    "vermittler_a": "Vermittler West", "vermittler_b": "Vermittler Ost",
    "vermittler_c": "Vermittler Sued", "vermittler_d": "Vermittler Nord",
    "plm_support": "Vermittler West", "sap_mm": "Vermittler Ost",
    "teamcenter": "Vermittler Sued", "plm_greenfield_andere_firma": "Vermittler Nord",
    "a_netzwerk": "Vermittler West", "a_controlling": "Vermittler West",
}
TITEL = {
    "vermittler_a": "SAP PDM/PLM Berater (m/w/d)", "vermittler_b": "SAP PLM / PDM Consultant",
    "vermittler_c": "SAP PLM Experte", "vermittler_d": "SAP PDM/PLM Spezialist",
    "plm_support": "SAP PLM Support", "sap_mm": "SAP MM Berater",
    "teamcenter": "PLM Architekt Teamcenter", "plm_greenfield_andere_firma": "SAP PLM Berater",
    "a_netzwerk": "Netzwerkadministrator", "a_controlling": "SAP FI/CO Berater",
}
ALLE_TEXTE = {**PROJEKT_KOPIEN, **ANDERE_ROLLEN, **GLEICHER_VERMITTLER_ANDERES_PROJEKT}


@pytest.fixture
def db(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent.database import Database
    d = Database(db_path=tmp_path / "test.db")
    d.initialize()
    assert str(tmp_path) in str(d.db_path), f"DB nicht isoliert: {d.db_path}"
    d.save_profile({"name": "Test"})
    yield d
    d.close()
    os.environ.pop("BA_DATA_DIR", None)


def _stelle(name, hash_=None):
    return {"hash": hash_ or f"h_{name}", "title": TITEL[name], "company": FIRMA[name],
            "description": ALLE_TEXTE[name], "url": f"https://example.com/{name}",
            "location": "Hamburg", "source": "stepstone"}


def _bewerbung(name, *, status="beworben", id_=None):
    return {"id": id_ or f"app_{name}", "title": TITEL[name], "company": FIRMA[name],
            "status": status, "applied_at": "2026-11-20",
            "description_snapshot": ALLE_TEXTE[name]}


# ------------------------------------------------ Erkennung (reine Funktion)

@pytest.mark.parametrize("beworben", sorted(PROJEKT_KOPIEN))
@pytest.mark.parametrize("neu", sorted(PROJEKT_KOPIEN))
def test_jede_fassung_des_projekts_erkennt_jede_andere(beworben, neu):
    if beworben == neu:
        return
    kandidaten = [_bewerbung(beworben)] + [_bewerbung(n) for n in GLEICHER_VERMITTLER_ANDERES_PROJEKT]
    treffer = dd.find_projekt_wiedergaenger(FIRMA[neu], ALLE_TEXTE[neu], kandidaten)
    assert treffer, (beworben, neu)
    assert treffer["kandidat"]["id"] == f"app_{beworben}"
    assert treffer["aehnlichkeit"] >= dd.PROJEKT_SCHWELLE_ECKDATEN


@pytest.mark.parametrize("andere", sorted(ANDERE_ROLLEN) + sorted(GLEICHER_VERMITTLER_ANDERES_PROJEKT))
def test_andere_rollen_schlagen_nicht_an(andere):
    """Selbes Fachgebiet, andere Rolle - oder selber Vermittler, anderes Projekt."""
    kandidaten = [_bewerbung(n) for n in PROJEKT_KOPIEN]
    # dazu die Geschwister desselben Vermittlers, damit dessen Textbausteine erkannt werden
    kandidaten += [_bewerbung(n) for n in ALLE_TEXTE if n != andere and n not in PROJEKT_KOPIEN]
    assert dd.find_projekt_wiedergaenger(FIRMA[andere], ALLE_TEXTE[andere], kandidaten) is None


def test_dieselbe_firma_ist_nicht_dieser_vergleich():
    """Gleiche Firma ist `find_inhalt_repost` (#1444 vergleicht ueber Firmen hinweg)."""
    a = _bewerbung("vermittler_a")
    assert dd.find_projekt_wiedergaenger(FIRMA["vermittler_a"], ALLE_TEXTE["vermittler_b"], [a]) is None


def test_kurzer_text_entscheidet_nichts():
    assert dd.find_projekt_wiedergaenger("Musterfirma", "SAP PLM Berater gesucht.",
                                         [_bewerbung("vermittler_a")]) is None


def test_gegenprobe_schwelle_traegt_die_erkennung(monkeypatch):
    """Gegenprobe: mit einer unerreichbaren Schwelle bleibt die Erkennung stumm."""
    monkeypatch.setattr(dd, "PROJEKT_SCHWELLE", 1.01)
    monkeypatch.setattr(dd, "PROJEKT_SCHWELLE_ECKDATEN", 1.01)
    assert dd.find_projekt_wiedergaenger(FIRMA["vermittler_b"], ALLE_TEXTE["vermittler_b"],
                                         [_bewerbung("vermittler_a")]) is None


# ------------------------------------------------ Hinweis an der Stelle

def test_hinweis_nennt_bewerbung_vermittler_und_grund(db):
    aid = db.add_application(_bewerbung("vermittler_a"))
    db.save_jobs([_stelle("vermittler_c")])
    job = db.get_job("h_vermittler_c")
    hinweis = bh.fuer_stelle(job, db.get_applications(), db=db)
    assert hinweis and hinweis["art"] == bh.GLEICHES_PROJEKT
    assert hinweis["bewerbung_id_voll"] == aid
    assert hinweis["sicher"] is False                      # ein Verdacht
    assert hinweis["vorschlag_grund"] == "bereits_beworben"
    from bewerbungs_assistent.services.ablehnungsgruende import STANDARD_GRUENDE
    assert hinweis["vorschlag_grund"] in STANDARD_GRUENDE  # nur Gruende aus der Liste (#663)
    assert "Vermittler West" in hinweis["warnung"]
    assert "d:30.11.2026" in hinweis["gleiche_eckdaten"]
    # nichts wird geschrieben: die Stelle bleibt aktiv, keine Zusammenfuehrung
    assert db.get_job("h_vermittler_c")["is_active"]
    assert {j["hash"].split(":")[-1] for j in db.get_active_jobs()} >= {"h_vermittler_c"}


def test_abgeschlossene_bewerbung_warnt_nicht_als_gleiches_projekt(db):
    db.add_application(_bewerbung("vermittler_a", status="abgelehnt"))
    db.save_jobs([_stelle("vermittler_b")])
    hinweis = bh.fuer_stelle(db.get_job("h_vermittler_b"), db.get_applications(), db=db)
    assert not hinweis or hinweis["art"] != bh.GLEICHES_PROJEKT


def test_liste_und_dashboard_zeigen_denselben_hinweis(db):
    """anreichern (Dashboard) und fuer_stelle (Werkzeuge) - eine Antwort."""
    db.add_application(_bewerbung("vermittler_a"))
    db.save_jobs([_stelle("vermittler_d"), _stelle("sap_mm")])
    jobs = db.get_active_jobs()
    assert bh.anreichern(db, jobs) == 1
    mit = [j for j in jobs if j.get("repost_details")]
    assert len(mit) == 1 and mit[0]["hash"].endswith("h_vermittler_d")
    assert mit[0]["repost_details"]["art"] == bh.GLEICHES_PROJEKT


def test_text_aus_verknuepfter_stelle_wenn_kein_schnappschuss(db):
    db.save_jobs([_stelle("vermittler_a")])
    daten = _bewerbung("vermittler_a")
    daten.pop("description_snapshot")
    daten["job_hash"] = "h_vermittler_a"
    db.add_application(daten)
    db.save_jobs([_stelle("vermittler_b")])
    hinweis = bh.fuer_stelle(db.get_job("h_vermittler_b"), db.get_applications(), db=db)
    assert hinweis and hinweis["art"] == bh.GLEICHES_PROJEKT


# ------------------------------------------------ Nebenbefund: eigene Bewerbung

def test_eigene_bewerbung_warnt_nicht_vor_anderem_projekt_desselben_vermittlers(db):
    """Stelle mit eigener Bewerbung; dieselbe Firma hat eine zweite Bewerbung mit aehnlichem Titel, anderem Projekt."""
    stelle = _stelle("vermittler_a")
    stelle["title"] = "SAP Berater (m/w/d)"
    db.save_jobs([stelle])
    eigene = _bewerbung("vermittler_a")
    eigene["title"] = "SAP Berater (m/w/d)"
    eigene["job_hash"] = "h_vermittler_a"
    db.add_application(eigene)
    andere = _bewerbung("a_controlling")
    andere["title"] = "SAP Berater (m/w/d)"
    db.add_application(andere)
    hinweis = bh.fuer_stelle(db.get_job("h_vermittler_a"), db.get_applications(), db=db)
    assert hinweis is None, hinweis


def test_gegenprobe_ohne_eigene_bewerbung_bleibt_der_titel_verdacht(db):
    """Gegenprobe zum Nebenbefund: ohne eigene Bewerbung warnt Firma+Titel wie bisher."""
    stelle = _stelle("vermittler_a")
    stelle["title"] = "SAP Berater (m/w/d)"
    db.save_jobs([stelle])
    andere = _bewerbung("a_controlling")
    andere["title"] = "SAP Berater (m/w/d)"
    db.add_application(andere)
    hinweis = bh.fuer_stelle(db.get_job("h_vermittler_a"), db.get_applications(), db=db)
    assert hinweis and hinweis["art"] == bh.WIEDERHOLUNG


def test_eigene_bewerbung_ueber_verknuepfungstabelle(db):
    db.save_jobs([_stelle("vermittler_b")])
    aid = db.add_application(_bewerbung("vermittler_b"))
    db.link_application_to_job(aid, "h_vermittler_b")
    job = db.get_job("h_vermittler_b")
    assert aid in bh.eigene_bewerbungen(job, db.get_applications(), db)
    # die eigene Bewerbung (gleicher Text) ist kein "gleiches Projekt"
    assert bh.fuer_stelle(job, db.get_applications(), db=db) is None


def test_automatik_sortiert_auf_verdacht_nichts_aus(db):
    """PBP raet nicht: der Projekt-Verdacht ist keine Wiederholung fuer die Automatik."""
    db.add_application(_bewerbung("vermittler_a"))
    job = _stelle("vermittler_b")
    assert not bh.ist_wiederholung(job, db.get_applications())


# ------------------------------------------------ Warnung beim Anlegen

def _werkzeug(db, name):
    import asyncio
    import logging

    from fastmcp import FastMCP

    from bewerbungs_assistent.tools import register_all
    mcp = FastMCP("PBP Test")
    register_all(mcp, db, logging.getLogger("t"))

    def aufrufen(**kwargs):
        async def _run():
            tool = await mcp.get_tool(name)
            res = await tool.run(kwargs)
            return getattr(res, "structured_content", res)
        return asyncio.run(_run())
    return aufrufen


def test_anlegen_warnt_vor_gleichem_projekt_und_legt_trotzdem_an(db):
    db.add_application(_bewerbung("vermittler_a"))
    res = _werkzeug(db, "stelle_manuell_anlegen")(
        titel=TITEL["vermittler_b"], firma=FIRMA["vermittler_b"], ort="Hamburg",
        url="https://example.com/neu1444", beschreibung=ALLE_TEXTE["vermittler_b"])
    assert res["status"] == "angelegt", "gemeldet, nicht geblockt"
    pb = res["projekt_bewerbung"]
    assert pb["vorschlag_grund"] == "bereits_beworben"
    assert pb["vermittler"] == "Vermittler West"
    assert res["warnung"] == "projekt_bewerbung"


def test_anlegen_anderer_rolle_ohne_projekt_warnung(db):
    db.add_application(_bewerbung("vermittler_a"))
    res = _werkzeug(db, "stelle_manuell_anlegen")(
        titel=TITEL["sap_mm"], firma=FIRMA["sap_mm"], ort="Hamburg",
        url="https://example.com/neu1444b", beschreibung=ALLE_TEXTE["sap_mm"])
    assert res["status"] == "angelegt"
    assert "projekt_bewerbung" not in res
