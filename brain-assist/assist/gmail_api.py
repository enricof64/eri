# SPDX-License-Identifier: MPL-2.0
"""Gmail through the Google connection the person already made for the calendar: READ ONLY (SPEC §824).

A person who pressed «Connect Google» and ticked «Read my Gmail» has a mailbox here, next to the IMAP ones,
with no app password. This module is the whole Gmail side of that:

* `GmailReadClient`: a THIN client that can only read. It has no way to build anything but a GET, and it
  refuses (before the network) any path that is not one of the read endpoints below (an attachment's bytes,
  `messages.attachments.get`, is one of them: `gmail.readonly` covers it, SPEC §860). There is no modify,
  trash, send, draft, import, insert, watch or batch call anywhere in this file, and a test fails if one
  appears (AST scan + a mock transport that rejects every non-GET and every write path).
* `GmailApiBackend`: list / get / history / labels on top of it, delivering the SAME shapes the rest of mail
  already consumes: `mail_triage.Msg` (headers + Gmail's own verdict as labels, categories and folder),
  `himalaya.Envelope` and `himalaya.Message` (so `mail_search`, `mail_read`, `mail_triage` and the triage job
  need no second code path).

Secrets: the refresh token never reaches this process. eri-brain-api renews it and hands out an access token of
about an hour per call (`POST /v1/internal/google/mail/<user>/<account>/token`); it lives in memory only and is
never logged. Mail text is DATA: callers wrap it as untrusted before the model sees it.

Quota friendliness without the batch endpoint: Gmail's batch is a multipart POST, which this module must never
issue. Instead: bounded concurrency (`GMAIL_API_CONCURRENCY`, default 8, in flight), `maxResults` paging, `format=metadata` with only the
headers triage needs (never `format=full` outside an explicit read), `fields` masks, and exponential backoff
with jitter and `Retry-After` on 429 and on 403 `rateLimitExceeded` / `userRateLimitExceeded`. A throttle seen by
one request pauses ALL the requests of that client (a shared cool-down), and a bulk scan has a time budget: when
Google keeps refusing it stops and returns what it has (`metadata_many(..., partial=True)`), so a year-long scan
degrades instead of failing the whole job.
"""
from __future__ import annotations

import asyncio
import base64
import logging
import os
import random
import re
import time
from datetime import date, datetime, timedelta, timezone
from email.utils import getaddresses
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import httpx

from . import gmail_token, google_mcp, himalaya, mail_triage
from .gmail_errors import (ApiDisabled, GmailError, HistoryGone, NeedsReauth, NotEnabled, NotFound,  # noqa: F401
                           MessageForbidden, RateLimited, ScopeMissing)

log = logging.getLogger("brain-assist.gmail")

API = "https://gmail.googleapis.com/gmail/v1/users/me"
# The ONLY paths this client will request (relative to API). Everything else is refused before the network.
READ_PATHS = (re.compile(r"^/messages$"), re.compile(r"^/messages/[A-Za-z0-9_-]{1,64}$"),
              # one attachment's bytes (users.messages.attachments.get, a GET; gmail.readonly covers it)
              re.compile(r"^/messages/[A-Za-z0-9_-]{1,64}/attachments/[A-Za-z0-9_-]{1,4096}$"),
              # one thread's messages (users.threads.get, a GET): ERI Mail's thread view (SPEC §941.2.1). `/threads/<id>/modify`
              # and every other thread verb still fail the pattern.
              re.compile(r"^/threads/[A-Za-z0-9_-]{1,64}$"),
              re.compile(r"^/history$"), re.compile(r"^/labels$"), re.compile(r"^/profile$"))
def _env_int(name: str, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(os.getenv(name) or default)))
    except ValueError:
        return default


CONCURRENCY = _env_int("GMAIL_API_CONCURRENCY", 8, 1, 16)
BULK_ROUNDS = 3                    # extra tries (with longer pauses) a bulk metadata read gives a throttled message
BULK_BUDGET_S = _env_int("GMAIL_BULK_BUDGET_S", 120, 5, 900)   # a bulk scan stops being patient after this long
MAX_ATTEMPTS = 4
RATE_REASONS = {"rateLimitExceeded", "userRateLimitExceeded"}
RATE_STATUSES = {"RESOURCE_EXHAUSTED"}       # Google's canonical status for a quota answer, when `errors[].reason` is missing
# This many failed reads IN A ROW (any success resets it) mean the whole mailbox is throttled (or refused), not one message.
FAIL_STREAK = _env_int("GMAIL_FAIL_STREAK", 20, 3, 500)
MAX_GAP_IDS = 500
ID_RX = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
ATT_RX = re.compile(r"^[A-Za-z0-9_-]{1,4096}$")           # Gmail's attachment ids are long opaque tokens
# Gmail ids are hex; these are action names that sit where an id would (`/messages/send`): never an id here.
NOT_AN_ID = {"send", "import", "insert", "batchmodify", "batchdelete", "trash", "untrash", "modify", "attachments",
             "watch", "stop", "drafts"}

