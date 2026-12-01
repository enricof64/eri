# SPDX-License-Identifier: AGPL-3.0-only
"""Da chi arrivano le credenziali del calendario di un utente.

Questa funzione non solleva mai niente: qualunque cosa restituisca, il chiamante
ci parla e ottiene degli eventi. Sbagliarla significa indicizzare — o mostrare —
il calendario di una persona sotto il nome di un'altra, con il gate verde. È il
caso che la PR #8 aveva dichiarato («Bob interrogherebbe il calendario di
family e non vedrebbe mai il proprio») e che questi test tengono chiuso.
"""
from brain_core.connectors.caldav import creds_for, dav_root, has_calendar

ENV = ("https://nc.example.org", "alice", "segreto-del-compose")


def test_l_utente_storico_ripiega_sull_ambiente():
    """Il caso che esisteva prima del registro, e che deve continuare a valere:
    `family` non ha nessuna connessione salvata e usa le NC_* del compose."""
    assert creds_for("family", {}, {}, ENV, "family") == ENV


def test_bob_usa_la_propria_connessione_caldav_non_quella_di_famiglia():
    """Il difetto vero, quello silenzioso. Con una connessione propria salvata,
    Bob deve leggere il PROPRIO server, non l'account del compose."""
    cfg = {"url": "https://nc.example.org/dav/", "user": "bob", "password": "sua"}
    assert creds_for("bob", cfg, {}, ENV, "family") == (
        "https://nc.example.org/dav", "bob", "sua")


def test_bob_riusa_le_sue_credenziali_nextcloud_quando_il_campo_url_e_vuoto():
    """È ciò che promette l'aiuto del campo URL nel catalogo. Prima del 03/09 il
    campo era `required=True` e questa configurazione risultava incompleta."""
    nc = {"url": "https://nc.example.org", "user": "bob", "password": "sua-nc"}
    assert creds_for("bob", {}, nc, ENV, "family") == (
        "https://nc.example.org", "bob", "sua-nc")


def test_un_utente_senza_connessione_non_eredita_l_account_condiviso():
    """Il terzo gradino è ristretto al proprietario storico di proposito: se
    valesse per tutti, ogni utente si vedrebbe l'agenda dell'account condiviso
    attribuita a sé — gli stessi eventi due volte, sotto due nomi diversi.
    Meglio una tupla incompleta, che il chiamante salta e logga."""
    got = creds_for("bob", {}, {}, ENV, "family")
    assert got == ("", "", "")
    assert not all(got)


def test_la_connessione_caldav_batte_quella_nextcloud_campo_per_campo():
    """I gradini si sovrappongono per campo, non in blocco: un URL CalDAV
    esplicito con le credenziali Nextcloud è una configurazione legittima."""
    cfg = {"url": "https://altro.example.org/dav/"}
    nc = {"url": "https://nc.example.org", "user": "bob", "password": "sua-nc"}
    assert creds_for("bob", cfg, nc, ENV, "family") == (
        "https://altro.example.org/dav", "bob", "sua-nc")


def test_il_proprietario_si_confronta_senza_badare_a_maiuscole_e_spazi():
    assert creds_for(" Family ", {}, {}, ENV, "family") == ENV


def test_dav_root_rispetta_un_percorso_esplicito_e_indovina_solo_nextcloud():
    assert dav_root("https://nc.example.org") == "https://nc.example.org/remote.php/dav"
    assert dav_root("https://nc.example.org/") == "https://nc.example.org/remote.php/dav"
    # Un URL che nomina già /dav/ non va indovinato: è la forma che serve a chi
    # non sta su Nextcloud, e appiccicarci /remote.php/dav darebbe un 404.
    assert dav_root("https://cal.example.org/dav/") == "https://cal.example.org/dav"


# ── «ha un calendario?» è una domanda diversa da «con quali credenziali?» ─────

def test_ha_un_calendario_solo_chi_lo_ha_collegato_piu_l_utente_storico():
    assert has_calendar("family", {}, "family") is True      # il ripiego, sempre
    assert has_calendar("bob", {"url": "x"}, "family") is True
    assert has_calendar("bob", {}, "family") is False


def test_le_credenziali_nextcloud_da_sole_non_fanno_un_calendario():
    """Configurazione sintetica, ma è il caso muto che conta.

    Il registro non ha nessuna riga `caldav`; `alice` però ha una connessione
    `nextcloud` con URL, utente e password identici alle NEXTCLOUD_* del compose.
    Dedurre il calendario dalle sole credenziali gli attribuirebbe l'agenda che
    l'ingest indicizza come `family` — tutti i chunk `source='calendar'` — e /v1/ask la mostrerebbe come
    sua, senza `[shared]`, mentre il layer documenti la mostra condivisa. Stesso
    appuntamento, due proprietari, nessun errore da nessuna parte.
    """
    nc_uguale_all_ambiente = {"url": ENV[0], "user": ENV[1], "password": ENV[2]}
    assert has_calendar("alice", {}, "family") is False
    # e se un giorno collega davvero il proprio calendario lasciando l'URL
    # vuoto, allora sì: la connessione `caldav` esiste, i campi li riempie
    # Nextcloud, ed è la configurazione che l'aiuto del campo suggerisce.
    assert has_calendar("alice", {"user": "alice"}, "family") is True
    assert creds_for("alice", {"user": "alice"}, nc_uguale_all_ambiente,
                     ENV, "family") == (ENV[0], "alice", ENV[2])


