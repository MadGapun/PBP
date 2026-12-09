/**
 * OffenBlock — v1.7.31 (#976 G27, #982 G30, #983 G31)
 *
 * Der eine Block "Offen" auf dem Dashboard.
 *
 * Vorher stand dieselbe Lage dreimal auf einem Bildschirm, in drei
 * Zaehlweisen: eine rote Karte "2 Aufgaben ueberfaellig", darunter die
 * Headline "Es gibt ueberfaellige Nachfassaktionen", und darunter die
 * Zeile "Prioritaet 3 — Bei 2 Bewerbung(en) solltest du nachhaken".
 * Fachlich sind das zwei Toepfe, fuer den Menschen ist es eine Frage:
 * was muss ich tun. Er sah dreimal eine Zwei und musste selbst
 * herausfinden, dass es nicht dieselbe Zwei ist.
 *
 * Quelle ist /api/dashboard/offen und damit `services/aufgaben_sicht.py`
 * — dasselbe Nadeloehr wie der Aufgaben-Tab und das MCP-Tool
 * `aufgaben_uebersicht`. Nicht "dieselbe Logik wie", sondern dieselbe.
 *
 * Zeilenregel (#984): Titel, Datum oder Zahl, Herkunft. Kein
 * Beschreibungssatz, der den Titel in anderen Worten wiederholt. Der
 * leere Zustand ist eine Zeile, kein Rahmen.
 *
 * K17/#700 bleibt in der Sache: eine Nachfassung ist kein Termin. Die
 * Unterscheidung leistet die Herkunft an jeder Zeile — und nur Termine
 * tragen eine Uhrzeit.
 */
import { useCallback, useEffect, useState } from "react";
import { AlarmClock, BellRing, Calendar, Check, ClipboardList, Sparkles } from "lucide-react";

import { postJson } from "@/api";
import { useApp } from "@/app-context";
import { Button, Card } from "@/components/ui";
import { NICHTS_OFFEN } from "@/lib/dashboardRegeln";
import { ALLE_AUFGABEN, alleAufgabenText, vorschau } from "@/lib/arbeitsliste";
import { offenZeileZiel } from "@/lib/wege";

const HERKUNFT = {
  todo: { label: "Aufgabe", icon: ClipboardList, ton: "text-teal" },
  nachfass: { label: "Nachfassen", icon: BellRing, ton: "text-amber" },
  termin: { label: "Termin", icon: Calendar, ton: "text-sky" },
  // G24/#964: nur deklarierte Tokens. `text-violet` gibt es nicht —
  // Tailwind erzeugt dafuer keine Regel UND keinen Fehler.
  vorbereitung: { label: "Vorbereitung", icon: Sparkles, ton: "text-amber" },
};

const GRUPPEN = [
  { key: "ueberfaellig", label: "Überfällig", ton: "text-coral" },
  { key: "heute", label: "Heute", ton: "text-ink" },
  { key: "diese_woche", label: "Diese Woche", ton: "text-muted" },
];

function datumsLabel(eintrag) {
  const roh = String(eintrag.faellig_am || "");
  if (!roh) return "";
  const [jahr, monat, tag] = roh.split("-");
  if (!tag) return roh;
  const datum = `${tag}.${monat}.${jahr}`;
  // Nur Termine tragen eine Uhrzeit (K17/#700, Folgefehler K19 waren
  // Nachfassungen "um 02:00 Uhr").
  return eintrag.uhrzeit ? `${datum}, ${eintrag.uhrzeit} Uhr` : datum;
}

