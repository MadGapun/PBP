// #1033: Regeln fuer den Jobsuche-Hinweis in der Navigation. Framework-frei:
//   node src/lib/jobsucheHinweis.test.mjs
import { aufraeumenText, nachgeladenText, jobsucheHinweis, volltextText } from "./jobsucheHinweis.js";

let failed = 0;
function check(name, actual, expected) {
  const ok = actual === expected;
  if (!ok) {
    failed++;
    console.error(`  FAIL  ${name}: erwartet ${JSON.stringify(expected)}, war ${JSON.stringify(actual)}`);
  } else {
    console.log(`  ok    ${name}`);
  }
}

// Der gemeldete Fall: 105 gefunden, 88 aktiv, eine Quelle im Timeout.
const bericht = jobsucheHinweis({
  vorhanden: true, ergebnis: "fertig", neue_stellen: 105, neu_aktiv: 88,
  quellen: { ok: 12, timeout: 1, fehler: 0, uebersprungen: 2 },
});
check("Anzahl steht im Text", bericht.text, "Fertig — 105 neue Stellen");
check("ein Timeout faerbt nicht als Warnung", bericht.ton, "ok");
check("Tooltip nennt aktiv und ausgeblendet",
  bericht.titel.includes("88 davon in der Liste, 17 sofort ausgeblendet"), true);
check("Tooltip nennt den Timeout", bericht.titel.includes("1 im Timeout"), true);

const eine = jobsucheHinweis({ vorhanden: true, ergebnis: "fertig", neue_stellen: 1, neu_aktiv: 1 });
check("Einzahl", eine.text, "Fertig — 1 neue Stelle");

const leer = jobsucheHinweis({ vorhanden: true, ergebnis: "fertig", neue_stellen: 0, neu_aktiv: 0 });
check("ohne Funde: benannt", leer.text, "Fertig — keine neuen Stellen");

const fehler = jobsucheHinweis({
  vorhanden: true, ergebnis: "fehlgeschlagen", neue_stellen: null, meldung: "Verbindung weg",
});
check("fehlgeschlagen ist keine Null", fehler.text, "Jobsuche fehlgeschlagen");
check("fehlgeschlagen hat eigenen Ton", fehler.ton, "fehler");
check("fehlgeschlagen nennt die Meldung", fehler.titel, "Verbindung weg");

const ohne = jobsucheHinweis({ vorhanden: true, ergebnis: "nicht_gestartet", neue_stellen: null });
check("nicht gestartet wird benannt", ohne.text, "Jobsuche nicht gestartet");

const unbekannt = jobsucheHinweis({ vorhanden: true, ergebnis: "fertig", neue_stellen: null });
check("unbekannte Zahl ist nicht 0", unbekannt.text.includes("0"), false);

check("kein Lauf -> nichts", jobsucheHinweis({ vorhanden: false }), null);

// #1049: Browser-Quellen stehen getrennt da.
const browser = jobsucheHinweis({
  vorhanden: true, ergebnis: "fertig", neue_stellen: 4, neu_aktiv: 4,
  quellen: { ok: 14, timeout: 0, fehler: 0, uebersprungen: 0, nur_browser: 6 },
});
check("Browser-Quellen im Tooltip",
  browser.titel.includes("6 übersprungen, nur über den Browser erreichbar"), true);
check("14 ok bleibt daneben stehen", browser.titel.includes("14 Quellen ok"), true);

const ohneBrowser = jobsucheHinweis({
  vorhanden: true, ergebnis: "fertig", neue_stellen: 0, neu_aktiv: 0,
  quellen: { ok: 3 },
});
check("ohne Browser-Quellen kein Satz dazu",
  ohneBrowser.titel.includes("Browser"), false);

// C97 (#1087 C8): die erste Liste sagt, was ihr noch fehlt.
{
  const h = jobsucheHinweis({ vorhanden: true, ergebnis: "fertig", neue_stellen: 44, neu_aktiv: 44, ohne_volltext: 32, quellen: { ok: 3 } });
  check("Volltext im sichtbaren Text", h.text, "Fertig — 44 neue Stellen, 32 ohne Volltext");
  check("Volltext im Titel", h.titel.includes("32 von 44 ohne Volltext — PBP lädt ihn nach"), true);
  check("ohne Luecke kein Zusatz", jobsucheHinweis({ vorhanden: true, ergebnis: "fertig", neue_stellen: 5, ohne_volltext: 0, quellen: {} }).text, "Fertig — 5 neue Stellen");
  check("Text ohne Gesamtzahl", volltextText(3), "3 ohne Volltext — PBP lädt ihn nach, die Bewertung folgt");
}

