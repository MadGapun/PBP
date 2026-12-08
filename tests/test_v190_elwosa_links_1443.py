"""#1443: Elwosa meldet, was die lokale KI tut und gelernt hat, und jede Meldung mit Bezug traegt einen Link.

- Der Link kommt aus `elwosa.ziel_fuer` (Anlass + Bezug), nicht aus der zufaellig gezogenen Variante.
- Jede Variante einer Status-Wechsel-Linie nennt die Firma.
- "Ich mache gerade ..." mit Art und Umfang; das Ergebnis desselben Laufs geht nicht in der Abkuehlzeit unter.
- Ein Lernlauf mit Aenderung meldet, was neu ist; ohne Aenderung kommt nichts.
"""
import importlib
import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOKU = ROOT / "docs" / "elwosa-character.md"
DASHBOARD = ROOT / "src" / "bewerbungs_assistent" / "dashboard.py"
SEITEN = {"aufgaben", "bewerbungen", "dashboard", "dokumente", "einstellungen", "kalender", "kontakte",
          "profil", "statistiken", "stellen", "suche"}
SECHS = ("zurueckgezogen", "absage", "eingangsbestaetigung", "interview_einladung", "angenommen", "abgelaufen")


@pytest.fixture
def db(tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    import bewerbungs_assistent.database as _db_mod
    importlib.reload(_db_mod)
    d = _db_mod.Database()
    d.initialize()
    assert str(tmp_path) in str(d.db_path), f"DB nicht isoliert: {d.db_path}"
    d.save_profile({"name": "Test"})
    d.set_profile_setting("elwosa_ruhezeit", "0-0")
    d.set_elwosa_settings(enabled=True)
    yield d
    d.close()


def _gueltig(url: str) -> bool:
    """Dieselben Formen wie frontend/src/lib/elwosaLink.js."""
    m = re.fullmatch(r"pbp://([a-z_]+)/(.+)", url)
    if not m:
        return False
    art, ziel = m.groups()
    if art == "tab":
        return ziel in SEITEN
    if art == "einstellungen":
        return bool(ziel)
    if art == "job_filter":
        return ziel in ("dismissed", "missing_desc")
    return art in ("application", "job", "stellen") and bool(ziel)


# ── Link fuer jeden Anlass ─────────────────────────────────────────

def test_1443_jeder_status_und_arbeitsanlass_hat_einen_link():
    from bewerbungs_assistent.services import elwosa
    from bewerbungs_assistent.services import elwosa_lines as L
    fehlt = []
    for kind in L.STATUS_LINES:
        ctx = {"art": "nachlernen"} if kind == "ki_arbeitet" else {}
        url, label = elwosa.ziel_fuer(kind, ctx)
        if not (url and label and _gueltig(url)):
            fehlt.append((kind, url))
    assert not fehlt, fehlt


@pytest.mark.parametrize("kind", ["bewerbung_angelegt", *SECHS])
def test_1443_status_wechsel_fuehrt_zur_bewerbung(kind):
    from bewerbungs_assistent.services import elwosa
    assert elwosa.ziel_fuer(kind, {"ref": "17", "firma": "Musterbetrieb"}) == (
        "pbp://application/17", "Bewerbung öffnen")
    # ohne Bezug wenigstens die Liste
    assert elwosa.ziel_fuer(kind, {})[0] == "pbp://tab/bewerbungen"


def test_1443_jede_arbeitsart_hat_ziel_und_satz():
    from bewerbungs_assistent.services import elwosa
    from bewerbungs_assistent.services import elwosa_lines as L
    assert set(L.ARBEITS_ARTEN) == set(elwosa.ZIEL_JE_ARBEIT) == set(L.ARBEITS_ARTEN_KURZ)
    for art in L.ARBEITS_ARTEN:
        url, _ = elwosa.ziel_fuer("ki_arbeitet", {"art": art})
        assert _gueltig(url), (art, url)


def test_1443_keine_eingebetteten_links_mehr_in_status_wechseln():
    from bewerbungs_assistent.services import elwosa_lines as L
    for kind, linien in L.STATUS_CHANGE_LINES.items():
        for linie in linien:
            assert "[link:" not in linie, (kind, linie)


@pytest.mark.parametrize("kind", SECHS)
def test_1443_jede_variante_nennt_die_firma(kind):
    from bewerbungs_assistent.services import elwosa_lines as L
    for linie in L.STATUS_CHANGE_LINES[kind]:
        assert "{firma}" in linie, (kind, linie)


def test_1443_neue_linien_bestehen_den_validator():
    from bewerbungs_assistent.services import elwosa, elwosa_lines as L
    ctx = {"count": 12, "aussortiert": 3, "was": L.ARBEITS_ARTEN["nachlernen"].format(count=12),
           "was_kurz": L.ARBEITS_ARTEN_KURZ["nachlernen"], "neu": "bei 4 weiteren Stellen lag ich 3-mal so wie du",
           "firma": "Musterbetrieb"}
    for kind in ("kontakte_erkannt", "dokumente_eingeordnet", "ki_arbeitet", "ki_gelernt",
                 "ki_arbeit_ohne_ergebnis", "auto_dismiss_ran", "mail_classify", *SECHS):
        pool = L.STATUS_LINES.get(kind) or L.STATUS_CHANGE_LINES[kind]
        for linie in pool:
            text = elwosa.fill_template(linie, ctx)
            assert "{" not in text, (kind, text)
            elwosa.validate_tonfall(text)


def test_1443_platzhalter_des_anlasses_werden_gefuellt():
    """Vorher kannte fill_template {failed}, {checked}, {first_company} nicht: die Linie kam mit Klammern."""
    from bewerbungs_assistent.services import elwosa
    text = elwosa.fill_template("{count} geholt, {failed} verweigert, zuerst {first_company}.",
                                {"count": 2, "failed": 1, "first_company": "Musterbetrieb"})
    assert text == "2 geholt, 1 verweigert, zuerst Musterbetrieb."


def test_1443_doku_kennt_die_neuen_linien():
    from bewerbungs_assistent.services import elwosa_lines as L
    doku = DOKU.read_text(encoding="utf-8")
    for kind in (*SECHS, "kontakte_erkannt", "dokumente_eingeordnet", "ki_arbeitet", "ki_gelernt",
                 "ki_arbeit_ohne_ergebnis", "auto_dismiss_ran", "mail_classify"):
        pool = L.STATUS_LINES.get(kind) or L.STATUS_CHANGE_LINES[kind]
        for linie in pool:
            assert linie in doku, (kind, linie)


# ── speak() schreibt den Link ─────────────────────────────────────

def test_1443_speak_schreibt_den_link_jeder_variante(db):
    from bewerbungs_assistent.services import elwosa
    msg_id = elwosa.speak(db, "absage", ctx={"firma": "Musterbetrieb", "ref": "9"})
    assert msg_id
    m = next(x for x in db.get_elwosa_messages(limit=5) if x["id"] == msg_id)
    assert m["link_url"] == "pbp://application/9"
    assert "Musterbetrieb" in m["content"] and "[link:" not in m["content"]


def test_1443_beginn_und_ergebnis_eines_laufs_kommen_beide(db):
    from bewerbungs_assistent.services import elwosa
    a = elwosa.arbeit_beginnt(db, "nachlernen", 12)
    b = elwosa.speak(db, "auto_dismiss_ran", ctx={"count": 12, "aussortiert": 3})
    assert a and b, "das Ergebnis darf nicht in der Abkuehlzeit des Beginns untergehen"
    msgs = {x["id"]: x for x in db.get_elwosa_messages(limit=10)}
    assert "vergleiche 12 Stellen mit deinen Entscheidungen" in msgs[a]["content"]
    assert msgs[a]["link_url"] == "pbp://einstellungen/ai"
    assert msgs[b]["link_url"] == "pbp://job_filter/dismissed"
    # Gegenprobe: eine gewoehnliche Linie gleich danach faellt weiter in die Abkuehlzeit
    assert elwosa.speak(db, "bewerbung_angelegt", ctx={"firma": "Musterbetrieb", "ref": "1"}) is None


def test_1443_ohne_ergebnis_wird_ehrlich_gemeldet(db):
    from bewerbungs_assistent.services import elwosa
    mid = elwosa.arbeit_ohne_ergebnis(db, "aussortieren")
    m = next(x for x in db.get_elwosa_messages(limit=5) if x["id"] == mid)
    assert "neue Stellen vorsortieren" in m["content"] and m["link_url"] == "pbp://einstellungen/ai"


# ── gelernt ───────────────────────────────────────────────────────

def test_1443_ohne_aenderung_keine_lernmeldung(db):
    from bewerbungs_assistent.services import elwosa
    stand = {"bewertet": 20, "richtig": 15, "trefferquote_prozent": 75.0}
    assert elwosa.gelernt_text(stand, dict(stand)) == ""
    assert elwosa.gelernt_melden(db, stand, dict(stand)) is None
    assert not [m for m in db.get_elwosa_messages(limit=10) if m["trigger_kind"] == "ki_gelernt"]


def test_1443_lernlauf_mit_aenderung_sagt_was_neu_ist(db):
    from bewerbungs_assistent.services import elwosa
    vorher = {"bewertet": 8, "richtig": 6, "trefferquote_prozent": None}
    nachher = {"bewertet": 12, "richtig": 9, "trefferquote_prozent": 75.0}
    text = elwosa.gelernt_text(vorher, nachher)
    assert "4 weiteren Stellen" in text and "3-mal" in text and "75 %" in text
    mid = elwosa.gelernt_melden(db, vorher, nachher)
    m = next(x for x in db.get_elwosa_messages(limit=5) if x["id"] == mid)
    assert m["link_url"] == "pbp://einstellungen/ai" and "4 weiteren Stellen" in m["content"]


# ── die Hooks melden den richtigen Anlass ──────────────────────────

def _funktion(quelle: str, name: str) -> str:
    a = quelle.index(f"def {name}(")
    return quelle[a:quelle.index("\ndef ", a + 10)]


def test_1443_kontakte_und_dokumente_melden_sich_unter_eigenem_namen():
    q = DASHBOARD.read_text(encoding="utf-8-sig")
    kontakte = _funktion(q, "_run_extract_contacts")
    assert '_elwosa_speak_safe("kontakte_erkannt"' in kontakte
    assert '_elwosa_speak_safe("auto_dismiss_ran"' not in kontakte
    doks = _funktion(q, "_run_auto_classify_documents")
    assert '_elwosa_speak_safe("dokumente_eingeordnet"' in doks
    assert '_elwosa_speak_safe("mail_classify"' not in doks
    for name, art in (("_run_auto_classify_emails", "mails"), ("_run_auto_classify_documents", "dokumente_einordnen"),
                      ("_run_auto_deep_analysis", "dokumente")):
        assert f'_elwosa_arbeit_beginnt("{art}"' in _funktion(q, name), name


def test_1443_nachlernen_und_aussortieren_melden_beginn_und_ergebnis():
    basis = ROOT / "src" / "bewerbungs_assistent" / "services"
    nl = (basis / "ki_nachlernen.py").read_text(encoding="utf-8")
    assert 'arbeit_beginnt(db, "nachlernen"' in nl and "gelernt_melden(" in nl
    aa = (basis / "auto_aussortierung.py").read_text(encoding="utf-8")
    assert 'arbeit_beginnt(db, "aussortieren")' in aa and '"auto_dismiss_ran"' in aa
