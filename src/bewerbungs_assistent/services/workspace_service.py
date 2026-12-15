"""Gemeinsame Workspace-Logik für Dashboard-Navigation und Guidance.

#1364: EINE Rechnung fuer den naechsten Schritt. `build_workspace_summary`
waehlt die Stufe (`stufe_waehlen`), baut Begruendung, die zwei Wege
("selbst im Dashboard" und "mit Claude"), den Satz fuer Claude und die Kette
der sechs Schritte fuer die Schritt-Leiste (#1365). Karte, Banner
(`frontend/src/lib/hinweisZone.js`), Schritt-Leiste, `profil_status`,
`jobsuche_status`, "Frag mich" und Elwosa (#1370) LESEN diese Antwort; keine
Oberflaeche rechnet selbst. Bis 1.8 gab es vier Rechnungen (Karte, Satz fuer
Claude, Banner, `get_next_steps`), die sich in Einzelfaellen widersprachen.

Abgrenzung: die Weg-Leiste (#1171, `frontend/src/lib/wegleiste.js`) nennt
den naechsten Schritt fuer EINEN Fall (diese Stelle, diese Bewerbung). Hier
geht es um den Hauptweg des Menschen insgesamt.
"""

from datetime import date, datetime, timedelta

from .profile_service import (
    get_profile_completeness,
    get_profile_completeness_labels,
    summarize_profile,
)
# #1364: die Grenzen "Suche ist alt" stehen an EINER Stelle (search_service).
from .search_service import SUCHE_DRINGEND_NACH_TAGEN, SUCHE_RUHIG_AB_TAGEN  # noqa: F401


def summarize_follow_ups(follow_ups, today: str | None = None) -> dict:
    """Summarize follow-up totals, due count (bis heute) and overdue (vor heute)."""
    items = list(follow_ups or [])
    today_iso = today or date.today().isoformat()
    due = sum(1 for item in items if (item.get("scheduled_date") or "")[:10] <= today_iso)
    overdue = sum(1 for item in items if (item.get("scheduled_date") or "")[:10] < today_iso)
    return {"total": len(items), "due": due, "overdue": overdue}


def format_nav_badge(count: int) -> str | None:
    """Compact count label for badges in the dashboard navigation."""
    if count <= 0:
        return None
    return "99+" if count > 99 else str(count)


# ── Die Kette (#1363, #1365) ──────────────────────────────────────────
#
# Namen nach dem ersten Vorschlag aus #1363. Jede Stufe gehoert zu genau
# einem Schritt der Kette; `im_fluss` gehoert zu keinem.
SCHRITTE: tuple[tuple[str, str], ...] = (
    ("einrichten", "Einrichten"),
    ("suchen", "Suchen"),
    ("sichten", "Sichten"),
    ("bewerten", "Bewerten"),
    ("bewerben", "Bewerben"),
    ("nachfassen", "Nachfassen"),
)

# Wohin ein Klick auf einen Punkt der Kette fuehrt (Ansicht, in der er
# erledigt wird). Einrichten haengt von der Luecke ab und steht in der Stufe.
SCHRITT_ZIEL: dict[str, dict] = {
    "einrichten": {"ziel": "profil"},
    "suchen": {"ziel": "stellen"},
    "sichten": {"ziel": "stellen", "intent": {"pruefstand": "ungeprueft"}},
    "bewerten": {"ziel": "stellen", "intent": {"pruefstand": "gesichtet"}},
    "bewerben": {"ziel": "stellen", "intent": {"pruefstand": "beurteilt"}},
    "nachfassen": {"ziel": "bewerbungen"},
}


