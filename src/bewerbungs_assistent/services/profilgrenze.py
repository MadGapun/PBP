"""Profilgrenze (#1338): Bewerbungen und Aufgaben gehoeren dem aktiven Profil.

PBP kann mehrere Profile fuehren. Die Kennungen sind kurz; mit der Kennung
einer Bewerbung aus Profil A liess sich aus Profil B heraus diese Bewerbung
lesen, aendern und loeschen (`get_application` prueft das Profil nur, wenn es
mitgegeben wird). Hier steht die Regel EINMAL:

- die Funktionen `bewerbung_des_aktiven_profils` und `aufgabe_des_aktiven_profils` (unten)
  sind die Leser fuer Werkzeuge und Routen.
- `fremd(db, art, kennung)` sagt, ob eine Kennung einem ANDEREN Profil gehoert.
  Die Werkzeug-Huelle (`tools/__init__.py`) und die Middleware des Dashboards
  antworten dann genau so wie bei einer unbekannten Kennung.

Eine Zeile ohne Profil (Altbestand vor der Profil-Spalte) gehoert jedem Profil,
wie bisher in `get_application(..., profile_id=...)` und `list_tasks`.

Ein Waechter-Test (`tests/test_v190_profilgrenze_1338.py`) meldet jeden Aufruf
von `get_application`/`get_task` ohne Profil in `tools/` und `dashboard.py`.
"""
from __future__ import annotations

import re

#: Parameter der Werkzeuge, die eine Kennung tragen, und ihre Art.
PARAMETER = {
    "bewerbung_id": "bewerbung",
    "application_id": "bewerbung",
    "todo_id": "aufgabe",
}

#: Die Antwort bei einer fremden Kennung — dieselbe wie bei einer unbekannten.
ANTWORT = {
    "bewerbung": "Bewerbung nicht gefunden.",
    "aufgabe": "Todo nicht gefunden.",
}

#: Routen des Dashboards mit einer Kennung im Pfad.
_PFADE = (
    (re.compile(r"^/api/applications?/([^/]+)"), "bewerbung"),
    (re.compile(r"^/api/tasks/([^/]+)"), "aufgabe"),
)


def _eigentuemer(db, art: str, kennung: str) -> tuple[bool, str]:
    """(gibt es die Zeile?, ihr Profil oder "")."""
    conn = db.connect()
    if art == "bewerbung":
        row = conn.execute("SELECT profile_id FROM applications WHERE id=?", (kennung,)).fetchone()
        if not row:
            return False, ""
        return True, row[0] or ""
    row = conn.execute(
        "SELECT t.profile_id, a.profile_id FROM tasks t "
        "LEFT JOIN applications a ON a.id = t.application_id WHERE t.id=?",
        (kennung,)).fetchone()
    if not row:
        return False, ""
    return True, row[0] or row[1] or ""


def fremd(db, art: str, kennung) -> bool:
    """Gehoert die Kennung einem anderen als dem aktiven Profil?"""
    if not kennung or not isinstance(kennung, str):
        return False
    gibt_es, profil = _eigentuemer(db, art, kennung)
    if not gibt_es or not profil:
        return False
    return profil != (db.get_active_profile_id() or "")


def bewerbung_des_aktiven_profils(db, app_id) -> dict | None:
    """Die Bewerbung, wenn sie dem aktiven Profil gehoert, sonst None (wie unbekannt)."""
    if not app_id or fremd(db, "bewerbung", app_id):
        return None
    return db.get_application(app_id)


def aufgabe_des_aktiven_profils(db, task_id) -> dict | None:
    """Die Aufgabe, wenn sie dem aktiven Profil gehoert, sonst None (wie unbekannt)."""
    if not task_id or fremd(db, "aufgabe", task_id):
        return None
    return db.get_task(task_id)


def fremder_parameter(db, argumente: dict) -> str:
    """Art der ersten fremden Kennung in den Argumenten eines Werkzeugs, sonst ""."""
    for name, art in PARAMETER.items():
        if fremd(db, art, argumente.get(name)):
            return art
    return ""


def fremder_pfad(db, pfad: str) -> str:
    """Art der fremden Kennung im Pfad einer Dashboard-Route, sonst ""."""
    for muster, art in _PFADE:
        m = muster.match(pfad or "")
        if m and fremd(db, art, m.group(1)):
            return art
    return ""


#: Antwort des Dashboards bei einer fremden Kennung — wie die Routen bei einer unbekannten.
ROUTEN_ANTWORT = {
    "bewerbung": "Bewerbung nicht gefunden",
    "aufgabe": "Nicht gefunden",
}


class ProfilgrenzeMiddleware:
    """ASGI: eine Route mit der Kennung eines anderen Profils antwortet 404 wie bei einer unbekannten (#1338)."""

    def __init__(self, app, db_getter=None):
        self.app = app
        self._db_getter = db_getter

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            db = self._db_getter() if self._db_getter else None
            art = ""
            if db is not None:
                try:
                    art = fremder_pfad(db, scope.get("path", ""))
                except Exception:  # noqa: BLE001 — ohne Datenbank entscheidet die Route selbst
                    art = ""
            if art:
                import json
                body = json.dumps({"error": ROUTEN_ANTWORT[art]}, ensure_ascii=False).encode("utf-8")
                await send({"type": "http.response.start", "status": 404,
                            "headers": [(b"content-type", b"application/json"),
                                        (b"content-length", str(len(body)).encode())]})
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)
