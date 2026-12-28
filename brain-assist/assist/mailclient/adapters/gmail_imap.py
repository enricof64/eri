# SPDX-License-Identifier: MPL-2.0
"""Gmail over IMAP + OAuth (XOAUTH2), READ ONLY: a `MailBackend` for a Google mailbox that reads through
`imap.gmail.com:993` instead of the REST API (owner decision 2026-12-23: the REST calls are persistently rate limited and an
OAuth access token of about an hour is safer than a long-lived app password).

What it is, and what it is not:

* **Read only.** The one connection is wrapped in `GmailReadGuard` (the generic `ReadGuard` plus the Gmail fetch items
  `X-GM-MSGID`, `X-GM-THRID`, `X-GM-LABELS`, `MODSEQ`, `STATUS HIGHESTMODSEQ`, `ENABLE CONDSTORE`, a `CHANGEDSINCE`
  modifier). The token holds the full-mailbox scope (it could delete mail), so nothing but EXAMINE / UID SEARCH / UID FETCH
  `BODY.PEEK` can reach the server from here; the person's write path stays on the REST API (`write/gmail.py`).
* **The host is pinned** to `imap.gmail.com:993` with verified TLS. It is never read from a row or a setting: a bearer
  token must not be sendable to a configurable host. `client_factory` exists for tests only.
* **Ids are the REST ids.** Gmail's REST message id is, as widely reported (NOT verified against a live Google here), the
  lower-case hex of IMAP's `X-GM-MSGID`, and the REST thread id the hex of `X-GM-THRID`. The adapter therefore emits
  `g:<hex msgid>` / thread `<hex thrid>`: a mailbox that switches between REST and IMAP keeps the same ids in the same
  store (no duplicates), and the REST writer can act on mail read over IMAP. Dedup key = `X-GM-MSGID` when present, else the
  RFC 822 `Message-ID` (see `dedup_key`); both are carried on `GmailImapEnvelope`. If the hex equivalence ever failed, the
  store re-matches by Message-ID after a reset. A UID (and so UIDVALIDITY) never appears in an id.
* **Folders.** Index/archive mode reads `[Gmail]/All Mail` (found by the `\\All` special-use flag, never by a localised name;
  the English name is only the fallback) as the whole archive. Spam and Trash are not in All Mail and are not read unless
  asked for. Labels come from `X-GM-LABELS`; system labels are mapped to the REST ids (`\\Inbox` to `INBOX`...), user labels
  keep their IMAP (modified UTF-7) name, which differs from REST's `Label_<n>` ids: a store that mixes both transports will
  see user labels under two spellings (system labels and the whole archive are unaffected).
* **Sync.** `changes()` watches All Mail with `{t, uv, next, modseq, n}`: new = UIDs from the old UIDNEXT; flag/label changes
  = CONDSTORE `CHANGEDSINCE`; a changed UIDVALIDITY, a foreign cursor (a REST history id) or a message-count that does not add
  up (something was expunged: Gmail has no QRESYNC) = `reset`, which makes the service re-list and diff.
* **Limits.** One connection per mailbox (Gmail allows about 15 per account and the person's own clients need some), a
  process-wide cap per account, a token-bucket pace (default 5 messages/s sustained, burst of 100 so an interactive page is
  instant), a 25 MB literal cap enforced on the wire (a hostile server cannot make us allocate more), a token refresh on an
  authentication failure (once), and a reconnect on a dropped connection (once; reads are idempotent).
* **Hostile input.** Everything the server sends is parsed by `parse_gm_fetch`, a small tokenizer that never raises past
  `ValueError` and caps depth, token count and numbers; a message that does not parse is skipped, never fatal.
"""
from __future__ import annotations

import asyncio
import imaplib
import json
import logging
import re
import ssl
import threading
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from .. import backend as B
from .. import query as Q
from . import mime as M
from .gmail import _wrap
from .imap import HDR_FIELDS, MAX_RAW, SNIPPET_BYTES, ImapAdapter, fetch_resilient, ReadGuard, _gmail_gaps, _internal_iso, _q, _snippet, utf7_decode
from ... import gmail_errors, gmail_imap_token, mail_triage

log = logging.getLogger("brain-assist.mail.gmail_imap")

HOST, PORT = "imap.gmail.com", 993
MAX_LITERAL = 30_000_000
ALL_MAIL_FALLBACK = "[Gmail]/All Mail"
ALL = "\x00all"                                  # internal: the whole archive (REST's empty container id)
DEFAULT_RATE = 5.0
BURST = 100
CHUNK = 500
MAX_CHANGED = 5000
_ID_HEX = re.compile(r"[0-9a-f]{1,16}")

# REST label id <- how Gmail names it in X-GM-LABELS (lower-cased) / which special-use flag holds its folder
_SYS_LABEL = {"\\inbox": "INBOX", "\\sent": "SENT", "\\draft": "DRAFT", "\\drafts": "DRAFT", "\\starred": "STARRED",
              "\\important": "IMPORTANT", "\\spam": "SPAM", "\\trash": "TRASH"}
_ROLE_FLAG = {"SENT": "\\sent", "DRAFT": "\\drafts", "TRASH": "\\trash", "SPAM": "\\junk", "STARRED": "\\flagged",
              "IMPORTANT": "\\important"}
_ROLE_OF = {"INBOX": "inbox", "SENT": "sent", "DRAFT": "drafts", "TRASH": "trash", "SPAM": "spam", "STARRED": "starred",
            "IMPORTANT": "important"}

