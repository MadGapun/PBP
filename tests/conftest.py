"""Test fixtures for Bewerbungs-Assistent."""

import sys
import os
import tempfile
import pytest
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


# v1.7.28 (#969): die Berufs-Synonyme kommen aus einer fremden API.
# In der Suite bleibt der Weg zu — ein Suchlauf-Test darf nicht an einer
# Netzwerksperre haengen oder fremde Latenz messen. Tests, die das
# Verhalten pruefen, reichen einen eigenen Client herein.
os.environ.setdefault("PBP_BERUFE_LOOKUP", "0")

# #1090: der Suchlauf loest jetzt den Wohnort aus dem Profil auf. Kein Test
# fragt den echten Kartendienst; Tests, die Geocoding pruefen, setzen ein
# Testdoppel fuer `geocode_location`.
os.environ.setdefault("PBP_GEOCODING", "0")

# v1.7.148 (#1141): die Netzpruefung vor einer Jobsuche fragt echte Server.
# In der Suite gilt das Netz als da; die Tests der Pruefung selbst
# (test_v17148_netz_1141.py) nehmen die Variable heraus und reichen ein
# Testdoppel herein.
os.environ.setdefault("PBP_NETZ_PRUEFUNG", "0")

# H21 (#1087 G1): Wartungs- und Entwicklerwerkzeuge sind ohne Expertenmodus
# ausgeblendet. Die Suite ruft sie direkt ueber `server.mcp` auf; den
# Aus-Zustand prueft test_g1087_welle5_claude_seite.py ohne diese Variable.
os.environ.setdefault("BA_EXPERTENMODUS", "1")

# #1455 (H50): eine frische Datenbank startet mit drei Werkzeugpaketen. Die Suite
# ruft Werkzeuge aller Pakete direkt ueber `server.mcp` auf; die Vorgaben und das
# Umschalten prueft test_v190_werkzeugpakete_1455.py ohne diese Variable.
os.environ.setdefault("BA_WERKZEUGPAKETE", "alles")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_teardown(item):
    """A22 (#759): PBP-Hintergrund-Threads VOR den Fixture-Finalizern beenden.

    Jobsuche-/Watchdog-/Install-Threads (alle mit Namen "pbp-*") lebten
    sonst in db.close() hinein — SQLite-Use-after-close ueber Threads
    produzierte auf dem Linux-CI mal OperationalError, mal Segfault
    (exit 139). Als hookwrapper laeuft der Drain garantiert BEVOR
    irgendein Fixture (tmp_db & Co.) die DB schliesst — eine autouse-
    Fixture koennte das nicht zusichern (die wird zuerst aufgesetzt und
    damit zuletzt abgebaut). In Tests sind die Threads gemockt/kurzlebig;
    der 15s-Join ist nur das Sicherheitsnetz gegen Haenger.
    """
    import threading
    for t in threading.enumerate():
        if t.name.startswith("pbp-") and t is not threading.current_thread():
            t.join(timeout=15)
    # v1.7.18 (#915-Nachfix): Die Budget-Pool-Worker sind IDLE-Dauerlaeufer
    # und heissen deshalb bewusst NICHT "pbp-*" (ein Join auf sie liefe
    # immer in die vollen 15 s — das kostete die CI ueber eine halbe
    # Stunde und riss ihr Timeout). Richtige Bedingung ist LEERLAUF:
    # ohne laufenden Auftrag haelt kein Worker aktive DB-Arbeit.
    try:
        from bewerbungs_assistent.services.tool_budget import warte_auf_leerlauf
        warte_auf_leerlauf(timeout=10)
    except Exception:
        pass
    yield


@pytest.fixture(autouse=True)
def _update_ohne_vertraute_schluessel(monkeypatch, tmp_path_factory):
    """#1093: seit dem 03.10.2026 stehen die echten oeffentlichen Update-Schluessel im Code, und damit verlangt jedes Update eine
    Signatur. Die Tests bauen ihre Archive und Antworten ohne -- ohne diese Fixture bekaeme keiner eine `.sig`.

    Wer die Signaturpruefung testet, setzt eigene Schluessel (`monkeypatch.setattr(schluessel, "VERTRAUTE_SCHLUESSEL", ...)`) und signiert
    mit dem passenden geheimen. Dass die ausgelieferten Schluessel eingetragen und gueltig sind, prueft
    `test_v18_auto_update_schluessel_ausgeliefert.py` am Quelltext, nicht am Modul.
    """
    from bewerbungs_assistent.services.auto_update import schluessel
    monkeypatch.setattr(schluessel, "VERTRAUTE_SCHLUESSEL", {})
    # Seit dem Signieren ohne Angabe (03.10.2026) sucht der Archivbauer den Hauptschluessel am festen Ort und sichert
    # `update_schluessel.py sichern` nach OneDrive. Kein Test sieht den echten Ort oder die echte Sicherung: beide zeigen
    # auf Namen unter dem Pytest-Basisverzeichnis, die nicht angelegt werden. Tests, die sie brauchen, lenken selbst um.
    basis = tmp_path_factory.getbasetemp()
    monkeypatch.setenv("PBP_SIGNATUR_ORDNER", str(basis / "kein-signatur-ordner"))
    monkeypatch.setenv("PBP_SIGNATUR_SICHERUNG", str(basis / "keine-signatur-sicherung"))
    monkeypatch.delenv("PBP_UPDATE_SCHLUESSEL_DATEI", raising=False)


