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
from typing import Any, Dict, List, Optional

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
    if a.get("visibility") == "everyone" and not acc.can_read(a["owner"]):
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


def share_servers(acc: Any, p: Any, tools: Optional[List[str]], confirm: bool) -> Dict[str, Any]:
    """SPEC §446: an agent published by the administrator uses tool servers that live under the administrator.
    Servers made from a `per_person` template (their backend serves each caller with their own identity) are
    moved to the shared account the administrator belongs to, so everybody who adds the agent has them; only
    with `confirm`, otherwise they are just listed (`pending`). Any other server (unraid, server-ops, custom…)
    is NEVER moved: it is reported in `admin_only` as it will not work for the others."""
    from ..mcp_client import registry as mcp
    from ..mcp_client import store as mcp_store
    from ..mcp_client import templates
    from . import studio
    out: Dict[str, Any] = {"shared": [], "pending": [], "admin_only": [], "group": None}
    slugs = studio.servers_needed(tools)
    if not slugs:
        return out
    owners = mcp.owners_for(p)
    groups = [o for o in owners if o != p.user_id]
    group = "family" if "family" in groups else (groups[0] if groups else None)
    out["group"] = group
    mine = {s["slug"]: s for s in mcp_store.for_owners([p.user_id], None) if s["owner"] == p.user_id}
    for slug in slugs:
        s = mine.get(slug)
        if s is None:           # not the administrator's own personal server (already shared, or not theirs)
            continue
        if not templates.per_person(s):
            out["admin_only"].append(slug)
        elif group is None:
            out["admin_only"].append(slug)      # nowhere to share it: it stays theirs
        elif confirm:
            mcp_store.update(s["id"], {"owner": group})
            out["shared"].append(slug)
        else:
            out["pending"].append(slug)
    return out


def guard_publish(acc: Any, before: Optional[Dict[str, Any]], fields: Dict[str, Any]) -> Dict[str, Any]:
    """Checks a create/patch that leaves the agent published; returns the `meta` to store (stamp or none).
    Only the administrator publishes; an agent with reference documents or its own notes is refused (those are
    the owner's personal data and would be read in the owner's scope by whoever uses it)."""
    state = {**(before or {}), **fields}
    meta = dict(fields.get("meta", (before or {}).get("meta")) or {})
    if not enabled() or state.get("space_id"):
        return meta
    was = bool(before) and before.get("visibility") == "everyone"
    if state.get("visibility") != "everyone":
        meta.pop("published", None)
        return meta
    if not was and not getattr(acc, "admin", False):
        raise ApiError(403, "agents.publish_admin_only", "only an administrator can publish an agent to everyone")
    if state.get("knowledge"):
        raise ApiError(422, "agents.publish_has_knowledge",
                       "an agent with reference documents cannot be published: they are yours")
    if (meta.get("notes") or {}).get("enabled"):
        raise ApiError(422, "agents.publish_has_notes", "turn the agent's own notes off before publishing it")
    if not was or not meta.get("published"):
        meta["published"] = {"by": getattr(acc, "viewer", acc.user_id), "at": time.time()}
    return meta
