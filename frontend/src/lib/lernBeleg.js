// Worauf eine gelernte Aussage beruht (#792 Punkt 4): Fallzahl, Sicherheit und die Belege aus `evidenz`. Eine Aussage
// aus zwei Fällen und eine aus dreißig dürfen nicht gleich aussehen. Die Stufen folgen denen, mit denen der Server die
// Aussage selbst einleitet (`services/lerninsights._unsicherheits_praefix`: unter 5 „Erster Hinweis“, unter 15
// „Tendenz“, sonst ein Muster).
import { lesbar, zahlDe } from "./anzeige.js";

export const BELEG_STUFE = {
  duenn: { text: "Erster Hinweis", ton: "amber" },
  mittel: { text: "Tendenz", ton: "sky" },
  stark: { text: "Muster", ton: "teal" },
  unbekannt: { text: "Fallzahl unbekannt", ton: "muted" },
};

const SCHLUESSEL_TEXT = {
  grund: "Grund",
  anzahl: "Fälle",
  gesamt_aussortiert: "Aussortiert insgesamt",
  anteil_prozent: "Anteil in %",
  kanaele: "Wege",
  bewerbungen: "Bewerbungen",
  interviews: "Gespräche",
  quote: "Quote in %",
};

function fallzahl(insight) {
  const n = Number(insight?.belegt_durch_n ?? insight?.observed_count);
  return Number.isFinite(n) && n > 0 ? n : null;
}

/** Fallzahl, Sicherheit und Stufe einer Aussage. */
export function belegKopf(insight) {
  const n = fallzahl(insight);
  const k = Number(insight?.konfidenz ?? insight?.score);
  const stufe = n == null ? "unbekannt" : n < 5 ? "duenn" : n < 15 ? "mittel" : "stark";
  return {
    stufe,
    stufeText: BELEG_STUFE[stufe].text,
    ton: BELEG_STUFE[stufe].ton,
    fallText: n == null ? "Fallzahl nicht erfasst" : `${zahlDe(n, 0)} ${n === 1 ? "Fall" : "Fälle"}`,
    sicherheitProzent: Number.isFinite(k) ? Math.round(Math.min(1, Math.max(0, k)) * 100) : null,
  };
}

function wertText(wert) {
  if (wert == null || wert === "") return "–";
  if (typeof wert === "number") return zahlDe(wert);
  if (typeof wert === "boolean") return wert ? "ja" : "nein";
  if (Array.isArray(wert)) return wert.map(wertText).join(", ");
  if (typeof wert === "object") {
    return Object.entries(wert).map(([k, v]) => `${SCHLUESSEL_TEXT[k] || lesbar(k)} ${wertText(v)}`).join(", ");
  }
  return String(wert);
}

/** Die Belege als lesbare Zeilen: „Grund: zu weit entfernt“, „Portal: Bewerbungen 5, Gespräche 2“. */
export function belegZeilen(evidenz, max = 8) {
  if (!evidenz || typeof evidenz !== "object" || Array.isArray(evidenz)) return [];
  const zeilen = [];
  for (const [schluessel, wert] of Object.entries(evidenz)) {
    if (wert && typeof wert === "object" && !Array.isArray(wert)
        && Object.values(wert).every((v) => v && typeof v === "object" && !Array.isArray(v))) {
      // eine Tabelle (z. B. je Weg): eine Zeile je Eintrag
      for (const [name, zeile] of Object.entries(wert)) zeilen.push(`${lesbar(name)}: ${wertText(zeile)}`);
    } else {
      const text = typeof wert === "string" ? lesbar(wert) : wertText(wert);
      zeilen.push(`${SCHLUESSEL_TEXT[schluessel] || lesbar(schluessel)}: ${text}`);
    }
  }
  return zeilen.slice(0, max);
}
