/**
 * Suchbegriffe aus dem Profil, ohne Claude (#1369, Teil von #1363, roter Faden 3: kein Ende ohne Anschluss).
 *
 * Steht auf „Suche & Bewertung“ über den Suchbegriffen. Solange es keinen Pflichtbegriff gibt (Einrichten), ist die Karte
 * offen; danach ein Knopf „Vorschlag aus dem Profil“. Der Vorschlag kommt vom Server — dieselbe Funktion wie das Werkzeug
 * `keyword_vorschlaege` —, die Logik der Seite steht in `lib/suchbegriffVorschlag.js`.
 *
 * Nichts wird ohne den Menschen gesetzt: je Begriff wählt er Pflicht, Wunsch oder Weglassen, erst „Übernehmen“ legt die
 * Begriffe in die Suchkriterien (über den gewohnten Speicherweg der Seite). Danach nennt die Karte den nächsten Schritt aus
 * der gemeinsamen Führung (`workspace.readiness`), mit einem Knopf.
 */
import { useEffect, useState } from "react";

import { optionalApi } from "@/api";
import { useApp } from "@/app-context";
import { Button } from "@/components/ui";
import { wegAusfuehrung } from "@/lib/schrittLeiste";
import { uebernahmeText, uebernehmen, vorschlagVorn, vorschlagZeilen, WAHL, wahlSetzen } from "@/lib/suchbegriffVorschlag";

export default function SuchbegriffVorschlag({ kriterien, onUebernehmen, reloadKey }) {
  const { chrome, navigateTo, startJobsuche } = useApp();
  const [antwort, setAntwort] = useState(null);
  const [zeilen, setZeilen] = useState([]);
  const [offen, setOffen] = useState(false);
  const [uebernommen, setUebernommen] = useState(null);

  useEffect(() => {
    let aktiv = true;
    optionalApi("/api/suchbegriffe/profil-vorschlag")
      .then((daten) => {
        if (!aktiv) return;
        setAntwort(daten || null);
        setZeilen(vorschlagZeilen(daten));
        setOffen(vorschlagVorn(daten));
      })
      .catch(() => { if (aktiv) setAntwort(null); });
    return () => { aktiv = false; };
  }, [reloadKey]);

  const readiness = chrome?.workspace?.readiness || null;

  if (uebernommen !== null) {
    // Die Führung ist erst nach dem Speichern weiter; bis dahin steht sie noch auf "suchbegriffe".
    const weiter = readiness && readiness.stage !== "suchbegriffe" ? readiness : null;
    const weg = weiter?.wege?.find((w) => w.weg === "selbst") || null;
    const tun = wegAusfuehrung(weg);
    return (
      <div className="mb-4 rounded-xl border border-teal/25 bg-teal/[0.05] p-3" data-suchbegriff-vorschlag="uebernommen">
        <p className="text-sm text-ink">
          {uebernommen === 1 ? "1 Begriff übernommen." : `${uebernommen} Begriffe übernommen.`}
          {weiter ? ` Nächster Schritt: ${weiter.headline}` : " Wird gespeichert …"}
        </p>
        {weg && tun && (tun.tun === "seite" || tun.tun === "jobsuche") ? (
          <Button size="sm" className="mt-2" data-suchbegriff-weiter
            onClick={() => (tun.tun === "seite" ? navigateTo(tun.seite, tun.intent) : startJobsuche())}>
            {weg.label}
          </Button>
        ) : null}
      </div>
    );
  }

  if (!antwort || antwort.status !== "ok" || !zeilen.length) return null;

  if (!offen) {
    return (
      <div className="mb-4">
        <Button size="sm" variant="ghost" data-suchbegriff-vorschlag="zu" onClick={() => setOffen(true)}>
          Vorschlag aus deinem Profil ({zeilen.length})
        </Button>
      </div>
    );
  }

  return (
    <div className="mb-4 rounded-xl border border-sky/20 bg-sky/[0.04] p-3" data-suchbegriff-vorschlag="offen">
      <p className="text-sm font-semibold text-ink">Vorschlag aus deinem Profil</p>
      <p className="mt-0.5 text-xs text-muted">
        PBP hat diese Begriffe aus deinen Kenntnissen und Jobtiteln gelesen. Wähle je Begriff: Pflicht (die Stelle muss
        ihn nennen), Wunsch (gibt Pluspunkte) oder weglassen. Gesetzt wird erst mit „Übernehmen“.
      </p>
      <ul className="mt-3 space-y-1.5">
        {zeilen.map((z) => (
          <li key={z.begriff} className="flex flex-wrap items-center justify-between gap-2" data-vorschlag-begriff={z.begriff}>
            <span className="text-sm text-ink">{z.begriff}</span>
            <span className="inline-flex gap-1" role="radiogroup" aria-label={`${z.begriff}: Pflicht, Wunsch oder weglassen`}>
              {WAHL.map((w) => (
                <button
                  key={w.id}
                  type="button"
                  role="radio"
                  aria-checked={z.wahl === w.id}
                  data-vorschlag-wahl={w.id}
                  onClick={() => setZeilen((alt) => wahlSetzen(alt, z.begriff, w.id))}
                  className={`rounded-lg px-2.5 py-1 text-xs transition ${
                    z.wahl === w.id ? "bg-sky/25 text-ink" : "text-muted hover:bg-white/[0.06]"
                  }`}
                >
                  {w.text}
                </button>
              ))}
            </span>
          </li>
        ))}
      </ul>
      <p className="mt-3 text-xs text-muted" data-vorschlag-hinweis>{uebernahmeText(zeilen, antwort.hat_pflichtbegriffe)}</p>
      <div className="mt-2 flex flex-wrap gap-2">
        <Button
          size="sm"
          data-vorschlag-uebernehmen
          disabled={!zeilen.some((z) => z.wahl === "muss" || z.wahl === "plus")}
          onClick={() => {
            const { kriterien: neu, neu: anzahl } = uebernehmen(kriterien, zeilen);
            onUebernehmen(neu);
            setUebernommen(anzahl);
          }}
        >
          Übernehmen
        </Button>
        <Button size="sm" variant="ghost" onClick={() => setOffen(false)}>Nicht jetzt</Button>
      </div>
    </div>
  );
}
