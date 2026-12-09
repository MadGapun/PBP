/**
 * Ein einklappbarer Dashboard-Bereich — v1.7.35 (#985)
 *
 * Nutzerwunsch vom 07.09.2026:
 *
 *   "Ich haette gerne das ganze Kapitel einklappbar. [...] manche wollen
 *   es, andere nicht. manche zum anklicken, manche offen."
 *
 * Und dazu: an- und abschaltbar sowie sortierbar, damit sich jeder sein
 * eigenes Dashboard zusammenstellt.
 *
 * Der Zustand liegt beim Nutzer (`profile_settings`), nicht im Browser:
 * er soll den Rechner ueberleben, nicht nur die Sitzung. Deshalb meldet
 * die Komponente jede Aenderung nach oben, statt selbst zu speichern.
 */
import { ChevronDown, ChevronRight } from "lucide-react";

export default function DashboardBereich({
  titel, offen, onUmschalten, kopfZusatz, children,
}) {
  if (offen) {
    return (
      // G71: rendert der Inhalt nichts, blendet `.dashboard-bereich` in
      // styles.css den Bereich samt Griff aus — sonst stand ein einsamer
      // Pfeil auf der Seite.
      <section className="dashboard-bereich group/bereich relative min-w-0">
        {/* Ausgeklappt traegt der Inhalt seine eigene Ueberschrift —
            ein zweiter Titel darueber waere die Wiederholung, gegen die
            das Dashboard gerade aufgeraeumt wurde (#976, #984).
            #1266 B5: Der Griff stand als einzelner Pfeil ohne Wort in
            einer eigenen Zeile ueber jedem Bereich. Er sitzt jetzt im
            Abstand ZWISCHEN den Bereichen (kostet keine Zeile), und sein
            Name erscheint, sobald die Maus ueber dem Bereich steht oder
            der Griff den Fokus hat. */}
        <div className="absolute -top-[1.25rem] left-1 flex h-4 items-center gap-2" data-bereich-griff>
          {/* #1013: Symbol statt Text — dieselbe Form wie die uebrigen
              Meta-Bedienelemente der Karten. Der Name steht im
              `aria-label`, sonst waere der Knopf fuer Tastatur- und
              Screenreader-Bedienung namenlos. */}
          <button
            type="button"
            onClick={onUmschalten}
            aria-label={`${titel} einklappen`}
            title={`${titel} einklappen`}
            className="flex h-4 items-center gap-1 rounded text-xs leading-none text-muted transition hover:text-ink focus-visible:text-ink"
          >
            <ChevronDown size={12} />
            <span aria-hidden="true" className="opacity-0 transition-opacity group-hover/bereich:opacity-100 [button:focus-visible_&]:opacity-100">
              {titel}
            </span>
          </button>
          {kopfZusatz}
        </div>
        {children}
      </section>
    );
  }

  return (
    <section className="min-w-0">
      <button
        type="button"
        onClick={onUmschalten}
        className="glass-tab flex w-full items-center gap-2 rounded-xl px-4 py-2.5 text-left transition"
        title={`${titel} ausklappen`}
      >
        <ChevronRight size={14} className="shrink-0 text-muted" />
        <span className="text-[13px] font-semibold text-ink/80">{titel}</span>
        {kopfZusatz ? (
          <span className="ml-auto text-xs text-muted">{kopfZusatz}</span>
        ) : null}
      </button>
    </section>
  );
}
