# SPDX-License-Identifier: MPL-2.0
"""Small client of Wealthfolio's native MCP server (SPEC §879; verified on 3.13.1, 2026-12-11).

`POST <base>/mcp`: streamable HTTP, replies as SSE (`data: {json}`) or plain JSON, one `Mcp-Session-Id` per client,
`initialize` then `notifications/initialized` then `tools/call`. Authenticated with a personal access token read from a
FILE (`FINANCE_WF_MCP_TOKEN_FILE`): its value is never logged, never put in an error and never leaves the
`Authorization` header.

A tool that refuses answers `isError: true` with a text message (`McpToolError`); some tools say no WITHOUT `isError`
(`committed: false`, a non-empty `errors`, a `duplicate_skipped` row): the callers in `wealthfolio.py` check those payloads.
A token the server rejects or whose scopes do not cover the tool is `McpAuthError`: nothing was executed, so the caller
may fall back to REST. One token is one person's portfolio: `native_url()` hands the endpoint out only for the Wealthfolio
the operator bound the token to (`FINANCE_WF_MCP_URL`, default `WEALTHFOLIO_URL`), never for another caller's instance.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from . import wfswitch

PROTOCOL = "2025-03-26"
TOKEN_ENV = "FINANCE_WF_MCP_TOKEN_FILE"
URL_ENV = "FINANCE_WF_MCP_URL"

log = logging.getLogger("finance-agent")
_WARNED: Dict[str, bool] = {}


class McpError(Exception):
    """Transport or protocol failure (never carries a credential)."""


class McpAuthError(McpError):
    """The server refused the token or its scopes: nothing was executed (safe to fall back to REST)."""


class McpToolError(McpError):
    """The tool ran and said no (`isError: true`): the message is Wealthfolio's own."""


def token_status() -> str:
    """`off` (variable unset), `on` (file readable and not empty), `unreadable` (set, but missing, unreadable or empty)."""
    path = os.environ.get("FINANCE_WF_MCP_TOKEN_FILE", "").strip()
    if not path:
        return "off"
    try:
        ok = bool(Path(path).expanduser().read_text(encoding="utf-8").strip())
    except OSError:
        ok = False
    if not ok and not _WARNED.get("token"):
        _WARNED["token"] = True
        log.warning("%s is set but the file is missing, unreadable or empty: native MCP is OFF, REST is used", TOKEN_ENV)
    return "on" if ok else "unreadable"


def token_from_env() -> str:
    """The token in the file `FINANCE_WF_MCP_TOKEN_FILE`; empty when it is off or unreadable (see `token_status`)."""
    if token_status() != "on":
        return ""
    return Path(os.environ["FINANCE_WF_MCP_TOKEN_FILE"].strip()).expanduser().read_text(encoding="utf-8").strip()


def _base(url: str) -> str:
    u = (url or "").strip().rstrip("/")
    if u.lower().endswith("/mcp"):
        u = u[:-4].rstrip("/")
    return u.lower()


def bound_base() -> str:
    """The Wealthfolio the token belongs to: `FINANCE_WF_MCP_URL`, else `WEALTHFOLIO_URL`; empty when neither is set."""
    return _base(os.environ.get("FINANCE_WF_MCP_URL", "") or os.environ.get("WEALTHFOLIO_URL", ""))


def native_url(caller_base: str) -> str:
    """The MCP endpoint to use for a caller whose Wealthfolio is `caller_base`, or "" (use REST). Native only when the token
    is readable AND the caller's instance is the one the token was bound to: another person's Wealthfolio never gets it."""
    if not wfswitch.enabled():                  # FINANCE_WEALTHFOLIO_ENABLED=0: nothing is written to the wrapper, native or REST
        return ""
    bound = bound_base()
    if not bound or _base(caller_base) != bound or token_status() != "on":
        return ""
    return os.environ.get("FINANCE_WF_MCP_URL", "").strip() or (caller_base.rstrip("/") + "/mcp")


def payload_of(result: Dict[str, Any]) -> Any:
    """`structuredContent` when present, else the first text block parsed as JSON, else the text itself."""
    if result.get("structuredContent") is not None:
        return result["structuredContent"]
    for block in result.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text":
            txt = str(block.get("text") or "")
            try:
                return json.loads(txt)
            except ValueError:
                return txt
    return None


