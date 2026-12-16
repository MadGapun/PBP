import { sichereAdresse } from "@/lib/webAdresse";
import { bestaetigen } from "@/lib/bestaetigung";
import { uploadMeldung } from "@/lib/mailErkannt";
import { lokalesDatum } from "@/lib/lokaleZeit";
import { Briefcase, Calendar, CalendarClock, Check, Copy, Download, ExternalLink, FileText, GraduationCap, Link2, Mail, MessageSquareReply, Pencil, PenLine, Plus, Search, Send, Trash2, Upload, Video, Workflow, X } from "lucide-react";
import { startTransition, useDeferredValue, useEffect, useEffectEvent, useRef, useState } from "react";
import { Archive } from "lucide-react";

import { api, apiUrl, deleteRequest, postJson, putJson } from "@/api";
import { useApp } from "@/app-context";
import FirmaLink from "@/components/FirmaLink";
import {
  Badge,
  Button,
  Card,
  DatumFeld,
  EmptyState,
  Field,
  LinkButton,
  LoadingPanel,
  MetricCard,
  Modal,
  PageHeader,
  SectionHeading,
  SelectInput,
  TextArea,
  TextInput,
} from "@/components/ui";
import {
  STATUS_OPTIONS,
  buildMailto,
  buildReplyMailto,
  cn,
  docTypeLabel,
  formatCurrency,
  formatDate,
  formatDateTime,
  statusLabel,
  statusTone,
  textExcerpt,
} from "@/utils";
import { jobLinkInfo } from "@/lib/jobLink";
import { punkteText, scoreText } from "@/lib/score";
import { ANSTELLUNGSFORM_TEXT, STELLENART_FILTER_OPTIONEN, anstellungsformMarke, passtZurStellenart } from "@/lib/stellenAngaben";
import { werkzeugAufruf } from "@/lib/promptAufloesung";
import AdaptiveHintBanner from "@/components/AdaptiveHintBanner";
import MitClaude from "@/components/MitClaude";
import { KONTAKTROLLEN, bewerbungsartText, kontaktrolleText, klartext, nachfassArt, quelleText } from "@/lib/anzeige";
import { VORSCHAU_ZEILEN, alleAufgabenText } from "@/lib/arbeitsliste";
import OnboardingHintBanner from "@/components/OnboardingHintBanner";
import VideoVerweis from "@/components/VideoVerweis";
import InlineJobDetailModal from "@/components/InlineJobDetailModal";
import { SPRUNG_WORT, zuKontakt } from "@/lib/wege";
import Sprungleiste from "@/components/Sprungleiste";
import WegLeiste from "@/components/WegLeiste";
import ListenUebersicht from "@/components/ListenUebersicht";
import { bewerbungLeiste } from "@/lib/wegleiste";
import ZuerstProfil, { ZUERST_PROFIL_STATUS } from "@/components/ZuerstProfil";
import { BEWERBUNG_ANLEGEN, BEWERBUNG_FELDER, BEWORBEN_AM_LABEL, VORGABE_STATUS, angelegtMeldung, bewerbungNutzlast, brauchtBewerbungsdatum, datumRueckfrage, dublettenHinweis, heuteIso } from "@/lib/bewerbungFormular";

const EMPTY_APPLICATION = {
  title: "",
  company: "",
  url: "",
  // G58 (#1087 C6): Vorgabe "Ich will mich bewerben" wie im Stellen-Tab.
  status: VORGABE_STATUS,
  applied_at: "",
  notes: "",
};
const ARCHIVE_STATUSES = ["abgelehnt", "zurueckgezogen", "abgelaufen", "arbeitgeber_ausgefallen"];
const INTERVIEW_STATUSES = ["interview", "zweitgespraech", "interview_abgeschlossen"];

// #673: Anzeige-Labels fuer Recherche-Kategorien (research_notes-Tabelle)
const RESEARCH_LABELS = {
  firmenrecherche: "Firmenrecherche",
  skillgap: "Skill-Gap",
  gehalt: "Gehalt",
  markt: "Markt-Trends",
  fit: "Fit-Analyse",
  interview: "Gesprächsvorbereitung",
  allgemein: "Allgemein",
};

function EmailUploadButton({ pushToast, onImported }) {
  const fileRef = useRef(null);
  const [uploading, setUploading] = useState(false);

  const handleUpload = async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true);
    try {
      const formData = new FormData();
      formData.append("file", file);
      const data = await api("/api/emails/upload", { method: "POST", body: formData });
      const matchInfo = data.match?.application
        ? ` → ${data.match.application.company} (${Math.round(data.match.confidence * 100)}%)`
        : " (nicht zugeordnet)";
      const statusInfo = data.detected_status?.status ? ` | Status: ${statusLabel(data.detected_status.status)}` : "";
      const meetingInfo = data.meetings?.length ? ` | ${data.meetings.length} Termin(e)` : "";
      const docInfo = data.imported_documents ? ` | ${data.imported_documents} Dokument(e)` : "";
      pushToast(`E-Mail importiert${matchInfo}${statusInfo}${meetingInfo}${docInfo}`, "success");
      // #1494: Datum ohne erkennbare Uhrzeit — sagen statt still weglassen.
      if (data.termin_hinweis) pushToast(data.termin_hinweis, "warning");
      onImported?.();
    } catch (err) {
      pushToast(`Upload fehlgeschlagen: ${err.message}`, "danger");
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  return (
    <>
      <input ref={fileRef} type="file" accept=".msg,.eml" className="hidden" onChange={handleUpload} />
      <Button size="sm" variant="ghost" onClick={() => fileRef.current?.click()} disabled={uploading}>
        <Mail size={14} className="mr-1" />
        {uploading ? "Importiere..." : "E-Mail importieren"}
      </Button>
    </>
  );
}

