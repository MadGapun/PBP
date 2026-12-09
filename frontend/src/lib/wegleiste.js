// Die feste Weg-Leiste (#1171, G85, Baustein 3): was von einer Ansicht aus als Nächstes geht — an EINEM Ort, mit EINEN Wörtern.
//
// Eine Ansicht eines Falls (Stelle, Bewerbung, Kontakt, Firma) trägt oben eine Leiste, die beim Scrollen stehen bleibt:
//
//     ‹ Zurück zu …   |   Stelle · Firma · Kontakte 2 · Dokumente 1 · Termine 1   |   ▸ nächster Schritt ▾
//
// * links der Rückweg (dorthin, woher man kam; sonst die Liste),
// * in der Mitte die anderen Ansichten desselben Falls — nur was es gibt, mit Anzahl; ein Klick öffnet das OBJEKT, bei mehreren
//   steht eine kurze Auswahl,
// * rechts der wahrscheinlichste nächste Schritt (der Hauptknopf) und dahinter die anderen Wege.
//
// Hier steht nur die Rechnung: aus dem Zustand eines Falls die Einträge der Leiste. Gezeichnet wird in
// components/WegLeiste.jsx; was ein Eintrag TUT, hängt die Seite an (`aktion` ist eine Kennung, kein Aufruf). Die Wörter
// sind überall dieselben („Zur Stelle“, „Zur Bewerbung“, „Zur Firma“, „Zum Kontakt“; Frage 8 aus #1171).

import { sprung } from "./firmen.js";
import { zuBewerbung, zuDokument, zuFirma, zuKontakt, zuStelle, zuTermin } from "./wege.js";

/** Die Wörter für die Ziele, einmal. */
export const WEG_WORT = {
  stelle: "Zur Stelle",
  bewerbung: "Zur Bewerbung",
  firma: "Zur Firma",
  kontakt: "Zum Kontakt",
};

function text(wert) {
  return String(wert ?? "").trim();
}

/**
 * Ein Fall in der Mitte der Leiste: `eintraege` sind die Objekte, die es gibt. Mit einem Eintrag öffnet der Klick es, mit
 * mehreren zeigt die Leiste eine kurze Auswahl. Ohne Eintrag gibt es den Fall nicht (und keinen Knopf).
 */
function fall(id, label, eintraege) {
  const liste = (eintraege || []).filter((e) => e && e.ziel);
  if (!liste.length) return null;
  return { id, label, anzahl: liste.length, eintraege: liste };
}

function ziel(z) {
  return z ? { seite: z.seite, intent: z.intent } : null;
}

// ── Der nächste Schritt je Zustand ───────────────────────────────────────────────────────────────────

const NACHFASSEN = new Set(["beworben", "eingangsbestaetigung", "interview_abgeschlossen"]);
const GESPRAECH = new Set(["interview", "zweitgespraech"]);
const ENDE = new Set(["angenommen", "zurueckgezogen", "abgelaufen", "arbeitgeber_ausgefallen"]);

/**
 * Der Hauptknopf einer BEWERBUNG und die Wege dahinter, nach Status (die Tabelle aus #1171). Gibt es keinen sinnvollen
 * nächsten Schritt (die Bewerbung ist zu Ende), ist `haupt` null.
 */
