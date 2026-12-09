/**
 * Hinweiszone — G60 (#1087 B1, B5, A5).
 *
 * Befund aus dem UX-Review: bis zu fünf Banner vor dem ersten Inhalt
 * (Update-Stand, Bereitschaftsleiste, Quellen-Kasten, Suchbegriff-Abgleich,
 * Ollama-Angebot), drei davon auf jedem Tab — auf dem Aufgaben-Tab also
 * drei Blöcke, die mit Aufgaben nichts zu tun haben. Dazu drei Knöpfe für
 * dieselbe Jobsuche.
 *
 * Regel: höchstens EIN Banner, und nur auf dem Dashboard. Welcher, bestimmt
 * eine feste Reihenfolge — das Dringendste zuerst:
 *
 *   1. Verbindung zu Claude fehlt (nur mit Profil — ohne Profil erklärt
 *      der Einstieg die Verbindung selbst)
 *   2. kein Profil
 *   3. keine Quellen
 *   4. Suche empfohlen (wenn die Führung des Servers sie als nächsten Schritt nennt, #1364)
 *   5. Update bekannt (nur ein BEKANNTES Update; "Stand unbekannt" ist
 *      kein Banner, sondern steht in den Einstellungen)
 *   5a. Eine neuere VORABVERSION (#1179; genannt mit dem Weg dorthin, nie von selbst installiert)
 *   5b. Neu seit dem Update: Werkzeugpakete (#1456; einmal, nur Installationen
 *      aus 1.8, „Bei dir ist alles eingeschaltet wie bisher“ — informieren und
 *      führen, nichts still ändern; `paketeHinweis` aus lib/werkzeugpakete.js)
 *   5c. Eine höhere Linie ist erschienen (#1168; nur genannt, nie angeboten —
 *      der Wechsel geht einmal von Hand)
 *   6. Ollama-Angebot (erst nach abgeschlossenem Einstieg)
 *
 * Auto-Update (#1093): was gerade passiert oder gefragt werden muss (Rückfall
 * auf die vorige Version, ein Lauf, ein Fehler, "Neustart nötig", die
 * Rückfrage nach der Stufe) steht gleich hinter der Verbindung und vor
 * "Quellen" und "Suche" — es wartet nicht hinter einer Suchempfehlung. Die
 * Regeln dafür stehen in lib/autoUpdate.js (`updateHinweis`).
 *
 * Framework-frei, damit der Node-Test die Reihenfolge prüfen kann.
 */

import { CLAUDE_BEENDEN_WEG } from "./claudeBeenden.js";

import { updateHinweis, vorabHinweis } from "./autoUpdate.js";
import { paketHinweis } from "./werkzeugpakete.js";

// #1364: KEINE eigene Grenze "Suche ist alt" mehr. Ob die Suche der nächste
// Schritt ist, sagt die gemeinsame Führung des Servers (`fuehrung` =
// `workspace.readiness`, services/workspace_service.py). Ein Wächter-Test
// (tests/test_1364_eine_rechnung.py) schlägt an, wenn hier wieder eine Zahl steht.

/** Tage seit einem ISO-Zeitpunkt, oder null (nur noch zur Anzeige). */
export function tageSeit(iso, jetzt = new Date()) {
  if (!iso) return null;
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return null;
  return Math.floor((jetzt.getTime() - t) / 86400000);
}

/** Die Wege der Führung als Knöpfe der Hinweiszone. */
export function aktionenAusWegen(wege) {
  return (Array.isArray(wege) ? wege : []).map((w) => {
    if (w.art === "seite") return { art: "navigieren", ziel: w.ziel, label: w.label };
    if (w.art === "prompt") return { art: "prompt", prompt: w.prompt, label: w.label };
    return { art: w.art, label: w.label };
  }).filter((a) => a.art !== "prompt" || a.prompt);
}

