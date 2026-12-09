/**
 * Die Stellenkarte in einem Satz — G62 (#1087 C2, C3).
 *
 * Bis v1.7.133 trug eine Karte bis zu neun Abzeichen in Scoring-Sprache
 * (Kennung, Quellenschluessel, Fachwert-Daumen, Rahmen-Daumen, Pruefstand,
 * "Ungeprüft: 2", "Kein Pflichttreffer", "Punkte unsicher" ...). Jedes
 * davon stimmte, zusammen sagten sie nichts. Jetzt:
 *
 *   * EINE Kernaussage — wie gut passt die Stelle fachlich. Liegt ein
 *     gelesenes Urteil vor (#1007), ist es das Urteil; sonst der
 *     Fach-Daumen aus dem eigenen Bestand (#1052).
 *   * EIN Grund — das Wichtigste, was die Kernaussage einschraenkt,
 *     in Klartext.
 *   * der Rahmen-Daumen bleibt daneben (eigene Frage, eigene Farbe).
 *
 * Alles andere steht in den Details. Es wird nichts gerechnet: Daumen,
 * Urteil, Pruefstand und Datenguete kommen fertig vom Server.
 */

import { BELEGT, FACH, GRAU, RAHMEN, RUNTER, etikett as daumenEtikett, ton as daumenTon, titel as daumenTitel } from "./daumen.js";

export const URTEIL_TEXT = {
  EMPFOHLEN: "Empfohlen",
  BEDINGT: "Bedingt",
  NICHT_EMPFOHLEN: "Nicht empfohlen",
  NICHT_BEURTEILBAR: "Nicht beurteilt",
};

const URTEIL_TON = {
  EMPFOHLEN: "success",
  BEDINGT: "amber",
  NICHT_EMPFOHLEN: "danger",
};

// Klartext fuer die Dimensionen, die der Datenguete-Befund als
// ungeprueft meldet (#989). Die Beschreibung hat ihren eigenen Grund.
const DIMENSION_TEXT = {
  entfernung: "Entfernung",
  gehalt: "Gehalt",
  remote: "Remote-Anteil",
  stellenart: "Stellenart",
};

/**
 * Die Kernaussage der Karte: `{ text, ton, titel, urteil }`.
 * `urteil` ist wahr, wenn ein gelesenes Urteil dahintersteht — dann
 * fuehrt ein Klick zum Ergebnis (#948 AK 5).
 */
export function kernaussage(job) {
  const stand = job?.pruefstand;
  const urteil = job?.analyse?.urteil;
  if (stand?.art === "beurteilt" && urteil) {
    const text = `${URTEIL_TEXT[urteil] || "Beurteilt"}${stand.ueberholt ? " ⚠ überholt" : ""}`;
    return { text, ton: URTEIL_TON[urteil] || "neutral", titel: stand.text || "", urteil: true };
  }
  const marke = job?.fach_daumen;
  if (marke) {
    const angesehen = stand?.art === "gesichtet" ? " · schon angesehen" : "";
    return {
      text: daumenEtikett(marke, FACH),
      ton: daumenTon(marke),
      titel: `${daumenTitel(marke, FACH)}${angesehen}`,
      urteil: false,
      richtung: marke.richtung,
    };
  }
  return { text: "Fachlich noch nicht eingeordnet", ton: "neutral", titel: "", urteil: false };
}

/**
 * Der eine Grund daneben — in dieser Rangfolge, weil der erste jeden
 * weiteren entwertet: ohne Anzeigentext sagt keine Zahl etwas.
 * `datenguete` ist die Kurzmarke aus `lib/datenguete.js`.
 */
