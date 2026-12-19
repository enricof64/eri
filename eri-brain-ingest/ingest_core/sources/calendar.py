# SPDX-License-Identifier: MPL-2.0
"""Nextcloud Calendar (CalDAV) source."""

import json
import logging
import re
from datetime import datetime

import httpx

from brain_core import dav as _dav
from brain_core.connectors.caldav import collection_url, collections_home, parse_collections
from brain_core.connectors.caldav import creds_for as caldav_creds_for
from brain_core.scopes.labels import calendar_label
from ingest_core import config
from ingest_core.config import (
    CALDAV_DAYS_BACK,
    CALDAV_DAYS_FWD,
    CALDAV_FAMILY_CALENDARS,
    CALDAV_OWNER,
    MIN_DOC_CHARS,
    SHARED_SCOPE,
)
from ingest_core.files import delete_markdown, md_exists, write_markdown
from ingest_core.rag import (
    evict_if_owner_changed,
    is_known_unchanged,
    rag_delete_known_owners,
    rag_fetch_known,
    rag_ingest,
)
from ingest_core.scopes import cfg_int, connections
from ingest_core.state import load_state, save_state
from ingest_core.text import _md5, is_configured

log = logging.getLogger("ingest")

def _parse_ics_events(ics: str) -> list:
    """Minimal VEVENT extractor: SUMMARY/DTSTART/DTEND/LOCATION/DESCRIPTION.
    Handles RFC5545 line folding (continuation lines start with space/tab).

    RECURRENCE-ID and RRULE are needed by `ingest_calendar`: the first identifies the
    occurrence within the series (and hence the identity of the document), the second
    says the server did NOT expand the series and that DTSTART is the first
    occurrence of the series, not a real date."""
    lines, buf = [], ""
    for ln in ics.splitlines():
        if ln[:1] in (" ", "\t"):
            buf += ln[1:]
        else:
            if buf: lines.append(buf)
            buf = ln
    if buf: lines.append(buf)
    events, cur = [], None
    for ln in lines:
        if ln.startswith("BEGIN:VEVENT"): cur = {}
        elif ln.startswith("END:VEVENT"):
            if cur is not None: events.append(cur); cur = None
        elif cur is not None and ":" in ln:
            key, val = ln.split(":", 1)
            k = key.split(";", 1)[0].upper()
            if k in ("SUMMARY", "DTSTART", "DTEND", "LOCATION", "DESCRIPTION", "UID",
                     "RECURRENCE-ID", "RRULE"):
                cur[k] = val.strip().replace("\\,", ",").replace("\\n", " ")
    return events

def caldav_connections() -> list:
    """[(owner, cfg)] for the calendar, with the historical fallback always guaranteed.

    This is the case of an existing installation, and it is why this function exists
    instead of iterating `connections("caldav")` directly:

        GET /v1/internal/connections/caldav
        -> {"service":"caldav","scope":"per_user","users":{}}

    the registry is EMPTY, and the compose file contains neither CALDAV_DAYS_BACK nor
    CALDAV_DAYS_FORWARD — the only two keys the catalog maps to environment variables
    for this connector. So `_env_config("caldav")` is empty, `connections("caldav")`
    returns `[]`, and a per-user loop written the obvious way would silently switch off
    an ingest that works today: all the `calendar` documents of an existing installation
    are owned by `family`, none by the other users.

    The fallback entry for CALDAV_OWNER stays even when other users have configured
    their own calendar. Removing it would turn the first configuration saved from the UI
    into a mass deletion: the new user's pass would not see the `family` documents, which
    nobody would be refreshing any more. To disable the historical calendar, configure
    CALDAV_OWNER explicitly in the registry."""
    conns = list(connections("caldav"))
    if not any(owner == CALDAV_OWNER for owner, _ in conns):
        conns.append((CALDAV_OWNER, {}))
    return sorted(conns)

