# SPDX-License-Identifier: MPL-2.0
"""Published agents and the per-person catalogue (SPEC §444).

The administrator PUBLISHES an agent (`visibility: everyone`, default `private`); every other person finds it in
the Studio's catalogue and ADDS it to their own roster (and removes it again). Nothing appears by itself. An added
agent is still the administrator's one (their instructions, tools list, starters) but it RUNS on the data of
whoever talks to it: tools and tool servers resolve on the caller, never on the owner.

Everything here is behind `AGENT_CATALOG=1` (off = every public agent shows up by itself, as before).

Origins of an agent (`origin` in its JSON): `local` (made or installed here), `published` (someone else's, offered by
the administrator), `hub` (installed from a hub; `hub_ref` not `bundled/…`: see SPEC §444.6 for the hub catalogue).
"""
from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional, Sequence

from ..errors import ApiError
from . import service as svc
from .studio import SERVER_RX

# built-in tool name prefix -> connector id; the person's own catalogue says whether it exists for THEM
CONNECTORS = (("mail_", "mail"), ("calendar_", "calendar"), ("agenda_brief", "calendar"), ("task_", "tasks"),
              ("contact_info", "contacts"), ("browser_", "browser"))
LINKS = {"server": "tool_sources", "mail": "connectors", "calendar": "connectors", "tasks": "connectors",
         "contacts": "connectors", "browser": "connectors"}


def enabled() -> bool:
    return os.getenv("AGENT_CATALOG", "").strip().lower() in ("1", "true", "yes", "on")


def off() -> ApiError:
    return ApiError(404, "agents.catalog_off", "the agent catalogue is not enabled on this server")


def origin(a: Dict[str, Any], acc: Any) -> str:
    ref = str(a.get("hub_ref") or "")
    if ref and not ref.startswith("bundled/"):
        return "hub"
    if svc.published(a) and not acc.can_read(a["owner"]):
        return "published"
    return "local"


