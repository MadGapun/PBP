import { oeffneAdresse, sichereAdresse } from "@/lib/webAdresse";
import { bestaetigen } from "@/lib/bestaetigung";
import { Activity, Bell, ChevronDown, Database, Download, Eye, HardDrive, Monitor, Moon, Package, Palette, Pencil, RotateCcw, Sun, Trash2, Upload } from "lucide-react";
import { startTransition, useEffect, useEffectEvent, useRef, useState } from "react";

import { api, apiUrl, deleteRequest, postJson, putJson } from "@/api";
import { useApp } from "@/app-context";
import ErrorBoundary from "@/components/ErrorBoundary";
import ErklaerText from "@/components/ErklaerText";
import ErklaertexteSchalter from "@/components/ErklaertexteSchalter";
import MitClaude from "@/components/MitClaude";
import SicherungKarte from "@/components/SicherungKarte";
import LernTransparenz from "@/components/LernTransparenz";
import UpdatesTab from "@/components/UpdatesTab";
import SpeicherTab from "@/components/SpeicherTab";
import StellenRegeln from "@/components/StellenRegeln";
import HilfeKiKarte from "@/components/HilfeKiKarte";
import MailQuelleCard from "@/components/MailQuelleCard";
import WeiterverbreiterKarte from "@/components/WeiterverbreiterKarte";
import ApiWegKarte from "@/components/ApiWegKarte";
import ErkenntnisBeleg from "@/components/ErkenntnisBeleg";
import { datenflussApi } from "@/lib/apiWeg";
import SourceSelectionList from "@/components/SourceSelectionList";
import { grundText, klartext, zahlDe } from "@/lib/anzeige";
import { SETTINGS_REITER } from "@/lib/einstellungenReiter";
import SuchbegriffeJeQuelle from "@/components/SuchbegriffeJeQuelle";
import WerkzeugpaketeKarte from "@/components/WerkzeugpaketeKarte";
import { schluesselHinweis } from "@/lib/quellenBadges";
import {
  anzeigeText as downloadText,
  istEnde as downloadEnde,
  prozent as downloadProzent,
  verfolgen as downloadVerfolgen,
} from "@/lib/modellDownload";
import { hexToRgb, rgbToHex, THEME_TOKENS } from "@/theme";
import {
  Badge,
  Button,
  Card,
  DatumFeld,
  Field,
  LoadingPanel,
  Modal,
  SectionHeading,
  SelectInput,
  TextInput,
} from "@/components/ui";

function ThemeEditor() {
  const {
    themeMode,
    themeCustom,
    setThemeMode,
    setThemeColor,
    resetThemeMode,
    resetAllTheme,
    defaultPalette,
    themePreset,
    setThemePreset,
    themePresets,
    pushToast,
  } = useApp();
  const [expanded, setExpanded] = useState(null); // "light" | "dark" | null

  const modeButtons = [
    { id: "system", label: "System", Icon: Monitor, hint: "Folge OS-Einstellung" },
    { id: "light", label: "Hell", Icon: Sun, hint: "Immer helles Theme" },
    { id: "dark", label: "Dunkel", Icon: Moon, hint: "Immer dunkles Theme" },
  ];

  function renderPaletteEditor(mode) {
    // v1.7.0-beta.57 (#626): Aktiver Preset ist die Basis fuer "current"
    // und fuer die Color-Picker-Vorbelegung. Bei "default" greifen die
    // klassischen DEFAULT_PALETTE-Werte.
    const presetObj = themePresets.find((p) => p.id === themePreset);
    const defaults = (presetObj && presetObj.id !== "default")
      ? (presetObj.palette[mode] || defaultPalette[mode])
      : defaultPalette[mode];
    const overrides = (themeCustom && themeCustom[mode]) || {};
    return (
      <div className="mt-3 grid gap-3 rounded-xl border border-line/40 bg-shell/40 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="text-xs text-muted">
            Änderungen werden lokal in deinem Browser gespeichert und sofort angewendet.
          </p>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              resetThemeMode(mode);
              pushToast(`${mode === "light" ? "Helles" : "Dunkles"} Theme auf Standard zurückgesetzt`, "success");
            }}
          >
            <RotateCcw size={14} /> Standard wiederherstellen
          </Button>
        </div>
        <div className="grid gap-2 sm:grid-cols-2">
          {THEME_TOKENS.map(({ key, label, hint }) => {
            const current = overrides[key] || defaults[key];
            const isOverride = Boolean(overrides[key]);
            const hex = rgbToHex(current);
            return (
              <div
                key={key}
                className="flex items-center gap-3 rounded-lg border border-line/30 bg-panel/40 p-2.5"
              >
                <input
                  type="color"
                  value={hex}
                  onChange={(e) => {
                    const rgb = hexToRgb(e.target.value);
                    if (rgb) setThemeColor(mode, key, rgb);
                  }}
                  className="h-9 w-10 cursor-pointer rounded-md border border-line/40 bg-transparent"
                  aria-label={`Farbe ${label}`}
                />
                <div className="min-w-0 flex-1">
                  <p className="text-[13px] font-medium text-ink">
                    {label}
                    {isOverride && (
                      <span className="ml-2 text-xs uppercase tracking-wider text-amber">Angepasst</span>
                    )}
                  </p>
                  <p className="truncate text-xs text-muted">{hint}</p>
                </div>
                {isOverride && (
                  <button aria-label="Auf Standard zurücksetzen"
                    type="button"
                    onClick={() => setThemeColor(mode, key, null)}
                    className="rounded-md p-1 text-muted hover:text-ink"
                    title="Auf Standard zurücksetzen"
                  >
                    <RotateCcw size={13} />
                  </button>
                )}
              </div>
            );
          })}
        </div>
      </div>
    );
  }

  return (
    <Card>
      <div className="mb-4 flex items-center gap-3">
        <div className="glass-icon glass-icon-sky h-10 w-10">
          <Palette size={18} />
        </div>
        <div>
          <h2 className="text-base font-semibold text-ink">Erscheinungsbild</h2>
          <p className="text-xs text-muted">Theme-Modus wählen und Farben individuell anpassen.</p>
        </div>
      </div>

      <div className="mb-4 grid grid-cols-3 gap-2">
        {modeButtons.map(({ id, label, Icon, hint }) => {
          const active = themeMode === id;
          return (
            <button
              key={id}
              type="button"
              onClick={() => setThemeMode(id)}
              className={`flex flex-col items-center gap-1.5 rounded-xl border p-3 transition-colors ${
                active
                  ? "border-sky/40 bg-sky/10 text-sky"
                  : "border-line/40 bg-shell/40 text-muted hover:text-ink hover:border-line/60"
              }`}
              title={hint}
            >
              <Icon size={18} />
              <span className="text-sm font-medium">{label}</span>
            </button>
          );
        })}
      </div>

      {/* v1.7.0-beta.57 (#626): Vorbelegte Farb-Schemen */}
      <div className="mb-4">
        <p className="mb-2 text-xs font-medium uppercase tracking-wide text-muted">
          Farb-Schema
        </p>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          {themePresets.map((preset) => {
            const active = themePreset === preset.id;
            return (
              <button
                key={preset.id}
                type="button"
                onClick={() => {
                  setThemePreset(preset.id);
                  pushToast(`Farb-Schema: ${preset.label}`, "success",
                    { duration: 2200 });
                }}
                className={`rounded-xl border p-3 text-left transition-colors ${
                  active
                    ? "border-teal/40 bg-teal/10 text-ink"
                    : "border-line/40 bg-shell/40 text-muted hover:text-ink hover:border-line/60"
                }`}
                title={preset.description}
              >
                <div className="mb-1.5 flex items-center gap-1.5">
                  {/* Mini-Palette als Vorschau */}
                  {["teal", "amber", "coral", "sky"].map((tk) => (
                    <span
                      key={tk}
                      className="h-3 w-3 rounded-full border border-white/10"
                      style={{ background: `rgb(${preset.palette.dark[tk]})` }}
                    />
                  ))}
                </div>
                <p className="text-sm font-medium leading-tight">{preset.label}</p>
                <p className="mt-0.5 text-xs leading-snug text-muted">
                  {preset.description}
                </p>
              </button>
            );
          })}
        </div>
        <p className="mt-2 text-xs text-muted">
          Ein Schema setzt alle Farben für Hell + Dunkel auf einmal.
          Einzelne Tokens lassen sich darunter weiter individuell anpassen
          (Custom-Override pro Token).
        </p>
      </div>

      <div className="grid gap-2">
        {["light", "dark"].map((mode) => {
          const isOpen = expanded === mode;
          const overrideCount = Object.keys((themeCustom && themeCustom[mode]) || {}).length;
          return (
            <div key={mode} className="rounded-xl border border-line/40">
              <button
                type="button"
                onClick={() => setExpanded(isOpen ? null : mode)}
                className="flex w-full items-center justify-between gap-3 p-3 text-left hover:bg-white/[0.03]"
              >
                <span className="flex items-center gap-2 text-sm font-medium text-ink">
                  {mode === "light" ? <Sun size={15} /> : <Moon size={15} />}
                  {mode === "light" ? "Helles Theme anpassen" : "Dunkles Theme anpassen"}
                  {overrideCount > 0 && (
                    <Badge tone="amber">{overrideCount} angepasst</Badge>
                  )}
                </span>
                <span className="text-xs text-muted">{isOpen ? "Schließen" : "Öffnen"}</span>
              </button>
              {isOpen && <div className="px-3 pb-3">{renderPaletteEditor(mode)}</div>}
            </div>
          );
        })}
      </div>

      <div className="mt-4 flex justify-end">
        <Button
          variant="ghost"
          size="sm"
          onClick={() => {
            resetAllTheme();
            pushToast("Theme komplett auf Standard zurückgesetzt", "success");
          }}
        >
          <RotateCcw size={14} /> Alles zurücksetzen
        </Button>
      </div>
    </Card>
  );
}

// v1.7.0 (#583, #512): Settings-Bereich „Lokale KI".
// Vor Installation: Erklaerung + Modell-Auswahl + Einrichten-Button.
// Nach Installation: Status, Aktiv/Pausiert/Aus, Modell wechseln, Statistik.
// v1.7.0-beta.26 (#594 Stufe 1): Lern-System-Privacy
// Default On, klare Erklaerung was lokal gesammelt wird, jederzeit aus.
function LearningPrivacyCard({ pushToast }) {
  const [stats, setStats] = useState(null);
  const [setting, setSetting] = useState(null);
  const [busy, setBusy] = useState(false);

  async function reload() {
    try {
      const [s, cfg] = await Promise.all([
        api("/api/activity/stats"),
        api("/api/settings/learning"),
      ]);
      setStats(s);
      setSetting(cfg);
    } catch (err) {
      pushToast(`Lern-System-Status laden: ${err.message}`, "danger");
    }
  }

  useEffect(() => { reload(); }, []);

  async function toggleLearning(e) {
    const flag = e.target.checked;
    setBusy(true);
    try {
      await putJson("/api/settings/learning", { learning_enabled: flag });
      // Frontend-Hook synchron updaten
      const mod = await import("@/activity-tracking");
      mod.setLearningEnabled(flag);
      await reload();
      pushToast(
        flag
          ? "Lern-Modus aktiviert. Daten bleiben lokal."
          : "Lern-Modus deaktiviert. Bestehende Daten bleiben — du kannst sie unten löschen.",
        "success"
      );
    } catch (err) {
      pushToast(`Änderung fehlgeschlagen: ${err.message}`, "danger");
    } finally {
      setBusy(false);
    }
  }

  async function clearData() {
    if (!(await bestaetigen({ text: "Wirklich ALLE gesammelten Lern-Daten löschen? Domain-Daten (Bewerbungen, Stellen, etc.) bleiben unangetastet." }))) return;
    setBusy(true);
    try {
      const res = await deleteRequest("/api/activity/clear");
      pushToast(`${res?.deleted || 0} Lern-Events gelöscht.`, "success");
      await reload();
    } catch (err) {
      pushToast(`Löschen fehlgeschlagen: ${err.message}`, "danger");
    } finally {
      setBusy(false);
    }
  }

  if (!stats || !setting) return null;

  return (
    <Card className="rounded-2xl">
      <SectionHeading
        title="Lern-System (Privatsphäre)"
        description="PBP kann aus deinem Verhalten lernen, um sich anzupassen — alle Daten bleiben LOKAL."
      />
      <div className="space-y-3">
        <label className="flex items-start gap-3 cursor-pointer p-3 glass-card border-sky/15">
          <input
            type="checkbox"
            checked={!!setting.learning_enabled}
            onChange={toggleLearning}
            disabled={busy}
            className="mt-1 h-4 w-4 cursor-pointer"
          />
          <div className="flex-1">
            <p className="text-sm font-medium text-ink">
              Lern-Modus aktiv (empfohlen)
            </p>
            <p className="text-[12px] text-muted mt-1 leading-snug">
              Wenn aktiv, sammelt PBP <strong>lokal</strong> Klicks, Scroll-
              und Verweildauer-Daten in der eigenen DB. Diese Daten <strong>verlassen
              deinen Rechner NICHT</strong>. Sie helfen PBP, sich an deinen Workflow
              anzupassen — z.B. häufig genutzte Filter als Default zu lernen,
              überflüssige Klicks zu erkennen, oder mit der lokalen AI Muster
              auszuwerten. Du kannst es jederzeit ausschalten.
            </p>
            <p className="text-xs text-muted mt-2">
              <strong>Vorteil:</strong> PBP wird mit der Zeit treffsicherer in
              Auto-Aussortierung, Filter-Vorschlägen und passt UI an dein
              Verhalten an. Ohne Lern-Modus bleibt PBP statisch wie heute.
            </p>
          </div>
        </label>
        <div className="glass-card p-3 text-[12px] text-muted">
          <p><strong className="text-ink">{stats.total_events}</strong> Events insgesamt erfasst</p>
          {stats.oldest_event_at && (
            <p>Ältester Eintrag: {new Date(stats.oldest_event_at).toLocaleDateString("de-DE")}</p>
          )}
          {stats.by_type?.length > 0 && (
            <details className="mt-2">
              <summary className="cursor-pointer text-xs text-muted">
                Verteilung nach Event-Typ ({stats.by_type.length})
              </summary>
              <ul className="mt-1 space-y-0.5 text-xs">
                {stats.by_type.map((t) => (
                  <li key={t.type} className="font-mono">
                    {t.type}: {t.count}
                  </li>
                ))}
              </ul>
            </details>
          )}
        </div>
        {stats.total_events > 0 && (
          <Button variant="secondary" size="sm" onClick={clearData} disabled={busy}>
            Alle Lern-Daten löschen
          </Button>
        )}
      </div>
    </Card>
  );
}


// v1.7.0-beta.30 (#594 Stufe 5): Telemetrie-Sharing.
// User-Vorgabe: Default OFF, wochenweise (nicht taeglich), abschaltbar.
// Empfaenger: PBP-Service@Elwosa.de. Nichts geht automatisch raus —
// User klickt mailto:-Link, sieht Vorschau, kann selbst pruefen.
function TelemetrySharingCard({ pushToast }) {
  const [settings, setSettings] = useState(null);
  const [preview, setPreview] = useState(null);
  const [busy, setBusy] = useState(false);
  const [showPreview, setShowPreview] = useState(false);

  async function reload() {
    try {
      const s = await api("/api/telemetry/settings");
      setSettings(s);
    } catch (err) {
      pushToast(`Telemetrie-Settings laden: ${err.message}`, "danger");
    }
  }
  useEffect(() => { reload(); }, []);

  async function loadPreview() {
    setBusy(true);
    try {
      const p = await api("/api/telemetry/preview");
      setPreview(p);
      setShowPreview(true);
    } catch (err) {
      pushToast(`Vorschau laden: ${err.message}`, "danger");
    } finally {
      setBusy(false);
    }
  }

  async function toggleEnabled(e) {
    const enabled = e.target.checked;
    setBusy(true);
    try {
      await putJson("/api/telemetry/settings", { enabled });
      await reload();
      pushToast(
        enabled
          ? "Telemetrie-Sharing aktiviert. Du wirst nur wochenweise gefragt."
          : "Telemetrie-Sharing deaktiviert. Es geht nichts raus.",
        "success"
      );
    } catch (err) {
      pushToast(`Änderung fehlgeschlagen: ${err.message}`, "danger");
    } finally {
      setBusy(false);
    }
  }

  async function changeInterval(e) {
    const v = parseInt(e.target.value, 10);
    setBusy(true);
    try {
      await putJson("/api/telemetry/settings", { interval_days: v });
      await reload();
      pushToast(
        v === 0 ? "Auto-Trigger deaktiviert" : `Intervall: alle ${v} Tage`,
        "success"
      );
    } catch (err) {
      pushToast(`Änderung fehlgeschlagen: ${err.message}`, "danger");
    } finally {
      setBusy(false);
    }
  }

  function openMail() {
    if (!preview) return;
    const url =
      `mailto:${encodeURIComponent(preview.recipient)}` +
      `?subject=${encodeURIComponent(preview.mail.subject)}` +
      `&body=${encodeURIComponent(preview.mail.body)}`;
    window.open(url, "_blank");
    // Server-seitig den Share markieren — verhindert Doppel-Sendung
    // im Intervall.
    postJson("/api/telemetry/mark-shared", {})
      .then(() => reload())
      .catch(() => {});
  }

  if (!settings) return null;

  const trigger = preview?.trigger || {};

  return (
    <Card className="rounded-2xl">
      <SectionHeading
        title="Telemetrie-Sharing (optional)"
        description={`Hilf das Lern-System für alle PBP-Nutzer zu verbessern, indem du anonymisierte Erkenntnisse an ${settings.recipient} schickst — wochenweise (nicht täglich), opt-in, jederzeit abschaltbar.`}
      />
      <div className="space-y-3">
        <label className="flex items-start gap-3 cursor-pointer p-3 glass-card border-sky/15">
          <input
            type="checkbox"
            checked={!!settings.enabled}
            onChange={toggleEnabled}
            disabled={busy}
            className="mt-1 h-4 w-4 cursor-pointer"
          />
          <div className="flex-1">
            <p className="text-sm font-medium text-ink">
              Telemetrie-Sharing aktiv
            </p>
            <p className="text-[12px] text-muted mt-1 leading-snug">
              Wenn aktiv: PBP zeigt dir <strong>wochenweise</strong> (nicht
              täglich) eine Vorschau, was geteilt werden könnte. Du
              entscheidest jedes Mal selbst, ob du die Mail tatsächlich
              abschickst.
            </p>
            <p className="text-xs text-muted mt-2">
              <strong>Was wird geteilt:</strong> nur signifikante Insights
              (≥ 5x beobachtet ODER score ≥ 0.8), aggregierte Zahlen,
              anonymisierte Workflow-Stats. <strong>Was NICHT:</strong>
              Profildaten, Job-Titel, Firmen, Anschreiben, Mails.
            </p>
          </div>
        </label>

        {settings.enabled && (
          <div className="glass-card p-3 border-sky/15 border space-y-2">
            <label className="flex items-center justify-between gap-3">
              <span className="text-sm text-ink">Frage mich…</span>
              <SelectInput
                value={String(settings.interval_days)}
                onChange={changeInterval}
                disabled={busy}
              >
                <option value="0">Nie automatisch (nur manuell)</option>
                <option value="7">Wochenweise (Standard)</option>
                <option value="14">Alle 2 Wochen</option>
                <option value="30">Monatlich</option>
              </SelectInput>
            </label>
            {settings.last_share_at && (
              <p className="text-xs text-muted">
                Letzter Share: {new Date(settings.last_share_at).toLocaleString("de-DE")}
              </p>
            )}
          </div>
        )}

        <div className="flex items-center gap-2 flex-wrap">
          <Button variant="secondary" size="sm" onClick={loadPreview} disabled={busy}>
            Jetzt Vorschau anzeigen
          </Button>
          {trigger.due === false && trigger.reason && (
            <span className="text-xs text-muted">{trigger.reason}</span>
          )}
        </div>

        {showPreview && preview && (
          <div className="glass-card p-3 border-teal/20 border space-y-2">
            <div className="flex items-center justify-between">
              <p className="text-sm font-medium text-ink">Vorschau-Mail</p>
              <button
                type="button"
                onClick={() => setShowPreview(false)}
                className="text-xs text-muted hover:text-ink"
              >
                schliessen
              </button>
            </div>
            <p className="text-xs text-muted">
              Empfänger: <span className="font-mono text-ink">{preview.recipient}</span>
            </p>
            <p className="text-xs text-muted">
              Betreff: <span className="text-ink">{preview.mail.subject}</span>
            </p>
            <pre className="text-xs font-mono text-muted bg-black/20 p-2 rounded max-h-64 overflow-auto whitespace-pre-wrap">
              {preview.mail.body}
            </pre>
            <div className="flex items-center gap-2">
              <Button size="sm" onClick={openMail}>
                In Mail-Client öffnen
              </Button>
              <span className="text-xs text-muted">
                Du kannst die Mail noch bearbeiten oder verwerfen — nichts geht automatisch raus.
              </span>
            </div>
          </div>
        )}
      </div>
    </Card>
  );
}


// B69 (#1087 C7): Bis v1.7.132 wurden beim ersten Oeffnen der Quellen alle
// Quellen ohne Login still aktiviert (im Demo 29 von 34), und die Kopfleiste
// zeigte bis zum Neuladen weiter 0. Jetzt waehlt PBP die Empfehlung fuer
// das Profil, sagt das einmal — und die Kopfleiste liest sofort neu.
// #1280: solange die Bestaetigung unterwegs ist, bleibt die Karte weg - auch wenn die Seite neu aufgebaut wird, bevor
// der Server sie gespeichert hat (sonst lieferte das erneute Lesen noch "offen").
let erstauswahlBestaetigt = false;

