/**
 * Einstellungen › Quellen im Detail › Kopier-Seiten (Weiterverbreiter) — #1125.
 *
 * Manche Seiten spiegeln nur fremde Stellenanzeigen. Ein Treffer darüber bekommt den Vermerk „Original beim
 * Arbeitgeber suchen“, sein Datum gilt als unbekannt (es ist das Kopierdatum). Aufbau wie bei den Absagegründen:
 * eingebaute Einträge mit Beleg (abschaltbar, nicht löschbar) und eigene Einträge mit Pflicht-Grund.
 * Eine Änderung wirkt auf neue Treffer; bestehende prüft der Knopf „Vorhandene Treffer neu prüfen“.
 *
 * Was hier steht, kommt aus GET /api/weiterverbreiter (services/weiterverbreiter.py).
 */
import { Copy, Plus, RefreshCw, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { api, postJson } from "@/api";
import { useApp } from "@/app-context";
import { Badge, Button, Card, Field, LoadingPanel, SectionHeading, TextInput } from "@/components/ui";
import { bestaetigen } from "@/lib/bestaetigung";

export default function WeiterverbreiterKarte() {
  const { pushToast } = useApp();
  const [stand, setStand] = useState(null);
  const [fehler, setFehler] = useState("");
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState("");
  const [grund, setGrund] = useState("");

  const laden = useCallback(async () => {
    try {
      setStand(await api("/api/weiterverbreiter"));
      setFehler("");
    } catch (error) {
      setFehler(error.message || "Die Liste der Kopier-Seiten ließ sich nicht laden.");
    }
  }, []);

  useEffect(() => { laden(); }, [laden]);

  async function aendern(daten, meldung) {
    setBusy(true);
    try {
      const antwort = await postJson("/api/weiterverbreiter", daten);
      pushToast(typeof meldung === "function" ? meldung(antwort) : meldung, "success");
      await laden();
      return true;
    } catch (error) {
      pushToast(error.message || "Das hat nicht geklappt.", "danger");
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function hinzufuegen(event) {
    event?.preventDefault();
    const ok = await aendern({ aktion: "hinzufuegen", name, grund },
      `„${name.trim()}“ steht jetzt auf der Liste. Neue Treffer darüber bekommen den Vermerk.`);
    if (ok) { setName(""); setGrund(""); }
  }

  async function entfernen(eintrag) {
    const ok = await bestaetigen({ text: `„${eintrag.anzeige}“ von der Liste nehmen? Neue Treffer darüber gelten dann wieder als normale Anzeige.` });
    if (!ok) return;
    await aendern({ aktion: "entfernen", name: eintrag.name }, `„${eintrag.anzeige}“ ist von der Liste genommen.`);
  }

  function neuPruefen() {
    return aendern({ aktion: "neu_pruefen" }, (a) => {
      const teile = [`${a.markiert} Treffer neu als Kopie markiert`, `${a.entmarkiert} Vermerke entfernt`];
      if (a.ohne_kartendatum) teile.push(`bei ${a.ohne_kartendatum} bleibt das Datum unbekannt (ältere Treffer ohne gespeichertes Kartendatum)`);
      return `Geprüft: ${teile.join(", ")}.`;
    });
  }

  function vorschlagUebernehmen(v) {
    setName(v.anzeige || v.name);
    setGrund(`Titel tragen das Anhängsel der Kopier-Seiten („. Job in <Ort> ${v.anzeige || v.name}“), ${v.anzahl}× gesehen.`);
  }

  if (fehler) return <Card className="rounded-2xl"><p className="text-sm text-coral">{fehler}</p></Card>;
  if (!stand) return <LoadingPanel label="Lade die Kopier-Seiten..." />;

  const minGrund = stand.min_grund || 10;
  const darfAnlegen = name.trim() && grund.trim().length >= minGrund && !busy;

  return (
    <Card className="rounded-2xl" data-testid="weiterverbreiter-karte">
      <SectionHeading
        title="Kopier-Seiten (Weiterverbreiter)"
        description="Seiten, die fremde Stellenanzeigen nur kopieren. Ein Treffer darüber bekommt den Hinweis „Original beim Arbeitgeber suchen“, sein Datum gilt als unbekannt. Änderungen wirken auf neue Treffer."
        action={(
          <Button size="sm" variant="ghost" onClick={neuPruefen} disabled={busy} data-testid="weiterverbreiter-neu-pruefen"
            title="Die schon gemerkten Treffer gegen die aktuelle Liste prüfen">
            <RefreshCw size={14} /> Vorhandene Treffer neu prüfen
          </Button>
        )}
      />

      {stand.vorschlaege?.length > 0 && (
        <div className="mt-3 rounded-xl border border-amber/30 bg-amber/10 p-3 text-sm text-ink" data-testid="weiterverbreiter-vorschlaege">
          <p className="font-medium">Diese Seiten sehen aus wie Kopier-Seiten:</p>
          <ul className="mt-1 space-y-1">
            {stand.vorschlaege.map((v) => (
              <li key={v.name} className="flex flex-wrap items-center gap-2">
                <span>{v.anzeige || v.name}</span>
                <span className="text-muted">({v.anzahl}× mit dem typischen Titel-Anhängsel)</span>
                <Button size="sm" variant="ghost" onClick={() => vorschlagUebernehmen(v)}>
                  <Copy size={14} /> Zur Liste hinzufügen …
                </Button>
              </li>
            ))}
          </ul>
          <p className="mt-1 text-muted">PBP fügt nichts selbst hinzu: prüfe die Seite und ergänze den Grund.</p>
        </div>
      )}

      <ul className="mt-3 space-y-2">
        {stand.eintraege.map((e) => (
          <li key={e.name} className="rounded-xl border border-white/8 p-3" data-weiterverbreiter={e.name}>
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium text-ink">{e.anzeige}</span>
              <Badge tone={e.eingebaut ? "neutral" : "sky"}>{e.eingebaut ? "eingebaut" : "eigener Eintrag"}</Badge>
              {!e.aktiv && <Badge tone="amber">abgeschaltet</Badge>}
              <span className="ml-auto flex gap-2">
                <Button size="sm" variant="ghost" disabled={busy}
                  onClick={() => aendern({ aktion: e.aktiv ? "abschalten" : "einschalten", name: e.name },
                    e.aktiv ? `„${e.anzeige}“ ist abgeschaltet.` : `„${e.anzeige}“ ist wieder eingeschaltet.`)}>
                  {e.aktiv ? "Abschalten" : "Einschalten"}
                </Button>
                {!e.eingebaut && (
                  <Button size="sm" variant="ghost" disabled={busy} onClick={() => entfernen(e)} aria-label={`${e.anzeige} entfernen`}>
                    <Trash2 size={14} />
                  </Button>
                )}
              </span>
            </div>
            {e.grund && <p className="mt-1 text-xs text-muted">Grund: {e.grund}</p>}
          </li>
        ))}
      </ul>

      <form className="mt-4 grid gap-3 sm:grid-cols-2" onSubmit={hinzufuegen}>
        <Field label="Name der Seite" hint="So, wie er im Treffer hinter „über“ steht." htmlFor="wv-name">
          <TextInput id="wv-name" value={name} onChange={(ev) => setName(ev.target.value)} />
        </Field>
        <Field label="Grund" hint={`Pflicht, mindestens ${minGrund} Zeichen: woran du siehst, dass die Seite nur kopiert.`} htmlFor="wv-grund">
          <TextInput id="wv-grund" value={grund} onChange={(ev) => setGrund(ev.target.value)} />
        </Field>
        <div className="sm:col-span-2">
          <Button type="submit" size="sm" disabled={!darfAnlegen} data-testid="weiterverbreiter-hinzufuegen">
            <Plus size={14} /> Hinzufügen
          </Button>
        </div>
      </form>
    </Card>
  );
}
