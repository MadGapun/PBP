// node frontend/src/lib/lernBeleg.test.mjs
// #792 Punkt 4: jede gelernte Aussage zeigt Fallzahl, Sicherheit und Belege; zwei Fälle sehen anders aus als dreißig.
import assert from "node:assert/strict";
import { belegKopf, belegZeilen } from "./lernBeleg.js";

const zwei = belegKopf({ belegt_durch_n: 2, konfidenz: 0.17 });
const dreissig = belegKopf({ belegt_durch_n: 30, konfidenz: 0.75 });
assert.equal(zwei.stufe, "duenn");
assert.equal(zwei.stufeText, "Erster Hinweis");
assert.equal(zwei.fallText, "2 Fälle");
assert.equal(zwei.sicherheitProzent, 17);
assert.equal(dreissig.stufe, "stark");
assert.equal(dreissig.stufeText, "Muster");
assert.notEqual(zwei.ton, dreissig.ton, "zwei und dreißig Fälle dürfen nicht gleich aussehen");
assert.equal(belegKopf({ belegt_durch_n: 10, konfidenz: 0.5 }).stufeText, "Tendenz");
assert.equal(belegKopf({ belegt_durch_n: 1 }).fallText, "1 Fall");
// Grenzen wie beim Server (_unsicherheits_praefix: <5, <15)
assert.equal(belegKopf({ belegt_durch_n: 4 }).stufe, "duenn");
assert.equal(belegKopf({ belegt_durch_n: 5 }).stufe, "mittel");
assert.equal(belegKopf({ belegt_durch_n: 14 }).stufe, "mittel");
assert.equal(belegKopf({ belegt_durch_n: 15 }).stufe, "stark");
// ohne Fallzahl: nicht still „stark“, sondern unbekannt (L7)
const ohne = belegKopf({});
assert.equal(ohne.stufe, "unbekannt");
assert.equal(ohne.sicherheitProzent, null);
// observed_count als Rückfall
assert.equal(belegKopf({ observed_count: 7 }).fallText, "7 Fälle");

// Belege: flach und als Tabelle, ohne Unterstriche, mit Komma
assert.deepEqual(
  belegZeilen({ grund: "zu_weit_entfernt", anzahl: 12, gesamt_aussortiert: 40, anteil_prozent: 30.5 }),
  ["Grund: Zu weit entfernt", "Fälle: 12", "Aussortiert insgesamt: 40", "Anteil in %: 30,5"],
);
assert.deepEqual(
  belegZeilen({ kanaele: { portal: { bewerbungen: 5, interviews: 1, quote: 20 }, netzwerk: { bewerbungen: 3, interviews: 2, quote: 66.7 } } }),
  ["Portal: Bewerbungen 5, Gespräche 1, Quote in % 20", "Netzwerk: Bewerbungen 3, Gespräche 2, Quote in % 66,7"],
);
assert.deepEqual(belegZeilen(null), []);
assert.deepEqual(belegZeilen([1, 2]), []);
for (const z of belegZeilen({ ein_schluessel: "noch_ein_wert", liste: ["a", "b"] })) assert.ok(!z.includes("_"), z);

console.log("lernBeleg.test.mjs: alle Prüfungen bestanden");