export function kartenGrund(job, datenguete = null, schonGenannt = "") {
  const beschreibung = String(job?.description || "").trim();
  if (beschreibung.length < 50) {
    return Number(job?.score || 0) > 0
      ? "Beschreibung fehlt — Punkte unsicher"
      : "Ohne Beschreibung — noch nicht bewertet";
  }
  if (job?.muss_tor) return "Keiner deiner Pflichtbegriffe kommt vor";
  if (job?.pruefstand?.art === "beurteilt" && job?.pruefstand?.ueberholt) {
    return "Die Bewertung ist älter als Profil oder Anzeige";
  }
  // #1266 B4: was der Satz der Karte schon als unbekannt nennt ("Entfernung unbekannt"), steht hier nicht noch einmal.
  const offen = (datenguete?.ungeprueft || [])
    .filter((d) => d !== "beschreibung")
    .map((d) => DIMENSION_TEXT[d] || d)
    .filter((t) => !String(schonGenannt || "").includes(t));
  const eindeutig = [...new Set(offen)];
  if (eindeutig.length) return `Nicht angegeben: ${eindeutig.join(", ")}`;
  return "";
}

// Was die Anzeige ueber Arbeitsort und Vertrag sagt — Angaben, keine
// Bewertung. Eine Zeile statt fuenf Abzeichen.
export const REMOTE_TEXT = { remote: "Remote", hybrid: "Hybrid", vor_ort: "Vor Ort" };

export function kartenFakten(job, { entfernung = "", form = "", umfang = "" } = {}) {
  const teile = [];
  if (entfernung) teile.push(entfernung);
  const remote = String(job?.remote_level || "");
  if (remote && remote !== "unbekannt") teile.push(REMOTE_TEXT[remote] || remote);
  if (form) teile.push(form);
  if (umfang) teile.push(umfang);
  if (job?.befristet) teile.push("Befristet");
  return teile.join(" · ");
}

/**
 * #1266 B4: EIN Satz statt zwei Abzeichen. Bis hier standen "fachlich im Mittelfeld (ungeprüft: …)" und
 * "Rahmen mit Abstrichen (ungeprüft: Entfernung unbekannt)" nebeneinander - Fachsprache, Klammern, und das
 * Fehlende stand darunter noch einmal ("Nicht angegeben: Entfernung …"). Jetzt:
 * "Trifft deine Suchbegriffe mittel · Entfernung unbekannt". Ein gelesenes Urteil bleibt vorn (#1007).
 * Gerechnet wird nichts: Daumen und Urteil kommen fertig vom Server. Rueckgabe wie `kernaussage`, dazu
 * `fach` und `rahmen` (die beiden Teile, je eigenes Element auf der Karte).
 */
const FACH_SATZ = {
  hoch: "Trifft deine Suchbegriffe gut",
  mittel: "Trifft deine Suchbegriffe mittel",
  runter: "Trifft deine Suchbegriffe kaum",
};

export function kartenSatz(job) {
  const kern = kernaussage(job);
  const f = job?.fach_daumen;
  let fach = kern.text;
  if (!kern.urteil && f) {
    fach = FACH_SATZ[f.richtung] || FACH_SATZ.mittel;
    // Unbekannt ist ein eigener Zustand (L7): ohne Vergleich ist die Einordnung vorlaeufig, der Grund steht im Titel.
    if (f.farbe === GRAU) fach += " (vorläufig)";
  }
  const r = job?.rahmen_daumen;
  let rahmen = "";
  if (r) {
    rahmen = r.farbe === GRAU
      ? (String(r.ungeprueft_weil || "").trim() || "Rahmen ungeprüft")
      : daumenEtikett({ ...r, farbe: BELEGT }, RAHMEN);
  }
  let ton = kern.ton;
  if (!kern.urteil && r && r.farbe !== GRAU && r.richtung === RUNTER) ton = "amber";
  const titel = [kern.titel, r ? daumenTitel(r, RAHMEN) : ""].filter(Boolean).join(" — ");
  return { ...kern, fach, rahmen, ton, titel, text: rahmen ? `${fach} · ${rahmen}` : fach };
}

/**
 * #1266 B4: EINE Hauptaktion je Karte. Ist die Stelle gelesen und passt (EMPFOHLEN/BEDINGT), ist es die
 * Bewerbung; sonst die Bewertung mit Claude. Alles andere steht als schlichter Textknopf daneben.
 */
export function hauptAktion(job) {
  const urteil = String(job?.analyse?.urteil || "").toUpperCase();
  if (job?.pruefstand?.art === "beurteilt" && !job?.pruefstand?.ueberholt
      && (urteil === "EMPFOHLEN" || urteil === "BEDINGT")) return "bewerben";
  return "bewerten";
}
