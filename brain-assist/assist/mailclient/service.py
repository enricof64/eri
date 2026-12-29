# SPDX-License-Identifier: MPL-2.0
"""ERI Mail glue (SPEC §941): which backend serves a mailbox, in which mode, and how the store is kept in step.

* A mailbox is one of the PERSON's connected mailboxes (`mailboxes.for_user`): its id here is the mailbox name that
  module already gives (a connector instance id, or `gmail-<hash>` for «Connect Google»). Never another person's.
* Mode (slice 1): `index` when the store is usable (`MAIL_STORE_DIR` + key file) and the mailbox is personal, else `live`
  (nothing on disk). A `work`/`shared` kind stays `live` (SPEC §941.3). `full` and the backfill job are slice 2.
* `index` keeps INBOX in step: a bounded first fill (newest `MAIL_SYNC_FIRST_N` messages inside the window), then
  `changes`. Older mail than the first fill is a later slice's backfill and is reachable through the provider search.
* Triage metadata (§820 layers 0-2, no model) is computed here from the headers the adapter already read.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

from .. import himalaya, mail_triage, mailboxes
from . import audience as A
from . import backend as B
from . import crypto, events, filemail, safe, store as S
from . import settings as cfg
from .adapters.gmail import GmailAdapter
from .adapters import gmail_imap
from .adapters.imap import ImapAdapter, ImapConfig
from .adapters.jmap import JmapAdapter, JmapConfig
from .write import ledger as _ledger
from . import filtering
from .filtering import db as filtering_db, runtime as filtering_runtime

log = logging.getLogger("brain-assist.mailclient")

SYNC_MIN_INTERVAL_S = 60.0
_LOCKS: Dict[Tuple[str, str], asyncio.Lock] = {}
_BACKENDS: Dict[Tuple[str, str], Tuple[float, Any]] = {}
_STORES: Dict[Tuple[str, str], S.MailStore] = {}
BACKEND_IDLE_S = 300.0
backend_factory = None            # tests: `lambda user, acc, row: backend`


def reset() -> None:
    for _t, be in _BACKENDS.values():
        close = getattr(be, "close", None)
        if close:
            try:
                close()
            except Exception:  # noqa: BLE001
                pass
    for st in _STORES.values():
        st.close()
    for w in _WRITERS.values():
        getattr(w, "close", lambda: None)()
    _WRITERS.clear()
    _BACKENDS.clear()
    _STORES.clear()
    _LOCKS.clear()
    _SENT.clear()


def _int_env(name: str, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(os.getenv(name) or default)))
    except ValueError:
        return default


def first_fill() -> int:
    return _int_env("MAIL_SYNC_FIRST_N", 300, 20, 5000)


# ── what a mailbox is ───────────────────────────────────────────────────────

class Box:
    """One of the person's mailboxes as ERI Mail sees it."""

    def __init__(self, user: str, acc: himalaya.Account, row: Dict[str, Any]):
        self.user, self.acc, self.row = user, acc, row
        self.id = acc.name
        self.address = acc.email
        self.label = acc.label or acc.email or acc.name
        self.kind = str(row.get("kind") or "personal") if str(row.get("kind") or "personal") in ("personal", "work", "shared") else "personal"
        self.is_agent = himalaya.is_autoreply(acc)
        self.supported = acc.source in ("google", "connector", "microsoft")
        # The assistant's own mailbox (set up on the server, not connected by a person): opened READ ONLY through himalaya. It is NOT
        # `supported`: that flag is what lets a mailbox be written to, synced into the store or sent from.
        self.agent_readable = self.is_agent and acc.source == "legacy"

    @property
    def is_file(self) -> bool:
        """An archive imported from a file (filemail.py): read only, no provider, no sync, no send."""
        return self.acc.source == "file"

    @property
    def jmap(self) -> bool:
        """An own-domain mailbox the person switched to JMAP: the row says `protocol: jmap` with a session URL, AND the operator
        turned `MAIL_JMAP_ENABLED` on. Anything else stays on IMAP."""
        return (self.acc.source == "connector" and os.getenv("MAIL_JMAP_ENABLED", "").lower() in ("1", "true", "yes", "on")
                and str(self.row.get("protocol") or "").lower() == "jmap" and bool(self.row.get("jmap_url")))

    @property
    def provider(self) -> str:
        if self.is_file:
            return "file"
        return "gmail_api" if self.acc.source == "google" else "microsoft_imap" if self.acc.source == "microsoft" else "jmap" if self.jmap else "imap"

    @property
    def window_days(self) -> Optional[int]:
        return {"90d": 90, "1y": 365, "all": None}.get(str(self.row.get("index_window") or "1y"), 365)

    @property
    def search_index(self) -> bool:
        return str(self.row.get("search_index") or "on").lower() != "off"

    @property
    def audience(self) -> Dict[str, Any]:
        return A.effective(self.acc.audience)


def store_ready() -> Optional[crypto.StoreUnavailable]:
    """None when the store can be used now, else why not (each call re-checks free space and the key file)."""
    try:
        S.check_dir()
        crypto.load_master()
        return None
    except crypto.StoreUnavailable as e:
        return e


def asked_mode(box: Box) -> str:
    """What the person chose (their own settings file first, then the connector row), `""` for «the default»."""
    return str(cfg.get(box.user, box.id).get("mode") or box.row.get("mode") or "").lower()


def mode_of(box: Box) -> Tuple[str, Optional[str]]:
    """(mode, why it is not the one asked for). `index` and `full` need a usable store and a personal mailbox."""
    if getattr(box, "is_file", False):                                          # the archive IS the copy: always read from the store
        err = store_ready()
        return ("full", None) if err is None else ("live", err.code)
    want = asked_mode(box)
    if box.kind != "personal" or want == "live" or not box.supported:
        return "live", None
    err = store_ready()
    if err is not None:
        return "live", err.code
    return ("full" if want == "full" else "index"), None


async def boxes_of(user: str) -> List[Box]:
    rows = await mailboxes._connector_rows(user)
    out = []
    for acc in await mailboxes.for_user(user, microsoft=True):
        out.append(Box(user, acc, dict(rows.get(acc.name) or {})))
    if filemail.enabled():
        for entry in await asyncio.to_thread(filemail.list_boxes, user):
            out.append(Box(user, filemail.account_of(user, entry), {"kind": "personal"}))
    return out


async def agent_unread(box: Box) -> Optional[int]:
    """How many unread messages an AGENT mailbox's Inbox holds, for the agents page (a read-only count: the listing is a peek and marks
    nothing). `None` when the provider does not answer in a few seconds: the page then shows no number rather than a wrong one."""
    try:
        page = await asyncio.wait_for(backend_for(box).list(B.Scope(container="INBOX", unread_only=True), None, 100), 5)
        return len(page.items)
    except Exception:  # noqa: BLE001 - unreachable, slow or refused: no number
        return None


