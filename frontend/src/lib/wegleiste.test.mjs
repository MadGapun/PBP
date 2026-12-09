// node frontend/src/lib/wegleiste.test.mjs
// Die feste Weg-Leiste (#1171, G85, Baustein 3): was von einer Ansicht aus als Nächstes geht.
import assert from "node:assert/strict";
import {
  bewerbungLeiste, bewerbungSchritt, firmaLeiste, klicksZu, kontaktLeiste, kontaktSchritt, stelleLeiste, stelleSchritt, WEG_WORT,
  aufgabeLeiste, dokumentLeiste, mailLeiste, mitHerkunft, RUECKWEG_TIEFE, rueckwegSchritte, terminLeiste,
} from "./wegleiste.js";

const ids = (liste) => liste.map((f) => f.id);

// ── Die Wörter: einmal ────────────────────────────────────────────────────────────────
assert.deepEqual(WEG_WORT, { stelle: "Zur Stelle", bewerbung: "Zur Bewerbung", firma: "Zur Firma", kontakt: "Zum Kontakt" });

// ── Bewerbung: der nächste Schritt je Status ─────────────────────────────────────────
assert.equal(bewerbungSchritt({ status: "in_vorbereitung" }).haupt.aktion, "lebenslauf");
assert.deepEqual(bewerbungSchritt({ status: "in_vorbereitung" }).weitere.map((w) => w.aktion), ["anschreiben"]);
assert.equal(bewerbungSchritt({ status: "in_vorbereitung", hatLebenslauf: true }).haupt.aktion, "anschreiben");
assert.equal(bewerbungSchritt({ status: "in_vorbereitung", hatLebenslauf: true, hatAnschreiben: true }).haupt.aktion, "beworben_eintragen");
assert.equal(bewerbungSchritt({ status: "beworben" }).haupt.aktion, "nachfassen");
assert.equal(bewerbungSchritt({ status: "eingangsbestaetigung" }).haupt.aktion, "nachfassen");
assert.equal(bewerbungSchritt({ status: "interview" }).haupt.aktion, "gespraech_vorbereiten");
assert.equal(bewerbungSchritt({ status: "zweitgespraech" }).haupt.aktion, "gespraech_vorbereiten");
// #1419 B1.2: im Gespräch-Status steht das Übungsgespräch als weiterer Weg, sonst nicht
for (const s of ["interview", "zweitgespraech"]) {
  assert.deepEqual(bewerbungSchritt({ status: s }).weitere.map((w) => [w.aktion, w.mitClaude]), [["uebungsgespraech", true]], s);
}
for (const s of ["beworben", "angebot", "abgelehnt", "interview_abgeschlossen"]) {
  assert.ok(!bewerbungSchritt({ status: s }).weitere.some((w) => w.aktion === "uebungsgespraech"), s);
}
assert.equal(bewerbungSchritt({ status: "angebot" }).haupt.aktion, "angebot_pruefen");
assert.equal(bewerbungSchritt({ status: "abgelehnt" }).haupt.aktion, "aus_absage_lernen");
// ein Gespräch geht vor einer fälligen Nachfassung
assert.equal(bewerbungSchritt({ status: "interview", nachfassenFaellig: true }).haupt.aktion, "gespraech_vorbereiten");
// zu Ende: kein erfundener Schritt
for (const s of ["angenommen", "zurueckgezogen", "abgelaufen", "arbeitgeber_ausgefallen"]) {
  assert.equal(bewerbungSchritt({ status: s, nachfassenFaellig: true }).haupt, null, s);
}
assert.equal(bewerbungSchritt({}).haupt, null);
assert.equal(bewerbungSchritt({ status: "unbekannt" }).haupt, null);
// Unterlagen und Nachfassen sind Aufträge an Claude
assert.equal(bewerbungSchritt({ status: "in_vorbereitung" }).haupt.mitClaude, true);
assert.equal(bewerbungSchritt({ status: "in_vorbereitung", hatLebenslauf: true, hatAnschreiben: true }).haupt.mitClaude, false);