# ── Readiness-Stufen (#984 G32, #1364) ───────────────────────────────
#
# Die Stufen als Katalog: der Waechter-Test prueft jede einzeln, ohne den
# Zustand einer Datenbank nachzustellen, und eine Textregel aendert man an
# einer Stelle. Texte mit Platzhaltern ({stellen}, {faellig} ...) werden aus
# DERSELBEN Quelle fuer Dashboard und Claude gefuellt (`_bausteine`).
#
# `wege`: der erste Eintrag ist der Hauptknopf, der zweite der andere Weg.
# Arten: `seite` (ziel, intent), `prompt` (Prompt fuer Claude), `jobsuche`
# (der Suchlauf in PBP), `browser_ueberspringen`. `weg` sagt, ob er im
# Dashboard ("selbst") oder mit Claude geht.
#
# Die Reihenfolge der Auswahl steht in `stufe_waehlen` — sie haengt vom
# Zustand ab, nicht vom Text.
READINESS_STUFEN: dict[str, dict] = {
    "onboarding": {
        "stage": "onboarding",
        "schritt": "einrichten",
        "label": "Startklar machen",
        "tone": "blue",
        "headline": "Lass uns starten — erzähl Claude kurz von dir.",
        "description": "Im ersten Schritt lernst du Claude kennen. Er fragt dich Schritt für Schritt nach deinen Daten. Du musst nichts vorbereiten.",
        "claude": ("Es gibt noch kein Profil. Der erste Schritt ist die Ersterfassung: "
                   "workflow_starten(name='ersterfassung')."),
        "next_page": "dashboard",
        "wege": [
            {"art": "prompt", "weg": "claude", "label": "Profil mit Claude anlegen", "prompt": "/ersterfassung"},
            {"art": "seite", "weg": "selbst", "label": "Profil selbst anlegen", "ziel": "profil"},
        ],
    },
    "profil_aufbauen": {
        "stage": "profil_aufbauen",
        "schritt": "einrichten",
        "label": "Profil ausbauen",
        "tone": "yellow",
        "headline": "Dein Profil ist noch nicht vollständig.",
        "description": "Es fehlen noch: {fehlt}. Je mehr PBP über dich weiß, desto bessere Anschreiben und Stellenvorschläge bekommst du.",
        "claude": ("Das Profil ist noch unvollständig (es fehlen: {fehlt}). Lebenslauf "
                   "hochladen und mit extraktion_starten() übernehmen, oder im Gespräch "
                   "ergänzen: workflow_starten(name='profil_ueberpruefen')."),
        "next_page": "profil",
        "wege": [
            {"art": "seite", "weg": "selbst", "label": "Profil vervollständigen", "ziel": "profil"},
            {"art": "prompt", "weg": "claude", "label": "Profil mit Claude ergänzen", "prompt": "/profil_ueberpruefen"},
        ],
    },
    "suchbegriffe": {
        "stage": "suchbegriffe",
        "schritt": "einrichten",
        "label": "Suchbegriffe festlegen",
        "tone": "yellow",
        "headline": "Es gibt noch keine Suchbegriffe.",
        "description": "Ohne Pflichtbegriffe findet die Jobsuche Stellen, aber sie kann sie nicht nach deinem Fach ordnen.",
        "claude": ("Es gibt noch keine Suchbegriffe. Leite sie aus dem Profil ab "
                   "(keyword_vorschlaege()) und setze sie mit suchkriterien_setzen()."),
        "next_page": "suche",
        "wege": [
            {"art": "seite", "weg": "selbst", "label": "Suchbegriffe festlegen", "ziel": "suche"},
        ],
    },
    "quellen_aktivieren": {
        "stage": "quellen_aktivieren",
        "schritt": "einrichten",
        "label": "Quellen aktivieren",
        "tone": "yellow",
        "headline": "Die Jobsuche ist noch nicht startbereit.",
        "description": "Wähle aus, auf welchen Jobbörsen PBP nach Stellen für dich suchen soll.",
        "claude": ("Es ist keine Jobbörse ausgewählt. Das geht im Dashboard unter "
                   "Einstellungen › Quellen: {link_einstellungen}"),
        "next_page": "einstellungen",
        "wege": [
            {"art": "seite", "weg": "selbst", "label": "Quellen einrichten", "ziel": "einstellungen"},
        ],
    },
    "jobsuche_erneuern": {
        "stage": "jobsuche_erneuern",
        "schritt": "suchen",
        "label": "Jobsuche erneuern",
        "tone": "yellow",
        "headline": "{such_titel}",
        "description": "Eine neue Suche findet Stellen, die seitdem erschienen sind.",
        "claude": ("{such_satz}Starte sie mit jobsuche_starten(); den Stand fragt jobsuche_status()."),
        "next_page": "stellen",
        # #1364: derselbe Zustand, ein Hauptknopf. Bis 1.8 kopierte die Karte
        # einen Prompt und der Banner startete die Suche in PBP.
        "wege": [
            {"art": "jobsuche", "weg": "selbst", "label": "Jobsuche in PBP starten"},
            {"art": "prompt", "weg": "claude", "label": "Jobsuche mit Claude", "prompt": "/jobsuche_workflow"},
        ],
    },
    "browser_quellen": {
        "stage": "browser_quellen",
        "schritt": "suchen",
        "label": "Browser-Quellen",
        "tone": "blue",
        "headline": "Suchlauf fertig, {browser_n} {browser_stehen} noch aus.",
        "description": "{browser_namen} lassen sich nur über den Browser durchsuchen, gemeinsam mit Claude. Erst dann ist die Suche vollständig.",
        "claude": ("Der Suchlauf ist fertig, {browser_n} {browser_stehen} noch aus ({browser_namen}). "
                   "Durchsuche sie mit der Chrome-Erweiterung: die Anleitung je Quelle liefert "
                   "quelle_handoff(), die Treffer übernimmt browser_treffer_uebernehmen()."),
        "next_page": "stellen",
        "wege": [
            {"art": "prompt", "weg": "claude", "label": "Browser-Quellen mit Claude durchsuchen", "prompt": ""},
            {"art": "browser_ueberspringen", "weg": "selbst", "label": "Heute überspringen"},
        ],
    },
    "sichten": {
        "stage": "sichten",
        "schritt": "sichten",
        "label": "Sichten",
        "tone": "green",
        "headline": "{ungesichtet_n} {ungesichtet_warten} auf deine Entscheidung{neu_zusatz}.",
        "description": "Öffne die Liste mit den noch nicht angesehenen Stellen: aussortieren, vormerken oder genauer prüfen.",
        "claude": ("{ungesichtet_n} {ungesichtet_warten} auf eine Entscheidung{neu_zusatz}: "
                   "stellen_anzeigen(); gemeinsam abgleichen mit workflow_starten(name='stellen_abgleich')."),
        "next_page": "stellen",
        "wege": [
            {"art": "seite", "weg": "selbst", "label": "Liste öffnen", "ziel": "stellen",
             "intent": {"pruefstand": "ungeprueft"}},
            {"art": "prompt", "weg": "claude", "label": "Mit Claude sichten", "prompt": "/stellen_abgleich"},
        ],
    },
    "bewerten": {
        "stage": "bewerten",
        "schritt": "bewerten",
        "label": "Bewerten",
        "tone": "green",
        "headline": "{gesichtet_n} angesehen, aber noch nicht bewertet.",
        "description": "Halte fest, ob die Stelle passt: dann weißt du später, wo sich eine Bewerbung lohnt.",
        "claude": ("{gesichtet_n} angesehen, aber noch nicht bewertet. Nach dem Lesen von Anzeige "
                   "und Profil die Bewertung mit stelle_urteil_speichern() festhalten."),
        "next_page": "stellen",
        "wege": [
            {"art": "seite", "weg": "selbst", "label": "Angesehene Stellen öffnen", "ziel": "stellen",
             "intent": {"pruefstand": "gesichtet"}},
            {"art": "prompt", "weg": "claude", "label": "Mit Claude bewerten", "prompt": "/stellen_abgleich"},
        ],
    },
    "bewerben": {
        "stage": "bewerben",
        "schritt": "bewerben",
        "label": "Jetzt bewerben",
        "tone": "green",
        "headline": "{zu_bewerben_n} {zu_bewerben_passen} und {zu_bewerben_haben} noch keine Bewerbung.",
        "description": "Vorgemerkt oder als „passt“ bewertet: hier lohnt sich jetzt die Bewerbung.",
        "claude": ("{zu_bewerben_n} {zu_bewerben_passen} und {zu_bewerben_haben} noch keine Bewerbung: "
                   "stellen_anzeigen(); die Unterlagen mit workflow_starten(name='bewerbung_schreiben')."),
        "next_page": "stellen",
        "wege": [
            {"art": "seite", "weg": "selbst", "label": "Stellen prüfen", "ziel": "stellen",
             "intent": {"pruefstand": "beurteilt"}},
            {"art": "prompt", "weg": "claude", "label": "Bewerbung mit Claude schreiben", "prompt": "/bewerbung_schreiben"},
        ],
    },
    "nachfassen": {
        "stage": "nachfassen",
        "schritt": "nachfassen",
        "label": "Nachfassen",
        "tone": "red",
        "headline": "{faellig_n} {faellig_sind} fällig.",
        "description": "Einige Bewerbungen warten auf deine Rückmeldung — schau kurz rein.",
        "claude": "{faellig_n} {faellig_sind} fällig: aufgaben_uebersicht().",
        "next_page": "bewerbungen",
        "wege": [
            {"art": "seite", "weg": "selbst", "label": "Bewerbungen prüfen", "ziel": "bewerbungen"},
            {"art": "prompt", "weg": "claude", "label": "Mit Claude nachfassen", "prompt": "/bewerbungs_uebersicht"},
        ],
    },
    "im_fluss": {
        "stage": "im_fluss",
        "schritt": "",
        "label": "Im Fluss",
        "tone": "green",
        "headline": "Alles bereit — du kannst loslegen.",
        "description": "Gerade wartet nichts auf dich. Schau dir neue Stellen an, sobald die nächste Suche welche bringt.",
        "claude": ("Alles eingerichtet. Offenes zeigt aufgaben_uebersicht(), neue Stellen "
                   "stellen_anzeigen()."),
        "next_page": "dashboard",
        "wege": [
            {"art": "seite", "weg": "selbst", "label": "Stellen ansehen", "ziel": "stellen"},
        ],
    },
}

