/**
 * Filter der Stellenliste: Untergrenze, Speicherung und Streifen — #1158.
 *
 * Der Befund: der Stellen-Tab zeigte 2 von 4 aktiven Stellen. Zwei Stellen hatten einen negativen
 * Punktestand (ein Abzug für Entfernung beziehungsweise Gehalt), und die Voreinstellung "Punkte ≥ 0"
 * schluckte sie, ohne dass der Mensch je einen Filter gesetzt hätte. Das Feld "Punkte ≥" nahm keine
 * negativen Werte an, der Streifen nannte den wirksamen Filter nicht, und "Filter zurücksetzen" schaltete
 * Filter AN, statt sie auszuschalten.
 *
 * Hier stehen die Teile, die ohne Oberfläche prüfbar sind: wann eine Untergrenze gilt, was gespeichert
 * wird, und wie der Streifen jeden wirksamen Filter mit seiner Zahl nennt.
 *
 * Framework-frei, damit der Node-Test sie prüfen kann.
 */

/** Unter diesem Schlüssel merkt sich der Browser die Filter der Stellenliste. */
export const SPEICHER_SCHLUESSEL = "pbp-stellen-filter-v1";

/** Welcher Filter der Seite heißt beim Server wie. */
export const FILTER_SERVERNAMEN = {
  query: "query",
  source: "source",
  minScore: "min_score",
  remote: "remote",
  salaryOnly: "nur_mit_gehalt",
  employmentType: "employment_type",
  arbeitsumfang: "arbeitsumfang",
  hideApplied: "beworbene_ausblenden",
  missingDescriptionOnly: "nur_ohne_beschreibung",
  pruefstand: "pruefstand",
  rahmenAusblenden: "rahmen_ausblenden",
  schwelleAusblenden: "schwelle_ausblenden",
  // #1308: Sprachen der Anzeige (Text mit Komma); #1307: Kennung einer gespeicherten Ansicht.
  sprache: "sprache",
  ansicht: "ansicht",
};

/**
 * #1308: die Auswahl „Sprache“ im Stellen-Tab. Der Wert geht so an den Server (`sprache=de,gemischt`); die Sprache erkennt
 * der Server beim Lesen. „Ohne rein englische“ behält ausdrücklich die Stellen ohne erkennbare Sprache (kein oder zu kurzer
 * Anzeigentext): unbekannt ist nicht englisch.
 */
export const SPRACH_AUSWAHL = [
  { wert: "", text: "Sprache: alle" },
  { wert: "de,gemischt,andere,unbekannt", text: "Ohne rein englische" },
  { wert: "de", text: "Nur Deutsch" },
  { wert: "en", text: "Nur Englisch" },
  { wert: "unbekannt", text: "Sprache unbekannt" },
];

/**
 * #1116: der Trenner „ab hier unter deiner Schwelle“. Der Server stellt Stellen unter der Score-Schwelle ans Ende (nach den
 * angepinnten); der Trenner steht vor der ersten davon. Angepinnte Stellen bleiben oben und lösen keinen Trenner aus.
 */
export function istSchwellenTrenner(jobs, index) {
  const job = jobs?.[index];
  if (!job || !job.unter_schwelle || job.is_pinned) return false;
  const vorher = index > 0 ? jobs[index - 1] : null;
  return !(vorher && vorher.unter_schwelle && !vorher.is_pinned);
}

/** Der Text des Trenners; ohne Zahl vom Server ohne Zahl (unbekannt ist nicht 0). */
export function schwellenTrennerText(anzahl) {
  const n = Number(anzahl || 0);
  if (n <= 0) return "Ab hier unter deiner Schwelle";
  return `Ab hier unter deiner Schwelle: ${n} ${n === 1 ? "Stelle" : "Stellen"}`;
}

/** Der Text eines gewählten Sprachfilters für den Streifen „Aktive Filter“. */
export function sprachFilterText(wert) {
  const eintrag = SPRACH_AUSWAHL.find((e) => e.wert === wert);
  return eintrag && eintrag.wert ? eintrag.text : `Sprache ${wert}`;
}

/** Das Abzeichen an einer Stelle: nur, wo die Sprache etwas sagt (Deutsch ist der Normalfall, unbekannt kein Befund). */
export function spracheAbzeichen(job) {
  const sprache = job?.sprache;
  if (sprache === "en") {
    return job?.deutsch_verlangt
      ? { text: "Englisch · verlangt Deutsch", titel: "Die Anzeige ist englisch, verlangt aber Deutschkenntnisse." }
      : { text: "Englisch", titel: "Die Anzeige ist auf Englisch geschrieben." };
  }
  if (sprache === "gemischt") {
    return { text: "Deutsch/Englisch", titel: "Die Anzeige mischt Deutsch und Englisch." };
  }
  if (sprache === "andere") {
    return { text: "Andere Sprache", titel: "Die Anzeige ist weder deutsch noch englisch." };
  }
  return null;
}

/** Gilt eine Untergrenze? Auch 0 und negative Werte gelten: "0" ist eine Entscheidung, "" ist keine. */
export function minScoreGesetzt(wert) {
  const text = String(wert ?? "").trim();
  return text !== "" && Number.isFinite(Number(text));
}

/** Der Wert für den Server-Parameter `min_score`, oder `null`, wenn keine Untergrenze gilt. */
export function minScoreParameter(wert) {
  return minScoreGesetzt(wert) ? String(Number(String(wert).trim())) : null;
}

