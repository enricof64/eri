# SPDX-License-Identifier: AGPL-3.0-only
"""A fake Wealthfolio 3.13 native MCP server for the tests (SPEC §878), on 127.0.0.1.

What it copies from the real one (verified 2026-12-11 on a throwaway 3.13.1): `POST /mcp` streamable HTTP with
SSE replies and an `Mcp-Session-Id`, a Bearer personal access token whose SCOPES decide which tools `tools/list`
shows, a refusal «Scope denied: tool 'x' requires <scope>» (`isError: true`) when a hidden tool is called anyway,
a `Host` allowlist (403 «Host header is not allowed»), `prepare_*`/`record_*` previews that declare
`readOnlyHint: true` and change nothing, `commit_*` tools that do. The tool list is the verified catalogue
(`integrations/wealthfolio/mcp/catalog.json`: names, scopes, annotations); the data is invented.

Tokens: `wf-read-token` (the eight read scopes), `wf-advisor-token` (read + drafts and suggestions) and
`wf-full-token` (every scope). `STATE.committed` lists what a commit would have written.
"""
from __future__ import annotations

import json
import socket
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

CATALOG = json.loads((Path(__file__).resolve().parents[2] / "integrations" / "wealthfolio" / "mcp"
                      / "catalog.json").read_text(encoding="utf-8"))
READ_SCOPES = ["accounts:read", "holdings:read", "performance:read", "activities:read",
               "financial-planning:read", "health:read", "classification:read", "spending:read"]
ADVISOR_SCOPES = READ_SCOPES + ["activities:draft", "classification:suggest"]
ALL_SCOPES = CATALOG["scopes"]
TOKENS = {"wf-read-token": READ_SCOPES, "wf-advisor-token": ADVISOR_SCOPES, "wf-full-token": ALL_SCOPES}
ALLOWED_HOSTS: Optional[List[str]] = None            # None: any host; else exact `Host` values

# Invented portfolio: one account, one fund, one deposit.
ACCOUNTS = {"accounts": [{"id": "acc-1", "name": "Test Brokerage", "accountType": "SECURITIES", "currency": "EUR",
                          "isActive": True, "isArchived": False, "trackingMode": "TRANSACTIONS"}], "count": 1}
READS: Dict[str, Any] = {
    "get_accounts": ACCOUNTS,
    "get_net_worth": {"valueStatus": "complete", "currency": "EUR", "totalAssets": 1000.0,
                      "totalLiabilities": 0.0, "netWorth": 1000.0, "assets": [], "liabilities": []},
    "get_holdings": {"holdings": [{"symbol": "TESTETF", "quantity": 10.0, "marketValue": 1000.0}],
                     "totalValue": 1000.0, "currency": "EUR"},
    "get_health_status": {"overallSeverity": "INFO", "issues": [], "isStale": False},
}


class State:
    def __init__(self) -> None:
        self.sessions: Dict[str, str] = {}
        self.calls: List[Dict[str, Any]] = []
        self.committed: List[Dict[str, Any]] = []
        self.hosts: List[str] = []

    def reset(self) -> None:
        self.sessions.clear()
        self.calls.clear()
        self.committed.clear()
        self.hosts.clear()


STATE = State()


def _schema(tool: Dict[str, Any]) -> Dict[str, Any]:
    return {"type": "object", "properties": {k: {"type": "string"} for k in tool["required"]},
            "required": list(tool["required"])}


def tools_for(scopes: List[str]) -> List[Dict[str, Any]]:
    """What `tools/list` shows a token: the tools whose every scope the token has."""
    out = []
    for t in CATALOG["tools"]:
        if not set(t["scopes"]) <= set(scopes):
            continue
        ann: Dict[str, Any] = {"title": t["tool"].replace("_", " ").capitalize(), "readOnlyHint": t["readOnlyHint"]}
        if not t["readOnlyHint"]:
            ann["destructiveHint"] = t["destructiveHint"]
        out.append({"name": t["tool"], "title": ann["title"], "description": f"Fake {t['tool']} (invented data).",
                    "inputSchema": _schema(t), "annotations": ann})
    return out


def _result(mid: Any, payload: Any, error: bool = False) -> Dict[str, Any]:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    res: Dict[str, Any] = {"content": [{"type": "text", "text": text}], "isError": error}
    if not error and not isinstance(payload, str):
        res["structuredContent"] = payload
    return {"jsonrpc": "2.0", "id": mid, "result": res}


def handle(msg: Dict[str, Any], scopes: List[str]) -> Optional[Dict[str, Any]]:
    method, mid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": "2025-03-26", "capabilities": {"tools": {}},
            "serverInfo": {"name": "wealthfolio", "version": "3.13.1"},
            "instructions": "Read and write access to the user's Wealthfolio portfolio (fake)."}}
    if mid is None:
        return None
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": tools_for(scopes)}}
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        STATE.calls.append({"name": name, "args": args})
        meta = next((t for t in CATALOG["tools"] if t["tool"] == name), None)
        if meta is None:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "unknown tool"}}
        missing = [s for s in meta["scopes"] if s not in scopes]
        if missing:
            return _result(mid, f"Scope denied: tool '{name}' requires {missing[0]}", error=True)
        if meta["kind"] == "write":
            STATE.committed.append({"name": name, "args": args})
            return _result(mid, {"committed": True, "message": f"{name} done (fake)"})
        if meta["kind"] == "preview":
            return _result(mid, {"ready": True, "changes": [], "warnings": [], "errors": []})
        return _result(mid, READS.get(name, {"ok": True}))
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}}


async def mcp(request: Request) -> Response:
    host = request.headers.get("host", "")
    STATE.hosts.append(host)
    if ALLOWED_HOSTS is not None and host not in ALLOWED_HOSTS:
        return Response("Forbidden: Host header is not allowed", status_code=403)
    auth = request.headers.get("authorization", "")
    token = auth[7:] if auth.startswith("Bearer ") else ""
    if token not in TOKENS:
        return JSONResponse({"error": "invalid or revoked token"}, status_code=401)
    msg = json.loads(await request.body())
    sid = request.headers.get("mcp-session-id")
    headers: Dict[str, str] = {}
    if msg.get("method") == "initialize":
        sid = uuid.uuid4().hex
        STATE.sessions[sid] = token
        headers["Mcp-Session-Id"] = sid
    elif STATE.sessions.get(sid or "") != token:
        return JSONResponse({"error": "unknown session"}, status_code=404)
    out = handle(msg, TOKENS[token])
    if out is None:
        return Response(status_code=202, headers=headers)
    body = "event: message\ndata: " + json.dumps(out) + "\n\n"       # like the real server: always SSE
    return Response(body, media_type="text/event-stream", headers=headers)


app = Starlette(routes=[Route("/mcp", mcp, methods=["POST"])])


def start() -> str:
    """Start the server in a thread; returns its base URL."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off"))
    threading.Thread(target=server.run, daemon=True).start()
    t0 = time.time()
    while not server.started:
        if time.time() - t0 > 10:
            raise RuntimeError("fake Wealthfolio MCP server did not start")
        time.sleep(0.02)
    return f"http://127.0.0.1:{port}"
