"""#1364: EINE Rechnung fuer den naechsten Schritt — Karte, Banner und
profil_status nennen in jeder Lage dieselbe Stufe."""
import json
import re
import subprocess
from pathlib import Path

import pytest

from _fuehrung_lage import Umgebung
from bewerbungs_assistent.services import workspace_service as ws

WURZEL = Path(__file__).resolve().parent.parent
SRC = WURZEL / "src" / "bewerbungs_assistent"
FRONTEND = WURZEL / "frontend" / "src"


@pytest.fixture
def u():
    umg = Umgebung()
    yield umg
    umg.schliessen()


# ── Die Reihenfolge als Tabelle (Gegenprobe: jede Bedingung einmal ausbauen) ──

GRUND = {"has_profile": True, "completeness": 100, "suchbegriffe": True, "quellen_aktiv": 2,
         "such_status": "aktuell", "browser_offen": [], "ungesichtet": 0, "gesichtet": 0,
         "zu_bewerben": 0, "faellig": 0, "ueberfaellig": 0}

LAGEN = [
    ({"has_profile": False}, "onboarding"),
    ({"completeness": 40}, "profil_aufbauen"),
    ({"ueberfaellig": 1, "faellig": 1, "ungesichtet": 5}, "nachfassen"),
    ({"suchbegriffe": False}, "suchbegriffe"),
    ({"quellen_aktiv": 0}, "quellen_aktivieren"),
    ({"such_status": "nie"}, "jobsuche_erneuern"),
    ({"such_status": "dringend", "ungesichtet": 3}, "jobsuche_erneuern"),
    ({"browser_offen": ["StepStone"], "ungesichtet": 3}, "browser_quellen"),
    ({"such_status": "veraltet", "ungesichtet": 3}, "sichten"),
    ({"gesichtet": 2}, "bewerten"),
    ({"zu_bewerben": 1}, "bewerben"),
    ({"faellig": 1}, "nachfassen"),
    ({}, "im_fluss"),
    ({"such_status": "veraltet"}, "im_fluss"),
]


@pytest.mark.parametrize("aenderung,erwartet", LAGEN)
def test_stufe_je_lage(aenderung, erwartet):
    assert ws.stufe_waehlen({**GRUND, **aenderung}) == erwartet


def test_unbekannte_suchbegriffe_entscheiden_nichts():
    """Unbekannt ist ein eigener Zustand — kein "fehlt"."""
    assert ws.stufe_waehlen({**GRUND, "suchbegriffe": None}) == "im_fluss"


@pytest.mark.parametrize("stufe", sorted(ws.READINESS_STUFEN))
def test_jede_stufe_hat_hauptknopf_und_satz_fuer_claude(stufe):
    f = {**GRUND, "fehlt": ["Adresse"], "browser_offen": ["StepStone"], "ungesichtet": 3, "neu": 1,
         "gesichtet": 2, "zu_bewerben": 1, "faellig": 2, "such_tage": 9}
    erg = ws.fuehrung_bauen(dict(f, **{"has_profile": stufe != "onboarding"}), browser_prompt="Auftrag")
    katalog = ws.readiness_stufe(stufe)
    # Kein Platzhalter bleibt stehen, jeder Katalogtext ist fuellbar.
    for feld in ("headline", "description", "claude"):
        text = ws._fuellen(katalog[feld], ws._bausteine(f))
        assert "{" not in text and "}" not in text, (stufe, feld, text)
    assert katalog["wege"], stufe
    assert katalog["wege"][0]["label"]
    assert erg["claude_text"]


def test_zwei_wege_und_ein_hauptknopf_fuer_die_suche():
    erg = ws.fuehrung_bauen({**GRUND, "such_status": "dringend", "such_tage": 9})
    assert erg["stage"] == "jobsuche_erneuern"
    assert [w["art"] for w in erg["wege"]] == ["jobsuche", "prompt"]
    assert erg["headline"] == "Letzte Jobsuche vor 9 Tagen"
    assert "Die letzte Suche war vor 9 Tagen." in erg["claude_text"]


def test_zwei_stufen_fuer_die_alte_suche():
    """Ab einem Tag ein ruhiger Hinweis, ab sieben Tagen der Hauptknopf (Empfehlung aus #1364)."""
    from bewerbungs_assistent.services.search_service import (
        SUCHE_DRINGEND_NACH_TAGEN, SUCHE_RUHIG_AB_TAGEN, get_search_status)
    from datetime import datetime, timedelta
    jetzt = datetime(2026, 12, 8, 12, 0)
    assert (SUCHE_RUHIG_AB_TAGEN, SUCHE_DRINGEND_NACH_TAGEN) == (1, 7)
    for tage, status, hinweis in ((0, "aktuell", None), (1, "veraltet", "ruhig"), (6, "veraltet", "ruhig"),
                                  (7, "dringend", "dringend")):
        st = get_search_status((jetzt - timedelta(days=tage)).isoformat(), now=jetzt)
        assert st["status"] == status
        erg = ws.fuehrung_bauen({**GRUND, "such_status": st["status"], "such_tage": st["days_ago"]})
        assert erg["suche_hinweis"] == hinweis, tage
    ruhig = ws.fuehrung_bauen({**GRUND, "such_status": "veraltet", "such_tage": 2})
    such = [k for k in ruhig["kette"] if k["id"] == "suchen"][0]
    assert "neue Stellen könnten da sein" in such["text"]