def requires(a: Dict[str, Any], servers: set, known: set,
             personal: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """What the agent needs, and whether THE CALLER has it: `servers` = slugs of the caller's tool servers,
    `known` = tool names of the caller's own catalogue (a mailbox only shows up for who linked one)."""
    out: Dict[str, Dict[str, Any]] = {}
    for t in a.get("tools") or []:
        t = str(t or "").strip()
        m = SERVER_RX.match(t)
        if m:
            slug = m.group(2)
            item = out.setdefault("server:" + slug, {"id": slug, "kind": "server", "label": slug,
                                                     "ok": slug in servers, "link": LINKS["server"]})
            if (personal or {}).get(slug):      # the server is there, but works on the caller's own account
                item["connector"] = personal[slug]
            continue
        for pre, cid in CONNECTORS:
            if t.startswith(pre):
                have = any(n.startswith(pre) for n in known)
                out.setdefault("c:" + cid, {"id": cid, "kind": "connector", "label": cid,
                                            "ok": have, "link": LINKS[cid]})
                if have:
                    out["c:" + cid]["ok"] = True
    return list(out.values())


def servers_of(p: Any) -> set:
    try:
        from ..mcp_client import registry as mcp
        from ..mcp_client import store as mcp_store
        return {s["slug"] for s in mcp_store.for_owners(mcp.owners_for(p)) if s.get("enabled")}
    except Exception:  # noqa: BLE001
        return set()


def personal_connectors(p: Any) -> Dict[str, str]:
    """slug -> connector id (`mealie`…) of the caller's visible servers that act on a personal account
    (operator's `MCP_USER_CONNECTORS`): what the caller still has to link, whatever the server's owner."""
    try:
        from ..mcp_client import registry as mcp
        from ..mcp_client import store as mcp_store
        from ..mcp_client import userconn
        out = {}
        for s in mcp_store.for_owners(mcp.owners_for(p)):
            c = userconn.connector_for(str(s.get("url") or ""))
            if c:
                out[s["slug"]] = c
        return out
    except Exception:  # noqa: BLE001
        return {}


def needs_for(a: Dict[str, Any], p: Any) -> List[Dict[str, Any]]:
    return requires(a, servers_of(p), svc.known_tools(p), personal_connectors(p))


def _users() -> Dict[str, Any]:
    try:
        from .. import brain
        return (brain._REG or {}).get("users") or {}
    except Exception:  # noqa: BLE001
        return {}


def people_choices(exclude: str = "") -> List[Dict[str, Any]]:
    """SPEC §447: the active human users of the registry the administrator may share with (not themselves)."""
    out = []
    for uid, d in _users().items():
        d = d or {}
        if uid == exclude or d.get("kind", "human") != "human" or d.get("active", True) is False:
            continue
        out.append({"id": uid, "name": str(d.get("display_name") or uid),
                    "groups": [str(g).lower() for g in d.get("memberships") or []]})
    return sorted(out, key=lambda x: x["name"].casefold())


_MEMBERS: Dict[str, Optional[set]] = {}      # filled by `prefetch_members` for ONE decision, then cleared


async def prefetch_members(p: Any) -> None:
    """SPEC §447: the registry brain-assist reads is the scoped one (memberships of other people are missing), so
    the membership proof comes from eri-brain-api's service-only group route. Unknown (None) = nobody is proven."""
    from ..mcp_client import registry as mcp
    _MEMBERS.clear()
    for g in mcp.owners_for(p):
        if g != p.user_id:
            from .. import brain
            _MEMBERS[g] = await brain.group_members(g)


def members_of(group: str) -> set:
    """Persons proven to be members of the shared account `group`: what eri-brain-api's group route said (already
    fetched), else what the registry shows (their `memberships`, or the group's own `members`; the scoped
    registry may show none: then nobody is proven and nothing moves)."""
    if _MEMBERS.get(group) is not None:
        return set(_MEMBERS[group])
    users = _users()
    out = {u for u, d in users.items() if group in [str(g).lower() for g in (d or {}).get("memberships") or []]}
    out.update(str(m) for m in (users.get(group) or {}).get("members") or [])
    return out


def _clean_people(raw: Any, owner: str) -> List[str]:
    """Validated `shared_with`: active human users of the registry, not the owner, no duplicates."""
    if not isinstance(raw, (list, tuple)):
        raise ApiError(422, "agents.share_people_invalid", "shared_with must be a list of users")
    ok = {c["id"] for c in people_choices(owner)}
    out: List[str] = []
    for x in raw:
        x = str(x or "").strip().lower()
        if x not in ok:
            raise ApiError(422, "agents.share_people_invalid", f"'{x}' is not an active person of this install")
        if x not in out:
            out.append(x)
    return out


def share_servers(acc: Any, p: Any, tools: Optional[List[str]], confirm: bool,
                  household: Sequence[str] = (), people: Optional[List[str]] = None,
                  dry: bool = False) -> Dict[str, Any]:
    """SPEC §446/§447: an agent published by the administrator uses tool servers that live under the
    administrator. Per slug the state is:
    - `per_person` (template flag): its backend serves each caller with their own identity; moved to the
      shared account with `confirm` (default), otherwise listed in `pending`;
    - `household`: a server that is not per-person and runs on the ADMINISTRATOR's own access (one Radarr key
      for the house…). Moved only once it is marked `household`, and it gets marked only when its slug is in
      `household` (the administrator's explicit confirmation: the people use THEIR access). Unmarked: listed
      in `household_pending`;
    - `admin_only`: unraid, server-ops, anything marked `admin_only`: never moved, whatever is asked
      (a slug asked in `household` is listed in `refused`).
    With `people` (visibility `people`) a server is moved only if EVERY chosen person is a member of the target
    group; otherwise nothing moves, `not_members` says who, and the servers stay as they are (`held`).
    `dry` computes the same answer and changes nothing (the Studio's share dialog)."""
    from ..mcp_client import registry as mcp
    from ..mcp_client import store as mcp_store
    from ..mcp_client import templates
    from . import studio
    out: Dict[str, Any] = {"shared": [], "pending": [], "admin_only": [], "household_pending": [],
                           "refused": [], "held": [], "not_members": [], "group": None, "servers": []}
    slugs = studio.servers_needed(tools)
    if not slugs:
        return out
    owners = mcp.owners_for(p)
    groups = [o for o in owners if o != p.user_id]
    group = "family" if "family" in groups else (groups[0] if groups else None)
    if people is not None:          # the target group must hold everybody chosen
        want = set(people)
        fit = [g for g in ([group] if group else []) + [g for g in groups if g != group]
               if want <= members_of(g)]
        if fit:
            group = fit[0]
        else:
            out["not_members"] = sorted(want - members_of(group)) if group else sorted(want)
            group = None
    out["group"] = group
    asked = {str(x).strip().lower() for x in household or ()}
    mine = {s["slug"]: s for s in mcp_store.for_owners([p.user_id], None) if s["owner"] == p.user_id}
    for slug in slugs:
        s = mine.get(slug)
        if s is None:           # not the administrator's own personal server (already shared, or not theirs)
            if mcp_store.by_slug(slug):
                out["servers"].append({"slug": slug, "state": "shared"})
            continue
        if templates.never_shareable(s):
            out["admin_only"].append(slug)
            out["servers"].append({"slug": slug, "state": "admin_only"})
            if slug in asked:
                out["refused"].append(slug)
            continue
        pp = templates.per_person(s)
        marked = s.get("share_mode") == "household"
        out["servers"].append({"slug": slug, "state": "per_person" if pp else ("household" if marked
                                                                              else "household_unmarked")})
        if not pp and not marked and slug not in asked:
            out["household_pending"].append(slug)
            continue
        if not confirm:
            out["pending"].append(slug)
            continue
        if group is None:
            out["held"].append(slug)       # nowhere to share it (no group, or not all the chosen are in it)
            if not people:
                out["admin_only"].append(slug)
            continue
        if dry:
            out["shared"].append(slug)
            continue
        fields: Dict[str, Any] = {"owner": group}
        if not pp and not marked:
            fields["share_mode"] = "household"     # explicit yes: the people use the administrator's access
        mcp_store.update(s["id"], fields)
        out["shared"].append(slug)
    return out


def guard_publish(acc: Any, before: Optional[Dict[str, Any]], fields: Dict[str, Any]) -> Dict[str, Any]:
    """Checks a create/patch that leaves the agent published (to everyone or to chosen people); returns the
    `meta` to store (stamp or none). Only the administrator publishes or changes who it is shared with; an agent
    with reference documents or its own notes is refused (those are the owner's personal data and would be read
    in the owner's scope by whoever uses it)."""
    state = {**(before or {}), **fields}
    meta = dict(fields.get("meta", (before or {}).get("meta")) or {})
    vis = state.get("visibility")
    if vis != "people":
        meta.pop("shared_with", None)
    if vis == "people" and (not enabled() or state.get("space_id")):
        raise ApiError(422, "agents.share_people_unavailable",
                       "sharing with chosen people needs the agent catalogue and a personal agent")
    if not enabled() or state.get("space_id"):
        return meta
    was = bool(before) and svc.published(before)
    if not svc.published(state):
        meta.pop("published", None)
        return meta
    people: List[str] = []
    if vis == "people":
        people = _clean_people(meta.get("shared_with") or [], getattr(acc, "user_id", ""))
        if not people:
            raise ApiError(422, "agents.share_people_empty", "choose at least one person to share with")
        meta["shared_with"] = people
    changed = (not was or (before or {}).get("visibility") != vis
               or (vis == "people" and sorted(svc.shared_with(before or {})) != sorted(people)))
    if changed and not getattr(acc, "admin", False):
        raise ApiError(403, "agents.publish_admin_only", "only an administrator can publish an agent to everyone")
    if state.get("knowledge"):
        raise ApiError(422, "agents.publish_has_knowledge",
                       "an agent with reference documents cannot be published: they are yours")
    if (meta.get("notes") or {}).get("enabled"):
        raise ApiError(422, "agents.publish_has_notes", "turn the agent's own notes off before publishing it")
    if not was or not meta.get("published"):
        meta["published"] = {"by": getattr(acc, "viewer", acc.user_id), "at": time.time()}
    return meta
