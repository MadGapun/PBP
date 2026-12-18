/**
 * Zeitraum eines Termins im Kalender — #1496.
 *
 * Ein Termin hat `meeting_date` (Ortszeit „YYYY-MM-DDTHH:MM“ oder nur
 * „YYYY-MM-DD“ = ganztaegig) und optional `meeting_end` in derselben Form.
 * Ein mehrtaegiger Termin (Urlaub, Abwesenheit) steht im Kalender an JEDEM
 * Tag seines Zeitraums, nicht nur am Starttag.
 *
 * Gerechnet wird nur mit den Datumsteilen des Textes (kein `new Date(text)`):
 * „2026-12-20“ waere sonst UTC-Mitternacht und rutschte westlich von
 * Greenwich auf den Vortag. Framework-frei, damit der Node-Test es prueft.
 */

/** Hoechstens so viele Tage legt ein Termin in den Kalender (Schutz vor Tippfehlern wie 2062). */
export const MAX_TAGE = 400;

const TAG_MUSTER = /^(\d{4})-(\d{2})-(\d{2})/;
const zwei = (n) => String(n).padStart(2, "0");

function tagTeile(text) {
  const m = String(text || "").match(TAG_MUSTER);
  if (!m) return null;
  const jahr = Number(m[1]);
  const monat = Number(m[2]);
  const tag = Number(m[3]);
  const d = new Date(Date.UTC(jahr, monat - 1, tag));
  if (d.getUTCFullYear() !== jahr || d.getUTCMonth() !== monat - 1 || d.getUTCDate() !== tag) return null;
  return d;
}

function schluessel(d) {
  return `${d.getUTCFullYear()}-${zwei(d.getUTCMonth() + 1)}-${zwei(d.getUTCDate())}`;
}

/** Uhrzeit „HH:MM“ aus „YYYY-MM-DDTHH:MM[:SS]“ (auch mit Leerzeichen statt T), sonst "". */
function uhrzeit(text) {
  const m = String(text || "").match(/^\d{4}-\d{2}-\d{2}[T ](\d{2}):(\d{2})/);
  return m ? `${m[1]}:${m[2]}` : "";
}

/** Ganztaegig heisst: der Beginn traegt keine Uhrzeit. */
export function istGanztaegig(m) {
  const text = String(m?.meeting_date || "").trim();
  return Boolean(tagTeile(text)) && !uhrzeit(text);
}

/**
 * Die Tagesschluessel „YYYY-MM-DD“ von Beginn bis Ende, beide eingeschlossen.
 * Ohne lesbares Ende, mit Ende vor dem Beginn: nur der Starttag. Ein Ende um
 * 00:00 an einem spaeteren Tag zaehlt diesen Tag nicht mehr mit (der Termin
 * endet mit dem Vortag). Hoechstens `MAX_TAGE` Tage. Ohne lesbaren Beginn: [].
 */
export function tageDesTermins(m) {
  const start = tagTeile(m?.meeting_date);
  if (!start) return [];
  const startKey = schluessel(start);
  let ende = tagTeile(m?.meeting_end);
  if (!ende || ende < start) return [startKey];
  if (ende > start && uhrzeit(m.meeting_end) === "00:00") {
    ende = new Date(ende.getTime() - 86400000);
  }
  const tage = [];
  const d = new Date(start.getTime());
  while (d <= ende && tage.length < MAX_TAGE) {
    tage.push(schluessel(d));
    d.setUTCDate(d.getUTCDate() + 1);
  }
  return tage;
}

/** Erster und letzter Tag des Zeitraums („YYYY-MM-DD“), oder "". */
export function ersterTag(m) {
  const tage = tageDesTermins(m);
  return tage[0] || "";
}
export function letzterTag(m) {
  const tage = tageDesTermins(m);
  return tage[tage.length - 1] || "";
}

/** Erstreckt sich der Termin ueber mehr als einen Tag? */
export function istMehrtaegig(m) {
  return tageDesTermins(m).length > 1;
}

/**
 * Wo `tagKey` im Zeitraum liegt: "einzeln" (eintaegig), "anfang", "mitte",
 * "ende" — oder null, wenn der Tag nicht dazugehoert.
 */
export function spannenPosition(m, tagKey) {
  const tage = tageDesTermins(m);
  const i = tage.indexOf(tagKey);
  if (i < 0) return null;
  if (tage.length === 1) return "einzeln";
  if (i === 0) return "anfang";
  if (i === tage.length - 1) return "ende";
  return "mitte";
}

/**
 * Termine nach Tagen: { "YYYY-MM-DD": [termin, ...] }. Ein mehrtaegiger
 * Termin steht an jedem seiner Tage. Je Tag stehen mehrtaegige vorn (nach
 * Beginn), damit ihre Balken ueber die Tage auf einer Hoehe bleiben.
 */
export function termineNachTag(termine) {
  const nachTag = {};
  for (const t of termine || []) {
    for (const key of tageDesTermins(t)) {
      (nachTag[key] ||= []).push(t);
    }
  }
  for (const key of Object.keys(nachTag)) {
    nachTag[key].sort((a, b) => {
      const ma = istMehrtaegig(a) ? 0 : 1;
      const mb = istMehrtaegig(b) ? 0 : 1;
      if (ma !== mb) return ma - mb;
      return String(a.meeting_date || "").localeCompare(String(b.meeting_date || ""));
    });
  }
  return nachTag;
}

/** Ueberschneidet sich der Termin mit dem Bereich [vonKey, bisKey] (Tagesschluessel)? */
export function liegtImBereich(m, vonKey, bisKey) {
  const a = ersterTag(m);
  const b = letzterTag(m);
  if (!a) return false;
  return a <= bisKey && b >= vonKey;
}

function datumDe(text) {
  const m = String(text || "").match(TAG_MUSTER);
  return m ? `${m[3]}.${m[2]}.${m[1]}` : "";
}

/**
 * Lesbare Zeitangabe: „20.12.2026“ (ganztaegig), „20.12.2026 – 03.01.2027“
 * (mehrtaegig ganztaegig), „20.12.2026, 14:00 – 15:00“ (am selben Tag),
 * „20.12.2026, 14:00 – 21.12.2026, 10:00“ (ueber Tage).
 */
export function terminZeitText(m) {
  const beginn = m?.meeting_date;
  if (!tagTeile(beginn)) return "";
  const vonTag = datumDe(beginn);
  const vonZeit = uhrzeit(beginn);
  const tage = tageDesTermins(m);
  const bisKey = tage[tage.length - 1];
  const endeLesbar = tagTeile(m?.meeting_end) && tage.length >= 1;
  const bisZeit = endeLesbar ? uhrzeit(m.meeting_end) : "";
  if (!vonZeit) {
    return tage.length > 1 ? `${vonTag} – ${datumDe(bisKey)}` : vonTag;
  }
  const von = `${vonTag}, ${vonZeit}`;
  if (!endeLesbar || String(m.meeting_end).slice(0, 10) < String(beginn).slice(0, 10)) return von;
  if (tage.length === 1) return bisZeit && bisZeit !== vonZeit ? `${von} – ${bisZeit}` : von;
  // Mehrtaegig: endet der Termin um 00:00, gilt der Vortag als letzter Tag
  if (bisZeit === "00:00") return `${von} – ${datumDe(bisKey)}`;
  return `${von} – ${datumDe(m.meeting_end)}${bisZeit ? `, ${bisZeit}` : ""}`;
}
