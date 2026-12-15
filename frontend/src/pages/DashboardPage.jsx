import { sichereAdresse } from "@/lib/webAdresse";
import {
  ArrowRight,
  Calendar,
  ClipboardList,
  Mail,
  MessageSquareReply,
  Search,
  Settings2,
  Send,
  Upload,
  RefreshCw,
  X,
} from "lucide-react";
import { startTransition, useCallback, useEffect, useEffectEvent, useRef, useState } from "react";

import { api, optionalApi, postJson, putJson } from "@/api";
import { useApp } from "@/app-context";
import { berlinDayDiff, berlinTimeOfDay } from "@/lib/relativeDate";
import { buildAnnualSalaryMetrics, gehaltsKacheln, grundlagenText } from "@/lib/gehaltsKennzahl";
import { readinessWirdVomBlockGetragen, suchStandText, zeigeProfilKpi, zombiesOhneNachfassung } from "@/lib/dashboardRegeln";
import SchrittLeiste from "@/components/SchrittLeiste";
import { punkteText, punkteWert, scoreText } from "@/lib/score";
import { bewerbungenProWoche, KEIN_GEHALT, topStellen, WOCHEN_ANSICHTEN } from "@/lib/kennzahlen";
import { FILTER_TOP_STELLEN, listenParameter } from "@/pages/JobsPage";
import { createFileSignature, uploadDocumentFile, uploadEmailFile } from "@/document-upload";
import { ablageWeg, ergebnisAusDokument, ergebnisAusMail, ergebnisMailDoppelt } from "@/lib/ablage";
import AblageErgebnisse from "@/components/AblageErgebnisse";
import { extractDroppedFiles } from "@/file-drop";
import {
  Badge,
  Button,
  Card,
  LoadingPanel,
  MetricCard,
  Modal,
  PageHeader,
  SelectInput,
} from "@/components/ui";
import {
  buildMailto,
  buildReplyMailto,
  cn,
  extractEmailAddress,
  formatDate,
} from "@/utils";
import AdaptiveHintBanner from "@/components/AdaptiveHintBanner";
import OnboardingHintBanner from "@/components/OnboardingHintBanner";
import HinweisZone from "@/components/HinweisZone";
import { STARTSATZ } from "@/lib/startsatz";
import { CLAUDE_BEENDEN_WEG } from "@/lib/claudeBeenden";
import { hinweisFuer } from "@/lib/hinweisZone";
import { vorabNeu } from "@/lib/autoUpdate";
import { neueLinieHinweis } from "@/lib/updateStand";
import ErklaerText from "@/components/ErklaerText";
import VideoVerweis from "@/components/VideoVerweis";
import OffenBlock from "@/components/OffenBlock";
import StellenZuPruefen from "@/components/StellenZuPruefen";
import Grenzfaelle, { grenzfallTitel } from "@/components/Grenzfaelle";
import SchnellzugriffKarten from "@/components/SchnellzugriffKarten";
import EmailUploadButton from "@/components/EmailUploadButton";
import DashboardBereich from "@/components/DashboardBereich";
import DashboardAnpassen from "@/components/DashboardAnpassen";
import { zuStelle } from "@/lib/wege";

