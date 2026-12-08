"""Wer darf das Dashboard ansprechen? (v1.7.145)

PBP lauscht nur auf 127.0.0.1. Das schuetzt vor anderen Rechnern, aber nicht
vor anderen SEITEN im eigenen Browser: Jede Webseite, die der Mensch gerade
offen hat, kann Anfragen an ``http://localhost:<Port>`` schicken. Eine
"einfache" Anfrage (POST mit ``Content-Type: text/plain``) braucht keine
Vorab-Frage des Browsers, und FastAPI liest den Body trotzdem als JSON. So
konnte eine fremde Seite im Hintergrund das Profil ueberschreiben, einen
lokalen Ordner einlesen lassen, die Datenbank leeren, auf Werkseinstellung
zuruecksetzen oder den Deinstaller starten. Die "Bestaetigungswoerter" der
gefaehrlichen Aufrufe (RESET, LOESCHEN, DEINSTALLIEREN) stehen im selben Body,
den der Angreifer selbst schreibt, und halten nichts auf.

Zwei Pruefungen, ohne Anmeldung und ohne den Alltag zu stoeren:

1. **Host-Kopfzeile.** Nur ``localhost``, ``127.0.0.1`` und ``[::1]`` (dazu
   ``testserver`` fuer die Testsuite). Das stoppt DNS-Rebinding, bei dem ein
   fremder Name auf 127.0.0.1 zeigt und die Antworten fuer die fremde Seite
   lesbar werden. Weitere Namen erlaubt die Umgebungsvariable
   ``BA_ERLAUBTE_HOSTS`` (kommagetrennt), z. B. fuer einen Tunnel.
2. **Herkunft schreibender Aufrufe.** Traegt ein POST/PUT/PATCH/DELETE eine
   ``Origin``-Kopfzeile, muss sie die EIGENE Herkunft sein: dasselbe Schema,
   derselbe Name und Port wie die Host-Kopfzeile. Browser senden bei
   schreibenden Aufrufen immer eine; fehlt sie (curl, Skripte, Plugins, das
   Installer-Setup), ist es kein Browser auf fremder Seite. ``Origin: null``
   (Sandbox, data:-Adresse, file://) gilt als fremd. Weitere Herkuenfte
   erlaubt ``BA_ERLAUBTE_HERKUENFTE`` (kommagetrennt), z. B. den Vite-Dev-Server
   ``http://localhost:5173``.

Dazu bekommt jede Antwort zwei Schutz-Kopfzeilen: kein Einbetten durch eine
fremde Seite (Clickjacking: ein unsichtbarer Rahmen ueber einem Knopf) und
kein Erraten des Inhaltstyps.

Ausgenommen von Pruefung 2 ist die Ingest-API (``/api/v1/ingest/``): sie
verlangt einen Schluessel in einer eigenen Kopfzeile (loest im Browser eine
Vorab-Frage aus) und wird von Add-ons mit fremder Herkunft (``moz-extension://``)
angesprochen.
"""
from __future__ import annotations

import json
import logging
import os

logger = logging.getLogger("bewerbungs_assistent")

#: Namen, unter denen das Dashboard erreichbar sein darf. "testserver" ist
#: der Name, den Starlettes TestClient setzt; er ist nicht aufloesbar.
LOKALE_HOSTS = frozenset({"localhost", "127.0.0.1", "[::1]", "testserver"})

SCHREIBENDE_METHODEN = frozenset({"POST", "PUT", "PATCH", "DELETE"})

#: #1348: Lesende Adressen, die trotzdem etwas anlegen (eine Sicherung, eine Datei im Ausgabeordner). Ein Browser auf einer
#: fremden Seite darf sie nicht ausloesen (z. B. als Bildadresse): fuenf solche Aufrufe verdraengten frueher die
#: Schutzsicherung des Tages. Muster wie in den Routen ({name} = ein Pfadteil). Ein Waechter-Test haelt die Liste gegen
#: alle GET-Routen in dashboard.py, die schreiben.
GET_MIT_NEBENWIRKUNG = (
    "/api/backup",
    "/api/profile/export",
    "/api/applications/export",
    "/api/bericht/nachweis",
    "/api/bericht/auswertung",
    "/api/cv/export/{fmt}",
    "/api/privacy/self-disclosure.pdf",
    "/api/lernen/export",
)