export function bewerbungSchritt({ status, hatLebenslauf = false, hatAnschreiben = false, nachfassenFaellig = false } = {}) {
  const s = text(status);
  const weitere = [];
  let haupt = null;
  if (s === "in_vorbereitung") {
    if (!hatLebenslauf) {
      haupt = { aktion: "lebenslauf", label: "Lebenslauf", mitClaude: true };
      if (!hatAnschreiben) weitere.push({ aktion: "anschreiben", label: "Anschreiben", mitClaude: true });
    } else if (!hatAnschreiben) {
      haupt = { aktion: "anschreiben", label: "Anschreiben", mitClaude: true };
    } else {
      haupt = { aktion: "beworben_eintragen", label: "Als beworben eintragen", mitClaude: false };
    }
  } else if (GESPRAECH.has(s)) {
    haupt = { aktion: "gespraech_vorbereiten", label: "Gespräch vorbereiten", mitClaude: true };
    // #1419 B1.2: üben gehört zum Gespräch dazu - mit Kennung der Bewerbung.
    weitere.push({ aktion: "uebungsgespraech", label: "Übungsgespräch", mitClaude: true });
  } else if (s === "angebot") {
    haupt = { aktion: "angebot_pruefen", label: "Angebot prüfen", mitClaude: true };
  } else if (s === "abgelehnt") {
    haupt = { aktion: "aus_absage_lernen", label: "Aus der Absage lernen", mitClaude: true };
  } else if (NACHFASSEN.has(s) || (nachfassenFaellig && !ENDE.has(s))) {
    haupt = { aktion: "nachfassen", label: "Nachfassen", mitClaude: true };
  }
  // Ist die Bewerbung zu Ende (angenommen, zurückgezogen, abgelaufen, Arbeitgeber ausgefallen), gibt es keinen
  // nächsten Schritt - und die Leiste erfindet keinen.
  return { haupt, weitere };
}

/** Der Hauptknopf einer STELLE. `bewerbungId` gesetzt = es gibt schon eine Bewerbung dazu. */
export function stelleSchritt({ bewerbungId = "", beurteilt = false, hatAnzeige = false } = {}) {
  const weitere = [];
  let haupt;
  if (text(bewerbungId)) {
    haupt = { aktion: "zur_bewerbung", label: WEG_WORT.bewerbung, mitClaude: false };
  } else if (!beurteilt) {
    haupt = { aktion: "bewerten", label: "Stelle bewerten", mitClaude: true };
    weitere.push({ aktion: "bewerbung_anlegen", label: "Bewerbung anlegen", mitClaude: false });
  } else {
    haupt = { aktion: "bewerbung_anlegen", label: "Bewerbung anlegen", mitClaude: false };
  }
  if (hatAnzeige) weitere.push({ aktion: "anzeige_oeffnen", label: "Anzeige öffnen", mitClaude: false });
  return { haupt, weitere };
}

/** Der Hauptknopf eines KONTAKTS: nachfassen, wenn eine laufende Bewerbung dranhängt. */
export function kontaktSchritt({ name = "", laufendeBewerbung = false } = {}) {
  const wer = text(name);
  if (!laufendeBewerbung) return { haupt: null, weitere: [] };
  return {
    haupt: { aktion: "nachfassen_bei", label: wer ? `Nachfassen bei ${wer}` : "Nachfassen", mitClaude: true },
    weitere: [],
  };
}

// ── Die Leisten ──────────────────────────────────────────────────────────────────────────────────────

/**
 * @param {object} p
 * @param {string} p.zurueckLabel  z. B. „Stellen“ (die Liste) oder „Bewerbung: Titel“ (woher man kam)
 * @param {Array}  p.faelle        Ergebnis von `fall()` je Fall
 * @param {object} p.schritt       Ergebnis von `*Schritt()`
 */
function leiste({ art, zurueckLabel, faelle, schritt }) {
  return {
    art,
    zurueck: { label: `Zurück zu ${zurueckLabel}` },
    faelle: faelle.filter(Boolean),
    haupt: schritt?.haupt || null,
    weitere: schritt?.weitere || [],
  };
}