_ITEM = (r"(?:UID|FLAGS|INTERNALDATE|RFC822\.SIZE|X-GM-MSGID|X-GM-THRID|X-GM-LABELS|MODSEQ|"
         r"BODY\.PEEK\[[A-Z0-9. ()-]*\](?:<\d+\.\d+>)?)")
# the CONDSTORE modifier rides INSIDE the one fetch-spec string: Python 3.14.10's `imaplib.uid("FETCH", set, parts)` takes exactly two
# arguments (a third raises ValueError), and an argument that starts with "(" and ends with ")" is sent as it is
_FETCH_OK = re.compile(rf"^\(?\s*{_ITEM}(?:\s+{_ITEM})*\s*\)?(?: \(CHANGEDSINCE \d{{1,20}}\))?$", re.I)
_STATUS_OK = re.compile(r"^\(\s*(?:MESSAGES|UIDNEXT|UIDVALIDITY|UNSEEN|HIGHESTMODSEQ)"
                        r"(?:\s+(?:MESSAGES|UIDNEXT|UIDVALIDITY|UNSEEN|HIGHESTMODSEQ))*\s*\)$", re.I)


class GmailReadGuard(ReadGuard):
    """`ReadGuard` plus the Gmail items. Same rule: nothing that could change a mailbox reaches the server."""

    def uid(self, command: str, *args):
        cmd = command.upper()
        if cmd == "SEARCH":
            return self._c.uid("SEARCH", *args)
        if cmd == "FETCH":
            spec = str(args[1]) if len(args) > 1 else ""
            if not _FETCH_OK.match(spec):
                raise mail_triage.ReadOnlyViolation("fetch without BODY.PEEK or with an unknown item")
            if len(args) != 2:
                raise mail_triage.ReadOnlyViolation("fetch with extra arguments")
            return self._c.uid("FETCH", *args)
        raise mail_triage.ReadOnlyViolation(f"IMAP command {cmd} refused")

    def status(self, mailbox: str, items: str):
        if not _STATUS_OK.match(items):
            raise mail_triage.ReadOnlyViolation("STATUS item refused")
        return self._c.status(mailbox, items)

    def enable(self, capability: str):
        if str(capability).upper() != "CONDSTORE":
            raise mail_triage.ReadOnlyViolation("ENABLE refused")
        return self._c.enable("CONDSTORE")


def _announces(g: ReadGuard, cap: str) -> bool:
    """Does the server's CAPABILITY list `cap`? Any failure to ask counts as «no»."""
    try:
        typ, data = g.capability()
    except (imaplib.IMAP4.error, OSError, AttributeError):
        return False
    words: List[str] = []
    for x in data or []:
        words += (x.decode("ascii", "replace") if isinstance(x, bytes) else str(x)).upper().split()
    return typ == "OK" and cap.upper() in words


# ── the wire ────────────────────────────────────────────────────────────────

class _Bounded:
    """A literal bigger than MAX_LITERAL is refused before a byte of it is read (a hostile `{99999999999}`)."""

    def read(self, size):
        if size > MAX_LITERAL:
            raise imaplib.IMAP4.abort("literal too large")
        return super().read(size)


class _BoundedSSL(_Bounded, imaplib.IMAP4_SSL):
    pass


class _BoundedPlain(_Bounded, imaplib.IMAP4):
    """Only for tests (a loopback fake server); production never builds it."""


def _default_factory() -> Any:
    return _BoundedSSL(HOST, PORT, ssl_context=ssl.create_default_context(), timeout=60)


_BAD_CTL = re.compile(r"[\x00-\x20\x7f]")


def xoauth2_payload(user: str, token: str) -> bytes:
    """RFC-less but documented by Google: `user=<email>^Aauth=Bearer <token>^A^A`. Refuses anything that could inject a field."""
    if not user or not token or not user.isascii() or not token.isascii() or _BAD_CTL.search(user) or not token or _BAD_CTL.search(token) or len(token) > 4096 or len(user) > 320:
        raise B.MailError("mail.login_failed", "the mail login could not be built")
    return b"user=" + user.encode("ascii", "strict") + b"\x01auth=Bearer " + token.encode("ascii", "strict") + b"\x01\x01"


def oauthbearer_payload(user: str, token: str) -> bytes:
    """RFC 7628 (`n,a=<user>,^Ahost=..^Aport=..^Aauth=Bearer <token>^A^A`)."""
    xoauth2_payload(user, token)                                   # same input checks
    if "," in user or "=" in user:
        raise B.MailError("mail.login_failed", "the mail login could not be built")
    return f"n,a={user},\x01host={HOST}\x01port={PORT}\x01auth=Bearer {token}\x01\x01".encode("ascii")


def authenticate(client: Any, user: str, token: str, mechanism: str = "XOAUTH2") -> None:
    """AUTHENTICATE with the first challenge answered by the token payload and any later one (Gmail's JSON error) by an empty
    line, which is how the server then answers the final NO; answering it again would loop."""
    payload = oauthbearer_payload(user, token) if mechanism == "OAUTHBEARER" else xoauth2_payload(user, token)
    n = [0]

    def answer(_challenge: bytes) -> bytes:
        n[0] += 1
        return payload if n[0] == 1 else b""
    client.authenticate(mechanism, answer)


class AuthRefused(B.MailError):
    def __init__(self, busy: bool = False):
        super().__init__("mail.rate_limited" if busy else "mail.login_failed",
                         "Gmail has too many connections open: try again in a minute" if busy
                         else "Gmail refused the sign-in (is IMAP enabled in Gmail's settings?)")
        self.busy = busy


# ── hostile-input safe FETCH parsing ────────────────────────────────────────

