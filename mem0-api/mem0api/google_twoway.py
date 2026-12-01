# SPDX-License-Identifier: AGPL-3.0-only
"""Two-way sync of ONE pair: a Google calendar <-> the Nextcloud calendar the mirror created
(SPEC §310, second version).

What makes this safe where a generic tool (vdirsyncer) was not:

* IDENTITY MAP (`brain_google_links`): Google event series <-> Nextcloud object, with the
  canonical form both sides agreed on last (`base`). The same event is never created twice
  (UID match, deterministic Google ids for events born in Nextcloud, `If-None-Match`/409).
* CHANGE = SEMANTIC DIFFERENCE (google_canon): Nextcloud re-serialising an ICS is not a change,
  so nothing is written to Google unless a meaningful field differs from `base`. Our own writes
  are recognised on the way back for the same reason (their canonical form IS the new base).
* RIGHTS: Google events the person cannot edit (invitations, other organisers, read-only
  calendars) are mirrored one-way; a Nextcloud edit on them is reverted from Google.
* NO SILENT MASS DELETION, NO SILENT FIRST RUN: dry run first, a delete cap per run.
* ISOLATION: one event failing never stops the others; rate limits stop the batch and reschedule.

Nothing here logs or stores event text outside the cache tables the mirror already had: the
counters, plan and conflict log hold counts, kinds and ids.
"""
import logging
import os
import time
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from . import google_api as gapi
from . import google_canon as C
from . import google_ics as gics
from .google_dav import DavError

log = logging.getLogger("mem0api.google.twoway")

SKEW_S = 120            # timestamps closer than this are not trusted: Google wins
MASS_MIN = 10           # a run may always delete this many ...
MASS_FRACTION = 0.2     # ... or this share of the calendar, whichever is larger
FLIP_LIMIT = 4          # consecutive direction changes of one event before it is quarantined
COUNTERS: Counter = Counter()


def write_globally_enabled() -> bool:
    """Global kill switch: `GOOGLE_WRITE=0` and nothing is ever written to Google."""
    return os.getenv("GOOGLE_WRITE", "1").strip() != "0"


def write_state(feats: Dict[str, str], row: Dict[str, Any]) -> Tuple[bool, str]:
    """(may we write to Google for this pair, why not). Re-checked on EVERY run, so switching
    the account feature off, a global kill, a scope downgrade or a read-only role take effect at once."""
    if not write_globally_enabled():
        return False, "kill_switch"
    if "calendar_twoway" not in feats:
        return False, "not_allowed"
    if gapi.CAL_FULL not in set((feats.get("calendar_twoway") or "").split()):
        return False, "scope_missing"
    if not row.get("write_enabled"):
        return False, "pair_readonly"
    if row.get("cal_role") not in C.EDITABLE_ROLES:
        return False, "calendar_readonly"
    return True, ""


def _clean(base: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in base.items() if k != "_extra"}


def max_deletes(links: int) -> int:
    return max(MASS_MIN, int(MASS_FRACTION * links))


