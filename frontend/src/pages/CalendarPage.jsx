import { sichereAdresse } from "@/lib/webAdresse";
import { bestaetigen } from "@/lib/bestaetigung";
import { lokaleDatumZeit, lokalesDatum, terminEnde } from "@/lib/lokaleZeit";
import { istGanztaegig, istMehrtaegig, letzterTag, liegtImBereich, spannenPosition, termineNachTag, terminZeitText } from "@/lib/terminSpanne";
import { Briefcase, Calendar, CalendarClock, CheckCircle2, ChevronLeft, ChevronRight, ClipboardCheck, Clock, Download, Edit3, ExternalLink, FileText, Filter, List, Lock, MapPin, Palette, Plus, Send, Settings, Trash2, Video, X, XCircle } from "lucide-react";
import { useEffect, useEffectEvent, useState } from "react";

import { api, apiUrl, deleteRequest, postJson, putJson } from "@/api";
import { useApp } from "@/app-context";
import OnboardingHintBanner from "@/components/OnboardingHintBanner";
import VideoVerweis from "@/components/VideoVerweis";
import WegLeiste from "@/components/WegLeiste";
import { terminLeiste } from "@/lib/wegleiste";
import { ClaudeSymbol } from "@/components/MitClaude";
import {
  Badge,
  Button,
  Card,
  CheckboxInput,
  DatumFeld,
  EmptyState,
  Field,
  LinkButton,
  LoadingPanel,
  Modal,
  PageHeader,
  SelectInput,
  TextArea,
  TextInput,
} from "@/components/ui";
import { cn, formatDate, formatDateTime } from "@/utils";

const MEETING_TYPE_LABELS = {
  interview: "Interview",
  zweitgespraech: "2. Gespräch",
  telefoninterview: "Telefoninterview",
  assessment: "Assessment",
  kennenlernen: "Kennenlernen",
  followup: "Nachfassen",
  sonstiges: "Termin",
};

function meetingTypeLabel(type) {
  return MEETING_TYPE_LABELS[type] || type || "Termin";
}

function isPast(dateStr) {
  if (!dateStr) return false;
  const d = new Date(dateStr);
  const now = new Date();
  if (d.toDateString() === now.toDateString()) return false;
  return d < now;
}

// #1496: vorbei ist ein Termin erst nach seinem letzten Tag (heute zaehlt nie als vorbei)
function terminVorbei(m) {
  const letzter = letzterTag(m);
  if (!letzter) return isPast(m.meeting_date);
  return letzter < lokalesDatum();
}

function isToday(dateStr) {
  if (!dateStr) return false;
  const d = new Date(dateStr);
  const now = new Date();
  return d.toDateString() === now.toDateString();
}

const LOG_CATEGORIES = [
  { key: "termine", label: "Termine", icon: CalendarClock, color: "sky" },
  { key: "bewerbungen", label: "Bewerbungen", icon: Send, color: "emerald" },
  { key: "followups", label: "Nachfassen", icon: ClipboardCheck, color: "amber" },
  { key: "dokumente", label: "Dokumente", icon: FileText, color: "violet" },
];

const LOG_CATEGORY_COLORS = {
  termine: "bg-sky/10 text-sky",
  bewerbungen: "bg-emerald-500/10 text-emerald-400",
  followups: "bg-amber/10 text-amber",
  dokumente: "bg-violet-500/10 text-violet-400",
};

function loadLogCategories() {
  try {
    const stored = localStorage.getItem("pbp-calendar-categories");
    if (stored) return JSON.parse(stored);
  } catch { /* ignore */ }
  return { termine: true, bewerbungen: true, followups: true, dokumente: true };
}

// #394: View period helpers
const VIEW_MODES = [
  { id: "woche", label: "Woche" },
  { id: "monat", label: "Monat" },
  { id: "quartal", label: "Quartal" },
  { id: "halbjahr", label: "Halbjahr" },
];

const DAY_NAMES = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"];
const MONTH_NAMES = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"];

function getViewRange(mode, referenceDate) {
  const d = new Date(referenceDate);
  d.setHours(0, 0, 0, 0);
  let start, end;
  if (mode === "woche") {
    const dayOfWeek = d.getDay();
    const diff = dayOfWeek === 0 ? -6 : 1 - dayOfWeek; // Monday start
    start = new Date(d);
    start.setDate(d.getDate() + diff);
    end = new Date(start);
    end.setDate(start.getDate() + 6);
  } else if (mode === "monat") {
    start = new Date(d.getFullYear(), d.getMonth(), 1);
    end = new Date(d.getFullYear(), d.getMonth() + 1, 0);
  } else if (mode === "quartal") {
    const qStart = Math.floor(d.getMonth() / 3) * 3;
    start = new Date(d.getFullYear(), qStart, 1);
    end = new Date(d.getFullYear(), qStart + 3, 0);
  } else {
    // halbjahr
    const hStart = d.getMonth() < 6 ? 0 : 6;
    start = new Date(d.getFullYear(), hStart, 1);
    end = new Date(d.getFullYear(), hStart + 6, 0);
  }
  return { start, end };
}

function navigateViewPeriod(mode, referenceDate, direction) {
  const d = new Date(referenceDate);
  if (mode === "woche") d.setDate(d.getDate() + direction * 7);
  else if (mode === "monat") d.setMonth(d.getMonth() + direction);
  else if (mode === "quartal") d.setMonth(d.getMonth() + direction * 3);
  else d.setMonth(d.getMonth() + direction * 6);
  return d;
}

function formatViewLabel(mode, range) {
  const opts = { day: "2-digit", month: "2-digit", year: "numeric" };
  const fmt = (d) => d.toLocaleDateString("de-DE", opts);
  if (mode === "woche") return `${fmt(range.start)} – ${fmt(range.end)}`;
  if (mode === "monat") return range.start.toLocaleDateString("de-DE", { month: "long", year: "numeric" });
  if (mode === "quartal") {
    const q = Math.floor(range.start.getMonth() / 3) + 1;
    return `Q${q} ${range.start.getFullYear()}`;
  }
  const h = range.start.getMonth() < 6 ? 1 : 2;
  return `H${h} ${range.start.getFullYear()}`;
}

function isInRange(dateStr, range) {
  if (!dateStr) return false;
  const d = new Date(dateStr);
  d.setHours(0, 0, 0, 0);
  return d >= range.start && d <= range.end;
}

// Empty meeting form
function emptyMeeting(dateStr) {
  const date = dateStr || lokaleDatumZeit();
  return {
    title: "", meeting_date: date, meeting_end: "",
    meeting_type: "sonstiges", location: "", notes: "",
    application_id: "", duration_minutes: 60, is_private: false, category_id: "",
  };
}

