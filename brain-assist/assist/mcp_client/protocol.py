# SPDX-License-Identifier: AGPL-3.0-only
"""A small MCP client: streamable HTTP, with the legacy HTTP+SSE transport as
fallback. stdio is deliberately NOT supported: it would mean running
arbitrary commands inside this container.

Only what brain-assist needs: `initialize`, `tools/list` (paginated) and
`tools/call`. Server-to-client requests (sampling, elicitation, roots) are not
advertised in our capabilities and are ignored if a server sends them.

Every connection goes through `netguard` (SSRF guard, pinned address, no
redirects) and every response is size-capped (`MCP_MAX_RESPONSE_BYTES`).
Streamable-HTTP sessions (`Mcp-Session-Id`) are reused for a while
(`MCP_SESSION_TTL_S`) so a tool call costs one request, not three; a 404 on a
known session re-initialises once, as the specification asks.
"""
from __future__ import annotations

import asyncio
import itertools
import json
import os
import time
import weakref
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional, Tuple
from urllib.parse import urljoin

import httpx

from .. import __version__
from . import netguard

PROTOCOL_VERSION = "2025-06-18"
SUPPORTED_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
CLIENT_INFO = {"name": "brain-assist", "version": __version__}
TRANSPORTS = ("auto", "streamable_http", "sse")
MAX_TOOL_PAGES = 10

# Tests may inject a transport; production uses a real network client.
TRANSPORT: Optional[httpx.AsyncBaseTransport] = None
_SESSIONS: Dict[str, Dict[str, Any]] = {}
# JSON-RPC ids unique across the process: concurrent calls may share a session.
_IDS = itertools.count(1)


class McpError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class _NotStreamable(McpError):
    pass


class _SessionGone(Exception):
    pass


@dataclass
class Endpoint:
    """Connection data of one server (the auth header already decrypted)."""
    url: str
    headers: Dict[str, str] = field(default_factory=dict)
    transport: str = "auto"
    timeout_s: float = 15.0
    key: str = ""                      # session cache key (server id)


def _max_bytes() -> int:
    try:
        return max(16_384, int(os.getenv("MCP_MAX_RESPONSE_BYTES", "2000000")))
    except ValueError:
        return 2_000_000


def _session_ttl() -> float:
    try:
        return float(os.getenv("MCP_SESSION_TTL_S", "600"))
    except ValueError:
        return 600.0


# One client per event loop (a pooled connection cannot cross loops).
_CLIENTS: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def client() -> httpx.AsyncClient:
    loop = asyncio.get_running_loop()
    c = _CLIENTS.get(loop)
    if c is None or c.is_closed:
        # trust_env=False: no HTTP(S)_PROXY from the environment (a proxy
        # would bypass the pinned address of the SSRF guard).
        c = httpx.AsyncClient(transport=TRANSPORT, trust_env=False, follow_redirects=False,
                              timeout=httpx.Timeout(15.0, connect=5.0))
        _CLIENTS[loop] = c
    return c


def reset(transport: Optional[httpx.AsyncBaseTransport] = None) -> None:
    global TRANSPORT
    TRANSPORT = transport
    _CLIENTS.clear()
    _SESSIONS.clear()


def forget_session(key: str) -> None:
    """Forget the cached session of a server, including the per-user ones
    (`<key>|<user>`, user connectors): B7, they outlived an edit or a delete."""
    _SESSIONS.pop(key, None)
    for k in [k for k in _SESSIONS if k.startswith(key + "|")]:
        _SESSIONS.pop(k, None)


class _Budget:
    def __init__(self) -> None:
        self.left = _max_bytes()

    def take(self, n: int) -> None:
        self.left -= n
        if self.left < 0:
            raise McpError("mcp.too_large", "response larger than MCP_MAX_RESPONSE_BYTES")


async def _send(method: str, target: netguard.Target, headers: Dict[str, str],
                body: Any = None, timeout: float = 15.0) -> httpx.Response:
    url, extra, ext = target.pinned()
    req = client().build_request(method, url, headers={**headers, **extra},
                                 content=None if body is None else json.dumps(body).encode(),
                                 timeout=httpx.Timeout(timeout, connect=min(timeout, 5.0)),
                                 extensions=ext)
    try:
        return await client().send(req, stream=True)
    except httpx.TimeoutException:
        raise McpError("mcp.timeout", "the MCP server did not answer in time")
    except httpx.HTTPError as e:
        raise McpError("mcp.unreachable", type(e).__name__)