def caldav_creds(owner: str, cfg: dict) -> tuple:
    """(url, user, password) of `owner`'s calendar, in three tiers.

    The tiers are described in `brain_core.connectors.caldav.creds_for`, where the rule
    has lived since eri-brain-api started using it too for the calendar layer of /v1/ask.
    Two diverging copies amount to an ingest that writes one user's calendar and an
    answer that shows another's, with no error."""
    nc = dict(connections("nextcloud")).get(owner) or {}
    return caldav_creds_for(owner, cfg, nc, (config.NC_URL, config.NC_USER, config.NC_PASS), CALDAV_OWNER)

def caldav_home(url: str, user: str, flavor: str = "") -> tuple:
    """(collections home, origin used to resolve relative hrefs).

    The rule lives in `brain_core.connectors.caldav.collections_home` since eri-brain-api
    started using it too: since 2026-09-03 the /v1/calendar/* endpoints enumerate
    collections by href exactly as done here, and two diverging copies would give the
    ingest and the dashboard two different lists of calendars — with the gate green on
    both sides. See the docstring of `parse_collections` for why the href is the only way."""
    return collections_home(url, user, flavor)

async def ingest_calendar():
    """One pass per user who has connected their own calendar."""
    conns = caldav_connections()
    # If the shared scope has a calendar of its own, the allowlist does not apply:
    # the two passes would see each other as stale (see `calendar_label`).
    shared_has_own = any(o == SHARED_SCOPE for o, _ in conns)
    for owner, cfg in conns:
        url, user, pwd = caldav_creds(owner, cfg)
        if not is_configured(url, user, pwd):
            log.info(f"Calendar[{owner}]: non configurato, skip"); continue
        try:
            await _ingest_calendar_one(owner, cfg, url, user, pwd,
                                       shared_has_own=shared_has_own)
        except Exception as e:
            log.error(f"Calendar[{owner}] error: {e}")