// ── Stelle ────────────────────────────────────────────────────────────────────────────
assert.equal(stelleSchritt({ beurteilt: false }).haupt.aktion, "bewerten");
assert.deepEqual(stelleSchritt({ beurteilt: false }).weitere.map((w) => w.aktion), ["bewerbung_anlegen"]);
assert.equal(stelleSchritt({ beurteilt: true }).haupt.aktion, "bewerbung_anlegen");
assert.equal(stelleSchritt({ beurteilt: true, bewerbungId: "ab12" }).haupt.aktion, "zur_bewerbung");
assert.equal(stelleSchritt({ beurteilt: false, bewerbungId: "ab12" }).haupt.label, "Zur Bewerbung");
assert.deepEqual(stelleSchritt({ beurteilt: true, hatAnzeige: true }).weitere.map((w) => w.aktion), ["anzeige_oeffnen"]);

// ── Kontakt ───────────────────────────────────────────────────────────────────────────
assert.equal(kontaktSchritt({ name: "Erika Beispiel", laufendeBewerbung: true }).haupt.label, "Nachfassen bei Erika Beispiel");
assert.equal(kontaktSchritt({ laufendeBewerbung: true }).haupt.label, "Nachfassen");
assert.equal(kontaktSchritt({ name: "Erika Beispiel" }).haupt, null);

// ── Die Leiste einer Bewerbung: nur, was es gibt, mit Anzahl; ein Klick öffnet das Objekt ──
const b = bewerbungLeiste({
  zurueckLabel: "Bewerbungen", jobHash: "h1", firma: "Beispielwerk GmbH", bewerbungId: "app1", status: "interview",
  kontakte: [{ id: "c1", full_name: "Erika Beispiel" }],
  dokumente: [{ id: "d1", filename: "Lebenslauf.pdf" }, { id: "d2", filename: "Anschreiben.pdf" }],
  termine: [{ id: "t1", title: "Gespräch", meeting_date: "2026-11-03T10:00:00" }],
});
assert.equal(b.art, "bewerbung");
assert.equal(b.zurueck.label, "Zurück zu Bewerbungen");
assert.deepEqual(ids(b.faelle), ["stelle", "firma", "kontakte", "dokumente", "termine"]);
assert.deepEqual(b.faelle.find((f) => f.id === "stelle").eintraege[0].ziel,
  { seite: "stellen", intent: { focus: "job", jobHash: "h1", oeffnen: true } }, "die Stelle wird geöffnet, nicht die Liste");
assert.deepEqual(b.faelle.find((f) => f.id === "kontakte").eintraege[0].ziel,
  { seite: "kontakte", intent: { ansicht: "kontakte", kontaktId: "c1" } });
assert.equal(b.faelle.find((f) => f.id === "dokumente").anzahl, 2);
assert.equal(b.faelle.find((f) => f.id === "termine").eintraege[0].label, "Gespräch · 2026-11-03");
assert.equal(b.haupt.aktion, "gespraech_vorbereiten");
// ein Termin einer Bewerbung öffnet deren Verlauf, nicht den Kalender (wege.js)
assert.equal(b.faelle.find((f) => f.id === "termine").eintraege[0].ziel.seite, "bewerbungen");

// Klicks: 1 mit einem Objekt, 2 mit Auswahl, nichts ohne Fall
assert.equal(klicksZu(b, "stelle"), 1);
assert.equal(klicksZu(b, "kontakte"), 1);
assert.equal(klicksZu(b, "dokumente"), 2);
assert.equal(klicksZu(b, "aufgaben"), null);

// Was es nicht gibt, steht nicht da
const leer = bewerbungLeiste({ status: "beworben" });
assert.deepEqual(leer.faelle, []);
assert.equal(leer.haupt.aktion, "nachfassen");
assert.equal(bewerbungLeiste({ status: "angenommen" }).haupt, null);
// Einträge ohne Kennung gibt es nicht
assert.deepEqual(ids(bewerbungLeiste({ kontakte: [{ full_name: "Ohne Kennung" }] }).faelle), []);

// ── Die Leiste einer Stelle ──────────────────────────────────────────────────────────
const s = stelleLeiste({ zurueckLabel: "Stellen", firma: "Beispielwerk GmbH", beurteilt: true, hatAnzeige: true });
assert.deepEqual(ids(s.faelle), ["firma"]);
assert.equal(s.haupt.aktion, "bewerbung_anlegen");
const sMit = stelleLeiste({ firma: "Beispielwerk GmbH", bewerbungId: "app1", kontakte: [{ id: "c1", full_name: "Erika Beispiel" }] });
assert.deepEqual(ids(sMit.faelle), ["bewerbung", "firma", "kontakte"]);
assert.deepEqual(sMit.faelle[0].eintraege[0].ziel, { seite: "bewerbungen", intent: { applicationId: "app1", focus: "timeline" } });
assert.equal(sMit.haupt.aktion, "zur_bewerbung");

