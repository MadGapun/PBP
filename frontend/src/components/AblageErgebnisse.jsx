/**
 * Was PBP nach dem Ablegen auf der Startseite erkannt hat (#1459, G169): je Datei die Art, wie sicher PBP ist, und der
 * nächste Schritt — ein Knopf im Dashboard und, wo es ihn gibt, der Weg mit Claude. Ist PBP nicht sicher, steht eine
 * Auswahl da; erst danach kommt ein Schritt. Die Logik steht in `lib/ablage.js`.
 */
import { useEffect, useState } from "react";

import { api, postJson } from "@/api";
import { useApp } from "@/app-context";
import { Button, Field, TextInput } from "@/components/ui";
import MitClaude from "@/components/MitClaude";
import {
  ablageZusammenfassung, ART_TEXT, AUSWAHL, naechsterSchritt, stelleErgebnis, stelleFormular, stelleVollstaendig,
} from "@/lib/ablage";

/**
 * #1459: Stelle aus der abgelegten Anzeige anlegen, ohne Claude. PBP zeigt, was es aus der Anzeige gelesen hat; der Mensch
 * prüft und ergänzt, erst „Stelle anlegen“ legt an. Die Anzeige hängt danach als Beleg an der Stelle (#766). Meldet PBP
 * eine vorhandene Stelle, kann die Anzeige an diese gehängt werden, statt eine zweite anzulegen.
 */
function StelleAusAnzeige({ dokumentId, onFertig }) {
  const { navigateTo, refreshChrome } = useApp();
  const [laden, setLaden] = useState(true);
  const [formular, setFormular] = useState(null);
  const [werte, setWerte] = useState({ titel: "", firma: "", ort: "", url: "" });
  const [ergebnis, setErgebnis] = useState(null);
  const [sendet, setSendet] = useState(false);

  useEffect(() => {
    let aktiv = true;
    api(`/api/document/${encodeURIComponent(dokumentId)}/stelle-vorschlag`)
      .then((v) => {
        if (!aktiv) return;
        if (v?.schon_angelegt) setErgebnis(stelleErgebnis({ status: "schon_angelegt", stelle: v.schon_angelegt }));
        const f = stelleFormular(v);
        setFormular(f);
        setWerte(f.werte);
      })
      .catch((err) => { if (aktiv) setErgebnis(stelleErgebnis({ nachricht: `Vorschlag nicht geladen: ${err.message}` })); })
      .finally(() => { if (aktiv) setLaden(false); });
    return () => { aktiv = false; };
  }, [dokumentId]);

  async function senden(koerper) {
    setSendet(true);
    try {
      const antwort = await postJson(`/api/document/${encodeURIComponent(dokumentId)}/stelle-anlegen`, koerper);
      setErgebnis(stelleErgebnis(antwort));
      if (antwort?.status === "angelegt" || antwort?.status === "verknuepft") {
        onFertig?.(antwort);
        await refreshChrome?.({ quiet: true });
      }
    } catch (err) {
      setErgebnis(stelleErgebnis({ nachricht: `Nicht angelegt: ${err.message}` }));
    } finally {
      setSendet(false);
    }
  }

  if (laden) return <p className="mt-2 text-xs text-muted">PBP liest die Anzeige …</p>;
  const fertig = ergebnis && ergebnis.ton === "ok";
  return (
    <div className="mt-2 rounded-xl border border-white/10 bg-white/[0.02] p-3" data-stelle-aus-anzeige>
      {!fertig && formular ? (
        <>
          <p className="text-xs text-muted" data-stelle-hinweis>{formular.hinweis}</p>
          <div className="mt-2 grid gap-2 md:grid-cols-2">
            {[["titel", "Titel der Stelle"], ["firma", "Firma"], ["ort", "Ort"], ["url", "Link zur Anzeige (wenn vorhanden)"]].map(([k, label]) => (
              <Field key={k} label={label}>
                <TextInput value={werte[k]} data-stelle-feld={k}
                  onChange={(e) => setWerte((alt) => ({ ...alt, [k]: e.target.value }))} />
              </Field>
            ))}
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <Button size="sm" data-stelle-anlegen disabled={sendet || !stelleVollstaendig(werte)}
              onClick={() => senden({ ...werte })}>
              {sendet ? "Legt an …" : "Stelle anlegen"}
            </Button>
            {!stelleVollstaendig(werte) ? <span className="text-xs text-amber">Titel und Firma braucht jede Stelle.</span> : null}
          </div>
        </>
      ) : null}
      {ergebnis ? (
        <div className="mt-2" data-stelle-ergebnis={ergebnis.ton}>
          <p className={`text-xs ${ergebnis.ton === "ok" ? "text-teal" : "text-amber"}`}>{ergebnis.text}</p>
          <div className="mt-1.5 flex flex-wrap gap-2">
            {ergebnis.oeffnen ? (
              <Button size="sm" variant="ghost" data-stelle-oeffnen
                onClick={() => navigateTo(ergebnis.oeffnen.seite, ergebnis.oeffnen.intent)}>
                Stelle öffnen
              </Button>
            ) : null}
            {ergebnis.anhaengen ? (
              <Button size="sm" variant="ghost" data-stelle-anhaengen disabled={sendet}
                onClick={() => senden({ job_hash: ergebnis.anhaengen })}>
                Anzeige an diese Stelle hängen
              </Button>
            ) : null}
            {ergebnis.trotzdem ? (
              <Button size="sm" variant="ghost" data-stelle-trotzdem disabled={sendet}
                onClick={() => senden({ ...werte, force: true })}>
                Trotzdem als neue Stelle anlegen
              </Button>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}

function Zeile({ ergebnis, onArtGewaehlt }) {
  const { navigateTo, copyPrompt } = useApp();
  const [speichert, setSpeichert] = useState(false);
  const [stelleOffen, setStelleOffen] = useState(false);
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
          {schritt.stelleAnlegen && !stelleOffen ? (
            <Button size="sm" data-ablage-stelle onClick={() => setStelleOffen(true)}>Stelle anlegen</Button>
          ) : null}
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
      {schritt?.stelleAnlegen && stelleOffen ? <StelleAusAnzeige dokumentId={ergebnis.dokumentId} /> : null}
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
