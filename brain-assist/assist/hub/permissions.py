# SPDX-License-Identifier: MPL-2.0
"""Hub permissions (SPEC §42.12): items never grant anything; permissions are
recomputed from the item's own files (tools list) and the caller's catalogue,
never trusted from the index. Fail-closed: unknown built-in or a server not
visible counts as writing. `trusted` on tool servers is only read, never changed.
Verification is only "bundled" until signatures (minisign) land."""
from __future__ import annotations

import os
from fnmatch import fnmatchcase
from typing import Any, Dict, Iterable, List, Optional

from ..agents.service import ALWAYS
from ..agents.studio import SERVER_RX
from ..errors import ApiError

BUILTIN_READ = frozenset({
    "ask_brain", "task_list", "calendar_list", "contact_info", "home_state", "weather",
    "web_search", "public_web_search", "read_url", "deep_research", "research_status", "mail_search", "mail_read", "mail_show",
    "mail_accounts", "camera_look", "location", "stato_server", "calendar_free", "agenda_brief",
    "nearby_places", "load_skill", "hub_search", "hub_describe", "background_task_status", "ticket_list", "ticket_get",
    "github_repos", "github_issues", "aderenza_terapia", "github_repo",
    "elenca_documenti", "conta_documenti"
})

WEB_TOOLS = frozenset({"web_search", "public_web_search", "read_url", "deep_research", "research_status"})
MEMORY_WRITES = frozenset({"remember", "journal_note"})


