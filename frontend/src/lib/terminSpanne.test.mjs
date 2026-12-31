// node frontend/src/lib/terminSpanne.test.mjs — #1496 (Privattermine, mehrtaegige Abwesenheiten)
import assert from "node:assert/strict";
import {
  MAX_TAGE,
  ersterTag,
  istGanztaegig,
  istMehrtaegig,
  letzterTag,
  liegtImBereich,
  spannenPosition,
  tageDesTermins,
  termineNachTag,
  terminZeitText,
} from "./terminSpanne.js";

// Das Ergebnis darf nicht von der Zeitzone des Rechners abhaengen.
const ZONEN = ["Europe/Berlin", "UTC", "America/Los_Angeles", "Pacific/Auckland"];

for (const zone of ZONEN) {
  process.env.TZ = zone;
  const hier = (text) => `${zone}: ${text}`;

  // Ohne Ende: nur der Starttag, mit und ohne Uhrzeit.
  assert.deepEqual(tageDesTermins({ meeting_date: "2026-12-20T14:00" }), ["2026-12-20"], hier("ohne Ende"));
  assert.deepEqual(tageDesTermins({ meeting_date: "2026-12-20" }), ["2026-12-20"], hier("ganztaegig ohne Ende"));
  // Ende am selben Tag.
  assert.deepEqual(tageDesTermins({ meeting_date: "2026-12-20T14:00", meeting_end: "2026-12-20T15:00" }), ["2026-12-20"], hier("selber Tag"));
  // Ende vor Beginn: nur der Starttag.
  assert.deepEqual(tageDesTermins({ meeting_date: "2026-12-20", meeting_end: "2026-12-18" }), ["2026-12-20"], hier("Ende vor Beginn"));
  // Unlesbares Ende: nur der Starttag; unlesbarer Beginn: nichts.
  assert.deepEqual(tageDesTermins({ meeting_date: "2026-12-20", meeting_end: "bald" }), ["2026-12-20"], hier("Ende unlesbar"));
  assert.deepEqual(tageDesTermins({ meeting_date: "irgendwann" }), [], hier("Beginn unlesbar"));
  assert.deepEqual(tageDesTermins({ meeting_date: "2026-02-30" }), [], hier("Beginn ungueltig"));
  assert.deepEqual(tageDesTermins(null), [], hier("kein Termin"));

  // Ganztaegig ueber Tage, Monats- und Jahreswechsel, Grenzen eingeschlossen.
  const urlaub = { meeting_date: "2026-12-28", meeting_end: "2027-01-03" };
  assert.deepEqual(
    tageDesTermins(urlaub),
    ["2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31", "2027-01-01", "2027-01-02", "2027-01-03"],
    hier("Jahreswechsel"),
  );
  assert.deepEqual(
    tageDesTermins({ meeting_date: "2028-02-28", meeting_end: "2028-03-01" }),
    ["2028-02-28", "2028-02-29", "2028-03-01"],
    hier("Schaltjahr/Monatswechsel"),
  );
  assert.deepEqual(
    tageDesTermins({ meeting_date: "2026-03-29T08:00", meeting_end: "2026-03-30T18:00" }),
    ["2026-03-29", "2026-03-30"],
    hier("Zeitumstellung mit Uhrzeit"),
  );
  // Mehrwoechig.
  assert.equal(tageDesTermins({ meeting_date: "2026-07-01", meeting_end: "2026-08-11" }).length, 42, hier("sechs Wochen"));
  // Ende um 00:00 zaehlt den Endtag nicht mit.
  assert.deepEqual(
    tageDesTermins({ meeting_date: "2026-12-20T22:00", meeting_end: "2026-12-21T00:00" }),
    ["2026-12-20"],
    hier("Ende Mitternacht"),
  );
  // Obergrenze.
  assert.equal(tageDesTermins({ meeting_date: "2026-01-01", meeting_end: "2062-01-01" }).length, MAX_TAGE, hier("Obergrenze"));

  // Position im Zeitraum.
  assert.equal(spannenPosition({ meeting_date: "2026-12-20T09:00" }, "2026-12-20"), "einzeln", hier("einzeln"));
  assert.equal(spannenPosition(urlaub, "2026-12-28"), "anfang", hier("anfang"));
  assert.equal(spannenPosition(urlaub, "2027-01-01"), "mitte", hier("mitte"));
  assert.equal(spannenPosition(urlaub, "2027-01-03"), "ende", hier("ende"));
  assert.equal(spannenPosition(urlaub, "2027-01-04"), null, hier("ausserhalb"));
  assert.equal(spannenPosition({ meeting_date: "2026-12-20", meeting_end: "2026-12-21" }, "2026-12-21"), "ende", hier("zwei Tage"));

  // Ganztaegig / mehrtaegig, erster/letzter Tag.
  assert.equal(istGanztaegig({ meeting_date: "2026-12-20" }), true, hier("ganztaegig"));
  assert.equal(istGanztaegig({ meeting_date: "2026-12-20T09:00" }), false, hier("mit Uhrzeit"));
  assert.equal(istGanztaegig({ meeting_date: "" }), false, hier("leer"));
  assert.equal(istMehrtaegig(urlaub), true, hier("mehrtaegig"));
  assert.equal(istMehrtaegig({ meeting_date: "2026-12-20T09:00", meeting_end: "2026-12-20T10:00" }), false, hier("eintaegig"));
  assert.equal(ersterTag(urlaub), "2026-12-28", hier("erster Tag"));
  assert.equal(letzterTag(urlaub), "2027-01-03", hier("letzter Tag"));

  // Bereich: eine Abwesenheit, die vor dem Monat beginnt, gehoert in den Monat.
  assert.equal(liegtImBereich(urlaub, "2027-01-01", "2027-01-31"), true, hier("ragt in den Januar"));
  assert.equal(liegtImBereich(urlaub, "2026-12-01", "2026-12-27"), false, hier("vor dem Beginn"));
  assert.equal(liegtImBereich(urlaub, "2027-01-04", "2027-01-31"), false, hier("nach dem Ende"));

  // Nach Tagen: jeder Tag des Zeitraums, mehrtaegige vorn.
  const kurz = { id: 1, meeting_date: "2026-12-29T08:00" };
  const nachTag = termineNachTag([kurz, { ...urlaub, id: 2 }]);
  assert.equal(Object.keys(nachTag).length, 7, hier("sieben Tage belegt"));
  assert.deepEqual(nachTag["2026-12-29"].map((t) => t.id), [2, 1], hier("mehrtaegig vorn"));
  assert.deepEqual(nachTag["2027-01-03"].map((t) => t.id), [2], hier("letzter Tag"));

  // Lesbare Zeitangabe ohne Verschiebung durch die Zone.
  assert.equal(terminZeitText({ meeting_date: "2026-12-20" }), "20.12.2026", hier("Text ganztaegig"));
  assert.equal(terminZeitText(urlaub), "28.12.2026 – 03.01.2027", hier("Text Urlaub"));
  assert.equal(terminZeitText({ meeting_date: "2026-12-20T14:00", meeting_end: "2026-12-20T15:00" }), "20.12.2026, 14:00 – 15:00", hier("Text Stunde"));
  assert.equal(terminZeitText({ meeting_date: "2026-12-20T14:00" }), "20.12.2026, 14:00", hier("Text ohne Ende"));
  assert.equal(
    terminZeitText({ meeting_date: "2026-12-20T14:00", meeting_end: "2026-12-22T10:00:00" }),
    "20.12.2026, 14:00 – 22.12.2026, 10:00",
    hier("Text ueber Tage"),
  );
  assert.equal(terminZeitText({ meeting_date: "2026-12-20T14:00", meeting_end: "2026-12-19T10:00" }), "20.12.2026, 14:00", hier("Text Ende davor"));
}

console.log("terminSpanne: ok");