/** Die Leiste einer BEWERBUNG (Timeline). Alles optional; es erscheint, was es gibt. */
export function bewerbungLeiste({
  zurueckLabel = "Bewerbungen", jobHash = "", firma = "", kontakte = [], dokumente = [], termine = [],
  bewerbungId = "", status = "", hatLebenslauf = false, hatAnschreiben = false, nachfassenFaellig = false,
} = {}) {
  const faelle = [
    jobHash ? fall("stelle", "Stelle", [{ label: WEG_WORT.stelle, ziel: ziel(zuStelle(jobHash)) }]) : null,
    text(firma) ? fall("firma", "Firma", [{ label: text(firma), ziel: ziel(zuFirma({ firmaName: firma })) }]) : null,
    fall("kontakte", "Kontakte", (kontakte || []).map((k) => ({
      label: text(k.full_name || k.name) || "Person", ziel: ziel(zuKontakt(k.id || k.contact_id)),
    }))),
    fall("dokumente", "Dokumente", (dokumente || []).map((d) => ({
      label: text(d.filename || d.title) || "Dokument", ziel: ziel(zuDokument(d.id)),
    }))),
    fall("termine", "Termine", (termine || []).map((t) => ({
      label: [text(t.title) || "Termin", text(t.meeting_date).slice(0, 10)].filter(Boolean).join(" · "),
      ziel: ziel(zuTermin({ id: t.id, application_id: bewerbungId })),
    }))),
  ];
  return leiste({
    art: "bewerbung", zurueckLabel, faelle,
    schritt: bewerbungSchritt({ status, hatLebenslauf, hatAnschreiben, nachfassenFaellig }),
  });
}

/** Die Leiste einer STELLE. */
export function stelleLeiste({
  zurueckLabel = "Stellen", firma = "", bewerbungId = "", kontakte = [], beurteilt = false, hatAnzeige = false,
} = {}) {
  const faelle = [
    text(bewerbungId) ? fall("bewerbung", "Bewerbung", [{ label: WEG_WORT.bewerbung, ziel: ziel(zuBewerbung(bewerbungId)) }]) : null,
    text(firma) ? fall("firma", "Firma", [{ label: text(firma), ziel: ziel(zuFirma({ firmaName: firma })) }]) : null,
    fall("kontakte", "Kontakte", (kontakte || []).map((k) => ({
      label: text(k.full_name || k.name) || "Person", ziel: ziel(zuKontakt(k.id || k.contact_id)),
    }))),
  ];
  return leiste({ art: "stelle", zurueckLabel, faelle, schritt: stelleSchritt({ bewerbungId, beurteilt, hatAnzeige }) });
}

/** Die Leiste eines KONTAKTS. `bewerbungen` und `stellen` sind die Verknüpfungen (Kennung und Beschriftung). */
export function kontaktLeiste({
  zurueckLabel = "Kontakte", name = "", firma = "", bewerbungen = [], stellen = [], laufendeBewerbung = false,
} = {}) {
  const faelle = [
    fall("bewerbungen", "Bewerbungen", (bewerbungen || []).map((b) => ({
      label: text(b.label || b.title) || WEG_WORT.bewerbung, ziel: ziel(zuBewerbung(b.id)),
    }))),
    fall("stellen", "Stellen", (stellen || []).map((s) => ({
      label: text(s.label || s.title) || WEG_WORT.stelle, ziel: ziel(zuStelle(s.id || s.hash)),
    }))),
    text(firma) ? fall("firma", "Firma", [{ label: text(firma), ziel: ziel(zuFirma({ firmaName: firma })) }]) : null,
  ];
  return leiste({ art: "kontakt", zurueckLabel, faelle, schritt: kontaktSchritt({ name, laufendeBewerbung }) });
}

/**
 * Die Leiste einer FIRMA (Firmen-Ansicht): was PBP zu ihr weiß — Bewerbungen, Stellen, Kontakte, Dokumente — je ein Klick.
 * Die Einträge stammen aus der Historie der Ansicht (`zeitleiste`), jeder mit dem Sprungziel, das der Server mitliefert;
 * dieselbe Sache zweimal (eine Bewerbung als Vermittler UND als Endkunde) zählt einmal. Die Firma hat keinen Hauptknopf:
 * ihre Pflege („Bearbeiten“, „Als Firma anlegen“) steht im Kopf der Ansicht, und die Leiste erfindet keinen Schritt.
 */
