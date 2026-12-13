"""#1472 und #1473 (Melder-Berichte vom 11. und 13.12.2026).

#1472: `stellenbeschreibung_nachladen` hielt Hinweisseiten mit HTTP 200 ("Schade... die Stellenanzeige wurde
deaktiviert") fuer lebende Anzeigen und speicherte den Hinweis als Beschreibung; ausserdem ersetzte es einen
guten Text ungeprueft durch einen Platzhalter oder den Kopf einer Seite.

#1473: Bis 1.8 schrieben Claudes Werkzeuge beim Aussortieren "ich". Der Altbestand bleibt gespeichert, wie er
ist; Eintraege aus Sammelaktionen tragen im Protokoll den Vermerk `herkunft_unsicher`. Das Nachladen ersetzt
den Grund einer schon aussortierten Stelle nicht mehr durch "veraltet_url".

Kein Netz: der Abruf laeuft gegen nachgebaute Antworten.
"""
from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bewerbungs_assistent.services import nachladen  # noqa: E402
from bewerbungs_assistent.services import aussortier_protokoll as protokoll  # noqa: E402

JOBWARE = ("<html><head><title>Jobware</title></head><body><main><h1>Schade...</h1>"
           "<p>...die aufgerufene Stellenanzeige wurde vom ausschreibenden Unternehmen bereits deaktiviert.</p>"
           "<p>Hier finden Sie weitere passende Stellen.</p></main></body></html>")
ANZEIGE = ("Ihre Aufgaben: Planung und Steuerung der Fertigung, Abstimmung mit Einkauf und Vertrieb. "
           "Ihr Profil: abgeschlossenes Studium, mehrjährige Erfahrung. ") * 40


class _Antwort:
    def __init__(self, text, url, status=200):
        self.text, self.url, self.status_code = text, url, status


class _Client:
    def __init__(self, antwort):
        self._a = antwort

    def get(self, url, timeout=None):
        return self._a


# ── #1472 Teil 1: Hinweisseiten mit HTTP 200 ─────────────────────────

@pytest.mark.parametrize("roh, text, adresse", [
    (JOBWARE, "Schade... ...die aufgerufene Stellenanzeige wurde vom ausschreibenden Unternehmen bereits "
              "deaktiviert. Hier finden Sie weitere passende Stellen.", "https://www.jobware.de/job/1"),
    ("<title>Job</title>", "Diese Stelle ist nicht mehr verfügbar. Sie wurde archiviert.", "https://join.com/x"),
    ("<title>This job is not available anymore - Workable</title>", "", "https://jobs.workable.com/view/1"),
    ("<title>Karriere</title>", "", "https://beispiel.softgarden.io/jobdb/public/jobposting/unavailable/123"),
    ("<title>Job</title>", "Diese Stellenanzeige ist nicht mehr verfügbar.", "https://www.stepstone.de/x"),
    ("<title>Konstrukteur (m/w/d) - No Longer Available</title>", "", "https://karriere.beispiel.de/x"),
])
def test_1472_hinweisseiten_werden_erkannt(roh, text, adresse):
    assert nachladen.hinweisseite(roh, text, adresse)


def test_1472_lange_anzeige_mit_aehnlichem_satz_lebt():
    """Ein Ablaufsatz in einer langen, lebenden Anzeige sortiert sie nicht aus."""
    text = ANZEIGE + " Diese Position is available ab sofort."
    assert not nachladen.hinweisseite("<title>Konstrukteur (m/w/d)</title>", text, "https://example.com/j")


def test_1472_beschreibung_holen_meldet_weg():
    befund = nachladen.beschreibung_holen(
        "https://www.jobware.de/job/1", _Client(_Antwort(JOBWARE, "https://www.jobware.de/job/1")))
    assert befund.status == nachladen.WEG
    assert befund.soll_aussortiert_werden
    assert befund.text == ""
    assert "nicht mehr ausgeschrieben" in befund.klartext()


