// #487: Global sichtbare Status-Badge fuer die Jobsuche.
// Sitzt in der Sidebar direkt unter der MCP-Verbindung, damit der User
// auf allen Seiten sieht, ob im Hintergrund gerade gescraped wird.
// Quelle: existierender /api/jobsuche/running-Endpoint — siehe
// dashboard.py (api_jobsuche_running).
//
// #1033: Beschriftung und Ton kommen aus lib/jobsucheHinweis.js — dort
// stehen die vier Zustaende samt Test. Bis v1.7.90 zeigte das Kaestchen
// nach jedem Lauf "0 neue Stellen", auch nach Abbruch.

import { useEffect, useRef, useState } from "react";
import { Loader2, CheckCircle2, AlertTriangle, Info } from "lucide-react";

import { postJson } from "@/api";
import { jobsucheHinweis } from "@/lib/jobsucheHinweis";

const POLL_RUNNING_MS = 3000;
const POLL_IDLE_MS = 30000;

const TON = {
  ok: { Icon: CheckCircle2, klassen: "bg-teal/15 text-teal hover:bg-teal/25" },
  hinweis: { Icon: Info, klassen: "bg-sky/15 text-sky hover:bg-sky/25" },
  fehler: { Icon: AlertTriangle, klassen: "bg-coral/15 text-coral hover:bg-coral/25" },
};

async function fetchRunning() {
  try {
    const res = await fetch("/api/jobsuche/running");
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

async function fetchLast() {
  try {
    const res = await fetch("/api/jobsuche/last");
    return res.ok ? await res.json() : null;
  } catch {
    return null;
  }
}

// #1334 (Rest): brachte der letzte Lauf nichts, weil alles zu alt war, bietet PBP hier an, den Zeitraum zu erweitern.
// Der Vorschlag (doppelter Zeitraum, höchstens 60 Tage, samt Satz) kommt vom Server (services/suchzeitraum.py);
// gespeichert wird über den bestehenden Setzer der Suchkriterien.
function ZeitraumErweitern({ vorschlag, onNeuSuchen, onErledigt }) {
  const [stand, setStand] = useState("angebot"); // angebot | speichert | erweitert | fehler
  if (!vorschlag) return null;
  const erweitern = async () => {
    setStand("speichert");
    try {
      await postJson("/api/search-criteria", { [vorschlag.schluessel]: vorschlag.neu });
      setStand("erweitert");
    } catch {
      setStand("fehler");
    }
  };
  return (
    <div className="mt-1.5 rounded-lg border border-sky/20 bg-sky/[0.06] p-2 text-xs text-muted" data-zeitraum-erweitern={stand}>
      {stand === "erweitert" ? (
        <>
          <p className="text-ink">Zeitraum auf {vorschlag.neu} Tage erweitert.</p>
          <button
            type="button"
            onClick={() => { onErledigt?.(); onNeuSuchen?.(); }}
            className="mt-1.5 rounded-md bg-sky/15 px-2 py-1 font-medium text-sky hover:bg-sky/25"
          >
            Jetzt neu suchen
          </button>
        </>
      ) : (
        <>
          <p>Alle Treffer waren älter als {vorschlag.bisher} Tage. {vorschlag.satz}</p>
          {stand === "fehler" ? <p className="mt-1 text-coral">Speichern hat nicht geklappt. Versuch es noch einmal.</p> : null}
          <button
            type="button"
            onClick={erweitern}
            disabled={stand === "speichert"}
            className="mt-1.5 rounded-md bg-sky/15 px-2 py-1 font-medium text-sky hover:bg-sky/25 disabled:opacity-60"
          >
            Zeitraum erweitern
          </button>
        </>
      )}
    </div>
  );
}

export default function JobsucheStatusBadge({ onNavigateToJobs, onNeuSuchen, collapsed = false }) {
  const [state, setState] = useState({ running: false, progress: 0, message: "" });
  const [lastFinished, setLastFinished] = useState(null);  // Hinweis bis der User zu den Stellen wechselt
  const [zeitraum, setZeitraum] = useState(null);  // #1334: Vorschlag "Zeitraum erweitern" des letzten Laufs
  const wasRunningRef = useRef(false);

  // #1334: der Vorschlag gilt auch nach dem Neuladen, bis ein neuer Lauf ihn ersetzt.
  useEffect(() => {
    let alive = true;
    fetchLast().then((last) => { if (alive) setZeitraum(last?.zeitraum_erweitern || null); });
    return () => { alive = false; };
  }, []);

  useEffect(() => {
    let cancelled = false;
    let timer = null;

    const tick = async () => {
      if (cancelled) return;
      const data = await fetchRunning();
      if (cancelled) return;
      if (data?.running) {
        setState({
          running: true,
          progress: data.progress || 0,
          message: data.message || "",
          jobId: data.job_id,
        });
        setZeitraum(null);
        wasRunningRef.current = true;
      } else {
        // Uebergang running → fertig: letzten Stand aus /api/jobsuche/last holen
        if (wasRunningRef.current) {
          wasRunningRef.current = false;
          const last = await fetchLast();
          if (last) {
            const hinweis = jobsucheHinweis(last);
            if (hinweis) setLastFinished(hinweis);
            setZeitraum(last.zeitraum_erweitern || null);
          }
        }
        setState({ running: false, progress: 0, message: "" });
      }
      const nextDelay = data?.running ? POLL_RUNNING_MS : POLL_IDLE_MS;
      timer = window.setTimeout(tick, nextDelay);
    };
    tick();

    return () => {
      cancelled = true;
      if (timer) window.clearTimeout(timer);
    };
  }, []);

  if (state.running) {
    return (
      <div
        className="flex items-center gap-1.5 rounded-lg bg-sky/15 px-2 py-1.5 text-xs font-medium text-sky"
        title={state.message || "Jobsuche läuft im Hintergrund"}
      >
        <Loader2 className="h-3 w-3 animate-spin" />
        <span>
          Jobsuche {state.progress > 0 ? `${state.progress}%` : "läuft…"}
        </span>
      </div>
    );
  }

  const angebot = !collapsed && zeitraum
    ? <ZeitraumErweitern key={`${zeitraum.bisher}-${zeitraum.neu}`} vorschlag={zeitraum} onNeuSuchen={onNeuSuchen} onErledigt={() => setZeitraum(null)} />
    : null;

  if (lastFinished) {
    const { Icon, klassen } = TON[lastFinished.ton] || TON.ok;
    return (
      <>
      <button
        type="button"
        onClick={() => {
          setLastFinished(null);
          onNavigateToJobs?.();
        }}
        className={`flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-xs font-medium cursor-pointer transition-colors ${klassen}`}
        title={[lastFinished.titel, "Klicken: zu Stellen wechseln"].filter(Boolean).join(" — ")}
      >
        <Icon className="h-3 w-3" />
        <span>{lastFinished.text}</span>
      </button>
      {angebot}
      </>
    );
  }

  // Idle — dezenter Hinweis auf letzte Suche (optional, nur wenn vorhanden)
  return angebot;
}