export function firmaLeiste({ zurueckLabel = "Firmen", zeitleiste = [] } = {}) {
  const gruppe = (art, id, label) => {
    const gesehen = new Set();
    const eintraege = [];
    for (const e of zeitleiste || []) {
      if (!e || e.art !== art) continue;
      const s = sprung(e.ziel);
      if (!s || !s.intent) continue;
      const schluessel = `${s.seite}|${JSON.stringify(s.intent)}`;
      if (gesehen.has(schluessel)) continue;
      gesehen.add(schluessel);
      eintraege.push({ label: text(e.titel) || label, ziel: ziel(s) });
    }
    return fall(id, label, eintraege);
  };
  const faelle = [
    gruppe("bewerbung", "bewerbungen", "Bewerbungen"),
    gruppe("stelle", "stellen", "Stellen"),
    gruppe("kontakt", "kontakte", "Kontakte"),
    gruppe("korrespondenz", "dokumente", "Dokumente"),
  ];
  return leiste({ art: "firma", zurueckLabel, faelle, schritt: { haupt: null, weitere: [] } });
}

// ── Dokument, Termin, Aufgabe, Mail (#1262) ───────────────────────────────────────────────────────────
//
// Diese vier hängen an einer Bewerbung (oder an keiner). Ihre Leiste nennt deshalb dieselben drei Fälle — Bewerbung, Stelle,
// Firma —, jeden mit EINEM Klick: von einem Dokument oder einer Aufgabe zur Stelle führt kein Umweg über die Bewerbung mehr.
// Hängt nichts daran, gibt es keinen Fall; bei Dokument und Mail heißt der Hauptknopf dann „Bewerbung zuordnen“.

function bezugFaelle({ bewerbungId = "", bewerbungLabel = "", jobHash = "", firma = "" } = {}) {
  return [
    text(bewerbungId)
      ? fall("bewerbung", "Bewerbung", [{ label: text(bewerbungLabel) || WEG_WORT.bewerbung, ziel: ziel(zuBewerbung(bewerbungId)) }])
      : null,
    text(jobHash) ? fall("stelle", "Stelle", [{ label: WEG_WORT.stelle, ziel: ziel(zuStelle(jobHash)) }]) : null,
    text(firma) ? fall("firma", "Firma", [{ label: text(firma), ziel: ziel(zuFirma({ firmaName: firma })) }]) : null,
  ];
}

const ZUORDNEN = { aktion: "zuordnen", label: "Bewerbung zuordnen", mitClaude: false };
// Was noch analysiert werden will - dieselbe Menge wie der Filter „Nicht analysiert“ der Dokumente-Seite (#492).
const ANALYSE_OFFEN = new Set(["", "nicht_extrahiert", "basis_analysiert", "ausstehend"]);

/** Die Leiste eines DOKUMENTS: ohne Bewerbung ist das Zuordnen der nächste Schritt, sonst das Analysieren (solange es aussteht). */
export function dokumentLeiste({
  zurueckLabel = "Dokumente", bewerbungId = "", bewerbungLabel = "", jobHash = "", firma = "", analyseStatus = "",
} = {}) {
  let haupt = null;
  if (!text(bewerbungId)) haupt = ZUORDNEN;
  else if (ANALYSE_OFFEN.has(text(analyseStatus))) haupt = { aktion: "analysieren", label: "Analysieren", mitClaude: true };
  const weitere = haupt ? [{ aktion: "herunterladen", label: "Herunterladen", mitClaude: false }] : [];
  return leiste({
    art: "dokument", zurueckLabel, faelle: bezugFaelle({ bewerbungId, bewerbungLabel, jobHash, firma }),
    schritt: { haupt, weitere },
  });
}

/** Die Leiste eines TERMINS: die Fälle; der nächste Schritt (Vorbereitung, Nachbereitung) steht in der Bewerbung. */
export function terminLeiste({ zurueckLabel = "Kalender", bewerbungId = "", bewerbungLabel = "", jobHash = "", firma = "" } = {}) {
  return leiste({
    art: "termin", zurueckLabel, faelle: bezugFaelle({ bewerbungId, bewerbungLabel, jobHash, firma }),
    schritt: { haupt: null, weitere: [] },
  });
}

/**
 * Die Leiste einer AUFGABE (auch einer Nachfassung): offen heißt der nächste Schritt „Als erledigt markieren“; hat die Nachfassung
 * einen fertigen Auftrag für Claude, ist das Nachfassen selbst der Hauptknopf und „Erledigt“ steht dahinter. Termine und
 * Vorbereitungen werden nicht hier erledigt (sie gehören zum Termin), und Erledigtes hat keinen nächsten Schritt.
 */
