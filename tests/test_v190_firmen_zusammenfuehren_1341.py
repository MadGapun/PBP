"""Firmen zusammenführen verliert keine Angaben (#1341).

Vorher blieben nur Branche, Standorte und Notizen des Ziels; die der Quelle waren ohne Hinweis weg. Jetzt: leere Felder des
Ziels werden gefüllt, Standorte vereinigt, Notizen mit Herkunft angehängt; bei Widerspruch gewinnt das Ziel, und die Angabe
der Quelle landet in den Notizen. Die Vorschau nennt jeden Widerspruch. Alle Namen sind Platzhalter, Wegwerf-Datenbank.
"""
import asyncio
import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from bewerbungs_assistent.services import firmen_stamm as fs  # noqa: E402


@pytest.fixture
def db(tmp_db, tmp_path):
    assert str(tmp_path) in str(tmp_db.db_path), f"DB nicht isoliert: {tmp_db.db_path}"
    tmp_db.save_profile({"name": "Erika Beispiel"})
    return tmp_db


def test_leere_felder_des_ziels_werden_aus_der_quelle_gefuellt(db):
    ziel = fs.firma_anlegen(db, "Neu GmbH")["firma"]
    quelle = fs.firma_anlegen(db, "Alt AG", branche="Maschinenbau", standorte="Musterstadt", notizen="Kantine gut")["firma"]
    r = fs.zusammenfuehren(db, ziel["id"], quelle["id"])
    assert r["status"] == "zusammengefuehrt"
    f = fs.firma_laden(db, ziel["id"])
    assert f["branche"] == "Maschinenbau"
    assert f["standorte"] == "Musterstadt"
    assert "Kantine gut" in f["notizen"] and "Alt AG" in f["notizen"], "Notiz mit Herkunft"


def test_standorte_werden_vereinigt_notizen_angehaengt(db):
    ziel = fs.firma_anlegen(db, "Neu GmbH", standorte="Musterstadt, Beispielort", notizen="Ansprechpartner freundlich")["firma"]
    quelle = fs.firma_anlegen(db, "Alt AG", standorte="beispielort; Nebenstadt", notizen="Parkplatz knapp")["firma"]
    fs.zusammenfuehren(db, ziel["id"], quelle["id"])
    f = fs.firma_laden(db, ziel["id"])
    assert f["standorte"] == "Musterstadt, Beispielort, Nebenstadt", "vereinigt, ohne Doppel"
    assert f["notizen"].startswith("Ansprechpartner freundlich")
    assert "Parkplatz knapp" in f["notizen"]


def test_widerspruch_ziel_gewinnt_quelle_bleibt_in_den_notizen(db):
    ziel = fs.firma_anlegen(db, "Neu GmbH", branche="Handel")["firma"]
    quelle = fs.firma_anlegen(db, "Alt AG", branche="Logistik")["firma"]
    v = fs.zusammenfuehren_vorschau(db, ziel["id"], quelle["id"])
    assert v["status"] == "bestaetigung_noetig"
    assert [w["feld"] for w in v["widersprueche"]] == ["branche"]
    assert "Logistik" in v["text"] and "Handel" in v["text"]
    assert fs.firma_laden(db, quelle["id"]) is not None, "die Vorschau schreibt nichts"
    fs.zusammenfuehren(db, ziel["id"], quelle["id"])
    f = fs.firma_laden(db, ziel["id"])
    assert f["branche"] == "Handel"
    assert "Logistik" in f["notizen"], "die Angabe der Quelle geht nicht verloren"


def test_widerspruch_mutterfirma_wird_genannt(db):
    m1 = fs.firma_anlegen(db, "Konzern Eins")["firma"]
    m2 = fs.firma_anlegen(db, "Konzern Zwei")["firma"]
    ziel = fs.firma_anlegen(db, "Neu GmbH", mutterfirma_id=m1["id"])["firma"]
    quelle = fs.firma_anlegen(db, "Alt AG", mutterfirma_id=m2["id"])["firma"]
    v = fs.zusammenfuehren_vorschau(db, ziel["id"], quelle["id"])
    assert [w["feld"] for w in v["widersprueche"]] == ["mutterfirma"]
    assert "Konzern Zwei" in v["text"]
    fs.zusammenfuehren(db, ziel["id"], quelle["id"])
    f = fs.firma_laden(db, ziel["id"])
    assert f["mutterfirma"]["id"] == m1["id"] and "Konzern Zwei" in f["notizen"]


def test_ohne_widerspruch_sagt_die_vorschau_das(db):
    ziel = fs.firma_anlegen(db, "Neu GmbH", branche="Handel")["firma"]
    quelle = fs.firma_anlegen(db, "Alt AG", branche="handel")["firma"]
    v = fs.zusammenfuehren_vorschau(db, ziel["id"], quelle["id"])
    assert v["widersprueche"] == [] and "keine widersprüchlichen" in v["text"]


def test_lange_notizen_werden_beim_naechsten_speichern_nicht_abgeschnitten(db):
    lang = "x" * 3500
    ziel = fs.firma_anlegen(db, "Neu GmbH", notizen=lang)["firma"]
    quelle = fs.firma_anlegen(db, "Alt AG", notizen="y" * 3500)["firma"]
    fs.zusammenfuehren(db, ziel["id"], quelle["id"])
    f = fs.firma_laden(db, ziel["id"])
    gespeichert = fs.firma_bearbeiten(db, ziel["id"], notizen=f["notizen"])["firma"]
    assert gespeichert["notizen"].count("y") == 3500


def test_werkzeug_vorschau_nennt_widersprueche(db):
    from fastmcp import FastMCP
    from bewerbungs_assistent.tools import register_all
    mcp = FastMCP("firmen-test")
    register_all(mcp, db, logging.getLogger("firmen-test"))
    ziel = fs.firma_anlegen(db, "Neu GmbH", branche="Handel")["firma"]
    quelle = fs.firma_anlegen(db, "Alt AG", branche="Logistik")["firma"]

    async def _run():
        tool = await mcp.get_tool("firmen_stamm_bearbeiten")
        res = await tool.run({"aktion": "zusammenfuehren", "firma_id": ziel["id"], "quelle_id": quelle["id"]})
        return res.structured_content
    r = asyncio.run(_run())
    assert r["status"] == "bestaetigung_noetig" and r["widersprueche"][0]["feld"] == "branche"
    assert "naechster_schritt" in r


def test_dashboard_vorschau_route_schreibt_nichts(db):
    import bewerbungs_assistent.dashboard as dash
    from fastapi.testclient import TestClient
    dash._db = db
    c = TestClient(dash.app)
    ziel = fs.firma_anlegen(db, "Neu GmbH", branche="Handel")["firma"]
    quelle = fs.firma_anlegen(db, "Alt AG", branche="Logistik", notizen="Notiz")["firma"]
    r = c.get(f"/api/firmen/{ziel['id']}/zusammenfuehren-vorschau", params={"quelle_id": quelle["id"]})
    assert r.status_code == 200
    d = r.json()
    assert d["widersprueche"] and "Notizen" in d["uebernommen"]
    assert fs.firma_laden(db, quelle["id"]) is not None
    assert c.get(f"/api/firmen/{ziel['id']}/zusammenfuehren-vorschau", params={"quelle_id": "fi_nix"}).status_code == 404
