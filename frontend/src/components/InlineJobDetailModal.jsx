/**
 * InlineJobDetailModal — v1.7.0-beta.31 (#595)
 *
 * Read-only Stellen-Detail-Ansicht, die aus jeder Page heraus geoeffnet
 * werden kann. Holt /api/jobs/<hash> (kein is_active-Filter), zeigt
 * Title/Company/Location/Salary/Description/URL.
 *
 * Hintergrund: Wenn aus einer Bewerbung auf die verknuepfte Stelle
 * geklickt wird, ist diese Stelle typischerweise auf is_active=0 mit
 * dismiss_reason='bewerbung_erstellt' gesetzt. Die normale Stellen-Liste
 * filtert nach is_active=1, dadurch war die Detail-Ansicht leer.
 */
import { oeffneAdresse } from "@/lib/webAdresse";
import { useEffect, useState } from "react";
import { ExternalLink, X } from "lucide-react";

import { api } from "@/api";
import { Badge, Button, Modal } from "@/components/ui";
import { formatCurrency, formatDateTime, textExcerpt } from "@/utils";
import { jobLinkInfo } from "@/lib/jobLink";
import { gegliederterAuszug } from "@/lib/textAuszug";
import { punkteText } from "@/lib/score";
import { grundText, quelleText } from "@/lib/anzeige";
import { anstellungsformMarke } from "@/lib/stellenAngaben";

import FirmaLink from "@/components/FirmaLink";
import AussortierBefund from "@/components/AussortierBefund";
import StellenNotizen from "@/components/StellenNotizen";
import WegLeiste from "@/components/WegLeiste";
import { stelleLeiste } from "@/lib/wegleiste";

