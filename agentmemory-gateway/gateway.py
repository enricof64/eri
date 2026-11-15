"""agentmemory gateway — per-owner auth and namespacing in front of agentmemory.

agentmemory (iii engine) has one optional shared secret and no notion of
users: whoever reaches port 3111 reads every coding agent's sessions and
memories (audit 2026-10-11, finding 10). This gateway sits in front of it:

  * every request carries a Second Brain token (``Authorization: Bearer
    sbmcp_…``) — the one «Collega un agente» mints, or a personal one. The
    gateway does not decide anything itself: it asks mem0-api
    ``GET /v1/memory-access/agent-namespaces`` with the caller's credentials
    and gets back which agent scopes it may read and write;
  * the namespace is agentmemory's own ``agentId``: the gateway FORCES
    ``agentId=<agent scope>`` on every namespaced request (query and JSON
    body), whatever the client sent. Sessions started through the gateway
    carry it, observations inherit it from their session, and the list /
    search / context endpoints filter on it;
  * what cannot be filtered by ``agentId`` is closed to namespaced callers:
    session-bound writes are checked against the session's owner, a memory
    read or forgotten by id is checked against its ``agentId``, and every
    other endpoint (graph, export, mesh, MCP, consolidation…) needs a
    credential that may see everything (administrator, service, legacy
    ``all`` token), which is forwarded unchanged;
  * upstream, the client's token is replaced by AGENTMEMORY_SECRET (if set),
    so agentmemory itself can be locked with its own secret and kept off the
    LAN (no published 3111).

Which namespace: header ``X-Brain-Agent-Scope`` (or query ``brain_scope``),
else the caller's default (an agent token: its scope; a person: their
``<user>-agents``). An administrator without an explicit scope sees and writes
everything, as before.

Work spaces (SPEC §50). The caller's ``X-Brain-Space`` travels to mem0-api
with the policy question; inside a work space the only namespace is that
space's agent scope. mem0-api also lists the work-space namespaces a caller
may never touch (``blocked``): they are refused by name, filtered out of
unfiltered list answers, and — while any exist — the unfiltered wildcard of
administrators / ``all`` credentials no longer reaches the endpoints whose
answers cannot be filtered (search without a namespace, graph, export…). On
an install without work spaces nothing changes.

Behind nginx (the dashboard) the identity of the signed-in person travels in
``X-Forwarded-Email`` / ``X-Admin-Token``. Those headers are honoured ONLY
with ``X-Gateway-Secret`` equal to GATEWAY_TRUST_SECRET — nginx sets it, a
client talking to the gateway directly cannot. A request that carries them
WITHOUT the secret is refused (never downgraded to its bearer alone: behind
the dashboard that bearer is the service token, which sees everything).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

UPSTREAM = os.getenv("AGENTMEMORY_UPSTREAM", "http://agentmemory:3111").rstrip("/")
UPSTREAM_SECRET = os.getenv("AGENTMEMORY_SECRET", "")
BRAIN_API = os.getenv("BRAIN_API_URL", "http://mem0-api:8050").rstrip("/")
TRUST_SECRET = os.getenv("GATEWAY_TRUST_SECRET", "")
POLICY_TTL = float(os.getenv("GATEWAY_POLICY_TTL", "30"))

P = "/agentmemory"
PUBLIC = {f"{P}/health", f"{P}/livez"}
#: GET lists filtered by agentmemory on ?agentId=
READ_GET = {f"{P}/sessions", f"{P}/observations", f"{P}/memories"}
#: POST reads filtered on body.agentId
READ_POST = {f"{P}/search", f"{P}/smart-search", f"{P}/context"}
#: POST writes. session/start creates the session in the namespace; the
#: others act on an existing session (checked) or memory (checked).
SESSION_START = f"{P}/session/start"
SESSION_BOUND = {f"{P}/observe", f"{P}/session/end", f"{P}/summarize"}
REMEMBER = f"{P}/remember"
FORGET = f"{P}/forget"
MEMORY_BY_ID = f"{P}/memories/"

_STRIP_UP = {"host", "authorization", "content-length", "connection", "x-gateway-secret",
             "x-admin-token", "x-brain-agent-scope", "x-brain-space", "cookie"}
_IDENTITY = ("x-forwarded-email", "x-admin-token")

app = FastAPI(title="agentmemory-gateway", docs_url=None, redoc_url=None, openapi_url=None)
_client: Optional[httpx.AsyncClient] = None
_policy_cache: Dict[str, Tuple[float, int, Dict[str, Any]]] = {}
# session id -> (expiry, agentId): POSITIVE hits only. A "not found" is never cached, or a
# session created a moment later would be refused on its first /observe.
_session_cache: Dict[str, Tuple[float, Optional[str]]] = {}


def client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=5.0))
    return _client


def set_client(c: Optional[httpx.AsyncClient]) -> None:
    """Tests inject a client over httpx.MockTransport."""
    global _client
    _client = c
    _policy_cache.clear()
    _session_cache.clear()


def _deny(status: int, code: str, msg: str) -> JSONResponse:
    return JSONResponse({"error": msg, "code": code}, status_code=status,
                        headers={"X-Error-Code": code})


def _trusted(request: Request) -> bool:
    got = request.headers.get("x-gateway-secret", "")
    return bool(TRUST_SECRET) and bool(got) and hmac.compare_digest(got, TRUST_SECRET)


async def policy(request: Request) -> Tuple[int, Dict[str, Any]]:
    """mem0-api's answer for this caller: (status, body)."""
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer ") or not auth[7:].strip():
        return 401, {}
    fwd = {"Authorization": auth}
    claimed = {h: request.headers.get(h) for h in _IDENTITY if request.headers.get(h)}
    if claimed and not _trusted(request):
        # Un'identità senza il segreto di nginx: o un client che prova a
        # spacciarsi per qualcun altro, o nginx senza GATEWAY_TRUST_SECRET. In
        # entrambi i casi NON si ripiega sul solo bearer: dietro la dashboard
        # quel bearer è il token di servizio, che vedrebbe tutto. Fail-closed.
        return 403, {}
    fwd.update(claimed)
    space = (request.headers.get("x-brain-space") or "").strip()
    if space:
        # A selector, verified by mem0-api against the caller's memberships.
        fwd["X-Brain-Space"] = space
    key = hashlib.sha256(json.dumps(sorted(fwd.items())).encode()).hexdigest()
    hit = _policy_cache.get(key)
    now = time.time()
    if hit and hit[0] > now:
        return hit[1], hit[2]
    try:
        r = await client().get(f"{BRAIN_API}/v1/memory-access/agent-namespaces", headers=fwd)
    except httpx.HTTPError:
        return 503, {}          # fail-closed: no policy, no access
    body = r.json() if r.status_code == 200 else {}
    if r.status_code in (200, 401, 403):
        if len(_policy_cache) > 1000:
            _policy_cache.clear()
        _policy_cache[key] = (now + POLICY_TTL, r.status_code, body)
    return r.status_code, body


