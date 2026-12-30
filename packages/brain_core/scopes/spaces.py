# SPDX-License-Identifier: MPL-2.0
"""Spaces — the pure rules: ids, roles → capabilities, scopes of a space, admin access.

Design: ``docs/design/spaces-and-work.md`` (§1 concepts, §2.2 ids, §2.7 scopes
of a request, §3.1 permission matrix, §3.3 server administrator); decision
record: ``docs/adr/0002-spaces-and-native-ticketing.md``. Phase 1 PR 1.

Every request acts in one **space**:

* **personal** — one per person, id ``personal:<user_id>``, scope = the
  person's own registry row. It *is* today's experience: its readable and
  writable scopes are exactly what the token resolves to today
  (``ScopeResolver`` / ``ownership``), household groups included.
* **work** — id ``ws_<ulid>``, scope = a registry row with ``kind='work'``
  (``w-<8 base32>``) plus its agent scope ``<scope>-agents``. Membership lives
  only in ``brain_space_members``: a work scope never enters a request through
  ``merge_scopes`` or a grant, only when that space is active (§2.1 rule 3).

Like the rest of ``brain_core.scopes`` this is a library: no FastAPI, no
connections, no environment read unless ``env`` is passed. Registry snapshots
have the shape of eri-brain-api ``registry()``. Nothing here reads a request
header: ``resolve_active_space`` decides from values the auth layer passes
(``brain_core.auth.actor``, SPEC §50).
"""
from __future__ import annotations

import os
import re
import secrets
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Tuple

from . import ownership as _own

# ── Vocabulary ───────────────────────────────────────────────────────────────

SPACE_PERSONAL = "personal"
SPACE_WORK = "work"
SPACE_KINDS: Tuple[str, ...] = (SPACE_PERSONAL, SPACE_WORK)

PERSONAL_PREFIX = "personal:"
WORK_SPACE_PREFIX = "ws_"
WORK_SCOPE_PREFIX = "w-"
PROJECT_PREFIX = "pr_"

ROLE_OWNER = "owner"
ROLE_ADMIN = "admin"
ROLE_MEMBER = "member"
ROLE_GUEST = "guest"
ROLE_SERVICE = "service"
#: Most to least powerful (§1). ``service`` is not "less" than a guest, it is
#: different (declared capabilities), but it never administers anything.
ROLES: Tuple[str, ...] = (ROLE_OWNER, ROLE_ADMIN, ROLE_MEMBER, ROLE_GUEST, ROLE_SERVICE)

PROJECT_SCOPE_ALL = "all"
PROJECT_SCOPE_SELECTED = "selected"
PROJECT_SCOPES: Tuple[str, ...] = (PROJECT_SCOPE_ALL, PROJECT_SCOPE_SELECTED)

#: Roles of ``brain_project_members`` (for project_scope = selected).
PROJECT_ROLES: Tuple[str, ...] = ("admin", "member", "guest", "guest_readonly")

# ── Install-wide settings (brain_settings keys, §2.3 / §3.3) ─────────────────

SETTING_ADMIN_READ_ALL = "spaces.admin_read_all"
SETTING_DEFAULT_SPACE = "spaces.default_space"
#: Name of the work space created on first use (§7.1); editable afterwards.
DEFAULT_WORK_SPACE_NAME = "Lavoro"
#: Feature flag (eri-brain-api + brain-assist), default OFF until the clients ship
#: (§2.8): off = every request resolves to the personal space, work spaces are
#: invisible but intact.
FLAG_ENV = "SPACES_ENABLED"

_TRUE = ("1", "true", "yes", "on")

_SLUG_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_KEY_RE = re.compile(r"[A-Z][A-Z0-9]{1,9}")
_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_ULID_RE = re.compile(r"[0-9A-HJKMNP-TV-Z]{26}")
_WORK_SCOPE_RE = re.compile(r"w-[0-9a-hjkmnp-tv-z]{8}")


class SpaceError(ValueError):
    """A request about a space that must be refused.

    ``code`` is the stable machine-readable reason (the X-Error-Code the web
    layer sends), ``status`` the HTTP status it maps to. Non-members get 404,
    never 403: no existence oracle (§2.7)."""

    def __init__(self, message: str, code: str, status: int = 422):
        super().__init__(message)
        self.code = code
        self.status = status


def _n(v: Any) -> str:
    return str(v or "").strip().lower()


# ── Feature flag ─────────────────────────────────────────────────────────────

def spaces_enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    """``SPACES_ENABLED`` is on. Default off; anything unrecognised is off."""
    e = os.environ if env is None else env
    return str(e.get(FLAG_ENV, "") or "").strip().lower() in _TRUE


# ── IDs (§2.2) ───────────────────────────────────────────────────────────────

def personal_space_id(user_id: str) -> str:
    """``personal:<user_id>`` — computable anywhere, no lookup."""
    u = _n(user_id)
    if not u:
        raise SpaceError("user_id is required", "space.bad_user")
    return PERSONAL_PREFIX + u


def is_personal_space_id(space_id: str) -> bool:
    s = str(space_id or "")
    return s.startswith(PERSONAL_PREFIX) and len(s) > len(PERSONAL_PREFIX)


def is_work_space_id(space_id: str) -> bool:
    s = str(space_id or "")
    return s.startswith(WORK_SPACE_PREFIX) and bool(_ULID_RE.fullmatch(s[len(WORK_SPACE_PREFIX):]))


def owner_of_personal_space(space_id: str) -> str:
    """The person a personal space id belongs to ('' for anything else)."""
    return _n(space_id[len(PERSONAL_PREFIX):]) if is_personal_space_id(space_id) else ""


def _b32(value: int, length: int) -> str:
    out = []
    for _ in range(length):
        out.append(_CROCKFORD[value & 31])
        value >>= 5
    return "".join(reversed(out))