// Felder, die nicht gemerkt werden: der Suchtext (ein vergessener Suchtext würde die Liste beim nächsten Öffnen
// leise verkürzen) und die Ansicht (aktiv/aussortiert ist Navigation, kein Filter).
const NICHT_GEMERKT = ["query", "view"];

/** Was in den Speicher des Browsers kommt: alle Filter bis auf Suchtext und Ansicht. */
export function filterFuerSpeicher(filters) {
  const rest = {};
  for (const [schluessel, wert] of Object.entries(filters || {})) {
    if (!NICHT_GEMERKT.includes(schluessel)) rest[schluessel] = wert;
  }
  return JSON.stringify(rest);
}

/**
 * Aus dem gemerkten Text wieder ein Filterobjekt. Nur bekannte Felder, nur der Typ der Vorgabe —
 * alles andere (kaputter Text, ein Feld aus einer älteren Fassung, ein falscher Typ) fällt auf die
 * Vorgabe zurück. Suchtext und Ansicht kommen nie aus dem Speicher.
 */
export function filterAusSpeicher(text, standard) {
  const ergebnis = { ...standard };
  let roh;
  try {
    roh = JSON.parse(text);
  } catch (err) {
    return ergebnis;
  }
  if (!roh || typeof roh !== "object" || Array.isArray(roh)) return ergebnis;
  for (const schluessel of Object.keys(standard)) {
    if (NICHT_GEMERKT.includes(schluessel) || !(schluessel in roh)) continue;
    const wert = roh[schluessel];
    if (typeof wert === typeof standard[schluessel]) ergebnis[schluessel] = wert;
  }
  return ergebnis;
}

/**
 * Der Filterzustand, der als Voreinstellung zum Server geht: alle Filter bis auf Suchtext und Ansicht (dieselben Felder, die
 * der Browser merkt). Ein Objekt, kein Text — der Server prueft Schluessel und Typen streng.
 */
export function filterFuerVoreinstellung(filters) {
  return JSON.parse(filterFuerSpeicher(filters));
}

/**
 * Aus der Voreinstellung des Servers wieder ein Filterobjekt: nur bekannte Felder, nur der Typ der Vorgabe (wie beim Speicher),
 * Suchtext und Ansicht bleiben, wie sie jetzt sind.
 */
export function filterAusVoreinstellung(voreinstellung, standard, aktuell = {}) {
  const gelesen = filterAusSpeicher(JSON.stringify(voreinstellung || {}), standard);
  return { ...gelesen, query: aktuell.query ?? standard.query, view: aktuell.view ?? standard.view };
}

/** Gilt gerade genau die Voreinstellung? (Dann braucht es keinen Knopf „Zur Voreinstellung“.) */
export function voreinstellungGilt(filters, voreinstellung, standard) {
  if (!voreinstellung) return false;
  const soll = filterAusSpeicher(JSON.stringify(voreinstellung), standard);
  return Object.keys(standard).filter((k) => !NICHT_GEMERKT.includes(k)).every((k) => filters?.[k] === soll[k]);
}

/** Zu jedem wirksamen Filter die Zahl der Stellen, die er allein verbirgt (vom Server gerechnet). */
export function mitZahlen(aktiv, verborgen) {
  const zahlen = verborgen || {};
  return aktiv.map((filter) => {
    const n = Number(zahlen[FILTER_SERVERNAMEN[filter.schluessel]]);
    const anzahl = Number.isFinite(n) && n > 0 ? n : 0;
    return { ...filter, anzahl, text: anzahl > 0 ? `${filter.text} (${anzahl})` : filter.text };
  });
}

/**
 * Wie viele offene Stellen fehlen, weil MEHRERE Filter zugleich sie verbergen. Eine solche Stelle steht
 * bei keinem einzelnen Filter in der Zahl; ohne diese Angabe ginge die Rechnung des Streifens nicht auf.
 * Die Beworbenen zählen nicht mit: sie sind keine offenen Stellen.
 */
export function mehrereFilter(offenVerborgen, verborgen) {
  let summe = 0;
  for (const [name, n] of Object.entries(verborgen || {})) {
    if (name !== "beworbene_ausblenden") summe += Number(n) || 0;
  }
  return Math.max(0, Number(offenVerborgen || 0) - summe);
}

/**
 * #1368 E1: nach dem Aussortieren rueckt die Auswahl weiter - auf die Stelle DARUNTER, an der letzten auf die davor.
 * `null`, wenn die Liste danach leer ist (dann sagt die Meldung, was jetzt dran ist, E7). Gezaehlt wird in der Reihenfolge,
 * die der Mensch sieht.
 */
export function naechsteNachAussortieren(liste, hash) {
  const zeilen = Array.isArray(liste) ? liste : [];
  const i = zeilen.findIndex((j) => String(j?.hash) === String(hash));
  if (i < 0) return null;
  const naechste = zeilen[i + 1] || zeilen[i - 1] || null;
  return naechste ? String(naechste.hash) : null;
}

/**
 * #1368 E1: "Rueckgaengig" setzt die Stelle an ihren alten Platz zurueck, nicht an den Anfang - sonst sucht man sie.
 * Steht sie schon in der Liste (Nachladen), bleibt die Liste, wie sie ist.
 */
export function wiederEinsetzen(liste, job, platz) {
  const zeilen = Array.isArray(liste) ? liste : [];
  if (!job || zeilen.some((j) => String(j?.hash) === String(job.hash))) return zeilen;
  const i = Number.isInteger(platz) && platz >= 0 ? Math.min(platz, zeilen.length) : 0;
  return [...zeilen.slice(0, i), job, ...zeilen.slice(i)];
}
