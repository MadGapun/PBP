// G62 (#1087 C2): eine Kernaussage und ein Grund je Karte.
import { hauptAktion, kartenFakten, kartenGrund, kartenSatz, kernaussage } from "./stellenKarte.js";

let fehler = 0;
function check(name, ist, soll) {
  const ok = JSON.stringify(ist) === JSON.stringify(soll);
  if (!ok) { fehler += 1; console.error(`FEHLER ${name}: ${JSON.stringify(ist)} != ${JSON.stringify(soll)}`); }
}

const text = "x".repeat(80);
const urteil = { description: text, pruefstand: { art: "beurteilt", text: "gelesen" }, analyse: { urteil: "BEDINGT" } };
check("Urteil ist Kernaussage", kernaussage(urteil).text, "Bedingt");
check("Urteil ist klickbar", kernaussage(urteil).urteil, true);
check("Urteil-Ton", kernaussage(urteil).ton, "amber");
const ueberholt = { ...urteil, pruefstand: { art: "beurteilt", ueberholt: true } };
check("ueberholt benannt", kernaussage(ueberholt).text, "Bedingt ⚠ überholt");
check("ueberholt als Grund", kartenGrund(ueberholt), "Die Bewertung ist älter als Profil oder Anzeige");

const daumen = { description: text, fach_daumen: { richtung: "hoch", farbe: "belegt" } };
check("ohne Urteil der Daumen", kernaussage(daumen).text, "passt fachlich gut");
check("Daumen nicht klickbar", kernaussage(daumen).urteil, false);
check("angesehen im Titel", kernaussage({ ...daumen, pruefstand: { art: "gesichtet" } }).titel.includes("angesehen"), true);
check("ohne alles", kernaussage({}).text, "Fachlich noch nicht eingeordnet");

check("ohne Beschreibung zuerst", kartenGrund({ description: "", muss_tor: {} }), "Ohne Beschreibung — noch nicht bewertet");
check("mit Punkten unsicher", kartenGrund({ description: "", score: 3 }), "Beschreibung fehlt — Punkte unsicher");
check("Pflichtbegriff", kartenGrund({ description: text, muss_tor: { text: "x" } }), "Keiner deiner Pflichtbegriffe kommt vor");
check("ungepruefte Angaben", kartenGrund({ description: text }, { ungeprueft: ["entfernung", "gehalt", "beschreibung"] }), "Nicht angegeben: Entfernung, Gehalt");
check("nichts zu sagen", kartenGrund({ description: text }, { ungeprueft: [] }), "");

check("Fakten in einer Zeile", kartenFakten({ remote_level: "hybrid", befristet: 1 }, { entfernung: "12 km", form: "Festanstellung", umfang: "Vollzeit" }), "12 km · Hybrid · Festanstellung · Vollzeit · Befristet");
check("unbekannt faellt weg", kartenFakten({ remote_level: "unbekannt" }), "");

// #1266 B4: ein Satz statt zwei Abzeichen, das Fehlende nicht doppelt, eine Hauptaktion
const mittelGrau = { description: text, fach_daumen: { richtung: "mittel", farbe: "grau", ungeprueft_weil: "zu wenige Bewerbungen zum Vergleich" },
  rahmen_daumen: { richtung: "mittel", farbe: "grau", ungeprueft_weil: "Entfernung unbekannt" } };
check("Satz aus Fach und Rahmen", kartenSatz(mittelGrau).text, "Trifft deine Suchbegriffe mittel (vorläufig) · Entfernung unbekannt");
check("keine Klammer ungeprueft", kartenSatz(mittelGrau).text.includes("ungeprüft:"), false);
check("Grund im Titel", kartenSatz(mittelGrau).titel.length > 0, true);
const belegt = { description: text, fach_daumen: { richtung: "hoch", farbe: "belegt" }, rahmen_daumen: { richtung: "hoch", farbe: "belegt" } };
check("belegt", kartenSatz(belegt).text, "Trifft deine Suchbegriffe gut · Rahmen passt");
check("Teile einzeln", [kartenSatz(belegt).fach, kartenSatz(belegt).rahmen], ["Trifft deine Suchbegriffe gut", "Rahmen passt"]);
const fern = { ...belegt, rahmen_daumen: { richtung: "runter", farbe: "belegt" } };
check("Rahmen passt nicht", kartenSatz(fern).rahmen, "Rahmen passt nicht");
check("Rahmen passt nicht faerbt", kartenSatz(fern).ton, "amber");
check("Urteil bleibt vorn", kartenSatz({ ...urteil, rahmen_daumen: { richtung: "hoch", farbe: "belegt" } }).text, "Bedingt · Rahmen passt");
check("Urteil klickbar", kartenSatz(urteil).urteil, true);
check("ohne Rahmen nur Fach", kartenSatz(daumen).text, "Trifft deine Suchbegriffe gut");
check("nichts doppelt", kartenGrund({ description: text }, { ungeprueft: ["entfernung", "gehalt", "remote"] }, kartenSatz(mittelGrau).text), "Nicht angegeben: Gehalt, Remote-Anteil");
check("Hauptaktion ohne Urteil", hauptAktion(daumen), "bewerten");
check("Hauptaktion bedingt", hauptAktion(urteil), "bewerben");
check("Hauptaktion nicht empfohlen", hauptAktion({ ...urteil, analyse: { urteil: "NICHT_EMPFOHLEN" } }), "bewerten");
check("Hauptaktion ueberholt", hauptAktion(ueberholt), "bewerten");

if (fehler) { console.error(`${fehler} Fehler`); process.exit(1); }
console.log("stellenKarte: alle Faelle gruen");
