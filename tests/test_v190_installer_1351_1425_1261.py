"""#1351, #1425, #1261: Installer und Deinstaller sagen, was wirklich passiert ist.

- #1351: die Python-Datei wird vor dem Entpacken gegen ihre SHA-256 geprueft; die Ampel am Ende
  wird auch bei gescheitertem Funktionstest oder fehlender Sicherung gelb; der Unix-Deinstaller
  sichert ERST und fragt DANN getrennt (Wort LOESCHEN statt eines "j").
- #1425: scheitert das Entpacken, steht der Grund von Windows auf dem Bildschirm, nicht nur
  "als Administrator ausfuehren".
- #1261: der Weg zum Claude-Symbol nennt den Pfeil im Infobereich; das Backup des Deinstallers
  nimmt die Datenbank ueber die SQLite-Sicherungsfunktion (samt WAL), nicht die rohe Datei.

Die Verhaltenstests fuehren die echten Zeilen aus BAT und Shell-Skript aus, in einem Temp-Ordner.
Nichts davon beruehrt das Benutzerprofil.
"""
import hashlib
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BAT = ROOT / "INSTALLIEREN.bat"
DEINST = ROOT / "DEINSTALLIEREN.bat"
SH = ROOT / "installer" / "deinstallieren.sh"
POWERSHELL = shutil.which("powershell")
OHNE_FENSTER = 0x08000000 if os.name == "nt" else 0
nur_windows = pytest.mark.skipif(os.name != "nt", reason="braucht cmd.exe")
nur_powershell = pytest.mark.skipif(os.name != "nt" or not POWERSHELL, reason="braucht Windows PowerShell")


def _text(pfad):
    return pfad.read_text(encoding="utf-8", errors="replace")


def _abschnitt(von, bis, pfad=BAT):
    zeilen = _text(pfad).splitlines()
    a = next(i for i, z in enumerate(zeilen) if z.strip() == von)
    b = next(i for i, z in enumerate(zeilen) if i > a and z.strip() == bis)
    return "\n".join(zeilen[a:b + 1])


