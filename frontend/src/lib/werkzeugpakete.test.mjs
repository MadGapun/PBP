// node --test frontend/src/lib/werkzeugpakete.test.mjs
// G167 (#1456) und H51 (#1457): die Karte „Wie viel Claude sehen soll“ liest die Antwort, leitet die Voreinstellung ab
// und liest den Link aus dem Chat. Ein Link schaltet nie selbst.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import {
  anteilText, bestaetigungsText, brauchtBestaetigung, einstellungLink, einstellungLinkLesen, einstellungZielLesen,
  GRUNDPAKET, KOSTEN_HINWEIS, NICHT_GEMESSEN, PAKET_IDS, paketeLesen, paketHinweis, paketUmschalten, voreinstellungAus,
} from "./werkzeugpakete.js";
import { hinweisFuer } from "./hinweisZone.js";
import { parseHashZiel, sprungAusHash } from "../utils.js";

const HIER = dirname(fileURLToPath(import.meta.url));
const WURZEL = join(HIER, "..", "..", "..");

// Eine Antwort in der Form des Vertrags. Die Zahlen sind bewusst krumm: die Karte darf keine eigene Zahl kennen.
function antwort(ueber = {}) {
  return {
    pakete: PAKET_IDS.map((id, i) => ({
      id, name: `Name ${id}`, beschreibung: `Satz ${id}.`, an: true, abschaltbar: id !== "grund",
      werkzeuge: 3 + i, zeichen: 1000 + i, anteil: 7 + i,
    })),
    voreinstellung: "alles",
    voreinstellungen: [
      { id: "sparsam", name: "Sparsam", waehlbar: true, anteil: 13 },
      { id: "schritt", name: "Passend zum Schritt", waehlbar: false, grund_nicht_waehlbar: "Kommt später." },
      { id: "alles", name: "Alles", waehlbar: true, anteil: 100 },
      { id: "eigene", name: "Eigene Auswahl", waehlbar: true },
    ],
    grundlast: { zeichen_an: 9999, zeichen_alle: 9999, anteil_an: 100, gemessen: true },
    wirkung: "Wirkt im nächsten Gespräch.",
    hinweis_nach_update: true,
    ...ueber,
  };
}

test("Anteile kommen aus der Antwort, keine fest getippte Zahl", () => {
  const d = paketeLesen(antwort());
  assert.deepEqual(d.pakete.map((p) => p.id), PAKET_IDS);
  assert.deepEqual(d.pakete.map((p) => p.anteil), [7, 8, 9, 10, 11, 12, 13, 14]);
  assert.equal(d.pakete[0].anteilText, "7 %");
  // andere Zahlen in der Antwort -> andere Anzeige: nichts ist im Code hinterlegt
  const d2 = paketeLesen(antwort({ pakete: antwort().pakete.map((p) => ({ ...p, anteil: 42 })) }));
  assert.ok(d2.pakete.every((p) => p.anteilText === "42 %"));
  assert.equal(d.voreinstellungen.find((v) => v.id === "sparsam").anteilText, "13 %");
  assert.equal(d.anteilAn, 100);
});

test("Quelltext der Karte enthält keine fest getippten Messzahlen", () => {
  for (const datei of ["frontend/src/lib/werkzeugpakete.js", "frontend/src/components/WerkzeugpaketeKarte.jsx"]) {
    const text = readFileSync(join(WURZEL, datei), "utf-8");
    // die Zahlen aus #1453 (Grundlast 1.8.14, Grundpaket) dürfen nirgends stehen
    for (const zahl of ["252358", "252.358", "27045", "27.045", "11 %", "11%"]) {
      assert.ok(!text.includes(zahl), `${datei} enthält ${zahl}`);
    }
  }
});