# ── Waechter: eine Grenze, keine Rechnung im Frontend, kein toter Endpunkt ──

def test_genau_eine_konstante_fuer_die_alte_suche():
    treffer = []
    for pfad in SRC.rglob("*.py"):
        text = pfad.read_text(encoding="utf-8-sig", errors="replace")
        for m in re.finditer(r"^\s*SUCHE_(DRINGEND_NACH|RUHIG_AB)_TAGEN\s*=", text, re.M):
            treffer.append(f"{pfad.name}:{m.group(0).strip()}")
    assert sorted(t.split(":")[0] for t in treffer) == ["search_service.py", "search_service.py"], treffer


def test_das_frontend_fuehrt_keine_eigene_grenze():
    funde = []
    for pfad in list(FRONTEND.rglob("*.js")) + list(FRONTEND.rglob("*.jsx")):
        if pfad.name.endswith(".test.mjs"):
            continue
        text = pfad.read_text(encoding="utf-8-sig", errors="replace")
        if re.search(r"SUCHE_\w*TAGEN|sucheStatus\s*===\s*\"dringend\"", text):
            funde.append(pfad.name)
    assert not funde, funde
    zone = (FRONTEND / "lib" / "hinweisZone.js").read_text(encoding="utf-8-sig")
    assert "lage.fuehrung" in zone


def test_kein_toter_endpunkt(u):
    assert not hasattr(u.db, "get_next_steps")
    karte = u.fuehrung()
    antwort = u.client.get("/api/next-steps").json()
    assert antwort["readiness"]["stage"] == karte["stage"]


# ── Ende zu Ende: Karte, Banner, profil_status ──

NODE = r"""
import { hinweisFuer } from "%s";
const lagen = %s;
const out = lagen.map((f) => {
  const h = hinweisFuer({ seite: "dashboard", verbunden: true, hatProfil: true, quellenAktiv: 3, fuehrung: f });
  return h && h.id === "suche" ? "jobsuche_erneuern" : null;
});
console.log(JSON.stringify(out));
"""


def _banner(fuehrungen):
    js = (FRONTEND / "lib" / "hinweisZone.js").as_uri()
    try:
        erg = subprocess.run(["node", "--input-type=module", "-e", NODE % (js, json.dumps(fuehrungen))],
                             capture_output=True, text=True, encoding="utf-8", cwd=str(WURZEL), timeout=60)
    except (FileNotFoundError, OSError):
        pytest.skip("node nicht verfuegbar")
    assert erg.returncode == 0, erg.stderr
    return json.loads(erg.stdout)


def test_jede_lage_dieselbe_stufe_in_karte_banner_und_profil_status(u):
    """Die Lagen aus der Abnahme von #1364 nacheinander in EINER Datenbank."""
    gesehen = []

    def pruefen(erwartet):
        karte, claude = u.stufen()
        assert karte == erwartet, (erwartet, karte)
        assert claude == erwartet, (erwartet, claude)
        gesehen.append(u.fuehrung())

    # kein Profil: profil_status antwortet ohne Stufe (Ersterfassung), die Karte sagt onboarding
    assert u.fuehrung()["stage"] == "onboarding"
    u.db.save_profile({"name": "Erika Musterfrau"})
    pruefen("profil_aufbauen")
    u.profil_voll()
    pruefen("suchbegriffe")
    u.suchbegriffe()
    u.db.set_profile_setting("active_sources", [])
    pruefen("quellen_aktivieren")
    u.quellen("bundesagentur")
    pruefen("jobsuche_erneuern")          # nie gesucht
    u.gesucht_vor(9)
    pruefen("jobsuche_erneuern")          # Suche alt
    u.gesucht_vor(0)
    u.stellen(3)
    pruefen("sichten")                    # Stellen ohne Entscheidung
    for h in ("fz0000000000", "fz0000000001", "fz0000000002"):
        u.db.dismiss_job(h, "sonstiges")
    pruefen("im_fluss")                   # alles erledigt
    u.nachfassung(-2)
    pruefen("nachfassen")                 # Nachfassung faellig

    banner = _banner(gesehen)
    for f, b in zip(gesehen, banner):
        assert (b == "jobsuche_erneuern") == (f["stage"] == "jobsuche_erneuern"), (f["stage"], b)


def test_suchbegriffe_im_dashboard_mit_knopf_zu_den_suchbegriffen(u):
    u.profil_voll()
    u.quellen("bundesagentur")
    f = u.fuehrung()
    assert f["stage"] == "suchbegriffe"
    assert f["wege"][0] == {"art": "seite", "weg": "selbst", "label": "Suchbegriffe festlegen", "ziel": "suche"}
    assert f["action_type"] == "page" and f["action_target"] == "suche"
    assert "suchkriterien_setzen()" in u.werkzeug("profil_status")["naechster_schritt"]
