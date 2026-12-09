// node frontend/src/lib/profilLuecken.test.mjs
// #1369: die Profilseite nennt, was fehlt, und wohin ein Klick führt.
import assert from "node:assert/strict";
import { profilLuecken } from "./profilLuecken.js";

const l = profilLuecken(["Adresse", "Skills", "Job-Praeferenzen", "Projekte (STAR)"]);
// erst, was die Suche braucht
assert.deepEqual(l.map((x) => x.name), ["Skills", "Job-Praeferenzen", "Adresse", "Projekte (STAR)"]);
assert.deepEqual(l.map((x) => x.fuerSuche), [true, true, false, false]);
assert.equal(l[0].anker, "profil-skills");
assert.equal(l[1].seite, "suche");
assert.match(l[1].text, /Präferenzen/);           // sichtbar mit echtem Umlaut
assert.equal(l[3].anker, "profil-erfahrung");

// ein unbekannter Name bleibt sichtbar
const u = profilLuecken(["Neuer Bereich"]);
assert.deepEqual(u, [{ name: "Neuer Bereich", text: "Neuer Bereich", anker: null, seite: null, fuerSuche: false }]);

assert.deepEqual(profilLuecken(undefined), []);
console.log("profilLuecken: ok");
