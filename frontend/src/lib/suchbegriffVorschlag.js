// Suchbegriffe aus dem Profil, ohne Claude (#1369, Teil von #1363).
//
// Der Vorschlag kommt vom Server (`GET /api/suchbegriffe/profil-vorschlag`, dieselbe Funktion wie das Werkzeug
// `keyword_vorschlaege`). Hier steht nur, was die Seite daraus macht:
// * Jeder Begriff ist eine Zeile mit einer Wahl: Pflicht, Wunsch oder weglassen. Vorbelegt ist, was der Server meint.
// * Übernommen wird erst mit dem Knopf. Vorher ändert sich an den Suchkriterien nichts.
// * Die Führung zählt nur Pflichtbegriffe als „Suchbegriffe festgelegt“. Ohne Pflichtbegriff sagt die Karte das.
//
// Alles Reine, nichts Gezeichnetes; gezeichnet wird in `components/SuchbegriffVorschlag.jsx`.

export const WAHL = [
  { id: "muss", text: "Pflicht" },
  { id: "plus", text: "Wunsch" },
  { id: "weg", text: "Weglassen" },
];

/** Aus der Antwort des Servers die Zeilen: { begriff, wahl }. Doppelte (ohne Groß/klein) nur einmal. */
export function vorschlagZeilen(antwort) {
  if (!antwort || antwort.status !== "ok") return [];
  const gesehen = new Set();
  const zeilen = [];
  for (const [liste, wahl] of [[antwort.muss, "muss"], [antwort.plus, "plus"]]) {
    for (const roh of Array.isArray(liste) ? liste : []) {
      const begriff = String(roh || "").trim();
      const schluessel = begriff.toLowerCase();
      if (!begriff || gesehen.has(schluessel)) continue;
      gesehen.add(schluessel);
      zeilen.push({ begriff, wahl });
    }
  }
  return zeilen;
}

/** Eine Zeile neu wählen (gibt eine neue Liste zurück). */
export function wahlSetzen(zeilen, begriff, wahl) {
  return (zeilen || []).map((z) => (z.begriff === begriff ? { ...z, wahl } : z));
}

/**
 * Die Suchkriterien nach der Übernahme: Pflicht nach `keywords_muss`, Wunsch nach `keywords_plus`. Was schon in einer
 * der beiden Listen steht (ohne Groß/klein), kommt nicht doppelt; „Weglassen“ ändert nichts.
 */
export function uebernehmen(kriterien, zeilen) {
  const muss = [...(kriterien?.keywords_muss || [])];
  const plus = [...(kriterien?.keywords_plus || [])];
  const vorhanden = new Set([...muss, ...plus].map((b) => String(b).toLowerCase()));
  let neu = 0;
  for (const z of zeilen || []) {
    if (z.wahl !== "muss" && z.wahl !== "plus") continue;
    const schluessel = z.begriff.toLowerCase();
    if (vorhanden.has(schluessel)) continue;
    vorhanden.add(schluessel);
    (z.wahl === "muss" ? muss : plus).push(z.begriff);
    neu += 1;
  }
  return { kriterien: { ...kriterien, keywords_muss: muss, keywords_plus: plus }, neu };
}

/** Ein Satz unter dem Knopf: was die Übernahme bewirkt, mit richtiger Ein- und Mehrzahl. */
export function uebernahmeText(zeilen, hatPflichtbegriffe = false) {
  const gewaehlt = (zeilen || []).filter((z) => z.wahl === "muss" || z.wahl === "plus");
  const pflicht = gewaehlt.filter((z) => z.wahl === "muss").length;
  if (!gewaehlt.length) return "Nichts ausgewählt — es wird nichts übernommen.";
  const anzahl = gewaehlt.length === 1 ? "1 Begriff" : `${gewaehlt.length} Begriffe`;
  if (!pflicht && !hatPflichtbegriffe) {
    return `${anzahl} ausgewählt, aber kein Pflichtbegriff. Ohne ihn kann die Suche die Stellen nicht nach deinem Fach ordnen — mach mindestens einen zur Pflicht.`;
  }
  return `${anzahl} ausgewählt. Erst mit „Übernehmen“ landen sie in deinen Suchbegriffen.`;
}

/** Ob die Karte offen und vorn stehen soll: solange es keinen Pflichtbegriff gibt (Einrichten). */
export function vorschlagVorn(antwort) {
  return Boolean(antwort && antwort.status === "ok" && !antwort.hat_pflichtbegriffe);
}