def new_ulid(now_ms: Optional[int] = None) -> str:
    """26-char ULID: 48-bit milliseconds + 80 random bits, Crockford base32."""
    ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    return _b32(ms & ((1 << 48) - 1), 10) + _b32(secrets.randbits(80), 16)


def new_work_space_id(now_ms: Optional[int] = None) -> str:
    return WORK_SPACE_PREFIX + new_ulid(now_ms)


def new_project_id(now_ms: Optional[int] = None) -> str:
    return PROJECT_PREFIX + new_ulid(now_ms)


def new_work_scope_id() -> str:
    """``w-<8 base32>``, lowercase: the value stored in ``payload.user_id``.

    Fits the registry rule ``[a-z][a-z0-9_-]{1,30}`` and leaves room for the
    ``-agents`` suffix of its agent scope."""
    sid = WORK_SCOPE_PREFIX + _b32(secrets.randbits(40), 8).lower()
    assert _own.valid_scope_id(sid)
    return sid


def is_work_scope_id(scope_id: str) -> bool:
    """Shape check only; whether the registry row is ``kind='work'`` is
    ``ownership.is_work``."""
    return bool(_WORK_SCOPE_RE.fullmatch(_n(scope_id)))


def valid_project_slug(slug: str) -> bool:
    """Today's convention, shared by CODE_ROOT folders, graphs and the journal."""
    return bool(_SLUG_RE.fullmatch(str(slug or "")))


def valid_project_key(key: str) -> bool:
    """Ticket prefix, e.g. ``ACME`` (``ACME-12``)."""
    return bool(_KEY_RE.fullmatch(str(key or "")))


# ── Records ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Space:
    """One row of ``brain_spaces`` (the fields the rules need)."""

    id: str
    kind: str
    scope_id: str
    name: str = ""
    status: str = "active"
    settings: Mapping[str, Any] = field(default_factory=dict)

    @property
    def is_personal(self) -> bool:
        return self.kind == SPACE_PERSONAL

    @property
    def is_work(self) -> bool:
        return self.kind == SPACE_WORK

    @property
    def agent_scope(self) -> str:
        """The space's agentmemory namespace: ``<scope>-agents`` for work."""
        return _own.work_agent_scope(self.scope_id) if self.is_work else ""

    @staticmethod
    def personal(user_id: str, name: str = "") -> "Space":
        u = _n(user_id)
        return Space(id=personal_space_id(u), kind=SPACE_PERSONAL, scope_id=u, name=name)


@dataclass(frozen=True)
class Membership:
    """One row of ``brain_space_members`` plus the project rows that go with it.

    ``projects`` maps project_id → project role (``brain_project_members``) and
    matters only when ``project_scope == 'selected'`` (always for guests).
    ``caps`` are the declared capabilities of a ``service`` member."""

    space_id: str
    user_id: str
    role: str
    project_scope: str = PROJECT_SCOPE_ALL
    projects: Mapping[str, str] = field(default_factory=dict)
    limits: Mapping[str, Any] = field(default_factory=dict)
    expires_at: Optional[datetime] = None
    caps: FrozenSet[str] = frozenset()

    def __post_init__(self):
        if self.role not in ROLES:
            raise SpaceError(f"unknown role {self.role!r}", "space.bad_role")
        if self.project_scope not in PROJECT_SCOPES:
            raise SpaceError(f"unknown project_scope {self.project_scope!r}",
                             "space.bad_project_scope")
        if self.role == ROLE_GUEST and self.project_scope != PROJECT_SCOPE_SELECTED:
            # Same rule as the CHECK in 0006: guests are always project-scoped.
            raise SpaceError("guests are always project-scoped", "space.guest_scope")

    @property
    def project_scoped(self) -> bool:
        return self.project_scope == PROJECT_SCOPE_SELECTED

    def expired(self, now: Optional[datetime] = None) -> bool:
        if self.expires_at is None:
            return False
        t = now or datetime.now(timezone.utc)
        exp = self.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        return t >= exp


def personal_membership(user_id: str) -> Membership:
    """The only membership of a personal space: its person, as owner."""
    u = _n(user_id)
    return Membership(space_id=personal_space_id(u), user_id=u, role=ROLE_OWNER)


# ── Capabilities: the §3.1 matrix, one place ────────────────────────────────
#
# A capability is "<resource>.<action>". "*_own" variants mean «rows they
# authored»: the caller checks authorship, this module only says the role may.

C_SPACE_READ = "space.read"                    # settings, instructions
C_SPACE_WRITE = "space.write"
C_SPACE_DELETE = "space.delete"
C_MEMBERS_READ = "members.read"
C_MEMBERS_WRITE = "members.write"              # add/remove/change non-owners
C_MEMBERS_OWNERS = "members.owners"            # add/remove/change owners
C_PROJECTS_READ = "projects.read"
C_PROJECTS_WRITE = "projects.write"
C_PROJECTS_DELETE = "projects.delete"
C_LINKS_READ = "links.read"
C_LINKS_WRITE = "links.write"
C_TICKETS_READ = "tickets.read"
C_TICKETS_WRITE = "tickets.write"
C_TICKETS_DELETE = "tickets.delete"
C_TICKETS_MOVE = "tickets.move"
C_TICKETS_CLOSE = "tickets.close"
C_COMMENTS_READ = "comments.read"
C_COMMENTS_WRITE = "comments.write"
C_COMMENTS_DELETE = "comments.delete"
C_COMMENTS_DELETE_OWN = "comments.delete_own"
C_CHATS_READ = "chats.read"                    # project-visibility chats
C_CHATS_WRITE = "chats.write"                  # continue / act in them
C_MEMORY_READ = "memory.read"
C_MEMORY_WRITE = "memory.write"
C_AGENT_MEMORY_READ = "agent_memory.read"
C_AGENT_MEMORY_WRITE = "agent_memory.write"
C_DOCUMENTS_READ = "documents.read"
C_AGENTS_READ = "agents.read"                  # see and use the space's agents
C_AGENTS_USE_EXPOSED = "agents.use_exposed"    # only those exposed to guests
C_AGENTS_WRITE = "agents.write"
C_AGENTS_WRITE_OWN = "agents.write_own"
C_AGENTS_DELETE = "agents.delete"
C_CONNECTORS_READ = "connectors.read"          # secrets are write-only anyway
C_CONNECTORS_WRITE = "connectors.write"
C_MCP_USE = "mcp.use"
C_MCP_USE_ALLOWLISTED = "mcp.use_allowlisted"  # guests: allowlisted read tools
C_MCP_WRITE = "mcp.write"
C_APPROVALS_ANY = "approvals.decide_any"
C_APPROVALS_OWN = "approvals.decide_own"
C_AUTOMATIONS_READ = "automations.read"
C_AUTOMATIONS_WRITE = "automations.write"
C_AUTOMATIONS_WRITE_OWN = "automations.write_own"
C_AUTOMATIONS_DELETE = "automations.delete"
C_CODE = "code.sessions"                       # members: only with `code` permission
C_AUDIT_READ = "audit.read"
C_AUDIT_READ_OWN = "audit.read_own"
C_FEDERATION_READ = "federation.read"
C_FEDERATION_WRITE = "federation.write"