// #1496: ein gespeicherter Termin im Formular. Beginn und Ende in der Form der
// Eingabefelder („YYYY-MM-DD“ ganztaegig, sonst „YYYY-MM-DDTHH:MM“). Das Feld
// „Bis“ ist nur vorbelegt, wenn es etwas sagt, was die Dauer nicht sagt:
// ganztaegig oder ueber mehrere Tage. Ein Ende am selben Tag kommt aus der Dauer.
function meetingFuerFormular(m) {
  const beginn = String(m.meeting_date || "").replace(" ", "T");
  const ganztaegig = istGanztaegig({ meeting_date: beginn });
  const meeting_date = ganztaegig ? beginn.slice(0, 10) : beginn.slice(0, 16);
  const endeRoh = String(m.meeting_end || "").replace(" ", "T");
  let meeting_end = "";
  if (endeRoh && (ganztaegig || istMehrtaegig({ meeting_date, meeting_end: endeRoh }))) {
    meeting_end = ganztaegig ? endeRoh.slice(0, 10) : endeRoh.slice(0, 16);
  }
  return { ...m, meeting_date, meeting_end, is_private: Boolean(m.is_private) };
}

// #1496: Farbe eines Termins im Raster. Privates ist immer grau.
function terminFarbe(m) {
  if (m.is_private) return "#6b7280";
  return m.category_color || (m.is_follow_up ? "#f59e0b" : "#0ea5e9");
}

// #1496: ein Termin als Balken in einer Tageszelle. Ein mehrtaegiger Termin
// steht an jedem Tag seines Zeitraums; die Balken reichen bis an den
// Zellenrand und sind nur am ersten und letzten Tag abgerundet. Der Titel
// steht am ersten Tag und am ersten Tag jeder Woche (Montag).
// `rand` ist der Innenabstand der Zelle (p-1.5 = 0.375rem, p-2 = 0.5rem).
function TerminBalken({ m, tagKey, wochenbeginn, rand, hasCollision, onClick }) {
  const position = spannenPosition(m, tagKey) || "einzeln";
  const farbe = terminFarbe(m);
  const titel = m.title || "ohne Titel";
  const zeigtTitel = position === "einzeln" || position === "anfang" || wochenbeginn;
  const hinweis = `${m.is_private ? "Privat: " : ""}${titel} — ${terminZeitText(m) || formatDateTime(m.meeting_date)}`;
  // Ueber den Zellenrand und die 1px-Fuge hinaus, damit der Balken durchgeht
  const ueber = `calc(${rand} + 1px)`;
  const stil = { backgroundColor: `${farbe}${m.is_private ? "2e" : "20"}`, color: farbe };
  if (position === "anfang") Object.assign(stil, { width: `calc(100% + ${ueber})`, marginRight: `calc(-1 * ${ueber})` });
  if (position === "mitte") Object.assign(stil, { width: `calc(100% + 2 * ${ueber})`, marginLeft: `calc(-1 * ${ueber})` });
  if (position === "ende") Object.assign(stil, { width: `calc(100% + ${ueber})`, marginLeft: `calc(-1 * ${ueber})` });
  // Kollision: bei einem Zeitraum nur Ober- und Unterkante, sonst zeichnet der Rahmen an jeder Zellgrenze eine Naht
  if (hasCollision && position !== "einzeln") stil.boxShadow = "inset 0 1px 0 #f59e0b80, inset 0 -1px 0 #f59e0b80";
  return (
    <button
      type="button"
      data-termin-balken={position}
      data-privat={m.is_private ? "1" : undefined}
      className={cn(
        "relative block truncate px-1 py-px text-left text-xs font-medium transition-colors hover:brightness-125",
        position === "einzeln" && "w-full rounded",
        position === "anfang" && "rounded-l rounded-r-none",
        position === "mitte" && "rounded-none",
        position === "ende" && "rounded-r rounded-l-none",
        hasCollision && position === "einzeln" && "ring-1 ring-amber/50",
      )}
      style={stil}
      onClick={(e) => { e.stopPropagation(); onClick(m); }}
      title={hinweis}
      aria-label={hinweis}
    >
      {zeigtTitel ? (
        <span className="inline-flex max-w-full items-center gap-1 truncate">
          {m.is_private ? <Lock size={10} className="shrink-0" aria-hidden="true" /> : null}
          <span className="truncate">{titel}</span>
        </span>
      ) : (
        <span aria-hidden="true">&nbsp;</span>
      )}
    </button>
  );
}

// Generate calendar grid days for a single month
function getMonthGrid(year, month) {
  const firstDay = new Date(year, month, 1);
  const lastDay = new Date(year, month + 1, 0);
  const startDow = firstDay.getDay() === 0 ? 6 : firstDay.getDay() - 1; // Monday=0
  const days = [];

  // Padding from previous month
  for (let i = startDow - 1; i >= 0; i--) {
    const d = new Date(year, month, -i);
    days.push({ date: d, isCurrentMonth: false });
  }
  // Current month days
  for (let i = 1; i <= lastDay.getDate(); i++) {
    days.push({ date: new Date(year, month, i), isCurrentMonth: true });
  }
  // Padding to fill last week
  while (days.length % 7 !== 0) {
    const d = new Date(year, month + 1, days.length - startDow - lastDay.getDate() + 1);
    days.push({ date: d, isCurrentMonth: false });
  }
  return days;
}

