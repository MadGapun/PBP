// Ablage auf der Startseite (#1459, G169): nach dem Ablegen sagt PBP je Datei, was es erkannt hat, wie sicher es ist und
// was als Nächstes zu tun ist. Bis 1.8.14 endete der Ablauf mit „3 Dokumente hochgeladen“, und eine abgelegte Mail ging
// über den Dokumentenweg statt über den Mail-Weg (keine Zuordnung in der Mail-Liste, kein Kontakt, keine Anhänge).
//
// Regeln:
// * Eine Mail (.eml/.msg) geht IMMER über den Mail-Weg, egal wo sie abgelegt wird.
// * PBP rät nicht: hat die Erkennung nichts gefunden (`sonstiges`), steht „nicht sicher“ und eine Auswahl. Ein nächster
//   Schritt, der etwas anlegt oder übernimmt, kommt erst, wenn der Mensch die Art bestätigt hat.
// * Passt eine Mail zu mehreren Bewerbungen, steht „mehrdeutig“ und keine gewählt.
//
// Alles Reine, nichts Gezeichnetes; gezeichnet wird in `components/AblageErgebnisse.jsx`.
import { zuBewerbung, zuDokument, zuMail, zuStelle } from "./wege.js";

const MAIL_ENDUNGEN = [".eml", ".msg"];

/** Welcher Weg eine Datei nimmt: "mail" oder "dokument". */
export function ablageWeg(dateiname) {
  const name = String(dateiname || "").toLowerCase();
  return MAIL_ENDUNGEN.some((e) => name.endsWith(e)) ? "mail" : "dokument";
}

// Dokumenttyp → Art, die der Mensch versteht. Was nicht hier steht, ist eine sichere, aber „andere“ Art.
const ART_AUS_TYP = {
  stellenanzeige: "stellenanzeige",
  recruiter_anfrage: "stellenanzeige",
  lebenslauf: "lebenslauf",
  zeugnis: "zeugnis",
  sonstiges: "unsicher",
};

export const ART_TEXT = {
  stellenanzeige: "Stellenanzeige",
  lebenslauf: "Lebenslauf",
  zeugnis: "Zeugnis",
  mail: "E-Mail",
  anderes: "Dokument",
  unsicher: "Nicht sicher, was das ist",
};

/** Die Auswahl, wenn PBP nicht sicher ist: Art → Dokumenttyp, der gesetzt wird. */
export const AUSWAHL = [
  { art: "stellenanzeige", typ: "stellenanzeige", text: "Stellenanzeige" },
  { art: "lebenslauf", typ: "lebenslauf", text: "Lebenslauf" },
  { art: "zeugnis", typ: "zeugnis", text: "Zeugnis" },
  { art: "anderes", typ: "sonstiges", text: "Etwas anderes" },
];

/** Aus der Antwort des Dokumenten-Uploads: Art, Sicherheit, Dokument. */
export function ergebnisAusDokument(dateiname, antwort) {
  const typ = String(antwort?.doc_type || "sonstiges");
  const art = ART_AUS_TYP[typ] || "anderes";
  return {
    weg: "dokument",
    dateiname,
    dokumentId: antwort?.id || antwort?.document_id || "",
    typ,
    art,
    sicher: art !== "unsicher",
    doppelt: antwort?.status === "duplicate",
  };
}

/** Aus der Antwort des Mail-Uploads: Zuordnung oder „mehrdeutig“, nie eine Wahl. */
export function ergebnisAusMail(dateiname, antwort) {
  const match = antwort?.match || {};
  const kandidaten = Array.isArray(match.kandidaten) ? match.kandidaten : [];
  const mehrdeutig = Boolean(match.mehrdeutig) || kandidaten.length > 1;
  return {
    weg: "mail",
    dateiname,
    mailId: antwort?.email_id || "",
    art: "mail",
    sicher: true,
    betreff: antwort?.parsed?.subject || "",
    bewerbung: mehrdeutig ? null : match.application || null,
    mehrdeutig,
    kandidaten: mehrdeutig ? kandidaten : [],
  };
}