_MSG_START = re.compile(r"^\s*\d{1,12}\s+\(")
_LIT_TAIL = re.compile(r"\{\d{1,12}\+?\}\s*$")
MAX_TOKENS, MAX_DEPTH, MAX_LABELS, MAX_LABEL_LEN = 20_000, 8, 100, 200


def _tokenize(text: str, lits: List[bytes]) -> List[Any]:
    """`1 (UID 5 FLAGS (\\Seen) X-GM-LABELS ("a b" \\Inbox) BODY[TEXT]<0> <literal 0>)` -> nested lists. Atoms and quoted strings are
    `str`, literals `bytes`, NIL `None`. ValueError on anything unbalanced or over the caps."""
    i, n, count = 0, len(text), 0
    stack: List[List[Any]] = [[]]
    while i < n:
        c = text[i]
        count += 1
        if count > MAX_TOKENS:
            raise ValueError("too many tokens")
        if c in " \t\r\n":
            i += 1
        elif c == "(":
            if len(stack) > MAX_DEPTH:
                raise ValueError("too deep")
            stack.append([])
            i += 1
        elif c == ")":
            if len(stack) < 2:
                raise ValueError("unbalanced")
            done = stack.pop()
            stack[-1].append(done)
            i += 1
        elif c == '"':
            j, out = i + 1, []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n:
                    j += 1
                out.append(text[j])
                j += 1
            if j >= n:
                raise ValueError("unterminated string")
            stack[-1].append("".join(out))
            i = j + 1
        elif c == "\x00":
            j = text.find("\x00", i + 1)
            if j < 0:
                raise ValueError("bad literal marker")
            k = int(text[i + 1:j])
            stack[-1].append(lits[k])
            i = j + 1
        else:
            j = i
            if text[i:i + 4].upper() == "BODY" and "[" in text[i:i + 12]:
                j = text.find("]", i)
                if j < 0:
                    raise ValueError("unterminated section")
                j += 1
            while j < n and text[j] not in " \t\r\n()\"\x00":
                j += 1
            atom = text[i:j]
            stack[-1].append(None if atom.upper() == "NIL" else atom)
            i = j
    if len(stack) != 1:
        raise ValueError("unbalanced")
    return stack[0]


def _int(v: Any, limit: int = 1 << 64) -> int:
    s = str(v)
    if not re.fullmatch(r"\d{1,20}", s) or int(s) >= limit:
        raise ValueError("bad number")
    return int(s)


def _groups(data: Any) -> List[Tuple[str, List[bytes]]]:
    """imaplib FETCH data -> one (text with literal markers, literals) per message."""
    groups: List[Tuple[str, List[bytes]]] = []
    for item in data or []:
        if isinstance(item, tuple) and len(item) >= 2:
            meta = item[0].decode("utf-8", "replace") if isinstance(item[0], (bytes, bytearray)) else str(item[0])
            lit = bytes(item[1]) if isinstance(item[1], (bytes, bytearray)) else str(item[1]).encode("utf-8", "replace")
            if _MSG_START.match(meta) or not groups:
                groups.append(("", []))
            text, lits = groups[-1]
            groups[-1] = (text + _LIT_TAIL.sub("", meta) + f"\x00{len(lits)}\x00", lits + [lit])
        elif isinstance(item, (bytes, bytearray)):
            s = bytes(item).decode("utf-8", "replace")
            if _MSG_START.match(s) or not groups:
                groups.append((s, []))
            else:
                groups[-1] = (groups[-1][0] + " " + s, groups[-1][1])
        elif isinstance(item, str):
            groups.append((item, []))
    return groups


def parse_gm_fetch(data: Any) -> List[Dict[str, Any]]:
    """One dict per well-formed message: `uid`, `flags`, `size`, `date`, `msgid` (int), `thrid` (int), `labels` (raw strings),
    `modseq`, `lit` {header|text|full: bytes}. A message that does not parse (or has no UID) is dropped, never raised."""
    out: List[Dict[str, Any]] = []
    for text, lits in _groups(data):
        try:
            toks = _tokenize(text, lits)
            if len(toks) < 2 or not isinstance(toks[1], list):
                continue
            items = toks[1]
            m: Dict[str, Any] = {"uid": 0, "flags": [], "size": 0, "date": "", "msgid": 0, "thrid": 0, "labels": [], "modseq": 0,
                                 "lit": {}}
            for k in range(0, len(items) - 1, 2):
                key, val = items[k], items[k + 1]
                if not isinstance(key, str):
                    continue
                up = key.upper()
                if up == "UID":
                    m["uid"] = _int(val, 1 << 32)
                elif up == "FLAGS" and isinstance(val, list):
                    m["flags"] = [str(x).lower() for x in val if isinstance(x, str)][:50]
                elif up == "RFC822.SIZE":
                    m["size"] = _int(val, 1 << 40)
                elif up == "INTERNALDATE" and isinstance(val, str):
                    m["date"] = val[:40]
                elif up == "X-GM-MSGID":
                    m["msgid"] = _int(val)
                elif up == "X-GM-THRID":
                    m["thrid"] = _int(val)
                elif up == "MODSEQ" and isinstance(val, list) and val:
                    m["modseq"] = _int(val[0])
                elif up == "X-GM-LABELS" and isinstance(val, list):
                    labs = []
                    for x in val[:MAX_LABELS]:
                        s = x.decode("utf-8", "replace") if isinstance(x, bytes) else x
                        if isinstance(s, str) and 0 < len(s) <= MAX_LABEL_LEN and not re.search(r"[\x00-\x1f]", s):
                            labs.append(s)
                    m["labels"] = labs
                elif up.startswith("BODY[") and isinstance(val, bytes):
                    label = "text" if up.startswith("BODY[TEXT]") else "header" if "HEADER" in up else "full"
                    m["lit"][label] = val
            if m["uid"]:
                out.append(m)
        except (ValueError, IndexError, UnicodeError):
            continue
    return out


