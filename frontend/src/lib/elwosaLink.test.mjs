// #1443: jede Form, die services/elwosa.py (ziel_fuer) und elwosa_provider.py bauen, hat ein Ziel.
import assert from "node:assert/strict";
import { elwosaZiel } from "./elwosaLink.js";

assert.deepEqual(elwosaZiel("pbp://application/42"), { linkType: "application", linkId: "42" });
assert.deepEqual(elwosaZiel("pbp://tab/stellen"), { linkType: "page", linkId: "stellen" });
assert.deepEqual(elwosaZiel("pbp://stellen/abc123"), { linkType: "job", linkId: "abc123" });
assert.deepEqual(elwosaZiel("pbp://job_filter/dismissed"), { linkType: "job_filter", linkId: "dismissed" });
assert.deepEqual(elwosaZiel("pbp://job_filter/missing_desc"), { linkType: "job_filter", linkId: "missing_desc" });
assert.deepEqual(elwosaZiel("pbp://einstellungen/ai"), { linkType: "einstellungen", linkId: "ai" });
assert.deepEqual(elwosaZiel("pbp://tab/einstellungen"), { linkType: "page", linkId: "einstellungen" });
// Gegenprobe: keine pbp-Adresse, kein Ziel
assert.equal(elwosaZiel("https://example.com"), null);
assert.equal(elwosaZiel(""), null);
assert.equal(elwosaZiel(undefined), null);
console.log("elwosaLink: alle ok");
