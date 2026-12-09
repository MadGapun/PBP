/**
 * Importierte E-Mails — v1.7.35 (#985)
 *
 * Nutzerhinweis vom 07.09.2026: *"E-Mails gehoert eher in den Bereich
 * Docs."*
 *
 * Stimmt. Eine importierte Mail IST ein Dokument, und der Docs-Bereich
 * ist der Ort, an dem man Dokumente sucht. Auf dem Dashboard nahm die
 * Liste die halbe Breite neben den Top-Stellen ein, ohne dass sie dort
 * eine Frage beantwortet haette, die man auf dem Dashboard stellt.
 *
 * Die Komponente holt ihre Daten selbst, statt sie sich durchreichen zu
 * lassen — sonst muesste jede Seite, die sie zeigt, dieselbe Ladelogik
 * mitschleppen.
 */
import { useCallback, useEffect, useState } from "react";
import { Mail } from "lucide-react";

import { api } from "@/api";
import { Badge, Card } from "@/components/ui";
import { formatDate } from "@/utils";
import EmailDetailModal from "@/components/EmailDetailModal";
import EmailUploadButton from "@/components/EmailUploadButton";

export default function EmailListe({ pushToast, applications = [], anzahl = 8, oeffnen = "", oeffnenVon = null, beiGeoeffnet }) {
  const [emails, setEmails] = useState([]);
  const [detail, setDetail] = useState(null);
  // #1262: woher der Sprung kam (Rückweg der Weg-Leiste) - nur für die angesprungene Mail
  const [detailVon, setDetailVon] = useState(null);
  // #1412 D2: `applications` der Seite sind nur die Bewerbungen MIT Dokumenten (Filterliste).
  // Zum Zuordnen einer Mail braucht es ALLE; die Auswahl blieb sonst fast leer.
  const [alleBewerbungen, setAlleBewerbungen] = useState(null);

  // #1177 (G88): ein Treffer „E-Mail“ der Suche oeffnet das Fenster dieser Mail (auch wenn sie nicht unter den ersten acht der
  // Liste steht, auch wenn sie zu keiner Bewerbung gehoert). `oeffnen` ist die Kennung; danach meldet `beiGeoeffnet` zurueck.
  useEffect(() => {
    if (!oeffnen) return;
    api(`/api/emails/${encodeURIComponent(oeffnen)}`)
      .then((mail) => { setDetailVon(oeffnenVon || null); setDetail(mail); })
      .catch((fehler) => pushToast?.(fehler?.status === 404 ? "Diese E-Mail gibt es nicht mehr." : "Die E-Mail konnte nicht geöffnet werden.", "amber"))
      .finally(() => beiGeoeffnet?.());
  }, [oeffnen]);

  const laden = useCallback(() => {
    api("/api/applications?limit=500&include_archived=true")
      .then((d) => setAlleBewerbungen(Array.isArray(d) ? d : (d?.applications || [])))
      .catch(() => {});
    api("/api/emails")
      .then((d) => setEmails(Array.isArray(d) ? d : (d?.emails || [])))
      .catch(() => {});
  }, []);

  useEffect(() => {
    laden();
  }, [laden]);

  const offen = emails.filter((e) => !e.application_id).length;

  return (
    <>
      <Card className="overflow-hidden rounded-2xl">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold text-ink">
            <Mail size={14} className="mr-1.5 inline-block text-teal" />
            E-Mails
            {offen > 0 && (
              <span className="ml-1.5 rounded-full bg-amber/20 px-1.5 py-px text-xs font-bold text-amber">
                {offen} offen
              </span>
            )}
          </h2>
          <EmailUploadButton pushToast={pushToast} />
        </div>
        <div className="mt-3 grid gap-1.5">
          {emails.length > 0 ? (
            emails.slice(0, anzahl).map((em) => (
              <button
                key={em.id}
                type="button"
                className="flex w-full min-w-0 items-center gap-2 rounded-lg border border-white/[0.04] px-3 py-2 text-left transition hover:bg-white/[0.04]"
                onClick={async () => {
                  setDetailVon(null);
                  try {
                    setDetail(await api(`/api/emails/${em.id}`));
                  } catch {
                    setDetail(em);
                  }
                }}
              >
                <span className={`shrink-0 text-sm ${em.direction === "ausgang" ? "text-sky" : "text-amber"}`}>
                  {em.direction === "ausgang" ? "↗" : "↙"}
                </span>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-[13px] text-ink">{em.subject || "Ohne Betreff"}</p>
                  <p className="truncate text-xs text-muted">
                    {em.sender || em.recipients}
                    {em.sent_date && <span className="ml-1.5">{formatDate(em.sent_date)}</span>}
                  </p>
                </div>
                {!em.application_id && <Badge tone="amber">Offen</Badge>}
                {em.detected_status && <Badge tone="sky">{em.detected_status}</Badge>}
              </button>
            ))
          ) : (
            <p className="py-4 text-center text-[13px] text-muted">
              Keine E-Mails importiert. Drag &amp; Drop oder Button nutzen.
            </p>
          )}
        </div>
      </Card>

      {detail && (
        <EmailDetailModal
          email={detail}
          applications={alleBewerbungen || applications}
          von={detailVon}
          onClose={() => setDetail(null)}
          pushToast={pushToast}
          onUpdate={() => { setDetail(null); laden(); }}
        />
      )}
    </>
  );
}