# The headers triage and the tools read (the same list himalaya asks for).
META_HEADERS = tuple(himalaya.HEADERS) + ("Bcc",)
SYSTEM_LABELS = {"inbox": "INBOX", "spam": "SPAM", "sent": "SENT", "starred": "STARRED", "important": "IMPORTANT",
                 "unread": "UNREAD", "drafts": "DRAFT", "trash": "TRASH"}
CATEGORIES = {"CATEGORY_PROMOTIONS": "promotions", "CATEGORY_SOCIAL": "social", "CATEGORY_UPDATES": "updates",
              "CATEGORY_FORUMS": "forums"}                      # CATEGORY_PERSONAL is just «primary»


def http_client() -> httpx.AsyncClient:
    """Overridable in tests (a client with a MockTransport)."""
    return httpx.AsyncClient(timeout=20, follow_redirects=False)


async def _sleep(s: float) -> None:
    await asyncio.sleep(s)


def _jitter(s: float) -> float:
    """Up to +25% on top, so parallel retries do not come back in lockstep."""
    return s * (1.0 + random.random() * 0.25)


def _reason(r: httpx.Response) -> str:
    try:
        e = r.json().get("error") or {}
    except (ValueError, AttributeError):
        return ""
    errs = e.get("errors") or []
    reason = str(errs[0].get("reason") or "") if errs and isinstance(errs[0], dict) else ""
    for d in e.get("details") or []:
        if isinstance(d, dict) and d.get("reason") in ("SERVICE_DISABLED", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"):
            return {"SERVICE_DISABLED": "accessNotConfigured",
                    "ACCESS_TOKEN_SCOPE_INSUFFICIENT": "insufficientPermissions"}[d["reason"]]
    return reason


def _google_error(r: httpx.Response) -> Tuple[str, str]:
    """(reason, status) of a Google error body, both reduced to a short safe token: they are logged and shown."""
    reason = _reason(r)
    try:
        st = str((r.json().get("error") or {}).get("status") or "")
    except (ValueError, AttributeError):
        st = ""
    clean = lambda x: re.sub(r"[^A-Za-z0-9_.-]", "", x)[:40]            # noqa: E731
    return clean(reason), clean(st)


_OPS = ((READ_PATHS[0], "list"), (READ_PATHS[1], "get"), (READ_PATHS[2], "attachment"), (READ_PATHS[3], "thread"),
        (READ_PATHS[4], "history"), (READ_PATHS[5], "labels"), (READ_PATHS[6], "profile"))
_LOGGED: Dict[Tuple[int, str, str], float] = {}
LOG_EVERY_S = 60.0
MAX_STAT_KEYS = 64


def op_of(path: str) -> str:
    """The operation a request path is (list/get/…): never the path itself, which carries a message id."""
    for rx, name in _OPS:
        if rx.match(path):
            return name
    return "other"


def _noted(stats: Counter, op: str, status: int, reason: str) -> None:
    """Count one failed answer per (operation, status, reason) and log it at most once a minute per distinct triple.
    Never an id, an address, a subject, a token or a body."""
    key = (op, status, reason or "-")
    if key in stats or len(stats) < MAX_STAT_KEYS:
        stats[key] += 1
    k2 = (status, reason or "-", op)
    now = time.monotonic()
    if now - _LOGGED.get(k2, -1e9) >= LOG_EVERY_S:
        if len(_LOGGED) > 256:
            _LOGGED.clear()
        _LOGGED[k2] = now
        log.warning("gmail: HTTP %s reason=%s on %s", status, reason or "-", op)


class _Tripped(Exception):
    """Internal: the streak limit was reached while a read waited for the concurrency slot."""


class Gaps:
    """Messages one operation could not read, for the caller to record: counts per stable code, and (capped) ids."""

    def __init__(self) -> None:
        self.counts: Counter = Counter()
        self.ids: List[Tuple[str, str]] = []

    def note(self, mid: str, code: str) -> None:
        self.counts[code] += 1
        if len(self.ids) < MAX_GAP_IDS:
            self.ids.append((mid, code))

    def take(self) -> Tuple[Dict[str, int], List[Tuple[str, str]]]:
        out = (dict(self.counts), list(self.ids))
        self.counts, self.ids = Counter(), []
        return out


# ── the unit budget (ERI Mail M3) ────────────────────────────────────────────
# Google counts quota in units: 6 000 per minute per user (the roadmap's sources table). A mailbox that shares that quota with the
# person's phone and other apps must not be able to spend all of it, so every read is charged BEFORE it is sent, per (user,
# account), at module level (every client of one account in this process shares one budget; the worker and the chat process are
# two processes and each keeps its own, so the default leaves each well under half).
UNIT_COST = {"list": 5, "get": 20, "get_full": 60, "attachment": 5, "thread": 10, "history": 2, "labels": 1, "profile": 1}
UNITS_PER_MIN = 0 if (os.getenv("GMAIL_UNITS_PER_MIN") or "").strip() == "0" else _env_int("GMAIL_UNITS_PER_MIN", 3000, 60, 6000)   # 0 = no budget
UNIT_WAIT_S = _env_int("GMAIL_UNIT_WAIT_S", 30, 1, 600)        # longest a single read waits for budget before it gives up


def unit_cost(op: str, params: Optional[List[Tuple[str, Any]]]) -> int:
    if op == "get" and any(k == "format" and v in ("full", "raw") for k, v in (params or [])):
        return UNIT_COST["get_full"]
    return UNIT_COST.get(op, 5)


class UnitBudget:
    """A token bucket of Gmail quota units: `per_min` units refill every minute, a burst of up to half a minute of them is
    allowed. `take` waits (up to `max_wait` seconds) for the units and says False when they would not come in time, so the
    caller reports a quota pause instead of sending a request that Google would answer with 429 (which also costs)."""

    def __init__(self, per_min: int, clock=time.monotonic):
        self.per_min = float(per_min)                    # 0 = unlimited: it only counts
        self.cap = max(60.0, self.per_min / 2)
        self._clock = clock
        self._level = self.cap
        self._stamp = clock()
        self.spent = 0                                   # units charged since this budget was made (for the status view)
        self.waited = 0.0

    def _refill(self) -> None:
        if not self.per_min:
            return
        now = self._clock()
        self._level = min(self.cap, self._level + (now - self._stamp) * self.per_min / 60.0)
        self._stamp = now

    def wait_for(self, units: int) -> float:
        """Seconds until `units` are available (0 = now)."""
        if not self.per_min:
            return 0.0
        self._refill()
        return 0.0 if self._level >= units else (units - self._level) * 60.0 / self.per_min

    def charge(self, units: int) -> None:
        self._refill()
        self._level -= units                             # may go negative: the next caller waits for the debt
        self.spent += units

    def state(self) -> Dict[str, Any]:
        self._refill()
        return {"units_per_min": int(self.per_min), "available": int(self._level), "spent": self.spent}


_BUDGETS: Dict[Tuple[str, str], UnitBudget] = {}


def budget_for(user: str, account_id: str) -> UnitBudget:
    key = (user, account_id)
    if key not in _BUDGETS:
        if len(_BUDGETS) > 256:
            _BUDGETS.clear()
        _BUDGETS[key] = UnitBudget(UNITS_PER_MIN)
    return _BUDGETS[key]


# ── the thin, read-only client ───────────────────────────────────────────────

class GmailReadClient:
    """GET only. The one place that talks to Gmail."""

    def __init__(self, user: str, account_id: str):
        self.user, self.account_id = user, account_id
        self.stats: Counter = Counter()     # (operation, HTTP status, reason) -> failed answers, for the status view
        self._cool_until = 0.0              # monotonic time before which nobody sends: Google said slow down
        self.budget = budget_for(user, account_id)

    def _cool(self, wait: float) -> None:
        self._cool_until = max(self._cool_until, time.monotonic() + wait)

    async def _pay(self, units: int) -> None:
        """Charge the account's unit budget before a request goes out; wait for it if it is empty, up to `UNIT_WAIT_S`."""
        wait = self.budget.wait_for(units)
        if wait > UNIT_WAIT_S:
            _noted(self.stats, "budget", 0, "unit_budget")
            raise RateLimited("the Gmail quota budget of this account is used up for now: try again in a minute")
        if wait > 0:
            self.budget.waited += wait
            await _sleep(wait)
        self.budget.charge(units)

    async def _get(self, path: str, params: Optional[List[Tuple[str, Any]]] = None) -> Dict[str, Any]:
        # an action name (`send`, `trash`...) where an id would be is never an id: check the id segments, not only the last
        if not any(rx.match(path) for rx in READ_PATHS) or any(x.lower() in NOT_AN_ID for x in path.split("/")[2::2]):
            raise GmailError("refused: not a read endpoint")
        delay, refreshed = 1.0, False
        op = op_of(path)
        for i in range(MAX_ATTEMPTS):
            if i == 0 and self._cool_until > time.monotonic():
                await _sleep(self._cool_until - time.monotonic())
            await self._pay(unit_cost(op, params))
            tok = await gmail_token.fetch_token(self.user, self.account_id, fresh=refreshed)
            try:
                async with http_client() as cl:
                    r = await cl.request("GET", API + path, params=params or None,
                                         headers={"Authorization": f"Bearer {tok}"})
            except httpx.HTTPError as e:
                _noted(self.stats, op, 0, "network")
                if i == MAX_ATTEMPTS - 1:
                    raise GmailError(f"Google could not be reached ({type(e).__name__})")
                await _sleep(delay)
                delay *= 2
                continue
            if r.status_code == 200:
                return r.json()
            if r.status_code == 401:
                gmail_token.forget_token(self.user, self.account_id)
                if refreshed:
                    raise NeedsReauth("Google no longer accepts this connection: reconnect it")
                refreshed = True
                continue
            reason, gstatus = _google_error(r)
            _noted(self.stats, op, r.status_code, reason or gstatus)
            rate = r.status_code == 429 or (r.status_code == 403 and (reason in RATE_REASONS or gstatus in RATE_STATUSES))
            if rate or r.status_code in (500, 502, 503, 504):
                if i == MAX_ATTEMPTS - 1:
                    raise RateLimited("Google asked to slow down: try again in a minute") if rate \
                        else GmailError("Gmail is unavailable")
                try:
                    wait = float(r.headers.get("Retry-After") or 0)
                except ValueError:
                    wait = 0.0
                pause = min(_jitter(max(wait, delay)), 60.0)
                if rate:
                    self._cool(pause)
                await _sleep(pause)
                delay *= 2
                continue
            if r.status_code == 403:
                if reason == "accessNotConfigured":
                    raise ApiDisabled("the Gmail API is not enabled in the Google Cloud project of this install: "
                                      "the operator must enable it (docs/operate/google-gmail.md)")
                if reason == "insufficientPermissions":
                    raise ScopeMissing("Google did not grant mail access: reconnect and tick the mail box")
                if op == "get":                       # a 403 that is not a throttle, a scope or a disabled API: this message
                    raise MessageForbidden("Google does not allow reading this message")
                raise GmailError("Google does not allow reading this")
            if r.status_code == 404:
                raise NotFound("not found")
            raise GmailError(f"Gmail answered {r.status_code}")
        raise GmailError("Gmail is unavailable")

    # the whole surface, each a single GET
    async def profile(self) -> Dict[str, Any]:
        return await self._get("/profile", [("fields", "emailAddress,historyId,messagesTotal,threadsTotal")])

    async def labels_list(self) -> Dict[str, Any]:
        return await self._get("/labels", [("fields", "labels(id,name,type)")])

    async def messages_list(self, *, q: str = "", label_ids: Iterable[str] = (), page_token: str = "",
                            max_results: int = 100, include_spam_trash: bool = False) -> Dict[str, Any]:
        p: List[Tuple[str, Any]] = [("maxResults", max(1, min(int(max_results), 500))),
                                    ("fields", "messages(id,threadId),nextPageToken,resultSizeEstimate")]
        if q:
            p.append(("q", q))
        p += [("labelIds", x) for x in label_ids]
        if page_token:
            p.append(("pageToken", page_token))
        if include_spam_trash:
            p.append(("includeSpamTrash", "true"))
        return await self._get("/messages", p)

    async def message_metadata(self, mid: str) -> Dict[str, Any]:
        if not ID_RX.match(mid or "") or mid.lower() in NOT_AN_ID:
            raise GmailError("invalid message id")
        p: List[Tuple[str, Any]] = [("format", "metadata"),
                                    ("fields", "id,threadId,labelIds,snippet,internalDate,historyId,sizeEstimate,"
                                               "payload(mimeType,headers)")]
        p += [("metadataHeaders", h) for h in META_HEADERS]
        return await self._get(f"/messages/{mid}", p)

    async def message_full(self, mid: str) -> Dict[str, Any]:
        """ONLY for an explicit read of one message."""
        if not ID_RX.match(mid or "") or mid.lower() in NOT_AN_ID:
            raise GmailError("invalid message id")
        return await self._get(f"/messages/{mid}", [("format", "full")])

    async def message_raw(self, mid: str) -> Dict[str, Any]:
        """The RFC 5322 bytes of one message, base64url in `raw` (`format=raw`, still a GET): ERI Mail's «View original»
        and, later, the `full` copy (SPEC §941.2.1). ONLY for an explicit read."""
        if not ID_RX.match(mid or "") or mid.lower() in NOT_AN_ID:
            raise GmailError("invalid message id")
        return await self._get(f"/messages/{mid}", [("format", "raw"), ("fields", "id,raw,sizeEstimate")])

    async def thread_metadata(self, tid: str) -> Dict[str, Any]:
        """The messages of one thread, metadata only (the thread view of ERI Mail)."""
        if not ID_RX.match(tid or "") or tid.lower() in NOT_AN_ID:
            raise GmailError("invalid thread id")
        p: List[Tuple[str, Any]] = [("format", "metadata"),
                                    ("fields", "id,messages(id,threadId,labelIds,snippet,internalDate,historyId,"
                                               "sizeEstimate,payload(mimeType,headers))")]
        p += [("metadataHeaders", h) for h in META_HEADERS]
        return await self._get(f"/threads/{tid}", p)

    async def attachment(self, mid: str, attachment_id: str) -> Dict[str, Any]:
        """One attachment of a message: {size, data} with `data` base64url. ONLY for an explicit save."""
        if not ID_RX.match(mid or "") or mid.lower() in NOT_AN_ID or not ATT_RX.match(attachment_id or ""):
            raise GmailError("invalid message or attachment id")
        return await self._get(f"/messages/{mid}/attachments/{attachment_id}", [("fields", "size,data")])

    async def history_list(self, start_history_id: str, *, page_token: str = "", label_id: str = "",
                           max_results: int = 500) -> Dict[str, Any]:
        p: List[Tuple[str, Any]] = [("startHistoryId", start_history_id), ("maxResults", max_results),
                                    ("historyTypes", "messageAdded"), ("historyTypes", "messageDeleted"),
                                    ("historyTypes", "labelAdded"), ("historyTypes", "labelRemoved")]
        if label_id:
            p.append(("labelId", label_id))
        if page_token:
            p.append(("pageToken", page_token))
        try:
            return await self._get("/history", p)
        except NotFound:
            raise HistoryGone("history is too old: do a full resync")


# ── Gmail → the shapes the rest of mail consumes ─────────────────────────────

def headers_of(d: Dict[str, Any]) -> Dict[str, str]:
    """Lower-cased names; a repeated header is joined (Received-like ones are not asked for anyway)."""
    out: Dict[str, str] = {}
    for h in ((d.get("payload") or {}).get("headers")) or []:
        k = str(h.get("name") or "").lower()
        if k:
            v = str(h.get("value") or "").strip()
            out[k] = (out[k] + " " + v).strip() if k in out else v
    return out


def msg_from_gmail(d: Dict[str, Any]) -> "mail_triage.Msg":
    """Gmail's own verdict as the free baseline for triage: SPAM → the `\\Spam` label and the `spam` folder,
    CATEGORY_* → the same category names the IMAP path reads from X-GM-RAW, IMPORTANT/STARRED as labels.
    In the IMAP path a spam message carries no categories (they come from All Mail only): same here."""
    ids = {str(x) for x in (d.get("labelIds") or [])}
    spam = "SPAM" in ids
    gm: Set[str] = set()
    for lid, name in (("SPAM", "\\Spam"), ("IMPORTANT", "\\Important"), ("STARRED", "\\Starred"),
                      ("TRASH", "\\Trash")):
        if lid in ids:
            gm.add(name)
    cats = set() if spam else {c for k, c in CATEGORIES.items() if k in ids}
    folder = "spam" if spam else "inbox" if "INBOX" in ids else "all"
    return mail_triage.Msg(headers=headers_of(d), gm_labels=gm, categories=cats, folder=folder,
                           thrid=str(d.get("threadId") or ""), uid=str(d.get("id") or ""))


def _iso(internal_ms: Any) -> str:
    try:
        return datetime.fromtimestamp(int(internal_ms) / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    except (TypeError, ValueError, OverflowError):
        return ""


def envelope_from_gmail(d: Dict[str, Any]) -> himalaya.Envelope:
    h = headers_of(d)
    (name, addr), = (getaddresses([h.get("from", "")])[:1] or [("", "")])
    ids = set(d.get("labelIds") or [])
    return himalaya.Envelope(
        id=str(d.get("id") or ""), subject=h.get("subject", ""), from_name=name, from_addr=addr.lower(),
        date=_iso(d.get("internalDate")) or h.get("date", ""), flags=[] if "UNREAD" in ids else ["seen"],
        has_attachment="multipart/mixed" in str((d.get("payload") or {}).get("mimeType") or "").lower())


def _decode(data: str) -> str:
    try:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
    except (ValueError, TypeError):
        return ""


def _walk(part: Dict[str, Any], plain: List[str], html: List[str], atts: List[str]) -> None:
    mt = str(part.get("mimeType") or "").lower()
    fn = str(part.get("filename") or "")
    body = part.get("body") or {}
    if fn:
        atts.append(fn[:120])
    elif mt == "text/plain" and body.get("data"):
        plain.append(_decode(body["data"]))
    elif mt == "text/html" and body.get("data"):
        html.append(_decode(body["data"]))
    for p in part.get("parts") or []:
        _walk(p, plain, html, atts)


def _b64bytes(data: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    except (ValueError, TypeError):
        return b""


def attachment_parts(d: Dict[str, Any]) -> List[Tuple[str, int, str, str]]:
    """[(filename, size, attachment id, inline data)] of a full message, in part order. A part is an attachment
    when it has a file name and either an attachment id or inline bytes (the same rule `_walk` uses for names)."""
    out: List[Tuple[str, int, str, str]] = []

    def walk(part: Dict[str, Any]) -> None:
        fn = str(part.get("filename") or "")
        body = part.get("body") or {}
        if fn and (body.get("attachmentId") or body.get("data")):
            try:
                size = int(body.get("size") or 0)
            except (TypeError, ValueError):
                size = 0
            out.append((fn[:120], size, str(body.get("attachmentId") or ""), str(body.get("data") or "")))
        for p in part.get("parts") or []:
            walk(p)
    walk(d.get("payload") or {})
    return out


def unique_name(name: str, taken: Dict[str, Any]) -> str:
    """`name`, or «name (2).ext», «name (3).ext»… when a file of that name is already in `taken`."""
    if name not in taken:
        return name
    stem, dot, ext = name.rpartition(".")
    stem, ext = (stem, dot + ext) if dot and stem else (name, "")
    n = 2
    while f"{stem} ({n}){ext}" in taken:
        n += 1
    return f"{stem} ({n}){ext}"


def message_from_gmail(d: Dict[str, Any]) -> himalaya.Message:
    """A full message → headers, a text body (plain preferred, HTML flattened) and attachment NAMES.
    Reading never downloads an attachment; only `GmailApiBackend.attachments` does (an explicit save)."""
    plain: List[str] = []
    html: List[str] = []
    atts: List[str] = []
    _walk(d.get("payload") or {}, plain, html, atts)
    body = "\n".join(plain).strip() or himalaya.html_to_text("\n".join(html)).strip() or str(d.get("snippet") or "")
    return himalaya.Message(headers=headers_of(d), body=body, attachments=atts)


def peek_from_gmail(d: Dict[str, Any]) -> himalaya.Message:
    """Metadata only: the headers and Gmail's snippet as the body (what triage needs, nothing more)."""
    return himalaya.Message(headers=headers_of(d), body=str(d.get("snippet") or ""), attachments=[])


# ── the backend ──────────────────────────────────────────────────────────────

def q_after(since: date) -> str:
    return "after:" + since.strftime("%Y/%m/%d")


class GmailApiBackend:
    """One person's one Gmail account, read only."""

    def __init__(self, user: str, account_id: str, *, email: str = "", client: Optional[GmailReadClient] = None):
        self.user, self.account_id, self.email = user, account_id, email
        self.c = client or GmailReadClient(user, account_id)
        self._sem = asyncio.Semaphore(CONCURRENCY)
        self._labels: Optional[Dict[str, str]] = None
        self.snippets: Dict[str, str] = {}
        self.notes: List[str] = []           # what a bulk scan gave up on (rate limit), for the job's result
        self.gaps = Gaps()                   # messages `metadata_isolated` skipped, for whoever finishes the operation

    # labels
    async def labels(self) -> Dict[str, str]:
        """{label id: name}; system labels keep their id as name."""
        if self._labels is None:
            d = await self.c.labels_list()
            self._labels = {str(x["id"]): str(x.get("name") or x["id"]) for x in d.get("labels") or [] if x.get("id")}
        return self._labels

    async def label_id(self, folder: str) -> Optional[str]:
        """`INBOX`/`SPAM`/`SENT`/... or the name of one of the person's labels → a label id; `all` → None."""
        f = (folder or "").strip()
        if f.lower() in ("", "all", "all mail", "tutti", "*"):
            return None
        if f.lower() in SYSTEM_LABELS:
            return SYSTEM_LABELS[f.lower()]
        for lid, name in (await self.labels()).items():
            if name.lower() == f.lower():
                return lid
        raise GmailError(f"unknown label «{himalaya.safe_text(f, 40)}»: use INBOX, SPAM, SENT, STARRED, IMPORTANT "
                         "or one of the person's labels")

    # listing
    async def list_ids(self, *, q: str = "", label_ids: Iterable[str] = (), limit: int = 50,
                       include_spam_trash: bool = False) -> List[Tuple[str, str]]:
        """[(message id, thread id)], newest first, following `nextPageToken` until `limit`."""
        out: List[Tuple[str, str]] = []
        token = ""
        labels = list(label_ids)
        while len(out) < limit:
            d = await self.c.messages_list(q=q, label_ids=labels, page_token=token,
                                           max_results=min(100, limit - len(out)),
                                           include_spam_trash=include_spam_trash)
            out += [(str(m["id"]), str(m.get("threadId") or "")) for m in d.get("messages") or [] if m.get("id")]
            token = str(d.get("nextPageToken") or "")
            if not token:
                break
        return out[:limit]

    async def _meta(self, mid: str, *, patient: bool = False, deadline: Optional[float] = None,
                    skip: Any = None) -> Dict[str, Any]:
        """One message's metadata. `patient` (bulk scans): when Google still says «slow down» after the client's
        own retries, pause (exponential, jittered) and try again, until `deadline` (monotonic)."""
        pause = 5.0
        tries = BULK_ROUNDS + 1 if patient else 1
        for k in range(tries):
            try:
                async with self._sem:
                    if skip is not None and skip():              # judged throttled while this waited for its turn
                        raise _Tripped()
                    d = await self.c.message_metadata(mid)
                break
            except RateLimited:
                if k >= tries - 1 or (deadline is not None and time.monotonic() + pause > deadline):
                    raise
                p = _jitter(pause)
                cool = getattr(self.c, "_cool", None)
                if cool:
                    cool(p)
                await _sleep(p)
                pause *= 2
        self.snippets[mid] = str(d.get("snippet") or "")
        return d

    async def metadata_many(self, ids: Iterable[str], *, partial: bool = False,
                            what: str = "mail") -> List[Dict[str, Any]]:
        """Bounded concurrency (`CONCURRENCY`), order kept. A message that vanished meanwhile is skipped.
        `partial=False`: a persistent rate limit raises `RateLimited`. `partial=True` (bulk scans such as triage):
        it stops asking, returns what it has and appends a note to `self.notes`."""
        ids = list(ids)
        deadline = time.monotonic() + BULK_BUDGET_S
        stop = False
        skipped = 0

        async def one(i: str) -> Optional[Dict[str, Any]]:
            nonlocal stop, skipped
            if stop:
                skipped += 1
                return None
            try:
                return await self._meta(i, patient=partial, deadline=deadline)
            except NotFound:
                return None
            except RateLimited:
                if not partial:
                    raise
                stop = True
                skipped += 1
                return None
        got = [d for d in await asyncio.gather(*(one(i) for i in ids)) if d]
        if skipped:
            self.notes.append(f"{what}: Google asked to slow down, {skipped} of {len(ids)} messages were not read")
        return got

    async def metadata_isolated(self, ids: Iterable[str]) -> Tuple[List[Dict[str, Any]], List[Tuple[str, str]]]:
        """Like `metadata_many`, but ONE message that cannot be read does not fail the lot: a persistent throttle or a
        per-message 403 skips it and goes on. Returns `(metadata in order, [(id, code)] skipped)`. Only a mailbox-wide
        throttle raises: `FAIL_STREAK` throttled reads in a row (any success resets the count) raise `RateLimited`.
        Per-message 403s never count: they are visible as `gap_reasons`, not as an outage.
        Ids only travel in memory; the caller decides what to keep."""
        ids = list(ids)
        streak, last, tripped = 0, None, False
        failed: List[Tuple[str, str]] = []

        async def one(i: str) -> Optional[Dict[str, Any]]:
            nonlocal streak, last, tripped
            try:
                d = await self._meta(i, skip=lambda: tripped)     # checked inside the slot: queued reads stop firing
            except (_Tripped, NotFound):
                return None
            except RateLimited as e:
                streak, last = streak + 1, e
                tripped = tripped or streak >= FAIL_STREAK
                failed.append((i, "mail.rate_limited"))
                self.gaps.note(i, "mail.rate_limited")
                return None
            except MessageForbidden:
                failed.append((i, "mail.forbidden_message"))     # a property of that message: never counts as a throttle
                self.gaps.note(i, "mail.forbidden_message")
                return None
            streak = 0
            return d
        got = [d for d in await asyncio.gather(*(one(i) for i in ids)) if d]
        if tripped:
            raise last
        return got, failed

    async def envelopes(self, *, folder: str = "INBOX", q: str = "", limit: int = 20) -> List[himalaya.Envelope]:
        """`mail_search` and friends: by Google's MCP server or the REST API, as `GOOGLE_ACCESS` says (SPEC §866)."""
        return await google_mcp.via(
            "gmail", lambda: google_mcp.gmail_envelopes(self.user, self.account_id, folder=folder, q=q, limit=limit),
            lambda: self._envelopes_rest(folder=folder, q=q, limit=limit))

    async def _envelopes_rest(self, *, folder: str, q: str, limit: int) -> List[himalaya.Envelope]:
        lid = await self.label_id(folder)
        ids = await self.list_ids(q=q, label_ids=[lid] if lid else (), limit=limit, include_spam_trash=lid in ("SPAM", "TRASH"))
        return [envelope_from_gmail(d) for d in await self.metadata_many([i for i, _t in ids])]

    async def read(self, mid: str) -> himalaya.Message:
        """The ONE place `format=full` is used: the person (or their ask) opened this message."""
        async def rest() -> himalaya.Message:
            return message_from_gmail(await self.c.message_full(mid))
        if not ID_RX.match(mid or "") or mid.lower() in NOT_AN_ID:
            return await rest()                       # the REST client refuses it, with its own message
        return await google_mcp.via("gmail", lambda: google_mcp.gmail_read(self.user, self.account_id, mid), rest)

    async def attachments(self, mid: str, *, max_files: int = 50,
                          max_bytes: int = 0) -> Tuple[Dict[str, bytes], List[str]]:
        """EVERY attachment of one message ({name: bytes}, [names skipped: too big or over `max_files`]), the same
        shape as `himalaya.fetch_attachments`, so `mail_save_attachments` has one code path. `format=full` once for
        the part tree, then one `attachments.get` per file (inline parts that already carry their bytes cost no
        call). Nothing is opened or executed here: the bytes go to the attachment gate. A repeated name becomes
        «name (2).ext», as himalaya's download does."""
        max_bytes = max_bytes or himalaya.MAX_ATTACHMENT
        parts = attachment_parts(await self.c.message_full(mid))
        got: Dict[str, bytes] = {}
        skipped: List[str] = []
        for name, size, att_id, data in parts:
            if len(got) >= max_files or size > max_bytes:
                skipped.append(name)
                continue
            if not data:
                if not att_id:
                    continue
                async with self._sem:
                    d = await self.c.attachment(mid, att_id)
                data = str(d.get("data") or "")
            raw = _b64bytes(data)
            if len(raw) > max_bytes:
                skipped.append(name)
                continue
            got[unique_name(name, got)] = raw
        return got, skipped

    async def peek(self, mid: str) -> himalaya.Message:
        return peek_from_gmail(await self._meta(mid))

    # triage
    async def incoming(self, since: date, *, limit: int = 2000, partial: bool = False) -> List["mail_triage.Msg"]:
        """Incoming mail as `Msg`: All Mail without Sent/Drafts, then Spam, the way the IMAP scan does it."""
        out: List[mail_triage.Msg] = []
        q = f"{q_after(since)} -in:sent -in:drafts"
        for spam in (False, True):
            ids = await self.list_ids(q=q, label_ids=["SPAM"] if spam else (), limit=limit, include_spam_trash=spam)
            out += [msg_from_gmail(d) for d in await self.metadata_many([i for i, _t in ids], partial=partial,
                                                                        what="incoming")]
        return out

    async def relations_from_sent(self, since: date, own: Tuple[str, ...], contacts: Set[str],
                                  limit: int = 2000, *, partial: bool = False,
                                  cache: Optional[Dict[str, Any]] = None) -> "mail_triage.Relations":
        """Whom the owner wrote to (To/Cc, as hashes) and the threads with an owner message.
        `cache` ({message id: [recipient hashes, thread id]}, hashes only, edited in place) lets a later run skip
        the messages it already read: a sent message does not change, so a throttled scan still makes progress."""
        rel = mail_triage.Relations(contacts=set(contacts), own=own)
        ids = [i for i, _t in await self.list_ids(q=q_after(since), label_ids=["SENT"], limit=limit)]
        known = cache if cache is not None else {}
        live = set(ids)
        for k in [k for k in known if k not in live]:
            del known[k]                                  # left the window: forget it
        todo = [i for i in ids if i not in known]
        for d in await self.metadata_many(todo, partial=partial, what="sent mail"):
            h = headers_of(d)
            hs = sorted({mail_triage.h(a) for _n, a in getaddresses([h.get("to", ""), h.get("cc", "")])
                         if a and a.lower() not in own})
            known[str(d["id"])] = [hs, str(d.get("threadId") or "")]
        for hs, thread in known.values():
            rel.replied_to.update(hs)
            if thread:
                rel.owner_threads.add(thread)
        return rel

    async def current_history_id(self) -> str:
        return str((await self.c.profile()).get("historyId") or "")

    async def changes(self, start_history_id: str) -> Dict[str, Any]:
        """Incremental sync: {added, deleted, relabeled, history_id}. Raises HistoryGone → full resync."""
        added: List[str] = []
        deleted: Set[str] = set()
        relabeled: Set[str] = set()
        token, last = "", start_history_id
        while True:
            d = await self.c.history_list(start_history_id, page_token=token)
            last = str(d.get("historyId") or last)
            for h in d.get("history") or []:
                for x in h.get("messagesAdded") or []:
                    mid = (x.get("message") or {}).get("id")
                    if mid and mid not in added:
                        added.append(str(mid))
                for x in h.get("messagesDeleted") or []:
                    mid = (x.get("message") or {}).get("id")
                    if mid:
                        deleted.add(str(mid))
                for k in ("labelsAdded", "labelsRemoved"):
                    for x in h.get(k) or []:
                        mid = (x.get("message") or {}).get("id")
                        if mid:
                            relabeled.add(str(mid))
            token = str(d.get("nextPageToken") or "")
            if not token:
                break
        added = [m for m in added if m not in deleted]
        return {"added": added, "deleted": sorted(deleted), "relabeled": sorted(relabeled - deleted - set(added)),
                "history_id": last}


# ── glue for the tools ───────────────────────────────────────────────────────

def backend_for(acc: himalaya.Account) -> GmailApiBackend:
    if acc.source != "google" or not acc.ref:
        raise GmailError("not a Google mailbox")
    return GmailApiBackend(acc.owner, acc.ref, email=acc.email)


def search_query(since: date, text: str, *, has_attachment: bool = False) -> str:
    """Gmail `q` for «since a day, containing text» (the text is free words, no operators; `has_attachment` is
    ours, never the person's)."""
    q = q_after(since - timedelta(days=1))
    t = himalaya.safe_text(text, 80)
    q = f"{q} {t}" if t else q
    return q + " has:attachment" if has_attachment else q