#: Sec-Fetch-Site-Werte der eigenen Seite (oder ohne Seite: Adresszeile, Lesezeichen).
EIGENE_FETCH_HERKUNFT = frozenset({"same-origin", "none"})

#: Pfade mit eigener Anmeldung (Schluessel in der Kopfzeile X-PBP-API-Key).
AUSGENOMMENE_PRAEFIXE = ("/api/v1/ingest/",)

#: Kopfzeilen an jeder Antwort. frame-ancestors/X-Frame-Options: nur die
#: eigene Seite darf das Dashboard einrahmen (der gedruckte Verlauf wird
#: von der Oberflaeche selbst eingebettet).
SCHUTZ_KOPFZEILEN = (
    (b"x-frame-options", b"SAMEORIGIN"),
    (b"content-security-policy", b"frame-ancestors 'self'"),
    (b"x-content-type-options", b"nosniff"),
)

def hinweis_host() -> str:
    """Satz fuer den Menschen bei einem fremden Rechnernamen.

    Sichtbarer Text (echte Umlaute, #1087 G66); der Port folgt der
    Einstellung, keine feste Adresse im Text (H31).
    """
    from .dashboard_link import port
    p = port()
    return (
        "Dieser Name ist für PBP nicht freigegeben. Öffne das Dashboard über "
        f"http://localhost:{p} oder http://127.0.0.1:{p}. Wer es bewusst unter "
        "einem anderen Namen betreibt, erlaubt ihn mit der Umgebungsvariable "
        "BA_ERLAUBTE_HOSTS.")


HINWEIS_HERKUNFT = (
    "Diese Anfrage kommt nicht von der PBP-Oberfläche und wurde abgelehnt. "
    "Änderungen nimmt PBP nur von seiner eigenen Seite an.")


def _liste_aus_umgebung(name: str) -> frozenset[str]:
    roh = os.environ.get(name, "")
    return frozenset(t.strip().lower() for t in roh.split(",") if t.strip())


def host_ohne_port(host_kopf: str | None) -> str:
    """'localhost:<Port>' -> 'localhost', '[::1]:<Port>' -> '[::1]'."""
    h = (host_kopf or "").strip().lower()
    if h.startswith("["):
        ende = h.find("]")
        return h[: ende + 1] if ende != -1 else h
    return h.rsplit(":", 1)[0] if ":" in h else h


def host_erlaubt(host_kopf: str | None) -> bool:
    """Darf das Dashboard unter diesem Namen angesprochen werden?"""
    name = host_ohne_port(host_kopf)
    return bool(name) and (name in LOKALE_HOSTS
                           or name in _liste_aus_umgebung("BA_ERLAUBTE_HOSTS"))


def herkunft_erlaubt(origin: str | None, host_kopf: str | None) -> bool:
    """Stammt ein schreibender Aufruf von der EIGENEN Seite?

    Ohne Origin-Kopfzeile: ja (kein Browser auf fremder Seite). Mit Origin:
    nur wenn sie dem eigenen Schema und der Host-Kopfzeile entspricht oder
    ausdruecklich erlaubt ist.
    """
    if origin is None:
        return True
    o = origin.strip().lower()
    if o in ("", "null"):
        return False
    if o in _liste_aus_umgebung("BA_ERLAUBTE_HERKUENFTE"):
        return True
    eigen = (host_kopf or "").strip().lower()
    return bool(eigen) and o in (f"http://{eigen}", f"https://{eigen}")


def _pfad_passt(pfad: str, muster: str) -> bool:
    teile, m_teile = pfad.rstrip("/").split("/"), muster.rstrip("/").split("/")
    return len(teile) == len(m_teile) and all(
        (m.startswith("{") and m.endswith("}") and bool(t)) or m == t for t, m in zip(teile, m_teile))


def get_mit_nebenwirkung(pfad: str) -> bool:
    """Legt dieser lesende Aufruf etwas an (#1348)?"""
    return any(_pfad_passt(pfad or "", m) for m in GET_MIT_NEBENWIRKUNG)


