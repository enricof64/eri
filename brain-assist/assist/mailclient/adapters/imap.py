# SPDX-License-Identifier: MPL-2.0
"""Generic IMAP adapter of ERI Mail (SPEC §941.2.2), READ ONLY, on the stdlib `imaplib` in a thread.

The one connection is wrapped in `ReadGuard` (a `mail_triage.ReadOnlyImap` that also lets through STATUS and the
fetch items a client needs): LOGIN, CAPABILITY, LIST, STATUS, EXAMINE (`select(readonly=True)`), UID SEARCH, UID FETCH
with `BODY.PEEK` only, NOOP, LOGOUT. STORE, COPY, MOVE, EXPUNGE, APPEND, DELETE, RENAME, CREATE and a fetch that would
set `\\Seen` raise BEFORE reaching the server, so a bug here cannot change a mailbox.

TLS is always verified (`ssl.create_default_context()`); plaintext is refused. Ids: message
`i:<folderhash>.<uidvalidity>.<uid>` (a UID is void when the folder's UIDVALIDITY changes); thread
`m<b64 root Message-ID>` (or `s<b64 subject>`; folder-agnostic, so a reply in Sent joins its thread). Folders are told apart by LIST special-use flags and never
by a localised name. Slice 1 reads new mail by UID and detects a UIDVALIDITY change (`reset`); CONDSTORE/QRESYNC/IDLE
and flag/removal changes are slice 2.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import imaplib
import re
import socket
import ssl
import threading
import time
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Tuple

from .. import backend as B
from .. import query as Q
from . import mime as M
from .. import threads as T
from ... import mail_text, mail_triage

HDR_FIELDS = ("FROM TO CC BCC SUBJECT DATE MESSAGE-ID IN-REPLY-TO REFERENCES LIST-ID LIST-UNSUBSCRIBE LIST-UNSUBSCRIBE-POST PRECEDENCE "
              "AUTO-SUBMITTED X-AUTO-RESPONSE-SUPPRESS RETURN-PATH SENDER RECEIVED AUTHENTICATION-RESULTS X-SPAM-FLAG "
              "X-SPAM-STATUS X-SPAM-SCORE CONTENT-TYPE CONTENT-TRANSFER-ENCODING MIME-VERSION X-MAILER FEEDBACK-ID")
SNIPPET_BYTES = 2048
MAX_RAW = 25_000_000
BATCH = 50

_ITEM = r"(?:UID|FLAGS|INTERNALDATE|RFC822\.SIZE|BODY\.PEEK\[[A-Z0-9. ()-]*\](?:<\d+\.\d+>)?)"
_FETCH_OK = re.compile(rf"^\(?\s*{_ITEM}(?:\s+{_ITEM})*\s*\)?$", re.I)
_STATUS_OK = re.compile(r"^\(\s*(?:MESSAGES|UIDNEXT|UIDVALIDITY|UNSEEN|HIGHESTMODSEQ)(?:\s+(?:MESSAGES|UIDNEXT|UIDVALIDITY|UNSEEN|HIGHESTMODSEQ))*\s*\)$", re.I)
# The only CONDSTORE/QRESYNC fetch a client sends (RFC 7162): flags of what changed since a modseq, plus what vanished.
_CHANGED_OK = re.compile(r"^\(UID FLAGS\) \(CHANGEDSINCE \d{1,20}(?: VANISHED)?\)$")
MAX_CHANGED = 500            # more flag changes than this in one go: a resync is cheaper than 500 single reads
IDLE_MAX_S = 25 * 60.0       # RFC 2177 says a server may drop a client after 30 minutes: renew well before
_IDLE_EVENT = re.compile(rb"^\*\s+(?:\d+\s+(?:EXISTS|EXPUNGE|FETCH)|VANISHED)\b", re.I)
_SPECIAL = {"\\sent": "sent", "\\drafts": "drafts", "\\trash": "trash", "\\junk": "spam", "\\archive": "archive",
            "\\all": "all", "\\flagged": "starred", "\\important": "important"}


class ReadGuard(mail_triage.ReadOnlyImap):
    """`ReadOnlyImap` plus what a client needs: STATUS, CAPABILITY, a wider (still PEEK-only) fetch."""

    def uid(self, command: str, *args):
        cmd = command.upper()
        if cmd == "SEARCH":
            return self._c.uid("SEARCH", *args)
        if cmd == "FETCH":
            spec = str(args[1]) if len(args) > 1 else ""
            if len(args) == 2 and _CHANGED_OK.match(spec):
                return self._c.uid("FETCH", *args)
            if not _FETCH_OK.match(spec) or len(args) != 2:
                raise mail_triage.ReadOnlyViolation("fetch without BODY.PEEK or with an unknown item")
            return self._c.uid("FETCH", *args)
        raise mail_triage.ReadOnlyViolation(f"IMAP command {cmd} refused")

    def status(self, mailbox: str, items: str):
        if not _STATUS_OK.match(items):
            raise mail_triage.ReadOnlyViolation("STATUS item refused")
        return self._c.status(mailbox, items)

    def capability(self):
        return self._c.capability()

    def enable(self, capability: str):
        """ENABLE of CONDSTORE or QRESYNC only: they change what the server reports, not what it stores."""
        cap = str(capability).upper()
        if cap not in ("CONDSTORE", "QRESYNC"):
            raise mail_triage.ReadOnlyViolation("ENABLE refused")
        return self._c.enable(cap)

    def vanished(self) -> List[int]:
        """The UIDs the last QRESYNC fetch said had been expunged (`* VANISHED (EARLIER) 4:6,9`), then forgotten."""
        try:
            _typ, data = self._c.response("VANISHED")
        except (imaplib.IMAP4.error, AttributeError):
            return []
        out: List[int] = []
        for chunk in data or []:
            text = chunk.decode("ascii", "replace") if isinstance(chunk, bytes) else str(chunk or "")
            for part in re.sub(r"^\s*\(EARLIER\)\s*", "", text).split(","):
                m = re.fullmatch(r"\s*(\d+)(?::(\d+))?\s*", part)
                if m:
                    a, b = int(m.group(1)), int(m.group(2) or m.group(1))
                    lo, hi = min(a, b), max(a, b)
                    out.extend(range(lo, min(hi, lo + MAX_CHANGED) + 1))
                if len(out) > MAX_CHANGED:
                    break
        return out[:MAX_CHANGED + 1]

    def idle_wait(self, seconds: float) -> bool:
        """IDLE (RFC 2177) on the SELECTED mailbox for at most `seconds` (never more than `IDLE_MAX_S`): True when the server
        announced a change (new mail, an expunge, a flag), False on a quiet timeout. The only two commands sent are IDLE and
        DONE; a client without the method (a test double) answers for itself."""
        own = getattr(self._c, "idle_wait", None)
        wait = max(1.0, min(float(seconds), IDLE_MAX_S))
        return bool(own(wait)) if own else _imaplib_idle(self._c, wait)

    def search_literal(self, args: List[str], literal: bytes):
        """UID SEARCH whose LAST argument is sent as an IMAP literal (a UTF-8 term: the quoted form is 7-bit only)."""
        self._c.literal = literal
        try:
            return self._c.uid("SEARCH", *args)
        finally:
            self._c.literal = None


def _imaplib_idle(c: Any, seconds: float) -> bool:
    """IDLE/DONE on a real `imaplib` client (`IMAP4.idle()` only exists from Python 3.14). The wait is a `select` on the socket,
    never a socket timeout inside `readline` (a timeout there poisons the buffered reader `imaplib` reads through), so a thread
    that waits here always ends by itself. IDLE only says «look»: the caller runs `changes()` before it idles and after every
    answer, which also covers an announcement that arrived in the same packet as the server's `+ idling`."""
    import select
    tag = c._new_tag()
    c.send(tag + b" IDLE\r\n")
    first = c.readline()
    if not first.startswith(b"+"):
        raise imaplib.IMAP4.error("the server refused IDLE")
    sock = c.sock
    deadline = time.monotonic() + seconds
    changed = False
    while not changed:
        left = deadline - time.monotonic()
        if left <= 0:
            break
        if not (getattr(sock, "pending", lambda: 0)() or select.select([sock], [], [], min(left, 30.0))[0]):
            continue
        line = c.readline()
        if not line:
            raise imaplib.IMAP4.abort("the server closed the connection during IDLE")
        changed = bool(_IDLE_EVENT.match(line))
    c.send(b"DONE\r\n")
    while True:                                   # the tagged completion of IDLE (other untagged lines may come first)
        line = c.readline()
        if not line:
            raise imaplib.IMAP4.abort("the server closed the connection after DONE")
        if line.startswith(tag):
            break
        changed = changed or bool(_IDLE_EVENT.match(line))
    return changed


