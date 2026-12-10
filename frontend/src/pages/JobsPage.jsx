import { oeffneAdresse, sichereAdresse } from "@/lib/webAdresse";
import { Ban, BriefcaseBusiness, Check, ClipboardCopy, Download, EyeOff, ExternalLink, Filter, Minus, Pencil, Pin, PinOff, Plus, RotateCcw, Search, SlidersHorizontal, Target, ThumbsDown, ThumbsUp, X } from "lucide-react";
import { Fragment, startTransition, useCallback, useEffect, useEffectEvent, useMemo, useRef, useState } from "react";

import { api, deleteRequest, optionalApi, postJson, putJson } from "@/api";
import { useApp } from "@/app-context";
import AlteNotizenSammel from "@/components/AlteNotizenSammel";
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
import { cn, formatCurrency, formatDateTime, readinessTone, textExcerpt } from "@/utils";
import { jobLinkInfo } from "@/lib/jobLink";
import { kurzmarke as datenguetMarke } from "@/lib/datenguete";
import AdaptiveHintBanner from "@/components/AdaptiveHintBanner";
import BrowserHandoffKarte from "@/components/BrowserHandoffKarte";
import SchrittLeiste from "@/components/SchrittLeiste";
import { anschlussNachSichten } from "@/lib/schrittLeiste";
import StellenHinweise from "@/components/StellenHinweise";
import ZuerstProfil, { ZUERST_PROFIL_STATUS } from "@/components/ZuerstProfil";
import OnboardingHintBanner from "@/components/OnboardingHintBanner";
import VideoVerweis from "@/components/VideoVerweis";
import { buildAnnualSalaryMetrics, gehaltsKacheln, grundlagenText } from "@/lib/gehaltsKennzahl";
import { stellenDaten } from "@/lib/stellenDaten";
import { SCORE_BEDEUTUNG, punkteText, scoreText, scoreWert } from "@/lib/score";
import { volltextText } from "@/lib/jobsucheHinweis";
import {
  SPEICHER_SCHLUESSEL,
  filterAusSpeicher,
  filterAusVoreinstellung,
  filterFuerSpeicher,
  filterFuerVoreinstellung,
  istSchwellenTrenner,
  mehrereFilter,
  minScoreGesetzt,
  minScoreParameter,
  mitZahlen,
  naechsteNachAussortieren,
  schwellenTrennerText,
  sprachFilterText,
  voreinstellungGilt,
  wiederEinsetzen,
} from "@/lib/stellenFilter";
import { AnsichtAuswahl, SprachFilter, SpracheMarke } from "@/components/StellenFilterAuswahl";
import {
  FACH as DAUMEN_FACH, RAHMEN as DAUMEN_RAHMEN,
  etikett as daumenEtikett, maximumText as fachMaximumText,
  symbol as daumenSymbol, titel as daumenTitel, ton as daumenTon,
} from "@/lib/daumen";
import { detailbewertungKnopf, detailbewertungPrompt } from "@/lib/detailbewertung";
import { REMOTE_TEXT, hauptAktion, kartenFakten as faktenZeile, kartenGrund, kartenSatz } from "@/lib/stellenKarte";
import MitClaude from "@/components/MitClaude";
import { grundText, klartext, quelleText } from "@/lib/anzeige";
import { nichtBelegt } from "@/lib/herkunft";
import { BEWERBUNG_ANLEGEN, BEWERBUNG_FELDER, BEWORBEN_AM_LABEL, VORGABE_STATUS, angelegtMeldung, bewerbungNutzlast, datumRueckfrage, dublettenHinweis, heuteIso } from "@/lib/bewerbungFormular";
import { bestaetigen } from "@/lib/bestaetigung";
import { zuBewerbung } from "@/lib/wege";
import WegLeiste from "@/components/WegLeiste";
import ListenUebersicht from "@/components/ListenUebersicht";
import StellenNotizen from "@/components/StellenNotizen";
import AussortierBefund from "@/components/AussortierBefund";
import { mitHerkunft, stelleLeiste } from "@/lib/wegleiste";
import { suchStandText } from "@/lib/dashboardRegeln";
import {
  ANSTELLUNGSFORM_TEXT, REMOTE_STUFE_TEXT, UMFANG_AUSWAHL_TEXT, UMFANG_TEXT, anstellungsformMarke, entfernungText, firmaText,
  gehaltText, stelleSpeichernNutzlast, umfangText,
} from "@/lib/stellenAngaben";

// #1301: die Anstellungsform steht als farbiges Abzeichen auf der Karte,
// deshalb nicht noch einmal in der Faktenzeile.
function kartenFakten(job) {
  return faktenZeile(job, {
    entfernung: entfernungText(job),
    umfang: umfangText(job),
  });
}

/**
 * Ein Daumen mit Richtung UND Farbe (#1052).
 *
 * Zwei Kanaele in einem Abzeichen: das Symbol zeigt die Richtung, der
 * Ton sagt, wie belegt sie ist. Ein grauer Daumen nach unten heisst
 * "sieht schlecht aus, aber ungeprueft" — beides zusammenzuziehen
 * haette "ungeprueft" wieder wie "passt nicht" aussehen lassen (#989).
 *
 * Gerechnet wird hier nichts; die Zuordnung steht in `lib/daumen.js`
 * und ist dort mit eigenem CI-Schritt geprueft.
 */
// v1.7.143 (#1126): "Schon beworben?" - die Antwort rechnet der Server
// (services/bewerbungs_hinweis.py) und liefert sie mit der Stelle; hier wird
// nur gezeigt. Ein zweiter Rechenweg im Browser waere #963. Laeuft die
// Bewerbung noch, faellt der Hinweis auf (amber): dort geht es darum, nicht
// ein zweites Mal zu bewerben. Der naechste Schritt steht direkt daneben.
// #1444 Wunsch 3: dasselbe Projekt bei anderen Vermittlern. Der Server rechnet die Gruppe
// (services/projekt_gruppen.py, dieselbe Regel wie der Bewerbungs-Abgleich); hier nur zeigen und
// zur anderen Fassung springen, damit der Mensch einmal waehlt und die Bedingungen vergleicht.
const PROJEKT_GRUPPE_SICHTBAR = 3;
function ProjektGruppeHinweis({ job, navigateTo, onOeffnen = null }) {
  const g = job?.projekt_gruppe;
  if (!g?.stellen?.length) return null;
  if (onOeffnen) {
    // Auf der Karte ein Abzeichen in der Kopfzeile (die Karte bleibt im ersten Bildschirm, #1171);
    // die Spruenge zu den anderen Fassungen stehen in den Details.
    return (
      <button
        type="button"
        data-projekt-gruppe-marke
        title={g.text}
        className="rounded-full outline-none focus-visible:ring-2 focus-visible:ring-sky/50"
        onClick={(e) => { e.stopPropagation(); onOeffnen(); }}
      >
        <Badge tone="sky">Dasselbe Projekt: {g.stellen.length} weitere</Badge>
      </button>
    );
  }
  // Eine Zeile: drei Fassungen als Sprung, der Rest als Zahl; der ganze Satz steht im Titel.
  const rest = g.stellen.length - PROJEKT_GRUPPE_SICHTBAR;
  return (
    <div
      data-projekt-gruppe
      title={g.text}
      className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-sky/25 bg-sky/[0.06] px-3 py-1.5 text-[13px] text-sky"
    >
      <span className="font-medium" data-projekt-gruppe-text>{g.kurz || g.text}</span>
      {g.stellen.slice(0, PROJEKT_GRUPPE_SICHTBAR).map((s) => (
        <button
          key={s.hash}
          type="button"
          data-projekt-gruppe-stelle={s.hash}
          className="underline-offset-2 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-sky/50"
          onClick={(e) => { e.stopPropagation(); navigateTo("stellen", { focus: "job", jobHash: s.hash }); }}
        >
          {s.firma || s.titel}{REMOTE_TEXT[s.remote_level] ? ` (${REMOTE_TEXT[s.remote_level]})` : ""}
        </button>
      ))}
      {rest > 0 ? <span className="text-muted" data-projekt-gruppe-rest>+{rest}</span> : null}
    </div>
  );
}

function SchonBeworbenHinweis({ job, navigateTo, ausfuehrlich = false }) {
  const d = job?.repost_details;
  if (!d) return null;
  const laeuft = Boolean(d.laeuft);
  return (
    <div
      data-schon-beworben
      data-laeuft={laeuft ? "ja" : "nein"}
      className={cn(
        "flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border px-3 py-2 text-[13px]",
        laeuft ? "border-amber/30 bg-amber/[0.07] text-amber" : "border-white/10 bg-white/[0.03] text-muted"
      )}
    >
      <span className="font-medium" data-schon-beworben-text>{d.kurz || job.repost_warnung}</span>
      {d.bewerbung_id_voll ? (
        <button
          type="button"
          className="text-sky underline-offset-2 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-sky/50"
          onClick={(e) => { e.stopPropagation(); navigateTo("bewerbungen", { applicationId: d.bewerbung_id_voll, focus: "timeline" }); }}
        >
          Zur Bewerbung
        </button>
      ) : null}
      {ausfuehrlich && job.repost_warnung ? (
        <p className="basis-full text-[12px] text-muted" data-schon-beworben-satz>{job.repost_warnung}</p>
      ) : null}
    </div>
  );
}

function DaumenAbzeichen({ marke, art }) {
  if (!marke) return null;
  const richtung = daumenSymbol(marke);
  const Icon = richtung === "hoch" ? ThumbsUp : richtung === "runter" ? ThumbsDown : Minus;
  return (
    <Badge tone={daumenTon(marke)}>
      <span className="inline-flex items-center gap-1" title={daumenTitel(marke, art)}>
        <Icon size={12} className="inline -mt-0.5" />
        {daumenEtikett(marke, art)}
      </span>
    </Badge>
  );
}

// G62 (#1087 C2): ein Menue statt Kennung und Quellenschluessel als
// Abzeichen. Beides braucht man, um Claude auf GENAU diese Stelle zu
// zeigen — auf der Karte war es Rauschen.
function FuerClaudeMenue({ job, pushToast }) {
  const [offen, setOffen] = useState(false);
  const huelle = useRef(null);
  // #1113: schliesst per Klick daneben und per Escape, nicht nur ueber
  // den eigenen Knopf.
  useEffect(() => {
    if (!offen) return undefined;
    function klick(event) {
      if (huelle.current && !huelle.current.contains(event.target)) setOffen(false);
    }
    function taste(event) {
      if (event.key === "Escape") setOffen(false);
    }
    document.addEventListener("mousedown", klick);
    document.addEventListener("keydown", taste);
    return () => {
      document.removeEventListener("mousedown", klick);
      document.removeEventListener("keydown", taste);
    };
  }, [offen]);
  async function kopieren(text, meldung) {
    setOffen(false);
    try {
      await navigator.clipboard.writeText(text);
      pushToast(meldung, "success", { duration: 2500 });
    } catch {
      pushToast(`Kopieren hat nicht geklappt. Kennung zum Abschreiben: ${text}`, "amber", { duration: 10000 });
    }
  }
  const kennung = String(job.hash || "");
  return (
    <span className="relative" ref={huelle} data-menue-offen={offen ? "" : undefined}>
      <button
        type="button"
        data-fuer-claude
        aria-label="Für Claude kopieren"
        aria-expanded={offen}
        title="Für Claude kopieren"
        className="rounded-lg p-1.5 text-muted transition-colors hover:bg-white/[0.06] hover:text-ink"
        onClick={(event) => { event.stopPropagation(); setOffen((o) => !o); }}
      >
        <ClipboardCopy size={14} />
      </button>
      {offen ? (
        <span role="menu" className="glass-card absolute right-0 top-full z-20 mt-1 flex w-72 flex-col rounded-xl p-1.5 text-left shadow-lg">
          <span className="px-2.5 py-1.5 text-[12px] text-muted">Quelle: {job.source || "unbekannt"}</span>
          <button type="button" role="menuitem" className="rounded-lg px-2.5 py-1.5 text-left text-[13px] text-ink hover:bg-white/[0.06]"
            onClick={() => kopieren(kennung, "Kennung kopiert.")}>
            Kennung kopieren
          </button>
          <button type="button" role="menuitem" className="rounded-lg px-2.5 py-1.5 text-left text-[13px] text-ink hover:bg-white/[0.06]"
            onClick={() => kopieren(`Stelle ${kennung}: ${job.title || ""} (${firmaText(job)}, Quelle ${job.source || "unbekannt"})`, "Kennung mit Titel kopiert.")}>
            Kennung mit Titel und Quelle kopieren
          </button>
        </span>
      ) : null}
    </span>
  );
}

// #1113 (Variante A): zwei direkte Knoepfe statt eines Menues. Das Menue
// aus G62 (#1087 C3) lag unter der naechsten Karte, sichtbar war nur
// "Sofort prüfen" — es wirkte wie eine zweite Rueckfrage. Der Unterschied
// steht jetzt im Namen: lokal nachrechnen oder mit Claude bewerten.
const PUNKTE_ANSEHEN = "Punkte ansehen";
const PUNKTE_ANSEHEN_TITEL = "PBP rechnet die Punkte hier auf dem Rechner nach und zeigt, woher sie kommen.";

function PruefenKnoepfe({ job, onLokal, onClaude, haupt = false, schlicht = false }) {
  const knopf = detailbewertungKnopf(job);
  // #1266 B4: auf der Karte ist "Mit Claude bewerten" die Hauptaktion, solange die Stelle nicht gelesen ist;
  // "Punkte ansehen" steht dort als schlichter Textknopf (`schlicht`).
  return (
    <>
      <Button variant={haupt ? "primary" : schlicht ? "ghost" : "secondary"} data-mit-claude-bewerten data-hauptaktion={haupt ? "ja" : undefined} title={knopf.titel} onClick={onClaude}>
        <MitClaude>{knopf.text}</MitClaude>
      </Button>
      <Button variant={schlicht ? "ghost" : "secondary"} data-punkte-ansehen title={PUNKTE_ANSEHEN_TITEL} onClick={onLokal}>
        <Target size={15} />
        {PUNKTE_ANSEHEN}
      </Button>
    </>
  );
}

const EMPTY_APPLICATION = {
  job_hash: "",
  title: "",
  company: "",
  url: "",
  // #981 (D43): Vorgabe ist "will mich bewerben". Im Stellen-Tab steht
  // man in aller Regel VOR der Bewerbung — und nur bei `beworben`
  // entsteht ein Auto-Nachfass (#522), der sonst zu frueh laeuft.
  status: "in_vorbereitung",
  applied_at: "",
  notes: "",
};

const EMPTY_BLACKLIST_DIALOG = {
  open: false,
  job: null,
  type: "firma",
  value: "",
  // #1050: der Ablehnungsgrund als Vorschlag, und die Aussortierung, die
  // erst mit der bestaetigten Sperre ausgefuehrt wird.
  begruendung: "",
  aussortieren: null,
};
const EMPTY_DISMISS_DIALOG = {
  open: false,
  job: null,
  selectedReasons: [],
  customReason: "",
};
const JOB_HIGHLIGHT_DURATION_MS = 1800;
// Wie oft die Seite fragt, ob eine Suche laeuft (auch im Ruhezustand; siehe den Abfrage-Effekt).
const SUCHE_ABFRAGE_MS = 5000;

function blacklistValueForType(job, type) {
  if (!job) return "";
  if (type === "firma") return String(job.company || "").trim();
  if (type === "ort") return String(job.location || "").trim();
  return String(job.title || "").trim();
}

function jobCardElementId(jobHash) {
  return `job-card-${encodeURIComponent(String(jobHash || ""))}`;
}

function jobNeedsDescriptionAttention(job) {
  // v1.7.7 (#756): score-unabhaengig — gerade Score-0-Stellen ohne
  // Beschreibung sind unbewertet, nicht uninteressant. Vorher fielen
  // genau sie durchs Raster (score > 0 war Bedingung).
  return String(job?.description || "").trim().length < 50;
}

function descriptionAttentionLabel(job) {
  return Number(job?.score || 0) > 0 ? "Punkte unsicher" : "Unbewertet";
}

// #1007: kurze Etiketten fuer das Urteil der Detailanalyse. Die
// Kategorien selbst bleiben, wie der #662-Vertrag sie nennt — hier
// steht nur die Beschriftung fuer eine schmale Karte.
// v1.7.62 (#1008): die Filter-Vorgabe steht EINMAL. Vorher lag die
// Zuruecksetz-Form als Literal im Hinweis-Block, die Startwerte separat
// im useState — zwei Fassungen derselben Sache, und genau daraus sind
// #963, #991 und #992 entstanden. Der Hinweis ueber der Liste, der
// Zuruecksetzen-Knopf und der Startzustand lesen jetzt dasselbe Objekt.
//
// `minScore` war die Korrektur an #1008: der Wert kam bis v1.7.61 aus
// `search_criteria.min_score_schwelle`. Das ist laut eigener Beschreibung die
// Schwelle, ab der eine Stelle beim Suchlauf ueberhaupt GESPEICHERT wird —
// nicht ein Anzeige-Filter: sieben von acht Stellen waren unsichtbar.
// Die Korrektur setzte "0" ein, und das war die naechste Fassung desselben
// Fehlers (#1158): "0" ist eine Untergrenze, und jede Stelle mit negativem
// Stand — ein Abzug fuer Entfernung oder Gehalt, kein Urteil ueber die
// Passung — verschwand, ohne dass der Mensch je etwas gesetzt haette
// (gemessen: 2 von 4 aktiven Stellen). Jetzt "" = KEINE Untergrenze; eine
// Untergrenze gilt nur, wenn sie ausdruecklich gesetzt ist, auch 0 und
// negative Werte. Die Anzeige-Schwelle heisst `schwellenwert/auto_ignore`
// und wirkt serverseitig; sie hier ein zweites Mal nachzubauen waere
// derselbe Fehler in Gruen.
//
// FILTER_STANDARD ist der Zustand "keine Einschraenkung": Startzustand,
// Ziel von "Filter zurücksetzen" und Ziel des Sprungs auf eine Stelle.
// Die einzige Ausnahme ist `hideApplied`: eine Stelle mit laufender
// Bewerbung ist keine offene Stelle (#1158 Punkt 7).
// #1158 Punkt 5: gilt die Voreinstellung schon fuer dieses Oeffnen von PBP? Ein Modulwert statt eines Zustands: er ueberlebt das
// Verlassen und Wiederbetreten der Seite, nicht aber ein Neuladen.
let voreinstellungSchonAngewendet = false;

export const FILTER_STANDARD = {
  query: "",
  source: "",
  minScore: "",
  remote: "",
  salaryOnly: false,
  sort: "score_desc",
  view: "active",
  employmentType: "",
  // #1023: der Umfang als eigener Filter — zweite Dimension.
  arbeitsumfang: "",
  hideApplied: true,
  missingDescriptionOnly: false,
  // #948: EIN Filter fuer den Pruefstand, drei Werte. Vorher stand
  // hier `onlyAnalysed` als Ja/Nein — die Gegenrichtung ("zeig mir,
  // was ich noch nicht angesehen habe") war damit gar nicht
  // erreichbar, und genau die braucht man beim Sichten. Zwei
  // Schalter fuer dieselbe Frage waeren #988 gewesen, deshalb ersetzt
  // das Feld den alten Schalter, statt danebenzustehen.
  // Vorgabe LEER — ein Filter, den niemand gesetzt hat, war der ganze
  // Befund von #1008.
  pruefstand: "",
  // #1052 fuehrte den Filter ein (bis v1.7.149 vorgegeben AN); seit #1158
  // ist er beim Oeffnen AUS. Eine Stelle, die der Mensch nicht sieht,
  // kann er weder ansehen noch beurteilen — "Filter zuruecksetzen" soll
  // ALLE offenen Stellen zeigen. Wer den Filter will, schaltet ihn ein;
  // der Zustand bleibt erhalten. Der Schalter steht sichtbar da, nennt
  // seine Zahl und ist mit einem Klick an oder aus. Ausgeblendet wird
  // nur, was BELEGT nicht passt (zu weit weg, unter dem Minimum, falsche
  // Vertragsform) — Ungeprueftes bleibt stehen (#989).
  rahmenAusblenden: false,
  // #1082: die Score-Schwelle aus den Einstellungen. Sie versprach
  // "blendet in der Liste aus" und wirkte hier nie. Seit #1158 AUS wie der
  // Rahmenfilter: wer sie will, schaltet sie ein, der Zustand bleibt beim
  // naechsten Oeffnen erhalten, und der Streifen nennt ihre Zahl.
  schwelleAusblenden: false,
  // #1308: Sprachen der Anzeige als Text mit Komma (leer = alle); #1307: Kennung einer gespeicherten Ansicht.
  sprache: "",
  ansicht: "",
};