# ── Le collezioni si enumerano per href, non per display name ────────────────
#
# La risposta qui sotto (nomi inventati) riproduce la forma di una risposta
# reale: molte collezioni, non tutte con display name, e DUE i cui href sono
# codificati due volte perché il nome della collezione contiene già
# delle sequenze percento. È il caso che faceva sparire due calendari.
from brain_core.connectors.caldav import (collection_url, collections_home,
                                          parse_collections)

PROPFIND_REALE = """<?xml version="1.0"?>
<d:multistatus xmlns:d="DAV:" xmlns:cs="http://calendarserver.org/ns/">
 <d:response>
  <d:href>/remote.php/dav/calendars/admin/</d:href>
  <d:propstat><d:prop><d:displayname/></d:prop><d:status>HTTP/1.1 404 Not Found</d:status></d:propstat>
 </d:response>
 <d:response>
  <d:href>/remote.php/dav/calendars/admin/Public%2bholidays%2b%2528Google%2bCalendar%2bimport%2529/</d:href>
  <d:propstat><d:prop>
    <d:displayname>Public holidays (Google Calendar import)</d:displayname>
    <cs:getctag>http://sabre.io/ns/sync/12</cs:getctag>
  </d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat>
 </d:response>
 <d:response>
  <d:href>/remote.php/dav/calendars/admin/mario.rossi%2540example.org%2b%2528Google%2bCalendar%2bimport%2529/</d:href>
  <d:propstat><d:prop>
    <d:displayname>mario.rossi@example.org (Google Calendar import)</d:displayname>
    <cs:getctag>http://sabre.io/ns/sync/3</cs:getctag>
  </d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat>
 </d:response>
 <d:response>
  <d:href>/remote.php/dav/calendars/admin/personal/</d:href>
  <d:propstat><d:prop>
    <d:displayname>Personali</d:displayname>
    <cs:getctag>http://sabre.io/ns/sync/7</cs:getctag>
  </d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat>
 </d:response>
 <d:response>
  <d:href>/remote.php/dav/calendars/admin/inbox/</d:href>
  <d:propstat><d:prop><d:displayname/><cs:getctag/></d:prop><d:status>HTTP/1.1 404 Not Found</d:status></d:propstat>
 </d:response>
</d:multistatus>"""

HOME = "https://nc.example.org/remote.php/dav/calendars/admin/"


def test_l_href_torna_identico_a_quello_del_server():
    """IL test di questa funzione, e l'unico modo di vedere il difetto.

    `%2528` è un `%28` a sua volta codificato: il nome della collezione contiene
    davvero la sequenza `%28`. Chi ricostruisce l'URL dal display name — cioè
    `python-caldav`, cioè quello che /v1/calendar/* faceva fino al 2026-09-03 —
    lo decodifica una volta di troppo e chiede `...%2B%28Google%2B...`, che su
    SabreDAV è **404**. Misurato su dieci calendari veri: otto rispondevano, i
    due import da Google Calendar no.

    Qualunque "normalizzazione" dell'href — riquotarlo, decodificarlo,
    ricomporlo — riapre esattamente questo buco. Ecco perché il confronto è
    carattere per carattere e non semantico.
    """
    hrefs = [h for h, _n, _c in parse_collections(PROPFIND_REALE, HOME)]
    assert ("/remote.php/dav/calendars/admin/"
            "Public%2bholidays%2b%2528Google%2bCalendar%2bimport%2529/") in hrefs
    assert ("/remote.php/dav/calendars/admin/"
            "mario.rossi%2540example.org%2b%2528Google%2bCalendar%2bimport%2529/") in hrefs


def test_ci_sono_tutte_le_collezioni_e_la_home_non_e_una_di_loro():
    """Il conto è la difesa contro il guasto muto: un filtro troppo stretto non
    solleva niente, restituisce meno calendari — e un'agenda incompleta si legge
    come un'agenda vuota, non come un errore."""
    rows = parse_collections(PROPFIND_REALE, HOME)
    assert len(rows) == 4
    assert all(r[0].rstrip("/") != "/remote.php/dav/calendars/admin" for r in rows)


