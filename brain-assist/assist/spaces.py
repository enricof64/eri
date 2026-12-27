# SPDX-License-Identifier: MPL-2.0
"""Work spaces in brain-assist: the principal a turn runs with (spaces design
§2.7, §3.5–§3.6, Phase 1 PR 6, SPEC §53).

A request picks its space with ``X-Brain-Space`` (or the WebSocket
``hello.space_id``). In the personal space nothing changes. In a WORK space
the request runs with ``space_principal()``, built exactly like
``shared_principal()`` (SPEC §31 finding 14):

  * ``user_id`` = the work scope, ``scopes`` / ``writable`` = the space's
    scopes only (eri-brain-api decides them from the membership, the same rule as
    X-Brain-Space there) — so memories, prefetch, journal, end-of-conversation
    memory, conversations, MCP servers and agents are the SPACE's, never the
    person's;
  * ``speaker`` = the person (model choice, skills, the prompt's «who writes»);
  * ``space`` = the context (id, name, role, instructions).

What a work turn may execute is a closed list (``SPACE_TOOLS``): the tool
block offered to the model stays the role's (prompt cache, §3.6), the rest
is refused at execution, like an agent's allowlist (§17.3). Personal tools
(mail, home, camera, location, health, finance, contacts, tasks and
calendar of the person, phone actions) never run in a work space.

Phase 1 PR 7 (SPEC §54): the stores know the space (``space_id`` columns),
so the work that runs LATER — background tasks, Deep Search, follow-ups,
schedules, approvals and their pushes — keeps it: a stored principal is
saved with ``dump`` and rebuilt with ``recheck`` (membership asked again,
``space.member_gone`` when the person left). A project-scoped member
(``project_ids``) chats only in the projects they are invited to and never
reads the space-wide memory (``SELECTED_DENIED``).

``SPACES_ENABLED`` off (default): the header and hello field are ignored.
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field, replace
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote

from .errors import ApiError

PERSONAL_PREFIX = "personal:"
HEADER = "x-brain-space"
CACHE_TTL = 60.0

#: Built-in tools a work-space turn may EXECUTE (design §3.6 `SPACE_TOOLS`).
#: Memory and documents of the space, the web, the chat's own cards; since
#: PR 7 (SPEC §54) also the work that runs later, whose stores now keep the
#: space: background tasks, Deep Search and follow-ups.
SPACE_TOOLS = frozenset({"ask_brain", "remember", "journal_note", "web_search", "public_web_search", "read_url",
                         "artifact", "convert_file", "create_office_file", "ask_user", "load_skill", "save_skill", "timer",
                         "delegate_task", "background_task_status", "deep_research",
                         "research_status", "follow_up",
                         # SPEC §59: tickets; eri-brain-api applies the person's
                         # project scope itself, so not in SELECTED_DENIED
                         "ticket_list", "ticket_get", "ticket_create", "ticket_update",
                         "ticket_comment",
                         # ticket #10: code architecture diagram in work spaces
                         "code_architecture",
                         # SPEC §181.17: Archify diagrams of a project (draw = a job
                         # of the person's, with the code permission; list/read)
                         "project_diagram", "project_diagrams",
                         # SPEC §144: an ERI Code session on a project of the space,
                         # after the person's phone approval (ERI Code's own rules)
                         "code_task",
                         # SPEC §133: offline encyclopedia (Kiwix), no personal data at all
                         "cerca_wiki", "leggi_wiki",
                         # SPEC §133: forecast for a NAMED place only (guarded in its tool: no
                         # default to the person's current/home position)
                         "weather",
                         # SPEC §133: offline routing between named stops, always explicit
                         # places — no default to the person's position
                         "percorso", "isocrona",
                         # SPEC §133: nearby places around a NAMED place only (guarded
                         # above: no default to the person's current position)
                         "nearby_places",
                         # SPEC §133: whole-repo reads; `github_repo` already resolves the
                         # SPACE's own installation/connection in a work turn, never
                         # a member's personal GitHub (`_github_token`, SPEC §54.7)
                         "github_repo",
                         # SPEC §133: consults only the SPACE's own agents in a work turn
                         # (`consult.consultable`, SPEC §53) — never a personal one
                         "consult_agent",
                         # SPEC §133: a long job's later steps stay gated by this same
                         # closed list (bgtasks.py), so the plan itself is neutral
                         "piano_lavoro",
                         # SPEC §133: renders the model's own answer as a card; reads
                         # nothing by itself
                         "mostra_ui",
                         # SPEC §133: exact listing/count of the SPACE's own documents
                         # (scoped by the principal, like ask_brain) — but see
                         # SELECTED_DENIED: not filtered by project
                         "elenca_documenti", "conta_documenti",
                         # SPEC §158: a network-less sandbox; its inputs are this
                         # conversation's own attachments and artifacts only
                         "python"})
#: What a PROJECT-SCOPED member (project_scope `selected`) may not run: the
#: space-wide memory (reads and untagged writes) and the space's MCP servers,
#: which are not filtered by project. Fail-closed until project-filtered
#: reads reach brain-assist (SPEC §54.4).
SELECTED_DENIED = frozenset({"ask_brain", "remember", "journal_note",
                             # SPEC §133: same reason as ask_brain — the space-wide
                             # document index is not filtered by project either
                             "elenca_documenti", "conta_documenti"})
#: Roles that administer a space's content (design §3.1).
MANAGERS = ("owner", "admin")
#: Phone tools a work turn may ask for: a timer only (no calls, messages, apps).
SPACE_DEVICE_TOOLS = frozenset({"set_timer"})


@dataclass(frozen=True)
class SpaceContext:
    id: str
    scope_id: str
    agent_scope: str
    name: str = ""
    role: str = "member"
    instructions: str = ""
    kind: str = "work"
    projects: Tuple[str, ...] = field(default_factory=tuple)
    # SPEC §54: the brain project ids of a project-scoped member (None = every
    # project of the space).
    project_ids: Optional[Tuple[str, ...]] = None
    # a placeholder rebuilt from a store (`stub`): `recheck` replaces it
    stored: bool = False
    # SPEC §55: ERI Code in this space — `code` = allowed at all (owners and
    # admins by role, a member with the `code` flag); `code_project_ids` = the
    # projects of a project-scoped member where it is allowed
    code: bool = False
    code_project_ids: Tuple[str, ...] = ()
    # Fence-removal plan: does anybody else read this space? Fail-closed: a
    # missing answer (older eri-brain-api, a stub rebuilt from a store) = shared.
    # `private_project_ids` = the projects KNOWN to have no other reader.
    shared: bool = True
    private_project_ids: Tuple[str, ...] = ()
    # SPEC §53.7: «*» (whole space) or a project id -> epoch seconds; chats older than this
    # are not shared with the member (absent = the full history was shared)
    history_from: Dict[str, float] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "name": self.name, "role": self.role}

    @property
    def manager(self) -> bool:
        return self.role in MANAGERS

    @property
    def selected(self) -> bool:
        return self.project_ids is not None

    def code_in(self, project_id: Optional[str]) -> bool:
        """ERI Code on this project (SPEC §55): the space-wide permission, and
        for a project-scoped member one of the projects where they have it."""
        if not self.code or not project_id:
            return False
        return not self.selected or project_id in self.code_project_ids


def enabled() -> bool:
    return (os.environ.get("SPACES_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


_cache: Dict[Tuple[str, str], Tuple[float, Dict[str, Any]]] = {}
#: work scope / agent scope -> its space id, learnt from every work principal
#: built here (a scope id is random and belongs to one space for life).
_scope_space: Dict[str, str] = {}


#: work scope -> «the last principal built for it was in an UNSHARED space» (fence-removal plan, step 7: lets a
#: person's own cloud key be used there without the administrator's «all projects» switch). Learnt per request,
#: never persisted; unknown = not solo.
_scope_solo: Dict[str, bool] = {}


def scope_is_solo(scope: Any) -> bool:
    """May the person's own cloud key serve this work scope? `SPACE_PERSONAL_TOOLS=read`, and the space was last seen
    as unshared, attended, not project-scoped. Fail-closed: anything unknown is False."""
    return personal_tools_mode() == "read" and _scope_solo.get(str(scope or "").strip().lower(), False)


def reset_cache() -> None:
    _cache.clear()
    _scope_space.clear()
    _scope_solo.clear()


#: A work scope id is `w-` + 8 base32 characters (`brain_core.scopes.spaces`);
#: its agent scope adds `-agents`. A person id never has this shape.
_WORK_SCOPE_RX = re.compile(r"w-[0-9a-z]{4,}(?:-agents)?")


def is_work_scope(scope: Any) -> bool:
    """Shape check: could `scope` be a work space's scope (or its agent scope)?"""
    return bool(_WORK_SCOPE_RX.fullmatch(str(scope or "").strip().lower()))


