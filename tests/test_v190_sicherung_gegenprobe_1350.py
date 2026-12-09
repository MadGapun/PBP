"""#1350 P5: Luecken, die der Gegenprobe-Katalog `sicherung` (scripts/mutationstest_auto_update.py) gefunden hat.

Beim ersten Lauf (09.12.2026) ueberlebten fuenf Eingriffe: keine Probe pruefte das Ergebnis von `quick_check`, eine
Kopie ohne Tabellen, ein beschaedigtes Dokumenten-ZIP und die Vormerkung einer verschwundenen Sicherung. (Der fuenfte,
mitgebrachte Laeufe, war durch `test_v1813_einspielen_ohne_geisterlauf_1447.py` gedeckt; die Datei stand nur nicht im
Katalog.) QA-Isolation: alles liegt in tmp_path, keine echte Datenbank.
"""
from __future__ import annotations

import sqlite3
import zipfile
from pathlib import Path


def test_leseprobe_nimmt_das_ergebnis_von_quick_check_ernst(tmp_path, monkeypatch):
    """Eine Kopie, die sich oeffnen laesst, aber Fehler meldet, ist keine Sicherung."""
    from bewerbungs_assistent.services import sicherung
    datei = tmp_path / "kopie.db"
    con = sqlite3.connect(str(datei))
    con.execute("CREATE TABLE t (x)")
    con.commit()
    con.close()

    class Antwort:
        def __init__(self, zeilen):
            self.zeilen = zeilen

        def fetchall(self):
            return self.zeilen

        def fetchone(self):
            return self.zeilen[0]

    class Verbindung:
        def execute(self, sql):
            if "quick_check" in sql:
                return Antwort([("row 3 missing from index i1",), ("wrong # of entries in index i1",)])
            return Antwort([(5,)])

        def close(self):
            pass

    monkeypatch.setattr(sicherung.sqlite3, "connect", lambda *a, **k: Verbindung())
    mangel = sicherung._datenbankkopie_pruefen(datei)
    assert mangel.startswith("Integritätsprüfung") and "row 3 missing" in mangel


def test_leseprobe_kopie_ohne_tabellen_ist_keine_sicherung(tmp_path):
    from bewerbungs_assistent.services import sicherung
    datei = tmp_path / "leer.db"
    con = sqlite3.connect(str(datei))
    con.execute("PRAGMA user_version=7")  # eine gueltige Datei, aber ohne eine einzige Tabelle
    con.commit()
    con.close()
    assert sicherung._datenbankkopie_pruefen(datei) == "die Kopie enthält keine Tabellen"


def test_zip_pruefung_erkennt_eine_beschaedigte_datei(tmp_path):
    """Richtige Zahl der Dateien, aber der Inhalt einer Datei ist kaputt (Pruefsumme)."""
    from bewerbungs_assistent.services import sicherung
    z = tmp_path / "d.zip"
    inhalt = b"LEBENSLAUF-" * 50
    with zipfile.ZipFile(z, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("P1/lebenslauf.pdf", inhalt)
    roh = bytearray(z.read_bytes())
    stelle = roh.find(inhalt)
    assert stelle > 0
    roh[stelle + 5] ^= 0xFF
    z.write_bytes(bytes(roh))
    mangel = sicherung._zip_pruefen(z, 1)
    assert "beschädigt" in mangel and "lebenslauf.pdf" in mangel


def test_vormerkung_einer_verschwundenen_sicherung_faellt(tmp_path):
    """Gibt es die vorgemerkte Sicherung nicht mehr, wird nichts eingespielt und die Vormerkung faellt - sonst
    versuchte es jeder Start erneut."""
    from bewerbungs_assistent.services import sicherung
    (tmp_path / "pbp.db").write_bytes(b"aktueller-stand")
    (tmp_path / sicherung.ORDNER).mkdir()
    name = "pbp-backup-2026-09-01_10-00-00-manuell.db"
    (tmp_path / sicherung.VORMERKUNG).write_text(name, encoding="utf-8")

    erg = sicherung.vorgemerkt_einspielen(tmp_path / "pbp.db")

    assert erg == {"status": "fehlt", "name": name}
    assert not (tmp_path / sicherung.VORMERKUNG).exists()
    assert (tmp_path / "pbp.db").read_bytes() == b"aktueller-stand"
    assert sicherung.vorgemerkt_einspielen(tmp_path / "pbp.db") is None


def test_scheitert_der_tausch_der_dokumente_kommt_der_alte_stand_zurueck(tmp_path, monkeypatch):
    """Erst Nebenordner, dann tauschen: scheitert der zweite Schritt, liegt der bisherige Ordner wieder an seinem Platz."""
    import os
    from bewerbungs_assistent.services import sicherung
    ziel = tmp_path / "dokumente"
    (ziel / "P1").mkdir(parents=True)
    (ziel / "P1" / "alt.txt").write_text("bleibt", encoding="utf-8")
    z = tmp_path / "d.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("P1/neu.txt", "neu")
    echt = os.replace

    def ersetzen(a, b):
        if Path(a).name == "dokumente.einspielen":
            raise OSError("Datei in Benutzung")
        return echt(a, b)

    monkeypatch.setattr(sicherung.os, "replace", ersetzen)
    try:
        sicherung._dokumente_einspielen(z, ziel)
    except OSError:
        pass
    else:
        raise AssertionError("der Fehler beim Tauschen muss nach aussen gehen")
    assert (ziel / "P1" / "alt.txt").read_text(encoding="utf-8") == "bleibt"
    assert not (tmp_path / "dokumente.alt").exists() and not (tmp_path / "dokumente.einspielen").exists()


def test_ohne_sicherung_des_aktuellen_stands_wird_nichts_vorgemerkt(tmp_path, monkeypatch):
    from bewerbungs_assistent.services import sicherung

    class Db:
        db_path = tmp_path / "pbp.db"

    (tmp_path / sicherung.ORDNER).mkdir()
    name = "pbp-backup-2026-09-01_10-00-00-manuell.db"
    (tmp_path / sicherung.ORDNER / name).write_bytes(b"x")
    monkeypatch.setattr(sicherung, "sichern", lambda db, anlass="manuell", **k: {
        "status": "kein_platz", "fehler": "Zu wenig Speicherplatz."})
    erg = sicherung.vormerken(Db(), name)
    assert erg["status"] == "fehler" and "nichts vorgemerkt" in erg["fehler"]
    assert not (tmp_path / sicherung.VORMERKUNG).exists()