# Die Reihenfolge, in der `stufe_waehlen` prueft (fuer Waechter und die
# Fallback-Pruefung in `naechster_schritt`).
STUFEN_REIHENFOLGE = ("onboarding", "profil_aufbauen", "nachfassen_ueberfaellig", "suchbegriffe",
                      "quellen_aktivieren", "jobsuche_erneuern", "browser_quellen", "sichten",
                      "bewerten", "bewerben", "nachfassen", "im_fluss")


def _n(zahl, ein: str, mehr: str) -> str:
    zahl = int(zahl or 0)
    return f"{zahl} {ein if zahl == 1 else mehr}"


def _bausteine(f: dict) -> dict:
    """Die Platzhalter der Texte aus den Fakten — fuer Dashboard UND Claude."""
    from .search_service import alter_der_suche_text
    ungesichtet = int(f.get("ungesichtet") or 0)
    neu = int(f.get("neu") or 0)
    zu_bewerben = int(f.get("zu_bewerben") or 0)
    faellig = int(f.get("faellig") or 0)
    browser = list(f.get("browser_offen") or [])
    such_status = f.get("such_status")
    tage = f.get("such_tage")
    nie = such_status == "nie"
    try:
        from .dashboard_link import dashboard_link
        link = dashboard_link("einstellungen")
    except Exception:  # pragma: no cover - der Link ist Zierde
        link = ""
    return {
        "fehlt": ", ".join(f.get("fehlt") or []) or "einige Angaben",
        "link_einstellungen": link,
        "such_titel": ("Noch keine Jobsuche gelaufen" if nie else
                       f"Letzte Jobsuche {'gestern' if tage == 1 else f'vor {tage} Tagen'}"
                       if isinstance(tage, int) else "Letzte Jobsuche ist schon länger her"),
        # #1371: das wirkliche Alter aus dem Suchstatus, keine Annahme.
        "such_satz": ("Es lief noch keine Suche. " if nie
                      else f"Die letzte Suche {alter_der_suche_text(tage)}. "),
        "browser_n": _n(len(browser), "Browser-Quelle", "Browser-Quellen"),
        "browser_stehen": "steht" if len(browser) == 1 else "stehen",
        "browser_namen": ", ".join(browser) or "Einige Quellen",
        "ungesichtet_n": _n(ungesichtet, "Stelle", "Stellen"),
        "ungesichtet_warten": "wartet" if ungesichtet == 1 else "warten",
        "neu_zusatz": (f", {neu} davon neu seit gestern" if neu and ungesichtet > 1
                       else " (neu seit gestern)" if neu else ""),
        "gesichtet_n": _n(f.get("gesichtet"), "Stelle hast du dir", "Stellen hast du dir"),
        "zu_bewerben_n": _n(zu_bewerben, "Stelle", "Stellen"),
        "zu_bewerben_passen": "passt" if zu_bewerben == 1 else "passen",
        "zu_bewerben_haben": "hat" if zu_bewerben == 1 else "haben",
        "faellig_n": _n(faellig, "Nachfassung", "Nachfassungen"),
        "faellig_sind": "ist" if faellig == 1 else "sind",
    }


def _fuellen(text: str, bausteine: dict) -> str:
    try:
        return text.format(**bausteine)
    except (KeyError, IndexError, ValueError):  # pragma: no cover - Katalogfehler zeigt der Waechter
        return text