async def box_of(user: str, mailbox_id: str) -> Optional[Box]:
    return next((b for b in await boxes_of(user) if b.id == mailbox_id), None)


# ── backends and stores ─────────────────────────────────────────────────────

def backend_for(box: Box) -> Any:
    if getattr(box, "is_file", False):
        return filemail.NULL
    if backend_factory is not None:
        return backend_factory(box.user, box.acc, box.row)
    if getattr(box, "agent_readable", False):
        from .adapters.himalaya_agent import HimalayaReadAdapter
        return HimalayaReadAdapter(box.acc)
    key = (box.user, box.id)
    hit = _BACKENDS.get(key)
    now = time.monotonic()
    if hit and now - hit[0] < BACKEND_IDLE_S:
        _BACKENDS[key] = (now, hit[1])
        return hit[1]
    if box.acc.source == "google":
        if gmail_imap.wanted(box.user, box.id):                 # opt-in per mailbox (MAIL_GMAIL_IMAP_MAILBOXES), off by default
            be: Any = gmail_imap.GmailImapOrRest(
                gmail_imap.GmailImapAdapter(box.user, box.acc.ref, email=box.acc.email, rate_per_s=gmail_imap.rate_from_env()),
                GmailAdapter(box.user, box.acc.ref, email=box.acc.email))
        else:
            be = GmailAdapter(box.user, box.acc.ref, email=box.acc.email)
    elif box.acc.source == "microsoft":
        from .adapters.microsoft_imap import MicrosoftImapAdapter
        be = MicrosoftImapAdapter(box.user, box.acc.ref, email=box.acc.email)
    elif box.jmap:
        c = box.row
        be = JmapAdapter(JmapConfig(session_url=str(c.get("jmap_url") or ""), token=str(c.get("jmap_token") or mailboxes.credential_for(c)),
                                    own=box.address))
    else:
        c = box.row
        sec = str(c.get("imap_security") or "tls")
        be = ImapAdapter(ImapConfig(host=str(c.get("imap_host") or ""), port=int(c.get("imap_port") or 993),
                                    login=str(c.get("login") or c.get("address") or ""),
                                    password=mailboxes.credential_for(c), security=sec if sec in ("tls", "starttls") else "tls",
                                    own=box.address))
    for k, (t, old) in list(_BACKENDS.items()):
        if now - t >= BACKEND_IDLE_S:
            _BACKENDS.pop(k, None)
            getattr(old, "close", lambda: None)()
    _BACKENDS[key] = (now, be)
    return be


writer_factory = None             # tests: `lambda user, acc, row: writer`
_WRITERS: Dict[Tuple[str, str], Any] = {}


def writer_for(box: Box) -> Any:
    """The provider's write half, or None (a live agent mailbox, an unsupported source). Reached only by `write/actions.py`."""
    if writer_factory is not None:
        return writer_factory(box.user, box.acc, box.row)
    if not box.supported or box.acc.source == "microsoft":              # Microsoft is read only for now
        return None
    key = (box.user, box.id)
    w = _WRITERS.get(key)
    if w is None:
        if box.acc.source == "google":
            from .write.gmail import GmailWriter
            w = GmailWriter(box.user, box.acc.ref)
        elif box.jmap:
            from .write.jmap import JmapWriter
            w = JmapWriter(backend_for(box))
        else:
            from .write.imap import ImapWriter
            w = ImapWriter(backend_for(box))
        _WRITERS[key] = w
    return w


def store_for(box: Box) -> S.MailStore:
    key = (box.user, box.id)
    st = _STORES.get(key)
    if st is None:
        own = [a for a in [box.address] + ([box.acc.twin.email] if box.acc.twin is not None else []) if a]
        st = _STORES[key] = S.MailStore(box.user, box.id, search_index=box.search_index, own=own)
    return st


def lock_for(box: Box) -> asyncio.Lock:
    return _LOCKS.setdefault((box.user, box.id), asyncio.Lock())


# ── triage metadata (layers 0-2) ────────────────────────────────────────────

def verdict_of(env: B.Envelope, box: Box) -> Tuple[str, float, str, int]:
    try:
        d = mail_triage.triage_dir()
        fb = mail_triage.Feedback(os.path.join(d, "feedback.json"))
        if filtering.enabled():                                  # the person's own feedback first (layer 0), then the legacy single-owner file
            fb = filtering_db.Merged(box.user, box.id, fb)
        rel = mail_triage.Relations(contacts=mail_triage._load_hashes(os.path.join(d, "contacts.hashes")),
                                    own=tuple(a.lower() for a in (box.address,) if a))
        v = mail_triage.classify(env.msg, rel, fb) if env.msg is not None else None
    except Exception as e:  # noqa: BLE001 - triage must never break a list
        log.info("mail client: triage skipped (%s)", type(e).__name__)
        v = None
    return (v.label, v.confidence, v.reason, v.layer) if v else ("unknown", 0.0, "no_signal", 1)


# ── sync ────────────────────────────────────────────────────────────────────

def _since(box: Box) -> Optional[str]:
    return None if box.window_days is None else (date.today() - timedelta(days=box.window_days)).isoformat()