# ── ids and the dedup key ───────────────────────────────────────────────────

def rest_id(msgid: int) -> str:
    """The REST message id for an `X-GM-MSGID` (reported: lower-case hex), namespaced like `GmailAdapter` does."""
    return "g:" + format(msgid, "x")


def msgid_of(mid: str) -> int:
    """`g:<hex>` -> the decimal `X-GM-MSGID` to search for, or `mail.not_found`."""
    h = mid[2:] if (mid or "").startswith("g:") else ""
    if not _ID_HEX.fullmatch(h):
        raise B.MailError("mail.not_found", "unknown message")
    return int(h, 16)


def dedup_key(message_id: str = "", gm_msgid: str = "") -> str:
    """The key under which a message is the SAME message whatever transport read it: `gm:<hex X-GM-MSGID>` when present (it is
    also the REST id), else `mid:<RFC 822 Message-ID, lower-cased>`. Documented in docs/operate/mail-client.md."""
    if gm_msgid:
        return "gm:" + gm_msgid.lower()
    mid = (message_id or "").strip().lower()
    return "mid:" + mid if mid else ""


@dataclass
class GmailImapEnvelope(B.Envelope):
    gm_msgid: str = ""                                   # hex, equals the REST id after `g:`
    gm_thrid: str = ""
    labels: List[str] = field(default_factory=list)      # as Gmail names them over IMAP

    @property
    def dedup(self) -> str:
        return dedup_key(self.message_id, self.gm_msgid)


# ── the adapter ─────────────────────────────────────────────────────────────

_LIVE: Dict[Tuple[str, str], int] = {}
_LIVE_LOCK = threading.Lock()


def max_connections() -> int:
    import os
    try:
        return max(1, min(10, int(os.getenv("MAIL_GMAIL_IMAP_MAX_CONN", "3"))))
    except ValueError:
        return 3


def wanted(user: str, mailbox_id: str) -> bool:
    """Operator opt-in: env `MAIL_GMAIL_IMAP_MAILBOXES`, a comma list of `<user>/<mailbox id>` or `*`. Default empty = REST only.
    (The per-account gates live in eri-brain-api: a mailbox listed here whose account is not enabled gets `mail.not_enabled`.)"""
    import os
    on = {x.strip() for x in os.getenv("MAIL_GMAIL_IMAP_MAILBOXES", "").split(",") if x.strip()}
    return "*" in on or f"{user}/{mailbox_id}" in on


def rate_from_env() -> float:
    import os
    try:
        return float(os.getenv("MAIL_GMAIL_IMAP_RATE", str(DEFAULT_RATE)))
    except ValueError:
        return DEFAULT_RATE


def _where(e: BaseException) -> str:
    """file:line of the innermost frame (no message: it could echo server text)."""
    tb = e.__traceback__
    while tb is not None and tb.tb_next is not None:
        tb = tb.tb_next
    return f"{tb.tb_frame.f_code.co_filename.rsplit('/', 1)[-1]}:{tb.tb_lineno}" if tb is not None else "?"


