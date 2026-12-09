/**
 * Werkzeugpakete im Dashboard — G167 (#1456) und der Link aus dem Chat (#1457, H51).
 *
 * Die Karte „Wie viel Claude sehen soll“ zeigt, was GET /api/werkzeugpakete liefert (dieselbe Funktion wie das
 * Werkzeug `werkzeugpakete`, Vertrag Beta 2). Diese Datei ist framework-frei, damit der Node-Test sie prueft:
 *
 * - `paketeLesen`: die Antwort lesen. Zahlen kommen NUR aus der Antwort (Laufzeitmessung, services/grundlast.py);
 *   `null` heisst „nicht gemessen“ und wird nie zu 0 oder zu einer Schaetzung (Unbekannt ist ein eigener Zustand).
 * - `voreinstellungAus`: welche Voreinstellung eine Paketliste ist (sparsam, alles, sonst eigene).
 * - `paketUmschalten`: die neue Liste nach einem Schalter; das Grundpaket bleibt immer drin.
 * - `brauchtBestaetigung`: Dialog beim Wechsel auf „Alles“ und immer nach einem Link aus dem Chat.
 * - `einstellungZielLesen` / `einstellungLink`: der Link `#einstellungen/claude?paket=<id>` bzw. `?ki=<schalter>`.
 *   Gebaut wird er im Server (`services/dashboard_link.py`, `einstellung_link`); der Node-Test liest dieselbe
 *   Beispieldatei (`tests/fixtures/einstellung_links.json`) wie der Python-Test, damit beide Seiten gleich bleiben.
 *   Ein Link schaltet NIE selbst: er sagt nur, welcher Reiter offen und was hervorgehoben sein soll.
 */
import { SETTINGS_REITER } from "./einstellungenReiter.js";

// Reihenfolge und Kennungen aus dem Vertrag; die Anzeigenamen und Zahlen liefert der Server.
export const PAKET_IDS = ["grund", "einrichten", "suchen", "bewerben", "dokumente", "nachfassen", "auswerten", "system"];
export const GRUNDPAKET = "grund";

export const NICHT_GEMESSEN = "nicht gemessen";

// Zwei Sätze Alltagssprache, ohne Euro- oder Tokenbeträge: PBP kennt weder Tarif noch Preise.
export const KOSTEN_HINWEIS =
  "Bei jeder Nachricht schickt Claude die Beschreibung der eingeschalteten Werkzeuge mit. " +
  "Weniger Pakete heißt: ein kostenloser Tarif reicht länger.";
export const KOSTEN_NICHT =
  "Was eine einzelne Aufgabe kostet, etwa eine Anzeige lesen oder ein Anschreiben entwerfen, hängt nicht von den " +
  "Paketen ab, sondern davon, wie viel Claude dafür lesen und schreiben muss.";
export const GRUND_BEGRUENDUNG =
  "Bleibt immer an: ohne diese Werkzeuge findet Claude den Weg in PBP nicht und kann dir nicht sagen, was fehlt.";

function zahlOderNull(wert) {
  return typeof wert === "number" && Number.isFinite(wert) ? wert : null;
}

/** Der Anteil als Text: „N %“ oder „nicht gemessen“ — nie eine erfundene Zahl. */
export function anteilText(anteil) {
  const n = zahlOderNull(anteil);
  return n === null ? NICHT_GEMESSEN : `${Math.round(n)} %`;
}

/** Die Antwort von GET/PUT /api/werkzeugpakete in die Form der Karte bringen. */
export function paketeLesen(antwort) {
  const a = antwort && typeof antwort === "object" ? antwort : {};
  // `gemessen: false` macht jede Zahl zu „nicht gemessen“, auch wenn ein Feld doch eine trägt.
  const gemessen = !(a.grundlast && a.grundlast.gemessen === false);
  const pakete = (Array.isArray(a.pakete) ? a.pakete : [])
    .filter((p) => p && typeof p.id === "string")
    .map((p) => {
      const anteil = gemessen ? zahlOderNull(p.anteil) : null;
      return {
        id: p.id,
        name: String(p.name || p.id),
        beschreibung: String(p.beschreibung || ""),
        an: p.id === GRUNDPAKET ? true : Boolean(p.an),
        abschaltbar: p.id === GRUNDPAKET ? false : p.abschaltbar !== false,
        anteil,
        anteilText: anteilText(anteil),
      };
    });
  const voreinstellungen = (Array.isArray(a.voreinstellungen) ? a.voreinstellungen : [])
    .filter((v) => v && typeof v.id === "string")
    .map((v) => {
      const anteil = gemessen ? zahlOderNull(v.anteil) : null;
      return {
        id: v.id,
        name: String(v.name || v.id),
        waehlbar: v.waehlbar !== false,
        grundNichtWaehlbar: v.waehlbar === false ? String(v.grund_nicht_waehlbar || "") : "",
        anteil,
        // „Eigene Auswahl“ und nicht Wählbares haben keinen festen Anteil; dort steht nichts statt „nicht gemessen“.
        anteilText: v.id === "eigene" || v.waehlbar === false ? "" : anteilText(anteil),
      };
    });
  const an = pakete.filter((p) => p.an).map((p) => p.id);
  return {
    pakete,
    voreinstellungen,
    voreinstellung: typeof a.voreinstellung === "string" ? a.voreinstellung : voreinstellungAus(an, pakete.map((p) => p.id)),
    gemessen,
    anteilAn: gemessen && a.grundlast ? zahlOderNull(a.grundlast.anteil_an) : null,
    wirkung: typeof a.wirkung === "string" ? a.wirkung : "",
    hinweisNachUpdate: a.hinweis_nach_update === true,
    gemeldet: zahlOderNull(a.gemeldet),
  };
}