// Die Top-Stellen auf dem Dashboard sind eine Auswahl der BESTEN Treffer und
// bleiben deshalb bei Rahmen- und Schwellenfilter (G61, #1087 B3) — sie
// behaupten nicht, die Stellenliste zu sein.
export const FILTER_TOP_STELLEN = {
  ...FILTER_STANDARD,
  rahmenAusblenden: true,
  schwelleAusblenden: true,
};

// Welche Filter unterdruecken gerade Eintraege — und wie macht man das
// rueckgaengig. Der Hinweis ueber der Liste und die Filterzeile
// beantworten damit dieselbe Frage aus derselben Quelle.
export function aktiveFilterBestimmen(filters, ansichtNamen = {}) {
  const aktiv = [];
  if (filters.query) aktiv.push({ schluessel: "query", text: `Suchtext "${filters.query}"` });
  if (filters.source) aktiv.push({ schluessel: "source", text: `Quelle ${quelleText(filters.source)}` });
  if (minScoreGesetzt(filters.minScore)) aktiv.push({ schluessel: "minScore", text: `Punkte ab ${Number(filters.minScore)}` });
  if (filters.remote) aktiv.push({ schluessel: "remote", text: `Remote ${filters.remote}` });
  if (filters.salaryOnly) aktiv.push({ schluessel: "salaryOnly", text: "nur mit Gehalt" });
  if (filters.employmentType) aktiv.push({ schluessel: "employmentType", text: filters.employmentType });
  if (filters.arbeitsumfang) aktiv.push({ schluessel: "arbeitsumfang", text: filters.arbeitsumfang });
  if (filters.hideApplied) aktiv.push({ schluessel: "hideApplied", text: "beworbene ausgeblendet" });
  if (filters.missingDescriptionOnly) aktiv.push({ schluessel: "missingDescriptionOnly", text: "nur ohne Beschreibung" });
  if (filters.rahmenAusblenden) aktiv.push({ schluessel: "rahmenAusblenden", text: "Rahmen passt nicht ausgeblendet" });
  if (filters.schwelleAusblenden) aktiv.push({ schluessel: "schwelleAusblenden", text: "unter der Schwelle ausgeblendet" });
  if (filters.pruefstand) {
    aktiv.push({
      schluessel: "pruefstand",
      text: filters.pruefstand === "ungeprueft" ? "nur ungeprüfte" : "nur beurteilte",
    });
  }
  if (filters.sprache) aktiv.push({ schluessel: "sprache", text: sprachFilterText(filters.sprache) });
  if (filters.ansicht) aktiv.push({ schluessel: "ansicht", text: `Ansicht ${ansichtNamen?.[filters.ansicht] || "(eigene)"}` });
  return aktiv;
}

// #1010: die Herkunft kommt vom Server (`services/aussortier_protokoll.py`).
// Hier steht nur, wie sie HEISST — die Regel dahinter ist nicht trivial
// und gehoert an genau eine Stelle.
export const HERKUNFT_ETIKETT = {
  ich: "von mir",
  automatik: "Automatik",
  // #1187: nach dem Lesen im Browserlauf von Claude aussortiert - zurueckholbar wie jede andere.
  claude: "von Claude gelesen und aussortiert",
  unbekannt: "Herkunft unbekannt",
};

// v1.7.93 (#1030): Filter, Sortierung und Zeitfenster gehen an den SERVER.
// Bis v1.7.92 filterte und sortierte der Browser die geladenen 20 Stellen —
// "buchhaltung" fand 5 statt 209, "Vollzeit" 0 statt 59, und der Hinweis
// behauptete, die Filter seien zu streng. Die Regeln stehen jetzt allein in
// `services/stellen_liste.py`; eine zweite Fassung hier waere #963. Das gilt
// auch fuer das Zeitfenster des Protokolls (#1010), das hier bis v1.7.92 als
// `dismissWindowGrenze` ein zweites Mal gerechnet wurde.
export function listenParameter(filters, suchtext, zeitfenster, ansicht) {
  const p = new URLSearchParams();
  if (suchtext) p.set("query", suchtext);
  if (filters.source) p.set("source", filters.source);
  // #1158: auch 0 und negative Werte gehen an den Server; nur "leer" heisst keine Untergrenze.
  const untergrenze = minScoreParameter(filters.minScore);
  if (untergrenze !== null) p.set("min_score", untergrenze);
  if (filters.remote) p.set("remote", filters.remote);
  if (filters.salaryOnly) p.set("nur_mit_gehalt", "true");
  if (filters.employmentType) p.set("employment_type", filters.employmentType);
  if (filters.arbeitsumfang) p.set("arbeitsumfang", filters.arbeitsumfang);
  if (filters.hideApplied) p.set("beworbene_ausblenden", "true");
  if (filters.missingDescriptionOnly) p.set("nur_ohne_beschreibung", "true");
  if (filters.pruefstand) p.set("pruefstand", filters.pruefstand);
  // #1308 / #1307: Sprache und gespeicherte Ansicht prueft der Server (services/stellen_filter.py).
  if (filters.sprache) p.set("sprache", filters.sprache);
  if (filters.ansicht) p.set("ansicht", filters.ansicht);
  // #1052: die Vorgabe steht im Dienst (AN). Deshalb wird das
  // ABSCHALTEN gesendet, nicht das Einschalten — ein fehlender
  // Parameter heisst "wie vorgegeben".
  if (!filters.rahmenAusblenden) p.set("rahmen_ausblenden", "false");
  if (!filters.schwelleAusblenden) p.set("schwelle_ausblenden", "false");
  let sort = filters.sort || "score_desc";
  if (ansicht === "dismissed") {
    if (zeitfenster && zeitfenster !== "alle") p.set("zeitfenster", zeitfenster);
  } else if (sort === "dismissed_desc") {
    sort = "score_desc";
  }
  p.set("sort", sort);
  return p.toString();
}

const LEERE_META = {
  total: 0,
  // #1158: "offen" = ohne laufende Bewerbung. Menue, Tab und Kachel zaehlen diese Zahl.
  offen: 0,
  // wie viele OFFENE Stellen gerade fehlen, und welcher Filter wie viele allein verbirgt
  offen_verborgen: 0,
  beworbene_anzahl: 0,
  verborgen: {},
  treffer: 0,
  treffer_mit_beworbenen: 0,
  ohne_beschreibung: 0,
  ohne_zeitpunkt: 0,
  // #1052: wie viele Stellen der Rahmenfilter gerade ausblendet.
  rahmen_verborgen: 0,
  // #1082: wie viele Stellen die Score-Schwelle gerade ausblendet.
  schwelle_verborgen: 0,
  unter_schwelle_anzahl: 0,
  optionen: { source: [], remote: [], employment_type: [], arbeitsumfang: [] },
};

function listenMeta(antwort) {
  if (Array.isArray(antwort)) {
    return { ...LEERE_META, total: antwort.length, offen: antwort.length, treffer: antwort.length, treffer_mit_beworbenen: antwort.length };
  }
  const gesamt = Number(antwort?.total || 0);
  const trefferAnzahl = Number(antwort?.treffer ?? antwort?.total ?? 0);
  return {
    total: gesamt,
    offen: Number(antwort?.offen ?? gesamt),
    offen_verborgen: Number(antwort?.offen_verborgen ?? Math.max(0, gesamt - trefferAnzahl)),
    beworbene_anzahl: Number(antwort?.beworbene_anzahl || 0),
    verborgen: antwort?.verborgen && typeof antwort.verborgen === "object" ? antwort.verborgen : {},
    treffer: Number(antwort?.treffer ?? antwort?.total ?? 0),
    treffer_mit_beworbenen: Number(antwort?.treffer_mit_beworbenen ?? antwort?.treffer ?? 0),
    ohne_beschreibung: Number(antwort?.ohne_beschreibung || 0),
    ohne_zeitpunkt: Number(antwort?.ohne_zeitpunkt || 0),
    rahmen_verborgen: Number(antwort?.rahmen_verborgen || 0),
    schwelle_verborgen: Number(antwort?.schwelle_verborgen || 0),
    // #1116: wie viele Treffer unter der Schwelle liegen (fuer den Trenner)
    unter_schwelle_anzahl: Number(antwort?.unter_schwelle_anzahl || 0),
    optionen: { ...LEERE_META.optionen, ...(antwort?.optionen || {}) },
  };
}

// #1023: Anstellungsform und Umfang sind ZWEI Merkmale (Zuordnung als
// Tabelle statt verschachteltem Ternaer im JSX).
// v1.7.103 (#1044): die Tabellen und die Darstellung von Firma, Gehalt und
// Entfernung stehen in lib/stellenAngaben.js — Karte, Popup und Filter
// lesen dieselbe Fassung.

const ANALYSE_ETIKETT = {
  EMPFOHLEN: "Empfohlen",
  BEDINGT: "Bedingt",
  NICHT_EMPFOHLEN: "Nicht empfohlen",
  NICHT_BEURTEILBAR: "Nicht beurteilt",
};

// #948: der Text am Abzeichen. Was "ueberholt" BEDEUTET, entscheidet
// der Server (`services/passung.py`) — hier wird der Befund nur
// vorgelesen, samt der beiden Zahlen, die ihn belegen. Ein "veraltet"
// ohne Beleg waere eine Behauptung.
export function pruefstandTitel(job) {
  const stand = job?.pruefstand;
  if (!stand) return "";
  const teile = [stand.text];
  if (stand.am) teile.push(`am ${String(stand.am).slice(0, 10)}`);
  if (job?.analyse?.begruendung) teile.push(job.analyse.begruendung);
  // #1051: die Gruende kommen als Text vom Server. Bis v1.7.111 stand
  // hier "Score seither X → Y" — der Vergleich mischte zwei Rechenwege
  // und machte jedes Urteil sofort ueberholt.
  const alt = stand.ueberholt;
  if (alt && Array.isArray(alt.gruende_text)) {
    teile.push(...alt.gruende_text);
  }
  return teile.filter(Boolean).join(" — ");
}