async def _read(resp: httpx.Response, budget: _Budget) -> bytes:
    chunks = []
    async for chunk in resp.aiter_bytes():
        budget.take(len(chunk))
        chunks.append(chunk)
    return b"".join(chunks)


async def _sse_events(resp: httpx.Response, budget: _Budget) -> AsyncIterator[Tuple[str, str]]:
    event, data = "message", []
    async for line in resp.aiter_lines():
        budget.take(len(line) + 1)
        if line == "":
            if data:
                yield event, "\n".join(data)
            event, data = "message", []
            continue
        if line.startswith(":"):
            continue
        name, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if name == "event":
            event = value or "message"
        elif name == "data":
            data.append(value)
    if data:
        yield event, "\n".join(data)


def _unwrap(msg: Dict[str, Any]) -> Dict[str, Any]:
    if "error" in msg:
        err = msg.get("error") or {}
        raise McpError("mcp.rpc_error", f"{err.get('code')}: {str(err.get('message') or '')[:300]}")
    res = msg.get("result")
    return res if isinstance(res, dict) else {}


async def _http_error(resp: httpx.Response) -> McpError:
    try:
        text = (await _read(resp, _Budget()))[:300].decode("utf-8", "replace")
    except McpError:
        text = ""
    code = resp.status_code
    if code in (401, 403):
        return McpError(f"mcp.http_{code}", "authentication refused by the MCP server")
    return McpError(f"mcp.http_{code}", text.strip() or resp.reason_phrase)


def _info(res: Dict[str, Any]) -> Dict[str, Any]:
    """serverInfo, plus the broker declaration (SPEC §32) the server may put in
    `capabilities.experimental["second-brain"]`."""
    info = dict(res.get("serverInfo") or {}) if isinstance(res.get("serverInfo"), dict) else {}
    exp = ((res.get("capabilities") or {}).get("experimental") or {}) \
        if isinstance(res.get("capabilities"), dict) else {}
    if isinstance(exp, dict) and isinstance(exp.get("second-brain"), dict):
        info["x-second-brain"] = exp["second-brain"]
    return info


def _version_ok(res: Dict[str, Any]) -> str:
    v = str(res.get("protocolVersion") or "")
    if v not in SUPPORTED_VERSIONS:
        raise McpError("mcp.version", f"unsupported protocol version {v!r}")
    return v


# ── streamable HTTP ─────────────────────────────────────────────────────────

