"""#1441 (Entscheidung 09.12.2026): bei 390 px lesbar, nichts laeuft rechts aus dem Bild.

Je Hauptseite, mit dem Musterprofil (fiktiv) in einer isolierten Datenbank:

* die Seite laesst sich nicht seitlich schieben
  (`document.documentElement.scrollWidth <= innerWidth`);
* kein sichtbares Element endet rechts ausserhalb des Bildes. Die Seitenbreite
  allein reicht nicht (#1441: sie blieb trotz herausragendem Kopf bei 390 px,
  weil ein Elternteil abschneidet). Ausgenommen sind Bereiche, die sich
  sichtbar seitlich schieben lassen, und Text, den ein Elternteil mit
  Auslassungszeichen kuerzt (`truncate`).

Der Test wartet auf Zustaende (Hauptbereich und Profil geladen, Daten der Seite
da), nicht auf Zeit.
"""
from __future__ import annotations

import os
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest
import uvicorn

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import Error as PlaywrightError  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
SEITEN = ["dashboard", "profil", "suche", "stellen", "bewerbungen", "kontakte", "dokumente",
          "aufgaben", "kalender", "statistiken", "einstellungen"]

UEBERSTAND_JS = """() => {
  const iw = window.innerWidth;
  function ausgenommen(el) {
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      const st = getComputedStyle(p);
      if ((st.overflowX === "auto" || st.overflowX === "scroll") && p.scrollWidth > p.clientWidth + 1) return true;
      if ((st.overflowX === "hidden" || st.overflowX === "clip") && st.textOverflow === "ellipsis" && p.getBoundingClientRect().right <= iw + 1) return true;
    }
    return false;
  }
  const funde = [];
  for (const el of document.querySelectorAll("#root *")) {
    const st = getComputedStyle(el);
    if (st.visibility === "hidden" || st.display === "none" || Number(st.opacity) === 0) continue;
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height || r.right <= iw + 1) continue;
    if (el.closest("[role=dialog], #profile-onboarding-overlay, .sr-only")) continue;
    if (ausgenommen(el)) continue;
    const p = el.parentElement;
    if (p && p.getBoundingClientRect().right > iw + 1 && !ausgenommen(p)) continue;
    funde.push(el.tagName.toLowerCase() + "." + String(el.className || "").slice(0, 60)
      + " rechts=" + Math.round(r.right) + " | " + (el.innerText || "").slice(0, 30).replace(/\\n/g, " "));
  }
  return { iw, sw: document.documentElement.scrollWidth, funde };
}"""


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("pbp_1441")
    alt = os.environ.get("BA_DATA_DIR")
    os.environ["BA_DATA_DIR"] = str(tmp_path)
    sys.path.insert(0, str(REPO / "docs" / "screenshots"))
    import musterprofile
    from bewerbungs_assistent.database import Database
    import bewerbungs_assistent.dashboard as dash

    db = Database(db_path=tmp_path / "test.db")
    db.initialize()
    assert str(tmp_path) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    musterprofile.assert_isolated(db)
    musterprofile.seed_bob(db)
    pid = db.get_active_profile_id()
    db.set_user_preference(f"profile_onboarding_completed_{pid}", True)
    vorher = dash._db
    dash._db = db
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(dash.app, host="127.0.0.1", port=port, log_level="warning"))
    srv.install_signal_handlers = lambda: None
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(100):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=1)
            break
        except Exception:
            time.sleep(0.1)
    yield f"http://127.0.0.1:{port}", db
    srv.should_exit = True
    t.join(timeout=10)
    dash._db = vorher
    db.close()
    if alt is None:
        os.environ.pop("BA_DATA_DIR", None)
    else:
        os.environ["BA_DATA_DIR"] = alt


@pytest.fixture(scope="module")
def schmal(server):
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch(headless=True)
            ctx = b.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            yield ctx
            ctx.close()
            b.close()
    except PlaywrightError as exc:
        pytest.skip(f"Playwright/Chromium nicht verfuegbar: {exc}")


def _bereit(page, kuerzel):
    """Zustand: Hauptbereich da, Profil gelesen (das Kuerzel im Kopf ist das des Musterprofils), keine Ladeanzeige
    mehr im Hauptbereich, keine offenen Anfragen."""
    page.locator("main").first.wait_for(state="visible", timeout=15000)
    page.wait_for_function(
        "(k) => document.querySelector('#profile-switcher button span')?.textContent === k"
        " && !document.querySelector('main .animate-spin')",
        arg=kuerzel, timeout=15000)
    page.wait_for_load_state("networkidle", timeout=15000)


@pytest.mark.parametrize("seite", SEITEN)
def test_bei_390_px_ragt_nichts_rechts_heraus(server, schmal, seite):
    url, _db = server
    page = schmal.new_page()
    try:
        page.goto(f"{url}/#{seite}", wait_until="domcontentloaded")
        _bereit(page, (_db.get_profile() or {}).get("name", "?")[:1])
        erg = page.evaluate(UEBERSTAND_JS)
        assert erg["sw"] <= erg["iw"], f"{seite}: Seite laesst sich seitlich schieben ({erg['sw']} > {erg['iw']})"
        assert not erg["funde"], f"{seite}: rechts aus dem Bild: {erg['funde'][:8]}"
    finally:
        page.close()