@pytest.fixture(autouse=True)
def _komponenten_ordner_nicht_echt(tmp_path_factory, monkeypatch):
    """#1130: kein Test fasst den echten Komponenten-Ordner an.

    `components_dir()` haengt an `get_data_dir().parent`. Setzt ein Test
    BA_DATA_DIR nicht, ist das der Installationsordner des Entwicklers --
    und seit start_install_job dort Reste loescht, koennte ein Test sie
    treffen. Der Ordner ist ein Name unter dem Pytest-Basisverzeichnis, der
    nicht angelegt wird; Tests, die etwas hineinschreiben, lenken selbst um.
    """
    from bewerbungs_assistent.services import components
    sandbox = tmp_path_factory.getbasetemp() / "komponenten-sandbox"
    monkeypatch.setattr(components, "components_dir", lambda: sandbox)


@pytest.fixture(autouse=True)
def _keine_echte_aufraeum_runde(request, monkeypatch):
    """#1139: der Planer-Takt startet die Aufraeum-Runde (Vorgabe taeglich, ohne letzten Lauf sofort faellig) als echten Hintergrund-Thread,
    der `run_auto_actions` ausfuehrt: Netz, lokale KI, Schreibzugriffe auf die Datenbank des Tests. Jeder Test, der `_tick` ruft (Sicherung,
    Lernen, Netzpruefung), startete sie ungewollt und liess sie beim Abbau weiterlaufen: db.close() unter einem laufenden Thread ist ein
    Absturz auf C-Ebene (Exit 139 im CI, 16.10.2026).

    Hier ersetzt ein Platzhalter das Starten. Wer die Runde pruefen will, ersetzt `run_auto_actions` selbst und wartet auf den Job
    (`test_v18_aufraeum_runde_1139.py`, von dieser Fixture ausgenommen).
    """
    if "test_v18_aufraeum_runde_1139.py" in request.node.nodeid:
        return
    from bewerbungs_assistent.services import automatik_scheduler
    monkeypatch.setattr(automatik_scheduler, "run_aufraeumen_now",
                        lambda *a, **k: {"status": "gestartet", "job_id": 0})


@pytest.fixture
def tmp_db(tmp_path):
    """Create a fresh temporary database."""
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    from bewerbungs_assistent.database import Database
    db = Database(db_path=tmp_path / "test.db")
    db.initialize()
    yield db
    db.close()
    if "BA_DATA_DIR" in os.environ:
        del os.environ["BA_DATA_DIR"]


@pytest.fixture
def sample_profile():
    """Sample profile data for testing."""
    return {
        "name": "Max Mustermann",
        "email": "max@example.com",
        "phone": "+49 171 1234567",
        "address": "Musterstrasse 42",
        "city": "Hamburg",
        "plz": "20095",
        "country": "Deutschland",
        "birthday": "1985-03-15",
        "nationality": "Deutsch",
        "summary": "Erfahrener IT-Consultant mit 10 Jahren Expertise in PLM.",
        "informal_notes": "Suche neue Herausforderung, gerne hybrid.",
        "preferences": {
            "stellentyp": "beides",
            "arbeitsmodell": "hybrid",
            "min_gehalt": 70000,
            "ziel_gehalt": 85000,
            "min_tagessatz": 700,
            "ziel_tagessatz": 900,
            "reisebereitschaft": "mittel",
            "umzug_moeglich": False,
        },
    }


@pytest.fixture
def sample_position():
    """Sample position data."""
    return {
        "company": "Tech GmbH",
        "title": "Senior PLM Consultant",
        "location": "Hamburg",
        "start_date": "2018-01",
        "end_date": "",
        "is_current": True,
        "employment_type": "festanstellung",
        "industry": "IT-Beratung",
        "description": "PLM-Einfuehrung und -Optimierung.",
        "tasks": "Kundenberatung, Systemkonfiguration, Schulungen",
        "achievements": "15 erfolgreiche PLM-Projekte, 30% Effizienzsteigerung",
        "technologies": "Windchill, SAP, Python",
    }


@pytest.fixture
def sample_project():
    """Sample STAR project data."""
    return {
        "name": "PLM-Migration Automotive",
        "description": "Migration von Legacy-System zu Windchill 12",
        "role": "Projektleiter",
        "situation": "Veraltetes PDM-System mit 500.000 Dokumenten",
        "task": "Migration auf Windchill 12 ohne Produktionsstillstand",
        "action": "Phasenweise Migration mit automatisierter Datenpruefung",
        "result": "100% Datenmigration, 0 Tage Ausfall, 20% schnellere Suchanfragen",
        "technologies": "Windchill 12, Python, REST API",
        "duration": "12 Monate",
    }


