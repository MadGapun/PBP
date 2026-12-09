"""#1268: Trefferquote von "Frag mich" auf den Fragen des Reviews und auf ungesehenen Alltagsfragen.

Die Mindestquoten sind der ERREICHTE Stand (9.12.2026), kein Ziel: das Ziel aus dem Issue (95 % unter den ersten drei,
85 % an erster Stelle) ist auf dem Pruefsatz nicht erreicht. Sinkt eine Quote, ist die Suche schlechter geworden; steigt
sie, die Zahl hier nachziehen. Die Fragen stehen in `tests/hilfe_fragen_1268.py`; der Pruefsatz darf nicht zum
Einstellen der Suche benutzt werden.

Stand (Top-1 / Top-3), vorher -> nachher:
  kommentar  33 % / 73 %  ->  67 % / 87 %
  pruefsatz  19 % / 38 %  ->  19 % / 41 %   (der Zuwachs kommt allein aus den bereinigten Wiki-Texten)
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from bewerbungs_assistent.services import hilfe_suche as hs

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hilfe_fragen_1268 import ERWARTET_FEHLEND, KOMMENTAR, PRUEFSATZ  # noqa: E402

# (Gruppe, Fragen, mindestens an erster Stelle, mindestens unter den ersten drei) - als Anzahl, nicht als Prozent
MINDEST = [
    ("kommentar", KOMMENTAR, 10, 13),
    ("pruefsatz", PRUEFSATZ, 6, 13),
]


@pytest.fixture(scope="module")
def wissen():
    return hs.laden()


def _rang(frage: str, erwartet: list[str], w) -> int:
    for r, t in enumerate(hs.suche(frage, wissen=w).treffer, 1):
        if any(t.abschnitt["id"].startswith(e) for e in erwartet):
            return r
    return 0


@pytest.mark.parametrize("name, fragen, min1, min3", MINDEST, ids=[m[0] for m in MINDEST])
def test_mindestquote(name, fragen, min1, min3, wissen):
    raenge = [_rang(f, e, wissen) for f, e in fragen]
    top1 = sum(r == 1 for r in raenge)
    top3 = sum(r > 0 for r in raenge)
    daneben = [f for (f, _), r in zip(fragen, raenge) if r == 0]
    assert top3 >= min3, f"{name}: {top3}/{len(fragen)} unter den ersten drei (mindestens {min3}); daneben: {daneben}"
    assert top1 >= min1, f"{name}: {top1}/{len(fragen)} an erster Stelle (mindestens {min1})"


def test_die_erwarteten_kennungen_gibt_es(wissen):
    ids = [a["id"] for a in wissen.abschnitte]
    for _, fragen, _, _ in MINDEST:
        for f, erwartet in fragen:
            assert any(i.startswith(e) for e in erwartet for i in ids), f"keine erwartete Kennung fuer {f!r}: {erwartet}"


def test_erwartet_fehlend_ist_getrennt_und_bricht_nicht(wissen):
    """Fragen zu Kosten und Limits von Claude: dazu gibt es noch keinen Text. Sie zaehlen nicht, die Suche muss sie aber
    ohne Fehler beantworten (welcher Status auch immer)."""
    assert len(ERWARTET_FEHLEND) >= 4
    gemessen = {f for f, _ in KOMMENTAR} | {f for f, _ in PRUEFSATZ}
    for frage in ERWARTET_FEHLEND:
        assert frage not in gemessen
        assert hs.suche(frage, wissen=wissen).status in {"gefunden", "unsicher", "nichts_gefunden", "ausserhalb"}
