# SPDX-License-Identifier: MPL-2.0
"""Code graph and coding journal for the sandbox (SPEC §28.4).

The sandbox has no network except the LLM egress, so its `graph_*` and
`coding_sessions` tools (registered by `apps/eri-cli/core/src/runner/gate.ts`) travel back to
the runner over the RPC extension-UI sub-protocol (`ctx.ui.input("eri.graph",
<json>)`, like the `eri.host` tools of §27) and the RUNNER calls the
eri-coding MCP (`CODE_GRAPH_MCP_URL`, bearer from `CODE_GRAPH_MCP_TOKEN_FILE`:
a Second Brain MCP token, never an environment variable, never inside the
sandbox). Everything here is READ-ONLY: the graph and the journal are the
owner's own data, the only tools reachable are the ones in `OPS`, and the
answer is clipped. No phone approval: nothing changes anywhere.

A minimal MCP streamable-HTTP client (initialize → notifications/initialized →
tools/call, JSON or SSE answers); the session id is cached for a few minutes.
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Dict, Optional, Tuple

import httpx

from .config import Settings, settings

log = logging.getLogger("code-runner.graph")

PROTOCOL_VERSION = "2025-03-26"
REPO_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
# op -> (MCP tool, required args)
OPS: Dict[str, Tuple[str, Tuple[str, ...]]] = {
    "query": ("query_graph", ("question",)),
    "explain": ("explain_node", ("node",)),
    "affected": ("affected_by", ("node",)),
    "path": ("path_between", ("node_a", "node_b")),
    "report": ("get_graph_report", ()),
    "sessions": ("recall_coding_sessions", ()),
    "search_sessions": ("search_coding_sessions", ("query",)),
    "repos": ("list_repos", ()),
    # ticket #10: «draw the architecture of X», Mermaid made without any LLM
    "architecture": ("architecture_diagram", ()),
    # offline programming docs (Kiwix), only when eri-coding-mcp has KIWIX_URL
    "docs_search": ("search_offline_docs", ("query",)),
    "docs_read": ("read_offline_doc", ("path",)),
    # SPEC 781: the local index's own open (ids returned by docs_search); docs_read stays for Kiwix paths
    "docs_open": ("docs_open", ("id",)),
}
ARCH_LEVELS = ("services", "modules", "files")
_SCOPE_RX = re.compile(r"^[A-Za-z0-9_@+-][A-Za-z0-9_.@+-]*(/[A-Za-z0-9_@+-][A-Za-z0-9_.@+-]*)*$")
_SESSION: Dict[str, Any] = {"id": None, "at": 0.0, "url": ""}
SESSION_TTL_S = 300.0


class GraphError(RuntimeError):
    pass


def configured(s: Optional[Settings] = None) -> bool:
    s = s or settings()
    return bool(s.graph_mcp_url)


def _clip(text: str, n: int) -> str:
    text = str(text or "")
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def repo_slug(name: str) -> str:
    """Folder / repo name -> the graph id (graphify ids are lowercase names)."""
    return re.sub(r"[^a-z0-9._-]+", "-", (name or "").lower()).strip("-")[:100]


def build_call(req: Dict[str, Any], default_repo: str, owner: str) -> Tuple[str, Dict[str, Any]]:
    """(MCP tool, arguments) for a sandbox request; GraphError when invalid."""
    op = str(req.get("op") or "")
    if op == "sessions" and str(req.get("query") or "").strip():
        op = "search_sessions"
    if op not in OPS:
        raise GraphError(f"unknown graph operation {op!r}")
    tool, needed = OPS[op]
    repo = str(req.get("repo") or default_repo or "").strip()
    if op not in ("repos", "search_sessions", "docs_search", "docs_read", "docs_open") and not repo:
        raise GraphError("no repository: pass `repo` (see graph_repos)")
    if repo and not REPO_RX.match(repo):
        raise GraphError("invalid repository name")
    for k in needed:
        v = req.get(k)
        if not isinstance(v, str) or not v.strip():
            raise GraphError(f"missing `{k}`")
    def s(k: str, n: int = 400) -> str:
        return _clip(str(req.get(k) or "").strip(), n)
    if op == "query":
        try:
            budget = int(req.get("budget") or 1500)
        except (TypeError, ValueError):
            budget = 1500
        return tool, {"repo": repo, "question": s("question"), "budget": max(200, min(budget, 4000))}
    if op == "explain":
        return tool, {"repo": repo, "node": s("node", 200)}
    if op == "affected":
        try:
            depth = int(req.get("depth") or 2)
        except (TypeError, ValueError):
            depth = 2
        return tool, {"repo": repo, "node": s("node", 200), "depth": max(1, min(depth, 4))}
    if op == "path":
        return tool, {"repo": repo, "node_a": s("node_a", 200), "node_b": s("node_b", 200)}
    if op == "report":
        return tool, {"repo": repo}
    if op == "architecture":
        level = str(req.get("level") or "services").strip()
        if level not in ARCH_LEVELS:
            raise GraphError(f"level must be one of {', '.join(ARCH_LEVELS)}")
        scope = str(req.get("scope") or "").strip().strip("/")
        if scope and (len(scope) > 300 or not _SCOPE_RX.match(scope)
                      or any(p in (".", "..") for p in scope.split("/"))):
            raise GraphError("scope must be a folder of the repository, like 'services/api'")
        args = {"repo": repo, "level": level, "format": "mermaid"}
        if scope and level != "services":
            args["scope"] = scope
        return tool, args
    if op == "sessions":
        return tool, {"project": repo, "user_id": owner, "limit": 5}
    if op == "search_sessions":
        args: Dict[str, Any] = {"query": s("query", 300), "user_id": owner, "limit": 5}
        if repo:
            args["project"] = repo
        return tool, args
    if op == "docs_search":
        try:
            limit = int(req.get("limit") if req.get("limit") is not None else 3)
        except (TypeError, ValueError):
            limit = 3
        args = {"query": s("query", 300), "limit": max(1, min(limit, 4))}   # SPEC 781.3: at most 4 results
        source = s("source", 100)
        if source:
            args["source"] = source
        for extra in ("lang", "kind"):      # SPEC 781: optional, ignored by an older eri-coding MCP
            v = s(extra, 30)
            if v:
                args[extra] = v
        return tool, args
    if op == "docs_open":
        try:
            max_chars = int(req.get("max_chars") if req.get("max_chars") is not None else 2000)
        except (TypeError, ValueError):
            max_chars = 2000
        args = {"id": s("id", 300), "max_chars": max(500, min(max_chars, 4000))}
        part = s("part", 20)
        if part:
            args["part"] = part
        return tool, args
    if op == "docs_read":
        path = s("path", 500)
        if ".." in path.split("/"):
            raise GraphError("invalid docs path")
        try:
            max_chars = int(req.get("max_chars") if req.get("max_chars") is not None else 8000)
        except (TypeError, ValueError):
            max_chars = 8000
        return tool, {"path": path, "max_chars": max(500, min(max_chars, 12000))}
    return tool, {}


def _headers(s: Settings, sid: Optional[str] = None) -> Dict[str, str]:
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if s.graph_mcp_token:
        h["Authorization"] = f"Bearer {s.graph_mcp_token}"
    if sid:
        h["Mcp-Session-Id"] = sid
    return h


def _parse(resp: httpx.Response, rid: int) -> Dict[str, Any]:
    ctype = (resp.headers.get("content-type") or "").lower()
    if "text/event-stream" in ctype:
        for line in resp.text.splitlines():
            if not line.startswith("data:"):
                continue
            try:
                msg = json.loads(line[5:].strip())
            except ValueError:
                continue
            if isinstance(msg, dict) and msg.get("id") == rid:
                return msg
        raise GraphError("no answer in the MCP event stream")
    try:
        msg = resp.json()
    except ValueError:
        raise GraphError("unreadable MCP answer")
    if isinstance(msg, list):
        msg = next((m for m in msg if isinstance(m, dict) and m.get("id") == rid), {})
    return msg if isinstance(msg, dict) else {}


async def _rpc(c: httpx.AsyncClient, s: Settings, method: str, params: Dict[str, Any], rid: Optional[int],
               sid: Optional[str], extra: Optional[Dict[str, str]] = None) -> Tuple[Dict[str, Any], Optional[str]]:
    body: Dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params}
    if rid is not None:
        body["id"] = rid
    r = await c.post(s.graph_mcp_url, json=body, headers={**_headers(s, sid), **(extra or {})})
    if r.status_code in (401, 403):
        raise GraphError("the code graph refused the runner's token (CODE_GRAPH_MCP_TOKEN_FILE)")
    if r.status_code == 404 and sid:
        raise GraphError("session expired")
    if r.status_code >= 400:
        raise GraphError(f"code graph HTTP {r.status_code}")
    new_sid = r.headers.get("mcp-session-id") or sid
    if rid is None:
        return {}, new_sid
    msg = _parse(r, rid)
    if msg.get("error"):
        raise GraphError(_clip((msg["error"] or {}).get("message") or "MCP error", 200))
    return msg.get("result") or {}, new_sid


async def _session(c: httpx.AsyncClient, s: Settings) -> Optional[str]:
    if _SESSION["id"] and _SESSION["url"] == s.graph_mcp_url and time.time() - _SESSION["at"] < SESSION_TTL_S:
        return _SESSION["id"]
    _, sid = await _rpc(c, s, "initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                             "clientInfo": {"name": "eri-code-runner", "version": "1"}}, 1, None)
    await _rpc(c, s, "notifications/initialized", {}, None, sid)
    _SESSION.update(id=sid, at=time.time(), url=s.graph_mcp_url)
    return sid


def _text(result: Dict[str, Any]) -> Tuple[str, bool]:
    parts = [str(x.get("text") or "") for x in result.get("content") or [] if isinstance(x, dict)]
    return "\n".join(p for p in parts if p).strip(), bool(result.get("isError"))


async def call_tool(tool: str, args: Dict[str, Any], s: Optional[Settings] = None,
                    transport: Optional[httpx.AsyncBaseTransport] = None,
                    session_id: Optional[str] = None, turn_id: Optional[str] = None) -> str:
    s = s or settings()
    if not s.graph_mcp_url:
        raise GraphError("the code graph is not configured on this server (CODE_GRAPH_MCP_URL)")
    kw: Dict[str, Any] = {"timeout": s.graph_timeout_s, "follow_redirects": False}
    if transport is not None:
        kw["transport"] = transport
    async with httpx.AsyncClient(**kw) as c:
        for attempt in (1, 2):
            try:
                sid = await _session(c, s)
                # the MCP session is shared by every sandbox (cached 5 min): the docs budget (SPEC 781.3) needs
                # the ERI Code session and the turn, or two sessions would spend one budget
                extra = {k: v for k, v in (("X-Eri-Session", session_id), ("X-Eri-Turn", turn_id)) if v}
                res, _ = await _rpc(c, s, "tools/call", {"name": tool, "arguments": args}, 2, sid, extra)
                break
            except GraphError as e:
                _SESSION.update(id=None, at=0.0)
                if attempt == 2 or str(e) != "session expired":
                    raise
            except httpx.HTTPError as e:
                _SESSION.update(id=None, at=0.0)
                raise GraphError(f"code graph unreachable ({type(e).__name__})")
    text, is_err = _text(res)
    if is_err:
        raise GraphError(_clip(text or "tool error", 300))
    return text


async def execute(req: Dict[str, Any], default_repo: str, owner: str, s: Optional[Settings] = None,
                  transport: Optional[httpx.AsyncBaseTransport] = None,
                  session_id: Optional[str] = None, turn_id: Optional[str] = None) -> Dict[str, Any]:
    """The sandbox's answer: {ok, output} or {ok: false, error}. Never raises."""
    s = s or settings()
    op = str(req.get("op") or "")
    try:
        tool, args = build_call(req, default_repo, owner)
        out = await call_tool(tool, args, s, transport, session_id, turn_id)
    except GraphError as e:
        err_text = str(e).lower()
        # Check if the error is about unknown tool for docs_search/docs_read
        if op in ("docs_search", "docs_read", "docs_open"):
            tool_name = {"docs_search": "search_offline_docs", "docs_read": "read_offline_doc", "docs_open": "docs_open"}[op]
            if tool_name in err_text or "unknown tool" in err_text:
                return {"ok": False, "error": "offline docs are not enabled on this server (DOCS_INDEX_URL or KIWIX_URL on eri-coding-mcp)"}
        return {"ok": False, "error": str(e)}
    except Exception as e:  # noqa: BLE001 - the agent gets a message, the run goes on
        log.warning("graph tool failed: %s", type(e).__name__)
        return {"ok": False, "error": f"code graph error ({type(e).__name__})"}
    return {"ok": True, "output": _clip(out or "(no result)", s.graph_chars)}