_MEMBER_CAPS: FrozenSet[str] = frozenset({
    C_SPACE_READ, C_MEMBERS_READ,
    C_PROJECTS_READ, C_PROJECTS_WRITE, C_LINKS_READ,
    C_TICKETS_READ, C_TICKETS_WRITE, C_TICKETS_MOVE, C_TICKETS_CLOSE,
    C_COMMENTS_READ, C_COMMENTS_WRITE, C_COMMENTS_DELETE_OWN,
    C_CHATS_READ, C_CHATS_WRITE,
    C_MEMORY_READ, C_MEMORY_WRITE, C_AGENT_MEMORY_READ, C_AGENT_MEMORY_WRITE,
    C_DOCUMENTS_READ,
    C_AGENTS_READ, C_AGENTS_WRITE_OWN,
    C_MCP_USE,
    C_APPROVALS_OWN,
    C_AUTOMATIONS_READ, C_AUTOMATIONS_WRITE_OWN,
    C_CODE,
    C_AUDIT_READ_OWN,
    C_FEDERATION_READ,
})

_ADMIN_CAPS: FrozenSet[str] = _MEMBER_CAPS | frozenset({
    C_SPACE_WRITE, C_MEMBERS_WRITE,
    C_PROJECTS_DELETE, C_LINKS_WRITE,
    C_TICKETS_DELETE, C_COMMENTS_DELETE,
    C_AGENTS_WRITE, C_AGENTS_DELETE,
    C_CONNECTORS_READ, C_CONNECTORS_WRITE,
    C_MCP_WRITE,
    C_APPROVALS_ANY,
    C_AUTOMATIONS_WRITE, C_AUTOMATIONS_DELETE,
    C_AUDIT_READ,
})

_OWNER_CAPS: FrozenSet[str] = _ADMIN_CAPS | frozenset({
    C_SPACE_DELETE, C_MEMBERS_OWNERS, C_FEDERATION_WRITE,
})

_GUEST_CAPS: FrozenSet[str] = frozenset({
    C_MEMBERS_READ, C_PROJECTS_READ, C_LINKS_READ,
    C_TICKETS_READ, C_TICKETS_WRITE,               # no delete, no move
    C_COMMENTS_READ, C_COMMENTS_WRITE, C_COMMENTS_DELETE_OWN,
    C_CHATS_READ, C_CHATS_WRITE,
    C_MEMORY_READ, C_DOCUMENTS_READ,
    C_AGENTS_USE_EXPOSED, C_MCP_USE_ALLOWLISTED,
    C_APPROVALS_OWN,                               # never automations' requests
})

#: What a service member has without declaring anything (read only).
_SERVICE_BASE: FrozenSet[str] = frozenset({
    C_PROJECTS_READ, C_LINKS_READ, C_TICKETS_READ, C_MEMORY_READ, C_DOCUMENTS_READ,
})
#: What a service member MAY declare (§5). Never approvals, never deletes,
#: never administration; closing tickets only when declared.
SERVICE_DECLARABLE: FrozenSet[str] = frozenset({
    C_TICKETS_WRITE, C_TICKETS_CLOSE, C_COMMENTS_WRITE, C_CHATS_WRITE,
    C_MEMORY_WRITE, C_AGENT_MEMORY_READ, C_AGENT_MEMORY_WRITE,
    C_MCP_USE, C_CODE,
})

ROLE_CAPS: Mapping[str, FrozenSet[str]] = {
    ROLE_OWNER: _OWNER_CAPS,
    ROLE_ADMIN: _ADMIN_CAPS,
    ROLE_MEMBER: _MEMBER_CAPS,
    ROLE_GUEST: _GUEST_CAPS,
    ROLE_SERVICE: _SERVICE_BASE,
}

ALL_CAPS: FrozenSet[str] = _OWNER_CAPS | _GUEST_CAPS | SERVICE_DECLARABLE

#: Capabilities that act on ONE project's content. For a project-scoped
#: membership (selected members, guests) they need a project_id among the
#: invited ones; space-wide content without a project tag stays invisible.
PROJECT_LEVEL: FrozenSet[str] = frozenset({
    C_MEMBERS_READ,
    C_PROJECTS_READ, C_PROJECTS_WRITE, C_PROJECTS_DELETE,
    C_LINKS_READ, C_LINKS_WRITE,
    C_TICKETS_READ, C_TICKETS_WRITE, C_TICKETS_DELETE, C_TICKETS_MOVE, C_TICKETS_CLOSE,
    C_COMMENTS_READ, C_COMMENTS_WRITE, C_COMMENTS_DELETE, C_COMMENTS_DELETE_OWN,
    C_CHATS_READ, C_CHATS_WRITE,
    C_MEMORY_READ, C_MEMORY_WRITE, C_DOCUMENTS_READ,
    C_CODE,
})

