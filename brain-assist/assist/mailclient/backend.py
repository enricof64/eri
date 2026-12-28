# SPDX-License-Identifier: MPL-2.0
"""The `MailBackend` contract (SPEC §941.2): ONE read interface, adapters per protocol.

The UI, the store and the sync know only this module. They never branch on a provider name, only on `caps`.
The READ side is `MailBackend`: the read adapters (`adapters/`) implement only it and a source scan keeps them free of any
write verb. The WRITE side (slice 3) is `MailWriter`, below: one `apply(ops)` that lives ONLY in `write/` and is reached ONLY
through `write/actions.py`, which checks the three conditions (operator flag, the person's own `write_enabled`, the provider's
scope) before it asks the writer to do anything. A backend object never has both halves.
"""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Dict, FrozenSet, List, Optional, Protocol, Tuple

ROLES = ("inbox", "sent", "drafts", "trash", "spam", "archive", "all", "important", "starred", "none")
CAPS_READ = frozenset({"read", "search_server", "raw_fetch"})
CAPS_WRITE = frozenset({"write"})
#: What a person may ask the client to do to a selection of messages (SPEC §941.7). Permanent delete is not among them.
WRITE_OPS = ("read", "unread", "star", "unstar", "archive", "unarchive", "trash", "restore", "spam", "not_spam", "move",
             "label_add", "label_remove")
NEEDS_TARGET = ("move", "label_add", "label_remove")
#: The undo of each op (the id list is the same; `move` is undone by a `move` back, see `write/actions.py`).
INVERSE = {"read": "unread", "unread": "read", "star": "unstar", "unstar": "star", "archive": "unarchive", "unarchive": "archive",
           "trash": "restore", "restore": "trash", "spam": "not_spam", "not_spam": "spam", "label_add": "label_remove",
           "label_remove": "label_add", "move": "move"}


class MailError(Exception):
    """A provider problem, already cleaned: `code` is stable (`mail.*`), `str(e)` never holds mail content."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True)
class Folder:
    id: str
    name: str
    role: str = "none"            # one of ROLES
    kind: str = "folder"          # "folder" (a message is in exactly one) | "label" (in many: Gmail)
    unread: int = 0
    total: int = 0


@dataclass
class Attachment:
    id: str
    name: str
    size: int = 0
    mime: str = ""


@dataclass
class Envelope:
    """What a list row needs. Addresses are plain `name <addr>` strings as the provider returned them."""
    id: str                                   # opaque, namespaced: g:<gmail id> | i:<folderhash>.<uidvalidity>.<uid>
    thread_id: str = ""
    from_name: str = ""
    from_addr: str = ""
    to: List[str] = field(default_factory=list)
    cc: List[str] = field(default_factory=list)
    bcc: List[str] = field(default_factory=list)   # only what the provider kept in the message's own headers (a message the person SENT); never inferred
    subject: str = ""
    snippet: str = ""                         # already cleaned and at most 200 chars
    date: str = ""                            # ISO 8601, UTC
    seen: bool = False
    flagged: bool = False
    has_attachment: bool = False
    attachments: List[Attachment] = field(default_factory=list)
    containers: List[str] = field(default_factory=list)   # folder/label ids the message is in
    size: int = 0
    message_id: str = ""
    in_reply_to: str = ""
    list_id: str = ""
    references: List[str] = field(default_factory=list)   # the `<id>`s of the References header (conversation grouping)
    # The headers triage reads (lower-cased names), never stored. `msg` is the `mail_triage.Msg` built from them
    # (+ Gmail's own labels): the input of the smart views (SPEC §820).
    msg: Any = field(default=None, repr=False, compare=False)

    def sender(self) -> str:
        return f"{self.from_name} <{self.from_addr}>" if self.from_name and self.from_addr else self.from_addr or self.from_name


@dataclass
class Message:
    envelope: Envelope
    text: str = ""                            # the plain part, or "" when the message has only HTML
    html: Optional[str] = None                # the raw HTML part (untrusted: sanitised before it leaves the server)
    attachments: List[Attachment] = field(default_factory=list)
    headers: Dict[str, str] = field(default_factory=dict)
    inline: Dict[str, Tuple[str, bytes]] = field(default_factory=dict)   # content-id -> (mime, bytes) of inline images


@dataclass(frozen=True)
class Scope:
    container: Optional[str] = None
    since: Optional[str] = None               # ISO date
    until: Optional[str] = None
    unread_only: bool = False

    def key(self) -> str:
        return json.dumps([self.container, self.since, self.until, self.unread_only])


@dataclass
class Page:
    items: List[Envelope]
    next_cursor: Optional[str] = None
    # messages the provider listed but whose read failed one by one: (id, stable code). Empty for every adapter that
    # never isolates (IMAP); a caller that forgets old ids on a full listing must count these as seen.
    failed: List[Tuple[str, str]] = field(default_factory=list)


@dataclass
class Changes:
    cursor: str
    added: List[str] = field(default_factory=list)
    updated: List[str] = field(default_factory=list)
    removed: List[str] = field(default_factory=list)
    reset: bool = False                       # True: "your cursor is stale, resync"


@dataclass
class Estimate:
    messages: int = 0
    threads: int = 0
    bytes: int = 0


class MailBackend(Protocol):
    kind: str                                 # "gmail_api" | "imap" | "jmap"
    caps: FrozenSet[str]

    async def folders(self) -> List[Folder]: ...
    async def list(self, scope: Scope, cursor: Optional[str], limit: int) -> Page: ...
    async def thread(self, thread_id: str) -> List[Envelope]: ...
    async def message(self, mid: str, *, fetch: str = "text") -> Message: ...        # "metadata" | "text" | "raw"
    async def raw(self, mid: str) -> bytes: ...
    def attachment(self, mid: str, att_id: str) -> AsyncIterator[bytes]: ...
    async def search(self, q: Any, cursor: Optional[str], limit: int) -> Page: ...
    async def changes(self, since: Optional[str]) -> Changes: ...
    async def estimate(self) -> Estimate: ...


class MailWriter(Protocol):
    """The write half of one provider (SPEC §941.2.4). `apply` takes `[{op, ids, target?}]` and returns
    `{"applied": [id], "failed": [{"id", "code"}], "moved": {old_id: new_id}}`. It never raises for one message: a message
    that failed is in `failed` with a stable code. A provider-wide refusal (scope, auth) is a `MailError`."""
    kind: str
    caps: FrozenSet[str]

    async def apply(self, ops: List[Dict[str, Any]]) -> Dict[str, Any]: ...


# ── opaque cursors: only valid for the scope they were made for ─────────────

def make_cursor(scope_key: str, state: Dict[str, Any]) -> str:
    raw = json.dumps({"s": scope_key, "c": state}, separators=(",", ":"), sort_keys=True).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def read_cursor(cursor: Optional[str], scope_key: str) -> Optional[Dict[str, Any]]:
    """The state inside a cursor, `None` for no cursor. A cursor of another scope, or a garbled one, is a 400."""
    if not cursor:
        return None
    try:
        d = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        if d["s"] != scope_key or not isinstance(d["c"], dict):
            raise ValueError
        return d["c"]
    except (ValueError, KeyError, TypeError):
        raise MailError("mail.bad_cursor", "this page cursor is not valid for this list") from None


def clip(s: str, n: int) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"
