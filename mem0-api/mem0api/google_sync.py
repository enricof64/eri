# SPDX-License-Identifier: AGPL-3.0-only
"""The mirror engine: Google -> the person's own Nextcloud, one-way and read-only.

One call = one calendar (`run_one`). Stateless between calls: everything it needs is in the
store, so a crash at any point is resumed by the next call (the sync token is saved only
after the events are stored, and a pushed resource is skipped when its hash is unchanged).

Mirror semantics: Google is the source. Nextcloud edits inside a mirrored calendar are
reverted by the reconcile pass; strangers in it are deleted; the calendar is only ever one
WE created (`google-<account>-<hash>`), and every other calendar of the person is untouchable.
Errors are isolated per calendar and reported as stable codes, never as Google's text.
"""
import asyncio
import hashlib
import logging
import time
from typing import Any, Awaitable, Callable, Dict, List
from urllib.parse import quote

from . import google_api as gapi
from . import google_ics as gics
from .google_dav import Dav, DavError

log = logging.getLogger("mem0api.google.sync")

INTERVAL_S = 900
RECONCILE_EVERY_S = 6 * 3600
LEASE_S = 600
MAX_BACKOFF_S = 3600
MIRROR_PREFIX = "Google – "


class NoNextcloud(Exception):
    """The person has no Nextcloud/CalDAV connection to mirror into."""


class SharedNextcloud(Exception):
    """Their connection is the household's shared account: events written there would be
    indexed under the shared scope and become visible to everybody."""


def slug_for(account_id: str, gcal_id: str) -> str:
    return f"google-{account_id}-{hashlib.sha256(gcal_id.encode()).hexdigest()[:8]}"


def display_name(row: Dict[str, Any]) -> str:
    n = (row.get("nc_name") or row.get("summary") or "calendar").strip()
    if n.startswith(MIRROR_PREFIX.strip()):
        n = n[len(MIRROR_PREFIX.strip()):].lstrip(" -–—")
    return MIRROR_PREFIX + (n or "calendar")[:80]


def backoff(fail_count: int) -> int:
    return min(MAX_BACKOFF_S, 120 * (2 ** min(fail_count, 5)))