async def sync(box: Box, *, force: bool = False) -> Dict[str, Any]:
    """Bring the INBOX of `box` into its store (index mode). Idempotent; one at a time per mailbox; at most once per
    `SYNC_MIN_INTERVAL_S` unless forced. Returns the status dict the UI shows. Never raises for a provider problem:
    the error code is in the status and the store keeps what it has."""
    mode, why = mode_of(box)
    if mode not in ("index", "full"):
        return {"state": "live", "reason": why, "last_sync": None, "error": None}
    if getattr(box, "is_file", False):                                           # nothing to ask: the archive is what it is
        return status_of(await asyncio.to_thread(store_for, box))
    async with lock_for(box):
        if mode_of(box)[0] not in ("index", "full"):                 # the person switched to live while this waited for the lock
            return {"state": "live", "reason": None, "last_sync": None, "error": None}
        st = await asyncio.to_thread(store_for, box)
        last = float(st.get_state("last_sync", "0") or 0)
        if not force and time.time() - last < SYNC_MIN_INTERVAL_S and st.get_state("state") == "idle":
            return status_of(st)
        be = backend_for(box)
        gaps = getattr(be, "gaps", None)
        if gaps is not None:
            gaps.take()                                            # what an earlier backfill or listing skipped is not this sync's
        was = st.get_state("error")                                  # the error of the PREVIOUS pass: a reauth event is once per transition
        st.set_state(state="syncing", error="", sync_at=str(int(time.time())))
        counters = getattr(be, "error_counters", None)
        before = {(c["op"], c["status"], c["reason"]): c["count"] for c in counters()} if counters else {}
        be.errors_before = before                                  # `last_errors` of this sync = what happened since now
        old_gaps = await asyncio.to_thread(_gap_rows, st)
        retried: List[str] = []
        version0 = st.get_state("version", "0")
        try:
            await _sync_inbox(box, be, st, retried=retried)
            await asyncio.to_thread(_finish_gaps, st, be, old_gaps, retried)
            st.set_state(state="idle", error="", last_sync=str(int(time.time())), last_ok=str(int(time.time())))
            if events.enabled() and st.get_state("version", "0") != version0:
                await asyncio.to_thread(events.record, st, "changed", int(st.get_state("version", "0") or 0))
            await asyncio.to_thread(_reindex_step, st)             # a search index the code dropped or fell behind on: refilled, bounded per sync
            from .ai import smart                                  # the live smart inbox: triage of the new mail, BEFORE the rules so `ai_label` sees it
            await smart.scan_new(box, st)                          # (off unless both switches are on; never raises; at most 10 messages per sync)
            await filtering_runtime.after_sync(box, st)            # the mail filter: leftovers to the local model, then the opt-in sort (off unless MAIL_FILTER_ENABLED; never raises)
            from .ai import semindex                               # the opt-in semantic index: new mail only, a few at a time (off unless both switches are on; never raises)
            await semindex.scan_new(box, st)
            try:                                                   # ERI-side rules over what arrived (SPEC §941.5B)
                from . import rules_run
                await rules_run.run_new(box, st)
            except Exception as e:  # noqa: BLE001 - a rule problem never breaks a sync
                log.info("mail client: rules skipped (%s)", type(e).__name__)
        except B.MailError as e:
            await asyncio.to_thread(_finish_gaps, st, be, old_gaps, retried)
            st.set_state(state="error", error=e.code, last_sync=str(int(time.time())), error_at=str(int(time.time())))
            if events.enabled() and e.code in REAUTH_CODES and was not in REAUTH_CODES:       # once per transition, not on every retry
                await asyncio.to_thread(events.record, st, "needs_reauth", 0)
            log.info("mail client: sync of a mailbox failed (%s)", e.code)
        except Exception as e:  # noqa: BLE001
            await asyncio.to_thread(_finish_gaps, st, be, old_gaps, retried)
            st.set_state(state="error", error="mail.provider", error_at=str(int(time.time())))
            log.warning("mail client: sync of a mailbox crashed (%s)", type(e).__name__)
        return status_of(st)


# ── per-message gaps (one unreadable message never fails the mailbox) ───────

GAP_JOB = "sync"                       # `job_error.job` of the ids a sync could not read (the ids stay inside the store)
RETRY_GAPS_PER_SYNC = 50
RETRY_CODES = ("mail.rate_limited", "mail.provider", "mail.unreachable")   # an error state time can cure
SYNC_RETRY_S = 900.0
SYNCING_STALE_S = 1800.0


def _gap_rows(st: S.MailStore) -> List[Tuple[str, str]]:
    return [(r["mid"], r["code"]) for r in st.meta.execute("SELECT mid, code FROM job_error WHERE job=? ORDER BY ts", (GAP_JOB,))]


def _finish_gaps(st: S.MailStore, be: Any, old: List[Tuple[str, str]], retried: List[str]) -> None:
    """Store what this sync could not read (ids in `job_error`, counts in the state) and the provider's failed-answer
    counters (`last_errors`). Old gaps that were retried and read are dropped, the ones still failing are noted again."""
    gaps = getattr(be, "gaps", None)
    new = gaps.take()[1] if gaps is not None else []
    done = set(retried)
    final: Dict[str, str] = {m: c for m, c in old if m not in done}
    final.update({m: c for m, c in new})
    now = int(time.time())
    st.meta.execute("DELETE FROM job_error WHERE job=?", (GAP_JOB,))
    st.meta.executemany("INSERT OR REPLACE INTO job_error(job, mid, code, ts) VALUES (?,?,?,?)",
                        [(GAP_JOB, m[:300], c[:40], now) for m, c in list(final.items())[:500]])
    st.meta.commit()
    reasons: Dict[str, int] = {}
    for c in final.values():
        reasons[c] = reasons.get(c, 0) + 1
    counters = getattr(be, "error_counters", None)
    before = getattr(be, "errors_before", {}) or {}
    delta = [dict(c, count=c["count"] - before.get((c["op"], c["status"], c["reason"]), 0)) for c in (counters() if counters else [])]
    delta = [c for c in delta if c["count"] > 0]
    st.set_state(partial="1" if final else "0", sync_gaps=str(len(final)), gap_reasons=json.dumps(reasons, sort_keys=True),
                 last_errors=json.dumps(delta[:20], sort_keys=True))


async def _retry_gaps(box: Box, be: Any, st: S.MailStore, keep: set, retried: List[str]) -> int:
    """Read again the messages an earlier sync skipped (the provider's change feed will not send them twice)."""
    rows = await asyncio.to_thread(_gap_rows, st)
    ids = [m for m, _c in rows][:RETRY_GAPS_PER_SYNC]
    if not ids or "meta_by_id" not in be.caps:
        return 0
    got = await _refresh(box, be, st, ids, keep, retried=retried)
    return got


def sync_retry_due(st: S.MailStore, now: Optional[float] = None) -> bool:
    """Should the worker sweep sync this mailbox again? An `error` a provider throttle or outage caused, once
    `SYNC_RETRY_S` passed; or a `syncing` that never ended (the process died mid-sync). Never for a dead key or a scope."""
    now = time.time() if now is None else now
    state = st.get_state("state")
    if state == "error" and st.get_state("error") in RETRY_CODES:
        since = float(st.get_state("error_at") or st.get_state("last_sync") or 0)
        return now - since >= SYNC_RETRY_S
    if state == "syncing":
        return now - float(st.get_state("sync_at") or 0) >= SYNCING_STALE_S
    return False


async def _put(box: Box, st: S.MailStore, envs: List[B.Envelope]) -> None:
    def go() -> None:
        with st.bulk():                                          # one commit for the page, not two per message
            for e in envs:
                st.upsert(e, verdict_of(e, box))
                filtering_runtime.observe(box, e, st=st)                   # the mail filter's facts (off unless MAIL_FILTER_ENABLED; never raises)
    await asyncio.to_thread(go)


REINDEX_PER_SYNC = 5000