class GmailImapAdapter(ImapAdapter):
    kind = "gmail_imap"
    # No "id_listing": the service would diff a whole folder's ids on every sync. Removals are found cheaper here: a label change
    # is a CONDSTORE `updated`, an expunge breaks the message count and makes `changes` ask for a reset (see `changes`).
    caps = B.CAPS_READ | {"labels", "meta_by_id"}
    _idle_ok = False                                 # it reads one «All Mail» folder under a connection cap: no second, idle one

    def __init__(self, user: str, account_id: str, *, email: str = "", mechanism: str = "XOAUTH2",
                 rate_per_s: float = DEFAULT_RATE, token_provider: Optional[Callable[[bool], Awaitable[str]]] = None,
                 client_factory: Optional[Callable[[], Any]] = None, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.user, self.account_id, self.email = user, account_id, (email or "").strip()
        self.mechanism = "OAUTHBEARER" if mechanism == "OAUTHBEARER" else "XOAUTH2"
        self._factory = client_factory or _default_factory
        self._token_provider = token_provider or (lambda fresh: gmail_imap_token.fetch_imap_token(user, account_id, fresh=fresh))
        self._g: Optional[ReadGuard] = None
        self._lock = threading.Lock()
        self._folders: Optional[List[Tuple[str, str, List[str]]]] = None
        self._pending: str = ""
        self._counted = False
        self.rate = max(1.0, min(50.0, float(rate_per_s)))
        self._clock, self._sleep = clock, sleep
        self._bucket, self._stamp = float(BURST), clock()
        self._condstore = False                      # set at connect, from CAPABILITY
        self.gaps = _gmail_gaps()
        self._errs = Counter()
        self._fetch_ctx = ("", 0)

    # ── connection ──────────────────────────────────────────────────────────
    def _count(self, delta: int) -> None:
        key = (self.user, self.account_id)
        with _LIVE_LOCK:
            if delta > 0 and _LIVE.get(key, 0) >= max_connections():
                raise B.MailError("mail.rate_limited", "too many Gmail connections are open for this account")
            _LIVE[key] = max(0, _LIVE.get(key, 0) + delta)
            if not _LIVE[key]:
                _LIVE.pop(key, None)

    def _drop(self) -> None:
        g, self._g = self._g, None
        if g is not None:
            try:
                g.logout()
            except Exception:  # noqa: BLE001
                pass
        if self._counted:
            self._counted = False
            self._count(-1)

    def close(self) -> None:
        self._drop()

    def _conn(self) -> ReadGuard:
        if self._g is not None:
            return self._g
        self._count(1)
        self._counted = True
        c: Any = None
        try:
            c = self._factory()
            try:
                authenticate(c, self.email, self._pending, self.mechanism)
            except imaplib.IMAP4.error as e:
                raise AuthRefused(busy="simultaneous" in str(e).lower() or "too many" in str(e).lower()) from None
            g = GmailReadGuard(c)
            # CONDSTORE (ENABLE, HIGHESTMODSEQ, CHANGEDSINCE) only when the server ANNOUNCES it: a server (or a bridge in front of
            # one) that does not know it answers BAD to ENABLE, or ignores the modifier, and the sync would misread that
            self._condstore = _announces(g, "CONDSTORE") and _announces(g, "ENABLE")
            if self._condstore:
                try:
                    g.enable("CONDSTORE")
                except (imaplib.IMAP4.error, AttributeError):
                    self._condstore = False                   # it said so and refused: no MODSEQ, the id listing still diffs
            self._g = g
            self._folders = None
            return g
        except BaseException:
            if c is not None:
                try:
                    c.shutdown()
                except Exception:  # noqa: BLE001
                    pass
            self._counted = False
            self._count(-1)
            raise

    async def _token(self, fresh: bool) -> str:
        try:
            return await self._token_provider(fresh)
        except gmail_errors.GmailError as e:
            raise _wrap(e) from None

    async def _run(self, fn: Callable[[ReadGuard], Any]) -> Any:
        """Token (async) -> blocking work in a thread. One retry on a refused sign-in (fresh token) and one on a dropped link."""
        fresh, relinked = False, False
        while True:
            if self._g is None:
                self._pending = await self._token(fresh)

            def go() -> Any:
                with self._lock:
                    return fn(self._conn())
            try:
                return await asyncio.to_thread(go)
            except AuthRefused as e:
                self._pending = ""
                gmail_imap_token.forget_imap_token(self.user, self.account_id)
                if fresh or e.busy:
                    raise
                fresh = True
            except B.MailError:
                raise
            except (imaplib.IMAP4.error, OSError, ssl.SSLError, EOFError, ValueError, TypeError, IndexError, KeyError,
                    UnicodeError, OverflowError) as e:
                with self._lock:
                    self._drop()
                # a stale or half-closed link surfaces differently per Python version (abort, OSError, EOF, or a ValueError such as
                # "I/O operation on closed file" in imaplib's reader): any of them gets ONE fresh connection, reads are idempotent
                if not relinked and not (isinstance(e, imaplib.IMAP4.error) and not isinstance(e, imaplib.IMAP4.abort)):
                    relinked = True
                    continue
                log.warning("gmail imap: %s at %s", type(e).__name__, _where(e))
                raise B.MailError("mail.provider", "the mail server did not answer correctly") from None

    # ── pacing ──────────────────────────────────────────────────────────────
    def _pace(self, n: int) -> None:
        """Token bucket: `rate` messages/s sustained, a burst of BURST. Blocking, called inside the worker thread."""
        now = self._clock()
        self._bucket = min(float(BURST), self._bucket + (now - self._stamp) * self.rate)
        self._stamp = now
        self._bucket -= n
        if self._bucket < 0:
            wait = -self._bucket / self.rate
            self._sleep(wait)
            self._stamp = self._clock()
            self._bucket = 0.0

    # ── folders ─────────────────────────────────────────────────────────────
    def _all_mail(self, g: ReadGuard) -> str:
        lst = self._list(g)
        for name, _d, flags in lst:
            if "\\all" in flags and "\\noselect" not in flags:
                return name
        for name, _d, flags in lst:
            if name == ALL_MAIL_FALLBACK and "\\noselect" not in flags:
                return name
        raise B.MailError("mail.not_found", "this Gmail does not show All Mail over IMAP: turn it on in Gmail's Labels settings")

    def _target(self, g: ReadGuard, container: Optional[str]) -> Tuple[str, List[str]]:
        """(IMAP folder, extra SEARCH criteria) for a REST-style container id."""
        c = container or ""
        if c in ("", ALL):
            return self._all_mail(g), []
        if c == "INBOX":
            return "INBOX", []
        if c in _ROLE_FLAG:
            flag = _ROLE_FLAG[c]
            for name, _d, flags in self._list(g):
                if flag in flags and "\\noselect" not in flags:
                    return name, []
            raise B.MailError("mail.not_found", "unknown folder")
        if len(c) > MAX_LABEL_LEN or not c.isascii() or re.search(r"[\x00-\x1f\"\\]", c):
            raise B.MailError("mail.not_found", "unknown folder")
        return self._all_mail(g), ["X-GM-LABELS", _q(c)]

    def _gstatus(self, g: ReadGuard, name: str) -> Dict[str, int]:
        typ, data = g.status(_q(name), "(MESSAGES UIDNEXT UIDVALIDITY HIGHESTMODSEQ)" if self._condstore else "(MESSAGES UIDNEXT UIDVALIDITY)")
        t = " ".join(x.decode("utf-8", "replace") if isinstance(x, bytes) else str(x) for x in (data or []))
        got = {k.lower(): int(v) for k, v in re.findall(r"(MESSAGES|UIDNEXT|UIDVALIDITY|HIGHESTMODSEQ) (\d{1,20})", t)} \
            if typ == "OK" else {}
        return got

    async def sent_container(self) -> Optional[str]:
        return "SENT"

    async def folders(self) -> List[B.Folder]:
        def go(g: ReadGuard) -> List[B.Folder]:
            out: List[B.Folder] = []
            seen_all = False
            for name, _d, flags in self._list(g)[:200]:
                if "\\noselect" in flags or "\\nonexistent" in flags:
                    continue
                if "\\all" in flags:
                    fid, role, seen_all = "", "all", True
                elif name.upper() == "INBOX":
                    fid, role = "INBOX", "inbox"
                else:
                    hit = next((r for r, f in _ROLE_FLAG.items() if f in flags), "")
                    if hit:
                        fid, role = hit, _ROLE_OF[hit]
                    elif name.startswith("[Gmail]"):
                        continue                              # Gmail's own containers we do not map (Chats, ...)
                    else:
                        fid, role = name, "none"
                try:
                    st = self._status_counts(g, name)
                except (imaplib.IMAP4.error, ValueError):
                    st = {}
                out.append(B.Folder(id=fid, name="All mail" if role == "all" else utf7_decode(name), role=role, kind="label",
                                    unread=st.get("unseen", 0), total=st.get("messages", 0)))
            if not seen_all:
                raise B.MailError("mail.not_found", "this Gmail does not show All Mail over IMAP")
            order = {r: i for i, r in enumerate(("inbox", "starred", "important", "sent", "drafts", "all", "spam", "trash", "none"))}
            return sorted(out, key=lambda f: (order.get(f.role, 9), f.name.lower()))
        return await self._run(go)

    def _status_counts(self, g: ReadGuard, name: str) -> Dict[str, int]:
        return self._status(g, name)

    # ── envelopes ───────────────────────────────────────────────────────────
    def _gm_envelope(self, m: Dict[str, Any]) -> Optional[GmailImapEnvelope]:
        if not m["msgid"]:
            return None
        hid = format(m["msgid"], "x")
        tid = format(m["thrid"], "x") if m["thrid"] else hid
        hdr = M.headers_of(m["lit"].get("header") or m["lit"].get("full", b"")[:200_000])
        fname, faddr = M.from_parts(hdr.get("from", ""))
        flags = m["flags"]
        cont: List[str] = []
        raw_labels: List[str] = []
        for lab in m["labels"]:
            raw_labels.append(lab)
            sys_id = _SYS_LABEL.get(lab.lower())
            if sys_id:
                cont.append(sys_id)
            elif not lab.startswith("\\"):
                cont.append(lab)
        if "\\flagged" in flags and "STARRED" not in cont:
            cont.append("STARRED")
        cont = list(dict.fromkeys(cont))
        ctype = hdr.get("content-type", "").lower()
        full = m["lit"].get("full", b"")
        msg = mail_triage.Msg(headers=hdr, gm_labels={x for x in raw_labels if x.startswith("\\")},
                              folder="spam" if "SPAM" in cont else "inbox" if "INBOX" in cont else "all", thrid=tid, uid=hid)
        return GmailImapEnvelope(
            id="g:" + hid, thread_id=tid, from_name=fname, from_addr=faddr, to=M.addrs(hdr.get("to", "")),
            cc=M.addrs(hdr.get("cc", "")), bcc=M.addrs(hdr.get("bcc", "")), subject=hdr.get("subject", ""),
            snippet=_snippet(m["lit"].get("header", b""), m["lit"].get("text", b"")) if "header" in m["lit"] else "",
            date=_internal_iso(m["date"]) or M.iso_date(hdr.get("date", "")), seen="\\seen" in flags, flagged="\\flagged" in flags,
            has_attachment=("multipart/mixed" in ctype or "multipart/report" in ctype), containers=cont,
            size=m["size"] or len(full), message_id=hdr.get("message-id", ""), in_reply_to=hdr.get("in-reply-to", ""),
            list_id=hdr.get("list-id", ""), msg=msg, gm_msgid=hid, gm_thrid=tid, labels=raw_labels)

    def _fetch_env(self, g: ReadGuard, uids: List[str], ensure: str = "") -> List[Tuple[int, GmailImapEnvelope]]:
        spec = (f"(UID FLAGS RFC822.SIZE INTERNALDATE X-GM-MSGID X-GM-THRID X-GM-LABELS "
                f"BODY.PEEK[HEADER.FIELDS ({HDR_FIELDS})] BODY.PEEK[TEXT]<0.{SNIPPET_BYTES}>)")
        out: List[Tuple[int, GmailImapEnvelope]] = []
        self._fetch_ctx = ("", 0)                      # Gmail ids are X-GM-MSGID, unknown for an unreadable UID: counted, not retried by id
        for data in fetch_resilient(g, uids, spec, self._note_unreadable, pace=self._pace):
            for m in parse_gm_fetch(data):
                e = self._gm_envelope(m)
                if e is not None:
                    if ensure and ensure not in e.containers:
                        # Gmail is reported to leave the SELECTED folder's own label out of X-GM-LABELS: put it back, or a message
                        # listed from INBOX/Sent would not be "in" it for the store and for triage
                        e.containers.insert(0, ensure)
                        if ensure == "INBOX" and e.msg is not None and e.msg.folder == "all":
                            e.msg.folder = "inbox"
                    out.append((m["uid"], e))
        return out

    def _gsearch(self, g: ReadGuard, folder: str, crit: List[str], literal: Optional[bytes] = None) -> Tuple[int, List[str]]:
        uv = self._gstatus(g, folder).get("uidvalidity", 0)
        g.select(_q(folder), readonly=True)
        typ, data = g.search_literal(crit, literal) if literal is not None else g.uid("SEARCH", *crit)
        raw = data[0].decode("ascii", "replace").split() if typ == "OK" and data and data[0] else []
        uids = [u for u in raw if re.fullmatch(r"\d{1,10}", u)]
        return uv, sorted(uids, key=int, reverse=True)

    async def _page(self, name: str, crit: List[str], literal: Optional[bytes], cursor: Optional[str], limit: int,
                    scope_key: str, post: Optional[Callable[[B.Envelope], bool]] = None) -> B.Page:
        st = B.read_cursor(cursor, scope_key) or {}
        limit = max(1, min(limit, 100))

        def go(g: ReadGuard) -> B.Page:
            folder, extra = self._target(g, name)
            c = list(crit)
            if c[:2] == ["CHARSET", "UTF-8"]:
                c = c[:2] + extra + c[2:]
            else:
                c = extra + c
            _uv, uids = self._gsearch(g, folder, c, literal)
            before = int(st.get("b", 0) or 0)
            if before:
                uids = [u for u in uids if int(u) < before]
            out: List[B.Envelope] = []
            idx, last = 0, 0
            while idx < len(uids) and len(out) < limit:
                chunk = uids[idx:idx + max(limit, 25)]
                got = dict(self._fetch_env(g, chunk, name if (name == "INBOX" or name in _ROLE_FLAG) else ""))
                for u in chunk:
                    idx += 1
                    e = got.get(int(u))
                    if e is not None and (post is None or post(e)):
                        out.append(e)
                        last = int(u)
                        if len(out) >= limit:
                            break
            nxt = B.make_cursor(scope_key, {"b": last}) if idx < len(uids) and out else None
            return B.Page(out, nxt)
        return await self._run(go)

    async def list(self, scope: B.Scope, cursor: Optional[str], limit: int) -> B.Page:
        return await super().list(replace(scope, container=scope.container or ALL), cursor, limit)

    async def search(self, q: Any, cursor: Optional[str], limit: int) -> B.Page:
        """Gmail's own search syntax over `X-GM-RAW`: the same query the REST adapter sends (`Q.to_gmail`)."""
        q = q if isinstance(q, Q.Query) else Q.parse(str(q))
        text = Q.to_gmail(q) or "in:anywhere"
        key = "search|" + text + "|" + str(q.container)
        if text.isascii() and not re.search(r"[\x00-\x1f]", text):
            crit, literal = ["X-GM-RAW", _q(text)], None
        else:
            crit, literal = ["CHARSET", "UTF-8", "X-GM-RAW"], text.encode("utf-8")
        return await self._page(q.container or ALL, crit, literal, cursor, limit, key)

    async def thread(self, thread_id: str) -> List[B.Envelope]:
        if not _ID_HEX.fullmatch(thread_id or ""):
            raise B.MailError("mail.not_found", "unknown thread")
        dec = int(thread_id, 16)

        def go(g: ReadGuard) -> List[B.Envelope]:
            _uv, uids = self._gsearch(g, self._all_mail(g), ["X-GM-THRID", str(dec)])
            return sorted((e for _u, e in self._fetch_env(g, uids[:100])), key=lambda e: e.date)
        return await self._run(go)

    async def ids(self, container: str, since: Optional[str] = None) -> List[str]:
        crit = ["ALL"] if not since else ["SINCE", date.fromisoformat(since).strftime("%d-%b-%Y")]

        def go(g: ReadGuard) -> List[str]:
            folder, extra = self._target(g, container)
            _uv, uids = self._gsearch(g, folder, extra + crit)
            out: List[str] = []
            for i in range(0, len(uids), CHUNK):
                typ, data = g.uid("FETCH", ",".join(uids[i:i + CHUNK]), "(UID X-GM-MSGID)")
                if typ == "OK":
                    out += [rest_id(m["msgid"]) for m in parse_gm_fetch(data) if m["msgid"]]
            return out
        return await self._run(go)

    # ── one message ─────────────────────────────────────────────────────────
    def _locate(self, g: ReadGuard, mid: str) -> Tuple[str, str]:
        dec = msgid_of(mid)
        folder = self._all_mail(g)
        _uv, uids = self._gsearch(g, folder, ["X-GM-MSGID", str(dec)])
        if not uids:
            raise B.MailError("mail.not_found", "unknown message")      # also: Spam and Trash are not in All Mail
        return folder, uids[0]

    def _fetch_raw(self, g: ReadGuard, mid: str) -> Tuple[Dict[str, Any], bytes]:
        _folder, uid = self._locate(g, mid)
        self._pace(1)
        typ, data = g.uid("FETCH", uid, f"(UID FLAGS X-GM-MSGID X-GM-THRID X-GM-LABELS INTERNALDATE BODY.PEEK[]<0.{MAX_RAW}>)")
        got = parse_gm_fetch(data) if typ == "OK" else []
        if not got:
            raise B.MailError("mail.not_found", "unknown message")
        return got[0], got[0]["lit"].get("full", b"")

    async def raw(self, mid: str) -> bytes:
        return (await self._run(lambda g: self._fetch_raw(g, mid)))[1]

    async def message(self, mid: str, *, fetch: str = "text") -> B.Message:
        if fetch == "metadata":
            def meta(g: ReadGuard) -> B.Envelope:
                _folder, uid = self._locate(g, mid)
                got = self._fetch_env(g, [uid])
                if not got:
                    raise B.MailError("mail.not_found", "unknown message")
                return got[0][1]
            return B.Message(await self._run(meta))
        m, raw = await self._run(lambda g: self._fetch_raw(g, mid))
        text, html, atts, inline, hdrs, _parts = M.body_parts(raw)
        env = self._gm_envelope({**m, "lit": {"header": raw[:200_000].split(b"\r\n\r\n", 1)[0] + b"\r\n\r\n", "full": raw}})
        if env is None:
            raise B.MailError("mail.not_found", "unknown message")
        env.attachments, env.has_attachment, env.snippet = atts, bool(atts), ""
        return B.Message(env, text, html, atts, hdrs, inline)

    # ── changes / estimate ──────────────────────────────────────────────────
    async def changes(self, since: Optional[str]) -> B.Changes:
        def go(g: ReadGuard) -> B.Changes:
            folder = self._all_mail(g)
            st = self._gstatus(g, folder)
            uv, nxt, n, ms = st.get("uidvalidity", 0), st.get("uidnext", 1), st.get("messages", 0), st.get("highestmodseq", 0)
            cur = json.dumps({"t": "gimap", "uv": uv, "next": nxt, "modseq": ms, "n": n})
            if not since:
                return B.Changes(cursor=cur)
            try:
                old = json.loads(since)
                if not isinstance(old, dict) or old.get("t") != "gimap" or int(old.get("uv", -1)) != uv:
                    return B.Changes(cursor=cur, reset=True)
                lo, old_ms, old_n = int(old.get("next", 1)), int(old.get("modseq", 0)), int(old.get("n", -1))
            except (ValueError, TypeError):
                return B.Changes(cursor=cur, reset=True)
            added: List[str] = []
            if nxt > lo:
                g.select(_q(folder), readonly=True)
                typ, data = g.uid("FETCH", f"{lo}:*", "(UID X-GM-MSGID)")
                added = [rest_id(m["msgid"]) for m in (parse_gm_fetch(data) if typ == "OK" else []) if m["uid"] >= lo and m["msgid"]]
            if old_n >= 0 and n != old_n + len(added):
                return B.Changes(cursor=cur, added=added, reset=True)    # something was expunged: Gmail has no QRESYNC
            updated: List[str] = []
            if ms and old_ms and ms > old_ms and lo > 1:
                g.select(_q(folder), readonly=True)
                typ, data = g.uid("FETCH", f"1:{lo - 1}", f"(UID X-GM-MSGID) (CHANGEDSINCE {old_ms})")
                rows = parse_gm_fetch(data) if typ == "OK" else []
                if len(rows) > MAX_CHANGED:
                    return B.Changes(cursor=cur, added=added, reset=True)
                updated = [rest_id(m["msgid"]) for m in rows if m["msgid"]]
            return B.Changes(cursor=cur, added=added, updated=updated)
        return await self._run(go)

    async def estimate(self) -> B.Estimate:
        return B.Estimate(messages=(await self._run(lambda g: self._status(g, self._all_mail(g)))).get("messages", 0))


class GmailImapOrRest:
    """What the service builds for a mailbox listed in `MAIL_GMAIL_IMAP_MAILBOXES`: IMAP while eri-brain-api says this account may
    use it, the REST adapter otherwise (the operator listed the mailbox but the person has not opted in, Google has not granted the
    scope, the release flag is off): so listing a mailbox never makes it unreadable. A `mail.not_enabled` from the IMAP side switches to
    REST for `ttl` seconds; both emit the same `g:<hex>` ids, so a switch duplicates nothing. Cursors of the other transport are
    recognised and answered with a reset (never an error)."""

    def __init__(self, imap: "GmailImapAdapter", rest: Any, *, ttl: float = 60.0, clock: Callable[[], float] = time.monotonic):
        self.imap, self.rest, self.ttl, self._clock, self._until = imap, rest, ttl, clock, 0.0

    @property
    def kind(self) -> str:
        return self.rest.kind if self._clock() < self._until else self.imap.kind

    @property
    def caps(self):
        return self.rest.caps if self._clock() < self._until else self.imap.caps

    async def _call(self, name: str, *a: Any, **k: Any) -> Any:
        if self._clock() >= self._until:
            try:
                return await getattr(self.imap, name)(*a, **k)
            except B.MailError as e:
                if e.code != "mail.not_enabled":
                    raise
                self._until = self._clock() + self.ttl
        return await getattr(self.rest, name)(*a, **k)

    async def folders(self):
        return await self._call("folders")

    async def list(self, scope, cursor, limit):
        return await self._call("list", scope, cursor, limit)

    async def search(self, q, cursor, limit):
        return await self._call("search", q, cursor, limit)

    async def thread(self, thread_id):
        return await self._call("thread", thread_id)

    async def message(self, mid, *, fetch="text"):
        return await self._call("message", mid, fetch=fetch)

    async def raw(self, mid):
        return await self._call("raw", mid)

    async def changes(self, since):
        return await self._call("changes", since)

    async def estimate(self):
        return await self._call("estimate")

    async def sent_container(self):
        return "SENT"

    async def attachment(self, mid, att_id):
        first = True
        try:
            if self._clock() < self._until:
                raise B.MailError("mail.not_enabled", "")
            async for chunk in self.imap.attachment(mid, att_id):
                first = False
                yield chunk
            return
        except B.MailError as e:
            if e.code != "mail.not_enabled" or not first:
                raise
            self._until = self._clock() + self.ttl
        async for chunk in self.rest.attachment(mid, att_id):
            yield chunk

    def error_counters(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for x in (self.imap, self.rest):
            out += getattr(x, "error_counters", lambda: [])()
        return out

    def close(self) -> None:
        for x in (self.imap, self.rest):
            getattr(x, "close", lambda: None)()