def test_1472_lebende_anzeige_bleibt_gelesen():
    roh = f"<html><head><title>Konstrukteur</title></head><body><article>{ANZEIGE}</article></body></html>"
    befund = nachladen.beschreibung_holen("https://example.com/j", _Client(_Antwort(roh, "https://example.com/j")))
    assert befund.status == nachladen.GELESEN, befund


# ── #1472 Teil 2: kein Ersatz durch Seitenmuell ─────────────────────

def test_1472_platzhalter_ersetzt_keinen_text():
    neu = ("Sie sehen gerade einen Platzhalterinhalt von Spotify. Um auf den eigentlichen Inhalt "
           "zuzugreifen, klicken Sie auf die Schaltfläche unten.")
    assert nachladen.ersatz_pruefen("x" * 4726, neu)


def test_1472_seitenkopf_ersetzt_keinen_langen_text():
    assert nachladen.ersatz_pruefen("x" * 9040, "y" * 443)


def test_1472_erster_text_und_laengerer_text_gehen_durch():
    assert nachladen.ersatz_pruefen("", ANZEIGE) == ""
    assert nachladen.ersatz_pruefen("kurz", ANZEIGE) == ""
    assert nachladen.ersatz_pruefen("x" * 1200, ANZEIGE) == ""


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("BA_DATA_DIR", str(tmp_path))
    from bewerbungs_assistent.database import Database
    d = Database(db_path=tmp_path / "pbp.db")
    d.initialize()
    assert str(tmp_path) in str(d.db_path), f"DB nicht isoliert: {d.db_path}"
    d.save_profile({"name": "Beispiel Person"})
    yield d
    d.close()


def _stelle(db, h, beschreibung=ANZEIGE):
    db.save_jobs([{"hash": h, "title": "Konstrukteur (m/w/d)", "company": "Beispiel Werkzeugbau GmbH",
                   "url": f"https://example.com/stelle/{h}", "source": "manuell",
                   "description": beschreibung, "location": "Hamburg"}])
    return h


def test_1472_text_uebernehmen_behaelt_guten_text(db):
    h = _stelle(db, "h1472gut")
    vorher = db.get_job(h)["description"]
    erg = nachladen.text_uebernehmen(db, h, "Sie sehen gerade einen Platzhalterinhalt von Spotify.")
    assert erg["uebernommen"] is False and erg["befund"] == nachladen.LEBT_UNLESBAR
    assert db.get_job(h)["description"] == vorher


def test_1472_erzwingen_bleibt_moeglich(db):
    h = _stelle(db, "h1472kasten")
    erg = nachladen.text_uebernehmen(db, h, "Kurzer, gewollter Text. " * 5, erzwingen=True)
    assert erg["uebernommen"] is True


def _werkzeuge(db):
    from fastmcp import FastMCP
    from bewerbungs_assistent.tools import jobs, mit_katalog
    mcp = FastMCP("PBP #1472")
    katalog = mit_katalog(mcp, db)
    jobs.register(katalog, db, logging.getLogger("test.1472"))
    return mcp


def _call(mcp, name, args):
    async def _run():
        tool = await mcp.get_tool(name)
        res = await tool.run(args)
        return getattr(res, "structured_content", res)
    erg = asyncio.run(_run())
    return erg["result"] if isinstance(erg, dict) and set(erg) == {"result"} else erg


def test_1472_werkzeug_sortiert_hinweisseite_aus(db, monkeypatch):
    h = _stelle(db, "h1472weg")
    monkeypatch.setattr(nachladen, "beschreibung_holen", lambda url, client, **k: nachladen.Befund(
        status=nachladen.WEG, http_status=200, quelle="html", hinweisseite="Schade..."))
    erg = _call(_werkzeuge(db), "stellenbeschreibung_nachladen", {"stellen_hash": h})
    assert erg["status"] == "fehler" and erg.get("aussortiert") == "veraltet_url", erg
    job = db.get_job(h)
    assert not job["is_active"] and job["description"] == ANZEIGE


