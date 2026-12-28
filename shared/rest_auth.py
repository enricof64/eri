# SPDX-License-Identifier: MPL-2.0
"""Bearer-token auth middleware for the Second Brain REST APIs.

Reuses the mcp_tokens table (show-once sbmcp_* tokens managed from the
dashboard Sistema tab) so REST and MCP share one revocation point.

Modes via REST_AUTH_MODE env:
  off     — no checks (pre-2026-07 behavior)
  log     — verify and log a warning on missing/invalid token, but allow
  enforce — 401 on missing/invalid token

Verdicts are cached 60s per token hash so request bursts don't hammer
Postgres; a revoked token keeps working for at most 60s.
"""
import asyncio
import hashlib
import logging
import os
import re
import secrets
import threading
import time
from collections import OrderedDict
from contextvars import ContextVar
from typing import Callable, Iterable, Optional

log = logging.getLogger("rest_auth")

# SPEC §788: `enforce` unless the operator says otherwise. An EXPLICIT value (`.env`, compose) always wins,
# so an installation that wrote `log` or `enforce` itself keeps what it wrote. Unset or empty = enforce.
MODE = (os.getenv("REST_AUTH_MODE") or "enforce").strip().lower()
CACHE_TTL = float(os.getenv("ERI_AUTH_CACHE_TTL_S") or "60")   # 0: no cache (tests against a running server)
# Verdicts per token hash. Bounded and LRU: a flood of random tokens (each one a unique hash) must neither
# grow memory without limit nor push the legitimate entries out, so DENIALS live in their own, smaller,
# short-lived table and the grants are never evicted by them.
_cache: "OrderedDict[str, tuple[float, str | None]]" = OrderedDict()   # grants (scope is not None)
_neg_cache: "OrderedDict[str, float]" = OrderedDict()                   # denials: hash -> expiry
CACHE_MAX = 1000
NEG_CACHE_MAX = 4096
NEG_TTL = min(15, CACHE_TTL)            # a denial is remembered shortly: a token minted a moment later must not wait a minute
MAX_TOKEN_LEN = 512     # a real token is ~54 chars; anything longer is refused before hashing or any lookup
# Request-local scope, set only after a valid bearer token.
#
# Default VUOTO, cioè nessun permesso (fail-closed). Fino al 2026-10-11 il
# default era "all": qualunque codice che girasse fuori dal middleware — o una
# rotta raggiunta senza token in modalità non-enforce — vedeva tutti gli
# utenti. In modalità `off`/`log` (dev, migrazione) l'assenza di token resta
# tollerata per scelta esplicita del deployment, non per un default.
_current_scope: ContextVar[str] = ContextVar("rest_auth_scope", default="")

def allowed_user(user_id: str) -> bool:
    scope = _current_scope.get()
    user = (user_id or "").strip().lower()
    if not scope:
        return MODE != "enforce"
    return scope == "all" or (bool(user) and user in {part for part in scope.split("+") if part})

def current_scope() -> str:
    return _current_scope.get()


# Which bearer made this request: (sha-256 of the token, its registered name). Set next to the scope, after a valid token.
# It lets a route tell the container-to-container service credential (a first-party writer: brain-assist, the dashboard
# acting for a signed-in person, ingest) from any other token, which is a client that merely holds a key.
_current_writer: ContextVar[tuple] = ContextVar("rest_auth_writer", default=("", ""))
_names: "OrderedDict[str, str]" = OrderedDict()      # token hash -> row name; filled by _verify_hash


def current_token_name() -> str:
    """The registered name of this request's bearer token ('' = unknown or no token)."""
    return _current_writer.get()[1]


def _service_names() -> set:
    return {n.strip().lower() for n in (os.getenv("BRAIN_SERVICE_TOKEN_NAMES") or "internal-services").split(",") if n.strip()}


def first_party_writer() -> bool:
    """True when the bearer is the service credential: the token named in BRAIN_SERVICE_TOKEN_NAMES (default
    `internal-services`) or the value of this process's BRAIN_REST_TOKEN. Anything else (a personal token, an MCP preset,
    an agent's key) is a client, whatever its scope. Unknown = not first-party (fail closed)."""
    h, name = _current_writer.get()
    if MODE == "off":
        return True                      # authentication is switched off: there is nobody to tell apart
    if not h:
        return False
    rest = os.getenv("BRAIN_REST_TOKEN") or ""
    if rest and secrets.compare_digest(h, hashlib.sha256(rest.encode()).hexdigest()):
        return True
    return name.strip().lower() in _service_names()


