/**
 * Einstellungen › Claude (Cloud) › „Wie viel Claude sehen soll“ — G167 (#1456), Link aus dem Chat (#1457, H51).
 *
 * Eine eigene Frage neben „Was Claude bearbeiten darf“ (Datenschutz, H25): hier geht es nur um den Umfang, also wie
 * viele Werkzeuge Claude von PBP kennt und bei jeder Nachricht mitschickt. Alles, was die Karte zeigt, kommt aus
 * GET /api/werkzeugpakete (dieselbe Funktion wie das Werkzeug `werkzeugpakete`); geschrieben wird nur über PUT an
 * denselben Pfad. Zahlen werden nie fest getippt: `null` heißt „nicht gemessen“.
 *
 * Ein Link aus dem Chat (`#einstellungen/claude?paket=<id>`) hebt das Paket hervor und öffnet den Dialog — er schaltet
 * nie selbst. Erst der Klick auf „Einschalten“ schreibt.
 */
import { Package } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { api, putJson } from "@/api";
import { Button, Card, SectionHeading } from "@/components/ui";
import { bestaetigen } from "@/lib/bestaetigung";
import {
  bestaetigungsText, brauchtBestaetigung, GRUND_BEGRUENDUNG, GRUNDPAKET, KOSTEN_HINWEIS, KOSTEN_NICHT,
  paketeLesen, paketUmschalten,
} from "@/lib/werkzeugpakete";