def _cmd(tmp_path, kopf, abschnitt, fuss="echo ENDE"):
    skript = tmp_path / "abschnitt.bat"
    text = ("@echo off\r\nsetlocal enabledelayedexpansion\r\n"
            f'set "LOGFILE={tmp_path / "log.txt"}"\r\n' + kopf.replace("\n", "\r\n") + "\r\n"
            + abschnitt.replace("\n", "\r\n") + "\r\n" + fuss.replace("\n", "\r\n") + "\r\n")
    skript.write_bytes(text.encode("utf-8"))
    r = subprocess.run(["cmd", "/d", "/c", str(skript)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=OHNE_FENSTER, timeout=120)
    return r.stdout


def _wal_db(pfad):
    """Eine Datenbank, deren letzter Eintrag nur im WAL steht (offene Verbindung, kein Checkpoint)."""
    con = sqlite3.connect(pfad)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA wal_autocheckpoint=0")
    con.execute("CREATE TABLE t (x TEXT)")
    con.execute("INSERT INTO t VALUES ('nur-im-wal')")
    con.commit()
    assert Path(str(pfad) + "-wal").stat().st_size > 0
    return con


# ══ #1351: Pruefsumme der Python-Datei ═══════════════════════════════

def test_1351_die_summe_steht_fest_und_wird_vor_dem_entpacken_geprueft():
    t = _text(BAT)
    m = re.search(r'set "PY_SHA256=([0-9a-f]+)"', t)
    assert m and len(m.group(1)) == 64
    assert t.index("goto :err_pruefsumme") < t.index("Expand-Archive -LiteralPath $env:PY_ZIP_PATH")
    i = t.index("\n:err_pruefsumme")
    block = t[i:i + 900]
    assert 'del "%PY_ZIP_PATH%"' in block and "exit /b 1" in block


@nur_windows
@pytest.mark.parametrize("passt", [True, False])
def test_1351_cmd_die_pruefsumme_laesst_nur_die_erwartete_datei_durch(tmp_path, passt):
    datei = tmp_path / "py.zip"
    datei.write_bytes(b"pbp-test-inhalt" * 100)
    summe = hashlib.sha256(datei.read_bytes()).hexdigest() if passt else "0" * 64
    abschnitt = _abschnitt('set "PY_SHA_IST="', "echo         [OK] Pruefsumme stimmt")
    kopf = f'set "PY_ZIP_PATH={datei}"\nset "PY_SHA256={summe.upper()}"'
    aus = _cmd(tmp_path, kopf, abschnitt, "echo ENDE\nexit /b 0\n:err_pruefsumme\necho FALSCHE-SUMME")
    if passt:
        assert "[OK] Pruefsumme stimmt" in aus and "ENDE" in aus and "FALSCHE-SUMME" not in aus, aus
    else:
        assert "FALSCHE-SUMME" in aus and "[OK] Pruefsumme stimmt" not in aus, aus


# ══ #1351: die Ampel folgt dem Ergebnis ═══════════════════════════════

@nur_windows
@pytest.mark.parametrize("selbsttest,sicherung,muss,darf_nicht", [
    ("1", "1", ["[GRUEN]"], ["[GELB]", "Funktionstest", "Sicherung der Datenbank"]),
    ("0", "1", ["[GELB]", "Der Funktionstest am Ende ist nicht bestanden"], ["[GRUEN]", "Sicherung der Datenbank"]),
    ("1", "0", ["[GELB]", "Die Sicherung der Datenbank vor dem Update ist nicht gelungen"],
     ["[GRUEN]", "Funktionstest am Ende"]),
])
def test_1351_cmd_ampel_wird_gelb_bei_test_oder_sicherung(tmp_path, selbsttest, sicherung, muss, darf_nicht):
    abschnitt = _abschnitt('set "AMPEL=GRUEN"', ":ampel_details")
    kopf = ('set "CLAUDE_FOUND=1"\nset "CLAUDE_OK=1"\nset "DASH_OK=1"\n'
            f'set "SELFTEST_OK={selbsttest}"\nset "SICHERUNG_OK={sicherung}"\nset "BACKUP_DB=C:\\x\\pbp.db"')
    aus = _cmd(tmp_path, kopf, abschnitt)
    assert "ENDE" in aus, aus
    for text in muss:
        assert text in aus, (text, aus)
    for text in darf_nicht:
        assert text not in aus, (text, aus)


def test_1351_selbsttest_und_sicherung_setzen_ihre_merker():
    t = _text(BAT)
    assert 'set "SELFTEST_OK=0"' in t and 'set "SELFTEST_OK=1"' in t
    assert 'set "SICHERUNG_OK=1"' in t and 'set "SICHERUNG_OK=0"' in t
    # Vorgabe vor der Sicherung, Ampel danach
    assert t.index('set "SICHERUNG_OK=1"') < t.index('set "AMPEL=GRUEN"')
    assert t.index('set "SELFTEST_OK=0"') < t.index('set "AMPEL=GRUEN"')


# ══ #1425: der Grund des gescheiterten Entpackens ═════════════════════

def test_1425_die_meldung_rät_nicht_mehr_zu_administratorrechten():
    t = _text(BAT)
    i = t.index("\n:err_extract\n")
    block = t[i:i + 1500]
    assert "Als Administrator ausfuehren" not in block
    assert "ENTPACK_GRUND" in block and "type" in block
    assert "So geht es weiter" in block


@nur_powershell
def test_1425_powershell_schreibt_den_grund_in_die_datei(tmp_path):
    zeile = next(z for z in _text(BAT).splitlines()
                 if z.startswith("powershell") and "Expand-Archive" in z)
    kaputt = tmp_path / "kaputt.zip"
    kaputt.write_bytes(b"das ist kein zip")
    grund = tmp_path / "grund.txt"
    befehl = zeile[zeile.index('-Command "') + 10:zeile.index('" 2>>')]
    env = dict(os.environ, PY_ZIP_PATH=str(kaputt), PYTHON_DIR=str(tmp_path / "py"),
               ENTPACK_GRUND=str(grund), PSModulePath="")
    r = subprocess.run([POWERSHELL, "-ExecutionPolicy", "Bypass", "-NoProfile", "-Command", befehl],
                       env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=OHNE_FENSTER, timeout=120)
    assert r.returncode == 1
    assert grund.exists() and grund.read_text(encoding="utf-8", errors="replace").strip()


@nur_windows
@pytest.mark.parametrize("mit_grund", [True, False])
def test_1425_cmd_die_fehlermeldung_zeigt_den_grund(tmp_path, mit_grund):
    grund = tmp_path / "grund.txt"
    if mit_grund:
        grund.write_text("Zugriff verweigert (Testgrund)", encoding="utf-8")
    abschnitt = _abschnitt(":err_extract", ":err_extract_weiter")
    aus = _cmd(tmp_path, f'set "ENTPACK_GRUND={grund}"', abschnitt)
    if mit_grund:
        assert "Grund laut Windows:" in aus and "Testgrund" in aus, aus
    else:
        assert "danach fehlt python.exe" in aus, aus


# ══ #1261: Pfeil im Infobereich ══════════════════════════════════════

def test_1261_der_weg_zum_claude_symbol_nennt_den_pfeil():
    t = _text(BAT)
    assert t.count("Pfeil links neben der Uhr") >= 3


# ══ #1261: Deinstaller sichert ueber die SQLite-Sicherungsfunktion ═════

def _deinst_python_code():
    zeile = next(z for z in _text(DEINST).splitlines() if "q.backup(z)" in z)
    return zeile[zeile.index('-c "') + 4:zeile.index('" "%DATA_DIR%')]


def test_1261_der_stand_wird_vor_dem_entfernen_der_runtime_gelesen():
    t = _text(DEINST)
    assert t.index("call :db_stand_sichern") < t.index("[5/7] Entferne Runtime-Dateien")
    assert "integrity_check" in t


def test_1261_die_sicherung_enthaelt_was_nur_im_wal_steht(tmp_path):
    quelle = tmp_path / "pbp.db"
    con = _wal_db(quelle)
    ziel = tmp_path / "stand.db"
    try:
        r = subprocess.run([sys.executable, "-c", _deinst_python_code(), str(quelle), str(ziel)],
                           capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stderr
        z = sqlite3.connect(ziel)
        assert z.execute("SELECT x FROM t").fetchall() == [("nur-im-wal",)]
        z.close()
    finally:
        con.close()


def test_1261_gegenprobe_eine_kaputte_datei_ist_kein_stand(tmp_path):
    quelle = tmp_path / "pbp.db"
    quelle.write_bytes(b"kein sqlite" * 100)
    r = subprocess.run([sys.executable, "-c", _deinst_python_code(), str(quelle), str(tmp_path / "s.db")],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode != 0


@nur_powershell
def test_1261_das_backup_nimmt_den_geprueften_stand(tmp_path):
    zeilen = _text(DEINST).splitlines()
    ab = next(i for i, z in enumerate(zeilen) if "Erstelle Backup" in z)
    zeile = next(z for z in zeilen[ab:] if "Compress-Archive" in z)
    start = zeile.index('-Command "') + 10
    befehl = zeile[start:zeile.index('" ', start) if '" ' in zeile[start:] else zeile.rindex('"')]
    daten = tmp_path / "daten"
    daten.mkdir()
    (daten / "pbp.db").write_bytes(b"roh")
    (daten / "pbp.db-wal").write_bytes(b"wal")
    (daten / "dokumente").mkdir()
    (daten / "dokumente" / "a.txt").write_text("x", encoding="utf-8")
    stand = tmp_path / "sicherung" / "pbp.db"
    stand.parent.mkdir()
    stand.write_bytes(b"gepruefter-stand")
    zipdatei = tmp_path / "backup.zip"
    env = dict(os.environ, DATA_DIR=str(daten), BACKUP_ZIP=str(zipdatei), SICHERUNG_DB=str(stand))
    r = subprocess.run([POWERSHELL, "-ExecutionPolicy", "Bypass", "-NoProfile", "-Command", befehl],
                       env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=OHNE_FENSTER, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    with zipfile.ZipFile(zipdatei) as z:
        namen = [n.replace("\\", "/") for n in z.namelist()]
        assert "pbp.db" in namen and not any(n.endswith("pbp.db-wal") for n in namen), namen
        assert any(n.endswith("a.txt") for n in namen), namen
        assert z.read("pbp.db") == b"gepruefter-stand"


# ══ #1351: Unix-Deinstaller ══════════════════════════════════════════

def test_1351_unix_erst_sichern_dann_getrennt_fragen():
    t = _text(SH)
    i_sichern = t.index("if sicherung_anlegen; then")
    i_frage = t.index("Tippe LOESCHEN")
    i_rm = t.index('rm -rf "$DATA_DIR"')
    assert i_sichern < i_frage < i_rm
    assert '[ "$DELETE_DATA" = "LOESCHEN" ]' in t
    # Gegenprobe: das alte "j" loescht nicht mehr
    assert 'Datenverzeichnis komplett loeschen? (j/n)' not in t


def _sh_python_code():
    t = _text(SH)
    a = t.index("PY_SICHERN='") + len("PY_SICHERN='")
    return t[a:t.index("\n'\n", a)]


def test_1351_unix_sicherung_enthaelt_wal_und_dateien(tmp_path):
    daten = tmp_path / "daten"
    daten.mkdir()
    (daten / "dokumente").mkdir()
    (daten / "dokumente" / "a.txt").write_text("x", encoding="utf-8")
    con = _wal_db(daten / "pbp.db")
    ziel = tmp_path / "sicherung.tar.gz"
    try:
        r = subprocess.run([sys.executable, "-c", _sh_python_code(), str(daten), str(ziel)],
                           capture_output=True, text=True, timeout=60)
        assert r.returncode == 0 and r.stdout.startswith("OK"), r.stdout + r.stderr
    finally:
        con.close()
    with tarfile.open(ziel, "r:gz") as t:
        namen = t.getnames()
        assert "bewerbungs-assistent-daten/dokumente/a.txt" in namen
        assert not any(n.endswith("-wal") for n in namen), namen
        t.extract("bewerbungs-assistent-daten/pbp.db", tmp_path / "aus", filter="data")
    z = sqlite3.connect(tmp_path / "aus" / "bewerbungs-assistent-daten" / "pbp.db")
    assert z.execute("SELECT x FROM t").fetchall() == [("nur-im-wal",)]
    z.close()


def test_1351_unix_gegenprobe_kaputte_datenbank_meldet_fehler(tmp_path):
    daten = tmp_path / "daten"
    daten.mkdir()
    (daten / "pbp.db").write_bytes(b"kein sqlite" * 100)
    r = subprocess.run([sys.executable, "-c", _sh_python_code(), str(daten), str(tmp_path / "s.tar.gz")],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode != 0 and "FEHLER" in r.stdout
