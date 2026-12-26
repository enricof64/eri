# SPDX-License-Identifier: MPL-2.0
"""LLM egress proxy: the ONLY peer a sandbox can reach.

Runs as its own container (same image, `python -m code_runner.egress`),
attached to the internal sandbox network and to the network where LiteLLM
lives. It has no Docker access. A sandbox call is accepted only with a valid
session token (`tokens.py`, HMAC with CODE_EGRESS_KEY, shared with the
runner) and only for the models in the token; the proxy then swaps in the
real LiteLLM key (CODE_LLM_KEY_FILE), tags the request (`user`,
`metadata.source = eri-code`) and streams the answer back.

Interactive first (GPU policy, SPEC §25.8): with CODE_PRIORITY_URL set, before
each completion the proxy asks brain-assist how many interactive turns are in
flight and, while any is, waits (up to CODE_PRIORITY_MAX_WAIT_S) before
forwarding. A generation already in flight is never interrupted.

Package registries (Auto mode, SPEC §25.16) — OFF unless CODE_REGISTRY_EGRESS=1
here AND the runner minted the session token with the `reg` claim
(CODE_AUTO_REGISTRY_EGRESS=1, Auto sessions only). Then, and only for GET/HEAD:
  /registry/pypi/simple/…  → CODE_REGISTRY_PYPI (https://pypi.org)/simple/…
  /registry/pypi/files/…   → CODE_REGISTRY_PYPI_FILES (https://files.pythonhosted.org)/…
  /registry/npm/…          → CODE_REGISTRY_NPM (https://registry.npmjs.org)/…
Index pages / package metadata are rewritten so that file and tarball URLs
point back here (the sandbox reaches nothing else). Read-only by construction:
no upload, publish or login can pass (methods, paths).

MCP servers of the owner (full access, SPEC §83.3) — OFF unless this proxy has
the upstream URL (CODE_MCP_BRAIN_URL / CODE_MCP_CODING_URL) and the bearer
(CODE_MCP_TOKEN_FILE), AND the session token carries the `mcp` claim (minted
for full-access sessions only):
  /mcp/eri-brain[/…]   → CODE_MCP_BRAIN_URL[/…]
  /mcp/eri-coding[/…]  → CODE_MCP_CODING_URL[/…]
The proxy swaps the session token for the MCP bearer, which therefore never
enters the sandbox. Streamable HTTP is relayed as is (POST/GET/DELETE, SSE
streamed, `mcp-session-id` passed both ways). WHICH tool may run is decided
by the runner's policy before Pi calls it (apps/eri-cli/core/src/runner/gate.ts); the proxy holds the
credential. With CODE_MCP_GUARD=audit|enforce it ALSO parses JSON-RPC: a read allowlist, a runner-signed grant
for every other tool, per-session usage caps and a session-bound token (mcp_guard.py, docs/operate/mcp-guard.md).
Off (the default) it relays as before (residual risk: ADR 0005 §9).

Live activity (SPEC §90): every completion is followed as it passes (waiting
for interactive turns, sent, loading/busy/prefill from llama-swap when
CODE_LLAMA_SWAP_URL is set, reasoning/answer tokens, tokens per second, final
usage) and the runner reads it with a long poll on `GET /activity/{sid}`
(the session token is the credential; counts and timings only, never text).
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from . import activity as act
from . import coding_scope, mcp_guard, ratelimit, tokens
from .config import read_secret

log = logging.getLogger("code-runner.egress")

ALLOWED_PATHS = ("chat/completions", "models")
# Legacy constant for mcp_proxy; keep MCP's limit separate from image limit
MCP_PROXY_MAX_BODY = 8 * 1024 * 1024


def cfg() -> Dict[str, Any]:
    e = os.environ
    max_body_mb = int(e.get("CODE_EGRESS_MAX_BODY_MB", "32"))
    max_image_mb = int(e.get("CODE_EGRESS_MAX_IMAGE_MB", "8"))
    max_images = int(e.get("CODE_EGRESS_MAX_IMAGES", "20"))
    return {"upstream": e.get("CODE_LLM_UPSTREAM", "http://litellm:4000/v1").rstrip("/"),
            "key": read_secret(e.get("CODE_LLM_KEY_FILE", "")) or e.get("CODE_LLM_KEY", ""),
            "egress_key": read_secret(e.get("CODE_EGRESS_KEY_FILE", "")) or e.get("CODE_EGRESS_KEY", ""),
            "priority_url": e.get("CODE_PRIORITY_URL", ""),
            "priority_token": read_secret(e.get("CODE_PRIORITY_TOKEN_FILE", ""))
            or e.get("CODE_PRIORITY_TOKEN", ""),
            "priority_wait": float(e.get("CODE_PRIORITY_MAX_WAIT_S", "30")),
            "timeout": float(e.get("CODE_LLM_TIMEOUT_S", "600")),
            "registries": e.get("CODE_REGISTRY_EGRESS", "") in ("1", "true", "yes"),
            "pypi": e.get("CODE_REGISTRY_PYPI", "https://pypi.org").rstrip("/"),
            "pypi_files": e.get("CODE_REGISTRY_PYPI_FILES", "https://files.pythonhosted.org").rstrip("/"),
            "npm": e.get("CODE_REGISTRY_NPM", "https://registry.npmjs.org").rstrip("/"),
            "mcp": {"eri-brain": e.get("CODE_MCP_BRAIN_URL", "").strip().rstrip("/"),
                    "eri-coding": e.get("CODE_MCP_CODING_URL", "").strip().rstrip("/")},
            "mcp_token": read_secret(e.get("CODE_MCP_TOKEN_FILE", "")),
            "coding_scope": (e.get("CODE_EGRESS_CODING_SCOPE", "off").strip().lower()
                             if e.get("CODE_EGRESS_CODING_SCOPE", "off").strip().lower() in coding_scope.MODES else "off"),
            "brain_needs_claim": e.get("CODE_EGRESS_BRAIN_REQUIRES_CLAIM", "") in ("1", "true", "yes"),
            "mcp_guard": (e.get("CODE_MCP_GUARD", "off").strip().lower()
                          if e.get("CODE_MCP_GUARD", "off").strip().lower() in mcp_guard.MODES else "off"),
            "mcp_proof_key": read_secret(e.get("CODE_MCP_PROOF_KEY_FILE", "")) or e.get("CODE_MCP_PROOF_KEY", ""),
            "mcp_read_tools": mcp_guard.DEFAULT_READ_TOOLS | frozenset(
                t.strip() for t in e.get("CODE_MCP_READ_TOOLS", "").split(",") if t.strip()),
            "mcp_max_calls": int(e.get("CODE_MCP_MAX_CALLS", "300")),
            "mcp_max_bytes": int(e.get("CODE_MCP_MAX_BYTES", str(8 * 1024 * 1024))),
            "llama_swap": e.get("CODE_LLAMA_SWAP_URL", "").strip().rstrip("/"),
            "max_body": max_body_mb * 1024 * 1024,
            "max_image_bytes": max_image_mb * 1024 * 1024,
            "max_images": max_images,
            "llm_calls_per_min": float(e.get("CODE_EGRESS_LLM_CALLS_PER_MIN", "120")),
            "llm_tokens_per_min": float(e.get("CODE_EGRESS_LLM_TOKENS_PER_MIN", "6000000"))}


TRANSPORT: Optional[httpx.AsyncBaseTransport] = None   # tests inject a MockTransport
STATS: Dict[str, Any] = {"requests": 0, "denied": 0, "delayed_s": 0.0}
GUARD = mcp_guard.State()      # MCP guard state (grants, bindings, usage); see mcp_guard.py


def image_problem(body: Dict[str, Any], max_image_bytes: int, max_images: int) -> str:
    """Check if request body has images exceeding limits. Returns error reason or empty string."""
    if not isinstance(body.get("messages"), list):
        return ""
    image_count = 0
    for msg in body["messages"]:
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if isinstance(part, dict) and part.get("type") == "image_url":
                url = part.get("image_url", {})
                if isinstance(url, dict):
                    url = url.get("url", "")
                url = str(url)
                if not url.startswith("data:"):
                    # a remote URL would be fetched by the backend from inside the AI network (SSRF)
                    return "only inline (data:) images are accepted"
                if url.startswith("data:"):
                    # Estimate decoded bytes from base64 data URL
                    try:
                        b64_part = url.split(",", 1)[1] if "," in url else ""
                        decoded_bytes = len(b64_part) * 3 // 4
                        if decoded_bytes > max_image_bytes:
                            mb = decoded_bytes / (1024 * 1024)
                            max_mb = max_image_bytes / (1024 * 1024)
                            return f"image too large ({mb:.1f} MB > {max_mb:.0f} MB): resize it before sending"
                    except (ValueError, IndexError):
                        pass
                image_count += 1
    if image_count > max_images:
        return f"too many images in one request ({image_count} > {max_images})"
    return ""


# What a sandbox may put in a chat-completions body: an ALLOWLIST (a key not listed here is dropped, so a backend
# option added upstream later is not reachable by default). The session's own sampling profile is applied after
# this filter and is signed in the token, so it is not limited by it.
ALLOWED_BODY_KEYS = frozenset({
    "model", "messages", "stream", "stream_options", "tools", "tool_choice", "parallel_tool_calls",
    "max_tokens", "max_completion_tokens", "temperature", "top_p", "top_k", "min_p", "typical_p", "n", "stop", "seed",
    "presence_penalty", "frequency_penalty", "repeat_penalty", "repeat_last_n", "logit_bias", "logprobs",
    "top_logprobs", "response_format", "reasoning_effort", "chat_template_kwargs", "cache_prompt", "samplers",
    "mirostat", "mirostat_tau", "mirostat_eta", "dry_multiplier", "dry_base", "dry_allowed_length",
    "dry_penalty_last_n", "xtc_probability", "xtc_threshold", "user"})


def strip_backend_keys(body: Dict[str, Any]) -> int:
    """Keep only the allowlisted keys; the number of keys dropped. A sandboxed agent must not steer the backend's
    own routing or credentials."""
    dropped = 0
    for k in list(body):
        if str(k) not in ALLOWED_BODY_KEYS:
            del body[k]
            dropped += 1
    return dropped


class BodyTooBig(Exception):
    pass


async def read_body(request: Request, cap: int) -> bytes:
    """The request body, refused BEFORE it is read when Content-Length is over `cap`, and cut off while reading
    when a chunked or lying client goes over it."""
    declared = request.headers.get("content-length", "")
    if declared:
        try:
            if int(declared) > cap:
                raise BodyTooBig()
        except ValueError:
            raise BodyTooBig() from None
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > cap:
            raise BodyTooBig()
    return bytes(buf)


_LIMITS: Dict[str, Any] = {"key": None, "obj": None}


def llm_limits(conf: Dict[str, Any]) -> ratelimit.SessionLimits:
    key = (conf["llm_calls_per_min"], conf["llm_tokens_per_min"])
    if _LIMITS["key"] != key:
        _LIMITS.update(key=key, obj=ratelimit.SessionLimits(*key))
    return _LIMITS["obj"]


def estimated_tokens(body: Dict[str, Any]) -> int:
    """A cheap upper-ish estimate of what a request costs the GPU: the prompt (chars / 3) plus the completion asked."""
    out = 0
    for k in ("max_completion_tokens", "max_tokens"):
        v = body.get(k)
        if isinstance(v, int) and not isinstance(v, bool) and v > 0:
            out = min(v, 1_000_000)
            break
    return act.prompt_chars(body) // 3 + out


# no interactive docs or schema: they answer without a token and tell a sandbox what the proxy offers
app = FastAPI(title="code-egress", docs_url=None, redoc_url=None, openapi_url=None)


def _err(status: int, code: str, msg: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": msg}}, status_code=status)


async def _interactive_busy(c: httpx.AsyncClient, conf: Dict[str, Any]) -> int:
    try:
        r = await c.get(conf["priority_url"], timeout=3,
                        headers={"Authorization": f"Bearer {conf['priority_token']}"})
        return int(r.json().get("interactive", 0)) if r.status_code == 200 else 0
    except Exception:  # noqa: BLE001 - priority is best effort, never a blocker
        return 0


async def yield_to_interactive(c: httpx.AsyncClient, conf: Dict[str, Any],
                               on_wait: Optional[Any] = None) -> float:
    """Wait while interactive turns are running; the seconds waited.
    `on_wait(n)` is awaited each time n > 0 turns are seen (live activity)."""
    if not conf["priority_url"]:
        return 0.0
    t0 = time.monotonic()
    while time.monotonic() - t0 < conf["priority_wait"]:
        n = await _interactive_busy(c, conf)
        if n <= 0:
            break
        if on_wait is not None:
            await on_wait(n)
        await asyncio.sleep(2.0)
    return time.monotonic() - t0


@app.get("/health")
async def health():
    conf = cfg()
    return {"status": "ok", "configured": bool(conf["key"] and len(conf["egress_key"]) >= 32),
            **STATS}


#: what LiteLLM lists for OUR key, for a short while: the catalog check asks once per page, not per row
UPSTREAM_MODELS_TTL_S = 60.0
_UPSTREAM_MODELS: Dict[str, Any] = {"at": 0.0, "ids": None}


def _key_info_models(body: Any) -> List[str]:
    """The model names of a `/key/info` answer (`info.models`, or `models`); [] when absent or malformed.
    An empty list means «no restriction» on the router, which tells us nothing: callers treat it as unknown."""
    if not isinstance(body, dict):
        return []
    info = body.get("info")
    raw = info.get("models") if isinstance(info, dict) else None
    if raw is None:
        raw = body.get("models")
    if not isinstance(raw, list):
        return []
    return [x for x in raw if isinstance(x, str) and x]


@app.get("/upstream-models")
async def upstream_models(request: Request):
    """The models the router key of this proxy may call. `GET {upstream}/models` with that key lists only the
    models registered in the config, NOT the ones registered at runtime (API models, provider bundles such as
    `<bundle>/vendor/model`) and does not filter by key, so the key's own allow-list (`GET /key/info`, the
    effective `models` of the calling key) is asked too and the two are merged. `/key/info` missing, 404, empty
    or malformed → `/v1/models` alone (the old behaviour). The runner asks it, so ERI Code's model catalog can
    be compared with the key (a model offered but not allowed answers a bare 403 `key_model_access_denied`
    otherwise). Ids only, never the key. Any valid session token is the credential (the runner mints one)."""
    conf = cfg()
    if tokens.verify(conf["egress_key"], _token_of(request)) is None:
        return _err(401, "egress.token", "invalid or expired session token")
    now = time.monotonic()
    if _UPSTREAM_MODELS["ids"] is not None and now - _UPSTREAM_MODELS["at"] < UPSTREAM_MODELS_TTL_S:
        return {"models": _UPSTREAM_MODELS["ids"], "cached": True}
    hdr = {"Authorization": f"Bearer {conf['key']}"}
    up = conf["upstream"]
    root = up[:-3] if up.endswith("/v1") else up
    listed: set = set()
    err = ""
    try:
        async with httpx.AsyncClient(transport=TRANSPORT, timeout=10) as c:
            r = await c.get(f"{up}/models", headers=hdr)
            try:
                k = await c.get(f"{root}/key/info", headers=hdr)
            except httpx.HTTPError:
                k = None
    except httpx.HTTPError as e:
        return _err(502, "egress.upstream", type(e).__name__)
    if r.status_code != 200:
        err = f"upstream answered {r.status_code}"
    else:
        try:
            listed = {str(m.get("id")) for m in (r.json().get("data") or []) if isinstance(m, dict) and m.get("id")}
        except (ValueError, AttributeError):
            err = "upstream sent no JSON"
    keyed: set = set()
    if k is not None and k.status_code == 200:
        try:
            keyed = set(_key_info_models(k.json()))
        except ValueError:
            keyed = set()
    ids = sorted(listed | keyed)
    if err and not keyed:
        return _err(502, "egress.upstream", err)
    _UPSTREAM_MODELS.update(at=now, ids=ids)
    return {"models": ids, "cached": False}


def key_denied(status: int, raw: bytes) -> bool:
    """LiteLLM refused the model for this key (not a provider error): `key_model_access_denied`, or its message."""
    if status not in (401, 403):
        return False
    text = raw[:4096].decode("utf-8", "replace")
    return "key_model_access_denied" in text or "not available for this API key" in text


REG_PATH = re.compile(r"^[A-Za-z0-9@%+._~/-]{1,400}$")
REWRITE_MAX = 64 * 1024 * 1024        # index/metadata documents rewritten in memory


def _token_of(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    if auth.lower().startswith("basic "):
        try:
            return base64.b64decode(auth[6:].strip()).decode().split(":", 1)[1]
        except (ValueError, IndexError, UnicodeDecodeError):
            return ""
    return ""


def registry_target(conf: Dict[str, Any], registry: str, path: str) -> Optional[Tuple[str, bool]]:
    """(upstream URL, rewrite?) for a registry route; None when not allowed."""
    if not REG_PATH.match(path) or ".." in path.split("/") or "//" in path:
        return None
    if re.search(r"%(25|2e|2f|5c)", path, re.I):          # an encoded dot/slash/percent decodes later upstream
        return None
    if registry == "pypi":
        if path.startswith("simple/") or path == "simple":
            return f"{conf['pypi']}/{path}", True
        if path.startswith("files/packages/"):
            return f"{conf['pypi_files']}/{path[len('files/'):]}", False
        return None
    if registry == "npm":
        if path.startswith("-/"):                      # npm's own API (search, login, audit…): no
            return None
        return f"{conf['npm']}/{path}", not path.endswith(".tgz")
    return None


def rewrite(body: bytes, conf: Dict[str, Any], public: str, registry: str) -> bytes:
    """Point file/tarball URLs of an index document back at this proxy."""
    if registry == "pypi":
        return body.replace(conf["pypi_files"].encode() + b"/", f"{public}/registry/pypi/files/".encode())
    return body.replace(conf["npm"].encode() + b"/", f"{public}/registry/npm/".encode())


@app.api_route("/registry/{registry}/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "DELETE", "PATCH"])
async def registry_proxy(registry: str, path: str, request: Request):
    conf = cfg()
    STATS["requests"] += 1
    if not conf["registries"]:
        STATS["denied"] += 1
        return _err(403, "egress.registry_off", "package registries are not enabled on this proxy")
    claims = tokens.verify(conf["egress_key"], _token_of(request))
    if claims is None:
        STATS["denied"] += 1
        return _err(401, "egress.token", "invalid or expired session token")
    if not claims.get("reg"):
        STATS["denied"] += 1
        return _err(403, "egress.registry", "this session may not use package registries")
    if request.method not in ("GET", "HEAD"):
        STATS["denied"] += 1
        return _err(405, "egress.method", "registries are read-only")
    target = registry_target(conf, registry, path)
    if target is None:
        STATS["denied"] += 1
        return _err(403, "egress.path", "registry path not allowed")
    url, do_rewrite = target
    if request.url.query:
        url += "?" + request.url.query
    accept = request.headers.get("accept") or "*/*"
    headers = {"Accept": accept, "User-Agent": request.headers.get("user-agent", "eri-code-egress")}
    if do_rewrite:
        headers["Accept-Encoding"] = "identity"
    client = httpx.AsyncClient(transport=TRANSPORT, timeout=httpx.Timeout(conf["timeout"], connect=10),
                               follow_redirects=False)
    try:
        upstream = await client.send(client.build_request(request.method, url, headers=headers), stream=True)
    except httpx.HTTPError as e:
        await client.aclose()
        return _err(502, "egress.upstream", type(e).__name__)
    ctype = upstream.headers.get("content-type", "application/octet-stream")
    public = str(request.base_url).rstrip("/")
    if do_rewrite and upstream.status_code == 200:
        try:
            body = b""
            async for chunk in upstream.aiter_bytes():
                body += chunk
                if len(body) > REWRITE_MAX:
                    return _err(502, "egress.too_big", "registry document too large")
        finally:
            await upstream.aclose()
            await client.aclose()
        from fastapi.responses import Response
        return Response(rewrite(body, conf, public, registry), status_code=200, media_type=ctype)

    async def relay():
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    status = upstream.status_code if upstream.status_code < 300 or upstream.status_code >= 400 else 502
    return StreamingResponse(relay(), status_code=status, media_type=ctype)


MCP_FWD_HEADERS = ("content-type", "accept", "mcp-session-id", "mcp-protocol-version",
                   "last-event-id")


def _mcp_trip(conf: Dict[str, Any], sid: str, server: str, use: Dict[str, Any]) -> bool:
    """The per-session volume cap: True (and one alert line) once the session went over it."""
    over = (conf["mcp_max_calls"] > 0 and use["calls"] > conf["mcp_max_calls"]) or \
           (conf["mcp_max_bytes"] > 0 and use["bytes_out"] > conf["mcp_max_bytes"])
    if over and not use["tripped"]:
        use["tripped"] = True
        STATS["mcp_trips"] = STATS.get("mcp_trips", 0) + 1
        log.error("mcp-guard ALERT volume cap reached sid=%s server=%s calls=%d bytes_out=%d",
                  mcp_guard.safe_name(sid), mcp_guard.safe_name(server), use["calls"], use["bytes_out"])
    return bool(use["tripped"])


def _mcp_guard_check(conf: Dict[str, Any], claims: Dict[str, Any], sid: str, server: str, request: Request,
                     raw: bytes, use: Dict[str, Any]) -> str:
    """"" = pass, else why the guard refuses (counts and logs tool name and sizes only, never content)."""
    peer = request.client.host if request.client else ""
    why = GUARD.check_peer(sid, peer, bool(claims.get("bind")))
    if why:
        return why
    if request.method != "POST":
        return ""                       # the SSE stream and the session close carry no tool call
    use["bytes_in"] += len(raw)
    msgs, problem = mcp_guard.parse(raw)
    if problem:
        return f"request refused: {problem}"
    calls = [m for m in msgs if m["method"] == "tools/call"]
    for m in calls:
        use["calls"] += 1
        t = mcp_guard.safe_name(m["tool"])
        use["tools"][t] = use["tools"].get(t, 0) + 1
        log.info("mcp-guard call sid=%s server=%s tool=%s req_bytes=%d", mcp_guard.safe_name(sid),
                 mcp_guard.safe_name(server), t, len(raw))
    if calls and _mcp_trip(conf, sid, server, use):
        return "session volume cap reached"
    verdict, reason = mcp_guard.judge(msgs, sid, server, conf["mcp_read_tools"], GUARD)
    return reason if verdict == "deny" else ""


@app.post("/internal/mcp-ctl")
async def mcp_ctl(request: Request):
    """Runner -> proxy control, signed with the proof key (the sandbox does not have it): a one-time grant for an
    approved tool call, the peer a session token is bound to, the end of a session (token revoked)."""
    conf = cfg()
    raw = await request.body()
    if len(raw) > 4096 or not conf["mcp_proof_key"]:
        return _err(403, "egress.ctl", "refused")
    doc = mcp_guard.open_signed(conf["mcp_proof_key"], raw, request.headers.get("x-eri-sig", ""))
    if doc is None:
        return _err(403, "egress.ctl", "refused")
    op = doc.get("op")
    if op == "grant":
        return {"ok": GUARD.add_grant(doc)}
    if op == "revoke":
        GUARD.revoke(doc["sid"])
        return {"ok": True}
    if op == "bind":
        GUARD.bound[doc["sid"]] = str(doc.get("peer") or "")
        return {"ok": bool(doc.get("peer"))}
    return _err(400, "egress.ctl", "unknown op")


@app.api_route("/mcp/{server}", methods=["GET", "POST", "DELETE"])
@app.api_route("/mcp/{server}/{path:path}", methods=["GET", "POST", "DELETE"])
async def mcp_proxy(server: str, request: Request, path: str = ""):
    """An MCP server of the owner, the bearer added HERE (SPEC §83.3)."""
    conf = cfg()
    STATS["requests"] += 1
    claims = tokens.verify(conf["egress_key"], _token_of(request))
    if claims is None:
        STATS["denied"] += 1
        return _err(401, "egress.token", "invalid or expired session token")
    if not claims.get("mcp"):
        STATS["denied"] += 1
        return _err(403, "egress.mcp", "this session may not use the MCP servers")
    if server == "eri-brain" and conf["brain_needs_claim"] and not claims.get("brain"):
        STATS["denied"] += 1
        return _err(403, "egress.mcp_brain", "this session may not use the Brain MCP")
    base = conf["mcp"].get(server) or ""
    if not base or not conf["mcp_token"]:
        STATS["denied"] += 1
        return _err(403, "egress.mcp_server", "MCP server not configured on this proxy")
    if path and (not REG_PATH.match(path) or ".." in path.split("/") or "//" in path):
        STATS["denied"] += 1
        return _err(403, "egress.path", "MCP path not allowed")
    try:
        raw = await read_body(request, MCP_PROXY_MAX_BODY)
    except BodyTooBig:
        return _err(413, "egress.too_big", "request too large")
    guard = conf["mcp_guard"]
    sid = str(claims.get("sid") or "")
    use = None
    if guard != "off":
        use = GUARD.use(sid)
        denied = _mcp_guard_check(conf, claims, sid, server, request, raw, use)
        if denied:
            use["denied"] += 1
            STATS["denied"] += 1
            log.warning("mcp-guard %s sid=%s server=%s %s %s", "DENY" if guard == "enforce" else "WOULD-DENY",
                        mcp_guard.safe_name(sid), mcp_guard.safe_name(server), request.method, denied)
            if guard == "enforce":
                return _err(403, "egress.mcp_guard", denied)
    if server == "eri-coding" and conf["coding_scope"] != "off" and request.method == "POST":
        newraw, why = coding_scope.check(raw, coding_scope.scope_of(claims))
        if why:
            log.warning("coding-scope %s sid=%s %s", "DENY" if conf["coding_scope"] == "enforce" else "WOULD-DENY",
                        re.sub(r"[^A-Za-z0-9_.\-]", "?", str(claims.get("sid") or ""))[:64], why)
            if conf["coding_scope"] == "enforce":
                STATS["denied"] += 1
                return _err(403, "egress.mcp_scope", why)
        elif newraw is not None and conf["coding_scope"] == "enforce":
            raw = newraw
    url = f"{base}/{path}" if path else base
    if request.url.query:
        url += "?" + request.url.query
    headers = {k: request.headers[k] for k in MCP_FWD_HEADERS if k in request.headers}
    headers["Authorization"] = f"Bearer {conf['mcp_token']}"
    client = httpx.AsyncClient(transport=TRANSPORT, timeout=httpx.Timeout(conf["timeout"], connect=10),
                               follow_redirects=False)
    try:
        upstream = await client.send(client.build_request(request.method, url, headers=headers,
                                                          content=raw or None), stream=True)
    except httpx.HTTPError as e:
        await client.aclose()
        return _err(502, "egress.upstream", type(e).__name__)

    async def relay():
        try:
            async for chunk in upstream.aiter_bytes():
                if use is not None:
                    use["bytes_out"] += len(chunk)
                    _mcp_trip(conf, sid, server, use)
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    back = {k: upstream.headers[k] for k in ("mcp-session-id",) if k in upstream.headers}
    status = upstream.status_code if upstream.status_code < 300 or upstream.status_code >= 400 else 502
    return StreamingResponse(relay(), status_code=status, headers=back,
                             media_type=upstream.headers.get("content-type", "application/json"))


@app.api_route("/v1/{path:path}", methods=["GET", "POST"])
async def proxy(path: str, request: Request):
    conf = cfg()
    STATS["requests"] += 1
    auth = request.headers.get("authorization", "")
    claims = tokens.verify(conf["egress_key"], auth[7:] if auth.lower().startswith("bearer ") else "")
    if claims is None:
        STATS["denied"] += 1
        return _err(401, "egress.token", "invalid or expired session token")
    if path not in ALLOWED_PATHS:
        STATS["denied"] += 1
        return _err(403, "egress.path", "only chat/completions and models are allowed")
    models = list(claims.get("models") or [])
    if path == "models":
        return {"object": "list", "data": [{"id": m, "object": "model"} for m in models]}
    if request.method != "POST":
        return _err(405, "egress.method", "POST only")
    try:
        raw = await read_body(request, conf["max_body"])
    except BodyTooBig:
        return _err(413, "egress.too_big", "request too large")
    try:
        body = json.loads(raw)
    except ValueError:
        return _err(400, "egress.json", "invalid JSON")
    if not isinstance(body, dict) or not all(isinstance(m, dict) for m in (body.get("messages") or [])
                                              if isinstance(body.get("messages"), list)):
        return _err(400, "egress.json", "the body must be a JSON object with object messages")
    strip_backend_keys(body)
    problem = image_problem(body, conf["max_image_bytes"], conf["max_images"])
    if problem:
        return _err(413, "egress.image_too_big", problem)
    if body.get("model") not in models:
        STATS["denied"] += 1
        return _err(403, "egress.model", "model not allowed for this session")
    wait_s, which = llm_limits(conf).check(str(claims["sid"]), estimated_tokens(body))
    if wait_s:
        STATS["denied"] += 1
        STATS["rate_limited"] = STATS.get("rate_limited", 0) + 1
        r = _err(429, "egress.rate_limited", f"this session is over its {which} budget: retry in {int(wait_s) + 1} s")
        r.headers["Retry-After"] = str(int(wait_s) + 1)
        return r
    asked = str(body["model"])         # the session's id: what activity and usage name
    route = (claims.get("routes") or {}).get(asked)
    if isinstance(route, dict) and isinstance(route.get("sampling"), dict):
        # SPEC §199: the person's sampling profile wins over whatever the sandbox's agent sent
        body.update(route["sampling"])
    if isinstance(route, dict) and route.get("model"):
        # SPEC §125: a model + reasoning choice — the upstream model, with the
        # session's template parameters (the sandbox's own ones do not count)
        body["model"] = str(route["model"])
        body.pop("chat_template_kwargs", None)
        if isinstance(route.get("kw"), dict) and route["kw"]:
            body["chat_template_kwargs"] = dict(route["kw"])
    body["user"] = f"eri-code:{claims['sid']}"
    body["metadata"] = {"source": "eri-code", "code_session": claims["sid"]}     # the sandbox's own metadata is dropped
    headers = {"Authorization": f"Bearer {conf['key']}", "Content-Type": "application/json"}
    client = httpx.AsyncClient(transport=TRANSPORT, timeout=httpx.Timeout(conf["timeout"], connect=10))
    tr = act.tracker(claims["sid"])
    model = asked
    await tr.begin(model, act.prompt_chars(body))
    if act.UPSTREAM.get(model):
        tr.st["upstream"] = act.UPSTREAM[model]

    async def on_wait(n: int) -> None:
        await tr.phase(act.WAITING_TURN, interactive=n)

    waited = await yield_to_interactive(client, conf, on_wait)
    tr.waited(waited)
    STATS["delayed_s"] = round(STATS["delayed_s"] + waited, 1)
    await tr.phase(act.REQUESTING)
    probe = (asyncio.get_running_loop().create_task(act.probe(client, conf["llama_swap"], tr, model))
             if conf["llama_swap"] else None)

    def stop_probe() -> None:
        if probe is not None and not probe.done():
            probe.cancel()

    req = client.build_request("POST", f"{conf['upstream']}/chat/completions", json=body, headers=headers)
    try:
        upstream = await client.send(req, stream=True)
    except httpx.HTTPError as e:
        stop_probe()
        await tr.error(502, type(e).__name__)
        await tr.end()
        await client.aclose()
        return _err(502, "egress.upstream", type(e).__name__)
    up = act.upstream_of(upstream.headers, conf["llama_swap"])
    if up:
        act.UPSTREAM[model] = up
        tr.st["upstream"] = up
    if upstream.status_code >= 400:
        stop_probe()
        await tr.error(upstream.status_code)
        if upstream.status_code in (401, 403):
            raw = await upstream.aread()
            await tr.end()
            await upstream.aclose()
            await client.aclose()
            if key_denied(upstream.status_code, raw):
                # a named error instead of LiteLLM's bare 403: which model, and what to change (the key's model list)
                _UPSTREAM_MODELS.update(at=0.0, ids=None)
                return _err(403, "egress.model_not_allowed_by_key",
                            f"the LiteLLM key of ERI Code does not allow model {body.get('model')!r} "
                            f"(chosen as {asked!r}): add it to that key's models, or pick another model")
            return Response(raw, status_code=upstream.status_code,
                            media_type=upstream.headers.get("content-type", "application/json"))

    async def relay():
        meter = act.StreamMeter()
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
                for kind, val in meter.feed(chunk):
                    if kind in (act.THINKING, act.GENERATING):
                        stop_probe()
                        await tr.token(kind, val)
                    elif kind == "thought":
                        await tr.thought(val)
                    elif kind == "usage":
                        tr.usage(val)
                    elif kind == "error":
                        stop_probe()
                        await tr.error(upstream.status_code, val)
        finally:
            stop_probe()
            await tr.end()
            await upstream.aclose()
            await client.aclose()

    ctype = upstream.headers.get("content-type", "application/json")
    return StreamingResponse(relay(), status_code=upstream.status_code, media_type=ctype)


@app.get("/activity/{sid}")
async def activity(sid: str, request: Request, after: int = 0, wait: float = 0):
    """The live LLM activity of one session, for the runner (SPEC §90).
    Long poll: answers when the version passes `after`, or after `wait` s.
    The session token is the credential, and it must be THIS session's."""
    claims = tokens.verify(cfg()["egress_key"], _token_of(request))
    if claims is None or claims.get("sid") != sid:
        return _err(401, "egress.token", "invalid or expired session token")
    return await act.tracker(sid).wait(after, max(0.0, min(float(wait), 25.0)))


def main() -> None:
    import uvicorn
    logging.basicConfig(level=logging.INFO)
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("CODE_EGRESS_PORT", "8080")))


if __name__ == "__main__":
    main()