def reconnect_delay(failures: int, rand: Callable[[], float]) -> float:
    """Seconds to wait before the next IDLE connection after `failures` in a row: 2, 4, 8 ... capped at 5 minutes, with up to
    +-25% jitter so every mailbox of one server does not come back at the same second."""
    base = min(300.0, 2.0 ** max(1, min(failures, 9)))
    return base * (0.75 + 0.5 * rand())


@dataclass
class ImapConfig:
    host: str
    port: int = 993
    login: str = ""
    password: str = ""
    security: str = "tls"                      # tls (implicit) | starttls; there is no plaintext option
    own: str = ""                              # the mailbox's own address


class _PinnedIMAP(imaplib.IMAP4):
    def __init__(self, host: str, ip: str, port: int, timeout: float):
        self._ip = ip
        super().__init__(host, port, timeout=timeout)

    def _create_socket(self, timeout):
        return socket.create_connection((self._ip, self.port), timeout)


class _PinnedIMAPS(imaplib.IMAP4_SSL):
    def __init__(self, host: str, ip: str, port: int, ctx: ssl.SSLContext, timeout: float):
        self._ip = ip
        super().__init__(host, port, ssl_context=ctx, timeout=timeout)

    def _create_socket(self, timeout):
        sock = socket.create_connection((self._ip, self.port), timeout)
        return self.ssl_context.wrap_socket(sock, server_hostname=self.host)       # the certificate is checked against the NAME


def default_connect(cfg: ImapConfig) -> Any:
    """A verified-TLS imaplib client. `ssl.create_default_context()` checks the certificate chain AND the host name.
    The host is checked against `hostpolicy` at EVERY connection and the socket goes to the address that was checked
    (no second resolution: DNS rebinding after the check cannot redirect it)."""
    if cfg.security not in ("tls", "starttls"):
        raise B.MailError("mail.tls_required", "plaintext IMAP is never used")
    from .. import hostpolicy
    ip = hostpolicy.pin(cfg.host, cfg.port)
    ctx = ssl.create_default_context()
    if cfg.security == "tls":
        c = _PinnedIMAPS(cfg.host, ip, cfg.port, ctx, 60)
    else:
        c = _PinnedIMAP(cfg.host, ip, cfg.port, 60)
        c.starttls(ssl_context=ctx)
    c.login(cfg.login, cfg.password)
    return c


