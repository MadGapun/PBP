import { ChevronDown, ChevronLeft, ChevronRight, Copy, Download, FileText, Link2, LinkIcon, RotateCcw, Search, Sparkles, Trash2, Unlink, Upload, X } from "lucide-react";
import { useEffect, useEffectEvent, useRef, useState } from "react";

import { api, apiUrl, deleteRequest, postJson, putJson } from "@/api";
import { useApp } from "@/app-context";
import EmailListe from "@/components/EmailListe";
import MitClaude, { ClaudeSymbol } from "@/components/MitClaude";
import VideoVerweis from "@/components/VideoVerweis";
import WegLeiste from "@/components/WegLeiste";
import { analyzeUploadedDocuments, createFileSignature, uploadDocumentFile } from "@/document-upload";
import { ocrHinweise } from "@/lib/uploadHinweis";
import { dokumentLeiste } from "@/lib/wegleiste";
import { zuBewerbung } from "@/lib/wege";
import { extractDroppedFiles } from "@/file-drop";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  Field,
  LoadingPanel,
  Modal,
  PageHeader,
  SelectInput,
} from "@/components/ui";
import { cn, formatDate, formatDateTime } from "@/utils";

const DOC_TYPE_LABELS = {
  lebenslauf: "Lebenslauf",
  anschreiben: "Anschreiben",
  zeugnis: "Zeugnis",
  zertifikat: "Zertifikat",
  bescheinigung: "Bescheinigung",
  mail_eingang: "E-Mail (Eingang)",
  mail_ausgang: "E-Mail (Ausgang)",
  sonstiges: "Sonstiges",
};

function docTypeLabel(type) {
  return DOC_TYPE_LABELS[type] || type || "Sonstiges";
}

const EXTRACTION_STATUS = {
  nicht_extrahiert: { label: "Nicht analysiert", tone: "danger" },
  basis_analysiert: { label: "Basis", tone: "amber" },
  analysiert: { label: "Analysiert", tone: "sky" },
  analysiert_leer: { label: "Leer", tone: "neutral" },
  angewendet: { label: "Angewendet", tone: "success" },
  duplikat: { label: "Duplikat", tone: "neutral" },
};

function extractionBadge(status) {
  const s = EXTRACTION_STATUS[status] || EXTRACTION_STATUS.nicht_extrahiert;
  return s;
}