def readiness_stufe(stage: str, **ueberschreibungen) -> dict:
    """Eine Readiness-Stufe als frische Kopie, optional mit Abweichungen.

    Die Felder `action_label/_type/_target` (bis 1.8 der einzige Knopf) folgen
    dem Hauptweg, damit aeltere Leser weiter funktionieren.
    """
    stufe = dict(READINESS_STUFEN[stage])
    stufe["wege"] = [dict(w) for w in stufe.get("wege") or []]
    stufe.update(ueberschreibungen)
    haupt = (stufe.get("wege") or [{}])[0]
    art = haupt.get("art")
    stufe.setdefault("action_label", haupt.get("label", ""))
    stufe.setdefault("action_type", {"seite": "page", "prompt": "prompt"}.get(art, art or "page"))
    stufe.setdefault("action_target", haupt.get("ziel") or haupt.get("prompt") or "")
    return stufe


def stufe_waehlen(f: dict) -> str:
    """Welche Stufe gilt? Die EINE Reihenfolge (#1364, #1366, #1367).

    `f` sind die Fakten: has_profile, completeness, ueberfaellig, faellig,
    suchbegriffe (True/False/None = unbekannt, dann entscheidet es nichts),
    quellen_aktiv, such_status, browser_offen, ungesichtet, gesichtet,
    zu_bewerben.
    """
    if not f.get("has_profile"):
        return "onboarding"
    if (f.get("completeness") or 0) < 60:
        return "profil_aufbauen"
    # #1366: eine UEBERFAELLIGE Nachfassung hat Vorrang; eine von heute bleibt
    # als zweiter Punkt sichtbar (`nebenhinweis`), statt hinter dem Sichten
    # zu verschwinden.
    if f.get("ueberfaellig"):
        return "nachfassen"
    if f.get("suchbegriffe") is False:
        return "suchbegriffe"
    if not f.get("quellen_aktiv"):
        return "quellen_aktivieren"
    # #1371/#1364: erst eine wirklich alte Suche (ab SUCHE_DRINGEND_NACH_TAGEN)
    # wird zum Hauptschritt; eine von gestern ist ein ruhiger Hinweis.
    if f.get("such_status") in {"nie", "dringend"}:
        return "jobsuche_erneuern"
    if f.get("browser_offen"):
        return "browser_quellen"
    # #1366: Sichten vor der naechsten Suche, auch nach der ersten Bewerbung.
    if f.get("ungesichtet"):
        return "sichten"
    if f.get("gesichtet"):
        return "bewerten"
    if f.get("zu_bewerben"):
        return "bewerben"
    if f.get("faellig"):
        return "nachfassen"
    return "im_fluss"


def _kette(f: dict, stufe: dict, bausteine: dict) -> list[dict]:
    """Die sechs Schritte mit Zustand (erledigt, aktuell, offen) und Zahl.

    Ein Punkt ist erledigt, wenn seine eigene Bedingung erfuellt ist, nicht,
    weil er vor dem aktuellen liegt: eine ueberfaellige Nachfassung macht
    das Sichten nicht fertig.
    """
    einrichten_fertig = (bool(f.get("has_profile")) and (f.get("completeness") or 0) >= 60
                         and f.get("suchbegriffe") is not False and bool(f.get("quellen_aktiv")))
    such_status = f.get("such_status")
    suchen_fertig = such_status in {"aktuell", "veraltet"} and not f.get("browser_offen")
    gesucht = such_status not in {None, "nie"}
    fertig = {
        "einrichten": einrichten_fertig,
        "suchen": suchen_fertig,
        "sichten": gesucht and not f.get("ungesichtet"),
        "bewerten": gesucht and not f.get("gesichtet"),
        "bewerben": gesucht and not f.get("zu_bewerben"),
        "nachfassen": not f.get("faellig"),
    }
    zahlen = {
        "sichten": int(f.get("ungesichtet") or 0),
        "bewerten": int(f.get("gesichtet") or 0),
        "bewerben": int(f.get("zu_bewerben") or 0),
        "nachfassen": int(f.get("faellig") or 0),
        "suchen": len(f.get("browser_offen") or []),
    }
    texte = {
        "einrichten": "Profil, Suchbegriffe und Quellen stehen" if einrichten_fertig else "Profil, Suchbegriffe, Quellen",
        "suchen": (bausteine["such_titel"] if such_status in {"nie", "dringend"}
                   else f"Suchlauf fertig, {bausteine['browser_n']} offen" if f.get("browser_offen")
                   # #1364: der ruhige Hinweis ab SUCHE_RUHIG_AB_TAGEN
                   else f"{bausteine['such_titel']}, neue Stellen könnten da sein" if such_status == "veraltet"
                   else "Heute gesucht" if such_status == "aktuell" else "Stand der Suche unbekannt"),
        "sichten": f"{bausteine['ungesichtet_n']} noch nicht angesehen" if f.get("ungesichtet") else "Nichts Neues",
        "bewerten": f"{_n(f.get('gesichtet'), 'Stelle', 'Stellen')} noch nicht bewertet" if f.get("gesichtet") else "Nichts offen",
        "bewerben": f"{bausteine['zu_bewerben_n']} ohne Bewerbung" if f.get("zu_bewerben") else "Nichts offen",
        "nachfassen": f"{bausteine['faellig_n']} fällig" if f.get("faellig") else "Nichts fällig",
    }
    aktuell = stufe.get("schritt") or ""
    kette = []
    for sid, name in SCHRITTE:
        zustand = "aktuell" if sid == aktuell else "erledigt" if fertig[sid] else "offen"
        ziel = dict(SCHRITT_ZIEL[sid])
        if sid == "einrichten" and aktuell == "einrichten":
            haupt = (stufe.get("wege") or [{}])[0]
            if haupt.get("art") == "seite":
                ziel = {"ziel": haupt.get("ziel")}
        kette.append({"id": sid, "name": name, "zustand": zustand, "zahl": zahlen.get(sid, 0),
                      "text": texte[sid], **ziel})
    return kette