#: Space-wide capabilities a project-scoped membership keeps: what it needs to
#: work inside its projects (use the tools and agents, decide its own
#: approvals). Everything else space-wide is 404 for it (§3.1).
_SELECTED_SPACE_WIDE: FrozenSet[str] = frozenset({
    C_AGENTS_READ, C_AGENTS_USE_EXPOSED, C_MCP_USE, C_MCP_USE_ALLOWLISTED, C_APPROVALS_OWN,
})

#: Inside one project, a project role narrows or (for ``admin``) widens.
_PROJECT_ROLE_CAPS: Mapping[str, FrozenSet[str]] = {
    "admin": _ADMIN_CAPS & PROJECT_LEVEL,
    "member": _MEMBER_CAPS & PROJECT_LEVEL,
    "guest": _GUEST_CAPS & PROJECT_LEVEL,
    "guest_readonly": frozenset({C_MEMBERS_READ, C_PROJECTS_READ, C_LINKS_READ,
                                 C_TICKETS_READ, C_COMMENTS_READ, C_CHATS_READ,
                                 C_MEMORY_READ, C_DOCUMENTS_READ}),
}


def role_caps(role: str, declared: Iterable[str] = ()) -> FrozenSet[str]:
    """Capabilities of a role, before any project restriction.

    ``declared`` only matters for ``service``, and only the part of it inside
    SERVICE_DECLARABLE counts (a service can never declare its way to
    approving or administering)."""
    base = ROLE_CAPS.get(role)
    if base is None:
        return frozenset()
    if role == ROLE_SERVICE:
        return base | (frozenset(declared) & SERVICE_DECLARABLE)
    return base


def can(m: Optional[Membership], capability: str, project_id: Optional[str] = None, *,
        code_permission: bool = False, now: Optional[datetime] = None) -> bool:
    """May membership ``m`` exercise ``capability`` (optionally in one project)?

    Fail-closed: no membership, an expired one, an unknown capability → False.
    ``code_permission`` is the per-member ``code`` flag (§3.1 ERI Code row):
    owners and admins have it by role, a member only with the flag, a service
    only when declared."""
    if m is None or capability not in ALL_CAPS or m.expired(now):
        return False
    if capability == C_CODE and m.role == ROLE_MEMBER and not code_permission:
        return False
    if not m.project_scoped:
        return capability in role_caps(m.role, m.caps)
    # Project-scoped (selected members, guests): space-wide capabilities are
    # limited to what is needed to work inside the invited projects…
    if capability not in PROJECT_LEVEL:
        return capability in _SELECTED_SPACE_WIDE and capability in role_caps(m.role, m.caps)
    # …and project-level ones are decided by the role IN that project.
    pid = str(project_id or "")
    if not pid or pid not in m.projects:
        return False
    prole = m.projects.get(pid) or (m.role if m.role in _PROJECT_ROLE_CAPS else "")
    allowed = _PROJECT_ROLE_CAPS.get(prole, frozenset())
    if m.role == ROLE_GUEST:
        # A project role never lifts a guest above the guest column.
        allowed = allowed & _GUEST_CAPS
    elif m.role == ROLE_SERVICE:
        allowed = allowed & role_caps(m.role, m.caps)
    return capability in allowed


def ensure(m: Optional[Membership], capability: str, project_id: Optional[str] = None,
           **kw: Any) -> Membership:
    """``can`` or raise: 404 ``space.not_found`` for a non-member (no oracle),
    403 ``space.forbidden`` for a member without the capability."""
    if m is None or m.expired(kw.get("now")):
        raise SpaceError("space not found", "space.not_found", 404)
    if not can(m, capability, project_id, **kw):
        raise SpaceError(f"{capability} not allowed for role {m.role}", "space.forbidden", 403)
    return m


# ── Scopes of a request in a space (§2.7) ────────────────────────────────────

@dataclass(frozen=True)
class SpaceScopes:
    """The memory/document scopes a request in a space reads and writes.

    ``project_filter`` (None = no filter) restricts reads AND writes of the
    space scope to ``payload.project ∈ project_filter`` — selected members and
    guests (§3.4): memories without a project are invisible to them."""

    readable: Tuple[str, ...]
    writable: Tuple[str, ...]
    project_filter: Optional[FrozenSet[str]] = None


def space_scopes(space: Space, m: Optional[Membership], *,
                 personal_readable: Iterable[str] = (),
                 personal_writable: Iterable[str] = (),
                 now: Optional[datetime] = None) -> SpaceScopes:
    """Readable/writable scopes of membership ``m`` in ``space``.

    * Personal space → exactly what the caller already resolves today
      (``ScopeResolver.readable_of`` / ``writable_of``), passed through
      unchanged: a person with only Personal sees zero difference.
    * Work space → the work scope and its agent scope ONLY. Nothing personal of
      the speaker is ever in this set (same pattern as ``shared_principal``).
    * No membership / expired → nothing (fail-closed)."""
    if m is None or m.expired(now) or m.space_id != space.id:
        return SpaceScopes((), ())
    if space.is_personal:
        if m.user_id != space.scope_id:
            return SpaceScopes((), ())
        return SpaceScopes(tuple(personal_readable), tuple(personal_writable))
    sc, ag = space.scope_id, space.agent_scope
    readable: List[str] = []
    writable: List[str] = []
    if _can_somewhere(m, C_MEMORY_READ, now):
        readable.append(sc)
    if _can_somewhere(m, C_MEMORY_WRITE, now):
        writable.append(sc)
    if can(m, C_AGENT_MEMORY_READ, now=now):
        readable.append(ag)
    if can(m, C_AGENT_MEMORY_WRITE, now=now):
        writable.append(ag)
    pf = frozenset(m.projects) if m.project_scoped else None
    return SpaceScopes(tuple(readable), tuple(writable), pf)


