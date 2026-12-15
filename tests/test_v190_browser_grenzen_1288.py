"""#1288 und #1367 P6: eine Regel fuer Browserlauf und Abgleich, Grenzfaelle sichtbar, der Weg fuehrt zum Sichten.

Befund (25.10.2026): ein Browserlauf legte 43 Stellen an; 7 blieben aktiv, obwohl der Ort klar ueber der Grenze lag, 11 mit
der Bewertung NICHT_EMPFOHLEN. Der Abgleich danach las dieselben Volltexte noch einmal und sortierte genau diese aus -
zwei Regelwerke fuer dieselbe Entscheidung. Hier:

* die harten Grenzen stehen EINMAL (`browser_handoff.HARTE_GRENZEN`) und gelten im Auftrag des Browserlaufs, im
  Abgleich-Prompt und beim Uebernehmen (`browser_uebernahme.harte_grenzen`, gerechnet von `rahmen.daumen`);
* NICHT_EMPFOHLEN bleibt nicht aktiv, Grund nur aus der Liste;
* ein fachlich passender Treffer an einer harten Grenze ist ein Grenzfall: aussortiert, aber auf der Karte
  "Stellen zu pruefen" in einem eigenen Abschnitt mit "Zurueckholen" (der offene Rueckweg aus #1187);
* der Abgleich ueberspringt frisch gelesene Stellen (`passung.schon_gelesen`, derselbe Satz im Prompt);
* nach der Uebernahme nennt die Antwort den Weg zum Sichten mit Zahl und Link (#1367 P6).

Alle Firmen, Orte und Adressen sind erfunden.
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest

import test_mcp_registry as reg
from bewerbungs_assistent.services import browser_handoff as bh, browser_uebernahme as bu, passung, stellen_zu_pruefen

ROOT = Path(__file__).resolve().parents[1]

TEXT = ("Ihre Aufgaben: Sie betreuen die Engineering-Systeme unseres Werks, pflegen Stuecklisten und Freigabeprozesse "
        "und begleiten die Einfuehrung eines neuen PLM-Systems. Ihr Profil: abgeschlossenes Studium, mehrjaehrige "
        "Erfahrung im Maschinenbau, sicherer Umgang mit Datenmodellen.")


@pytest.fixture
def umgebung(tmp_path):
    mcp, db = reg._build_test_server(tmp_path)
    # QA-Isolations-Regel: nie die echte Datenbank treffen
    assert str(tmp_path) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    db.save_profile({"name": "Erika Musterfrau"})
    db.set_search_criteria("keywords_muss", ["PLM"])
    db.set_search_criteria("stellentypen", ["festanstellung"])
    yield mcp, db
    db.close()


def _call(mcp, name, args=None):
    async def _run():
        tool = await mcp.get_tool(name)
        res = await tool.run(args or {})
        return res.structured_content if hasattr(res, "structured_content") else res
    erg = asyncio.run(_run())
    return erg["result"] if isinstance(erg, dict) and set(erg) == {"result"} else erg


def _treffer(i, **kw):
    d = {"titel": f"PLM Berater {i} (m/w/d)", "firma": f"Beispielwerk {i} GmbH", "ort": "Musterstadt",
         "url": f"https://karriere.beispiel-{i}.example/jobs/{8800 + i}", "beschreibung": TEXT}
    d.update(kw)
    return d


def _lauf(mcp, treffer):
    return _call(mcp, "browser_treffer_uebernehmen",
                 {"quelle": "stepstone", "treffer": treffer, "dry_run": False, "rohtreffer": 10})


def _job(db, h):
    return db.get_job(h) or {}


# ── Eine Fassung der Regel ───────────────────────────────────────────────────────────────────────────────────────────

def test_browserlauf_und_abgleich_nennen_dieselben_harten_grenzen(umgebung):
    _, db = umgebung
    from bewerbungs_assistent.prompts import build_stellen_abgleich_prompt
    abgleich = build_stellen_abgleich_prompt(db)
    assert bh.HARTE_GRENZEN in abgleich
    assert bh.HARTE_GRENZEN in bh.REGEL_IM_ZWEIFEL
    # Kein zweiter Wortlaut daneben: der Satz zur Entfernung steht im Abgleich genau einmal.
    assert abgleich.count("Entfernung über der Grenze des Stellentyps") == 1
    # Die Gruende der Grenzen sind waehlbare Gruende aus der Liste (#663).
    from bewerbungs_assistent.services.ablehnungsgruende import STANDARD_GRUENDE
    genannt = set(re.findall(r"[a-z]+_[a-z_]+", bh.HARTE_GRENZEN)) | {"zeitarbeit", "befristet"}
    assert genannt and genannt <= set(STANDARD_GRUENDE), genannt
    assert set(bu.GRENZE_GRUND.values()) | {"zeitarbeit"} <= set(STANDARD_GRUENDE)


def test_der_abgleich_ueberspringt_frisch_gelesene_stellen_und_der_browserlauf_endet_mit_dem_bericht(umgebung):
    _, db = umgebung
    from bewerbungs_assistent.prompts import build_stellen_abgleich_prompt
    assert bh.ABGLEICH_UEBERSPRINGEN in build_stellen_abgleich_prompt(db)
    for urteil in passung.GELESEN_URTEILE:
        assert urteil in bh.ABGLEICH_UEBERSPRINGEN
    auftrag = bh.prompt([{"art": bh.UEBERSPRUNGEN, "name": "StepStone", "key": "stepstone", "suchbegriffe": ["PLM"],
                          "suchbegriffe_herkunft": "suchprofil", "werkzeug": "", "auflagen": ""}])
    assert bh.ABGLEICH_BERICHT in auftrag


def test_schon_gelesen_ist_dieselbe_regel_wie_im_prompt():
    assert passung.schon_gelesen({"urteil": "EMPFOHLEN", "grundlage": "detailanalyse"})
    assert passung.schon_gelesen({"urteil": "nicht_empfohlen", "grundlage": "detailanalyse"})
    assert not passung.schon_gelesen({"urteil": "EMPFOHLEN", "grundlage": "detailanalyse", "veraltet": True})
    assert not passung.schon_gelesen({"urteil": "NICHT_BEURTEILBAR", "grundlage": "detailanalyse"})
    assert not passung.schon_gelesen({"urteil": "EMPFOHLEN", "grundlage": "ko_kriterium"})
    assert not passung.schon_gelesen(None)


# ── Harte Grenzen (rein) ────────────────────────────────────────────────────────────────────────────────────────────

KRIT = {"max_entfernung": {"festanstellung": 50}, "stellentypen": ["festanstellung"], "min_gehalt": 60000}


def test_harte_grenzen_nur_belegt():
    weit = {"distance_km": 200, "employment_type": "festanstellung"}
    assert [g["grund"] for g in bu.harte_grenzen(weit, KRIT)] == ["zu_weit_entfernt"]
    # voll remote hebt die Entfernung auf, hybrid nicht
    assert bu.harte_grenzen({**weit, "remote_level": "remote"}, KRIT) == []
    assert [g["grenze"] for g in bu.harte_grenzen({**weit, "remote_level": "hybrid"}, KRIT)] == ["entfernung"]
    # im Toleranzband (unbelegt) und ohne Ort: kein Grund (Unbekannt ist ein eigener Zustand)
    assert bu.harte_grenzen({"distance_km": 55, "employment_type": "festanstellung"}, KRIT) == []
    assert bu.harte_grenzen({"employment_type": "festanstellung"}, KRIT) == []
    # Gehalt: nur belegt
    assert [g["grund"] for g in bu.harte_grenzen(
        {"salary_min": 40000, "salary_type": "jaehrlich", "employment_type": "festanstellung"}, KRIT)] == ["gehalt_zu_niedrig"]
    assert bu.harte_grenzen({"salary_min": 40000, "salary_estimated": 1, "employment_type": "festanstellung"}, KRIT) == []
    # Vertragsform
    assert [g["grund"] for g in bu.harte_grenzen({"employment_type": "zeitarbeit"}, KRIT)] == ["zeitarbeit"]
    assert [g["grund"] for g in bu.harte_grenzen({"employment_type": "praktikum"}, KRIT)] == ["unpassendes_arbeitsmodell"]
    assert bu.harte_grenzen({"employment_type": "unbekannt"}, KRIT) == []


def test_grenzfall_ist_eine_ableitung():
    assert bu.ist_grenzfall("EMPFOHLEN", "claude", 0, "zeitarbeit")
    assert bu.ist_grenzfall("bedingt", "claude", 0, "zu_weit_entfernt")
    assert not bu.ist_grenzfall("NICHT_EMPFOHLEN", "claude", 0, "zeitarbeit")
    assert not bu.ist_grenzfall("EMPFOHLEN", "ich", 0, "zeitarbeit"), "vom Menschen aussortiert ist sein Urteil"
    assert not bu.ist_grenzfall("EMPFOHLEN", "claude", 1, "zeitarbeit"), "zurueckgeholt ist kein Grenzfall mehr"
    assert not bu.ist_grenzfall("", "claude", 0, "zeitarbeit")


# ── Die Uebernahme ──────────────────────────────────────────────────────────────────────────────────────────────────

def test_ein_lauf_hinterlaesst_keine_aktive_stelle_an_einer_harten_grenze_und_keine_nicht_empfohlene(umgebung):
    mcp, db = umgebung
    erg = _lauf(mcp, [
        _treffer(1, urteil="EMPFOHLEN", urteil_begruendung="Passt genau."),
        _treffer(2, anstellungsart="zeitarbeit", urteil="BEDINGT", urteil_begruendung="Fachlich gut, aber Zeitarbeit."),
        _treffer(3, urteil="NICHT_EMPFOHLEN", urteil_begruendung="Reine Vertriebsrolle."),
        _treffer(4, urteil="NICHT_EMPFOHLEN", urteil_begruendung="Andere Branche.", aussortieren_grund="falsche_branche"),
        _treffer(5, anstellungsart="zeitarbeit"),
    ])
    nach_titel = {a["titel"]: a for a in erg["angelegt"]}
    assert len(nach_titel) == 5

    eins = nach_titel["PLM Berater 1 (m/w/d)"]
    assert "aussortiert" not in eins and _job(db, eins["hash"])["is_active"] == 1

    zwei = nach_titel["PLM Berater 2 (m/w/d)"]
    assert zwei["aussortiert"]["gruende"] == ["zeitarbeit"] and zwei["aussortiert"]["herkunft"] == "claude"
    assert zwei["aussortiert_weil"] == "harte_grenze" and zwei["grenzfall"] is True

    drei = nach_titel["PLM Berater 3 (m/w/d)"]
    assert drei["aussortiert"]["gruende"] == ["sonstiges"], "ohne Grund: sonstiges, kein erfundener"
    assert drei["grenzfall"] is False
    assert "Reine Vertriebsrolle" in (_job(db, drei["hash"]).get("dismiss_note") or "")

    vier = nach_titel["PLM Berater 4 (m/w/d)"]
    assert vier["aussortiert"]["gruende"] == ["falsche_branche"] and vier["aussortiert_weil"] == "angabe"

    fuenf = nach_titel["PLM Berater 5 (m/w/d)"]
    assert fuenf["aussortiert"]["gruende"] == ["zeitarbeit"] and fuenf["grenzfall"] is False, "ohne Bewertung kein Grenzfall"

    aktiv = [h for h in (a["hash"] for a in erg["angelegt"]) if _job(db, h).get("is_active") == 1]
    assert aktiv == [eins["hash"]]
    t = erg["trichter"]
    assert (t["an_grenze_aussortiert"], t["grenzfaelle"], t["nach_lesen_aussortiert"]) == (2, 1, 2)
    assert "an einer harten Grenze aussortiert (davon 1 Grenzfall)" in erg["trichter_text"]


def test_die_vorschau_schreibt_nichts_und_sortiert_nichts_aus(umgebung):
    mcp, db = umgebung
    erg = _call(mcp, "browser_treffer_uebernehmen",
                {"quelle": "stepstone", "treffer": [_treffer(1, anstellungsart="zeitarbeit")], "dry_run": True})
    assert erg["status"] == "vorschau" and "aussortiert" not in erg["angelegt"][0]
    assert not db.get_job(erg["angelegt"][0]["hash"])


def test_ein_abgeschalteter_grund_sortiert_nicht_aus(umgebung):
    """#1297: ein abgeschalteter Grund wird nicht umgedeutet - die Stelle bleibt aktiv, die Antwort sagt warum."""
    mcp, db = umgebung
    from bewerbungs_assistent.services import ablehnungsgruende as ag
    grund_id = next(r["id"] for r in db.get_dismiss_reasons() if r["label"] == "zeitarbeit")
    assert db.set_dismiss_reason_active(grund_id, False)
    assert "zeitarbeit" in ag.abgeschaltete_gruende(db)
    erg = _lauf(mcp, [_treffer(1, anstellungsart="zeitarbeit")])
    eintrag = erg["angelegt"][0]
    assert "aussortiert" not in eintrag and "zeitarbeit" in eintrag["aussortieren_fehlgeschlagen"]
    assert eintrag["harte_grenzen"][0]["grund"] == "zeitarbeit"
    assert _job(db, eintrag["hash"])["is_active"] == 1