# SPEC §810: a token narrowed to `code.capture` (mcp_tokens.capabilities) may
# reach ONLY these paths. Checked here, at the front door, because the actor
# resolver only runs on routes that ask who is calling: a route that never
# does would be open to any capture token with a valid scope.
CAPTURE_ONLY_PREFIXES = ("/v1/capture/",)          # prefixes, ending in "/"
CAPTURE_ONLY_EXACT = ("/v1/me", "/v1/me/", "/health", "/health/")
_CAPTURE_CAP = "code.capture"
_caps: "OrderedDict[str, bool]" = OrderedDict()   # token hash -> "capture-only"; filled by _verify_hash
CAPS_MAX = 4096


_put_lock = threading.Lock()


def _bounded_put(table: "OrderedDict", key, value, limit: int) -> None:
    """Insert/refresh `key` as most recent and drop the oldest entries beyond `limit` (LRU).
    Called from the threadpool as well as the event loop: the three steps are one critical section
    (a concurrent eviction between the insert and `move_to_end` raised KeyError)."""
    with _put_lock:
        table[key] = value
        table.move_to_end(key)
        while len(table) > limit:
            table.popitem(last=False)


class FailureWindow:
    """Per-key failure counter over a fixed window, bounded in size. Thread safe.

    `tripped(key)` is True once `limit` failures were recorded in the current window."""

    def __init__(self, limit: int, window: float = 60.0, max_keys: int = 4096):
        self.limit, self.window, self.max_keys = limit, window, max_keys
        self._d: "OrderedDict[str, list]" = OrderedDict()
        self._lock = threading.Lock()

    def _cur(self, key: str, now: float):
        e = self._d.get(key)
        if e is None or e[0] <= now:
            e = [now + self.window, 0]
            self._d[key] = e
        self._d.move_to_end(key)
        while len(self._d) > self.max_keys:
            self._d.popitem(last=False)
        return e

    def tripped(self, key: str, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        with self._lock:
            e = self._d.get(key)
            return bool(e and e[0] > now and e[1] >= self.limit)

    def note(self, key: str, now: float | None = None) -> None:
        now = time.time() if now is None else now
        with self._lock:
            self._cur(key, now)[1] += 1


# Cache misses that end in a denial, per peer address: past the limit, unknown tokens from that peer are
# answered 429 WITHOUT touching the database. Grants already cached keep working.
FAIL_LIMIT = int(os.getenv("REST_AUTH_FAIL_LIMIT", "60") or 60)        # per minute per peer
MAX_DB_VERIFY = int(os.getenv("REST_AUTH_MAX_DB_VERIFY", "6") or 6)     # simultaneous token lookups
_db_gate = threading.BoundedSemaphore(MAX_DB_VERIFY)
_fail_window = FailureWindow(FAIL_LIMIT)


class Busy(Exception):
    """All lookup slots are taken: refuse the request (503), never queue unboundedly, never open more connections."""


def verify_bounded(conn_factory: Callable, token_hash: str, wait: float = 2.0) -> Optional[str]:
    """`_verify_hash` under a hard cap on concurrent database connections (blocking: run it in a thread)."""
    if not _db_gate.acquire(timeout=wait):
        raise Busy()
    try:
        return _verify_hash(conn_factory, token_hash)
    finally:
        _db_gate.release()


# Stage 1 of docs/dev/service-token-narrowing.md: an optional READ-ONLY credential for the callers that only
# need to read (brain-assist's data-plane reads). BRAIN_REST_TOKEN_RO is the token itself; the front door
# refuses every write made with it, on both REST services, before any route (or actor) runs. Unset = off.
# It is enforced in every mode but `off`, registered or not, so `log` mode cannot be a way around it.
_RO_READ_POSTS = ("/v1/memories/search", "/v1/ask", "/v1/search", "/v1/documents/query")   # POSTs that only read
_RO_SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
_ro_warned = False
_ro_cache: "tuple[str, str]" = ("", "")          # (env value, its sha-256)


def read_only_hash() -> str:
    """sha-256 of BRAIN_REST_TOKEN_RO, or "" when it is unset/blank (read on each call: cheap, testable)."""
    global _ro_cache
    raw = (os.getenv("BRAIN_REST_TOKEN_RO") or "").strip()
    if not raw:
        return ""
    if raw == (os.getenv("BRAIN_REST_TOKEN") or "").strip():
        # the same value as the full token would turn every writer away: treat as unset, loudly (once per process)
        global _ro_warned
        if not _ro_warned:
            _ro_warned = True
            log.error("BRAIN_REST_TOKEN_RO equals BRAIN_REST_TOKEN: ignored (a read-only token must be a different value)")
        return ""
    if _ro_cache[0] != raw:
        _ro_cache = (raw, hashlib.sha256(raw.encode()).hexdigest())
    return _ro_cache[1]


def read_only_allows(method: str, path: str) -> bool:
    """May the read-only token make this request? Reads, and the POST routes that only search (exact paths)."""
    if (method or "GET").upper() in _RO_SAFE_METHODS:
        return True
    p = "/" + (path or "").split("?", 1)[0].strip("/")
    return (method or "").upper() == "POST" and p in _RO_READ_POSTS


def capture_only_allows(path: str) -> bool:
    """On a SEGMENT boundary: `/v1/me` is not a prefix of `/v1/memories`, `/health` not of `/healthz`."""
    p = path or ""
    return p in CAPTURE_ONLY_EXACT or any(p.startswith(x) for x in CAPTURE_ONLY_PREFIXES)


# docs/dev/mcp-token-scoping.md: dedicated, least-privilege credentials for the two exposed MCP servers. A token is a
# PRESET when its row carries one of the reserved names below (two fixed slots each, so a rotation has an overlap); it
# is then held, here at the front door, to an allowlist of (method, path) and refused everywhere else with 403
# `token.preset`. Deny by default. The identity it resolves to (scope `all`, the service token's Actor) is decided by
# brain_core.auth.actor (MCP_PRESET_NAMES: a test keeps the two lists equal); only the host CLI creates such a row.
_SEG = r"[^/]+"
_BRAIN_RULES = (
    ("GET POST", r"/v1/memories/?"), ("POST", r"/v1/memories/search/?"),
    ("GET PATCH DELETE", rf"/v1/memories/{_SEG}"), ("POST", r"/v1/ask"),
    ("GET", rf"/v1/graph/entity/{_SEG}"),
    ("GET POST", r"/v1/journal/?"), ("POST", r"/v1/journal/audio"),
    ("GET", r"/v1/location/(current|points)"),
    ("GET POST", r"/v1/projects/?"), ("POST", r"/v1/knowledge/(search|note|append)"),
    ("GET", r"/v1/tasks/lists"), ("GET POST", r"/v1/tasks/?"), ("PATCH", rf"/v1/tasks/{_SEG}"),
    ("GET", r"/v1/crm/contacts/?"), ("GET", r"/v1/crm/contacts/[0-9]+"),
    ("POST", r"/v1/crm/(activities|notes|reminders)"),
    ("GET", r"/v1/users/?"), ("GET", rf"/v1/users/by-email/{_SEG}"),
    # eri-rag-api
    ("POST", r"/v1/search"), ("GET", r"/v1/document"), ("POST", r"/v1/documents/query"), ("GET", r"/v1/sources"),
)
_CODING_RULES = (
    ("POST", r"/v1/memories/search/?"), ("GET POST", r"/v1/sessions/?"),
    ("GET POST", rf"/v1/knowledge/project-doc/{_SEG}"),
    ("GET", rf"/v1/internal/spaces/{_SEG}/(context|projects)"),
    ("GET", rf"/v1/users/by-email/{_SEG}"),
)


def _compile(rules):
    return tuple((frozenset(m.split()), re.compile(rf"^{p}$")) for m, p in rules)


#: preset id -> compiled rules. `combined` is the union: the single-process `eri-mcp` (MCP_ENDPOINTS=brain,coding).
PRESET_RULES = {"brain": _compile(_BRAIN_RULES), "coding": _compile(_CODING_RULES),
                "combined": _compile(_BRAIN_RULES + _CODING_RULES)}
_PRESET_NAME = re.compile(r"^mcp-(brain|coding|combined)-(a|b)$")
PRESET_NAMES = tuple(f"mcp-{k}-{s}" for k in PRESET_RULES for s in ("a", "b"))
_presets: "OrderedDict[str, str]" = OrderedDict()      # token hash -> preset id; filled by _verify_hash


def preset_of(name: str) -> str:
    """The preset a token row name stands for ("" = not a preset)."""
    m = _PRESET_NAME.match((name or "").strip().lower())
    return m.group(1) if m else ""


def preset_allows(preset: str, method: str, path: str) -> bool:
    """May a token of this preset make this request? Exact method and path; a path with an empty or dot segment,
    or a control character, is refused (never normalised into an allowed one)."""
    rules = PRESET_RULES.get(preset)
    p = path or ""
    if rules is None or "//" in p or "/./" in p or "/../" in p or p.endswith(("/.", "/..")) \
            or any(ord(ch) < 32 for ch in p):
        return False
    m = (method or "GET").upper()
    return any(m in methods and rx.match(p) for methods, rx in rules)


_UNDEFINED_COLUMN = "42703"      # PostgreSQL SQLSTATE: the `capabilities` column (0009) does not exist


def _idle_check() -> bool:
    """ERI_TOKEN_IDLE_CHECK=0 (break-glass, same switch as brain_core.auth.tokens): a token that idled out answers again."""
    return (os.getenv("ERI_TOKEN_IDLE_CHECK") or "1").strip().lower() not in ("0", "false", "no", "off")


def _strict_fragment() -> str:
    """TOKEN_POLICY_STRICT (default off): the same extra WHERE terms as brain_core.auth.token_policy.sql_fragment (a test keeps the
    two equal; this file stands alone so the REST services need no package). Empty when the policy is off."""
    if (os.getenv("TOKEN_POLICY_STRICT") or "").strip().lower() not in ("1", "true", "yes", "on"):
        return ""
    ok = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
    raw = (os.getenv("BRAIN_SERVICE_TOKEN_NAMES") or "internal-services").split(",")
    names = ", ".join("'%s'" % n for n in sorted({n.strip().lower() for n in raw + ["internal-services-ro", "internal-assist"] if ok.fullmatch(n.strip().lower())}))
    try:
        days = min(max(int((os.getenv("ERI_TOKEN_IDLE_DAYS") or "").strip() or 90), 0), 36500)
    except ValueError:
        days = 90
    idle = (f"COALESCE(last_used_at, created_at) + make_interval(days => COALESCE(idle_days, {days})) > now()" if days > 0 else
            "(idle_days IS NULL OR COALESCE(last_used_at, created_at) + make_interval(days => idle_days) > now())")
    return (f" AND (name IN ({names}) OR created_by = 'system' "
            f"OR ({idle} AND (user_scope <> 'all' OR COALESCE(created_by, '') <> '')))")


def _verify_hash(conn_factory: Callable, token_hash: str) -> Optional[str]:
    conn = conn_factory()
    try:
        with conn, conn.cursor() as cur:
            # newest schema first: 0037 (idle_days: a token unused for that long is dead here too), 0009 (capabilities), the
            # original columns. Only a missing column falls back; ANY other failure denies (fail closed).
            live = "WHERE token_hash=%s AND (expires_at IS NULL OR expires_at > now())"
            idle = (live + " AND (idle_days IS NULL OR COALESCE(last_used_at, created_at) "
                    "+ make_interval(days => idle_days) > now())" + _strict_fragment()) if _idle_check() else None
            stmts = ([("UPDATE mcp_tokens SET last_used_at=now() " + idle + " RETURNING user_scope, capabilities, name")]
                     if idle else []) + [
                "UPDATE mcp_tokens SET last_used_at=now() " + live + " RETURNING user_scope, capabilities, name",
                "UPDATE mcp_tokens SET last_used_at=now() " + live + " RETURNING user_scope, NULL, name"]
            row = None
            for i, sql in enumerate(stmts):
                try:
                    cur.execute(sql, (token_hash,))
                    row = cur.fetchone()
                    break
                except Exception as e:
                    if getattr(e, "pgcode", None) != _UNDEFINED_COLUMN or i == len(stmts) - 1:
                        raise
                    conn.rollback()
            if not row:
                _caps.pop(token_hash, None)
                _presets.pop(token_hash, None)
                return None
            caps = row[1] if len(row) > 1 else None
            if len(row) > 2 and isinstance(row[2], str):
                _bounded_put(_names, token_hash, row[2], CAPS_MAX)
            preset = preset_of(row[2]) if len(row) > 2 and isinstance(row[2], str) else ""
            if preset:
                _bounded_put(_presets, token_hash, preset, CAPS_MAX)
            else:
                _presets.pop(token_hash, None)
            # Any capability set that includes capture is capture-ONLY here: the
            # minting route never mixes it with another one.
            if isinstance(caps, (list, tuple)) and _CAPTURE_CAP in caps:
                _bounded_put(_caps, token_hash, True, CAPS_MAX)
            else:
                _caps.pop(token_hash, None)
            # Uno scope NULL/vuoto non è una concessione ma un dato malformato:
            # niente ripiego su "all" (era `row[0] or "all"`).
            scope = (row[0] or "").strip().lower()
            return scope or None
    finally:
        conn.close()


# ── Secure defaults (SPEC §788) ──────────────────────────────────────────────
# The interactive API docs are a map of every route: off unless the operator
# asks (ERI_API_DOCS=1). They used to be public even in `enforce` mode.
_TRUTHY = ("1", "true", "yes", "on")


def docs_enabled() -> bool:
    return (os.getenv("ERI_API_DOCS") or "").strip().lower() in _TRUTHY


def docs_kwargs() -> dict:
    """`FastAPI(**rest_auth.docs_kwargs())`: no /docs, /redoc, /openapi.json by default."""
    return {} if docs_enabled() else {"docs_url": None, "redoc_url": None, "openapi_url": None}


class SecurityHeaders:
    """Pure ASGI middleware (SSE and WebSocket safe): `nosniff` and a no-referrer
    policy on every HTTP response, only when the route did not set them itself.
    Deliberately NOT here: X-Frame-Options (artifacts render in frames) and
    Cross-Origin-Resource-Policy (signed attachment URLs are read by native players)."""

    _DEFAULTS = ((b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"no-referrer"))

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def _send(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                have = {k.lower() for k, _ in headers}
                headers += [(k, v) for k, v in self._DEFAULTS if k not in have]
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, _send)


def warn_if_not_enforced(service: str) -> None:
    """One loud line at start-up when requests without a token are let through."""
    if MODE != "enforce":
        log.warning("%s: REST_AUTH_MODE=%s: requests WITHOUT a valid token are %s. Fine on a "
                    "single-user machine reachable only from itself; do not expose this stack "
                    "until it is `enforce` (./install.sh --harden, docs/operate/hardening.md).",
                    service, MODE, "allowed" if MODE == "log" else "NOT checked at all")


def install(app, conn_factory: Callable, public_paths: Iterable[str] = ()):
    """Attach the auth middleware to a FastAPI app.

    conn_factory: returns a psycopg2 connection to the DB holding mcp_tokens.
    public_paths: exact request paths that never require a token.
    """
    public = {"/health", *public_paths}
    if docs_enabled():
        public |= {"/docs", "/openapi.json"}
    warn_if_not_enforced(getattr(app, "title", "api"))

    @app.middleware("http")
    async def _rest_auth(request, call_next):
        if MODE == "off" or request.method == "OPTIONS" or request.url.path in public:
            return await call_next(request)

        if len(request.headers.getlist("authorization")) > 1:
            from fastapi.responses import JSONResponse     # two credentials: which one is meant? neither
            return JSONResponse({"detail": "more than one Authorization header"}, status_code=400)
        auth = request.headers.get("authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        scope = None
        failed = False
        h = ""
        if token and not (len(token) <= MAX_TOKEN_LEN and token.isascii()):
            # absurd size, or not ASCII (every minted token is; Starlette decodes the bytes as latin-1, so a UTF-8
            # sender could never match its own hash): same answer as no token, no hashing, no lookup.
            # The resolver (brain_core.auth.headers.well_formed) applies the same rule.
            token = ""
        if token:
            h = hashlib.sha256(token.encode()).hexdigest()
            ro = read_only_hash()
            if ro and secrets.compare_digest(h, ro) and not read_only_allows(request.method, request.url.path):
                from fastapi.responses import JSONResponse
                log.warning(f"REST auth: read-only token refused on {request.method} {request.url.path}")
                return JSONResponse({"detail": "this token is read-only"}, status_code=403,
                                    headers={"X-Error-Code": "token.read_only"})
            now = time.time()
            cached = _cache.get(h)
            neg = _neg_cache.get(h)
            peer = request.client.host if request.client else "?"
            if cached and cached[0] > now:
                scope = cached[1]
                _cache.move_to_end(h)
            elif neg and neg > now:
                scope = None
            elif _fail_window.tripped(peer, now):
                from fastapi.responses import JSONResponse
                log.warning(f"REST auth: too many invalid tokens from {peer}, {request.url.path} refused")
                return JSONResponse({"detail": "too many invalid tokens"}, status_code=429,
                                    headers={"Retry-After": "30"})
            else:
                try:
                    # off the event loop, and through the bounded gate (no unbounded connections)
                    scope = await asyncio.to_thread(verify_bounded, conn_factory, h)
                except Busy:
                    from fastapi.responses import JSONResponse
                    return JSONResponse({"detail": "token verification busy"}, status_code=503,
                                        headers={"Retry-After": "1"})
                except Exception as e:
                    log.warning(f"token verify error: {e}")
                    scope, failed = None, True      # fail closed in enforce, noisy in log mode
                if not failed:                       # a failure is never remembered, as a grant or as a denial
                    if scope:
                        _neg_cache.pop(h, None)
                        _bounded_put(_cache, h, (now + CACHE_TTL, scope), CACHE_MAX)
                    else:
                        _cache.pop(h, None)
                        _bounded_put(_neg_cache, h, now + NEG_TTL, NEG_CACHE_MAX)
                        _fail_window.note(peer, now)

        if scope and token and _presets.get(h) and not preset_allows(_presets[h], request.method, request.url.path):
            from fastapi.responses import JSONResponse
            log.warning(f"REST auth: {_presets[h]} preset token refused on {request.method} {request.url.path}")
            return JSONResponse({"detail": "this token is not allowed to do that"}, status_code=403,
                                headers={"X-Error-Code": "token.preset"})
        if failed and MODE != "enforce" and _presets.get(h) \
                and not preset_allows(_presets[h], request.method, request.url.path):
            from fastapi.responses import JSONResponse    # a lookup that failed in log mode: a KNOWN preset stays held
            return JSONResponse({"detail": "token could not be verified"}, status_code=401)
        if scope and token and _caps.get(h) and not capture_only_allows(request.url.path):
            from fastapi.responses import JSONResponse
            log.warning(f"REST auth: capture-only token refused on {request.method} {request.url.path}")
            return JSONResponse({"detail": "this token is not allowed to do that"}, status_code=403,
                                headers={"X-Error-Code": "token.capability"})
        if failed and MODE != "enforce" and _caps.get(h) and not capture_only_allows(request.url.path):
            # log mode lets requests through (also while the database is still being created: first start), but a
            # token KNOWN to be capture-only whose lookup failed is still held to the capture routes
            from fastapi.responses import JSONResponse
            return JSONResponse({"detail": "token could not be verified"}, status_code=401)
        if scope:
            scope_token = _current_scope.set(scope)
            writer_token = _current_writer.set((h, _names.get(h, "")))
            try:
                return await call_next(request)
            finally:
                _current_writer.reset(writer_token)
                _current_scope.reset(scope_token)
        client = request.client.host if request.client else "?"
        if MODE == "enforce":
            from fastapi.responses import JSONResponse
            log.warning(f"REST auth DENIED {request.method} {request.url.path} from {client}")
            return JSONResponse({"detail": "missing or invalid bearer token"}, status_code=401)
        log.warning(f"REST auth missing/invalid token (mode=log, allowed): "
                    f"{request.method} {request.url.path} from {client}")
        return await call_next(request)

    # Added LAST so it is the outermost layer: the 401 of the middleware above carries the headers too.
    app.add_middleware(SecurityHeaders)
