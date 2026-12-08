// node frontend/src/lib/schrittLeiste.test.mjs
// #1365: die Schritt-Leiste zeichnet nur, was die gemeinsame Führung (#1364) sagt.
import assert from "node:assert/strict";
import { punktZiel, schrittLeisteModell, wegAusfuehrung } from "./schrittLeiste.js";

const kette = [
  { id: "einrichten", name: "Einrichten", zustand: "erledigt", text: "Profil, Suchbegriffe und Quellen stehen", ziel: "profil" },
  { id: "suchen", name: "Suchen", zustand: "erledigt", text: "Heute gesucht", ziel: "stellen" },
  { id: "sichten", name: "Sichten", zustand: "aktuell", text: "3 Stellen noch nicht angesehen", ziel: "stellen",
    intent: { pruefstand: "ungeprueft" } },
  { id: "bewerten", name: "Bewerten", zustand: "offen", text: "Nichts offen", ziel: "stellen" },
  { id: "bewerben", name: "Bewerben", zustand: "offen", text: "Nichts offen", ziel: "stellen" },
  { id: "nachfassen", name: "Nachfassen", zustand: "erledigt", text: "Nichts fällig", ziel: "bewerbungen" },
];
const SICHTEN = {
  stage: "sichten", headline: "3 Stellen warten auf deine Entscheidung.", begruendung: "3 neu seit gestern.", kette,
  wege: [
    { art: "seite", weg: "selbst", label: "Liste öffnen", ziel: "stellen", intent: { pruefstand: "ungeprueft" } },
    { art: "prompt", weg: "claude", label: "Mit Claude sichten", prompt: "/stellen_abgleich" },
  ],
};

// 1. Punkte, Zustand mit Zeichen UND Text (nicht nur Farbe), aktueller Punkt
const m = schrittLeisteModell(SICHTEN);
assert.deepEqual(m.punkte.map((p) => p.name), ["Einrichten", "Suchen", "Sichten", "Bewerten", "Bewerben", "Nachfassen"]);
assert.equal(m.aktuell.id, "sichten");
assert.deepEqual(m.punkte.map((p) => p.zeichen), ["✓", "✓", "●", "○", "○", "✓"]);
assert.match(m.punkte[2].etikett, /^Sichten: jetzt dran — 3 Stellen/);
assert.match(m.punkte[0].etikett, /erledigt/);

// 2. Hauptknopf = erster Weg, zweiter Weg daneben
assert.equal(m.haupt.label, "Liste öffnen");
assert.equal(m.neben.label, "Mit Claude sichten");
assert.equal(m.begruendung, "3 neu seit gestern.");

// 3. Ohne Claude: nur der eigene Weg
const ohne = schrittLeisteModell(SICHTEN, { claudeVerbunden: false });
assert.equal(ohne.haupt.label, "Liste öffnen");
assert.equal(ohne.neben, null);
// unbekannt (null) ist nicht "nicht eingerichtet": beide Wege bleiben
assert.equal(schrittLeisteModell(SICHTEN, { claudeVerbunden: null }).neben.label, "Mit Claude sichten");

// 4. Stufe mit Claude als Hauptweg (Ersterfassung): ohne Claude rückt der eigene Weg nach vorn
const onboarding = { stage: "onboarding", kette, wege: [
  { art: "prompt", weg: "claude", label: "Profil mit Claude anlegen", prompt: "/ersterfassung" },
  { art: "seite", weg: "selbst", label: "Profil selbst anlegen", ziel: "profil" }] };
assert.equal(schrittLeisteModell(onboarding, { claudeVerbunden: false }).haupt.label, "Profil selbst anlegen");

// 5. Ein Prompt ohne Text ist kein Knopf
const leer = { stage: "browser_quellen", kette, wege: [
  { art: "prompt", weg: "claude", label: "Browser-Quellen mit Claude durchsuchen", prompt: "" },
  { art: "browser_ueberspringen", weg: "selbst", label: "Heute überspringen" }] };
assert.equal(schrittLeisteModell(leer).haupt.art, "browser_ueberspringen");

// 6. Ohne Führung keine Leiste
assert.equal(schrittLeisteModell(null), null);
assert.equal(schrittLeisteModell({ stage: "sichten" }), null);

// 7. Ausführung und Ziel eines Punkts
assert.deepEqual(wegAusfuehrung(SICHTEN.wege[0]), { tun: "seite", seite: "stellen", intent: { pruefstand: "ungeprueft" } });
assert.deepEqual(wegAusfuehrung(SICHTEN.wege[1]), { tun: "prompt", prompt: "/stellen_abgleich" });
assert.deepEqual(wegAusfuehrung({ art: "jobsuche", label: "x" }), { tun: "jobsuche" });
assert.deepEqual(wegAusfuehrung({ art: "browser_ueberspringen", label: "x" }), { tun: "browser_ueberspringen" });
assert.equal(wegAusfuehrung({ art: "prompt", prompt: "" }), null);
assert.deepEqual(punktZiel(m.punkte[2]), { seite: "stellen", intent: { pruefstand: "ungeprueft" } });
assert.deepEqual(punktZiel(m.punkte[5]), { seite: "bewerbungen", intent: null });

console.log("schrittLeiste: ok");

// 8. #1368 E7: Anschluss erst nach der letzten ungesichteten Stelle
import { anschlussNachSichten } from "./schrittLeiste.js";
assert.equal(anschlussNachSichten({ headline: "x", fakten: { ungesichtet: 2 } }), "");
assert.equal(anschlussNachSichten({ stage: "bewerben", headline: "1 Stelle passt und hat noch keine Bewerbung.",
  fakten: { ungesichtet: 0 } }), "Alle neuen Stellen sind angesehen. Nächster Schritt: 1 Stelle passt und hat noch keine Bewerbung.");
assert.equal(anschlussNachSichten(null), "");
assert.equal(anschlussNachSichten({ headline: "x" }), "");      // unbekannt ist nicht null
console.log("schrittLeiste E7: ok");