test("null heißt „nicht gemessen“ — nie 0, nie eine Schätzung", () => {
  const roh = antwort({ pakete: antwort().pakete.map((p) => ({ ...p, zeichen: null, anteil: null })) });
  const d = paketeLesen(roh);
  assert.ok(d.pakete.every((p) => p.anteil === null && p.anteilText === NICHT_GEMESSEN));
  // gemessen: false macht auch eine mitgelieferte Zahl zu „nicht gemessen“
  const d2 = paketeLesen(antwort({ grundlast: { gemessen: false, anteil_an: 55 } }));
  assert.ok(d2.pakete.every((p) => p.anteilText === NICHT_GEMESSEN));
  assert.equal(d2.anteilAn, null);
  assert.equal(d2.gemessen, false);
  assert.equal(anteilText(0), "0 %", "gemessene 0 bleibt 0");
  assert.equal(anteilText(undefined), NICHT_GEMESSEN);
  assert.equal(anteilText(Number.NaN), NICHT_GEMESSEN);
});

test("Grundpaket ist immer an und nie abschaltbar", () => {
  const roh = antwort();
  roh.pakete[0] = { ...roh.pakete[0], an: false, abschaltbar: true };
  const g = paketeLesen(roh).pakete.find((p) => p.id === GRUNDPAKET);
  assert.equal(g.an, true);
  assert.equal(g.abschaltbar, false);
});

test("Passend zum Schritt ist ausgegraut, mit Satz aus der Antwort", () => {
  const v = paketeLesen(antwort()).voreinstellungen.find((x) => x.id === "schritt");
  assert.equal(v.waehlbar, false);
  assert.equal(v.grundNichtWaehlbar, "Kommt später.");
  assert.equal(v.anteilText, "", "nicht Wählbares zeigt keinen Anteil");
});

test("Voreinstellung aus der Paketliste", () => {
  assert.equal(voreinstellungAus(["grund"]), "sparsam");
  assert.equal(voreinstellungAus([]), "sparsam");
  assert.equal(voreinstellungAus(PAKET_IDS), "alles");
  assert.equal(voreinstellungAus(["grund", "suchen"]), "eigene");
  assert.equal(voreinstellungAus(PAKET_IDS.slice(0, 7)), "eigene");
});

test("Umschalten: Grundpaket bleibt, Reihenfolge fest", () => {
  assert.deepEqual(paketUmschalten(["grund"], "suchen", true), ["grund", "suchen"]);
  assert.deepEqual(paketUmschalten(["suchen", "grund", "bewerben"], "suchen", false), ["grund", "bewerben"]);
  assert.deepEqual(paketUmschalten(["grund", "suchen"], "grund", false), ["grund", "suchen"], "Grundpaket lässt sich nicht abschalten");
  assert.deepEqual(paketUmschalten([], "system", true), ["grund", "system"]);
});

test("Bestätigung: bei „Alles“ und immer nach einem Link, sonst nicht", () => {
  assert.equal(brauchtBestaetigung({ ziel: "alles" }), true);
  assert.equal(brauchtBestaetigung({ ziel: "sparsam" }), false);
  assert.equal(brauchtBestaetigung({}), false, "ein Paket an oder aus braucht keinen Dialog");
  assert.equal(brauchtBestaetigung({ ziel: "sparsam", ausLink: true }), true);
  const text = bestaetigungsText("Wirkt sofort.");
  assert.ok(text.startsWith(KOSTEN_HINWEIS));
  assert.ok(text.endsWith("Wirkt sofort."));
});

test("Kostenhinweis: zwei Sätze, keine Beträge", () => {
  assert.equal(KOSTEN_HINWEIS.split(/(?<=\.)\s/).length, 2);
  assert.ok(!/€|euro|token|\d/i.test(KOSTEN_HINWEIS));
});

test("Link-Leser: dieselben Beispiele wie der Python-Bau", () => {
  const faelle = JSON.parse(readFileSync(join(WURZEL, "tests", "fixtures", "einstellung_links.json"), "utf-8"));
  assert.ok(faelle.length >= 8);
  for (const { eingabe, link } of faelle) {
    const ziel = einstellungLinkLesen(link);
    assert.ok(ziel, `nicht gelesen: ${link}`);
    assert.equal(ziel.tab, "claude");
    assert.equal(ziel.ausLink, true);
    if (eingabe.paket) assert.equal(ziel.paket, eingabe.paket, link);
    if (eingabe.ki) assert.equal(ziel.ki, eingabe.ki, link);
    // auch als ganzer Link mit Rechner und Port
    assert.deepEqual(einstellungLinkLesen(`http://localhost:8123/${link}`), ziel);
    // und über die gemeinsame Hash-Logik des Dashboards
    const z = parseHashZiel(link);
    assert.equal(z.page, "einstellungen");
    assert.deepEqual(sprungAusHash(z), ziel);
    // der Bau im Dashboard ergibt dieselbe Form
    assert.equal(einstellungLink(eingabe), link.slice(link.indexOf("#")));
  }
});