def _reindex_step(st: S.MailStore) -> int:
    """Refill up to `REINDEX_PER_SYNC` missing search rows (a schema change drops the index and nothing else refills it; the
    status says `rebuilding`/`behind` until it is done). Never raises: search falling behind must not break a sync."""
    try:
        if st.fts is None:
            return 0
        ix = st.index_state(detail=True)
        if ix["state"] == "ready" and not ix.get("missing"):
            return 0
        n = st.reindex(limit=REINDEX_PER_SYNC)
        log.info("mail client: search index refilled %d rows", n)
        return n
    except Exception as e:  # noqa: BLE001
        log.warning("mail client: search index refill failed (%s)", type(e).__name__)
        return 0


SENT_FILL = 100
MAX_BY_ID = 200
_SENT: Dict[Tuple[str, str], Optional[str]] = {}


async def _sent_of(box: Box, be: Any) -> Optional[str]:
    """The container that holds the owner's own replies (Gmail `SENT`, IMAP the `\\Sent` folder): their messages are
    stored too, as `own` rows of the same thread, so `needs_reply` knows a reply was already written."""
    key = (box.user, box.id)
    if key not in _SENT:
        try:
            _SENT[key] = await be.sent_container()
        except B.MailError:
            return None
    return _SENT[key]


async def _sync_inbox(box: Box, be: Any, st: S.MailStore, retried: Optional[List[str]] = None) -> None:
    """Keep the INBOX (and the Sent folder) in step. First time: the newest `MAIL_SYNC_FIRST_N`. After that: what the
    provider says changed, read ONE message at a time (a message that left the Inbox leaves the store), and, for a
    provider that cannot say what vanished (plain IMAP), a diff of the folder's ids."""
    sent = await _sent_of(box, be)
    keep = {"INBOX"} | ({sent} if sent else set())
    cursor = st.get_state("cursor") or None
    changed = 0
    if not cursor:
        first = await be.changes(None)                             # the provider's position BEFORE the fill: nothing is missed
        n = await _fill(box, be, st, "INBOX", first_fill())
        if sent:
            n += await _fill(box, be, st, sent, SENT_FILL)
        st.set_state(cursor=first.cursor, version=str(int(st.get_state("version", "0") or 0) + 1))
        await asyncio.to_thread(st.audit, "first_fill", n)
        return
    ch = await be.changes(cursor)
    changed += await _retry_gaps(box, be, st, keep, retried if retried is not None else [])
    if ch.reset:                                                   # a stale cursor: list the window again, drop what is not there
        if hasattr(be, "list_ids") and "meta_by_id" in be.caps:    # Gmail API: ids first, read only what the store lacks
            seen, whole = await _reconcile(box, be, st, keep, sent)
        else:
            seen, whole = await _fill(box, be, st, "INBOX", first_fill(), collect=True)
            if sent:
                more, whole_sent = await _fill(box, be, st, sent, SENT_FILL, collect=True)
                seen, whole = seen + more, whole and whole_sent
        if whole:                                                  # only when the whole window was listed again
            # Only what lives in a container this sync watches (Inbox, Sent) can be judged by that listing. Everything else
            # the store holds (archived mail, labels, older years brought by a backfill) is NOT «missing», it is outside the
            # window of this listing: dropping it would wipe the archive after a stale provider cursor.
            seen_set = set(seen)
            gone: List[str] = []
            for c in keep:
                gone += [m for m in await asyncio.to_thread(st.ids_in, c, _since(box)) if m not in seen_set]
            await asyncio.to_thread(_forget, st, list(dict.fromkeys(gone)), keep, await asyncio.to_thread(_archive_wanted, st))
        st.set_state(cursor=ch.cursor, version=str(int(st.get_state("version", "0") or 0) + 1))
        return
    if ch.removed:
        await asyncio.to_thread(_note_removed, st, ch.removed)
        changed += await asyncio.to_thread(st.remove, ch.removed)
    todo = list(dict.fromkeys(ch.added + ch.updated))
    if todo and "meta_by_id" in be.caps and len(todo) <= MAX_BY_ID:
        changed += await _refresh(box, be, st, todo, keep)
    elif todo:
        changed += await _fill(box, be, st, "INBOX", 100)
    if "id_listing" in be.caps:                                    # plain IMAP: no «what vanished» feed: diff the folders
        for c in keep:
            changed += await _prune(box, be, st, c)
        if sent:
            changed += await _fill(box, be, st, sent, 50)          # `changes` only watches the Inbox
    st.set_state(cursor=ch.cursor)
    if changed:
        st.set_state(version=str(int(st.get_state("version", "0") or 0) + 1))
    if ch.added or st.get_state("new_mail_held", "0") not in ("", "0"):
        # only an INCREMENTAL pass announces new mail (never a first fill or a reset)
        try:
            await events.announce(box, st, ch.added)
        except Exception as e:  # noqa: BLE001 - an announcement problem never fails a sync
            log.info("mail client: new-mail announcement skipped (%s)", type(e).__name__)


def _note_removed(st: S.MailStore, removed: List[str]) -> None:
    """Counts what left at the provider: the part that is the echo of OUR OWN writes (the ledger of `write/ledger.py`) is told apart
    from the rest, so a message we trashed is never reported as something the person deleted elsewhere. Counts only, no ids."""
    led = _ledger.of(st)
    own = led.echo(removed) if led is not None else set()
    if own:
        st.audit("removed.own_write", len(own))
    if len(removed) - len(own):
        st.audit("removed.elsewhere", len(removed) - len(own))


def _archive_wanted(st: S.MailStore) -> bool:
    """A backfill was created for this mailbox: the person wants the WHOLE mailbox kept, not only the Inbox."""
    return st.meta.execute("SELECT 1 FROM job WHERE kind='backfill' LIMIT 1").fetchone() is not None


GONE_CONTAINERS = frozenset({"TRASH", "SPAM"})        # Gmail labels; the backfill never stores these (IMAP ids change with the folder)


def _forget(st: S.MailStore, ids: List[str], keep: set, archive: bool) -> int:
    """These ids are no longer listed in the watched containers. A plain index store holds nothing else, so they go. A
    store that keeps the whole mailbox only loses the membership (an archived Gmail message has no label at all and is still
    mail): a message really deleted at the provider leaves through the change feed or the next backfill, never through a guess."""
    if not archive:
        return st.remove(ids) if ids else 0
    for m in ids:
        st.set_containers(m, [], list(keep))
    return 0