/** Eine Mail, die PBP schon kennt: kein Fehler, sondern „war schon da“. */
export function ergebnisMailDoppelt(dateiname, fehler) {
  return {
    weg: "mail", dateiname, mailId: fehler?.payload?.existing_email_id || "", art: "mail", sicher: true,
    doppelt: true, bewerbung: null, mehrdeutig: false, kandidaten: [],
  };
}

/**
 * Der nächste Schritt zu einem Ergebnis: `text` (ein Satz), `knopf` ({ text, ziel } mit einem Ziel aus `lib/wege.js`)
 * und `claude` (Anleitung für den Weg mit Claude) — `null`, wo es keinen gibt. Ein unsicheres Ergebnis hat keinen Knopf,
 * der etwas tut: erst die Auswahl.
 */
export function naechsterSchritt(ergebnis) {
  if (!ergebnis) return null;
  const datei = ergebnis.dateiname || "die Datei";
  if (ergebnis.weg === "mail") {
    if (ergebnis.doppelt) {
      return { text: "Diese Mail kennt PBP schon.", knopf: knopfOderNull("Mail ansehen", zuMail(ergebnis.mailId)), claude: null };
    }
    if (ergebnis.bewerbung) {
      const b = ergebnis.bewerbung;
      const wer = [b.title, b.company].filter(Boolean).join(" bei ");
      return {
        text: `Die Mail hängt an deiner Bewerbung${wer ? ` „${wer}“` : ""}. Schau dort nach, ob sich der Stand geändert hat.`,
        knopf: knopfOderNull("Bewerbung öffnen", zuBewerbung(b.id)),
        claude: null,
      };
    }
    if (ergebnis.mehrdeutig) {
      return {
        text: `Die Mail passt zu ${ergebnis.kandidaten.length} Bewerbungen. PBP wählt nicht selbst — ordne sie bei der Mail zu.`,
        knopf: knopfOderNull("Mail zuordnen", zuMail(ergebnis.mailId)),
        claude: null,
      };
    }
    return {
      text: "Die Mail passt zu keiner Bewerbung. Ordne sie zu, wenn sie zu einer gehört.",
      knopf: knopfOderNull("Mail zuordnen", zuMail(ergebnis.mailId)),
      claude: null,
    };
  }
  const zumDokument = zuDokument(ergebnis.dokumentId);
  if (!ergebnis.sicher) {
    return { text: "Wähle, was das ist — dann zeigt PBP den nächsten Schritt.", knopf: null, claude: null };
  }
  if (ergebnis.art === "stellenanzeige") {
    return {
      text: "Mach daraus eine Stelle, dann kannst du sie bewerten und dich bewerben. Die Anzeige bleibt als Beleg dabei.",
      knopf: knopfOderNull("Anzeige ansehen", zumDokument),
      // #1459: der Weg ohne Claude — ein Formular mit dem, was PBP aus der Anzeige gelesen hat (nur mit Dokument).
      stelleAnlegen: Boolean(ergebnis.dokumentId),
      claude: `Lies die Stellenanzeige „${datei}“ in PBP, lege daraus eine Stelle an und verknüpfe das Dokument als Beleg mit ihr. Zeig mir vorher Titel, Firma und Ort.`,
    };
  }
  if (ergebnis.art === "lebenslauf") {
    return {
      text: "Ergänze dein Profil aus dem Lebenslauf. Du siehst vorher, was übernommen wird.",
      knopf: knopfOderNull("Lebenslauf ansehen", zumDokument),
      claude: `Lies meinen Lebenslauf „${datei}“ in PBP und ergänze mein Profil daraus. Zeig mir vorher, was du übernehmen willst.`,
    };
  }
  if (ergebnis.art === "zeugnis") {
    return {
      text: "Das Zeugnis liegt bei deinen Dokumenten und steht für Bewerbungen bereit.",
      knopf: knopfOderNull("Zeugnis ansehen", zumDokument),
      claude: null,
    };
  }
  return {
    text: "Das Dokument liegt bei deinen Dokumenten.",
    knopf: knopfOderNull("Zu den Dokumenten", zumDokument),
    claude: null,
  };
}

function knopfOderNull(text, ziel) {
  return ziel ? { text, ziel } : null;
}