export default function WerkzeugpaketeKarte({ pushToast, ziel = null }) {
  const [roh, setRoh] = useState(null);
  const [fehler, setFehler] = useState("");
  const [busy, setBusy] = useState(false);
  const [wirkung, setWirkung] = useState("");
  const [eigeneOffen, setEigeneOffen] = useState(false);
  const kartenRef = useRef(null);
  const listeRef = useRef(null);
  const gefragtRef = useRef(null);

  async function laden() {
    try {
      setRoh(await api("/api/werkzeugpakete"));
      setFehler("");
    } catch (error) {
      setFehler(error.message || "Die Pakete ließen sich nicht laden.");
    }
  }

  useEffect(() => { laden(); }, []);

  const d = roh ? paketeLesen(roh) : null;
  const hervor = ziel?.paket || null;

  async function schreiben(body, probe) {
    setBusy(true);
    try {
      const antwort = await putJson("/api/werkzeugpakete", body);
      setRoh(antwort);
      const neu = paketeLesen(antwort);
      // Lehre 8g: eine Erfolgsmeldung erst nach einer Probe des Inhalts — die Antwort ist der neu gelesene Stand.
      if (probe && !probe(neu)) {
        pushToast("Die Änderung ist nicht angekommen. Bitte lade die Seite neu und versuche es noch einmal.", "danger");
        return;
      }
      setWirkung(neu.wirkung);
      pushToast(neu.wirkung ? `Gespeichert. ${neu.wirkung}` : "Gespeichert.", "success");
    } catch (error) {
      pushToast(`Änderung fehlgeschlagen: ${error.message}`, "danger");
      await laden();
    } finally {
      setBusy(false);
    }
  }

  async function fragen(titel, ja) {
    return bestaetigen({ titel, text: bestaetigungsText(d?.wirkung || ""), ja, nein: "Abbrechen", gefahr: false });
  }

  async function voreinstellungWaehlen(v) {
    if (!d || !v.waehlbar || busy) return;
    if (v.id === "eigene") {
      // „Eigene Auswahl“ ergibt sich aus den Schaltern; der Knopf führt nur dorthin.
      setEigeneOffen(true);
      listeRef.current?.querySelector("input:not([disabled])")?.focus();
      return;
    }
    if (v.id === d.voreinstellung) return;
    if (brauchtBestaetigung({ ziel: v.id, ausLink: ziel?.ausLink })) {
      const ok = await fragen(`Auf „${v.name}“ umstellen?`, `${v.name} einstellen`);
      if (!ok) return;
    }
    await schreiben({ voreinstellung: v.id }, (neu) => neu.voreinstellung === v.id);
  }

  async function paketSchalten(p, an) {
    if (!d || busy || !p.abschaltbar) return;
    if (brauchtBestaetigung({ ausLink: ziel?.ausLink })) {
      const ok = await fragen(an ? `„${p.name}“ einschalten?` : `„${p.name}“ ausschalten?`, an ? "Einschalten" : "Ausschalten");
      if (!ok) return;
    }
    const liste = paketUmschalten(d.pakete.filter((x) => x.an).map((x) => x.id), p.id, an, d.pakete.map((x) => x.id));
    await schreiben({ pakete: liste }, (neu) => neu.pakete.find((x) => x.id === p.id)?.an === an);
  }

  // #1457: ein Link aus dem Chat — zur Karte scrollen, Paket hervorheben, bei `paket=` einmal fragen.
  useEffect(() => {
    if (!ziel || !d) return;
    kartenRef.current?.scrollIntoView?.({ block: "start", behavior: "smooth" });
    if (!ziel.ausLink || !ziel.paket || gefragtRef.current === ziel.nonce) return;
    gefragtRef.current = ziel.nonce;
    const p = d.pakete.find((x) => x.id === ziel.paket);
    if (!p || p.an) return;
    (async () => {
      const ok = await fragen(`„${p.name}“ einschalten?`, "Einschalten");
      if (!ok) return;
      const liste = paketUmschalten(d.pakete.filter((x) => x.an).map((x) => x.id), p.id, true, d.pakete.map((x) => x.id));
      await schreiben({ pakete: liste }, (neu) => neu.pakete.find((x) => x.id === p.id)?.an === true);
    })();
  }, [ziel?.nonce, Boolean(d)]);

  return (
    <div ref={kartenRef} data-werkzeugpakete-karte>
      <Card className="rounded-2xl">
        <SectionHeading
          title="Wie viel Claude sehen soll"
          description="Hier legst du fest, wie viele Werkzeuge Claude von PBP kennt. Was ausgeschaltet ist, bleibt im Dashboard erreichbar; Claude sagt dir dann, wo du es wieder einschaltest."
        />

        <div className="mb-4 flex items-start gap-3 rounded-xl border border-sky/20 bg-sky/5 px-4 py-3" data-kosten-hinweis>
          <Package size={18} className="mt-0.5 shrink-0 text-sky" aria-hidden="true" />
          <div className="space-y-1 text-[13px] leading-snug">
            <p className="text-ink">{KOSTEN_HINWEIS}</p>
            <p className="text-muted">{KOSTEN_NICHT}</p>
          </div>
        </div>

        {fehler ? (
          <div className="space-y-2" role="alert">
            <p className="text-sm text-amber">Die Pakete ließen sich nicht laden: {fehler}</p>
            <Button size="sm" variant="secondary" onClick={laden}>Noch einmal laden</Button>
          </div>
        ) : !d ? (
          <p className="text-sm text-muted">Lade Pakete …</p>
        ) : (
          <>
            <div role="group" aria-label="Voreinstellung" className="mb-2 flex flex-wrap gap-2" data-voreinstellungen>
              {d.voreinstellungen.map((v) => {
                const aktiv = v.id === d.voreinstellung || (v.id === "eigene" && eigeneOffen && d.voreinstellung === "eigene");
                return (
                  <Button
                    key={v.id}
                    size="sm"
                    variant={v.id === d.voreinstellung ? "primary" : "secondary"}
                    aria-pressed={v.id === d.voreinstellung}
                    disabled={!v.waehlbar || busy}
                    title={v.waehlbar ? undefined : v.grundNichtWaehlbar}
                    data-voreinstellung={v.id}
                    data-aktiv={aktiv ? "ja" : undefined}
                    onClick={() => voreinstellungWaehlen(v)}
                  >
                    {v.name}
                    {v.anteilText ? <span className="ml-1 opacity-75">· {v.anteilText}</span> : null}
                  </Button>
                );
              })}
            </div>
            {d.voreinstellungen.filter((v) => !v.waehlbar && v.grundNichtWaehlbar).map((v) => (
              <p key={v.id} className="mb-3 text-[12px] text-muted" data-nicht-waehlbar={v.id}>
                „{v.name}“: {v.grundNichtWaehlbar}
              </p>
            ))}
            {eigeneOffen && d.voreinstellung !== "eigene" ? (
              <p className="mb-3 text-[12px] text-muted">Schalte unten einzelne Pakete an oder aus — das ist dann deine eigene Auswahl.</p>
            ) : null}

            <ul ref={listeRef} className="space-y-2" data-paketliste>
              {d.pakete.map((p) => {
                const istGrund = p.id === GRUNDPAKET || !p.abschaltbar;
                const markiert = hervor === p.id;
                const beschreibungId = `paket-${p.id}-satz`;
                return (
                  <li
                    key={p.id}
                    data-paket={p.id}
                    data-hervorgehoben={markiert ? "ja" : undefined}
                    className={`glass-card flex items-start gap-3 p-3 ${markiert ? "ring-2 ring-sky" : ""}`}
                  >
                    <input
                      id={`paket-${p.id}`}
                      type="checkbox"
                      role="switch"
                      checked={p.an}
                      disabled={istGrund || busy}
                      aria-label={p.name}
                      aria-describedby={beschreibungId}
                      onChange={(e) => paketSchalten(p, e.target.checked)}
                      className="mt-1 h-4 w-4 cursor-pointer disabled:cursor-not-allowed"
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-baseline justify-between gap-2">
                        <label htmlFor={`paket-${p.id}`} className="text-sm font-medium text-ink">
                          {p.name}
                        </label>
                        <span className="text-[12px] text-muted" data-anteil={p.anteil === null ? "nicht_gemessen" : p.anteil}>
                          Anteil: {p.anteilText}
                        </span>
                      </div>
                      <p id={beschreibungId} className="mt-1 text-[12px] leading-snug text-muted">
                        {p.beschreibung}
                        {istGrund ? <span className="block mt-1" data-grund-begruendung>{GRUND_BEGRUENDUNG}</span> : null}
                      </p>
                    </div>
                  </li>
                );
              })}
            </ul>

            <p className="mt-3 text-[12px] text-muted">
              „Anteil“ heißt: so viel von dem, was PBP bei jeder Nachricht an Claude mitschickt, gehört zu diesem Paket
              {d.anteilAn !== null ? <> — eingeschaltet sind zusammen {d.anteilAn} %.</> : <>.</>}
              {!d.gemessen ? " Die Größe konnte gerade nicht gemessen werden." : ""}
            </p>

            {wirkung ? (
              <p role="status" className="mt-3 rounded-lg border border-teal/20 bg-teal/5 px-3 py-2 text-[13px] text-ink" data-wirkung>
                {wirkung}
              </p>
            ) : null}
          </>
        )}
      </Card>
    </div>
  );
}
