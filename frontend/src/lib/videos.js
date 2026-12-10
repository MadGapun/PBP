/**
 * Videos zu PBP (#1418): die EINE Zuordnungsliste Thema -> Folge, aus der jeder Video-Verweis in der Oberfläche schöpft.
 *
 * Stufe 2 (1.9.0-beta.2): das Hilfe-Menü führt mit einem Klick zur Playlist (`VIDEOS_ZIEL`).
 * Stufe 3 (1.9.0-beta.3, Entscheidung des Inhabers 09.12.2026): Verweise je Thema zeigen DIREKT auf die passende Folge; gibt es zu einem
 * Thema keine Folge, führt der Verweis auf die Playlist. Nur veröffentlichte Folgen stehen in `FOLGEN` (Wiki-Seite „Videos“).
 *
 * Regeln (Test `tests/test_v190_beta3_video_je_thema_1418.py`, Node-Test `videos.test.mjs`):
 *   * Dies ist die einzige Datei im Programm mit YouTube-Adressen; jeder Verweis holt sie über `videoFuer`/`videoZuKarte`.
 *   * Jedes Thema hat eine Folge oder den Rückfall auf die Playlist; ein unbekanntes Thema fällt ebenfalls auf die Playlist.
 *   * PBP lädt nichts von YouTube nach, bettet nichts ein und fragt nichts ab: ein Verweis ist ein gewöhnlicher Link, der erst auf
 *     Klick im Browser öffnet (Zusage „alles lokal“).
 *   * Wird eine Folge ersetzt, ändert sich nur diese Liste; eine alte Fassung landet im schlimmsten Fall auf einem entfernten Video,
 *     von dem aus YouTube die Playlist anbietet.
 */
export const PLAYLIST = "https://www.youtube.com/playlist?list=PLVHo3hIz-Rj4";

/** Stufe 2: das Ziel des Eintrags „Videos“ im Hilfe-Menü. */
export const VIDEOS_ZIEL = PLAYLIST;

export const VIDEOS_TITEL = "Videos";

export const VIDEOS_HINWEIS = "Die Videoserie zu PBP auf YouTube: alle Folgen der Reihe nach (öffnet im Browser).";

/** Die veröffentlichten Folgen, nach Nummer. */
export const FOLGEN = Object.freeze({
  1: Object.freeze({ titel: "Einführung", url: "https://youtu.be/sN0MCevl7v4" }),
  2: Object.freeze({ titel: "Installation", url: "https://youtu.be/S9VTNpon4n4" }),
  3: Object.freeze({ titel: "Profil einrichten und pflegen", url: "https://youtu.be/UoXu0nMcbJI" }),
  4: Object.freeze({ titel: "Stellen suchen und Suchprofile", url: "https://youtu.be/wpAOhSfbA2A" }),
  5: Object.freeze({ titel: "Lohnt sich die Stelle?", url: "https://youtu.be/Wher-Uks7qU" }),
  6: Object.freeze({ titel: "Die Bewerbung entsteht", url: "https://youtu.be/5MrdqL7Hjeg" }),
  7: Object.freeze({ titel: "Bewerbungsalltag", url: "https://youtu.be/hqR-p0hkizE" }),
  8: Object.freeze({ titel: "Kleine Helfer", url: "https://youtu.be/3JMnrl8QXug" }),
  9: Object.freeze({ titel: "Vorstellungsgespräch", url: "https://youtu.be/2r4HKwdR8PM" }),
  10: Object.freeze({ titel: "Nachweis und Auswertung", url: "https://youtu.be/h056Nfh2NB0" }),
});

/**
 * Thema -> Nummer der Folge, oder null (dann führt der Verweis auf die Playlist).
 * Die Kennungen sind Werte im Code (Umschrift), keine sichtbaren Texte.
 */
export const THEMEN = Object.freeze({
  einfuehrung: 1,      // Willkommen, Zusammenspiel Dashboard und Claude
  installation: 2,     // Installation und Updates
  profil: 3,           // Profil einrichten und pflegen, erster Schritt ohne Profil
  stellensuche: 4,     // Suchbegriffe, Quellen, leere Stellenliste
  bewertung: 5,        // Lohnt sich die Stelle? (Stellenliste, Bewertung)
  bewerbung: 6,        // Bewerbung anlegen, Unterlagen
  alltag: 7,           // Nachfassen, Antworten, Termine, Absagen, Sicherung
  helfer: 8,           // Führung, Abkürzungen, Kennungen, Hilfe
  gespraech: 9,        // Vorstellungsgespräch
  nachweis: 10,        // Nachweis fürs Amt, Kosten, Statistik
  dokumente: null,     // noch keine eigene Folge
  kontakte: null,      // noch keine eigene Folge
  einstellungen: null, // noch keine eigene Folge
});

/** „Frag mich“: Seite, auf die eine Hilfe-Karte springt -> Thema (Seiten aus `hilfe_wissen.json`). */
export const SEITE_THEMA = Object.freeze({
  dashboard: "einfuehrung",
  profil: "profil",
  suche: "stellensuche",
  stellen: "stellensuche",
  bewerbungen: "bewerbung",
  aufgaben: "alltag",
  kalender: "alltag",
  statistiken: "nachweis",
  dokumente: "dokumente",
  kontakte: "kontakte",
  einstellungen: "einstellungen",
});

/** „Frag mich“: Reiter der Einstellungen -> Thema. Ein Reiter, der hier fehlt, gehört zum Thema „einstellungen“ (Playlist). */
export const REITER_THEMA = Object.freeze({
  updates: "installation",
  quellen: "stellensuche",
  quellen_details: "stellensuche",
  bewerten: "bewertung",
  datenschutz: "alltag",   // Export und Sicherung
});

/**
 * Der Verweis zu einem Thema: { thema, folge, titel, url, text, hinweis }.
 * `folge` ist null, wenn der Verweis auf die Playlist führt (Thema ohne Folge oder unbekannt).
 */
export function videoFuer(thema) {
  const nummer = Object.prototype.hasOwnProperty.call(THEMEN, thema) ? THEMEN[thema] : null;
  const folge = nummer ? FOLGEN[nummer] : null;
  if (!folge) {
    return {
      thema: thema ?? null,
      folge: null,
      titel: "Videos zu PBP",
      url: PLAYLIST,
      text: "Videos zu PBP auf YouTube",
      hinweis: "Zu diesem Thema gibt es noch keine eigene Folge. Der Link führt zur ganzen Videoserie (öffnet im Browser).",
    };
  }
  return {
    thema,
    folge: nummer,
    titel: folge.titel,
    url: folge.url,
    text: `Video: Folge ${nummer} „${folge.titel}“`,
    hinweis: `Dazu gibt es ein Video: Folge ${nummer} „${folge.titel}“ auf YouTube (öffnet im Browser).`,
  };
}

/** Das Thema zu einer Karte aus „Frag mich“ (nach ihrem Sprungziel), oder null, wenn die Karte nirgends hinführt. */
export function themaZuKarte(karte) {
  const ziel = karte?.oeffnen;
  if (!ziel || typeof ziel !== "object") return null;
  if (ziel.art === "seite") return SEITE_THEMA[ziel.id] || null;
  if (ziel.art === "einstellung") return REITER_THEMA[ziel.id] || "einstellungen";
  return null;
}

/** Der Video-Verweis zu einer Karte aus „Frag mich“, oder null. */
export function videoZuKarte(karte) {
  const thema = themaZuKarte(karte);
  return thema ? videoFuer(thema) : null;
}
