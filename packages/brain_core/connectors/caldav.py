# SPDX-License-Identifier: MPL-2.0
"""CalDAV calendar — past and future appointments. Source name: `calendar`."""

import re
from html import unescape
from typing import Dict, List, Tuple
from urllib.parse import urlsplit

from .. import dav
from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field


def has_calendar(owner: str, cfg: Dict, fallback_owner: str) -> bool:
    """Whether `owner` has a calendar to query, before even looking at credentials.

    Same set as `caldav_connections()` in eri-brain-ingest: whoever saved a `caldav`
    connection, plus the historical user always, even with an empty registry.
    This is why the question "does it have a calendar?" is separate from "with
    which credentials?": the registry may have no `caldav` row at all while
    `alice` has a `nextcloud` connection with URL, user and password IDENTICAL
    to the compose's NEXTCLOUD_*. Deducing the calendar from the credentials
    alone would attribute to her the agenda that the ingest indexes as `family`
    — all the `source='calendar'` chunks — and /v1/ask would label as her own,
    without `[shared]`, what the documents layer shows as shared. Two owners
    for the same appointment, no error.

    The Nextcloud step of `creds_for` stays what it was: it fills the fields of
    a `caldav` connection left empty, which is what the URL field's help
    promises. It does not create a calendar for someone who has not linked one.
    """
    return bool(cfg) or (owner or "").strip().lower() == (fallback_owner or "").strip().lower()


def creds_for(owner: str, cfg: Dict, nextcloud_cfg: Dict,
              env: Tuple[str, str, str], fallback_owner: str) -> Tuple[str, str, str]:
    """(url, user, password) of `owner`'s calendar, in three steps.

    It lives in brain_core, and not twice in the services, because the two
    consumers must answer IDENTICALLY: eri-brain-ingest uses it to decide under
    which user to index the events, eri-brain-api to decide which agenda to read
    when that user asks /v1/ask a question. If they diverge, the ingest writes
    one person's calendar and the answer shows another's — no exception, no
    log, gate green. It is the silent case that PR #8 had declared and not
    closed.

    1. the user's `caldav` connection (registry first, environment behind);
    2. their `nextcloud` connection — which is what the URL field's help below
       promises, "on Nextcloud leave empty to reuse the Nextcloud credentials",
       read per user now that Nextcloud is per-account too;
    3. only for `fallback_owner` (CALDAV_OWNER), the environment credentials.

    The third step is restricted to the historical user on purpose. If it
    applied to everyone, a second user saving an empty connection would end up
    with the shared Nextcloud account's calendar indexed — and shown — under
    their own name: the same events twice, attributed to someone who does not
    have them. Better a skip that shows up in the logs.
    """
    cfg = cfg or {}
    nc = nextcloud_cfg or {}
    url = (cfg.get("url") or nc.get("url") or "").strip()
    user = (cfg.get("user") or nc.get("user") or "").strip()
    pwd = (cfg.get("password") or nc.get("password") or "").strip()
    if (owner or "").strip().lower() == (fallback_owner or "").strip().lower():
        env_url, env_user, env_pwd = env
        url, user, pwd = url or env_url, user or env_user, pwd or env_pwd
    return url.rstrip("/"), user, pwd


def dav_root(url: str, user: str = "", flavor: str = "") -> str:
    """DAV root from a connection URL.

    A URL that already contains `/dav/` is an explicit CalDAV path and is used
    as is; otherwise the Nextcloud form is assumed, the only one verified
    against a real server. Twin of `caldav_home` in the ingest, which derives
    the collections home from the same URL: here the root is needed, because
    python-caldav reaches the calendars from the principal.
    """
    u = (url or "").rstrip("/")
    # RFC 6764 discovery succeeded (`brain_core.dav.ensure`): the server declared
    # where the calendars are, so the URL the person wrote is NOT Nextcloud and
    # is not extended. Pure function: it reads only the cache, never the network.
    if user and dav.cached("caldav", url, user):
        return u
    if (flavor or "").strip().lower() == "generic":      # SPEC §989: not Nextcloud, so never its path
        return u
    # The trailing slash is put back BEFORE the comparison. Looking for `/dav/`
    # in an already cleaned URL is an edge case that fails silently: the most
    # obvious form a user pastes, `https://host/dav/`, becomes `https://host/dav`
    # and no longer contains `/dav/` — it would be treated as Nextcloud and
    # extended to `https://host/dav/remote.php/dav`, a 404. It is the defect
    # that `caldav_home` in the ingest still has, and the reason the test next
    # to this one exists.
    return u if "/dav/" in f"{u}/" else f"{u}/remote.php/dav"