export default function JobsPage() {
  const { chrome, intent, clearIntent, reloadKey, refreshChrome, pushToast, copyPrompt, navigateTo, startJobsuche } = useApp();
  const [loading, setLoading] = useState(true);
  // #1171 (G85): die Ladeanzeige ersetzt die Seite nur beim ERSTEN Laden. Jedes Nachladen (der Start laedt zweimal, jede
  // Aenderung durch Claude loest eines aus) liess sonst die Liste samt offenem Dialog verschwinden und die Leseposition
  // verfallen.
  const [einmalGeladen, setEinmalGeladen] = useState(false);
  const [jobs, setJobs] = useState([]);
  const [dismissedJobs, setDismissedJobs] = useState([]);
  // #1010: Zeitfenster fuer das Aussortier-Protokoll. Ueber 2.000
  // Eintraege ohne Einstieg sind ein Archiv, kein Rueckholweg — und
  // gesucht wird fast immer "was habe ich gerade weggeklickt".
  // #1010 hatte hier "7tage" als Vorgabe: gesucht wird "was habe ich
  // gerade weggeklickt", und eine Liste mit 2.000 Eintraegen ist ein
  // Archiv. Der Gedanke stimmt — die Vorgabe war trotzdem falsch.
  //
  // v1.7.83 (#1022 Befund 2): der Melder sah "AKTIVE STELLEN 54" ueber
  // 172 ausgeblendeten Stellen und konnte die 54 von aussen nicht
  // aufloesen. Es war dieses Fenster. **Ein Filter, den niemand gesetzt
  // hat, verbarg 118 von 172 Zeilen** — woertlich #1008, wo ein
  // ungesetzter Filter 7 von 8 Stellen verbarg.
  //
  // Die Sortierung erledigt den urspruenglichen Zweck ohnehin: das
  // Protokoll ist nach `dismissed_at` sortiert, das gerade Weggeklickte
  // steht oben. Dafuer muss nichts verborgen werden.
  const [dismissWindow, setDismissWindow] = useState("alle");
  // #941: Die zuletzt AUTOMATISCH aussortierten Stellen. Bewusst nicht
  // der ganze Aussortiert-Bestand (ueber 2.000 Eintraege) — nur das,
  // was ohne Rueckfrage entschieden wurde und der Nutzer nie gesehen
  // hat. Ohne diese Einsicht faellt eine zu scharfe Regel niemandem auf.
  const [autoDismissed, setAutoDismissed] = useState([]);
  const [autoOpen, setAutoOpen] = useState(false);
  const [autoLimit, setAutoLimit] = useState(() => {
    const gespeichert = Number(localStorage.getItem("pbp-auto-dismiss-limit"));
    return Number.isFinite(gespeichert) && gespeichert > 0 ? gespeichert : 20;
  });
  const [followUps, setFollowUps] = useState([]);
  // v1.7.62 (#1008): siehe FILTER_STANDARD oben. Die Liste startet
  // ungefiltert; wer filtern will, sagt es.
  // #1158 Punkt 6: der Filterzustand bleibt nach Neuladen und Neustart erhalten (Suchtext und Ansicht
  // nicht — siehe lib/stellenFilter.js). Kein Speicher im Browser: dann bleibt es beim Sitzungszustand.
  // #1307: Kennung -> Name der gespeicherten Ansichten (fuer den Streifen "Aktive Filter").
  const [ansichtNamen, setAnsichtNamen] = useState({});
  const [filters, setFilters] = useState(() => {
    try {
      const gemerkt = localStorage.getItem(SPEICHER_SCHLUESSEL);
      if (gemerkt) return filterAusSpeicher(gemerkt, FILTER_STANDARD);
    } catch (err) {
      // privater Modus oder gesperrter Speicher
    }
    return { ...FILTER_STANDARD };
  });
  useEffect(() => {
    try {
      localStorage.setItem(SPEICHER_SCHLUESSEL, filterFuerSpeicher(filters));
    } catch (err) {
      // privater Modus oder gesperrter Speicher
    }
  }, [filters]);
  // #1158 Punkt 5: eine ausdruecklich gesetzte Voreinstellung gilt bei jedem Oeffnen von PBP (Neuladen, Neustart), nicht beim
  // Wechsel zwischen den Seiten; ohne sie gilt der gemerkte Zustand. Sie liegt auf dem Server (gilt in jedem Browser). Die
  // erste Liste wird erst geholt, wenn sie da ist: sonst erschiene kurz die falsche und spraenge dann um.
  const [voreinstellung, setVoreinstellung] = useState(null);
  const [voreinstellungBereit, setVoreinstellungBereit] = useState(voreinstellungSchonAngewendet);
  useEffect(() => {
    let abgebrochen = false;
    api("/api/stellen-filter-standard")
      .then((antwort) => {
        if (abgebrochen) return;
        const gefunden = antwort?.standard && typeof antwort.standard === "object" ? antwort.standard : null;
        setVoreinstellung(gefunden);
        if (gefunden && !voreinstellungSchonAngewendet) {
          setFilters((aktuell) => filterAusVoreinstellung(gefunden, FILTER_STANDARD, aktuell));
        }
      })
      .catch(() => {})
      .finally(() => {
        voreinstellungSchonAngewendet = true;
        if (!abgebrochen) setVoreinstellungBereit(true);
      });
    return () => { abgebrochen = true; };
  }, []);
  const [appliedJobHashes, setAppliedJobHashes] = useState(new Set());
  // #1171 Baustein 3: zu welcher Stelle gehoert welche (laufende) Bewerbung - fuer "Zur Bewerbung"
  const [bewerbungZuStelle, setBewerbungZuStelle] = useState(() => new Map());
  // #1171 Baustein 4: woher kam der Mensch, als der Dialog aufging (nur ueber einen Sprung, nie ueber die Liste)
  const detailVonRef = useRef(null);
  const [fitDialog, setFitDialog] = useState({ open: false, title: "", analysis: null });
  const [detailDialog, setDetailDialog] = useState({ open: false, job: null, editing: false });
  const [refetchBusy, setRefetchBusy] = useState(false);
  const [editForm, setEditForm] = useState({});
  const [applicationDialog, setApplicationDialog] = useState({ open: false, draft: EMPTY_APPLICATION });
  const [blacklistDialog, setBlacklistDialog] = useState(EMPTY_BLACKLIST_DIALOG);
  const [searchJob, setSearchJob] = useState({ running: false, progress: 0, message: "" });
  const [pendingFocusJobHash, setPendingFocusJobHash] = useState("");
  // #1171 (G85): ein Sprung mit `oeffnen` zeigt die Stelle nicht nur in der Liste, sondern oeffnet ihre Details.
  const [pendingOpenJobHash, setPendingOpenJobHash] = useState("");
  const [highlightedJobHash, setHighlightedJobHash] = useState("");
  const [editingScoreHash, setEditingScoreHash] = useState("");
  const [editingScoreValue, setEditingScoreValue] = useState("");
  const [dismissDialog, setDismissDialog] = useState(EMPTY_DISMISS_DIALOG);
  const [dismissReasons, setDismissReasons] = useState([]);
  // #989: Wie mit Ungepruefttem umgegangen wird. Die Liste im Browser
  // muss dieselbe Reihenfolge zeigen wie die im Chat — sonst waere die
  // Einstellung eine halbe.
  const [guetUmgang, setGuetUmgang] = useState("nachrangig");
  const [jobsTotal, setJobsTotal] = useState(0);
  // #1022: die Kennzahlen der Kopfzeile rechnen ueber den GANZEN aktiven
  // Bestand, nicht ueber die geladene Seite. Der Endpunkt gibt dafuer
  // eine schlanke Grundlage mit (Score + vier Gehaltsfelder je Stelle) —
  // die Rechnung selbst bleibt `buildAnnualSalaryMetrics`, damit es
  // keine zweite Fassung gibt.
  const [kennzahlenBasis, setKennzahlenBasis] = useState([]);
  const [aussortiertGesamt, setAussortiertGesamt] = useState(0);
  // v1.7.93 (#1030): Treffer, Auswahllisten und Zaehler je Ansicht — vom
  // Server ueber den BESTAND gerechnet, nicht ueber die geladene Seite.
  const [aktivMeta, setAktivMeta] = useState(LEERE_META);
  const [ausgeblendetMeta, setAusgeblendetMeta] = useState(LEERE_META);
  const [filterOffen, setFilterOffen] = useState(false);
  const [jobsHasMore, setJobsHasMore] = useState(false);
  const [jobsPageSize, setJobsPageSize] = useState(() => {
    const saved = localStorage.getItem("pbp_jobs_page_size");
    return saved ? Number(saved) : 20;
  });
  const [loadingMore, setLoadingMore] = useState(false);

  const wasSearchRunningRef = useRef(false);
  const searchPollErrorShownRef = useRef(false);

  // v1.7.93 (#1030): der Suchtext geht an den Server — erst nach einer
  // kurzen Pause, sonst laedt jeder Tastendruck den ganzen Bestand neu.
  const [suchtext, setSuchtext] = useState("");
  useEffect(() => {
    const zeitgeber = setTimeout(() => setSuchtext(String(filters.query || "").trim()), 300);
    return () => clearTimeout(zeitgeber);
  }, [filters.query]);
  const anfrageRef = useRef(0);
  const nachladenRef = useRef(null);
  const nachladenLaeuftRef = useRef(false);

  const openDetailDialog = useCallback((job) => {
    const von = detailVonRef.current;
    detailVonRef.current = null;
    setDetailDialog({ open: true, job, editing: false, von });
  }, []);

  const loadPage = useEffectEvent(async (options = {}) => {
    const silent = Boolean(options?.silent);
    const append = Boolean(options?.append);
    // `??` statt `||`: "Alle" ist die Seitengroesse 0. Mit `||` fiel sie
    // auf die bisherige Groesse zurueck, weil der State beim Aufruf noch
    // nicht umgestellt ist.
    const pageSize = options?.pageSize ?? jobsPageSize;
    const currentOffset = append ? jobs.length : 0;
    const anfrage = ++anfrageRef.current;
    try {
      const jobsUrl = `/api/jobs?active=true&exclude_blacklisted=true&limit=${pageSize > 0 ? pageSize : 0}`
        + `&offset=${currentOffset}&${listenParameter(filters, suchtext, dismissWindow, "active")}`;
      const [activeJobsResp, hiddenJobs, followUpsResponse, appsResponse, reasons, guete] = await Promise.all([
        api(jobsUrl),
        append ? Promise.resolve(null) : api(`/api/jobs?active=false&${listenParameter(filters, suchtext, dismissWindow, "dismissed")}`),
        append ? Promise.resolve(null) : api("/api/follow-ups"),
        // #1211: limit=0 = alle nicht archivierten. Ohne Angabe lieferte der Endpunkt nur die 30 juengsten: fuer aeltere Bewerbungen
        // fehlten das Abzeichen "Bereits beworben" und "Zur Bewerbung" in der Weg-Leiste (die Leiste legte eine zweite nahe).
        append ? Promise.resolve(null) : api("/api/applications?limit=0"),
        append ? Promise.resolve(null) : optionalApi("/api/dismiss-reasons"),
        append ? Promise.resolve(null) : optionalApi("/api/datenguete/umgang"),
      ]);
      // #1030: beim schnellen Umstellen der Filter kommen die Antworten in
      // beliebiger Reihenfolge. Eine aeltere darf die neuere nicht
      // ueberschreiben.
      if (anfrage !== anfrageRef.current) return;
      startTransition(() => {
        const newJobs = Array.isArray(activeJobsResp) ? activeJobsResp : (activeJobsResp?.jobs || []);
        if (append) {
          setJobs((prev) => [...prev, ...newJobs]);
        } else {
          setJobs(newJobs);
        }
        const aktiv = listenMeta(activeJobsResp);
        setAktivMeta(aktiv);
        setJobsTotal(aktiv.offen);
        setJobsHasMore(Boolean(activeJobsResp?.has_more));
        // #1022: auch beim Nachladen mitgesetzt — die Grundlage
        // beschreibt den Bestand und aendert sich dabei nicht. Faellt
        // sie aus, bleibt der alte Stand stehen statt auf die
        // geladene Seite zurueckzufallen: eine Kennzahl ueber den
        // halben Bestand ist schlimmer als eine, die kurz veraltet.
        if (Array.isArray(activeJobsResp?.kennzahlen_basis)) {
          setKennzahlenBasis(activeJobsResp.kennzahlen_basis);
        } else if (Array.isArray(activeJobsResp)) {
          setKennzahlenBasis(newJobs);
        }
        if (typeof activeJobsResp?.aussortiert_gesamt === "number") {
          setAussortiertGesamt(activeJobsResp.aussortiert_gesamt);
        }
        if (!append) {
          if (hiddenJobs) {
            setDismissedJobs(Array.isArray(hiddenJobs) ? hiddenJobs : (hiddenJobs.jobs || []));
            const ausgeblendet = listenMeta(hiddenJobs);
            setAusgeblendetMeta(ausgeblendet);
            // #1022: die Zahl im Tab-Namen — der Bestand der Ansicht,
            // nicht die Treffer der Filter.
            setAussortiertGesamt(ausgeblendet.total);
          }
          if (followUpsResponse) setFollowUps(followUpsResponse?.follow_ups || []);
          if (appsResponse) {
            const appHashes = new Set((appsResponse?.applications || []).filter(a => a.job_hash && !["abgelehnt","zurueckgezogen","abgelaufen"].includes(a.status)).map(a => a.job_hash));
            setAppliedJobHashes(appHashes);
            setBewerbungZuStelle(new Map((appsResponse?.applications || [])
              .filter((a) => a.job_hash && a.id && !["abgelehnt", "zurueckgezogen", "abgelaufen"].includes(a.status))
              .map((a) => [a.job_hash, a.id])));
          }
          if (reasons) setDismissReasons(reasons);
          if (guete?.umgang) setGuetUmgang(guete.umgang);
        }
        setLoading(false);
        setEinmalGeladen(true);
        setLoadingMore(false);
      });
    } catch (error) {
      if (anfrage !== anfrageRef.current) return;
      // #1307: eine gemerkte Ansicht, die inzwischen geloescht ist - zurueck zur ganzen Liste, mit Satz statt Fehler.
      if (error?.payload?.feld === "ansicht" && filters.ansicht) {
        pushToast("Die gewählte Ansicht gibt es nicht mehr — die Liste zeigt wieder alle Stellen.", "info");
        setFilters((current) => ({ ...current, ansicht: "" }));
        return;
      }
      if (!silent) {
        pushToast(`Stellen konnten nicht geladen werden: ${error.message}`, "danger");
      }
      startTransition(() => { setLoading(false); setEinmalGeladen(true); setLoadingMore(false); });
    }
  });

  // #1158 Punkt 5: die Voreinstellung festhalten, wieder anwenden, aufheben.
  async function voreinstellungSpeichern() {
    try {
      const antwort = await putJson("/api/stellen-filter-standard", { standard: filterFuerVoreinstellung(filters) });
      setVoreinstellung(antwort?.standard || null);
      pushToast("Gemerkt: Beim Öffnen von PBP gelten diese Filter.", "success");
    } catch (error) {
      pushToast(`Die Voreinstellung ließ sich nicht speichern: ${error.message}`, "danger");
    }
  }

  async function voreinstellungAufheben() {
    try {
      await deleteRequest("/api/stellen-filter-standard");
      setVoreinstellung(null);
      pushToast("Die Voreinstellung ist aufgehoben. Beim Öffnen gilt wieder, wie du die Liste verlassen hast.", "success");
    } catch (error) {
      pushToast(`Die Voreinstellung ließ sich nicht aufheben: ${error.message}`, "danger");
    }
  }

  const syncRunningSearch = useEffectEvent(async () => {
    try {
      const status = await optionalApi("/api/jobsuche/running");
      if (!status) {
        searchPollErrorShownRef.current = false;
        // #221: Nur bei Status-Wechsel (running→done) neu laden
        if (wasSearchRunningRef.current) {
          wasSearchRunningRef.current = false;
          await loadPage({ silent: true });
          await refreshChrome({ quiet: true });
        }
        startTransition(() => setSearchJob({ running: false, progress: 0, message: "" }));
        return;
      }
      const running = Boolean(status?.running);
      const progress = Math.max(0, Math.min(100, Number(status?.progress || 0)));
      const message = String(status?.message || "");

      searchPollErrorShownRef.current = false;
      startTransition(() => setSearchJob({ running, progress, message }));

      if (running) {
        wasSearchRunningRef.current = true;
        return;
      }

      if (wasSearchRunningRef.current) {
        wasSearchRunningRef.current = false;
        await loadPage({ silent: true });
        await refreshChrome({ quiet: true });
      }
    } catch (error) {
      if (!searchPollErrorShownRef.current) {
        searchPollErrorShownRef.current = true;
        pushToast(`Live-Aktualisierung fehlgeschlagen: ${error.message}`, "danger");
      }
    }
  });

  useEffect(() => {
    if (!voreinstellungBereit) return;
    setLoading(true);
    listenSchluesselRef.current = listenSchluessel;
    loadPage();
  }, [reloadKey, voreinstellungBereit]);

  // v1.7.93 (#1030): Filter, Sortierung, Ansicht und Zeitfenster wirken
  // auf dem Server — jede Aenderung laedt ab der ersten Seite neu. Der
  // rohe Suchtext steht nicht im Schluessel, nur der entprellte.
  const listenSchluessel = JSON.stringify([{ ...filters, query: "" }, suchtext, dismissWindow]);
  const listenSchluesselRef = useRef(listenSchluessel);
  useEffect(() => {
    if (!voreinstellungBereit || listenSchluesselRef.current === listenSchluessel) return;
    listenSchluesselRef.current = listenSchluessel;
    loadPage({ silent: true });
  }, [listenSchluessel]);

  // #1030 (Verbesserung im selben Zug): kommt das Listenende in Sicht,
  // laedt die naechste Seite ohne Klick. Der Knopf bleibt fuer die
  // Tastatur und fuer Browser ohne IntersectionObserver.
  useEffect(() => {
    const ziel = nachladenRef.current;
    if (!ziel || loading || !jobsHasMore || filters.view !== "active") return undefined;
    if (typeof IntersectionObserver === "undefined") return undefined;
    const beobachter = new IntersectionObserver((eintraege) => {
      if (!eintraege.some((eintrag) => eintrag.isIntersecting) || nachladenLaeuftRef.current) return;
      nachladenLaeuftRef.current = true;
      setLoadingMore(true);
      Promise.resolve(loadPage({ append: true, silent: true })).finally(() => {
        nachladenLaeuftRef.current = false;
      });
    }, { rootMargin: "600px 0px" });
    beobachter.observe(ziel);
    return () => beobachter.disconnect();
  }, [loading, jobsHasMore, filters.view, jobs.length]);

  useEffect(() => {
    let cancelled = false;
    let timer = null;

    const tick = async () => {
      if (cancelled) return;
      await syncRunningSearch();
      if (cancelled) return;
      // Auch im Ruhezustand alle 5 Sekunden (frueher 30): eine Suche, die Claude von aussen startet, aendert die Datenbank so,
      // dass das Dashboard es nicht merkt (kein Nachladen) — sichtbar wurde sie nur, weil die Endlosschleife staendig fragte.
      // Ohne sie waere es bis zu 30 Sekunden spaeter. Eine Anfrage alle 5 Sekunden ist nichts.
      const delay = SUCHE_ABFRAGE_MS;
      timer = window.setTimeout(tick, delay);
    };

    tick();

    return () => {
      cancelled = true;
      wasSearchRunningRef.current = false;
      if (timer) {
        window.clearTimeout(timer);
      }
    };
    // Ein Effekt-Ereignis (useEffectEvent) steht NIE in der Abhaengigkeitsliste: es ist bei jedem Zeichnen eine neue
    // Funktion, und jede Antwort setzt `searchJob` neu — der Effekt startete sich dann nach jeder Antwort selbst neu und
    // fragte hunderte Male pro Sekunde (gemessen: Hauptthread 66 % beschaeftigt in einer Seite, in der niemand etwas tut).
  }, [reloadKey]);

  useEffect(() => {
    if (intent?.page !== "stellen") return;
    if (intent.jobHash) {
      // G57 (#1087 D6): ein Sprung mit Kennung zielt immer auf die Stelle,
      // auch wenn der Aufrufer `focus` vergisst (Elwosa tat das).
      // v1.7.62 (#1008): auch der Sprung auf eine bestimmte Stelle
      // raeumt ueber dieselbe Definition ab — sonst haette ein kuenftig
      // neuer Filter die angesprungene Stelle weiter verborgen.
      setFilters((current) => ({
        ...current,
        ...FILTER_STANDARD,
        view: "active",
        sort: current.sort,
      }));
      setPendingFocusJobHash(String(intent.jobHash));
      if (intent.oeffnen) {
        detailVonRef.current = intent.von || null;
        setPendingOpenJobHash(String(intent.jobHash));
      }
    }
    if (intent.missingDescriptionOnly) {
      setFilters((current) => ({
        ...current,
        view: "active",
        missingDescriptionOnly: true,
      }));
    }
    if (intent.pruefstand || intent.view || intent.sort) {
      // #1187 (Stufe 3): "Stellen zu pruefen" auf dem Dashboard springt mit dem Filter in die Liste; "von Claude
      // aussortiert" in die Ansicht Ausgeblendet. Beides raeumt ueber dieselbe Definition ab wie ein Sprung auf eine Stelle.
      // #1367 P6: der Link nach einem Browserlauf (`#stellen/neueste`) sortiert die neuesten nach oben.
      setFilters((current) => ({
        ...current,
        ...FILTER_STANDARD,
        view: intent.view === "dismissed" ? "dismissed" : "active",
        pruefstand: intent.pruefstand || "",
        sort: intent.sort || current.sort,
      }));
    }
    clearIntent();
  }, [intent]);

  useEffect(() => {
    if (loading || !pendingFocusJobHash) return undefined;
    const element = document.getElementById(jobCardElementId(pendingFocusJobHash));
    if (!element) return undefined;

    element.scrollIntoView({ behavior: "smooth", block: "center" });
    setHighlightedJobHash(pendingFocusJobHash);
    setPendingFocusJobHash("");

    const timer = window.setTimeout(() => {
      setHighlightedJobHash((current) => (current === pendingFocusJobHash ? "" : current));
    }, JOB_HIGHLIGHT_DURATION_MS);

    return () => window.clearTimeout(timer);
  }, [
    loading,
    pendingFocusJobHash,
    jobs,
    dismissedJobs,
    filters.view,
    filters.query,
    filters.source,
    filters.minScore,
    filters.remote,
    filters.salaryOnly,
    filters.missingDescriptionOnly,
    filters.pruefstand,
    filters.sort,
  ]);

  // #1171 (G85): die Details der angesprungenen Stelle oeffnen. Die Stelle liegt meist in der geladenen Liste (dann
  // mit allen Daumen und Punkten); steht sie nicht auf der geladenen Seite, kommt sie einzeln vom Server.
  useEffect(() => {
    if (loading || !pendingOpenJobHash) return undefined;
    const hash = pendingOpenJobHash;
    const gefunden = [...jobs, ...dismissedJobs].find((j) => String(j.hash) === hash);
    setPendingOpenJobHash("");
    if (gefunden) {
      openDetailDialog(gefunden);
      return undefined;
    }
    // Kein Abbruch ueber die Aufraeum-Funktion: `setPendingOpenJobHash("")` oben loest den Effekt erneut aus und
    // liesse die Antwort sonst verwerfen, bevor sie da ist.
    api(`/api/jobs/${encodeURIComponent(hash)}`)
      .then((einzeln) => { if (einzeln) openDetailDialog(einzeln); })
      .catch(() => pushToast("Die Stelle konnte nicht geöffnet werden.", "danger"));
    return undefined;
  }, [loading, pendingOpenJobHash, jobs, dismissedJobs]);

  // #1171 (G85): schreibt Claude waehrend der Dialog offen ist (ein Urteil, eine Notiz), zeigt der Dialog danach die frische
  // Stelle statt des Stands vom Oeffnen. Wer gerade bearbeitet, behaelt seine Eingaben: ihm wird nichts untergeschoben.
  useEffect(() => {
    const hash = detailDialog.job?.hash;
    if (!detailDialog.open || detailDialog.editing || !hash) return;
    const frisch = [...jobs, ...dismissedJobs].find((j) => String(j.hash) === String(hash));
    if (!frisch || frisch === detailDialog.job) return;
    setDetailDialog((aktuell) => (
      aktuell.open && !aktuell.editing && String(aktuell.job?.hash) === String(hash)
        // ein nachgeholter Pruefstand (siehe unten) geht beim Auffrischen aus der Liste nicht wieder verloren
        ? { ...aktuell, job: frisch.pruefstand || !aktuell.job?.pruefstand ? frisch : { ...frisch, pruefstand: aktuell.job.pruefstand } }
        : aktuell
    ));
  }, [jobs, dismissedJobs]);

  // #1171 / #948: Zeilen der Liste „Ausgeblendet“ tragen keinen Pruefstand (die Liste rechnet ihn nur fuer aktive Stellen). Die Leiste
  // braucht ihn fuer den Hauptknopf: der Server entscheidet (#948), die Oberflaeche leitet nichts ab. Einmal einzeln holen.
  useEffect(() => {
    const stelle = detailDialog.job;
    if (!detailDialog.open || !stelle?.hash || stelle.pruefstand) return undefined;
    let aktuell = true;
    api(`/api/jobs/${encodeURIComponent(stelle.hash)}`)
      .then((einzeln) => {
        if (!aktuell || !einzeln?.pruefstand) return;
        setDetailDialog((cur) => (
          cur.open && String(cur.job?.hash) === String(stelle.hash) && !cur.job.pruefstand
            ? { ...cur, job: { ...cur.job, pruefstand: einzeln.pruefstand } }
            : cur
        ));
      })
      .catch(() => {});
    return () => { aktuell = false; };
  }, [detailDialog.open, detailDialog.job?.hash, detailDialog.job?.pruefstand]);

  async function showFitAnalysis(job) {
    try {
      const analysis = await api(`/api/jobs/${job.hash}/fit-analyse`);
      // #1009: die ganze Stelle behalten — der Dialog soll danach
      // handeln koennen, ohne dass der Mensch sie in der Liste
      // wiedersuchen muss.
      setFitDialog({ open: true, title: job.title, hash: job.hash, job, analysis });
    } catch (error) {
      pushToast(`Die Prüfung ist fehlgeschlagen: ${error.message}`, "danger");
    }
  }

  const ladeAutoAussortiert = useCallback(async (limit) => {
    const daten = await optionalApi(`/api/jobs/auto-dismissed?limit=${limit}`);
    setAutoDismissed(Array.isArray(daten?.jobs) ? daten.jobs : []);
  }, []);

  useEffect(() => {
    ladeAutoAussortiert(autoLimit);
  }, [ladeAutoAussortiert, autoLimit]);

  async function holeZurueck(job, platz = 0) {
    try {
      await postJson("/api/jobs/restore", { hash: job.hash });
      setAutoDismissed((cur) => cur.filter((j) => String(j.hash) !== String(job.hash)));
      setDismissedJobs((cur) => cur.filter((j) => String(j.hash) !== String(job.hash)));
      // #1368 E1: an den alten Platz (Rueckgaengig) und dorthin scrollen - sonst sucht man die Stelle.
      setJobs((cur) => wiederEinsetzen(cur, { ...job, status: "aktiv" }, platz));
      setPendingFocusJobHash(String(job.hash));
      refreshChrome({ quiet: true });
      pushToast("Stelle zurückgeholt — die Rücknahme ist protokolliert.", "success");
    } catch (error) {
      pushToast(`Zurückholen fehlgeschlagen: ${error.message}`, "danger");
    }
  }

  async function changeJobState(path, payload, successText) {
    try {
      await postJson(path, payload);
      const hash = payload.hash;
      if (path.includes("/dismiss")) {
        startTransition(() => {
          setJobs((cur) => cur.filter((j) => String(j.hash) !== String(hash)));
          const dismissed = jobs.find((j) => String(j.hash) === String(hash));
          if (dismissed) setDismissedJobs((cur) => [{ ...dismissed, status: "aussortiert" }, ...cur]);
        });
      } else if (path.includes("/restore")) {
        startTransition(() => {
          setDismissedJobs((cur) => cur.filter((j) => String(j.hash) !== String(hash)));
          const restored = dismissedJobs.find((j) => String(j.hash) === String(hash));
          if (restored) setJobs((cur) => [{ ...restored, status: "aktiv" }, ...cur]);
        });
      }
      refreshChrome({ quiet: true });
      pushToast(successText, "success");
    } catch (error) {
      pushToast(`${successText} fehlgeschlagen: ${error.message}`, "danger");
    }
  }

  async function saveApplication(force = false, datumBestaetigt = false) {
    const entwurf = applicationDialog.draft;
    try {
      const erg = await postJson("/api/applications",
        { ...bewerbungNutzlast(entwurf), force: force === true, datum_bestaetigt: datumBestaetigt === true });
      setApplicationDialog({ open: false, draft: EMPTY_APPLICATION });
      await refreshChrome();
      // D43 (#981): wer sich erst bewerben WILL, braucht als Naechstes
      // die Unterlagen — und zwar zu genau dieser Stelle. Bisher lag der
      // Prompt nur im Dashboard-Schnellzugriff, ohne Stellenbezug, und
      // der Nutzer musste Stelle und Firma im Chat noch einmal nennen.
      if (entwurf.status === "in_vorbereitung") {
        pushToast(
          "Bewerbung angelegt. Unterlagen jetzt mit Claude erstellen?",
          "success",
          {
            duration: 12000,
            action: {
              label: "Anleitung kopieren",
              onClick: () => unterlagenAnleitungKopieren(entwurf, erg?.id || ""),
            },
          }
        );
      } else {
        pushToast(angelegtMeldung(erg), "success");
      }
      // #1171 (G85): die neue Bewerbung gleich offen — mit ihr als naechstem Schritt, statt oben auf der Liste
      // zu landen, wo man sie erst suchen muss.
      const neu = zuBewerbung(erg?.id);
      if (neu) navigateTo(neu.seite, neu.intent);
      else navigateTo("bewerbungen");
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

  // Vorbefuellte Anleitung fuer Lebenslauf und Anschreiben (#981, D43).
  // `nur` bleibt leer — der Prompt fragt nach dem Umfang, weil nicht
  // jede Stelle ein Anschreiben verlangt.
  async function unterlagenAnleitungKopieren(entwurf, bewerbungId) {
    try {
      const params = new URLSearchParams({
        stelle: entwurf?.title || "",
        firma: entwurf?.company || "",
        job_hash: entwurf?.job_hash || "",
        bewerbung_id: bewerbungId || "",
      });
      const resolved = await api(`/api/workflow-prompt/bewerbung_schreiben?${params}`);
      await copyPrompt(resolved?.prompt || "", {
        erfolg: "Anleitung kopiert — jetzt in Claude Desktop einfügen (Strg+V).",
      });
    } catch (error) {
      pushToast(`Anleitung konnte nicht geladen werden: ${error.message}`, "danger");
    }
  }

  function openDismissDialog(job) {
    setDismissDialog({ open: true, job, selectedReasons: [], customReason: "" });
  }

  async function saveDismiss() {
    const reasons = [...dismissDialog.selectedReasons];
    if (dismissDialog.customReason.trim()) {
      reasons.push(dismissDialog.customReason.trim());
    }
    if (!reasons.length) {
      pushToast("Bitte mindestens einen Ablehnungsgrund auswählen.", "danger");
      return;
    }
    const hash = dismissDialog.job?.hash;
    if (!hash) return;
    try {
      const antwort = await postJson("/api/jobs/dismiss", { hash, reasons });
      // Die Stelle VOR dem Entfernen festhalten — der Rueckgaengig-Knopf
      // im Toast braucht sie noch, und aus der Liste ist sie dann weg.
      const dismissed = jobs.find((j) => String(j.hash) === String(hash));
      // #1368 E1: die Auswahl rueckt auf die naechste Stelle (in der Reihenfolge, die der Mensch sieht), und
      // "Rueckgaengig" setzt die Stelle an ihren alten Platz zurueck.
      const naechste = naechsteNachAussortieren(filteredJobs, hash);
      const platz = jobs.findIndex((j) => String(j.hash) === String(hash));
      startTransition(() => {
        setJobs((cur) => cur.filter((j) => String(j.hash) !== String(hash)));
        if (dismissed) setDismissedJobs((cur) => [{ ...dismissed, status: "aussortiert" }, ...cur]);
      });
      if (naechste) setPendingFocusJobHash(naechste);
      refreshChrome({ quiet: true });
      // Reload dismiss reasons so custom reasons appear immediately (#302)
      try {
        const updated = await optionalApi("/api/dismiss-reasons");
        if (updated) setDismissReasons(updated);
      } catch (_) { /* ignore */ }
      // #1010: der Verklicker faellt in Sekunden auf, nicht in Tagen —
      // dort gehoert die Umkehr hin. Das Protokoll ist der zweite Weg,
      // fuer den Fall, dass der Toast schon weg ist.
      // #1095: ein ausgeloester Lerneffekt wird genannt, nicht verschwiegen
      const gelernt = (antwort?.lerneffekt || []).join(" ");
      // #1368 E7: nach der letzten noch nicht angesehenen Stelle sagt die Meldung, was jetzt dran ist (gemeinsame
      // Fuehrung, #1364). Scheitert die Abfrage, bleibt es bei der kurzen Meldung.
      let anschluss = "";
      try {
        anschluss = anschlussNachSichten((await optionalApi("/api/next-steps"))?.readiness);
      } catch (_) { /* ohne Anschluss */ }
      pushToast(["Stelle aussortiert.", gelernt, anschluss].filter(Boolean).join(" "), "success", {
        duration: gelernt || anschluss ? 14000 : 9000,
        action: {
          label: "Rückgängig",
          onClick: () => holeZurueck(dismissed || { hash }, platz),
        },
      });
      setDismissDialog(EMPTY_DISMISS_DIALOG);
    } catch (error) {
      pushToast(`Stelle konnte nicht aussortiert werden: ${error.message}`, "danger");
    }
  }

  function toggleDismissReason(label) {
    setDismissDialog((cur) => {
      const selected = cur.selectedReasons.includes(label)
        ? cur.selectedReasons.filter((r) => r !== label)
        : [...cur.selectedReasons, label];
      return { ...cur, selectedReasons: selected };
    });
  }

  // #1050 (G51): aus dem Passt-nicht-Dialog heraus mit dem gewaehlten
  // Grund als Begruendung — 5 von 28 Eintraegen im Bestand trugen gar
  // keine. `aussortieren` fuehrt erst die bestaetigte Sperre aus.
  function openBlacklistDialog(job, grund = "", aussortieren = null) {
    const preferredType = job?.company ? "firma" : job?.location ? "ort" : "keyword";
    setBlacklistDialog({
      open: true,
      job,
      type: preferredType,
      value: blacklistValueForType(job, preferredType),
      begruendung: grund,
      aussortieren,
    });
  }

  async function saveBlacklistEntry() {
    const value = (blacklistDialog.value || "").trim();
    if (!value) {
      pushToast("Bitte einen Wert für die Blacklist eingeben.", "danger");
      return;
    }
    try {
      const erg = await postJson("/api/blacklist", {
        type: blacklistDialog.type,
        value,
        reason: (blacklistDialog.begruendung || "").trim(),
      });
      // #1050: kam die Sperre aus dem Passt-nicht-Dialog, gilt die
      // Aussortierung mit ihren Gruenden — erst jetzt, nach der Bestaetigung.
      const offen = blacklistDialog.aussortieren;
      if (offen?.hash && offen.reasons?.length) {
        await postJson("/api/jobs/dismiss", { hash: offen.hash, reasons: offen.reasons });
      }
      const jobHash = blacklistDialog.job?.hash;
      if (jobHash) {
        startTransition(() => {
          setJobs((cur) => cur.filter((j) => String(j.hash) !== String(jobHash)));
        });
      }
      refreshChrome({ quiet: true });
      // Der Server blendet die uebrigen aktiven Stellen dieser Firma aus.
      const weg = erg?.stellen_deaktiviert || 0;
      const andere = offen?.hash ? Math.max(0, weg - 1) : weg;
      pushToast(`Blacklist-Eintrag gespeichert: ${value}${andere ? ` — ${andere} weitere ${andere === 1 ? "Stelle" : "Stellen"} dieser Firma ausgeblendet` : ""}`, "success");
      if (weg) loadPage({ silent: true });
      setBlacklistDialog(EMPTY_BLACKLIST_DIALOG);
    } catch (error) {
      pushToast(`Blacklist-Eintrag fehlgeschlagen: ${error.message}`, "danger");
    }
  }

  // #1009: EIN Oeffner fuer den Bewerbungs-Dialog. Der Entwurf stand als
  // Literal direkt am Karten-Knopf; ihn im Fit-Dialog noch einmal
  // hinzuschreiben waere die zweite Fassung derselben Sache — das Muster,
  // das dieses Projekt achtmal gekostet hat (#963, #913, #976, #987,
  // #991, #992, #994, #1008).
  function openApplicationDialog(job) {
    setApplicationDialog({
      open: true,
      draft: {
        job_hash: job.hash,
        title: job.title || "",
        company: job.company || "",
        url: job.url || "",
        // G58 (#1087 C6): die Vorgabe aus #981 gilt auch hier — vorher
        // stand an dieser Stelle "beworben", und der Auto-Nachfass lief los.
        status: VORGABE_STATUS,
        applied_at: "",
        notes: "",
      },
    });
  }

  async function togglePin(job) {
    try {
      const result = await putJson(`/api/jobs/${job.hash}/pin`, {});
      const newPinned = result.is_pinned;
      startTransition(() => {
        setJobs((cur) => cur.map((j) => String(j.hash) === String(job.hash) ? { ...j, is_pinned: newPinned ? 1 : 0 } : j));
      });
      refreshChrome({ quiet: true });
      pushToast(newPinned ? "Stelle angepinnt." : "Pin entfernt.", "success");
    } catch (error) {
      pushToast(`Pin-Aktion fehlgeschlagen: ${error.message}`, "danger");
    }
  }

  async function saveScore(job) {
    const score = Math.max(0, Math.min(100, Math.round(Number(editingScoreValue) || 0)));
    try {
      await putJson(`/api/jobs/${job.hash}/score`, { score });
      setEditingScoreHash("");
      setEditingScoreValue("");
      startTransition(() => {
        setJobs((cur) => cur.map((j) => String(j.hash) === String(job.hash) ? { ...j, score } : j));
      });
      refreshChrome({ quiet: true });
      pushToast(`Punkte auf ${score} gesetzt.`, "success");
    } catch (error) {
      pushToast(`Punkte konnten nicht gespeichert werden: ${error.message}`, "danger");
    }
  }

  // #1010: die Ausgeblendet-Ansicht ist das Protokoll. Sortiert wird nach
  // dem Zeitpunkt der AUSSORTIERUNG — `updated_at` taugt dafuer nicht,
  // die Spalte fasst jede Score-Neuberechnung an. Zeitfenster und diese
  // Sortierung rechnet seit v1.7.93 der Server (#1030). Im Browser war die
  // Sortierung ohnehin wirkungslos: die Liste wurde danach ein zweites Mal
  // nach dem gewaehlten Kriterium sortiert, und das war fast immer der
  // Score — die Reihenfolge nach Zeitpunkt hielt nur bei gleichem Score.
  const ohneZeitpunkt = ausgeblendetMeta.ohne_zeitpunkt;

  if (loading && !einmalGeladen) return <LoadingPanel label="Stellen werden geladen..." />;

  // v1.7.93 (#1030 AK 6): die Auswahllisten kommen vom Server und
  // beschreiben die ganze Ansicht. Vorher entstanden sie aus den geladenen
  // aktiven plus allen ausgeblendeten Stellen — ein Wert konnte fehlen,
  // obwohl aktive Stellen ihn tragen. #1023: `unbekannt` laesst der
  // Server weg, es gehoert nicht in eine Auswahl, die etwas einschraenkt.
  const ansichtMeta = filters.view === "active" ? aktivMeta : ausgeblendetMeta;
  const sourceOptions = ansichtMeta.optionen.source;
  const remoteOptions = ansichtMeta.optionen.remote;
  const employmentTypeOptions = ansichtMeta.optionen.employment_type;
  const umfangOptions = ansichtMeta.optionen.arbeitsumfang;
  const currentList = filters.view === "active" ? jobs : dismissedJobs;
  // #1022: die vier Kennzahlen der Kopfzeile beschreiben den BESTAND.
  // Bis v1.7.82 rechneten sie ueber die geladene Seite — und weil nach
  // Score sortiert wird, waren das immer die besten: Durchschnittsscore
  // 13,82 ueber die ersten 20 gegen 3,59 ueber alle 1.110 (gemessen vom
  // Melder). Eine Kennzahl, die sich beim Blaettern aendert, misst das
  // Blaettern.
  const kennzahlenQuelle = kennzahlenBasis.length ? kennzahlenBasis : jobs;
  const scoredActiveJobs = kennzahlenQuelle.filter((job) => Number(job?.score || 0) > 0);
  // #1030: ueber den Bestand gezaehlt — der Hinweis sprach von "aktiven
  // Stellen" und zaehlte nur die geladenen.
  const jobsWithoutDescriptionCount = aktivMeta.ohne_beschreibung;
  const salaryMetrics = buildAnnualSalaryMetrics(kennzahlenQuelle);
  const jobsWithSalary = Number(salaryMetrics.jobsWithSalary || 0);
  const salaryEstimated = Boolean(salaryMetrics.allEstimated);
  const salaryCount = Number(salaryMetrics.annualBasisCount || 0);
  // #1200 B1: dieselbe Rechnung wie im Dashboard — Number(null) ist 0, und
  // ohne Gehaltsangabe stand hier "0 EUR" bzw. "0 – 0 EUR". Bandbreite =
  // echte Spanne, nicht Durchschnitt der Spannen (beta.32).
  const gehaltsKachel = gehaltsKacheln(salaryMetrics, "Keine Angabe");
  const latestJobUpdate = (currentList.length ? currentList : jobs).reduce(
    (latest, job) => {
      const raw = job.updated_at || job.found_at || "";
      const timestamp = Date.parse(raw);
      if (Number.isNaN(timestamp)) return latest;
      if (timestamp > latest.timestamp) return { raw, timestamp };
      return latest;
    },
    { raw: "", timestamp: -Infinity }
  ).raw;
  const averageScore = scoredActiveJobs.length
    ? Math.round(scoredActiveJobs.reduce((sum, job) => sum + Number(job.score || 0), 0) / scoredActiveJobs.length)
    : 0;
  // v1.7.93 (#1030): die Liste kommt gefiltert und sortiert vom SERVER.
  // Bis v1.7.92 stand hier `currentList.filter(...).sort(...)` ueber die
  // GELADENEN Stellen — beim Melder fand "buchhaltung" 5 statt 209, und
  // "Score aufst." begann bei 12, obwohl der niedrigste Score 0 war. Die
  // Regeln (Umfang "beides", Pflichttreffer vor Datenguete vor Kriterium,
  // beworbene, Pruefstand, belegtes Gehalt) stehen jetzt allein in
  // `services/stellen_liste.py`.
  const filteredJobs = currentList;
  const listenTreffer = ansichtMeta.treffer;
  // #1158: in der Ansicht "Aktive" ist das Ganze die Zahl der OFFENEN Stellen — dieselbe Zahl wie im Menue
  // und im Tab. Nach "Filter zurücksetzen" ist die Liste so lang wie diese Zahl.
  const listenGesamt = filters.view === "active" ? ansichtMeta.offen : ansichtMeta.total;

  // v1.7.62 (#1008): wie viele Eintraege der ANSICHT die Filter gerade
  // unterdruecken. Seit #1030 zaehlt der Server ueber den Bestand — die
  // noch nicht geladenen Seiten sind keine "verborgenen" Stellen, weil
  // `treffer` sie schon enthaelt.
  const verborgeneStellen = filters.view === "active"
    ? ansichtMeta.offen_verborgen
    : Math.max(0, listenGesamt - listenTreffer);
  // #1052: der Anteil daran, der auf den Rahmenfilter geht. Er zaehlt
  // die Stellen, die ALLE anderen Filter passieren — sonst stuenden
  // dort Zeilen, die ohnehin nicht zu sehen waeren.
  const rahmenVerborgen = ansichtMeta.rahmen_verborgen;
  const schwelleVerborgen = ansichtMeta.schwelle_verborgen;
  const aktiveFilter = aktiveFilterBestimmen(filters, ansichtNamen);
  // #1158: JEDER wirksame Filter steht im Streifen, mit der Zahl der Stellen, die er allein verbirgt.
  const streifenFilter = mitZahlen(aktiveFilter, ansichtMeta.verborgen);
  const mehrereZugleich = filters.view === "active"
    ? mehrereFilter(ansichtMeta.offen_verborgen, ansichtMeta.verborgen)
    : 0;
  // G62: "Filter (n)" — die Suche ist kein Filter im Klappfeld.
  const filterAnzahl = aktiveFilter.filter((f) => f.schluessel !== "query").length;
  const visibleDescriptionGaps = filteredJobs.filter(jobNeedsDescriptionAttention).length;
  const jobsGuidance = (() => {
    // G63 (#1087 A6, C4): ohne Profil ist der naechste Schritt das Profil.
    if (!chrome.status?.has_profile) return ZUERST_PROFIL_STATUS;
    if (searchJob.running) {
      return {
        badge: "Läuft",
        tone: "sky",
        title: "Jobsuche wird gerade aktualisiert",
        description: searchJob.message || "Neue Treffer kommen laufend rein. Prüfe die Liste erst, wenn die Suche durch ist.",
      };
    }
    if (filters.view === "active" && jobsWithoutDescriptionCount > 0) {
      return {
        badge: "Punkte prüfen",
        tone: "amber",
        title: "Ein Teil der Punkte ist noch nicht belastbar",
        // C97 (#1087 C8): dieselbe Aussage wie nach dem Suchlauf.
        description: `${volltextText(jobsWithoutDescriptionCount, aktivMeta.total)}. Bis dahin sind ihre Punkte aus dem Titel geraten — prüfe diese Treffer vor einer Entscheidung gegen die Originalanzeige.`,
        actionLabel: filters.missingDescriptionOnly ? "Alle Stellen zeigen" : "Nur diese Stellen zeigen",
        action: () => setFilters((current) => ({ ...current, view: "active", missingDescriptionOnly: !current.missingDescriptionOnly })),
      };
    }
    if (filters.view === "active" && listenTreffer === 0 && filters.hideApplied && aktivMeta.treffer_mit_beworbenen > 0) {
      return {
        badge: "Filter",
        tone: "sky",
        title: "Alle sichtbaren Treffer sind nur wegen \"Beworbene ausblenden\" weg",
        description: "Für einen Vollcheck lohnt sich ein kurzer Blick auf bereits bearbeitete Stellen, bevor du unnötig neu suchst.",
        actionLabel: "Beworbene einblenden",
        action: () => setFilters((current) => ({ ...current, hideApplied: false })),
      };
    }
    // #1030 AK 5: nur, wenn im GANZEN Bestand nichts passt. Vorher genuegte
    // eine leere geladene Seite — und die Treffer lagen auf Seite zwei.
    if (filters.view === "active" && listenTreffer === 0 && listenGesamt > 0) {
      return {
        badge: "Filter",
        tone: "neutral",
        title: "Die aktuelle Filterkombination ist strenger als nötig",
        description: "Gerade passt kein Treffer mehr durch die Filter. Lockere zuerst die Auswahl, bevor du annimmst, dass nichts Passendes da ist.",
        actionLabel: "Filter zurücksetzen",
        action: () => setFilters((current) => ({
          ...current,
          ...FILTER_STANDARD,
          // Sortierung und Sicht sind keine Filter — sie unterdruecken
          // nichts und bleiben deshalb stehen.
          sort: current.sort,
          view: current.view,
        })),
      };
    }
    if (filters.view === "dismissed" && dismissedJobs.length > 0) {
      return {
        badge: "Review",
        tone: "neutral",
        title: "Aussortierte Stellen sind dein späteres Prüfregal",
        description: "Hier solltest du nur bewusst wiederherstellen, nicht wahllos zurückholen. Nutze die Gründe als Lernsignal für bessere Filter.",
      };
    }
    // #1365: ohne Besonderheit der Liste (Filter, Beschreibungen, Lauf) sagt die Zeile, was die gemeinsame Fuehrung
    // sagt (#1364) - keine eigene Stufe mehr ("Noch leer", "Auf Kurs", "Suche veraltet").
    const fuehrung = chrome.workspace?.readiness || {};
    return {
      badge: fuehrung.label || "Weiter",
      tone: readinessTone(fuehrung.tone),
      title: fuehrung.headline || "Deine Stellenliste",
      description: fuehrung.begruendung || "",
    };
  })();

  // Solange der Status noch unterwegs ist, weiss die Seite nicht, ob es ein Profil gibt, und sagt dazu nichts: der
  // Anfangszustand des Dashboards ist „kein Profil“, nicht „unbekannt“ (Befund des Prüfers, 11.10.2026: bei jedem
  // Start stand kurz „Zuerst dein Profil“ da, auch bei einem Menschen mit Profil).
  if (chrome.loading) return <LoadingPanel label="Stellen werden geladen..." />;

  // U6 (#1170): ohne Profil EINE Karte mit EINEM Knopf — keine Kennzahlen aus Nullen, keine Filter, keine Quellenkarte.
  if (!chrome.status?.has_profile) {
    return (
      <div id="page-stellen" className="page active">
        <h1 className="sr-only">Stellen</h1>
        <ZuerstProfil bereich="Stellen" />
      </div>
    );
  }

  // #1171 Baustein 5: der Suchstand steht in der Zeile des Listenkopfs, nicht in einer eigenen Zeile davor.
  const suchStatusText = searchJob.running
    ? `Jobsuche läuft${searchJob.progress > 0 ? ` (${Math.round(searchJob.progress)}%)` : ""}`
    : chrome.searchStatus?.last_search
      ? `Aktualisiert ${chrome.searchStatus.days_ago === 0 ? "heute" : chrome.searchStatus.days_ago === 1 ? "gestern" : `vor ${chrome.searchStatus.days_ago} Tagen`}`
      // #1266 B5: über vorhandenen Stellen nicht „Noch nie gesucht“ (Stellen entstehen auch ohne Suchlauf)
      : suchStandText({ stellenAnzahl: jobsTotal });

  return (
    <div id="page-stellen" className="page active">
      {/* beta.35: h1 sr-only — Top-Bar zeigt Breadcrumb */}
      <h1 className="sr-only">Stellen</h1>
      {/* v1.7.0-beta.29 (#594 Stufe 4): Adaptive UI-Hints */}
      <OnboardingHintBanner tab="stellen" />
      <AdaptiveHintBanner page="stellen" />
      {/* #1418 Stufe 3: lohnt sich die Stelle? */}
      <VideoVerweis thema="bewertung" zeile className="mb-3" />
      {/* Progress bar during job search (#210, #400) */}
      {searchJob.running && (
        <div className="mb-4 rounded-lg border border-sky/20 bg-sky/5 p-4">
          <div className="mb-2 flex items-center justify-between text-sm">
            <span className="flex items-center gap-2 font-medium text-sky">
              <span className="h-3 w-3 animate-spin rounded-full border-2 border-sky/30 border-t-sky" />
              {(() => {
                // #400: Parse source status from message for better display
                const msg = searchJob.message || "Jobsuche läuft...";
                const parts = msg.split(" | ");
                return parts[0];
              })()}
            </span>
            <span className="text-xs text-muted">{Math.round(searchJob.progress)}%</span>
          </div>
          <div className="h-2 overflow-hidden rounded-full bg-white/5">
            <div
              className="h-full rounded-full bg-sky transition-all duration-500 ease-out"
              style={{ width: `${Math.max(2, searchJob.progress)}%` }}
            />
          </div>
          {/* #400: Source progress summary */}
          {searchJob.message?.includes(" | ") && (
            <p className="mt-2 text-xs text-muted">{searchJob.message.split(" | ").slice(1).join(" — ")}</p>
          )}
        </div>
      )}

      {/* #1049 (G50): was der interne Lauf ueberspringt, und der Weg zu
          Claude. `anlass` laedt neu, sobald eine Suche startet oder endet. */}
      <BrowserHandoffKarte anlass={searchJob.running ? 1 : 0} />

      {/* #1365: der ganze Weg und der aktuelle Schritt - dieselbe Leiste wie auf der Startseite. */}
      <SchrittLeiste ort="stellen" satz={false} />

      {/* #1184 (d): Treffer aus Google-Benachrichtigungen sind noch keine Stellen - eingeklappt, mit der Suche nach dem Original. */}
      <StellenHinweise anlass={reloadKey} />

      <div className="grid gap-6">
        {/* #1171 Baustein 5 (Listen zuerst): Kennzahlen und Hinweis sind EINE Zeile, die aufklappt - die Liste beginnt im
            ersten Bildschirm. Der eine Hinweis mit seinem Knopf bleibt in der Zeile sichtbar. */}
        <ListenUebersicht
          id="stellen"
          zusammenfassung={`${jobsTotal} ${jobsTotal === 1 ? "aktive Stelle" : "aktive Stellen"}${scoredActiveJobs.length > 0 ? ` · Ø ${averageScore} Punkte` : ""}`}
          badge={<Badge tone={jobsGuidance.tone}>{jobsGuidance.badge}</Badge>}
          titel={jobsGuidance.title}
          status={suchStatusText}
          aktion={jobsGuidance.actionLabel ? (
            <Button size="sm" variant="secondary" onClick={jobsGuidance.action}>
              {jobsGuidance.actionLabel}
            </Button>
          ) : null}
        >
        {/* #1170 U16: vier Kennzahlen in EINER Zeile ab 1024 px (vorher erst ab 1280 px), zwei darunter. */}
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4" data-stellen-kennzahlen>
          <MetricCard
            // v1.7.62 (#1008 Befund 1): die Zahl war die LAENGE DER
            // ANGEZEIGTEN Liste. Die Ueberschrift versprach die Zahl der
            // aktiven Stellen — zwei Zeilen darunter stand dann "8 aktiv
            // gesamt, 7 durch Filter verborgen". Damals bekam die
            // Ueberschrift einen Wechsel, damit sie benennt, was die Zahl
            // zeigt.
            //
            // v1.7.83 (#1022): das war die falsche Haelfte. Der Wechsel
            // haengt an `verborgeneStellen`, und das zaehlt nur
            // FILTER-verborgene Stellen — **Paginierung loest ihn nicht
            // aus**, also genau den haeufigsten Fall nicht. Die Kachel
            // meldete "AKTIVE STELLEN 20" bei 1.110 aktiven und wurde
            // beim Blaettern zu 40, dann 60. Der Melder dazu: "ich hab
            // immer gedacht, es gibt nur zwanzig Stellen fuer mich."
            //
            // Die Kopfzeile ist eine BESTANDSANZEIGE. Sie zeigt deshalb
            // immer die Zahl der aktiven Stellen — auch im
            // Ausgeblendet-Tab, wo vorher "AKTIVE STELLEN 54" ueber
            // ausgeblendeten Stellen stand. Was gerade sichtbar ist,
            // steht in der Notiz.
            label="Aktive Stellen"
            value={jobsTotal}
            note={(() => {
              // beta.26 / User-Feedback: Differenzierung zwischen
              //   - mit Bewerbung (echte applications, appliedJobHashes)
              //   - aussortiert (dismissed via "passt nicht")
              //   - anders ausgefiltert (UI-Filter, Score, etc.)
              // statt pauschal "X mit Bewerbung" wie vorher.
              // #702: jobsTotal zaehlt nur AKTIVE Stellen — Bewerbungen und
              // aussortierte sind eigene Mengen. Die alte Klammer-Form
              // ("2 gesamt (6 mit Bewerbung, 1676 aussortiert)") las sich wie
              // Teilmengen und war damit unsinnig. Jetzt entkoppelt.
              const withApplication = appliedJobHashes.size;
              const dismissedCount = aussortiertGesamt || dismissedJobs.length;
              // #1030: die Kachel beschreibt die AKTIVEN Stellen — also zaehlt
              // sie auch deren Filtertreffer, nicht die der gerade offenen
              // Ansicht und nicht die der geladenen Seite.
              const durchFilterVerborgen = aktivMeta.offen_verborgen;
              const parts = [];
              // #1022 AK 6: bei aktivem Filter gehoert die Einschraenkung
              // in die Notiz — die Kachel selbst bleibt beim Bestand.
              if (durchFilterVerborgen > 0) parts.push(`${aktivMeta.treffer} Stellen, ${durchFilterVerborgen} durch Filter ausgeblendet`);
              if (withApplication > 0) parts.push(`${withApplication} mit Bewerbung`);
              if (dismissedCount > 0) parts.push(`${dismissedCount} aussortiert`);
              if (parts.length > 0) return parts.join(" · ");
              return jobsWithSalary > 0
                ? `${jobsWithSalary} mit Gehalt${salaryEstimated ? " (geschätzt)" : ""}`
                : "Keine Gehaltsdaten";
            })()}
            tone="success"
          />
          <MetricCard
            label={`Gehaltsdurchschnitt${salaryEstimated ? " (geschätzt)" : ""}`}
            value={gehaltsKachel.durchschnittText}
            note={grundlagenText(salaryMetrics)}
            tone="success"
          />
          <MetricCard
            label={`Gehaltsbandbreite${salaryEstimated ? " (geschätzt)" : ""}`}
            value={gehaltsKachel.bandText}
            note={salaryCount > 0
              ? `Niedrigster bis höchster Wert über ${salaryCount} ${salaryCount === 1 ? "Stelle" : "Stellen"}`
              : "Echte Min/Max-Spanne über alle Stellen"}
            tone="success"
          />
          <MetricCard
            label="Durchschnitt Punkte"
            value={averageScore}
            note={scoredActiveJobs.length > 0 ? `${scoredActiveJobs.length} bewertete Treffer` : "Noch keine bewerteten Treffer"}
            tone="sky"
          />
        </div>

        <div className="min-w-0" data-stellen-hinweis>
          <h2 className="text-base font-semibold text-ink">{jobsGuidance.title}</h2>
          <p className="mt-1 max-w-3xl text-sm text-muted">{jobsGuidance.description}</p>
          {visibleDescriptionGaps > 0 ? (
            <p className="mt-1 text-xs text-muted">{visibleDescriptionGaps} Treffer im aktuellen Blick brauchen erst mehr Beschreibung.</p>
          ) : null}
        </div>
        </ListenUebersicht>

        <Card className="rounded-2xl !py-3">
          {/* Row 1: Search bar + counter */}
          <div className="flex items-center gap-3">
            <div className="relative min-w-0 flex-1">
              <Search className="pointer-events-none absolute left-4 top-1/2 -translate-y-1/2 text-muted" size={16} />
              <TextInput
                className="w-full !rounded-xl !pl-11 !pr-10"
                value={filters.query}
                onChange={(event) => setFilters((current) => ({ ...current, query: event.target.value }))}
                placeholder="Titel, Firma oder Schlagwort suchen..."
              />
              {filters.query && (
                <button aria-label="Suche leeren"
                  type="button"
                  className="absolute right-3 top-1/2 -translate-y-1/2 text-muted hover:text-ink"
                  onClick={() => setFilters((current) => ({ ...current, query: "" }))}
                >
                  <X size={16} />
                </button>
              )}
            </div>
            <span className="shrink-0 text-[12px] tabular-nums text-muted">
              {/* #1030 AK 4: Treffer im BESTAND der Ansicht / Bestand. */}
              {listenTreffer} / {listenGesamt}
            </span>
            {/* G62 (#1087 E3): die Seitengroesse ist weg — die Liste laedt
                beim Scrollen nach (#1030). Statt 15 Filterelementen steht
                hier "Filter (n)"; die Vorgaben bleiben, stehen aber
                zusammengefasst darunter. */}
            <Button
              size="sm"
              variant={filterAnzahl > 0 ? "secondary" : "ghost"}
              data-filter-knopf
              aria-expanded={filterOffen}
              onClick={() => setFilterOffen((o) => !o)}
            >
              <SlidersHorizontal size={15} />
              {`Filter (${filterAnzahl})`}
            </Button>
            {/* #1112: die ganze Liste gegen das Profil — ein Prompt aus der
                Registry, derselbe Text wie /stellen_abgleich. */}
            {filters.view !== "dismissed" ? (
              <Button
                size="sm"
                variant="ghost"
                data-stellen-abgleich
                title="Kopiert eine Anleitung für Claude: jede Stelle gegen dein Profil prüfen, einordnen und begründen"
                onClick={() => copyPrompt("/stellen_abgleich")}
              >
                <MitClaude size={14}>Liste abgleichen</MitClaude>
              </Button>
            ) : null}
            {/* Sortierung */}
            <SelectInput
              className="!h-9 !min-h-0 !w-auto !rounded-xl !border-white/5 !bg-white/[0.03] !pl-3 !pr-3 !py-0 !text-[13px] !text-muted"
              value={filters.sort}
              onChange={(event) => setFilters((current) => ({ ...current, sort: event.target.value }))}
            >
              {filters.view === "dismissed" ? (
                <option value="dismissed_desc">Zuletzt aussortiert</option>
              ) : null}
              {/* #1052: die Zahl heisst Fachwert — sie misst die
                  Anzeige, nicht die Rahmenbedingungen. Der Parameter
                  bleibt `score_desc`: er ist ein Vertrag mit dem
                  Server, und das Etikett ist eine Beschriftung. */}
              <option value="score_desc">Punkte absteigend</option>
              <option value="score_asc">Punkte aufsteigend</option>
              <option value="salary_desc">Gehalt abst.</option>
              {/* #1032: nach dem Erstfund. Bewusst nicht nach dem
                  Veroeffentlichungsdatum — das liefert nur eine Quelle. */}
              <option value="found_desc">Neueste zuerst</option>
              <option value="found_asc">Älteste zuerst</option>
              <option value="company">Firma A–Z</option>
              <option value="title">Titel A–Z</option>
            </SelectInput>

          </div>

          {/* Row 2: Filter chips row */}
          <div className="mt-2.5 flex flex-wrap items-center gap-2.5">
            {/* View toggle */}
            <div className="grid grid-cols-2 overflow-hidden rounded-xl border border-white/5 bg-white/[0.03]">
              {/* #1022 AK 3+4: beide Tabs nennen ihre Menge, damit VOR
                  dem Klick erkennbar ist, was dahinter liegt. Die Zahlen
                  tragen die Toene, die das Dashboard ohnehin fuehrt —
                  Tuerkis fuer den Bestand, mit dem man arbeitet, Rot fuer
                  den Stapel, der aussortiert wurde. Beide Tokens gibt es
                  bereits; der Farbklassen-Guard aus #964 laesst nur
                  vorhandene durch. */}
              {[
                ["active", "Aktive", jobsTotal, "text-teal"],
                ["dismissed", "Aussortiert", aussortiertGesamt || dismissedJobs.length, "text-coral"],
              ].map(([value, label, menge, tonKlasse]) => (
                <button
                  key={value}
                  type="button"
                  className={cn(
                    "px-4 py-2 text-center text-[13px] font-medium outline-none transition-colors",
                    filters.view === value
                      ? "bg-white/[0.08] text-ink"
                      : "text-muted hover:bg-white/[0.03] hover:text-muted"
                  )}
                  // #1010/#1030: das Protokoll ordnet nach dem Zeitpunkt der
                  // Aussortierung. Beim Wechsel wird die Vorgabe mitgenommen
                  // — sichtbar in der Sortierauswahl, nicht still.
                  onClick={() => setFilters((current) => ({
                    ...current,
                    view: value,
                    sort: value === "dismissed" && current.sort === "score_desc"
                      ? "dismissed_desc"
                      : value === "active" && current.sort === "dismissed_desc"
                        ? "score_desc"
                        : current.sort,
                  }))}
                >
                  {label}{" "}
                  <span className={cn("tabular-nums font-semibold", tonKlasse)}>({menge})</span>
                </button>
              ))}
            </div>

            {/* G62: die wirkenden Filter in einem Satz — auch wenn das
                Klappfeld zu ist. Ein Filter, den niemand sieht, war #1008. */}
            {filterAnzahl > 0 ? (
              <span data-filter-zusammenfassung className="text-[12px] text-muted">
                {aktiveFilter.filter((f) => f.schluessel !== "query").map((f) => f.text).join(" · ")}
              </span>
            ) : null}
            {/* #1171 Baustein 5: stand als eigene Zeile ueber der Liste (34 px, bevor die erste Stelle beginnt). */}
            <span className="ml-auto text-[12px] text-muted" data-stellen-zuletzt>
              Zuletzt aktualisiert: {latestJobUpdate ? formatDateTime(latestJobUpdate) : "Keine Angabe"}
            </span>
          </div>

          {filterOffen ? (
          <div data-filter-feld className="mt-3 flex flex-wrap items-center gap-2.5 border-t border-white/[0.06] pt-3">
            {/* Inline filter selects */}
            <div className="group inline-flex items-center gap-1.5">
              <SelectInput
                className={cn(
                  "!h-9 !min-h-0 !w-auto !rounded-xl !pl-3 !pr-3 !py-0 !text-[13px]",
                  filters.source
                    ? "!border-teal/20 !bg-teal/8 !text-teal"
                    : "!border-white/5 !bg-white/[0.03] !text-muted"
                )}
                value={filters.source}
                onChange={(event) => setFilters((current) => ({ ...current, source: event.target.value }))}
              >
                <option value="">Alle Quellen</option>
                {sourceOptions.map((source) => (
                  <option key={source} value={source}>{quelleText(source)}</option>
                ))}
              </SelectInput>
              {filters.source && (
                <button aria-label="Filter Quelle entfernen" type="button" onClick={() => setFilters(f => ({ ...f, source: "" }))} className="text-muted hover:text-ink transition-colors"><X size={14} /></button>
              )}
            </div>

            <div className="group inline-flex items-center gap-1.5">
              <SelectInput
                className={cn(
                  "!h-9 !min-h-0 !w-auto !rounded-xl !pl-3 !pr-3 !py-0 !text-[13px]",
                  filters.remote
                    ? "!border-teal/20 !bg-teal/8 !text-teal"
                    : "!border-white/5 !bg-white/[0.03] !text-muted"
                )}
                value={filters.remote}
                onChange={(event) => setFilters((current) => ({ ...current, remote: event.target.value }))}
              >
                <option value="">Remote: Alle</option>
                {remoteOptions.map((r) => (
                  <option key={r} value={r}>{r}</option>
                ))}
              </SelectInput>
              {filters.remote && (
                <button aria-label="Filter Arbeitsmodell entfernen" type="button" onClick={() => setFilters(f => ({ ...f, remote: "" }))} className="text-muted hover:text-ink transition-colors"><X size={14} /></button>
              )}
            </div>

            <div className="group inline-flex items-center gap-1.5">
              <div className={cn(
                "flex items-center gap-1.5 rounded-xl border px-3 py-1.5 transition-colors",
                minScoreGesetzt(filters.minScore)
                  ? "border-teal/20 bg-teal/8"
                  : "border-white/5 bg-white/[0.03]"
              )}>
                <span className={cn("text-[13px]", minScoreGesetzt(filters.minScore) ? "text-teal" : "text-muted")}>Punkte ≥</span>
                <input
                  type="number"
                  aria-label="Mindestpunkte (leer = keine Untergrenze, auch 0 und negative Werte gelten)"
                  placeholder="–"
                  className={cn(
                    "w-14 rounded-md border bg-white/[0.04] text-center text-[13px] font-medium outline-none [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none",
                    minScoreGesetzt(filters.minScore)
                      ? "border-teal/30 text-teal focus:border-teal/50"
                      : "border-white/10 text-muted focus:border-teal/40"
                  )}
                  value={filters.minScore}
                  onChange={(event) => setFilters((current) => ({ ...current, minScore: event.target.value }))}
                />
                {minScoreGesetzt(filters.minScore) && Number(ansichtMeta.verborgen?.min_score) > 0 ? (
                  <span className="text-[12px] text-teal">({ansichtMeta.verborgen.min_score})</span>
                ) : null}
              </div>
              {minScoreGesetzt(filters.minScore) && (
                <button aria-label="Filter Mindestpunkte entfernen" type="button" onClick={() => setFilters(f => ({ ...f, minScore: FILTER_STANDARD.minScore }))} className="text-muted hover:text-ink transition-colors"><X size={14} /></button>
              )}
            </div>

            <div className="group inline-flex items-center gap-1.5">
              <button
                type="button"
                className={cn(
                  "flex items-center gap-1.5 rounded-xl border px-3 py-2 text-[13px] font-medium transition-colors",
                  filters.salaryOnly
                    ? "border-teal/20 bg-teal/8 text-teal"
                    : "border-white/5 bg-white/[0.03] text-muted hover:bg-white/[0.05] hover:text-muted"
                )}
                onClick={() => setFilters((current) => ({ ...current, salaryOnly: !current.salaryOnly }))}
              >
                Nur mit Gehalt
              </button>
              {filters.salaryOnly && (
                <button aria-label="Filter Gehalt entfernen" type="button" onClick={() => setFilters(f => ({ ...f, salaryOnly: false }))} className="text-muted hover:text-ink transition-colors"><X size={14} /></button>
              )}
            </div>

            {/* #1007/#948: nach dem Pruefstand filtern. "Noch nicht
                beurteilt" ist kein Urteil — und wer sichtet, braucht
                die Gegenrichtung: da weitermachen, wo man aufgehoert
                hat. Ein Auswahlfeld statt zweier Schalter, damit es
                nicht zwei Einstellungen fuer dieselbe Frage gibt
                (#988). */}
            <div className="group inline-flex items-center gap-1.5">
              <SelectInput
                className={cn(
                  "!h-9 !min-h-0 !w-auto !rounded-xl !pl-3 !pr-3 !py-0 !text-[13px]",
                  filters.pruefstand
                    ? "!border-teal/20 !bg-teal/8 !text-teal"
                    : "!border-white/5 !bg-white/[0.03] !text-muted"
                )}
                value={filters.pruefstand}
                onChange={(event) => setFilters((current) => ({ ...current, pruefstand: event.target.value }))}
              >
                <option value="">Prüfstand: alle</option>
                <option value="ungeprueft">Nur ungeprüfte</option>
                <option value="gesichtet">Nur angesehene ohne Bewertung</option>
                <option value="beurteilt">Nur beurteilte</option>
              </SelectInput>
              {filters.pruefstand && (
                <button aria-label="Filter Prüfstand entfernen" type="button" onClick={() => setFilters(f => ({ ...f, pruefstand: "" }))} className="text-muted hover:text-ink transition-colors"><X size={14} /></button>
              )}
            </div>

            {/* #1308: die Sprache der Anzeige; #1307: eine gespeicherte Ansicht. Eigene Komponenten
                (components/StellenFilterAuswahl.jsx), gefiltert wird auf dem Server. */}
            <div className="group inline-flex items-center gap-1.5">
              <SprachFilter wert={filters.sprache} onChange={(wert) => setFilters((current) => ({ ...current, sprache: wert }))} />
              {filters.sprache && (
                <button aria-label="Filter Sprache entfernen" type="button" onClick={() => setFilters(f => ({ ...f, sprache: "" }))} className="text-muted hover:text-ink transition-colors"><X size={14} /></button>
              )}
            </div>
            <div className="group inline-flex items-center gap-1.5">
              <AnsichtAuswahl wert={filters.ansicht} onNamen={setAnsichtNamen} onChange={(wert) => setFilters((current) => ({ ...current, ansicht: wert }))} />
              {filters.ansicht && (
                <button aria-label="Ansicht entfernen" type="button" onClick={() => setFilters(f => ({ ...f, ansicht: "" }))} className="text-muted hover:text-ink transition-colors"><X size={14} /></button>
              )}
            </div>

            {/* Employment Type Filter (#83) */}
            {employmentTypeOptions.length > 1 && (
              <SelectInput
                className="!h-9 !min-h-0 !w-auto !rounded-xl !border-white/5 !bg-white/[0.03] !pl-3 !pr-3 !py-0 !text-[13px] !text-muted"
                value={filters.employmentType}
                onChange={(e) => setFilters((f) => ({ ...f, employmentType: e.target.value }))}
              >
                <option value="">Alle Anstellungsformen</option>
                {employmentTypeOptions.map((t) => (
                  <option key={t} value={t}>{ANSTELLUNGSFORM_TEXT[t] || t}</option>
                ))}
              </SelectInput>
            )}

            {/* #1023: der zweite Filter — der UMFANG. Kombinierbar mit
                dem darueber ("alle Festanstellungen, davon Teilzeit").
                Er filtert die ANZEIGE und sortiert nichts aus: der
                Umfang steht bei den meisten Stellen gar nicht da.
                "Voll- oder Teilzeit" erscheint deshalb auch unter
                "Teilzeit" — eine Stelle, die beides anbietet, ist eine
                Teilzeitstelle fuer jemanden, der Teilzeit sucht. */}
            {umfangOptions.length > 1 && (
              <SelectInput
                className="!h-9 !min-h-0 !w-auto !rounded-xl !border-white/5 !bg-white/[0.03] !pl-3 !pr-3 !py-0 !text-[13px] !text-muted"
                value={filters.arbeitsumfang}
                onChange={(e) => setFilters((f) => ({ ...f, arbeitsumfang: e.target.value }))}
              >
                <option value="">Jeder Umfang</option>
                {umfangOptions.map((t) => (
                  <option key={t} value={t}>{UMFANG_TEXT[t] || t}</option>
                ))}
              </SelectInput>
            )}

            {/* Hide Applied Toggle (#83) */}
            <button
              type="button"
              className={cn(
                "flex items-center gap-1.5 rounded-xl border px-3 py-2 text-[13px] font-medium transition-colors",
                filters.hideApplied
                  ? "border-sky/20 bg-sky/8 text-sky"
                  : "border-white/5 bg-white/[0.03] text-muted hover:bg-white/[0.05] hover:text-muted"
              )}
              onClick={() => setFilters((f) => ({ ...f, hideApplied: !f.hideApplied }))}
            >
              <EyeOff size={14} />
              Beworbene ausblenden
              {filters.hideApplied && Number(ansichtMeta.verborgen?.beworbene_ausblenden) > 0 ? (
                <span className="text-[12px] text-sky">({ansichtMeta.verborgen.beworbene_ausblenden})</span>
              ) : null}
            </button>

            {/* #1052: der Rahmenfilter (seit #1158 beim Oeffnen AUS). Die
                Zahl steht daneben, sobald er etwas ausblendet. Ein
                Filter, der etwas verbirgt und schweigt, hat beim Melder
                sieben von acht Stellen verschwinden lassen (#1008). */}
            <button
              type="button"
              className={cn(
                "flex items-center gap-1.5 rounded-xl border px-3 py-2 text-[13px] font-medium transition-colors",
                filters.rahmenAusblenden
                  ? "border-coral/20 bg-coral/8 text-coral"
                  : "border-white/5 bg-white/[0.03] text-muted hover:bg-white/[0.05] hover:text-muted"
              )}
              title="Blendet Stellen aus, deren Rahmenbedingungen BELEGT nicht passen — zu weit entfernt, unter dem Gehaltsminimum oder falsche Vertragsform. Ungeprüfte Angaben bleiben stehen."
              onClick={() => setFilters((f) => ({ ...f, rahmenAusblenden: !f.rahmenAusblenden }))}
            >
              <ThumbsDown size={14} />
              Rahmen passt nicht ausblenden
              {filters.rahmenAusblenden && rahmenVerborgen > 0 ? (
                <span className="text-[12px] text-coral">({rahmenVerborgen})</span>
              ) : null}
            </button>

            {/* #1082: die Score-Schwelle. Sie vergleicht den FACHWERT —
                Entfernung, Remote und Gehalt blenden hier nichts aus,
                das tut allein der Rahmenfilter daneben. */}
            <button
              type="button"
              className={cn(
                "flex items-center gap-1.5 rounded-xl border px-3 py-2 text-[13px] font-medium transition-colors",
                filters.schwelleAusblenden
                  ? "border-coral/20 bg-coral/8 text-coral"
                  : "border-white/5 bg-white/[0.03] text-muted hover:bg-white/[0.05] hover:text-muted"
              )}
              title="Blendet Stellen aus, deren Punkte unter deiner Schwelle (Einstellungen) liegen. Entfernung, Remote-Anteil und Gehalt zählen dabei nicht."
              onClick={() => setFilters((f) => ({ ...f, schwelleAusblenden: !f.schwelleAusblenden }))}
            >
              <EyeOff size={14} />
              Unter Schwelle ausblenden
              {filters.schwelleAusblenden && schwelleVerborgen > 0 ? (
                <span className="text-[12px] text-coral">({schwelleVerborgen})</span>
              ) : null}
            </button>

            <div className="group inline-flex items-center gap-1.5">
              <button
                type="button"
                className={cn(
                  "flex items-center gap-1.5 rounded-xl border px-3 py-2 text-[13px] font-medium transition-colors",
                  filters.missingDescriptionOnly
                    ? "border-amber/20 bg-amber/8 text-amber"
                    : "border-white/5 bg-white/[0.03] text-muted hover:bg-white/[0.05] hover:text-muted"
                )}
                onClick={() => setFilters((current) => ({ ...current, missingDescriptionOnly: !current.missingDescriptionOnly }))}
              >
                Nur ohne Beschreibung
              </button>
              {filters.missingDescriptionOnly && (
                <button aria-label="Filter fehlende Beschreibung entfernen" type="button" onClick={() => setFilters((current) => ({ ...current, missingDescriptionOnly: false }))} className="text-muted hover:text-ink transition-colors"><X size={14} /></button>
              )}
            </div>

            {/* #1158 Punkt 5: eine ausdruecklich gesetzte Voreinstellung. „Filter zuruecksetzen“ bleibt davon unberuehrt und zeigt
                ALLE offenen Stellen. */}
            <div className="ml-auto flex flex-wrap items-center gap-2" data-filter-voreinstellung>
              <span className="text-[12px] text-muted">
                {voreinstellung
                  ? "Beim Öffnen von PBP gilt deine Voreinstellung."
                  : "Ohne Voreinstellung gilt beim Öffnen, wie du die Liste verlassen hast."}
              </span>
              {voreinstellung && !voreinstellungGilt(filters, voreinstellung, FILTER_STANDARD) ? (
                <button
                  type="button"
                  className="rounded-xl border border-white/5 bg-white/[0.03] px-3 py-2 text-[13px] font-medium text-muted transition-colors hover:bg-white/[0.05] hover:text-ink"
                  onClick={() => setFilters((aktuell) => filterAusVoreinstellung(voreinstellung, FILTER_STANDARD, aktuell))}
                >
                  Zur Voreinstellung
                </button>
              ) : null}
              {!voreinstellungGilt(filters, voreinstellung, FILTER_STANDARD) ? (
                <button
                  type="button"
                  className="rounded-xl border border-white/5 bg-white/[0.03] px-3 py-2 text-[13px] font-medium text-muted transition-colors hover:bg-white/[0.05] hover:text-ink"
                  title="Merkt die Filter und die Sortierung, die jetzt gelten, als Voreinstellung. Sie gelten bei jedem Öffnen von PBP."
                  onClick={voreinstellungSpeichern}
                >
                  Als Voreinstellung speichern
                </button>
              ) : null}
              {voreinstellung ? (
                <button
                  type="button"
                  className="rounded-xl border border-white/5 bg-white/[0.03] px-3 py-2 text-[13px] font-medium text-muted transition-colors hover:bg-white/[0.05] hover:text-ink"
                  onClick={voreinstellungAufheben}
                >
                  Voreinstellung aufheben
                </button>
              ) : null}
            </div>


          </div>
          ) : null}
        </Card>

        <div className="grid gap-4">
          {/* v1.7.62 (#1008 Befund 1, AK 2 und 3): zeigt die Liste
              weniger als der Zaehler, gehoert der Grund UEBER die Liste
              — nicht in eine Kennzahl-Notiz daneben. Der Melder hat die
              Anwendung fuer defekt gehalten und mehrfach neu geladen.
              Ein Filter, der Eintraege unterdrueckt, muss sichtbar und
              mit einem Klick aufhebbar sein. */}
          {/* #1010: der Einstieg ins Protokoll. Ohne Zeitfenster ist eine
              Liste mit ueber 2.000 Eintraegen ein Archiv, kein
              Rueckholweg — gesucht wird "was habe ich gerade
              weggeklickt". */}
          {filters.view === "dismissed" && (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border border-white/5 bg-white/[0.03] px-3 py-2">
              <span className="text-[13px] text-muted">Aussortiert</span>
              <div className="inline-flex items-center gap-1">
                {[["heute", "heute"], ["7tage", "7 Tage"], ["30tage", "30 Tage"], ["alle", "alle"]].map(([wert, label]) => (
                  <button
                    key={wert}
                    type="button"
                    onClick={() => setDismissWindow(wert)}
                    className={cn(
                      "rounded-lg border px-2 py-1 text-[12px] font-medium transition-colors",
                      dismissWindow === wert
                        ? "border-teal/20 bg-teal/8 text-teal"
                        : "border-white/5 bg-white/[0.03] text-muted hover:text-muted"
                    )}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <span className="text-[12px] text-muted">
                {listenTreffer} von {listenGesamt}
              </span>
              {dismissWindow !== "alle" && ohneZeitpunkt > 0 && (
                <span className="text-[12px] text-muted">
                  · {ohneZeitpunkt} ohne Zeitpunkt (vor v1.7.64 aussortiert) — nur unter „alle"
                </span>
              )}
            </div>
          )}

          {/* #1324: alte Notizen hinter "---" ueber alle Stellen auf einmal verschieben (Vorschau, dann ein Klick). */}
          <AlteNotizenSammel key={`alte-notizen-${reloadKey}`} onFertig={() => loadPage({ silent: true })} />

          {verborgeneStellen > 0 && (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border border-amber/30 bg-amber/[0.06] px-3 py-2">
              <span className="text-[13px] text-amber">
                {verborgeneStellen} {verborgeneStellen === 1 ? "Stelle ist" : "Stellen sind"} durch Filter ausgeblendet
                {streifenFilter.length > 0 && (
                  <span className="text-amber"> · {streifenFilter.map((f) => f.text).join(" · ")}</span>
                )}
                {mehrereZugleich > 0 && (
                  <span className="text-amber"> · {mehrereZugleich} durch mehrere Filter zugleich</span>
                )}
              </span>
              <button
                type="button"
                className="rounded-lg border border-amber/40 px-2 py-1 text-[12px] font-medium text-amber transition-colors hover:bg-amber/10"
                onClick={() => setFilters((current) => ({
                  ...current,
                  ...FILTER_STANDARD,
                  sort: current.sort,
                  view: current.view,
                }))}
              >
                Filter zurücksetzen
              </button>
            </div>
          )}
          {filteredJobs.length ? (
            filteredJobs.map((job, index) => (
              <Fragment key={job.hash}>
              {/* #1116: unter der Schwelle heisst "am Ende", nicht "weg". Der
                  Trenner zeigt den Uebergang, damit er nicht wie ein
                  Sortierfehler aussieht (lib/stellenFilter.js). */}
              {istSchwellenTrenner(filteredJobs, index) ? (
                <div
                  className="flex items-center gap-3 py-1 text-[12px] text-muted"
                  data-schwellen-trenner
                  title="Die Punkte messen deine Suchbegriffe, nicht ob du passt. Die Stellen darunter sind nicht aussortiert."
                >
                  <span className="h-px flex-1 bg-white/10" />
                  {schwellenTrennerText(ansichtMeta.unter_schwelle_anzahl)}
                  <span className="h-px flex-1 bg-white/10" />
                </div>
              ) : null}
              <Card
                id={jobCardElementId(job.hash)}
                data-stellenkarte
                className={cn(
                  "flex flex-col rounded-xl transition-[border-color,box-shadow,background-color] duration-300",
                  highlightedJobHash === String(job.hash) && "job-card-highlight",
                  job.is_pinned && "border-amber/20 bg-amber/[0.02]",
                  // #1301 (vorher beta.26: nur Freelance, violett): jede
                  // Anstellungsform faerbt den Rand dezent, aus EINER Tabelle
                  // (lib/stellenAngaben.js). Angepinnt hat Vorrang (amber);
                  // die Form bleibt dann am Abzeichen erkennbar.
                  !job.is_pinned && anstellungsformMarke(job.employment_type).karte
                )}
              >
                <div className="flex-1 space-y-3">
                  {/* G62 (#1087 C2): EINE Kernaussage (fachliche Passung:
                      das gelesene Urteil, sonst der Fach-Daumen), EIN Grund
                      in Klartext, dazu der Rahmen-Daumen. Kennung, Quelle,
                      Punkte-Details, Pruefstand und Datenguete stehen in den
                      Details bzw. im Menue "Für Claude kopieren". */}
                  <div className="flex flex-wrap items-center gap-2">
                    {job.is_pinned ? <Badge tone="amber"><Pin size={12} className="inline -mt-0.5" /> Angepinnt</Badge> : null}
                    {/* #1266 B4: EIN Satz statt Kern- und Rahmen-Abzeichen ("Trifft deine Suchbegriffe mittel ·
                        Entfernung unbekannt"); die Begruendung steht im Titel (lib/stellenKarte.js kartenSatz). */}
                    {(() => {
                      const k = kartenSatz(job);
                      const abzeichen = (
                        <Badge tone={k.ton}>
                          <span data-satz-fach>{k.fach}</span>
                          {k.rahmen ? <>{" · "}<span data-satz-rahmen>{k.rahmen}</span></> : null}
                        </Badge>
                      );
                      return k.urteil ? (
                        <button
                          type="button"
                          data-kernaussage
                          className="rounded-full outline-none focus-visible:ring-2 focus-visible:ring-sky/50"
                          title={pruefstandTitel(job)}
                          onClick={(event) => { event.stopPropagation(); showFitAnalysis(job); }}
                        >
                          {abzeichen}
                        </button>
                      ) : (
                        <span data-kernaussage title={k.titel}>{abzeichen}</span>
                      );
                    })()}
                    {/* #1301: die Anstellungsform beim Namen — die Farbe des Rands steht nie allein */}
                    {(() => {
                      const form = anstellungsformMarke(job.employment_type);
                      return <span data-anstellungsform={form.wert || "unbekannt"} title={form.titel}><Badge tone={form.ton}>{form.text}</Badge></span>;
                    })()}
                    {/* #1308: die Sprache der Anzeige, nur wenn sie nicht Deutsch ist */}
                    <SpracheMarke job={job} />
                    {/* #1444 Wunsch 3: dasselbe Projekt bei anderen Vermittlern */}
                    <ProjektGruppeHinweis job={job} navigateTo={navigateTo} onOeffnen={() => openDetailDialog(job)} />
                    {/* #154: Bereits-beworben aus den verknuepften Bewerbungen */}
                    {appliedJobHashes.has(job.hash) ? (
                      <button
                        className="cursor-pointer"
                        onClick={(e) => {
                          e.stopPropagation();
                          // #1171: die Bewerbung selbst oeffnen (die Seite las `focus: job` nie)
                          const ziel = zuBewerbung(bewerbungZuStelle.get(job.hash));
                          if (ziel) navigateTo(ziel.seite, ziel.intent);
                          else navigateTo("bewerbungen", { focus: "job", jobHash: job.hash });
                        }}
                        title="Zur Bewerbung wechseln"
                      >
                        <Badge tone="success">Bereits beworben</Badge>
                      </button>
                    ) : null}
                    <span className="ml-auto inline-flex items-center gap-2">
                      {editingScoreHash === String(job.hash) ? (
                        <span className="inline-flex items-center gap-1.5 rounded-full border border-amber/30 bg-amber/10 px-2.5 py-0.5">
                          <input
                            type="number"
                            min={0}
                            max={100}
                            aria-label="Punkte von Hand setzen"
                            className="w-12 rounded border border-white/10 bg-white/[0.06] px-1.5 py-0.5 text-center text-[12px] font-medium text-ink outline-none [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
                            value={editingScoreValue}
                            onChange={(e) => setEditingScoreValue(e.target.value)}
                            onKeyDown={(e) => { if (e.key === "Enter") saveScore(job); if (e.key === "Escape") setEditingScoreHash(""); }}
                            autoFocus
                          />
                          <button type="button" aria-label="Punkte speichern" className="text-teal hover:text-teal" onClick={() => saveScore(job)}><Check size={14} /></button>
                          <button type="button" aria-label="Abbrechen" className="text-muted hover:text-ink" onClick={() => setEditingScoreHash("")}><X size={14} /></button>
                        </span>
                      ) : (
                        <button
                          type="button"
                          data-punkte
                          className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[12px] text-muted transition-colors hover:bg-white/[0.06] hover:text-ink"
                          onClick={() => { setEditingScoreHash(String(job.hash)); setEditingScoreValue(String(scoreWert(job.score))); }}
                          title={`${SCORE_BEDEUTUNG} Klicken, um die Punkte von Hand zu setzen.`}
                        >
                          {punkteText(job)}
                          <Pencil size={11} />
                        </button>
                      )}
                      <FuerClaudeMenue job={job} pushToast={pushToast} />
                    </span>
                  </div>
                  <SchonBeworbenHinweis job={job} navigateTo={navigateTo} />
                  {(() => {
                    const grund = kartenGrund(job, datenguetMarke(job), kartenSatz(job).text);
                    return grund ? (
                      <p data-karten-grund className="text-[13px] text-muted" title={job.muss_tor?.erklaerung || job.muss_tor?.text || ""}>
                        {grund}
                      </p>
                    ) : null;
                  })()}
                  <div
                    role="button"
                    tabIndex={0}
                    className="cursor-pointer group rounded-lg outline-none focus-visible:ring-2 focus-visible:ring-sky/50 focus-visible:ring-offset-2 focus-visible:ring-offset-night"
                    onClick={() => openDetailDialog(job)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" || event.key === " ") {
                        event.preventDefault();
                        openDetailDialog(job);
                      }
                    }}
                    title="Details anzeigen"
                  >
                    <h2 className="text-2xl font-semibold text-ink group-hover:text-sky transition-colors">{job.title}</h2>
                    <p className="text-sm text-muted">{firmaText(job)}{job.location ? ` - ${job.location}` : ""}</p>
                    {/* #950: die Entfernung nennt ihre Art — mit
                        Routing-Schluessel steht hier die Fahrzeit. */}
                    {/* G62: Entfernung, Arbeitsort, Anstellungsform, Umfang und
                        Befristung sind Angaben der Anzeige, keine Bewertung —
                        eine Textzeile statt fuenf Abzeichen. */}
                    {kartenFakten(job) ? (
                      <p data-karten-fakten className="text-xs text-muted">{kartenFakten(job)}</p>
                    ) : null}
                    <p className="text-sm text-muted">{textExcerpt(job.description, 220)}</p>
                    {gehaltText(job, formatCurrency) ? (
                      <p className="text-sm text-ink">{gehaltText(job, formatCurrency)}</p>
                    ) : null}
                    {/* #1032 AK 4: wer nach Datum sortiert, sieht auf der Karte,
                        wo die neuen Stellen aufhoeren. Ohne Datum steht hier
                        nichts — kein Ersatzdatum (AK 5). */}
                    {stellenDaten(job).text ? (
                      <p className="mt-1 text-xs text-muted">{stellenDaten(job).text}</p>
                    ) : null}
                  </div>
                </div>
                {/* #1266 B4: EINE Hauptaktion (lib/stellenKarte.js hauptAktion) - gelesen und passend: die
                    Bewerbung, sonst die Bewertung mit Claude. Alles andere als schlichter Textknopf; "Passt
                    nicht" ist kein roter Knopf mehr (die Aussortierung laesst sich zuruecknehmen). */}
                <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-white/[0.06] pt-4" data-karten-aktionen={hauptAktion(job)}>
                  {hauptAktion(job) === "bewerben" ? (
                    <Button data-hauptaktion="ja" onClick={() => openApplicationDialog(job)}>
                      <Plus size={15} />
                      {BEWERBUNG_ANLEGEN}
                    </Button>
                  ) : null}
                  {/* #1113: zwei Wege, je ein Knopf mit sprechendem Namen —
                      lokal nachrechnen oder gruendlich mit Claude (#1050:
                      das Urteil wird dort gespeichert). */}
                  <PruefenKnoepfe
                    job={job}
                    haupt={hauptAktion(job) === "bewerten"}
                    schlicht
                    onLokal={() => showFitAnalysis(job)}
                    onClaude={() => copyPrompt(detailbewertungPrompt(job))}
                  />
                  {hauptAktion(job) !== "bewerben" ? (
                    <Button variant="ghost" onClick={() => openApplicationDialog(job)}>
                      <Plus size={15} />
                      {BEWERBUNG_ANLEGEN}
                    </Button>
                  ) : null}
                  <Button variant={job.is_pinned ? "subtle" : "ghost"} onClick={() => togglePin(job)}>
                    {job.is_pinned ? <PinOff size={15} /> : <Pin size={15} />}
                    {job.is_pinned ? "Entpinnen" : "Anpinnen"}
                  </Button>
                  {filters.view === "active" ? (
                    <Button variant="ghost" data-passt-nicht onClick={() => openDismissDialog(job)}>
                      <EyeOff size={15} />
                      Passt nicht
                    </Button>
                  ) : (
                    <>
                      {/* #1010: Herkunft und Zeitpunkt an der Zeile. Ein
                          eigenes Urteil sieht man anders an als eines der
                          Automatik — und ohne Zeitpunkt findet man den
                          Verklicker nicht wieder. */}
                      <span className="inline-flex items-center gap-2 text-[12px] text-muted">
                        <span className={cn(
                          "rounded-md px-1.5 py-0.5",
                          job.herkunft === "automatik" || job.herkunft === "claude"
                            ? "bg-amber/10 text-amber"
                            : job.herkunft === "ich"
                              ? "bg-white/[0.06] text-muted"
                              : "bg-white/[0.03] text-muted"
                        )}>
                          {HERKUNFT_ETIKETT[job.herkunft] || HERKUNFT_ETIKETT.unbekannt}
                        </span>
                        {job.dismissed_at
                          ? formatDateTime(job.dismissed_at)
                          : "Zeitpunkt unbekannt"}
                      </span>
                      <Button variant="ghost" onClick={() => changeJobState("/api/jobs/restore", { hash: job.hash }, "Stelle wiederhergestellt")}>
                        <RotateCcw size={15} />
                        Wiederherstellen
                      </Button>
                      {/* #1362 P4/P5: Widerspruch zur Bewertung, fehlende Begruendung */}
                      <div className="basis-full"><AussortierBefund job={job} onGeaendert={() => loadPage({ silent: true })} /></div>
                    </>
                  )}
                  {job.url ? (
                    <LinkButton variant="ghost" href={sichereAdresse(job.url)} target="_blank" rel="noreferrer">
                      <ExternalLink size={15} />
                      Anzeige
                    </LinkButton>
                  ) : null}
                </div>
              </Card>
              </Fragment>
            ))
          ) : null}

          {/* Load more + page size (#145). v1.7.93 (#1030): nicht mehr an
              `filteredJobs.length > 0` gebunden — mit leerer erster Seite kam
              man vorher nicht einmal zum Nachladen. Der unsichtbare Anker
              davor laedt beim Scrollen von selbst nach. */}
          {jobsHasMore && filters.view === "active" && <div ref={nachladenRef} aria-hidden="true" />}
          {jobsHasMore && filters.view === "active" && (
            <div className="flex items-center justify-center gap-4 py-4">
              <Button
                variant="secondary"
                disabled={loadingMore}
                onClick={async () => {
                  setLoadingMore(true);
                  await loadPage({ append: true, silent: true });
                }}
              >
                {loadingMore ? "Laden..." : `Mehr laden (${jobs.length} von ${aktivMeta.treffer})`}
              </Button>
              <Button
                variant="ghost"
                onClick={async () => {
                  setJobsPageSize(0);
                  localStorage.setItem("pbp_jobs_page_size", "0");
                  setLoading(true);
                  await loadPage({ pageSize: 0 });
                }}
              >
                Alle laden
              </Button>
            </div>
          )}

          {filteredJobs.length === 0 && (
            !chrome.status?.has_profile ? <ZuerstProfil bereich="Stellen" /> : <EmptyState
              title={filters.view === "active" ? "Keine aktiven Stellen" : "Keine aussortierten Stellen"}
              description={filters.view === "active" ? "Starte eine Jobsuche oder prüfe deine Suchbegriffe, um neue Stellen zu finden." : "Aussortierte Stellen kannst du hier wiederherstellen."}
              action={filters.view === "active" ? (
                <div className="flex flex-wrap gap-3">
                  <Button onClick={() => navigateTo("suche")}>Suchbegriffe öffnen</Button>
                  <Button variant="secondary" onClick={() => startJobsuche()}>
                    <Search size={15} />
                    Jobsuche in PBP starten
                  </Button>
                  {/* #1368 E3: der zweite Weg - die Suche mit Claude (Browser-Quellen stehen in der Karte darueber) */}
                  <Button variant="ghost" onClick={() => copyPrompt("/jobsuche_workflow")} data-leer-claude>
                    <MitClaude>Jobsuche</MitClaude>
                  </Button>
                  {/* #1418 Stufe 3: leere Stellenliste -> Stellen suchen */}
                  <VideoVerweis thema="stellensuche" zeile className="basis-full text-center" />
                </div>
              ) : (
                // #1368 E5: auch die leere Ansicht "Aussortiert" fuehrt zurueck
                <Button variant="secondary" onClick={() => setFilters((current) => ({ ...current, view: "active" }))} data-leer-zurueck>
                  Zurück zur Liste
                </Button>
              )}
            />
          )}

          {/* #941: Eingeklappte Rueckhol-Liste. Die Automatik sortiert
              ohne Rueckfrage aus — das ist nur ertraeglich, solange
              sichtbar bleibt, WAS sie entschieden hat. Standardmaessig
              zu, damit sie den Blick auf die aktiven Stellen nicht
              stoert. */}
          {filters.view === "active" && autoDismissed.length > 0 && (
            <Card className="glass-card-soft rounded-xl">
              <button
                type="button"
                onClick={() => setAutoOpen((o) => !o)}
                className="flex w-full items-center justify-between gap-3 text-left"
              >
                <span className="flex items-center gap-2 text-sm font-medium text-ink">
                  <EyeOff size={15} className="text-muted" />
                  Automatisch aussortiert
                  <Badge tone="neutral">{autoDismissed.length}</Badge>
                </span>
                <span className="text-xs text-muted">
                  {autoOpen ? "Einklappen" : "Anzeigen"}
                </span>
              </button>

              {autoOpen && (
                <div className="mt-4 grid gap-3">
                  <p className="text-xs text-muted">
                    Diese Stellen hat PBP als Wiedergänger erkannt und ohne
                    Rückfrage aussortiert. Holst du eine zurück, wird das
                    protokolliert — häuft es sich, steht die Regel zu scharf.
                  </p>

                  <div className="flex items-center gap-2">
                    <span className="text-xs text-muted">Anzahl</span>
                    {[20, 40, 60].map((n) => (
                      <Button
                        key={n}
                        variant={autoLimit === n ? "secondary" : "ghost"}
                        onClick={() => {
                          setAutoLimit(n);
                          localStorage.setItem("pbp-auto-dismiss-limit", String(n));
                        }}
                      >
                        {n}
                      </Button>
                    ))}
                  </div>

                  {autoDismissed.map((job) => (
                    <div
                      key={job.hash}
                      className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-line px-3 py-2"
                    >
                      <div className="min-w-0">
                        <p className="truncate text-sm text-ink">{job.title}</p>
                        <p className="truncate text-xs text-muted">
                          {job.company}
                          {job.dismiss_note ? ` · ${job.dismiss_note}` : ""}
                        </p>
                      </div>
                      <Button variant="ghost" onClick={() => holeZurueck(job)}>
                        <RotateCcw size={15} />
                        Zurückholen
                      </Button>
                    </div>
                  ))}
                </div>
              )}
            </Card>
          )}
        </div>
      </div>

      <Modal
        open={fitDialog.open}
        title={`Woher die Punkte kommen — ${fitDialog.title}`}
        onClose={() => setFitDialog({ open: false, title: "", hash: "", analysis: null })}
        /* #948 (AK 1/2): der Einstieg zur vertieften Analyse stand am
           ENDE eines langen Dialogs — man musste an Score, Faktoren,
           Treffern, Risiken und Recherche vorbeiscrollen, um den
           teuersten Schritt zu finden. Die Fusszeile des Modals liegt
           ausserhalb des Scroll-Containers: sie ist ohne Scrollen da,
           bleibt beim Scrollen stehen und verdeckt nichts, weil der
           Inhaltsbereich ihre Hoehe schon einrechnet. Kein zweiter
           Mechanismus noetig — der richtige war bereits gebaut. */
        footer={(
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Button
              variant="primary"
              // #1050: derselbe Prompt wie auf der Karte. Die alte Fassung
              // stand hier als Literal und verlangte das Speichern nicht.
              onClick={() => copyPrompt(detailbewertungPrompt({
                hash: fitDialog.hash || "",
                title: fitDialog.title,
                analyse: fitDialog.analysis?.analyse,
              }))}
            >
              <MitClaude>{detailbewertungKnopf({ analyse: fitDialog.analysis?.analyse }).text}</MitClaude>
            </Button>
            <Button variant="secondary" onClick={() => setFitDialog({ open: false, title: "", hash: "", analysis: null })}>Schließen</Button>
          </div>
        )}
      >
        <div className="grid gap-4">
          {/* #948 (AK 7): wer in der Liste auf "Beurteilt" klickt, landet
              hier — also muss das Urteil hier auch stehen, und zwar oben.
              Es kommt aus der Datenbank, nicht aus dieser Antwort: der
              Score misst die Suchbegriffe, das Urteil ist gelesen
              (#1003). */}
          {fitDialog.analysis?.analyse?.urteil ? (
            <Card className="glass-card-soft rounded-xl shadow-none">
              <div className="flex flex-wrap items-center gap-2">
                <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted">Gelesene Bewertung</p>
                <Badge
                  tone={
                    fitDialog.analysis.analyse.urteil === "EMPFOHLEN" ? "success"
                      : fitDialog.analysis.analyse.urteil === "BEDINGT" ? "amber"
                        : fitDialog.analysis.analyse.urteil === "NICHT_EMPFOHLEN" ? "danger"
                          : "neutral"
                  }
                >
                  {ANALYSE_ETIKETT[fitDialog.analysis.analyse.urteil] || fitDialog.analysis.analyse.urteil}
                </Badge>
                {fitDialog.analysis.analyse.am ? (
                  <span className="text-xs text-muted">vom {String(fitDialog.analysis.analyse.am).slice(0, 10)}</span>
                ) : null}
              </div>
              {fitDialog.analysis.analyse.begruendung ? (
                <p className="mt-2 text-sm text-muted whitespace-pre-line">{fitDialog.analysis.analyse.begruendung}</p>
              ) : null}
              {fitDialog.analysis.pruefstand?.ueberholt ? (
                <p className="mt-2 text-xs text-amber">
                  {`Seit der Bewertung hat sich die Grundlage geändert${
                    (fitDialog.analysis.pruefstand.ueberholt.gruende_text || []).length
                      ? ` — ${fitDialog.analysis.pruefstand.ueberholt.gruende_text.join("; ")}`
                      : ""
                  }.`}
                </p>
              ) : null}
            </Card>
          ) : null}
          <Card className="glass-card-soft rounded-xl shadow-none">
            {/* C96 (#1087 C1): dieselbe Zahl wie Karte, Dashboard und
                Timeline, mit einem Namen und, wo erreichbar, der Skala. */}
            <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted">Punkte</p>
            <p className="mt-3 text-4xl font-semibold text-ink" data-punkte-dialog>{punkteText(fitDialog.analysis || {})}</p>
            <p className="mt-2 text-xs text-muted">{SCORE_BEDEUTUNG}</p>
            {fitDialog.analysis?.punkte_hinweis ? (
              <p className="mt-2 text-xs text-amber">{fitDialog.analysis.punkte_hinweis}</p>
            ) : null}
          </Card>
          {/* C96: nur die Faktoren, die in die Punkte eingehen — sie
              addieren sich genau zur Zahl darueber. Ort, Gehalt und
              Arbeitsmodell stehen getrennt: sie zaehlen nicht mit. */}
          {Object.keys(fitDialog.analysis?.faktoren_fach || {}).length > 0 && (
            <Card className="glass-card-soft rounded-xl shadow-none">
              <p className="text-sm font-semibold text-ink mb-2">Woraus sich die Punkte ergeben</p>
              <div className="grid gap-1" data-faktoren-fach>
                {Object.entries(fitDialog.analysis.faktoren_fach).map(([label, pts]) => (
                  <div key={label} className="flex justify-between text-sm">
                    <span className="text-muted">{label}</span>
                    <span className={`font-medium ${pts >= 0 ? "text-teal" : "text-coral"}`}>{pts >= 0 ? "+" : ""}{scoreText(pts)}</span>
                  </div>
                ))}
              </div>
            </Card>
          )}
          {Object.keys(fitDialog.analysis?.faktoren_rahmen || {}).length > 0 && (
            <Card className="glass-card-soft rounded-xl shadow-none">
              <p className="text-sm font-semibold text-ink mb-2">Ort, Gehalt und Arbeitsmodell</p>
              <p className="mb-2 text-xs text-muted">Zählen nicht in die Punkte — sie stehen als Daumen auf der Karte.</p>
              <div className="grid gap-1">
                {Object.entries(fitDialog.analysis.faktoren_rahmen).map(([label, pts]) => (
                  <div key={label} className="flex justify-between text-sm">
                    <span className="text-muted">{label}</span>
                    <span className="font-medium text-muted">{typeof pts === "number" ? `${pts >= 0 ? "+" : ""}${scoreText(pts)}` : String(pts)}</span>
                  </div>
                ))}
              </div>
            </Card>
          )}
          <Card className="glass-card-soft rounded-xl shadow-none">
            <p className="text-sm font-semibold text-ink">MUSS-Treffer</p>
            <p className="mt-2 text-sm text-muted">{(fitDialog.analysis?.muss_hits || []).join(", ") || "Keine"}</p>
          </Card>
          {(fitDialog.analysis?.missing_muss || []).length > 0 && (
            <Card className="glass-card-soft rounded-xl shadow-none">
              <p className="text-sm font-semibold text-ink">Fehlende MUSS-Kriterien</p>
              <p className="mt-2 text-sm text-coral">{fitDialog.analysis.missing_muss.join(", ")}</p>
            </Card>
          )}
          {(fitDialog.analysis?.plus_hits || []).length > 0 && (
            <Card className="glass-card-soft rounded-xl shadow-none">
              <p className="text-sm font-semibold text-ink">PLUS-Treffer</p>
              <p className="mt-2 text-sm text-teal">{fitDialog.analysis.plus_hits.join(", ")}</p>
            </Card>
          )}
          {(fitDialog.analysis?.risks || []).length > 0 && (
            <Card className="glass-card-soft rounded-xl shadow-none">
              <p className="text-sm font-semibold text-ink">Risiken</p>
              <div className="mt-2 grid gap-2 text-sm text-coral">
                {fitDialog.analysis.risks.map((risk) => <p key={risk}>{risk}</p>)}
              </div>
            </Card>
          )}
          {/* Claude-Analyse / Research Notes (#306) */}
          {fitDialog.analysis?.research_notes && (
            <Card className="glass-card-soft rounded-xl shadow-none border border-sky/15">
              <div className="flex items-center justify-between mb-2">
                <p className="text-sm font-semibold text-sky">Claude-Analyse</p>
                <button aria-label="In Zwischenablage kopieren"
                  type="button"
                  onClick={() => {
                    navigator.clipboard.writeText(fitDialog.analysis.research_notes).then(
                      () => pushToast("Analyse in Zwischenablage kopiert", "success"),
                      () => pushToast("Kopieren fehlgeschlagen", "danger")
                    );
                  }}
                  className="text-muted hover:text-sky transition-colors"
                  title="In Zwischenablage kopieren"
                >
                  <ClipboardCopy size={14} />
                </button>
              </div>
              <p className="text-sm text-muted whitespace-pre-line">{fitDialog.analysis.research_notes}</p>
            </Card>
          )}
          {/* #948 (AK 1/2): der Knopf "Detailbewertung durch Claude
              anfordern" stand hier — hinter dem ganzen Dialog. Er sitzt
              jetzt in der Fusszeile, also ohne Scrollen erreichbar. Eine
              zweite Kopie an dieser Stelle waere derselbe Fehler wie in
              #979: dieselbe Handlung an zwei Orten. */}

          {/* #1009: Handlung direkt im Dialog. Wer die Analyse gelesen
              hat, hat GENAU JETZT sein Urteil gebildet — bisher musste er
              dafuer den Dialog schliessen und die Karte wiederfinden. Der
              teuerste Schritt endete in einer Sackgasse.
              Aufgerufen werden dieselben Funktionen wie auf der Karte
              (openDismissDialog / openApplicationDialog / togglePin),
              nicht eine zweite Fassung. */}
          {fitDialog.job && (
            <div className="flex flex-wrap items-center gap-2 border-t border-white/5 pt-4">
              <Button
                variant="secondary"
                onClick={() => {
                  const stelle = fitDialog.job;
                  setFitDialog({ open: false, title: "", analysis: null });
                  openDismissDialog(stelle);
                }}
              >
                <Ban size={15} />
                Passt nicht
              </Button>
              <Button
                onClick={() => {
                  const stelle = fitDialog.job;
                  setFitDialog({ open: false, title: "", analysis: null });
                  openApplicationDialog(stelle);
                }}
              >
                <Plus size={15} />
                {BEWERBUNG_ANLEGEN}
              </Button>
              <Button
                variant="ghost"
                onClick={() => togglePin(fitDialog.job)}
              >
                <Pin size={15} />
                {fitDialog.job.is_pinned ? "Pin entfernen" : "Anpinnen"}
              </Button>
            </div>
          )}
        </div>
      </Modal>

      <Modal
        open={applicationDialog.open}
        title={`${BEWERBUNG_ANLEGEN} (aus Stelle)`}
        onClose={() => setApplicationDialog({ open: false, draft: EMPTY_APPLICATION })}
        footer={<div className="flex justify-end gap-3"><Button variant="ghost" onClick={() => setApplicationDialog({ open: false, draft: EMPTY_APPLICATION })}>Abbrechen</Button><Button onClick={() => saveApplication(false)}>Bewerbung speichern</Button></div>}
      >
        <div className="grid gap-4">
          {BEWERBUNG_FELDER.map(({ key, label, placeholder }) => (
            <Field key={key} label={label}>
              <TextInput value={applicationDialog.draft[key] || ""} placeholder={placeholder} onChange={(event) => setApplicationDialog((current) => ({ ...current, draft: { ...current.draft, [key]: event.target.value } }))} />
            </Field>
          ))}
          {/* #981 (D43): die Einstiegsfrage aus #170 statt einer
              Status-Auswahl. Hier stand "Entwurf" — ein Wert, den
              VALID_STATUSES nicht kennt; die so erzeugte Bewerbung war
              danach fuer die Statistik und die Status-Journey unsichtbar.
              G20/#896 hatte genau diesen Wert aus STATUS_OPTIONS entfernt,
              die Inline-Liste hier sah der Guard nicht. */}
          <Field label="Wo stehst du?">
            <SelectInput value={applicationDialog.draft.status} onChange={(event) => setApplicationDialog((current) => ({ ...current, draft: { ...current.draft, status: event.target.value, applied_at: event.target.value === "beworben" ? (current.draft.applied_at || heuteIso()) : "" } }))}>
              <option value="in_vorbereitung">Ich will mich bewerben</option>
              <option value="beworben">Ich habe mich bereits beworben</option>
            </SelectInput>
          </Field>
          {applicationDialog.draft.status === "beworben" ? (
            <Field label={BEWORBEN_AM_LABEL}>
              <DatumFeld value={applicationDialog.draft.applied_at || ""} onChange={(iso) => setApplicationDialog((current) => ({ ...current, draft: { ...current.draft, applied_at: iso } }))} />
            </Field>
          ) : null}
          <Field label="Notizen">
            <TextArea rows={4} value={applicationDialog.draft.notes} onChange={(event) => setApplicationDialog((current) => ({ ...current, draft: { ...current.draft, notes: event.target.value } }))} />
          </Field>
        </div>
      </Modal>

      <Modal
        open={blacklistDialog.open}
        title="Zur Blacklist hinzufügen"
        onClose={() => setBlacklistDialog(EMPTY_BLACKLIST_DIALOG)}
        footer={
          <div className="flex justify-end gap-3">
            <Button variant="ghost" onClick={() => setBlacklistDialog(EMPTY_BLACKLIST_DIALOG)}>
              Abbrechen
            </Button>
            <Button onClick={saveBlacklistEntry}>
              <Ban size={15} />
              Blockieren
            </Button>
          </div>
        }
      >
        <div className="grid gap-4">
          <Field label="Typ">
            <SelectInput
              value={blacklistDialog.type}
              onChange={(event) =>
                setBlacklistDialog((current) => ({
                  ...current,
                  type: event.target.value,
                  value: blacklistValueForType(current.job, event.target.value),
                }))
              }
            >
              <option value="keyword">Keyword</option>
              <option value="firma">Firma</option>
              <option value="ort">Ort</option>
            </SelectInput>
          </Field>
          <Field label="Wert, der blockiert wird">
            <TextInput
              value={blacklistDialog.value}
              onChange={(event) =>
                setBlacklistDialog((current) => ({ ...current, value: event.target.value }))
              }
            />
          </Field>
          {/* #1050: ein Eintrag ohne Begruendung laesst sich spaeter nicht
              mehr pruefen (#992) — der Ablehnungsgrund steht als Vorschlag. */}
          <Field label="Begründung">
            <TextInput
              value={blacklistDialog.begruendung || ""}
              placeholder="Warum soll das nicht mehr auftauchen?"
              onChange={(event) =>
                setBlacklistDialog((current) => ({ ...current, begruendung: event.target.value }))
              }
            />
          </Field>
          {blacklistDialog.aussortieren ? (
            <p className="text-xs text-muted">
              Mit dem Blockieren wird die Stelle auch mit den gewählten Gründen aussortiert.
            </p>
          ) : null}
          <Card className="glass-card-soft rounded-xl shadow-none">
            <p className="text-xs font-bold uppercase tracking-[0.2em] text-muted">Vorschau</p>
            <p className="mt-2 text-sm text-ink">
              Blockiert wird:
              {" "}
              <span className="font-semibold">
                {blacklistDialog.value?.trim() || "(kein Wert)"}
              </span>
            </p>
          </Card>
        </div>
      </Modal>

      {/* Dismiss Dialog with reason selection (#108, #120) */}
      <Modal
        open={dismissDialog.open}
        title={`Stelle aussortieren — ${dismissDialog.job?.title || ""}`}
        onClose={() => setDismissDialog(EMPTY_DISMISS_DIALOG)}
        footer={
          <div className="flex justify-end gap-3">
            <Button variant="ghost" onClick={() => setDismissDialog(EMPTY_DISMISS_DIALOG)}>Abbrechen</Button>
            <Button variant="danger" onClick={saveDismiss}>
              <EyeOff size={15} />
              Aussortieren
            </Button>
          </div>
        }
      >
        <div className="grid gap-4">
          <p className="text-sm text-muted">Warum passt diese Stelle nicht? (Mehrfachauswahl möglich)</p>
          <div className="flex flex-wrap gap-2">
            {/* #1297: abgeschaltete Gruende stehen nicht zur Auswahl */}
            {(dismissReasons.length ? dismissReasons.filter((r) => r.is_active === undefined || Boolean(r.is_active)) : [
              { label: "zu_weit_entfernt" }, { label: "gehalt_zu_niedrig" }, { label: "falsches_fachgebiet" },
              { label: "zu_junior" }, { label: "zu_senior" }, { label: "unpassendes_arbeitsmodell" },
              { label: "firma_uninteressant" }, { label: "zeitarbeit" }, { label: "befristet" }, { label: "sonstiges" },
            ]).map((reason) => {
              const selected = dismissDialog.selectedReasons.includes(reason.label);
              const displayLabel = grundText(reason.label, dismissReasons);
              return (
                <button
                  key={reason.label}
                  type="button"
                  className={cn(
                    "rounded-lg border px-3 py-1.5 text-[13px] font-medium transition-colors",
                    selected
                      ? "border-coral/30 bg-coral/15 text-coral"
                      : "border-white/10 bg-white/[0.04] text-muted hover:bg-white/[0.08] hover:text-muted"
                  )}
                  onClick={() => toggleDismissReason(reason.label)}
                >
                  {selected ? <Check size={12} className="mr-1 inline -mt-0.5" /> : null}
                  {displayLabel}
                  {reason.usage_count > 0 ? <span className="ml-1 text-xs opacity-50">({reason.usage_count})</span> : null}
                </button>
              );
            })}
          </div>
          <Field label="Eigener Grund (optional)">
            <TextInput
              placeholder="z.B. kein Home-Office möglich"
              value={dismissDialog.customReason}
              onChange={(e) => setDismissDialog((cur) => ({ ...cur, customReason: e.target.value }))}
            />
          </Field>
          {/* #1050 (G51): eine Firma landet fast immer AUS einem Passt-nicht
              heraus auf der Blacklist. Hier wird nichts gesperrt — der
              Blacklist-Dialog verlangt die Bestaetigung (AK 6), und erst
              mit ihr wird auch aussortiert. */}
          {dismissDialog.job?.company ? (
            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-white/[0.06] pt-3">
              <p className="text-xs text-muted">Soll die ganze Firma nicht mehr auftauchen?</p>
              <Button
                variant="ghost"
                onClick={() => {
                  const stelle = dismissDialog.job;
                  const gruende = [...dismissDialog.selectedReasons];
                  if (dismissDialog.customReason.trim()) gruende.push(dismissDialog.customReason.trim());
                  setDismissDialog(EMPTY_DISMISS_DIALOG);
                  openBlacklistDialog(stelle, gruende.join(", "),
                    gruende.length ? { hash: stelle?.hash, reasons: gruende } : null);
                }}
              >
                <Ban size={15} />
                Firma zusätzlich sperren
              </Button>
            </div>
          ) : null}
        </div>
      </Modal>

      {/* Job Detail Modal (#90) */}
      {detailDialog.open && detailDialog.job && (
        <Modal
          open={detailDialog.open}
          title={detailDialog.editing ? "Stelle bearbeiten" : "Stellendetails"}
          onClose={() => setDetailDialog({ open: false, job: null, editing: false })}
          size="xl"
          weg={detailDialog.editing ? null : (() => {
            // #1171 Baustein 3: die feste Weg-Leiste der Stelle
            const job = detailDialog.job;
            const bewerbungId = bewerbungZuStelle.get(job.hash) || "";
            const leiste = stelleLeiste({
              zurueckLabel: "Stellen",
              firma: job.company,
              bewerbungId,
              beurteilt: job?.pruefstand?.art === "beurteilt",       // der Server entscheidet (#948), die Oberflaeche leitet nichts ab
              hatAnzeige: Boolean(job.url),
            });
            const schliessen = () => setDetailDialog({ open: false, job: null, editing: false });
            const selbst = { seite: "stellen", intent: { focus: "job", jobHash: job.hash, oeffnen: true }, label: `Stelle: ${job.title}` };
            const aktionen = {
              bewerten: () => copyPrompt(detailbewertungPrompt(job)),
              bewerbung_anlegen: () => { schliessen(); openApplicationDialog(job); },
              zur_bewerbung: () => {
                const ziel = zuBewerbung(bewerbungId);
                if (!ziel) return;
                schliessen();
                navigateTo(ziel.seite, { ...ziel.intent, von: mitHerkunft(selbst, detailDialog.von) });
              },
              anzeige_oeffnen: () => oeffneAdresse(job.url, "_blank", "noopener,noreferrer"),
            };
            return (
              <WegLeiste
                leiste={leiste}
                selbst={selbst}
                von={detailDialog.von}
                onVerlassen={schliessen}
                onZurueck={schliessen}
                onAktion={(aktion) => aktionen[aktion]?.()}
              />
            );
          })()}
        >
          {detailDialog.editing ? (
            <div className="space-y-4">
              <Field label="Titel">
                <TextInput value={editForm.title || ""} onChange={(e) => setEditForm((f) => ({ ...f, title: e.target.value }))} />
              </Field>
              <Field label="Firma">
                <TextInput value={editForm.company || ""} onChange={(e) => setEditForm((f) => ({ ...f, company: e.target.value }))} />
              </Field>
              <Field label="Standort">
                <TextInput value={editForm.location || ""} onChange={(e) => setEditForm((f) => ({ ...f, location: e.target.value }))} />
              </Field>
              <Field label="Beschreibung">
                <TextArea value={editForm.description || ""} onChange={(e) => setEditForm((f) => ({ ...f, description: e.target.value }))} className="!min-h-40" />
              </Field>
              {/* #1299: Anstellungsform, Umfang und Remote von Hand korrigieren — gilt dauerhaft, wie die Entfernung. */}
              <div className="grid gap-3 sm:grid-cols-3" data-testid="stelle-merkmale">
                <Field label="Anstellungsform" hint="Bestimmt Entfernungsgrenze und Gehaltsvergleich.">
                  <SelectInput value={editForm.employment_type || ""} onChange={(e) => setEditForm((f) => ({ ...f, employment_type: e.target.value }))}>
                    {!editForm.employment_type ? <option value="">Nicht angegeben</option> : null}
                    {Object.entries(ANSTELLUNGSFORM_TEXT).map(([wert, text]) => <option key={wert} value={wert}>{text}</option>)}
                  </SelectInput>
                </Field>
                <Field label="Umfang">
                  <SelectInput value={editForm.arbeitsumfang || "unbekannt"} onChange={(e) => setEditForm((f) => ({ ...f, arbeitsumfang: e.target.value }))}>
                    {Object.entries(UMFANG_AUSWAHL_TEXT).map(([wert, text]) => <option key={wert} value={wert}>{text}</option>)}
                  </SelectInput>
                </Field>
                <Field label="Remote" hint="„Remote“ hebt die Entfernungsgrenze auf.">
                  <SelectInput value={REMOTE_STUFE_TEXT[editForm.remote_level] ? editForm.remote_level : "unbekannt"} onChange={(e) => setEditForm((f) => ({ ...f, remote_level: e.target.value }))}>
                    {Object.entries(REMOTE_STUFE_TEXT).map(([wert, text]) => <option key={wert} value={wert}>{text}</option>)}
                  </SelectInput>
                </Field>
              </div>
              <p className="text-xs text-muted">Von Hand gewählte Angaben gelten dauerhaft — kein Suchlauf überschreibt sie. „Unbekannt“ gibt Umfang und Remote wieder an die Automatik.</p>
              <div className="flex gap-2">
                <Button variant="primary" onClick={async () => {
                  let antwort;
                  try {
                    antwort = await putJson(`/api/jobs/${detailDialog.job.hash}`, stelleSpeichernNutzlast(detailDialog.job, editForm));
                  } catch (error) {
                    pushToast(`Nicht gespeichert: ${error.message}`, "danger");
                    return;
                  }
                  // #1095: sagen, dass neu gerechnet wurde — und was mit der Entfernung ist
                  const teile = ["Stelle aktualisiert."];
                  if (antwort?.score) teile.push("Punkte neu berechnet.");
                  if (antwort?.entfernung_hinweis) teile.push(antwort.entfernung_hinweis);
                  if (antwort?.merkmale_hinweis) teile.push(antwort.merkmale_hinweis);
                  pushToast(teile.join(" "), "success", { duration: teile.length > 1 ? 10000 : 5000 });
                  setDetailDialog({ open: false, job: null, editing: false });
                  loadPage({ silent: true });
                }}>Speichern</Button>
                <Button variant="ghost" onClick={() => setDetailDialog((d) => ({ ...d, editing: false }))}>Abbrechen</Button>
              </div>
            </div>
          ) : (
            <div className="space-y-4">
              <div className="flex items-start justify-between">
                <div>
                  <h3 className="text-xl font-semibold text-ink">{detailDialog.job.title}</h3>
                  <p className="text-sm text-muted"><FirmaLink name={detailDialog.job.company}>{firmaText(detailDialog.job)}</FirmaLink>{detailDialog.job.location ? ` - ${detailDialog.job.location}` : ""}</p>
                  {entfernungText(detailDialog.job) ? (
                    <p className="text-xs text-muted">{entfernungText(detailDialog.job)}</p>
                  ) : null}
                  <AussortierBefund job={detailDialog.job} onGeaendert={() => loadPage({ silent: true })} />
                  {nichtBelegt(detailDialog.job).length ? (
                    <ul className="mt-1 space-y-0.5 text-xs text-muted" data-testid="herkunft-liste">
                      {nichtBelegt(detailDialog.job).map((e) => (
                        <li key={e.feld} title={e.text || undefined}>
                          {e.name}: {e.wort}{e.text ? ` — ${e.text}` : ""}
                        </li>
                      ))}
                    </ul>
                  ) : null}
                </div>
                <Button size="sm" variant="ghost" onClick={() => {
                  setEditForm({
                    title: detailDialog.job.title || "",
                    company: detailDialog.job.company || "",
                    location: detailDialog.job.location || "",
                    description: detailDialog.job.description || "",
                    employment_type: detailDialog.job.employment_type || "",
                    arbeitsumfang: detailDialog.job.arbeitsumfang || "unbekannt",
                    remote_level: detailDialog.job.remote_level || "unbekannt",
                  });
                  setDetailDialog((d) => ({ ...d, editing: true }));
                }}>
                  <Pencil size={14} /> Bearbeiten
                </Button>
              </div>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  className="font-mono text-xs text-muted hover:text-sky transition-colors"
                  title="ID kopieren"
                  onClick={async () => { try { await navigator.clipboard.writeText(detailDialog.job.hash); pushToast("ID kopiert.", "success", { duration: 2000 }); } catch {} }}
                >#{String(detailDialog.job.hash).slice(0, 12)}</button>
                <Badge tone="sky">{detailDialog.job.source || "Quelle"}</Badge>
                {(() => {
                  // #1301: dieselbe Marke wie auf der Karte, auch fuer "unbekannt"
                  const form = anstellungsformMarke(detailDialog.job.employment_type);
                  return <span data-anstellungsform={form.wert || "unbekannt"} title={form.titel}><Badge tone={form.ton}>{form.text}</Badge></span>;
                })()}
                {umfangText(detailDialog.job) ? <Badge tone="neutral">{umfangText(detailDialog.job)}</Badge> : null}
                {detailDialog.job.remote_level && detailDialog.job.remote_level !== "unbekannt" ? <Badge tone="success">{klartext(detailDialog.job.remote_level)}</Badge> : null}
                <Badge tone="amber">{punkteText(detailDialog.job)}</Badge>
                <DaumenAbzeichen marke={detailDialog.job.fach_daumen} art={DAUMEN_FACH} />
                <DaumenAbzeichen marke={detailDialog.job.rahmen_daumen} art={DAUMEN_RAHMEN} />
                {jobNeedsDescriptionAttention(detailDialog.job) ? <Badge tone="amber">{descriptionAttentionLabel(detailDialog.job)}</Badge> : null}
                {detailDialog.job.is_pinned ? <Badge tone="amber"><Pin size={12} className="inline" /> Angepinnt</Badge> : null}
              </div>
              <SchonBeworbenHinweis job={detailDialog.job} navigateTo={navigateTo} ausfuehrlich />
              <ProjektGruppeHinweis job={detailDialog.job} navigateTo={navigateTo} />
              {/* #1052: die Begruendung beider Daumen im Klartext, dazu
                  das fachlich Erreichbare als DETAIL. Kein Prozentwert —
                  es gibt weder Ober- noch Untergrenze, und die besten
                  Stellen koennen im Minus liegen (Nutzerwort
                  16.09.2026). */}
              {(detailDialog.job.fach_daumen || detailDialog.job.rahmen_daumen) ? (
                <div className="space-y-1 rounded-xl border border-white/5 bg-white/[0.03] px-3 py-2">
                  {detailDialog.job.fach_daumen ? (
                    <p className="text-[13px] text-muted">
                      {daumenTitel(detailDialog.job.fach_daumen, DAUMEN_FACH)}
                    </p>
                  ) : null}
                  {detailDialog.job.rahmen_daumen ? (
                    <p className="text-[13px] text-muted">
                      {daumenTitel(detailDialog.job.rahmen_daumen, DAUMEN_RAHMEN)}
                    </p>
                  ) : null}
                  {fachMaximumText(detailDialog.job) ? (
                    <p className="text-[12px] text-muted">{fachMaximumText(detailDialog.job)}</p>
                  ) : null}
                </div>
              ) : null}
              {gehaltText(detailDialog.job, formatCurrency) ? (
                <p className="text-sm text-teal font-medium">{gehaltText(detailDialog.job, formatCurrency)}</p>
              ) : null}
              {/* #765: nie ein stiller toter Link und nie ein leeres Feld —
                  der Weg zur Original-Anzeige ist sichtbar oder erklaert. */}
              {(() => {
                const link = jobLinkInfo(detailDialog.job);
                if (link.art === "keine") {
                  return (
                    <p className="text-sm text-amber">
                      Kein Link zur Original-Anzeige hinterlegt — so ist keine Bewerbung möglich.
                      Such die Stelle auf dem Portal und trag den Link oben unter „Bearbeiten“ nach (oder bitte Claude darum).
                    </p>
                  );
                }
                return (
                  <div>
                    <a href={sichereAdresse(link.url)} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1.5 text-sm text-sky hover:underline">
                      <ExternalLink size={14} /> {link.label}
                    </a>
                    {link.hinweis ? (
                      <p className="mt-1 text-xs text-amber">{link.hinweis}</p>
                    ) : null}
                  </div>
                );
              })()}
              {jobNeedsDescriptionAttention(detailDialog.job) ? (
                <Card className="rounded-xl border-amber/20 bg-amber/10 shadow-none">
                  <p className="text-sm font-semibold text-ink">Beschreibung zuerst nachziehen</p>
                  <p className="mt-1 text-sm text-muted">
                    Für diese Stelle fehlt eine belastbare Beschreibung. Der Score ist deshalb nur eine Vororientierung und keine saubere Bewertung.
                  </p>
                  {/* v1.7.0-beta.44 (#622): Per-Klick-Refetch via Backend (1 HTTP-GET) */}
                  <div className="mt-3 flex flex-wrap gap-2">
                    <Button
                      size="sm"
                      disabled={refetchBusy}
                      onClick={async () => {
                        if (!detailDialog.job?.hash) return;
                        setRefetchBusy(true);
                        try {
                          const res = await postJson(
                            `/api/jobs/${detailDialog.job.hash}/refetch-description`,
                            {}
                          );
                          pushToast(`Beschreibung nachgeladen (${res.chars} Zeichen)`, "success");
                          // Dialog-Job mit neuem Stand updaten + im Hintergrund Liste reloaden
                          const updated = await api(`/api/jobs/${detailDialog.job.hash}`);
                          if (updated) {
                            setDetailDialog((d) => ({ ...d, job: updated }));
                          }
                          await loadPage({ silent: true });
                        } catch (err) {
                          pushToast(`Nachladen fehlgeschlagen: ${err.message}`, "danger");
                        } finally {
                          setRefetchBusy(false);
                        }
                      }}
                    >
                      <Download size={14} />
                      {refetchBusy ? "Lade..." : "Beschreibung jetzt nachladen"}
                    </Button>
                    {detailDialog.job.url ? (
                      <a
                        href={sichereAdresse(detailDialog.job.url)}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 rounded-lg border border-amber/30 px-3 py-1.5 text-xs text-amber hover:bg-amber/10"
                      >
                        <ExternalLink size={12} /> Im Browser öffnen + manuell kopieren
                      </a>
                    ) : null}
                  </div>
                  <p className="mt-2 text-xs text-muted">
                    Tipp: Du kannst auch Claude bitten, die Beschreibung nachzuladen. Im Hintergrund lädt PBP ohnehin bis zu acht Beschreibungen je Durchlauf nach.
                  </p>
                </Card>
              ) : null}
              {detailDialog.job.description ? (
                <div className="glass-card p-4 rounded-xl">
                  <h3 className="text-sm font-semibold text-ink mb-2">Stellenbeschreibung</h3>
                  <p className="text-sm text-muted whitespace-pre-wrap">{detailDialog.job.description}</p>
                </div>
              ) : null}
              {/* #1316: eigene Notizen, getrennt vom Anzeigentext */}
              <StellenNotizen
                jobHash={detailDialog.job.hash}
                onBeschreibungGeaendert={async () => {
                  const frisch = await api(`/api/jobs/${detailDialog.job.hash}`);
                  if (frisch) setDetailDialog((d) => ({ ...d, job: frisch }));
                  loadPage({ silent: true });
                }}
              />
              {/* #1032 AK 3: dieselbe Zeile wie auf der Karte — Fund- und,
                  wo es eins gibt, Veroeffentlichungsdatum. */}
              {stellenDaten(detailDialog.job).text ? (
                <p className="text-xs text-muted">{stellenDaten(detailDialog.job).text}</p>
              ) : null}
              <div className="flex flex-wrap gap-2 border-t border-white/[0.06] pt-4 mt-4">
                <Button onClick={() => {
                  // #1009: dritte Fundstelle desselben Entwurfs — sie gab
                  // es schon vor diesem Issue, gefunden hat sie der neue
                  // Guard. Auch dieser Weg geht jetzt durchs Nadeloehr.
                  const stelle = detailDialog.job;
                  setDetailDialog({ open: false, job: null, editing: false });
                  openApplicationDialog(stelle);
                }}>
                  <Plus size={15} /> {BEWERBUNG_ANLEGEN}
                </Button>
                {/* #1113: dieselben Namen wie auf der Karte. */}
                <PruefenKnoepfe
                  job={detailDialog.job}
                  onLokal={() => {
                    setDetailDialog({ open: false, job: null, editing: false });
                    showFitAnalysis(detailDialog.job);
                  }}
                  onClaude={() => copyPrompt(detailbewertungPrompt(detailDialog.job))}
                />
                <Button variant={detailDialog.job.is_pinned ? "subtle" : "secondary"} onClick={async () => {
                  await togglePin(detailDialog.job);
                  setDetailDialog((d) => ({ ...d, job: { ...d.job, is_pinned: d.job.is_pinned ? 0 : 1 } }));
                }}>
                  {detailDialog.job.is_pinned ? <PinOff size={15} /> : <Pin size={15} />}
                  {detailDialog.job.is_pinned ? "Entpinnen" : "Anpinnen"}
                </Button>
                <Button variant="ghost" onClick={() => {
                  setDetailDialog({ open: false, job: null, editing: false });
                  openBlacklistDialog(detailDialog.job);
                }}>
                  <Ban size={15} /> Blacklist
                </Button>
              </div>
            </div>
          )}
        </Modal>
      )}
    </div>
  );
}