class _Skip(Exception):
    """One event cannot be handled now: counted, retried by the next run, never fatal."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ── the run ──────────────────────────────────────────────────────────────────

async def run_pair(eng, row: Dict[str, Any], acc: Dict[str, Any]) -> str:
    from .google_sync import INTERVAL_S, backoff           # late: google_sync imports this module
    uid, aid, gid = row["user_id"], row["account_id"], row["gcal_id"]
    refresh = eng.refresh_for(acc)
    if not refresh:
        raise gapi.NeedsReauth("unreadable_token")
    feats = await eng._db("feature_scopes", aid)
    can_write, why = write_state(feats, row)
    dav = await eng.dav_for(uid)
    try:
        slug, created, name = await eng._ensure_calendar(row, dav)
        if created:                                          # an empty calendar: the old map is void
            await eng._db("delete_link", aid, gid)
            await eng._db("delete_pushed", aid, gid)
        _d, token, _full = await eng._pull(row, refresh)
        cal_tz = row.get("cal_tz") or ""
        if not cal_tz and can_write:
            try:
                cal_tz = await gapi.calendar_tz(aid, refresh, gid)
            except gapi.GoogleError:
                cal_tz = ""
        pair = Pair(eng, row, refresh, dav, slug, cal_tz, can_write, why, eng.now())
        await pair.load()
        ops = pair.plan()
        counts = pair.counts(ops)
        dry = bool(row.get("dry_run"))
        cap = max_deletes(len(pair.links))
        deletes = counts.get("delete_n", 0) + counts.get("delete_g", 0)
        wipe = deletes > 0 and deletes >= len(pair.links) > 1          # every known event at once: never silent
        # «Apply» approves the deletions the person SAW, not whatever the calendar looks like by now
        approved = bool(row.get("approve_once")) and deletes <= int((row.get("last_plan") or {}).get("approved_deletes") or 0)
        review = (deletes > cap or wipe) and not approved
        plan_doc = dict(counts, links=len(pair.links), cap=cap, write=("on" if can_write else why),
                        pending=pair.pending, not_editable=pair.reverted, unsupported=pair.unsupported)
        if dry:
            await eng._db("set_pair", row, last_plan=plan_doc, review_state="needs_review" if review else "")
            COUNTERS["runs.dry"] += 1
            await _finish(eng, row, token, pair, "", ok=True, delay=INTERVAL_S, name=name)
            return "ok"
        if review:
            await eng._db("set_pair", row, last_plan=plan_doc, review_state="needs_review", approve_once=False)
            COUNTERS["paused.review"] += 1
            if row.get("review_state") != "needs_review":
                await _tell_review(eng, uid, deletes)
            await _finish(eng, row, token, pair, "", ok=True, delay=INTERVAL_S, name=name)
            return "needs_review"
        errors = await pair.execute(ops)
        stats = dict(plan_doc, errors=errors)
        await eng._db("set_pair", row, last_plan=plan_doc, last_stats=dict(stats, at=int(eng.now())),
                      review_state="", approve_once=False)
        await _finish(eng, row, token, pair, "sync.partial" if errors else "", ok=not errors,
                      delay=INTERVAL_S if not errors else backoff(int(row.get("fail_count") or 0)), name=name)
        return "sync.partial" if errors else "ok"
    finally:
        await dav.aclose()


async def _finish(eng, row, token, pair, error: str, ok: bool, delay: int, name: str) -> None:
    await eng._db("finish_calendar", row, error=error, ok=ok, delay_s=delay, sync_token=token,
                  event_count=len(pair.gs), reconcile="keep", applied_name=name)


async def _tell_review(eng, user_id: str, n: int) -> None:
    try:
        await eng.notify(user_id, "A Google calendar sync is waiting for you",
                         f"A sync would have deleted {n} events, so it was paused and nothing was changed. "
                         "Open Settings > Connected modules > Google to review it.")
    except Exception as e:                                   # the paused state is already on the card
        log.warning("google two-way: notification failed (%s)", type(e).__name__)


# ── planning ─────────────────────────────────────────────────────────────────

class Pair:
    def __init__(self, eng, row, refresh, dav, slug, cal_tz, can_write, why, now):
        self.eng, self.row, self.refresh, self.dav, self.slug = eng, row, refresh, dav, slug
        self.aid, self.gid, self.uid = row["account_id"], row["gcal_id"], row["user_id"]
        self.role = row.get("cal_role") or ""
        self.cal_tz, self.can_write, self.why, self.now = cal_tz, can_write, why, now
        self.links: Dict[str, Dict[str, Any]] = {}
        self.gs: Dict[str, Dict[str, Any]] = {}          # series id -> Google view
        self.ncs: Dict[str, Dict[str, Any]] = {}         # filename -> Nextcloud view
        self.unreadable: set = set()
        self.pending = self.reverted = 0
        self.conflicts: List[Tuple[str, str]] = []
        self.unsupported = 0

    # -- loading --
    async def load(self) -> None:
        eng = self.eng
        self.links = await eng._db("links_of", self.aid, self.gid)
        events = await eng._db("events_by_series", self.aid, self.gid)
        for sid, evs in events.items():
            r = C.google_series(evs)
            if r is None:
                continue
            canon, extra = r
            if canon.get("orphan"):
                self.unsupported += 1
                continue
            master = next((e for e in evs if not e.get("recurringEventId")), evs[0])
            edit, delete = C.google_rights(evs, self.role)
            self.gs[sid] = {"canon": canon, "extra": extra, "events": evs, "master": master, "edit": edit,
                            "delete": delete, "uid": str(master.get("iCalUID") or f"{master['id']}@google.com"),
                            "updated": max(gics._stamp(e).timestamp() for e in evs)}
        listing = await self.dav.listing(self.slug)
        by_fn = {l["filename"]: l for l in self.links.values()}
        for fn, (etag, lm) in listing.items():
            link = by_fn.get(fn)
            if link and link["nc_etag"] and link["nc_etag"] == etag:
                self.ncs[fn] = {"unchanged": True, "etag": etag, "lm": lm, "uid": link["uid"]}
                continue
            try:
                text, et = await self.dav.get(self.slug, fn)
            except DavError as e:
                if e.code != "dav.not_found":
                    self.unreadable.add(fn)
                continue
            parsed = C.nc_series(text)
            if parsed is None:
                self.unreadable.add(fn)                  # not an event we understand: left alone
                continue
            nuid, canon = parsed
            if canon.get("orphan"):
                self.unsupported += 1
                self.unreadable.add(fn)
                continue
            self.ncs[fn] = {"uid": nuid, "canon": canon, "etag": et or etag, "lm": lm}
        self.listing_names = set(listing)

    # -- deciding --
    def plan(self) -> List[Dict[str, Any]]:
        ops: List[Dict[str, Any]] = []
        used_fn = {l["filename"] for l in self.links.values()}
        sid_of_uid = {g["uid"]: sid for sid, g in self.gs.items()}
        fresh: Dict[str, Tuple[str, str]] = {}           # series id -> (filename, nc view) of unlinked objects
        for fn, n in self.ncs.items():
            if fn in used_fn:
                continue
            u = n["uid"]
            sid = sid_of_uid.get(u) or (C.new_google_id(u) if C.new_google_id(u) in self.gs else "")
            key = sid or "nc:" + fn
            if sid and (sid in self.links or sid in fresh):
                self.unsupported += 1                    # a second copy of an event: never duplicated
                continue
            fresh[key] = (fn, n)
        for sid in sorted(set(self.links) | set(self.gs) | set(fresh)):
            link = self.links.get(sid)
            if link:
                fn = link["filename"]
                n = self.ncs.get(fn)
                if fn in self.unreadable:
                    continue
            else:
                fn, n = fresh.get(sid, (None, None))
            ops += self._decide(sid, link, self.gs.get(sid), fn, n)
        return ops

    def _decide(self, sid, link, g, fn, n) -> List[Dict[str, Any]]:
        def op(kind, **kw):
            return [dict(k=kind, sid=sid, fn=fn, link=link, g=g, n=n, **kw)]
        if link and link["quarantined"]:
            moved = (g is not None and str(g["master"].get("etag") or "") != link["g_etag"]) or \
                    (n is not None and n["etag"] != link["nc_etag"])
            if not moved:                                        # nothing changed since: stay out of it
                self.pending += 1
                return []
            link = dict(link, quarantined=False, flip_count=0, fail_count=0)     # edited again: one more try
        if link and not link["base_hash"]:                       # a refused create: no Google event to compare with
            link = None
        bh = link["base_hash"] if link else None
        base = _clean(link["base"]) if link else {}
        gh = C.digest(g["canon"]) if g else None
        if n is None:
            nh, ncanon = None, None
        elif n.get("unchanged"):
            nh, ncanon = bh, base
        else:
            ncanon = n["canon"]
            nh = C.digest(ncanon)
        can_write = self.can_write
        # ── no link yet
        if not link:
            if g and n:                                          # same event on both sides: adopt it
                if gh == nh:
                    return op("adopt")
                # No known base: never write Google from a guess (a one-way mirror object differs by
                # its footer, for one). Google is the truth, Nextcloud is rewritten once.
                self.conflicts.append((sid, "adopt_google_won"))
                return op("update_n", reason="adopt")
            if g:
                return op("create_n")
            if n:                                                # born in Nextcloud
                if not can_write:
                    self.pending += 1
                    return []
                return op("create_g")
            return []
        # ── linked
        if not g and not n:
            return op("forget")
        if not g:                                                # deleted in Google
            if nh != bh:
                self.conflicts.append((sid, "delete_vs_edit"))
            return op("delete_n")
        if not n:                                                # deleted in Nextcloud
            if gh != bh:
                self.conflicts.append((sid, "delete_vs_edit"))
                return op("create_n", remirror=True)
            if can_write and g["delete"]:
                return op("delete_g")
            if not g["delete"]:
                self.conflicts.append((sid, "delete_reverted"))
                return op("create_n", remirror=True)
            self.pending += 1                                    # may delete, but writes are off
            return []
        g_changed, n_changed = gh != bh, nh != bh
        x_changed = g["extra"] != link["base"].get("_extra")
        if not g_changed and not n_changed:
            if x_changed:
                return op("update_n", reason="extra")
            stale = not n.get("unchanged") and n["etag"] != link["nc_etag"]    # re-serialised, same event
            if link["flip_count"] or link["fail_count"] or stale or link is not self.links[sid]:
                return op("calm")
            return []
        if g_changed and not n_changed:
            return op("update_n")
        if n_changed and not g_changed:
            if not g["edit"]:
                self.conflicts.append((sid, "not_editable"))
                self.reverted += 1
                return op("update_n", reason="revert")
            if not can_write:
                self.pending += 1
                return []
            return op("update_g", keys=C.changed_keys(base, ncanon))
        if gh == nh:
            return op("rebase")
        return self._conflict(sid, link, g, n, fn, base, gh, nh)

    def _conflict(self, sid, link, g, n, fn, base, gh, nh) -> List[Dict[str, Any]]:
        def op(kind, **kw):
            return [dict(k=kind, sid=sid, fn=fn, link=link, g=g, n=n, **kw)]
        ncanon = n["canon"] if "canon" in n else _clean((link or {}).get("base", {}))
        if not g["edit"]:
            self.conflicts.append((sid, "not_editable"))
            self.reverted += 1
            return op("update_n", reason="revert")
        if not self.can_write:
            self.pending += 1
            return []
        merged = C.merge3(base, g["canon"], ncanon) if base else None
        if merged is not None:
            keys = C.changed_keys(g["canon"], merged)       # what Nextcloud added on top of Google
            return op("update_g", keys=keys, rewrite_n=True)
        gt, nt = g["updated"], float(n.get("lm") or 0.0)
        if abs(gt - nt) <= SKEW_S or gt > nt:
            self.conflicts.append((sid, "conflict_google_won"))
            return op("update_n", reason="conflict")
        self.conflicts.append((sid, "conflict_nc_won"))
        return op("update_g", keys=C.changed_keys(g["canon"], ncanon), rewrite_n=False)

    @staticmethod
    def counts(ops: List[Dict[str, Any]]) -> Dict[str, int]:
        c = Counter(o["k"] for o in ops if o["k"] not in ("calm", "forget", "adopt", "rebase"))
        out = {k: c.get(k, 0) for k in ("create_g", "update_g", "delete_g", "create_n", "update_n", "delete_n")}
        out["conflicts"] = sum(1 for o in ops if o.get("reason") == "conflict" or o.get("rewrite_n"))
        return out

    # -- doing --
    async def execute(self, ops: List[Dict[str, Any]]) -> int:
        eng, errors = self.eng, 0
        written: set = set()
        for o in ops:
            try:
                fn = await getattr(self, "_do_" + o["k"])(o)
                if fn:
                    written.add(fn)
                COUNTERS["ops." + o["k"]] += 1
            except (gapi.NeedsReauth, gapi.RateLimited):
                raise
            except gapi.ScopeMissing:
                await eng._db("disable_twoway", self.uid, self.aid)      # off, and every pair behind a new preview
                raise
            except (gapi.NotEditable, gapi.GoogleError) as e:
                try:
                    handled = await self._refused(o, e)
                except (gapi.NeedsReauth, gapi.RateLimited):
                    raise
                except Exception as e2:                          # the revert itself failed: one more skipped event
                    handled, e = False, e2
                if handled:
                    COUNTERS["refused." + e.code] += 1
                    written.add(o["fn"] or "")
                else:
                    errors += 1
                    COUNTERS["errors." + getattr(e, "code", "internal")] += 1
                    log.warning("google two-way: one event skipped (%s)", getattr(e, "code", "internal"))
            except (gapi.GoogleError, DavError, _Skip) as e:
                errors += 1
                COUNTERS["errors." + getattr(e, "code", "skip")] += 1
                log.warning("google two-way: one event skipped (%s)", getattr(e, "code", "skip"))
            except Exception as e:                           # one event never stops the others
                errors += 1
                COUNTERS["errors.internal"] += 1
                log.error("google two-way: unexpected %s on one event", type(e).__name__)
        if self.conflicts:
            await eng._db("add_conflicts", self.aid, self.gid, self.conflicts)
            COUNTERS["conflicts"] += len(self.conflicts)
        if written:
            listing = await self.dav.etags(self.slug)
            await eng._db("set_link_etags", self.aid, self.gid, {f: listing[f] for f in written if f in listing})
        return errors

    async def _refused(self, o, e) -> bool:
        """Google answered a write with a PERMANENT refusal. True when it was handled (so it is not
        retried forever): a 403 means «not editable» -> Nextcloud is reverted from Google; a 400 is
        tried once more, then the event is quarantined until somebody edits it again."""
        kind, sid = o["k"], o["sid"]
        if isinstance(e, gapi.NotEditable):
            if kind == "update_g" and o["g"]:
                self.conflicts.append((sid, "not_editable"))
                self.reverted += 1
                await self._do_update_n(dict(o, k="update_n", reason="revert"))
                return True
            if kind == "delete_g" and o["g"]:
                self.conflicts.append((sid, "delete_reverted"))
                await self._do_create_n(dict(o, k="create_n"))
                return True
            if kind != "create_g":
                return False
        elif e.code != "google.bad_request" or kind not in ("update_g", "create_g"):
            return False
        n = o["n"]
        if kind == "create_g":                                   # refused for good (403: not writable, 400: invalid): do not insist
            link = self._new_link(o, series_id=C.new_google_id(n["uid"]), filename=o["fn"], uid=n["uid"],
                                  origin="eri", nc_etag=n["etag"], fail_count=3, quarantined=True)
        else:
            link = self._link_of(o)
            link["fail_count"] += 1
            if link["fail_count"] < 2:
                await self.eng._db("put_link", self.aid, self.gid, link)
                return False                                     # counted as an error: one more try next run
            link["quarantined"] = True
            link["nc_etag"] = n.get("etag") or link["nc_etag"]   # «edited again» = a different ETag from now on
        self.conflicts.append((link["series_id"], "refused_quarantined"))
        await self.eng._db("put_link", self.aid, self.gid, link)
        return True

    def _new_link(self, o, **kw) -> Dict[str, Any]:
        old = o["link"] or {}
        d = {"series_id": o["sid"], "filename": o["fn"], "uid": old.get("uid", ""), "origin": old.get("origin", "google"),
             "g_etag": old.get("g_etag", ""), "g_updated": old.get("g_updated", ""), "nc_etag": old.get("nc_etag", ""),
             "base_hash": "", "base": {}, "last_dir": old.get("last_dir", ""), "flip_count": old.get("flip_count", 0),
             "fail_count": old.get("fail_count", 0), "quarantined": False}
        d.update(kw)
        return d

    def _link_of(self, o) -> Dict[str, Any]:
        """The op's link, or a fresh one for an event found on both sides without a map entry."""
        if o["link"]:
            return dict(o["link"])
        n = o["n"]
        return self._new_link(o, filename=o["fn"], uid=n["uid"], nc_etag=n["etag"],
                              origin="eri" if o["sid"] == C.new_google_id(n["uid"]) else "google")

    @staticmethod
    def _seen(o, link) -> str:
        """The ETag of the Nextcloud object as the PLAN saw it: a write is conditional on nobody
        having touched it since (the person's own edit that we are about to revert included)."""
        return (o.get("n") or {}).get("etag") or link["nc_etag"]

    def _flip(self, link: Dict[str, Any], direction: str) -> None:
        link["flip_count"] = link["flip_count"] + 1 if link["last_dir"] and link["last_dir"] != direction else 0
        link["last_dir"] = direction
        if link["flip_count"] >= FLIP_LIMIT:
            link["quarantined"] = True
            self.conflicts.append((link["series_id"], "loop_quarantined"))

    async def _save(self, link: Dict[str, Any], canon: Dict[str, Any], extra: Dict[str, Any]) -> None:
        link["base"] = dict(canon, _extra=extra)
        link["base_hash"] = C.digest(canon)
        await self.eng._db("put_link", self.aid, self.gid, link)

    def _g_state(self, g, link) -> None:
        link["g_etag"] = str(g["master"].get("etag") or "")
        link["g_updated"] = str(g["master"].get("updated") or "")

    async def _do_adopt(self, o):
        g, n = o["g"], o["n"]
        link = self._new_link(o, filename=o["fn"], uid=n["uid"],
                              origin="eri" if o["sid"] == C.new_google_id(n["uid"]) else "google", nc_etag=n["etag"])
        self._g_state(g, link)
        await self._save(link, g["canon"], g["extra"])

    async def _do_rebase(self, o):
        link = dict(o["link"])
        self._g_state(o["g"], link)
        link["nc_etag"] = o["n"]["etag"]
        await self._save(link, o["g"]["canon"], o["g"]["extra"])

    async def _do_calm(self, o):
        link = dict(o["link"], flip_count=0, fail_count=0)
        if o["n"] and o["n"].get("etag"):
            link["nc_etag"] = o["n"]["etag"]                     # remember the new bytes: no refetch next run
        await self.eng._db("put_link", self.aid, self.gid, link)

    async def _do_forget(self, o):
        await self.eng._db("delete_link", self.aid, self.gid, o["sid"])

    def _ics(self, g, uid: str) -> str:
        ics = gics.build_series(g["events"], marked=True, uid=uid)
        if ics is None:
            raise _Skip("ics.empty")
        return ics

    async def _do_create_n(self, o):
        g = o["g"]
        fn = (o["link"] or {}).get("filename") or gics.filename_for(o["sid"])
        uid = (o["link"] or {}).get("uid", "")
        await self.dav.put(self.slug, fn, self._ics(g, uid))
        link = self._new_link(o, filename=fn, uid=uid or g["uid"])
        link["nc_etag"] = ""
        self._g_state(g, link)
        self._flip(link, "g2n")
        await self._save(link, g["canon"], g["extra"])
        return fn

    async def _do_update_n(self, o):
        g, link = o["g"], self._link_of(o)
        try:
            await self.dav.put(self.slug, link["filename"], self._ics(g, link["uid"]), if_match=self._seen(o, link))
        except DavError as e:
            if e.code == "dav.conflict":
                raise _Skip("dav.conflict")
            raise
        self._g_state(g, link)
        if o.get("reason") != "extra":
            self._flip(link, "g2n")
        await self._save(link, g["canon"], g["extra"])
        return link["filename"]

    async def _do_delete_n(self, o):
        link = o["link"]
        try:
            await self.dav.delete(self.slug, link["filename"], if_match=self._seen(o, link))
        except DavError as e:
            if e.code == "dav.conflict":
                raise _Skip("dav.conflict")
            raise
        await self.eng._db("delete_link", self.aid, self.gid, o["sid"])

    # Google writes ---------------------------------------------------------
    def _path(self, eid: str = "") -> str:
        return f"/calendars/{quote(self.gid, safe='')}/events" + (f"/{quote(eid, safe='')}" if eid else "")

    async def _call(self, method, eid="", body=None, if_match=""):
        return await gapi.api_call(self.aid, self.refresh, method, self._path(eid), {"sendUpdates": "none"},
                                   body, if_match)

    async def _cache(self, *events) -> None:
        items = [e for e in events if e and e.get("id")]
        if items:
            await self.eng._db("apply_events", self.aid, self.gid, items, False, gics.series_id_of)

    @staticmethod
    def _marker(canon, origin: str = "") -> Dict[str, Any]:
        priv = {"eri_sync": C.digest(canon)[:16]}
        if origin:
            priv["eri_origin"] = origin
        return {"private": priv}

    def _instance(self, g, master_id: str, rid: str) -> Tuple[str, str]:
        for e in g["events"]:
            if e.get("recurringEventId") and e.get("status") != "cancelled":
                orig = gics._when(e.get("originalStartTime"))
                if orig is not None and C.when_key(orig) == rid:
                    return e["id"], str(e.get("etag") or "")
        return C.instance_id(master_id, rid), ""

    async def _do_create_g(self, o):
        n = o["n"]
        canon = n["canon"]
        eid = C.new_google_id(n["uid"])
        body = dict(C.to_google(canon, None, self.cal_tz), id=eid, extendedProperties=self._marker(canon, "nc"))
        try:
            resp = await self._call("POST", body=body)
        except gapi.Exists:
            raise _Skip("google.exists")                        # next pull shows it; planning then adopts it
        await self._cache(resp)
        kept = dict(canon, ex={})
        for rid, exc in (canon.get("ex") or {}).items():       # exceptions: instance patches, each isolated
            try:
                iid = C.instance_id(eid, rid)
                r2 = await self._call("PATCH", iid, C.to_google(exc, None, self.cal_tz))
                await self._cache(r2)
                kept["ex"][rid] = exc
            except (gapi.Gone, gapi.GoogleError) as e:
                if isinstance(e, (gapi.NeedsReauth, gapi.RateLimited, gapi.ScopeMissing)):
                    raise
                COUNTERS["errors." + getattr(e, "code", "x")] += 1
        link = self._new_link(o, series_id=eid, filename=o["fn"], uid=n["uid"], origin="eri", nc_etag=n["etag"])
        link["g_etag"], link["g_updated"] = str(resp.get("etag") or ""), str(resp.get("updated") or "")
        self._flip(link, "n2g")
        await self._save(link, kept, C.extra_google(resp))
        return None

    async def _do_update_g(self, o):
        g, n, link = o["g"], o["n"], self._link_of(o)
        ncanon = n["canon"] if "canon" in n else _clean(link["base"])
        keys = set(o["keys"])
        top = {k for k in keys if not k.startswith("ex/")}
        master = g["master"]
        resp = None
        if top:
            body = C.to_google(ncanon, top, self.cal_tz)
            if body:
                body["extendedProperties"] = self._marker(ncanon)
                resp = await self._call("PATCH", master["id"], body, str(master.get("etag") or ""))
                await self._cache(resp)
        unsupported = False
        for k in sorted(keys - top):
            rid = k[3:]
            exc = (ncanon.get("ex") or {}).get(rid)
            if exc is None:
                unsupported = True                               # an exception removed in Nextcloud
                continue
            iid, et = self._instance(g, master["id"], rid)
            r2 = await self._call("PATCH", iid, C.to_google(exc, None, self.cal_tz), et)
            await self._cache(r2)
        link["nc_etag"] = n.get("etag") or link["nc_etag"]
        link["fail_count"] = 0
        link["g_etag"] = str((resp or master).get("etag") or link["g_etag"])
        link["g_updated"] = str((resp or master).get("updated") or link["g_updated"])
        self._flip(link, "n2g")
        if o.get("rewrite_n") or unsupported:
            # what Google now holds is the truth: rebuild the Nextcloud object from it
            evs = await self.eng._db("series_events", self.aid, self.gid, o["sid"])
            parsed = C.google_series(evs)
            if parsed is None:
                raise _Skip("google.gone")
            gnew = dict(g, events=evs, canon=parsed[0], extra=parsed[1])
            await self.dav.put(self.slug, link["filename"], self._ics(gnew, link["uid"]), if_match=self._seen(o, link))
            await self._save(link, parsed[0], parsed[1])
            return link["filename"]
        await self._save(link, ncanon, C.extra_google(resp or master))
        return None

    async def _do_delete_g(self, o):
        g, link = o["g"], o["link"]
        try:
            await self._call("DELETE", g["master"]["id"], None, str(g["master"].get("etag") or ""))
        except gapi.Gone:
            pass
        await self.eng._db("drop_series", self.aid, self.gid, o["sid"])
        await self.eng._db("delete_link", self.aid, self.gid, o["sid"])