def _message(text: str, want: Any) -> Optional[Dict[str, Any]]:
    """The JSON-RPC reply with id `want` from an SSE (or plain JSON) body."""
    found: List[Dict[str, Any]] = []
    for line in text.splitlines():
        if line.startswith("data:") and line[5:].strip():
            try:
                msg = json.loads(line[5:])
            except ValueError:
                continue
            if isinstance(msg, dict):
                found.append(msg)
    if not found:
        try:
            msg = json.loads(text)
        except ValueError:
            return None
        found = [msg] if isinstance(msg, dict) else []
    for msg in found:
        if msg.get("id") == want:
            return msg
    return found[-1] if found else None


class WfMcp:
    """One session against one Wealthfolio. Built per request; `aclose()` when done."""

    def __init__(self, url: str, token: str, transport: Optional[httpx.AsyncBaseTransport] = None, timeout: float = 45.0,
                 host: str = ""):
        self.url = url.rstrip("/") + ("" if url.rstrip("/").endswith("/mcp") else "/mcp")
        self._token = token
        self._host = host
        self._sid = ""
        self._n = 0
        self._http = httpx.AsyncClient(timeout=timeout, transport=transport, follow_redirects=False)

    async def aclose(self) -> None:
        await self._http.aclose()

    def _headers(self) -> Dict[str, str]:
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
             "Authorization": "Bearer " + self._token}
        if self._sid:
            h["Mcp-Session-Id"] = self._sid
        if self._host:
            h["Host"] = self._host
        return h

    async def _post(self, method: str, params: Optional[Dict[str, Any]], notify: bool) -> Optional[Dict[str, Any]]:
        self._n += 1
        body: Dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        if not notify:
            body["id"] = self._n
        try:
            r = await self._http.post(self.url, json=body, headers=self._headers())
        except httpx.HTTPError as e:
            raise McpError(f"Wealthfolio MCP unreachable ({type(e).__name__})") from None
        if r.status_code in (401, 403):
            raise McpAuthError(f"Wealthfolio MCP refused the token (HTTP {r.status_code})")
        if r.status_code == 404 and self._sid:
            self._sid = ""
            raise _Expired()
        if r.status_code >= 400:
            raise McpError(f"Wealthfolio MCP: HTTP {r.status_code}")
        self._sid = r.headers.get("Mcp-Session-Id", self._sid)
        if notify:
            return None
        msg = _message(r.text, body["id"])
        if msg is None:
            raise McpError("Wealthfolio MCP: invalid reply")
        if msg.get("error"):
            raise McpToolError(str((msg["error"] or {}).get("message") or "MCP error")[:300])
        return msg

    async def _open(self) -> None:
        await self._post("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                        "clientInfo": {"name": "eri-finance", "version": "1"}}, False)
        await self._post("notifications/initialized", None, True)

    async def _rpc(self, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
        for attempt in (0, 1):
            if not self._sid:
                await self._open()
            try:
                return await self._post(method, params, False) or {}
            except _Expired:
                if attempt:
                    raise McpError("Wealthfolio MCP: the session keeps expiring") from None
        return {}

    async def call(self, tool: str, arguments: Optional[Dict[str, Any]] = None) -> Any:
        """The tool's payload (parsed JSON). `isError` is McpToolError with Wealthfolio's own text; a refusal for scope is
        McpAuthError (the tool did not run)."""
        msg = await self._rpc("tools/call", {"name": tool, "arguments": arguments or {}})
        res = msg.get("result") or {}
        out = payload_of(res)
        if res.get("isError"):
            text = str(out if isinstance(out, str) else json.dumps(out))[:600]
            if text.startswith("Scope denied"):
                raise McpAuthError(text)
            raise McpToolError(text)
        return out

    async def list_tools(self) -> List[Dict[str, Any]]:
        msg = await self._rpc("tools/list", {})
        return (msg.get("result") or {}).get("tools") or []


class _Expired(Exception):
    """The server forgot the session (HTTP 404): open a new one once."""
