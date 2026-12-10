"""Messung zu #1325: wie verschieben sich die Punkte, wenn PLUS-Mehrwortbegriffe
streng zaehlen und MINUS Beugung kennt?

HISTORISCHE MESSUNG (Stand 1.9.0-beta.2, Commit c56ae919). Variante c2 ist seit
1.9.0-beta.3 Produktcode: ``job_scraper._fuzzy_keyword_match`` (PLUS-Mehrwort
ueber ``_phrase_tolerant_match``) und ``job_scraper._minus_keyword_match``. Die
Nachbauten unten sind NICHT die gueltige Regel und werden nicht gepflegt. Auf dem
heutigen Code fehlt die alte Basis; das Skript bricht deshalb ab, statt eine
falsche Messung zu liefern. Zum Nachmessen den Commit c56ae919 auschecken.
Ergebnis (5.173 Stellen): c2 aendert ca. 909-955 Stellen, alle nach unten,
Median -2, Spearman 0,95.

NUR MESSEN. Der Produktcode wird nicht geaendert; die Varianten entstehen hier
per Monkeypatch und gelten nur in diesem Prozess.

Ablauf:
1. Die Quell-DB wird NUR LESEND (``mode=ro``) ueber die sqlite3-Backup-API in
   einen frischen Temp-Ordner kopiert. Dieser Ordner wird ``BA_DATA_DIR``; das
   Skript assertet, dass die geoeffnete DB darin liegt.
2. Fuer alle Stellen des aktiven Profils werden die Punkte mit der bestehenden
   ``calculate_score`` berechnet (Basis) und dann mit drei Varianten:
     a  PLUS-Mehrwortbegriffe streng (kein Mehrwort-Split; Phrase mit Beugung,
        Substring, Synonyme bleiben)
     b  MINUS mit einfacher Beugung (-e/-en/-er/-es/-s/-n am letzten Wort)
     c  a und b zusammen
3. Ausgabe: nur Zaehlungen und Kennzahlen, keine Titel, Firmen oder Texte.
   Beispiele nennen nur die Suchbegriffe des Profils.

Netzwerk ist im Prozess gesperrt (nur Loopback waere erlaubt, wird aber nicht
gebraucht); es wird nichts zurueckgeschrieben ausser in die Kopie.

Aufruf:
    PYTHONPATH=src .venv/Scripts/python.exe scripts/messung_1325.py \
        [--quelle <pfad zur pbp.db>] [--json <ausgabe.json>]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import sqlite3
import statistics
import sys
import tempfile
from pathlib import Path


# --- Netzwerk sperren (kein Ollama, kein Port 8200, kein Internet) ----------
def _gesperrt(*_a, **_k):
    raise OSError("Netzwerk in der Messung gesperrt (#1325)")


socket.socket.connect = _gesperrt  # type: ignore[assignment]
socket.create_connection = _gesperrt  # type: ignore[assignment]


def _kopie_anlegen(quelle: Path) -> Path:
    if not quelle.exists():
        raise SystemExit(f"Quelle fehlt: {quelle}")
    tmpdir = Path(tempfile.mkdtemp(prefix="pbp_messung_1325_"))
    ziel = tmpdir / "pbp.db"
    src = sqlite3.connect(f"file:{quelle.as_posix()}?mode=ro", uri=True)
    dst = sqlite3.connect(str(ziel))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return tmpdir


# --- Statistik ---------------------------------------------------------------
def _raenge(werte: list[float]) -> list[float]:
    """Raenge mit Mittelwert bei Gleichstand (absteigend: hoechster Wert = 1)."""
    idx = sorted(range(len(werte)), key=lambda i: -werte[i])
    r = [0.0] * len(werte)
    i = 0
    while i < len(idx):
        j = i
        while j + 1 < len(idx) and werte[idx[j + 1]] == werte[idx[i]]:
            j += 1
        mittel = (i + j) / 2 + 1
        for k in range(i, j + 1):
            r[idx[k]] = mittel
        i = j + 1
    return r


def _spearman(a: list[float], b: list[float]) -> float | None:
    if len(a) < 2:
        return None
    ra, rb = _raenge(a), _raenge(b)
    ma, mb = statistics.fmean(ra), statistics.fmean(rb)
    num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    den = (sum((x - ma) ** 2 for x in ra) * sum((y - mb) ** 2 for y in rb)) ** 0.5
    return round(num / den, 4) if den else None


def _top_menge(werte: list[float], n: int) -> set[int]:
    """Indizes der Top n; bei Gleichstand an der Grenze alle Gleichstaende."""
    if not werte:
        return set()
    sortiert = sorted(werte, reverse=True)
    grenze = sortiert[min(n, len(sortiert)) - 1]
    return {i for i, w in enumerate(werte) if w >= grenze}


KLASSEN = [(-1e9, 0), (0, 0.0001), (0.0001, 5), (5, 10), (10, 20), (20, 40),
           (40, 80), (80, 1e9)]
KLASSEN_NAMEN = ["< 0", "0", "> 0 bis < 5", "5 bis < 10", "10 bis < 20",
                 "20 bis < 40", "40 bis < 80", ">= 80"]


def _histogramm(werte: list[float]) -> dict:
    h = {n: 0 for n in KLASSEN_NAMEN}
    for w in werte:
        for (lo, hi), n in zip(KLASSEN, KLASSEN_NAMEN):
            if lo <= w < hi:
                h[n] += 1
                break
    return h


def _verteilung(werte: list[float]) -> dict:
    if not werte:
        return {}
    s = sorted(werte)
    q = lambda p: s[min(len(s) - 1, int(round(p * (len(s) - 1))))]  # noqa: E731
    return {"n": len(s), "min": s[0], "p25": q(0.25), "median": statistics.median(s),
            "p75": q(0.75), "p90": q(0.9), "max": s[-1],
            "mittel": round(statistics.fmean(s), 2), "null": sum(1 for w in s if w == 0)}


# --- Hauptteil ---------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--quelle", default=os.path.join(
        os.environ.get("LOCALAPPDATA", ""), "BewerbungsAssistent", "data", "pbp.db"))
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    tmpdir = _kopie_anlegen(Path(args.quelle))
    os.environ["BA_DATA_DIR"] = str(tmpdir)

    from bewerbungs_assistent import database
    db = database.Database()
    db.initialize()
    assert str(tmpdir) in str(db.db_path), f"DB nicht isoliert: {db.db_path}"
    assert Path(args.quelle).resolve() != Path(db.db_path).resolve()

    import bewerbungs_assistent.job_scraper as js
    from bewerbungs_assistent.services import scoring_kriterien, schwellen_stufen

    if hasattr(js, "_minus_keyword_match"):
        raise SystemExit("Historische Messung (#1325): c2 ist schon Produktcode, die alte "
                         "Basis fehlt. Zum Nachmessen Commit c56ae919 auschecken.")

    criteria = scoring_kriterien.fuer_scoring(db)
    plus = [str(k) for k in (criteria.get("keywords_plus") or [])]
    minus = [str(k) for k in (criteria.get("keywords_minus") or [])]
    andere = {str(k).strip().lower() for k in (
        (criteria.get("keywords_muss") or []) + (criteria.get("keywords_ausschluss") or []))}
    plus_set = {k.strip().lower() for k in plus}
    minus_set = {k.strip().lower() for k in minus} - andere

    def _mehrwort(kw: str) -> bool:
        return len([p for p in re.split(r"[\s\-/]+", kw.strip()) if p]) > 1

    orig_fuzzy = js._fuzzy_keyword_match
    orig_strict = js._strict_keyword_match

    # Variante a: PLUS-Mehrwortbegriff ohne Mehrwort-Split
    def plus_streng(kw: str, text: str) -> bool:
        kw_l = kw.lower().strip()
        tl = text.lower()
        if kw_l in tl or js._normalize_for_matching(kw_l) in js._normalize_for_matching(tl):
            return True
        if orig_strict(kw, text, beugung=True):
            return True
        tn = js._normalize_for_matching(tl)
        for key, syns in js._SYNONYM_MAP.items():
            if key == kw_l or kw_l in syns:
                for term in [key] + list(syns):
                    tnorm = js._normalize_for_matching(term)
                    if len(term) <= js._SHORT_KW_BOUNDARY_THRESHOLD and " " not in term:
                        if js._word_boundary_match(term, tl) or js._word_boundary_match(tnorm, tn):
                            return True
                    elif term in tl or tnorm in tn:
                        return True
        return False

    # Variante a2: wie a, aber Phrase tolerant gegen Zusammenschreibung
    # ("Stakeholdermanagement") und Endungen an JEDEM Wort ("Programme Management").
    def _phrase_tolerant(kw: str, text: str) -> bool:
        for needle, hay in ((kw.lower().strip(), text.lower()),
                            (js._normalize_for_matching(kw.lower().strip()),
                             js._normalize_for_matching(text.lower()))):
            teile = [w for w in re.split(r"[\s\-/]+", needle) if w]
            if not teile:
                continue
            stuecke = [re.escape(t) + (r"\w{0,3}" if len(t) >= 4 and t.isalpha() else "")
                       for t in teile]
            pat = r"(?<![\w])" + r"[\s\-/]*".join(stuecke) + r"(?![\w])"
            if re.search(pat, hay):
                return True
        return False

    def plus_streng_tolerant(kw: str, text: str) -> bool:
        return plus_streng(kw, text) or _phrase_tolerant(kw, text)

    def _ablehnung_einordnen(kw: str, text: str) -> str:
        """Warum faellt ein Mehrwort-Treffer weg? (nur Zaehlung)"""
        if _phrase_tolerant(kw, text):
            return "zusammengeschrieben_oder_gebeugt"
        teile = [w for w in re.split(r"[\s\-/]+", kw.lower().strip()) if w]
        hay = js._normalize_for_matching(text.lower())
        teile = [js._normalize_for_matching(t) for t in teile]
        nah = (r"(?<![\w])" + r"\w{0,3}\W+(?:\w+\W+){0,3}".join(re.escape(t) for t in teile)
               + r"\w{0,3}(?![\w])")
        if re.search(nah, hay):
            return "nah_beieinander"
        return "verstreut"

    einordnung: dict[str, int] = {}

    # Variante b: MINUS mit Beugung
    _ENDUNG_B = r"(?:en|er|es|e|s|n)?"

    def minus_gebeugt(kw: str, text: str) -> bool:
        kw_l = kw.lower().strip()
        if not kw_l:
            return False
        for needle, hay in ((kw_l, text.lower()),
                            (js._normalize_for_matching(kw_l),
                             js._normalize_for_matching(text.lower()))):
            teile = [w for w in re.split(r"[\s\-/]+", needle) if w]
            if not teile:
                continue
            endung = _ENDUNG_B if (len(teile[-1]) >= 4 and teile[-1].isalpha()) else ""
            pat = (r"(?<![\w])" + r"[\s\-/]+".join(re.escape(p) for p in teile)
                   + endung + r"(?![\w])")
            if re.search(pat, hay):
                return True
        return False

    abweichung: dict[str, set] = {}
    mess_lauf_kern = [0]  # Index der gerade gerechneten Stelle
    gesehen: set = set()

    def fuzzy_patch(variante: str):
        def f(kw, text):
            alt = orig_fuzzy(kw, text)
            if (variante in ("a", "c", "a2", "c2") and kw.strip().lower() in plus_set
                    and _mehrwort(kw)):
                neu = (plus_streng_tolerant(kw, text) if variante in ("a2", "c2")
                       else plus_streng(kw, text))
                if neu != alt:
                    abweichung.setdefault("plus", set()).add(kw)
                    if variante == "a" and (mess_lauf_kern[0], kw) not in gesehen:
                        gesehen.add((mess_lauf_kern[0], kw))
                        art = _ablehnung_einordnen(kw, text)
                        einordnung[art] = einordnung.get(art, 0) + 1
                return neu
            return alt
        return f

    def strict_patch(variante: str):
        def f(kw, text, beugung=False):
            alt = orig_strict(kw, text, beugung=beugung)
            if (variante in ("b", "c", "c2") and not beugung
                    and kw.strip().lower() in minus_set):
                neu = minus_gebeugt(kw, text)
                if neu != alt:
                    abweichung.setdefault("minus", set()).add(kw)
                return neu
            return alt
        return f

    conn = db.connect()
    pid = db.get_active_profile_id()
    rows = conn.execute(
        "SELECT * FROM jobs WHERE (profile_id=? OR profile_id IS NULL)", (pid,)).fetchall()
    jobs = [db._serialize_job_row(r) for r in rows]
    def _oeffentlich(h: str) -> str:
        return h.split(":", 1)[1] if h and ":" in h else (h or "")

    beworben = {_oeffentlich(r[0]) for r in conn.execute(
        "SELECT job_hash FROM applications WHERE job_hash IS NOT NULL "
        "AND (profile_id=? OR profile_id IS NULL) "
        "UNION SELECT aj.job_hash FROM application_jobs aj "
        "JOIN applications a ON a.id = aj.application_id "
        "WHERE (a.profile_id=? OR a.profile_id IS NULL)", (pid, pid)).fetchall()}

    def rechnen(variante: str | None):
        js._fuzzy_keyword_match = fuzzy_patch(variante) if variante else orig_fuzzy
        js._strict_keyword_match = strict_patch(variante) if variante else orig_strict
        werte, gruende = [], []
        try:
            for nr, j in enumerate(jobs):
                mess_lauf_kern[0] = nr
                abweichung.clear()
                s = round(float(js.calculate_score(dict(j), criteria) or 0), 1)
                werte.append(s)
                gruende.append({k: sorted(v) for k, v in abweichung.items()})
        finally:
            js._fuzzy_keyword_match = orig_fuzzy
            js._strict_keyword_match = orig_strict
        return werte, gruende

    basis, _ = rechnen(None)
    gespeichert = [round(float(j.get("score") or 0), 1) for j in jobs]
    aktiv = [bool(j.get("is_active")) for j in jobs]
    ist_beworben = [_oeffentlich(j.get("hash", "")) in beworben for j in jobs]

    schwellen = {"speichern (gewaehlt)": schwellen_stufen.wert_fuer(db, schwellen_stufen.SPEICHERN),
                 "liste (gewaehlt)": schwellen_stufen.wert_fuer(db, schwellen_stufen.LISTE)}
    try:
        for s in schwellen_stufen.stufen(db)["stufen"]:
            schwellen[f"stufe {s['schluessel']}"] = float(s.get("wert") or 0)
    except Exception as exc:  # pragma: no cover
        schwellen["stufen_fehler"] = str(exc)

    ergebnis = {
        "stellen_gesamt": len(jobs), "aktiv": sum(aktiv), "beworben_verknuepft": sum(ist_beworben),
        "kriterien": {"muss": len(criteria.get("keywords_muss") or []), "plus": len(plus),
                      "plus_mehrwort": sum(1 for k in plus if _mehrwort(k)),
                      "minus": len(minus), "minus_mehrwort": sum(1 for k in minus if _mehrwort(k))},
        "basis_gegen_gespeichert_abweichend": sum(1 for a, b in zip(basis, gespeichert) if a != b),
        "schwellen": schwellen,
        "basis": {"alle": _verteilung(basis),
                  "aktiv": _verteilung([w for w, a in zip(basis, aktiv) if a]),
                  "histogramm_alle": _histogramm(basis)},
        "varianten": {},
    }

    for v in ("a", "a2", "b", "c", "c2"):
        neu, gruende = rechnen(v)
        diffs = [n - b for n, b in zip(neu, basis)]
        geaendert = [i for i, d in enumerate(diffs) if d != 0]
        begriffe: dict[str, int] = {}
        for i in geaendert:
            for seite, kws in gruende[i].items():
                for k in kws:
                    begriffe[f"{seite}:{k}"] = begriffe.get(f"{seite}:{k}", 0) + 1
        aktiv_idx = [i for i, a in enumerate(aktiv) if a]
        teil = {
            "geaendert_alle": len(geaendert),
            "geaendert_aktiv": sum(1 for i in geaendert if aktiv[i]),
            "gestiegen": sum(1 for d in diffs if d > 0),
            "gesunken": sum(1 for d in diffs if d < 0),
            "delta_verteilung": _verteilung([diffs[i] for i in geaendert]),
            "verteilung_alle": _verteilung(neu),
            "verteilung_aktiv": _verteilung([neu[i] for i in aktiv_idx]),
            "histogramm_alle": _histogramm(neu),
            "spearman_alle": _spearman(basis, neu),
            "spearman_aktiv": _spearman([basis[i] for i in aktiv_idx], [neu[i] for i in aktiv_idx]),
            "begriffe_haeufigkeit": dict(sorted(begriffe.items(), key=lambda kv: -kv[1])),
            "beispiele": [],
            "schwelle": {},
            "top": {},
        }
        for n in (20, 50):
            for name, idx in (("alle", list(range(len(jobs)))), ("aktiv", aktiv_idx)):
                b = [basis[i] for i in idx]
                nn = [neu[i] for i in idx]
                tb, tn = _top_menge(b, n), _top_menge(nn, n)
                rb, rn = _raenge(b), _raenge(nn)
                in_top = [k for k in tb]
                teil["top"][f"top{n}_{name}"] = {
                    "groesse_basis": len(tb), "groesse_neu": len(tn),
                    "raus": len(tb - tn), "rein": len(tn - tb),
                    "platzwechsel_in_basis_top": sum(1 for k in in_top if rb[k] != rn[k]),
                    "mittlere_platzverschiebung": round(statistics.fmean(
                        abs(rb[k] - rn[k]) for k in in_top), 2) if in_top else 0,
                }
        for sname, sw in schwellen.items():
            if not isinstance(sw, float) or sw <= 0:
                continue
            runter = [i for i in range(len(jobs)) if basis[i] >= sw > neu[i]]
            hoch = [i for i in range(len(jobs)) if neu[i] >= sw > basis[i]]
            teil["schwelle"][f"{sname} = {sw}"] = {
                "unter_schwelle_gefallen": len(runter), "ueber_schwelle_gestiegen": len(hoch),
                "davon_aktiv_runter": sum(1 for i in runter if aktiv[i]),
                "davon_aktiv_hoch": sum(1 for i in hoch if aktiv[i]),
                "davon_beworben_runter": sum(1 for i in runter if ist_beworben[i]),
                "davon_beworben_hoch": sum(1 for i in hoch if ist_beworben[i]),
            }
        teil["beworben_geaendert"] = sum(1 for i in geaendert if ist_beworben[i])
        teil["beworben_gesunken"] = sum(1 for i in geaendert if ist_beworben[i] and diffs[i] < 0)
        for i in sorted(geaendert, key=lambda k: -abs(diffs[k]))[:8]:
            teil["beispiele"].append({"alt": basis[i], "neu": neu[i], "aktiv": aktiv[i],
                                      "beworben": ist_beworben[i], "begriffe": gruende[i]})
        if v == "a":
            teil["wegfall_einordnung_stelle_begriff"] = dict(einordnung)
        ergebnis["varianten"][v] = teil

    text = json.dumps(ergebnis, ensure_ascii=False, indent=2, default=str)
    if args.json:
        Path(args.json).write_bytes(text.encode("utf-8"))
    print(text)
    print(f"\n[Kopie] {tmpdir}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
