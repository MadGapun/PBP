"""Eine Schrift und eine Textfunktion für alle PDF-Wege (#1336).

Lebenslauf, Anschreiben, Fachprofil und Referenzliste suchten die Unicode-Schrift unter einem festen Linux-Pfad
(`/usr/share/fonts/...`). Unter Windows und macOS, also bei fast allen Anwendern, fiel das auf Helvetica zurück: aus
„Müller“ wurde „Mueller“, und ein Gedankenstrich, ein Euro-Zeichen oder deutsche Anführungszeichen ließen den
Anschreiben-Export abbrechen (`FPDFUnicodeEncodingException`).

Der Bewerbungsbericht (#798, #1420) nutzt seit 1.8.9 DejaVu Sans aus matplotlib, das PBP ohnehin mitbringt (Abhängigkeit in
`pyproject.toml`; DejaVu steht unter einer freien Lizenz, die die Weitergabe erlaubt). Dieses Modul ist dieser Weg als EINE
Funktion für alle PDFs:

* `dejavu_pfade()` — die vier Schnitte aus matplotlib, oder None.
* `schrift_einrichten(pdf)` — meldet die Schnitte an und sagt, welche Schrift gilt („DejaVu“ oder „Helvetica“).
* `pdf_text(text, schrift)` — der Text für diese Schrift: mit DejaVu unverändert (nur das weiche Trennzeichen fällt weg);
  ohne sie bleiben Umlaute (sie gehören zu Latin-1), nur Zeichen außerhalb von Latin-1 werden ersetzt (€ → EUR, – → -).
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

UNICODE_SCHRIFT = "DejaVu"
ERSATZ_SCHRIFT = "Helvetica"

#: Zeichen außerhalb von Latin-1, die Textprogramme und Claude von selbst setzen, mit lesbarem Ersatz.
_ERSATZ = {
    "€": "EUR", "–": "-", "—": "-", "−": "-",
    "„": '"', "“": '"', "”": '"', "‚": "'", "‘": "'", "’": "'",
    "…": "...", "•": "*", "·": "-",
    "→": "->", "←": "<-", "↔": "<->", "⇒": "=>", "⇐": "<=", "⇔": "<=>",
    "≤": "<=", "≥": ">=", " ": " ", " ": " ", " ": " ",
}


def dejavu_pfade() -> Optional[dict]:
    """Die vier DejaVu-Sans-Schnitte, die matplotlib mitbringt (sonst None)."""
    try:
        import matplotlib
        ordner = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
        pfade = {"": ordner / "DejaVuSans.ttf",
                 "B": ordner / "DejaVuSans-Bold.ttf",
                 "I": ordner / "DejaVuSans-Oblique.ttf",
                 "BI": ordner / "DejaVuSans-BoldOblique.ttf"}
        return pfade if all(p.is_file() for p in pfade.values()) else None
    except Exception:  # noqa: BLE001 — ohne matplotlib bleibt es bei Latin-1
        return None


def schrift_einrichten(pdf) -> str:
    """Meldet DejaVu Sans am PDF an. Rückgabe: der Name der Schrift, mit der geschrieben wird."""
    pfade = dejavu_pfade()
    if not pfade:
        logger.info("Unicode-Schrift nicht gefunden, PDF mit Latin-1-Schrift")
        return ERSATZ_SCHRIFT
    try:
        for stil, datei in pfade.items():
            pdf.add_font(UNICODE_SCHRIFT, stil, str(datei))
        return UNICODE_SCHRIFT
    except Exception as exc:  # noqa: BLE001
        logger.warning("Unicode-Schrift nicht ladbar: %s", exc)
        return ERSATZ_SCHRIFT


def pdf_text(text, schrift: str) -> str:
    """Der Text so, dass ihn die Schrift setzen kann. `None` wird zu einem leeren Text, nie zu „None“."""
    if text is None:
        return ""
    text = str(text).replace("­", "")
    if schrift == UNICODE_SCHRIFT:
        return text
    for alt, neu in _ERSATZ.items():
        text = text.replace(alt, neu)
    return text.encode("latin-1", errors="replace").decode("latin-1")
