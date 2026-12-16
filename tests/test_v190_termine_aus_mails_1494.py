"""#1494: Termine aus Mails — uebliche Schreibweisen, "Am … um …" ist kein
Zitat, Ende aus "bis", Hinweis bei Datum ohne Uhrzeit.

Die 16 Schreibweisen stammen aus der Tabelle im Issue (gepruefte
uebliche Formen, kein gezaehlter Bestand). Alle Namen fiktiv.
"""
from datetime import datetime, timedelta

import pytest

from bewerbungs_assistent.services import email_service as es
from bewerbungs_assistent.services.email_service import (
    extract_meetings_from_email, strip_quoted_reply, termin_funde,
    termin_hinweis)

JAHR = datetime.now().year + 1  # immer in der Zukunft
J2 = JAHR % 100


def _mail(body, subject="Einladung zum Gespräch"):
    return {"subject": subject, "body_text": body, "body_html": "",
            "attachments": []}


SCHREIBWEISEN = [
    f"17.12.{JAHR} um 14:00 Uhr",
    f"17.12.{JAHR} 14:00",
    f"Donnerstag, 17. Dezember {JAHR}, 14:00 Uhr",
    f"17.12.{JAHR} um 14:00 bis 15:30 Uhr",
    f"17.12.{JAHR}, um 14:00 Uhr",
    f"17.12.{JAHR}, 14:00 Uhr",
    f"17.12.{JAHR} um 14 Uhr",
    f"17.12.{JAHR}, um 14 Uhr",
    f"17.12.{J2:02d} um 14:00 Uhr",
    f"Donnerstag, 17. Dezember {JAHR}, um 14:00 Uhr",
    f"Donnerstag, 17. Dezember {JAHR} um 14:00 Uhr",
    f"Donnerstag, den 17. Dezember {JAHR}, 14:00 Uhr",
    f"Donnerstag, dem 17.12.{JAHR}, um 14 Uhr",
    f"17. Dezember {JAHR}, 14:00 Uhr",
    f"Do., 17.12.{JAHR}, 14:00 Uhr",
    f"17.12.{JAHR} von 14:00 bis 15:30 Uhr",
]


@pytest.mark.parametrize("zeile", SCHREIBWEISEN)
def test_1494_alle_16_schreibweisen_ergeben_genau_einen_termin(zeile):
    body = f"wir laden Sie zum Gespräch ein:\n{zeile} in unserem Werk.\n"
    meetings = extract_meetings_from_email(_mail(body))
    assert len(meetings) == 1, (zeile, meetings)
    assert meetings[0]["start"] == datetime(JAHR, 12, 17, 14, 0).isoformat()


@pytest.mark.parametrize("zeile", [
    f"17.12.{JAHR} um 14:00 bis 15:30 Uhr",
    f"17.12.{JAHR} von 14:00 bis 15:30 Uhr",
    f"17.12.{JAHR}, 14:00 - 15:30 Uhr",
])
def test_1494_bis_wird_als_ende_uebernommen(zeile):
    meetings = extract_meetings_from_email(_mail(f"Termin: {zeile}"))
    assert meetings[0]["end"] == datetime(JAHR, 12, 17, 15, 30).isoformat()


def test_1494_ohne_ende_bleibt_eine_stunde():
    meetings = extract_meetings_from_email(_mail(f"Termin am 17.12.{JAHR} um 14:00 Uhr"))
    assert meetings[0]["end"] == datetime(JAHR, 12, 17, 15, 0).isoformat()


def test_1494_zweizeilig_datum_und_uhrzeit():
    body = f"Ihr Vorstellungsgespräch:\nDatum: 17.12.{JAHR}\nUhrzeit: 14:00 Uhr\nOrt: Werk 2\n"
    meetings = extract_meetings_from_email(_mail(body))
    assert [m["start"] for m in meetings] == [datetime(JAHR, 12, 17, 14, 0).isoformat()]


def test_1494_am_zeile_ist_kein_zitat():
    body = f"wir laden Sie zum Gespräch ein:\nAm 17.12.{JAHR} um 14:00 Uhr in unserem Werk.\n\nGruß\n"
    assert "14:00" in strip_quoted_reply(body)
    meetings = extract_meetings_from_email(_mail(body))
    assert meetings and meetings[0]["start"] == datetime(JAHR, 12, 17, 14, 0).isoformat()


