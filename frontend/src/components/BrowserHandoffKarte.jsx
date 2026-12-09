// #1049 (G50): Quellen, die nur im Browser liefern — und der Weg zu Claude.
//
// Der Knopf "Jobsuche in PBP starten" laeuft nur intern; Quellen mit
// eingeloggtem Konto ueberspringt er bewusst (#488). Bis v1.7.113 fuehrte
// von dort kein Weg zum Lauf ueber die Chrome-Erweiterung, und sechs aktive
// Quellen trugen monatelang nichts bei, ohne dass es irgendwo stand.
//
// Liste UND Prompt kommen vom Server (`services/browser_handoff.py`). Eine
// zweite Fassung des Prompts hier waere das Muster aus #963 im Frontend —
// und der Prompt setzt die Suchbegriffe je Portal ein, die nur der Server
// kennt.
//
// #1436 (Nutzerwunsch 24.11.2026): die Karte war rund 20 Zeilen hoch, bevor
// die erste Stelle kam. Sie ist jetzt einklappbar (Vorgabe: zu, Zustand im
// Profil wie bei den Dashboard-Bereichen), Ersatzbegriffe aus den
// Suchkriterien stehen als Zahl statt als Liste, und aufgeklappt fuehren
// "Suchbegriffe pflegen" (Einstellungen) und "Suche pflegen mit Claude"
// zum naechsten Schritt.
//
// #1367: die Browser-Quellen sind ein Teil von "Suchen". Die Karte sagt, ob
// sie seit dem letzten Suchlauf noch ausstehen (Server: `ausstehend`, aus
// derselben Rechnung wie die Schritt-Leiste), bietet "Heute überspringen"
// (gilt bis zum nächsten Suchlauf, rückgängig zu machen) und je Quelle den
// Weg ohne Claude: die Suche der Börse mit dem eigenen Suchbegriff.

import { useEffect, useState } from "react";
import { ChevronDown, ChevronRight, ExternalLink, Globe, Pencil } from "lucide-react";

import { optionalApi, putJson } from "@/api";
import { useApp } from "@/app-context";
import MitClaude from "@/components/MitClaude";
import { Badge, Button, Card } from "@/components/ui";