@pytest.fixture
def sample_jobs():
    """Sample job listings for testing."""
    return [
        {
            "hash": "abc123456789",
            "title": "PLM Consultant (m/w/d)",
            "company": "Siemens",
            "location": "Hamburg",
            "url": "https://example.com/job1",
            "source": "stepstone",
            "description": "PLM Consultant fuer Teamcenter Einfuehrung",
            "score": 8,
            "remote_level": "hybrid",
            "employment_type": "festanstellung",
        },
        {
            "hash": "def123456789",
            "title": "Junior Java Developer",
            "company": "StartupXY",
            "location": "Berlin",
            "url": "https://example.com/job2",
            "source": "indeed",
            "description": "Java Entwickler fuer Backend",
            "score": 2,
            "remote_level": "unbekannt",
            "employment_type": "festanstellung",
        },
    ]


@pytest.fixture(autouse=True)
def _netz_gesperrt(monkeypatch):
    """#1236: kein Test erreicht das Netz. Namensaufloesung und Verbindungen zu allem, was nicht lokal ist, werden abgewiesen
    (`tests/_netzsperre.py`), und ein Versuch -- auch einer, den der Code schluckt -- laesst den Test scheitern.

    Der API-Weg ruft im Fehlerfall `api.anthropic.com` auf; die Sperre haelt das auch dann, wenn der Entwickler einen echten
    Schluessel in der Umgebung hat. Ein Test, der das Netz braucht, braucht ein Testdoppel am Transport.
    """
    import _netzsperre
    _netzsperre.VERSUCHE.clear()
    _netzsperre.einschalten(monkeypatch)
    yield
    versuche = list(_netzsperre.VERSUCHE)
    _netzsperre.VERSUCHE.clear()
    assert not versuche, (
        "Dieser Test hat versucht, das Netz zu erreichen (in der Suite gesperrt): "
        + ", ".join(versuche) + ". Ein Testdoppel gehoert an den Transport.")


@pytest.fixture(autouse=True)
def _httpx_asynchron_offline(monkeypatch):
    """#1236: das Dashboard fragt beim Laden jeder Seite im Hintergrund nach einem Update (elwosa.de, api.github.com) und nach
    Hinweisen (raw.githubusercontent.com), ueber `httpx.AsyncClient`. Jeder Browser-Test hat das bisher still ins echte Netz
    geschickt -- und mit der Netzsperre scheitert er daran, dass er es versucht.

    Der asynchrone Client bleibt der echte, nur der Weg ins Netz fehlt: ein Ziel, das nicht lokal ist, antwortet sofort mit einem
    Verbindungsfehler, ohne einen Socket aufzumachen (die Update-Pruefung sagt "unbekannt", die Hinweise sind leer). Lokale Ziele
    (`localhost`, `127.0.0.1`, `::1`) und jeder Client mit eigenem Transport (`httpx.ASGITransport` gegen die App im selben Prozess,
    `httpx.MockTransport`) laufen unveraendert -- sie beruehren das Netz nie. Wer das Verhalten selbst pruefen will, reicht sein
    Testdoppel fuer `httpx.AsyncClient` herein (`monkeypatch.setattr("httpx.AsyncClient", ...)`): es ersetzt dieses hier fuer die
    Dauer seines Tests.
    """
    import httpx

    class _OhneNetz(httpx.AsyncClient):
        def __init__(self, *args, **kwargs):
            self._eigener_weg = kwargs.get("transport") is not None or bool(kwargs.get("mounts"))
            super().__init__(*args, **kwargs)

        async def send(self, request, *args, **kwargs):
            host = (request.url.host or "").lower()
            if not self._eigener_weg and host not in ("localhost", "127.0.0.1", "::1"):
                raise httpx.ConnectError("Testsuite: kein Netz (httpx.AsyncClient erreicht nur lokale Ziele)", request=request)
            return await super().send(request, *args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _OhneNetz)


@pytest.fixture(autouse=True)
def _api_weg_sauber(monkeypatch):
    """#1236: der API-Weg beginnt in jedem Test ohne Schluessel und ohne Rest des vorigen Tests.

    Der Entwickler hat `PBP_ANTHROPIC_API_KEY` in der Umgebung; ohne diese Fixture saehe jeder Test ihn. Wer den Weg pruefen
    will, setzt einen Schluessel mit `monkeypatch.setenv` und ein Testdoppel mit `api_backend.transport_setzen`. Pause, laufende
    Reserve und Zwischenspeicher der Modellliste leben im Prozess und werden vor und nach jedem Test geleert.
    """
    monkeypatch.delenv("PBP_ANTHROPIC_API_KEY", raising=False)
    from bewerbungs_assistent.services import api_backend
    api_backend.zuruecksetzen()
    yield
    api_backend.zuruecksetzen()