// ── Die Leiste eines Kontakts ────────────────────────────────────────────────────────
const k = kontaktLeiste({
  name: "Erika Beispiel", firma: "Beispielwerk GmbH", laufendeBewerbung: true,
  bewerbungen: [{ id: "app1", label: "Bewerbung: Leiter Fertigung" }], stellen: [{ hash: "h1", label: "Stelle: Leiter Fertigung" }],
});
assert.deepEqual(ids(k.faelle), ["bewerbungen", "stellen", "firma"]);
assert.equal(k.haupt.label, "Nachfassen bei Erika Beispiel");
assert.equal(k.zurueck.label, "Zurück zu Kontakte");

// ── Die Leiste einer Firma: die Einträge der Historie, je ein Klick; kein erfundener Hauptknopf ───────
const fi = firmaLeiste({
  zeitleiste: [
    { art: "bewerbung", titel: "Leiter Fertigung", ziel: { seite: "bewerbungen", bewerbung_id: "app1" } },
    { art: "bewerbung", titel: "Leiter Fertigung (als Vermittler)", ziel: { seite: "bewerbungen", bewerbung_id: "app1" } },
    { art: "bewerbung", titel: "Anlagenplaner", ziel: { seite: "bewerbungen", bewerbung_id: "app2" } },
    { art: "stelle", titel: "Planer (m/w/d)", ziel: { seite: "stellen", job_hash: "h1" } },
    { art: "kontakt", titel: "Erika Beispiel", ziel: { seite: "kontakte", kontakt_id: "c1" } },
    { art: "lebenslauf", titel: "Station im Lebenslauf", ziel: { seite: "profil" } },
    { art: "korrespondenz", titel: "Absage.pdf", ziel: { seite: "dokumente", dokument_id: "d1" } },
    { art: "recherche", titel: "Notiz", ziel: {} },
  ],
});
assert.equal(fi.art, "firma");
assert.equal(fi.zurueck.label, "Zurück zu Firmen");
assert.deepEqual(ids(fi.faelle), ["bewerbungen", "stellen", "kontakte", "dokumente"], "Lebenslauf und Recherche sind keine Fälle");
assert.equal(fi.faelle[0].anzahl, 2, "dieselbe Bewerbung zählt einmal");
assert.deepEqual(fi.faelle[1].eintraege[0].ziel, { seite: "stellen", intent: { focus: "job", jobHash: "h1", oeffnen: true } });
assert.deepEqual(fi.faelle[0].eintraege[0].ziel, { seite: "bewerbungen", intent: { applicationId: "app1", focus: "timeline" } });
assert.equal(fi.haupt, null);
assert.deepEqual(fi.weitere, []);
assert.equal(klicksZu(fi, "stellen"), 1);
assert.equal(klicksZu(fi, "bewerbungen"), 2);
assert.deepEqual(firmaLeiste({ zeitleiste: [] }).faelle, []);
assert.deepEqual(firmaLeiste().faelle, []);
// ein Eintrag ohne Sprungziel ist kein Fall
assert.deepEqual(firmaLeiste({ zeitleiste: [{ art: "bewerbung", titel: "Ohne Ziel", ziel: {} }] }).faelle, []);

