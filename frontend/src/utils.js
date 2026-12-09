import { lokalesDatum } from "./lib/lokaleZeit.js";
import { ansichtAusKennung } from "./lib/firmen.js";
import { LISTEN_SPRUENGE } from "./lib/wege.js";
import { EREIGNIS_TEXT, lesbar } from "./lib/anzeige.js";
import { einstellungZielLesen } from "./lib/werkzeugpakete.js";
export const PAGE_IDS = [
  "dashboard",
  "profil",
  "suche",     // G69 (#1087): Suche & Bewertung
  "dokumente",
  "stellen",
  "bewerbungen",
  "kontakte",  // v1.7.0-beta.21: war in PAGE_IDS vergessen — fuehrte zum
                // 2-Klick-Bug (1. Klick setzte hash, hashchange-Listener
                // verwarf 'kontakte' als unbekannt, fiel auf dashboard
                // zurueck; erst 2. Klick blieb stabil)
  "aufgaben",  // v1.7.13 (#846): exakt derselbe Fehler wie 'kontakte' —
                // beim Anlegen des Aufgaben-Tabs (#814/#815) vergessen.
                // Guard-Test test_frontend_page_ids_846.py haelt TAB_CONFIG
                // und PAGE_IDS jetzt mechanisch synchron.
  "kalender",
  "statistiken",
  "einstellungen",
];

// v1.8 (#896): 'entwurf' und 'warte_auf_rueckmeldung' entfernt — beide
// kennt die Backend-Whitelist (tools/bewerbungen.py VALID_STATUSES) nicht
// mehr; 'warte_auf_rueckmeldung' wurde serverseitig still auf
// 'eingangsbestaetigung' gemappt, 'entwurf' abgelehnt. Guard-Test:
// tests/test_frontend_paritaet_896.py.
export const STATUS_OPTIONS = [
  { value: "in_vorbereitung", label: "In Vorbereitung" },
  { value: "beworben", label: "Beworben" },
  { value: "eingangsbestaetigung", label: "Eingangsbestätigung" },
  { value: "interview", label: "Interview" },
  { value: "zweitgespraech", label: "Zweitgespräch" },
  { value: "interview_abgeschlossen", label: "Interview abgeschlossen" },
  { value: "angebot", label: "Angebot" },
  { value: "angenommen", label: "Angenommen" },
  { value: "abgelehnt", label: "Abgelehnt" },
  { value: "zurueckgezogen", label: "Zurückgezogen" },
  { value: "abgelaufen", label: "Abgelaufen" },
  { value: "arbeitgeber_ausgefallen", label: "Arbeitgeber ausgefallen" },
];

export function cn(...parts) {
  return parts.filter(Boolean).join(" ");
}

// H31 (#1087 G13): ein Link aus Claude traegt die Kennung hinter dem
// Reiter (`#bewerbungen/<id>`, `#stellen/<hash>`).
export function parseHashZiel(hash = window.location.hash) {
  const raw = String(hash || "").replace(/^#/, "").trim();
  const [teil, ...rest] = raw.split("/");
  const page = PAGE_IDS.includes(teil) ? teil : "dashboard";
  const kennung = page === teil && rest.length ? decodeURIComponent(rest.join("/")) : "";
  return { page, kennung };
}

// Aus der Kennung wird derselbe Sprung wie aus einem Klick im Dashboard.
export function sprungAusHash(ziel) {
  if (!ziel?.kennung) return null;
  if (ziel.page === "bewerbungen") return { applicationId: ziel.kennung };
  // #1171 (G85): wie `#bewerbungen/<id>` die Timeline oeffnet, oeffnet `#stellen/<hash>` die Stelle selbst — der Link aus
  // Claude fuehrt „direkt zur Stelle“, nicht nur in die Liste.
  if (ziel.page === "stellen") {
    // #1367 P6: `#stellen/neueste` und `#stellen/ungeprueft` sind Listen, keine Stelle.
    const liste = Object.hasOwn(LISTEN_SPRUENGE, ziel.kennung) ? LISTEN_SPRUENGE[ziel.kennung] : null;
    if (liste) return { ...liste().intent };
    return { jobHash: ziel.kennung, oeffnen: true };
  }
  // #1177 (G88): Dokument, Termin und Profil-Abschnitt hatten keinen Sprung mit Kennung — ein Link aus Claude
  // (`#dokumente/<id>`) endete auf dem Dashboard. Die Namen der Absichten sind die aus `lib/wege.js` (`zuDokument`, `zuTermin`).
  if (ziel.page === "dokumente") return { dokumentId: ziel.kennung };
  if (ziel.page === "kalender") return { terminId: ziel.kennung };
  // #1262: `#aufgaben/<id>` oeffnet die Aufgabe (die Seite liest `intent.aufgabeId`)
  if (ziel.page === "aufgaben") return { aufgabeId: ziel.kennung };
  if (ziel.page === "profil") return { abschnitt: ziel.kennung };
  // #1080: `#kontakte/fi_…` (Firmen-Eintrag) und `#kontakte/firma:Name` führen in die Firmen-Ansicht
  if (ziel.page === "kontakte") return ansichtAusKennung(ziel.kennung);
  // #1457 (H51): `#einstellungen/claude?paket=bewerben` oeffnet den Reiter und hebt das Paket hervor. Ein Link schaltet
  // nie selbst; er traegt nur `ausLink`, damit die Karte vor jeder Aenderung fragt.
  if (ziel.page === "einstellungen") return einstellungZielLesen(ziel.kennung);
  return null;
}

export function parsePageFromHash() {
  return parseHashZiel().page;
}

export function formatDate(value) {
  if (!value) return "Keine Angabe";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return new Intl.DateTimeFormat("de-DE", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  }).format(date);
}