async def _refresh(box: Box, be: Any, st: S.MailStore, ids: List[str], keep: set,
                   retried: Optional[List[str]] = None) -> int:
    """Re-read each id's metadata: still in a synced container = stored again (labels/flags fresh), else removed. A store that
    keeps the whole mailbox (a backfill exists) keeps archived mail too: only trash, spam or a message gone at the provider leave."""
    n = 0
    archive = await asyncio.to_thread(_archive_wanted, st)
    gaps = getattr(be, "gaps", None)
    streak = 0
    for i in ids:
        try:
            env = (await be.message(i, fetch="metadata")).envelope
        except B.MailError as e:
            if e.code == "mail.not_found":
                n += await asyncio.to_thread(st.remove, [i])
                if retried is not None:
                    retried.append(i)
                continue
            if gaps is not None and e.code in ("mail.rate_limited", "mail.forbidden_message"):
                gaps.note(i, e.code)                         # this one message is a gap; only a long run of them is the mailbox
                if retried is not None:
                    retried.append(i)                        # replaced by the fresh note above
                if e.code == "mail.rate_limited":                  # only throttles add up to «the mailbox»
                    streak += 1
                    if streak >= int(getattr(be, "fail_streak", 20) or 20):
                        raise
                continue
            raise
        streak = 0
        if retried is not None:
            retried.append(i)
        if keep & set(env.containers):
            if not archive:
                env.containers = [c for c in env.containers if c in keep]
            await _put(box, st, [env])
            n += 1
        elif archive and not (GONE_CONTAINERS & set(env.containers)):
            await _put(box, st, [env])                         # archived, labelled, moved: still part of the mailbox
            n += 1
        else:
            n += await asyncio.to_thread(st.remove, [i])
    return n


async def _reconcile(box: Box, be: Any, st: S.MailStore, keep: set, sent: Optional[str]) -> Tuple[List[str], bool]:
    """A reset on a provider that can list ids cheaply (Gmail: the history a cursor pointed at is gone, a 404): list the window
    by id (5 units per 100), read the metadata of ONLY the ids the store does not hold (20 units each), and bring the unread and
    starred flags of the ones it does hold in step from two more id listings. A stale cursor therefore costs about what the new
    mail costs, not what the whole window costs. Returns `(ids listed, whether every listing reached its end)`, the same shape
    as `_fill(collect=True)`, so the caller forgets only what a whole listing proves gone."""
    seen: List[str] = []
    whole = True
    for c, limit in (("INBOX", first_fill()), (sent, SENT_FILL)):
        if not c:
            continue
        scope = B.Scope(container=c, since=_since(box))
        ids, done = await be.list_ids(scope, limit)
        seen += ids
        whole = whole and done
        known = await asyncio.to_thread(st.known, ids)
        fresh = [i for i in ids if i not in known]
        for k in range(0, len(fresh), MAX_BY_ID):
            await _refresh(box, be, st, fresh[k:k + MAX_BY_ID], keep)
        if c == "INBOX":
            st.set_state(window_filled="1" if done else "0")
            if known:
                unread, _ = await be.list_ids(B.Scope(container=c, since=scope.since, unread_only=True), limit)
                starred, _ = await be.list_ids(scope, limit, also_label="STARRED")
                unread_set, starred_set = set(unread), set(starred)
                for i in ids:
                    if i in known:
                        await asyncio.to_thread(st.set_flags, i, seen=i not in unread_set, flagged=i in starred_set)
    return seen, whole


async def _prune(box: Box, be: Any, st: S.MailStore, container: str) -> int:
    listed = set(await be.ids(container, _since(box)))
    gone = [m for m in await asyncio.to_thread(st.ids_in, container, _since(box)) if m not in listed]
    return await asyncio.to_thread(st.remove, gone) if gone else 0


async def _fill(box: Box, be: Any, st: S.MailStore, container: str, limit: int, *, collect: bool = False) -> Any:
    """Read the newest `limit` messages of a container inside the window into the store. Returns how many, or (with
    `collect`) `(ids seen, whether the whole window was listed)`."""
    scope = B.Scope(container=container, since=_since(box))
    seen: List[str] = []
    cursor = None
    while len(seen) < limit:
        page = await be.list(scope, cursor, min(100, limit - len(seen)))
        await _put(box, st, page.items)
        seen += [e.id for e in page.items] + [m for m, _c in page.failed]       # a skipped message is still «listed»
        cursor = page.next_cursor
        if not cursor or not (page.items or page.failed):
            break
    if container == "INBOX":
        st.set_state(window_filled="1" if not cursor else "0")
    return (seen, not cursor) if collect else len(seen)


HEALTH_STALE_S = 6 * 3600.0           # no good sync for this long: the banner says so
REAUTH_CODES = ("mail.needs_reauth", "mail.login_failed")


def health_of(state: str, error: str, last_ok: float, gaps: int, now: float) -> Dict[str, Any]:
    """The per-mailbox health a banner shows, derived from the store's own state, so it clears by itself at the first good sync.
    `level`: ok | info | warn | error. `code` is stable (the web client maps it to words), never text from a message."""
    if state == "error" and error in REAUTH_CODES:
        return {"level": "error", "code": "reauth" if error == "mail.needs_reauth" else "login_failed"}
    if state == "error":
        return {"level": "warn", "code": error or "mail.provider"}
    if last_ok and state != "syncing" and now - last_ok > HEALTH_STALE_S:
        return {"level": "warn", "code": "stale", "since": int(last_ok)}
    if gaps:
        return {"level": "info", "code": "gaps", "count": gaps}
    return {"level": "ok", "code": "ok"}


def status_of(st: S.MailStore, now: Optional[float] = None) -> Dict[str, Any]:
    ls = st.get_state("last_sync")
    ok = st.get_state("last_ok")
    gaps = int(st.get_state("sync_gaps", "0") or 0)
    file_archive = st.get_state("cursor") == "file"                  # an archive from a file is never «stale»: nothing is waiting to sync
    health = health_of(st.get_state("state", "idle") or "idle", st.get_state("error") or "", float(ok) if ok and not file_archive else 0.0, gaps,
                       time.time() if now is None else now)
    return {"health": health, "state": st.get_state("state", "idle") or "idle", "last_sync": int(ls) if ls else None,
            "error": st.get_state("error") or None, "window_filled": st.get_state("window_filled") == "1",
            "version": int(st.get_state("version", "0") or 0), "partial": st.get_state("partial") == "1",
            "gaps": int(st.get_state("sync_gaps", "0") or 0), "gap_reasons": _json(st.get_state("gap_reasons"), {}),
            "last_errors": _json(st.get_state("last_errors"), []), "index": st.index_state()}


def _json(raw: str, default: Any) -> Any:
    try:
        return json.loads(raw) if raw else default
    except ValueError:
        return default


# ── background first fill ───────────────────────────────────────────────────

_TASKS: Dict[Tuple[str, str], "asyncio.Task[Any]"] = {}