def _up_headers(request: Request) -> Dict[str, str]:
    h = {k: v for k, v in request.headers.items()
         if k.lower() not in _STRIP_UP and not k.lower().startswith("x-forwarded-")
         and not k.lower().startswith("x-auth-request-")}
    if UPSTREAM_SECRET:
        h["Authorization"] = f"Bearer {UPSTREAM_SECRET}"
    return h


async def _upstream(method: str, path: str, params: List[Tuple[str, str]],
                    headers: Dict[str, str], body: Optional[bytes]) -> httpx.Response:
    return await client().request(method, f"{UPSTREAM}{path}", params=params,
                                  headers=headers, content=body)


async def _get_json(path: str, params: List[Tuple[str, str]]) -> Any:
    h = {"Authorization": f"Bearer {UPSTREAM_SECRET}"} if UPSTREAM_SECRET else {}
    r = await client().get(f"{UPSTREAM}{path}", params=params, headers=h)
    if r.status_code != 200:
        return None
    return r.json()


async def _session_agent(session_id: str) -> Tuple[bool, Optional[str]]:
    """(exists, agentId) of a session, read upstream across all namespaces."""
    now = time.monotonic()
    hit = _session_cache.get(session_id)
    if hit and hit[0] > now:
        return True, hit[1]
    d = await _get_json(f"{P}/sessions", [("agentId", "*")]) or {}
    for s in d.get("sessions") or []:
        if s.get("id") == session_id:
            if len(_session_cache) > 5000:
                _session_cache.clear()
            _session_cache[session_id] = (now + POLICY_TTL, s.get("agentId"))
            return True, s.get("agentId")
    return False, None


async def _memory_agent(memory_id: str) -> Tuple[bool, Optional[str]]:
    d = await _get_json(f"{MEMORY_BY_ID}{memory_id}", [])
    if not d or not isinstance(d.get("memory"), dict):
        return False, None
    return True, d["memory"].get("agentId")


