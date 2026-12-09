// node frontend/src/lib/suchbegriffVorschlag.test.mjs
// Suchbegriffe aus dem Profil ohne Claude (#1369): Vorschlag, Wahl je Begriff, Übernahme erst mit dem Knopf.
import assert from "node:assert/strict";
import { uebernahmeText, uebernehmen, vorschlagVorn, vorschlagZeilen, WAHL, wahlSetzen } from "./suchbegriffVorschlag.js";

// Ohne Profil oder Fehler: keine Zeilen
assert.deepEqual(vorschlagZeilen(null), []);
assert.deepEqual(vorschlagZeilen({ status: "kein_profil", muss: [], plus: [] }), []);

// Vorbelegung wie der Server, doppelte (Groß/klein) nur einmal, Leeres fällt weg
const zeilen = vorschlagZeilen({ status: "ok", muss: ["Konstrukteurin"], plus: ["CAD", "cad", " ", "FEM"] });
assert.deepEqual(zeilen, [
  { begriff: "Konstrukteurin", wahl: "muss" },
  { begriff: "CAD", wahl: "plus" },
  { begriff: "FEM", wahl: "plus" },
]);
assert.deepEqual(WAHL.map((w) => w.id), ["muss", "plus", "weg"]);

// Wahl ändern ist rein
const gewaehlt = wahlSetzen(zeilen, "FEM", "weg");
assert.equal(zeilen[2].wahl, "plus", "die alte Liste bleibt");
assert.equal(gewaehlt[2].wahl, "weg");

// Übernahme: Pflicht nach MUSS, Wunsch nach PLUS, Weglassen ändert nichts, Vorhandenes nicht doppelt, andere Felder bleiben
const vorher = { keywords_muss: [], keywords_plus: ["cad"], regionen: ["Hamburg"] };
const { kriterien, neu } = uebernehmen(vorher, gewaehlt);
assert.deepEqual(kriterien.keywords_muss, ["Konstrukteurin"]);
assert.deepEqual(kriterien.keywords_plus, ["cad"], "CAD stand schon da (andere Schreibweise)");
assert.deepEqual(kriterien.regionen, ["Hamburg"]);
assert.equal(neu, 1);
assert.deepEqual(vorher.keywords_muss, [], "die alten Kriterien bleiben unverändert");

// Texte: Ein- und Mehrzahl, Warnung ohne Pflichtbegriff
assert.match(uebernahmeText(zeilen), /^3 Begriffe ausgewählt\. Erst mit „Übernehmen“/);
assert.match(uebernahmeText([{ begriff: "CAD", wahl: "plus" }]), /^1 Begriff ausgewählt, aber kein Pflichtbegriff/);
assert.doesNotMatch(uebernahmeText([{ begriff: "CAD", wahl: "plus" }], true), /kein Pflichtbegriff/);
assert.match(uebernahmeText([{ begriff: "CAD", wahl: "weg" }]), /nichts übernommen/);

// Vorn steht die Karte nur, solange Pflichtbegriffe fehlen
assert.equal(vorschlagVorn({ status: "ok", hat_pflichtbegriffe: false }), true);
assert.equal(vorschlagVorn({ status: "ok", hat_pflichtbegriffe: true }), false);
assert.equal(vorschlagVorn({ status: "kein_profil" }), false);

console.log("suchbegriffVorschlag: ok");