def kick(box: Box) -> None:
    """Start a sync without making the request wait for it (the first fill of a mailbox can take a while): the
    first list is served live meanwhile and the UI sees `status.state == "syncing"`."""
    if getattr(box, "is_file", False):
        return
    key = (box.user, box.id)
    t = _TASKS.get(key)
    if t is not None and not t.done():
        return
    _TASKS[key] = asyncio.get_running_loop().create_task(sync(box))


async def wait_idle() -> None:
    """For tests: wait for every started sync."""
    for t in list(_TASKS.values()):
        if not t.done():
            await t


# ── reading ─────────────────────────────────────────────────────────────────

def _flags(e: B.Envelope) -> List[str]:
    return (["seen"] if e.seen else []) + (["flagged"] if e.flagged else [])


def _addr_list(xs: Any) -> List[str]:
    return [safe.neutralise(x, keep_newlines=False) for x in (xs or [])]


def _sent_by_owner(e: B.Envelope, box: Box) -> bool:
    own = {str(a).lower() for a in [box.address] + ([box.acc.twin.email] if getattr(box.acc, "twin", None) is not None else []) if a}
    return bool(e.from_addr) and e.from_addr.strip().lower() in own


def env_json(e: B.Envelope, box: Box, *, verdict: Optional[Tuple[str, float, str, int]] = None) -> Dict[str, Any]:
    """The row a client shows. Everything DISPLAYED goes through `safe.neutralise` (bidi controls, zero-width and other
    invisible formatting) and the sender carries `display_domain` / `suspicious_domain` (look-alike or punycode domain);
    the stored envelope, `message_id` and the thread keys stay raw: they are what sending and threading use."""
    v = verdict or verdict_of(e, box)
    dv = safe.domain_view(e.from_addr)
    n = lambda x: safe.neutralise(x, keep_newlines=False)  # noqa: E731
    row = {"id": e.id, "thread_id": e.thread_id, "from": {"name": n(e.from_name), "addr": n(e.from_addr), **dv},
           "to": _addr_list(e.to), "cc": _addr_list(e.cc),
           "subject": n(e.subject), "snippet": n(e.snippet), "date": e.date, "flags": _flags(e), "has_att": e.has_attachment,
           "size": e.size, "attachments": [{"id": a.id, "name": n(a.name), "size": a.size, "mime": a.mime} for a in e.attachments],
           "containers": e.containers, "triage": {"label": v[0], "reason": v[2], "layer": v[3]},
           "message_id": e.message_id, "in_reply_to": e.in_reply_to, "list_id": e.list_id}
    if e.bcc and _sent_by_owner(e, box):
        row["bcc"] = _addr_list(e.bcc)             # a Bcc the provider kept in a message the person SENT; never shown on received mail
    return row



def filemail_container(box: Box) -> str:
    """The container a mailbox's «inbox» is in its store: `INBOX`, or `import` for an archive from a file."""
    return "import" if getattr(box, "is_file", False) else "INBOX"


def _synced(st: Optional[S.MailStore]) -> bool:
    return st is not None and bool(st.get_state("cursor"))


def _open_store(box: Box) -> Optional[S.MailStore]:
    if mode_of(box)[0] not in ("index", "full"):
        return None
    try:
        return store_for(box)
    except crypto.StoreUnavailable:
        return None


async def list_messages(*a: Any, **k: Any) -> Dict[str, Any]:
    return safe.annotate(await _list_messages(*a, **k))


async def _list_messages(box: Box, *, container: Optional[str], view: Optional[str], q: str, unread: bool,
                        cursor: Optional[str], limit: int, provider: bool = False) -> Dict[str, Any]:
    from . import query as Q
    be = backend_for(box)
    mode, _why = mode_of(box)
    st = await asyncio.to_thread(_open_store, box)
    if st is not None:
        if _synced(st):
            await sync(box)                                  # throttled: at most once a minute per mailbox
        else:
            kick(box)
    status = status_of(st) if st is not None else {"state": "live"}
    if st is not None and st.att_enabled():
        from . import atext_run
        atext_run.kick(box, st)                              # a few attachments per list, in the background, if the person switched it on
    served = (container if container is not None else "INBOX")
    if q.strip():
        return await _search(box, be, st, Q.parse(q), served, unread, cursor, limit, provider, status)
    if view == "needs_reply" and st is None:
        return {"items": [], "next_cursor": None, "source": "provider", "unavailable": "needs_index", "status": status}
    if st is not None and _synced(st) and served == "INBOX":
        key = f"store|{view}|{unread}"
        cur = B.read_cursor(cursor, key)
        items, nxt = await asyncio.to_thread(lambda: st.list(container=None if getattr(box, "is_file", False) else "INBOX", view=view, unread=unread, cursor=cur, limit=limit))
        return {"items": items, "next_cursor": B.make_cursor(key, nxt) if nxt else None, "source": "store",
                "stale": status.get("state") == "error", "status": status}
    # the provider answers: live mode, an index mailbox not filled yet, or a folder the store does not keep
    scope = B.Scope(container=(served or None) if container != "" else None, unread_only=unread)
    want = max(1, min(limit, 100))
    items: List[Dict[str, Any]] = []
    nxt = cursor
    for _ in range(4 if view else 1):                       # a view filter may need more than one provider page
        page = await be.list(scope, nxt, want if not view else 50)
        for e in page.items:
            j = env_json(e, box)
            if view is None or _in_view(j, view):
                items.append(j)
        nxt = page.next_cursor
        if not nxt or len(items) >= want:
            break
    return {"items": items[:want], "next_cursor": nxt, "source": "provider", "status": status}


def _in_view(j: Dict[str, Any], view: str) -> bool:
    if view in ("people", "transactional", "notification", "newsletter", "promo", "spam", "unknown"):
        return j["triage"]["label"] == view
    if view == "attachments":
        return bool(j["has_att"])
    if view == "unread":
        return "seen" not in j["flags"]
    return True


def coverage_of(st: S.MailStore) -> Dict[str, Any]:
    """What a search over the store can and cannot see: `complete` is true once a backfill has read the whole mailbox
    (the UI says «searched N messages back to <date>» and offers «search the provider too» while it is false)."""
    n, lo = st.meta.execute("SELECT COUNT(*), MIN(NULLIF(date,0)) FROM message").fetchone()
    return {"complete": st.get_state("archive_done") == "1", "stored": int(n), "oldest": S._ts_iso(lo) if lo else None,
            "gaps": int(st.get_state("archive_gaps", "0") or 0), "sync_gaps": int(st.get_state("sync_gaps", "0") or 0),
            "sync_gap_reasons": _json(st.get_state("gap_reasons"), {})}


