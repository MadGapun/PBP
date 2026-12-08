"""Gemeinsame Profil-Logik für Dashboard und MCP-Tools."""

import json


PROFILE_COMPLETENESS_CHECKS = (
    ("name", "Name"),
    ("kontakt", "Kontaktdaten (E-Mail/Telefon)"),
    ("adresse", "Adresse"),
    ("zusammenfassung", "Kurzprofil/Summary"),
    ("berufserfahrung", "Berufserfahrung"),
    ("projekte", "Projekte (STAR)"),
    ("ausbildung", "Ausbildung"),
    ("skills", "Skills"),
    ("praeferenzen", "Job-Praeferenzen"),
)


def get_profile_preferences(profile: dict | None) -> dict:
    """Liefert Job-Praeferenzen als robust geparstes Dict."""
    if not profile:
        return {}

    prefs = profile.get("preferences", {})
    if isinstance(prefs, dict):
        return prefs
    if not prefs:
        return {}
    if isinstance(prefs, str):
        try:
            data = json.loads(prefs)
        except json.JSONDecodeError:
            return {}
        return data if isinstance(data, dict) else {}
    return {}


def _jahr_oder_stufe(wert):
    """Ganze Zahl oder None (leer, Text, nicht lesbar, 0). Eine Stufe liegt bei 1 bis 5, ein Jahr ueber 1900 (das Dashboard
    begrenzt beides so); 0 schickt ein Aufrufer fuer „nicht gesetzt“ („0 = aktuell/unbekannt“ steht in der Beschreibung von
    `skill_hinzufuegen`) und ist weder ein Ende noch ein Niveau."""
    if isinstance(wert, bool):
        return None
    try:
        zahl = int(wert) if wert not in (None, "") else None
    except (TypeError, ValueError):
        return None
    return zahl if zahl is not None and zahl > 0 else None


def skill_stand(skill: dict | None) -> dict:
    """Der Stand eines Skills: heutiges Koennen getrennt von der Spitze (#1190).

    `level` in der Tabelle ist die SPITZE eines Berufslebens. Was ein Mensch heute
    kann, steht in `level_current`; ein gesetztes `end_year` heisst: seit diesem
    Jahr nicht mehr eingesetzt. Die Oberflaeche zeigt den aktuellen Stand und bei
    ruhenden Skills „ruht (Spitze x/5)“. Wer ueber das Koennen eines Menschen
    spricht, nimmt `level_aktuell` — die Spitze allein macht aus einem Wissen von
    2003 einen Experten von heute.

    `level_aktuell` ist None, wenn der Skill ruht und kein heutiges Niveau
    eingetragen ist: dann steht nichts fest, und es ist nachzufragen.

    #1379: eine Stufe aus einem Import (`eingeschaetzt` = 0) ist ein Platzhalter,
    keine Angabe des Menschen. Sie gilt als unbekannt: `level_aktuell` und
    `level_spitze` sind None, `eingeschaetzt` ist False, `stand` sagt es.
    """
    s = skill or {}
    if not ist_eingeschaetzt(s):
        return {
            "level_aktuell": None,
            "level_spitze": None,
            "ruht": _jahr_oder_stufe(s.get("end_year")) is not None,
            "seit": _jahr_oder_stufe(s.get("start_year")),
            "bis": _jahr_oder_stufe(s.get("end_year")),
            "zuletzt_genutzt": _jahr_oder_stufe(s.get("last_used_year")),
            "stand": STUFE_OFFEN,
            "eingeschaetzt": False,
        }
    spitze = _jahr_oder_stufe(s.get("level"))
    aktuell = _jahr_oder_stufe(s.get("level_current"))
    start = _jahr_oder_stufe(s.get("start_year"))
    ende = _jahr_oder_stufe(s.get("end_year"))
    zuletzt = _jahr_oder_stufe(s.get("last_used_year"))
    aktuell_eingetragen = aktuell is not None
    if aktuell is None and ende is None:
        aktuell = spitze          # laeuft noch, nie abgesenkt: die Spitze IST der Stand
    ruht = ende is not None or (aktuell is not None and spitze is not None and aktuell < spitze)

    teile = []
    if aktuell is not None and spitze is not None and aktuell != spitze:
        teile.append(f"aktuell Lv.{aktuell}")
        teile.append(f"Spitze Lv.{spitze}")
    elif aktuell is not None:
        teile.append(f"Lv.{aktuell}")
    elif spitze is not None:
        teile.append(f"Spitze Lv.{spitze}")
    if ende is not None:
        teile.append(f"ruht seit {ende}")
        if not aktuell_eingetragen:
            teile.append("heutiges Niveau nicht eingetragen")
    return {
        "level_aktuell": aktuell,
        "level_spitze": spitze,
        "ruht": bool(ruht),
        "seit": start,
        "bis": ende,
        "zuletzt_genutzt": zuletzt,
        "stand": ", ".join(teile),
        "eingeschaetzt": True,
    }