// #1092 AK 6: die Zahl der KI-Aussortierung steht im Hinweis, mit Weg zurück.
{
  const h = jobsucheHinweis({ vorhanden: true, ergebnis: "fertig", neue_stellen: 4,
    neu_aktiv: 4, auto_aussortiert: 2, quellen: {} });
  check("KI-Aussortierung im Text", h.text.includes("2 aussortiert"), true);
  check("Weg zurück im Titel", h.titel.includes("Stellen › Aussortiert"), true);
  const ohne = jobsucheHinweis({ vorhanden: true, ergebnis: "fertig", neue_stellen: 0,
    auto_aussortiert: 1, quellen: {} });
  check("auch ohne neue Stellen", ohne.text.includes("1 aussortiert"), true);
  const nichts = jobsucheHinweis({ vorhanden: true, ergebnis: "fertig", neue_stellen: 3,
    neu_aktiv: 3, quellen: {} });
  check("ohne Aussortierung kein Zusatz", nichts.text.includes("aussortiert"), false);
}

// #1096/#906: Stellenart ohne laufende Quelle steht im Hinweis
const ohneQuelle = jobsucheHinweis({ vorhanden: true, ergebnis: "fertig", neue_stellen: 3,
  quellen: { ok: 2 }, stellentyp_ohne_quelle: ["freelance"] });
check("Stellenart ohne Quelle genannt", ohneQuelle.titel.includes("für freelance lief keine Quelle"), true);
const ohneQuelle0 = jobsucheHinweis({ vorhanden: true, ergebnis: "fertig", neue_stellen: 0,
  quellen: {}, stellentyp_ohne_quelle: ["freelance"] });
check("auch ohne Funde genannt", ohneQuelle0.titel.includes("freelance"), true);

// #1038 Punkt 4: was nach der Suche nachgeladen wurde
check("nachgeladen genannt", nachgeladenText({ geholt: 12, fehlgeschlagen: 1, offen: 3 }),
  "12 Anzeigentexte nachgeladen, 3 weitere holt die nächste Prüfung nach");
check("einer", nachgeladenText({ geholt: 1, offen: 0 }), "1 Anzeigentext nachgeladen");
check("nichts gelaufen", nachgeladenText(null), "");
const mitNach = jobsucheHinweis({ vorhanden: true, ergebnis: "fertig", neue_stellen: 20,
  quellen: {}, nachgeladen: { geholt: 7, offen: 0 } });
check("im Tooltip", mitNach.titel.includes("7 Anzeigentexte nachgeladen"), true);

// #1119: die Aufräum-Regeln nach dem Lauf
check("Vorschau genannt", aufraeumenText({ aufraeumen_vorgeschlagen: 5 }).startsWith("5 zum Aussortieren vorgeschlagen"), true);
check("angewendet genannt", aufraeumenText({ aufraeumen_vorgeschlagen: 0, aufraeumen_aussortiert: 3 }).startsWith("3 nach den Aufräum-Regeln aussortiert"), true);
check("nichts vorgeschlagen", aufraeumenText({ aufraeumen_vorgeschlagen: 0 }), "");
check("Altlauf ohne Feld", aufraeumenText({}), "");
const mitAuf = jobsucheHinweis({ vorhanden: true, ergebnis: "fertig", neue_stellen: 9,
  quellen: {}, aufraeumen_vorgeschlagen: 4 });
check("im Tooltip", mitAuf.titel.includes("4 zum Aussortieren vorgeschlagen"), true);
const mitAuf0 = jobsucheHinweis({ vorhanden: true, ergebnis: "fertig", neue_stellen: 0,
  quellen: {}, aufraeumen_vorgeschlagen: 2 });
check("auch ohne neue Stellen", mitAuf0.titel.includes("2 zum Aussortieren vorgeschlagen"), true);

if (failed) {
  console.error(`\n${failed} Fall/Faelle fehlgeschlagen`);
  process.exit(1);
}
console.log("\nalle Faelle ok");

