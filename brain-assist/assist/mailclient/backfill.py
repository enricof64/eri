# SPDX-License-Identifier: MPL-2.0
"""The on-demand backfill runner (SPEC §941.4): fills a mailbox's store from the provider, never touching the provider.

Contract with the rest of the code:

* **Idempotent.** A message already stored is not fetched again (its labels are refreshed from the listing); running the
  job twice adds nothing. The same message in several folders is stored once (`store.find_match`) with one membership per folder.
* **Resumable.** After every page the progress (containers done, the day the page reached) is persisted in the job row; a
  new run, after a crash or a pause, lists again from that day and skips what is stored. A page token is never persisted.
* **Never a model.** Triage layers 0-2 only (the caller passes `verdict`). Layer 3 has its own lane.
* **Gentle.** Newest first, a pacing sleep per fetched message (`rate_per_s`), AIMD on `mail.rate_limited` (halve for
  10 minutes, then recover), `disk_low` / `quota_reached` / `daily_cap` / `needs_reauth` PAUSE (never fail silently), 3 tries
  per message then a `job_error` (id and code, never content) and the job ends `done_with_gaps`.
* Only the person's own click creates or starts a job; this module never starts one.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import date, timedelta
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from . import backend as B
from . import crypto, jobs, store as S

log = logging.getLogger("brain-assist.mailclient.backfill")

PAGE = 50
MSG_TRIES = 3
LIST_TRIES = 8
THROTTLE_S = 600.0
SKIP_ROLES = ("spam", "trash")
Verdict = Callable[[B.Envelope], Tuple[str, float, str, int]]


def default_rate() -> float:
    return 10.0


async def pick_containers(be: Any, limits: Dict[str, Any]) -> List[str]:
    """What to read: the `all` view when the provider has one (Gmail: every message once, labels as memberships), else every
    folder except Spam and Trash, narrowed by the person's include/exclude lists."""
    folders = await be.folders()
    inc = set((limits.get("containers") or {}).get("include") or [])
    exc = set((limits.get("containers") or {}).get("exclude") or [])
    ids: List[str] = []
    allv = next((f for f in folders if f.role == "all"), None)
    if allv is not None and not inc:
        ids = [allv.id]
    else:
        for f in folders:
            if f.id in exc or f.role == "none" and f.kind == "label" and not inc and allv is not None:
                continue
            if f.role in SKIP_ROLES and f.id not in inc:
                continue
            if inc and f.id not in inc:
                continue
            if f.role == "all":
                continue
            ids.append(f.id)
    return list(dict.fromkeys(ids))