export default function BrowserHandoffKarte({ anlass = 0 }) {
  const { copyPrompt, navigateTo, pushToast, refreshChrome } = useApp();
  const [daten, setDaten] = useState(null);
  const [offen, setOffen] = useState(false);
  const [neuLaden, setNeuLaden] = useState(0);

  // `anlass` zaehlt der Aufrufer hoch, wenn ein Suchlauf gestartet wurde —
  // dann gilt die neue Auswahl.
  useEffect(() => {
    let abgebrochen = false;
    optionalApi("/api/jobsuche/browser-quellen")
      .then((antwort) => {
        if (abgebrochen) return;
        setDaten(antwort || null);
        setOffen(Boolean(antwort?.offen));
      })
      .catch(() => { if (!abgebrochen) setDaten(null); });
    return () => { abgebrochen = true; };
  }, [anlass, neuLaden]);

  // #1367: "Heute überspringen" und zurück — gilt bis zum nächsten Suchlauf.
  async function ueberspringen(wert) {
    try {
      await putJson("/api/jobsuche/browser-quellen/ueberspringen", { ueberspringen: wert });
      setNeuLaden((n) => n + 1);
      refreshChrome?.({ quiet: true });
      pushToast?.(wert
        ? "Browser-Quellen für diesen Suchlauf übersprungen. Nach der nächsten Suche stehen sie wieder an."
        : "Die Browser-Quellen stehen wieder als offener Schritt da.", "success");
    } catch {
      pushToast?.("Das ließ sich nicht speichern.", "danger");
    }
  }

  async function umschalten() {
    const neu = !offen;
    setOffen(neu);
    try {
      await putJson("/api/jobsuche/browser-quellen/offen", { offen: neu });
    } catch {
      pushToast?.("Ein- oder Ausklappen ließ sich nicht speichern; es gilt nur bis zum Neuladen.", "danger");
    }
  }

  function pflegen(quelle) {
    navigateTo("einstellungen", { tab: "quellen_details", quelle });
  }

  const quellen = Array.isArray(daten?.quellen) ? daten.quellen : [];
  // #1302: eine interne Quelle, deren letzter Lauf ausfiel (freelancermap), steht mit in der Liste, bis sie wieder liefert.
  const uebersprungen = quellen.filter((q) => q.art === "uebersprungen" || q.art === "intern_ausgefallen");
  const optional = quellen.filter((q) => q.art === "defekt_nur_browser");
  // #1170 U16: die Karte steht nur, wenn der Mensch Browser-Quellen gewaehlt hat. Die "optionalen" (als defekt gefuehrten, im
  // Browser erreichbaren) Quellen allein waren fuer jede Installation da und kosteten rund 180 px vor der ersten Stelle; sie
  // stehen weiter in der Quellenliste (Defekte Quellen) und, wenn die Karte aus anderem Grund da ist, hier als Zeile.
  if (!daten?.prompt || !uebersprungen.length) return null;

  const anzahl = uebersprungen.length === 1 ? "1 Quelle" : `${uebersprungen.length} Quellen`;
  const ausstehend = Array.isArray(daten?.ausstehend) ? daten.ausstehend : [];

  return (
    <Card className="glass-card-soft mb-4 rounded-xl" data-testid="browser-quellen-karte">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <button
            type="button"
            onClick={umschalten}
            aria-expanded={offen}
            title={offen ? "Liste der Quellen einklappen" : "Liste der Quellen mit ihren Suchbegriffen zeigen"}
            className="flex items-center gap-2 text-left text-sm font-medium text-ink hover:text-sky"
          >
            {offen
              ? <ChevronDown size={14} className="shrink-0 text-muted" />
              : <ChevronRight size={14} className="shrink-0 text-muted" />}
            <Globe size={15} />
            Diese Quellen laufen nur über den Browser
            <span className="text-xs font-normal text-muted">{anzahl}</span>
          </button>
          <p className="mt-1 text-xs text-muted">
            Die interne Jobsuche überspringt sie oder ist dort zuletzt ausgefallen. Claude kann sie mit der
            Chrome-Erweiterung abarbeiten — der Prompt enthält deine
            Suchbegriffe je Portal.
          </p>
          {/* #1367: der Stand seit dem letzten Suchlauf, als Text (nicht nur Farbe) */}
          {ausstehend.length ? (
            <p className="mt-1 text-xs font-medium text-amber" data-testid="browser-quellen-stand">
              Suchlauf fertig · {ausstehend.length === 1 ? "1 Browser-Quelle" : `${ausstehend.length} Browser-Quellen`} noch offen
            </p>
          ) : daten?.uebersprungen ? (
            <p className="mt-1 text-xs text-muted" data-testid="browser-quellen-stand">
              Für diesen Suchlauf übersprungen.{" "}
              <button type="button" className="text-sky underline-offset-2 hover:underline" onClick={() => ueberspringen(false)}>
                Rückgängig
              </button>
            </p>
          ) : null}
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="secondary" onClick={() => copyPrompt(daten.prompt)}>
            <MitClaude>Browser-Quellen</MitClaude>
          </Button>
          {ausstehend.length ? (
            <Button variant="ghost" onClick={() => ueberspringen(true)} title="Gilt bis zum nächsten Suchlauf">
              Heute überspringen
            </Button>
          ) : null}
        </div>
      </div>
      {offen ? (
        <>
          <ul className="mt-3 grid gap-1.5" data-testid="browser-quellen-liste">
            {uebersprungen.map((q) => (
              <li key={q.key} className="flex flex-wrap items-center gap-2 text-[13px] text-muted">
                <span className="font-medium text-ink">{q.name}</span>
                {q.art === "intern_ausgefallen" ? <Badge>interner Lauf ausgefallen</Badge> : null}
                {q.suchbegriffe?.length && q.suchbegriffe_herkunft === "suchkriterien" ? (
                  // #1436: die Ersatzbegriffe aus den Suchkriterien (oft Dutzende) als Zahl, nicht als Wand.
                  <span className="text-muted">
                    {q.suchbegriffe.length} Begriffe aus deinen Suchkriterien, kein eigenes Suchprofil
                  </span>
                ) : q.suchbegriffe?.length ? (
                  <span className="text-muted">{q.suchbegriffe.join(", ")}</span>
                ) : (
                  // AK 6: ohne Suchprofil ein Hinweis, keine erfundenen Begriffe.
                  <Badge>keine Suchbegriffe je Jobbörse</Badge>
                )}
                {q.such_link ? (
                  // #1367: der Weg ohne Claude — die Suche der Börse mit deinem Suchbegriff
                  <a
                    href={q.such_link}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 text-xs text-sky underline-offset-2 hover:underline"
                    title={`Die Suche bei ${q.name} selbst öffnen (ohne Claude; Treffer dann von Hand prüfen)`}
                  >
                    <ExternalLink size={12} /> Suche selbst öffnen
                  </a>
                ) : null}
                <button
                  type="button"
                  onClick={() => pflegen(q.key)}
                  className="text-xs text-sky underline-offset-2 hover:underline"
                  title={`Suchbegriffe für ${q.name} in den Einstellungen bearbeiten`}
                >
                  Begriffe pflegen
                </button>
              </li>
            ))}
          </ul>
          {optional.length ? (
            <p className="mt-3 text-xs text-muted">
              Außerdem im Browser nutzbar (die automatische Suche klappt dort gerade nicht):{" "}
              {optional.map((q) => q.name).join(", ")}
            </p>
          ) : null}
          <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-white/5 pt-3">
            <Button variant="ghost" size="sm" onClick={() => pflegen("")}>
              <Pencil size={14} />
              Suchbegriffe pflegen
            </Button>
            {daten.pflege_prompt ? (
              <Button variant="ghost" size="sm" onClick={() => copyPrompt(daten.pflege_prompt)}>
                <MitClaude>Suche pflegen</MitClaude>
              </Button>
            ) : null}
          </div>
        </>
      ) : null}
    </Card>
  );
}