def _can_somewhere(m: Membership, capability: str, now: Optional[datetime]) -> bool:
    """Space-wide for a whole-space membership; for a project-scoped one, in
    at least one invited project (the rows are then filtered by project)."""
    if not m.project_scoped:
        return can(m, capability, now=now)
    return any(can(m, capability, pid, now=now) for pid in m.projects)


# ── Who else can read a project (the sharing gate, fence-removal plan) ───────

def other_readers(members: Iterable[Membership], person: str,
                  project_id: Optional[str] = None, *,
                  now: Optional[datetime] = None) -> List[str]:
    """User ids, other than ``person``, who can read ``project_id`` (or, with no
    project, anything of the space) through a live membership.

    This is the question behind «may a personal tool run here?»: a tool that
    reads the person's mail, home, calendar, contacts or position must never
    feed a conversation, memory or artifact that somebody else can open. Every
    live membership of another person counts, whatever the role: a ``service``
    member is a token that reads on somebody's behalf, so it counts as an
    audience too. Fail-closed by construction: an unknown project id has no
    reader of its own, but a whole-space member reads every project."""
    me = _n(person)
    out: List[str] = []
    for m in members:
        if _n(m.user_id) == me or m.expired(now):
            continue
        if m.project_scoped:
            # being INVITED to the project is enough: do not let a project role
            # this version does not know turn a reader into «nobody»
            ok = bool(m.projects) if project_id is None else str(project_id) in m.projects
        else:
            ok = True
        if ok and _n(m.user_id) not in out:
            out.append(_n(m.user_id))
    return sorted(out)


# ── The feature flag hides work spaces ───────────────────────────────────────

def visible_spaces(spaces: Iterable[Space], enabled: bool) -> List[Space]:
    """Spaces to list for a person: with the flag off, the personal space only
    (work spaces stay in the database, intact and invisible, §2.8)."""
    out = [s for s in spaces if s.status != "archived" or s.is_personal]
    if not enabled:
        out = [s for s in out if s.is_personal]
    return out


# ── The server administrator (§3.3) ──────────────────────────────────────────

def default_admin_read_all(registry: Mapping[str, Any]) -> bool:
    """Default of ``spaces.admin_read_all``: on for a single-owner install.

    Single owner = exactly one active administrator, and it is a person.
    Same rule as the backfill in ``0006_spaces.sql``; used only when the
    setting row is missing."""
    admins = [d for d in ((registry or {}).get("users") or {}).values()
              if isinstance(d, Mapping) and d.get("active") and d.get("is_admin")]
    return len(admins) == 1 and _n(admins[0].get("kind") or _own.KIND_HUMAN) == _own.KIND_HUMAN


def resolve_admin_read_all(stored: Any, registry: Mapping[str, Any]) -> bool:
    """Effective ``spaces.admin_read_all`` from the stored ``brain_settings``
    value (``{"value": bool, ...}`` or a bare bool); missing or malformed →
    the registry default."""
    v = stored.get("value") if isinstance(stored, Mapping) else stored
    if isinstance(v, bool):
        return v
    return default_admin_read_all(registry)


@dataclass(frozen=True)
class AdminAccess:
    """What a server administrator who is NOT a member may do in a space.

    ``metadata``: name, owners, members, storage (always, for an admin).
    ``read``: chats, memories, tickets, docs, agent memory — read-only, from
    the administration view, never in the admin's own ERI turns.
    ``audit``: every content read writes ``admin.read`` in the space audit.
    Writing is never allowed (an admin adds themselves as a member instead,
    which is audited and visible)."""

    metadata: bool = False
    read: bool = False
    write: bool = False
    audit: bool = False


def admin_access(space: Space, *, is_server_admin: bool, admin_read_all: bool,
                 membership: Optional[Membership] = None) -> AdminAccess:
    """Access of a server administrator to ``space`` outside membership.

    A member's own access goes through ``can``; this answers only for the
    administration view. Another person's personal space is NOT covered:
    it keeps today's rules (the scope resolver), untouched by this setting.
    Break-glass when the setting is off (``SPACES_BREAKGLASS``) is Phase 1
    PR 2."""
    if not is_server_admin or not space.is_work:
        return AdminAccess()
    if membership is not None and not membership.expired():
        return AdminAccess(metadata=True)    # a member uses can(); no admin path
    if admin_read_all:
        return AdminAccess(metadata=True, read=True, write=False, audit=True)
    return AdminAccess(metadata=True)


# ── The active space of a request (Phase 1 PR 3, SPEC §50) ──────────────────
#
# ``X-Brain-Space`` is a SELECTOR, never an authority (§2.7): it is
# intersected with the caller's memberships taken from the registry snapshot
# (eri-brain-api ``registry()`` / eri-rag-api ``registry()``, keys ``spaces``,
# ``space_members``, ``projects``), and a token bound to a space
# (``mcp_tokens.space_id``) can only repeat its own space.

SNAPSHOT_SPACES_SQL = "SELECT id, kind, scope_id, name, status FROM brain_spaces"
SNAPSHOT_MEMBERS_SQL = ("SELECT space_id, user_id, role, project_scope, expires_at "
                        "FROM brain_space_members")
SNAPSHOT_PROJECTS_SQL = "SELECT id, space_id, slug FROM brain_projects"
SNAPSHOT_PROJECT_MEMBERS_SQL = ("SELECT p.space_id, pm.project_id, pm.user_id, pm.role "
                                "FROM brain_project_members pm "
                                "JOIN brain_projects p ON p.id = pm.project_id")