def collections_home(url: str, user: str, flavor: str = "") -> Tuple[str, str]:
    """(calendar collections home, origin) from a connection URL.

    Twin of `dav_root`, which gives the root to hand to the client: here we need
    the collection to run PROPFIND Depth:1 on to obtain the collections. Same
    rule on an explicit `/dav/`, and the same trailing slash put back BEFORE the
    comparison.

    The origin comes back together with the home because the hrefs of a DAV
    response are absolute paths without scheme or host: both are needed to
    build a URL from them.
    """
    u = (url or "").rstrip("/")
    found = dav.cached("caldav", url, user)
    if found:      # discovery found the service: the home is the one the server declared
        sp = urlsplit(found.home)
        return found.home, f"{sp.scheme}://{sp.netloc}"
    generic = (flavor or "").strip().lower() == "generic"
    home = f"{u}/" if generic or "/dav/" in f"{u}/" else f"{u}/remote.php/dav/calendars/{user}/"
    sp = urlsplit(home)
    # A URL without a scheme has no origin: returning `://` would produce a
    # broken URL that the caller would use without noticing. Better the URL as
    # it is, which at least fails where it can be seen.
    return home, (f"{sp.scheme}://{sp.netloc}" if sp.scheme and sp.netloc else u)


# Namespace prefixes are NOT guaranteed: `d:` is Nextcloud's, but `D:` and no
# prefix at all are just as valid in XML. The expressions accept them all. The
# `(?![^>]*/>)` on displayname excludes the self-closed tag `<d:displayname/>` —
# without it, the search for the closing tag would continue into the rest of
# the response and attribute to a nameless collection the name of another
# element, failing silently instead of leaving the field empty.
_RESP_RE = re.compile(r"<(?:\w+:)?response[^>]*>(.*?)</(?:\w+:)?response>", re.S | re.I)
_HREF_RE = re.compile(r"<(?:\w+:)?href[^>]*>([^<]*)</(?:\w+:)?href>", re.I)
_NAME_RE = re.compile(r"<(?:\w+:)?displayname(?![^>]*/>)[^>]*>(.*?)</(?:\w+:)?displayname>",
                      re.S | re.I)
_CTAG_RE = re.compile(r"<(?:\w+:)?getctag[^>]*>([^<]*)</(?:\w+:)?getctag>", re.I)


def parse_collections(xml: str, home: str) -> List[Tuple[str, str, str]]:
    """[(href, name, ctag)] of the child collections of `home`, from the XML of
    a PROPFIND Depth:1.

    It exists because it is the ONLY verified way to reach all the collections.
    The obvious alternative — `python-caldav`, `client.principal().calendars()` —
    rebuilds each collection's URL from the DISPLAY NAME, and on a name that
    contains characters to encode it produces a URL the server does not
    resolve. Example (invented name, real shape):

        real href     .../admin/Feste%2bnazionali%2b%2528Google%2b...%2529/
        python-caldav .../admin/Feste%2Bnazionali%2B%28Google%2B...%29/

    `%2528` is a `%28` that was itself encoded: the collection's name really
    contains the sequence `%28`, and whoever rebuilds it from the display name
    decodes it once too many. Collections with names like that — typically
    Google Calendar imports — answer **404**; the others do not. By href they
    all work.

    The harm is not the 404: it is that whoever collects it puts it in a
    `calendar_errors` field nobody reads, and the endpoint answers 200 with the
    events of the surviving collections only. In the ingest window (-45/+400
    days) that is 22 events out of 186 vanishing without anything turning red.

    It does not filter by name: collections without a `displayname` (inbox,
    outbox, trashbin) come back with an empty name and the caller decides.
    eri-brain-api discards them because without a name they can be neither shown nor
    selected; the ingest keeps them because that is what it has always done and
    a REPORT on an empty collection costs about as much as one less error to
    explain (measured: inbox/outbox/trashbin answer 207 with zero events).
    """
    base = (urlsplit(home or "").path or (home or "")).rstrip("/")
    out: List[Tuple[str, str, str]] = []
    for resp in _RESP_RE.findall(xml or ""):
        href = next(iter(_HREF_RE.findall(resp)), "").strip()
        if not href:
            continue
        path = urlsplit(href).path or href
        # The only thing discarded is the home itself: a PROPFIND Depth:1 returns
        # it together with its children, so "is not the home" is enough to say
        # "is a collection". Additionally checking that the href is a PREFIX of
        # the home seems safer and is not: the server answers with ITS OWN paths,
        # which need not match the ones we guessed from the connection URL — the
        # principal's DAV name may differ from the user one authenticates as, and
        # behind a proxy the prefix changes. Such a check raises nothing: it just
        # returns zero collections, i.e. an empty calendar with no errors.
        if path.rstrip("/") == base:
            continue
        name = unescape(next(iter(_NAME_RE.findall(resp)), "")).strip()
        ctag = unescape(next(iter(_CTAG_RE.findall(resp)), "")).strip()
        out.append((href, name, ctag))
    return out


