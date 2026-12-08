// #1347: "Gespeichert" trotz Ablehnung durch den Server.
//
// 1. Waechter: jedes rohe `fetch` mit einer Schreibmethode (POST/PUT/PATCH/DELETE)
//    ausserhalb von `api.js` faellt hier auf. Schreibaufrufe gehen ueber
//    `postJson`/`putJson`/`patchJson`/`deleteRequest`/`api`, die bei einer
//    Ablehnung eine Ausnahme mit dem Satz des Servers werfen — eine danach
//    folgende Erfolgsmeldung wird so nie erreicht.
// 2. Der Satz fuer den Menschen: Text des Servers, sonst ein Satz zum Status.
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import { fehlerSatz, technisch, textAusAntwort } from "./serverFehler.js";

const SRC = join(dirname(fileURLToPath(import.meta.url)), "..");

function dateien(ordner) {
  const out = [];
  for (const name of readdirSync(ordner)) {
    const p = join(ordner, name);
    if (statSync(p).isDirectory()) out.push(...dateien(p));
    else if (/\.(jsx?|mjs)$/.test(name) && !/\.test\.mjs$/.test(name)) out.push(p);
  }
  return out;
}

/** Die Argumente eines Aufrufs ab `start` (Index der oeffnenden Klammer) bis zur schliessenden. */
function argumente(text, start) {
  let tiefe = 0;
  for (let i = start; i < text.length; i += 1) {
    const c = text[i];
    if (c === "(") tiefe += 1;
    else if (c === ")") {
      tiefe -= 1;
      if (tiefe === 0) return text.slice(start + 1, i);
    }
  }
  return text.slice(start + 1);
}

export function rohesSchreibFetch(text) {
  const funde = [];
  const re = /(?<![\w.])fetch\s*\(/g;
  let m;
  while ((m = re.exec(text))) {
    const args = argumente(text, m.index + m[0].length - 1);
    if (/method\s*:\s*["'`](POST|PUT|PATCH|DELETE)["'`]/i.test(args)) {
      const zeile = text.slice(0, m.index).split("\n").length;
      funde.push(zeile);
    }
  }
  return funde;
}

test("der Waechter erkennt ein rohes Schreib-fetch (Gegenprobe)", () => {
  assert.deepEqual(rohesSchreibFetch('await fetch("/api/x", { method: "DELETE" });'), [1]);
  assert.deepEqual(rohesSchreibFetch('x\nawait fetch(`/api/${id}`, {\n  method: "post",\n  body: "{}" });'), [2]);
  assert.deepEqual(rohesSchreibFetch('await fetch("/api/x").then((r) => r.json());'), []);
  assert.deepEqual(rohesSchreibFetch('await api("/api/x", { method: "POST" });'), []);
});

test("kein rohes fetch mit Schreibmethode ausserhalb von api.js", () => {
  const funde = [];
  for (const p of dateien(SRC)) {
    const rel = relative(SRC, p).replace(/\\/g, "/");
    if (rel === "api.js") continue;
    for (const zeile of rohesSchreibFetch(readFileSync(p, "utf8"))) funde.push(`${rel}:${zeile}`);
  }
  assert.deepEqual(funde, [], `Schreibaufrufe ohne Pruefung der Antwort (postJson/putJson/deleteRequest nehmen): ${funde.join(", ")}`);
});

test("der Satz des Servers hat Vorrang, wenn er lesbar ist", () => {
  assert.equal(fehlerSatz(400, "Titel ist ein Pflichtfeld"), "Titel ist ein Pflichtfeld");
  assert.equal(fehlerSatz(409, "  Die Stelle gibt es schon.  "), "Die Stelle gibt es schon.");
});

test("technische Texte werden uebersetzt", () => {
  for (const t of ["", null, undefined, "HTTP 500", "Internal Server Error", "KeyError: 'x'",
    "Traceback (most recent call last)", "<!DOCTYPE html>", "sqlite3.OperationalError: locked"]) {
    assert.equal(technisch(t), true, String(t));
  }
  assert.equal(technisch("Kein Profil vorhanden"), false);
  assert.match(fehlerSatz(503, ""), /neueren PBP-Fassung/);
  assert.match(fehlerSatz(500, "HTTP 500"), /nichts gespeichert/);
  assert.match(fehlerSatz(418, ""), /nichts gespeichert/);
  assert.doesNotMatch(fehlerSatz(503, "HTTP 503"), /HTTP/);
});

test("Text aus der Antwort: error, fehler, message, nachricht, hinweis", () => {
  assert.equal(textAusAntwort({ error: "a" }), "a");
  assert.equal(textAusAntwort({ fehler: "b" }), "b");
  assert.equal(textAusAntwort({ nachricht: "c" }), "c");
  assert.equal(textAusAntwort("d"), "d");
  assert.equal(textAusAntwort(null), "");
});