async def _search(box: Box, be: Any, st: Optional[S.MailStore], q: Any, container: str, unread: bool,
                  cursor: Optional[str], limit: int, provider: bool, status: Dict[str, Any]) -> Dict[str, Any]:
    """The store answers when it can say everything the query asks (words, `from:`, `subject:`, `has:attachment`,
    `is:unread`, `before:`/`after:`); `to:` and a folder other than the Inbox go to the provider, as does a mailbox with
    no index (`search_index=off`) or a person who asked for the provider too."""
    from . import query as Q
    words, senders, subjects = Q.fts_parts(q)
    files = Q.filename_terms(q)
    att = Q.att_terms(q)
    if att and not (st is not None and st.att_enabled()):
        # a provider cannot search inside attachments: say so instead of answering with something else
        return {"items": [], "next_cursor": None, "source": "store", "status": status, "attachment_text": {"state": "off"}}
    store_ok = (st is not None and _synced(st) and not provider and not q.to and (q.container in (None, "INBOX"))
                and container in ("", "INBOX") and (st.fts is not None or not (words or senders or subjects or files)))
    if att and not store_ok:
        return {"items": [], "next_cursor": None, "source": "store", "status": status, "attachment_text": {"state": "unavailable"}}
    if store_ok:
        key = "storesearch|" + repr(q) + f"|{unread}"
        cur = B.read_cursor(cursor, key)
        if words or senders or subjects or files or att:
            # ONE statement over the whole stored archive (no cap on matches, newest first, keyset paging)
            got = await asyncio.to_thread(lambda: st.search_page(words, sender=senders, subject=subjects, filename=files, unread=unread or q.unread,
                                                                 has_att=q.has_attachment, after=q.after, before=q.before,
                                                                 cursor=cur, limit=limit, att_words=att))
        else:
            got = None
        if got is None:
            got = await asyncio.to_thread(lambda: st.list(container=None, unread=unread or q.unread, cursor=cur, limit=limit,
                                                          has_att=q.has_attachment, after=q.after, before=q.before))
        items, nxt = got
        return {"items": items, "next_cursor": B.make_cursor(key, nxt) if nxt else None, "source": "store", "status": status,
                "coverage": await asyncio.to_thread(coverage_of, st)}
    if q.container is None and container not in ("", "INBOX"):
        q.container = container
    page = await be.search(q, cursor, max(1, min(limit, 100)))
    items = [env_json(e, box) for e in page.items]
    return {"items": items, "next_cursor": page.next_cursor, "source": "provider", "status": status}


async def folders_view(box: Box) -> Dict[str, Any]:
    be = backend_for(box)
    st = await asyncio.to_thread(_open_store, box)
    folders = await be.folders()
    counts = await asyncio.to_thread(st.counts, filemail_container(box)) if st is not None and _synced(st) else None
    cont = [{"id": f.id, "name": f.name, "role": f.role, "kind": f.kind, "unread": f.unread, "total": f.total} for f in folders]
    if counts:
        for c in cont:
            if c["role"] == "inbox":
                c["unread"], c["total"] = counts["unread"], counts["messages"]
    views = [{"id": v, "count": counts["views"][v] if counts else None, "available": counts is not None or v not in ("needs_reply",)}
             for v in S.VIEWS]
    return {"containers": cont, "views": views}


_CACHE: Dict[Tuple[str, str, str], Tuple[float, B.Message]] = {}
CACHE_TTL_S, CACHE_MAX = 300.0, 100


async def _from_blob(box: Box, mid: str) -> Optional[B.Message]:
    """`full` mode: the message is read from the person's own copy, offline, when the blob is there."""
    if mode_of(box)[0] != "full":
        return None
    st = await asyncio.to_thread(_open_store, box)
    raw = await asyncio.to_thread(st.get_blob, mid) if st is not None else None
    if raw is None:
        return None
    return await asyncio.to_thread(_parse_blob, raw, mid, await asyncio.to_thread(st.get, mid))


def _parse_blob(raw: bytes, mid: str, row: Optional[Dict[str, Any]]) -> B.Message:
    from .adapters import mime as M
    text, html, atts, inline, hdrs, _parts = M.body_parts(raw)
    fname, faddr = M.from_parts(hdrs.get("from", ""))
    row = row or {}
    env = B.Envelope(id=mid, thread_id=str(row.get("thread_id") or ""), from_name=fname, from_addr=faddr, to=M.addrs(hdrs.get("to", "")),
                     cc=M.addrs(hdrs.get("cc", "")), bcc=M.addrs(hdrs.get("bcc", "")), subject=hdrs.get("subject", ""),
                     date=str(row.get("date") or "") or M.iso_date(hdrs.get("date", "")),      # the arrival, like the list; `sent_at` has the header
                     seen="seen" in (row.get("flags") or []), flagged="flagged" in (row.get("flags") or []), attachments=atts,
                     has_attachment=bool(atts), containers=list(row.get("containers") or []), size=len(raw),
                     message_id=hdrs.get("message-id", ""), in_reply_to=hdrs.get("in-reply-to", ""), list_id=hdrs.get("list-id", ""))
    return B.Message(env, text, html, atts, hdrs, inline)


async def _message(box: Box, mid: str) -> B.Message:
    key = (box.user, box.id, mid)
    hit = _CACHE.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_TTL_S:
        return hit[1]
    m = await _from_blob(box, mid) or await backend_for(box).message(mid, fetch="text")
    now = time.monotonic()
    for k in [k for k, v in _CACHE.items() if now - v[0] > CACHE_TTL_S]:
        _CACHE.pop(k, None)
    while len(_CACHE) >= CACHE_MAX:
        _CACHE.pop(next(iter(_CACHE)), None)
    _CACHE[key] = (now, m)
    return m


def evict(user: str) -> None:
    for k in [k for k in _CACHE if k[0] == user]:
        _CACHE.pop(k, None)


def body_of(m: B.Message, *, collapse: bool = True) -> Tuple[str, int]:
    """(cleaned text, links touched) through the §940 cleaner; the plain part wins, HTML is the fallback."""
    from .. import mail_text
    if not mail_text.enabled():
        return safe.neutralise(mail_text.body_text(m.text or m.html or "", raw=True)), 0
    rep = mail_text.clean_mail_text_report(m.text or None, None if m.text else m.html, collapse_quotes=collapse)
    return safe.neutralise(rep.text), sum(1 for c in rep.links if c.kind in ("unwrapped", "shortened", "dropped"))