def load_snapshot(cur) -> Dict[str, Any]:
    """Spaces, memberships and projects for a registry snapshot, read with
    the caller's cursor (no connection opened here). Raises if the tables do
    not exist: the caller falls back to an empty snapshot."""
    cur.execute(SNAPSHOT_SPACES_SQL)
    spaces = {r[0]: {"id": r[0], "kind": r[1], "scope_id": r[2], "name": r[3], "status": r[4]}
              for r in cur.fetchall()}
    members: Dict[str, Dict[str, Any]] = {}
    cur.execute(SNAPSHOT_MEMBERS_SQL)
    for sid, uid, role, scope, exp in cur.fetchall():
        members.setdefault(sid, {})[uid] = {"role": role, "project_scope": scope,
                                            "expires_at": exp, "projects": {}}
    cur.execute(SNAPSHOT_PROJECTS_SQL)
    projects = {r[0]: {"space_id": r[1], "slug": r[2]} for r in cur.fetchall()}
    cur.execute(SNAPSHOT_PROJECT_MEMBERS_SQL)
    for sid, pid, uid, role in cur.fetchall():
        if uid in members.get(sid, {}):
            members[sid][uid]["projects"][pid] = role
    return {"spaces": spaces, "space_members": members, "projects": projects}


EMPTY_SNAPSHOT: Dict[str, Any] = {"spaces": {}, "space_members": {}, "projects": {}}


@dataclass(frozen=True)
class SpaceContext:
    """The active work space of a request (None on the Actor = personal).

    ``project_filter`` (project ids) / ``project_slugs`` are set for
    project-scoped memberships (selected members, guests): their reads of the
    space scope are limited to ``payload.project ∈ project_slugs``."""

    id: str
    kind: str
    scope_id: str
    role: str
    bound: bool = False
    project_filter: Optional[FrozenSet[str]] = None
    project_slugs: Optional[FrozenSet[str]] = None

    @property
    def agent_scope(self) -> str:
        return _own.work_agent_scope(self.scope_id)

    def as_dict(self) -> Dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "role": self.role, "bound": self.bound,
                "projects": sorted(self.project_filter) if self.project_filter is not None
                else None}


@dataclass(frozen=True)
class ActiveSpace:
    """What resolve_active_space decided: the context and the scope sets."""

    context: SpaceContext
    readable: Tuple[str, ...]
    writable: Tuple[str, ...]


def space_scope_ids(registry: Mapping[str, Any]) -> FrozenSet[str]:
    """Every registry row that belongs to a work space (work scopes and the
    agent scopes they own), active or not: what a request outside that space
    may never touch."""
    users = (registry or {}).get("users") or {}
    return frozenset(u for u in users if _own.is_space_scope(registry, u))


def _snapshot_membership(registry: Mapping[str, Any], space: Mapping[str, Any],
                         user_id: str) -> Optional[Membership]:
    m = (((registry or {}).get("space_members") or {}).get(space["id"]) or {}).get(user_id)
    if not m:
        return None
    exp = m.get("expires_at")
    if isinstance(exp, str):
        try:
            exp = datetime.fromisoformat(exp)
        except ValueError:
            exp = None
    try:
        return Membership(space_id=space["id"], user_id=user_id, role=m.get("role") or "",
                          project_scope=m.get("project_scope") or PROJECT_SCOPE_ALL,
                          projects=dict(m.get("projects") or {}), expires_at=exp)
    except SpaceError:
        return None          # a malformed row is ignored, never interpreted


def bind_project(m: Optional[Membership], project_id: str) -> Optional[Membership]:
    """``m`` narrowed to ONE project (SPEC §65: a token bound to a project).

    The result is a project-scoped membership: inside the project the
    person's rights there (their project role, or — for a whole-space
    member — ``admin`` for owners/admins and ``member`` otherwise); outside
    it nothing, and space-wide only what a project-scoped member keeps.
    None when the person cannot read that project (fail-closed)."""
    pid = str(project_id or "").strip()
    if m is None or not pid or not can(m, C_PROJECTS_READ, pid):
        return None
    if m.project_scoped:
        prole = m.projects.get(pid) or "member"
    else:
        prole = "admin" if m.role in (ROLE_OWNER, ROLE_ADMIN) else "member"
    return replace(m, project_scope=PROJECT_SCOPE_SELECTED, projects={pid: prole})


def resolve_active_space(registry: Mapping[str, Any], *, person: str, requested: str = "",
                         bound: str = "", service: bool = False, enabled: bool = False,
                         now: Optional[datetime] = None,
                         bound_project: str = "") -> Optional[ActiveSpace]:
    """The work space a request acts in, or None for the personal space.

    * ``enabled`` False (SPACES_ENABLED off): the header is ignored → None;
      a token bound to a space stops working (403 ``space.disabled``).
    * ``bound`` (the token's space): the header may only repeat it, else 403
      ``space.token_bound``.
    * ``personal:<person>`` or nothing → None (today's behaviour).
    * a work space → the caller must be a non-expired member, else 404
      ``space.not_found`` (no existence oracle). ``service`` (the container
      credential, which already reads every scope) may select a space
      without membership: it only NARROWS what it can reach.
    """
    req = str(requested or "").strip()
    b = str(bound or "").strip()
    if not enabled:
        if b:
            raise SpaceError("spaces are not enabled on this server", "space.disabled", 403)
        return None
    if b:
        if req and req != b:
            raise SpaceError("this token is bound to another space", "space.token_bound", 403)
        req = b
    person = _n(person)
    if not req or req == personal_space_id(person or "_"):
        return None
    if is_personal_space_id(req):
        raise SpaceError("space not found", "space.not_found", 404)
    space = ((registry or {}).get("spaces") or {}).get(req)
    if not space or space.get("kind") != SPACE_WORK:
        raise SpaceError("space not found", "space.not_found", 404)
    if service and not b:
        m: Optional[Membership] = Membership(space_id=req, user_id="service", role=ROLE_ADMIN)
    else:
        m = _snapshot_membership(registry, space, person)
    if m is None or m.expired(now):
        raise SpaceError("space not found", "space.not_found", 404)
    bp = str(bound_project or "").strip()
    if bp:
        # SPEC §65: a token bound to one project of its space
        proj = ((registry or {}).get("projects") or {}).get(bp) or {}
        m = bind_project(m, bp) if proj.get("space_id") == req else None
        if m is None:
            raise SpaceError("this token's project is gone or no longer yours",
                             "token.project_gone", 403)
    sc = space_scopes(Space(id=req, kind=SPACE_WORK, scope_id=space["scope_id"]), m, now=now)
    slugs = None
    if sc.project_filter is not None:
        projects = (registry or {}).get("projects") or {}
        slugs = frozenset((projects.get(p) or {}).get("slug") or "" for p in sc.project_filter) - {""}
    ctx = SpaceContext(id=req, kind=SPACE_WORK, scope_id=space["scope_id"], role=m.role,
                       bound=bool(b), project_filter=sc.project_filter, project_slugs=slugs)
    return ActiveSpace(context=ctx, readable=sc.readable, writable=sc.writable)


