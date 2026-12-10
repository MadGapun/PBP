import { bestaetigen } from "@/lib/bestaetigung";
import {
  Ban,
  BriefcaseBusiness,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Copy,
  Download,
  FolderOpen,
  GraduationCap,
  Pencil,
  Plus,
  RefreshCcw,
  Sparkles,
  Trash2,
  Upload,
  Wrench,
} from "lucide-react";
import { startTransition, useEffect, useEffectEvent, useRef, useState } from "react";

import { api, apiUrl, deleteRequest, optionalApi, postJson, putJson } from "@/api";
import { useApp } from "@/app-context";
import OnboardingHintBanner from "@/components/OnboardingHintBanner";
import MitClaude from "@/components/MitClaude";
import StandortKarte from "@/components/StandortKarte";
import FahrstreckeHaken from "@/components/FahrstreckeHaken";
import ZuerstProfil from "@/components/ZuerstProfil";
import VideoVerweis from "@/components/VideoVerweis";
import { OffeneEinschaetzungenHinweis, StufeOffenMarke } from "@/components/SkillEinschaetzung";
import { analyzeUploadedDocuments, createFileSignature, uploadDocumentFile } from "@/document-upload";
import { extractDroppedFiles } from "@/file-drop";
import {
  Badge,
  Button,
  Card,
  CheckboxInput,
  EmptyState,
  Field,
  LoadingPanel,
  MetricCard,
  Modal,
  PageHeader,
  SectionHeading,
  SelectInput,
  TagInput,
  TextArea,
  TextInput,
} from "@/components/ui";
import { cn, docTypeLabel, formatDateTime, normalizeMonthDate } from "@/utils";
import { profilLuecken } from "@/lib/profilLuecken";
import { SCORE_BEDEUTUNG } from "@/lib/score";
import { zahlOderVorgabe } from "@/lib/zahl";
import { zahlDe } from "@/lib/anzeige";
import { ANSTELLUNGSFORM_TEXT } from "@/lib/stellenAngaben";
import SuchbegriffVorschlag from "@/components/SuchbegriffVorschlag";

const EMPTY_PROFILE = {
  name: "",
  email: "",
  phone: "",
  address: "",
  city: "",
  plz: "",
  country: "Deutschland",
  birthday: "",
  nationality: "",
  summary: "",
  informal_notes: "",
  preferences: { stellentyp: "", min_gehalt: "", ziel_gehalt: "", min_tagessatz: "", min_stundensatz: "", max_entfernung_km: "" },
};

const EMPTY_POSITION = {
  id: "",
  company: "",
  title: "",
  location: "",
  start_date: "",
  end_date: "",
  is_current: false,
  employment_type: "festanstellung",
  industry: "",
  description: "",
  tasks: "",
  achievements: "",
  technologies: "",
};

const EMPTY_PROJECT = {
  name: "",
  role: "",
  duration: "",
  start_date: "",
  end_date: "",
  technologies: "",
  description: "",
  situation: "",
  task: "",
  action: "",
  result: "",
};

const EMPTY_EDUCATION = {
  id: "",
  institution: "",
  degree: "",
  field_of_study: "",
  start_date: "",
  end_date: "",
};

const EMPTY_SKILL = {
  id: "",
  name: "",
  category: "fachlich",
  level: 3,                  // = level_peak (hoechstes Niveau)
  years_experience: "",      // computed aus start_year/end_year (read-only)
  since_year: "",            // alias fuer start_year (UI-Label "Von")
  end_year: "",              // #511: leer = laufend
  level_current: "",         // #511: leer = identisch mit peak
};

const SKILL_CATEGORY_LABELS = {
  fachlich: "Fachlich",
  tool: "Tools",
  methodisch: "Methodisch",
  soft_skill: "Soft Skills",
  sprache: "Sprachen",
};

const SKILL_CATEGORY_NORMALIZE = {
  fachlich: "fachlich",
  fachkenntnisse: "fachlich",
  technisch: "fachlich",
  "ki/ml": "fachlich",
  tool: "tool",
  tools: "tool",
  methodisch: "methodisch",
  soft_skill: "soft_skill",
  "soft skills": "soft_skill",
  "soft skill": "soft_skill",
  sprache: "sprache",
  sprachen: "sprache",
};

function normalizeSkillCategory(raw) {
  if (!raw) return "fachlich";
  const key = String(raw).trim().toLowerCase();
  return SKILL_CATEGORY_NORMALIZE[key] || "fachlich";
}

const EMPLOYMENT_TYPE_LABELS = {
  festanstellung: "Festanstellung",
  freelance: "Freelance",
  teilzeit: "Teilzeit",
  vollzeit: "Vollzeit",
  praktikum: "Praktikum",
  werkstudent: "Werkstudent",
  ehrenamt: "Ehrenamt",
  elternzeit: "Elternzeit",
  pflegezeit: "Pflegezeit",
  weiterbildung: "Weiterbildung",
  auszeit: "Auszeit",
};

function formatPositionPeriod(position) {
  const start = position?.start_date || "";
  const end = position?.is_current ? "heute" : position?.end_date || "";
  return [position?.location, start, end].filter(Boolean).join(" - ");
}

function toDraft(profile) {
  return profile
    ? { ...EMPTY_PROFILE, ...profile, preferences: { ...EMPTY_PROFILE.preferences, ...(profile.preferences || {}) } }
    : EMPTY_PROFILE;
}

function normalizeProfile(draft) {
  const preferences = { ...(draft.preferences || {}) };
  ["min_gehalt", "ziel_gehalt", "min_tagessatz", "min_stundensatz", "max_entfernung_km"].forEach((key) => {
    if (preferences[key] === "" || preferences[key] === null || typeof preferences[key] === "undefined") {
      preferences[key] = null;
      return;
    }
    const numeric = Number(preferences[key]);
    preferences[key] = Number.isFinite(numeric) ? numeric : null;
  });
  return { ...draft, preferences };
}

// #1036: dieselben Anstellungsformen wie der Stellenfilter (lib/stellenAngaben.js).
// Teilzeit ist seit #1023 ein Umfang, keine Form; ein altes "teilzeit" bleibt
// in der Auswahl stehen (der Server liest es als Umfang) und wird benannt.
const STELLENTYPEN_OPTIONS = Object.entries(ANSTELLUNGSFORM_TEXT).map(([value, label]) => ({ value, label }));
const FORM_WERTE = new Set(STELLENTYPEN_OPTIONS.map(({ value }) => value));

function criteriaToDraft(criteria, grenzeVorgaben = {}) {
  // Migrate legacy stellentyp (string) to stellentypen (list) (#166)
  let stellentypen = criteria?.stellentypen || [];
  if (!stellentypen.length && criteria?.stellentyp) {
    stellentypen = [criteria.stellentyp];
  }
  if (!stellentypen.length) stellentypen = ["festanstellung"];

  const maxEnt = criteria?.max_entfernung || {};
  // #1036: Vorgaben vom Server (entfernung.VORGABE_GRENZE_KM) — hier stand
  // eine dritte Fassung der Tabelle. Leeres Feld = Vorgabe, 0 bleibt 0.
  const maxEntWerte = Object.fromEntries(
    Object.entries(maxEnt).map(([form, km]) => [form, km ?? ""]),
  );

  return {
    keywords_muss: [...(criteria?.keywords_muss || [])],
    keywords_plus: [...(criteria?.keywords_plus || [])],
    // #667 (B20): Minus-Keywords — weiche Score-Abwertung
    keywords_minus: [...(criteria?.keywords_minus || [])],
    keywords_ausschluss: [...(criteria?.keywords_ausschluss || [])],
    regionen: [...(criteria?.regionen || [])],
    min_gehalt: criteria?.min_gehalt ?? "",
    min_tagessatz: criteria?.min_tagessatz ?? "",
    min_stundensatz: criteria?.min_stundensatz ?? "",
    // #931: der Nennwert fuers Gespraech, direkt unter dem Minimum.
    // Er wirkt NICHT im Scoring — das entscheidet der Server
    // (services/nennwerte.py), hier steht nur das Eingabefeld.
    wunsch_gehalt: criteria?.wunsch_gehalt ?? "",
    wunsch_tagessatz: criteria?.wunsch_tagessatz ?? "",
    wunsch_stundensatz: criteria?.wunsch_stundensatz ?? "",
    max_entfernung_km: criteria?.max_entfernung_km ?? "",
    stellentypen,
    max_entfernung_werte: maxEntWerte,
    grenze_vorgaben: grenzeVorgaben || {},
    gewichtung_muss: criteria?.gewichtung?.muss ?? 2,
    gewichtung_plus: criteria?.gewichtung?.plus ?? 1,
    gewichtung_minus: criteria?.gewichtung?.minus ?? 1,
    gewichtung_remote: criteria?.gewichtung?.remote ?? 2,
    gewichtung_naehe: criteria?.gewichtung?.naehe ?? 2,
    gewichtung_fern_malus: criteria?.gewichtung?.fern_malus ?? 3,
    gewichtung_gehalt: criteria?.gewichtung?.gehalt ?? 1,
    // beta.27 / User-Feedback: Mindest-Score, ab dem eine Stelle ueberhaupt
    // angezeigt wird. Backend hatte das schon (`min_score_schwelle`,
    // Default 1), aber ohne UI. Stellen mit Score 1 sind oft 100km weg
    // und unbrauchbar — User will eine eigene Untergrenze.
    min_score_schwelle: criteria?.min_score_schwelle ?? 1,
  };
}

// #892: der Klartext am Regler. Die ZAHL kommt vom Server
// (`sichtbar_ab`), hier wird sie nur abgelesen und in einen Satz
// gesetzt. Eine eigene Zaehlung im JavaScript waere eine zweite
// Fassung der Regel.
export function scoreEinordnung(verteilung, schwelle) {
  if (!verteilung?.belastbar) return "";
  const wert = Math.round(Number(schwelle) || 0);
  const leiter = verteilung.sichtbar_ab || [];
  const treffer = leiter.find(([s]) => s === wert);
  if (!treffer) return "";
  const [, sichtbar] = treffer;
  const satz = `Bei ${wert} bleiben ${sichtbar} von ${verteilung.anzahl} Stellen sichtbar.`;
  if (wert > verteilung.p90) {
    return `${satz} Das liegt über dem obersten Zehntel — hier fallen systematisch gute Stellen weg.`;
  }
  if (wert > verteilung.median) {
    return `${satz} Einzelne davon lägen nach dem Nachladen der Beschreibung höher.`;
  }
  return satz;
}

function criteriaDraftToPayload(criteriaDraft) {
  return {
    keywords_muss: criteriaDraft.keywords_muss,
    keywords_plus: criteriaDraft.keywords_plus,
    keywords_minus: criteriaDraft.keywords_minus,
    keywords_ausschluss: criteriaDraft.keywords_ausschluss,
    regionen: criteriaDraft.regionen,
    min_gehalt: criteriaDraft.min_gehalt === "" ? null : Number(criteriaDraft.min_gehalt),
    min_tagessatz: criteriaDraft.min_tagessatz === "" ? null : Number(criteriaDraft.min_tagessatz),
    min_stundensatz: criteriaDraft.min_stundensatz === "" ? null : Number(criteriaDraft.min_stundensatz),
    wunsch_gehalt: criteriaDraft.wunsch_gehalt === "" ? null : Number(criteriaDraft.wunsch_gehalt),
    wunsch_tagessatz: criteriaDraft.wunsch_tagessatz === "" ? null : Number(criteriaDraft.wunsch_tagessatz),
    wunsch_stundensatz: criteriaDraft.wunsch_stundensatz === "" ? null : Number(criteriaDraft.wunsch_stundensatz),
    max_entfernung_km: criteriaDraft.max_entfernung_km === "" ? null : Number(criteriaDraft.max_entfernung_km),
    stellentypen: criteriaDraft.stellentypen,
    // #1036: nur eingetragene Werte; ein leeres Feld heisst Vorgabe des
    // Servers, eine 0 bleibt 0 (vorher machte `|| 50` daraus 50 km).
    max_entfernung: Object.fromEntries(
      Object.entries(criteriaDraft.max_entfernung_werte || {})
        .map(([form, km]) => [form, zahlOderVorgabe(km, null)])
        .filter(([, km]) => km !== null && km >= 0),
    ),
    gewichtung: {
      muss: Number(criteriaDraft.gewichtung_muss),
      plus: Number(criteriaDraft.gewichtung_plus),
      minus: Number(criteriaDraft.gewichtung_minus),
      remote: Number(criteriaDraft.gewichtung_remote),
      naehe: Number(criteriaDraft.gewichtung_naehe),
      fern_malus: Number(criteriaDraft.gewichtung_fern_malus),
      gehalt: Number(criteriaDraft.gewichtung_gehalt),
    },
    min_score_schwelle: zahlOderVorgabe(criteriaDraft.min_score_schwelle, 1),
  };
}

function parseOptionalInt(value) {
  if (value === "" || value === null || typeof value === "undefined") return null;
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) return null;
  return Math.trunc(numeric);
}

function buildSkillDraft(skill) {
  const currentYear = new Date().getFullYear();
  const normalized = { ...EMPTY_SKILL, ...(skill || {}) };
  const yearsExperience = parseOptionalInt(normalized.years_experience);
  // start_year aus Backend; fallback: alter since_year-Alias; sonst aus years_experience ableiten
  const startYearRaw = normalized.start_year ?? normalized.since_year;
  const existingSinceYear = parseOptionalInt(startYearRaw);
  const derivedSinceYear =
    yearsExperience === null
      ? ""
      : Math.min(currentYear, Math.max(1900, currentYear - Math.max(0, yearsExperience)));
  const sinceYear = existingSinceYear === null ? derivedSinceYear : existingSinceYear;
  const endYear = parseOptionalInt(normalized.end_year);
  const levelCurrent = parseOptionalInt(normalized.level_current);
  return {
    ...normalized,
    category: normalizeSkillCategory(normalized.category),
    years_experience: yearsExperience === null ? "" : yearsExperience,
    since_year: sinceYear,
    end_year: endYear === null ? "" : endYear,
    level_current: levelCurrent === null ? "" : levelCurrent,
  };
}

function buildSkillPayload(skillDraft) {
  const currentYear = new Date().getFullYear();
  const level = parseOptionalInt(skillDraft.level);
  const manualYears = parseOptionalInt(skillDraft.years_experience);
  const sinceYear = parseOptionalInt(skillDraft.since_year);
  const boundedSinceYear =
    sinceYear === null ? null : Math.min(currentYear, Math.max(1900, sinceYear));
  // #511: end_year + level_current
  const endYear = parseOptionalInt(skillDraft.end_year);
  const boundedEndYear =
    endYear === null ? null : Math.min(currentYear, Math.max(1900, endYear));
  const levelCurrent = parseOptionalInt(skillDraft.level_current);
  // Jahre Erfahrung neu: end_year - start_year (oder bis heute, wenn end_year leer)
  const referenceYear = boundedEndYear ?? currentYear;
  const yearsExperience =
    boundedSinceYear === null ? manualYears : Math.max(0, referenceYear - boundedSinceYear);
  return {
    name: (skillDraft.name || "").trim(),
    category: skillDraft.category || "fachlich",
    level: Math.min(5, Math.max(1, level ?? 3)),
    years_experience: yearsExperience,
    start_year: boundedSinceYear,
    end_year: boundedEndYear,
    level_current: levelCurrent === null ? null : Math.min(5, Math.max(1, levelCurrent)),
  };
}

const EXTRACTION_STATUS_META = {
  ausstehend: { label: "Ausstehend", tone: "amber" },
  angewendet: { label: "Angewendet", tone: "success" },
  teilweise: { label: "Teilweise", tone: "sky" },
  verworfen: { label: "Verworfen", tone: "danger" },
  manuell_korrigiert: { label: "Manuell korrigiert", tone: "sky" },
};