def _msg_json(m: B.Message, box: Box, *, text: bool = True, quotes: bool = False) -> Dict[str, Any]:
    e = m.envelope
    out = env_json(e, box)
    out["attachments"] = [{"id": a.id, "name": safe.neutralise(a.name, keep_newlines=False), "size": a.size, "mime": a.mime, "state": "available"} for a in m.attachments]
    out["has_att"] = bool(m.attachments)
    out["has_html"] = bool(m.html)
    from .adapters import mime as M
    out["sent_at"] = M.iso_date(m.headers.get("date", "")) or None     # the sender's own Date header; `date` is the arrival
    out["list_id"] = m.headers.get("list-id", e.list_id)
    if text:
        out["text"], out["links_changed"] = body_of(m, collapse=not quotes)
    from . import unsub
    if unsub.enabled():                                  # M9 4: only a flag, and only whether the message offers a way out
        o = unsub.offer(m.headers)
        out["unsubscribe"] = bool(o["methods"] or o["link_only"])
    return out


async def message_view(box: Box, mid: str, *, quotes: bool = False) -> Dict[str, Any]:
    return _msg_json(await _message(box, mid), box, quotes=quotes)


async def thread_view(*a: Any, **k: Any) -> Dict[str, Any]:
    return safe.annotate(await _thread_view(*a, **k))


async def _thread_view(box: Box, tid: str, open_ids: List[str]) -> Dict[str, Any]:
    """The conversation, from the PROVIDER first (it has the owner's own replies in every folder), and from the store
    when the provider cannot be reached (offline reading of an index mailbox)."""
    st = await asyncio.to_thread(_open_store, box)
    stale = False
    try:
        msgs = [env_json(e, box) for e in await backend_for(box).thread(tid)]
    except B.MailError as e:
        rows = await asyncio.to_thread(st.thread, tid) if st is not None and _synced(st) else []
        if not rows or e.code in ("mail.not_found", "mail.bad_cursor"):
            raise
        msgs, stale = rows, not getattr(box, "is_file", False)                 # an archive has no «online»: its store IS the answer
    msgs = msgs[-40:]
    truncated = len(msgs) >= 40
    want = set(open_ids) | ({msgs[-1]["id"]} if msgs else set())
    want = {i for i in want if any(m["id"] == i for m in msgs)}
    try:
        opened = await asyncio.gather(*(_message(box, i) for i in list(want)[:6]))
    except B.MailError:
        if not stale:
            raise
        opened = []                                                  # offline: the list of the thread, no bodies
    by = {m.envelope.id: m for m in opened}
    for j in msgs:
        m = by.get(j["id"])
        if m is not None:
            full = _msg_json(m, box)
            j.update(text=full["text"], links_changed=full["links_changed"], attachments=full["attachments"],
                     has_att=full["has_att"], has_html=full["has_html"])
            if "unsubscribe" in full:
                j["unsubscribe"] = full["unsubscribe"]
        else:
            j.update(text=None)
    return {"messages": msgs, "truncated": truncated, "stale": stale}


INVITE_CAP = 262_144


def invites_enabled() -> bool:
    return (os.getenv("MAIL_INVITES_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


def invite_answers_enabled() -> bool:
    """Answering an invitation (M9 1b) is a second flag, next to `MAIL_INVITES_ENABLED`: it makes a draft that a person then sends."""
    return invites_enabled() and (os.getenv("MAIL_INVITE_ANSWERS_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


async def _invite_parts(box: Box, mid: str) -> Tuple[Any, List[bytes]]:
    """(the message, the bytes of its calendar parts that fit the cap, at most two): the same attachment path for the view and the answer."""
    m = await _message(box, mid)
    cands = [a for a in m.attachments if (a.mime or "").lower() in ("text/calendar", "application/ics") or (a.name or "").lower().endswith(".ics")]
    out: List[bytes] = []
    for a in cands[:2]:
        try:
            _att, data = await attachment_bytes(box, mid, a.id, INVITE_CAP)
        except B.MailError as e:
            if e.code == "mail.attachment_too_large":
                continue
            raise
        out.append(data)
    return m, out


async def invite_view(box: Box, mid: str) -> Dict[str, Any]:
    """The calendar invitation a message carries, for display only (M9 slice 1a): `{"invite": {...}}` or `{"invite": null}`.
    Reads the message's own calendar part through the same attachment path; nothing is fetched, answered or saved."""
    from . import invite as I
    _m, parts = await _invite_parts(box, mid)
    mine = [box.address] if box.address else []
    for data in parts:
        got = I.parse(data, mine=mine)
        if got:
            return {"invite": got}
    return {"invite": None}


async def html_view(box: Box, mid: str) -> Optional[Dict[str, Any]]:
    from . import sanitize
    m = await _message(box, mid)
    if not m.html:
        return None
    return sanitize.document(m.html, m.inline)


async def source_view(box: Box, mid: str) -> Dict[str, Any]:
    from .. import himalaya as H
    m = await _message(box, mid)
    keep = ("from", "to", "cc", "date", "subject", "message-id", "in-reply-to", "references", "list-id", "reply-to", "return-path")
    return {"headers": {k: v for k, v in m.headers.items() if k in keep}, "text": m.text or H.html_to_text(m.html or "")}


async def _blob_raw(box: Box, mid: str) -> Optional[bytes]:
    if mode_of(box)[0] != "full":
        return None
    st = await asyncio.to_thread(_open_store, box)
    return await asyncio.to_thread(st.get_blob, mid) if st is not None else None


async def attachment_bytes(box: Box, mid: str, aid: str, cap: int) -> Tuple[B.Attachment, bytes]:
    m = await _message(box, mid)
    att = next((a for a in m.attachments if a.id == aid), None)
    if att is None:
        raise B.MailError("mail.not_found", "unknown attachment")
    buf, n = [], 0
    blob = await _blob_raw(box, mid)
    if blob is not None:                                              # `full`: from the person's own copy
        from .adapters import mime as M
        _t, _h, _a, _i, _hd, parts = M.body_parts(blob)
        idx = int(aid[1:]) if aid[1:].isdigit() else -1
        data = (parts[idx].get_payload(decode=True) or b"") if 0 <= idx < len(parts) else b""
        if len(data) > cap:
            raise B.MailError("mail.attachment_too_large", "this attachment is over the size limit")
        return att, data
    async for chunk in backend_for(box).attachment(mid, aid):
        n += len(chunk)
        if n > cap:
            raise B.MailError("mail.attachment_too_large", "this attachment is over the size limit")
        buf.append(chunk)
    return att, b"".join(buf)


async def usage_view(box: Box) -> Dict[str, Any]:
    st = await asyncio.to_thread(_open_store, box)
    mode, why = mode_of(box)
    if st is None:
        return {"mode": mode, "messages": 0, "bytes": {"metadata": 0, "search_index": 0}, "reason": why}
    u = await asyncio.to_thread(st.usage)
    return {"mode": mode, **u, "status": status_of(st)}