def test_entfernung_ueber_der_grenze_wird_beim_uebernehmen_aussortiert(umgebung, monkeypatch):
    mcp, db = umgebung
    db.set_search_criteria("max_entfernung", {"festanstellung": 50})
    from bewerbungs_assistent.services import geocoding_service as geo
    monkeypatch.setattr(geo, "get_user_coordinates", lambda _db: (53.5, 10.0))
    monkeypatch.setattr(geo, "geocode_and_calculate_distance", lambda ort, lat, lon: 300.0)
    monkeypatch.setattr(geo, "geocode_location", lambda ort: (48.1, 11.5))
    erg = _lauf(mcp, [_treffer(1, ort="Fernstadt", urteil="EMPFOHLEN", urteil_begruendung="Fachlich sehr gut."),
                      _treffer(2, ort="Fernstadt", remote="remote")])
    weit, remote = erg["angelegt"]
    assert weit["aussortiert"]["gruende"] == ["zu_weit_entfernt"] and weit["grenzfall"] is True
    assert "300 km" in (_job(db, weit["hash"]).get("dismiss_note") or ""), "die Rechnung des Rahmens steht als Notiz da"
    assert "aussortiert" not in remote, "volles Remote hebt die Entfernung auf"


# ── Grenzfaelle auf der Karte ───────────────────────────────────────────────────────────────────────────────────────

