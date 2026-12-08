"""Task/Todo-System pro Bewerbung (#666, D19, beta.85).

Vier Tools:
  todo_anlegen(bewerbung_id, titel, faellig_am=None, ...)
  todo_erledigen(todo_id, notiz="")
  todo_reaktivieren(todo_id)
  todos_anzeigen(bewerbung_id=None, nur_offen=False)

Generalisierung der Follow-up-Idee. Tasks haben einen Typ
(custom/nachfass/termin/vorbereitung) und einen Status
(offen/erledigt/hinfaellig). Faellig_am ist optional — Tasks
ohne Faelligkeit tauchen nicht in "Offene Aktionen" auf.

Die bestehende `follow_ups`-Tabelle bleibt unangetastet. Tasks ist
eine eigene Schicht — wer den klassischen Nachfass-Flow nutzen will,
geht weiter ueber nachfass_planen. Wer freie Todos pro Bewerbung
will, nutzt todo_anlegen.
"""

from ..services.nutzerfuehrung import leer
from ..services import profilgrenze as _pg  # #1338

# #1412 D7: EIN Name fuer die ID einer Aufgabe — Antwort und Hinweis nennen
# denselben Parameter, den todo_erledigen wirklich hat. `task_id` bleibt als
# Alias (Antworten trugen ihn bis 1.8.7, Claude hat ihn zurueckgeschickt).
TODO_ID_PARAMETER = "todo_id"
TODO_ERLEDIGEN_HINWEIS = (
    f"Task ist offen. Mit todo_erledigen({TODO_ID_PARAMETER}, notiz='...') "
    "abhaken oder mit todo_reaktivieren wieder öffnen."
)