/**
 * @param {object} lage
 *   seite, verbunden (true/false/null=unbekannt), hatProfil,
 *   quellenAktiv, fuehrung (workspace.readiness, #1364), updateBekannt ({version, url}), mcp (Verbindung zu Claude),
 *   vorab ({version, url, zip} aus `vorabNeu`: eine neuere Vorabversion, #1179),
 *   neueLinie ({version, linie, url, titel, text} aus neueLinieHinweis),
 *   pakete (Antwort von GET /api/werkzeugpakete oder null, #1456),
 *   ollamaAngebot (bool), einstiegFertig (bool)
 * @returns {null | {id, ton, titel, text, aktion}}
 */
export function hinweisFuer(lage, jetzt = new Date()) {
  if (!lage || lage.seite !== "dashboard") return null;

  if (lage.hatProfil && lage.verbunden === false) {
    return {
      id: "verbindung",
      ton: "amber",
      titel: "Claude Desktop ist nicht verbunden",
      text: `Dashboard und Claude arbeiten zusammen. Beende Claude Desktop komplett (${CLAUDE_BEENDEN_WEG}) und starte es neu.`,
      aktion: { art: "anleitung", label: "Anleitung" },
    };
  }
  if (!lage.hatProfil) {
    // Der Einstieg auf dem Dashboard erklärt das selbst — kein zweiter Hinweis.
    return null;
  }
  const upd = updateHinweis(lage.autoUpdate, { releaseUrl: lage.updateBekannt?.url, mcp: lage.mcp, vorab: lage.vorab });
  if (upd?.dringend) return upd;
  if (!lage.quellenAktiv) {
    return {
      id: "quellen",
      ton: "amber",
      titel: "Noch keine Jobbörsen ausgewählt",
      text: "Ohne ausgewählte Quellen kann keine Suche laufen. PBP schlägt passende Jobbörsen für dein Profil vor.",
      aktion: { art: "navigieren", ziel: "einstellungen", label: "Jobbörsen auswählen" },
    };
  }
  // #1364: der Banner liest die Stufe der gemeinsamen Führung — dieselbe
  // Antwort wie die Karte "Nächster Schritt" und `profil_status`. Ohne
  // Führung (noch nicht geladen) sagt er zur Suche nichts.
  const fuehrung = lage.fuehrung;
  if (fuehrung && fuehrung.stage === "jobsuche_erneuern") {
    return {
      id: "suche",
      ton: "amber",
      titel: fuehrung.headline,
      text: fuehrung.begruendung || fuehrung.description || "",
      aktionen: aktionenAusWegen(fuehrung.wege),
    };
  }
  if (upd) return upd;
  // Ohne Installer-Layout (aus dem Quellcode gestartet, macOS, Linux) gilt der bisherige Hinweis.
  if (!lage.autoUpdate?.verfuegbar && lage.updateBekannt?.version) {
    // Eine Vorabversion sagt, dass sie nie von selbst kommt, und zeigt beide Wege (#1179).
    if (lage.vorab) return vorabHinweis(lage.vorab);
    return {
      id: "update",
      ton: "neutral",
      titel: `Neue Version verfügbar: v${lage.updateBekannt.version}`,
      text: "Einfach drüberinstallieren — deine Daten bleiben erhalten.",
      aktion: lage.updateBekannt.url ? { art: "link", url: lage.updateBekannt.url, label: "Update-Anleitung" } : null,
    };
  }
  const pakete = paketHinweis(lage.pakete);
  if (pakete) return pakete;
  if (lage.neueLinie?.version) {
    return {
      id: "neue_linie",
      ton: "neutral",
      titel: lage.neueLinie.titel,
      text: lage.neueLinie.text,
      aktion: lage.neueLinie.url ? { art: "link", url: lage.neueLinie.url, label: "So wechselst du" } : null,
    };
  }
  if (lage.ollamaAngebot && lage.einstiegFertig) {
    return {
      id: "ollama",
      ton: "neutral",
      titel: "Lokale KI verfügbar (optional)",
      text: "Ollama ist installiert. Wenn du willst, sortiert PBP damit Stellen vor — ganz ohne Cloud.",
      aktion: { art: "navigieren", ziel: "einstellungen", tab: "ai", label: "Ansehen" },
    };
  }
  return null;
}
