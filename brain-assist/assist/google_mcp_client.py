# SPDX-License-Identifier: AGPL-3.0-only
"""A minimal MCP client over Streamable HTTP, for Google's official Workspace MCP servers (SPEC §866).

Why not the `mcp` SDK: it is not a dependency of brain-assist. Why not `assist/mcp_client/protocol.py` (the client for
the MCP servers a person connects, SPEC §19): it throws away the body of a 401/403 (here the body is what tells «the MCP
service is not enabled in your Cloud project» from «the OAuth client is not marked as an AI agent»), it ignores a server's
approval request instead of declining it, and its SSRF guard / session cache serve arbitrary hosts, whereas here the
destination is two fixed Google hosts. What this needs is small and must be strict.
What this client is, and is not:

* JSON-RPC 2.0 over HTTP POST. The answer is either `application/json` or `text/event-stream` (the matching message is
  picked out of the stream). An optional `Mcp-Session-Id` is remembered and sent back; a server that wants an
  `initialize` first is initialised once and the call retried (Google's servers answer `tools/call` statelessly).
* Strict destinations: HTTPS only, host in `ALLOWED_HOSTS` (the Drive and Gmail MCP hosts of Google), path one of
  `ALLOWED_PATHS`. A redirect is never followed (a 3xx is an error). Anything else is refused before the network.
* Only tools of an allow-list given by the caller can be called (`call_tool` refuses the rest before the network).
* Bounded: a timeout, and a hard cap on the response size (the body is read as a stream and dropped when it passes it).
* Read only by construction: it never declares the `elicitation` capability. If a server asks for an approval anyway
  (`elicitation/create`, `sampling/createMessage`, `roots/list`), the request is DECLINED and the call fails with
  `McpApprovalRefused`: a person's click cannot be impersonated by this process.
* The access token goes in the `Authorization` header only. It is never logged, and every message built from what a
  server said passes `clean()`, which cuts anything shaped like a token.
* What a tool returns is somebody's data: the callers wrap it as untrusted before the model sees it.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Tuple
from urllib.parse import urlsplit

import httpx

log = logging.getLogger("brain-assist.mcp")

ALLOWED_HOSTS = frozenset({"drivemcp.googleapis.com", "gmailmcp.googleapis.com"})
ALLOWED_PATHS = frozenset({"/mcp/v1", "/mcp/v1self"})
PROTOCOL_VERSION = "2025-06-18"
MAX_RESPONSE_BYTES = 8_000_000
TIMEOUT_S = 30.0
ERROR_CHARS = 240

_TOKENISH = re.compile(r"(ya29\.[\w.\-]+|Bearer\s+[\w.\-~+/]+=*|[A-Za-z0-9_\-]{60,}|1//[\w\-]{20,})")
_DISABLED = re.compile(r"SERVICE_DISABLED|accessNotConfigured|has not been used in project|is not enabled|"
                       r"API has not been|api is disabled|service is disabled|not been enabled", re.I)


class McpError(Exception):
    """`str(e)` is already clean: no token, no raw body."""
    code = "mcp.error"


class McpUnavailable(McpError):
    """Connection failure, timeout, 429, 5xx, a redirect, a malformed or oversized answer."""
    code = "mcp.unavailable"


class McpAuthError(McpError):
    """401/403: no or wrong token, scope missing, or the OAuth client is not marked «AI-powered agent»."""
    code = "mcp.auth"


class McpNotEnabled(McpError):
    """The MCP service (or the product API) is not enabled in the Google Cloud project."""
    code = "mcp.not_enabled"


class McpToolError(McpError):
    """The server answered, and said the call failed (JSON-RPC error or `isError`)."""
    code = "mcp.tool_error"


class McpApprovalRefused(McpError):
    """The server asked for a human approval (form elicitation): refused, nothing was done."""
    code = "mcp.approval_refused"


class McpToolNotAllowed(McpError):
    code = "mcp.tool_not_allowed"


def clean(text: Any, token: str = "", n: int = ERROR_CHARS) -> str:
    """A server's words, safe to show or log: the token and anything token-shaped removed, one line, cut."""
    t = str(text or "")
    if token:
        t = t.replace(token, "[token]")
    t = _TOKENISH.sub("[token]", t)
    t = re.sub(r"[\x00-\x1f\x7f]+", " ", t).strip()
    return t[:n]


