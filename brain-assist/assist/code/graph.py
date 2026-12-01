# SPDX-License-Identifier: AGPL-3.0-only
"""The Second Brain code graph from brain-assist (SPEC §28.3/§28.5).

One client for every brain-assist use of the eri-coding MCP (graphify
graphs + coding-session journal): the project catalog (which repos have a
graph, nodes/edges), the session-start context (memory.py) and ERI Chat's
`code_grafo` tool. Read-only tools only (`READ_TOOLS`).

Configuration: `CODE_GRAPH_MCP_URL` (falls back to `CODE_MEMORY_MCP_URL`,
the P3 name) and `CODE_GRAPH_MCP_TOKEN_FILE` (falls back to
`CODE_MEMORY_MCP_TOKEN_FILE`): a Second Brain MCP token (dashboard → Sistema →
token MCP). Optional `CODE_GRAPHS_DIR`: the graphify output folder mounted
read-only (`index.json` + `<repo>.json`), which gives the graph's update time
and avoids one MCP call for the catalog.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any, Dict, Optional, Tuple

log = logging.getLogger("brain-assist.code.graph")

READ_TOOLS = ("list_repos", "query_graph", "explain_node", "affected_by", "path_between",
              "get_graph_report", "recall_coding_sessions", "search_coding_sessions", "get_project_doc",
              "architecture_diagram")
REPO_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
_LIST_RX = re.compile(r"^\s*(\S+)\s+(\d+)n\s*/\s*(\d+)e(?:\s+\[([^\]]*)\])?\s*$")
_CACHE: Dict[str, Tuple[float, Any]] = {}


class GraphError(RuntimeError):
    pass


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def cfg() -> Dict[str, Any]:
    e = os.environ
    return {"url": (e.get("CODE_GRAPH_MCP_URL") or e.get("CODE_MEMORY_MCP_URL") or "").strip(),
            "token": (_read(e.get("CODE_GRAPH_MCP_TOKEN_FILE", "")) or _read(e.get("CODE_MEMORY_MCP_TOKEN_FILE", ""))
                      or e.get("CODE_MEMORY_MCP_TOKEN", "")),
            "timeout": float(e.get("CODE_GRAPH_TIMEOUT_S", "20") or 20),
            "dir": e.get("CODE_GRAPHS_DIR", "").strip(),
            "ttl": float(e.get("CODE_CATALOG_TTL_S", "300") or 300)}


def configured() -> bool:
    c = cfg()
    return bool(c["url"] or c["dir"])


def slug(name: str) -> str:
    """Folder / repo name -> graph id (graphify ids are lowercase names)."""
    return re.sub(r"[^a-z0-9._-]+", "-", (name or "").lower()).strip("-")[:100]


#: A JSON answer (``format: json``) is parsed, not shown to a model: the
#: model-sized MCP_RESULT_MAX_CHARS cap (4000) would cut it mid-document.
JSON_MAX_CHARS = 2_000_000


async def call(tool: str, args: Dict[str, Any], timeout: Optional[float] = None,
               max_chars: Optional[int] = None) -> str:
    """Text answer of a read-only eri-coding MCP tool; GraphError otherwise.
    `max_chars`: the length cap of the answer (default: the model-sized one)."""
    if tool not in READ_TOOLS:
        raise GraphError(f"tool {tool!r} is not a read-only graph tool")
    c = cfg()
    if not c["url"]:
        raise GraphError("code graph not configured (CODE_GRAPH_MCP_URL)")
    from ..mcp_client import protocol
    from ..mcp_client.registry import format_result
    ep = protocol.Endpoint(url=c["url"], headers={"Authorization": f"Bearer {c['token']}"} if c["token"] else {},
                           transport="auto", timeout_s=timeout or c["timeout"], key="eri-code-graph")
    try:
        res = await protocol.call_tool(ep, tool, args)
    except Exception as e:  # noqa: BLE001
        raise GraphError(f"code graph unreachable ({type(e).__name__})")
    text, is_err = format_result(res, max_chars)
    if is_err:
        raise GraphError((text or "graph tool error")[:300])
    return text or ""


def parse_list(text: str) -> Dict[str, Dict[str, Any]]:
    """`list_repos` text ("  id   1384n /  2954e  [repo]") -> {id: {nodes, edges}}."""
    out: Dict[str, Dict[str, Any]] = {}
    for line in (text or "").splitlines():
        m = _LIST_RX.match(line)
        if m:
            out[m.group(1).lower()] = {"nodes": int(m.group(2)), "edges": int(m.group(3)), "updated": None}
    return out


def _from_dir(d: str) -> Dict[str, Dict[str, Any]]:
    with open(os.path.join(d, "index.json"), encoding="utf-8") as f:
        rows = json.load(f)
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows if isinstance(rows, list) else []:
        rid = str(r.get("id") or "").lower()
        if not rid or not r.get("has_graph"):
            continue
        try:
            updated: Optional[float] = os.path.getmtime(os.path.join(d, f"{rid}.json"))
        except OSError:
            updated = None
        out[rid] = {"nodes": r.get("nodes"), "edges": r.get("edges"), "updated": updated}
    return out


async def indexed(refresh: bool = False) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """({graph id: {nodes, edges, updated}}, source status). Cached CODE_CATALOG_TTL_S."""
    c = cfg()
    hit = _CACHE.get("graphs")
    if hit and not refresh and time.time() - hit[0] < c["ttl"]:
        return hit[1]
    status: Dict[str, Any] = {"ok": False, "configured": bool(c["url"] or c["dir"])}
    data: Dict[str, Dict[str, Any]] = {}
    if c["dir"]:
        try:
            data = _from_dir(c["dir"])
            status.update(ok=True, via="dir")
        except (OSError, ValueError) as e:
            status["error"] = f"index.json unreadable ({type(e).__name__})"
    if not status["ok"] and c["url"]:
        try:
            data = parse_list(await call("list_repos", {}))
            status.update(ok=True, via="mcp")
            status.pop("error", None)
        except GraphError as e:
            status["error"] = str(e)
    status["count"] = len(data)
    out = (data, status)
    if status["ok"]:
        _CACHE["graphs"] = (time.time(), out)
    return out


def reset() -> None:
    _CACHE.clear()


async def report_head(repo: str, chars: int = 1200, timeout: Optional[float] = None) -> str:
    """The beginning of GRAPH_REPORT.md (summary, central nodes) for the
    session-start context. '' when there is none."""
    if not REPO_RX.match(repo or ""):
        return ""
    text = await call("get_graph_report", {"repo": repo}, timeout=timeout)
    if not text.strip() or text.lower().startswith(("no graph_report", "no graph")):
        return ""
    text = text.strip()
    return text if len(text) <= chars else text[:chars].rsplit("\n", 1)[0].rstrip() + "\n…"
