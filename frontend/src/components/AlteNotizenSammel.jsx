/**
 * AlteNotizenSammel — #1324
 *
 * Sammel-Uebernahme der alten Notizen hinter "---" in der Beschreibung.
 * Je Stelle gibt es den Knopf in StellenNotizen; wer viele solche Stellen hat,
 * sieht hier EINEN Hinweis mit Vorschau ueber alle und verschiebt sie mit
 * einem Klick. Ohne betroffene Stelle zeigt die Komponente nichts.
 */
import { useCallback, useEffect, useState } from "react";
import { StickyNote } from "lucide-react";

import { api, postJson } from "@/api";
import { useApp } from "@/app-context";
import { Button } from "@/components/ui";

export default function AlteNotizenSammel({ onFertig }) {
  const { pushToast } = useApp();
  const [stellen, setStellen] = useState([]);
  const [offen, setOffen] = useState(false);
  const [beschaeftigt, setBeschaeftigt] = useState(false);

  // Nicht an pushToast haengen: es aendert sich mit jeder Meldung (CLAUDE.md, MERKE UI).
  const laden = useCallback(async () => {
    try {
      const antwort = await api("/api/notizteile");
      setStellen(antwort?.stellen || []);
    } catch {
      setStellen([]);
    }
  }, []);

  useEffect(() => { laden(); }, [laden]);

  async function alleVerschieben() {
    setBeschaeftigt(true);
    try {
      const antwort = await postJson("/api/notizteile/uebernehmen", { hashes: stellen.map((s) => s.hash) });
      const fehler = antwort?.fehler?.length || 0;
      pushToast(
        fehler
          ? `${antwort.anzahl} Notizteile verschoben, ${fehler} nicht (die Stellen zeigen den Grund einzeln).`
          : `${antwort.anzahl} Notizteile in die Notizen verschoben.`,
        fehler ? "warning" : "success",
      );
      setOffen(false);
      await laden();
      if (onFertig) onFertig();
    } catch (error) {
      pushToast(`Verschieben fehlgeschlagen: ${error.message}`, "danger");
    } finally {
      setBeschaeftigt(false);
    }
  }

  if (!stellen.length) return null;

  return (
    <div className="rounded-xl border border-amber/30 bg-amber/10 px-4 py-3" data-testid="alte-notizen-sammel">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-ink flex items-center gap-1.5">
          <StickyNote size={14} />
          {stellen.length === 1
            ? "1 Stelle hat alte Notizen in der Beschreibung (hinter „---“)."
            : `${stellen.length} Stellen haben alte Notizen in der Beschreibung (hinter „---“).`}
        </p>
        <Button size="sm" variant="secondary" onClick={() => setOffen((v) => !v)}>
          {offen ? "Vorschau schließen" : "Vorschau zeigen"}
        </Button>
      </div>
      {offen ? (
        <div className="mt-3">
          <p className="text-xs text-muted mb-2">
            Diese Texte werden zu Notizen der jeweiligen Stelle. Die Beschreibung behält nur den Teil davor; an den Punkten
            ändert sich nichts.
          </p>
          <ul className="space-y-2 mb-3 max-h-80 overflow-y-auto" data-testid="alte-notizen-vorschau">
            {stellen.map((s) => (
              <li key={s.hash} className="rounded-lg border border-white/5 bg-white/[0.03] px-3 py-2">
                <div className="text-xs font-semibold text-ink">{s.titel}{s.firma ? ` · ${s.firma}` : ""}</div>
                <div className="text-xs text-muted whitespace-pre-wrap">{s.notiz_auszug}</div>
              </li>
            ))}
          </ul>
          <Button size="sm" onClick={alleVerschieben} disabled={beschaeftigt}>
            {stellen.length === 1 ? "In die Notizen verschieben" : `Alle ${stellen.length} in die Notizen verschieben`}
          </Button>
        </div>
      ) : null}
    </div>
  );
}