def http_client() -> httpx.AsyncClient:
    """Overridable in tests (a client with a MockTransport). Never follows a redirect."""
    return httpx.AsyncClient(timeout=TIMEOUT_S, follow_redirects=False)


def check_url(url: str) -> str:
    u = urlsplit(url)
    if u.scheme != "https" or (u.hostname or "") not in ALLOWED_HOSTS or u.port not in (None, 443) \
            or u.path not in ALLOWED_PATHS or u.username or u.password or u.query or u.fragment:
        raise McpError("refused: not an allowed Google MCP endpoint")
    return url


def _sse_messages(text: str) -> List[Dict[str, Any]]:
    """The JSON messages of a `text/event-stream` body (events separated by a blank line, `data:` lines joined)."""
    out: List[Dict[str, Any]] = []
    for block in re.split(r"\r?\n\r?\n", text):
        data = "\n".join(line[5:].lstrip(" ") for line in block.splitlines() if line.startswith("data:"))
        if not data.strip():
            continue
        try:
            m = json.loads(data)
        except ValueError:
            continue
        out.extend(x for x in (m if isinstance(m, list) else [m]) if isinstance(x, dict))
    return out


class McpClient:
    """One MCP endpoint. Cheap to build; holds only the session id between calls."""

    def __init__(self, url: str, allowed_tools: Iterable[str], *, timeout: float = TIMEOUT_S):
        self.url = check_url(url)
        self.allowed: FrozenSet[str] = frozenset(allowed_tools)
        self.timeout = timeout
        self.session_id = ""
        self._id = 0

    # ── transport ──
    async def _post(self, body: Dict[str, Any], token: str = "") -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        """POST one message; return (the matching JSON-RPC response, the other messages the server sent)."""
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "MCP-Protocol-Version": PROTOCOL_VERSION}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        try:
            async with http_client() as cl:
                async with cl.stream("POST", self.url, json=body, headers=headers) as r:
                    status, ctype = r.status_code, (r.headers.get("content-type") or "").lower()
                    sid = r.headers.get("mcp-session-id") or ""
                    raw = bytearray()
                    async for chunk in r.aiter_bytes():
                        raw += chunk
                        if len(raw) > MAX_RESPONSE_BYTES:
                            raise McpUnavailable("the answer is too large")
        except McpError:
            raise
        except (httpx.HTTPError, asyncio.TimeoutError) as e:
            raise McpUnavailable(f"Google MCP could not be reached ({type(e).__name__})") from None
        if sid:
            self.session_id = sid[:200]
        text = bytes(raw).decode("utf-8", "replace")
        if 300 <= status < 400:
            raise McpUnavailable("a redirect was refused")
        if status in (401, 403):
            if _DISABLED.search(text):
                raise McpNotEnabled("the Google MCP service or product API is not enabled in the Google Cloud project")
            raise McpAuthError(f"Google refused the MCP call ({status}): {clean(self._err_text(text), token, 160)}")
        if status in (404, 400) and "session" in text.lower():
            raise _SessionLost()
        if status == 429 or status >= 500:
            raise McpUnavailable(f"Google MCP is unavailable ({status})")
        if status >= 400:
            raise McpToolError(f"Google MCP answered {status}: {clean(self._err_text(text), token, 160)}")
        if status == 202 or not text.strip():
            return {}, []
        msgs = _sse_messages(text) if "event-stream" in ctype else _json_messages(text)
        want = body.get("id")
        resp = next((m for m in msgs if want is not None and m.get("id") == want and ("result" in m or "error" in m)), {})
        return resp, [m for m in msgs if m is not resp]

    @staticmethod
    def _err_text(text: str) -> str:
        try:
            e = json.loads(text)
            e = (e[0] if isinstance(e, list) and e else e)
            return str((e.get("error") or {}).get("message") or e.get("message") or "") if isinstance(e, dict) else ""
        except ValueError:
            return text[:200]

    async def _decline_requests(self, others: List[Dict[str, Any]], token: str) -> bool:
        """Answer every server-initiated request (approval prompts) with a refusal. True when there was one."""
        asked = False
        for m in others:
            if m.get("method") and m.get("id") is not None:
                asked = True
                body = ({"jsonrpc": "2.0", "id": m["id"], "result": {"action": "decline"}}
                        if m["method"] == "elicitation/create" else
                        {"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32601, "message": "not supported"}})
                try:
                    await self._post(body, token)
                except McpError:
                    pass
        return asked

    async def _rpc(self, method: str, params: Optional[Dict[str, Any]], token: str) -> Any:
        self._id += 1
        body: Dict[str, Any] = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            body["params"] = params
        resp, others = await self._post(body, token)
        if await self._decline_requests(others, token):
            raise McpApprovalRefused("Google asked for a human approval for this action: ERI cannot give it, "
                                     "nothing was done")
        if "error" in resp:
            e = resp["error"] if isinstance(resp["error"], dict) else {}
            msg = str(e.get("message") or "")
            if _DISABLED.search(msg):
                raise McpNotEnabled("the Google MCP service or product API is not enabled in the Google Cloud project")
            if re.search(r"permission|unauthenticated|invalid token|credential", msg, re.I):
                raise McpAuthError(f"Google refused the MCP call: {clean(msg, token, 160)}")
            raise McpToolError(f"Google MCP error {clean(e.get('code'), token, 12)}: {clean(msg, token, 160)}")
        if "result" not in resp:
            raise McpUnavailable("Google MCP sent no answer")
        return resp["result"]

    async def _call(self, method: str, params: Optional[Dict[str, Any]], token: str) -> Any:
        try:
            return await self._rpc(method, params, token)
        except _SessionLost:
            self.session_id = ""
            await self.initialize(token)
            try:
                return await self._rpc(method, params, token)
            except _SessionLost:
                raise McpUnavailable("Google MCP lost the session") from None

    # ── protocol ──
    async def initialize(self, token: str = "") -> Dict[str, Any]:
        self.session_id = ""
        res = await self._rpc("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                             "clientInfo": {"name": "eri-brain-assist", "version": "1"}}, token)
        try:
            await self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, token)
        except McpError:
            pass
        return res if isinstance(res, dict) else {}

    async def list_tools(self, token: str = "") -> List[Dict[str, Any]]:
        """`tools/list` answers without a token (Google's servers): it proves the endpoint is up, not that it is enabled."""
        res = await self._call("tools/list", {}, token)
        return [t for t in (res or {}).get("tools") or [] if isinstance(t, dict) and t.get("name")]

    async def call_tool(self, name: str, arguments: Dict[str, Any], token: str) -> Dict[str, Any]:
        """A structured result (`structuredContent`, else the JSON text of the first content block, else `{"text": ...}`)."""
        if name not in self.allowed:
            raise McpToolNotAllowed(f"refused: tool {clean(name, '', 40)} is not on the read-only allow-list")
        if not token:
            raise McpAuthError("no access token")
        res = await self._call("tools/call", {"name": name, "arguments": arguments or {}}, token)
        if not isinstance(res, dict):
            raise McpUnavailable("Google MCP sent a malformed result")
        blocks = [b for b in res.get("content") or [] if isinstance(b, dict) and b.get("type") == "text"]
        text = "\n".join(str(b.get("text") or "") for b in blocks)
        if res.get("isError"):
            if _DISABLED.search(text):
                raise McpNotEnabled("the Google MCP service or product API is not enabled in the Google Cloud project")
            if re.search(r"permission|unauthenticated|invalid token|credential|scope", text, re.I):
                raise McpAuthError(f"Google refused the MCP call: {clean(text, token, 160)}")
            raise McpToolError(f"{clean(name, '', 40)} failed: {clean(text, token, 200)}")
        sc = res.get("structuredContent")
        if isinstance(sc, dict):
            return sc
        try:
            j = json.loads(text)
            if isinstance(j, dict):
                return j
        except ValueError:
            pass
        return {"text": text}


class _SessionLost(McpError):
    code = "mcp.session_lost"


def _json_messages(text: str) -> List[Dict[str, Any]]:
    try:
        j = json.loads(text)
    except ValueError:
        raise McpUnavailable("Google MCP sent something that is not JSON") from None
    return [m for m in (j if isinstance(j, list) else [j]) if isinstance(m, dict)]