/** Welche Voreinstellung eine Liste eingeschalteter Pakete ist. */
export function voreinstellungAus(anIds, alleIds = PAKET_IDS) {
  const an = new Set((anIds || []).filter(Boolean));
  an.add(GRUNDPAKET);
  const alle = (alleIds && alleIds.length ? alleIds : PAKET_IDS);
  if (an.size === 1) return "sparsam";
  if (alle.every((id) => an.has(id)) && an.size === alle.length) return "alles";
  return "eigene";
}

/** Die Paketliste nach einem Schalter. Das Grundpaket bleibt immer drin; die Reihenfolge folgt `alleIds`. */
export function paketUmschalten(anIds, id, an, alleIds = PAKET_IDS) {
  const menge = new Set(anIds || []);
  if (id !== GRUNDPAKET) {
    if (an) menge.add(id);
    else menge.delete(id);
  }
  menge.add(GRUNDPAKET);
  const reihenfolge = alleIds && alleIds.length ? alleIds : PAKET_IDS;
  return reihenfolge.filter((x) => menge.has(x));
}

/** Braucht diese Änderung den Bestätigungsdialog? Beim Wechsel auf „Alles“ und immer nach einem Link aus dem Chat. */
export function brauchtBestaetigung({ ziel, ausLink = false } = {}) {
  return Boolean(ausLink) || ziel === "alles";
}

/** Der Text des Bestätigungsdialogs: Kostenhinweis und, wenn bekannt, ab wann es wirkt. */
export function bestaetigungsText(wirkung = "") {
  return [KOSTEN_HINWEIS, KOSTEN_NICHT, wirkung].filter(Boolean).join("\n\n");
}

const KENNUNG = /^[a-z][a-z0-9_]*$/;

/**
 * Den Teil hinter `#einstellungen/` lesen (`claude?paket=bewerben`, schon dekodiert durch `parseHashZiel`).
 * Liefert `{tab, paket?, ki?, ausLink?}` oder null (`ausLink` nur mit Paket oder KI-Schalter). Unbekannte Reiter und Pakete werden nicht übernommen; ein
 * Link öffnet dann höchstens den Reiter. Er schaltet nie etwas.
 */
export function einstellungZielLesen(kennung) {
  const roh = String(kennung || "").trim();
  if (!roh) return null;
  const [pfad, abfrage = ""] = roh.split("?");
  const tab = pfad.replace(/\/+$/, "");
  if (!SETTINGS_REITER.some((r) => r.id === tab)) return null;
  const ziel = { tab };
  const werte = new URLSearchParams(abfrage);
  const paket = werte.get("paket");
  const ki = werte.get("ki");
  if (tab === "claude") {
    if (paket && PAKET_IDS.includes(paket)) ziel.paket = paket;
    if (ki && KENNUNG.test(ki)) ziel.ki = ki;
  }
  // Ein Link aus dem Chat zeigt auf etwas (Paket oder KI-Schalter); nur dann fragt die Karte vor jeder Änderung.
  // Ein bloßer Reiter-Link (`#einstellungen/claude`, auch nach einem Neuladen) öffnet nur den Reiter.
  if (ziel.paket || ziel.ki) ziel.ausLink = true;
  return ziel;
}

/** Ein ganzer Link (auch mit Rechner und Port) oder nur der Hash -> Ziel wie `einstellungZielLesen`, sonst null. */
export function einstellungLinkLesen(link) {
  const text = String(link || "");
  const i = text.indexOf("#");
  const hash = i >= 0 ? text.slice(i + 1) : text;
  const [teil, ...rest] = hash.split("/");
  if (teil !== "einstellungen" || !rest.length) return null;
  return einstellungZielLesen(decodeURIComponent(rest.join("/")));
}

/** Der Hash-Teil des Links — Gegenstück zu `einstellung_link` im Server (nur für Tests und Dashboard-eigene Sprünge). */
export function einstellungLink({ paket = null, ki = null } = {}) {
  if (paket) return `#einstellungen/claude?paket=${encodeURIComponent(paket)}`;
  if (ki) return `#einstellungen/claude?ki=${encodeURIComponent(ki)}`;
  return "#einstellungen/claude";
}

/**
 * Der einmalige Hinweis nach dem Update (nur Installationen, die aus 1.8 kommen; der Server entscheidet über
 * `hinweis_nach_update`). Form wie die übrigen Einträge der Hinweiszone.
 */
export function paketHinweis(antwort) {
  if (!antwort || antwort.hinweis_nach_update !== true) return null;
  // Der Satz „alles wie bisher“ muss stimmen: hat der Mensch schon umgestellt, kennt er die Karte bereits.
  if (typeof antwort.voreinstellung === "string" && antwort.voreinstellung !== "alles") return null;
  return {
    id: "pakete_neu",
    ton: "neutral",
    titel: "Neu: Du kannst festlegen, wie viel Claude von PBP sieht.",
    text: "Bei dir ist alles eingeschaltet wie bisher.",
    aktionen: [
      // Wer zur Karte geht, hat den Hinweis gesehen (`gesehen`); er kommt danach nicht wieder.
      { art: "navigieren", ziel: "einstellungen", tab: "claude", zuKarte: true, gesehen: true, label: "Zur Einstellung" },
      { art: "pakete-hinweis-weg", label: "Nicht mehr zeigen" },
    ],
  };
}