def stellen_stand(jobs, jetzt: datetime | None = None) -> dict:
    """Was in der Liste auf den Menschen wartet (#1366).

    "Ungesichtet" heisst dasselbe wie der Filter "nur ungepruefte" der
    Stellenliste: `passung.zustand(...)` = ungeprueft (kein gelesenes Urteil,
    keine Sichtung). Eine Definition, drei Leser (Liste, Plakette, Fuehrung).
    "Zu bewerben": Urteil EMPFOHLEN oder BEDINGT, oder vorgemerkt.
    """
    from . import passung
    from . import uhr
    jetzt = jetzt or datetime.now().astimezone()
    grenze = jetzt - timedelta(days=1)
    ungesichtet = neu = gesichtet = zu_bewerben = 0
    for job in jobs or []:
        art = passung.zustand_art(job)
        if art == passung.UNGEPRUEFT:
            ungesichtet += 1
            gefunden = uhr.zeitpunkt(job.get("found_at"))
            if gefunden and gefunden >= grenze:
                neu += 1
        elif art == passung.GESICHTET:
            gesichtet += 1
        urteil = (job.get("analyse_urteil") or "").strip().upper()
        if urteil in ("EMPFOHLEN", "BEDINGT") or job.get("is_pinned"):
            zu_bewerben += 1
    return {"ungesichtet": ungesichtet, "neu": neu, "gesichtet": gesichtet,
            "zu_bewerben": zu_bewerben}


def fuehrung_bauen(f: dict, browser_prompt: str = "") -> dict:
    """Die Antwort auf "was ist als Naechstes dran?" aus den Fakten.

    Liefert die Stufe samt Begruendung, Wegen, Satz fuer Claude, Kette und
    Nebenhinweis. `build_workspace_summary` legt sie als `readiness` ab.
    """
    stage = stufe_waehlen(f)
    bausteine = _bausteine(f)
    ueberschreibungen = {}
    if stage == "jobsuche_erneuern":
        ueberschreibungen["tone"] = "blue" if f.get("such_status") == "nie" else "yellow"
    stufe = readiness_stufe(stage, **ueberschreibungen)
    if stage == "browser_quellen":
        stufe["wege"][0]["prompt"] = browser_prompt
        if not browser_prompt:  # ohne Auftrag kein Knopf, der nichts kopiert
            stufe["wege"] = stufe["wege"][1:]
        stufe["action_type"] = "prompt"
        stufe["action_target"] = browser_prompt
    for feld in ("headline", "description", "claude"):
        stufe[feld] = _fuellen(stufe.get(feld, ""), bausteine)
    stufe["begruendung"] = stufe["description"]
    stufe["claude_text"] = stufe.pop("claude")
    # #1364: die zwei Stufen "Suche ist alt" — ab 1 Tag ruhig, ab 7 Tagen Hauptknopf.
    such_status = f.get("such_status")
    stufe["suche_hinweis"] = ("dringend" if such_status in {"nie", "dringend"}
                              else "ruhig" if such_status == "veraltet" else None)
    # #1366: eine faellige Nachfassung bleibt sichtbar, auch wenn sie nicht die Stufe ist.
    stufe["nebenhinweis"] = None
    if stage != "nachfassen" and f.get("faellig") and f.get("has_profile"):
        stufe["nebenhinweis"] = {
            "text": f"{bausteine['faellig_n']} {bausteine['faellig_sind']} fällig",
            "ziel": "bewerbungen", "label": "Bewerbungen öffnen"}
    stufe["kette"] = _kette(f, stufe, bausteine)
    stufe["fakten"] = {k: f.get(k) for k in ("ungesichtet", "neu", "gesichtet", "zu_bewerben",
                                              "faellig", "ueberfaellig")}
    stufe["fakten"]["browser_offen"] = list(f.get("browser_offen") or [])
    return stufe


_STATUS_LESBAR = {
    "offen": "offen", "beworben": "beworben", "eingangsbestaetigung": "Eingangsbestätigung",
    "interview": "Interview", "zweitgespraech": "Zweitgespräch",
    "interview_abgeschlossen": "Interview abgeschlossen", "angebot": "Angebot",
}


def _laufende_nach_status(applications) -> dict:
    """#1480: laufende Bewerbungen je Status, in der Reihenfolge eines Verlaufs."""
    from .bewerbung_status import ALLE, unterwegs
    zaehler: dict = {}
    for a in applications or []:
        s = (a.get("status") or "").strip().lower()
        if unterwegs(s):
            zaehler[s] = zaehler.get(s, 0) + 1
    return {s: zaehler[s] for s in sorted(zaehler, key=lambda s: ALLE.index(s) if s in ALLE else len(ALLE))}


def _badge_titel(stellen: int, faellig: int, quellen: dict, suche: dict,
                 fehlend: list, ungesichtet: int | None = None, browser_offen=None,
                 laufend: dict | None = None) -> dict:
    """Was die Zahl in der Seitenleiste bedeutet (G61, #1087 B6)."""
    titel = {}
    if stellen:
        # Die Zahl sind die aktiven Stellen (wieder wie bis 1.8); der Titel nennt, wie viele davon ungesehen sind.
        titel["stellen"] = f"{stellen} aktive Stelle" if stellen == 1 else f"{stellen} aktive Stellen"
        if ungesichtet and ungesichtet >= stellen:
            titel["stellen"] += (", sie wartet auf deine Entscheidung" if stellen == 1
                                 else ", alle warten auf deine Entscheidung")
        elif ungesichtet:
            titel["stellen"] += (", davon wartet 1 auf deine Entscheidung" if ungesichtet == 1
                                 else f", davon warten {ungesichtet} auf deine Entscheidung")
        elif ungesichtet is not None:
            titel["stellen"] += ", alle angesehen"
    if browser_offen:
        titel["stellen"] = (titel.get("stellen", "") + ("; " if titel.get("stellen") else "")
                            + _n(len(browser_offen), "Browser-Quelle", "Browser-Quellen")
                            + (" steht" if len(browser_offen) == 1 else " stehen") + " noch aus")
    # #1480: die Zahl sind die laufenden Bewerbungen; der Titel nennt die Aufteilung und, wenn es sie gibt, die faelligen.
    teile = []
    if laufend:
        gesamt = sum(laufend.values())
        teile.append(("1 laufende Bewerbung" if gesamt == 1 else f"{gesamt} laufende Bewerbungen") + ": "
                     + ", ".join(f"{n} {_STATUS_LESBAR.get(s, s)}" for s, n in laufend.items()))
    if faellig:
        teile.append((f"{faellig} Nachfassung ist" if faellig == 1
                      else f"{faellig} Nachfassungen sind") + " fällig")
    if teile:
        titel["bewerbungen"] = "; ".join(teile)
    einstellungen = []
    if quellen.get("active", 0) == 0:
        einstellungen.append("keine Jobbörse ausgewählt")
    elif suche.get("status") in {"nie", "dringend"}:
        einstellungen.append("noch keine Suche" if suche.get("status") == "nie"
                             else "letzte Suche liegt lange zurück")
    if einstellungen:
        satz = "; ".join(einstellungen)
        titel["einstellungen"] = satz[:1].upper() + satz[1:]
    if fehlend:
        titel["profil"] = "Im Profil fehlt noch: " + ", ".join(fehlend)
    return titel