async def _ingest_calendar_one(owner: str, cfg: dict, url: str, user: str, password: str,
                               shared_has_own: bool = False):
    """Embed calendar events (CalDAV) into RAG as time-anchored docs, so past and
    upcoming appointments surface in ask_brain.

    Recurrences are expanded by the SERVER, via `<C:expand>` inside
    `<C:calendar-data>` (RFC 4791 §9.6.5): the REPORT returns one VEVENT per
    occurrence, with the single occurrence's DTSTART, RECURRENCE-ID set and
    no RRULE. Without expand the server returns the MASTER event and its
    DTSTART is the FIRST occurrence of the series — for a birthday, the year of
    birth."""
    from datetime import timedelta
    days_back = cfg_int(cfg, "days_back", CALDAV_DAYS_BACK)
    days_fwd = cfg_int(cfg, "days_forward", CALDAV_DAYS_FWD)
    start = (datetime.now() - timedelta(days=days_back)).strftime("%Y%m%dT000000Z")
    end = (datetime.now() + timedelta(days=days_fwd)).strftime("%Y%m%dT000000Z")
    auth = (user, password)
    await _dav.aensure("caldav", url, user, password)   # RFC 6764; None = the legacy rule
    home, origin = caldav_home(url, user, str(cfg.get("flavor") or ""))   # `generic`: never guess Nextcloud's path
    # `only_user` is not a detail: `known` ends up in the stale computation
    # (`set(known) - live_ids`), and without the filter one user's pass would
    # declare the whole calendar of the others stale and delete it.
    known = await rag_fetch_known("calendar", only_user=owner)
    # Collections of the primary account in the CALDAV_FAMILY_CALENDARS allowlist
    # are indexed as SHARED_SCOPE. The shared scope without a calendar of its own has
    # no pass of its own, so its `calendar` documents are governed by this pass —
    # even with an EMPTY allowlist: that is how the 194 events that CALDAV_OWNER=family
    # had labelled `family` (audit 2026-10-11, finding 9) and a collection removed from
    # the allowlist go back to their owner.
    governs_shared = (owner == CALDAV_OWNER and not shared_has_own
                      and owner != SHARED_SCOPE)
    allow = CALDAV_FAMILY_CALENDARS if governs_shared else frozenset()
    if governs_shared:
        for _d, _owners in (await rag_fetch_known("calendar", only_user=SHARED_SCOPE)).items():
            known.setdefault(_d, {}).update(_owners)
    labelled: dict = {}   # doc_id -> label assigned in this run
    live_ids: set = set()
    n = 0
    completed = True
    state = load_state()
    propfind = ('<d:propfind xmlns:d="DAV:" xmlns:cal="urn:ietf:params:xml:ns:caldav" xmlns:cs="http://calendarserver.org/ns/">'
                '<d:prop><d:resourcetype/><d:displayname/><cs:getctag/></d:prop></d:propfind>')
    report = ('<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
              f'<d:prop><c:calendar-data><c:expand start="{start}" end="{end}"/>'
              '</c:calendar-data></d:prop>'
              '<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">'
              f'<c:time-range start="{start}" end="{end}"/>'
              '</c:comp-filter></c:comp-filter></c:filter></c:calendar-query>')
    try:
        async with httpx.AsyncClient(timeout=60, auth=auth) as c:
            pf = await c.request("PROPFIND", home, content=propfind,
                                 headers={"Depth": "1", "Content-Type": "application/xml"})
            if pf.status_code >= 400:
                log.warning(f"Calendar[{owner}] PROPFIND: HTTP {pf.status_code}"); return
            # collection hrefs that hold VEVENTs (skip the home itself).
            # The href is the ONLY key that resolves: rebuilding the URL from the display
            # name — what `python-caldav` does, and what eri-brain-api did until
            # 2026-09-03 — yields a 404 on a name with characters that need encoding.
            # See `parse_collections`. This is why the ingest always indexed the two
            # Google Calendar imports and /v1/calendar/* did not.
            cals = [(href, name, ctag) for href, name, ctag in parse_collections(pf.text, home)]
            for cal, cal_name, ctag in cals:
                # Whose collection this is: the account holder's, unless it is in the
                # family allowlist (primary account only).
                label = calendar_label(owner, cal, cal_name, primary_owner=CALDAV_OWNER,
                                       shared_scope=SHARED_SCOPE, allowlist=allow,
                                       shared_has_own=shared_has_own)
                # `:v2:` is deliberate. The CTag skip compares the state with the
                # REMOTE calendar: if the way WE read the calendar changes, the remote CTag
                # does not notice and the first cycle after the release would skip every
                # collection — recurrences would stay indexed at their first occurrence
                # forever. Changing the key forces one full scan, once.
                #
                # `{owner}` for the same reason, but horizontal: the CTag is a property of the
                # COLLECTION, not of the person. Two users on two different servers may very
                # well expose the same href `/remote.php/dav/calendars/admin/personal/` — with
                # a key without the owner they would overwrite each other's watermark and one
                # of the two would silently stop updating, because a skipped REPORT is not an
                # error. Adding the owner invalidates the old keys by itself, so the first
                # cycle after the release redoes one REPORT per collection (0.7 s, measured)
                # and re-embeds nothing: the content has not changed, `is_known_unchanged`
                # skips all documents.
                #
                state_key = f"calendar:ctag:v2:{owner}:{cal}"
                # The label enters the watermark: changing the allowlist does not change the
                # remote CTag, and without this the collection would be skipped and would keep
                # its previous owner.
                ctag_mark = ctag if label == owner else f"{ctag}|{label}"
                if ctag and state.get(state_key) == ctag_mark:
                    completed = False  # no full live-id set: never stale-delete from a partial scan
                    log.debug(f"Calendar[{owner}]: {cal} invariato (CTag), REPORT saltato")
                    continue
                # `cal_url` and not `url`: `url` is the parameter holding the configured
                # base, and reassigning it here made it vanish inside the loop.
                cal_url = collection_url(cal, origin)
                rp = await c.request("REPORT", cal_url, content=report,
                                     headers={"Depth": "1", "Content-Type": "application/xml"})
                if rp.status_code >= 400:
                    completed = False
                    log.warning(f"Calendar[{owner}] REPORT {cal_url}: HTTP {rp.status_code}")
                    continue
                if ctag:
                    state[state_key] = ctag_mark
                # calendar-data blocks contain raw ICS (may be XML-escaped)
                for block in re.findall(r"<[^>]*calendar-data[^>]*>(.*?)</[^>]*calendar-data>",
                                        rp.text, re.S | re.I):
                    ics = (block.replace("&#13;", "").replace("&#10;", "\n")
                                .replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&"))
                    for ev in _parse_ics_events(ics):
                        uid = ev.get("UID") or _md5(json.dumps(ev, sort_keys=True))
                        raw_day = (ev.get("DTSTART") or "")[:8]
                        day = (f"{raw_day[0:4]}-{raw_day[4:6]}-{raw_day[6:8]}"
                               if len(raw_day) == 8 and raw_day.isdigit() else "")
                        summary = ev.get("SUMMARY") or "(untitled event)"
                        if ev.get("RRULE"):
                            # The server ignored <C:expand>: that DTSTART is
                            # the first occurrence, not a date. Better to skip the event than to
                            # index "birthday: <year of birth>".
                            log.warning(f"Calendar[{owner}]: RRULE non espansa da {cal_url} "
                                        f"({summary[:40]!r}, DTSTART {raw_day}), evento saltato")
                            continue
                        # The UID is the SAME for all occurrences of a series: without the
                        # suffix, N occurrences would overwrite each other on a single doc_id and
                        # every cycle would rewrite its content. The suffix is the occurrence's
                        # date, which is deterministic: two consecutive cycles produce the same
                        # doc_ids, so `is_known_unchanged` skips and no duplicates are born.
                        occ = (ev.get("RECURRENCE-ID") or "")[:8]
                        doc_id = (f"calendar-{uid}-{occ}"
                                  if len(occ) == 8 and occ.isdigit() else f"calendar-{uid}")
                        parts = [f"Event: {summary}"]
                        if day: parts.append(f"Date: {day}")
                        if ev.get("LOCATION"): parts.append(f"Location: {ev['LOCATION']}")
                        if ev.get("DESCRIPTION"): parts.append(ev["DESCRIPTION"][:400])
                        content = "\n".join(parts)
                        if len(content) < MIN_DOC_CHARS: continue
                        live_ids.add(doc_id); h = _md5(content)
                        if doc_id in labelled and labelled[doc_id] != label:
                            # same UID in a shared collection and in a personal one:
                            # the first one seen wins, no ping-pong
                            continue
                        labelled[doc_id] = label
                        if is_known_unchanged(known, doc_id, h, label) and md_exists("calendar", summary, doc_id, label):
                            continue
                        await evict_if_owner_changed(known, doc_id, label, "calendar",
                                                     per_user_mirror=True)
                        write_markdown(content, "calendar", summary[:80], doc_id, h, user=label)
                        if await rag_ingest(content, "calendar", summary[:80], doc_id,
                                            file_type="text", content_hash=h, user=label, doc_date=day):
                            n += 1
        save_state(state)
        stale = set(known) - live_ids if completed else set()
        if not completed:
            log.warning(f"Calendar[{owner}]: scan incompleta, cancellazioni stale saltate")
        for doc_id in stale:
            # `known` is already filtered on `owner`, so the RAG deletion
            # only touches this user's copy; for the Markdown mirror the owner
            # must be passed by hand (see `delete_markdown`).
            owners_of_doc = list((known.get(doc_id) or {}))
            await rag_delete_known_owners(doc_id, "calendar", known)
            for prev in owners_of_doc or [owner]:
                delete_markdown("calendar", doc_id, user=prev)
        log.info(f"Calendar[{owner}]: {n} eventi nuovi/aggiornati "
                 f"(finestra -{days_back}g/+{days_fwd}g, {len(cals)} collezioni)")
    except Exception as e:
        log.error(f"Calendar[{owner}] error: {e}")