export function aufgabeLeiste({
  zurueckLabel = "Aufgaben", bewerbungId = "", bewerbungLabel = "", jobHash = "", firma = "", herkunft = "todo", status = "offen",
  hatClaudeAuftrag = false,
} = {}) {
  const erledigen = { aktion: "erledigt", label: "Als erledigt markieren", mitClaude: false };
  let haupt = null;
  const weitere = [];
  const offen = !["erledigt", "hinfaellig"].includes(text(status));
  if (offen && (herkunft === "todo" || herkunft === "nachfass")) {
    if (herkunft === "nachfass" && hatClaudeAuftrag) {
      haupt = { aktion: "nachfassen", label: "Nachfassen", mitClaude: true };
      weitere.push(erledigen);
    } else {
      haupt = erledigen;
    }
  }
  return leiste({
    art: "aufgabe", zurueckLabel, faelle: bezugFaelle({ bewerbungId, bewerbungLabel, jobHash, firma }),
    schritt: { haupt, weitere },
  });
}

/** Die Leiste einer MAIL: ohne Bewerbung das Zuordnen; mit Bewerbung und erkanntem Stand dessen Übernahme. */
export function mailLeiste({
  zurueckLabel = "Dokumente", bewerbungId = "", bewerbungLabel = "", jobHash = "", firma = "", erkannterStatus = "",
} = {}) {
  let haupt = null;
  if (!text(bewerbungId)) haupt = ZUORDNEN;
  else if (text(erkannterStatus)) haupt = { aktion: "status_uebernehmen", label: "Erkannten Stand übernehmen", mitClaude: false };
  return leiste({
    art: "mail", zurueckLabel, faelle: bezugFaelle({ bewerbungId, bewerbungLabel, jobHash, firma }),
    schritt: { haupt, weitere: [] },
  });
}

// ── Der Rückweg über mehrere Schritte (#1262) ─────────────────────────────────────────────────────────

/** Wie viele Schritte der Rückweg höchstens trägt; ältere fallen weg (ein Kreis A → B → A … wächst nicht ohne Ende). */
export const RUECKWEG_TIEFE = 8;

function kuerzen(von, rest) {
  if (!von || rest <= 0) return null;
  const davor = kuerzen(von.intent?.von || null, rest - 1);
  const intent = { ...(von.intent || {}) };
  if (davor) intent.von = davor;
  else delete intent.von;
  return { ...von, intent };
}

/**
 * Das `von`, das eine Navigation aus einer Ansicht mitnimmt: die Ansicht selbst (`selbst`) — und darin, woher SIE kam (`von`).
 * Bis 1.9.0-beta.1 merkte der Rückweg einen Schritt (Wegetabelle §5): Stelle → Bewerbung → Dokument, zweimal „Zurück“, und man
 * stand in der Liste statt bei der Stelle. Jetzt trägt jeder Schritt seinen Vorgänger mit, höchstens `RUECKWEG_TIEFE` Schritte.
 */
export function mitHerkunft(selbst, von = null) {
  if (!selbst) return undefined;
  const intent = { ...(selbst.intent || {}) };
  const vorher = kuerzen(von, RUECKWEG_TIEFE - 1);
  if (vorher) intent.von = vorher;
  else delete intent.von;
  return { ...selbst, intent };
}

/** Wie viele Schritte ein Rückweg trägt (für Test und Anzeige). */
export function rueckwegSchritte(von) {
  let n = 0;
  for (let s = von; s; s = s.intent?.von) n += 1;
  return n;
}

/**
 * Wie viele Klicks von der Leiste aus zu einem Fall: 1 mit einem Objekt, 2 mit Auswahl (Fall, dann Eintrag). Der
 * Wächter-Test (#1171, Baustein 6) zählt damit.
 */
export function klicksZu(leisteWert, fallId) {
  const f = (leisteWert?.faelle || []).find((x) => x.id === fallId);
  if (!f) return null;
  return f.anzahl === 1 ? 1 : 2;
}
