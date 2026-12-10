/**
 * Aufgaben-Bereich (#814/#815, D35, v1.7.12).
 *
 * PBP hatte Aufgaben, aber keinen Ort, an dem sie leben: kein Menue,
 * keine Gesamtsicht, kein Anlegen ohne Bewerbung. 5 Aufgaben auf 94
 * Bewerbungen war kein Nutzungsmuster, sondern ein Zugangsproblem —
 * und die beiden am laengsten festhaengenden Bewerbungen waren exakt
 * die mit den aeltesten unsichtbaren Nachfassungen.
 *
 * Eine Liste ueber alle drei Toepfe (Todos, Nachfassungen, Termine),
 * gruppiert nach Faelligkeit, bedienbar aus der Zeile.
 */
import { useCallback, useContext, useEffect, useId, useRef, useState } from "react";
import { Button, DatumFeld, useDialogFokus } from "@/components/ui";
import { Check, ClipboardCopy, Clock3, Plus, RotateCcw, Trash2, X } from "lucide-react";
import { api, deleteRequest, patchJson, postJson, putJson } from "@/api";
import { AppContext } from "@/app-context";
import { datumText, klartext } from "@/lib/anzeige";
import { SPRUNG_WORT, zuBewerbung } from "@/lib/wege";
import { aufgabeLeiste } from "@/lib/wegleiste";
import WegLeiste from "@/components/WegLeiste";
import VideoVerweis from "@/components/VideoVerweis";

const GRUPPEN = [
  ["ueberfaellig", "Überfällig", "text-coral"],
  ["heute", "Heute", "text-amber"],
  ["diese_woche", "Diese Woche", "text-sky"],
  ["spaeter", "Später", "text-muted"],
  ["ohne_faelligkeit", "Ohne Fälligkeit", "text-muted"],
];

const HERKUNFT_BADGE = {
  todo: ["Aufgabe", "bg-teal/15 text-teal"],
  nachfass: ["Nachfassen", "bg-amber/15 text-amber"],
  termin: ["Termin", "bg-sky/15 text-sky"],
  // G65 (#1087 D2): ohne diesen Eintrag trug die Vorbereitung ein "?".
  vorbereitung: ["Vorbereitung", "bg-amber/15 text-amber"],
};

/**
 * Qualifizierte Kennung einer Aufgabe (#964, v1.7.24).
 *
 * Eine nackte ID reicht nicht: Aufgaben und Nachfassungen liegen in
 * getrennten Tabellen, beide IDs sind achtstellig hexadezimal und
 * damit nicht unterscheidbar. Wer nur "cf8dffcf" kopiert, kann daraus
 * nicht ableiten, ob todo_bearbeiten oder follow_up_bearbeiten
 * zustaendig ist.
 */
function kennung(e) {
  const art = (HERKUNFT_BADGE[e?.herkunft] || ["Eintrag"])[0];
  return `${art} ${e?.id || "?"}`;
}