test("Ein Link schaltet nie selbst: er trägt nur Ziel und Hervorhebung", () => {
  const ziel = sprungAusHash(parseHashZiel("#einstellungen/claude?paket=bewerben"));
  assert.deepEqual(Object.keys(ziel).sort(), ["ausLink", "paket", "tab"]);
  for (const verboten of ["voreinstellung", "pakete", "an", "bestaetigt", "aktion"]) {
    assert.ok(!(verboten in ziel), verboten);
  }
  // Versuche, über den Link etwas zu setzen, werden nicht übernommen
  const z2 = einstellungZielLesen("claude?paket=bewerben&voreinstellung=alles&an=1&bestaetigt=true");
  assert.deepEqual(z2, { tab: "claude", ausLink: true, paket: "bewerben" });
});

test("Link-Leser: Unbekanntes wird nicht übernommen", () => {
  assert.equal(einstellungZielLesen(""), null);
  assert.equal(einstellungZielLesen("gibtsnicht?paket=bewerben"), null);
  assert.deepEqual(einstellungZielLesen("claude?paket=erfunden"), { tab: "claude" });
  assert.deepEqual(einstellungZielLesen("claude?ki=<script>"), { tab: "claude" });
  assert.deepEqual(einstellungZielLesen("updates"), { tab: "updates" });
  assert.deepEqual(einstellungZielLesen("claude"), { tab: "claude" }, "ein bloßer Reiter-Link fragt nicht");
  assert.deepEqual(einstellungZielLesen("updates?paket=bewerben"), { tab: "updates" }, "Pakete nur im Reiter Claude");
  assert.equal(einstellungLinkLesen("#stellen/claude?paket=bewerben"), null);
  // `#einstellungen` ohne Reiter bleibt der bisherige Weg (kein Sprung)
  assert.equal(sprungAusHash(parseHashZiel("#einstellungen")), null);
});

test("Hinweis nach dem Update: nur mit hinweis_nach_update, und nur wenn wirklich alles an ist", () => {
  assert.equal(paketHinweis(null), null);
  assert.equal(paketHinweis(antwort({ hinweis_nach_update: false })), null);
  assert.equal(paketHinweis(antwort({ voreinstellung: "sparsam" })), null);
  const h = paketHinweis(antwort());
  assert.equal(h.id, "pakete_neu");
  assert.match(h.text, /alles eingeschaltet wie bisher/);
  assert.deepEqual(h.aktionen.map((a) => a.art), ["navigieren", "pakete-hinweis-weg"]);
  assert.equal(h.aktionen[0].tab, "claude");
});

test("Hinweiszone: der Paket-Hinweis steht hinter Verbindung, Quellen und Update", () => {
  const basis = { seite: "dashboard", verbunden: true, hatProfil: true, quellenAktiv: 3, pakete: antwort() };
  assert.equal(hinweisFuer(basis).id, "pakete_neu");
  assert.equal(hinweisFuer({ ...basis, verbunden: false }).id, "verbindung");
  assert.equal(hinweisFuer({ ...basis, quellenAktiv: 0 }).id, "quellen");
  assert.equal(hinweisFuer({ ...basis, updateBekannt: { version: "9.9.9", url: "x" } }).id, "update");
  assert.equal(hinweisFuer({ ...basis, pakete: null }), null, "ohne Antwort (älterer Server) kein Hinweis");
  assert.equal(hinweisFuer({ ...basis, seite: "stellen" }), null, "nur auf dem Dashboard");
});
