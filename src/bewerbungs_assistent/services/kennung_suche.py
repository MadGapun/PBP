"""Eine Kennung finden, egal welche Art von Objekt sie traegt (#1416).

Die Kennung (8 Hexzeichen, bei Stellen der Hash) ist der kuerzeste Weg
zwischen Dashboard und Claude: Claude nennt sie, Karten tragen sie, ein Klick
kopiert sie. Bis 1.8.14 fand die Suche oben im Dashboard sie nicht — sie
suchte nur in Titeln und Texten.

Regeln:
* Erkannt wird eine Eingabe, die wie eine Kennung aussieht: Hex, mindestens
  6 Zeichen, auch mit Vorsatz (`APP-`, `JOB-`, `DOC-`, `EML-`, `APT-`,
  „Aufgabe …“, „Nachfassung …“) oder Profil-Praefix (`<profil>:`).
* Gesucht wird ueber ALLE Objektarten. Passt ein Praefix zu mehreren
  Objekten, kommen ALLE — PBP waehlt nie still eins aus (#1080: „PBP raet nicht“).
* Stellen werden mit ihrer oeffentlichen Kennung gezeigt (ohne Profil-Praefix,
  siehe `Database._public_job_hash`).

Abgrenzung: `services/search_service.py` ist der Stand der Jobsuche (Quellen,
letzte Suche) und hat mit dieser Suche nichts zu tun.
"""
from __future__ import annotations

import logging
import re

from .anzeigenamen import datum_text, status_text
from .dashboard_link import hash_ziel

logger = logging.getLogger(__name__)

MIN_ZEICHEN = 6
_VORSATZ = re.compile(
    r"^(?:(?:app|job|doc|eml|apt|tsk)-|(?:aufgabe|nachfassung|bewerbung|stelle|dokument|termin|kontakt)\s+)",
    re.I)
_HEX = re.compile(r"^[0-9a-f]+$")


def kennung_aus_eingabe(text: str) -> str | None:
    """Die Kennung aus einer Eingabe (klein, ohne Vorsatz und Profil-Praefix), sonst None."""
    t = (text or "").strip().strip("`'\"").lower()
    t = _VORSATZ.sub("", t).strip()
    if ":" in t:
        t = t.rsplit(":", 1)[-1].strip()
    if len(t) < MIN_ZEICHEN or not _HEX.match(t):
        return None
    return t


def _alle(conn, sql: str, args: tuple, art: str, luecken: list) -> list:
    try:
        return conn.execute(sql, args).fetchall()
    except Exception as exc:  # noqa: BLE001 -- eine Art, die nicht lesbar ist, wird benannt (#989)
        logger.warning("Kennungssuche: %s nicht lesbar: %s", art, exc)
        luecken.append(art)
        return []