def collection_url(href: str, origin: str) -> str:
    """Absolute URL of a collection from the DAV response's href.

    The href must be used AS IS, without normalising it: its percent-encoding is
    exactly what tells an existing collection from a 404 (see
    `parse_collections`). Only scheme and host are added here when missing.
    """
    h = (href or "").strip()
    return h if h.startswith("http://") or h.startswith("https://") else f"{origin}{h}"


class CalDAV(Connector):
    key = "caldav"
    label = "Calendario (CalDAV)"
    icon = "▦"
    category = "eventi"
    scope = SCOPE_PER_USER
    summary = "Appuntamenti passati e futuri, ancorati nel tempo."
    docs = "https://docs.nextcloud.com/server/latest/user_manual/en/groupware/calendar.html"
    unlocks = "Your calendar in chat and on Today: read, add and move events."
    order = 70
    reuses = "nextcloud"

    fields = [
        # `required=False` and not True: the help below says to leave it empty,
        # and since 2026-09-03 the code really honours that (`caldav_creds` falls
        # back on the SAME user's Nextcloud connection). With `required=True` a
        # valid configuration showed up as "incomplete" in the UI — a required
        # field that the help tells people not to fill in.
        field("url", "URL CalDAV", "url",
              help="Su Nextcloud lascia vuoto per riusare le credenziali Nextcloud."),
        field("user", "Utente", "text"),
        field("password", "Password", "secret"),
        field("flavor", "Server type", "text", placeholder="",
              help="Empty = automatic. \"generic\" = any CalDAV server that is not Nextcloud: the address "
                   "is used as typed and Nextcloud's path is not guessed (tasks, the calendar index and the Google "
                   "mirror; the dashboard's own calendar endpoints still follow)."),
        field("days_back", "Giorni indietro", "int", default="45"),
        field("days_forward", "Giorni avanti", "int", default="400"),
    ]
    # The default is 400 and not 90 because, since the server expands
    # recurrences (7a010b1), a yearly recurrence enters the RAG only if one of
    # its occurrences falls in the window: with 90 days a March birthday would
    # vanish from June to December. It must stay aligned with CALDAV_DAYS_FORWARD
    # in eri-brain-ingest: since the ingest became per-user (2026-09-03) this field is
    # no longer decorative — the module reads it from `cfg`, so a 90 preset by
    # the UI would really shorten the window. Only the two windows have a
    # historical variable: url/user/password were reused from Nextcloud and had
    # no env of their own.
    env = {"days_back": "CALDAV_DAYS_BACK", "days_forward": "CALDAV_DAYS_FORWARD"}
    source = "calendar"
    consumers = ["eri-brain-api", "eri-brain-ingest"]
    ingest_sources = (
        ("calendar", "ingest_core.sources.calendar:ingest_calendar", 120),
    )

    # TODO(migration): port `ingest_calendar` here. `list()` = REPORT
    # calendar-query over the window [today-days_back, today+days_forward], with
    # the ETag as the version; `fetch()` = VEVENT parsing.
    def problems(self, cfg: dict) -> list:
        f = str((cfg or {}).get("flavor") or "").strip().lower()
        return ["Server type: empty, nextcloud or generic"] if f and f not in ("auto", "nextcloud", "generic") else []

    async def list(self, conn: Connection) -> list:
        raise NotImplementedError("caldav.list: vedi ingest_calendar in eri-brain-ingest/ingest.py")

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        raise NotImplementedError("caldav.fetch: vedi ingest_calendar in eri-brain-ingest/ingest.py")