def test_der_grenzfall_steht_auf_der_karte_und_laesst_sich_zurueckholen(umgebung):
    mcp, db = umgebung
    erg = _lauf(mcp, [_treffer(1, anstellungsart="zeitarbeit", urteil="EMPFOHLEN", urteil_begruendung="Passt genau."),
                      _treffer(2, urteil="NICHT_EMPFOHLEN", urteil_begruendung="Andere Rolle.")])
    grenz_hash = erg["angelegt"][0]["hash"]
    karte = stellen_zu_pruefen.uebersicht(db)
    assert karte["grenzfaelle_anzahl"] == 1
    assert [g["hash"] for g in karte["grenzfaelle"]] == [db._public_job_hash(grenz_hash, db.get_active_profile_id())]
    assert karte["grenzfaelle"][0]["urteil"] == "EMPFOHLEN" and "zeitarbeit" in karte["grenzfaelle"][0]["warum"]
    assert karte["von_claude_aussortiert"] == 1, "der Grenzfall steht nicht doppelt in der zweiten Liste"
    assert db.restore_job(karte["grenzfaelle"][0]["hash"])
    karte = stellen_zu_pruefen.uebersicht(db)
    assert karte["grenzfaelle_anzahl"] == 0 and _job(db, grenz_hash)["is_active"] == 1


