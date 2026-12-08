/**
 * Profil-Lücken — #1369 (Einrichten ohne Claude)
 *
 * Die Profilseite zeigte nur „Vollständigkeit: N %“. Welche Bereiche fehlen, wusste nur der Einrichtungsdialog
 * (`workspace.profile.missing_areas`). Hier wird aus derselben Liste ein Weg: je Lücke das Formular, in dem sie
 * geschlossen wird, und ob sie für die Suche nötig ist oder erst bei der Bewerbung hilft.
 *
 * Die Namen kommen vom Server (`PROFILE_COMPLETENESS_CHECKS` in `services/profile_service.py`); ein unbekannter Name
 * bleibt sichtbar (Lücke ohne Sprungziel), statt still zu verschwinden.
 */

const ZIELE = {
  "Name": { anker: "profil-persoenlich", fuerSuche: false },
  "Kontaktdaten (E-Mail/Telefon)": { anker: "profil-persoenlich", fuerSuche: false },
  "Adresse": { anker: "profil-persoenlich", fuerSuche: false },
  "Kurzprofil/Summary": { anker: "profil-persoenlich", fuerSuche: false, text: "Kurzprofil" },
  "Berufserfahrung": { anker: "profil-erfahrung", fuerSuche: true },
  "Projekte (STAR)": { anker: "profil-erfahrung", fuerSuche: false, text: "Projekte" },
  "Ausbildung": { anker: "profil-ausbildung", fuerSuche: false },
  "Skills": { anker: "profil-skills", fuerSuche: true },
  "Job-Praeferenzen": { seite: "suche", fuerSuche: true, text: "Job-Präferenzen (Gehalt, Entfernung, Stellenart)" },
};

/** @returns {Array<{name, text, anker: string|null, seite: string|null, fuerSuche: boolean}>} — erst die für die Suche */
export function profilLuecken(fehlend) {
  const liste = (Array.isArray(fehlend) ? fehlend : []).filter(Boolean).map((name) => {
    const z = ZIELE[name] || {};
    return { name, text: z.text || name, anker: z.anker || null, seite: z.seite || null, fuerSuche: Boolean(z.fuerSuche) };
  });
  return [...liste.filter((l) => l.fuerSuche), ...liste.filter((l) => !l.fuerSuche)];
}