export default function DashboardPage() {
  const { chrome, reloadKey, refreshChrome, navigateTo, copyPrompt, openHelp, pushToast, startJobsuche, updateInfo, autoUpdate, updateSchonInstalliert, openCreateProfileModal } = useApp();
  // G60 (#1087 B1): hoechstens EIN Hinweis. Ist die Hinweiszone leer,
  // kommen die weiteren Hinweise der Reihe nach — immer nur einer.
  const [nebenStufe, setNebenStufe] = useState(0);
  const [publicGeladen, setPublicGeladen] = useState(false);
  const weiterZu = useCallback((n) => setNebenStufe((s) => Math.max(s, n)), []);
  const nachOnboarding = useCallback(() => weiterZu(1), [weiterZu]);
  const nachAdaptiv = useCallback(() => weiterZu(2), [weiterZu]);
  const lastLoadErrorRef = useRef({ message: "", at: 0 });
  const [loading, setLoading] = useState(true);
  const [impulse, setImpulse] = useState(null);
  const [data, setData] = useState({
    jobs: [],
    applications: [],
    followUps: [],
    statistics: {},
    zombies: [],
    meetings: [],
    emails: [],
  });
  const [scraperHealth, setScraperHealth] = useState([]);
  // Wie viele Zeilen der Block "Offen" zeigt — die Readiness-Karte
  // darunter darf nicht wiederholen, was dort schon steht.
  const [offenAnzahl, setOffenAnzahl] = useState(0);
  // #1483: was auf das Urteil des Menschen wartet - fuer die Karte "Stellen zu pruefen" UND den Bereich "Grenzfaelle".
  // Hier geladen, weil die Zahl der Grenzfaelle auch im eingeklappten Kopf steht, wo der Inhalt nicht gerendert wird.
  const [zuPruefen, setZuPruefen] = useState(null);
  const zuPruefenLaden = useCallback(
    () => optionalApi("/api/stellen/zu-pruefen")
      .then((antwort) => { setZuPruefen(antwort || null); return antwort; })
      .catch(() => null),
    [],
  );
  useEffect(() => { zuPruefenLaden(); }, [reloadKey, zuPruefenLaden]);
  const grenzAnzahl = Number(zuPruefen?.grenzfaelle_anzahl) || 0;
  // v1.7.35 (#985): Reihenfolge, Sichtbarkeit und Einklapp-Zustand der
  // Bloecke. Liegt beim Nutzer (profile_settings), nicht im Browser —
  // die Einstellung soll den Rechner ueberleben, nicht die Sitzung.
  const [bereiche, setBereiche] = useState([]);
  const [bereichsKatalog, setBereichsKatalog] = useState([]);
  const [anpassenOffen, setAnpassenOffen] = useState(false);
  const [publicHints, setPublicHints] = useState([]);
  // G61 (#1087 B2): eine feste Definition mit beschriftetem Umschalter
  // statt einer zufaellig gewaehlten Perspektive beim Laden.
  const [wochenAnsicht, setWochenAnsicht] = useState("gesamt");
  const [dismissedHints, setDismissedHints] = useState(() => {
    try { return JSON.parse(localStorage.getItem("pbp_dismissed_hints") || "[]"); } catch { return []; }
  });
  // #1456 (G167): der einmalige Hinweis nach dem Update auf die Werkzeugpakete. Der Server entscheidet
  // (`hinweis_nach_update`: nur Installationen aus 1.8, noch nicht quittiert); fehlt der Endpunkt, bleibt es still.
  const [werkzeugpakete, setWerkzeugpakete] = useState(null);
  useEffect(() => {
    optionalApi("/api/werkzeugpakete").then(setWerkzeugpakete).catch(() => setWerkzeugpakete(null));
  }, [reloadKey]);
  const hinweisGesehen = useCallback(async (id) => {
    if (id !== "pakete_neu") return;
    setWerkzeugpakete((alt) => (alt ? { ...alt, hinweis_nach_update: false } : alt));
    try {
      await putJson("/api/werkzeugpakete/hinweis", { gesehen: true });
    } catch (error) {
      pushToast(`Der Hinweis ließ sich nicht abschalten: ${error.message}`, "danger");
    }
  }, [pushToast]);
  // G60: ohne oeffentlichen Hinweis darf die naechste Stufe.
  useEffect(() => {
    if (nebenStufe !== 2 || !publicGeladen) return;
    if (publicHints.filter((h) => !dismissedHints.includes(h.id)).length === 0) weiterZu(3);
  }, [nebenStufe, publicGeladen, publicHints, dismissedHints, weiterZu]);
  // v1.6.5 (#543): Schnellzugriff-Hilfstext minimierbar, Status persistent.
  // Default offen — User soll beim ersten Mal sehen was die Karten machen.
  const [quickAccessHelpOpen, setQuickAccessHelpOpen] = useState(() => {
    try {
      const saved = localStorage.getItem("pbp_dashboard_quickhelp_open");
      return saved === null ? true : saved === "1";
    } catch {
      return true;
    }
  });

  const loadData = useEffectEvent(async () => {
    if (!chrome.status?.has_profile) {
      startTransition(() => {
        setData({
          jobs: [],
          applications: [],
          followUps: [],
          statistics: {},
          zombies: [],
          meetings: [],
          emails: [],
        });
        setLoading(false);
      });
      return;
    }

    try {
      const [jobs, applications, followUps, statistics, zombieData, meetingsData, emailsData, impulseData, topResp] = await Promise.all([
        optionalApi("/api/jobs?active=true"),
        optionalApi("/api/applications"),
        optionalApi("/api/follow-ups"),
        optionalApi("/api/statistics"),
        optionalApi("/api/applications/zombies"),
        optionalApi("/api/meetings"),
        optionalApi("/api/emails"),
        optionalApi("/api/daily-impulse"),
        // G61 (#1087 B3): Top-Stellen nach denselben Vorgaben wie der
        // Stellen-Tab (Schwelle, Rahmen, beworbene ausgeblendet).
        optionalApi(`/api/jobs?active=true&exclude_blacklisted=true&limit=12&${listenParameter(FILTER_TOP_STELLEN, "", "", "active")}`),
      ]);

      // If ALL calls returned null, the server is unreachable (#123)
      if (!jobs && !applications && !followUps && !statistics) {
        const message = "Server nicht erreichbar — LiveUpdate pausiert.";
        const now = Date.now();
        if (
          message !== lastLoadErrorRef.current.message ||
          now - lastLoadErrorRef.current.at > 30000
        ) {
          lastLoadErrorRef.current = { message, at: now };
          pushToast(message, "danger");
        }
        startTransition(() => setLoading(false));
        return;
      }

      startTransition(() => {
        setData({
          jobs: jobs || [],
          topJobs: Array.isArray(topResp) ? topResp : (topResp?.jobs || []),
          applications: applications?.applications || [],
          followUps: followUps?.follow_ups || [],
          statistics: statistics || {},
          zombies: zombieData?.zombies || [],
          meetings: meetingsData?.meetings || [],
          emails: emailsData?.emails || [],
        });
        if (impulseData) setImpulse(impulseData);
        setLoading(false);
      });

      // #432: Scraper health (non-blocking)
      optionalApi("/api/scraper-health")
        .then((h) => { if (h?.scrapers?.length) setScraperHealth(h.scrapers); })
        .catch(() => {});

      // #233: Hints from public GitHub source (non-blocking)
      optionalApi("/api/public/hints")
        .then((h) => { if (h?.hints?.length) setPublicHints(h.hints); })
        .catch(() => {})
        .finally(() => setPublicGeladen(true));
    } catch (error) {
      const message = `Dashboard-Daten konnten nicht geladen werden: ${error.message}`;
      const now = Date.now();
      if (
        message !== lastLoadErrorRef.current.message ||
        now - lastLoadErrorRef.current.at > 10000
      ) {
        lastLoadErrorRef.current = { message, at: now };
        pushToast(message, "danger");
      }
      startTransition(() => setLoading(false));
    }
  });

  useEffect(() => {
    setLoading(true);
    loadData();
  }, [reloadKey, chrome.status?.has_profile]);

  // v1.7.35 (#985): MUSS vor dem Lade-Ausstieg direkt darunter stehen.
  // Ein Hook hinter einem `return` laeuft im ersten Durchgang nicht und
  // im zweiten schon — React bricht das mit Fehler 300 ab und der
  // ErrorBoundary zeigt die ganze Seite als kaputt. Genau so ist es
  // passiert: der Effekt stand 160 Zeilen weiter unten, direkt neben
  // den Funktionen, zu denen er inhaltlich gehoert.
  useEffect(() => {
    let aktiv = true;
    fetch("/api/dashboard/bereiche")
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (!aktiv || !d) return;
        setBereichsKatalog(d.katalog || []);
        setBereiche(d.bereiche || []);
      })
      .catch(() => {});
    return () => { aktiv = false; };
  }, []);

  if (loading && chrome.status?.has_profile) {
    return <LoadingPanel label="Dashboard wird vorbereitet..." />;
  }

  const applicationsTotal = Number(data.statistics?.total_applications || data.applications?.length || 0);  // #199: use total from statistics (includes archived)
  const applicationsCount = applicationsTotal;
  const applicationTimestamps = (data.applications || [])
    .map((item) => Date.parse(item?.applied_at || item?.created_at || item?.updated_at || ""))
    .filter((timestamp) => Number.isFinite(timestamp));
  const currentMetric = bewerbungenProWoche(applicationTimestamps, wochenAnsicht);
  const applicationsPerWeek = currentMetric.wert;
  const appliedJobHashes = new Set(
    (data.applications || [])
      .filter((a) => a.job_hash && !["abgelehnt", "zurueckgezogen", "abgelaufen"].includes(a.status))
      .map((a) => a.job_hash)
  );
  const unappliedJobsCount = data.jobs.filter((j) => !appliedJobHashes.has(j.hash)).length;
  const activeJobsCount = data.jobs.length;
  const salaryMetrics = buildAnnualSalaryMetrics(data.jobs);
  const salaryEstimated = Boolean(salaryMetrics.allEstimated);
  const salaryCount = Number(salaryMetrics.annualBasisCount || 0);
  // G61 (#1087 B4): 0 EUR ist kein Gehalt. #1200 B1: dieselbe Rechnung wie
  // auf der Stellen-Seite (lib/gehaltsKennzahl), nicht eine zweite Kopie.
  const gehaltsKachel = gehaltsKacheln(salaryMetrics, "—");
  const lastSearchAt = chrome.searchStatus?.last_search || "";
  const appliedCoverage = activeJobsCount > 0 ? applicationsCount / activeJobsCount : 0;
  const activeSourceCount = Number(chrome.workspace?.sources?.active || 0);
  const needsMoreSourcesTodo = activeJobsCount >= 3 && appliedCoverage >= 0.6 && activeSourceCount < 2;
  const todoItems = [];

  // G60 (#1087 B5): "Neue Jobsuche starten" stand hier als rote
  // Empfehlung, sobald heute noch nicht gesucht wurde — dazu ein Knopf in
  // der Kopfleiste und die Karte "Zeit fuer eine frische Jobsuche": drei
  // Knoepfe fuer einen Schritt, und wer gestern gesucht hatte, sah taeglich
  // Rot. Die Erinnerung steht jetzt in der Hinweiszone, erst nach sieben
  // Tagen (lib/hinweisZone.js).

  // #982: die Zaehl-Empfehlung "Interview vorbereiten" entfaellt.
  // Sie entstand aus der ANZAHL der Bewerbungen im Interview-Status
  // und kannte den konkreten Termin drei Bloecke tiefer nicht. Die
  // Vorbereitungszeile kommt jetzt aus dem TERMIN und steht mit
  // Datum im Block "Offen" (services/aufgaben_sicht.py).

  // #976 Befund 3: faellige Nachfassungen stehen im Block "Offen",
  // mit Titel, Datum und Herkunft. Sie hier zusaetzlich als Zahl zu
  // nennen war die dritte Zaehlweise derselben Lage.

  // #1266 B5: eine stille Bewerbung, deren Nachfassung schon fällig ist, steht im Block „Offen“ - nicht noch einmal hier.
  const stilleOhneNachfassung = zombiesOhneNachfassung(data.zombies, data.followUps);
  if (stilleOhneNachfassung.length > 0) {
    todoItems.push({
      id: "zombies",
      title: "Lange keine Antwort bekommen",
      description: stilleOhneNachfassung.length === 1
        ? "1 Bewerbung wartet seit über 60 Tagen auf Rückmeldung."
        : `${stilleOhneNachfassung.length} Bewerbungen warten seit über 60 Tagen auf Rückmeldung.`,
      tone: "amber",
      actionLabel: "Bewerbungen",
      // #485: Filter auf Zombies (ueber 60 Tage ohne Antwort)
      action: () => navigateTo("bewerbungen", { filter: "zombies" }),
    });
  }

  if (needsMoreSourcesTodo) {
    todoItems.push({
      id: "quellen",
      title: "Neue Quellen hinzufügen",
      description: `${applicationsCount} von ${activeJobsCount} aktiven Stellen sind bereits in Bewerbungen.`,
      tone: "success",
      actionLabel: "Quellen",
      action: () => navigateTo("einstellungen"),
    });
  }

  const workspaceReadiness = chrome.workspace?.readiness || {};
  // #683: ueberfaellige offene Aufgaben fuer die prominente Dashboard-Warnung
  // #976: die ueberfaelligen Aufgaben kommen jetzt mit allem anderen
  // Offenen aus /api/dashboard/offen (OffenBlock), nicht mehr aus der
  // Workspace-Zusammenfassung als eigene Warnkarte.
  const workspaceTodos = Array.isArray(chrome.workspace?.todos) ? chrome.workspace.todos : [];
  const profileCompleteness = Number(chrome.workspace?.profile?.completeness || 0);
  // #974: Onboarding-Fortschritt gehoert auf die Profilseite und in die
  // Onboarding-Stufen. Bei 100 % und Stufe `nachfassen` stand hier bisher
  // dauerhaft "100% Profil vollstaendig" neben einer Aufgabe, die mit dem
  // Profil nichts zu tun hat. Die Entscheidung liegt in dashboardRegeln.js,
  // damit die naechste Ansicht sie nicht erneut selbst trifft.
  const zeigeVollstaendigkeit = zeigeProfilKpi(
    chrome.workspace?.readiness?.stage,
    profileCompleteness
  );
  const jobsWithoutDescription = Number(chrome.workspace?.jobs?.ohne_beschreibung || 0);

  async function bereicheSpeichern(neu) {
    setBereiche(neu);
    try {
      await putJson("/api/dashboard/bereiche", { bereiche: neu });
    } catch (err) {
      pushToast?.(`Anordnung nicht gespeichert: ${err.message}`, "danger");
    }
  }

  async function bereicheZuruecksetzen() {
    try {
      const d = await putJson("/api/dashboard/bereiche", { zuruecksetzen: true });
      setBereiche(d.bereiche || []);
    } catch (err) {
      pushToast?.(`Nicht zurückgesetzt: ${err.message}`, "danger");
    }
  }

  async function runWorkspaceAction(action) {
    if (!action) return;
    if (String(action.typ || "") === "beschreibung_nachladen" || String(action.aktion || "").includes("beschreibung_fehlt")) {
      navigateTo("stellen", { missingDescriptionOnly: true });
      return;
    }
    if (action.action_type === "prompt" && action.action_target) {
      await copyPrompt(action.action_target);
      return;
    }
    if (action.action_type === "page" && action.action_target) {
      navigateTo(action.action_target);
    }
  }

  if (!chrome.status?.has_profile) {
    return (
      <div id="page-dashboard" className="page active">
        <PageHeader
          title="Dashboard"
          description="Hier siehst du auf einen Blick, was als Nächstes zu tun ist."
          eyebrow="Übersicht"
        />

        <div id="welcome-screen" className="grid gap-6">
          <Card className="glass-hero rounded-2xl p-8">
            <div className="grid gap-8 lg:grid-cols-[minmax(0,1.3fr)_minmax(18rem,0.9fr)]">
              <div className="space-y-5">
                <Badge tone="sky">Persönliches Bewerbungs-Portal</Badge>
                <h2 className="font-display text-4xl font-semibold tracking-tight text-ink">
                  Willkommen bei PBP
                </h2>
                <p className="max-w-2xl text-base text-muted">
                  PBP hilft dir Schritt für Schritt durch den Bewerbungsprozess — vom
                  Lebenslauf bis zum Vorstellungsgespräch.
                </p>
                {/* G59 (#1087 A4): das Zwei-Fenster-Modell stand nirgends. #1170 U11: einklappbar, der Zustand wird gemerkt. */}
                <ErklaerText
                  id="dashboard-zusammenarbeit"
                  titel="So arbeiten Dashboard und Claude zusammen"
                  data-erklaerkasten
                  className="border-sky/20 bg-sky/[0.05] p-4 text-sm"
                  titelKlasse="font-semibold text-ink"
                >
                  <ul className="grid gap-1.5 text-muted">
                    <li><strong className="text-ink">Dashboard</strong> (dieses Fenster): Übersicht und Verwaltung — Stellen, Bewerbungen, Termine, Dokumente.</li>
                    <li><strong className="text-ink">Claude Desktop</strong>: das Gespräch und die Texte — Profil erfassen, Anschreiben, Vorbereitung.</li>
                    <li><strong className="text-ink">Die Verbindung</strong>: Knöpfe mit „… mit Claude“ legen einen Text in die Zwischenablage. In Claude mit Strg+V einfügen und abschicken — auf den genauen Wortlaut kommt es nicht an.</li>
                  </ul>
                  {/* #1418 Stufe 3: im Erklärtext, folgt also dessen Auf und Zu */}
                  <VideoVerweis thema="einfuehrung" immer zeile className="mt-2" />
                </ErklaerText>
                {/* G18 (#749): Erster-Start-Verbindungscheck — der frisch
                    installierte User sieht SOFORT, ob Claude Desktop mit PBP
                    verbunden ist (haeufigster Support-Stolperstein), statt
                    es erst am kleinen Sidebar-Badge zu entdecken. */}
                {(() => {
                  const st = chrome?.status?.mcp_connection?.status;
                  if (st === "connected") {
                    return (
                      <div className="flex items-center gap-2 rounded-lg border border-teal/25 bg-teal/[0.06] px-3 py-2 text-[12px] text-teal"
                        title="PBP hat in den letzten 90 Sekunden ein Lebenszeichen von Claude Desktop empfangen.">
                        <span className="h-2 w-2 rounded-full bg-teal shrink-0" />
                        Claude Desktop ist verbunden — du kannst direkt loslegen.
                      </div>
                    );
                  }
                  return (
                    <div className="rounded-lg border border-amber/30 bg-amber/[0.06] px-3 py-2 text-[12px]">
                      <p className="flex items-center gap-2 font-medium text-amber">
                        <span className="h-2 w-2 rounded-full bg-amber shrink-0" />
                        {st === "unknown"
                          ? "Verbindung zu Claude Desktop wird geprüft..."
                          : "Claude Desktop ist noch nicht mit PBP verbunden."}
                      </p>
                      <ol className="mt-1 ml-4 list-decimal space-y-0.5 text-muted">
                        <li>
                          Claude Desktop <strong>komplett beenden</strong>: {CLAUDE_BEENDEN_WEG}
                          (Fenster schließen reicht nicht).
                        </li>
                        <li>Claude Desktop neu starten und einen Moment warten.</li>
                        <li>
                          Diese Anzeige wird von selbst grün — oder{" "}
                          <button type="button" className="underline hover:text-ink"
                            onClick={() => refreshChrome()}>
                            jetzt prüfen
                          </button>.
                        </li>
                      </ol>
                    </div>
                  );
                })()}

                {/* G17 (#744): CV-Upload ist der schnellste Einstieg —
                    gleichwertig prominent statt versteckter Ghost-Button */}
                {/* G59 (#1087 A1): EIN Hauptweg — erst der Lebenslauf, dann
                    das Gespräch mit Claude für die Lücken. Vorher lagen
                    hier, im Overlay darüber und in der Kopfleiste drei
                    Einstiege mit drei Empfehlungen. */}
                <ol data-einstieg className="grid gap-3">
                  <li className="flex flex-wrap items-center gap-3">
                    <span className="text-sm font-semibold text-ink">1.</span>
                    {/* U7 (#1170): dieselbe Handlung wie auf Stellen, Bewerbungen und Suche — erst der Name, dann der Lebenslauf.
                        Vorher führte der Knopf auf die Profilseite („Noch kein aktives Profil“), und von dort ein zweiter Knopf
                        in einen Dialog für ein „weiteres“ Profil. */}
                    <Button onClick={openCreateProfileModal}>
                      <Upload size={15} />
                      Lebenslauf hochladen
                    </Button>
                    <span className="text-xs text-muted">PDF oder Word — daraus entsteht dein Profil.</span>
                  </li>
                  <li className="flex flex-wrap items-center gap-3">
                    <span className="text-sm font-semibold text-ink">2.</span>
                    {/* #1170 U10 (c): kopiert wird der Satz, den die Hilfe nennt (vorher ein langer Text mit Werkzeugnamen,
                        ohne Vorschau); die ausfuehrliche Anleitung nur auf Wunsch. */}
                    <Button
                      variant="secondary"
                      onClick={() => copyPrompt(STARTSATZ, {
                        erfolg: `„${STARTSATZ}“ kopiert — jetzt in Claude Desktop einfügen (Strg+V) und abschicken.`,
                      })}
                    >
                      Gespräch mit Claude starten
                      <ArrowRight size={15} />
                    </Button>
                    <span className="text-xs text-muted">
                      Kopiert den Satz „{STARTSATZ}“ — Claude ergänzt, was im Lebenslauf fehlt.{" "}
                      <button
                        type="button"
                        className="underline hover:text-ink"
                        data-ausfuehrliche-anleitung
                        onClick={() => copyPrompt("/ersterfassung")}
                      >
                        Ausführliche Anleitung kopieren (mit Claude)
                      </button>
                    </span>
                  </li>
                </ol>
                <p className="max-w-2xl text-xs text-muted">
                  Ohne Lebenslauf geht es auch: dann gleich mit Schritt 2 anfangen.
                  Danach Suchbegriffe bestätigen — die erste Stellensuche startet direkt im Anschluss.
                </p>
              </div>

              <div className="grid gap-4">
                {[
                  {
                    title: "Schritt 1 — Profil",
                    text: "Lebenslauf hochladen, dann im Gespräch mit Claude die Lücken füllen.",
                  },
                  {
                    title: "Schritt 2 — Stellen finden",
                    text: "Suchbegriffe werden vorgeschlagen, die erste Suche startet direkt — du siehst sofort passende Stellen mit Bewertung.",
                  },
                  {
                    title: "Schritt 3 — Bewerben",
                    text: "Anschreiben erstellen, Bewerbungen verfolgen, Termine im Blick behalten.",
                  },
                ].map((item) => (
                  <Card key={item.title} className="glass-card-soft rounded-xl shadow-none">
                    <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted">
                      {item.title}
                    </p>
                    <p className="mt-3 text-sm leading-6 text-ink">{item.text}</p>
                  </Card>
                ))}
              </div>
            </div>
          </Card>
        </div>
      </div>
    );
  }

  // G60 (#1087): Eingaben der Hinweiszone. "Einstieg fertig" heisst: Profil
  // da, kein laufendes Kennlerngespraech, und mindestens eine Suche gelaufen.
  const mcpStand = chrome.status?.mcp_connection?.status;
  const einstiegFertig = Boolean(chrome.status?.has_profile)
    && !(chrome.profileOnboarding?.started && !chrome.profileOnboarding?.completed)
    && Boolean(lastSearchAt);
  const hinweis = hinweisFuer({
    seite: "dashboard",
    verbunden: mcpStand === "connected" ? true : mcpStand === "disconnected" ? false : null,
    hatProfil: Boolean(chrome.status?.has_profile),
    quellenAktiv: activeSourceCount,
    // #1364: die Stufe der gemeinsamen Führung, keine eigene Grenze
    fuehrung: chrome.workspace?.readiness,
    updateBekannt: updateInfo?.update_available && !updateSchonInstalliert
      ? { version: updateInfo.latest_version, url: updateInfo.release_url }
      : null,
    autoUpdate,
    vorab: vorabNeu(autoUpdate, updateInfo),
    mcp: chrome.status?.mcp_connection,
    neueLinie: neueLinieHinweis(updateInfo),
    pakete: werkzeugpakete,
    ollamaAngebot: false,
    einstiegFertig,
  });
  const sichtbarePublic = publicHints.filter((h) => !dismissedHints.includes(h.id));

  // v1.7.35 (#985): jeder Block einmal benannt, damit die Reihenfolge
  // aus den Nutzereinstellungen kommen kann statt aus dem Quelltext.
  const bereichsInhalt = {
    impuls: (
      <>
        {/* Heute fuer dich (Impulse) */}
        {impulse?.enabled && impulse?.impulse?.text && (
          <Card className="rounded-2xl border-amber/30 bg-amber/10">
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <p className="mb-1 text-xs font-semibold uppercase tracking-[0.15em] text-amber">
                  {impulse.impulse.title || "Heute für dich"}
                </p>
                <p className="text-sm italic text-muted">{impulse.impulse.text}</p>
              </div>
              <button
                className="shrink-0 text-xs text-muted hover:text-muted"
                title="Tagesimpuls ausblenden"
                onClick={async () => {
                  try {
                    await postJson("/api/daily-impulse/toggle");
                    setImpulse((prev) => ({ ...prev, enabled: false }));
                  } catch {}
                }}
              >
                ausblenden
              </button>
            </div>
          </Card>
        )}
      </>
    ),
    offen: (
      <>
        <OffenBlock
          navigateTo={navigateTo}
          refreshChrome={refreshChrome}
          onPrompt={(prompt) => copyPrompt?.(prompt)}
          onAnzahl={setOffenAnzahl}
        />
        <StellenZuPruefen navigateTo={navigateTo} daten={zuPruefen} onNeuLaden={zuPruefenLaden} />
      </>
    ),
    // #1483: eigener Bereich, ohne Grenzfaelle steht er gar nicht da (auch nicht eingeklappt).
    grenzfaelle: grenzAnzahl > 0 ? (
      <Grenzfaelle daten={zuPruefen} onNeuLaden={zuPruefenLaden} pushToast={pushToast} />
    ) : null,
    naechster_schritt: (
      <>
        {/* Im Fluss (Readiness Card).

            v1.7.35: Sie entfaellt, wenn der Block "Offen" ihre Aussage
            schon traegt. Nutzerhinweis vom 07.09.2026 — der Block
            listete zwei faellige Nachfassungen mit Firma und Datum,
            und direkt darunter stand "Es gibt ueberfaellige
            Nachfassaktionen". #976 verlangte, keine ZAEHLUNGEN zu
            wiederholen; das war zu eng gelesen. Eine Wiederholung
            ohne Zahl ist immer noch eine. */}
        {/* #1365: der aktuelle Schritt steht in der Schritt-Leiste (ganzer Weg, Hauptknopf, Weg mit Claude). Die Karte
            darunter traegt nur noch die Empfehlungen; sie entfaellt weiter, wenn der Block "Offen" ihre Aussage traegt. */}
        <SchrittLeiste ort="start" satz={!readinessWirdVomBlockGetragen(workspaceReadiness.stage, offenAnzahl)} />
        {zeigeVollstaendigkeit || jobsWithoutDescription > 0 ? (
          <p className="mt-2 flex flex-wrap gap-3 px-1 text-xs" data-schritt-zusatz>
            {zeigeVollstaendigkeit ? <span className="text-muted">{profileCompleteness}% Profil vollständig</span> : null}
            {jobsWithoutDescription > 0 ? <span className="text-amber">{jobsWithoutDescription} Treffer mit unsicherem Score</span> : null}
          </p>
        ) : null}
        {readinessWirdVomBlockGetragen(workspaceReadiness.stage, offenAnzahl) || !(todoItems.length > 0 || workspaceTodos.length > 0) ? null : (
        <Card className="rounded-2xl">
            <div className="grid gap-2">
              {todoItems.map((todo) => (
                <div
                  key={todo.id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/[0.05] px-4 py-3"
                >
                  <div className="min-w-0 flex items-center gap-2.5">
                    {/* #976 Befund 2: die Nummer war ein festes Etikett
                        je Aufgabentyp, kein Rang in der gezeigten Liste
                        — fehlte der Typ `jobsuche`, begann die Liste
                        sichtbar bei "Prioritaet 2" und der Nutzer suchte
                        nach einer 1, die es nicht gab. Die Reihenfolge
                        der Karten sagt bereits, was zuerst kommt. */}
                    <Badge tone={todo.tone}>Empfehlung</Badge>
                    <div>
                      <p className="text-[13px] font-semibold text-ink">{todo.title}</p>
                      <p className="mt-0.5 text-[12px] text-muted">{todo.description}</p>
                    </div>
                  </div>
                  <Button size="sm" variant="ghost" onClick={todo.action}>
                    {todo.actionLabel}
                  </Button>
                </div>
              ))}
              {workspaceTodos.slice(0, 2).map((todo) => (
                <div
                  key={`ws-${todo.typ}-${todo.text}`}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/[0.05] px-4 py-3"
                >
                  <div className="min-w-0 flex items-center gap-2.5">
                    <Badge tone={todo.prioritaet === "hoch" ? "amber" : "blue"}>Hinweis</Badge>
                    <div>
                      <p className="text-[13px] font-semibold text-ink">{todo.text}</p>
                      <p className="mt-0.5 text-[12px] text-muted">
                        {todo.prioritaet === "hoch" ? "Bitte zuerst prüfen." : "Optional, aber sinnvoll für sauberere Ergebnisse."}
                      </p>
                    </div>
                  </div>
                  <Button size="sm" variant="ghost" onClick={() => runWorkspaceAction(todo)}>
                    Öffnen
                  </Button>
                </div>
              ))}
            </div>
        </Card>
        )}
      </>
    ),
    kennzahlen: (
      <>
        <div className={cn("mb-5 grid gap-4 md:grid-cols-2", gehaltsKachel.durchschnitt === null && !gehaltsKachel.hatBand ? "xl:grid-cols-3" : "xl:grid-cols-4")} data-kennzahlen>
          <MetricCard label="Bewerbungen" value={applicationsCount} note={`${applicationsCount} geschrieben${unappliedJobsCount > 0 ? ` / ${unappliedJobsCount} unbearbeitete Stellen` : ""}`} tone="sky" />
          <MetricCard
            label="Bewerbungen pro Woche"
            value={applicationsPerWeek}
            note={
              <span className="flex flex-wrap items-center gap-1" data-wochen-ansicht>
                {WOCHEN_ANSICHTEN.map((a) => (
                  <button
                    key={a.id}
                    type="button"
                    aria-pressed={wochenAnsicht === a.id}
                    onClick={() => setWochenAnsicht(a.id)}
                    className={cn(
                      "rounded-full border px-2 py-0.5 text-[12px] transition-colors",
                      wochenAnsicht === a.id ? "border-sky/40 bg-sky/10 text-sky" : "border-line/40 text-muted hover:text-ink",
                    )}
                  >
                    {a.label}
                  </button>
                ))}
              </span>
            }
            tone="sky"
          />
          {/* #1266 B5: ohne jede Gehaltsangabe belegten zwei leere Kacheln („—“) eine halbe Zeile. Dann steht EINE da. */}
          {gehaltsKachel.durchschnitt === null && !gehaltsKachel.hatBand ? (
            <MetricCard label="Gehalt" value="—" note={KEIN_GEHALT} tone="success" />
          ) : (
            <>
              <MetricCard
                label={`Gehaltsdurchschnitt${salaryEstimated ? " (geschätzt)" : ""}`}
                value={gehaltsKachel.durchschnittText}
                note={gehaltsKachel.durchschnitt !== null ? grundlagenText(salaryMetrics) : KEIN_GEHALT}
                tone="success"
              />
              <MetricCard
                label={`Gehaltsbandbreite${salaryEstimated ? " (geschätzt)" : ""}`}
                value={gehaltsKachel.bandText}
                note={gehaltsKachel.hatBand ? `Niedrigster bis höchster Wert über ${salaryCount} ${salaryCount === 1 ? "Stelle" : "Stellen"}` : KEIN_GEHALT}
                tone="success"
              />
            </>
          )}
        </div>

        {/* #450: Layout auf volle Breite — Schnellimport entfernt */}
        {/* v1.7.33: `grid-cols-1` statt nur `grid`. Ohne explizite Spalte
            bekommt ein Grid-Item `min-width: auto` und kann NICHT unter
            seine Mindestbreite schrumpfen — die drei Karten hier waren
            dadurch 1035 px breit in einem 961 px breiten Container und
            liefen rechts aus dem Bild. Sichtbar wurde das erst am neu
            erzeugten Screenshot; im Browser faellt es kaum auf, weil der
            Ueberhang abgeschnitten wird. `grid-cols-1` ist
            `repeat(1, minmax(0, 1fr))` und erlaubt das Schrumpfen. */}
      </>
    ),
    schnellzugriff: (
      <>
        <SchnellzugriffKarten
          copyPrompt={copyPrompt}
          openHelp={openHelp}
          pushToast={pushToast}
        />
      </>
    ),
    top_stellen: (
      <>
          <Card className="overflow-hidden rounded-2xl">
            <div className="flex items-center justify-between">
              <div className="flex items-baseline gap-2">
                <h2 className="text-sm font-semibold text-ink">Top-Stellen</h2>
                {/* #1266 B5: „Noch nie gesucht“ stand auch über vorhandenen Stellen (die entstehen auch ohne Suchlauf) */}
                <span className="text-xs text-muted" data-suchstand
                  title={chrome.searchStatus?.last_search ? undefined : "PBP hat selbst noch nicht gesucht. Stellen kommen auch ohne Suchlauf dazu – von Hand, über Claude oder aus dem Browser."}>
                  {suchStandText({
                    letzteSuche: chrome.searchStatus?.last_search || "",
                    tageHer: chrome.searchStatus?.days_ago,
                    stellenAnzahl: data.jobs.length,
                  })}
                </span>
              </div>
              <Button size="sm" variant="ghost" onClick={() => navigateTo("stellen")}>
                Alle
              </Button>
            </div>
            {/* #432: Compact scraper health dots */}
            {scraperHealth.length > 0 && (
              <div className="mt-1.5 flex flex-wrap items-center gap-2 text-xs text-muted">
                <span>Scraper:</span>
                {scraperHealth.map((s) => {
                  const ok = s.is_active && s.consecutive_failures < 3;
                  const warn = s.is_active && s.consecutive_failures >= 3 && s.consecutive_failures < 10;
                  const off = !s.is_active;
                  const color = off ? "bg-red-500/60" : warn ? "bg-amber/80" : ok ? "bg-emerald-400/80" : "bg-zinc-500/40";
                  const tip = `${s.scraper_name}: ${off ? "deaktiviert" : s.consecutive_failures > 0 ? `${s.consecutive_failures} Fehler` : "OK"} (${s.total_successes}/${s.total_runs} erfolgreich)`;
                  return (
                    <span key={s.scraper_name} className="flex items-center gap-1" title={tip}>
                      <span className={`inline-block h-2 w-2 rounded-full ${color}`} />
                      {s.scraper_name}
                    </span>
                  );
                })}
              </div>
            )}
            {/* v1.7.35 (#985): zwei Spalten und sechs statt drei Treffer.
                Nutzerwunsch: "unten, ggf. sogar mehr Platz einraeumen
                (zwei Spalten)". Der Block hatte die halbe Breite, weil
                rechts daneben die E-Mails standen — die ziehen in den
                Docs-Bereich um. */}
            <div className="mt-3 grid gap-2 md:grid-cols-2">
              {(() => {
                // G61 (#1087 B3): was der Stellen-Tab zeigt, und nur mit
                // Punkten ueber 0 — vorher stand hier eine Stelle mit -2.
                const topJobs = topStellen(data.topJobs || []);
                return topJobs.length ? (
                  topJobs.map((job) => (
                    <button
                      key={job.hash}
                      type="button"
                      className="group flex min-w-0 w-full cursor-pointer items-center justify-between gap-3 rounded-xl border border-white/[0.04] px-4 py-3 text-left transition-all duration-150 hover:-translate-y-[1px] hover:border-sky/35 hover:bg-white/[0.06] hover:shadow-[0_8px_20px_rgba(14,165,233,0.12)] hover:text-ink"
                      data-top-stelle={job.hash}
                      onClick={() => { const z = zuStelle(job.hash); if (z) navigateTo(z.seite, z.intent); }}
                    >
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-[13px] font-medium text-ink">{job.title}</p>
                        <p className="truncate text-[12px] text-muted">
                          {job.company || "Unbekannt"}{job.location ? ` - ${job.location}` : ""}
                        </p>
                      </div>
                      <span className="shrink-0"><Badge tone="amber">{punkteText(job)}</Badge></span>
                    </button>
                  ))
                ) : (
                  /* v1.7.35 (#985): "Und die Stellensuche starten etwas
                     prominenter." Vorher ein Textlink in einer grauen
                     Zeile — der einzige Weg aus dem leeren Zustand sah
                     aus wie eine Fussnote. */
                  <div className="col-span-full flex flex-col items-center gap-3 py-6">
                    <p className="text-[13px] text-muted">
                      Noch keine Stellen gefunden.
                    </p>
                    <Button onClick={() => startJobsuche()}>
                      <Search size={15} />
                      Jobsuche in PBP starten
                    </Button>
                  </div>
                );
              })()}
            </div>
          </Card>
      </>
    ),
    import: (
      <>
        {/* #450: Dokument-Import (saubere Version, gleiche Logik wie Docs-Seite) */}
        <DashboardDocumentImport pushToast={pushToast} refreshChrome={refreshChrome} />
      </>
    ),
    recap: (
      <>
        {/* v1.7.0 (#576): Recap-Card — was hat sich seit deinem letzten Besuch getan */}
        <RecapCard pushToast={pushToast} navigateTo={navigateTo} />
      </>
    ),
  };

  return (
    <div id="page-dashboard" className="page active">
      {/* beta.35: h1 sr-only — Top-Bar zeigt Breadcrumb */}
      <h1 className="sr-only">Dashboard</h1>
      {/* G60 (#1087 B1, B5, A5): hoechstens EIN Hinweis vor dem Inhalt.
          Zuerst die Hinweiszone (Verbindung, Quellen, Suche nach sieben
          Tagen, bekanntes Update — lib/hinweisZone.js). Ist sie leer,
          kommen die weiteren Hinweise der Reihe nach, immer nur einer:
          Einstiegs-Hinweis, gelernter Hinweis, oeffentlicher Hinweis und
          zuletzt das Angebot der lokalen KI — dieses erst nach dem
          Einstieg. */}
      {hinweis ? (
        <HinweisZone hinweis={hinweis} onGesehen={hinweisGesehen} />
      ) : (
        <>
          {nebenStufe === 0 && <OnboardingHintBanner tab="dashboard" limit={1} onLeer={nachOnboarding} />}
          {nebenStufe === 1 && <AdaptiveHintBanner page="dashboard" limit={1} onLeer={nachAdaptiv} />}
        {nebenStufe === 2 && sichtbarePublic.length > 0 && (
          <div className="mb-4 space-y-2">
            {sichtbarePublic.slice(0, 1).map((hint) => (
              <div
                key={hint.id}
                className={`flex items-start justify-between gap-3 rounded-lg border px-4 py-3 text-sm ${
                  hint.type === "warning"
                    ? "border-amber/20 bg-amber/5 text-amber"
                    : "border-sky/20 bg-sky/5 text-sky"
                }`}
              >
                <div>
                  {hint.title && <span className="font-medium">{hint.title} </span>}
                  {hint.text}
                  {hint.url ? (
                    <>
                      {" "}
                      <a
                        href={sichereAdresse(hint.url)}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="font-medium underline underline-offset-2 hover:opacity-80"
                      >
                        {hint.url_label || "Mehr erfahren"} →
                      </a>
                    </>
                  ) : null}
                </div>
                <button aria-label="Schließen"
                  type="button"
                  onClick={() => {
                    const next = [...dismissedHints, hint.id];
                    setDismissedHints(next);
                    try { localStorage.setItem("pbp_dismissed_hints", JSON.stringify(next)); } catch {}
                  }}
                  className="shrink-0 rounded p-0.5 opacity-50 hover:opacity-100 transition-opacity"
                  title="Schließen"
                >
                  <X size={14} />
                </button>
              </div>
            ))}
          </div>
        )}
          {nebenStufe >= 3 && einstiegFertig && <LocalAiAutoDetectBanner pushToast={pushToast} navigateTo={navigateTo} />}
        </>
      )}

      {anpassenOffen ? (
        <DashboardAnpassen
          katalog={bereichsKatalog}
          bereiche={bereiche}
          onAendern={bereicheSpeichern}
          onZuruecksetzen={bereicheZuruecksetzen}
          onSchliessen={() => setAnpassenOffen(false)}
        />
      ) : (
        <div className="mb-3 flex justify-end">
          {/* #1013: nur noch das Symbol. Ein Meta-Bedienelement, das
              jeden Tag als Textzeile ueber dem Inhalt steht, kostet
              Platz fuer eine Funktion, die man selten braucht. */}
          <button
            type="button"
            onClick={() => setAnpassenOffen(true)}
            aria-label="Dashboard anpassen — Bereiche an- und abschalten, sortieren"
            title="Dashboard anpassen — Bereiche an- und abschalten, sortieren"
            className="flex h-9 w-9 items-center justify-center rounded-xl border border-white/5 bg-white/[0.03] text-muted transition hover:text-sky"
          >
            <Settings2 size={15} />
          </button>
        </div>
      )}

      {/* v1.7.35 (#985): die Bloecke stehen in der Reihenfolge, die der
          Nutzer gewaehlt hat — an- und abschaltbar, einklappbar.
          Nutzerwunsch vom 07.09.2026, dieselbe Bauweise wie der
          Prompt-Katalog aus #979. */}
      <div className="grid grid-cols-1 gap-6">
        {bereiche.filter((b) => b.sichtbar).map((b) => {
          const inhalt = bereichsInhalt[b.id];
          if (!inhalt) return null;
          const meta = bereichsKatalog.find((k) => k.id === b.id) || {};
          return (
            <DashboardBereich
              key={b.id}
              titel={b.id === "grenzfaelle" ? grenzfallTitel(grenzAnzahl) : (meta.titel || b.id)}
              offen={b.offen}
              onUmschalten={() => bereicheSpeichern(
                bereiche.map((x) => (x.id === b.id ? { ...x, offen: !x.offen } : x)))}
            >
              {inhalt}
            </DashboardBereich>
          );
        })}
      </div>

    </div>
  );
}