# ── modified UTF-7 (RFC 3501 §5.1.3) for folder names ───────────────────────

def utf7_decode(s: str) -> str:
    def conv(m: "re.Match[str]") -> str:
        if m.group(1) == "":
            return "&"
        b = m.group(1).replace(",", "/")
        b += "=" * (-len(b) % 4)
        try:
            return base64.b64decode(b).decode("utf-16-be")
        except (ValueError, UnicodeDecodeError):
            return m.group(0)
    return re.sub(r"&([^-]*)-", conv, s)


def _q(name: str) -> str:
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _fh(name: str) -> str:
    return hashlib.sha1(name.encode("utf-8", "replace")).hexdigest()[:8]


_LIST = re.compile(r'^\((?P<fl>[^)]*)\)\s+(?:"(?P<d>(?:[^"\\]|\\.)*)"|NIL)\s+(?P<n>.+)$')


def parse_list(lines: List[Any]) -> List[Tuple[str, str, List[str]]]:
    """[(raw name, delimiter, lower-cased flags)] of a LIST answer."""
    out = []
    for raw in lines or []:
        line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
        m = _LIST.match(line.strip())
        if not m:
            continue
        name = m.group("n").strip()
        if name.startswith('"') and name.endswith('"'):
            name = name[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        out.append((name, m.group("d") or "", m.group("fl").lower().split()))
    return out


def parse_fetch(data: Any) -> List[Dict[str, Any]]:
    """imaplib FETCH data → one dict per message: `uid`, `flags`, `size`, `date`, `lit` {section label: bytes}. The
    attributes of one message are spread over several tuples and a trailing bytes item; they are joined first."""
    msgs: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    for item in data or []:
        if isinstance(item, tuple) and len(item) >= 2:
            meta = item[0].decode("utf-8", "replace") if isinstance(item[0], bytes) else str(item[0])
            if re.match(r"^\s*\d+\s+\(", meta) or cur is None:
                cur = {"meta": "", "lit": {}}
                msgs.append(cur)
            cur["meta"] += " " + meta
            label = "text" if re.search(r"BODY\[TEXT\]", meta, re.I) else "header" if re.search(r"HEADER", meta, re.I) else "full"
            cur["lit"][label] = bytes(item[1])
        elif isinstance(item, bytes) and cur is not None:
            cur["meta"] += " " + item.decode("utf-8", "replace")
    for m in msgs:
        t = m["meta"]
        um = re.search(r"UID (\d+)", t)
        fm = re.search(r"FLAGS \(([^)]*)\)", t)
        sm = re.search(r"RFC822\.SIZE (\d+)", t)
        dm = re.search(r'INTERNALDATE "([^"]+)"', t)
        m.update(uid=um.group(1) if um else "", flags=(fm.group(1).lower().split() if fm else []),
                 size=int(sm.group(1)) if sm else 0, date=dm.group(1) if dm else "")
    return [m for m in msgs if m["uid"]]


def _gmail_gaps() -> Any:
    from ... import gmail_api                      # the one `Gaps` type the service already knows (counts per code + capped ids)
    return gmail_api.Gaps()


def _internal_iso(s: str) -> str:
    try:
        return datetime.strptime(s, "%d-%b-%Y %H:%M:%S %z").astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    except ValueError:
        return ""


def thread_id_of(hdr: Dict[str, str]) -> str:
    """Folder-agnostic: the owner's reply in Sent and the mail it answers share one thread. `m<b64 root Message-ID>`, or
    `s<b64 normalised subject>` when there is no Message-ID to root it on."""
    key = M.thread_root(hdr.get("message-id", ""), hdr.get("in-reply-to", ""), hdr.get("references", ""), hdr.get("subject", ""))
    return key[0] + base64.urlsafe_b64encode(key[1].encode()).decode().rstrip("=")


def _snippet(header: bytes, text: bytes) -> str:
    """≤200 chars of cleaned text from the first bytes of the body (the header gives the type and the encoding)."""
    from email import message_from_bytes, policy
    try:
        msg = message_from_bytes(header.rstrip() + b"\r\n\r\n" + text, policy=policy.default)
        part = msg.get_body(preferencelist=("plain", "html")) if hasattr(msg, "get_body") else None
        if part is None:
            part = msg
        try:
            body = part.get_content()
        except (LookupError, ValueError, AttributeError):
            body = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
        if isinstance(body, bytes):
            body = body.decode("utf-8", "replace")
        html = part.get_content_type() == "text/html"
        return B.clip(mail_text.clean_mail_text(None, str(body)) if html else mail_text.clean_mail_text(str(body)), 200)
    except Exception:  # noqa: BLE001 - a truncated or odd body must never break a list
        return ""


# What the provider says when it is protecting the account (RFC 5530 response codes and the usual wording): keep away for a
# while, longer each time, instead of retrying into a lock that would also cut the person's phone off.
_PROTECT = re.compile(r"\[(?:ALERT|THROTTLED|LIMIT|OVERQUOTA|UNAVAILABLE)\]|too many (?:connections|requests|login)|"
                      r"bandwidth limit|download limit|overquota", re.I)
BACKOFF_S = (3600.0, 7200.0, 14400.0, 28800.0, 43200.0)       # 1 h, 2 h, 4 h, 8 h, then 12 h
LOGIN_PAUSE_S = 1800.0                                         # a refused login: do not hammer it with the same password


MAX_SINGLE_FAILURES = 8        # per call: past this the server is broadly unwell, the rest is counted without more round trips


def fetch_resilient(g: "ReadGuard", uids: List[str], spec: str, note: Callable[[str, str], None],
                    pace: Optional[Callable[[int], None]] = None) -> List[Any]:
    """FETCH `uids`; a batch the server answers with NO/BAD (or a tagged error) is split in halves and retried, down to one
    message, so ONE unreadable message costs only itself and never the 49 next to it. The ones that still fail are
    reported to `note(uid, status)` (a visible counter, see `error_counters`), never dropped silently. A broken connection
    (`abort`, EOF, a socket error) still propagates: that is the caller's reconnect path, not a bad message."""
    out: List[Any] = []
    todo: List[List[str]] = [uids[i:i + BATCH] for i in range(0, len(uids), BATCH)]
    failures = 0
    while todo:
        part = todo.pop(0)
        if failures >= MAX_SINGLE_FAILURES:
            for u in part:
                note(u, "SKIPPED")
            continue
        if pace is not None:
            pace(len(part))
        try:
            typ, data = g.uid("FETCH", ",".join(part), spec)
        except imaplib.IMAP4.abort:
            raise
        except imaplib.IMAP4.error as e:                 # imaplib raises on a tagged BAD
            if _PROTECT.search(str(e)):
                raise                                    # the provider is protecting the account: that is a pause, not a bad message
            typ, data = "BAD", None
        if typ == "OK":
            out.append(data)
            continue
        if _PROTECT.search(" ".join(x.decode("utf-8", "replace") if isinstance(x, bytes) else str(x) for x in (data or []))):
            raise imaplib.IMAP4.error(" ".join(x.decode("utf-8", "replace") if isinstance(x, bytes) else str(x) for x in (data or [])))
        if len(part) == 1:
            failures += 1
            note(part[0], str(typ)[:12] or "NO")
            continue
        half = len(part) // 2
        todo[0:0] = [part[:half], part[half:]]
    return out


class ImapAdapter:
    kind = "imap"
    caps = B.CAPS_READ | {"meta_by_id", "id_listing"}
    _backoff_until = 0.0                             # class defaults: the Gmail subclass does not run this __init__
    _backoff_n = 0
    _login_until = 0.0
    _idle_g: Optional[ReadGuard] = None              # the IDLE connection (its own: IDLE would block every read on the shared one)
    _idle_lock: Optional[threading.Lock] = None
    _idle_ok = True                                  # a subclass that cannot IDLE (Gmail over IMAP) sets False
    _idle_failures = 0

    def __init__(self, cfg: ImapConfig, *, connect: Optional[Callable[[ImapConfig], Any]] = None,
                 clock: Callable[[], float] = time.monotonic):
        self.cfg = cfg
        self._connect = connect or default_connect
        self._clock = clock
        self._backoff_until = 0.0                    # the provider asked us to slow down until then (monotonic)
        self._backoff_n = 0                          # consecutive protective answers: 0 = none
        self._login_until = 0.0
        self._g: Optional[ReadGuard] = None
        self._lock = threading.Lock()
        self._folders: Optional[List[Tuple[str, str, List[str]]]] = None
        self.gaps = _gmail_gaps()                    # messages a read could not get: the sync keeps their ids and retries them
        self._errs: Counter = Counter()              # (op, status, reason) -> answers that were not OK, for `last_errors`
        self._fetch_ctx = ("", 0)                    # (folder hash, uidvalidity) of the fetch in progress, for the gap ids

    def error_counters(self) -> List[Dict[str, Any]]:
        """Failed answers per (operation, IMAP status, reason) since this adapter was made: counts only, nothing from the mail."""
        return [{"op": op, "status": st, "reason": rs, "count": n} for (op, st, rs), n in sorted(self._errs.items())]

    def _note_unreadable(self, uid: str, status: str) -> None:
        self._errs[("fetch", status, "unreadable_message")] += 1
        fh, uv = self._fetch_ctx
        if fh:
            self.gaps.note(f"i:{fh}.{uv}.{uid}", "mail.unreadable")

    # ── the single guarded connection (blocking; always called through a thread) ──
    def _conn(self) -> ReadGuard:
        if self._g is None:
            try:
                self._g = ReadGuard(self._connect(self.cfg))
            except imaplib.IMAP4.error as e:
                if _PROTECT.search(str(e)):
                    self._protect()
                    raise B.MailError("mail.rate_limited", "the mail server asked us to slow down") from None
                self._login_until = self._clock() + LOGIN_PAUSE_S
                raise B.MailError("mail.login_failed", "the mail server refused the login") from None
            except (OSError, ssl.SSLError):
                raise B.MailError("mail.unreachable", "the mail server could not be reached") from None
        return self._g

    async def _run(self, fn: Callable[[ReadGuard], Any]) -> Any:
        def go() -> Any:
            with self._lock:
                self._gate()
                try:
                    out = fn(self._conn())
                    self._backoff_n = 0            # a good answer ends the slow-down series
                    return out
                except (imaplib.IMAP4.error, OSError, ssl.SSLError, EOFError) as e:
                    self._g = None                 # the next call reconnects
                    if isinstance(e, B.MailError):
                        raise
                    if _PROTECT.search(str(e)):
                        self._protect()
                        raise B.MailError("mail.rate_limited", "the mail server asked us to slow down") from None
                    raise B.MailError("mail.provider", "the mail server did not answer correctly") from None
        return await asyncio.to_thread(go)

    def _protect(self) -> None:
        self._backoff_until = self._clock() + BACKOFF_S[min(self._backoff_n, len(BACKOFF_S) - 1)]
        self._backoff_n += 1

    def _gate(self) -> None:
        """While the provider's slow-down or the login pause lasts nothing is sent: the answer is the stable code."""
        now = self._clock()
        if now < self._backoff_until:
            raise B.MailError("mail.rate_limited", "waiting after the mail server asked us to slow down")
        if now < self._login_until and self._g is None:
            raise B.MailError("mail.login_failed", "the login was refused a moment ago; not trying again yet")

    def close(self) -> None:
        self._drop_idle()
        g, self._g = self._g, None
        if g is not None:
            try:
                g.logout()
            except Exception:  # noqa: BLE001
                pass

    # ── folders ────────────────────────────────────────────────────────────
    def _list(self, g: ReadGuard) -> List[Tuple[str, str, List[str]]]:
        if self._folders is None:
            typ, data = g.list()
            self._folders = parse_list(data) if typ == "OK" else []
        return self._folders

    def _by_hash(self, g: ReadGuard, fh: str) -> str:
        for name, _d, _f in self._list(g):
            if _fh(name) == fh:
                return name
        raise B.MailError("mail.not_found", "unknown folder")

    def _status(self, g: ReadGuard, name: str, modseq: bool = False) -> Dict[str, int]:
        typ, data = g.status(_q(name), "(MESSAGES UIDNEXT UIDVALIDITY UNSEEN" + (" HIGHESTMODSEQ)" if modseq else ")"))
        t = " ".join(x.decode("utf-8", "replace") if isinstance(x, bytes) else str(x) for x in (data or []))
        return {k.lower(): int(v) for k, v in re.findall(r"(MESSAGES|UIDNEXT|UIDVALIDITY|UNSEEN|HIGHESTMODSEQ) (\d+)", t)} if typ == "OK" else {}

    @staticmethod
    def _caps(g: ReadGuard) -> frozenset:
        """What the server announces, asked once per connection (it is cached on the guard, so a reconnect asks again)."""
        got = g.__dict__.get("_eri_caps")
        if got is None:
            words: List[str] = []
            try:
                typ, data = g.capability()
                for x in (data or []) if typ == "OK" else []:
                    words += (x.decode("ascii", "replace") if isinstance(x, bytes) else str(x)).upper().split()
            except (imaplib.IMAP4.error, OSError, AttributeError):
                words = []                                   # not being able to ask is the same as «nothing extra»
            got = g.__dict__["_eri_caps"] = frozenset(words)
        return got

    def _enable(self, g: ReadGuard, cap: str) -> bool:
        done = g.__dict__.setdefault("_eri_enabled", set())
        if cap not in done:
            try:
                g.enable(cap)
            except (imaplib.IMAP4.error, AttributeError):
                return False
            done.add(cap)
        return True

    def _moved(self, g: ReadGuard, fh: str, uv: int, below: int, old_ms: int, qresync: bool) -> Optional[Tuple[List[str], List[str]]]:
        """(updated ids, removed ids) of the INBOX UIDs under `below` since `old_ms`; None = too many, ask for a resync."""
        if qresync and not self._enable(g, "QRESYNC"):
            qresync = False
        g.select(_q("INBOX"), readonly=True)
        g.vanished()                                              # forget anything left from an earlier answer
        typ, data = g.uid("FETCH", f"1:{below}", f"(UID FLAGS) (CHANGEDSINCE {old_ms}{' VANISHED' if qresync else ''})")
        rows = [int(m.group(1)) for x in (data or []) if typ == "OK"
                for m in [re.search(r"\bUID (\d+)", (x.decode("utf-8", "replace") if isinstance(x, bytes) else str(x)))] if m]
        gone = g.vanished() if qresync else []
        if len(rows) > MAX_CHANGED or len(gone) > MAX_CHANGED:
            return None
        mk = lambda u: f"i:{fh}.{uv}.{u}"                         # noqa: E731
        return [mk(u) for u in rows if u <= below], [mk(u) for u in gone]

    async def folders(self) -> List[B.Folder]:
        def go(g: ReadGuard) -> List[B.Folder]:
            out = []
            for name, _d, flags in self._list(g)[:60]:
                if "\\noselect" in flags or "\\nonexistent" in flags:
                    continue
                role = "inbox" if name.upper() == "INBOX" else next((r for f, r in _SPECIAL.items() if f in flags), "none")
                st = self._status(g, name)
                out.append(B.Folder(id=name, name=utf7_decode(name), role=role, kind="folder",
                                    unread=st.get("unseen", 0), total=st.get("messages", 0)))
            order = {r: i for i, r in enumerate(("inbox", "starred", "important", "sent", "drafts", "archive", "all", "spam", "trash", "none"))}
            return sorted(out, key=lambda f: (order.get(f.role, 9), f.name.lower()))
        return await self._run(go)

    # ── list / search ──────────────────────────────────────────────────────
    def _envelopes(self, g: ReadGuard, name: str, uv: int, uids: List[str]) -> List[B.Envelope]:
        fh, out = _fh(name), []
        spec = (f"(UID FLAGS RFC822.SIZE INTERNALDATE BODY.PEEK[HEADER.FIELDS ({HDR_FIELDS})] "
                f"BODY.PEEK[TEXT]<0.{SNIPPET_BYTES}>)")
        self._fetch_ctx = (fh, uv)
        for data in fetch_resilient(g, uids, spec, self._note_unreadable):
            for m in parse_fetch(data):
                out.append(self._envelope(fh, name, uv, m))
        return out

    def _envelope(self, fh: str, name: str, uv: int, m: Dict[str, Any]) -> B.Envelope:
        hdr = M.headers_of(m["lit"].get("header", b""))
        fname, faddr = M.from_parts(hdr.get("from", ""))
        thread = thread_id_of(hdr)
        flags = m["flags"]
        ctype = hdr.get("content-type", "").lower()
        msg = mail_triage.Msg(headers=hdr, folder="spam" if name.lower() in ("junk", "spam") else "inbox" if name.upper() == "INBOX" else "all",
                              thrid=thread, uid=m["uid"])
        return B.Envelope(
            id=f"i:{fh}.{uv}.{m['uid']}", thread_id=thread, from_name=fname, from_addr=faddr, to=M.addrs(hdr.get("to", "")),
            cc=M.addrs(hdr.get("cc", "")), bcc=M.addrs(hdr.get("bcc", "")), subject=hdr.get("subject", ""), snippet=_snippet(m["lit"].get("header", b""), m["lit"].get("text", b"")),
            date=_internal_iso(m["date"]) or M.iso_date(hdr.get("date", "")), seen="\\seen" in flags, flagged="\\flagged" in flags,
            has_attachment=("multipart/mixed" in ctype or "multipart/report" in ctype), containers=[name], size=m["size"],
            message_id=hdr.get("message-id", ""), in_reply_to=hdr.get("in-reply-to", ""), list_id=hdr.get("list-id", ""),
            references=T.message_ids(hdr.get("references", "")), msg=msg)

    def _search(self, g: ReadGuard, name: str, crit: List[str], literal: Optional[bytes] = None) -> Tuple[int, List[str]]:
        st = self._status(g, name)
        g.select(_q(name), readonly=True)
        typ, data = g.search_literal(crit, literal) if literal is not None else g.uid("SEARCH", *crit)
        uids = data[0].decode().split() if typ == "OK" and data and data[0] else []
        return st.get("uidvalidity", 0), sorted(uids, key=int, reverse=True)

    async def _page(self, name: str, crit: List[str], literal: Optional[bytes], cursor: Optional[str], limit: int,
                    scope_key: str, post: Optional[Callable[[B.Envelope], bool]] = None) -> B.Page:
        st = B.read_cursor(cursor, scope_key) or {}
        limit = max(1, min(limit, 100))

        def go(g: ReadGuard) -> B.Page:
            uv, uids = self._search(g, name, crit, literal)
            before = int(st.get("b", 0) or 0)
            if before:
                uids = [u for u in uids if int(u) < before]
            out: List[B.Envelope] = []
            idx, last = 0, 0
            while idx < len(uids) and len(out) < limit:          # a post-filter may need more than one batch
                chunk = uids[idx:idx + max(limit, 25)]
                got = {e.id.rsplit(".", 1)[1]: e for e in self._envelopes(g, name, uv, chunk)}
                for u in chunk:
                    idx += 1
                    e = got.get(u)
                    if e is not None and (post is None or post(e)):
                        out.append(e)
                        last = int(u)
                        if len(out) >= limit:
                            break
            nxt = B.make_cursor(scope_key, {"b": last}) if idx < len(uids) and out else None
            return B.Page(out, nxt)
        return await self._run(go)

    @staticmethod
    def _ascii(v: str) -> bool:
        return all(ord(c) < 128 for c in v)

    async def list(self, scope: B.Scope, cursor: Optional[str], limit: int) -> B.Page:
        crit: List[str] = []
        if scope.since:
            crit += ["SINCE", date.fromisoformat(scope.since).strftime("%d-%b-%Y")]
        if scope.until:
            crit += ["BEFORE", date.fromisoformat(scope.until).strftime("%d-%b-%Y")]
        if scope.unread_only:
            crit.append("UNSEEN")
        return await self._page(scope.container or "INBOX", crit or ["ALL"], None, cursor, limit, scope.key())

    async def search(self, q: Any, cursor: Optional[str], limit: int) -> B.Page:
        q = q if isinstance(q, Q.Query) else Q.parse(str(q))
        crit: List[str] = []
        non_ascii: List[Tuple[str, str]] = []
        local: List[Tuple[str, str]] = []
        for field, vals in (("TEXT", q.text + q.filename), ("FROM", q.from_), ("TO", q.to), ("SUBJECT", q.subject)):
            for v in vals:
                if self._ascii(v):
                    crit += [field, _q(v)]
                elif not non_ascii:
                    non_ascii.append((field, v))
                else:
                    local.append((field, v))
        if q.unread:
            crit.append("UNSEEN")
        if q.after:
            crit += ["SINCE", date.fromisoformat(q.after).strftime("%d-%b-%Y")]
        if q.before:
            crit += ["BEFORE", date.fromisoformat(q.before).strftime("%d-%b-%Y")]
        literal = None
        if non_ascii:
            crit = ["CHARSET", "UTF-8"] + crit + [non_ascii[0][0]]
            literal = non_ascii[0][1].encode("utf-8")
        needle = [v.lower() for _f, v in local]

        def post(e: B.Envelope) -> bool:
            if q.has_attachment and not e.has_attachment:
                return False
            hay = f"{e.subject} {e.from_name} {e.from_addr} {e.snippet}".lower()
            return all(n in hay for n in needle)
        key = "search|" + repr(q) + "|" + str(q.container)
        return await self._page(q.container or "INBOX", crit or ["ALL"], literal, cursor, limit, key, post)

    async def thread(self, thread_id: str) -> List[B.Envelope]:
        """Every message of the thread in the Inbox AND in the Sent folder (the owner's replies live there)."""
        key = thread_id or ""
        if not re.fullmatch(r"[ms][A-Za-z0-9_-]{1,400}", key):
            raise B.MailError("mail.not_found", "unknown thread")
        by_subject = key[0] == "s"
        try:
            val = base64.urlsafe_b64decode(key[1:] + "=" * (-len(key[1:]) % 4)).decode()
        except (ValueError, UnicodeDecodeError):
            raise B.MailError("mail.not_found", "unknown thread") from None
        val = re.sub(r"[^\x00-\x7f]", "", val)

        def go(g: ReadGuard) -> List[B.Envelope]:
            out: List[B.Envelope] = []
            for name in self._thread_folders(g):
                crit = (["SUBJECT", _q(val)] if by_subject else
                        ["OR", "HEADER", "MESSAGE-ID", _q(val), "HEADER", "REFERENCES", _q(val)])
                uv, uids = self._search(g, name, crit)
                out += self._envelopes(g, name, uv, uids[:100])
            return sorted(out, key=lambda e: e.date)
        return await self._run(go)

    def _thread_folders(self, g: ReadGuard) -> List[str]:
        names = ["INBOX"]
        sent = self._role_folder(g, "sent")
        if sent and sent not in names:
            names.append(sent)
        return names

    def _role_folder(self, g: ReadGuard, role: str) -> Optional[str]:
        flag = next((f for f, r in _SPECIAL.items() if r == role), "")
        for name, _d, flags in self._list(g):
            if flag in flags and "\\noselect" not in flags:
                return name
        return None

    async def sent_container(self) -> Optional[str]:
        return await self._run(lambda g: self._role_folder(g, "sent"))

    async def ids(self, container: str, since: Optional[str] = None) -> List[str]:
        """Every message id in a folder (inside the window): the one `UID SEARCH` the store diffs against, so mail that
        was deleted or moved elsewhere leaves the list (SPEC §941.2.2: the QRESYNC-less fallback)."""
        crit = ["ALL"] if not since else ["SINCE", date.fromisoformat(since).strftime("%d-%b-%Y")]

        def go(g: ReadGuard) -> List[str]:
            uv, uids = self._search(g, container, crit)
            fh = _fh(container)
            return [f"i:{fh}.{uv}.{u}" for u in uids]
        return await self._run(go)

    # ── one message ────────────────────────────────────────────────────────
    @staticmethod
    def _split(mid: str) -> Tuple[str, int, str]:
        m = re.fullmatch(r"i:([0-9a-f]{8})\.(\d{1,12})\.(\d{1,12})", mid or "")
        if not m:
            raise B.MailError("mail.not_found", "unknown message")
        return m.group(1), int(m.group(2)), m.group(3)

    def _fetch_raw(self, g: ReadGuard, mid: str) -> Tuple[str, int, bytes, str]:
        fh, uv, uid = self._split(mid)
        name = self._by_hash(g, fh)
        now = self._status(g, name).get("uidvalidity", 0)
        if now != uv:
            raise B.MailError("mail.not_found", "the folder was renumbered: refresh the list")
        g.select(_q(name), readonly=True)
        typ, data = g.uid("FETCH", uid, f"(UID INTERNALDATE BODY.PEEK[]<0.{MAX_RAW}>)")
        got = parse_fetch(data) if typ == "OK" else []
        if not got:
            raise B.MailError("mail.not_found", "unknown message")
        return name, uv, got[0]["lit"].get("full", b""), _internal_iso(got[0].get("date", ""))

    async def raw(self, mid: str) -> bytes:
        return (await self._run(lambda g: self._fetch_raw(g, mid)))[2]

    async def message(self, mid: str, *, fetch: str = "text") -> B.Message:
        if fetch == "metadata":
            fh, uv, uid = self._split(mid)

            def meta(g: ReadGuard) -> B.Envelope:
                name = self._by_hash(g, fh)
                if self._status(g, name).get("uidvalidity", 0) != uv:
                    raise B.MailError("mail.not_found", "the folder was renumbered: refresh the list")
                g.select(_q(name), readonly=True)
                got = self._envelopes(g, name, uv, [uid])
                if not got:
                    raise B.MailError("mail.not_found", "unknown message")
                return got[0]
            return B.Message(await self._run(meta))
        name, uv, raw, arrived = await self._run(lambda g: self._fetch_raw(g, mid))
        text, html, atts, inline, hdrs, _parts = M.body_parts(raw)
        fh, _uv, uid = self._split(mid)
        fname, faddr = M.from_parts(hdrs.get("from", ""))
        env = B.Envelope(id=mid, thread_id=thread_id_of(hdrs),
                         from_name=fname, from_addr=faddr, to=M.addrs(hdrs.get("to", "")), cc=M.addrs(hdrs.get("cc", "")), bcc=M.addrs(hdrs.get("bcc", "")),
                         subject=hdrs.get("subject", ""), date=arrived or M.iso_date(hdrs.get("date", "")), attachments=atts,
                         has_attachment=bool(atts), containers=[name], size=len(raw), message_id=hdrs.get("message-id", ""),
                         in_reply_to=hdrs.get("in-reply-to", ""), list_id=hdrs.get("list-id", ""),
                         references=T.message_ids(hdrs.get("references", "")))
        return B.Message(env, text, html, atts, hdrs, inline)

    async def attachment(self, mid: str, att_id: str) -> AsyncIterator[bytes]:
        raw = await self.raw(mid)
        _t, _h, atts, _i, _hd, parts = M.body_parts(raw)
        m = re.fullmatch(r"p(\d{1,3})", att_id or "")
        if not m or int(m.group(1)) >= len(parts):
            raise B.MailError("mail.not_found", "unknown attachment")
        data = parts[int(m.group(1))].get_payload(decode=True) or b""
        for i in range(0, len(data), 65536):
            yield data[i:i + 65536]

    # ── changes / estimate ─────────────────────────────────────────────────
    async def changes(self, since: Optional[str]) -> B.Changes:
        """INBOX only: cursor = {uv, next[, ms]} (UIDVALIDITY, UIDNEXT, HIGHESTMODSEQ). New mail = every UID from the old UIDNEXT;
        a changed UIDVALIDITY = `reset` (every UID of the folder is void: the store re-matches by Message-ID, SPEC §941.2.2).
        With CONDSTORE (RFC 7162) the flags that changed elsewhere come back as `updated`; with QRESYNC the expunged UIDs as
        `removed`. A server with neither, or a cursor from before `ms` existed, gives exactly what it gave before."""
        import json

        def go(g: ReadGuard) -> B.Changes:
            caps = self._caps(g)
            cond = "CONDSTORE" in caps or "QRESYNC" in caps
            st = self._status(g, "INBOX", modseq=cond)
            uv, nxt, ms = st.get("uidvalidity", 0), st.get("uidnext", 1), st.get("highestmodseq", 0)
            cur = json.dumps({"uv": uv, "next": nxt, **({"ms": ms} if cond and ms else {})})
            if not since:
                return B.Changes(cursor=cur)
            try:
                old = json.loads(since)
                if not isinstance(old, dict) or int(old.get("uv", -1)) != uv:
                    return B.Changes(cursor=cur, reset=True)
                lo = int(old.get("next", 1))
                old_ms = int(old["ms"]) if old.get("ms") is not None else None
            except (ValueError, TypeError):
                return B.Changes(cursor=cur, reset=True)
            fh = _fh("INBOX")
            updated: List[str] = []
            removed: List[str] = []
            if cond and old_ms is not None and ms > old_ms and lo > 1:
                moved = self._moved(g, fh, uv, lo - 1, old_ms, "QRESYNC" in caps)
                if moved is None:
                    return B.Changes(cursor=cur, reset=True)
                updated, removed = moved
                updated = [m for m in updated if m not in set(removed)]
            added: List[str] = []
            if nxt > lo:
                g.select(_q("INBOX"), readonly=True)
                typ, data = g.uid("SEARCH", "UID", f"{lo}:*")
                uids = [u for u in (data[0].decode().split() if typ == "OK" and data and data[0] else []) if int(u) >= lo]
                added = [f"i:{fh}.{uv}.{u}" for u in uids]
            return B.Changes(cursor=cur, added=added, updated=updated, removed=removed)
        return await self._run(go)

    # ── IDLE: «something changed» without polling ──────────────────────────
    async def idle_supported(self) -> bool:
        """True when this server announces IDLE (and this adapter is not one that never idles)."""
        if not self._idle_ok:
            return False
        return "IDLE" in await self._run(self._caps)

    async def idle_wait(self, seconds: float) -> bool:
        """Block (in a thread) until the server says the INBOX changed or `seconds` pass (capped at `IDLE_MAX_S`, under the 29
        minutes servers allow). Own connection, so reads on the shared one never wait for it. True = changed, False = quiet.
        A connection that breaks is dropped and reported as `mail.unreachable`; the caller waits `reconnect_delay(n, ...)`
        and asks again, and the next `changes()` picks up whatever happened meanwhile (IDLE only says «look», never «what»)."""
        if not self._idle_ok:
            raise B.MailError("mail.unsupported", "this connection does not idle")

        def go() -> bool:
            lock = self._idle_lock
            if lock is None:
                lock = self._idle_lock = threading.Lock()
            with lock:
                self._gate()
                try:
                    g = self._idle_g
                    if g is None:
                        g = ReadGuard(self._connect(self.cfg))
                        if "IDLE" not in self._caps(g):
                            self._idle_g = g
                            raise B.MailError("mail.unsupported", "the server does not announce IDLE")
                        g.select(_q("INBOX"), readonly=True)
                        self._idle_g = g
                    out = g.idle_wait(seconds)
                    self._idle_failures = 0
                    return out
                except B.MailError:
                    raise
                except (imaplib.IMAP4.error, OSError, ssl.SSLError, EOFError) as e:
                    self._drop_idle()
                    self._idle_failures += 1
                    if _PROTECT.search(str(e)):
                        self._protect()
                        raise B.MailError("mail.rate_limited", "the mail server asked us to slow down") from None
                    raise B.MailError("mail.unreachable", "the IDLE connection broke") from None
        return await asyncio.to_thread(go)

    def _drop_idle(self) -> None:
        g, self._idle_g = self._idle_g, None
        if g is not None:
            try:
                g.logout()
            except Exception:  # noqa: BLE001
                pass

    async def estimate(self) -> B.Estimate:
        def go(g: ReadGuard) -> B.Estimate:
            n = sum(self._status(g, name).get("messages", 0) for name, _d, fl in self._list(g)[:60] if "\\noselect" not in fl)
            return B.Estimate(messages=n)
        return await self._run(go)