def suche_kennung(db, text: str, limit: int = 20) -> dict:
    """Alle Objekte, deren Kennung mit der Eingabe beginnt.

    Antwort: {"kennung": str|None, "treffer": [...], "eindeutig": bool, "nicht_lesbar": [...]}.
    Jeder Treffer hat dieselbe Form wie die Treffer der Suche oben (`kind`, `id`, `title`, `subtitle`, `url`).
    """
    kennung = kennung_aus_eingabe(text)
    if not kennung:
        return {"kennung": None, "treffer": [], "eindeutig": False, "nicht_lesbar": []}
    pid = db.get_active_profile_id()
    conn = db.connect()
    muster = f"{kennung}%"
    luecken: list = []
    treffer: list = []

    for a in _alle(conn, "SELECT id, title, company, status FROM applications WHERE LOWER(id) LIKE ? "
                   "AND (profile_id=? OR profile_id IS NULL) LIMIT ?", (muster, pid, limit), "Bewerbungen", luecken):
        treffer.append({"kind": "application", "id": a["id"], "art": "Bewerbung",
                        "title": a["title"] or "(ohne Titel)",
                        "subtitle": " · ".join(t for t in (a["company"], status_text(a["status"] or "offen")) if t),
                        "url": hash_ziel("bewerbungen", a["id"])})

    # Stellen: gespeichert als `<profil>:<hash>`, gezeigt ohne Praefix.
    for j in _alle(conn, "SELECT hash, title, company FROM jobs WHERE (LOWER(hash) LIKE ? OR LOWER(hash) LIKE ?) "
                   "AND (profile_id=? OR profile_id IS NULL) LIMIT ?",
                   (muster, f"{(pid or '').lower()}:{kennung}%", pid, limit), "Stellen", luecken):
        oeffentlich = db._public_job_hash(j["hash"])
        if not str(oeffentlich or "").lower().startswith(kennung):
            continue
        treffer.append({"kind": "job", "id": oeffentlich, "art": "Stelle",
                        "title": j["title"] or "(ohne Titel)", "subtitle": j["company"] or "",
                        "url": hash_ziel("stellen", oeffentlich)})

    for d in _alle(conn, "SELECT id, filename FROM documents WHERE LOWER(id) LIKE ? "
                   "AND (profile_id=? OR profile_id IS NULL) LIMIT ?", (muster, pid, limit), "Dokumente", luecken):
        treffer.append({"kind": "document", "id": d["id"], "art": "Dokument",
                        "title": d["filename"] or "(ohne Namen)", "subtitle": "",
                        "url": hash_ziel("dokumente", d["id"])})

    for t in _alle(conn, "SELECT id, titel, faellig_am, application_id FROM tasks WHERE LOWER(id) LIKE ? "
                   "AND (profile_id=? OR profile_id IS NULL) LIMIT ?", (muster, pid, limit), "Aufgaben", luecken):
        treffer.append({"kind": "task", "id": t["id"], "art": "Aufgabe", "herkunft": "todo",
                        "title": t["titel"] or "(ohne Titel)",
                        "subtitle": f"fällig {datum_text(t['faellig_am'])}" if t["faellig_am"] else "",
                        "application_id": t["application_id"] or "", "url": ""})

    for f in _alle(conn, "SELECT f.id, f.scheduled_date, f.application_id, a.title, a.company FROM follow_ups f "
                   "JOIN applications a ON a.id = f.application_id WHERE LOWER(f.id) LIKE ? "
                   "AND (a.profile_id=? OR a.profile_id IS NULL) LIMIT ?", (muster, pid, limit), "Nachfassungen", luecken):
        treffer.append({"kind": "task", "id": f["id"], "art": "Nachfassung", "herkunft": "nachfass",
                        "title": f"Nachfassen: {f['title'] or 'Bewerbung'}",
                        "subtitle": " · ".join(t for t in (f["company"], datum_text(f["scheduled_date"])) if t),
                        "application_id": f["application_id"] or "", "url": ""})

    for m in _alle(conn, "SELECT id, title, meeting_date, application_id FROM application_meetings WHERE LOWER(id) LIKE ? "
                   "AND (profile_id=? OR profile_id IS NULL) LIMIT ?", (muster, pid, limit), "Termine", luecken):
        treffer.append({"kind": "meeting", "id": m["id"], "art": "Termin",
                        "title": m["title"] or "(ohne Titel)", "subtitle": datum_text(m["meeting_date"] or ""),
                        "application_id": m["application_id"] or "",
                        "url": hash_ziel("bewerbungen", m["application_id"]) if m["application_id"]
                        else hash_ziel("kalender", m["id"])})

    for k in _alle(conn, "SELECT id, full_name, company, position FROM contacts WHERE LOWER(id) LIKE ? "
                   "AND profile_id=? AND COALESCE(is_pending, 0)=0 LIMIT ?", (muster, pid, limit), "Kontakte", luecken):
        treffer.append({"kind": "contact", "id": k["id"], "art": "Kontakt",
                        "title": k["full_name"] or "(ohne Namen)",
                        "subtitle": " · ".join(t for t in (k["position"], k["company"]) if t), "url": ""})

    for e in _alle(conn, "SELECT id, subject, sender FROM application_emails WHERE LOWER(id) LIKE ? "
                   "AND (profile_id=? OR profile_id IS NULL) LIMIT ?", (muster, pid, limit), "E-Mails", luecken):
        treffer.append({"kind": "email", "id": e["id"], "art": "E-Mail",
                        "title": e["subject"] or "(ohne Betreff)", "subtitle": f"Von: {e['sender'] or '?'}", "url": ""})

    for t in treffer:
        # Die Art steht vorn: bei mehreren Treffern muss man sehen, was was ist.
        t["subtitle"] = " · ".join(x for x in (t.pop("art"), t.get("subtitle")) if x)
    return {"kennung": kennung, "treffer": treffer[:limit], "eindeutig": len(treffer) == 1,
            "nicht_lesbar": luecken}