def _relay(r: httpx.Response, content: Optional[bytes] = None) -> Response:
    keep = {k: v for k, v in r.headers.items()
            if k.lower() in ("content-type", "cache-control")}
    return Response(content=r.content if content is None else content,
                    status_code=r.status_code, headers=keep)


def _filter_list(path: str, data: Any, ns: str) -> Any:
    """Defence in depth on list answers: drop whatever is not in `ns`."""
    if not isinstance(data, dict):
        return data
    for key in ("sessions", "observations", "memories"):
        if isinstance(data.get(key), list):
            data[key] = [x for x in data[key] if isinstance(x, dict) and x.get("agentId") == ns]
            if key == "memories" and "total" in data:
                data["total"] = len(data[key])
    return data


async def _wildcard_outside_spaces(method: str, path: str, params: List[Tuple[str, str]],
                                   request: Request, raw: bytes, blocked: set) -> Response:
    """The wildcard when work-space namespaces exist (SPEC §50): what can be
    checked or filtered passes, the rest is refused."""
    named = {v.strip().lower() for k, v in params if k == "agentId"}
    body: Any = None
    if raw:
        try:
            body = json.loads(raw)
        except ValueError:
            return _deny(400, "request.bad_json", "body must be JSON")
    if isinstance(body, dict) and body.get("agentId"):
        named.add(str(body["agentId"]).strip().lower())
    if named & blocked:
        return _deny(403, "agent.scope_denied", "that agent scope belongs to a work space")
    headers = _up_headers(request)
    if method == "GET" and path in READ_GET:
        r = await _upstream(method, path, params, headers, None)
        if r.status_code == 200:
            try:
                data = r.json()
            except ValueError:
                return _deny(502, "upstream.bad_json", "unexpected answer from agentmemory")
            for key in ("sessions", "observations", "memories"):
                if isinstance(data, dict) and isinstance(data.get(key), list):
                    data[key] = [x for x in data[key]
                                 if not (isinstance(x, dict) and x.get("agentId") in blocked)]
                    if key == "memories" and "total" in data:
                        data["total"] = len(data[key])
            return _relay(r, json.dumps(data).encode())
        return _relay(r)
    if method == "GET" and path.startswith(MEMORY_BY_ID) and "/" not in path[len(MEMORY_BY_ID):]:
        exists, owner = await _memory_agent(path[len(MEMORY_BY_ID):])
        if exists and owner in blocked:
            return _deny(404, "agent.not_found", "memory not found")
        return _relay(await _upstream(method, path, params, headers, None))
    if method == "POST" and path in {SESSION_START, REMEMBER, FORGET} | SESSION_BOUND \
            and isinstance(body, dict) and body.get("agentId"):
        b = body
        if b.get("sessionId") and path != SESSION_START:
            exists, owner = await _session_agent(str(b["sessionId"]))
            if exists and owner in blocked:
                return _deny(404, "agent.not_found", "session not found")
        if path == FORGET and b.get("memoryId"):
            exists, owner = await _memory_agent(str(b["memoryId"]))
            if exists and owner in blocked:
                return _deny(404, "agent.not_found", "memory not found")
        return _relay(await _upstream(method, path, params, headers, raw))
    return _deny(403, "agent.space_isolation",
                 "work spaces exist on this server: pick an agent scope (X-Brain-Agent-Scope) "
                 "for this endpoint")


@app.get("/healthz")
async def healthz():
    """Healthy only if agentmemory's WORKER answers, not just this process.

    /agentmemory/livez is served by the worker (no auth): on 2026-10-14 the
    engine ran without it for hours, every route 404, and a static /healthz
    kept this container (and the outage) green.
    """
    try:
        r = await client().get(f"{UPSTREAM}{P}/livez", timeout=4.0)
        if r.status_code == 200:
            return {"status": "ok", "agentmemory": "ok"}
        detail = f"livez {r.status_code}"
    except httpx.HTTPError as e:
        detail = type(e).__name__
    return JSONResponse({"status": "degraded", "agentmemory": detail}, status_code=503)


#: Largest request body relayed (bytes). Read only AFTER the token is checked,
#: and counted while streaming: Content-Length can be absent or lie.
MAX_BODY = int(os.getenv("AGENTMEMORY_GATEWAY_MAX_BODY_MB", "16")) * 1024 * 1024


class _TooLarge(Exception):
    pass


async def _read_body(request: Request) -> bytes:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BODY:
        raise _TooLarge
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY:
            raise _TooLarge
        chunks.append(chunk)
    return b"".join(chunks)


