"""#1395 (1.9.0-beta.2): Pflicht-Tor fuer alle textabhaengigen Gruende, schwache
Belege entscheiden nicht, Boersen/Personaldienstleister sind keine Firma,
`stelle_reaktivieren` erkennt die Herkunft `automatik`."""
import logging

import pytest

from bewerbungs_assistent.services import stellen_automatik as sa
from bewerbungs_assistent.services.wiedergaenger import _TEXTABHAENGIGE_GRUENDE

LANG = "Aufgaben und Profil dieser Anzeige mit vielen Einzelheiten. " * 10   # > 200 Zeichen
KURZ = "Kurze Anzeige mit knapp hundert Zeichen Text, mehr steht hier leider nicht drin. Ende."  # 50..200


def _beleg(nr, titel, *, grund="falsches_system", firma="Musterfirma GmbH", text=LANG):
    return {"hash": f"h{nr}", "company": firma, "title": titel, "location": "Hamburg",
            "dismiss_reason": grund, "dismissed_by": "ich", "description": text, "is_active": 0}


def _neu(titel="Berater Teamcenter Rollout (m/w/d)", firma="Musterfirma GmbH", text=LANG):
    return {"hash": "neu", "company": firma, "title": titel, "location": "Hamburg",
            "description": text}


KEIN_PFLICHT = {"keywords_muss": ["Stückliste"]}
MIT_PFLICHT = {"keywords_muss": ["Teamcenter"]}


@pytest.fixture
def ohne_zahl(monkeypatch):
    monkeypatch.setattr(sa, "_zahl_widerspricht", lambda *a, **k: "")


# ── (1) Tor fuer alle textabhaengigen Gruende ───────────────────────

def test_tor_gruende_sind_die_textabhaengigen():
    assert sa.TOR_GRUENDE == _TEXTABHAENGIGE_GRUENDE
    assert {"falsches_system", "zu_junior", "zu_senior"} <= sa.TOR_GRUENDE
    # Branche bleibt draussen (#1310): sie kann trotz Pflichtbegriff falsch sein.
    assert "falsche_branche" not in sa.TOR_GRUENDE


@pytest.mark.parametrize("grund", ["falsches_system", "zu_junior", "zu_senior",
                                   "falsches_fachgebiet", "kein_hochschulabschluss"])
def test_pflichttreffer_schlaegt_jeden_textabhaengigen_grund(tmp_db, ohne_zahl, grund):
    belege = [_beleg(i, "Berater Teamcenter Migration", grund=grund) for i in range(3)]
    ohne = sa.entscheide(tmp_db, _neu(), dismissed=belege, kriterien=KEIN_PFLICHT)
    assert ohne["aktion"] == "aussortieren" and ohne["grund"] == grund, ohne
    mit = sa.entscheide(tmp_db, _neu(), dismissed=belege, kriterien=MIT_PFLICHT)
    assert mit["aktion"] == "anlegen", mit
    assert "Pflichtbegriff" in mit["hinweis"]


def test_tor_hinweis_nennt_den_grund(tmp_db, ohne_zahl):
    belege = [_beleg(i, "Berater Teamcenter Migration", grund="zu_junior") for i in range(2)]
    mit = sa.entscheide(tmp_db, _neu(), dismissed=belege, kriterien=MIT_PFLICHT)
    assert "zu junior" in mit["hinweis"]


# ── (2) schwache Belege entscheiden nicht ───────────────────────────

def test_sechs_schwache_belege_sortieren_nicht_aus(tmp_db, ohne_zahl):
    """Fall 25.11.2026: sechs Anzeigen mit 79-138 Zeichen ergaben Gewicht 3,0."""
    belege = [_beleg(i, "Berater Teamcenter Migration", text=KURZ) for i in range(6)]
    erg = sa.entscheide(tmp_db, _neu(), dismissed=belege, kriterien=KEIN_PFLICHT)
    assert erg["aktion"] == "anlegen", erg
    assert erg["verdacht_schwach"] == "falsches_system"
    assert "Hinweis" in erg["hinweis"]


def test_zwei_belegte_und_schwache_sortieren_aus(tmp_db, ohne_zahl):
    belege = ([_beleg(i, "Berater Teamcenter Migration") for i in range(2)]
              + [_beleg(10 + i, "Berater Teamcenter Migration", text=KURZ) for i in range(3)])
    erg = sa.entscheide(tmp_db, _neu(), dismissed=belege, kriterien=KEIN_PFLICHT)
    assert erg["aktion"] == "aussortieren", erg


