// Startet ALLE Node-Tests unter src/lib (#1354): `pnpm test` lief vorher nur zwei von 50.
// Jede Datei laeuft in einem eigenen Prozess mit TZ=UTC (wie in der CI), damit eine Datei die Zeitzone der
// naechsten nicht verstellt. Exit 1, sobald eine Datei scheitert; am Ende steht, welche.
import { readdirSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const ordner = join(dirname(fileURLToPath(import.meta.url)), "src", "lib");
const dateien = readdirSync(ordner).filter((d) => d.endsWith(".test.mjs")).sort();
const gescheitert = [];
for (const datei of dateien) {
  const lauf = spawnSync(process.execPath, [join(ordner, datei)], {
    env: { ...process.env, TZ: "UTC" },
    stdio: "inherit",
  });
  if (lauf.status !== 0) gescheitert.push(datei);
}
console.log(`\nNode-Tests: ${dateien.length - gescheitert.length} von ${dateien.length} gruen.`);
if (gescheitert.length) {
  console.log(`Gescheitert: ${gescheitert.join(", ")}`);
  process.exit(1);
}
if (dateien.length === 0) {
  console.log("Keine Testdatei gefunden.");
  process.exit(1);
}