export default function ApplicationsPage() {
  const { chrome, reloadKey, refreshChrome, pushToast, navigateTo, intent, clearIntent, copyPrompt, geloeschtMitRueckweg } = useApp();
  const [loading, setLoading] = useState(true);
  const [applications, setApplications] = useState([]);
  const [followUps, setFollowUps] = useState([]);
  const [upcomingMeetings, setUpcomingMeetings] = useState([]);
  const [zombieApps, setZombieApps] = useState([]);  // #485
  const [specialFilter, setSpecialFilter] = useState(null);  // #483/#484/#485
  const [applicationMeta, setApplicationMeta] = useState({ total: 0, filteredTotal: 0, archivedCount: 0 });
  const [filters, setFilters] = useState({
    query: "",
    status: "",
    fromDate: "",
    toDate: "",
    stellenart: "",
    showArchived: false,
  });
  const [sortMode, setSortMode] = useState("neueste"); // neueste | status | firma
  const [createDialog, setCreateDialog] = useState({ open: false, draft: EMPTY_APPLICATION });
  const [timelineDialog, setTimelineDialog] = useState({ open: false, entry: null });
  // #1177 (G88): in welchem Abschnitt der Timeline der Dialog aufgeht (Treffer „Termin“ der Suche); `nr` ist je Oeffnen neu
  const [timelineAbschnitt, setTimelineAbschnitt] = useState({ kennung: "", nr: 0 });
  // #1171 Baustein 3/4: woher der Mensch kam (fuer den Rueckweg) und wer an der Bewerbung haengt (fuer die Weg-Leiste)
  const [timelineVon, setTimelineVon] = useState(null);
  const [timelineKontakte, setTimelineKontakte] = useState([]);
  // v1.7.0-beta.31 (#595): Inline-Stellen-Detail wenn aus Bewerbung verlinkt
  // #1212: mit der Bewerbung, aus der der Dialog aufgeht - die Weg-Leiste der Stelle fuehrt dorthin zurueck
  const [jobDetail, setJobDetail] = useState(null);      // { hash, bewerbungId }
  const timelineInhaltRef = useRef(null);
  const [acceptanceDialog, setAcceptanceDialog] = useState({ open: false, application: null, final_salary: "", description: "", start_date: "" });
  const [newNoteText, setNewNoteText] = useState("");
  const [editingNoteId, setEditingNoteId] = useState(null);
  const [editingNoteText, setEditingNoteText] = useState("");
  // v1.7.0-beta.60 (#631): Inline-Edit fuer Status-Wechsel-Datum
  const [editingDateEventId, setEditingDateEventId] = useState(null);
  const [editingDateValue, setEditingDateValue] = useState("");
  const [docSearchQuery, setDocSearchQuery] = useState("");
  const [replyingToId, setReplyingToId] = useState(null);
  const [replyText, setReplyText] = useState("");
  const [documents, setDocuments] = useState([]);
  const [timelineStatusDraft, setTimelineStatusDraft] = useState(EMPTY_APPLICATION.status);
  const [timelineMeetings, setTimelineMeetings] = useState([]);
  const [timelineEmails, setTimelineEmails] = useState([]);
  // #666 (D19): Tasks/Todos pro Bewerbung
  const [timelineTasks, setTimelineTasks] = useState([]);
  // #824 (D31): Interview-Reflexionen im Bewerbungs-Detail pflegbar —
  // vorher gab es das Feature nur als MCP-Tool, und genau deshalb hatten
  // die juengsten Interviews keine Nachbereitung.
  const [timelineReflexionen, setTimelineReflexionen] = useState([]);
  const [reflexionForm, setReflexionForm] = useState(null);
  const [newTaskTitle, setNewTaskTitle] = useState("");
  const [newTaskDue, setNewTaskDue] = useState("");  // #683: Erledigt-bis-Datum
  const [researchDraft, setResearchDraft] = useState("");
  const [researchSaving, setResearchSaving] = useState(false);

  const deferredQuery = useDeferredValue(filters.query);
  const includeArchivedDataset = filters.showArchived || ARCHIVE_STATUSES.includes(filters.status);

  const loadPage = useEffectEvent(async () => {
    try {
      const [applicationData, followUpData, meetingsData, zombieData] = await Promise.all([
        api(`/api/applications?limit=500&include_archived=${includeArchivedDataset ? "true" : "false"}`),
        api("/api/follow-ups"),
        api("/api/meetings").catch(() => ({ meetings: [] })),  // #495
        api("/api/applications/zombies").catch(() => ({ zombies: [] })),  // #485
      ]);
      startTransition(() => {
        setApplications(applicationData?.applications || []);
        setApplicationMeta({
          total: Number(applicationData?.total || 0),
          filteredTotal: Number(applicationData?.filtered_total || 0),
          archivedCount: Number(applicationData?.archived_count || 0),
        });
        setFollowUps(followUpData?.follow_ups || []);
        setUpcomingMeetings(meetingsData?.meetings || []);
        setZombieApps(zombieData?.zombies || []);
        setLoading(false);
      });
    } catch (error) {
      pushToast(`Bewerbungen konnten nicht geladen werden: ${error.message}`, "danger");
      startTransition(() => setLoading(false));
    }
  });

  // #1171 (G85): welche Bewerbung gerade in der Timeline offen ist ("" = keine). Das Auffrischen nach einem Nachladen
  // (Claude hat geschrieben) liest das nach seiner Antwort, nicht aus dem Stand beim Start.
  const timelineAppRef = useRef("");
  useEffect(() => {
    timelineAppRef.current = timelineDialog.open ? (timelineDialog.entry?.application?.id || "") : "";
  }, [timelineDialog]);
  const offeneTimelineAuffrischen = useEffectEvent(() => {
    const appId = timelineDialog.open ? timelineDialog.entry?.application?.id : "";
    if (appId) timelineAuffrischen(appId);
  });

  useEffect(() => {
    setLoading(true);
    loadPage();
    offeneTimelineAuffrischen();
  }, [reloadKey, includeArchivedDataset]);

  // #665 (D18): Follow-up direkt aus der "Offene Aktionen"-Liste abhaken,
  // ohne Umweg ueber Claude oder die Timeline.
  async function completeFollowUp(followUpId, event) {
    if (event) event.stopPropagation();
    try {
      await postJson(`/api/follow-ups/${followUpId}/complete`, {});
      pushToast("Nachfassung als erledigt markiert.", "success");
      loadPage();
    } catch (error) {
      pushToast(`Konnte nicht abhaken: ${error.message}`, "danger");
    }
  }

  // #483/#484/#485: Dashboard-TODOs uebergeben ein `filter`-Intent, das wir
  // auf die lokalen Filter / Special-Filter abbilden. Bisher gesetzte Filter
  // werden ueberschrieben, damit die Zahl mit dem Dashboard-Hinweis passt.
  useEffect(() => {
    if (!intent || intent.page !== "bewerbungen") return;
    if (intent.filter === "interview") {
      setFilters({ query: "", status: "interview", fromDate: "", toDate: "", stellenart: "", showArchived: false });
      setSpecialFilter(null);
      clearIntent();
    } else if (intent.filter === "followups_due") {
      setFilters({ query: "", status: "", fromDate: "", toDate: "", stellenart: "", showArchived: false });
      setSpecialFilter("followups_due");
      clearIntent();
    } else if (intent.filter === "zombies") {
      setFilters({ query: "", status: "", fromDate: "", toDate: "", stellenart: "", showArchived: false });
      setSpecialFilter("zombies");
      clearIntent();
    } else if (intent.applicationId || intent.highlight) {
      // #815 (D35): Sprung aus dem Aufgaben-Bereich direkt in die Timeline.
      // G57 (#1087 D6): Kalender, Dokumente und Elwosa senden jetzt
      // ebenfalls `applicationId`; `highlight` bleibt als Alias, damit ein
      // vergessener Aufrufer nicht wieder oben in der Liste landet.
      openTimeline({ id: intent.applicationId || intent.highlight }, { abschnitt: intent.abschnitt, von: intent.von });
      clearIntent();
    }
  }, [intent, clearIntent]);

  async function updateStatus(applicationId, status, options = {}) {
    try {
      const antwort = await putJson(`/api/applications/${applicationId}/status`, { status });
      setApplications((current) =>
        current.map((app) => (app.id === applicationId ? { ...app, status } : app))
      );
      if (options.reloadTimeline) {
        await reloadTimeline(applicationId);
      }
      await refreshChrome({ quiet: true, forceReload: true });
      // G67 (#1087 D8): das Auswahlfeld speichert sofort — der Toast
      // bietet den Rueckweg an und sagt, wenn die Bewerbung dabei ins
      // Archiv gewandert ist.
      const rueckweg = antwort?.rueckweg;
      // #1094: sagen, was der Wechsel sonst noch getan hat
      const folgen = [];
      const lc = antwort?.lifecycle || {};
      if (lc.applied_at) folgen.push(`Bewerbungsdatum ${formatDate(lc.applied_at)} eingetragen.`);
      if (lc.stelle_aussortiert) folgen.push("Stelle aus der aktiven Liste genommen.");
      if (status === "beworben" && lc.new_followup?.scheduled_date) {
        folgen.push(`Erinnerung zum Nachfassen am ${formatDate(lc.new_followup.scheduled_date)}.`);
      }
      const meldung = (rueckweg?.archiviert
        ? `Status: ${statusLabel(status)} — die Bewerbung ist jetzt im Archiv.`
        : `Status: ${statusLabel(status)}.`) + (folgen.length ? ` ${folgen.join(" ")}` : "");
      pushToast(meldung, "success", rueckweg ? {
        duration: 9000,
        dedupe: false,
        action: {
          label: "Rückgängig",
          onClick: async () => {
            try {
              await postJson(`/api/applications/${applicationId}/status/rueckgaengig`, { rueckweg });
              setApplications((current) =>
                current.map((app) => (app.id === applicationId ? { ...app, status: rueckweg.vorher } : app))
              );
              setTimelineStatusDraft?.(rueckweg.vorher);
              if (options.reloadTimeline) await reloadTimeline(applicationId);
              await refreshChrome({ quiet: true, forceReload: true });
              pushToast(`Zurückgesetzt auf ${statusLabel(rueckweg.vorher)}.`, "success");
            } catch (err) {
              pushToast(`Zurücksetzen hat nicht geklappt: ${err.message}`, "danger");
            }
          },
        },
      } : {});
      // #455 / v1.5.7: Bei Zusage Abschluss-Dialog automatisch oeffnen
      if (status === "angenommen") {
        const app = applications.find((a) => a.id === applicationId)
          || timelineDialog.entry?.application
          || { id: applicationId };
        setAcceptanceDialog({
          open: true,
          application: app,
          final_salary: app.final_salary || "",
          description: "",
          start_date: lokalesDatum(),
        });
      }
    } catch (error) {
      if (options.rollbackStatus) {
        setTimelineStatusDraft(options.rollbackStatus);
      }
      pushToast(`Status konnte nicht aktualisiert werden: ${error.message}`, "danger");
    }
  }

  async function confirmAcceptance() {
    const app = acceptanceDialog.application;
    if (!app?.id) {
      setAcceptanceDialog({ open: false, application: null, final_salary: "", description: "", start_date: "" });
      return;
    }
    try {
      if (acceptanceDialog.final_salary && acceptanceDialog.final_salary !== (app.final_salary || "")) {
        await putJson(`/api/applications/${app.id}`, { final_salary: acceptanceDialog.final_salary });
      }
      await postJson(`/api/applications/${app.id}/adopt-position`, {
        start_date: acceptanceDialog.start_date || undefined,
        description: acceptanceDialog.description || undefined,
      });
      pushToast("Position ins Profil übernommen und Gehalt gespeichert.", "success");
      await refreshChrome({ quiet: true, forceReload: true });
    } catch (error) {
      pushToast(`Konnte Abschluss nicht speichern: ${error.message}`, "danger");
    } finally {
      setAcceptanceDialog({ open: false, application: null, final_salary: "", description: "", start_date: "" });
    }
  }

  async function saveApplication(force = false, datumBestaetigt = false) {
    try {
      const erg = await postJson("/api/applications",
        { ...bewerbungNutzlast(createDialog.draft), force: force === true, datum_bestaetigt: datumBestaetigt === true });
      setCreateDialog({ open: false, draft: EMPTY_APPLICATION });
      await refreshChrome();
      pushToast(angelegtMeldung(erg), "success");
    } catch (error) {
      // #1339: ein unplausibles Datum wird nachgefragt, nicht still gespeichert
      const frage = datumRueckfrage(error);
      if (frage) {
        if (await bestaetigen({ titel: "Bewerbungsdatum prüfen", text: frage, ja: "Datum stimmt", gefahr: false })) {
          await saveApplication(force, true);
        }
        return;
      }
      // #1094: eine vermutete Dublette wird genannt, nicht still angelegt
      const hinweis = dublettenHinweis(error);
      if (hinweis) {
        pushToast(hinweis, "amber", {
          duration: 15000,
          action: { label: "Trotzdem anlegen", onClick: () => saveApplication(true, datumBestaetigt) },
        });
        return;
      }
      pushToast(`Bewerbung konnte nicht angelegt werden: ${error.message}`, "danger");
    }
  }

  // G16 (#706, v1.7.6): Interview-Vorbereitung direkt aus der Bewerbung —
  // holt die vorbefuellte Anleitung (Stelle+Firma) und legt sie in die
  // Zwischenablage; der User fuegt sie in Claude Desktop ein.
  async function interviewVorbereitungKopieren(application) {
    try {
      const params = new URLSearchParams({
        stelle: application?.title || "",
        firma: application?.company || "",
        // #1417 T3: die Kennung, damit Claude genau diese Bewerbung liest
        bewerbung_id: application?.id || "",
      });
      const resolved = await api(`/api/workflow-prompt/interview_vorbereitung?${params}`);
      // G72 (#1087 E4): kopiert wird ueber copyPrompt — scheitert die
      // Zwischenablage, steht der Text im Fenster zum Selbstkopieren.
      await copyPrompt(resolved?.prompt || "", {
        erfolg: `Interview-Vorbereitung für „${application?.title || "die Stelle"}“ kopiert — jetzt in Claude Desktop einfügen (Strg+V).`,
      });
    } catch (err) {
      pushToast(`Anleitung konnte nicht geladen werden: ${err.message}`, "danger");
    }
  }

  // #1419 B1.2: das Uebungsgespraech aus der Bewerbung - dasselbe Muster wie
  // die Interview-Vorbereitung darueber. Die Kennung sorgt dafuer, dass
  // Claude genau diese Bewerbung liest und nicht erst nachfragt.
  async function uebungsgespraechKopieren(application) {
    try {
      const params = new URLSearchParams({
        stelle: application?.title || "",
        firma: application?.company || "",
        bewerbung_id: application?.id || "",
      });
      const resolved = await api(`/api/workflow-prompt/interview_simulation?${params}`);
      await copyPrompt(resolved?.prompt || "", {
        erfolg: `Übungsgespräch für „${application?.title || "die Stelle"}“ kopiert — jetzt in Claude Desktop einfügen (Strg+V).`,
      });
    } catch (err) {
      pushToast(`Anleitung konnte nicht geladen werden: ${err.message}`, "danger");
    }
  }

  // D43 (#981, v1.7.32): dasselbe Muster wie G16 daruber, fuer die
  // Unterlagen. `bewerbung_schreiben` hatte bis v1.7.31 keine Parameter
  // — deshalb gab es hier keinen Knopf, obwohl der Weg seit #706 steht.
  // `nur` entscheidet, ob Lebenslauf oder Anschreiben entsteht; die
  // bewerbung_id sorgt dafuer, dass der Prompt die BESTEHENDE Bewerbung
  // ergaenzt statt eine zweite anzulegen.
  async function unterlagenKopieren(application, nur) {
    const bezeichnung = nur === "lebenslauf" ? "Lebenslauf" : "Anschreiben";
    try {
      const params = new URLSearchParams({
        stelle: application?.title || "",
        firma: application?.company || "",
        job_hash: application?.job_hash || "",
        bewerbung_id: application?.id || "",
        nur,
      });
      const resolved = await api(`/api/workflow-prompt/bewerbung_schreiben?${params}`);
      await copyPrompt(resolved?.prompt || "", {
        erfolg: `Anleitung für den ${bezeichnung} kopiert — jetzt in Claude Desktop einfügen (Strg+V).`,
      });
    } catch (err) {
      pushToast(`Anleitung konnte nicht geladen werden: ${err.message}`, "danger");
    }
  }

  // Alles, was die Timeline zeigt, in einem Aufruf (oeffnen und auffrischen holen dasselbe).
  function holeTimelineDaten(appId) {
    return Promise.all([
      api(`/api/application/${appId}/timeline`),
      api("/api/documents"),
      api(`/api/applications/${appId}/meetings`).catch(() => ({ meetings: [] })),
      api(`/api/applications/${appId}/emails`).catch(() => ({ emails: [] })),
      api(`/api/applications/${appId}/tasks`).catch(() => []),  // #666 D19
      api(`/api/applications/${appId}/reflexionen`).catch(() => ({ reflexionen: [] })),  // #824 D31
      api(`/api/applications/${appId}/contacts`).catch(() => ({ contacts: [] })),  // #1171: Weg-Leiste
    ]);
  }

  // #1171 (G85): schreibt Claude, waehrend die Timeline offen ist (Notiz, Nachfassung, Termin, Mail), muss das dort
  // ankommen — ohne Schliessen und Oeffnen. Angefasst werden nur die angezeigten Daten, nie die Eingaben des Menschen
  // (Notiz-Entwurf, Aufgabe, Reflexion) und nicht die Leseposition.
  async function timelineAuffrischen(appId) {
    try {
      const [timeline, docs, meetings, emails, tasks, reflexionen, kontakte] = await holeTimelineDaten(appId);
      // Wurde die Timeline inzwischen geschlossen oder zeigt sie eine andere Bewerbung, wird nichts ueberschrieben.
      if (timelineAppRef.current !== appId) return;
      setTimelineDialog((aktuell) => ({ ...aktuell, entry: timeline }));
      setTimelineStatusDraft(timeline?.application?.status || EMPTY_APPLICATION.status);
      setDocuments(docs?.documents || []);
      setTimelineMeetings(meetings?.meetings || []);
      setTimelineEmails(emails?.emails || []);
      setTimelineTasks(Array.isArray(tasks) ? tasks : []);
      setTimelineReflexionen(reflexionen?.reflexionen || []);
      setTimelineKontakte(kontakte?.contacts || []);
    } catch { /* bleibt beim alten Stand */ }
  }

  async function openTimeline(application, optionen = {}) {
    try {
      const [timeline, docs, meetings, emails, tasks, reflexionen, kontakte] = await holeTimelineDaten(application.id);
      setTimelineAbschnitt({ kennung: optionen.abschnitt || "", nr: Date.now() });
      setTimelineVon(optionen.von || null);
      setTimelineKontakte(kontakte?.contacts || []);
      setTimelineDialog({ open: true, entry: timeline });
      setTimelineStatusDraft(timeline?.application?.status || EMPTY_APPLICATION.status);
      setDocuments(docs?.documents || []);
      setTimelineMeetings(meetings?.meetings || []);
      setTimelineEmails(emails?.emails || []);
      setTimelineTasks(Array.isArray(tasks) ? tasks : []);
      setTimelineReflexionen(reflexionen?.reflexionen || []);
      setReflexionForm(null);
      setNewTaskTitle("");
      // #956: kein Vorbefuellen mehr aus der alten Spalte — jede
      // Notiz ist ein eigener Eintrag, kein ueberschriebener Text.
      setResearchDraft("");
      setNewNoteText("");
      setEditingNoteId(null);
      setDocSearchQuery("");
    } catch (error) {
      pushToast(`Timeline konnte nicht geladen werden: ${error.message}`, "danger");
    }
  }

  async function reloadTimeline(appId) {
    try {
      const timeline = await api(`/api/application/${appId}/timeline`);
      setTimelineDialog((current) => ({ ...current, entry: timeline }));
      setTimelineStatusDraft(timeline?.application?.status || EMPTY_APPLICATION.status);
    } catch { /* silent */ }
  }

  // #824 (D31): Reflexion speichern — POST fuer neue, PUT fuer bestehende.
  async function saveReflexion() {
    const appId = timelineDialog.entry?.application?.id;
    if (!appId || !reflexionForm) return;
    const felder = {
      was_lief_gut: reflexionForm.was_lief_gut || "",
      was_lief_schlecht: reflexionForm.was_lief_schlecht || "",
      was_war_ueberraschend: reflexionForm.was_war_ueberraschend || "",
      next_steps: reflexionForm.next_steps || "",
      wiederverwendbare_antwort: reflexionForm.wiederverwendbare_antwort || "",
      gefuehl: reflexionForm.gefuehl || null,
      meeting_id: reflexionForm.meeting_id || "",
    };
    try {
      if (reflexionForm.id) {
        await putJson(`/api/reflexionen/${reflexionForm.id}`, felder);
      } else {
        await postJson(`/api/applications/${appId}/reflexionen`, felder);
      }
      const res = await api(`/api/applications/${appId}/reflexionen`).catch(() => null);
      setTimelineReflexionen(res?.reflexionen || []);
      setReflexionForm(null);
      pushToast("Reflexion gespeichert.", "success");
    } catch (error) {
      pushToast(`Reflexion speichern fehlgeschlagen: ${error.message}`, "danger");
    }
  }

  // #666 (D19): Task-Handler im Bewerbungs-Detail
  async function reloadTimelineTasks(appId) {
    try {
      const tasks = await api(`/api/applications/${appId}/tasks`);
      setTimelineTasks(Array.isArray(tasks) ? tasks : []);
    } catch { /* silent */ }
  }

  // #1412 D5: die Meldung nennt, was PBP in einer Mail erkannt hat; der
  // erkannte Status wird nur auf Klick uebernommen.
  function meldeUpload(dateiname, ergebnis, bewerbungId) {
    const { text, angebot } = uploadMeldung(dateiname, ergebnis);
    if (!angebot || !bewerbungId) {
      pushToast(text, "success");
      return;
    }
    pushToast(text, "amber", {
      duration: 15000,
      dedupe: false,
      action: {
        label: `Status „${angebot.name}“ übernehmen`,
        onClick: async () => {
          try {
            await putJson(`/api/applications/${bewerbungId}/status`, { status: angebot.status });
            pushToast(`Status „${angebot.name}“ übernommen.`, "success");
            await reloadTimeline(bewerbungId);
          } catch (err) {
            pushToast(`Status konnte nicht geändert werden: ${err.message}`, "danger");
          }
        },
      },
    });
  }

  async function addTimelineTask() {
    const appId = timelineDialog.entry?.application?.id;
    const titel = (newTaskTitle || "").trim();
    if (!appId || !titel) return;
    try {
      await postJson(`/api/applications/${appId}/tasks`, {
        titel,
        faellig_am: newTaskDue || undefined,  // #683: Erledigt-bis-Datum
      });
      setNewTaskTitle("");
      setNewTaskDue("");
      await reloadTimelineTasks(appId);
    } catch (error) {
      pushToast(`Aufgabe konnte nicht angelegt werden: ${error.message}`, "danger");
    }
  }

  async function toggleTimelineTask(task) {
    const appId = timelineDialog.entry?.application?.id;
    if (!appId) return;
    const done = task.status === "erledigt";
    try {
      await postJson(`/api/tasks/${task.id}/${done ? "reopen" : "complete"}`, {});
      await reloadTimelineTasks(appId);
    } catch (error) {
      pushToast(`Todo-Status fehlgeschlagen: ${error.message}`, "danger");
    }
  }

  async function deleteTimelineTask(task) {
    const appId = timelineDialog.entry?.application?.id;
    if (!appId) return;
    try {
      const antwort = await deleteRequest(`/api/tasks/${task.id}`);
      await reloadTimelineTasks(appId);
      geloeschtMitRueckweg(antwort, "Aufgabe gelöscht.", () => reloadTimelineTasks(appId));
    } catch (error) {
      pushToast(`Aufgabe löschen fehlgeschlagen: ${error.message}`, "danger");
    }
  }

  async function updateTimelineStatus(status) {
    const appId = timelineDialog.entry?.application?.id;
    const currentStatus = timelineDialog.entry?.application?.status || EMPTY_APPLICATION.status;
    if (!appId || !status || status === currentStatus) return;
    setTimelineStatusDraft(status);
    await updateStatus(appId, status, { reloadTimeline: true, rollbackStatus: currentStatus });
  }

  async function addNote(parentEventId = null) {
    const text = parentEventId ? replyText.trim() : newNoteText.trim();
    if (!text) return;
    const appId = timelineDialog.entry?.application?.id;
    if (!appId) return;
    try {
      await postJson(`/api/applications/${appId}/notes`, { text, parent_event_id: parentEventId });
      if (parentEventId) { setReplyText(""); setReplyingToId(null); }
      else setNewNoteText("");
      await reloadTimeline(appId);
      pushToast("Notiz hinzugefügt.", "success");
    } catch (error) {
      pushToast(`Notiz konnte nicht gespeichert werden: ${error.message}`, "danger");
    }
  }

  async function updateNote(eventId) {
    const text = editingNoteText.trim();
    if (!text) return;
    const appId = timelineDialog.entry?.application?.id;
    if (!appId) return;
    try {
      await putJson(`/api/applications/${appId}/notes/${eventId}`, { text });
      setEditingNoteId(null);
      setEditingNoteText("");
      await reloadTimeline(appId);
      pushToast("Notiz aktualisiert.", "success");
    } catch (error) {
      pushToast(`Notiz konnte nicht aktualisiert werden: ${error.message}`, "danger");
    }
  }

  async function deleteNote(eventId) {
    const appId = timelineDialog.entry?.application?.id;
    if (!appId) return;
    try {
      const antwort = await deleteRequest(`/api/applications/${appId}/notes/${eventId}`);
      await reloadTimeline(appId);
      geloeschtMitRueckweg(antwort, "Notiz gelöscht.", () => reloadTimeline(appId));
    } catch (error) {
      pushToast(`Notiz konnte nicht gelöscht werden: ${error.message}`, "danger");
    }
  }

  // v1.7.0-beta.60 (#631): Status-Wechsel-Datum nachtraeglich aenderbar.
  async function updateEventDate(eventId) {
    const appId = timelineDialog.entry?.application?.id;
    if (!appId) return;
    const newDate = (editingDateValue || "").trim();
    if (!newDate) {
      pushToast("Bitte ein Datum eingeben.", "danger");
      return;
    }
    try {
      await putJson(
        `/api/applications/${appId}/events/${eventId}/date`,
        { event_date: newDate },
      );
      setEditingDateEventId(null);
      setEditingDateValue("");
      await reloadTimeline(appId);
      pushToast("Event-Datum korrigiert.", "success");
    } catch (error) {
      pushToast(`Datum konnte nicht aktualisiert werden: ${error.message}`, "danger");
    }
  }

  async function linkDocument(docId) {
    const appId = timelineDialog.entry?.application?.id;
    if (!appId) return;
    try {
      await postJson(`/api/applications/${appId}/link-document`, { document_id: docId });
      await reloadTimeline(appId);
      pushToast("Dokument verknüpft.", "success");
    } catch (error) {
      pushToast(`Verknüpfung fehlgeschlagen: ${error.message}`, "danger");
    }
  }

  // #1171 (G85): nur beim ERSTEN Laden die Ladeanzeige. Jedes weitere Laden (ein Hintergrundlauf, ein Schreibzugriff von
  // Claude) ersetzte die ganze Seite samt offenem Dialog durch die Anzeige: ein Sprung in die Timeline oeffnete sie,
  // schloss sie nach rund 70 ms wieder und oeffnete sie nach 25 bis 800 ms erneut (gemessen, schon in Beta 16).
  if (loading && applications.length === 0 && !timelineDialog.open) return <LoadingPanel label="Bewerbungen werden geladen..." />;

  // #484/#485: Application-IDs fuer Special-Filter
  const dueFollowUpAppIds = new Set(
    followUps.filter((fu) => fu.faellig).map((fu) => fu.application_id).filter(Boolean)
  );
  const zombieAppIds = new Set(zombieApps.map((z) => z.id).filter(Boolean));

  const filteredApplications = applications.filter((application) => {
    const haystack = `${application.title || ""} ${application.company || ""} ${application.notes || ""}`.toLowerCase();
    const queryMatch = !deferredQuery || haystack.includes(deferredQuery.toLowerCase());
    const statusMatch = !filters.status ||
      (filters.status === "interview"
        ? INTERVIEW_STATUSES.includes(application.status)
        : application.status === filters.status);
    const dateMatch = (!filters.fromDate || (application.applied_at || "") >= filters.fromDate) &&
                      (!filters.toDate || (application.applied_at || "") <= filters.toDate + "T23:59:59");
    // #1326: genau die gewaehlte Form; "Form unbekannt" ist ein eigener Eintrag.
    const artMatch = passtZurStellenart(application.job_employment_type, filters.stellenart);
    const specialMatch = !specialFilter
      || (specialFilter === "followups_due" && dueFollowUpAppIds.has(application.id))
      || (specialFilter === "zombies" && zombieAppIds.has(application.id));
    return queryMatch && statusMatch && dateMatch && artMatch && specialMatch;
  });

  // #245: Sortierung
  const STATUS_PRIORITY = {
    angebot: 0, interview_abgeschlossen: 1, zweitgespraech: 2, interview: 3,
    warte_auf_rueckmeldung: 4, eingangsbestaetigung: 5, beworben: 6,
    in_vorbereitung: 7, entwurf: 8,
    angenommen: 9, abgelehnt: 10, zurueckgezogen: 11, abgelaufen: 12, arbeitgeber_ausgefallen: 13,
  };
  const sortedApplications = [...filteredApplications].sort((a, b) => {
    if (sortMode === "firma") return (a.company || "").localeCompare(b.company || "", "de");
    if (sortMode === "status") {
      const pa = STATUS_PRIORITY[a.status] ?? 99;
      const pb = STATUS_PRIORITY[b.status] ?? 99;
      return pa !== pb ? pa - pb : (b.applied_at || "").localeCompare(a.applied_at || "");
    }
    // neueste (default)
    return (b.applied_at || b.created_at || "").localeCompare(a.applied_at || a.created_at || "");
  });

  const dueFollowUps = followUps.filter((item) => item.faellig);
  const archivedCount = Number(applicationMeta.archivedCount || 0);
  const activeApplications = applications.filter((item) => !ARCHIVE_STATUSES.includes(item.status));
  const activeApplicationsCount = activeApplications.length;
  const visibleArchivedCount = applications.filter((item) => ARCHIVE_STATUSES.includes(item.status)).length;
  const interviewApplicationsCount = applications.filter((item) => INTERVIEW_STATUSES.includes(item.status)).length;
  const draftApplicationsCount = applications.filter((item) => ["in_vorbereitung", "entwurf"].includes(item.status)).length;
  const activeJobsCount = Number(chrome.workspace?.jobs?.active || 0);
  const applicationTimestamps = applications
    .map((item) => Date.parse(item?.applied_at || item?.created_at || item?.updated_at || ""))
    .filter((timestamp) => Number.isFinite(timestamp));
  const applicationsPerWeekRaw = (() => {
    if (!applications.length) return 0;
    if (!applicationTimestamps.length) return applications.length;
    const earliest = Math.min(...applicationTimestamps);
    const elapsedDays = Math.max(1, Math.ceil((Date.now() - earliest) / (1000 * 60 * 60 * 24)) + 1);
    return applications.length / (elapsedDays / 7);
  })();
  const applicationsPerWeek = new Intl.NumberFormat("de-DE", {
    minimumFractionDigits: applicationsPerWeekRaw > 0 && applicationsPerWeekRaw < 10 ? 1 : 0,
    maximumFractionDigits: applicationsPerWeekRaw > 0 && applicationsPerWeekRaw < 10 ? 1 : 0,
  }).format(applicationsPerWeekRaw);
  const nextStep = (() => {
    // G63 (#1087 A6): ohne Profil ist der naechste Schritt das Profil.
    if (!chrome.status?.has_profile) return ZUERST_PROFIL_STATUS;
    if (dueFollowUps.length > 0) {
      return {
        badge: "Priorität 1",
        tone: "danger",
        title: "Fällige Nachfassungen zuerst erledigen",
        description: `${dueFollowUps.length === 1 ? "Eine Nachfassung ist" : `${dueFollowUps.length} Nachfassungen sind`} fällig oder überfällig. Aktualisiere Status und Notizen, bevor neue Fälle liegen bleiben.`,
        // v1.6.7 (#515): Banner ist jetzt klickbar — setzt den Follow-up-Filter
        // und scrollt zur „Offene Aktionen"-Sektion. Vorher rein informativ.
        actionLabel: "Fällige anzeigen",
        action: () => {
          setSpecialFilter("followups_due");
          setTimeout(() => {
            const target = document.getElementById("offene-aktionen");
            if (target?.scrollIntoView) target.scrollIntoView({ behavior: "smooth", block: "start" });
          }, 50);
        },
      };
    }
    if (draftApplicationsCount > 0) {
      const draftStatus = applications.some((item) => item.status === "in_vorbereitung") ? "in_vorbereitung" : "entwurf";
      return {
        badge: "Entwürfe",
        tone: "amber",
        title: "Fast fertige Bewerbungen abschließen",
        description: `${draftApplicationsCount} Bewerbung(en) stehen noch auf Entwurf oder Vorbereitung. Zieh zuerst die halbfertigen Fälle über die Ziellinie.`,
        actionLabel: "Entwürfe filtern",
        action: () => setFilters((current) => ({ ...current, status: draftStatus, showArchived: false })),
      };
    }
    if (!activeApplicationsCount && activeJobsCount > 0) {
      return {
        badge: "Start",
        tone: "sky",
        title: "Aus vorhandenen Stellen die erste Bewerbung machen",
        description: `${activeJobsCount} aktive Stellen sind da, aber noch keine aktive Bewerbung. Nutze eine Stelle als Startpunkt oder lege manuell eine Bewerbung an.`,
        actionLabel: BEWERBUNG_ANLEGEN,
        action: () => setCreateDialog({ open: true, draft: EMPTY_APPLICATION }),
      };
    }
    if (interviewApplicationsCount > 0) {
      return {
        badge: "Interview",
        tone: "amber",
        title: "Interview-Phase eng begleiten",
        description: `${interviewApplicationsCount} Bewerbung(en) stehen im Interview oder Zweitgespräch. Halte Status, Termine und Notizen bewusst zusammen.`,
        actionLabel: "Interview filtern",
        action: () => setFilters((current) => ({ ...current, status: "interview", showArchived: false })),
      };
    }
    if (archivedCount > 0 && !filters.showArchived && !ARCHIVE_STATUSES.includes(filters.status)) {
      return {
        badge: "Archiv",
        tone: "neutral",
        title: "Archivierte Bewerbungen bleiben bewusst aus dem Weg",
        description: `${archivedCount} ältere Fälle liegen im Archiv. Blende sie nur ein, wenn du Gründe, Quellen oder alte Kontakte prüfen willst.`,
        actionLabel: "Archiv einblenden",
        action: () => setFilters((current) => ({ ...current, showArchived: true })),
      };
    }
    // G63 (#1087 A6): "Auf Kurs" ueber einem leeren System beruhigt zu Unrecht.
    if (applications.length === 0) {
      return {
        badge: "Noch leer",
        tone: "neutral",
        title: "Noch keine Bewerbungen",
        description: "Lege eine Bewerbung an — aus einer Stelle heraus oder mit dem Knopf oben.",
      };
    }
    return {
      badge: "Auf Kurs",
      tone: "success",
      title: "Bewerbungsboard ist gerade sauber",
      description: "Im Moment ist nichts akut liegen geblieben. Nutze die Liste für klare Statuspflege statt nur zum Sammeln.",
    };
  })();

  // Solange der Status noch unterwegs ist, weiss die Seite nicht, ob es ein Profil gibt, und sagt dazu nichts: der
  // Anfangszustand des Dashboards ist „kein Profil“, nicht „unbekannt“ (Befund des Prüfers, 11.10.2026: bei jedem
  // Start stand kurz „Zuerst dein Profil“ da, auch bei einem Menschen mit Profil).
  if (chrome.loading) return <LoadingPanel label="Bewerbungen werden geladen..." />;

  // U6 (#1170): ohne Profil EINE Karte mit EINEM Knopf — nicht zweimal "Zuerst dein Profil" zwischen Kennzahlen, Filtern und
  // Knöpfen („CV als DOCX“, „Bewerbung anlegen“), die ohne Profil nichts tun können.
  if (!chrome.status?.has_profile) {
    return (
      <div id="page-bewerbungen" className="page active">
        <h1 className="sr-only">Bewerbungen</h1>
        <ZuerstProfil bereich="Bewerbungen" />
      </div>
    );
  }

  return (
    <div id="page-bewerbungen" className="page active">
      {/* beta.35: h1 sr-only — Top-Bar zeigt Breadcrumb */}
      <h1 className="sr-only">Bewerbungen</h1>
      {/* v1.7.0-beta.29 (#594 Stufe 4): Adaptive UI-Hints */}
      <OnboardingHintBanner tab="bewerbungen" />
      <AdaptiveHintBanner page="bewerbungen" />
      {/* #1418 Stufe 3: die Bewerbung entsteht */}
      <VideoVerweis thema="bewerbung" zeile className="mb-3" />

      {/* v1.7.0-beta.31 (#595): Inline-Stellen-Detail wenn aus Bewerbung verlinkt */}
      {jobDetail && (
        <InlineJobDetailModal
          jobHash={jobDetail.hash}
          bewerbungId={jobDetail.bewerbungId}
          onClose={() => setJobDetail(null)}
        />
      )}
      <div className="mb-6 flex items-baseline justify-end gap-4">
        <div className="flex gap-2">
          {/* #1266 B6: „CV als DOCX“ stand ohne Bezug zu einer Bewerbung neben „Bewerbung anlegen“. Es ist der allgemeine
              Lebenslauf aus dem Profil; die angepasste Fassung entsteht in der Bewerbung. */}
          <LinkButton size="sm" variant="ghost" href={apiUrl("/api/cv/export/docx")} target="_blank" rel="noreferrer"
            data-lebenslauf-allgemein
            title="Dein allgemeiner Lebenslauf aus dem Profil als Word-Datei, nicht an eine Stelle angepasst. Die angepasste Fassung entsteht in der Bewerbung (Weg-Leiste: „Lebenslauf“).">
            <Download size={14} />
            Allgemeiner Lebenslauf (Word)
          </LinkButton>
          <Button size="sm" onClick={() => setCreateDialog({ open: true, draft: EMPTY_APPLICATION })}>
            <Plus size={14} />
            {BEWERBUNG_ANLEGEN}
          </Button>
        </div>
      </div>

      <div className="grid gap-6">
        {/* #1171 Baustein 5 (Listen zuerst): Kennzahlen und Hinweis sind EINE Zeile, die aufklappt - die Liste beginnt im
            ersten Bildschirm; der eine Hinweis mit seinem Knopf bleibt in der Zeile. */}
        <ListenUebersicht
          id="bewerbungen"
          zusammenfassung={[
            `${activeApplicationsCount} ${activeApplicationsCount === 1 ? "aktive Bewerbung" : "aktive Bewerbungen"}`,
            dueFollowUps.length ? `${dueFollowUps.length} ${dueFollowUps.length === 1 ? "Nachfassung" : "Nachfassungen"} fällig` : null,
            interviewApplicationsCount ? `${interviewApplicationsCount} ${interviewApplicationsCount === 1 ? "Interview" : "Interviews"}` : null,
          ].filter(Boolean).join(" · ")}
          badge={<Badge tone={nextStep.tone}>{nextStep.badge}</Badge>}
          titel={nextStep.title}
          aktion={nextStep.actionLabel ? (
            <Button size="sm" variant="secondary" onClick={nextStep.action}>
              {nextStep.actionLabel}
            </Button>
          ) : null}
        >
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
          <MetricCard
            label={filters.showArchived || ARCHIVE_STATUSES.includes(filters.status) ? "Sichtbare Bewerbungen" : "Aktive Bewerbungen"}
            value={filters.showArchived || ARCHIVE_STATUSES.includes(filters.status) ? applications.length : activeApplicationsCount}
            note={
              archivedCount > 0
                ? `${activeApplicationsCount} aktiv · ${archivedCount} archiviert`
                : `${activeJobsCount} aktive Stellen im Board`
            }
            tone="sky"
          />
          <MetricCard label="Bewerbungen pro Woche" value={applicationsPerWeek} note="Ø seit erster Bewerbung" tone="sky" />
          <MetricCard label="Fällige Nachfassungen" value={dueFollowUps.length} note="Heute fällig oder überfällig — Geplante stehen unter 'Offene Aktionen'" tone={dueFollowUps.length ? "danger" : "neutral"} />
          <MetricCard label="Interviews" value={interviewApplicationsCount} note="Aktive Interview-Phase" tone="amber" />
        </div>

        <div className="min-w-0" data-bewerbungen-hinweis>
          <h2 className="text-base font-semibold text-ink">{nextStep.title}</h2>
          <p className="mt-1 max-w-3xl text-sm text-muted">{nextStep.description}</p>
          {archivedCount > 0 && !filters.showArchived && !ARCHIVE_STATUSES.includes(filters.status) ? (
            <p className="mt-1 text-xs text-muted">{archivedCount} archivierte Fälle sind aktuell ausgeblendet.</p>
          ) : null}
        </div>
        </ListenUebersicht>

        <Card className="rounded-2xl !py-3">
          {/* #484/#485: Aktiver Dashboard-Filter (Follow-up / Zombie) sichtbar + resetbar */}
          {specialFilter && (
            <div className="mb-3 flex items-center gap-2 rounded-xl border border-sky/25 bg-sky/10 px-3 py-2 text-xs text-sky">
              <span className="font-semibold">
                {specialFilter === "followups_due" ? "Filter: Nachfrage fällig" : "Filter: Seit > 60 Tagen ohne Antwort"}
              </span>
              <span className="text-muted">
                ({filteredApplications.length}
                {specialFilter === "followups_due" ? ` von ${dueFollowUpAppIds.size}` : ` von ${zombieAppIds.size}`})
              </span>
              <button
                type="button"
                className="ml-auto rounded-md px-2 py-0.5 hover:bg-sky/20"
                onClick={() => setSpecialFilter(null)}
              >
                Filter zurücksetzen
              </button>
            </div>
          )}
          {/* #1171 Baustein 5: Ueberschrift, Archiv-Schalter und Zaehler stehen in EINER Zeile (vorher Titel mit Satz darunter,
              dann die Zeile - 60 Pixel, bevor das erste Feld beginnt). */}
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <h2 className="mr-1 text-sm font-semibold text-ink">Filter</h2>
            <Button
              size="sm"
              variant={filters.showArchived ? "secondary" : "ghost"}
              onClick={() => setFilters((current) => ({ ...current, showArchived: !current.showArchived }))}
            >
              <Archive size={14} />
              {filters.showArchived ? "Archiv eingeblendet" : "Archivierte anzeigen"}
            </Button>
            {archivedCount > 0 ? (
              <span className="text-xs text-muted">
                {archivedCount} archivierte Bewerbung(en){visibleArchivedCount > 0 ? `, davon ${visibleArchivedCount} sichtbar` : ""}.
              </span>
            ) : (
              <span className="text-xs text-muted">Zurzeit keine archivierten Bewerbungen.</span>
            )}
          </div>
          <div className="grid gap-4 md:grid-cols-[minmax(0,1fr)_14rem_10rem_10rem_10rem]">
            <Field label="Suche">
              <TextInput value={filters.query} onChange={(event) => setFilters((current) => ({ ...current, query: event.target.value }))} placeholder="Titel, Firma oder Notizen" />
            </Field>
            <Field label="Status">
              <SelectInput value={filters.status} onChange={(event) => setFilters((current) => ({ ...current, status: event.target.value }))}>
                <option value="">Alle</option>
                <option value="in_vorbereitung">In Vorbereitung</option>
                <option value="entwurf">Entwurf</option>
                <option value="beworben">Beworben</option>
                <option value="interview">Interview</option>
                <option value="zweitgespraech">Zweitgespräch</option>
                <option value="interview_abgeschlossen">Interview abgeschlossen</option>
                <option value="angebot">Angebot</option>
                <option value="abgelehnt">Abgelehnt</option>
                <option value="zurueckgezogen">Zurückgezogen</option>
                <option value="arbeitgeber_ausgefallen">Arbeitgeber ausgefallen</option>
                <option value="abgelaufen">Abgelaufen</option>
              </SelectInput>
            </Field>
            <Field label="Stellenart">
              <SelectInput value={filters.stellenart} onChange={(event) => setFilters((current) => ({ ...current, stellenart: event.target.value }))}>
                <option value="">Alle</option>
                {STELLENART_FILTER_OPTIONEN.map(({ wert, text }) => <option key={wert} value={wert}>{text}</option>)}
              </SelectInput>
            </Field>
            <Field label="Von">
              <DatumFeld value={filters.fromDate} onChange={(iso) => setFilters((current) => ({ ...current, fromDate: iso }))} />
            </Field>
            <Field label="Bis">
              <DatumFeld value={filters.toDate} onChange={(iso) => setFilters((current) => ({ ...current, toDate: iso }))} />
            </Field>
          </div>
        </Card>

        {/* #423 + #495: Offene Aktionen (Termine + Follow-ups) + Schnell-Import ABOVE the application list (2/3 + 1/3) */}
        {(followUps.length > 0 || upcomingMeetings.length > 0) && (
          <div id="offene-aktionen" className="mb-6 grid gap-4 xl:grid-cols-[2fr_1fr]">
            <Card className="rounded-2xl">
              <div className="flex items-center justify-between">
                {/* G64 (#1087 D1): eine Vorschau von hoechstens fuenf Zeilen —
                    Termine zuerst, dann Nachfassungen. Die Arbeitsliste ist
                    der Aufgaben-Tab. */}
                <SectionHeading title={`Offene Aktionen (${upcomingMeetings.length + followUps.length})`} />
                <Button size="sm" variant="ghost" onClick={() => navigateTo("aufgaben")}>
                  {alleAufgabenText(Math.max(0, upcomingMeetings.length + followUps.length - VORSCHAU_ZEILEN))}
                </Button>
              </div>
              <div className="grid gap-1.5">
                {/* #495: Anstehende Termine zuerst — Zweitgespraeche etc. sollen sichtbar sein */}
                {upcomingMeetings.slice(0, VORSCHAU_ZEILEN).map((meeting) => (
                  <div
                    key={`m-${meeting.id}`}
                    title={`${meeting.title || "Termin"} — ${meeting.app_company || ""}`}
                    onClick={() => meeting.application_id ? openTimeline({ id: meeting.application_id }) : navigateTo("kalender", { terminId: meeting.id })}
                    className="flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm cursor-pointer transition-colors min-w-0 bg-teal/8 border border-teal/15 hover:bg-teal/15"
                  >
                    <Calendar size={14} className="shrink-0 text-teal" />
                    <span className="flex-1 min-w-0 truncate text-ink font-medium">
                      {meeting.title || "Termin"}
                      {meeting.app_company ? ` — ${meeting.app_company}` : ""}
                    </span>
                    <span className="shrink-0 text-xs text-muted">{formatDate(meeting.meeting_date)}</span>
                    <Badge tone="success">Termin</Badge>
                  </div>
                ))}
                {followUps.slice(0, Math.max(0, VORSCHAU_ZEILEN - upcomingMeetings.length)).map((followUp) => (
                  <div
                    key={followUp.id}
                    title={`${nachfassArt(followUp.follow_up_type)}: ${followUp.title} — ${followUp.company}`}
                    onClick={() => openTimeline({ id: followUp.application_id })}
                    className={cn(
                      "flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm cursor-pointer transition-colors min-w-0",
                      followUp.faellig
                        ? "bg-coral/8 border border-coral/15 hover:bg-coral/15"
                        : "bg-white/[0.03] border border-white/5 hover:bg-white/[0.07]"
                    )}
                  >
                    <CalendarClock size={14} className={cn("shrink-0", followUp.faellig ? "text-coral" : "text-muted")} />
                    {/* #1266 B6: die Zeile sagt, WAS fällig ist (vorher nur Stelle, Firma und „Fällig“) */}
                    <span className="flex-1 min-w-0 truncate text-ink font-medium" data-offene-aktion-art>
                      <span className="text-muted">{nachfassArt(followUp.follow_up_type)}:</span> {followUp.title} — {followUp.company}
                    </span>
                    <span className="shrink-0 text-xs text-muted">{formatDate(followUp.scheduled_date)}</span>
                    <Badge tone={followUp.faellig ? "danger" : "sky"}>{followUp.faellig ? "Fällig" : "Geplant"}</Badge>
                    {/* #665 (D18): Direkt-Abhaken ohne Umweg */}
                    <button aria-label="Als erledigt markieren"
                      type="button"
                      title="Als erledigt markieren"
                      onClick={(event) => completeFollowUp(followUp.id, event)}
                      className="shrink-0 rounded-md p-1 text-teal hover:bg-teal/10 hover:text-teal transition-colors"
                    >
                      <Check size={15} />
                    </button>
                  </div>
                ))}
              </div>
            </Card>
            <Card className="rounded-2xl xl:self-start">
              <h2 className="text-sm font-semibold text-ink">
                <Upload size={14} className="mr-1.5 inline-block text-teal" />
                Schnell-Import
              </h2>
              <p className="mt-1 text-xs text-muted">
                Dokumente oder E-Mails hier ablegen.
              </p>
              <div className="mt-3 grid gap-2">
                <EmailUploadButton pushToast={pushToast} onImported={() => loadPage()} />
              </div>
              <div className="mt-3 rounded-lg border border-dashed border-white/10 p-4 text-center text-xs text-muted">
                Dateien per Drag &amp; Drop auf die Seite ziehen
              </div>
            </Card>
          </div>
        )}

        <div>
          <Card className="rounded-2xl">
            <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
              <SectionHeading title="Bewerbungen" description="Statuswechsel werden direkt in der Historie vermerkt." />
              <div className="flex gap-1.5">
                {[["neueste", "Neueste"], ["status", "Status"], ["firma", "Firma A-Z"]].map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    className={cn(
                      "rounded-lg px-3 py-1.5 text-xs font-medium transition",
                      sortMode === key ? "bg-sky/20 text-sky" : "text-muted hover:text-ink hover:bg-white/5"
                    )}
                    onClick={() => setSortMode(key)}
                  >{label}</button>
                ))}
              </div>
            </div>
            <div className="grid gap-4">
              {sortedApplications.length ? (
                sortedApplications.map((application) => (
                  <Card key={application.id} data-bewerbungskarte={application.id} className={cn("glass-card-soft flex flex-col rounded-xl shadow-none", anstellungsformMarke(application.job_employment_type).karte)}>
                    <div className="flex-1 space-y-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge tone={statusTone(application.status)}>{application.status || "offen"}</Badge>
                        {/* #171: die Kennung zum Kopieren (für den Chat mit Claude). #1266 B6: als Symbol - die achtstellige
                            Zeichenfolge bedeutete auf der Karte nichts und stand vor Datum und Stand. */}
                        <button
                          type="button"
                          data-kennung-kopieren
                          className="rounded p-0.5 text-muted hover:text-sky cursor-pointer transition-colors"
                          aria-label="Kennung dieser Bewerbung kopieren"
                          title={`Kennung kopieren (${application.id?.slice(0, 8)}) — damit Claude im Chat genau diese Bewerbung findet`}
                          onClick={(e) => { e.stopPropagation(); navigator.clipboard.writeText(application.id); pushToast(`Kennung ${application.id.slice(0,8)} kopiert`, "success"); }}
                        ><Copy size={12} /></button>
                        <span className="text-xs font-medium text-muted">{formatDate(application.applied_at)}</span>
                        {application.applied_at && (() => {
                          const days = Math.floor((Date.now() - Date.parse(application.applied_at)) / 86400000);
                          return days > 0 ? <span className="text-xs text-muted">vor {days}d</span> : null;
                        })()}
                        {application.document_count > 0 && (
                          <span className="inline-flex items-center gap-1 text-xs text-muted">
                            <FileText size={12} /> {application.document_count}
                          </span>
                        )}
                        {application.is_imported ? <Badge tone="neutral">Import</Badge> : null}
                        {application.bewerbungsart && application.bewerbungsart !== "mit_dokumenten" && (
                          <Badge tone="neutral">{bewerbungsartText(application.bewerbungsart)}</Badge>
                        )}
                        {/* #1301: jede Form beim Namen, in der Farbe aus EINER Tabelle */}
                        {(() => {
                          const form = anstellungsformMarke(application.job_employment_type);
                          return <span data-anstellungsform={form.wert || "unbekannt"} title={form.titel}><Badge tone={form.ton}>{form.text}</Badge></span>;
                        })()}
                      </div>
                      <div className="flex items-center gap-2">
                        <h3 className="text-xl font-semibold text-ink cursor-pointer hover:text-sky transition-colors" onClick={() => openTimeline(application)}>{application.title}</h3>
                        {application.url ? (
                          <a href={sichereAdresse(application.url)} target="_blank" rel="noreferrer" className="text-muted hover:text-sky transition-colors" title="Stellenanzeige öffnen">
                            <ExternalLink size={14} />
                          </a>
                        ) : null}
                      </div>
                      <p className="text-sm text-muted">
                        <FirmaLink name={application.company} />
                        {application.ansprechpartner ? ` — ${application.ansprechpartner}` : ""}
                        {application.vermittler && application.vermittler.trim().toLowerCase() !== String(application.company || "").trim().toLowerCase()
                          ? <> · über <FirmaLink name={application.vermittler} /></> : null}
                        {application.endkunde ? <> · Endkunde <FirmaLink name={application.endkunde} /></> : null}
                      </p>
                      {application.notes ? <p className="text-sm text-muted">{textExcerpt(application.notes, 150)}</p> : null}
                      {application.last_note ? <p className="text-xs text-muted truncate">Letzte Notiz: {textExcerpt(application.last_note, 100)}</p> : null}
                    </div>
                    <div className="mt-4 flex flex-wrap items-center gap-3 border-t border-white/[0.06] pt-4">
                      <SelectInput value={application.status || "beworben"} onChange={(event) => updateStatus(application.id, event.target.value)}>
                        {STATUS_OPTIONS.map((option) => (
                          <option key={option.value} value={option.value}>
                            {option.label}
                          </option>
                        ))}
                      </SelectInput>
                      <Button variant="secondary" onClick={() => openTimeline(application)}>
                        <Workflow size={15} />
                        Timeline
                      </Button>
                      {/* #1171 (G85): die Stelle zur Bewerbung — „wie war sie beschrieben?“ ist ein Klick entfernt,
                          ohne erst die Timeline zu oeffnen und darin zu suchen. */}
                      {application.job_hash ? (
                        <Button variant="secondary" onClick={() => setJobDetail({ hash: application.job_hash, bewerbungId: application.id })} data-karte-zur-stelle
                          title="Die Stelle ansehen, auf die sich diese Bewerbung bezieht">
                          <Briefcase size={15} />
                          {SPRUNG_WORT.stelle}
                        </Button>
                      ) : null}
                      {/* D43 (#981): Unterlagen, solange die Bewerbung noch
                          vorbereitet wird. Der Knopf verschwindet, sobald der
                          jeweilige Dokumentpfad haengt oder beworben wurde —
                          danach waere er eine Einladung zur Dublette. */}
                      {application.status === "in_vorbereitung" && !application.cv_path && (
                        <Button
                          variant="secondary"
                          onClick={() => unterlagenKopieren(application, "lebenslauf")}
                          title="Vorbefüllte Anleitung für den angepassten Lebenslauf zu dieser Stelle kopieren und in Claude Desktop einfügen"
                        >
                          <MitClaude>Lebenslauf</MitClaude>
                        </Button>
                      )}
                      {application.status === "in_vorbereitung" && !application.cover_letter_path && (
                        <Button
                          variant="secondary"
                          onClick={() => unterlagenKopieren(application, "anschreiben")}
                          title="Vorbefüllte Anleitung für das Anschreiben zu dieser Stelle kopieren und in Claude Desktop einfügen"
                        >
                          <MitClaude>Anschreiben</MitClaude>
                        </Button>
                      )}
                      {["interview", "zweitgespraech"].includes(application.status) && (
                        <Button
                          variant="secondary"
                          onClick={() => interviewVorbereitungKopieren(application)}
                          title="Vorbefüllte Interview-Vorbereitung (Fragen, STAR-Antworten, Gehalt) kopieren und in Claude Desktop einfügen — legt auch eine Aufgabe mit Fälligkeit an"
                        >
                          <MitClaude>Interview-Vorbereitung</MitClaude>
                        </Button>
                      )}
                      {["interview", "zweitgespraech"].includes(application.status) && (
                        <Button
                          variant="secondary"
                          onClick={() => uebungsgespraechKopieren(application)}
                          title="Anleitung für ein Übungsgespräch zu dieser Bewerbung kopieren und in Claude Desktop einfügen — Claude stellt die Fragen wie im echten Gespräch"
                        >
                          <MitClaude>Übungsgespräch</MitClaude>
                        </Button>
                      )}
                      {application.url && (
                        <a href={sichereAdresse(application.url)} target="_blank" rel="noopener noreferrer">
                          <Button variant="secondary" type="button" onClick={(e) => e.stopPropagation()}>
                            <ExternalLink size={15} />
                            Stellenanzeige
                          </Button>
                        </a>
                      )}
                    </div>
                  </Card>
                ))
              ) : (
                !chrome.status?.has_profile ? <ZuerstProfil bereich="Bewerbungen" /> : <EmptyState
                  title={archivedCount > 0 && !filters.showArchived ? "Keine aktiven Bewerbungen im Filter" : "Noch keine Bewerbungen"}
                  description={
                    archivedCount > 0 && !filters.showArchived
                      ? "Aktive Bewerbungen passen gerade nicht zum Filter. Archivierte Fälle kannst du oben gezielt einblenden."
                      : "Lege eine neue Bewerbung an oder übernimm sie direkt aus einer Stelle."
                  }
                  action={<Button onClick={() => setCreateDialog({ open: true, draft: EMPTY_APPLICATION })}>{BEWERBUNG_ANLEGEN}</Button>}
                />
              )}
            </div>
          </Card>

        </div>
      </div>

      <Modal
        open={createDialog.open}
        title={BEWERBUNG_ANLEGEN}
        onClose={() => setCreateDialog({ open: false, draft: EMPTY_APPLICATION })}
        footer={<div className="flex justify-end gap-3"><Button variant="ghost" onClick={() => setCreateDialog({ open: false, draft: EMPTY_APPLICATION })}>Abbrechen</Button><Button onClick={() => saveApplication(false)}>Bewerbung speichern</Button></div>}
      >
        <div className="grid gap-4">
          {BEWERBUNG_FELDER.map(({ key, label, placeholder }) => (
            <Field key={key} label={label}>
              <TextInput value={createDialog.draft[key] || ""} placeholder={placeholder} onChange={(event) => setCreateDialog((current) => ({ ...current, draft: { ...current.draft, [key]: event.target.value } }))} />
            </Field>
          ))}
          <Field label="Wo stehst du?">
            <SelectInput value={createDialog.draft.status} onChange={(event) => setCreateDialog((current) => ({ ...current, draft: { ...current.draft, status: event.target.value, applied_at: brauchtBewerbungsdatum(event.target.value) ? (current.draft.applied_at || heuteIso()) : "" } }))}>
              {STATUS_OPTIONS.filter((option) => !["abgelehnt", "zurueckgezogen", "abgelaufen", "arbeitgeber_ausgefallen"].includes(option.value)).map((option) => (
                <option key={option.value} value={option.value}>
                  {option.value === "in_vorbereitung" ? "Ich will mich bewerben" : option.label}
                </option>
              ))}
            </SelectInput>
          </Field>
          {brauchtBewerbungsdatum(createDialog.draft.status) ? (
            <Field label={BEWORBEN_AM_LABEL}>
              <DatumFeld value={createDialog.draft.applied_at || ""} onChange={(iso) => setCreateDialog((current) => ({ ...current, draft: { ...current.draft, applied_at: iso } }))} />
            </Field>
          ) : null}
          <Field label="Notizen">
            <TextArea rows={4} value={createDialog.draft.notes} onChange={(event) => setCreateDialog((current) => ({ ...current, draft: { ...current.draft, notes: event.target.value } }))} />
          </Field>
        </div>
      </Modal>

      <Modal
        open={timelineDialog.open}
        title={`Timeline - ${timelineDialog.entry?.application?.title || ""}`}
        onClose={() => setTimelineDialog({ open: false, entry: null })}
        size="xl"
        weg={timelineDialog.open && timelineDialog.entry?.application ? (() => {
          // #1171 Baustein 3: die feste Weg-Leiste - Rueckweg, die anderen Ansichten dieses Falls, der naechste Schritt.
          const app = timelineDialog.entry.application;
          const id8 = String(app.id || "").slice(0, 8);
          const leiste = bewerbungLeiste({
            zurueckLabel: "Bewerbungen",
            jobHash: app.job_hash,
            firma: app.company,
            kontakte: timelineKontakte,
            dokumente: timelineDialog.entry.documents || [],
            termine: timelineMeetings.length ? timelineMeetings : (timelineDialog.entry.meetings || []),
            bewerbungId: app.id,
            status: app.status,
            hatLebenslauf: Boolean(app.cv_path),
            hatAnschreiben: Boolean(app.cover_letter_path),
            nachfassenFaellig: dueFollowUps.some((f) => f.application_id === app.id),
          });
          const schliessen = () => setTimelineDialog({ open: false, entry: null });
          const aktionen = {
            lebenslauf: () => unterlagenKopieren(app, "lebenslauf"),
            anschreiben: () => unterlagenKopieren(app, "anschreiben"),
            beworben_eintragen: () => updateStatus(app.id, "beworben", { reloadTimeline: true }),
            gespraech_vorbereiten: () => interviewVorbereitungKopieren(app),
            uebungsgespraech: () => uebungsgespraechKopieren(app),
            nachfassen: () => copyPrompt(`Schreibe mir eine kurze, freundliche Nachfass-Mail zu meiner Bewerbung „${app.title}“ bei ${app.company}. Lies vorher die Bewerbung mit bewerbung_details (ID ${id8}): den letzten Stand, den Ansprechpartner und wann ich mich beworben habe. Wenn ich sage, dass die Mail raus ist: halte es mit bewerbung_notiz(bewerbung_id='${app.id}', notiz='Nachfass-Mail gesendet', art='nachfrage') fest — das schließt die Nachfass-Erinnerung.`),
            angebot_pruefen: () => copyPrompt(`Prüfe mit mir das Angebot zu meiner Bewerbung „${app.title}“ bei ${app.company}. Lies vorher die Bewerbung mit bewerbung_details (ID ${id8}) und vergleiche es mit meinen Gehaltsvorstellungen und Suchkriterien — ich entscheide.`),
            aus_absage_lernen: () => copyPrompt(`Hilf mir, aus der Absage zu meiner Bewerbung „${app.title}“ bei ${app.company} zu lernen. Lies die Bewerbung mit bewerbung_details (ID ${id8}) und sag mir ehrlich, was ich beim nächsten Mal anders machen könnte.`),
          };
          return (
            <WegLeiste
              leiste={leiste}
              selbst={{ seite: "bewerbungen", intent: { applicationId: app.id, focus: "timeline" }, label: `Bewerbung: ${app.title}` }}
              von={timelineVon}
              onVerlassen={schliessen}
              onZurueck={schliessen}
              onAktion={(aktion) => aktionen[aktion]?.()}
            />
          );
        })() : null}
        footer={(() => {
          const appId = timelineDialog.entry?.application?.id;
          // beta.31 / #474: ZIP-Export mit Optionen
          const buildZipUrl = (opts) => {
            const params = new URLSearchParams();
            if (opts.dokumente) params.set("dokumente", "1"); else params.set("dokumente", "0");
            if (opts.mails) params.set("mails", "1"); else params.set("mails", "0");
            if (opts.pdf) params.set("pdf", "1");
            return `/api/application/${appId}/export.zip?${params}`;
          };
          return (
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap gap-2">
                {/* #1171 (G85): wer die Bewerbung gerade angelegt hat, braucht als Naechstes die Unterlagen — hier, im
                    Dialog, in dem er nach dem Speichern landet; vorher stand der Weg nur auf der Karte in der Liste. */}
                {timelineDialog.entry?.application?.status === "in_vorbereitung" && !timelineDialog.entry?.application?.cv_path && (
                  <Button size="sm" data-weiter-unterlagen onClick={() => unterlagenKopieren(timelineDialog.entry?.application, "lebenslauf")}
                    title="Vorbefüllte Anleitung für den angepassten Lebenslauf zu dieser Stelle kopieren und in Claude Desktop einfügen">
                    <MitClaude size={14}>Lebenslauf</MitClaude>
                  </Button>
                )}
                {timelineDialog.entry?.application?.status === "in_vorbereitung" && !timelineDialog.entry?.application?.cover_letter_path && (
                  <Button size="sm" data-weiter-unterlagen onClick={() => unterlagenKopieren(timelineDialog.entry?.application, "anschreiben")}
                    title="Vorbefüllte Anleitung für das Anschreiben zu dieser Stelle kopieren und in Claude Desktop einfügen">
                    <MitClaude size={14}>Anschreiben</MitClaude>
                  </Button>
                )}
                {["interview", "zweitgespraech"].includes(timelineDialog.entry?.application?.status) && (
                  <Button
                    size="sm"
                    onClick={() => interviewVorbereitungKopieren(timelineDialog.entry?.application)}
                    title="Vorbefüllte Interview-Vorbereitung kopieren und in Claude Desktop einfügen"
                  >
                    <MitClaude size={14}>Interview-Vorbereitung</MitClaude>
                  </Button>
                )}
                {/* #1418 Stufe 3: Vorstellungsgespräch */}
                {["interview", "zweitgespraech"].includes(timelineDialog.entry?.application?.status) && (
                  <VideoVerweis thema="gespraech" className="self-center" />
                )}
                {["interview", "zweitgespraech"].includes(timelineDialog.entry?.application?.status) && (
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => uebungsgespraechKopieren(timelineDialog.entry?.application)}
                    title="Anleitung für ein Übungsgespräch zu dieser Bewerbung kopieren und in Claude Desktop einfügen"
                  >
                    <MitClaude size={14}>Übungsgespräch</MitClaude>
                  </Button>
                )}
                <LinkButton
                  size="sm"
                  href={`/api/application/${appId}/timeline/print`}
                  target="_blank"
                  rel="noreferrer"
                >
                  <Download size={14} /> Protokoll drucken
                </LinkButton>
                <LinkButton
                  size="sm"
                  variant="ghost"
                  href={buildZipUrl({ dokumente: true, mails: true, pdf: false })}
                  title="Komplettes Dossier als ZIP herunterladen (Bericht, Stelle, Notizen, Termine.ics, Mails, Dokumente)"
                >
                  <Download size={14} /> Als ZIP exportieren
                </LinkButton>
                <LinkButton
                  size="sm"
                  variant="ghost"
                  href={buildZipUrl({ dokumente: true, mails: true, pdf: true })}
                  title="ZIP mit zusätzlichem PDF-Bericht (etwas langsamer, da Browser im Hintergrund rendert)"
                >
                  <Download size={14} /> ZIP + PDF
                </LinkButton>
              </div>
              <Button onClick={() => setTimelineDialog({ open: false, entry: null })}>
                Schlie&szlig;en
              </Button>
            </div>
          );
        })()}
      >
        <div className="grid gap-5" ref={timelineInhaltRef}>
          {/* #1171 (G85): die Abschnitte dieses langen Dialogs, ein Klick entfernt — die Leiste bleibt beim Scrollen stehen. */}
          <Sprungleiste wurzelRef={timelineInhaltRef} etikett="Abschnitte dieser Bewerbung" anfang={timelineAbschnitt} />
          {/* Application details & contact (#134 editable) */}
          {timelineDialog.entry?.application && (() => {
            const app = timelineDialog.entry.application;
            return (
            <Card data-abschnitt="status" className="glass-card-soft rounded-xl shadow-none">
              <div className="flex items-start justify-between">
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2">
                    <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted">Bewerbung</p>
                    {/* #171: Klickbare IDs */}
                    <button
                      type="button"
                      data-kennung-kopieren
                      className="rounded p-0.5 text-muted hover:text-sky cursor-pointer"
                      aria-label="Kennung dieser Bewerbung kopieren"
                      title={`Kennung kopieren (${app.id?.slice(0, 8)}) — damit Claude im Chat genau diese Bewerbung findet`}
                      onClick={() => { navigator.clipboard.writeText(app.id); pushToast(`Kennung ${app.id?.slice(0,8)} kopiert`, "success"); }}
                    ><Copy size={12} /></button>
                    {app.job_hash && (
                      <button
                        type="button"
                        className="text-xs text-sky hover:underline cursor-pointer"
                        title="Stelle anzeigen"
                        onClick={() => setJobDetail({ hash: app.job_hash, bewerbungId: app.id })}
                      ><ExternalLink size={10} className="mr-0.5 inline" />{SPRUNG_WORT.stelle}</button>
                    )}
                  </div>
                  <h3 className="mt-1 text-base font-semibold text-ink">{app.title}</h3>
                  <p className="text-sm text-muted">{app.company}</p>
                  {(app.vermittler || app.endkunde) && (
                    <div className="mt-1 flex flex-wrap gap-2 text-xs text-muted">
                      {app.vermittler && <span>Vermittler: {app.vermittler}</span>}
                      {app.endkunde && <span>Endkunde: {app.endkunde}</span>}
                    </div>
                  )}
                </div>
                <Badge tone={statusTone(app.status)}>{statusLabel(app.status)}</Badge>
              </div>
              {(app.ansprechpartner || app.kontakt_email) && (
                <div className="mt-2 flex flex-wrap gap-3 text-sm text-muted">
                  {app.ansprechpartner && <span>Kontakt: {app.ansprechpartner}</span>}
                  {app.kontakt_email && (() => {
                    // #500 / #1.5.8-Mailto: Wenn kontakt_email als
                    // "Name <addr@host>" gespeichert wurde, brach das alte
                    // mailto-Link, weil der Mail-Client das ganze Token
                    // nicht parsen kann. buildMailto extrahiert die reine
                    // Adresse; bei einfachen Adressen ist es transparent.
                    const mt = buildMailto({ to: app.kontakt_email });
                    return mt ? (
                      <a href={mt} className="text-sky hover:underline">{app.kontakt_email}</a>
                    ) : (
                      <span>{app.kontakt_email}</span>
                    );
                  })()}
                </div>
              )}
              <div className="mt-1 flex flex-wrap items-center gap-3">
                {app.portal_name && (
                  <span className="text-xs text-muted">Portal: {app.portal_name}</span>
                )}
                {/* #765: Frueher stand hier derselbe Text wie im Stellendetail-
                    Block darunter — zwei Buttons "Stellenanzeige öffnen" mit
                    unterschiedlichen Zielen, ohne erkennbaren Unterschied.
                    Jetzt: bei identischer URL nur EIN Link (dieser hier),
                    bei abweichender URL beide, aber eindeutig beschriftet. */}
                {(() => {
                  const jobUrl = (timelineDialog.entry.job?.url || "").trim();
                  const appUrl = (app.url || "").trim();
                  const url = appUrl || jobUrl;
                  if (!url) return null;
                  const weichtAb = appUrl && jobUrl && appUrl !== jobUrl;
                  return (
                    <a
                      href={sichereAdresse(url)}
                      target="_blank"
                      rel="noopener noreferrer"
                      title={weichtAb ? "Die URL, die beim Erfassen der Bewerbung hinterlegt wurde" : undefined}
                      className="inline-flex items-center gap-1 text-xs text-sky hover:underline"
                    >
                      <ExternalLink size={12} />
                      {weichtAb ? "Anzeige zum Bewerbungszeitpunkt" : "Stellenanzeige öffnen"}
                    </a>
                  );
                })()}
              </div>
              <div className="mt-1 flex items-center gap-2">
                {app.applied_at && (
                  <span className="text-xs text-muted">Beworben am: {formatDate(app.applied_at)}</span>
                )}
                {app.is_imported ? <Badge tone="neutral">Importiert</Badge> : null}
              </div>

              {/* Inline edit section (#134) */}
              <details className="mt-3 border-t border-white/[0.06] pt-3">
                <summary className="cursor-pointer text-sm font-medium text-muted hover:text-ink flex items-center gap-1.5">
                  <Pencil size={13} />
                  Bewerbung bearbeiten
                </summary>
                <div className="mt-3 grid gap-3 sm:grid-cols-2">
                  {[
                    { key: "title", label: "Stellentitel" },
                    { key: "company", label: "Firma (Endkunde)" },
                    { key: "vermittler", label: "Vermittler" },
                    { key: "endkunde", label: "Endkunde" },
                    { key: "ansprechpartner", label: "Ansprechpartner" },
                    { key: "kontakt_email", label: "Kontakt-E-Mail" },
                    { key: "gehaltsvorstellung", label: "Gehaltsvorstellung", placeholder: "z.B. 65.000€/Jahr, 850€/Tag" },
                    { key: "final_salary", label: "Tatsächliches Gehalt (nach Zusage)", placeholder: "z.B. 72.000€/Jahr" },
                    { key: "portal_name", label: "Portal" },
                    { key: "url", label: "URL" },
                  ].map(({ key, label, placeholder }) => (
                    <Field key={key} label={label}>
                      <TextInput
                        defaultValue={app[key] || ""}
                        placeholder={placeholder || ""}
                        onBlur={async (e) => {
                          const newVal = e.target.value;
                          if (newVal === (app[key] || "")) return;
                          try {
                            await putJson(`/api/applications/${app.id}`, { [key]: newVal });
                            await reloadTimeline(app.id);
                            pushToast(`${label} aktualisiert.`, "success");
                          } catch (err) {
                            pushToast(`Fehler: ${err.message}`, "danger");
                          }
                        }}
                      />
                    </Field>
                  ))}
                  <Field label="Stellenart">
                    <SelectInput
                      value={app.job_employment_type || ""}
                      onChange={async (e) => {
                        const newVal = e.target.value;
                        try {
                          await putJson(`/api/applications/${app.id}`, { employment_type: newVal });
                          await reloadTimeline(app.id);
                          pushToast("Stellenart aktualisiert.", "success");
                        } catch (err) {
                          pushToast(`Fehler: ${err.message}`, "danger");
                        }
                      }}
                    >
                      {/* #1301: alle Formen aus derselben Liste wie die Stelle; ohne Angabe kein stilles "Festanstellung" */}
                      {!app.job_employment_type ? <option value="">Nicht angegeben</option> : null}
                      {Object.entries(ANSTELLUNGSFORM_TEXT).map(([wert, text]) => <option key={wert} value={wert}>{text}</option>)}
                    </SelectInput>
                  </Field>
                  <Field label="Bewerbungsdatum">
                    <DatumFeld
                      beimVerlassen
                      value={(app.applied_at || "").slice(0, 10)}
                      onChange={async (newVal) => {
                        if (newVal === (app.applied_at || "").slice(0, 10)) return;
                        try {
                          try {
                            await putJson(`/api/applications/${app.id}`, { applied_at: newVal });
                          } catch (err) {
                            // #1339: ein unplausibles Datum wird nachgefragt
                            const frage = datumRueckfrage(err);
                            if (!frage) throw err;
                            if (!(await bestaetigen({ titel: "Bewerbungsdatum prüfen", text: frage, ja: "Datum stimmt", gefahr: false }))) {
                              e.target.value = (app.applied_at || "").slice(0, 10);
                              return;
                            }
                            await putJson(`/api/applications/${app.id}`, { applied_at: newVal, datum_bestaetigt: true });
                          }
                          await reloadTimeline(app.id);
                          pushToast("Bewerbungsdatum aktualisiert.", "success");
                        } catch (err) {
                          pushToast(`Fehler: ${err.message}`, "danger");
                        }
                      }}
                    />
                  </Field>
                  <Field label="Importiert">
                    <label className="flex items-center gap-2 cursor-pointer mt-2">
                      <input
                        type="checkbox"
                        defaultChecked={!!app.is_imported}
                        onChange={async (e) => {
                          try {
                            await putJson(`/api/applications/${app.id}`, { is_imported: e.target.checked ? 1 : 0 });
                            await reloadTimeline(app.id);
                            pushToast(e.target.checked ? "Als importiert markiert." : "Import-Markierung entfernt.", "success");
                          } catch (err) {
                            pushToast(`Fehler: ${err.message}`, "danger");
                          }
                        }}
                        className="rounded border-white/20 bg-white/5 text-sky focus:ring-sky/30"
                      />
                      <span className="text-sm text-muted">Bewerbung existierte vor PBP</span>
                    </label>
                  </Field>
                </div>
              </details>

              <div className="mt-4 flex flex-wrap items-end gap-3 border-t border-white/[0.06] pt-4">
                <Field className="min-w-[14rem] flex-1" label="Status direkt ändern">
                  <SelectInput
                    value={timelineStatusDraft}
                    onChange={(event) => updateTimelineStatus(event.target.value)}
                  >
                    {STATUS_OPTIONS.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </SelectInput>
                </Field>
                <p className="pb-2 text-xs text-muted">
                  Der Status wird sofort gespeichert und als Timeline-Eintrag protokolliert.
                </p>
              </div>
            </Card>
            );
          })()}

          {/* Job details with full description */}
          {timelineDialog.entry?.job ? (
            <Card data-abschnitt="stelle" className="glass-card-soft rounded-xl shadow-none">
              <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted">Stellendetails</p>
              <h3 className="mt-2 text-base font-semibold text-ink">{timelineDialog.entry.job.title}</h3>
              <p className="text-sm text-muted"><FirmaLink name={timelineDialog.entry.job.company} />{timelineDialog.entry.job.location ? ` — ${timelineDialog.entry.job.location}` : ""}</p>
              <div className="mt-2 flex flex-wrap gap-2">
                <Badge tone="sky">{timelineDialog.entry.job.source || "Quelle"}</Badge>
                <Badge tone="amber">{punkteText(timelineDialog.entry.job)}</Badge>
                {timelineDialog.entry.job.remote_level && timelineDialog.entry.job.remote_level !== "unbekannt" ? <Badge tone="success">{klartext(timelineDialog.entry.job.remote_level)}</Badge> : null}
              </div>
              {timelineDialog.entry.job.salary_min ? (
                <p className="mt-2 text-sm text-ink">
                  Gehalt: {formatCurrency(timelineDialog.entry.job.salary_min)}{timelineDialog.entry.job.salary_max ? ` bis ${formatCurrency(timelineDialog.entry.job.salary_max)}` : ""}{timelineDialog.entry.job.salary_estimated ? " (geschätzt)" : ""}
                </p>
              ) : null}
              {/* #765: genau ein Link je Bedeutung. Dieser zeigt immer die
                  AKTUELL verknuepfte Stelle (nach #764 dieselbe, die auch das
                  MCP-Tool liefert). Er entfaellt, wenn die Bewerbung oben
                  bereits denselben Link zeigt. */}
              {(() => {
                const link = jobLinkInfo(timelineDialog.entry.job);
                const appUrl = (timelineDialog.entry.application?.url || "").trim();
                if (link.art === "keine") {
                  return (
                    <p className="mt-2 text-xs text-amber">
                      Zu dieser Stelle ist kein Link hinterlegt.
                    </p>
                  );
                }
                const weichtAb = appUrl && appUrl !== link.url;
                if (appUrl && !weichtAb) return null; // oben schon gezeigt
                return (
                  <div className="mt-2">
                    <a
                      href={sichereAdresse(link.url)}
                      target="_blank"
                      rel="noopener noreferrer"
                      title={weichtAb ? "Die aktuell verknüpfte Ausschreibung (z. B. nach einem Repost)" : undefined}
                      className="inline-flex items-center gap-1 text-sm text-sky hover:underline"
                    >
                      {weichtAb ? "Aktuelle Ausschreibung" : link.label}
                    </a>
                    {link.hinweis ? (
                      <p className="mt-1 text-xs text-amber">{link.hinweis}</p>
                    ) : null}
                  </div>
                );
              })()}
              {timelineDialog.entry.job.description && (
                <details className="mt-3">
                  <summary className="cursor-pointer text-sm font-medium text-muted hover:text-ink">Stellenbeschreibung anzeigen</summary>
                  <div className="mt-2 max-h-60 overflow-y-auto rounded-lg bg-white/[0.02] p-3 text-sm text-muted whitespace-pre-wrap">
                    {timelineDialog.entry.job.description}
                  </div>
                </details>
              )}
            </Card>
          ) : null}

          {/* #463: Firmen-Recherche-Sektion */}
          {/* #673: Strukturierte Recherchen (research_notes-Tabelle, alle Kategorien) */}
          {timelineDialog.entry?.application ? (
            <Card className="glass-card-soft rounded-xl shadow-none">
              <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted">
                Recherchen
              </p>
              {Array.isArray(timelineDialog.entry.recherchen) && timelineDialog.entry.recherchen.length > 0 ? (
                <div className="mt-2 space-y-2">
                  {timelineDialog.entry.recherchen.map((r) => (
                    <details
                      key={r.id}
                      className="rounded-lg border border-white/5 bg-white/[0.02] px-3 py-2"
                    >
                      <summary className="flex cursor-pointer items-center justify-between gap-2 text-xs">
                        <span className="font-semibold text-ink/90">
                          {RESEARCH_LABELS[r.kategorie] || r.kategorie}
                        </span>
                        <span className="text-xs text-muted">{r.datum}</span>
                      </summary>
                      <p className="mt-2 whitespace-pre-wrap text-sm text-ink/80">{r.text}</p>
                    </details>
                  ))}
                </div>
              ) : (
                <p className="mt-2 text-xs text-muted">
                  {/* G65 (#1087 D2): keine Werkzeugnamen im Dialog. */}
                  Noch keine Recherchen gespeichert. Bitte Claude, die Firma zu
                  recherchieren oder die Stelle mit deinem Profil abzugleichen —
                  das Ergebnis erscheint dann hier.
                </p>
              )}
            </Card>
          ) : null}

          {/* v1.7.70 (#956): haengt an der BEWERBUNG, nicht an der
              Stelle. Vorher war die Bedingung `entry?.job` — und
              gemessen (#986) haben **44 von 99 Bewerbungen gar keine
              verknuepfte Stelle**. Fuer fast die Haelfte des Bestands
              war der Eingabeweg damit unsichtbar, und der Server wies
              ihn zusaetzlich mit HTTP 400 ab. Gespeichert wird an der
              Bewerbung; eine Stelle ist dafuer nicht noetig. */}
          {timelineDialog.entry?.application ? (
            <Card className="glass-card-soft rounded-xl shadow-none">
              {/* #958: Lesen steht vor Schreiben. Das Eingabefeld ist
                  zugeklappt — der Normalfall ist Nachlesen, nicht
                  Tippen. Vorher stand ein leeres sechszeiliges Feld
                  ueber den gespeicherten Recherchen, und der Nutzer
                  hielt sie fuer nicht gespeichert. */}
              {/* Der Kopier-Knopf steht AUSSERHALB des Aufklappers:
                  in einem <summary> wuerde jeder Klick darauf das
                  Aufklappen ausloesen, und der Nutzer bekaeme eine
                  Nebenwirkung, die er nicht gemeint hat. */}
              <div className="flex items-center justify-between gap-2">
                <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted">Firmen-Recherche</p>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    // v1.7.0-beta.24 (#587): Aktuellster Firmen-Stand zuerst.
                    // Vorher zog `job.company` Vorrang — die Stelle wird aber
                    // beim Anlegen "eingefroren" und veraltet, sobald Vermittler
                    // den Endkunden bestaetigt. Jetzt:
                    //   1. application.endkunde (verbindlichster Wert wenn gesetzt)
                    //   2. application.company (User-aktualisierbar)
                    //   3. job.company (Snapshot bei Anlage, kann veralten)
                    const app = timelineDialog.entry.application || {};
                    const firma = (app.endkunde && app.endkunde.trim())
                      || (app.company && app.company.trim())
                      || timelineDialog.entry.job?.company
                      || "";
                    // #958: `firmen_recherche` nimmt seit #674
                    // `bewerbung_id` entgegen und speichert damit im
                    // selben Aufruf. Ohne sie war der kopierte Prompt
                    // ein reiner Lesevorgang — es kam nichts in PBP an,
                    // obwohl das Label "aktualisieren" versprach.
                    const bid = timelineDialog.entry.application?.id || "";
                    // v1.7.120: `firmen_recherche` ist ein WERKZEUG, kein
                    // Workflow. Als "/firmen_recherche ..." lief es in ein
                    // 404 und kam bei Claude als unbekannter Skill an.
                    copyPrompt(werkzeugAufruf(
                      "firmen_recherche",
                      { firma, bewerbung_id: bid },
                      // #1265 A9 (#1200): firmen_recherche wertet nur den eigenen Bestand aus;
                      // was Claude zusaetzlich findet, braucht einen eigenen Speicherweg.
                      `Speichere das Ergebnis an der Bewerbung, nicht nur im Chat. Was du zusätzlich im Netz findest, speichere mit recherche_speichern(text=..., bewerbung_id='${bid}', kategorie='firmenrecherche').`,
                    ));
                  }}
                >
                  <MitClaude>Recherche</MitClaude>
                </Button>
              </div>
              <details className="mt-2">
              <summary className="cursor-pointer text-xs text-muted hover:text-ink">
                Eigene Notiz hinzufügen
              </summary>
              <TextArea
                rows={6}
                value={researchDraft}
                onChange={(event) => setResearchDraft(event.target.value)}
                placeholder="Notizen zur Firma — Kennzahlen, Kultur, News, Ansprechpartner. Claude kann das per Button oben generieren."
                className="mt-2"
              />
              <div className="mt-2 flex justify-end">
                <Button
                  size="sm"
                  /* Der Entwurf startet leer: die Notiz wird als
                     EINTRAG angelegt, nicht als ueberschriebenes Feld.
                     Frueher stand hier der Inhalt von
                     `job.research_notes` — also genau der zweite
                     Speicher, den #956 abgeschafft hat. */
                  disabled={researchSaving || !researchDraft.trim()}
                  onClick={async () => {
                    setResearchSaving(true);
                    try {
                      await putJson(
                        `/api/applications/${timelineDialog.entry.application.id}/research-notes`,
                        { research_notes: researchDraft },
                      );
                      pushToast("Firmen-Recherche gespeichert.", "success");
                      await reloadTimeline(timelineDialog.entry.application.id);
                    } catch (err) {
                      pushToast(`Speichern fehlgeschlagen: ${err.message}`, "danger");
                    } finally {
                      setResearchSaving(false);
                    }
                  }}
                >
                  Speichern
                </Button>
              </div>
              </details>
            </Card>
          ) : null}

          {/* Fit-Analyse (#84) */}
          {timelineDialog.entry?.application?.fit_analyse ? (
            <Card className="glass-card-soft rounded-xl shadow-none">
              <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted">Fit-Analyse</p>
              <div className="mt-2 space-y-1 text-sm">
                {timelineDialog.entry.application.fit_analyse.total_score != null && (
                  <p className="text-ink font-medium">Punkte (Stand dieser Analyse): {scoreText(timelineDialog.entry.application.fit_analyse.total_score)}</p>
                )}
                {timelineDialog.entry.application.fit_analyse.summary && (
                  <p className="text-muted">{timelineDialog.entry.application.fit_analyse.summary}</p>
                )}
                {(timelineDialog.entry.application.fit_analyse.muss_hits || []).length > 0 && (
                  <div className="flex flex-wrap gap-1 mt-1">
                    {timelineDialog.entry.application.fit_analyse.muss_hits.map((k, i) => (
                      <Badge key={i} tone="success">{k}</Badge>
                    ))}
                  </div>
                )}
                {(timelineDialog.entry.application.fit_analyse.risks || []).length > 0 && (
                  <div className="flex flex-wrap gap-1 mt-1">
                    {timelineDialog.entry.application.fit_analyse.risks.map((r, i) => (
                      <Badge key={i} tone="danger">{r}</Badge>
                    ))}
                  </div>
                )}
              </div>
            </Card>
          ) : null}

          {/* Linked documents + Upload zone (#176) */}
          <Card data-abschnitt="dokumente" className="glass-card-soft rounded-xl shadow-none">
            <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted">Dokumente</p>
            {(timelineDialog.entry?.documents || []).length > 0 && (
              <div className="mt-2 grid gap-1.5">
                {timelineDialog.entry.documents.map((doc) => (
                  <a
                    key={doc.id}
                    href={`/api/documents/${doc.id}/download`}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="flex items-center gap-2 text-sm text-ink hover:text-sky transition-colors cursor-pointer rounded-lg px-2 py-1.5 -mx-2 hover:bg-white/[0.04]"
                  >
                    <FileText size={14} className="shrink-0 text-muted" />
                    <span className="truncate">{doc.filename}</span>
                    {doc.doc_type ? <Badge tone="sky">{docTypeLabel(doc.doc_type)}</Badge> : null}
                    <ExternalLink size={12} className="shrink-0 ml-auto text-muted" />
                  </a>
                ))}
              </div>
            )}

            {/* Drag & Drop Upload Zone (#176) */}
            <div
              className="mt-3 border-2 border-dashed border-white/10 rounded-lg p-4 text-center hover:border-sky/30 hover:bg-sky/[0.02] transition-all cursor-pointer"
              onDragOver={(e) => { e.preventDefault(); e.currentTarget.classList.add("border-sky/40", "bg-sky/[0.05]"); }}
              onDragLeave={(e) => { e.currentTarget.classList.remove("border-sky/40", "bg-sky/[0.05]"); }}
              onDrop={async (e) => {
                e.preventDefault();
                e.currentTarget.classList.remove("border-sky/40", "bg-sky/[0.05]");
                const { extractDroppedFiles } = await import("@/file-drop.js");
                const { uploadDocumentFile } = await import("@/document-upload.js");
                const files = await extractDroppedFiles(e.dataTransfer);
                const appId = timelineDialog.entry?.application?.id;
                for (const file of files) {
                  try {
                    // v1.6.9 (#570): applicationId direkt mitgeben — Backend
                    // verknuepft automatisch und dedupliziert per Datei-Hash.
                    const result = await uploadDocumentFile(file, "sonstiges", { applicationId: appId });
                    meldeUpload(file.name, result, appId);
                  } catch (err) {
                    pushToast(`Upload fehlgeschlagen: ${err.message}`, "danger");
                  }
                }
                if (appId) await reloadTimeline(appId);
              }}
              onClick={() => {
                const input = document.createElement("input");
                input.type = "file";
                input.multiple = true;
                input.accept = ".pdf,.docx,.doc,.txt,.msg,.eml";
                input.onchange = async (ev) => {
                  const { uploadDocumentFile } = await import("@/document-upload.js");
                  const appId = timelineDialog.entry?.application?.id;
                  for (const file of ev.target.files) {
                    try {
                      // v1.6.9 (#570): applicationId direkt mitgeben (siehe Drop-Handler oben).
                      const result = await uploadDocumentFile(file, "sonstiges", { applicationId: appId });
                      meldeUpload(file.name, result, appId);
                    } catch (err) {
                      pushToast(`Upload fehlgeschlagen: ${err.message}`, "danger");
                    }
                  }
                  if (appId) await reloadTimeline(appId);
                };
                input.click();
              }}
            >
              <Upload size={20} className="mx-auto text-muted" />
              <p className="mt-1 text-xs text-muted">Datei hierher ziehen oder klicken zum Upload</p>
            </div>

            {/* Link existing document button */}
            {documents.length > 0 && (
              <details className="mt-2">
                <summary className="cursor-pointer text-xs text-muted hover:text-sky flex items-center gap-1">
                  <Link2 size={12} /> Vorhandenes Dokument verknüpfen
                </summary>
                <div className="mt-2 grid gap-1 max-h-40 overflow-y-auto">
                  {documents
                    .filter((d) => !d.linked_application_id)
                    .slice(0, 20)
                    .map((doc) => (
                    <button
                      key={doc.id}
                      className="flex items-center gap-2 text-xs text-ink hover:text-sky rounded px-2 py-1 hover:bg-white/[0.04] text-left w-full"
                      onClick={() => linkDocument(doc.id)}
                    >
                      <FileText size={12} className="shrink-0 text-muted" />
                      <span className="truncate">{doc.filename}</span>
                    </button>
                  ))}
                </div>
              </details>
            )}
          </Card>

          {/* v1.7.0-beta.10 (#563): Beteiligte Personen */}
          <ApplicationContactsSection
            applicationId={timelineDialog.entry?.application?.id}
            pushToast={pushToast}
          />

          {/* v1.7.0-beta.11 (#472): Mehrere Stellen pro Bewerbung */}
          <ApplicationJobsSection
            applicationId={timelineDialog.entry?.application?.id}
            pushToast={pushToast}
          />

          {/* v1.7.0-beta.11 (#568): Aufwand-Uebersicht */}
          <ApplicationAufwandSection
            applicationId={timelineDialog.entry?.application?.id}
            pushToast={pushToast}
          />

          {/* Todos/Tasks for this application (#666 D19) */}
          <Card data-abschnitt="aufgaben" className="glass-card-soft rounded-xl shadow-none">
            <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted">
              <Check size={12} className="mr-1 inline" />
              Aufgaben ({timelineTasks.filter((t) => t.status === "offen").length} offen)
            </p>
            <div className="mt-2 grid gap-1.5">
              {timelineTasks.length === 0 && (
                <p className="text-xs text-muted px-1">Noch keine Aufgaben. Lege unten eine an.</p>
              )}
              {timelineTasks.map((task) => {
                const done = task.status === "erledigt";
                const overdue = !done && task.faellig_am
                  && task.faellig_am < lokalesDatum();
                return (
                  <div key={task.id} className={`flex items-center gap-2 rounded-lg px-3 py-1.5 ${done ? "opacity-50" : overdue ? "bg-coral/10 border border-coral/30" : "bg-white/[0.03] border border-white/5"}`}>
                    {/* #814 (D35): als SCHALTFLAECHE erkennbar — der blasse
                        Haken wurde als Statussymbol gelesen, die Funktion
                        galt als nicht vorhanden (belegter Nutzer-Befund). */}
                    <button aria-label={done ? "Wieder öffnen" : "Als erledigt abhaken"}
                      type="button"
                      title={done ? "Wieder öffnen" : "Als erledigt abhaken"}
                      onClick={() => toggleTimelineTask(task)}
                      className={`shrink-0 rounded-md border p-1 transition-colors ${done ? "border-teal/40 bg-teal/15 text-teal" : "border-teal/30 bg-teal/5 text-teal hover:bg-teal/20 hover:text-teal"}`}
                    >
                      <Check size={14} />
                    </button>
                    <span className={`flex-1 min-w-0 truncate text-sm ${done ? "text-muted line-through" : "text-ink"}`}>
                      {task.titel}
                      {task.faellig_am ? (
                        <span className={`ml-2 text-xs ${overdue ? "font-semibold text-coral" : "text-muted"}`}>
                          {overdue ? "überfällig: " : "bis "}{formatDate(task.faellig_am)}
                        </span>
                      ) : null}
                    </span>
                    <button
                      type="button"
                      title="Löschen"
                      onClick={() => deleteTimelineTask(task)}
                      className="shrink-0 rounded-md p-1 text-muted hover:text-coral hover:bg-coral/10 transition-colors"
                    >
                      <Trash2 size={13} />
                    </button>
                  </div>
                );
              })}
            </div>
            <div className="mt-2 flex items-center gap-2">
              <TextInput
                className="flex-1"
                value={newTaskTitle}
                onChange={(event) => setNewTaskTitle(event.target.value)}
                placeholder="Neue Aufgabe (z.B. Gehalt recherchieren)"
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    addTimelineTask();
                  }
                }}
              />
              <DatumFeld
                value={newTaskDue}
                onChange={setNewTaskDue}
                title="Erledigt bis (optional)"
                aria-label="Erledigt bis"
                className="w-32 shrink-0 !px-2 !py-1.5 text-sm"
              />
              <Button aria-label="Aufgabe hinzufügen" type="button" variant="secondary" onClick={addTimelineTask} disabled={!newTaskTitle.trim()}>
                <Plus size={14} />
              </Button>
            </div>
          </Card>

          {/* Meetings for this application (#136) */}
          {timelineMeetings.length > 0 && (
            <Card data-abschnitt="termine" className="glass-card-soft rounded-xl shadow-none">
              <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted">
                <Calendar size={12} className="mr-1 inline" />
                Termine ({timelineMeetings.length})
              </p>
              <div className="mt-2 grid gap-1.5">
                {timelineMeetings.map((m) => {
                  const dt = new Date(m.meeting_date);
                  const isPast = dt < new Date();
                  return (
                    <div key={m.id} className={`flex items-center justify-between gap-2 rounded-lg px-3 py-2 ${isPast ? "opacity-50" : "bg-teal/5 border border-teal/15"}`}>
                      <div className="min-w-0">
                        <p className="text-sm font-medium text-ink">{m.title || "Termin"}</p>
                        <p className="text-xs text-muted">
                          {formatDate(m.meeting_date)} {dt.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" })} Uhr
                          {m.platform && <span className="ml-1 rounded bg-sky/15 px-1 py-px text-xs font-bold text-sky">{m.platform}</span>}
                          {m.location && <span className="ml-1">— {m.location}</span>}
                        </p>
                      </div>
                      <div className="flex shrink-0 items-center gap-1">
                        {/* .ics Export (#261, #263) */}
                        <a href={`/api/meetings/${m.id}/ics`} download
                          className="inline-flex items-center gap-1 rounded bg-white/5 px-2 py-1 text-xs font-semibold text-muted hover:bg-white/10 hover:text-ink"
                          title="Als .ics exportieren">
                          <Download size={10} /> .ics
                        </a>
                        {/* Delete meeting (#266) */}
                        <button
                          onClick={async () => {
                            if (!(await bestaetigen({ text: "Termin wirklich löschen?" }))) return;
                            await deleteRequest(`/api/meetings/${m.id}`);
                            pushToast("Termin gelöscht.", "success");
                            // G57 (#1087 D4): hier stand `loadTimeline()`, das es
                            // nicht gibt — der Toast meldete "gelöscht", der Termin
                            // blieb stehen. Die Termine liegen in eigenem State.
                            setTimelineMeetings((current) => current.filter((x) => x.id !== m.id));
                            setUpcomingMeetings((current) => current.filter((x) => x.id !== m.id));
                          }}
                          className="inline-flex items-center rounded bg-white/5 px-1.5 py-1 text-xs text-muted hover:bg-coral/15 hover:text-coral"
                          title="Termin löschen">
                          <Trash2 size={10} />
                        </button>
                        {m.meeting_url && !isPast && (
                          <a href={sichereAdresse(m.meeting_url)} target="_blank" rel="noopener noreferrer"
                            className="inline-flex items-center gap-1 rounded bg-teal/15 px-2 py-1 text-xs font-semibold text-teal hover:bg-teal/25">
                            <Video size={12} /> Beitreten
                          </a>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </Card>
          )}

          {/* Interview-Reflexionen (#824, D31): direkt an der Bewerbung
              pflegbar — alle Felder optional, mehrere pro Bewerbung. */}
          <Card className="glass-card-soft rounded-xl shadow-none">
            <div className="flex items-center justify-between">
              <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted">
                Interview-Nachbereitung ({timelineReflexionen.length})
              </p>
              {!reflexionForm && (
                <button
                  onClick={() => setReflexionForm({})}
                  className="rounded bg-teal/15 px-2 py-1 text-xs font-semibold text-teal hover:bg-teal/25">
                  + Reflexion
                </button>
              )}
            </div>
            {timelineReflexionen.length > 0 && (
              <div className="mt-2 grid gap-1.5">
                {timelineReflexionen.map((r) => (
                  <div key={r.id} className="rounded-lg border border-white/5 bg-white/[0.03] px-3 py-2">
                    <div className="flex items-center justify-between gap-2">
                      <p className="text-xs text-muted">
                        {formatDate(r.created_at)}
                        {r.gefuehl ? <span className="ml-2 rounded bg-sky/15 px-1 py-px text-xs font-bold text-sky">Gefühl {r.gefuehl}/5</span> : null}
                      </p>
                      <div className="flex shrink-0 gap-1">
                        <button
                          onClick={() => setReflexionForm({ ...r })}
                          className="rounded bg-white/5 px-2 py-0.5 text-xs text-muted hover:bg-white/10 hover:text-ink">
                          Bearbeiten
                        </button>
                        <button
                          onClick={async () => {
                            if (!(await bestaetigen({ text: "Reflexion wirklich löschen?" }))) return;
                            try {
                              await deleteRequest(`/api/reflexionen/${r.id}`);
                              setTimelineReflexionen((prev) => prev.filter((x) => x.id !== r.id));
                            } catch (error) {
                              pushToast(`Löschen fehlgeschlagen: ${error.message}`, "danger");
                            }
                          }}
                          className="rounded bg-white/5 px-1.5 py-0.5 text-xs text-muted hover:bg-coral/15 hover:text-coral">
                          <Trash2 size={10} />
                        </button>
                      </div>
                    </div>
                    {r.was_lief_gut && <p className="mt-1 text-sm text-ink"><span className="text-teal">Gut:</span> {r.was_lief_gut}</p>}
                    {r.was_lief_schlecht && <p className="mt-0.5 text-sm text-ink"><span className="text-coral">Schwierig:</span> {r.was_lief_schlecht}</p>}
                    {r.was_war_ueberraschend && <p className="mt-0.5 text-sm text-ink"><span className="text-sky">Überraschend:</span> {r.was_war_ueberraschend}</p>}
                    {r.next_steps && <p className="mt-0.5 text-sm text-muted">Nächste Schritte: {r.next_steps}</p>}
                    {r.wiederverwendbare_antwort && <p className="mt-0.5 text-xs italic text-muted">Merken: „{r.wiederverwendbare_antwort}"</p>}
                  </div>
                ))}
              </div>
            )}
            {timelineReflexionen.length === 0 && !reflexionForm && (
              <p className="mt-2 text-xs text-muted">
                Noch keine Nachbereitung. Direkt nach dem Gespräch sind zwei Sätze mehr wert als ein perfekter Bericht nächste Woche.
              </p>
            )}
            {reflexionForm && (
              <div className="mt-3 grid gap-2 rounded-lg border border-teal/20 bg-teal/5 p-3">
                {[
                  ["was_lief_gut", "Was lief gut?"],
                  ["was_lief_schlecht", "Wo hat es geknirscht?"],
                  ["was_war_ueberraschend", "Was war überraschend?"],
                  ["next_steps", "Nächste Schritte"],
                  ["wiederverwendbare_antwort", "Eine Antwort, die du wiederverwenden willst"],
                ].map(([feld, label]) => (
                  <label key={feld} className="grid gap-1">
                    <span className="text-xs font-semibold uppercase tracking-wider text-muted">{label}</span>
                    <textarea
                      rows={2}
                      value={reflexionForm[feld] || ""}
                      onChange={(e) => setReflexionForm((f) => ({ ...f, [feld]: e.target.value }))}
                      className="rounded-lg border border-white/10 bg-shell/60 px-2 py-1.5 text-sm text-ink outline-none focus:border-teal/40"
                    />
                  </label>
                ))}
                <label className="flex items-center gap-2">
                  <span className="text-xs font-semibold uppercase tracking-wider text-muted">Bauchgefühl</span>
                  <select
                    value={reflexionForm.gefuehl || ""}
                    onChange={(e) => setReflexionForm((f) => ({ ...f, gefuehl: e.target.value ? Number(e.target.value) : null }))}
                    className="rounded-lg border border-white/10 bg-shell/60 px-2 py-1 text-sm text-ink">
                    <option value="">—</option>
                    {[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n} / 5</option>)}
                  </select>
                  {timelineMeetings.length > 0 && (
                    <>
                      <span className="ml-2 text-xs font-semibold uppercase tracking-wider text-muted">Termin</span>
                      <select
                        value={reflexionForm.meeting_id || ""}
                        onChange={(e) => setReflexionForm((f) => ({ ...f, meeting_id: e.target.value }))}
                        className="min-w-0 flex-1 truncate rounded-lg border border-white/10 bg-shell/60 px-2 py-1 text-sm text-ink">
                        <option value="">nicht zugeordnet</option>
                        {timelineMeetings.map((m) => (
                          <option key={m.id} value={m.id}>{formatDate(m.meeting_date)} — {m.title || "Termin"}</option>
                        ))}
                      </select>
                    </>
                  )}
                </label>
                <div className="flex justify-end gap-2">
                  <button
                    onClick={() => setReflexionForm(null)}
                    className="rounded bg-white/5 px-3 py-1.5 text-xs text-muted hover:bg-white/10">
                    Abbrechen
                  </button>
                  <button
                    onClick={saveReflexion}
                    className="rounded bg-teal/20 px-3 py-1.5 text-xs font-semibold text-teal hover:bg-teal/30">
                    Speichern
                  </button>
                </div>
              </div>
            )}
          </Card>

          {/* Emails for this application (#136) */}
          {timelineEmails.length > 0 && (
            <Card className="glass-card-soft rounded-xl shadow-none">
              <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted">
                <Mail size={12} className="mr-1 inline" />
                E-Mails ({timelineEmails.length})
              </p>
              <div className="mt-2 grid gap-1.5">
                {timelineEmails.map((em) => {
                  const replyTo = em.direction === "ausgang" ? em.recipients : em.sender;
                  const replyMailto = buildReplyMailto(replyTo, em.subject);
                  const partnerMailto = buildMailto({ to: replyTo });
                  return (
                    <div
                      key={em.id}
                      className="flex items-center gap-2 rounded-lg px-3 py-2 border border-white/[0.04] hover:bg-white/[0.06] transition-colors"
                    >
                      <span className={`shrink-0 text-xs ${em.direction === "ausgang" ? "text-sky" : "text-amber"}`}>
                        {em.direction === "ausgang" ? "↗" : "↙"}
                      </span>
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-sm text-ink">{em.subject || "Ohne Betreff"}</p>
                        <p className="text-xs text-muted">
                          {em.direction === "ausgang" ? "An" : "Von"}:{" "}
                          {partnerMailto ? (
                            <a href={partnerMailto} className="text-sky hover:underline">{replyTo}</a>
                          ) : (
                            <span>{replyTo}</span>
                          )}
                          {em.sent_date && <span className="ml-2">{formatDate(em.sent_date)}</span>}
                        </p>
                      </div>
                      {em.detected_status && (
                        <Badge tone={statusTone(em.detected_status)}>{em.detected_status}</Badge>
                      )}
                      {replyMailto && (
                        <a
                          href={replyMailto}
                          className="shrink-0 text-muted hover:text-sky transition-colors"
                          title="Im Mail-Client antworten"
                          aria-label="Im Mail-Client antworten"
                        >
                          <MessageSquareReply size={14} />
                        </a>
                      )}
                      <a
                        href={`/api/emails/${em.id}/download`}
                        download={em.filename || true}
                        className="shrink-0 text-muted hover:text-sky transition-colors"
                        title="E-Mail herunterladen"
                        aria-label="E-Mail herunterladen"
                      >
                        <Download size={14} />
                      </a>
                    </div>
                  );
                })}
              </div>
            </Card>
          )}

          {/* Create meeting manually (#136) */}
          {timelineDialog.entry?.application && (
            <MeetingCreator
              applicationId={timelineDialog.entry.application.id}
              pushToast={pushToast}
              onCreated={async () => {
                const appId = timelineDialog.entry.application.id;
                await reloadTimeline(appId);
                const meetings = await api(`/api/applications/${appId}/meetings`).catch(() => ({ meetings: [] }));
                setTimelineMeetings(meetings?.meetings || []);
              }}
            />
          )}

          {/* Document linking search */}
          <Card className="glass-card-soft rounded-xl shadow-none">
            <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted">Dokument verknüpfen</p>
            <div className="mt-2 relative">
              <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
              <TextInput
                className="!pl-9"
                placeholder="Dokument suchen..."
                value={docSearchQuery}
                onChange={(e) => setDocSearchQuery(e.target.value)}
              />
            </div>
            {docSearchQuery.trim() && (
              <div className="mt-2 max-h-40 overflow-y-auto rounded-lg border border-white/5 bg-white/[0.02]">
                {documents
                  .filter((doc) => {
                    const q = docSearchQuery.toLowerCase();
                    return (doc.filename || "").toLowerCase().includes(q) || (doc.doc_type || "").toLowerCase().includes(q);
                  })
                  .slice(0, 8)
                  .map((doc) => (
                    <button
                      key={doc.id}
                      type="button"
                      className="flex w-full items-center gap-2 px-3 py-2 text-left text-sm text-ink transition-colors hover:bg-white/[0.06]"
                      onClick={() => { linkDocument(doc.id); setDocSearchQuery(""); }}
                    >
                      <Link2 size={14} className="shrink-0 text-teal" />
                      <span className="truncate">{doc.filename}</span>
                      {doc.doc_type ? <span className="ml-auto shrink-0 text-xs text-muted">{docTypeLabel(doc.doc_type)}</span> : null}
                    </button>
                  ))}
                {documents.filter((doc) => {
                  const q = docSearchQuery.toLowerCase();
                  return (doc.filename || "").toLowerCase().includes(q) || (doc.doc_type || "").toLowerCase().includes(q);
                }).length === 0 ? (
                  <p className="px-3 py-2 text-sm text-muted">Kein Dokument gefunden.</p>
                ) : null}
              </div>
            )}
          </Card>

          {/* Add note */}
          <Card className="glass-card-soft rounded-xl shadow-none">
            <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted">Neue Notiz</p>
            <div className="mt-2 flex gap-2">
              <TextArea
                rows={2}
                className="flex-1"
                placeholder="Notiz hinzufügen..."
                value={newNoteText}
                onChange={(e) => setNewNoteText(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) addNote(); }}
              />
              <Button className="shrink-0 self-end" onClick={() => addNote()} disabled={!newNoteText.trim()}>
                <Plus size={14} />
                Hinzufügen
              </Button>
            </div>
          </Card>

          {/* E-Mail & Termin-Einträge aus unified_timeline (#313) */}
          {(timelineDialog.entry?.unified_timeline || []).filter(e => e._source === "email" || e._source === "meeting").length > 0 && (
            <Card className="glass-card-soft rounded-xl shadow-none">
              <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted mb-2">
                Automatische Eintr&auml;ge
              </p>
              <div className="grid gap-1.5">
                {(timelineDialog.entry?.unified_timeline || [])
                  .filter(e => e._source === "email" || e._source === "meeting")
                  .map((entry) => (
                    <div key={entry.id} className="flex items-center gap-2 text-sm">
                      <Badge tone={entry._source === "email" ? "sky" : "success"}>
                        {entry._source === "email" ? "E-Mail" : "Termin"}
                      </Badge>
                      <span className="text-xs text-muted shrink-0">{formatDate(entry.event_date)}</span>
                      <span className="text-ink truncate">{entry.description}</span>
                    </div>
                  ))
                }
              </div>
            </Card>
          )}

          {/* Timeline events */}
          {(timelineDialog.entry?.events || []).length ? (
            <div data-abschnitt="verlauf" className="grid gap-5">
            <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted">Verlauf</p>
            {timelineDialog.entry.events.filter(e => !e.parent_event_id).map((event) => (
              <Card key={`${event.id}-${event.event_date}`} className="glass-card-soft rounded-xl shadow-none">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="space-y-1">
                    <Badge tone={statusTone(event.status || event.event_type)}>{statusLabel(event.status || event.event_type || "notiz")}</Badge>
                    {/* v1.7.0-beta.60 (#631): Inline-Edit fuer Event-Datum */}
                    {editingDateEventId === event.id ? (
                      <div className="flex items-center gap-1">
                        <DatumFeld
                          value={editingDateValue}
                          onChange={(iso) => setEditingDateValue(iso)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") updateEventDate(event.id);
                            if (e.key === "Escape") setEditingDateEventId(null);
                          }}
                          className="text-[12px] px-1 py-0.5 rounded bg-shell/60 border border-line/40 text-ink"
                          autoFocus
                        />
                        <button aria-label="Datum speichern"
                          type="button"
                          className="text-teal hover:text-teal"
                          onClick={() => updateEventDate(event.id)}
                          title="Datum speichern"
                        >
                          <Check size={14} />
                        </button>
                        <button aria-label="Abbrechen"
                          type="button"
                          className="text-muted hover:text-ink"
                          onClick={() => setEditingDateEventId(null)}
                          title="Abbrechen"
                        >
                          <X size={14} />
                        </button>
                      </div>
                    ) : (
                      <button
                        type="button"
                        className="text-[12px] text-muted hover:text-ink hover:underline cursor-pointer"
                        onClick={() => {
                          setEditingDateEventId(event.id);
                          // ISO -> YYYY-MM-DD
                          const iso = event.event_date || "";
                          setEditingDateValue(iso.slice(0, 10));
                        }}
                        title="Datum ändern"
                      >
                        {formatDateTime(event.event_date)}
                      </button>
                    )}
                  </div>
                  <div className="flex-1 min-w-0">
                    {editingNoteId === event.id ? (
                      <div className="flex gap-2">
                        <TextArea
                          rows={2}
                          className="flex-1"
                          value={editingNoteText}
                          onChange={(e) => setEditingNoteText(e.target.value)}
                          onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) updateNote(event.id); }}
                          autoFocus
                        />
                        <div className="flex flex-col gap-1 shrink-0">
                          <button aria-label="Notiz speichern" type="button" className="text-teal hover:text-teal" onClick={() => updateNote(event.id)}><Check size={16} /></button>
                          <button aria-label="Bearbeiten abbrechen" type="button" className="text-muted hover:text-ink" onClick={() => setEditingNoteId(null)}><X size={16} /></button>
                        </div>
                      </div>
                    ) : (
                      <p className="text-sm text-ink">{event.notes || event.text || "Keine Notiz"}</p>
                    )}
                  </div>
                  {(event.event_type === "notiz" || event.status === "notiz") && editingNoteId !== event.id ? (
                    <div className="flex gap-1.5 shrink-0">
                      <button aria-label="Antworten" type="button" className="text-muted hover:text-sky transition-colors" onClick={() => { setReplyingToId(event.id); setReplyText(""); }} title="Antworten"><MessageSquareReply size={14} /></button>
                      <button aria-label="Bearbeiten" type="button" className="text-muted hover:text-ink transition-colors" onClick={() => { setEditingNoteId(event.id); setEditingNoteText(event.notes || event.text || ""); }} title="Bearbeiten"><Pencil size={14} /></button>
                      <button type="button" className="text-muted hover:text-coral transition-colors" onClick={() => deleteNote(event.id)} title="Löschen"><Trash2 size={14} /></button>
                    </div>
                  ) : null}
                </div>
                {/* Reply form (#85) */}
                {replyingToId === event.id && (
                  <div className="ml-8 mt-2 flex gap-2">
                    <TextInput
                      className="flex-1"
                      placeholder="Antwort schreiben..."
                      value={replyText}
                      onChange={(e) => setReplyText(e.target.value)}
                      onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) addNote(event.id); }}
                    />
                    <Button size="sm" onClick={() => addNote(event.id)} disabled={!replyText.trim()}>Antworten</Button>
                    <Button aria-label="Antwort abbrechen" size="sm" variant="ghost" onClick={() => setReplyingToId(null)}><X size={14} /></Button>
                  </div>
                )}
                {/* Replies to this note */}
                {(timelineDialog.entry?.events || []).filter(r => r.parent_event_id === event.id).map((reply) => (
                  <Card key={reply.id} className="ml-8 mt-2 glass-card-soft rounded-lg shadow-none border-l-2 border-sky/20">
                    <div className="flex items-center gap-2">
                      <span className="text-xs text-muted">{formatDateTime(reply.event_date)}</span>
                      <Badge tone="sky">Antwort</Badge>
                    </div>
                    <p className="text-sm text-ink mt-1">{reply.notes || reply.text}</p>
                  </Card>
                ))}
              </Card>
            ))}
            </div>
          ) : (
            <EmptyState title="Keine Timeline-Einträge" description="Für diese Bewerbung liegt noch keine Historie vor." />
          )}
        </div>
      </Modal>

      {/* #455 / v1.5.7: Abschluss-Dialog nach Zusage */}
      <Modal
        open={acceptanceDialog.open}
        title={`Glückwunsch — Abschluss bei ${acceptanceDialog.application?.company || ""}`}
        onClose={() => setAcceptanceDialog({ open: false, application: null, final_salary: "", description: "", start_date: "" })}
        footer={(
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setAcceptanceDialog({ open: false, application: null, final_salary: "", description: "", start_date: "" })}>
              Später
            </Button>
            <Button onClick={confirmAcceptance}>
              Übernehmen und speichern
            </Button>
          </div>
        )}
      >
        <div className="grid gap-3">
          <p className="text-sm text-muted">
            Du hast die Zusage erhalten. Hier ein kleiner Abschluss-Flow:
            Position ins Profil übernehmen, Gehalt festhalten, optional eine Beschreibung ergänzen.
          </p>
          <Field label="Position (wird als aktuelle Stelle angelegt)">
            <TextInput value={acceptanceDialog.application?.title || ""} disabled />
          </Field>
          <Field label="Start-Datum">
            <DatumFeld
              value={acceptanceDialog.start_date || ""}
              onChange={(iso) => setAcceptanceDialog((s) => ({ ...s, start_date: iso }))}
            />
          </Field>
          <Field label="Tatsächliches Gehalt (optional)">
            <TextInput
              placeholder="z.B. 72.000€/Jahr"
              value={acceptanceDialog.final_salary}
              onChange={(e) => setAcceptanceDialog((s) => ({ ...s, final_salary: e.target.value }))}
            />
          </Field>
          <Field label="Beschreibung der Rolle (optional)">
            <TextInput
              placeholder="Kurzbeschreibung, z.B. Verantwortung, Team, Technologie"
              value={acceptanceDialog.description}
              onChange={(e) => setAcceptanceDialog((s) => ({ ...s, description: e.target.value }))}
            />
          </Field>
          <p className="text-xs text-muted">
            Offene Nachfassungen wurden bereits automatisch als hinfällig markiert.
          </p>
        </div>
      </Modal>
    </div>
  );
}