def project_visible(payload: Mapping[str, Any], ctx: Optional[SpaceContext]) -> bool:
    """May a project-scoped member see this memory/document of the space?

    No context or no filter → yes. Otherwise only rows tagged with one of the
    invited projects (``payload.project`` or ``metadata.project``): untagged
    space memory stays invisible to them (§3.4)."""
    if ctx is None or ctx.project_filter is None:
        return True
    p = (payload or {}).get("project") or ((payload or {}).get("metadata") or {}).get("project")
    return bool(p) and p in (ctx.project_slugs or frozenset())


# ── Projects: link kinds and the legacy registry (Phase 1 PR 4, SPEC §51) ───

#: Attachments a project may have (all optional, 0..n each, design §2.4).
LINK_KINDS: Tuple[str, ...] = ("repo", "code_path", "graph_repo", "chat_folder", "journal_slug",
                               "siyuan_doc", "nextcloud_folder", "calendar", "agent_scope",
                               "tracker",
                               # SPEC §62: a folder of ERI Note (a Nextcloud Notes category of
                               # the SPACE's account), next to `nextcloud_folder` (WebDAV)
                               "note_folder",
                               # SPEC 922.2/922.6: a Finance asset («Beni») linked to the project; the ref is the asset id, resolved at read
                               # time through the caller's own identity (a member without access to the asset sees only that a link exists)
                               "finance_asset",
                               # SPEC 1001: where the project's files, notes and wiki live in ERI Files
                               # (ref `<files-space>` or `<files-space>:<item_uid>`; see `parse_storage_ref`)
                               "files_ref", "notes_ref", "wiki_ref")
#: The storage-ref kinds (SPEC 1001.3), gated by the route layer (`PROJECT_STORAGE_REFS`).
STORAGE_REF_KINDS: Tuple[str, ...] = ("files_ref", "notes_ref", "wiki_ref")
#: At most one link of the kind per project (the project's notes live in ONE folder).
STORAGE_REF_SINGLE: Tuple[str, ...] = ("notes_ref",)
_STORAGE_SPACE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
# Files hands out item uids as hyphenated UUIDs (`uuid_str` in eri-files-server); bare lowercase hex is accepted too.
_STORAGE_UID_RE = re.compile(r"^(?:[0-9a-f]{8,64}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$")


def parse_storage_ref(ref: str) -> Tuple[str, Optional[str]]:
    """`<files-space>` or `<files-space>:<item_uid>` -> (space, uid or None). The uid is the Files item uid in
    lowercase hex, NOT a path, so the link survives renames and moves (SPEC 1001.3). Shape only: whether the
    space or folder exists and who may see it is resolved at read time through the person's own Files session."""
    space, sep, uid = str(ref or "").strip().partition(":")
    if not _STORAGE_SPACE_RE.match(space) or (sep and not _STORAGE_UID_RE.match(uid)):
        raise SpaceError("ref: <files-space> or <files-space>:<item uid in hex>", "project.bad_link")
    return space, (uid or None)


#: Link kinds that make a project a CODE project (a code base is linked).
CODE_LINK_KINDS: Tuple[str, ...] = ("repo", "code_path", "graph_repo")


def project_capabilities(links: Optional[Iterable[Mapping[str, Any]]],
                         faces: Optional[Iterable[str]] = None) -> Dict[str, bool]:
    """What a project can do beyond the BASE (chats, instructions, memory, files and wiki pages,
    sharing and members: always present), derived ONLY from what is linked to it. The single
    definition: eri-brain-api sends it on every project, brain-assist on every work chat folder, and
    the apps (Android, iOS, web) read these flags — none re-derives them.

    A linked code base adds code, architecture and maps; a code base or a tracker link adds
    tickets and the board.

    ``faces`` (design 2026-12-05-business-projects): when given and non-empty, the
    capabilities the faces switch on are merged in (additive: a face never removes what a
    link grants, and the ``code`` face also grants the code capabilities). Without faces the
    result is exactly the link-derived one, so existing clients and tests see no change."""
    kinds = {str((lk or {}).get("kind") or "") for lk in (links or [])}
    fs = tuple(faces or ())
    code = bool(kinds & set(CODE_LINK_KINDS)) or "code" in fs
    tickets = code or "tracker" in kinds
    out = {"code": code, "architecture": code, "maps": code, "tickets": tickets, "board": tickets}
    # SPEC 1001: present ONLY when a storage ref is linked, so a project without one is byte-identical to before
    for kind in STORAGE_REF_KINDS:
        if kind in kinds:
            out[kind.replace("_ref", "_space")] = True
    if fs:
        from .project_templates import face_capabilities
        out.update(face_capabilities(fs))
    return out


#: Kinds whose ref is a folder of the space's Nextcloud account, normalised
#: by `folder_ref` (`/A/B` for WebDAV, `A/B` for a Notes category).
FOLDER_KINDS: Tuple[str, ...] = ("nextcloud_folder", "note_folder")
LINK_ROLES: Tuple[str, ...] = ("primary", "mirror")
PROJECT_STATUSES: Tuple[str, ...] = ("active", "paused", "archived")
_URL_USERINFO_RE = re.compile(r"^[a-z][a-z0-9+.-]*://[^/@]*@", re.I)