def _learn(ctx: "SpaceContext") -> None:
    """Remember which space owns a work scope. ONLY work scopes: a placeholder
    context (`stub`) carries the PERSON as its `scope_id` until `recheck` replaces
    it, and learning that made every later service call naming the person
    (`user_id=alice`) carry the work space's header, so eri-brain-api refused the
    person's own data (403 on Oggi, Agenda, widget...) until a restart."""
    for scope in (ctx.scope_id, ctx.agent_scope):
        if scope and is_work_scope(scope):
            _scope_space[scope.strip().lower()] = ctx.id
    if ctx.scope_id and is_work_scope(ctx.scope_id):
        _scope_solo[ctx.scope_id.strip().lower()] = ctx.shared is False and not ctx.selected and not ctx.stored


def header_for(user_ids: Any) -> Dict[str, str]:
    """``X-Brain-Space`` for a service-token call that names work-space data.

    brain-assist reaches eri-brain-api and eri-rag-api with the service token
    and an explicit ``user_id`` (``brain.py``). Outside a space, eri-brain-api
    refuses every work scope to every caller, the service token included
    (SPEC §50.3, ``Actor.deny``): the only way in is the header, which lets the
    service credential NARROW itself to that one space. So a call naming a
    work scope (or its agent scope) carries the header of the space that
    owns it; a call naming no work scope never carries one (unchanged), and a
    call mixing two spaces gets none and is refused upstream (fail-closed)."""
    if not enabled():
        return {}
    if isinstance(user_ids, str):
        user_ids = [user_ids]
    # a person is never a work scope: no header, whatever was learnt
    found = {_scope_space.get(str(u or "").strip().lower()) for u in user_ids or () if is_work_scope(u)}
    found.discard(None)
    return {"X-Brain-Space": found.pop()} if len(found) == 1 else {}


