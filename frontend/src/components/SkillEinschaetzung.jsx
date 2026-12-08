/**
 * Noch nicht eingeschätzte Stufen (#1379): eine Fähigkeit aus dem Lebenslauf-Import trägt eine Platzhalter-Stufe, keine
 * Angabe des Menschen. Die Profilseite sagt, wie viele es sind, und markiert sie an der Karte; „Stufe stimmt“ oder ein
 * Klick auf eine Stufe macht daraus eine Einschätzung. Eigene Datei, weil `ProfilePage.jsx` auch von anderen Arbeiten
 * berührt wird.
 */
import { Button } from "@/components/ui";

/** Nur `eingeschaetzt === 0` ist offen; `null`/fehlend ist Bestand von vor 1.9 und gilt als Angabe. */
export function stufeOffen(skill) {
  return skill?.eingeschaetzt === 0 || skill?.eingeschaetzt === false;
}

export function offeneEinschaetzungen(skills) {
  return (skills || []).filter(stufeOffen);
}

/** Satz über der Skill-Liste: wie viele Stufen noch offen sind. Nichts, wenn alle eingeschätzt sind. */
export function OffeneEinschaetzungenHinweis({ skills, onFiltern }) {
  const anzahl = offeneEinschaetzungen(skills).length;
  if (!anzahl) return null;
  return (
    <div data-stufen-offen={anzahl} className="mb-4 flex flex-wrap items-center gap-2 rounded-xl border border-amber/30 bg-amber/[0.06] px-3 py-2 text-xs text-ink">
      <span>
        {anzahl === 1
          ? "1 Fähigkeit hat noch keine eigene Einschätzung — die Stufe stammt aus dem Import."
          : `${anzahl} Fähigkeiten haben noch keine eigene Einschätzung — die Stufe stammt aus dem Import.`}
        {" "}Klick auf die passende Stufe oder auf „Stufe stimmt“.
      </span>
      {onFiltern ? (
        <Button size="sm" variant="ghost" onClick={onFiltern}>Zeigen</Button>
      ) : null}
    </div>
  );
}

/** Marke an der Karte, mit „Stufe stimmt“. */
export function StufeOffenMarke({ skill, onBestaetigen }) {
  if (!stufeOffen(skill)) return null;
  return (
    <p data-stufe-offen className="mt-1 flex flex-wrap items-center gap-2 text-[12px] text-amber">
      <span>Stufe noch nicht eingeschätzt</span>
      <button type="button" className="underline hover:text-ink" onClick={onBestaetigen}>Stufe stimmt</button>
    </p>
  );
}