// ── #1262: Dokument, Termin, Aufgabe und Mail tragen dieselbe Leiste ───────────────────────────────────
const bezug = { bewerbungId: "app1", bewerbungLabel: "Bewerbung: Disponent", jobHash: "h1", firma: "Muster AG" };
for (const [art, l] of [
  ["dokument", dokumentLeiste({ ...bezug, analyseStatus: "extrahiert" })],
  ["termin", terminLeiste(bezug)],
  ["aufgabe", aufgabeLeiste(bezug)],
  ["mail", mailLeiste(bezug)],
]) {
  assert.equal(l.art, art);
  assert.deepEqual(ids(l.faelle), ["bewerbung", "stelle", "firma"], art);
  // ein Klick zur Stelle — nicht über die Bewerbung
  assert.equal(klicksZu(l, "stelle"), 1, art);
  assert.deepEqual(l.faelle[1].eintraege[0].ziel, { seite: "stellen", intent: { focus: "job", jobHash: "h1", oeffnen: true } }, art);
  assert.deepEqual(l.faelle[0].eintraege[0].ziel, { seite: "bewerbungen", intent: { applicationId: "app1", focus: "timeline" } }, art);
  assert.equal(l.faelle[0].eintraege[0].label, "Bewerbung: Disponent", art);
}
assert.equal(dokumentLeiste().zurueck.label, "Zurück zu Dokumente");
assert.equal(terminLeiste().zurueck.label, "Zurück zu Kalender");
assert.equal(aufgabeLeiste().zurueck.label, "Zurück zu Aufgaben");
// ohne Bezug: keine Fälle, und Dokument und Mail wollen zugeordnet werden
assert.deepEqual(dokumentLeiste().faelle, []);
assert.equal(dokumentLeiste().haupt.aktion, "zuordnen");
assert.equal(mailLeiste().haupt.aktion, "zuordnen");
assert.equal(terminLeiste().haupt, null, "ein Termin erfindet keinen Schritt");
// Dokument: erst analysieren, danach kein erfundener Schritt
assert.equal(dokumentLeiste({ bewerbungId: "app1", analyseStatus: "nicht_extrahiert" }).haupt.aktion, "analysieren");
assert.equal(dokumentLeiste({ bewerbungId: "app1", analyseStatus: "basis_analysiert" }).haupt.mitClaude, true);
assert.equal(dokumentLeiste({ bewerbungId: "app1", analyseStatus: "angewendet" }).haupt, null);
// Mail: mit Bewerbung und erkanntem Stand die Übernahme
assert.equal(mailLeiste({ bewerbungId: "app1", erkannterStatus: "absage" }).haupt.aktion, "status_uebernehmen");
assert.equal(mailLeiste({ bewerbungId: "app1" }).haupt, null);
// Aufgabe: erledigen; Nachfassung mit Auftrag: nachfassen, erledigen dahinter; Termin, Vorbereitung und Erledigtes: nichts
assert.equal(aufgabeLeiste({ herkunft: "todo" }).haupt.aktion, "erledigt");
const nf = aufgabeLeiste({ herkunft: "nachfass", hatClaudeAuftrag: true });
assert.equal(nf.haupt.aktion, "nachfassen");
assert.deepEqual(nf.weitere.map((w) => w.aktion), ["erledigt"]);
assert.equal(aufgabeLeiste({ herkunft: "nachfass" }).haupt.aktion, "erledigt");
assert.equal(aufgabeLeiste({ herkunft: "termin" }).haupt, null);
assert.equal(aufgabeLeiste({ herkunft: "vorbereitung" }).haupt, null);
assert.equal(aufgabeLeiste({ herkunft: "todo", status: "erledigt" }).haupt, null);

// ── #1262: der Rückweg trägt mehrere Schritte ───────────────────────────────────────────
const stelle = { seite: "stellen", intent: { focus: "job", jobHash: "h1", oeffnen: true }, label: "Stelle: Disponent" };
const bew = { seite: "bewerbungen", intent: { applicationId: "app1", focus: "timeline" }, label: "Bewerbung: Disponent" };
// Stelle -> Bewerbung: die Bewerbung kennt die Stelle
const vonStelle = mitHerkunft(stelle, null);
assert.deepEqual(vonStelle, stelle);
assert.equal("von" in vonStelle.intent, false);
// Bewerbung (kam von der Stelle) -> Dokument: das Dokument kennt die Bewerbung, die Bewerbung die Stelle
const vonBew = mitHerkunft(bew, vonStelle);
assert.equal(vonBew.label, "Bewerbung: Disponent");
assert.equal(vonBew.intent.von.label, "Stelle: Disponent");
assert.equal(rueckwegSchritte(vonBew), 2);
// der Ausgangswert bleibt unberührt
assert.equal("von" in bew.intent, false);
// ein Kreis wächst nicht ohne Ende
let kette = null;
for (let i = 0; i < 30; i += 1) kette = mitHerkunft(i % 2 ? stelle : bew, kette);
assert.equal(rueckwegSchritte(kette), RUECKWEG_TIEFE);
assert.equal(mitHerkunft(null, vonStelle), undefined);

console.log("wegleiste.test.mjs: ok");