def _badge_kurz(stellen: int, faellig: int, einstellungen: int, luecken: int,
                ungesichtet: int | None = None, browser_offen=None, laufend: int = 0) -> dict:
    """Das Wort HINTER der Zahl in der Seitenleiste (#1170 U17).

    Die vier Zahlen meinen Verschiedenes - Luecken im Profil, aktive Stellen, faellige Nachfassungen, Hinweise zu den
    Einstellungen - und sahen gleich aus; was sie bedeuten, stand nur im Hover-Titel (`_badge_titel`). Das Wort steht
    jetzt neben der Zahl. Es steht nur, wo es eine Zahl gibt.

    #1366/#1367 (E4 aus #1368): die Plakette an "Stellen" zaehlt die UNGESICHTETEN Stellen, wenn die Zahl bekannt ist
    ("neu"), und nennt ausstehende Browser-Quellen lesbar ("+2 Browser").
    """
    kurz: dict = {}
    if luecken:
        kurz["profil"] = "Lücke" if luecken == 1 else "Lücken"
    # Nutzerwunsch 14.12.2026: die ZAHL ist wieder die Anzahl aktiver Stellen (wie bis 1.8); was davon noch nicht
    # angesehen ist, sagt das Wort daneben ("3 neu"), sonst "aktiv".
    if stellen:
        kurz["stellen"] = f"{ungesichtet} neu" if ungesichtet else "aktiv"
    if browser_offen:
        kurz["stellen"] = ((kurz.get("stellen", "") + " · ") if kurz.get("stellen") else "") \
            + f"+{len(browser_offen)} Browser"
    # #1480: "13 laufen · 2 fällig" - die Zahl sind die laufenden Bewerbungen, Faelliges steht dahinter. Laeuft
    # nichts, aber etwas ist faellig, ist die Zahl die der faelligen (jede Zahl hat ihr Wort, #1170).
    if laufend:
        kurz["bewerbungen"] = ("läuft" if laufend == 1 else "laufen") + (f" · {faellig} fällig" if faellig else "")
    elif faellig:
        kurz["bewerbungen"] = "fällig"
    if einstellungen:
        kurz["einstellungen"] = "Hinweis" if einstellungen == 1 else "Hinweise"
    return kurz


