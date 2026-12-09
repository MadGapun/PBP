"""#1459 im Browser: je Dateityp auf der Startseite ablegen, dann weiter — gegen das GEBAUTE Bundle.

* PDF und Text mit einer Stellenanzeige: PBP erkennt sie, „Stelle anlegen“ zeigt, was es gelesen hat, der Mensch legt
  an; die Stelle traegt das Dokument als Anker (#766).
* Bild (Bildschirmfoto einer Anzeige): ohne lesbaren Text ist PBP nicht sicher, der Mensch waehlt „Stellenanzeige“,
  traegt Titel und Firma ein und legt an — auch hier ist das Bild der Anker.
* Mail (.eml): geht ueber den Mail-Weg und sagt, wohin sie gehoert.

Isoliert ueber `_fuehrung_lage.Umgebung` (BA_DATA_DIR, Assert auf den DB-Pfad), eigener Port. Gewartet wird auf
Zustaende (Ergebniszeilen, Hinweise, Antwort des Servers), nicht auf Zeit. Keine echten Firmen: Musterfirma GmbH.
"""
from __future__ import annotations

import io
import struct
import zlib

import pytest

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import expect  # noqa: E402

from test_1365_schritt_leiste_browser import _einrichtung_zu, browser, live  # noqa: E402,F401

ANZEIGE = (
    "Stellenanzeige: Konstrukteur (m/w/d) Sondermaschinenbau\n"
    "Musterfirma GmbH\n"
    "Arbeitsort: Hamburg\n"
    "Ihre Aufgaben: Konstruktion von Baugruppen mit CAD und Zeichnungserstellung.\n"
    "Ihr Profil: Studium Maschinenbau, Erfahrung mit FEM.\n"
)

EML = (
    "From: Personalabteilung <hr@example.com>\r\n"
    "To: bewerber@example.com\r\n"
    "Subject: Ihre Bewerbung als Konstrukteur\r\n"
    "Date: Tue, 01 Dec 2026 10:00:00 +0100\r\n"
    "Message-ID: <ablage1459@example.com>\r\n"
    "Content-Type: text/plain; charset=utf-8\r\n"
    "\r\n"
    "Guten Tag,\r\nvielen Dank fuer Ihre Bewerbung als Konstrukteur bei der Musterfirma GmbH.\r\n"
).encode("utf-8")


