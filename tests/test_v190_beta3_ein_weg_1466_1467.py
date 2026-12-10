"""1.9.0-beta.3: eine Frage, eine Funktion — zwei Wege, die bis beta.2 getrennt rechneten.

#1466: `stelle_manuell_anlegen(dokument_id=...)` legt eine Stelle aus einer abgelegten Anzeige an und haengt das
Dokument als Anker an — ueber DENSELBEN Dienst wie das Dashboard (`services/stelle_aus_dokument`, #1459).
Unbekannte oder fremde Dokumente werden abgewiesen, ohne dass etwas halb angelegt wird.

#1467: die Suchbegriff-Vorschlaege aus dem Stellenbestand rechnet nur noch
`services/suchbegriff_vorschlag.aus_bestand`; `GET /api/keyword-suggestions` und das Werkzeug
`keyword_vorschlaege` fragen beide dort.

Isoliert ueber `_fuehrung_lage.Umgebung` (BA_DATA_DIR, Assert auf den DB-Pfad). Kein Ort mit Koordinaten, damit
keine Entfernung gerechnet (und kein Netz gefragt) wird; die lokale KI ist aus.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from _fuehrung_lage import Umgebung

WURZEL = Path(__file__).resolve().parent.parent
SRC = WURZEL / "src" / "bewerbungs_assistent"

ANZEIGE = """Stellenanzeige: Konstrukteur (m/w/d) Sondermaschinenbau
Musterfirma GmbH
Arbeitsort: Hamburg
Ihre Aufgaben: Konstruktion von Baugruppen mit CAD, Zeichnungserstellung.
Ihr Profil: Studium Maschinenbau, Erfahrung mit FEM.
Gehalt: 55.000 EUR
Mehr unter https://karriere.example.com/stellen/4711.
"""


@pytest.fixture
def u(monkeypatch):
    umg = Umgebung()
    monkeypatch.setattr(type(umg.db), "is_ki_feature_enabled", lambda self, *a, **k: False)
    umg.profil_voll()
    umg.suchbegriffe()
    yield umg
    umg.schliessen()


def _hochladen(u, name="stellenanzeige_konstrukteur.txt", inhalt=ANZEIGE):
    r = u.client.post("/api/documents/upload", files={"file": (name, inhalt.encode("utf-8"), "text/plain")})
    assert r.status_code == 200, r.text
    return r.json().get("id") or r.json().get("document_id")


def _anzahl_stellen(u):
    return len(u.db.get_active_jobs(exclude_applied=False))


# ---------------------------------------------------------------------------
# #1466 — Stelle aus Dokument: Werkzeug und Dashboard
# ---------------------------------------------------------------------------

def _befund(u, did, job_hash):
    """Was an der Verknuepfung beobachtbar ist — fuer beide Wege gleich gefragt."""
    from bewerbungs_assistent.services.stellen_anker import anker_status
    job = u.db.get_job(job_hash)
    dok = u.db.get_document(did)
    assert dok["linked_job_hash"], "das Dokument haengt an keiner Stelle"
    return {
        "verknuepft_mit_der_stelle": dok["linked_job_hash"] == u.db.resolve_job_hash(job["hash"]),
        "extraktion": dok["extraction_status"],
        "anker": anker_status(u.db, job)["anker"],
        "hat_anker": anker_status(u.db, job)["hat_anker"],
        "titel": job["title"], "firma": job["company"], "ort": job.get("location") or "",
        "beschreibung": job.get("description") or "",
        "quelle": job.get("source"),
    }


def _lauf(monkeypatch, weg):
    umg = Umgebung()
    try:
        monkeypatch.setattr(type(umg.db), "is_ki_feature_enabled", lambda self, *a, **k: False)
        umg.profil_voll()
        umg.suchbegriffe()
        did = _hochladen(umg)
        if weg == "rest":
            r = umg.client.post(f"/api/document/{did}/stelle-anlegen",
                                json={"titel": "Konstrukteur (m/w/d)", "firma": "Musterfirma GmbH"}).json()
            assert r["status"] == "angelegt", r
            h = r["stelle"]["hash"]
        else:
            r = umg.werkzeug("stelle_manuell_anlegen", {"titel": "Konstrukteur (m/w/d)", "firma": "Musterfirma GmbH",
                                                        "dokument_id": did})
            assert r["status"] == "angelegt", r
            assert r["dokument"] == {"id": did, "dateiname": "stellenanzeige_konstrukteur.txt", "verknuepft": True}
            assert "anker_warnung" not in r and "OHNE ANKER" not in r["nachricht"], r
            h = r["hash"]
        return _befund(umg, did, h), r
    finally:
        umg.schliessen()


def test_dieselbe_anzeige_ueber_werkzeug_und_rest_ergibt_dieselbe_verknuepfung(monkeypatch):
    rest, _ = _lauf(monkeypatch, "rest")
    werkzeug, antwort = _lauf(monkeypatch, "werkzeug")
    assert werkzeug == rest
    assert rest["verknuepft_mit_der_stelle"] is True and rest["hat_anker"] is True
    assert rest["anker"] == ["dokument"]
    assert rest["extraktion"] == "angewendet"
    assert "Konstruktion von Baugruppen" in rest["beschreibung"], "ohne beschreibung gilt der Text der Anzeige"
    assert antwort["anker"] == ["dokument"]


def test_werkzeug_mit_unbekanntem_dokument_legt_nichts_an(u):
    vorher = _anzahl_stellen(u)
    r = u.werkzeug("stelle_manuell_anlegen", {"titel": "Konstrukteur", "firma": "Musterfirma GmbH",
                                              "dokument_id": "gibtsnicht"})
    assert r["status"] == "nicht_gefunden" and r["fehler"]
    assert "nichts angelegt" in r["nachricht"]
    assert _anzahl_stellen(u) == vorher


def test_werkzeug_mit_dokument_eines_anderen_profils_legt_nichts_an(u):
    fremd = u.db.add_document({"filename": "fremde_anzeige.txt", "filepath": "", "doc_type": "stellenanzeige",
                               "extracted_text": ANZEIGE, "profile_id": "anderes-profil"})
    assert u.db.get_document(fremd)["profile_id"] == "anderes-profil"
    vorher = _anzahl_stellen(u)
    r = u.werkzeug("stelle_manuell_anlegen", {"titel": "Konstrukteur", "firma": "Musterfirma GmbH",
                                              "dokument_id": fremd})
    assert r["status"] == "nicht_gefunden", r
    assert "anderen Profil" in r["nachricht"]
    assert _anzahl_stellen(u) == vorher
    assert not u.db.get_document(fremd).get("linked_job_hash"), "das fremde Dokument bleibt unberuehrt"
    # der Dashboard-Weg sagt dasselbe
    assert u.client.post(f"/api/document/{fremd}/stelle-anlegen",
                         json={"titel": "a", "firma": "b"}).status_code == 404


def test_schon_verknuepftes_dokument_ergibt_keine_zweite_stelle(u):
    did = _hochladen(u)
    erst = u.werkzeug("stelle_manuell_anlegen", {"titel": "Konstrukteur (m/w/d)", "firma": "Musterfirma GmbH",
                                                 "dokument_id": did})
    assert erst["status"] == "angelegt"
    vorher = _anzahl_stellen(u)
    zweit = u.werkzeug("stelle_manuell_anlegen", {"titel": "Konstrukteur Sondermaschinen", "firma": "Andere AG",
                                                  "dokument_id": did, "force": True})
    assert zweit["status"] == "schon_angelegt" and zweit["stelle"]["hash"] == erst["hash"]
    assert _anzahl_stellen(u) == vorher


def test_dublette_laesst_das_dokument_unverknuepft_und_sagt_es(u):
    erste = _hochladen(u)
    r1 = u.werkzeug("stelle_manuell_anlegen", {"titel": "Konstrukteur (m/w/d)", "firma": "Musterfirma GmbH",
                                               "dokument_id": erste})
    assert r1["status"] == "angelegt"
    zweite = _hochladen(u, "anzeige_kopie.txt", ANZEIGE + "\nNoch einmal veroeffentlicht.\n")
    r2 = u.werkzeug("stelle_manuell_anlegen", {"titel": "Konstrukteur (m/w/d)", "firma": "Musterfirma GmbH",
                                               "dokument_id": zweite})
    assert r2["status"] != "angelegt", r2
    assert r2["dokument"]["verknuepft"] is False and r2["dokument"]["hinweis"]
    assert not u.db.get_document(zweite).get("linked_job_hash")


def test_ohne_dokument_bleibt_das_werkzeug_wie_es_war(u):
    r = u.werkzeug("stelle_manuell_anlegen", {"titel": "Konstrukteur", "firma": "Musterfirma GmbH",
                                              "url": "https://karriere.example.com/stellen/1"})
    assert r["status"] == "angelegt" and "dokument" not in r


def test_ein_weg_fuer_die_verknuepfung():
    """Waechter: Werkzeug und Dashboard pruefen und verknuepfen ueber dieselben Dienstfunktionen."""
    jobs = (SRC / "tools" / "jobs.py").read_text(encoding="utf-8")
    rumpf = jobs[jobs.index("def stelle_manuell_anlegen("):jobs.index("def _stelle_uebernehmen(")]
    assert "_sad.dokument_fuer_anlage(db, dokument_id)" in rumpf
    assert "_sad.nach_anlage_verknuepfen(db, dok, ergebnis)" in rumpf
    assert "linked_job_hash" not in rumpf, "kein zweiter Schreibweg fuer die Verknuepfung im Werkzeug"
    dienst = (SRC / "services" / "stelle_aus_dokument.py").read_text(encoding="utf-8")
    anlegen = dienst[dienst.index("def anlegen("):dienst.index("def verknuepfen(")]
    assert "dokument_id=dok[\"id\"]" in anlegen, "das Dashboard reicht das Dokument an das Werkzeug weiter"
    assert "_anker_setzen(" not in anlegen, "verknuepft wird im Werkzeug, nicht ein zweites Mal hier"


# ---------------------------------------------------------------------------
# #1467 — Suchbegriff-Vorschlaege aus dem Stellenbestand
# ---------------------------------------------------------------------------

GUT = "Berechnung mit Simulation und Festigkeit, Auslegung von Baugruppen. Simulation ist Kernaufgabe."
SCHLECHT = "Vertrieb und Akquise im Aussendienst, Vertrieb mit Provision."
NEUTRAL = "Allgemeine Fertigung in der Halle, Schichtbetrieb."


def _bestand(u, *, mit_bewerbungen=False):
    jobs = []
    for i in range(12):
        jobs.append({"hash": f"gut{i}", "title": f"Berechnungsingenieur {i}", "company": f"Muster Gut {i}",
                     "url": f"https://example.com/gut/{i}", "description": GUT, "source": "test", "score": 4})
        jobs.append({"hash": f"schlecht{i}", "title": f"Vertriebler {i}", "company": f"Muster Vertrieb {i}",
                     "url": f"https://example.com/schlecht/{i}", "description": SCHLECHT, "source": "test",
                     "score": 0})
    for i in range(4):
        jobs.append({"hash": f"neutral{i}", "title": f"Fertigung {i}", "company": f"Muster Halle {i}",
                     "url": f"https://example.com/neutral/{i}", "description": NEUTRAL, "source": "test",
                     "score": 2})
    u.db.save_jobs(jobs)
    if mit_bewerbungen:
        aktiv = u.db.get_active_jobs(exclude_applied=False)
        gute = [j for j in aktiv if j["title"].startswith("Berechnungsingenieur")][:4]
        for j in gute:
            u.db.add_application({"title": j["title"], "company": j["company"], "job_hash": j["hash"],
                                  "status": "beworben"})
        schlechte = [j for j in aktiv if j["title"].startswith("Vertriebler")][:4]
        for j in schlechte:
            u.db.dismiss_job(j["hash"], "falsches_fachgebiet")


@pytest.mark.parametrize("mit_bewerbungen", [False, True])
def test_route_und_werkzeug_liefern_dieselben_begriffe_in_derselben_reihenfolge(u, mit_bewerbungen):
    _bestand(u, mit_bewerbungen=mit_bewerbungen)
    seite = u.client.get("/api/keyword-suggestions").json()
    werkzeug = u.werkzeug("keyword_vorschlaege")
    assert seite["status"] == "ok", seite
    for feld in ("aktive_stellen", "gut_bewertet", "schlecht_bewertet", "datenquelle",
                 "vorschlaege_plus", "vorschlaege_ausschluss"):
        assert seite[feld] == werkzeug[feld], feld
    plus = [v["keyword"] for v in seite["vorschlaege_plus"]]
    assert "simulation" in plus, plus
    if not mit_bewerbungen:
        aus = [v["keyword"] for v in seite["vorschlaege_ausschluss"]]
        assert "vertrieb" in aus, aus
    else:
        assert seite["datenquelle"].startswith("Vergleich:"), seite["datenquelle"]


def test_die_schwellen_der_seite_bleiben(u):
    assert u.client.get("/api/keyword-suggestions").json()["status"] == "keine_jobs"
    u.db.save_jobs([{"hash": f"j{i}", "title": f"Stelle {i}", "company": "F", "url": f"https://example.com/{i}",
                     "description": "Konstruktion", "source": "test", "score": 4} for i in range(5)])
    r = u.client.get("/api/keyword-suggestions").json()
    assert r["status"] == "zu_wenig_jobs" and r["min_jobs"] == 20 and r["aktive_stellen"] == 5


def test_eine_rechnung_fuer_beide_wege():
    """Waechter: keine eigene Stoppwortliste und Zaehlung mehr in der Route; beide fragen `aus_bestand`."""
    dash = (SRC / "dashboard.py").read_text(encoding="utf-8-sig")
    rumpf = dash[dash.index("def api_keyword_suggestions"):]
    rumpf = rumpf[:rumpf.index("\n@app.")]
    assert "_sv.aus_bestand(_db)" in rumpf
    for verboten in ("_stopwords", "Counter", "most_common", "re.findall", "get_active_jobs"):
        assert verboten not in rumpf, verboten
    assert "duenne Wrapper" not in rumpf, "der alte Docstring stimmte nicht mehr"
    analyse = (SRC / "tools" / "analyse.py").read_text(encoding="utf-8")
    werkzeug = analyse[analyse.index("def keyword_vorschlaege("):]
    werkzeug = werkzeug[:werkzeug.index("@mcp.tool()")]
    assert "_sv.aus_bestand(db)" in werkzeug
    assert "good_words[term] += 1" not in werkzeug and "doc_freq" not in werkzeug
