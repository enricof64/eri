# SPDX-License-Identifier: AGPL-3.0-only
"""A tiny MCP server for the tests, served by uvicorn on 127.0.0.1.

- `POST /mcp`            streamable HTTP, JSON responses (`?sse=1`: SSE responses)
- `POST /secure/mcp`     same, requires `Authorization: Bearer test-secret`
- `GET /legacy` + `POST /legacy/messages?sid=`   legacy HTTP+SSE transport
  (`POST /legacy` answers 405, so `auto` falls back to SSE)
- `POST /expire`         forgets every session (next call gets 404)

Tools: `search_notes` (read-only), `create_note` (write), `big` (long text),
`broken` (isError). `tools/list` is paginated (2 pages).
"""
from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
import uuid
from typing import Any, Dict, List

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

TOOLS = [
    {"name": "search_notes", "description": "Search the notes.",
     "inputSchema": {"type": "object", "properties": {"query": {"type": "string", "description": "words"}},
                     "required": ["query"], "$defs": {"x": {"type": "string"}}, "x-vendor": 1},
     "annotations": {"readOnlyHint": True, "title": "Search notes"}},
    {"name": "create_note", "description": "Create a note.",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
     "annotations": {"readOnlyHint": False, "destructiveHint": False}},
    {"name": "big", "description": "A long answer.", "inputSchema": {"type": "object"},
     "annotations": {"readOnlyHint": True}},
    {"name": "broken", "description": "Always fails.", "inputSchema": {"type": "object"},
     "annotations": {"readOnlyHint": True}},
]


class State:
    def __init__(self) -> None:
        self.sessions: set = set()
        self.inits = 0
        self.calls: List[Dict[str, Any]] = []
        self.headers: List[Dict[str, str]] = []
        self.legacy: Dict[str, asyncio.Queue] = {}
        # status of a request with an unknown session: 404 per the spec, 400
        # like the Python SDK (`POST /expire?status=400`)
        self.gone_status = 404

    def reset(self) -> None:
        self.gone_status = 404
        self.sessions.clear()
        self.inits = 0
        self.calls.clear()
        self.headers.clear()


STATE = State()


def handle(msg: Dict[str, Any]) -> Any:
    method, mid = msg.get("method"), msg.get("id")
    params = msg.get("params") or {}
    if method == "initialize":
        STATE.inits += 1
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": params.get("protocolVersion"), "capabilities": {"tools": {}},
            "serverInfo": {"name": "fake-notes", "version": "1.0"}}}
    if mid is None:
        return None                               # notification
    if method == "tools/list":
        if params.get("cursor") == "p2":
            return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS[2:]}}
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS[:2], "nextCursor": "p2"}}
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        STATE.calls.append({"name": name, "args": args})
        if name == "search_notes":
            text = f"Found 2 notes about {args.get('query')}: groceries, plumber."
        elif name == "create_note":
            text = f"Note created: {args.get('text')}"
        elif name == "big":
            text = "x" * 20000
        else:
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "isError": True, "content": [{"type": "text", "text": "backend down"}]}}
        return {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}]}}
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}}


async def streamable(request: Request) -> Response:
    STATE.headers.append(dict(request.headers))
    if request.url.path.startswith("/secure") and \
            request.headers.get("authorization") != "Bearer test-secret":
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    msg = json.loads(await request.body())
    sid = request.headers.get("mcp-session-id")
    if msg.get("method") != "initialize":
        if sid not in STATE.sessions:
            if STATE.gone_status == 400:
                return JSONResponse({"jsonrpc": "2.0", "id": "server-error", "error": {
                    "code": -32600, "message": "Bad Request: No valid session ID provided"}},
                    status_code=400)
            return JSONResponse({"error": "unknown session"}, status_code=404)
    out = handle(msg)
    headers = {}
    if msg.get("method") == "initialize":
        sid = uuid.uuid4().hex
        STATE.sessions.add(sid)
        headers["Mcp-Session-Id"] = sid
    if out is None:
        return Response(status_code=202, headers=headers)
    if request.query_params.get("sse"):
        async def gen():
            yield b": keep-alive\n\n"
            yield ("event: message\ndata: " + json.dumps({"jsonrpc": "2.0", "method": "notifications/progress",
                                                          "params": {}}) + "\n\n").encode()
            yield ("event: message\ndata: " + json.dumps(out) + "\n\n").encode()
        return StreamingResponse(gen(), media_type="text/event-stream", headers=headers)
    return JSONResponse(out, headers=headers)


async def legacy_get(request: Request) -> Response:
    sid = uuid.uuid4().hex
    q: asyncio.Queue = asyncio.Queue()
    STATE.legacy[sid] = q

    async def gen():
        yield f"event: endpoint\ndata: /legacy/messages?sid={sid}\n\n".encode()
        try:
            while True:
                try:
                    item = await asyncio.wait_for(q.get(), timeout=10)
                except asyncio.TimeoutError:
                    return
                yield ("event: message\ndata: " + json.dumps(item) + "\n\n").encode()
        finally:
            STATE.legacy.pop(sid, None)
    return StreamingResponse(gen(), media_type="text/event-stream")


async def legacy_post_root(request: Request) -> Response:
    return Response(status_code=405)


async def legacy_messages(request: Request) -> Response:
    q = STATE.legacy.get(request.query_params.get("sid") or "")
    if q is None:
        return Response(status_code=404)
    out = handle(json.loads(await request.body()))
    if out is not None:
        await q.put(out)
    return Response(status_code=202)


async def expire(request: Request) -> Response:
    STATE.sessions.clear()
    STATE.gone_status = int(request.query_params.get("status") or 404)
    return Response(status_code=204)


app = Starlette(routes=[
    Route("/mcp", streamable, methods=["POST"]),
    Route("/secure/mcp", streamable, methods=["POST"]),
    Route("/legacy", legacy_get, methods=["GET"]),
    Route("/legacy", legacy_post_root, methods=["POST"]),
    Route("/legacy/messages", legacy_messages, methods=["POST"]),
    Route("/expire", expire, methods=["POST"]),
])


def start() -> str:
    """Start the server in a thread; returns its base URL."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning",
                                           lifespan="off"))
    threading.Thread(target=server.run, daemon=True).start()
    t0 = time.time()
    while not server.started:
        if time.time() - t0 > 10:
            raise RuntimeError("fake MCP server did not start")
        time.sleep(0.02)
    return f"http://127.0.0.1:{port}"