export default function InlineJobDetailModal({ jobHash, bewerbungId = "", onClose }) {
  const [job, setJob] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!jobHash) return;
    let cancelled = false;
    setLoading(true);
    api(`/api/jobs/${jobHash}`)
      .then((data) => { if (!cancelled) { setJob(data); setLoading(false); } })
      .catch((err) => {
        if (!cancelled) {
          setError(err.message || "Konnte Stelle nicht laden");
          setLoading(false);
        }
      });
    return () => { cancelled = true; };
  }, [jobHash]);

  if (!jobHash) return null;

  return (
    <Modal
      open={true}
      title="Stellendetails"
      onClose={onClose}
      weg={job ? (
        // #1171 Baustein 3: dieselbe Leiste wie im Dialog der Stellen-Seite (diese Fassung kann nur lesen und oeffnen)
        <WegLeiste
          leiste={stelleLeiste({
            zurueckLabel: "der Bewerbung",
            firma: job.company,
            // #1212: Dieser Dialog geht aus einer BEWERBUNG auf. Ohne ihre Kennung hiess der Hauptknopf "Bewerbung anlegen",
            // obwohl es sie gibt - und er schloss nur den Dialog. Mit Kennung: "Zur Bewerbung".
            bewerbungId,
            beurteilt: true,
            hatAnzeige: Boolean(job.url),
          })}
          selbst={{ seite: "stellen", intent: { focus: "job", jobHash, oeffnen: true }, label: `Stelle: ${job.title}` }}
          onVerlassen={onClose}
          onZurueck={onClose}
          onAktion={(aktion) => {
            if (aktion === "anzeige_oeffnen" && job.url) oeffneAdresse(job.url, "_blank", "noopener");
            // Die Bewerbung, aus der dieser Dialog aufging, liegt darunter: Schliessen fuehrt dorthin zurueck.
            if (aktion === "zur_bewerbung" || aktion === "bewerbung_anlegen") onClose();
          }}
        />
      ) : null}
    >
      {loading && <p className="text-sm text-muted">Lade...</p>}
      {error && (
        <div className="rounded-lg border border-coral/20 bg-coral/[0.05] p-3 text-sm text-coral">
          {error}
        </div>
      )}
      {job && (
        <div className="space-y-3">
          <div>
            <h3 className="text-xl font-semibold text-ink">{job.title}</h3>
            <p className="text-sm text-muted">
              <FirmaLink name={job.company} vorher={onClose}>{job.company || "Unbekannt"}</FirmaLink>
              {job.location ? ` — ${job.location}` : ""}
            </p>
            {/* #1301: die Anstellungsform wie auf der Stellenkarte */}
            {(() => {
              const form = anstellungsformMarke(job.employment_type);
              return <span data-anstellungsform={form.wert || "unbekannt"} title={form.titel} className="mt-1 inline-block"><Badge tone={form.ton}>{form.text}</Badge></span>;
            })()}
          </div>

          {!job.is_active && job.dismiss_reason && (
            <div className="rounded-lg border border-amber/20 bg-amber/[0.04] p-2 text-xs text-amber">
              Diese Stelle ist aussortiert
              {` (${grundText(job.dismiss_reason)})`}
              {" — Read-Only-Ansicht."}
            </div>
          )}
          {/* #1362 P4/P5 */}
          <AussortierBefund job={job} onGeaendert={() => api(`/api/jobs/${jobHash}`).then(setJob).catch(() => {})} />

          {(job.salary_min || job.salary_max) && (
            <p className="text-sm text-muted">
              <strong className="text-ink">Gehalt:</strong>{" "}
              {job.salary_min ? formatCurrency(job.salary_min) : "?"}
              {job.salary_max ? ` — ${formatCurrency(job.salary_max)}` : ""}
              {job.salary_period ? ` / ${job.salary_period}` : ""}
            </p>
          )}

          {job.score !== null && job.score !== undefined && (
            <p className="text-sm text-muted">
              <strong className="text-ink">Punkte:</strong> {punkteText(job)}
            </p>
          )}

          {job.source && (
            <p className="text-xs text-muted">
              Quelle: <span>{quelleText(job.source)}</span>
              {job.found_at && ` · gefunden ${formatDateTime(job.found_at)}`}
            </p>
          )}

          {job.description && (
            <details open>
              <summary className="cursor-pointer text-xs uppercase tracking-wider text-muted">
                Beschreibung
              </summary>
              {/* #1047: textExcerpt fasst jeden Leerraum zusammen und
                  verlor damit Absaetze und Listen — hier bleibt der Text
                  gegliedert, gekuerzt wird nur die Laenge. */}
              <p className="mt-2 whitespace-pre-wrap text-sm text-muted">
                {gegliederterAuszug(job.description, 2000)}
              </p>
            </details>
          )}

          {/* #1316: eigene Notizen zur Stelle (Mensch und Claude) */}
          <StellenNotizen jobHash={job.hash} onBeschreibungGeaendert={() => api(`/api/jobs/${jobHash}`).then(setJob).catch(() => {})} />

          {job.research_notes && (
            <details>
              <summary className="cursor-pointer text-xs uppercase tracking-wider text-muted">
                Recherche
              </summary>
              <p className="mt-2 whitespace-pre-wrap text-sm text-muted">
                {job.research_notes}
              </p>
            </details>
          )}

          {/* #765: kein stiller toter Link und kein leeres Feld — der Weg zur
              Original-Anzeige ist sichtbar oder wird erklaert. */}
          {(() => {
            const link = jobLinkInfo(job);
            if (link.art === "keine") {
              return (
                <p className="pt-2 text-xs text-amber">
                  Kein Link zur Original-Anzeige hinterlegt — die Stelle muss auf dem Portal gesucht werden.
                </p>
              );
            }
            return link.hinweis ? (
              <p className="pt-2 text-xs text-amber">{link.hinweis}</p>
            ) : null;
          })()}

          <div className="flex gap-2 pt-2">
            {job.url && (
              <Button
                variant="secondary"
                size="sm"
                onClick={() => oeffneAdresse(job.url, "_blank", "noopener")}
              >
                <ExternalLink size={14} />
                {jobLinkInfo(job).art === "suche" ? "Suchergebnis-Seite" : "Original-URL"}
              </Button>
            )}
            <Button variant="secondary" size="sm" onClick={onClose}>
              <X size={14} />
              Schließen
            </Button>
          </div>
        </div>
      )}
    </Modal>
  );
}
