/**
 * AussortierBefund — #1362 P4/P5
 *
 * Zwei Hinweise an einer aussortierten Stelle, beide vom Server gerechnet
 * (services/aussortier_protokoll.py, dieselbe Antwort wie fit_analyse):
 *
 * - Widerspruch: aussortiert, aber die gespeicherte Bewertung sagt
 *   „empfohlen“ oder „bedingt“. PBP entscheidet ihn nicht, es zeigt ihn.
 * - Mit „sonstiges“ aussortiert, ohne dass dasteht, warum: die Begründung
 *   lässt sich hier nachtragen. Grund, Herkunft und Zeitpunkt bleiben.
 */
import { useState } from "react";

import { postJson } from "@/api";
import { useApp } from "@/app-context";
import { Button, TextInput } from "@/components/ui";

export default function AussortierBefund({ job, onGeaendert }) {
  const { pushToast } = useApp();
  const [offen, setOffen] = useState(false);
  const [text, setText] = useState("");
  const [beschaeftigt, setBeschaeftigt] = useState(false);
  if (!job || job.is_active) return null;
  const widerspruch = job.widerspruch_aussortiert;
  if (!widerspruch && !job.ohne_begruendung) return null;

  const speichern = async () => {
    if (!text.trim()) return;
    setBeschaeftigt(true);
    try {
      await postJson(`/api/jobs/${encodeURIComponent(job.hash)}/begruendung`, { begruendung: text.trim() });
      pushToast("Begründung nachgetragen.", "success");
      setOffen(false);
      setText("");
      onGeaendert?.();
    } catch (error) {
      pushToast(error?.message || "Begründung nicht gespeichert.", "danger");
    } finally {
      setBeschaeftigt(false);
    }
  };

  return (
    <div className="space-y-1 text-[12px]" data-testid="aussortier-befund">
      {widerspruch ? (
        <p className="rounded-md border border-amber/30 bg-amber/[0.06] px-2 py-1 text-amber" data-testid="aussortier-widerspruch">
          {widerspruch.text}
        </p>
      ) : null}
      {job.ohne_begruendung ? (
        offen ? (
          <div className="flex flex-wrap items-center gap-2">
            <TextInput
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder="Warum passt die Stelle nicht? Ein Satz genügt."
              className="!h-8 min-w-64 flex-1"
              data-testid="begruendung-eingabe"
            />
            <Button size="sm" onClick={speichern} disabled={beschaeftigt || !text.trim()}>Speichern</Button>
            <Button size="sm" variant="ghost" onClick={() => setOffen(false)}>Abbrechen</Button>
          </div>
        ) : (
          <p className="text-muted" data-testid="ohne-begruendung">
            Mit „sonstiges“ aussortiert, ohne Begründung — später weiß niemand mehr, warum.{" "}
            <button type="button" className="text-teal underline-offset-2 hover:underline" onClick={() => setOffen(true)}>
              Begründung nachtragen
            </button>
          </p>
        )
      ) : null}
    </div>
  );
}