def build_workspace_summary(
    profile: dict | None,
    jobs,
    applications,
    source_summary: dict,
    search_status: dict,
    follow_up_summary: dict,
    suchbegriffe_gesetzt: bool | None = None,
    browser: dict | None = None,
) -> dict:
    """Aggregate the workspace state for top-level guidance.

    `suchbegriffe_gesetzt` (#1364) und `browser` (#1367, aus `browser_stand`)
    sind optional: fehlen sie, entscheiden sie nichts (unbekannt ist kein
    "fehlt"). `workspace_aus_db` liefert beide.
    """
    jobs = list(jobs or [])
    applications = list(applications or [])
    browser = browser or {}
    # #1103: ohne `arbeitgeber_ausgefallen` zaehlte sie als aktiv.
    from .bewerbung_status import ARCHIV as archive_statuses
    active_applications = [a for a in applications if a.get("status") not in archive_statuses]
    laufend = _laufende_nach_status(applications)  # #1480: Zahl an "Bewerbungen" in der Seitenleiste
    profile_summary = summarize_profile(profile)
    completeness = get_profile_completeness(profile)

    missing_areas = []
    if profile:
        missing_areas = [
            label for label, ok in get_profile_completeness_labels(profile).items() if not ok
        ]

    stand = stellen_stand(jobs)
    fakten = {
        "has_profile": profile is not None,
        "completeness": completeness["completeness"],
        "fehlt": missing_areas,
        "suchbegriffe": suchbegriffe_gesetzt,
        "quellen_aktiv": source_summary.get("active", 0),
        "such_status": search_status.get("status"),
        "such_tage": search_status.get("days_ago"),
        "browser_offen": list(browser.get("offen") or []),
        "faellig": follow_up_summary.get("due", 0),
        "ueberfaellig": follow_up_summary.get("overdue", 0),
        **stand,
    }
    readiness = fuehrung_bauen(fakten, browser_prompt=browser.get("prompt") or "")

    # #397: Inactivity detection — check when user last took meaningful action
    inactivity_days = None
    inactivity_hint = None
    if applications:
        # #1103: das JUENGSTE Datum, nicht das erste vorhandene — sonst
        # zaehlt eine Statusaenderung von gestern nie, sobald applied_at
        # gesetzt ist.
        last_dates = [
            str(a.get(field))[:10]
            for a in applications
            for field in ("applied_at", "updated_at", "created_at")
            if a.get(field)
        ]
        if last_dates:
            try:
                last_activity = max(last_dates)
                days_since = (datetime.now() - datetime.strptime(last_activity, "%Y-%m-%d")).days
                if days_since >= 7:
                    inactivity_days = days_since
                    if days_since >= 21:
                        inactivity_hint = f"Seit {days_since} Tagen keine Aktivität — brauchst du Hilfe beim Wiedereinstieg?"
                    elif days_since >= 14:
                        inactivity_hint = f"Seit {days_since} Tagen nichts passiert — schau mal nach deinen offenen Bewerbungen."
                    else:
                        inactivity_hint = f"Letzte Aktivität vor {days_since} Tagen. Bleib dran!"
            except (ValueError, TypeError):
                pass

    # #180: Zähle aktive Jobs ohne Beschreibung — Dashboard-Hinweis
    jobs_ohne_beschreibung = sum(
        1 for j in jobs
        if len((j.get("description") or "").strip()) < 50 and j.get("score", 0) > 0
    )

    # Aufgaben/Todos für das Dashboard (#180, #182)
    todos = []
    if jobs_ohne_beschreibung > 0:
        todos.append({
            "typ": "beschreibung_nachladen",
            "prioritaet": "hoch",
            "text": f"{jobs_ohne_beschreibung} Stellen ohne Beschreibung — Score ist unzuverlässig. "
                    "Öffne die Stellen und lade die Beschreibung nach.",
            # #1200 A12: stellen_anzeigen kennt keinen Filter beschreibung_fehlt;
            # es markiert die Stellen, das Nachladen holt den Text. (Nicht
            # stellen_qualitaet_pruefen: das ist ein Wartungswerkzeug, H21.)
            "aktion": ("stellen_anzeigen() — Stellen mit beschreibung_fehlt; je Stelle "
                       "stellenbeschreibung_nachladen(stellen_hash)"),
        })

    einstellungen_zahl = (
        (1 if source_summary["active"] == 0 else 0)
        + (1 if source_summary["active"] > 0 and search_status["status"] in {"nie", "dringend"} else 0)
    )

    return {
        "has_profile": profile is not None,
        "profile_name": profile_summary["name"],
        "profile": {
            "completeness": completeness["completeness"],
            "complete": completeness["complete"],
            "total": completeness["total"],
            "missing_areas": missing_areas,
            "positionen": profile_summary["positionen"],
            "skills": profile_summary["skills"],
            "dokumente": profile_summary["dokumente"],
        },
        "sources": source_summary,
        "search": search_status,
        "suchbegriffe_gesetzt": suchbegriffe_gesetzt,
        "browser": {"offen": fakten["browser_offen"],
                    "uebersprungen": bool(browser.get("uebersprungen"))},
        "jobs": {"active": len(jobs), "ohne_beschreibung": jobs_ohne_beschreibung, **stand},
        "todos": todos,
        "applications": {
            "total": len(applications),
            "active": len(active_applications),
            "archived": len(applications) - len(active_applications),
            "follow_ups_total": follow_up_summary["total"],
            "follow_ups_due": follow_up_summary["due"],
            "follow_ups_overdue": follow_up_summary.get("overdue", 0),
        },
        "inactivity": {
            "days": inactivity_days,
            "hint": inactivity_hint,
        } if inactivity_days else None,
        "readiness": readiness,
        # G61 (#1087 B6): eine Zahl in der Seitenleiste heisst "hier
        # braucht etwas Aufmerksamkeit", und ihr Titel sagt was. Bis
        # v1.7.135 zaehlte die Bewerbungen-Zahl alle laufenden
        # Bewerbungen — eine Zahl, bei der nichts zu tun ist.
        # #1366 (E4) zaehlte hier die ungesichteten Stellen; seit 14.12.2026 wieder alle aktiven (Nutzerwunsch),
        # die ungesichteten nennt das Wort daneben (`_badge_kurz`).
        "navigation": {
            "jobs_badge": format_nav_badge(len(jobs)),
            "applications_badge": format_nav_badge(sum(laufend.values()) or follow_up_summary["due"]),  # #1480
            "settings_badge": format_nav_badge(einstellungen_zahl),
            "profile_badge": format_nav_badge(len(missing_areas)),
            "titel": _badge_titel(len(jobs), follow_up_summary["due"],
                                  source_summary, search_status, missing_areas,
                                  ungesichtet=stand["ungesichtet"],
                                  browser_offen=fakten["browser_offen"], laufend=laufend),
            # #1170 U17: das Wort hinter der Zahl ("2 faellig"), nicht nur der Hover-Titel
            "kurz": _badge_kurz(len(jobs), follow_up_summary["due"], einstellungen_zahl, len(missing_areas),
                                ungesichtet=stand["ungesichtet"], browser_offen=fakten["browser_offen"],
                                laufend=sum(laufend.values())),
        },
    }


# ── Browser-Quellen als Teil von "Suchen" (#1367) ──────────────────────

# Profil-Einstellung: der Suchlauf (`last_search_at`), fuer den der Mensch
# den Browser-Teil ausdruecklich uebersprungen hat. Gilt bis zum naechsten
# Suchlauf (dann stimmt der Wert nicht mehr) und ist rueckgaengig zu machen.
BROWSER_UEBERSPRUNGEN = "browser_quellen_uebersprungen_fuer"


def _letzter_browserlauf(db, key: str):
    from . import uhr
    try:
        laeufe = db.get_scraper_runs(scraper_name=key, limit=50)
    except Exception:
        return None
    zeiten = [uhr.zeitpunkt(r.get("run_at")) for r in laeufe
              if str(r.get("detail") or "").startswith("Browserlauf")]
    zeiten = [z for z in zeiten if z]
    return max(zeiten) if zeiten else None