def register(mcp, db, logger):
    """Registriert Task/Todo-Tools."""

    # v1.7.17 (#915): Wall-Clock-Budget gegen stille 4-Minuten-Haenger.
    from ..services.tool_budget import mit_budget as _mit_budget

    @mcp.tool()
    @_mit_budget("todo_anlegen", lese_tool="todos_anzeigen")
    def todo_anlegen(
        titel: str,
        bewerbung_id: str = "",
        faellig_am: str = "",
        beschreibung: str = "",
        typ: str = "custom",
    ) -> dict:
        """Legt einen Todo/Task an (#666, D19).

        v1.7.12 (#815, D35): bewerbung_id ist OPTIONAL — auch Aufgaben
        ohne Bewerbungsbezug ("Lebenslauf-Variante aktualisieren",
        "Suchkriterien nachschärfen") sind reguläre Datensätze. Vorher
        landeten sie in Notizen, Chats oder gar nicht: 5 Aufgaben auf 94
        Bewerbungen war kein Nutzungsmuster, sondern ein Zugangsproblem.

        Args:
            titel: Kurzer Titel (z.B. "Gehalt recherchieren",
                "Referenzen zusammenstellen")
            bewerbung_id: Optional — ID der Bewerbung (aus
                bewerbungen_anzeigen). Leer = freie Aufgabe am Profil.
            faellig_am: Optional. YYYY-MM-DD. Mit Fälligkeit erscheint
                der Task in "Offene Aktionen" / im Kalender.
            beschreibung: Optionaler Langtext (Notizen, Checkliste).
            typ: custom (Default) | nachfass | termin | vorbereitung.
                Unbekannte Werte werden auf 'custom' normalisiert.
        """
        app = None
        if bewerbung_id:
            app = _pg.bewerbung_des_aktiven_profils(db, bewerbung_id)
            if not app:
                return {"fehler": "Bewerbung nicht gefunden. Prüfe ID mit bewerbungen_anzeigen()."}
        if not (titel or "").strip():
            return {"fehler": "titel ist Pflicht."}
        # #1148: dieselbe offene Aufgabe nicht zweimal anlegen
        from ..services import doppelanlage as _da
        _schon = _da.todo(db, bewerbung_id, titel.strip(), faellig_am)
        if _schon:
            antwort = _da.antwort(
                "todo", _schon, f"Die offene Aufgabe '{titel.strip()}'",
                "Abhaken: todo_erledigen(todo_id=...).")
            antwort["task_id"] = _schon
            antwort[TODO_ID_PARAMETER] = _schon
            return antwort
        try:
            tid = db.add_task({
                "application_id": bewerbung_id or None,
                "titel": titel,
                "faellig_am": faellig_am or None,
                "beschreibung": beschreibung or "",
                "typ": typ or "custom",
            })
        except ValueError as exc:
            return {"fehler": str(exc)}
        result = {
            "status": "angelegt",
            "task_id": tid,
            TODO_ID_PARAMETER: tid,
            "titel": titel,
            "faellig_am": faellig_am or None,
            "typ": typ or "custom",
            "hinweis": TODO_ERLEDIGEN_HINWEIS,
        }
        if app:
            result["bewerbung"] = app.get("title", "")
            result["firma"] = app.get("company", "")
        else:
            result["bewerbungsbezug"] = "keiner (freie Aufgabe)"
        return result

    @mcp.tool()
    def todo_erledigen(todo_id: str = "", notiz: str = "", task_id: str = "") -> dict:
        """Markiert einen Todo als erledigt (#666, D19).

        Args:
            todo_id: ID des Todos (aus todos_anzeigen / todo_anlegen)
            notiz: Optionale Abschluss-Notiz (z.B. "Recruiter hat angerufen")
            task_id: Alias für todo_id
        """
        todo_id = todo_id or task_id
        if not todo_id:
            return {"fehler": "todo_id fehlt (aus todos_anzeigen oder todo_anlegen)."}
        task = _pg.aufgabe_des_aktiven_profils(db, todo_id)
        if not task:
            return {"fehler": "Todo nicht gefunden."}
        if task.get("status") == "erledigt":
            return {
                "status": "bereits_erledigt",
                "task_id": todo_id,
                "erledigt_am": task.get("erledigt_am"),
            }
        try:
            db.complete_task(todo_id, status="erledigt", notiz=notiz)
        except ValueError as exc:
            return {"fehler": str(exc)}
        return {
            "status": "erledigt",
            "task_id": todo_id,
            "titel": task.get("titel", ""),
            "notiz": notiz or None,
        }

    @mcp.tool()
    def todo_reaktivieren(todo_id: str) -> dict:
        """Setzt einen erledigten/hinfälligen Todo wieder auf offen."""
        task = _pg.aufgabe_des_aktiven_profils(db, todo_id)
        if not task:
            return {"fehler": "Todo nicht gefunden."}
        if task.get("status") == "offen":
            return {"status": "bereits_offen", "task_id": todo_id}
        db.reopen_task(todo_id)
        return {
            "status": "offen",
            "task_id": todo_id,
            "vorher": task.get("status"),
        }

    @mcp.tool()
    def todo_bearbeiten(
        todo_id: str,
        titel: str = "",
        beschreibung: str = "",
        faellig_am: str = "",
        typ: str = "",
        bewerbung_id: str = "",
    ) -> dict:
        """v1.7.12 (#814, D35): ändert einen bestehenden Todo.

        Vorher gab es KEINEN Weg, ein Fälligkeitsdatum zu aendern —
        follow_up_verschieben existierte, das Todo-Pendant nicht. Nur
        übergebene Felder werden geschrieben.

        v1.7.24 (#960): auch der Bewerbungsbezug ist nachträglich
        setzbar. Seit #815 sind freie Aufgaben ohne Bezug erlaubt — das
        ist richtig, macht den vergessenen Bezug aber zum häufigsten
        Fehlerfall bei der Anlage. Eine Aufgabe ohne Bezug taucht in
        bewerbung_details nicht auf, ist also genau dort unsichtbar, wo
        man sie sucht.

        Args:
            todo_id: ID des Todos.
            titel/beschreibung/faellig_am/typ: neue Werte (leer = keine
                Änderung). faellig_am='-' löscht die Fälligkeit.
            bewerbung_id: ordnet die Aufgabe einer Bewerbung zu.
                '-' löst den Bezug (gleiche Konvention wie faellig_am).
        """
        task = _pg.aufgabe_des_aktiven_profils(db, todo_id)
        if not task:
            return {"fehler": "Todo nicht gefunden."}
        daten = {}
        if titel.strip():
            daten["titel"] = titel.strip()
        if beschreibung:
            daten["beschreibung"] = beschreibung
        if faellig_am:
            daten["faellig_am"] = None if faellig_am == "-" else faellig_am
        if typ:
            daten["typ"] = typ
        if bewerbung_id:
            if bewerbung_id == "-":
                daten["application_id"] = None
            else:
                # Pruefen statt still annehmen: eine erfundene ID wuerde
                # die Aufgabe unsichtbar machen, ohne dass es auffaellt.
                ziel = _pg.bewerbung_des_aktiven_profils(db, bewerbung_id)
                if not ziel:
                    return {"fehler": (
                        f"Bewerbung '{bewerbung_id}' gibt es nicht. "
                        "IDs zeigt bewerbungen_anzeigen().")}
                daten["application_id"] = bewerbung_id
        if not daten:
            return {"fehler": "Keine Änderungen angegeben."}
        db.update_task(todo_id, daten)
        neu = _pg.aufgabe_des_aktiven_profils(db, todo_id)
        antwort = {"status": "aktualisiert", "task_id": todo_id,
                   "titel": neu.get("titel"),
                   "faellig_am": neu.get("faellig_am"),
                   "typ": neu.get("typ")}
        if bewerbung_id:
            if bewerbung_id == "-":
                antwort["bewerbungsbezug"] = "gelöst (freie Aufgabe)"
            else:
                _z = _pg.bewerbung_des_aktiven_profils(db, bewerbung_id) or {}
                antwort["bewerbungsbezug"] = (
                    f"{_z.get('title', '?')} bei {_z.get('company', '?')}")
                antwort["naechster_schritt"] = (
                    "Die Aufgabe erscheint jetzt in "
                    f"bewerbung_details('{bewerbung_id}').")
        return antwort

    @mcp.tool()
    def todo_hinfaellig(todo_id: str, grund: str = "") -> dict:
        """v1.7.12 (#814, D35): markiert einen Todo als hinfaellig.

        Der Status existierte längst (todo_reaktivieren nennt ihn) —
        es gab nur kein Tool, das ihn setzt. Hinfaellig heisst: die
        Aufgabe ist gegenstandslos geworden (Absage erhalten, Nachfass
        hat sich erledigt), nicht erledigt.
        """
        task = _pg.aufgabe_des_aktiven_profils(db, todo_id)
        if not task:
            return {"fehler": "Todo nicht gefunden."}
        db.complete_task(todo_id, status="hinfaellig", notiz=grund)
        return {"status": "hinfaellig", "task_id": todo_id,
                "titel": task.get("titel"), "grund": grund or None}

    @mcp.tool()
    def todo_details(todo_id: str) -> dict:
        """v1.7.12 (#814, D35): Todo samt aufgelöstem Kontext in EINEM
        Aufruf — Bewerbung, Termine, Kontakte, Dokumente.

        Wer eine Aufgabe öffnet, will handeln: Mailadresse, Termin und
        Sachstand gehören in dieselbe Ansicht, ohne vorher in die
        Bewerbung wechseln zu müssen.
        """
        task = _pg.aufgabe_des_aktiven_profils(db, todo_id)
        if not task:
            return {"fehler": "Todo nicht gefunden."}
        result = {"status": "ok", "todo": task}
        aid = task.get("application_id")
        if aid:
            app = _pg.bewerbung_des_aktiven_profils(db, aid)
            if app:
                result["bewerbung"] = {
                    "id": aid, "firma": app.get("company"),
                    "stelle": app.get("title"),
                    "status": app.get("status"),
                    "ansprechpartner": app.get("ansprechpartner"),
                    "kontakt_email": app.get("kontakt_email"),
                }
                try:
                    result["termine"] = [
                        {"id": m.get("id"), "datum": m.get("meeting_date"),
                         "titel": m.get("title"),
                         "plattform": m.get("platform"),
                         "status": m.get("status")}
                        for m in (db.get_meetings_for_application(aid) or [])
                    ]
                except Exception:
                    pass
                try:
                    result["kontakte"] = [
                        {"id": k.get("id"), "name": k.get("full_name"),
                         "firma": k.get("company"),
                         "rolle": k.get("link_role") or k.get("position"),
                         "email": k.get("email"), "telefon": k.get("phone")}
                        for k in (db.get_contacts_for_target(
                            "application", aid) or [])
                    ]
                except Exception:
                    pass
                try:
                    docs = db.get_documents_for_application(aid)
                    result["dokumente"] = [
                        {"id": d.get("id"), "dateiname": d.get("filename"),
                         "typ": d.get("doc_type")} for d in (docs or [])
                    ]
                except Exception:
                    pass
        else:
            result["bewerbungsbezug"] = "keiner (freie Aufgabe)"
        return result

    @mcp.tool()
    def aufgaben_uebersicht(
        status: str = "offen",
        bis_datum: str = "",
    ) -> dict:
        """v1.7.12 (#815, D35): ALLE drei Aufgaben-Töpfe in einer Sicht.

        Todos, Nachfassungen (follow_ups) und anstehende Termine sind
        für den Nutzer dasselbe — "was muss ich tun" — für das System
        aber drei Tabellen mit drei Tool-Familien. Diese Sicht vereint
        sie mit `herkunft`-Feld und gruppiert nach Fälligkeit
        (überfällig / heute / diese_woche / später / ohne_faelligkeit).

        Belegt, warum das zaehlt: die beiden am längsten festhängenden
        Bewerbungen des Bestands waren exakt die mit den ältesten
        überfälligen, UNSICHTBAREN Nachfassungen.

        Args:
            status: 'offen' (Default) | 'erledigt' | 'alle'.
            bis_datum: Optional YYYY-MM-DD — nur Einträge bis dahin.
        """
        from ..services.aufgaben_sicht import uebersicht

        from ..services.dashboard_link import dashboard_link

        erg = uebersicht(db, status=status, bis_datum=bis_datum)
        # H31 (#1087 G13): jeder Eintrag fuehrt ins Dashboard — zur
        # Bewerbung, wenn es eine gibt, sonst in den Aufgaben-Tab.
        for zeilen in erg["gruppen"].values():
            for z in zeilen if isinstance(zeilen, list) else []:
                z["dashboard_link"] = (
                    dashboard_link("bewerbungen", z["bewerbung_id"])
                    if z.get("bewerbung_id") else dashboard_link("aufgaben"))
        return {
            "status": "ok",
            "dashboard_link": dashboard_link("aufgaben"),
            "anzahl": erg["anzahl"],
            "ueberfaellig_anzahl": erg["ueberfaellig_anzahl"],
            "gruppen": erg["gruppen"],
            "hinweis": (
                "Bedienen: todo_erledigen/todo_hinfaellig/todo_bearbeiten "
                "für Todos, follow_up_erledigen/-verschieben/-bearbeiten "
                "für Nachfassungen, meeting_bearbeiten für Termine."
            ),
        }

    @mcp.tool()
    def todos_anzeigen(
        bewerbung_id: str = "",
        nur_offen: bool = False,
    ) -> dict:
        """Listet Todos (#666, D19).

        Args:
            bewerbung_id: Optional. Wenn leer: alle Todos des aktiven Profils.
            nur_offen: True = nur status='offen'. Default False (alle).
        """
        tasks = db.list_tasks(
            application_id=bewerbung_id or None,
            nur_offen=nur_offen,
        )
        if not tasks:
            # v1.7.21 (#927): "anzahl: 0" beantwortet nicht die Frage,
            # die der Nutzer wirklich hat — was kann ich hier tun?
            #
            # v1.7.23 (#945): ABER der Onboarding-Text darf nur im
            # Erstzustand kommen. Bei sechs erledigten Aufgaben ist
            # "Noch keine Aufgaben erfasst" schlicht falsch und entwertet
            # die geleistete Arbeit.
            erledigte = 0
            if nur_offen:
                try:
                    alle = db.list_tasks(
                        application_id=bewerbung_id or None, nur_offen=False)
                    erledigte = len(alle or [])
                except Exception:
                    erledigte = 0
            if erledigte:
                return leer(
                    {"status": "ok", "anzahl": 0, "todos": [],
                     "erledigt_gesamt": erledigte},
                    f"Keine offenen Aufgaben — {erledigte} bereits erledigt.",
                    "Neue Aufgaben legst du mit todo_anlegen('Was ist zu "
                    "tun?') an; mit nur_offen=False siehst du die "
                    "erledigten.")
            return leer(
                {"status": "ok", "anzahl": 0, "todos": []},
                "Noch keine Aufgaben erfasst.",
                "Aufgaben sorgen dafür, dass nichts untergeht — etwa "
                "Unterlagen nachreichen oder nach zwei Wochen nachfassen. "
                "Anlegen mit todo_anlegen('Was ist zu tun?'); mit "
                "faellig_am='JJJJ-MM-TT' erscheint die Aufgabe "
                "rechtzeitig im Dashboard.")
        return {
            "status": "ok",
            "anzahl": len(tasks),
            "todos": [
                {
                    "id": t["id"],
                    "bewerbung_id": t["application_id"],
                    "titel": t.get("titel", ""),
                    "typ": t.get("typ", "custom"),
                    "status": t.get("status", "offen"),
                    "faellig_am": t.get("faellig_am"),
                    "beschreibung": t.get("beschreibung") or "",
                    "erledigt_am": t.get("erledigt_am"),
                    "notiz": t.get("notiz") or "",
                }
                for t in tasks
            ],
        }
