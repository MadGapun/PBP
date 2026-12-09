"""#1418 Stufe 2: Eintrag „Videos“ im Hilfe-Menü, ein stabiles Ziel, nichts wird nachgeladen."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend" / "src"
BACKEND = ROOT / "src" / "bewerbungs_assistent"


def _lesen(p: Path) -> str:
    return p.read_text(encoding="utf-8-sig")


def test_ein_ziel_und_es_ist_die_playlist():
    js = _lesen(FRONTEND / "lib" / "videos.js")
    ziele = re.findall(r'VIDEOS_ZIEL = "([^"]+)"', js)
    assert ziele == ["https://www.youtube.com/playlist?list=PLVHo3hIz-Rj4"]


def test_hilfe_menue_fuehrt_mit_einem_klick_zu_den_videos():
    app = _lesen(FRONTEND / "App.jsx")
    assert 'from "@/lib/videos"' in app
    block = app.split("data-hilfe-videos", 1)
    assert len(block) == 2, "Eintrag „Videos“ fehlt im Hilfe-Dialog"
    anker = block[0].rsplit("<a", 1)[1] + block[1].split("</a>", 1)[0]
    assert "href={VIDEOS_ZIEL}" in anker
    assert 'target="_blank"' in anker and 'rel="noopener noreferrer"' in anker
    assert "{VIDEOS_TITEL}" in anker
    # der Eintrag steht im Hilfe-Dialog (Reiterleiste), nicht irgendwo
    hilfe_dialog = app.split('<Modal open={helpOpen} title="Hilfe & Support"', 1)[1].split("</Modal>", 1)[0]
    assert "data-hilfe-videos" in hilfe_dialog


def test_jeder_video_verweis_stammt_aus_der_einen_liste_und_nichts_ruft_youtube_ab():
    """AK 4: die einzige YouTube-Adresse steht in lib/videos.js; alle Verweise kommen von dort, nichts ruft YouTube ab."""
    treffer = []
    for wurzel, muster in ((FRONTEND, ("*.js", "*.jsx", "*.mjs")), (BACKEND, ("*.py",))):
        for m in muster:
            for p in wurzel.rglob(m):
                if "node_modules" in p.parts or "static" in p.parts:
                    continue
                if p == FRONTEND / "lib" / "videos.js":
                    continue
                if re.search(r"youtube\.com|youtu\.be|ytimg|youtube-nocookie", _lesen(p), re.I):
                    treffer.append(str(p.relative_to(ROOT)))
    assert treffer == []
    nutzer = [p.name for p in FRONTEND.rglob("*.jsx") if "PLVHo3hIz-Rj4" in _lesen(p) or "wiki/Videos" in _lesen(p)]
    assert nutzer == [], f"Video-Ziel fest getippt statt aus lib/videos.js: {nutzer}"


def test_faq_nennt_die_videos():
    js = _lesen(FRONTEND / "lib" / "hilfe.js")
    assert 'q: "Gibt es Videos zu PBP?"' in js
    assert "Hilfe & Support › Videos" in js


def test_videos_js_hat_genau_eine_youtube_adresse_und_ruft_nichts_ab():
    js = _lesen(FRONTEND / "lib" / "videos.js")
    assert len(re.findall(r"youtube\.com|youtu\.be", js)) == 1
    assert "fetch(" not in js and "<iframe" not in js