/** Die Sammelzeile über den Ergebnissen, mit richtiger Ein- und Mehrzahl. */
export function ablageZusammenfassung(ergebnisse) {
  const liste = Array.isArray(ergebnisse) ? ergebnisse : [];
  if (!liste.length) return "";
  const unsicher = liste.filter((e) => !e.sicher).length;
  const kopf = liste.length === 1 ? "1 Datei abgelegt" : `${liste.length} Dateien abgelegt`;
  if (!unsicher) return `${kopf}. Hier ist, was PBP erkannt hat.`;
  return `${kopf}. Bei ${unsicher === 1 ? "einer" : unsicher} ist PBP nicht sicher — bitte wähle aus.`;
}

// ── Stelle aus der Anzeige (#1459, #766) ──
// Der Server liest Titel, Firma, Ort und Adresse aus dem Text, soweit sie dastehen (`GET /api/document/<id>/stelle-vorschlag`).
// PBP rät nicht: was nicht gefunden wurde, bleibt leer und wird so benannt; angelegt wird erst mit dem Knopf, Titel und
// Firma sind Pflicht. Die Anzeige hängt danach als Beleg (Anker) an der Stelle.

const FELD_TEXT = { titel: "Titel", firma: "Firma", ort: "Ort", url: "Link zur Anzeige" };

/** Die Startwerte des Formulars und ein Satz, was PBP gefunden hat. */
export function stelleFormular(vorschlag) {
  const f = vorschlag?.felder || {};
  const gefunden = Array.isArray(vorschlag?.gefunden) ? vorschlag.gefunden : [];
  const werte = { titel: f.titel || "", firma: f.firma || "", ort: f.ort || "", url: f.url || "" };
  const fehlt = ["titel", "firma"].filter((k) => !werte[k]);
  let hinweis;
  if (!gefunden.length) {
    hinweis = vorschlag?.dokument?.hat_text === false
      ? "PBP konnte aus dieser Datei keinen Text lesen. Trag Titel und Firma selbst ein."
      : "PBP hat in der Anzeige keine Angaben sicher erkannt. Trag Titel und Firma selbst ein.";
  } else {
    const namen = gefunden.map((k) => FELD_TEXT[k] || k).join(", ");
    hinweis = `Aus der Anzeige gelesen: ${namen}. Bitte prüfen${fehlt.length ? ` und ${fehlt.map((k) => FELD_TEXT[k]).join(" und ")} ergänzen` : ""}.`;
  }
  return { werte, hinweis, fehlt };
}

/** Darf angelegt werden? Titel und Firma braucht jede Stelle. */
export function stelleVollstaendig(werte) {
  return Boolean(String(werte?.titel || "").trim() && String(werte?.firma || "").trim());
}

/**
 * Was nach dem Anlegen zu sehen ist: `text`, `ton` ("ok" | "hinweis"), `oeffnen` (Ziel der Stelle), `anhaengen` (Kennung
 * einer vorhandenen Stelle, an die die Anzeige gehängt werden kann), `trotzdem` (erneut mit force).
 */
export function stelleErgebnis(antwort) {
  const a = antwort || {};
  const stelle = a.stelle || a.vorhandene_stelle || null;
  const oeffnen = stelle ? zuStelle(stelle.hash) : null;
  if (a.status === "angelegt") {
    return { text: a.nachricht || "Stelle angelegt.", ton: "ok", oeffnen, anhaengen: "", trotzdem: false };
  }
  if (a.status === "verknuepft") {
    return { text: a.nachricht || "Die Anzeige hängt an der Stelle.", ton: "ok", oeffnen, anhaengen: "", trotzdem: false };
  }
  if (a.status === "schon_angelegt") {
    return { text: "Aus dieser Anzeige gibt es schon eine Stelle.", ton: "ok", oeffnen, anhaengen: "", trotzdem: false };
  }
  if (a.status === "nicht_angelegt") {
    return {
      text: a.nachricht || "Die Stelle wurde nicht angelegt.",
      ton: "hinweis",
      oeffnen,
      anhaengen: a.vorhandene_stelle?.hash || "",
      trotzdem: Boolean(a.trotzdem_moeglich),
    };
  }
  return { text: a.nachricht || "Das hat nicht geklappt.", ton: "hinweis", oeffnen: null, anhaengen: "", trotzdem: false };
}
