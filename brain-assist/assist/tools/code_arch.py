# SPDX-License-Identifier: MPL-2.0
"""code_architecture: draw a project's architecture as a Mermaid diagram.

Draw the architecture of a code project (a repo indexed in the code graph) as a
diagram without guessing: services from docker-compose files, modules from the
code graph, or key files of a folder. Offered only in a work space where the
person may use ERI Code (`offer`), after every other tool, like the ticket
tools (SPEC §59): the personal tool block stays byte-identical.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List

from ..tool_core import ServerTool, ToolContext, clip, register, report
from ..code import graph, work
from ..artifacts import spec, tool as art_tool

NAME = "code_architecture"

DESCRIPTION = (
    "Draw the ARCHITECTURE of a code project (a repo indexed in the code graph) as a diagram, "
    "without guessing: «draw/show the architecture of X», «disegnami l'architettura di X». "
    "level=services (docker-compose services and who calls whom, default), modules (folders of "
    "the code and their imports/calls; with scope=<folder> the modules inside it), files (key "
    "files of scope=<folder>). The diagram is shown to the user as a mermaid artifact; the "
    "result lists the nodes you can open one level deeper (call again with the given level and "
    "scope)."
)

PARAMETERS: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "project": {"type": "string", "description": "project name, slug or repo identifier"},
        "level": {"type": "string", "enum": ["services", "modules", "files"],
                  "description": "services (default), modules, or files"},
        "scope": {"type": "string", "description": "for modules/files: a folder path (optional)"},
    },
    "required": ["project"],
}


def offer(p: Any, allowed_tools: Any) -> List[str]:
    """[NAME] in a work space where the person may use ERI Code, for the chat
    clients (no closed channel profile); [] otherwise."""
    sp = getattr(p, "space", None)
    if sp is None or allowed_tools is not None or not getattr(sp, "code", False):
        return []
    return [NAME]


async def _handle(ctx: ToolContext, args: Dict[str, Any]) -> str:
    """Handle the code_architecture tool request."""

    # Resolve the project
    space = getattr(ctx.principal, "space", None)
    if space is not None:
        # Work space: use work.projects()
        try:
            rows = await work.projects(ctx.principal)
        except Exception:
            report(source="code_graph", results=0, err="space_error")
            return "Could not list projects in your space."

        project_arg = str(args.get("project") or "").strip().lower()
        if not project_arg:
            report(source="code_graph", results=0, err="no_project")
            return "Please specify a project name."

        # Match: exact match first, then unique substring
        exact_matches = [r for r in rows if (r.get("name") or "").lower() == project_arg
                         or (r.get("slug") or "").lower() == project_arg
                         or (r.get("graph_repo") or "").lower() == project_arg
                         or ((r.get("primary") or {}).get("repo") or "").lower() == project_arg]

        if exact_matches:
            matched_row = exact_matches[0]
        else:
            # Try substring match
            substr_matches = [r for r in rows if project_arg in (r.get("name") or "").lower()
                             or project_arg in (r.get("slug") or "").lower()
                             or project_arg in (r.get("graph_repo") or "").lower()
                             or project_arg in ((r.get("primary") or {}).get("repo") or "").lower()]
            if len(substr_matches) == 1:
                matched_row = substr_matches[0]
            elif len(substr_matches) > 1:
                report(source="code_graph", results=0)
                names = ", ".join(r.get("name") or r.get("slug") or "" for r in rows[:20])
                return f"Ambiguous project name. Available: {names}"
            else:
                report(source="code_graph", results=0)
                names = ", ".join(r.get("name") or r.get("slug") or "" for r in rows[:20])
                return f"Project not found. Available: {names}"

        # matched_row is already described by work.projects()
        gid = graph.slug(matched_row["graph_repo"] or (matched_row.get("primary") or {}).get("repo") or "")
        project_name = matched_row.get("name") or matched_row.get("slug") or ""
    else:
        report(source="code_graph", err="not_allowed")
        return "Code architecture is available in a work space where you can use ERI Code."

    # Check if graph is configured
    if not graph.cfg()["url"]:
        report(source="code_graph", err="not_configured")
        return "The code graph is not configured on this server."

    # Validate and process level and scope
    level = str(args.get("level") or "services").strip().lower()
    if level not in ("services", "modules", "files"):
        level = "services"

    scope = str(args.get("scope") or "").strip().strip("/")
    # Reject bad scopes
    if scope and any(part in ("", ".", "..") for part in scope.split("/")):
        report(source="code_graph", err="bad_scope")
        return "Invalid scope path."

    # Call the graph
    try:
        call_args: Dict[str, Any] = {"repo": gid, "level": level, "format": "json"}
        if scope:
            call_args["scope"] = scope
        raw = json.loads(await graph.call("architecture_diagram", call_args, max_chars=graph.JSON_MAX_CHARS))
    except (graph.GraphError, ValueError, json.JSONDecodeError):
        report(source="code_graph", err="unavailable")
        return "The code graph did not answer, try again later."

    # Check if available
    if not isinstance(raw, dict):
        report(source="code_graph", err="unavailable")
        return "The code graph did not answer, try again later."
    if not raw.get("available"):
        reason = raw.get("reason", "unknown")
        report(source="code_graph", results=0, err=str(reason))
        if reason == "no_compose":
            return "No docker-compose files found. Try level=modules for code structure instead."
        elif reason == "no_graph":
            return "The repository has no code graph yet (it is built every night)."
        elif reason == "empty_scope":
            return "Nothing in that folder."
        else:
            return f"The code graph could not analyze this project ({reason})."

    # Success: create artifact if in a conversation
    conv = ctx.conversation or {}
    cid, owner = conv.get("id"), conv.get("owner")

    title = f"Architettura · {project_name} · {level}"
    if scope:
        title += f" · {scope}"
    # Clip to 120 chars (spec limit)
    title = title[:120]

    mermaid_content = raw.get("mermaid", "")
    stats = raw.get("stats", {})
    details = raw.get("details", {})

    result_lines = []

    if cid and owner:
        # Create artifact
        try:
            validated = spec.validate("mermaid", mermaid_content, None)
            result_lines.append(await art_tool._store_new(ctx, cid, owner, "mermaid", title, validated, None))
        except spec.ArtifactInvalid as e:
            report(source="code_graph", err="artifact_invalid")
            return f"Could not create diagram: {e}"
    else:
        # No conversation: return mermaid in a fenced block
        result_lines.append("```mermaid")
        result_lines.append(clip(mermaid_content, 2000))
        result_lines.append("```")

    # List drill-down nodes (up to 15)
    drillable = [details.get(nid, {}) for nid in details
                 if details[nid].get("drill")]
    if drillable:
        result_lines.append("\nOpenable nodes:")
        for item in drillable[:15]:
            drill = item.get("drill", {})
            drill_level = drill.get("level", "")
            drill_scope = drill.get("scope", "")
            label = item.get("label", "?")
            if drill_scope:
                result_lines.append(f"  - {label}: level={drill_level} scope={drill_scope}")
            else:
                result_lines.append(f"  - {label}: level={drill_level}")

    # Note if diagram is from code graph fallback
    if raw.get("fallback") == "code_graph":
        result_lines.append("\n(No docker-compose files found; diagram shows the code modules instead.)")

    # Note if truncated
    if stats.get("truncated"):
        result_lines.append(f"\n(diagram truncated: {stats.get('nodes', 0)} of {stats.get('total_nodes', 0)} nodes)")

    report(source="code_graph", results=stats.get("nodes", 1))
    return "\n".join(result_lines)


register(ServerTool(
    name=NAME,
    description=DESCRIPTION,
    parameters=PARAMETERS,
    handler=_handle,
    timeout_s=30,
    source="code_graph",
    ability="code architecture diagrams",
    idempotency="natural"))
