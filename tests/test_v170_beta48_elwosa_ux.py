"""Tests fuer v1.7.0-beta.48 — Elwosa UX-Polish (#611)."""
from __future__ import annotations

from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SIDEBAR_CHAT = PROJECT_ROOT / "frontend" / "src" / "components" / "ElwosaSidebarChat.jsx"
APP_JSX = PROJECT_ROOT / "frontend" / "src" / "App.jsx"


def test_auto_scroll_uses_useLayoutEffect():
    """Auto-Scroll muss synchron mit DOM-Update passieren — useEffect
    waere zu spaet, der User wuerde flickern."""
    src = SIDEBAR_CHAT.read_text(encoding="utf-8")
    assert "useLayoutEffect" in src
    assert "scrollRef" in src
    assert "scrollTop = el.scrollHeight" in src or "scrollTop = " in src


def test_sticky_bottom_detection():
    """Wenn User aktiv hochscrollt: kein Auto-Scroll. #1256: der Merker `stickyRef` (nur von einem Scroll-Ereignis gesetzt) ist bewusst weg - er war veraltet,
    sobald sich die Hoehe ohne Ereignis aenderte oder das Ereignis noch ausstand. Ob der Mensch am Ende steht, misst die Seite beim Eintreffen der Daten
    (`warAmEnde` aus `stehtAmEnde`); im Scroll-Handler bleiben `distanceFromBottom` und `atBottom` (sie raeumen die Marke weg)."""
    src = SIDEBAR_CHAT.read_text(encoding="utf-8")
    assert "stickyRef" not in src, "ein Merker aus einem Scroll-Ereignis allein veraltet (#1256)"
    assert "stehtAmEnde" in src and "warAmEnde" in src
    assert "distanceFromBottom" in src
    assert "atBottom" in src


def test_jump_to_bottom_button_with_unread_count():
    """Indicator-Button erscheint wenn User oben + neue Nachricht."""
    src = SIDEBAR_CHAT.read_text(encoding="utf-8")
    assert "showJumpToBottom" in src
    assert "unreadBelow" in src
    assert "jumpToBottom" in src
    # Indicator-Button muss klickbar sein
    assert "onClick={jumpToBottom}" in src


def test_adaptive_height_replaces_fixed_max_height():
    """Adaptive Hoehe statt starrem Pixel-Wert.
    v1.7.0-beta.61 (#625): Container darueber bestimmt die Hoehe.
    v1.7.17 (#907): der damalige Weg (maxHeight:100% gegen height:auto)
    war in CSS unaufloesbar und damit wirkungslos — jetzt traegt eine
    echte Flex-Kette (relative flex-1 min-h-0 + h-full); Pixel-/vh-Werte
    bleiben weiterhin verboten."""
    src = SIDEBAR_CHAT.read_text(encoding="utf-8")
    # keine starren Werte mehr — weder vh noch Pixel-Mindesthoehen
    assert "vh]" not in src and "min-h-[80px]" not in src
    assert 'maxHeight: "100%"' not in src, \
        "Prozent-maxHeight gegen height:auto ist der #907-Bug"
    # die Flex-Hoehenkette muss stehen
    assert 'className="relative flex-1 min-h-0"' in src
    assert 'className="h-full space-y-2 overflow-y-auto pr-1"' in src


def test_action_link_routing_in_app_jsx():
    """App.jsx hat onNavigate-Handler fuer alle 4 Action-Link-Typen."""
    src = APP_JSX.read_text(encoding="utf-8")
    # Alle 4 Action-Link-Typen werden geroutet
    for link_type in ("application", "job", "job_filter", "page"):
        assert f'linkType === "{link_type}"' in src, (
            f"Action-Link-Routing fuer '{link_type}' fehlt in App.jsx"
        )


def test_application_link_navigates_with_intent():
    src = APP_JSX.read_text(encoding="utf-8")
    # G57 (#1087): der Sprung traegt zusaetzlich `focus: "timeline"`;
    # die Absicht (Kennung als Intent) gilt weiter.
    assert 'navigateTo("bewerbungen", { applicationId: linkId' in src


def test_job_filter_missing_desc_routes_correctly():
    src = APP_JSX.read_text(encoding="utf-8")
    assert "missing_desc" in src
    assert "missingDescriptionOnly: true" in src


def test_status_change_lines_use_action_links():
    """Status-Wechsel fuehren zur Bewerbung ({ref}).

    Seit #1443 setzt `elwosa.ziel_fuer` den Link fuer JEDE Variante (vorher stand er nur in einzelnen Linien als
    `[link:application:{ref}|...]`, und der Zufall entschied, ob die Meldung einen hatte)."""
    from bewerbungs_assistent.services.elwosa import ziel_fuer
    for trigger in ("absage", "interview_einladung", "angenommen",
                     "bewerbung_angelegt"):
        url, _ = ziel_fuer(trigger, {"ref": "5"})
        assert url == "pbp://application/5", (
            f"STATUS_CHANGE_LINES['{trigger}'] fuehrt nicht zur Bewerbung"
        )


def test_fill_template_supports_ref_variable():
    """{ref} muss von fill_template ersetzt werden."""
    from bewerbungs_assistent.services.elwosa import fill_template
    line = "Markiert. [link:application:{ref}|oeffnen]."
    out = fill_template(line, {"ref": "abc123"})
    assert "abc123" in out
    assert "{ref}" not in out


def test_status_change_link_lines_pass_validator():
    """Mit ref-Variable gefuellt sollten alle Linien Sprach-DNA-konform sein."""
    from bewerbungs_assistent.services.elwosa import validate_tonfall, fill_template
    from bewerbungs_assistent.services.elwosa_lines import STATUS_CHANGE_LINES
    for trigger, lines in STATUS_CHANGE_LINES.items():
        for line in lines:
            filled = fill_template(line, {"firma": "ACME", "ref": "abc12345"})
            try:
                validate_tonfall(filled)
            except Exception as e:
                raise AssertionError(f"{trigger}: {e} -- {filled}")
