/**
 * Videos zu PBP (#1418, Stufe 2): EIN Ziel, auf das jeder Video-Verweis in der Oberfläche zeigt.
 *
 * Bewusst die Wiki-Seite „Videos“ und keine einzelne Video-Adresse: eine installierte Fassung lebt lange, und feste
 * Video-IDs veralten, sobald eine Folge ersetzt wird. Die Feinzuordnung (Thema -> Folge -> Zeitmarke) steht im Wiki.
 * PBP lädt nichts von YouTube nach, bettet nichts ein und fragt nichts ab: der Verweis ist ein gewöhnlicher Link, der
 * erst auf Klick im Browser öffnet (Zusage „alles lokal“). Ein Test hält fest, dass keine YouTube-Adresse im Programm steht.
 */
export const VIDEOS_ZIEL = "https://github.com/MadGapun/PBP/wiki/Videos";

export const VIDEOS_TITEL = "Videos";

export const VIDEOS_HINWEIS = "Die Videoserie zu PBP: alle Folgen mit Thema und Kapitelmarken (öffnet im Browser).";