def _pdf(text: str) -> bytes:
    from fpdf import FPDF
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=11)
    for zeile in text.splitlines():
        pdf.multi_cell(0, 6, zeile, new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def _png() -> bytes:
    """Ein kleines, gueltiges PNG (grau) — ein Bildschirmfoto ohne lesbaren Text."""
    breite = hoehe = 4
    roh = b"".join(b"\x00" + b"\x80\x80\x80" * breite for _ in range(hoehe))

    def block(art, daten):
        return struct.pack(">I", len(daten)) + art + daten + struct.pack(">I", zlib.crc32(art + daten) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + block(b"IHDR", struct.pack(">IIBBBBB", breite, hoehe, 8, 2, 0, 0, 0))
            + block(b"IDAT", zlib.compress(roh)) + block(b"IEND", b""))


def _seite(u, browser):
    _einrichtung_zu(u)
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    page.goto(u.url + "/#dashboard", wait_until="domcontentloaded")
    # Der Bereich "Dokumente importieren" ist eingeklappt voreingestellt: aufklappen wie ein Mensch.
    page.get_by_role("button", name="Dokumente importieren", exact=True).click(timeout=15000)
    eingabe = page.locator('input[type="file"][multiple][accept*=".eml"]')
    eingabe.wait_for(state="attached", timeout=15000)
    return page, eingabe


def _ablegen(eingabe, name, mime, inhalt):
    eingabe.set_input_files(files=[{"name": name, "mimeType": mime, "buffer": inhalt}])


def _stelle_zum_dokument(page, dateiname):
    """Die Stelle, an der dieses Dokument haengt — wie der Server sie liest."""
    return page.evaluate(
        """async (name) => {
            const docs = await (await fetch('/api/documents')).json();
            const liste = Array.isArray(docs) ? docs : (docs.documents || []);
            const d = liste.find((x) => x.filename === name);
            if (!d) return null;
            const v = await (await fetch('/api/document/' + d.id + '/stelle-vorschlag')).json();
            return v.schon_angelegt;
        }""", dateiname)


def _anlegen_und_pruefen(page, u, zeile, dateiname, *, titel=None, firma=None):
    zeile.locator("[data-ablage-stelle]").click()
    formular = zeile.locator("[data-stelle-aus-anzeige]")
    expect(formular.locator("[data-stelle-hinweis]")).to_be_visible(timeout=15000)
    if titel is not None:
        formular.locator('[data-stelle-feld="titel"]').fill(titel)
    if firma is not None:
        formular.locator('[data-stelle-feld="firma"]').fill(firma)
    formular.locator("[data-stelle-anlegen]").click()
    ok = formular.locator('[data-stelle-ergebnis="ok"]')
    expect(ok).to_contain_text("Die Anzeige hängt als Beleg an ihr.", timeout=20000)
    expect(ok.locator("[data-stelle-oeffnen]")).to_have_count(1)
    stelle = _stelle_zum_dokument(page, dateiname)
    assert stelle and stelle["hash"], f"keine Stelle am Dokument {dateiname}"
    from bewerbungs_assistent.services.stellen_anker import anker_status
    job = u.db.get_job(stelle["hash"])
    assert "dokument" in anker_status(u.db, job)["anker"], "das Dokument ist der Anker (#766)"
    return stelle


@pytest.mark.parametrize("art", ["pdf", "txt"])
def test_anzeige_als_datei_wird_zur_stelle_mit_dem_dokument_als_anker(live, browser, art):
    u = live
    u.profil_voll(); u.suchbegriffe(); u.quellen("bundesagentur")
    page, eingabe = _seite(u, browser)
    try:
        name = f"anzeige_konstrukteur.{art}"
        inhalt = _pdf(ANZEIGE) if art == "pdf" else ANZEIGE.encode("utf-8")
        _ablegen(eingabe, name, "application/pdf" if art == "pdf" else "text/plain", inhalt)
        zeile = page.locator("[data-ablage-ergebnis]").filter(has_text=name)
        expect(zeile).to_have_attribute("data-ablage-art", "stellenanzeige", timeout=20000)
        # vor dem Klick ist nichts angelegt
        assert _stelle_zum_dokument(page, name) is None
        zeile.locator("[data-ablage-stelle]").click()
        formular = zeile.locator("[data-stelle-aus-anzeige]")
        # PBP zeigt, was es gelesen hat — der Mensch sieht es vor dem Anlegen
        expect(formular.locator('[data-stelle-feld="firma"]')).to_have_value("Musterfirma GmbH", timeout=15000)
        expect(formular.locator('[data-stelle-feld="titel"]')).to_have_value("Konstrukteur (m/w/d) Sondermaschinenbau")
        expect(formular.locator("[data-stelle-hinweis]")).to_contain_text("Aus der Anzeige gelesen")
        assert _stelle_zum_dokument(page, name) is None, "das Formular legt nichts an"
        formular.locator("[data-stelle-anlegen]").click()
        expect(formular.locator('[data-stelle-ergebnis="ok"]')).to_contain_text("angelegt", timeout=20000)
        stelle = _stelle_zum_dokument(page, name)
        assert stelle and stelle["firma"] == "Musterfirma GmbH"
        from bewerbungs_assistent.services.stellen_anker import anker_status
        assert "dokument" in anker_status(u.db, u.db.get_job(stelle["hash"]))["anker"]
        # der naechste Schritt: die Stelle oeffnen
        formular.locator("[data-stelle-oeffnen]").click()
        page.wait_for_function("() => location.hash.startsWith('#stellen')", timeout=15000)
    finally:
        page.close()


def test_bild_ohne_text_erst_die_auswahl_dann_die_stelle(live, browser):
    u = live
    u.profil_voll(); u.suchbegriffe(); u.quellen("bundesagentur")
    page, eingabe = _seite(u, browser)
    try:
        name = "bildschirmfoto_0815.png"
        _ablegen(eingabe, name, "image/png", _png())
        zeile = page.locator("[data-ablage-ergebnis]").filter(has_text=name)
        expect(zeile).to_have_attribute("data-ablage-art", "unsicher", timeout=20000)
        expect(zeile.locator("[data-ablage-stelle]")).to_have_count(0)   # PBP raet nicht: erst die Auswahl
        zeile.locator('[data-ablage-wahl="stellenanzeige"]').click()
        expect(zeile).to_have_attribute("data-ablage-art", "stellenanzeige", timeout=15000)
        zeile.locator("[data-ablage-stelle]").click()
        formular = zeile.locator("[data-stelle-aus-anzeige]")
        expect(formular.locator("[data-stelle-hinweis]")).to_contain_text("keinen Text lesen", timeout=15000)
        expect(formular.locator("[data-stelle-anlegen]")).to_be_disabled()   # Titel und Firma fehlen
        formular.locator('[data-stelle-feld="titel"]').fill("Technische Zeichnerin (m/w/d)")
        formular.locator('[data-stelle-feld="firma"]').fill("Musterfirma GmbH")
        formular.locator("[data-stelle-anlegen]").click()
        expect(formular.locator('[data-stelle-ergebnis="ok"]')).to_contain_text("Beleg", timeout=20000)
        stelle = _stelle_zum_dokument(page, name)
        assert stelle and stelle["titel"] == "Technische Zeichnerin (m/w/d)"
        from bewerbungs_assistent.services.stellen_anker import anker_status
        assert anker_status(u.db, u.db.get_job(stelle["hash"]))["anker"] == ["dokument"]
    finally:
        page.close()


def test_mail_geht_den_mail_weg_und_sagt_wohin(live, browser):
    u = live
    u.profil_voll(); u.suchbegriffe(); u.quellen("bundesagentur")
    u.db.add_application({"title": "Konstrukteur", "company": "Musterfirma GmbH", "status": "beworben"})
    page, eingabe = _seite(u, browser)
    try:
        _ablegen(eingabe, "antwort.eml", "message/rfc822", EML)
        zeile = page.locator("[data-ablage-ergebnis]").filter(has_text="antwort.eml")
        expect(zeile).to_have_attribute("data-ablage-art", "mail", timeout=20000)
        expect(zeile.locator("[data-ablage-stelle]")).to_have_count(0)
        expect(zeile.locator("[data-ablage-schritt]")).to_have_count(1)    # Bewerbung öffnen oder Mail zuordnen
        anzahl = page.evaluate("async () => { const r = await (await fetch('/api/emails')).json();"
                               " return (Array.isArray(r) ? r : (r.emails || [])).length; }")
        assert anzahl == 1, "die Mail liegt in der Mail-Liste (Mail-Weg), nicht nur als Dokument"
    finally:
        page.close()
