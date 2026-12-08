/**
 * Was PBP nach dem Ablegen auf der Startseite erkannt hat (#1459, G169): je Datei die Art, wie sicher PBP ist, und der
 * nächste Schritt — ein Knopf im Dashboard und, wo es ihn gibt, der Weg mit Claude. Ist PBP nicht sicher, steht eine
 * Auswahl da; erst danach kommt ein Schritt. Die Logik steht in `lib/ablage.js`.
 */
import { useState } from "react";

import { useApp } from "@/app-context";
import { Button } from "@/components/ui";
import MitClaude from "@/components/MitClaude";
import { ablageZusammenfassung, ART_TEXT, AUSWAHL, naechsterSchritt } from "@/lib/ablage";

function Zeile({ ergebnis, onArtGewaehlt }) {
  const { navigateTo, copyPrompt } = useApp();
  const [speichert, setSpeichert] = useState(false);
  const schritt = naechsterSchritt(ergebnis);
  return (
    <li data-ablage-ergebnis data-ablage-art={ergebnis.art} className="rounded-xl border border-white/10 bg-white/[0.03] px-3 py-2">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="truncate text-sm text-ink" title={ergebnis.dateiname}>{ergebnis.dateiname}</span>
        <span className={`text-xs ${ergebnis.sicher ? "text-teal" : "text-amber"}`}>
          {ART_TEXT[ergebnis.art] || ART_TEXT.anderes}
          {ergebnis.doppelt ? " · war schon da" : ""}
        </span>
      </div>
      {!ergebnis.sicher ? (
        <div className="mt-2 flex flex-wrap items-center gap-2" role="group" aria-label={`Was ist ${ergebnis.dateiname}?`}>
          {AUSWAHL.map((wahl) => (
            <Button key={wahl.art} size="sm" variant="ghost" disabled={speichert}
              data-ablage-wahl={wahl.art}
              onClick={async () => {
                setSpeichert(true);
                try { await onArtGewaehlt(ergebnis, wahl); } finally { setSpeichert(false); }
              }}>
              {wahl.text}
            </Button>
          ))}
        </div>
      ) : null}
      {schritt ? (
        <div className="mt-1.5 flex flex-wrap items-center gap-2">
          <p className="text-xs text-muted">{schritt.text}</p>
          {schritt.knopf ? (
            <Button size="sm" variant="ghost" data-ablage-schritt
              onClick={() => navigateTo(schritt.knopf.ziel.seite, schritt.knopf.ziel.intent)}>
              {schritt.knopf.text}
            </Button>
          ) : null}
          {schritt.claude ? (
            <Button size="sm" variant="ghost" data-ablage-claude onClick={() => copyPrompt(schritt.claude)}>
              <MitClaude size={12}>Weiter</MitClaude>
            </Button>
          ) : null}
        </div>
      ) : null}
    </li>
  );
}

export default function AblageErgebnisse({ ergebnisse, onArtGewaehlt, onSchliessen }) {
  if (!ergebnisse?.length) return null;
  return (
    <div className="mt-3" data-ablage-ergebnisse aria-live="polite">
      <div className="mb-2 flex items-center justify-between gap-2">
        <p className="text-xs text-ink">{ablageZusammenfassung(ergebnisse)}</p>
        <Button size="sm" variant="ghost" onClick={onSchliessen}>Ausblenden</Button>
      </div>
      <ul className="space-y-2">
        {ergebnisse.map((e, i) => (
          <Zeile key={`${e.dateiname}-${i}`} ergebnis={e} onArtGewaehlt={onArtGewaehlt} />
        ))}
      </ul>
    </div>
  );
}
