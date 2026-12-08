/**
 * Elwosa-Links (#1443): `pbp://<art>/<ziel>` aus `link_url` einer Meldung -> Sprungziel der App.
 *
 * Gegenstueck zu `ziel_fuer` in services/elwosa.py. Vorher reichte die Seitenleiste nur den ersten Teil
 * weiter, und `pbp://tab/stellen` kam in der App als unbekannte Art an: der Knopf tat nichts.
 */
const ARTEN = new Set(["application", "job", "job_filter", "page", "einstellungen"]);

export function elwosaZiel(url) {
  if (typeof url !== "string" || !url.startsWith("pbp://")) return null;
  const [art, ...rest] = url.slice("pbp://".length).split("/");
  const ziel = decodeURIComponent(rest.join("/"));
  if (art === "tab") return ziel ? { linkType: "page", linkId: ziel } : null;
  if (art === "stellen") return ziel ? { linkType: "job", linkId: ziel } : { linkType: "page", linkId: "stellen" };
  if (ARTEN.has(art)) return { linkType: art, linkId: ziel };
  return art ? { linkType: "page", linkId: art } : null;
}