function ErstauswahlHinweis({ refreshChrome }) {
  const [daten, setDaten] = useState(null);
  useEffect(() => {
    let aktiv = true;
    if (erstauswahlBestaetigt) return () => { aktiv = false; };
    api("/api/sources/erstauswahl")
      .then((d) => {
        if (!aktiv || erstauswahlBestaetigt) return;
        setDaten(d);
        if (d?.offen) refreshChrome?.({ quiet: true });
      })
      .catch(() => {});
    return () => { aktiv = false; };
    // Nur beim Oeffnen: `refreshChrome` wechselt je Render die Identitaet.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  if (!daten?.offen) return null;
  // #1280: sofort ausblenden, nicht erst nach der Antwort - bei einem langsamen Server stand die Karte sonst
  // sekundenlang ohne Reaktion da und lud zum zweiten Klick ein.
  async function bestaetigen() {
    erstauswahlBestaetigt = true;
    setDaten({ offen: false });
    try { await postJson("/api/sources/erstauswahl/bestaetigen", {}); } catch {}
    // Danach gilt wieder, was der Server sagt (ein anderes Profil hat seine eigene Erstauswahl).
    erstauswahlBestaetigt = false;
  }
  const namen = daten.namen || [];
  return (
    <Card className="rounded-2xl border border-teal/25" data-erstauswahl>
      <p className="text-sm font-semibold text-ink">
        PBP hat {namen.length} {namen.length === 1 ? "Jobbörse" : "Jobbörsen"}{" "}
        {daten.grundlage === "profil" ? "passend zu deinem Profil" : "für den Start"} ausgewählt
      </p>
      <p className="mt-1 text-[13px] text-muted">{namen.join(", ")}</p>
      <p className="mt-1 text-xs text-muted">
        Mehr Quellen heißt nicht mehr passende Stellen — und jede weitere Quelle verlängert die Suche.
      </p>
      <div className="mt-3 flex flex-wrap gap-2">
        <Button size="sm" onClick={bestaetigen}>Passt so</Button>
        <Button size="sm" variant="ghost" onClick={bestaetigen}>Selbst auswählen (Liste unten)</Button>
      </div>
    </Card>
  );
}

// v1.7.0-beta.36 (#590 Aufgabe B): Profil-basierte Quellen-Empfehlung.
// Zeigt den erkannten Profil-Typ + die empfohlenen Quellen + einen
// "Empfohlene Quellen aktivieren"-Button. User-Vorgabe: PBP fuer alle
// Profil-Typen, nicht nur High-Performer.
function RecommendedSourcesCard({ sources, onActivateMany, onToggle, onDetails, pushToast }) {
  const [data, setData] = useState(null);
  const [busy, setBusy] = useState(false);
  const [collapsed, setCollapsed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api("/api/profile/recommended-sources")
      .then((d) => { if (!cancelled) setData(d); })
      .catch(() => {});
    return () => { cancelled = true; };
  }, []);

  // G70 (#1087 F1): unter "Grundlagen" ist diese Karte der Weg zu den
  // Quellen. Ohne Empfehlung sagt sie, warum, und wo die ganze Liste steht.
  const ohneEmpfehlung = data && data.type === "mixed" && data.confidence < 0.5;
  if (!data || ohneEmpfehlung) {
    return (
      <Card className="rounded-2xl" data-quellen-empfehlung="leer">
        <SectionHeading title="Quellen" description="Welche Jobbörsen PBP für dich durchsucht." />
        <p className="text-sm text-muted">
          {data
            ? "Für eine Empfehlung weiß PBP noch zu wenig über dein Profil. Sobald Stationen und Suchbegriffe stehen, erscheint sie hier."
            : "Die Empfehlung wird geladen."}
        </p>
        {onDetails && (
          <Button size="sm" variant="secondary" className="mt-3" onClick={onDetails}>
            Alle Quellen ansehen
          </Button>
        )}
      </Card>
    );
  }

  const recommended = data.recommended || [];
  const sourceByKey = new Map(
    (sources || []).map((s) => [s.key, s])
  );
  const enabledIds = new Set(
    (sources || [])
      .filter((s) => s.active)
      .map((s) => s.key)
  );
  // #1039: eine defekte Quelle wird nicht angeboten — der Server laesst sie
  // ohnehin weg, das hier ist die zweite Linie.
  const missing = recommended.filter(
    (id) => !enabledIds.has(id) && sourceByKey.has(id) && !sourceByKey.get(id).defekt
  );
  const ausgelassen = data.ausgelassen_defekt || [];
  // #1070: eine Quelle kann aus mehreren Gruenden empfohlen sein
  // (Fachfeld UND Freiberuflichkeit). Alle nennen, nicht den ersten.
  const herkunft = data.quellen_herkunft || {};
  const HERKUNFT_TEXT = { feld: "Berufsfeld", form: "Beschäftigungsform", niveau: "Erfahrungsstufe" };
  function herkunftText(id) {
    return Object.entries(HERKUNFT_TEXT)
      .filter(([k]) => (herkunft[k] || []).includes(id))
      .map(([, label]) => label)
      .join(" + ");
  }

  async function activateAll() {
    setBusy(true);
    // #1039: vorher lief hier je Quelle ein eigener Speichervorgang, der
    // jedes Mal von DERSELBEN alten Auswahl ausging — gespeichert blieb nur
    // die zuletzt aktivierte. Jetzt ein einziger Schritt fuer alle.
    try {
      const activated = await onActivateMany(missing);
      pushToast(
        activated > 0
          ? `${activated} Quelle${activated === 1 ? "" : "n"} aktiviert.`
          : "Bereits alles aktiv.",
        "success"
      );
    } catch (error) {
      pushToast(`Quellen konnten nicht aktiviert werden: ${error.message}`, "danger");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="rounded-2xl" data-quellen-empfehlung="liste">
      <button
        type="button"
        onClick={() => setCollapsed(!collapsed)}
        aria-expanded={!collapsed}
        className="w-full flex items-center justify-between"
      >
        <div className="text-left">
          <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted">
            Empfohlene Quellen für dein Profil
          </p>
          <p className="text-sm text-ink mt-1">
            {data.label}
            {missing.length > 0 && (
              <span className="ml-2 text-amber">
                · {missing.length} noch nicht aktiv
              </span>
            )}
          </p>
        </div>
        <span className="text-muted text-xs">{collapsed ? "▼" : "▲"}</span>
      </button>

      {!collapsed && (
        <div className="mt-3 space-y-3">
          <p className="text-[12px] text-muted">{data.rationale}</p>

          {data.reasons?.length > 0 && (
            <details>
              <summary className="cursor-pointer text-xs uppercase tracking-wider text-muted">
                Wie PBP das erkannt hat
              </summary>
              <ul className="mt-1.5 ml-4 list-disc text-xs text-muted">
                {data.reasons.map((r, i) => (
                  <li key={i}>{r}</li>
                ))}
              </ul>
            </details>
          )}

          <div>
            <p className="text-xs font-semibold text-muted uppercase mb-2">
              Empfohlen ({recommended.length})
            </p>
            {/* G70 (#1087 F1): ein Haken je Quelle statt eines Etiketts mit
                dem internen Schluessel — hier waehlt man die Quellen. */}
            <ul className="space-y-1.5" data-empfehlung-liste>
              {recommended.filter((id) => sourceByKey.has(id)).map((id) => {
                const quelle = sourceByKey.get(id);
                // #1070: woher die Empfehlung kommt (Feld, Form, Stufe).
                const woher = herkunftText(id);
                return (
                  <li key={id}>
                    <label className="flex cursor-pointer items-start gap-2.5 rounded-lg px-2 py-1.5 hover:bg-white/[0.03]">
                      <input
                        type="checkbox"
                        checked={enabledIds.has(id)}
                        disabled={Boolean(quelle.defekt)}
                        onChange={(event) => onToggle?.(quelle, event.target.checked)}
                        className="mt-0.5 h-4 w-4 accent-sky"
                        data-quelle={id}
                      />
                      <span className="min-w-0">
                        <span className="text-sm font-medium text-ink">{quelle.name}</span>
                        {woher && <span className="ml-2 text-[12px] text-muted">empfohlen wegen {woher}</span>}
                        <span className="block text-[12px] text-muted">{quelle.kurz || quelle.beschreibung}</span>
                      </span>
                    </label>
                  </li>
                );
              })}
            </ul>
            {ausgelassen.length > 0 && (
              <p className="mt-2 text-xs text-muted">
                Nicht angeboten, weil derzeit defekt: {ausgelassen.join(", ")}
              </p>
            )}
          </div>

          {missing.length > 0 && (
            <div className="flex items-center gap-2">
              <Button onClick={activateAll} disabled={busy} size="sm">
                {missing.length} fehlende empfohlene Quelle{missing.length === 1 ? "" : "n"} aktivieren
              </Button>
              <span className="text-xs text-muted">
                Du kannst jede Quelle einzeln auch wieder abschalten.
              </span>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}


// v1.7.0-beta.33 (#590-C): Health-Score-Tab im Quellen-Bereich.
// Zeigt pro Scraper Erfolgsquote, Fehlerstatus, Auto-Reactivate-Plan
// (mit Countdown bis Probe-Run) und Reaktivieren-Button.
function ScraperHealthCard({ pushToast }) {
  const [scrapers, setScrapers] = useState([]);
  const [busy, setBusy] = useState(false);
  // #937: null = kein Dialog offen. Der Text wird GEZEIGT, bevor
  // irgendetwas geoeffnet wird — PBP schickt nichts selbst ab.
  const [meldung, setMeldung] = useState(null);

  async function reload() {
    try {
      const r = await api("/api/scraper-health");
      setScrapers(r?.scrapers || []);
    } catch {}
  }
  useEffect(() => { reload(); }, []);

  // #937: nur echte Defekte bekommen den Melde-Knopf. "off" und "tot"
  // koennen eine bewusste Abschaltung sein — dort waere eine Meldung
  // ohne Adressaten. Die endgueltige Entscheidung trifft der Server;
  // hier steht nur, wann der Knopf ueberhaupt erscheint.
  const MELDBARE_STATUS = new Set(["kaputt", "blockiert", "warn", "silent"]);

  async function meldungOeffnen(quelle) {
    try {
      const daten = await api(`/api/scraper-health/${quelle}/meldung`);
      setMeldung(daten);
    } catch (error) {
      pushToast(`Meldung nicht vorbereitbar: ${error.message}`, "danger");
    }
  }

  function statusOf(s) {
    if (!s.is_active) {
      // #722: Fehlerklasse differenziert das frueher pauschale "Aus".
      if (s.error_class === "tot") return "tot";
      if (s.error_class === "kaputt") return "kaputt";
      if (s.error_class === "blockiert") return "blockiert";
      if (s.reactivate_at) return "probing";  // server_weg ODER stumm-Auto
      return "off";
    }
    if (s.consecutive_failures >= 3) return "warn";
    if (s.consecutive_silent >= 2) return "silent";
    if (s.total_runs > 0 && s.total_successes / s.total_runs >= 0.7) return "ok";
    if (s.total_runs > 0) return "warn";
    return "unknown";
  }

  const STATUS_CONFIG = {
    ok:        { color: "bg-teal/80",   label: "OK" },
    warn:      { color: "bg-amber/80",  label: "Warnung" },
    silent:    { color: "bg-amber/80",  label: "Stumm" },
    probing:   { color: "bg-amber/40",  label: "Pausiert (Probe geplant)" },
    blockiert: { color: "bg-amber/70",  label: "Blockiert (403/429)" },
    tot:       { color: "bg-coral/80",  label: "Tot (404)" },
    kaputt:    { color: "bg-coral/80",  label: "Kaputt (Code-Fix)" },
    off:       { color: "bg-coral/70",  label: "Aus" },
    unknown:   { color: "bg-muted/40",  label: "Unbekannt" },
  };

  // #722: Fehlerklasse im Klartext.
  const ERROR_CLASS_LABEL = {
    tot: "Endpoint/Seite weg (404/410)",
    blockiert: "Geblockt / rate-limited (403/429)",
    server_weg: "Server kurz weg (Timeout/5xx/Verbindung)",
    kaputt: "Adapter/Parser defekt — Code-Fix nötig",
  };

  function relativeTime(iso) {
    if (!iso) return "—";
    try {
      const ts = new Date(iso);
      const now = new Date();
      const diffH = Math.round((ts - now) / 3600000);
      if (Math.abs(diffH) < 1) return "in <1h";
      if (diffH < 0) return `vor ${Math.abs(diffH)}h`;
      if (diffH < 24) return `in ${diffH}h`;
      return `in ${Math.round(diffH / 24)}d`;
    } catch {
      return iso.slice(0, 10);
    }
  }

  async function reactivate(name) {
    setBusy(true);
    try {
      await postJson(`/api/scraper-health/${name}/probe-result`, { success: true });
      pushToast(`${name} reaktiviert`, "success");
      await reload();
    } catch (err) {
      pushToast(`Fehler: ${err.message}`, "danger");
    } finally {
      setBusy(false);
    }
  }

  async function deactivate(name) {
    setBusy(true);
    try {
      await postJson(`/api/scraper-health/${name}/toggle`, { active: false });
      pushToast(`${name} deaktiviert`, "success");
      await reload();
    } catch (err) {
      pushToast(`Fehler: ${err.message}`, "danger");
    } finally {
      setBusy(false);
    }
  }

  if (scrapers.length === 0) {
    return null;
  }

  return (
    <Card className="rounded-2xl">
      <SectionHeading
        title="Quellen-Health"
        description="Erfolgsquote pro Scraper, Auto-Reactivate-Plan und Reaktivieren-Buttons."
      />
      <div className="space-y-2">
        {scrapers.map((s) => {
          const status = statusOf(s);
          const cfg = STATUS_CONFIG[status];
          const successRate = s.total_runs > 0
            ? Math.round((s.total_successes / s.total_runs) * 100)
            : 0;
          return (
            <div key={s.scraper_name} className="glass-card p-3 text-[12px]">
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-2 min-w-0 flex-1">
                  <span className={`inline-block h-2 w-2 rounded-full ${cfg.color} shrink-0`} />
                  <span className="font-medium text-ink truncate">{s.scraper_name}</span>
                  <span className="text-xs text-muted">[{cfg.label}]</span>
                </div>
                <div className="flex items-center gap-2 text-xs text-muted shrink-0">
                  <span>{successRate}% Quote</span>
                  <span>·</span>
                  <span>{s.total_successes}/{s.total_runs}</span>
                </div>
              </div>
              <div className="mt-1.5 grid grid-cols-2 gap-2 text-xs text-muted">
                <div>
                  Letzter Lauf: {s.last_run ? new Date(s.last_run).toLocaleString("de-DE") : "—"}
                </div>
                <div>
                  Letzter Erfolg: {s.last_success ? new Date(s.last_success).toLocaleDateString("de-DE") : "—"}
                  {typeof s.last_count === "number" ? ` · ${s.last_count} Treffer` : ""}
                </div>
                {s.error_class && ERROR_CLASS_LABEL[s.error_class] && (
                  <div className="col-span-2 text-muted">
                    Fehlerklasse: <span className="text-ink/80">{ERROR_CLASS_LABEL[s.error_class]}</span>
                  </div>
                )}
                {s.consecutive_failures > 0 && (
                  <div className="text-coral">
                    {s.consecutive_failures} Fehler in Folge
                  </div>
                )}
                {s.consecutive_silent > 0 && (
                  <div className="text-amber">
                    {s.consecutive_silent} Mal stumm
                  </div>
                )}
                {s.reactivate_at && (
                  <div className="text-amber">
                    Probe-Run {relativeTime(s.reactivate_at)} (Versuch {s.reactivate_attempt})
                  </div>
                )}
                {s.retry_after && (
                  <div className="text-coral">
                    Retry-After {relativeTime(s.retry_after)}
                  </div>
                )}
              </div>
              <div className="mt-2 flex gap-2">
                {!s.is_active && (
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => reactivate(s.scraper_name)}
                    disabled={busy}
                  >
                    Jetzt reaktivieren
                  </Button>
                )}
                {s.is_active && (
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => deactivate(s.scraper_name)}
                    disabled={busy}
                  >
                    Deaktivieren
                  </Button>
                )}
                {/* #937: melden, wenn die Quelle defekt ist UND du sie
                    brauchst. Der Defekt allein ist meist bekannt — der
                    Bedarf nicht, und der entscheidet die Reihenfolge.
                    Ob eine Quelle meldbar ist, entscheidet der Server
                    (`services/quellen_meldung.py`): `deprecated` ist
                    eine Entscheidung, kein Defekt (#906). */}
                {MELDBARE_STATUS.has(status) && (
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => meldungOeffnen(s.scraper_name)}
                    disabled={busy}
                  >
                    Quelle melden
                  </Button>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {/* #937: der Text steht VOR dem Oeffnen da. Wer nicht sieht, was
          er meldet, kann nicht entscheiden, ob er es melden will —
          und die Meldung landet oeffentlich auf GitHub. */}
      <Modal
        open={Boolean(meldung)}
        title={`Quelle melden — ${meldung?.quelle || ""}`}
        description="PBP schickt nichts ab. Der Knopf öffnet das GitHub-Formular mit diesen Angaben."
        onClose={() => setMeldung(null)}
        size="md"
        footer={(
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Button
              variant="primary"
              onClick={() => {
                oeffneAdresse(meldung.url);
                setMeldung(null);
              }}
            >
              Formular auf GitHub öffnen
            </Button>
            <Button variant="secondary" onClick={() => setMeldung(null)}>Abbrechen</Button>
          </div>
        )}
      >
        <div className="grid gap-3 text-[13px]">
          {meldung?.vorhandene?.gefunden?.length > 0 ? (
            <div className="rounded-xl border border-amber/20 bg-amber/8 p-3">
              <p className="font-medium text-amber">Dazu gibt es schon eine offene Meldung</p>
              <ul className="mt-1.5 grid gap-1">
                {meldung.vorhandene.gefunden.map((e) => (
                  <li key={e.nummer}>
                    <a href={sichereAdresse(e.url)} target="_blank" rel="noopener noreferrer" className="text-sky hover:underline">
                      {`#${e.nummer} ${e.titel}`}
                    </a>
                  </li>
                ))}
              </ul>
              <p className="mt-1.5 text-[12px] text-muted">
                Ein Kommentar dort hilft mehr als ein zweites Issue — er zeigt,
                dass mehrere Leute die Quelle brauchen.
              </p>
            </div>
          ) : null}
          <div>
            <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted">Das wird übermittelt</p>
            <pre className="mt-1.5 max-h-64 overflow-auto whitespace-pre-wrap rounded-xl border border-white/8 bg-white/[0.03] p-3 text-[12px] text-muted">
              {meldung?.bericht}
            </pre>
          </div>
          <p className="text-[12px] text-muted">{meldung?.hinweis}</p>
        </div>
      </Modal>
    </Card>
  );
}


// v1.7.0-beta.22: PBP-Start-Datum-Feld im Bericht-Tab.
// Daten vor diesem Datum werden im Bewerbungsbericht grau markiert und
// als „nachtraeglich erfasst, moeglicherweise unvollstaendig" gekennzeichnet.
// Auto-Detect aus application_events ist Default; User kann ueberschreiben.
function PbpStartDateField({ pushToast }) {
  const [data, setData] = useState(null);
  const [editing, setEditing] = useState("");
  const [saving, setSaving] = useState(false);

  async function reload() {
    try {
      const d = await api("/api/settings/pbp-start-date");
      setData(d);
      setEditing(d.override || "");
    } catch (err) {
      pushToast(`PBP-Start-Datum laden fehlgeschlagen: ${err.message}`, "danger");
    }
  }

  useEffect(() => { reload(); }, []);

  async function save() {
    setSaving(true);
    try {
      await putJson("/api/settings/pbp-start-date", { date: editing || "" });
      await reload();
      pushToast(editing ? "PBP-Start-Datum gesetzt" : "Auf Auto-Detect zurückgesetzt", "success");
    } catch (err) {
      pushToast(`Speichern fehlgeschlagen: ${err.message}`, "danger");
    } finally {
      setSaving(false);
    }
  }

  if (!data) return null;

  return (
    <div className="mt-5 glass-card p-3 border-sky/15 border">
      <p className="text-sm font-medium text-ink mb-1">PBP-Nutzung gestartet am</p>
      <p className="text-xs text-muted mb-3">
        Steuert, ab welchem Datum die Bewerbungen im Bericht als „mit PBP erfasst" gelten.
        Daten davor werden im PDF grau markiert (nachträglich erfasst, ggf. unvollständig).
        Default: Auto-Detect aus dem ersten Bewerbungs-Ereignis (<strong className="text-ink">{data.auto_detect || "noch keine Daten"}</strong>).
      </p>
      <div className="flex items-center gap-2 flex-wrap">
        <DatumFeld
          value={editing}
          onChange={(iso) => setEditing(iso)}
          disabled={saving}
          className="rounded-lg border border-white/8 bg-white/[0.03] px-3 py-1.5 text-[13px] text-ink"
        />
        <Button size="sm" onClick={save} disabled={saving}>
          {saving ? "..." : "Speichern"}
        </Button>
        {data.override && (
          <Button size="sm" variant="secondary" onClick={() => { setEditing(""); save(); }} disabled={saving}>
            Auf Auto-Detect zurücksetzen
          </Button>
        )}
      </div>
      <p className="text-xs text-muted mt-2">
        Aktuell wirksam: <strong className="text-ink">{data.effective || "—"}</strong>
        {data.override ? " (User-Override)" : " (Auto-Detect)"}
      </p>
    </div>
  );
}


// v1.7.0-beta.20: Auto-Aktionen-Tab
// Schwellwerte fuer Auto-Expire (Bewerbung -> abgelaufen) und
// Auto-Followup-Reconciler. Manueller Trigger fuer Sofort-Lauf.
// v1.7.0-beta.94 (#677/#678): Hintergrund-Automatik — interne Jobsuche +
// Ollama-Lernen nach Zeitplan.
const AUTOMATIK_INTERVALS = [
  { v: 0, l: "Aus" },
  { v: 1, l: "Täglich" },
  { v: 3, l: "Alle 3 Tage" },
  { v: 7, l: "Wöchentlich" },
  { v: 14, l: "Alle 2 Wochen" },
  { v: 30, l: "Monatlich" },
];

function AutomatikSchedulerCard({ pushToast }) {
  const [status, setStatus] = useState(null);
  const [busy, setBusy] = useState(false);

  async function reload() {
    try {
      setStatus(await api("/api/automatik/settings"));
    } catch {
      /* still */
    }
  }
  useEffect(() => { reload(); }, []);

  async function saveInterval(field, value) {
    setBusy(true);
    try {
      await putJson("/api/automatik/settings", { [field]: Number(value) });
      await reload();
      pushToast("Automatik gespeichert.", "success");
    } catch (err) {
      pushToast(err?.message || "Speichern fehlgeschlagen.", "danger");
    } finally {
      setBusy(false);
    }
  }

  async function runNow(kind) {
    setBusy(true);
    try {
      const r = await postJson("/api/automatik/run-now", { kind });
      await reload();
      let msg = "Angestoßen.";
      let ton = "success";
      if (kind === "lernen") {
        // #1107: sagen, was wirklich passiert ist.
        if (r.status === "lernen_aus") {
          msg = r.grund || "Das Lernen ist unter Datenschutz ausgeschaltet.";
          ton = "sky";
        } else if (r.status === "laeuft_bereits") {
          msg = "Ein Lern-Lauf läuft bereits.";
        } else {
          msg = "Lern-Lauf angestoßen.";
        }
      } else if (r.status === "gestartet") {
        msg = "Interne Jobsuche gestartet.";
      } else if (r.status === "keine_internen_quellen") {
        msg = "Keine internen Quellen aktiv — nichts zu suchen.";
      } else if (r.status === "keine_suchbegriffe") {
        // #1096: ohne Suchbegriffe startet auch die Automatik nicht
        msg = "Noch keine Suchbegriffe — lege sie unter Profil › Suche & Bewertung fest.";
        ton = "sky";
      } else if (r.status === "laeuft_bereits") {
        msg = "Eine Jobsuche läuft bereits.";
      }
      pushToast(msg, ton);
    } catch (err) {
      pushToast(err?.message || "Lauf fehlgeschlagen.", "danger");
    } finally {
      setBusy(false);
    }
  }

  if (!status) return null;

  const fmt = (iso) => {
    if (!iso) return "noch nie";
    if (iso === "faellig") return "fällig";
    try {
      return new Date(iso).toLocaleString("de-DE");
    } catch {
      return iso;
    }
  };

  const renderTask = (key, titel, beschreibung, buttonLabel) => (
    <div className="glass-card p-4 space-y-2">
      <h3 className="font-medium text-ink text-sm">{titel}</h3>
      <p className="text-[12px] text-muted">{beschreibung}</p>
      <div className="flex items-center justify-between gap-3">
        <SelectInput
          value={String(status[key].intervall_tage)}
          onChange={(e) => saveInterval(`${key}_intervall_tage`, e.target.value)}
          disabled={busy}
        >
          {AUTOMATIK_INTERVALS.map((o) => (
            <option key={o.v} value={o.v}>{o.l}</option>
          ))}
        </SelectInput>
        <Button variant="secondary" size="sm" onClick={() => runNow(key)} disabled={busy}>
          {buttonLabel}
        </Button>
      </div>
      <p className="text-xs text-muted">
        Letzter Lauf: {fmt(status[key].letzter_lauf)} · Nächster: {fmt(status[key].naechster_lauf)}
      </p>
    </div>
  );

  return (
    <Card className="rounded-2xl">
      <SectionHeading
        title="Automatik im Hintergrund"
        description="PBP sucht und lernt auf Wunsch von selbst nach Zeitplan, solange Claude Desktop läuft."
      />
      <div className="space-y-4">
        {renderTask(
          "jobsuche",
          "Interne Jobsuche",
          "Fragt die Jobbörsen ab, die ohne Browser auskommen. Börsen, die nur im Browser mit Claude gehen, bleiben ein Schritt für dich.",
          "Jetzt suchen",
        )}
        {renderTask(
          "lernen",
          "Lokale KI lernt aus deinen Entscheidungen",
          "Wertet regelmäßig aus, welche Stellen du aussortierst und worauf du dich bewirbst, damit Vorschläge besser passen. Läuft nur, wenn das Lernen unter Datenschutz eingeschaltet ist.",
          "Jetzt lernen",
        )}
        <p className="text-xs text-muted">{status.hinweis}</p>
      </div>
    </Card>
  );
}

// #1092: Die Aussortierung nach der Suche ist eine Automatik, die ohne
// Zutun eingreift — deshalb ein Schalter, Vorgabe aus (#1001, #1037).
function AutoAussortierenCard({ pushToast }) {
  const [an, setAn] = useState(null);
  useEffect(() => {
    api("/api/settings/auto-aussortieren")
      .then((d) => setAn(Boolean(d.an)))
      .catch(() => setAn(false));
  }, []);
  async function umschalten(wert) {
    setAn(wert);
    try {
      await putJson("/api/settings/auto-aussortieren", { an: wert });
      pushToast(wert ? "Aussortieren nach der Suche ist an." : "Aussortieren nach der Suche ist aus.", "success");
    } catch (err) {
      setAn(!wert);
      pushToast(`Speichern fehlgeschlagen: ${err.message}`, "danger");
    }
  }
  return (
    <Card className="rounded-2xl" data-testid="auto-aussortieren-card">
      <label className="flex items-start gap-3 text-sm text-ink">
        <input
          type="checkbox"
          className="mt-1"
          checked={Boolean(an)}
          disabled={an === null}
          onChange={(e) => umschalten(e.target.checked)}
        />
        <span>
          <strong>Nach jeder Suche mit der lokalen KI aussortieren</strong>
          <span className="mt-1 block text-xs text-muted">
            Die lokale KI prüft neue Stellen gegen dein Profil und sortiert aus, was nicht passt.
            Stellen ohne Anzeigentext beurteilt sie nicht. Aussortiertes holst du unter
            Stellen › Aussortiert zurück. Braucht die lokale KI (Einstellungen › Lokale KI).
          </span>
        </span>
      </label>
    </Card>
  );
}

function AutoActionsTab({ pushToast }) {
  const [status, setStatus] = useState(null);
  const [saving, setSaving] = useState(false);
  const [running, setRunning] = useState(false);
  const [lastResult, setLastResult] = useState(null);

  async function reload() {
    try {
      const data = await api("/api/auto-actions/status");
      setStatus(data);
    } catch (err) {
      pushToast(`Status laden fehlgeschlagen: ${err.message}`, "danger");
    }
  }

  useEffect(() => { reload(); }, []);

  async function saveSetting(key, value) {
    setSaving(true);
    try {
      await putJson("/api/auto-actions/settings", { [key]: value });
      await reload();
      pushToast("Gespeichert", "success");
    } catch (err) {
      pushToast(`Speichern fehlgeschlagen: ${err.message}`, "danger");
    } finally {
      setSaving(false);
    }
  }

  // #1139: die Runde läuft einmal am Tag von selbst; hier stellt man das Intervall und den Schalter „von selbst abschließen“.
  async function saveIntervall(value) {
    setSaving(true);
    try {
      await putJson("/api/automatik/settings", { aufraeumen_intervall_tage: Number(value) });
      await reload();
      pushToast("Gespeichert", "success");
    } catch (err) {
      pushToast(`Speichern fehlgeschlagen: ${err.message}`, "danger");
    } finally {
      setSaving(false);
    }
  }

  async function setAbschliessen(wert) {
    setSaving(true);
    try {
      await putJson("/api/auto-actions/settings", { expire_automatisch: wert });
      await reload();
      pushToast(
        wert ? "PBP schließt Bewerbungen ohne Antwort ab jetzt beim täglichen Lauf von selbst ab."
             : "PBP schließt Bewerbungen nur noch ab, wenn du „Jetzt prüfen“ drückst.",
        "success"
      );
    } catch (err) {
      pushToast(`Speichern fehlgeschlagen: ${err.message}`, "danger");
    } finally {
      setSaving(false);
    }
  }

  async function runNow() {
    setRunning(true);
    try {
      const r = await postJson("/api/auto-actions/run", {});
      if (r.status === "laeuft_bereits") {
        pushToast("Eine Prüfung läuft gerade schon — sie ist gleich fertig.", "sky");
        await reload();
        return;
      }
      setLastResult(r);
      await reload();
      const e = r.expire?.expired_count || 0;
      const f = r.followup_reconciler?.created_count || 0;
      pushToast(
        e + f === 0
          ? "Geprüft — nichts zu tun."
          : `${e} abgelaufen, ${f} neue Nachfassungen`,
        "success"
      );
    } catch (err) {
      pushToast(`Lauf fehlgeschlagen: ${err.message}`, "danger");
    } finally {
      setRunning(false);
    }
  }

  if (!status) {
    return <Card className="rounded-2xl"><p className="text-sm text-muted">Lade...</p></Card>;
  }

  const s = status.settings;
  const zeit = (iso) => {
    if (!iso) return "noch nie";
    if (iso === "faellig") return "fällig";
    try {
      return new Date(iso).toLocaleString("de-DE");
    } catch {
      return iso;
    }
  };
  const von = { automatik: " (von selbst)", knopf: " (per Knopf)", claude: " (durch Claude)" }[status.last_run_by] || "";

  return (
    <Card className="rounded-2xl" data-testid="aufraeum-runde-karte">
      <SectionHeading
        title="Bewerbungen im Blick behalten"
        description="PBP prüft das auf Wunsch einmal am Tag von selbst, solange Claude Desktop oder das Dashboard läuft: Es legt Erinnerungen zum Nachfassen an, holt fehlende Anzeigentexte nach und prüft, ob Anzeigen noch bestehen. Bewerbungen ohne Antwort auf „abgelaufen“ zu setzen tut es von selbst nur, wenn du das unten einschaltest. Mit „Jetzt prüfen“ geht alles sofort, auch das Abschließen. Die erste Erinnerung zu einer Bewerbung legt PBP schon beim Absenden an."
      />

      <div className="space-y-5">
        <div className="glass-card p-4 space-y-3">
          <h3 className="font-medium text-ink text-sm">Von selbst prüfen</h3>
          <div className="flex items-center justify-between gap-3">
            <SelectInput
              value={String(status.intervall_tage ?? 1)}
              onChange={(e) => saveIntervall(e.target.value)}
              disabled={saving}
            >
              {AUTOMATIK_INTERVALS.map((o) => (
                <option key={o.v} value={o.v}>{o.l}</option>
              ))}
            </SelectInput>
            <span className="text-xs text-muted" data-testid="aufraeum-naechster-lauf">
              {status.intervall_tage ? `Nächster Lauf: ${zeit(status.naechster_lauf)}` : "Läuft nur, wenn du „Jetzt prüfen“ drückst."}
            </span>
          </div>
          {status.laeuft && <p className="text-xs text-muted">Eine Prüfung läuft gerade.</p>}
        </div>
        <div className="glass-card p-4 space-y-3">
          <h3 className="font-medium text-ink text-sm">Ohne Antwort abschließen</h3>
          <p className="text-[12px] text-muted">
            Kommt so viele Tage lang nichts, setzt PBP die Bewerbung auf
            „abgelaufen“. Sie ist dann nicht weg — meldet sich die Firma doch
            noch, holst du sie mit einem Klick zurück.
          </p>
          <label className="flex items-start gap-3 text-sm text-ink">
            <input
              type="checkbox"
              className="mt-1"
              data-testid="expire-automatisch"
              checked={Boolean(status.expire_automatisch)}
              disabled={saving}
              onChange={(e) => setAbschliessen(e.target.checked)}
            />
            <span>
              <strong>Beim täglichen Lauf von selbst abschließen</strong>
              <span className="mt-1 block text-xs text-muted">
                Aus: PBP schließt nur ab, wenn du unten „Jetzt prüfen“ drückst. Das Abschließen ändert den Stand
                einer Bewerbung, deshalb ist es erst einmal aus.
              </span>
            </span>
          </label>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Nach „beworben“ (Tage)">
              <input
                type="number" min={7} max={365}
                defaultValue={s.expire_default_days}
                onBlur={(e) => {
                  const v = parseInt(e.target.value, 10);
                  if (v && v !== s.expire_default_days) saveSetting("expire_default_days", v);
                }}
                disabled={saving}
                className="w-full rounded-lg border border-white/8 bg-white/[0.03] px-3 py-2 text-[13px] text-ink"
              />
            </Field>
            <Field label="Nach „Eingangsbestätigung“ (Tage)">
              <input
                type="number" min={7} max={180}
                defaultValue={s.expire_eingangsbestaetigung_days}
                onBlur={(e) => {
                  const v = parseInt(e.target.value, 10);
                  if (v && v !== s.expire_eingangsbestaetigung_days) saveSetting("expire_eingangsbestaetigung_days", v);
                }}
                disabled={saving}
                className="w-full rounded-lg border border-white/8 bg-white/[0.03] px-3 py-2 text-[13px] text-ink"
              />
            </Field>
          </div>
        </div>

        <div className="glass-card p-4 space-y-3">
          <h3 className="font-medium text-ink text-sm">Nachfass-Erinnerungen</h3>
          <p className="text-[12px] text-muted">
            Hat eine laufende Bewerbung keine offene Erinnerung, legt PBP beim
            Prüfen eine an — so viele Tage nach dem letzten Schritt. Hakst du
            eine ab, kommt die nächste beim nächsten Prüfen (täglich von selbst oder per
            „Jetzt prüfen“), solange die Bewerbung läuft.
          </p>
          <Field label="Erinnerung nach (Tage seit dem letzten Schritt)">
            <input
              type="number" min={1} max={60}
              defaultValue={s.followup_default_days}
              onBlur={(e) => {
                const v = parseInt(e.target.value, 10);
                if (v && v !== s.followup_default_days) saveSetting("followup_default_days", v);
              }}
              disabled={saving}
              className="w-full max-w-xs rounded-lg border border-white/8 bg-white/[0.03] px-3 py-2 text-[13px] text-ink"
            />
          </Field>
        </div>

        <div className="glass-card p-4 space-y-3">
          <h3 className="font-medium text-ink text-sm">Jetzt prüfen</h3>
          <p className="text-[12px] text-muted" data-testid="aufraeum-letzter-lauf">
            Letzter Lauf: <strong>{zeit(status.last_run_at)}</strong>{von}
          </p>
          <Button size="sm" onClick={runNow} disabled={running}>
            {running ? "Läuft …" : "Jetzt prüfen"}
          </Button>
          {lastResult && (
            <div className="text-[12px] text-muted space-y-1">
              <p>Letzter Lauf: <strong className="text-ink">{lastResult.expire?.expired_count || 0}</strong> abgelaufen, <strong className="text-ink">{lastResult.followup_reconciler?.created_count || 0}</strong> Nachfassungen neu angelegt.</p>
            </div>
          )}
        </div>
      </div>
    </Card>
  );
}


// v1.7.0-beta.56 (#425): Granulare KI-Steuerung — Master + 7 Feature-Toggles.
// Greift fuer Claude-getriebene Tools (Jobsuche, Fit-Analyse, CV-Anpassung,
// Anschreiben, Doku-Analyse, Coaching, Ersterfassung, Hinweise).
const KI_FEATURE_DEFS = [
  { id: "jobsuche", label: "Jobsuche via Claude",
    desc: "Erlaubt Claude, jobsuche_starten() aufzurufen. Dashboard-Button bleibt unabhängig nutzbar." },
  { id: "dokumentenanalyse", label: "Dokumentenanalyse",
    desc: "Profil-Daten aus hochgeladenen Lebensläufen, Zeugnissen und Anschreiben extrahieren. Aus: Claude liest auch keine Dokumente und Mails mehr." },
  { id: "stellenanalyse", label: "Stellenanalyse / Fit-Bewertung",
    desc: "Fit-Analyse, Skill-Gap-Analyse und Verfeinerung der Punkte für einzelne Stellen." },
  { id: "bewerbungserstellung", label: "Bewerbungs-Erstellung",
    desc: "Angepasste Lebensläufe, Fachprofile und Anschreiben generieren." },
  { id: "coaching", label: "Interview- und Verhandlungs-Coaching",
    desc: "Interview-Vorbereitung, Gehaltsverhandlung, Ablehnungs-Analyse." },
  { id: "ersterfassung", label: "Profil-Ersterfassung via Claude",
    desc: "Geführtes Profil-Interview. Profil bleibt manuell pflegbar wenn aus." },
  { id: "guidance", label: "KI-Hinweise im Dashboard",
    desc: "Hinweise und Empfehlungen die explizit auf Claude verweisen." },
];

// #1456 (Nebenbefund): die Erfolgsmeldung nannte den Rohwert („stellenanalyse aktiviert.“); sie nennt die Bezeichnung.
function kiFeatureLabel(field) {
  if (field === "master") return "Master-Schalter";
  return KI_FEATURE_DEFS.find((f) => f.id === field)?.label || field;
}

function KIFeaturesCard({ pushToast, hervorheben = null }) {
  const [features, setFeatures] = useState(null);
  const [busy, setBusy] = useState(false);
  const hervorRef = useRef(null);

  // #1457: ein Link aus dem Chat (`?ki=<schalter>`) hebt den Schalter hervor und scrollt hin — er schaltet nichts.
  useEffect(() => {
    if (hervorheben && features && hervorRef.current) {
      hervorRef.current.scrollIntoView?.({ block: "center", behavior: "smooth" });
    }
  }, [hervorheben, features]);

  async function reload() {
    try {
      const data = await api("/api/settings/ki-features");
      setFeatures(data?.features || null);
    } catch (err) {
      pushToast(`KI-Steuerung laden: ${err.message}`, "danger");
    }
  }

  useEffect(() => { reload(); }, []);

  async function patch(field, value) {
    setBusy(true);
    try {
      const res = await putJson("/api/settings/ki-features",
        { features: { [field]: value } });
      if (res?.features) setFeatures(res.features);
      pushToast(value
        ? `${kiFeatureLabel(field)} aktiviert.`
        : `${kiFeatureLabel(field)} deaktiviert.`, "success");
    } catch (err) {
      pushToast(`Änderung fehlgeschlagen: ${err.message}`, "danger");
      await reload();
    } finally {
      setBusy(false);
    }
  }

  if (!features) {
    return (
      <Card className="rounded-2xl">
        <p className="text-sm text-muted">Lade KI-Steuerung...</p>
      </Card>
    );
  }

  const masterOff = !features.master;

  return (
    <Card className="rounded-2xl">
      <SectionHeading
        title="Was Claude bearbeiten darf"
        description="Gespeichert wird lokal auf deinem Rechner; was du mit Claude bearbeitest, geht an Anthropic. Ist ein Schalter aus, führt PBP diese Funktion nicht aus und sagt das. Bei „Dokumentenanalyse“ liest Claude dann auch keine Dokumente und Mails mehr. Dein Profil, deine Bewerbungen und die Stellen kann Claude weiterhin lesen, sonst arbeitet fast nichts mehr; wer gar nichts weitergeben will, trennt PBP in Claude Desktop. Änderungen wirken sofort."
      />

      <label className="flex items-start gap-3 cursor-pointer p-3 glass-card border-sky/15 mb-4">
        <input
          type="checkbox"
          checked={!!features.master}
          onChange={(e) => patch("master", e.target.checked)}
          disabled={busy}
          className="mt-1 h-4 w-4 cursor-pointer"
        />
        <div className="flex-1">
          <p className="text-sm font-semibold text-ink">Master-Schalter</p>
          <p className="text-[12px] text-muted mt-1 leading-snug">
            Wenn aus: Claude blockt ALLE KI-Operationen mit einem Hinweis,
            wo du das wieder anschaltest. Manuelle Tools (Profil pflegen,
            Bewerbungen tracken, Standard-CV exportieren) und der
            Dashboard-Button "Jetzt suchen" bleiben unabhängig nutzbar.
          </p>
        </div>
      </label>

      <div className={`space-y-2 ${masterOff ? "opacity-50" : ""}`}>
        {KI_FEATURE_DEFS.map((f) => (
          <label
            key={f.id}
            ref={hervorheben === f.id ? hervorRef : undefined}
            data-ki-schalter={f.id}
            data-hervorgehoben={hervorheben === f.id ? "ja" : undefined}
            className={`flex items-start gap-3 cursor-pointer p-3 glass-card ${hervorheben === f.id ? "ring-2 ring-sky" : ""}`}
          >
            <input
              type="checkbox"
              checked={!!features[f.id]}
              onChange={(e) => patch(f.id, e.target.checked)}
              disabled={busy || masterOff}
              className="mt-1 h-4 w-4 cursor-pointer"
            />
            <div className="flex-1">
              <p className="text-sm font-medium text-ink">{f.label}</p>
              <p className="text-[12px] text-muted mt-1 leading-snug">
                {f.desc}
              </p>
            </div>
          </label>
        ))}
      </div>

      {masterOff && (
        <p className="mt-3 text-[12px] text-amber">
          Master-Schalter ist aus — die einzelnen Toggles sind ohne Wirkung,
          bis der Master wieder aktiv ist.
        </p>
      )}
    </Card>
  );
}

// v1.7.0-beta.67 (#638 Stufe 5): Feedback-Loop-Anzeige.
// beta.104 (#689 / F21): Liste der Auto-Aussortierungen mit KI-Begruendung
// und Zurueckholen-Aktion — vorher zeigte nur die Kachel "N automatisch
// aussortiert", ohne dass man sah WELCHE Stellen es traf.
function AutoDismissedSection() {
  const [data, setData] = useState(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState("");
  const load = () => api("/api/local-ai/auto-dismissed?limit=50").then(setData).catch(() => {});
  useEffect(() => { load(); }, []);
  if (!data || !data.count) return null;
  const restore = async (hash) => {
    setBusy(hash);
    try {
      await postJson("/api/jobs/restore", { hash });
      await load();
    } catch {} finally { setBusy(""); }
  };
  return (
    <div className="glass-card p-3 mb-4">
      <button type="button" className="w-full flex items-center justify-between text-left"
        onClick={() => setOpen(!open)}>
        <p className="text-xs font-semibold text-muted uppercase tracking-wide">
          Was wurde aussortiert? ({data.count})
        </p>
        <span className="text-muted text-xs">{open ? "▲" : "▼"}</span>
      </button>
      {open && (
        <div className="mt-2 space-y-1.5 max-h-72 overflow-y-auto pr-1">
          {data.items.map((j) => (
            <div key={j.hash} className="flex items-start justify-between gap-2 rounded-lg border border-white/[0.04] px-2.5 py-1.5">
              <div className="min-w-0 flex-1">
                <p className="text-[12px] text-ink truncate">{j.title} <span className="text-muted">— {j.company}</span></p>
                {j.begruendung && <p className="text-xs text-muted truncate" title={j.begruendung}>{j.begruendung}</p>}
              </div>
              <button type="button" disabled={busy === j.hash}
                onClick={() => restore(j.hash)}
                className="shrink-0 rounded-lg bg-teal/15 px-2 py-1 text-xs font-semibold text-teal hover:bg-teal/25 disabled:opacity-50">
                {busy === j.hash ? "..." : "Zurückholen"}
              </button>
            </div>
          ))}
          <p className="text-xs text-muted pt-1">
            Zurückgeholte Stellen erscheinen wieder im Stellen-Tab, und die lokale KI lernt aus jeder Korrektur.
          </p>
        </div>
      )}
    </div>
  );
}

// beta.104 (#689 / F21): Lernprotokoll — was die lokale KI gelernt hat,
// dauerhaft einsehbar. v1.7.6 (#689-Rest): Eintraege einzeln stummschalten
// und komplett zuruecksetzen — der User behaelt die Kontrolle darueber,
// was Ollama gelernt hat.
function LernprotokollSection() {
  const [items, setItems] = useState(null);
  const [open, setOpen] = useState(false);
  const [confirmReset, setConfirmReset] = useState(false);
  useEffect(() => {
    api("/api/learning/insights?only_active=0&limit=20")
      .then((r) => setItems(r?.items || r?.insights || []))
      .catch(() => setItems([]));
  }, []);
  if (!items || !items.length) return null;

  async function stummschalten(id) {
    try {
      await deleteRequest(`/api/learning/insights/${id}`);
    } catch {}
    setItems((cur) => cur.map((it) =>
      it.id === id ? { ...it, is_active: 0 } : it));
  }

  async function alleZuruecksetzen() {
    if (!confirmReset) {
      setConfirmReset(true);
      window.setTimeout(() => setConfirmReset(false), 5000);
      return;
    }
    try {
      await postJson("/api/learning/insights/reset", {});
    } catch {}
    setItems([]);
    setConfirmReset(false);
  }

  return (
    <div className="glass-card p-3 mb-4">
      <button type="button" className="w-full flex items-center justify-between text-left"
        onClick={() => setOpen(!open)}>
        <p className="text-xs font-semibold text-muted uppercase tracking-wide">
          Gelernte Aussagen ({items.length})
        </p>
        <span className="text-muted text-xs">{open ? "▲" : "▼"}</span>
      </button>
      {open && (
        <div className="mt-2 space-y-1.5 max-h-72 overflow-y-auto pr-1">
          {items.map((it, i) => (
            <div key={it.id || i}
              className={`flex items-start gap-2 rounded-lg border border-white/[0.04] px-2.5 py-1.5 ${it.is_active === 0 ? "opacity-45" : ""}`}>
              <div className="flex-1 min-w-0">
                <p className="text-[12px] text-ink">
                  {it.title || it.titel || it.insight_type}
                  {it.is_active === 0 && (
                    <span className="ml-2 text-xs text-muted">stummgeschaltet</span>
                  )}
                </p>
                {(it.recommendation || it.empfehlung) && (
                  <p className="text-xs text-muted">{it.recommendation || it.empfehlung}</p>
                )}
                {/* #792 Punkt 4: worauf die Aussage beruht — Fallzahl, Sicherheit, Belege */}
                <ErkenntnisBeleg insight={it} />
              </div>
              {it.id != null && it.is_active !== 0 && (
                <button type="button" onClick={() => stummschalten(it.id)}
                  className="text-xs text-muted hover:text-coral shrink-0"
                  title="Diesen Lern-Eintrag stummschalten — er beeinflusst Hinweise und Vorschläge nicht mehr">
                  stumm
                </button>
              )}
            </div>
          ))}
          <div className="flex items-center justify-between pt-1">
            <p className="text-xs text-muted">
              Basis: deine Aussortier-Entscheidungen + Nutzungsmuster.
            </p>
            <button type="button" onClick={alleZuruecksetzen}
              className={`text-xs ${confirmReset ? "text-coral font-semibold" : "text-muted hover:text-coral"}`}
              title="Löscht das komplette Lernprotokoll — Ollama lernt danach von vorn. Deine Stellen und Bewerbungen sind nicht betroffen.">
              {confirmReset ? "Wirklich alles löschen? (nochmal klicken)" : "Alles zurücksetzen"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

// Zeigt wie viele Stellen Ollama automatisch aussortiert hat und — sobald
// genug Datenbasis (>= 5) — wie treffsicher die Auto-Entscheidungen waren
// (gemessen daran wie oft der User sie korrigiert hat).
function OllamaAccuracyCard() {
  const [acc, setAcc] = useState(null);
  useEffect(() => {
    api("/api/llm/accuracy").then(setAcc).catch(() => {});
  }, []);
  const lern = acc && acc.lernstand;
  if (lern && lern.gesehen > 0) {
    // #1396: die Gegenprobe der lokalen KI gegen deine Entscheidungen und die von Claude.
    const q = lern.trefferquote_prozent;
    const qFarbe = q == null ? "text-muted" : q >= 85 ? "text-teal" : q >= 65 ? "text-amber" : "text-coral";
    const woche = (lern.verlauf || []).slice(-4);
    return (
      <div className="glass-card p-3 mb-4 border-teal/15" data-testid="ki-lernstand">
        <p className="text-xs font-semibold text-muted uppercase tracking-wide mb-2">
          Wie gut bewertet die lokale KI?
        </p>
        <div className="grid grid-cols-3 gap-2 text-center">
          <div>
            <p className="text-lg font-bold text-ink">{lern.gesehen}</p>
            <p className="text-xs text-muted">Stellen<br/>beurteilt</p>
          </div>
          <div>
            <p className="text-lg font-bold text-ink">{lern.bewertet}</p>
            <p className="text-xs text-muted">mit deiner Entscheidung<br/>verglichen</p>
          </div>
          <div>
            <p className={`text-lg font-bold ${qFarbe}`}>{q == null ? "—" : `${q} %`}</p>
            <p className="text-xs text-muted">Trefferquote</p>
          </div>
        </div>
        <p className="text-sm text-ink mt-2" data-testid="ki-lernstand-satz">{lern.satz}</p>
        {lern.grund && lern.grund.quote_prozent != null && (
          <p className="text-xs text-muted mt-1">
            Den Grund hat sie in {lern.grund.quote_prozent} % getroffen (nur dort, wo er sich vergleichen lässt).
          </p>
        )}
        {woche.length > 1 && (
          <p className="text-xs text-muted mt-1">
            Verlauf: {woche.map((w) => `${w.woche.slice(-3)} ${w.quote_prozent} %`).join(" · ")}
          </p>
        )}
        {(lern.groesste_abweichungen || []).length > 0 && (
          <ul className="text-xs text-muted mt-2 space-y-0.5">
            {lern.groesste_abweichungen.slice(0, 3).map((a, i) => (
              <li key={i}>
                „{a.titel}“: Die KI sagte {a.ki_sagte === "PASST" ? "passt" : "passt nicht"}, richtig war {a.richtig_war === "passt_nicht" ? "passt nicht" : "passt"}.
              </li>
            ))}
          </ul>
        )}
        <p className="text-xs text-muted mt-2">
          Es gibt nichts einzustellen: Die KI lernt von selbst aus deinen Entscheidungen und denen von Claude, solange sie eingeschaltet ist.
        </p>
      </div>
    );
  }
  if (!acc || !acc.auto_aussortiert_gesamt) {
    return null; // Noch keine Auto-Aussortierungen → Card ausblenden
  }
  const genau = acc.genauigkeit_prozent;
  const genauColor = genau == null ? "text-muted"
    : genau >= 85 ? "text-teal"
    : genau >= 65 ? "text-amber" : "text-coral";
  return (
    <div className="glass-card p-3 mb-4 border-teal/15">
      <p className="text-xs font-semibold text-muted uppercase tracking-wide mb-2">
        Ollama-Leistung (Auto-Aussortierung)
      </p>
      <div className="grid grid-cols-3 gap-2 text-center">
        <div>
          <p className="text-lg font-bold text-ink">{acc.auto_aussortiert_gesamt}</p>
          <p className="text-xs text-muted">automatisch<br/>aussortiert</p>
        </div>
        <div>
          <p className="text-lg font-bold text-amber">{acc.reaktiviert}</p>
          <p className="text-xs text-muted">von dir<br/>zurückgeholt</p>
        </div>
        <div>
          <p className={`text-lg font-bold ${genauColor}`}>
            {genau == null ? "—" : `${genau}%`}
          </p>
          <p className="text-xs text-muted">Treffer-<br/>genauigkeit</p>
        </div>
      </div>
      <p className="text-xs text-muted mt-2">
        {acc.datenbasis_ausreichend
          ? "Genauigkeit = Anteil der Auto-Entscheidungen, die du NICHT korrigiert hast. Je mehr du selbst aussortierst, desto besser lernt Ollama (Few-Shot)."
          : "Genauigkeit wird ab 5 Auto-Entscheidungen angezeigt — noch zu wenig Datenbasis."}
      </p>
    </div>
  );
}

// #973: Wohin PBP schreibt und woher es die Vorlage nimmt.
// Ein ungueltiger Pfad wird vom Server ABGEWIESEN und nicht gespeichert —
// die Karte zeigt die Begruendung, statt Erfolg zu melden (#988).
//
// #1173: dieselbe Komponente steht an ZWEI Orten — als eigene Karte unter Einstellungen › Ordner und (`eingebettet`) in der Karte
// „Deine eigenen Ordner“ unter Speicher & Downloads. `onGespeichert` sagt der Speicher-Seite, dass sie neu messen soll.
function AblageOrdnerCard({ pushToast, onGespeichert, eingebettet = false }) {
  const [stand, setStand] = useState(null);
  const [ausgabe, setAusgabe] = useState("");
  const [vorlagen, setVorlagen] = useState("");
  const [fehler, setFehler] = useState({});
  const [speichert, setSpeichert] = useState("");

  const laden = useEffectEvent(async () => {
    try {
      const d = await api("/api/settings/ablage");
      setStand(d);
      setAusgabe(d.ausgabe_eingestellt || "");
      setVorlagen(d.vorlagen_ordner || "");
    } catch (err) {
      pushToast(`Ablage-Einstellungen: ${err.message}`, "danger");
    }
  });

  useEffect(() => { laden(); }, []);

  if (!stand) return null;

  async function speichern(art, pfad) {
    setSpeichert(art);
    setFehler((f) => ({ ...f, [art]: null }));
    try {
      // Leer heisst „zuruecksetzen“ und wird auch leer geschickt: ein Platzhalter wie „-“ wurde vom Server als relativer Pfad gelesen und
      // abgewiesen, das Zuruecksetzen endete seit v1.7.59 mit „HTTP 400“ (#1173).
      const d = await putJson("/api/settings/ablage", { art, pfad: pfad.trim() });
      setStand(d);
      pushToast(
        art === "ausgabe"
          ? (d.ausgabe_befund === "eigener_ordner"
              ? "Erzeugte Dateien landen ab jetzt in deinem Ordner."
              : "Ausgabe-Ordner zurückgesetzt — PBP nutzt wieder den Datenordner.")
          : (d.vorlagen_ordner
              ? "Vorlagen-Ordner gesetzt."
              : "Vorlagen-Ordner zurückgesetzt — PBP nutzt das eingebaute Layout."),
        "success",
      );
      onGespeichert?.();
    } catch (err) {
      // Der Server liefert die Begruendung im Body (`hinweis`); sie gehoert an das Feld, nicht in einen Toast, der wieder verschwindet.
      // `err.message` allein war oft nur „HTTP 400“ — der Mensch erfuhr nie, WARUM sein Pfad nicht gespeichert wurde (#1173).
      const text = String(err?.payload?.hinweis || err?.message || err);
      setFehler((f) => ({ ...f, [art]: text }));
      pushToast("Der Pfad wurde nicht gespeichert — siehe Begründung am Feld.", "amber");
    } finally {
      setSpeichert("");
    }
  }

  const felder = (
    <>
      <Field label="Ausgabe-Ordner (leer = Datenordner von PBP)">
        <div className="flex flex-wrap items-center gap-2">
          <TextInput
            value={ausgabe}
            placeholder="z.B. D:\Bewerbungen"
            onChange={(e) => setAusgabe(e.target.value)}
            disabled={speichert === "ausgabe"}
          />
          <Button size="sm" type="button" disabled={speichert === "ausgabe"}
                  onClick={() => speichern("ausgabe", ausgabe)}>
            Speichern
          </Button>
        </div>
      </Field>
      <p className="mt-1 text-[13px] text-muted">
        Lebenslauf, Anschreiben, Fachprofil, Berichte und Profil-Sicherungen
        werden direkt dort abgelegt. Kein Umkopieren mehr.
      </p>
      {fehler.ausgabe && <p className="mt-2 text-[13px] text-coral">{fehler.ausgabe}</p>}
      {/* Eingebettet sagt die Karte darueber schon, wohin die Dateien gehen (Pfad oder Hinweis). Dasselbe darunter nochmal zu lesen
          verwirrt nur: bei verschwundenem Ordner stand der Satz zweimal da. Der Pfad bleibt nur dort, wo der Hinweis ihn nicht nennt. */}
      {stand.ausgabe_befund === "ausweich" && !eingebettet && (
        <p className="mt-2 text-[13px] text-amber">{stand.hinweis_ausgabe}</p>
      )}
      {(!eingebettet || stand.ausgabe_befund === "ausweich") && (
        <p className="mt-2 text-[12px] text-muted">
          Aktuell: <span className="font-mono">{stand.ausgabe_ordner}</span>
        </p>
      )}

      <div className="mt-5 border-t border-white/5 pt-4">
        <Field label="Vorlagen-Ordner (leer = eingebautes Layout)">
          <div className="flex flex-wrap items-center gap-2">
            <TextInput
              value={vorlagen}
              placeholder="z.B. D:\Bewerbungen\Vorlagen"
              onChange={(e) => setVorlagen(e.target.value)}
              disabled={speichert === "vorlagen"}
            />
            <Button size="sm" type="button" disabled={speichert === "vorlagen"}
                    onClick={() => speichern("vorlagen", vorlagen)}>
              Speichern
            </Button>
          </div>
        </Field>
        <p className="mt-1 text-[13px] text-muted">
          Legst du dort eine <span className="font-mono">lebenslauf.docx</span>,{" "}
          <span className="font-mono">anschreiben.docx</span> oder{" "}
          <span className="font-mono">fachprofil.docx</span> ab, baut PBP das
          Dokument auf dieser Grundlage — deine Schriften, Ränder, Kopf- und
          Fusszeilen bleiben. Fehlt eine Datei, gilt für sie das eingebaute
          Layout.
        </p>
        {fehler.vorlagen && <p className="mt-2 text-[13px] text-coral">{fehler.vorlagen}</p>}
        <p className="mt-2 text-[12px] text-muted">{stand.hinweis_vorlagen}</p>
      </div>
    </>
  );

  // Eingebettet (Speicher & Downloads) steht die Ueberschrift schon in der Karte darueber.
  if (eingebettet) {
    return <div className="mt-4 border-t border-white/5 pt-4" data-ablage-eingebettet>{felder}</div>;
  }
  return (
    <Card className="rounded-2xl">
      <SectionHeading
        title="Ordner für Dokumente und Vorlagen"
        description="Wohin PBP erzeugte Dateien legt — und woher es dein Layout nimmt."
      />
      {felder}
    </Card>
  );
}

// #1001: Ollama mit PBP starten. Vorgabe AUS — PBP startet keine fremden
// Programme, solange niemand darum bittet. Der Block steht in allen drei
// Varianten, denn gebraucht wird er ausgerechnet dann, wenn Ollama gerade
// NICHT laeuft.
function OllamaAutostartBlock({ pushToast }) {
  const [stand, setStand] = useState(null);

  useEffect(() => {
    api("/api/llm/autostart").then(setStand).catch(() => {});
  }, []);

  if (!stand) return null;

  async function umschalten(an) {
    try {
      const neu = await putJson("/api/llm/autostart", { an });
      setStand(neu);
      if (neu.warnung) {
        pushToast(neu.warnung, "amber", { duration: 6000 });
      } else if (an && neu.wirkung !== "bereit") {
        pushToast(neu.hinweis, "amber", { duration: 6000 });
      } else {
        pushToast(an ? "Ollama startet künftig mit PBP." : "Autostart ist aus.", "success");
      }
    } catch (err) {
      pushToast(`Konnte den Autostart nicht setzen: ${err.message}`, "danger");
    }
  }

  return (
    <div className="glass-card p-4 mb-4">
      <label className="flex items-start gap-3 cursor-pointer">
        <input
          type="checkbox"
          checked={!!stand.autostart}
          onChange={(e) => umschalten(e.target.checked)}
          className="mt-1"
        />
        <span>
          <span className="block font-medium text-ink">Ollama mit PBP starten</span>
          <span className="mt-1 block text-sm text-muted">
            Dann steht die lokale KI auch nach einem Neustart des Rechners bereit,
            ohne dass du hier erst den Knopf drücken musst. Ob Ollama mit PBP
            endet, stellst du darunter ein.
          </span>
        </span>
      </label>
      {stand.autostart && stand.wirkung !== "bereit" && (
        <p className="mt-3 text-[13px] text-amber">{stand.hinweis}</p>
      )}
      {stand.autostart && !stand.ollama_gefunden && (
        <p className="mt-2 text-[13px] text-amber">
          Ollama ist auf diesem Rechner nicht zu finden — die Einstellung ist
          gespeichert, wirkt aber erst nach der Installation.
        </p>
      )}
    </div>
  );
}

// #1086: Ollama beenden. Den meisten Speicher belegt das geladene Modell,
// auch Stunden nachdem PBP zuletzt benutzt wurde. Die Rueckfrage fuer
// "immer" kommt beim Einschalten: PBP endet meist mit Claude Desktop, und
// dann kann niemand mehr antworten.
function OllamaBeendenBlock({ pushToast }) {
  const [stand, setStand] = useState(null);

  useEffect(() => {
    api("/api/llm/autostop").then(setStand).catch(() => {});
  }, []);

  if (!stand) return null;

  async function setzen(wert) {
    let bestaetigt = false;
    if (wert === "immer") {
      if (!(await bestaetigen({ text: "Ollama wirklich IMMER mit PBP beenden? Auch wenn es schon vorher lief oder ein anderes Programm es benutzt. Beim Beenden kann PBP nicht mehr fragen." }))) return;
      bestaetigt = true;
    }
    try {
      const neu = await putJson("/api/llm/autostop", { wert, bestaetigt });
      setStand(neu);
      pushToast(neu.wirkung, "success", { duration: 5000 });
    } catch (err) {
      pushToast(`Konnte die Einstellung nicht setzen: ${err.message}`, "danger");
    }
  }

  async function jetztBeenden() {
    if (!(await bestaetigen({ text: "Ollama jetzt beenden? Die lokale KI ist danach nicht erreichbar, bis du sie wieder startest." }))) return;
    try {
      const r = await postJson("/api/llm/stop", { bestaetigt: true });
      pushToast(r.hinweis || "Ollama ist beendet.", r.status === "beendet" ? "success" : "amber", { duration: 6000 });
    } catch (err) {
      pushToast(`Ollama liess sich nicht beenden: ${err.message}`, "danger");
    }
  }

  async function verknuepfung() {
    try {
      const r = await postJson("/api/llm/stop-verknuepfung", {});
      pushToast(`Verknüpfung angelegt: ${r.verknuepfung}`, "success", { duration: 6000 });
    } catch (err) {
      pushToast(`Verknüpfung nicht angelegt: ${err.message}`, "danger");
    }
  }

  return (
    <div className="glass-card p-4 mb-4">
      <span className="block font-medium text-ink">Ollama beenden</span>
      <span className="mt-1 block text-sm text-muted">
        Ollama hält das Modell im Arbeitsspeicher, auch wenn du PBP stundenlang
        nicht benutzt.
      </span>
      <label className="mt-3 flex flex-wrap items-center gap-2 text-sm text-ink">
        <span>Beim Beenden von PBP:</span>
        <select
          value={stand.beim_beenden}
          onChange={(e) => setzen(e.target.value)}
          className="rounded-md border border-white/10 bg-transparent px-2 py-1"
        >
          <option value="aus">Ollama weiterlaufen lassen</option>
          <option value="gestartet">beenden, wenn PBP es gestartet hat</option>
          <option value="immer">immer beenden</option>
        </select>
      </label>
      <p className="mt-2 text-[13px] text-muted">{stand.wirkung}</p>
      <div className="mt-3 flex flex-wrap gap-2">
        <Button type="button" size="sm" variant="secondary" onClick={jetztBeenden}>
          Ollama jetzt beenden
        </Button>
        <Button type="button" size="sm" variant="secondary" onClick={verknuepfung}>
          Desktop-Verknüpfung anlegen
        </Button>
      </div>
    </div>
  );
}

// #1154: Stand des laufenden Modell-Downloads — Balken, Prozent und ein Satz.
function ModellFortschritt({ job, modell }) {
  const p = downloadProzent(job);
  return (
    <div className="glass-card p-3 mb-4 border-sky/20" role="status" aria-live="polite" data-testid="modell-fortschritt">
      <div className="flex items-center justify-between gap-3">
        <p className="text-sm font-medium text-ink">{modell} wird geladen</p>
        <span className="text-xs text-muted">{p} %</span>
      </div>
      <div
        className="my-2 h-2 overflow-hidden rounded bg-white/10"
        role="progressbar"
        aria-valuenow={p}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <div className="h-full bg-sky transition-all" style={{ width: `${p}%` }} />
      </div>
      <p className="text-xs text-muted">{downloadText(job, modell)}</p>
    </div>
  );
}

function LocalAITab({ pushToast }) {
  const [status, setStatus] = useState(null);
  const [recommended, setRecommended] = useState([]);
  // v1.7.97 (#785): der Katalog nennt seinen Stand.
  const [katalogStand, setKatalogStand] = useState("");
  const [pulling, setPulling] = useState(false);
  const [pullModel, setPullModel] = useState(null);
  // #1154: der Stand des laufenden Downloads; eine Abfrageschleife je Seite.
  const [pullJob, setPullJob] = useState(null);
  const pullLaeuft = useRef(false);
  const seiteDa = useRef(true);
  useEffect(() => () => { seiteDa.current = false; }, []);

  const reloadStatus = useEffectEvent(async (force = false) => {
    try {
      // v1.7.0-beta.62 (#638): force=true bypasst den 30s-Cache und liefert
      // immer einen frischen Status. Wichtig beim Tab-Mount damit User
      // nicht 30s lang den Status vor seiner Aktion sieht.
      const url = force ? "/api/llm/status?refresh=1" : "/api/llm/status";
      const data = await api(url);
      setStatus(data);
    } catch (err) {
      pushToast(`Lokale-KI-Status: ${err.message}`, "danger");
    }
  });

  useEffect(() => {
    // v1.7.0-beta.62: beim Tab-Mount IMMER force-refresh — User sieht
    // den echten Status, nicht den 30s-Cache.
    reloadStatus(true);
    api("/api/llm/recommended-models")
      .then((d) => { setRecommended(d?.models || []); setKatalogStand(d?.stand_text || ""); })
      .catch(() => {});
    // #1154: lief beim Laden der Seite schon ein Download, zeigt sie dessen Stand weiter an.
    api("/api/llm/pull")
      .then((d) => {
        if (d?.job && !downloadEnde(d.job)) downloadFolgen(d.job.job_id, d.job.model, d.job);
      })
      .catch(() => {});
  }, []);

  if (!status) {
    return <Card className="rounded-2xl"><p className="text-sm text-muted">Lade Lokale-KI-Status...</p></Card>;
  }

  async function setState(state) {
    try {
      await putJson("/api/llm/state", { state });
      await reloadStatus();
      pushToast(`Status gesetzt: ${state}`, "success");
    } catch (err) {
      pushToast(`Konnte Status nicht setzen: ${err.message}`, "danger");
    }
  }

  async function selectModel(modelId) {
    try {
      await putJson("/api/llm/model", { model: modelId });
      await reloadStatus();
      pushToast(`Modell gesetzt: ${modelId}`, "success");
    } catch (err) {
      pushToast(`Konnte Modell nicht setzen: ${err.message}`, "danger");
    }
  }

  // #1154: verfolgt einen laufenden Download bis zum Ende und zeigt dabei Prozent und Satz.
  async function downloadFolgen(jobId, modell, start = null) {
    if (pullLaeuft.current) return;
    pullLaeuft.current = true;
    setPulling(true);
    setPullModel(modell);
    setPullJob(start);
    try {
      const job = await downloadVerfolgen((id) => api(`/api/llm/pull/${id}`), jobId, {
        beiStand: (j) => { if (seiteDa.current) setPullJob(j); },
        abgebrochen: () => !seiteDa.current,
      });
      if (!job) return;
      if (job.status === "fertig") {
        pushToast(`${modell} ist installiert.`, "success");
        await selectModel(modell);
        await setState("active");
      } else {
        pushToast(downloadText(job, modell), "danger", { duration: 12000 });
      }
    } catch (err) {
      pushToast(`Download fehlgeschlagen: ${err.message}`, "danger");
    } finally {
      pullLaeuft.current = false;
      if (seiteDa.current) {
        setPulling(false);
        setPullModel(null);
        setPullJob(null);
        await reloadStatus();
      }
    }
  }

  async function pullModelTrigger(modelId) {
    try {
      // Der Aufruf startet den Download im Hintergrund und antwortet sofort (#1154).
      const start = await postJson("/api/llm/pull", { model: modelId });
      if (!start?.job_id) throw new Error(start?.error || "Der Download ließ sich nicht starten.");
      if (start.status === "laeuft_schon" && !start.gleiches_modell) {
        pushToast(`Es läuft schon ein Download (${start.model}). Warte, bis er fertig ist.`, "amber", { duration: 8000 });
      }
      await downloadFolgen(start.job_id, start.model || modelId);
    } catch (err) {
      pushToast(`Download fehlgeschlagen: ${err.message}`, "danger");
      setPulling(false);
      setPullModel(null);
      setPullJob(null);
    }
  }

  // ── Variante A: nicht installiert / nicht erreichbar ──────────────
  if (status.ui_state === "not_installed") {
    return (
      <Card className="rounded-2xl">
        <div className="mb-4">
          <h2 className="text-base font-semibold text-ink">Lokale KI</h2>
          <p className="text-xs text-muted">Status: Nicht erreichbar</p>
        </div>

        {/* v1.7.0-beta.60 (#637): Versuch Ollama zu starten — wenn nur
            gestoppt (Taskmanager/Reboot), startet das Backend Ollama als
            Detached-Subprocess. Wenn nicht installiert, kommt eine klare
            Fehlermeldung mit Download-Link. */}
        <div className="glass-card p-4 mb-4 border-sky/20">
          <h3 className="font-medium text-ink mb-2">Vielleicht nur gestoppt?</h3>
          <p className="text-sm text-muted mb-3">
            Wenn Ollama vorher schonmal lief (z.B. nach Reboot oder Taskmanager-Stop),
            kann PBP versuchen es erneut zu starten — kein manueller Start in der
            Konsole nötig.
          </p>
          <Button
            type="button"
            size="sm"
            onClick={async () => {
              pushToast("Ollama wird gestartet...", "neutral", { duration: 2000 });
              try {
                const r = await postJson("/api/llm/start", {});
                if (r.status === "already_running") {
                  pushToast("Ollama lief bereits — Status wird neu geladen.", "success");
                  await reloadStatus();
                  return;
                }
                if (r.status === "starting") {
                  pushToast("Ollama startet — Status wird in 10-30s aktualisiert.", "success", { duration: 4000 });
                  // Polling: alle 2s, max 15 Versuche (= 30s)
                  let attempt = 0;
                  const poll = setInterval(async () => {
                    attempt += 1;
                    await reloadStatus();
                    const fresh = await api("/api/llm/status");
                    if (fresh?.ollama_available) {
                      clearInterval(poll);
                      pushToast("Ollama ist verbunden.", "success");
                    } else if (attempt >= 15) {
                      clearInterval(poll);
                      pushToast("Status nach 30s noch nicht verbunden — prüfe Logs.", "amber");
                    }
                  }, 2000);
                }
              } catch (err) {
                // Backend-Antwort mit not_installed-status hat error-Body
                const msg = err?.message || String(err);
                if (msg.includes("not_installed") || msg.includes("404")) {
                  pushToast("Ollama-Binary nicht gefunden — bitte herunterladen.", "danger", { duration: 5000 });
                } else {
                  pushToast(`Start fehlgeschlagen: ${msg}`, "danger");
                }
              }
            }}
          >
            Ollama starten
          </Button>
        </div>

        <OllamaAutostartBlock pushToast={pushToast} />
        <OllamaBeendenBlock pushToast={pushToast} />

        <div className="glass-card p-4 mb-4 border-coral/15">
          <h3 className="font-medium text-ink mb-2">Noch nicht installiert?</h3>
          <p className="text-sm text-muted mb-3">
            Eine lokale KI auf deinem Rechner übernimmt Routine-Aufgaben für PBP — z.B.
            Dokumente klassifizieren, Skills extrahieren, Stellen vorsortieren.
          </p>
          <div className="grid gap-3 sm:grid-cols-2 text-sm">
            <div>
              <p className="font-medium text-teal mb-1.5">✅ Vorteile</p>
              <ul className="space-y-0.5 text-[13px] text-muted">
                <li>Spart Claude-Tokens UND ist kostenlos</li>
                <li>Funktioniert auch ohne Internet</li>
                <li>Daten verlassen das Gerät nie</li>
                <li>Schneller bei Standard-Aufgaben</li>
              </ul>
            </div>
            <div>
              <p className="font-medium text-amber mb-1.5">⚠️ Nachteile</p>
              <ul className="space-y-0.5 text-[13px] text-muted">
                <li>Einmalig 4–5 GB Modell herunterladen</li>
                <li>Braucht 8–16 GB freien RAM</li>
                <li>Kreatives bleibt bei Claude</li>
              </ul>
            </div>
          </div>
        </div>

        <div className="glass-card p-4 mb-4">
          <h3 className="font-medium text-ink mb-2">Voraussetzung: Ollama</h3>
          <p className="text-sm text-muted mb-2">
            Du brauchst Ollama auf deinem Rechner — der Sidecar, der die lokale KI läuft.
          </p>
          <a
            href="https://ollama.com/download"
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1.5 text-sky text-sm hover:underline"
          >
            Ollama herunterladen → ollama.com/download
          </a>
          <p className="text-[12px] text-muted mt-2">
            Nach der Installation startet Ollama automatisch. PBP erkennt es dann hier
            und du kannst sie künftig auch über den "Ollama starten"-Button oben re-starten.
          </p>
        </div>

        <button
          type="button"
          onClick={reloadStatus}
          className="px-3 py-1.5 rounded-lg bg-white/[0.04] text-sm text-ink hover:bg-white/[0.08]"
        >
          Status neu prüfen
        </button>

        {status.error && (
          <p className="mt-3 text-xs text-coral" title={String(status.error)}>
            {/* U18 (#1170): der rohe Fehlertext („<urlopen error timed out>“) sagte niemandem etwas. */}
            Ollama ließ sich gerade nicht erkennen. Prüfe, ob es läuft, und klicke dann „Status neu prüfen“.
          </p>
        )}
      </Card>
    );
  }

  // ── Variante B: Ollama da, kein Modell ────────────────────────────
  if (status.ui_state === "no_model") {
    return (
      <Card className="rounded-2xl">
        <div className="mb-4">
          <h2 className="text-base font-semibold text-ink">Lokale KI — Modell auswählen</h2>
          <p className="text-xs text-muted">Ollama erkannt. Jetzt ein Modell laden.</p>
        </div>
        {pullModel ? <ModellFortschritt job={pullJob} modell={pullModel} /> : null}
        <div className="space-y-2">
          {recommended.map((m) => (
            <div key={m.id} className="glass-card p-3 flex items-center justify-between gap-3">
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-2">
                  <p className="font-medium text-ink">{m.name}</p>
                  {m.recommended && <span className="rounded bg-teal/15 px-1.5 py-0.5 text-xs font-bold text-teal">EMPFOHLEN</span>}
                </div>
                <p className="text-[12px] text-muted">
                  {m.size_gb} GB · braucht {m.ram_gb} GB RAM · {m.description}
                </p>
              </div>
              <button
                type="button"
                disabled={pulling}
                onClick={() => pullModelTrigger(m.id)}
                className="shrink-0 px-3 py-1.5 rounded-lg bg-sky/15 text-sky text-sm font-medium hover:bg-sky/25 disabled:opacity-50"
              >
                {pulling && pullModel === m.id ? "Laedt..." : `${m.size_gb} GB laden`}
              </button>
            </div>
          ))}
        </div>
        <p className="mt-3 text-xs text-muted">
          Empfehlung: die Standard-Größe — gutes Deutsch, vernünftiger Speicher-Bedarf.
          Du kannst später jederzeit das Modell wechseln.
          {katalogStand ? ` Modell-Empfehlungen, ${katalogStand}.` : ""}
        </p>
      </Card>
    );
  }

  // ── Variante C: Modell installiert (off / paused / active) ────────
  return (
    <Card className="rounded-2xl">
      <div className="mb-4 flex items-center justify-between">
        <div>
          <h2 className="text-base font-semibold text-ink">Lokale KI</h2>
          <p className="text-xs text-muted">
            Modell: <span className="font-mono">{status.selected_model || "—"}</span>
            {" · "}
            Status: <span className={
              status.ui_state === "active" ? "text-teal" :
              status.ui_state === "paused" ? "text-amber" : "text-muted"
            }>
              {status.ui_state}
            </span>
          </p>
        </div>
      </div>

      <div className="grid gap-2 sm:grid-cols-3 mb-4">
        {[
          { value: "active", label: "Aktiv",
            desc: "PBP nutzt das lokale Modell wo möglich" },
          { value: "paused", label: "Pausiert",
            desc: "Wie 'Aus' — alle Tasks gehen an Claude" },
          { value: "off", label: "Aus",
            desc: "Wie nicht installiert" },
        ].map((opt) => (
          <button
            key={opt.value}
            type="button"
            onClick={() => setState(opt.value)}
            className={`glass-card p-3 text-left rounded-lg transition ${
              status.ui_state === opt.value
                ? "border-teal/40 bg-teal/[0.06]"
                : "border-white/5 hover:bg-white/[0.04]"
            }`}
          >
            <p className="text-sm font-medium text-ink">{opt.label}</p>
            <p className="text-xs text-muted">{opt.desc}</p>
          </button>
        ))}
      </div>

      {/* v1.7.0-beta.25 (#591/#592): Modell-Detail-Liste mit Groesse +
          „Weitere installieren"-Block immer sichtbar */}
      {pullModel ? <ModellFortschritt job={pullJob} modell={pullModel} /> : null}
      <ModelDetailList
        status={status}
        recommended={recommended}
        katalogStand={katalogStand}
        onSelect={selectModel}
        onPull={pullModelTrigger}
        pulling={pulling}
        pullModel={pullModel}
      />

      {/* v1.7.0-beta.25 (#591): Tasks-Erklaerbox — was laeuft eigentlich lokal */}
      <div className="glass-card p-3 mb-4 border-sky/10">
        <p className="text-xs font-semibold text-muted uppercase tracking-wide mb-2">
          Was läuft lokal?
        </p>
        <ul className="text-[12px] text-muted space-y-1 list-disc list-inside">
          <li><strong>Doku-Klassifikation</strong> — neue Uploads werden eingeordnet (Lebenslauf, Anschreiben, Mail, ...)</li>
          <li><strong>Skill-Extraktion</strong> — Skills aus Lebenslauf-Text ziehen</li>
          <li><strong>Stellen-Profil-Abgleich</strong> — sortiert Stellen aus, die nicht zu deinem Profil passen</li>
          <li><strong>Mail-Klassifikation</strong> — eingehende Mails werden kategorisiert</li>
        </ul>
        <p className="text-xs text-muted mt-2">
          Kreatives (Anschreiben, Coaching) bleibt bei Claude.
        </p>
      </div>

      <OllamaAutostartBlock pushToast={pushToast} />
      <OllamaBeendenBlock pushToast={pushToast} />

      {/* v1.7.0-beta.67 (#638 Stufe 5): Feedback-Loop — Ollama-Leistung */}
      <OllamaAccuracyCard />

      {/* beta.104 (#689 / F21): Transparenz — was wurde aussortiert, was gelernt */}
      <AutoDismissedSection />
      <LernTransparenz />
      <LernprotokollSection />

      {/* v1.7.0-beta.24 (#584): Test-Verbindung-Button */}
      <TestConnectionBlock />

      <div className="border-t border-white/5 pt-3 mt-3">
        <p className="text-xs text-muted">
          Endpoint: <span className="font-mono">{status.ollama_endpoint}</span>
          {" · "}
          {status.available_models?.length || 0} Modell(e) installiert
        </p>
      </div>

      {/* v1.7.0-beta.37 (#599): Elwosa-Konfiguration */}
      <ElwosaSettingsSection pushToast={pushToast} />
    </Card>
  );
}

// v1.7.0-beta.37 (#599): Elwosa-Settings-Section im Lokale-KI-Tab.
function ElwosaSettingsSection({ pushToast }) {
  const [settings, setSettings] = useState(null);
  const [pending, setPending] = useState([]);
  const [busy, setBusy] = useState(false);

  async function reload() {
    try {
      const [s, p] = await Promise.all([
        api("/api/elwosa/settings"),
        api("/api/elwosa/pending-lines"),
      ]);
      setSettings(s);
      setPending(p?.pending || []);
    } catch {}
  }
  useEffect(() => { reload(); }, []);

  async function update(patch) {
    setBusy(true);
    try {
      const next = await putJson("/api/elwosa/settings", patch);
      setSettings(next);
      // v1.7.0-beta.41 (#612): Selbst-Reflektion. Pro geaendertem Feld
      // einen User-Action-Hook feuern — Backend mappt auf eine
      // Reflektions-Linie. Throttle: nur Reflektion fuer das prominenteste
      // Feld im Patch (sonst spammt der Slider).
      const target = pickReflectionTarget(patch);
      if (target) {
        try {
          await postJson("/api/elwosa/user-action", {
            action: "settings_change",
            target,
            payload: buildPayload(target, patch),
          });
        } catch {}
      }
    } catch (err) {
      pushToast(`Fehler: ${err.message}`, "danger");
    } finally {
      setBusy(false);
    }
  }

  function pickReflectionTarget(patch) {
    // Reihenfolge nach Aussagekraft — wir picken nur EINS pro Update-Call,
    // damit nicht 4 Reflektions-Linien in 2 Sekunden landen
    for (const k of [
      "tonfall_modus", "frequency", "comment_user_actions",
      "triggers_disabled", "cooldown_seconds", "enabled", "paused_until",
    ]) {
      if (k in patch && patch[k] !== undefined) return k;
    }
    return null;
  }

  function buildPayload(target, patch) {
    if (target === "triggers_disabled") {
      const prev = settings?.triggers_disabled || [];
      const next = patch.triggers_disabled || [];
      const added = next.filter((x) => !prev.includes(x));
      const removed = prev.filter((x) => !next.includes(x));
      return { value: next, added, removed };
    }
    return { value: patch[target] };
  }

  async function approveLine(id) {
    try {
      await postJson(`/api/elwosa/pending-lines/${id}/approve`, {});
      pushToast("Linie aktiviert", "success");
      reload();
    } catch (err) { pushToast(`Fehler: ${err.message}`, "danger"); }
  }

  async function rejectLine(id) {
    try {
      await deleteRequest(`/api/elwosa/pending-lines/${id}`);
      pushToast("Linie verworfen", "success");
      reload();
    } catch (err) { pushToast(`Fehler: ${err.message}`, "danger"); }
  }

  if (!settings) return null;

  return (
    <div className="border-t border-white/5 pt-4 mt-4">
      <div className="mb-3 flex items-center gap-2">
        <span className="flex h-6 w-6 items-center justify-center rounded-full bg-teal/15 text-xs font-semibold text-teal">E</span>
        <h3 className="text-sm font-semibold text-ink">Elwosa</h3>
      </div>
      <p className="mb-3 text-[12px] text-muted">
        Live-Statusanzeige der lokalen AI in der Sidebar. Kommentiert was im Hintergrund passiert, gibt gelegentlich Tipps zu Claude und PBP.
      </p>

      <label className="flex cursor-pointer items-start gap-3 mb-3">
        <input
          type="checkbox"
          checked={!!settings.enabled}
          onChange={(e) => update({ enabled: e.target.checked })}
          disabled={busy}
          className="mt-1 h-4 w-4 cursor-pointer"
        />
        <span className="text-sm text-ink">Elwosa aktiv (wenn lokale AI läuft)</span>
      </label>

      {settings.enabled && (
        <div className="space-y-3">
          <div>
            <p className="text-xs font-medium text-muted mb-1">Frequenz (für Idle/Welt/Tipp — Status-Linien sind unbegrenzt)</p>
            <div className="flex flex-wrap gap-2">
              {[
                { id: "ruhig", label: "Ruhig (3/Tag)" },
                { id: "standard", label: "Standard (8)" },
                { id: "aktiv", label: "Aktiv (15)" },
                { id: "unbegrenzt", label: "Unbegrenzt" },
              ].map((f) => (
                <button
                  key={f.id}
                  type="button"
                  onClick={() => update({ frequency: f.id })}
                  disabled={busy}
                  className={`px-3 py-1 text-xs rounded-md border ${settings.frequency === f.id
                    ? "border-teal bg-teal/15 text-teal"
                    : "border-white/10 text-muted hover:border-white/30"}`}
                >
                  {f.label}
                </button>
              ))}
            </div>
          </div>

          {/* v1.7.0-beta.38 (#601): Power-User-Block */}
          <details className="border-t border-white/5 pt-3">
            <summary className="cursor-pointer text-xs uppercase tracking-wider text-muted mb-2">
              Power-User-Optionen
            </summary>

            <div className="mt-3 space-y-3">
              <div>
                <p className="text-xs font-medium text-muted mb-1">
                  Cooldown zwischen Nachrichten ({settings.cooldown_seconds || 90}s)
                </p>
                <input
                  type="range"
                  min={10}
                  max={300}
                  step={10}
                  value={settings.cooldown_seconds || 90}
                  onChange={(e) => update({ cooldown_seconds: parseInt(e.target.value, 10) })}
                  disabled={busy}
                  className="w-full"
                />
                <p className="text-xs text-muted">
                  Niedriger = schneller (10s minimum). Standard 90s.
                </p>
              </div>

              <label className="flex cursor-pointer items-start gap-2">
                <input
                  type="checkbox"
                  checked={!!settings.comment_user_actions}
                  onChange={(e) => update({ comment_user_actions: e.target.checked })}
                  disabled={busy}
                  className="mt-0.5 h-3.5 w-3.5"
                />
                <span className="text-xs text-muted">
                  Auch manuelle User-Aktionen kommentieren (klicken, sortieren, öffnen)
                </span>
              </label>

              <div>
                <p className="text-xs font-medium text-muted mb-1">Trigger-Klassen ausschalten</p>
                <div className="space-y-1">
                  {[
                    { id: "idle", label: "Idle (Stille-Linien)" },
                    { id: "world", label: "Welt-Bezug (Tageszeit, Feiertage)" },
                    { id: "tip", label: "Tipps & Tricks" },
                    { id: "easter_egg", label: "Easter Eggs" },
                  ].map((t) => {
                    const disabled = (settings.triggers_disabled || []).includes(t.id);
                    return (
                      <label key={t.id} className="flex cursor-pointer items-center gap-2">
                        <input
                          type="checkbox"
                          checked={disabled}
                          onChange={(e) => {
                            const cur = settings.triggers_disabled || [];
                            const next = e.target.checked
                              ? [...cur, t.id]
                              : cur.filter((x) => x !== t.id);
                            update({ triggers_disabled: next });
                          }}
                          disabled={busy}
                          className="h-3 w-3"
                        />
                        <span className="text-xs text-muted">
                          {t.label} {disabled && <span className="text-coral">(aus)</span>}
                        </span>
                      </label>
                    );
                  })}
                </div>
              </div>
            </div>
          </details>

          <div>
            <p className="text-xs font-medium text-muted mb-1">Tonfall</p>
            <div className="flex gap-2 flex-wrap">
              {[
                { id: "standard", label: "Standard" },
                { id: "sachlich", label: "Sachlicher" },
                { id: "humorvoll", label: "Mehr Humor" },
                { id: "minimal", label: "Minimal (1/Tag)" },
              ].map((m) => (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => update({ tonfall_modus: m.id })}
                  disabled={busy}
                  className={`px-3 py-1 text-xs rounded-md border ${settings.tonfall_modus === m.id
                    ? "border-teal bg-teal/15 text-teal"
                    : "border-white/10 text-muted hover:border-white/30"}`}
                >
                  {m.label}
                </button>
              ))}
            </div>
          </div>

          {pending.length > 0 && (
            <div className="border-t border-white/5 pt-3">
              <p className="text-xs font-medium text-muted mb-2">
                Vorgeschlagene Linien (von Claude) — {pending.length}
              </p>
              <div className="space-y-2">
                {pending.map((p) => (
                  <div key={p.id} className="rounded-md border border-white/10 bg-white/[0.02] p-2 text-xs">
                    <p className="text-muted italic">„{p.content}"</p>
                    <p className="mt-1 text-xs text-muted">
                      {p.cluster} · {p.trigger_kind}
                    </p>
                    <div className="mt-2 flex gap-2">
                      <Button size="sm" onClick={() => approveLine(p.id)}>Akzeptieren</Button>
                      <Button size="sm" variant="secondary" onClick={() => rejectLine(p.id)}>Verwerfen</Button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {settings.paused_until && new Date(settings.paused_until) > new Date() && (
            <div className="rounded-md border border-amber/20 bg-amber/[0.04] p-2 text-xs text-amber">
              Pausiert bis {new Date(settings.paused_until).toLocaleString("de-DE")}.{" "}
              <button
                type="button"
                onClick={() => update({ paused_until: "" })}
                className="underline hover:text-amber"
              >
                Zurückholen
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// v1.7.0-beta.25 (#591/#592): Modell-Liste mit Groesse + Pull-Buttons
// fuer weitere Modelle (auch im 'active'-Zustand sichtbar).
function ModelDetailList({ status, recommended, katalogStand, onSelect, onPull, pulling, pullModel }) {
  const installed = status.models_detail || [];
  const installedNames = new Set((status.available_models || []));
  const moreToInstall = (recommended || []).filter((m) => !installedNames.has(m.id));
  // v1.7.97 (#785): ein Hinweis, keine Automatik — geladen wird nur auf Klick.
  const nachfolger = status.nachfolger;

  return (
    <div className="mb-4">
      {nachfolger ? (
        <div className="glass-card mb-3 flex items-center justify-between gap-3 border-sky/20 p-3"
          data-testid="modell-nachfolger">
          <p className="text-[12px] text-muted">
            <span className="font-mono text-ink">{nachfolger.aktuell}</span> hat einen Nachfolger:{" "}
            <span className="font-mono text-ink">{nachfolger.nachfolger}</span> ({nachfolger.size_gb} GB).
            {nachfolger.bereits_installiert ? " Er ist schon installiert — oben auswählen." : " Dein Modell läuft weiter, bis du wechselst."}
          </p>
          {!nachfolger.bereits_installiert ? (
            <button
              type="button"
              disabled={pulling}
              onClick={() => onPull(nachfolger.nachfolger)}
              className="shrink-0 px-2 py-1 rounded text-xs bg-sky/15 text-sky hover:bg-sky/25 disabled:opacity-50"
            >
              {pulling && pullModel === nachfolger.nachfolger ? "Laedt..." : "Laden"}
            </button>
          ) : null}
        </div>
      ) : null}
      <p className="text-xs text-muted mb-1.5">Installierte Modelle:</p>
      <div className="space-y-1.5 mb-3">
        {installed.length === 0 && status.available_models?.length > 0 && (
          /* Fallback wenn models_detail noch nicht in der Antwort ist */
          status.available_models.map((m) => (
            <button
              key={m}
              type="button"
              onClick={() => onSelect(m)}
              className={`w-full glass-card p-2 flex items-center justify-between text-left ${
                status.selected_model === m
                  ? "border-sky/40 bg-sky/[0.05]"
                  : "border-white/5 hover:bg-white/[0.04]"
              }`}
            >
              <span className="text-[13px] font-mono text-ink">{m}</span>
              {status.selected_model === m && (
                <span className="text-xs font-bold text-sky uppercase">aktiv</span>
              )}
            </button>
          ))
        )}
        {installed.map((m) => (
          <button
            key={m.name}
            type="button"
            onClick={() => onSelect(m.name)}
            className={`w-full glass-card p-2 flex items-center justify-between text-left ${
              status.selected_model === m.name
                ? "border-sky/40 bg-sky/[0.05]"
                : "border-white/5 hover:bg-white/[0.04]"
            }`}
          >
            <div className="flex-1 min-w-0">
              <span className="text-[13px] font-mono text-ink">{m.name}</span>
              {m.parameter_size && (
                <span className="ml-2 text-xs text-muted">{m.parameter_size}</span>
              )}
            </div>
            <div className="flex items-center gap-2 shrink-0">
              <span className="text-xs text-muted">{formatBytes(m.size_bytes)}</span>
              {status.selected_model === m.name && (
                <span className="text-xs font-bold text-sky uppercase">aktiv</span>
              )}
            </div>
          </button>
        ))}
      </div>

      {moreToInstall.length > 0 && (
        <details className="glass-card p-2">
          <summary className="text-[12px] cursor-pointer text-sky">
            + Weiteres Modell installieren ({moreToInstall.length} Vorschläge{katalogStand ? `, ${katalogStand}` : ""})
          </summary>
          <div className="space-y-1.5 mt-2">
            {moreToInstall.map((m) => (
              <div key={m.id} className="flex items-center justify-between gap-2 p-2 rounded bg-white/[0.02]">
                <div className="min-w-0 flex-1">
                  <p className="text-[12px] font-medium text-ink">
                    {m.name}
                    {m.recommended && (
                      <span className="ml-2 rounded bg-teal/15 px-1 py-0.5 text-xs font-bold text-teal">EMPFOHLEN</span>
                    )}
                  </p>
                  <p className="text-xs text-muted">
                    {m.size_gb} GB · braucht {m.ram_gb} GB RAM
                  </p>
                </div>
                <button
                  type="button"
                  disabled={pulling}
                  onClick={() => onPull(m.id)}
                  className="shrink-0 px-2 py-1 rounded text-xs bg-sky/15 text-sky hover:bg-sky/25 disabled:opacity-50"
                >
                  {pulling && pullModel === m.id ? "Laedt..." : "Laden"}
                </button>
              </div>
            ))}
          </div>
        </details>
      )}
    </div>
  );
}


// v1.7.0-beta.24 (#584): Test-Verbindung-Diagnose
function TestConnectionBlock() {
  const { pushToast } = useApp();
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState(null);

  async function runTest() {
    setRunning(true);
    setResult(null);
    try {
      const r = await postJson("/api/llm/test-connection", {});
      setResult(r);
    } catch (err) {
      pushToast(`Test fehlgeschlagen: ${err.message}`, "danger");
    } finally {
      setRunning(false);
    }
  }

  return (
    <div className="border-t border-white/5 pt-3 mt-3">
      <div className="flex items-center justify-between mb-2">
        <p className="text-xs font-semibold text-muted uppercase tracking-wide">
          Test-Verbindung
        </p>
        <Button size="sm" onClick={runTest} disabled={running}>
          {running ? "Teste..." : "Jetzt testen"}
        </Button>
      </div>

      {!result && !running && (
        <p className="text-xs text-muted">
          Schickt einen Klassifizierungs-Task an Ollama und misst die Antwortzeit.
        </p>
      )}

      {result && (
        <div className="space-y-2 text-[12px]">
          <div className="grid gap-1">
            <p>
              Ollama:{" "}
              <span className={result.ollama_available ? "text-teal" : "text-coral"}>
                {result.ollama_available ? "erreichbar" : "nicht erreichbar"}
              </span>
            </p>
            <p>
              Endpoint:{" "}
              <span className="font-mono text-muted">{result.ollama_endpoint}</span>
            </p>
            <p>
              Installierte Modelle:{" "}
              <span className="text-ink">
                {(result.available_models || []).join(", ") || "—"}
              </span>
            </p>
            <p>
              Aktives Modell:{" "}
              <span className="font-mono text-sky">{result.selected_model || "—"}</span>
            </p>
            <p>
              State:{" "}
              <span className={
                result.user_state === "active" ? "text-teal" :
                result.user_state === "paused" ? "text-amber" : "text-muted"
              }>{result.user_state}</span>
            </p>
          </div>
          {result.test_roundtrip?.skipped ? (
            <div className="glass-card p-2 text-amber">
              ⚠ Test-Roundtrip skipped: {result.test_roundtrip.reason}
            </div>
          ) : result.test_roundtrip?.success ? (
            <div className="glass-card p-2 text-teal">
              ✓ Test-Roundtrip erfolgreich — Backend:{" "}
              <strong>{result.test_roundtrip.backend}</strong>, Latenz:{" "}
              <strong>{result.test_roundtrip.duration_ms} ms</strong>
              {result.test_roundtrip.result_payload?.category && (
                <>
                  {" · "}Klassifikation:{" "}
                  <strong>{result.test_roundtrip.result_payload.category}</strong>
                </>
              )}
            </div>
          ) : result.test_roundtrip?.error ? (
            <div className="glass-card p-2 text-coral">
              ✗ Test-Roundtrip fehlgeschlagen: {result.test_roundtrip.error}
            </div>
          ) : null}
        </div>
      )}
    </div>
  );
}

function formatBytes(bytes) {
  if (!bytes) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${zahlDe(bytes / 1024)} KB`;
  return `${zahlDe(bytes / (1024 * 1024))} MB`;
}

// v1.8.0-beta.0 (#751 I10): Erweiterungen-Tab — optionale Komponenten
// (Tesseract-OCR, kuenftig Playwright). Grundregeln: nie Auto-Install,
// Groesse+Lizenz VOR dem Download sichtbar, externe Installationen werden
// erkannt aber nie angefasst. Ollama wird nur mit-angezeigt (D2).
// #809 (B31, v1.7.12): Adzuna-Quelle konfigurieren. Speichern loest
// sofort einen Testabruf aus — kein stiller Zustand, in dem die fertige
// Quelle wie defekt aussieht, obwohl nur die Registrierung fehlt.
// v1.7.94 (#950): echte Fahrstrecke und Fahrzeit statt Luftlinie. Der
// Schluessel wird hier eingetragen und nie wieder angezeigt — der Status
// sagt nur, OB einer gesetzt ist.
// H21 (#1087 G1): Wartungs- und Entwicklerwerkzeuge fuer Claude ein- oder
// ausblenden. Vorgabe aus.
function ExpertenmodusCard({ pushToast }) {
  const [stand, setStand] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api("/api/expertenmodus").then(setStand).catch(() => {});
  }, []);

  async function umschalten() {
    setBusy(true);
    try {
      const res = await putJson("/api/expertenmodus", { an: !stand?.expertenmodus });
      setStand({ expertenmodus: res.expertenmodus, anzahl: res.anzahl });
      pushToast(res.wirkung, "success");
    } catch (error) {
      pushToast(`Expertenmodus: ${error.message}`, "danger");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="rounded-2xl" data-expertenmodus>
      <SectionHeading
        title="Expertenmodus"
        description={`Zeigt Claude zusätzlich ${stand?.anzahl ?? "rund 20"} Werkzeuge für Reparaturen, Nachziehläufe und die Diagnose von PBP selbst. Im Bewerbungsalltag brauchst du sie nicht.`}
      />
      <div className="flex flex-wrap items-center gap-3">
        <span className="text-sm text-muted">
          {stand?.expertenmodus ? "Eingeschaltet" : "Ausgeschaltet"}
        </span>
        <Button size="sm" variant="secondary" disabled={busy || !stand} onClick={umschalten}>
          {stand?.expertenmodus ? "Ausschalten" : "Einschalten"}
        </Button>
      </div>
    </Card>
  );
}


function RoutingCard({ pushToast }) {
  const [status, setStatus] = useState(null);
  const [schluessel, setSchluessel] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api("/api/routing").then(setStatus).catch(() => {});
  }, []);

  async function speichern() {
    if (!schluessel.trim()) return;
    setBusy(true);
    try {
      const res = await postJson("/api/routing", { schluessel: schluessel.trim() });
      pushToast(res.hinweis || "Fahrstrecke eingerichtet.", "success");
      setSchluessel("");
      setStatus(res);
    } catch (error) {
      pushToast(`Fahrstrecke: ${error.message}`, "danger");
    } finally {
      setBusy(false);
    }
  }

  async function entfernen() {
    if (!(await bestaetigen({ text: "Routing-Schlüssel entfernen? Der Haken „Echte Fahrstrecke und Fahrzeit verwenden“ wird dabei abgenommen, und PBP rechnet überall mit der Luftlinie — auch für Stellen, an denen schon eine Fahrstrecke steht." }))) return;
    setBusy(true);
    try {
      const res = await deleteRequest("/api/routing");
      pushToast(res.hinweis || "Schlüssel entfernt.", "success");
      setStatus(res);
    } catch (error) {
      pushToast(`Fahrstrecke: ${error.message}`, "danger");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="rounded-2xl" data-testid="routing-card">
      <SectionHeading
        title="Fahrstrecke und Fahrzeit (nur Auto)"
        description="Hier liegt nur der Schlüssel."
      />
      {/* #1170 U11: einklappbar; der Zustand wird gemerkt */}
      <ErklaerText id="fahrstrecke" titel="Wann rechnet PBP mit der Fahrstrecke?" className="mb-3">
        <p>
          Ob PBP den Schlüssel benutzt, entscheidest du mit dem Haken unter Suche &amp; Bewertung › Max. Entfernung pro Stellentyp.
          Die Berechnung gilt fürs Auto (nicht für Bus und Bahn); ohne Haken bleibt es bei der Luftlinie.
        </p>
      </ErklaerText>
      <div className="grid gap-3">
        {status?.konfiguriert ? (
          <p className="text-sm text-teal" data-testid="routing-stand">
            Schlüssel hinterlegt, Fahrstrecke {status.aktiv ? "an (nur Auto)" : "aus — der Haken ist nicht gesetzt"}.
            Heute {status.anfragen_heute} von {status.tagesgrenze} Anfragen
            verbraucht, {status.zwischengespeichert} Routen zwischengespeichert.
          </p>
        ) : (
          <p className="text-sm text-muted">
            Noch nicht eingerichtet. Den Schlüssel gibt es nach der Registrierung auf{" "}
            <a href={status?.registrierungs_url || "https://openrouteservice.org/dev/#/signup"}
              target="_blank" rel="noopener noreferrer"
              className="text-sky underline decoration-dotted">openrouteservice.org</a>.
          </p>
        )}
        {status?.datenweitergabe ? (
          <p className="text-xs text-muted">{status.datenweitergabe}</p>
        ) : null}
        <div className="flex flex-wrap items-center gap-2">
          <input
            aria-label="Routing-Schluessel"
            placeholder={status?.konfiguriert ? "Neuen Schlüssel eintragen, um ihn zu ersetzen" : "Schlüssel einfügen"}
            type="password"
            autoComplete="off"
            value={schluessel}
            onChange={(e) => setSchluessel(e.target.value)}
            className="min-w-0 flex-1 rounded-lg border border-line/40 bg-shell/40 px-3 py-2 text-sm text-ink outline-none focus:border-sky/40"
          />
          <Button size="sm" disabled={busy || !schluessel.trim()} onClick={speichern}>
            {busy ? "Teste…" : "Speichern & testen"}
          </Button>
          {status?.konfiguriert ? (
            <Button size="sm" variant="ghost" disabled={busy} onClick={entfernen}>
              Entfernen
            </Button>
          ) : null}
        </div>
      </div>
    </Card>
  );
}


function AdzunaCard({ pushToast }) {
  const [status, setStatus] = useState(null);
  const [appId, setAppId] = useState("");
  const [appKey, setAppKey] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api("/api/quellen/adzuna").then(setStatus).catch(() => {});
  }, []);

  async function speichern() {
    if (!appId.trim() || !appKey.trim()) return;
    setBusy(true);
    try {
      const res = await postJson("/api/quellen/adzuna", {
        app_id: appId.trim(), app_key: appKey.trim(),
      });
      pushToast(
        `Adzuna verbunden — Testabruf lieferte ${res.test_treffer} Treffer. ${res.hinweis || ""}`,
        "success");
      setAppId(""); setAppKey("");
      setStatus(await api("/api/quellen/adzuna"));
    } catch (error) {
      pushToast(`Adzuna: ${error.message}`, "danger");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="rounded-2xl">
      <SectionHeading
        title="Adzuna-Jobsuche"
        description="Kostenlose Job-API mit deutschen Stellen — zweite Generalquelle neben der Bundesagentur. Einmalige Registrierung, der Free Tier reicht und verlangt kein Zahlungsmittel."
      />
      <div className="grid gap-3">
        {status?.konfiguriert ? (
          <p className="text-sm text-teal">
            Verbunden — Adzuna läuft bei aktivierter Quelle im Suchlauf mit.
            Neue Keys unten eintragen, um sie zu ersetzen.
          </p>
        ) : (
          <p className="text-sm text-muted">
            Noch nicht eingerichtet. Keys gibt es nach der Registrierung auf{" "}
            <a href="https://developer.adzuna.com/" target="_blank" rel="noopener noreferrer"
              className="text-sky underline decoration-dotted">developer.adzuna.com</a>.
          </p>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <input
            placeholder="App ID"
            value={appId}
            onChange={(e) => setAppId(e.target.value)}
            className="w-40 rounded-lg border border-line/40 bg-shell/40 px-3 py-2 text-sm text-ink outline-none focus:border-sky/40"
          />
          <input
            placeholder="App Key"
            type="password"
            value={appKey}
            onChange={(e) => setAppKey(e.target.value)}
            className="min-w-0 flex-1 rounded-lg border border-line/40 bg-shell/40 px-3 py-2 text-sm text-ink outline-none focus:border-sky/40"
          />
          <Button size="sm" disabled={busy || !appId.trim() || !appKey.trim()} onClick={speichern}>
            {busy ? "Teste…" : "Speichern & testen"}
          </Button>
        </div>
      </div>
    </Card>
  );
}


function ErweiterungenTab({ pushToast }) {
  const [data, setData] = useState(null);
  const [busy, setBusy] = useState("");
  const [installJob, setInstallJob] = useState(null);
  const [pathInputs, setPathInputs] = useState({});
  const pollRef = useRef(null);
  // v1.8.0-beta.2 (#504 J1): Gekoppelte Plugins
  const [plugins, setPlugins] = useState([]);
  const [pairOpen, setPairOpen] = useState(false);
  const [manifestText, setManifestText] = useState("");
  const [pairResult, setPairResult] = useState(null); // {name, api_key} — Key nur einmal!
  const [pluginBusy, setPluginBusy] = useState(false);

  async function reload() {
    try {
      const res = await api("/api/components");
      setData(res);
    } catch (error) {
      pushToast(`Erweiterungen laden fehlgeschlagen: ${error.message}`, "danger");
    }
    try {
      const p = await api("/api/plugins");
      setPlugins(p.plugins || []);
    } catch {
      /* Plugins-Endpoint optional — Sektion bleibt leer */
    }
  }

  async function pairPlugin() {
    let manifest;
    try {
      manifest = JSON.parse(manifestText);
    } catch {
      pushToast("Das Manifest ist kein gültiges JSON.", "danger");
      return;
    }
    setPluginBusy(true);
    try {
      const res = await postJson("/api/plugins/pair", { manifest });
      setPairResult(res);
      setManifestText("");
      setPairOpen(false);
      await reload();
    } catch (error) {
      pushToast(`Kopplung fehlgeschlagen: ${error.message}`, "danger");
    } finally {
      setPluginBusy(false);
    }
  }

  async function revokePlugin(p) {
    if (!(await bestaetigen({ text: `Plugin "${p.name}" widerrufen? Der API-Key ist danach sofort ungültig.` }))) return;
    setPluginBusy(true);
    try {
      await deleteRequest(`/api/plugins/${p.id}`);
      pushToast("Plugin widerrufen — der Key ist tot.", "success");
      await reload();
    } catch (error) {
      pushToast(`Widerruf fehlgeschlagen: ${error.message}`, "danger");
    } finally {
      setPluginBusy(false);
    }
  }

  useEffect(() => {
    reload();
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, []);

  function pollJob(jobId, name) {
    if (pollRef.current) clearInterval(pollRef.current);
    pollRef.current = setInterval(async () => {
      try {
        const job = await api(`/api/background-jobs/${jobId}`);
        setInstallJob({ name, ...job });
        if (job.status === "fertig" || job.status === "fehler") {
          clearInterval(pollRef.current);
          pollRef.current = null;
          setInstallJob(null);
          setBusy("");
          if (job.status === "fertig") {
            pushToast("Komponente installiert — Scans werden ab jetzt automatisch erkannt.", "success");
          } else {
            pushToast(`Installation fehlgeschlagen: ${job.message || "unbekannt"}`, "danger");
          }
          reload();
        }
      } catch {
        /* naechster Tick versucht es erneut */
      }
    }, 2000);
  }

  async function startInstall(name) {
    setBusy(name);
    try {
      const res = await postJson(`/api/components/${name}/install`);
      setInstallJob({ name, status: "running", progress: 0, message: "Startet..." });
      pollJob(res.job_id, name);
    } catch (error) {
      setBusy("");
      pushToast(`Installation nicht gestartet: ${error.message}`, "danger");
    }
  }

  async function savePath(name) {
    const pfad = (pathInputs[name] || "").trim();
    if (!pfad) return;
    setBusy(name);
    try {
      await postJson(`/api/components/${name}/path`, { pfad });
      pushToast("Pfad registriert — PBP nutzt dieses Programm ab sofort.", "success");
      setPathInputs((cur) => ({ ...cur, [name]: "" }));
      await reload();
    } catch (error) {
      pushToast(`Pfad nicht übernommen: ${error.message}`, "danger");
    } finally {
      setBusy("");
    }
  }

  async function removeComponent(name, label) {
    if (!(await bestaetigen({ text: `${label} wieder entfernen? Nur die von PBP installierte Kopie wird gelöscht.` }))) return;
    setBusy(name);
    try {
      await deleteRequest(`/api/components/${name}`);
      pushToast("Komponente entfernt.", "success");
      await reload();
    } catch (error) {
      pushToast(`Entfernen fehlgeschlagen: ${error.message}`, "danger");
    } finally {
      setBusy("");
    }
  }

  if (!data) return <LoadingPanel label="Erweiterungen werden geladen..." />;

  const komponenten = data.komponenten || [];
  const ollama = data.ollama;

  return (
    <>
      {/* #809 (B31): Adzuna-Zugang — der Adapter war seit #654 fertig,
          es gab nur kein Eingabefeld fuer die beiden Keys. */}
      <AdzunaCard pushToast={pushToast} />
      <Card className="rounded-2xl">
        <SectionHeading
          title="Optionale Komponenten"
          description="Zusatzprogramme, die PBP-Funktionen freischalten. Nichts wird ohne deine Zustimmung heruntergeladen; Größe und Lizenz stehen immer dabei."
        />
        <div className="grid gap-4">
          {komponenten.map((k) => {
            const laeuft = installJob?.name === k.name || k.status === "wird_installiert";
            return (
              <div key={k.name} className="rounded-xl border border-line/40 bg-shell/40 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Package size={16} className="text-sky" />
                    <span className="font-semibold text-ink">{k.label}</span>
                    {k.verfuegbar ? (
                      <Badge tone="success">
                        {k.quelle === "pbp" ? "Installiert" : "Extern gefunden"}
                        {k.version ? ` · v${k.version}` : ""}
                      </Badge>
                    ) : laeuft ? (
                      <Badge tone="amber">Installation läuft</Badge>
                    ) : (
                      <Badge tone="neutral">Nicht installiert</Badge>
                    )}
                    {k.letzter_fehler && !k.verfuegbar && !laeuft ? (
                      <Badge tone="danger">Letzter Versuch fehlgeschlagen</Badge>
                    ) : null}
                  </div>
                  <span className="text-xs text-muted">
                    ~{k.groesse_mb} MB · Lizenz: {k.lizenz}
                  </span>
                </div>
                <p className="mt-2 text-sm text-muted">{k.beschreibung}</p>
                <p className="mt-1 text-xs text-muted">
                  Schaltet frei: {k.freigeschaltete_funktion}
                </p>
                {k.letzter_fehler && !k.verfuegbar ? (
                  <p className="mt-1 text-xs text-amber">{k.letzter_fehler}</p>
                ) : null}
                {laeuft && installJob?.name === k.name ? (
                  <div className="mt-3">
                    <div className="h-2 w-full overflow-hidden rounded-full bg-white/10">
                      <div
                        className="h-full rounded-full bg-sky transition-all"
                        style={{ width: `${installJob.progress || 0}%` }}
                      />
                    </div>
                    <p className="mt-1 text-xs text-muted">{installJob.message || "..."}</p>
                  </div>
                ) : null}
                <div className="mt-3 flex flex-wrap items-center gap-2">
                  {!k.verfuegbar && !laeuft ? (
                    <Button
                      size="sm"
                      disabled={busy === k.name}
                      onClick={() => startInstall(k.name)}
                      title={`Lädt ~${k.groesse_mb} MB herunter und installiert nach AppData (kein Admin nötig).`}
                    >
                      <Download size={14} className="mr-1 inline" /> Herunterladen & installieren
                    </Button>
                  ) : null}
                  {k.verfuegbar && k.quelle === "pbp" ? (
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={busy === k.name}
                      onClick={() => removeComponent(k.name, k.label)}
                      title="Entfernt nur die von PBP installierte Kopie."
                    >
                      <Trash2 size={14} className="mr-1 inline" /> Entfernen
                    </Button>
                  ) : null}
                </div>
                {!k.verfuegbar && !laeuft ? (
                  <div className="mt-3 flex flex-wrap items-end gap-2">
                    <div className="min-w-64 flex-1">
                      <TextInput
                        value={pathInputs[k.name] || ""}
                        onChange={(e) => setPathInputs((cur) => ({ ...cur, [k.name]: e.target.value }))}
                        placeholder={`Schon installiert? Pfad zu ${k.label} eintragen...`}
                      />
                    </div>
                    <Button size="sm" variant="secondary" disabled={busy === k.name || !(pathInputs[k.name] || "").trim()} onClick={() => savePath(k.name)}>
                      Pfad übernehmen
                    </Button>
                  </div>
                ) : null}
                {k.install_hinweis ? (
                  <p className="mt-2 text-xs text-muted">Auf diesem System: {k.install_hinweis}</p>
                ) : null}
              </div>
            );
          })}
        </div>
      </Card>

      <Card className="rounded-2xl">
        <SectionHeading
          title="Gekoppelte Plugins"
          description="Externe Programme (z.B. Watch-Folder, Mail-Add-ons), die über die lokale Ingest-API Stellen oder E-Mails an PBP liefern. Alles bleibt auf diesem Rechner (127.0.0.1)."
        />
        {pairResult ? (
          <div className="mb-4 rounded-xl border border-amber/30 bg-amber/10 p-4">
            <p className="text-sm font-semibold text-ink">
              „{pairResult.name}" gekoppelt — API-Key jetzt kopieren (wird nur dieses eine Mal angezeigt):
            </p>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <code className="rounded bg-shell/60 px-2 py-1 text-xs text-ink break-all">{pairResult.api_key}</code>
              <Button
                size="sm"
                onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(pairResult.api_key);
                    pushToast("Key in der Zwischenablage.", "success");
                  } catch {
                    pushToast("Kopieren fehlgeschlagen — bitte manuell markieren.", "danger");
                  }
                }}
              >
                Kopieren
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setPairResult(null)}>
                Fertig, Key ist im Plugin
              </Button>
            </div>
            <p className="mt-2 text-xs text-muted">
              Das Plugin schickt ihn bei jedem Aufruf als Header <code>X-PBP-API-Key</code>. Verloren? Plugin widerrufen und neu koppeln.
            </p>
          </div>
        ) : null}
        {plugins.length === 0 && !pairResult ? (
          <p className="text-sm text-muted">
            Noch kein Plugin gekoppelt. Referenz-Beispiel: <code>plugins/watch-folder</code> im PBP-Repo — Mails per Ordner an PBP übergeben.
          </p>
        ) : null}
        <div className="grid gap-3">
          {plugins.map((p) => (
            <div key={p.id} className="rounded-xl border border-line/40 bg-shell/40 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="font-semibold text-ink">{p.name}</span>
                  <Badge tone="sky">v{p.version}</Badge>
                  {(p.capabilities || []).map((c) => (
                    <Badge key={c} tone="neutral">{c}</Badge>
                  ))}
                </div>
                <Button size="sm" variant="ghost" disabled={pluginBusy} onClick={() => revokePlugin(p)}>
                  <Trash2 size={14} className="mr-1 inline" /> Widerrufen
                </Button>
              </div>
              <p className="mt-1 text-xs text-muted">
                Gekoppelt {p.created_at ? p.created_at.slice(0, 10) : "?"} · Letzter Ingest: {p.last_ingest_at ? `${p.last_ingest_at.slice(0, 16).replace("T", " ")} (${p.last_ingest_info || "?"})` : "noch keiner"}
              </p>
            </div>
          ))}
        </div>
        <div className="mt-4">
          {pairOpen ? (
            <div className="rounded-xl border border-line/40 bg-shell/40 p-4">
              <p className="text-sm text-muted">
                Manifest des Plugins einfügen (Datei <code>pbp-plugin.json</code>, liegt dem Plugin bei):
              </p>
              <textarea
                value={manifestText}
                onChange={(e) => setManifestText(e.target.value)}
                rows={6}
                className="mt-2 w-full rounded-lg border border-line/40 bg-shell/40 p-2 font-mono text-xs text-ink outline-none focus:ring-2 focus:ring-sky/40"
                placeholder='{"name": "Watch-Folder", "version": "1.0.0", "ingest_api": "^1", "capabilities": ["ingest:email"]}'
              />
              <div className="mt-2 flex gap-2">
                <Button size="sm" disabled={pluginBusy || !manifestText.trim()} onClick={pairPlugin}>
                  Koppeln & Key erzeugen
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setPairOpen(false)}>
                  Abbrechen
                </Button>
              </div>
            </div>
          ) : (
            <Button size="sm" variant="secondary" onClick={() => setPairOpen(true)}>
              Plugin koppeln
            </Button>
          )}
        </div>
      </Card>

      {ollama ? (
        <Card className="rounded-2xl">
          <SectionHeading
            title="Ollama (Lokale KI)"
            description="Wird hier nur angezeigt — Verwaltung, Modelle und Lernprotokoll haben einen eigenen Bereich."
          />
          <div className="flex flex-wrap items-center gap-3">
            {ollama.verfuegbar ? (
              <Badge tone="success">Verbunden{ollama.modelle?.length ? ` · ${ollama.modelle.length} Modell(e)` : ""}</Badge>
            ) : (
              <Badge tone="neutral">Nicht verbunden</Badge>
            )}
            <Button
              size="sm"
              variant="secondary"
              onClick={() => document.dispatchEvent(new CustomEvent("settings-nav", { detail: { tab: "ai" } }))}
            >
              Zu Einstellungen → Lokale KI
            </Button>
          </div>
        </Card>
      ) : null}
    </>
  );
}

export default function SettingsPage() {
  const { chrome, reloadKey, refreshChrome, pushToast, intent, clearIntent, setSubPath, copyPrompt } = useApp();
  const [loading, setLoading] = useState(true);
  const [sources, setSources] = useState([]);
  const [logs, setLogs] = useState([]);
  const [loginJobs, setLoginJobs] = useState({});
  const [impulseEnabled, setImpulseEnabled] = useState(true);
  const [health, setHealth] = useState(null);
  const [privacy, setPrivacy] = useState(null);
  const [exporting, setExporting] = useState(false);
  const [settingsTab, setSettingsTab] = useState("quellen");
  // #1436: Sprung aus der Browser-Quellen-Karte zu den Suchbegriffen einer Quelle.
  const [suchbegriffeQuelle, setSuchbegriffeQuelle] = useState("");
  const [erweitertOffen, setErweitertOffen] = useState(false);
  const [followupSettings, setFollowupSettings] = useState({ followup_default_days: 7, followup_interview_delay_days: 14 });
  const [followupSaving, setFollowupSaving] = useState(false);
  // v1.6.6 (#540): Bewerbungsbericht-Einstellungen — Arbeitsamt-Block + Beraterkommentar
  const [reportSettings, setReportSettings] = useState({
    arbeitsamt_block_enabled: false,
    ba_vermittlungsnummer: "",
    ba_aktenzeichen: "",
    ba_berater_name: "",
    ba_berater_stelle: "",
    berater_kommentar_block: false,
    nachweis_kosten: false,
    // v1.7.0-beta.12 (#582): Taetigkeitsbericht-Modus
    taetigkeitsbericht_mode: false,
  });
  const [reportSaving, setReportSaving] = useState(false);
  // #663 (C20): Ablehnungsgruende-Editor
  const [dismissReasons, setDismissReasons] = useState([]);
  const [newReason, setNewReason] = useState("");
  const [reasonBusy, setReasonBusy] = useState(false);
  const [editReasonId, setEditReasonId] = useState(null);
  const [editReasonLabel, setEditReasonLabel] = useState("");
  const [deleteReasonDialog, setDeleteReasonDialog] = useState({ open: false, reason: null, reassignTo: "" });
  // #1323: "Standardgründe wiederherstellen" - erst Vorschau, dann Bestätigung.
  const [restoreDialog, setRestoreDialog] = useState({ open: false, vorschau: null });
  const loginPollersRef = useRef(new Map());
  // #1456/#1457: Ziel eines Sprungs in den Reiter „Claude (Cloud)“ ({paket, ki, ausLink, nonce}).
  const [claudeZiel, setClaudeZiel] = useState(null);

  // Handle incoming tab intent from navigateTo (#420)
  useEffect(() => {
    if (intent?.page === "einstellungen" && intent?.tab) {
      setSettingsTab(intent.tab);
      if (intent.quelle !== undefined) setSuchbegriffeQuelle(intent.quelle || "");
      // #1456/#1457: ein Sprung zur Karte „Wie viel Claude sehen soll“ (Hinweis nach dem Update) oder ein Link aus dem
      // Chat (`ausLink`, mit Paket oder KI-Schalter). Er hebt hervor und fragt; er schaltet nie selbst.
      if (intent.tab === "claude" && (intent.ausLink || intent.zuKarte || intent.paket || intent.ki)) {
        setClaudeZiel({
          paket: intent.paket || null, ki: intent.ki || null, ausLink: Boolean(intent.ausLink), nonce: intent.nonce || Date.now(),
        });
      }
      clearIntent();
    }
  }, [intent]);

  // Ein Sprung von aussen (Elwosa, Hinweise, Links) waehlt den Reiter ueber dieses Ereignis. Die Seitenleiste fuehrt seit
  // #1170 U17 keine Unterpunkte der Einstellungen mehr.
  useEffect(() => {
    const handler = (e) => {
      const tab = e.detail?.tab;
      if (tab) setSettingsTab(tab);
    };
    document.addEventListener("settings-nav", handler);
    return () => document.removeEventListener("settings-nav", handler);
  }, []);

  // #1170 U17: der Pfad oben (Breadcrumb) nennt den gewaehlten Reiter.
  useEffect(() => {
    setSubPath?.(SETTINGS_REITER.find((r) => r.id === settingsTab)?.label || "");
  }, [settingsTab]);

  const loadPage = useEffectEvent(async () => {
    try {
      const [sourceRows, logsData, impulseData, healthData, privacyData, followupData, reportData, reasonsData] = await Promise.all([
        api("/api/sources"),
        api("/api/logs?lines=100"),
        api("/api/daily-impulse").catch(() => null),
        api("/api/health").catch(() => null),
        api("/api/privacy-info").catch(() => null),
        api("/api/settings/followup").catch(() => null),
        api("/api/settings/report").catch(() => null),
        api("/api/dismiss-reasons").catch(() => []),
      ]);
      startTransition(() => {
        setSources(sourceRows || []);
        setLogs(logsData?.lines || []);
        if (impulseData) setImpulseEnabled(impulseData.enabled !== false);
        setHealth(healthData);
        setPrivacy(privacyData);
        if (followupData) setFollowupSettings(followupData);
        if (reportData) setReportSettings((prev) => ({ ...prev, ...reportData }));
        setDismissReasons(Array.isArray(reasonsData) ? reasonsData : []);
        setLoading(false);
      });
    } catch (error) {
      pushToast(`Einstellungen konnten nicht geladen werden: ${error.message}`, "danger");
      startTransition(() => setLoading(false));
    }
  });

  useEffect(() => {
    setLoading(true);
    loadPage();
  }, [reloadKey]);

  useEffect(() => {
    return () => {
      loginPollersRef.current.forEach((handle) => window.clearInterval(handle));
      loginPollersRef.current.clear();
    };
  }, []);

  function trackLoginJob(sourceKey, jobId) {
    const previous = loginPollersRef.current.get(sourceKey);
    if (previous) {
      window.clearInterval(previous);
    }

    const handle = window.setInterval(async () => {
      try {
        const job = await api(`/api/background-jobs/${jobId}`);
        startTransition(() => {
          setLoginJobs((current) => ({
            ...current,
            [sourceKey]: {
              status: job.status,
              message: job.message || "",
              jobId,
            },
          }));
        });

        if (job.status !== "running") {
          window.clearInterval(handle);
          loginPollersRef.current.delete(sourceKey);
          if (job.status === "fertig") {
            pushToast(job.message || "Login abgeschlossen.", "success");
          } else if (job.status === "fehler") {
            pushToast(job.message || "Login konnte nicht abgeschlossen werden.", "danger");
          }
        }
      } catch (error) {
        window.clearInterval(handle);
        loginPollersRef.current.delete(sourceKey);
        pushToast(`Login-Status konnte nicht geladen werden: ${error.message}`, "danger");
      }
    }, 1500);

    loginPollersRef.current.set(sourceKey, handle);
  }

  async function startSourceLogin(source) {
    try {
      const response = await postJson(`/api/sources/${source.key}/login`, {});
      startTransition(() => {
        setLoginJobs((current) => ({
          ...current,
          [source.key]: {
            status: "running",
            message: response.nachricht || "",
            jobId: response.job_id,
          },
        }));
      });
      pushToast(response.nachricht || `${source.name}: Login wird gestartet.`, "sky");
      trackLoginJob(source.key, response.job_id);
    } catch (error) {
      pushToast(`Login konnte nicht gestartet werden: ${error.message}`, "danger");
    }
  }

  async function toggleSource(source, checked) {
    const previousSources = sources;
    const nextSources = sources.map((item) =>
      item.key === source.key ? { ...item, active: checked } : item
    );

    startTransition(() => setSources(nextSources));

    try {
      await postJson("/api/sources", {
        active_sources: nextSources.filter((item) => item.active).map((item) => item.key),
      });
      await refreshChrome({ quiet: true });

      if (checked && source.login_erforderlich) {
        await startSourceLogin(source);
      }
    } catch (error) {
      startTransition(() => setSources(previousSources));
      pushToast(`Quelle konnte nicht aktualisiert werden: ${error.message}`, "danger");
      return;
    }
    // #1170 U3: ohne Schlüssel liefert die Quelle nichts — sagen, wo er hingehört, mit einem Sprung dorthin.
    const hinweis = checked ? schluesselHinweis(source) : null;
    if (hinweis) {
      pushToast(hinweis.text, "amber", {
        duration: 14000,
        action: { label: hinweis.aktion, onClick: () => setSettingsTab("erweiterungen") },
      });
    }
    // #1075: wer eine Quelle abwaehlt, will ihre Treffer meist auch nicht
    // mehr im Bestand haben — genau hier entsteht der Wunsch. Gefragt wird
    // nur, wenn es etwas zu entfernen gibt.
    if (!checked) await offerRemoveSourceJobs(source);
  }

  async function offerRemoveSourceJobs(source) {
    let preview;
    try {
      preview = await api(`/api/sources/${source.key}/stellen`);
    } catch {
      return; // Die Vorschau ist ein Angebot, kein Pflichtschritt.
    }
    const n = preview?.zu_entfernen || 0;
    if (!n) return;
    const bleiben = preview.bleiben
      ? ` ${preview.bleiben} weitere bleiben (Bewerbung oder von einer anderen gewählten Quelle gefunden).`
      : "";
    const frage =
      `${source.name} hat ${n} Stellen im Bestand geliefert ` +
      `(${preview.davon_aktiv} aktiv, ${preview.davon_aussortiert} aussortiert).${bleiben}\n\n` +
      "Auch endgültig entfernen? Aussortierte Stellen zählen sonst weiter in Statistik und Schwellen-Stufen.";
    if (!(await bestaetigen({ text: frage }))) return;
    try {
      const result = await postJson(`/api/sources/${source.key}/stellen-entfernen`, {});
      pushToast(`${result.zu_entfernen} Stellen von ${source.name} entfernt.`, "success");
      await refreshChrome({ quiet: true });
    } catch (error) {
      pushToast(`Stellen konnten nicht entfernt werden: ${error.message}`, "danger");
    }
  }

  // #1039: mehrere Quellen in EINEM Speichervorgang aktivieren. Liefert die
  // Zahl der neu aktivierten; wirft bei einem Fehler (Auswahl bleibt dann).
  async function activateSources(keys) {
    const wanted = new Set(keys);
    const previousSources = sources;
    const neu = sources.filter((item) => wanted.has(item.key) && !item.active && !item.defekt);
    if (neu.length === 0) return 0;
    const neuKeys = new Set(neu.map((item) => item.key));
    const nextSources = sources.map((item) =>
      neuKeys.has(item.key) ? { ...item, active: true } : item
    );
    startTransition(() => setSources(nextSources));
    try {
      await postJson("/api/sources", {
        active_sources: nextSources.filter((item) => item.active).map((item) => item.key),
      });
      await refreshChrome({ quiet: true });
    } catch (error) {
      startTransition(() => setSources(previousSources));
      throw error;
    }
    for (const item of neu) {
      if (item.login_erforderlich) await startSourceLogin(item);
    }
    return neu.length;
  }

  // v1.6.6 (#540): Bericht-Einstellungen speichern
  async function saveReportSettings(next) {
    setReportSaving(true);
    try {
      const saved = await putJson("/api/settings/report", next);
      if (saved?.gespeichert) {
        setReportSettings((prev) => ({ ...prev, ...saved.gespeichert }));
      }
      pushToast("Bericht-Einstellungen gespeichert", "success");
    } catch (error) {
      pushToast(`Speichern fehlgeschlagen: ${error.message}`, "danger");
    } finally {
      setReportSaving(false);
    }
  }

  async function saveFollowupSettings(next) {
    setFollowupSaving(true);
    try {
      const saved = await putJson("/api/settings/followup", next);
      if (saved?.gespeichert) {
        setFollowupSettings((prev) => ({ ...prev, ...saved.gespeichert }));
      }
      pushToast("Follow-up-Einstellungen gespeichert", "success");
    } catch (error) {
      pushToast(`Speichern fehlgeschlagen: ${error.message}`, "danger");
    } finally {
      setFollowupSaving(false);
    }
  }

  async function exportData() {
    setExporting(true);
    try {
      const resp = await fetch("/api/export-package");
      if (!resp.ok) throw new Error("Export fehlgeschlagen");
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `pbp_export_${new Date().toISOString().slice(0, 10)}.zip`;
      a.click();
      URL.revokeObjectURL(url);
      pushToast("Export heruntergeladen.", "success");
    } catch (error) {
      pushToast(`Export fehlgeschlagen: ${error.message}`, "danger");
    } finally {
      setExporting(false);
    }
  }

  const importRef = useRef(null);

  async function exportProfile() {
    try {
      const res = await api("/api/profile/export");
      const blob = new Blob([JSON.stringify(res, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url; a.download = `profil_export_${new Date().toISOString().slice(0, 10)}.json`; a.click();
      URL.revokeObjectURL(url);
      pushToast("Profil exportiert", "success");
    } catch (error) {
      pushToast(`Export fehlgeschlagen: ${error.message}`, "danger");
    }
  }

  async function downloadBackup() {
    try {
      const resp = await fetch(apiUrl("/api/backup"));
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url; a.download = `pbp_backup_${new Date().toISOString().slice(0, 10)}.db`; a.click();
      URL.revokeObjectURL(url);
      pushToast("Sicherung angelegt und heruntergeladen.", "success");
    } catch (error) {
      pushToast(`Backup fehlgeschlagen: ${error.message}`, "danger");
    }
  }

  async function importProfile(event) {
    const file = event.target.files?.[0];
    if (!file) return;
    try {
      const body = new FormData();
      body.append("file", file);
      await api("/api/profile/import", { method: "POST", body });
      await refreshChrome({ quiet: false });
      pushToast("Profil importiert.", "success");
    } catch (error) {
      pushToast(`Profilimport fehlgeschlagen: ${error.message}`, "danger");
    } finally {
      event.target.value = "";
    }
  }

  // #663 (C20): Ablehnungsgruende-Editor-Handler
  async function reloadDismissReasons() {
    try {
      const data = await api("/api/dismiss-reasons");
      setDismissReasons(Array.isArray(data) ? data : []);
    } catch {
      /* still */
    }
  }

  async function handleAddReason() {
    const label = (newReason || "").trim();
    if (!label) return;
    setReasonBusy(true);
    try {
      await postJson("/api/dismiss-reasons", { label });
      setNewReason("");
      await reloadDismissReasons();
      pushToast(`Ablehnungsgrund "${label}" angelegt.`, "success");
    } catch (error) {
      pushToast(error?.message || "Konnte Grund nicht anlegen.", "danger");
    } finally {
      setReasonBusy(false);
    }
  }

  async function handleToggleReason(reason) {
    const willDeactivate = Boolean(reason.is_active);
    try {
      const res = await api(`/api/dismiss-reasons/${reason.id}`, {
        method: "PATCH",
        body: JSON.stringify({ is_active: willDeactivate ? 0 : 1 }),
      });
      await reloadDismissReasons();
      // #1297: beim Abschalten sagen, was den Grund weiter traegt - der Bestand bleibt.
      const stellen = Number(res?.bestand?.stellen || 0);
      const auto = Number(res?.bestand?.davon_automatisch || 0);
      const bestandText = willDeactivate && stellen
        ? ` ${stellen} bisher so aussortierte Stelle(n) bleiben aussortiert${auto ? `, davon ${auto} von der Automatik — zurückholen unter Stellen › Aussortiert` : ""}.`
        : "";
      pushToast(
        `"${grundText(reason.label, dismissReasons)}" ${willDeactivate ? "abgeschaltet: steht in keiner Auswahl mehr, auch nicht für Claude" : "wieder eingeschaltet"}.${bestandText}`,
        "success",
        { duration: bestandText ? 12000 : 6000 },
      );
    } catch (error) {
      pushToast(error?.message || "Konnte Status nicht ändern.", "danger");
    }
  }

  function startRenameReason(reason) {
    setEditReasonId(reason.id);
    setEditReasonLabel(reason.label || "");
  }

  function cancelRenameReason() {
    setEditReasonId(null);
    setEditReasonLabel("");
  }

  async function saveRenameReason(reason) {
    const label = (editReasonLabel || "").trim();
    if (!label || label === reason.label) {
      cancelRenameReason();
      return;
    }
    setReasonBusy(true);
    try {
      const res = await api(`/api/dismiss-reasons/${reason.id}`, {
        method: "PATCH",
        body: JSON.stringify({ label }),
      });
      const moved = res?.rename?.reassigned_jobs || 0;
      const merged = res?.rename?.status === "zusammengefuehrt";
      cancelRenameReason();
      await reloadDismissReasons();
      pushToast(
        merged
          ? `Mit "${label}" zusammengeführt${moved ? ` (${moved} Stellen umgezogen)` : ""}.`
          : `Umbenannt in "${label}"${moved ? ` (${moved} Stellen mitgezogen)` : ""}.`,
        "success",
      );
    } catch (error) {
      pushToast(error?.message || "Konnte nicht umbenennen.", "danger");
    } finally {
      setReasonBusy(false);
    }
  }

  // #1323: zwei Schritte wie überall - die Vorschau kommt vom Server (dieselbe
  // Funktion wie das Werkzeug ablehnungsgruende_wiederherstellen).
  async function askRestoreReasons() {
    setReasonBusy(true);
    try {
      const vorschau = await postJson("/api/dismiss-reasons/standard-wiederherstellen", {});
      if (vorschau?.status === "nichts_zu_tun") {
        pushToast("Alle Standardgründe sind da und eingeschaltet. Nichts zu tun.", "success");
        return;
      }
      setRestoreDialog({ open: true, vorschau });
    } catch (error) {
      pushToast(error?.message || "Konnte die Vorschau nicht laden.", "danger");
    } finally {
      setReasonBusy(false);
    }
  }

  async function confirmRestoreReasons() {
    setReasonBusy(true);
    try {
      const res = await postJson("/api/dismiss-reasons/standard-wiederherstellen", { bestaetigt: true });
      setRestoreDialog({ open: false, vorschau: null });
      await reloadDismissReasons();
      const neu = (res?.anlegen || []).length;
      const an = (res?.einschalten || []).length;
      pushToast(
        `Standardgründe wiederhergestellt: ${neu} angelegt, ${an} wieder eingeschaltet. Eigene Gründe sind unverändert.`,
        "success",
      );
    } catch (error) {
      pushToast(error?.message || "Konnte die Standardgründe nicht wiederherstellen.", "danger");
    } finally {
      setReasonBusy(false);
    }
  }

  function askDeleteReason(reason) {
    // Default-Ziel fuer die Neuzuordnung: 'sonstiges', sonst der erste andere
    // aktive Grund.
    const others = dismissReasons.filter(
      (r) => r.id !== reason.id && (r.is_active === undefined || r.is_active),
    );
    const fallback =
      others.find((r) => r.label === "sonstiges")?.label ||
      others[0]?.label ||
      "sonstiges";
    setDeleteReasonDialog({ open: true, reason, reassignTo: fallback });
  }

  async function confirmDeleteReason() {
    const { reason, reassignTo } = deleteReasonDialog;
    if (!reason) return;
    const used = Number(reason.usage_count || 0) > 0;
    setReasonBusy(true);
    try {
      await deleteRequest(
        `/api/dismiss-reasons/${reason.id}`,
        { reassign_to: reassignTo || "" },
      );
      setDeleteReasonDialog({ open: false, reason: null, reassignTo: "" });
      await reloadDismissReasons();
      pushToast(
        used
          ? `"${reason.label}" gelöscht, Stellen auf "${reassignTo}" umgezogen.`
          : `"${reason.label}" gelöscht.`,
        "success",
      );
    } catch (error) {
      pushToast(error?.message || "Konnte nicht löschen.", "danger");
    } finally {
      setReasonBusy(false);
    }
  }

  if (loading) return <LoadingPanel label="Einstellungen werden geladen..." />;

  // G70 (#1087 F1): zehn Reiter ohne Einsteiger-Trennung. "Grundlagen"
  // reicht fuer den Anfang; alles Weitere steht eingeklappt unter
  // "Erweitert" und klappt von selbst auf, wenn ein Link dorthin fuehrt.
  const tabs = SETTINGS_REITER;
  const grundlagen = tabs.filter((r) => r.gruppe === "grundlagen");
  const erweitert = tabs.filter((r) => r.gruppe === "erweitert");
  const erweitertSichtbar = erweitertOffen || erweitert.some((r) => r.id === settingsTab);

  return (
    <div id="page-einstellungen" className="page active">
      {/* beta.35: h1 visuell weg, Top-Bar zeigt Breadcrumb. Sr-only fuer
          Tests + Screenreader. */}
      <h1 className="sr-only">Einstellungen</h1>

      {/* #399: Reiter unter der Kopfzeile. G70: Grundlagen vorn, der Rest
          hinter "Erweitert". */}
      <div className="mb-6 space-y-2" data-settings-reiter>
        <div className="flex flex-wrap items-center gap-1">
          {grundlagen.map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setSettingsTab(t.id)}
                aria-pressed={settingsTab === t.id}
                className={`px-3 py-1.5 rounded-lg text-sm font-medium transition-colors whitespace-nowrap ${
                  settingsTab === t.id ? "bg-sky/15 text-sky" : "text-muted hover:text-ink hover:bg-white/5"
                }`}
              >
                {t.label}
              </button>
          ))}
          <button
            type="button"
            data-erweitert-schalter
            aria-expanded={erweitertSichtbar}
            onClick={() => setErweitertOffen(!erweitertSichtbar)}
            className="ml-1 inline-flex items-center gap-1 rounded-lg border border-white/10 px-3 py-1.5 text-sm text-muted transition-colors hover:text-ink"
          >
            Erweitert
            <ChevronDown size={14} className={erweitertSichtbar ? "rotate-180 transition-transform" : "transition-transform"} aria-hidden="true" />
          </button>
        </div>
        {erweitertSichtbar && (
          <div className="flex flex-wrap gap-1 border-t border-white/8 pt-2" data-erweitert-reiter>
            {erweitert.map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setSettingsTab(t.id)}
                aria-pressed={settingsTab === t.id}
                className={`px-3 py-1.5 rounded-lg text-sm font-medium transition-colors whitespace-nowrap ${
                  settingsTab === t.id ? "bg-sky/15 text-sky" : "text-muted hover:text-ink hover:bg-white/5"
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="grid gap-6">
        {/* Praxisprobe 1.8 (#1170): ein Anzeigefehler in EINEM Reiter darf die anderen nicht mitreissen.
            Die Grenze in App.jsx gilt je Seite; ohne diese hier blieb nach einem Absturz jeder Reiter der
            Einstellungen kaputt (die Seitenleiste tat nichts mehr), bis man neu lud. key = Reiter: ein
            Wechsel setzt die Grenze zurueck. Die Grenze zeichnet nichts eigenes, das Layout bleibt gleich. */}
        <ErrorBoundary key={settingsTab}>
        {/* ── Quellen Tab ── */}
        {settingsTab === "quellen" && (
          <>
            {/* B69 (#1087 C7): was PBP beim ersten Oeffnen ausgewaehlt hat. */}
            <ErstauswahlHinweis refreshChrome={refreshChrome} />
            {/* v1.7.0-beta.36 (#590 Aufgabe B): Profil-basierte Quellen-Empfehlung */}
            <RecommendedSourcesCard
              sources={sources}
              onActivateMany={activateSources}
              onToggle={toggleSource}
              onDetails={() => setSettingsTab("quellen_details")}
              pushToast={pushToast}
            />

            <p className="text-sm text-muted">
              Alle Quellen mit Zustand, Zugangsschlüsseln und Fahrstrecke:{" "}
              <button type="button" className="text-sky underline" onClick={() => setSettingsTab("quellen_details")}>
                Erweitert › Quellen im Detail
              </button>
            </p>
          </>
        )}

        {/* ── G70: die vollstaendige Quellenliste unter "Erweitert" ── */}
        {settingsTab === "quellen_details" && (
          <>
            {/* v1.7.94 (#950), #1037 Punkt 4: nicht mehr am Seitenende
                unter der Quellen-Gesundheit, sondern oben. */}
            <RoutingCard pushToast={pushToast} />
            <Card className="rounded-2xl">
              <SectionHeading
                title="Alle Quellen"
                description="Welche Jobbörsen PBP durchsucht."
                action={(
                  <Button
                    size="sm"
                    variant="ghost"
                    data-mit-claude-seite
                    onClick={() => copyPrompt("Erkläre mir, welche meiner Jobbörsen gerade liefern und welche nicht. Nutze quellen_health_check und sag mir, was ich ändern sollte — ändere nichts ohne meine Zustimmung.")}
                  >
                    <MitClaude>Quellen erklären</MitClaude>
                  </Button>
                )}
              />
              <SourceSelectionList
                sources={sources}
                loginJobs={loginJobs}
                onToggle={toggleSource}
                onStartLogin={startSourceLogin}
                filterbar
              />
            </Card>

            {/* #1436: Suchbegriffe je Quelle, ohne Claude pflegbar */}
            <SuchbegriffeJeQuelle quelle={suchbegriffeQuelle} />

            {/* v1.8 (#947): Mail-Ordner als Quelle - Vorgabe AUS, Liste der freigegebenen Ordner */}
            <MailQuelleCard />

            {/* #1125: Kopier-Seiten (Weiterverbreiter) - ohne Claude pflegbar, wie die Absagegruende */}
            <WeiterverbreiterKarte />

            {/* v1.7.0-beta.33 (#590-C): Health-Score-Tab */}
            <ScraperHealthCard pushToast={pushToast} />
          </>
        )}

        {/* ── Reiter Claude (Cloud): zwei getrennte Fragen, zwei Karten. Oben der Umfang (#1456, G167: wie viele
            Werkzeuge Claude kennt), darunter unverändert der Datenschutz (H25: was Claude bearbeiten darf). ── */}
        {settingsTab === "claude" && (
          <div className="space-y-8" data-reiter-claude>
            <WerkzeugpaketeKarte pushToast={pushToast} ziel={claudeZiel} />
            <KIFeaturesCard pushToast={pushToast} hervorheben={claudeZiel?.ki || null} />
          </div>
        )}

        {/* ── v1.8 (#1093): Updates (Auto-Update) ── */}
        {settingsTab === "updates" && (
          <UpdatesTab />
        )}

        {/* ── v1.8 (#1131): Speicher & Downloads ── */}
        {settingsTab === "speicher" && (
          // #1173: die Ordner des Menschen (Ausgabe, Vorlagen) lassen sich dort aendern, wo sie angezeigt werden — dieselbe Karte
          // wie unter „Ordner“; nach dem Speichern misst die Seite neu.
          <SpeicherTab ordnerEditor={(neuMessen) => <AblageOrdnerCard pushToast={pushToast} eingebettet onGespeichert={neuMessen} />} />
        )}

        {settingsTab === "ai" && (
          <>
            <LocalAITab pushToast={pushToast} />
            <HilfeKiKarte pushToast={pushToast} />
            {/* v1.8 (#1236): der optionale API-Weg. Erscheint nur mit Schluessel in der Umgebung, Freigabe oder Verbrauch. */}
            <ApiWegKarte />
          </>
        )}

        {/* ── v1.8.0-beta.0 (#751 I10): Erweiterungen (Komponenten) ── */}
        {settingsTab === "erweiterungen" && (
          <ErweiterungenTab pushToast={pushToast} />
        )}

        {settingsTab === "automatik" && (
          <>
            <AutomatikSchedulerCard pushToast={pushToast} />
            <AutoAussortierenCard pushToast={pushToast} />
            {/* #1307/#1308: eigene Regeln fuer neue Treffer (auch nach der Sprache der Anzeige) */}
            <StellenRegeln />
            <AutoActionsTab pushToast={pushToast} />
          </>
        )}

        {settingsTab === "automatik" && (
          <Card className="rounded-2xl">
            <div className="mb-4 flex items-center gap-3">
              <div className="glass-icon glass-icon-amber h-10 w-10">
                <Bell size={18} />
              </div>
              <div>
                <h2 className="text-base font-semibold text-ink">Nachfassen nach einem Interview</h2>
                <p className="text-xs text-muted">
                  Wie viele Tage nach einem Interview PBP eine Nachfass-Erinnerung anlegt. 0 schaltet sie ab. Die Frist nach einer Bewerbung steht oben unter „Nachfass-Erinnerungen“.
                </p>
              </div>
            </div>
            <div className="grid gap-3 sm:max-w-sm">
              <Field label="Nachfrage nach Interview (Tage)">
                <div className="flex items-center gap-2">
                  <TextInput
                    type="number"
                    min="0"
                    max="365"
                    value={followupSettings.followup_interview_delay_days}
                    onChange={(e) => setFollowupSettings((prev) => ({ ...prev, followup_interview_delay_days: e.target.value }))}
                    onBlur={(e) => {
                      const val = Math.max(0, Math.min(365, parseInt(e.target.value, 10) || 0));
                      saveFollowupSettings({ followup_interview_delay_days: val });
                    }}
                    disabled={followupSaving}
                  />
                  <span className="text-sm text-muted">Tage</span>
                </div>
                <p className="mt-1 text-xs text-muted">Standard: 14. Entsteht automatisch, wenn eine Bewerbung auf „Interview abgeschlossen“ steht; ältere Nachfassungen dieser Bewerbung werden hinfällig.</p>
              </Field>
            </div>
          </Card>
        )}


        {/* ── Bewertung Tab: Ablehnungsgruende-Editor (#663 C20) ── */}
        {settingsTab === "bewerten" && (
          <>
          <Card className="rounded-2xl">
            <SectionHeading
              title="Ablehnungsgründe"
              description="Welche Gründe für 'passt nicht' gelten, entscheidest du. Auch Standardgründe lassen sich abschalten: ein abgeschalteter Grund steht in keiner Auswahl mehr, auch nicht für Claude oder die Automatik. Bisher so aussortierte Stellen bleiben, wie sie sind. Eigene Gründe lassen sich zusätzlich umbenennen und löschen."
            />
            <div className="mt-4 grid gap-2">
              {dismissReasons.length === 0 && (
                <p className="text-sm text-muted">Noch keine Ablehnungsgründe vorhanden.</p>
              )}
              {dismissReasons
                .slice()
                .sort((a, b) => (b.usage_count || 0) - (a.usage_count || 0))
                .map((reason) => {
                  const active = reason.is_active === undefined ? true : Boolean(reason.is_active);
                  const isEditing = editReasonId === reason.id;
                  // #1297: Standardgruende lassen sich abschalten, nicht loeschen oder umbenennen;
                  // 'sonstiges' und Systemgruende gar nicht.
                  const standard = Boolean(reason.ist_standard);
                  const abschaltbar = reason.abschaltbar !== false;
                  return (
                    <div
                      key={reason.id ?? reason.label}
                      className="flex items-center justify-between gap-3 rounded-lg border border-white/5 px-3 py-2"
                    >
                      {isEditing ? (
                        <div className="flex flex-1 items-center gap-2">
                          <TextInput
                            value={editReasonLabel}
                            onChange={(event) => setEditReasonLabel(event.target.value)}
                            autoFocus
                            onKeyDown={(event) => {
                              if (event.key === "Enter") {
                                event.preventDefault();
                                saveRenameReason(reason);
                              } else if (event.key === "Escape") {
                                cancelRenameReason();
                              }
                            }}
                          />
                          <Button type="button" onClick={() => saveRenameReason(reason)} disabled={reasonBusy}>
                            Speichern
                          </Button>
                          <Button type="button" variant="ghost" onClick={cancelRenameReason}>
                            Abbrechen
                          </Button>
                        </div>
                      ) : (
                        <>
                          <div className="flex items-center gap-2 min-w-0">
                            <span className={`text-sm ${active ? "text-ink" : "text-muted line-through"}`}>
                              {grundText(reason.label, dismissReasons)}
                            </span>
                            {standard ? <Badge>Standard</Badge> : reason.is_custom ? <Badge tone="sky">eigen</Badge> : null}
                            {!active ? <span className="text-xs text-muted">abgeschaltet</span> : null}
                            {reason.usage_count ? (
                              <span className="text-xs text-muted">{reason.usage_count}x</span>
                            ) : null}
                          </div>
                          <div className="flex shrink-0 items-center gap-1">
                            {!standard && abschaltbar ? (
                            <Button aria-label="Umbenennen (Tippfehler korrigieren)"
                              type="button"
                              variant="ghost"
                              size="sm"
                              onClick={() => startRenameReason(reason)}
                              title="Umbenennen (Tippfehler korrigieren)"
                            >
                              <Pencil size={15} />
                            </Button>
                            ) : null}
                            {abschaltbar ? (
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              data-grund-schalter={reason.label}
                              onClick={() => handleToggleReason(reason)}
                              title={active ? "Abschalten: der Grund steht in keiner Auswahl mehr" : "Wieder einschalten"}
                            >
                              {active ? "Abschalten" : "Einschalten"}
                            </Button>
                            ) : (
                              <span className="px-2 text-xs text-muted" title="Rückfall für alles, was in keinen anderen Grund passt">immer an</span>
                            )}
                            {!standard && abschaltbar ? (
                            <Button
                              type="button"
                              variant="danger"
                              size="sm"
                              onClick={() => askDeleteReason(reason)}
                              title="Löschen"
                            >
                              <Trash2 size={15} />
                            </Button>
                            ) : null}
                          </div>
                        </>
                      )}
                    </div>
                  );
                })}
            </div>
            <div className="mt-4 flex items-end gap-2">
              <Field label="Neuer Grund (z.B. kein_homeoffice)" className="flex-1">
                <TextInput
                  value={newReason}
                  onChange={(event) => setNewReason(event.target.value)}
                  placeholder="snake_case empfohlen"
                  onKeyDown={(event) => {
                    if (event.key === "Enter") {
                      event.preventDefault();
                      handleAddReason();
                    }
                  }}
                />
              </Field>
              <Button type="button" onClick={handleAddReason} disabled={reasonBusy || !newReason.trim()}>
                Hinzufügen
              </Button>
            </div>
            <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-white/5 pt-4">
              <p className="text-xs text-muted">
                Standardgründe abgeschaltet oder gelöscht? Hier kommen alle auf einmal zurück. Du siehst vorher, was sich ändert; eigene Gründe bleiben, wie sie sind.
              </p>
              <Button
                type="button"
                variant="secondary"
                onClick={askRestoreReasons}
                disabled={reasonBusy}
                data-standardgruende-wiederherstellen
                title="Zeigt zuerst, welche Standardgründe zurückkommen und welche wieder eingeschaltet werden"
              >
                <RotateCcw size={15} /> Standardgründe wiederherstellen
              </Button>
            </div>
          </Card>

          <Modal
            open={restoreDialog.open}
            onClose={() => setRestoreDialog({ open: false, vorschau: null })}
            title="Standardgründe wiederherstellen"
            size="sm"
            footer={
              <div className="flex justify-end gap-2">
                <Button
                  type="button"
                  variant="ghost"
                  onClick={() => setRestoreDialog({ open: false, vorschau: null })}
                >
                  Abbrechen
                </Button>
                <Button
                  type="button"
                  onClick={confirmRestoreReasons}
                  disabled={reasonBusy}
                  data-standardgruende-bestaetigen
                >
                  Wiederherstellen
                </Button>
              </div>
            }
          >
            {restoreDialog.vorschau && (
              <div className="space-y-3 text-sm text-muted" data-standardgruende-vorschau>
                {(restoreDialog.vorschau.anlegen || []).length > 0 && (
                  <div>
                    <p className="font-semibold text-ink">Kommen zurück:</p>
                    <ul className="mt-1 list-disc pl-5">
                      {restoreDialog.vorschau.anlegen.map((g) => (
                        <li key={`neu-${g}`} data-wiederherstellen-neu={g}>{grundText(g, dismissReasons)}</li>
                      ))}
                    </ul>
                  </div>
                )}
                {(restoreDialog.vorschau.einschalten || []).length > 0 && (
                  <div>
                    <p className="font-semibold text-ink">Werden wieder eingeschaltet (du hattest sie abgeschaltet):</p>
                    <ul className="mt-1 list-disc pl-5">
                      {restoreDialog.vorschau.einschalten.map((e) => (
                        <li key={`an-${e.grund}`} data-wiederherstellen-an={e.grund}>
                          {grundText(e.label, dismissReasons)}
                          {e.stellen ? <span className="text-xs"> — {e.stellen} Stelle(n) tragen ihn schon</span> : null}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
                {(restoreDialog.vorschau.vorhanden_als || []).length > 0 && (
                  <p className="text-xs">
                    Schon da unter anderer Schreibweise, wird nicht doppelt angelegt:{" "}
                    {restoreDialog.vorschau.vorhanden_als.map((v) => `„${v.label}“`).join(", ")}.
                  </p>
                )}
                <p className="text-xs">
                  Danach stehen diese Gründe wieder in jeder Auswahl, auch für Claude und die Automatik. Eigene Gründe bleiben unverändert.
                </p>
              </div>
            )}
          </Modal>

          <Modal
            open={deleteReasonDialog.open}
            onClose={() => setDeleteReasonDialog({ open: false, reason: null, reassignTo: "" })}
            title="Ablehnungsgrund löschen"
            size="sm"
            footer={
              <div className="flex justify-end gap-2">
                <Button
                  type="button"
                  variant="ghost"
                  onClick={() => setDeleteReasonDialog({ open: false, reason: null, reassignTo: "" })}
                >
                  Abbrechen
                </Button>
                <Button
                  type="button"
                  variant="danger"
                  onClick={confirmDeleteReason}
                  disabled={reasonBusy}
                >
                  Endgültig löschen
                </Button>
              </div>
            }
          >
            {deleteReasonDialog.reason && (
              <div className="space-y-3 text-sm text-muted">
                <p>
                  Grund{" "}
                  <span className="font-semibold text-ink">"{deleteReasonDialog.reason.label}"</span>{" "}
                  wirklich löschen?
                </p>
                {Number(deleteReasonDialog.reason.usage_count || 0) > 0 ? (
                  <Field
                    label={`Die ${deleteReasonDialog.reason.usage_count} bisher so aussortierten Stellen neu zuordnen zu:`}
                  >
                    <SelectInput
                      value={deleteReasonDialog.reassignTo}
                      onChange={(event) =>
                        setDeleteReasonDialog((d) => ({ ...d, reassignTo: event.target.value }))
                      }
                    >
                      {dismissReasons
                        .filter((r) => r.id !== deleteReasonDialog.reason.id)
                        .map((r) => (
                          <option key={r.id} value={r.label}>
                            {grundText(r.label, dismissReasons)}
                          </option>
                        ))}
                    </SelectInput>
                  </Field>
                ) : (
                  <p className="text-muted">
                    Dieser Grund wird von keiner Stelle verwendet und kann gefahrlos gelöscht werden.
                  </p>
                )}
              </div>
            )}
          </Modal>
          </>
        )}

        {/* ── G70: Ordner als eigener Reiter (Ablage, #973) ── */}
        {settingsTab === "ordner" && (
          <AblageOrdnerCard pushToast={pushToast} />
        )}

        {settingsTab === "system" && (
          <ExpertenmodusCard pushToast={pushToast} />
        )}

        {/* ── v1.6.6 (#540): Bewerbungsbericht-Einstellungen ── */}
        {settingsTab === "bericht" && (
          <Card className="rounded-2xl">
            <div className="mb-4 flex items-center gap-3">
              <div className="glass-icon glass-icon-sky h-10 w-10">
                <Activity size={18} />
              </div>
              <div>
                <h2 className="text-base font-semibold text-ink">Bewerbungsbericht</h2>
                <p className="text-xs text-muted">
                  Optionale Felder für den PDF-/Excel-Bericht. Nützlich für Anwender, die ihren
                  Bericht beim Arbeitsamt vorlegen — sonst einfach den Haken weglassen.
                </p>
              </div>
            </div>

            {/* Master-Toggle: Arbeitsamt-Block ein/aus */}
            <label className="flex items-center gap-3 cursor-pointer mb-4">
              <input
                type="checkbox"
                checked={!!reportSettings.arbeitsamt_block_enabled}
                onChange={(e) => {
                  const flag = e.target.checked;
                  setReportSettings((prev) => ({ ...prev, arbeitsamt_block_enabled: flag }));
                  saveReportSettings({ arbeitsamt_block_enabled: flag });
                }}
                disabled={reportSaving}
                className="h-4 w-4 cursor-pointer"
              />
              <div>
                <p className="text-sm font-medium text-ink">Arbeitsamt-Vorlagenblock im Bericht anzeigen</p>
                <p className="text-xs text-muted">
                  Wenn aktiv, wird auf der Cover-Page ein Block mit Vermittlungsnummer, Aktenzeichen und Berater-Daten gerendert.
                  Ohne Haken werden die Felder ignoriert — du musst sie nicht löschen.
                </p>
              </div>
            </label>

            <div className={`grid gap-3 sm:grid-cols-2 ${reportSettings.arbeitsamt_block_enabled ? "" : "opacity-50 pointer-events-none"}`}>
              <Field label="Vermittlungsnummer">
                <TextInput
                  type="text"
                  maxLength={200}
                  value={reportSettings.ba_vermittlungsnummer}
                  onChange={(e) => setReportSettings((prev) => ({ ...prev, ba_vermittlungsnummer: e.target.value }))}
                  onBlur={(e) => saveReportSettings({ ba_vermittlungsnummer: e.target.value })}
                  disabled={reportSaving || !reportSettings.arbeitsamt_block_enabled}
                  placeholder="z.B. 123ABC456"
                />
              </Field>
              <Field label="Aktenzeichen">
                <TextInput
                  type="text"
                  maxLength={200}
                  value={reportSettings.ba_aktenzeichen}
                  onChange={(e) => setReportSettings((prev) => ({ ...prev, ba_aktenzeichen: e.target.value }))}
                  onBlur={(e) => saveReportSettings({ ba_aktenzeichen: e.target.value })}
                  disabled={reportSaving || !reportSettings.arbeitsamt_block_enabled}
                  placeholder="z.B. 12345/2026"
                />
              </Field>
              <Field label="Berater(in)">
                <TextInput
                  type="text"
                  maxLength={200}
                  value={reportSettings.ba_berater_name}
                  onChange={(e) => setReportSettings((prev) => ({ ...prev, ba_berater_name: e.target.value }))}
                  onBlur={(e) => saveReportSettings({ ba_berater_name: e.target.value })}
                  disabled={reportSaving || !reportSettings.arbeitsamt_block_enabled}
                  placeholder="Name der Beratungsperson"
                />
              </Field>
              <Field label="Beratungsstelle">
                <TextInput
                  type="text"
                  maxLength={200}
                  value={reportSettings.ba_berater_stelle}
                  onChange={(e) => setReportSettings((prev) => ({ ...prev, ba_berater_stelle: e.target.value }))}
                  onBlur={(e) => saveReportSettings({ ba_berater_stelle: e.target.value })}
                  disabled={reportSaving || !reportSettings.arbeitsamt_block_enabled}
                  placeholder="z.B. Agentur für Arbeit Bremen"
                />
              </Field>
            </div>

            {/* Sub-Toggle: Beraterkommentar-Block am Berichtende */}
            <label className="mt-5 flex items-center gap-3 cursor-pointer">
              <input
                type="checkbox"
                checked={!!reportSettings.berater_kommentar_block}
                onChange={(e) => {
                  const flag = e.target.checked;
                  setReportSettings((prev) => ({ ...prev, berater_kommentar_block: flag }));
                  saveReportSettings({ berater_kommentar_block: flag });
                }}
                disabled={reportSaving}
                className="h-4 w-4 cursor-pointer"
              />
              <div>
                <p className="text-sm font-medium text-ink">Beraterkommentar-Block am Berichtende</p>
                <p className="text-xs text-muted">
                  Fügt am Ende des Berichts leere Linien für handschriftliche Anmerkungen ein.
                </p>
              </div>
            </label>

            {/* #798: Kosten im Nachweis, Vorgabe aus */}
            <label className="mt-3 flex items-center gap-3 cursor-pointer">
              <input
                type="checkbox"
                checked={!!reportSettings.nachweis_kosten}
                onChange={(e) => {
                  const flag = e.target.checked;
                  setReportSettings((prev) => ({ ...prev, nachweis_kosten: flag }));
                  saveReportSettings({ nachweis_kosten: flag });
                }}
                disabled={reportSaving}
                className="h-4 w-4 cursor-pointer"
              />
              <div>
                <p className="text-sm font-medium text-ink">Kosten im Nachweis zeigen</p>
                <p className="text-xs text-muted">
                  Nimmt deine Bewerbungskosten in den Nachweis fürs Amt auf. Ohne Haken bleiben sie draußen.
                </p>
              </div>
            </label>

            {/* v1.7.0-beta.12 (#582): Taetigkeitsbericht-Modus */}
            <label className="mt-3 flex items-center gap-3 cursor-pointer">
              <input
                type="checkbox"
                checked={!!reportSettings.taetigkeitsbericht_mode}
                onChange={(e) => {
                  const flag = e.target.checked;
                  setReportSettings((prev) => ({ ...prev, taetigkeitsbericht_mode: flag }));
                  saveReportSettings({ taetigkeitsbericht_mode: flag });
                }}
                disabled={reportSaving}
                className="h-4 w-4 cursor-pointer"
              />
              <div>
                <p className="text-sm font-medium text-ink">Tätigkeitsbericht-Modus</p>
                <p className="text-xs text-muted">
                  Fokus auf tägliche Aktivität als Nachweis für Vermittler/Berater.
                  Cover-Titel wird zu „Tätigkeitsbericht" und der Bericht enthält eine
                  zusätzliche tagesgruppierte Übersicht aller Bewerbungs-Ereignisse.
                </p>
              </div>
            </label>

            {/* v1.7.0-beta.22: PBP-Start-Datum konfigurierbar */}
            <PbpStartDateField pushToast={pushToast} />
          </Card>
        )}

        {/* ── System / Health Tab (#290) ── */}
        {settingsTab === "system" && health && (
          <Card className="rounded-2xl">
            <SectionHeading title="System-Info" description="Technische Details für Fehlerdiagnose." />
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="glass-card p-3 space-y-1.5">
                <div className="flex items-center gap-2 text-sm font-medium text-ink">
                  <Activity size={14} className="text-sky" />
                  Versionen
                </div>
                <p className="text-xs text-muted">PBP: <span className="text-ink">v{health.pbp_version}</span></p>
                <p className="text-xs text-muted">Python: <span className="text-ink">{health.python_version}</span></p>
                <p className="text-xs text-muted">Plattform: <span className="text-ink">{health.platform_detail}</span></p>
              </div>
              <div className="glass-card p-3 space-y-1.5">
                <div className="flex items-center gap-2 text-sm font-medium text-ink">
                  <HardDrive size={14} className="text-teal" />
                  Speicher
                </div>
                <p className="text-xs text-muted">Datenbank: <span className="text-ink">{health.db_size_mb} MB</span></p>
                <p className="text-xs text-muted">Dokumente: <span className="text-ink">{health.document_count} Dateien</span></p>
                <p className="text-xs text-muted break-all">Pfad: <span className="text-ink">{health.data_dir}</span></p>
              </div>
            </div>
            <div className="mt-4 glass-card p-3">
              <div className="flex items-center gap-2 text-sm font-medium text-ink mb-2">
                <Package size={14} className="text-amber" />
                Module
              </div>
              <div className="flex flex-wrap gap-2">
                {health.modules && Object.entries(health.modules).map(([mod, ver]) => (
                  <Badge key={mod} tone={ver ? "success" : "neutral"}>
                    {mod} {ver || "—"}
                  </Badge>
                ))}
              </div>
            </div>
            {health.mcp_connection && (
              <div className="mt-4 glass-card p-3">
                <p className="text-xs text-muted">
                  MCP-Verbindung: <span className={`font-medium ${
                    health.mcp_connection.status === "connected" ? "text-teal" :
                    health.mcp_connection.status === "unknown" ? "text-amber" : "text-red-400"
                  }`}>{klartext(health.mcp_connection.status)}</span>
                  {health.mcp_connection.last_tool && <> — Letztes Tool: <span className="text-ink">{health.mcp_connection.last_tool}</span></>}
                </p>
              </div>
            )}
          </Card>
        )}

        {/* ── Erscheinungsbild Tab (#475) ── */}
        {settingsTab === "erscheinungsbild" && (
          <>
            <ThemeEditor />
            {/* #1170 U11: die langen Erklaertexte der Seiten lassen sich einklappen; hier der Schalter fuer alle */}
            <ErklaertexteSchalter />
            <Card className="rounded-2xl">
              <SectionHeading title="Dashboard" description="Was auf dem Dashboard erscheint." />
              <label className="flex cursor-pointer items-center gap-3 text-sm text-muted">
                <input
                  type="checkbox"
                  checked={impulseEnabled}
                  onChange={async () => {
                    try {
                      const res = await postJson("/api/daily-impulse/toggle");
                      setImpulseEnabled(res.enabled);
                    } catch (error) {
                      pushToast(`Fehler: ${error.message}`, "danger");
                    }
                  }}
                  className="h-4 w-4 accent-sky"
                />
                Tagesimpuls im Dashboard anzeigen
              </label>
            </Card>
          </>
        )}

        {/* ── Datenschutz Tab (#287) ── */}
        {settingsTab === "datenschutz" && (
          <>
            <Card className="rounded-2xl">
              <SectionHeading title="Datenschutz" description="Wo liegen deine Daten und was wird wohin gesendet." />
              {privacy && (
                <div className="space-y-4">
                  <div className="glass-card p-3">
                    <h3 className="text-sm font-medium text-ink mb-2 flex items-center gap-2">
                      <Eye size={14} className="text-sky" />
                      Datenfluss
                    </h3>
                    <div className="space-y-2 text-xs">
                      <div>
                        <span className="text-teal font-medium">Gespeichert:</span>
                        <p className="text-muted mt-0.5">{privacy.data_flow.local_only.join(", ")}</p>
                      </div>
                      <div>
                        <span className="text-amber font-medium">An Claude (Anthropic):</span>
                        <p className="text-muted mt-0.5">{privacy.data_flow.sent_to_claude.join(", ")}</p>
                      </div>
                      {/* v1.8 (#1236): nur wenn eine Aufgabe fuer die Anthropic-API freigegeben ist */}
                      {datenflussApi(privacy.data_flow) ? (
                        <div data-datenfluss-api>
                          <span className="text-coral font-medium">Direkt an die Anthropic-API (dein API-Weg):</span>
                          {datenflussApi(privacy.data_flow).map((zeile) => (
                            <p key={zeile} className="text-muted mt-0.5">{zeile}</p>
                          ))}
                        </div>
                      ) : null}
                      <div>
                        <span className="text-sky font-medium">Externe Anfragen:</span>
                        <p className="text-muted mt-0.5">{privacy.data_flow.external_requests.join(", ")}</p>
                      </div>
                    </div>
                  </div>

                  <div className="glass-card p-3">
                    <h3 className="text-sm font-medium text-ink mb-2">Gespeicherte Daten</h3>
                    <div className="grid grid-cols-2 gap-2 text-xs text-muted">
                      <p>Profile: <span className="text-ink">{privacy.counts.profiles}</span></p>
                      <p>Stellen: <span className="text-ink">{privacy.counts.jobs}</span></p>
                      <p>Bewerbungen: <span className="text-ink">{privacy.counts.applications}</span></p>
                      <p>Dokumente: <span className="text-ink">{privacy.counts.documents}</span></p>
                    </div>
                    <p className="text-xs text-muted mt-2 break-all">Speicherort: {privacy.storage.data_dir}</p>
                  </div>
                </div>
              )}
            </Card>

            {/* v1.7.0-beta.26 (#594 Stufe 1): Lern-System-Privacy */}
            <LearningPrivacyCard pushToast={pushToast} />

            {/* v1.7.0-beta.30 (#594 Stufe 5): Telemetrie-Sharing */}
            <TelemetrySharingCard pushToast={pushToast} />

            {/* v1.7.0-beta.17 (#581): DSGVO Art. 15 — Selbstauskunft als PDF */}
            <Card className="rounded-2xl">
              <SectionHeading
                title="Datenauskunft (DSGVO Art. 15)"
                description="PDF-Bericht: Welche Daten hat PBP gespeichert, wo liegen sie, seit wann."
              />
              <div className="glass-card p-3 flex items-center justify-between gap-3">
                <div>
                  <p className="text-sm font-medium text-ink">Selbstauskunft als PDF erstellen</p>
                  <p className="text-xs text-muted">
                    Strukturierter Bericht: Profil, Skills, Berufserfahrung, Dokumenten-/Bewerbungs-/
                    Stellen-/Termine-Anzahlen, Speicherort. Inhalte deiner Dokumente und E-Mails sind
                    NICHT enthalten — nur die Meta-Information dass sie existieren.
                  </p>
                </div>
                <a
                  href={apiUrl("/api/privacy/self-disclosure.pdf")}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-white/10 bg-white/[0.03] px-3 py-1.5 text-sm font-medium text-ink hover:bg-white/[0.08]"
                >
                  <Download size={14} />
                  PDF
                </a>
              </div>
            </Card>

            <Card className="rounded-2xl">
              <SectionHeading title="Daten & Sicherung" description="Sicherungen ansehen und zurückholen, Daten exportieren oder aus einer Datei importieren." />
              <div className="grid gap-3">
                <SicherungKarte pushToast={pushToast} />
                <div className="glass-card p-3 flex items-center justify-between gap-3">
                  <div>
                    <p className="text-sm font-medium text-ink">Komplett-Export (ZIP)</p>
                    <p className="text-xs text-muted">Alle Profile, Bewerbungen, Dokumente und Einstellungen als ZIP-Paket.</p>
                  </div>
                  <Button variant="secondary" size="sm" onClick={exportData} disabled={exporting}>
                    <Package size={14} />
                    {exporting ? "Erstelle..." : "Herunterladen"}
                  </Button>
                </div>
                <div className="glass-card p-3 flex items-center justify-between gap-3">
                  <div>
                    <p className="text-sm font-medium text-ink">Sicherung herunterladen (Datenbank)</p>
                    <p className="text-xs text-muted">Legt eine Sicherung an und lädt die Datenbankdatei herunter — zum Aufbewahren außerhalb von PBP.</p>
                  </div>
                  <Button variant="secondary" size="sm" onClick={downloadBackup}>
                    <Database size={14} /> Herunterladen
                  </Button>
                </div>
                <div className="glass-card p-3 flex items-center justify-between gap-3">
                  <div>
                    <p className="text-sm font-medium text-ink">Profil exportieren (JSON)</p>
                    <p className="text-xs text-muted">Nur das aktive Profil als JSON — für Übertragung zwischen Installationen.</p>
                  </div>
                  <Button variant="secondary" size="sm" onClick={exportProfile}>
                    <Download size={14} /> Exportieren
                  </Button>
                </div>
                <div className="glass-card p-3 flex items-center justify-between gap-3">
                  <div>
                    <p className="text-sm font-medium text-ink">Profil importieren (JSON)</p>
                    <p className="text-xs text-muted">Ein zuvor exportiertes Profil wiederherstellen.</p>
                  </div>
                  <input ref={importRef} type="file" accept=".json" className="hidden" onChange={importProfile} />
                  <Button variant="secondary" size="sm" onClick={() => importRef.current?.click()}>
                    <Upload size={14} /> Importieren
                  </Button>
                </div>
              </div>
            </Card>

            <Card className="rounded-2xl border border-amber/20 bg-amber/5">
              <p className="text-xs text-muted">
                Möchtest du Daten löschen? Alle Optionen findest du im Tab{" "}
                <button type="button" className="text-sky underline" onClick={() => setSettingsTab("gefahrenzone")}>Gefahrenzone</button>.
              </p>
            </Card>
          </>
        )}

        {/* ── Logs Tab ── */}
        {settingsTab === "logs" && (
          <div className="grid gap-4">
            {/* v1.6.5 (#542): Bug-Report-Card mit Log-Download */}
            <Card className="rounded-2xl border-sky/20 bg-sky/[0.03]">
              <SectionHeading
                title="Bug gefunden? Log mitsenden."
                description="Der Download enthält die letzten Einträge des Runtime-Logs. Beim Issue auf GitHub bitte als Anhang mitsenden — beschleunigt die Analyse drastisch."
              />
              <div className="flex flex-wrap items-center gap-3">
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={async () => {
                    try {
                      const resp = await fetch(apiUrl("/api/system/logs/download"));
                      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
                      const blob = await resp.blob();
                      const url = window.URL.createObjectURL(blob);
                      const a = document.createElement("a");
                      const ts = new Date().toISOString().replace(/[:T]/g, "-").slice(0, 19);
                      a.href = url;
                      a.download = `pbp-log-${ts}.log`;
                      document.body.appendChild(a);
                      a.click();
                      document.body.removeChild(a);
                      window.URL.revokeObjectURL(url);
                      pushToast("Log heruntergeladen — bei Bug-Report als Anhang mitsenden", "success", { duration: 4000 });
                    } catch (error) {
                      pushToast(`Log-Download fehlgeschlagen: ${error.message}`, "danger");
                    }
                  }}
                >
                  Log-Datei herunterladen
                </Button>
                <a
                  href="https://github.com/MadGapun/PBP/issues/new"
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-xs text-sky hover:underline"
                >
                  Issue auf GitHub aufmachen →
                </a>
              </div>
              <p className="mt-3 text-xs text-muted">
                <strong className="text-amber">Datenschutz-Hinweis:</strong> Das Logfile kann persönliche Daten enthalten (Firmennamen, Pfade, Job-Hashes). Prüfe es kurz vor dem Hochladen oder schwärze sensible Stellen.
              </p>
            </Card>

            <Card className="rounded-2xl">
              <SectionHeading title="Runtime-Logs (Live-Vorschau)" description="Die letzten Zeilen aus dem Dashboard-Log für schnelle Diagnose." />
              <div className="soft-scrollbar glass-log max-h-[28rem] overflow-y-auto p-4">
                {logs.length ? logs.map((line, index) => <p key={`${index}-${line.slice(0, 20)}`}>{line}</p>) : <p>Keine Logs gefunden.</p>}
              </div>
            </Card>
          </div>
        )}

        {/* ── Gefahrenzone Tab (#378: konsolidiert) ── */}
        {settingsTab === "gefahrenzone" && (
          <div className="grid gap-6">
            <LoeschBereichSection pushToast={pushToast} refreshChrome={refreshChrome} />

            {/* v1.7.0-beta.43 (#621): Komplett-Deinstallation aus der Gefahrenzone */}
            <UninstallSection pushToast={pushToast} />
          </div>
        )}
        </ErrorBoundary>
      </div>
    </div>
  );
}

// v1.7.85 (#1025 Stufe 2, #1024): ein Bereich statt vier.
//
// Bis v1.7.84 standen hier drei Karten, von denen zwei sich fast
// gleich beschrieben und sehr Verschiedenes taten — das war der ganze
// Befund des Melders. Jetzt steht die Frage vorn, die er sich
// tatsaechlich stellt: was soll weg?
//
// Der Modus ist ein UMSCHALTER und keine Checkbox. Eine
// DSGVO-Checkbox, die beim Anhaken alle anderen zwangsweise mitsetzt,
// ueberschriebe die Eingabe des Menschen — und die vollen Haekchen
// behaupteten etwas Falsches, denn geloescht werden dann nicht die
// Bereiche, sondern die Datei.
// #1097: Was der DSGVO-Modus löscht — aus derselben Liste wie die Löschung
// selbst (services/datenordner.py), dazu was außerhalb liegen bleibt.
function DsgvoFolge({ dsgvo }) {
  const inhalt = dsgvo?.inhalt || [];
  const ausserhalb = dsgvo?.ausserhalb || [];
  return (
    <div className="grid gap-2 text-ink">
      <p>
        Gelöscht wird alles, was PBP im Datenordner angelegt hat. Das lässt
        sich nicht rückgängig machen — auch nicht für einzelne Bereiche.
        Was PBP nicht angelegt hat, bleibt liegen und steht unten mit „Bleibt“.
      </p>
      {inhalt.length > 0 && (
        <ul className="grid gap-0.5 text-xs">
          {inhalt.map((e) => (
            <li key={e.name}>
              {e.loeschen === false && <>Bleibt: </>}
              <strong>{e.name}</strong> — {e.was} ({formatBytes(e.bytes || 0)})
            </li>
          ))}
        </ul>
      )}
      <p className="text-xs">{dsgvo?.ausserhalb_hinweis}</p>
      {ausserhalb.length > 0 && (
        <ul className="grid gap-0.5 text-xs">
          {ausserhalb.map((o) => (
            <li key={o.pfad}>Bleibt: {o.was} <strong>{o.pfad}</strong></li>
          ))}
        </ul>
      )}
    </div>
  );
}

function LoeschBereichSection({ pushToast, refreshChrome }) {
  const [modus, setModus] = useState("bereiche");
  const [profilId, setProfilId] = useState("");
  const [gewaehlt, setGewaehlt] = useState([]);
  const [vorschau, setVorschau] = useState(null);
  const [laedt, setLaedt] = useState(true);
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState("");

  useEffect(() => {
    let abgebrochen = false;
    setLaedt(true);
    const query = profilId ? `?profil_id=${encodeURIComponent(profilId)}` : "";
    api(`/api/danger/bereiche${query}`)
      .then((data) => {
        if (!abgebrochen) setVorschau(data);
      })
      .catch((err) => {
        if (!abgebrochen) pushToast(`Vorschau laden: ${err.message}`, "danger");
      })
      .finally(() => {
        if (!abgebrochen) setLaedt(false);
      });
    return () => { abgebrochen = true; };
  }, [profilId, pushToast]);

  const reihenfolge = vorschau?.bereiche_reihenfolge || [];
  const daten = vorschau?.bereiche || {};
  const profile = vorschau?.profile || [];
  // Im DSGVO-Modus ist die Liste eine Anzeige der FOLGE, keine Auswahl.
  const dsgvo = modus === "dsgvo";
  const aktiv = dsgvo ? reihenfolge : gewaehlt;

  const betroffen = aktiv.reduce(
    (summe, b) => summe + (daten[b]?.zeilen_gesamt || 0), 0);
  const dateien = aktiv.includes("dokumente")
    ? (vorschau?.dateien_auf_der_platte || 0) : 0;
  const bereit = confirm === "LOESCHEN" && !busy
    && (dsgvo || gewaehlt.length > 0);

  function umschalten(bereich) {
    setGewaehlt((prev) => prev.includes(bereich)
      ? prev.filter((b) => b !== bereich)
      : [...prev, bereich]);
  }

  async function ausfuehren() {
    setBusy(true);
    try {
      const erg = await postJson("/api/danger/leeren", {
        confirm: "LOESCHEN",
        modus,
        bereiche: dsgvo ? [] : gewaehlt,
        profil_id: dsgvo ? "" : profilId,
      });
      if (dsgvo) {
        // #1097: eine teilweise Löschung ist kein Erfolg.
        pushToast(erg.message || "Datenordner gelöscht.",
          erg.status === "ok" ? "success" : "danger");
      } else {
        pushToast(
          `${erg.zeilen_gesamt ?? 0} Zeilen und ${erg.dateien_geloescht ?? 0} Dateien gelöscht.`,
          "success");
      }
      setConfirm("");
      setGewaehlt([]);
      refreshChrome?.();
      window.setTimeout(() => window.location.reload(), 1500);
    } catch (err) {
      pushToast(`Löschen fehlgeschlagen: ${err.message}`, "danger");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="glass-banner glass-banner-danger rounded-2xl">
      <SectionHeading
        title="Daten löschen"
        description="Wähle aus, was weg soll. Vor dem Ausführen steht hier, wie viele Datensätze das betrifft."
      />

      <div className="grid gap-5">
        {/* Modus — zwei Faelle, die einander ausschliessen */}
        <fieldset className="grid gap-2">
          <legend className="text-xs uppercase tracking-wide text-muted">Was soll passieren?</legend>
          {[
            ["bereiche", "Ausgewählte Bereiche leeren",
             "Entfernt Zeilen aus der Datenbank. Die Datei bleibt bestehen."],
            ["dsgvo", "Alles unwiderruflich löschen (DSGVO)",
             "Löscht alles, was PBP im Datenordner angelegt hat: Datenbank, Sicherungskopien, Dokumente, Mails, Protokolle und Browser-Sitzungen."],
          ].map(([wert, label, hilfe]) => (
            <label key={wert} className="flex cursor-pointer items-start gap-3 rounded-xl border border-line/60 p-3">
              <input
                type="radio"
                name="loesch-modus"
                className="mt-1"
                checked={modus === wert}
                onChange={() => { setModus(wert); setConfirm(""); }}
              />
              <span>
                <span className="block text-sm font-medium text-ink">{label}</span>
                <span className="block text-xs text-muted">{hilfe}</span>
              </span>
            </label>
          ))}
        </fieldset>

        {/* Profil — ALLE, nicht nur das aktive */}
        <Field label="Welches Profil?">
          <SelectInput
            value={profilId}
            disabled={dsgvo}
            onChange={(e) => setProfilId(e.target.value)}
          >
            <option value="">Alle Profile</option>
            {profile.map((p) => (
              <option key={p.id} value={p.id}>{p.name}</option>
            ))}
          </SelectInput>
        </Field>

        {/* Bereiche */}
        {laedt ? (
          <p className="text-sm text-muted">Vorschau wird geladen …</p>
        ) : (
          <div className="grid gap-2">
            {reihenfolge.map((bereich) => {
              const info = daten[bereich] || {};
              const an = aktiv.includes(bereich);
              const geteilt = info.geteilt_unangetastet || [];
              return (
                <label
                  key={bereich}
                  className={`flex cursor-pointer items-start gap-3 rounded-xl border p-3 ${an ? "border-coral/60 bg-coral/5" : "border-line/60"}`}
                >
                  <input
                    type="checkbox"
                    className="mt-1"
                    checked={an}
                    disabled={dsgvo}
                    onChange={() => umschalten(bereich)}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-medium capitalize text-ink">{bereich}</span>
                      <Badge tone={info.zeilen_gesamt ? "coral" : "neutral"}>
                        {info.zeilen_gesamt ?? 0} Datensätze
                      </Badge>
                      {/* U9 (#1170): was PBP selbst mitbringt (Kategorien, Ablehnungsgründe, Regler), zählt nicht als deine Daten. */}
                      {info.vorgaben > 0 ? (
                        <span className="text-xs text-muted"
                          title="Mitgelieferte Einträge zählen nicht als deine Daten. Beim Leeren gehen sie mit.">
                          ohne {info.vorgaben} mitgelieferte Vorgaben
                        </span>
                      ) : null}
                      {info.aufteilung && Object.entries(info.aufteilung).map(([k, n]) => (
                        <Badge key={k} tone="neutral">{n} {k}</Badge>
                      ))}
                      {bereich === "dokumente" && vorschau?.dateien_auf_der_platte ? (
                        <Badge tone="neutral">{vorschau.dateien_auf_der_platte} Dateien</Badge>
                      ) : null}
                    </span>
                    <span className="mt-1 block text-xs text-muted">{info.beschreibung}</span>
                    {geteilt.length > 0 && (
                      <span className="mt-1 block text-xs text-amber">
                        Gilt für alle Profile und bleibt beim Leeren eines einzelnen
                        Profils unangetastet: {geteilt.join(", ")}
                      </span>
                    )}
                  </span>
                </label>
              );
            })}
          </div>
        )}

        {/* Was das kostet */}
        <div className="rounded-xl border border-coral/40 bg-coral/5 p-3 text-sm">
          {dsgvo ? (
            <DsgvoFolge dsgvo={vorschau?.dsgvo} />
          ) : gewaehlt.length === 0 ? (
            <p className="text-muted">Noch kein Bereich gewählt.</p>
          ) : (
            <p className="text-ink">
              Entfernt <strong>{betroffen}</strong>{" "}
              {betroffen === 1 ? "Datensatz" : "Datensätze"}
              {dateien > 0 && <> und <strong>{dateien}</strong> {dateien === 1 ? "Datei" : "Dateien"} von der Platte</>}
              {profilId
                ? <> im Profil <strong>{profile.find((p) => p.id === profilId)?.name || profilId}</strong>.</>
                : <> über alle Profile.</>}
              {vorschau?.haengende_zeilen ? (
                <> Dabei verlieren <strong>{vorschau.haengende_zeilen}</strong> Zeilen
                ihren Verweis; sie bleiben nutzbar, und Claude kann sie danach
                aufräumen.</>
              ) : null}
            </p>
          )}
        </div>

        <div className="flex flex-wrap items-end gap-3">
          <Field label="Bestätigung">
            <TextInput
              className="!w-56"
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
              placeholder="LOESCHEN"
            />
          </Field>
          <Button variant="danger" disabled={!bereit} onClick={ausfuehren}>
            <Trash2 size={15} />
            {dsgvo ? "Endgültig löschen" : "Bereiche leeren"}
          </Button>
        </div>
        <p className="text-xs text-muted">
          Gib <strong className="text-ink">LOESCHEN</strong> ein, um die Aktion
          freizugeben.
        </p>
      </div>
    </Card>
  );
}

// v1.7.0-beta.43 (#621): Komplett-Deinstallation aus der Gefahrenzone.
//
// v1.7.34 (#975, I11): Der Abschnitt versprach auf JEDER Plattform
// dasselbe — "Programmdateien, Registry-Eintrag, Desktop-Verknuepfung" —
// obwohl es davon nur unter Windows etwas gibt. Wer auf dem Mac
// DEINSTALLIEREN eintippte, bekam HTTP 400 und einen Repo-Pfad, den nur
// kennt, wer das Repo hat. Das ist die Sackgassen-Definition aus
// G23/#927: technisch korrekte Antwort, keine Antwort auf die Frage.
//
// Jetzt kommen die Listen vom Server (`/api/danger/uninstaller`) und
// nennen, was auf DIESEM Rechner passiert. Laesst sich kein Terminal
// oeffnen, erscheint der fertige Befehl zum Kopieren statt einer Absage.
function UninstallSection({ pushToast }) {
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const [info, setInfo] = useState(null);
  const [befehl, setBefehl] = useState("");
  const [befehlHinweis, setBefehlHinweis] = useState("");

  useEffect(() => {
    let aktiv = true;
    fetch("/api/danger/uninstaller")
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => { if (aktiv && d) setInfo(d); })
      .catch(() => {});
    return () => { aktiv = false; };
  }, []);

  async function launch() {
    setBusy(true);
    setBefehl("");
    try {
      const result = await postJson("/api/danger/launch-uninstaller", {
        confirm: "DEINSTALLIEREN",
      });
      if (result?.status === "befehl") {
        // Kein Terminal gefunden — ein Weg, den der Mensch selbst gehen
        // kann, ist immer noch besser als eine Fehlermeldung.
        setBefehl(result.befehl || "");
        // Der Hinweis kommt vom Server und sagt, WARUM der Weg nicht ging (kein Terminal, Fenster liess sich nicht oeffnen).
        setBefehlHinweis(result.hinweis || "Kein Terminal gefunden. Diesen Befehl in einem Terminal ausführen:");
        pushToast(result.hinweis || "Bitte den Befehl unten ausführen.", "amber");
      } else {
        pushToast(
          result?.hinweis || "Deinstaller gestartet — folge dem neuen Fenster",
          "success"
        );
        setConfirm("");
      }
    } catch (err) {
      pushToast(`Fehler: ${err.message}`, "danger");
    } finally {
      setBusy(false);
    }
  }

  const doppelklick = info?.doppelklick;

  return (
    <Card className="glass-banner glass-banner-danger rounded-2xl">
      <SectionHeading
        title="PBP komplett deinstallieren"
        description="Entfernt PBP von diesem Rechner. Im Deinstaller wirst du vor jedem Schritt gefragt — auch bevor Bewerbungsdaten gelöscht werden."
      />
      <div className="flex flex-col gap-4">
        {info?.entfernt?.length ? (
          <div className="rounded-xl border border-white/[0.06] p-3 text-[12px] text-muted">
            <strong className="text-ink/90">Was entfernt wird:</strong>
            <ul className="mt-1.5 ml-4 list-disc space-y-0.5">
              {info.entfernt.map((z) => <li key={z}>{z}</li>)}
            </ul>
          </div>
        ) : null}

        <div className="rounded-xl border border-amber/30 bg-amber/[0.05] p-3 text-[12px] text-amber">
          <strong className="text-amber">Was NICHT mit deinstalliert wird:</strong>
          <ul className="mt-1.5 ml-4 list-disc space-y-0.5">
            {(info?.bleibt || ["Claude Desktop", "Ollama"]).map((z) => <li key={z}>{z}</li>)}
          </ul>
        </div>

        <div className="flex items-center gap-3">
          <div className="glass-icon glass-icon-danger h-10 w-10 shrink-0">
            <Trash2 size={16} />
          </div>
          <p className="text-sm text-muted">
            Gib <strong className="text-ink">DEINSTALLIEREN</strong> ein, um die
            Komplett-Deinstallation zu starten. Es öffnet sich ein neues Fenster
            mit den Deinstaller-Fragen.
            {doppelklick ? (
              <> Alternativ: <strong className="text-ink">{doppelklick}</strong> im
              PBP-Ordner doppelklicken.</>
            ) : null}
          </p>
        </div>
        <div className="flex items-end gap-3">
          <Field label="Bestätigung">
            <TextInput
              className="!w-56"
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
              placeholder="DEINSTALLIEREN"
            />
          </Field>
          <Button
            variant="danger"
            disabled={confirm !== "DEINSTALLIEREN" || busy}
            onClick={launch}
          >
            <Trash2 size={15} />
            Deinstaller starten
          </Button>
        </div>

        {befehl ? (
          <div className="rounded-xl border border-amber/30 bg-amber/[0.05] p-3">
            <p className="text-[12px] text-amber">{befehlHinweis}</p>
            <code className="mt-1.5 block break-all rounded-lg bg-black/20 px-2 py-1.5 text-[12px] text-ink">
              {befehl}
            </code>
          </div>
        ) : null}
      </div>
    </Card>
  );
}
