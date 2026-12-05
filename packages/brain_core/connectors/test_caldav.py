# SPDX-License-Identifier: AGPL-3.0-only
"""Where a user's calendar credentials come from.

This function never raises: whatever it returns, the caller talks to it and
gets events. Getting it wrong means indexing — or showing — one person's
calendar under another's name, with the gate green. It is the case PR #8 had
declared ("Bob would query family's calendar and never see his own") and that
these tests keep closed.
"""
from brain_core.connectors.caldav import creds_for, dav_root, has_calendar

ENV = ("https://nc.example.org", "alice", "segreto-del-compose")


def test_l_utente_storico_ripiega_sull_ambiente():
    """The case that existed before the registry, and must keep holding:
    `family` has no saved connection and uses the compose's NC_*."""
    assert creds_for("family", {}, {}, ENV, "family") == ENV


def test_bob_usa_la_propria_connessione_caldav_non_quella_di_famiglia():
    """The real, silent defect. With his own saved connection, Bob must read
    his OWN server, not the compose account."""
    cfg = {"url": "https://nc.example.org/dav/", "user": "bob", "password": "sua"}
    assert creds_for("bob", cfg, {}, ENV, "family") == (
        "https://nc.example.org/dav", "bob", "sua")


def test_bob_riusa_le_sue_credenziali_nextcloud_quando_il_campo_url_e_vuoto():
    """It is what the URL field's help in the catalog promises. Before 03/09 the
    field was `required=True` and this configuration showed up as incomplete."""
    nc = {"url": "https://nc.example.org", "user": "bob", "password": "sua-nc"}
    assert creds_for("bob", {}, nc, ENV, "family") == (
        "https://nc.example.org", "bob", "sua-nc")


def test_un_utente_senza_connessione_non_eredita_l_account_condiviso():
    """The third step is restricted to the historical owner on purpose: if it
    applied to everyone, each user would see the shared account's agenda
    attributed to themselves — the same events twice, under two names.
    Better an incomplete tuple, which the caller skips and logs."""
    got = creds_for("bob", {}, {}, ENV, "family")
    assert got == ("", "", "")
    assert not all(got)


def test_la_connessione_caldav_batte_quella_nextcloud_campo_per_campo():
    """The steps overlap per field, not as a block: an explicit CalDAV URL with
    the Nextcloud credentials is a legitimate configuration."""
    cfg = {"url": "https://altro.example.org/dav/"}
    nc = {"url": "https://nc.example.org", "user": "bob", "password": "sua-nc"}
    assert creds_for("bob", cfg, nc, ENV, "family") == (
        "https://altro.example.org/dav", "bob", "sua-nc")


def test_il_proprietario_si_confronta_senza_badare_a_maiuscole_e_spazi():
    assert creds_for(" Family ", {}, {}, ENV, "family") == ENV


def test_dav_root_rispetta_un_percorso_esplicito_e_indovina_solo_nextcloud():
    assert dav_root("https://nc.example.org") == "https://nc.example.org/remote.php/dav"
    assert dav_root("https://nc.example.org/") == "https://nc.example.org/remote.php/dav"
    # A URL that already names /dav/ must not be guessed at: it is the form
    # needed by whoever is not on Nextcloud, and tacking /remote.php/dav onto it
    # would give a 404.
    assert dav_root("https://cal.example.org/dav/") == "https://cal.example.org/dav"


# ── "has a calendar?" is a different question from "with which credentials?" ─

def test_ha_un_calendario_solo_chi_lo_ha_collegato_piu_l_utente_storico():
    assert has_calendar("family", {}, "family") is True      # the fallback, always
    assert has_calendar("bob", {"url": "x"}, "family") is True
    assert has_calendar("bob", {}, "family") is False


def test_le_credenziali_nextcloud_da_sole_non_fanno_un_calendario():
    """Synthetic configuration, but it is the silent case that matters.

    The registry has no `caldav` row; `alice` however has a `nextcloud`
    connection with URL, user and password identical to the compose's
    NEXTCLOUD_*. Deducing the calendar from the credentials alone would
    attribute to her the agenda the ingest indexes as `family` — all the
    `source='calendar'` chunks — and /v1/ask would show it as hers, without
    `[shared]`, while the documents layer shows it as shared. Same appointment,
    two owners, no error anywhere.
    """
    nc_uguale_all_ambiente = {"url": ENV[0], "user": ENV[1], "password": ENV[2]}
    assert has_calendar("alice", {}, "family") is False
    # and if one day she really links her own calendar leaving the URL empty,
    # then yes: the `caldav` connection exists, Nextcloud fills the fields, and
    # it is the configuration the field's help suggests.
    assert has_calendar("alice", {"user": "alice"}, "family") is True
    assert creds_for("alice", {"user": "alice"}, nc_uguale_all_ambiente,
                     ENV, "family") == (ENV[0], "alice", ENV[2])


