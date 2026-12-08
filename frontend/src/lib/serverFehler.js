// #1347: Lehnt der Server einen Aufruf ab, sieht der Mensch einen Satz, der sagt,
// was nicht geklappt hat und was er tun kann — nie "HTTP 503" und nie "gespeichert".
//
// Der Satz des Servers hat Vorrang (er ist meist schon deutsch und konkret). Fehlt er
// oder ist er technisch ("HTTP 500", "Internal Server Error", ein Python-Fehlername),
// gilt der Satz zum Statuscode.

const SATZ_JE_STATUS = {
  400: "Die Eingabe passt so nicht. Bitte prüfe die Angaben und versuche es noch einmal.",
  401: "PBP hat die Anfrage nicht angenommen. Lade die Seite neu und versuche es noch einmal.",
  403: "Dieser Bereich ist gesperrt. Du kannst die Sperre in den Einstellungen aufheben.",
  404: "Der Eintrag wurde nicht gefunden. Vielleicht wurde er inzwischen gelöscht — lade die Seite neu.",
  409: "Das passt nicht zum aktuellen Stand. Lade die Seite neu und versuche es noch einmal.",
  413: "Die Datei ist zu groß. Versuche es mit einer kleineren Datei.",
  422: "Die Eingabe passt so nicht. Bitte prüfe die Angaben und versuche es noch einmal.",
  500: "In PBP ist ein Fehler aufgetreten. Es wurde nichts gespeichert. Versuche es noch einmal; bleibt der Fehler, melde ihn unter Einstellungen › Hilfe.",
  503: "PBP kann gerade nicht speichern, weil die Daten zu einer neueren PBP-Fassung gehören. Starte PBP neu oder installiere das Update.",
};

const ALLGEMEIN = "Das hat nicht geklappt, es wurde nichts gespeichert. Versuche es noch einmal.";

/** Sieht ein Text des Servers technisch aus (kein Satz für Menschen)? */
export function technisch(text) {
  const t = String(text ?? "").trim();
  if (!t) return true;
  if (/^HTTP \d{3}$/i.test(t)) return true;
  if (/^(Internal Server Error|Bad Request|Not Found|Service Unavailable|Forbidden|Unprocessable Entity)$/i.test(t)) return true;
  if (/Traceback|^\w+(Error|Exception)\b|sqlite3\.|NoneType/.test(t)) return true;
  if (/^\s*[<{[]/.test(t)) return true; // HTML-Seite oder JSON als Text
  return false;
}

/** Der Satz für eine Ablehnung: Text des Servers, wenn er lesbar ist, sonst der Satz zum Status. */
export function fehlerSatz(status, serverText) {
  if (!technisch(serverText)) return String(serverText).trim();
  return SATZ_JE_STATUS[Number(status)] || ALLGEMEIN;
}

/** Text aus einer Fehlerantwort (JSON oder Text) holen; ohne Text: "". */
export function textAusAntwort(payload) {
  if (!payload) return "";
  if (typeof payload === "string") return payload;
  return payload.error || payload.fehler || payload.message || payload.nachricht || payload.hinweis || "";
}
