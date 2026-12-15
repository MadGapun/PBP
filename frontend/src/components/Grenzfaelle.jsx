// #1483: Grenzfälle als eigener Dashboard-Bereich (bis 1.9.0-beta.5 Teil von „Offen“, nicht abschalt- und nicht einklappbar).
//
// Ein Grenzfall (#1288) ist eine Stelle, die Claude an einer harten Grenze aussortiert hat - Entfernung, Vertragsform oder
// Gehalt, JEDER Grund eine solche Grenze -, obwohl sie fachlich passt. Die Definition steht einmal im Server
// (`browser_uebernahme.ist_grenzfall`); hier steht nur, was der Mensch damit tut:
//
// * „Zurückholen“: PBP lag falsch, die Stelle wird wieder aktiv (lernt als „passt“).
// * „Stimmt so“ / „Alle bestätigen“: PBP lag richtig. Die Stelle bleibt aussortiert, Grund bleibt, die Entscheidung wird
//   die des Menschen (Herkunft „ich“) und zählt in Statistik und Lernen wie eine eigene Aussortierung. Danach verlässt sie
//   die Liste - vorher blieb jede bestätigte Zeile für immer stehen.
//
// Die Daten lädt die Seite (`/api/stellen/zu-pruefen`, dieselbe Antwort wie die Karte „Stellen zu prüfen“), weil die Zahl
// auch im eingeklappten Kopf steht, wo dieser Inhalt nicht gerendert wird.

import { useState } from "react";
import { CheckCheck, Check, RotateCcw, Scale } from "lucide-react";

import { postJson } from "@/api";
import { Button, Card } from "@/components/ui";
import { grundText } from "@/lib/anzeige";
import { URTEIL_TEXT } from "@/lib/stellenKarte";

export function grenzfallTitel(anzahl) {
  const n = Number(anzahl) || 0;
  return n === 1 ? "1 Grenzfall" : `${n} Grenzfälle`;
}

export default function Grenzfaelle({ daten, onNeuLaden, pushToast }) {
  const [beschaeftigt, setBeschaeftigt] = useState("");
  const anzahl = Number(daten?.grenzfaelle_anzahl) || 0;
  const liste = Array.isArray(daten?.grenzfaelle) ? daten.grenzfaelle : [];
  if (!anzahl) return null;

  const melden = (text, ton) => { if (typeof pushToast === "function") pushToast(text, ton); };

  const zurueckholen = async (hash) => {
    setBeschaeftigt(hash);
    try {
      await postJson("/api/jobs/restore", { hash });
      await onNeuLaden?.();
    } catch {
      melden("Zurückholen hat nicht geklappt. Unter Stellen › Aussortiert geht es ebenfalls.", "danger");
    } finally {
      setBeschaeftigt("");
    }
  };

  const bestaetigen = async (hashes, kennung) => {
    setBeschaeftigt(kennung);
    try {
      const erg = await postJson("/api/stellen/grenzfaelle/bestaetigen", { hashes });
      const n = Array.isArray(erg?.bestaetigt) ? erg.bestaetigt.length : 0;
      if (n > 1) melden(`${n} Grenzfälle bestätigt. Sie bleiben aussortiert und zählen als deine Entscheidung.`, "success");
      await onNeuLaden?.();
    } catch {
      melden("Bestätigen hat nicht geklappt. Versuch es gleich noch einmal.", "danger");
    } finally {
      setBeschaeftigt("");
    }
  };

  return (
    <Card className="rounded-2xl" data-grenzfaelle>
      <div className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="flex items-center gap-2 text-sm text-ink" data-grenzfaelle-kopf>
            <Scale size={16} className="text-amber" aria-hidden="true" />
            <span>
              <strong>{grenzfallTitel(anzahl)}</strong>
              <span className="text-muted"> — Claude hat sie an einer harten Grenze aussortiert (Entfernung, Vertragsform oder Gehalt), fachlich passen sie. Stimmt das?</span>
            </span>
          </p>
          {liste.length > 1 ? (
            <Button
              size="sm"
              variant="secondary"
              disabled={Boolean(beschaeftigt)}
              onClick={() => bestaetigen(liste.map((s) => s.hash), "alle")}
              title="Alle angezeigten Grenzfälle bleiben aussortiert und zählen als deine Entscheidung"
              data-grenzfaelle-alle
            >
              <CheckCheck size={14} aria-hidden="true" />
              Alle bestätigen
            </Button>
          ) : null}
        </div>
        <ul className="divide-y divide-white/5 rounded-xl border border-amber/20">
          {liste.map((stelle) => (
            <li key={stelle.hash} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2" data-grenzfall>
              <span className="min-w-0 text-sm text-ink">
                <strong className="font-medium">{stelle.titel || "Ohne Titel"}</strong>
                {stelle.firma ? <span className="text-muted"> · {stelle.firma}</span> : null}
                {stelle.urteil ? <span className="text-muted"> · {URTEIL_TEXT[stelle.urteil] || stelle.urteil}</span> : null}
                <span className="block text-[13px] text-muted">
                  {stelle.warum || grundText(stelle.grund)}
                </span>
              </span>
              <span className="flex shrink-0 items-center gap-2">
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={Boolean(beschaeftigt)}
                  onClick={() => bestaetigen([stelle.hash], stelle.hash)}
                  title="Bleibt aussortiert und zählt als deine Entscheidung"
                  data-grenzfall-stimmt
                >
                  <Check size={14} aria-hidden="true" />
                  Stimmt so
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={Boolean(beschaeftigt)}
                  onClick={() => zurueckholen(stelle.hash)}
                  title="Wieder in die aktiven Stellen holen"
                  data-grenzfall-zurueck
                >
                  <RotateCcw size={14} aria-hidden="true" />
                  Zurückholen
                </Button>
              </span>
            </li>
          ))}
        </ul>
        <p className="text-[13px] text-muted">
          Bestätigte Stellen bleiben aussortiert und lassen sich unter Stellen › Aussortiert jederzeit zurückholen.
        </p>
      </div>
    </Card>
  );
}