function dateKey(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

// Calendar grid component for a single month
function MonthGrid({ year, month, meetingsByDate, onDayClick, onMeetingClick, compact, collisionIds }) {
  const days = getMonthGrid(year, month);
  const todayKey = dateKey(new Date());

  return (
    <div>
      {compact && (
        <h3 className="mb-2 text-xs font-semibold text-muted">{MONTH_NAMES[month]} {year}</h3>
      )}
      <div className="grid grid-cols-7 gap-px rounded-xl overflow-hidden border border-white/[0.06]">
        {/* Day name header */}
        {DAY_NAMES.map((name) => (
          <div key={name} className="bg-white/[0.03] px-1 py-1.5 text-center text-xs font-semibold text-muted uppercase">
            {name}
          </div>
        ))}
        {/* Day cells */}
        {days.map((day, idx) => {
          const key = dateKey(day.date);
          const meetings = meetingsByDate[key] || [];
          const today = key === todayKey;
          const past = day.date < new Date() && !today;
          return (
            <div
              key={idx}
              className={cn(
                "relative cursor-pointer transition-colors",
                compact ? "min-h-[2rem] p-0.5" : "min-h-[5rem] p-1.5",
                day.isCurrentMonth ? "bg-white/[0.015]" : "bg-transparent",
                today && "bg-sky/5",
                !today && "hover:bg-white/[0.04]",
              )}
              onClick={() => onDayClick(day.date)}
            >
              <span className={cn(
                "text-xs font-medium",
                today ? "inline-flex h-5 w-5 items-center justify-center rounded-full bg-sky text-shell font-bold" : "",
                !today && day.isCurrentMonth ? (past ? "text-muted" : "text-ink/70") : "",
                !today && !day.isCurrentMonth ? "text-muted" : "",
              )}>
                {day.date.getDate()}
              </span>
              {!compact && meetings.length > 0 && (
                <div className="mt-0.5 space-y-0.5">
                  {meetings.slice(0, 3).map((m) => (
                    <TerminBalken
                      key={m.id}
                      m={m}
                      tagKey={key}
                      wochenbeginn={idx % 7 === 0}
                      rand="0.375rem"
                      hasCollision={collisionIds.has(m.id)}
                      onClick={onMeetingClick}
                    />
                  ))}
                  {meetings.length > 3 && (
                    <span className="block text-xs text-muted px-1">+{meetings.length - 3}</span>
                  )}
                </div>
              )}
              {compact && meetings.length > 0 && (
                <div className="absolute bottom-0.5 left-1/2 flex -translate-x-1/2 gap-0.5">
                  {meetings.slice(0, 3).map((m) => (
                    <span key={m.id} className="inline-block h-1 w-1 rounded-full" style={{ backgroundColor: terminFarbe(m) }} />
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

export default function CalendarPage() {
  const { reloadKey, pushToast, navigateTo, copyPrompt, intent, clearIntent } = useApp();
  const [loading, setLoading] = useState(true);
  const [meetings, setMeetings] = useState([]);
  const [collisions, setCollisions] = useState([]);
  const [nachfassenAnzahl, setNachfassenAnzahl] = useState(0);
  const [categories, setCategories] = useState([]); // meeting categories (#417)
  const [applications, setApplications] = useState([]); // for linking (#418)
  const [filter, setFilter] = useState("all"); // all | upcoming | past
  const [viewMode, setViewMode] = useState("kalender");
  const [calendarView, setCalendarView] = useState("monat"); // #394
  const [viewRef, setViewRef] = useState(new Date()); // reference date for navigation
  const [logCategories, setLogCategories] = useState(loadLogCategories);
  const [activityLog, setActivityLog] = useState([]);
  const [logDays, setLogDays] = useState(90);
  const [logLoading, setLogLoading] = useState(false);
  const [categoryFilter, setCategoryFilter] = useState(() => {
    try {
      const stored = localStorage.getItem("pbp-meeting-cat-filter");
      if (stored) return JSON.parse(stored);
    } catch { /* ignore */ }
    return {};
  });
  const [editMeeting, setEditMeeting] = useState(null);
  // #1262: woher der Sprung zu einem Termin kam (Rückweg der Weg-Leiste) - gilt nur für diesen Termin
  const [terminVon, setTerminVon] = useState({ id: "", von: null });
  const [deleteConfirm, setDeleteConfirm] = useState(null);
  const [categoryManager, setCategoryManager] = useState(false);
  const [newCategory, setNewCategory] = useState({ name: "", color: "#3b82f6", show_in_stats: true });

  // #1177 (G88): ein Sprung mit Kennung (Treffer der Suche, „Zum Termin“, Link `#kalender/<id>`) oeffnet GENAU diesen Termin.
  // Termine mit Bewerbung gehen — wie im Kalender selbst — in deren Timeline (`zuTermin`); hierher kommen die ohne Bewerbung.
  // Der Kalender zeigt dabei den Monat des Termins, damit der Hintergrund zum Fenster passt.
  useEffect(() => {
    if (intent?.page !== "kalender" || !intent.terminId) return;
    const id = String(intent.terminId);
    const von = intent.von || null;
    clearIntent();
    api(`/api/meetings/${encodeURIComponent(id)}`)
      .then((termin) => {
        if (!termin?.id) {
          pushToast("Diesen Termin gibt es nicht mehr.", "amber");
          return;
        }
        const tag = new Date(termin.meeting_date);
        if (!Number.isNaN(tag.getTime())) setViewRef(tag);
        setTerminVon({ id: termin.id, von });
        setEditMeeting({ ...meetingFuerFormular(termin), _isNew: false });
      })
      .catch((fehler) => (fehler?.status === 404
        ? pushToast("Diesen Termin gibt es nicht mehr.", "amber")
        : pushToast("Der Termin konnte nicht geöffnet werden.", "danger")));
  }, [intent]);

  // Listen for sidebar navigation events
  useEffect(() => {
    function handleCalNav(e) {
      const { action } = e.detail || {};
      if (action === "cal-view-kalender") setViewMode("kalender");
      else if (action === "cal-view-log") setViewMode("log");
      else if (action === "cal-period-woche") { setCalendarView("woche"); setViewRef(new Date()); }
      else if (action === "cal-period-monat") { setCalendarView("monat"); setViewRef(new Date()); }
      else if (action === "cal-period-quartal") { setCalendarView("quartal"); setViewRef(new Date()); }
      else if (action === "cal-period-halbjahr") { setCalendarView("halbjahr"); setViewRef(new Date()); }
      else if (action === "cal-filter-all") setFilter("all");
      else if (action === "cal-filter-upcoming") setFilter("upcoming");
      else if (action === "cal-filter-past") setFilter("past");
    }
    document.addEventListener("cal-nav", handleCalNav);
    return () => document.removeEventListener("cal-nav", handleCalNav);
  }, []);

  // Update sidebar active states
  useEffect(() => {
    document.querySelectorAll("[data-cal-action]").forEach((btn) => {
      const action = btn.dataset.calAction;
      const isActive =
        action === `cal-view-${viewMode}` ||
        action === `cal-period-${calendarView}` ||
        action === `cal-filter-${filter}`;
      btn.classList.toggle("bg-white/[0.06]", isActive);
      btn.classList.toggle("text-ink", isActive);
      btn.classList.toggle("text-muted", !isActive);
    });
  }, [viewMode, calendarView, filter]);

  const loadData = useEffectEvent(async () => {
    try {
      const [calData, appsData] = await Promise.all([
        api("/api/meetings/calendar?days=365"),
        api("/api/applications"),
      ]);
      setMeetings(calData?.meetings || []);
      setCollisions(calData?.collisions || []);
      setNachfassenAnzahl(Number(calData?.nachfassen_anzahl || 0));
      setCategories(calData?.categories || []);
      setApplications(appsData?.applications || []);
    } catch (error) {
      pushToast(`Termine konnten nicht geladen werden: ${error.message}`, "danger");
    } finally {
      setLoading(false);
    }
  });

  useEffect(() => { loadData(); }, [reloadKey]);

  const loadActivityLog = useEffectEvent(async () => {
    setLogLoading(true);
    try {
      const activeCats = Object.entries(logCategories).filter(([, v]) => v).map(([k]) => k).join(",");
      const data = await api(`/api/activity-log?days=${logDays}&categories=${activeCats}`);
      setActivityLog(data?.entries || []);
    } catch (error) {
      pushToast(`Aktivitätslog konnte nicht geladen werden: ${error.message}`, "danger");
    } finally {
      setLogLoading(false);
    }
  });

  useEffect(() => {
    if (viewMode === "log") loadActivityLog();
  }, [viewMode, logDays, logCategories, reloadKey]);

  function toggleLogCategory(key) {
    setLogCategories((prev) => {
      const next = { ...prev, [key]: !prev[key] };
      localStorage.setItem("pbp-calendar-categories", JSON.stringify(next));
      return next;
    });
  }

  function toggleCategoryFilter(catId) {
    setCategoryFilter((prev) => {
      const next = { ...prev, [catId]: prev[catId] === false ? true : false };
      localStorage.setItem("pbp-meeting-cat-filter", JSON.stringify(next));
      return next;
    });
  }

  async function confirmDeleteMeeting() {
    if (!deleteConfirm) return;
    try {
      await deleteRequest(`/api/meetings/${deleteConfirm.id}`);
      setMeetings((cur) => cur.filter((m) => m.id !== deleteConfirm.id));
      pushToast("Termin gelöscht", "success");
      setDeleteConfirm(null);
    } catch (error) {
      pushToast(`Fehler: ${error.message}`, "danger");
    }
  }

  async function saveMeeting() {
    if (!editMeeting) return;
    const isNew = editMeeting._isNew;
    const ganztaegig = istGanztaegig(editMeeting);
    const bis = String(editMeeting.meeting_end || "").trim();
    const payload = {
      title: editMeeting.title,
      meeting_date: editMeeting.meeting_date,
      meeting_type: editMeeting.meeting_type,
      location: editMeeting.location || "",
      notes: editMeeting.notes || "",
      application_id: editMeeting.application_id || null,
      is_private: editMeeting.is_private || false,
      duration_minutes: !ganztaegig && !bis && editMeeting.duration_minutes ? Number(editMeeting.duration_minutes) : null,
      category_id: editMeeting.category_id || null,
      // #1496: ohne Bis kein Ende (null leert ein frueheres Ende beim Bearbeiten)
      meeting_end: bis || null,
    };
    // #1496: ein gesetztes Bis zaehlt (ganztaegig, mehrtaegig oder von Hand); die Dauer-Rechnung nur ohne Bis.
    // Beim Bearbeiten ist Bis nur bei ganztaegig/mehrtaegig vorbelegt (meetingFuerFormular), sonst gilt die Dauer.
    if (!bis && payload.duration_minutes && payload.meeting_date) {
      // v1.7.146 (#1140): Ortszeit statt UTC - sonst lag das Ende vor dem Beginn.
      const ende = terminEnde(payload.meeting_date, payload.duration_minutes);
      if (ende) payload.meeting_end = ende;
    }
    try {
      let antwort;
      if (isNew) {
        antwort = await postJson("/api/meetings", payload);
        pushToast("Termin angelegt", "success");
      } else {
        antwort = await putJson(`/api/meetings/${editMeeting.id}`, payload);
        pushToast("Termin aktualisiert", "success");
      }
      // #1496: Hinweise des Servers (Dublette, Überschneidung mit einem privaten Zeitraum) - nie still
      for (const hinweis of Array.isArray(antwort?.hinweise) ? antwort.hinweise : []) {
        if (hinweis) pushToast(String(hinweis), "amber");
      }
      setEditMeeting(null);
      loadData();
    } catch (err) {
      pushToast(`Fehler: ${err.message}`, "danger");
    }
  }

  async function saveNewCategory() {
    if (!newCategory.name.trim()) return;
    try {
      await postJson("/api/meeting-categories", newCategory);
      pushToast(`Kategorie "${newCategory.name}" erstellt`, "success");
      setNewCategory({ name: "", color: "#3b82f6", show_in_stats: true });
      loadData();
    } catch (err) {
      pushToast(`Fehler: ${err.message}`, "danger");
    }
  }

  async function deleteCategory(cat) {
    if (cat.is_system) { pushToast("Systemkategorien können nicht gelöscht werden", "danger"); return; }
    const confirmed = (await bestaetigen({ text: `Kategorie "${cat.name}" löschen? Bestehende Termine werden entkoppelt.` }));
    if (!confirmed) return;
    try {
      await deleteRequest(`/api/meeting-categories/${cat.id}`, {});
      pushToast(`Kategorie "${cat.name}" gelöscht`, "success");
      loadData();
    } catch (err) {
      pushToast(`Fehler: ${err.message}`, "danger");
    }
  }

  async function updateCategory(cat, data) {
    try {
      await putJson(`/api/meeting-categories/${cat.id}`, data);
      loadData();
    } catch (err) {
      pushToast(`Fehler: ${err.message}`, "danger");
    }
  }

  const collisionIds = new Set(collisions.flatMap((c) => [c.meeting_1, c.meeting_2]));
  const viewRange = getViewRange(calendarView, viewRef);

  // Filter meetings for calendar grid
  const filtered = meetings.filter((m) => {
    if (m.is_follow_up && !logCategories.followups) return false;
    if (!m.is_follow_up && !logCategories.termine) return false;
    if (m.category_id && categoryFilter[m.category_id] === false) return false;
    // Apply time filter — #1496: ein Zeitraum ist erst vorbei, wenn sein letzter Tag vorbei ist
    if (filter === "upcoming" && terminVorbei(m)) return false;
    if (filter === "past" && !terminVorbei(m)) return false;
    return true;
  });

  // Group meetings by date for calendar grid — #1496: ein mehrtaegiger Termin an jedem seiner Tage
  const meetingsByDate = termineNachTag(filtered);

  // Filtered meetings that are in the current view range (for the list below the grid).
  // #1496: auch eine Abwesenheit, die vor dem Zeitraum begann und hineinreicht; sie steht am ersten Tag des Zeitraums.
  const rangeStartKey = dateKey(viewRange.start);
  const rangeEndKey = dateKey(viewRange.end);
  const rangeFiltered = filtered.filter((m) => (
    istMehrtaegig(m) ? liegtImBereich(m, rangeStartKey, rangeEndKey) : isInRange(m.meeting_date, viewRange)
  ));
  const grouped = {};
  for (const m of rangeFiltered) {
    let date = (m.meeting_date || "").slice(0, 10);
    if (date < rangeStartKey) date = rangeStartKey;
    if (!grouped[date]) grouped[date] = [];
    grouped[date].push(m);
  }
  const sortedDates = Object.keys(grouped).sort();

  function handleDayClick(date) {
    const isoDate = `${dateKey(date)}T09:00`;
    setEditMeeting({ ...emptyMeeting(isoDate), _isNew: true });
  }

  function handleMeetingClick(meeting) {
    if (meeting.application_id) {
      navigateTo("bewerbungen", { applicationId: meeting.application_id, focus: "timeline" });
    } else {
      setEditMeeting({ ...meetingFuerFormular(meeting), _isNew: false });
    }
  }

  // Generate months for multi-month views (quartal/halbjahr)
  function getMonthsInRange() {
    const months = [];
    const d = new Date(viewRange.start);
    while (d <= viewRange.end) {
      months.push({ year: d.getFullYear(), month: d.getMonth() });
      d.setMonth(d.getMonth() + 1);
    }
    return months;
  }

  if (loading) return <LoadingPanel />;

  return (
    <div id="page-kalender" className="page active">
      {/* beta.35: PageHeader entfaellt — Top-Bar zeigt Breadcrumb-Pfad */}
      <h1 className="sr-only">Kalender</h1>
      <p className="text-xs text-muted mb-2">
        {meetings.length} Termine
        {/* G64 (#1087 D1): Nachfassungen sind keine Termine. Sie stehen
            in der Arbeitsliste, der Kalender verweist nur darauf. */}
        {nachfassenAnzahl > 0 ? (
          <>
            {" · "}
            <button type="button" data-nachfassen-verweis className="text-sky hover:underline" onClick={() => navigateTo("aufgaben")}>
              {nachfassenAnzahl} {nachfassenAnzahl === 1 ? "Nachfassung steht" : "Nachfassungen stehen"} unter Aufgaben
            </button>
          </>
        ) : null}
      </p>
      <OnboardingHintBanner tab="kalender" />
      {/* #1418 Stufe 3: Termine gehören zum Bewerbungsalltag */}
      <VideoVerweis thema="alltag" zeile className="mb-3" />
      <div className="mb-4 flex flex-wrap items-center justify-end gap-3">
        <div className="flex flex-wrap items-center gap-2">
          {/* Navigation arrows + label */}
          <button aria-label="Vorheriger Zeitraum" type="button" onClick={() => setViewRef((d) => navigateViewPeriod(calendarView, d, -1))} className="rounded-lg p-1.5 text-muted hover:text-ink hover:bg-white/[0.04]">
            <ChevronLeft size={16} />
          </button>
          <span className="text-sm font-medium text-ink min-w-[140px] text-center">
            {viewMode === "kalender" ? formatViewLabel(calendarView, viewRange) : `Letzten ${logDays} Tage`}
          </span>
          <button aria-label="Nächster Zeitraum" type="button" onClick={() => setViewRef((d) => navigateViewPeriod(calendarView, d, 1))} className="rounded-lg p-1.5 text-muted hover:text-ink hover:bg-white/[0.04]">
            <ChevronRight size={16} />
          </button>
          <button type="button" onClick={() => setViewRef(new Date())} className="rounded-lg px-2 py-1 text-xs text-muted hover:text-sky hover:bg-white/[0.04]">
            Heute
          </button>
          <span className="mx-1 h-4 w-px bg-white/10" />
          <Button size="sm" variant="ghost" onClick={() => setCategoryManager(true)}>
            <Settings size={12} /> Kategorien
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setEditMeeting({ ...emptyMeeting(), _isNew: true })}>
            <Plus size={12} /> Neuer Termin
          </Button>
          <LinkButton size="sm" href={apiUrl("/api/meetings/export.ics")} target="_blank" rel="noreferrer">
            <Download size={14} /> ICS
          </LinkButton>
        </div>
      </div>

      {/* Category filter + log toggles (inline, below header) */}
      <div className="mb-4 flex flex-wrap items-center gap-2">
        {viewMode === "log" && LOG_CATEGORIES.map((cat) => {
          const Icon = cat.icon;
          const active = logCategories[cat.key];
          return (
            <button
              key={cat.key}
              type="button"
              onClick={() => toggleLogCategory(cat.key)}
              className={cn(
                "flex items-center gap-1.5 rounded-xl px-3 py-1.5 text-xs font-medium transition-colors",
                active ? LOG_CATEGORY_COLORS[cat.key] : "text-muted bg-white/[0.02] line-through"
              )}
            >
              <Icon size={12} />
              {cat.label}
            </button>
          );
        })}
        {viewMode === "kalender" && categories.length > 0 && (
          <>
            {categories.map((cat) => {
              const hidden = categoryFilter[cat.id] === false;
              return (
                <button
                  key={cat.id}
                  type="button"
                  onClick={() => toggleCategoryFilter(cat.id)}
                  className={cn(
                    "flex items-center gap-1.5 rounded-xl px-3 py-1.5 text-xs font-medium transition-colors",
                    hidden ? "text-muted bg-white/[0.02] line-through" : "bg-white/[0.05] text-ink"
                  )}
                >
                  <span className="inline-block w-2.5 h-2.5 rounded-full shrink-0" style={{ backgroundColor: cat.color || "#3b82f6" }} />
                  {cat.name}
                </button>
              );
            })}
          </>
        )}
      </div>

      {/* Modals */}
      {editMeeting && (
        <Modal
          open={true}
          title={editMeeting._isNew ? "Neuen Termin anlegen" : "Termin bearbeiten"}
          onClose={() => setEditMeeting(null)}
          weg={editMeeting._isNew ? null : (() => {
            // #1262: die Weg-Leiste des Termins - Bewerbung, Stelle und Firma je ein Klick
            const bewerbung = applications.find((a) => a.id === editMeeting.application_id) || null;
            return (
              <WegLeiste
                leiste={terminLeiste({
                  bewerbungId: editMeeting.application_id || "",
                  bewerbungLabel: (bewerbung?.title || editMeeting.app_title) ? `Bewerbung: ${bewerbung?.title || editMeeting.app_title}` : "",
                  jobHash: bewerbung?.job_hash || "",
                  firma: bewerbung?.company || editMeeting.app_company || "",
                })}
                selbst={{ seite: "kalender", intent: { terminId: editMeeting.id }, label: `Termin: ${editMeeting.title || "ohne Titel"}` }}
                von={terminVon.id === editMeeting.id ? terminVon.von : null}
                onVerlassen={() => setEditMeeting(null)}
                onZurueck={() => setEditMeeting(null)}
              />
            );
          })()}
        >
          <div className="grid gap-4">
            <Field label="Titel *">
              <TextInput value={editMeeting.title} onChange={(e) => setEditMeeting((p) => ({ ...p, title: e.target.value }))} placeholder="z.B. Interview bei Firma XY" />
            </Field>
            {(() => {
              // #1496: ganztägig (nur Datum) oder mit Uhrzeit; „Bis“ für mehrtägige Zeiträume wie Urlaub
              const ganztaegig = istGanztaegig(editMeeting);
              const bis = editMeeting.meeting_end || "";
              const bisVorBeginn = Boolean(bis && editMeeting.meeting_date && bis < editMeeting.meeting_date);
              const mehrtaegig = Boolean(bis && istMehrtaegig({ meeting_date: editMeeting.meeting_date, meeting_end: bis }));
              function ganztaegigSetzen(an) {
                setEditMeeting((p) => {
                  const tag = String(p.meeting_date || lokaleDatumZeit()).slice(0, 10);
                  const bisTag = String(p.meeting_end || "").slice(0, 10);
                  return an
                    ? { ...p, meeting_date: tag, meeting_end: bisTag }
                    : { ...p, meeting_date: `${tag}T09:00`, meeting_end: bisTag ? `${bisTag}T17:00` : "" };
                });
              }
              return (
                <>
                  <label className="flex items-center gap-2 text-sm text-muted cursor-pointer" data-ganztaegig>
                    <CheckboxInput checked={ganztaegig} onChange={(e) => ganztaegigSetzen(e.target.checked)} />
                    Ganztägig (nur Datum, ohne Uhrzeit)
                  </label>
                  <div className="grid grid-cols-2 gap-4">
                    <Field label={ganztaegig ? "Von (Datum) *" : "Datum & Uhrzeit *"}>
                      {ganztaegig ? (
                        <DatumFeld value={editMeeting.meeting_date} onChange={(iso) => setEditMeeting((p) => ({ ...p, meeting_date: iso }))} />
                      ) : (
                        <TextInput type="datetime-local" value={editMeeting.meeting_date} onChange={(e) => setEditMeeting((p) => ({ ...p, meeting_date: e.target.value }))} />
                      )}
                    </Field>
                    <Field label="Bis (optional)">
                      {ganztaegig ? (
                        <DatumFeld value={bis} onChange={(iso) => setEditMeeting((p) => ({ ...p, meeting_end: iso }))} data-termin-bis />
                      ) : (
                        <TextInput type="datetime-local" value={bis} onChange={(e) => setEditMeeting((p) => ({ ...p, meeting_end: e.target.value }))} data-termin-bis />
                      )}
                    </Field>
                  </div>
                  {bisVorBeginn ? (
                    <p className="-mt-2 text-xs text-coral">Das Ende liegt vor dem Beginn. Bitte „Bis“ korrigieren oder leeren.</p>
                  ) : (
                    <p className="-mt-2 text-xs text-muted">
                      {mehrtaegig
                        ? "Der Termin steht an jedem Tag des Zeitraums im Kalender."
                        : "Für Urlaub oder eine längere Abwesenheit „Bis“ setzen — der Zeitraum erscheint als durchgehender Block."}
                    </p>
                  )}
                  {!ganztaegig && !bis && (
                    <Field label="Dauer (Minuten)">
                      <TextInput type="number" min="5" step="5" value={editMeeting.duration_minutes || ""} onChange={(e) => setEditMeeting((p) => ({ ...p, duration_minutes: e.target.value }))} placeholder="60" />
                    </Field>
                  )}
                </>
              );
            })()}
            <div className="grid grid-cols-2 gap-4">
              <Field label="Typ">
                <SelectInput value={editMeeting.meeting_type} onChange={(e) => setEditMeeting((p) => ({ ...p, meeting_type: e.target.value }))}>
                  {Object.entries(MEETING_TYPE_LABELS).map(([k, v]) => (
                    <option key={k} value={k}>{v}</option>
                  ))}
                </SelectInput>
              </Field>
              <Field label="Kategorie">
                <SelectInput value={editMeeting.category_id || ""} onChange={(e) => setEditMeeting((p) => ({ ...p, category_id: e.target.value }))}>
                  <option value="">Keine</option>
                  {categories.map((cat) => (
                    <option key={cat.id} value={cat.id}>{cat.name}</option>
                  ))}
                </SelectInput>
              </Field>
            </div>
            <Field label="Bewerbung verknüpfen (optional)">
              <SelectInput value={editMeeting.application_id || ""} onChange={(e) => setEditMeeting((p) => ({ ...p, application_id: e.target.value }))}>
                <option value="">Keine Verknüpfung</option>
                {applications.map((app) => (
                  <option key={app.id} value={app.id}>
                    {app.company || "Unbekannt"} — {app.title || "Keine Stelle"}
                  </option>
                ))}
              </SelectInput>
            </Field>
            <Field label="Ort (optional)">
              <TextInput value={editMeeting.location || ""} onChange={(e) => setEditMeeting((p) => ({ ...p, location: e.target.value }))} placeholder="z.B. Zoom, Büro, ..." />
            </Field>
            <Field label="Notizen (optional)">
              <TextArea value={editMeeting.notes || ""} onChange={(e) => setEditMeeting((p) => ({ ...p, notes: e.target.value }))} rows={2} />
            </Field>
            <div className="flex items-center gap-3">
              <label className="flex items-center gap-2 text-sm text-muted cursor-pointer">
                <CheckboxInput
                  checked={editMeeting.is_private || false}
                  onChange={(e) => setEditMeeting((p) => ({ ...p, is_private: e.target.checked }))}
                />
                Privater Termin oder Abwesenheit (z. B. Urlaub) — erscheint nicht in Statistik und Bericht
              </label>
            </div>
            <div className="flex justify-end gap-2">
              <Button variant="ghost" onClick={() => setEditMeeting(null)}>Abbrechen</Button>
              <Button
                disabled={!editMeeting.title || !editMeeting.meeting_date || Boolean(editMeeting.meeting_end && editMeeting.meeting_end < editMeeting.meeting_date)}
                onClick={saveMeeting}
              >
                {editMeeting._isNew ? "Anlegen" : "Speichern"}
              </Button>
            </div>
          </div>
        </Modal>
      )}

      {deleteConfirm && (
        <Modal open={true} title="Termin löschen" onClose={() => setDeleteConfirm(null)}>
          <p className="text-sm text-muted mb-2">
            Soll der Termin <strong className="text-ink">&ldquo;{deleteConfirm.title}&rdquo;</strong> wirklich gelöscht werden?
          </p>
          {deleteConfirm.application_id && (
            <p className="text-xs text-amber mb-4">
              Dieser Termin ist mit einer Bewerbung verknüpft. Der Timeline-Eintrag wird ebenfalls entfernt.
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setDeleteConfirm(null)}>Abbrechen</Button>
            <Button variant="danger" onClick={confirmDeleteMeeting}>Endgültig löschen</Button>
          </div>
        </Modal>
      )}

      {categoryManager && (
        <Modal open={true} title="Termin-Kategorien verwalten" onClose={() => setCategoryManager(false)}>
          <div className="grid gap-3">
            {categories.map((cat) => (
              <div key={cat.id} className="flex items-center gap-3 rounded-xl border border-white/[0.05] px-4 py-2.5">
                <input
                  type="color"
                  value={cat.color || "#3b82f6"}
                  onChange={(e) => updateCategory(cat, { color: e.target.value })}
                  className="h-6 w-6 rounded cursor-pointer border-0 bg-transparent"
                  disabled={cat.is_system}
                />
                <span className="flex-1 text-sm text-ink font-medium">
                  {cat.name}
                  {cat.is_system ? <Badge tone="neutral" className="ml-2">System</Badge> : null}
                </span>
                <label className="flex items-center gap-1.5 text-xs text-muted cursor-pointer">
                  <CheckboxInput
                    checked={cat.show_in_stats !== 0}
                    onChange={(e) => updateCategory(cat, { show_in_stats: e.target.checked ? 1 : 0 })}
                  />
                  Statistik
                </label>
                {!cat.is_system && (
                  <button type="button" onClick={() => deleteCategory(cat)} className="text-muted hover:text-coral p-1">
                    <Trash2 size={14} />
                  </button>
                )}
              </div>
            ))}
            <div className="border-t border-white/5 pt-3 mt-1">
              <p className="text-xs text-muted mb-2">Neue Kategorie</p>
              <div className="flex items-center gap-2">
                <input type="color" value={newCategory.color} onChange={(e) => setNewCategory((p) => ({ ...p, color: e.target.value }))} className="h-8 w-8 rounded cursor-pointer border-0 bg-transparent" />
                <TextInput value={newCategory.name} onChange={(e) => setNewCategory((p) => ({ ...p, name: e.target.value }))} placeholder="z.B. Networking" className="flex-1" />
                <label className="flex items-center gap-1 text-xs text-muted cursor-pointer whitespace-nowrap">
                  <CheckboxInput checked={newCategory.show_in_stats} onChange={(e) => setNewCategory((p) => ({ ...p, show_in_stats: e.target.checked }))} />
                  Statistik
                </label>
                <Button size="sm" disabled={!newCategory.name.trim()} onClick={saveNewCategory}>Erstellen</Button>
              </div>
            </div>
          </div>
        </Modal>
      )}

      {/* Main content */}
      {viewMode === "log" ? (
        /* Activity Log View */
        logLoading ? <LoadingPanel /> : activityLog.length === 0 ? (
          <EmptyState title="Keine Aktivitäten" description={`Keine Einträge in den letzten ${logDays} Tagen.`} />
        ) : (
          <div className="grid gap-1.5">
            {activityLog.map((entry) => {
              const catDef = LOG_CATEGORIES.find((c) => c.key === entry.category);
              const Icon = catDef?.icon || Calendar;
              return (
                <button
                  key={`${entry.category}-${entry.id}`}
                  type="button"
                  className="flex items-center gap-3 rounded-xl bg-white/[0.02] px-4 py-2.5 text-left transition-colors hover:bg-white/[0.05]"
                  onClick={() => {
                    if (entry.link_type === "bewerbung" && entry.link_id) navigateTo("bewerbungen", { applicationId: entry.link_id, focus: "timeline" });
                    else if (entry.link_type === "dokument") navigateTo("dokumente");
                  }}
                >
                  <div className={cn("flex h-7 w-7 items-center justify-center rounded-lg shrink-0", LOG_CATEGORY_COLORS[entry.category] || "bg-white/5 text-muted")}>
                    <Icon size={14} />
                  </div>
                  <div className="flex-1 min-w-0">
                    <p className="text-sm text-ink truncate">{entry.title}</p>
                    {entry.subtitle && <p className="text-xs text-muted truncate">{entry.subtitle}</p>}
                  </div>
                  <span className="shrink-0 text-xs text-muted">{formatDate(entry.event_date)}</span>
                  {entry.is_imported && <Badge tone="neutral" className="shrink-0">Import</Badge>}
                </button>
              );
            })}
          </div>
        )
      ) : (
        <>
          {/* Calendar Grid */}
          {calendarView === "monat" && (
            <MonthGrid
              year={viewRange.start.getFullYear()}
              month={viewRange.start.getMonth()}
              meetingsByDate={meetingsByDate}
              onDayClick={handleDayClick}
              onMeetingClick={handleMeetingClick}
              compact={false}
              collisionIds={collisionIds}
            />
          )}

          {calendarView === "woche" && (
            <div className="grid grid-cols-7 gap-px rounded-xl overflow-hidden border border-white/[0.06]">
              {DAY_NAMES.map((name) => (
                <div key={name} className="bg-white/[0.03] px-1 py-1.5 text-center text-xs font-semibold text-muted uppercase">
                  {name}
                </div>
              ))}
              {(() => {
                const days = [];
                const d = new Date(viewRange.start);
                const todayKey = dateKey(new Date());
                while (d <= viewRange.end) {
                  days.push(new Date(d));
                  d.setDate(d.getDate() + 1);
                }
                return days.map((day) => {
                  const key = dateKey(day);
                  const dayMeetings = meetingsByDate[key] || [];
                  const today = key === todayKey;
                  const past = day < new Date() && !today;
                  return (
                    <div
                      key={key}
                      className={cn(
                        "min-h-[8rem] p-2 cursor-pointer transition-colors",
                        today ? "bg-sky/5" : "bg-white/[0.015] hover:bg-white/[0.04]",
                      )}
                      onClick={() => handleDayClick(day)}
                    >
                      <span className={cn(
                        "text-xs font-medium",
                        today ? "inline-flex h-5 w-5 items-center justify-center rounded-full bg-sky text-shell font-bold" : "",
                        !today && (past ? "text-muted" : "text-ink/70"),
                      )}>
                        {day.getDate()}
                      </span>
                      <p className="text-xs text-muted mt-0.5">{day.toLocaleDateString("de-DE", { weekday: "short", day: "numeric", month: "short" })}</p>
                      <div className="mt-1 space-y-0.5">
                        {dayMeetings.map((m) => (
                          <TerminBalken
                            key={m.id}
                            m={m}
                            tagKey={key}
                            wochenbeginn={day.getDay() === 1}
                            rand="0.5rem"
                            hasCollision={collisionIds.has(m.id)}
                            onClick={handleMeetingClick}
                          />
                        ))}
                      </div>
                    </div>
                  );
                });
              })()}
            </div>
          )}

          {(calendarView === "quartal" || calendarView === "halbjahr") && (
            <div className={cn("grid gap-4", calendarView === "quartal" ? "md:grid-cols-3" : "md:grid-cols-3 lg:grid-cols-3")}>
              {getMonthsInRange().map(({ year, month }) => (
                <MonthGrid
                  key={`${year}-${month}`}
                  year={year}
                  month={month}
                  meetingsByDate={meetingsByDate}
                  onDayClick={handleDayClick}
                  onMeetingClick={handleMeetingClick}
                  compact={true}
                  collisionIds={collisionIds}
                />
              ))}
            </div>
          )}

          {/* Detail list below the grid for the current view range */}
          {sortedDates.length > 0 && (
            <div className="mt-6 grid gap-4">
              <h2 className="text-xs font-semibold uppercase tracking-[0.15em] text-muted">
                Termine im Zeitraum ({rangeFiltered.length})
              </h2>
              {sortedDates.map((date) => (
                <div key={date}>
                  <h3 className={cn(
                    "mb-1.5 text-sm font-semibold",
                    isToday(date) ? "text-sky" : isPast(date) ? "text-muted" : "text-ink"
                  )}>
                    {isToday(date) ? "Heute" : formatDate(date)}
                    {isToday(date) && <span className="ml-2 text-xs font-normal text-muted">({formatDate(date)})</span>}
                  </h3>
                  <div className="grid gap-1.5">
                    {grouped[date].map((meeting) => {
                      const past = terminVorbei(meeting);
                      const hasCollision = collisionIds.has(meeting.id);
                      const isFollowUp = meeting.is_follow_up;
                      const isPrivate = meeting.is_private;
                      const catColor = meeting.category_color || null;
                      return (
                        <Card
                          key={meeting.id}
                          className={cn(
                            "rounded-xl cursor-pointer hover:bg-white/[0.03] transition-colors",
                            past && "opacity-50",
                            hasCollision && "border-amber/30 border",
                            isPrivate && "bg-white/[0.02] border-white/[0.05] border"
                          )}
                          onClick={() => handleMeetingClick(meeting)}
                        >
                          <div className="flex items-center gap-3">
                            <div className="flex-1 min-w-0">
                              <div className="flex items-center gap-2 flex-wrap">
                                {/* #1496: private Termine zeigen im eigenen Dashboard ihren Titel, grau und als „Privat“ markiert */}
                                <h4 className={cn("text-sm font-medium truncate", isPrivate ? "text-muted" : "text-ink")}>
                                  {meeting.title || "ohne Titel"}
                                </h4>
                                <Badge tone={past ? "neutral" : isPrivate ? "neutral" : isFollowUp ? "amber" : "sky"}>
                                  {isPrivate ? (
                                    <span className="inline-flex items-center gap-1"><Lock size={10} aria-hidden="true" />Privat</span>
                                  ) : meetingTypeLabel(meeting.meeting_type)}
                                </Badge>
                                {meeting.category_name && !isPrivate && (
                                  <span className="rounded-lg px-2 py-0.5 text-xs font-medium" style={{ backgroundColor: `${catColor || '#3b82f6'}20`, color: catColor || '#3b82f6' }}>
                                    {meeting.category_name}
                                  </span>
                                )}
                                {hasCollision && <Badge tone="amber">Kollision</Badge>}
                              </div>
                              {!isPrivate && (meeting.app_company || meeting.app_title) && (
                                <p className="text-xs text-muted mt-0.5 truncate">
                                  {meeting.app_title}{meeting.app_company ? ` — ${meeting.app_company}` : ""}
                                </p>
                              )}
                              <div className="mt-1 flex flex-wrap items-center gap-3 text-xs text-muted">
                                <span className="flex items-center gap-1">
                                  <Clock size={11} />
                                  {/* #702: Follow-ups sind Tages-Aufgaben ohne Uhrzeit — das
                                      datum-only scheduled_date rendert sonst als "02:00" */}
                                  {/* #1496: ganztägig und mehrtägig aus den Datumsteilen (terminZeitText), ohne Zeitzonen-Verschiebung */}
                                  {isFollowUp ? formatDate(meeting.meeting_date) : (terminZeitText(meeting) || formatDateTime(meeting.meeting_date))}
                                  {!isFollowUp && !meeting.meeting_end && meeting.duration_minutes && !istGanztaegig(meeting) && ` (${meeting.duration_minutes} Min.)`}
                                </span>
                                {!isPrivate && meeting.location && (
                                  <span className="flex items-center gap-1"><MapPin size={11} />{meeting.location}</span>
                                )}
                              </div>
                            </div>
                            <div className="flex shrink-0 items-center gap-1" onClick={(e) => e.stopPropagation()}>
                              {!isPrivate && meeting.meeting_url && (
                                <a href={sichereAdresse(meeting.meeting_url)} target="_blank" rel="noreferrer" className="rounded-lg p-1.5 text-muted hover:text-sky transition-colors" title="Meeting-Link öffnen">
                                  <ExternalLink size={14} />
                                </a>
                              )}
                              {isFollowUp ? (
                                // #453 / v1.5.7: Follow-ups erledigen / hinfaellig
                                meeting.status === "geplant" && (
                                  <>
                                    <button
                                      type="button"
                                      onClick={async () => {
                                        const id = String(meeting.id).replace(/^followup-/, "");
                                        try {
                                          await postJson(`/api/follow-ups/${id}/complete`, {});
                                          pushToast("Nachfassen erledigt.", "success");
                                          loadData();
                                        } catch (err) { pushToast(`Fehler: ${err.message}`, "danger"); }
                                      }}
                                      className="rounded-lg p-1.5 text-muted hover:text-teal transition-colors"
                                      title="Als erledigt markieren"
                                    >
                                      <CheckCircle2 size={14} />
                                    </button>
                                    <button aria-label="Als hinfällig markieren"
                                      type="button"
                                      onClick={async () => {
                                        const id = String(meeting.id).replace(/^followup-/, "");
                                        try {
                                          await postJson(`/api/follow-ups/${id}/dismiss`, {});
                                          pushToast("Nachfassen hinfällig.", "success");
                                          loadData();
                                        } catch (err) { pushToast(`Fehler: ${err.message}`, "danger"); }
                                      }}
                                      className="rounded-lg p-1.5 text-muted hover:text-coral transition-colors"
                                      title="Als hinfällig markieren"
                                    >
                                      <XCircle size={14} />
                                    </button>
                                  </>
                                )
                              ) : (
                                <>
                                  {/* #457: Termin-spezifischer Interview-Prep */}
                                  {!past && ["interview", "telefoninterview", "video", "vor_ort", "kennenlernen", "zweitgespraech"].includes(meeting.meeting_type) && (
                                    <button
                                      type="button"
                                      onClick={() => {
                                        const stelle = meeting.app_title ? ` stelle="${meeting.app_title}"` : "";
                                        const firma = meeting.app_company ? ` firma="${meeting.app_company}"` : "";
                                        const kennung = meeting.application_id ? ` bewerbung_id="${meeting.application_id}"` : "";
                                        copyPrompt(`/interview_vorbereitung${stelle}${firma}${kennung}`);
                                      }}
                                      className="rounded-lg p-1.5 text-muted hover:text-amber transition-colors"
                                      title="Interview-Vorbereitung mit Claude"
                                      aria-label="Interview-Vorbereitung mit Claude"
                                    >
                                      <ClaudeSymbol size={14} data-claude-symbol />
                                    </button>
                                  )}
                                  {/* #453 / v1.5.7: Durchgefuehrt fuer vergangene geplante Meetings */}
                                  {past && (meeting.status === "geplant" || meeting.status === "bestaetigt") && (
                                    <button
                                      type="button"
                                      onClick={async () => {
                                        try {
                                          await putJson(`/api/meetings/${meeting.id}`, { status: "durchgefuehrt" });
                                          pushToast("Termin als durchgeführt markiert.", "success");
                                          loadData();
                                        } catch (err) { pushToast(`Fehler: ${err.message}`, "danger"); }
                                      }}
                                      className="rounded-lg p-1.5 text-muted hover:text-teal transition-colors"
                                      title="Termin hat stattgefunden"
                                    >
                                      <CheckCircle2 size={14} />
                                    </button>
                                  )}
                                  <button type="button" onClick={() => setEditMeeting({ ...meetingFuerFormular(meeting), _isNew: false })} className="rounded-lg p-1.5 text-muted hover:text-sky transition-colors" title="Termin bearbeiten">
                                    <Edit3 size={14} />
                                  </button>
                                  <a href={apiUrl(`/api/meetings/${meeting.id}/ics`)} className="rounded-lg p-1.5 text-muted hover:text-teal transition-colors" title="ICS herunterladen">
                                    <Download size={14} />
                                  </a>
                                  <button type="button" onClick={() => setDeleteConfirm(meeting)} className="rounded-lg p-1.5 text-muted hover:text-coral transition-colors" title="Termin löschen">
                                    <Trash2 size={14} />
                                  </button>
                                </>
                              )}
                            </div>
                          </div>
                        </Card>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}
