/**
 * SchrittLeiste — #1365 (Teil von #1363)
 *
 * Eine ruhige Zeile auf Start- und Stellenseite: der ganze Weg als Punkte (Einrichten · Suchen · Sichten · Bewerten ·
 * Bewerben · Nachfassen), der aktuelle hervorgehoben, dazu EIN Hauptknopf für den aktuellen Schritt und — wo es ihn gibt
 * und Claude eingerichtet ist — der Weg mit Claude daneben. Ein Satz Begründung mit Zahl.
 *
 * Gerechnet wird nichts: `lib/schrittLeiste.js` liest die gemeinsame Führung (`workspace.readiness`, #1364).
 * Einklappbar; der Zustand bleibt je Gerät (localStorage). Eingeklappt bleibt der aktuelle Schritt als ein Punkt sichtbar.
 * Die Leiste zeigt den Weg, sie sperrt nichts.
 *
 * Nicht zu verwechseln mit der Weg-Leiste (`components/WegLeiste.jsx`, #1171): die steht in der Ansicht EINES Falls und
 * sagt, was mit diesem Fall als Nächstes geht.
 */
import { ChevronDown, ChevronUp } from "lucide-react";
import { useState } from "react";

import { putJson } from "@/api";
import { useApp } from "@/app-context";
import { ClaudeSymbol } from "@/components/MitClaude";
import { SCHRITT_LEISTE_SCHLUESSEL, punktZiel, schrittLeisteModell, wegAusfuehrung } from "@/lib/schrittLeiste";
import { cn } from "@/utils";

function eingeklapptGemerkt() {
  try { return localStorage.getItem(SCHRITT_LEISTE_SCHLUESSEL) === "1"; } catch { return false; }
}

function WegKnopf({ weg, haupt, onKlick, knapp = false }) {
  if (!weg) return null;
  return (
    <button
      type="button"
      data-schritt-weg={haupt ? "haupt" : "neben"}
      data-weg-art={weg.art}
      onClick={() => onKlick(weg)}
      className={cn(
        "inline-flex items-center gap-2 whitespace-nowrap rounded-xl px-3.5 text-[13px] font-medium transition-colors",
        knapp ? "h-7" : "h-9",
        haupt ? "bg-teal/85 font-semibold text-shell hover:bg-teal/95" : "text-ink hover:bg-white/[0.06]"
      )}
    >
      {weg.weg === "claude" ? <ClaudeSymbol size={14} aria-hidden="true" className="shrink-0" data-claude-symbol /> : null}
      {weg.label}
    </button>
  );
}

// `satz=false`: der Satz steht schon daneben (Stellenseite: Zeile über der Liste; Startseite: Block "Offen" trägt ihn).
export default function SchrittLeiste({ ort, satz = true }) {
  const { chrome, navigateTo, copyPrompt, startJobsuche, refreshChrome, pushToast, openProfileOnboarding } = useApp();
  const [eingeklappt, setEingeklappt] = useState(eingeklapptGemerkt);
  const mcp = chrome.status?.mcp_connection?.status;
  const modell = schrittLeisteModell(chrome.workspace?.readiness, {
    claudeVerbunden: mcp === "connected" ? true : mcp === "disconnected" ? false : null,
  });
  if (!modell) return null;

  const umschalten = () => {
    const neu = !eingeklappt;
    setEingeklappt(neu);
    try { localStorage.setItem(SCHRITT_LEISTE_SCHLUESSEL, neu ? "1" : "0"); } catch { /* privat: nur fuer diese Sitzung */ }
  };

  const ausfuehren = async (weg) => {
    const was = wegAusfuehrung(weg);
    if (!was) return;
    if (was.tun === "seite") navigateTo(was.seite, was.intent);
    else if (was.tun === "prompt") await copyPrompt(was.prompt);
    else if (was.tun === "jobsuche") await startJobsuche();
    else if (was.tun === "browser_ueberspringen") {
      try {
        await putJson("/api/jobsuche/browser-quellen/ueberspringen", { ueberspringen: true });
        await refreshChrome?.();
      } catch (error) {
        pushToast?.(`Überspringen hat nicht geklappt: ${error.message}`, "danger");
      }
    }
  };

  // Der frühere Knopf "Setup fortsetzen" (Kopfzeile) geht hier auf: ist die Einrichtung begonnen und nicht fertig,
  // führt der Punkt "Einrichten" in sie zurück.
  const einrichtungOffen = Boolean(chrome.profileOnboarding?.started && !chrome.profileOnboarding?.completed);
  const zumPunkt = (punkt) => {
    if (punkt.id === "einrichten" && einrichtungOffen && openProfileOnboarding) {
      openProfileOnboarding();
      return;
    }
    const ziel = punktZiel(punkt);
    if (ziel) navigateTo(ziel.seite, ziel.intent);
  };

  return (
    <nav
      aria-label="Dein Weg durch die Bewerbung"
      data-schritt-leiste={ort}
      data-stufe={modell.stufe}
      data-eingeklappt={eingeklappt ? "ja" : "nein"}
      className={cn("glass-card rounded-2xl px-4", satz ? "py-3" : "py-0.5")}
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <ol className="flex min-w-0 flex-wrap items-center gap-1">
          {modell.punkte
            .filter((p) => !eingeklappt || p.zustand === "aktuell")
            .map((p, i) => (
              <li key={p.id} className="flex items-center gap-1">
                {i > 0 && !eingeklappt ? <span aria-hidden="true" className="px-0.5 text-muted/60">·</span> : null}
                <button
                  type="button"
                  data-schritt-punkt={p.id}
                  data-zustand={p.zustand}
                  aria-current={p.zustand === "aktuell" ? "step" : undefined}
                  aria-label={p.etikett}
                  title={p.etikett}
                  onClick={() => zumPunkt(p)}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-lg px-2 py-1 text-[13px] transition-colors hover:bg-white/[0.06]",
                    p.zustand === "aktuell" ? "bg-teal/15 font-semibold text-ink ring-1 ring-teal/40"
                      : p.zustand === "erledigt" ? "text-ink" : "text-muted"
                  )}
                >
                  <span aria-hidden="true" className={p.zustand === "erledigt" ? "text-teal" : undefined}>{p.zeichen}</span>
                  {p.name}
                </button>
              </li>
            ))}
        </ol>
        <div className="ml-auto flex flex-wrap items-center gap-1">
          <WegKnopf weg={modell.haupt} haupt knapp={!satz} onKlick={ausfuehren} />
          {eingeklappt ? null : <WegKnopf weg={modell.neben} knapp={!satz} onKlick={ausfuehren} />}
          <button
            type="button"
            onClick={umschalten}
            aria-expanded={!eingeklappt}
            data-schritt-umschalten
            title={eingeklappt ? "Weg ganz zeigen" : "Weg einklappen"}
            aria-label={eingeklappt ? "Weg ganz zeigen" : "Weg einklappen"}
            className="inline-flex h-7 w-7 items-center justify-center rounded-xl text-muted hover:bg-white/[0.06] hover:text-ink"
          >
            {eingeklappt ? <ChevronDown size={16} /> : <ChevronUp size={16} />}
          </button>
        </div>
      </div>
      {eingeklappt || !satz ? null : (
        <p className="mt-2 text-sm text-ink" data-schritt-satz>
          <span className="font-medium">{modell.titel}</span>
          {modell.begruendung && modell.begruendung !== modell.titel ? (
            <span className="text-muted"> {modell.begruendung}</span>
          ) : null}
        </p>
      )}
    </nav>
  );
}
