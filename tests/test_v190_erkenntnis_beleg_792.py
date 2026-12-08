"""#792 Punkt 4: in der Liste „Gelernte Aussagen“ steht zu jeder Aussage, worauf sie beruht.

Die Felder liefert `/api/learning/insights` seit #799 (`evidenz`, `konfidenz`,
`belegt_durch_n`); bis 1.8.14 zeigte die Liste nur den Titel. Geprueft wird,
dass die Felder ankommen und die Liste sie zeichnet. Die Darstellung selbst
(Stufen, Belegzeilen) prueft `frontend/src/lib/lernBeleg.test.mjs`.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
FRONTEND = REPO / "frontend" / "src"


@pytest.fixture()
def dashboard(monkeypatch, tmp_path):
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from fastapi.testclient import TestClient
    import bewerbungs_assistent.dashboard as dash
    from bewerbungs_assistent.database import Database
    db = Database(db_path=tmp_path / "pbp.db")
    db.initialize()
    assert str(tmp_path) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    db.save_profile({"name": "Beispiel Person"})
    monkeypatch.setattr(dash, "_db", db)
    yield TestClient(dash.app), db
    db.close()
    os.environ.pop("BA_DATA_DIR", None)


def test_api_liefert_beleg_je_aussage(dashboard):
    tc, db = dashboard
    db.upsert_learning_insight({
        "kind": "dismiss_pattern", "scope": "strategie",
        "title": "Tendenz: Bei 30 % deiner Aussortierungen war 'zu_weit_entfernt' ein Grund (12 von 40).",
        "details": {"evidenz": {"grund": "zu_weit_entfernt", "anzahl": 12, "gesamt_aussortiert": 40},
                    "konfidenz": 0.55, "belegt_durch_n": 12, "quelle": "regelbasiert"},
        "score": 0.55, "app_version": "test",
    })
    items = tc.get("/api/learning/insights?only_active=0&limit=20").json()["insights"]
    assert len(items) == 1
    it = items[0]
    assert it["belegt_durch_n"] == 12
    assert it["konfidenz"] == 0.55
    assert it["evidenz"]["grund"] == "zu_weit_entfernt"


def test_liste_zeichnet_den_beleg():
    seite = (FRONTEND / "pages" / "SettingsPage.jsx").read_text(encoding="utf-8-sig")
    block = seite[seite.index("function LernprotokollSection"):]
    block = block[:block.index("\nfunction ", 10)]
    assert "<ErkenntnisBeleg insight={it} />" in block
    komp = (FRONTEND / "components" / "ErkenntnisBeleg.jsx").read_text(encoding="utf-8-sig")
    assert "belegKopf(insight)" in komp and "belegZeilen(insight?.evidenz)" in komp