// v1.7.0 (#576): Recap-Card — zeigt was sich seit dem letzten Besuch getan hat.
// Wenn nichts passiert ist, wird die Card komplett ausgeblendet (auto-hide).
// User kann mit dem [x] auch manuell ausblenden bis morgen (LocalStorage-Flag).
// v1.7.0-beta.24 (#585): Auto-Detect-Banner — wenn Ollama erreichbar ist
// aber PBP-Lokale-KI auf 'off' steht, freundlicher Hinweis mit Aktivieren-CTA.
// Dismiss merkt sich 7 Tage in localStorage.
function LocalAiAutoDetectBanner({ pushToast, navigateTo }) {
  const [status, setStatus] = useState(null);
  const [dismissed, setDismissed] = useState(false);

  useEffect(() => {
    // Dismiss-Check
    try {
      const until = localStorage.getItem("pbp_local_ai_banner_dismissed_until");
      if (until && new Date(until) > new Date()) {
        setDismissed(true);
        return;
      }
    } catch {}
    fetch("/api/llm/status")
      .then((r) => r.ok ? r.json() : null)
      .then((d) => setStatus(d))
      .catch(() => {});
  }, []);

  if (dismissed || !status) return null;

  // Trigger-Bedingung: Ollama erreichbar, mind. 1 Modell, aber State=off
  const trigger = status.ollama_available
    && (status.available_models?.length || 0) > 0
    && status.user_state === "off";
  if (!trigger) return null;

  function dismissForWeek() {
    try {
      const d = new Date();
      d.setDate(d.getDate() + 7);
      localStorage.setItem("pbp_local_ai_banner_dismissed_until", d.toISOString());
    } catch {}
    setDismissed(true);
  }

  async function activate() {
    try {
      await postJson("/api/llm/state", { state: "active" });
      pushToast("Lokale KI aktiviert.", "success");
      setDismissed(true);
    } catch (err) {
      pushToast(`Aktivieren fehlgeschlagen: ${err.message}`, "danger");
    }
  }

  return (
    <Card className="rounded-2xl border-sky/30 bg-sky/[0.06]">
      <div className="flex items-start gap-3">
        <div className="text-2xl">🟡</div>
        <div className="flex-1">
          <p className="text-sm font-semibold text-ink mb-1">
            Ollama erkannt — willst du PBP-Lokale-KI aktivieren?
          </p>
          <p className="text-[12px] text-muted mb-3">
            Spart Claude-Tokens für Standard-Aufgaben (Doku-Klassifikation,
            Skill-Extraktion, Stellen-Vorfilterung). Daten bleiben lokal.
            Aktuell installiert: <strong className="text-ink">{(status.available_models || []).join(", ")}</strong>
          </p>
          <div className="flex items-center gap-2">
            <Button size="sm" onClick={activate}>
              Aktivieren
            </Button>
            <Button size="sm" variant="secondary" onClick={() => navigateTo("einstellungen", { tab: "ai" })}>
              In Einstellungen ansehen
            </Button>
            <button
              type="button"
              onClick={dismissForWeek}
              className="text-xs text-muted hover:text-ink underline ml-2"
            >
              Später (7 Tage)
            </button>
          </div>
        </div>
      </div>
    </Card>
  );
}



