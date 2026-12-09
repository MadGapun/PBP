import {
  AppWindow,
  SlidersHorizontal,
  BarChart3,
  BriefcaseBusiness,
  CalendarDays,
  ChevronDown,
  Copy,
  Coffee,
  ExternalLink,
  Heart,
  FolderOpen,
  HelpCircle,
  Link2,
  Link2Off,
  ListChecks,
  Menu,
  Monitor,
  Moon,
  Plus,
  RefreshCw,
  Search,
  Send,
  Settings2,
  Sun,
  Trash2,
  UserRound,
  UsersRound,
} from "lucide-react";
import { startTransition, useEffect, useEffectEvent, useRef, useState } from "react";

import { api, deleteRequest, optionalApi, postJson } from "@/api";
import { AppContext } from "@/app-context";
import {
  applyTheme,
  DEFAULT_PALETTE,
  loadCustom,
  loadMode,
  loadPreset,
  saveCustom,
  saveMode,
  savePreset,
  THEME_PRESETS,
} from "@/theme";
import ErrorBoundary from "@/components/ErrorBoundary";
import GlobalDocumentDropZone from "@/components/GlobalDocumentDropZone";
import JobsucheStatusBadge from "@/components/JobsucheStatusBadge";
import ProfileOnboarding from "@/components/ProfileOnboarding";
import { FragenTab, HilfeTab, MeldenTab, ProblemeTab } from "@/components/HilfeInhalt";
import HilfeFrage from "@/components/HilfeFrage";
import { SETTINGS_REITER } from "@/lib/einstellungenReiter";
import Sidebar from "@/components/Sidebar";
import ElwosaSidebarChat from "@/components/ElwosaSidebarChat";
import { chatStand } from "@/lib/elwosaStrom";
import MitClaude from "@/components/MitClaude";
import { Button, Card, Field, Modal, TextInput, ToastViewport } from "@/components/ui";
import ApplicationsPage from "@/pages/ApplicationsPage";
import ContactsPage from "@/pages/ContactsPage";
import DashboardPage from "@/pages/DashboardPage";
import JobsPage from "@/pages/JobsPage";
import ProfilePage from "@/pages/ProfilePage";
import SettingsPage from "@/pages/SettingsPage";
import CalendarPage from "@/pages/CalendarPage";
import TasksPage from "@/pages/TasksPage";
import DocumentsPage from "@/pages/DocumentsPage";
import StatsPage from "@/pages/StatsPage";
import { dialogRegistrieren } from "@/lib/bestaetigung";
import { naechsteFrageMs, neueLinieHinweis, unbekanntTitel } from "@/lib/updateStand";
import {
  ERNEUT_VERSUCHEN_TEXT,
  istSchonInstalliert,
  naechsteFrageMs as autoUpdateFrageMs,
  seitenleisteFuehrtZuEinstellungen,
  seitenleisteText,
  updateFehlerText,
} from "@/lib/autoUpdate";
import { ANFANG as VERBINDUNG_ANFANG, anzeigeStand, kiAnzeige, naechsteAbfrageMs, naechsterStand } from "@/lib/verbindung";
import { cn, copyToClipboard, parseHashZiel, parsePageFromHash, resolveLegacyAction, sprungAusHash } from "@/utils";
import { zuSuchtreffer } from "@/lib/wege";
import {
  eingeklappt as seitenleisteEingeklappt, istSchmal, SCHLUESSEL_BREIT, SCHLUESSEL_SCHMAL, wahlAusText,
} from "@/lib/seitenleiste";
import { fehlerText, workflowPfad, zerlegePrompt } from "@/lib/promptAufloesung";
import { initActivityTracking, track } from "@/activity-tracking";
import { CLAUDE_BEENDEN_WEG } from "@/lib/claudeBeenden";
import { VIDEOS_HINWEIS, VIDEOS_TITEL, VIDEOS_ZIEL } from "@/lib/videos";

const DEFAULT_WORKSPACE = {
  has_profile: false,
  profile_name: null,
  profile: { completeness: 0, complete: 0, total: 9, missing_areas: [], positionen: 0, skills: 0, dokumente: 0 },
  sources: { active: 0, total: 0 },
  search: { status: "nie" },
  jobs: { active: 0 },
  applications: { total: 0, follow_ups_total: 0, follow_ups_due: 0 },
  readiness: {
    label: "Startklar machen",
    tone: "blue",
    headline: "Lege dein Profil an oder importiere vorhandene Unterlagen.",
    description: "Ohne Profil kann PBP noch nicht für Jobsuche, Export oder Bewerbungen arbeiten.",
    action_type: "prompt",
    action_target: "/ersterfassung",
    action_label: "Profil starten",
  },
  navigation: {},
};

const TAB_CONFIG = [
  { id: "dashboard", title: "Dashboard", icon: AppWindow, defaultMeta: "Status und Übersicht" },
  { id: "profil", title: "Profil", icon: UserRound, defaultMeta: "Lebenslauf-Basis und Vollständigkeit" },
  // G69 (#1087 D10): Suchbegriffe, Regler, Schwellen und Blacklist lagen
  // mitten im Profil (6.600 px Seitenhoehe) — eigener Bereich.
  { id: "suche", title: "Suche & Bewertung", icon: SlidersHorizontal, defaultMeta: "Suchbegriffe, Schwellen und Blacklist" },
  { id: "stellen", title: "Stellen", icon: BriefcaseBusiness, defaultMeta: "Treffer, Filter und Fit" },
  { id: "bewerbungen", title: "Bewerbungen", icon: Send, defaultMeta: "Aufgaben, Nachfassungen und Status" },
  { id: "kontakte", title: "Kontakte", icon: UsersRound, defaultMeta: "Personen mit Rollen und Historie" },
  { id: "dokumente", title: "Dokumente", icon: FolderOpen, defaultMeta: "Suche, Filter und Querverweis" },
  // #814/#815 (D35): eigener Bereich — Aufgaben hatten keinen Ort im Produkt
  { id: "aufgaben", title: "Aufgaben", icon: ListChecks, defaultMeta: "Aufgaben, Nachfassungen und Termine in einer Sicht" },
  { id: "kalender", title: "Kalender", icon: CalendarDays, defaultMeta: "Termine und ICS-Export" },
  { id: "statistiken", title: "Statistiken", icon: BarChart3, defaultMeta: "Charts, Trends und Export" },
  { id: "einstellungen", title: "Einstellungen", icon: Settings2, defaultMeta: "Quellen, Suche und Verhalten" },
];

function preferenceFlag(value) {
  return value === true || value === "true" || value === 1 || value === "1";
}

function isTypingTargetActive() {
  if (typeof document === "undefined") return false;
  const element = document.activeElement;
  if (!element) return false;
  const tagName = (element.tagName || "").toUpperCase();
  if (tagName === "INPUT" || tagName === "TEXTAREA" || tagName === "SELECT") return true;
  return Boolean(element.isContentEditable);
}

function displayProfileName(profile, duplicateNameCounts) {
  const name = (profile?.name || "").trim() || "Unbenanntes Profil";
  const key = name.toLocaleLowerCase("de-DE");
  if ((duplicateNameCounts.get(key) || 0) < 2) {
    return name;
  }
  return `${name} (ID ${profile.id})`;
}

function normalizeProfiles(profiles) {
  const dedupedById = new Map();
  for (const profile of profiles || []) {
    if (!profile?.id || dedupedById.has(profile.id)) continue;
    dedupedById.set(profile.id, profile);
  }

  const uniqueProfiles = [...dedupedById.values()];
  const duplicateNameCounts = new Map();
  for (const profile of uniqueProfiles) {
    const name = (profile?.name || "").trim() || "Unbenanntes Profil";
    const key = name.toLocaleLowerCase("de-DE");
    duplicateNameCounts.set(key, (duplicateNameCounts.get(key) || 0) + 1);
  }

  return uniqueProfiles.map((profile) => ({
    ...profile,
    display_name: displayProfileName(profile, duplicateNameCounts),
  }));
}

