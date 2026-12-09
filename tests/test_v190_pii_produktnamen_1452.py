"""Tests fuer #1452: Produktnamen ("Claude") loesen keinen Personenfund aus.

Ein Kontakt im Bestand heisst wie ein Produkt. Bis 1.8.14 meldete
`issue_text_pruefen` dann jede Release-Notiz ("Claude Desktop ist
installiert") als Personenfund mit "NICHT veroeffentlichen". Die Regel:
erkennbar das Produkt -> kein Treffer; Satz ueber eine Bewerbung -> sicherer
Treffer; nur das Wort -> unsicher. Beide Richtungen werden geprueft.
"""
import pytest

from bewerbungs_assistent.services import pii_bestand


PFLICHT_BLOCK = """## Wie installiere oder aktualisiere ich PBP?

Voraussetzung ueberall: [Claude Desktop](https://claude.ai/download) ist installiert.

6. **Claude Desktop oeffnen** (lief es schon: komplett beenden - Rechtsklick aufs Claude-Symbol) und tippen: **Starte die Ersterfassung**
7. Taucht PBP nicht auf: Claude Desktop nochmal komplett beenden und neu starten.
"""


@pytest.fixture
def db_mit_claude(tmp_db, tmp_path):
    assert str(tmp_path) in str(tmp_db.db_path), f"DB nicht isoliert: {tmp_db.db_path}"
    conn = tmp_db.connect()
    conn.execute("INSERT INTO contacts (id, profile_id, full_name, company, created_at) "
                 "VALUES ('k1', 'p', 'Claude', 'Musterfirma Nord', '2026-01-01')")
    conn.commit()
    namen = {e["name"] for e in pii_bestand.sammle_bestandsnamen(tmp_db)}
    assert "claude" in namen, namen
    return tmp_db


def _claude(erg):
    return [t for t in erg["treffer"] if t["name"].lower() == "claude"]


def test_pflicht_block_ist_sauber(db_mit_claude):
    erg = pii_bestand.pruefe_text(db_mit_claude, PFLICHT_BLOCK)
    assert erg["sauber"] is True, erg
    assert not _claude(erg)


@pytest.mark.parametrize("satz", [
    "Das geht nur mit Claude.",
    "Claude Code baut den Release.",
    "Danach Claude neu starten.",
    "Im Chat fragt Claude nach dem Werkzeug.",
])
def test_produkt_im_technik_satz_ist_sauber(db_mit_claude, satz):
    erg = pii_bestand.pruefe_text(db_mit_claude, satz)
    assert erg["sauber"] is True, erg
    assert not _claude(erg), erg


@pytest.mark.parametrize("satz", [
    "Ansprechpartner war Claude, sehr freundlich.",
    "Das Interview mit Claude lief gut.",
    "Claude hat die Absage geschickt.",
    "Die Recruiterin Claude meldet sich naechste Woche.",
])
def test_person_im_bewerbungs_satz_bleibt_ein_treffer(db_mit_claude, satz):
    """Gegenrichtung: derselbe Name als Person bleibt ein sicherer Fund."""
    erg = pii_bestand.pruefe_text(db_mit_claude, satz)
    treffer = _claude(erg)
    assert treffer and treffer[0]["unsicher"] is False, erg
    assert erg["sauber"] is False


def test_nur_der_name_ist_unsicher(db_mit_claude):
    erg = pii_bestand.pruefe_text(db_mit_claude, "Claude meinte, das passt so.")
    treffer = _claude(erg)
    assert treffer and treffer[0]["unsicher"] is True
    assert "Produktname" in treffer[0]["unsicher_grund"]
    assert erg["sauber"] is True


def test_spaetere_person_fundstelle_wird_gefunden(db_mit_claude):
    """Die erste Fundstelle ist das Produkt, die zweite eine Person."""
    text = "Ich nutze Claude Desktop.\nDas Interview mit Claude war gestern."
    erg = pii_bestand.pruefe_text(db_mit_claude, text)
    treffer = _claude(erg)
    assert treffer and treffer[0]["unsicher"] is False
    assert treffer[0]["zeile"] == 2


def test_anonymisieren_ersetzt_nur_die_person(db_mit_claude):
    text = "Ich nutze Claude Desktop.\nDas Interview mit Claude war gestern."
    erg = pii_bestand.anonymisiere_text(db_mit_claude, text)
    assert "Claude Desktop" in erg["text"]
    assert "mit Claude war" not in erg["text"]
    assert any(e["art"] == "person" and e["vorkommen"] == 1 for e in erg["ersetzt"])


def test_ein_gewoehnlicher_personenname_bleibt_unberuehrt(tmp_db, tmp_path):
    """Die Produktregel gilt nur fuer Produktnamen."""
    assert str(tmp_path) in str(tmp_db.db_path)
    conn = tmp_db.connect()
    conn.execute("INSERT INTO contacts (id, profile_id, full_name, created_at) "
                 "VALUES ('k2', 'p', 'Hildegard', '2026-01-01')")
    conn.commit()
    erg = pii_bestand.pruefe_text(tmp_db, "Das geht nur mit Hildegard Desktop.")
    assert erg["sauber"] is False


def test_produktnamen_liste():
    for name in ("claude", "claude desktop", "claude code", "anthropic",
                 "ollama", "elwosa", "pbp", "github"):
        assert name in pii_bestand.PRODUKTNAMEN
