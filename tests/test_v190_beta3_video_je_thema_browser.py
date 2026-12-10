"""#1418 Stufe 3 im Browser, gegen das GEBAUTE Bundle (isolierte BA_DATA_DIR ueber `Umgebung`).

Ein Verweis zeigt direkt auf die Folge seines Themas, ein Thema ohne Folge auf die Playlist; wer die Erklaertexte zuklappt, sieht
keinen Verweis mehr; "Frag mich" zeigt zu einem Treffer das Video seines Themas. Gewartet wird auf Zustaende, nicht auf Zeit."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import expect  # noqa: E402

from test_1365_schritt_leiste_browser import _einrichtung_zu, browser, live  # noqa: E402,F401

PLAYLIST = "https://www.youtube.com/playlist?list=PLVHo3hIz-Rj4"
FOLGE_6 = "https://youtu.be/5MrdqL7Hjeg"
FOLGE_7 = "https://youtu.be/hqR-p0hkizE"
FOLGE_8 = "https://youtu.be/3JMnrl8QXug"
FOLGE_9 = "https://youtu.be/2r4HKwdR8PM"


def _neue_seite(browser):
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    nach_youtube = []
    page.on("request", lambda r: nach_youtube.append(r.url) if ("youtu" in r.url or "ytimg" in r.url) else None)
    return page, nach_youtube


def test_bewerbungen_zeigen_die_folge_und_der_schalter_blendet_sie_aus(live, browser):
    u = live
    u.profil_voll()
    _einrichtung_zu(u)
    page, nach_youtube = _neue_seite(browser)
    try:
        page.goto(u.url + "/#bewerbungen", wait_until="domcontentloaded")
        link = page.locator('[data-video-verweis="bewerbung"]')
        expect(link).to_be_visible(timeout=15000)
        expect(link).to_have_attribute("href", FOLGE_6)
        expect(link).to_have_attribute("target", "_blank")
        expect(link).to_have_attribute("rel", "noopener noreferrer")
        expect(link).to_contain_text("Folge 6")

        # Ein Thema ohne Folge: die Playlist
        page.goto(u.url + "/#dokumente", wait_until="domcontentloaded")
        doku = page.locator('[data-video-verweis="dokumente"]')
        expect(doku).to_be_visible(timeout=15000)
        expect(doku).to_have_attribute("href", PLAYLIST)

        # Erklaertexte zuklappen (derselbe Speicher wie der Schalter unter Erscheinungsbild): keine Verweise mehr
        page.evaluate("localStorage.setItem('pbp-erklaertexte', '0')")
        page.goto(u.url + "/#aufgaben", wait_until="domcontentloaded")
        page.get_by_role("heading", name="Aufgaben").first.wait_for(state="visible", timeout=15000)
        expect(page.locator("[data-video-verweis]")).to_have_count(0)
        page.evaluate("localStorage.setItem('pbp-erklaertexte', '1')")
        page.reload(wait_until="domcontentloaded")
        aufgaben = page.locator('[data-video-verweis="alltag"]')
        expect(aufgaben).to_be_visible(timeout=15000)
        expect(aufgaben).to_have_attribute("href", FOLGE_7)
        assert nach_youtube == [], f"PBP hat YouTube abgefragt: {nach_youtube}"
    finally:
        page.close()


def test_vorstellungsgespraech_im_bewerbungs_detail(live, browser):
    u = live
    u.profil_voll()
    aid = u.bewerbung("Sachbearbeitung Einkauf", status="interview")
    _einrichtung_zu(u)
    page, nach_youtube = _neue_seite(browser)
    try:
        page.goto(f"{u.url}/#bewerbungen/{aid}", wait_until="domcontentloaded")
        link = page.locator('[data-video-verweis="gespraech"]')
        expect(link).to_be_visible(timeout=15000)
        expect(link).to_have_attribute("href", FOLGE_9)
        assert nach_youtube == []
    finally:
        page.close()


def test_frag_mich_zeigt_das_video_zum_treffer(live, browser):
    u = live
    u.profil_voll()
    _einrichtung_zu(u)
    page, nach_youtube = _neue_seite(browser)
    try:
        page.goto(u.url + "/#dashboard", wait_until="domcontentloaded")
        page.get_by_title("Hilfe & Support").first.click()
        page.get_by_role("heading", name="Hilfe & Support").wait_for(state="visible", timeout=15000)
        page.get_by_role("button", name="Frag mich", exact=True).click()
        voll = page.locator('[data-hilfe-frage="voll"]')
        voll.wait_for(state="visible", timeout=15000)
        expect(voll.locator('[data-video-verweis="helfer"]')).to_have_attribute("href", FOLGE_8)
        feld = voll.locator("[data-hilfe-eingabe]")
        feld.fill("Wie lege ich eine Bewerbung an?")
        feld.press("Enter")
        karte = voll.locator('[data-hilfe-karte="wiki:Tab-Bewerbungen:bewerbung_anlegen"]')
        karte.wait_for(state="visible", timeout=15000)
        video = karte.locator('[data-hilfe-aktion="video"]')
        expect(video).to_have_attribute("href", FOLGE_6)
        expect(video).to_have_attribute("target", "_blank")
        assert nach_youtube == []
    finally:
        page.close()