// v1.7.0 (#571): Globale Suche im Header — DB-weit ueber alle Entitaeten.
function GlobalSearch({ navigateTo, pushToast }) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState(null);
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  // G71 (#1087 H6): unter 768 px war die Suche ganz weg. Dort steht ein
  // Knopf, der das Feld ueber die volle Breite aufklappt.
  const [mobilOffen, setMobilOffen] = useState(false);
  const debounceRef = useRef(null);
  const containerRef = useRef(null);

  useEffect(() => {
    function onClickOutside(e) {
      if (containerRef.current && !containerRef.current.contains(e.target)) {
        setOpen(false);
        setMobilOffen(false);
      }
    }
    document.addEventListener("mousedown", onClickOutside);
    return () => document.removeEventListener("mousedown", onClickOutside);
  }, []);

  useEffect(() => {
    if (debounceRef.current) clearTimeout(debounceRef.current);
    if (!query || query.length < 2) {
      setResults(null);
      return;
    }
    debounceRef.current = setTimeout(async () => {
      setLoading(true);
      try {
        const data = await fetch(`/api/search?q=${encodeURIComponent(query)}&limit=6`)
          .then((r) => r.ok ? r.json() : null);
        setResults(data);
        setOpen(true);
      } catch {
        setResults(null);
      } finally {
        setLoading(false);
      }
    }, 280);
    return () => debounceRef.current && clearTimeout(debounceRef.current);
  }, [query]);

  // #1177 (G88): ein Klick auf einen Treffer OEFFNET das Objekt. Vorher setzte er nur `window.location.hash` auf eine Adresse im
  // Format `#bewerbungen?id=…`, die das Dashboard nicht liest — es blieb auf dem Dashboard (oder fiel dorthin zurueck), und
  // der Mensch sah nichts. Jetzt geht der Klick den Weg jedes anderen Klicks (`lib/wege.js`) ueber `navigateTo` mit Sprungziel.
  function handleResultClick(item) {
    setOpen(false);
    setMobilOffen(false);
    setQuery("");
    setResults(null);
    const ziel = zuSuchtreffer(item);
    if (ziel.meldung) {
      pushToast?.(ziel.meldung, "amber");
      return;
    }
    navigateTo(ziel.seite, ziel.intent);
  }

  return (
    <div ref={containerRef} className="relative shrink-0" data-globale-suche>
      <button
        type="button"
        aria-label="Suchen"
        aria-expanded={mobilOffen}
        onClick={() => setMobilOffen(!mobilOffen)}
        className="rounded-lg p-1.5 text-muted transition-colors hover:bg-white/[0.04] hover:text-ink md:hidden"
        data-suche-mobil
      >
        <Search size={18} />
      </button>
      <div className={cn(
        mobilOffen ? "fixed inset-x-4 top-14 z-[70]" : "hidden",
        "md:relative md:inset-auto md:top-auto md:z-auto md:block",
      )}>
      <input
        type="search"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        onFocus={() => results && setOpen(true)}
        onKeyDown={(e) => {
          if (e.key === "Escape") { setOpen(false); setMobilOffen(false); }
          // #1416: eine eindeutige Kennung oeffnet mit Enter direkt ihr Objekt
          const eindeutig = results?.groups?.find((g) => g.kind === "kennung" && g.eindeutig);
          if (e.key === "Enter" && eindeutig) handleResultClick(eindeutig.items[0]);
        }}
        placeholder="Suchen..."
        aria-label="Suchen"
        autoFocus={mobilOffen}
        className="w-full rounded-lg border border-white/8 bg-panel px-3 py-1.5 text-[13px] text-ink placeholder-muted focus:border-sky/40 focus:outline-none md:w-48 md:bg-white/[0.03] lg:w-64"
      />
      {open && results && results.total > 0 && (
        <div data-suchergebnisse className="absolute right-0 top-full mt-1 w-full md:w-[420px] max-h-[60vh] overflow-y-auto rounded-xl border border-white/10 bg-panel shadow-2xl shadow-black/40 z-[60]">
          {results.groups.map((group) => (
            <div key={group.kind} className="border-b border-white/5 last:border-b-0">
              <p className="px-3 pt-2 pb-1 text-xs uppercase tracking-[0.15em] text-teal">
                {group.label}
              </p>
              {group.kind === "kennung" && group.items.length > 1 ? (
                <p data-kennung-mehrdeutig className="px-3 pb-1 text-xs text-amber">
                  {group.items.length} Einträge beginnen mit dieser Kennung — wähle den richtigen.
                </p>
              ) : null}
              <ul>
                {group.items.map((item) => (
                  <li key={`${group.kind}-${item.kind}-${item.id}`}>
                    <button
                      type="button"
                      onClick={() => handleResultClick(item)}
                      className="w-full text-left px-3 py-2 hover:bg-white/[0.04] transition-colors"
                    >
                      <p className="text-[13px] font-medium text-ink truncate">
                        {item.title}
                      </p>
                      <p className="text-xs text-muted truncate">
                        {item.subtitle}
                      </p>
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ))}
          <p className="px-3 py-1.5 text-xs text-muted border-t border-white/5">
            {results.total} Treffer
          </p>
        </div>
      )}
      {open && results && results.total === 0 && query.length >= 2 && (
        <div className="absolute right-0 top-full mt-1 w-full md:w-[420px] rounded-xl border border-white/10 bg-panel p-4 shadow-2xl shadow-black/40 z-[60]">
          <p className="text-sm text-muted">Keine Treffer für „{query}“</p>
        </div>
      )}
      {loading && (
        <div className="absolute right-2 top-1/2 -translate-y-1/2 text-muted text-xs">
          ...
        </div>
      )}
      </div>
    </div>
  );
}

// v1.6.7 (#562): Prompts-Tab in Hilfe & Support — listet alle MCP-Prompts.
function PromptsTab({ pushToast, copyPrompt }) {
  const [prompts, setPrompts] = useState(null);
  const [filter, setFilter] = useState("");
  const [error, setError] = useState(null);

  useEffect(() => {
    let alive = true;
    fetch("/api/prompts")
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((data) => { if (alive) setPrompts(data?.prompts || []); })
      .catch((e) => { if (alive) setError(e.message); });
    return () => { alive = false; };
  }, []);

  if (error) {
    return <p className="text-sm text-coral">Prompts konnten nicht geladen werden: {error}</p>;
  }
  if (prompts === null) {
    return <p className="text-sm text-muted">Lade...</p>;
  }

  // #979: Katalogeintraege tragen `id` (die Karte) und `prompt` (den
  // Builder). Zwei Eintraege duerfen auf denselben Builder zeigen — die
  // Liste darf deshalb nicht mehr nach `name` schluesseln.
  const kennung = (p) => p.prompt || p.name || p.id;
  const filtered = filter
    ? prompts.filter((p) =>
        (p.titel + " " + kennung(p) + " " + p.beschreibung).toLowerCase().includes(filter.toLowerCase())
      )
    : prompts;

  // Gruppieren nach Kategorie (Reihenfolge bleibt erhalten dank stabiler Sort vom Backend)
  const grouped = {};
  for (const p of filtered) {
    if (!grouped[p.kategorie]) grouped[p.kategorie] = [];
    grouped[p.kategorie].push(p);
  }

  return (
    <div className="space-y-4">
      <p className="text-sm text-muted">
        {prompts.length} Prompts — fertige Anleitungen für Claude. Der Knopf „Mit Claude“
        kopiert die Anleitung in die Zwischenablage — dann in Claude Desktop einfügen und absenden.
      </p>
      <input
        type="text"
        value={filter}
        onChange={(e) => setFilter(e.target.value)}
        placeholder="Filter nach Titel oder Beschreibung..."
        className="w-full rounded-lg border border-white/8 bg-white/[0.03] px-3 py-2 text-sm text-ink placeholder-muted focus:border-sky/40 focus:outline-none"
      />
      {filtered.length === 0 ? (
        <p className="text-sm text-muted">Keine Prompts gefunden.</p>
      ) : (
        Object.entries(grouped).map(([kategorie, items]) => (
          <div key={kategorie}>
            <h3 className="text-xs font-bold uppercase tracking-[0.2em] text-teal mb-2">
              {kategorie}
            </h3>
            <div className="space-y-1.5">
              {items.map((p) => (
                <div
                  key={p.id || p.name}
                  className="glass-card flex items-start justify-between gap-3 px-3 py-2.5 rounded-lg"
                >
                  <div className="flex-1 min-w-0">
                    <p className="text-[13px] font-medium text-ink">{p.titel}</p>
                    <p className="text-xs text-muted font-mono">
                      /{kennung(p)}
                      {p.parameter
                        ? " " + Object.entries(p.parameter).map(([k, v]) => `${k}=${v}`).join(" ")
                        : ""}
                    </p>
                    {p.beschreibung && (
                      <p className="text-[12px] text-muted mt-0.5">{p.beschreibung}</p>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={() => copyPrompt(`/${kennung(p)}`)}
                    className="inline-flex shrink-0 items-center gap-1 rounded-md bg-sky/15 hover:bg-sky/25 text-sky text-xs font-medium px-2.5 py-1.5 transition-colors"
                  >
                    <MitClaude size={12} />
                  </button>
                </div>
              ))}
            </div>
          </div>
        ))
      )}
    </div>
  );
}

export default function App() {
  const TOAST_DEDUP_WINDOW_MS = 5000;
  const [page, setPage] = useState(parsePageFromHash());
  const [intent, setIntent] = useState(() => {
    const ziel = parseHashZiel();
    const sprung = sprungAusHash(ziel);
    return sprung ? { page: ziel.page, ...sprung, nonce: Date.now() } : null;
  });
  // #630 (Stufe 1): manueller Refresh. Claude/MCP schreibt direkt in die DB;
  // ohne Live-Subscription muss der User neu laden, um Hintergrund-Aenderungen
  // zu sehen. Der Aktualisieren-Button bumpt refreshNonce -> die aktive Page
  // wird ueber den ErrorBoundary-key neu gemountet und laedt ihre Daten frisch.
  const [refreshNonce, setRefreshNonce] = useState(0);
  const [lastSync, setLastSync] = useState(() =>
    new Date().toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" })
  );
  function doRefresh() {
    setRefreshNonce((n) => n + 1);
    setLastSync(new Date().toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" }));
  }
  const [reloadKey, setReloadKey] = useState(0);
  const [themeMode, setThemeModeState] = useState(() => loadMode());
  const [themeCustom, setThemeCustomState] = useState(() => loadCustom());
  // v1.7.0-beta.57 (#626): Aktiver Theme-Preset (default = "default")
  const [themePreset, setThemePresetState] = useState(() => loadPreset());

  useEffect(() => {
    applyTheme(themeMode, themeCustom, themePreset);
  }, [themeMode, themeCustom, themePreset]);

  // v1.7.0-beta.45 (#623): Wiki-Hint pro Page-Mount triggern.
  // Backend deduppt per Profil/Route/Tag — wir feuern bei jedem
  // Wechsel, kein Spam-Risiko.
  useEffect(() => {
    if (!page) return;
    const t = setTimeout(() => {
      postJson("/api/wiki/request-hint", { page }).catch(() => {});
    }, 800); // kurze Verzoegerung — vermeidet Burst bei Schnell-Klicks
    return () => clearTimeout(t);
  }, [page]);

  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return undefined;
    const media = window.matchMedia("(prefers-color-scheme: light)");
    const handler = () => {
      if (themeMode === "system") applyTheme("system", themeCustom, themePreset);
    };
    if (media.addEventListener) media.addEventListener("change", handler);
    else media.addListener(handler);
    return () => {
      if (media.removeEventListener) media.removeEventListener("change", handler);
      else media.removeListener(handler);
    };
  }, [themeMode, themeCustom]);

  function setThemeMode(mode) {
    setThemeModeState(mode);
    saveMode(mode);
  }

  function setThemeColor(mode, tokenKey, rgbString) {
    setThemeCustomState((prev) => {
      const next = {
        light: { ...(prev.light || {}) },
        dark: { ...(prev.dark || {}) },
      };
      if (rgbString) next[mode][tokenKey] = rgbString;
      else delete next[mode][tokenKey];
      saveCustom(next);
      return next;
    });
  }

  function resetThemeMode(mode) {
    setThemeCustomState((prev) => {
      const next = {
        light: mode === "light" ? {} : { ...(prev.light || {}) },
        dark: mode === "dark" ? {} : { ...(prev.dark || {}) },
      };
      saveCustom(next);
      return next;
    });
  }

  function resetAllTheme() {
    setThemeModeState("system");
    saveMode("system");
    setThemeCustomState({ light: {}, dark: {} });
    saveCustom({ light: {}, dark: {} });
    setThemePresetState("default");
    savePreset("default");
  }

  // v1.7.0-beta.57 (#626): Preset auswaehlen — wischt Custom-Overrides
  // BEWUSST NICHT, damit User auf Preset-Basis weiter feinjustieren
  // koennen. Reset-Buttons im Settings-UI raeumen die Overrides explizit.
  function setThemePreset(presetId) {
    const valid = THEME_PRESETS.some((p) => p.id === presetId) ? presetId : "default";
    setThemePresetState(valid);
    savePreset(valid);
  }
  const [chrome, setChrome] = useState({
    loading: true,
    status: { has_profile: false },
    workspace: DEFAULT_WORKSPACE,
    profiles: [],
    profile: null,
    wizardCompleted: false,
    searchStatus: { status: "nie" },
    profileOnboarding: {
      profileId: "",
      started: false,
      completed: false,
      dismissed: false,
    },
  });
  const [toasts, setToasts] = useState([]);
  const [createProfileOpen, setCreateProfileOpen] = useState(false);
  const [createProfileForm, setCreateProfileForm] = useState({ name: "", email: "" });
  const [deleteState, setDeleteState] = useState({ open: false, profile: null, confirm: "" });
  const [profileMenuOpen, setProfileMenuOpen] = useState(false);
  const profileMenuRef = useRef(null);
  const [wizardOpen, setWizardOpen] = useState(true);
  const [profileOnboardingOpen, setProfileOnboardingOpen] = useState(false);
  // #1376: über die Hilfe wieder geöffnet (Profil-ID) - dann schließt kein Neuladen der Daten den Dialog,
  // auch wenn die Einrichtung schon abgeschlossen ist.
  const einrichtungManuellRef = useRef("");
  const [helpOpen, setHelpOpen] = useState(false);
  const [helpTab, setHelpTab] = useState("hilfe");
  const [mcpHelpOpen, setMcpHelpOpen] = useState(false);
  // #1144: antwortet der PBP-Server ueberhaupt noch? Vorher blieb die Zeile
  // "Claude Desktop: verbunden" gruen stehen, wenn PBP beendet wurde.
  const [serverErreichbar, setServerErreichbar] = useState(true);
  // v1.7.0 (#583): Lokale-AI-Status + Erklaerungs-Modal
  const [llmStatus, setLlmStatus] = useState({ ui_state: "not_installed" });
  const [llmHelpOpen, setLlmHelpOpen] = useState(false);
  const [updateInfo, setUpdateInfo] = useState(null);
  // G72 (#1087 E4): Text, den der Browser nicht in die Zwischenablage
  // lassen wollte — steht dann im Fenster zum Selbstkopieren.
  const [manuellKopieren, setManuellKopieren] = useState("");
  // G67 (#1087 H5): EIN Bestaetigungsdialog statt window.confirm. Die
  // Browser-Rueckfrage sah in jedem Browser anders aus, war englisch
  // beschriftet und liess sich nicht gestalten.
  const [bestaetigung, setBestaetigung] = useState(null);
  function bestaetigen({ titel = "Bist du sicher?", text = "", ja = "Ja", nein = "Abbrechen", gefahr = true } = {}) {
    return new Promise((resolve) => {
      setBestaetigung({ titel, text, ja, nein, gefahr, resolve });
    });
  }
  // G67 (#1087 H5): Kleines geht sofort weg; der Toast bietet den Rueckweg.
  useEffect(() => dialogRegistrieren(bestaetigen), []);

  function geloeschtMitRueckweg(antwort, meldung, nachher) {
    const rueckweg = antwort?.rueckweg;
    pushToast(meldung, "success", rueckweg ? {
      duration: 9000,
      dedupe: false,
      action: {
        label: "Rückgängig",
        onClick: async () => {
          try {
            await postJson("/api/wiederherstellen", rueckweg);
            await nachher?.();
            pushToast("Wiederhergestellt.", "success");
          } catch (err) {
            pushToast(`Wiederherstellen hat nicht geklappt: ${err.message}`, "danger");
          }
        },
      },
    } : {});
  }

  function bestaetigungBeenden(antwort) {
    bestaetigung?.resolve?.(antwort);
    setBestaetigung(null);
  }
  // beta.35: aktiver Sub-Pfad fuer Top-Bar-Breadcrumb
  const [currentSubPath, setCurrentSubPath] = useState("");
  // #508: Sidebar-Collapsed-State (persistiert). #1170 U15: in schmalen Fenstern (neben Claude Desktop) ohne eigene
  // Wahl eingeklappt; die Wahl wird je Breitenklasse gemerkt (lib/seitenleiste.js).
  const [fensterSchmal, setFensterSchmal] = useState(() => {
    try { return istSchmal(window.innerWidth); } catch { return false; }
  });
  const [wahlBreit, setWahlBreit] = useState(() => {
    try { return wahlAusText(localStorage.getItem(SCHLUESSEL_BREIT)) === true; } catch { return false; }
  });
  const [wahlSchmal, setWahlSchmal] = useState(() => {
    try { return wahlAusText(localStorage.getItem(SCHLUESSEL_SCHMAL)); } catch { return null; }
  });
  const sidebarCollapsed = seitenleisteEingeklappt(fensterSchmal, wahlBreit, wahlSchmal);
  useEffect(() => {
    const aendern = () => setFensterSchmal(istSchmal(window.innerWidth));
    window.addEventListener("resize", aendern);
    return () => window.removeEventListener("resize", aendern);
  }, []);
  const recentToastsRef = useRef(new Map());
  const liveUpdateTokenRef = useRef("");
  const liveUpdateSeenRef = useRef(false);
  const liveRefreshPendingRef = useRef(false);
  const liveSyncInFlightRef = useRef(false);
  const ownSaveInFlightRef = useRef(false);

  useEffect(() => {
    if (!profileMenuOpen) return undefined;
    function handleClickOutside(e) {
      if (profileMenuRef.current && !profileMenuRef.current.contains(e.target)) {
        setProfileMenuOpen(false);
      }
    }
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, [profileMenuOpen]);

  function dismissToast(id) {
    setToasts((current) => current.filter((toast) => toast.id !== id));
  }

  function pushToast(message, tone = "sky", options = {}) {
    const normalizedMessage = String(message || "").trim();
    const dedupeEnabled = options?.dedupe !== false;
    const dedupeWindowMs = Number(options?.dedupeWindowMs || TOAST_DEDUP_WINDOW_MS);
    if (dedupeEnabled && normalizedMessage) {
      const key = `${tone}:${normalizedMessage}`;
      const now = Date.now();
      const lastShownAt = recentToastsRef.current.get(key) || 0;
      if (now - lastShownAt < dedupeWindowMs) {
        return;
      }
      recentToastsRef.current.set(key, now);
      if (recentToastsRef.current.size > 200) {
        for (const [existingKey, shownAt] of recentToastsRef.current.entries()) {
          if (now - shownAt > dedupeWindowMs * 2) {
            recentToastsRef.current.delete(existingKey);
          }
        }
      }
    }

    const id =
      typeof crypto !== "undefined" && crypto.randomUUID
        ? crypto.randomUUID()
        : `${Date.now()}-${Math.random()}`;
    setToasts((current) => [...current, { id, message: normalizedMessage || message, tone, action: options?.action }]);
    window.setTimeout(() => dismissToast(id), Number(options?.duration) || 4200);
  }

  // G72 (#1087 E4): EIN Weg fuer alles, was fuer Claude kopiert wird.
  // `optionen.erfolg` ersetzt die Standardmeldung. Scheitert das Kopieren
  // selbst (Browser verweigert die Zwischenablage), erscheint der Text in
  // einem Fenster zum Selbstkopieren — vorher stand dort die englische
  // Browsermeldung, und der Text war weg.
  async function copyPrompt(prompt, optionen = {}) {
    let promptToCopy = "";
    try {
      const rawPrompt = String(prompt || "").trim();
      promptToCopy = rawPrompt;

      // v1.7.120: ein "/name" ist IMMER ein Workflow, dessen Anleitung der
      // Server liefert. Laesst er sich nicht aufloesen, wird NICHTS
      // kopiert: der rohe Schraegstrich-Befehl kommt in Claude Desktop
      // als "diesen Skill gibt es nicht" an, und "Anleitung kopiert!"
      // darueber war eine Erfolgsmeldung ueber nichts (#994/#997).
      const zerlegt = zerlegePrompt(rawPrompt);
      if (zerlegt.istWorkflow) {
        let resolved = null;
        try {
          resolved = await api(workflowPfad(zerlegt));
        } catch (error) {
          resolved = null;
        }
        if (!resolved?.prompt) {
          pushToast(fehlerText(zerlegt.name), "danger", { duration: 12000 });
          return false;
        }
        promptToCopy = resolved.prompt;
      }

      try {
        await copyToClipboard(promptToCopy);
      } catch {
        setManuellKopieren(promptToCopy);
        pushToast("Kopieren hat nicht geklappt — der Text steht jetzt im Fenster zum Selbstkopieren.", "amber", { duration: 8000 });
        return false;
      }

      // #275: Warnung wenn Claude nicht verbunden
      const connStatus = chrome.status?.mcp_connection?.status;
      if (connStatus && connStatus !== "connected") {
        pushToast(
          "Claude Desktop scheint nicht verbunden zu sein. Bitte prüfen: 1) Läuft das PBP-Fenster noch? 2) Claude Desktop komplett beenden und neu starten. 3) In Claude Desktop (nicht in PBP) unter Einstellungen › Entwickler nachsehen, ob PBP dort als laufend steht.",
          "amber",
          { duration: 12000, dedupe: true }
        );
      }

      // G59 (#1087 A2): Kopieren ist kein Start. Der Zustand "läuft" kommt
      // erst, wenn Claude das Werkzeug aufruft (serverseitig in
      // erfassung_fortschritt_speichern / ersterfassung_starten).
      // G59 (#1087 A2): Kopieren ist kein Start. Bis v1.7.131 setzte diese
      // Funktion beim Kopieren von "/ersterfassung" den Einstieg auf
      // "läuft". Jetzt kommt der Zustand erst, wenn Claude das Werkzeug
      // aufruft (erfassung_fortschritt_speichern / ersterfassung_starten
      // setzen ihn serverseitig).
      pushToast(
        optionen.erfolg || "Anleitung kopiert! Wechsle jetzt zu Claude Desktop — Einfügen mit Strg+V (Cmd+V auf Mac).",
        "success",
        { duration: 10000, action: { label: "Zu Claude wechseln", onClick: () => { window.open("claude://", "_self"); } } }
      );
      return true;
    } catch (error) {
      // Hierher kommt nur noch ein Fehler beim AUFLOESEN (Anleitung nicht
      // ladbar) — das Kopieren selbst faengt der innere Block ab.
      pushToast(`Die Anleitung ließ sich nicht laden: ${error.message}`, "danger");
      return false;
    }
  }

  async function refreshChrome(options = {}) {
    const quiet = Boolean(options?.quiet);
    if (quiet && !options?.forceReload) {
      ownSaveInFlightRef.current = true;
    }
    try {
      const [status, workspace, profilesData, profile, wizardPreference, searchStatus] =
        await Promise.all([
          api("/api/status"),
          api("/api/workspace-summary"),
          api("/api/profiles"),
          optionalApi("/api/profile"),
          api("/api/user-preferences/wizard_completed"),
          api("/api/search-status"),
        ]);
      const activeProfileId =
        profile?.id || profilesData?.profiles?.find((item) => item.is_active)?.id || "";
      const [onboardingStartedPreference, onboardingCompletedPreference, onboardingDismissedPreference] =
        activeProfileId
          ? await Promise.all([
              api(`/api/user-preferences/profile_onboarding_started_${activeProfileId}`),
              api(`/api/user-preferences/profile_onboarding_completed_${activeProfileId}`),
              api(`/api/user-preferences/profile_onboarding_dismissed_${activeProfileId}`),
            ])
          : [{ value: false }, { value: false }, { value: false }];
      const profileOnboarding = {
        profileId: activeProfileId,
        started: preferenceFlag(onboardingStartedPreference?.value),
        completed: preferenceFlag(onboardingCompletedPreference?.value),
        dismissed: preferenceFlag(onboardingDismissedPreference?.value),
      };

      // After a quiet refresh (autosave), sync the live-update token so the
      // polling loop does not treat our own save as an external change and
      // force-reload the page.
      if (quiet && !options?.forceReload) {
        try {
          const liveState = await optionalApi("/api/live-update-token");
          if (liveState?.token) {
            liveUpdateTokenRef.current = String(liveState.token);
            liveUpdateSeenRef.current = true;
            liveRefreshPendingRef.current = false;
          }
        } catch {
          // best-effort – don't block the refresh
        } finally {
          ownSaveInFlightRef.current = false;
        }
      }

      startTransition(() => {
        setChrome({
          loading: false,
          status,
          workspace: workspace || DEFAULT_WORKSPACE,
          profiles: profilesData?.profiles || [],
          profile,
          wizardCompleted: Boolean(wizardPreference?.value),
          searchStatus: searchStatus || { status: "nie" },
          profileOnboarding,
        });
        setProfileOnboardingOpen(
          (profileOnboarding.started && !profileOnboarding.completed && !profileOnboarding.dismissed) ||
            (Boolean(activeProfileId) && einrichtungManuellRef.current === activeProfileId)
        );
        if (!quiet || options?.forceReload) {
          setReloadKey((current) => current + 1);
        }
      });
    } catch (error) {
      if (!quiet) {
        pushToast(`Dashboard konnte nicht geladen werden: ${error.message}`, "danger");
      }
      startTransition(() => {
        setChrome((current) => ({ ...current, loading: false }));
      });
    }
  }

  const syncHash = useEffectEvent(() => {
    const ziel = parseHashZiel();
    setPage(ziel.page);
    const sprung = sprungAusHash(ziel);
    if (sprung) setIntent({ page: ziel.page, ...sprung, nonce: Date.now() });
  });

  const syncLiveUpdates = useEffectEvent(async () => {
    if (liveSyncInFlightRef.current) return;
    liveSyncInFlightRef.current = true;
    try {
      const liveState = await optionalApi("/api/live-update-token");
      if (!liveState?.token) return;

      const nextToken = String(liveState.token);
      if (!liveUpdateSeenRef.current) {
        liveUpdateTokenRef.current = nextToken;
        liveUpdateSeenRef.current = true;
        liveRefreshPendingRef.current = false;
        return;
      }

      const changed = nextToken !== liveUpdateTokenRef.current;
      if (changed) {
        liveUpdateTokenRef.current = nextToken;
      }

      // If a quiet save from this client is in-flight, the token change is
      // our own — absorb it and don't schedule a reload.
      if (ownSaveInFlightRef.current) {
        liveRefreshPendingRef.current = false;
        return;
      }

      if (!changed && !liveRefreshPendingRef.current) {
        return;
      }

      if (isTypingTargetActive()) {
        liveRefreshPendingRef.current = true;
        return;
      }

      liveRefreshPendingRef.current = false;
      await refreshChrome({ quiet: true, forceReload: true });
    } catch {
      // kein Toast: Polling soll im Hintergrund robust bleiben
    } finally {
      liveSyncInFlightRef.current = false;
    }
  });

  // Update-Check (#286, #1069). #1134: vorher fragte die Oberflaeche genau
  // einmal beim Laden der Seite, und der Server merkte sich auch einen
  // Fehlschlag eine Stunde lang. Jetzt sagt der Server, wann erneut gefragt
  // werden darf (nach einem Fehlschlag bald, nach einem Erfolg in einer
  // Stunde), und "Jetzt pruefen" fragt sofort noch einmal.
  const [updatePruefung, setUpdatePruefung] = useState("ruhig");
  const [updateFrageNr, setUpdateFrageNr] = useState(0);
  useEffect(() => {
    let abgebrochen = false;
    let timer = null;
    async function frage(frisch) {
      if (frisch) setUpdatePruefung("prueft");
      const data = await optionalApi(
        frisch ? "/api/update-check?frisch=1" : "/api/update-check");
      if (abgebrochen) return;
      setUpdatePruefung("ruhig");
      // #1069: auch "keine Quelle hat geantwortet" wird angezeigt (kein
      // stilles "aktuell"); #1134: jede Antwort ersetzt die vorige, damit
      // ein spaeter gefundenes Update oder ein behobenes "unbekannt"
      // ankommt.
      if (data) setUpdateInfo(data);
      timer = setTimeout(() => frage(false), naechsteFrageMs(data));
    }
    frage(updateFrageNr > 0);
    return () => {
      abgebrochen = true;
      clearTimeout(timer);
    };
  }, [updateFrageNr]);

  // Auto-Update (#1093): Stand, laufender Lauf, Rueckfall. Fragt langsam, solange nichts passiert, und
  // fast sofort, solange ein Lauf in Arbeit ist (Fortschrittsbalken).
  const [autoUpdate, setAutoUpdate] = useState(null);
  const [autoUpdateNr, setAutoUpdateNr] = useState(0);
  useEffect(() => {
    let abgebrochen = false;
    let timer = null;
    async function lade() {
      const data = await optionalApi("/api/auto-update");
      if (abgebrochen) return;
      if (data) setAutoUpdate(data);
      timer = setTimeout(lade, autoUpdateFrageMs(data));
    }
    lade();
    return () => {
      abgebrochen = true;
      clearTimeout(timer);
    };
  }, [autoUpdateNr]);

  // Ein Klick im Hinweis oder in den Einstellungen: antworten, installieren, Meldung als gesehen vermerken.
  async function autoUpdateAktion(a) {
    try {
      if (a.art === "update-antwort") {
        await postJson("/api/auto-update/antwort", { antwort: a.antwort, bei_version: a.version });
        const gemerkt = {
          automatisch: "Gemerkt: PBP installiert Updates künftig selbst.",
          klick: "Gemerkt: Updates installierst du künftig mit einem Klick.",
          nein: "Gemerkt: PBP sagt nur Bescheid.",
          spaeter: "Gut, PBP fragt beim nächsten Update noch einmal.",
        }[a.antwort];
        if (gemerkt) pushToast(gemerkt, "success");
      } else if (a.art === "update-installieren") {
        if (a.erneut) {
          // #1358: eine Fassung, die schon einmal nicht startete – erst fragen, dann versuchen
          const ok = await bestaetigen({ titel: "Erneut versuchen?", text: ERNEUT_VERSUCHEN_TEXT, ja: "Erneut versuchen", gefahr: false });
          if (!ok) return;
        }
        await postJson("/api/auto-update/installieren", { version: a.version });
      } else if (a.art === "update-gesehen") {
        await postJson("/api/auto-update/rueckgang-gesehen", {});
      }
    } catch (error) {
      // #1243: der Grund des Servers (`text`), nicht nur „HTTP 400“
      pushToast(updateFehlerText(error), "danger");
    }
    setAutoUpdateNr((n) => n + 1);
  }
  // Eine Version, die schon installiert ist und nur auf den Neustart wartet, ist kein "Update verfuegbar" mehr.
  const updateSchonInstalliert = Boolean(updateInfo?.update_available) && istSchonInstalliert(autoUpdate, updateInfo?.latest_version);
  // Die Seitenleiste zeigt, was die FESTE Quelle des Auto-Updates weiss, sobald sie geantwortet hat: sagt die
  // allgemeine Pruefung "Stand unbekannt" (kein Netz fuer ihre Quellen), die feste aber "neu" oder "aktuell",
  // gilt die Auskunft, die da ist.
  const auPruefung = autoUpdate?.verfuegbar ? autoUpdate.pruefung : null;
  const auNeu = autoUpdate?.verfuegbar && autoUpdate.neu?.status === "neu" ? autoUpdate.neu.version : "";
  const seitenleisteUpdate = auNeu
    ? { stand: "neu", version: auNeu, url: updateInfo?.release_url || "https://github.com/MadGapun/PBP/releases/latest" }
    : updateInfo?.update_available && !updateSchonInstalliert
      ? { stand: "neu", version: updateInfo.latest_version || "", url: updateInfo.release_url || "" }
      : { stand: (updateInfo?.stand === "unbekannt" && (auPruefung?.status === "aktuell" || auPruefung?.status === "unvollstaendig"))
          ? "geprueft" : updateInfo?.stand || "", version: updateInfo?.latest_version || "", url: updateInfo?.release_url || "" };

  useEffect(() => {
    refreshChrome();
    // v1.7.0-beta.26 (#594 Stufe 1): Activity-Tracking initialisieren
    optionalApi("/api/status").then((s) => {
      const ver = s?.pbp_version || "unknown";
      initActivityTracking(ver);
      // Initial Page-View
      try { track.pageView(parsePageFromHash()); } catch {}
    });
  }, []);

  // v1.7.0-beta.26: Verweildauer-Tracking — beim Page-Wechsel emit dwell-Event
  const _pageEntryRef = useRef({ page: null, ts: Date.now() });
  useEffect(() => {
    const prev = _pageEntryRef.current;
    if (prev.page && prev.page !== page) {
      try { track.dwell(prev.page, Date.now() - prev.ts); } catch {}
    }
    _pageEntryRef.current = { page, ts: Date.now() };
  }, [page]);

  useEffect(() => {
    window.addEventListener("hashchange", syncHash);
    return () => window.removeEventListener("hashchange", syncHash);
  }, [syncHash]);

  useEffect(() => {
    let cancelled = false;
    let timer = null;

    const tick = async () => {
      if (cancelled) return;
      await syncLiveUpdates();
      if (cancelled) return;
      timer = window.setTimeout(tick, 2000);
    };

    tick();
    return () => {
      cancelled = true;
      liveRefreshPendingRef.current = false;
      liveSyncInFlightRef.current = false;
      if (timer) {
        window.clearTimeout(timer);
      }
    };
  }, [syncLiveUpdates]);

  // #359: Periodically poll connection status independently of DB changes.
  // Without this, the Lebensanzeige only updates when the live-update token
  // changes (i.e. on DB writes), leaving it stale at "disconnected".
  // #1144: bleibt die Antwort aus, zaehlt das. Nach dem ersten Fehlschlag wird
  // bald noch einmal gefragt, nach dem zweiten steht in der Seitenleiste
  // "PBP antwortet nicht" statt eines gruenen "verbunden", und die erste
  // Antwort nimmt es zurueck — samt Nachladen der Seite, denn waehrend des
  // Ausfalls blieben alle Abfragen leer.
  useEffect(() => {
    let cancelled = false;
    let timer = null;
    let stand = VERBINDUNG_ANFANG;
    const abfragen = async () => {
      if (cancelled) return;
      let status = null;
      let antwortKam = false;
      try {
        status = await optionalApi("/api/status");
        antwortKam = status !== null;
      } catch {
        // Eine Fehlerantwort (z.B. HTTP 500) ist eine Antwort: der Server lebt.
        antwortKam = true;
      }
      if (cancelled) return;
      const vorher = stand;
      stand = naechsterStand(stand, antwortKam);
      if (stand.erreichbar !== vorher.erreichbar) {
        startTransition(() => setServerErreichbar(stand.erreichbar));
        if (stand.erreichbar) {
          liveRefreshPendingRef.current = true;  // der naechste Takt laedt nach
          pushToast("PBP antwortet wieder.", "success");
        } else {
          pushToast(
            "PBP antwortet nicht mehr. Läuft das PBP-Fenster noch? Wenn nicht, starte PBP neu.",
            "amber",
            { duration: 10000 }
          );
        }
      }
      if (status?.mcp_connection) {
        startTransition(() => {
          setChrome((prev) => {
            if (prev.status?.mcp_connection?.status === status.mcp_connection.status) return prev;
            return { ...prev, status: { ...prev.status, mcp_connection: status.mcp_connection } };
          });
        });
      }
      timer = window.setTimeout(abfragen, naechsteAbfrageMs(stand));
    };
    timer = window.setTimeout(abfragen, naechsteAbfrageMs(stand));
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, []);

  // v1.7.0 (#583): Lokale-AI-Status pollen — alle 60s ein Check.
  useEffect(() => {
    let cancelled = false;
    const pollLlm = async () => {
      if (cancelled) return;
      try {
        const data = await optionalApi("/api/llm/status");
        if (data?.ui_state && !cancelled) {
          startTransition(() => setLlmStatus(data));
        }
      } catch {}
    };
    pollLlm();
    const id = window.setInterval(pollLlm, 60000);
    return () => { cancelled = true; window.clearInterval(id); };
  }, []);

  function navigateTo(nextPage, nextIntent = null) {
    setIntent(nextIntent ? { page: nextPage, ...nextIntent, nonce: Date.now() } : null);
    setPage(nextPage);
    // beta.35: Sub-Pfad bei Hauptbereich-Wechsel reseten. #1214: nur bei einem WECHSEL - ein erneuter Klick auf die aktuelle
    // Seite liess den Reiter der Einstellungen offen, der Pfad oben aber verlor ihn (die Seite meldet ihn nur, wenn er sich
    // aendert).
    if (nextPage !== page) setCurrentSubPath("");
    if (parsePageFromHash() !== nextPage || window.location.hash.includes("/")) {
      // #1215: Springt der Mensch aus einem Dialog heraus, ist dessen Verlaufseintrag der oberste. Er wird zum Eintrag des Ziels,
      // statt dass das Ziel obenauf kommt und der Dialog als toter Schritt darunter liegen bleibt (die Zurueck-Taste haette
      // einmal nichts getan). Das Aendern der Adresse ohne neuen Eintrag loest kein `hashchange` aus - die Seite ist oben
      // schon gesetzt.
      let ersetzt = false;
      if (window.history.state?.pbpDialog != null) {
        try {
          window.history.replaceState(null, "", `#${nextPage}`);
          ersetzt = true;
        } catch {
          // eingebettet oder gesperrt: dann bleibt es beim Hash
        }
      }
      if (!ersetzt) window.location.hash = nextPage;
    }
    // v1.7.0-beta.26 (#594 Stufe 1): Page-View tracken
    try { track.pageView(nextPage); } catch {}
  }

  // #508: Sidebar-Collapse persistieren - je Breitenklasse (#1170 U15)
  function toggleSidebar() {
    const next = !sidebarCollapsed;
    if (fensterSchmal) {
      setWahlSchmal(next);
      try { localStorage.setItem(SCHLUESSEL_SCHMAL, next ? "1" : "0"); } catch {}
    } else {
      setWahlBreit(next);
      try { localStorage.setItem(SCHLUESSEL_BREIT, next ? "1" : "0"); } catch {}
    }
  }

  // #508: Aktueller Seitentitel fuer die Top-Bar
  const currentPageTitle = TAB_CONFIG.find((t) => t.id === page)?.title || "";

  async function executeAction(action) {
    if (!action) return;
    if (action.prompt) {
      await copyPrompt(action.prompt);
      return;
    }

    const resolved = resolveLegacyAction(action.action_target || action.actionTarget);
    if (resolved) {
      navigateTo(resolved.page, resolved);
      return;
    }

    if (action.action_type === "page" && action.action_target) {
      navigateTo(action.action_target);
      return;
    }

    if (action.action_type === "prompt" && action.action_target) {
      await copyPrompt(action.action_target);
    }
  }

  async function handleReadinessAction() {
    const readiness = chrome.workspace?.readiness;
    if (!readiness) return;
    if (readiness.action_type === "prompt") {
      await copyPrompt(readiness.action_target);
      return;
    }
    if (readiness.action_target) {
      navigateTo(readiness.action_target);
    }
  }

  async function handleProfileSwitch(profileId) {
    try {
      await postJson("/api/profiles/switch", { profile_id: profileId });
      await refreshChrome();
      pushToast("Aktives Profil gewechselt.", "success");
    } catch (error) {
      pushToast(`Profilwechsel fehlgeschlagen: ${error.message}`, "danger");
    }
  }

  async function handleCreateProfile(event) {
    event.preventDefault();
    try {
      const response = await postJson("/api/profiles/new", createProfileForm);
      if (response?.id) {
        try {
          await Promise.all([
            postJson(`/api/user-preferences/profile_onboarding_started_${response.id}`, { value: true }),
            postJson(`/api/user-preferences/profile_onboarding_completed_${response.id}`, { value: false }),
            postJson(`/api/user-preferences/profile_onboarding_dismissed_${response.id}`, { value: false }),
            postJson(`/api/user-preferences/profile_onboarding_conversation_${response.id}`, {
              value: "idle",
            }),
          ]);
          setProfileOnboardingOpen(true);
        } catch (preferenceError) {
          pushToast(
            `Profil wurde erstellt, aber das Setup konnte nicht vorbereitet werden: ${preferenceError.message}`,
            "danger"
          );
        }
      }
      setCreateProfileOpen(false);
      setCreateProfileForm({ name: "", email: "" });
      await refreshChrome();
      navigateTo("dashboard");
      pushToast("Neues Profil erstellt.", "success");
    } catch (error) {
      pushToast(`Profil konnte nicht erstellt werden: ${error.message}`, "danger");
    }
  }

  async function handleDeleteProfile() {
    try {
      await deleteRequest(`/api/profiles/${deleteState.profile.id}`);
      setDeleteState({ open: false, profile: null, confirm: "" });
      await refreshChrome();
      pushToast("Profil gelöscht.", "success");
    } catch (error) {
      pushToast(`Löschen fehlgeschlagen: ${error.message}`, "danger");
    }
  }

  async function closeWizard(completed = false) {
    setWizardOpen(false);
    if (completed) {
      try {
        await postJson("/api/user-preferences/wizard_completed", { value: true });
      } catch (error) {
        pushToast(`Wizard-Status konnte nicht gespeichert werden: ${error.message}`, "danger");
      }
    }
  }

  async function dismissProfileOnboarding() {
    const profileId = chrome.profileOnboarding?.profileId || chrome.profile?.id;
    einrichtungManuellRef.current = "";
    setProfileOnboardingOpen(false);
    if (!profileId) return;
    try {
      await postJson(`/api/user-preferences/profile_onboarding_dismissed_${profileId}`, {
        value: true,
      });
      startTransition(() => {
        setChrome((current) => ({
          ...current,
          profileOnboarding: { ...current.profileOnboarding, dismissed: true },
        }));
      });
    } catch (error) {
      pushToast(`Onboarding konnte nicht geschlossen werden: ${error.message}`, "danger");
    }
  }

  async function reopenProfileOnboarding() {
    const profileId = chrome.profileOnboarding?.profileId || chrome.profile?.id;
    einrichtungManuellRef.current = profileId || "";
    setProfileOnboardingOpen(true);
    if (!profileId) return;
    try {
      await postJson(`/api/user-preferences/profile_onboarding_dismissed_${profileId}`, {
        value: false,
      });
      startTransition(() => {
        setChrome((current) => ({
          ...current,
          profileOnboarding: { ...current.profileOnboarding, dismissed: false },
        }));
      });
    } catch (error) {
      pushToast(`Onboarding konnte nicht erneut geöffnet werden: ${error.message}`, "danger");
    }
  }

  async function completeProfileOnboarding() {
    const profileId = chrome.profileOnboarding?.profileId || chrome.profile?.id;
    einrichtungManuellRef.current = "";
    setProfileOnboardingOpen(false);
    if (!profileId) return;
    try {
      await Promise.all([
        postJson(`/api/user-preferences/profile_onboarding_started_${profileId}`, { value: true }),
        postJson(`/api/user-preferences/profile_onboarding_completed_${profileId}`, { value: true }),
        postJson(`/api/user-preferences/profile_onboarding_dismissed_${profileId}`, { value: false }),
      ]);
      await refreshChrome();
      pushToast("Profil-Setup abgeschlossen.", "success");
    } catch (error) {
      pushToast(`Onboarding konnte nicht abgeschlossen werden: ${error.message}`, "danger");
    }
  }

  const readiness = chrome.workspace?.readiness || DEFAULT_WORKSPACE.readiness;
  const profileOptions = normalizeProfiles(chrome.profiles);
  const activeProfileId = chrome.profile?.id || profileOptions.find((item) => item.is_active)?.id || "";
  // #1428: der Schluessel des Chats wechselt nur bei einem echten Profilwechsel
  const chatStandRef = useRef({ id: "", nr: 0 });
  chatStandRef.current = chatStand(chatStandRef.current, activeProfileId);
  const profileOptionIds = new Set(profileOptions.map((item) => item.id));
  const selectedProfileId = profileOptionIds.has(activeProfileId)
    ? activeProfileId
    : profileOptions.find((item) => item.is_active)?.id || profileOptions[0]?.id || "";
  const currentProfile = profileOptions.find((p) => p.id === selectedProfileId);
  const currentProfileName = currentProfile?.display_name || "Kein Profil";
  // #1369: `showWizard` wurde hier berechnet und nirgends gelesen (ein nie angeschlossener Einrichtungs-Ablauf). Der Weg
  // der Einrichtung steht jetzt in der Schritt-Leiste (#1365) und auf der Profilseite ("Was noch fehlt").
  // #1376: ob der Dialog von selbst aufgeht, entscheidet allein `profileOnboardingOpen` (begonnen, nicht abgeschlossen,
  // nicht geschlossen); geöffnet über die Hilfe geht er auch nach dem Abschluss auf.
  const showProfileOnboarding = !chrome.loading && chrome.status?.has_profile && profileOnboardingOpen;
  const profileIsComplete = (chrome.workspace?.profile?.completeness || 0) >= 100;
  // G60 (#1087 B1): die Kopfleiste nur noch auf dem Dashboard — auf dem
  // Aufgaben-Tab standen vorher drei Bloecke, die nichts mit Aufgaben zu
  // tun hatten. Ohne Profil erklaert der Einstieg selbst, was fehlt.
  const showWorkspaceStrip =
    !chrome.loading &&
    page === "dashboard" &&
    Boolean(chrome.status?.has_profile) &&
    !profileIsComplete &&
    (chrome.workspace?.readiness?.stage || readiness.stage) !== "im_fluss";
  const showReadinessActionButton =
    (readiness.action_target || "").toString().toLowerCase() !== "dashboard" &&
    (readiness.action_label || "").toString().toLowerCase() !== "dashboard ansehen";

  async function startJobsuche(options = {}) {
    // #461: Dashboard-Button soll die Suche wirklich starten statt nur
    // den Prompt zu kopieren. Gibt bei Erfolg ein Toast + refresht Chrome,
    // damit die Statusanzeige den neuen Job sieht.
    try {
      const result = await postJson("/api/jobsuche/start", options);
      if (result?.status === "gestartet") {
        // #1096/#906: eine Stellenart ohne laufende Quelle wird genannt
        const ohne = (result.stellentyp_ohne_quelle || []).map((b) => b.stellentyp);
        pushToast(
          `Jobsuche läuft auf ${result.quellen?.length || 0} Portalen. Fortschritt siehst du in der Sidebar.`
            + (ohne.length ? ` Für ${ohne.join(", ")} läuft dabei keine Quelle — unter Einstellungen › Quellen eine passende auswählen.` : ""),
          ohne.length ? "amber" : "teal",
          ohne.length ? { duration: 12000 } : undefined,
        );
        refreshChrome();
        return result;
      }
      if (result?.status === "laeuft_bereits") {
        pushToast("Eine Jobsuche läuft bereits.", "amber");
        return result;
      }
      if (result?.status === "keine_quellen") {
        pushToast(
          "Keine Job-Quellen aktiviert — bitte unter Einstellungen → Job-Quellen auswählen.",
          "amber",
          { duration: 6000 },
        );
        return result;
      }
      if (result?.status === "nur_manuelle_quellen") {
        pushToast(
          "Alle gewählten Quellen laufen nur über die Claude-Erweiterung im Browser.",
          "amber",
          { duration: 6000 },
        );
        return result;
      }
      return result;
    } catch (error) {
      pushToast(error?.message || "Jobsuche konnte nicht gestartet werden.", "rose");
      throw error;
    }
  }

  const appContext = {
    page,
    intent,
    clearIntent: () => setIntent(null),
    // #1170 U17: eine Seite nennt den Teil, in dem der Mensch gerade ist (Pfad oben). Ein Ereignis ginge verloren, wenn die
    // Seite beim ersten Zeichnen meldet: Kind-Effekte laufen vor denen der App.
    setSubPath: setCurrentSubPath,
    chrome,
    reloadKey,
    refreshChrome,
    navigateTo,
    pushToast,
    copyPrompt,
    geloeschtMitRueckweg,
    startJobsuche,
    executeAction,
    // #979 (G29, Befund 4): der Hilfetext im Schnellzugriff VERWIES auf
    // "Hilfe & Support, Reiter Prompts" — als Satz, ohne Link. Der
    // Oeffner lag als State hier und war von keiner Seite erreichbar.
    openHelp: (tab = "hilfe") => { setHelpTab(tab === "bug" || tab === "feature" ? "melden" : tab); setHelpOpen(true); },
    openCreateProfileModal: () => setCreateProfileOpen(true),
    openProfileOnboarding: reopenProfileOnboarding,
    // G60 (#1087): die Hinweiszone liest das Update von hier.
    updateInfo,
    dismissUpdate: () => setUpdateInfo(null),
    // Auto-Update (#1093)
    autoUpdate,
    refreshAutoUpdate: () => setAutoUpdateNr((n) => n + 1),
    // #1179: „Jetzt prüfen“ auf der Update-Seite fragt auch die allgemeine Prüfung (sofort, nicht erst nach der Pause).
    refreshUpdateInfo: () => setUpdateFrageNr((n) => n + 1),
    autoUpdateAktion,
    updateSchonInstalliert,
    themeMode,
    themeCustom,
    setThemeMode,
    setThemeColor,
    resetThemeMode,
    resetAllTheme,
    defaultPalette: DEFAULT_PALETTE,
    // v1.7.0-beta.57 (#626): Theme-Presets
    themePreset,
    setThemePreset,
    themePresets: THEME_PRESETS,
  };

  // #508: Sidebar-Badges fuer alle Bereiche
  const sidebarBadges = {
    profil: chrome.workspace?.navigation?.profile_badge,
    stellen: chrome.workspace?.navigation?.jobs_badge,
    bewerbungen: chrome.workspace?.navigation?.applications_badge,
    einstellungen: chrome.workspace?.navigation?.settings_badge,
  };
  const sidebarMeta = {
    dashboard: readiness.label || TAB_CONFIG[0].defaultMeta,
  };

  // #508 / beta.30: Sub-Navigation pro aktiver Page in die linke Sidebar
  // verlagern (frueher in der mittleren Sidebar). Page-spezifische
  // Sektionen-Sprungmarken bzw. Filter werden eingerueckt unter dem
  // aktiven Hauptbereich angezeigt.
  // beta.35: Sub-Pfad-Tracking fuer Top-Bar-Breadcrumb (z.B. "/Profil/Skills")
  let sidebarSubNavigation = null;
  if (page === "profil") {
    sidebarSubNavigation = {
      items: [
        { id: "profil-uebersicht", label: "Übersicht" },
        { id: "profil-persoenlich", label: "Persönliche Daten" },
        { id: "profil-erfahrung", label: "Berufserfahrung" },
        { id: "profil-ausbildung", label: "Ausbildung" },
        { id: "profil-skills", label: "Skills" },
        { id: "profil-dokumente", label: "Dokumente" },
      ],
      onSelect: (id) => {
        document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
        // Sub-Pfad fuer Top-Bar-Breadcrumb (id: "profil-skills" -> "Skills")
        const labels = {
          "profil-uebersicht": "Übersicht",
          "profil-persoenlich": "Persönliche Daten",
          "profil-erfahrung": "Berufserfahrung",
          "profil-ausbildung": "Ausbildung",
          "profil-skills": "Skills",
          "profil-dokumente": "Dokumente",
        };
        setCurrentSubPath(labels[id] || "");
      },
    };
  } else if (page === "suche") {
    const labels = {
      "suche-begriffe": "Suchbegriffe",
      "suche-gehalt": "Gehalt und Stellenart",
      "suche-schwellen": "Schwellen",
      "suche-feinabstimmung": "Feinabstimmung",
      "suche-blacklist": "Blacklist",
    };
    sidebarSubNavigation = {
      items: Object.entries(labels).map(([id, label]) => ({ id, label })),
      onSelect: (id) => {
        const ziel = document.getElementById(id);
        if (ziel?.tagName === "DETAILS") ziel.open = true;
        ziel?.scrollIntoView({ behavior: "smooth", block: "start" });
        setCurrentSubPath(labels[id] || "");
      },
    };
  } else if (page === "einstellungen") {
    // #1170 U17: EINE Navigation. Die Reiter der Seite fuehren (Grundlagen vorn, Erweitert dahinter, der gewaehlte ist
    // markiert). Dieselben 16 Namen noch einmal hier schoben den Elwosa-Chat aus dem Bild, schnitten am unteren Rand ab
    // und zeigten nicht, wo man ist. Der Pfad oben nennt den Reiter (die Seite meldet ihn ueber `setSubPath`).
    sidebarSubNavigation = null;
  } else if (page === "kontakte") {
    // v1.7.88 (#884): Untermenue "Referenzen" unter Kontakte
    sidebarSubNavigation = {
      items: [
        { id: "contacts-view-kontakte", label: "Kontakte" },
        { id: "contacts-view-firmen", label: "Firmen" },
        { id: "contacts-view-referenzen", label: "Referenzen" },
      ],
      onSelect: (id) => document.dispatchEvent(new CustomEvent("contacts-nav", {
        detail: { ansicht: id.replace("contacts-view-", "") },
      })),
    };
  } else if (page === "kalender") {
    // Kalender nutzt einen Custom-Event statt Anchor-Sprungmarken
    sidebarSubNavigation = {
      items: [
        { id: "cal-view-kalender", label: "Kalender" },
        { id: "cal-view-log", label: "Aktivitätslog" },
        { id: "cal-period-woche", label: "  Woche" },
        { id: "cal-period-monat", label: "  Monat" },
        { id: "cal-period-quartal", label: "  Quartal" },
        { id: "cal-period-halbjahr", label: "  Halbjahr" },
        { id: "cal-filter-all", label: "Alle Termine" },
        { id: "cal-filter-upcoming", label: "Kommende" },
        { id: "cal-filter-past", label: "Vergangene" },
      ],
      onSelect: (id) => document.dispatchEvent(new CustomEvent("cal-nav", { detail: { action: id } })),
    };
  }

  return (
    <AppContext.Provider value={appContext}>
      <div className="app-shell flex min-h-screen">
        <ToastViewport toasts={toasts} onDismiss={dismissToast} />

        {/* Linke Sidebar — Hauptnavigation (#508) */}
        <Sidebar
          tabs={TAB_CONFIG}
          activePage={page}
          onSelectPage={navigateTo}
          subNavigation={sidebarSubNavigation}
          badges={sidebarBadges}
          badgeWords={chrome.workspace?.navigation?.kurz || {}}
          badgeTitles={chrome.workspace?.navigation?.titel || {}}
          meta={sidebarMeta}
          brand={{
            // Echte Server-Version (beta.24 / User-Feedback): vorher hardcoded
            version: chrome.status?.version || null,
            // 3-stufige MCP-Connection-Logik wie das alte rechte Sidebar-Badge
            // #1144: antwortet PBP nicht mehr, steht dort nicht der zuletzt
            // gemeldete Stand ("verbunden"), sondern "server_weg".
            connectionStatus: anzeigeStand(serverErreichbar, chrome.status?.mcp_connection?.status),
            onConnectionClick: () => {
              const st = anzeigeStand(serverErreichbar, chrome.status?.mcp_connection?.status);
              if (st === "connected") {
                window.open("claude://", "_self");
              } else {
                setMcpHelpOpen(true);
              }
            },
            // v1.7.0 (#583): Lokale-AI-Status-Indicator (unter MCP)
            llmState: kiAnzeige(serverErreichbar, llmStatus?.ui_state),
            hasProfile: Boolean(chrome.status?.has_profile),
            updateStand: seitenleisteUpdate.stand,
            updateVersion: seitenleisteUpdate.version,
            updateUrl: seitenleisteUpdate.url,
            neueLinie: neueLinieHinweis(updateInfo),
            updateGrund: updateInfo?.stand === "unbekannt" ? unbekanntTitel(updateInfo) : "",
            updatePruefung,
            onUpdatePruefen: () => {
              setUpdateFrageNr((n) => n + 1);
              if (autoUpdate?.verfuegbar) {
                postJson("/api/auto-update/pruefen", {}).then(() => setAutoUpdateNr((n) => n + 1)).catch(() => {});
              }
            },
            // Auto-Update (#1093): laeuft und installiert fallen nach einem Update bis zum Neustart auseinander.
            autoUpdateText: seitenleisteText(autoUpdate),
            updateZuEinstellungen: seitenleisteFuehrtZuEinstellungen(autoUpdate),
            onUpdateOptionen: () => navigateTo("einstellungen", { tab: "updates" }),
            onLlmClick: () => setLlmHelpOpen(true),
          }}
          collapsed={sidebarCollapsed}
          onToggle={toggleSidebar}
          footerSlot={
            /* v1.7.17 (#907): Badge fix (shrink-0), Elwosa flexibel —
               nur die Nachrichtenliste im Chat scrollt. */
            <div className="flex h-full min-h-0 flex-col">
              <div className="shrink-0 px-3 pt-2">
                <JobsucheStatusBadge
                  onNavigateToJobs={() => navigateTo("stellen")}
                  onNeuSuchen={() => { startJobsuche().catch(() => {}); }}
                  collapsed={sidebarCollapsed}
                />
              </div>
              {/* v1.7.0-beta.37 (#599): Elwosa-Live-Statusanzeige.
                  #1256: die Kennungen der Nachrichten laufen ueber alle Profile, die Liste zeigt nur die des aktiven: nach einem Profilwechsel beginnt
                  die Seitenleiste neu (sonst gilt die Liste des anderen Profils als "neu", und die alte stuende bis zum naechsten Takt noch da). */}
              <ElwosaSidebarChat
                key={`elwosa-${chatStandRef.current.nr}`}
                className="flex-1 min-h-0"
                collapsed={sidebarCollapsed}
                onToast={pushToast}
                onCopyPrompt={copyPrompt}
                onOeffnen={(seite, absicht) => navigateTo(seite, absicht)}
                onNavigateToSettings={(tab) => {
                  navigateTo("einstellungen");
                  // beta.38 (#601): direkt zum Lokale-KI-Tab springen
                  setTimeout(() => {
                    document.dispatchEvent(
                      new CustomEvent("settings-nav", { detail: { tab: tab || "ai" } })
                    );
                  }, 50);
                }}
                onNavigate={(linkType, linkId) => {
                  // v1.7.0-beta.48 (#611): Action-Link-Routing aus
                  // Elwosa-Linien. Markup [link:type:id|label] feuert
                  // diesen Handler.
                  if (linkType === "application") {
                    navigateTo("bewerbungen", { applicationId: linkId, focus: "timeline" });
                  } else if (linkType === "job") {
                    navigateTo("stellen", { focus: "job", jobHash: linkId });
                  } else if (linkType === "job_filter") {
                    if (linkId === "missing_desc") {
                      navigateTo("stellen", { missingDescriptionOnly: true });
                    } else if (linkId === "dismissed") {
                      // #1443: Aussortierte Stellen (Ergebnis der Auto-Aussortierung)
                      navigateTo("stellen", { view: "dismissed" });
                    } else {
                      navigateTo("stellen");
                    }
                  } else if (linkType === "einstellungen") {
                    // #1443: z. B. der Lernstand der lokalen KI (Reiter "ai")
                    navigateTo("einstellungen", linkId ? { tab: linkId } : null);
                  } else if (linkType === "page") {
                    navigateTo(linkId);
                  }
                }}
              />
            </div>
          }
        />

        {/* Hauptbereich (rechts neben Sidebar) */}
        <div className="flex-1 min-w-0 flex flex-col">
        <header className="app-topbar glass-topbar sticky top-0 z-50">
          {/* #1441: bei schmaler Breite (390 px) enger - Abstaende kleiner, das Profil nur als Kuerzel. */}
          <div className="flex w-full items-center gap-x-1.5 gap-y-2 px-3 py-2.5 sm:gap-x-3 sm:px-8">
            {/* #508: Hamburger zum Sidebar-Toggle */}
            <button aria-label={sidebarCollapsed ? "Sidebar ausklappen" : "Sidebar einklappen"}
              type="button"
              onClick={toggleSidebar}
              className="shrink-0 rounded-lg p-2 text-muted hover:text-ink hover:bg-white/[0.04] transition-colors"
              title={sidebarCollapsed ? "Sidebar ausklappen" : "Sidebar einklappen"}
            >
              <Menu size={20} />
            </button>

            {/* beta.35 / User-Wunsch: Brand + Logo + Pfad in der Top-Bar.
                Logo links, dann "Persoenliches Bewerbungs-Portal" (PBP),
                dann der aktuelle Pfad als Breadcrumb. Status-Indikatoren
                wandern in die Sidebar. */}
            <div className="flex items-center gap-2.5 min-w-0 flex-1">
              <img
                src="/static/dashboard/pbp.png"
                alt="PBP"
                className="h-7 w-7 shrink-0 rounded-md"
                onError={(e) => { e.currentTarget.style.display = 'none'; }}
              />
              <div className="flex items-baseline gap-2 min-w-0 truncate">
                <span className="font-display text-[15px] font-semibold text-ink whitespace-nowrap">
                  PBP
                </span>
                <span className="text-[12px] text-muted whitespace-nowrap hidden md:inline">
                  Persönliches Bewerbungs-Portal
                </span>
                <span className="text-muted select-none">·</span>
                <span className="text-[14px] font-medium text-ink/80 whitespace-nowrap truncate">
                  /{currentPageTitle}{currentSubPath ? `/${currentSubPath}` : ""}
                </span>
              </div>
            </div>

            {/* v1.7.0 (#571): Globale Suche */}
            <GlobalSearch navigateTo={navigateTo} pushToast={pushToast} />

            {/* #630 (Stufe 1): Aktualisieren-Button + letzter Sync. Aenderungen
                via Claude erscheinen nach dem Neuladen. */}
            <span className="hidden lg:inline text-xs text-muted whitespace-nowrap" title="Änderungen via Claude erscheinen nach dem Aktualisieren">
              Letzter Sync: {lastSync}
            </span>
            <button
              type="button"
              onClick={doRefresh}
              className="shrink-0 rounded-lg p-1.5 text-muted hover:text-ink hover:bg-white/[0.04] transition-colors"
              title="Aktualisieren — lädt Änderungen, die Claude im Hintergrund gemacht hat"
              aria-label="Aktualisieren"
            >
              <RefreshCw size={18} />
            </button>

            {/* Theme Toggle (#475) — System -> Light -> Dark cycle */}
            {(() => {
              const nextMode = themeMode === "system" ? "light" : themeMode === "light" ? "dark" : "system";
              const Icon = themeMode === "system" ? Monitor : themeMode === "light" ? Sun : Moon;
              const label = themeMode === "system" ? "System" : themeMode === "light" ? "Hell" : "Dunkel";
              return (
                <button aria-label={`Theme: ${label} — klicken für ${nextMode === "system" ? "System" : nextMode === "light" ? "Hell" : "Dunkel"}`}
                  type="button"
                  onClick={() => setThemeMode(nextMode)}
                  className="shrink-0 rounded-lg p-1.5 text-muted hover:text-ink hover:bg-white/[0.04] transition-colors"
                  title={`Theme: ${label} — klicken für ${nextMode === "system" ? "System" : nextMode === "light" ? "Hell" : "Dunkel"}`}
                >
                  <Icon size={18} />
                </button>
              );
            })()}

            {/* Help Button (#75) */}
            <button
              type="button"
              onClick={() => { setWizardOpen(false); setHelpTab("hilfe"); setHelpOpen(true); }}
              className="shrink-0 rounded-lg p-1.5 text-muted hover:text-ink hover:bg-white/[0.04] transition-colors"
              title="Hilfe & Support"
              aria-label="Hilfe & Support"
            >
              <HelpCircle size={18} />
            </button>

            <div
              id="profile-switcher"
              ref={profileMenuRef}
              className="relative flex shrink-0 items-center"
            >
              <button
                type="button"
                className="flex items-center gap-2.5 rounded-xl border border-white/8 bg-white/[0.04] px-1.5 py-1.5 text-[13px] font-medium text-ink transition-all duration-200 hover:border-white/12 hover:bg-white/[0.07] sm:px-3"
                onClick={() => setProfileMenuOpen((prev) => !prev)}
                title={`Profil: ${currentProfileName}`}
                aria-label={`Profil: ${currentProfileName}`}
              >
                <span className="flex h-6 w-6 items-center justify-center rounded-full bg-teal/15 text-xs font-bold uppercase text-teal">
                  {currentProfileName[0] || "?"}
                </span>
                <span className="hidden max-w-[10rem] truncate sm:inline">{currentProfileName}</span>
                <ChevronDown
                  size={14}
                  className={cn(
                    "hidden text-muted transition-transform duration-200 sm:block",
                    profileMenuOpen && "rotate-180"
                  )}
                />
              </button>

              {profileMenuOpen && (
                <div className="absolute right-0 top-full z-50 mt-2 min-w-[13rem] overflow-hidden rounded-xl border border-white/10 bg-panel/95 shadow-2xl backdrop-blur-2xl animate-rise">
                  <div className="p-1">
                    {profileOptions.length === 0 && (
                      <p className="px-3 py-2 text-[12px] text-muted">Kein Profil vorhanden</p>
                    )}
                    {profileOptions.map((profile) => (
                      <button
                        key={profile.id}
                        type="button"
                        className={cn(
                          "flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-[13px] transition-colors duration-150",
                          profile.id === selectedProfileId
                            ? "bg-teal/10 font-medium text-teal"
                            : "text-muted hover:bg-white/[0.06] hover:text-ink"
                        )}
                        onClick={() => {
                          handleProfileSwitch(profile.id);
                          setProfileMenuOpen(false);
                        }}
                      >
                        <span
                          className={cn(
                            "flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-xs font-bold uppercase",
                            profile.id === selectedProfileId
                              ? "bg-teal/20 text-teal"
                              : "bg-white/[0.06] text-muted"
                          )}
                        >
                          {profile.display_name?.[0] || "?"}
                        </span>
                        <span className="truncate">{profile.display_name}</span>
                      </button>
                    ))}
                  </div>
                  <div className="border-t border-white/6 p-1">
                    <button
                      type="button"
                      className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-[13px] text-muted transition-colors duration-150 hover:bg-white/[0.06] hover:text-ink"
                      onClick={() => {
                        setCreateProfileOpen(true);
                        setProfileMenuOpen(false);
                      }}
                    >
                      <Plus size={14} />
                      <span>Neues Profil</span>
                    </button>
                    <button
                      type="button"
                      className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-[13px] text-coral transition-colors duration-150 hover:bg-coral/5 hover:text-coral disabled:cursor-not-allowed disabled:opacity-40"
                      disabled={!chrome.profile}
                      onClick={() => {
                        setDeleteState({ open: true, profile: chrome.profile, confirm: "" });
                        setProfileMenuOpen(false);
                      }}
                    >
                      <Trash2 size={14} />
                      <span>Profil löschen</span>
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>
          {/* #1171 Baustein 3: Seitenansichten mit eigener Weg-Leiste (Firma) legen sie hierher. Der Kopf ist fest; im Inhalt
              haette `sticky` nie gegriffen, weil der Inhalt waagerecht scrollt (overflow-x-auto) und damit der naechste
              scrollende Vorfahr ist. Leer nimmt der Platz nichts weg. */}
          <div id="weg-leiste-slot" className="px-5 empty:hidden sm:px-8" />
        </header>

        {/* G60 (#1087 B1): Update-Hinweise stehen in der Hinweiszone des
            Dashboards — und nur, wenn ein Update BEKANNT ist. "Stand
            unbekannt" war das erste Bild nach der Installation und steht
            jetzt in den Einstellungen (Erweiterungen/System). */}
        {showWorkspaceStrip ? (
          <div
          id="workspace-strip"
          className={cn(
            "workspace-strip mx-auto w-full max-w-[92rem] px-5 pb-2 pt-4 sm:px-8",
            !chrome.loading && "active"
          )}
        >
          <Card className="workspace-grid flex flex-wrap items-center gap-x-6 gap-y-3 rounded-xl px-5 py-3">
            <div className="min-w-0 flex-1" data-workspace-name>
              {/* #1266 B5: Hier stand der Satz zum Stand („Die Jobsuche ist noch nicht startbereit.“) - derselbe, den direkt
                  darunter die Schritt-Leiste (oder der Block „Offen“) mit seinem Knopf sagt. Die Leiste behält die Zahlen. */}
              <p className="truncate text-[13px] font-semibold text-ink">
                {chrome.workspace?.profile_name || "Kein Profil"}
              </p>
            </div>

            <div className="flex items-center gap-5 text-center">
              <div className="workspace-card">
                <p className="text-xs font-semibold uppercase tracking-[0.12em] text-muted">Profil</p>
                <p className="workspace-value text-base font-semibold text-ink">{chrome.workspace?.profile?.completeness || 0}%</p>
              </div>
              <div className="h-6 w-px bg-white/[0.06]" />
              <div className="workspace-card">
                <p className="text-xs font-semibold uppercase tracking-[0.12em] text-muted">Quellen</p>
                <p className="workspace-value text-base font-semibold text-ink">{chrome.workspace?.sources?.active || 0}/{chrome.workspace?.sources?.total || 0}</p>
              </div>
              <div className="h-6 w-px bg-white/[0.06]" />
              <div className="workspace-card">
                <p className="text-xs font-semibold uppercase tracking-[0.12em] text-muted">Stellen</p>
                <p className="workspace-value text-base font-semibold text-ink">{chrome.workspace?.jobs?.active || 0}</p>
              </div>
              <div className="h-6 w-px bg-white/[0.06]" />
              <div className="workspace-card">
                <p className="text-xs font-semibold uppercase tracking-[0.12em] text-muted">Bewerbungen aktiv</p>
                <p className="workspace-value text-base font-semibold text-ink">{chrome.workspace?.applications?.active ?? chrome.workspace?.applications?.total ?? 0}</p>
              </div>
            </div>

            {/* #1365: "Setup fortsetzen" ist in der Schritt-Leiste aufgegangen (Punkt "Einrichten"). */}
          </Card>
          </div>
        ) : null}

        {/* G60 (#1087 B1): der Quellen-Kasten stand auf JEDEM Tab und
            sagte dasselbe wie die Kopfleiste. Er ist jetzt Stufe 3 der
            Hinweiszone auf dem Dashboard. */}


        {/* beta.26 / User-Feedback: Statt die rechte Sidebar bei < lg
            auszublenden, lassen wir den Inhalt horizontal scrollen, wenn
            das Fenster zu schmal wird. Nichts darf verschwinden — der User
            will lieber scrollen als verlieren. */}
        <div className="flex w-full px-5 pt-4 sm:px-8 overflow-x-auto">
          {/* beta.30: alte mittlere Sidebar entfernt (Variante A aus #508).
              Inhalte sind jetzt in der linken Sidebar (Sub-Nav, Footer-Slot
              fuer JobsucheStatusBadge). Layout schlanker. */}
          <main className="min-w-0 flex-1 pb-12">
            {/* v1.7.0-beta.93: key={page} -> Boundary resettet beim Tab-Wechsel,
                ein Crash in einem Tab blankt nie die ganze App (Sidebar bleibt).
                #630: refreshNonce im key -> Aktualisieren remountet die Page und
                laedt ihre Daten neu (zeigt Claude-Hintergrund-Aenderungen). */}
            <ErrorBoundary key={`${page}-${refreshNonce}`}>
              {page === "dashboard" ? <DashboardPage /> : null}
              {page === "profil" ? <ProfilePage /> : null}
              {page === "suche" ? <ProfilePage bereich="suche" /> : null}
              {page === "stellen" ? <JobsPage /> : null}
              {page === "bewerbungen" ? <ApplicationsPage /> : null}
              {page === "kontakte" ? <ContactsPage /> : null}
              {page === "dokumente" ? <DocumentsPage /> : null}
              {page === "aufgaben" ? <TasksPage /> : null}
              {page === "kalender" ? <CalendarPage /> : null}
              {page === "statistiken" ? <StatsPage /> : null}
              {page === "einstellungen" ? <SettingsPage /> : null}
            </ErrorBoundary>
          </main>
        </div>

        <footer className="mt-auto border-t border-white/5 px-6 py-3 text-xs text-muted">
          <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-center gap-x-4 gap-y-1 text-center">
            <span>PBP v{chrome.status?.version || "?"}</span>
            <span aria-hidden="true" className="text-muted">·</span>
            {chrome.status?.server_time && (
              <>
                <span title={`Zeitzone: ${chrome.status?.timezone || "Europe/Berlin"}`}>
                  Serverzeit: {chrome.status.server_time} ({chrome.status?.timezone || "Europe/Berlin"})
                </span>
                <span aria-hidden="true" className="text-muted">·</span>
              </>
            )}
            <a
              href="https://github.com/MadGapun/PBP"
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 hover:text-ink"
            >
              Open Source auf GitHub
              <ExternalLink size={10} aria-hidden="true" />
            </a>
            <span aria-hidden="true" className="text-muted">·</span>
            <a
              href="https://paypal.me/birzite"
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 hover:text-ink"
              aria-label="Kaffee spendieren via PayPal"
            >
              <Coffee size={12} aria-hidden="true" />
              Gefällt dir PBP? Spendier mir einen Kaffee
            </a>
          </div>
        </footer>

        {/* U7 (#1170): der erste Dialog hieß „Neues Profil anlegen — Lege ein weiteres Profil … an“ und fragte nach einem
            „Profilname (z. B. IT Consulting)“. Wer noch keins hat, legt sein ERSTES an und gibt seinen Namen ein. */}
        <Modal
          open={createProfileOpen}
          title={chrome.status?.has_profile ? "Neues Profil anlegen" : "Dein Profil anlegen"}
          description={chrome.status?.has_profile
            ? "Lege ein weiteres Profil für einen anderen Karrierepfad oder Zielmarkt an."
            : "Trag deinen Namen ein. Im nächsten Schritt lädst du deinen Lebenslauf hoch — daraus entsteht dein Profil."}
          onClose={() => setCreateProfileOpen(false)}
          footer={
            <div className="flex justify-end gap-3">
              <Button variant="ghost" onClick={() => setCreateProfileOpen(false)}>
                Abbrechen
              </Button>
              <Button type="submit" form="create-profile-form">
                {chrome.status?.has_profile ? "Profil anlegen" : "Weiter zum Lebenslauf"}
              </Button>
            </div>
          }
        >
          <form id="create-profile-form" className="grid gap-4" onSubmit={handleCreateProfile}>
            <Field label={chrome.status?.has_profile ? "Profilname" : "Dein Name"}>
              <TextInput
                autoFocus
                value={createProfileForm.name}
                onChange={(event) =>
                  setCreateProfileForm((current) => ({ ...current, name: event.target.value }))
                }
                placeholder={chrome.status?.has_profile ? "z. B. IT Consulting" : "Vor- und Nachname"}
                required
              />
            </Field>
            <Field label="E-Mail">
              <TextInput
                type="email"
                value={createProfileForm.email}
                onChange={(event) =>
                  setCreateProfileForm((current) => ({ ...current, email: event.target.value }))
                }
                placeholder="optional"
              />
            </Field>
          </form>
        </Modal>

        <Modal
          open={deleteState.open}
          title="Profil unwiderruflich löschen"
          description="Tippe den Profilnamen exakt ein, damit das Profil inklusive Daten gelöscht werden kann."
          onClose={() => setDeleteState({ open: false, profile: null, confirm: "" })}
          footer={
            <div className="flex justify-end gap-3">
              <Button
                variant="ghost"
                onClick={() => setDeleteState({ open: false, profile: null, confirm: "" })}
              >
                Abbrechen
              </Button>
              <Button
                variant="danger"
                disabled={deleteState.confirm !== deleteState.profile?.name}
                onClick={handleDeleteProfile}
              >
                Endgültig löschen
              </Button>
            </div>
          }
        >
          <div className="grid gap-4">
            <Card className="glass-banner glass-banner-danger rounded-[24px] shadow-none">
              <p className="text-sm text-ink">
                Betroffen sind alle Positionen, Skills, Ausbildungsdaten, Dokumente, Jobs und
                Bewerbungen des Profils <strong>{deleteState.profile?.name}</strong> (ID{" "}
                {deleteState.profile?.id}).
              </p>
            </Card>
            <Field label="Profilname bestätigen">
              <TextInput
                value={deleteState.confirm}
                onChange={(event) =>
                  setDeleteState((current) => ({ ...current, confirm: event.target.value }))
                }
                placeholder={deleteState.profile?.name || ""}
              />
            </Field>
          </div>
        </Modal>

        <Modal
          open={Boolean(bestaetigung)}
          title={bestaetigung?.titel || ""}
          size="md"
          schutz={false}
          onClose={() => bestaetigungBeenden(false)}
          footer={
            <div className="flex justify-end gap-2" data-bestaetigung>
              <Button variant="secondary" onClick={() => bestaetigungBeenden(false)}>{bestaetigung?.nein}</Button>
              <Button variant={bestaetigung?.gefahr ? "danger" : "primary"} onClick={() => bestaetigungBeenden(true)}>
                {bestaetigung?.ja}
              </Button>
            </div>
          }
        >
          <p className="whitespace-pre-line text-sm text-ink">{bestaetigung?.text}</p>
        </Modal>

        <Modal
          open={Boolean(manuellKopieren)}
          title="Text für Claude"
          description="Kopieren hat nicht geklappt. Markiere den Text unten und kopiere ihn mit Strg+C (Cmd+C auf dem Mac), dann in Claude Desktop einfügen."
          onClose={() => setManuellKopieren("")}
          footer={
            <div className="flex justify-end">
              <Button variant="secondary" onClick={() => setManuellKopieren("")}>Schließen</Button>
            </div>
          }
        >
          <textarea
            data-manuell-kopieren
            readOnly
            value={manuellKopieren}
            onFocus={(event) => event.target.select()}
            className="glass-input min-h-[180px] w-full rounded-xl p-3 font-mono text-[13px] text-ink"
          />
        </Modal>

        {/* G59 (#1087 A1): hier lag ein Overlay "Willkommen beim
            Bewerbungs-Assistenten — Kennlerngespraech starten" UEBER der
            Willkommenskarte, die "Lebenslauf hochladen" empfahl. Zwei
            Einstiege mit zwei Empfehlungen. Der eine Einstieg ist jetzt die
            Karte auf dem Dashboard (Lebenslauf zuerst, dann Gespraech fuer
            die Luecken); sie kopiert den Startsatz ueber `copyPrompt`. */}
        <ProfileOnboarding
          open={showProfileOnboarding}
          profile={chrome.profile}
          workspace={chrome.workspace}
          onDismiss={dismissProfileOnboarding}
          onComplete={completeProfileOnboarding}
        />

        {/* Help Modal (#75) */}
        {helpOpen && (
          // #1247: der Dialog hat kein Formular (die Frage und der Filter der Prompts werden nirgends gespeichert); mit dem Schutz
          // fragte das Schliessen nach einer getippten Frage "Deine Eingaben sind noch nicht gespeichert".
          <Modal open={helpOpen} title="Hilfe & Support" onClose={() => setHelpOpen(false)} schutz={false}>
            <div className="flex gap-1 mb-4 border-b border-white/8 pb-2 overflow-x-auto">
              {[
                { id: "hilfe", label: "Hilfe" },
                { id: "fragen", label: "Frag mich" },
                { id: "prompts", label: "Prompts" },
                { id: "faq", label: "FAQ" },
                { id: "troubleshooting", label: "Probleme" },
                { id: "melden", label: "Melden" },
                { id: "credits", label: "Credits" },
              ].map((t) => (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => setHelpTab(t.id)}
                  className={`px-3 py-1.5 rounded-lg text-sm transition-colors ${
                    helpTab === t.id
                      ? "bg-sky/15 text-sky font-medium"
                      : "text-muted hover:text-ink hover:bg-white/[0.04]"
                  }`}
                >
                  {t.label}
                </button>
              ))}
              {/* #1418 Stufe 2: die Videos mit einem Klick - ein gewöhnlicher Link auf das eine Ziel (lib/videos.js),
                  der im Browser öffnet; PBP lädt nichts nach. */}
              <a
                href={VIDEOS_ZIEL}
                target="_blank"
                rel="noopener noreferrer"
                data-hilfe-videos
                title={VIDEOS_HINWEIS}
                className="inline-flex shrink-0 items-center gap-1 px-3 py-1.5 rounded-lg text-sm text-muted transition-colors hover:text-ink hover:bg-white/[0.04]"
              >
                {VIDEOS_TITEL}
                <ExternalLink size={12} aria-hidden="true" />
              </a>
            </div>

            {helpTab === "hilfe" && (
              <HilfeTab
                page={page}
                pageTitel={currentPageTitle}
                copyPrompt={copyPrompt}
                onEinrichtung={
                  chrome.status?.has_profile
                    ? () => {
                        setHelpOpen(false);
                        reopenProfileOnboarding();
                      }
                    : undefined
                }
              />
            )}

            {helpTab === "fragen" && (
              <HilfeFrage
                copyPrompt={copyPrompt}
                onToast={pushToast}
                onOeffnen={(seite, absicht) => { setHelpOpen(false); navigateTo(seite, absicht); }}
              />
            )}

            {helpTab === "prompts" && (
              <PromptsTab pushToast={pushToast} copyPrompt={copyPrompt} />
            )}

            {helpTab === "faq" && <FragenTab />}

            {helpTab === "troubleshooting" && <ProblemeTab />}

            {helpTab === "melden" && <MeldenTab copyPrompt={copyPrompt} />}

            {helpTab === "credits" && (
              <div className="space-y-3 text-sm">
                <div className="glass-card p-3">
                  <h3 className="font-medium text-ink mb-2">PBP — Persönliches Bewerbungs-Portal</h3>
                  <p className="text-muted">Version: v{chrome.status?.version || "0.32.5"}</p>
                  <p className="text-muted">Lizenz: MIT</p>
                </div>
                <div className="glass-card p-3">
                  <h3 className="font-medium text-ink mb-2">Team</h3>
                  <p className="text-muted">Markus (MadGapun) — Konzept, Backend, Projektleitung</p>
                  <p className="text-muted">Toms (Koala280) — React-Frontend</p>
                  <p className="text-muted">Claude — KI-Assistent & Co-Developer</p>
                  <p className="text-muted">Codex (TANTE) — Frontend-Recovery & Co-Developer</p>
                </div>
                <div className="glass-card p-3 border border-sky/15">
                  <div className="flex items-center gap-2 mb-2">
                    <Coffee size={16} className="text-amber" />
                    <h3 className="font-medium text-ink">Kaffee spendieren</h3>
                  </div>
                  <p className="text-muted mb-3">PBP ist kostenlos und bleibt es. Wenn dir das Tool bei deiner Jobsuche hilft, kannst du mir einen Kaffee spendieren.</p>
                  <a
                    href="https://paypal.me/birzite"
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-2 px-3 py-1.5 rounded-lg bg-sky/10 text-sky hover:bg-sky/20 transition-colors text-sm"
                  >
                    <Heart size={14} />
                    Unterstützen via PayPal
                  </a>
                </div>
                <div className="glass-card p-3 border border-amber/15">
                  <h3 className="font-medium text-ink mb-2">Rechtliche Hinweise</h3>
                  <div className="space-y-1.5 text-muted text-[12px]">
                    <p><strong>Jobsuche / Scraping:</strong> Die Stellensuche greift auf öffentlich zugängliche Daten von Jobportalen zu (z.B. Bundesagentur für Arbeit, LinkedIn, XING, StepStone). Die Nutzung erfolgt auf eigene Verantwortung. Bitte beachte die jeweiligen Nutzungsbedingungen der Plattformen.</p>
                    <p><strong>Datenspeicherung:</strong> Alle Daten werden ausschließlich lokal auf deinem Gerät gespeichert. Es findet keine Übertragung an Dritte statt.</p>
                    <p><strong>Keine Gewähr:</strong> PBP übernimmt keine Gewähr für die Vollständigkeit, Richtigkeit oder Aktualität der gesammelten Stellenangebote.</p>
                    <p><strong>Verantwortung:</strong> Du bist selbst dafür verantwortlich, dass deine Nutzung der Jobsuche-Funktion im Einklang mit den Nutzungsbedingungen der jeweiligen Plattformen steht.</p>
                  </div>
                </div>
                <a
                  href="https://github.com/MadGapun/PBP"
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-2 text-sky hover:underline"
                >
                  <ExternalLink size={14} />
                  github.com/MadGapun/PBP
                </a>
              </div>
            )}
          </Modal>
        )}

        {/* v1.7.0 (#583): Lokale-AI-Erklaerungs-Modal */}
        {llmHelpOpen && (
          <Modal open={llmHelpOpen} title="Lokale KI" onClose={() => setLlmHelpOpen(false)}>
            <div className="space-y-4 text-sm text-muted">
              <div className="glass-card p-3 border-coral/20 border">
                <h3 className="font-medium text-ink mb-1">
                  {llmStatus.ui_state === "active" ? "Lokale KI ist aktiv" :
                   llmStatus.ui_state === "paused" ? "Lokale KI ist pausiert" :
                   llmStatus.ui_state === "no_model" ? "Ollama erkannt — kein Modell" :
                   llmStatus.ui_state === "off" ? "Lokale KI ist deaktiviert" :
                   "Lokale KI ist nicht installiert"}
                </h3>
                <p>
                  {llmStatus.ui_state === "not_installed"
                    ? "Eine lokale KI auf deinem Rechner übernimmt Routine-Aufgaben für PBP — z.B. Dokumente klassifizieren, Skills extrahieren, Stellen vorsortieren."
                    : `Modell: ${llmStatus.selected_model || "noch nicht gewählt"}`}
                </p>
              </div>

              <div className="glass-card p-3">
                <h3 className="font-medium text-ink mb-2">Vorteile</h3>
                <ul className="space-y-1 text-[13px]">
                  <li>✅ Spart Claude-Tokens <strong>UND</strong> ist kostenlos</li>
                  <li>✅ Funktioniert auch ohne Internet</li>
                  <li>✅ Daten verlassen das Gerät nie (Datenschutz)</li>
                  <li>✅ Schneller bei Standard-Aufgaben</li>
                </ul>
              </div>

              <div className="glass-card p-3">
                <h3 className="font-medium text-ink mb-2">Was du wissen solltest</h3>
                <ul className="space-y-1 text-[13px]">
                  <li>⚠️ Einmalig 4–5 GB Modell herunterladen</li>
                  <li>⚠️ Braucht 8–16 GB freien RAM beim Arbeiten</li>
                  <li>⚠️ Kreatives (Anschreiben) bleibt bei Claude</li>
                </ul>
              </div>

              <div className="glass-card p-3 border-sky/20 border">
                <p className="text-[12px]">
                  <strong className="text-sky">Einrichten:</strong> In <em>Einstellungen → Lokale KI</em>
                  findest du den Setup-Wizard mit empfohlenen Modellen (Klein/Mittel/Gross).
                  Modell-Download läuft synchron — kann je nach Größe 1–10 Minuten dauern.
                </p>
              </div>

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setLlmHelpOpen(false)}
                  className="px-3 py-1.5 rounded-lg text-sm text-muted hover:text-ink hover:bg-white/[0.04]"
                >
                  Später
                </button>
                <button
                  type="button"
                  onClick={() => {
                    // v1.7.0-beta.19: navigateTo statt Hash-Link.
                    // Vorher: Hash-Link nach einstellungen mit Tab-Query —
                    // Hash erlaubt kein ?tab=ai, daher landete der User stumm
                    // im Dashboard.
                    setLlmHelpOpen(false);
                    navigateTo("einstellungen", { tab: "ai" });
                  }}
                  className="px-3 py-1.5 rounded-lg text-sm bg-sky/15 text-sky hover:bg-sky/25 inline-flex items-center gap-1.5 cursor-pointer"
                >
                  Mehr erfahren
                </button>
              </div>
            </div>
          </Modal>
        )}

        {/* MCP Verbindungshilfe-Dialog (#309) */}
        {mcpHelpOpen && (
          <Modal open={mcpHelpOpen} title="MCP-Verbindung" onClose={() => setMcpHelpOpen(false)}>
            {(() => {
              const conn = chrome.status?.mcp_connection;
              const st = serverErreichbar ? (conn?.status || "disconnected") : "server_weg";
              return (
                <div className="space-y-4 text-sm" data-mcp-hilfe={st}>
                  {/* #1144: die Seite bekommt keine Antwort mehr von PBP */}
                  {st === "server_weg" && (
                    <>
                      <div className="glass-card p-3 border-coral/20 border">
                        <h3 className="font-medium text-coral mb-1">PBP antwortet nicht</h3>
                        <p className="text-muted">
                          Diese Seite bekommt keine Antwort mehr von PBP. Meist wurde das
                          PBP-Fenster geschlossen, oder der Rechner war im Ruhezustand.
                          Sobald PBP wieder antwortet, merkt die Seite das von selbst.
                        </p>
                      </div>
                      <div className="glass-card p-3">
                        <h3 className="font-medium text-ink mb-2">Was du tun kannst</h3>
                        <ol className="space-y-2 text-muted list-decimal list-inside">
                          <li>
                            <strong className="text-ink">Läuft das PBP-Fenster noch?</strong>
                            <span className="block ml-5 mt-0.5">Wenn nicht, starte PBP neu (Verknüpfung „PBP Bewerbungs-Portal“ auf dem Desktop).</span>
                          </li>
                          <li>
                            <strong className="text-ink">Hilft das nicht: Claude Desktop neu starten</strong>
                            <span className="block ml-5 mt-0.5">Beende Claude Desktop vollständig ({CLAUDE_BEENDEN_WEG}) und starte es neu.</span>
                          </li>
                        </ol>
                      </div>
                    </>
                  )}
                  {st === "unknown" && (
                    <>
                      <div className="glass-card p-3 border-amber/20 border">
                        <h3 className="font-medium text-amber mb-1">Verbindung wird gepr&uuml;ft</h3>
                        <p className="text-muted">
                          Der MCP-Server hat sich k&uuml;rzlich gemeldet, aber die Verbindung ist nicht best&auml;tigt.
                          Das kann passieren wenn Claude Desktop gerade neu gestartet wurde.
                        </p>
                      </div>
                      <div className="glass-card p-3">
                        <h3 className="font-medium text-ink mb-2">Verbindung testen</h3>
                        <p className="text-muted mb-3">
                          &Ouml;ffne Claude Desktop und sende eine kurze Nachricht wie
                          <span className="mx-1 px-1.5 py-0.5 bg-white/[0.06] rounded text-ink font-mono text-xs">Zeige meinen Profil-Status</span>
                          um die Verbindung zu pr&uuml;fen.
                        </p>
                        <button
                          type="button"
                          onClick={() => { window.open("claude://", "_self"); setMcpHelpOpen(false); }}
                          className="w-full py-2 px-4 rounded-lg bg-amber/15 text-amber font-medium hover:bg-amber/25 transition-colors"
                        >
                          Claude Desktop &ouml;ffnen &amp; testen
                        </button>
                      </div>
                    </>
                  )}
                  {st === "disconnected" && (
                    <>
                      <div className="glass-card p-3 border-coral/20 border">
                        <h3 className="font-medium text-coral mb-1">Nicht verbunden</h3>
                        <p className="text-muted">
                          Der MCP-Server antwortet nicht. Das bedeutet, dass Claude Desktop
                          nicht l&auml;uft oder PBP dort nicht eingetragen ist.
                        </p>
                      </div>
                      <div className="glass-card p-3">
                        <h3 className="font-medium text-ink mb-2">Fehlerbehebung</h3>
                        <ol className="space-y-2 text-muted list-decimal list-inside">
                          <li>
                            <strong className="text-ink">Claude Desktop &ouml;ffnen</strong>
                            <span className="block ml-5 mt-0.5">Stelle sicher, dass Claude Desktop l&auml;uft (nicht nur der Browser).</span>
                          </li>
                          <li>
                            <strong className="text-ink">MCP-Server pr&uuml;fen</strong>
                            <span className="block ml-5 mt-0.5">
                              In Claude Desktop: Einstellungen &rarr; Developer &rarr; &bdquo;bewerbungs-assistent&ldquo; sollte als MCP-Server gelistet sein.
                            </span>
                          </li>
                          <li>
                            <strong className="text-ink">Server-Status testen</strong>
                            <span className="block ml-5 mt-0.5">
                              Pr&uuml;fe ob <a href="http://localhost:8200" target="_blank" rel="noreferrer" className="text-sky underline">localhost:8200</a> erreichbar ist.
                            </span>
                          </li>
                          <li>
                            <strong className="text-ink">Claude Desktop neu starten</strong>
                            <span className="block ml-5 mt-0.5">Beende Claude Desktop vollst&auml;ndig und starte es neu.</span>
                          </li>
                        </ol>
                      </div>
                      <button
                        type="button"
                        onClick={() => { window.open("claude://", "_self"); setMcpHelpOpen(false); }}
                        className="w-full py-2 px-4 rounded-lg bg-coral/15 text-coral font-medium hover:bg-coral/25 transition-colors"
                      >
                        Claude Desktop &ouml;ffnen
                      </button>
                    </>
                  )}
                </div>
              );
            })()}
          </Modal>
        )}

        <GlobalDocumentDropZone
          hasActiveProfile={Boolean(activeProfileId)}
          profileName={chrome.profile?.name}
          refreshChrome={refreshChrome}
          pushToast={pushToast}
        />
        </div>
        {/* Ende Hauptbereich-Wrapper (#508) */}
      </div>
    </AppContext.Provider>
  );
}