export default function DocumentsPage() {
  const { reloadKey, pushToast, navigateTo, copyPrompt, intent, clearIntent } = useApp();
  const [loading, setLoading] = useState(true);
  const [data, setData] = useState({ documents: [], total: 0, page: 1, pages: 1, doc_types: [], applications: [], unlinked_count: 0, unanalyzed_count: 0 });
  const [query, setQuery] = useState("");
  const [activeQuery, setActiveQuery] = useState("");
  const [docType, setDocType] = useState("");
  const [appFilter, setAppFilter] = useState("");
  const [unlinkedFilter, setUnlinkedFilter] = useState(false);
  const [extractionFilter, setExtractionFilter] = useState("");
  const [page, setPage] = useState(1);
  const [sort, setSort] = useState("created_at");
  const [order, setOrder] = useState("desc");
  const [expandedText, setExpandedText] = useState(null);
  const [linkModal, setLinkModal] = useState({ open: false, doc: null, value: "", search: "" });
  const [deleteConfirm, setDeleteConfirm] = useState(null); // doc.id to confirm
  const [expandedDoc, setExpandedDoc] = useState(null); // #390: expanded detail view
  const [templateChoice, setTemplateChoice] = useState({}); // #496: per-doc template override (docId -> templateKey)
  const [availableTemplates, setAvailableTemplates] = useState([]); // #496: loaded once on mount
  const [typen, setTypen] = useState([]);   // #1162: die Typen, auf die ein Dokument gestellt werden darf (mit Namen)
  const [typBusy, setTypBusy] = useState(""); // #1162: die Kennung des Dokuments, dessen Typ gerade gesetzt wird
  const [uploadType, setUploadType] = useState("sonstiges");
  const [appSearch, setAppSearch] = useState("");
  const [appDropdownOpen, setAppDropdownOpen] = useState(false);
  const appDropdownRef = useRef(null);
  const [dragActive, setDragActive] = useState(false);
  const [uploading, setUploading] = useState(false);
  const fileInputRef = useRef(null);
  const folderInputRef = useRef(null);
  const uploadedSignaturesRef = useRef(new Set());

  const loadData = useEffectEvent(async () => {
    try {
      const params = new URLSearchParams({ page: String(page), per_page: "25", sort, order });
      if (activeQuery) params.set("q", activeQuery);
      if (docType) params.set("doc_type", docType);
      if (appFilter) params.set("application_id", appFilter);
      if (unlinkedFilter) params.set("unlinked", "1");
      if (extractionFilter) params.set("extraction_status", extractionFilter);
      const result = await api(`/api/documents?${params}`);
      setData(result);
    } catch (error) {
      pushToast(`Dokumente konnten nicht geladen werden: ${error.message}`, "danger");
    } finally {
      setLoading(false);
    }
  });

  useEffect(() => {
    setLoading(true);
    loadData();
  }, [reloadKey, page, sort, order, activeQuery, docType, appFilter, unlinkedFilter, extractionFilter]);

  // #1177 (G88): ein Sprung mit Kennung (Treffer der Suche, „Zum Dokument“ aus der Firmen-Zeitleiste, Link `#dokumente/<id>`)
  // zeigt GENAU dieses Dokument aufgeklappt. Die Seite kennt nur Seiten zu 25 — deshalb holt der Server das Dokument per Kennung,
  // und die Liste zeigt danach seinen Namen (alle anderen Filter weg, sonst verbaergen sie es). Das Suchfeld ist der Weg zurueck.
  const [dokumentZiel, setDokumentZiel] = useState("");
  const [mailZiel, setMailZiel] = useState("");       // eine Mail, deren Fenster aufgehen soll (Treffer „E-Mail“ der Suche)
  // #1262: woher der Sprung kam — der Rückweg der Weg-Leiste (Dokument: nur für das angesprungene Dokument; Mail: für ihr Fenster)
  const [dokumentVon, setDokumentVon] = useState({ id: "", von: null });
  const [mailVon, setMailVon] = useState(null);
  useEffect(() => {
    if (intent?.page !== "dokumente") return;
    if (intent.mailId) {
      setMailZiel(String(intent.mailId));
      setMailVon(intent.von || null);
      clearIntent();
      return;
    }
    if (!intent.dokumentId) return;
    const id = String(intent.dokumentId);
    const von = intent.von || null;
    clearIntent();
    api(`/api/documents?doc_id=${encodeURIComponent(id)}&per_page=1`)
      .then((antwort) => {
        const doc = antwort?.documents?.[0];
        if (!doc) {
          pushToast("Dieses Dokument gibt es nicht mehr.", "amber");
          return;
        }
        setDocType("");
        setAppFilter("");
        setUnlinkedFilter(false);
        setExtractionFilter("");
        setQuery(doc.filename);
        setActiveQuery(doc.filename);
        setPage(1);
        setExpandedDoc(doc.id);
        setDokumentZiel(doc.id);
        setDokumentVon({ id: doc.id, von });
      })
      .catch(() => pushToast("Das Dokument konnte nicht geöffnet werden.", "danger"));
  }, [intent]);

  // … und scrollt es ins Bild, sobald die Liste mit dem Namen geladen ist
  useEffect(() => {
    if (loading || !dokumentZiel) return;
    const karte = document.getElementById(`dokument-${dokumentZiel}`);
    if (!karte) return;
    setDokumentZiel("");
    karte.scrollIntoView({ behavior: "smooth", block: "center" });
  }, [loading, dokumentZiel, data]);

  // #1162: die Typen mit ihren Namen kommen vom Server (eine Quelle fuer Auswahl, Werkzeug und Anzeige)
  useEffect(() => {
    api("/api/document-types")
      .then((r) => setTypen(r.typen || []))
      .catch(() => {});
  }, []);

  // #496: Load analysis templates once for the template dropdown
  useEffect(() => {
    api("/api/analysis-templates")
      .then((r) => setAvailableTemplates(r.templates || []))
      .catch(() => {});
  }, []);

  function handleSearch(e) {
    e.preventDefault();
    setPage(1);
    setActiveQuery(query);
  }

  function clearSearch() {
    setQuery("");
    setActiveQuery("");
    setPage(1);
  }

  function toggleSort(col) {
    if (sort === col) {
      setOrder((prev) => (prev === "desc" ? "asc" : "desc"));
    } else {
      setSort(col);
      setOrder("desc");
    }
    setPage(1);
  }

  async function saveLink() {
    if (!linkModal.doc) return;
    try {
      await putJson(`/api/document/${linkModal.doc.id}/link`, {
        application_id: linkModal.value || null,
      });
      pushToast("Verknüpfung aktualisiert", "success");
      setLinkModal({ open: false, doc: null, value: "" });
      loadData();
    } catch (error) {
      pushToast(`Fehler: ${error.message}`, "danger");
    }
  }

  // #1162: der Typ EINES Dokuments von Hand. Nur die Einordnung wechselt; die Verknuepfung mit der Bewerbung bleibt.
  function typName(typ) {
    return typen.find((t) => t.typ === typ)?.name || docTypeLabel(typ);
  }

  async function typAendern(doc, neuerTyp) {
    if (!neuerTyp || neuerTyp === doc.doc_type) return;
    setTypBusy(doc.id);
    try {
      await putJson(`/api/document/${doc.id}/doc-type`, { doc_type: neuerTyp });
      pushToast(`Typ geändert: ${typName(neuerTyp)}`, "success");
      await loadData();
    } catch (error) {
      pushToast(`Der Typ ließ sich nicht ändern: ${error.message}`, "danger");
    } finally {
      setTypBusy("");
    }
  }

  async function deleteDocument(docId) {
    try {
      await deleteRequest(`/api/document/${docId}`);
      pushToast("Dokument gelöscht", "success");
      setDeleteConfirm(null);
      loadData();
    } catch (error) {
      pushToast(`Löschen fehlgeschlagen: ${error.message}`, "danger");
    }
  }

  // #496: Prompt-Templates pro Dokumenttyp. Prompt wird serverseitig
  // gebaut (src/bewerbungs_assistent/document_analysis_prompts.py).
  async function reanalyzeDocument(docId, templateKey = null) {
    const chosen = templateKey || templateChoice[docId] || null;
    try {
      await postJson(`/api/document/${docId}/reanalyze`, {});
      try {
        const qs = chosen ? `?template=${encodeURIComponent(chosen)}` : "";
        const response = await api(`/api/document/${docId}/analysis-prompt${qs}`);
        if (response.available_templates && !availableTemplates.length) {
          setAvailableTemplates(response.available_templates);
        }
        await copyPrompt(response.prompt, {
          erfolg: `Analyse-Anleitung (${response.template_label}) kopiert — in Claude Desktop einfügen.`,
        });
      } catch {
        pushToast("Dokument vorgemerkt — die Analyse-Anleitung ließ sich nicht laden.", "success");
      }
      loadData();
    } catch (error) {
      pushToast(`Fehler: ${error.message}`, "danger");
    }
  }

  async function processFiles(files) {
    if (!files?.length) return;
    setUploading(true);
    let count = 0;
    const antworten = [];
    try {
      for (const file of files) {
        const sig = await createFileSignature(file);
        if (uploadedSignaturesRef.current.has(sig)) continue;
        uploadedSignaturesRef.current.add(sig);
        const antwort = await uploadDocumentFile(file, uploadType);
        antworten.push({ antwort, name: file.name });
        count++;
      }
      if (count > 0) {
        pushToast(`${count} Dokument${count > 1 ? "e" : ""} hochgeladen`, "success");
        loadData();
      }
      // #1170 U12: ein Scan ohne Text bekam bisher keinen Hinweis, dass es dafuer einen Weg gibt (Texterkennung).
      for (const hinweis of ocrHinweise(antworten)) {
        pushToast(hinweis.text, "amber", {
          duration: 14000,
          action: hinweis.aktion === "texterkennung"
            ? { label: "Texterkennung einrichten", onClick: () => navigateTo("einstellungen", { tab: "erweiterungen" }) }
            : undefined,
        });
      }
    } catch (error) {
      pushToast(`Upload-Fehler: ${error.message}`, "danger");
    } finally {
      setUploading(false);
    }
  }

  if (loading && data.documents.length === 0) return <LoadingPanel />;

  return (
    <div id="page-dokumente" className="page active">
      {/* beta.35: PageHeader entfaellt — Top-Bar zeigt Breadcrumb-Pfad */}
      <h1 className="sr-only">Dokumente</h1>
      <p className="text-xs text-muted mb-3">{data.total} Dokumente</p>
      {/* #1418 Stufe 3: noch keine eigene Folge, der Verweis führt zur Playlist */}
      <VideoVerweis thema="dokumente" zeile className="-mt-2 mb-3" />

      {/* Upload area */}
      <Card className="mb-4 rounded-xl">
        <div className="flex flex-wrap items-center gap-4">
          <div
            className={cn(
              "flex-1 min-w-[200px] rounded-xl border-2 border-dashed border-white/15 bg-white/[0.02] px-4 py-3 transition",
              dragActive && "border-sky/60 bg-sky/10 ring-2 ring-sky/35"
            )}
            onDragOver={(e) => { e.preventDefault(); setDragActive(true); }}
            onDragEnter={(e) => { e.preventDefault(); setDragActive(true); }}
            onDragLeave={(e) => { e.preventDefault(); if (e.currentTarget.contains(e.relatedTarget)) return; setDragActive(false); }}
            onDrop={async (e) => { e.preventDefault(); setDragActive(false); const files = await extractDroppedFiles(e.dataTransfer); await processFiles(files); }}
          >
            <div className="flex items-center gap-3">
              <Upload size={16} className="text-muted shrink-0" />
              <span className="text-sm text-muted">Dateien oder Ordner hier ablegen</span>
              <div className="flex items-center gap-2 ml-auto">
                <SelectInput
                  className="!h-8 !min-h-0 !w-auto !rounded-lg !border-white/5 !bg-white/[0.03] !pl-2 !pr-2 !py-0 !text-[12px] !text-muted"
                  value={uploadType}
                  onChange={(e) => setUploadType(e.target.value)}
                >
                  <option value="sonstiges">Auto / Sonstiges</option>
                  <option value="lebenslauf">Lebenslauf</option>
                  <option value="anschreiben">Anschreiben</option>
                  <option value="zeugnis">Zeugnis</option>
                  <option value="zertifikat">Zertifikat</option>
                </SelectInput>
                <Button type="button" size="sm" variant="secondary" disabled={uploading} onClick={() => fileInputRef.current?.click()}>
                  {uploading ? "Lade..." : "Dateien"}
                </Button>
                <Button type="button" size="sm" variant="ghost" disabled={uploading} onClick={() => folderInputRef.current?.click()}>
                  Ordner
                </Button>
              </div>
            </div>
          </div>
          <input ref={fileInputRef} className="hidden" type="file" multiple accept=".pdf,.doc,.docx,.txt,.md,.csv,.json,.xml,.rtf,.msg,.eml" onChange={async (e) => { await processFiles(e.target.files); e.target.value = ""; }} />
          <input ref={folderInputRef} className="hidden" type="file" multiple accept=".pdf,.doc,.docx,.txt,.md,.csv,.json,.xml,.rtf,.msg,.eml" webkitdirectory="" directory="" onChange={async (e) => { await processFiles(e.target.files); e.target.value = ""; }} />
        </div>
      </Card>

      {/* #537 v1.6.5: Analyse-Banner — sichtbar wenn nicht-analysierte Dokumente vorhanden.
          v1.7.0-beta.57 (#633): Wording-Polish.
          v1.7.0-beta.58 (#634): Default-Prompt erweitert auf "Dokumente verarbeiten" —
          deckt nicht nur CV/Profil, sondern auch Mail-Korrespondenz, Anhaenge,
          Termin-Bestaetigungen ab. Klassifizierungs-Prompt routet zum passenden Workflow. */}
      {data.unanalyzed_count > 0 && (
        <Card className="mb-4 rounded-xl border-violet-500/20 bg-violet-500/[0.06]">
          <div className="flex flex-wrap items-start gap-3 px-4 py-3">
            <Sparkles size={18} className="text-violet-400 shrink-0 mt-0.5" />
            <div className="flex-1 min-w-[240px]">
              <div className="text-sm font-medium text-ink">
                {data.unanalyzed_count} Dokument{data.unanalyzed_count !== 1 ? "e" : ""} können verarbeitet werden
              </div>
              <div className="text-xs text-muted mt-1 leading-snug">
                Claude klassifiziert jedes hochgeladene Dokument und macht das Passende:
                <strong className="text-ink"> Profil-Daten</strong> aus CVs/Zeugnissen,
                <strong className="text-ink"> Status-Updates</strong> bei Absagen/Einladungen/Angeboten,
                <strong className="text-ink"> Anhang-Verknüpfung</strong> bei firmenspezifischen Anschreiben,
                <strong className="text-ink"> Termin-Anlage</strong> bei Interview-Bestätigungen.
              </div>
              <details className="mt-2 text-xs text-muted">
                <summary className="cursor-pointer text-muted hover:text-ink">
                  So gehts (3 Schritte)
                </summary>
                <ol className="mt-1.5 ml-4 list-decimal space-y-0.5">
                  <li>Button rechts klicken — der Verarbeitungs-Prompt landet in der Zwischenablage</li>
                  <li>Wechsle zu Claude Desktop und füge den Prompt mit <kbd className="px-1 rounded bg-shell/60">Strg+V</kbd> ein</li>
                  <li>Claude klassifiziert die Dokumente und fragt vor jeder Aktion um Bestätigung</li>
                </ol>
                <p className="mt-1.5 text-muted">
                  Nur Profil-Daten? Dann nimm im Profil-Tab „Profil ergänzen mit Claude“.
                </p>
              </details>
            </div>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              // v1.7.120: `copyPrompt` meldet selbst, ob kopiert wurde. Der
              // eigene Toast hier sagte "kopiert" auch dann, wenn die
              // Anleitung gar nicht geladen werden konnte — drei Meldungen
              // uebereinander, zwei davon falsch.
              onClick={() => copyPrompt("/dokumente_verarbeiten")}
            >
              <MitClaude size={14}>Dokumente verarbeiten</MitClaude>
            </Button>
          </div>
        </Card>
      )}

      {/* Search + Filters (#366) */}
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <form onSubmit={handleSearch} className="flex flex-1 items-center gap-2 min-w-[200px] max-w-md">
          <div className="relative flex-1">
            <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Dateiname oder Inhalt suchen..."
              className="w-full rounded-xl border border-white/8 bg-white/[0.03] py-2 pl-9 pr-8 text-sm text-ink placeholder:text-muted focus:border-sky/30 focus:outline-none"
            />
            {activeQuery && (
              <button aria-label="Suche leeren"
                type="button"
                onClick={clearSearch}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-muted hover:text-ink"
              >
                <X size={14} />
              </button>
            )}
          </div>
          <button
            type="submit"
            className="rounded-xl bg-sky/15 px-3 py-2 text-xs font-medium text-sky hover:bg-sky/25 transition-colors"
          >
            Suchen
          </button>
        </form>

        <SelectInput
          className="!h-9 !min-h-0 !w-auto !rounded-xl !border-white/5 !bg-white/[0.03] !pl-3 !pr-3 !py-0 !text-[13px] !text-muted"
          value={docType}
          onChange={(e) => { setDocType(e.target.value); setPage(1); }}
        >
          <option value="">Alle Typen</option>
          {data.doc_types.map((t) => (
            <option key={t} value={t}>{typName(t)}</option>
          ))}
        </SelectInput>

        {/* Application filter — searchable (#366) */}
        {data.applications?.length > 0 && (
          <div className="relative" ref={appDropdownRef}>
            <input
              type="text"
              value={appSearch}
              onChange={(e) => { setAppSearch(e.target.value); setAppDropdownOpen(true); }}
              onFocus={() => setAppDropdownOpen(true)}
              onBlur={() => setTimeout(() => setAppDropdownOpen(false), 200)}
              placeholder={appFilter ? (data.applications.find((a) => a.id === appFilter)?.company || "Bewerbung") : "Bewerbung filtern..."}
              className="h-9 w-[14rem] rounded-xl border border-white/5 bg-white/[0.03] px-3 text-[13px] text-muted placeholder:text-muted focus:border-sky/30 focus:outline-none"
            />
            {appFilter && (
              <button aria-label="Filter Bewerbung entfernen" type="button" onClick={() => { setAppFilter(""); setAppSearch(""); setPage(1); }} className="absolute right-2 top-1/2 -translate-y-1/2 text-muted hover:text-ink">
                <X size={12} />
              </button>
            )}
            {appDropdownOpen && (() => {
              const q = appSearch.toLowerCase();
              const filtered = data.applications.filter((a) =>
                !q || (a.company || "").toLowerCase().includes(q) || (a.title || "").toLowerCase().includes(q)
              );
              if (filtered.length === 0) return null;
              return (
                <div className="absolute left-0 top-full z-50 mt-1 max-h-48 w-[18rem] overflow-y-auto rounded-xl border border-white/10 bg-panel/95 shadow-2xl backdrop-blur-2xl">
                  <button type="button" className="flex w-full px-3 py-1.5 text-[12px] text-muted hover:bg-white/[0.06]" onMouseDown={() => { setAppFilter(""); setAppSearch(""); setPage(1); setAppDropdownOpen(false); }}>
                    Alle Bewerbungen
                  </button>
                  {filtered.map((a) => (
                    <button key={a.id} type="button" className={cn("flex w-full px-3 py-1.5 text-[12px] text-left transition-colors hover:bg-white/[0.06]", appFilter === a.id ? "text-sky" : "text-muted")} onMouseDown={() => { setAppFilter(a.id); setAppSearch(""); setUnlinkedFilter(false); setPage(1); setAppDropdownOpen(false); }}>
                      {a.company}{a.title ? ` — ${a.title}` : ""}
                    </button>
                  ))}
                </div>
              );
            })()}
          </div>
        )}

        {/* Unlinked quick filter (#366) */}
        {data.unlinked_count > 0 && (
          <button
            type="button"
            onClick={() => { setUnlinkedFilter(!unlinkedFilter); setAppFilter(""); setPage(1); }}
            className={`flex items-center gap-1.5 rounded-xl px-3 py-1.5 text-xs font-medium transition-colors ${
              unlinkedFilter
                ? "bg-amber/15 text-amber"
                : "text-muted hover:text-ink hover:bg-white/[0.04]"
            }`}
          >
            <Unlink size={12} />
            Nicht verknüpft ({data.unlinked_count})
          </button>
        )}

        {/* Unanalyzed quick filter (#369) */}
        {data.unanalyzed_count > 0 && (
          <button
            type="button"
            onClick={() => {
              const next = extractionFilter ? "" : "nicht_extrahiert";
              setExtractionFilter(next);
              setPage(1);
            }}
            className={`flex items-center gap-1.5 rounded-xl px-3 py-1.5 text-xs font-medium transition-colors ${
              extractionFilter
                ? "bg-violet-500/15 text-violet-400"
                : "text-muted hover:text-ink hover:bg-white/[0.04]"
            }`}
          >
            <Sparkles size={12} />
            Nicht analysiert ({data.unanalyzed_count})
          </button>
        )}

        {/* Sort toggles */}
        <div className="flex items-center gap-1">
          {[
            { col: "created_at", label: "Datum" },
            { col: "filename", label: "Name" },
            { col: "doc_type", label: "Typ" },
          ].map((s) => (
            <button
              key={s.col}
              type="button"
              onClick={() => toggleSort(s.col)}
              className={`rounded-lg px-2.5 py-1 text-xs font-medium transition-colors ${
                sort === s.col
                  ? "bg-sky/15 text-sky"
                  : "text-muted hover:text-ink hover:bg-white/[0.04]"
              }`}
            >
              {s.label}
              {sort === s.col && (order === "desc" ? " ↓" : " ↑")}
            </button>
          ))}
        </div>
      </div>

      {data.documents.length === 0 ? (
        <EmptyState
          title="Keine Dokumente"
          description={activeQuery || docType || appFilter || unlinkedFilter || extractionFilter
            ? "Keine Dokumente für diese Suche/Filter gefunden."
            : "Noch keine Dokumente vorhanden. Dokumente werden beim Upload und E-Mail-Import automatisch erfasst."
          }
        />
      ) : (
        <>
          <div className="grid gap-2">
            {data.documents.map((doc) => {
              const isTextExpanded = expandedText === doc.id;
              const isExpanded = expandedDoc === doc.id;
              return (
                <Card
                  key={doc.id}
                  id={`dokument-${doc.id}`}
                  className={cn("rounded-xl cursor-pointer transition-colors", isExpanded ? "ring-1 ring-sky/20" : "hover:bg-white/[0.02]")}
                  onClick={() => setExpandedDoc(isExpanded ? null : doc.id)}
                >
                  <div className="flex items-start gap-3">
                    <div className="mt-0.5 flex h-9 w-9 items-center justify-center rounded-lg bg-sky/10 shrink-0">
                      <FileText size={18} className="text-sky" />
                    </div>
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-2 flex-wrap">
                        <h3 className="font-medium text-ink truncate">{doc.filename}</h3>
                        <Badge tone="neutral">{typName(doc.doc_type)}</Badge>
                        {(() => {
                          const eb = extractionBadge(doc.extraction_status);
                          return <Badge tone={eb.tone}>{eb.label}</Badge>;
                        })()}
                      </div>
                      {/* Application cross-reference — clickable (#366) */}
                      {(doc.app_company || doc.app_title) ? (
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            const z = zuBewerbung(doc.linked_application_id);
                            if (z) navigateTo(z.seite, { ...z.intent, von: { seite: "dokumente", intent: { dokumentId: doc.id }, label: `Dokument: ${doc.filename}` } });
                          }}
                          className="mt-0.5 flex items-center gap-1 text-sm text-sky hover:text-sky transition-colors"
                        >
                          <Link2 size={11} />
                          <span className="truncate">
                            {doc.app_company}{doc.app_title ? ` — ${doc.app_title}` : ""}
                          </span>
                          {doc.app_status && (
                            <Badge tone={doc.app_status === "abgelehnt" ? "danger" : doc.app_status === "interview" ? "amber" : "neutral"} className="ml-1">
                              {doc.app_status}
                            </Badge>
                          )}
                        </button>
                      ) : (
                        <p className="mt-0.5 text-xs text-muted">Nicht verknüpft</p>
                      )}
                      {/* Expandable text preview (#366) */}
                      {doc.extracted_text && (
                        <button
                          type="button"
                          className="mt-1 text-left text-xs text-muted hover:text-muted transition-colors w-full"
                          onClick={() => setExpandedText(isTextExpanded ? null : doc.id)}
                        >
                          {isTextExpanded
                            ? doc.extracted_text.slice(0, 500)
                            : doc.extracted_text.slice(0, 150)}
                          {doc.extracted_text.length > (isTextExpanded ? 500 : 150) && "…"}
                          {doc.extracted_text.length > 150 && (
                            <span className="ml-1 text-sky">{isTextExpanded ? "weniger" : "mehr"}</span>
                          )}
                        </button>
                      )}
                      <div className="mt-1 text-xs text-muted">
                        {doc.created_at && formatDate(doc.created_at)}
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-1" onClick={(e) => e.stopPropagation()}>
                      {/* Reanalyze button (#369) — for already-analyzed docs: reset to re-analyze */}
                      {/* #391: Also show for basis_analysiert with Sparkles icon to indicate full analysis needed */}
                      {doc.extraction_status === "basis_analysiert" ? (
                        <button
                          type="button"
                          onClick={() => reanalyzeDocument(doc.id)}
                          className="rounded-lg p-1.5 text-amber hover:text-amber transition-colors"
                          title="Vollanalyse mit Claude (bisher nur Basis)"
                          aria-label="Vollanalyse mit Claude"
                        >
                          <ClaudeSymbol size={14} data-claude-symbol />
                        </button>
                      ) : doc.extraction_status && !["nicht_extrahiert", ""].includes(doc.extraction_status) ? (
                        <button
                          type="button"
                          onClick={() => reanalyzeDocument(doc.id)}
                          className="rounded-lg p-1.5 text-muted hover:text-violet-400 transition-colors"
                          title="Erneut analysieren mit Claude"
                          aria-label="Erneut analysieren mit Claude"
                        >
                          <ClaudeSymbol size={14} data-claude-symbol />
                        </button>
                      ) : null}
                      {/* Link/Unlink button (#366) */}
                      <button aria-label="Verknüpfung ändern"
                        type="button"
                        onClick={() => setLinkModal({
                          open: true,
                          doc,
                          value: doc.linked_application_id || "",
                        })}
                        className="rounded-lg p-1.5 text-muted hover:text-sky transition-colors"
                        title="Verknüpfung ändern"
                      >
                        <LinkIcon size={14} />
                      </button>
                      {/* #403: Copy communication ID */}
                      <button aria-label={`Kommunikations-ID kopieren (${doc.id.slice(0, 8)})`}
                        type="button"
                        onClick={() => {
                          const shortId = doc.id.slice(0, 8);
                          navigator.clipboard.writeText(shortId);
                          pushToast(`ID ${shortId} kopiert`, "success");
                        }}
                        className="rounded-lg p-1.5 text-muted hover:text-amber transition-colors"
                        title={`Kommunikations-ID kopieren (${doc.id.slice(0, 8)})`}
                      >
                        <Copy size={14} />
                      </button>
                      <a
                        href={apiUrl(`/api/documents/${doc.id}/download`)}
                        className="shrink-0 rounded-lg p-1.5 text-muted hover:text-teal transition-colors"
                        title="Herunterladen"
                      >
                        <Download size={14} />
                      </a>
                      {deleteConfirm === doc.id ? (
                        <div className="flex items-center gap-1">
                          <button
                            type="button"
                            onClick={() => deleteDocument(doc.id)}
                            className="rounded-lg px-2 py-1 text-xs font-medium bg-red-500/15 text-red-400 hover:bg-red-500/25 transition-colors"
                          >
                            Ja
                          </button>
                          <button
                            type="button"
                            onClick={() => setDeleteConfirm(null)}
                            className="rounded-lg px-2 py-1 text-xs text-muted hover:text-ink transition-colors"
                          >
                            Nein
                          </button>
                        </div>
                      ) : (
                        <button
                          type="button"
                          onClick={() => setDeleteConfirm(doc.id)}
                          className="shrink-0 rounded-lg p-1.5 text-muted hover:text-red-400 transition-colors"
                          title="Löschen"
                        >
                          <Trash2 size={14} />
                        </button>
                      )}
                    </div>
                  </div>
                  {/* #390: Expanded document detail view */}
                  {isExpanded && (
                    <div className="mt-3 border-t border-white/[0.06] pt-3" onClick={(e) => e.stopPropagation()}>
                      {/* #1262: dieselbe Weg-Leiste wie bei Stelle und Bewerbung — ein Klick zur Bewerbung, zur Stelle, zur Firma;
                          der Rückweg führt dorthin, woher man kam (sonst klappt er die Ansicht zu). */}
                      <WegLeiste
                        className="-mx-1 mb-3 rounded-xl border"
                        leiste={dokumentLeiste({
                          bewerbungId: doc.linked_application_id || "",
                          bewerbungLabel: doc.app_title ? `Bewerbung: ${doc.app_title}` : "",
                          jobHash: doc.app_job_hash || "",
                          firma: doc.app_company || "",
                          analyseStatus: doc.extraction_status || "",
                        })}
                        selbst={{ seite: "dokumente", intent: { dokumentId: doc.id }, label: `Dokument: ${doc.filename}` }}
                        von={dokumentVon.id === doc.id ? dokumentVon.von : null}
                        onZurueck={() => setExpandedDoc(null)}
                        onAktion={(aktion) => {
                          if (aktion === "zuordnen") setLinkModal({ open: true, doc, value: doc.linked_application_id || "" });
                          else if (aktion === "analysieren") reanalyzeDocument(doc.id);
                          else if (aktion === "herunterladen") window.open(apiUrl(`/api/documents/${doc.id}/download`), "_blank");
                        }}
                      />
                      <div className="grid gap-3 sm:grid-cols-2">
                        <div className="text-xs text-muted space-y-1">
                          <p><span className="text-muted">ID:</span> {doc.id.slice(0, 8)}</p>
                          <div data-doc-typ>
                            <label className="flex flex-wrap items-center gap-2">
                              <span className="text-muted">Typ:</span>
                              <SelectInput
                                aria-label="Typ ändern"
                                className="!h-8 !min-h-0 !w-auto !rounded-lg !border-white/10 !bg-white/[0.03] !pl-2 !pr-2 !py-0 !text-xs !text-ink"
                                value={doc.doc_type || "sonstiges"}
                                disabled={typBusy === doc.id}
                                onChange={(e) => typAendern(doc, e.target.value)}
                                data-doc-typ-select
                              >
                                {typen.length === 0 || !typen.some((t) => t.typ === doc.doc_type) ? (
                                  <option value={doc.doc_type || "sonstiges"}>{typName(doc.doc_type || "sonstiges")}</option>
                                ) : null}
                                {typen.map((t) => (
                                  <option key={t.typ} value={t.typ}>{t.name}</option>
                                ))}
                              </SelectInput>
                            </label>
                            <p className="mt-1 text-xs text-muted">
                              Falsch eingeordnet? Die Verknüpfung mit Bewerbungen bleibt, nur die Einordnung wechselt.
                            </p>
                          </div>
                          <p><span className="text-muted">Erstellt:</span> {doc.created_at ? formatDateTime(doc.created_at) : "k.A."}</p>
                          <p><span className="text-muted">Status:</span> {extractionBadge(doc.extraction_status).label}</p>
                          {doc.app_company && <p><span className="text-muted">Bewerbung:</span> {doc.app_company}{doc.app_title ? ` — ${doc.app_title}` : ""}</p>}
                        </div>
                        <div className="flex flex-col gap-2 items-start sm:items-end">
                          {availableTemplates.length > 0 && (
                            <SelectInput
                              className="!h-8 !min-h-0 !w-auto !rounded-lg !border-white/10 !bg-white/[0.03] !pl-2 !pr-2 !py-0 !text-xs !text-muted"
                              value={templateChoice[doc.id] || ""}
                              onChange={(e) => setTemplateChoice((prev) => ({ ...prev, [doc.id]: e.target.value }))}
                              title="Analyse-Template"
                            >
                              <option value="">Auto (nach Dokumenttyp)</option>
                              {availableTemplates.map((t) => (
                                <option key={t.key} value={t.key}>{t.label}</option>
                              ))}
                            </SelectInput>
                          )}
                          <Button
                            size="sm"
                            onClick={() => reanalyzeDocument(doc.id)}
                          >
                            <MitClaude size={13}>
                              {doc.extraction_status === "basis_analysiert"
                                ? "Vollanalyse"
                                : doc.extraction_status && !["nicht_extrahiert", ""].includes(doc.extraction_status)
                                  ? "Erneut analysieren"
                                  : "Analysieren"}
                            </MitClaude>
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() => window.open(apiUrl(`/api/documents/${doc.id}/download`), "_blank")}
                          >
                            <Download size={13} />
                            Herunterladen
                          </Button>
                        </div>
                      </div>
                      {doc.extracted_text && (
                        <div className="mt-3 rounded-lg bg-white/[0.02] border border-white/[0.04] p-3 max-h-48 overflow-y-auto">
                          <p className="text-xs text-muted whitespace-pre-wrap">{doc.extracted_text.slice(0, 2000)}</p>
                        </div>
                      )}
                    </div>
                  )}
                </Card>
              );
            })}
          </div>

          {/* Pagination */}
          {data.pages > 1 && (
            <div className="mt-4 flex items-center justify-center gap-2">
              <button aria-label="Vorherige Seite"
                type="button"
                disabled={data.page <= 1}
                onClick={() => setPage((p) => p - 1)}
                className="rounded-lg p-1.5 text-muted hover:text-ink disabled:opacity-30 transition-colors"
              >
                <ChevronLeft size={16} />
              </button>
              <span className="text-xs text-muted">
                Seite {data.page} von {data.pages} ({data.total} Dokumente)
              </span>
              <button aria-label="Nächste Seite"
                type="button"
                disabled={data.page >= data.pages}
                onClick={() => setPage((p) => p + 1)}
                className="rounded-lg p-1.5 text-muted hover:text-ink disabled:opacity-30 transition-colors"
              >
                <ChevronRight size={16} />
              </button>
            </div>
          )}
        </>
      )}

      {/* Link-Document Modal (#366) */}
      <Modal
        open={linkModal.open}
        title="Dokument verknüpfen"
        description={linkModal.doc ? `${linkModal.doc.filename}` : ""}
        onClose={() => setLinkModal({ open: false, doc: null, value: "", search: "" })}
        footer={
          <div className="flex justify-end gap-3">
            <Button variant="ghost" onClick={() => setLinkModal({ open: false, doc: null, value: "", search: "" })}>
              Abbrechen
            </Button>
            <Button onClick={saveLink}>
              Speichern
            </Button>
          </div>
        }
      >
        <div className="space-y-2">
          <input
            type="text"
            value={linkModal.search}
            onChange={(e) => setLinkModal((cur) => ({ ...cur, search: e.target.value }))}
            placeholder="Bewerbung suchen..."
            className="w-full rounded-xl border border-white/8 bg-white/[0.03] py-2 px-3 text-sm text-ink placeholder:text-muted focus:border-sky/30 focus:outline-none"
          />
          <div className="max-h-48 overflow-y-auto rounded-xl border border-white/[0.05]">
            <button
              type="button"
              className={cn("flex w-full px-3 py-2 text-sm transition-colors hover:bg-white/[0.06]", !linkModal.value ? "text-sky font-medium" : "text-muted")}
              onClick={() => setLinkModal((cur) => ({ ...cur, value: "" }))}
            >
              Nicht verknüpft
            </button>
            {(data.applications || [])
              .filter((a) => {
                const q = (linkModal.search || "").toLowerCase();
                return !q || (a.company || "").toLowerCase().includes(q) || (a.title || "").toLowerCase().includes(q);
              })
              .map((a) => (
                <button
                  key={a.id}
                  type="button"
                  className={cn("flex w-full px-3 py-2 text-sm text-left transition-colors hover:bg-white/[0.06]", linkModal.value === a.id ? "text-sky font-medium" : "text-muted")}
                  onClick={() => setLinkModal((cur) => ({ ...cur, value: a.id }))}
                >
                  {a.company}{a.title ? ` — ${a.title}` : ""}
                </button>
              ))
            }
          </div>
        </div>
      </Modal>
      {/* v1.7.35 (#985): zugezogen vom Dashboard. Nutzerhinweis vom
          07.09.2026 — "E-Mails gehoert eher in den Bereich Docs". Eine
          importierte Mail IST ein Dokument; hier sucht man danach. */}
      <div className="mt-5">
        <EmailListe pushToast={pushToast} applications={data.applications || []} oeffnen={mailZiel} oeffnenVon={mailVon} beiGeoeffnet={() => setMailZiel("")} />
      </div>
    </div>
  );
}