STUFE_OFFEN = "Stufe noch nicht eingeschätzt"


def ist_eingeschaetzt(skill: dict | None) -> bool:
    """Stammt die Stufe vom Menschen? (#1379) Nur `eingeschaetzt` = 0 heisst nein (Import, Platzhalter); NULL ist
    Bestand von vor 1.9 und gilt wie bisher als Angabe."""
    wert = (skill or {}).get("eingeschaetzt")
    return not (wert is not None and not wert)


def offene_einschaetzungen(skills) -> list:
    """Die Skills, deren Stufe noch niemand eingeschaetzt hat (#1379) — fuer Profilseite, Fit-Analyse und Bewertung."""
    return [s for s in (skills or []) if not ist_eingeschaetzt(s)]


def stufe_heute(skill: dict | None) -> int:
    """Das heutige Niveau als Zahl zum Vergleichen und Sortieren (#1264): `level_aktuell` aus `skill_stand`, 0 wenn
    nichts feststeht (ruht, heutiges Niveau nicht eingetragen). Wer „Experte“ zaehlt oder nach Koennen sortiert, nimmt
    diese Zahl, nie `level` — das ist die Spitze."""
    return skill_stand(skill)["level_aktuell"] or 0


def summarize_profile(profile: dict | None) -> dict:
    """Erzeugt eine kleine gemeinsame Profil-Zusammenfassung."""
    if not profile:
        return {
            "name": None,
            "positionen": 0,
            "skills": 0,
            "dokumente": 0,
        }

    return {
        "name": profile.get("name"),
        "positionen": len(profile.get("positions", [])),
        "skills": len(profile.get("skills", [])),
        "dokumente": len(profile.get("documents", [])),
    }


def get_profile_status_payload(
    profile: dict | None,
    dashboard_url: str = "",
) -> dict:
    """Liefert die gemeinsame Payload für den MCP-Profilstatus."""
    if not dashboard_url:
        from .dashboard_link import dashboard_link
        dashboard_url = dashboard_link()
    if profile is None:
        return {
            "status": "kein_profil",
            "nachricht": "Noch kein Profil vorhanden. Sag Claude: \"Starte die Ersterfassung\".",
            "dashboard_url": dashboard_url,
        }

    summary = summarize_profile(profile)
    return {
        "status": "vorhanden",
        "name": summary["name"],
        "positionen": summary["positionen"],
        "skills": summary["skills"],
        "dokumente": summary["dokumente"],
        "dashboard_url": dashboard_url,
    }


def _build_profile_checks(profile: dict | None) -> dict:
    """Berechnet die Roh-Checks für die Profilvollstaendigkeit."""
    if not profile:
        return {}

    positions = profile.get("positions", [])
    education = profile.get("education", [])
    skills = profile.get("skills", [])
    from .ersterfassung_phasen import stand as _phasen_stand
    _stand = _phasen_stand(profile, offen_beachten=False)

    return {
        "name": bool(profile.get("name")),
        "kontakt": bool(profile.get("email") or profile.get("phone")),
        "adresse": bool(profile.get("address") or profile.get("city")),
        "zusammenfassung": bool(profile.get("summary")),
        # #1108: dieselbe Regel wie die Ersterfassung — ein bestaetigtes
        # "trifft nicht zu" ist erledigt.
        "berufserfahrung": _stand["berufserfahrung"],
        "projekte": any(pos.get("projects") for pos in positions),
        "ausbildung": _stand["ausbildung"],
        "skills": len(skills) > 0,
        "praeferenzen": _stand["praeferenzen"],
    }


def get_profile_completeness(profile: dict | None) -> dict:
    """Berechnet Profilvollstaendigkeit für Dashboard und Tools."""
    checks = _build_profile_checks(profile)
    total = len(PROFILE_COMPLETENESS_CHECKS)
    if not checks:
        return {"completeness": 0, "complete": 0, "total": total, "checks": {}}

    complete = sum(1 for value in checks.values() if value)
    return {
        "completeness": int(complete / total * 100),
        "complete": complete,
        "total": total,
        "checks": checks,
    }


def get_profile_completeness_labels(profile: dict | None) -> dict:
    """Liefert dieselben Vollstaendigkeitsregeln mit Nutzer-Labels."""
    checks = _build_profile_checks(profile)
    return {
        label: checks.get(key, False)
        for key, label in PROFILE_COMPLETENESS_CHECKS
    }
