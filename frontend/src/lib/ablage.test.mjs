// node frontend/src/lib/ablage.test.mjs
// Ablage auf der Startseite (#1459, G169): erkannte Art, Sicherheit und nächster Schritt je Datei.
import assert from "node:assert/strict";
import {
  ablageWeg, ablageZusammenfassung, ART_TEXT, AUSWAHL, ergebnisAusDokument, ergebnisAusMail, ergebnisMailDoppelt,
  naechsterSchritt, stelleErgebnis, stelleFormular, stelleVollstaendig,
} from "./ablage.js";

// Mails gehen über den Mail-Weg, alles andere über den Dokumentenweg
assert.equal(ablageWeg("Einladung.eml"), "mail");
assert.equal(ablageWeg("ANTWORT.MSG"), "mail");
assert.equal(ablageWeg("lebenslauf.pdf"), "dokument");
assert.equal(ablageWeg("eml-notizen.txt"), "dokument");

// Sicher erkannt: Art und ein Schritt mit Knopf
const cv = ergebnisAusDokument("Lebenslauf.pdf", { id: "d1", doc_type: "lebenslauf" });
assert.equal(cv.art, "lebenslauf");
assert.equal(cv.sicher, true);
const cvSchritt = naechsterSchritt(cv);
assert.deepEqual(cvSchritt.knopf.ziel, { seite: "dokumente", intent: { dokumentId: "d1" } });
assert.match(cvSchritt.claude, /Lebenslauf „Lebenslauf.pdf“/);
assert.match(cvSchritt.claude, /vorher/);

const anzeige = ergebnisAusDokument("anzeige.pdf", { id: "d2", doc_type: "recruiter_anfrage" });
assert.equal(anzeige.art, "stellenanzeige");
assert.match(naechsterSchritt(anzeige).claude, /Stelle an/);
assert.equal(ergebnisAusDokument("z.pdf", { id: "d3", doc_type: "zeugnis" }).art, "zeugnis");
assert.equal(ergebnisAusDokument("a.pdf", { id: "d4", doc_type: "anschreiben" }).art, "anderes");

// PBP rät nicht: "sonstiges" ist unsicher, der Schritt hat keinen Knopf und keine Claude-Anleitung — erst die Auswahl
const unklar = ergebnisAusDokument("scan_0042.pdf", { id: "d5", doc_type: "sonstiges" });
assert.equal(unklar.sicher, false);
assert.equal(unklar.art, "unsicher");
const unklarSchritt = naechsterSchritt(unklar);
assert.equal(unklarSchritt.knopf, null);
assert.equal(unklarSchritt.claude, null);
assert.match(unklarSchritt.text, /Wähle/);
assert.ok(AUSWAHL.some((w) => w.typ === "stellenanzeige") && AUSWAHL.some((w) => w.typ === "lebenslauf"));
// nach der Wahl gibt es einen Schritt
assert.ok(naechsterSchritt({ ...unklar, art: "stellenanzeige", typ: "stellenanzeige", sicher: true }).claude);

// Mail mit einer Bewerbung: Knopf zur Bewerbung
const mail = ergebnisAusMail("e.eml", { email_id: "m1", match: { application: { id: "a1", title: "Planer", company: "Beispielwerk AG" }, mehrdeutig: false, kandidaten: [] } });
assert.equal(mail.bewerbung.id, "a1");
const mailSchritt = naechsterSchritt(mail);
assert.deepEqual(mailSchritt.knopf.ziel, { seite: "bewerbungen", intent: { applicationId: "a1", focus: "timeline" } });
assert.match(mailSchritt.text, /„Planer bei Beispielwerk AG“/);

// Mehrdeutig: keine Wahl, der Knopf führt zur Mail
const zwei = ergebnisAusMail("e.eml", {
  email_id: "m2",
  match: { application: { id: "a1" }, mehrdeutig: true, kandidaten: [{ id: "a1" }, { id: "a2" }] },
});
assert.equal(zwei.bewerbung, null, "PBP wählt bei mehreren Bewerbungen nicht");
assert.match(naechsterSchritt(zwei).text, /2 Bewerbungen/);
assert.deepEqual(naechsterSchritt(zwei).knopf.ziel, { seite: "dokumente", intent: { mailId: "m2" } });