// v1.7.0-beta.11 (#472, #580): Mehrere Stellen pro Bewerbung + Stellen-Vergleich.
function ApplicationJobsSection({ applicationId, pushToast }) {
  const [jobs, setJobs] = useState([]);
  const [adding, setAdding] = useState(false);
  const [available, setAvailable] = useState([]);
  const [search, setSearch] = useState("");
  const [versionLabel, setVersionLabel] = useState("");
  const [compareWith, setCompareWith] = useState(null);

  async function reload() {
    if (!applicationId) return;
    try {
      const data = await fetch(`/api/applications/${applicationId}/jobs`)
        .then((r) => (r.ok ? r.json() : null));
      setJobs(data?.jobs || []);
    } catch {}
  }

  useEffect(() => {
    reload();
  }, [applicationId]);

  async function loadAvailable() {
    try {
      const data = await fetch("/api/jobs?filter=alle&limit=100")
        .then((r) => (r.ok ? r.json() : null));
      setAvailable(data?.jobs || []);
    } catch {}
  }

  async function linkJob(jobHash) {
    try {
      await postJson(`/api/applications/${applicationId}/jobs`, {
        job_hash: jobHash,
        version_label: versionLabel || undefined,
      });
      pushToast("Stelle verknüpft", "success");
      await reload();
      setAdding(false);
      setSearch("");
      setVersionLabel("");
    } catch (err) {
      pushToast(`Verknüpfen fehlgeschlagen: ${err.message}`, "danger");
    }
  }

  async function unlinkJob(jobHash) {
    try {
      await deleteRequest(`/api/applications/${applicationId}/jobs/${encodeURIComponent(jobHash)}`);
      pushToast("Verknüpfung entfernt", "success");
      await reload();
    } catch (err) {
      pushToast(`Entfernen fehlgeschlagen: ${err.message}`, "danger");
    }
  }

  // Wenn nur die primaere Stelle existiert (= bereits ueber applications.job_hash
  // sichtbar), zeigen wir die Sektion nicht — sie waere redundant.
  if (jobs.length <= 1 && !adding) {
    return (
      <Card className="glass-card-soft rounded-xl shadow-none">
        <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted mb-1">
          Verknüpfte Stellen
        </p>
        <p className="text-[12px] text-muted mb-2">
          Falls sich diese Bewerbung auf mehrere Stellen-Varianten bezieht (z.B. Repost,
          Vermittler+Endkunde-Sicht).
        </p>
        <button
          type="button"
          onClick={() => { setAdding(true); loadAvailable(); }}
          className="text-xs text-sky hover:underline inline-flex items-center gap-1"
        >
          <Plus size={11} /> Weitere Stelle verknüpfen
        </button>
      </Card>
    );
  }

  const filteredAvail = search
    ? available.filter((j) =>
        ((j.title || "") + " " + (j.company || ""))
          .toLowerCase()
          .includes(search.toLowerCase()))
    : available;

  return (
    <>
      <Card className="glass-card-soft rounded-xl shadow-none">
        <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted mb-2">
          Verknuepfte Stellen ({jobs.length})
        </p>
        <ul className="space-y-1.5 mb-2">
          {jobs.map((j) => (
            <li key={j.hash} className="flex items-start justify-between gap-2 text-[12px]">
              <div className="flex-1 min-w-0">
                <span className="text-ink font-medium">{j.title}</span>
                {j.link_primary && (
                  <span className="ml-1.5 inline-flex items-center rounded-full bg-teal/15 text-teal px-1.5 py-0.5 text-xs">
                    primär
                  </span>
                )}
                {j.link_version && (
                  <span className="ml-1.5 inline-flex items-center rounded-full bg-sky/15 text-sky px-1.5 py-0.5 text-xs">
                    {j.link_version}
                  </span>
                )}
                <p className="text-muted text-xs">
                  {j.company} · {quelleText(j.source)} · {punkteText(j)}
                </p>
              </div>
              <div className="flex items-center gap-1 shrink-0">
                {jobs.length >= 2 && (
                  <button
                    type="button"
                    onClick={() => setCompareWith(j.hash)}
                    className="text-muted hover:text-sky text-xs"
                    title="Mit anderer Stelle vergleichen"
                  >
                    🆚
                  </button>
                )}
                {!j.link_primary && (
                  <button aria-label="Verknüpfung entfernen"
                    type="button"
                    onClick={() => unlinkJob(j.hash)}
                    className="text-muted hover:text-coral text-xs"
                    title="Verknüpfung entfernen"
                  >
                    <X size={12} />
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
        {!adding && (
          <button
            type="button"
            onClick={() => { setAdding(true); loadAvailable(); }}
            className="text-xs text-muted hover:text-sky inline-flex items-center gap-1"
          >
            <Plus size={11} /> Weitere Stelle
          </button>
        )}
        {adding && (
          <div className="border-t border-white/5 pt-2 mt-2">
            <div className="flex flex-wrap gap-2 mb-2">
              <input
                type="text"
                value={versionLabel}
                onChange={(e) => setVersionLabel(e.target.value)}
                placeholder="Version-Bezeichnung (z.B. Repost, Vermittler-Sicht)"
                className="flex-1 min-w-[200px] rounded border border-white/8 bg-white/[0.03] px-2 py-1 text-[12px] text-ink"
              />
            </div>
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Stelle suchen..."
              className="w-full rounded border border-white/8 bg-white/[0.03] px-2 py-1 text-[12px] text-ink mb-2"
              autoFocus
            />
            <div className="max-h-48 overflow-y-auto space-y-0.5">
              {filteredAvail.slice(0, 15).map((j) => (
                <button
                  key={j.hash}
                  type="button"
                  onClick={() => linkJob(j.hash)}
                  className="w-full text-left px-2 py-1 rounded text-[12px] text-ink hover:bg-white/[0.04]"
                >
                  {j.title}
                  <span className="text-muted ml-1.5">· {j.company}</span>
                </button>
              ))}
            </div>
            <button
              type="button"
              onClick={() => { setAdding(false); setSearch(""); setVersionLabel(""); }}
              className="mt-2 text-xs text-muted hover:text-ink"
            >
              Abbrechen
            </button>
          </div>
        )}
      </Card>
      {compareWith && (
        <StellenVergleichModal
          hashA={jobs.find((j) => j.link_primary)?.hash || jobs[0]?.hash}
          hashB={compareWith}
          onClose={() => setCompareWith(null)}
          pushToast={pushToast}
        />
      )}
    </>
  );
}

// v1.7.0-beta.11 (#580): Stellen-Vergleichs-Modal — strukturierter Diff.
function StellenVergleichModal({ hashA, hashB, onClose, pushToast }) {
  const [data, setData] = useState(null);
  useEffect(() => {
    fetch(`/api/jobs/compare?a=${encodeURIComponent(hashA)}&b=${encodeURIComponent(hashB)}`)
      .then((r) => (r.ok ? r.json() : null))
      .then(setData)
      .catch((err) => pushToast?.(`Vergleich fehlgeschlagen: ${err.message}`, "danger"));
  }, [hashA, hashB]);
  if (!data) {
    return (
      <Modal open title="Stellen-Vergleich" onClose={onClose}>
        <p className="text-sm text-muted">Lade Vergleich...</p>
      </Modal>
    );
  }
  if (data.fehler) {
    return (
      <Modal open title="Stellen-Vergleich" onClose={onClose}>
        <p className="text-sm text-coral">{data.fehler}</p>
      </Modal>
    );
  }
  const a = data.stelle_a;
  const b = data.stelle_b;
  const v = data.vergleich;
  return (
    <Modal open title="Stellen-Vergleich" onClose={onClose}>
      <div className="space-y-3 text-sm">
        <div className="grid grid-cols-2 gap-3">
          {[a, b].map((s, idx) => (
            <div key={idx} className="glass-card p-3">
              <p className="text-xs uppercase text-muted mb-1">
                {idx === 0 ? "Stelle A" : "Stelle B"}
              </p>
              <p className="font-semibold text-ink">{s.title}</p>
              <p className="text-[12px] text-muted">{s.company}</p>
              <div className="mt-2 space-y-0.5 text-xs text-muted">
                <p>Punkte: <span className="text-ink">{punkteText(s)}</span></p>
                <p>Quelle: <span className="text-ink">{quelleText(s.source)}</span></p>
                <p>Standort: <span className="text-ink">{s.location || "—"}</span></p>
                <p>Gehalt: {s.salary_min ? `${s.salary_min}–${s.salary_max || "?"} €` : "—"}</p>
                <p>Status: {s.is_active ? "aktiv" : "aussortiert"}</p>
                <p>Beschreibung: {s.description_length} Zeichen</p>
              </div>
            </div>
          ))}
        </div>

        <div className="glass-card p-3">
          <p className="text-xs uppercase text-muted mb-2">Vergleich</p>
          <div className="space-y-1.5 text-[12px]">
            <p>
              <span className="text-muted">Punkte-Differenz:</span>{" "}
              <span className="font-mono">{v.score_diff > 0 ? "+" : ""}{v.score_diff}</span>{" "}
              <span className="text-muted">(A − B)</span>
            </p>
            <p>
              <span className="text-muted">Beschreibung-Overlap:</span>{" "}
              <span className="font-mono">{v.beschreibung_overlap_pct}%</span>
            </p>
            <p>
              <span className="text-muted">Gleiche Firma:</span>{" "}
              {v.gleiche_firma ? "✓ Ja" : "✗ Nein"}
            </p>
            {v.titel_gemeinsam.length > 0 && (
              <p>
                <span className="text-muted">Titel — gemeinsam:</span>{" "}
                <span className="text-teal">{v.titel_gemeinsam.slice(0, 8).join(", ")}</span>
              </p>
            )}
            {v.titel_nur_a.length > 0 && (
              <p>
                <span className="text-muted">Titel — nur A:</span>{" "}
                <span className="text-amber">{v.titel_nur_a.slice(0, 6).join(", ")}</span>
              </p>
            )}
            {v.titel_nur_b.length > 0 && (
              <p>
                <span className="text-muted">Titel — nur B:</span>{" "}
                <span className="text-amber">{v.titel_nur_b.slice(0, 6).join(", ")}</span>
              </p>
            )}
          </div>
        </div>

        <div className="flex justify-end pt-2 border-t border-white/5">
          <Button size="sm" variant="ghost" onClick={onClose}>Schließen</Button>
        </div>
      </div>
    </Modal>
  );
}

// #1420 B4: Betraege als 63,30 € und die Art als Wort statt als Rohwert.
const KOSTEN_ART = {
  tool: "Tool/Abo",
  pruefung: "Prüfung",
  reise: "Reise",
  fortbildung: "Fortbildung",
  sonstiges: "Sonstiges",
};
function euro(wert) {
  return `${Number(wert || 0).toLocaleString("de-DE", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })} €`;
}
function datumDe(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || "");
  return m ? `${m[3]}.${m[2]}.${m[1]}` : "";
}

// v1.7.0-beta.11 (#568): Aufwand-Uebersicht pro Bewerbung.
function ApplicationAufwandSection({ applicationId, pushToast }) {
  const [data, setData] = useState(null);
  const [costForm, setCostForm] = useState({
    kategorie: "tool",
    betrag_eur: "",
    beschreibung: "",
    datum: heuteIso(),
  });
  const [costsList, setCostsList] = useState([]);
  const [adding, setAdding] = useState(false);

  async function reload() {
    if (!applicationId) return;
    try {
      const sumD = await fetch(`/api/applications/${applicationId}/aufwand`)
        .then((r) => (r.ok ? r.json() : null));
      setData(sumD);
      const costsD = await fetch(`/api/applications/${applicationId}/costs`)
        .then((r) => (r.ok ? r.json() : null));
      setCostsList(costsD?.costs || []);
    } catch {}
  }

  useEffect(() => {
    reload();
  }, [applicationId]);

  async function addCost() {
    const betrag = parseFloat(costForm.betrag_eur);
    if (!betrag || betrag <= 0) {
      pushToast("Betrag muss > 0 sein", "danger");
      return;
    }
    try {
      await postJson(`/api/applications/${applicationId}/costs`, {
        kind: costForm.kategorie,
        amount: betrag,
        description: costForm.beschreibung,
        incurred_at: costForm.datum || heuteIso(),
      });
      pushToast(`${euro(betrag)} erfasst`, "success");
      setCostForm({ kategorie: "tool", betrag_eur: "", beschreibung: "", datum: heuteIso() });
      setAdding(false);
      await reload();
    } catch (err) {
      pushToast(`Erfassen fehlgeschlagen: ${err.message}`, "danger");
    }
  }

  async function deleteCost(id) {
    try {
      await deleteRequest(`/api/costs/${id}`);
      await reload();
    } catch (err) {
      pushToast(`Nicht gelöscht: ${err.message}`, "danger");
    }
  }

  if (!data) return null;
  const hasAnyCost =
    (data.kosten_summe_eur > 0) ||
    (data.reisekosten_brutto_eur > 0) ||
    (data.termine_anzahl > 0);

  return (
    <Card className="glass-card-soft rounded-xl shadow-none">
      <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted mb-2">
        Aufwand für diese Bewerbung
      </p>
      {!hasAnyCost && !adding && (
        <p className="text-[12px] text-muted mb-2">
          Trage Reisekosten, Tool-Abos oder Prüfungs-Gebühren ein — für einen
          ehrlichen Blick auf den realen Aufwand pro Bewerbung.
        </p>
      )}
      {hasAnyCost && (
        <div className="grid grid-cols-2 gap-2 mb-2 text-xs">
          {data.termine_anzahl > 0 && (
            <div>
              <p className="text-muted">Termine</p>
              <p className="text-ink font-medium">{data.termine_anzahl}</p>
            </div>
          )}
          {data.termine_dauer_min_summe > 0 && (
            <div>
              <p className="text-muted">Dauer (gesamt)</p>
              <p className="text-ink font-medium">{Math.round(data.termine_dauer_min_summe / 60)} h</p>
            </div>
          )}
          {data.vorbereitungszeit_min_summe > 0 && (
            <div>
              <p className="text-muted">Vorbereitung</p>
              <p className="text-ink font-medium">{Math.round(data.vorbereitungszeit_min_summe / 60)} h</p>
            </div>
          )}
          {data.reisekosten_brutto_eur > 0 && (
            <div>
              <p className="text-muted">Reisekosten netto</p>
              <p className="text-ink font-medium">{euro(data.reisekosten_netto_eur)}</p>
            </div>
          )}
          {data.kosten_summe_eur > 0 && (
            <div>
              <p className="text-muted">Sonstige Kosten</p>
              <p className="text-ink font-medium">{euro(data.kosten_summe_eur)}</p>
            </div>
          )}
        </div>
      )}

      {costsList.length > 0 && (
        <ul className="space-y-1 mb-2 border-t border-white/5 pt-2">
          {costsList.map((c) => (
            <li key={c.id} className="flex items-center justify-between text-xs">
              <div className="flex-1 min-w-0">
                <span className="text-ink font-mono">{euro(c.amount)}</span>
                <span className="ml-1.5 text-muted">{KOSTEN_ART[c.kind] || klartext(c.kind)}</span>
                {c.incurred_at && (
                  <span className="ml-1.5 text-muted">{datumDe(c.incurred_at)}</span>
                )}
                {c.description && (
                  <span className="ml-1.5 text-muted truncate">— {c.description}</span>
                )}
              </div>
              <button aria-label="Kosten löschen"
                type="button"
                onClick={() => deleteCost(c.id)}
                className="text-muted hover:text-coral text-xs shrink-0"
              >
                <X size={11} />
              </button>
            </li>
          ))}
        </ul>
      )}

      {adding ? (
        <div className="border-t border-white/5 pt-2 space-y-1.5">
          <div className="flex flex-wrap gap-2">
            <select
              value={costForm.kategorie}
              onChange={(e) => setCostForm({ ...costForm, kategorie: e.target.value })}
              className="rounded border border-white/8 bg-white/[0.03] px-2 py-1 text-[12px] text-ink"
            >
              <option value="tool">Tool/Abo</option>
              <option value="pruefung">Prüfung</option>
              <option value="reise">Reise</option>
              <option value="fortbildung">Fortbildung</option>
              <option value="sonstiges">Sonstiges</option>
            </select>
            <DatumFeld
              aria-label="Datum der Kosten"
              value={costForm.datum}
              onChange={(iso) => setCostForm({ ...costForm, datum: iso })}
              className="rounded border border-white/8 bg-white/[0.03] px-2 py-1 text-[12px] text-ink"
            />
            <input
              type="number"
              step="0.01"
              value={costForm.betrag_eur}
              onChange={(e) => setCostForm({ ...costForm, betrag_eur: e.target.value })}
              placeholder="EUR"
              className="w-20 rounded border border-white/8 bg-white/[0.03] px-2 py-1 text-[12px] text-ink"
            />
            <input
              type="text"
              value={costForm.beschreibung}
              onChange={(e) => setCostForm({ ...costForm, beschreibung: e.target.value })}
              placeholder="z.B. LinkedIn Premium 1 Monat"
              className="flex-1 min-w-[150px] rounded border border-white/8 bg-white/[0.03] px-2 py-1 text-[12px] text-ink"
            />
            <button
              type="button"
              onClick={addCost}
              className="rounded bg-sky/15 text-sky px-2 py-1 text-xs hover:bg-sky/25"
            >
              Speichern
            </button>
            <button
              type="button"
              onClick={() => setAdding(false)}
              className="text-xs text-muted hover:text-ink"
            >
              Abbrechen
            </button>
          </div>
        </div>
      ) : (
        <button
          type="button"
          onClick={() => setAdding(true)}
          className="text-xs text-muted hover:text-sky inline-flex items-center gap-1"
        >
          <Plus size={11} /> Kosten erfassen
        </button>
      )}
    </Card>
  );
}

// v1.7.0-beta.10 (#563): Beteiligte Personen pro Bewerbung.
// Empty State erklaert was es ist. Add-Button oeffnet Inline-Suche oder
// Direkt-Anlage-Dialog.
function ApplicationContactsSection({ applicationId, pushToast }) {
  const { navigateTo } = useApp();
  const [contacts, setContacts] = useState([]);
  const [allContacts, setAllContacts] = useState([]);
  const [adding, setAdding] = useState(false);
  const [search, setSearch] = useState("");
  const [linkRole, setLinkRole] = useState("recruiter");
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState("");

  const ROLES = KONTAKTROLLEN.filter((r) => !["headhunter", "sonstiges"].includes(r.value))
    .map((r) => ({ v: r.value, l: r.label }));

  async function reload() {
    if (!applicationId) return;
    try {
      const data = await fetch(`/api/applications/${applicationId}/contacts`)
        .then((r) => (r.ok ? r.json() : null));
      setContacts(data?.contacts || []);
    } catch {}
  }

  async function loadAllContacts() {
    try {
      const data = await fetch("/api/contacts").then((r) => (r.ok ? r.json() : null));
      setAllContacts(data?.contacts || []);
    } catch {}
  }

  useEffect(() => {
    reload();
  }, [applicationId]);

  async function linkExisting(contactId) {
    try {
      await postJson(`/api/contacts/${contactId}/links`, {
        target_kind: "application",
        target_id: applicationId,
        role: linkRole,
      });
      pushToast("Verknüpft", "success");
      await reload();
      setAdding(false);
      setSearch("");
    } catch (err) {
      pushToast(`Verknüpfen fehlgeschlagen: ${err.message}`, "danger");
    }
  }

  async function createAndLink() {
    if (!newName.trim()) return;
    setCreating(true);
    try {
      const created = await postJson("/api/contacts", {
        full_name: newName.trim(),
        tags: [linkRole],
      });
      if (created?.id) {
        await postJson(`/api/contacts/${created.id}/links`, {
          target_kind: "application",
          target_id: applicationId,
          role: linkRole,
        });
        pushToast(`„${newName}" angelegt und verknüpft`, "success");
        setNewName("");
        setAdding(false);
        await reload();
      }
    } catch (err) {
      pushToast(`Anlegen fehlgeschlagen: ${err.message}`, "danger");
    } finally {
      setCreating(false);
    }
  }

  async function unlink(linkId) {
    try {
      await deleteRequest(`/api/contacts/links/${linkId}`);
      pushToast("Entfernt", "success");
      await reload();
    } catch (err) {
      pushToast(`Entfernen fehlgeschlagen: ${err.message}`, "danger");
    }
  }

  const filteredAll = search
    ? allContacts.filter((c) =>
        (c.full_name + " " + (c.email || "") + " " + (c.company || ""))
          .toLowerCase()
          .includes(search.toLowerCase())
      )
    : allContacts;

  return (
    <Card data-abschnitt="personen" className="glass-card-soft rounded-xl shadow-none">
      <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted mb-2">
        Beteiligte Personen
      </p>

      {contacts.length === 0 && !adding && (
        <div className="text-center py-4 text-muted">
          <p className="text-[12px] mb-2">
            Noch niemand verknüpft. Wer war beim Interview dabei? Wer hat angeschrieben?
          </p>
          <button
            type="button"
            onClick={() => { setAdding(true); loadAllContacts(); }}
            className="text-[12px] text-sky hover:underline inline-flex items-center gap-1"
          >
            <Plus size={12} /> Person hinzufügen
          </button>
        </div>
      )}

      {contacts.length > 0 && (
        <ul className="space-y-1.5 mb-2">
          {contacts.map((c) => (
            <li key={c.link_id} className="flex items-center justify-between gap-2 text-[12px]">
              <div className="flex-1 min-w-0">
                {/* #1171 (G85): der Name fuehrt zur Person (Karte mit allen Verknuepfungen), er war reiner Text. */}
                <button type="button" data-person-sprung={c.id} title={SPRUNG_WORT.kontakt}
                  className="text-ink font-medium underline-offset-2 hover:text-sky hover:underline"
                  onClick={() => { const z = zuKontakt(c.id); if (z) navigateTo(z.seite, z.intent); }}>
                  {c.full_name}
                </button>
                {c.link_role && (
                  <span className="ml-1.5 inline-flex items-center rounded-full bg-sky/15 text-sky px-1.5 py-0.5 text-xs">
                    {kontaktrolleText(c.link_role)}
                  </span>
                )}
                {c.company && (
                  <span className="ml-1.5 text-muted text-xs">{c.company}</span>
                )}
              </div>
              <button aria-label="Verknüpfung entfernen"
                type="button"
                onClick={() => unlink(c.link_id)}
                className="text-muted hover:text-coral text-xs"
                title="Verknüpfung entfernen"
              >
                <X size={12} />
              </button>
            </li>
          ))}
        </ul>
      )}

      {!adding && contacts.length > 0 && (
        <button
          type="button"
          onClick={() => { setAdding(true); loadAllContacts(); }}
          className="text-xs text-muted hover:text-sky inline-flex items-center gap-1"
        >
          <Plus size={11} /> Weitere Person
        </button>
      )}

      {adding && (
        <div className="border-t border-white/5 pt-2 mt-2">
          <div className="flex flex-wrap gap-2 mb-2">
            <select
              value={linkRole}
              onChange={(e) => setLinkRole(e.target.value)}
              className="rounded border border-white/8 bg-white/[0.03] px-2 py-1 text-[12px] text-ink"
            >
              {ROLES.map((r) => <option key={r.v} value={r.v}>{r.l}</option>)}
            </select>
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Vorhandenen Kontakt suchen..."
              className="flex-1 min-w-[150px] rounded border border-white/8 bg-white/[0.03] px-2 py-1 text-[12px] text-ink"
              autoFocus
            />
            <button
              type="button"
              onClick={() => { setAdding(false); setSearch(""); setNewName(""); }}
              className="text-xs text-muted hover:text-ink"
            >
              Abbrechen
            </button>
          </div>
          {filteredAll.length > 0 && (
            <div className="max-h-32 overflow-y-auto space-y-0.5 mb-2">
              {filteredAll.slice(0, 10).map((c) => (
                <button
                  key={c.id}
                  type="button"
                  onClick={() => linkExisting(c.id)}
                  className="w-full text-left px-2 py-1 rounded text-[12px] text-ink hover:bg-white/[0.04]"
                >
                  {c.full_name}
                  {c.company && <span className="text-muted ml-1.5">· {c.company}</span>}
                </button>
              ))}
            </div>
          )}
          <div className="text-xs text-muted mb-1">
            Oder neue Person anlegen:
          </div>
          <div className="flex gap-2">
            <input
              type="text"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="Vor- und Nachname"
              className="flex-1 rounded border border-white/8 bg-white/[0.03] px-2 py-1 text-[12px] text-ink"
            />
            <button
              type="button"
              disabled={!newName.trim() || creating}
              onClick={createAndLink}
              className="rounded bg-sky/15 text-sky px-2 py-1 text-[12px] hover:bg-sky/25 disabled:opacity-50"
            >
              {creating ? "..." : "Anlegen"}
            </button>
          </div>
        </div>
      )}
    </Card>
  );
}

function MeetingCreator({ applicationId, pushToast, onCreated }) {
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState("Vorstellungsgespräch");
  const [date, setDate] = useState("");
  const [time, setTime] = useState("10:00");
  const [url, setUrl] = useState("");
  const [saving, setSaving] = useState(false);

  async function createMeeting() {
    if (!date) {
      pushToast("Bitte ein Datum angeben.", "danger");
      return;
    }
    setSaving(true);
    try {
      const meetingDate = `${date}T${time || "10:00"}:00`;
      await postJson("/api/meetings", {
        application_id: applicationId,
        title,
        meeting_date: meetingDate,
        meeting_url: url || undefined,
        platform: url.includes("teams") ? "teams" : url.includes("zoom") ? "zoom" : url.includes("meet.google") ? "google_meet" : undefined,
      });
      pushToast("Termin erstellt.", "success");
      setOpen(false);
      setTitle("Vorstellungsgespräch");
      setDate("");
      setTime("10:00");
      setUrl("");
      onCreated();
    } catch (err) {
      pushToast(`Termin konnte nicht erstellt werden: ${err.message}`, "danger");
    } finally {
      setSaving(false);
    }
  }

  if (!open) {
    return (
      <button
        type="button"
        className="flex w-full items-center justify-center gap-1.5 rounded-xl border border-dashed border-white/10 px-3 py-2.5 text-[13px] text-muted transition hover:border-teal/30 hover:text-teal"
        onClick={() => setOpen(true)}
      >
        <Calendar size={14} />
        Termin hinzufügen
      </button>
    );
  }

  return (
    <Card className="glass-card-soft rounded-xl shadow-none">
      <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted">
        <Calendar size={12} className="mr-1 inline" />
        Neuer Termin
      </p>
      <div className="mt-2 grid gap-2 sm:grid-cols-2">
        <div>
          <label className="text-xs text-muted">Titel</label>
          <input
            type="text"
            className="mt-0.5 w-full rounded-lg border border-white/10 bg-white/[0.04] px-3 py-1.5 text-sm text-ink"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
        </div>
        <div>
          <label className="text-xs text-muted">Datum</label>
          <DatumFeld
            className="mt-0.5 w-full rounded-lg border border-white/10 bg-white/[0.04] px-3 py-1.5 text-sm text-ink"
            value={date}
            onChange={(iso) => setDate(iso)}
          />
        </div>
        <div>
          <label className="text-xs text-muted">Uhrzeit</label>
          <input
            type="time"
            className="mt-0.5 w-full rounded-lg border border-white/10 bg-white/[0.04] px-3 py-1.5 text-sm text-ink"
            value={time}
            onChange={(e) => setTime(e.target.value)}
          />
        </div>
        <div>
          <label className="text-xs text-muted">Meeting-Link (optional)</label>
          <input
            type="url"
            className="mt-0.5 w-full rounded-lg border border-white/10 bg-white/[0.04] px-3 py-1.5 text-sm text-ink"
            placeholder="https://teams..."
            value={url}
            onChange={(e) => setUrl(e.target.value)}
          />
        </div>
      </div>
      <div className="mt-3 flex gap-2">
        <Button size="sm" onClick={createMeeting} disabled={saving || !date}>
          <Plus size={14} />
          Erstellen
        </Button>
        <Button size="sm" variant="ghost" onClick={() => setOpen(false)}>Abbrechen</Button>
      </div>
    </Card>
  );
}