@app.api_route("/{full:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def gateway(full: str, request: Request):
    path = "/" + full
    method = request.method
    params = [(k, v) for k, v in request.query_params.multi_items()
              if k not in ("brain_scope",)]

    if method == "GET" and path in PUBLIC:
        r = await _upstream(method, path, params, _up_headers(request), None)
        return _relay(r)

    status, pol = await policy(request)
    if status == 401:
        return _deny(401, "auth.missing", "an ERI token is required (Authorization: Bearer sbmcp_…)")
    if status == 403:
        return _deny(403, "auth.denied", "token not valid for agent memory")
    if status != 200:
        return _deny(503, "auth.unavailable", "cannot verify the token right now")
    try:
        raw = await _read_body(request)
    except _TooLarge:
        return _deny(413, "request.too_large", f"body larger than {MAX_BODY} bytes")

    wildcard = bool(pol.get("wildcard"))
    read, write = set(pol.get("read") or []), set(pol.get("write") or [])
    blocked = {_n for _n in (pol.get("blocked") or []) if _n}
    asked = (request.headers.get("x-brain-agent-scope")
             or request.query_params.get("brain_scope") or "").strip().lower()
    if asked and (asked in blocked or (asked not in read and not wildcard)):
        return _deny(403, "agent.scope_denied", f"agent scope '{asked}' is not readable for you")

    # Unfiltered access: an administrator / service / legacy 'all' credential
    # that did not pick a namespace. Forwarded as is — what it could already do
    # — unless work-space namespaces exist, which it must never reach.
    if wildcard and not asked:
        if not blocked:
            r = await _upstream(method, path, params, _up_headers(request), raw or None)
            return _relay(r)
        return await _wildcard_outside_spaces(method, path, params, request, raw, blocked)

    ns = asked or pol.get("default") or ""
    if not ns and len(read) == 1:
        ns = next(iter(read))
    if not ns:
        return _deny(403, "agent.no_scope",
                     "no agent scope: connect an agent from «Accessi alle memorie» first")
    can_write = wildcard or ns in write
    params = [(k, v) for k, v in params if k != "agentId"] + [("agentId", ns)]
    headers = _up_headers(request)

    body: Any = None
    if raw:
        try:
            body = json.loads(raw)
        except ValueError:
            return _deny(400, "request.bad_json", "body must be JSON")
    if isinstance(body, dict):
        body["agentId"] = ns

    def out_body() -> Optional[bytes]:
        if body is None:
            return None
        headers["content-type"] = "application/json"
        return json.dumps(body).encode()

    if method == "GET" and path in READ_GET:
        r = await _upstream(method, path, params, headers, None)
        if r.status_code == 200:
            try:
                return _relay(r, json.dumps(_filter_list(path, r.json(), ns)).encode())
            except ValueError:
                pass
        return _relay(r)

    if method == "GET" and path.startswith(MEMORY_BY_ID) and "/" not in path[len(MEMORY_BY_ID):]:
        exists, owner = await _memory_agent(path[len(MEMORY_BY_ID):])
        if not exists or owner != ns:
            return _deny(404, "agent.not_found", "memory not found")
        return _relay(await _upstream(method, path, [], headers, None))

    if method == "POST" and path in READ_POST:
        return _relay(await _upstream(method, path, params, headers, out_body()))

    if method == "POST" and path in {SESSION_START, REMEMBER, FORGET} | SESSION_BOUND:
        if not can_write:
            return _deny(403, "scope.read_only", f"agent scope '{ns}' is read-only for you")
        b = body if isinstance(body, dict) else {}
        if path == SESSION_START:
            exists, owner = await _session_agent(str(b.get("sessionId") or ""))
            if exists and owner != ns:
                return _deny(409, "agent.session_taken", "this sessionId belongs to another namespace")
        elif path in SESSION_BOUND or (path == FORGET and b.get("sessionId")):
            exists, owner = await _session_agent(str(b.get("sessionId") or ""))
            if not exists or owner != ns:
                return _deny(404, "agent.not_found", "session not found")
        if path == FORGET and b.get("memoryId"):
            exists, owner = await _memory_agent(str(b["memoryId"]))
            if not exists or owner != ns:
                return _deny(404, "agent.not_found", "memory not found")
        return _relay(await _upstream(method, path, params, headers, out_body()))

    return _deny(403, "agent.admin_only",
                 "this agentmemory endpoint is not namespaced: administrators only")