def validate_link(kind: str, ref: str, role: Optional[str] = None,
                  mirror_of: Optional[str] = None) -> Tuple[str, str, Optional[str], Optional[str]]:
    """Normalise one attachment or raise SpaceError (422 ``project.bad_link``).

    A ref is a URL, a path, a slug or an id — never a secret: a URL carrying
    credentials (``https://user:token@…``) is refused outright."""
    k = _n(kind)
    r = str(ref or "").strip()
    if k not in LINK_KINDS:
        raise SpaceError(f"kind must be one of {', '.join(LINK_KINDS)}", "project.bad_link")
    if not r or len(r) > 500 or any(ord(c) < 32 for c in r):
        raise SpaceError("ref: 1-500 printable characters", "project.bad_link")
    if _URL_USERINFO_RE.match(r):
        raise SpaceError("ref must not carry credentials", "project.bad_link")
    rl = _n(role) or None
    if rl is not None and (k != "repo" or rl not in LINK_ROLES):
        raise SpaceError("role applies to repo links only: primary or mirror", "project.bad_link")
    mo = str(mirror_of or "").strip() or None
    if mo is not None and rl != "mirror":
        raise SpaceError("mirror_of needs role 'mirror'", "project.bad_link")
    if k in FOLDER_KINDS:
        r = folder_ref(k, r)
    if k in STORAGE_REF_KINDS:
        parse_storage_ref(r)
    return k, r, rl, mo


def folder_ref(kind: str, ref: str) -> str:
    """A folder of the space's Nextcloud (SPEC §62): `/A/B` for `nextcloud_folder`
    (WebDAV, relative to the account root), `A/B` for `note_folder` (a Notes
    category). No `.`/`..`, no control characters, segments ≤ 255, never the
    account root itself (a project links a folder, not a whole account)."""
    segs = [s.strip() for s in re.split(r"[/\\]+", str(ref or "")) if s.strip()]
    for s in segs:
        if s in (".", "..") or len(s) > 255 or any(ord(c) < 32 or ord(c) == 127 for c in s):
            raise SpaceError("invalid folder path", "project.bad_link")
    if not segs:
        raise SpaceError("a folder, not the account root", "project.bad_link")
    return ("/" if kind == "nextcloud_folder" else "") + "/".join(segs)


def legacy_status(status: Any) -> str:
    """The old registry's free-text status mapped onto the project statuses."""
    s = _n(status)
    if s in PROJECT_STATUSES:
        return s
    return "archived" if s in ("done", "closed", "completed", "inactive") else "active"


def _repo_provider(url: str, fallback: str) -> str:
    host = re.sub(r"^[a-z][a-z0-9+.-]*://", "", _n(url)).split("/", 1)[0]
    return "github" if host == "github.com" or host.endswith(".github.com") else fallback


def legacy_project_links(slug: str, *, github_url: Optional[str] = None,
                         forgejo_url: Optional[str] = None, siyuan_doc_id: Optional[str] = None,
                         graph_exists: bool = False, code_exists: bool = False
                         ) -> List[Dict[str, Any]]:
    """The attachments a row of the legacy ``projects`` registry becomes (§2.3).

    Repos get no role here: which one is primary and which a mirror is decided
    by the repo inventory (PR 5), confirmed by the owner."""
    out: List[Dict[str, Any]] = []
    for url, provider in ((github_url, "github"), (forgejo_url, "forgejo")):
        u = str(url or "").strip()
        if u and not _URL_USERINFO_RE.match(u):
            out.append({"kind": "repo", "ref": u, "meta": {"provider": _repo_provider(u, provider)},
                        "role": None, "mirror_of": None})
    if str(siyuan_doc_id or "").strip():
        out.append({"kind": "siyuan_doc", "ref": str(siyuan_doc_id).strip(), "meta": {},
                    "role": None, "mirror_of": None})
    out.append({"kind": "journal_slug", "ref": slug, "meta": {}, "role": None, "mirror_of": None})
    if graph_exists:
        out.append({"kind": "graph_repo", "ref": slug, "meta": {}, "role": None, "mirror_of": None})
    if code_exists:
        out.append({"kind": "code_path", "ref": slug, "meta": {}, "role": None, "mirror_of": None})
    return out


#: params: id, space_id, slug, key, name, description, instructions, status,
#: legacy_slug, created_by (shared by eri-brain-api and scripts/migrate-projects-to-spaces.py)
PROJECT_INSERT_SQL = ("INSERT INTO brain_projects (id, space_id, slug, key, name, description, "
                      "instructions, status, legacy_slug, created_by) "
                      "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)")
#: params: project_id, kind, ref, meta (json text), role, mirror_of
LINK_INSERT_SQL = ("INSERT INTO brain_project_links (project_id, kind, ref, meta, role, mirror_of) "
                   "VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (project_id, kind, ref) DO NOTHING")


def legacy_fields_from_links(links: Iterable[Mapping[str, Any]]) -> Dict[str, Optional[str]]:
    """Back to the legacy row (dual write): github_url, forgejo_url, siyuan_doc_id."""
    out: Dict[str, Optional[str]] = {"github_url": None, "forgejo_url": None, "siyuan_doc_id": None}
    for lk in links:
        kind, ref = lk.get("kind"), lk.get("ref")
        provider = ((lk.get("meta") or {}).get("provider") or "")
        if kind == "repo" and provider == "github" and not out["github_url"]:
            out["github_url"] = ref
        elif kind == "repo" and provider != "github" and not out["forgejo_url"]:
            out["forgejo_url"] = ref
        elif kind == "siyuan_doc" and not out["siyuan_doc_id"]:
            out["siyuan_doc_id"] = ref
    return out