function RecapCard({ pushToast, navigateTo }) {
  const [recap, setRecap] = useState(null);
  const [dismissed, setDismissed] = useState(() => {
    try {
      const flag = localStorage.getItem("pbp_recap_dismissed_until");
      if (flag && Number(flag) > Date.now()) return true;
    } catch {}
    return false;
  });

  useEffect(() => {
    let cancelled = false;
    fetch("/api/recap")
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => { if (data && !cancelled) setRecap(data); })
      .catch(() => {});
    return () => { cancelled = true; };
  }, []);

  if (dismissed || !recap || !recap.has_anything) return null;

  const blocks = [];
  if (recap.new_jobs > 0) {
    blocks.push({
      icon: Search, color: "text-sky", label: "Neue Stellen",
      value: recap.new_jobs,
      onClick: () => navigateTo?.("stellen"),
    });
  }
  if (recap.new_applications > 0) {
    blocks.push({
      icon: Send, color: "text-teal", label: "Neue Bewerbungen",
      value: recap.new_applications,
      onClick: () => navigateTo?.("bewerbungen"),
    });
  }
  if (recap.new_emails > 0) {
    blocks.push({
      icon: Mail, color: "text-amber", label: "Neue E-Mails",
      value: recap.new_emails,
      onClick: () => navigateTo?.("bewerbungen"),
    });
  }
  if (recap.status_changes > 0) {
    blocks.push({
      icon: MessageSquareReply, color: "text-teal", label: "Statuswechsel",
      value: recap.status_changes,
      onClick: () => navigateTo?.("bewerbungen"),
    });
  }
  if (recap.overdue_followups > 0) {
    blocks.push({
      icon: ClipboardList, color: "text-coral", label: "Fällige Nachfassungen",
      value: recap.overdue_followups,
      onClick: () => navigateTo?.("bewerbungen"),
    });
  }
  if (recap.upcoming_meetings > 0) {
    blocks.push({
      icon: Calendar, color: "text-sky", label: "Anstehende Termine",
      value: recap.upcoming_meetings,
      onClick: () => navigateTo?.("kalender"),
    });
  }

  return (
    <Card className="rounded-2xl border-sky/15 bg-sky/[0.04]">
      <div className="flex items-start justify-between gap-3 mb-3">
        <div>
          <h2 className="text-sm font-semibold text-ink">Was hat sich getan?</h2>
          <p className="text-xs text-muted mt-0.5">
            Aktivität seit deinem letzten Besuch
          </p>
        </div>
        <button
          type="button"
          onClick={() => {
            // Bis morgen ausblenden (24h)
            try {
              localStorage.setItem(
                "pbp_recap_dismissed_until",
                String(Date.now() + 24 * 60 * 60 * 1000)
              );
            } catch {}
            setDismissed(true);
          }}
          className="text-muted hover:text-ink text-xs"
          title="Bis morgen ausblenden"
        >
          ✕
        </button>
      </div>
      <div className="grid gap-2 sm:grid-cols-3">
        {blocks.map((b, i) => (
          <button
            key={i}
            type="button"
            onClick={b.onClick}
            className="glass-card flex items-center gap-3 px-3 py-2.5 rounded-lg text-left hover:bg-white/[0.04] transition"
          >
            <b.icon size={16} className={b.color} />
            <div className="min-w-0 flex-1">
              <p className="text-xs text-muted">{b.label}</p>
              <p className="text-lg font-semibold text-ink">{b.value}</p>
            </div>
          </button>
        ))}
      </div>
      {recap.top_jobs?.length > 0 && (
        <div className="mt-3 pt-3 border-t border-white/5">
          <p className="text-xs text-muted mb-1.5">Top neue Stellen:</p>
          <ul className="space-y-1">
            {recap.top_jobs.slice(0, 3).map((j) => (
              <li key={j.hash} className="text-[12px] text-muted">
                <span className="text-teal font-mono mr-1.5">[{scoreText(punkteWert(j))}]</span>
                <span className="text-ink/90">{j.title}</span>
                <span className="text-muted"> bei {j.company}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </Card>
  );
}



function DashboardDocumentImport({ pushToast, refreshChrome }) {
  const fileRef = useRef(null);
  const [uploading, setUploading] = useState(false);
  const [dragActive, setDragActive] = useState(false);
  // #1459: je Datei, was PBP erkannt hat und was als Naechstes kommt (statt nur "3 Dokumente hochgeladen").
  const [ablage, setAblage] = useState([]);

  async function processFiles(files) {
    if (!files?.length) return;
    setUploading(true);
    const ergebnisse = [];
    try {
      const signatures = new Set();
      for (const file of files) {
        const sig = createFileSignature(file);
        if (signatures.has(sig)) continue;
        signatures.add(sig);
        // #1459: eine Mail geht ueber den Mail-Weg (Zuordnung, Kontakt, Anhaenge), egal wo sie abgelegt wird.
        if (ablageWeg(file.name) === "mail") {
          try {
            ergebnisse.push(ergebnisAusMail(file.name, await uploadEmailFile(file)));
          } catch (err) {
            if (err?.status === 409) ergebnisse.push(ergebnisMailDoppelt(file.name, err));
            else throw err;
          }
        } else {
          ergebnisse.push(ergebnisAusDokument(file.name, await uploadDocumentFile(file)));
        }
      }
    } catch (err) {
      pushToast(`Nicht alles abgelegt: ${err.message}`, "danger");
    } finally {
      setUploading(false);
      if (ergebnisse.length) {
        setAblage(ergebnisse);
        // #1459: leise auffrischen. Ein Neuladen der Seite (forceReload) zeigte kurz die Ladeansicht und baute diese
        // Karte neu auf - die Ergebnisse je Datei verschwanden, kaum dass sie dastanden (gefunden vom Browser-Test).
        await refreshChrome({ quiet: true });
      }
    }
  }

  // #1459: PBP raet nicht — bei "nicht sicher" waehlt der Mensch die Art, erst dann kommt der naechste Schritt.
  async function artGewaehlt(ergebnis, wahl) {
    try {
      if (ergebnis.dokumentId) await putJson(`/api/document/${ergebnis.dokumentId}/doc-type`, { doc_type: wahl.typ });
      setAblage((liste) => liste.map((e) => (e === ergebnis ? { ...e, art: wahl.art, typ: wahl.typ, sicher: true } : e)));
    } catch (err) {
      pushToast(`Art nicht gespeichert: ${err.message}`, "danger");
    }
  }

  return (
    <Card className="mb-5 rounded-2xl">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <Upload size={14} className="text-teal" />
          <h2 className="text-sm font-semibold text-ink">Dokumente importieren</h2>
        </div>
        <div className="flex items-center gap-2">
          <EmailUploadButton pushToast={pushToast} />
          <input ref={fileRef} type="file" multiple accept=".pdf,.docx,.doc,.txt,.csv,.json,.xml,.rtf,.pptx,.xlsx,.odt,.odp,.ods,.eml,.msg,.png,.jpg,.jpeg" className="hidden"
            onChange={async (e) => { await processFiles(Array.from(e.target.files || [])); if (fileRef.current) fileRef.current.value = ""; }} />
          <Button size="sm" variant="ghost" onClick={() => fileRef.current?.click()} disabled={uploading}>
            {uploading ? "Importiere..." : "Dateien auswählen"}
          </Button>
        </div>
      </div>
      <div
        className={`mt-3 rounded-xl border-2 border-dashed px-4 py-4 text-center text-xs transition ${
          dragActive ? "border-sky/60 bg-sky/10 text-sky" : "border-white/10 text-muted"
        }`}
        onDragOver={(e) => { e.preventDefault(); setDragActive(true); }}
        onDragEnter={(e) => { e.preventDefault(); setDragActive(true); }}
        onDragLeave={(e) => { e.preventDefault(); if (e.currentTarget.contains(e.relatedTarget)) return; setDragActive(false); }}
        onDrop={async (e) => { e.preventDefault(); setDragActive(false); const files = await extractDroppedFiles(e.dataTransfer); await processFiles(files); }}
      >
        {dragActive ? "Loslassen zum Hochladen" : "Stellenanzeigen, Lebensläufe, Zeugnisse oder E-Mails hier ablegen — PBP sagt dir, was es erkannt hat"}
      </div>
      <AblageErgebnisse ergebnisse={ablage} onArtGewaehlt={artGewaehlt} onSchliessen={() => setAblage([])} />
    </Card>
  );
}