// Ohne Zuordnung und doppelt
assert.match(naechsterSchritt(ergebnisAusMail("e.eml", { email_id: "m3", match: {} })).text, /keiner Bewerbung/);
const doppelt = ergebnisMailDoppelt("e.eml", { payload: { existing_email_id: "m4" } });
assert.match(naechsterSchritt(doppelt).text, /schon/);
assert.deepEqual(naechsterSchritt(doppelt).knopf.ziel, { seite: "dokumente", intent: { mailId: "m4" } });

// Jede Art hat einen Text, keine Meldung ohne Anschluss
for (const e of [cv, anzeige, unklar, mail, zwei, doppelt]) {
  assert.ok(ART_TEXT[e.art], e.art);
  assert.ok(naechsterSchritt(e).text, e.dateiname);
}

// Ein- und Mehrzahl
assert.equal(ablageZusammenfassung([]), "");
assert.equal(ablageZusammenfassung([cv]), "1 Datei abgelegt. Hier ist, was PBP erkannt hat.");
assert.equal(ablageZusammenfassung([cv, unklar]), "2 Dateien abgelegt. Bei einer ist PBP nicht sicher — bitte wähle aus.");
assert.equal(ablageZusammenfassung([unklar, unklar, cv]), "3 Dateien abgelegt. Bei 2 ist PBP nicht sicher — bitte wähle aus.");

// #1459: eine sichere Stellenanzeige mit Dokument bietet "Stelle anlegen" (ohne Claude); ohne Dokument nicht, Lebenslauf nie
assert.equal(naechsterSchritt(anzeige).stelleAnlegen, true);
assert.ok(!naechsterSchritt(ergebnisAusDokument("x.pdf", { doc_type: "stellenanzeige" })).stelleAnlegen);
assert.ok(!naechsterSchritt(cv).stelleAnlegen);
assert.ok(!naechsterSchritt(unklar).stelleAnlegen, "erst die Auswahl");
assert.equal(naechsterSchritt({ ...unklar, art: "stellenanzeige", typ: "stellenanzeige", sicher: true }).stelleAnlegen, true);

// Formular: was PBP gelesen hat, und was fehlt — PBP rät nicht
const voll = stelleFormular({ felder: { titel: "Planer (m/w/d)", firma: "Beispielwerk AG", ort: "", url: "" }, gefunden: ["titel", "firma"] });
assert.deepEqual(voll.werte, { titel: "Planer (m/w/d)", firma: "Beispielwerk AG", ort: "", url: "" });
assert.equal(voll.hinweis, "Aus der Anzeige gelesen: Titel, Firma. Bitte prüfen.");
const halb = stelleFormular({ felder: { titel: "Planer", firma: "" }, gefunden: ["titel"] });
assert.equal(halb.hinweis, "Aus der Anzeige gelesen: Titel. Bitte prüfen und Firma ergänzen.");
assert.deepEqual(halb.fehlt, ["firma"]);
assert.match(stelleFormular({ felder: {}, gefunden: [], dokument: { hat_text: false } }).hinweis, /keinen Text lesen/);
assert.match(stelleFormular({ felder: {}, gefunden: [], dokument: { hat_text: true } }).hinweis, /keine Angaben sicher erkannt/);
assert.equal(stelleVollstaendig({ titel: "Planer", firma: " " }), false);
assert.equal(stelleVollstaendig({ titel: "Planer", firma: "Beispielwerk AG" }), true);

// Ergebnis: angelegt führt zur Stelle; eine Dublette bietet "an die vorhandene hängen"
const angelegt = stelleErgebnis({ status: "angelegt", stelle: { hash: "abc123" }, nachricht: "Stelle angelegt." });
assert.deepEqual(angelegt.oeffnen, { seite: "stellen", intent: { focus: "job", jobHash: "abc123", oeffnen: true } });
assert.equal(angelegt.ton, "ok");
const dublette = stelleErgebnis({ status: "nicht_angelegt", nachricht: "Gibt es schon.", vorhandene_stelle: { hash: "def456" }, trotzdem_moeglich: true });
assert.equal(dublette.anhaengen, "def456");
assert.equal(dublette.trotzdem, true);
assert.equal(dublette.ton, "hinweis");
assert.equal(stelleErgebnis({ status: "schon_angelegt", stelle: { hash: "abc123" } }).text, "Aus dieser Anzeige gibt es schon eine Stelle.");
assert.equal(stelleErgebnis({ status: "fehlt", nachricht: "Titel und Firma" }).oeffnen, null);

console.log("ablage.test.mjs: alle Prüfungen bestanden");