class _Streamable:
    def __init__(self, ep: Endpoint, target: netguard.Target):
        self.ep, self.target = ep, target
        self.sid: Optional[str] = None
        self.version = PROTOCOL_VERSION
        self.initialized = False
        self.info: Dict[str, Any] = {}

    def _headers(self) -> Dict[str, str]:
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
             **self.ep.headers}
        if self.sid:
            h["Mcp-Session-Id"] = self.sid
        if self.initialized:
            h["MCP-Protocol-Version"] = self.version
        return h

    async def rpc(self, method: str, params: Optional[Dict[str, Any]] = None,
                  notify: bool = False) -> Optional[Dict[str, Any]]:
        body: Dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        if not notify:
            body["id"] = next(_IDS)
        resp = await _send("POST", self.target, self._headers(), body, self.ep.timeout_s)
        try:
            if resp.status_code == 404 and self.sid and method != "initialize":
                raise _SessionGone()
            if resp.status_code == 400 and self.sid and method != "initialize":
                # B7: the Python SDK answers an expired session with 400 ("No
                # valid session ID provided"), not 404: re-initialise too
                err = await _http_error(resp)
                if "session" in err.message.lower():
                    raise _SessionGone()
                raise err
            if resp.status_code >= 400:
                err = await _http_error(resp)
                if method == "initialize" and 400 <= resp.status_code < 500 \
                        and resp.status_code not in (401, 403):
                    raise _NotStreamable(err.code, err.message)
                raise err
            if method == "initialize":
                self.sid = resp.headers.get("mcp-session-id") or None
            if notify:
                return None
            budget = _Budget()
            ctype = (resp.headers.get("content-type") or "").lower()
            if "text/event-stream" in ctype:
                async for ev, data in _sse_events(resp, budget):
                    if ev != "message":
                        continue
                    try:
                        msg = json.loads(data)
                    except ValueError:
                        continue
                    if isinstance(msg, dict) and msg.get("id") == body["id"] \
                            and ("result" in msg or "error" in msg):
                        return _unwrap(msg)
                raise McpError("mcp.protocol", "stream ended without a response")
            if resp.status_code == 202:
                raise McpError("mcp.protocol", "no response to a request")
            raw = await _read(resp, budget)
            try:
                msg = json.loads(raw)
            except ValueError:
                raise McpError("mcp.protocol", "response is not JSON")
            if isinstance(msg, list):
                msg = next((m for m in msg if isinstance(m, dict) and m.get("id") == body["id"]), {})
            if not isinstance(msg, dict) or msg.get("id") != body["id"]:
                raise McpError("mcp.protocol", "response does not match the request")
            return _unwrap(msg)
        finally:
            await resp.aclose()

    async def initialize(self) -> None:
        res = await self.rpc("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                            "clientInfo": CLIENT_INFO}) or {}
        self.version = _version_ok(res)
        self.info = _info(res)
        self.initialized = True
        await self.rpc("notifications/initialized", None, notify=True)


async def _streamable(ep: Endpoint, target: netguard.Target) -> _Streamable:
    s = _Streamable(ep, target)
    cached = _SESSIONS.get(ep.key) if ep.key else None
    if cached and time.time() - cached["t"] < _session_ttl() and cached["url"] == ep.url:
        s.sid, s.version, s.info, s.initialized = cached["sid"], cached["version"], cached["info"], True
        return s
    await s.initialize()
    return s


def _remember(ep: Endpoint, s: _Streamable) -> None:
    if ep.key and s.sid:
        _SESSIONS[ep.key] = {"sid": s.sid, "version": s.version, "info": s.info, "t": time.time(),
                             "url": ep.url}


# ── legacy HTTP+SSE (2024-11-05) ────────────────────────────────────────────

class _LegacySse:
    def __init__(self, ep: Endpoint, target: netguard.Target):
        self.ep, self.target = ep, target
        self.resp: Optional[httpx.Response] = None
        self.post: Optional[netguard.Target] = None
        self.pending: Dict[int, asyncio.Future] = {}
        self.reader: Optional[asyncio.Task] = None
        self.info: Dict[str, Any] = {}
        self.version = "2024-11-05"

    async def __aenter__(self) -> "_LegacySse":
        self.resp = await _send("GET", self.target, {"Accept": "text/event-stream", **self.ep.headers},
                                None, self.ep.timeout_s)
        if self.resp.status_code >= 400:
            err = await _http_error(self.resp)
            await self.resp.aclose()
            raise err
        if "text/event-stream" not in (self.resp.headers.get("content-type") or "").lower():
            await self.resp.aclose()
            raise McpError("mcp.protocol", "not an MCP endpoint (neither streamable HTTP nor SSE)")
        self._events = _sse_events(self.resp, _Budget()).__aiter__()
        try:
            endpoint = await asyncio.wait_for(self._endpoint(), self.ep.timeout_s)
        except asyncio.TimeoutError:
            await self.resp.aclose()
            raise McpError("mcp.timeout", "no endpoint event on the SSE stream")
        url = urljoin(self.ep.url, endpoint.strip())
        if not netguard.same_origin(self.target, url):
            await self.resp.aclose()
            raise McpError("mcp.blocked", "the SSE endpoint points to another origin")
        # same origin = same vetted address
        self.post = netguard.Target(url=url, scheme=self.target.scheme, host=self.target.host,
                                    port=self.target.port, ip=self.target.ip)
        self.reader = asyncio.get_running_loop().create_task(self._read())
        return self

    async def _endpoint(self) -> str:
        async for ev, data in self._events:
            if ev == "endpoint":
                return data
        raise McpError("mcp.protocol", "SSE stream closed before the endpoint event")

    async def _read(self) -> None:
        err: Exception = McpError("mcp.protocol", "SSE stream closed")
        try:
            async for ev, data in self._events:
                if ev != "message":
                    continue
                try:
                    msg = json.loads(data)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                fut = self.pending.pop(msg.get("id"), None) if "id" in msg else None
                if fut is not None and not fut.done():
                    fut.set_result(msg)
        except McpError as e:
            err = e
        except Exception as e:  # noqa: BLE001
            err = McpError("mcp.unreachable", type(e).__name__)
        for fut in self.pending.values():
            if not fut.done():
                fut.set_exception(err)
        self.pending.clear()

    async def __aexit__(self, *exc) -> None:
        if self.reader is not None:
            self.reader.cancel()
            try:
                await self.reader
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        if self.resp is not None:
            await self.resp.aclose()

    async def rpc(self, method: str, params: Optional[Dict[str, Any]] = None,
                  notify: bool = False) -> Optional[Dict[str, Any]]:
        assert self.post is not None
        body: Dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        fut = None
        if not notify:
            body["id"] = next(_IDS)
            fut = asyncio.get_running_loop().create_future()
            self.pending[body["id"]] = fut
        resp = await _send("POST", self.post, {"Content-Type": "application/json", **self.ep.headers},
                           body, self.ep.timeout_s)
        try:
            if resp.status_code >= 400:
                raise await _http_error(resp)
            await _read(resp, _Budget())
        finally:
            await resp.aclose()
        if fut is None:
            return None
        try:
            msg = await asyncio.wait_for(fut, self.ep.timeout_s)
        except asyncio.TimeoutError:
            self.pending.pop(body["id"], None)
            raise McpError("mcp.timeout", "the MCP server did not answer in time")
        return _unwrap(msg)

    async def initialize(self) -> None:
        res = await self.rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                            "clientInfo": CLIENT_INFO}) or {}
        self.version = _version_ok(res)
        self.info = _info(res)
        await self.rpc("notifications/initialized", None, notify=True)