def test_die_grenzfaelle_haben_einen_eigenen_bereich_mit_zurueckholen():
    """#1483: nicht mehr Teil der Karte "Stellen zu pruefen", sondern ein eigener Bereich (Grenzfaelle.jsx)."""
    quelle = (ROOT / "frontend" / "src" / "components" / "Grenzfaelle.jsx").read_text(encoding="utf-8")
    assert "Zurückholen" in quelle and "zurueckholen(stelle.hash)" in quelle and "Stimmt so" in quelle
    karte = (ROOT / "frontend" / "src" / "components" / "StellenZuPruefen.jsx").read_text(encoding="utf-8")
    assert "data-zu-pruefen-grenzfaelle" not in karte and "if (!neu && !claude) return null;" in karte


# ── #1367 P6: der Weg zum Sichten ───────────────────────────────────────────────────────────────────────────────────

def test_nach_der_uebernahme_fuehrt_der_naechste_schritt_zum_sichten(umgebung):
    mcp, db = umgebung
    erg = _lauf(mcp, [_treffer(1), _treffer(2, urteil="EMPFOHLEN", urteil_begruendung="Passt."),
                      _treffer(3, anstellungsart="zeitarbeit", urteil="BEDINGT", urteil_begruendung="Gut.")])
    assert erg["zu_sichten"] == 2 and erg["grenzfaelle"] == 1
    assert erg["dashboard_link"].endswith("/#stellen/" + bu.LISTE_NEUESTE)
    schritt = erg["naechster_schritt"]
    assert "2 neue Stelle(n)" in schritt and "#stellen/neueste" in schritt
    assert "1 davon noch ohne Bewertung" in schritt and "#stellen/ungeprueft" in schritt
    assert "1 Grenzfall" in schritt and "Zurückholen" in schritt
    # Die Gesamtzahl ist die der Dashboard-Karte
    assert f"insgesamt {stellen_zu_pruefen.uebersicht(db)['ungeprueft']} ungeprüft" in schritt


