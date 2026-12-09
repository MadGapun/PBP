/**
 * Videos zu PBP (#1418, Stufe 2): EIN Ziel, auf das jeder Video-Verweis in der Oberfläche zeigt.
 *
 * Ziel ist direkt die YouTube-Playlist der Serie (Wunsch des Inhabers, 09.12.2026), keine einzelne Video-Adresse: eine
 * installierte Fassung lebt lange, und feste Video-IDs veralten, sobald eine Folge ersetzt wird; die Playlist bleibt.
 * Die Feinzuordnung (Thema -> Folge -> Zeitmarke) steht im Wiki (Seite „Videos“).
 * PBP lädt nichts von YouTube nach, bettet nichts ein und fragt nichts ab: der Verweis ist ein gewöhnlicher Link, der
 * erst auf Klick im Browser öffnet (Zusage „alles lokal“). Ein Test hält fest, dass dies die einzige YouTube-Adresse im Programm ist.
 */
export const VIDEOS_ZIEL = "https://www.youtube.com/playlist?list=PLVHo3hIz-Rj4";

export const VIDEOS_TITEL = "Videos";

export const VIDEOS_HINWEIS = "Die Videoserie zu PBP auf YouTube: alle Folgen der Reihe nach (öffnet im Browser).";
