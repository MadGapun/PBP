/**
 * Beleg einer gelernten Aussage (#792 Punkt 4): Stufe (Erster Hinweis, Tendenz, Muster), Fallzahl, Sicherheit und,
 * aufklappbar, die Belege. Die Logik steht in `lib/lernBeleg.js`.
 */
import { useState } from "react";

import { belegKopf, belegZeilen } from "@/lib/lernBeleg";

const TON = {
  amber: "border-amber/40 text-amber",
  sky: "border-sky/40 text-sky",
  teal: "border-teal/40 text-teal",
  muted: "border-white/10 text-muted",
};

export default function ErkenntnisBeleg({ insight }) {
  const [offen, setOffen] = useState(false);
  const kopf = belegKopf(insight);
  const zeilen = belegZeilen(insight?.evidenz);
  return (
    <div data-erkenntnis-beleg data-beleg-stufe={kopf.stufe} className="mt-1 text-xs text-muted">
      <div className="flex flex-wrap items-center gap-2">
        <span className={`rounded-full border px-1.5 py-px ${TON[kopf.ton]}`}>{kopf.stufeText}</span>
        <span>{kopf.fallText}</span>
        {kopf.sicherheitProzent != null ? (
          <span className="flex items-center gap-1" title="Sicherheit: wächst mit der Zahl der Fälle">
            <span className="inline-block h-1.5 w-12 overflow-hidden rounded-full bg-white/[0.08]">
              <span className="block h-full bg-current" style={{ width: `${kopf.sicherheitProzent}%` }} />
            </span>
            Sicherheit {kopf.sicherheitProzent} %
          </span>
        ) : null}
        {zeilen.length ? (
          <button type="button" className="underline hover:text-ink" onClick={() => setOffen(!offen)}>
            {offen ? "Belege ausblenden" : "Worauf beruht das?"}
          </button>
        ) : null}
      </div>
      {offen && zeilen.length ? (
        <ul className="mt-1 list-disc space-y-0.5 pl-4" data-beleg-zeilen>
          {zeilen.map((z, i) => <li key={i}>{z}</li>)}
        </ul>
      ) : null}
    </div>
  );
}