# ── Collections are enumerated by href, not by display name ──────────────────
#
# The response below (invented names) reproduces the shape of a real response:
# many collections, not all with a display name, and TWO whose hrefs are
# encoded twice because the collection's name already contains percent
# sequences. It is the case that made two calendars vanish.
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
    """THE test of this function, and the only way to see the defect.

    `%2528` is a `%28` that was itself encoded: the collection's name really
    contains the sequence `%28`. Whoever rebuilds the URL from the display name
    — i.e. `python-caldav`, i.e. what /v1/calendar/* did until 2026-09-03 —
    decodes it once too many and asks for `...%2B%28Google%2B...`, which on
    SabreDAV is **404**. Measured on ten real calendars: eight answered, the
    two Google Calendar imports did not.

    Any "normalisation" of the href — re-quoting, decoding, recomposing —
    reopens exactly this hole. That is why the comparison is character by
    character and not semantic.
    """
    hrefs = [h for h, _n, _c in parse_collections(PROPFIND_REALE, HOME)]
    assert ("/remote.php/dav/calendars/admin/"
            "Public%2bholidays%2b%2528Google%2bCalendar%2bimport%2529/") in hrefs
    assert ("/remote.php/dav/calendars/admin/"
            "mario.rossi%2540example.org%2b%2528Google%2bCalendar%2bimport%2529/") in hrefs


def test_ci_sono_tutte_le_collezioni_e_la_home_non_e_una_di_loro():
    """The count is the defence against the silent failure: a filter that is too
    narrow raises nothing, it returns fewer calendars — and an incomplete agenda
    reads as an empty agenda, not as an error."""
    rows = parse_collections(PROPFIND_REALE, HOME)
    assert len(rows) == 4
    assert all(r[0].rstrip("/") != "/remote.php/dav/calendars/admin" for r in rows)


def test_le_collezioni_senza_nome_tornano_col_nome_vuoto():
    """inbox/outbox/trashbin have no display name. The parser does not discard
    them: mem0-api excludes them (they can be neither shown nor selected by
    name), the ingest keeps them because that is what it has always done. The
    decision belongs to the caller, and must be seen in the caller."""
    per_href = {h: n for h, n, _c in parse_collections(PROPFIND_REALE, HOME)}
    assert per_href["/remote.php/dav/calendars/admin/inbox/"] == ""
    assert sum(1 for n in per_href.values() if n) == 3


def test_il_displayname_autochiuso_non_ruba_il_nome_di_un_altro_elemento():
    """`<d:displayname/>` is a valid and frequent tag (it shows up in every 404
    propstat). An unanchored search would continue to the FIRST useful closing
    tag, which may be in another property or another response: the nameless
    collection would receive a wrong one, with nothing failing."""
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
    """`d:` is Nextcloud's choice, not a rule: `D:` and no prefix are equally
    valid XML. A parser tied to `d:` would return zero collections against
    another server — again, with no errors."""
    xml = ('<D:multistatus xmlns:D="DAV:"><D:response><D:href>/c/uno/</D:href>'
           '<D:propstat><D:prop><D:displayname>Uno</D:displayname></D:prop></D:propstat>'
           '</D:response></D:multistatus>')
    assert parse_collections(xml, "/c/") == [("/c/uno/", "Uno", "")]


def test_il_nome_arriva_deescapizzato():
    """The display name travels inside XML: an `&` is `&amp;`. Without unescape
    it would end up as is in the dashboard's select and in the name comparison
    that picks the calendar to write to."""
    xml = ('<d:multistatus xmlns:d="DAV:"><d:response><d:href>/c/x/</d:href>'
           '<d:propstat><d:prop><d:displayname>Casa &amp; Lavoro</d:displayname>'
           '</d:prop></d:propstat></d:response></d:multistatus>')
    assert parse_collections(xml, "/c/")[0][1] == "Casa & Lavoro"


def test_gli_href_del_server_non_devono_somigliare_alla_home_indovinata():
    """We GUESS the home from the connection URL; the hrefs are declared by the
    server. The principal's DAV name may not be the user one authenticates as,
    and behind a proxy the prefix changes. A parser that required the href to be
    a prefix of the home would return zero collections: an empty calendar, no
    error. It is the case that two users on two different Nextclouds already
    reproduce in the ingest's suite."""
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
    # The slash is put back BEFORE the comparison: a cleaned `https://host/dav/`
    # no longer contains `/dav/` and would be extended to `/dav/remote.php/dav/...`.
    assert collections_home("https://cal.example.org/dav/", "chi") == (
        "https://cal.example.org/dav/", "https://cal.example.org")


def test_collection_url_lascia_stare_gli_href_gia_assoluti():
    assert collection_url("/c/uno/", "https://nc.example.org") == "https://nc.example.org/c/uno/"
    assert collection_url("https://altro.example.org/c/", "https://nc.example.org") == \
        "https://altro.example.org/c/"
    # and above all it does NOT re-quote anything: see the first test of this block.
    assert collection_url("/c/a%2528b%2529/", "https://x.example") == \
        "https://x.example/c/a%2528b%2529/"
