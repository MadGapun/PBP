"""#1370: "Frag mich" und Elwosa kennen den naechsten Schritt — aus derselben
Fuehrung wie die Startseite (#1364), ohne eigene Stufenlogik."""
import re
from pathlib import Path

import pytest

from _fuehrung_lage import Umgebung
from bewerbungs_assistent.services import hilfe_ki, hilfe_suche

SRC = Path(__file__).resolve().parent.parent / "src" / "bewerbungs_assistent"


@pytest.fixture
def u():
    umg = Umgebung()
    yield umg
    umg.schliessen()


SCHRITTFRAGEN = ["Was soll ich als Nächstes tun?", "was soll ich als naechstes tun", "Was jetzt?", "und was jetz",
                 "Wie geht's weiter?", "wie gehts weiter", "Wie weiter?", "Was ist mein nächster Schritt?",
                 "naechster schritt", "Was kommt als nachstes?", "Wo fange ich an?", "Was soll ich tun?"]
WISSENSFRAGEN = ["Was bedeuten die Punkte?", "Was soll ich tun, wenn der Import scheitert?",
                 "Wie lege ich eine Bewerbung an?", "Wie geht der Import weiter?", "Was ist ein Suchprofil?",
                 "Wie exportiere ich den Lebenslauf?"]


@pytest.mark.parametrize("frage", SCHRITTFRAGEN)
def test_schrittfrage_wird_erkannt(frage):
    assert hilfe_suche.ist_schrittfrage(frage)


@pytest.mark.parametrize("frage", WISSENSFRAGEN)
def test_wissensfrage_bleibt_wissensfrage(frage):
    assert not hilfe_suche.ist_schrittfrage(frage)


def _frage(u, text):
    r = u.client.post("/api/hilfe/frage", json={"frage": text})
    assert r.status_code == 200, r.text
    return r.json()


def test_frag_mich_nennt_in_jeder_lage_den_schritt_der_startseite(u):
    u.db.save_profile({"name": "Erika Musterfrau"})
    gesehen = []
    for schritt in ("profil", "einrichten", "stellen"):
        if schritt == "einrichten":
            u.profil_voll(); u.suchbegriffe(); u.quellen("bundesagentur")
        elif schritt == "stellen":
            u.gesucht_vor(0); u.stellen(2)
        karte_start = u.fuehrung()
        gesehen.append(karte_start["stage"])
        antwort = _frage(u, "Was soll ich als Nächstes tun?")
        assert antwort["status"] == "gefunden" and antwort.get("schritt") is True
        karte = antwort["karten"][0]
        assert karte["stufe"] == karte_start["stage"], schritt
        assert karte["titel"].endswith(karte_start["headline"])
        # ein Knopf: oeffnen (Ansicht) oder Prompt fuer Claude
        assert karte["oeffnen"] or karte["prompt"], karte
        if karte_start["stage"] == "sichten":
            assert karte["oeffnen"] == {"art": "seite", "id": "stellen", "label": "Liste öffnen",
                                        "intent": {"pruefstand": "ungeprueft"}}
            assert karte["prompt"]["kopieren"] == "/stellen_abgleich"
    assert gesehen == ["profil_aufbauen", "jobsuche_erneuern", "sichten"]


def test_wissensfrage_kommt_weiter_aus_dem_hilfe_wissen(u):
    u.profil_voll()
    antwort = _frage(u, "Was bedeuten die Punkte?")
    assert not antwort.get("schritt")
    assert all(k["id"] != "naechster_schritt" for k in antwort["karten"])


def test_lage_fuer_die_lokale_ki_nur_stufe_und_zahlen():
    f = {"stage": "sichten", "label": "Sichten", "headline": "3 Stellen warten bei Musterfirma",
         "fakten": {"ungesichtet": 3, "zu_bewerben": 1, "faellig": 0}}
    text = hilfe_ki.lage_text(f)
    assert text == "Nächster Schritt: Sichten. nicht angesehene Stellen 3, Stellen zum Bewerben 1, fällige Nachfassungen 0."
    assert "Musterfirma" not in text      # keine Inhalte aus Stellen oder Bewerbungen
    prompt = hilfe_ki.prompt_bauen("Was ist dran?", [], text)
    assert "STAND DES MENSCHEN" in prompt and text in prompt
    assert "STAND DES MENSCHEN" not in hilfe_ki.prompt_bauen("Was ist dran?", [])
    assert hilfe_ki.lage_text(None) == ""


def _ohne_abkuehlung(monkeypatch):
    from bewerbungs_assistent.services import elwosa
    monkeypatch.setattr(elwosa, "is_in_cooldown", lambda db, seconds=90: False)


def _schritt_meldungen(db):
    return [r for r in db.connect().execute(
        "SELECT content FROM elwosa_messages WHERE trigger_kind='schritt_gewechselt'").fetchall()]


def test_elwosa_meldet_einen_abgeschlossenen_schritt_genau_einmal(u, monkeypatch):
    _ohne_abkuehlung(monkeypatch)
    u.profil_voll(); u.suchbegriffe(); u.quellen("bundesagentur"); u.gesucht_vor(0)
    hashes = u.stellen(2)
    assert u.fuehrung()["stage"] == "sichten"        # erster Stand: kein Wechsel
    assert _schritt_meldungen(u.db) == []
    for h in hashes:
        u.db.dismiss_job(h, "sonstiges")
    assert u.fuehrung()["stage"] == "im_fluss"
    meldungen = _schritt_meldungen(u.db)
    assert len(meldungen) == 1, meldungen
    u.fuehrung(); u.fuehrung()
    assert len(_schritt_meldungen(u.db)) == 1          # hoechstens einmal je Wechsel


def test_elwosa_schweigt_beim_rueckschritt(u, monkeypatch):
    _ohne_abkuehlung(monkeypatch)
    u.profil_voll(); u.suchbegriffe(); u.quellen("bundesagentur"); u.gesucht_vor(0)
    assert u.fuehrung()["stage"] == "im_fluss"
    u.stellen(2)                                       # neue Stellen: kein Schritt erledigt
    assert u.fuehrung()["stage"] == "sichten"
    u.nachfassung(-1)                                  # die Nachfassung geht vor, das Sichten ist nicht fertig
    assert u.fuehrung()["stage"] == "nachfassen"
    assert _schritt_meldungen(u.db) == []


def test_neue_linien_bestehen_den_validator_und_stehen_in_der_doku():
    from bewerbungs_assistent.services.elwosa import validate_tonfall, fill_template
    from bewerbungs_assistent.services.elwosa_lines import STATUS_LINES
    doku = (SRC.parent.parent / "docs" / "elwosa-character.md").read_text(encoding="utf-8")
    for zeile in STATUS_LINES["schritt_gewechselt"]:
        validate_tonfall(fill_template(zeile, {"title": "Bewerben"}))
        assert zeile in doku, zeile


def test_hilfe_und_elwosa_rechnen_keine_eigene_stufe():
    """Waechter: keine vierte Rechnung — Hilfe und Elwosa lesen die Fuehrung."""
    verboten = re.compile(r"\b(completeness|last_search_at|keywords_muss|get_active_jobs|"
                          r"get_pending_follow_ups|stufe_waehlen|get_search_status)\b")
    for datei in ("services/hilfe_suche.py", "services/hilfe_ki.py", "services/elwosa.py", "tools/elwosa.py"):
        text = (SRC / datei).read_text(encoding="utf-8")
        assert not verboten.search(text), (datei, verboten.search(text).group(0))
