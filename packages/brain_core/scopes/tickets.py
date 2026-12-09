# SPDX-License-Identifier: AGPL-3.0-only
"""Native tickets of a work-space project — the pure rules (Phase 2 PR 1, SPEC §58).

Design: ``docs/design/work-phase2.md`` §2 (model), §5 (permissions); decision
record ``docs/adr/0003-work-tickets-in-postgres-and-sync.md``. Storage and
routes live in mem0-api (``tickets.py``); brain-assist reuses the key parser
and the workflow rules for ERI's tools.

No I/O here: ids, keys, the default workflow and its validation, field
normalisation. Every refusal is a :class:`TicketError` with a stable code (the
``X-Error-Code`` the web layer sends).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, List, Optional, Sequence, Tuple

from . import spaces as _sp

TICKET_PREFIX = "tk_"
COMMENT_PREFIX = "tc_"

TYPES: Tuple[str, ...] = ("bug", "feature", "task", "chore", "question")
PRIORITIES: Tuple[str, ...] = ("none", "low", "medium", "high", "urgent")
CATEGORIES: Tuple[str, ...] = ("backlog", "unstarted", "started", "review", "done", "cancelled")
#: Entering one of these needs ``tickets.close`` and sets ``closed_at``.
CLOSED_CATEGORIES = frozenset({"done", "cancelled"})
#: A custom workflow keeps at least one status in each (a tracker needs a
#: target for «reopened», «closed as completed», «closed as not planned»).
REQUIRED_CATEGORIES: Tuple[str, ...] = ("unstarted", "done", "cancelled")
LINK_KINDS: Tuple[str, ...] = ("pr", "commit", "branch", "conversation", "code_session",
                               "artifact", "doc", "decision", "ticket", "url")
RELATIONS: Tuple[str, ...] = ("relates", "blocks", "blocked_by", "duplicates")
TRUST: Tuple[str, ...] = ("member", "guest", "external")
#: SPEC §85: ERI (ERI Code) as an assignee and as the author of its own
#: comments. Not a person: the ':' marks a non-person, as ``sync:<provider>``
#: does (never a member, never notified, no «my work»). Only brain-assist sets
#: it, through the internal door, when it starts a session on the ticket.
ERI_ACTOR = "agent:eri"


_CREW_ACTOR_RE = re.compile(r"agent:crew:cr_[0-9a-f]{12}")


def is_crew_actor(who: Any) -> bool:
    """SPEC §854.5: a crew as an assignee (``agent:crew:cr_<12 hex>``). Like ERI it is an agent, not a person."""
    return bool(_CREW_ACTOR_RE.fullmatch(str(who or "").strip().lower()))


def is_agent(who: Any) -> bool:
    """An agent author / assignee (``agent:…``), not a person."""
    return str(who or "").startswith("agent:")

MAX_TITLE = 200
MAX_BODY_BYTES = 65536
MAX_LABELS = 20
MAX_LABEL_LEN = 50
MAX_STATUSES = 20
MAX_ESTIMATE = 1000

_STATUS_ID_RE = re.compile(r"[a-z][a-z0-9_]{1,31}")
_COLOR_RE = re.compile(r"#[0-9a-f]{6}")
_TICKET_ID_RE = re.compile(r"tk_[0-9A-HJKMNP-TV-Z]{26}")
_COMMENT_ID_RE = re.compile(r"tc_[0-9A-HJKMNP-TV-Z]{26}")
_KEY_REF_RE = re.compile(r"([A-Za-z][A-Za-z0-9]{1,9})-([0-9]{1,9})")
_NUM_REF_RE = re.compile(r"#?([0-9]{1,9})")
_URL_USERINFO_RE = re.compile(r"^[a-z][a-z0-9+.-]*://[^/@]*@", re.I)


class TicketError(ValueError):
    """A ticket request that must be refused: ``code`` is the X-Error-Code."""

    def __init__(self, message: str, code: str, status: int = 422):
        super().__init__(message)
        self.code = code
        self.status = status


# ── IDs and keys ─────────────────────────────────────────────────────────────

def new_ticket_id(now_ms: Optional[int] = None) -> str:
    return TICKET_PREFIX + _sp.new_ulid(now_ms)


def new_comment_id(now_ms: Optional[int] = None) -> str:
    return COMMENT_PREFIX + _sp.new_ulid(now_ms)


def is_ticket_id(v: Any) -> bool:
    return bool(_TICKET_ID_RE.fullmatch(str(v or "")))


def is_comment_id(v: Any) -> bool:
    return bool(_COMMENT_ID_RE.fullmatch(str(v or "")))


def ticket_key(project_key: Optional[str], number: int) -> str:
    """``ACME-12``; ``#12`` for a project without a key. Computed on read, so a
    renamed project key renames every key (design §13, decision 3)."""
    return f"{project_key}-{int(number)}" if project_key else f"#{int(number)}"


@dataclass(frozen=True)
class TicketRef:
    """How a URL names a ticket: ``kind`` is ``id``, ``key`` or ``number``."""

    kind: str
    value: str = ""
    project_key: str = ""
    number: int = 0


def parse_ref(ref: Any) -> TicketRef:
    """``tk_…`` (id), ``ACME-12`` (key, case-insensitive) or ``12`` / ``#12``
    (number: only meaningful inside one project)."""
    r = str(ref or "").strip()
    if is_ticket_id(r):
        return TicketRef("id", value=r)
    m = _KEY_REF_RE.fullmatch(r)
    if m:
        return TicketRef("key", project_key=m.group(1).upper(), number=int(m.group(2)))
    m = _NUM_REF_RE.fullmatch(r)
    if m and int(m.group(1)) >= 1:
        return TicketRef("number", number=int(m.group(1)))
    raise TicketError("ticket not found", "tickets.not_found", 404)


# ── Workflow ─────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Status:
    id: str
    name: str
    category: str

    def as_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "category": self.category}


#: Used until a project customises its workflow; never stored. The names are
#: the Italian defaults; clients translate by ``id`` for the default workflow.
DEFAULT_WORKFLOW: Tuple[Status, ...] = (
    Status("backlog", "Backlog", "backlog"),
    Status("todo", "Da fare", "unstarted"),
    Status("in_progress", "In corso", "started"),
    Status("in_review", "In revisione", "review"),
    Status("done", "Fatto", "done"),
    Status("cancelled", "Annullato", "cancelled"),
)
#: Status of a new ticket when none is given: the first ``unstarted`` one.
DEFAULT_NEW_CATEGORY = "unstarted"


def validate_workflow(items: Iterable[Any]) -> Tuple[Status, ...]:
    """Normalise a custom workflow or raise ``tickets.bad_workflow``."""
    out: List[Status] = []
    seen = set()
    for it in items or ():
        d = it if isinstance(it, dict) else getattr(it, "__dict__", {})
        sid = str(d.get("id") or "").strip().lower()
        name = " ".join(str(d.get("name") or "").split())
        cat = str(d.get("category") or "").strip().lower()
        if not _STATUS_ID_RE.fullmatch(sid):
            raise TicketError("status id: [a-z][a-z0-9_], 2-32 chars", "tickets.bad_workflow")
        if sid in seen:
            raise TicketError(f"status '{sid}' repeated", "tickets.bad_workflow")
        if not 1 <= len(name) <= 40:
            raise TicketError("status name: 1-40 characters", "tickets.bad_workflow")
        if cat not in CATEGORIES:
            raise TicketError(f"category must be one of {', '.join(CATEGORIES)}",
                              "tickets.bad_workflow")
        seen.add(sid)
        out.append(Status(sid, name, cat))
    if not out or len(out) > MAX_STATUSES:
        raise TicketError(f"a workflow has 1-{MAX_STATUSES} statuses", "tickets.bad_workflow")
    missing = [c for c in REQUIRED_CATEGORIES if not any(s.category == c for s in out)]
    if missing:
        raise TicketError(f"a workflow needs a status in: {', '.join(missing)}",
                          "tickets.bad_workflow")
    return tuple(out)


def find_status(workflow: Sequence[Status], status_id: Any) -> Status:
    sid = str(status_id or "").strip().lower()
    for s in workflow:
        if s.id == sid:
            return s
    raise TicketError(f"unknown status '{sid}' for this project", "tickets.bad_status")


def first_in(workflow: Sequence[Status], category: str) -> Optional[Status]:
    for s in workflow:
        if s.category == category:
            return s
    return None


def initial_status(workflow: Sequence[Status]) -> Status:
    return first_in(workflow, DEFAULT_NEW_CATEGORY) or workflow[0]


# ── Fields ───────────────────────────────────────────────────────────────────

def clean_title(v: Any) -> str:
    t = " ".join(str(v or "").split())
    if not 1 <= len(t) <= MAX_TITLE:
        raise TicketError(f"title: 1-{MAX_TITLE} characters", "tickets.bad_title")
    return t


def clean_body(v: Any, *, required: bool = False) -> str:
    b = str(v or "")
    if len(b.encode("utf-8")) > MAX_BODY_BYTES:
        raise TicketError("text: at most 64 KiB", "tickets.bad_body")
    if required and not b.strip():
        raise TicketError("text cannot be empty", "tickets.bad_body")
    return b


def clean_choice(v: Any, allowed: Sequence[str], code: str) -> str:
    s = str(v or "").strip().lower()
    if s not in allowed:
        raise TicketError(f"must be one of {', '.join(allowed)}", code)
    return s


def clean_label(v: Any) -> str:
    s = " ".join(str(v or "").split())
    if not 1 <= len(s) <= MAX_LABEL_LEN or any(ord(c) < 32 for c in s) or "," in s:
        raise TicketError(f"label: 1-{MAX_LABEL_LEN} characters, no commas", "tickets.bad_label")
    return s


def clean_labels(values: Optional[Iterable[Any]]) -> List[str]:
    """Trimmed, de-duplicated case-insensitively (the first spelling wins),
    order kept, at most MAX_LABELS."""
    out: List[str] = []
    seen = set()
    for v in values or ():
        s = clean_label(v)
        if s.lower() in seen:
            continue
        seen.add(s.lower())
        out.append(s)
    if len(out) > MAX_LABELS:
        raise TicketError(f"at most {MAX_LABELS} labels", "tickets.bad_label")
    return out


def clean_color(v: Any) -> Optional[str]:
    if v is None or v == "":
        return None
    s = str(v).strip().lower()
    if not _COLOR_RE.fullmatch(s):
        raise TicketError("color: #rrggbb", "tickets.bad_label")
    return s


def clean_estimate(v: Any) -> Optional[int]:
    if v is None:
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise TicketError(f"estimate: 0-{MAX_ESTIMATE}", "tickets.bad_estimate")
    if not 0 <= n <= MAX_ESTIMATE:
        raise TicketError(f"estimate: 0-{MAX_ESTIMATE}", "tickets.bad_estimate")
    return n


def validate_link(kind: Any, ref: Any, relation: Any = None) -> Tuple[str, str, Optional[str]]:
    """Normalise one ticket link or raise ``tickets.bad_link``. A ref is a URL,
    a sha, a branch or an id — never a secret (no credentials in URLs)."""
    k = str(kind or "").strip().lower()
    r = str(ref or "").strip()
    if k not in LINK_KINDS:
        raise TicketError(f"kind must be one of {', '.join(LINK_KINDS)}", "tickets.bad_link")
    if not r or len(r) > 500 or any(ord(c) < 32 for c in r):
        raise TicketError("ref: 1-500 printable characters", "tickets.bad_link")
    if _URL_USERINFO_RE.match(r):
        raise TicketError("ref must not carry credentials", "tickets.bad_link")
    rel = str(relation or "").strip().lower() or None
    if rel is not None and (k != "ticket" or rel not in RELATIONS):
        raise TicketError("relation applies to ticket links: " + ", ".join(RELATIONS),
                          "tickets.bad_link")
    if k == "ticket":
        if not is_ticket_id(r):
            raise TicketError("a ticket link names a ticket id (tk_…)", "tickets.bad_link")
        rel = rel or "relates"
    return k, r, rel


#: Fields whose VALUES an event may carry; the text fields are recorded by
#: name only (the event log is not a second copy of every body).
EVENT_VALUE_FIELDS = frozenset({"type", "status", "status_category", "priority", "assignee",
                                "labels", "parent_id", "due", "estimate"})


def event_diff(changes: dict) -> dict:
    """``{"fields": [names…], <value fields>: new value…}``."""
    out: dict = {"fields": sorted(changes)}
    for k, v in changes.items():
        if k in EVENT_VALUE_FIELDS:
            out[k] = v.isoformat() if hasattr(v, "isoformat") else v
    return out