const DOCUMENT_STATUS_META = {
  nicht_extrahiert: {
    label: "Nicht analysiert",
    tone: "amber",
    help: "Dokument wurde hochgeladen, aber noch nicht analysiert.",
  },
  basis_analysiert: {
    label: "Basis analysiert",
    tone: "sky",
    help: "Basisanalyse ist abgeschlossen. Eine erneute Analyse kann zusätzliche Profildaten übernehmen.",
  },
  analysiert: {
    label: "Analysiert",
    tone: "sky",
    help: "KI-Analyse abgeschlossen. Ergebnisse können ins Profil übernommen werden.",
  },
  angewendet: {
    label: "Angewendet",
    tone: "success",
    help: "Erkannte Inhalte wurden bereits in das Profil übernommen.",
  },
  teilweise: {
    label: "Teilweise",
    tone: "sky",
    help: "Nur ein Teil der extrahierten Inhalte wurde übernommen.",
  },
  verworfen: {
    label: "Verworfen",
    tone: "danger",
    help: "Das Analyseergebnis wurde verworfen und nicht übernommen.",
  },
  manuell_korrigiert: {
    label: "Manuell korrigiert",
    tone: "sky",
    help: "Analysewerte wurden manuell geprüft und korrigiert.",
  },
  analysiert_leer: {
    label: "Ohne Inhalt",
    tone: "neutral",
    help: "Kein verwertbarer Text erkannt (z. B. Bildscan ohne OCR-Text).",
  },
};

function getDocumentStatusMeta(status) {
  const normalized = String(status || "").trim().toLowerCase();
  if (!normalized) {
    return {
      label: "Ohne Status",
      tone: "neutral",
      help: "Für dieses Dokument liegt noch kein Analyse-Status vor.",
    };
  }
  const known = DOCUMENT_STATUS_META[normalized];
  if (known) return known;
  return {
    label: normalized.replaceAll("_", " "),
    tone: "neutral",
    help: "Status vom Backend geliefert. Details sind im Extraktions-Verlauf sichtbar.",
  };
}

function countExtractedFields(extractedFields) {
  if (!extractedFields || typeof extractedFields !== "object") return 0;
  return Object.values(extractedFields).filter((value) => {
    if (value === null || typeof value === "undefined") return false;
    if (Array.isArray(value)) return value.length > 0;
    if (typeof value === "object") return Object.keys(value).length > 0;
    if (typeof value === "string") return value.trim().length > 0;
    return true;
  }).length;
}