export function formatDateTime(value) {
  if (!value) return "Keine Angabe";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return new Intl.DateTimeFormat("de-DE", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

export function formatCurrency(value, suffix = "EUR") {
  if (value === null || value === undefined || value === "") return "Keine Angabe";
  const number = Number(value);
  if (Number.isNaN(number)) return String(value);
  return new Intl.NumberFormat("de-DE", {
    maximumFractionDigits: 0,
  }).format(number) + ` ${suffix}`;
}

export function splitKeywords(rawText) {
  return (rawText || "")
    .split(/[\n,;]+/)
    .map((item) => item.trim())
    .filter(Boolean);
}

export function joinKeywords(items) {
  return (items || []).join("\n");
}

export function statusTone(status) {
  switch (status) {
    case "in_vorbereitung":
      return "violet";
    case "angebot":
    case "angenommen":
      return "success";
    case "zweitgespraech":
      return "success";
    case "interview_abgeschlossen":
      return "teal";
    case "interview":
    case "eingangsbestaetigung":
      return "sky";
    case "warte_auf_rueckmeldung":
      return "amber";
    case "abgelehnt":
    case "zurueckgezogen":
      return "danger";
    case "abgelaufen":
      return "neutral";
    case "beworben":
      return "amber";
    case "bearbeitet":
      return "neutral";
    default:
      return "neutral";
  }
}

export function priorityTone(priority) {
  switch (priority) {
    case "hoch":
      return "danger";
    case "mittel":
      return "amber";
    default:
      return "sky";
  }
}

export function readinessTone(tone) {
  switch (tone) {
    case "green":
      return "success";
    case "yellow":
      return "amber";
    case "red":
      return "danger";
    default:
      return "sky";
  }
}

export function docTypeLabel(docType) {
  const labels = {
    lebenslauf: "Lebenslauf",
    lebenslauf_vorlage: "Lebenslauf (Vorlage)",
    anschreiben: "Anschreiben",
    anschreiben_vorlage: "Anschreiben (Vorlage)",
    zeugnis: "Zeugnis",
    zertifikat: "Zertifikat",
    sonstiges: "Sonstiges",
  };
  return labels[docType] || docType || "Unbekannt";
}

export function isTemplateDoc(doc) {
  const type = doc?.doc_type || "";
  return type.endsWith("_vorlage");
}

export function statusLabel(status) {
  const found = STATUS_OPTIONS.find((opt) => opt.value === status);
  if (found) return found.label;
  // #1344: Eintraege des Verlaufs (Notiz, Dokument, Mail ...) und Unbekanntes
  // lesbar — ein Schluessel mit Unterstrich sah aus wie ein Fehler.
  if (!status) return "Unbekannt";
  return EREIGNIS_TEXT[status] || lesbar(status);
}

export function normalizeMonthDate(value) {
  if (!value) return "";
  const str = String(value).trim();
  // Already YYYY-MM format
  if (/^\d{4}-\d{2}$/.test(str)) return str;
  // YYYY-MM-DD → YYYY-MM
  if (/^\d{4}-\d{2}-\d{2}/.test(str)) return str.slice(0, 7);
  // MM/YYYY → YYYY-MM
  const slashMatch = str.match(/^(\d{1,2})\/(\d{4})$/);
  if (slashMatch) return `${slashMatch[2]}-${slashMatch[1].padStart(2, "0")}`;
  // DD.MM.YYYY → YYYY-MM
  const dotMatch = str.match(/^(\d{1,2})\.(\d{1,2})\.(\d{4})$/);
  if (dotMatch) return `${dotMatch[3]}-${dotMatch[2].padStart(2, "0")}`;
  // Just a year like "2016"
  if (/^\d{4}$/.test(str)) return `${str}-01`;
  return str;
}

export function employmentTypeLabel(type) {
  const labels = {
    festanstellung: "Festanstellung",
    freelance: "Freelance",
    teilzeit: "Teilzeit",
    vollzeit: "Vollzeit",
    praktikant: "Praktikum",
  };
  return labels[type] || type || "Keine Angabe";
}

export async function copyToClipboard(text) {
  await navigator.clipboard.writeText(text);
}

const EMAIL_ADDRESS_RE = /[\w.+-]+@[\w-]+(?:\.[\w-]+)+/;

export function extractEmailAddress(raw) {
  if (!raw) return "";
  const m = String(raw).match(EMAIL_ADDRESS_RE);
  return m ? m[0] : "";
}

export function buildMailto({ to = "", subject = "", body = "", cc = "", bcc = "" } = {}) {
  const address = extractEmailAddress(to);
  if (!address) return "";
  const params = [];
  if (subject) params.push(`subject=${encodeURIComponent(subject)}`);
  if (body) params.push(`body=${encodeURIComponent(body)}`);
  if (cc) params.push(`cc=${encodeURIComponent(extractEmailAddress(cc) || cc)}`);
  if (bcc) params.push(`bcc=${encodeURIComponent(extractEmailAddress(bcc) || bcc)}`);
  const query = params.length ? `?${params.join("&")}` : "";
  return `mailto:${address}${query}`;
}

export function buildReplyMailto(rawFromOrTo, originalSubject) {
  const address = extractEmailAddress(rawFromOrTo);
  if (!address) return "";
  const clean = (originalSubject || "").trim();
  const subject = clean && !/^(AW|RE):/i.test(clean) ? `AW: ${clean}` : clean || "AW:";
  return buildMailto({ to: address, subject });
}

export function resolveLegacyAction(actionTarget = "") {
  if (!actionTarget) return null;
  if (actionTarget.includes("showPage('profil')")) {
    if (actionTarget.includes("showPositionForm")) return { page: "profil", composer: "position" };
    if (actionTarget.includes("showSkillForm")) return { page: "profil", composer: "skill" };
    if (actionTarget.includes("showEducationForm")) return { page: "profil", composer: "education" };
    return { page: "profil" };
  }
  if (actionTarget.includes("showPage('bewerbungen')")) return { page: "bewerbungen" };
  if (actionTarget.includes("showPage('stellen')")) return { page: "stellen" };
  if (actionTarget.includes("showPage('einstellungen')")) return { page: "einstellungen" };
  if (actionTarget.includes("wizardDocUpload")) return { page: "profil", composer: "document" };
  return null;
}

export function dueState(isoDate) {
  if (!isoDate) return false;
  // v1.7.146 (#1140): das lokale Datum, nicht das UTC-Datum.
  return isoDate <= lokalesDatum();
}

export function textExcerpt(value, max = 180) {
  const clean = (value || "").replace(/\s+/g, " ").trim();
  if (clean.length <= max) return clean;
  return `${clean.slice(0, max).trim()}...`;
}

function canonicalizeText(value) {
  return String(value || "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[.,;:!?]+/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

const SKILL_HEADER_PHRASES = new Set([
  "kompetenzen",
  "und kompetenzen",
  "kenntnisse und kompetenzen",
  "fahigkeiten und kompetenzen",
  "personliche fahigkeiten und kompetenzen",
  "skills",
]);

export function sanitizeSkillName(value) {
  const cleaned = String(value || "").replace(/\s+/g, " ").trim();
  if (!cleaned) return "";
  if (SKILL_HEADER_PHRASES.has(canonicalizeText(cleaned))) return "";
  return cleaned;
}

export function getKnownProfileFacts(profile) {
  if (!profile) return [];

  const facts = [];
  const positions = profile.positions || [];
  const education = profile.education || [];
  const documents = profile.documents || [];
  const activePosition = positions.find((item) => item.is_current) || positions[0];
  const location = [profile.city, profile.country].filter(Boolean).join(", ");
  const analyzedDocumentCount = documents.filter(
    (item) => item.extraction_status && item.extraction_status !== "nicht_extrahiert"
  ).length;

  if (profile.name) facts.push(`Name: ${profile.name}`);
  if (profile.email) facts.push(`E-Mail: ${profile.email}`);
  if (profile.phone) facts.push(`Telefon: ${profile.phone}`);
  if (location) facts.push(`Standort: ${location}`);
  if (profile.summary) facts.push("Ein Kurzprofil ist bereits vorhanden.");
  if (activePosition?.title || activePosition?.company) {
    facts.push(
      `Beruflicher Fokus: ${activePosition.title || "Rolle"}${activePosition.company ? ` bei ${activePosition.company}` : ""}.`
    );
  }
  if (positions.length) facts.push(`${positions.length} berufliche Station(en) sind bereits hinterlegt.`);
  if (education.length) facts.push(`${education.length} Ausbildungsstation(en) sind vorhanden.`);
  if (documents.length) facts.push(`${documents.length} Dokument(e) liegen bereits im Profil.`);
  if (analyzedDocumentCount > 0) {
    facts.push(
      analyzedDocumentCount === 1
        ? "1 Dokument wurde bereits automatisiert ausgewertet."
        : `${analyzedDocumentCount} Dokument(e) wurden bereits automatisiert ausgewertet.`
    );
  }
  if (profile.suggested_job_titles?.length) {
    facts.push(
      `Vorgeschlagene Jobtitel: ${profile.suggested_job_titles.slice(0, 3).map((item) => item.title).join(", ")}.`
    );
  }

  return facts;
}

export function firstIncompleteStepIndex(steps) {
  const index = (steps || []).findIndex((step) => !step.done);
  return index === -1 ? Math.max((steps || []).length - 1, 0) : index;
}