class Runner:
    def __init__(self, st: S.MailStore, be: Any, jid: str, *, verdict: Verdict, sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
                 clock: Callable[[], float] = time.time, check_space: Callable[[], None] = S.check_dir):
        self.st, self.be, self.jid, self.verdict = st, be, jid, verdict
        self.sleep, self.clock, self.check_space = sleep, clock, check_space
        self.params = jobs.params_of(st, jid)
        self.full = self.params.get("mode") == "full"
        self.rate = float((self.params.get("limits") or {}).get("rate_per_s") or default_rate())
        self.base_rate = self.rate
        self.throttle_until = 0.0
        self.p: Dict[str, Any] = {}
        # a provider that charges quota per read (Gmail API); IMAP's listing is one cheap command per page
        self.rate_limited_provider = getattr(be, "kind", "") == "gmail_api"

    # ── helpers ────────────────────────────────────────────────────────────
    def limits(self) -> Dict[str, Any]:
        self.params = jobs.params_of(self.st, self.jid)               # the person may PATCH the limits while it runs
        return self.params.get("limits") or {}

    def _save(self, **kv: Any) -> None:
        self.p = jobs.progress(self.st, self.jid, **kv)

    async def _pace(self) -> None:
        if self.clock() >= self.throttle_until and self.throttle_until:
            self.rate, self.throttle_until = float((self.limits().get("rate_per_s") or self.base_rate)), 0.0
            self._save(throttle=None)
            jobs._set(self.st, self.jid, state="running", reason="")
        await self.sleep(1.0 / max(self.rate, 0.1))

    def _window(self, lim: Dict[str, Any]) -> Optional[str]:
        if lim.get("since"):
            return str(lim["since"])
        days = {"90d": 90, "1y": 365}.get(str(self.params.get("window") or ""), None)
        return (date.today() - timedelta(days=days)).isoformat() if days else None

    # ── one message ────────────────────────────────────────────────────────
    async def _one(self, env: B.Envelope, lim: Dict[str, Any], retry: Optional[set]) -> str:
        """`done` | `skipped` | raises `jobs.JobError` to pause. Returns what happened to this message."""
        mid = env.id
        if retry is not None and mid not in retry:
            return "skipped"
        twin = await asyncio.to_thread(self.st.find_match, env)
        if twin:                                                    # the same message in another folder: one row, one more membership
            await asyncio.to_thread(self.st.set_containers, twin, env.containers or [], [])
            return "skipped"
        if await asyncio.to_thread(self.st.known, [mid]) and (not self.full or await asyncio.to_thread(self.st.blob_state, mid) != "none"):
            await asyncio.to_thread(self.st.upsert, env, self.verdict(env))        # labels and flags come fresh from the listing
            return "skipped"
        if not self.full:
            await asyncio.to_thread(self.st.upsert, env, self.verdict(env))
            return "done"
        cap = int(lim.get("max_message_mb") or 25) * 1024 * 1024
        await asyncio.to_thread(self.st.upsert, env, self.verdict(env))
        if env.size and env.size > cap:
            await asyncio.to_thread(self.st.put_blob, mid, b"", stub=True, job=self.jid)    # too large: «fetch on demand»
            return "done"
        last = ""
        for attempt in range(MSG_TRIES):
            try:
                raw = await self.be.raw(mid)
            except B.MailError as e:
                last = e.code
                if e.code == "mail.rate_limited":
                    self.rate = max(1.0, self.rate / 2)
                    self.throttle_until = self.clock() + THROTTLE_S
                    self._save(throttle={"rate": self.rate, "reason": "rate_limited", "until": int(self.throttle_until)})
                    jobs._set(self.st, self.jid, state="throttled", reason="rate_limited")
                    await self.sleep(min(5.0 * (attempt + 1), 30.0))
                    continue
                if e.code == "mail.needs_reauth":
                    raise jobs.JobError("needs_reauth") from None
                if e.code == "mail.not_found":
                    await asyncio.to_thread(self.st.remove, [mid])         # gone at the provider since it was listed
                    return "skipped"
                await self.sleep(0.5 * (attempt + 1))
                continue
            if len(raw) > cap:
                await asyncio.to_thread(self.st.put_blob, mid, raw[:0], stub=True, job=self.jid)
                return "done"
            n = await asyncio.to_thread(self.st.put_blob, mid, raw, job=self.jid)
            self.p["bytes"] = int(self.p.get("bytes") or 0) + n
            self.p["day_bytes"] = int(self.p.get("day_bytes") or 0) + n
            return "done"
        jobs.note_error(self.st, self.jid, mid, last or "mail.provider")
        return "failed"

    async def _list(self, scope: B.Scope, cursor: Optional[str]) -> B.Page:
        """One page of the listing. A rate-limit answer (the listing reads each message's metadata, which is what costs Gmail
        quota in `index` mode) halves the pace for ten minutes and retries THE SAME page after a growing wait; only after
        `LIST_TRIES` failures does the job pause (`rate_limited`, taken again by the worker sweep after a quarter of an hour)."""
        last: Optional[B.MailError] = None
        for attempt in range(LIST_TRIES):
            try:
                return await self.be.list(scope, cursor, PAGE)
            except B.MailError as e:
                if e.code != "mail.rate_limited":
                    raise
                last = e
                self.rate = max(1.0, self.rate / 2)
                self.throttle_until = self.clock() + THROTTLE_S
                self._save(throttle={"rate": self.rate, "reason": "rate_limited", "until": int(self.throttle_until)})
                jobs._set(self.st, self.jid, state="throttled", reason="rate_limited")
                await self.sleep(min(15.0 * 2 ** attempt, 300.0))
        raise jobs.JobError("rate_limited") from last

    def _guard(self, lim: Dict[str, Any]) -> None:
        try:
            self.check_space()
        except crypto.StoreUnavailable:
            raise jobs.JobError("disk_low") from None
        mx = int(lim.get("max_bytes") or 0)
        if mx and self.st.blob_totals()["bytes"] >= mx:
            raise jobs.JobError("quota_reached")
        cap = int(lim.get("daily_byte_cap") or 0)
        today = date.fromtimestamp(self.clock()).isoformat()
        if self.p.get("day") != today:
            self._save(day=today, day_bytes=0)             # persisted at once: `_save` reloads `self.p`, so a bare assignment here was lost and the cap never counted
        if cap and int(self.p.get("day_bytes") or 0) >= cap:
            raise jobs.JobError("daily_cap")

    # ── the run ────────────────────────────────────────────────────────────
    async def run(self) -> str:
        """Run until the job is done, paused, canceled or failed. Returns the state it ends in."""
        st, jid = self.st, self.jid
        if not jobs.acquire(st, jid):
            return jobs.state_of(st, jid)
        try:
            self.p = json.loads(jobs._row(st, jid)["progress"] or "{}")
            self._save(phase="listing", rate_per_s=self.rate)
            lim = self.limits()
            containers = await pick_containers(self.be, lim)
            retry = set(self.params["retry_mids"]) if self.params.get("retry_mids") else None
            done_c = set(self.p.get("done_containers") or [])
            untils: Dict[str, str] = dict(self.p.get("until") or {})
            for c in containers:
                if c in done_c:
                    continue
                cursor: Optional[str] = None
                start_until = untils.get(c)                 # fixed for this pass: a cursor is only valid for the scope it was made for
                while True:
                    end = self._checkpoint()
                    if end:
                        return end
                    lim = self.limits()
                    self._guard(lim)
                    scope = B.Scope(container=c or None, since=self._window(lim), until=start_until)
                    page = await self._list(scope, cursor)
                    self._save(phase="downloading" if self.full else "indexing", container=c)
                    page_skipped = 0
                    for mid, code in page.failed:                 # unreadable one by one: a gap in the report, not a failed job
                        jobs.note_error(st, jid, mid, code)
                    if any(fc == "mail.rate_limited" for _m, fc in page.failed):
                        self.rate = max(1.0, self.rate / 2)       # the provider is pushing back: slow down for a while
                        self.throttle_until = self.clock() + THROTTLE_S
                        self._save(throttle={"rate": self.rate, "reason": "rate_limited", "until": int(self.throttle_until)})
                    for env in page.items:
                        out = await self._one(env, lim, retry)
                        if out == "done":
                            self.p["done"] = int(self.p.get("done") or 0) + 1
                            await self._pace()
                        elif out == "skipped":
                            self.p["skipped"] = int(self.p.get("skipped") or 0) + 1
                            page_skipped += 1
                    if page_skipped and self.rate_limited_provider:
                        # The listing already paid the provider's quota for these (a metadata read each), so a RESUME over
                        # a stored region is paced like fresh work instead of burning a minute's quota in seconds.
                        await self.sleep(page_skipped / max(self.rate, 0.1))
                    if page.items:
                        oldest = min((e.date for e in page.items if e.date), default="")
                        if oldest:
                            untils[c] = (date.fromisoformat(oldest[:10]) + timedelta(days=1)).isoformat()
                    self._save(done=self.p.get("done", 0), skipped=self.p.get("skipped", 0), until=untils, rate_per_s=self.rate,
                               bytes=self.p.get("bytes", 0), day=self.p.get("day"), day_bytes=self.p.get("day_bytes", 0))
                    jobs.heartbeat(st, jid)
                    cursor = page.next_cursor
                    if not cursor or not (page.items or page.failed):
                        break
                done_c.add(c)
                untils.pop(c, None)
                self._save(done_containers=sorted(done_c), until=untils)
            gaps = len(jobs.errors_of(st, jid))
            if not retry and not lim.get("since") and not (lim.get("containers") or {}).get("include"):
                # only a run over the WHOLE mailbox says so (not a retry of the failed ones, not a date or folder limit)
                st.set_state(archive_done="1", archive_gaps=str(gaps), archive_done_at=str(int(self.clock())))
            self._save(phase="finished")
            jobs.release(st, jid, "done_with_gaps" if gaps else "done", reason="gaps" if gaps else "")
            st.audit("job.done", int(self.p.get("done") or 0))
            return "done_with_gaps" if gaps else "done"
        except jobs.JobError as e:
            if e.code in jobs.ERROR_CODES_PAUSE:
                jobs.release(st, jid, "paused", reason=e.code, error=e.code)
                st.audit("job.pause." + e.code, 0)
                return "paused"
            jobs.release(st, jid, "failed", error=e.code)
            return "failed"
        except B.MailError as e:
            code = "needs_reauth" if e.code == "mail.needs_reauth" else e.code
            if code == "needs_reauth":
                jobs.release(st, jid, "paused", reason=code, error=code)
                return "paused"
            jobs.release(st, jid, "paused", reason="provider_error", error=e.code)
            return "paused"
        except Exception as e:  # noqa: BLE001 - a bug parks the job; three of them within ten minutes fail it for good
            log.warning("mail backfill crashed (%s)", type(e).__name__)
            st.audit("job.crash", 0)
            if jobs.crashed_too_often(st):
                jobs.release(st, jid, "failed", error="crash")
                return "failed"
            jobs._set(st, jid, lease_until=0, last_error="crash")
            return jobs.state_of(st, jid)

    def _checkpoint(self) -> Optional[str]:
        """Between batches: honour cancel and pause."""
        s = jobs.state_of(self.st, self.jid)
        self.params = jobs.params_of(self.st, self.jid)
        if s == "canceling":
            if self.params.get("purge"):
                self.st.drop_job_blobs(self.jid)
            jobs.release(self.st, self.jid, "canceled")
            return "canceled"
        if s == "canceled":
            return "canceled"
        if jobs.wants_pause(self.st, self.jid):
            jobs.release(self.st, self.jid, "paused", reason="user")
            return "paused"
        return None