def browser_stand(db, last_search_at: str | None = None, auswahl=None) -> dict:
    """Welche gewaehlten Browser-Quellen nach dem letzten Suchlauf noch ausstehen.

    Grundlage ist dieselbe Liste wie die Karte auf der Stellenseite
    (`browser_handoff.browser_quellen`, Arten "uebersprungen" und
    "intern_ausgefallen"). Eine Quelle steht aus, wenn seit dem letzten
    Suchlauf kein Browserlauf fuer sie verbucht ist (`record_browser_run`).
    Vor dem ersten Suchlauf steht nichts aus: dann ist "Suchen" der Schritt.
    """
    from . import browser_handoff, uhr
    from .search_service import aktive_quellen
    leer = {"offen": [], "keys": [], "quellen": [], "uebersprungen": False, "prompt": "",
            "letzte_laeufe": {}}
    if auswahl is None:
        auswahl = aktive_quellen(db) or []
    if not auswahl:
        return leer
    try:
        eintraege = browser_handoff.browser_quellen(db, auswahl=auswahl, ersatzwege={})
    except Exception:
        return leer
    relevant = [e for e in eintraege
                if e["art"] in (browser_handoff.UEBERSPRUNGEN, browser_handoff.INTERN_AUSGEFALLEN)]
    if not relevant:
        return leer
    erg = dict(leer, quellen=[e["name"] for e in relevant])
    suche = uhr.zeitpunkt(last_search_at)
    if not suche:
        return erg
    if str(db.get_profile_setting(BROWSER_UEBERSPRUNGEN, "") or "") == str(last_search_at):
        erg["uebersprungen"] = True
        return erg
    offen = []
    for e in relevant:
        lauf = _letzter_browserlauf(db, e["key"])
        erg["letzte_laeufe"][e["key"]] = lauf.isoformat() if lauf else None
        if not lauf or lauf < suche:
            offen.append(e)
    erg["offen"] = [e["name"] for e in offen]
    erg["keys"] = [e["key"] for e in offen]
    erg["prompt"] = browser_handoff.prompt(offen) if offen else ""
    return erg


def browser_ueberspringen(db, ueberspringen: bool = True) -> dict:
    """Den Browser-Teil fuer den aktuellen Suchlauf ueberspringen oder zuruecknehmen (#1367)."""
    letzte = db.get_profile_setting("last_search_at")
    db.set_profile_setting(BROWSER_UEBERSPRUNGEN, (letzte or "") if ueberspringen else "")
    return browser_stand(db, letzte)


def workspace_aus_db(db) -> dict:
    """Der Arbeitsstand aus der Datenbank — fuer Dashboard und Claude (H32).

    Bis v1.7.134 setzte nur das Dashboard ihn zusammen; `profil_status`
    nannte deshalb mit Profil gar keinen naechsten Schritt.
    """
    from ..job_scraper import SOURCE_REGISTRY
    from .search_service import aktive_quellen, get_search_status, summarize_active_sources

    last_search_at = db.get_profile_setting("last_search_at")
    auswahl = aktive_quellen(db, SOURCE_REGISTRY) or []
    profil = db.get_profile()
    return build_workspace_summary(
        profile=profil,
        jobs=db.get_active_jobs(exclude_applied=True, exclude_blacklisted=True),
        applications=db.get_applications(),
        source_summary=summarize_active_sources(auswahl, SOURCE_REGISTRY.keys()),
        search_status=get_search_status(last_search_at, now=datetime.now()),
        follow_up_summary=summarize_follow_ups(db.get_pending_follow_ups()),
        suchbegriffe_gesetzt=_suchbegriffe_gesetzt(db) if profil else None,
        browser=browser_stand(db, last_search_at, auswahl=auswahl) if profil else None,
    )


def _suchbegriffe_gesetzt(db) -> bool | None:
    try:
        kriterien = db.get_search_criteria() or {}
    except Exception:
        return None
    return bool(kriterien.get("keywords_muss"))


def naechster_schritt(db, summary: dict | None = None) -> dict:
    """Der naechste Schritt als Satz fuer Claude — aus DERSELBEN Rechnung wie
    die Karte im Dashboard (H32, #1087 G14, #1364).

    Mit einer Zusammenfassung aus `build_workspace_summary` steht der Satz
    fertig in `readiness.claude_text`. Eine Zusammenfassung ohne Angabe zu den
    Suchbegriffen (aeltere Aufrufer) fragt sie nach; fehlen sie, gilt die
    Stufe `suchbegriffe`, sofern die Reihenfolge sie nicht schon hinter sich hat.
    """
    s = summary or workspace_aus_db(db)
    readiness = s.get("readiness") or {}
    stufe = readiness.get("stage", "onboarding")
    if s.get("has_profile") and s.get("suchbegriffe_gesetzt") is None \
            and STUFEN_REIHENFOLGE.index(stufe if stufe in STUFEN_REIHENFOLGE else "im_fluss") \
            > STUFEN_REIHENFOLGE.index("suchbegriffe"):
        if _suchbegriffe_gesetzt(db) is False:
            stufe = "suchbegriffe"
            readiness = {}
    if readiness.get("claude_text") and readiness.get("stage") == stufe:
        return {"stufe": stufe, "text": readiness["claude_text"]}
    # Eine Zusammenfassung ohne fertigen Satz (Tests, aeltere Aufrufer):
    # derselbe Katalog, gefuellt aus dem, was sie traegt.
    such = s.get("search") or {}
    jobs = s.get("jobs") or {}
    bew = s.get("applications") or {}
    fakten = {
        "fehlt": (s.get("profile") or {}).get("missing_areas") or [],
        "such_status": such.get("status"), "such_tage": such.get("days_ago"),
        "browser_offen": (s.get("browser") or {}).get("offen") or [],
        "ungesichtet": jobs.get("ungesichtet", jobs.get("active", 0)),
        "neu": jobs.get("neu", 0), "gesichtet": jobs.get("gesichtet", 0),
        "zu_bewerben": jobs.get("zu_bewerben", jobs.get("active", 0)),
        "faellig": bew.get("follow_ups_due", 0),
    }
    text = _fuellen(READINESS_STUFEN.get(stufe, READINESS_STUFEN["im_fluss"])["claude"], _bausteine(fakten))
    return {"stufe": stufe, "text": text}


def fuehrung_aus_db(db) -> dict:
    """Nur die Fuehrung (`readiness`) — fuer Werkzeuge, Hilfe und Elwosa (#1368, #1370)."""
    return workspace_aus_db(db).get("readiness") or {}