def test_titelmuster_mit_schwachen_belegen_entscheidet_nicht(tmp_db, ohne_zahl):
    belege = [_beleg(i, "Lohnbuchhaltung Sachbearbeitung", grund="falsches_fachgebiet",
                     firma=f"Firma {i} GmbH", text=KURZ) for i in range(4)]
    neu = _neu("Lohnbuchhaltung Mitarbeiter (m/w/d)", firma="Neue Firma GmbH")
    erg = sa.entscheide(tmp_db, neu, dismissed=belege, kriterien=KEIN_PFLICHT)
    assert erg["aktion"] == "anlegen", erg
    voll = [dict(b, description=LANG) for b in belege]
    assert sa.entscheide(tmp_db, neu, dismissed=voll,
                         kriterien=KEIN_PFLICHT)["aktion"] == "aussortieren"


def test_stufe2_ignoriert_nicht_auf_schwachem_beleg(tmp_db, ohne_zahl):
    belege = [_beleg(1, "Berater Teamcenter Rollout (m/w/d)", text=KURZ)]
    assert sa.entscheide(tmp_db, _neu(), dismissed=belege,
                         kriterien=KEIN_PFLICHT)["aktion"] != "ignorieren"
    voll = [_beleg(1, "Berater Teamcenter Rollout (m/w/d)")]
    assert sa.entscheide(tmp_db, _neu(), dismissed=voll,
                         kriterien=KEIN_PFLICHT)["aktion"] == "ignorieren"


# ── (3) Boersen und Personaldienstleister aus den Quellen ───────────

@pytest.mark.parametrize("name,erwartet", [
    ("Freelancermap", True), ("freelancermap GmbH", True), ("GULP", True),
    ("FERCHAU GmbH", True), ("freelance.de", True), ("StepStone", True),
    ("Musterfirma GmbH", False), ("", False), (None, False),
])
def test_ist_sammelanbieter(name, erwartet):
    assert sa.ist_sammelanbieter(name) is erwartet


def test_boerse_als_firma_stiftet_kein_firmenmuster(tmp_db, ohne_zahl):
    # falsches_system wandert nicht ueber den Titel (Stufe 1b) - nur Stufe 1 koennte greifen.
    belege = [_beleg(i, "Berater Teamcenter Migration", grund="falsches_system",
                     firma="Freelancermap") for i in range(4)]
    neu = _neu(firma="Freelancermap")
    erg = sa.entscheide(tmp_db, neu, dismissed=belege, kriterien=KEIN_PFLICHT)
    assert erg["aktion"] == "anlegen", erg
    # Gegenprobe: bei einem echten Arbeitgeber greift Stufe 1 weiter.
    echt = [dict(b, company="Musterfirma GmbH") for b in belege]
    assert sa.entscheide(tmp_db, _neu(), dismissed=echt,
                         kriterien=KEIN_PFLICHT)["aktion"] == "aussortieren"


def test_boerse_als_firma_wird_nicht_still_ignoriert(tmp_db, ohne_zahl):
    belege = [_beleg(1, "Berater Teamcenter Rollout (m/w/d)", firma="Freelancermap")]
    erg = sa.entscheide(tmp_db, _neu(firma="Freelancermap"), dismissed=belege,
                        kriterien=KEIN_PFLICHT)
    assert erg["aktion"] != "ignorieren", erg


# ── (4) stelle_reaktivieren liest die Herkunft ──────────────────────

class _FakeMCP:
    def __init__(self):
        self.tools = {}

    def tool(self, name=None, **_kw):
        def deco(fn):
            self.tools[name or fn.__name__] = fn
            return fn
        return deco


def _stelle(tmp_db, kurz):
    pid = tmp_db.get_active_profile_id() or ""
    h = f"{pid}:{kurz}"
    tmp_db.save_jobs([{"hash": h, "title": "PLM Berater", "company": "Musterfirma GmbH",
                       "location": "Hamburg", "url": f"https://example.com/{kurz}",
                       "source": "manuell", "score": 10, "description": LANG}])
    return h


@pytest.mark.parametrize("grund,herkunft,erwartet", [
    ("profil_match_negativ", "automatik", True),      # lokale KI, ohne Praefix
    ("auto:falsches_fachgebiet:wiedergaenger", None, True),
    ("falsches_fachgebiet", "ich", False),
    ("falsches_fachgebiet", "claude", False),
])
def test_reaktivieren_erkennt_automatik(tmp_db, grund, herkunft, erwartet):
    tmp_db.create_profile("Test", "test@example.com")
    h = _stelle(tmp_db, "auto1395")
    con = tmp_db.connect()
    con.execute("UPDATE jobs SET is_active=0, dismiss_reason=?, dismissed_by=? WHERE hash=?",
                (grund, herkunft, h))
    con.commit()
    from bewerbungs_assistent.tools.jobs import register
    mcp = _FakeMCP()
    register(mcp, tmp_db, logging.getLogger("test"))
    erg = mcp.tools["stelle_reaktivieren"](job_hash=h)
    assert erg["war_automatisch_aussortiert"] is erwartet, erg
    n = con.execute("SELECT COUNT(*) FROM user_activity_events "
                    "WHERE event_type='auto_dismiss_zurueckgeholt'").fetchone()[0]
    assert n == (1 if erwartet else 0)