@pytest.mark.parametrize("kopf", [
    "Am 28.07.2026 um 17:17 schrieb Erika Musterfrau:",
    "Am 28.07.2026 um 17:17 hat Erika Musterfrau geschrieben:",
    "Am 28.07.2026 um 17:17\nschrieb Erika Musterfrau <test@example.com>:",
])
def test_1494_echter_zitatkopf_wird_weiter_abgeschnitten(kopf):
    text = f"Eigener Text.\n{kopf}\nAlter Text mit Termin am 06.08.2026 um 16:00 Uhr."
    assert strip_quoted_reply(text).strip() == "Eigener Text."


def test_1494_zweites_datum_ist_keine_uhrzeit():
    """'17.12. bis 18.12.' darf nicht als 18:12 Uhr gelesen werden."""
    funde = termin_funde(f"Seminar vom 17.12.{JAHR} bis 18.12.{JAHR}")
    assert [f["start"] for f in funde] == [None, None]
    # Aufzaehlung: hinter dem ersten Datum steht direkt das zweite
    funde = termin_funde(f"Moegliche Tage: 17.12.{JAHR}, 18.12.{JAHR} oder 19.12.{JAHR}")
    assert [f["start"] for f in funde] == [None, None, None]
    # Ende der Spanne ist ein Datum, keine Uhrzeit
    funde = termin_funde(f"Workshop 17.12.{JAHR} um 9:00 bis 18.12.{JAHR}")
    assert funde[0]["start"] == datetime(JAHR, 12, 17, 9, 0)
    assert funde[0]["ende"] is None


def test_1494_zahl_ohne_uhr_ist_keine_uhrzeit():
    funde = termin_funde(f"Stand 17.12.{JAHR}, 3 Bewerber im Verfahren")
    assert funde[0]["start"] is None


def test_1494_ungueltige_uhrzeit_wird_verworfen():
    assert termin_funde(f"17.12.{JAHR} um 43:25 Uhr")[0]["start"] is None


def test_1494_betreff_belegt_den_termin():
    body = f"wir freuen uns, Sie am 17.12.{JAHR}, um 10 Uhr bei uns zu begrüßen."
    meetings = extract_meetings_from_email(_mail(body, "Einladung zum Vorstellungsgespräch"))
    assert meetings and meetings[0]["start"] == datetime(JAHR, 12, 17, 10, 0).isoformat()


# ---------------------------------------------------------------- Hinweis

def test_1494_hinweis_bei_datum_ohne_uhrzeit():
    mail = _mail(f"wir laden Sie zum Gespräch am 17.12.{JAHR} ein. Die Uhrzeit nennen wir noch.")
    meetings = extract_meetings_from_email(mail)
    assert not any(m.get("start") for m in meetings)
    hinweis = termin_hinweis(mail, meetings)
    assert hinweis and f"17.12.{JAHR}" in hinweis and "Uhrzeit nicht erkannt" in hinweis


def test_1494_kein_hinweis_wenn_termin_erkannt():
    mail = _mail(f"wir laden Sie zum Gespräch am 17.12.{JAHR} um 14:00 Uhr ein.")
    assert termin_hinweis(mail, extract_meetings_from_email(mail)) is None


def test_1494_kein_hinweis_ohne_terminvokabular():
    mail = _mail(f"Ihre Unterlagen sind am 17.12.{JAHR} eingegangen.", "Ihre Bewerbung")
    assert termin_hinweis(mail, extract_meetings_from_email(mail)) is None


def test_1494_kein_hinweis_fuer_vergangenes_datum():
    gestern = datetime.now() - timedelta(days=2)
    mail = _mail(f"Danke für das Gespräch am {gestern:%d.%m.%Y}.")
    assert termin_hinweis(mail, []) is None


def test_1494_kein_hinweis_aus_dem_zitat():
    mail = _mail("Danke, passt.\nAm 28.07.2026 um 17:17 schrieb X:\n"
                 f"> Gespräch am 17.12.{JAHR}, Uhrzeit folgt.")
    assert termin_hinweis(mail, []) is None


def test_1494_hinweis_steht_in_beiden_importwegen():
    """Mail-Upload und Dokument-Upload geben den Hinweis zurueck."""
    from pathlib import Path
    quelle = (Path(es.__file__).parents[1] / "dashboard.py").read_text(encoding="utf-8-sig")
    assert quelle.count('"termin_hinweis"') >= 2, "Hinweis fehlt in einem Importweg"
    front = Path(es.__file__).parents[3] / "frontend" / "src"
    for datei in ("components/EmailUploadButton.jsx",
                  "components/GlobalDocumentDropZone.jsx",
                  "pages/ApplicationsPage.jsx"):
        assert "termin_hinweis" in (front / datei).read_text(encoding="utf-8-sig"), datei
