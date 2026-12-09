"""Kontaktdatenbank — MCP-Tools (v1.7.0 #563).

Personen als zentrale Entitaet mit Historie ueber Bewerbungen, Stellen,
Meetings und Mails. Rollen als JSON-Array Tags.
"""

from ..services.nutzerfuehrung import leer
from ..services import profilgrenze as _pg  # #1338


def register(mcp, db, logger):
    """Registriert Kontakt-Tools."""

    @mcp.tool()
    def kontakt_anlegen(
        name: str,
        email: str = "",
        firma: str = "",
        position: str = "",
        telefon: str = "",
        linkedin_url: str = "",
        rollen: list[str] = None,
        notizen: str = "",
    ) -> dict:
        """Legt einen neuen Kontakt in der Kontaktdatenbank an (#563).

        Rollen sind frei wählbare Tags — Beispiele:
        - 'recruiter' — externe(r) Personalvermittler(in)
        - 'headhunter' — proaktiv anschreibende(r) Recruiter(in)
        - 'hiring_manager' — entscheidende Person bei der Stelle
        - 'interviewer' — führt Gespräch
        - 'hr' — Personalabteilung
        - 'kollege' — bekannte Person aus eigenem Netzwerk
        - 'mentor' — Mentor / Coach
        - 'sonstiges'

        Args:
            name: Vollständiger Name (Pflicht).
            email: E-Mail-Adresse.
            firma: Firma der Person.
            position: Titel/Rolle bei der Firma.
            telefon: Telefonnummer.
            linkedin_url: LinkedIn-Profil-URL.
            rollen: Liste von Rollen (siehe oben). Default: [].
            notizen: Freitext.
        """
        if not name or not name.strip():
            return {"fehler": "name ist Pflicht."}
        # #1148: denselben Kontakt nicht zweimal anlegen. Zwei Menschen gleichen
        # Namens bei verschiedenen Firmen (oder mit verschiedener E-Mail) sind
        # zwei Kontakte.
        from ..services import doppelanlage as _da
        _schon = _da.kontakt(db, name.strip(), email, firma)
        if _schon:
            antwort = _da.antwort(
                "kontakt", _schon, f"Den Kontakt '{name.strip()}'",
                "Ergänzen: kontakt_bearbeiten(kontakt_id=...). Ist es eine ANDERE "
                "Person, gib Firma oder E-Mail an.")
            antwort["kontakt_id"] = f"CON-{_schon[:8]}"
            return antwort
        try:
            cid = db.add_contact({
                "full_name": name.strip(),
                "email": email or None,
                "phone": telefon or None,
                "linkedin_url": linkedin_url or None,
                "company": firma or None,
                "position": position or None,
                "tags": rollen or [],
                "notes": notizen or None,
            })
        except ValueError as e:
            return {"fehler": str(e)}
        return {
            "status": "angelegt",
            "kontakt_id": f"CON-{cid[:8]}",
            "id": cid,
            "name": name.strip(),
        }

    @mcp.tool()
    def kontakt_anzeigen(kontakt_id: str) -> dict:
        """Zeigt Details eines Kontakts inkl. Verknüpfungen."""
        # Typed-ID strippen wenn vorhanden
        from ..services.typed_ids import strip_prefix
        raw = strip_prefix(kontakt_id)
        # Wenn kurzes Praefix (8 Zeichen), suchen wir nach LIKE
        contact = None
        if len(raw) <= 8:
            conn = db.connect()
            row = conn.execute(
                "SELECT * FROM contacts WHERE id LIKE ? AND (profile_id=? OR profile_id IS NULL) LIMIT 1",
                (f"{raw}%", db.get_active_profile_id())
            ).fetchone()
            if row:
                contact = db._serialize_contact_row(row)
        else:
            contact = db.get_contact(raw)
        if not contact:
            return {"fehler": "Kontakt nicht gefunden."}
        links = db.get_contact_links(contact["id"])
        antwort = {
            "kontakt": contact,
            "verknuepfungen": links,
            "anzahl_verknuepfungen": len(links),
        }
        # #1080: die Firmen des Kontakts - aktuelle und fruehere, mit Rolle und Zeitraum - und der Weg zu jeder.
        try:
            from ..services import firmen_bezuege as _fb_oeffnen
            from ..services import firmen_stamm as _fs
            firmen = _fs.firmen_des_kontakts(db, contact["id"])
            antwort["firmen"] = [
                {k: z[k] for k in ("id", "firma_id", "firma", "rolle", "zeitraum", "aktuell")} for z in firmen]
            antwort["firma_oeffnen"] = _fb_oeffnen.oeffnen_aufrufe(
                *[z["firma"] for z in firmen], contact.get("company"))
        except Exception as exc:  # noqa: BLE001 — eine Zugabe
            logger.debug("Firmen des Kontakts nicht lesbar: %s", exc)
        return antwort

    @mcp.tool()
    def kontakte_auflisten(
        suche: str = "",
        rolle: str = "",
        firma: str = "",
        nur_platzhalter: bool = False,
    ) -> dict:
        """Listet Kontakte, optional gefiltert.

        Args:
            suche: Volltext (Name, E-Mail, Firma).
            rolle: Filter nach Rolle (z.B. 'recruiter').
            firma: Filter nach Firma (Substring).
            nur_platzhalter: True zeigt nur Kontakte, deren Name niemanden
                benennt (z. B. "---" oder "Name" aus einem Import). Sie
                lassen sich mit kontakt_bearbeiten umbenennen oder mit
                kontakt_loeschen entfernen.
        """
        from ..services.pii_bestand import ist_platzhalter_name

        contacts = db.list_contacts(search=suche, role=rolle, company=firma)
        # #1303: ein Kontakt namens "---" machte jede Tabelle in einem
        # Issue-Entwurf zum Personenfund. Solche Eintraege sichtbar machen.
        platzhalter = [c for c in contacts if ist_platzhalter_name(c.get("full_name"))]
        if nur_platzhalter:
            return {
                "anzahl": len(platzhalter),
                "kontakte": platzhalter,
                "hinweis": ("Diese Kontakte tragen keinen echten Namen. "
                            "Umbenennen mit kontakt_bearbeiten oder entfernen "
                            "mit kontakt_loeschen.") if platzhalter else
                           "Keine Kontakte mit Platzhalter-Namen.",
            }
        if not contacts and not (suche or rolle or firma):
            # v1.7.21 (#927): nur beim WIRKLICH leeren Adressbuch —
            # eine ergebnislose Suche ist etwas anderes als "noch nichts
            # erfasst" und braucht keinen Einsteiger-Hinweis.
            return leer(
                {"anzahl": 0, "kontakte": []},
                "Noch keine Kontakte gespeichert.",
                "Aus deinen bestehenden Bewerbungen lassen sich "
                "Ansprechpartner automatisch uebernehmen: "
                "kontakte_aus_bewerbungen_extrahieren(). Einzeln geht es "
                "mit kontakt_anlegen(name=...). Wer sich meldet, "
                "steht dann beim nächsten Kontakt sofort parat.")
        antwort = {
            "anzahl": len(contacts),
            "kontakte": contacts,
        }
        if platzhalter:
            antwort["hinweis_platzhalter"] = (
                f"{len(platzhalter)} Kontakt(e) ohne echten Namen. "
                "kontakte_auflisten(nur_platzhalter=True) zeigt sie.")
        return antwort

    @mcp.tool()
    def kontakt_bearbeiten(
        kontakt_id: str,
        name: str = None,
        email: str = None,
        firma: str = None,
        position: str = None,
        telefon: str = None,
        linkedin_url: str = None,
        rollen: list[str] = None,
        notizen: str = None,
    ) -> dict:
        """Aktualisiert ausgewählte Felder eines Kontakts (#563)."""
        from ..services.typed_ids import strip_prefix
        raw = strip_prefix(kontakt_id)
        # Resolve short ID
        if len(raw) <= 8:
            conn = db.connect()
            row = conn.execute(
                "SELECT id FROM contacts WHERE id LIKE ? AND (profile_id=? OR profile_id IS NULL) LIMIT 1",
                (f"{raw}%", db.get_active_profile_id())
            ).fetchone()
            if not row:
                return {"fehler": "Kontakt nicht gefunden."}
            raw = row["id"]
        data = {}
        if name is not None:
            data["full_name"] = name
        if email is not None:
            data["email"] = email or None
        if firma is not None:
            data["company"] = firma or None
        if position is not None:
            data["position"] = position or None
        if telefon is not None:
            data["phone"] = telefon or None
        if linkedin_url is not None:
            data["linkedin_url"] = linkedin_url or None
        if rollen is not None:
            data["tags"] = rollen
        if notizen is not None:
            data["notes"] = notizen or None
        if not data:
            return {"fehler": "Keine Änderungen angegeben."}
        ok = db.update_contact(raw, data)
        return {"status": "aktualisiert" if ok else "nicht_gefunden", "kontakt_id": kontakt_id}

    @mcp.tool()
    def kontakt_loeschen(kontakt_id: str, bestaetigung: bool = False) -> dict:
        """Löscht einen Kontakt. Ohne bestaetigung=True kommt nur die Vorschau.

        Die Vorschau nennt, WEN es trifft und was an ihm hängt (Verknüpfungen
        zu Bewerbungen, Terminen und Stellen); bis v1.7.147 stand dort nur
        eine Fehlermeldung ohne Inhalt (#1148).
        """
        from ..services.typed_ids import strip_prefix
        raw = strip_prefix(kontakt_id)
        if len(raw) <= 8:
            conn = db.connect()
            row = conn.execute(
                "SELECT id FROM contacts WHERE id LIKE ? AND (profile_id=? OR profile_id IS NULL) LIMIT 1",
                (f"{raw}%", db.get_active_profile_id())
            ).fetchone()
            if not row:
                return {"fehler": "Kontakt nicht gefunden."}
            raw = row["id"]
        kontakt = db.get_contact(raw)
        if not kontakt:
            return {"fehler": "Kontakt nicht gefunden."}
        if not bestaetigung:
            from ..services import abhaengige_zeilen as _az
            zaehler = _az.mit_bezuegen_loeschen(db, "contacts", raw, dry_run=True)
            return {
                "status": "bestaetigung_erforderlich",
                "kontakt_id": raw,
                "kontakt": {
                    "name": kontakt.get("full_name"),
                    "firma": kontakt.get("company"),
                    "position": kontakt.get("position"),
                    "email": kontakt.get("email"),
                },
                "folgen": _az.klartext(zaehler),
                "geloescht": zaehler["geloescht"],
                "geloest": zaehler["geloest"],
                "hinweis": ("Das lässt sich nicht rückgängig machen. Setze "
                            "bestaetigung=True, um den Kontakt wirklich zu löschen."),
            }
        ok = db.delete_contact(raw)
        return {"status": "geloescht" if ok else "nicht_gefunden"}

    @mcp.tool()
    def kontakt_verknuepfen(
        kontakt_id: str,
        ziel_typ: str,
        ziel_id: str,
        rolle: str = "",
        notizen: str = "",
        von: str = "",
        bis: str = "",
    ) -> dict:
        """Verknüpft einen Kontakt mit Bewerbung/Meeting/Stelle/Firma.

        Bei 'firma' wird der Kontakt der FIRMA zugeordnet (Firmen-Eintrag, #1080), mit Rolle und Zeitraum: dieselbe Person kann
        mehreren Firmen angehören, aktuell oder früher. Die Firma muss im Firmen-Eintrag stehen (firmen_stamm_bearbeiten,
        aktion='anlegen'); `ziel_id` ist ihre Kennung (fi_...) oder ihr Name.

        Args:
            kontakt_id: ID des Kontakts (mit oder ohne CON-Prefix).
            ziel_typ: 'bewerbung' | 'meeting' | 'stelle' | 'firma'.
            ziel_id: ID des Ziels (bei 'firma': Kennung fi_... oder Name).
            rolle: Optional die Rolle in diesem Kontext (kann sich von den
                allgemeinen Tags unterscheiden — z.B. die gleiche Person
                ist 'recruiter' bei Firma A und 'kollege' bei Firma B).
            notizen: Freitext.
            von: Nur 'firma': Beginn (2021, 2021-03 oder 03.2021). Leer = unbekannt.
            bis: Nur 'firma': Ende. Mit Ende gilt der Kontakt dort als früher.
        """
        if (ziel_typ or "").strip().lower() == "firma":
            from ..services import firmen_stamm as _fs
            # Zuerst der Kontakt (nur einer des aktiven Profils, #1106), dann die Firma: die Fehlermeldung bleibt die alte.
            if _fs.kontakt_aufloesen(db, kontakt_id) is None:
                return {"fehler": "Kontakt nicht gefunden."}
            ziel = (ziel_id or "").strip()
            firma = _fs.firma_laden(db, ziel) if ziel.startswith("fi_") else None
            if firma is None:
                erg = _fs.aufloesen(db, ziel)
                if erg["mehrdeutig"]:
                    return {"fehler": "Der Name passt zu mehreren Firmen: " + ", ".join(erg["mehrdeutig"]) + ". Nimm die Kennung (fi_...) aus firmen_stamm_anzeigen."}
                firma = erg["firma"]
            if firma is None:
                return {"fehler": f"Zu „{ziel}“ gibt es noch keinen Firmen-Eintrag.",
                        "naechster_schritt": "Zuerst anlegen: firmen_stamm_bearbeiten(aktion='anlegen', name=...), dann erneut verknüpfen."}
            erg = _fs.kontakt_zuordnen(db, firma["id"], kontakt_id, rolle=rolle, von=von, bis=bis, notizen=notizen)
            if erg["status"] in ("zugeordnet", "schon_da"):
                return {"status": "verknuepft", **{k: v for k, v in erg.items() if k != "status"}}
            return {"fehler": erg["text"]}
        # Mapping deutsche Begriffe → interne target_kinds
        kind_map = {
            "bewerbung": "application",
            "meeting": "meeting",
            "termin": "meeting",
            "stelle": "job",
            "job": "job",
            "firma": "company",
        }
        target_kind = kind_map.get(ziel_typ.lower())
        if target_kind is None:
            return {"fehler": f"ziel_typ muss bewerbung/meeting/stelle/firma sein, nicht {ziel_typ!r}"}
        # IDs ggf. entprefixen
        from ..services.typed_ids import strip_prefix
        kraw = strip_prefix(kontakt_id)
        traw = strip_prefix(ziel_id)
        # Kurz-IDs aufloesen
        if len(kraw) <= 8:
            conn = db.connect()
            # #1106-Klasse: eine Kurz-ID trifft nur Kontakte des aktiven
            # Profils — sonst liesse sich ein fremder Kontakt verknuepfen.
            row = conn.execute(
                "SELECT id FROM contacts WHERE id LIKE ? "
                "AND (profile_id=? OR profile_id IS NULL) LIMIT 1",
                (f"{kraw}%", db.get_active_profile_id())
            ).fetchone()
            if not row:
                return {"fehler": "Kontakt nicht gefunden."}
            kraw = row["id"]
        try:
            lid = db.link_contact(kraw, target_kind, traw, role=rolle, notes=notizen)
        except ValueError as e:
            return {"fehler": str(e)}
        return {"status": "verknuepft", "link_id": lid}

    @mcp.tool()
    def kontakt_entknuepfen(link_id: str) -> dict:
        """Entfernt eine Verknüpfung zwischen Kontakt und Ziel."""
        ok = db.unlink_contact(link_id)
        return {"status": "entfernt" if ok else "nicht_gefunden"}

    @mcp.tool()
    def kontakte_zu_bewerbung(bewerbung_id: str) -> dict:
        """Liste alle Kontakte zu einer Bewerbung (mit Rollen)."""
        from ..services.typed_ids import strip_prefix
        traw = strip_prefix(bewerbung_id)
        contacts = db.get_contacts_for_target("application", traw)
        return {
            "bewerbung_id": bewerbung_id,
            "anzahl": len(contacts),
            "kontakte": contacts,
        }

    # === v1.7.88 (#884, D24): Referenzen ===

    def _kurz(wert):
        from ..services.typed_ids import strip_prefix
        return strip_prefix(wert) if wert else ""

    @mcp.tool()
    def referenz_markieren(
        kontakt_id: str,
        art: str,
        zeitraum: str = "",
        bemerkung: str = "",
        bewerbung_id: str = "",
        projekt_id: str = "",
    ) -> dict:
        """Markiert einen bestehenden Kontakt als Referenz (#884).

        Es entsteht KEIN neuer Kontakt — die Referenz hängt am
        vorhandenen, und der Kontakt bekommt das Etikett `referenz`.
        Ein Kontakt kann mehrfach Referenz sein (z.B. als Vorgesetzter
        in einer Station und als Kunde in einer anderen).

        Args:
            kontakt_id: ID des Kontakts (mit oder ohne CON-Prefix, auch kurz).
            art: vorgesetzter | kunde | kollege | auftraggeber_freelance |
                geschaeftspartner | akademisch | sonstiges.
            zeitraum: Freitext, z.B. "2020-2024".
            bemerkung: Freitext — wozu die Person Auskunft geben kann.
            bewerbung_id: optional — nur wenn die Referenz an EINE
                Bewerbung gebunden ist. Die meisten sind global.
            projekt_id: optional — Bezug zu einem Projekt im Profil.
        """
        from ..services import referenzen as _ref
        try:
            erg = db.add_contact_reference(
                _kurz(kontakt_id), art, zeitraum, bemerkung,
                _kurz(bewerbung_id), projekt_id)
        except ValueError as exc:
            return {"fehler": str(exc), "erlaubte_arten": _ref.arten_liste()}
        return {
            "status": "markiert",
            "referenz_id": erg["id"],
            "art": _ref.bezeichnung(erg["reference_type"]),
            "etikett_referenz_ergaenzt": erg["etikett_ergaenzt"],
            "naechster_schritt": ("Liste erzeugen mit "
                                  "referenzliste_exportieren(format='docx')."),
        }

    @mcp.tool()
    def referenz_bearbeiten(
        referenz_id: str,
        art: str | None = None,
        zeitraum: str | None = None,
        bemerkung: str | None = None,
        bewerbung_id: str | None = None,
        projekt_id: str | None = None,
    ) -> dict:
        """Ändert eine Referenz. Nicht angegebene Felder bleiben stehen;
        ein LEERER String löscht eine Angabe (z.B. bewerbung_id="" löst
        den Bewerbungsbezug)."""
        from ..services import referenzen as _ref
        felder = {
            "reference_type": art,
            "period_text": zeitraum,
            "note": bemerkung,
            "application_id": (_kurz(bewerbung_id) if bewerbung_id
                               else bewerbung_id),
            "project_id": projekt_id,
        }
        try:
            erg = db.update_contact_reference(referenz_id, felder)
        except ValueError as exc:
            return {"fehler": str(exc), "erlaubte_arten": _ref.arten_liste()}
        if not erg["geaendert"]:
            return {"status": "unveraendert", "referenz_id": erg["id"],
                    "hinweis": "Kein Feld angegeben — nichts geaendert."}
        return {"status": "aktualisiert", "referenz_id": erg["id"]}

    @mcp.tool()
    def referenz_entfernen(referenz_id: str) -> dict:
        """Nimmt eine Referenz-Markierung zurück. Der Kontakt bleibt,
        ebenso sein Etikett `referenz` (es kann von Hand gesetzt sein)."""
        if db.delete_contact_reference(referenz_id):
            return {"status": "entfernt", "referenz_id": referenz_id}
        return {"status": "nicht_gefunden", "referenz_id": referenz_id,
                "hinweis": "Prüfe die ID mit referenzen_anzeigen()."}

    @mcp.tool()
    def referenzen_anzeigen(art: str = "", bewerbung_id: str = "",
                            projekt_id: str = "") -> dict:
        """Alle als Referenz markierten Kontakte, optional gefiltert."""
        from ..services import referenzen as _ref
        try:
            schluessel = _ref.art_normalisieren(art) if art else ""
        except ValueError as exc:
            return {"fehler": str(exc), "erlaubte_arten": _ref.arten_liste()}
        refs = db.list_contact_references(
            schluessel, _kurz(bewerbung_id), projekt_id)
        eintraege = [{
            "referenz_id": r["id"],
            "kontakt_id": r["contact_id"],
            "name": r.get("full_name"),
            "firma": r.get("company"),
            "position": r.get("position"),
            "art": _ref.bezeichnung(r["reference_type"]),
            "art_schluessel": r["reference_type"],
            "zeitraum": r.get("period_text"),
            "bemerkung": r.get("note"),
            "bewerbung": r.get("bewerbung_titel"),
            "projekt": r.get("projekt_name"),
        } for r in refs]
        antwort = {"anzahl": len(eintraege), "referenzen": eintraege,
                   "erlaubte_arten": _ref.arten_liste()}
        if not eintraege:
            antwort["hinweis"] = (
                "Keine Referenz gefunden. Einen Kontakt markieren mit "
                "referenz_markieren(kontakt_id, art).")
        return antwort

    @mcp.tool()
    def referenzliste_exportieren(
        format: str = "docx",
        art: str = "",
        bewerbung_id: str = "",
        projekt_id: str = "",
        mit_kontaktdaten: bool = False,
    ) -> dict:
        """Erzeugt die Referenzliste als DOCX (Vorgabe) oder PDF.

        Die Datei landet im Ausgabe-Ordner. Mail und Telefon stehen nur
        darin, wenn `mit_kontaktdaten=True` — die Liste geht an Dritte,
        und das ist eine Entscheidung je Liste. Ohne steht dort
        "Kontaktdaten auf Anfrage".
        """
        from ..services import referenzen as _ref
        try:
            return _ref.exportieren(db, format, art, _kurz(bewerbung_id),
                                    projekt_id, mit_kontaktdaten)
        except ValueError as exc:
            return {"fehler": str(exc), "erlaubte_arten": _ref.arten_liste()}

    # === v1.7.0-beta.39 (#608): Kontakt-Kategorien ===

    @mcp.tool()
    def kontakt_kategorien_auflisten() -> dict:
        """Listet alle Kontakt-Kategorien des aktiven Profils mit Farben.

        Liefert auch die Anzahl Kontakte pro Kategorie.
        Default-Kategorien (is_system=1) werden bei Bedarf automatisch
        angelegt: Recruiter, HR, Ansprechpartner, Endkunde, Vermittler,
        Referenz, Sonstiges.
        """
        items = db.list_contact_categories()
        return {"anzahl": len(items), "kategorien": items}

    @mcp.tool()
    def kontakt_kategorie_anlegen(name: str, farbe: str = "") -> dict:
        """Legt eine neue Kontakt-Kategorie an (#608).

        Args:
            name: Anzeigename (z.B. 'Headhunter', 'Alumni')
            farbe: Optional Hex-Code. Leer = Auto-Farbe aus Palette
                   (16 Farben, nächste freie wird gewählt).
        """
        try:
            cid = db.add_contact_category(name, color=farbe or "")
        except ValueError as e:
            return {"fehler": str(e)}
        return {"status": "angelegt", "id": cid, "name": name}

    @mcp.tool()
    def kontakt_kategorie_bearbeiten(
        kategorie_id: int, name: str = "", farbe: str = "",
    ) -> dict:
        """Ändert Name oder Farbe einer Kategorie. Nur übergebene Felder."""
        if not name and not farbe:
            return {"fehler": "Mindestens name oder farbe muss angegeben sein"}
        ok = db.update_contact_category(
            kategorie_id,
            name=name or None,
            color=farbe or None,
        )
        if not ok:
            return {"fehler": "Kategorie nicht gefunden oder keine Änderung"}
        return {"status": "aktualisiert", "id": kategorie_id}

    @mcp.tool()
    def kontakt_kategorie_loeschen(kategorie_id: int) -> dict:
        """Löscht eine Kategorie (#608).

        is_system=1-Kategorien sind geschützt und können nicht
        gelöscht werden. Wenn noch zugewiesen: Fehler mit Anzahl
        betroffener Kontakte.
        """
        return db.delete_contact_category(kategorie_id)

    # === v1.7.0-beta.39 (#606): Auto-Import via lokale LLM ===

    def _vorschlag(kandidat: dict, app_id: str) -> str:
        """#1110: ein Kontaktvorschlag ueber das Nadeloehr aus #1011 —
        Wiedererkennung (auch innerhalb eines Laufs), keine frueher
        verworfenen Personen. Rueckgabe: angelegt / vorhanden / abgelehnt /
        uebersprungen / fehler."""
        from ..services import kontakt_pflicht
        erg = kontakt_pflicht.sicherstellen(
            db, name=kandidat.get("name", ""), email=kandidat.get("email", ""),
            telefon=kandidat.get("telefon", ""), firma=kandidat.get("firma", ""),
            tags=[kandidat.get("kategorie") or "sonstiges"], vorschlag=True,
            zusatz={"is_pending": 1, "position": kandidat.get("rolle", ""),
                    "extracted_from": f"application:{app_id}"})
        return erg.get("status", "fehler")

    @mcp.tool()
    def kontakte_aus_bestand_importieren(dry_run: bool = True) -> dict:
        """One-Shot-Migration: scannt alle Bewerbungen + Mails nach
        Kontakten und legt sie als pending an (User-Genehmigung in UI).

        Greift nur wenn lokale AI aktiv. Idempotent — Bewerbungen, die
        schon einen Contact mit `extracted_from='application:<id>'`
        haben, werden uebersprungen.

        Args:
            dry_run: True = nur Vorschau (default), False = echt anlegen.
        """
        from ..services.llm_service import get_llm_service, TaskKind
        svc = get_llm_service(db)
        s = svc.get_status(force_refresh=True)
        if not s.ollama_available or not s.available_models:
            return {
                "fehler": "Lokale AI nicht verfügbar.",
                "hinweis": "Ollama + installiertes Modell nötig.",
            }
        if s.user_state != "active":
            return {
                "fehler": f"Lokale AI im State '{s.user_state}'.",
                "hinweis": "Setze State auf 'active' in Lokale-KI-Settings.",
            }

        bekannte = [c["slug"] for c in db.list_contact_categories()]
        pid = db.get_active_profile_id()
        conn = db.connect()

        # Alle Bewerbungen ohne extracted_from-Eintrag in contacts
        rows = conn.execute(
            "SELECT a.id, a.title, a.company, a.notes, a.description_snapshot, "
            "a.ansprechpartner, a.kontakt_email "
            "FROM applications a "
            "WHERE (a.profile_id=? OR a.profile_id IS NULL) "
            "AND NOT EXISTS ("
            "  SELECT 1 FROM contacts c "
            "  WHERE c.extracted_from = 'application:' || a.id"
            ") "
            "ORDER BY a.created_at DESC",
            (pid,)
        ).fetchall()

        candidates: list[dict] = []
        extracted = 0
        errors = 0
        zaehler: dict = {}
        for app_row in rows[:100]:  # Cap bei 100 fuer einen Lauf
            text_parts = [
                app_row["company"] or "",
                app_row["ansprechpartner"] or "",
                app_row["kontakt_email"] or "",
                (app_row["description_snapshot"] or "")[:1500],
                (app_row["notes"] or "")[:1500],
            ]
            text = "\n".join([p for p in text_parts if p])
            if not text.strip():
                continue
            try:
                result = svc.run(TaskKind.EXTRACT_CONTACTS, {
                    "text": text,
                    "context_company": app_row["company"] or "",
                    "bekannte_kategorien": bekannte,
                })
            except Exception:
                errors += 1
                continue
            if not result.success or not result.payload:
                errors += 1
                continue
            for c in result.payload.get("contacts") or []:
                if c.get("confidence", 0) < 0.5:
                    continue
                candidate = {
                    "name": c.get("name", ""),
                    "email": c.get("email", ""),
                    "kategorie": c.get("kategorie", "sonstiges"),
                    "rolle": c.get("rolle", ""),
                    "firma": app_row["company"] or "",
                    "confidence": c.get("confidence"),
                    "from_application": app_row["id"],
                }
                candidates.append(candidate)
                if not dry_run:
                    erg = _vorschlag(candidate, app_row["id"])
                    zaehler[erg] = zaehler.get(erg, 0) + 1
                    extracted += erg == "angelegt"
                    errors += erg == "fehler"

        return {
            "status": "vorschau" if dry_run else "ausgefuehrt",
            "geprueft": len(rows),
            "kandidaten": len(candidates),
            "extrahiert": 0 if dry_run else extracted,
            # #1110: schon bekannt oder frueher verworfen — kein neuer Vorschlag.
            "schon_vorhanden": zaehler.get("vorhanden", 0),
            "frueher_abgelehnt": zaehler.get("abgelehnt", 0),
            "fehler": errors,
            "vorschau_sample": candidates[:10] if dry_run else None,
            "hinweis": (
                "Dry-Run — User in der UI mit pending-Genehmigung sichten."
                if dry_run else
                f"{extracted} Kontakte als 'pending' angelegt. "
                "Genehmigung in Kontakte-Tab."
            ),
        }

    # === v1.7.0-beta.54 (#605): Erweiterte Reverse-Extraktion ===

    @mcp.tool()
    def kontakte_aus_bewerbungen_extrahieren(
        nur_ohne_kontakte: bool = True,
        max_bewerbungen: int = 20,
        dry_run: bool = True,
    ) -> dict:
        """v1.7.0-beta.54 (#605): Reverse-Extraktion von Kontakten aus Bewerbungen.

        Erweitert `kontakte_aus_bestand_importieren` um drei wichtige
        Quellen:
        - `application_events.notes` (Timeline-Notizen mit Gesprächs-
          partnern)
        - Verknüpfte Dokumente (außer cv_path / cover_letter_path —
          das sind eigene Texte, keine Dritt-Kontaktdaten)
        - Konfigurierbares max_bewerbungen statt Hard-Cap 100

        Args:
            nur_ohne_kontakte: True (Default) = nur Bewerbungen die noch
                keinen verknüpften Kontakt haben (extracted_from leer).
                False = alle, auch schon mal extrahierte (überschreibt
                NICHT, legt nur neue an).
            max_bewerbungen: Sicherheits-Cap pro Lauf (Default 20).
            dry_run: True (Default) = nur Vorschau ohne Schreiben.

        Returns:
            status, geprüft, kandidaten, extrahiert (0 bei dry_run),
            fehler, vorschau_sample (10 erste Kandidaten bei dry_run).

        Idempotent. Sicher: bei `extracted_from='application:<id>'`-
        Markierung werden Bewerbungen uebersprungen (außer
        nur_ohne_kontakte=False).
        """
        from ..services.llm_service import get_llm_service, TaskKind
        svc = get_llm_service(db)
        s = svc.get_status(force_refresh=True)
        if not s.ollama_available or not s.available_models:
            return {
                "fehler": "Lokale AI nicht verfügbar.",
                "hinweis": "Ollama + installiertes Modell nötig.",
            }
        if s.user_state != "active":
            return {
                "fehler": f"Lokale AI im State '{s.user_state}'.",
                "hinweis": "Setze State auf 'active' in Lokale-KI-Settings.",
            }

        bekannte = [c["slug"] for c in db.list_contact_categories()]
        pid = db.get_active_profile_id()
        conn = db.connect()

        # Bewerbungs-Auswahl mit/ohne Filter
        if nur_ohne_kontakte:
            rows = conn.execute(
                "SELECT a.id, a.title, a.company, a.notes, "
                "a.description_snapshot, a.ansprechpartner, a.kontakt_email, "
                "a.cv_path, a.cover_letter_path "
                "FROM applications a "
                "WHERE (a.profile_id=? OR a.profile_id IS NULL) "
                "AND NOT EXISTS ("
                "  SELECT 1 FROM contacts c "
                "  WHERE c.extracted_from = 'application:' || a.id"
                ") "
                "ORDER BY a.created_at DESC LIMIT ?",
                (pid, max_bewerbungen)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT a.id, a.title, a.company, a.notes, "
                "a.description_snapshot, a.ansprechpartner, a.kontakt_email, "
                "a.cv_path, a.cover_letter_path "
                "FROM applications a "
                "WHERE (a.profile_id=? OR a.profile_id IS NULL) "
                "ORDER BY a.created_at DESC LIMIT ?",
                (pid, max_bewerbungen)
            ).fetchall()

        candidates: list[dict] = []
        extracted = 0
        errors = 0
        zaehler: dict = {}
        for app_row in rows:
            text_parts = [
                f"Firma: {app_row['company']}" if app_row["company"] else "",
                f"Stelle: {app_row['title']}" if app_row["title"] else "",
                f"Ansprechpartner-Hint: {app_row['ansprechpartner']}"
                    if app_row["ansprechpartner"] else "",
                f"Kontakt-Email: {app_row['kontakt_email']}"
                    if app_row["kontakt_email"] else "",
            ]
            # Stellenbeschreibung
            if app_row["description_snapshot"]:
                text_parts.append(
                    f"Stellenbeschreibung:\n{app_row['description_snapshot'][:1500]}"
                )
            # Notizen
            if app_row["notes"]:
                text_parts.append(f"Notizen:\n{app_row['notes'][:1500]}")
            # Events (Timeline-Notizen)
            try:
                event_rows = conn.execute(
                    "SELECT status, event_date, notes "
                    "FROM application_events "
                    "WHERE application_id=? AND notes IS NOT NULL "
                    "AND notes != '' ORDER BY event_date DESC LIMIT 10",
                    (app_row["id"],)
                ).fetchall()
                for ev in event_rows:
                    snippet = (ev["notes"] or "")[:500]
                    if snippet:
                        text_parts.append(
                            f"Event {ev['event_date'][:10]} ({ev['status']}): {snippet}"
                        )
            except Exception:
                pass
            # Verknuepfte Dokumente (außer cv/cover_letter)
            try:
                docs = db.get_documents_for_application(app_row["id"], pid) or []
                cv_path = (app_row["cv_path"] or "").lower()
                cover_path = (app_row["cover_letter_path"] or "").lower()
                for d in docs:
                    fname = (d.get("filename") or "").lower()
                    fpath = (d.get("filepath") or "").lower()
                    if (fname == cv_path or fpath == cv_path
                            or fname == cover_path or fpath == cover_path):
                        continue
                    # Skip CV-/Anschreiben-typische Dokument-Typen
                    if d.get("doc_type") in ("cv", "lebenslauf", "anschreiben",
                                               "cover_letter"):
                        continue
                    text_parts.append(
                        f"Dokument {d.get('filename', '')}: "
                        f"(Typ: {d.get('doc_type', 'unbekannt')})"
                    )
            except Exception:
                pass

            text = "\n".join([p for p in text_parts if p]).strip()
            if not text:
                continue
            try:
                result = svc.run(TaskKind.EXTRACT_CONTACTS, {
                    "text": text[:5000],  # cap fuer LLM-Kontext
                    "context_company": app_row["company"] or "",
                    "bekannte_kategorien": bekannte,
                })
            except Exception:
                errors += 1
                continue
            if not result.success or not result.payload:
                errors += 1
                continue
            for c in result.payload.get("contacts") or []:
                if c.get("confidence", 0) < 0.5:
                    continue
                candidate = {
                    "name": c.get("name", ""),
                    "email": c.get("email", ""),
                    "telefon": c.get("telefon", ""),
                    "rolle": c.get("rolle", ""),
                    "kategorie": c.get("kategorie", "sonstiges"),
                    "firma": c.get("firma") or app_row["company"] or "",
                    "from_application": app_row["id"][:8],
                    "from_company": app_row["company"] or "",
                    "from_title": app_row["title"] or "",
                    "confidence": round(c.get("confidence", 0), 2),
                }
                candidates.append(candidate)
                if not dry_run:
                    erg = _vorschlag(candidate, app_row["id"])
                    zaehler[erg] = zaehler.get(erg, 0) + 1
                    extracted += erg == "angelegt"
                    errors += erg == "fehler"

        return {
            "status": "vorschau" if dry_run else "ausgefuehrt",
            "geprueft": len(rows),
            "kandidaten": len(candidates),
            "extrahiert": 0 if dry_run else extracted,
            # #1110: schon bekannt oder frueher verworfen — kein neuer Vorschlag.
            "schon_vorhanden": zaehler.get("vorhanden", 0),
            "frueher_abgelehnt": zaehler.get("abgelehnt", 0),
            "fehler": errors,
            "vorschau_sample": candidates[:10] if dry_run else None,
            "hinweis": (
                f"Dry-Run mit max_bewerbungen={max_bewerbungen}. "
                "Mit dry_run=False werden die Kontakte als 'pending' angelegt "
                "und müssen via UI/MCP-Tool genehmigt werden."
                if dry_run else
                f"{extracted} Kontakte als 'pending' angelegt. "
                "Genehmigung in Kontakte-Tab."
            ),
        }

    # === v1.7.10 (#780, D28): Recruiter-Historie ===

    @mcp.tool()
    def kontakt_historie(suchbegriff: str) -> dict:
        """Historie zu einer Person: wer hat schon mal angefragt, wie lief es? (#780)

        Sucht über Personennamen, E-Mail und Telefonnummer — sowohl in der
        Kontaktdatenbank als auch in den FREITEXTFELDERN der Bewerbungen
        (`ansprechpartner`, `kontakt_email`). Damit funktioniert die Suche
        auch für den Altbestand, in dem Ansprechpartner nie als Kontakt
        angelegt wurden. Teilnamen genügen ("van Wijk" findet
        "Saskia van Wijk").

        Typischer Ausloeser: ein Anruf — "Hier ist <Name>". Erst dieses Tool
        aufrufen, dann antworten (analog zur firma_kontext-Pflicht #753).

        Args:
            suchbegriff: Name, Namensteil, E-Mail oder Telefonnummer.
        """
        begriff = (suchbegriff or "").strip()
        if len(begriff) < 3:
            return {"fehler": "Suchbegriff braucht mindestens 3 Zeichen."}
        like = f"%{begriff.lower()}%"
        conn = db.connect()
        pid = db.get_active_profile_id()

        # 1) Kontaktdatenbank
        kontakt_rows = conn.execute(
            "SELECT * FROM contacts WHERE (profile_id=? OR profile_id IS NULL) "
            "AND (LOWER(COALESCE(full_name,'')) LIKE ? "
            "  OR LOWER(COALESCE(email,'')) LIKE ? "
            "  OR REPLACE(COALESCE(phone,''),' ','') LIKE REPLACE(?,' ','')) "
            "ORDER BY full_name",
            (pid, like, like, like),
        ).fetchall()
        kontakte = []
        for r in kontakt_rows:
            kontakte.append({
                "id": r["id"][:8],
                "name": r["full_name"],
                "firma": r["company"] or "",
                "email": r["email"] or "",
                "telefon": r["phone"] or "",
                "position": r["position"] or "",
            })

        # 2) Freitextfelder der Bewerbungen (Altbestand!)
        app_rows = conn.execute(
            "SELECT id, company, title, status, applied_at, created_at, "
            "       ansprechpartner, kontakt_email, vermittler, endkunde "
            "FROM applications WHERE (profile_id=? OR profile_id IS NULL) "
            "AND (LOWER(COALESCE(ansprechpartner,'')) LIKE ? "
            "  OR LOWER(COALESCE(kontakt_email,'')) LIKE ?) "
            "ORDER BY COALESCE(NULLIF(applied_at,''), created_at) DESC",
            (pid, like, like),
        ).fetchall()

        vorgaenge = []
        letzter_kontakt = ""
        for r in app_rows:
            datum = (r["applied_at"] or r["created_at"] or "")[:10]
            letzter_kontakt = max(letzter_kontakt, datum)
            vorgaenge.append({
                "bewerbung_id": r["id"][:8],
                "firma": r["company"],
                "titel": r["title"],
                "status": r["status"],
                "datum": datum,
                "ansprechpartner": r["ansprechpartner"] or "",
                "vermittler": r["vermittler"] or "",
                "endkunde": r["endkunde"] or "",
            })

        # 3) Verknuepfte Vorgaenge der gefundenen Kontakte (contact_links)
        for r in kontakt_rows:
            try:
                for link in db.get_contact_links(r["id"]):
                    if link.get("target_kind") != "application":
                        continue
                    app = _pg.bewerbung_des_aktiven_profils(db, link.get("target_id") or "")
                    if app and app["id"][:8] not in {
                        v["bewerbung_id"] for v in vorgaenge
                    }:
                        datum = (app.get("applied_at")
                                 or app.get("created_at") or "")[:10]
                        letzter_kontakt = max(letzter_kontakt, datum)
                        vorgaenge.append({
                            "bewerbung_id": app["id"][:8],
                            "firma": app.get("company", ""),
                            "titel": app.get("title", ""),
                            "status": app.get("status", ""),
                            "datum": datum,
                            "ansprechpartner": app.get("ansprechpartner") or "",
                            "vermittler": app.get("vermittler") or "",
                            "endkunde": app.get("endkunde") or "",
                            "quelle": "kontakt_verknuepfung",
                        })
            except Exception as e:
                logger.debug("kontakt_historie Links: %s", e)

        vorgaenge.sort(key=lambda v: v["datum"], reverse=True)
        if not kontakte and not vorgaenge:
            return {
                "status": "nichts_gefunden",
                "suchbegriff": begriff,
                "hinweis": (
                    "Weder in der Kontaktdatenbank noch in den "
                    "Bewerbungs-Freitextfeldern gefunden. Bei Firmen "
                    "stattdessen vermittler_historie() oder firma_kontext()."
                ),
            }
        return {
            "status": "ok",
            "suchbegriff": begriff,
            "kontakte": kontakte,
            "vorgaenge": vorgaenge,
            "anzahl_vorgaenge": len(vorgaenge),
            "letzter_kontakt": letzter_kontakt or None,
        }

    @mcp.tool()
    def vermittler_historie(firma: str) -> dict:
        """Aggregierte Historie eines Vermittlers/Personaldienstleisters (#780).

        Beantwortet vor der Reaktion auf eine neue Anfrage: Wie oft kam
        dieser Vermittler schon? Wohin führte es? Welche Endkunden, welche
        Ansprechpartner? "Die sechste Anfrage, keine führte zum Abschluss"
        ändert die Antwort.

        Args:
            firma: Vermittler-Name (Substring genügt).
        """
        name = (firma or "").strip()
        if len(name) < 2:
            return {"fehler": "Firmenname braucht mindestens 2 Zeichen."}
        like = f"%{name.lower()}%"
        conn = db.connect()
        pid = db.get_active_profile_id()
        rows = conn.execute(
            "SELECT id, company, title, status, applied_at, created_at, "
            "       ansprechpartner, kontakt_email, vermittler, endkunde, "
            "       has_reached_interview "
            "FROM applications WHERE (profile_id=? OR profile_id IS NULL) "
            "AND (LOWER(COALESCE(company,'')) LIKE ? "
            "  OR LOWER(COALESCE(vermittler,'')) LIKE ?) "
            "ORDER BY COALESCE(NULLIF(applied_at,''), created_at)",
            (pid, like, like),
        ).fetchall()
        if not rows:
            return {
                "status": "nichts_gefunden",
                "firma": name,
                "hinweis": "Keine Bewerbung mit diesem Vermittler im Bestand. "
                           "Für Einzelpersonen: kontakt_historie(name).",
            }

        ausgaenge = {}
        endkunden = set()
        ansprechpartner = set()
        interviews = 0
        beworben = 0
        daten = []
        vorgaenge = []
        for r in rows:
            ausgaenge[r["status"]] = ausgaenge.get(r["status"], 0) + 1
            if r["endkunde"]:
                endkunden.add(r["endkunde"])
            if r["ansprechpartner"]:
                # Freitext kann mehrere Personen enthalten — grob an
                # Kommas/Und trennen, Klammer-Zusaetze bleiben dran.
                for teil in (r["ansprechpartner"]
                             .replace(" und ", ",").split(",")):
                    t = teil.strip()
                    if len(t) > 2:
                        ansprechpartner.add(t)
            if r["has_reached_interview"] == 1:
                interviews += 1
            if r["status"] != "in_vorbereitung":
                beworben += 1
            datum = (r["applied_at"] or r["created_at"] or "")[:10]
            if datum:
                daten.append(datum)
            vorgaenge.append({
                "bewerbung_id": r["id"][:8],
                "titel": r["title"],
                "status": r["status"],
                "datum": datum,
                "endkunde": r["endkunde"] or "",
                "ansprechpartner": r["ansprechpartner"] or "",
            })

        gesamt = len(rows)
        return {
            "status": "ok",
            "firma": name,
            "anfragen_gesamt": gesamt,
            "davon_beworben": beworben,
            "interviews": interviews,
            "interview_quote": round(interviews / gesamt * 100, 1) if gesamt else 0,
            "ausgaenge": ausgaenge,
            "endkunden": sorted(endkunden),
            "ansprechpartner": sorted(ansprechpartner),
            "zeitraum": {
                "erster_kontakt": min(daten) if daten else None,
                "letzter_kontakt": max(daten) if daten else None,
            },
            "vorgaenge": vorgaenge,
            "hinweis": (
                f"{gesamt + 1}. Anfrage wäre die nächste. "
                + ("Noch kein Vorgang führte zu einem Interview."
                   if interviews == 0 else
                   f"{interviews} Vorgang/Vorgänge erreichten ein Interview.")
            ),
        }