def compute_agent(
    tools: Optional[List[str]],
    requires: Optional[Dict],
    catalogue: List[Dict],
    have_servers: Iterable[str],
) -> Dict:
    """Compute permissions for an agent from its tools list, requires dict,
    the catalogue, and the available servers."""
    have_servers_set = set(have_servers)

    # Normalize inputs: tools is None means all tools
    if tools is None:
        entries = [{
            "tool": "*", "group": "all", "write": True, "available": True,
            "server": None, "present": None, "matches": [],
            "needs_approval": False, "trusted": False
        }]
    else:
        entries = []
        seen = set()

        for t in tools or []:
            t = str(t or "").strip()
            if not t or t in seen:
                continue
            seen.add(t)

            entry: Dict[str, Any] = {"tool": t}

            # Classify: device, server (mcp/oapi), or builtin
            if t.startswith("device:"):
                entry["group"] = "device"
                entry["write"] = True
                entry["available"] = True
                entry["server"] = None
                entry["present"] = None
                entry["matches"] = []
                # the person's computer (desktops.py) is approved on the computer itself, per action
                entry["needs_approval"] = t.startswith("device:computer.")
                entry["trusted"] = False
            elif SERVER_RX.match(t):
                # Server tool: mcp__slug__ or oapi__slug__
                m = SERVER_RX.match(t)
                slug = m.group(2)
                entry["group"] = "server"
                entry["server"] = slug
                entry["present"] = slug in have_servers_set

                # Find matches in catalogue
                matches = [
                    row["name"] for row in catalogue
                    if row.get("kind") == "mcp"
                    and row.get("server_slug") == slug
                    and fnmatchcase(row["name"], t)
                ]
                entry["matches"] = matches[:20]
                entry["available"] = bool(matches)

                # Write determination: fail-closed
                # write if: not present OR not matches OR any risk != "read"
                has_write_risk = any(
                    row.get("risk") != "read"
                    for row in catalogue
                    if row.get("kind") == "mcp"
                    and row.get("server_slug") == slug
                    and fnmatchcase(row["name"], t)
                )
                entry["write"] = (not entry["present"]) or (not entry["available"]) or has_write_risk

                # Approval and trust
                entry["needs_approval"] = any(
                    row.get("needs_approval")
                    for row in catalogue
                    if row.get("kind") == "mcp"
                    and row.get("server_slug") == slug
                    and fnmatchcase(row["name"], t)
                )
                entry["trusted"] = any(
                    row.get("trusted")
                    for row in catalogue
                    if row.get("kind") == "mcp"
                    and row.get("server_slug") == slug
                    and fnmatchcase(row["name"], t)
                )
            else:
                # Builtin tool
                builtin_names = {row["name"] for row in catalogue if row.get("kind") == "server"} | ALWAYS
                matches = [n for n in builtin_names if fnmatchcase(n, t)]
                entry["matches"] = matches[:20]
                entry["available"] = bool(matches)

                # Determine write: fail-closed
                judged = matches or [t.rstrip("*?")]
                entry["write"] = any(n not in BUILTIN_READ and n not in ALWAYS for n in judged)
                entry["group"] = "write" if entry["write"] else "read"
                entry["server"] = None
                entry["present"] = None
                entry["needs_approval"] = False
                entry["trusted"] = False

            entries.append(entry)

    # Build perms dict
    perms: Dict[str, Any] = {"entries": entries}

    # tools_read and tools_write
    perms["tools_read"] = [e["tool"] for e in entries if not e["write"] and e["group"] != "device"]
    perms["tools_write"] = [e["tool"] for e in entries if e["write"] and e["group"] != "device"]
    perms["device"] = [e["tool"] for e in entries if e["group"] == "device"]

    # tool_servers: merge from entries and requires.tool_servers
    tool_servers_dict: Dict[str, Dict[str, Any]] = {}

    # From entries (servers that appear in tools list)
    for e in entries:
        if e.get("group") == "server":
            slug = e["server"]
            if slug not in tool_servers_dict:
                tool_servers_dict[slug] = {
                    "slug": slug,
                    "present": e["present"],
                    "declared": False,
                    "template": None,
                    "protocol": None,
                    "note": None,
                    "self_hosted": False,
                }

    # From requires.tool_servers (explicitly declared by hub)
    requires_servers: Dict[str, Dict[str, Any]] = {}
    if isinstance(requires, dict):
        ts = requires.get("tool_servers")
        # a list of {slug, template, protocol, self_hosted, note} (collection._requires)
        for srv in ts if isinstance(ts, list) else []:
            slug = srv.get("slug") if isinstance(srv, dict) else None
            if not isinstance(slug, str) or not slug.strip() or slug in requires_servers:
                continue
            slug = slug.strip()
            requires_servers[slug] = {
                "slug": slug,
                "present": slug in have_servers_set,
                "declared": True,
                "template": _str_or_none(srv.get("template")),
                "protocol": _str_or_none(srv.get("protocol")),
                "note": _str_or_none(srv.get("note")),
                "self_hosted": bool(srv.get("self_hosted")),
            }

    # Merge: requires_servers take precedence for `declared` fields
    for slug, srv_data in requires_servers.items():
        if slug in tool_servers_dict:
            # Update with declared info from requires
            tool_servers_dict[slug].update({
                "declared": True,
                "template": srv_data.get("template"),
                "protocol": srv_data.get("protocol"),
                "note": srv_data.get("note"),
                "self_hosted": srv_data.get("self_hosted", False),
            })
        else:
            tool_servers_dict[slug] = srv_data

    perms["tool_servers"] = list(tool_servers_dict.values())

    # connectors: from requires.connectors
    perms["connectors"] = []
    if isinstance(requires, dict) and isinstance(requires.get("connectors"), list):
        perms["connectors"] = [str(c) for c in requires["connectors"] if isinstance(c, str)]

    # network
    network = []
    # "web" if any matched builtin in WEB_TOOLS
    for e in entries:
        if e.get("group") in ("read", "write") and e["available"]:
            for m in e.get("matches", []):
                if m in WEB_TOOLS:
                    network.append("web")
                    break
    # "tool_servers" if any server entry
    if any(e.get("group") == "server" for e in entries):
        network.append("tool_servers")

    perms["network"] = list(dict.fromkeys(network))  # dedupe while preserving order

    # memory_write
    perms["memory_write"] = any(e["write"] and e["tool"] in MEMORY_WRITES for e in entries)

    # all_tools
    perms["all_tools"] = tools is None

    # writes
    perms["writes"] = (
        bool(perms["tools_write"])
        or bool(perms["device"])
        or bool(perms["connectors"])
        or perms["all_tools"]
    )

    # undeclared: only when requires.eri_tools is non-empty list
    perms["undeclared"] = []
    eri_tools = requires.get("eri_tools") if isinstance(requires, dict) else None
    if isinstance(eri_tools, list) and eri_tools:
        declared = {str(x) for x in eri_tools}
        # Find literal tools (no * or ?) that are builtins or unknown (not device or server pattern)
        undeclared = []
        for e in entries:
            tool = e["tool"]
            # Skip patterns, device tools, and server patterns
            if "*" in tool or "?" in tool or tool.startswith("device:") or SERVER_RX.match(tool):
                continue
            # This is a literal builtin - check if it's declared
            if tool not in declared and tool not in ALWAYS:
                undeclared.append(tool)
        perms["undeclared"] = undeclared

    return perms