export default function TasksPage() {
  const { navigateTo, copyPrompt, geloeschtMitRueckweg, intent, clearIntent } = useContext(AppContext) || {};
  const [daten, setDaten] = useState(null);
  const [statusFilter, setStatusFilter] = useState("offen");
  const [neuOffen, setNeuOffen] = useState(false);
  const [neuTitel, setNeuTitel] = useState("");
  const [neuBeschreibung, setNeuBeschreibung] = useState("");
  const [neuFaellig, setNeuFaellig] = useState("");
  const [neuBewerbung, setNeuBewerbung] = useState("");
  const [bewerbungen, setBewerbungen] = useState([]);
  // #1262: alle Bewerbungen (auch abgeschlossene) - die Weg-Leiste einer Aufgabe braucht deren Stelle und Titel
  const [alleBewerbungen, setAlleBewerbungen] = useState([]);
  // #1262: woher der Sprung zu einer Aufgabe kam (Rückweg der Weg-Leiste) - gilt nur für diese Aufgabe
  const [aufgabeVon, setAufgabeVon] = useState({ id: "", von: null });
  const [detail, setDetail] = useState(null);
  const [kopiert, setKopiert] = useState("");
  const [fehler, setFehler] = useState("");
  // #964 Befund 3: offene Zusage aus #814 — Titel, Beschreibung und Typ
  // sollten nachtraeglich aenderbar sein. Die MCP-Seite konnte das
  // laengst (todo_bearbeiten / follow_up_bearbeiten), nur die
  // Oberflaeche fehlte; der Endpunkt PATCH /api/tasks/{id} wird fuers
  // Verschieben schon benutzt.
  const [bearbeiten, setBearbeiten] = useState(null);
  // G71 (#1087 H2): das Detail ist ein Dialog.
  const detailRef = useRef(null);
  const detailTitelId = useId();
  useDialogFokus(detailRef, Boolean(detail), () => { setDetail(null); setBearbeiten(null); });
  const [speichert, setSpeichert] = useState(false);

  const laden = useCallback(async () => {
    try {
      const res = await api(`/api/aufgaben?status=${statusFilter}`);
      setDaten(res);
      setFehler("");
    } catch (e) {
      setFehler(`Aufgaben konnten nicht geladen werden: ${e.message}`);
    }
  }, [statusFilter]);

  useEffect(() => { laden(); }, [laden]);
  useEffect(() => {
    api("/api/applications?limit=500&include_archived=true").then((r) => {
      const liste = Array.isArray(r) ? r : (r?.applications || []);
      setAlleBewerbungen(liste);
      setBewerbungen(liste.filter((a) =>
        !["abgelehnt", "abgelaufen", "zurueckgezogen", "angenommen"]
          .includes(a.status)));
    }).catch(() => {});
  }, []);

  // #1262: ein Sprung mit Kennung (`#aufgaben/<id>`, ein Treffer der Suche, der Rückweg einer Weg-Leiste) öffnet GENAU diese
  // Aufgabe. Steht sie nicht unter den offenen, sucht die Seite einmal unter allen.
  useEffect(() => {
    if (intent?.page !== "aufgaben" || !intent.aufgabeId || !daten) return;
    const id = String(intent.aufgabeId);
    const eintrag = Object.values(daten.gruppen || {}).flat().find((e) => String(e.id) === id);
    if (!eintrag && statusFilter !== "alle") {
      setStatusFilter("alle");
      return;
    }
    const von = intent.von || null;
    clearIntent?.();
    if (!eintrag) {
      setFehler("Diese Aufgabe gibt es nicht mehr.");
      return;
    }
    setAufgabeVon({ id: eintrag.id, von });
    setDetail(eintrag);
  }, [intent, daten]);

  async function anlegen() {
    if (!neuTitel.trim()) return;
    try {
      await postJson("/api/tasks", {
        titel: neuTitel.trim(),
        beschreibung: neuBeschreibung,
        faellig_am: neuFaellig || null,
        application_id: neuBewerbung || null,
      });
      setNeuTitel(""); setNeuBeschreibung(""); setNeuFaellig("");
      setNeuBewerbung(""); setNeuOffen(false);
      await laden();
    } catch (e) {
      setFehler(`Anlegen fehlgeschlagen: ${e.message}`);
    }
  }

  async function aktion(eintrag, was) {
    try {
      if (eintrag.herkunft === "todo") {
        if (was === "erledigt") await postJson(`/api/tasks/${eintrag.id}/complete`, {});
        else if (was === "hinfaellig") await postJson(`/api/tasks/${eintrag.id}/hinfaellig`, {});
        else if (was === "reopen") await postJson(`/api/tasks/${eintrag.id}/reopen`, {});
        else if (was === "loeschen") {
          const antwort = await deleteRequest(`/api/tasks/${eintrag.id}`);
          geloeschtMitRueckweg(antwort, "Aufgabe gelöscht.", laden);
        }
      } else if (eintrag.herkunft === "nachfass") {
        if (was === "erledigt") await postJson(`/api/follow-ups/${eintrag.id}/complete`, {});
        // #980: hier stand ein Aufruf auf `.../obsolete` — eine Route,
        // die es nie gab — mit einem catch-Fallback auf `.../complete`.
        // Wer eine Nachfassung als hinfaellig markierte, speicherte sie
        // damit still als ERLEDIGT: falscher Datensatz, keine
        // Fehlermeldung, und die Zeile zaehlte danach in den
        // Reaktionszeiten (D29) als durchgefuehrte Nachfassung.
        // Ein Fallback, der eine andere Bedeutung speichert, ist keine
        // Fehlertoleranz. Die richtige Route ist `dismiss` — der
        // Kalender-Tab ruft sie seit jeher korrekt auf.
        else if (was === "hinfaellig") await postJson(`/api/follow-ups/${eintrag.id}/dismiss`, {});
      }
      await laden();
    } catch (e) {
      setFehler(`Aktion fehlgeschlagen: ${e.message}`);
    }
  }

  async function verschieben(eintrag, datum) {
    if (!datum) return;
    try {
      if (eintrag.herkunft === "todo") {
        await patchJson(`/api/tasks/${eintrag.id}`, { faellig_am: datum });
      } else if (eintrag.herkunft === "nachfass") {
        // #980: `.../reschedule` existiert nicht — das Verschieben einer
        // Nachfassung endete seit v1.7.12 in HTTP 404. Der Handler heisst
        // `api_follow_up_reschedule` (#453), haengt aber an PUT auf die
        // Ressource selbst. Dieselbe Datei nutzt sie ein paar Zeilen
        // weiter unten bereits richtig.
        await putJson(`/api/follow-ups/${eintrag.id}`,
          { scheduled_date: datum });
      }
      await laden();
    } catch (e) {
      setFehler(`Verschieben fehlgeschlagen: ${e.message}`);
    }
  }

  function springeZurBewerbung(eintrag) {
    if (!eintrag.bewerbung_id || !navigateTo) return;
    // #815: Sprung in den Kontext — Bewerbungen-Tab + Timeline oeffnen
    navigateTo("bewerbungen", { applicationId: eintrag.bewerbung_id, focus: "timeline" });
  }

  // #1262: die Kopie für Claude - Kennung und, wo es ihn gibt, der fertige Auftrag (eine Quelle für Zeile und Weg-Leiste)
  async function fuerClaudeKopieren(e) {
    const text = e.claude_prompt ? `${kennung(e)}

${e.claude_prompt}` : kennung(e);
    if (e.claude_prompt) return copyPrompt(text, { erfolg: "Kennung und Auftrag kopiert — in Claude Desktop einfügen." });
    try { await navigator.clipboard.writeText(kennung(e)); return true; } catch { return false; }
  }

  const zeile = (e) => {
    const [label, badgeCls] = HERKUNFT_BADGE[e.herkunft] || ["Aufgabe", ""];
    return (
      <div key={`${e.herkunft}-${e.id}`}
        className="group flex min-w-0 items-start gap-2 rounded-lg border border-white/5 bg-white/[0.03] px-3 py-2 hover:bg-white/[0.05]"
        /* #1122: ohne min-w-0 ist die Zeile so breit wie ihr laengster Titel
           und schiebt die Knoepfe rechts aus dem Fenster (1433 px Inhalt bei
           961 px Sichtbereich). Gemessen und einzeln gegengeprueft; die
           Wurzel (grid-cols) und die Gruppe brauchen es nicht. */>
        {e.herkunft !== "termin" && e.status !== "erledigt" && (
          <button aria-label="Erledigt"
            onClick={() => aktion(e, "erledigt")}
            title="Erledigt"
            className="mt-0.5 shrink-0 rounded-md border border-teal/30 bg-teal/10 p-1 text-teal hover:bg-teal/25">
            <Check size={13} />
          </button>
        )}
        {e.status === "erledigt" && (
          <button aria-label="Wieder öffnen"
            onClick={() => aktion(e, "reopen")}
            title="Wieder öffnen"
            className="mt-0.5 shrink-0 rounded-md border border-white/10 p-1 text-muted hover:text-ink">
            <RotateCcw size={13} />
          </button>
        )}
        <div className="min-w-0 flex-1 cursor-pointer" onClick={() => setDetail(e)}>
          <div className="flex flex-wrap items-center gap-2">
            <span className={`rounded px-1.5 py-px text-xs font-bold ${badgeCls}`}>{label}</span>
            <span className={`truncate text-sm ${e.status === "erledigt" ? "text-muted line-through" : "text-ink"}`}>{e.titel}</span>
          </div>
          {/* #945: Die Beschreibung gehoert in die Zeile. Wer nur Firma
              und Datum sieht, faengt an zu suchen — genau das war die
              Beobachtung, die zu diesem Issue gefuehrt hat. */}
          {e.beschreibung ? (
            <p className="mt-0.5 line-clamp-2 text-xs text-muted [overflow-wrap:anywhere]">{e.beschreibung}</p>
          ) : null}
          {e.ueberholt ? (
            <p className="mt-0.5 text-xs text-amber [overflow-wrap:anywhere]">{e.ueberholt_grund}</p>
          ) : null}
          <p className="mt-0.5 text-xs text-muted">
            {e.firma ? <span className="mr-2">{e.firma}</span> : null}
            {/* #1171 (G85): ein Klick zur Bewerbung — vorher erst die Zeile, dann im Dialog „Zur Bewerbung“ (zwei Klicks). */}
            {e.bewerbung_id ? (
              <button type="button" data-aufgabe-zur-bewerbung={e.bewerbung_id}
                className="mr-2 text-sky underline-offset-2 hover:underline"
                onClick={(ev) => { ev.stopPropagation(); springeZurBewerbung(e); }}>
                {SPRUNG_WORT.bewerbung}
              </button>
            ) : null}
            {e.faellig_am ? (
              <span className={e.ueberfaellig_seit_tagen ? "font-semibold text-coral" : ""}>
                {e.ueberfaellig_seit_tagen
                  ? (e.ueberfaellig_seit_tagen === 1 ? "überfällig seit 1 Tag" : `überfällig seit ${e.ueberfaellig_seit_tagen} Tagen`)
                  : `fällig ${datumText(e.faellig_am)}`}
              </span>
            ) : null}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {e.herkunft !== "termin" && e.status !== "erledigt" && (
            <>
              <DatumFeld
                beimVerlassen
                value=""
                title="Verschieben (TT.MM.JJJJ, dann Enter)"
                aria-label="Verschieben auf"
                className="w-[7.5rem] rounded border border-white/10 bg-shell/60 px-1 py-0.5 text-xs text-muted"
                onClick={(ev) => ev.stopPropagation()}
                onChange={(iso) => verschieben(e, iso)}
              />
              <button aria-label="Hinfällig (gegenstandslos geworden)"
                onClick={() => aktion(e, "hinfaellig")}
                title="Hinfällig (gegenstandslos geworden)"
                className="rounded p-1 text-muted hover:bg-white/10 hover:text-ink">
                <X size={13} />
              </button>
            </>
          )}
          {/* #964: Der Knopf kopiert jetzt IMMER etwas. Vorher wurde er
              nur bei vorhandenem claude_prompt gerendert — und den gibt
              es im echten Bestand ausschliesslich fuer Nachfassungen.
              Auf einer frei angelegten Aufgabe gab es also gar keinen
              Kopier-Knopf, und der Nutzer konnte im Chat nicht auf sie
              zeigen. */}
          <button
            onClick={async (ev) => {
              ev.stopPropagation();
              const text = e.claude_prompt
                ? `${kennung(e)}

${e.claude_prompt}`
                : kennung(e);
              // G72 (#1087 E4): ein Auftrag fuer Claude geht ueber
              // copyPrompt; die reine Kennung ist eine ID-Kopie.
              let ok = true;
              if (e.claude_prompt) {
                ok = await copyPrompt(text, { erfolg: "Kennung und Auftrag kopiert — in Claude Desktop einfügen." });
              } else {
                try { await navigator.clipboard.writeText(kennung(e)); } catch { ok = false; }
              }
              if (ok) {
                setKopiert(e.id);
                setTimeout(() => setKopiert(""), 2000);
              }
            }}
            title={e.claude_prompt
              ? "Kennung und fertigen Claude-Auftrag kopieren"
              : "Kennung kopieren (für den Chat)"}
            className="rounded p-1 text-muted hover:bg-white/10 hover:text-teal">
            {kopiert === e.id ? <Check size={13} className="text-teal" /> : <ClipboardCopy size={13} />}
          </button>
          {e.herkunft === "todo" && (
            <button
              onClick={() => aktion(e, "loeschen")}
              title="Löschen"
              className="rounded p-1 text-muted hover:bg-coral/15 hover:text-coral">
              <Trash2 size={13} />
            </button>
          )}
        </div>
      </div>
    );
  };

  return (
    <div className="mx-auto grid max-w-4xl gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Clock3 size={18} className="text-teal" />
          <h2 className="text-lg font-semibold text-ink">Aufgaben</h2>
          {/* #1418 Stufe 3: Nachfassen, Antworten, Termine */}
          <VideoVerweis thema="alltag" className="ml-2" />
          {daten?.ueberfaellig_anzahl > 0 && (
            <span className="rounded-full bg-coral/15 px-2 py-px text-xs font-bold text-coral">
              {daten.ueberfaellig_anzahl} überfällig
            </span>
          )}
        </div>
        <div className="flex items-center gap-2">
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="rounded-lg border border-white/10 bg-shell/60 px-2 py-1 text-sm text-ink">
            <option value="offen">Offene</option>
            <option value="erledigt">Erledigte</option>
            <option value="alle">Alle</option>
          </select>
          {/* U8 (#1170): der Knopf war ein blasses Teal auf Teal und sah deaktiviert aus — er ist der einzige Weg, hier selbst etwas anzulegen. */}
          <Button size="sm" onClick={() => setNeuOffen((v) => !v)}>
            <Plus size={14} /> Neue Aufgabe
          </Button>
        </div>
      </div>

      {fehler && <p className="rounded-lg bg-coral/10 px-3 py-2 text-sm text-coral">{fehler}</p>}

      {neuOffen && (
        <div className="grid gap-2 rounded-xl border border-teal/20 bg-teal/5 p-4">
          <input
            autoFocus
            placeholder="Was ist zu tun?"
            value={neuTitel}
            onChange={(e) => setNeuTitel(e.target.value)}
            className="rounded-lg border border-white/10 bg-shell/60 px-3 py-2 text-sm text-ink outline-none focus:border-teal/40"
          />
          <textarea
            rows={2}
            placeholder="Details (optional) — an wen, worauf bezogen, welcher Kanal"
            value={neuBeschreibung}
            onChange={(e) => setNeuBeschreibung(e.target.value)}
            className="rounded-lg border border-white/10 bg-shell/60 px-3 py-2 text-sm text-ink outline-none focus:border-teal/40"
          />
          <div className="flex flex-wrap items-center gap-2">
            <DatumFeld value={neuFaellig} aria-label="Fällig am"
              onChange={(iso) => setNeuFaellig(iso)}
              className="rounded-lg border border-white/10 bg-shell/60 px-2 py-1.5 text-sm text-ink" />
            <select value={neuBewerbung}
              onChange={(e) => setNeuBewerbung(e.target.value)}
              className="min-w-0 flex-1 truncate rounded-lg border border-white/10 bg-shell/60 px-2 py-1.5 text-sm text-ink">
              <option value="">Ohne Bewerbungsbezug (freie Aufgabe)</option>
              {bewerbungen.map((a) => (
                <option key={a.id} value={a.id}>{a.company} — {a.title}</option>
              ))}
            </select>
            <button onClick={anlegen}
              className="rounded-lg bg-teal/25 px-4 py-1.5 text-sm font-semibold text-teal hover:bg-teal/35">
              Anlegen
            </button>
          </div>
        </div>
      )}

      {!daten && !fehler && <p className="text-sm text-muted">Lade…</p>}

      {daten && GRUPPEN.map(([key, label, cls]) => {
        const liste = daten.gruppen?.[key] || [];
        if (!liste.length) return null;
        return (
          <section key={key} className="grid gap-1.5">
            <h3 className={`text-xs font-bold uppercase tracking-[0.2em] ${cls}`}>
              {label} ({liste.length})
            </h3>
            {liste.map(zeile)}
          </section>
        );
      })}

      {daten && daten.anzahl === 0 && (
        <p data-aufgaben-leer className="rounded-xl border border-white/5 bg-white/[0.02] px-4 py-6 text-center text-sm text-muted">
          {/* U8 (#1170): ein Neuling erfuhr hier nicht, woher Aufgaben kommen. */}
          {statusFilter === "offen"
            ? "Nichts offen. Aufgaben entstehen aus deinen Bewerbungen (etwa die Nachfassung eine Woche nach dem Absenden) und aus Terminen; eigene legst du oben mit „Neue Aufgabe“ an. Was fällig wird, steht hier und im Dashboard unter „Offen“."
            : "Keine Einträge in dieser Ansicht."}
        </p>
      )}

      {detail && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
          onClick={() => setDetail(null)}>
          {/* #964 Befund 1: das Panel trug 'bg-panelstrong' — ein Token, das im
              Design-System nicht existiert. Tailwind erzeugt fuer eine
              unbekannte Farbe keine Regel und meldet auch keinen
              Fehler; das Overlay hatte deshalb GAR KEINEN Hintergrund,
              und die Liste dahinter schien durch den Aufgabentext.
              max-h/overflow ergaenzt, damit lange Beschreibungen im
              Panel bleiben statt herauszulaufen. */}
          <div ref={detailRef} role="dialog" aria-modal="true" aria-labelledby={detailTitelId} tabIndex={-1}
            className="flex max-h-[85vh] w-full max-w-lg flex-col overflow-hidden rounded-xl border border-white/10 bg-panelstrong shadow-2xl outline-none"
            onClick={(e) => e.stopPropagation()}>
            <div className="flex items-start justify-between gap-3 p-5 pb-0">
              <h3 id={detailTitelId} className="text-base font-semibold text-ink">{detail.titel}</h3>
              <button type="button" aria-label="Schließen" onClick={() => { setDetail(null); setBearbeiten(null); }}
                className="rounded p-1 text-muted hover:text-ink"><X size={16} /></button>
            </div>
            {/* #1262: dieselbe Weg-Leiste wie bei Stelle und Bewerbung - ein Klick zur Bewerbung, zur Stelle, zur Firma */}
            {(() => {
              const bew = alleBewerbungen.find((a) => a.id === detail.bewerbung_id) || null;
              const schliessen = () => { setDetail(null); setBearbeiten(null); };
              return (
                <WegLeiste
                  className="mt-3"
                  leiste={aufgabeLeiste({
                    bewerbungId: detail.bewerbung_id || "",
                    bewerbungLabel: bew?.title ? `Bewerbung: ${bew.title}` : "",
                    jobHash: bew?.job_hash || "",
                    firma: detail.firma || bew?.company || "",
                    herkunft: detail.herkunft,
                    status: detail.status,
                    hatClaudeAuftrag: Boolean(detail.claude_prompt),
                  })}
                  selbst={{ seite: "aufgaben", intent: { aufgabeId: detail.id }, label: `Aufgabe: ${detail.titel || "ohne Titel"}` }}
                  von={aufgabeVon.id === detail.id ? aufgabeVon.von : null}
                  onVerlassen={schliessen}
                  onZurueck={schliessen}
                  onAktion={async (was) => {
                    if (was === "erledigt") { await aktion(detail, "erledigt"); schliessen(); }
                    else if (was === "nachfassen") await fuerClaudeKopieren(detail);
                  }}
                />
              );
            })()}
            <div className="overflow-y-auto p-5 pt-2">
            <p className="mt-1 text-xs text-muted">
              {(HERKUNFT_BADGE[detail.herkunft] || ["Aufgabe"])[0]}
              {detail.firma ? ` · ${detail.firma}` : ""}
              {detail.faellig_am ? ` · fällig ${datumText(detail.faellig_am)}` : ""}
              {` · Stand: ${klartext(detail.status)}`}
            </p>
            {detail.beschreibung ? (
              <p className="mt-3 whitespace-pre-wrap text-sm leading-relaxed text-ink/90">{detail.beschreibung}</p>
            ) : (
              <p className="mt-3 text-sm italic text-muted">
                Keine Details hinterlegt — genau das macht Aufgaben schwer erledigbar.
              </p>
            )}
            {detail.notiz && (
              <p className="mt-2 text-xs text-muted">Notiz: {detail.notiz}</p>
            )}
            {/* #964 Befund 2: die Kennung sichtbar und kopierbar, damit
                der Nutzer im Chat auf genau diese Aufgabe zeigen kann,
                statt sie zu umschreiben. */}
            <button
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(kennung(detail));
                  setKopiert(detail.id);
                  setTimeout(() => setKopiert(""), 2000);
                } catch { /* Zwischenablage nicht verfuegbar */ }
              }}
              title="Kennung kopieren"
              className="mt-3 flex items-center gap-1.5 font-mono text-xs text-muted hover:text-teal">
              {kennung(detail)}
              {kopiert === detail.id
                ? <Check size={11} className="text-teal" />
                : <ClipboardCopy size={11} />}
            </button>

            {bearbeiten ? (
              <div className="mt-4 space-y-2 rounded-lg border border-white/10 bg-shell/40 p-3">
                {detail.herkunft === "nachfass" ? (
                  <p className="text-xs text-muted">
                    Bei einer Nachfassung ist der Titel aus Bewerbung und Firma
                    abgeleitet — änderbar ist der Text.
                  </p>
                ) : (
                  <input
                    value={bearbeiten.titel}
                    onChange={(ev) => setBearbeiten({ ...bearbeiten, titel: ev.target.value })}
                    placeholder="Titel"
                    className="w-full rounded-lg border border-white/10 bg-shell/60 px-3 py-2 text-sm text-ink outline-none focus:border-teal/40" />
                )}
                <textarea
                  value={bearbeiten.beschreibung}
                  onChange={(ev) => setBearbeiten({ ...bearbeiten, beschreibung: ev.target.value })}
                  rows={4}
                  placeholder="Was ist konkret zu tun? Ohne das ist die Aufgabe später nicht erledigbar."
                  className="w-full rounded-lg border border-white/10 bg-shell/60 px-3 py-2 text-sm text-ink outline-none focus:border-teal/40" />
                <div className="flex items-center gap-2">
                  <button
                    disabled={speichert || (detail.herkunft !== "nachfass"
                      && !bearbeiten.titel.trim())}
                    onClick={async () => {
                      setSpeichert(true);
                      try {
                        // Die drei Toepfe liegen in getrennten Tabellen
                        // und haben getrennte Endpunkte. Ein Nachfass
                        // an PATCH /api/tasks zu schicken ergaebe ein
                        // stilles 404 — der Nutzer haette gespeichert
                        // und nichts waere passiert.
                        if (detail.herkunft === "nachfass") {
                          await putJson(`/api/follow-ups/${detail.id}`, {
                            template: bearbeiten.beschreibung,
                          });
                        } else {
                          await patchJson(`/api/tasks/${detail.id}`, {
                            titel: bearbeiten.titel.trim(),
                            beschreibung: bearbeiten.beschreibung,
                          });
                        }
                        setDetail({ ...detail, ...bearbeiten });
                        setBearbeiten(null);
                        setFehler("");
                        await laden();
                      } catch {
                        setFehler("Änderung konnte nicht gespeichert werden.");
                      } finally {
                        setSpeichert(false);
                      }
                    }}
                    className="rounded-lg bg-teal/20 px-3 py-1.5 text-sm font-semibold text-teal hover:bg-teal/30 disabled:opacity-40">
                    {speichert ? "Speichert…" : "Speichern"}
                  </button>
                  <button onClick={() => setBearbeiten(null)}
                    className="rounded-lg px-3 py-1.5 text-sm text-muted hover:text-ink">
                    Abbrechen
                  </button>
                </div>
              </div>
            ) : (
              <div className="mt-4 flex flex-wrap items-center gap-2">
                {detail.herkunft !== "termin" && (
                  <button
                    onClick={() => setBearbeiten({
                      titel: detail.titel || "",
                      beschreibung: detail.beschreibung || "",
                    })}
                    className="rounded-lg bg-white/5 px-3 py-1.5 text-sm font-semibold text-ink/80 hover:bg-white/10">
                    Bearbeiten
                  </button>
                )}
                {/* #1262: „Zur Bewerbung“ steht jetzt in der Weg-Leiste oben (mit Stelle und Firma daneben). */}
              </div>
            )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
