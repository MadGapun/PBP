"""#1480: An "Bewerbungen" steht die Zahl der LAUFENDEN Bewerbungen, Faelliges dahinter.

Bis hierher zaehlte die Zahl nur faellige Nachfassungen (G61); war nichts faellig, stand am Eintrag nichts, auch bei
14 offenen Bewerbungen. Entscheidung 15.12.2026: laufend = alles ausser Archiv, angenommen und in_vorbereitung.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bewerbungs_assistent.services import bewerbung_status as bs  # noqa: E402
from bewerbungs_assistent.services import workspace_service as ws  # noqa: E402


def _bewerbungen(*status):
    return [{"id": str(i), "status": s} for i, s in enumerate(status)]


BESTAND = _bewerbungen(*(["beworben"] * 10 + ["eingangsbestaetigung", "interview", "interview_abgeschlossen",
                                               "in_vorbereitung", "angenommen", "abgelehnt", "zurueckgezogen",
                                               "abgelaufen", "arbeitgeber_ausgefallen"]))


def test_unterwegs_schliesst_archiv_angenommen_und_vorbereitung_aus():
    assert bs.unterwegs("beworben") and bs.unterwegs("Interview") and bs.unterwegs("angebot")
    for s in bs.ARCHIV + ("angenommen", "in_vorbereitung", "", None):
        assert not bs.unterwegs(s), s


def test_laeuft_bleibt_wie_es_war_und_beide_existieren():
    """8d: zwei aehnliche Fragen, zwei Funktionen - `laeuft` zaehlt die Vorbereitung weiter mit."""
    assert bs.laeuft("in_vorbereitung") and not bs.unterwegs("in_vorbereitung")
    assert not bs.laeuft("abgelehnt") and not bs.unterwegs("abgelehnt")


def test_zaehlung_wie_im_issue():
    laufend = ws._laufende_nach_status(BESTAND)
    assert sum(laufend.values()) == 13
    assert list(laufend) == ["beworben", "eingangsbestaetigung", "interview", "interview_abgeschlossen"]


def test_wort_und_titel_mit_und_ohne_faellige():
    assert ws._badge_kurz(0, 2, 0, 0, laufend=13)["bewerbungen"] == "laufen · 2 fällig"
    assert ws._badge_kurz(0, 0, 0, 0, laufend=13)["bewerbungen"] == "laufen"
    assert ws._badge_kurz(0, 0, 0, 0, laufend=1)["bewerbungen"] == "läuft"
    # Laeuft nichts, ist aber etwas faellig: die alte Anzeige bleibt (jede Zahl hat ihr Wort).
    assert ws._badge_kurz(0, 2, 0, 0, laufend=0)["bewerbungen"] == "fällig"
    assert "bewerbungen" not in ws._badge_kurz(0, 0, 0, 0, laufend=0)
    titel = ws._badge_titel(0, 2, {"active": 1}, {}, [], laufend=ws._laufende_nach_status(BESTAND))["bewerbungen"]
    assert titel.startswith("13 laufende Bewerbungen: 10 beworben, 1 Eingangsbestätigung, 1 Interview, ")
    assert titel.endswith("; 2 Nachfassungen sind fällig")


def test_die_zusammenfassung_setzt_die_zahl_der_laufenden():
    quelle = (ROOT / "src/bewerbungs_assistent/services/workspace_service.py").read_text(encoding="utf-8")
    assert '"applications_badge": format_nav_badge(sum(laufend.values()) or follow_up_summary["due"])' in quelle
