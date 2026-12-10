// Ein dezenter Verweis auf das Video zu einem Thema (#1418 Stufe 3).
//
// Ziel und Text kommen aus der einen Zuordnungsliste (lib/videos.js): die passende Folge, sonst die Playlist. Ein gewöhnlicher Link,
// der erst auf Klick im Browser öffnet; nichts wird eingebettet oder von YouTube nachgeladen.
// Wer die Erklärtexte zuklappt (Einstellungen › Erscheinungsbild, Schalter „Erklärtexte zeigen“), sieht auch die Video-Verweise nicht.
// Das gilt auch für die Video-Treffer in „Frag mich“. Nur der Eintrag „Videos“ im Hilfe-Menü (Stufe 2) steht immer da.
// `immer` gilt nur innerhalb eines Erklärtexts (`ErklaerText`), der selbst schon dem Schalter folgt: wer ihn einzeln aufklappt, sieht
// auch den Verweis darin.

import { PlayCircle } from "lucide-react";
import { useEffect, useState } from "react";

import { EREIGNIS, leseAlle } from "@/lib/erklaertexte";
import { videoFuer } from "@/lib/videos";
import { sichereAdresse } from "@/lib/webAdresse";
import { cn } from "@/utils";

export function useErklaertexteSichtbar() {
  const [alle, setAlle] = useState(leseAlle);
  useEffect(() => {
    const neu = () => setAlle(leseAlle());
    window.addEventListener(EREIGNIS, neu);
    return () => window.removeEventListener(EREIGNIS, neu);
  }, []);
  return alle;
}

export function VideoLink({ video, className }) {
  if (!video) return null;
  return (
    <a
      href={sichereAdresse(video.url)}
      target="_blank"
      rel="noopener noreferrer"
      title={video.hinweis}
      data-video-verweis={video.thema || ""}
      data-video-folge={video.folge ?? "playlist"}
      className={cn("inline-flex items-center gap-1.5 text-xs text-muted underline-offset-2 hover:text-sky hover:underline", className)}
    >
      <PlayCircle size={13} aria-hidden="true" className="shrink-0" />
      <span>{video.text}</span>
    </a>
  );
}

/** `zeile`: als eigene Zeile (Absatz mit `className`), etwa oben auf einer Seite; sonst ein Link im Textfluss. */
export default function VideoVerweis({ thema, className, immer = false, zeile = false }) {
  const sichtbar = useErklaertexteSichtbar();
  if (!immer && !sichtbar) return null;
  const link = <VideoLink video={videoFuer(thema)} className={zeile ? undefined : className} />;
  return zeile ? <p className={cn("text-xs", className)} data-video-zeile={thema}>{link}</p> : link;
}
