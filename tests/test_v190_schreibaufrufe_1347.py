"""#1347: Das Dashboard meldete „gespeichert“, obwohl der Server abgelehnt hatte.

Rohe `fetch`-Aufrufe mit Schreibmethode prueften `response.ok` nicht; die
Erfolgsmeldung kam trotzdem. Seit 1.9.0 laufen alle Schreibaufrufe ueber die
Helfer aus `frontend/src/api.js`, die bei einer Ablehnung eine Ausnahme mit dem
Satz des Servers werfen. Der Node-Waechter `serverFehler.test.mjs` meldet jedes
neue rohe Schreib-`fetch`; hier wird er aufgerufen und seine Registrierung in der
CI geprueft.
"""
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
FRONTEND = REPO / "frontend" / "src"
NODE = shutil.which("node")


def _lesen(p: Path) -> str:
    return p.read_text(encoding="utf-8-sig")


def test_waechter_steht_in_der_ci():
    ci = _lesen(REPO / ".github" / "workflows" / "tests.yml")
    assert "node frontend/src/lib/serverFehler.test.mjs" in ci


@pytest.mark.skipif(NODE is None, reason="node fehlt")
def test_node_waechter_gruen():
    erg = subprocess.run(
        [NODE, "--test", str(FRONTEND / "lib" / "serverFehler.test.mjs")],
        cwd=REPO, capture_output=True, timeout=120,
    )
    ausgabe = erg.stdout.decode("utf-8", "replace") + erg.stderr.decode("utf-8", "replace")
    assert erg.returncode == 0, ausgabe[-3000:]


def test_api_helfer_uebersetzen_technische_texte():
    api = _lesen(FRONTEND / "api.js")
    assert 'from "./lib/serverFehler.js"' in api
    assert "`HTTP ${response.status}`" not in api, "kein „HTTP nnn“ mehr als Satz für den Menschen"
    # Beide Wege (api und optionalApi) geben Status und Antwort mit.
    assert api.count("fehler.status = response.status") == 2


def test_tasks_page_ohne_eigene_ungepruefte_helfer():
    t = _lesen(FRONTEND / "pages" / "TasksPage.jsx")
    assert "async function putJson" not in t and "async function patchJson" not in t
