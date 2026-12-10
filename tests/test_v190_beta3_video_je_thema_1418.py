"""#1418 Stufe 3: Video-Verweise je Thema direkt auf die passende Folge, sonst auf die Playlist.

Gehalten wird (statisch, ohne Browser):
* EINE Zuordnungsliste (`frontend/src/lib/videos.js`): jede YouTube-Adresse im Programm steht dort, sonst nirgends;
* jedes Thema hat eine Folge oder den Rueckfall auf die Playlist; jeder Verweis in der Oberflaeche nennt ein Thema der Liste;
* die Folgen 2 bis 8 (Abnahme 3 des Issues) und die uebrigen haben einen Verweis an ihrer Stelle in PBP;
* ein Verweis ist ein gewoehnlicher Link (target=_blank, rel=noopener), nichts eingebettet, nichts nachgeladen;
* wer die Erklaertexte zuklappt, sieht auch die Video-Verweise nicht (`immer` nur innerhalb eines ErklaerText);
* "Frag mich" ordnet jede Seite und jeden Reiter der Hilfe einem Thema zu.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend" / "src"
BACKEND = ROOT / "src" / "bewerbungs_assistent"
VIDEOS = FRONTEND / "lib" / "videos.js"
BUNDLE = BACKEND / "static" / "dashboard" / "assets"
PLAYLIST = "https://www.youtube.com/playlist?list=PLVHo3hIz-Rj4"

YOUTUBE = re.compile(r"youtube\.com|youtu\.be|ytimg|youtube-nocookie", re.I)


def _lesen(p: Path) -> str:
    return p.read_text(encoding="utf-8-sig")


def _block(js: str, name: str) -> str:
    return js.split(f"export const {name} = Object.freeze({{", 1)[1].split("});", 1)[0]


def _themen() -> dict[str, int | None]:
    aus = {}
    for name, wert in re.findall(r"^\s*([a-z_]+):\s*(\d+|null),", _block(_lesen(VIDEOS), "THEMEN"), re.M):
        aus[name] = None if wert == "null" else int(wert)
    return aus


def _folgen() -> dict[int, str]:
    return {int(n): url for n, url in re.findall(r'^\s*(\d+): Object\.freeze\(\{ titel: "[^"]+", url: "([^"]+)" \}\)',
                                                    _block(_lesen(VIDEOS), "FOLGEN"), re.M)}


def _zuordnung(name: str) -> dict[str, str]:
    return dict(re.findall(r'^\s*([a-z_]+): "([a-z_]+)",', _block(_lesen(VIDEOS), name), re.M))


def _jsx_dateien():
    for p in FRONTEND.rglob("*.jsx"):
        if "node_modules" not in p.parts:
            yield p


def _verweise() -> list[tuple[str, list[str], str]]:
    """Jeder <VideoVerweis ...> in der Oberflaeche: (Datei, Themen, ganzer Tag)."""
    aus = []
    for p in _jsx_dateien():
        for tag in re.findall(r"<VideoVerweis\b[^>]*/>", _lesen(p)):
            m = re.search(r'thema=(?:"([a-z_]+)"|\{([^}]*)\})', tag)
            assert m, f"{p.name}: VideoVerweis ohne Thema: {tag}"
            themen = [m.group(1)] if m.group(1) else re.findall(r'"([a-z_]+)"', m.group(2))
            aus.append((p.name, themen, tag))
    return aus


def test_die_liste_hat_die_zehn_folgen_und_die_playlist():
    folgen = _folgen()
    assert sorted(folgen) == list(range(1, 11))
    assert all(re.fullmatch(r"https://youtu\.be/[A-Za-z0-9_-]{11}", u) for u in folgen.values())
    assert len(set(folgen.values())) == 10
    js = _lesen(VIDEOS)
    assert f'export const PLAYLIST = "{PLAYLIST}";' in js


def test_jedes_thema_hat_eine_folge_oder_den_rueckfall():
    themen, folgen = _themen(), _folgen()
    assert len(themen) >= 10
    for thema, nummer in themen.items():
        assert nummer is None or nummer in folgen, f"{thema}: Folge {nummer} fehlt in FOLGEN"
    # jede veroeffentlichte Folge ist mindestens einem Thema zugeordnet
    assert set(folgen) <= {n for n in themen.values() if n}
    # der Rueckfall steht im Code: ohne Folge -> PLAYLIST
    js = _lesen(VIDEOS)
    assert "url: PLAYLIST," in js


def test_jede_youtube_adresse_steht_nur_in_der_einen_liste():
    treffer = []
    for wurzel, muster in ((FRONTEND, ("*.js", "*.jsx", "*.mjs")), (BACKEND, ("*.py", "*.json"))):
        for m in muster:
            for p in wurzel.rglob(m):
                if "node_modules" in p.parts or "static" in p.parts or p.name.endswith(".test.mjs"):
                    continue
                if p == VIDEOS:
                    continue
                if YOUTUBE.search(_lesen(p)):
                    treffer.append(str(p.relative_to(ROOT)))
    assert treffer == [], f"YouTube-Adresse ausserhalb von lib/videos.js: {treffer}"


def test_jeder_verweis_nennt_ein_thema_der_liste():
    themen = _themen()
    verweise = _verweise()
    assert verweise, "keine Video-Verweise gefunden"
    for datei, ts, tag in verweise:
        for t in ts:
            assert t in themen, f"{datei}: Thema {t!r} steht nicht in THEMEN ({tag})"


def test_verweise_stehen_an_ihren_stellen():
    """Abnahme 3: mindestens die Folgen 2 bis 8 haben einen Verweis an der passenden Stelle; dazu 1, 9, 10 und ein Rueckfall."""
    erwartet = {
        "einfuehrung": "DashboardPage.jsx",
        "installation": "UpdatesTab.jsx",
        "profil": "ZuerstProfil.jsx",
        "stellensuche": "JobsPage.jsx",
        "bewertung": "JobsPage.jsx",
        "bewerbung": "ApplicationsPage.jsx",
        "alltag": "TasksPage.jsx",
        "helfer": "HilfeFrage.jsx",
        "gespraech": "ApplicationsPage.jsx",
        "nachweis": "StatsPage.jsx",
        "dokumente": "DocumentsPage.jsx",
    }
    da = {(datei, t) for datei, ts, _ in _verweise() for t in ts}
    fehlt = [(t, d) for t, d in erwartet.items() if (d, t) not in da]
    assert not fehlt, f"Verweis fehlt: {fehlt}"
    assert ("ProfilePage.jsx", "profil") in da and ("CalendarPage.jsx", "alltag") in da
    folgen_mit_verweis = {_themen()[t] for _, ts, _ in _verweise() for t in ts if _themen()[t]}
    assert set(range(2, 9)) <= folgen_mit_verweis
    assert set(range(1, 11)) <= folgen_mit_verweis


def test_ein_verweis_ist_ein_gewoehnlicher_link():
    comp = _lesen(FRONTEND / "components" / "VideoVerweis.jsx")
    anker = comp.split("<a", 1)[1].split(">", 1)[0]
    assert "href={sichereAdresse(video.url)}" in anker and 'target="_blank"' in anker and 'rel="noopener noreferrer"' in anker
    frag = _lesen(FRONTEND / "components" / "HilfeFrage.jsx")
    video_a = frag.split('data-hilfe-aktion="video"', 1)
    a = video_a[0].rsplit("<a", 1)[1] + video_a[1].split(">", 1)[0]
    assert "href={sichereAdresse(video.url)}" in a and 'target="_blank"' in a and 'rel="noopener noreferrer"' in a
    for p in (VIDEOS, FRONTEND / "components" / "VideoVerweis.jsx"):
        text = _lesen(p)
        assert "<iframe" not in text and "fetch(" not in text and "<img" not in text and "<video" not in text


def test_verweise_folgen_dem_schalter_erklaertexte():
    comp = _lesen(FRONTEND / "components" / "VideoVerweis.jsx")
    assert "leseAlle" in comp and "EREIGNIS" in comp
    assert "if (!immer && !sichtbar) return null;" in comp
    frag = _lesen(FRONTEND / "components" / "HilfeFrage.jsx")
    assert "const video = erklaertexte ? videoZuKarte(karte) : null;" in frag
    # `immer` nur innerhalb eines ErklaerText, der selbst dem Schalter folgt
    for p in _jsx_dateien():
        text = _lesen(p)
        for m in re.finditer(r"<VideoVerweis\b[^>]*\bimmer\b[^>]*/>", text):
            vorher = text[: m.start()]
            assert vorher.rfind("<ErklaerText") > vorher.rfind("</ErklaerText>"), f"{p.name}: immer ausserhalb eines ErklaerText"


def test_frag_mich_kennt_jede_seite_und_jeden_reiter():
    wissen = json.loads((BACKEND / "content" / "hilfe_wissen.json").read_text(encoding="utf-8"))
    seiten = _zuordnung("SEITE_THEMA")
    reiter = _zuordnung("REITER_THEMA")
    themen = _themen()
    assert set(wissen["seiten"]) <= set(seiten), f"Seite ohne Thema: {set(wissen['seiten']) - set(seiten)}"
    assert set(reiter) <= set(wissen["reiter"]), f"unbekannter Reiter: {set(reiter) - set(wissen['reiter'])}"
    assert set(seiten.values()) | set(reiter.values()) <= set(themen)


def test_node_test_laeuft_in_der_ci():
    workflow = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    assert "node frontend/src/lib/videos.test.mjs" in workflow


def test_das_gebaute_bundle_traegt_die_folgen():
    js = "".join(_lesen(p) for p in BUNDLE.glob("*.js"))
    for url in _folgen().values():
        assert url in js, f"{url} fehlt im gebauten Bundle (Frontend neu bauen)"
    assert PLAYLIST in js
    assert not re.search(r"youtube(?:-nocookie)?\.com/embed|ytimg", js, re.I)