# ── operations ──────────────────────────────────────────────────────────────

Op = Callable[[Any], Awaitable[Any]]


async def _run(ep: Endpoint, op: Op) -> Tuple[Any, Dict[str, Any]]:
    if ep.transport not in TRANSPORTS:
        raise McpError("mcp.transport", f"unsupported transport {ep.transport!r}")
    try:
        target = await netguard.vet(ep.url)
    except netguard.BlockedURL as e:
        raise McpError("mcp.blocked", str(e))
    if ep.transport in ("auto", "streamable_http"):
        try:
            for attempt in (1, 2):
                s = await _streamable(ep, target)
                try:
                    out = await op(s)
                except _SessionGone:
                    forget_session(ep.key)
                    if attempt == 2:
                        raise McpError("mcp.protocol", "session refused twice")
                    continue
                _remember(ep, s)
                return out, {"transport": "streamable_http", "protocol_version": s.version,
                             "server_info": s.info}
        except _NotStreamable as e:
            if ep.transport != "auto":
                raise McpError(e.code, e.message)
    async with _LegacySse(ep, target) as s:
        await s.initialize()
        out = await op(s)
        return out, {"transport": "sse", "protocol_version": s.version, "server_info": s.info}


async def _bounded(ep: Endpoint, op: Op) -> Tuple[Any, Dict[str, Any]]:
    try:
        return await asyncio.wait_for(_run(ep, op), timeout=ep.timeout_s * 2 + 5)
    except asyncio.TimeoutError:
        raise McpError("mcp.timeout", "the MCP server did not answer in time")


async def list_tools(ep: Endpoint) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    async def op(s) -> List[Dict[str, Any]]:
        tools: List[Dict[str, Any]] = []
        cursor = None
        for _ in range(MAX_TOOL_PAGES):
            res = await s.rpc("tools/list", {"cursor": cursor} if cursor else {}) or {}
            tools += [t for t in res.get("tools") or [] if isinstance(t, dict) and t.get("name")]
            cursor = res.get("nextCursor")
            if not cursor:
                break
        return tools
    return await _bounded(ep, op)


async def call_tool(ep: Endpoint, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    async def op(s) -> Dict[str, Any]:
        return await s.rpc("tools/call", {"name": name, "arguments": arguments or {}}) or {}
    out, _ = await _bounded(ep, op)
    return out