class Engine:
    """`store` has the google_store signatures; `dav_for(user)` -> Dav (or raises NoNextcloud);
    `refresh_for(account)` -> the account's refresh token in clear; `notify(user, text)`."""

    def __init__(self, store, dav_for: Callable[[str], Awaitable[Dav]], refresh_for: Callable[[Dict[str, Any]], str],
                 notify: Callable[[str, str, str], Awaitable[None]], now: Callable[[], float] = time.time,
                 threaded: bool = False):
        self.s, self.dav_for, self.refresh_for, self.notify, self.now = store, dav_for, refresh_for, notify, now
        self.threaded = threaded

    async def _db(self, name: str, *a, **kw):
        """Blocking SQL runs off the event loop in production (`threaded`), inline in tests."""
        fn = getattr(self.s, name)
        return await asyncio.to_thread(fn, *a, **kw) if self.threaded else fn(*a, **kw)

    # ── one calendar ─────────────────────────────────────────────────────────

    async def run_one(self, row: Dict[str, Any]) -> str:
        """Returns a short outcome ('ok', 'removed', or the error code) for logs and tests."""
        fails = int(row.get("fail_count") or 0)
        try:
            if row["removing"]:
                return await self._remove(row)
            acc = await self._db("account", row["user_id"], row["account_id"])
            if not acc or acc["needs_reauth"]:
                await self._db("finish_calendar", row, error="google.needs_reauth", delay_s=MAX_BACKOFF_S)
                return "google.needs_reauth"
            return await self._sync(row, acc)
        except gapi.NeedsReauth as e:
            first = await self._db("set_reauth", row["user_id"], row["account_id"], e.reason)
            await self._db("finish_calendar", row, error="google.needs_reauth", delay_s=MAX_BACKOFF_S)
            if first:
                await self._tell_reauth(row["user_id"], row["account_id"])
            return "google.needs_reauth"
        except gapi.RateLimited as e:
            await self._db("finish_calendar", row, error="google.rate_limited", delay_s=int(max(60, e.retry_after)))
            return "google.rate_limited"
        except NoNextcloud:
            await self._db("finish_calendar", row, error="nextcloud.not_linked", delay_s=MAX_BACKOFF_S)
            return "nextcloud.not_linked"
        except SharedNextcloud:
            await self._db("finish_calendar", row, error="nextcloud.shared_account", delay_s=MAX_BACKOFF_S)
            return "nextcloud.shared_account"
        except gapi.GoogleError as e:
            await self._db("finish_calendar", row, error=e.code, delay_s=backoff(fails))
            return e.code
        except DavError as e:
            await self._db("finish_calendar", row, error=e.code, delay_s=backoff(fails))
            return e.code
        except Exception as e:                                   # the loop must survive anything
            log.error("google sync: unexpected %s", type(e).__name__)
            await self._db("finish_calendar", row, error="internal", delay_s=backoff(fails))
            return "internal"

    async def _tell_reauth(self, user_id: str, account_id: str) -> None:
        try:
            await self.notify(user_id, "Google needs to be reconnected",
                              "A Google account can no longer be read, so what ERI uses it for (calendars, mail) stopped. "
                              "Open Settings > Connected modules > Google and tap Reconnect.")
            await self._db("mark_notified", account_id)
        except Exception as e:                                   # a failed push must not hide the state
            log.warning("google sync: notification failed (%s)", type(e).__name__)

    # ── removal ──────────────────────────────────────────────────────────────

    async def _remove(self, row: Dict[str, Any]) -> str:
        """«Disconnect and remove the mirrored calendars»: delete the calendar WE created."""
        if row["nc_href"]:
            dav = await self.dav_for(row["user_id"])
            try:
                await dav.delete(row["nc_href"])
            finally:
                await dav.aclose()
        await self._db("delete_calendar_rows", row)
        return "removed"

    # ── sync ─────────────────────────────────────────────────────────────────

    async def _sync(self, row: Dict[str, Any], acc: Dict[str, Any]) -> str:
        if row.get("sync_mode") == "twoway":
            from .google_twoway import run_pair                 # late: it imports nothing from here
            return await run_pair(self, row, acc)
        uid, aid, gid = row["user_id"], row["account_id"], row["gcal_id"]
        refresh = self.refresh_for(acc)
        if not refresh:
            raise gapi.NeedsReauth("unreadable_token")
        dav = await self.dav_for(uid)
        try:
            slug, created, name = await self._ensure_calendar(row, dav)
            if created:
                await self._db("delete_pushed", aid, gid)                    # a (re)created calendar is empty
            dirty, token, full = await self._pull(row, refresh)
            if created or full:
                dirty |= await self._db("all_series", aid, gid)
            failures, written = await self._push(row, dav, slug, dirty)
            reconcile = "keep"
            due = (row["last_reconcile"] is None or created or full or failures
                   or self.now() - _ts(row["last_reconcile"]) > RECONCILE_EVERY_S)
            if due:
                f2, w2 = await self._reconcile(row, dav, slug)
                failures, written = f2, written | w2        # the retry's outcome supersedes the first attempt
                reconcile = "now" if not failures else "clear"
            await self._refresh_etags(row, dav, slug, written)
            await self._db("finish_calendar", row, error=("dav.partial" if failures else ""), ok=not failures,
                                   delay_s=INTERVAL_S if not failures else backoff(int(row.get("fail_count") or 0)),
                                   sync_token=token, event_count=await self._db("count_series_events", aid, gid),
                                   reconcile=reconcile, applied_name=name)
            return "ok" if not failures else "dav.partial"
        finally:
            await dav.aclose()

    async def _ensure_calendar(self, row: Dict[str, Any], dav: Dav):
        """(slug, created_now, applied_name). Creates our calendar when missing (never adopts
        a calendar we have no record of creating: the slug carries our account id)."""
        slug = row["nc_href"] or slug_for(row["account_id"], row["gcal_id"])
        name = display_name(row)
        created = False
        if not await dav.exists(slug):
            await dav.create(slug, name)
            created = True
        elif row["nc_applied"] != name:
            await dav.rename(slug, name)
        if row["nc_href"] != slug:
            await self._db("set_nc_slug", row, slug)
        return slug, created, name

    async def _pull(self, row: Dict[str, Any], refresh: str):
        """(dirty series, new sync token, was a full sync). Everything is held until the
        end: the token is returned only once all pages were read."""
        aid, gid = row["account_id"], row["gcal_id"]
        token, full = row["sync_token"] or "", not row["sync_token"]
        while True:
            items: List[Dict[str, Any]] = []
            params: Dict[str, Any] = {"maxResults": 2500, "showDeleted": "true", "singleEvents": "false"}
            if token:
                params["syncToken"] = token
            page, next_token = "", ""
            try:
                while True:
                    p = dict(params, **({"pageToken": page} if page else {}))
                    d = await gapi.api_get(aid, refresh, f"/calendars/{quote(gid, safe='')}/events", p)
                    items.extend(i for i in d.get("items") or [] if i.get("id"))
                    page = d.get("nextPageToken") or ""
                    if not page:
                        next_token = d.get("nextSyncToken") or ""
                        break
            except gapi.SyncTokenGone:
                if full:
                    raise
                token, full = "", True                              # 410: wipe and start again
                continue
            if not next_token:
                raise gapi.GoogleError("google.no_sync_token", "Google sent no sync token")
            dirty = await self._db("apply_events", aid, gid, items, full, gics.series_id_of)
            return dirty, next_token, full

    async def _push(self, row, dav: Dav, slug: str, series: set, force: bool = False):
        """Build and push the changed series: (how many could not be pushed, filenames written)."""
        aid, gid = row["account_id"], row["gcal_id"]
        pushed = await self._db("pushed_map", aid, gid)
        failures, written = 0, set()
        for sid in sorted(series):
            events = await self._db("series_events", aid, gid, sid)
            ics = gics.build_series(events) if events else None
            cur = pushed.get(sid)
            try:
                if ics is None:
                    if cur:
                        await dav.delete(slug, cur["filename"])
                        await self._db("delete_pushed", aid, gid, sid)
                    continue
                h = gics.digest(ics)
                if cur and cur["hash"] == h and not force:
                    continue
                fn = gics.filename_for(sid)
                await dav.put(slug, fn, ics)
                written.add(fn)
                await self._db("upsert_pushed", aid, gid, sid, fn, "", h)
            except DavError as e:
                if e.code == "dav.calendar_missing":
                    raise
                failures += 1
                log.warning("google sync: one event could not be written (%s)", e.code)
                if ics is not None:
                    await self._db("upsert_pushed", aid, gid, sid, gics.filename_for(sid), "", "")   # retried by reconcile
        return failures, written

    async def _reconcile(self, row, dav: Dav, slug: str):
        """Make Nextcloud equal to what we last pushed: delete strangers, re-push what is
        missing, edited (ETag changed) or failed. Only inside OUR calendar."""
        aid, gid = row["account_id"], row["gcal_id"]
        listing = await dav.etags(slug)
        pushed = await self._db("pushed_map", aid, gid)
        known = {p["filename"] for p in pushed.values()}
        for fn in sorted(set(listing) - known):
            await dav.delete(slug, fn)
        redo = {sid for sid, p in pushed.items()
                if p["filename"] not in listing or not p["hash"] or (p["etag"] and listing[p["filename"]] != p["etag"])}
        if not redo:
            return 0, set()
        for sid in redo:                                            # force a rewrite even if the hash matches
            p = pushed[sid]
            await self._db("upsert_pushed", aid, gid, sid, p["filename"], p["etag"], "")
        return await self._push(row, dav, slug, redo)

    async def _refresh_etags(self, row, dav: Dav, slug: str, written: set) -> None:
        """Nextcloud may not return an ETag on PUT and normalises the text: ask it once, and
        record ONLY the objects we just wrote (recording the rest would hide somebody's edit
        from the next reconcile)."""
        if not written:
            return
        listing = await dav.etags(slug)
        await self._db("set_etags", row["account_id"], row["gcal_id"], {f: listing[f] for f in written if f in listing})


def _ts(v) -> float:
    return v.timestamp() if hasattr(v, "timestamp") else float(v)


