/**
 * Schritt-Leiste — #1365 (Teil von #1363, roter Faden 2: ein sichtbarer Weg)
 *
 * Die Leiste auf Start- und Stellenseite zeigt den GANZEN Weg (Einrichten · Suchen · Sichten · Bewerten · Bewerben ·
 * Nachfassen) und wo der Mensch auf ihm steht. Sie rechnet NICHTS selbst: alles kommt aus der gemeinsamen Führung
 * (`workspace.readiness`, `services/workspace_service.py`, #1364) — Kette, Wege, Begründung.
 *
 * Abgrenzung zur Weg-Leiste (`lib/wegleiste.js`, `components/WegLeiste.jsx`, #1171): die Weg-Leiste steht in der
 * Ansicht EINES Falls (Stelle, Bewerbung …) und sagt, was mit diesem Fall als Nächstes geht. Die Schritt-Leiste sagt,
 * wo der Mensch auf seinem ganzen Weg steht. Zwei Fragen, zwei Namen; ein Test hält fest, dass es beide gibt.
 */

export const SCHRITT_LEISTE_SCHLUESSEL = "pbp-schrittleiste-eingeklappt";

const ZEICHEN = { erledigt: "✓", aktuell: "●", offen: "○" };
const ZUSTAND_TEXT = { erledigt: "erledigt", aktuell: "jetzt dran", offen: "noch offen" };

/**
 * Aus der Führung das, was die Leiste zeichnet.
 *
 * @param {object|null} fuehrung  workspace.readiness
 * @param {{claudeVerbunden?: boolean|null}} optionen  false = Claude ist nicht eingerichtet: nur der eigene Weg
 * @returns {null|{stufe, punkte, aktuell, haupt, neben, begruendung, titel}}
 */
export function schrittLeisteModell(fuehrung, optionen = {}) {
  if (!fuehrung || !Array.isArray(fuehrung.kette) || fuehrung.kette.length === 0) return null;
  const ohneClaude = optionen.claudeVerbunden === false;
  const punkte = fuehrung.kette.map((p) => ({
    id: p.id,
    name: p.name,
    zustand: p.zustand,
    zeichen: ZEICHEN[p.zustand] || ZEICHEN.offen,
    // Zustand nicht nur über Farbe: Zeichen UND Text (für Vorleseprogramme im Etikett).
    etikett: `${p.name}: ${ZUSTAND_TEXT[p.zustand] || ZUSTAND_TEXT.offen}${p.text ? ` — ${p.text}` : ""}`,
    text: p.text || "",
    ziel: p.ziel || null,
    intent: p.intent || null,
  }));
  const wege = (fuehrung.wege || []).filter((w) => w && w.label && !(ohneClaude && w.weg === "claude"));
  // Ein Prompt ohne Text kopiert nichts — kein Knopf (die Führung lässt ihn dann schon weg, hier doppelt gesichert).
  const brauchbar = wege.filter((w) => w.art !== "prompt" || Boolean(w.prompt));
  return {
    stufe: fuehrung.stage,
    punkte,
    aktuell: punkte.find((p) => p.zustand === "aktuell") || null,
    titel: fuehrung.headline || "",
    begruendung: fuehrung.begruendung || "",
    haupt: brauchbar[0] || null,
    neben: brauchbar[1] || null,
  };
}

/**
 * Was ein Klick auf einen Weg tut — als Beschreibung, die Komponente führt sie aus.
 * @returns {{tun: "seite", seite: string, intent: object|null} | {tun: "prompt", prompt: string} |
 *           {tun: "jobsuche"} | {tun: "browser_ueberspringen"} | null}
 */
export function wegAusfuehrung(weg) {
  if (!weg) return null;
  if (weg.art === "seite" && weg.ziel) return { tun: "seite", seite: weg.ziel, intent: weg.intent || null };
  if (weg.art === "prompt" && weg.prompt) return { tun: "prompt", prompt: weg.prompt };
  if (weg.art === "jobsuche") return { tun: "jobsuche" };
  if (weg.art === "browser_ueberspringen") return { tun: "browser_ueberspringen" };
  return null;
}

/** Ein Klick auf einen Punkt der Kette: die Ansicht, in der er erledigt wird. */
export function punktZiel(punkt) {
  if (!punkt || !punkt.ziel) return null;
  return { seite: punkt.ziel, intent: punkt.intent || null };
}

/**
 * #1368 E7: nach der letzten noch nicht angesehenen Stelle sagt die Meldung, was jetzt dran ist — aus der gemeinsamen
 * Führung, nicht aus der Seite. Solange noch Stellen ohne Entscheidung warten, bleibt die Meldung kurz ("").
 */
export function anschlussNachSichten(fuehrung) {
  if (!fuehrung || !fuehrung.fakten || Number(fuehrung.fakten.ungesichtet) !== 0 || !fuehrung.headline) return "";
  return `Alle neuen Stellen sind angesehen. Nächster Schritt: ${fuehrung.headline}`;
}
