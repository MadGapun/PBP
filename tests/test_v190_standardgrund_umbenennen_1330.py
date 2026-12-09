"""#1330: ein umbenannter Standard-Ablehnungsgrund kam beim Start unter altem Namen zurueck.

Entscheidung des Inhabers (09.12.2026, Variante A): Standardgruende lassen sich
nicht umbenennen - weder ueber Claude noch ueber das Dashboard (eine Regel,
eine Funktion: `Database.rename_dismiss_reason`). Die Antwort nennt den Weg:
eigenen Grund anlegen, Standardgrund ausschalten.

Abnahme: ein Versuch ueber das Werkzeug, danach ein Neustart - genau ein
Eintrag des Standardgrunds, kein zweiter. Testdaten fiktiv.
"""
from __future__ import annotations

import importlib
import logging
import os

import pytest


class _FakeMCP:
    def __init__(self):
        self.tools = {}

    def tool(self, name=None, **_kwargs):
        def decorator(fn):
            self.tools[name or fn.__name__] = fn
            return fn
        return decorator


@pytest.fixture
def db(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent import database

    importlib.reload(database)
    datenbank = database.Database()
    datenbank.initialize()
    assert str(tmp_path) in str(datenbank.db_path), f"DB nicht isoliert: {datenbank.db_path}"
    datenbank.create_profile("Test", "test@example.com")
    try:
        yield datenbank
    finally:
        datenbank.close()
        os.environ.pop("BA_DATA_DIR", None)


def _werkzeug(db, name):
    from bewerbungs_assistent.tools.suche import register
    mcp = _FakeMCP()
    register(mcp, db, logging.getLogger("test"))
    return mcp.tools[name]


def _id(db, label):
    return next(r["id"] for r in db.get_dismiss_reasons() if r["label"] == label)


def _zeilen_zu(db, *labels):
    klein = [l.lower() for l in labels]
    return db.connect().execute(
        "SELECT label, is_custom, is_active FROM dismiss_reasons WHERE LOWER(label) IN (%s)"
        % ",".join("?" * len(klein)), klein).fetchall()


def test_werkzeug_lehnt_standardgrund_ab_und_neustart_doppelt_nicht(db):
    umbenennen = _werkzeug(db, "ablehnungsgrund_umbenennen")
    erg = umbenennen(grund_id=_id(db, "zu_junior"), neues_label="Zu wenig Erfahrung")
    assert "fehler" in erg, erg
    assert "Standardgrund" in erg["fehler"]
    # Der Weg steht in der Antwort.
    assert "ablehnungsgrund_anlegen" in erg.get("naechster_schritt", "")

    db.initialize()  # Neustart
    zeilen = _zeilen_zu(db, "zu_junior", "Zu wenig Erfahrung")
    assert [(z["label"], z["is_custom"]) for z in zeilen] == [("zu_junior", 0)], (
        "Nach dem Neustart steht der Standardgrund nicht genau einmal da.")


def test_auch_der_rest_weg_des_dashboards_lehnt_ab(db):
    """Eine Regel fuer Claude und Dashboard: die Sperre sitzt in der DB-Funktion."""
    with pytest.raises(ValueError, match="Standardgrund"):
        db.rename_dismiss_reason(_id(db, "befristet"), "Nur befristet")
    assert [z["label"] for z in _zeilen_zu(db, "befristet", "Nur befristet")] == ["befristet"]


def test_unveraendert_bleibt_erlaubt(db):
    """Derselbe Name ist kein Umbenennen (Idempotenz-Fall aus #663)."""
    erg = db.rename_dismiss_reason(_id(db, "duplikat"), "duplikat")
    assert erg["status"] == "unveraendert"


def test_eigener_grund_laesst_sich_weiter_umbenennen_und_zusammenfuehren(db):
    """Gegenrichtung: eigene Gruende bleiben frei, auch in einen Standardgrund hinein."""
    gid = db.add_dismiss_reason("Dublikat")
    assert db.rename_dismiss_reason(gid, "Doppelt gesehen")["status"] == "umbenannt"
    erg = db.rename_dismiss_reason(_id(db, "Doppelt gesehen"), "duplikat")
    assert erg["status"] == "zusammengefuehrt"