async def _context(space_id: str, user_id: str) -> Dict[str, Any]:
    """eri-brain-api's answer (cached 60 s, like the registry snapshot there)."""
    from . import brain
    key = (space_id, user_id)
    hit = _cache.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    try:
        d = await brain._req("GET", brain._m(f"/v1/internal/spaces/{quote(space_id, safe=':')}"
                                             "/context"), params={"as_user": user_id}, timeout=8)
    except ApiError as e:
        if e.status_code == 404:
            raise ApiError(404, "space.not_found", "space not found")
        if e.status_code == 403:
            raise ApiError(403, "space.disabled", "spaces are not enabled on this server")
        raise
    if len(_cache) > 1000:
        _cache.clear()
    _cache[key] = (time.time() + CACHE_TTL, d)
    return d


def _epochs(raw: Any) -> Dict[str, float]:
    """`{key: ISO time}` of eri-brain-api -> `{key: epoch}`. An unreadable value becomes «now + a day»
    (fail-closed: nothing older is shown) rather than being dropped (which would share everything)."""
    from datetime import datetime, timezone
    out: Dict[str, float] = {}
    for k, v in (raw or {}).items() if isinstance(raw, dict) else ():
        try:
            dt = datetime.fromisoformat(str(v))
            out[str(k)] = (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()
        except ValueError:
            out[str(k)] = time.time() + 86400
    return out


def space_principal(p: Any, d: Dict[str, Any]) -> Any:
    """The principal of a work-space turn (see the module docstring)."""
    s = d["space"]
    selected = d.get("project_scope") == "selected"
    ctx = SpaceContext(id=s["id"], scope_id=s["scope_id"], agent_scope=s.get("agent_scope") or "",
                       name=s.get("name") or "", role=d.get("role") or "member",
                       instructions=s.get("instructions") or "",
                       projects=tuple(d.get("projects") or ()),
                       # an older eri-brain-api without `project_ids`: no project at
                       # all (fail-closed), never «every project»
                       project_ids=tuple(d.get("project_ids") or ()) if selected else None,
                       # an older eri-brain-api without `code`: no ERI Code (fail-closed)
                       code=d.get("code") is True,
                       code_project_ids=tuple(d.get("code_project_ids") or ()),
                       # an older eri-brain-api without `shared`: shared (fail-closed)
                       shared=d.get("shared") is not False,
                       private_project_ids=tuple(d.get("private_project_ids") or ()),
                       history_from=_epochs(d.get("history_from")))
    _learn(ctx)
    readable = tuple(x for x in d.get("readable") or () if x)
    writable = tuple(x for x in d.get("writable") or () if x in readable)
    return replace(p, user_id=ctx.scope_id, scopes=readable or (ctx.scope_id,),
                   declared_scope=ctx.scope_id, unrestricted=False,
                   display_name=ctx.name or ctx.scope_id, writable=writable,
                   speaker=p.speaker or p.user_id, space=ctx)


async def apply(p: Any, requested: str) -> Any:
    """`p` narrowed to the requested space; `p` itself for the personal space,
    with the flag off, or for an unrestricted (service) credential."""
    req = (requested or "").strip()
    if not req or not enabled() or getattr(p, "space", None) is not None:
        return p
    if req == PERSONAL_PREFIX + p.user_id:
        return p
    if p.unrestricted:
        # A service credential has no person: it cannot be a member. It keeps
        # its own scope (nothing of a work space unless a later PR binds it).
        raise ApiError(403, "space.service", "a service credential cannot select a work space")
    if req.startswith(PERSONAL_PREFIX):
        raise ApiError(404, "space.not_found", "space not found")
    d = await _context(req, p.user_id)
    if d.get("personal"):
        return p
    # A project-scoped member (PR 7): chats bound to their projects only
    # (history), no space-wide memory (SELECTED_DENIED).
    return space_principal(p, d)


def tool_allowed(p: Any, name: str, *, device: bool = False, extra: bool = False, unattended: bool = False) -> bool:
    """May a turn of `p` EXECUTE this tool? Personal space: always (the role
    and agent rules apply as before). Work space: the closed lists above;
    `extra` = an MCP/OpenAPI tool of a server the SPACE owns (never for a
    project-scoped member: a server is not filtered by project). With
    `SPACE_PERSONAL_TOOLS=read` the read-only personal tools are also allowed in an
    UNSHARED space, never in unattended work (`unattended=True`)."""
    if getattr(p, "project_agent", None) is not None:
        from .project_agents import policy as _pa   # project agent turn: closed list, narrowed scopes
        return _pa.tool_allowed(p, name, device=device, extra=extra)
    if getattr(p, "shared_folder", None):
        from . import shared_folders        # SPEC §805.5: a shared folder's closed list
        return shared_folders.tool_allowed(p, name, device=device, extra=extra)
    sp = getattr(p, "space", None)
    if sp is None:
        return True
    if sp.selected and (extra or name in SELECTED_DENIED):
        return False
    if extra:
        return True
    if (not device and not unattended and name in PERSONAL_READ_TOOLS
            and runs_as_person(p, name)):
        return True         # fence-removal plan: SPACE_PERSONAL_TOOLS=read, unshared space, attended turn
    return name in (SPACE_DEVICE_TOOLS if device else SPACE_TOOLS)


#: Fence-removal plan, step 4: personal-data tools that may run in an UNSHARED project, read-only. Everything
#: else of the person's (mail_send, home_control, camera, calendar/task writes, phone actions) stays closed.
PERSONAL_READ_TOOLS = frozenset({"calendar_list", "calendar_free", "check_availability", "contact_info", "home_state",
                                 "location", "mail_search", "mail_read", "mail_accounts", "task_list", "agenda_brief"})
#: What a turn must NOT do once it has read personal data: anything that persists into the project (memory,
#: journal, artifacts, files, skills, tickets, later jobs). The conversation is private from then on.
TAINT_DENIED = frozenset({"remember", "journal_note", "artifact", "convert_file", "create_office_file", "send_file", "save_skill",
                          "delegate_task", "follow_up", "deep_research", "piano_lavoro", "board_plan", "ticket_create",
                          "ticket_update", "ticket_comment", "code_task", "wiki_create", "wiki_update",
                          "project_diagram"})


def personal_tools_mode() -> str:
    """`SPACE_PERSONAL_TOOLS`: `off` (default) = the closed list; `read` = PERSONAL_READ_TOOLS in an unshared project."""
    v = (os.environ.get("SPACE_PERSONAL_TOOLS") or "off").strip().lower()
    return v if v in ("off", "read") else "off"


def runs_as_person(p: Any, name: str, project_id: Optional[str] = None) -> bool:
    """Does this call of a work-space turn run as the PERSON (their own data) instead of as the space? Only a
    read-only personal tool, only in an unshared project, only with the flag on, never for a stored principal."""
    return (personal_tools_mode() == "read" and getattr(p, "space", None) is not None
            and not p.space.selected and name in PERSONAL_READ_TOOLS and not is_shared(p, project_id))


def person_view(p: Any) -> Any:
    """The principal of the PERSON behind a work-space turn: their own scope, no space. Personal tools read
    `principal.user_id`; in a work turn that is the space's scope, so they must run with this instead."""
    sp = getattr(p, "space", None)
    if sp is None:
        return p
    who = person(p)
    return replace(p, user_id=who, scopes=(who,), declared_scope=who, writable=None, speaker="", space=None,
                   unrestricted=False, display_name=who)


def _cutoff_day(p: Any) -> Optional[str]:
    """«YYYY-MM-DD» (UTC) of the space-wide invitation cutoff of a member invited without the full history, else None."""
    sp = getattr(p, "space", None)
    ts = (getattr(sp, "history_from", None) or {}).get("*") if sp is not None else None
    if ts is None:
        return None
    from datetime import datetime, timezone
    return datetime.fromtimestamp(float(ts), timezone.utc).date().isoformat()


def drop_before_cutoff(p: Any, rows: list, key: str = "date") -> list:
    """SPEC §53.12: what the project holds from BEFORE the member was invited (without the full history) is not
    theirs to read. Day granularity, and the cutoff day itself is dropped (an item of that morning may predate the
    invitation); a row with no date is dropped too (fail-closed). No cutoff: the rows as they are."""
    day = _cutoff_day(p)
    if day is None:
        return rows
    return [r for r in rows if str(r.get(key) or "")[:10] > day]


#: personal memory view (SPEC §53.12): hits taken from the person's solo projects, per project
SOLO_HITS_PER_PROJECT = 4


async def solo_project_hits(p: Any, query: str) -> list:
    """The person's memories that live in projects nobody else reads, each labelled with its project (provenance).
    Only for a PERSONAL principal and `SPACE_PERSONAL_TOOLS=read`; a project that becomes shared drops out at once
    (it is asked per call, never copied). Nothing is moved or merged: the rows stay in the project's own scope."""
    if personal_tools_mode() != "read" or getattr(p, "space", None) is not None or getattr(p, "unrestricted", False) \
            or getattr(p, "speaker", "") or not enabled():
        return []
    from . import brain
    try:
        reach = await reach_principals(p)
    except ApiError:
        return []
    out: list = []
    for space, wp in reach[1:]:
        if space is None or wp.space is None or wp.space.selected or is_shared(wp):
            continue
        try:
            hits = await brain.search_memories(query, wp.user_id, SOLO_HITS_PER_PROJECT)
        except ApiError:
            continue
        for h in hits:
            out.append({**h, "source_project": {"space_id": space["id"], "name": space.get("name") or ""}})
    return out


async def fresh_unshared(p: Any) -> bool:
    """Is the space STILL unshared, asked to eri-brain-api now (never the 60 s cache)? Fail-closed: any error = False."""
    sp = getattr(p, "space", None)
    if sp is None or sp.stored:
        return False
    _cache.pop((sp.id, person(p)), None)
    try:
        d = await _context(sp.id, person(p))
    except ApiError:
        return False
    return d.get("shared") is False and not d.get("personal")


def is_shared(p: Any, project_id: Optional[str] = None) -> bool:
    """May somebody other than the person read what this turn produces?

    The gate that «work space» used to stand for (fence-removal plan): a
    personal tool (mail, home, calendar, contacts, location) may only ever run
    where nobody else reads the conversation, the memory or the artifacts.
    Fail-closed: a shared account or folder, a stored principal, an older
    eri-brain-api, or a project not known to be private all answer True. The
    personal space answers False. Nothing consults this yet: the closed list
    `SPACE_TOOLS` still applies to every work-space turn."""
    if getattr(p, "shared_folder", None):
        return True
    sp = getattr(p, "space", None)
    if sp is None:
        return bool(getattr(p, "speaker", ""))        # a shared account's turn
    if sp.stored:
        return True
    if sp.shared is False:
        return False                    # nobody else is in the space at all
    return not (project_id and project_id in sp.private_project_ids)


# ── the person behind a principal, and the space of what they cause ─────────

def person(p: Any) -> str:
    """The PERSON acting: the speaker of a work-space principal, else the
    principal's user."""
    if getattr(p, "space", None) is not None:
        return getattr(p, "speaker", "") or p.user_id
    return p.user_id


def space_id(p: Any) -> Optional[str]:
    sp = getattr(p, "space", None)
    return sp.id if sp is not None else None


def notify_space(p: Any) -> Optional[Dict[str, str]]:
    """`notify(..., space=)` for what a work principal causes (SPEC §54.6)."""
    sp = getattr(p, "space", None)
    return {"id": sp.id, "name": sp.name or sp.id} if sp is not None else None


def manager(p: Any) -> bool:
    sp = getattr(p, "space", None)
    return sp is not None and sp.manager


# ── stored principals (bg tasks, follow-ups, schedules, approvals, code) ─────

def dump(p: Any) -> Dict[str, Any]:
    """The fields a store keeps next to a principal so that later work runs in
    the same space (empty for the personal space: stored rows stay as before)."""
    sp = getattr(p, "space", None)
    if sp is None:
        return {}
    return {"space_id": sp.id, "speaker": person(p)}


def stub(p: Any, d: Optional[Dict[str, Any]]) -> Any:
    """A principal read back from a store, marked with its space until
    `recheck` rebuilds it. Fail-closed meanwhile: `tool_allowed` already
    applies the space profile, and with no project ids not even the
    space-wide memory of a project-scoped member."""
    sid = str((d or {}).get("space_id") or "")
    if not sid:
        return p
    who = str((d or {}).get("speaker") or "") or p.speaker or p.user_id
    ctx = SpaceContext(id=sid, scope_id=p.user_id, agent_scope="", project_ids=(), stored=True)
    _learn(ctx)
    return replace(p, speaker=who, space=ctx, unrestricted=False)


async def recheck(p: Any) -> Any:
    """A stored work principal rebuilt from eri-brain-api's answer NOW: the
    membership is asked again (never the 60 s cache), so a person removed from
    the space, or a space no longer reachable, stops the work with
    `space.member_gone` (design §2.7, finding 26's pattern)."""
    sp = getattr(p, "space", None)
    if sp is None:
        return p
    who = person(p)
    if not enabled():
        raise ApiError(403, "space.disabled", "spaces are not enabled on this server")
    _cache.pop((sp.id, who), None)
    try:
        d = await _context(sp.id, who)
    except ApiError as e:
        if e.status_code in (403, 404, 422):
            raise ApiError(403, "space.member_gone", "no longer a member of this space")
        raise
    if d.get("personal") or (d.get("space") or {}).get("id") != sp.id:
        raise ApiError(403, "space.member_gone", "no longer a member of this space")
    base = replace(p, user_id=who, scopes=(who,), declared_scope=who, writable=None,
                   speaker="", space=None, unrestricted=False)
    return space_principal(base, d)


async def for_person(who: str, sid: str, token_name: str, display_name: str = "") -> Any:
    """The space principal of `who` in `sid`, for work started by the server
    (an approval's continuation): the same check as `recheck`."""
    from .auth import Principal
    base = Principal(user_id=who, scopes=(who,), token_name=token_name, declared_scope=who,
                     display_name=display_name or who)
    return await recheck(stub(base, {"space_id": sid, "speaker": who}))


_WS_ID = re.compile(r"ws_[0-9A-HJKMNP-TV-Z]{26}")


async def reach_principals(p: Any) -> list:
    """`[(None, p), ({id, name}, p narrowed to that space), …]`: the person in Personal, then in each work
    space they are a member of NOW (eri-brain-api checks it per space). A space they are not (or no longer) in
    is never listed or named; spaces unreachable = Personal only. Asked from inside a space: refused —
    this is the personal view that lists them all (SPEC §78), exactly as the chats' «Recenti» does.

    Every principal is built by `apply`, i.e. narrowed the way a request carrying that space's header
    would be: nothing here adds a header to a call about the PERSON (see `header_for`)."""
    if getattr(p, "space", None) is not None:
        raise ApiError(422, "space.personal_only", "list every space from the personal context (no X-Brain-Space)")
    out: list = [(None, p)]
    if not enabled() or getattr(p, "unrestricted", False):
        return out
    from . import brain
    try:
        d = await brain._req("GET", brain._m("/v1/internal/space-scopes"), timeout=8)
    except ApiError:
        return out
    seen = set()
    for row in (d or {}).get("scopes") or []:
        sid = str((row or {}).get("space_id") or "")
        if not _WS_ID.fullmatch(sid) or sid in seen:
            continue
        seen.add(sid)
        try:
            wp = await apply(p, sid)
        except ApiError:
            continue
        sp = getattr(wp, "space", None)
        if sp is None or sp.id != sid:
            continue
        out.append(({"id": sid, "name": sp.name or ""}, wp))
    return out


async def context_of(sid: str, who: str) -> Dict[str, Any]:
    """eri-brain-api's view of `who` in `sid` (404 `space.not_found` otherwise);
    for routes that act on a space named in the request body."""
    if not enabled():
        raise ApiError(404, "space.not_found", "space not found")
    if not sid or sid.startswith(PERSONAL_PREFIX):
        raise ApiError(404, "space.not_found", "space not found")
    d = await _context(sid, who)
    if d.get("personal"):
        raise ApiError(404, "space.not_found", "space not found")
    return d


async def narrow_to(p: Any, space_id: Optional[str]) -> Any:
    """`p` acting in the space that owns a resource the request names (a
    project, a chat folder, a conversation; SPEC §128), so the client need not
    send ``X-Brain-Space``: a personal principal is narrowed to that work space
    (membership checked by eri-brain-api, 404 for a non-member). A request already
    in a space must be in THAT one: ``409 space.project_mismatch`` otherwise.
    A personal resource, or no space, leaves `p` as it is."""
    sid = (space_id or "").strip()
    cur = getattr(p, "space", None)
    if not sid or sid.startswith(PERSONAL_PREFIX):
        if cur is not None and sid:
            raise ApiError(409, "space.project_mismatch", "this belongs to the personal space, not to the "
                                                         "space the request names")
        return p
    if cur is not None:
        if cur.id != sid:
            raise ApiError(409, "space.project_mismatch", "this belongs to another space than the one "
                                                         "the request names")
        return p
    return await apply(p, sid)
