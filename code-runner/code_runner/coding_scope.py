# SPDX-License-Identifier: MPL-2.0
"""Scope of the Coding MCP to the session's own project (egress proxy side).

The Coding MCP serves every repo of the owner: code graphs, project docs, the coding-session journal (which can hold
secrets) and tickets. A project session should reach its own project only. The runner signs the allowed slugs into the
session token (`scope`); the proxy checks the arguments of each `tools/call`:

* repo tools (`repo` argument): the repo must be in scope;
* project tools (`project` argument): the project must be in scope; an empty one (it would span every project) is
  filled in with the session's project when the scope is a single one, refused otherwise;
* tools that list across projects (`list_repos`) are refused;
* a scope containing `*` (sessions of the host projects, outside the sandbox by design) is not restricted.

Tickets addressed by key (`get_ticket`, `update_ticket`, ...) carry no project argument and are not checked here.

Modes (`CODE_EGRESS_CODING_SCOPE` on the proxy): `off` (default), `audit` (log what would be refused), `enforce`.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Tuple

MODES = ("off", "audit", "enforce")
REPO_TOOLS = frozenset({"query_graph", "explain_node", "path_between", "affected_by", "get_graph_report",
                        "architecture_diagram", "get_project_doc", "save_project_doc"})
PROJECT_TOOLS = frozenset({"log_coding_session", "recall_coding_sessions", "search_coding_sessions",
                           "list_tickets", "create_ticket",
                           "ledger_preflight", "ledger_record", "ledger_search", "ledger_feedback",
                           "ledger_claim", "ledger_release", "ledger_claims"})
SPANNING_TOOLS = frozenset({"list_repos"})
WILDCARD = "*"


def scope_of(claims: Dict[str, Any]) -> Optional[List[str]]:
    """The slugs of the token, None when it carries none."""
    sc = claims.get("scope")
    if isinstance(sc, list) and all(isinstance(x, str) for x in sc):
        return sc
    return None


def check(raw: bytes, scope: Optional[List[str]]) -> Tuple[Optional[bytes], str]:
    """(body to forward, "") when fine — the body is None when unchanged, else the rewritten one — or (None, reason)."""
    if scope is not None and WILDCARD in scope:
        return None, ""
    try:
        doc = json.loads(raw)
    except ValueError:
        return None, ""                 # not JSON-RPC: the MCP guard decides about it
    items = doc if isinstance(doc, list) else [doc]
    slugs = [x for x in (scope or []) if x]
    changed = False
    for it in items:
        if not isinstance(it, dict) or it.get("method") != "tools/call":
            continue
        p = it.get("params")
        if not isinstance(p, dict):
            continue
        tool = p.get("name")
        args = p.get("arguments")
        if tool in SPANNING_TOOLS:
            return None, "this tool lists every project: use your own project's name"
        if tool not in REPO_TOOLS and tool not in PROJECT_TOOLS:
            continue
        if not isinstance(args, dict):
            args = {}
            p["arguments"] = args
        key = "repo" if tool in REPO_TOOLS else "project"
        val = args.get(key)
        if val in (None, "") and key == "project" and len(slugs) == 1:
            args[key] = slugs[0]
            changed = True
        elif not isinstance(val, str) or val not in slugs:
            return None, f"{key} outside this session's project"
    return (json.dumps(doc, separators=(",", ":")).encode() if changed else None), ""