def test_auch_ein_lauf_ohne_aktive_stelle_nennt_einen_schritt(umgebung):
    mcp, _ = umgebung
    erg = _lauf(mcp, [_treffer(1, urteil="NICHT_EMPFOHLEN", urteil_begruendung="Andere Rolle.")])
    assert erg["zu_sichten"] == 0 and "keine Stelle aktiv geblieben" in erg["naechster_schritt"]
    assert "dashboard_link" not in erg


def test_die_listen_woerter_kennt_auch_das_dashboard():
    wege = (ROOT / "frontend" / "src" / "lib" / "wege.js").read_text(encoding="utf-8")
    utils = (ROOT / "frontend" / "src" / "utils.js").read_text(encoding="utf-8-sig")
    block = wege[wege.index("export const LISTEN_SPRUENGE"):]
    block = block[:block.index("};")]
    for wort in (bu.LISTE_NEUESTE, bu.LISTE_UNGEPRUEFT):
        assert f"{wort}:" in block, wort
        assert not re.fullmatch(r"[0-9a-f]{12}", wort), "darf keine Stellenkennung sein"
    assert "LISTEN_SPRUENGE" in utils and "Object.hasOwn(LISTEN_SPRUENGE" in utils
    from bewerbungs_assistent.services import dashboard_link
    assert dashboard_link.hash_ziel("stellen", bu.LISTE_NEUESTE) == "#stellen/neueste"