def test_1472_werkzeug_behaelt_text_bei_platzhalter(db, monkeypatch):
    h = _stelle(db, "h1472platz")
    platz = "Sie sehen gerade einen Platzhalterinhalt von Spotify. Bitte Cookies erlauben. " * 2
    monkeypatch.setattr(nachladen, "beschreibung_holen", lambda url, client, **k: nachladen.Befund(
        status=nachladen.GELESEN, text=platz, http_status=200, quelle="html"))
    erg = _call(_werkzeuge(db), "stellenbeschreibung_nachladen", {"stellen_hash": h})
    assert erg["befund"] == nachladen.LEBT_UNLESBAR and erg["beschreibung_bleibt"] is True, erg
    assert db.get_job(h)["description"] == ANZEIGE


# ── #1473: schon aussortiert -> Grund bleibt; Sammelaktionen ─────────

def test_1473_nachladen_ersetzt_grund_nicht(db, monkeypatch):
    h = _stelle(db, "h1473grund")
    db.dismiss_job(h, "sonstiges", herkunft="ich", notiz="passt nicht ins Team")
    monkeypatch.setattr(nachladen, "beschreibung_holen", lambda url, client, **k: nachladen.Befund(
        status=nachladen.WEG, http_status=410, quelle="html"))
    erg = _call(_werkzeuge(db), "stellenbeschreibung_nachladen", {"stellen_hash": h})
    assert erg.get("bereits_aussortiert") is True, erg
    job = db.get_job(h)
    assert job["dismiss_reason"] == "sonstiges"
    assert job["dismissed_by"] == "ich"


def _sammel_zeilen(sekunden, wer="ich"):
    return [{"hash": f"p:h{i}", "dismissed_by": wer, "dismiss_reason": "sonstiges",
             "dismissed_at": f"2026-11-07T10:00:{s:02d}+00:00"} for i, s in enumerate(sekunden)]


def test_1473_sammelaktion_wird_erkannt():
    zeilen = _sammel_zeilen([0, 1, 1, 2, 3, 4, 6])
    assert protokoll.sammelaktionen(zeilen) == {z["hash"] for z in zeilen}


def test_1473_einzelne_und_claude_sind_keine_sammelaktion():
    assert protokoll.sammelaktionen(_sammel_zeilen([0, 20, 40, 59])) == set()
    assert protokoll.sammelaktionen(_sammel_zeilen([0, 1, 2, 3, 4, 5], wer="claude")) == set()


def test_1473_protokoll_markiert_ohne_umzuschreiben(db):
    hashes = [_stelle(db, f"h1473s{i}") for i in range(6)]
    for h in hashes:
        db.dismiss_job(h, "zeitarbeit", herkunft="ich")
    einzel = _stelle(db, "h1473einzel")
    db.dismiss_job(einzel, "zeitarbeit", herkunft="ich")
    conn = db.connect()
    for i, h in enumerate(hashes):
        conn.execute("UPDATE jobs SET dismissed_at=? WHERE hash LIKE ?",
                     (f"2026-11-07T10:00:0{i}+00:00", f"%{h}"))
    conn.execute("UPDATE jobs SET dismissed_at=? WHERE hash LIKE ?",
                 ("2026-11-08T12:00:00+00:00", f"%{einzel}"))
    conn.commit()
    befund = protokoll.eintraege(db, zeitfenster="alle", limit=50)
    zeilen = {z["hash"]: z for z in befund["eintraege"]}
    assert befund["herkunft_unsicher"] == 6
    assert all(zeilen[h].get("herkunft_unsicher") for h in hashes)
    assert not zeilen[einzel].get("herkunft_unsicher")
    assert all(zeilen[h]["herkunft"] == "ich" for h in hashes)
