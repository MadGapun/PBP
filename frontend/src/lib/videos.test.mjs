// node frontend/src/lib/videos.test.mjs
// Videos je Thema (#1418 Stufe 3): eine Zuordnungsliste, jede Folge direkt, sonst die Playlist.
import assert from "node:assert/strict";
import {
  FOLGEN, PLAYLIST, REITER_THEMA, SEITE_THEMA, THEMEN, VIDEOS_ZIEL, themaZuKarte, videoFuer, videoZuKarte,
} from "./videos.js";

const YOUTU = /^https:\/\/youtu\.be\/[A-Za-z0-9_-]{11}$/;

// ── Die Liste selbst ─────────────────────────────────────────────────────────────────
assert.equal(PLAYLIST, "https://www.youtube.com/playlist?list=PLVHo3hIz-Rj4");
assert.equal(VIDEOS_ZIEL, PLAYLIST, "Stufe 2: das Hilfe-Menü führt zur Playlist");
assert.deepEqual(Object.keys(FOLGEN).map(Number), [1, 2, 3, 4, 5, 6, 7, 8, 9, 10], "die zehn veröffentlichten Folgen");
for (const [n, f] of Object.entries(FOLGEN)) {
  assert.match(f.url, YOUTU, `Folge ${n}: Kurzadresse eines Videos`);
  assert.ok(f.titel && f.titel.trim() === f.titel, `Folge ${n}: Titel`);
}
const urls = Object.values(FOLGEN).map((f) => f.url);
assert.equal(new Set(urls).size, urls.length, "keine Folge doppelt");

// ── Jedes Thema: eine Folge oder der Rückfall ────────────────────────────────────────
for (const [thema, nummer] of Object.entries(THEMEN)) {
  const v = videoFuer(thema);
  if (nummer === null) {
    assert.equal(v.url, PLAYLIST, `${thema}: ohne Folge zur Playlist`);
    assert.equal(v.folge, null);
  } else {
    assert.ok(FOLGEN[nummer], `${thema}: Folge ${nummer} gibt es`);
    assert.equal(v.url, FOLGEN[nummer].url, `${thema}: direkt zur Folge`);
    assert.equal(v.folge, nummer);
    assert.ok(v.text.includes(`Folge ${nummer}`) && v.text.includes(FOLGEN[nummer].titel));
  }
  assert.ok(v.hinweis.includes("öffnet im Browser"), `${thema}: der Hinweis sagt, wo es öffnet`);
}
// Folgen 2 bis 8 (Abnahme 3 des Issues) und alle anderen haben mindestens ein Thema
const genutzt = new Set(Object.values(THEMEN).filter((n) => n !== null));
for (const n of Object.keys(FOLGEN).map(Number)) assert.ok(genutzt.has(n), `Folge ${n} hat ein Thema`);

// Unbekanntes Thema: Playlist, kein Absturz
assert.equal(videoFuer("gibt_es_nicht").url, PLAYLIST);
assert.equal(videoFuer(undefined).url, PLAYLIST);
assert.equal(videoFuer("toString").url, PLAYLIST, "nur eigene Schlüssel der Liste zählen");

// ── „Frag mich“: Karte -> Thema ──────────────────────────────────────────────────────
for (const thema of [...Object.values(SEITE_THEMA), ...Object.values(REITER_THEMA)]) {
  assert.ok(Object.prototype.hasOwnProperty.call(THEMEN, thema), `${thema} steht in THEMEN`);
}
assert.equal(themaZuKarte({ oeffnen: { art: "seite", id: "bewerbungen" } }), "bewerbung");
assert.equal(videoZuKarte({ oeffnen: { art: "seite", id: "bewerbungen" } }).url, FOLGEN[6].url);
assert.equal(videoZuKarte({ oeffnen: { art: "seite", id: "statistiken" } }).folge, 10);
assert.equal(videoZuKarte({ oeffnen: { art: "einstellung", id: "updates" } }).folge, 2);
assert.equal(videoZuKarte({ oeffnen: { art: "einstellung", id: "ai" } }).url, PLAYLIST, "Reiter ohne Folge: Playlist");
assert.equal(videoZuKarte({ oeffnen: { art: "seite", id: "kontakte" } }).url, PLAYLIST, "Seite ohne Folge: Playlist");
assert.equal(videoZuKarte({ oeffnen: null }), null, "Karte ohne Ziel: kein Video");
assert.equal(videoZuKarte({}), null);
assert.equal(videoZuKarte(null), null);
assert.equal(videoZuKarte({ oeffnen: { art: "seite", id: "unbekannt" } }), null, "unbekannte Seite: kein Verweis");

console.log("videos.test.mjs: alle Prüfungen grün");
