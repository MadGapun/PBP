"""Gemeinsame Hilfen fuer die Tests der Fuehrung (#1364, #1366, #1367, #1370).

Eine isolierte Umgebung (BA_DATA_DIR, Server neu geladen) und Bausteine,
die eine Lage in die Datenbank schreiben. Kein Test erreicht den echten
Server oder die echte Datenbank.
"""
import asyncio
import importlib
import os
import shutil
import tempfile
from datetime import datetime, timedelta

VOLLES_PROFIL = {
    "name": "Erika Musterfrau",
    "email": "test@example.com",
    "phone": "+49 40 123456",
    "address": "Musterweg 1",
    "summary": "Erfahrene Konstrukteurin",
    "preferences": {"stellentyp": "festanstellung"},
}


class Umgebung:
    def __init__(self):
        self.tmpdir = tempfile.mkdtemp(prefix="pbp_fuehrung_")
        os.environ["BA_DATA_DIR"] = self.tmpdir
        import bewerbungs_assistent.database as _db_mod
        importlib.reload(_db_mod)
        import bewerbungs_assistent.server as _srv_mod
        importlib.reload(_srv_mod)
        self.db = _srv_mod.db
        assert str(self.tmpdir) in str(self.db.db_path), f"DB nicht isoliert: {self.db.db_path}"
        self.mcp = _srv_mod.mcp
        import bewerbungs_assistent.dashboard as dash
        dash._db = self.db
        from fastapi.testclient import TestClient
        self.client = TestClient(dash.app)

    def schliessen(self):
        self.db.close()
        shutil.rmtree(self.tmpdir, ignore_errors=True)
        os.environ.pop("BA_DATA_DIR", None)

    # -- Werkzeuge ---------------------------------------------------------
    def werkzeug(self, name, args=None):
        async def _run():
            tool = await self.mcp.get_tool(name)
            res = await tool.run(args or {})
            return getattr(res, "structured_content", res)
        erg = asyncio.run(_run())
        return erg["result"] if isinstance(erg, dict) and set(erg) == {"result"} else erg

    def fuehrung(self):
        return self.client.get("/api/workspace-summary").json()["readiness"]

    def stufen(self):
        """Stufe aus Dashboard-Karte und aus profil_status (Claude)."""
        karte = self.fuehrung()["stage"]
        claude = self.werkzeug("profil_status").get("naechste_stufe")
        return karte, claude

    # -- Lage aufbauen -----------------------------------------------------
    def profil_voll(self):
        self.db.save_profile(dict(VOLLES_PROFIL))
        self.db.add_position({"company": "Musterfirma", "title": "Konstrukteurin", "start_date": "2020-01"})
        self.db.add_education({"institution": "Hochschule Nord", "degree": "Bachelor"})
        self.db.add_skill({"name": "CAD", "category": "tool"})

    def suchbegriffe(self):
        self.db.set_search_criteria("keywords_muss", ["konstruktion"])

    def quellen(self, *keys):
        self.db.set_profile_setting("active_sources", list(keys or ["bundesagentur"]))

    def gesucht_vor(self, tage):
        self.db.set_profile_setting("last_search_at",
                                    (datetime.now() - timedelta(days=tage)).strftime("%Y-%m-%dT%H:%M:%S"))

    def stellen(self, anzahl, start=0):
        hashes = []
        jobs = []
        for i in range(start, start + anzahl):
            h = f"fz{i:010d}"
            hashes.append(h)
            jobs.append({"hash": h, "title": f"Konstrukteur {i}", "company": "Musterfirma",
                         "location": "Hamburg", "url": f"https://example.com/{h}", "source": "bundesagentur",
                         "description": "Konstruktion von Anlagen " * 5, "score": 5})
        self.db.save_jobs(jobs)
        return hashes

    def bewerbung(self, titel="Konstrukteur", status="beworben"):
        return self.db.add_application({"title": titel, "company": "Musterfirma", "status": status,
                                        "applied_at": datetime.now().date().isoformat()})

    def nachfassung(self, tage_von_heute):
        app_id = self.bewerbung("Nachfass-Fall")
        self.db.add_follow_up(app_id, (datetime.now() + timedelta(days=tage_von_heute)).date().isoformat())
        return app_id