def _str_or_none(v: Any) -> Optional[str]:
    return str(v)[:400] if isinstance(v, (str, int)) and str(v) else None


def compute_skill(notes: Optional[List[str]] = None) -> Dict:
    """Compute permissions for a skill: same keys as compute_agent, everything
    empty/False, plus 'notes'."""
    return {
        "entries": [],
        "tools_read": [],
        "tools_write": [],
        "device": [],
        "tool_servers": [],
        "connectors": [],
        "network": [],
        "memory_write": False,
        "all_tools": False,
        "writes": False,
        "undeclared": [],
        "notes": notes or [],
    }


def consented_tools(perms: Dict, consented: Optional[List[str]]) -> Optional[List[str]]:
    """Check and filter consented tools. Returns list of consented entry tools
    in entry order, or None if "*" was ticked for an "all" entry."""
    if consented is None:
        raise ApiError(422, "hub.consent_required", "tick the tools this agent may use")

    consented_set = set(consented)
    entry_tools = {e["tool"] for e in perms.get("entries", [])}

    # Validate: every consented item must be a known entry
    for c in consented:
        if c not in entry_tools:
            raise ApiError(422, "hub.consent_unknown", f"unknown tool: {c}")

    # Handle "all" entry
    all_entry = next((e for e in perms.get("entries", []) if e.get("group") == "all"), None)
    if all_entry:
        if "*" in consented_set:
            return None  # Every tool
        else:
            return []  # No tools

    # Return consented tools in entry order
    result = []
    for e in perms.get("entries", []):
        if e["tool"] in consented_set:
            result.append(e["tool"])

    return result


def _dropped(e: Dict) -> bool:
    """A literal built-in the caller does not have: the install drops it
    (`studio.portable` → `unmapped_tools`), so it can never run."""
    return e.get("group") in ("read", "write") and not e.get("available") \
        and not any(ch in str(e.get("tool")) for ch in "*?")


def writes_of(perms: Dict, tools: Optional[List[str]]) -> bool:
    """Would the allowlist `tools` (None = every entry) enable a writing tool?
    Connectors are not counted: they are only used through tool-server tools,
    which are classified themselves. Literal unknown built-ins are dropped on
    install, so they do not count either."""
    if perms.get("all_tools") and (tools is None or "*" in tools):
        return True
    picked = [e for e in perms.get("entries", []) if tools is None or e["tool"] in set(tools)]
    return any(e.get("write") and not _dropped(e) for e in picked)


def verified(hub_id: str) -> bool:
    """True if the hub is verified. Only 'bundled' today (signatures: a later PR)."""
    return hub_id == "bundled"


def unverified_writes_allowed() -> bool:
    """True if env HUB_ALLOW_UNVERIFIED_WRITES is in ('1','true','yes','on')."""
    val = os.environ.get("HUB_ALLOW_UNVERIFIED_WRITES", "").lower()
    return val in ("1", "true", "yes", "on")


def gate(hub_id: str, perms: Dict, tools: Optional[List[str]], confirmed_unverified: bool) -> None:
    """Gate access based on verification and write permissions.

    Raises:
        ApiError(422, "hub.confirm_unverified") if not verified and not confirmed_unverified
        ApiError(403, "hub.unverified_writes") if not verified and writes_of(perms, tools)
            and not unverified_writes_allowed()
    """
    is_verified = verified(hub_id)

    # Gate 1: unverified requires confirmation
    if not is_verified and not confirmed_unverified:
        raise ApiError(422, "hub.confirm_unverified", "this item is not verified")

    # Gate 2: unverified writes require env allowlist
    if not is_verified and writes_of(perms, tools) and not unverified_writes_allowed():
        raise ApiError(
            403,
            "hub.unverified_writes",
            "this item writes and is not verified: an administrator must allow "
            "unverified writing items (HUB_ALLOW_UNVERIFIED_WRITES)",
        )