def _herkunft_aus_referer(referer: str) -> str:
    """'http://localhost:8200/#x' -> 'http://localhost:8200'."""
    r = referer.strip().lower()
    schema, _, rest = r.partition("://")
    return f"{schema}://{rest.split('/', 1)[0].split('?', 1)[0].split('#', 1)[0]}" if rest else r


def get_herkunft_erlaubt(origin: str | None, host_kopf: str | None,
                         fetch_site: str | None = None, referer: str | None = None) -> bool:
    """Stammt ein lesender Aufruf mit Nebenwirkung von der eigenen Seite (#1348)?

    Browser nennen die Herkunft in `Sec-Fetch-Site` (eine fremde Seite ist cross-site oder same-site, auch ein anderer
    Port auf localhost), aeltere Browser hoechstens im Referer. Fehlen alle drei Kopfzeilen (curl, Werkzeug, Adresszeile
    alter Browser), ist es kein Browser auf einer fremden Seite. Ausdruecklich erlaubte Herkuenfte
    (`BA_ERLAUBTE_HERKUENFTE`, z. B. der Vite-Dev-Server) gelten auch hier."""
    herkunft = origin if origin is not None else (_herkunft_aus_referer(referer) if referer else None)
    if herkunft is not None and herkunft.strip().lower() in _liste_aus_umgebung("BA_ERLAUBTE_HERKUENFTE"):
        return True
    if fetch_site is not None and fetch_site.strip().lower() not in EIGENE_FETCH_HERKUNFT:
        return False
    return herkunft is None or herkunft_erlaubt(herkunft, host_kopf)


def pruefen(methode: str, pfad: str, host_kopf: str | None,
            origin: str | None, fetch_site: str | None = None,
            referer: str | None = None) -> tuple[bool, str]:
    """(erlaubt, Hinweis). Die EINE Antwort fuer Middleware und Tests."""
    if not host_erlaubt(host_kopf):
        return False, hinweis_host()
    if (methode or "").upper() in SCHREIBENDE_METHODEN \
            and not pfad.startswith(AUSGENOMMENE_PRAEFIXE) \
            and not herkunft_erlaubt(origin, host_kopf):
        return False, HINWEIS_HERKUNFT
    # #1348: lesende Aufrufe, die etwas anlegen, nur von der eigenen Seite.
    if (methode or "").upper() in ("GET", "HEAD") and get_mit_nebenwirkung(pfad) \
            and not get_herkunft_erlaubt(origin, host_kopf, fetch_site, referer):
        return False, HINWEIS_HERKUNFT
    return True, ""


class LokalerZugriffMiddleware:
    """ASGI-Middleware: lehnt fremde Namen und fremde Herkunft ab (403)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        kopf = {k.decode("latin-1").lower(): v.decode("latin-1")
                for k, v in scope.get("headers", [])}
        async def send_mit_schutz(nachricht):
            if nachricht["type"] == "http.response.start":
                vorhanden = {k.lower() for k, _ in nachricht.get("headers", [])}
                kopfzeilen = list(nachricht.get("headers", []))
                for name, wert in SCHUTZ_KOPFZEILEN:
                    if name not in vorhanden:
                        kopfzeilen.append((name, wert))
                nachricht = {**nachricht, "headers": kopfzeilen}
            await send(nachricht)

        erlaubt, hinweis = pruefen(scope.get("method", "GET"),
                                   scope.get("path", ""),
                                   kopf.get("host"), kopf.get("origin"),
                                   kopf.get("sec-fetch-site"), kopf.get("referer"))
        if erlaubt:
            await self.app(scope, receive, send_mit_schutz)
            return
        logger.warning("Anfrage abgelehnt (%s %s): Host=%r Origin=%r",
                       scope.get("method"), scope.get("path"),
                       kopf.get("host"), kopf.get("origin"))
        koerper = json.dumps({"error": hinweis}, ensure_ascii=False).encode("utf-8")
        await send_mit_schutz({"type": "http.response.start", "status": 403, "headers": [
            (b"content-type", b"application/json; charset=utf-8"),
            (b"content-length", str(len(koerper)).encode("ascii")),
            (b"cache-control", b"no-store"),
        ]})
        await send({"type": "http.response.body", "body": koerper})