def test_le_collezioni_senza_nome_tornano_col_nome_vuoto():
    """inbox/outbox/trashbin non hanno display name. Non le scarta il parser:
    mem0-api le esclude (non sono mostrabili né selezionabili per nome),
    l'ingest le tiene perché è ciò che ha sempre fatto. La decisione è del
    chiamante, e va vista nel chiamante."""
    per_href = {h: n for h, n, _c in parse_collections(PROPFIND_REALE, HOME)}
    assert per_href["/remote.php/dav/calendars/admin/inbox/"] == ""
    assert sum(1 for n in per_href.values() if n) == 3


def test_il_displayname_autochiuso_non_ruba_il_nome_di_un_altro_elemento():
    """`<d:displayname/>` è un tag valido e frequente (compare in ogni propstat
    404). Una ricerca non ancorata proseguirebbe fino alla PRIMA chiusura utile,
    che può stare in un'altra proprietà o in un'altra risposta: la collezione
    senza nome ne riceverebbe uno sbagliato, senza che nulla fallisca."""
    xml = """<d:multistatus xmlns:d="DAV:">
     <d:response><d:href>/c/vuoto/</d:href>
      <d:propstat><d:prop><d:displayname/></d:prop></d:propstat>
      <d:propstat><d:prop><d:owner>qualcuno</d:owner></d:prop></d:propstat>
     </d:response>
     <d:response><d:href>/c/pieno/</d:href>
      <d:propstat><d:prop><d:displayname>Vero nome</d:displayname></d:prop></d:propstat>
     </d:response>
    </d:multistatus>"""
    assert parse_collections(xml, "/c/") == [("/c/vuoto/", "", ""), ("/c/pieno/", "Vero nome", "")]


def test_i_prefissi_di_namespace_non_sono_garantiti():
    """`d:` è la scelta di Nextcloud, non una regola: `D:` e nessun prefisso
    sono XML altrettanto valido. Un parser legato a `d:` restituirebbe zero
    collezioni contro un altro server — di nuovo, senza errori."""
    xml = ('<D:multistatus xmlns:D="DAV:"><D:response><D:href>/c/uno/</D:href>'
           '<D:propstat><D:prop><D:displayname>Uno</D:displayname></D:prop></D:propstat>'
           '</D:response></D:multistatus>')
    assert parse_collections(xml, "/c/") == [("/c/uno/", "Uno", "")]


def test_il_nome_arriva_deescapizzato():
    """Il display name viaggia dentro XML: un `&` è `&amp;`. Senza unescape
    finirebbe così com'è nel select della dashboard e nel confronto per nome
    che sceglie il calendario su cui scrivere."""
    xml = ('<d:multistatus xmlns:d="DAV:"><d:response><d:href>/c/x/</d:href>'
           '<d:propstat><d:prop><d:displayname>Casa &amp; Lavoro</d:displayname>'
           '</d:prop></d:propstat></d:response></d:multistatus>')
    assert parse_collections(xml, "/c/")[0][1] == "Casa & Lavoro"


def test_gli_href_del_server_non_devono_somigliare_alla_home_indovinata():
    """La home la INDOVINIAMO dall'URL di connessione; gli href li dichiara il
    server. Il nome DAV del principal può non essere l'utente con cui ci si
    autentica, e dietro un proxy il prefisso cambia. Un parser che pretendesse
    l'href come prefisso della home tornerebbe zero collezioni: un calendario
    vuoto, nessun errore. È il caso che due utenti su due Nextcloud diversi
    riproducono già nella suite dell'ingest."""
    xml = ('<d:multistatus xmlns:d="DAV:"><d:response>'
           '<d:href>/remote.php/dav/calendars/admin/personal/</d:href>'
           '<d:propstat><d:prop><d:displayname>Personali</d:displayname></d:prop>'
           '</d:propstat></d:response></d:multistatus>')
    home = "https://nc.example.org/remote.php/dav/calendars/alice/"
    assert parse_collections(xml, home) == [
        ("/remote.php/dav/calendars/admin/personal/", "Personali", "")]


def test_collections_home_e_dav_root_rispondono_alla_stessa_regola():
    assert collections_home("https://nc.example.org", "admin") == (
        "https://nc.example.org/remote.php/dav/calendars/admin/", "https://nc.example.org")
    # La barra si rimette PRIMA del confronto: `https://host/dav/` ripulito non
    # contiene più `/dav/` e verrebbe allungato a `/dav/remote.php/dav/...`.
    assert collections_home("https://cal.example.org/dav/", "chi") == (
        "https://cal.example.org/dav/", "https://cal.example.org")


def test_collection_url_lascia_stare_gli_href_gia_assoluti():
    assert collection_url("/c/uno/", "https://nc.example.org") == "https://nc.example.org/c/uno/"
    assert collection_url("https://altro.example.org/c/", "https://nc.example.org") == \
        "https://altro.example.org/c/"
    # e soprattutto NON riquota niente: vedi il primo test di questo blocco.
    assert collection_url("/c/a%2528b%2529/", "https://x.example") == \
        "https://x.example/c/a%2528b%2529/"