export default function ProfilePage({ bereich = "profil" }) {
  // G69 (#1087 D10): Suchbegriffe, Regler, Schwellen und Blacklist stehen
  // unter "Suche & Bewertung" (#suche). Dieselbe Komponente, damit Laden,
  // Autospeichern und Zustand nicht zweimal existieren.
  const zeigeSuche = bereich === "suche";
  const zeigeProfil = !zeigeSuche;
  const { chrome, intent, clearIntent, reloadKey, refreshChrome, navigateTo, pushToast, copyPrompt, openCreateProfileModal } = useApp();
  const [loading, setLoading] = useState(true);
  const [profile, setProfile] = useState(null);
  const [draft, setDraft] = useState(EMPTY_PROFILE);
  const [criteriaDraft, setCriteriaDraft] = useState(criteriaToDraft({}));
  // #892: null = noch nicht geladen. Ohne Verteilung faellt der Regler
  // auf den festen Bereich zurueck und sagt das.
  const [scoreVerteilung, setScoreVerteilung] = useState(null);
  const [blacklist, setBlacklist] = useState([]);
  const [blacklistForm, setBlacklistForm] = useState({ type: "firma", value: "" });
  const [completeness, setCompleteness] = useState({ completeness: 0 });
  const [extractions, setExtractions] = useState([]);
  const [keywordSuggestions, setKeywordSuggestions] = useState(null);
  const [positionDialog, setPositionDialog] = useState({ open: false, draft: EMPTY_POSITION });
  const [projectDialog, setProjectDialog] = useState({ open: false, positionId: "", draft: EMPTY_PROJECT });
  const [educationDialog, setEducationDialog] = useState({ open: false, draft: EMPTY_EDUCATION });
  const [skillDialog, setSkillDialog] = useState({ open: false, draft: EMPTY_SKILL });
  // v1.7.0-beta.14 (#571 Stufe 1): In-Page-Filter fuer Skills.
  // Live-Filter ueber name + category, client-seitig.
  const [skillFilter, setSkillFilter] = useState("");
  const [expandedPositions, setExpandedPositions] = useState({});
  const [expandedExtractionId, setExpandedExtractionId] = useState("");
  const [folderDialogOpen, setFolderDialogOpen] = useState(false);
  const [folderPath, setFolderPath] = useState("");
  const [uploadForm, setUploadForm] = useState({ doc_type: "sonstiges" });
  const [dragDocumentsActive, setDragDocumentsActive] = useState(false);
  const [extractionDialog, setExtractionDialog] = useState({
    open: false,
    loading: false,
    saving: false,
    document: null,
    extraction: null,
    draftText: "{}",
  });
  const documentFileInputRef = useRef(null);
  const suppressProfileAutosaveRef = useRef(true);
  const lastSavedProfileSnapshotRef = useRef("");
  const suppressCriteriaAutosaveRef = useRef(true);
  const lastSavedCriteriaSnapshotRef = useRef("");
  const currentYear = new Date().getFullYear();
  const documentFolderInputRef = useRef(null);
  const profileElementCards = [
    { key: "experience", label: "Berufserfahrung", value: profile?.positions?.length || 0, note: "Positionen" },
    { key: "education", label: "Ausbildungen", value: profile?.education?.length || 0, note: "Ausbildungen erfasst" },
    { key: "skills", label: "Skills", value: profile?.skills?.length || 0, note: "Kompetenzen erfasst" },
    {
      key: "completeness",
      label: "Vollständigkeit des Profils",
      value: `${Math.round(Number(completeness?.completeness || 0))}%`,
      note: "Fortschritt",
    },
  ];

  const loadPage = useEffectEvent(async () => {
    try {
      const results = await Promise.allSettled([
        optionalApi("/api/profile"),
        api("/api/profile/completeness"),
        api("/api/extractions"),
        api("/api/search-criteria"),
        api("/api/blacklist"),
        optionalApi("/api/keyword-suggestions"),
        optionalApi("/api/entfernung/vorgaben"),
      ]);
      const profileData = results[0].status === "fulfilled" ? results[0].value : null;
      const completenessData = results[1].status === "fulfilled" ? results[1].value : null;
      const extractionData = results[2].status === "fulfilled" ? results[2].value : null;
      const searchCriteria = results[3].status === "fulfilled" ? results[3].value : {};
      const blacklistRows = results[4].status === "fulfilled" ? results[4].value : [];
      const keywordSuggestionsData = results[5].status === "fulfilled" ? results[5].value : null;
      const nextDraft = toDraft(profileData);
      const grenzeVorgaben = results[6].status === "fulfilled" ? results[6].value?.grenzen : null;
      const nextCriteriaDraft = criteriaToDraft(searchCriteria || {}, grenzeVorgaben || {});
      suppressProfileAutosaveRef.current = true;
      lastSavedProfileSnapshotRef.current = profileData
        ? JSON.stringify(normalizeProfile(nextDraft))
        : "";
      suppressCriteriaAutosaveRef.current = true;
      lastSavedCriteriaSnapshotRef.current = JSON.stringify(criteriaDraftToPayload(nextCriteriaDraft));
      startTransition(() => {
        setProfile(profileData);
        setDraft(nextDraft);
        setCriteriaDraft(nextCriteriaDraft);
        setBlacklist(blacklistRows || []);
        setCompleteness(completenessData || { completeness: 0 });
        setExtractions(extractionData?.extractions || []);
        setKeywordSuggestions(keywordSuggestionsData);
        setLoading(false);
      });
    } catch (error) {
      pushToast(`Profilseite konnte nicht geladen werden: ${error.message}`, "danger");
      startTransition(() => setLoading(false));
    }
  });

  useEffect(() => {
    setLoading(true);
    loadPage();
  }, [reloadKey]);

  // #892: Reglerspanne, Median und Farbzonen kommen vom SERVER. Der
  // Regler stand fest auf 0..20, waehrend der hoechste Score im
  // Bestand bei 110 liegt — er deckte nicht einmal das oberste
  // Zehntel ab. Die Verteilung hier im JavaScript nachzurechnen waere
  // eine zweite Fassung derselben Regel.
  useEffect(() => {
    let abgebrochen = false;
    (async () => {
      const daten = await optionalApi("/api/score-verteilung?nur_aktive=false");
      if (!abgebrochen && daten) setScoreVerteilung(daten);
    })();
    return () => { abgebrochen = true; };
  }, [reloadKey]);

  useEffect(() => {
    if (loading || !profile) return undefined;
    if (suppressProfileAutosaveRef.current) {
      suppressProfileAutosaveRef.current = false;
      return undefined;
    }

    const payload = normalizeProfile(draft);
    const snapshot = JSON.stringify(payload);
    if (snapshot === lastSavedProfileSnapshotRef.current) return undefined;

    const handle = window.setTimeout(async () => {
      try {
        await postJson("/api/profile", payload);
        lastSavedProfileSnapshotRef.current = snapshot;
        startTransition(() => {
          setProfile((current) =>
            current ? { ...current, ...payload, preferences: { ...current.preferences, ...payload.preferences } } : current
          );
        });
        await refreshChrome({ quiet: true });
      } catch (error) {
        pushToast(`Profil konnte nicht gespeichert werden: ${error.message}`, "danger");
      }
    }, 700);

    return () => window.clearTimeout(handle);
  }, [draft, loading, profile, pushToast, refreshChrome]);

  useEffect(() => {
    if (loading) return undefined;
    if (suppressCriteriaAutosaveRef.current) {
      suppressCriteriaAutosaveRef.current = false;
      return undefined;
    }

    const payload = criteriaDraftToPayload(criteriaDraft);
    const snapshot = JSON.stringify(payload);
    if (snapshot === lastSavedCriteriaSnapshotRef.current) return undefined;

    const handle = window.setTimeout(async () => {
      try {
        await postJson("/api/search-criteria", payload);
        lastSavedCriteriaSnapshotRef.current = snapshot;
        await refreshChrome({ quiet: true });
      } catch (error) {
        pushToast(`Suchkriterien konnten nicht gespeichert werden: ${error.message}`, "danger");
      }
    }, 600);

    return () => window.clearTimeout(handle);
  }, [criteriaDraft, loading, pushToast, refreshChrome]);

  // #1177 (G88): ein Sprung auf einen Abschnitt (Treffer „Skill“ der Suche, Link `#profil/skills`) wartet, bis die Seite
  // geladen ist — vorher gibt es die Karte noch nicht, und ein sofortiges Scrollen liefe ins Leere.
  const [abschnittZiel, setAbschnittZiel] = useState(null);

  useEffect(() => {
    if (intent?.page !== "profil") return;
    if (intent.composer === "position") setPositionDialog({ open: true, draft: EMPTY_POSITION });
    if (intent.composer === "education") setEducationDialog({ open: true, draft: EMPTY_EDUCATION });
    if (intent.composer === "skill") setSkillDialog({ open: true, draft: buildSkillDraft(EMPTY_SKILL) });
    if (intent.composer === "document") {
      document.getElementById("profil-dokumente")?.scrollIntoView({ behavior: "smooth", block: "start" });
    }
    if (intent.abschnitt) setAbschnittZiel({ abschnitt: String(intent.abschnitt), suche: String(intent.suche || "") });
    clearIntent();
  }, [intent]);

  useEffect(() => {
    if (loading || !abschnittZiel) return;
    const { abschnitt, suche } = abschnittZiel;
    setAbschnittZiel(null);
    // Der Name filtert die Skill-Liste nur dort, wo das Filterfeld steht (ab sieben Skills) — sonst gaebe es keinen Weg zurueck.
    if (abschnitt === "skills" && suche && (profile?.skills?.length || 0) > 6) setSkillFilter(suche);
    const karte = document.getElementById(`profil-${abschnitt}`);
    if (karte) window.requestAnimationFrame(() => karte.scrollIntoView({ behavior: "smooth", block: "start" }));
  }, [loading, abschnittZiel, profile]);

  async function saveItem(type, dialog, { keepOpen = false } = {}) {
    const draftValue = dialog.draft;
    try {
      if (type === "position") {
        const { id, ...payload } = draftValue;
        let savedId = id;
        if (id) {
          await putJson(`/api/position/${id}`, payload);
        } else {
          const created = await postJson("/api/position", payload);
          savedId = created?.id || id;
        }
        const nextPosition = {
          ...payload,
          id: savedId,
          projects: Array.isArray(draftValue.projects) ? draftValue.projects : [],
        };
        startTransition(() => {
          setProfile((current) => {
            if (!current) return current;
            const existing = Array.isArray(current.positions) ? current.positions : [];
            const updated = id
              ? existing.map((item) => (item.id === id ? { ...item, ...nextPosition } : item))
              : [nextPosition, ...existing];
            return { ...current, positions: updated };
          });
        });
        setPositionDialog({ open: false, draft: EMPTY_POSITION });
      }
      if (type === "education") {
        const { id, ...payload } = draftValue;
        let savedId = id;
        if (id) {
          await putJson(`/api/education/${id}`, payload);
        } else {
          const created = await postJson("/api/education", payload);
          savedId = created?.id || id;
        }
        const nextEducation = { ...payload, id: savedId };
        startTransition(() => {
          setProfile((current) => {
            if (!current) return current;
            const existing = Array.isArray(current.education) ? current.education : [];
            const updated = id
              ? existing.map((item) => (item.id === id ? { ...item, ...nextEducation } : item))
              : [nextEducation, ...existing];
            return { ...current, education: updated };
          });
        });
        setEducationDialog({ open: false, draft: EMPTY_EDUCATION });
      }
      if (type === "skill") {
        const payload = buildSkillPayload(draftValue);
        let savedId = draftValue.id;
        const wasEditingExisting = Boolean(draftValue.id);
        // #510 / beta.25: Naechsten Skill VORAB bestimmen — vor dem
        // setProfile-Update, weil setProfile-Updater asynchron laeuft und
        // wir den Wert sofort fuer setSkillDialog brauchen. Mein beta.22-
        // Fix hatte den Wert im Updater-Callback berechnet, der lief aber
        // wegen startTransition zu spaet (Race Condition).
        const skillsList = Array.isArray(profile?.skills) ? profile.skills : [];
        const currentIdx = wasEditingExisting
          ? skillsList.findIndex((item) => item.id === draftValue.id)
          : -1;
        const nextSkillItem =
          keepOpen && wasEditingExisting && currentIdx >= 0 && currentIdx < skillsList.length - 1
            ? skillsList[currentIdx + 1]
            : null;

        if (draftValue.id) {
          await putJson(`/api/skill/${draftValue.id}`, payload);
        } else {
          const created = await postJson("/api/skill", payload);
          savedId = created?.id || draftValue.id;
        }
        const nextSkill = { ...payload, id: savedId };
        startTransition(() => {
          setProfile((current) => {
            if (!current) return current;
            const existing = Array.isArray(current.skills) ? current.skills : [];
            const updated = draftValue.id
              ? existing.map((item) => (item.id === draftValue.id ? { ...item, ...nextSkill } : item))
              : [nextSkill, ...existing];
            return { ...current, skills: updated };
          });
        });
        if (keepOpen) {
          // Bearbeiten-Modus + naechster Skill existiert -> dahinspringen.
          // Sonst Anlege-Modus: Felder leeren fuer naechsten neuen Skill.
          setSkillDialog({
            open: true,
            draft: nextSkillItem ? buildSkillDraft(nextSkillItem) : buildSkillDraft(EMPTY_SKILL),
          });
        } else {
          setSkillDialog({ open: false, draft: EMPTY_SKILL });
        }
      }
      await refreshChrome({ quiet: true });
      pushToast("Eintrag gespeichert.", "success");
    } catch (error) {
      pushToast(`Eintrag konnte nicht gespeichert werden: ${error.message}`, "danger");
    }
  }

  function togglePosition(positionId) {
    setExpandedPositions((current) => ({ ...current, [positionId]: !current[positionId] }));
  }

  async function saveProject() {
    if (!projectDialog.positionId) return;
    if (!projectDialog.draft.name?.trim()) {
      pushToast("Projektname ist ein Pflichtfeld.", "danger");
      return;
    }
    try {
      const isEdit = Boolean(projectDialog.draft.id);
      if (isEdit) {
        const { id, ...payload } = projectDialog.draft;
        await putJson(`/api/project/${id}`, payload);
        startTransition(() => {
          setProfile((current) => {
            if (!current) return current;
            return {
              ...current,
              positions: (current.positions || []).map((position) => {
                if (position.id !== projectDialog.positionId) return position;
                return {
                  ...position,
                  projects: (position.projects || []).map((p) =>
                    p.id === id ? { ...p, ...payload } : p
                  ),
                };
              }),
            };
          });
        });
      } else {
        const created = await postJson("/api/project", {
          ...projectDialog.draft,
          position_id: projectDialog.positionId,
        });
        const nextProject = { ...projectDialog.draft, id: created?.id || "" };
        startTransition(() => {
          setProfile((current) => {
            if (!current) return current;
            return {
              ...current,
              positions: (current.positions || []).map((position) => {
                if (position.id !== projectDialog.positionId) return position;
                const existingProjects = Array.isArray(position.projects) ? position.projects : [];
                return { ...position, projects: [...existingProjects, nextProject] };
              }),
            };
          });
        });
      }
      setProjectDialog({ open: false, positionId: "", draft: EMPTY_PROJECT });
      await refreshChrome({ quiet: true });
      pushToast(isEdit ? "Projekt aktualisiert." : "Projekt gespeichert.", "success");
    } catch (error) {
      pushToast(`Projekt konnte nicht gespeichert werden: ${error.message}`, "danger");
    }
  }

  async function deleteProject(positionId, projectId) {
    if (!(await bestaetigen({ text: "Projekt wirklich löschen?" }))) return;
    try {
      await deleteRequest(`/api/project/${projectId}`);
      startTransition(() => {
        setProfile((current) => {
          if (!current) return current;
          return {
            ...current,
            positions: (current.positions || []).map((position) => {
              if (position.id !== positionId) return position;
              return {
                ...position,
                projects: (position.projects || []).filter((p) => p.id !== projectId),
              };
            }),
          };
        });
      });
      await refreshChrome({ quiet: true });
      pushToast("Projekt gelöscht.", "success");
    } catch (error) {
      pushToast(`Projekt konnte nicht gelöscht werden: ${error.message}`, "danger");
    }
  }

  async function refreshProfileContent(options = {}) {
    const syncChrome = Boolean(options?.syncChrome);
    if (syncChrome) {
      await Promise.all([loadPage(), refreshChrome({ quiet: true })]);
      return;
    }
    await loadPage();
  }

  function updateDocumentLocally(documentId, updater) {
    startTransition(() => {
      setProfile((current) => {
        if (!current) return current;
        const currentDocuments = Array.isArray(current.documents) ? current.documents : [];
        return {
          ...current,
          documents: currentDocuments.map((document) =>
            document.id === documentId ? { ...document, ...updater(document) } : document
          ),
        };
      });
    });
  }

  async function processDocumentFiles(filesLike) {
    const incoming = Array.from(filesLike || []).filter((file) => file && file.name);
    if (!incoming.length) return;

    const signatures = new Set();
    const files = [];
    for (const file of incoming) {
      const signature = createFileSignature(file);
      if (signatures.has(signature)) continue;
      signatures.add(signature);
      files.push(file);
    }

    if (!files.length) {
      pushToast("Diese Dateien sind bereits enthalten.", "neutral");
      return;
    }

    let uploaded = 0;
    let failed = 0;
    for (const file of files) {
      try {
        await uploadDocumentFile(file, uploadForm.doc_type || "sonstiges");
        uploaded += 1;
      } catch (error) {
        failed += 1;
        pushToast(`Upload fehlgeschlagen (${file.name}): ${error.message}`, "danger");
      }
    }

    if (uploaded > 0) {
      try {
        await analyzeUploadedDocuments();
      } catch (error) {
        pushToast(`Analyse nach Upload fehlgeschlagen: ${error.message}`, "danger");
      }
    }

    await refreshProfileContent({ syncChrome: true });

    if (uploaded > 0 && failed === 0) {
      pushToast(`${uploaded} Dokument(e) hochgeladen und analysiert.`, "success");
      return;
    }
    if (uploaded > 0 && failed > 0) {
      pushToast(`${uploaded} Dokument(e) hochgeladen, ${failed} fehlgeschlagen.`, "amber");
      return;
    }
    pushToast("Keine Datei konnte verarbeitet werden.", "danger");
  }

  async function importFolder() {
    if (!folderPath) {
      pushToast("Bitte einen Ordnerpfad eingeben.", "danger");
      return;
    }
    try {
      const result = await postJson("/api/documents/import-folder", {
        folder_path: folderPath,
        import_documents: true,
        import_applications: true,
      });
      setFolderDialogOpen(false);
      setFolderPath("");
      await refreshProfileContent({ syncChrome: true });
      if (result?.warning_count) {
        const firstWarning = Array.isArray(result.warnings) && result.warnings.length ? ` ${result.warnings[0]}` : "";
        pushToast(
          `Ordnerimport abgeschlossen mit ${result.warning_count} Hinweis(en).${firstWarning}`,
          "amber"
        );
        return;
      }
      pushToast("Ordnerimport abgeschlossen.", "success");
    } catch (error) {
      pushToast(`Ordnerimport fehlgeschlagen: ${error.message}`, "danger");
    }
  }


  async function quickAction(fn, successText, options = {}) {
    try {
      await fn();
      if (typeof options.onSuccess === "function") {
        await options.onSuccess();
      }
      if (options.localRefresh) {
        await refreshProfileContent({ syncChrome: Boolean(options.syncChrome) });
      } else {
        await refreshChrome({ quiet: true });
      }
      pushToast(successText, "success");
    } catch (error) {
      pushToast(`${successText} fehlgeschlagen: ${error.message}`, "danger");
    }
  }

  async function copyDocumentAnalysisPrompt(document) {
    try {
      const response = await api(`/api/document/${document.id}/analysis-prompt`);
      await copyPrompt(response.prompt);
    } catch (error) {
      pushToast(`Analyse-Prompt konnte nicht kopiert werden: ${error.message}`, "danger");
    }
  }

  async function addBlacklistEntry() {
    const value = String(blacklistForm.value || "").trim();
    if (!value) {
      pushToast("Bitte einen Wert für die Blacklist eingeben.", "danger");
      return;
    }
    try {
      const erg = await postJson("/api/blacklist", { ...blacklistForm, value });
      setBlacklistForm({ type: "firma", value: "" });
      const rows = await api("/api/blacklist");
      startTransition(() => setBlacklist(rows || []));
      await refreshChrome({ quiet: true });
      const weg = erg?.stellen_deaktiviert || 0;
      pushToast(weg
        ? `Blacklist-Eintrag angelegt — ${weg} aktive ${weg === 1 ? "Stelle" : "Stellen"} dieser Firma ausgeblendet (zurückholen unter Stellen › Aussortiert).`
        : "Blacklist-Eintrag angelegt.", "success");
    } catch (error) {
      pushToast(`Blacklist-Eintrag fehlgeschlagen: ${error.message}`, "danger");
    }
  }

  async function removeBlacklistEntry(entryId) {
    try {
      await deleteRequest(`/api/blacklist/${entryId}`);
      startTransition(() => setBlacklist((current) => current.filter((entry) => entry.id !== entryId)));
      await refreshChrome({ quiet: true });
      pushToast("Blacklist-Eintrag entfernt.", "success");
    } catch (error) {
      const message = String(error?.message || "");
      if (message.includes("Blacklist-Eintrag nicht gefunden")) {
        startTransition(() => setBlacklist((current) => current.filter((entry) => entry.id !== entryId)));
        pushToast("Blacklist-Eintrag war bereits entfernt.", "sky");
        return;
      }
      if (error?.status === 404) {
        pushToast("Löschen-Endpunkt nicht gefunden. Bitte Dashboard-Server neu starten.", "danger");
        return;
      }
      pushToast(`Blacklist-Eintrag konnte nicht gelöscht werden: ${message}`, "danger");
    }
  }

  async function openExtractionDialog(document) {
    setExtractionDialog({
      open: true,
      loading: true,
      saving: false,
      document,
      extraction: null,
      draftText: "{}",
    });
    try {
      const response = await api(`/api/document/${document.id}/extraction`);
      const extraction = response?.extraction || null;
      setExtractionDialog({
        open: true,
        loading: false,
        saving: false,
        document,
        extraction,
        draftText: JSON.stringify(extraction?.extracted_fields || {}, null, 2),
      });
    } catch (error) {
      const message = String(error?.message || "");
      if (error?.status === 404) {
        pushToast(
          "Extraktion-Endpunkt nicht gefunden (404). Bitte API neu starten, wahrscheinlich läuft noch eine alte Instanz.",
          "danger"
        );
      } else {
        pushToast(`Extraktion konnte nicht geladen werden: ${error.message}`, "danger");
      }
      setExtractionDialog({
        open: true,
        loading: false,
        saving: false,
        document,
        extraction: null,
        draftText: "{}",
      });
    }
  }

  async function saveExtractionCorrections() {
    if (!extractionDialog.document?.id) return;

    let correctedFields = {};
    try {
      correctedFields = JSON.parse(extractionDialog.draftText || "{}");
    } catch {
      pushToast("JSON ist ungültig. Bitte Syntax prüfen.", "danger");
      return;
    }

    setExtractionDialog((current) => ({ ...current, saving: true }));
    try {
      const response = await putJson(`/api/document/${extractionDialog.document.id}/extraction`, {
        corrected_fields: correctedFields,
      });
      await refreshProfileContent({ syncChrome: true });
      const appliedKeys = Object.keys(response?.angewendet || {});
      pushToast(
        appliedKeys.length
          ? `Korrekturen übernommen: ${appliedKeys.join(", ")}`
          : "Korrekturen gespeichert.",
        "success"
      );
      setExtractionDialog({
        open: false,
        loading: false,
        saving: false,
        document: null,
        extraction: null,
        draftText: "{}",
      });
    } catch (error) {
      pushToast(`Korrekturen konnten nicht gespeichert werden: ${error.message}`, "danger");
      setExtractionDialog((current) => ({ ...current, saving: false }));
    }
  }

  // `chrome.loading`: solange der Status unterwegs ist, ist „kein Profil“ nur der Anfangswert (Befund des Prüfers, 11.10.2026).
  if (loading || chrome.loading) return <LoadingPanel label="Profil wird geladen..." />;

  if (!chrome.status?.has_profile || !profile) {
    return (
      <div id="page-profil" className="page active">
        {/* U5 (#1170): „Suche & Bewertung“ teilt sich diese Seite mit dem Profil — Überschrift und Text müssen zu der Seite passen,
            die man gewählt hat (vorher stand dort „Profil“ und „Lege dein erstes Profil an“). */}
        <PageHeader
          title={zeigeSuche ? "Suche & Bewertung" : "Profil"}
          description={zeigeSuche
            ? "Suchbegriffe, Schwellen und Blacklist stellst du ein, sobald dein Profil steht."
            : "Dein Lebenslauf ist die Grundlage für alles andere."}
          eyebrow={zeigeSuche ? "Suche" : "Profil"}
        />
        <ZuerstProfil bereich={zeigeSuche ? "Suchbegriffe und Schwellen" : ""} />
      </div>
    );
  }

  const documents = profile.documents || [];
  const latestDocument = documents.reduce(
    (latest, item) => {
      const timestamp = Date.parse(item?.created_at || "");
      if (Number.isNaN(timestamp)) return latest;
      if (timestamp > latest.timestamp) return { item, timestamp };
      return latest;
    },
    { item: null, timestamp: -Infinity }
  ).item;
  const latestDocumentLabel = latestDocument?.created_at
    ? formatDateTime(latestDocument.created_at)
    : "Noch keine Uploads";
  const processedDocumentCount = documents.filter((item) =>
    ["angewendet", "teilweise", "manuell_korrigiert", "verworfen"].includes(String(item?.extraction_status || ""))
  ).length;
  const pendingDocumentCount = Math.max(0, documents.length - processedDocumentCount);
  const documentTypeCounts = documents.reduce((acc, item) => {
    const key = docTypeLabel(item?.doc_type || "sonstiges");
    acc[key] = (acc[key] || 0) + 1;
    return acc;
  }, {});
  const topDocumentTypes = Object.entries(documentTypeCounts)
    .sort(([, leftCount], [, rightCount]) => Number(rightCount) - Number(leftCount))
    .slice(0, 4);
  // v1.7.0-beta.57 (#633): Klarere Erklaerungen je Slider mit konkretem
  // Score-Effekt-Beispiel (User-Feedback "Gewichtung war anfangs nicht klar").
  // #1063: Die Stufen kommen fertig vom Server (Wert, wie viele Stellen
  // sichtbar bleiben, wie viele eigene Bewerbungen darunter lagen). Sie
  // hier zu rechnen waere eine zweite Fassung derselben Regel (#963).
  const stufenListe = scoreVerteilung?.stufen?.stufen || [];
  const stufenGewaehlt = scoreVerteilung?.gewaehlt || {};
  const stufenBelastbar = scoreVerteilung?.stufen?.belastbar;

  const stufeSetzen = async (bereich, stufe) => {
    try {
      await postJson("/api/schwellen-stufe", { bereich, stufe });
      const daten = await optionalApi("/api/score-verteilung?nur_aktive=false");
      if (daten) setScoreVerteilung(daten);
      pushToast("Stufe gespeichert.", "success");
    } catch (error) {
      pushToast(`Stufe nicht gespeichert: ${error.message}`, "danger");
    }
  };

  // BEWUSST kein <Field>: das wickelt seinen Inhalt in ein <label>, und
  // ein Klick darin geht an das erste Bedienelement — also immer an die
  // oberste Stufe (#1027). Der Browser-Test hat genau das gefunden: der
  // Klick auf "Locker" speicherte "Alles zeigen".
  const schwellenStufe = (bereich, titel, hinweis) => (
    <div className="mt-2" data-stufenbereich={bereich}>
      <div className="text-xs font-medium text-muted">{titel}</div>
      <p className="mb-2 mt-0.5 text-xs text-muted">{hinweis}</p>
      <div className="grid gap-1.5">
        {stufenListe.map((stufe) => {
          const aktiv = (stufenGewaehlt[bereich] || "alles_zeigen") === stufe.schluessel;
          const offen = stufe.nicht_berechenbar;
          return (
            <button
              key={stufe.schluessel}
              type="button"
              disabled={offen}
              onClick={() => stufeSetzen(bereich, stufe.schluessel)}
              className={`rounded-xl border px-3 py-2 text-left transition ${
                aktiv ? "border-sky/50 bg-sky/10"
                  : offen ? "border-white/5 bg-white/[0.01] opacity-50"
                    : "border-white/10 bg-white/[0.02] hover:border-white/20"
              }`}
            >
              <div className="flex items-baseline justify-between gap-2">
                <span className={`text-sm ${aktiv ? "font-semibold text-sky" : "text-ink"}`}>
                  {stufe.name}
                </span>
                <span className="text-xs tabular-nums text-muted">
                  {offen ? "noch nicht berechenbar" : `ab ${stufe.wert} Punkten`}
                </span>
              </div>
              <div className="mt-0.5 text-xs text-muted">{stufe.bedeutung}</div>
              {!offen && (
                <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-xs">
                  <span className="text-teal">
                    {`${stufe.sichtbar} Stellen bleiben sichtbar`}
                  </span>
                  {stufe.bewerbungen_darunter > 0 && (
                    <span className="text-coral">
                      {`${stufe.bewerbungen_darunter} deiner eigenen Bewerbungen lägen darunter`}
                    </span>
                  )}
                  {stufe.angehoben_auf_vorstufe !== undefined && (
                    <span className="text-muted">
                      {`gerechnet ${stufe.angehoben_auf_vorstufe}, angehoben damit die Stufen steigen`}
                    </span>
                  )}
                </div>
              )}
            </button>
          );
        })}
      </div>
      {stufenBelastbar === false && (
        <p className="mt-1.5 text-xs text-muted">
          {scoreVerteilung?.stufen?.grund
            || "Für die höheren Stufen fehlen noch genug bewertete Bewerbungen."}
        </p>
      )}
    </div>
  );

  const weightingCards = [
    {
      label: "MUSS-Kriterium",
      key: "gewichtung_muss",
      chip: "Pflicht",
      desc: "Harte Anforderungen aus deinem Profil. MUSS=5: eine Stelle ohne diesen Begriff bekommt deutlich weniger Punkte. MUSS=0: das Kriterium ist für die Reihenfolge irrelevant.",
      color: "teal",
    },
    {
      label: "PLUS-Punkte",
      key: "gewichtung_plus",
      chip: "Bonus",
      desc: "Wunschbegriffe. Höherer Wert = mehr Punkte je Treffer. Wirkt nur additiv, blockt nichts.",
      color: "sky",
    },
    {
      label: "MINUS-Abzug",
      key: "gewichtung_minus",
      chip: "Malus",
      desc: "Punkte-Abzug je Treffer eines Ausschlussbegriffs. Weiche Abwertung — die Stelle bleibt sichtbar, rutscht aber nach unten. 0 = ohne Wirkung.",
      color: "coral",
    },
    {
      label: "Remote",
      key: "gewichtung_remote",
      chip: "Modus",
      desc: "Wie stark Remote-/Hybrid-Stellen aufgewertet werden. Hoch = Remote-Stellen rutschen nach oben, auch wenn andere Kriterien schwächer matchen.",
      color: "sky",
    },
    {
      label: "Nähe",
      key: "gewichtung_naehe",
      chip: "Standort",
      desc: "Wie stark Stellen in Pendel-Nähe (< 50 km) aufgewertet werden. Bei Vor-Ort-Präferenz hoch setzen.",
      color: "teal",
    },
    {
      label: "Fern-Malus",
      key: "gewichtung_fern_malus",
      chip: "Abzug",
      desc: "Abzug im Rahmen (Ort, Gehalt, Modell) bei Distanz > 200 km ohne Remote-Option. Er zählt nicht in die Punkte, sondern in den Rahmen-Daumen und die Reihenfolge. 0 = Distanz egal.",
      color: "coral",
    },
    {
      label: "Gehalt",
      key: "gewichtung_gehalt",
      chip: "Vergütung",
      desc: "Wie stark Gehaltsangaben in der Ausschreibung ins Ranking einfliessen. Stellen ohne Gehaltsangabe werden dadurch nicht bestraft.",
      color: "amber",
    },
  ];

  const normalizeWeight = (value) => {
    const numeric = Number(value);
    if (!Number.isFinite(numeric)) return 0;
    return Math.max(0, Math.min(10, numeric));
  };

  const formatWeightValue = (value) => zahlDe(value);

  const nudgeWeight = (key, delta) => {
    setCriteriaDraft((current) => ({
      ...current,
      [key]: String(normalizeWeight((Number(current[key]) || 0) + delta)),
    }));
  };

  const weightColorVars = {
    teal: { track: "bg-teal/20", fill: "bg-teal", thumb: "accent-teal", value: "text-teal", label: "text-ink/70" },
    sky: { track: "bg-sky/20", fill: "bg-sky", thumb: "accent-sky", value: "text-sky", label: "text-ink/70" },
    coral: { track: "bg-coral/20", fill: "bg-coral", thumb: "accent-coral", value: "text-coral", label: "text-ink/70" },
    amber: { track: "bg-amber/20", fill: "bg-amber", thumb: "accent-amber", value: "text-amber", label: "text-ink/70" },
  };

  const renderWeightRow = (card) => {
    const value = normalizeWeight(criteriaDraft[card.key]);
    const c = weightColorVars[card.color];

    return (
      <div key={card.key} className="group flex items-center gap-4 py-2">
        <div className="w-28 shrink-0">
          <p className={cn("text-[12px] font-semibold", c.label)} title={card.desc}>{card.label}</p>
          <p className="text-xs text-muted">{card.chip}</p>
        </div>
        <div className="flex flex-1 flex-col gap-0.5">
          <div className="relative flex items-center">
            <input
              type="range"
              min={0}
              max={10}
              step={0.5}
              value={value}
              onChange={(event) => setCriteriaDraft((current) => ({ ...current, [card.key]: event.target.value }))}
              className={cn("weight-slider h-1.5 w-full cursor-pointer appearance-none rounded-full", c.track, c.thumb)}
              style={{
                background: `linear-gradient(to right, var(--slider-fill) ${value * 10}%, transparent ${value * 10}%)`,
                "--slider-fill": `var(--color-${card.color})`,
              }}
            />
          </div>
          <div className="flex justify-between text-xs text-muted">
            <span>unwichtig</span>
            <span>sehr wichtig</span>
          </div>
        </div>
        <span className={cn("w-8 text-right text-sm font-bold tabular-nums", c.value)}>
          {formatWeightValue(value)}
        </span>
      </div>
    );
  };

  return (
    <div id="page-profil" className="page active">
      {/* beta.35: h1 sr-only — Top-Bar zeigt Breadcrumb */}
      <h1 className="sr-only">{zeigeSuche ? "Suche & Bewertung" : "Profil"}</h1>
      <OnboardingHintBanner tab={zeigeSuche ? "suche" : "profil"} />
      {/* #1418 Stufe 3 */}
      <VideoVerweis thema={zeigeSuche ? "stellensuche" : "profil"} zeile className="mb-3" />
      {zeigeProfil && (
      <div className="mb-6 flex items-center justify-end gap-2">
        <Button variant="ghost" size="sm" onClick={() => navigateTo("einstellungen", { tab: "datenschutz" })}>
          <Download size={15} /> Export & Backup
        </Button>
        <button
          type="button"
          className="text-xs text-muted hover:text-coral transition-colors"
          onClick={() => navigateTo("einstellungen", { tab: "gefahrenzone" })}
        >
          Profil löschen? → Gefahrenzone
        </button>
      </div>
      )}

      <div className="grid gap-6">
        <div id="profil-uebersicht-wrapper" className="grid gap-6">
        {zeigeProfil && (<>
        <div id="profil-uebersicht" className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
          {profileElementCards.map((item) => (
            <MetricCard
              key={item.key}
              label={item.label}
              value={item.value}
              note={item.note}
              tone="neutral"
            />
          ))}
        </div>

        {/* #1369: nicht nur die Prozentzahl - was fehlt, und ein Klick zum Formular. Erst, was die Suche braucht. */}
        {profilLuecken(chrome.workspace?.profile?.missing_areas).length ? (
          <Card className="rounded-2xl" data-profil-luecken>
            <SectionHeading title="Was noch fehlt" description="Ein Klick führt zum Formular. Was die Suche braucht, steht vorn." />
            <ul className="flex flex-wrap gap-2">
              {profilLuecken(chrome.workspace?.profile?.missing_areas).map((l) => (
                <li key={l.name}>
                  <button
                    type="button"
                    data-profil-luecke={l.name}
                    disabled={!l.anker && !l.seite}
                    onClick={() => {
                      if (l.seite) navigateTo(l.seite);
                      else document.getElementById(l.anker)?.scrollIntoView({ behavior: "smooth", block: "start" });
                    }}
                    className="inline-flex items-center gap-2 rounded-xl border border-white/10 bg-white/[0.04] px-3 py-1.5 text-[13px] text-ink hover:bg-white/[0.08]"
                  >
                    {l.text} fehlt
                    <span className={cn("text-xs", l.fuerSuche ? "text-amber" : "text-muted")}>
                      {l.fuerSuche ? "nötig für die Suche" : "hilft bei der Bewerbung"}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </Card>
        ) : null}

        <Card id="profil-persoenlich" className="rounded-2xl">
          <SectionHeading title="Persönliche Daten" description="Diese Daten fließen in CV, Anschreiben und Matching ein." />
          <div className="grid gap-5">
            <div className="grid gap-5 md:grid-cols-2">
              <div>
                <p className="mb-2 text-xs font-semibold uppercase tracking-[0.15em] text-muted">Kontakt</p>
                <div className="grid gap-3">
                  <Field label="Name">
                    <TextInput value={draft.name || ""} onChange={(event) => setDraft((current) => ({ ...current, name: event.target.value }))} />
                  </Field>
                  <Field label="E-Mail">
                    <TextInput value={draft.email || ""} onChange={(event) => setDraft((current) => ({ ...current, email: event.target.value }))} />
                  </Field>
                  <Field label="Telefon">
                    <TextInput value={draft.phone || ""} onChange={(event) => setDraft((current) => ({ ...current, phone: event.target.value }))} />
                  </Field>
                </div>
              </div>

              <div>
                <p className="mb-2 text-xs font-semibold uppercase tracking-[0.15em] text-muted">Adresse</p>
                <div className="grid gap-3">
                  <Field label="Strasse">
                    <TextInput value={draft.address || ""} onChange={(event) => setDraft((current) => ({ ...current, address: event.target.value }))} />
                  </Field>
                  <div className="grid grid-cols-[6rem_minmax(0,8rem)_minmax(0,1fr)] gap-3">
                    <Field label="PLZ">
                      <TextInput value={draft.plz || ""} onChange={(event) => setDraft((current) => ({ ...current, plz: event.target.value }))} />
                    </Field>
                    <Field label="Ort">
                      <TextInput value={draft.city || ""} onChange={(event) => setDraft((current) => ({ ...current, city: event.target.value }))} />
                    </Field>
                    <Field label="Land">
                      <TextInput value={draft.country || ""} onChange={(event) => setDraft((current) => ({ ...current, country: event.target.value }))} />
                    </Field>
                  </div>
                  <div className="grid grid-cols-2 gap-3">
                    <Field label="Geburtsdatum">
                      <TextInput value={draft.birthday || ""} onChange={(event) => setDraft((current) => ({ ...current, birthday: event.target.value }))} />
                    </Field>
                    <Field label="Nationalität">
                      <TextInput value={draft.nationality || ""} onChange={(event) => setDraft((current) => ({ ...current, nationality: event.target.value }))} />
                    </Field>
                  </div>
                </div>
              </div>
            </div>

            <div className="grid gap-3">
              <Field label="Kurzprofil / Summary">
                <TextArea rows={4} value={draft.summary || ""} onChange={(event) => setDraft((current) => ({ ...current, summary: event.target.value }))} />
              </Field>
              <Field label="Informelle Notizen">
                {/* H15 (#707): Fuehrung — erklaeren wozu die Notizen gut sind */}
                <p className="text-xs text-muted mb-1" title="Diese Notizen fließen in Anschreiben-Tonalität, Stellen-Bewertung und Interview-Vorbereitung ein. Claude ergänzt sie im Gespräch automatisch.">
                  Persönliches, das Claude kennen soll: Präferenzen, No-Gos, Lebensumstände (z.B. „max. 2 Bürotage", „kein Reisejob"). Einfach im Chat erwähnen — Claude trägt es hier ein.
                </p>
                <TextArea rows={3} value={draft.informal_notes || ""} onChange={(event) => setDraft((current) => ({ ...current, informal_notes: event.target.value }))} />
              </Field>
            </div>
          </div>
        </Card>

        </>)}

        {zeigeSuche && <StandortKarte pushToast={pushToast} />}

        {zeigeSuche && (
        <Card id="suche-begriffe" className="rounded-2xl">
          <SectionHeading title="Suchbegriffe" description="Welche Stellen gefunden werden und wofür sie Punkte bekommen." />
          {/* #1369: Vorschlag aus dem Profil ohne Claude — gesetzt wird erst mit "Übernehmen" (über das Autospeichern unten). */}
          <SuchbegriffVorschlag kriterien={criteriaDraft} onUebernehmen={(neu) => setCriteriaDraft(neu)} reloadKey={reloadKey} />
          {/* #458 / beta.29: Keyword-Vorschlaege aus Bewerbungen vs Aussortierten */}
          {keywordSuggestions?.status === "ok" && (keywordSuggestions.vorschlaege_plus?.length > 0 || keywordSuggestions.vorschlaege_ausschluss?.length > 0) && (
            <div className="mb-4 rounded-xl border border-sky/20 bg-sky/[0.04] p-3">
              <p className="text-xs font-semibold text-sky mb-1">
                Vorschläge aus deinen {keywordSuggestions.aktive_stellen} aktiven Stellen
              </p>
              {keywordSuggestions.datenquelle ? (
                <p className="text-xs text-muted mb-2 italic">
                  Basis: {keywordSuggestions.datenquelle}
                </p>
              ) : null}
              {keywordSuggestions.vorschlaege_plus?.length > 0 && (
                <div className="mb-2">
                  <p className="text-xs uppercase tracking-wide text-muted mb-1.5">
                    Häufig in deinen Bewerbungen, fehlen in deinen PLUS-Keywords
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    {keywordSuggestions.vorschlaege_plus.map((s) => (
                      <button
                        key={s.keyword}
                        type="button"
                        onClick={() => setCriteriaDraft((current) => {
                          const existing = current.keywords_plus || [];
                          if (existing.includes(s.keyword)) return current;
                          return { ...current, keywords_plus: [...existing, s.keyword] };
                        })}
                        className="rounded-lg bg-teal/15 px-2.5 py-1 text-xs text-teal transition hover:bg-teal/25"
                        title={`In ${s.in_guten_stellen} guten / ${s.in_schlechten_stellen} schlechten Stellen — klicken zum Hinzufügen`}
                      >
                        + {s.keyword}
                      </button>
                    ))}
                  </div>
                </div>
              )}
              {keywordSuggestions.vorschlaege_ausschluss?.length > 0 && (
                <div>
                  <p className="text-xs uppercase tracking-wide text-muted mb-1.5">
                    Häufig in von dir aussortierten Stellen — als Ausschluss empfohlen
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    {keywordSuggestions.vorschlaege_ausschluss.map((s) => (
                      <button
                        key={s.keyword}
                        type="button"
                        onClick={() => setCriteriaDraft((current) => {
                          const existing = current.keywords_ausschluss || [];
                          if (existing.includes(s.keyword)) return current;
                          return { ...current, keywords_ausschluss: [...existing, s.keyword] };
                        })}
                        className="rounded-lg bg-coral/15 px-2.5 py-1 text-xs text-coral transition hover:bg-coral/25"
                        title={`In ${s.in_schlechten_stellen} schlechten / ${s.in_guten_stellen} guten Stellen — klicken zum Ausschliessen`}
                      >
                        − {s.keyword}
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
          <div className="grid gap-4">
            {[
              ["MUSS-Keywords", "keywords_muss", "sky", "z.B. Data Scientist"],
              ["PLUS-Keywords", "keywords_plus", "success", "z.B. Python, Machine Learning"],
              ["MINUS-Keywords (weiche Abwertung)", "keywords_minus", "amber", "z.B. Automotive, SAP-only"],
              ["Ausschluss-Keywords (harter Filter)", "keywords_ausschluss", "danger", "z.B. Praktikum, Junior"],
              ["Regionen", "regionen", "amber", "z.B. Hamburg, Berlin"],
            ].map(([label, key, tone, placeholder]) => (
              <Field key={key} label={label}>
                <TagInput
                  tags={criteriaDraft[key] || []}
                  onChange={(newTags) => setCriteriaDraft((current) => ({ ...current, [key]: newTags }))}
                  tone={tone}
                  placeholder={placeholder}
                />
              </Field>
            ))}

            {/* #1017 Befund 3: die Einheiten standen nur in der
                MCP-Ebene ("Min. Gehalt (EUR/Jahr)"), im Formular hiessen
                dieselben Felder nackt "Min. Gehalt". Zwei Fragen blieben
                genau beim Ausfuellen offen: Jahres- oder Monatsgehalt,
                und ob "Stundensatz" die Bezahlung oder die Arbeitszeit
                meint. Beides ist teuer, weil der Wert direkt ins Scoring
                geht und es keine Plausibilitaetsgrenze gibt — ein
                Monatsgehalt im Jahresfeld verschiebt jede Bewertung im
                Bestand, ohne dass irgendetwas widerspricht. */}
            <div id="suche-gehalt" className="grid gap-4 md:grid-cols-3">
              <Field
                label="Min. Gehalt (EUR/Jahr, brutto)"
                hint="Untergrenze fürs Scoring. Zählt als Preis, schließt nicht aus."
              >
                <TextInput
                  type="number"
                  value={criteriaDraft.min_gehalt}
                  onChange={(event) => setCriteriaDraft((current) => ({ ...current, min_gehalt: event.target.value }))}
                />
              </Field>
              <Field
                label="Min. Tagessatz (EUR/Tag)"
                hint="Untergrenze fürs Scoring. Zählt als Preis, schließt nicht aus."
              >
                <TextInput
                  type="number"
                  value={criteriaDraft.min_tagessatz}
                  onChange={(event) => setCriteriaDraft((current) => ({ ...current, min_tagessatz: event.target.value }))}
                />
              </Field>
              <Field
                label="Min. Stundensatz (EUR/Stunde)"
                hint="Bezahlung pro Stunde — nicht die Wochenarbeitszeit."
              >
                <TextInput
                  type="number"
                  value={criteriaDraft.min_stundensatz}
                  onChange={(event) => setCriteriaDraft((current) => ({ ...current, min_stundensatz: event.target.value }))}
                />
              </Field>
            </div>

            {/* #931: die Nennwerte fuers Gespraech, direkt unter den
                Minimum-Saetzen. Zwei verschiedene Zwecke, zwei Felder:
                das Minimum ist die Filterschwelle, der Nennwert ist die
                Zahl, die man sagt. In ein Feld gezwungen hat man
                entweder einen zu scharfen Filter oder keinen Nennwert. */}
            <div className="grid gap-4 md:grid-cols-3">
              <Field
                label="Wunsch-Gehalt (Nennwert)"
                hint="Was du im Gespräch nennst. Filtert nicht."
              >
                <TextInput
                  type="number"
                  value={criteriaDraft.wunsch_gehalt}
                  onChange={(event) => setCriteriaDraft((current) => ({ ...current, wunsch_gehalt: event.target.value }))}
                />
              </Field>
              <Field
                label="Wunsch-Tagessatz (Nennwert)"
                hint="Was du im Gespräch nennst. Filtert nicht."
              >
                <TextInput
                  type="number"
                  value={criteriaDraft.wunsch_tagessatz}
                  onChange={(event) => setCriteriaDraft((current) => ({ ...current, wunsch_tagessatz: event.target.value }))}
                />
              </Field>
              <Field
                label="Wunsch-Stundensatz (Nennwert)"
                hint="Was du im Gespräch nennst. Filtert nicht."
              >
                <TextInput
                  type="number"
                  value={criteriaDraft.wunsch_stundensatz}
                  onChange={(event) => setCriteriaDraft((current) => ({ ...current, wunsch_stundensatz: event.target.value }))}
                />
              </Field>
            </div>

            <Field label="Stellentypen (Multi-Select)">
              <div className="flex flex-wrap gap-4">
                {STELLENTYPEN_OPTIONS.map(({ value, label }) => (
                  <label key={value} className="flex cursor-pointer items-center gap-2 text-sm text-muted">
                    <input
                      type="checkbox"
                      checked={criteriaDraft.stellentypen?.includes(value)}
                      onChange={() => setCriteriaDraft((current) => {
                        const next = current.stellentypen?.includes(value)
                          ? current.stellentypen.filter((t) => t !== value)
                          : [...(current.stellentypen || []), value];
                        return { ...current, stellentypen: next.some((t) => FORM_WERTE.has(t)) ? next : [...next, "festanstellung"] };
                      })}
                      className="h-4 w-4 accent-sky"
                    />
                    {label}
                  </label>
                ))}
              </div>
              {criteriaDraft.stellentypen?.includes("teilzeit") ? (
                <p className="mt-1 text-xs text-muted" data-testid="teilzeit-ist-umfang">
                  Früher gewählt: „Teilzeit“. Das ist kein Vertragstyp, sondern der Umfang — PBP
                  zeigt Teilzeitstellen weiter an, schließt aber keine Vollzeitstelle deswegen aus.
                </p>
              ) : null}
            </Field>

            <Field label="Max. Entfernung pro Stellentyp (km)">
              <div className="grid gap-3 sm:grid-cols-2 md:grid-cols-3">
                {STELLENTYPEN_OPTIONS.filter(({ value }) => criteriaDraft.stellentypen?.includes(value)).map(({ value, label }) => (
                  <div key={value} className="flex items-center gap-2">
                    <span className="min-w-[7rem] text-xs text-muted">{label}:</span>
                    <TextInput
                      type="number"
                      min="0"
                      className="!w-20"
                      aria-label={`Maximale Entfernung ${label} in km`}
                      placeholder={String(criteriaDraft.grenze_vorgaben?.[value] ?? "")}
                      value={criteriaDraft.max_entfernung_werte?.[value] ?? ""}
                      onChange={(event) => setCriteriaDraft((current) => ({
                        ...current,
                        max_entfernung_werte: { ...(current.max_entfernung_werte || {}), [value]: event.target.value },
                      }))}
                    />
                    <span className="text-xs text-muted">km</span>
                  </div>
                ))}
              </div>
              <p className="mt-1 text-xs text-muted">Entfernung zählt nicht in die Punkte, sondern in den Rahmen-Daumen: je näher, desto besser, bis zur Grenze. Leeres Feld = die grau angezeigte Vorgabe; 0 heißt „nur am Wohnort oder remote“.</p>
              {/* #1037: Schluessel in den Einstellungen, die Nutzung hier. */}
              <FahrstreckeHaken navigateTo={navigateTo} pushToast={pushToast} />
            </Field>

            {/* #1434: die Reisebereitschaft hatte kein Eingabefeld und keinen Leser.
                Sie steht in den Profil-Praeferenzen (eine Quelle, #1055) und geht
                als Rahmenzeile in die Analyse; gesetzt hier gilt sie als bestaetigt. */}
            <Field
              label="Reisebereitschaft (Dienstreisen)"
              hint="Claude liest das bei jeder Stellenanalyse. „Hoch“ heißt: Reiseanteil ist für dich kein Kriterium."
            >
              <select
                data-testid="reisebereitschaft"
                className="w-full rounded-xl border border-white/10 bg-white/[0.03] px-3 py-2 text-sm text-ink"
                value={draft.preferences?.reisebereitschaft_bestaetigt ? (draft.preferences?.reisebereitschaft || "") : ""}
                onChange={(event) => setDraft((current) => ({
                  ...current,
                  preferences: {
                    ...(current.preferences || {}),
                    reisebereitschaft: event.target.value || "mittel",
                    reisebereitschaft_bestaetigt: Boolean(event.target.value),
                  },
                }))}
              >
                <option value="">Noch nicht angegeben{draft.preferences?.reisebereitschaft && !draft.preferences?.reisebereitschaft_bestaetigt ? ` (bisher: ${draft.preferences.reisebereitschaft}, nicht bestätigt)` : ""}</option>
                <option value="keine">Keine</option>
                <option value="gering">Gering — einzelne Termine</option>
                <option value="mittel">Mittel — auch regelmäßig</option>
                <option value="hoch">Hoch — Reiseanteil egal</option>
              </select>
            </Field>

            {/* G69 (#1087 F3): die Regler sind Feinabstimmung — zum Anfangen
                braucht sie niemand, deshalb eingeklappt. */}
            <details id="suche-feinabstimmung" data-feinabstimmung className="mt-2 rounded-xl border border-white/10 bg-white/[0.02] px-4 py-3">
              <summary className="cursor-pointer text-sm font-medium text-ink">Feinabstimmung: wie stark einzelne Faktoren zählen</summary>
            {/* v1.7.0-beta.57 (#633): Erklaerung was die Gewichtung ueberhaupt tut. */}
            <div className="mt-2 rounded-xl border border-sky/20 bg-sky/[0.05] p-3 text-[12px] text-muted">
              <p className="leading-snug">
                <strong className="text-ink">Was die Punkte bedeuten:</strong>{" "}
                {SCORE_BEDEUTUNG} Die Regler bestimmen, wie stark einzelne Faktoren
                wirken. Höher = wichtiger, 0 = ignoriert. Mit der Maus über den
                Namen eines Reglers steht, was er tut.
              </p>
            </div>
            <div className="mt-2 divide-y divide-white/[0.06] rounded-xl border border-white/10 bg-white/[0.02] px-4">
              {weightingCards.map((card) => renderWeightRow(card))}
            </div>
            </details>

            {/* beta.27: Min-Score-Schwelle (#User-Feedback nach beta.26)
                Stellen unter dieser Score-Schwelle landen gar nicht erst in
                der Datenbank. Default 1; User mit vielen unbrauchbaren
                Treffern (geo weit, schwacher Fit) erhoeht das auf 3-5. */}
            {/* #892: Spanne, Median und Farbzonen kommen aus der
                tatsaechlichen Verteilung. Die feste Obergrenze 20 war
                der gemeldete Fehler — gemessen liegt der hoechste
                Score bei 110, der Regler erreichte also nicht einmal
                das oberste Zehntel. */}
            {/* #1063: Die Schwelle war eine Zahl ohne Bezugsgroesse.
                Gewaehlt wird jetzt eine STUFE; die Zahl dahinter rechnet
                der Server aus dem eigenen Bestand und zieht sie nach,
                wenn sich Gewichte oder Listen aendern (AK 2/AK 5).
                Die Zahl bleibt darunter erreichbar (AK 1). */}
            <div id="suche-schwellen" />
            {schwellenStufe("speichern", "Beim Speichern während der Suche",
              "Was hier wegfällt, kommt nie in den Bestand und ist unwiederbringlich.")}
            {schwellenStufe("liste", "Beim Ausblenden in der Liste",
              "Ordnet die Liste: Stellen darunter stehen am Ende. Ausgeblendet wird nur, wenn du es im Stellen-Tab einschaltest.")}

            <details className="mt-3 rounded-xl border border-white/10 bg-white/[0.02] px-4 py-3">
              <summary className="cursor-pointer text-xs text-muted">
                Schwelle als Zahl setzen (für Fortgeschrittene)
              </summary>
              <p className="mt-2 text-xs text-muted">
                {stufenGewaehlt.speichern && stufenGewaehlt.speichern !== "alles_zeigen"
                  ? "Wirkt nicht: es ist eine Stufe gewählt, und die gewinnt. Stelle oben auf „Alles zeigen“, damit diese Zahl greift."
                  : "Gilt beim Speichern während der Suche, solange oben „Alles zeigen“ steht."}
              </p>
              <div className="mt-2 flex items-center gap-3">
                <input
                  type="range"
                  min={0}
                  max={scoreVerteilung?.regler_max ?? 20}
                  step={1}
                  value={zahlOderVorgabe(criteriaDraft.min_score_schwelle, 1)}
                  onChange={(event) => setCriteriaDraft((current) => ({
                    ...current,
                    min_score_schwelle: Number(event.target.value),
                  }))}
                  className="flex-1 h-1.5 cursor-pointer appearance-none rounded-full bg-sky/20 accent-sky"
                />
                <span className="w-12 text-right text-sm font-bold tabular-nums text-sky">
                  {zahlOderVorgabe(criteriaDraft.min_score_schwelle, 1)}
                </span>
              </div>
              {scoreVerteilung?.belastbar ? (
                <>
                  <div className="mt-2 flex gap-1.5 text-xs">
                    {(scoreVerteilung.zonen || []).map((zone) => (
                      <span
                        key={zone.farbe}
                        title={zone.bedeutung}
                        className={`rounded-md px-2 py-0.5 ${
                          zone.farbe === "gruen" ? "bg-teal/10 text-teal"
                            : zone.farbe === "gelb" ? "bg-amber/10 text-amber"
                              : "bg-coral/10 text-coral"
                        }`}
                      >
                        {`${zone.von}–${zone.bis}`}
                      </span>
                    ))}
                  </div>
                  <p className="mt-1.5 text-xs text-muted">
                    {scoreEinordnung(scoreVerteilung, criteriaDraft.min_score_schwelle)}
                  </p>
                  <p className="mt-1 text-xs text-muted">
                    {`Median ${scoreVerteilung.median}, höchster Wert ${scoreVerteilung.max} Punkte über ${scoreVerteilung.anzahl} Stellen. ${scoreVerteilung.grundlage}`}
                  </p>
                </>
              ) : (
                <p className="mt-1 text-xs text-muted">
                  {scoreVerteilung?.grund
                    || "Verteilung wird geladen — solange gilt der feste Bereich 0 bis 20."}
                </p>
              )}
            </details>

            <div id="suche-blacklist" className="mt-2 border-t border-white/8 pt-5">
              <SectionHeading title="Blacklist" description="Ausschlüsse für Firmen oder Keywords." />
              <div className="grid gap-4 md:grid-cols-[12rem_minmax(0,1fr)_auto]">
                <Field label="Typ">
                  <SelectInput value={blacklistForm.type} onChange={(event) => setBlacklistForm((current) => ({ ...current, type: event.target.value }))}>
                    <option value="firma">Firma</option>
                    <option value="keyword">Keyword</option>
                    <option value="ort">Ort</option>
                  </SelectInput>
                </Field>
                <Field label="Wert">
                  <TextInput value={blacklistForm.value} onChange={(event) => setBlacklistForm((current) => ({ ...current, value: event.target.value }))} />
                </Field>
                <div className="flex items-end">
                  <Button onClick={addBlacklistEntry}>
                    <Ban size={15} />
                    Hinzufügen
                  </Button>
                </div>
              </div>
              <div className="mt-6 grid gap-3">
                {blacklist.length ? (
                  blacklist.map((entry) => (
                    <Card key={entry.id ?? `${entry.type}-${entry.value}`} className="glass-card-soft rounded-xl shadow-none">
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <div className="flex min-w-0 flex-wrap items-center gap-3">
                          <Badge tone="danger">{entry.type}</Badge>
                          <p className="text-sm font-semibold text-ink">{entry.value}</p>
                        </div>
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => removeBlacklistEntry(entry.id)}
                          disabled={!entry.id}
                          title="Eintrag löschen"
                          aria-label={`Blacklist-Eintrag ${entry.value} löschen`}
                        >
                          <Trash2 size={14} />
                          Entfernen
                        </Button>
                      </div>
                    </Card>
                  ))
                ) : (
                  <EmptyState title="Keine Blacklist-Einträge" description="Ausschlüsse erscheinen hier nach dem Speichern." />
                )}
              </div>
            </div>
          </div>
        </Card>
        )}

        {zeigeProfil && (<>
        <div className="grid gap-6">
          <Card id="profil-erfahrung" className="rounded-2xl">
            <SectionHeading title="Berufserfahrung" description="Positionen für CV und Matching." action={<Button onClick={() => setPositionDialog({ open: true, draft: EMPTY_POSITION })}><Plus size={15} />Position</Button>} />
            <div className="grid gap-4">
              {profile.positions?.length ? profile.positions.map((item) => {
                const isExpanded = Boolean(expandedPositions[item.id]);
                const projects = item.projects || [];
                const projectCount = projects.length;
                const projectCountLabel = `${projectCount} ${projectCount === 1 ? "Projekt" : "Projekte"}`;
                return (
                  <Card key={item.id} className="glass-card-soft rounded-xl shadow-none">
                    <div className="flex w-full items-center justify-between gap-3">
                      <div className="min-w-0 flex-1 cursor-pointer space-y-2" role="button" tabIndex={0} onClick={() => togglePosition(item.id)} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") togglePosition(item.id); }}>
                        <div className="flex flex-wrap items-center gap-2">
                          <Badge tone="sky">{item.company || "Unbekannt"}</Badge>
                          <Badge tone={projectCount ? "success" : "neutral"}>{projectCountLabel}</Badge>
                        </div>
                        <h3 className="text-lg font-semibold text-ink">{item.title || "Ohne Titel"}</h3>
                        <p className="text-sm text-muted">{formatPositionPeriod(item)}</p>
                      </div>
                      <div className="flex shrink-0 items-center gap-2">
                        <Button size="sm" variant="ghost" onClick={() => setPositionDialog({ open: true, draft: { ...item, start_date: normalizeMonthDate(item.start_date), end_date: normalizeMonthDate(item.end_date) } })}>Bearbeiten</Button>
                        <button aria-label="Station auf- oder zuklappen" type="button" onClick={() => togglePosition(item.id)} className="p-1">
                          <ChevronDown size={18} className={cn("text-muted transition-transform duration-200", isExpanded && "rotate-180")} />
                        </button>
                      </div>
                    </div>

                    {isExpanded ? (
                      <div className="mt-4 grid gap-3">
                        <div className="flex flex-wrap gap-2">
                          {item.employment_type ? (
                            <Badge tone="neutral">{EMPLOYMENT_TYPE_LABELS[item.employment_type] || item.employment_type}</Badge>
                          ) : null}
                          {item.industry ? <Badge tone="neutral">{item.industry}</Badge> : null}
                        </div>

                        {item.description ? <p className="text-sm text-muted">{item.description}</p> : null}
                        {item.tasks ? (
                          <div>
                            <p className="text-xs font-semibold uppercase tracking-[0.15em] text-muted">Aufgaben</p>
                            <p className="mt-1 text-sm text-muted">{item.tasks}</p>
                          </div>
                        ) : null}
                        {item.achievements ? (
                          <div>
                            <p className="text-xs font-semibold uppercase tracking-[0.15em] text-muted">Erfolge</p>
                            <p className="mt-1 text-sm text-teal">{item.achievements}</p>
                          </div>
                        ) : null}
                        {item.technologies ? (
                          <div>
                            <p className="text-xs font-semibold uppercase tracking-[0.15em] text-muted">Technologien</p>
                            <p className="mt-1 text-sm text-muted">{item.technologies}</p>
                          </div>
                        ) : null}

                        <div className="rounded-xl border border-white/[0.04] bg-white/[0.01] p-3">
                          <div className="flex items-center justify-between gap-3">
                            <p className="text-xs font-semibold uppercase tracking-[0.15em] text-muted">
                              Projekte ({projects.length})
                            </p>
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() => setProjectDialog({ open: true, positionId: item.id, draft: EMPTY_PROJECT })}
                            >
                              <Plus size={13} />
                              Projekt
                            </Button>
                          </div>

                          {projects.length ? (
                            <div className="mt-3 grid gap-2">
                              {projects.map((project, index) => (
                                <div key={project.id || `${item.id}-${index}`} className="rounded-lg border border-white/[0.04] bg-white/[0.015] p-3">
                                  <div className="flex flex-wrap items-center justify-between gap-2">
                                    <p className="text-sm font-semibold text-ink">{project.name || "Projekt"}</p>
                                    {project.role ? <Badge tone="sky">{project.role}</Badge> : null}
                                  </div>
                                  {(project.start_date || project.end_date || project.duration) ? <p className="mt-1 text-[12px] text-muted">{project.start_date || project.end_date ? `${project.start_date || "?"} – ${project.end_date || "heute"}` : ""}{project.duration && (project.start_date || project.end_date) ? ` (${project.duration})` : project.duration || ""}</p> : null}
                                  {project.description ? <p className="mt-2 text-[12px] text-muted">{project.description}</p> : null}
                                  <div className="mt-2 grid gap-1 text-[12px]">
                                    {project.situation ? <p className="text-muted"><strong>S:</strong> {project.situation}</p> : null}
                                    {project.task ? <p className="text-muted"><strong>T:</strong> {project.task}</p> : null}
                                    {project.action ? <p className="text-muted"><strong>A:</strong> {project.action}</p> : null}
                                    {project.result ? <p className="text-teal"><strong>R:</strong> {project.result}</p> : null}
                                  </div>
                                  {project.technologies ? <p className="mt-2 text-xs text-muted">Tech: {project.technologies}</p> : null}
                                  <div className="mt-2 flex gap-3 border-t border-white/[0.04] pt-2">
                                    <button type="button" className="text-[12px] text-muted hover:text-ink transition-colors" onClick={() => setProjectDialog({ open: true, positionId: item.id, draft: { ...project } })}>Bearbeiten</button>
                                    <button type="button" className="text-[12px] text-muted hover:text-coral transition-colors" onClick={() => deleteProject(item.id, project.id)}>
                                      <span className="inline-flex items-center gap-1"><Trash2 size={11} /> Löschen</span>
                                    </button>
                                  </div>
                                </div>
                              ))}
                            </div>
                          ) : (
                            <p className="mt-2 text-[12px] text-muted">Noch keine Projekte erfasst.</p>
                          )}
                        </div>
                      </div>
                    ) : null}
                  </Card>
                );
              }) : <EmptyState title="Noch keine Positionen" description="Berufserfahrung ist ein Kernbaustein des Profils." action={<Button onClick={() => setPositionDialog({ open: true, draft: EMPTY_POSITION })}><BriefcaseBusiness size={15} />Position erfassen</Button>} />}
            </div>
          </Card>

          <Card id="profil-ausbildung" className="rounded-2xl">
            <SectionHeading title="Ausbildung" description="Studium und Ausbildung." action={<Button onClick={() => setEducationDialog({ open: true, draft: EMPTY_EDUCATION })}><Plus size={15} />Ausbildung</Button>} />
            <div className="grid gap-4">
              {profile.education?.length ? profile.education.map((item) => (
                <Card key={item.id} className="glass-card-soft rounded-xl shadow-none">
                  <h3 className="text-lg font-semibold text-ink">{item.institution}</h3>
                  <p className="mt-2 text-sm text-muted">{[item.degree, item.field_of_study].filter(Boolean).join(" - ")}</p>
                  <div className="mt-4 flex flex-wrap gap-3">
                    <Button variant="ghost" onClick={() => setEducationDialog({ open: true, draft: { ...item, start_date: normalizeMonthDate(item.start_date), end_date: normalizeMonthDate(item.end_date) } })}>Bearbeiten</Button>
                    <Button
                      variant="ghost"
                      onClick={async () => {
                        if (!(await bestaetigen({ text: `Ausbildung "${item.institution}" wirklich löschen?` }))) return;
                        quickAction(() => deleteRequest(`/api/education/${item.id}`), "Ausbildung gelöscht", {
                          onSuccess: () =>
                            startTransition(() => {
                              setProfile((current) => {
                                if (!current) return current;
                                return {
                                  ...current,
                                  education: (current.education || []).filter((education) => education.id !== item.id),
                                };
                              });
                            }),
                        });
                      }}
                    >
                      <Trash2 size={15} />
                      Löschen
                    </Button>
                  </div>
                </Card>
              )) : <EmptyState title="Noch keine Ausbildung" description="Füge Ausbildung oder Studium hinzu." action={<Button onClick={() => setEducationDialog({ open: true, draft: EMPTY_EDUCATION })}><GraduationCap size={15} />Ausbildung erfassen</Button>} />}
            </div>
          </Card>

          <Card id="profil-skills" className="rounded-2xl">
            <SectionHeading title="Skills" description="Kompetenzen für Matching und Fit-Analyse." action={<Button onClick={() => setSkillDialog({ open: true, draft: buildSkillDraft(EMPTY_SKILL) })}><Plus size={15} />Skill</Button>} />
            <OffeneEinschaetzungenHinweis skills={profile.skills} />
            {/* v1.7.0-beta.14 (#571 Stufe 1): Live-Filter ueber Skill-Liste —
                hilfreich wenn man einen bestimmten Skill bearbeiten/loeschen will. */}
            {(profile.skills?.length || 0) > 6 && (
              <div className="mb-4 flex items-center gap-2">
                <input
                  type="text"
                  value={skillFilter}
                  onChange={(e) => setSkillFilter(e.target.value)}
                  placeholder="Skill suchen (Name oder Kategorie)..."
                  className="w-full max-w-sm rounded-lg border border-white/5 bg-white/[0.03] px-3 py-1.5 text-sm text-ink placeholder:text-muted focus:border-sky/40 focus:outline-none"
                  aria-label="Skill-Filter"
                />
                {skillFilter && (
                  <button
                    type="button"
                    onClick={() => setSkillFilter("")}
                    className="text-xs text-muted hover:text-ink underline"
                  >
                    zurücksetzen
                  </button>
                )}
              </div>
            )}
            {profile.skills?.length ? (() => {
              const filterQ = skillFilter.trim().toLowerCase();
              const filteredSkills = filterQ
                ? profile.skills.filter((s) =>
                    (s.name || "").toLowerCase().includes(filterQ)
                    || (s.category || "").toLowerCase().includes(filterQ)
                    || (SKILL_CATEGORY_LABELS[normalizeSkillCategory(s.category)] || "").toLowerCase().includes(filterQ)
                  )
                : profile.skills;
              if (filteredSkills.length === 0) {
                return (
                  <p className="py-6 text-center text-sm text-muted">
                    Kein Skill matcht „{skillFilter}". <button onClick={() => setSkillFilter("")} className="text-sky underline">Filter zurücksetzen</button>
                  </p>
                );
              }
              const groups = {};
              for (const skill of filteredSkills) {
                const cat = normalizeSkillCategory(skill.category);
                if (!groups[cat]) groups[cat] = [];
                groups[cat].push(skill);
              }
              return (
                <div className="grid gap-5">
                  {Object.entries(groups).map(([category, skills]) => (
                    <div key={category}>
                      <p className="mb-2.5 text-xs font-semibold uppercase tracking-[0.15em] text-muted">
                        {SKILL_CATEGORY_LABELS[category] || category}
                      </p>
                      <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-3">
                        {skills.map((item) => {
                          // beta.35 / User-Feedback:
                          // 1. Erfahrungsjahre korrekt aus start_year/end_year ableiten
                          //    (vorher: "seit 2008" obwohl von=2002, bis=2020)
                          // 2. level_current bevorzugt anzeigen (aktuelles Niveau ist
                          //    interessanter als Spitzen-Niveau, falls vorhanden)
                          const startYear = parseOptionalInt(item.start_year);
                          const endYear = parseOptionalInt(item.end_year);
                          const yearsExp = startYear
                            ? Math.max(0, (endYear ?? currentYear) - startYear)
                            : (parseOptionalInt(item.years_experience) ?? null);
                          const peakLevel = parseOptionalInt(item.level) ?? 0;
                          const currentLevel = parseOptionalInt(item.level_current);
                          const displayLevel = currentLevel !== null ? currentLevel : peakLevel;
                          const isResting = endYear !== null;
                          // Zeitraum-Text
                          let zeitraum;
                          if (startYear && endYear) {
                            zeitraum = `${startYear}–${endYear}`;
                          } else if (startYear) {
                            zeitraum = `seit ${startYear}`;
                          } else if (yearsExp !== null) {
                            zeitraum = `seit ${Math.max(1900, currentYear - yearsExp)}`;
                          } else {
                            zeitraum = null;
                          }
                          return (
                          <Card key={item.id} className={`glass-card-soft rounded-xl shadow-none ${isResting ? "opacity-80" : ""}`}>
                            <div className="flex items-center justify-between">
                              <Badge tone="sky">{SKILL_CATEGORY_LABELS[normalizeSkillCategory(item.category)]}</Badge>
                              <div
                                className="flex items-center gap-1"
                                title={
                                  currentLevel !== null
                                    ? `Aktuell ${currentLevel}/5 (Spitze ${peakLevel}/5)`
                                    : `Level ${peakLevel}/5`
                                }
                              >
                                {[1, 2, 3, 4, 5].map((dot) => (
                                  <button
                                    key={dot}
                                    type="button"
                                    className={`h-2.5 w-2.5 rounded-full transition-colors ${
                                      dot <= displayLevel
                                        ? isResting
                                          ? displayLevel <= 2 ? "bg-amber/70" : "bg-amber"
                                          : displayLevel <= 2 ? "bg-amber" : displayLevel <= 3 ? "bg-sky" : "bg-teal"
                                        : "bg-white/[0.08] hover:bg-white/[0.2]"
                                    }`}
                                    onClick={async () => {
                                      const newLevel = dot === peakLevel ? dot - 1 : dot;
                                      try {
                                        // #1379: wer die Stufe waehlt, hat sie eingeschaetzt
                                        await putJson(`/api/skill/${item.id}`, { ...item, level: newLevel, eingeschaetzt: 1 });
                                        setProfile((prev) => ({
                                          ...prev,
                                          skills: prev.skills.map((s) => s.id === item.id ? { ...s, level: newLevel, eingeschaetzt: 1 } : s),
                                        }));
                                        await refreshChrome({ quiet: true });
                                      } catch (error) {
                                        pushToast(`Level konnte nicht geändert werden: ${error.message}`, "danger");
                                      }
                                    }}
                                  />
                                ))}
                              </div>
                            </div>
                            <h3 className="mt-2 text-sm font-semibold text-ink">{item.name}</h3>
                            <StufeOffenMarke skill={item} onBestaetigen={async () => {
                              try {
                                await putJson(`/api/skill/${item.id}`, { eingeschaetzt: 1 });
                                setProfile((prev) => ({
                                  ...prev,
                                  skills: prev.skills.map((s) => s.id === item.id ? { ...s, eingeschaetzt: 1 } : s),
                                }));
                              } catch (error) {
                                pushToast(`Einschätzung nicht gespeichert: ${error.message}`, "danger");
                              }
                            }} />
                            <p className="mt-1 text-[12px] text-muted">
                              {yearsExp !== null && zeitraum
                                ? `${yearsExp} Jahre Erfahrung · ${zeitraum}`
                                : zeitraum || "Ohne Erfahrungsjahre"}
                              {isResting && currentLevel !== null && currentLevel < peakLevel ? (
                                <span className="ml-2 text-amber">
                                  · ruht (Spitze {peakLevel}/5)
                                </span>
                              ) : null}
                            </p>
                            <div className="mt-3 flex gap-2">
                              <Button size="sm" variant="ghost" onClick={() => setSkillDialog({ open: true, draft: buildSkillDraft(item) })}>Bearbeiten</Button>
                              <Button
                                size="sm"
                                variant="ghost"
                                onClick={async () => {
                                  if (!(await bestaetigen({ text: `Skill "${item.name}" wirklich löschen?` }))) return;
                                  quickAction(() => deleteRequest(`/api/skill/${item.id}`), "Skill gelöscht", {
                                    onSuccess: () =>
                                      startTransition(() => {
                                        setProfile((current) => {
                                          if (!current) return current;
                                          return {
                                            ...current,
                                            skills: (current.skills || []).filter((skill) => skill.id !== item.id),
                                          };
                                        });
                                      }),
                                  });
                                }}
                              >
                                <Trash2 size={13} />
                                Löschen
                              </Button>
                            </div>
                          </Card>
                          );
                        })}
                      </div>
                    </div>
                  ))}
                </div>
              );
            })() : <EmptyState title="Noch keine Skills" description="Lege Fach-, Tool- oder Soft-Skills an." action={<Button onClick={() => setSkillDialog({ open: true, draft: buildSkillDraft(EMPTY_SKILL) })}><Wrench size={15} />Skill erfassen</Button>} />}
          </Card>
        </div>

        <Card id="profil-dokumente" className="rounded-2xl">
          <SectionHeading
            title="Dokumente"
            description="Upload und Schnell-Import. Suche, Filter und Verwaltung findest du im Docs-Tab."
            action={(
              <div className="flex gap-2">
                <Button type="button" variant="secondary" onClick={() => copyPrompt("/profil_erweiterung")}>
                  <MitClaude>Profil ergänzen</MitClaude>
                </Button>
                <Button type="button" onClick={() => navigateTo("dokumente")}>
                  <FolderOpen size={15} />
                  Docs-Tab öffnen
                </Button>
              </div>
            )}
          />
          <div className="grid gap-4 xl:grid-cols-[minmax(0,1.2fr)_minmax(18rem,0.8fr)]">
            <Card className="glass-card-soft rounded-xl shadow-none">
              <div className="grid gap-4">
                <Field label="Dokumenttyp">
                  <SelectInput value={uploadForm.doc_type} onChange={(event) => setUploadForm((current) => ({ ...current, doc_type: event.target.value }))}>
                    <option value="sonstiges">Automatisch / Sonstiges</option>
                    <option value="lebenslauf">Lebenslauf</option>
                    <option value="anschreiben">Anschreiben</option>
                    <option value="zeugnis">Zeugnis</option>
                    <option value="zertifikat">Zertifikat</option>
                  </SelectInput>
                </Field>
                <div
                  className={cn(
                    "rounded-xl border-2 border-dashed border-white/15 bg-white/[0.02] p-5 transition",
                    dragDocumentsActive && "border-sky/60 bg-sky/10 ring-2 ring-sky/35"
                  )}
                  onDragOver={(event) => {
                    event.preventDefault();
                    event.stopPropagation();
                    setDragDocumentsActive(true);
                  }}
                  onDragEnter={(event) => {
                    event.preventDefault();
                    event.stopPropagation();
                    setDragDocumentsActive(true);
                  }}
                  onDragLeave={(event) => {
                    event.preventDefault();
                    event.stopPropagation();
                    if (event.currentTarget.contains(event.relatedTarget)) return;
                    setDragDocumentsActive(false);
                  }}
                  onDrop={async (event) => {
                    event.preventDefault();
                    event.stopPropagation();
                    setDragDocumentsActive(false);
                    const files = await extractDroppedFiles(event.dataTransfer);
                    await processDocumentFiles(files);
                  }}
                >
                  <p className="text-sm font-semibold text-ink">Dateien oder Ordner hier hineinziehen</p>
                  <p className="mt-1 text-xs text-muted">Mehrfach-Upload bleibt aktiv.</p>
                  <div className="mt-4 flex flex-wrap gap-2">
                    <Button type="button" variant="secondary" onClick={() => documentFileInputRef.current?.click()}>
                      <Upload size={15} />
                      Dateien auswählen
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      onClick={() => documentFolderInputRef.current?.click()}
                    >
                      Ordner auswählen
                    </Button>
                  </div>
                  <input
                    ref={documentFileInputRef}
                    className="hidden"
                    type="file"
                    multiple
                    accept=".pdf,.doc,.docx,.txt,.md,.csv,.json,.xml,.rtf,.msg,.eml"
                    onChange={async (event) => {
                      await processDocumentFiles(event.target.files);
                      event.target.value = "";
                    }}
                  />
                  <input
                    ref={documentFolderInputRef}
                    className="hidden"
                    type="file"
                    multiple
                    accept=".pdf,.doc,.docx,.txt,.md,.csv,.json,.xml,.rtf,.msg,.eml"
                    webkitdirectory=""
                    directory=""
                    onChange={async (event) => {
                      await processDocumentFiles(event.target.files);
                      event.target.value = "";
                    }}
                  />
                </div>
              </div>
            </Card>

            <Card className="glass-card-soft rounded-xl shadow-none">
              <p className="text-xs font-semibold uppercase tracking-[0.15em] text-muted">Dokumentenstatus</p>
              <div className="mt-3 grid grid-cols-2 gap-2">
                <div className="rounded-lg border border-white/[0.05] bg-white/[0.02] px-3 py-2.5">
                  <p className="text-xs uppercase tracking-[0.12em] text-muted">Gesamt</p>
                  <p className="mt-1 text-lg font-semibold text-ink">{documents.length}</p>
                </div>
                <div className="rounded-lg border border-teal/15 bg-teal/[0.06] px-3 py-2.5">
                  <p className="text-xs uppercase tracking-[0.12em] text-teal">Bearbeitet</p>
                  <p className="mt-1 text-lg font-semibold text-teal">{processedDocumentCount}</p>
                </div>
                <div className="rounded-lg border border-amber/15 bg-amber/[0.06] px-3 py-2.5">
                  <p className="text-xs uppercase tracking-[0.12em] text-amber">Offen</p>
                  <p className="mt-1 text-lg font-semibold text-amber">{pendingDocumentCount}</p>
                </div>
                <div className="rounded-lg border border-white/[0.05] bg-white/[0.02] px-3 py-2.5">
                  <p className="text-xs uppercase tracking-[0.12em] text-muted">Letzte Aktivität</p>
                  <p className="mt-1 text-[12px] font-medium text-ink/90">{latestDocumentLabel}</p>
                </div>
              </div>

              <div className="mt-4 rounded-lg border border-white/[0.05] bg-white/[0.02] p-3">
                <p className="text-xs font-semibold uppercase tracking-[0.12em] text-muted">Dokumenttypen</p>
                <div className="mt-2 flex flex-wrap gap-2">
                  {topDocumentTypes.length ? (
                    topDocumentTypes.map(([type, count]) => (
                      <Badge key={type} tone="neutral">{type} ({count})</Badge>
                    ))
                  ) : (
                    <span className="text-[12px] text-muted">Noch keine Dokumente vorhanden.</span>
                  )}
                </div>
              </div>

              <Button type="button" className="mt-4 w-full" onClick={() => navigateTo("dokumente")}>
                <FolderOpen size={15} />
                Alle Dokumente anzeigen ({documents.length})
              </Button>
            </Card>
          </div>
        </Card>

        <Card className="rounded-2xl">
          <SectionHeading
            title={`Extraktions-Verlauf (${extractions.length})`}
            description="Typ, Status und erkannte Bereiche pro Lauf."
          />
          {extractions.length ? (
            <div className="overflow-hidden rounded-xl border border-white/[0.05]">
              {extractions.slice(0, 10).map((entry, index) => {
                const statusMeta = EXTRACTION_STATUS_META[entry.status] || {
                  label: entry.status || "Unbekannt",
                  tone: "neutral",
                };
                const isExpanded = expandedExtractionId === entry.id;
                const fieldCount = countExtractedFields(entry.extracted_fields);
                const conflictCount = Array.isArray(entry.conflicts) ? entry.conflicts.length : 0;
                const extractedFieldKeys = Object.keys(entry.extracted_fields || {});
                const appliedEntries = Object.entries(entry.applied_fields || {});
                const appliedSummary = appliedEntries.map(([key, value]) => {
                  if (Array.isArray(value)) return `${key}: ${value.length}`;
                  if (value && typeof value === "object") return `${key}: ${Object.keys(value).length}`;
                  return `${key}: ${value ?? 0}`;
                }).join(" | ");
                const summaryParts = [extractedFieldKeys.length ? extractedFieldKeys.join(", ") : `${fieldCount} Bereiche extrahiert`];
                if (appliedSummary) summaryParts.push(`→ ${appliedSummary}`);
                if (conflictCount) summaryParts.push(`${conflictCount} Konflikte`);
                return (
                  <div
                    key={entry.id}
                    className={cn(
                      "px-4 py-3 transition-colors",
                      isExpanded ? "bg-white/[0.03]" : "hover:bg-white/[0.02]",
                      index < Math.min(extractions.length, 10) - 1 && "border-b border-white/[0.05]"
                    )}
                  >
                    <div
                      role="button"
                      tabIndex={0}
                      className="cursor-pointer rounded-lg outline-none transition focus-visible:ring-2 focus-visible:ring-teal/35 focus-visible:ring-offset-2 focus-visible:ring-offset-shell"
                      onClick={() => setExpandedExtractionId((current) => (current === entry.id ? "" : entry.id))}
                      onKeyDown={(event) => {
                        if (event.key === "Enter" || event.key === " ") {
                          event.preventDefault();
                          setExpandedExtractionId((current) => (current === entry.id ? "" : entry.id));
                        }
                      }}
                    >
                      <div className="flex items-center gap-3">
                        <div className="min-w-0 flex-1">
                          <p className="text-[15px] font-semibold text-ink">
                            {entry.extraction_type || entry.filename || "auto"}
                          </p>
                          <p className="mt-1 text-[12px] text-muted">{formatDateTime(entry.created_at)}</p>
                        </div>
                        <div className="flex items-center gap-2">
                          <Badge tone={statusMeta.tone}>{statusMeta.label}</Badge>
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={async (event) => {
                              event.stopPropagation();
                              if (!(await bestaetigen({ text: "Diesen Historieneintrag wirklich löschen?" }))) return;
                              quickAction(
                                () => deleteRequest(`/api/extraction-history/${entry.id}`),
                                "Historieneintrag gelöscht",
                                { localRefresh: true, syncChrome: true }
                              );
                            }}
                          >
                            <Trash2 size={14} />
                            Löschen
                          </Button>
                        </div>
                        <ChevronDown
                          size={20}
                          className={cn("shrink-0 text-muted transition-transform duration-200", isExpanded && "rotate-180")}
                        />
                      </div>
                      <p className="mt-2 text-[13px] text-muted">{summaryParts.join(", ")}</p>
                    </div>

                    <div
                      className={cn(
                        "grid transition-all duration-300 ease-out",
                        isExpanded ? "mt-3 grid-rows-[1fr] opacity-100" : "mt-0 grid-rows-[0fr] opacity-0"
                      )}
                    >
                      <div className="overflow-hidden">
                        <div className="space-y-3 rounded-xl border border-white/[0.05] bg-white/[0.02] p-3">
                          {extractedFieldKeys.map((fieldKey) => {
                            const fieldData = entry.extracted_fields[fieldKey];
                            const appliedCount = entry.applied_fields?.[fieldKey];
                            return (
                              <div key={fieldKey} className="rounded-lg border border-white/[0.04] bg-white/[0.02] p-2.5">
                                <div className="flex items-center gap-2">
                                  <p className="text-xs font-semibold text-teal">{fieldKey}</p>
                                  {appliedCount != null && <Badge tone="success">{typeof appliedCount === "number" ? `${appliedCount} übernommen` : "übernommen"}</Badge>}
                                </div>
                                <div className="mt-1.5 text-[12px] text-ink/80">
                                  {Array.isArray(fieldData) ? (
                                    <div className="flex flex-wrap gap-1.5">
                                      {fieldData.slice(0, 12).map((item, i) => (
                                        <span key={i} className="inline-block rounded-md border border-white/[0.06] bg-white/[0.04] px-2 py-0.5 text-xs">
                                          {typeof item === "string" ? item : item?.name || item?.title || item?.institution || JSON.stringify(item).slice(0, 40)}
                                        </span>
                                      ))}
                                      {fieldData.length > 12 && <span className="text-xs text-muted">+{fieldData.length - 12} weitere</span>}
                                    </div>
                                  ) : fieldData && typeof fieldData === "object" ? (
                                    <div className="grid gap-1 sm:grid-cols-2">
                                      {Object.entries(fieldData).map(([k, v]) => (
                                        <div key={k} className="flex gap-1.5">
                                          <span className="shrink-0 text-xs text-muted">{k}:</span>
                                          <span className="text-xs text-ink/80 truncate">{String(v ?? "–")}</span>
                                        </div>
                                      ))}
                                    </div>
                                  ) : (
                                    <p className="text-xs text-ink/70">{String(fieldData ?? "–")}</p>
                                  )}
                                </div>
                              </div>
                            );
                          })}
                          {conflictCount > 0 && (
                            <div className="rounded-lg border border-coral/15 bg-coral/[0.04] p-2.5">
                              <p className="text-xs font-semibold text-coral">Konflikte ({conflictCount})</p>
                              <p className="mt-1 text-[12px] text-ink/70">
                                {(entry.conflicts || []).slice(0, 5).map((item) => (typeof item === "string" ? item : item?.field || item?.key || "Konflikt")).join(", ")}
                              </p>
                            </div>
                          )}
                          <div className="flex items-center gap-3 text-xs text-muted">
                            <span>ID: {entry.id || "n/a"}</span>
                            <span>Dokument: {entry.document_id || "n/a"}</span>
                            <span>Abgeschlossen: {entry.completed_at ? formatDateTime(entry.completed_at) : "Noch offen"}</span>
                          </div>
                        </div>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          ) : (
            <EmptyState
              title="Keine Extraktionshistorie"
              description="Sobald Dokumente analysiert werden, erscheinen die Einträge hier."
            />
          )}
        </Card>
        </>)}
      </div>
      </div>{/* end grid layout */}

      <Modal
        open={positionDialog.open}
        title={positionDialog.draft.id ? "Position bearbeiten" : "Neue Position"}
        onClose={() => setPositionDialog({ open: false, draft: EMPTY_POSITION })}
        footer={<div className="flex items-center justify-between gap-3">{positionDialog.draft.id ? (<Button variant="danger" onClick={async () => { if (!(await bestaetigen({ text: "Position wirklich löschen? Alle zugehörigen Projekte werden ebenfalls gelöscht." }))) return; quickAction(() => deleteRequest(`/api/position/${positionDialog.draft.id}`), "Position gelöscht", { onSuccess: () => { setPositionDialog({ open: false, draft: EMPTY_POSITION }); startTransition(() => { setProfile((c) => c ? { ...c, positions: (c.positions || []).filter((p) => p.id !== positionDialog.draft.id) } : c); }); } }); }}><Trash2 size={15} /> Löschen</Button>) : <span />}<div className="flex gap-3"><Button variant="ghost" onClick={() => setPositionDialog({ open: false, draft: EMPTY_POSITION })}>Abbrechen</Button><Button onClick={() => saveItem("position", positionDialog)}>Speichern</Button></div></div>}
      >
        <div className="grid gap-4 md:grid-cols-2">
          <Field label="Firma">
            <TextInput value={positionDialog.draft.company || ""} onChange={(event) => setPositionDialog((current) => ({ ...current, draft: { ...current.draft, company: event.target.value } }))} />
          </Field>
          <Field label="Titel">
            <TextInput value={positionDialog.draft.title || ""} onChange={(event) => setPositionDialog((current) => ({ ...current, draft: { ...current.draft, title: event.target.value } }))} />
          </Field>
          <Field label="Standort">
            <TextInput value={positionDialog.draft.location || ""} onChange={(event) => setPositionDialog((current) => ({ ...current, draft: { ...current.draft, location: event.target.value } }))} />
          </Field>
          <Field label="Branche">
            <TextInput value={positionDialog.draft.industry || ""} onChange={(event) => setPositionDialog((current) => ({ ...current, draft: { ...current.draft, industry: event.target.value } }))} />
          </Field>
          <Field label="Von">
            <TextInput type="month" value={positionDialog.draft.start_date || ""} onChange={(event) => setPositionDialog((current) => ({ ...current, draft: { ...current.draft, start_date: event.target.value } }))} />
          </Field>
          <Field label="Bis">
            <TextInput
              type="month"
              value={positionDialog.draft.end_date || ""}
              disabled={Boolean(positionDialog.draft.is_current)}
              onChange={(event) => setPositionDialog((current) => ({ ...current, draft: { ...current.draft, end_date: event.target.value } }))}
            />
          </Field>
          <Field label="Anstellungsart">
            <SelectInput value={positionDialog.draft.employment_type || "festanstellung"} onChange={(event) => setPositionDialog((current) => ({ ...current, draft: { ...current.draft, employment_type: event.target.value } }))}>
              <option value="festanstellung">Festanstellung</option>
              <option value="freelance">Freelance</option>
              <option value="teilzeit">Teilzeit</option>
              <option value="praktikum">Praktikum</option>
              <option value="werkstudent">Werkstudent</option>
              <option value="ehrenamt">Ehrenamt</option>
              <option value="elternzeit">Elternzeit</option>
              <option value="pflegezeit">Pflegezeit</option>
              <option value="weiterbildung">Weiterbildung</option>
              <option value="auszeit">Auszeit</option>
              {positionDialog.draft.employment_type && !EMPLOYMENT_TYPE_LABELS[positionDialog.draft.employment_type] ? (
                <option value={positionDialog.draft.employment_type}>{positionDialog.draft.employment_type}</option>
              ) : null}
            </SelectInput>
          </Field>
          <label className="mt-8 inline-flex items-center gap-2 text-sm text-ink">
            <CheckboxInput checked={Boolean(positionDialog.draft.is_current)} onChange={(event) => setPositionDialog((current) => ({ ...current, draft: { ...current.draft, is_current: event.target.checked, end_date: event.target.checked ? "" : current.draft.end_date } }))} />
            Aktuelle Position
          </label>
        </div>
        <div className="mt-4 grid gap-4">
          <Field label="Beschreibung">
            <TextArea rows={2} value={positionDialog.draft.description || ""} onChange={(event) => setPositionDialog((current) => ({ ...current, draft: { ...current.draft, description: event.target.value } }))} />
          </Field>
          <Field label="Aufgaben">
            <TextArea rows={3} value={positionDialog.draft.tasks || ""} onChange={(event) => setPositionDialog((current) => ({ ...current, draft: { ...current.draft, tasks: event.target.value } }))} />
          </Field>
          <Field label="Erfolge / Achievements">
            <TextArea rows={2} value={positionDialog.draft.achievements || ""} onChange={(event) => setPositionDialog((current) => ({ ...current, draft: { ...current.draft, achievements: event.target.value } }))} />
          </Field>
          <Field label="Technologien">
            <TextInput value={positionDialog.draft.technologies || ""} onChange={(event) => setPositionDialog((current) => ({ ...current, draft: { ...current.draft, technologies: event.target.value } }))} />
          </Field>
        </div>
      </Modal>

      <Modal
        open={projectDialog.open}
        title={projectDialog.draft?.id ? "Projekt bearbeiten (STAR-Methode)" : "Projekt hinzufügen (STAR-Methode)"}
        onClose={() => setProjectDialog({ open: false, positionId: "", draft: EMPTY_PROJECT })}
        footer={<div className="flex justify-end gap-3"><Button variant="ghost" onClick={() => setProjectDialog({ open: false, positionId: "", draft: EMPTY_PROJECT })}>Abbrechen</Button><Button onClick={saveProject}>Speichern</Button></div>}
      >
        <div className="grid gap-4">
          <div className="grid gap-4 md:grid-cols-2">
            <Field label="Projektname">
              <TextInput value={projectDialog.draft.name || ""} onChange={(event) => setProjectDialog((current) => ({ ...current, draft: { ...current.draft, name: event.target.value } }))} />
            </Field>
            <Field label="Rolle">
              <TextInput value={projectDialog.draft.role || ""} onChange={(event) => setProjectDialog((current) => ({ ...current, draft: { ...current.draft, role: event.target.value } }))} />
            </Field>
            <Field label="Dauer">
              <TextInput value={projectDialog.draft.duration || ""} onChange={(event) => setProjectDialog((current) => ({ ...current, draft: { ...current.draft, duration: event.target.value } }))} />
            </Field>
            <Field label="Technologien">
              <TextInput value={projectDialog.draft.technologies || ""} onChange={(event) => setProjectDialog((current) => ({ ...current, draft: { ...current.draft, technologies: event.target.value } }))} />
            </Field>
            <Field label="Projektbeginn">
              <TextInput type="month" value={projectDialog.draft.start_date || ""} onChange={(event) => setProjectDialog((current) => ({ ...current, draft: { ...current.draft, start_date: event.target.value } }))} />
            </Field>
            <Field label="Projektende">
              <TextInput type="month" value={projectDialog.draft.end_date || ""} onChange={(event) => setProjectDialog((current) => ({ ...current, draft: { ...current.draft, end_date: event.target.value } }))} />
            </Field>
          </div>
          <Field label="Beschreibung">
            <TextArea rows={2} value={projectDialog.draft.description || ""} onChange={(event) => setProjectDialog((current) => ({ ...current, draft: { ...current.draft, description: event.target.value } }))} />
          </Field>
          <p className="text-xs font-semibold uppercase tracking-[0.15em] text-teal">STAR-Methode</p>
          <Field label="S - Situation">
            <TextArea rows={2} value={projectDialog.draft.situation || ""} onChange={(event) => setProjectDialog((current) => ({ ...current, draft: { ...current.draft, situation: event.target.value } }))} />
          </Field>
          <Field label="T - Task / Aufgabe">
            <TextArea rows={2} value={projectDialog.draft.task || ""} onChange={(event) => setProjectDialog((current) => ({ ...current, draft: { ...current.draft, task: event.target.value } }))} />
          </Field>
          <Field label="A - Action / Vorgehen">
            <TextArea rows={2} value={projectDialog.draft.action || ""} onChange={(event) => setProjectDialog((current) => ({ ...current, draft: { ...current.draft, action: event.target.value } }))} />
          </Field>
          <Field label="R - Result / Ergebnis">
            <TextArea rows={2} value={projectDialog.draft.result || ""} onChange={(event) => setProjectDialog((current) => ({ ...current, draft: { ...current.draft, result: event.target.value } }))} />
          </Field>
        </div>
      </Modal>

      <Modal
        open={educationDialog.open}
        title={educationDialog.draft.id ? "Ausbildung bearbeiten" : "Ausbildung hinzufügen"}
        onClose={() => setEducationDialog({ open: false, draft: EMPTY_EDUCATION })}
        footer={<div className="flex justify-end gap-3"><Button variant="ghost" onClick={() => setEducationDialog({ open: false, draft: EMPTY_EDUCATION })}>Abbrechen</Button><Button onClick={() => saveItem("education", educationDialog)}>Speichern</Button></div>}
      >
        <div className="grid gap-4 md:grid-cols-2">
          {[
            ["institution", "Institution"],
            ["degree", "Abschluss"],
            ["field_of_study", "Fachrichtung"],
            ["start_date", "Startdatum"],
            ["end_date", "Enddatum"],
          ].map(([key, label]) => (
            <Field key={key} label={label}>
              <TextInput value={educationDialog.draft[key] || ""} onChange={(event) => setEducationDialog((current) => ({ ...current, draft: { ...current.draft, [key]: event.target.value } }))} />
            </Field>
          ))}
        </div>
      </Modal>

      <Modal
        open={skillDialog.open}
        title={skillDialog.draft.id ? "Skill bearbeiten" : "Skill hinzufügen"}
        onClose={() => setSkillDialog({ open: false, draft: EMPTY_SKILL })}
        footer={(() => {
          const allSkills = profile?.skills || [];
          const curIdx = skillDialog.draft.id ? allSkills.findIndex((s) => s.id === skillDialog.draft.id) : -1;
          const hasPrev = curIdx > 0;
          const hasNext = curIdx >= 0 && curIdx < allSkills.length - 1;
          return (
            <div className="flex items-center justify-between gap-3">
              <div className="flex gap-1">
                {skillDialog.draft.id && allSkills.length > 1 ? (
                  <>
                    <Button aria-label="Vorheriger Skill" variant="ghost" disabled={!hasPrev} onClick={() => setSkillDialog({ open: true, draft: buildSkillDraft(allSkills[curIdx - 1]) })}><ChevronLeft size={16} /></Button>
                    <span className="flex items-center text-xs text-muted tabular-nums">{curIdx + 1}/{allSkills.length}</span>
                    <Button aria-label="Nächster Skill" variant="ghost" disabled={!hasNext} onClick={() => setSkillDialog({ open: true, draft: buildSkillDraft(allSkills[curIdx + 1]) })}><ChevronRight size={16} /></Button>
                  </>
                ) : null}
              </div>
              <div className="flex gap-3">
                <Button variant="ghost" onClick={() => setSkillDialog({ open: false, draft: EMPTY_SKILL })}>Abbrechen</Button>
                <Button variant="ghost" onClick={() => saveItem("skill", skillDialog, { keepOpen: true })}>Speichern &amp; weiter</Button>
                <Button onClick={() => saveItem("skill", skillDialog)}>Speichern</Button>
              </div>
            </div>
          );
        })()}
      >
        <div className="grid gap-4 md:grid-cols-2">
          <Field label="Name">
            <TextInput value={skillDialog.draft.name} onChange={(event) => setSkillDialog((current) => ({ ...current, draft: { ...current.draft, name: event.target.value } }))} />
          </Field>
          <Field label="Kategorie">
            <SelectInput value={skillDialog.draft.category} onChange={(event) => setSkillDialog((current) => ({ ...current, draft: { ...current.draft, category: event.target.value } }))}>
              <option value="fachlich">Fachlich</option>
              <option value="tool">Tool</option>
              <option value="methodisch">Methodisch</option>
              <option value="soft_skill">Soft Skill</option>
              <option value="sprache">Sprache</option>
            </SelectInput>
          </Field>
          <Field label="Spitzen-Niveau (zum Zeitpunkt der Erfahrung)">
            {/* beta.32 / User-Feedback: Punkte statt Zahl, damit klar wird
                dass 5 Punkte = bestes Niveau (analog zur Listen-Ansicht). */}
            {(() => {
              const value = Math.max(1, Math.min(5, Number(skillDialog.draft.level) || 3));
              const setLevel = (n) => setSkillDialog((c) => ({ ...c, draft: { ...c.draft, level: n } }));
              return (
                <div className="flex items-center gap-3">
                  <div className="flex gap-1.5">
                    {[1, 2, 3, 4, 5].map((n) => (
                      <button
                        key={n}
                        type="button"
                        aria-label={`Level ${n} von 5`}
                        onClick={() => setLevel(n)}
                        className={cn(
                          "h-5 w-5 rounded-full border transition-all",
                          n <= value
                            ? "bg-sky border-sky"
                            : "bg-transparent border-muted/30 hover:border-muted/60"
                        )}
                      />
                    ))}
                  </div>
                  <span className="text-xs text-muted">
                    {value === 1 ? "Grundkenntnisse" :
                     value === 2 ? "Erweiterte Grundkenntnisse" :
                     value === 3 ? "Solide Praxiserfahrung" :
                     value === 4 ? "Fortgeschritten" : "Experte"}
                  </span>
                </div>
              );
            })()}
          </Field>
          <Field label="Jahre Erfahrung">
            <TextInput
              type="number"
              min="0"
              value={skillDialog.draft.years_experience}
              onChange={(event) => {
                const years = parseOptionalInt(event.target.value);
                const sinceYear = years === null ? "" : Math.min(currentYear, Math.max(1900, currentYear - Math.max(0, years)));
                setSkillDialog((current) => ({
                  ...current,
                  draft: {
                    ...current.draft,
                    years_experience: event.target.value,
                    since_year: sinceYear,
                  },
                }));
              }}
            />
          </Field>
          <Field label="Von (Jahr)">
            <TextInput
              type="number"
              min="1900"
              max={String(currentYear)}
              value={skillDialog.draft.since_year}
              onChange={(event) => {
                const sinceYear = parseOptionalInt(event.target.value);
                const years = sinceYear === null ? "" : Math.max(0, currentYear - Math.min(currentYear, Math.max(1900, sinceYear)));
                setSkillDialog((current) => ({
                  ...current,
                  draft: {
                    ...current.draft,
                    since_year: event.target.value,
                    years_experience: skillDialog.draft.end_year
                      ? Math.max(0, parseOptionalInt(skillDialog.draft.end_year) - sinceYear)
                      : years,
                  },
                }));
              }}
            />
          </Field>
          <Field label="Bis (Jahr) — leer = laufend">
            <TextInput
              type="number"
              min="1900"
              max={String(currentYear)}
              placeholder="(laufend)"
              value={skillDialog.draft.end_year}
              onChange={(event) => {
                setSkillDialog((current) => ({
                  ...current,
                  draft: { ...current.draft, end_year: event.target.value },
                }));
              }}
            />
          </Field>
          {skillDialog.draft.end_year ? (
            <Field label="Aktuell verfügbares Niveau">
              {/* beta.32: Punkte mit "leerem" Default = wie Spitze */}
              {(() => {
                const peak = Math.max(1, Math.min(5, Number(skillDialog.draft.level) || 3));
                const raw = skillDialog.draft.level_current;
                const isEmpty = raw === "" || raw === null || raw === undefined;
                const value = isEmpty ? peak : Math.max(1, Math.min(5, Number(raw) || peak));
                const setCurrent = (n) => setSkillDialog((c) => ({
                  ...c, draft: { ...c.draft, level_current: n }
                }));
                return (
                  <>
                    <div className="flex items-center gap-3">
                      <div className="flex gap-1.5">
                        {[1, 2, 3, 4, 5].map((n) => (
                          <button
                            key={n}
                            type="button"
                            aria-label={`Aktuelles Level ${n} von 5`}
                            onClick={() => setCurrent(n)}
                            className={cn(
                              "h-5 w-5 rounded-full border transition-all",
                              n <= value
                                ? (isEmpty ? "bg-sky/40 border-sky/40" : "bg-amber border-amber")
                                : "bg-transparent border-muted/30 hover:border-muted/60"
                            )}
                          />
                        ))}
                      </div>
                      <span className="text-xs text-muted">
                        {isEmpty ? `(= Spitzen-Niveau ${peak})` :
                         value === 1 ? "Grundkenntnisse" :
                         value === 2 ? "Erweiterte Grundkenntnisse" :
                         value === 3 ? "Solide Praxiserfahrung" :
                         value === 4 ? "Fortgeschritten" : "Experte"}
                      </span>
                      {!isEmpty && (
                        <button
                          type="button"
                          className="text-xs text-muted hover:text-muted underline"
                          onClick={() => setCurrent("")}
                        >
                          zurücksetzen
                        </button>
                      )}
                    </div>
                    <p className="mt-1 text-xs text-muted">
                      Wenn der Skill ruht: das aktuell noch abrufbare Niveau (Prinzip-
                      Verständnis bleibt, Tiefe verfällt). Leer = identisch mit Spitzen-Niveau.
                    </p>
                  </>
                );
              })()}
            </Field>
          ) : null}
          {skillDialog.draft.end_year ? (
            <div className="md:col-span-2">
              <span className="inline-flex items-center gap-1.5 rounded-md bg-amber/10 border border-amber/30 px-2 py-1 text-xs text-amber">
                Skill ruht seit {skillDialog.draft.end_year}
                {skillDialog.draft.since_year ? ` (aktiv ${skillDialog.draft.since_year}–${skillDialog.draft.end_year})` : ""}
              </span>
            </div>
          ) : skillDialog.draft.since_year ? (
            <div className="md:col-span-2">
              <span className="inline-flex items-center gap-1.5 rounded-md bg-teal/10 border border-teal/30 px-2 py-1 text-xs text-teal">
                Aktiv seit {skillDialog.draft.since_year}
              </span>
            </div>
          ) : null}
        </div>
      </Modal>

      <Modal
        open={folderDialogOpen}
        title="Ordner importieren"
        description="Gib einen lokalen Ordnerpfad an, um bestehende Unterlagen zu importieren."
        onClose={() => setFolderDialogOpen(false)}
        footer={<div className="flex justify-end gap-3"><Button variant="ghost" onClick={() => setFolderDialogOpen(false)}>Abbrechen</Button><Button onClick={importFolder}>Import starten</Button></div>}
      >
        <Field label="Ordnerpfad">
          <TextInput value={folderPath} onChange={(event) => setFolderPath(event.target.value)} placeholder="C:\\Users\\...\\Bewerbungen" />
        </Field>
      </Modal>

      <Modal
        open={extractionDialog.open}
        title={`Extraktion prüfen${extractionDialog.document?.filename ? `: ${extractionDialog.document.filename}` : ""}`}
        description="Hier bearbeitest du bereits erkannte Felder, bevor sie ins Profil übernommen werden. Für Claude nutze den Analyse-Prompt."
        onClose={() =>
          setExtractionDialog({
            open: false,
            loading: false,
            saving: false,
            document: null,
            extraction: null,
            draftText: "{}",
          })
        }
        footer={
          <div className="flex w-full flex-wrap items-center justify-between gap-3">
            {extractionDialog.document ? (
              <Button
                variant="secondary"
                onClick={() => copyDocumentAnalysisPrompt(extractionDialog.document)}
              >
                <MitClaude>Analyse</MitClaude>
              </Button>
            ) : <span />}
            <Button
              variant="ghost"
              onClick={() =>
                setExtractionDialog({
                  open: false,
                  loading: false,
                  saving: false,
                  document: null,
                  extraction: null,
                  draftText: "{}",
                })
              }
            >
              Schließen
            </Button>
            <Button
              onClick={saveExtractionCorrections}
              disabled={extractionDialog.loading || extractionDialog.saving || !extractionDialog.extraction}
            >
              {extractionDialog.saving ? "Speichere..." : "Korrekturen ins Profil übernehmen"}
            </Button>
          </div>
        }
      >
        {extractionDialog.loading ? (
          <p className="text-sm text-muted">Extraktion wird geladen...</p>
        ) : extractionDialog.extraction ? (
          <div className="grid gap-4">
            <div className="grid gap-3 md:grid-cols-3">
              <Field label="Status">
                <TextInput value={extractionDialog.extraction.status || ""} readOnly />
              </Field>
              <Field label="Typ">
                <TextInput value={extractionDialog.extraction.extraction_type || ""} readOnly />
              </Field>
              <Field label="Zeitpunkt">
                <TextInput value={formatDateTime(extractionDialog.extraction.created_at)} readOnly />
              </Field>
            </div>
            <Field label="Extrahierte Felder (JSON)">
              <TextArea
                rows={16}
                value={extractionDialog.draftText}
                onChange={(event) =>
                  setExtractionDialog((current) => ({ ...current, draftText: event.target.value }))
                }
              />
            </Field>
            <p className="text-xs text-muted">
              Direkt übernehmen lassen sich Korrekturen an den persönlichen Daten und an den Kompetenzen.
            </p>
          </div>
        ) : (
          <p className="text-sm text-muted">
            Für dieses Dokument liegt noch keine interne Extraktion vor. Nutze den Analyse-Prompt, wenn Claude genau diese Datei auswerten soll.
          </p>
        )}
      </Modal>
    </div>
  );
}