export default function OffenBlock({ navigateTo, refreshChrome, onPrompt, onAnzahl }) {
  const { pushToast } = useApp();
  const [block, setBlock] = useState(null);

  const laden = useCallback(() => {
    fetch("/api/dashboard/offen")
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (!d) return;
        setBlock(d);
        // Die Readiness-Karte darunter darf nicht wiederholen, was hier
        // schon steht (Nutzerhinweis 07.09.2026) — dafuer muss sie
        // wissen, ob dieser Block etwas zeigt.
        onAnzahl?.(d.anzahl || 0);
      })
      .catch(() => {});
  }, [onAnzahl]);

  useEffect(() => {
    laden();
  }, [laden]);

  async function abhaken(eintrag) {
    const pfade = {
      todo: `/api/tasks/${eintrag.id}/complete`,
      nachfass: `/api/follow-ups/${eintrag.id}/complete`,
    };
    const pfad = pfade[eintrag.herkunft];
    if (!pfad) return;
    try {
      await postJson(pfad, {});
      laden();
      refreshChrome?.();
    } catch (err) {
      // #1347: abgelehnt -> sagen, nicht still als erledigt verschwinden lassen
      pushToast?.(`Nicht abgehakt: ${err.message}`, "danger");
      laden();
    }
  }

  // #1171 (G85): eine Zeile fuehrt dorthin, wo man weiterarbeitet — eine Nachfassung oeffnet ihre
  // Bewerbung (Timeline mit Ansprechpartner, Stelle und Unterlagen), nicht nur die Aufgabenliste.
  function oeffnen(eintrag) {
    if (eintrag.herkunft === "vorbereitung" && eintrag.prompt) {
      return onPrompt?.(eintrag.prompt, eintrag);
    }
    const ziel = offenZeileZiel(eintrag);
    if (ziel) return navigateTo?.(ziel.seite, ziel.intent || undefined);
  }

  if (!block) return null;

  if (block.leer) {
    return (
      <Card className="rounded-2xl">
        <div className="flex items-center justify-between gap-3">
          <p className="text-sm text-muted">{NICHTS_OFFEN}</p>
          <Button size="sm" variant="ghost" onClick={() => navigateTo?.("aufgaben")}>
            {ALLE_AUFGABEN}
          </Button>
        </div>
      </Card>
    );
  }

  // #1174: die KARTE bleibt ruhig. Rot ist nur, was ueberfaellig ist: die Gruppenueberschrift und das Datum ihrer Zeilen. Vorher
  // faerbte „irgendetwas ueberfaellig“ Rahmen, Hintergrund und Symbol des ganzen Blocks (seit v1.7.31, als die Listen
  // zusammengelegt wurden) — der Block las sich immer wie eine Warnung, auch wenn die meisten Zeilen gar nichts Eiliges waren.
  // G64 (#1087 D1): eine Vorschau, keine zweite Arbeitsliste. Die
  // massgebliche Liste ist der Aufgaben-Tab; hier stehen hoechstens fuenf
  // Zeilen, der Rest wird am Knopf gezaehlt (auch "später").
  const kurz = vorschau(block.gruppen, GRUPPEN.map((g) => g.key));
  const weitere = kurz.weitere + (block.spaeter_anzahl || 0);

  return (
    <Card className="rounded-2xl" data-offen-karte>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <AlarmClock size={16} className="text-muted" data-offen-symbol />
          <h2 className="text-sm font-semibold text-ink">Offen</h2>
          {block.neu_anzahl > 0 ? (
            <span className="rounded-full bg-teal/15 px-2 py-px text-xs font-bold text-teal">
              {block.neu_anzahl} neu
            </span>
          ) : null}
        </div>
        <Button size="sm" variant="ghost" onClick={() => navigateTo?.("aufgaben")}>
          {alleAufgabenText(weitere)}
        </Button>
      </div>

      {/* `grid-cols-1`, nicht nur `grid`: ohne explizite Spalte bekommt
          ein Grid-Item `min-width: auto` und kann nicht unter seine
          Mindestbreite schrumpfen — die Zeilen liefen dann rechts aus
          der Karte heraus. Derselbe Fehler wie eine Ebene hoeher in
          DashboardPage. */}
      <div className="mt-3 grid grid-cols-1 gap-3">
        {GRUPPEN.map(({ key, label, ton }) => {
          const zeilen = kurz.gruppen[key] || [];
          if (!zeilen.length) return null;
          return (
            <div key={key}>
              <p className={`text-xs font-semibold uppercase tracking-[0.14em] ${ton}`} data-offen-gruppe={key}>
                {label}
              </p>
              <ul className="mt-1.5 min-w-0 space-y-1">
                {zeilen.map((e) => {
                  const meta = HERKUNFT[e.herkunft] || HERKUNFT.todo;
                  const Icon = meta.icon;
                  const abhakbar = e.herkunft === "todo" || e.herkunft === "nachfass";
                  return (
                    <li
                      key={`${e.herkunft}-${e.id}`}
                      className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5 text-sm text-ink sm:flex-nowrap"
                    >
                      {abhakbar ? (
                        <button aria-label="Erledigt"
                          type="button"
                          title="Erledigt"
                          onClick={() => abhaken(e)}
                          className="shrink-0 rounded-md border border-teal/40 bg-teal/10 p-0.5 text-teal hover:bg-teal/25"
                        >
                          <Check size={12} />
                        </button>
                      ) : (
                        <Icon size={13} className={`shrink-0 ${meta.ton}`} />
                      )}
                      <button
                        type="button"
                        onClick={() => oeffnen(e)}
                        data-offen-zeile={e.herkunft}
                        title={e.firma ? `${e.titel} — ${e.firma}` : e.titel}
                        className="min-w-0 flex-1 basis-40 truncate text-left hover:text-sky"
                      >
                        {/* #985: "Was hat sich getan" als Marke an der
                            Zeile statt als eigener Block — die Auskunft
                            steht dort, wo man ohnehin hinschaut. */}
                        {e.neu ? (
                          <span className="mr-1.5 rounded bg-teal/20 px-1 py-px text-xs font-bold uppercase tracking-[0.08em] text-teal">
                            neu
                          </span>
                        ) : null}
                        <span className="font-medium">{e.titel}</span>
                        {/* #1266 B5: steht die Firma schon im Titel („Nachfassen: Firma — Stelle“), nicht ein zweites Mal */}
                        {e.firma && !String(e.titel || "").includes(e.firma) ? <span className="text-muted"> — {e.firma}</span> : null}
                      </button>
                      <span className={`shrink-0 text-xs ${key === "ueberfaellig" ? "text-coral" : "text-muted"}`} data-offen-datum={key}>
                        {datumsLabel(e)}
                      </span>
                      <span className="shrink-0 text-xs uppercase tracking-[0.1em] text-muted">
                        {meta.label}
                      </span>
                    </li>
                  );
                })}
              </ul>
            </div>
          );
        })}
      </div>
    </Card>
  );
}
